extends SceneTree
## Engine-side half of gdcheck. The launcher runs it as
##   godot --headless --path <project copy> --script gdcheck_helper.gd -- <request.json>
## It reads the request, does one job, and writes one JSON result file. Everything in the
## result is already text, so the launcher only has to lay it out. Lines that start with
## MARK on stderr tell the launcher which step an engine message belongs to.

# A project may turn GDScript warnings into errors. That must not stop this helper, which
# has to handle untyped values by nature, so the warnings it can trigger are switched off here.
@warning_ignore_start("return_value_discarded", "unsafe_cast", "unsafe_call_argument", "unsafe_method_access")
@warning_ignore_start("unsafe_property_access", "inference_on_variant", "narrowing_conversion", "integer_division")
@warning_ignore_start("untyped_declaration", "inferred_declaration", "shadowed_variable", "shadowed_variable_base_class")
@warning_ignore_start("shadowed_global_identifier", "unused_parameter", "unused_variable", "confusable_local_declaration")
@warning_ignore_start("unsafe_void_return", "static_called_on_instance", "int_as_enum_without_cast", "int_as_enum_without_match")

const MARK: String = "@@GDCHECK:"
const SKIP_RES_PROPS: Array[String] = [
	"resource_local_to_scene", "resource_name", "resource_path", "script", "resource_scene_unique_id",
]
const TRACK_TYPES: Array[String] = [
	"value", "position_3d", "rotation_3d", "scale_3d", "blend_shape", "method", "bezier", "audio", "animation",
]
const MAX_SNAPSHOT_CHILDREN: int = 12

var _req: Dictionary = {}
var _mode: String = ""
var _detail: int = 0
var _detached: Array[Node] = []

var _run_active: bool = false
var _run_frames: int = 0
var _run_seen: int = 0
var _run_next_snapshot: int = 1
var _run_info: Dictionary = {}


func _initialize() -> void:
	var args: PackedStringArray = OS.get_cmdline_user_args()
	if args.is_empty():
		printerr(MARK + "FATAL no request file")
		quit(2)
		return
	var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(args[0]))
	if typeof(parsed) != TYPE_DICTIONARY:
		printerr(MARK + "FATAL unreadable request file")
		quit(2)
		return
	_req = parsed
	_mode = str(_req.get("mode", ""))
	_detail = int(_req.get("detail", 0))
	if _mode == "run":
		_run_begin()
		return
	# Static modes: keep autoload nodes alive (scripts may name them) but out of the tree,
	# so their _ready() never runs.
	for child: Node in root.get_children():
		root.remove_child(child)
		_detached.append(child)
	var result: Dictionary = {}
	match _mode:
		"project":
			result = _do_project()
		"scripts":
			result = _do_scripts()
		"scene":
			result = _do_scene()
		"doc":
			result = _do_doc()
		"anim":
			result = _do_anim()
		_:
			result = {"error": "unknown mode " + _mode}
	_write_result(result)
	for node: Node in _detached:
		if is_instance_valid(node):
			node.free()
	_detached.clear()
	quit(0)


func _process(_delta: float) -> bool:
	if not _run_active:
		return false
	# Called at the start of every frame, before any node is processed, so _run_seen - 1
	# frames are complete here.
	_run_seen += 1
	var done: int = _run_seen - 1
	if _run_seen == _run_frames:
		# A zero-length timer fires after the nodes of this frame have been processed, which
		# is the only point from which the last frame can be seen complete.
		var timer: SceneTreeTimer = create_timer(0.0, true, false, true)
		timer.timeout.connect(_run_finish)
	elif _run_seen > _run_frames:
		_run_finish()
	elif done == _run_next_snapshot:
		_run_write(done, "partial")
		_run_next_snapshot *= 2
	return false


func _run_finish() -> void:
	if not _run_active:
		return
	_run_active = false
	_run_write(_run_frames, "completed")
	quit(0)


func _finalize() -> void:
	if _run_active:
		_run_active = false
		_run_write(maxi(_run_seen - 1, 0), "quit_early")


func _mark(what: String, tag: String) -> void:
	printerr(MARK + what + " " + tag)


func _write_result(result: Dictionary) -> void:
	var path: String = str(_req.get("out", ""))
	var file: FileAccess = FileAccess.open(path, FileAccess.WRITE)
	if file == null:
		printerr(MARK + "FATAL cannot write " + path)
		return
	file.store_string(JSON.stringify(result))
	file.close()


# ---------------------------------------------------------------- value formatting

func _lim(text: String, limit: int) -> String:
	if text.length() <= limit:
		return text
	return text.substr(0, limit) + "...(+%d chars)" % (text.length() - limit)


func _num(value: float) -> String:
	if is_finite(value) and value == roundf(value) and absf(value) < 1e15:
		return str(int(value))
	return String.num(value, 3)


func _same(a: Variant, b: Variant) -> bool:
	if typeof(a) != typeof(b):
		return false
	return a == b


func _is_default(prop: String, value: Variant, default_value: Variant) -> bool:
	if _same(value, default_value):
		return true
	# Some properties are hidden on a fresh object, so the engine reports no default for
	# them. An empty value is then taken to be the default. Names with a slash (shader
	# parameters, overrides) are always kept.
	if default_value != null or prop.contains("/"):
		return false
	match typeof(value):
		TYPE_NIL:
			return true
		TYPE_BOOL:
			return value == false
		TYPE_INT:
			return value == 0
		TYPE_FLOAT:
			return value == 0.0
		TYPE_STRING:
			return value == ""
	return false


func _fmt(value: Variant, depth: int = 0) -> String:
	var type: int = typeof(value)
	if type == TYPE_NIL:
		return "null"
	if type == TYPE_OBJECT:
		if not is_instance_valid(value):
			return "null"
		var obj: Object = value
		if obj is Resource:
			return _fmt_resource(obj as Resource, depth)
		if obj is Node:
			return "<%s %s>" % [obj.get_class(), str((obj as Node).name)]
		return "<%s>" % obj.get_class()
	if type == TYPE_STRING:
		return _lim(var_to_str(value), 400 if _detail > 0 else 120)
	if type == TYPE_ARRAY:
		var arr: Array = value
		var max_items: int = 24 if _detail > 0 else 6
		var items: PackedStringArray = PackedStringArray()
		for i: int in mini(arr.size(), max_items):
			items.append(_fmt(arr[i], depth + 1))
		if arr.size() > max_items:
			items.append("...+%d" % (arr.size() - max_items))
		return "[" + ", ".join(items) + "]"
	if type == TYPE_DICTIONARY:
		var dict: Dictionary = value
		var max_keys: int = 24 if _detail > 0 else 6
		var pairs: PackedStringArray = PackedStringArray()
		var count: int = 0
		for key: Variant in dict:
			if count >= max_keys:
				pairs.append("...+%d" % (dict.size() - max_keys))
				break
			pairs.append(_fmt(key, depth + 1) + ": " + _fmt(dict[key], depth + 1))
			count += 1
		return "{" + ", ".join(pairs) + "}"
	if type == TYPE_TRANSFORM3D or type == TYPE_BASIS:
		var basis: Basis = (value as Transform3D).basis if type == TYPE_TRANSFORM3D else value
		var deg: Vector3 = basis.get_euler() * (180.0 / PI)
		var extra: String = "  [x=%s y=%s z=%s, rotation_degrees=%s, scale=%s" % [
				_v3(basis.x), _v3(basis.y), _v3(basis.z), _v3(deg), _v3(basis.get_scale())]
		if type == TYPE_TRANSFORM3D:
			extra += ", origin=%s" % _v3((value as Transform3D).origin)
		return _lim(var_to_str(value), 400 if _detail > 0 else 160) + extra + "]"
	if type >= TYPE_PACKED_BYTE_ARRAY:
		var size: int = len(value)
		var keep: int = 32 if _detail > 0 else 8
		if size > keep:
			return "%s(%d items)" % [type_string(type), size]
	return _lim(var_to_str(value), 400 if _detail > 0 else 160)


func _v3(v: Vector3) -> String:
	return "(%s, %s, %s)" % [snappedf(v.x, 0.001), snappedf(v.y, 0.001), snappedf(v.z, 0.001)]


func _class_label(res: Resource) -> String:
	var label: String = res.get_class()
	var script: Script = res.get_script()
	if script != null:
		var global_name: String = str(script.get_global_name())
		if global_name != "":
			label = global_name
		elif script.resource_path != "":
			label += "<" + script.resource_path + ">"
	return label


