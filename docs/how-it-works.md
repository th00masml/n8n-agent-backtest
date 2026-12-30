# How it works

## Stages

| Command | Reads | Writes in `.backtest/` |
|---|---|---|
| `snapshot` | executions from the public API of n8n | `snapshots/HOST/WORKFLOW_ID/` |
| `extract` | the snapshots | `trajectories/HOST/WORKFLOW_ID/`, with `skips.jsonl` |
| `replay` | the trajectories | `runs/RUN_ID/config.json`, `trajectories.jsonl`, `results.jsonl` |
| `report` | one run | `report.json`, `report.md`, `report.html` in the folder of the run |

`run` calls the four in this order. It checks the options of `replay` and `report` before it downloads anything.

`ui` does the same work from a page in the browser and writes the same files. A new system prompt goes to `prompts/`. Two things differ from `run`:

- It uses the newest executions up to the number you chose. `run` uses every stored execution of the workflow.
- With a baseline, both models are asked the same number of times.

The server of the page listens on `127.0.0.1`. Each request needs the token at the end of the printed address, and requests under another host name are refused. So other web sites cannot use it. The token is new at each start. API keys stay in memory and are never written to a file.

A trajectory is one execution as a list of steps. A step is one model call: everything the model saw, and what it answered.

## The four sources

n8n stores no complete model request. It stores the prompt as plain text and leaves out the tool definitions. In the record of an answer it leaves out the tool calls. `extract` puts each request together from four parts of the execution:

| Source | Gives |
|---|---|
| The recorded prompt of the first model call | the system text and the user text, with all expressions evaluated |
| The record of the memory node | the chat history |
| The runs of the tool nodes and the data of the resumed agent. For AI Agent 2.x, the prompts of the later model calls. | the tool calls of each round and their results |
| The workflow as it was saved for this execution | the tool definitions |

The rebuilt history is compared with the recorded prompt of every later model call. If one character differs, the execution is skipped.

The tool definitions are recorded nowhere. They come from rules that were checked against the requests n8n really sent. A fake model server in the test stack captured these requests. `docs/fidelity.md` lists the rules and the results.

## Fidelity grades

| Grade | Meaning |
|---|---|
| `exact` | Every part of the request comes from recorded data, or from a rule seen in a captured request. |
| `approx` | At least one part is inferred, or no captured request covers the case. `inspect` names the part. |
| skipped | The request cannot be rebuilt. `skips.jsonl` gives the reason. |

`replay` uses `exact` only. `--include-approx` adds the others. The report never mixes the two.

## What the replay measures

Each step is asked on its own. The model gets the recorded history up to that step, with the recorded tool results, also if it decided differently one step before. This is called teacher-forced replay. No tool runs.

The report compares the answer with the record:

- **Type match.** Both call a tool, or both give a final answer.
- **Tool match.** The same set of tools was called. It is counted over the steps in which the record has a call.
- **Argument match.** Each tool was called the same number of times with equal arguments. It is counted over the answers with the same tools. Key order and `1` against `1.0` make no difference.
- **Step agreement.** All of these hold. For a final answer, the type is enough. With a Structured Output Parser, the model gives its final answer through a tool. An answer in plain text then does not agree.
- **Trajectory agreement.** All steps of an execution agree. The new model would then have followed the recorded path from start to end, if it answers in the same way again.
- **First divergence.** The first step that does not agree.

A model does not always agree with itself. The noise floor is the step agreement of the recorded model with its own record. A candidate below 100% but near the noise floor differs no more than the recorded model does.

The 95% interval comes from a bootstrap. The executions are drawn again with replacement 2,000 times. Whole executions are drawn, because the steps of one execution depend on each other.

## What it leaves unmeasured

- **Which side is right.** The record is a reference, not a correct answer. A changed decision can be an improvement.
- **The text of final answers.** The HTML report shows both texts. It does not score them.
- **What happens after a changed step.** Another call would give another tool result, which was never recorded.
- **Side effects, speed and errors of the tools.**
- **Executions that n8n deleted or that were skipped.** If the skipped ones differ from the others, the numbers do not hold for them.

`replay` sends `temperature` 0 and drops the recorded sampling options, so the baseline can also differ from the record for this reason.
