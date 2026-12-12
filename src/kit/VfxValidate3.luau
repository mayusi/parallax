-- VfxValidate3.luau — pure checks for version-3 VFX presets (the layer-stack format VfxStage plays). No game APIs:
-- runs in Lune (kit vfx / kit verify) and in Roblox (presets are re-checked when the game loads them).
-- Thin facade delegating layer validation to cohesive submodules under src/kit/vfx/ while keeping KINDS / MESH_KEYS /
-- DEBRIS_KEYS directly readable for kit/test/python/test_vfx_methods.py.
local ValidateMesh = require("./vfx/ValidateMesh")
local ValidateSchema = require("./vfx/ValidateSchema")
local ValidateScreen = require("./vfx/ValidateScreen")
local ValidateSprite = require("./vfx/ValidateSprite")

local VfxValidate3 = {}

export type Issue = ValidateSchema.Issue

local KINDS = {
	sprite = true,
	beam = true,
	mesh = true,
	decal = true,
	light = true,
	debris = true,
	screen = true,
	impact = true,
	shake = true,
	fov = true,
	sound = true,
	glow = true,
	trail = true,
	highlight = true,
	world = true,
	crater = true,
	lens = true,
	swarm = true,
}
local KIND_LIST =
	"sprite | beam | mesh | decal | light | debris | screen | impact | shake | fov | sound | glow | trail | highlight | world | crater | lens | swarm"

local MESH_KEYS = {
	forced = true,
	point = true,
	aim = true,
	rotate = true,
	shape = true,
	shell = true,
	params = true,
	texture = true,
	material = true,
	color = true,
	spin = true,
	reflectance = true,
	roughness = true,
	scale = true,
	move = true,
	smooth = true,
	transparency = true,
	uvScroll = true,
	wobble = true,
	flipbook = true,
	step = true,
	erode = true,
	surface = true,
	pivot = true,
	glow = true,
	toon = true,
	outline = true,
	outlineWidth = true,
	sweep = true,
	groundConform = true,
	distortion = true,
	edgeFade = true,
	povTilt = true,
	tipFade = true,
	rootFade = true,
	fresnelFade = true,
	parent = true,
	localOffset = true,
	erodeEdge = true,
	iridescence = true,
}
local DEBRIS_KEYS = {
	pieces = true,
	rest = true,
	point = true,
	aim = true,
	rotate = true,
	count = true,
	size = true,
	speed = true,
	spread = true,
	gravity = true,
	material = true,
	color = true,
	shape = true,
	seed = true,
	cuts = true,
	jag = true,
	spike = true,
	flat = true,
	toon = true,
	outline = true,
	floor = true,
	style = true,
}

local SPRITE_KINDS =
	{ sprite = true, beam = true, light = true, sound = true, trail = true, highlight = true, glow = true }
local MESH_KINDS = { mesh = true, decal = true, crater = true, debris = true, swarm = true }
local SCREEN_KINDS = { screen = true, impact = true, lens = true, world = true, shake = true, fov = true }

