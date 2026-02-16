#!/usr/bin/env python3
"""Grade raw benchmark outputs into structured metrics."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set


FACT_ID_PATTERN = re.compile(r"\b[FD]\d{3}\b")


def load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_jsonl(path: Path) -> List[dict]:
    rows: List[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def extract_fact_ids(text: str) -> List[str]:
    return sorted(set(FACT_ID_PATTERN.findall(text)))


def normalized_fact_ids(value: object, fallback_text: str) -> List[str]:
    if isinstance(value, list):
        return sorted({str(item).strip() for item in value if str(item).strip()})
    return extract_fact_ids(fallback_text)


def safe_div(numerator: int, denominator: int) -> Optional[float]:
    if denominator == 0:
        return None
    return numerator / denominator


def pick_set(items: Iterable[str]) -> Set[str]:
    return {item for item in items if item}


def location_options_for_fact(raw_value: object) -> List[str]:
    if isinstance(raw_value, str):
        return [raw_value]
    if isinstance(raw_value, list):
        return [str(item) for item in raw_value if str(item)]
    return []


def resolve_fact_location_map(
    *,
    location_map: dict,
    plan_row: dict,
) -> Dict[str, object]:
    architecture = plan_row["architecture"]
    load = plan_row["load"]
    doc_mode = plan_row.get("doc_mode", "agents")

    # schema v2
    if doc_mode in location_map:
        return location_map[doc_mode][architecture][load]

    # legacy schema fallback
    if architecture in location_map:
        return location_map[architecture][load]

    raise KeyError(
        f"Cannot resolve fact locations for doc_mode={doc_mode}, architecture={architecture}, load={load}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-plan", required=True, help="Run plan JSONL path.")
    parser.add_argument("--raw-results", required=True, help="Raw results JSONL path.")
    parser.add_argument("--tasks", required=True, help="Task JSON path.")
    parser.add_argument("--manifest", required=True, help="Variant manifest JSON path.")
    parser.add_argument("--out", required=True, help="Output graded JSONL path.")
    args = parser.parse_args()

    plan_rows = load_jsonl(Path(args.run_plan))
    raw_rows = load_jsonl(Path(args.raw_results))
    tasks_blob = load_json(Path(args.tasks))
    manifest = load_json(Path(args.manifest))

    plan_by_id: Dict[str, dict] = {row["attempt_id"]: row for row in plan_rows}
    task_by_id: Dict[str, dict] = {task["id"]: task for task in tasks_blob["tasks"]}
    hidden_facts = pick_set(manifest.get("hidden_fact_ids", []))
    location_map = manifest["fact_locations"]

    graded_rows: List[dict] = []
    missing_attempt_ids: List[str] = []
    unknown_attempt_ids: List[str] = []

    for raw in raw_rows:
        attempt_id = raw.get("attempt_id")
        if not isinstance(attempt_id, str) or not attempt_id:
            unknown_attempt_ids.append(str(attempt_id))
            continue
        if attempt_id not in plan_by_id:
            unknown_attempt_ids.append(attempt_id)
            continue

        plan = plan_by_id[attempt_id]
        task = task_by_id[plan["task_id"]]

        final_response = str(raw.get("final_response", ""))
        cited_fact_ids = normalized_fact_ids(raw.get("cited_fact_ids"), final_response)
        cited_set = pick_set(cited_fact_ids)
        required_set = pick_set(task["required_fact_ids"])
        forbidden_set = pick_set(task.get("forbidden_fact_ids", []))

        true_positives = len(cited_set & required_set)
        recall = safe_div(true_positives, len(required_set))
        precision = safe_div(true_positives, len(cited_set))
        false_recall_rate = safe_div(len(cited_set & forbidden_set), len(forbidden_set))

        hidden_required = required_set & hidden_facts
        hidden_recall = safe_div(len(cited_set & hidden_required), len(hidden_required))
        hidden_hit = None
        if hidden_required:
            hidden_hit = int(hidden_required <= cited_set)

        fact_locations = resolve_fact_location_map(location_map=location_map, plan_row=plan)
        opened_files = pick_set(raw.get("opened_files", []))

        required_file_options: Dict[str, List[str]] = {}
        all_relevant_paths: Set[str] = set()
        for fact_id in required_set:
            options = location_options_for_fact(fact_locations.get(fact_id))
            required_file_options[fact_id] = options
            all_relevant_paths.update(options)

        facts_with_any_relevant_open = 0
        for fact_id, options in required_file_options.items():
            if pick_set(options) & opened_files:
                facts_with_any_relevant_open += 1

        relevant_opened = opened_files & all_relevant_paths
        read_coverage = safe_div(facts_with_any_relevant_open, len(required_file_options))
        read_precision = safe_div(len(relevant_opened), len(opened_files))

        success = int(
            (recall == 1.0)
            and (false_recall_rate in (None, 0.0))
            and (hidden_hit in (None, 1))
        )

        graded = {
            **plan,
            "final_response": final_response,
            "cited_fact_ids": cited_fact_ids,
            "opened_files": sorted(opened_files),
            "required_files": sorted(all_relevant_paths),
            "required_file_options": required_file_options,
            "relevant_opened_files": sorted(relevant_opened),
            "true_positives": true_positives,
            "recall": recall,
            "precision": precision,
            "hidden_recall": hidden_recall,
            "hidden_hit": hidden_hit,
            "false_recall_rate": false_recall_rate,
            "read_coverage": read_coverage,
            "read_precision": read_precision,
            "task_success": success,
            "input_tokens": raw.get("input_tokens"),
            "output_tokens": raw.get("output_tokens"),
            "latency_ms": raw.get("latency_ms"),
            "status": raw.get("status", "unknown"),
        }
        graded_rows.append(graded)

    seen_attempts = {row["attempt_id"] for row in raw_rows if "attempt_id" in row}
    for plan_row in plan_rows:
        if plan_row["attempt_id"] not in seen_attempts:
            missing_attempt_ids.append(plan_row["attempt_id"])

    write_jsonl(Path(args.out), graded_rows)

    print(f"Wrote graded results: {args.out}")
    print(f"Graded rows: {len(graded_rows)}")
    print(f"Missing attempts from run plan: {len(missing_attempt_ids)}")
    print(f"Unknown or invalid attempt IDs in raw results: {len(unknown_attempt_ids)}")

    if missing_attempt_ids:
        print("First missing attempt IDs:", ", ".join(missing_attempt_ids[:10]))
    if unknown_attempt_ids:
        print("First unknown attempt IDs:", ", ".join(unknown_attempt_ids[:10]))


if __name__ == "__main__":
    main()

