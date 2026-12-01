# Kappa harness for GameDevBench

Kappa is a thin harness around a vendor agent runtime (Codex CLI, Claude Code, or Google's Antigravity CLI for
Gemini). The model and its built-in tools are the runtime's own. Kappa changes what the agent is told, gives it one
inspection command (`gdcheck`), and, for Codex, can replace the vendor's long base prompt with a compact one and
share the provider's prompt cache across tasks. It is registered as `--agent kappa` and runs under the benchmark's
strict confinement like the runtime it drives.

```bash
KAPPA_PROFILE=v19 uv run gamedevbench --agent kappa --model gpt-6.2-sol --effort low \
  --use-runtime-video --parallel 8 --run-name kappa_v19 run --task-list kappa/splits/all.yaml
KAPPA_PROFILE=v5-claude uv run gamedevbench --agent kappa --model claude-opus-5-5 --effort medium ...
```

## Results (all 333 tasks)

Godot 4.4.1, Linux, `strict-v1` confinement, 600-second solver limit, one attempt per task. Costs are recomputed from
token counts at list prices (Anthropic read 2026-11-29, OpenAI and Google read 2026-11-30); the runner's own Claude
cost double-counted resumed sessions and is not used. Gemini ran on Vertex AI and is priced at the Gemini API list
prices, which could not be checked against Vertex's own page.

**Cost correction, 2026-11-30.** Earlier versions of this table priced all uncached GPT input at the input rate.
From GPT-5.6 on, OpenAI bills input that is written to the prompt cache at a separate rate, 1.25 times the input
rate ($2.50 per million tokens for GPT-6.2 Sol), and Codex writes nearly all of its uncached input (99.8% where the
count was recorded). Every GPT cost below uses the write rate, which raises the old figures by about 14% (v12-lean
from $0.063 to $0.072). Pass counts are unchanged.

