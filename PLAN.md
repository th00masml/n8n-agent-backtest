# n8n-retrace: implementation plan

> The project is now called `n8n-agent-backtest`, see `docs/decisions.md`. This plan keeps the name it was written with.

> **For the executing agent.** Work through the tasks in order. Every step is a checkbox: tick it when its check passes. If you have the superpowers plugin, run this plan with `superpowers:executing-plans` or `superpowers:subagent-driven-development`.

**Goal.** Build a command-line tool that turns the execution history of an n8n AI Agent workflow into a regression test. The tool replays each recorded model decision against a new prompt or a different model. It reports which decisions changed.

**Why.** n8n's own evaluations need a hand-built dataset and an evaluation trigger inside the workflow. On self-hosted n8n, metric-based evaluations require an Enterprise licence. A registered Community instance gets them for one workflow (n8n docs, December 2026). This tool reads data every n8n user already stores: past executions.

**Stages.**

1. `snapshot` downloads executions.
2. `extract` rebuilds what the model saw and did.
3. `replay` asks another model the same questions.
4. `report` counts the changed decisions.

**Stack.** Python 3.12, `httpx`, `pydantic` v2, `typer`, `jinja2`. Tests use `pytest`, `respx` and `ruff`. Docker Compose runs the test stack only.

---

## 1. Terms

| Term | Meaning |
|---|---|
| Execution | One run of an n8n workflow, with its stored run data. |
| Sub-node | A node attached to the agent: chat model, tool or memory. |
| Step | One model call inside an execution. The model calls tools or gives the final answer. |
| Trajectory | The ordered steps of one execution, in a provider-neutral form. |
| Teacher-forced replay | Replay of one step with the recorded history as context, recorded tool results included. No tool runs again. |
| Wire log | The HTTP request bodies n8n sent to the model. A fake model server in the test stack captures them. |
| Fidelity | How closely a rebuilt request matches the wire log. |
| Noise floor | How often the recorded model agrees with itself on replay. |

## 2. Scope of v0.1

**In scope**

- AI Agent node versions 3 and 3.1 first. Versions 1 to 2.3 follow in Task 6.
- One input item per execution. Text only.
- Tools: any node used as a tool with `$fromAI` parameters, Code Tool, Calculator.
- Simple Memory (chat history).
- Replay against any OpenAI-compatible `/chat/completions` endpoint.

**Out of scope**

- Running tools again.
- Scoring the text of final answers. The report shows both texts side by side.
- LLM judges.
- A dashboard or a hosted service.
- Sub-agents (Agent Tool), human-approval tools, binary inputs, multi-item runs, provider thinking blocks.
- A built-in price table.
- Wrapping n8n's own evaluation runs.

## 3. Defaults chosen for the owner

- Name: `n8n-retrace`. The owner checks PyPI and GitHub for collisions before release.
- Licence: Apache-2.0.
- Distribution: a Python package plus a Docker image.
- Local state: `.retrace/` in the working directory. Git ignores it.
- Demo models: two local tool-calling models (Task 11).

To change a default, edit this section before Task 0.

## 4. Rules for the agent

1. Commit after every passing step. One topic per commit. Use an imperative subject line. Add no `Co-Authored-By` trailer and no AI attribution.
2. Stay local. The owner pushes, publishes and posts. Your last action is a local tag.
3. n8n source is under the Sustainable Use License. Read it for facts. Write your own code. Copy no n8n code, tests or workflow files into this repository.
4. Commit synthetic data only. Real execution data stays in `.retrace/`.
5. Write all scripts in Python. Every command must run from Windows PowerShell and from Linux.
6. Keep every replay run. Delete nothing under `runs/` or `.retrace/runs/`.
7. Use the dependencies listed above. If you add one, record the reason in `docs/decisions.md`.
8. Local model endpoints cost nothing. Before the first paid API call, stop and ask the owner.
9. If this plan disagrees with the pinned n8n tag, trust the tag. Update `docs/execution-schema.md` and continue.
10. If Docker is missing, Gate 1 fails, or a task needs a paid call or scope beyond v0.1, stop and ask the owner.
11. Write the README and docs as plain statements. Put commands first. Give every percentage with its N. Use no marketing adjectives, no emoji and no em dashes.