func _fmt_resource(res: Resource, depth: int) -> String:
	var label: String = _class_label(res)
	var path: String = res.resource_path
	if path != "" and not path.contains("::"):
		return label + " " + path
	if path.contains("::"):
		label += "[" + path.get_slice("::", 1) + "]"
	if res.resource_name != "":
		label += " \"" + res.resource_name + "\""
	var max_depth: int = 4 if _detail > 0 else 2
	if depth >= max_depth:
		return label + "(...)"
	var fields: PackedStringArray = _resource_fields(res, depth)
	return label + "(" + ", ".join(fields) + ")"


func _resource_fields(res: Resource, depth: int) -> PackedStringArray:
	var out: PackedStringArray = PackedStringArray()
	if res is GDScript:
		var source: String = (res as GDScript).source_code
		out.append("built-in script, %d lines" % (source.count("\n") + 1))
		return out
	if res is SpriteFrames:
		var frames: SpriteFrames = res
		for anim: String in frames.get_animation_names():
			var text: String = "%s: %d frames @%s fps%s" % [
				anim, frames.get_frame_count(anim), _num(frames.get_animation_speed(anim)),
				"" if frames.get_animation_loop(anim) else " no-loop"]
			if _detail > 0:
				var shown: PackedStringArray = PackedStringArray()
				for i: int in mini(frames.get_frame_count(anim), 8):
					shown.append(_fmt(frames.get_frame_texture(anim, i), depth + 2))
				text += " [" + ", ".join(shown) + "]"
			out.append(text)
		return out
	if res is Animation:
		var anim_res: Animation = res
		out.append("length=" + _num(anim_res.length))
		if anim_res.loop_mode != Animation.LOOP_NONE:
			out.append("loop=" + ("linear" if anim_res.loop_mode == Animation.LOOP_LINEAR else "pingpong"))
		var max_tracks: int = 16 if _detail > 0 else 4
		for i: int in mini(anim_res.get_track_count(), max_tracks):
			var kind: int = anim_res.track_get_type(i)
			var kind_name: String = TRACK_TYPES[kind] if kind >= 0 and kind < TRACK_TYPES.size() else str(kind)
			var keys: int = anim_res.track_get_key_count(i)
			var text: String = "%s track %s (%d keys)" % [kind_name, str(anim_res.track_get_path(i)), keys]
			if _detail > 0:
				var shown: PackedStringArray = PackedStringArray()
				for k: int in mini(keys, 8):
					shown.append(_num(anim_res.track_get_key_time(i, k)) + "s=" + _fmt(anim_res.track_get_key_value(i, k), depth + 2))
				text += " [" + ", ".join(shown) + "]"
			out.append(text)
		if anim_res.get_track_count() > max_tracks:
			out.append("...+%d tracks" % (anim_res.get_track_count() - max_tracks))
		return out
	if res is AnimationLibrary:
		var lib: AnimationLibrary = res
		for anim_name: StringName in lib.get_animation_list():
			if _detail > 0:
				out.append(str(anim_name) + "=" + _fmt(lib.get_animation(anim_name), depth + 1))
			else:
				out.append(str(anim_name))
		return out
	var max_fields: int = 40 if _detail > 0 else 6
	var extra: int = 0
	var cls: String = res.get_class()
	var script: Script = res.get_script()
	for info: Dictionary in res.get_property_list():
		var usage: int = info["usage"]
		if usage & PROPERTY_USAGE_STORAGE == 0:
			continue
		var prop: String = info["name"]
		if SKIP_RES_PROPS.has(prop):
			continue
		var value: Variant = res.get(prop)
		var default_value: Variant = null
		if usage & PROPERTY_USAGE_SCRIPT_VARIABLE != 0 and script != null:
			default_value = script.get_property_default_value(prop)
		else:
			default_value = ClassDB.class_get_property_default_value(cls, prop)
		if _is_default(prop, value, default_value):
			continue
		if out.size() >= max_fields:
			extra += 1
			continue
		out.append(prop + "=" + _fmt_prop(value, info, depth + 1))
	if extra > 0:
		out.append("...+%d more" % extra)
	return out


func _enum_label(hint_string: String, value: int) -> String:
	var next_value: int = 0
	for part: String in hint_string.split(","):
		var label: String = part
		var number: int = next_value
		var colon: int = part.rfind(":")
		if colon >= 0 and part.substr(colon + 1).is_valid_int():
			label = part.substr(0, colon)
			number = part.substr(colon + 1).to_int()
		if number == value:
			return label.strip_edges()
		next_value = number + 1
	return ""


func _fmt_prop(value: Variant, info: Dictionary, depth: int) -> String:
	var text: String = _fmt(value, depth)
	if typeof(value) != TYPE_INT or info.is_empty():
		return text
	var hint: int = info.get("hint", PROPERTY_HINT_NONE)
	var hint_string: String = info.get("hint_string", "")
	var number: int = value
	if hint == PROPERTY_HINT_ENUM and hint_string != "":
		var label: String = _enum_label(hint_string, number)
		if label != "":
			text += " (" + label + ")"
	elif hint in [PROPERTY_HINT_LAYERS_2D_PHYSICS, PROPERTY_HINT_LAYERS_2D_RENDER, PROPERTY_HINT_LAYERS_2D_NAVIGATION,
			PROPERTY_HINT_LAYERS_3D_PHYSICS, PROPERTY_HINT_LAYERS_3D_RENDER, PROPERTY_HINT_LAYERS_3D_NAVIGATION,
			PROPERTY_HINT_LAYERS_AVOIDANCE]:
		var bits: PackedStringArray = PackedStringArray()
		for i: int in 32:
			if number & (1 << i) != 0:
				bits.append(str(i + 1))
		text += " (layers " + ",".join(bits) + ")" if not bits.is_empty() else " (no layers)"
	elif hint == PROPERTY_HINT_FLAGS and hint_string != "":
		var names: PackedStringArray = PackedStringArray()
		var bit: int = 1
		for part: String in hint_string.split(","):
			var flag: int = bit
			var flag_name: String = part
			var colon: int = part.rfind(":")
			if colon >= 0 and part.substr(colon + 1).is_valid_int():
				flag = part.substr(colon + 1).to_int()
				flag_name = part.substr(0, colon)
			if flag != 0 and number & flag == flag:
				names.append(flag_name.strip_edges())
			bit = flag * 2
		text += " (" + (" | ".join(names) if not names.is_empty() else "no flags") + ")"
	return text


func _prop_infos(obj: Object) -> Dictionary:
	var out: Dictionary = {}
	for info: Dictionary in obj.get_property_list():
		out[info["name"]] = info
	return out


# ---------------------------------------------------------------- project

func _do_project() -> Dictionary:
	var out: Dictionary = {"engine": str(Engine.get_version_info().get("string", ""))}
	var config: ConfigFile = ConfigFile.new()
	var err: int = config.load("res://project.godot")
	out["load_error"] = err
	var sections: Dictionary = {}
	var inputs: Array = []
	for section: String in config.get_sections():
		for key: String in config.get_section_keys(section):
			var value: Variant = config.get_value(section, key)
			if section == "input":
				var events: PackedStringArray = PackedStringArray()
				var deadzone: String = ""
				if typeof(value) == TYPE_DICTIONARY:
					var action: Dictionary = value
					deadzone = _fmt(action.get("deadzone", 0.5))
					var raw_events: Variant = action.get("events", [])
					if typeof(raw_events) == TYPE_ARRAY:
						for event: Variant in raw_events as Array:
							if typeof(event) == TYPE_OBJECT and is_instance_valid(event) and event is InputEvent:
								events.append((event as InputEvent).as_text())
							else:
								events.append(_fmt(event))
				inputs.append({"name": key, "events": events, "deadzone": deadzone})
				continue
			if not sections.has(section):
				sections[section] = []
			var entry: Dictionary = {"k": key, "v": _fmt(value)}
			if typeof(value) == TYPE_STRING:
				entry["s"] = value
			(sections[section] as Array).append(entry)
	out["sections"] = sections
	out["inputs"] = inputs
	out["effective"] = {
		"viewport_width": _fmt(ProjectSettings.get_setting("display/window/size/viewport_width", 0)),
		"viewport_height": _fmt(ProjectSettings.get_setting("display/window/size/viewport_height", 0)),
		"stretch_mode": str(ProjectSettings.get_setting("display/window/stretch/mode", "")),
		"stretch_aspect": str(ProjectSettings.get_setting("display/window/stretch/aspect", "")),
		"rendering_method": str(ProjectSettings.get_setting("rendering/renderer/rendering_method", "")),
		"physics_ticks": _fmt(ProjectSettings.get_setting("physics/common/physics_ticks_per_second", 0)),
	}
	return out


