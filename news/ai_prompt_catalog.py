"""Immutable versioned defaults, separate from administrator edits."""
import json
from pathlib import Path

DEFAULTS = {row["operation_key"]: row for row in json.loads(
    Path(__file__).with_name("ai_prompt_defaults_v1.json").read_text(encoding="utf-8")
)}


def model_choices():
    names = {"gpt-5.4-nano", "gpt-5.4-mini"} | {row["model_name"] for row in DEFAULTS.values()}
    return [(name, name) for name in sorted(names)]
