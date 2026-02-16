PYTHON ?= python3

.PHONY: build build_claude plan plan_claude mock grade summary smoke smoke_claude run_claude_code_pilot

build:
	$(PYTHON) scripts/build_doc_variants.py --doc-modes agents

build_claude:
	$(PYTHON) scripts/build_doc_variants.py --doc-modes claude

plan:
	$(PYTHON) scripts/make_run_plan.py \
		--models gpt-5.3-codex \
		--doc-modes agents \
		--architectures mono,toc \
		--loads low,high \
		--repeats 10 \
		--seed 13 \
		--out results/run_plan.jsonl

plan_claude:
	$(PYTHON) scripts/make_run_plan.py \
		--models claude-opus-4-6,claude-sonnet-4-5-20250929 \
		--doc-modes claude \
		--architectures mono,toc \
		--loads low,high \
		--repeats 5 \
		--seed 13 \
		--out results/run_plan_claude.jsonl

mock:
	$(PYTHON) scripts/make_mock_results.py \
		--run-plan results/run_plan.jsonl \
		--tasks spec/tasks.json \
		--manifest variants/manifest.json \
		--out results/mock_raw_results.jsonl \
		--seed 99

grade:
	$(PYTHON) scripts/grade_results.py \
		--run-plan results/run_plan.jsonl \
		--raw-results results/mock_raw_results.jsonl \
		--tasks spec/tasks.json \
		--manifest variants/manifest.json \
		--out results/mock_graded_results.jsonl

summary:
	$(PYTHON) scripts/summarize_results.py \
		--graded results/mock_graded_results.jsonl \
		--out-dir results/mock_summary

smoke: build plan mock grade summary
	@echo "Smoke pipeline complete."

smoke_claude:
	$(PYTHON) scripts/build_doc_variants.py --doc-modes claude
	$(PYTHON) scripts/make_run_plan.py \
		--models claude-opus-4-6 \
		--doc-modes claude \
		--architectures mono,toc \
		--loads low,high \
		--repeats 1 \
		--seed 13 \
		--out results/run_plan_claude_smoke.jsonl
	$(PYTHON) scripts/make_mock_results.py \
		--run-plan results/run_plan_claude_smoke.jsonl \
		--tasks spec/tasks.json \
		--manifest variants/manifest.json \
		--out results/mock_raw_results_claude_smoke.jsonl \
		--seed 99
	$(PYTHON) scripts/grade_results.py \
		--run-plan results/run_plan_claude_smoke.jsonl \
		--raw-results results/mock_raw_results_claude_smoke.jsonl \
		--tasks spec/tasks.json \
		--manifest variants/manifest.json \
		--out results/mock_graded_results_claude_smoke.jsonl
	$(PYTHON) scripts/summarize_results.py \
		--graded results/mock_graded_results_claude_smoke.jsonl \
		--out-dir results/mock_summary_claude_smoke
	@echo "Claude smoke pipeline complete."

run_claude_code_pilot:
	$(PYTHON) scripts/run_plan_claude_code.py \
		--run-plan results/run_plan_claude_smoke.jsonl \
		--out results/raw_results_claude_code_pilot.jsonl \
		--max-attempts 4 \
		--timeout-sec 240 \
		--overwrite
