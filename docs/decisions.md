# Decisions

## Defaults (plan section 3)

- Name: `n8n-agent-backtest`. The owner checks PyPI and GitHub for collisions before release.
- Licence: Apache-2.0.
- Distribution: a Python package plus a Docker image.
- Local state: `.backtest/` in the working directory. Git ignores it.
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
- An independent review of the first version found 19 points, all confirmed. Three defects were reported twice. The fixes rest on changed copies of the fixtures and on the n8n source. None of these cases was recorded on a live n8n.

## Replay (Task 7)

- `contrarian` is a model name of the fake server. `contrarian.yaml` lists the 7 changed steps by scenario, run and model call.
- `--baseline-api-key-env` was added to the options of plan section 6.4. The baseline can be at another provider, and the key of the candidate must not go there. Without the option, the baseline gets the key of the candidate only if both addresses are equal.
- A run keeps its own copy of the trajectories in `trajectories.jsonl`. A later `extract` replaces the originals, and the results would then have nothing to be compared with.
- `--run-id` resumes a run and refuses an unknown id. The other options must be repeated and must be equal, except `--max-steps`, `--concurrency` and the names of the key variables.
- `--system-prompt` applies to the candidate only, because the baseline measures the recorded model against its own record. If the workflow has an output parser, the instructions that n8n adds for it stay in the system text.
- `own_system_text` was added to `Step`. It is false if the agent has no system text and the first system message comes from the chat history. `--system-prompt` then adds its text and keeps that message. Trajectories from before this change need a new `extract`.
- `--max-steps` counts requests, so repeats and the baseline are included.
- `--seed` is sent unchanged with each repeat. Differences between repeats then come from the endpoint.
- Tool arguments that are not valid JSON are stored as text.
- A step without a usable answer is stored with its error. The run goes on, and `--run-id` sends the step again. The exit code is 2 only if no step was answered.
- HTTP 401, 402 and 404 and an address that cannot be reached stop the run, because every other request would fail too.
- Temperature is left out for the rest of a run only if the error names the parameter and the retry without it succeeds. Each result has the temperature that was sent, or null.
- A provider error inside an HTTP 200 answer is a failed step.
- The limit of 120 seconds is checked each time data arrives, so a server that sends a few bytes and then goes silent can take up to twice as long.
- A timeout is not retried. Three retries of 120 seconds would block a slot for eight minutes.
- An interrupted run exits with code 130 after the requests in flight are answered. Waiting retries are given up. Code 1 is reserved for `--fail-under`.
- A run is locked with a lock of the operating system on the file `lock`. A second process is refused. The lock ends with the process, so a killed run can be resumed at once.
- Keys are masked in stored errors and in failed answers. The text of a successful answer is stored unchanged, because a short key such as `ollama` could be a part of it.

## Comparison (Task 8)

- Each answer counts once. A step with three repeats counts three times in the total. Agreement then has the same meaning for a candidate with one repeat and a baseline with three.
- Type match is counted over all answers. Tool match is counted over the answers to recorded calls, the call of the output parser included. Argument match is counted over the answers with the same tools.
- The calls of one step are compared without their order but with their number. If the record has two calls of a tool and the candidate makes one, the tools match and the arguments do not.
- The tool name is compared as it is. `--args-compare loose` changes only text values inside the arguments, not their names.
- Integers above 2^53 are compared as JavaScript numbers, because n8n has already rounded the recorded ones.
- `true` and `1` are different arguments. `"1"` and `1` are different too.
- If the agent has an output parser, its final answer is a call of `format_final_json_response`. Type match takes it as a final answer. Its arguments are the text of the answer, so they are not compared. If the record has this call and the candidate answers in plain text, the type matches and the tool does not, so the step disagrees. If the recorded model answered in plain text and the candidate makes the call, the step agrees.
- An answer without text and without calls is neither a tool call nor a final answer. It disagrees with every record.
- A step is `unstable` if the model did not make the same move in every repeat. Two different wrong calls are unstable. Two different texts of a final answer are not.
- Trajectory agreement and first divergence are counted per execution and repeat. A repeat without an answer to every step is left out, and the missing answers are counted.
- Cost covers the answers that have a token count in the record and in the replay. The recorded tokens of a step count once for each such answer, so both sums cover the same calls.
- The interval needs 10 executions that have at least one case of the metric.

## Report (Task 9)