## 5. Facts read from n8n source

Source: `n8n-io/n8n`, branch `master`, version 3.8.0, commit `f49d3efb`, 29 December 2026. Confirm each fact on the image tag you pin.

**Public API** (`packages/cli/src/public-api/v1/`)

- Base path `/api/v1`. Auth header `X-N8N-API-KEY`.
- `GET /executions` accepts `workflowId`, `status`, `startedAfter`, `startedBefore`, `limit` (default 100, maximum 250), `cursor`, `includeData`, `ignoreDataSizeLimit` and `redactExecutionData`. It returns `{ data, nextCursor }`. Scope: `execution:list`.
- `GET /executions/{id}` accepts the same three data flags. Scope: `execution:read`.
- With `includeData=true`, an execution also carries `data`, `workflowData` and `customData`. `workflowData` is the workflow as saved when the execution ran. `workflowVersionId` names that version.
- If run data exceeds `EXECUTIONS_DATA_MAX_DISPLAY_SIZE` (default 100 MB), the API returns `dataTooLargeToDisplay: true` and empty `data`. `ignoreDataSizeLimit=true` overrides this.
- A redacted execution carries `data.redactionInfo.isRedacted`. Reveal needs `redactExecutionData=false` and the scope `execution:reveal`. Workflow redaction policies: `none`, `manual-only`, `non-manual`, `all`.
- The API can answer 429.
- Execution `mode` values include `webhook`, `trigger`, `chat`, `manual`, `evaluation` and `agent`.

**Retention defaults** (`packages/@n8n/config/src/configs/executions.config.ts`)

- n8n saves successful and failed production executions. Each workflow can override this.
- Pruning is on. n8n deletes executions older than 336 hours, or beyond 10,000 stored.

**What the chat-model sub-node records** (`packages/@n8n/ai-utilities/src/utils/n8n-llm-tracing.ts`)

- Input per model call: `{ messages, estimatedTokens, options }`. `messages` is a list of strings: LangChain flattens the prompt to plain text before n8n stores it.
- Output per model call: `{ response: { generations }, tokenUsage }`. If the provider reports no usage, n8n stores `tokenUsageEstimate`.
- `toRunDataGeneration` keeps `text` and `generationInfo` only. It drops the structured message and its `tool_calls`.
- Task metadata holds `tracing` keys: `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`.

**How the agent runs** (`packages/@n8n/nodes-langchain/nodes/agents/Agent/`)

- Node versions 1 to 2.3 use `AgentV2`. Versions 3 and 3.1 use `AgentV3`. New agents default to 3.1.
- `AgentV3` runs once per tool round. It returns a request to the engine. The engine runs the tool nodes and resumes the agent.
- Each requested action holds `nodeName`, `input`, `id` (the tool call id) and `metadata` with `toolName`, `itemIndex` and `modelText` (`packages/@n8n/nodes-langchain/utils/agent-execution/createEngineRequests.ts`).
- The engine writes a run entry for each tool node with `inputOverride.ai_tool`. The resumed agent run gets `metadata.subNodeExecutionData` (`packages/core/src/execution-engine/requests-response.ts`).
- The agent output item is `{ output }`. With the node option `returnIntermediateSteps` on, it also holds `intermediateSteps`.
- Prompt order: system message, optional formatting instructions, chat history, user input, earlier tool calls with their results (`agents/ToolsAgent/common.ts`, function `prepareMessages`).
- A connected output parser adds a tool named `format_final_json_response`.
- Memory calls land on the `ai_memory` connection. `loadMemoryVariables` records `{ action, chatHistory }` (`packages/@n8n/ai-utilities/src/utils/log-wrapper.ts`).

**Tools**

- Tool name: the node name with each run of characters outside `[a-zA-Z0-9_-]` replaced by `_`, cut at 64 characters (`packages/workflow/src/tool-helpers.ts`).
- Tool schema: n8n collects `$fromAI(...)` calls from the node parameters (`packages/workflow/src/from-ai-parse-utils.ts`). A node without them becomes a tool with one string input.
- The OpenAI Chat Model node has a `responsesApiEnabled` parameter. Set it to `false` in fixtures so the node calls `/chat/completions`.

