# Demo protocol

Written on 2026-12-29, before the first request to a model of the demo. Later changes are listed at the end with their reason.

## Commands

```sh
python dev/provision.py
python dev/demo.py --tickets 3
python dev/demo.py
```

`demo.py` asks for the key of the model API. It runs `snapshot`, `extract`, `replay` and `report` and prints each command.

## Question

How often does the candidate model make the same decision as the recorded model, and how often does the recorded model repeat its own decision?

## Setup

| Part | Value |
|---|---|
| n8n | 3.7.6, AI Agent 3.1, `dev/compose.yaml` |
| Workflow | `dev/workflows/support_triage.json` with the tools `lookup_order`, `lookup_customer`, `refund_order` and `escalate` |
| Tool backend | `dev/fakellm/server.py` with the records in `dev/fakellm/shop.json`. A refund or an escalation changes nothing. |
| Recorded model | `claude-sonnet-5-6` |
| Candidate model | `claude-haiku-5-5` |
| Address | `https://api.anthropic.com/v1`, the OpenAI-compatible endpoint |
| Tickets | 60 in `dev/tickets.json`: 12 templates with 5 variants, written by `dev/tickets.py` with seed 0 |
| Candidate repeats | 3 |
| Baseline repeats | 3 |
| Temperature | n8n sends none. `replay` sends 0 and leaves it out if the endpoint rejects it. The report says so. |

The tickets, names, addresses and orders are invented. The arguments of the tools are numbers, addresses and short codes. There is no argument with free text, because other words would count as another decision.

## Metrics

Main metric: step agreement of the candidate, and the noise floor. Both with N and a 95% interval, `--args-compare strict`.

Also reported: type match, tool match, argument match, trajectory agreement, unstable steps, the table of tools, tokens and cost. `docs/how-it-works.md` defines them. The prices are in `dev/demo-prices.yaml`.

The report does not say which decision is correct. Agreement with the recorded model is not a measure of quality.

## Rules

- Each ticket is sent to n8n once. A failed ticket is not sent again. It is counted and left out.
- Only executions graded `exact` are used. Skipped and `approx` executions are counted with their reasons.
- An answer that is missing after the retries of `replay` is counted as missing. The run may be continued with `--run-id` to send the missing requests. This does not repeat answered ones.
- The demo needs 50 executions or more after these rules. With fewer, the cause is fixed, this file gets an entry, and all 60 tickets run again. The first run is kept.
- The result is published whatever it is. No ticket, model or repeat count changes after the full run.

## Pilot

Three tickets run first, one from every 20. The pilot checks that the endpoint works with n8n and measures the cost. Its answers do not enter the result, but the same three tickets are also part of the 60. After the pilot, only technical faults may be fixed. The tickets, the system message, the models and the metrics stay.

## Requests to a real model before this protocol

One test. `qwen2.5:7b` in Ollama 0.40.24 answered 33 recorded steps of the test scenarios in a check of `replay`. It used another workflow and another record, and it had no part in the choices above. The full path of this demo was rehearsed with the fake model only.

## Limits of the demo

- The five variants of a template are similar. The interval treats all executions as independent, so it is too narrow for tickets of other kinds.
- The tickets are synthetic and short. The result does not carry over to other workflows.
- The endpoint is a compatibility layer. It ignores `strict` in tool definitions and `seed`.
- Thinking is on by default for both models. The endpoint does not return it, so it is not sent back in later steps.

## Changes

- 2026-12-29: the first start of the pilot ended with `401 Invalid Anthropic API Key` for all three tickets. No model answered. `demo.py` now checks the key with a request for the list of models before it sends a ticket. The pilot starts again.