# ---------------------------------------------------------------- scripts

func _do_scripts() -> Dictionary:
	var results: Array = []
	var paths: Array = _req.get("paths", [])
	for item: Variant in paths:
		var path: String = str(item)
		var status: String = "ok"
		_mark("BEGIN", path)
		if not FileAccess.file_exists(path):
			status = "missing"
		else:
			var res: Resource = ResourceLoader.load(path)
			if res == null:
				status = "fail"
			elif res is Script:
				if not (res as Script).can_instantiate():
					status = "fail"
			elif res is Shader:
				# The shader is only compiled when its RID is first asked for.
				(res as Shader).get_rid()
		_mark("END", path)
		results.append({"path": path, "status": status})
	return {"results": results}


# ---------------------------------------------------------------- scene

func _norm_path(path: String) -> String:
	if path == "." or path == "":
		return "."
	if path.begins_with("./"):
		return path.substr(2)
	return path


func _collect_state(state: SceneState) -> Dictionary:
	# node path -> {"props": [[name, value]...], "type": String, "instance": bool, "count": int}
	var out: Dictionary = {}
	for i: int in state.get_node_count():
		var path: String = _norm_path(str(state.get_node_path(i)))
		var props: Array = []
		for j: int in state.get_node_property_count(i):
			props.append([str(state.get_node_property_name(i, j)), state.get_node_property_value(i, j)])
		var creates: bool = str(state.get_node_type(i)) != "" or state.get_node_instance(i) != null
		if out.has(path):
			var entry: Dictionary = out[path]
			(entry["props"] as Array).append_array(props)
			if creates:
				entry["count"] = int(entry["count"]) + 1
		else:
			out[path] = {"props": props, "type": str(state.get_node_type(i)), "count": 1 if creates else 0}
	return out


func _script_path(script: Script) -> String:
	if script == null:
		return ""
	if script.resource_path == "" or script.resource_path.contains("::"):
		return "<built-in>"
	return script.resource_path


func _warn(ctx: Dictionary, node_path: String, kind: String, message: String, node: Node = null) -> void:
	var entry: Dictionary = {"p": node_path, "k": kind, "m": message}
	if node != null:
		var scene_root: Node = ctx["root"]
		var owner_node: Node = node.owner
		if owner_node != null and owner_node != scene_root and owner_node.scene_file_path != "":
			entry["o"] = owner_node.scene_file_path + "|" + str(owner_node.get_path_to(node))
	(ctx["warnings"] as Array).append(entry)


func _type_label(info: Dictionary) -> String:
	var type: int = info.get("type", TYPE_NIL)
	var cls: String = str(info.get("class_name", ""))
	var hint: int = info.get("hint", PROPERTY_HINT_NONE)
	var hint_string: String = str(info.get("hint_string", ""))
	if type == TYPE_OBJECT:
		if (hint == PROPERTY_HINT_RESOURCE_TYPE or hint == PROPERTY_HINT_NODE_TYPE) and hint_string != "":
			return hint_string
		return cls if cls != "" else "Object"
	if type == TYPE_ARRAY and hint == PROPERTY_HINT_ARRAY_TYPE and hint_string != "":
		var inner: String = hint_string
		var colon: int = inner.rfind(":")
		if colon >= 0:
			inner = inner.substr(colon + 1)
		return "Array[" + inner + "]"
	if type == TYPE_INT and cls != "":
		return "int (enum " + cls + ")"
	if type == TYPE_NIL:
		return "Variant"
	return type_string(type)


func _class_matches(obj: Object, wanted: String) -> int:
	# 1 = matches, 0 = does not, -1 = cannot tell (a script class).
	if ClassDB.class_exists(wanted):
		return 1 if obj.is_class(wanted) else 0
	var script: Script = obj.get_script()
	while script != null:
		if str(script.get_global_name()) == wanted:
			return 1
		script = script.get_base_script()
	return -1


func _check_stored_prop(ctx: Dictionary, node: Node, rel: String, prop: String, value: Variant,
		infos: Dictionary, script_ok: bool) -> void:
	if prop.contains("/") or prop == "script":
		return
	if not infos.has(prop):
		if script_ok and not (prop in node):
			_warn(ctx, rel, "prop", "property '%s' is stored in the scene but %s has no such property; the engine ignores it"
					% [prop, node.get_class()], node)
		return
	var info: Dictionary = infos[prop]
	var declared: int = info.get("type", TYPE_NIL)
	var actual: int = typeof(value)
	if actual in [TYPE_BOOL, TYPE_INT, TYPE_FLOAT, TYPE_STRING, TYPE_STRING_NAME] and declared == actual \
			and node.get_script() == null:
		var now: Variant = node.get(prop)
		if typeof(now) == actual and now != value and not (actual == TYPE_FLOAT and is_equal_approx(now, value)):
			_warn(ctx, rel, "prop", "property '%s' is stored as %s but reads %s after loading: another stored property or the class overrides it"
					% [prop, _fmt(value), _fmt(now)], node)
	if declared == TYPE_OBJECT:
		if actual == TYPE_OBJECT and is_instance_valid(value):
			var hint: int = info.get("hint", PROPERTY_HINT_NONE)
			var hint_string: String = str(info.get("hint_string", ""))
			if hint == PROPERTY_HINT_RESOURCE_TYPE and hint_string != "":
				var verdict: int = 0
				for wanted: String in hint_string.split(","):
					var one: int = _class_matches(value as Object, wanted.strip_edges())
					if one != 0:
						verdict = one
						break
				if verdict == 0:
					_warn(ctx, rel, "prop", "property '%s' expects %s but the scene stores a %s"
							% [prop, hint_string, (value as Object).get_class()], node)
		elif actual != TYPE_NIL and actual != TYPE_OBJECT and actual != TYPE_NODE_PATH:
			_warn(ctx, rel, "prop", "property '%s' expects %s but the scene stores a %s value (%s)"
					% [prop, _type_label(info), type_string(actual), _fmt(value)], node)
	elif declared != TYPE_NIL and actual == TYPE_OBJECT and is_instance_valid(value):
		_warn(ctx, rel, "prop", "property '%s' is a %s but the scene stores a %s"
				% [prop, type_string(declared), (value as Object).get_class()], node)


func _check_exports(ctx: Dictionary, node: Node, rel: String, script: Script, stored: Dictionary) -> void:
	for info: Dictionary in script.get_script_property_list():
		var usage: int = info["usage"]
		if usage & PROPERTY_USAGE_SCRIPT_VARIABLE == 0 or usage & PROPERTY_USAGE_EDITOR == 0:
			continue
		var prop: String = info["name"]
		var type: int = info["type"]
		var value: Variant = node.get(prop)
		if type == TYPE_OBJECT:
			if value == null or not is_instance_valid(value):
				var text: String = "exported var '%s' (%s) is null" % [prop, _type_label(info)]
				if stored.has(prop) and typeof(stored[prop]) == TYPE_NODE_PATH:
					text += ("; the scene stores %s. This is not caused by loading outside the tree: the variable is null in "
							+ "the running game too. A Node-typed export set in a .tscn needs node_paths=PackedStringArray(\"%s\") "
							+ "in that node's [node] header, and the path must resolve") % [var_to_str(stored[prop]), prop]
				_warn(ctx, rel, "export", text, node)
		elif type == TYPE_NODE_PATH:
			var node_path: NodePath = value
			if node_path.is_empty():
				_warn(ctx, rel, "export", "exported NodePath '%s' is empty" % prop, node)
			elif not node_path.is_absolute() and node.get_node_or_null(node_path) == null:
				_warn(ctx, rel, "export", "exported NodePath '%s' = %s does not resolve to a node"
						% [prop, var_to_str(node_path)], node)
		elif type == TYPE_ARRAY and typeof(value) == TYPE_ARRAY:
			var nulls: int = 0
			for item: Variant in value as Array:
				if typeof(item) == TYPE_NIL or (typeof(item) == TYPE_OBJECT and not is_instance_valid(item)):
					nulls += 1
			if nulls > 0:
				_warn(ctx, rel, "export", "exported array '%s' has %d null element(s) out of %d"
						% [prop, nulls, (value as Array).size()], node)
		elif type == TYPE_STRING and int(info.get("hint", 0)) == PROPERTY_HINT_FILE:
			var file_path: String = value
			if file_path != "" and not FileAccess.file_exists(file_path) and not ResourceLoader.exists(file_path):
				_warn(ctx, rel, "export", "exported file path '%s' = \"%s\" does not exist" % [prop, file_path], node)