**Bootstrap of a test instance**

- Image: `docker.n8n.io/n8nio/n8n`.
- Owner from environment: `N8N_INSTANCE_OWNER_MANAGED_BY_ENV=true`, with `N8N_INSTANCE_OWNER_EMAIL`, `_FIRST_NAME`, `_LAST_NAME` and `_PASSWORD_HASH` (bcrypt).
- Login: `POST /rest/login` with `{ emailOrLdapLoginId, password }`. API key: `POST /rest/api-keys` with `{ label, scopes, expiresAt }`. Both routes are internal. Confirm them on the pinned tag.
- The public API creates credentials and workflows, and activates workflows. The container CLI offers `import:workflow`, `import:credentials` and `publish:workflow`.
- Health: `GET /healthz/readiness`.
- Reference workflows for node parameter shapes: `packages/@n8n/nodes-langchain/nodes/agents/Agent/test/integration/workflows/`. Read them. Rule 3 applies.

**Consequence.** The chat-model record alone cannot rebuild a request. You assemble each request from four sources:

1. The flattened prompt of the first model call gives the resolved system and user text.
2. The `ai_memory` record gives the chat history.
3. Tool node runs and `subNodeExecutionData` give the tool calls and results of each round.
4. `workflowData` gives the tool definitions.

The wire log then proves or disproves the assembly. That check is Gate 1.

## 6. Design

### 6.1 Data model

```python
class ToolSpec(BaseModel):
    name: str                 # the name the model saw
    node_name: str            # the n8n node behind it
    description: str
    parameters: dict          # JSON Schema
    provenance: Literal["declared", "inferred"]

class ToolCall(BaseModel):
    id: str | None
    name: str
    arguments: dict

class Message(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[ToolCall] = []
    tool_call_id: str | None = None

class Usage(BaseModel):
    input_tokens: int
    output_tokens: int
    estimated: bool

class Step(BaseModel):
    index: int                # model call number inside the execution
    context: list[Message]    # everything the model saw before it answered
    expected: Message         # what the recorded model answered
    tool_choice: str | None = None
    usage: Usage | None = None

class Trajectory(BaseModel):
    schema_version: int = 1
    execution_id: str
    workflow_id: str
    workflow_version_id: str | None
    agent_node: str
    agent_type_version: float
    recorded_model: str | None
    mode: str
    started_at: datetime
    tools: list[ToolSpec]
    steps: list[Step]
    fidelity: Literal["exact", "approx"]
    fidelity_notes: list[str] = []
```

### 6.2 Fidelity grades

- `exact`: every part of the request comes from recorded data. The matching fixture class passes the wire-log check.
- `approx`: the extractor inferred one part or more. Example: a tool schema rebuilt from observed arguments.
- Skipped: the extractor cannot rebuild the request. It writes one line to `skips.jsonl` with a reason code.

Reason codes: `redacted`, `too_large`, `no_agent`, `unsupported_agent_version`, `multi_item`, `binary_input`, `sub_agent`, `hitl`, `thinking_blocks`, `prompt_boundary_ambiguous`, `missing_run_data`.

The report gives results per grade. It keeps `exact` and `approx` in separate numbers.

### 6.3 Metrics

The unit is the step.

- **Type match.** The candidate made the same type of move as the record: a tool call or a final answer.
- **Tool match.** The candidate called the same set of tool names.
- **Argument match.** Each matched call has equal arguments in canonical JSON form: sorted keys, Unicode normal form NFC, `1` equal to `1.0`. `--args-compare loose` also ignores case and outer whitespace.
- **Step agreement.** Type match, tool match and argument match all hold. For a final-answer step, type match alone counts.
- **Trajectory agreement.** Every step of the execution agrees. Under teacher forcing, the candidate then follows the recorded path from start to end.
- **First divergence.** The index of the first disagreeing step.
- **Noise floor.** Step agreement of the recorded model replayed against its own record.
- **Cost.** Recorded tokens against candidate tokens. If the user supplies `prices.yaml`, the report adds prices.

Print every percentage with its N and a 95% interval. Compute the interval by bootstrap: resample executions with replacement 2,000 times, seed 0, and take percentiles 2.5 and 97.5. Below 10 executions, print the counts alone.

