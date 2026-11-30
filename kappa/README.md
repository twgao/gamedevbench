# Kappa harness for GameDevBench

Kappa is a thin harness around a vendor agent runtime (Codex CLI or Claude Code). The model and its built-in tools
are the runtime's own. Kappa changes what the agent is told, gives it one inspection command (`gdcheck`), and, for
Codex, can replace the vendor's long base prompt with a compact one. It is registered as `--agent kappa` and runs under
the benchmark's strict confinement like the runtime it drives.

```bash
KAPPA_PROFILE=v6-lean uv run gamedevbench --agent kappa --model gpt-6.2-sol --effort low \
  --use-runtime-video --parallel 8 --run-name kappa_v6_lean run --task-list kappa/splits/all.yaml
KAPPA_PROFILE=v5-claude uv run gamedevbench --agent kappa --model claude-opus-5-5 --effort medium ...
```

## Results (all 333 tasks)

Godot 4.4.1, Linux, `strict-v1` confinement, 600-second solver limit, one attempt per task. Costs are recomputed from
token counts at list prices (OpenAI and Anthropic, read 2026-11-27/29); the runner's own Claude cost double-counted
resumed sessions and is not used.

| System | Effort | Passed of 333 (runs) | Mean | Cost per task |
|---|---|---|---|---|
| **Kappa v8-claude + Claude Opus 5.5** | high | 281 | 84.4% | $0.21 |
| **Kappa v12-lean + GPT-6.2 Sol** | low | 279, 278 | 83.6% | **$0.063** |
| Kappa v11-lean + GPT-6.2 Sol | low | 277, 279 | 83.5% | $0.059 |
| Kappa v11-lean + GPT-6.1 Terra | low | 278 | 83.5% | price unconfirmed |
| **Kappa v11/v12-lean + GPT-6 Luna** | medium | 244, 257, 252 | 75.4% | **$0.009** |
| Kappa v11-lean + GPT-6 Luna | xhigh | 256 | 76.9% | $0.014 |
| Kappa v12-lean + GPT-6 Luna | low | 203 | 61.0% | $0.005 |
| Kappa v11-lean + GPT-6 Luna | low | 189, 197 | 58.0% | $0.005 |
| Codex + GPT-6 Luna (control) | low | 134 | 40.2% | $0.006 |
| Kappa v10-lean + GPT-6.2 Sol | low | 279, 277 | 83.5% | $0.060 |
| Kappa v10-lean + GPT-6.2 Astra | low | 277 | 83.2% | $0.24 |
| Kappa v8-lean + GPT-6.2 Sol | low | 277, 279 | 83.5% | $0.062 |
| Kappa v8-lean + GPT-6.2 Sol | xhigh | 279 | 83.8% | $0.17 |
| Kappa v8-claude + Claude Opus 5.5 | medium | 277 | 83.2% | $0.19 |
| Kappa v8-claude + Claude Sonnet 5.5 | high | 273 | 82.0% | $0.088 |
| Kappa v7-claude + Claude Opus 5.5 | medium | 278 | 83.5% | $0.18 |
| Kappa v7-lean + GPT-6.2 Sol | low | 275, 275 | 82.6% | $0.064 |
| Kappa v5-claude + Claude Opus 5.5 | medium | 276 | 82.9% | $0.18 |
| Kappa v6-lean + GPT-6.2 Sol | low | 267, 274 | 81.2% | $0.067 |
| Kappa v4 + GPT-6.2 Sol | low | 272, 269 | 81.2% | $0.093 |
| Kappa v7-claude + Claude Sonnet 5.5 | high | 265 | 79.6% | $0.088 |
| Kappa v3 + GPT-6.2 Sol | xhigh | 269, 273 | 81.4% | $0.23 |
| Kappa v5-claude + Claude Sonnet 5.5 | high | 261 | 78.4% | $0.087 |
| Kappa v3 + Claude Opus 5.5 | medium | 264 | 79.3% | $0.14 |
| Kappa v1 + GPT-6.2 Sol | xhigh | 250, 250, 248 | 74.9% | $0.21 |
| Kappa v1 + GPT-6.2 Sol | low | 246, 237 | 72.5% | $0.088 |
| Codex + GPT-6.2 Sol (control) | xhigh | 228, 233 | 69.2% | $0.21 |
| Codex + GPT-6.2 Sol (control) | low | 210, 208 | 62.8% | $0.070 |
| Claude Code + Claude Opus 5.5 (control) | medium | 214 | 64.3% | $0.30 |

Published leaderboard top when this was written: 70.6% (about 235), Claude Code with Claude Opus 5.5. The reference
solutions validate 331 of 333 (0051 and 0052 fail on Linux), matching the authors' note.