func _config_warnings(node: Node, is_scene_root: bool) -> PackedStringArray:
	# The engine does not expose Node.get_configuration_warnings() to scripts in 4.4, so the
	# checks the editor shows for common node types are repeated here.
	var out: PackedStringArray = PackedStringArray()
	var parent: Node = node.get_parent()
	var parent_known: bool = not is_scene_root
	if node is CollisionShape2D:
		if parent_known and not (parent is CollisionObject2D):
			out.append("CollisionShape2D only works as a direct child of an Area2D, StaticBody2D, RigidBody2D or CharacterBody2D")
		if (node as CollisionShape2D).shape == null:
			out.append("CollisionShape2D has no shape; assign a Shape2D resource to 'shape'")
	elif node is CollisionPolygon2D:
		if parent_known and not (parent is CollisionObject2D):
			out.append("CollisionPolygon2D only works as a direct child of an Area2D, StaticBody2D, RigidBody2D or CharacterBody2D")
		if (node as CollisionPolygon2D).polygon.is_empty():
			out.append("CollisionPolygon2D has an empty polygon, so it has no effect on collision")
	elif node is CollisionShape3D:
		if parent_known and not (parent is CollisionObject3D):
			out.append("CollisionShape3D only works as a direct child of an Area3D, StaticBody3D, RigidBody3D or CharacterBody3D")
		if (node as CollisionShape3D).shape == null:
			out.append("CollisionShape3D has no shape; assign a Shape3D resource to 'shape'")
	elif node is CollisionPolygon3D:
		if parent_known and not (parent is CollisionObject3D):
			out.append("CollisionPolygon3D only works as a direct child of an Area3D, StaticBody3D, RigidBody3D or CharacterBody3D")
		if (node as CollisionPolygon3D).polygon.is_empty():
			out.append("CollisionPolygon3D has an empty polygon, so it has no effect on collision")
	elif node is CollisionObject2D:
		if (node as CollisionObject2D).get_shape_owners().is_empty():
			out.append("%s has no collision shape, so it cannot collide or detect anything; add a CollisionShape2D or CollisionPolygon2D child" % node.get_class())
	elif node is CollisionObject3D:
		if (node as CollisionObject3D).get_shape_owners().is_empty() and not node.is_class("GridMap"):
			out.append("%s has no collision shape, so it cannot collide or detect anything; add a CollisionShape3D or CollisionPolygon3D child" % node.get_class())
	elif node is AnimatedSprite2D:
		if (node as AnimatedSprite2D).sprite_frames == null:
			out.append("AnimatedSprite2D has no SpriteFrames resource in 'sprite_frames', so it shows nothing")
	elif node is AnimatedSprite3D:
		if (node as AnimatedSprite3D).sprite_frames == null:
			out.append("AnimatedSprite3D has no SpriteFrames resource in 'sprite_frames', so it shows nothing")
	elif node is GPUParticles2D:
		if (node as GPUParticles2D).process_material == null:
			out.append("GPUParticles2D has no 'process_material', so particles have no behaviour")
	elif node is GPUParticles3D:
		if (node as GPUParticles3D).process_material == null:
			out.append("GPUParticles3D has no 'process_material', so particles have no behaviour")
	elif node is PathFollow2D:
		if parent_known and not (parent is Path2D):
			out.append("PathFollow2D only works as a child of a Path2D")
	elif node is PathFollow3D:
		if parent_known and not (parent is Path3D):
			out.append("PathFollow3D only works as a child of a Path3D")
	elif node is ParallaxLayer:
		if parent_known and not (parent is ParallaxBackground):
			out.append("ParallaxLayer only works as a child of a ParallaxBackground")
	elif node is PointLight2D:
		if (node as PointLight2D).texture == null:
			out.append("PointLight2D has no 'texture' with the shape of the light, so it lights nothing")
	elif node is LightOccluder2D:
		if (node as LightOccluder2D).occluder == null:
			out.append("LightOccluder2D has no 'occluder' polygon, so it has no effect")
	elif node is RemoteTransform2D:
		var remote_2d: NodePath = (node as RemoteTransform2D).remote_path
		if remote_2d.is_empty() or (not remote_2d.is_absolute() and not (node.get_node_or_null(remote_2d) is Node2D)):
			out.append("RemoteTransform2D 'remote_path' must point to a Node2D")
	elif node is RemoteTransform3D:
		var remote_3d: NodePath = (node as RemoteTransform3D).remote_path
		if remote_3d.is_empty() or (not remote_3d.is_absolute() and not (node.get_node_or_null(remote_3d) is Node3D)):
			out.append("RemoteTransform3D 'remote_path' must point to a Node3D")
	elif node is NavigationRegion2D:
		if (node as NavigationRegion2D).navigation_polygon == null:
			out.append("NavigationRegion2D has no 'navigation_polygon' resource")
	elif node is NavigationRegion3D:
		if (node as NavigationRegion3D).navigation_mesh == null:
			out.append("NavigationRegion3D has no 'navigation_mesh' resource")
	elif node is NavigationAgent2D:
		if parent_known and not (parent is Node2D):
			out.append("NavigationAgent2D only works under a Node2D parent")
	elif node is NavigationAgent3D:
		if parent_known and not (parent is Node3D):
			out.append("NavigationAgent3D only works under a Node3D parent")
	elif node is ShapeCast2D:
		if (node as ShapeCast2D).shape == null:
			out.append("ShapeCast2D has no 'shape', so it cannot detect anything")
	elif node is ShapeCast3D:
		if (node as ShapeCast3D).shape == null:
			out.append("ShapeCast3D has no 'shape', so it cannot detect anything")
	elif node is WorldEnvironment:
		var world_env: WorldEnvironment = node
		if world_env.environment == null and world_env.camera_attributes == null:
			out.append("WorldEnvironment has neither an 'environment' nor 'camera_attributes', so it has no visible effect")
	elif node is SubViewportContainer:
		var has_viewport: bool = false
		for child: Node in node.get_children():
			if child is SubViewport:
				has_viewport = true
		if not has_viewport:
			out.append("SubViewportContainer has no SubViewport child, so it displays nothing")
	elif node is ScrollContainer:
		var controls: int = 0
		for child: Node in node.get_children():
			if child is Control and not (child as Control).top_level:
				controls += 1
		if controls != 1:
			out.append("ScrollContainer is meant to have exactly one Control child (it has %d)" % controls)
	elif node is AnimationTree:
		if (node as AnimationTree).tree_root == null:
			out.append("AnimationTree has no 'tree_root' AnimationNode")
	var script: Script = node.get_script()
	if script != null and script.is_tool() and script.can_instantiate() and node.has_method("_get_configuration_warnings"):
		var custom: Variant = node.call("_get_configuration_warnings")
		if typeof(custom) == TYPE_PACKED_STRING_ARRAY or typeof(custom) == TYPE_ARRAY:
			for line: Variant in custom:
				out.append(str(line))
	return out


