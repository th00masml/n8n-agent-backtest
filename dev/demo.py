"""Run the demo: tickets through n8n, then snapshot, extract, replay and report.

Usage: python dev/demo.py [--tickets 3] [--fake]

Run dev/provision.py first. The script asks for the model key and does not show or store it.
n8n keeps it, encrypted, in the credential of the test instance. `--fake` rehearses everything
with the fake model and needs no key. Each call makes its own workflow in n8n, so the runs do
not mix. docs/demo-protocol.md fixes the models and the repeat counts.
"""

import argparse
import getpass
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
from provision import DEV, N8N_URL, STATE, api, check, load_key, wait_published

RECORDED, CANDIDATE = "claude-sonnet-5-6", "claude-haiku-5-5"
REPEATS = "3"
MODEL_URL = "https://api.anthropic.com/v1"
FAKE_URL_IN_N8N, FAKE_URL = "http://fakellm:8080/v1", "http://127.0.0.1:8090/v1"
KEY_VARIABLE = "BACKTEST_DEMO_KEY"  # set for the child process only


def key_problem(key: str) -> str | None:
    """Return why the key cannot work, or None. The check costs nothing and never shows the key."""
    if not key:
        return "the key is empty"
    if not (key.isascii() and key.isprintable()):
        return "the key has invisible characters, paste it with the right mouse button, not Ctrl+V"
    if not key.startswith("sk-ant-"):
        return (
            f"a key of the Claude API starts with sk-ant-, this one has {len(key)} other characters"
        )
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    response = httpx.get(f"{MODEL_URL}/models", headers=headers, timeout=30)
    if response.is_error:
        return f"{MODEL_URL} refuses the key: {response.status_code} {response.text[:300]}"
    return None


def publish(client: httpx.Client, run: str, model_url: str, model_key: str) -> str:
    """Create the credential and the workflow of this run. Return the workflow id."""
    data = {"apiKey": model_key, "url": model_url, "header": False}
    body = {"name": f"retrace {run}", "type": "openAiApi", "data": data}
    credential = check(client.post("/credentials", json=body))["id"]
    text = (DEV / "workflows" / "support_triage.json").read_text(encoding="utf-8")
    text = text.replace("__OPENAI_CREDENTIAL_ID__", credential)
    workflow = json.loads(text.replace('"support-triage"', f'"{run}"'))
    workflow["name"] = f"retrace {run}"
    workflow_id = check(client.post("/workflows", json=workflow))["id"]
    check(client.post(f"/workflows/{workflow_id}/publish", json={}))
    wait_published(client, workflow_id)
    return workflow_id


def send(run: str, ticket: dict, fake: bool) -> dict:
    """Send one ticket once. A failed ticket is not sent again."""
    tag = f"[D1:{run}-{ticket['id']}] " if fake else ""
    try:
        response = httpx.post(
            f"{N8N_URL}/webhook/{run}", json={"message": tag + ticket["message"]}, timeout=300
        )
        response.raise_for_status()
        result = {"execution_id": response.json()["executionId"]}
    except (httpx.HTTPError, ValueError, KeyError) as error:
        result = {"error": f"{type(error).__name__}: {error}"}
    return {"ticket": ticket["id"], **result}


def tool(env: dict, *arguments: str) -> str:
    """Run one command of the tool, show its output and return it."""
    print("\n> n8n-agent-backtest " + " ".join(arguments), flush=True)
    command = [sys.executable, "-m", "n8n_agent_backtest.cli", *arguments]
    done = subprocess.run(command, env=env, stdout=subprocess.PIPE, text=True, encoding="utf-8")
    print(done.stdout, end="", flush=True)
    if done.returncode:
        sys.exit(f"exit code {done.returncode}")
    return done.stdout


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the demo.")
    parser.add_argument("--tickets", type=int, default=60, help="how many, spread over the list")
    parser.add_argument("--fake", action="store_true", help="rehearse with the fake model")
    args = parser.parse_args()
    tickets = json.loads((DEV / "tickets.json").read_text(encoding="utf-8"))
    if not 1 <= args.tickets <= len(tickets):
        parser.error(f"--tickets must be 1 to {len(tickets)}")
    tickets = [tickets[i * len(tickets) // args.tickets] for i in range(args.tickets)]
    n8n_key = load_key()
    if not n8n_key:
        sys.exit("no valid n8n key, run dev/provision.py first")
    model_key = "not-a-real-key" if args.fake else getpass.getpass("Model API key: ").strip()
    if not args.fake and (problem := key_problem(model_key)):
        sys.exit(f"{problem}\nNothing was sent to a model.")

    run = f"demo-{'fake-' if args.fake else ''}{len(tickets)}-{int(time.time())}"
    with api(n8n_key) as client:
        url = FAKE_URL_IN_N8N if args.fake else MODEL_URL
        workflow_id = publish(client, run, url, model_key)
    print(f"{run}: workflow {workflow_id}, {len(tickets)} tickets", flush=True)
    with ThreadPoolExecutor(4) as pool:
        sent = list(pool.map(lambda t: send(run, t, args.fake), tickets))
    path = STATE / f"{run}.json"
    record = {"workflow": workflow_id, "tickets": sent}
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    failed = [s for s in sent if "error" in s]
    print(f"{len(sent) - len(failed)} answered, {len(failed)} failed, see {path}")
    for item in failed[:3]:
        print(f"  {item['ticket']}: {item['error']}")
    if len(failed) == len(sent):
        sys.exit("no ticket was answered, nothing to replay")

    env = {**os.environ, "N8N_API_KEY": n8n_key, KEY_VARIABLE: model_key}
    base = FAKE_URL if args.fake else MODEL_URL
    tool(env, "snapshot", "--url", N8N_URL, "--workflow", workflow_id)
    tool(env, "extract", "--workflow", workflow_id)
    options = ["--model", CANDIDATE, "--base-url", base, "--repeats", REPEATS]
    options += ["--baseline-model", RECORDED, "--baseline-base-url", base]
    options += ["--baseline-repeats", REPEATS, "--api-key-env", KEY_VARIABLE]
    options += ["--max-steps", "3000"]
    output = tool(env, "replay", "--workflow", workflow_id, *options)
    run_id = next(x.split()[1] for x in output.splitlines() if x.startswith("run "))
    tool(env, "report", run_id, "--prices", str(DEV / "demo-prices.yaml"))


if __name__ == "__main__":
    main()
