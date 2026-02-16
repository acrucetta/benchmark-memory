#!/usr/bin/env python3
"""Generate benchmark document variants from canonical facts.

Supports doc modes:
- agents: AGENTS.md + docs/*
- claude: CLAUDE.md + .claude/rules/*
- both: both sets, for filename-discovery controls
"""

from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List


def parse_csv(value: str) -> List[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content.rstrip() + "\n", encoding="utf-8")


def render_section(section: dict) -> str:
    lines = [f"## {section['title']}", ""]
    for fact in section["facts"]:
        lines.append(f"- {fact['id']}: {fact['text']}")
    return "\n".join(lines)


def render_mono_doc(title: str, core_sections: List[dict], distractor_sections: List[dict], load: str) -> str:
    lines = [
        f"# {title}",
        "",
        "Use this file as the operational source of truth for benchmark tasks.",
        "When answering tasks, cite fact IDs exactly.",
        "",
        "## Core Rules",
        "",
        "- Answer with explicit values and fact IDs.",
        "- Prefer documented facts over assumptions.",
        "",
    ]
    for section in core_sections:
        lines.append(render_section(section))
        lines.append("")

    if load == "high":
        lines.extend(
            [
                "## Supplemental Notes",
                "",
                "These sections are intentionally noisy and usually irrelevant to benchmark tasks.",
                "",
            ]
        )
        for section in distractor_sections:
            lines.append(render_section(section))
            lines.append("")

    return "\n".join(lines)


def render_index_doc(
    *,
    title: str,
    core_sections: List[dict],
    distractor_sections: List[dict],
    load: str,
    core_prefix: str,
    distractor_prefix: str,
) -> str:
    lines = [
        f"# {title}",
        "",
        "This file is an index. Read only relevant docs before responding.",
        "When answering tasks, cite fact IDs exactly.",
        "",
        "## Core Docs",
        "",
    ]
    for section in core_sections:
        lines.append(f"- `{section['id']}`: `{core_prefix}{section['id']}.md`")

    if load == "high":
        lines.extend(["", "## Supplemental Docs", ""])
        for section in distractor_sections:
            lines.append(f"- `{section['id']}`: `{distractor_prefix}{section['id']}.md`")

    return "\n".join(lines)


def add_location(locations: Dict[str, List[str]], fact_id: str, path: str) -> None:
    bucket = locations.setdefault(fact_id, [])
    if path not in bucket:
        bucket.append(path)


def add_section_locations(
    *,
    locations: Dict[str, List[str]],
    sections: Iterable[dict],
    path_fn,
) -> None:
    for section in sections:
        fact_path = path_fn(section["id"])
        for fact in section["facts"]:
            add_location(locations, fact["id"], fact_path)


def build_agents_layout(
    *,
    architecture: str,
    load: str,
    core_sections: List[dict],
    distractor_sections: List[dict],
    variant_dir: Path,
    locations: Dict[str, List[str]],
) -> None:
    if architecture == "mono":
        content = render_mono_doc("AGENTS", core_sections, distractor_sections, load)
        write_text(variant_dir / "AGENTS.md", content)
        add_section_locations(
            locations=locations,
            sections=core_sections,
            path_fn=lambda _section_id: "AGENTS.md",
        )
        return

    if architecture == "toc":
        index = render_index_doc(
            title="AGENTS",
            core_sections=core_sections,
            distractor_sections=distractor_sections,
            load=load,
            core_prefix="docs/core/",
            distractor_prefix="docs/distractors/",
        )
        write_text(variant_dir / "AGENTS.md", index)
        for section in core_sections:
            write_text(variant_dir / "docs" / "core" / f"{section['id']}.md", render_section(section))
        if load == "high":
            for section in distractor_sections:
                write_text(
                    variant_dir / "docs" / "distractors" / f"{section['id']}.md",
                    render_section(section),
                )
        add_section_locations(
            locations=locations,
            sections=core_sections,
            path_fn=lambda section_id: f"docs/core/{section_id}.md",
        )
        return

    raise ValueError(f"Unsupported architecture: {architecture}")


