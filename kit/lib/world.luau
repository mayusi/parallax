-- world.luau — compile assets/worlds/<Name>.json (level blueprints) into a Rojo model + a flat part list, and gate it.
-- Pure Luau (runs in Lune). Blueprint shape:
-- {
--   "name": "Arena",
--   "palette": { "stone": { "material": "Slate", "color": [90, 92, 98] }, "glass": { "material": "Glass", "color": [180, 220, 255], "transparency": 0.6 } },
--   "build": [ step, ... ]         -- each step is one generator; it becomes a Model named after "name" (or the kind)
-- }
-- Generators (all positions in studs; rot = degrees, same as CFrame.Angles):
--   { "part":  { name?, size, pos, rot?, mat, shape?: Block|Ball|Cylinder|Wedge, collide?, physics? } }
--   { "wall":  { from: [x, z], to: [x, z], y?: 0, height, thickness, mat, gaps?: [{ at, width, height }] } }
--   { "floor": { center: [x, y, z], size: [w, d], thickness?: 1, mat, checker?: [tileSize, "otherMat"] } }
--   { "stairs": { start: [x, y, z], dir: "+X"|"-X"|"+Z"|"-Z", steps, rise, run, width, mat } }
--   { "ring":  { center: [x, y, z], radius, height, thickness, segments, mat, gaps?: n } }
--   { "grid":  { origin: [x, y, z], count: [nx, nz], spacing: [sx, sz], part: { size, mat, shape?, rot? } } }
--   { "scatter": { center: [x, y, z], area: [w, d], count, seed, part: { size: [[min],[max]] | size, mat, shape? }, gap? } }
--   { "spawn": { pos: [x, y, z] } }
-- "lighting": preset | {...} and "terrain": [ops] — see kit/lib/environment.luau (applied at runtime).
-- Gates: sizes 0 < s ≤ 2048 · nothing below the kill plane (y < -400) · part budget (error > 10000, warn > 3000) ·
--        spawns not buried inside geometry · z-fighting (coplanar overlapping faces facing the same way) · palette names.
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local Cave = require("./worldcave")
local Config = require("./config")
local Cover = require("./worldcover")
local Curve = require("./worldcurve")
local Dungeon = require("./worlddungeon")
local Environment = require("./environment")
local Junction = require("./worldjunction")
local LightsBudget = require("../core/world/lights_budget")
local Prefab = require("./worldprefab")
local RojoEmitter = require("../engines/roblox/world/rojo_emitter")
local Route = require("./worldroute")
local Season = require("./worldseason")
local StepsArch = require("../core/world/steps_arch")
local StepsLayout = require("../core/world/steps_layout")
local StepsNature = require("../core/world/steps_nature")
local StylePack = require("../core/world/style_pack")
local TerrainField = require("../core/world/terrain_field")
local Town = require("./worldtown")
local Trails = require("./worldtrails")
local Weather = require("../../src/kit/WeatherRules")
local WorldMath = require("../core/world/math")
local WorldSkin = require("../core/world/skin")

local World = {}
-- one generated ModuleScript's Source stays under this (Roblox caps a string property near 200,000 characters)
World.MODULE_CHARS = 100000