The tool reports changes. It makes no claim about which side is right.

### 6.4 Commands

```
n8n-retrace snapshot --url URL --workflow ID [--since ISO] [--until ISO] [--status success]
                     [--limit 200] [--reveal] [--allow-large]
n8n-retrace extract  --workflow ID
n8n-retrace inspect  EXECUTION_ID
n8n-retrace replay   --workflow ID --model NAME --base-url URL [--api-key-env VAR]
                     [--system-prompt FILE] [--repeats K] [--seed N] [--include-approx]
                     [--baseline-model NAME --baseline-base-url URL --baseline-repeats K]
                     [--max-steps 500] [--concurrency 4] [--run-id ID]
n8n-retrace report   RUN_ID [--args-compare strict|loose] [--fail-under 0.90]
                     [--prices FILE] [--no-content]
n8n-retrace run      # snapshot, extract, replay and report in one call
```

The n8n API key comes from the environment variable `N8N_API_KEY`. No command accepts a key as an argument. The key needs two scopes: `execution:list` and `execution:read`.

Exit codes: `0` success, `1` agreement below `--fail-under`, `2` usage or configuration error, `3` no replayable execution.

### 6.5 Layout

```
n8n-retrace/
  pyproject.toml  README.md  LICENSE  PLAN.md  Dockerfile  .gitignore
  src/n8n_retrace/
    cli.py  n8n_api.py  snapshot.py  schema.py  wire.py
    replay.py  compare.py  stats.py
    extract/   locate.py  llm_calls.py  tool_rounds.py  prompt.py  tools.py  fromai.py
    report/    build.py  template.html.j2
  dev/
    compose.yaml  provision.py  capture.py  tickets.py
    fakellm/   server.py  scenarios/*.yaml
    workflows/ *.json
    .state/              # ignored: API key, wire logs
  tests/
    unit/  e2e/
    fixtures/n8n-<tag>/<fixture>/<scenario>-<k>/{execution.json,wire/*.json}
  docs/
    decisions.md  execution-schema.md  fidelity.md  how-it-works.md  limits.md
  runs/                  # committed demo runs
  .retrace/              # ignored: snapshots/, trajectories/, runs/
```

## 7. Tasks

### Task 0: Preflight and skeleton

**Files:** `pyproject.toml`, `src/n8n_retrace/__init__.py`, `src/n8n_retrace/cli.py`, `tests/unit/test_cli.py`, `.gitignore`, `LICENSE`, `README.md`, `PLAN.md`, `docs/decisions.md`

- [x] Run `python --version`, `git --version` and `docker compose version`. If Python is below 3.12 or Docker is missing, stop and ask.
- [x] Create the repository and a virtual environment. Install with `pip install -e ".[dev]"`.
- [x] Add a `typer` app with the six commands as stubs. Each stub exits with code 2.
- [x] Copy this plan to `PLAN.md`. Start `docs/decisions.md` with the defaults from section 3.

**Check:** `ruff check .` and `pytest -q` exit 0. `n8n-retrace --help` lists six commands.

**Commit:** `Add project skeleton`

### Task 1: Test stack with a fake model

**Files:** `dev/compose.yaml`, `dev/fakellm/server.py`, `dev/fakellm/scenarios/s1.yaml` to `s6.yaml`, `dev/provision.py`, `dev/workflows/agent_v3_basic.json`