def build_claude_layout(
    *,
    architecture: str,
    load: str,
    core_sections: List[dict],
    distractor_sections: List[dict],
    variant_dir: Path,
    locations: Dict[str, List[str]],
) -> None:
    if architecture == "mono":
        content = render_mono_doc("CLAUDE", core_sections, distractor_sections, load)
        write_text(variant_dir / "CLAUDE.md", content)
        add_section_locations(
            locations=locations,
            sections=core_sections,
            path_fn=lambda _section_id: "CLAUDE.md",
        )
        return

    if architecture == "toc":
        index = render_index_doc(
            title="CLAUDE",
            core_sections=core_sections,
            distractor_sections=distractor_sections,
            load=load,
            core_prefix=".claude/rules/core/",
            distractor_prefix=".claude/rules/distractors/",
        )
        write_text(variant_dir / "CLAUDE.md", index)
        for section in core_sections:
            write_text(
                variant_dir / ".claude" / "rules" / "core" / f"{section['id']}.md",
                render_section(section),
            )
        if load == "high":
            for section in distractor_sections:
                write_text(
                    variant_dir / ".claude" / "rules" / "distractors" / f"{section['id']}.md",
                    render_section(section),
                )
        add_section_locations(
            locations=locations,
            sections=core_sections,
            path_fn=lambda section_id: f".claude/rules/core/{section_id}.md",
        )
        return

    raise ValueError(f"Unsupported architecture: {architecture}")


def resolve_variant_dir(
    *,
    out_dir: Path,
    doc_mode: str,
    architecture: str,
    load: str,
    use_legacy_layout: bool,
) -> Path:
    if use_legacy_layout:
        return out_dir / architecture / load
    return out_dir / doc_mode / architecture / load


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--knowledge-base",
        default="spec/knowledge_base.json",
        help="Path to canonical knowledge base JSON.",
    )
    parser.add_argument("--out-dir", default="variants", help="Output directory for variants.")
    parser.add_argument(
        "--architectures",
        default="mono,toc",
        help="Comma-separated architectures to build.",
    )
    parser.add_argument(
        "--loads",
        default="low,high",
        help="Comma-separated context loads to build.",
    )
    parser.add_argument(
        "--doc-modes",
        default="agents",
        help="Comma-separated doc modes: agents,claude,both.",
    )
    args = parser.parse_args()

    kb_path = Path(args.knowledge_base)
    kb = load_json(kb_path)
    core_sections = kb["core_sections"]
    distractor_sections = kb["distractor_sections"]
    hidden_fact_ids = sorted(
        fact["id"]
        for section in core_sections
        for fact in section["facts"]
        if fact.get("hidden", False)
    )

    architectures = parse_csv(args.architectures)
    loads = parse_csv(args.loads)
    doc_modes = parse_csv(args.doc_modes)
    for mode in doc_modes:
        if mode not in {"agents", "claude", "both"}:
            raise ValueError(f"Unsupported doc mode: {mode}")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    use_legacy_layout = doc_modes == ["agents"]
    if use_legacy_layout:
        for architecture in architectures:
            arch_dir = out_dir / architecture
            if arch_dir.exists():
                shutil.rmtree(arch_dir)
    else:
        for doc_mode in doc_modes:
            mode_dir = out_dir / doc_mode
            if mode_dir.exists():
                shutil.rmtree(mode_dir)

    manifest = {
        "schema_version": 2,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "knowledge_base": str(kb_path),
        "path_layout": "legacy" if use_legacy_layout else "doc_mode_prefixed",
        "doc_modes": doc_modes,
        "architectures": architectures,
        "loads": loads,
        "hidden_fact_ids": hidden_fact_ids,
        "fact_locations": {},
    }

    for doc_mode in doc_modes:
        manifest["fact_locations"][doc_mode] = {}
        for architecture in architectures:
            manifest["fact_locations"][doc_mode][architecture] = {}
            for load in loads:
                variant_dir = resolve_variant_dir(
                    out_dir=out_dir,
                    doc_mode=doc_mode,
                    architecture=architecture,
                    load=load,
                    use_legacy_layout=use_legacy_layout,
                )
                variant_dir.mkdir(parents=True, exist_ok=True)
                locations: Dict[str, List[str]] = {}

                if doc_mode in {"agents", "both"}:
                    build_agents_layout(
                        architecture=architecture,
                        load=load,
                        core_sections=core_sections,
                        distractor_sections=distractor_sections,
                        variant_dir=variant_dir,
                        locations=locations,
                    )
                if doc_mode in {"claude", "both"}:
                    build_claude_layout(
                        architecture=architecture,
                        load=load,
                        core_sections=core_sections,
                        distractor_sections=distractor_sections,
                        variant_dir=variant_dir,
                        locations=locations,
                    )

                manifest["fact_locations"][doc_mode][architecture][load] = locations

    write_text(out_dir / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
    print(f"Generated variants at: {out_dir}")
    print(f"Doc modes: {', '.join(doc_modes)}")
    print(f"Architectures: {', '.join(architectures)}")
    print(f"Loads: {', '.join(loads)}")
    print(f"Hidden facts: {', '.join(hidden_fact_ids)}")


if __name__ == "__main__":
    main()