| System | Effort | Passed of 333 (runs) | Mean | Cost per task |
|---|---|---|---|---|
| **Kappa v8-claude + Claude Opus 5.5** | high | 281 | 84.4% | $0.21 |
| **Kappa v19 + GPT-6.2 Sol** (shared prompt cache) | low | 278, 277 | 83.3% | **$0.048** |
| **Kappa g1 + Gemini 4 Hydrogen** (Antigravity CLI, v12 text) | medium | 277, 276 | 83.0% | $0.132 |
| Kappa g1 + Gemini 4 Neon | medium | 278 | 83.5% | $0.354 |
| Kappa g1 + Gemini 4 Neon (52 tasks stopped at the time limit) | high | 273 | 82.0% | $0.599 |
| Kappa v16-key + GPT-6.2 Sol (v12 prompts, shared cache key only) | low | 277, 276 | 83.0% | $0.053 |
| Kappa v19-lt + GPT-6.2 Sol (v19 without web-search and goal tools) | low | 275, 277 | 82.9% | $0.045 |
| Kappa v16-lt + GPT-6.2 Sol (guidance in the system part, no web or goal tools) | low | 277, 275 | 82.9% | $0.038 |
| Kappa v16-sys + GPT-6.2 Sol (guidance in the system part) | low | 277 | 83.2% | $0.042 |
| Kappa v12-lean + GPT-6.2 Sol | low | 279, 278 | 83.6% | $0.072 |
| Kappa v11-lean + GPT-6.2 Sol | low | 277, 279 | 83.5% | $0.068 |
| Kappa v11-lean + GPT-6.1 Terra | low | 278 | 83.5% | price unconfirmed |
| **Kappa v11/v12-lean + GPT-6 Luna** | medium | 244, 257, 252 | 75.4% | **$0.010** |
| Kappa v11-lean + GPT-6 Luna | xhigh | 256 | 76.9% | $0.015 |
| Kappa v12-lean + Gemini 4 Hydrogen | low | 253, 253 | 76.0% | $0.072 |
| Antigravity CLI + Gemini 4 Hydrogen (control) | medium | 231 | 69.4% | $0.143 |
| Antigravity CLI + Gemini 4 Hydrogen (control) | low | 206, 198 | 60.7% | $0.067 |
| Kappa v12-lean + GPT-6 Luna | low | 203 | 61.0% | $0.005 |
| Kappa v11-lean + GPT-6 Luna | low | 189, 197 | 58.0% | $0.005 |
| Codex + GPT-6 Luna (control) | low | 134 | 40.2% | $0.006 |
| Kappa v10-lean + GPT-6.2 Sol | low | 279, 277 | 83.5% | $0.069 |
| Kappa v10-lean + GPT-6.2 Astra | low | 277 | 83.2% | $0.28 |
| Kappa v8-lean + GPT-6.2 Sol | low | 277, 279 | 83.5% | $0.071 |
| Kappa v8-lean + GPT-6.2 Sol | xhigh | 279 | 83.8% | $0.19 |
| Kappa v14-key, v14-first, v14-sys + GPT-6.2 Sol (shared cache over HTTP; see below) | low | 273; 276; 271, 273 | | $0.046; $0.047; $0.035 |
| Kappa v8-claude + Claude Opus 5.5 | medium | 277 | 83.2% | $0.19 |
| Kappa v8-claude + Claude Sonnet 5.5 | high | 273 | 82.0% | $0.088 |
| Kappa v7-claude + Claude Opus 5.5 | medium | 278 | 83.5% | $0.18 |
| Kappa v7-lean + GPT-6.2 Sol | low | 275, 275 | 82.6% | $0.074 |
| Kappa v5-claude + Claude Opus 5.5 | medium | 276 | 82.9% | $0.18 |
| Kappa v6-lean + GPT-6.2 Sol | low | 267, 274 | 81.2% | $0.077 |
| Kappa v4 + GPT-6.2 Sol | low | 272, 269 | 81.2% | $0.106 |
| Kappa v7-claude + Claude Sonnet 5.5 | high | 265 | 79.6% | $0.088 |
| Kappa v3 + GPT-6.2 Sol | xhigh | 269, 273 | 81.4% | $0.25 |
| Kappa v5-claude + Claude Sonnet 5.5 | high | 261 | 78.4% | $0.087 |
| Kappa v3 + Claude Opus 5.5 | medium | 264 | 79.3% | $0.14 |
| Kappa v1 + GPT-6.2 Sol | xhigh | 250, 250, 248 | 74.9% | $0.23 |
| Kappa v1 + GPT-6.2 Sol | low | 246, 237 | 72.5% | $0.100 |
| Codex + GPT-6.2 Sol (control) | xhigh | 228, 233 | 69.2% | $0.23 |
| Codex + GPT-6.2 Sol (control) | low | 210, 208 | 62.8% | $0.081 |
| Claude Code + Claude Opus 5.5 (control) | medium | 214 | 64.3% | $0.30 |

Published leaderboard top when this was written: 70.6% (about 235), Claude Code with Claude Opus 5.5. The reference
solutions validate 331 of 333 (0051 and 0052 fail on Linux), matching the authors' note.

- Same model and effort, Kappa against the vendor runtime: +69 tasks for GPT-6.2 Sol at low effort (v10-lean 278 vs
  209), +63 for Claude Opus 5.5 at medium (v8-claude 277 vs 214), at lower cost per task in both cases.
- Other models, harness v8-claude: Claude Fable 5.2 (high) passed 106 of the 123 tasks it completed, the same as
  Opus 5.5, Sonnet 5.5 and GPT-6.2 Sol on those tasks, at $0.46 per task; Claude Haiku 5.5 (medium) passed 122 of 161
  (about 12 points lower) at $0.008 per task. Both runs stopped when the subscription's OAuth token expired.
