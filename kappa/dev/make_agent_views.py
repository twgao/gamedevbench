#!/usr/bin/env python3
"""Unpacks development tasks the way an agent sees them: tests, notes and hidden files removed,
task_config.json reduced to the instruction. Same rules as the runner's _create_sandbox_environment.

Only tasks from kappa/splits/dev.yaml are allowed, so nothing built here is ever exposed to a holdout task.
Usage: python kappa/dev/make_agent_views.py OUT_DIR [N | task_ids...]
"""
import json, shutil, sys, tempfile, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEV = [l[2:].strip() for l in (ROOT / "kappa/splits/dev.yaml").read_text().splitlines() if l.startswith("- ")]


def skip_file(name):
    n = name.lower()
    return n.startswith("test") or n == "task_config.json" or n.endswith((".log", ".md")) or n.startswith(".")


def copy_filtered(src, dst):
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if item.is_file() and not skip_file(item.name):
            shutil.copy2(item, dst / item.name)
        elif item.is_dir() and not item.name.startswith("."):
            copy_filtered(item, dst / item.name)


def main():
    out = Path(sys.argv[1]).resolve()
    rest = sys.argv[2:]
    if rest and rest[0].isdigit():
        step = max(1, len(DEV) // int(rest[0]))
        wanted = DEV[::step][: int(rest[0])]  # spread across the list
    else:
        wanted = rest or DEV
    for task in wanted:
        if task not in DEV:
            raise SystemExit(f"{task} is not a development task; refusing")
        with tempfile.TemporaryDirectory() as tmp:
            try:
                zipfile.ZipFile(ROOT / "tasks" / f"{task}.zip").extractall(tmp)
            except zipfile.BadZipFile:
                print(f"{task}: archive unavailable here (Git LFS pointer), skipped"); continue
            src = next(p.parent for p in Path(tmp).rglob("project.godot"))
            dst = out / task
            if dst.exists():
                shutil.rmtree(dst)
            copy_filtered(src, dst)
            config = json.loads((src / "task_config.json").read_text())
            (dst / "task_config.json").write_text(json.dumps({"instruction": config.get("instruction", "")}, indent=2))
            print(f"{task}: {sum(1 for _ in dst.rglob('*') if _.is_file())} files  {config.get('name', '')[:50]}")


if __name__ == "__main__":
    main()
