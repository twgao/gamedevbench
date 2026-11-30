#!/usr/bin/env python3
"""Per-task pass-rate changes between two groups of runs.

  python kappa/regress.py --a RUN [RUN...] --b RUN [RUN...] [--min 0.5]

Each group's runs must cover the same tasks. Prints the tasks whose pass rate changed by at least --min, worst
regressions first, with the latest failure message from group B (or A for gains), then the expected passes per group.
"""
import argparse
import json
from pathlib import Path

RUNS = Path(__file__).resolve().parents[2] / "gdb-runs"


def load(name):
    return {r["task_name"]: r for r in json.loads((RUNS / name / "final_results.json").read_text())["tasks"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", nargs="+", required=True)
    ap.add_argument("--b", nargs="+", required=True)
    ap.add_argument("--min", type=float, default=0.5)
    args = ap.parse_args()
    A, B = [load(n) for n in args.a], [load(n) for n in args.b]
    tasks = sorted(set.intersection(*[set(d) for d in A + B]))
    rate = lambda group, k: sum(bool(d[k]["success"]) for d in group) / len(group)
    rows = []
    for k in tasks:
        a, b = rate(A, k), rate(B, k)
        if abs(b - a) >= args.min:
            src = B if b < a else A
            msg = next((d[k].get("message", "") for d in reversed(src) if not d[k]["success"]), "")
            rows.append((b - a, k, a, b, msg))
    rows.sort()
    for delta, k, a, b, msg in rows:
        print(f"{k}  A {a:.2f}  B {b:.2f}  {delta:+.2f}  {msg[:100]}")
    print(f"\n{len(tasks)} tasks; expected passes A {sum(rate(A, k) for k in tasks):.1f}, B {sum(rate(B, k) for k in tasks):.1f}")


if __name__ == "__main__":
    main()
