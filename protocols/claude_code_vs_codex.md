# Claude Code vs Codex Protocol

This protocol compares memory behavior and doc architecture effects across agents while controlling for runtime differences.

## Intent

Identify which documentation architecture performs best for:

- Fact recall
- Hidden fact retrieval
- Delayed recall after filler turns
- Robustness under context overload

## Invariants

- Canonical facts/tasks are identical across agents.
- Only intended experimental factors vary per batch.
- Run order is randomized.
- Scoring logic is identical.

## Phase A (Claude Code First)

1. Filename discovery:
- Conditions: `doc_mode in {claude, agents, both}`, `architecture=mono`
- Goal: measure filename convention effects (`CLAUDE.md` bias)

2. Architecture effect under Claude naming:
- Conditions: `doc_mode=claude`, `architecture in {mono, toc}`
- Goal: isolate long root doc vs index+rules

3. Delayed memory:
- Use `--respect-turn-delay` for true filler-turn interference
- Goal: observe retention degradation by delay length

Execution preference:
- For Claude-first claims, run with native CLI runner: `scripts/run_plan_claude_code.py`
- Use API runner `scripts/run_plan_anthropic.py` for controlled delayed-memory phases and ablations

## Phase B (Codex)

Mirror Phase A with `doc_mode=agents` as native baseline, plus optional `both` control.

## Phase C (Cross-Agent)

Use matched conditions where both agents have semantically equivalent doc structure and identical task prompts.

## Required Reporting

Report per `(model, doc_mode, architecture, load)`:

- `n`
- `task_success_mean`
- `recall_mean`
- `hidden_hit_mean`
- `false_recall_rate_mean`
- `read_coverage_mean`
- `read_precision_mean`
- `input_tokens_mean`
- `latency_ms_mean`

Include `toc - mono` deltas with 95% CIs for each agent separately.

## Threats to Validity

- Native Claude Code behavior differs from API harness behavior.
- Small/unbalanced samples produce unstable estimates.
- Ceiling effects hide true architecture differences.
- Non-equivalent runtime tool permissions confound outcomes.

## Minimum Publishable Bar

- Balanced matrix with no missing cells.
- At least 10 repeats per cell (20 preferred).
- No forced root filename instructions that bias discovery.
- Delayed-memory phase executed with tool access disabled at final answer turn.