export type Issue = { path: string, message: string, severity: string }
export type Part = {
	name: string,
	class: string,
	size: { number },
	pos: { number },
	rot: { { number } },
	color: { number },
	material: string,
	transparency: number,
	collide: boolean,
	query: boolean?, -- false: raycasts pass through it (decor on a run wall: a ray that hits an inlay's side reads a
	-- sideways wall; only on a part that does not collide)
	anchored: boolean,
	shape: string?,
	spawn: boolean?,
	axisAligned: boolean,
	attributes: { [string]: any }?, -- (breakable: KitBreakable + KitHealth, POI metadata, read by the game)
	tags: { string }?, -- CollectionService tags (e.g. KitPoiDoor, KitPoiSwitch, KitPoiArea)
	children: { any }?, -- lights / particle emitters / a decal
	castShadow: boolean?, -- false: it throws no shadow (a decal's unseen part)
	cover: boolean?, -- a slab of snow or dust laid on another part (kit/lib/worldcover.luau)
	touch: boolean?, -- false: CanTouch off (nothing fires Touched on it: fog)
	fog: boolean?, -- a sheet or puff of low fog (kit/lib/worldfog.luau): seen through, never walked or snowed on
	backdrop: boolean?, -- far scenery (a giant tree on the horizon): seen, never walked, outside the analysis
	mesh: string?, -- a world mesh (kit world meshes) emitted as native MeshPart when uploaded, else KitMesh placeholder
	meshId: string?, -- uploaded rbxassetid:// mesh uri for native MeshPart emission
	textureId: string?, -- uploaded rbxassetid:// texture uri fallback when no SurfaceAppearance is present
	meshInitialSize: { number }?, -- native mesh bounds from registry (MeshPart.InitialSize)
	meshTransparency: number?, -- explicit MeshPart transparency override
	collisionFidelity: string?, -- explicit CollisionFidelity override
	renderFidelity: string?, -- explicit RenderFidelity override
	module: string?, -- a facade module (kit/lib/worldfacade.luau): which kind this mesh is (wall, window, door ...)
	meshCollide: boolean?, -- that mesh is solid (rocks; not leaves): the viewer walks on it and keeps cameras out
}

local SHAPES = { Block = true, Ball = true, Cylinder = true, Wedge = true }

local PARTICLES = RojoEmitter.PARTICLES
local PARTICLE_NAMES = RojoEmitter.PARTICLE_NAMES
World.PARTICLES = PARTICLES

World.SKIN_YAW = WorldSkin.SKIN_YAW
World.TRIM_MAPS = { { "color", "ColorMap" }, { "normal", "NormalMap" }, { "roughness", "RoughnessMap" } }
World.QUOIN_OUT = WorldSkin.QUOIN_OUT
World.ROAD_STAIR_DEG = 16
World.HLOD_TRIS = 2000
World.ROAD_STAIR_RISE = 1
World.ROAD_STAIR_RUN = 1.8
World.ROAD_BANK_MAX = 12
World.ROAD_V3_BEFORE = {} :: { [string]: boolean }
World.QUOIN_BUTT = WorldSkin.QUOIN_BUTT

World.skinSide = WorldSkin.skinSide
World.skinProblem = WorldSkin.skinProblem
World.alongX = WorldMath.alongX
local MATERIALS = {
	Plastic = true,
	SmoothPlastic = true,
	Wood = true,
	WoodPlanks = true,
	Slate = true,
	Concrete = true,
	Brick = true,
	Cobblestone = true,
	Rock = true,
	Sandstone = true,
	Basalt = true,
	Granite = true,
	Marble = true,
	Metal = true,
	DiamondPlate = true,
	CorrodedMetal = true,
	Foil = true,
	Glass = true,
	Neon = true,
	Ice = true,
	Sand = true,
	Grass = true,
	Ground = true,
	Mud = true,
	Snow = true,
	Fabric = true,
	Pebble = true,
	Asphalt = true,
	Pavement = true,
	LeafyGrass = true,
	Limestone = true,
	CrackedLava = true,
	Glacier = true,
	Salt = true,
	Cardboard = true,
	Carpet = true,
	CeramicTiles = true,
	ClayRoofTiles = true,
	RoofShingles = true,
	Leather = true,
	Plaster = true,
	Rubber = true,
}
local KILL_PLANE = -400
local BUDGET_MAX, BUDGET_WARN = 10000, 3000

local mul = WorldMath.mul
World.rotation = WorldMath.rotation
World.turnMatrix = WorldMath.turnMatrix
World.turnPoint = WorldMath.turnPoint
-- the generators a "curve" is followed by: the ones that walk a line of typed "points" (kit/lib/worldcurve.luau)
World.CURVED = { path = true, row = true, palisade = true, wall = true }
-- a wall along points: a joint that turns more than this many degrees is a hard corner (it gets a corner post);
-- up to it the two pieces lap each other (a curve's joints turn far less)
World.WALL_CORNER = 12
-- the characters all the roads' beds may come to in the game's record of its land (one string of about 200,000)
World.BED_CHARS = 120000
-- a SCANNED thing (kit world scan: a real thing photographed, its registry entry carries "scan") keeps its real size:
-- placed more than this share taller or shorter than it is, the mesh step refuses it (unless "resize": true) and any
-- other step that sets it down (scatter, rocks, forest, ...) is warned
World.SCAN_SPREAD = 0.25
-- a curved path: how many pieces in a row may lap one spot and still lie each at its own height (0.01 studs apart)
World.PATH_LEVELS = 6
-- a building's GROUND floor: its boards stand this far over the ground it is built on so a building's floor slab
-- and an adjacent ground slab never share a coplanar top face and flicker (kit world check's z-fighting error).
-- Its foot stays where it was (the slab is that much thicker: a plinth or the ground's cut meets it with no slit);
-- the floors above sit on their storey lines.
World.GROUND_LIFT = 0.08
-- lights that cast shadows near one another (V3 stage F.2: "cap shadow lights, <= 16-24 active"): within SHADOW_REACH
-- studs of any one, more than SHADOW_WARN is a warning, more than SHADOW_MAX an error
World.SHADOW_REACH = LightsBudget.SHADOW_REACH
World.SHADOW_WARN = LightsBudget.SHADOW_WARN
World.SHADOW_MAX = LightsBudget.SHADOW_MAX
-- the generators a "turn" is followed by: everything they make is parts and scale claims (a path also paints the
-- land and keeps later scatter off it, a forest stands each tree on the land under it: those are typed at an angle
-- by their own points, never turned afterwards)
World.TURNABLE = {
	part = true,
	fit = true, -- (a claim typed beside turned things: a lane between two turned walls)
	wall = true,
	floor = true,
	stairs = true,
	ring = true,
	grid = true,
	room = true,
	breakable = true,
	building = true,
	mesh = true,
	ruin = true,
	tower = true,
	bridge = true,
	arch = true,
	city = true,
	crosswalk = true,
	ziggurat = true,
	truss_bridge = true,
	console_bank = true,
	vitrine = true,
}
-- the generators a PREFAB may hold (kit/lib/worldprefab.luau): what they make is parts and scale claims and nothing
-- else, so it can be moved once it is built - the turned kinds, and a decal and a spawn
World.IN_PREFAB = table.clone(World.TURNABLE)
World.IN_PREFAB.decal = true
World.IN_PREFAB.spawn = true
World.IN_PREFAB.city = nil -- (a city grid is refused by the check: not handed on in prefabs)
local isIdentity = WorldMath.isIdentity
local layCells = WorldMath.layCells
local lcg = WorldMath.lcg

-- what may fall round the player ("ambient"; a season's too)
local AMBIENTS = { snow = true, ash = true, leaves = true, embers = true, sand = true, rain = true }
local TERRACE_MODES = { fixed = true, mean = true, median = true, min = true, max = true }

local function isFiniteNum(v: any): boolean
	return type(v) == "number" and v == v and v ~= math.huge and v ~= -math.huge
end

-- Validate and normalize a "terrace" config on a building, room, or town step.
local function parseTerrace(terrace: any, path: string, err: (string, string) -> ()): any?
	if terrace == nil or terrace == false then
		return nil
	end
	if terrace == true then
		return { blend = 12, skirts = true, retaining = true }
	end
	if type(terrace) ~= "table" then
		err(path, "terrace must be true, false, or { blend?, margin?, height?, mode?, skirts?, retaining? }")
		return nil
	end
	if terrace.blend ~= nil and (not isFiniteNum(terrace.blend) or terrace.blend <= 0) then
		err(path .. ".blend", "terrace.blend must be a positive number")
	end
	if terrace.margin ~= nil and (not isFiniteNum(terrace.margin) or terrace.margin <= 0) then
		err(path .. ".margin", "terrace.margin must be a positive number")
	end
	if terrace.height ~= nil and not isFiniteNum(terrace.height) then
		err(path .. ".height", "terrace.height must be a finite number")
	end
	if terrace.mode ~= nil and (type(terrace.mode) ~= "string" or not TERRACE_MODES[terrace.mode]) then
		err(path .. ".mode", 'terrace.mode must be "fixed" | "mean" | "median" | "min" | "max"')
	end
	if terrace.skirts ~= nil and type(terrace.skirts) ~= "boolean" then
		err(path .. ".skirts", "terrace.skirts must be a boolean")
	end
	if terrace.retaining ~= nil and type(terrace.retaining) ~= "boolean" then
		err(path .. ".retaining", "terrace.retaining must be a boolean")
	end
	return {
		blend = if isFiniteNum(terrace.blend) and terrace.blend > 0 then terrace.blend else 12,
		margin = if isFiniteNum(terrace.margin) and terrace.margin > 0 then terrace.margin else nil,
		height = if isFiniteNum(terrace.height) then terrace.height else nil,
		mode = if type(terrace.mode) == "string" and TERRACE_MODES[terrace.mode] then terrace.mode else nil,
		skirts = terrace.skirts ~= false,
		retaining = terrace.retaining ~= false,
	}
end

-- Validate and normalize a top-level "hlod" blueprint config into extras.hlod.
local function parseHlod(hlod: any, err: (string, string) -> ()): any?
	if hlod == nil or hlod == false then
		return nil
	end
	if hlod == true then
		return { enabled = true, cell = 256, maxTris = World.HLOD_TRIS, distance = 384 }
	end
	if type(hlod) ~= "table" then
		err("hlod", "hlod must be true, false, or { cell?, maxTris?, distance?, enabled?, atlasSize?, minPartSize? }")
		return nil
	end
	if hlod.enabled ~= nil and type(hlod.enabled) ~= "boolean" then
		err("hlod.enabled", "hlod.enabled must be a boolean")
	end
	if hlod.cell ~= nil and (not isFiniteNum(hlod.cell) or hlod.cell < 32 or hlod.cell > 2048) then
		err("hlod.cell", "hlod.cell must be a number in 32..2048 studs")
	end
	if
		hlod.maxTris ~= nil and (not isFiniteNum(hlod.maxTris) or hlod.maxTris < 12 or hlod.maxTris > World.HLOD_TRIS)
	then
		err("hlod.maxTris", `hlod.maxTris must be a number in 12..{World.HLOD_TRIS}`)
	end
	if hlod.distance ~= nil and (not isFiniteNum(hlod.distance) or hlod.distance < 32) then
		err("hlod.distance", "hlod.distance must be a number >= 32 studs")
	end
	if hlod.atlasSize ~= nil and (not isFiniteNum(hlod.atlasSize) or hlod.atlasSize < 64 or hlod.atlasSize > 1024) then
		err("hlod.atlasSize", "hlod.atlasSize must be a number in 64..1024 px")
	end
	if hlod.minPartSize ~= nil and (not isFiniteNum(hlod.minPartSize) or hlod.minPartSize < 0) then
		err("hlod.minPartSize", "hlod.minPartSize must be a number >= 0")
	end
	return {
		enabled = hlod.enabled ~= false,
		cell = if isFiniteNum(hlod.cell) then hlod.cell else 256,
		maxTris = if isFiniteNum(hlod.maxTris) then hlod.maxTris else World.HLOD_TRIS,
		distance = if isFiniteNum(hlod.distance) then hlod.distance else 384,
		atlasSize = if isFiniteNum(hlod.atlasSize) then hlod.atlasSize else nil,
		minPartSize = if isFiniteNum(hlod.minPartSize) then hlod.minPartSize else nil,
	}
end

local function recordTerracePad(
	stampPads: { any },
	name: string,
	kind: string,
	c: { number },
	s: { number },
	tCfg: any,
	stepTurn: any
)
	local px, pz, yaw = c[1], c[3], 0
	if stepTurn then
		px, pz = World.turnPoint(c[1], c[3], stepTurn.x, stepTurn.z, stepTurn.deg)
		yaw = stepTurn.deg
	end
	table.insert(stampPads, {
		name = name,
		kind = kind,
		center = { px, pz },
		size = { s[1], s[2] },
		yaw = yaw,
		blend = tCfg.blend,
		margin = tCfg.margin,
		height = tCfg.height,
		mode = tCfg.mode,
		skirts = tCfg.skirts,
		retaining = tCfg.retaining,
	})
end

World.inSeason = WorldSkin.inSeason

-- ---------------------------------------------------------------- compile
-- opts.meshes: a mesh registry in place of build/worldmeshes/meshes.json (the kit's own specs: no Blender run);
-- opts.ids: an ids table in place of assets/ids.json (the kit's own specs: no upload)
function World.compile(bp: any, opts: any?): (any?, { Part }, { Issue }, any)
	local issues: { Issue } = {}
	local function err(path: string, message: string)
		table.insert(issues, { path = path, message = message, severity = "error" })
	end
	local function warn(path: string, message: string)
		table.insert(issues, { path = path, message = message, severity = "warn" })
	end
	if type(bp) ~= "table" or type(bp.name) ~= "string" or type(bp.build) ~= "table" then
		err("blueprint", 'needs "name" and "build": [steps]')
		return nil, {}, issues
	end
	-- ONE WORLD IN SEVERAL SEASONS (kit/lib/worldseason.luau): "seasons" say what each other season changes,
	-- "season" which one this build is. Every season is read here, not only the one built: a broken winter is
	-- found while the summer is built. From here on `bp` is the world as it stands in its season.
	if bp.seasons ~= nil or bp.season ~= nil then
		local wrong = Season.problems(bp)
		for _, p in wrong do
			err("seasons", p)
		end
		if #wrong == 0 then
			for _, name in Season.names(bp) do
				if name ~= bp.season then
					-- (its air, cheaply: the lighting, day, wind and weather it would have - not its land)
					local other = Season.apply(bp, name)
					local _, airIssues = Environment.compile({
						lighting = other.lighting,
						dof = other.dof,
						lightingZones = other.lightingZones,
						day = other.day,
						wind = other.wind,
						terrainColors = other.terrainColors,
					})
					for _, issue in airIssues do
						if issue.severity == "error" then
							err(`seasons.{name}.{issue.path}`, issue.message)
						end
					end
					if other.weather ~= nil and other.weather ~= false then
						local _, weatherProblems = Weather.read(other.weather)
						for _, p in weatherProblems do
							err(`seasons.{name}.weather`, p)
						end
						if other.ambient ~= nil then
							err(
								`seasons.{name}`,
								`in {name} the world has an "ambient" and a "weather" cycle: one of them`
							)
						end
					end
					if other.ambient ~= nil and not AMBIENTS[other.ambient] then
						err(
							`seasons.{name}.ambient`,
							`ambient is "snow" | "rain" | "ash" | "leaves" | "embers" | "sand" (got "{tostring(
								other.ambient
							)}")`
						)
					end
					local remade = bp.seasons[name].palette
					for entry, made in if type(remade) == "table" then remade else {} do
						local m = made.material or "Plastic"
						if not MATERIALS[m] then
							err(`seasons.{name}.palette.{tostring(entry)}`, `unknown material "{tostring(m)}"`)
						end
					end
				end
			end
			bp = Season.apply(bp, bp.season)
		end
	end
	local palette = bp.palette or {}
	local parts: { Part } = {}
	local groups: { { name: string, parts: { Part }, stream: any } } = {}
	-- the corner quoins placed (a skin's strips), each with the offset from its middle to its corner and whose
	-- building it dresses: one on a corner butted against another building is taken out at the end of the build
	local quoined: { { part: Part, c: { number }, owner: string? } } = {}
	local current: { Part } = {}
	-- worn trails painted INTO the terrain (path "worn": "<Material>"): { material, width, points = {{x, y, z}} }
	local paints: { any } = {}
	-- every road / trail laid so far ({ points = {{x, z}}, r = keep-clear radius }): later scatter / forest / rocks
	-- steps keep off them by themselves ("avoidRoads": false to allow it)
	local roadLines: { { points: { { number } }, r: number } } = {}
	local function nearRoad(x: number, z: number, margin: number): boolean
		for _, rl in roadLines do
			local pts = rl.points
			for k = 1, #pts - 1 do
				local x1, z1, x2, z2 = pts[k][1], pts[k][2], pts[k + 1][1], pts[k + 1][2]
				local vx, vz = x2 - x1, z2 - z1
				local t = math.clamp(((x - x1) * vx + (z - z1) * vz) / math.max(vx * vx + vz * vz, 1e-9), 0, 1)
				if (x - x1 - vx * t) ^ 2 + (z - z1 - vz * t) ^ 2 < (rl.r + margin) ^ 2 then
					return true
				end
			end
		end
		return false
	end

	-- the terrain parts can stand on: a step with "ground": true is lifted onto the compiled ground at its anchor
	-- (center / pos / from / start / first point) and its lowest blocks sink into the slope (nothing floats)
	local groundOps = {}
	-- ROAD BEDS (src/kit/RoadBed.luau; the owner's W-R07): the beds each ground op carries, by the op's place among the
	-- ground ops - laid by "bed" on a path, handed to the game with the land and to kit world check with its heights
	local bedsOf: { [number]: { any } } = {}
	local bedsLaid: { any } = {} -- (each bed: its road, its grade, the most it cuts and fills)
	local junctionsLaid: { any } = {} -- (each junction pad: its node, kind, radius, arms, tilt - kit/lib/worldjunction.luau)
	local roomsFurnished: { any } = {} -- (each room of a floor cut into rooms that was furnished: interior_v2)
	local bedChars = 0 -- (the characters the beds come to in the game's record of its land)
	local waterOps = {} -- (water a routed road goes round: kit/lib/worldroute.luau)
	do
		local envG = Environment.compile(bp)
		for _, op in (envG and envG.terrain) or {} do
			if op.kind == "ground" then
				table.insert(groundOps, op.spec)
			elseif op.kind == "water" or (op.kind == "block" and op.spec.wasWater == true) then
				-- (a lake a season froze - kit/lib/worldseason.luau makes it a block of ice - is still a lake to
				-- the road: the same road in every season, and never laid under the ice)
				table.insert(waterOps, op.spec)
			end
		end
	end
	local function groundAt(x: number, z: number): number?
		local best: number? = nil
		for _, s in groundOps do
			if math.abs(x - s.center[1]) <= s.size[1] / 2 and math.abs(z - s.center[3]) <= s.size[2] / 2 then
				local h = World.groundHeight(s, x, z)
				if best == nil or h > best then
					best = h
				end
			end
		end
		return best
	end
	-- the painted role under (x, z): the topmost ground op that is painted there
	local function roleAt(x: number, z: number): string?
		local best: number?, role: string? = nil, nil
		for _, s in groundOps do
			if math.abs(x - s.center[1]) <= s.size[1] / 2 and math.abs(z - s.center[3]) <= s.size[2] / 2 then
				local h = World.groundHeight(s, x, z)
				if best == nil or h > best then
					best, role = h, World.roleAt(s, x, z)
				end
			end
		end
		return role
	end
	-- may an item of a scatter / cover step stand at (x, z)? With "ground": true it stands on the terrain (and the
	-- terrain's height is returned), "slopeMax" (degrees) keeps it off cliffs, "above" / "below" bound the height,
	-- "avoid": [[x, z, radius], ...] keeps paths, plazas and water clear.
	local function terrainSite(spec: any, x: number, z: number): (boolean, number)
		for _, a in spec.avoid or {} do
			if (x - a[1]) ^ 2 + (z - a[2]) ^ 2 < a[3] ^ 2 then
				return false, 0
			end
		end
		if spec.avoidRoads ~= false and nearRoad(x, z, spec.roadMargin or 4) then
			return false, 0
		end
		if spec.ground ~= true then
			return true, 0
		end
		local h = groundAt(x, z)
		if h == nil then
			return false, 0
		end
		if (spec.above and h < spec.above) or (spec.below and h > spec.below) then
			return false, h
		end
		-- ECOLOGY from the painter: "roles": only on these painted roles; "avoidRoles": never on these
		if type(spec.roles) == "table" or type(spec.avoidRoles) == "table" then
			local role = roleAt(x, z)
			if type(spec.roles) == "table" and (role == nil or not table.find(spec.roles, role)) then
				return false, h
			end
			if type(spec.avoidRoles) == "table" and role ~= nil and table.find(spec.avoidRoles, role) then
				return false, h
			end
		end
		if spec.slopeMax then
			local e = 2
			local gx = ((groundAt(x + e, z) or h) - (groundAt(x - e, z) or h)) / (2 * e)
			local gz = ((groundAt(x, z + e) or h) - (groundAt(x, z - e) or h)) / (2 * e)
			if math.deg(math.atan(math.sqrt(gx * gx + gz * gz))) > spec.slopeMax then
				return false, h
			end
		end
		return true, h
	end
	-- per step: { dy = lift, sink = studs blocks reach below their base } while a "ground" step is being built
	local stepGround: { dy: number, sink: number }? = nil

	local function mat(path: string, key: any): (string, { number }, number)
		local entry = palette[key]
		if type(entry) ~= "table" then
			err(path, `unknown palette entry "{tostring(key)}" — add it to "palette"`)
			return "Plastic", { 163, 162, 165 }, 0
		end
		local m = entry.material or "Plastic"
		if not MATERIALS[m] then
			err(path, `palette "{key}": unknown material "{m}"`)
		end
		return m, entry.color or { 163, 162, 165 }, entry.transparency or 0
	end

	-- world meshes (kit world meshes -> build/worldmeshes/meshes.json; kit upload -> ids.worldmeshes / worldtextures)
	local meshReg: { [string]: any } = {}
	local mapIds: { [string]: any } = {}
	local meshIds, texIds = {}, {}
	do
		local rp = Config.build("worldmeshes") .. "/meshes.json"
		if type(opts) == "table" and type(opts.meshes) == "table" then
			meshReg = opts.meshes
		elseif fs.isFile(rp) then
			local ok, r = pcall(serde.decode, "json" :: any, fs.readFile(rp))
			if ok and type(r) == "table" then
				meshReg = r
			end
		end
		local ip = Config.path("ids")
		if type(opts) == "table" and type(opts.ids) == "table" then
			-- (opts.ids: an ids table in place of assets/ids.json - the kit's own specs: no upload)
			meshIds, texIds = opts.ids.worldmeshes or {}, opts.ids.worldtextures or {}
			mapIds = opts.ids.terrainmaps or {}
		elseif fs.isFile(ip) then
			local ok, ids = pcall(serde.decode, "json" :: any, fs.readFile(ip))
			if ok and type(ids) == "table" then
				meshIds, texIds = ids.worldmeshes or {}, ids.worldtextures or {}
				mapIds = ids.terrainmaps or {}
			end
		end
	end
	local meshesNoId: { [string]: boolean } = {}
	local trimsNoId: { [string]: boolean } = {} -- (the W3 kit's trim maps not uploaded yet: kit_trim_<sheet>_<map>)
	local dressKey: string? = nil
	local dressSeq = 0
	local function assetUri(raw: any): string?
		if raw == nil then
			return nil
		end
		local s = tostring(raw)
		if string.sub(s, 1, 13) == "rbxassetid://" then
			return s
		end
		local digits = string.match(s, "%d+")
		return if digits then `rbxassetid://{digits}` else nil
	end
	local STRUCTURAL_MODULES = {
		wall = true,
		roof = true,
		gable = true,
		tower = true,
		bridge = true,
	}
	local function attachMeshMeta(p: Part, meshName: string, regEntry: any, isCollide: boolean, ownCastShadow: boolean?)
		p.mesh = meshName
		p.meshCollide = isCollide or nil
		p.meshInitialSize = if type(regEntry) == "table" and type(regEntry.size) == "table" then regEntry.size else nil
		local meshUri = assetUri(meshIds[meshName])
		local texUri = assetUri(texIds[meshName])
		p.meshId = meshUri
		p.textureId = texUri
		if ownCastShadow ~= nil then
			p.castShadow = ownCastShadow
		end
		p.attributes = {
			KitMesh = meshName,
			MeshId = meshUri,
			TextureId = texUri,
			Collide = isCollide,
			KitAudioPass = (not isCollide) or nil,
			KitDress = dressKey,
		}
		if not meshUri then
			meshesNoId[meshName] = true
		end
		if type(regEntry) == "table" and type(regEntry.trim) == "string" then
			local maps: { [string]: string } = {}
			for _, m in World.TRIM_MAPS do
				local key = `kit_trim_{regEntry.trim}_{m[1]}`
				local uri = assetUri(texIds[key])
				if uri then
					maps[m[2]] = uri
				else
					trimsNoId[key] = true
				end
			end
			if maps.ColorMap ~= nil then
				local kids: { any } = p.children or {}
				table.insert(kids, { kind = "surface", maps = maps })
				p.children = kids
			end
		elseif type(regEntry) == "table" and type(regEntry.pbr) == "table" then
			local maps: { [string]: string } = {}
			for key, prop in
				{ color = "ColorMap", normal = "NormalMap", roughness = "RoughnessMap", metal = "MetalnessMap" }
			do
				local uri = if regEntry.pbr[key] then assetUri(texIds[regEntry.pbr[key]]) else nil
				if uri then
					maps[prop] = uri
				end
			end
			if maps.ColorMap ~= nil then
				local kids: { any } = p.children or {}
				table.insert(kids, { kind = "surface", maps = maps })
				p.children = kids
			end
		end
	end
	-- scanned meshes set far from their real size: one warning each (the first place, how many), not one a copy
	local scanOff: { [string]: { path: string, n: number, lo: number, hi: number, r: any } } = {}
	local scanOrder: { string } = {}
	local placeMesh: (string, string, number, number, number, number, number, boolean, any) -> Part? -- (below `add`)
	-- THE GREYBOX (kit world greybox; LIMITATIONS_FIXES_V3.md stage A.2, W1 "walked greybox ... before meshes"): the
	-- world with no mesh - a skin or a facade not worn (the house built plain, its walls seen), the far ranges as their
	-- wedges, every other mesh a plain grey box of its own size where it stands
	local greybox = type(opts) == "table" and opts.greybox == true

	-- the turn of the step being built ({ deg, x, z }, set at the step's start): `add` drops a part wholly under the
	-- land, and must ask that of where the part WILL stand once its step is turned (a fresh reader, 2026-11-13: a part
	-- turned onto open ground was dropped for the hill it was typed under, with no message)
	local stepTurn: any = nil
	-- the step being built stands in a placed PREFAB (kit/lib/worldprefab.luau): it is built where it is typed and
	-- moved after, so `add` must not judge it by the land where it is typed
	local stepPlaced = false
	-- the building being DRESSED (a skin, a facade): its path while it is built. Every part of it made unseen says
	-- whose it is (KitBlockout) and every mesh that dresses it says the same (KitDress), so the runtime can show a
	-- building's own walls while its meshes are not there (src/kit/WorldMeshes.luau; the owner's W-R01)
	-- (not only a building: a mesh TREE has an unseen trunk you bump into, a castle WALL of modules and a mesh
	-- TOWER stand on unseen collision too - a fresh reader found all three still invisible obstacles)
	local function dressBegin(path: string)
		dressSeq += 1
		dressKey = `{path}#{dressSeq}`
	end
	local function add(path: string, spec: any, size: { number }, pos: { number }, rot: { { number } }?)
		local m, color, transparency
		if spec.mat == nil and type(spec.material) == "string" and type(spec.color) == "table" then
			m = spec.material
			if not MATERIALS[m] then
				err(path .. ".material", `unknown material "{m}"`)
			end
			color = spec.color
			transparency = spec.transparency or 0
		else
			m, color, transparency = mat(path .. ".mat", spec.mat)
		end
		local shape = spec.shape or "Block"
		if not SHAPES[shape] then
			err(path .. ".shape", "shape must be Block | Ball | Cylinder | Wedge")
		end
		for i = 1, 3 do
			if type(size[i]) ~= "number" or size[i] <= 0 or size[i] > 2048 then
				err(path .. ".size", `size must be 3 numbers in 0..2048 (got {tostring(size[i])})`)
				return
			end
		end
		local r = rot or World.rotation(spec.rot)
		if stepGround then
			pos = { pos[1], pos[2] + stepGround.dy, pos[3] }
			-- a block resting at the step's base sinks into the terrain (on a slope one side would float)
			local upright = math.abs(r[2][2]) > 0.999
			if stepGround.sink > 0 and shape == "Block" and upright and spec.sink ~= false then
				local bottom = pos[2] - size[2] / 2
				if bottom <= stepGround.dy + 0.6 then
					size = { size[1], size[2] + stepGround.sink, size[3] }
					pos = { pos[1], pos[2] - stepGround.sink / 2, pos[3] }
				end
			end
		end
		-- a part wholly under the land is wasted budget nobody sees or touches (kit world check's look lint): its top
		-- below the land at its centre and corners -> never emitted (spawns, lights, particles and backdrops kept)
		if
			#groundOps > 0
			and not stepPlaced -- (a prefab's step is built where it is typed and moved after: not judged here)
			and not spec.backdrop
			and spec.name ~= "Spawn"
			and not spec.light
			and not spec.particles
		then
			local tr, tx, tz = r, pos[1], pos[3] -- (as it will stand)
			if stepTurn then
				tr = mul(World.turnMatrix(stepTurn.deg), r)
				tx, tz = World.turnPoint(pos[1], pos[3], stepTurn.x, stepTurn.z, stepTurn.deg)
			end
			local ex = math.abs(tr[1][1]) * size[1] / 2
				+ math.abs(tr[1][2]) * size[2] / 2
				+ math.abs(tr[1][3]) * size[3] / 2
			local ey = math.abs(tr[2][1]) * size[1] / 2
				+ math.abs(tr[2][2]) * size[2] / 2
				+ math.abs(tr[2][3]) * size[3] / 2
			local ez = math.abs(tr[3][1]) * size[1] / 2
				+ math.abs(tr[3][2]) * size[2] / 2
				+ math.abs(tr[3][3]) * size[3] / 2
			local lowest = math.huge
			for _, o in { { 0, 0 }, { -1, -1 }, { 1, -1 }, { -1, 1 }, { 1, 1 } } do
				local h = groundAt(tx + o[1] * ex, tz + o[2] * ez)
				if h == nil then
					lowest = -math.huge
					break
				end
				lowest = math.min(lowest, h)
			end
			if pos[2] + ey < lowest - 0.5 then
				return nil
			end
		end
		local p: Part = {
			name = spec.name or "Part",
			class = if shape == "Wedge" then "WedgePart" else "Part",
			shape = if shape == "Wedge" then nil else shape,
			size = size,
			pos = pos,
			rot = r,
			color = color,
			material = m,
			transparency = spec.transparency or transparency,
			collide = spec.collide ~= false,
			query = if spec.collide == false and spec.query == false then false else nil,
			touch = if spec.touch == false then false else nil,
			castShadow = if spec.castShadow ~= nil then spec.castShadow else nil,
			anchored = not spec.physics,
			axisAligned = isIdentity(r),
			backdrop = spec.backdrop,
			attributes = if type(spec.attributes) == "table" then table.clone(spec.attributes) else nil,
			tags = if type(spec.tags) == "table" then table.clone(spec.tags) else nil,
		}
		-- glows and particles ride as children of the part (PointLight / SpotLight, ParticleEmitter presets)
		if spec.light or spec.particles then
			p.children = {}
			if type(spec.light) == "table" then
				table.insert(p.children, { kind = "light", spec = spec.light })
			end
			if spec.particles then
				if not PARTICLES[spec.particles] then
					err(path .. ".particles", `unknown particle preset "{tostring(spec.particles)}" ({PARTICLE_NAMES})`)
				else
					table.insert(p.children, { kind = "particles", preset = spec.particles })
				end
			end
		end
		-- ACOUSTICS: a part that does not collide lets sound through (leaves, grass, flames, rugs, mist) - except a
		-- roof, a window pane or a "audio": true part; "audio": false lets a colliding part pass too (Acoustics runtime)
		if World.audioPass(p.name, p.collide, spec) then
			p.attributes = p.attributes or {}
			p.attributes.KitAudioPass = true
		end
		if dressKey and spec.transparency == 1 and spec.name ~= "KitMesh" then
			p.attributes = p.attributes or {}
			p.attributes.KitBlockout = dressKey
		end
		table.insert(parts, p)
		table.insert(current, p)
		return p
	end

	-- a world mesh standing at (x, base, z): an invisible placeholder the runtime (kit WorldMeshes) turns into the
	-- MeshPart (AssetService:CreateMeshPartAsync — nothing can write MeshId, measured), scaled to `height`, turned
	-- `yaw` degrees. The mesh's own origin (its trunk's foot, a rock's base) is put on (x, base, z).
	placeMesh = function(path, name, x, base, z, height, yaw, collide, palMat, scanResize: boolean?)
		local r = meshReg[name]
		if not r then
			err(path, `no world mesh "{name}" — make it: lune run kit world meshes`)
			return nil
		end
		if greybox and type(r.size) == "table" then
			local g = height / math.max(r.size[2], 0.01)
			local lo = if type(r.min) == "table" then r.min else { -r.size[1] / 2, 0, -r.size[3] / 2 }
			local gx, gy, gz = (lo[1] + r.size[1] / 2) * g, (lo[2] + r.size[2] / 2) * g, (lo[3] + r.size[3] / 2) * g
			local ga = math.rad(yaw)
			return add(
				path,
				{ name = "Greybox", mat = palMat, collide = collide, sink = false },
				{ math.max(r.size[1] * g, 0.05), math.max(r.size[2] * g, 0.05), math.max(r.size[3] * g, 0.05) },
				{ x + gx * math.cos(ga) + gz * math.sin(ga), base + gy, z - gx * math.sin(ga) + gz * math.cos(ga) },
				World.rotation({ 0, yaw, 0 })
			)
		end
		local k = height / math.max(r.size[2], 0.01)
		if r.scan and math.abs(k - 1) > World.SCAN_SPREAD and not scanResize then
			local o = scanOff[name]
			if not o then
				o = { path = path, n = 0, lo = height, hi = height, r = r }
				scanOff[name] = o
				table.insert(scanOrder, name)
			end
			o.n += 1
			o.lo, o.hi = math.min(o.lo, height), math.max(o.hi, height)
		end
		if r.parts then -- an imported asset: one MeshPart per material (a MeshPart carries one texture), placed together
			local first = nil
			local a = math.rad(yaw)
			for _, pn in r.parts do
				local pr = meshReg[pn]
				if pr then
					local pcx, pcy, pcz =
						(pr.min[1] + pr.size[1] / 2) * k,
						(pr.min[2] + pr.size[2] / 2) * k,
						(pr.min[3] + pr.size[3] / 2) * k
					local prx, prz = pcx * math.cos(a) + pcz * math.sin(a), -pcx * math.sin(a) + pcz * math.cos(a)
					local p = add(
						path,
						{ name = "KitMesh", mat = palMat, collide = false, transparency = 1, sink = false },
						{
							math.max(pr.size[1] * k, 0.05),
							math.max(pr.size[2] * k, 0.05),
							math.max(pr.size[3] * k, 0.05),
						},
						{ x + prx, base + pcy, z + prz },
						World.rotation({ 0, yaw, 0 })
					)
					if p then
						local shadow: boolean? = if pr.castShadow ~= nil
							then pr.castShadow == true
							elseif pr.kind == "gothic_house" then true
							else nil
						attachMeshMeta(p, pn, pr, collide and not pr.foliage, shadow)
						first = first or p
					end
				end
			end
			return first
		end
		local size = { r.size[1] * k, r.size[2] * k, r.size[3] * k }
		local cx, cy, cz =
			(r.min[1] + r.size[1] / 2) * k, (r.min[2] + r.size[2] / 2) * k, (r.min[3] + r.size[3] / 2) * k
		local a = math.rad(yaw)
		local rx, rz = cx * math.cos(a) + cz * math.sin(a), -cx * math.sin(a) + cz * math.cos(a)
		local p = add(
			path,
			{ name = "KitMesh", mat = palMat, collide = false, transparency = 1, sink = false },
			size,
			{ x + rx, base + cy, z + rz },
			World.rotation({ 0, yaw, 0 })
		)
		if p then
			local shadow: boolean? = if r.castShadow ~= nil
				then r.castShadow == true
				elseif r.kind == "gothic_house" then true
				else nil
			attachMeshMeta(p, name, r, collide, shadow)
		end
		return p
	end

	-- a FACADE MODULE (kit/lib/worldfacade.luau; kit world meshes kind "gothic_module") with its own origin - the
	-- foot of its middle, on the wall's centre line - on (x, base, z), turned `yaw`, STRETCHED sx / sy / sz along its
	-- own width / height / depth (a MeshPart's Size is free per axis). Seen only: the wall behind it is the collision.
	-- (the stretch is asked against the module's recipe BOX - registry "box" - not the mesh's own bounds: a hood
	-- mould or an eave that stands past the box must not shrink the whole module)
	local function placeModule(path, name, x, base, z, yaw, sx, sy, sz, palMat, own: any?)
		local r = meshReg[name]
		if not r then
			return nil
		end
		-- a module cut from the W3 kit (registry "parts"): its meshes on the OTHER trim sheet stand with it, in the
		-- same frame, stretched by the same factors (each placed by its own bounds)
		if own == nil and type(r.parts) == "table" then
			for _, part in r.parts do
				if type(part) == "string" and type(meshReg[part]) == "table" then
					placeModule(path, part, x, base, z, yaw, sx, sy, sz, palMat, r)
				end
			end
		end
		local cx, cy, cz =
			(r.min[1] + r.size[1] / 2) * sx, (r.min[2] + r.size[2] / 2) * sy, (r.min[3] + r.size[3] / 2) * sz
		local a = math.rad(yaw)
		local rx, rz = cx * math.cos(a) + cz * math.sin(a), -cx * math.sin(a) + cz * math.cos(a)
		local p = add(
			path,
			{ name = "KitMesh", mat = palMat, collide = false, transparency = 1, sink = false },
			{ math.max(r.size[1] * sx, 0.05), math.max(r.size[2] * sy, 0.05), math.max(r.size[3] * sz, 0.05) },
			{ x + rx, base + cy, z + rz },
			World.rotation({ 0, yaw, 0 })
		)
		if p then
			p.module = r.module
			local shadow: boolean? = if r.castShadow ~= nil
				then r.castShadow == true
				elseif own == nil and type(r.module) == "string" and STRUCTURAL_MODULES[r.module] then true
				else nil
			attachMeshMeta(p, name, r, false, shadow)
		end
		return p
	end
	local facadeSaid: { [string]: boolean } = {}

	-- a cylinder from a to b (Roblox cylinders lie along local X: the X column of the rotation is a -> b)
	local function between(path: string, spec: any, a: { number }, b: { number }, radius: number): Part?
		local d = { b[1] - a[1], b[2] - a[2], b[3] - a[3] }
		local len = math.sqrt(d[1] ^ 2 + d[2] ^ 2 + d[3] ^ 2)
		if len < 0.05 then
			return nil
		end
		local s = table.clone(spec)
		s.shape = "Cylinder"
		return add(path, s, { len, radius * 2, radius * 2 }, {
			(a[1] + b[1]) / 2,
			(a[2] + b[2]) / 2,
			(a[3] + b[3]) / 2,
		}, World.alongX(d))
	end

	-- a triangular prism (two wedges back to back): crest along local X at height H over (cx, by, cz), base D deep.
	-- Two of them crossed at right angles make a point from any side: mountain peaks, pine tiers, spires.
	local function prism(
		path: string,
		spec: any,
		cx: number,
		by: number,
		cz: number,
		L: number,
		H: number,
		D: number,
		yaw: number
	)
		L, H, D = math.min(L, 2048), math.min(H, 2048), math.min(D, 4096)
		local ry = World.rotation({ 0, yaw, 0 })
		for side = -1, 1, 2 do
			local s = table.clone(spec)
			s.shape = "Wedge"
			local off = side * D / 4
			add(path, s, { L, H, D / 2 }, {
				cx + ry[1][3] * off,
				by + H / 2,
				cz + ry[3][3] * off,
			}, World.rotation({ 0, yaw + (if side > 0 then 180 else 0), 0 }))
		end
	end

	-- LANDMARKS (AAA gap W2: the world's "weenies", for kit world check's landmark guidance): a step marked
	-- "landmark": true, or one that obviously is (a tree >= 150 studs, a tower >= 60, a building of 3+ floors, a peak);
	-- its top is the highest point of the parts it built (after its lift onto the land)
	local landmarks: { any } = {}
	-- SCALE CLAIMS (kit world check's "scale" sheet): what each piece says it is (a door w x h, a stair's rise x run,
	-- a rail, a room's clear height, an alley / street / run wall / push-up wall / roof gap), measured against the
	-- rig's sheet; a piece out of scale FAILS the check. Stairs claim themselves; "fit": "<kind>" on a part; the
	-- "fit" op claims what has no part of its own (a mesh building's door, a street between rows)
	local fits: { any } = {}
	-- TURN (2026-11-13; the owner's method list: procedural buildings, modular construction, splines - "the building
	-- generator on any angle"): "turn": <degrees> on a step turns EVERYTHING the step made - its parts (walls, slabs,
	-- stairs, furniture, panes, its mesh skin) and its scale claims - about a vertical line through its anchor
	-- ("about": [x, z]; else its center / pos; a wall's middle). The generators stay axis-aligned inside and are
	-- turned once they are done, so a turned house is the same house: same rooms, same door, same claims.
	local turning: any = nil
	local function finishTurn()
		local t = turning
		if not t then
			return
		end
		turning = nil
		local m = World.turnMatrix(t.deg)
		for _, p in t.parts do
			local x, z = World.turnPoint(p.pos[1], p.pos[3], t.x, t.z, t.deg)
			p.pos = { x, p.pos[2], z } -- (a new table: a part's pos can be the blueprint's own)
			p.rot = mul(m, p.rot)
			p.axisAligned = isIdentity(p.rot)
		end
		for i = t.firstFit, #fits do
			local f = fits[i]
			if type(f.pos) == "table" then
				local x, z = World.turnPoint(f.pos[1], f.pos[3], t.x, t.z, t.deg)
				f.pos = { x, f.pos[2], z }
			end
			for _, key in { "from", "to" } do
				local v = f[key]
				if type(v) == "table" and #v == 2 then
					local x, z = World.turnPoint(v[1], v[2], t.x, t.z, t.deg)
					f[key] = { x, z }
				elseif type(v) == "table" and #v == 3 then
					local x, z = World.turnPoint(v[1], v[3], t.x, t.z, t.deg)
					f[key] = { x, v[2], z }
				end
			end
			f.yaw = (f.yaw or 0) + t.deg -- (kit world check measures a turned claim in its own frame)
		end
	end
	-- PREFABS (kit/lib/worldprefab.luau): a step that stands in a placed prefab was built where it is typed (round
	-- the prefab's origin); what it made is moved here, after its own turn: shifted to the placement's "at" and
	-- turned about it, then again by each prefab that one stands in
	local placing: any = nil
	local function finishPlace()
		local t = placing
		if not t then
			return
		end
		placing = nil
		for _, move in t.moves do
			local m = World.turnMatrix(move.deg)
			for _, p in t.parts do
				local x, z = World.turnPoint(p.pos[1] + move.dx, p.pos[3] + move.dz, move.x, move.z, move.deg)
				p.pos = { x, p.pos[2] + move.dy, z }
				if move.deg % 360 ~= 0 then
					p.rot = mul(m, p.rot)
					p.axisAligned = isIdentity(p.rot)
				end
			end
			for i = t.firstFit, #fits do
				local f = fits[i]
				if type(f.pos) == "table" then
					local x, z = World.turnPoint(f.pos[1] + move.dx, f.pos[3] + move.dz, move.x, move.z, move.deg)
					f.pos = { x, f.pos[2] + move.dy, z }
				end
				for _, key in { "from", "to" } do
					local v = f[key]
					if type(v) == "table" and #v == 2 then
						local x, z = World.turnPoint(v[1] + move.dx, v[2] + move.dz, move.x, move.z, move.deg)
						f[key] = { x, z }
					elseif type(v) == "table" and #v == 3 then
						local x, z = World.turnPoint(v[1] + move.dx, v[3] + move.dz, move.x, move.z, move.deg)
						f[key] = { x, v[2] + move.dy, z }
					end
				end
				-- (a claim's own ground heights - a sloped lane's two ends - are lifted with it)
				if type(f.ground) == "table" then
					local lifted = {}
					for k, v in f.ground do
						lifted[k] = if type(v) == "number" then v + move.dy else v
					end
					f.ground = lifted
				elseif type(f.ground) == "number" then
					f.ground += move.dy
				end
				f.yaw = (f.yaw or 0) + move.deg
			end
		end
	end
	local pending: any = nil
	local function finishLandmark()
		if not pending then
			return
		end
		local best: any = nil
		for _, p in current do
			local ey = math.abs(p.rot[2][1]) * p.size[1] / 2
				+ math.abs(p.rot[2][2]) * p.size[2] / 2
				+ math.abs(p.rot[2][3]) * p.size[3] / 2
			local top = p.pos[2] + ey
			if not best or top > best[2] then
				best = { p.pos[1], top, p.pos[3] }
			end
		end
		if best then
			table.insert(landmarks, { name = pending, top = best })
		end
		pending = nil
	end
	-- MACRO generators: a "town" step is a PLAN (kit/lib/worldtown.luau: streets as a graph round a closed square,
	-- blocks, terraced lots); it is expanded HERE into the steps it stands for (floor, building, wall, fit), each
	-- keeping the town step's own path in its messages. The plan's record rides out in the extras (kit world town)
	local expanded: { any }, stepPaths: { string } = {}, {}
	local stepPlaces: { [number]: any } = {} -- (a step of a placed prefab: its moves and its placement's name)
	local prefabsPlaced: { any } = {} -- (each placement: its prefab, its name, how many steps it came to)
	local prefabsOk = bp.prefabs == nil
	if bp.prefabs ~= nil then
		local wrong = Prefab.problems(bp.prefabs, World.IN_PREFAB)
		for _, p in wrong do
			err("prefabs", p)
		end
		prefabsOk = #wrong == 0
	end
	local trailsGrown: { any } = {} -- (each trails step: its runs, its length, how far its walkers walked)
	local fogLaid: { any } = {} -- (each fog step: its sheets and cells, handed back in the extras)
	local placedCount: { [string]: number } = {}
	local placedNames: { [string]: boolean } = {}
	local towns: { any } = {}
	local routes: { any } = {} -- (each routed road: its points and measures, handed back in the extras)
	local ecosystems: { any } = {} -- (each grown forest: how many of each kind stand, its census, its dead)
	local decalsLaid: { any } = {} -- (each decal step: how many it lays, how many are in the game, which wait)
	local decalsWaiting: { [string]: boolean } = {} -- (decals made and not uploaded: said once each)
	local decalsAt: { [string]: boolean } = {} -- (where a decal lies already: two on one spot flicker)
	local tileLayouts: { any } = {} -- (each place laid out of tiles: how many of each tile, how often it was begun)
	local onMeshes: { any } = {} -- (each mesh with things set down on its surface: how many points, how many placed)
	-- THE POINTS ON A MESH'S SURFACE (kit world scatter-on <mesh> --as <name>: Geometry Nodes in Blender,
	-- kit/world/gnscatter_blender.py -> build/worldmeshes/<mesh>.on.<name>.json); opts.scatters["<mesh>.<name>"]
	-- in its place (the kit's own specs: no Blender run)
	local function pointsOn(mesh: string, name: string): any?
		if type(opts) == "table" and type(opts.scatters) == "table" then
			return opts.scatters[`{mesh}.{name}`]
		end
		local file = `{Config.build("worldmeshes")}/{mesh}.on.{name}.json`
		if fs.isFile(file) then
			local ok, data = pcall(serde.decode, "json" :: any, fs.readFile(file))
			if ok and type(data) == "table" then
				return data
			end
		end
		return nil
	end
	local dungeons: { any } = {} -- (each dungeon: its rooms' places and its measures, handed back in the extras)
	local caves: { any } = {} -- (each cave: its start, its farthest place and its measures)
	local stampPads: { any } = {} -- (terrace pads for terrain_stamp.py, exported in extras.stampSpec)
	local stampZones: { any } = {} -- (town erosion-protection zones for terrain_stamp.py, exported in extras.stampSpec)
	local hlodConfig: any = parseHlod(bp.hlod, err)
	for i, step in bp.build do
		local kind, spec = next(step)
		if kind == "town" and type(spec) == "table" then
			local here = `build[{i}].town`
			local townSpec = spec
			local styleDims: any = nil
			if spec.style ~= nil then
				if type(spec.style) ~= "string" or spec.style == "" then
					err(here .. ".style", 'style must be a style pack name (e.g. "medieval_stone", "japanese_timber")')
				else
					local loaded, sErr = StylePack.dims(spec.style)
					if not loaded then
						err(here .. ".style", sErr or `unknown style pack "{spec.style}"`)
					else
						styleDims = loaded
						townSpec = table.clone(spec)
						if townSpec.grid == nil then
							townSpec.grid = styleDims.grid
						end
						if townSpec.floorHeights == nil then
							townSpec.floorHeights = { styleDims.floorHeight, styleDims.floorHeight + 1 }
						end
						local house = if type(spec.house) == "table" then table.clone(spec.house) else {}
						if house.thickness == nil then
							house.thickness = styleDims.thickness
						end
						if house.roof == nil then
							house.roof = styleDims.roof.blueprintRoof
						end
						local door = if type(house.door) == "table" then table.clone(house.door) else {}
						if door.width == nil then
							door.width = styleDims.door.width
						end
						if door.height == nil then
							door.height = styleDims.door.height
						end
						house.door = door
						local win = if type(house.windows) == "table" then table.clone(house.windows) else {}
						if win.width == nil then
							win.width = styleDims.window.width
						end
						if win.height == nil then
							win.height = styleDims.window.height
						end
						if win.sill == nil then
							win.sill = styleDims.window.sill
						end
						house.windows = win
						townSpec.house = house
					end
				end
			end
			local plan = Town.plan(townSpec)
			for _, issue in plan.issues do
				if issue.severity == "error" then
					err(here, issue.message)
				else
					warn(here, issue.message)
				end
			end
			if spec.ground == true then
				warn(here, 'a town stands on level ground in this version ("ground": true is not followed)')
			end
			if spec.turn ~= nil or spec.about ~= nil then
				err(
					here .. ".turn",
					'a town is not turned by "turn": its streets bend by its own "bend": <degrees>, its place is its "center"'
				)
			end
			if spec.stream ~= nil then
				err(
					here .. ".stream",
					'a town is not kept loaded as a whole: say it of its landmark house - "landmark": { "stream": "always" } (or "area")'
				)
			end
			local townTerrace = parseTerrace(spec.terrace, here .. ".terrace", err)
			if townTerrace and type(plan.area) == "table" then
				table.insert(stampZones, {
					name = spec.name or "Town",
					kind = "town",
					center = { (plan.area.x0 + plan.area.x1) / 2, (plan.area.z0 + plan.area.z1) / 2 },
					size = { plan.area.x1 - plan.area.x0, plan.area.z1 - plan.area.z0 },
					margin = townTerrace.margin or townTerrace.blend or 16,
					blend = townTerrace.blend,
					skirts = townTerrace.skirts,
					retaining = townTerrace.retaining,
				})
			end
			for _, made in Town.steps(plan, townSpec) do
				local madeKind, madeSpec = next(made)
				-- (the town's landmark house carries the town's own word for it: "landmark": { "stream": ... })
				if madeSpec.landmark == true and type(spec.landmark) == "table" and spec.landmark.stream ~= nil then
					madeSpec.stream = spec.landmark.stream
				end
				if madeKind == "building" and townTerrace then
					madeSpec.terrace = spec.terrace
				end
				table.insert(expanded, made)
				table.insert(stepPaths, `{here}.{madeSpec.name or "?"}`)
			end
			if #plan.lots > 0 then
				local rec = Town.record(spec.name or "Town", plan)
				if styleDims then
					rec.style = styleDims.name
				end
				table.insert(towns, rec)
			end
		elseif kind == "trails" then
			-- TRAILS WORN BY WALKERS (kit/lib/worldtrails.luau): walkers go between the places, each the easiest way,
			-- trodden ground easier still; the web they wear is handed on as "path" steps, one a run
			local here = `build[{i}].trails`
			local wrong = Trails.problems(spec)
			for _, p in wrong do
				err(here, p)
			end
			if #wrong == 0 and (type(spec.mat) ~= "string" or palette[spec.mat] == nil) then
				err(here, 'trails: "mat" is the palette entry the trails are made of')
				wrong = { "mat" }
			end
			if #wrong == 0 then
				local onLand = #groundOps > 0
				-- (water is kept off by half the widest trail and 2 studs, as a routed road keeps off it)
				local off = (spec.width or 4) / 2 + 2
				if spec.parts == false and not onLand then
					err(
						here,
						'trails: "parts": false leaves only the trail worn into the land, and this world has no land'
					)
				elseif spec.parts == false and spec.worn == nil then
					err(
						here,
						'trails: "parts": false with no "worn" would make nothing: say the terrain material the trails wear ("worn": "Ground")'
					)
				end
				local grown, why = Trails.grow(spec, function(x: number, z: number): number?
					if not onLand then
						return 0
					end
					return groundAt(x, z)
				end, function(x: number, z: number): boolean
					for _, wop in waterOps do
						if
							math.abs(x - wop.center[1]) <= wop.size[1] / 2 + off
							and math.abs(z - wop.center[3]) <= wop.size[3] / 2 + off
							and (groundAt(x, z) or math.huge) < wop.center[2] + wop.size[2] / 2
						then
							return true
						end
					end
					return roleAt(x, z) == "river"
				end)
				if not grown then
					err(here, `trails: {why}`)
				else
					if #grown.lost > 0 then
						warn(
							here,
							`{#grown.lost} of {spec.walkers} walks found no way within a grade of {spec.grade} (the first: from place {grown.lost[1][1]} to place {grown.lost[1][2]}): those places may be joined by no trail`
						)
					end
					local name = spec.name or "Trails"
					local width = spec.width or 4
					for r, run in grown.runs do
						-- (the most trodden run is as wide as said; the least, half of it)
						local w = math.max(2, math.floor(width * (0.5 + 0.5 * run.feet / grown.most) * 2 + 0.5) / 2)
						table.insert(expanded, {
							path = {
								name = `{name}_{r}`,
								points = run.points,
								width = w,
								mat = spec.mat,
								worn = spec.worn,
								wornWidth = spec.wornWidth,
								thickness = spec.thickness,
								-- (on level ground two runs that meet at a fork do not lie in one plane: each a hair higher
								-- than the last; on land every run lies on the land)
								y = if onLand then nil else ((r - 1) % 7) * 0.07,
								parts = spec.parts,
								ground = if onLand then true else nil,
								route = if onLand then false else nil, -- (walked, not typed: the lock's word)
								curve = if spec.curve == nil then true else spec.curve,
								stream = spec.stream,
							},
						})
						table.insert(stepPaths, `{here}.{name}_{r}`)
					end
					table.insert(trailsGrown, {
						name = name,
						runs = #grown.runs,
						length = grown.length,
						walked = grown.walked,
						most = grown.most,
						walks = grown.walks,
						lost = #grown.lost,
					})
				end
			end
		elseif kind == "prefab" then
			local here = `build[{i}].prefab`
			if bp.prefabs == nil then
				err(here, 'a "prefab" step sets down a prefab of this blueprint\'s "prefabs", and it has none')
			elseif prefabsOk then
				local wrong = Prefab.placement(spec, bp.prefabs)
				for _, p in wrong do
					err(here, p)
				end
				if #wrong == 0 then
					placedCount[spec.name] = (placedCount[spec.name] or 0) + 1
					local as = spec.as or `{spec.name}_{placedCount[spec.name]}`
					if placedNames[as] then
						err(here, `two placements are called "{as}": say "as" on one of them`)
					end
					placedNames[as] = true
					local steps, why = Prefab.expand(spec, bp.prefabs, here, as)
					if not steps then
						err(here, why or "the prefab could not be set down")
					elseif #expanded + #steps > Prefab.MOST * 2 then
						err(here, `the blueprint's prefabs come to more than {Prefab.MOST * 2} steps in all`)
					else
						for _, made in steps do
							table.insert(expanded, made.step)
							table.insert(stepPaths, made.path)
							stepPlaces[#expanded] = made
						end
						table.insert(
							prefabsPlaced,
							{ prefab = spec.name, name = as, steps = #steps, at = spec.at, turn = spec.turn or 0 }
						)
					end
				end
			end
		else
			table.insert(expanded, step)
			table.insert(stepPaths, `build[{i}]`)
		end
	end
	-- JUNCTIONS (LIMITATIONS_FIXES_V4 5.1, E8 - kit/lib/worldjunction.luau): where "ground": true roads meet - a lane's
	-- end on another road (a T), ends at one spot (a Y) - a pad in the land's plane and every road cut at its rim,
	-- its roll eased into the pad's. Found on the roads' lines as laid (curved, never routed, turned or placed);
	-- "junction": false keeps a road out; the worlds laid before (World.ROAD_V3_BEFORE) say "junction": true to join
	local junctionsOf: { [number]: { Junction.Node } } = {}
	local junctionPlanes: { [Junction.Node]: { number } | false } = {}
	local junctionLaid: { [Junction.Node]: boolean } = {}
	do
		local before = World.ROAD_V3_BEFORE[tostring(bp.name)] == true
		local roads: { Junction.Road } = {}
		for i, step in expanded do
			local kind, spec = next(step)
			if
				kind == "path"
				and type(spec) == "table"
				and spec.ground == true
				and spec.parts ~= false
				and spec.route == nil
				and spec.turn == nil
				and stepPlaces[i] == nil
				and (if spec.junction == nil then not before else spec.junction == true)
				and type(spec.points) == "table"
				and #spec.points >= 2
			then
				local ok = true
				for _, pt in spec.points do
					if type(pt) ~= "table" or type(pt[1]) ~= "number" or type(pt[2]) ~= "number" then
						ok = false
					end
				end
				if ok then
					local pts = spec.points
					if
						spec.curve ~= nil
						and spec.curve ~= false
						and (spec.curve == true or type(spec.curve) == "table")
					then
						pts = Curve.through(pts, if type(spec.curve) == "table" then spec.curve else {})
					end
					table.insert(roads, { id = i, points = pts, width = spec.width or 8 })
				end
			end
		end
		if #roads > 1 then
			local _, byRoad = Junction.find(roads)
			junctionsOf = byRoad
		end
	end
	local ctx: any = {
		bp = bp,
		opts = opts,
		palette = palette,
		parts = parts,
		groups = groups,
		quoined = quoined,
		paints = paints,
		roadLines = roadLines,
		groundOps = groundOps,
		waterOps = waterOps,
		bedsOf = bedsOf,
		bedsLaid = bedsLaid,
		bedChars = bedChars,
		junctionsLaid = junctionsLaid,
		roomsFurnished = roomsFurnished,
		meshReg = meshReg,
		greybox = greybox,
		facadeSaid = facadeSaid,
		fits = fits,
		fogLaid = fogLaid,
		ecosystems = ecosystems,
		decalsLaid = decalsLaid,
		decalsWaiting = decalsWaiting,
		decalsAt = decalsAt,
		tileLayouts = tileLayouts,
		onMeshes = onMeshes,
		stampPads = stampPads,
		junctionsOf = junctionsOf,
		junctionPlanes = junctionPlanes,
		junctionLaid = junctionLaid,
		config = World,
		err = err,
		warn = warn,
		add = add,
		placeMesh = placeMesh,
		placeModule = placeModule,
		between = between,
		prism = prism,
		groundAt = groundAt,
		roleAt = roleAt,
		nearRoad = nearRoad,
		terrainSite = terrainSite,
		pointsOn = pointsOn,
		parseTerrace = parseTerrace,
		recordTerracePad = recordTerracePad,
		dressBegin = dressBegin,
		dressEnd = function()
			dressKey = nil
		end,
		getDressKey = function(): string?
			return dressKey
		end,
		getStepGround = function()
			return stepGround
		end,
		setStepGround = function(v: any)
			stepGround = v
		end,
		clearPlacing = function()
			placing = nil
		end,
		stepIndex = 0,
		stepTurn = nil,
		stepPlace = nil,
		curved = false,
		routedRoad = nil,
	}
	for i, step in expanded do
		local path = stepPaths[i]
		local kind, spec = next(step)
		if type(spec) ~= "table" then
			err(path, 'each step is { "<generator>": { ... } }')
			continue
		end
		if spec.density ~= nil and kind ~= "scatter" and kind ~= "forest" then
			-- (rocks or cover with a "density" were built by their count and the word dropped unsaid)
			err(
				path .. ".density",
				`"density" is a scatter's and a forest's word: a {kind} step places by its own count`
			)
			continue
		end
		finishTurn() -- (the step before this one)
		finishPlace()
		stepTurn = nil
		dressKey = nil
		finishLandmark()
		current = {}
		stepPlaced = stepPlaces[i] ~= nil
		if stepPlaced then
			placing = { moves = stepPlaces[i].moves, parts = current, firstFit = #fits + 1 }
		end
		-- ROUTE (the owner's method list: procedural road networks - a road across open land): "route": { "from",
		-- "to", "via"?, "grade", "cell"?, "reach"? } on a path that lies on the land ("ground": true) in place of
		-- typed "points": the road finds its own way over the compiled ground, never steeper than its grade, round
		-- the water and what the step keeps off ("avoid"). kit/lib/worldroute.luau. "route": false = typed by hand,
		-- meant (the build's lock asks a long road across the land to say which). A "curve" then rounds its corners.
		local routedRoad: any = nil
		if spec.route ~= nil and spec.route ~= false then
			local wrong = Route.problems(spec.route)
			for _, p in wrong do
				err(path .. ".route", p)
			end
			local routed = false
			local keepOff = true
			if spec.avoid ~= nil then
				-- (a circle typed wrongly is an error, never a crash of the whole build)
				if type(spec.avoid) ~= "table" then
					keepOff = false
				else
					for _, a in spec.avoid do
						if
							type(a) ~= "table"
							or type(a[1]) ~= "number"
							or type(a[2]) ~= "number"
							or type(a[3]) ~= "number"
						then
							keepOff = false
						end
					end
				end
			end
			if kind ~= "path" or spec.ground ~= true then
				err(path .. ".route", 'a "route" is for a path on the land: a "path" step with "ground": true')
			elseif not keepOff then
				err(path .. ".avoid", '"avoid" is a list of circles the road keeps off: [[x, z, radius], ...]')
			elseif type(spec.curve) ~= "boolean" and type(spec.curve) ~= "table" then
				-- (the build's lock asks a road of typed points whether its corners are rounded; a routed road has
				-- no typed points for it to read, so the word is asked here)
				err(
					path .. ".curve",
					'a routed road says "curve": true (its corners rounded) or "curve": false (the straight runs it found)'
				)
			elseif spec.points ~= nil then
				err(path .. ".points", 'a path with a "route" has no "points": the road finds them')
			elseif #groundOps == 0 then
				err(path .. ".route", "a route needs land to cross: the world has no ground or heightmap")
			elseif #wrong == 0 then
				local half = (spec.width or 8) / 2
				local found, why = Route.find(groundAt, spec.route, function(x: number, z: number): boolean
					for _, wop in waterOps do
						-- (water's box, where its surface lies over the land: the road keeps half its width off it)
						if
							math.abs(x - wop.center[1]) <= wop.size[1] / 2 + half
							and math.abs(z - wop.center[3]) <= wop.size[3] / 2 + half
							and (groundAt(x, z) or math.huge) < wop.center[2] + wop.size[2] / 2
						then
							return true
						end
					end
					-- (a river the terrain painter laid is water too: the road goes round it or finds no way -
					-- the kit builds no bridge by itself)
					if roleAt(x, z) == "river" then
						return true
					end
					for _, a in spec.avoid or {} do
						if (x - a[1]) ^ 2 + (z - a[2]) ^ 2 < (a[3] + half) ^ 2 then
							return true
						end
					end
					return false
				end)
				if found then
					spec = table.clone(spec) -- (never the blueprint's own table)
					local pts = {}
					for _, p in found.points do
						table.insert(pts, { p[1], p[3] })
					end
					spec.points = pts
					routed = true
					routedRoad = {
						name = spec.name or path,
						points = pts,
						length = found.length,
						climb = found.climb,
						fall = found.fall,
						steepest = found.steepest,
						grade = spec.route.grade,
					}
					table.insert(routes, routedRoad)
				else
					err(path .. ".route", why :: string)
				end
			end
			if not routed then
				continue -- (said above: nothing is built of a road that found no way)
			end
		end
		-- CURVE (2026-11-13; the owner's method list: spline-based roads, paths, fences and walls): "curve": true on a
		-- step that walks typed "points" makes the line through them smooth - the step is handed the curve's own
		-- points, many where two were typed ("curve": { "step": 12, "maxTurn": 6, "closed": true } to tune it or to
		-- close a ring). "curve": false says a hard corner is meant (the build's lock asks a new world to say which).
		local curved = false
		if World.CURVED[kind] and type(spec.points) == "table" then
			-- (a point typed wrongly is an error here: the generators below do arithmetic on what they are given)
			local ok = true
			for _, pt in spec.points do
				if type(pt) ~= "table" or type(pt[1]) ~= "number" or type(pt[2]) ~= "number" then
					ok = false
				end
			end
			if not ok then
				err(path .. ".points", "every point is [x, z]")
				continue
			end
		end
		if spec.curve ~= nil and spec.curve ~= false then
			if spec.curve ~= true and type(spec.curve) ~= "table" then
				err(path .. ".curve", '"curve" is true, false or { "step", "maxTurn", "closed" }')
			elseif not World.CURVED[kind] then
				err(
					path .. ".curve",
					`a "{kind}" step walks no line of points: "curve" is for path, row, palisade and a wall with "points"`
				)
			elseif type(spec.points) ~= "table" then
				err(path .. ".curve", '"curve" needs "points": [[x, z], ...] to pass through')
			else
				spec = table.clone(spec) -- (never the blueprint's own table)
				spec.points = Curve.through(spec.points, if type(spec.curve) == "table" then spec.curve else {})
				curved = true
			end
		end
		if routedRoad then
			-- the road as it is LAID (its corners rounded, if it says so), measured on the land every half stud:
			-- what it hands back is this, and a road steeper than it was asked to be says so
			local length, climb, fall, steepest = Route.measure(groundAt, spec.points)
			routedRoad.points = spec.points
			routedRoad.length, routedRoad.climb, routedRoad.fall, routedRoad.steepest = length, climb, fall, steepest
			if
				steepest > routedRoad.grade * 1.25
				and not (spec.ground == true and spec.bed ~= nil and spec.bed ~= false)
			then
				warn(
					path .. ".route",
					`this road is laid steeper than its grade: {math.floor(steepest * 100 + 0.5) / 100} at its steepest, {routedRoad.grade} asked for{if curved
						then ' (rounding its corners moved it off the way it found: say "curve": false, or a gentler grade)'
						else ' (the land is rougher than the road can read: say a smaller "cell", or a gentler grade)'}`
				)
			end
		end
		if spec.turn ~= nil then
			local about = spec.about
			local anchor = spec.center or spec.pos
			local ax: number?, az: number? = nil, nil
			if about ~= nil then -- (a point typed wrongly is an error, never quietly the step's own centre)
				-- (exactly two numbers: every other point of a blueprint is [x, y, z], and [0, 5, 0] read as x 0, z 5
				-- would turn the step round the wrong place without a word)
				if
					type(about) == "table"
					and #about == 2
					and type(about[1]) == "number"
					and type(about[2]) == "number"
				then
					ax, az = about[1], about[2]
				end
			elseif type(anchor) == "table" and type(anchor[1]) == "number" and type(anchor[3]) == "number" then
				ax, az = anchor[1], anchor[3]
			elseif
				type(spec.from) == "table"
				and type(spec.to) == "table"
				and type(spec.from[1]) == "number"
				and type(spec.from[2]) == "number"
				and type(spec.to[1]) == "number"
				and type(spec.to[2]) == "number"
			then
				ax, az = (spec.from[1] + spec.to[1]) / 2, (spec.from[2] + spec.to[2]) / 2
			end
			if type(spec.turn) ~= "number" or spec.turn ~= spec.turn or math.abs(spec.turn) == math.huge then
				err(path .. ".turn", `"turn" is a number of degrees (got {tostring(spec.turn)})`)
			elseif not World.TURNABLE[kind] then
				err(
					path .. ".turn",
					`a "{kind}" step is not turned by "turn": type it where and how it stands (turned are: part, fit, wall, floor, stairs, ring, grid, room, breakable, building, mesh, ruin, tower, bridge, arch, city, crosswalk, ziggurat)`
				)
			elseif spec.ground == true then
				err(
					path .. ".turn",
					'"turn" and "ground": true together are not followed yet: a turned step stands at its typed height'
				)
			elseif about ~= nil and ax == nil then
				err(path .. ".about", '"about" is the point a step turns round: [x, z] (two numbers, no height)')
			elseif ax == nil or az == nil then
				err(path .. ".turn", '"turn" needs a point to turn round: the step\'s center / pos, or "about": [x, z]')
			elseif spec.turn % 360 ~= 0 then
				turning = { deg = spec.turn, x = ax, z = az, parts = current, firstFit = #fits + 1 }
				stepTurn = turning
			end
		end
		if
			spec.landmark == true
			or (
				spec.landmark ~= false
				and (
					(kind == "tree" and (spec.height or 0) >= 150)
					or (kind == "tower" and (spec.height or 0) >= 60)
					or (kind == "building" and (spec.floors or 0) >= 3)
					or kind == "peak"
				)
			)
		then
			pending = spec.name or kind
		end
		stepGround = nil
		local perItem = kind == "scatter"
			or kind == "cover"
			or kind == "path"
			or kind == "rocks"
			or kind == "cliffs"
			or kind == "story"
			or kind == "palisade"
			or kind == "city"
			or kind == "crosswalk"
			or kind == "row"
		if spec.ground == true and not perItem then
			-- one lift for the whole structure (a building stays level), taken at its anchor
			local a = spec.center or spec.pos or spec.start
			local ax, az
			if type(a) == "table" and #a >= 3 then
				ax, az = a[1], a[3]
			elseif type(spec.from) == "table" then
				ax, az = spec.from[1], spec.from[2]
			end
			local h = if ax then groundAt(ax, az) else nil
			if h == nil then
				err(
					path .. ".ground",
					'"ground": true but no terrain ground under this step (add a ground / heightmap op)'
				)
			else
				local structural = kind ~= "tree" and kind ~= "grace"
				stepGround = { dy = h, sink = spec.sink or (if structural then 4 else 0) }
			end
		end
		ctx.stepIndex = i
		ctx.stepTurn = stepTurn
		ctx.stepPlace = stepPlaces[i]
		ctx.curved = curved
		ctx.routedRoad = routedRoad
		local handled = StepsArch.handle(ctx, kind, path, spec)
		if handled == nil then
			handled = StepsNature.handle(ctx, kind, path, spec)
		end
		if handled == nil then
			handled = StepsLayout.handle(ctx, kind, path, spec)
		end
		if handled == false then
			continue
		elseif handled ~= true then
			if kind == "part" then
				add(path, spec, spec.size or {}, spec.pos or { 0, 0, 0 })
				if type(spec.fit) == "string" then
					table.insert(
						fits,
						{ kind = spec.fit, name = spec.name, size = spec.size, pos = spec.pos, path = path }
					)
				end
			elseif kind == "dungeon" then
				-- ROOMS AND CORRIDORS BY RULE (kit/lib/worlddungeon.luau): rooms set down in the area, joined into one
				-- tree by corridors, a few more ways for loops; floor under every room and corridor cell, a wall on every
				-- edge between floor and not-floor
				local wrong = Dungeon.problems(spec)
				for _, p in wrong do
					err(path, p)
				end
				if #wrong == 0 and (type(spec.mat) ~= "string" or type(spec.floor) ~= "string") then
					err(path, 'a dungeon needs "mat" (its walls) and "floor" (palette entries)')
					wrong = { "mat" }
				end
				if #wrong == 0 then
					local plan = Dungeon.plan(spec)
					local measure = Dungeon.measure(plan)
					local reached, cut = Dungeon.reach(plan)
					if #plan.rooms < 2 then
						err(
							path,
							`the area holds {#plan.rooms} room(s) of that size: a dungeon is two or more - make the area larger or the rooms smaller`
						)
					elseif reached < #plan.rooms or cut > 0 then
						-- (never seen: the rooms are joined by construction - said if a change ever breaks it)
						err(
							path,
							`{#plan.rooms - reached} room(s) and {cut} floor cell(s) cannot be reached from the first room`
						)
					else
						if #plan.rooms < plan.asked then
							warn(
								path,
								`dungeon placed {#plan.rooms}/{plan.asked} rooms — make the area larger, the rooms smaller or ask for fewer`
							)
						end
						local c = spec.center
						local h = spec.height or Dungeon.DEFAULTS.height
						local t = spec.thickness or Dungeon.DEFAULTS.thickness
						layCells(add, path, plan, c, h, t, spec, "DungeonFloor")
						local places = {}
						for k, r in plan.rooms do
							local x0, z0, x1, z1 = Dungeon.studs(plan, c, r[1], r[2], r[3], r[4])
							table.insert(
								places,
								{ center = { (x0 + x1) / 2, c[2], (z0 + z1) / 2 }, size = { x1 - x0, z1 - z0 } }
							)
							if spec.roof then -- (a room under a roof claims its ceiling for the rig's sheet)
								table.insert(fits, {
									kind = "ceiling",
									name = `{spec.name or "dungeon"} room {k}`,
									size = { x1 - x0, h, z1 - z0 },
									pos = { (x0 + x1) / 2, c[2] + h / 2, (z0 + z1) / 2 },
									path = path,
								})
							end
						end
						if spec.start == true then
							local part = add(
								path,
								{ name = "Spawn", mat = spec.floor },
								{ 6, 1, 6 },
								{ places[1].center[1], c[2] + 0.5, places[1].center[3] }
							)
							if part then
								part.class = "SpawnLocation"
								part.spawn = true
							end
						end
						table.insert(
							dungeons,
							{ name = spec.name or path, rooms = places, links = plan.links, measure = measure }
						)
					end
				end
			elseif kind == "cave" then
				-- A CAVE GROWN BY A CELLULAR AUTOMATON (kit/lib/worldcave.luau): rock and open cells by chance, settled by
				-- the neighbours' rule, then mended into one piece of floor no narrower than 8 studs; floor under every
				-- open cell, a wall on every edge of it
				local wrong = Cave.problems(spec)
				for _, p in wrong do
					err(path, p)
				end
				if #wrong == 0 and (type(spec.mat) ~= "string" or type(spec.floor) ~= "string") then
					err(path, 'a cave needs "mat" (its walls) and "floor" (palette entries)')
					wrong = { "mat" }
				end
				if #wrong == 0 then
					local plan = Cave.plan(spec)
					local reached, cut = Dungeon.reach(plan)
					local bodies, thin = Cave.wide(plan)
					if plan.share < Cave.LEAST then
						err(
							path,
							`the cave closed up: {math.floor(plan.share * 100 + 0.5)}% of the area is floor (under {Cave.LEAST * 100}%) - a lower "fill" (it is {spec.fill or Cave.DEFAULTS.fill}) or another seed`
						)
					elseif reached ~= 1 or cut > 0 or bodies ~= 1 or thin > 0 or Cave.pinches(plan) > 0 then
						-- (never seen: the floor is one piece a body 8 studs wide slides through, by construction - said if
						-- a change ever breaks it)
						err(
							path,
							`the cave's floor is not one piece a body 8 studs wide gets through ({cut} cell(s) cut off, {bodies} group(s), {thin} thin cell(s), {Cave.pinches(
								plan
							)} corner(s) touching)`
						)
					else
						local c = spec.center
						local h = spec.height or Cave.DEFAULTS.height
						local t = spec.thickness or Cave.DEFAULTS.thickness
						layCells(add, path, plan, c, h, t, spec, "CaveFloor")
						local function place(cell: { number }): { number }
							local x0, z0, x1, z1 = Dungeon.studs(plan, c, cell[1], cell[2], cell[1], cell[2])
							return { (x0 + x1) / 2, c[2], (z0 + z1) / 2 }
						end
						-- the widest chamber: the largest square of floor; the start is its middle (8 studs or more
						-- across: the spawn's pad lies wholly on it)
						local low = place({ 1, 1 })
						local start = {
							low[1] - plan.cell / 2 + plan.start[1] * plan.cell,
							c[2],
							low[3] - plan.cell / 2 + plan.start[2] * plan.cell,
						}
						local side = plan.side * plan.cell
						if spec.roof then -- (under a roof the widest chamber claims its ceiling for the rig's sheet)
							table.insert(fits, {
								kind = "ceiling",
								name = `{spec.name or "cave"} chamber`,
								size = { side, h, side },
								pos = { start[1], c[2] + h / 2, start[3] },
								path = path,
							})
						end
						if spec.start == true then
							local part = add(
								path,
								{ name = "Spawn", mat = spec.floor },
								{ 6, 1, 6 },
								{ start[1], c[2] + 0.5, start[3] }
							)
							if part then
								part.class = "SpawnLocation"
								part.spawn = true
							end
						end
						table.insert(caves, {
							name = spec.name or path,
							start = start,
							far = place(plan.far),
							measure = {
								floor = plan.cells * plan.cell * plan.cell,
								share = plan.share,
								chamber = side,
								walk = plan.walk * plan.cell,
								closed = plan.closed,
								pockets = plan.pockets,
								opened = plan.opened,
							},
						})
					end
				end
			else
				err(
					path,
					`unknown generator "{tostring(kind)}" (part | fit | town | mesh | wall | floor | stairs | ring | grid | scatter | room | dungeon | cave | tiles | cover | path | breakable | building | tree | forest | ruin | tower | bridge | grace | horizon | rocks | cliffs | story | arch | palisade | peak | city | crosswalk | row | ziggurat | falls | spawn | decal | prefab | trails | fog)`
				)
			end
		end
		table.insert(groups, {
			-- (a placed prefab's step carries its placement's name: Market_1.Stall_2.Counter)
			name = (if stepPlaces[i] then stepPlaces[i].prefix .. "." else "")
				.. (spec.name or (kind:sub(1, 1):upper() .. kind:sub(2))),
			parts = current,
			stream = spec.stream,
		})
	end
	finishTurn() -- (the last step's: before any gate below reads where a part stands)
	finishPlace()
	-- QUOINS ON A BUTTED CORNER: a corner that stands against another building's wall (a row of houses meeting at a
	-- court's corner) is no free corner - its quoins would wedge into the half-stud between the two.
	-- Read where every part finally stands (a turned or placed step has moved them).
	if #quoined > 0 then
		local walls: { Part } = {}
		for _, p in parts do
			if p.name == "Wall" then
				table.insert(walls, p)
			end
		end
		local function box(p: Part): ({ number }, { number })
			local lo, hi = {}, {}
			for a = 1, 3 do
				local e = 0
				for b = 1, 3 do
					e += math.abs(p.rot[a][b]) * p.size[b] / 2
				end
				lo[a], hi[a] = p.pos[a] - e, p.pos[a] + e
			end
			return lo, hi
		end
		local gone: { [Part]: boolean } = {}
		for _, q in quoined do
			local p, R, m = q.part, q.part.rot, q.c
			local wx = p.pos[1] - (R[1][1] * m[1] + R[1][2] * m[2] + R[1][3] * m[3])
			local wz = p.pos[3] - (R[3][1] * m[1] + R[3][2] * m[2] + R[3][3] * m[3])
			local y0, y1 = p.pos[2] - p.size[2] / 2, p.pos[2] + p.size[2] / 2
			for _, w in walls do
				local owner = if w.attributes then w.attributes.KitBlockout else nil
				if owner == nil or owner ~= q.owner then
					local lo, hi = box(w)
					-- (in the wall's own frame: a turned wall's axis-aligned box is far bigger than it - a fresh review)
					local dx, dz = wx - w.pos[1], wz - w.pos[3]
					local ax = math.abs(w.rot[1][1] * dx + w.rot[3][1] * dz)
					local az = math.abs(w.rot[1][3] * dx + w.rot[3][3] * dz)
					if
						ax <= w.size[1] / 2 + World.QUOIN_BUTT
						and az <= w.size[3] / 2 + World.QUOIN_BUTT
						and lo[2] < y1 - 0.5
						and hi[2] > y0 + 0.5
					then
						gone[p] = true
						break
					end
				end
			end
		end
		if next(gone) then
			local function keep(list: { Part }) -- (in place: other tables may hold this list)
				local n = 0
				for i = 1, #list do
					local p = list[i]
					if not gone[p] then
						n += 1
						list[n] = p
					end
				end
				for i = #list, n + 1, -1 do
					list[i] = nil
				end
			end
			keep(parts)
			for _, g in groups do
				keep(g.parts)
			end
		end
	end
	-- (the blueprint's top says only "fog": false - the haze alone, meant; low fog is a step in "build")
	if bp.fog ~= nil and bp.fog ~= false then
		err(
			"fog",
			'at the top of a blueprint "fog" is only false (the haze alone, meant): low fog is a step in "build": { "fog": { "over": "low", "below": <height>, "mat": "<palette>" } }'
		)
	end
	-- SNOW AND DUST ON WHAT IS BUILT (kit/lib/worldcover.luau): laid when every part stands where it will stand
	local coverRecord: any = nil
	if bp.cover ~= nil then
		local wrong = Cover.problems(bp.cover)
		for _, problem in wrong do
			err("cover", problem)
		end
		if #wrong == 0 and bp.cover ~= false then
			local slabs, rec = Cover.lay(parts, bp.cover, groundAt)
			coverRecord = rec
			-- (each slab goes with the part it lies on: the same Model, the same streaming)
			local groupOf: { [any]: any } = {}
			for _, g in groups do
				for _, q in g.parts do
					groupOf[q] = g
				end
			end
			for _, slab in slabs do
				local owner = parts[slab.owner]
				table.insert(parts, slab)
				local g = owner and groupOf[owner]
				if g then
					table.insert(g.parts, slab)
				else
					table.insert(groups, { name = "Cover", parts = { slab }, stream = nil })
				end
			end
			if rec.capped then
				warn("cover", `more than {Cover.MOST} faces take snow or dust: the rest are left bare`)
			end
		end
	end

	for _, name in scanOrder do
		local o = scanOff[name]
		local span = if o.hi - o.lo < 0.05
			then string.format("%.1f", o.lo)
			else string.format("%.1f to %.1f", o.lo, o.hi)
		warn(
			o.path,
			`the scanned "{name}" is {string.format("%.1f", o.r.size[2])} studs tall (a real {o.r.scan.metres} m along its {o.r.scan.axis}) but is set {span} tall {if o.n
					== 1
				then "here"
				else `in {o.n} places (the first here)`}: a scanned thing keeps its real size (give a size near it, or place it with a mesh step)`
		)
	end

	local missing = {}
	for n in meshesNoId do
		table.insert(missing, n)
	end
	if #missing > 0 then
		table.sort(missing)
		warn(
			"meshes",
			`{#missing} world mesh(es) not uploaded yet ({table.concat(missing, ", ")}): Roblox shows nothing for them until lune run kit upload`
		)
	end
	local trimsMissing = {}
	for n in trimsNoId do
		table.insert(trimsMissing, n)
	end
	if #trimsMissing > 0 then
		table.sort(trimsMissing)
		warn(
			"meshes",
			`{#trimsMissing} trim map(s) not uploaded yet ({table.concat(trimsMissing, ", ")}): the modules on them wear their palette colour, no SurfaceAppearance, until lune run kit upload`
		)
	end

	-- ---------------------------------------------------------------- gates
	if #parts > BUDGET_MAX then
		err(
			"parts",
			`{#parts} parts — over the {BUDGET_MAX} budget; merge pieces or use meshes{if coverRecord
				then ` ({coverRecord.snow + coverRecord.dust} of them slabs of snow and dust: "cover")`
				else ""}`
		)
	elseif #parts > BUDGET_WARN then
		warn("parts", `{#parts} parts — heavy for mobile (> {BUDGET_WARN})`)
	end
	local spawns = 0
	for _, p in parts do
		if p.pos[2] - p.size[2] / 2 < KILL_PLANE then
			err(p.name, `below the kill plane (y {p.pos[2]}) — Roblox destroys it`)
		end
		if p.spawn then
			spawns += 1
		end
	end
	if spawns == 0 then
		warn("spawn", "no spawn step — players will spawn at the default location")
	end
	-- spawns buried: a point 3 studs above the pad must not be inside any other solid part
	local function inside(pt: { number }, q: Part): boolean
		local d = { pt[1] - q.pos[1], pt[2] - q.pos[2], pt[3] - q.pos[3] }
		-- into the part's local frame: R^T * d
		local r = q.rot
		local lx = r[1][1] * d[1] + r[2][1] * d[2] + r[3][1] * d[3]
		local ly = r[1][2] * d[1] + r[2][2] * d[2] + r[3][2] * d[3]
		local lz = r[1][3] * d[1] + r[2][3] * d[2] + r[3][3] * d[3]
		return math.abs(lx) < q.size[1] / 2 and math.abs(ly) < q.size[2] / 2 and math.abs(lz) < q.size[3] / 2
	end
	for _, s in parts do
		if s.spawn then
			local probe = { s.pos[1], s.pos[2] + 3, s.pos[3] }
			for _, q in parts do
				if q ~= s and q.collide and inside(probe, q) then
					err(
						s.name,
						`spawn at ({s.pos[1]}, {s.pos[3]}) is buried inside "{q.name}" — move it into open space`
					)
					break
				end
			end
		end
	end
	-- z-fighting: axis-aligned faces on the same plane, facing the same way, overlapping in area
	local buckets: { [string]: { any } } = {}
	for idx, p in parts do
		if not p.axisAligned or p.class ~= "Part" or (p.shape and p.shape ~= "Block") or p.transparency >= 1 then
			continue
		end
		for axis = 1, 3 do
			for _, sign in { -1, 1 } do
				local plane = p.pos[axis] + sign * p.size[axis] / 2
				local u, v = axis % 3 + 1, (axis + 1) % 3 + 1
				local key = `{axis}:{sign}:{math.floor(plane * 1000 + 0.5)}`
				buckets[key] = buckets[key] or {}
				table.insert(buckets[key], {
					idx = idx,
					u0 = p.pos[u] - p.size[u] / 2,
					u1 = p.pos[u] + p.size[u] / 2,
					v0 = p.pos[v] - p.size[v] / 2,
					v1 = p.pos[v] + p.size[v] / 2,
				})
			end
		end
	end
	-- A face pressed against an opposite-facing surface on the same plane (e.g. two bottoms resting on the
	-- ground) is never visible, so it can't flicker: skip overlaps fully covered by such a surface.
	local function hidden(key: string, u0: number, u1: number, v0: number, v1: number): boolean
		local axis, sign, plane = string.match(key, "^(%d):(%-?%d):(%-?%d+)$")
		local opposite = buckets[`{axis}:{-tonumber(sign) :: number}:{plane}`]
		for _, o in opposite or {} do
			if o.u0 <= u0 + 0.01 and o.u1 >= u1 - 0.01 and o.v0 <= v0 + 0.01 and o.v1 >= v1 - 0.01 then
				return true
			end
		end
		return false
	end
	local zfight, reported = 0, {}
	for key, list in buckets do
		for a = 1, #list do
			for b = a + 1, #list do
				local A, B = list[a], list[b]
				local ou = math.min(A.u1, B.u1) - math.max(A.u0, B.u0)
				local ov = math.min(A.v1, B.v1) - math.max(A.v0, B.v0)
				if
					ou > 0.01
					and ov > 0.01
					and not hidden(
						key,
						math.max(A.u0, B.u0),
						math.min(A.u1, B.u1),
						math.max(A.v0, B.v0),
						math.min(A.v1, B.v1)
					)
				then
					zfight += 1
					local pa, pb = parts[A.idx], parts[B.idx]
					local pairKey = A.idx .. "/" .. B.idx
					if not reported[pairKey] and zfight <= 5 then
						reported[pairKey] = true
						warn(
							pa.name,
							`z-fighting with "{pb.name}" near ({math.floor(pa.pos[1])}, {math.floor(pa.pos[2])}, {math.floor(
								pa.pos[3]
							)}) — offset one face by 0.01+ or merge them`
						)
					end
				end
			end
		end
	end
	if zfight > 5 then
		warn("parts", `{zfight} coplanar overlapping faces in total (flicker in game)`)
	end
	-- Shadow-casting light selection and density budgeting (kit/core/world/lights_budget.luau)
	local shadowPlan =
		LightsBudget.applyAndCheck(bp, parts, err, warn, World.SHADOW_REACH, World.SHADOW_WARN, World.SHADOW_MAX)

	-- ---------------------------------------------------------------- Rojo model
	local children, streamExtra = RojoEmitter.emitGroups(groups, parts, bp, groundAt, err, warn)
	-- lighting + terrain: validated here, applied at runtime by the kit's Environment script
	local env, envIssues = Environment.compile(bp)
	if env and next(bedsOf) ~= nil then
		-- (the land the game writes carries its beds: the ground ops in the order they were read above)
		local gi = 0
		for _, op in env.terrain or {} do
			if op.kind == "ground" then
				gi += 1
				if bedsOf[gi] then
					op.spec = table.clone(op.spec) -- (never the blueprint's own table)
					op.spec.beds = bedsOf[gi]
				end
			end
		end
	end
	for _, issue in envIssues do
		table.insert(issues, issue)
	end
	if env then
		RojoEmitter.emitTerrainModules(env, children, World.MODULE_CHARS)
	end
	finishLandmark() -- (the last step's)
	-- GROUND CONTACT (AAA gap W5; "contact": { material?: "Ground", max?: 600 }): nothing meets the grass with a clean
	-- seam - a ragged skirt of worn ground is painted under every colliding part and solid mesh whose foot touches the
	-- land (floors, stairs, spawns and backdrops skipped), several jittered 4-stud patches round the footprint
	local contact: any = nil
	if type(bp.contact) == "table" and #groundOps > 0 then
		local cmat = bp.contact.material or "Ground"
		local budget = bp.contact.max or 600
		local rndc = lcg(bp.contact.seed or 11)
		-- snapped to the terrain's 4-stud grid and deduplicated: one flat list of integers (x, y, z, x, y, z ...),
		-- small enough for the environment attribute (2911 raw points were 190k characters)
		local seen: { [string]: boolean } = {}
		local flat: { number } = {}
		local function cell(x: number, y: number, z: number)
			local cx, cz = math.floor(x / 4) * 4 + 2, math.floor(z / 4) * 4 + 2
			local key = `{cx},{cz}`
			if not seen[key] then
				seen[key] = true
				table.insert(flat, cx)
				table.insert(flat, math.floor(y + 0.5))
				table.insert(flat, cz)
			end
		end
		local skip = { Slab = true, Stair = true, Spawn = true, Floor = true, Rug = true }
		for _, p in parts do
			if budget <= 0 then
				break
			end
			local solid = (p.collide and not p.mesh) or p.meshCollide == true
			if solid and not p.backdrop and not skip[p.name] then
				local ex = math.abs(p.rot[1][1]) * p.size[1] / 2 + math.abs(p.rot[1][3]) * p.size[3] / 2
				local ez = math.abs(p.rot[3][1]) * p.size[1] / 2 + math.abs(p.rot[3][3]) * p.size[3] / 2
				local ey = math.abs(p.rot[2][1]) * p.size[1] / 2
					+ math.abs(p.rot[2][2]) * p.size[2] / 2
					+ math.abs(p.rot[2][3]) * p.size[3] / 2
				local gy = groundAt(p.pos[1], p.pos[3])
				if gy and math.min(ex, ez) >= 1 and p.pos[2] - ey <= gy + 1.5 then
					cell(p.pos[1], gy, p.pos[3])
					local ring = math.clamp(math.floor((ex + ez) / 3), 3, 8)
					for i = 1, ring do
						local a = (i / ring) * 2 * math.pi + rndc() * 0.6
						local rx, rz = (ex + 1.5 + rndc() * 2.5) * math.cos(a), (ez + 1.5 + rndc() * 2.5) * math.sin(a)
						local px, pz = p.pos[1] + rx, p.pos[3] + rz
						cell(px, groundAt(px, pz) or gy, pz)
					end
					budget -= 1
				end
			end
		end
		if #flat > 0 then
			contact = { material = cmat, cells = flat }
		end
	end
	local weatherSpec: any = nil
	if bp.weather ~= nil and bp.weather ~= false then
		if bp.ambient ~= nil then
			err(
				"weather",
				`a world says "ambient" (one weather for ever) or a "weather" cycle, not both: put the {tostring(
					bp.ambient
				)} in the cycle as a stage, or say "weather": false`
			)
		else
			local spec, problems = Weather.read(bp.weather)
			for _, p in problems do
				err("weather", p)
			end
			weatherSpec = spec
		end
	end
	if env then
		if contact then
			env.contact = contact -- ground contact: the runtime wears these 4-stud cells after the trails
		end
		if #paints > 0 then
			env.paint = paints -- worn trails: the runtime wears them into the terrain after it is filled
		end
		if bp.ambient ~= nil then
			if not AMBIENTS[bp.ambient] then
				err(
					"ambient",
					`ambient is "snow" | "rain" | "ash" | "leaves" | "embers" | "sand" (got "{tostring(bp.ambient)}")`
				)
			else
				env.ambient = bp.ambient -- weather around the player (kit client Ambient script; the web viewer)
			end
		end
		-- WEATHER THAT CHANGES: "weather": { "cycle": [ { "ambient", "minutes", "fog"?, "dim"? } .. ], "change": <s> }
		-- (src/kit/WeatherRules.luau reads it; every client plays it off the server's clock). false = one weather
		-- for ever, meant. A world says "ambient" (one weather) or a cycle, not both.
		if weatherSpec then
			env.weather = weatherSpec
		end
		if bp.decoration ~= nil then
			env.decoration = bp.decoration == true -- Roblox's animated grass on Grass terrain
		end
	elseif weatherSpec then
		-- (a world with no lighting, day, wind or terrain carries no environment: its weather would be dropped unsaid)
		err("weather", `a "weather" cycle rides in the world's environment: give the world its "lighting" too`)
	end
	-- terrain MaterialVariants (kit world materials -> kit upload): one per material this world's terrain paints with,
	-- once its three maps are uploaded. They ride into MaterialService (src/materials: Rojo writes the maps, which a
	-- game script cannot); the runtime overrides each base material with its variant (SetBaseMaterialOverride)
	local materialsModel = RojoEmitter.emitTerrainMaterials(env, mapIds, warn)
	local model: { [string]: any } = { ClassName = "Model", Children = if #children > 0 then children else nil }
	if env then
		model.Properties = {
			Attributes = { Attributes = { KitEnvironment = { String = serde.encode("json", env) } } },
		}
	end
	return model,
		parts,
		issues,
		{
			paints = paints,
			materials = materialsModel,
			landmarks = landmarks,
			fits = fits,
			towns = towns,
			routes = routes,
			ecosystems = ecosystems,
			tiles = tileLayouts,
			decals = decalsLaid,
			prefabs = prefabsPlaced,
			trails = trailsGrown,
			fog = fogLaid,
			cover = coverRecord,
			beds = bedsLaid,
			junctions = junctionsLaid,
			rooms = roomsFurnished,
			shadows = shadowPlan,
			bedsOf = bedsOf,
			onMeshes = onMeshes,
			dungeons = dungeons,
			caves = caves,
			streaming = streamExtra,
			stampSpec = if #stampPads > 0 or #stampZones > 0
				then { pads = stampPads, roads = {}, zones = stampZones }
				else nil,
			hlod = hlodConfig,
		}
end

World.sampleHeight = TerrainField.sampleHeight
World.audioPass = TerrainField.audioPass
World.roleAt = TerrainField.roleAt
World.groundHeight = TerrainField.groundHeight

function World.terrainField(bp: any, step: number?, bedsOf: { [number]: { any } }?): any
	return TerrainField.terrainField(bp, step, bedsOf, World.compile)
end

World.scratchModel = RojoEmitter.scratchModel
World.scratchProject = RojoEmitter.scratchProject
World.scratchName = RojoEmitter.scratchName

return World
