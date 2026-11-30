#!/usr/bin/env python3
"""Summarises benchmark runs and compares them task by task.

  python kappa/compare.py                      table of every run under ../gdb-runs
  python kappa/compare.py --vs CONTROL [RUN..] paired comparison of each run against CONTROL
  python kappa/compare.py --fails RUN          failure messages of one run

A run is a directory holding the runner's final_results.json. `published:astra` and `published:opus48`
name the per-task results the benchmark authors published, restricted to the tasks the other run covers.
Costs are recomputed from token counts at the prices below, because the runner's own table predates these models.
"""
import argparse
import json
import math
import random
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT.parent / "gdb-runs"
PUBLISHED = {
    "published:astra": ROOT / "results/gpt6_astra_codex_runtime_video_high_full_333/final_results.json",
    "published:opus48": ROOT / "results/opus48_claude_code_runtime_video_full_333/final_results.json",
}
# USD per million tokens: (uncached input, cached input, output, 30-minute cache write). OpenAI standard
# short-context prices, read from developers.openai.com/api/docs/pricing on 2026-11-30. From GPT-5.6 on, input that
# is written to the prompt cache is billed at the write rate (1.25x input), not the input rate; Codex writes
# nearly all of its uncached input. Rows without a listed write price use 1.25x input, the documented rule.
PRICES = {"gpt-6-luna": (0.10, 0.01, 0.50, 0.125),
          "gpt-6.2-astra": (8.0, 0.40, 40.0, 10.0), "gpt-6.2-sol": (2.0, 0.10, 10.0, 2.50),
          "gpt-6.1-sol": (2.0, 0.10, 10.0, 2.50), "gpt-6-astra": (10.0, 1.0, 50.0, 12.5),
          "gpt-5.6-sol": (4.0, 0.40, 20.0, 5.0),
          # Gemini 4, read from ai.google.dev/gemini-api/docs/pricing on 2026-11-30 (Argon and Carbon at the price
          # in force from 2026-12-01). Implicit caching has no write charge, so the write rate is the input rate.
          "gemini-4-hydrogen": (1.50, 0.075, 7.50, 1.50), "gemini-4-neon": (3.0, 0.15, 15.0, 3.0),
          "gemini-4-argon": (4.0, 0.20, 20.0, 4.0), "gemini-4-carbon": (4.0, 0.20, 20.0, 4.0),
          "gemini-3.8-flash": (0.75, 0.075, 3.75, 0.75)}


def load(name):
    path = PUBLISHED.get(name) or (RUNS / name / "final_results.json")
    data = json.loads(path.read_text())
    return {row["task_name"]: row for row in data["tasks"]}


