# Execution schema

Where the parts of a model request are stored in an n8n execution.

The 12 items were observed on n8n 3.7.6 in `tests/fixtures/n8n-3.7.6/v3-basic/`: AI Agent 3.1, OpenAI Chat Model 1.3 with the Responses API off, 18 executions, 33 model calls. Each file is the unchanged answer of `GET /api/v1/executions/{id}?includeData=true`. Anything outside this setup is not verified here.

Paths use these short names:

- `RUN` = `data.resultData.runData`
- `MODEL` = `RUN["OpenAI Chat Model"][i]`, where `i` is the model call number, from 0
- `TOOL` = `RUN["<tool node name>"][r]`
- `AGENT` = `RUN["AI Agent"][0]`

## The 12 items

### 1. Run data root

`data.resultData.runData`. The keys are node names. Each value is a list with one entry per run of the node. `data` is a nested JSON object, not a string.

Example (`S3-1`): `Webhook`, `OpenAI Chat Model` (3 runs), `Look up order`, `Order label`, `AI Agent`, `Respond to Webhook`.

The agent runs once per tool round, but only its last run is stored. `AGENT.metadata.nodeWasResumed` is `true` if there was a tool round.

### 2. Model call input

`MODEL.inputOverride.ai_languageModel[0][0].json.messages`: a list with one string. The string is the whole prompt as plain text.

Example (`S2-1`, call 1, run id shortened):

```
System: You are the order assistant of Test Shop.
Use the tools for order data. Answer in one sentence.
Human: [S2:S2-1] What is the status of order 1042?
AI: [{"id":"call_S2-1_0_0","name":"Look_up_order","args":{"path":"orders/1042"},"type":"tool_call"}]
Tool: [{"id":"1042","status":"shipped","total":42.5}]
```

Messages are joined with a newline and nothing is escaped. A message that contains a line such as `Human: ` looks like a message boundary. `S6` shows this.

### 3. Model call output text

`MODEL.data.ai_languageModel[0][0].json.response.generations[0][0].text`

Example (`S3-1`, call 2): `The label is #1042 SHIPPED.`

If the model called tools, the text is empty and `generationInfo.finish_reason` beside it is `tool_calls`. The tool calls themselves are absent from this record.

### 4. Model name

- Requested: `MODEL.metadata.tracing["gen_ai.request.model"]`
- Answered: `MODEL.metadata.tracing["gen_ai.response.model"]`

Example: `fake-1` in both. `MODEL.inputOverride.ai_languageModel[0][0].json.options.model` holds the requested name too.

### 5. Token usage

`MODEL.data.ai_languageModel[0][0].json.tokenUsage`

Example (`S3-1`, call 0): `{"completionTokens": 15, "promptTokens": 33, "totalTokens": 48}`

`tokenUsageEstimate` is absent, because the fake model reports usage.

### 6. Tool call id

- Last tool round: `AGENT.metadata.subNodeExecutionData.actions[k].action.id`
- Earlier rounds: `AGENT.metadata.subNodeExecutionData.metadata.previousRequests[k].action.toolCallId`

Example (`S3-1`): `call_S3-1-1798553153_1_0` in the last round, `call_S3-1-1798553153_0_0` in the earlier one.

The id also appears in the flattened prompt of the next model call. It is absent from the run entry of the tool node.

### 7. Tool name

- Last tool round: `AGENT.metadata.subNodeExecutionData.actions[k].action.metadata.toolName`
- Earlier rounds: `AGENT.metadata.subNodeExecutionData.metadata.previousRequests[k].action.tool`

Example: `Look_up_order`. The node name is `Look up order`, in `actions[k].nodeName`. `previousRequests` has no field for the node name.

### 8. Tool arguments

- Last tool round: `AGENT.metadata.subNodeExecutionData.actions[k].action.input`
- Earlier rounds: `AGENT.metadata.subNodeExecutionData.metadata.previousRequests[k].action.toolInput`
- Any round: `TOOL.inputOverride.ai_tool[0][0].json`

Example: `{"path": "orders/1042"}`

### 9. Tool result

- Last tool round: `RUN[actions[k].nodeName][actions[k].runIndex].data.ai_tool[0]`, a list of items. The model gets the `json` of each item, as one compact JSON array in a string.
- Earlier rounds: `AGENT.metadata.subNodeExecutionData.metadata.previousRequests[k].observation`, already that string.

Example: `[{"id":"1042","status":"shipped","total":42.5}]`

A failed tool has `TOOL.executionStatus` = `error`, details in `TOOL.error`, and an ordinary item in `data`. Example (`S5-1`): the model got `[{"error":"The service was not able to process your request"}]`.

No fixture has a tool that returns more than one item.

### 10. Round order, with parallel calls

`executionIndex` on each run entry gives the order. The tool runs between model call `i` and model call `i+1` are the calls the model requested in call `i`.

Example (`S4-1`): model call 0 has index 2, `Look up order` 3, `Calculator` 4, model call 1 has index 6.

`actions` and `previousRequests` keep the order in which the model listed the calls. Neither one says which earlier calls shared a round, so `executionIndex` is needed for that.

### 11. Chat history

Absent in `v3-basic`, which has no memory node. In `v3-memory`:

