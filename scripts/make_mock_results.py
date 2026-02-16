#!/usr/bin/env python3
"""Create synthetic raw benchmark outputs for pipeline smoke testing."""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Dict, List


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


def write_jsonl(path: Path, rows: List[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def architecture_skill_bonus(architecture: str) -> float:
    if architecture == "toc":
        return 0.12
    return 0.0


def load_penalty(load: str) -> float:
    if load == "high":
        return 0.15
    return 0.0


def sample_cited_facts(
    rng: random.Random, required: List[str], forbidden: List[str], p_hit: float
) -> List[str]:
    cited: List[str] = []
    for fid in required:
        if rng.random() < p_hit:
            cited.append(fid)
    if forbidden and rng.random() < 0.18:
        cited.append(rng.choice(forbidden))
    if rng.random() < 0.1:
        cited.append("F001")
    return sorted(set(cited))


def resolve_fact_paths_for_attempt(manifest: dict, attempt: dict, fact_id: str) -> List[str]:
    location_map = manifest["fact_locations"]
    architecture = attempt["architecture"]
    load = attempt["load"]
    doc_mode = attempt.get("doc_mode", "agents")

    if doc_mode in location_map:
        value = location_map[doc_mode][architecture][load].get(fact_id, [])
    else:
        value = location_map[architecture][load].get(fact_id, [])

    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value if str(item)]
    return []


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-plan", required=True, help="Run plan JSONL path.")
    parser.add_argument("--tasks", required=True, help="Task JSON path.")
    parser.add_argument("--manifest", required=True, help="Variant manifest JSON path.")
    parser.add_argument("--out", required=True, help="Output mock raw results JSONL path.")
    parser.add_argument("--seed", type=int, default=99, help="Random seed.")
    args = parser.parse_args()

    rng = random.Random(args.seed)
    run_plan = load_jsonl(Path(args.run_plan))
    tasks_blob = load_json(Path(args.tasks))
    manifest = load_json(Path(args.manifest))
    task_by_id: Dict[str, dict] = {task["id"]: task for task in tasks_blob["tasks"]}

    rows: List[dict] = []
    for attempt in run_plan:
        task = task_by_id[attempt["task_id"]]
        architecture = attempt["architecture"]
        load = attempt["load"]
        base_hit = 0.72 + architecture_skill_bonus(architecture) - load_penalty(load)
        turn_penalty = 0.03 * int(attempt.get("turn_delay", 0))
        hit_probability = max(0.2, min(0.95, base_hit - turn_penalty))

        cited = sample_cited_facts(
            rng,
            task["required_fact_ids"],
            task.get("forbidden_fact_ids", []),
            p_hit=hit_probability,
        )

        required_files = set()
        for fid in task["required_fact_ids"]:
            for p in resolve_fact_paths_for_attempt(manifest, attempt, fid):
                required_files.add(p)

        opened_files = set()
        for path in required_files:
            if rng.random() < (0.84 if architecture == "toc" else 0.68):
                opened_files.add(path)

        if load == "high" and architecture == "toc":
            if attempt.get("doc_mode") == "claude":
                if rng.random() < 0.6:
                    opened_files.add(".claude/rules/distractors/branding.md")
            else:
                if rng.random() < 0.6:
                    opened_files.add("docs/distractors/branding.md")

        root_file = attempt.get("entry_file")
        if root_file and rng.random() < 0.75:
            opened_files.add(root_file)

        response = {
            "answer": "mock answer",
            "fact_ids_used": cited,
        }
        rows.append(
            {
                "attempt_id": attempt["attempt_id"],
                "final_response": json.dumps(response, sort_keys=True),
                "cited_fact_ids": cited,
                "opened_files": sorted(opened_files),
                "input_tokens": rng.randint(900, 2100),
                "output_tokens": rng.randint(80, 260),
                "latency_ms": rng.randint(4000, 28000),
                "status": "ok",
            }
        )

    write_jsonl(Path(args.out), rows)
    print(f"Wrote mock results: {args.out}")
    print(f"Rows: {len(rows)}")


if __name__ == "__main__":
    main()

