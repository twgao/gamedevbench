"""Prompt blocks for the Kappa harness.

Everything here is general Godot 4.4 working practice. Nothing may mention a benchmark task,
a test, or an expected answer: the leak audit greps this file for task-specific names.
"""
import re

BASE = (
    "\n You must complete the full task without any further assistance."
    "\n Godot 4.4.1 is installed. Use the executable identified by `GODOT_EXEC_PATH` (or the `godot` "
    "command when it is on PATH). Always run it with a timeout (for example, `timeout 20 godot ...`) so it cannot hang."
    "\nYour current directory, /workspace, contains all task-specific files available to you. Do not search "
    "outside /workspace for other files as you will be blocked."
    "\nYou have restricted web search capabilities. You may find godot documentation for 4.4.1 at "
    "https://docs.godotengine.org/en/4.4/"
)

GUIDE = """

## How to work

After you finish, automated checks load this project from disk and compare it with the task text. They check
what the text states: node names, node types, parent/child structure, file paths, script and class names,
method and signal names, property values, groups, and which resource is assigned where. A near miss fails.

1. Requirements first. Before editing, write down every concrete requirement in the task text: each named
   node with its exact name, type and parent; each file path; each method, signal, property value, group,
   input action and resource. Every name and number in the task text is exact, including capitalisation, and a
   number given for a property is the value it stores (do not convert it to make up for the node's position).
2. Change only what the task asks. Keep existing nodes, names, files and scripts as they are unless the task
   says to change them. Do not rename, restructure, or add unrequested features. Paths are case-sensitive: if
   `gdcheck project` reports a reference that matches a file only with other capitalisation, rename that file.
   Fix whatever stops the requested behaviour from working (a broken import, an empty stub it calls). When the
   text says something happens only under a condition, input that does not meet it changes nothing: do not add
   a cancel or fallback branch.
3. Read before writing. Look at the scenes and scripts your change touches and at how they are wired together.
   A starting file that already holds what the task describes may still have a value wrong: compare every stated
   value with it, reading stored numbers by their enum or flag names (`gdcheck scene` prints them). Values the
   task does not state are not wrong: keep them.
4. Edit the files on disk directly (.tscn, .tres, .gd, .gdshader, project.godot). In a hand-edited .tscn keep
   ext_resource and sub_resource ids consistent, and set each property on the node or resource the task names.
   Use Godot 4.4 class, property and method names; do not guess a name you have not confirmed. Change existing
   files with targeted edits; do not regenerate a file whole.
5. Verify from disk, not from memory, before you finish: every script parses, every scene you touched loads,
   the node tree matches each requirement by exact name, type and parent, every exported reference reported unset
   is assigned when the project contains the matching node or resource,
   and running the project produces no new errors.
6. Go through your requirement list one last time and confirm each item against the files on disk.
"""

ROBUST = """
## Your work is exercised by a test scene

The checks instance your scenes from their own test scene: as a child of another node, not as the current
scene, and sometimes more than once in the same tree. They call your methods and callbacks directly with
values or synthetic input events, then inspect nodes and properties straight away or one frame later.

- Find other nodes relative to the node you are in: an exported reference, a %UniqueName, a walk up the
  parents or the owner, or a path relative to the scene root. Do not rely on absolute paths from /root, on
  get_tree().current_scene, or on there being a single instance. A tree-wide lookup such as
  get_first_node_in_group or get_nodes_in_group can return a node that belongs to another instance: prefer a
  matching ancestor or a node inside your own scene, and fall back to the tree-wide lookup only when there
  is none. Keeping instances independent concerns node lookups and script state: leave saved resources shared
  (no `resource_local_to_scene`, no duplicated .tres) unless the task asks.
- Make a stated effect happen synchronously inside the callback that causes it. Do not postpone a required
  state change with call_deferred, await, a timer or a tween unless the task asks for a delay.
- Use the event or arguments passed into a callback, not only the global Input state, the real mouse
  position, window focus or wall-clock time.
- Keep existing method, signal, property and node names. Stubs and callbacks already present in the project
  are the interface the checks call: fill them in instead of replacing or renaming them.
- State must be valid as soon as the scene has entered the tree: set it up in _init or _ready, not lazily. Work
  the task assigns to `_process` stays there: do not call `_process` from `_ready`.
- When the task text can be satisfied in more than one place (a material on the mesh or draw pass or in the
  node's `material_override`, a value in a script or stored in the scene, a setting on a resource or on the
  node that uses it), put it on the node the task names and store it in the scene; when two placements do not
  conflict, do both.
"""