`RUN["Simple Memory"][i].data.ai_memory[0][0].json.chatHistory`

It is a list of serialized LangChain messages. `id[-1]` is the type, for example `HumanMessage`, and `kwargs` holds `content`, `tool_calls`, `tool_call_id` and `name`. The agent loads the history again before each model call, so the last load before a call counts.

### 12. Tool description and schema in `workflowData`

`workflowData.nodes[]` holds the node parameters. `workflowData.connections["<tool node name>"].ai_tool` marks a node as a tool. n8n does not store the finished tool definition.

| Tool | Description | Schema source |
|---|---|---|
| HTTP Request (`n8n-nodes-base.httpRequestTool`) | `parameters.toolDescription` | `$fromAI(...)` calls in the parameters, here in `parameters.url` |
| Code Tool (`toolCode`) | `parameters.description` | `parameters.inputSchema`, a JSON string |
| Calculator (`toolCalculator`) | absent | absent |

Example: `"url": "=http://fakellm:8080/stub/{{ $fromAI('path', 'Record path, for example orders/1042', 'string') }}"`

The Calculator description and its one string parameter `input` are constants of the tool. They are visible in the wire log only.

`workflowData` contains node defaults that were not in the imported file, such as `"method": "GET"`.

## The request on the wire

Seen in all 33 wire files:

- The body has four keys: `model`, `stream`, `messages`, `tools`. `tool_choice`, `parallel_tool_calls` and `temperature` are absent.
- n8n splits parallel calls. If the model requests two calls in one message, the next request contains assistant, tool, assistant, tool. Each assistant message has one entry in `tool_calls`.
- An assistant message with tool calls has `"content": []`.
- `function.arguments` is compact JSON.
- Each tool has `"strict": false`. Its `parameters` contain `"additionalProperties": false` and `"$schema": "http://json-schema.org/draft-07/schema#"`.
- The Calculator parameter `input` is not listed as required.
- The tools appear in the reverse order of `workflowData.connections`: `Order_label`, `Look_up_order`, `Calculator`. This was seen with one workflow, so treat it as an observation, not a rule.

## Differences from plan section 5

- The flattened prompt does contain earlier tool calls, with id, name and arguments. It is a second source for items 6 to 9.
- `action.metadata` has `toolName` and `itemIndex`. `modelText` is absent. No fixture has a model message with both text and tool calls.

## How this was checked

For each of the 33 model calls, the messages in the wire log were compared with this data:

| Comparison | Result |
|---|---|
| The flattened prompt equals the wire messages written in the form of item 2 | 33 of 33 |
| Tool call id, name, arguments and result from the agent metadata and tool runs equal the wire messages | 21 of 21 call and result pairs |

Tool definitions were compared by eye only. The automatic comparison comes with Task 5.

## List endpoint and single endpoint

`snapshot` reads `GET /executions?includeData=true`. The fixtures come from `GET /executions/{id}?includeData=true`. For the 18 fixtures, `data` and `workflowData` are equal in both.

- The list answer lacks `createdAt`, `deletedAt`, `binaryDataSizeBytes`, `deduplicationKey`, `tracingContext` and `usedPrivateCredentials`.
- `customData` can be empty right after the execution ends. n8n fills it a moment later.
- A redacted execution has `data.redactionInfo`, for example `{"isRedacted": true, "reason": "user_requested", "canReveal": true}`.
- An execution above the size limit has `dataTooLargeToDisplay: true` at the top level.

## Observed in `v3-tools`

AI Agent 3, scenario S7. It adds cases that `v3-basic` lacks:

- If the model writes text beside its tool calls, `actions[k].action.metadata.modelText` holds the text, for every call of the round. On the wire only the first assistant message of the round has it.
- The flattened prompt puts that text directly before the tool call list: `AI: I will check both.[{"id": ...}]`.
- Without the option `systemMessage` there is no system message. The flattened prompt starts with `Human: `.
- With the option `forceToolCallOnFirstIteration`, the first request has `"tool_choice": "required"`. The next one has no `tool_choice`.
- `tracing["ai.agent.streaming.enabled"]` repeats the node option. It is `true` even if nothing was streamed.

## Observed in `v3-memory`

- The history stands between the system and the user message, also in the flattened prompt.
- A tool message from the history has a `name`. The flattened prompt shows it as `Tool: Look_up_order, ...`. Tool messages of the current run have no name.

## Observed in `v2-basic`

AI Agent 2.2 runs its tools inside the node.

- The agent run has no `subNodeExecutionData`. Tool call ids are only in the flattened prompt of the next model call.
- One assistant message holds all calls of a round. Agent 3 sends one message per call.
- Tool results are sent as they are, for example `85`. Agent 3 sends `[{"response":"85"}]`.
- A failed tool gives an empty result.

## Observed in `v3-parser`

- The parser is the last tool in the request, with the name `format_final_json_response`. n8n adds instructions for it to the system text.
- `RUN["Structured Output Parser"][0].inputOverride.ai_outputParser[0][0].json.text` holds the arguments of the final call as JSON. Its id is not recorded.

## Observed in `v3-streaming`

The request differs only in `stream: true` and `stream_options`.
