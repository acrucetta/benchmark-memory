# Agent Docs Memory Benchmark

Benchmark how documentation architecture affects agent recall, hidden-fact detection, and context efficiency.

This harness is now structured as **Claude-first**, then reusable for Codex.

## Primary Question

For memory-heavy tasks, which structure performs better:

- `mono`: single long root doc (`CLAUDE.md` or `AGENTS.md`)
- `toc`: short root index + modular docs (`.claude/rules/*` or `docs/*`)

## Tracks

- `claude` doc mode:
  - root `CLAUDE.md`
  - modular `.claude/rules/*` in `toc`
- `agents` doc mode:
  - root `AGENTS.md`
  - modular `docs/*` in `toc`
- `both` doc mode:
  - both filename conventions in one variant (filename-discovery control)

## Layout

- `spec/knowledge_base.json`: canonical facts and distractors
- `spec/tasks.json`: benchmark tasks and target fact IDs
- `scripts/build_doc_variants.py`: generates variants for `doc_mode x architecture x load`
- `scripts/make_run_plan.py`: randomized run plan with `doc_mode` dimension
- `scripts/run_plan_anthropic.py`: Anthropic API runner with file-read tool loop
- `scripts/run_plan_claude_code.py`: native Claude Code CLI runner in isolated temp workdirs
- `scripts/grade_results.py`: per-attempt metrics
- `scripts/summarize_results.py`: grouped summaries + confidence intervals
- `protocols/claude_code_vs_codex.md`: experiment protocol and validity guardrails

## Important Method Notes

- The Anthropic runner is API-based and useful for controlled experiments.
- It is not identical to native Claude Code runtime behavior.
- To test delayed memory more honestly, use `--respect-turn-delay` in the runner.
- For native Claude Code behavior, use `run_plan_claude_code.py`.

## Build Variants

Claude-first variants:

```bash
python3 scripts/build_doc_variants.py --doc-modes claude
```

Filename-discovery controls:

```bash
python3 scripts/build_doc_variants.py --doc-modes agents,claude,both
```

## Claude-First Experiment Plan

### 1) Filename Discovery (control for CLAUDE.md vs AGENTS.md)

```bash
python3 scripts/build_doc_variants.py --doc-modes agents,claude,both --architectures mono --loads low,high
python3 scripts/make_run_plan.py \
  --models claude-opus-4-6,claude-sonnet-4-5-20250929 \
  --doc-modes agents,claude,both \
  --architectures mono \
  --loads low,high \
  --repeats 10 \
  --seed 13 \
  --out results/run_plan_claude_filename.jsonl
```

### 2) Architecture Test (within Claude convention)

```bash
python3 scripts/build_doc_variants.py --doc-modes claude --architectures mono,toc --loads low,high
python3 scripts/make_run_plan.py \
  --models claude-opus-4-6,claude-sonnet-4-5-20250929 \
  --doc-modes claude \
  --architectures mono,toc \
  --loads low,high \
  --repeats 10 \
  --seed 13 \
  --out results/run_plan_claude_architecture.jsonl
```

### 3) Delayed Memory Test (enforce filler turns before answer)

```bash
export ANTHROPIC_API_KEY=...
python3 scripts/run_plan_anthropic.py \
  --run-plan results/run_plan_claude_architecture.jsonl \
  --out results/raw_results_claude_architecture.jsonl \
  --temperature 0 \
  --respect-turn-delay \
  --max-steps 12 \
  --overwrite
```

Grade + summarize:

```bash
python3 scripts/grade_results.py \
  --run-plan results/run_plan_claude_architecture.jsonl \
  --raw-results results/raw_results_claude_architecture.jsonl \
  --tasks spec/tasks.json \
  --manifest variants/manifest.json \
  --out results/graded_results_claude_architecture.jsonl

python3 scripts/summarize_results.py \
  --graded results/graded_results_claude_architecture.jsonl \
  --out-dir results/summary_claude_architecture
```

## Native Claude Code Run (Recommended for Claude-first claims)

```bash
export ANTHROPIC_API_KEY=...
python3 scripts/run_plan_claude_code.py \
  --run-plan results/run_plan_claude_architecture.jsonl \
  --out results/raw_results_claude_code_architecture.jsonl \
  --timeout-sec 240 \
  --overwrite

python3 scripts/grade_results.py \
  --run-plan results/run_plan_claude_architecture.jsonl \
  --raw-results results/raw_results_claude_code_architecture.jsonl \
  --tasks spec/tasks.json \
  --manifest variants/manifest.json \
  --out results/graded_results_claude_code_architecture.jsonl

python3 scripts/summarize_results.py \
  --graded results/graded_results_claude_code_architecture.jsonl \
  --out-dir results/summary_claude_code_architecture
```

Isolation notes:
- Each attempt runs in `/tmp/claude-code-bench/<attempt_id>`.
- Only that variant's files are copied into the attempt directory.
- `opened_files` are normalized to attempt-relative paths.

## Smoke Tests

```bash
make smoke
make smoke_claude
```

## Metrics

- `task_success`
- `recall`
- `hidden_hit`
- `hidden_recall`
- `false_recall_rate`
- `read_coverage`
- `read_precision`
- `input_tokens`, `output_tokens`, `latency_ms`

## Scientific Rigor Checklist

- Freeze benchmark files and model IDs before each run batch.
- Use fresh sessions per attempt.
- Randomize run order with fixed seed.
- Keep tool permissions and temperature fixed within a batch.
- Use balanced cells and enough repeats (10 minimum, 20 preferred).
