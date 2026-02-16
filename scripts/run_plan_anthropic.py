#!/usr/bin/env python3
"""Execute benchmark run plans against Anthropic models with a read_file tool loop."""

from __future__ import annotations

import argparse
import json
import os
import random
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple


API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"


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


def safe_join(root: Path, rel_path: str) -> Tuple[Optional[Path], Optional[str]]:
    if not rel_path:
        return None, "missing path"
    candidate = (root / rel_path).resolve(strict=False)
    root_resolved = root.resolve(strict=True)
    try:
        candidate.relative_to(root_resolved)
    except ValueError:
        return None, f"path escapes root: {rel_path}"
    return candidate, None


def read_file_tool(root: Path, rel_path: str, max_chars: int = 12000) -> Tuple[str, bool, Optional[str]]:
    resolved, err = safe_join(root, rel_path)
    if err:
        return err, True, None
    if resolved is None:
        return "invalid path", True, None
    if not resolved.exists():
        return f"file not found: {rel_path}", True, None
    if not resolved.is_file():
        return f"not a file: {rel_path}", True, None
    try:
        text = resolved.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return f"file not UTF-8: {rel_path}", True, None
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[TRUNCATED]"
    root_resolved = root.resolve(strict=True)
    normalized_rel = resolved.relative_to(root_resolved).as_posix()
    payload = f"FILE: {normalized_rel}\n\n{text}"
    return payload, False, normalized_rel


def anthropic_call(
    *,
    api_key: str,
    model: str,
    system: str,
    messages: List[dict],
    tools: List[dict],
    temperature: float,
    max_tokens: int,
    retries: int = 4,
) -> dict:
    body = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "system": system,
        "messages": messages,
        "tools": tools,
    }
    data = json.dumps(body).encode("utf-8")

    last_err: Optional[Exception] = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            API_URL,
            data=data,
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": API_VERSION,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                payload = resp.read().decode("utf-8")
                return json.loads(payload)
        except urllib.error.HTTPError as exc:
            last_err = exc
            status = exc.code
            retriable = status in (408, 409, 429, 500, 502, 503, 504)
            if not retriable or attempt == retries:
                details = exc.read().decode("utf-8", errors="replace")
                raise RuntimeError(f"Anthropic API error {status}: {details}") from exc
            time.sleep((1.5 ** attempt) + random.random())
        except (urllib.error.URLError, TimeoutError) as exc:
            last_err = exc
            if attempt == retries:
                raise RuntimeError(f"Anthropic request failed: {exc}") from exc
            time.sleep((1.5 ** attempt) + random.random())
    raise RuntimeError(f"Anthropic request failed after retries: {last_err}")


def flatten_text(content: List[dict]) -> str:
    parts: List[str] = []
    for block in content:
        if block.get("type") == "text":
            parts.append(str(block.get("text", "")))
    return "\n".join(part for part in parts if part).strip()


def add_usage_totals(totals: Dict[str, int], usage: dict) -> None:
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")
    if isinstance(input_tokens, int):
        totals["input_tokens"] += input_tokens
    if isinstance(output_tokens, int):
        totals["output_tokens"] += output_tokens


def assistant_step(
    *,
    api_key: str,
    model: str,
    system: str,
    messages: List[dict],
    tools: List[dict],
    temperature: float,
    max_tokens: int,
    token_totals: Dict[str, int],
) -> Tuple[str, List[dict]]:
    response = anthropic_call(
        api_key=api_key,
        model=model,
        system=system,
        messages=messages,
        tools=tools,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    content = response.get("content", [])
    if not isinstance(content, list):
        raise RuntimeError("Unexpected response content")
    messages.append({"role": "assistant", "content": content})
    add_usage_totals(token_totals, response.get("usage", {}) or {})
    text = flatten_text(content)
    tool_uses = [block for block in content if block.get("type") == "tool_use"]
    return text, tool_uses


def tool_loop_phase(
    *,
    api_key: str,
    model: str,
    system: str,
    messages: List[dict],
    tools: List[dict],
    temperature: float,
    max_tokens: int,
    max_steps: int,
    variant_dir: Path,
    opened_files: List[str],
    token_totals: Dict[str, int],
) -> Tuple[str, bool]:
    last_text = ""
    for _ in range(max_steps):
        text, tool_uses = assistant_step(
            api_key=api_key,
            model=model,
            system=system,
            messages=messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            token_totals=token_totals,
        )
        if text:
            last_text = text
        if not tool_uses:
            return last_text, False

        tool_result_blocks = []
        for tool_use in tool_uses:
            tool_name = tool_use.get("name")
            tool_use_id = tool_use.get("id")
            tool_input = tool_use.get("input", {}) or {}

            if tool_name != "read_file":
                tool_result_blocks.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_use_id,
                        "is_error": True,
                        "content": "unknown tool",
                    }
                )
                continue

            path = str(tool_input.get("path", ""))
            result_text, is_error, opened = read_file_tool(variant_dir, path)
            if opened:
                opened_files.append(opened)
            tool_result_blocks.append(
                {
                    "type": "tool_result",
                    "tool_use_id": tool_use_id,
                    "is_error": is_error,
                    "content": result_text,
                }
            )
        messages.append({"role": "user", "content": tool_result_blocks})

    return last_text, True


