"""Tests for gdcheck.

Run from anywhere:

    GODOT_EXEC_PATH=/path/to/godot python3 -m unittest discover -s <this directory> -v

Tests that need the engine are skipped when Godot is not found (GODOT_EXEC_PATH, else `godot`
on PATH). Environment switches:

    GDCHECK_TEST_PROJECTS  directory holding real projects (one sub-directory each) for the sweep
    GDCHECK_TEST_NO_SHOT   set to 1 to skip tests that open a window
"""
from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
GDCHECK = HERE.parent / "bin" / "gdcheck"
DEFAULT_PROJECTS = "/Volumes/T7-Code/T3/active-mac-mini/additional-projects/gdb-agent-views"
PROJECTS = Path(os.environ.get("GDCHECK_TEST_PROJECTS", DEFAULT_PROJECTS))


def find_godot():
    exe = os.environ.get("GODOT_EXEC_PATH")
    if exe and os.path.isfile(exe) and os.access(exe, os.X_OK):
        return exe
    return shutil.which("godot")


GODOT = find_godot()
HAS_DISPLAY = not sys.platform.startswith("linux") or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
SHOT_OK = HAS_DISPLAY and not os.environ.get("GDCHECK_TEST_NO_SHOT")


def load_module():
    """Import bin/gdcheck (it has no .py suffix) without writing bytecode next to it."""
    sys.dont_write_bytecode = True
    loader = importlib.machinery.SourceFileLoader("gdcheck_under_test", str(GDCHECK))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def write_png(path, width, height, pixel):
    """A flat-colour 8-bit RGB PNG, built with the standard library."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    rows = b"".join(b"\x00" + bytes(pixel) * width for _ in range(height))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def listing(project):
    """Every file under the project except .godot/, with a content hash."""
    out = {}
    for path in sorted(Path(project).rglob("*")):
        rel = path.relative_to(project).as_posix()
        if rel == ".godot" or rel.startswith(".godot/"):
            continue
        out[rel] = hashlib.sha1(path.read_bytes()).hexdigest() if path.is_file() else "<dir>"
    return out


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


KEY_EVENT = ('Object(InputEventKey,"resource_local_to_scene":false,"resource_name":"","device":-1,"window_id":0,'
             '"alt_pressed":false,"shift_pressed":false,"ctrl_pressed":false,"meta_pressed":false,"pressed":false,'
             '"keycode":0,"physical_keycode":32,"key_label":0,"unicode":32,"location":0,"echo":false,"script":null)')


def build_synthetic(root):
    """A small project with known defects, as an agent might leave it half-way through a task."""
    write(root / "project.godot", f"""config_version=5

[application]

config/name="Synthetic"
run/main_scene="res://main.tscn"

[autoload]

Globals="*res://scripts/globals.gd"

[input]

jump={{
"deadzone": 0.5,
"events": [{KEY_EVENT}
]
}}

[layer_names]

2d_physics/layer_1="world"

[rendering]

renderer/rendering_method="gl_compatibility"
""")
    write(root / "scripts/globals.gd", "extends Node\n\nvar score := 3\n")
    write(root / "scripts/unit.gd", "class_name Unit\nextends Node2D\n\n@export var hp := 10\n")
    # Refers to another script's class_name: only compiles when global classes are known.
    write(root / "scripts/soldier.gd", "class_name Soldier\nextends Unit\n\nfunc heal(other: Unit) -> void:\n\tother.hp += 1\n")
    write(root / "scripts/main.gd", """extends Node2D

@export var target: Node2D
@export var speed := 4.0

func _ready() -> void:
	print("READY score=", Globals.score)
	var timer := Timer.new()
	timer.name = "SpawnedTimer"
	add_child(timer)

func _process(_delta: float) -> void:
	position.x += 1.0
	var missing: Node = get_node_or_null("DoesNotExist")
	missing.queue_free()

func _on_timer_timeout() -> void:
	pass