GDCHECK = """
## gdcheck

`gdcheck` is on PATH. It inspects this project with the real engine and prints compact reports. It never
writes into the project.

- `gdcheck project`: main scene, autoloads, input actions, scenes and scripts.
- `gdcheck scene res://path.tscn`: the node tree as saved on disk with types, scripts, stored properties,
  signal connections, and warnings such as unset exported references or missing resources.
- `gdcheck scripts`: parse and compile errors in every script and shader.
- `gdcheck run [--scene res://x.tscn] [--frames N]`: runs the game without a window and reports runtime errors.
- `gdcheck doc ClassName [filter]`: exact Godot 4.4.1 properties, methods, signals and enums of a class.
- `gdcheck shot [--scene res://x.tscn] [--frames N]`: renders frames to one image under /tmp for you to view.
- `gdcheck sheet IMAGE [--grid CxR | --node res://x.tscn:Sprite]`: per-row frame indices, opaque pixels,
  empty/duplicate/mirrored cells and Rect2 regions of a sprite sheet, plus a labelled grid image to view.
- `gdcheck anim res://x.tscn[:AnimationPlayer] [ANIM] [--at T1,T2]`: every animation's length, loop, step,
  tracks, keys and frames, flagging broken paths, late keys and bad frame indices.

Read gdcheck output whole; it is already compact (narrow it with --path, not head/tail/grep). It sets its own
time limits, so do not wrap it in `timeout`. Run
`gdcheck <command> --help` for options. Prefer these to ad-hoc engine scripts; they are faster and their
output is shorter.
"""

SELFTEST = """
## Test your work the way the checks will

Before you finish, write a throwaway check script at /tmp/kappa/check.gd and run it with
`gdcheck exec /tmp/kappa/check.gd`. It runs against a private copy of the project, so res:// paths and autoloads
work and nothing is left behind. The script extends SceneTree, does its work in `_initialize()`, prints one line
per check starting with OK or FAIL, and calls `quit()` at the end. Make it do what an automated check would do,
using only what the task text states:
- load each scene you changed and add it as a child of a plain Node; when a scene could be instanced more than
  once, add two copies and confirm that each copy only affects itself;
- wait two frames (`await process_frame`), then look nodes up by the exact names and paths in the task text and
  compare the stated types, property values, groups and assigned resources;
- call the methods and callbacks the task names directly, with synthetic input events or plain arguments, and
  check each stated outcome immediately afterwards and again one frame later.
Fix what fails and rerun until every line is OK. Skip this only when the task changes nothing that can be loaded
or called.
"""

