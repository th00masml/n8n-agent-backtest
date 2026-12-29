# Decisions

## Defaults (plan section 3)

- Name: `n8n-retrace`. The owner checks PyPI and GitHub for collisions before release.
- Licence: Apache-2.0.
- Distribution: a Python package plus a Docker image.
- Local state: `.retrace/` in the working directory. Git ignores it.
- Demo models: two local tool-calling models (Task 11).

## Development

- Work happens on the branch `v0.1`. The owner decides when it becomes `main`.
- Python 3.12 comes from `py -3.12` on the build machine, because plain `python` is 3.10 there.
- Build backend: `hatchling`. It is used at build time only.

## Added dependencies

- `pyyaml`: reads `prices.yaml` in the report command and the scenario files of the fake model.

## Test stack

- n8n image: `docker.n8n.io/n8nio/n8n:3.7.6`, the newest stable 3.x release on 29 December 2026. Version 3.8.2 is a pre-release. Plan section 5 was read from 3.8.0, so its facts are checked against 3.7.6.
- The fake model counts assistant rounds, not assistant messages. n8n sends parallel tool calls of one round back as separate assistant and tool pairs, so a message count skips a script entry. Seen in the wire log of S4.
- Wire files are numbered from 0. The number equals `Step.index`.
- The API key also gets `workflow:read`. `provision.py` needs it to wait until n8n has activated the webhook.
- Workflows are published with `POST /workflows/{id}/publish`. `/activate` is deprecated in 3.7.6.
- The owner password in `dev/provision.py` belongs to the local test instance only. Both ports listen on 127.0.0.1.

## Sources for rebuilding a request (Task 2)

Paths are in `docs/execution-schema.md`.

| Part | Source |
|---|---|
| System text | Flattened prompt of model call 0, between `System: ` and the `Human: ` boundary |
| User text | Flattened prompt of model call 0, after the `Human: ` boundary |
| Assistant tool call | Agent metadata: `actions` for the last tool round, `previousRequests` for earlier rounds |
| Tool message | `observation` for earlier rounds, the tool node run for the last round |

- `executionIndex` groups the tool calls into rounds.
- The flattened prompt of a later model call repeats all earlier tool calls and results. It serves as a cross-check.
- The boundary between system and user text is ambiguous if either text contains a line that starts with `Human: `. S6 covers this case, and Task 5 decides between a rule and a skip.
- Fixture run ids contain a timestamp. A new capture therefore changes the ids in the fixtures.

## Snapshot (Task 3)

- `snapshot` first lists execution ids without run data, 250 per page. It requests run data, 20 per page, only if an id is new. A run with nothing new therefore downloads no run data.
- `--limit` counts the newest matching executions, known ones included.
- `--status` defaults to `success` and accepts final statuses only. A running or waiting execution would be stored half finished.
- `--since` and `--until` without an offset are read as UTC.
- `index.jsonl` gets one line per execution. An execution that was skipped and later stored with `--reveal` or `--allow-large` gets a second line, and the last line counts.
- Skipped executions are not requested again until the matching option is given.
- Snapshot folders replace the `:` before a port with `_`, because Windows does not allow `:` in names.

## Request builder (Task 4)

- `Step.context` holds the messages as n8n sends them. Parallel tool calls of one round are therefore separate assistant and tool pairs in the context. `Step.expected` holds all calls of the round in one message, as the model answered.
- `build_request` sends `"strict": false` for each tool, because n8n does.
- `overrides` sets top-level fields of the body, such as `temperature`. A new system prompt is not an override. The replay command changes the context for that.

## Extractor (Task 5)

- New reason code `unsupported_feature`. It covers chat memory, output parsers, several agents in one execution and tool types without a rule. The codes in plan section 6.2 do not describe these cases. Task 6 removes some of them.
- `v3-tools` was added to the plan's fixtures. The basic workflow has three simple tools, so it cannot show most schema rules.
- The system and user text have a sure boundary if only one is possible. If there are several, the fixed parts of the `systemMessage` parameter decide. This resolves S6. If more than one still fits, the execution is skipped.
- The rebuilt history must equal the recorded prompt. This also shows which calls share a round, so `executionIndex` is not needed.
- `extract` replaces earlier trajectories of the same workflow. They are derived from the snapshot and can be rebuilt at any time.
- `extract` and `inspect` exit with code 3 if there is nothing to replay.
- An independent review of the first version found 48 points, all confirmed, some of them reported twice. The disputed cases were recorded in `v3-edges` before the code changed.
- An execution with half an emoji in a message is skipped. JSON over HTTP cannot carry it.

## Wider coverage (Task 6)

- All five items work, so none of them is listed as unsupported. `docs/limits.md` lists what remains.
- `Message.name` was added to the models of plan section 6.1. Tool messages from a memory node carry it on the wire.
- Chat memory and Structured Output Parser no longer give `unsupported_feature`.
- The final call of the output parser has no id in the trajectory, because n8n does not record it.
- Rules for tool names and parameters that come only from the n8n source keep the grade `approx`.
- An independent review of the first version found 19 points, all confirmed. Two pairs describe the same defect. The fixes rest on changed copies of the fixtures and on the n8n source. None of these cases was recorded on a live n8n.