func _walk_scene(ctx: Dictionary, node: Node, depth: int) -> void:
	var scene_root: Node = ctx["root"]
	var is_root: bool = node == scene_root
	var rel: String = "." if is_root else str(scene_root.get_path_to(node))
	var rec: Dictionary = {"p": rel, "n": str(node.name), "d": depth, "c": node.get_class()}
	var script: Script = node.get_script()
	var script_ok: bool = true
	if script != null:
		rec["s"] = _script_path(script)
		var global_name: String = str(script.get_global_name())
		if global_name != "":
			rec["sc"] = global_name
		script_ok = script.can_instantiate()
		if not script_ok:
			var broken: Dictionary = ctx["broken"]
			if not broken.has(rec["s"]):
				broken[rec["s"]] = rel
	if not is_root and node.scene_file_path != "":
		rec["i"] = node.scene_file_path
	if node.unique_name_in_owner:
		rec["u"] = true
	var groups: PackedStringArray = PackedStringArray()
	for group: StringName in node.get_groups():
		if not str(group).begins_with("_"):
			groups.append(str(group))
	if not groups.is_empty():
		rec["g"] = groups
	if not is_root:
		if node.owner == null:
			rec["rt"] = true
		elif node.owner != scene_root:
			rec["in"] = true

	var stored_all: Dictionary = ctx["stored"]
	var entry: Variant = stored_all.get(rel)
	var stored_map: Dictionary = {}
	var all_props: bool = ctx["all_props"]
	var infos: Dictionary = {}
	if entry != null or all_props:
		infos = _prop_infos(node)
	var props: Array = []
	if entry != null:
		rec["st"] = true
		var entry_dict: Dictionary = entry
		var entry_type: String = entry_dict["type"]
		if entry_type != "" and entry_type != node.get_class() and not node.is_class(entry_type):
			_warn(ctx, rel, "class", "the scene says type=\"%s\", which is not a built-in node class here (a script class cannot be a node type); a plain %s was created instead"
					% [entry_type, node.get_class()], node)
			script_ok = false
		for pair: Array in entry_dict["props"] as Array:
			var prop: String = pair[0]
			stored_map[prop] = pair[1]
			_check_stored_prop(ctx, node, rel, prop, pair[1], infos, script_ok)
			if prop == "script":
				continue
			if prop.begins_with("metadata/_edit") and not all_props:
				continue
			if prop == "unique_name_in_owner":
				continue
			if not all_props:
				props.append([prop, _fmt_prop(pair[1], infos.get(prop, {}), 0)])
	if all_props:
		var cls: String = node.get_class()
		for info: Dictionary in node.get_property_list():
			var usage: int = info["usage"]
			if usage & PROPERTY_USAGE_STORAGE == 0:
				continue
			var prop: String = info["name"]
			if prop == "script" or prop == "unique_name_in_owner":
				continue
			var value: Variant = node.get(prop)
			var default_value: Variant = null
			if usage & PROPERTY_USAGE_SCRIPT_VARIABLE != 0 and script != null:
				default_value = script.get_property_default_value(prop)
			else:
				default_value = ClassDB.class_get_property_default_value(cls, prop)
			if _is_default(prop, value, default_value):
				continue
			props.append([prop, _fmt_prop(value, info, 0)])
	if not props.is_empty():
		rec["props"] = props
	(ctx["nodes"] as Array).append(rec)
	(ctx["by_path"] as Dictionary)[rel] = node

	if script != null and script_ok:
		_check_exports(ctx, node, rel, script, stored_map)
	for line: String in _config_warnings(node, is_root):
		_warn(ctx, rel, "config", line, node)

	var seen_names: Dictionary = {}
	for child: Node in node.get_children():
		var child_name: String = str(child.name)
		if seen_names.has(child_name):
			_warn(ctx, rel, "dup", "two children are both named \"%s\"" % child_name, node)
		seen_names[child_name] = true
		_walk_scene(ctx, child, depth + 1)


func _scan_deps(path: String, seen: Dictionary, missing: Array) -> void:
	# Loads every dependency on its own, deepest first, so that engine messages can be tied
	# to the file that caused them. The scene itself is loaded afterwards from the cache.
	for dep: String in ResourceLoader.get_dependencies(path):
		var dep_path: String = dep
		if dep.contains("::"):
			var parts: PackedStringArray = dep.split("::")
			dep_path = parts[2] if parts.size() > 2 else ""
			if parts[0].begins_with("uid://"):
				var id: int = ResourceUID.text_to_id(parts[0])
				if id != ResourceUID.INVALID_ID and ResourceUID.has_id(id):
					dep_path = ResourceUID.get_id_path(id)
				elif dep_path == "":
					dep_path = parts[0]
		if dep_path == "" or seen.has(dep_path):
			continue
		seen[dep_path] = true
		if not ResourceLoader.exists(dep_path):
			var on_disk: bool = dep_path.begins_with("res://") and FileAccess.file_exists(dep_path)
			missing.append({"path": dep_path, "by": path,
					"why": "is on disk but the engine cannot load it as a resource" if on_disk else "does not exist"})
			continue
		var ext: String = dep_path.get_extension().to_lower()
		if ext == "tscn" or ext == "tres" or ext == "scn" or ext == "res":
			_scan_deps(dep_path, seen, missing)
		_mark("BEGIN", "dep:" + dep_path)
		var res: Resource = ResourceLoader.load(dep_path)
		if res is Shader:
			(res as Shader).get_rid()
		_mark("END", "dep:" + dep_path)
		if res == null:
			missing.append({"path": dep_path, "by": path, "why": "exists but failed to load"})


func _do_scene() -> Dictionary:
	var path: String = str(_req.get("scene", ""))
	var out: Dictionary = {"scene": path, "nodes": [], "warnings": [], "missing": [], "broken": {}}
	_scan_deps(path, {path: true}, out["missing"] as Array)
	_mark("BEGIN", "load")
	var res: Resource = null
	if ResourceLoader.exists(path):
		res = ResourceLoader.load(path)
	if res is Shader:
		(res as Shader).get_rid()
	_mark("END", "load")
	if res == null:
		out["error"] = "load_failed"
		return out
	if not (res is PackedScene):
		_detail = maxi(_detail, 1)
		out["resource"] = {"class": _class_label(res), "fields": _resource_fields(res, 0)}
		return out
	var packed: PackedScene = res
	var state: SceneState = packed.get_state()
	var stored: Dictionary = _collect_state(state)
	if state.get_node_count() > 0:
		var base_scene: PackedScene = state.get_node_instance(0)
		if base_scene != null:
			out["inherits"] = base_scene.resource_path
	if not packed.can_instantiate():
		out["error"] = "empty_scene"
		return out
	_mark("BEGIN", "instantiate")
	var scene_root: Node = packed.instantiate()
	_mark("END", "instantiate")
	if scene_root == null:
		out["error"] = "instantiate_failed"
		return out
	var ctx: Dictionary = {
		"root": scene_root, "stored": stored, "nodes": out["nodes"], "warnings": out["warnings"],
		"broken": out["broken"], "by_path": {}, "all_props": bool(_req.get("all_props", false)),
	}
	_mark("BEGIN", "inspect")
	_walk_scene(ctx, scene_root, 0)
	var by_path: Dictionary = ctx["by_path"]
	var root_name: String = str(scene_root.name)
	out["root_name"] = root_name

	for stored_path: String in stored:
		var stored_entry: Dictionary = stored[stored_path]
		if int(stored_entry["count"]) > 1:
			var parent_path: String = stored_path.get_base_dir() if stored_path.contains("/") else "."
			_warn(ctx, parent_path, "dup", "the scene file defines %d nodes named \"%s\" under the same parent; the engine keeps only one"
					% [int(stored_entry["count"]), stored_path.get_file()])
		elif not by_path.has(stored_path):
			_warn(ctx, stored_path, "class", "the scene file has an entry for this node path but no such node exists after loading (wrong parent path?)")

	var conns: Dictionary = {}
	for i: int in state.get_connection_count():
		var source_path: String = _norm_path(str(state.get_connection_source(i)))
		var target_path: String = _norm_path(str(state.get_connection_target(i)))
		var signal_name: String = str(state.get_connection_signal(i))
		var method: String = str(state.get_connection_method(i))
		var target_label: String = root_name if target_path == "." else target_path
		var text: String = "%s -> %s.%s" % [signal_name, target_label, method]
		var flags: int = state.get_connection_flags(i)
		if flags & CONNECT_DEFERRED != 0:
			text += " [deferred]"
		if flags & CONNECT_ONE_SHOT != 0:
			text += " [one-shot]"
		var binds: Array = state.get_connection_binds(i)
		if not binds.is_empty():
			text += " binds=" + _fmt(binds)
		var unbinds: int = state.get_connection_unbinds(i)
		if unbinds > 0:
			text += " unbinds=%d" % unbinds
		if not conns.has(source_path):
			conns[source_path] = []
		(conns[source_path] as Array).append(text)
		var source: Node = by_path.get(source_path)
		var target: Node = by_path.get(target_path)
		if source == null:
			_warn(ctx, source_path, "conn", "connection %s: the source node does not exist" % text)
		elif not source.has_signal(signal_name):
			var source_script: Script = source.get_script()
			if source_script == null or source_script.can_instantiate():
				_warn(ctx, source_path, "conn", "connection %s: %s has no signal \"%s\"" % [text, source.get_class(), signal_name], source)
		if target == null:
			_warn(ctx, source_path, "conn", "connection %s: the target node \"%s\" does not exist" % [text, target_path])
		elif not target.has_method(method):
			var target_script: Script = target.get_script()
			if target_script == null:
				_warn(ctx, source_path, "conn", "connection %s: the target has no script, so no method \"%s\"" % [text, method], source)
			elif target_script.can_instantiate():
				_warn(ctx, source_path, "conn", "connection %s: method \"%s\" is not defined in %s" % [text, method, _script_path(target_script)], source)
	for rec: Dictionary in out["nodes"] as Array:
		if conns.has(rec["p"]):
			rec["conns"] = conns[rec["p"]]
	_mark("END", "inspect")
	scene_root.free()
	return out