CRAFT = """
## Godot conventions that checks rely on

- Input actions written by hand in project.godot: store a key the way the Input Map editor does, an InputEventKey
  with `physical_keycode` set to the key (set `keycode` to the same key too if unsure). Never only `keycode`.
- Signal handlers: Godot's default handler name is `_on_<signal>` when a node connects its own signal and
  `_on_<node_name_in_snake_case>_<signal>` otherwise. If an existing stub for that signal has a different name
  (for example one named after a node type such as `area_2d` rather than the node's actual name), keep the stub and also add a method with the
  default name that does the work. Connect the signal once, to one of them.
- Setters and getters: write `var power := 1.0: set = set_power` with a named `func set_power(value)`, not an inline
  `set(value):` block, so callers can find the method; update any value derived from the property inside it.
- Per-second quantities (gravity, acceleration, speed, damping) are applied scaled by delta, as in
  `velocity.y += gravity * delta`, even when the text says "each frame", unless it explicitly says per frame.
- Spring, damper or physics-driven effects (shake, recoil, knockback, bounce): start them by changing the
  simulated velocity (an impulse) and let the per-frame integration move the node; do not jump the position.
- A tween or fade that precedes removal or a state change, with no duration given, lasts 0.1 s or less and ends
  in that state (for example `queue_free()` when the tween finishes). Checks wait only a fraction of a second.
  Frame-by-frame sprite animations instead keep the frame rate or step of the project's existing animations.
- A new animation of the same kind as an existing one copies that animation's tracks, key pattern and step (a
  property switched on at 0 stays on until the end); do not invent wind-up or active windows unless asked.
- Code that may be read as text: when the task quotes a statement or call (`visible = false`, `set_x(true)`),
  write it in that form, once per stated case (an if/else, not `x = condition`); when its verb names a GDScript
  built-in (snap, wrap, clamp, lerp, move toward), call the built-in (`snappedf`, `wrapf`, ...) rather than a
  formula; plain double-quoted strings ("name"), not `&"name"`; dictionary keys reuse existing variable names.
- Data the editor normally generates (baked navigation polygons, TileSet terrain peering bits, collision or
  occluder polygons) is produced through the engine, not typed by hand: in a short `extends SceneTree` script
  load the resource, build it with the engine API (for navigation: `NavigationPolygon.add_outline()`, then
  `NavigationServer2D.bake_from_source_geometry_data()` with `agent_radius = 0`), save with ResourceSaver, and
  diff the file. Hand-written arrays can hold the right points in a different order. Ask the engine which terrain
  peering bits are valid for the tile shape (`TileData.is_valid_terrain_peering_bit`): isometric and half-offset
  grids have different corner and side sets from a square grid. Every tile of a terrain set gets its centre
  `terrain`, plain fill tiles included; keep a `terrain` the file already stores on a tile. Assigning
  `terrain_set` in a script resets `terrain` and the peering bits, so set it first.
- TileSet geometry is measured from the art: a diamond means Isometric; a parallelogram, or rows shifted by
  half a cell, means Half-Offset Square. `tile_size` is the step between neighbouring cells, often smaller than
  the texture region. Judge a candidate by zooming into a render and checking that neighbours meet without gaps
  or overlaps. When classifying tiles by what they show, look at every tile, including transition tiles.
- A Control layout preset means everything the editor stores for it: `anchors_preset`, the four anchors,
  offsets, and the grow direction, which follows the anchors on each axis (both 0: 1, both 1: 0, both 0.5 or
  spanning 0 to 1: 2). When a
  task names a preset, make all of these match even if some are already present; `set_anchors_preset()` in a
  script does not set the grow direction.
- Collision shapes and volumes are sized with their own `size`/`radius`/`extents`, with the node's scale left at 1.
- In a .tscn, `Transform3D(...)` lists the basis row by row (x.x, y.x, z.x, x.y, ...); axis vectors given in a
  task are its columns, so write them transposed and compare with the `x= y= z=` that `gdcheck scene` prints.
- A HUD or in-game UI scene instanced into a game scene has a CanvasLayer root with its Controls under it.
- A canvas_item shader that post-processes the screen (samples `hint_screen_texture`) declares `render_mode unshaded;`.
- A mode named by a plain word ("billboard", "additive") is the enum value labelled with that word, not a
  specialised variant. A node the task identifies only by its type keeps the editor's default name, the type
  name. A colour named in words keeps channels in 0 to 1 ("brighter" means more vivid, not HDR).
  Godot's forward vector is `-global_transform.basis.z`.
- A MarginContainer's margins are its theme constants (`theme_override_constants/margin_left` etc.), not offsets.
- Mouse wheel up increases a zoom value, as with Camera2D.
- In a hand-built VisualShader, feed specified values through Constant or Parameter nodes connected to the
  ports, not per-port defaults, and confirm with the generated `shader.code`.
"""

TRACE = """
## Shapes and colours taken from images

When you outline, cover, mark or tint something visible in a texture, measure it from the pixels instead of by
eye: `gdcheck trace --node res://scene.tscn:Path/To/Sprite2D --at X,Y` (X,Y in image pixels) prints the
object's colour, boxes, extreme points and outline polygon, already converted into the sprite's parent space,
plus an overlay image to check. Look at the overlay. The defaults already place the edge on the visible silhouette: keep `--edge` and
`--max-error` at their defaults unless the overlay clearly misses part of the object, and then rerun from a
point inside the missed part instead. Use the printed position and polygon as they are; do not replace them
with an idealised shape or hand-picked points.
- The edge of an object is the outer edge of its silhouette, including its outline, rim and anti-aliased
  border, out to where pixels match the background. Do not stop at the fill colour and do not pad beyond the
  rim: one pixel inward on a 30 px object costs about 12% overlap.
- Put a Polygon2D's `position` at the shape's centre with vertices relative to it.
- A tint, highlight or marker with no colour given uses the object's own hue (the sampled mean colour) and
  becomes translucent through alpha, not by lightening toward white.
- "The tip" or "the end" of a part is its outermost visible pixel, including faint thin parts.
"""

