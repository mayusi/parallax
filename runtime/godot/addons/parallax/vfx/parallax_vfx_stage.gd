class_name ParallaxVfxStage
extends Node3D

## Parallax VFX v3.2 Live Godot 4 Stage Player.
## Drives scenes compiled by kit/engines/godot/vfx/compiler.py (and optional Parallax metadata):
##   - Deterministic beat clock: play(), seek(t), pause(), stop()
##   - Per-layer [at, at + life] visibility, opacity curves, 4x4 flipbook stepping, and UV scroll
##   - Multi-POV parity via ParallaxVfxPov (edgeFade, povTilt, groundLift + floor-clearance guard)
##   - 4-tier distance + rolling FPS LOD matching src/kit/VfxPool.luau (hero / mid / low / culled)

signal beat_reached(beat_name: String, time_sec: float)
signal completed()

const LOD_TIERS: Array[String] = ["hero", "mid", "low", "culled"]
const LOD_CONFIG: Dictionary = {
	"hero": {"tier": "hero", "emit_scale": 1.0, "allow_distortion": true, "allow_lights": true, "step_rate": 60.0},
	"mid": {"tier": "mid", "emit_scale": 0.6, "allow_distortion": true, "allow_lights": true, "step_rate": 30.0},
	"low": {"tier": "low", "emit_scale": 0.25, "allow_distortion": false, "allow_lights": false, "step_rate": 15.0},
	"culled": {"tier": "culled", "emit_scale": 0.0, "allow_distortion": false, "allow_lights": false, "step_rate": 0.0},
}

@export var duration: float = 1.0
@export var autoplay: bool = false
@export var loop: bool = false
@export var free_on_complete: bool = false
@export var force_hero_lod: bool = false
@export var stage_scale: float = 1.0
@export var floor_y: float = 0.0
@export var hero_dist: float = 45.0
@export var mid_dist: float = 120.0
@export var low_dist: float = 260.0
@export var beats: Dictionary = {}

var playing: bool = false
var current_time: float = 0.0
var time_scale: float = 1.0
var current_lod: Dictionary = LOD_CONFIG["hero"].duplicate()

var _anim_player: AnimationPlayer = null
var _layers: Array[Dictionary] = []
var _fired_beats: Dictionary = {}
var _fps_ema: float = 60.0
var _step_accum: float = 0.0


static func evaluate_lod(
	distance: float,
	fps: float = 60.0,
	d_hero: float = 45.0,
	d_mid: float = 120.0,
	d_low: float = 260.0
) -> Dictionary:
	var d: float = maxf(0.0, distance)
	var rate: float = fps if fps > 0.0 else 60.0

	var idx: int = 0
	if d <= d_hero:
		idx = 0
	elif d <= d_mid:
		idx = 1
	elif d <= d_low:
		idx = 2
	else:
		idx = 3

	if rate < 20.0:
		idx = mini(3, idx + 2)
	elif rate < 30.0:
		idx = mini(3, idx + 1)
	elif rate < 45.0 and idx == 0:
		idx = 1

	if rate < 20.0 and d > 90.0:
		idx = 3

	var key: String = LOD_TIERS[idx]
	return (LOD_CONFIG[key] as Dictionary).duplicate()


static func should_step(step_rate: float, accum: float, dt: float) -> Dictionary:
	if step_rate <= 0.0:
		return {"step": false, "accum": 0.0, "dt": 0.0}
	if step_rate >= 60.0:
		return {"step": true, "accum": 0.0, "dt": dt}
	var interval: float = 1.0 / step_rate
	var next_accum: float = accum + maxf(0.0, dt)
	if next_accum >= interval - 1e-6:
		return {"step": true, "accum": maxf(0.0, next_accum - interval), "dt": next_accum}
	return {"step": false, "accum": next_accum, "dt": 0.0}


func _ready() -> void:
	_discover_children()
	if autoplay:
		play()


