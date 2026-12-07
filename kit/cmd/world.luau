-- world.luau — thin router for the world pipeline's sub-commands (`kit world <sub> ...`); `kit world` itself
-- (compile every blueprint into src/world + the top-down map + build) stays in content.luau and delegates
-- sub-commands here. Sub-commands are split into focused domain modules:
--   world_terrain.luau — terrain heightmaps, rivers, DEM, aerial imagery, SDF stamps/tiles
--   world_look.luau    — Blender station looks, Studio captures, web/shots/gallery/demo, lighting, skies, frames
--   world_assets.luau  — procedural meshes, imports, photogrammetry scans, materials, decals, facades, towns, arch, dress, HLOD
--   world_audit.luau   — playability check, nav/perf audit, world bible, refs, lessons, plan, direction
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local Config = require("../lib/config")
local Environment = require("../lib/environment")
local Run = require("../lib/run")
local World = require("../lib/world")
local WorldAssets = require("./world_assets")
local WorldAudit = require("./world_audit")
local WorldLook = require("./world_look")
local WorldProps3D = require("./world_props3d")
local WorldTerrain = require("./world_terrain")

local WorldCmd = {}

export type Sub = { usage: string, about: string, run: ({ string }) -> number }

-- Station render resolution (1920 x 1080), max automatic per-build looks, and max automatic per-build town plans.
WorldCmd.LOOK_RES = "1920x1080"
WorldCmd.BUILD_LOOKS = 2
WorldCmd.TOWN_LOOKS = 4

local SUBS: { [string]: Sub } = {}
WorldCmd.SUBS = SUBS

function WorldCmd.buildFlatPayload(bp: any, path: string, parts: { any }, extras: any): any
	local flat = {}
	for _, p in parts do
		table.insert(flat, {
			name = p.name,
			size = p.size,
			pos = p.pos,
			rot = p.rot,
			color = p.color,
			transparency = p.transparency,
			shape = p.shape,
			spawn = p.spawn,
			class = p.class,
			collide = p.collide,
			material = p.material,
			backdrop = p.backdrop,
			mesh = p.mesh,
			meshCollide = p.meshCollide,
			children = p.children,
		})
	end
	return {
		name = bp.name,
		blueprint = path, -- (kit world check reads the blueprint's own design: worldcheck design_lint)
		parts = flat,
		terrain = World.terrainField(World.inSeason(bp), nil, extras and extras.bedsOf),
		season = if type(bp.season) == "string" then bp.season else nil, -- (the season this build is of)
		-- (the compiled lighting: kit world look lights its eye-level renders with it)
		lighting = (Environment.compile(World.inSeason(bp)) or {}).lighting,
		terrainColors = World.inSeason(bp).terrainColors,
		scans = bp.scans, -- (the viewer's per-world scan choice: { "<Material>": "<ambientCG id>" })
		paints = extras and extras.paints,
		landmarks = extras and extras.landmarks, -- (landmark guidance: kit world check)
		fits = extras and extras.fits, -- (the scale claims: kit world check holds them to the rig's sheet)
		-- (each "town" step's plan: streets, blocks, lots, the street graph's measures - kit world town draws it)
		towns = extras and extras.towns,
		scale = bp.scale, -- the sheet's name ("r6"): set, every claim must fit
		ambient = World.inSeason(bp).ambient,
		water = bp.water,
		objectives = bp.objectives,
		-- plain-word labels on the eye-level renders (kit world look: "labels": [{ "at": [x, y, z], "text" }])
		labels = bp.labels,
		-- named camera views kit world look also renders ("views": [{ "name", "at": [x, y, z], "target": [x, y, z] }])
		views = bp.views,
		zones = bp.zones,
		player = bp.player,
		checks = bp.checks,
	}
end

-- a blueprint by name (assets/worlds/<Name>.json) or by path -> build/worlds/<name>.json (flat parts + terrain +
-- objectives + zones + player + checks). Never writes src/world: checking is not building.
-- opts (optional): World.compile's (greybox = true: kit world greybox), and suffix: written as <name><suffix>.json
function WorldCmd.flatten(target: string, opts: any?): (Run.Step, string?)
	local path = if fs.isFile(target) then target else `{Config.path("worlds")}/{target}.json`
	if not fs.isFile(path) then
		return Run.step("world flatten", false, `no blueprint {path}`, {
			next_action = `create it: lune run kit new world {target}`,
		}),
			nil
	end
	local ok, bp = pcall(serde.decode, "json" :: any, fs.readFile(path))
	if not ok then
		return Run.step("world flatten", false, `{path}: invalid JSON`, { next_action = `fix the JSON in {path}` }), nil
	end
	local _, parts, issues, extras = World.compile(bp, opts)
	for _, issue in issues do
		if issue.severity == "error" then
			return Run.step("world flatten", false, `{issue.path}: {issue.message}`, {
				next_action = `fix {path}: {issue.path}: {issue.message}`,
			}),
				nil
		end
	end
	local payload = WorldCmd.buildFlatPayload(bp, path, parts, extras)
	Config.ensureDir(Config.build("worlds"))
	local out = Config.build("worlds")
		.. `/{bp.name}{if opts and type(opts.suffix) == "string" then opts.suffix else ""}.json`
	fs.writeFile(out, serde.encode("json", payload))
	-- (a decal that is not uploaded is left out of the built world: said here too, where warnings are not printed)
	local waiting = 0
	for _, d in (type(extras) == "table" and extras.decals) or {} do
		waiting += d.waiting
	end
	local left = if waiting > 0 then `; {waiting} decal(s) LEFT OUT: not uploaded` else ""
	return Run.step("world flatten", true, out, { summary = `{bp.name}: {#payload.parts} part(s){left}` }), out
end

local function runPythonSub(
	verb: string,
	scriptPath: string,
	args: { string },
	usage: string,
	needFlatten: boolean
): number
	if #args == 0 then
		return Run.report(`world-{verb}`, {}, Run.CODES.USAGE, `world {verb}: missing target`, usage)
	end
	local steps = {}
	local pyArgs = { scriptPath }
	if needFlatten then
		local flat, out = WorldCmd.flatten(args[1])
		table.insert(steps, flat)
		if not out then
			local r = flat.result or {}
			return Run.report(
				`world-{verb}`,
				steps,
				Run.CODES.CONTENT,
				`world {verb}: {flat.tail}`,
				r.next_action or "fix the blueprint"
			)
		end
		table.insert(pyArgs, out :: string)
		for i = 2, #args do
			table.insert(pyArgs, args[i])
		end
	else
		for _, a in args do
			table.insert(pyArgs, a)
		end
	end
	local step = Run.content(`world {verb}`, Run.tool("python"), pyArgs)
	table.insert(steps, step)
	local r = step.result or {}
	return Run.report(
		`world-{verb}`,
		steps,
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`world {verb}: {r.summary or step.tail}`,
		r.next_action or "done"
	)
end

function WorldCmd.has(word: string?): boolean
	return word ~= nil and SUBS[word] ~= nil
end

function WorldCmd.run(args: { string }): number
	local sub = SUBS[args[1]]
	return sub.run({ table.unpack(args, 2) })
end

function WorldCmd.add(name: string, sub: Sub)
	SUBS[name] = sub
end

local ctx = {
	WorldCmd = WorldCmd,
	flatten = WorldCmd.flatten,
	runPythonSub = runPythonSub,
	add = WorldCmd.add,
}

WorldTerrain.register(ctx)
WorldAssets.register(ctx)
WorldProps3D.register(ctx)
WorldAudit.register(ctx)
WorldLook.register(ctx)

return WorldCmd