- [x] Pin the newest stable 3.x image tag. Record it in `docs/decisions.md`.
- [x] Write `compose.yaml` with two services: `n8n` and `fakellm`. Set `EXECUTIONS_DATA_PRUNE=false` and the owner variables.
- [x] Write `fakellm`: an OpenAI-compatible server with `GET /v1/models` and `POST /v1/chat/completions`.
- [x] Make `fakellm` choose its reply from the request alone. The user text starts with a tag such as `[S3:run-id]`. The tag names the scenario. The count of assistant messages in the request gives the call number.
- [x] Make `fakellm` write each request body to `dev/.state/wire/<run-id>/<call-number>.json`.
- [x] Add stub tool endpoints to `fakellm`: `GET /stub/orders/{id}` returns JSON, `GET /stub/fail` returns 500.
- [x] Write `agent_v3_basic.json`: Webhook, AI Agent 3.1, Respond to Webhook. The response returns the agent output and `$execution.id`. Set `enableStreaming` to `false`.
- [x] Attach four sub-nodes to the agent: an OpenAI Chat Model pointed at `fakellm`, a Calculator, an HTTP Request tool and a Code Tool. The HTTP Request tool takes a `$fromAI` path parameter. The Code Tool declares its input schema.
- [x] Write `provision.py`: wait for readiness, log in, create an API key, create the credential, import and activate the workflow. Store the key in `dev/.state/n8n.env`.
- [x] Give the key scopes for executions (list, read), workflows (create, activate) and credentials (create). `GET /rest/api-keys/scopes` lists the valid names.
- [x] Script six scenarios:
  - S1: direct answer.
  - S2: one tool call.
  - S3: two tool calls in sequence.
  - S4: two tool calls in one turn.
  - S5: a tool error, then an answer.
  - S6: a user text that contains a line starting with `Human: `.

**Check:** `docker compose -f dev/compose.yaml up -d` and `python dev/provision.py --smoke S2` exit 0. The smoke call writes two wire files.

**Commit:** `Add n8n test stack with scripted fake model`

### Task 2: Capture fixtures and write the schema document

**Files:** `dev/capture.py`, `tests/fixtures/n8n-<tag>/v3-basic/`, `docs/execution-schema.md`

- [x] Write `capture.py`. It triggers each scenario three times and waits for the executions to finish. It downloads each one with `GET /executions/{id}?includeData=true` and copies its wire log beside it.
- [x] Write `docs/execution-schema.md`. For each item below, give the JSON path you observed and one example. If the data lacks an item, write "absent".
  1. Run data root.
  2. Model call input.
  3. Model call output text.
  4. Model name.
  5. Token usage.
  6. Tool call id.
  7. Tool name.
  8. Tool arguments.
  9. Tool result.
  10. Round order, with parallel calls.
  11. Chat history.
  12. Tool description and schema in `workflowData`.
- [x] Answer in `docs/decisions.md`: which source rebuilds the system text, the user text, each assistant tool call and each tool message?

**Check:** 18 fixture directories exist. Each holds `execution.json` and one wire file or more. The schema document covers all 12 items.

**Commit:** `Add v3 fixtures and execution schema notes`

### Task 3: `snapshot`

**Files:** `src/n8n_retrace/n8n_api.py`, `src/n8n_retrace/snapshot.py`, `tests/unit/test_n8n_api.py`, `tests/unit/test_snapshot.py`

- [x] Write failing tests with `respx`: cursor pagination, a 429 followed by success, a redacted execution, an oversized execution, and a second run that downloads nothing.
- [x] Write the client. With `includeData=true`, request 20 executions per page.
- [x] On 429, wait for `Retry-After`. Without that header, double the wait after each failure and add a random delay. Stop after five tries.
- [x] Write raw payloads unchanged to `.retrace/snapshots/<host>/<workflow>/<execution>.json`. Append one line per execution to `index.jsonl`.
- [x] If an execution arrives redacted, record the skip. With `--reveal`, send `redactExecutionData=false`.
- [x] If an execution exceeds the size limit, record the skip. With `--allow-large`, fetch it again with `ignoreDataSizeLimit=true`.

**Check:** unit tests pass. Against the test stack, the first run stores 18 files and the second run stores 0.

**Commit:** `Add snapshot command`

### Task 4: Data model and request builder

**Files:** `src/n8n_retrace/schema.py`, `src/n8n_retrace/wire.py`, `tests/unit/test_wire.py`

- [x] Write the models from section 6.1.
- [x] Write `build_request(step, tools, model, overrides)`. It returns an OpenAI chat-completions body.
- [x] Write `canonicalize(body)`. It parses `function.arguments` strings, sorts keys, and drops `model`, `stream` and sampling parameters. If a wire log forces another rule, add it and give the reason in `docs/fidelity.md`.

**Check:** unit tests pass. They include one hand-written request for each of S1 to S4.

**Commit:** `Add trajectory schema and request builder`

### Task 5: Extractor for agent versions 3 and 3.1