func _discover_children() -> void:
	_layers.clear()
	_anim_player = get_node_or_null("AnimationPlayer") as AnimationPlayer
	if _anim_player != null and _anim_player.has_animation("play"):
		var anim: Animation = _anim_player.get_animation("play")
		if anim != null and anim.length > 0.0:
			duration = maxf(duration, anim.length)

	for child in get_children():
		if child is AnimationPlayer:
			continue
		if not (child is Node3D):
			continue
		var node3d: Node3D = child as Node3D
		var layer_kind: String = str(_get_meta_any(node3d, ["parallax_layer_kind", "vfx_node_type"], _infer_kind(node3d)))
		var at_sec: float = float(_get_meta_any(node3d, ["parallax_at", "vfx_start"], 0.0))
		var life_sec: float = float(_get_meta_any(node3d, ["parallax_life", "vfx_duration"], maxf(0.05, duration - at_sec)))
		var edge_fade: float = float(_get_meta_any(node3d, ["parallax_edge_fade"], 0.0))
		var pov_tilt: float = float(_get_meta_any(node3d, ["parallax_pov_tilt"], 0.0))
		var ground_lift: float = float(_get_meta_any(node3d, ["parallax_ground_lift"], 0.0))
		var is_distortion: bool = bool(_get_meta_any(node3d, ["parallax_distortion"], false))
		var shell_name: String = str(_get_meta_any(node3d, ["parallax_shell"], ""))

		var fb_raw: Variant = _get_meta_any(node3d, ["parallax_flipbook"], null)
		var fb_cols: int = 1
		var fb_rows: int = 1
		var fb_fps: float = 24.0
		var fb_loop: bool = false
		if fb_raw is Dictionary:
			var fbd: Dictionary = fb_raw as Dictionary
			fb_cols = maxi(1, int(fbd.get("cols", fbd.get("grid", 1))))
			fb_rows = maxi(1, int(fbd.get("rows", fbd.get("grid", 1))))
			fb_fps = float(fbd.get("fps", 24.0))
			fb_loop = str(fbd.get("mode", "OneShot")).to_lower() == "loop"

		var scroll_raw: Variant = _get_meta_any(node3d, ["parallax_scroll_uv"], Vector2.ZERO)
		var scroll_uv: Vector2 = Vector2.ZERO
		if scroll_raw is Vector2:
			scroll_uv = scroll_raw as Vector2
		elif scroll_raw is Array and (scroll_raw as Array).size() >= 2:
			var arr: Array = scroll_raw as Array
			scroll_uv = Vector2(float(arr[0]), float(arr[1]))

		var base_opacity: float = 1.0
		if node3d is MeshInstance3D:
			var mat: Material = (node3d as MeshInstance3D).material_override
			if mat is ShaderMaterial:
				var p_op: Variant = (mat as ShaderMaterial).get_shader_parameter("opacity")
				if p_op is float or p_op is int:
					base_opacity = float(p_op)
				var p_scroll: Variant = (mat as ShaderMaterial).get_shader_parameter("uv_scroll")
				if scroll_uv == Vector2.ZERO and p_scroll is Vector2:
					scroll_uv = p_scroll as Vector2

		var base_amount: int = 0
		if node3d is GPUParticles3D:
			base_amount = (node3d as GPUParticles3D).amount

		var base_energy: float = 1.0
		if node3d is OmniLight3D:
			base_energy = (node3d as OmniLight3D).light_energy

		_layers.append({
			"node": node3d,
			"kind": layer_kind,
			"shell": shell_name,
			"at": at_sec,
			"life": maxf(0.02, life_sec),
			"edge_fade": edge_fade,
			"pov_tilt": pov_tilt,
			"ground_lift": ground_lift,
			"distortion": is_distortion,
			"base_transform": node3d.transform,
			"base_opacity": base_opacity,
			"base_amount": base_amount,
			"base_energy": base_energy,
			"fb_cols": fb_cols,
			"fb_rows": fb_rows,
			"fb_fps": fb_fps,
			"fb_loop": fb_loop,
			"scroll_uv": scroll_uv,
			"has_explicit_window": node3d.has_meta("parallax_at") or node3d.has_meta("vfx_start"),
		})
		duration = maxf(duration, at_sec + life_sec)


