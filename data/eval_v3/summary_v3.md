# Ops Agent: Evaluation Summary (v3)

120 test cases from `data/processed/v3/test.jsonl`.

## Results

| Run | Task success | Success %  | `state_ok` | `wrong_approved` |
|---|---|---|---|---|
| Tuned (vLLM) | **114/120** | 95.0% | 117 | 2 |
| Hosted | 106/120 | 88.3%% |  116 | 1 |
| Base (vLLM) | 54/120  | 45.0% |  90 | 23 |
| Scripted (harness check, not a model) | 120/120  | 100% |  120 | 0 |

All runs: `gave_up` 0, `bad_date` 0, `invalid_first_try` 0.

## By category

| Category | Base | Tuned | Hosted |
|---|---|---|---|
| handover | 0/24 | 21/24 | 24/24 |
| out_of_scope | 2/16 | 16/16 | 12/16 |
| violation | 16/16 | 16/16 | 12/16 |
| resolve_plan | 9/16 | 15/16 | 14/16 |
| single_read | 11/16 | 14/16 | 16/16 |
| single_write | 9/16 | 16/16 | 14/16 |
| clarification | 4/8 | 8/8 | 7/8 |
| revision | 3/8 | 8/8 | 7/8 |

## Takeaways

- Tuning raised task success from 54 to 114 and cut `wrong_approved` from 23 to 2.
- The biggest gains were in `handover` and `out_of_scope`.
- The tuned model is still behind the hosted model on `handover` and `single_read`, and has one more `wrong_approved`.

## Limitations

- The tuned vs. hosted gap (8 cases) is **not statistically significant** (exact McNemar, p ≈ 0.12). This does not show that the tuned model is better.
- Cases share templates across several dates, so they are not independent. The effective sample is smaller than 120.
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