- Smaller models gain more from the harness: GPT-6 Luna goes from 134 (plain Codex) to about 193 at low effort and
  about 251 at medium effort (75%, about 90% of Sol's score at about 20% of v19's cost; Luna prices now read from
  OpenAI's price list). GPT-6.1 Terra matches Sol.
- `v12` adds a no-change guard (a run that changes no file is resumed once to compare every stated value; it never
  fired for Sol) and `gdcheck scene` warnings for [node] header keys the engine ignores and Control presets whose stored
  anchors or grow directions disagree (1 warning across 451 reference scenes).
- Tried and dropped: batching shell steps (v9: 21% fewer commands, same cost, -3.5 tasks); a rule that `extents`
  store half-sizes (v13: no change for Luna or Sol); a second verify pass for GPT (no gain, about 2x cost).
- Recommended: `v19` with GPT-6.2 Sol at low effort for score per dollar (83.3% at about $0.048 per task, a third
  less than `v12-lean` at the same score), or `v12-lean` with GPT-6 Luna at medium effort for the lowest cost (75% at
  about $0.010; the shared cache has not been run with Luna); `v8-claude` with Claude Opus 5.5 at high effort for the
  top score (84.4%). GPT xhigh scores the same as low on v8 (279 each).
- Effort matters little once the harness is in place: on v3, GPT xhigh beat low by about 4 tasks (271 against 266.8)
  at 2.4 times the cost, so low is the setting to use. `lean` cuts GPT cost by about 30%: v6-lean matched v4 (270.5
  each) and v7-lean beat it (275) at $0.074 against $0.106 per task.
- Repeat runs of one configuration differ by up to 7 tasks; single-run intervals are about ±4.5 points.

## Sharing the prompt cache across tasks (v14 to v19)

In `v12-lean`, 62% of the cost of a task was uncached input (about 18,000 tokens at the cache-write rate), and more
than half of that was the first request, about 9,700 tokens that are nearly the same for every task: Codex's tools,
the base prompt and the guidance. They were never cached, because Codex sends each conversation's ID as
`prompt_cache_key` and the provider keeps a separate cache per key. Replaying one captured request showed it directly:
the same prompt under another key had 0 cached tokens; under the same key, a different task had its whole shared
prefix cached.

`kappa/cache_proxy.py` is a loopback relay that the solver starts inside the sandbox and points Codex at
(`openai_base_url`). It replaces the key with a stable one (per profile, model and effort, in 4 shards chosen by
conversation), forwards everything else through the benchmark's provider proxy, and records each request's input and
cached tokens in the run header. What the runs showed:

| Profile (GPT-6.2 Sol, low) | What changed from v12-lean | Passed | Cost per task | First request cached | Commands per task |
|---|---|---|---|---|---|
| v12-lean | | 279, 278 | $0.072 | 0% | 10.5 |
| v16-key | stable cache key | 277, 276 | $0.053 | 72% | 10.0 |
| **v19** | key; guidance first with a cache breakpoint; test-scene block after the task | 278, 277 | **$0.048** | 94% | 9.9 |
| v19-lt | v19 without web-search and goal tool text | 275, 277 | $0.045 | 92% | 9.9 |
| v16-sys | key; guidance in the system part | 277 | $0.042 | 97% | 8.5 |
| v16-lt | v16-sys without web-search and goal tool text | 277, 275 | $0.038 | 97% | 8.8 |
| v14-key (HTTP) | stable key, Codex forced onto HTTP | 273 | $0.046 | 72% | 8.7 |
| v14-sys (HTTP) | guidance in the system part, HTTP | 271, 273 | $0.035 | 97% | 7.1 |

- **Keep Codex's WebSocket transport.** The first relay only spoke HTTP, so Codex fell back to HTTP POST. With
  byte-identical prompts (v14-key) the agent then ran 18% fewer commands, used half the reasoning tokens and passed
  273. The relay now carries the WebSocket and rewrites only the key inside each `response.create` message;
  v16-key behaves like the native runs (10.0 commands per task against 10.0 to 10.6).
- **The provider only caches at a few boundaries**: the end of the initial system (developer) block and the end of
  the latest message. Guidance placed at the head of the user message was not shared (v14-first: 7,070 tokens of the
  first request cached, the same as with the key alone) until the relay marked its end with an explicit breakpoint
  (`prompt_cache_breakpoint` on the content block): then a different task had 10,820 of 10,861 tokens cached.
- **Where the guidance sits changes how well it is followed.** In the system part it is fully cached, but the agent
  ran 15% fewer commands and stopped following some rules. On 19 tasks whose results had changed, run 4 times per
  arm (76 task runs each), the arms with v12's layout (guidance after the task text) passed 64, 62 and 60 (the key
  alone, ungated guidance, no web tool); guidance in the system part passed 50 and 55; guidance first with a
  breakpoint passed 63 and, without the web tool, 53. Repeat arms differ by about 4, so only the system placement is
  clearly worse overall. One task shows the mechanism: an enemy must be removed once its health reaches zero, the
  test waits one frame, and the rule "make a stated effect happen synchronously" was followed 16 times of 16 with
  v12's layout and 4 of 16 when the test-scene block came before the task or sat in the system part (the agent
  waited for the hurt animation to end). `v19` therefore puts the long, reference-like blocks first (cached) and
  keeps the short test-scene block after the task (about 520 uncached tokens); it passed that task in both runs.
