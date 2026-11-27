#!/usr/bin/env python3
"""vjudge: a separate visual judge for a Godot project that an agent has edited.

Given a project directory and the task text, it
  1. renders the main scene, the scene files the task text names and any scenes the caller adds
     (at most MAX_RENDERS in all) with `gdcheck shot`,
  2. collects a compact `gdcheck scene` report for the same scenes,
  3. asks a fresh `codex exec` session, which sees only those images and reports, for a verdict.

The main scene is rendered as the game shows it. Any other scene is opened through a small framing scene,
written into a private copy of the project, that adds a camera when the scene has none (2D: centred and
scaled; 3D: looking at the meshes, with a light if there is none); otherwise most sub-scenes render clipped
at a corner or blank. A scene that moves is sent as a contact sheet plus its last frame at full size.

The judge session runs in a scratch directory that holds nothing but copies of the images, with a
read-only sandbox, a fixed model and a JSON schema for its answer; every copy of the project is deleted
before it starts, and `tool_events` counts anything it did besides answering. The project is only read.
Everything is written under `scratch` (default $KAPPA_SCRATCH or /tmp/kappa), so it works where only /tmp
is writable.

The prompt is general. It may not mention a benchmark task, a test or an expected answer; the task
text reaches the judge at run time, as it reaches the solving agent.

Result of judge():
  verdict   "pass" | "fail" | "unsure"
  findings  [{requirement, observation, visible_in_frames, severity}]
            severity is "ok", "minor", "major" or "unsure"
  plus scenes, missing_scenes, seconds, tokens, cost_usd, model, effort, error

How far a verdict can be trusted was measured against known outcomes with kappa/vjudge/calibrate.py; the
judgments and the tables of counts are in kappa/vjudge/results/. In short: the judge notices work that was
not done, and that is all it can be relied on for. Use actionable() rather than the bare verdict.

Command line:
  python -m gamedevbench.kappa.vjudge PROJECT_DIR --instruction-file task.txt [--effort low] [--keep-images DIR]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Iterable, Optional, Sequence

GDCHECK = Path(__file__).resolve().parent / "bin" / "gdcheck"
DEFAULT_MODEL = "gpt-6.2-sol"
DEFAULT_EFFORT = "medium"
MAX_RENDERS = 3
DEFAULT_FRAMES = 120            # 2 s of game time at 60 fps
DEFAULT_COUNT = 4               # frames in a contact sheet
REPORT_CHARS = 5000             # per scene report
RENDER_TIMEOUT = 240.0          # per gdcheck call
JUDGE_TIMEOUT = 420.0           # per model session
# Files that belong to the grader, not to the game. They are never copied, rendered or reported.
DEFAULT_EXCLUDE = ("test.tscn", "test.gd", "test.gd.uid")
# Dollars per million tokens (input, cached input, output); used only for the cost estimate.
PRICES = {
    "gpt-6.2-astra": (8.00, 0.40, 40.00),
    "gpt-6.2-sol": (2.00, 0.10, 10.00),
    "gpt-6.1-sol": (2.00, 0.10, 10.00),
    "gpt-6-astra": (10.00, 1.00, 50.00),
}
# The judge needs no tools beyond reading its prompt; these are the optional ones the solver also turns off.
DISABLED_FEATURES = (
    "apps", "browser_use", "browser_use_external", "browser_use_full_cdp_access", "computer_use",
    "enable_mcp_apps", "image_generation", "in_app_browser", "memories", "plugins", "remote_plugin",
    "standalone_web_search",
)
VERDICTS = ("pass", "fail", "unsure")
SEVERITIES = ("ok", "minor", "major", "unsure")
# A `fail` is worth acting on only when it carries at least this many "major" findings; see actionable().
ACT_MIN_MAJOR = 4

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["findings", "verdict"],
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["requirement", "observation", "visible_in_frames", "severity"],
                "properties": {
                    "requirement": {"type": "string"},
                    "observation": {"type": "string"},
                    "visible_in_frames": {"type": "boolean"},
                    "severity": {"type": "string", "enum": list(SEVERITIES)},
                },
            },
        },
        "verdict": {"type": "string", "enum": list(VERDICTS)},
    },
}

PROMPT_HEAD = """You are the visual judge of a change to a Godot 4 project. Someone was given the task below and \
edited the project. You have not seen their work, and you cannot open the project or run anything. Your whole \
evidence is the images attached to this message and the reports printed below. Do not run commands and do not \
look for files: the working directory holds only copies of the attached images.

# Task that was given

<<<
{instruction}
>>>

# Evidence

## Rendered frames

{frames}

The main scene is shown as the game shows it; without a camera a 2D object placed at the origin sits in the \
top-left corner of the window, partly outside it, and that alone is not a defect. Every other scene was opened on \
its own, without the rest of the game. Where an image is marked "framed", the scene has no camera of its own \
and one was added: in 2D it centres the visible content and scales it to fill about half the window; in 3D it \
looks at the meshes from above and to one side, with a light added when the scene has none. In a framed image, \
position on screen, apparent size, viewpoint and added light say nothing about the scene. A 3D scene that has no \
camera and was not framed renders as one flat colour, and that is not a defect either. Nothing was pressed or \
clicked during a render.