- Same model and effort, Kappa against the vendor runtime: +69 tasks for GPT-6.2 Sol at low effort (v10-lean 278 vs
  209), +63 for Claude Opus 5.5 at medium (v8-claude 277 vs 214), at lower cost per task in both cases.
- Other models, harness v8-claude: Claude Fable 5.2 (high) passed 106 of the 123 tasks it completed, the same as
  Opus 5.5, Sonnet 5.5 and GPT-6.2 Sol on those tasks, at $0.46 per task; Claude Haiku 5.5 (medium) passed 122 of 161
  (about 12 points lower) at $0.008 per task. Both runs stopped when the subscription's OAuth token expired.
- Smaller models gain more from the harness: GPT-6 Luna goes from 134 (plain Codex) to about 193 at low effort and
  about 251 at medium effort (75%, about 90% of Sol's score at 15% of its cost; Luna prices from third-party listings,
  cached input assumed at 10%). GPT-6.1 Terra matches Sol.
- `v12` adds a no-change guard (a run that changes no file is resumed once to compare every stated value; it never
  fired for Sol) and `gdcheck scene` warnings for [node] header keys the engine ignores and Control presets whose stored
  anchors or grow directions disagree (1 warning across 451 reference scenes).
- Tried and dropped: batching shell steps (v9: 21% fewer commands, same cost, -3.5 tasks); a rule that `extents`
  store half-sizes (v13: no change for Luna or Sol); a second verify pass for GPT (no gain, about 2x cost).
- Recommended: `v12-lean` with GPT-6.2 Sol at low effort for score per dollar (83.6% at about $0.06 per task), or with
  GPT-6 Luna at medium effort for the lowest cost (75% at about $0.009); `v8-claude` with
  Claude Opus 5.5 at high effort for the top score (84.4%). GPT xhigh scores the same as low on v8 (279 each).
- Effort matters little once the harness is in place: on v3, GPT xhigh beat low by about 4 tasks (271 against 266.8)
  at 2.4 times the cost, so low is the setting to use. `lean` cuts GPT cost by about 30%: v6-lean matched v4 (270.5
  each) and v7-lean beat it (275) at $0.064 against $0.093 per task.
- Repeat runs of one configuration differ by up to 7 tasks; single-run intervals are about ±4.5 points.

## Profiles and switches

