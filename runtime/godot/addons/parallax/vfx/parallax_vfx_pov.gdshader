shader_type spatial;
render_mode unshaded, cull_disabled, blend_mix, depth_draw_opaque;

// Parallax VFX v3.2 Multi-POV Shader (matches Three.js player.js + Roblox VfxStage.luau)
uniform sampler2D albedo_tex : source_color, filter_linear_mipmap, repeat_enable;
uniform bool use_texture = false;
uniform vec4 albedo_color : source_color = vec4(1.0, 1.0, 1.0, 1.0);
uniform float emissive_boost = 1.4;
uniform float opacity = 1.0;

// Scrolling UV + flipbook atlas (e.g. 4x4)
uniform vec2 uv_scroll = vec2(0.0, 0.0);
uniform float elapsed_time = 0.0;
uniform vec2 flipbook_grid = vec2(1.0, 1.0);
uniform float flipbook_frame = 0.0;

// Multi-POV parity uniforms
uniform float edge_fade = 0.0;
uniform float pov_tilt = 0.0;
uniform float ground_lift = 0.0;
uniform float fresnel_power = 0.0;

varying vec3 v_world_up;
varying vec3 v_world_pos;

void vertex() {
	vec3 local_pos = VERTEX;
	if (ground_lift > 0.0) {
		local_pos.y += ground_lift;
	}
	vec4 world_p = MODEL_MATRIX * vec4(local_pos, 1.0);
	v_world_pos = world_p.xyz;
	v_world_up = normalize((MODEL_MATRIX * vec4(0.0, 1.0, 0.0, 0.0)).xyz);
	VERTEX = local_pos;
}

void fragment() {
	vec2 grid = max(flipbook_grid, vec2(1.0, 1.0));
	float cols = floor(grid.x + 0.5);
	float rows = floor(grid.y + 0.5);
	float total_cells = max(1.0, cols * rows);
	float idx = clamp(floor(flipbook_frame), 0.0, total_cells - 1.0);
	float col = mod(idx, cols);
	float row = floor(idx / cols);

	vec2 cell_uv = (UV + vec2(col, row)) / vec2(cols, rows);
	vec2 scrolled_uv = cell_uv + uv_scroll * elapsed_time;

	vec4 tex_sample = use_texture ? texture(albedo_tex, scrolled_uv) : vec4(1.0);
	vec3 color_rgb = albedo_color.rgb * tex_sample.rgb;

	// Grazing-angle edgeFade matching player.js and VfxStage.luau
	float edge_k = 1.0;
	if (edge_fade > 0.0) {
		vec3 to_cam = normalize(CAMERA_POSITION_WORLD - v_world_pos);
		float ndotv = abs(dot(normalize(v_world_up), to_cam));
		edge_k = smoothstep(0.02, max(0.0201, edge_fade), ndotv);
	}

	float rim_factor = 1.0;
	if (fresnel_power > 0.0) {
		float rim = pow(1.0 - abs(dot(normalize(NORMAL), normalize(VIEW))), fresnel_power);
		rim_factor = 0.35 + 0.65 * rim;
	}

	ALBEDO = color_rgb * emissive_boost * rim_factor;
	ALPHA = clamp(opacity * albedo_color.a * tex_sample.a * edge_k, 0.0, 1.0);
}
