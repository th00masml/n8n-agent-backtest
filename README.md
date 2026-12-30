# n8n-agent-backtest

n8n-agent-backtest reads past executions of an n8n AI Agent workflow and rebuilds each request that the model received. It sends the same requests to another model, or to the same model with another system prompt. It reports which decisions changed: the tools called, their arguments, and whether the agent answered or went on.

No tool of the workflow runs again. The replay uses the recorded tool results.

This project is unofficial. It has no affiliation with n8n GmbH.

## Example

A support agent in n8n was recorded with Claude Sonnet 5.6. Would it make the same decisions with Claude Haiku 5.5? 60 invented tickets, 152 recorded model calls, each asked three times:

| | Haiku 5.5 | Sonnet 5.6 again |
|---|---|---|
| Same decision as the record | 439 of 456 (96.3%, 95% interval 93.7% to 98.3%) | 455 of 456 (99.8%, 95% interval 99.3% to 100.0%) |
| Cost of the 456 calls | 0.09 USD | 1.63 USD |

The second column is the noise floor: the recorded model does not always repeat itself either. The report lists each changed decision. Here the record explains why there is no refund, and Haiku calls `refund_order` in two of three repeats. No tool runs in a replay, so nothing was paid:

![Two columns of the report. Recorded: a text that explains why order 2208 gets no refund. Candidate, repeats 0 and 1: a call of refund_order with the amount 79.5.](https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.1.0/docs/images/report-changed-step.png)