`KAPPA_PROFILE` selects switches (`gamedevbench/src/kappa_solver.py`), so two runs can differ in exactly one. Profiles
`v3` to `v10` share one core switch set (plus `lean`, `cnative`, `verify-resume` or `gate` where named); later numbers carry later revisions of the text and tools. The run snapshot
(`KAPPA_SNAPSHOT` in each run's frozen source copy) records the hashes of `prompts.py` and the solver.

| Switch | What it does |
|---|---|
| `guide` | Working method: list requirements, change only what is asked, verify from disk, read stored enums by name |
| `robust` | The work is exercised by a test scene: local node lookups, synchronous effects, stubs are the interface, store state in the scene |
| `craft` | Godot conventions checks rely on: input-map events, default handler names, named setters, delta scaling, engine-baked resources, TileSet geometry, layout presets, margins, Transform3D order, HUD roots, and more |
| `trace` | Measure shapes and colours from image pixels with `gdcheck trace`; edge on the outer silhouette; tint from the object's hue |
| `gdcheck` | `gamedevbench/kappa/bin/gdcheck`: engine-backed reports on a private copy of the project (see below) |
| `nochange` | If the solve stage changed no project file, resume the session once with a prompt to compare every stated value against the files |
| `gate` | Send topic-specific CRAFT bullets and the TRACE block only when the task text mentions the topic (guidance about 3.8k to 2.8k tokens, same score) |
| `lean` | Codex only: compact base instructions (`kappa/codex_base.md`), no skills, sub-agent or collaboration blocks; the per-request prefix drops from about 12.5k to 4.5k Codex tokens |
| `cnative` | Claude only: keep Claude Code's own system prompt (preset plus one line) and offer only Bash/Read/Edit/Write/Glob/Grep; adds a short Claude-only block |
| `verify-resume` | A second pass in the same session that checks every requirement against disk; on for Claude (`v5-claude`), off for GPT, where it gave no gain |
| `visual`, `cleanup`, `time` | Render-and-look guidance, scratch files under /tmp/kappa, a stated time budget |

`gdcheck` commands: `project`, `scene` (tree, stored properties with enum and flag names, warnings first),
`scripts`, `run`, `doc`, `shot`, `exec`, `trace` (object colour, boxes, extreme points and outline polygon from image
pixels, converted to a sprite's parent space), `sheet` (sprite-sheet frame grid with empty, duplicate and mirrored
cells), `anim` (every animation track and key with warnings), `glsl-import` (rebuilds `.glsl` imports that headless
imports mark invalid; the only command that writes into the project). `project` also reports references that match
a file only with different capitalisation.

## How it was developed, and what that means for the numbers

The 333 tasks were split by tutorial family into `dev`, `val` and `test` (111 each, `kappa/splits/`).

1. v1 was tuned on `dev` only, reading test scripts for two families. On the 222 held-out tasks, v1 at low effort
   beat the control at low effort by about 14 tasks and tied the control at xhigh.
2. From v3 on, the user asked to tune on all 333 tasks. Failures in every split were diagnosed from agent
   trajectories, outputs, reference solutions and the hidden test scripts (reports in `../gdb-diag/reports/`). So from
   v3 on there is **no held-out set**: the scores measure how well the harness does on this benchmark.
3. The guidance stays general Godot practice. `kappa/leak_audit.py` checks that the prompts contain no identifier
   from any task instruction other than engine names, and examples were rewritten whenever they matched a name a hidden
   test checks. No expected value from a test is written into the prompts.

Across 43 full runs, 288 of the 333 tasks were passed at least once; the best configurations pass about 278-281.
About 52 tasks cannot be passed by guidance at all: their tests contradict the instruction (for example the 12 tree
spawn-marker variants check swapped marker names; 0093/0150 demand Shrink Center where the text says Expand Fill;
0052 loads a file name with the wrong case), or they need values the agent cannot see (the 10 autobattler
`base_range_size` values, hand-drawn coin ellipses, exact shader text). That caps the reachable score near 281.

## New, held-out tasks

Because everything from v3 on was tuned on the benchmark, 72 new tasks were written by agents that never saw the
harness (`../gdb-heldout/`, IDs 1001-1036 and 1101-1136, splits `heldout2` and `heldout3`). Every requirement a test
checks is stated in the instruction; each starting project fails its test, each reference passes repeatedly, and
about 180 plausible wrong solutions fail. The second batch imitates the benchmark: changes to existing 4-11 script
projects, tutorial-style wording, tests that instance scenes twice and call methods directly, and 12 tasks that need
judgement from generated images.

| System (GPT-6.2 Sol, low unless noted) | Batch 1 (36) | Batch 2 (36) | Cost per task (batch 2) |
|---|---|---|---|
| Codex (control) | 35, 35 | 36, 33 | $0.073 |
| Codex (control), xhigh | 36 | 36 | $0.20 |
| Kappa v1 | 36 | 36, 35 | $0.09 |
| Kappa v10-lean | 36, 36 | 34, 35 | $0.062 |
| Kappa v11-lean | | 35, 36 | $0.061 |
| Kappa v12-lean | | 35, 36 | $0.065 |

- On fair, fully specified tasks the plain agent already passes about 96%, so the harness adds little there beyond
  about 15% lower cost. Most of its +69-task gain on GameDevBench comes from handling what that benchmark leaves
  unstated and how its tests exercise the work.
- The held-out set caught one regression the benchmark could not: `gdcheck sheet` guessed a 64x64 grid for an 80x64
  sheet with padding, and v10-lean trusted it (task 1127, 0 of 2). v11 measures sprite spacing, allows padding, and
  labels the grid as a guess; it passes 1127 in both runs and keeps the benchmark score (278 mean).

## Visual judging

`gamedevbench/kappa/vjudge.py` renders a project and asks a separate model session to judge it against the
instruction. Calibrated on the 111 `dev` tasks against known truth, it is reliable only as a detector of badly
unfinished work (`fail` with four or more major findings fired on 52 of 111 starting projects and on none of 333
finished ones), so it is not part of the solving loop.

## Reproducing

- `kappa/run_arms.sh`: queue runs on the VM, each from a frozen copy of the checkout. Claude runs go through
  `kappa/run_contact_arms.sh`, which verifies the subscription account first.
- `kappa/compare.py`: summaries, paired comparisons (`--vs`), per-split breakdown (`--by-split`), failures (`--fails`).
- `kappa/regress.py --a RUNS --b RUNS`: per-task pass-rate changes between two groups of runs.
- `kappa/splits/`: `all`, `dev`, `val`, `test`, and `hard` (tasks v1 failed in at least 2 of 7 runs).

## Limits

- Scores after v3 are tuned on the full benchmark (see above).
- Claude runs use a Claude Max subscription; their costs are list-price estimates from token counts.
- The lean Codex prompt depends on a snapshot of the model catalog (`kappa/codex_catalog.json`, 2026-11-27); refresh it
  when the model changes.
