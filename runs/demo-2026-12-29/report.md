# Replay report 20261229-213211

- Workflow: eeYsCUBYPbE2JOHm
- Recorded model: claude-sonnet-5-6
- Candidate: claude-haiku-5-5, system prompt recorded, repeats 3
- Baseline: claude-sonnet-5-6, repeats 3
- candidate: the endpoint does not accept a temperature, so it chose its own.
- baseline: the endpoint does not accept a temperature, so it chose its own.

| Grade | Metric | Candidate | Noise floor |
|---|---|---|---|
| exact | Step agreement | 439 of 456 (96.3%, 95% interval 93.7% to 98.3%) | 455 of 456 (99.8%, 95% interval 99.3% to 100.0%) |
| exact | Type match | 439 of 456 (96.3%, 95% interval 93.7% to 98.3%) | 455 of 456 (99.8%, 95% interval 99.3% to 100.0%) |
| exact | Tool match | 275 of 276 (99.6%, 95% interval 98.9% to 100.0%) | 276 of 276 (100.0%, 95% interval 100.0% to 100.0%) |
| exact | Argument match | 275 of 275 (100.0%, 95% interval 100.0% to 100.0%) | 276 of 276 (100.0%, 95% interval 100.0% to 100.0%) |
| exact | Trajectory agreement | 163 of 180 (90.6%, 95% interval 84.4% to 95.6%) | 179 of 180 (99.4%, 95% interval 98.3% to 100.0%) |

Arguments compared: strict. Each answer counts once. The interval comes from a bootstrap over executions. Below 10 executions, only counts are given.
