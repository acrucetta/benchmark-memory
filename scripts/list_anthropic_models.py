#!/usr/bin/env python3
"""List Anthropic models available to the current API key."""

from __future__ import annotations

import argparse
import json
import os
import urllib.request


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=50, help="Max models to print.")
    args = parser.parse_args()

    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set.")

    req = urllib.request.Request(
        "https://api.anthropic.com/v1/models",
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    models = payload.get("data", [])
    print(f"Found {len(models)} models")
    for model in models[: args.limit]:
        model_id = model.get("id")
        display_name = model.get("display_name")
        created_at = model.get("created_at")
        print(f"- {model_id} | {display_name} | created_at={created_at}")


if __name__ == "__main__":
    main()

