"""A page on this computer that does the work of `run`.

The server listens on 127.0.0.1 only. Each request to the API needs the token of the address that
the terminal printed. Keys stay in memory.
"""

import hashlib
import json
import re
import secrets
import sys
import threading
import webbrowser
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import typer
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from n8n_agent_backtest import cli
from n8n_agent_backtest.extract.locate import LANGCHAIN
from n8n_agent_backtest.n8n_api import ApiError, N8nClient
from n8n_agent_backtest.replay import (
    RUNS,
    ReplayError,
    Run,
    Sources,
    Target,
    load_trajectories,
    questions,
    read_skips,
    send,
)
from n8n_agent_backtest.report.build import (
    Price,
    Prices,
    Report,
    ReportError,
    build,
    changed_views,
    show_share,
    write,
)
from n8n_agent_backtest.snapshot import SNAPSHOTS, SnapshotError, snapshot_dir, take_snapshot

PROMPTS = Path(".backtest") / "prompts"
MOST_WITHOUT_QUESTION = 500  # like --max-steps
CONCURRENCY = 4
BODY_LIMIT = 5_000_000
POLICY = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
PAGE_POLICY = f"{POLICY}; script-src 'self'; connect-src 'self'; frame-ancestors 'none'"


class Mistake(Exception):
    """Something that the user can correct."""


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Connect(Body):
    url: str
    key: str


class Load(Body):
    workflow: str
    limit: int = Field(ge=1)


class Baseline(Body):
    model: str
    base_url: str
    key: str = ""


class Change(Body):
    model: str
    base_url: str
    key: str = ""
    repeats: int = Field(ge=1)
    prompt: str | None = None
    baseline: Baseline | None = None
    include_approx: bool = False
    prices: dict[str, Price] | None = None
    confirmed: bool = False


def _clean_key(key: str) -> str:
    key = key.strip()
    if not (key.isascii() and (not key or key.isprintable())):
        raise Mistake("The key has characters that a key cannot have. Copy it again.")
    return key


class Stopped(Exception):
    """The user stopped the run."""


class Job:
    """One run, which goes on in the background."""

    def __init__(
        self, config: dict, targets: list[Target], sources: Sources, prices: Prices | None
    ) -> None:
        self._config, self._targets, self._sources = config, targets, sources
        self._prices = prices
        self._run_id: str | None = None
        self._total = len(questions(sources, targets))
        self.start()

    def start(self) -> None:
        self._stop = threading.Event()
        self._state = {"state": "running", "done": 0, "total": self._total, "failed": 0}
        self._thread = threading.Thread(target=self._work, daemon=True)
        self._thread.start()

    @property
    def status(self) -> dict[str, Any]:
        return self._state

    def stop(self) -> None:
        self._stop.set()

    def join(self) -> None:
        self._thread.join()

    def _work(self) -> None:
        run = None
        try:
            if self._run_id:
                run = Run.resume(self._run_id, self._config)
            else:
                run = Run.create(self._config, self._sources)
                self._run_id = run.folder.name
            self._ask(run)
            end = {"state": "done", "result": _result(run, self._prices)}
        except Stopped:
            end = {"state": "stopped"}
        except ReportError:
            errors = [r["error"] for r in run.results() if r["error"]] if run else []
            last = f" The last error: {errors[-1]}" if errors else ""
            end = {"state": "failed", "error": f"No question was answered.{last}"}
        except (OSError, ReplayError) as error:
            end = {"state": "failed", "error": str(error)}
        except Exception as error:  # without this, the page would wait forever
            end = {"state": "failed", "error": f"{type(error).__name__}: {error}"}
        try:
            done = len(run.answered()) if run else 0
        except (OSError, ReplayError):
            done = self._state["done"]
        if run:
            run.close()
        failed = self._total - done if end["state"] == "done" else 0
        self._state = {
            **{"run_id": self._run_id, "done": done, "total": self._total, "failed": failed},
            **end,
        }

    def _ask(self, run: Run) -> None:
        answered = run.answered()
        asked = [q for q in questions(self._sources, self._targets) if q.key not in answered]

        def progress(counts: Counter) -> None:
            done = len(answered) + counts["answered"]
            self._state = {**self._state, "done": done, "failed": counts["failed"]}
            if self._stop.is_set():
                raise Stopped

        progress(Counter())
        send(run, asked, None, CONCURRENCY, progress)