# Anthropic list prices per million tokens: (input, 5-minute cache write, cache read, output), read 2026-11-29.
CLAUDE_PRICES = {"claude-opus-5-5": (4.0, 5.0, 0.20, 20.0), "claude-sonnet-5-5": (2.0, 2.5, 0.10, 10.0),
                 "claude-fable-5-2": (8.0, 10.0, 0.20, 40.0), "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50)}


def cost(row):
    model = str(row.get("model", "")).lower()
    claude = next((v for k, v in CLAUDE_PRICES.items() if k in model), None)
    if claude:
        # The SDK's reported cost double-counts resumed sessions, so price the token counts instead. Kappa counts
        # cache reads and writes inside input_tokens; the vendor Claude Code solver does not.
        read, write, inp = (row.get(k, 0) or 0 for k in ("cache_read_tokens", "cache_write_tokens", "input_tokens"))
        fresh = inp - read - write if inp >= read + write else inp
        return (fresh * claude[0] + write * claude[1] + read * claude[2] + (row.get("output_tokens", 0) or 0) * claude[3]) / 1e6
    price = next((v for k, v in PRICES.items() if k in model), None)
    if not price:
        return row.get("cost_usd") or 0.0
    cached = min(row.get("cache_read_tokens", 0) or 0, row.get("input_tokens", 0) or 0)
    fresh = (row.get("input_tokens", 0) or 0) - cached
    # Runs recorded before the write count was kept: all uncached input was written (99.8% where it was recorded).
    written = min(row.get("cache_write_tokens") or fresh, fresh)
    return ((fresh - written) * price[0] + written * price[3] + cached * price[1]
            + (row.get("output_tokens", 0) or 0) * price[2]) / 1e6


def summary(name, rows):
    n = len(rows)
    passed = sum(bool(r["success"]) for r in rows.values())
    p = passed / n
    half = 1.96 * math.sqrt(p * (1 - p) / n)
    durations = [r.get("solver_duration") or 0 for r in rows.values()]
    slow = sum(d >= 570 for d in durations)
    tokens = [(r.get("input_tokens") or 0) + (r.get("output_tokens") or 0) for r in rows.values()]
    costs = [cost(r) for r in rows.values()]
    return (f"{name:46s} {passed:3d}/{n:<3d} {100*p:5.1f}% ±{100*half:4.1f}  "
            f"time {statistics.mean(durations):5.0f}s (>=570s: {slow:2d})  tokens {statistics.mean(tokens)/1000:6.0f}k  "
            f"${statistics.mean(costs):.3f}/task  ${sum(costs):7.2f} total")


def mcnemar_exact(only_a, only_b):
    n = only_a + only_b
    if n == 0:
        return 1.0
    k = min(only_a, only_b)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def paired(control_name, run_name):
    a, b = load(control_name), load(run_name)
    tasks = sorted(set(a) & set(b))
    wins = [t for t in tasks if b[t]["success"] and not a[t]["success"]]
    losses = [t for t in tasks if a[t]["success"] and not b[t]["success"]]
    both = sum(bool(a[t]["success"] and b[t]["success"]) for t in tasks)
    diffs = [int(bool(b[t]["success"])) - int(bool(a[t]["success"])) for t in tasks]
    rng = random.Random(7)
    boots = sorted(statistics.mean(rng.choices(diffs, k=len(diffs))) for _ in range(5000))
    lo, hi = boots[int(0.025 * len(boots))], boots[int(0.975 * len(boots))]
    pa, pb = sum(bool(a[t]["success"]) for t in tasks), sum(bool(b[t]["success"]) for t in tasks)
    print(f"{run_name}  vs  {control_name}   ({len(tasks)} shared tasks)")
    print(f"  pass: {pb} vs {pa}   difference {100*(pb-pa)/len(tasks):+.1f} points  (95% interval {100*lo:+.1f} to {100*hi:+.1f})")
    print(f"  both pass {both}, gained {len(wins)}, lost {len(losses)}, both fail {len(tasks)-both-len(wins)-len(losses)};  exact McNemar p = {mcnemar_exact(len(wins), len(losses)):.3f}")
    print(f"  gained: {' '.join(t[5:] for t in wins) or '-'}")
    print(f"  lost:   {' '.join(t[5:] for t in losses) or '-'}")


def split_lists():
    out = {}
    for name in ("dev", "val", "test"):
        path = ROOT / "kappa/splits" / f"{name}.yaml"
        out[name] = {l[2:].strip() for l in path.read_text().splitlines() if l.startswith("- ")}
    return out


def by_split(control_name, run_name):
    """Pass counts per task list. `dev` was used for tuning; `val` for one generalisation check; `test` is untouched."""
    a, b = load(control_name), load(run_name)
    print(f"{run_name}  vs  {control_name}")
    for name, tasks in list(split_lists().items()) + [("all", set(a) & set(b))]:
        shared = sorted(tasks & set(a) & set(b))
        if not shared:
            continue
        pa, pb = sum(bool(a[t]["success"]) for t in shared), sum(bool(b[t]["success"]) for t in shared)
        wins = sum(bool(b[t]["success"]) and not a[t]["success"] for t in shared)
        losses = sum(bool(a[t]["success"]) and not b[t]["success"] for t in shared)
        print(f"  {name:5s} {len(shared):3d} tasks: {pb:3d} ({100*pb/len(shared):5.1f}%) vs {pa:3d} ({100*pa/len(shared):5.1f}%)   "
              f"{100*(pb-pa)/len(shared):+5.1f} points   gained {wins}, lost {losses}, McNemar p = {mcnemar_exact(wins, losses):.3f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--by-split", action="store_true", help="with --vs: break the comparison down by dev / val / test")
    ap.add_argument("--vs")
    ap.add_argument("--fails")
    ap.add_argument("runs", nargs="*")
    args = ap.parse_args()
    if args.fails:
        for task, row in sorted(load(args.fails).items()):
            if not row["success"]:
                print(f"{task}  {row.get('solver_duration') or 0:4.0f}s  {str(row.get('message'))[:150]}")
        return
    names = args.runs or sorted(p.name for p in RUNS.iterdir() if (p / "final_results.json").exists() and not p.name.startswith("smoke"))
    if args.vs:
        for name in names:
            if name != args.vs:
                (by_split if args.by_split else paired)(args.vs, name)
                print()
        return
    for name in names:
        print(summary(name, load(name)))


if __name__ == "__main__":
    main()
