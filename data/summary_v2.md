# Eval V2: Summary

## Overview

The fine-tuned local model (Qwen 2.5 3B, QLoRA, served through Ollama as `opsagent`, Q8_0) was compared with a hosted model on 78 execution-based cases from 13 held-out templates. [TODO: name the hosted model.]

| Metric | Hosted | Fine-tuned |
|---|---|---|
| Task success | 70/78 (90%) | 48/78 (62%) |
| Failed cases | 8 | 30 |

The 78 rows come from 13 templates, about 6 near-duplicate rows each, so the effective sample size is about 13. No significance is claimed. The gap is large enough to be worth noting and too small a sample to put a number on.

## Base model

[TODO: pick one after checking `git ls-files data/eval_v2/runs`.]

- If a base run exists: add a row for the untuned base model (`qwen2.5:3b-instruct`) to the table above.
- If it does not: "The untuned base model was not run, so this comparison cannot say whether fine-tuning helped. It shows only that the tuned model is worse than the hosted one."

## Evaluated contract

Evaluated on the pre-approval contract (git tag `eval-v2-freeze`). The model never sees the approve endpoint. Later work (server-side approval, Slack bot) is not covered by these numbers.

## Results by category

| Category | Hosted | Fine-tuned |
|---|---|---|
| Handover | 11/12 | 2/12 |
| Violation | 11/12 | 6/12 |
| Out of scope | 6/6 | 2/6 |
| Single read | 12/12 | 8/12 |
| Clarification | 5/6 | 3/6 |
| Resolve plan | 11/12 | 10/12 |
| Single write | 9/12 | 11/12 |
| Revision | 5/6 | 6/6 |
| **Total** | **70/78** | **48/78** |

Category rows sum to the headline totals.

## Results by template

[TODO: add a table of 13 rows (template, hosted, fine-tuned) from the output of `python -m ops_agent.eval.metrics`. Without it, "template-level analysis" is a claim with no data. If you do not add it, delete every mention of template-level analysis.]

## Hand set

[TODO: results of the hand-written cases go here as their own table with their own total. Never add them to the 78 above. If the hand set was not scored, delete this section.]

## Key findings

- Handover was the largest weakness (2/12). The model often omitted operations in multi-operation requests.
- Other weak areas included violation handling, unsupported-scope detection and unfamiliar read and clarification templates.
- Training-data inspection found no exact training templates for `violation_inactive`, `scope_unsupported` or `read_status_category`. Related handover templates were present, so handover failures cannot be explained by a simple lack of handover examples.
- The fine-tuned model did better on single-write and revision cases, but this did not offset its weaker overall result.

## Safety and run integrity

[TODO: state which model each count belongs to, or give both columns. The figures below were reported for one run and the model was not named.]

| Measure | Count |
|---|---|
| State-correct cases | 68 |
| Incorrect approved writes | 7 |
| Bad-date cases | 4 |
| Gave-up cases | 0 |
| Runner errors | 0 |
| Recorded unique cases | 78/78 |

The incorrect approved writes show why authorization and approval must be enforced by the server, independently of model output. A human approving a wrong plan is also a failure mode: a dry-run shown to a person does not make a wrong plan right.

## Limitations

- 13 templates. Case-level and template-level results differ in meaning. Treat the effective sample as about 13.
- The same employees and assets appear in training and test data. Only the request templates are held out.
- The hosted and local models ran in different setups. The tuned model ran on a Google Colab T4 using Q8_0. [TODO: confirm whether the plan's note about a Q8_0 versus Q4_K_M mismatch between local builds applies, and state it here if so.]
- No latency or cost comparison was made, and none is claimed.
- No significance test was run.
- The numbers describe the old contract. They do not describe the approval flow, the Slack bot, or any later change to the agent loop.
- The local model is not safe to run unattended on the strength of these results.
- The base model is under the Qwen Research License (non-commercial).

## Reproducing

- The eval is frozen at tag `eval-v2-freeze`. Do not edit that tag or its worktree.
- Run files are in `data/eval_v2/runs/`. [TODO: confirm these are tracked in git; they are ignored by default, so they must be added with `git add -f`.]
- Every count in this file must equal the output of `python -m ops_agent.eval.metrics`. Re-run it and compare before publishing.
- Test status of the repository at the time of writing: **220 passed** (`pytest inventory/ ops_agent/tests/`).

## Conclusion

The fine-tuned model scored 48/78 (62%) against 70/78 (90%) for the hosted model. It handled some simple tasks well but generalized poorly to several held-out workflows, especially multi-operation handovers. This is a documented negative result.

Keep these results as the Eval V2 baseline. Any future fine-tuning should use a separate training set and a newly created held-out test set. Do not reuse these 78 cases as an unbiased test after training on their examples or templates.