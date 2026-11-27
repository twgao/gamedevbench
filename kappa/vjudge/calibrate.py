#!/usr/bin/env python3
"""Measure how far the visual judge (gamedevbench/kappa/vjudge.py) can be trusted.

For each selected development task the judge is run on up to four project states whose truth is known:

  start      the starting project                       truth: not done
  reference  the reference solution                     truth: done
  <run>      one baseline agent's finished project      truth: that run's test verdict

One JSON line is written per judgment (task, class, state, truth, verdict, findings, seconds, tokens, cost),
and a table of counts is printed. `--report-only` reprints the table from an existing file.

Rules this script keeps:
  * development tasks only: a task that is not in the split file is refused;
  * it reads the benchmark checkout and the results directory, and writes only to --out and --images;
  * at most 4 judgments run at once (each is one render or one model call at a time);
  * the judge is never shown a test script or a test verdict. Test files are not read at all.

Which scenes the judge sees. The harness that will call the judge knows which scene files the solving agent
changed, and passes them as `extra_scenes`. Here that is reproduced from the files: for the reference solution
and the agent outputs, the scene files that differ from the starting project; for the starting project, the
scene files the reference solution changed that already exist there, so the judge looks at the same places
whether or not the work was done. The judge is not told that a scene was changed.

Visual or not. A task is classed from its instruction text alone: count how many distinct VISUAL_TERMS and how
many distinct LOGIC_TERMS occur in it (case-insensitive substrings). It is "visual" when it has more visual
terms than logic terms, otherwise "nonvisual" (ties are nonvisual).

Run on the VM, from the checkout root:
  nice -n 10 .venv/bin/python kappa/vjudge/calibrate.py --select even --out /tmp/vjudge-cal/even.jsonl --images /tmp/vjudge-cal/images
  .venv/bin/python kappa/vjudge/calibrate.py --report-only --out /tmp/vjudge-cal/even.jsonl
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import glob
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

VISUAL_TERMS = ["sprite", "animat", "shader", "material", "particle", "texture", "camera", "light", "anchor", "margin",
                "label", "colorrect", "container", "canvaslayer", "hud", "mesh", "tilemap", "color", "modulate", "glow",
                "sky", "z_index", "z-index", "font", "preset", "panel", "opacity", "alpha", "paint"]
LOGIC_TERMS = ["script", ".gd", "signal", "state", "method", "function", "func ", "emit", "connect", "input", "physics",
               "collision", "enum", "export", "variable", "flag", "group", "custom data", "terrain", "press", "damage",
               "velocity", "call", "return", "handler", "timer", "await"]
DEFAULT_RUNS = ["base_codex_gpt62sol_xhigh_video_dev", "base_codex_gpt6astra_high_video_dev"]
TEST_FILES = {"test.tscn", "test.gd"}
MAX_WORKERS = 4


def classify(instruction: str) -> tuple:
    text = instruction.lower()
    visual = sum(1 for term in VISUAL_TERMS if term in text)
    logic = sum(1 for term in LOGIC_TERMS if term in text)
    return ("visual" if visual > logic else "nonvisual"), visual, logic


def load_dev(split: Path) -> list:
    tasks = []
    for line in split.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("- "):
            tasks.append(line[2:].strip())
    return tasks


def scene_files(root: Path) -> dict:
    """Relative path -> bytes of every scene file in a project, without engine caches and test scenes."""
    found = {}
    for top, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in (".godot", ".git")]
        for name in names:
            if name.lower().endswith(".tscn") and name not in TEST_FILES:
                path = Path(top) / name
                try:
                    found[str(path.relative_to(root)).replace(os.sep, "/")] = path.read_bytes()
                except OSError:
                    pass
    return found


def changed_scenes(state: Path, start: Path) -> list:
    before, after = scene_files(start), scene_files(state)
    return sorted(rel for rel, data in after.items() if before.get(rel) != data)


def plan(args) -> list:
    dev_root, results_root = Path(args.dev_root).expanduser(), Path(args.results_root).expanduser()
    dev = load_dev(Path(args.split).expanduser() if args.split else dev_root / "kappa" / "splits" / "dev.yaml")
    if args.select == "all":
        tasks = dev
    elif args.select in ("even", "odd"):
        tasks = dev[(0 if args.select == "even" else 1)::2]
    elif args.select.startswith("@"):
        tasks = [line.strip() for line in Path(args.select[1:]).read_text().splitlines() if line.strip()]
    else:
        tasks = [name.strip() for name in args.select.split(",") if name.strip()]
    outside = [name for name in tasks if name not in set(dev)]
    if outside:
        raise SystemExit("refused: not development tasks: %s" % ", ".join(outside))
    if args.limit:
        tasks = tasks[: args.limit]
    wanted = set(tasks)
    verdicts = {}
    for run in args.runs:
        path = results_root / "results" / run / "final_results.json"
        rows = json.loads(path.read_text(encoding="utf-8")).get("tasks", []) if path.is_file() else []
        verdicts[run] = {row["task_name"]: bool(row.get("success")) for row in rows if row.get("task_name") in wanted}
    states = [name.strip() for name in args.states.split(",") if name.strip()]
    jobs = []
    for task in tasks:
        start, reference = dev_root / "tasks" / task, dev_root / "tasks_gt" / task
        instruction = json.loads((start / "task_config.json").read_text(encoding="utf-8"))["instruction"]
        kind, visual, logic = classify(instruction)
        base = {"task": task, "class": kind, "visual_terms": visual, "logic_terms": logic, "instruction": instruction}
        reference_changed = changed_scenes(reference, start) if reference.is_dir() else []
        if "start" in states:
            extra = [rel for rel in reference_changed if (start / rel).is_file()]
            jobs.append(dict(base, state="start", truth="not_done", project=str(start), extra=extra))
        if "reference" in states and reference.is_dir():
            jobs.append(dict(base, state="reference", truth="done", project=str(reference), extra=reference_changed))
        for run in args.runs:
            if run not in states and "agents" not in states:
                continue
            found = sorted(glob.glob(str(results_root / "tasks" / "test_result" / run / (task + "_*"))))
            if not found or task not in verdicts[run]:
                continue
            project = Path(found[-1])
            jobs.append(dict(base, state=run, truth="done" if verdicts[run][task] else "not_done", project=str(project),
                             extra=changed_scenes(project, start)))
    return jobs


def start_display() -> tuple:
    """One X server for the whole run, so parallel renders do not race for a display number."""
    if os.environ.get("DISPLAY"):
        return os.environ["DISPLAY"], None
    for number in range(170, 200):
        if os.path.exists("/tmp/.X11-unix/X%d" % number) or os.path.exists("/tmp/.X%d-lock" % number):
            continue
        server = subprocess.Popen(["Xvfb", ":%d" % number, "-screen", "0", "1920x1200x24", "-nolisten", "tcp"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.5)
        if server.poll() is None:
            return ":%d" % number, server
    raise SystemExit("could not start Xvfb")


def run(args) -> None:
    from gamedevbench.kappa import vjudge

    jobs = plan(args)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if out.is_file():
        for line in out.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not row.get("error") or row.get("findings"):
                done.add((row["task"], row["state"]))
    todo = [job for job in jobs if (job["task"], job["state"]) not in done]
    print("%d judgments planned, %d already in %s, %d to run" % (len(jobs), len(jobs) - len(todo), out, len(todo)), flush=True)
    if not todo:
        return
    display, server = start_display()
    env = dict(os.environ, DISPLAY=display)
    lock = threading.Lock()
    spent = [0.0]

    def one(job):
        images = str(Path(args.images) / ("%s_%s" % (job["task"], job["state"]))) if args.images else None
        result = vjudge.judge(job["project"], job["instruction"], model=args.model, effort=args.effort, scratch=args.scratch,
                              extra_scenes=job["extra"], env=env, keep_images=images)
        row = {key: job[key] for key in ("task", "class", "visual_terms", "logic_terms", "state", "truth")}
        row.update(verdict=result["verdict"], findings=result["findings"], seconds=result["seconds"], tokens=result["tokens"],
                   cost_usd=result["cost_usd"], model=result["model"], effort=result["effort"], scenes=result["scenes"],
                   missing_scenes=result["missing_scenes"], extra_scenes=job["extra"], tool_events=result.get("tool_events", 0),
                   error=result["error"])
        with lock:
            with out.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
            spent[0] += result["cost_usd"]
            print("%s %-9s %-36s truth=%-8s verdict=%-6s %5.1fs $%.3f (total $%.2f)%s" % (
                job["task"], job["class"], job["state"], job["truth"], result["verdict"], result["seconds"].get("total", 0),
                result["cost_usd"], spent[0], ("  ERROR " + result["error"][:120]) if result["error"] else ""), flush=True)
            if args.budget and spent[0] > args.budget:
                raise SystemExit("budget of $%.2f reached" % args.budget)

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(MAX_WORKERS, max(1, args.workers))) as pool:
            futures = [pool.submit(one, job) for job in todo]
            for future in concurrent.futures.as_completed(futures):
                try:
                    future.result()
                except SystemExit as stop:
                    for other in futures:
                        other.cancel()
                    print(stop, flush=True)
                    break
    finally:
        if server:
            server.terminate()


# --------------------------------------------------------------------------- the table

def load_rows(path: Path) -> list:
    latest = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        latest[(row["task"], row["state"])] = row      # a rerun of a failed judgment replaces it
    return list(latest.values())


def _ratio(part: int, whole: int) -> str:
    return "%d/%d" % (part, whole) + (" (%.0f%%)" % (100.0 * part / whole) if whole else "")


def has_visible_major(row: dict) -> bool:
    return any(f["severity"] == "major" and f["visible_in_frames"] for f in row["findings"])


def report(rows: list) -> str:
    lines = []
    groups = [("all", rows), ("visual", [r for r in rows if r["class"] == "visual"]),
              ("nonvisual", [r for r in rows if r["class"] == "nonvisual"])]
    tasks = collections.Counter(r["class"] for r in {r["task"]: r for r in rows}.values())
    lines.append("tasks: %d (visual %d, nonvisual %d); judgments: %d; judge errors: %d" % (
        sum(tasks.values()), tasks["visual"], tasks["nonvisual"], len(rows), sum(1 for r in rows if r["error"])))

    def counts(sub):
        tally = collections.Counter(r["verdict"] for r in sub)
        return tally["pass"], tally["unsure"], tally["fail"], len(sub)

    lines.append("")
    lines.append("REFERENCE SOLUTIONS (truth: done). A `fail` here is a false alarm.")
    lines.append("  %-10s %4s %6s %7s %6s   false alarms" % ("class", "n", "pass", "unsure", "fail"))
    for name, sub in groups:
        p, u, f, n = counts([r for r in sub if r["state"] == "reference"])
        lines.append("  %-10s %4d %6d %7d %6d   %s" % (name, n, p, u, f, _ratio(f, n)))
    lines.append("")
    lines.append("STARTING PROJECTS (truth: not done). A `pass` here is a miss.")
    lines.append("  %-10s %4s %6s %7s %6s   misses         caught (fail)" % ("class", "n", "pass", "unsure", "fail"))
    for name, sub in groups:
        p, u, f, n = counts([r for r in sub if r["state"] == "start"])
        lines.append("  %-10s %4d %6d %7d %6d   %-14s %s" % (name, n, p, u, f, _ratio(p, n), _ratio(f, n)))
    lines.append("")
    lines.append("AGENT OUTPUTS (truth: the hidden tests).")
    lines.append("  %-10s %4s | tests passed: %4s %6s %4s | tests failed: %4s %6s %4s | fail precision   fail recall     unsure" % (
        "class", "n", "pass", "unsure", "fail", "pass", "unsure", "fail"))
    for name, sub in groups:
        agents = [r for r in sub if r["state"] not in ("start", "reference")]
        good = counts([r for r in agents if r["truth"] == "done"])
        bad = counts([r for r in agents if r["truth"] == "not_done"])
        lines.append("  %-10s %4d |               %4d %6d %4d |               %4d %6d %4d | %-16s %-15s %s" % (
            name, len(agents), good[0], good[1], good[2], bad[0], bad[1], bad[2],
            _ratio(bad[2], bad[2] + good[2]), _ratio(bad[2], bad[3]), _ratio(good[1] + bad[1], len(agents))))
    lines.append("")
    lines.append("IS A `fail` MORE RELIABLE WHEN A MAJOR FINDING IS VISIBLE IN THE FRAMES?")
    lines.append("  (reference solutions and agent outputs only; a `fail` is right when the truth is not done)")
    lines.append("  %-10s  fail with a visible major finding: right   | fail with report-only major findings: right" % "class")
    for name, sub in groups:
        fails = [r for r in sub if r["state"] != "start" and r["verdict"] == "fail"]
        seen = [r for r in fails if has_visible_major(r)]
        unseen = [r for r in fails if not has_visible_major(r)]
        lines.append("  %-10s  %-42s | %s" % (name, _ratio(sum(1 for r in seen if r["truth"] == "not_done"), len(seen)),
                                             _ratio(sum(1 for r in unseen if r["truth"] == "not_done"), len(unseen))))
    lines.append("  major findings raised against projects that are done (each one is wrong by the tests' measure):")
    for name, sub in groups:
        donerows = [r for r in sub if r["truth"] == "done"]
        majors = [f for r in donerows for f in r["findings"] if f["severity"] == "major"]
        lines.append("  %-10s  %d major findings over %d done projects: %d visible in frames, %d from reports only" % (
            name, len(majors), len(donerows), sum(1 for f in majors if f["visible_in_frames"]),
            sum(1 for f in majors if not f["visible_in_frames"])))
    lines.append("")
    lines.append("ACTION RULE: act only on a `fail` that carries at least K major findings. How often it fires:")
    lines.append("  %-3s %-22s %-22s %-28s %s" % ("K", "starting projects", "reference solutions", "agent outputs, tests passed",
                                               "agent outputs, tests failed"))
    for k in (1, 2, 3, 4, 6, 8):
        cells = []
        for pick in (lambda r: r["state"] == "start", lambda r: r["state"] == "reference",
                     lambda r: r["state"] not in ("start", "reference") and r["truth"] == "done",
                     lambda r: r["state"] not in ("start", "reference") and r["truth"] == "not_done"):
            sub = [r for r in rows if pick(r)]
            fired = [r for r in sub if r["verdict"] == "fail" and sum(1 for f in r["findings"] if f["severity"] == "major") >= k]
            cells.append(_ratio(len(fired), len(sub)))
        lines.append("  %-3d %-22s %-22s %-28s %s" % (k, cells[0], cells[1], cells[2], cells[3]))
    lines.append("")
    seconds = [r["seconds"].get("total", 0) for r in rows if r["seconds"].get("total")]
    render = [r["seconds"].get("render", 0) for r in rows if r["seconds"].get("render")]
    model = [r["seconds"].get("model", 0) for r in rows if r["seconds"].get("model")]
    cost = [r["cost_usd"] for r in rows]
    if seconds:
        lines.append("PER JUDGMENT: %.0f s mean, %.0f s median, %.0f s max (render %.0f s mean, model %.0f s mean); "
                     "$%.3f mean, $%.2f total; tokens mean in %d (cached %d) out %d" % (
                         statistics.mean(seconds), statistics.median(seconds), max(seconds),
                         statistics.mean(render) if render else 0, statistics.mean(model) if model else 0,
                         statistics.mean(cost), sum(cost),
                         statistics.mean(r["tokens"]["input"] for r in rows),
                         statistics.mean(r["tokens"]["cached_input"] for r in rows),
                         statistics.mean(r["tokens"]["output"] for r in rows)))
    blank = [r for r in rows if not any(s.get("rendered") for s in r["scenes"])]
    lines.append("judgments with no rendered image at all: %d" % len(blank))
    if any("tool_events" in r for r in rows):
        lines.append("judge sessions that did anything besides answer (ran a command, searched): %d of %d recorded" % (
            sum(1 for r in rows if r.get("tool_events")), sum(1 for r in rows if "tool_events" in r)))
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", required=True, help="JSON-lines file; existing judgments in it are not repeated")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--select", default="even", help="even | odd | all | task_0001,task_0002 | @file  (even/odd = "
                        "every second task of the split file, in its order)")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--states", default="start,reference,agents", help="start,reference,agents or run names")
    parser.add_argument("--runs", nargs="*", default=DEFAULT_RUNS)
    parser.add_argument("--dev-root", default="~/gdb-dev")
    parser.add_argument("--results-root", default="~/gamedevbench")
    parser.add_argument("--split", default="")
    parser.add_argument("--model", default="gpt-6.2-sol")
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    parser.add_argument("--scratch", default="/tmp/vjudge-cal/scratch")
    parser.add_argument("--images", default="", help="keep the images each judgment saw under this directory")
    parser.add_argument("--budget", type=float, default=0.0, help="stop when this run has spent this many dollars")
    args = parser.parse_args()
    if not args.report_only:
        run(args)
    if Path(args.out).is_file():
        print(report(load_rows(Path(args.out))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