func play(from_time: float = 0.0) -> void:
	if _layers.is_empty():
		_discover_children()
	playing = true
	_fired_beats.clear()
	_step_accum = 0.0
	current_time = clampf(from_time, 0.0, duration)
	if _anim_player != null and _anim_player.has_animation("play"):
		_anim_player.play("play")
		_anim_player.seek(current_time, true)
	_apply_frame(current_time)


func seek(t: float) -> void:
	current_time = clampf(t, 0.0, duration)
	if _anim_player != null and _anim_player.has_animation("play"):
		if not _anim_player.is_playing():
			_anim_player.play("play")
			_anim_player.pause()
		_anim_player.seek(current_time, true)
	_apply_frame(current_time)


func pause() -> void:
	playing = false
	if _anim_player != null:
		_anim_player.pause()


func stop() -> void:
	playing = false
	current_time = 0.0
	_fired_beats.clear()
	_step_accum = 0.0
	if _anim_player != null:
		_anim_player.stop()
	_reset_layers()


func _process(delta: float) -> void:
	if not playing:
		return
	if delta > 1e-5:
		var inst_fps: float = clampf(1.0 / delta, 5.0, 240.0)
		_fps_ema = lerpf(_fps_ema, inst_fps, 0.1)

	var cam: Camera3D = get_viewport().get_camera_3d() if get_viewport() != null else null
	var dist: float = 0.0
	if cam != null:
		dist = global_position.distance_to(cam.global_position)

	if force_hero_lod:
		current_lod = (LOD_CONFIG["hero"] as Dictionary).duplicate()
	else:
		current_lod = evaluate_lod(dist, _fps_ema, hero_dist, mid_dist, low_dist)

	var scaled_dt: float = delta * maxf(0.0, time_scale)
	current_time += scaled_dt

	for beat_key in beats.keys():
		if not _fired_beats.has(beat_key) and current_time >= float(beats[beat_key]):
			_fired_beats[beat_key] = true
			beat_reached.emit(str(beat_key), current_time)

	if current_time >= duration:
		if loop:
			current_time = fmod(current_time, maxf(0.05, duration))
			_fired_beats.clear()
			if _anim_player != null and _anim_player.has_animation("play"):
				_anim_player.seek(current_time, true)
		else:
			current_time = duration
			_apply_frame(current_time)
			playing = false
			_reset_layers()
			completed.emit()
			if free_on_complete:
				queue_free()
			return

	var step_rate: float = float(current_lod.get("step_rate", 60.0))
	var gate: Dictionary = should_step(step_rate, _step_accum, scaled_dt)
	_step_accum = float(gate["accum"])
	if not bool(gate["step"]):
		if str(current_lod.get("tier", "hero")) == "culled":
			_set_visuals_culled()
		return

	_apply_frame(current_time)


