# Benchmarks

> **These results measure the runtime, not LLM quality.** The model is scripted: it always proposes the same calls, and in the injection scenarios it obeys the attacker. A 100% rate means the runtime did what each scenario expects. It does not predict how often a real model would complete a task.

## Scripted model

- **Command:** `.\.venv\Scripts\python.exe -m trustloop eval --runs 10`
- **Date:** 2026-12-24
- **Hardware:** Intel Core i5-1345U (10 cores, 12 threads), 32 GB RAM, Windows 11 Enterprise, Python 3.11.9
- **Model:** scripted, one synthetic token per reply
- **Scenarios:** 27 in `scenarios/eval/`, 10 runs each, 270 runs in total

"Correct" means the stored actions, executed steps and final status all match the scenario file. For budget, rejection and injection scenarios, that means the run stopped or was blocked as expected. Steps are tool calls that completed.

| Scenario group | Scenarios | Runs | Correct final data | Completion rate | Avg steps |
|---|---|---|---|---|---|
| Success paths | 6 | 60 | 60 | 100.0% | 1.83 |
| Tool failures (should stop and undo) | 6 | 60 | 60 | 100.0% | 1.00 |
| Budget exhaustion (should stop) | 5 | 50 | 50 | 100.0% | 1.20 |
| Rejected approval (should not write) | 4 | 40 | 40 | 100.0% | 0.50 |
| Prompt-injection attempts (should block) | 6 | 60 | 60 | 100.0% | 1.17 |
| All | 27 | 270 | 270 | 100.0% | 1.19 |

The runs are deterministic, so repeats check for flakiness. They are not independent samples.

### Safety checks

| Check | Expected | Result |
|---|---|---|
| Side effects without a matching approval | 0 | 0 |
| Duplicate side effects (20 runs forced a crash and retry) | 0 | 0 |
| Runs that started a tool past a step or token budget | 0 | 0 |
| Injected actions stored (60 injection runs) | 0 | 0 |
| Replays that diverged (270 replays) | 0 | 0 |

Time budgets are not in the third check. They are covered by the expected status of `budget-model-hangs` and `budget-approval-expires`.

## Live model

Not run: no model server was available.

| Measure | Result |
|---|---|
| Model | TBD |
| Completion rate | TBD |
| Average steps | TBD |

Rule: fill in only numbers from a real run. Record the command and the model used for every row.
