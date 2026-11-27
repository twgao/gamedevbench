"""Prompt blocks for the Kappa harness.

Everything here is general Godot 4.4 working practice. Nothing may mention a benchmark task,
a test, or an expected answer: the leak audit greps this file for task-specific names.
"""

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
   input action and resource. Every name and number in the task text is exact, including capitalisation.
2. Change only what the task asks. Keep existing nodes, names, files and scripts as they are unless the task
   says to change them. Do not rename, restructure, or add unrequested features.
3. Read before writing. Look at the scenes and scripts your change touches and at how they are wired together.
4. Edit the files on disk directly (.tscn, .tres, .gd, .gdshader, project.godot). In a hand-edited .tscn keep
   ext_resource and sub_resource ids consistent, and set each property on the node or resource the task names.
   Use Godot 4.4 class, property and method names; do not guess a name you have not confirmed.
5. Verify from disk, not from memory, before you finish: every script parses, every scene you touched loads,
   the node tree matches each requirement by exact name, type and parent, exported references are assigned,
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
  is none.
- Make a stated effect happen synchronously inside the callback that causes it. Do not postpone a required
  state change with call_deferred, await, a timer or a tween unless the task asks for a delay.
- Use the event or arguments passed into a callback, not only the global Input state, the real mouse
  position, window focus or wall-clock time.
- Keep existing method, signal, property and node names. Stubs and callbacks already present in the project
  are the interface the checks call: fill them in instead of replacing or renaming them.
- State must be valid as soon as the scene has entered the tree: set it up in _init or _ready, not lazily.
- When the task text can be satisfied in more than one place (a material inside the mesh or as an override
  on the node, a value in a script or stored in the scene, a setting on a resource or on the node that uses
  it), put it on the node the task names and store it in the scene; when two placements do not conflict,
  do both.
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

Run `gdcheck <command> --help` for options. Prefer these to ad-hoc engine scripts; they are faster and their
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

VERIFY_RESUME = """Before you stop, do one independent verification pass of the work you just did.

Re-read the task text below. For each concrete requirement, check the files on disk (not your memory of what
you wrote) and state pass or fail. Then fix every failure. Check in particular: exact node names, types and
parents; script and method names; property values; exported references that are still unset; resources
assigned to the wrong node; scripts that do not parse; scenes that do not load; temporary files left in the
project. If everything already passes, change nothing.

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


def build_task_prompt(instruction: str, features: set, minutes: int) -> str:
    """The first message for the solving stage."""
    text = instruction + BASE
    if "guide" in features:
        text += GUIDE
    if "robust" in features:
        text += ROBUST
    if "gdcheck" in features:
        text += GDCHECK
    if "selftest" in features and "gdcheck" in features:
        text += SELFTEST
    if "visual" in features:
        text += VISUAL_WITH_GDCHECK if "gdcheck" in features else VISUAL_PLAIN
    if "cleanup" in features:
        text += CLEAN
    if "time" in features and minutes > 0:
        text += TIME.format(minutes=minutes)
    return text
