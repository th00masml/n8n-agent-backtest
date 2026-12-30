"""Run each n8n-agent-backtest command of the README against the test stack.

Usage: python scripts/check_readme.py

Start the stack first: docker compose -f dev/compose.yaml up -d --build
"""

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parents[1]
MODEL_URL = "http://127.0.0.1:8090/v1"  # the fake model server of dev/compose.yaml


def commands(text: str) -> list[str]:
    """Return the lines of the code blocks that start with n8n-agent-backtest."""
    blocks = re.findall(r"^```\w*\n(.*?)^```", text, re.MULTILINE | re.DOTALL)
    lines = [line.strip() for block in blocks for line in block.splitlines()]
    return [line for line in lines if line.startswith("n8n-agent-backtest ")]


def fill(line: str, values: dict[str, str]) -> str:
    """Replace each placeholder, for example WORKFLOW_ID, by its value."""
    return re.sub(r"\b[A-Z][A-Z0-9_]+\b", lambda m: values.get(m[0], m[0]), line)


def main() -> None:
    sys.path.insert(0, str(ROOT / "dev"))
    import capture
    import provision

    provision.provision()
    key = provision.load_key()
    executions = [
        provision.trigger("agent_v3_basic", scenario, f"readme-{scenario}")["executionId"]
        for scenario in ("S2", "S3")
    ]
    with provision.api(key) as client:
        for execution in executions:
            capture.fetch_finished(client, execution)
    ids = provision.json.loads((provision.STATE / "ids.json").read_text(encoding="utf-8"))
    values = {
        "N8N_URL": provision.N8N_URL,
        "WORKFLOW_ID": ids["workflows"]["agent_v3_basic"],
        "EXECUTION_ID": executions[0],
        "MODEL": "contrarian",
        "MODEL_URL": MODEL_URL,
        "RECORDED_MODEL": "fake-1",
        "RECORDED_MODEL_URL": MODEL_URL,
    }
    environment = {**os.environ, "N8N_API_KEY": key, "PYTHONIOENCODING": "utf-8"}
    program = shutil.which("n8n-agent-backtest", path=str(Path(sys.executable).parent))
    if not program:
        sys.exit("n8n-agent-backtest is not installed beside this Python")
    lines = commands((ROOT / "README.md").read_text(encoding="utf-8"))
    # The page runs until someone stops it. tests/unit/test_ui.py covers it.
    lines = [line for line in lines if shlex.split(line)[1] != "ui"]
    if not lines:
        sys.exit("the README has no n8n-agent-backtest command")
    with tempfile.TemporaryDirectory() as folder:
        for line in lines:
            line = fill(line, values)
            print(f"$ {line}", flush=True)
            result = subprocess.run(
                [program, *shlex.split(line)[1:]],
                cwd=folder,
                env=environment,
                capture_output=True,
                encoding="utf-8",
            )
            print(result.stdout + result.stderr, flush=True)
            if result.returncode:
                sys.exit(f"exit code {result.returncode}: {line}")
            if match := re.search(r"^run (\S+) in ", result.stdout, re.MULTILINE):
                values["RUN_ID"] = match[1]
    print(f"{len(lines)} commands, all with exit code 0")


if __name__ == "__main__":
    main()
