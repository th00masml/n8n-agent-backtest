"""Send the recorded questions to another model and store its answers."""

import json
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import httpx

from n8n_agent_backtest.extract.parser import with_instructions
from n8n_agent_backtest.n8n_api import retry_wait
from n8n_agent_backtest.schema import Message, Step, Trajectory, Usage
from n8n_agent_backtest.wire import build_request

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

RUNS = Path(".backtest") / "runs"
TIMEOUT = 120
CONNECT_TIMEOUT = 10
RETRIES = 3
# Every other request would fail in the same way.
FATAL = {401: "check the API key", 402: "check the credit", 404: "check the model and the URL"}
# These settings can change when a run is resumed.
CHANGEABLE = {"max_steps", "concurrency", "api_key_env", "baseline_api_key_env"}


CONFIG_KEYS = {
    *("run_id", "started_at", "tool_version", "git_commit", "arguments", "system_prompt"),
    *("endpoint_host", "baseline_endpoint_host", "without_temperature"),
}
ARGUMENT_KEYS = {
    *("workflow", "model", "repeats", "seed", "baseline_model", "baseline_repeats"),
}
RESULT_KEYS = {
    *("side", "source", "execution_id", "step", "repeat", "message", "usage", "error"),
}
UNUSABLE = (AttributeError, IndexError, KeyError, RecursionError, TypeError, ValueError)


class ReplayError(Exception):
    """The run cannot start or go on."""


@dataclass
class Target:
    """A model to ask."""

    side: str  # "candidate" or "baseline"
    model: str
    base_url: str
    repeats: int
    key: str | None = field(default=None, repr=False)
    system_prompt: str | None = None


@dataclass
class Question:
    target: Target
    source: str  # <n8n host>/<workflow id>
    trajectory: Trajectory
    step: Step
    repeat: int

    @property
    def key(self) -> tuple:
        return self.target.side, self.source, self.trajectory.execution_id, *self.position

    @property
    def position(self) -> tuple[int, int]:
        return self.step.index, self.repeat


Sources = list[tuple[str, Trajectory]]


@contextmanager
def _reading(path: Path) -> Iterator[None]:
    try:
        yield
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        raise ReplayError(f"cannot read {path}: {type(error).__name__}: {error}") from error


def load_trajectories(folders: list[Path]) -> Sources:
    sources = []
    for folder in folders:
        for path in sorted(folder.glob("*.json"), key=lambda p: (len(p.stem), p.stem)):
            with _reading(path):
                trajectory = Trajectory.model_validate_json(path.read_bytes())
            sources.append((f"{folder.parent.name}/{folder.name}", trajectory))
    return sources


def read_skips(folder: Path) -> list[dict[str, str]]:
    path = folder / "skips.jsonl"
    if not path.is_file():
        return []
    with _reading(path):
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def questions(sources: Sources, targets: list[Target]) -> list[Question]:
    return [
        Question(target, source, trajectory, step, repeat)
        for target in targets
        for repeat in range(target.repeats)
        for source, trajectory in sources
        for step in trajectory.steps
    ]


