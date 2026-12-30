<p align="center">
<img src="https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/readme/hero.svg" width="830" alt="Pixel art. A sunset over mountains and a lake. A trail of light nodes, and a second trail that leaves it at one node. Text: n8n-agent-backtest, replay recorded agent decisions.">
</p>

<p align="center">
<a href="https://github.com/th00masml/n8n-agent-backtest/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/th00masml/n8n-agent-backtest/ci.yml?branch=main&label=CI&style=flat-square&labelColor=141321" alt="CI status"></a>
<a href="https://pypi.org/project/n8n-agent-backtest/"><img src="https://img.shields.io/pypi/v/n8n-agent-backtest?label=PyPI&style=flat-square&labelColor=141321" alt="Version on PyPI"></a>
<a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.12%2B-f8d847?style=flat-square&labelColor=141321" alt="Python 3.12 or later"></a>
<a href="https://github.com/th00masml/n8n-agent-backtest/blob/v0.2.0/LICENSE"><img src="https://img.shields.io/badge/licence-Apache--2.0-fe428e?style=flat-square&labelColor=141321" alt="Licence Apache-2.0"></a>
<a href="https://github.com/th00masml/n8n-agent-backtest/blob/v0.2.0/docs/limits.md"><img src="https://img.shields.io/badge/checked_with-n8n_3.7.6-a9fef7?style=flat-square&labelColor=141321" alt="Checked with n8n 3.7.6"></a>
</p>

<div align="center">

# n8n-agent-backtest

n8n-agent-backtest reads past executions of an n8n AI Agent workflow and rebuilds each request that the model received. It sends the same requests to another model, or to the same model with another system prompt. It reports which decisions changed: the tools called, their arguments, and whether the agent answered or went on. No tool of the workflow runs again. The replay uses the recorded tool results.

<sub>This project is unofficial. It has no affiliation with n8n GmbH.</sub>

<p align="center">
<a href="#example">Example</a> |
<a href="#install">Install</a> |
<a href="#in-the-browser">In the browser</a> |
<a href="#quickstart">Quickstart</a> |
<a href="#how-to-read-the-report">Report</a> |
<a href="#limits">Limits</a>
</p>

</div>

<div align="center">

<img src="https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/readme/icon-example.svg" width="32" alt="">

## Example

</div>

A support agent in n8n was recorded with Claude Sonnet 5.6. Would it make the same decisions with Claude Haiku 5.5? 60 invented tickets, 152 recorded model calls, each asked three times:

<p align="center">
<img src="https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/readme/card-result.svg" width="405" alt="Haiku 5.5 against the record: tickets 60, recorded model calls 152, repeats of each call 3, same decision 439 of 456, 95% interval 93.7% to 98.3%, step agreement 96.3%.">
<img src="https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/readme/card-metrics.svg" width="405" alt="Candidate and noise floor: Step agreement candidate 439 of 456 (96.3%, 95% interval 93.7% to 98.3%); Step agreement noise floor 455 of 456 (99.8%, 95% interval 99.3% to 100.0%); Tool match candidate 275 of 276 (99.6%, 95% interval 98.9% to 100.0%); Tool match noise floor 276 of 276 (100.0%, 95% interval 100.0% to 100.0%); Trajectory agreement candidate 163 of 180 (90.6%, 95% interval 84.4% to 95.6%); Trajectory agreement noise floor 179 of 180 (99.4%, 95% interval 98.3% to 100.0%).">
</p>

<p align="center">
<img src="https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/readme/card-changes.svg" width="500" alt="Changed decisions and cost: 17 of 456 decisions changed. Haiku 5.5: 0.09 USD for 456 calls. Sonnet 5.6: 1.63 USD for 456 calls.">
</p>

| | Haiku 5.5 | Sonnet 5.6 again |
|---|---|---|
| Same decision as the record | 439 of 456 (96.3%, 95% interval 93.7% to 98.3%) | 455 of 456 (99.8%, 95% interval 99.3% to 100.0%) |
| Cost of the 456 calls | 0.09 USD | 1.63 USD |

