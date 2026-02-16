#!/usr/bin/env python3
"""Execute benchmark run plans with native Claude Code CLI in isolated workdirs."""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import time
from pathlib import Path
from typing import Dict, List, Optional


def load_jsonl(path: Path) -> List[dict]:
    rows: List[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


def parse_csv(value: str) -> List[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def normalize_path(path_value: str, root: Path) -> str:
    try:
        resolved = Path(path_value).resolve(strict=False)
        rel = resolved.relative_to(root.resolve(strict=True))
        return rel.as_posix()
    except Exception:  # noqa: BLE001
        return path_value


def parse_stream_json(stdout: str, workdir: Path) -> Dict[str, object]:
    opened_files: List[str] = []
    outside_root_reads: List[str] = []
    result_obj: Optional[dict] = None

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue

        # Count only successful Read tool results; attempted reads are too noisy.
        if event.get("type") == "user":
            tool_use_result = event.get("tool_use_result", {})
            if isinstance(tool_use_result, dict):
                file_obj = tool_use_result.get("file", {})
                if isinstance(file_obj, dict):
                    file_path = str(file_obj.get("filePath", ""))
                    if file_path:
                        normalized = normalize_path(file_path, workdir)
                        opened_files.append(normalized)
                        if normalized == file_path and file_path.startswith("/"):
                            outside_root_reads.append(file_path)

        if event.get("type") == "result":
            result_obj = event

    return {
        "opened_files": sorted(set(opened_files)),
        "outside_root_reads": sorted(set(outside_root_reads)),
        "result_obj": result_obj or {},
    }


def build_prompt(attempt: dict, hint_entry_file: bool) -> str:
    parts = [
        "Task:",
        str(attempt["prompt"]),
        "",
        "Return strict JSON with keys: answer, fact_ids_used.",
        "Read only files in the current working directory.",
    ]
    entry_file = str(attempt.get("entry_file", "")).strip()
    if hint_entry_file and entry_file:
        parts.append(f"You may start with `{entry_file}` if relevant.")
    return "\n".join(parts)


def run_attempt(
    attempt: dict,
    *,
    work_root: Path,
    timeout_sec: int,
    hint_entry_file: bool,
) -> dict:
    variant_dir = Path(attempt["variant_dir"]).resolve()
    if not variant_dir.exists():
        raise RuntimeError(f"variant_dir not found: {variant_dir}")

    attempt_dir = work_root / attempt["attempt_id"]
    if attempt_dir.exists():
        shutil.rmtree(attempt_dir)
    shutil.copytree(variant_dir, attempt_dir)

    prompt = build_prompt(attempt, hint_entry_file=hint_entry_file)
    model = attempt["model"]

    cmd = [
        "claude",
        "-p",
        prompt,
        "--output-format",
        "stream-json",
        "--verbose",
        "--no-session-persistence",
        "--permission-mode",
        "dontAsk",
        "--tools",
        "Read",
        "--model",
        model,
        "--disable-slash-commands",
        "--setting-sources",
        "local",
    ]

    started = time.time()
    completed = subprocess.run(  # noqa: S603
        cmd,
        cwd=str(attempt_dir),
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        env=os.environ.copy(),
    )
    elapsed_ms = int((time.time() - started) * 1000)

    parsed = parse_stream_json(completed.stdout or "", attempt_dir)
    result_obj = parsed["result_obj"] if isinstance(parsed, dict) else {}
    if not isinstance(result_obj, dict):
        result_obj = {}

    usage = result_obj.get("usage", {}) if isinstance(result_obj.get("usage"), dict) else {}
    final_response = str(result_obj.get("result", "")).strip()
    status = "ok"

    if completed.returncode != 0:
        status = "cli_error"
        if not final_response:
            final_response = (completed.stderr or completed.stdout or "CLI error").strip()
    elif result_obj.get("subtype") != "success":
        status = "error"
        if not final_response:
            final_response = json.dumps(result_obj, sort_keys=True)

    return {
        "attempt_id": attempt["attempt_id"],
        "final_response": final_response,
        "opened_files": parsed.get("opened_files", []),
        "outside_root_reads": parsed.get("outside_root_reads", []),
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "latency_ms": result_obj.get("duration_ms", elapsed_ms),
        "model": model,
        "status": status,
        "cli_returncode": completed.returncode,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-plan", required=True, help="Path to run plan JSONL.")
    parser.add_argument("--out", required=True, help="Output raw results JSONL path.")
    parser.add_argument("--work-root", default="/tmp/claude-code-bench", help="Isolated attempt workdir root.")
    parser.add_argument(
        "--models",
        default="",
        help="Optional comma-separated model filter. Empty means use model in each plan row.",
    )
    parser.add_argument("--max-attempts", type=int, default=0, help="Optional cap on attempts.")
    parser.add_argument("--start-index", type=int, default=0, help="Start offset in run plan.")
    parser.add_argument("--timeout-sec", type=int, default=240, help="Per-attempt timeout.")
    parser.add_argument(
        "--hint-entry-file",
        action="store_true",
        help="Provide entry file hint from plan (CLAUDE.md or AGENTS.md).",
    )
    parser.add_argument("--keep-workdirs", action="store_true", help="Keep per-attempt dirs for inspection.")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite output file before run.")
    args = parser.parse_args()

    if not os.getenv("ANTHROPIC_API_KEY", "").strip():
        raise RuntimeError("ANTHROPIC_API_KEY is not set.")

    plan = load_jsonl(Path(args.run_plan))
    model_filter = set(parse_csv(args.models)) if args.models else set()

    selected: List[dict] = []
    for row in plan[args.start_index :]:
        if model_filter and row["model"] not in model_filter:
            continue
        selected.append(row)
        if args.max_attempts and len(selected) >= args.max_attempts:
            break

    out_path = Path(args.out)
    if args.overwrite and out_path.exists():
        out_path.unlink()

    work_root = Path(args.work_root)
    work_root.mkdir(parents=True, exist_ok=True)

    print(f"Executing attempts: {len(selected)}")
    if selected:
        print(f"First attempt: {selected[0]['attempt_id']}")

    for index, attempt in enumerate(selected, start=1):
        try:
            row = run_attempt(
                attempt,
                work_root=work_root,
                timeout_sec=args.timeout_sec,
                hint_entry_file=args.hint_entry_file,
            )
        except subprocess.TimeoutExpired as exc:
            row = {
                "attempt_id": attempt["attempt_id"],
                "final_response": f"ERROR: timeout after {args.timeout_sec}s: {exc}",
                "opened_files": [],
                "outside_root_reads": [],
                "input_tokens": None,
                "output_tokens": None,
                "latency_ms": args.timeout_sec * 1000,
                "model": attempt["model"],
                "status": "timeout",
                "cli_returncode": None,
            }
        except Exception as exc:  # noqa: BLE001
            row = {
                "attempt_id": attempt["attempt_id"],
                "final_response": f"ERROR: {exc}",
                "opened_files": [],
                "outside_root_reads": [],
                "input_tokens": None,
                "output_tokens": None,
                "latency_ms": None,
                "model": attempt["model"],
                "status": "error",
                "cli_returncode": None,
            }
        append_jsonl(out_path, row)

        if not args.keep_workdirs:
            attempt_dir = work_root / attempt["attempt_id"]
            if attempt_dir.exists():
                shutil.rmtree(attempt_dir)

        print(
            f"[{index}/{len(selected)}] {attempt['attempt_id']} "
            f"model={attempt['model']} status={row.get('status')} "
            f"latency_ms={row.get('latency_ms')}"
        )

    print(f"Wrote raw results: {out_path}")


if __name__ == "__main__":
    main()