The report does not say which side is right. [docs/demo-results.md](https://github.com/th00masml/n8n-agent-backtest/blob/v0.1.0/docs/demo-results.md) has all numbers and commands, [docs/demo-protocol.md](https://github.com/th00masml/n8n-agent-backtest/blob/v0.1.0/docs/demo-protocol.md) the rules that were fixed before the run, and [runs/demo-2026-12-29](https://github.com/th00masml/n8n-agent-backtest/tree/v0.1.0/runs/demo-2026-12-29) the files.

## Install

Python 3.12 or later is required. Make a virtual environment and install into it.

PowerShell:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install n8n-agent-backtest
```

Linux and macOS. Debian and Ubuntu also need the package `python3-venv`.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install n8n-agent-backtest
```

Activate the environment again in each new terminal. If PowerShell does not allow the script, run `Set-ExecutionPolicy -Scope Process RemoteSigned` first.

Or with Docker, in a clone of the repository:

```sh
docker build -t n8n-agent-backtest .
docker run --rm n8n-agent-backtest --help
```

## Quickstart

Create an API key in n8n with the scopes `execution:list` and `execution:read`. Put it into the environment variable `N8N_API_KEY`.

PowerShell:

```powershell
$env:N8N_API_KEY = "your key"
```

Linux and macOS:

```sh
export N8N_API_KEY="your key"
```

Then replace the words in capitals and run:

```sh
n8n-agent-backtest snapshot --url N8N_URL --workflow WORKFLOW_ID
n8n-agent-backtest extract --workflow WORKFLOW_ID
n8n-agent-backtest inspect EXECUTION_ID
n8n-agent-backtest replay --workflow WORKFLOW_ID --model MODEL --base-url MODEL_URL --baseline-model RECORDED_MODEL --baseline-base-url RECORDED_MODEL_URL
n8n-agent-backtest report RUN_ID
```

| Word | Value |
|---|---|
| `N8N_URL` | Address of n8n, for example `http://localhost:5678` |
| `WORKFLOW_ID` | The last part of the address of the workflow in the n8n editor |
| `EXECUTION_ID` | The number of an execution. `inspect` shows what was rebuilt from it. |
| `MODEL` | The model to test |
| `MODEL_URL` | An OpenAI-compatible address, for example `http://localhost:11434/v1` |
| `RECORDED_MODEL`, `RECORDED_MODEL_URL` | The model that n8n used, and its address. They measure the noise floor. You can leave both options out. |
| `RUN_ID` | `replay` prints it |

`run` does the work of `snapshot`, `extract`, `replay` and `report` in one call. It takes the options of all four:

```sh
n8n-agent-backtest run --url N8N_URL --workflow WORKFLOW_ID --model MODEL --base-url MODEL_URL
```

### Costs and data

- `replay` sends the recorded prompts and tool results to the address you give. They can contain personal data.
- `replay` sends one request for each step and repeat to the model, and the same again to the recorded model if you name one. It sends nothing if there are more than 500 in total, see `--max-steps`.
- A model that needs an API key gets it from an environment variable. `--api-key-env OPENAI_API_KEY` names the variable. The recorded model gets the same key only if it has the same address. Otherwise name its variable with `--baseline-api-key-env`. No option takes a key as its value.
- All files stay in `.backtest` in the current folder. Keep this folder out of version control.
- `replay` and `run` use every stored execution of the workflow, also those of an earlier `snapshot`.

### Other options

| Task | Option |
|---|---|
| Test another system prompt | `--system-prompt FILE`, with the recorded model as `--model` |
| Ask each question several times | `--repeats 3`, and `--baseline-repeats 3` if you name the recorded model |
| Use executions with an uncertain part | `--include-approx` |
| Continue an interrupted run | the same command with `--run-id RUN_ID` |
| Fail a CI job below 90% step agreement | `--fail-under 0.90` |
| Add prices to the report | `--prices FILE`, see [docs/decisions.md](https://github.com/th00masml/n8n-agent-backtest/blob/v0.1.0/docs/decisions.md) |
| Leave texts out of the HTML report | `--no-content` |

`n8n-agent-backtest COMMAND --help` lists all options.

| Exit code | Meaning |
|---|---|
| 0 | Success |
| 1 | Agreement is below `--fail-under` |
| 2 | Wrong option or configuration, or a server that does not answer |
| 3 | No execution can be replayed |
| 130 | Interrupted. The answers so far are stored. |

### With Docker

The image keeps its files in `/data`. On Linux and macOS:

```sh
docker run --rm --user "$(id -u):$(id -g)" -e N8N_API_KEY -v "$PWD:/data" n8n-agent-backtest snapshot --url N8N_URL --workflow WORKFLOW_ID
```

In PowerShell:

```powershell
docker run --rm -e N8N_API_KEY -v "${PWD}:/data" n8n-agent-backtest snapshot --url N8N_URL --workflow WORKFLOW_ID
```

Pass the variable of a model key in the same way, for example `-e OPENAI_API_KEY`. Inside a container, `localhost` is the container. For a server on your own machine, use `host.docker.internal`. On Linux, also add `--add-host host.docker.internal:host-gateway`.

## How to read the report

`report` writes `report.html`, `report.md` and `report.json` into `.backtest/runs/RUN_ID`. Open the HTML file first.

1. **Executions.** How many were rebuilt, how many were skipped, and why. `exact` and `approx` have separate numbers in the whole report.
2. **Step agreement.** The share of model calls with the same decision as the record. A final answer agrees with any other final answer, except that an answer in plain text does not agree with one through a Structured Output Parser. The report does not score texts.
3. **Noise floor.** The step agreement of the recorded model with its own record. Compare the candidate with this number and not with 100%.
4. **Trajectory agreement.** The share of executions in which every step agrees.
5. **Changed steps.** The recorded decision and the new one side by side.

Each percentage has its count and a 95% interval. Below 10 executions the report gives counts only.

The report counts changes. It does not say which side is right.

## Limits

- Checked with n8n 3.7.6 and the AI Agent versions 2.2, 3 and 3.1. Other 2.x versions are graded `approx`, 1.x is skipped.
- Chat models other than the OpenAI Chat Model node are graded `approx` and need `--include-approx`.
- One input item per execution, text only.
- Sub-agents, tools with human approval and MCP tools are skipped.
- The replay judges each step with the recorded history. It does not show where an agent would end up after a changed step.
- n8n deletes executions after 14 days by default. Take a snapshot before that.

[docs/limits.md](https://github.com/th00masml/n8n-agent-backtest/blob/v0.1.0/docs/limits.md) has the full list. [docs/how-it-works.md](https://github.com/th00masml/n8n-agent-backtest/blob/v0.1.0/docs/how-it-works.md) explains the method.

## Development

In a clone of the repository, in a virtual environment:

```sh
python -m pip install -e ".[dev]"
ruff check .
pytest
```

The tests need no Docker. `scripts/check_readme.py` runs the commands above against n8n and a fake model:

```sh
docker compose -f dev/compose.yaml up -d --build
python scripts/check_readme.py
```

## Licence

Apache-2.0, see [LICENSE](https://github.com/th00masml/n8n-agent-backtest/blob/v0.1.0/LICENSE).
