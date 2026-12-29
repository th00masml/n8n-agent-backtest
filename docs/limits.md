# Limits

Checked against n8n 3.7.6. `extract` prints how many executions it skipped and why. `skips.jsonl` has the detail for each one, and `fidelity_notes` in a trajectory names every uncertain part.

## Unsupported in v0.1

These executions are skipped.

| Case | Reason code |
|---|---|
| AI Agent 1.x | `unsupported_agent_version` |
| Output parsers other than Structured Output Parser | `unsupported_feature` |
| MCP Client Tool and MCP registry nodes. One node offers several tools, and n8n does not record their definitions. | `unsupported_feature` |
| A call of a tool that no node explains | `unsupported_feature` |
| Several agents that ran in one execution | `unsupported_feature` |
| Agent Tool (sub-agents) | `sub_agent` |
| Tools that wait for human approval | `hitl` |
| Several input items, or an agent that ran more than once | `multi_item` |
| Binary input | `binary_input` |
| Thinking blocks of a provider | `thinking_blocks` |
| A system or user text that allows more than one boundary between the two | `prompt_boundary_ambiguous` |
| A call of the output parser beside other tools, if the agent went on afterwards | `missing_run_data` |

## Supported, but graded `approx`

No wire log covers these cases, or n8n does not record a part of the request.

- AI Agent 2, 2.1 and 2.3. Only 2.2 has fixtures.
- Streaming with AI Agent 2.x.
- AI Agent 2.x with a DeepSeek model that called a tool. n8n may send `reasoning_content` back, and agent 2 does not record it.
- Memory nodes other than Simple Memory.
- Structured Output Parser below version 1.3, or with auto-fixing on.
- Tools without a verified definition, see below.
- The model nodes, options and tool forms listed in `docs/fidelity.md`.

### Tools without a verified definition

- Think Tool, Wikipedia, SearXNG, Vector Store Question Answer Tool, Call n8n Workflow Tool 2.x and vector stores used as a tool: name and parameters follow the n8n source. Only Think Tool and Wikipedia were seen in a wire log. The description is empty if the node has no description parameter.
- Any other tool: the name is the node name, and the parameters are guessed from recorded calls. Calls of the same workflow version come first. If there are none, calls of other versions are used and a note says so. If the tool was never called, it is sent without parameters and a note says so.

## Not visible in the execution data

The grade can be `exact` in these cases although the expected answer lacks a call.

- The model calls a tool that does not exist beside one that does. Agent 3 drops the unknown call before it stores anything.
- The model calls the output parser and another tool in the same answer. n8n takes the parser call as the final answer and drops the other one.

Both facts come from the n8n source. No fixture shows them.

## Snapshot

- A half-written last line in `index.jsonl` stops `snapshot` and `extract` with exit code 2. It takes a power loss or a full disk during the write.
- Two n8n instances on one host under different paths share one snapshot folder.

## Intervals

- If every execution gives the same result, the interval has no width. 12 of 12 gives 100% to 100%. This does not mean that the true share is 100%. The bootstrap can only draw what was observed.
- With few executions the interval is too narrow. The tool prints none below 10 executions, and the first ones above that still need caution.
- The interval covers the choice of executions. It does not cover the randomness of the model. Use repeats and the noise floor for that.
