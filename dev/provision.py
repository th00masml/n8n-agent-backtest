"""Prepare the n8n test instance: API key, model credential and active workflows.

Usage: python dev/provision.py [--smoke S2 ...]

Safe to run again: it reuses what an earlier run created. To start over, run
`docker compose -f dev/compose.yaml down -v` first.
"""

import argparse
import json
import sys
import time
from pathlib import Path

import httpx
import yaml

DEV = Path(__file__).parent
STATE = DEV / ".state"
N8N_URL = "http://127.0.0.1:5678"  # not localhost: Windows tries IPv6 first and waits
# Throwaway account of the local test instance. The hash is in compose.yaml.
OWNER_EMAIL = "owner@example.com"
OWNER_PASSWORD = "Retrace-dev-only-1"
SCOPES = [
    "execution:list",
    "execution:read",
    "workflow:list",
    "workflow:create",
    "workflow:read",
    "workflow:activate",
    "credential:create",
]


def check(response: httpx.Response) -> dict:
    if response.is_error:
        request = response.request
        sys.exit(f"{request.method} {request.url} -> {response.status_code}: {response.text[:500]}")
    return response.json()


def wait_ready(timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{N8N_URL}/healthz/readiness", timeout=5).is_success:
                return
        except httpx.TransportError:
            pass
        time.sleep(1)
    sys.exit(f"n8n is not ready after {timeout:.0f} s")


def create_api_key() -> str:
    with httpx.Client(base_url=N8N_URL, timeout=30) as client:
        login = {"emailOrLdapLoginId": OWNER_EMAIL, "password": OWNER_PASSWORD}
        check(client.post("/rest/login", json=login))
        valid = check(client.get("/rest/api-keys/scopes"))["data"]
        if missing := set(SCOPES) - set(valid):
            sys.exit(f"scopes not offered by this n8n version: {sorted(missing)}")
        body = {"label": f"retrace-{int(time.time())}", "scopes": SCOPES, "expiresAt": None}
        return check(client.post("/rest/api-keys", json=body))["data"]["rawApiKey"]


def api(key: str) -> httpx.Client:
    return httpx.Client(base_url=f"{N8N_URL}/api/v1", headers={"X-N8N-API-KEY": key}, timeout=30)


def load_key() -> str | None:
    """Return the stored key if this instance still accepts it."""
    path = STATE / "n8n.env"
    if not path.is_file():
        return None
    key = path.read_text(encoding="utf-8").strip().removeprefix("N8N_API_KEY=")
    with api(key) as client:
        return key if client.get("/executions", params={"limit": 1}).is_success else None


def wait_published(client: httpx.Client, workflow_id: str, timeout: float = 60) -> None:
    """n8n can activate triggers in the background after the publish call returns."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/workflows/{workflow_id}/publication-status")
        if response.status_code == 404:  # this instance publishes synchronously
            return
        status = check(response)["status"]
        if status == "published":
            return
        if status != "in_progress":
            sys.exit(f"workflow {workflow_id}: publication status is {status}")
        time.sleep(0.5)
    sys.exit(f"workflow {workflow_id} is not published after {timeout:.0f} s")


def provision() -> None:
    STATE.mkdir(exist_ok=True)
    wait_ready()
    ids_path = STATE / "ids.json"
    key = load_key()
    if key and ids_path.is_file():
        ids = json.loads(ids_path.read_text(encoding="utf-8"))
    else:
        key, ids = create_api_key(), {"workflows": {}}
        (STATE / "n8n.env").write_text(f"N8N_API_KEY={key}\n", encoding="utf-8")

    with api(key) as client:
        if "credential" not in ids:
            data = {"apiKey": "not-a-real-key", "url": "http://fakellm:8080/v1", "header": False}
            body = {"name": "retrace fakellm", "type": "openAiApi", "data": data}
            ids["credential"] = check(client.post("/credentials", json=body))["id"]
        for path in sorted((DEV / "workflows").glob("*.json")):
            if path.stem in ids["workflows"]:
                continue
            text = path.read_text(encoding="utf-8")
            body = json.loads(text.replace("__OPENAI_CREDENTIAL_ID__", ids["credential"]))
            workflow_id = check(client.post("/workflows", json=body))["id"]
            check(client.post(f"/workflows/{workflow_id}/publish", json={}))
            wait_published(client, workflow_id)
            ids["workflows"][path.stem] = workflow_id
            print(f"published {path.stem} as {workflow_id}")
    ids_path.write_text(json.dumps(ids, indent=2) + "\n", encoding="utf-8")


def replies(scenario: str) -> dict:
    path = DEV / "fakellm" / "scenarios" / f"{scenario.lower()}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def trigger(workflow: str, scenario: str, run_id: str, session: str = "none") -> dict:
    """Run one scenario through n8n. Return the webhook response."""
    message = f"[{scenario}:{run_id}] {replies(scenario)['user']}"
    body = {"message": message, "shop": "Test Shop", "session": session}
    url = f"{N8N_URL}/webhook/{workflow.replace('_', '-')}"
    response = httpx.post(url, json=body, timeout=60)
    if "executionId" in response.text or response.is_error:
        return check(response)
    # A streamed response does not name its execution. It is the newest one of the workflow.
    ids = json.loads((STATE / "ids.json").read_text(encoding="utf-8"))
    with api(load_key()) as client:
        query = {"workflowId": ids["workflows"][workflow], "limit": 1}
        newest = check(client.get("/executions", params=query))["data"][0]
    return {"executionId": newest["id"]}


def smoke(scenario: str) -> None:
    run_id = f"smoke-{scenario}-{int(time.time())}"
    result = trigger("agent_v3_basic", scenario, run_id)
    script = replies(scenario)["replies"]
    wire = sorted((STATE / "wire" / run_id).glob("*.json"))
    print(json.dumps(result))
    print(f"wire files: {len(wire)} of {len(script)} in {STATE / 'wire' / run_id}")
    if len(wire) != len(script) or result.get("output") != script[-1]["content"]:
        sys.exit(f"smoke check {scenario} failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Prepare the n8n test instance.")
    parser.add_argument("--smoke", nargs="+", default=[], metavar="SCENARIO", help="for example S2")
    args = parser.parse_args()
    provision()
    for scenario in args.smoke:
        smoke(scenario)
