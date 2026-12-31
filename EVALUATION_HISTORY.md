# Ops Agent: Evaluation and Engineering History

This is how Ops Agent was evaluated from V0 to V3: what failed, what was decided, why, and what the results showed.

## Summary

| Version | Cases | Fine-tuned | Base | Hosted | Main focus |
| :-- | :-: | :-: | :-: | :-: | :-- |
| V0 | 36 | 72.2% (26/36) | 30.6% (11/36) | 83.3% (30/36) | Tool-call compatibility |
| V1, Ollama | 78 | 61.5% (48/78) | Not run | 89.7% (70/78) | Held-out templates |
| V1, vLLM | 78 | 70.5% (55/78) | Not run | 91.0% (71/78) | Serving configuration |
| V2 | 120 | 77.5% (93/120) | 45.0% (54/120) | Not run | Effect of fine-tuning |
| V3 | 160 | 95.6% (153/160) | 43.8% (70/160) | 88.8% (142/160) | Ambiguity and recovery |

> [!IMPORTANT]
> These numbers are **not a controlled trend**. Test cases, prompts, agent behavior, serving setup and evaluation procedure changed between versions. A higher score in a later version does not show that any single change caused it.

## V0: Can the model use the tools at all?

**Goal.** Get a first baseline for the hosted model, the untuned base model and the QLoRA fine-tuned model. Success was judged by executing tasks through the agent's tools.

**What failed.** The local 3B models often sent the plan's operations as a bare list, when the planning tool expected that list inside a named "operations" field. Plans that may have been usable were rejected for their shape before they could be judged.

**Decision.** Accept the bare list and wrap it into the expected structure.

**Why.** The intent was recoverable and the error was purely structural. Rejecting it measured formatting rather than planning. Plan validation, dry run and human approval were left unchanged, so the fix did not loosen any safety check.

**Results.**

| Model | Before fix | After fix |
| :-- | :-: | :-: |
| Fine-tuned | 21/36 (58.3%) | 26/36 (72.2%) |
| Base | 11/36 (30.6%) | 11/36 (30.6%) |
| Hosted | Not recorded | 30/36 (83.3%) |

On 10 newly drafted handover cases, the fine-tuned model passed 9, the hosted model 5 and the base model 0.

**Still broken.** Incorrect plans could still be approved. One read-only request led to unintended asset maintenance operations.

**Why V1 was needed.** The test set was small, and some cases were written after early results had been seen, which can bias them. Held-out templates were needed to test generalization.

## V1: Does it hold on held-out templates, and does serving matter?

**Goal.** Test on 78 cases from 13 held-out templates, then repeat with a different serving setup.

**Decision.** Run the fine-tuned model first through Ollama, then through vLLM.

- **Ollama** served an exported 8-bit (Q8_0) GGUF model. It was a practical, low-resource local setup.
- **vLLM** served the Hugging Face LoRA adapter at 16-bit (FP16) precision on a Colab T4 GPU.

**Why.** Export, quantization and serving settings can affect tool-calling behavior. Running the model without the 8-bit export was a way to check whether deployment was contributing to the failures.

**Results.**

| Run | Fine-tuned | Hosted |
| :-- | :-: | :-: |
| Ollama Q8_0 | 48/78 (61.5%) | 70/78 (89.7%) |
| vLLM FP16 | 55/78 (70.5%) | 71/78 (91.0%) |

**How to read this.** The agent prompt and code also changed between the two runs. The 9-point gain **cannot be credited to vLLM or to FP16**.

**Still broken.**

- Handover scored 2/12 in both fine-tuned runs.
- The inactive-violation scenario failed all 6 cases in the vLLM run.
- Single-write, revision and clarification tasks did well in the vLLM run, so the weakness was concentrated in specific task types.

**Other limits.** Only 13 templates, the same employees and assets as training, uncommitted code changes in the vLLM run, and no latency, throughput or cost measurements.

**Why V2 was needed.** The base model was not run on these cases, so the effect of fine-tuning could not be measured.

## V2: What does fine-tuning actually add?

**Goal.** Compare the base and fine-tuned models directly on 120 cases across eight task categories, both served through vLLM.

**Data.** 853 training, 93 validation and 120 test cases.

**Decisions and reasons.**

