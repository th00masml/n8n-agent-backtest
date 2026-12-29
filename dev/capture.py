"""Run scenarios through n8n and save each execution beside its wire log.

Usage: python dev/capture.py [--workflow agent_v3_basic] [--fixture v3-basic]
                             [--scenarios S1 S2 ...] [--repeats 3]

Run dev/provision.py first. An existing fixture directory is never overwritten.
"""

import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path

import httpx
from provision import DEV, STATE, api, check, load_key, trigger

FIXTURES = DEV.parent / "tests" / "fixtures"


def n8n_tag() -> str:
    compose = (DEV / "compose.yaml").read_text(encoding="utf-8")
    return re.search(r"n8nio/n8n:(\S+)", compose)[1]


def fetch_finished(client: httpx.Client, execution_id: str, timeout: float = 30) -> dict:
    """n8n saves the execution shortly after the webhook has answered."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/executions/{execution_id}", params={"includeData": "true"})
        if response.status_code != 404:
            execution = check(response)
            if execution["stoppedAt"] and execution["status"] not in ("new", "running", "waiting"):
                return execution
        time.sleep(0.2)
    sys.exit(f"execution {execution_id} did not finish within {timeout:.0f} s")


def capture(
    client: httpx.Client, workflow: str, scenario: str, k: int, started: int, target: Path
) -> None:
    # The run id is unique, so files of an earlier capture cannot mix with this one.
    # All scenarios of one repeat share a chat session.
    run_id = f"{scenario}-{k}-{started}"
    result = trigger(workflow, scenario, run_id, session=f"{k}-{started}")
    execution = fetch_finished(client, result["executionId"])
    (target / "wire").mkdir(parents=True)
    text = json.dumps(execution, indent=2, ensure_ascii=False) + "\n"
    (target / "execution.json").write_text(text, encoding="utf-8", newline="\n")
    wire = sorted((STATE / "wire" / run_id).glob("*.json"))
    for path in wire:
        shutil.copyfile(path, target / "wire" / path.name)
    print(
        f"{target.name}: execution {execution['id']} {execution['status']}, {len(wire)} wire files"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Save executions and wire logs as fixtures.")
    parser.add_argument("--workflow", default="agent_v3_basic")
    parser.add_argument("--fixture", default="v3-basic")
    parser.add_argument("--scenarios", nargs="+", default=["S1", "S2", "S3", "S4", "S5", "S6"])
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()

    root = FIXTURES / f"n8n-{n8n_tag()}" / args.fixture
    jobs = [(s, k, root / f"{s}-{k}") for s in args.scenarios for k in range(1, args.repeats + 1)]
    if existing := [str(target) for _, _, target in jobs if target.exists()]:
        sys.exit("already captured, delete to capture again:\n" + "\n".join(existing))
    key = load_key()
    if not key:
        sys.exit("no valid API key, run dev/provision.py first")
    started = int(time.time())
    with api(key) as client:
        for scenario, k, target in jobs:
            capture(client, args.workflow, scenario, k, started, target)


if __name__ == "__main__":
    main()