""")
    write(root / "scripts/broken.gd", "extends Node\n\nfunc _ready() -> void:\n\tvar value = \n\tprint(value)\n")
    write(root / "shaders/good.gdshader", "shader_type canvas_item;\n\nvoid fragment() {\n\tCOLOR = vec4(UV, sin(TIME), 1.0);\n}\n")
    write(root / "shaders/bad.gdshader", "shader_type canvas_item;\n\nvoid fragment() {\n\tCOLOR = vec4(undefined_thing, 1.0);\n}\n")
    (root / "assets").mkdir(parents=True, exist_ok=True)
    write_png(root / "assets/dot.png", 8, 8, (255, 64, 0))
    write(root / "soldier.tscn", """[gd_scene load_steps=2 format=3]

[ext_resource type="Script" path="res://scripts/soldier.gd" id="1"]

[node name="Soldier" type="Node2D"]
script = ExtResource("1")

[node name="Hitbox" type="Area2D" parent="."]
""")
    write(root / "clean.tscn", """[gd_scene load_steps=2 format=3]

[ext_resource type="Texture2D" path="res://assets/dot.png" id="1"]

[node name="Clean" type="Node2D"]

[node name="Dot" type="Sprite2D" parent="."]
position = Vector2(3, 4)
texture = ExtResource("1")
""")
    write(root / "main.tscn", """[gd_scene load_steps=8 format=3]

[ext_resource type="Script" path="res://scripts/main.gd" id="1"]
[ext_resource type="Texture2D" path="res://assets/dot.png" id="2"]
[ext_resource type="Texture2D" path="res://assets/missing.png" id="3"]
[ext_resource type="Script" path="res://scripts/broken.gd" id="4"]
[ext_resource type="PackedScene" path="res://soldier.tscn" id="5"]

[sub_resource type="RectangleShape2D" id="shape_floor"]
size = Vector2(40, 20)

[node name="Main" type="Node2D"]
script = ExtResource("1")
positon = Vector2(1, 2)
speed = 9.5

[node name="Icon" type="Sprite2D" parent="."]
position = Vector2(300, 200)
scale = Vector2(20, 20)
texture = ExtResource("2")

[node name="Ghost" type="Sprite2D" parent="."]
texture = ExtResource("3")

[node name="Wall" type="StaticBody2D" parent="." groups=["walls"]]

[node name="Shape" type="CollisionShape2D" parent="Wall"]

[node name="Floor" type="StaticBody2D" parent="."]
collision_layer = 5

[node name="FloorShape" type="CollisionShape2D" parent="Floor"]
unique_name_in_owner = true
shape = SubResource("shape_floor")

[node name="Clock" type="Timer" parent="."]

[node name="Twin" type="Node" parent="."]

[node name="Twin" type="Node" parent="."]

[node name="Broken" type="Node" parent="."]
script = ExtResource("4")

[node name="Trooper" parent="." instance=ExtResource("5")]
position = Vector2(7, 8)

