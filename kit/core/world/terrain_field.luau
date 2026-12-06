-- terrain_field.luau — engine-agnostic height sampling, surface role lookup, and acoustic pass rules.
local Environment = require("../../lib/environment")
local Math = require("./math")
local RoadBed = require("../../../src/kit/RoadBed")

local TerrainField = {}

local AUDIO_BLOCKERS =
	{ Roof = true, RoofN = true, RoofS = true, Ridge = true, Eave = true, TowerFloor = true, Pane = true }

-- a heightmap's samples (kit world terrain), bilinear, relative to the op's centre height
function TerrainField.sampleHeight(spec: any, x: number, z: number): number
	local s = spec.samples
	local fx = math.clamp((x - (spec.center[1] - spec.size[1] / 2)) / spec.size[1], 0, 1) * (s.nx - 1)
	local fz = math.clamp((z - (spec.center[3] - spec.size[2] / 2)) / spec.size[2], 0, 1) * (s.nz - 1)
	local ix, iz = math.min(math.floor(fx), s.nx - 2), math.min(math.floor(fz), s.nz - 2)
	local tx, tz = fx - ix, fz - iz
	local function at(a: number, b: number): number
		return s.heights[a * s.nz + b + 1]
	end
	return (at(ix, iz) * (1 - tx) + at(ix + 1, iz) * tx) * (1 - tz)
		+ (at(ix, iz + 1) * (1 - tx) + at(ix + 1, iz + 1) * tx) * tz
end

-- does sound pass through a compiled part?
function TerrainField.audioPass(name: string, collide: boolean, spec: any): boolean
	if type(spec) == "table" and spec.audio ~= nil then
		return spec.audio == false
	end
	if collide or name == "KitMesh" then
		return false
	end
	return not AUDIO_BLOCKERS[name]
end

-- the painted terrain ROLE at (x, z) (meadow, lush, dirt, mud, rock, cliff, snow, sand, scree), or nil when unpainted
function TerrainField.roleAt(spec: any, x: number, z: number): string?
	local s = spec.samples
	if not s or type(s.splat) ~= "string" or type(s.roles) ~= "table" then
		return nil
	end
	local fx = math.clamp((x - (spec.center[1] - spec.size[1] / 2)) / spec.size[1], 0, 1) * (s.nx - 1)
	local fz = math.clamp((z - (spec.center[3] - spec.size[2] / 2)) / spec.size[2], 0, 1) * (s.nz - 1)
	local k = math.round(fx) * s.nz + math.round(fz) + 1
	local b = string.byte(s.splat, k)
	return if b then s.roles[b - 47] else nil
end

function TerrainField.groundHeight(spec: any, x: number, z: number): number
	local h
	if spec.samples and spec.samples.heights then
		h = spec.center[2] + TerrainField.sampleHeight(spec, x, z)
	else
		local n = spec.noise or {}
		local amp, scale, seed = n.amplitude or 0, n.scale or 80, (n.seed or 1) * 0.6180339
		local f, a, total, norm = 1 / scale, 1, 0, 0
		for _ = 1, n.octaves or 3 do
			total += math.noise(x * f, z * f, seed) * a
			norm += a
			f *= 2
			a *= 0.5
		end
		h = spec.center[2] + amp * (total / norm) * 1.6
	end
	for _, pad in spec.flat or {} do
		local d = math.sqrt((x - pad.center[1]) ^ 2 + (z - pad.center[2]) ^ 2)
		local w = Math.smooth((d - pad.radius) / (pad.radius * 0.6 + 8))
		h = (pad.height or spec.center[2]) * (1 - w) + h * w
	end
	return RoadBed.apply(spec.beds, x, z, h)
end

-- terrain for the offline analysis: ground ops sampled on a grid (step studs), solid ops and water as shapes
function TerrainField.terrainField(
	bp: any,
	step: number?,
	bedsOf: { [number]: { any } }?,
	compileFn: ((any, any?) -> (any?, any, any, any))?
): any
	if bedsOf == nil and compileFn ~= nil and type(bp) == "table" and type(bp.build) == "table" then
		for _, laid in bp.build do
			local road = if type(laid) == "table" then laid.path else nil
			if type(road) == "table" and road.ground == true and road.bed ~= nil and road.bed ~= false then
				local ok, _, _, _, extras = pcall(compileFn, bp)
				bedsOf = if ok and type(extras) == "table" then extras.bedsOf else nil
				break
			end
		end
	end
	local env = Environment.compile(bp)
	local out = { ground = {}, solids = {}, water = {} }
	if not env then
		return out
	end
	if bedsOf then
		local gi = 0
		for _, op in env.terrain or {} do
			if op.kind == "ground" then
				gi += 1
				if bedsOf[gi] then
					op.spec = table.clone(op.spec)
					op.spec.beds = bedsOf[gi]
				end
			end
		end
	end
	local s = step or 2
	for _, op in env.terrain or {} do
		local spec = op.spec
		if op.kind == "ground" then
			local gs = if spec.backdrop then math.max(s, 8) else s
			local x0, z0 = spec.center[1] - spec.size[1] / 2, spec.center[3] - spec.size[2] / 2
			local nx, nz = math.floor(spec.size[1] / gs) + 1, math.floor(spec.size[2] / gs) + 1
			local heights = table.create(nx * nz)
			for ix = 0, nx - 1 do
				for iz = 0, nz - 1 do
					heights[ix * nz + iz + 1] = math.round(
						TerrainField.groundHeight(spec, x0 + ix * gs, z0 + iz * gs) * 100
					) / 100
				end
			end
			table.insert(out.ground, {
				x0 = x0,
				z0 = z0,
				step = gs,
				nx = nx,
				nz = nz,
				heights = heights,
				rock = spec.rock,
				rockSlope = spec.rockSlope,
				material = spec.material,
				cy = spec.center and spec.center[2] or 0,
				backdrop = spec.backdrop,
				layers = spec.layers,
				splat = if spec.samples and spec.samples.splat
					then {
						nx = spec.samples.nx,
						nz = spec.samples.nz,
						x0 = x0,
						z0 = z0,
						w = spec.size[1],
						d = spec.size[2],
						roles = spec.samples.splat,
						palette = spec.samples.palette,
					}
					else nil,
			})
		elseif op.kind == "water" then
			table.insert(out.water, { center = spec.center, size = spec.size })
		else
			table.insert(out.solids, { kind = op.kind, spec = spec })
		end
	end
	return out
end

return TerrainField
