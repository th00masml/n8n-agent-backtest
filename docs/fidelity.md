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

## Grades

`exact` means that every part of the request comes from recorded data or from a rule seen in a wire log. `approx` means that at least one part is a guess or has no fixture. `fidelity_notes` in the trajectory names each such part. An execution that cannot be rebuilt is skipped, and `skips.jsonl` gives the reason.

These parts lower the grade to `approx`:

- A chat model node other than OpenAI Chat Model, or the Responses API.
- A model option that adds a field to the request, such as `maxTokens`.
- A tool description that is an expression. n8n does not record its value.
- An automatic tool description, except for the HTTP Request tool. The text is in the n8n node type, not in the execution.
- A Code Tool schema with a keyword that no fixture covers, for example `oneOf`.

## How the tool history is checked

n8n records each prompt as plain text. The extractor writes the rebuilt history in the same form and compares it with the recorded prompt of every later model call, character by character. The execution is skipped if they differ. This check runs on every execution, not only on the fixtures.

It does not cover the tool definitions, because n8n records them nowhere. They rest on the rules below and on the wire-log fixtures.

## Rules for tool definitions

Seen in the wire log of `v3-tools`, which uses AI Agent 3 and eight tools:

- Disabled tool nodes are left out. The others are sent in reverse connection order.
- `$fromAI` type `json` is sent without a type. A parameter with a default is not required. An empty description is left out.
- A node without `$fromAI` calls is sent with an empty object schema, not with one string input.
- A Code Tool schema changes on its way through n8n. `title` and `examples` disappear. A property with a default is no longer required. `integer` with an `enum` becomes `number`. `anyOf` with plain types becomes a type list. `additionalProperties: true` becomes `{}`.
- For a Code Tool with an example, every property is required.

## What was checked

| Check | Result |
|---|---|
| Rebuilt request equals the wire log, S1 to S5 | 30 of 30 model calls |
| The same for S6 | 3 of 3 |
| The same for S7 (`v3-tools`) | 2 of 2 |
| Expected answers equal the script of the fake model | 19 of 19 executions |

`tests/e2e/test_fidelity.py` runs these checks on the stored fixtures, without Docker. They hold for n8n 3.7.6.