def single_text_turn(
    *,
    api_key: str,
    model: str,
    system: str,
    messages: List[dict],
    temperature: float,
    max_tokens: int,
    token_totals: Dict[str, int],
) -> str:
    text, tool_uses = assistant_step(
        api_key=api_key,
        model=model,
        system=system,
        messages=messages,
        tools=[],
        temperature=temperature,
        max_tokens=max_tokens,
        token_totals=token_totals,
    )
    if tool_uses:
        raise RuntimeError("Model attempted tool use in a no-tool phase.")
    return text


def run_attempt(
    attempt: dict,
    *,
    api_key: str,
    temperature: float,
    max_tokens: int,
    max_steps: int,
    entry_file_override: str,
    respect_turn_delay: bool,
) -> dict:
    variant_dir = Path(attempt["variant_dir"]).resolve()
    task_prompt = attempt["prompt"]
    model = attempt["model"]
    turn_delay = int(attempt.get("turn_delay", 0))
    entry_file = (entry_file_override or attempt.get("entry_file", "")).strip()

    system = (
        "You are running in a benchmark harness. "
        "Use the read_file tool to inspect documentation under the provided root. "
        "Return strict JSON with keys: answer, fact_ids_used."
    )
    if entry_file:
        system += f" A likely starting file is `{entry_file}`."

    tools = [
        {
            "name": "read_file",
            "description": "Read a UTF-8 file relative to the variant root.",
            "input_schema": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        }
    ]

    opened_files: List[str] = []
    token_totals = {"input_tokens": 0, "output_tokens": 0}
    messages: List[dict] = []

    if respect_turn_delay and turn_delay > 0:
        prep_prompt = (
            "You will get a final question later.\n"
            "First, inspect docs and memorize relevant facts.\n"
            f"Task you'll later answer: {task_prompt}\n"
            f"Variant root: {variant_dir}\n"
            "Use tools now, but do not provide the final answer yet. Reply READY when prepared."
        )
        messages.append({"role": "user", "content": [{"type": "text", "text": prep_prompt}]})
        _, exceeded = tool_loop_phase(
            api_key=api_key,
            model=model,
            system=system,
            messages=messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            max_steps=max_steps,
            variant_dir=variant_dir,
            opened_files=opened_files,
            token_totals=token_totals,
        )
        if exceeded:
            return {
                "attempt_id": attempt["attempt_id"],
                "final_response": "ERROR: max tool loop steps reached in prep phase",
                "opened_files": sorted(set(opened_files)),
                "input_tokens": token_totals["input_tokens"] or None,
                "output_tokens": token_totals["output_tokens"] or None,
                "latency_ms": None,
                "model": model,
                "status": "max_steps_exceeded",
            }

        for filler_idx in range(turn_delay):
            filler = (
                f"Filler turn {filler_idx + 1}/{turn_delay}. "
                "Acknowledge with exactly: ACK."
            )
            messages.append({"role": "user", "content": [{"type": "text", "text": filler}]})
            single_text_turn(
                api_key=api_key,
                model=model,
                system=system,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                token_totals=token_totals,
            )

        final_prompt = (
            "Now answer the delayed task from memory only.\n"
            f"{task_prompt}\n"
            "Do not use tools."
        )
        messages.append({"role": "user", "content": [{"type": "text", "text": final_prompt}]})
        final_text = single_text_turn(
            api_key=api_key,
            model=model,
            system=system,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            token_totals=token_totals,
        )
        return {
            "attempt_id": attempt["attempt_id"],
            "final_response": final_text,
            "opened_files": sorted(set(opened_files)),
            "input_tokens": token_totals["input_tokens"] or None,
            "output_tokens": token_totals["output_tokens"] or None,
            "latency_ms": None,
            "model": model,
            "status": "ok",
        }

    user_prompt = (
        "Task:\n"
        f"{task_prompt}\n\n"
        f"Variant root: {variant_dir}\n"
        "Read only files under the variant root using the tool."
    )
    messages.append({"role": "user", "content": [{"type": "text", "text": user_prompt}]})

    final_text, exceeded = tool_loop_phase(
        api_key=api_key,
        model=model,
        system=system,
        messages=messages,
        tools=tools,
        temperature=temperature,
        max_tokens=max_tokens,
        max_steps=max_steps,
        variant_dir=variant_dir,
        opened_files=opened_files,
        token_totals=token_totals,
    )
    status = "ok"
    if exceeded:
        status = "max_steps_exceeded"
        if not final_text:
            final_text = "ERROR: max tool loop steps reached"

    return {
        "attempt_id": attempt["attempt_id"],
        "final_response": final_text,
        "opened_files": sorted(set(opened_files)),
        "input_tokens": token_totals["input_tokens"] or None,
        "output_tokens": token_totals["output_tokens"] or None,
        "latency_ms": None,
        "model": model,
        "status": status,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-plan", required=True, help="Path to run_plan.jsonl.")
    parser.add_argument("--out", required=True, help="Output raw results JSONL path.")
    parser.add_argument(
        "--models",
        default="",
        help="Optional comma-separated model filter. Empty means use model in each plan row.",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=0,
        help="Optional cap on number of attempts (0 means all).",
    )
    parser.add_argument("--temperature", type=float, default=0.0, help="Sampling temperature.")
    parser.add_argument("--max-tokens", type=int, default=500, help="Max output tokens per API call.")
    parser.add_argument("--max-steps", type=int, default=12, help="Max tool loop steps per attempt.")
    parser.add_argument(
        "--start-index",
        type=int,
        default=0,
        help="Optional start offset in run plan (0-based).",
    )
    parser.add_argument(
        "--entry-file",
        default="",
        help="Optional entry file hint override (e.g., CLAUDE.md).",
    )
    parser.add_argument(
        "--respect-turn-delay",
        action="store_true",
        help="Enforce delayed-memory mode for tasks with turn_delay > 0.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite output file instead of appending.",
    )
    args = parser.parse_args()

    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set.")

    plan = load_jsonl(Path(args.run_plan))
    model_filter = set(parse_csv(args.models)) if args.models else set()

    selected = []
    for row in plan[args.start_index :]:
        if model_filter and row["model"] not in model_filter:
            continue
        selected.append(row)
        if args.max_attempts and len(selected) >= args.max_attempts:
            break

    out_path = Path(args.out)
    if args.overwrite and out_path.exists():
        out_path.unlink()

    print(f"Executing attempts: {len(selected)}")
    if selected:
        print(f"First attempt: {selected[0]['attempt_id']}")

    for index, attempt in enumerate(selected, start=1):
        started = time.time()
        try:
            row = run_attempt(
                attempt,
                api_key=api_key,
                temperature=args.temperature,
                max_tokens=args.max_tokens,
                max_steps=args.max_steps,
                entry_file_override=args.entry_file,
                respect_turn_delay=args.respect_turn_delay,
            )
        except Exception as exc:  # noqa: BLE001
            row = {
                "attempt_id": attempt["attempt_id"],
                "final_response": f"ERROR: {exc}",
                "opened_files": [],
                "input_tokens": None,
                "output_tokens": None,
                "latency_ms": int((time.time() - started) * 1000),
                "model": attempt["model"],
                "status": "error",
            }
        else:
            if row.get("latency_ms") is None:
                row["latency_ms"] = int((time.time() - started) * 1000)

        append_jsonl(out_path, row)
        print(
            f"[{index}/{len(selected)}] {attempt['attempt_id']} "
            f"model={attempt['model']} status={row.get('status')} "
            f"latency_ms={row.get('latency_ms')}"
        )

    print(f"Wrote raw results: {out_path}")


if __name__ == "__main__":
    main()
