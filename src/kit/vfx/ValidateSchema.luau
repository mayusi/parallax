-- ValidateSchema.luau — shared schema constants, primitive validators, and preset-header checks for VfxValidate3.
local VfxBudget = require("../VfxBudget")
local VfxStageMath = require("../VfxStageMath")

local ValidateSchema = {}
ValidateSchema.EASES = VfxStageMath.EASES

export type Issue = { path: string, message: string, severity: string }

ValidateSchema.MESH_SHAPES = {
	ring = true,
	disc = true,
	tube = true,
	crown = true,
	cone = true,
	torus = true,
	sphere = true,
	dome = true,
	spiral = true,
	arc = true,
	flame = true,
	tongue = true,
	bolt = true,
	spikes = true,
	cards = true,
	corona = true,
	rock = true,
	seq = true,
	links = true,
	Ball = true,
	Block = true,
	Cylinder = true,
}

ValidateSchema.COMMON_KEYS = {
	name = true,
	kind = true,
	at = true,
	life = true,
	about = true,
	frames = true,
	beat = true,
	tier = true, -- the lowest detail level the layer plays at (VfxBudget: Low | Medium | High)
	tierCount = true, -- the share of its count / rate each level keeps: { Low = 0.4, Medium = 0.7 }
	critical = true, -- a cue that must not be lost: its mesh may use the budget's reserve (VfxBudget.admit)
}

ValidateSchema.ALIASES = {
	rot = "rotate",
	rotation = "rotate",
	position = "point",
	pos = "point",
	lifetime = "life",
	tex = "texture",
}

ValidateSchema.MESH_MATERIALS = { Neon = true, ForceField = true, Glass = true, SmoothPlastic = true }

ValidateSchema.MATERIALS = { -- every Enum.Material a part can take (Air / Water are terrain-only)
	Plastic = true,
	SmoothPlastic = true,
	Neon = true,
	Wood = true,
	WoodPlanks = true,
	Marble = true,
	Basalt = true,
	Slate = true,
	CrackedLava = true,
	Concrete = true,
	Limestone = true,
	Granite = true,
	Pavement = true,
	Brick = true,
	Pebble = true,
	Cobblestone = true,
	Rock = true,
	Sandstone = true,
	CorrodedMetal = true,
	DiamondPlate = true,
	Foil = true,
	Metal = true,
	Grass = true,
	LeafyGrass = true,
	Sand = true,
	Fabric = true,
	Snow = true,
	Mud = true,
	Ground = true,
	Asphalt = true,
	Salt = true,
	Ice = true,
	Glacier = true,
	Glass = true,
	ForceField = true,
	Cardboard = true,
	Carpet = true,
	CeramicTiles = true,
	ClayRoofTiles = true,
	RoofShingles = true,
	Leather = true,
	Plaster = true,
	Rubber = true,
}