- **Codex's unused tool text**: `codex debug prompt-input` does not show the hosted web-search tool (2,464 tokens)
  or the three goal tools (632 tokens), so the earlier `lean` measurement missed them; they are 42% of the 7,366-token
  static prefix on real requests. `leantools` turns both off. Once the prefix is cached this saves only about 7%, and
  `v19-lt` averaged 1.5 fewer passes than `v19` (the enemy-removal task failed in both of its runs), so it is not in
  the recommended profile. The agent searched the web in 7 to 11 of 333 tasks, in the cases read for Godot
  documentation.
- Per task, `v19` against the four v11/v12 runs: expected passes 277.5 against 278.2; no task fails in both v19 runs
  that passed in all four baseline runs. By split against the first v12 run, v19 lost 0 to 2 tasks in `dev`, 0 or 1
  in `val` and 0 in `test`.
- Not pursued: rewriting the remaining tool text in the relay (about 1,000 tokens, all cached), and a direct
  Responses API loop, which would give up Codex's tools and transport for no further saving in the shared part.
- For a product with sporadic use the default 30-minute cache lifetime matters. OpenAI lists a 12-hour lifetime at
  twice the 30-minute write price (`prompt_cache_options.ttl`); it was not tested here.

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
| `cachekey` | Codex only: start `kappa/cache_proxy.py` and send a stable `prompt_cache_key`, so tasks share the cached prefix; adds per-request cache telemetry to the run header |
| `guidefirst` + `breakpoint` | Guidance (ungated) at the head of the first message, its end marked as an explicit cache breakpoint by the relay |
| `robustuser` | Keep the `robust` block after the task text instead of in the shared part |
| `sysguide` | Codex only: guidance (ungated) appended to the base instructions file, in the system part |
| `leantools` | Codex only: no hosted web-search tool and no goal tools (3,096 tokens of every request) |
| `httponly` | Codex only: a provider entry without WebSocket support, to reproduce the v14 and v15 runs |
| `foreground` | A note to run every command in the foreground and not end a reply while one is running; in the Gemini profiles `g1` and `g1-verify` (v12 text without `lean`). It did not reduce the Antigravity CLI's timeouts |
| `visual`, `cleanup`, `time` | Render-and-look guidance, scratch files under /tmp/kappa, a stated time budget |

