# Fidelity

A rebuilt request is compared with the request n8n sent. Both go through `canonicalize` in `src/n8n_retrace/wire.py` first. This page lists what that function changes and why.

## Rules of the comparison

| Rule | Reason |
|---|---|
| `model`, `stream`, `temperature`, `top_p`, `presence_penalty`, `frequency_penalty` and `seed` are dropped | They belong to the model run, not to the question. A replay sets its own values. |
| `function.arguments` is parsed | It is JSON in a string. Key order and spaces do not change its meaning. Text that is not valid JSON is compared as it is. |
| Object keys are sorted | Key order has no meaning in JSON. |
| In an assistant message with tool calls, the contents `[]`, `""` and `null` are equal | All such messages in the wire logs have `"content": []`. All three forms mean that the model wrote no text. `build_request` sends `null`, the form the OpenAI API documents. |

Everything else must be equal. This includes the order of messages, the order of tools, tool call ids, tool schemas, `strict`, `tool_choice`, `parallel_tool_calls` and `max_tokens`.

## What was checked

`tests/unit/test_wire.py` has one hand-written request for each of S1 to S4, taken at the last model call of the execution. Each one equals the logged request of n8n 3.7.6 after `canonicalize`: 4 of 4.

The test builds these steps by hand. The check that starts from execution data comes with the extractor in Task 5.
