#!/usr/bin/env python3
"""Checks that the harness prompts contain no task-specific names.

Collects identifier-like tokens from every task instruction (backticked names, CamelCase and snake_case words,
res:// paths, quoted strings) and reports any that also appear in gamedevbench/kappa/prompts.py, after removing
names that belong to the engine itself. It prints overlaps only; it never prints instructions.
"""
import json, re, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = set("""Node Node2D Node3D SceneTree Input PackedScene ClassName NodePath UniqueName Godot GODOT_EXEC_PATH process_frame
_init _ready _initialize _enter_tree _input _physics_process call_deferred get_first_node_in_group get_nodes_in_group
current_scene get_tree ext_resource sub_resource project.godot gdcheck KAPPA_SCRATCH
Path TileSet VisualShader queue_free tile_size grow_horizontal grow_vertical anchors_preset MarginContainer material_override AnimationPlayer CanvasLayer canvas_item render_mode""".split())


def tokens(text):
    found = set(re.findall(r"`([^`\n]{2,60})`", text))
    found |= set(re.findall(r"\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+\b", text))      # CamelCase
    found |= set(re.findall(r"\b[a-z0-9]+(?:_[a-z0-9]+)+\b", text))               # snake_case
    found |= set(re.findall(r"res://[\w./-]+", text))
    found |= set(re.findall(r"\"([^\"\n]{3,40})\"", text))
    return {t.strip() for t in found if len(t.strip()) >= 4}


def main():
    task_tokens = {}
    for path in sorted((ROOT / "tasks").glob("task_*.zip")):
        try:
            with zipfile.ZipFile(path) as z:
                name = next(n for n in z.namelist() if n.endswith("task_config.json"))
                instruction = json.loads(z.read(name)).get("instruction", "")
        except (zipfile.BadZipFile, StopIteration):
            continue
        for token in tokens(instruction):
            task_tokens.setdefault(token, set()).add(path.stem)
    prompt_text = (ROOT / "gamedevbench/kappa/prompts.py").read_text()
    prompt_tokens = tokens(prompt_text) | set(re.findall(r"\b[\w.]{4,}\b", prompt_text))
    # A plain lower-case English word that an instruction happened to quote is not an identifier.
    identifier = lambda t: bool(re.search(r"[A-Z_/0-9.]", t))
    overlap = sorted(t for t in prompt_tokens & set(task_tokens) if t not in ENGINE and identifier(t))
    print(f"instruction tokens: {len(task_tokens)}; prompt tokens: {len(prompt_tokens)}; overlaps after removing engine names: {len(overlap)}")
    for token in overlap:
        print(f"  {token!r}: appears in {len(task_tokens[token])} task instruction(s)")
    raise SystemExit(1 if overlap else 0)


if __name__ == "__main__":
    main()
