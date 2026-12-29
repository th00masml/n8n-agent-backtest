# Fidelity

A rebuilt request is compared with the request n8n sent. Both go through `canonicalize` in `src/n8n_agent_backtest/wire.py` first. This page lists what that function changes and why.

## Rules of the comparison

| Rule | Reason |
|---|---|
| `model`, `stream`, `stream_options`, `temperature`, `top_p`, `presence_penalty`, `frequency_penalty` and `seed` are dropped | They belong to the model run, not to the question. A replay sets its own values. |
| `function.arguments` is parsed | It is JSON in a string. Key order and spaces do not change its meaning. Text that is not valid JSON is compared as it is. |
| Object keys are sorted | Key order has no meaning in JSON. |
| In an assistant message with tool calls, the contents `[]`, `""` and `null` are equal | All such messages in the wire logs have `"content": []`. All three forms mean that the model wrote no text. `build_request` sends `null`, the form the OpenAI API documents. |
| The role `developer` equals `system` | n8n sends the system text of OpenAI reasoning models such as `gpt-5-mini` with the role `developer`. The name depends on the model, not on the question. |

Everything else must be equal. This includes the order of messages, the order of tools, tool call ids, tool schemas, `strict`, `tool_choice`, `parallel_tool_calls` and `max_tokens`.

## Grades

`exact` means that every part of the request comes from recorded data or from a rule seen in a wire log. `approx` means that at least one part is a guess or has no fixture. `fidelity_notes` in the trajectory names each such part. An execution that cannot be rebuilt is skipped, and `skips.jsonl` gives the reason.

These parts lower the grade to `approx`:

- A chat model node other than OpenAI Chat Model, or the Responses API.
- A model option that adds a field to the request, such as `maxTokens`.
- A tool description that is an expression. n8n does not record its value.
- An automatic tool description, except for the HTTP Request tool. The text is in the n8n node type, not in the execution.
- A Code Tool schema or example in a form that no fixture covers, for example `oneOf`.
- A default that may not fit its own type. n8n then lists the parameter as required.
- A streamed execution of AI Agent 2.x.
- The cases listed in `docs/limits.md`: other agent versions, memory nodes and parser forms, and tools without a verified definition.
- The option `forceToolCallOnFirstIteration` as an expression. n8n does not record its value.

## How the tool history is checked

n8n records each prompt as plain text. The extractor writes the rebuilt history in the same form and compares it with the recorded prompt of every later model call, character by character. The execution is skipped if they differ. This check runs on every execution, not only on the fixtures.

The text before the history can differ between model calls, because n8n evaluates expressions such as `{{ $now }}` again each time. Each step then gets the text of its own call. This needs an expression in the system or user text, and the number of lines must stay the same.

It does not cover the tool definitions, because n8n records them nowhere. They rest on the rules below and on the wire-log fixtures.

AI Agent 2.x stores no tool history of its own. There the extractor reads the calls and results from the prompt of the next model call, which must continue the last one.

The chat history of a memory node is checked in the same way. It must stand between the system and the user text of the prompt.

## How the last answer is read

Some OpenAI-compatible servers may report the finish reason `stop` for a tool call. The extractor therefore looks at the recorded runs too. If a tool ran after the last model call, the execution is skipped, because the call is missing. If the output parser received something other than the text of the answer, the model called the parser tool.

## Known limits

See `docs/limits.md`.

## Rules for tool definitions

Seen in the wire logs of `v3-tools` and `v3-edges`:

- Disabled tool nodes are left out. The others are sent in reverse connection order.
- `$fromAI` type `json` is sent without a type. A parameter with a default is not required. Outer spaces of a description are removed, and an empty description is left out.
- A node without `$fromAI` calls is sent with an empty object schema, not with one string input.
- Property names that are whole numbers come first.
- For a Code Tool with an example, every property is required. A list inside a list has no item type.
- A Code Tool schema changes on its way through n8n:

| Declared | Sent |
|---|---|
| `title`, `examples`, empty `description` | left out |
| a property with a default, or without a type | not required |
| `integer` with an `enum` | `number` |
| an `enum` with one value | `const` |
| `anyOf` with plain types | a type list |
| the same with `integer` | `anyOf` |
| `items` without a type | left out |
| `/` in a `pattern` | `\/` |
| `additionalProperties: true` | `{}` |

## What was checked

| Check | Result |
|---|---|
| Rebuilt request equals the wire log, S1 to S5 (Gate 1) | 30 of 30 model calls |
| The same for S6 | 3 of 3 |
| The same for S7 (`v3-tools`, AI Agent 3) | 2 of 2 |
| The same for S8 (`v3-edges`, reasoning model, `$now`) | 3 of 3 |
| The same for S9 and S10 (`v3-memory`, two turns) | 8 of 8 |
| The same for S1 to S6 and S11 (`v2-basic`, AI Agent 2.2) | 14 of 14 |
| The same for S12 (`v3-parser`) | 2 of 2 |
| The same for S1 to S4 and S11 (`v3-streaming`) | 11 of 11 |
| The same for S13 (`v3-noschema`), without the descriptions of 2 inferred tools | 2 of 2 |
| Expected answers equal the script of the fake model | 38 of 38 executions |

`tests/e2e/test_fidelity.py` runs these checks on the stored fixtures, without Docker. They hold for n8n 3.7.6.

The schema rules were also compared with the conversion code of n8n 3.7.6 on random input: Code Tool schemas, examples and `$fromAI` calls. In 36,576 cases that the extractor calls certain, both results were equal. That script is not in this repository, because it runs n8n code (plan rule 3).