Lines marked "render log" are engine messages from that render. The render machine draws in software: some \
shaders and effects cannot be compiled or shown there, and some messages were in the project before the work.

## Scene reports

Each report is the scene as saved on disk: node name (type), script, instanced scene file, groups, the property \
values stored in the scene file, and signal connections. A property that is not listed keeps its engine default. \
"[+N nodes not shown]", "folded" and "cut" mean the report was shortened: a node that is not shown is not a \
missing node.

{reports}
"""

PROMPT_RULES = """
# How to judge

1. Split the task into its concrete requirements: each node with its name, type and parent, each file, each \
property value, each resource, each thing that should be seen, each behaviour.
2. Write one finding per requirement:
   - requirement: the requirement in a few words, keeping the names and numbers of the task text.
   - observation: what the evidence shows, naming the image and frame or the report line you rely on; or why \
the evidence cannot show it.
   - visible_in_frames: true only when the observation is something you see in the attached images. false when \
it rests on a report alone, or when it cannot be observed.
   - severity:
     "ok"     the evidence shows the requirement is met.
     "major"  the evidence shows the requirement is not met.
     "minor"  the evidence shows a small deviation that very likely still satisfies the task (an approximate \
value where the task says roughly, a cosmetic difference the task does not rule out).
     "unsure" the evidence cannot show whether the requirement is met.
3. Verdict:
   - "fail"   at least one finding is "major".
   - "pass"   no finding is "major" or "unsure": the evidence shows every requirement met.
   - "unsure" no finding is "major", but at least one is "unsure".

Rules:
- Judge from this evidence only. Do not assume the work was done, and do not assume it was not.
- Missing evidence is "unsure", never "major". A requirement is "major" only when the evidence positively \
contradicts it: a report lists the parent's children and the required node is not among them, a stored value \
differs from the required one, a required scene file does not exist, a frame shows something other than what \
is required.
- A "major" finding must rest on something the evidence shows directly. Reasoning that needs a value the \
evidence does not show (the inside of a script, a resource or an animation that is only named) ends in "unsure".
- A render-log error is "major" only when it names a file or node the task asked to create or change. Any \
other render-log error is "unsure", and so is anything missing from a frame that such an error could explain.
- Frames cannot show script logic, reactions to input, signals being emitted, timing beyond the rendered span, \
physics, or anything hidden, off-screen or inside a file that is not reported. Such requirements are "unsure" \
unless a report settles them.
- One still frame does not show motion. Compare the frames of a contact sheet before you say that something \
moves, animates or stays still.
- Exact names, types, paths and values matter, including capitalisation, where the task states them. Where the \
task leaves a choice open, any reasonable choice is "ok".
- Do not report a problem with something the task did not ask for, unless it breaks something the task did \
ask for.
- Report every requirement, also the ones that are "ok", and keep each observation to one or two sentences.