func _apply_frame(t: float) -> void:
	var cam: Camera3D = get_viewport().get_camera_3d() if get_viewport() != null else null
	var cam_pos: Vector3 = cam.global_position if cam != null else (global_position + Vector3(0.0, 4.0, 20.0))
	var emit_scale: float = float(current_lod.get("emit_scale", 1.0))
	var allow_lights: bool = bool(current_lod.get("allow_lights", true))
	var allow_distortion: bool = bool(current_lod.get("allow_distortion", true))
	var is_culled: bool = str(current_lod.get("tier", "hero")) == "culled"

	for entry in _layers:
		var node: Node3D = entry["node"] as Node3D
		if not is_instance_valid(node):
			continue
		var at_sec: float = float(entry["at"])
		var life_sec: float = float(entry["life"])
		var age: float = t - at_sec
		var active: bool = (age >= 0.0 and age <= life_sec) and not is_culled

		if bool(entry["distortion"]) and not allow_distortion:
			active = false

		if node is OmniLight3D:
			var light_node: OmniLight3D = node as OmniLight3D
			light_node.visible = active and allow_lights
			if not allow_lights:
				light_node.light_energy = 0.0
			continue

		if node is GPUParticles3D:
			var gp: GPUParticles3D = node as GPUParticles3D
			var target_amt: int = maxi(1, int(round(float(entry["base_amount"]) * emit_scale))) if emit_scale > 0.0 else 1
			if gp.amount != target_amt:
				gp.amount = target_amt
			if bool(entry["has_explicit_window"]) or is_culled:
				gp.emitting = active and emit_scale > 0.0
			continue

		if node is AudioStreamPlayer3D:
			continue

		if bool(entry["has_explicit_window"]) or is_culled or (bool(entry["distortion"]) and not allow_distortion):
			node.visible = active

		if not active:
			continue

		var u: float = clampf(age / maxf(0.02, life_sec), 0.0, 1.0)
		var edge_fade: float = float(entry["edge_fade"])
		var pov_tilt: float = float(entry["pov_tilt"])
		var ground_lift: float = float(entry["ground_lift"])
		var base_opacity: float = float(entry["base_opacity"])

		if node is MeshInstance3D:
			var mesh_node: MeshInstance3D = node as MeshInstance3D
			var mat: Material = mesh_node.material_override
			if mat is ShaderMaterial:
				var sm: ShaderMaterial = mat as ShaderMaterial
				var live_op: Variant = sm.get_shader_parameter("opacity")
				if live_op is float or live_op is int:
					base_opacity = float(live_op)
				var cols: int = int(entry["fb_cols"])
				var rows: int = int(entry["fb_rows"])
				var total_frames: int = cols * rows
				if total_frames > 1:
					var frame_idx: float = 0.0
					if bool(entry["fb_loop"]):
						frame_idx = fmod(floor(age * float(entry["fb_fps"])), float(total_frames))
					else:
						frame_idx = clampf(floor(u * float(total_frames)), 0.0, float(total_frames - 1))
					sm.set_shader_parameter("flipbook_grid", Vector2(float(cols), float(rows)))
					sm.set_shader_parameter("flipbook_frame", frame_idx)
				sm.set_shader_parameter("uv_scroll", entry["scroll_uv"] as Vector2)
				sm.set_shader_parameter("elapsed_time", age)

		if edge_fade > 0.0 or pov_tilt > 0.0 or ground_lift > 0.0:
			var is_ground_card: bool = str(entry["kind"]) in ["surface_decal", "particle_emitter"]
			ParallaxVfxPov.apply_to_node(
				node,
				entry["base_transform"] as Transform3D,
				cam_pos,
				edge_fade,
				pov_tilt,
				ground_lift,
				base_opacity,
				stage_scale,
				floor_y,
				0.5 * stage_scale if is_ground_card else 0.0,
				is_ground_card and ground_lift > 0.0
			)


func _set_visuals_culled() -> void:
	for entry in _layers:
		var node: Node3D = entry["node"] as Node3D
		if not is_instance_valid(node):
			continue
		if node is GPUParticles3D:
			(node as GPUParticles3D).emitting = false
		elif not (node is AudioStreamPlayer3D):
			node.visible = false


func _reset_layers() -> void:
	for entry in _layers:
		var node: Node3D = entry["node"] as Node3D
		if not is_instance_valid(node):
			continue
		node.transform = entry["base_transform"] as Transform3D
		if node is GPUParticles3D:
			(node as GPUParticles3D).emitting = false
		elif node is AudioStreamPlayer3D:
			(node as AudioStreamPlayer3D).stop()
		else:
			node.visible = false


static func _get_meta_any(node: Node, keys: Array[String], default_val: Variant) -> Variant:
	for k in keys:
		if node.has_meta(k):
			return node.get_meta(k)
	return default_val


static func _infer_kind(node: Node3D) -> String:
	if node is MeshInstance3D:
		return "mesh_shell"
	if node is GPUParticles3D:
		return "particle_emitter"
	if node is OmniLight3D:
		return "point_light"
	if node is AudioStreamPlayer3D:
		return "audio_cue"
	return "post_process"
