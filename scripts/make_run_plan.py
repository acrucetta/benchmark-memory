#!/usr/bin/env python3
"""Create a randomized run plan across models, doc modes, architectures, loads, and tasks."""

from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import List


def parse_csv(value: str) -> List[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_jsonl(path: Path, rows: List[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def default_entry_file(doc_mode: str) -> str:
    if doc_mode == "claude":
        return "CLAUDE.md"
    if doc_mode == "both":
        return "CLAUDE.md"
    return "AGENTS.md"


def resolve_variant_dir(variant_root: Path, doc_mode: str, architecture: str, load: str) -> Path:
    prefixed = variant_root / doc_mode / architecture / load
    if prefixed.exists():
        return prefixed
    return variant_root / architecture / load


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", default="spec/tasks.json", help="Path to task JSON.")
    parser.add_argument("--models", default="gpt-5.3-codex", help="Comma-separated model names.")
    parser.add_argument(
        "--doc-modes",
        default="agents",
        help="Comma-separated doc modes: agents,claude,both.",
    )
    parser.add_argument("--architectures", default="mono,toc", help="Comma-separated architectures.")
    parser.add_argument("--loads", default="low,high", help="Comma-separated context loads.")
    parser.add_argument("--repeats", type=int, default=10, help="Number of repeats per task cell.")
    parser.add_argument("--seed", type=int, default=13, help="Random seed for order randomization.")
    parser.add_argument("--variant-root", default="variants", help="Path to generated variant root.")
    parser.add_argument("--out", default="results/run_plan.jsonl", help="Output run plan JSONL.")
    args = parser.parse_args()

    tasks_blob = load_json(Path(args.tasks))
    tasks = tasks_blob["tasks"]
    models = parse_csv(args.models)
    doc_modes = parse_csv(args.doc_modes)
    architectures = parse_csv(args.architectures)
    loads = parse_csv(args.loads)
    rng = random.Random(args.seed)
    variant_root = Path(args.variant_root)

    rows: List[dict] = []
    serial = 1
    for model in models:
        for doc_mode in doc_modes:
            for architecture in architectures:
                for load in loads:
                    for repeat_index in range(args.repeats):
                        for task in tasks:
                            row = {
                                "attempt_id": f"A{serial:06d}",
                                "model": model,
                                "doc_mode": doc_mode,
                                "architecture": architecture,
                                "load": load,
                                "repeat_index": repeat_index,
                                "task_id": task["id"],
                                "task_type": task["type"],
                                "difficulty": task["difficulty"],
                                "turn_delay": task["turn_delay"],
                                "prompt": task["prompt"],
                                "required_fact_ids": task["required_fact_ids"],
                                "forbidden_fact_ids": task.get("forbidden_fact_ids", []),
                                "entry_file": default_entry_file(doc_mode),
                                "variant_dir": str(
                                    resolve_variant_dir(
                                        variant_root=variant_root,
                                        doc_mode=doc_mode,
                                        architecture=architecture,
                                        load=load,
                                    )
                                ),
                            }
                            rows.append(row)
                            serial += 1

    rng.shuffle(rows)
    generated_at = datetime.now(timezone.utc).isoformat()
    for order_index, row in enumerate(rows, start=1):
        row["order_index"] = order_index
        row["plan_generated_at"] = generated_at
        row["seed"] = args.seed

    write_jsonl(Path(args.out), rows)

    print(f"Wrote run plan: {args.out}")
    print(f"Attempts: {len(rows)}")
    print(f"Models: {', '.join(models)}")
    print(f"Doc modes: {', '.join(doc_modes)}")
    print(f"Architectures: {', '.join(architectures)}")
    print(f"Loads: {', '.join(loads)}")
    print(f"Tasks per cell: {len(tasks)}")
    print(f"Repeats: {args.repeats}")


if __name__ == "__main__":
    main()