Answer with the JSON object only.
"""

MAIN_ROLE = "the project's main scene"
SCENE_RE = re.compile(r"(?:res://)?[A-Za-z0-9_][A-Za-z0-9_\-./ ]*?\.tscn\b")
SKIP_DIRS = {".godot", ".git"}


# --------------------------------------------------------------------------- scenes

def project_scenes(project: Path) -> list:
    """Every .tscn in the project as a path relative to the project, sorted."""
    found = []
    for top, dirs, names in os.walk(project):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            if name.lower().endswith(".tscn"):
                found.append(os.path.relpath(os.path.join(top, name), project).replace(os.sep, "/"))
    return found


def _excluded(rel: str, exclude: Sequence[str]) -> bool:
    name = rel.rsplit("/", 1)[-1].lower()
    return any(name == item.lower() or rel.lower() == item.lower() for item in exclude)


def named_scenes(instruction: str, project: Path, exclude: Sequence[str] = DEFAULT_EXCLUDE) -> tuple:
    """Scene files the task text names: (those found in the project as res:// paths, those that do not exist).

    A name is matched to the project by its path, else by a path that ends with it, else by a unique file
    name, each first exactly and then ignoring case.
    """
    scenes = project_scenes(project)
    found, missing = [], []
    for raw in SCENE_RE.findall(instruction):
        # The pattern allows spaces inside a path; keep only the last word run that ends in .tscn.
        words = raw.strip().split(" ")
        candidates = [" ".join(words[i:]) for i in range(len(words))]
        match = None
        for cand in candidates:
            rel = cand[6:] if cand.startswith("res://") else cand
            rel = rel.lstrip("./")
            if not rel:
                continue
            for fold in (lambda s: s, str.lower):
                exact = [s for s in scenes if fold(s) == fold(rel)]
                tail = [s for s in scenes if fold(s).endswith("/" + fold(rel))]
                base = [s for s in scenes if fold(s.rsplit("/", 1)[-1]) == fold(rel.rsplit("/", 1)[-1])]
                pick = exact or (tail if len(tail) == 1 else []) or (base if len(base) == 1 else [])
                if pick:
                    match = pick[0]
                    break
            if match:
                break
        shortest = candidates[-1]
        shortest = shortest[6:] if shortest.startswith("res://") else shortest
        if match:
            if not _excluded(match, exclude) and "res://" + match not in found:
                found.append("res://" + match)
        elif not _excluded(shortest, exclude) and shortest not in missing:
            missing.append(shortest)
    return found, missing


def _to_res(scene: str, project: Path) -> Optional[str]:
    rel = scene[6:] if scene.startswith("res://") else scene
    rel = rel.lstrip("./")
    return "res://" + rel if (project / rel).is_file() else None


# --------------------------------------------------------------------------- gdcheck

def _run(command: list, env: dict, cwd: str, timeout: float, stdin: Optional[str] = None) -> tuple:
    """Run in its own process group so a time limit also stops the engines or tools it started."""
    process = subprocess.Popen(command, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=cwd,
                               start_new_session=True)
    try:
        out, err = process.communicate(stdin, timeout=timeout)
        return process.returncode, out, err, False
    except subprocess.TimeoutExpired:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                break
            try:
                process.wait(timeout=5)
                break
            except subprocess.TimeoutExpired:
                continue
        out, err = process.communicate()
        return -1, out or "", err or "", True


def _gdcheck(args: list, project: Path, env: dict, timeout: float, display: bool = False) -> tuple:
    command = [sys.executable, str(GDCHECK)] + args[:1] + ["-C", str(project), "--timeout", str(int(timeout))] + args[1:]
    if display and not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")) and sys.platform.startswith("linux"):
        wrapper = shutil.which("xvfb-run")
        if wrapper:
            command = [wrapper, "-a"] + command
    return _run(command, env, "/", timeout * 2 + 60)


def _parse_shot(text: str) -> dict:
    info = {"scene": None, "sheet": None, "layout": "", "span": "", "identical": False, "notes": [], "frames": [],
            "framed": ""}
    section = ""
    for line in text.splitlines():
        stripped = line.strip()
        flat, solid = re.search(r"VJUDGE framed zoom=([\d.]+)", line), re.search(r"VJUDGE framed3d light=(\w+)", line)
        if flat:
            info["framed"] = "framed (content centred, drawn at %gx its size)" % float(flat.group(1))
            continue
        if solid:
            info["framed"] = "framed in 3D (camera added%s)" % (" and a light added" if solid.group(1) == "added" else "")
            continue
        head = re.match(r"SHOT (\S+): (\d+) frames rendered at (\d+) fps \(([\d.]+) s of game time\), frame size (\d+x\d+)", line)
        if head:
            info["scene"] = head.group(1)
            info["span"] = "%s s of game time at %s fps, window %s" % (head.group(4), head.group(3), head.group(5))
        elif line.startswith("contact sheet: /"):
            info["sheet"] = line.split(": ", 1)[1].strip()
        elif re.match(r"\d+ x \d+ grid", stripped):
            info["layout"] = stripped
        elif line.startswith("note: all ") and "identical" in line:
            info["identical"] = True
        elif re.match(r"frame \d+:", stripped):
            found = re.match(r"frame (\d+): (.*?)\s+(/\S+\.png)$", stripped)
            if found:
                info["frames"].append((int(found.group(1)), found.group(3)))
                if "<--" in found.group(2):
                    info["notes"].append("frame %s %s" % (found.group(1), found.group(2).split("<--", 1)[1].strip()))
        elif line.startswith(("PROBLEMS", "ENGINE", "GAME")):
            section = line.split(" (")[0]
            if not line.startswith("ENGINE WARNINGS"):
                info["notes"].append(line.strip())
        elif stripped.startswith("- ") and section and section != "ENGINE WARNINGS":
            info["notes"].append(re.sub(r"/\S*/gdcheck/p-[0-9a-f]+/project/", "res://", stripped)[:300])
        elif line.startswith(("note:", "PROBLEM:")):
            info["notes"].append(line.strip()[:300])
    return info


def render(project: Path, scene: Optional[str], env: dict, frames: int, count: int, timeout: float) -> dict:
    """One `gdcheck shot` of a res:// scene. Returns {scene, image, caption, detail, notes, error, framed}.

    A scene that moves gets a contact sheet plus `detail`, its last sampled frame at full size, because small
    things (particles, text) vanish when four frames share one image. A scene that does not move gets one frame.
    """
    args = ["shot", "--max-chars", "20000", "--frames", str(frames), "--count", str(count), "--scene", scene]
    code, out, err, timed_out = _gdcheck(args, project, env, timeout, display=True)
    info = _parse_shot(out)
    result = {"scene": scene, "image": None, "caption": "", "detail": None, "notes": info["notes"][:14], "error": "",
              "framed": info["framed"]}
    if code == 2 or timed_out or not (info["sheet"] or info["frames"]):
        result["error"] = ("render timed out" if timed_out else (err.strip() or out.strip() or "no frames"))[-400:]
        return result
    image, caption = info["sheet"], "contact sheet, %s, from %s" % (info["layout"], info["span"])
    if info["identical"]:
        # Nothing moves: one frame at full size is easier to read than four small copies.
        code2, out2, _err2, _ = _gdcheck(["shot", "--frames", "30", "--count", "1", "--scene", scene], project, env,
                                         timeout, display=True)
        single = _parse_shot(out2)
        if code2 != 2 and single["sheet"]:
            image = single["sheet"]
            caption = ("one frame; all %d frames sampled over %s were identical, so nothing moved or animated"
                       % (len(info["frames"]), info["span"]))
        else:
            caption += "; all sampled frames were identical, so nothing moved or animated"
    elif image and info["frames"]:
        result["detail"] = info["frames"][-1]     # (frame number, path)
    if not image and info["frames"]:
        image, caption = info["frames"][-1][1], "one frame (frame %d) from %s" % (info["frames"][-1][0], info["span"])
    result.update(image=image, caption=caption)
    return result


def main_scene(project: Path, env: dict, timeout: float) -> Optional[str]:
    """The project's main scene as a res:// path, or None when there is none."""
    found = re.search(r'^run/main_scene\s*=\s*"([^"]*)"', (project / "project.godot").read_text(encoding="utf-8", errors="replace"), re.M)
    setting = found.group(1) if found else ""
    if setting.startswith("res://"):
        return setting if (project / setting[6:]).is_file() else None
    if not setting:
        return None
    # A uid:// reference: let gdcheck resolve it; its report names the scene it loaded.
    _code, out, _err, _ = _gdcheck(["scene", "--max-chars", "400"], project, env, timeout)
    head = re.search(r"^SCENE (res://[^\n]+?\.t?scn):", out, re.M)
    return head.group(1) if head else None


def scene_report(project: Path, scene: str, env: dict, max_chars: int, timeout: float) -> str:
    code, out, err, timed_out = _gdcheck(["scene", "--max-chars", str(max_chars), scene], project, env, timeout)
    if timed_out:
        return "(the scene report timed out)"
    text = out.strip() or err.strip() or "(no report)"
    text = re.sub(r"/\S*/gdcheck/p-[0-9a-f]+/project/", "res://", text)
    return text[: max_chars + 600]


# --------------------------------------------------------------------------- a private copy with framing scenes

FIT_SCRIPT = """extends Node
# Added by the visual judge to a private copy of the project; never part of the project itself.
# Frames a scene that is opened on its own and has no camera. 2D: centres its visible content and scales it.
# 3D: looks at its meshes from above and to the side, and adds a light when the scene has none.

func _ready() -> void:
	await get_tree().process_frame
	await get_tree().process_frame
	var subject: Node = get_child(0) if get_child_count() > 0 else null
	if subject is Node3D and not _has(subject, "Camera3D"):
		_frame_3d(subject as Node3D)
	if subject == null or not (subject is Node2D) or _has(subject, "Camera2D"):
		return
	var box: Array = []
	_collect(subject, box)
	var camera := Camera2D.new()
	camera.name = "VJudgeCamera"
	add_child(camera)
	camera.global_position = (subject as Node2D).global_position
	if box.size() > 0:
		var rect: Rect2 = box[0]
		camera.global_position = rect.get_center()
		if rect.size.x > 0.5 and rect.size.y > 0.5:
			var view: Vector2 = get_viewport().get_visible_rect().size
			var zoom: float = clampf(minf(view.x / rect.size.x, view.y / rect.size.y) * 0.5, 0.1, 8.0)
			if zoom >= 1.0:
				zoom = floorf(zoom)
			camera.zoom = Vector2(zoom, zoom)
	camera.make_current()
	push_warning("VJUDGE framed zoom=%.2f" % camera.zoom.x)


func _has(node: Node, type: String) -> bool:
	if node.is_class(type):
		return true
	for child in node.get_children():
		if _has(child, type):
			return true
	return false


func _frame_3d(subject: Node3D) -> void:
	var box: Array = []
	_collect_3d(subject, box)
	if box.is_empty():
		return                      # nothing with a surface: a camera would still show nothing
	var bounds: AABB = box[0]
	var centre: Vector3 = bounds.get_center()
	var radius: float = maxf(bounds.size.length() * 0.5, 0.05)
	var camera := Camera3D.new()
	camera.name = "VJudgeCamera"
	add_child(camera)
	var distance: float = radius / tan(deg_to_rad(camera.fov * 0.5)) * 1.25
	camera.near = maxf(distance * 0.01, 0.001)
	camera.far = distance * 4.0 + radius * 4.0
	camera.global_position = centre + Vector3(1.0, 0.8, 1.0).normalized() * distance
	camera.look_at(centre, Vector3.UP)
	camera.make_current()
	var lit: bool = _has(subject, "Light3D") or _has(subject, "WorldEnvironment")
	if not lit:
		var light := DirectionalLight3D.new()
		light.name = "VJudgeLight"
		add_child(light)
		light.rotation_degrees = Vector3(-50.0, 35.0, 0.0)
	push_warning("VJUDGE framed3d light=%s" % ("kept" if lit else "added"))


func _collect_3d(node: Node, box: Array) -> void:
	if node is Node3D and not (node as Node3D).visible:
		return
	if node is GeometryInstance3D:
		var local: AABB = (node as GeometryInstance3D).get_aabb()
		if local.size.length() > 0.0:
			var world: AABB = (node as Node3D).global_transform * local
			if box.is_empty():
				box.append(world)
			else:
				box[0] = (box[0] as AABB).merge(world)
	for child in node.get_children():
		_collect_3d(child, box)


func _add(box: Array, rect: Rect2) -> void:
	if box.is_empty():
		box.append(rect)
	else:
		box[0] = (box[0] as Rect2).merge(rect)


func _collect(node: Node, box: Array) -> void:
	if node is CanvasLayer:
		return
	if node is CanvasItem and not (node as CanvasItem).visible:
		return
	if node is Control:
		_add(box, (node as Control).get_global_rect())
	elif node is Node2D:
		var item := node as Node2D
		var local = null
		if node is Sprite2D and node.texture != null:
			local = node.get_rect()
		elif node is AnimatedSprite2D and node.sprite_frames != null and node.sprite_frames.has_animation(node.animation) \\
				and node.sprite_frames.get_frame_count(node.animation) > 0:
			var texture: Texture2D = node.sprite_frames.get_frame_texture(node.animation, mini(node.frame, node.sprite_frames.get_frame_count(node.animation) - 1))
			if texture != null:
				var size: Vector2 = texture.get_size()
				local = Rect2(node.offset - (size / 2.0 if node.centered else Vector2.ZERO), size)
		elif node is CollisionShape2D and node.shape != null:
			local = node.shape.get_rect()
		elif node is TileMapLayer and node.tile_set != null:
			var used: Rect2i = node.get_used_rect()
			if used.size != Vector2i.ZERO:
				var tile := Vector2(node.tile_set.tile_size)
				local = Rect2(Vector2(used.position) * tile, Vector2(used.size) * tile)
		elif (node is Polygon2D or node is CollisionPolygon2D) and node.polygon.size() > 0:
			var low: Vector2 = node.polygon[0]
			var high: Vector2 = node.polygon[0]
			for point in node.polygon:
				low = low.min(point)
				high = high.max(point)
			local = Rect2(low, high - low)
		if local != null:
			_add(box, item.get_global_transform() * (local as Rect2))
		else:
			_add(box, Rect2(item.global_position, Vector2.ZERO))
	for child in node.get_children():
		_collect(child, box)
"""

VIEW_SCENE = """[gd_scene load_steps=3 format=3]

[ext_resource type="Script" path="res://{script}" id="1_fit"]
[ext_resource type="PackedScene" path="{scene}" id="2_subject"]

[node name="VJudgeView" type="Node"]
script = ExtResource("1_fit")

[node name="{name}" parent="." instance=ExtResource("2_subject")]
"""
FIT_NAME = "vjudge_fit.gd"


def make_view(project: Path, work: Path, exclude: Sequence[str]) -> Path:
    """A private copy of the project without engine caches and grader files. Framing scenes are added to it."""
    view = work / "view"
    lowered = {item.lower() for item in exclude}

    def ignore(directory, names):
        skipped = {name for name in names if name.lower() in lowered}
        if Path(directory) == project:
            skipped |= {name for name in names if name in SKIP_DIRS}
        return skipped

    shutil.copytree(project, view, ignore=ignore, ignore_dangling_symlinks=True)
    (view / FIT_NAME).write_text(FIT_SCRIPT, encoding="utf-8")
    return view


def framing_scene(view: Path, scene: str, index: int) -> Optional[str]:
    """Write a scene that instances `scene` under the framing script. Returns its res:// path."""
    try:
        text = (view / scene[6:]).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    root = re.search(r'^\[node name="((?:[^"\\]|\\.)*)"', text, re.M)
    name = "vjudge_view_%d.tscn" % index
    escaped = scene.replace("\\", "\\\\").replace('"', '\\"')
    (view / name).write_text(VIEW_SCENE.format(script=FIT_NAME, scene=escaped, name=root.group(1) if root else "Subject"),
                             encoding="utf-8")
    return "res://" + name


# --------------------------------------------------------------------------- evidence and prompt

def collect_evidence(project_dir, instruction: str, *, work: Path, extra_scenes: Iterable[str] = (),
                     exclude: Sequence[str] = DEFAULT_EXCLUDE, max_renders: int = MAX_RENDERS,
                     frames: int = DEFAULT_FRAMES, count: int = DEFAULT_COUNT, report_chars: int = REPORT_CHARS,
                     render_timeout: float = RENDER_TIMEOUT, env: Optional[dict] = None) -> dict:
    """Render and report. Returns {scenes: [{scene, role, image, caption, notes, error, report}], missing_scenes}."""
    project = Path(project_dir).resolve()
    if not (project / "project.godot").is_file():
        raise ValueError("no project.godot in %s" % project)
    gd_env = dict(env if env is not None else os.environ)
    gd_env["KAPPA_SCRATCH"] = str(work / "gd")   # private to this call: shots of two calls can never mix
    named, missing = named_scenes(instruction, project, exclude)
    try:
        view = make_view(project, work, exclude)
    except OSError:
        view = None                               # fall back to the project itself, without framing
    extra = []
    for item in extra_scenes:
        res = _to_res(item, project)
        if res and not _excluded(res[6:], exclude):
            extra.append(res)

    scenes = []
    first = main_scene(project, gd_env, render_timeout)
    wanted = [(MAIN_ROLE, [first] if first and not _excluded(first[6:], exclude) else []),
              ("named in the task", named), ("another scene of the project", extra)]
    for role, group in wanted:
        for scene in group:
            if len(scenes) >= max_renders:
                break
            if any(entry["scene"] == scene for entry in scenes):
                continue
            # The main scene is shown as the game shows it; any other scene goes through a framing scene.
            shown = framing_scene(view, scene, len(scenes)) if view is not None and role != MAIN_ROLE else None
            entry = render(view or project, shown or scene, gd_env, frames, count, render_timeout)
            entry["scene"], entry["role"] = scene, role
            entry["notes"] = [re.sub(r"(res://)?vjudge_(view_\d+\.tscn|fit\.gd)", "(the judge's framing scene)", note)
                              for note in entry["notes"]]
            scenes.append(entry)
    for entry in scenes:
        entry["report"] = scene_report(view or project, entry["scene"], gd_env, report_chars, render_timeout)
    return {"scenes": scenes, "missing_scenes": missing}


def build_prompt(instruction: str, evidence: dict) -> tuple:
    """Returns (prompt text, image paths in the order the prompt numbers them)."""
    images, frame_lines, report_parts = [], [], []
    for entry in evidence["scenes"]:
        label = "%s (%s)" % (entry["scene"], entry["role"])
        if entry.get("image"):
            images.append(entry["image"])
            framed = entry["framed"] + "; " if entry.get("framed") else ""
            frame_lines.append("Image %d = %s: %s%s." % (len(images), label, framed, entry["caption"]))
            if entry.get("detail"):
                images.append(entry["detail"][1])
                frame_lines.append("Image %d = the same render of %s: frame %d alone, at full size."
                                   % (len(images), entry["scene"], entry["detail"][0]))
        else:
            frame_lines.append("No image for %s: it could not be rendered (%s)." % (label, entry.get("error") or "unknown reason"))
        for note in entry.get("notes", []):
            frame_lines.append("    render log: " + note)
        report_parts.append("### %s\n%s" % (label, entry.get("report") or "(no report)"))
    if not frame_lines:
        frame_lines.append("No scene could be rendered, so there are no images.")
    reports = "\n\n".join(report_parts) or "(no scene report)"
    if evidence.get("missing_scenes"):
        reports += ("\n\n## Scene files the task names that do not exist in the project\n"
                    + "\n".join("- " + name for name in evidence["missing_scenes"]))
    text = PROMPT_HEAD.format(instruction=instruction.strip(), frames="\n".join(frame_lines), reports=reports) + PROMPT_RULES
    return text, images


# --------------------------------------------------------------------------- the judge session

def _usage(stdout: str) -> dict:
    total = {"input": 0, "cached_input": 0, "output": 0}
    for line in stdout.splitlines():
        if '"usage"' not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        usage = event.get("usage") if event.get("type") in ("turn.completed", "response.completed") else None
        if isinstance(usage, dict):
            total["input"] += int(usage.get("input_tokens") or 0)
            total["cached_input"] += int(usage.get("cached_input_tokens") or usage.get("cache_read_input_tokens") or 0)
            total["output"] += int(usage.get("output_tokens") or 0)
    return total


def cost_usd(tokens: dict, model: str) -> float:
    price = next((value for key, value in PRICES.items() if key in (model or "").lower()), None)
    if not price:
        return 0.0
    cached = min(tokens.get("cached_input", 0), tokens.get("input", 0))
    return round(((tokens.get("input", 0) - cached) * price[0] + cached * price[1] + tokens.get("output", 0) * price[2]) / 1e6, 5)


def _tool_events(stdout: str) -> int:
    """How many times the session did anything but think and answer (ran a command, searched, changed a file)."""
    count = 0
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        item = event.get("item") if isinstance(event, dict) else None
        if (isinstance(item, dict) and event.get("type") == "item.completed"
                and item.get("type") not in ("agent_message", "reasoning", "error", None)):
            count += 1
    return count


def _last_message(stdout: str) -> str:
    text = ""
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        item = event.get("item") if isinstance(event, dict) else None
        if isinstance(item, dict) and item.get("type") == "agent_message" and item.get("text"):
            text = item["text"]
    return text


def _clean(answer: dict) -> dict:
    verdict = answer.get("verdict")
    findings = []
    for item in answer.get("findings") or []:
        if not isinstance(item, dict):
            continue
        severity = item.get("severity") if item.get("severity") in SEVERITIES else "unsure"
        findings.append({"requirement": str(item.get("requirement", "")), "observation": str(item.get("observation", "")),
                         "visible_in_frames": bool(item.get("visible_in_frames")), "severity": severity})
    if verdict not in VERDICTS:
        raise ValueError("verdict %r is not one of %s" % (verdict, VERDICTS))
    return {"verdict": verdict, "findings": findings}


def ask_judge(prompt: str, images: Sequence[str], work: Path, *, model: str = DEFAULT_MODEL, effort: str = DEFAULT_EFFORT,
              timeout: float = JUDGE_TIMEOUT, sandbox: str = "read-only", codex: str = "codex",
              disabled_features: Sequence[str] = DISABLED_FEATURES, env: Optional[dict] = None, attempts: int = 2) -> dict:
    """One fresh `codex exec` session per attempt. The session directory holds only copies of the images."""
    tokens = {"input": 0, "cached_input": 0, "output": 0}
    error = ""
    tool_events = 0
    started = time.time()
    for attempt in range(1, attempts + 1):
        session = work / ("session%d" % attempt)
        session.mkdir(parents=True, exist_ok=True)
        copies = []
        for index, image in enumerate(images, 1):
            target = session / ("image%d.png" % index)
            shutil.copyfile(image, target)
            copies.append(str(target))
        schema, answer_file = work / "schema.json", work / ("answer%d.json" % attempt)
        schema.write_text(json.dumps(SCHEMA), encoding="utf-8")
        command = [codex]
        for feature in disabled_features:
            command += ["--disable", feature]
        command += ["-a", "never", "exec"]
        for copy in copies:
            command += ["-i", copy]
        # No prompt argument: the prompt goes in on standard input, so it can never be taken for an image path.
        command += ["--skip-git-repo-check", "--ephemeral", "--json", "-m", model,
                    "-c", 'model_reasoning_effort="%s"' % effort, "-s", sandbox, "--output-schema", str(schema),
                    "-o", str(answer_file), "-C", str(session)]
        code, out, err, timed_out = _run(command, dict(env if env is not None else os.environ), str(session), timeout, stdin=prompt)
        used = _usage(out)
        for key in tokens:
            tokens[key] += used[key]
        tool_events += _tool_events(out)
        raw = ""
        try:
            raw = answer_file.read_text(encoding="utf-8")
        except OSError:
            raw = _last_message(out)
        try:
            answer = _clean(json.loads(raw))
            return dict(answer, tokens=tokens, model_seconds=round(time.time() - started, 1), attempts=attempt,
                        tool_events=tool_events, error="")
        except (ValueError, TypeError) as exc:
            error = ("judge session timed out after %d s" % timeout) if timed_out else (
                "judge session exit %s: %s | %s" % (code, exc, (err.strip() or out.strip())[-300:]))
    return {"verdict": "unsure", "findings": [], "tokens": tokens, "model_seconds": round(time.time() - started, 1),
            "attempts": attempts, "tool_events": tool_events, "error": error}


def judge(project_dir, instruction: str, *, model: str = DEFAULT_MODEL, effort: str = DEFAULT_EFFORT,
          scratch: Optional[str] = None, extra_scenes: Iterable[str] = (), exclude: Sequence[str] = DEFAULT_EXCLUDE,
          max_renders: int = MAX_RENDERS, frames: int = DEFAULT_FRAMES, count: int = DEFAULT_COUNT,
          report_chars: int = REPORT_CHARS, render_timeout: float = RENDER_TIMEOUT, judge_timeout: float = JUDGE_TIMEOUT,
          sandbox: str = "read-only", codex: str = "codex", env: Optional[dict] = None,
          keep_images: Optional[str] = None, keep_prompt: bool = False) -> dict:
    """Render `project_dir`, then ask a fresh model session whether it satisfies `instruction`.

    project_dir   the Godot project; it is only read.
    instruction   the task text exactly as the solving agent received it.
    extra_scenes  more scene files to show the judge, for example the scenes the solving agent changed.
    scratch       a writable directory (default $KAPPA_SCRATCH or /tmp/kappa); everything is written below it.
    keep_images   copy the images the judge saw into this directory (named <stem>-<n>.png) for inspection.
    Never raises for a failed render or a failed model session: the verdict is then "unsure" and `error` says why.
    """
    started = time.time()
    root = Path(scratch or os.environ.get("KAPPA_SCRATCH") or "/tmp/kappa") / "vjudge"
    work = root / uuid.uuid4().hex[:12]
    result = {"verdict": "unsure", "findings": [], "scenes": [], "missing_scenes": [], "model": model, "effort": effort,
              "tokens": {"input": 0, "cached_input": 0, "output": 0}, "cost_usd": 0.0, "seconds": {}, "tool_events": 0,
              "error": ""}
    try:
        work.mkdir(parents=True, exist_ok=True)
        evidence = collect_evidence(project_dir, instruction, work=work, extra_scenes=extra_scenes, exclude=exclude,
                                    max_renders=max_renders, frames=frames, count=count, report_chars=report_chars,
                                    render_timeout=render_timeout, env=env)
        render_seconds = time.time() - started
        prompt, images = build_prompt(instruction, evidence)
        result["missing_scenes"] = evidence["missing_scenes"]
        # Keep only the images: no copy of the project is left on disk near the judge session.
        staged = work / "images"
        staged.mkdir(exist_ok=True)
        for index, image in enumerate(images):
            images[index] = str(staged / ("%d.png" % (index + 1)))
            shutil.copyfile(image, images[index])
        shutil.rmtree(work / "view", ignore_errors=True)
        shutil.rmtree(work / "gd", ignore_errors=True)
        kept = []
        if keep_images:
            Path(keep_images).mkdir(parents=True, exist_ok=True)
            for index, image in enumerate(images, 1):
                target = Path(keep_images) / ("%s-%d.png" % (work.name, index))
                shutil.copyfile(image, target)
                kept.append(str(target))
        position = 0
        for entry in evidence["scenes"]:
            row = {"scene": entry["scene"], "role": entry["role"], "rendered": bool(entry.get("image")),
                   "framed": entry.get("framed", ""),
                   "caption": entry.get("caption", ""), "notes": entry.get("notes", []), "error": entry.get("error", "")}
            if entry.get("image"):
                if kept:
                    row["image"] = kept[position]
                position += 2 if entry.get("detail") else 1
            result["scenes"].append(row)
        if keep_prompt:
            result["prompt"] = prompt
        if not evidence["scenes"]:
            result["error"] = "nothing could be rendered or reported"
        else:
            answer = ask_judge(prompt, images, work, model=model, effort=effort, timeout=judge_timeout, sandbox=sandbox,
                               codex=codex, env=env)
            result.update(verdict=answer["verdict"], findings=answer["findings"], tokens=answer["tokens"], error=answer["error"],
                          tool_events=answer["tool_events"])
            result["cost_usd"] = cost_usd(answer["tokens"], model)
            result["seconds"]["model"] = answer["model_seconds"]
        result["seconds"]["render"] = round(render_seconds, 1)
    except Exception as exc:  # a judge that crashes must not take the harness down with it
        result["error"] = "%s: %s" % (type(exc).__name__, exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    result["seconds"]["total"] = round(time.time() - started, 1)
    return result


def actionable(result: dict, min_major: int = ACT_MIN_MAJOR) -> list:
    """The findings the harness should act on: the "major" ones of a `fail` that has at least `min_major` of
    them, otherwise nothing.

    Measured on the 111 development tasks (kappa/vjudge/results/): a `fail` with four or more major findings
    was returned for 52 of 111 untouched starting projects and for 0 of 333 other projects (111 reference
    solutions, 159 agent outputs that passed the tests, 63 that failed them). A `fail` with one to three major
    findings was wrong 16 times out of 17 on those 333, and 3 of 5 such verdicts changed when the same project
    was judged a second time. So this tells "much of the task is missing" from everything else, and nothing finer. A `pass` or an `unsure`
    is never a reason to stop or to change anything: 7 of 58 `pass` verdicts on agent outputs failed the tests.
    """
    majors = [finding for finding in result.get("findings", []) if finding.get("severity") == "major"]
    return majors if result.get("verdict") == "fail" and len(majors) >= min_major else []


# --------------------------------------------------------------------------- command line

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="vjudge", description="Render a Godot project and ask a separate model session "
                                     "whether it satisfies the task text. Prints one JSON object. Exit code 0 = pass, "
                                     "1 = fail, 3 = unsure, 2 = the judge itself could not run.")
    parser.add_argument("project", help="project directory (it is only read)")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--instruction", help="the task text")
    source.add_argument("--instruction-file", help="a file holding the task text")
    source.add_argument("--task-config", help="a task_config.json; its `instruction` field is the task text")
    parser.add_argument("--scene", action="append", default=[], help="another scene to show the judge (repeatable)")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--effort", default=DEFAULT_EFFORT)
    parser.add_argument("--scratch", help="writable directory (default $KAPPA_SCRATCH or /tmp/kappa)")
    parser.add_argument("--frames", type=int, default=DEFAULT_FRAMES)
    parser.add_argument("--sandbox", default="read-only")
    parser.add_argument("--keep-images", metavar="DIR", help="copy the images the judge saw into DIR")
    parser.add_argument("--show-prompt", action="store_true", help="include the prompt in the output")
    args = parser.parse_args(argv)
    if args.instruction is not None:
        instruction = args.instruction
    elif args.instruction_file:
        instruction = Path(args.instruction_file).read_text(encoding="utf-8")
    else:
        instruction = json.loads(Path(args.task_config).read_text(encoding="utf-8"))["instruction"]
    result = judge(args.project, instruction, model=args.model, effort=args.effort, scratch=args.scratch,
                   extra_scenes=args.scene, frames=args.frames, sandbox=args.sandbox, keep_images=args.keep_images,
                   keep_prompt=args.show_prompt)
    result["actionable"] = len(actionable(result))
    print(json.dumps(result, indent=1))
    if result["error"] and not result["findings"]:
        return 2
    return {"pass": 0, "fail": 1, "unsure": 3}[result["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