CLAUDE_EXTRA = """
## Before you finish

Do not guess an enum or flag number: confirm it with `gdcheck doc` or the labels `gdcheck scene` prints. Work
through the task fully; there is time to check each requirement against the files and fix what fails.
"""

VISUAL_WITH_GDCHECK = """
When the task changes how something looks or moves (sprites, animation, shaders, materials, particles, UI
layout, cameras, lighting), render it with `gdcheck shot` and look at the image before you finish.
"""

VISUAL_PLAIN = """
You are a visual agent and can use images and videos to understand the state of the game.
- You can run the game and get an image with `timeout 60s godot --path . --quit-after 1 --write-movie /tmp/kappa/output.png`.
- You can save a short movie with `timeout 60s godot --path . --quit-after 60 --write-movie /tmp/kappa/output.avi` (60 frames).
- Always make sure Godot exits after running.
- Use the images to verify that visual changes worked as expected.
"""

CLEAN = """
## Leave the project clean

Everything left in /workspace is graded. Put scratch files, helper scripts, rendered images, movies and logs
in /tmp/kappa, never in the project. Remove any temporary file you created in the project, and do not leave
debugging prints or helper nodes the task did not ask for.
"""

TIME = """
## Time

You have about {minutes} minutes in total, and you are stopped without warning when they run out. Do the
required work first, verify it, and finish. Do not spend time on unrequested polish.
"""

# For runtimes that can move a command to a background task (the Antigravity CLI does this with slow commands).
FOREGROUND = """
## Running commands

Run every command in the foreground and wait for it to finish. Give a slow command (a render, a game run) a
wait long enough to cover it. Do not leave a command running as a background task, and do not end your reply
while a command is still running or while you are waiting for its output.
"""

VERIFY_RESUME = """Before you stop, do one independent verification pass of the work you just did.

Re-read the task text below. Write each concrete requirement as one line with PASS or FAIL and the file line
or gdcheck line that proves it, checking the files on disk, not your memory of what you wrote. Run `gdcheck
scene` on every scene you changed and `gdcheck scripts`, and read the whole output, including WARNINGS and enum
labels. Run any check you skipped. Fix every FAIL. If everything already passes, change nothing.

Task text:
{instruction}
"""

NOCHANGE_RESUME = """You finished without changing any file in the project. Starting projects often already hold most of what
the task describes, with one value wrong or missing. Go through every name, type, number, enum or flag setting,
signal connection and resource assignment the task states and compare each with the files on disk, using `gdcheck
scene` (it prints enum and flag names). Fix every difference. If after checking everything truly matches, change
nothing.

Task text:
{instruction}
"""

VERIFY_FRESH = """Another engineer has just changed the Godot 4.4.1 project in the current directory to
implement the task below. Review their work and fix what is wrong or missing.

For each concrete requirement in the task text, check the files on disk and decide pass or fail: exact node
names, types and parents; file paths; script, method and signal names; property values; exported references
that are still unset; resources assigned to the wrong node. Confirm that every script parses, every touched
scene loads, and running the project produces no new errors. Fix every failure with the smallest change that
satisfies the task text. Do not rewrite or restructure work that already satisfies it, and remove temporary
files left in the project. If everything already passes, change nothing.

Task text:
{instruction}
"""


