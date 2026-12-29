# Replay report demo

- Workflow: lGppKJ8NCyP0GTl1
- Recorded model: fake-1
- Candidate: contrarian, system prompt recorded, repeats 1
- Baseline: fake-1, repeats 2

| Grade | Metric | Candidate | Noise floor |
|---|---|---|---|
| exact | Step agreement | 25 of 32 (78.1%, 95% interval 65.5% to 90.0%) | 64 of 64 (100.0%, 95% interval 100.0% to 100.0%) |
| exact | Type match | 29 of 32 (90.6%, 95% interval 80.0% to 100.0%) | 64 of 64 (100.0%, 95% interval 100.0% to 100.0%) |
| exact | Tool match | 14 of 17 (82.4%, 95% interval 62.5% to 100.0%) | 34 of 34 (100.0%, 95% interval 100.0% to 100.0%) |
| exact | Argument match | 11 of 13 (84.6%, 95% interval 61.5% to 100.0%) | 32 of 32 (100.0%, 95% interval 100.0% to 100.0%) |
| exact | Trajectory agreement | 9 of 16 (56.2%, 95% interval 31.2% to 81.2%) | 32 of 32 (100.0%, 95% interval 100.0% to 100.0%) |
| approx | Step agreement | 2 of 2 | 4 of 4 |
| approx | Type match | 2 of 2 | 4 of 4 |
| approx | Tool match | 1 of 1 | 2 of 2 |
| approx | Argument match | 1 of 1 | 2 of 2 |
| approx | Trajectory agreement | 1 of 1 | 2 of 2 |

Arguments compared: strict. Each answer counts once. The interval comes from a bootstrap over executions. Below 10 executions, only counts are given.