ValidateSchema.ORIENTATIONS = {
	FacingCamera = true,
	FacingCameraWorldUp = true,
	VelocityParallel = true,
	VelocityPerpendicular = true,
}
ValidateSchema.DIRECTIONS = { Top = true, Bottom = true, Left = true, Right = true, Front = true, Back = true }
ValidateSchema.SHAPES = { Box = true, Sphere = true, Cylinder = true, Disc = true }
ValidateSchema.IN_OUT = { Outward = true, Inward = true, InAndOut = true }
ValidateSchema.FLIP_MODES = { Loop = true, OneShot = true, PingPong = true, Random = true }
ValidateSchema.GRIDS = { ["2x2"] = 2, ["4x4"] = 4, ["8x8"] = 8 }
ValidateSchema.DEBRIS_STYLES = { rock = true, yutapon = true, shard = true }
ValidateSchema.V45_MESH_KEYS = {
	rimLight = true,
	normalTexture = true,
	roughnessTexture = true,
	uvDistort = true,
	colorRamp = true,
	alphaCutout = true,
	depthFade = true,
	refract = true,
	spring = true,
	breathe = true,
}
ValidateSchema.V5_MESH_KEYS = ValidateSchema.V45_MESH_KEYS
ValidateSchema.PRESET_TIERS = { simple = true, complex = true }
ValidateSchema.SCALE_TIERS = { micro = true, small = true, medium = true, large = true, colossal = true }
ValidateSchema.ART_STYLES = {
	realistic_pbr = true,
	anime_sakuga = true,
	sumi_ink = true,
	scifi_holo = true,
	avant_garde = true,
}
ValidateSchema.BOOTH_STAGES = {
	clean = true,
	combat = true,
	duel = true,
	colossal_scale = true,
	wall_test = true,
	studio = true,
}
ValidateSchema.BOOTH_SKIES = {
	night = true,
	day = true,
	overcast = true,
	sunset = true,
	studio_dark = true,
	studio_light = true,
}
ValidateSchema.VFX_CATEGORIES = {
	pure_slash = true,
	spatial_fold = true,
	mesh_aura = true,
	liquid_water = true,
	dissolve_stealth = true,
	organic_strand = true,
	curse_debuff = true,
	optical_refraction = true,
	environmental = true,
	impact_explosion = true,
}
ValidateSchema.ACTOR_ANIMS = {
	none = true,
	sandwich_vanish = true,
	spin_lock = true,
	stealth_cloak = true,
	flame_stance = true,
	blade_draw = true,
	blade_combo = true,
	ground_slam = true,
	cast_thrust = true,
}
ValidateSchema.TARGET_ANIMS = {
	none = true,
	guard_brace = true,
	hit_stagger = true,
	knockback_slide = true,
	shatter_recoil = true,
	marionette_lift = true,
	void_pull = true,
}
ValidateSchema.PARTICLES_ERROR = 1500
ValidateSchema.PARTICLES_WARN = 800

local function isNum(v: any): boolean
	return type(v) == "number" and v == v
end

local function isVec(v: any): boolean
	return type(v) == "table" and #v == 3 and isNum(v[1]) and isNum(v[2]) and isNum(v[3])
end

local function rangeMax(v: any): number
	if isNum(v) then
		return v
	end
	if type(v) == "table" and isNum(v[2]) then
		return v[2]
	end
	return 0
end

ValidateSchema.isNum = isNum
ValidateSchema.isVec = isVec
ValidateSchema.rangeMax = rangeMax