**Files:** `src/n8n_retrace/extract/*.py`, `tests/e2e/test_fidelity.py`, `tests/unit/test_fromai.py`

- [x] Write `tests/e2e/test_fidelity.py`. For each fixture execution and each model call `i`, assert `canonicalize(build_request(step_i)) == canonicalize(wire_i)`. Run it and watch it fail.
- [x] Write one module per source: `llm_calls.py`, `tool_rounds.py`, `prompt.py`, `tools.py`. If a source lacks the data, raise `Skip(reason)`.
- [x] Write `fromai.py` from the n8n documentation of `$fromAI` and from your fixtures. Test it on 12 parameter strings or more.
- [x] Derive tool names with the rule from section 5.
- [x] If the system and user text have more than one possible boundary, raise `Skip("prompt_boundary_ambiguous")`.
- [x] If a wire log shows `tool_choice` or `parallel_tool_calls`, find the node option that sets it. Record it on the step.
- [x] Wire the `extract` and `inspect` commands.

**Check (Gate 1):** the fidelity test passes for all 30 model calls of S1 to S5. S6 passes or lands in `skips.jsonl`. `extract` grades 15 or more of the 18 executions `exact`.

**Commit:** `Add extractor for agent v3 with wire-log fidelity test`

### Gate 1

If one class of mismatch survives three attempts, stop. Write `docs/gate-report.md` with three parts:

1. The differing field and one example.
2. The reason the execution data cannot supply it.
3. The owner's options: grade the class `approx` and continue, add a recording proxy that captures exact requests from now on, or end the project.

### Task 6: Wider coverage

Add one fixture set per item, in this order. For each item: capture, extend the extractor, extend the fidelity test. Give each item one attempt. If the attempt fails, list the item under "Unsupported in v0.1" in `docs/limits.md` and move on.

- [x] 6a. Simple Memory, two turns per session.
- [x] 6b. Agent version 2.2. `AgentV2` runs tools inside the node.
- [x] 6c. Structured Output Parser.
- [x] 6d. Streaming on. Add server-sent events to `fakellm`.
- [x] 6e. A tool with no derivable schema. Infer the schema from observed arguments and grade the trajectory `approx`.

**Check:** the fidelity test passes for 6a and 6b. Items 6c to 6e pass or appear in `docs/limits.md`.

**Commit:** one per item.

### Task 7: `replay`

**Files:** `src/n8n_retrace/replay.py`, `tests/unit/test_replay.py`, `dev/fakellm/scenarios/contrarian.yaml`

- [x] Write `contrarian.yaml`. It changes the reply in 7 chosen steps of S1 to S5.
- [x] Write failing tests against `fakellm`. Self-replay of S1 to S5 gives 30 agreeing steps of 30. The contrarian script gives 7 disagreements.
- [x] For each step, send the rebuilt request with the candidate model and `temperature: 0`. If the endpoint answers 400 because of that parameter, retry once without it. Record the retry in `config.json`.
- [x] Store each raw response, the parsed assistant message, usage and latency in `.retrace/runs/<run-id>/results.jsonl`.
- [x] Write `config.json`: arguments, tool version, git commit, endpoint host, start time. Store no keys.
- [x] With `--system-prompt FILE`, replace the system message in every step.
- [x] With `--run-id`, resume the run and send the missing steps only.
- [x] The baseline flags replay the recorded model the same way.
- [x] Before sending, print the request count. Above `--max-steps`, exit with code 2.
- [x] Retry 429 and 5xx three times. Time out after 120 seconds.

**Check:** unit tests pass. A killed and resumed run sends each step once.

**Commit:** `Add replay command`

### Task 8: Comparison and statistics

**Files:** `src/n8n_retrace/compare.py`, `src/n8n_retrace/stats.py`, `tests/unit/test_compare.py`, `tests/unit/test_stats.py`

- [x] Write failing tests from a four-execution example. Compute by hand the expected result for every metric in section 6.3.
- [x] Write the comparison in strict and loose modes.
- [x] Write the bootstrap over executions.
- [x] If a step's outcome differs across repeats, mark the step `unstable`.

**Check:** unit tests pass. Two runs with seed 0 print identical intervals.

**Commit:** `Add comparison metrics and bootstrap intervals`

