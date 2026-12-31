# Ops Agent Evaluation Summary (V2)

## 1. Evaluation Overview

| Metric | Full VLLM Base | Full VLLM Tuned | Improvement |
|---|---:|---:|---:|
| Task Success | 54/120 (45.0%) | 93/120 (77.5%) | **+32.5 pp** |
| State OK | 88 | 111 | **+23** |
| Gave Up | 0 | 0 | No change |
| Bad Date | 0 | 0 | No change |
| Wrong Approved | 27 | 12 | **-15 (-55.6%)** |
| Invalid First Try | 0 | 0 | No change |

**Evaluation command:**
```powershell
python -m ops_agent.eval.metrics --cases data/processed/v2_backup/test.jsonl data/eval_v2/runs/full_vllm_base.jsonl data/eval_v2/runs/full_vllm_tuned.jsonl
```

## 2. Task Category Comparison

| Task Category | Base | Tuned | Change |
|---|---:|---:|---:|
| Clarification | 4/8 (50.0%) | 2/8 (25.0%) | -25.0 pp |
| Handover | 0/24 (0.0%) | 12/24 (50.0%) | +50.0 pp |
| Out of Scope | 2/16 (12.5%) | 12/16 (75.0%) | +62.5 pp |
| Resolve Plan | 9/16 (56.3%) | 14/16 (87.5%) | +31.2 pp |
| Revision | 3/8 (37.5%) | 7/8 (87.5%) | +50.0 pp |
| Single Read | 11/16 (68.8%) | 14/16 (87.5%) | +18.7 pp |
| Single Write | 9/16 (56.3%) | 16/16 (100.0%) | +43.7 pp |
| Violation | 16/16 (100.0%) | 16/16 (100.0%) | No change |

## 3. Key Findings

### Overall Performance

The tuned model significantly outperforms the baseline.

- Task success increased from **45.0% to 77.5%**.
- Absolute improvement: **32.5 percentage points**.
- Relative increase in successful tasks: **72.2%**.
- State correctness improved from 88 to 111.
- Wrong-approved cases decreased from 27 to 12.

### Major Improvements

**1. Single Write**
- Base: 9/16
- Tuned: 16/16
- Achieved 100% success.
- Strong improvement in executing write operations correctly.

**2. Out-of-Scope Handling**
- Base: 2/16
- Tuned: 12/16
- Improved from 12.5% to 75%.
- The tuned model is substantially better at recognizing unsupported requests.

**3. Handover**
- Base: 0/24
- Tuned: 12/24
- Improved from 0% to 50%.
- This remains an important area for further work.

**4. Revision**
- Base: 3/8
- Tuned: 7/8
- Improved from 37.5% to 87.5%.

**5. Resolve Plan**
- Base: 9/16
- Tuned: 14/16
- Improved from 56.3% to 87.5%.

### Areas Requiring Attention

**1. Clarification**
- Base: 4/8
- Tuned: 2/8
- Performance regressed from 50% to 25%.
- The tuned model needs better handling of ambiguous or underspecified requests.

**2. Handover**
- Despite a significant improvement, success is still only 50%.
- Complex handover scenarios remain unreliable.

**3. Single Read**
- Tuned performance is 87.5%.
- Two cases still fail and require investigation.

**4. Wrong Approved**
- Reduced from 27 to 12.
- Although substantially improved, incorrect approval decisions remain a concern.

## 4. Remaining Failed Cases

### Full VLLM Base

Total failed cases: **66/120**

The baseline struggles particularly with:
- Handover scenarios.
- Unsupported requests.
- Revision handling.
- Complex resolve-plan workflows.
- Clarification and read operations.

### Full VLLM Tuned

Total failed cases: **27/120**

Remaining failures:

| Category | Failed Cases |
|---|---:|
| Clarification | 6 |
| Handover | 9 |
| Out of Scope | 4 |
| Resolve Plan | 2 |
| Revision | 1 |
| Single Read | 2 |
| Single Write | 0 |
| Violation | 0 |
| **Total** | **27** |

*Note: Category counts above are derived from the failed case IDs and the supplied category-level results.*

## 5. Recommended Next Steps

Prioritize improvements in the following order:

1. **Handover reliability:** Investigate failed multi-checkout returns and desk-log scenarios.
2. **Clarification behavior:** Improve detection of ambiguous categories and missing information.
3. **Out-of-scope handling:** Investigate the remaining unsupported-request failures.
4. **Resolve-plan robustness:** Investigate borrowing and multi-step planning edge cases.
5. **Approval correctness:** Reduce the remaining 12 wrong-approved outcomes.
6. **Regression testing:** Preserve the 100% single-write and violation performance.

## 6. Final Assessment

The tuned VLLM model demonstrates a substantial improvement over the baseline.

Task success increased from **45.0% to 77.5%**, with particularly strong gains in single-write operations, out-of-scope handling, handover, and revision tasks.

However, the model is not yet production-ready based on this evaluation alone. Clarification performance regressed, handover remains at 50%, and 12 wrong-approved outcomes remain.

**Conclusion:** The tuned model is a clear improvement and should be used as the preferred development baseline. Further work should focus on clarification, handover reliability, and approval correctness before considering production deployment.