# Demo results

Run on 2026-12-29 after `docs/demo-protocol.md`. All files are in `runs/demo-2026-12-29`. Open `report.html` there for every changed decision.

## Commands

`python dev/demo.py` printed and ran these commands. The tool was called `n8n-retrace` then. The command is now `n8n-agent-backtest`.

```sh
n8n-retrace snapshot --url http://127.0.0.1:5678 --workflow eeYsCUBYPbE2JOHm
n8n-retrace extract --workflow eeYsCUBYPbE2JOHm
n8n-retrace replay --workflow eeYsCUBYPbE2JOHm --model claude-haiku-5-5 --base-url https://api.anthropic.com/v1 --repeats 3 --baseline-model claude-sonnet-5-6 --baseline-base-url https://api.anthropic.com/v1 --baseline-repeats 3 --api-key-env RETRACE_DEMO_KEY --max-steps 3000
n8n-retrace report 20261229-213211 --prices dev/demo-prices.yaml
```

## Coverage

| Count | Value |
|---|---|
| Tickets sent, answered | 60, 60 |
| Executions graded `exact`, `approx`, skipped | 60, 0, 0 |
| Recorded model calls (steps) | 152 |
| Replay requests answered, missing | 912, 0 |

## Agreement with the record

The candidate is `claude-haiku-5-5`. The noise floor is `claude-sonnet-5-6` against its own record. Three repeats each, 60 executions, arguments compared `strict`.

| Metric | Candidate | Noise floor |
|---|---|---|
| Step agreement | 439 of 456 (96.3%, 95% interval 93.7% to 98.3%) | 455 of 456 (99.8%, 95% interval 99.3% to 100.0%) |
| Type match | 439 of 456 (96.3%, 95% interval 93.7% to 98.3%) | 455 of 456 (99.8%, 95% interval 99.3% to 100.0%) |
| Tool match | 275 of 276 (99.6%, 95% interval 98.9% to 100.0%) | 276 of 276 (100.0%, 95% interval 100.0% to 100.0%) |
| Argument match | 275 of 275 (100.0%, 95% interval 100.0% to 100.0%) | 276 of 276 (100.0%, 95% interval 100.0% to 100.0%) |
| Trajectory agreement | 163 of 180 (90.6%, 95% interval 84.4% to 95.6%) | 179 of 180 (99.4%, 95% interval 98.3% to 100.0%) |
| Steps with different decisions between repeats | 9 of 152 | 1 of 152 |

## Changed decisions

All are in the second model call of an execution.

| Record | Answer | Candidate | Noise floor |
|---|---|---|---|
| Final answer | `lookup_order` again with the same number | 12 | 0 |
| Final answer | `refund_order` | 4 | 1 |
| `refund_order` | Final answer | 1 | 0 |

The 5 changes from or to `refund_order` of the candidate and the one of the noise floor are in the template `lost_parcel`. The shop record of these tickets has the day of the order and no day of dispatch. The rule in the system message counts from the day of dispatch.

## Tokens and cost

Prices of 2026-12-29 from `dev/demo-prices.yaml`, for the same 456 calls:

| Model | Input tokens | Output tokens | Cost |
|---|---|---|---|
| `claude-sonnet-5-6` (noise floor) | 617,574 | 39,666 | 1.63 USD |
| `claude-haiku-5-5` (candidate) | 618,030 | 53,226 | 0.09 USD |

The recording in n8n cost another 0.55 USD. The sum is 2.27 USD, without the pilot.

## Notes

- The endpoint rejected `temperature` 0 for both models, so `replay` left it out. The recording had no temperature either.
- The pilot of 3 tickets came first, as the protocol says. Its run is not part of these numbers.
- The limits are in `docs/demo-protocol.md`.
