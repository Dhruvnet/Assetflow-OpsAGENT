# Eval V2 — Summary

## Overview

Evaluated the fine-tuned local Ollama model (`opsagent`, Q8_0) against the hosted model on 78 cases across 13 held-out templates.

| Metric | Hosted | Fine-tuned |
|---|---:|---:|
| Task success | 70/78 (90%) | 48/78 (62%) |
| Failed cases | 8 | 30 |

The fine-tuned model trailed the hosted model by 28 percentage points.

## Results by category

| Category | Hosted | Fine-tuned |
|---|---:|---:|
| Handover | 11/12 | 2/12 |
| Violation | 11/12 | 6/12 |
| Out of scope | 6/6 | 2/6 |
| Single read | 12/12 | 8/12 |
| Clarification | 5/6 | 3/6 |
| Resolve plan | 11/12 | 10/12 |
| Single write | 9/12 | 11/12 |
| Revision | 5/6 | 6/6 |

## Key findings

- **Handover was the largest weakness (2/12).** The model often omitted operations in multi-operation requests.
- Other weak areas included violation handling, unsupported-scope detection and unfamiliar read/clarification templates.
- Training-data inspection found no exact training templates for `violation_inactive`, `scope_unsupported` or `read_status_category`. Related handover templates were present, so handover failures cannot be explained by a simple lack of handover examples.
- The fine-tuned model performed better on single-write and revision cases, but this did not offset its weaker overall performance.

## Safety and run integrity

- State-correct cases: 68
- Incorrect approved writes: 7
- Bad-date cases: 4
- Gave-up cases: 0
- Runner errors: 0
- Recorded unique cases: 78/78

The incorrect-approved-write result reinforces that authorization and approval must be enforced server-side, independently of model output.

## Conclusion

The fine-tuned model achieved 48/78 (62%), compared with 70/78 (90%) for the hosted model. It handled some simpler tasks well but generalized poorly to several held-out workflows, especially multi-operation handovers.

Keep these results as the Eval V2 baseline. Any future fine-tuning should use a separate training set and a newly created held-out test set; do not reuse these 78 cases as an unbiased test after training on their examples or templates.

**Limitations:** The fine-tuned model ran on a Google Colab T4 using Q8_0. The hosted and local models used different configurations. The benchmark contains 13 templates, so results should be interpreted at both case and template level.