# With the `gate` switch, a topic-specific CRAFT bullet (matched by its first words) or the TRACE block is sent only
# when the task text matches its pattern; every other bullet is always sent.
_GATES = [
    ("Input actions written", r"input|action|key|press|control"),
    ("Per-second quantities", r"gravity|speed|velocity|accel|physics|move|jump|friction|damp|fall"),
    ("Spring, damper", r"shake|recoil|knockback|bounce|spring|impulse|juice"),
    ("A tween or fade", r"tween|fade|anim|frame|sprite|remov|queue_free|destroy|disappear|free"),
    ("A new animation", r"anim|attack|frame|sprite|kick|punch|strike"),
    ("Data the editor", r"tile|navigation|nav|terrain|occluder|polygon"),
    ("TileSet geometry", r"tile"),
    ("A Control layout", r"preset|anchor|control|container|\bui\b|hud|panel|label|button|dialog|menu|margin|rect"),
    ("Collision shapes", r"collision|shape|area|hitbox|hurtbox|volume|particle|attractor|body"),
    ("In a .tscn, `Transform3D", r"3d|transform|basis|rotat|orient|camera|mesh"),
    ("A HUD or in-game", r"hud|\bui\b|canvaslayer|interface|health|score|label|overlay"),
    ("A canvas_item shader", r"shader|screen|post|crt|filter|effect"),
    ("A MarginContainer", r"margin|padding|container"),
    ("Mouse wheel up", r"zoom|wheel|minimap|scroll"),
    ("In a hand-built VisualShader", r"visual ?shader|shader graph|visualshader"),
]
_TRACE_GATE = r"highlight|\bcover|outline|silhouette|\btint|marker|\btips?\b|polygon|visually aligned|align(ed)? with the"


def _gated_craft(instruction: str) -> str:
    text = instruction.lower()
    head, *bullets = CRAFT.split("\n- ")
    kept = []
    for bullet in bullets:
        rule = next((rx for start, rx in _GATES if bullet.startswith(start)), None)
        if rule is None or re.search(rule, text):
            kept.append(bullet)
    return "\n- ".join([head] + kept) + ("" if kept and kept[-1].endswith("\n") else "\n")


SHARED_HEAD = """# Working on this Godot project

The task is the last section of this message, under "The task". Everything before it is how to work here.
"""

SHARED_HEAD_RECAP = """# Working on this Godot project

The task is near the end of this message, under "The task". The sections before it and the section after it are
how to work here.
"""

TASK_HEADING = "\n## The task\n\n"   # ends the shared part of a `guidefirst` message; the task text follows it

SHARED_SYSTEM_HEAD = """

# Working on this Godot project

The user's message is the task text. Everything below is how to work here.
"""


def build_guidance(instruction: str, features: set, minutes: int) -> str:
    """Every block that follows the task text. With no `gate` switch it does not depend on the task."""
    text = BASE
    if "guide" in features:
        text += GUIDE
    if "robust" in features and "robustuser" not in features:
        text += ROBUST
    if "gdcheck" in features:
        text += GDCHECK
    gate = "gate" in features
    if "craft" in features:
        text += _gated_craft(instruction) if gate else CRAFT
    if "trace" in features and "gdcheck" in features and (not gate or re.search(_TRACE_GATE, instruction.lower())):
        text += TRACE
    if "selftest" in features and "gdcheck" in features:
        text += SELFTEST
    if "visual" in features:
        text += VISUAL_WITH_GDCHECK if "gdcheck" in features else VISUAL_PLAIN
    if "cnative" in features:
        text += CLAUDE_EXTRA
    if "cleanup" in features:
        text += CLEAN
    if "foreground" in features:
        text += FOREGROUND
    if "time" in features and minutes > 0:
        text += TIME.format(minutes=minutes)
    return text


def shared_guidance(features: set, minutes: int) -> str:
    """The task-independent guidance, byte-identical for every task of a run so a provider can cache it once."""
    return build_guidance("", features - {"gate"}, minutes)


def build_task_prompt(instruction: str, features: set, minutes: int) -> str:
    """The first message for the solving stage.

    Default: the task text, then the guidance. `guidefirst`: the guidance, then the task text; the provider shares
    it across tasks only when the relay marks its end as a cache breakpoint (`breakpoint`). `sysguide`: the task text
    only; the runtime puts the guidance in the system part, which every task shares (see `shared_guidance`), but
    where its rules were followed less often.
    """
    if "sysguide" in features:
        # `robustuser`: the test-scene block follows the task text. Placed before the task or in the system part its
        # rules were followed less often (an effect postponed to the end of an animation, a material set in one
        # place only).
        return instruction + ("\n" + ROBUST if {"robust", "robustuser"} <= features else "")
    if "guidefirst" in features:
        if {"robust", "robustuser"} <= features:
            return SHARED_HEAD_RECAP + shared_guidance(features, minutes) + TASK_HEADING + instruction + "\n" + ROBUST
        return SHARED_HEAD + shared_guidance(features, minutes) + TASK_HEADING + instruction
    return instruction + build_guidance(instruction, features, minutes)