| Decision | Why |
| :-- | :-- |
| Require canonical employee and asset IDs, taken from the request or a tool result | A guessed or partial ID can act on the wrong person or asset |
| Require the lookup result before a plan is proposed | A plan made in the same step as the lookup relies on an ID the model has not yet seen |
| State supported and unsupported operations clearly, such as no extension of an existing checkout | The model should not improvise an action the system does not support |
| After a rejected plan, do not automatically try another asset or action | A rejection should not turn into an unrequested substitute |
| Add training examples for employee lists, handover desk logs, role-specific tools and unsupported requests | These behaviors needed more coverage |
| Pin test and validation templates, cache paraphrases and check for leakage | Keeps the split reproducible and lowers the risk of test examples leaking into training |

**Results.**

| Metric | Base | Fine-tuned |
| :-- | :-: | :-: |
| Task success | 54/120 (45.0%) | 93/120 (77.5%) |
| Correct end state | 88/120 | 111/120 |
| Incorrect plans approved | 27 | 12 |
| Handover | 0/24 | 12/24 |
| Out of scope | 2/16 | 12/16 |
| Single write | 9/16 | 16/16 |

Neither model gave up, produced a bad date or made an invalid first tool call.

**Still broken.** Handover passed only half the time, 12 incorrect plans were approved, and clarification was **worse after fine-tuning** (25% against 50% for the base model). Some read and resolve-then-plan cases also failed.

**Why V3 was needed.** The remaining failures were about acting on incomplete information. A larger test set with the hosted model restored was also needed.

## V3: Does the agent know when it does not know enough?

**Goal.** Compare base, fine-tuned and hosted models on 160 cases. A scripted baseline was added to check the test harness itself.

**Data.** 1,429 training, 119 validation and 160 test cases.

**Decisions and reasons.**

| Decision | Why |
| :-- | :-- |
| Reject plans that use an ambiguous ID and ask for clarification | A validly formatted ID can still be the wrong one when several records match |
| On a failed lookup, normalize the ID format, retry with the original description and give a clearer recovery instruction | One failed lookup should not end a recoverable task |
| Add handover examples with informal wording, irrelevant chatter, vague asset references, hard date phrases and extension requests | These mirror how requests are actually phrased and where the model struggled |
| Generate extra examples for handover, clarification, violation and out-of-scope tasks | Weak categories needed more weight than an even mix would give them |
| Train for two epochs instead of one | Part of the expanded V3 training run. Its separate effect was not measured |

**Results.**

| Metric | Base | Fine-tuned | Hosted | Scripted |
| :-- | :-: | :-: | :-: | :-: |
| Task success | 70/160 | 153/160 | 142/160 | 160/160 |
| Success rate | 43.8% | 95.6% | 88.8% | 100% |
| Correct end state | 116 | 157 | 155 | 160 |
| Incorrect plans approved | 34 | 3 | 1 | 0 |

The scripted column is a harness check, not a competing model.

| Category | Base | Fine-tuned | Hosted |
| :-- | :-: | :-: | :-: |
| Handover | 1/34 | 30/34 | 33/34 |
| Out of scope | 2/18 | 18/18 | 13/18 |
| Violation | 23/24 | 24/24 | 18/24 |
| Resolve then plan | 13/22 | 21/22 | 20/22 |
| Single read | 12/19 | 17/19 | 19/19 |
| Single write | 10/21 | 21/21 | 19/21 |
| Clarification | 5/11 | 11/11 | 10/11 |
| Revision | 4/11 | 11/11 | 10/11 |

**Is the fine-tuned model better than the hosted one?** Not proven.

- Case by case, 18 cases passed only with the fine-tuned model and 7 only with the hosted model (exact McNemar test, p ≈ 0.043).
- That test assumes independent cases. These cases repeat templates across dates.
- By template, the fine-tuned model was ahead on 7 and the hosted model on 3 (exact sign test, p ≈ 0.34). This is **not statistically significant**.

**Still broken.** The fine-tuned model approved 3 incorrect plans against 1 for the hosted model, and trailed it on handover and single reads. Each model was run only once.

## Where this leaves the project

V3 is the best aggregate result so far, but it does **not** justify unattended operation. The model proposes plans. Backend validation and human approval control consequential actions, and evaluation scores do not replace either.

**Next priorities:**

1. Drive incorrect approvals to zero.
2. Improve handover reliability.
3. Test on independently written templates.
4. Repeat each evaluation run several times.
5. Change one thing at a time, so improvements can be attributed to a cause.

## Evaluation artifacts

| Version | Location |
| :-- | :-- |
| V0 | Initial evaluation summary and 36-case results |
| V1 | `data/eval_v2/cases_unseen78.jsonl` and run files |
| V2 | `data/processed/v2/test.jsonl` and `data/eval_v2/runs/` |
| V3 | `data/processed/v3/test.jsonl`, `data/eval_v3/` and `data/eval_v3/summary_v3.md` |