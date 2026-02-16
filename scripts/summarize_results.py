#!/usr/bin/env python3
"""Aggregate graded benchmark results and compute summary tables."""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from statistics import mean, stdev
from typing import Dict, Iterable, List, Optional, Tuple


def load_jsonl(path: Path) -> List[dict]:
    rows: List[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def ci95(values: List[float]) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    if not values:
        return None, None, None
    mu = mean(values)
    if len(values) == 1:
        return mu, mu, mu
    sigma = stdev(values)
    margin = 1.96 * sigma / math.sqrt(len(values))
    return mu, mu - margin, mu + margin


def linear_slope(x_vals: List[float], y_vals: List[float]) -> Optional[float]:
    if len(x_vals) < 2 or len(x_vals) != len(y_vals):
        return None
    x_mean = mean(x_vals)
    y_mean = mean(y_vals)
    numerator = sum((x - x_mean) * (y - y_mean) for x, y in zip(x_vals, y_vals))
    denominator = sum((x - x_mean) ** 2 for x in x_vals)
    if denominator == 0:
        return None
    return numerator / denominator


def as_float(value: object) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def group_rows(rows: Iterable[dict], keys: List[str]) -> Dict[Tuple[str, ...], List[dict]]:
    grouped: Dict[Tuple[str, ...], List[dict]] = {}
    for row in rows:
        key = tuple(str(row.get(k, "")) for k in keys)
        grouped.setdefault(key, []).append(row)
    return grouped


def summarize_group(rows: List[dict], group_key: Dict[str, str]) -> dict:
    metrics = {
        "task_success": [],
        "recall": [],
        "precision": [],
        "hidden_hit": [],
        "hidden_recall": [],
        "false_recall_rate": [],
        "read_coverage": [],
        "read_precision": [],
        "input_tokens": [],
        "output_tokens": [],
        "latency_ms": [],
    }

    for row in rows:
        for metric in metrics:
            numeric = as_float(row.get(metric))
            if numeric is not None:
                metrics[metric].append(numeric)

    summary = dict(group_key)
    summary["n"] = len(rows)

    for metric, values in metrics.items():
        metric_mean, metric_ci_lo, metric_ci_hi = ci95(values)
        summary[f"{metric}_mean"] = metric_mean
        summary[f"{metric}_ci95_low"] = metric_ci_lo
        summary[f"{metric}_ci95_high"] = metric_ci_hi

    turn_delay_vals = [as_float(row.get("turn_delay")) for row in rows]
    recall_vals = [as_float(row.get("recall")) for row in rows]
    pairs = [
        (td, rv)
        for td, rv in zip(turn_delay_vals, recall_vals)
        if td is not None and rv is not None
    ]
    if pairs:
        summary["forgetting_slope"] = linear_slope(
            [pair[0] for pair in pairs], [pair[1] for pair in pairs]
        )
    else:
        summary["forgetting_slope"] = None

    return summary


def write_csv(path: Path, rows: List[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    headers = sorted(rows[0].keys())
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def architecture_delta(rows: List[dict]) -> List[dict]:
    by_key: Dict[Tuple[str, str, str], Dict[str, float]] = {}
    for row in rows:
        model = row.get("model", "")
        doc_mode = row.get("doc_mode", "")
        load = row.get("load", "")
        architecture = row.get("architecture", "")
        recall_mean = row.get("recall_mean")
        if recall_mean is None:
            continue
        key = (str(model), str(doc_mode), str(load))
        by_key.setdefault(key, {})[str(architecture)] = float(recall_mean)

    deltas: List[dict] = []
    for (model, doc_mode, load), arch_map in sorted(by_key.items()):
        if "toc" in arch_map and "mono" in arch_map:
            deltas.append(
                {
                    "model": model,
                    "doc_mode": doc_mode,
                    "load": load,
                    "recall_delta_toc_minus_mono": arch_map["toc"] - arch_map["mono"],
                }
            )
    return deltas


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graded", required=True, help="Graded JSONL path.")
    parser.add_argument("--out-dir", required=True, help="Output directory for summary tables.")
    args = parser.parse_args()

    graded_rows = load_jsonl(Path(args.graded))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    by_architecture = group_rows(graded_rows, ["model", "doc_mode", "architecture", "load"])
    arch_rows = [
        summarize_group(
            rows,
            {
                "model": key[0],
                "doc_mode": key[1],
                "architecture": key[2],
                "load": key[3],
            },
        )
        for key, rows in sorted(by_architecture.items())
    ]

    by_task_type = group_rows(
        graded_rows, ["model", "doc_mode", "architecture", "load", "task_type"]
    )
    task_type_rows = [
        summarize_group(
            rows,
            {
                "model": key[0],
                "doc_mode": key[1],
                "architecture": key[2],
                "load": key[3],
                "task_type": key[4],
            },
        )
        for key, rows in sorted(by_task_type.items())
    ]

    delta_rows = architecture_delta(arch_rows)

    write_csv(out_dir / "summary_by_architecture.csv", arch_rows)
    write_csv(out_dir / "summary_by_task_type.csv", task_type_rows)
    write_csv(out_dir / "architecture_recall_deltas.csv", delta_rows)

    print(f"Wrote: {out_dir / 'summary_by_architecture.csv'}")
    print(f"Wrote: {out_dir / 'summary_by_task_type.csv'}")
    print(f"Wrote: {out_dir / 'architecture_recall_deltas.csv'}")
    print(f"Input rows: {len(graded_rows)}")


if __name__ == "__main__":
    main()