# ---------------------------------------------------------------- run

func _run_begin() -> void:
	_run_frames = maxi(int(_req.get("frames", 120)), 1)
	var autoloads: PackedStringArray = PackedStringArray()
	for child: Node in root.get_children():
		autoloads.append(str(child.name))
	_run_info = {"autoloads": autoloads, "requested": str(_req.get("scene", ""))}
	var scene_path: String = str(_req.get("scene", ""))
	if scene_path == "":
		scene_path = str(ProjectSettings.get_setting("application/run/main_scene", ""))
	if scene_path == "":
		_run_info["error"] = "no main scene is set in project.godot (application/run/main_scene)"
		_write_result(_run_info)
		quit(0)
		return
	_mark("BEGIN", "load")
	var res: Resource = null
	if ResourceLoader.exists(scene_path):
		res = ResourceLoader.load(scene_path)
	_mark("END", "load")
	if res == null or not (res is PackedScene):
		_run_info["error"] = "could not load scene " + scene_path
		_write_result(_run_info)
		quit(0)
		return
	_run_info["scene"] = res.resource_path
	var packed: PackedScene = res
	var instance: Node = packed.instantiate() if packed.can_instantiate() else null
	if instance == null:
		_run_info["error"] = "could not instantiate scene " + scene_path
		_write_result(_run_info)
		quit(0)
		return
	# Same order as a normal start: autoloads are already under root, the scene goes in after
	# them, and everything becomes ready together when the first frame begins.
	root.add_child(instance)
	current_scene = instance
	_mark("BEGIN", "frames")
	_run_active = true
	_run_write(0, "started")


func _live_text(node: Node) -> String:
	var parts: PackedStringArray = PackedStringArray()
	if node is Node2D:
		var pos2: Vector2 = (node as Node2D).position
		if pos2 != Vector2.ZERO:
			parts.append("pos=(%s, %s)" % [_num(pos2.x), _num(pos2.y)])
	elif node is Control:
		var control: Control = node
		parts.append("pos=(%s, %s) size=(%s, %s)" % [_num(control.position.x), _num(control.position.y),
				_num(control.size.x), _num(control.size.y)])
	elif node is Node3D:
		var pos3: Vector3 = (node as Node3D).position
		if pos3 != Vector3.ZERO:
			parts.append("pos=(%s, %s, %s)" % [_num(pos3.x), _num(pos3.y), _num(pos3.z)])
	if node is CanvasItem and not (node as CanvasItem).visible:
		parts.append("hidden")
	elif node is Node3D and not (node as Node3D).visible:
		parts.append("hidden")
	if node is Label or node is BaseButton or node is LineEdit or node is RichTextLabel:
		var text: Variant = node.get("text")
		if typeof(text) == TYPE_STRING and str(text) != "":
			parts.append("text=" + _lim(var_to_str(text), 48))
	elif node is AnimatedSprite2D:
		parts.append("anim=%s frame=%d" % [str((node as AnimatedSprite2D).animation), (node as AnimatedSprite2D).frame])
	elif node is AnimationPlayer:
		var player: AnimationPlayer = node
		if player.is_playing():
			parts.append("playing=" + str(player.current_animation))
	return " ".join(parts)


func _snapshot_node(node: Node, depth: int, max_depth: int, out: Array) -> int:
	var rec: Dictionary = {"n": str(node.name), "d": depth, "c": node.get_class()}
	var script: Script = node.get_script()
	if script != null:
		rec["s"] = _script_path(script)
	if node.scene_file_path != "":
		rec["i"] = node.scene_file_path
	if depth >= 2 and node.owner == null:
		rec["rt"] = true
	var live: String = _live_text(node)
	if live != "":
		rec["x"] = live
	out.append(rec)
	var total: int = 0
	var shown: int = 0
	var skipped: Dictionary = {}
	for child: Node in node.get_children():
		total += 1
		if depth < max_depth and shown < MAX_SNAPSHOT_CHILDREN:
			shown += 1
			total += _snapshot_node(child, depth + 1, max_depth, out)
		else:
			var cls: String = child.get_class()
			skipped[cls] = int(skipped.get(cls, 0)) + 1
			total += _count_descendants(child)
	rec["k"] = total
	if not skipped.is_empty():
		rec["more"] = skipped
	return total


func _count_descendants(node: Node) -> int:
	var total: int = 0
	for child: Node in node.get_children():
		total += 1 + _count_descendants(child)
	return total


func _run_write(done: int, status: String) -> void:
	# The tree may already be gone when the game quits by itself; the last good snapshot is
	# kept in _run_info so the report can still show it.
	if is_instance_valid(root) and root.get_child_count() > 0:
		var nodes: Array = []
		_snapshot_node(root, 0, maxi(int(_req.get("depth", 4)), 1), nodes)
		_run_info["nodes"] = nodes
		_run_info["nodes_frame"] = done
		_run_info["paused"] = paused
		var scene: Node = current_scene
		if scene != null and is_instance_valid(scene):
			_run_info["current_scene"] = scene.scene_file_path
	var info: Dictionary = _run_info.duplicate()
	info["status"] = status
	info["frames_done"] = done
	_write_result(info)


# ---------------------------------------------------------------- doc

func _arg_type(info: Dictionary, is_return: bool) -> String:
	var type: int = info.get("type", TYPE_NIL)
	if type == TYPE_NIL:
		var usage: int = info.get("usage", 0)
		if is_return and usage & PROPERTY_USAGE_NIL_IS_VARIANT == 0:
			return "void"
		return "Variant"
	return _type_label(info)


func _signature(method: Dictionary) -> String:
	var args: Array = method.get("args", [])
	var defaults: Array = method.get("default_args", [])
	var first_default: int = args.size() - defaults.size()
	var parts: PackedStringArray = PackedStringArray()
	for i: int in args.size():
		var arg: Dictionary = args[i]
		var text: String = "%s: %s" % [str(arg.get("name", "arg%d" % i)), _arg_type(arg, false)]
		if i >= first_default and i - first_default < defaults.size():
			text += " = " + _fmt(defaults[i - first_default])
		parts.append(text)
	var flags: int = method.get("flags", 0)
	if flags & METHOD_FLAG_VARARG != 0:
		parts.append("...")
	return "%s(%s)" % [str(method.get("name", "")), ", ".join(parts)]