class Run:
    """The folder of one replay. Nothing in it is ever deleted."""

    def __init__(self, folder: Path, config: dict[str, Any]) -> None:
        self.folder, self.config = folder, config
        self._lock = threading.Lock()
        self.stopped = threading.Event()  # no more requests
        # The system frees this lock when the process ends, also when it is killed.
        self._in_use = (folder / "lock").open("ab")
        try:
            if sys.platform == "win32":
                msvcrt.locking(self._in_use.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(self._in_use, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.close()
            raise ReplayError(f"another process works on run {folder.name}") from error

    def close(self) -> None:
        self._in_use.close()

    @classmethod
    def create(cls, config: dict[str, Any], sources: Sources) -> "Run":
        now = datetime.now(UTC)
        name = f"{now:%Y%m%d-%H%M%S}"
        RUNS.mkdir(parents=True, exist_ok=True)
        folder, number = RUNS / name, 1
        while True:
            try:
                folder.mkdir()
                break
            except FileExistsError:
                number += 1
                folder = RUNS / f"{name}-{number}"
        lines = [
            json.dumps({"source": source, "trajectory": t.model_dump(mode="json")}) + "\n"
            for source, t in sources
        ]
        (folder / "trajectories.jsonl").write_text("".join(lines), encoding="utf-8")
        run = cls(
            folder,
            {
                "run_id": folder.name,
                "started_at": now.isoformat(timespec="seconds").replace("+00:00", "Z"),
                "tool_version": version("n8n-agent-backtest"),
                "git_commit": _git_commit(),
                **config,
                "without_temperature": [],
            },
        )
        run._write_config()
        return run

    @classmethod
    def open(cls, run_id: str) -> "Run":
        path = RUNS / run_id / "config.json"
        if not path.is_file():
            raise ReplayError(f"there is no run {run_id} in {RUNS}")
        with _reading(path):
            stored = json.loads(path.read_text(encoding="utf-8"))
            missing = CONFIG_KEYS - stored.keys() | ARGUMENT_KEYS - stored["arguments"].keys()
            if missing:
                raise ValueError(f"{sorted(missing)} missing")
        return cls(path.parent, stored)

    @classmethod
    def resume(cls, run_id: str, config: dict[str, Any]) -> "Run":
        """Open a run. Its settings must be the same, or its results would mix two questions."""
        run = cls.open(run_id)
        old = {**run.config["arguments"], "text of system_prompt": run.config["system_prompt"]}
        new = {**config["arguments"], "text of system_prompt": config["system_prompt"]}
        changed = sorted(k for k in new if k not in CHANGEABLE and new[k] != old.get(k))
        if changed:
            run.close()
            raise ReplayError(f"run {run_id} was started with another value of {changed}")
        return run

    def sources(self) -> Sources:
        path = self.folder / "trajectories.jsonl"
        with _reading(path):
            return [
                (line["source"], Trajectory.model_validate(line["trajectory"]))
                for line in map(json.loads, path.read_text(encoding="utf-8").splitlines())
            ]

    def answered(self) -> set[tuple]:
        return {
            (r["side"], r["source"], r["execution_id"], r["step"], r["repeat"])
            for r in self.results()
            if r["error"] is None
        }

    def results(self) -> Iterator[dict]:
        path = self.folder / "results.jsonl"
        if not path.is_file():
            return
        for line in path.read_text(encoding="utf-8", errors="replace").split("\n"):
            try:
                result = json.loads(line)
            except ValueError:  # the end of the file, or a line cut off when the run was killed
                continue
            if not isinstance(result, dict) or RESULT_KEYS - result.keys():
                raise ReplayError(f"cannot read {path}: a line is not a result: {line[:80]}")
            yield result

    def add(self, result: dict[str, Any]) -> None:
        with self._lock, (self.folder / "results.jsonl").open("ab+") as file:
            if file.tell():
                file.seek(-1, 2)
                if file.read() != b"\n":  # a line cut off when the run was killed
                    file.write(b"\n")
            file.write(json.dumps(result).encode() + b"\n")

    def sends_temperature(self, side: str) -> bool:
        return side not in self.config["without_temperature"]

    def stop_temperature(self, side: str) -> None:
        with self._lock:
            if side not in self.config["without_temperature"]:
                self.config["without_temperature"].append(side)
                self._write_config()

    def _write_config(self) -> None:
        new = self.folder / "config.json.new"
        new.write_text(json.dumps(self.config, indent=2) + "\n", encoding="utf-8")
        new.replace(self.folder / "config.json")


def _git_commit() -> str | None:
    """Return the commit of this tool, or None if it was not started from its repository."""

    def git(*arguments: str) -> str | None:
        command = ["git", "-C", str(Path(__file__).parent), *arguments]
        try:
            result = subprocess.run(command, capture_output=True, text=True, check=False)
        except OSError:
            return None
        return result.stdout.strip() if result.returncode == 0 else None

    # An installed copy can lie inside the repository of another project.
    if git("ls-files", "--error-unmatch", Path(__file__).name) is None:
        return None
    return git("describe", "--always", "--dirty", "--abbrev=40", "--exclude=*")


def send(
    run: Run,
    asked: list[Question],
    seed: int | None,
    concurrency: int,
    progress: Callable[[Counter], None] = lambda counts: None,
) -> Counter:
    """Ask all questions and store each answer at once. Return counts of answered and failed.

    `progress` gets the counts after each answer. If it raises an exception, no more are sent.
    """
    counts: Counter[str] = Counter()
    with httpx.Client(timeout=httpx.Timeout(TIMEOUT, connect=CONNECT_TIMEOUT)) as http:
        pool = ThreadPoolExecutor(concurrency)
        try:
            waiting = {pool.submit(_ask, http, run, question, seed) for question in asked}
            while waiting:
                # Windows handles Ctrl+C only between two waits.
                done, waiting = wait(waiting, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in done:
                    counts["answered" if future.result() else "failed"] += 1
                    progress(counts)
        finally:
            run.stopped.set()
            # Requests in flight may cost money, so wait for their answers.
            pool.shutdown(wait=True, cancel_futures=True)
    return counts


def _ask(http: httpx.Client, run: Run, question: Question, seed: int | None) -> bool:
    target = question.target
    body = _body(question, seed)
    if not run.sends_temperature(target.side):
        del body["temperature"]
    response, latency, error = _post(http, run.stopped, target, body)
    if response is not None and _rejects_temperature(response) and "temperature" in body:
        del body["temperature"]
        response, latency, error = _post(http, run.stopped, target, body)
        if response is not None and response.is_success:
            run.stop_temperature(target.side)
    data = message = usage = None
    # Mask before the cut, or a part of the key could stay.
    text = "" if response is None else _mask(response.text, target.key)[:500]
    if response is not None and response.is_success:
        try:
            data = response.json()
            message, usage = _message(data), _usage(data)
        except UNUSABLE:
            error = f"unusable answer: {text}"
            data = _mask(data, target.key)
    elif response is not None:
        error = f"HTTP {response.status_code}: {text}"
    run.add(
        {
            "side": target.side,
            "model": target.model,
            "source": question.source,
            "execution_id": question.trajectory.execution_id,
            "step": question.step.index,
            "repeat": question.repeat,
            "temperature": body.get("temperature"),
            "message": message,
            "usage": usage,
            "latency_s": latency,
            "error": error,
            "response": data,
        }
    )
    if response is not None and response.status_code in FATAL:
        hint = FATAL[response.status_code]
        raise ReplayError(f"{target.model} at {target.base_url}: {error} ({hint})")
    return error is None


def _mask(value: Any, key: str | None) -> Any:
    """Return the value without the key, which a server can repeat in its errors."""
    if not key:
        return value
    if isinstance(value, dict):
        return {name: _mask(item, key) for name, item in value.items()}
    if isinstance(value, list):
        return [_mask(item, key) for item in value]
    return value.replace(key, "***") if isinstance(value, str) else value


def _body(question: Question, seed: int | None) -> dict[str, Any]:
    step, prompt = question.step, question.target.system_prompt
    if prompt is not None:
        step = step.model_copy(update={"context": _with_system_prompt(step, prompt)})
    overrides = {"temperature": 0} | ({} if seed is None else {"seed": seed})
    return build_request(step, question.trajectory.tools, question.target.model, overrides)


def _with_system_prompt(step: Step, prompt: str) -> list[Message]:
    # A system message that comes from the chat history stays.
    replace = step.own_system_text and step.context[0].role == "system"
    old, rest = (step.context[0], step.context[1:]) if replace else (None, step.context)
    text = with_instructions(prompt, old.content or "") if old else prompt
    return [Message(role="system", content=text), *rest]


def _rejects_temperature(response: httpx.Response) -> bool:
    if response.status_code != 400:
        return False
    text = response.text
    try:
        error = response.json()["error"]
        # Other fields can repeat the question or the answer of the model.
        text = f"{error['message']} {error.get('param')}"
    except UNUSABLE:
        pass
    return re.search(r"\btemperature\b", text, re.IGNORECASE) is not None


def _post(
    http: httpx.Client, stopped: threading.Event, target: Target, body: dict[str, Any]
) -> tuple[httpx.Response | None, float | None, str | None]:
    """Return the answer with its latency, or the reason why there is none."""
    url = f"{target.base_url}/chat/completions"
    headers = {"Authorization": f"Bearer {target.key}"} if target.key else {}
    for attempt in range(RETRIES + 1):
        if stopped.is_set():
            return None, None, "the run was stopped"
        start = time.perf_counter()
        last = attempt == RETRIES
        try:
            response = _receive(http, url, body, headers)
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:
            if last:
                raise ReplayError(f"cannot reach {target.base_url}: {error}") from error
            pause = 2.0**attempt
        except httpx.TimeoutException:
            return None, None, f"no answer within {TIMEOUT} seconds"
        except httpx.HTTPError as error:
            if last:
                return None, None, f"{type(error).__name__}: {error}"
            pause = 2.0**attempt
        else:
            latency = round(time.perf_counter() - start, 3)
            if last or not (response.status_code == 429 or response.status_code >= 500):
                return response, latency, None
            pause = min(retry_wait(response, attempt), TIMEOUT)
        _sleep(stopped, pause)
    raise AssertionError("unreachable")


def _receive(http: httpx.Client, url: str, body: dict, headers: dict) -> httpx.Response:
    """Return the whole answer. The limit of httpx alone starts again with each byte."""
    end = time.perf_counter() + TIMEOUT
    chunks = []
    with http.stream("POST", url, json=body, headers=headers) as response:
        for chunk in response.iter_raw():
            chunks.append(chunk)
            if time.perf_counter() > end:
                raise httpx.ReadTimeout("the answer is not complete")
    return httpx.Response(response.status_code, headers=response.headers, content=b"".join(chunks))


def _sleep(stopped: threading.Event, seconds: float) -> None:
    stopped.wait(seconds)


def _message(data: Any) -> dict[str, Any]:
    """Return the answer in the form of `Message`. Arguments that are no JSON stay text."""
    choice = data["choices"][0]
    # Gateways report a failed provider in this way, together with HTTP 200.
    if data.get("error") or choice.get("error") or choice.get("finish_reason") == "error":
        raise ValueError("the provider failed")
    message = choice["message"]
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(part.get("text") or "" for part in content)
    calls = message.get("tool_calls") or []
    if not all(isinstance(text, str) for text in (content or "", *(_name(c) for c in calls))):
        raise TypeError("the content or a tool name is not a text")
    return {
        "content": content or None,
        "tool_calls": [
            {
                "id": call.get("id"),
                "name": _name(call),
                "arguments": _arguments(call["function"].get("arguments")),
            }
            for call in calls
        ],
    }


def _name(call: dict[str, Any]) -> Any:
    return call["function"]["name"]


def _arguments(value: Any) -> Any:
    if not value:  # some servers write no arguments as empty text
        return {}
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (RecursionError, ValueError):
        return value


def _usage(data: dict[str, Any]) -> dict[str, Any] | None:
    usage = data.get("usage") or {}
    tokens = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if None in tokens:
        return None
    return Usage(input_tokens=tokens[0], output_tokens=tokens[1], estimated=False).model_dump()