- The three files are written into the folder of the run. A second report replaces the first.
- `replay` stores in `config.json` how many executions `extract` graded and skipped, with the reasons. A later `extract` would change these counts.
- `report.json` has numbers, ids and tool names. It has no texts and no argument values. These are in `results.jsonl`.
- `--no-content` leaves the texts of messages out of the HTML, as the plan says, and also the values of arguments. They can hold the same data, for example an e-mail address. The names of the arguments stay.
- `--fail-under` checks step agreement. Every grade in the run must reach the threshold.
- For `--fail-under`, a missing answer counts as one that disagrees. Otherwise a run in which most requests failed could pass.
- The noise floor covers only the steps that the baseline model recorded. Steps of another recorded model would add the difference between two models. If no recorded model has the name of the baseline, all steps count and the report gives a note, because the name can be an alias.
- A baseline without answers gives "not measured", the same as a run without a baseline.
- Unstable steps are counted over the steps with two answers or more. With one repeat, the report says "not measured".
- The arguments of `format_final_json_response` are not compared, so the table of tools gives no number for them.
- `extract` also lists the executions that `snapshot` skipped (`redacted`, `too_large`). They have no snapshot file, and the counts in the report would leave them out.
- A damaged file in the run folder ends with exit code 2. Exit code 1 is only for `--fail-under`. A line of `results.jsonl` that is not JSON is ignored, because a stopped run can leave one.
- `report` refuses a run without any answer of the candidate with exit code 2.
- Final answers with another text are not changed decisions. The HTML lists them in a closed section below the changed steps.
- The table of tools also counts calls that the candidate made and the record did not.
- `prices.yaml` has this form. The prices are for one million tokens. A model without a price gives a note and no amount.

```yaml
currency: USD
models:
  model-name: {input: 0.25, output: 2.00}
```

## Run, packaging and docs (Task 10)

- `run` takes its options from the signatures of `snapshot`, `extract`, `replay` and `report`. A new option of a stage is then also an option of `run`.
- `run` checks the options of `replay` and `report` before the download. A missing key or a wrong prices file would otherwise show up after the paid requests.
- `run` accepts `--run-id`. The hint that `replay` prints after a failure is then also correct for `run`. A new execution does not join a run that was started before.
- `run` stops at the first stage that fails, with the exit code of that stage. Single failed questions do not stop it. The report counts them.
- `run` uses every stored execution of the workflow, like `replay`. `--since`, `--until` and `--limit` only choose what is downloaded.
- `scripts/check_readme.py` runs every line of the README that starts with `n8n-agent-backtest`. `tests/unit/test_readme.py` checks the options of these lines without Docker, so CI covers them too.
- The image has no fixed user. The files in the mounted folder must belong to the user who starts the container, and `--user` does that on Linux.
- `.dockerignore` lists what goes into the image. Snapshots and keys cannot get in by accident.

## Release candidate (Task 12)

- The source package holds `src`, the README and the licence only. The default of `hatchling` takes every file that Git does not ignore in `.gitignore`, and that included hidden folders of local tools.
- Task 12 was done before Task 11, on the decision of the owner. The demo followed on the same day, see `docs/demo-results.md`.
- One short test with a real model came before the demo: `qwen2.5:7b` in Ollama 0.40.24 answered 33 of 33 recorded steps without an error. The record came from the fake model, so its agreement says nothing about the model and is not published. `docs/demo-protocol.md` must name this test, because it came before the protocol.

## Demo (Task 11)

- The demo uses `claude-sonnet-5-6` and `claude-haiku-5-5` instead of two local models, on the decision of the owner. The step from a larger to a cheaper model of one provider is the case that the tool is made for. The local endpoints were not probed.
- `demo.py` reads the key from a hidden prompt. It passes the key to n8n and, as an environment variable, to its child process. It writes the key to no file. n8n stores it encrypted in the volume of the test instance.
- `demo.py` creates a new credential and a new workflow for each call. `replay` uses every stored execution of a workflow, so the pilot would otherwise be part of the full run.
- The stub shop answers an unknown record with status 200 and an error text. With an HTTP error, the agent would see a text made by n8n.
- `replay` asks the fake model with the same tagged message as n8n, so it overwrites the wire log of a rehearsal. A comparison with the wire log must come before `replay`. For three tickets of this workflow, 12 of 12 rebuilt requests were equal to the ones n8n sent.

## Name

- The project was called `n8n-retrace` until 29 December 2026. There is a product with the name Retrace that also replays runs of AI agents. The new name says what the tool does: it tests an agent on its recorded history.
- The old name stays in records: the commits and tags before `v0.1.0-rc3`, `PLAN.md`, `runs/demo-2026-12-29`, the commands in `docs/demo-results.md` and the fixtures. The workflows in `dev/workflows` keep their names, because the fixtures contain them.
- The data folder is `.backtest`. The tool does not read an old `.retrace` folder. Rename the folder to keep its content.

## Local page (0.2.0)

- `ui` runs on the computer of the user. A hosted service would receive API keys and the conversations of customers.
- The server comes from the standard library, and the page is plain HTML and JavaScript. No dependency was added.
- The page has no built-in prices, because they would get old. The user can enter them.
- The scope `workflow:list` is needed for the list of workflows only. Without it, the page asks for the id.
- Changes are grouped by the tools of the record and of the new answer. The groups do not say which side is right.