`gdcheck` commands: `project`, `scene` (tree, stored properties with enum and flag names, warnings first),
`scripts`, `run`, `doc`, `shot`, `exec`, `trace` (object colour, boxes, extreme points and outline polygon from image
pixels, converted to a sprite's parent space), `sheet` (sprite-sheet frame grid with empty, duplicate and mirrored
cells; with `--grid` it infers the gap of an atlas whose cells are separated, or takes `--sep`), `anim` (every animation track and key with warnings), `glsl-import` (rebuilds `.glsl` imports that headless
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

| System (GPT-6.2 Sol at low effort unless another model or effort is named) | Batch 1 (36) | Batch 2 (36) | Cost per task (batch 2) |
|---|---|---|---|
| Codex (control) | 35, 35 | 36, 33 | $0.083 |
| Codex (control), xhigh | 36 | 36 | $0.22 |
| Kappa v1 | 36 | 36, 35 | $0.10 |
| Kappa v10-lean | 36, 36 | 34, 35 | $0.071 |
| Kappa v11-lean | | 35, 36 | $0.071 |
| Kappa v12-lean | | 35, 36 | $0.074 |
| Kappa v16-key (shared cache key) | | 36, 35 | $0.054 |
| **Kappa v19** (shared cache) | | 36, 36 | **$0.050** |
| Kappa v19-lt | | 36, 34 | $0.046 |
| Antigravity CLI + Gemini 4 Hydrogen (control), low | | 34, 35 | $0.075 |
| Kappa v12-lean + Gemini 4 Hydrogen, low | | 35, 36 | $0.078 |
| Antigravity CLI + Gemini 4 Hydrogen (control), medium | | 34 | $0.162 |
| Kappa g1 + Gemini 4 Hydrogen, medium | | 35, 35 | $0.159 |
| Kappa g1 + Gemini 4 Neon, high | | 35 | $0.621 |

- On fair, fully specified tasks the plain agent already passes about 96%, so the harness adds little there beyond
  lower cost: about 11% lower with `v12-lean`, about 40% lower with `v19` (72 of 72 in two runs). Most of its
  +69-task gain on GameDevBench comes from handling what that benchmark leaves unstated and how its tests exercise
  the work.
- The held-out set caught one regression the benchmark could not: `gdcheck sheet` guessed a 64x64 grid for an 80x64
  sheet with padding, and v10-lean trusted it (task 1127, 0 of 2). v11 measures sprite spacing, allows padding, and
  labels the grid as a guess; it passes 1127 in both runs and keeps the benchmark score (278 mean).

## Gemini (Antigravity CLI on Vertex AI)

Gemini 4 Hydrogen with the harness at medium effort passes 277 and 276 of 333, level with GPT-6.2 Sol, at $0.132 per
task. All runs: Antigravity CLI (`agy`) 1.5.20, Vertex AI global endpoint, 2026-11-30. The full diagnosis is in
`../gdb-diag/reports/gemini.md`.

| Arm | Effort | Passed of 333 | Held-out (36) | Cost per task | Seconds per task |
|---|---|---|---|---|---|
| Plain `agy` (`KAPPA_PROFILE=none`) | low | 206, 198 | 34, 35 | $0.067 | 36 |
| `v12-lean` | low | 253, 253 | 35, 36 | $0.072 | 55 |
| Plain `agy` | medium | 231 | 34 | $0.143 | 84 |
| **`g1`** | medium | 277, 276 | 35, 35 | $0.132 | 96 |

- **The harness adds about 51 tasks at low effort and 46 at medium.** Low: 60 gained and 13 lost in the first paired run. Medium:
  50 gained and 4 lost, then 51 and 6 (exact McNemar p < 0.001 each).
- **Effort is what closes the gap to GPT.** At low effort Gemini reads the same guidance and uses the tools but
  applies less of it: a tree-wide group lookup the guidance warns against (10 of 11 card-drag tasks failed at least
  once), a flag value of 3 reported as "Fill", an enum written from memory. Medium effort gained 24 tasks and lost
  none against low in the first paired runs. A review pass (`g1-verify`) gained nothing on the 36-task screening split (31 of 72 with and
  without it; medium effort 59 and 61).
- **Against GPT-6.2 Sol with the same guidance** (two runs each): expected passes 276.5 against 278.5. Three tasks
  fail both Gemini runs and pass both GPT runs (0068, 0177, 0264); two go the other way (0132, 0185).
- **Cost.** At medium, 46% is uncached input and 42% output. The CLI sends about 3,000 uncached tokens with every
  request and has no setting for a cache key, a system prompt or a shorter tool list, so the Codex prefix work does
  not carry over. GPT `v19` does the same score for $0.048.
- **A tool fault found on the way**: `gdcheck sheet --grid` cut a tile atlas with 1 px separation as if it had none,
  and the agent marked the wrong columns; the plain control got those tasks right. The tool now infers the gap. GPT
  `v19` on the 22 tile tasks passes 19 and 19 with the fix, as before.
- **Timeouts**: 9 of 1,332 harness task-runs stopped at the limit, all on one image-measurement family that GPT
  also fails. The CLI moves a slow command to a background task and then waits on it; the `foreground` note in `g1`
  did not prevent this.

Models and list prices, from Google's model and pricing pages read 2026-11-30 (USD per million tokens, standard
tier; all have a 1,048,576-token context and 65,536 output tokens by default). Hydrogen, Neon and Carbon were run.