class Session:
    """What the page knows. There is one for each start of the command."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._n8n: tuple[str, str] | None = None  # address and key
        self._workflow = ""
        self._found: Sources = []
        self._skipped: dict[str, int] = {}
        self._job: Job | None = None

    def close(self) -> None:
        if self._job:
            self._job.stop()
            self._job.join()

    def answer(self, action: str, body: Any) -> dict[str, Any]:
        """Do what the page asks for. These are the only actions."""
        if action == "status":
            return self._job.status if self._job else {"state": "idle"}
        if action == "stop":
            self._known_job().stop()
            return {}
        with self._lock:
            if action == "connect":
                return self._connect(Connect.model_validate(body))
            if action == "load":
                return self._load(Load.model_validate(body))
            if action == "plan":
                return self._plan(Change.model_validate(body))
            if action == "start":
                return self._start(Change.model_validate(body))
            if action == "resume":
                self._not_running()
                self._known_job().start()
                return {}
        raise LookupError(action)

    def _known_job(self) -> Job:
        if not self._job:
            raise Mistake("There is no run.")
        return self._job

    def _not_running(self) -> None:
        if self._job and self._job.status["state"] == "running":
            raise Mistake("A test is running. Stop it first.")

    def _connect(self, body: Connect) -> dict[str, Any]:
        url, key = cli._base_url(body.url.strip()), _clean_key(body.key)
        if not key:
            raise Mistake("The API key is missing. Create one in n8n under Settings, n8n API.")
        try:
            with N8nClient(url, key) as client:
                workflows = [
                    {
                        "id": w["id"],
                        "name": w["name"],
                        "agent": any(n["type"] == f"{LANGCHAIN}agent" for n in w["nodes"]),
                    }
                    for w in client.workflows()
                ]
        except ApiError as error:
            if error.status == 401:
                raise Mistake("n8n refused the key. Copy it again or create a new one.") from error
            if error.status != 403:
                raise
            workflows = None  # the key may read executions, but not list workflows
        self._n8n = url, key
        return {"workflows": workflows}

    def _load(self, body: Load) -> dict[str, Any]:
        if not self._n8n:
            raise Mistake("Connect to n8n first.")
        url, key = self._n8n
        workflow = cli._workflow_id(body.workflow.strip())
        folder = snapshot_dir(url, workflow)
        with N8nClient(url, key) as client:
            filters = {"workflowId": workflow, "status": "success"}
            take_snapshot(client, folder, filters, body.limit)
        cli._extract(workflow)
        rebuilt = cli.TRAJECTORIES / folder.relative_to(SNAPSHOTS)
        sources, skips = load_trajectories([rebuilt]), read_skips(rebuilt)
        ids = {t.execution_id for _, t in sources} | {skip["id"] for skip in skips}
        newest = set(sorted(ids, key=lambda i: (len(i), i))[-body.limit :])
        self._workflow = workflow
        self._found = [(s, t) for s, t in sources if t.execution_id in newest]
        reasons = Counter(skip["reason"] for skip in skips if skip["id"] in newest)
        self._skipped = dict(sorted(reasons.items()))
        grades = Counter(t.fidelity for _, t in self._found)
        return {
            "exact": grades["exact"],
            "approx": grades["approx"],
            "skipped": self._skipped,
            "recorded_models": sorted({t.recorded_model for _, t in self._found} - {None}),
        }

    def _check(self, change: Change) -> tuple[Sources, dict[str, Any], dict[str, Any]]:
        """Return the executions to use, the options of `replay` and the plan for the page."""
        sources = [(s, t) for s, t in self._found if change.include_approx or t.fidelity == "exact"]
        if not sources:
            raise Mistake("Nothing can be replayed with this choice.")
        if change.prompt is not None and not change.prompt.strip():
            raise Mistake("The new system prompt is empty.")
        asked = [change, *([change.baseline] if change.baseline else [])]
        for model in asked:
            _clean_key(model.key)
            if not model.model.strip():
                raise Mistake("Give the name of the model.")
        urls = [cli._endpoint(model.base_url.strip()) for model in asked]
        arguments = {
            "workflow": self._workflow,
            "model": change.model.strip(),
            "base_url": urls[0],
            "api_key_env": None,
            "system_prompt": None,
            "repeats": change.repeats,
            "seed": None,
            "include_approx": change.include_approx,
            "baseline_model": change.baseline.model.strip() if change.baseline else None,
            "baseline_base_url": urls[1] if change.baseline else None,
            "baseline_repeats": change.repeats if change.baseline else None,
            "baseline_api_key_env": None,
            "max_steps": MOST_WITHOUT_QUESTION,
            "concurrency": CONCURRENCY,
        }
        steps = [step for _, t in sources for step in t.steps]
        requests = len(steps) * change.repeats * len(asked)
        cost = None
        prices = [(change.prices or {}).get(model.model.strip()) for model in asked]
        if all(prices) and all(step.usage for step in steps):
            cost = change.repeats * sum(
                price.of(step.usage.input_tokens, step.usage.output_tokens)
                for price in prices
                for step in steps
            )
        plan = {
            "executions": len(sources),
            "steps": len(steps),
            "requests": requests,
            "cost": cost,
            "hosts": list(dict.fromkeys(httpx.URL(url).netloc.decode() for url in urls)),
            "needs_confirmation": requests > MOST_WITHOUT_QUESTION,
        }
        return sources, arguments, plan

    def _plan(self, change: Change) -> dict[str, Any]:
        return self._check(change)[2]

    def _start(self, change: Change) -> dict[str, Any]:
        self._not_running()
        sources, arguments, plan = self._check(change)
        if plan["needs_confirmation"] and not change.confirmed:
            raise Mistake(f"These are {plan['requests']} requests. Confirm them first.")
        if change.prompt is not None:
            arguments["system_prompt"] = str(_store_prompt(change.prompt))
        targets, config = cli._plan(arguments)
        targets[0].key = _clean_key(change.key) or None
        if change.baseline:
            same = targets[0].base_url == targets[1].base_url
            own = _clean_key(change.baseline.key) or None
            targets[1].key = own or (targets[0].key if same else None)
        grades = Counter(t.fidelity for _, t in self._found)
        config["extraction"] = {
            "exact": grades["exact"],
            "approx": grades["approx"],
            "skipped": self._skipped,
        }
        prices = Prices(models=change.prices) if change.prices else None
        self._job = Job(config, targets, sources, prices)
        return {}


def _store_prompt(prompt: str) -> Path:
    """The command line can then continue the run with --system-prompt."""
    data = prompt.encode("utf-8", errors="replace")
    PROMPTS.mkdir(parents=True, exist_ok=True)
    path = PROMPTS / f"{hashlib.sha256(data).hexdigest()[:12]}.txt"
    path.write_bytes(data)
    return path


def _result(run: Run, prices: Prices | None) -> dict[str, Any]:
    report = build(run, False, prices)
    write(run.folder, report, True)
    data = report.data
    grades = []
    for grade, sides in data["grades"].items():
        shown: dict[str, Any] = {"grade": grade}
        for name in ("candidate", "baseline"):
            side = sides[name]
            shown[name] = side and {
                "model": data["run"][name]["model"],
                "agreement": show_share(side["metrics"]["step_agreement"]),
                "cost": side["cost"]["price"],
            }
        grades.append(shown)
    candidates = [sides["candidate"] for sides in data["grades"].values()]
    return {
        "changed": len(data["changed_steps"]),
        "answers": sum(side["answers"] for side in candidates),
        "executions": sum(side["executions"] for side in candidates),
        "repeats": data["run"]["candidate"]["repeats"],
        "new_prompt": data["run"]["candidate"]["system_prompt"] == "replaced",
        "grades": grades,
        "groups": _groups(report),
    }


def _groups(report: Report) -> list[dict[str, Any]]:
    """Put changes of the same kind together, the most frequent first."""
    groups: dict[str, dict[str, Any]] = {}
    for step in changed_views(report):
        for answer in step["answers"]:
            title = group_title(_tools(step["recorded"]), _tools(answer))
            group = groups.setdefault(title, {"title": title, "count": 0, "cases": []})
            repeats = len(answer["repeats"].split(","))
            group["count"] += repeats
            group["cases"].append(
                {
                    "execution_id": step["execution_id"],
                    "step": step["index"],
                    "repeats": repeats,
                    "recorded": step["recorded"],
                    "answer": answer,
                }
            )
    return sorted(groups.values(), key=lambda group: -group["count"])


def _tools(message: dict[str, Any]) -> list[str]:
    return sorted({call["name"] for call in message["calls"]})


def group_title(recorded: list[str], new: list[str]) -> str:
    old, now = ", ".join(recorded), ", ".join(new)
    if recorded == new:
        return f"Called {now} with other arguments" if new else "Another form of the final answer"
    if not new:
        return f"Answered where the record called {old}"
    if not recorded:
        return f"Called {now} where the record answered"
    return f"Called {now} where the record called {old}"


# The server


def read_asset(name: str) -> str:
    return (files(__name__) / name).read_text("utf-8")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows this option would let two programs share the port.
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, port: int) -> None:
        super().__init__(("127.0.0.1", port), Handler)
        self.token = secrets.token_urlsafe(24)
        self.session = Session()

    @property
    def address(self) -> str:
        # A browser does not send the part after # to a server.
        return f"http://127.0.0.1:{self.server_port}/#{self.token}"


class Handler(BaseHTTPRequestHandler):
    server: Server

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if not self._own_name():
            self._error(403, "Open the address that the terminal printed.")
        elif url.path == "/":
            self._send(200, "text/html", read_asset("page.html"), PAGE_POLICY)
        elif url.path == "/app.js":
            self._send(200, "text/javascript", read_asset("app.js"), PAGE_POLICY)
        elif match := re.fullmatch(r"/report/([\w-]+)", url.path):
            path = RUNS / match[1] / "report.html"
            if not self._knows((parse_qs(url.query).get("token") or [""])[0]):
                self._error(403, "Open the report from the page.")
            elif path.is_file():
                self._send(200, "text/html", path.read_text("utf-8"), POLICY)
            else:
                self._error(404, "There is no such report.")
        else:
            self._error(404, "There is no such page.")

    def do_POST(self) -> None:
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or int(length) > BODY_LIMIT:
            return self._error(400, "The request is too large.")
        raw = self.rfile.read(int(length))
        if not self._own_name() or not self._knows(self.headers.get("X-Token", "")):
            return self._error(403, "Open the address that the terminal printed.")
        try:
            action = self.path.removeprefix("/api/")
            answer = self.server.session.answer(action, json.loads(raw))
        except LookupError:
            self._error(404, "There is no such action.")
        except ValidationError as error:
            first = error.errors()[0]
            self._error(400, f"{'.'.join(map(str, first['loc'])) or 'request'}: {first['msg']}")
        except (cli.Failure, typer.BadParameter) as error:
            self._error(400, error.message)
        except (ApiError, Mistake, OSError, ReplayError, SnapshotError, ValueError) as error:
            self._error(400, str(error))
        else:
            self._send(200, "application/json", json.dumps(answer), POLICY)

    def _own_name(self) -> bool:
        """Refuse web sites that point their own name at this computer."""
        return self.headers.get("Host", "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost")

    def _knows(self, token: str) -> bool:
        return secrets.compare_digest(token.encode(), self.server.token.encode())

    def _error(self, status: int, message: str) -> None:
        self._send(status, "application/json", json.dumps({"error": message}), POLICY)

    def _send(self, status: int, kind: str, text: str, policy: str) -> None:
        data = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Security-Policy", policy)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        """Print nothing. The address of a report has the token in it."""


def make_server(port: int) -> Server:
    return Server(port)


def serve(server: Server, open_browser: bool) -> None:
    if open_browser:
        webbrowser.open(server.address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.session.close()