func _doc_class(cls: String) -> Dictionary:
	var out: Dictionary = {"class": cls}
	var accessors: Dictionary = {}
	var props: Array = []
	for info: Dictionary in ClassDB.class_get_property_list(cls, true):
		var usage: int = info["usage"]
		if usage & (PROPERTY_USAGE_CATEGORY | PROPERTY_USAGE_GROUP | PROPERTY_USAGE_SUBGROUP) != 0:
			continue
		var prop: String = info["name"]
		var setter: String = str(ClassDB.class_get_property_setter(cls, prop))
		var getter: String = str(ClassDB.class_get_property_getter(cls, prop))
		if setter != "":
			accessors[setter] = true
		if getter != "":
			accessors[getter] = true
		var text: String = "%s: %s" % [prop, _type_label(info)]
		var default_value: Variant = ClassDB.class_get_property_default_value(cls, prop)
		if default_value != null or int(info["type"]) == TYPE_OBJECT:
			text += " = " + _fmt(default_value)
		var hint: int = info.get("hint", PROPERTY_HINT_NONE)
		var hint_string: String = str(info.get("hint_string", ""))
		if hint == PROPERTY_HINT_ENUM and hint_string != "":
			text += "  {" + _lim(hint_string, 140) + "}"
		elif hint == PROPERTY_HINT_RANGE and hint_string != "":
			text += "  range(" + hint_string + ")"
		if usage & PROPERTY_USAGE_STORAGE == 0:
			text += "  [not saved]"
		props.append({"n": prop, "t": text})
	out["props"] = props
	var methods: Array = []
	for method: Dictionary in ClassDB.class_get_method_list(cls, true):
		var method_name: String = str(method.get("name", ""))
		var text: String = _signature(method) + " -> " + _arg_type(method.get("return", {}), true)
		var flags: int = method.get("flags", 0)
		if flags & METHOD_FLAG_VIRTUAL != 0:
			text += "  [virtual]"
		if flags & METHOD_FLAG_STATIC != 0:
			text += "  [static]"
		if flags & METHOD_FLAG_CONST != 0:
			text += "  [const]"
		var rec: Dictionary = {"n": method_name, "t": text}
		if accessors.has(method_name):
			rec["a"] = true
		methods.append(rec)
	out["methods"] = methods
	var signals: Array = []
	for sig: Dictionary in ClassDB.class_get_signal_list(cls, true):
		signals.append({"n": str(sig.get("name", "")), "t": _signature(sig)})
	out["signals"] = signals
	var enums: Array = []
	var in_enum: Dictionary = {}
	for enum_name: String in ClassDB.class_get_enum_list(cls, true):
		var constants: PackedStringArray = PackedStringArray()
		for constant: String in ClassDB.class_get_enum_constants(cls, enum_name, true):
			in_enum[constant] = true
			constants.append("%s=%d" % [constant, ClassDB.class_get_integer_constant(cls, constant)])
		enums.append({"n": enum_name, "c": constants})
	var loose: PackedStringArray = PackedStringArray()
	for constant: String in ClassDB.class_get_integer_constant_list(cls, true):
		if not in_enum.has(constant):
			loose.append("%s=%d" % [constant, ClassDB.class_get_integer_constant(cls, constant)])
	if not loose.is_empty():
		enums.append({"n": "constants", "c": loose})
	out["enums"] = enums
	return out


func _do_doc() -> Dictionary:
	var cls: String = str(_req.get("class", ""))
	if not ClassDB.class_exists(cls):
		var known: PackedStringArray = ClassDB.get_class_list()
		for name: String in known:
			if name.to_lower() == cls.to_lower():
				cls = name
				break
	if not ClassDB.class_exists(cls):
		return {"unknown": true, "classes": ClassDB.get_class_list()}
	var chain: PackedStringArray = PackedStringArray()
	var current: String = cls
	while current != "":
		chain.append(current)
		current = str(ClassDB.get_parent_class(current))
	var sections: Array = []
	for name: String in chain:
		sections.append(_doc_class(name))
	var children: PackedStringArray = PackedStringArray()
	for name: String in ClassDB.get_inheriters_from_class(cls):
		if str(ClassDB.get_parent_class(name)) == cls:
			children.append(name)
	children.sort()
	return {"class": cls, "chain": chain, "sections": sections, "instantiable": ClassDB.can_instantiate(cls),
			"children": children}


# ---------------------------------------------------------------- anim (AnimationPlayer, AnimatedSprite2D, Sprite2D)

const INTERP_NAMES: Array[String] = ["nearest", "linear", "cubic", "linear_angle", "cubic_angle"]
const UPDATE_NAMES: Array[String] = ["continuous", "discrete", "capture"]
const MAX_KEYS_SENT: int = 400


func _tex_info(tex: Texture2D) -> Dictionary:
	if tex == null:
		return {"path": ""}
	if tex is AtlasTexture:
		var atlas_tex: AtlasTexture = tex
		var r: Rect2 = atlas_tex.region
		var atlas_path: String = ""
		if atlas_tex.atlas != null:
			atlas_path = atlas_tex.atlas.resource_path
		return {"path": atlas_path, "region": [r.position.x, r.position.y, r.size.x, r.size.y]}
	return {"path": tex.resource_path, "size": [tex.get_width(), tex.get_height()]}


func _anim_candidates(node: Node, scene_root: Node, out: Array) -> void:
	if out.size() >= 40:
		return
	if node is AnimationPlayer or node is AnimatedSprite2D or node is AnimatedSprite3D or node is Sprite2D or node is Sprite3D:
		out.append([("." if node == scene_root else str(scene_root.get_path_to(node))), node.get_class()])
	for child: Node in node.get_children():
		_anim_candidates(child, scene_root, out)


func _first_of(node: Node, classes: Array[String]) -> Node:
	for cls: String in classes:
		var found: Node = _first_class(node, cls)
		if found != null:
			return found
	return null


func _first_class(node: Node, cls: String) -> Node:
	if node.is_class(cls):
		return node
	for child: Node in node.get_children():
		var found: Node = _first_class(child, cls)
		if found != null:
			return found
	return null


func _do_anim() -> Dictionary:
	var path: String = str(_req.get("scene", ""))
	var want: String = str(_req.get("node", "")).strip_edges()
	var res: Resource = null
	_mark("BEGIN", "load")
	if ResourceLoader.exists(path):
		res = ResourceLoader.load(path)
	_mark("END", "load")
	if res == null or not (res is PackedScene) or not (res as PackedScene).can_instantiate():
		return {"error": "load_failed"}
	_mark("BEGIN", "instantiate")
	var scene_root: Node = (res as PackedScene).instantiate()
	_mark("END", "instantiate")
	if scene_root == null:
		return {"error": "load_failed"}
	var candidates: Array = []
	_anim_candidates(scene_root, scene_root, candidates)
	var node: Node = null
	if want == "":
		node = _first_of(scene_root, ["AnimationPlayer", "AnimatedSprite2D", "AnimatedSprite3D"])
	else:
		if want.begins_with("./"):
			want = want.substr(2)
		if want == "." or want == str(scene_root.name):
			node = scene_root
		else:
			if want.begins_with(str(scene_root.name) + "/"):
				var inner: String = want.substr(str(scene_root.name).length() + 1)
				if scene_root.get_node_or_null(NodePath(inner)) != null:
					want = inner
			node = scene_root.get_node_or_null(NodePath(want))
	var out: Dictionary = {"root_name": str(scene_root.name), "candidates": candidates}
	if node == null:
		out["error"] = "no_node"
		scene_root.free()
		return out
	out["path"] = "." if node == scene_root else str(scene_root.get_path_to(node))
	out["class"] = node.get_class()
	_mark("BEGIN", "inspect")
	if node is AnimationPlayer:
		out["player"] = _anim_player(node as AnimationPlayer)
	elif node is AnimatedSprite2D or node is AnimatedSprite3D:
		out["animsprite"] = _anim_sprite(node)
	elif node is Sprite2D or node is Sprite3D:
		out["sprite"] = _sprite_info(node)
	else:
		out["error"] = "unsupported"
	_mark("END", "inspect")
	scene_root.free()
	return out


func _sprite_info(node: Node) -> Dictionary:
	var info: Dictionary = {"tex": _tex_info(node.get("texture")), "h": int(node.get("hframes")), "v": int(node.get("vframes")),
			"frame": int(node.get("frame"))}
	if bool(node.get("region_enabled")):
		var r: Rect2 = node.get("region_rect")
		info["region"] = [r.position.x, r.position.y, r.size.x, r.size.y]
	return info


func _anim_sprite(node: Node) -> Dictionary:
	var out: Dictionary = {"autoplay": str(node.get("autoplay")), "animation": str(node.get("animation")),
			"speed_scale": float(node.get("speed_scale")), "frame": int(node.get("frame")), "anims": []}
	var frames: SpriteFrames = node.get("sprite_frames")
	if frames == null:
		out["no_frames"] = true
		return out
	out["frames_res"] = frames.resource_path
	for anim: String in frames.get_animation_names():
		var rec: Dictionary = {"name": anim, "fps": frames.get_animation_speed(anim), "loop": frames.get_animation_loop(anim),
				"frames": []}
		for i: int in frames.get_frame_count(anim):
			var info: Dictionary = _tex_info(frames.get_frame_texture(anim, i))
			info["d"] = frames.get_frame_duration(anim, i)
			(rec["frames"] as Array).append(info)
		(out["anims"] as Array).append(rec)
	return out