[connection signal="timeout" from="Clock" to="." method="_on_timer_timeout"]
[connection signal="timeout" from="Clock" to="." method="_missing_handler"]
""")


class PureLogicTests(unittest.TestCase):
    """Parts of the launcher that need no engine."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()

    def test_engine_output_is_parsed_and_deduplicated(self):
        text = "\n".join([
            "Godot Engine v4.4.1.stable.official.49a5bc7b6 - https://godotengine.org",
            "\x1b[1;35mSCRIPT ERROR:\x1b[0;95m Parse Error: Expected expression.",
            "\x1b[0;90m          at: GDScript::reload (res://a.gd:3)\x1b[0m",
            'ERROR: Failed to load script "res://a.gd" with error "Parse error".',
            "   at: load (modules/gdscript/gdscript.cpp:3022)",
            "hello from the game",
            "@@GDCHECK:BEGIN frames",
            "SCRIPT ERROR: Invalid access to property or key 'x' on a base object of type 'Nil'.",
            "          at: _process (res://b.gd:12)",
            "SCRIPT ERROR: Invalid access to property or key 'x' on a base object of type 'Nil'.",
            "          at: _process (res://b.gd:12)",
            "WARNING: ObjectDB instances leaked at exit (run with --verbose for details).",
            "     at: cleanup (core/object/object.cpp:2378)",
        ])
        log = self.mod.EngineLog(text)
        self.assertEqual(log.prints, ["hello from the game"])
        self.assertEqual(log.script_errors(), {"res://a.gd": [(3, "Parse Error: Expected expression.")]})
        counted = self.mod.dedupe(log.msgs)
        self.assertEqual([count for _, count in counted], [1, 1, 2])
        self.assertEqual(counted[2][0].tag, "frames")
        self.assertIn("[res://b.gd:12 in _process()]", counted[2][0].show(2))
        self.assertTrue(counted[2][0].show(2).startswith("x2 SCRIPT ERROR"))
        self.assertFalse(any("leaked" in msg.text for msg in log.msgs))

    def test_long_reports_are_cut_with_a_final_notice(self):
        tree = ["line %03d %s" % (i, "x" * 40) for i in range(400)]
        text = self.mod.assemble([(["HEAD"], None), (tree, 1), (["WARNINGS (1)", "- keep me"], None)], 2000, "--path NodePath")
        self.assertLess(len(text), 2600)
        self.assertTrue(text.startswith("HEAD"))
        self.assertIn("- keep me", text)
        last = text.splitlines()[-1]
        self.assertTrue(last.startswith("[cut:"), last)
        self.assertIn("--path NodePath", last)
        self.assertIn("--max-chars 0", last)
        short = self.mod.assemble([(["a", "b"], 1)], 2000, "x")
        self.assertEqual(short, "a\nb")

    def test_png_fallback_decoder(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "flat.png"
            write_png(path, 5, 3, (10, 20, 30))
            self.assertEqual(self.mod.png_size(path), (5, 3))
            self.assertEqual(self.mod.png_rgba(path), bytes((10, 20, 30, 255)) * 15)
            brightness, distinct, first = self.mod.frame_stats(path, None)
            self.assertEqual(distinct, 1)
            self.assertEqual(first, "#0a141e")
            self.assertAlmostEqual(brightness, 0.2126 * 10 + 0.7152 * 20 + 0.0722 * 30, places=3)


class SheetGapTests(unittest.TestCase):
    """`gdcheck sheet --grid` on an atlas whose cells are separated by a gap (needs Pillow, not the engine)."""

    def run_sheet(self, cell_origins, size, *options):
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            self.skipTest("Pillow is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            image = Image.new("RGBA", size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(image)
            for x, y in cell_origins:
                draw.rectangle([x, y, x + 17, y + 17], fill=(200, 50, 50, 255))
            image.save(os.path.join(tmp, "atlas.png"))
            done = subprocess.run([sys.executable, str(GDCHECK), "sheet", os.path.join(tmp, "atlas.png"), *options],
                                  capture_output=True, text=True, timeout=120, env=dict(os.environ, KAPPA_SCRATCH=tmp))
        return done.stdout + done.stderr

    def test_gap_is_inferred_when_cells_plus_gaps_fill_the_image(self):
        # 6x4 cells of 18x18 with 1 px gaps; cells (0,0), (4,2) and (5,3) are filled.
        out = self.run_sheet([(0, 0), (4 * 19, 2 * 19), (5 * 19, 3 * 19)], (6 * 18 + 5, 4 * 18 + 3), "--grid", "6x4")
        self.assertIn("1 px gap between cells", out)
        self.assertIn("cell (col,row) starts at (col*19, row*19)", out)
        self.assertRegex(out, r"row 2 y=38: .*16:324\(dup0\) 17:empty")
        self.assertIn("Rect2(19*col, 57, 18, 18) col 5", out)
        self.assertNotIn("the rest is ignored", out)

    def test_sep_zero_cuts_without_a_gap(self):
        out = self.run_sheet([(0, 0), (4 * 19, 2 * 19)], (6 * 18 + 5, 4 * 18 + 3), "--grid", "6x4", "--sep", "0")
        self.assertIn("the rest is ignored", out)
        self.assertNotIn("gap between cells", out)

    def test_exact_grid_is_unchanged(self):
        out = self.run_sheet([(0, 0), (4 * 18, 2 * 18)], (6 * 18, 4 * 18), "--grid", "6x4")
        self.assertNotIn("gap between cells", out)
        self.assertIn("Rect2(18*col, 36, 18, 18) col 4", out)


@unittest.skipUnless(GODOT, "Godot not found: set GODOT_EXEC_PATH or put `godot` on PATH")
class EngineCase(unittest.TestCase):
    """Shared plumbing: a scratch directory, and a runner that proves the project was not touched."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="gdcheck-test-")).resolve()
        cls.scratch = cls.tmp / "scratch"
        cls.env = dict(os.environ, KAPPA_SCRATCH=str(cls.scratch), GODOT_EXEC_PATH=GODOT)
        cls.env.pop("GDCHECK_DEBUG", None)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def gdcheck(self, project, *args, env=None):
        before = listing(project)
        done = subprocess.run([sys.executable, str(GDCHECK)] + [str(a) for a in args], cwd=str(project),
                              env=env or self.env, capture_output=True, text=True, timeout=900)
        after = listing(project)
        self.assertEqual(before, after, "gdcheck %s changed the project" % " ".join(map(str, args)))
        self.assertNotIn("internal error", done.stderr)
        return done.returncode, done.stdout, done.stderr

    def private_copy(self, project):
        """The copy the engine really ran on."""
        digest = hashlib.sha1(str(Path(project).resolve()).encode()).hexdigest()[:12]
        return self.scratch / "gdcheck" / ("p-" + digest) / "project"


class SyntheticProjectTests(EngineCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.project = cls.tmp / "synthetic"
        build_synthetic(cls.project)

    def test_project_summary(self):
        rc, out, _ = self.gdcheck(self.project, "project")
        self.assertEqual(rc, 0, out)
        self.assertIn('PROJECT "Synthetic"', out)
        self.assertIn("main scene: res://main.tscn", out)
        self.assertIn("Globals=res://scripts/globals.gd", out)
        self.assertIn("jump=[Space", out)
        self.assertIn("1=world", out)
        self.assertIn("res://soldier.tscn", out)
        self.assertIn("res://scripts/main.gd", out)
        self.assertIn("viewport 1152x648", out)

    def test_project_reports_missing_main_scene(self):
        other = self.tmp / "no-main"
        write(other / "project.godot", 'config_version=5\n\n[application]\n\nconfig/name="x"\nrun/main_scene="res://gone.tscn"\n')
        rc, out, _ = self.gdcheck(other, "project")
        self.assertEqual(rc, 1, out)
        self.assertIn("main scene res://gone.tscn does not exist", out)

    def test_scene_reports_every_planted_defect(self):
        rc, out, _ = self.gdcheck(self.project, "scene", "res://main.tscn")
        self.assertEqual(rc, 1, out)
        tree, _, warnings = out.partition("WARNINGS (")
        # the tree
        self.assertIn("Main (Node2D) script=res://scripts/main.gd", tree)
        self.assertIn("_ready() and _enter_tree() did not run", tree)
        self.assertIn("speed = 9.5", tree)
        self.assertIn("texture = CompressedTexture2D res://assets/dot.png", tree)
        self.assertIn("Wall (StaticBody2D) groups=[walls]", tree)
        self.assertIn("%FloorShape (CollisionShape2D)", tree)
        self.assertIn("shape = RectangleShape2D[shape_floor](size=Vector2(40, 20))", tree)
        self.assertIn("collision_layer = 5 (layers 1,3)", tree)
        self.assertIn("instance=res://soldier.tscn script=res://scripts/soldier.gd class_name=Soldier", tree)
        self.assertIn("signal: timeout -> Main._on_timer_timeout", tree)
        self.assertNotIn("Hitbox", tree)  # inside the instanced scene: folded by default
        # the warnings
        self.assertIn("res://scripts/broken.gd:4: Parse Error", warnings)              # script that does not compile
        self.assertIn("Main: exported var 'target' (Node2D) is null", warnings)          # unset exported node reference
        self.assertIn("Wall/Shape: CollisionShape2D has no shape", warnings)              # collision shape with no shape
        self.assertIn("resource res://assets/missing.png does not exist", warnings)       # missing resource
        self.assertIn("property 'positon' is stored in the scene but Node2D has no such property", warnings)
        self.assertIn('2 nodes named "Twin"', warnings)                                   # duplicate sibling names
        self.assertIn('method "_missing_handler" is not defined in res://scripts/main.gd', warnings)
        self.assertIn("Trooper/Hitbox: Area2D has no collision shape", warnings)

    def test_scene_without_defects_exits_zero(self):
        rc, out, _ = self.gdcheck(self.project, "scene", "clean.tscn")
        self.assertEqual(rc, 0, out)
        self.assertIn("WARNINGS: none", out)
        self.assertIn("position = Vector2(3, 4)", out)

    def test_scene_options(self):
        rc, out, _ = self.gdcheck(self.project, "scene", "main.tscn", "--path", "Trooper")
        self.assertEqual(rc, 1, out)
        self.assertIn("Hitbox (Area2D)", out)
        self.assertNotIn("Icon (Sprite2D)", out)
        self.assertIn("more warnings elsewhere", out)
        rc, out, _ = self.gdcheck(self.project, "scene", "main.tscn", "--depth", "0")
        self.assertNotIn("Icon (Sprite2D)", out)
        self.assertIn("nodes not shown]", out)
        rc, out, _ = self.gdcheck(self.project, "scene", "main.tscn", "--all-props", "--path", "Trooper")
        self.assertIn("showing the subtree at \"Trooper\"", out)
        self.assertIn("position = Vector2(7, 8)", out)
        rc, out, _ = self.gdcheck(self.project, "scene", "main.tscn", "--path", "NoSuchNode")
        self.assertEqual(rc, 1)
        self.assertIn('no node at path "NoSuchNode"', out)
        self.assertIn("top-level nodes: Icon", out)

    def test_scene_unknown_file_is_a_tool_failure(self):
        rc, out, err = self.gdcheck(self.project, "scene", "res://mian.tscn")
        self.assertEqual(rc, 2)
        self.assertIn("no such file in the project", err)
        self.assertIn("res://main.tscn", err)

    def test_scripts_lists_errors_as_path_line_message(self):
        rc, out, _ = self.gdcheck(self.project, "scripts")
        self.assertEqual(rc, 1, out)
        self.assertRegex(out, r"(?m)^res://scripts/broken\.gd:4: Parse Error: .+")
        self.assertRegex(out, r"(?m)^res://shaders/bad\.gdshader:4: .*undefined_thing")
        self.assertNotIn("good.gdshader:", out)
        self.assertNotIn("soldier.gd:", out)  # needs class_name Unit from another file
        self.assertIn("2 shaders, 1 with errors", out)
        self.assertEqual(out.strip().splitlines()[-1], "5 scripts, 1 with errors")

    def test_scripts_with_paths(self):
        rc, out, _ = self.gdcheck(self.project, "scripts", "scripts/soldier.gd", "res://scripts/unit.gd")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.strip().splitlines()[-1], "2 scripts, 0 with errors")
        rc, out, _ = self.gdcheck(self.project, "scripts", "shaders")
        self.assertEqual(rc, 1, out)
        self.assertEqual(out.strip().splitlines()[-1], "0 scripts, 0 with errors")

    def test_run_reports_errors_and_live_tree(self):
        rc, out, _ = self.gdcheck(self.project, "run", "--frames", "40")
        self.assertEqual(rc, 1, out)
        self.assertIn("RUN res://main.tscn: 40 frames", out)
        self.assertIn("autoloads started before the scene: Globals", out)  # autoloads do load under --script
        self.assertRegex(out, r"x40 SCRIPT ERROR: Cannot call method 'queue_free' on a null value\. \[res://scripts/main\.gd:15 in _process\(\)\]")
        self.assertIn("READY score=3", out)
        self.assertIn("[+] SpawnedTimer (Timer)", out)  # created by a script at run time
        self.assertIn("Globals (Node) script=res://scripts/globals.gd", out)
        self.assertIn("pos=(40, 0)", out)  # the root moved one pixel per frame

    def test_run_other_scene(self):
        rc, out, _ = self.gdcheck(self.project, "run", "--scene", "res://clean.tscn", "--frames", "5")
        self.assertEqual(rc, 0, out)
        self.assertIn("ENGINE ERRORS: none", out)
        self.assertIn("Dot (Sprite2D)  pos=(3, 4)", out)

    def test_doc(self):
        rc, out, _ = self.gdcheck(self.project, "doc", "Sprite2D")
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("Sprite2D < Node2D < CanvasItem < Node < Object"), out[:80])
        self.assertIn("texture: Texture2D = null", out)
        self.assertIn("hframes: int = 1", out)
        self.assertIn("is_pixel_opaque(pos: Vector2) -> bool", out)
        self.assertIn("frame_changed()", out)
        self.assertNotIn("position: Vector2", out)
        rc, out, _ = self.gdcheck(self.project, "doc", "Sprite2D", "position", "--inherited")
        self.assertEqual(rc, 0, out)
        self.assertIn("== Node2D ==", out)
        self.assertIn("position: Vector2 = Vector2(0, 0)", out)
        self.assertIn("set_position(position: Vector2) -> void", out)
        rc, out, _ = self.gdcheck(self.project, "doc", "Node", "pausable")
        self.assertIn("ProcessMode: PROCESS_MODE_PAUSABLE=1", out)

    def test_doc_unknown_class_suggests_names(self):
        rc, out, _ = self.gdcheck(self.project, "doc", "Sprite2")
        self.assertEqual(rc, 1)
        self.assertIn('unknown class "Sprite2"', out)
        self.assertIn("Sprite2D", out)
        rc, out, _ = self.gdcheck(self.project, "doc", "CharacterBody")
        self.assertIn("CharacterBody2D", out)
        self.assertIn("CharacterBody3D", out)

    @unittest.skipUnless(SHOT_OK, "needs a display (or GDCHECK_TEST_NO_SHOT is set)")
    def test_shot_makes_a_contact_sheet(self):
        rc, out, err = self.gdcheck(self.project, "shot", "--frames", "12", "--count", "3")
        self.assertIn(rc, (0, 1), out + err)
        self.assertIn("SHOT res://main.tscn: 12 frames", out)
        frames = re.findall(r"(?m)^  frame (\d+): mean brightness (\d+)/255, (\d+) distinct colours.*?(\S+\.png)$", out)
        self.assertEqual([int(f[0]) for f in frames], [4, 8, 12], out)
        for _, _, colours, path in frames:
            self.assertTrue(Path(path).is_file(), path)
            self.assertGreater(int(colours), 1, "the orange sprite should be visible")
            self.assertTrue(path.startswith(str(self.scratch)), path)
        self.assertNotIn("BLANK", out)
        if shutil.which("ffmpeg"):
            sheet = re.search(r"(?m)^contact sheet: (\S+\.png)$", out)
            self.assertTrue(sheet, out)
            width, height = struct.unpack(">II", Path(sheet.group(1)).read_bytes()[16:24])
            self.assertLessEqual(width, 1280)
            self.assertGreater(height, 100)
        else:
            self.assertIn("contact sheet: not made", out)

    @unittest.skipUnless(SHOT_OK, "needs a display (or GDCHECK_TEST_NO_SHOT is set)")
    def test_shot_flags_blank_frames(self):
        blank = self.tmp / "blank"
        write(blank / "project.godot", 'config_version=5\n\n[application]\n\nconfig/name="blank"\nrun/main_scene="res://main.tscn"\n\n'
                                       '[rendering]\n\nrenderer/rendering_method="gl_compatibility"\n')
        write(blank / "main.tscn", '[gd_scene format=3]\n\n[node name="Main" type="Node2D"]\n')
        rc, out, err = self.gdcheck(blank, "shot", "--frames", "4", "--count", "2")
        self.assertEqual(rc, 1, out + err)
        self.assertIn("BLANK: one flat colour", out)
        self.assertIn("every picked frame is one flat colour", out)

    @unittest.skipUnless(sys.platform.startswith("linux"), "only Linux decides by DISPLAY")
    def test_shot_without_display_exits_2(self):
        env = {k: v for k, v in self.env.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        rc, out, err = self.gdcheck(self.project, "shot", env=env)
        self.assertEqual(rc, 2)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        self.assertIn("display", err)

    def test_output_is_capped(self):
        rc, out, _ = self.gdcheck(self.project, "scene", "main.tscn", "--max-chars", "700")
        self.assertLess(len(out), 1300)
        last = out.strip().splitlines()[-1]
        self.assertTrue(last.startswith("[cut:"), last)
        self.assertIn("--path NodePath or --depth N", last)
        rc, full, _ = self.gdcheck(self.project, "scene", "main.tscn", "--max-chars", "0")
        self.assertNotIn("[cut:", full)
        rc, default, _ = self.gdcheck(self.project, "doc", "Control", "--inherited")
        self.assertLess(len(default), 6600)
        self.assertIn("a filter substring", default.strip().splitlines()[-1])

    def test_help_for_every_command(self):
        for command in ("project", "scene", "scripts", "run", "doc", "shot"):
            with self.subTest(command=command):
                rc, out, _ = self.gdcheck(self.project, command, "--help")
                self.assertEqual(rc, 0)
                self.assertIn("usage: gdcheck " + command, out)

    def test_outside_a_project_is_a_tool_failure(self):
        empty = self.tmp / "not-a-project"
        empty.mkdir(exist_ok=True)
        rc, out, err = self.gdcheck(empty, "scripts")
        self.assertEqual(rc, 2)
        self.assertIn("no project.godot", err)

    def test_missing_engine_is_a_tool_failure(self):
        env = dict(self.env, GODOT_EXEC_PATH=str(self.tmp / "no-such-godot"))
        rc, out, err = self.gdcheck(self.project, "scripts", env=env)
        self.assertEqual(rc, 2)
        self.assertIn("GODOT_EXEC_PATH", err)

    def test_edits_on_disk_are_picked_up(self):
        project = self.tmp / "editing"
        build_synthetic(project)
        rc, out, _ = self.gdcheck(project, "scripts")
        self.assertIn("5 scripts, 1 with errors", out)
        write(project / "scripts/broken.gd", "extends Node\n\nfunc _ready() -> void:\n\tvar value = 1\n\tprint(value)\n")
        write(project / "scripts/medic.gd", "class_name Medic\nextends Soldier\n")  # a new class_name: needs a rescan
        (project / "shaders/bad.gdshader").unlink()
        rc, out, _ = self.gdcheck(project, "scripts")
        self.assertEqual(rc, 0, out)
        self.assertIn("1 shaders, 0 with errors", out)
        self.assertEqual(out.strip().splitlines()[-1], "6 scripts, 0 with errors")
        self.assertFalse((self.private_copy(project) / "shaders/bad.gdshader").exists())

    def test_all_commands_leave_the_project_identical(self):
        """Listings before and after each command match; the engine's generated files stay in the private copy."""
        project = self.tmp / "pristine"
        build_synthetic(project)
        before = listing(project)
        commands = [["project"], ["scene", "main.tscn"], ["scene", "main.tscn", "--all-props", "--expand"], ["scripts"],
                    ["run", "--frames", "10"], ["doc", "Node2D"]]
        if SHOT_OK:
            commands.append(["shot", "--frames", "4", "--count", "2"])
        for command in commands:
            with self.subTest(command=" ".join(command)):
                rc, out, err = self.gdcheck(project, *command)  # asserts the listing is unchanged
                self.assertIn(rc, (0, 1), err)
        self.assertEqual(before, listing(project))
        self.assertFalse((project / ".godot").exists(), "not even the .godot cache is created in the project")
        self.assertEqual([p for p in listing(project) if p.endswith((".uid", ".import"))], [])
        copy = self.private_copy(project)
        generated = sorted(p.relative_to(copy).as_posix() for p in copy.rglob("*")
                           if p.is_file() and ".godot" not in p.parts and p.name.endswith((".uid", ".import")))
        # This is what the engine would have written into the project had it been run in place.
        self.assertIn("assets/dot.png.import", generated)
        self.assertIn("scripts/main.gd.uid", generated)
        self.assertTrue((copy / ".godot").is_dir())
        sys.stderr.write("\n[gdcheck test] project untouched (no .godot, no *.uid, no *.import); the engine wrote %d such "
                         "files into the private copy instead: %s\n" % (len(generated), ", ".join(generated)))

    def _engine_processes(self):
        """Engine processes started from this test's scratch directory that are still alive."""
        done = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True)
        return [line for line in done.stdout.splitlines() if str(self.scratch) in line and "gdcheck" in line]

    def _broken_project_case(self, name, project_godot):
        """A project.godot the engine cannot load once made its editor import idle until the time limit, and
        made `run` and `shot` describe the engine's Project Manager. Every command must return quickly and
        exit 1; `run` and `shot` must print no tree and write no picture."""
        import time
        project = self.tmp / name
        write(project / "project.godot", project_godot)
        write(project / "main.tscn", '[gd_scene format=3]\n\n[node name="Main" type="Node2D"]\n\n[node name="Child" type="Node2D" parent="."]\n')
        commands = [["scene", "main.tscn"], ["scripts"], ["run", "--scene", "main.tscn", "--frames", "5"], ["project"]]
        if SHOT_OK:
            commands.insert(0, ["shot", "--scene", "main.tscn", "--frames", "4", "--count", "2"])
        shots = self.scratch / "shots"
        for command in commands:
            with self.subTest(case=name, command=command[0]):
                pictures = set(shots.glob("*")) if shots.is_dir() else set()
                started = time.monotonic()
                rc, out, err = self.gdcheck(project, *command)
                took = time.monotonic() - started
                self.assertLess(took, 30, "%s took %.0f s on a broken project.godot" % (command[0], took))
                self.assertEqual(rc, 1, out + err)
                self.assertIn("could not load project.godot", out)
                self.assertNotIn("ProjectManager", out)
                if command[0] in ("run", "shot"):
                    self.assertIn("not done, because the engine could not load project.godot", out)
                    self.assertNotIn("LIVE TREE", out)
                    self.assertNotIn("contact sheet:", out)
                    self.assertEqual((set(shots.glob("*")) if shots.is_dir() else set()) - pictures, set())
                if command[0] == "scene":
                    self.assertIn("Child (Node2D)", out)  # the scene file itself is still read correctly
        self.assertEqual(self._engine_processes(), [])

    def test_unparsable_project_godot_does_not_hang_or_mislead(self):
        self._broken_project_case("broken-syntax", 'config_version=5\n\n[application\nconfig/name=')

    def test_unsupported_config_version_does_not_hang_or_mislead(self):
        self._broken_project_case("broken-version", 'config_version=99\n\n[application]\n\nconfig/name="newer"\n'
                                                    'run/main_scene="res://main.tscn"\n')

    def test_hung_engine_is_killed(self):
        project = self.tmp / "hang"
        write(project / "project.godot", 'config_version=5\n\n[application]\n\nconfig/name="hang"\nrun/main_scene="res://main.tscn"\n')
        write(project / "main.gd", 'extends Node\n\nfunc _ready() -> void:\n\tprint("PID=%d" % OS.get_process_id())\n\twhile true:\n\t\tpass\n')
        write(project / "main.tscn", '[gd_scene load_steps=2 format=3]\n\n[ext_resource type="Script" path="res://main.gd" id="1"]\n\n'
                                     '[node name="Main" type="Node"]\nscript = ExtResource("1")\n')
        rc, out, _ = self.gdcheck(project, "run", "--timeout", "6")
        self.assertEqual(rc, 1, out)
        self.assertIn("stopped after", out)
        pid = re.search(r"PID=(\d+)", out)
        self.assertTrue(pid, out)
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid.group(1)), 0)