| Model | Google's description | Input | Cached input | Output | Thinking levels (default) |
|---|---|---|---|---|---|
| `gemini-4-carbon` | strongest reasoning model, for sustained agentic work | $4.00 from 2026-12-01 ($2.00 before) | $0.20 | $20.00 ($10.00 before) | low, medium, high (medium) |
| `gemini-4-argon` | efficient frontier reasoning | $4.00 from 2026-12-01 ($2.00 before) | $0.20 | $20.00 ($10.00 before) | low, medium, high (medium) |
| `gemini-4-neon` | frontier intelligence with fast task completion | $3.00 | $0.15 | $15.00 | low to xhigh (high) |
| `gemini-4-hydrogen` | everyday coding; the only Gemini 4 model with a free tier | $1.50 | $0.075 | $7.50 | low to xhigh (high) |
| `gemini-3.8-flash` | most capable Flash model | $0.75 to 2026-12-31, then $1.50 | $0.075, then $0.15 | $3.75, then $7.50 | low, medium, high (medium) |

How it runs:

- **Runtime**: `KappaSolver` picks `agy` for any model whose name starts with `gemini`: `agy --print PROMPT
  --output-format stream-json --model gemini-4-hydrogen-medium --settings {...}`. A model is named by a slug that
  carries the effort. gemini-cli (0.71.1) is still published, but its README says it is not tuned for Gemini 4.
  Settings are passed for the session only, so nothing is written to a user's configuration. A second stage resumes
  with `--conversation`. The CLI reports uncached input and cache reads separately; the solver adds them so its
  records match the other runtimes.
- **Credentials**: Vertex AI through Application Default Credentials (`AGY_ADC_AUTH=true`). Where service-account
  key files are not allowed, `kappa/vertex_token_push.sh loop` on the workstation writes a one-hour token for a
  service account that holds only `roles/aiplatform.user` to `~/.config/kappa-gdb/vertex_token.json` on the VM every
  15 minutes. The benchmark stages that file in each solver's private home, and `kappa/vertex_adc.py` serves it on
  loopback in the shape of the metadata server, the last step of the credential search. With no token file the
  runtime uses `GEMINI_API_KEY` (`modelProvider: gemini`); that path reached Google's API but was not run on a task.
- **Confinement**: a Gemini model maps to the existing `gemini-cli` entry plus `aiplatform.googleapis.com`. The CLI
  also tries `play.googleapis.com` (telemetry), `www.googleapis.com` and `raw.githubusercontent.com`; the proxy
  refuses them without effect. Inside the sandbox the runtime denies URL reads, the browser and MCP
  (`permissions.deny`). `agy` must be on the sandbox's PATH (`/usr/local/bin/agy` on the VM).
- **To run**: start the token loop, then `MODEL=gemini-4-hydrogen EFFORT=medium SPLIT=all PARALLEL=14
  kappa/run_arms.sh q1 kappa:g1@a1 kappa:none@a1`.

### Neon and Carbon (2026-12-01)

Neither larger model beats Hydrogen at medium effort by more than run-to-run variation, and both cost several times
more. All runs: profile `g1`, one run per arm, `agy` 1.5.20 on Vertex AI. Carbon is priced at its rate from
2026-12-01 ($4 input, $20 output per million tokens).

| Arm | Tasks | Time limit | Passed | Stopped at the limit | Seconds per task | Cost per task |
|---|---|---|---|---|---|---|
| Hydrogen medium (reference) | 333 | 600 s | 277, 276 | 3, 2 | 96 | $0.132 |
| Neon medium | 333 | 600 s | 278 | 9 | 236 | $0.354 |
| Neon high | 333 | 600 s | 273 | 52 | 366 | $0.599 |
| Neon high, its 52 stopped tasks again | 52 | 1,200 s | 31 (24 at 600 s) | 1 | 548 | $0.951 |
| Neon high | 36 held-out | 600 s | 35 | 5 | 389 | $0.621 |
| Carbon low | 24 random (`gscreen`) | 600 s | 20 | 12 | 467 | $0.646 |
| Carbon medium | 24 random | 600 s | 15 | 15 | 518 | $0.876 |
| Carbon high | 24 random | 600 s | 11 | 16 | 546 | $0.917 |
| Carbon high | 64 hard (`front`) | 1,800 s | 14 | 15 | 1,173 | $1.606 |

