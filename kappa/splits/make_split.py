#!/usr/bin/env python3
"""Builds the development and holdout task lists.

Tasks that come from the same tutorial, are declared variants of one another, or share a
name stem stay in the same list, so a design tuned on the
development list cannot be scored on a near-copy of a task it was tuned on. The lists are
balanced on how many of the three published runs solved each task, which is the only
difficulty signal available without reading tests or reference solutions.

Reads only: task ids, names, tutorial source and variant links, and the published per-task results.
Usage: python kappa/splits/make_split.py   (deterministic; rerunning rewrites identical files)
"""
import collections
import hashlib
import json
import random
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
SEED = 20261127
DEV_FRACTION = 1 / 3
PUBLISHED = {
    "astra_high_codex": "results/gpt6_astra_codex_runtime_video_high_full_333/final_results.json",
    "opus48_claude_code": "results/opus48_claude_code_runtime_video_full_333/final_results.json",
    "glm52_opencode": "results/glm52_opencode_full_headless_with_timeout_reruns_1800/final_results.json",
}


def task_ids():
    return sorted(p.stem for p in (ROOT / "tasks").glob("task_*.zip"))


def config_of(task):
    path = ROOT / "tasks" / f"{task}.zip"
    try:
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.endswith("task_config.json"))
            return json.loads(z.read(name))
    except (zipfile.BadZipFile, StopIteration):
        return {}  # e.g. a Git LFS pointer on a machine without git-lfs


def name_stem(name):
    """'Tilemap Isometric IV' -> 'tilemap isometric'; 'Rain Splash - Light Drizzle' -> 'rain splash'."""
    stem = re.split(r"\s+[-:(]\s*", name.strip())[0]
    stem = re.sub(r"\s+(?:[IVX]+|[A-Z]|\d+)$", "", stem)
    return stem.lower()


def family_groups(tasks):
    """Union of: same tutorial, declared variant-of links, and same task-name stem."""
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        parent[find(a)] = find(b)

    unknown = []
    for t in tasks:
        config = config_of(t)
        meta = config.get("metadata") or {}
        find(t)
        linked = False
        for key in ("video_id", "github_repo", "tutorial_source"):
            if meta.get(key):
                union(t, f"src:{meta[key]}")
                linked = True
                break
        for key in ("variant_of", "source_variant_of"):
            if meta.get(key):
                union(t, str(meta[key]))
                linked = True
        if config.get("name"):
            union(t, f"name:{name_stem(config['name'])}")
        if not linked and not config.get("name"):
            unknown.append(t)
    groups = collections.defaultdict(list)
    for t in tasks:
        groups[find(t)].append(t)
    return list(groups.values()), unknown


def published_passes():
    passes = collections.defaultdict(dict)
    for run, rel in PUBLISHED.items():
        for row in json.loads((ROOT / rel).read_text())["tasks"]:
            passes[row["task_name"]][run] = bool(row["success"])
    return passes


def main():
    tasks = task_ids()
    passes = published_passes()
    stratum = {t: sum(passes[t].values()) for t in tasks}  # 0..3 published runs solved it
    groups, unknown = family_groups(tasks)
    groups.sort(key=lambda g: g[0])

    # Random search over whole-family assignments: keep the one whose development list is the
    # right size and best mirrors the full set's mix of 0/1/2/3 published solves.
    target = {s: DEV_FRACTION * sum(1 for t in tasks if stratum[t] == s) for s in range(4)}
    want = DEV_FRACTION * len(tasks)
    rng = random.Random(SEED)
    best = None
    for _ in range(40000):
        order = groups[:]
        rng.shuffle(order)
        picked, count, size = [], collections.Counter(), 0
        for g in order:
            if size + len(g) > want + 1:
                continue
            picked.append(g)
            count.update(stratum[t] for t in g)
            size += len(g)
            if size >= want - 1:
                break
        score = sum(abs(count[s] - target[s]) for s in range(4)) + abs(size - want)
        if best is None or score < best[0]:
            best = (score, picked)
    dev = sorted(t for g in best[1] for t in g)
    dev_set = set(dev)
    holdout = sorted(t for t in tasks if t not in dev_set)

    # Second stage: the holdout families are halved into `val` (occasional generalisation checks, pass rates
    # only, failures never inspected) and `test` (run once, on the frozen design).
    rest = [g for g in groups if g[0] not in dev_set]
    target2 = {s: 0.5 * sum(1 for t in holdout if stratum[t] == s) for s in range(4)}
    rng2 = random.Random(SEED + 1)
    best2 = None
    for _ in range(40000):
        order = rest[:]
        rng2.shuffle(order)
        picked, count, size = [], collections.Counter(), 0
        for g in order:
            if size + len(g) > len(holdout) / 2 + 1:
                continue
            picked.append(g)
            count.update(stratum[t] for t in g)
            size += len(g)
            if size >= len(holdout) / 2 - 1:
                break
        score = sum(abs(count[s] - target2[s]) for s in range(4)) + abs(size - len(holdout) / 2)
        if best2 is None or score < best2[0]:
            best2 = (score, picked)
    val = sorted(t for g in best2[1] for t in g)
    val_set = set(val)
    test = sorted(t for t in holdout if t not in val_set)

    for name, items in (("dev", dev), ("holdout", holdout), ("val", val), ("test", test)):
        (OUT / f"{name}.yaml").write_text("tasks:\n" + "".join(f"- {t}\n" for t in items))

    def rate(items, run):
        return round(100 * sum(passes[t].get(run, False) for t in items) / len(items), 1)

    manifest = {
        "seed": SEED,
        "tasks": len(tasks),
        "families": len(groups),
        "largest_family": max(len(g) for g in groups),
        "tasks_with_no_family_information": unknown,
        "dev": {"count": len(dev), "by_published_solves": dict(sorted(collections.Counter(stratum[t] for t in dev).items()))},
        "holdout": {"count": len(holdout), "by_published_solves": dict(sorted(collections.Counter(stratum[t] for t in holdout).items()))},
        "val": {"count": len(val), "by_published_solves": dict(sorted(collections.Counter(stratum[t] for t in val).items()))},
        "test": {"count": len(test), "by_published_solves": dict(sorted(collections.Counter(stratum[t] for t in test).items()))},
        "published_pass_percent": {run: {"all": rate(tasks, run), "dev": rate(dev, run), "val": rate(val, run), "test": rate(test, run)} for run in PUBLISHED},
        "sha256": {name: hashlib.sha256((OUT / f"{name}.yaml").read_bytes()).hexdigest() for name in ("dev", "holdout", "val", "test")},
    }
    (OUT / "split_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
