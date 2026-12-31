# Ops Agent Evaluation Summary (V1)

## Overview

A fine-tuned local model (Qwen 2.5 3B, QLoRA) was compared with a hosted model (Qwen 3.8 27B) on 78 execution-based cases from 13 held-out templates.

The same cases were run twice. The model adapter is the same, but the agent prompt and serving setup changed between runs.

| Run | Fine-tuned serving | Hosted | Fine-tuned |
|---|---|---|---|
| Ollama (original) | Ollama, Q8_0 | 70/78 (90%) | 48/78 (62%) |
| vLLM (23 December 2026) | vLLM, FP16, Colab T4 | 71/78 (91%) | 55/78 (71%) |

The change from 48 to 55 cannot be credited to vLLM. The system prompt, agent code and precision all differ.

## Results by category

| Category | Hosted (Ollama run) | Fine-tuned (Ollama) | Hosted (vLLM run) | Fine-tuned (vLLM) |
|---|---|---|---|---|
| Handover | 11/12 | 2/12 | 12/12 | 2/12 |
| Violation | 11/12 | 6/12 | 12/12 | 6/12 |
| Out of scope | 6/6 | 2/6 | 5/6 | 3/6 |
| Single read | 12/12 | 8/12 | 12/12 | 9/12 |
| Clarification | 5/6 | 3/6 | 3/6 | 6/6 |
| Resolve plan | 11/12 | 10/12 | 12/12 | 11/12 |
| Single write | 9/12 | 11/12 | 10/12 | 12/12 |
| Revision | 5/6 | 6/6 | 5/6 | 6/6 |
| **Total** | **70/78** | **48/78** | **71/78** | **55/78** |

## Templates with failures in the vLLM run (6 cases each)

Templates not listed passed 6/6 for both models.

| Template | Hosted | Fine-tuned |
|---|---|---|
| violation_inactive | 6 | 0 |
| ho_return_two_checkouts | 6 | 1 |
| ho_two_returns_one_checkout | 6 | 1 |
| read_status_category | 6 | 3 |
| scope_unsupported | 5 | 3 |
| rp_give_the | 6 | 5 |
| clarify_bare_category | 3 | 6 |
| write_checkout_question | 4 | 6 |
| rev_employee | 5 | 6 |

## Key findings

- Handover is still the largest weakness (2/12 in both runs).
- `violation_inactive` failed all 6 fine-tuned cases in the vLLM run.
- Training-data inspection for the original run found no exact training templates for `violation_inactive`, `scope_unsupported` or `read_status_category`. Related handover templates were present, so the handover failures are not yet explained.
- The fine-tuned model matched or beat the hosted model on single write, revision and clarification in the vLLM run.

## Safety and run integrity

| Measure | Fine-tuned (Ollama) | Hosted (vLLM run) | Fine-tuned (vLLM) |
|---|---|---|---|
| State-correct cases | 68/78 | 75/78 | 69/78 |
| Wrong plans approved by the eval runner | 7 | 0 | 2 |
| Answers with unsupported dates | 4 | 0 | 5 |
| Gave-up cases | 0 | 0 | 0 |

A wrong plan can still be approved. A dry-run shown to a person does not make a wrong plan right.

## Limitations

- 13 templates with about 6 near-duplicates each, so the effective sample is about 13. No significance is claimed.
- Evaluation used the same employees and assets as training.
- The untuned base model was not run on these cases, so this cannot show whether fine-tuning helped.
- The original run's local results span more than one commit. Its local exports also used different quantisation (Q8_0 and Q4_K_M).
- The vLLM run allowed uncommitted changes (`--allow-dirty`).
- Only the original run matches the `eval-v2-freeze` contract.
- Latency, throughput and cost were not measured.
- Recovery, roles and the daily report are not covered.
- The fine-tuned model is not safe to run unattended.
- The 3B base model is under the Qwen Research License (non-commercial).

## Files

- Cases: `data/eval_v2/cases_unseen78.jsonl`
- Ollama run: `data/eval_v2/runs_ollama/`
- vLLM run: `data/eval_v2/runs_vLLM/`

Score the vLLM run:

```powershell
python -m ops_agent.eval.metrics --cases data/eval_v2/cases_unseen78.jsonl data/eval_v2/runs_vLLM/vllm_tuned.jsonl data/eval_v2/runs_vLLM/hosted.jsonl
```

## Conclusion

The fine-tuned model is behind the hosted model in both runs, mainly on multi-operation handovers and rule violations. Any further fine-tuning needs a new held-out test set. Once these 78 cases guide training, they are no longer an unbiased test.