func _key_text(anim: Animation, track: int, key: int) -> String:
	match anim.track_get_type(track):
		Animation.TYPE_METHOD:
			var args: PackedStringArray = PackedStringArray()
			for arg: Variant in anim.method_track_get_params(track, key):
				args.append(_lim(_fmt(arg), 40))
			return "%s(%s)" % [str(anim.method_track_get_name(track, key)), ", ".join(args)]
		Animation.TYPE_BEZIER:
			return _num(anim.bezier_track_get_key_value(track, key))
		Animation.TYPE_AUDIO:
			var stream: Resource = anim.audio_track_get_key_stream(track, key)
			if stream == null:
				return "null"
			return stream.resource_path if stream.resource_path != "" else stream.get_class()
		Animation.TYPE_ANIMATION:
			return "\"%s\"" % str(anim.animation_track_get_key_animation(track, key))
	return _value_text(anim.track_get_key_value(track, key))


func _value_text(value: Variant) -> String:
	if typeof(value) == TYPE_FLOAT:
		return _num(value)
	if typeof(value) == TYPE_VECTOR2:
		var v: Vector2 = value
		return "(%s, %s)" % [_num(v.x), _num(v.y)]
	return _lim(_fmt(value), 60)


func _last_key(anim: Animation, track: int, time: float) -> int:
	var found: int = -1
	for k: int in anim.track_get_key_count(track):
		if anim.track_get_key_time(track, k) <= time + 0.000001:
			found = k
	return found


func _sample(anim: Animation, track: int, time: float) -> String:
	var kind: int = anim.track_get_type(track)
	var keys: int = anim.track_get_key_count(track)
	if keys == 0:
		return "(no keys)"
	match kind:
		Animation.TYPE_VALUE:
			var first: Variant = anim.track_get_key_value(track, 0)
			var smooth: bool = anim.value_track_get_update_mode(track) == Animation.UPDATE_CONTINUOUS \
					and not (typeof(first) in [TYPE_BOOL, TYPE_STRING, TYPE_STRING_NAME, TYPE_OBJECT, TYPE_NIL, TYPE_NODE_PATH])
			if smooth:
				return _value_text(anim.value_track_interpolate(track, time))
		Animation.TYPE_BEZIER:
			return _num(anim.bezier_track_interpolate(track, time))
		Animation.TYPE_POSITION_3D:
			return _value_text(anim.position_track_interpolate(track, time))
		Animation.TYPE_ROTATION_3D:
			return _value_text(anim.rotation_track_interpolate(track, time))
		Animation.TYPE_SCALE_3D:
			return _value_text(anim.scale_track_interpolate(track, time))
		Animation.TYPE_BLEND_SHAPE:
			return _num(anim.blend_shape_track_interpolate(track, time))
	var key: int = _last_key(anim, track, time)
	if key < 0:
		return "(not set yet)"
	return _key_text(anim, track, key)


func _anim_player(player: AnimationPlayer) -> Dictionary:
	var only: String = str(_req.get("anim", ""))
	var times: Array = _req.get("at", [])
	var root_target: Node = player.get_node_or_null(player.root_node)
	var out: Dictionary = {"autoplay": str(player.autoplay), "root_node": str(player.root_node), "anims": [],
			"root_class": root_target.get_class() if root_target != null else "",
			"root_name": str(root_target.name) if root_target != null else ""}
	for anim_name: String in player.get_animation_list():
		var anim: Animation = player.get_animation(anim_name)
		if anim == null:
			continue
		var rec: Dictionary = {"name": str(anim_name), "length": anim.length, "loop": int(anim.loop_mode), "step": anim.step,
				"tracks": anim.get_track_count()}
		(out["anims"] as Array).append(rec)
		if only != "" and str(anim_name) != only:
			continue
		var tracks: Array = []
		for i: int in anim.get_track_count():
			tracks.append(_track_info(anim, i, root_target))
		rec["detail"] = tracks
		if not times.is_empty():
			var samples: Array = []
			for t_value: Variant in times:
				var t: float = float(t_value)
				var local: float = t
				var wrapped: String = ""
				if anim.length > 0.0 and t > anim.length + 0.000001:
					if anim.loop_mode == Animation.LOOP_LINEAR:
						local = fposmod(t, anim.length)
						wrapped = "loop"
					elif anim.loop_mode == Animation.LOOP_PINGPONG:
						local = pingpong(t, anim.length)
						wrapped = "pingpong"
					else:
						local = anim.length
						wrapped = "end"
				var values: Array = []
				var fired: PackedStringArray = PackedStringArray()
				for i: int in anim.get_track_count():
					if anim.track_get_type(i) == Animation.TYPE_METHOD:
						for k: int in anim.track_get_key_count(i):
							if anim.track_get_key_time(i, k) <= local + 0.000001:
								fired.append(_key_text(anim, i, k))
					else:
						values.append([i, _sample(anim, i, local)])
				samples.append({"t": t, "local": local, "wrapped": wrapped, "values": values, "fired": fired})
			rec["at"] = samples
	return out


func _track_info(anim: Animation, i: int, root_target: Node) -> Dictionary:
	var kind: int = anim.track_get_type(i)
	var path: NodePath = anim.track_get_path(i)
	var rec: Dictionary = {"i": i, "type": TRACK_TYPES[kind] if kind >= 0 and kind < TRACK_TYPES.size() else str(kind),
			"path": str(path), "on": anim.track_is_enabled(i), "wrap": anim.track_get_interpolation_loop_wrap(i)}
	var interp: int = anim.track_get_interpolation_type(i)
	rec["interp"] = INTERP_NAMES[interp] if interp >= 0 and interp < INTERP_NAMES.size() else str(interp)
	if kind == Animation.TYPE_VALUE:
		var update: int = anim.value_track_get_update_mode(i)
		rec["update"] = UPDATE_NAMES[update] if update >= 0 and update < UPDATE_NAMES.size() else str(update)
	var target: Node = null
	if root_target == null:
		rec["why"] = "root_node does not resolve"
	else:
		var names: String = str(path.get_concatenated_names())
		target = root_target if names == "" else root_target.get_node_or_null(NodePath(names))
		if target == null:
			rec["why"] = "no node \"%s\" under %s" % [names, str(root_target.name)]
	var sub: String = str(path.get_concatenated_subnames())
	if target != null:
		rec["target"] = target.get_class()
		if sub != "" and (kind == Animation.TYPE_VALUE or kind == Animation.TYPE_BEZIER):
			var base: String = str(path.get_subname(0))
			var infos: Dictionary = _prop_infos(target)
			if infos.has(base):
				var info: Dictionary = infos[base]
				if path.get_subname_count() == 1:
					rec["ptype"] = type_string(int(info["type"])) if int(info["type"]) != TYPE_NIL else "Variant"
				else:
					rec["ptype"] = type_string(typeof(target.get_indexed(NodePath(sub))))
			elif base in target:
				rec["ptype"] = type_string(typeof(target.get(base)))
			else:
				var script: Script = target.get_script()
				if script == null or script.can_instantiate():
					rec["why"] = "%s has no property \"%s\"" % [target.get_class(), base]
		if (target is Sprite2D or target is Sprite3D) and (sub == "frame" or sub == "frame_coords"):
			rec["sprite"] = {"h": int(target.get("hframes")), "v": int(target.get("vframes")), "tex": _tex_info(target.get("texture"))}
	var keys: Array = []
	var ints: Array = []
	var missing: PackedStringArray = PackedStringArray()
	var count: int = anim.track_get_key_count(i)
	rec["n"] = count
	for k: int in mini(count, MAX_KEYS_SENT):
		var key: Array = [anim.track_get_key_time(i, k), _key_text(anim, i, k)]
		var trans: float = anim.track_get_key_transition(i, k)
		if kind != Animation.TYPE_METHOD and not is_equal_approx(trans, 1.0):
			key.append(trans)
		keys.append(key)
		if kind == Animation.TYPE_VALUE:
			var value: Variant = anim.track_get_key_value(i, k)
			if k == 0:
				rec["vtype"] = type_string(typeof(value))
			if typeof(value) == TYPE_INT or typeof(value) == TYPE_FLOAT:
				ints.append(int(value))
			elif typeof(value) == TYPE_VECTOR2I or typeof(value) == TYPE_VECTOR2:
				ints.append([int(value.x), int(value.y)])
		elif kind == Animation.TYPE_METHOD and target != null:
			var method: String = str(anim.method_track_get_name(i, k))
			var script: Script = target.get_script()
			if not target.has_method(method) and (script == null or script.can_instantiate()) and not missing.has(method):
				missing.append(method)
	rec["keys"] = keys
	if rec.has("sprite"):
		rec["ints"] = ints
	if not missing.is_empty():
		rec["missing"] = missing
	return rec