function VfxValidate3.preset(name: string, preset: any, textures: any): { Issue }
	local issues: { Issue } = {}
	local ctx = ValidateSchema.newContext(name, preset, textures, issues)
	local err, warn, isNum, isVec = ctx.err, ctx.warn, ctx.isNum, ctx.isVec

	if type(preset) ~= "table" then
		err("", "preset must be a JSON object")
		return issues
	end

	local okHeader, mode, duration = ValidateSchema.checkHeader(ctx, preset)
	if not okHeader then
		return issues
	end

	local names: { [string]: boolean } = {}
	local samples: { number } = {}
	for _ = 1, math.ceil(math.min(duration, 30) * 10) + 1 do
		table.insert(samples, 0)
	end

	for i, el in preset.layers do
		local p = `layers[{i}]`
		if type(el) == "table" and el.critical ~= nil then
			if type(el.critical) ~= "boolean" then
				err(
					p .. ".critical",
					"critical is true or false (a cue that must not be lost under mesh-pool pressure)"
				)
			elseif not (el.kind == "mesh" or (el.kind == "trail" and el.mesh == true)) then
				err(
					p .. ".critical",
					"critical is for a mesh layer or a mesh trail (the layers that build a mesh of their own)"
				)
			end
		end
		if type(el) ~= "table" or not KINDS[el.kind] then
			err(p .. ".kind", "kind must be " .. KIND_LIST)
			continue
		end
		if type(el.name) == "string" then
			if names[el.name] then
				err(p .. ".name", `two layers are called "{el.name}" — names must be unique`)
			end
			names[el.name] = true
			p = `{p}({el.name})`
		end
		if el.frames ~= nil and type(el.frames) ~= "boolean" then
			err(p .. ".frames", "frames is true / false (false keeps the layer out of impact frames)")
		end
		local at = el.at or 0
		if not isNum(at) or at < 0 or at >= duration then
			err(p .. ".at", "at (start, seconds) must be 0 <= at < duration")
			at = 0
		end
		local life = el.life
		if life ~= nil and (not isNum(life) or life <= 0) then
			err(p .. ".life", "life (seconds the layer runs) must be > 0")
			life = 1
		end
		local kind = el.kind
		local ends = at + (if isNum(life) then life else 1)
		if el.rotate ~= nil then
			if (kind == "mesh" or kind == "decal") and type(el.rotate) == "table" and type(el.rotate[1]) == "table" then
				ctx.seq(p .. ".rotate", el.rotate, function(q: string, x: any)
					if not isVec(x) then
						err(q, "rotate keys are [u, [x, y, z], ease?] degrees")
					end
				end)
			elseif not isVec(el.rotate) then
				err(p .. ".rotate", "rotate is [x, y, z] degrees")
			end
		end
		if el.parent ~= nil then
			if type(el.parent) ~= "string" or el.parent == "" then
				err(p .. ".parent", "parent must be a non-empty layer name")
			elseif kind ~= "mesh" and kind ~= "light" and kind ~= "sprite" then
				err(p .. ".parent", "parent is supported on mesh, light, and sprite layers")
			end
		end
		if el.localOffset ~= nil and not isVec(el.localOffset) then
			err(p .. ".localOffset", "localOffset is [x, y, z] studs in the parent layer's frame")
		end
		if el.onMaterial ~= nil then
			if type(el.onMaterial) ~= "table" then
				err(
					p .. ".onMaterial",
					'onMaterial is { "Slate|Rock": { overrides }, "Water": { "mute": true }, "*": {...} }'
				)
			else
				for pattern, over in el.onMaterial do
					if type(over) ~= "table" then
						err(
							p .. ".onMaterial." .. tostring(pattern),
							"each material maps to a table of layer overrides"
						)
					elseif over.texture ~= nil then
						ctx.texture(p .. ".onMaterial." .. tostring(pattern) .. ".texture", over.texture, true)
					end
					if pattern ~= "*" then
						for _, m in string.split(tostring(pattern), "|") do
							if not ValidateSchema.MATERIALS[m] and m ~= "Water" and m ~= "Air" then
								err(
									p .. ".onMaterial",
									`"{m}" is not a Roblox material (Slate, Metal, Wood, Grass, Water, ...)`
								)
							end
						end
					end
				end
			end
		end

		if SPRITE_KINDS[kind] then
			ends = ValidateSprite.check(ctx, kind, p, el, at, life, mode, samples, ends)
		elseif MESH_KINDS[kind] then
			ValidateMesh.check(ctx, kind, p, el, MESH_KEYS, DEBRIS_KEYS)
		elseif SCREEN_KINDS[kind] then
			ValidateScreen.check(ctx, kind, p, el, life)
		end

		if mode ~= "attach" and ends > duration + 1e-6 then
			err(
				p,
				`still running at {string.format("%.2f", ends)} s but the preset ends at {duration} s — it gets cut off; raise duration or shorten the layer`
			)
		end
	end

	-- Hierarchical parent / #socket graph checks: verify references exist and reject circular cycles (A->A, A->B->A).
	local depGraph: { [string]: { string } } = {}
	for i, el in preset.layers do
		if type(el) == "table" then
			local p = if type(el.name) == "string" then `layers[{i}]({el.name})` else `layers[{i}]`
			local deps: { string } = {}
			if type(el.parent) == "string" and el.parent ~= "" then
				if not names[el.parent] then
					err(p .. ".parent", `unknown parent layer "{el.parent}"`)
				else
					table.insert(deps, el.parent)
				end
			end
			for _, sk in { "point", "aim", "from", "to", "target" } do
				local sv = el[sk]
				if type(sv) == "string" and string.sub(sv, 1, 1) == "#" then
					local ref = string.sub(sv, 2)
					if not names[ref] then
						err(`{p}.{sk}`, `unknown socket layer "#{ref}"`)
					else
						table.insert(deps, ref)
					end
				end
			end
			if type(el.name) == "string" and #deps > 0 then
				depGraph[el.name] = deps
			end
		end
	end
	local visitState: { [string]: number } = {} -- 1 = visiting, 2 = done
	local reportedCycle: { [string]: boolean } = {}
	local function checkCycle(node: string, trail: { string })
		visitState[node] = 1
		for _, dep in depGraph[node] or {} do
			if visitState[dep] == 1 then
				if not reportedCycle[dep] then
					reportedCycle[dep] = true
					err("layers", `circular parent/socket dependency: {table.concat(trail, " -> ")} -> {dep}`)
				end
			elseif visitState[dep] == nil and depGraph[dep] ~= nil then
				table.insert(trail, dep)
				checkCycle(dep, trail)
				table.remove(trail)
			end
		end
		visitState[node] = 2
	end
	for node in depGraph do
		if visitState[node] == nil then
			checkCycle(node, { node })
		end
	end

	local peak = 0
	for _, v in samples do
		peak = math.max(peak, v)
	end
	if peak > ValidateSchema.PARTICLES_ERROR then
		err(
			"layers",
			`~{math.floor(peak)} particles alive at the peak — keep it under {ValidateSchema.PARTICLES_ERROR} (lower rate / count / lifetime)`
		)
	elseif peak > ValidateSchema.PARTICLES_WARN then
		warn(
			"layers",
			`~{math.floor(peak)} particles alive at the peak — over {ValidateSchema.PARTICLES_WARN} drops frames on phones`
		)
	end
	return issues
end

return VfxValidate3