- **Neon medium equals Hydrogen medium**: 278 against 277 and 276; per task 4 gained and 3 lost, then 5 and 3. It
  costs 2.7 times as much and takes 2.5 times as long.
- **Neon high runs out of time.** 52 tasks reached the 600-second limit and 28 of them failed; 10 of its 11 losses
  against Hydrogen are such tasks. Replacing those 52 results with a run at a 1,200-second limit gives 280 of 333
  (an estimate, not a benchmark-condition score): against Hydrogen 6 gained and 3 lost, then 7 and 3. That is
  inside the 3 to 7 tasks by which repeat runs differ, at 4.8 times the cost.
- **Carbon does not fit the limit at any effort.** A reply takes 16 to 33 s on average (Hydrogen 6 s), so half to
  two thirds of tasks are cut off, and no full run was made. With an 1,800-second limit on the 64 tasks that
  Hydrogen or GPT-6.2 Sol failed at least once, Carbon high passes 14, the same count as Neon high inside 600 s
  (Hydrogen 8 and 7, GPT 10 and 9, Neon medium 11), at $1.61 per task.
- **What the larger models add**: Neon high and Carbon high both pass 0100, 0190 and 0267, which no Hydrogen `g1` or
  GPT-6.2 Sol `v12-lean` or `v19` run passed. Each has passed at least once in earlier runs of other setups (8, 2
  and 1 of 85 full runs), so they are hard tasks, not new ground.
- **Load matters for the slow models.** The two Neon full runs shared the VM with 64 agents in total. Short replies
  then took 19 s at the 90th percentile, against 10 s when 26 agents ran alone, and about 20 s per task went to
  replies that stalled. Neon high's 273 is therefore somewhat low; a quieter run would be expected between 273
  and the 280 estimate. No request was refused for rate.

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
- `kappa/splits/`: `all`, `dev`, `val`, `test`, `hard` (tasks v1 failed in at least 2 of 7 runs), and `sens` (19
  tasks whose result changed between v12 and the shared-cache profiles, for cheap repeat checks), `gsens` (36 tasks
  Gemini failed and GPT passed, for screening Gemini variants), `tiles` (22 tile tasks, for checking `gdcheck
  sheet`), `gscreen` (24 random tasks, for measuring cost and time before a full run), `front` (64 tasks that
  failed at least one of four reference runs) and `nhto` (the 52 tasks Neon high did not finish in time).
- A longer time limit is the runner's `--solver-timeout SECONDS`; `run_arms.sh` does not pass it, so those runs
  used a copy of the launcher with the option added.
- `kappa/vertex_token_push.sh loop`: keeps the Vertex AI token on the VM fresh while Gemini runs are in progress.

## Limits

- Scores after v3 are tuned on the full benchmark (see above).
- Claude runs use a Claude Max subscription; their costs are list-price estimates from token counts.
- Gemini has two runs per arm for Hydrogen only: Neon and Carbon have one run each, the medium control has one,
  and prices are taken from the Gemini API list, not from a Vertex AI bill. A Gemini run stops authenticating within an hour if the token loop stops.
- The shared prompt cache depends on undocumented Codex behaviour (its WebSocket message format and the
  `openai_base_url` setting, codex-cli 0.172.0) and on OpenAI's cache rules as documented on 2026-11-30. The relay
  falls back to passing requests through unchanged if a message does not parse, and the run header's `requests` and
  `transports` fields show whether the cache and the WebSocket are still in use.
- The 19-task `sens` split was chosen from tasks that had already changed, so its pass counts compare arms with each
  other; they do not estimate the full benchmark.
- The lean Codex prompt depends on a snapshot of the model catalog (`kappa/codex_catalog.json`, 2026-11-27); refresh it
  when the model changes.