The second column is the noise floor: the recorded model does not always repeat itself either. The report lists each changed decision. Here the record explains why there is no refund, and Haiku calls `refund_order` in two of three repeats. No tool runs in a replay, so nothing was paid:

![Two columns of the report. Recorded: a text that explains why order 2208 gets no refund. Candidate, repeats 0 and 1: a call of refund_order with the amount 79.5.](https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/report-changed-step.png)

The report does not say which side is right. [docs/demo-results.md](https://github.com/th00masml/n8n-agent-backtest/blob/v0.2.0/docs/demo-results.md) has all numbers and commands, [docs/demo-protocol.md](https://github.com/th00masml/n8n-agent-backtest/blob/v0.2.0/docs/demo-protocol.md) the rules that were fixed before the run, and [runs/demo-2026-12-29](https://github.com/th00masml/n8n-agent-backtest/tree/v0.2.0/runs/demo-2026-12-29) the files.

<div align="center">

<img src="https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/readme/icon-built-with.svg" width="32" alt="">

## Built with

<p align="center">
<a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python"></a>
<a href="https://typer.tiangolo.com/"><img src="https://img.shields.io/badge/Typer-000000?style=flat-square&logo=typer&logoColor=white" alt="Typer"></a>
<a href="https://docs.pydantic.dev/"><img src="https://img.shields.io/badge/Pydantic-E92063?style=flat-square&logo=pydantic&logoColor=white" alt="Pydantic"></a>
<a href="https://www.python-httpx.org/"><img src="https://img.shields.io/badge/HTTPX-2B5B84?style=flat-square" alt="HTTPX"></a>
<a href="https://jinja.palletsprojects.com/"><img src="https://img.shields.io/badge/Jinja-B41717?style=flat-square&logo=jinja&logoColor=white" alt="Jinja"></a>
<a href="https://pyyaml.org/"><img src="https://img.shields.io/badge/PyYAML-6B2D5C?style=flat-square" alt="PyYAML"></a>
<a href="https://docs.pytest.org/"><img src="https://img.shields.io/badge/pytest-0A9EDC?style=flat-square&logo=pytest&logoColor=white" alt="pytest"></a>
<a href="https://docs.astral.sh/ruff/"><img src="https://img.shields.io/badge/Ruff-D7FF64?style=flat-square&logo=ruff&logoColor=black" alt="Ruff"></a>
<a href="https://www.docker.com/"><img src="https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker"></a>
<a href="https://docs.github.com/actions"><img src="https://img.shields.io/badge/GitHub_Actions-2088FF?style=flat-square&logo=githubactions&logoColor=white" alt="GitHub Actions"></a>
</p>

</div>

<div align="center">

<img src="https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/readme/icon-install.svg" width="32" alt="">

## Install

</div>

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

### In the browser

This command opens a page on your computer that does all steps of the Quickstart:

```sh
n8n-agent-backtest ui
```

1. **Connect.** Enter the address of n8n and an API key with the scopes `execution:list`, `execution:read` and `workflow:list`.
2. **Choose.** Pick a workflow and how many executions to use.
3. **Change.** Choose another model or write another system prompt. The page shows the number of requests and the address that gets the data. With prices it also shows the estimated cost. Nothing is sent to a model before you press "Start the test".
4. **Result.** Read what changed, or open the full report.

<p align="center">
<img src="https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/ui-result.png" width="700" alt="The page with the result of the example. 17 of 456 decisions changed. claude-haiku-5-5 decided as recorded in 439 of 456 (96.3%, 95% interval 93.7% to 98.3%), cost 0.09 USD. claude-sonnet-5-6 repeated itself in 455 of 456 (99.8%, 95% interval 99.3% to 100.0%), cost 1.63 USD.">
</p>

The page works on this computer only. Keys stay in memory until you stop the command with Ctrl+C. It does not work in the Docker image.

<div align="center">

<img src="https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/readme/icon-quickstart.svg" width="32" alt="">

## Quickstart

</div>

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

<details>
<summary>Show the options and the exit codes</summary>

| Task | Option |
|---|---|
| Test another system prompt | `--system-prompt FILE`, with the recorded model as `--model` |
| Ask each question several times | `--repeats 3`, and `--baseline-repeats 3` if you name the recorded model |
| Use executions with an uncertain part | `--include-approx` |
| Continue an interrupted run | the same command with `--run-id RUN_ID` |
| Fail a CI job below 90% step agreement | `--fail-under 0.90` |
| Add prices to the report | `--prices FILE`, see [docs/decisions.md](https://github.com/th00masml/n8n-agent-backtest/blob/v0.2.0/docs/decisions.md) |
| Leave texts out of the HTML report | `--no-content` |

`n8n-agent-backtest COMMAND --help` lists all options.

| Exit code | Meaning |
|---|---|
| 0 | Success |
| 1 | Agreement is below `--fail-under` |
| 2 | Wrong option or configuration, or a server that does not answer |
| 3 | No execution can be replayed |
| 130 | Interrupted. The answers so far are stored. |

</details>

### With Docker

<details>
<summary>Show the Docker commands</summary>

The image keeps its files in `/data`. On Linux and macOS:

```sh
docker run --rm --user "$(id -u):$(id -g)" -e N8N_API_KEY -v "$PWD:/data" n8n-agent-backtest snapshot --url N8N_URL --workflow WORKFLOW_ID
```

In PowerShell:

```powershell
docker run --rm -e N8N_API_KEY -v "${PWD}:/data" n8n-agent-backtest snapshot --url N8N_URL --workflow WORKFLOW_ID
```

Pass the variable of a model key in the same way, for example `-e OPENAI_API_KEY`. Inside a container, `localhost` is the container. For a server on your own machine, use `host.docker.internal`. On Linux, also add `--add-host host.docker.internal:host-gateway`.

</details>

<div align="center">

<img src="https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/readme/icon-report.svg" width="32" alt="">

## How to read the report

</div>

`report` writes `report.html`, `report.md` and `report.json` into `.backtest/runs/RUN_ID`. Open the HTML file first.

1. **Executions.** How many were rebuilt, how many were skipped, and why. `exact` and `approx` have separate numbers in the whole report.
2. **Step agreement.** The share of model calls with the same decision as the record. A final answer agrees with any other final answer, except that an answer in plain text does not agree with one through a Structured Output Parser. The report does not score texts.
3. **Noise floor.** The step agreement of the recorded model with its own record. Compare the candidate with this number and not with 100%.
4. **Trajectory agreement.** The share of executions in which every step agrees.
5. **Changed steps.** The recorded decision and the new one side by side.

Each percentage has its count and a 95% interval. Below 10 executions the report gives counts only.

The report counts changes. It does not say which side is right.

<div align="center">

<img src="https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/readme/icon-limits.svg" width="32" alt="">

## Limits

</div>

- Checked with n8n 3.7.6 and the AI Agent versions 2.2, 3 and 3.1. Other 2.x versions are graded `approx`, 1.x is skipped.
- Chat models other than the OpenAI Chat Model node are graded `approx` and need `--include-approx`.
- One input item per execution, text only.
- Sub-agents, tools with human approval and MCP tools are skipped.
- The replay judges each step with the recorded history. It does not show where an agent would end up after a changed step.
- n8n deletes executions after 14 days by default. Take a snapshot before that.

[docs/limits.md](https://github.com/th00masml/n8n-agent-backtest/blob/v0.2.0/docs/limits.md) has the full list. [docs/how-it-works.md](https://github.com/th00masml/n8n-agent-backtest/blob/v0.2.0/docs/how-it-works.md) explains the method.

<div align="center">

<img src="https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/readme/icon-development.svg" width="32" alt="">

## Development

</div>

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

<div align="center">

<img src="https://raw.githubusercontent.com/th00masml/n8n-agent-backtest/v0.2.0/docs/images/readme/icon-licence.svg" width="32" alt="">

## Licence

</div>

Apache-2.0, see [LICENSE](https://github.com/th00masml/n8n-agent-backtest/blob/v0.2.0/LICENSE).