function ValidateSchema.newContext(name: string, preset: any, textures: any, issues: { Issue }): any
	local palette = if type(preset) == "table" and type(preset.palette) == "table" then preset.palette else {}
	local points = if type(preset) == "table" and type(preset.points) == "table" then preset.points else {}

	local function err(path: string, message: string)
		table.insert(issues, { path = `{name}.{path}`, message = message, severity = "error" })
	end
	local function warn(path: string, message: string)
		table.insert(issues, { path = `{name}.{path}`, message = message, severity = "warn" })
	end
	local function knownKeys(p: string, el: any, keys: { [string]: boolean })
		for k in el do
			if type(k) == "string" and not ValidateSchema.COMMON_KEYS[k] and not keys[k] and k:sub(1, 1) ~= "_" then
				local hint = if ValidateSchema.ALIASES[k]
					then ` — did you mean "{ValidateSchema.ALIASES[k]}"?`
					else ""
				err(`{p}.{k}`, `"{k}" is not read by a {tostring(el.kind)} layer (it would be silently ignored){hint}`)
			end
		end
	end
	local function color(path: string, c: any)
		if type(c) == "string" then
			if palette[c] == nil then
				err(path, `unknown palette colour "{c}" (palette: add it, or use [r, g, b])`)
			end
		elseif not (type(c) == "table" and #c == 3 and isNum(c[1]) and isNum(c[2]) and isNum(c[3])) then
			err(path, "a colour is [r, g, b] (0-255) or a palette name")
		else
			for _, v in c do
				if v < 0 or v > 255 then
					err(path, "colour values are 0-255")
					break
				end
			end
		end
	end
	local function seq(path: string, v: any, check: (p: string, x: any) -> (), maxKeys: number?)
		if v == nil then
			return
		end
		if type(v) ~= "table" or type(v[1]) ~= "table" then
			check(path, v)
			return
		end
		if #v < 2 then
			err(path, "a sequence needs at least two keys: [[0, a], [1, b]]")
			return
		end
		if maxKeys and #v > maxKeys then
			err(path, `{#v} keys — Roblox sequences hold at most {maxKeys}`)
		end
		local last = -1
		for i, kp in v do
			if type(kp) ~= "table" or not isNum(kp[1]) then
				err(`{path}[{i}]`, "a key is [u, value] with u 0..1")
				continue
			end
			if kp[1] <= last then
				err(`{path}[{i}]`, "key times must increase")
			end
			last = kp[1]
			check(`{path}[{i}]`, kp[2])
			if kp[3] ~= nil and not isNum(kp[3]) then
				if type(kp[3]) ~= "string" or not ValidateSchema.EASES[kp[3]] then
					err(`{path}[{i}][3]`, `unknown keyframe ease "{tostring(kp[3])}"`)
				end
			end
		end
		if v[1][1] ~= 0 or v[#v][1] ~= 1 then
			err(path, "sequence keys must start at 0 and end at 1 (the layer's life)")
		end
	end
	local function num(lo: number?, hi: number?): (p: string, x: any) -> ()
		return function(p: string, x: any)
			if not isNum(x) then
				err(p, "must be a number")
			elseif (lo and x < lo) or (hi and x > hi) then
				err(p, `{x} is outside {lo or "-inf"}..{hi or "inf"}`)
			end
		end
	end
	local function numOrVec(lo: number, hi: number): (p: string, x: any) -> ()
		return function(p: string, x: any)
			if isNum(x) then
				num(lo, hi)(p, x)
			elseif isVec(x) then
				for _, c in x do
					num(lo, hi)(p, c)
				end
			else
				err(p, "must be a number or [x, y, z]")
			end
		end
	end
	local function range(path: string, v: any, lo: number, hi: number)
		if v == nil then
			return
		end
		if isNum(v) then
			num(lo, hi)(path, v)
		elseif type(v) == "table" and #v == 2 and isNum(v[1]) and isNum(v[2]) and v[1] <= v[2] then
			num(lo, hi)(path, v[1])
			num(lo, hi)(path, v[2])
		else
			err(path, "must be a number or [min, max] (min <= max)")
		end
	end
	local function pair(path: string, v: any, lo: number, hi: number)
		if v == nil then
			return
		end
		local function checkPair(q: string, x: any)
			if type(x) ~= "table" or #x ~= 2 or not isNum(x[1]) or not isNum(x[2]) then
				err(q, "must be [a, b] (two numbers)")
				return
			end
			num(lo, hi)(q, x[1])
			num(lo, hi)(q, x[2])
		end
		if type(v) == "table" and type(v[1]) == "table" then
			seq(path, v, checkPair)
		else
			checkPair(path, v)
		end
	end
	local function point(path: string, v: any, required: boolean?)
		if v == nil then
			if required then
				err(path, 'missing (a point: [x, y, z], a name from points, "target" or "@anchor")')
			end
			return
		end
		if isVec(v) then
			return
		end
		if type(v) == "string" then
			if v == "target" or points[v] ~= nil then
				return
			end
			if string.sub(v, 1, 1) == "#" then
				if string.match(v, "^#[%w_%.%-]+$") then
					return
				end
				err(path, `"{v}": a layer socket is "#<layer_name>" (e.g. "#head" or "#dragon.seg1")`)
				return
			end
			if string.sub(v, 1, 1) == "@" then
				if string.match(v, "^@[%w_]+$") or string.match(v, "^@[%w_]+%^%-?[%d%.]+$") then
					return
				end
				err(path, `"{v}": an anchor is "@name" or "@name^studs" (studs along the anchor's +Y, e.g. "@tip^170")`)
				return
			end
			err(
				path,
				`unknown point "{v}" — add it to points, or use [x, y, z] / "target" / "@anchor" / "@anchor^studs"`
			)
			return
		end
		err(path, 'a point is [x, y, z], a name from points, "target" or "@anchor"')
	end
	local function texture(path: string, key: any, required: boolean?): any
		if key == nil then
			if required then
				err(path, "missing texture (a key of assets/effects/_textures.json)")
			end
			return nil
		end
		local e = textures and textures[key]
		if type(e) ~= "table" then
			err(path, `unknown texture "{tostring(key)}" (assets/textures/<key>.json -> lune run kit vfx registers it)`)
			return nil
		end
		return e
	end
	local function colorSeq(path: string, v: any)
		seq(path, v, color, 20)
	end
	local function checkDistortion(p: string, d: any)
		if type(d) ~= "boolean" and type(d) ~= "table" then
			err(
				p .. ".distortion",
				"distortion is true or { shape, transparency, reflectance, scaleStart, scaleEnd, life }"
			)
		elseif type(d) == "table" then
			if d.shape ~= nil and (type(d.shape) ~= "string" or d.shape == "") then
				err(p .. ".distortion.shape", "shape must be a non-empty static shell name")
			end
			if d.transparency ~= nil then
				num(0, 1)(p .. ".distortion.transparency", d.transparency)
			end
			if d.reflectance ~= nil then
				num(0, 1)(p .. ".distortion.reflectance", d.reflectance)
			end
			if d.scaleStart ~= nil then
				num(0.01, 1000)(p .. ".distortion.scaleStart", d.scaleStart)
			end
			if d.scaleEnd ~= nil then
				num(0.01, 1000)(p .. ".distortion.scaleEnd", d.scaleEnd)
			end
			if d.life ~= nil then
				num(0.05, 30)(p .. ".distortion.life", d.life)
			end
		end
	end
	local function checkSpeedLines(p: string, sl: any)
		if type(sl) ~= "boolean" and type(sl) ~= "table" then
			err(p .. ".speedLines", "speedLines is true or { rayCount, innerRadius, outerStretch, holdFrames, color }")
		elseif type(sl) == "table" then
			if sl.rayCount ~= nil then
				num(6, 128)(p .. ".speedLines.rayCount", sl.rayCount)
			end
			if sl.innerRadius ~= nil then
				num(0, 1)(p .. ".speedLines.innerRadius", sl.innerRadius)
			end
			if sl.outerStretch ~= nil then
				num(0.05, 2)(p .. ".speedLines.outerStretch", sl.outerStretch)
			end
			if sl.holdFrames ~= nil then
				num(1, 3)(p .. ".speedLines.holdFrames", sl.holdFrames)
			end
			if sl.color ~= nil then
				color(p .. ".speedLines.color", sl.color)
			end
		end
	end

	return {
		preset = preset,
		textures = textures,
		palette = palette,
		points = points,
		err = err,
		warn = warn,
		knownKeys = knownKeys,
		isNum = isNum,
		isVec = isVec,
		rangeMax = rangeMax,
		color = color,
		seq = seq,
		num = num,
		numOrVec = numOrVec,
		range = range,
		pair = pair,
		point = point,
		texture = texture,
		colorSeq = colorSeq,
		checkDistortion = checkDistortion,
		checkSpeedLines = checkSpeedLines,
	}
end

function ValidateSchema.checkHeader(ctx: any, preset: any): (boolean, string, number)
	local err = ctx.err
	for k, c in ctx.palette do
		if not (type(c) == "table" and #c == 3 and isNum(c[1]) and isNum(c[2]) and isNum(c[3])) then
			err(`palette.{k}`, "a palette colour is [r, g, b] with 0-255 values")
		end
	end
	for k, p in ctx.points do
		if not isVec(p) then
			err(`points.{k}`, "a point is [x, y, z] studs in the effect's space (x right, y up, -z forward)")
		end
	end
	local mode = preset.mode or "burst"
	if mode ~= "burst" and mode ~= "attach" then
		err("mode", 'mode: "burst" (plays once at a point) | "attach" (rides a part until stopped: Vfx.attach)')
	end
	local duration = preset.duration
	if mode == "attach" then
		if duration ~= nil and (not isNum(duration) or duration <= 0 or duration > 300) then
			err("duration", "an attach preset's duration (optional: it runs until stopped) must be 0 < duration <= 300")
		end
		duration = if isNum(duration) then duration else 1e9
	elseif not isNum(duration) or duration <= 0 or duration > 30 then
		err("duration", "duration (seconds until everything is cleaned up) must be 0 < duration <= 30")
		duration = 30
	end
	if preset.reach ~= nil and preset.reach ~= "all" and not (isNum(preset.reach) and preset.reach > 0) then
		err(
			"reach",
			'reach: how far from the effect (or its target) players are sent it, in studs at scale 1 - or "all"'
		)
	end
	if preset.hits ~= nil then
		if type(preset.hits) ~= "table" then
			err("hits", "hits is a list of seconds, e.g. [2.6, 2.88]")
		else
			for i, h in preset.hits do
				if not isNum(h) or h < 0 or h >= duration then
					err(`hits[{i}]`, "a hit is a time in seconds, 0 <= t < duration")
				end
			end
		end
	end
	if preset.timewarp ~= nil then
		local w = preset.timewarp
		if type(w) ~= "table" or #w < 2 then
			err("timewarp", "timewarp: [[t, rate], ...] — at least two keys, t rising, rate 0.05..1 (bullet time)")
		else
			local last = -1
			for i, kv in w do
				if type(kv) ~= "table" or not isNum(kv[1]) or not isNum(kv[2]) then
					err(`timewarp[{i}]`, "each key is [t, rate]")
				else
					if kv[1] <= last or kv[1] < 0 or kv[1] > duration then
						err(`timewarp[{i}]`, "t must rise and stay inside 0..duration")
					end
					if kv[2] < 0.05 or kv[2] > 1 then
						err(`timewarp[{i}]`, "rate 0.05..1 (1 = real time)")
					end
					last = kv[1]
				end
			end
		end
	end
	if preset.hitstop ~= nil then
		if type(preset.hitstop) ~= "table" then
			err(
				"hitstop",
				'hitstop is a list of { "at": seconds, "hold": real seconds 0.02..1.8, "span": preset seconds the hold plays through }'
			)
		else
			for i, h in preset.hitstop do
				if type(h) ~= "table" then
					err(`hitstop[{i}]`, 'each hit-stop is { "at": seconds, "hold": real seconds }')
					continue
				end
				if not isNum(h.at) or h.at <= 0 or h.at >= duration then
					err(`hitstop[{i}].at`, "at (seconds on the effect clock) must be 0 < at < duration")
				end
				if h.hold ~= nil and (not isNum(h.hold) or h.hold < 0.02 or h.hold > 1.8) then
					err(`hitstop[{i}].hold`, "hold (real seconds the clock stops) must be 0.02..1.8")
				end
				if h.span ~= nil and (not isNum(h.span) or h.span < 0.02 or (isNum(h.hold) and h.span > h.hold)) then
					err(
						`hitstop[{i}].span`,
						"span: the preset seconds of impact frames the hold plays through, 0.02..hold (span < hold = the frames linger in slow motion)"
					)
				end
			end
		end
	end
	if preset.tier ~= nil then
		if type(preset.tier) ~= "string" or not ValidateSchema.PRESET_TIERS[preset.tier] then
			err("tier", 'tier must be "simple" | "complex"')
		end
	end
	if preset.scale_tier ~= nil then
		if type(preset.scale_tier) ~= "string" or not ValidateSchema.SCALE_TIERS[preset.scale_tier] then
			err("scale_tier", 'scale_tier must be "micro" | "small" | "medium" | "large" | "colossal"')
		end
	end
	if preset.art_style ~= nil then
		if type(preset.art_style) ~= "string" or not ValidateSchema.ART_STYLES[preset.art_style] then
			err(
				"art_style",
				'art_style must be "realistic_pbr" | "anime_sakuga" | "sumi_ink" | "scifi_holo" | "avant_garde"'
			)
		end
	end
	if preset.gameplay_role ~= nil then
		if type(preset.gameplay_role) ~= "string" or preset.gameplay_role == "" then
			err("gameplay_role", "gameplay_role must be a non-empty string")
		end
	end
	if preset.vfx_category ~= nil then
		if type(preset.vfx_category) ~= "string" or not ValidateSchema.VFX_CATEGORIES[preset.vfx_category] then
			err(
				"vfx_category",
				'vfx_category must be "pure_slash" | "spatial_fold" | "mesh_aura" | "liquid_water" | "dissolve_stealth" | "organic_strand" | "curse_debuff" | "optical_refraction" | "environmental" | "impact_explosion"'
			)
		end
	end
	if preset.booth ~= nil then
		if type(preset.booth) ~= "table" then
			err("booth", "booth must be a table")
		else
			if preset.booth.stage ~= nil then
				if type(preset.booth.stage) ~= "string" or not ValidateSchema.BOOTH_STAGES[preset.booth.stage] then
					err(
						"booth.stage",
						'booth.stage must be "clean" | "combat" | "duel" | "colossal_scale" | "wall_test" | "studio"'
					)
				end
			end
			if preset.booth.sky ~= nil then
				if type(preset.booth.sky) ~= "string" or not ValidateSchema.BOOTH_SKIES[preset.booth.sky] then
					err(
						"booth.sky",
						'booth.sky must be "night" | "day" | "overcast" | "sunset" | "studio_dark" | "studio_light"'
					)
				end
			end
			if preset.booth.actorAnim ~= nil then
				if
					type(preset.booth.actorAnim) ~= "string"
					or not ValidateSchema.ACTOR_ANIMS[preset.booth.actorAnim]
				then
					err(
						"booth.actorAnim",
						'booth.actorAnim must be "none" | "sandwich_vanish" | "spin_lock" | "stealth_cloak" | "flame_stance" | "blade_draw" | "blade_combo" | "ground_slam" | "cast_thrust"'
					)
				end
			end
			if preset.booth.targetPos ~= nil and not isVec(preset.booth.targetPos) then
				err("booth.targetPos", "booth.targetPos must be [x, y, z]")
			end
			if preset.booth.hideMarkers ~= nil and type(preset.booth.hideMarkers) ~= "boolean" then
				err("booth.hideMarkers", "booth.hideMarkers must be true or false")
			end
			if preset.booth.shutter ~= nil then
				ctx.num(0, 1)("booth.shutter", preset.booth.shutter)
			end
			if preset.booth.animTimes ~= nil then
				local at = preset.booth.animTimes
				if
					type(at) ~= "table"
					or #at ~= 4
					or not (isNum(at[1]) and isNum(at[2]) and isNum(at[3]) and isNum(at[4]))
					or at[1] < 0
					or at[1] >= at[2]
					or at[2] > at[3]
					or at[3] >= at[4]
				then
					err(
						"booth.animTimes",
						"booth.animTimes must be [flattenStart, flattenEnd, emergeStart, emergeEnd] (0 <= t0 < t1 <= t2 < t3)"
					)
				end
			end
			if preset.booth.targetAnim ~= nil then
				if
					type(preset.booth.targetAnim) ~= "string"
					or not ValidateSchema.TARGET_ANIMS[preset.booth.targetAnim]
				then
					err(
						"booth.targetAnim",
						'booth.targetAnim must be "none" | "guard_brace" | "hit_stagger" | "knockback_slide" | "shatter_recoil" | "marionette_lift" | "void_pull"'
					)
				end
			end
			if preset.booth.targetAnimTimes ~= nil then
				local tat = preset.booth.targetAnimTimes
				if
					type(tat) ~= "table"
					or #tat ~= 4
					or not (isNum(tat[1]) and isNum(tat[2]) and isNum(tat[3]) and isNum(tat[4]))
					or tat[1] < 0
					or tat[1] >= tat[2]
					or tat[2] > tat[3]
					or tat[3] >= tat[4]
				then
					err(
						"booth.targetAnimTimes",
						"booth.targetAnimTimes must be [t0, t1, t2, t3] (0 <= t0 < t1 <= t2 < t3)"
					)
				end
			end
		end
	end
	if type(preset.layers) ~= "table" or #preset.layers == 0 then
		err("layers", "needs at least one layer")
		return false, mode, duration
	end
	if #preset.layers > 150 then
		err("layers", `{#preset.layers} layers — keep an effect under 150 (each emitter is a draw call)`)
	end
	local eroding, firstEroding = 0, nil :: any
	for _, el in preset.layers do
		if type(el) == "table" and el.kind == "mesh" and el.erode ~= nil then
			eroding += 1
			firstEroding = firstEroding or el.name
		end
	end
	if eroding > 0 then
		err(
			"layers",
			`{eroding} mesh layer(s) break up by "erode" (the first: {tostring(firstEroding)}): erode shows in the browser player only - Roblox ignores the vertex alpha of a runtime mesh, so in the game these layers do not break up, they pop off. A dissolve the game shows is a baked sheet: lune run kit vfx dissolve <key> --from <its texture | plain>, then "texture": "<key>", "surface": 1, "flipbook": \{ "layout": "4x4", "mode": "OneShot", "over": [start, end] \}`
		)
	end
	for _, said in VfxBudget.problems(preset.layers) do
		local where, what = string.match(said, "^(layers%[%d+%][^:]*): (.*)$")
		err(where or "layers", what or said)
	end
	return true, mode, duration
end

return ValidateSchema