@unittest.skipUnless(GODOT, "Godot not found: set GODOT_EXEC_PATH or put `godot` on PATH")
@unittest.skipUnless(PROJECTS.is_dir(), "no real projects at %s (set GDCHECK_TEST_PROJECTS)" % PROJECTS)
class RealProjectTests(EngineCase):
    """Every command on every real project, each run on a temporary copy."""

    def test_all_commands_on_all_projects(self):
        sources = sorted(p for p in PROJECTS.iterdir() if (p / "project.godot").is_file())
        self.assertTrue(sources, "no projects found in %s" % PROJECTS)
        commands = [["project"], ["scene"], ["scripts"], ["run", "--frames", "60"], ["doc", "Node2D"]]
        if SHOT_OK:
            commands.append(["shot", "--frames", "8", "--count", "2"])
        passed = []
        for source in sources:
            project = self.tmp / "real" / source.name
            shutil.copytree(source, project)
            ok = True
            for command in commands:
                with self.subTest(project=source.name, command=command[0]):
                    try:
                        rc, out, err = self.gdcheck(project, *command)
                        self.assertIn(rc, (0, 1), "exit %s: %s" % (rc, err))
                        self.assertTrue(out.strip())
                        self.assertLess(len(out), 7000)
                    except AssertionError:
                        ok = False
                        raise
            self.assertFalse((project / ".godot").exists())
            if ok:
                passed.append(source.name)
        sys.stderr.write("\n[gdcheck test] all %d commands ran without a tool failure on %d of %d real projects\n"
                         % (len(commands), len(passed), len(sources)))
        self.assertGreaterEqual(len(passed), min(10, len(sources)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
