# Ops Agent: Evaluation Summary (v3)

160 test cases from `data/processed/v3/test.jsonl`.

## Results

| Run | Task success | Success % | `state_ok` | `wrong_approved` |
|---|---|---|---|---|
| Tuned (vLLM) | **153/160** | 95.6% | 157 | 3 |
| Hosted | 142/160 | 88.8% | 155 | 1 |
| Base (vLLM) | 70/160 | 43.8% | 116 | 34 |
| Scripted (harness check, not a model) | 160/160 | 100% | 160 | 0 |

All runs: `gave_up` 0, `bad_date` 0, `invalid_first_try` 0.

## By category

| Category | Base | Tuned | Hosted |
|---|---|---|---|
| handover | 1/34 | 30/34 | 33/34 |
| out_of_scope | 2/18 | 18/18 | 13/18 |
| violation | 23/24 | 24/24 | 18/24 |
| resolve_plan | 13/22 | 21/22 | 20/22 |
| single_read | 12/19 | 17/19 | 19/19 |
| single_write | 10/21 | 21/21 | 19/21 |
| clarification | 5/11 | 11/11 | 10/11 |
| revision | 4/11 | 11/11 | 10/11 |

## Takeaways

- Tuning raised task success from 70 to 153 and cut `wrong_approved` from 34 to 3.
- The biggest gains were in `handover` and `out_of_scope`.
- The tuned model is still behind the hosted model on `handover` and `single_read`, and has two more `wrong_approved` (3 vs. 1).

## Limitations

- Tuned scored 11 cases higher than hosted. A case-level exact McNemar test gives p ≈ 0.043 (18 cases only tuned passed, 7 only hosted passed), but it assumes independent cases, which these are not.
- Grouped by template, tuned does better on 7 templates and hosted on 3 (exact sign test, p ≈ 0.34). This does not show that the tuned model is better.
- Cases share templates across several dates, so the effective sample is smaller than 160.
- Results come from one run per model.

## Reproduce

```bash
python -m ops_agent.eval.metrics --cases data/processed/v3/test.jsonl \
  data/eval_v3/runs/full_hosted.jsonl \
  data/eval_v3/runs/full_scripted.jsonl \
  data/eval_v3/runs/full_vllm_base.jsonl \
  data/eval_v3/runs/full_vllm_tuned.jsonl
```

This command scores saved run files. It does not regenerate them.