### Task 9: `report`

**Files:** `src/n8n_retrace/report/build.py`, `src/n8n_retrace/report/template.html.j2`, `tests/unit/test_report.py`

- [x] Write `report.json` with every number.
- [x] Write `report.md` with one summary table.
- [x] Write `report.html` as one file with no external assets. Use these sections in order:
  1. Run header.
  2. Counts by fidelity grade and skip reason.
  3. Headline metrics with intervals and noise floor.
  4. Agreement per tool.
  5. First-divergence table.
  6. Cost table.
  7. Changed steps.
- [x] Show each changed step with the recorded call and the candidate call side by side.
- [x] With `--no-content`, leave message texts out of the HTML.
- [x] With `--fail-under`, exit with code 1 below the threshold.
- [x] If the run has no baseline, print "noise floor: not measured" beside the headline number.

**Check:** a test compares `report.json` for the fixture run with a stored copy. The HTML template loads no file over the network. Exit codes match section 6.4.

**Commit:** `Add report command`

### Task 10: `run`, packaging and docs

**Files:** `README.md`, `docs/how-it-works.md`, `docs/limits.md`, `Dockerfile`, `.github/workflows/ci.yml`, `scripts/check_readme.py`

- [x] Wire `run` as the four stages in sequence.
- [x] Write the README: what the tool does in three sentences, install, a five-command quickstart, how to read the report, limits, licence. State that the project is unofficial and has no affiliation with n8n GmbH.
- [x] Write `docs/how-it-works.md`: the four sources, the fidelity grades, what teacher-forced replay measures and what it leaves unmeasured.
- [x] Write `scripts/check_readme.py`. It runs each quickstart command against the test stack.
- [x] Write the `Dockerfile` on `python:3.12-slim` with `n8n-retrace` as the entry point.
- [x] Write the CI workflow: `ruff` and `pytest` on Ubuntu and Windows.

**Check:** `python scripts/check_readme.py` exits 0. `docker build .` succeeds. `docker run --rm <image> --help` lists six commands.

**Commit:** `Add run command, Docker image and docs`

### Task 11: Demo run with two real models

**Files:** `docs/demo-protocol.md`, `dev/workflows/support_triage.json`, `dev/tickets.py`, `runs/demo-<date>/`, `docs/demo-results.md`

- [x] Probe `http://localhost:8000/v1/models` and `http://localhost:11434/v1/models`. Send each listed model one request with one tool. If a model returns a `tool_calls` entry, it qualifies. If fewer than two models qualify, stop and ask the owner for endpoints.
- [x] Write `docs/demo-protocol.md` and commit it before the first real model call. It fixes the workflow, the recorded model, the candidate model, the 60 tickets, both repeat counts, the metrics and the exclusion rules.
- [x] Build `support_triage.json`: one agent with four tools backed by `fakellm` stubs: `lookup_order`, `lookup_customer`, `refund_order`, `escalate`.
- [x] Point the n8n credential at `http://host.docker.internal:<port>/v1`. On Linux, add `extra_hosts: ["host.docker.internal:host-gateway"]` to the `n8n` service.
- [x] Write `tickets.py`: 12 templates with 5 variants each, seed 0.
- [x] Run the 60 tickets through n8n with the recorded model. Then run `snapshot`, `extract`, `replay` with 3 baseline repeats and 3 candidate repeats, and `report`.
- [x] Copy the run into `runs/demo-<date>/`. Write `docs/demo-results.md`: the numbers, their N and the exact commands. Add no interpretation.

**Check:** the report covers 50 executions or more after skips. It shows the noise floor and the candidate agreement, each with an interval.

**Commit:** `Add demo protocol`, then `Add demo run and results`

### Task 12: Release candidate

- [x] Run the whole suite on a clean clone.
- [x] Write `docs/release-checklist.md` for the owner: name check, licence check, push, PyPI, Docker image, announcement.
- [x] Tag `v0.1.0-rc1`. Stop.

## 8. After v0.1

- A recording proxy that captures exact requests of new executions.
- Scoring of final answers, once a rubric agrees with human labels.
- Export of redacted cases for a committed regression set.
- A GitHub Action that runs `n8n-retrace run --fail-under`.
