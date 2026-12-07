class_name ParallaxVfxPov
extends Node

## Multi-POV math matching Parallax player.js and Roblox VfxStage.luau:
##   - Grazing-angle edgeFade: smoothstep(0.02, edge_fade, abs(world_up.dot(to_cam)))
##   - Soft hemisphere povTilt: min(0.75, pov_tilt * (1.0 - ndotv)) without upside-down flips
##   - Ground clearance groundLift: Y-offset (ground_lift * scale) + floor-clearance guard

const EDGE_FADE_MIN: float = 0.02
const MAX_POV_TILT_WEIGHT: float = 0.75


static func compute_edge_fade_factor(world_up: Vector3, to_cam: Vector3, edge_fade: float) -> float:
	if edge_fade <= 0.0:
		return 1.0
	if world_up.length_squared() < 1e-8 or to_cam.length_squared() < 1e-8:
		return 1.0
	var ndotv: float = absf(world_up.normalized().dot(to_cam.normalized()))
	var upper: float = maxf(EDGE_FADE_MIN + 1e-4, edge_fade)
	return smoothstep(EDGE_FADE_MIN, upper, ndotv)


static func compute_pov_tilt_basis(base_basis: Basis, world_pos: Vector3, cam_pos: Vector3, pov_tilt: float) -> Dictionary:
	var result_basis: Basis = base_basis
	var to_cam: Vector3 = cam_pos - world_pos
	if to_cam.length_squared() < 1e-8:
		return {"basis": result_basis, "ndotv": 1.0, "weight": 0.0}

	var view_dir: Vector3 = to_cam.normalized()
	var up_vec: Vector3 = base_basis.y
	if up_vec.length_squared() < 1e-8:
		up_vec = Vector3.UP
	else:
		up_vec = up_vec.normalized()

	var raw_dot: float = up_vec.dot(view_dir)
	var ndotv: float = absf(raw_dot)
	var weight: float = 0.0

	if pov_tilt > 0.0:
		var tilt_bias: float = clampf(pov_tilt, 0.0, 1.0)
		var target_up: Vector3 = view_dir if raw_dot >= 0.0 else -view_dir
		weight = minf(MAX_POV_TILT_WEIGHT, clampf(tilt_bias * (1.0 - ndotv), 0.0, MAX_POV_TILT_WEIGHT))
		var axis: Vector3 = up_vec.cross(target_up)
		if axis.length() > 1e-4 and weight > 1e-4:
			var theta: float = acos(clampf(up_vec.dot(target_up), -1.0, 1.0))
			var rot_basis: Basis = Basis(axis.normalized(), theta * weight)
			result_basis = (rot_basis * base_basis).orthonormalized()
			ndotv = absf(result_basis.y.normalized().dot(view_dir))

	return {
		"basis": result_basis,
		"ndotv": ndotv,
		"weight": weight,
	}


static func compute_ground_lift_y(
	base_y: float,
	ground_lift: float,
	stage_scale: float = 1.0,
	floor_y: float = 0.0,
	billboard_half_height: float = 0.0,
	enforce_floor_clearance: bool = false
) -> float:
	var lifted_y: float = base_y + maxf(0.0, ground_lift) * maxf(0.0, stage_scale)
	if enforce_floor_clearance and billboard_half_height > 0.0:
		var min_y: float = floor_y + billboard_half_height
		if lifted_y < min_y:
			lifted_y = min_y
	return lifted_y


static func apply_to_node(
	node: Node3D,
	base_transform: Transform3D,
	cam_pos: Vector3,
	edge_fade: float,
	pov_tilt: float,
	ground_lift: float,
	base_opacity: float,
	stage_scale: float = 1.0,
	floor_y: float = 0.0,
	billboard_half_height: float = 0.0,
	enforce_floor_clearance: bool = false
) -> float:
	var origin: Vector3 = base_transform.origin
	if ground_lift > 0.0 or enforce_floor_clearance:
		origin.y = compute_ground_lift_y(
			origin.y,
			ground_lift,
			stage_scale,
			floor_y,
			billboard_half_height,
			enforce_floor_clearance
		)

	var base_scale: Vector3 = base_transform.basis.get_scale()
	var rot_only: Basis = base_transform.basis.orthonormalized()
	var world_pos: Vector3 = origin
	if node.get_parent() is Node3D:
		world_pos = (node.get_parent() as Node3D).to_global(origin)

	var tilt_res: Dictionary = compute_pov_tilt_basis(rot_only, world_pos, cam_pos, pov_tilt)
	var final_basis: Basis = (tilt_res["basis"] as Basis).scaled(base_scale)
	node.transform = Transform3D(final_basis, origin)

	var ndotv: float = float(tilt_res["ndotv"])
	var fade_k: float = 1.0
	if edge_fade > 0.0:
		var upper: float = maxf(EDGE_FADE_MIN + 1e-4, edge_fade)
		fade_k = smoothstep(EDGE_FADE_MIN, upper, ndotv)

	var effective_opacity: float = clampf(base_opacity * fade_k, 0.0, 1.0)
	if node is MeshInstance3D:
		var mesh_node: MeshInstance3D = node as MeshInstance3D
		var mat: Material = mesh_node.material_override
		if mat is ShaderMaterial:
			var sm: ShaderMaterial = mat as ShaderMaterial
			sm.set_shader_parameter("opacity", effective_opacity)
			sm.set_shader_parameter("edge_fade", edge_fade)
			sm.set_shader_parameter("pov_tilt", pov_tilt)
			sm.set_shader_parameter("ground_lift", ground_lift)
	return effective_opacity
