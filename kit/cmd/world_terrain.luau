-- world_terrain.luau — terrain, elevation, imagery, river drainage, and SDF stamp/tile sub-commands.
local fs = require("@lune/fs")

local Config = require("../lib/config")
local Run = require("../lib/run")

local WorldTerrain = {}

local function terrainCmd(args: { string }): number
	local name = args[1]
	if not name or string.sub(name, 1, 2) == "--" then
		return Run.report(
			"world-terrain",
			{},
			Run.CODES.USAGE,
			"world terrain: which world?",
			"lune run kit world terrain <Name> [--size 512 --seed 3 --relief 60 --erosion 60000 --from <image> --flat x,z,r --stamp kind,x,z,radius,height --climate wind=270,rain=0.6]"
		)
	end
	local out = `{Config.path("terrain")}/{name}.hm.json`
	local pass = table.pack(table.unpack(args, 2))
	for i = 1, pass.n - 1 do -- (file flags are written as the game sees them: relative to games/<Name>/)
		if pass[i] == "--design" or pass[i] == "--from" or pass[i] == "--imagery" then
			pass[i + 1] = Config.resolve(pass[i + 1])
		end
	end
	local step =
		Run.content("world terrain", Run.tool("python"), { "kit/world/terrain.py", out, table.unpack(pass, 1, pass.n) })
	local r = step.result or {}
	return Run.report(
		"world-terrain",
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`world terrain: {r.summary or "crashed"}`,
		r.next_action or "read the error above"
	)
end

-- water in the carved valleys: the heightmap's biggest drainage painted as the "river" role (-> Water)
local function riversCmd(args: { string }): number
	local name = args[1]
	if not name or string.sub(name, 1, 2) == "--" then
		return Run.report(
			"world-rivers",
			{},
			Run.CODES.USAGE,
			"world rivers: which world?",
			"lune run kit world rivers <Name> [--share 0.012] [--wide 0.0025]"
		)
	end
	local hm = `{Config.path("terrain")}/{name}.hm.json`
	if not fs.isFile(hm) then
		return Run.report(
			"world-rivers",
			{},
			Run.CODES.USAGE,
			`world rivers: no heightmap {hm}`,
			`make the terrain first: lune run kit world terrain {name}`
		)
	end
	local wantRibbons = table.find(args, "--ribbons") ~= nil
	local passOn = {}
	for i = 2, #args do
		if args[i] ~= "--ribbons" then
			table.insert(passOn, args[i])
		end
	end
	local step = Run.content("world rivers", Run.tool("python"), { "kit/world/rivers.py", hm, table.unpack(passOn) })
	if step.ok and wantRibbons then
		-- the rivers as RIBBON meshes that drain into the land's --sink basins (kit/world/ribbons.py): a
		-- river through a closed hollow no sink drains fails here
		local rstep = Run.content("world ribbons", Run.tool("python"), { "kit/world/ribbons.py", hm })
		local rr = rstep.result or {}
		return Run.report(
			"world-rivers",
			{ step, rstep },
			if rstep.ok then Run.CODES.PASS else Run.CODES.CONTENT,
			`world rivers: {(step.result or {}).summary or "painted"}; ribbons: {rr.summary or "crashed"}`,
			rr.next_action or "read the error above"
		)
	end
	local r = step.result or {}
	return Run.report(
		"world-rivers",
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`world rivers: {r.summary or "crashed"}`,
		r.next_action or "read the error above"
	)
end

-- REAL land: a bounding box of USGS 3DEP elevation (public domain) -> <terrain>/<Name>.dem.tif + .json;
-- a design then says "dem": { "file": "<Name>.dem.tif", "vexag": 1, "blur": 1 } (kit/world/dem.py)
local function demCmd(args: { string }): number
	local name = args[1]
	if not name or string.sub(name, 1, 2) == "--" then
		return Run.report(
			"world-dem",
			{},
			Run.CODES.USAGE,
			"world dem: which name?",
			"lune run kit world dem <Name> --bbox lon0,lat0,lon1,lat1 [--size 512]"
		)
	end
	local out = `{Config.path("terrain")}/{name}.dem.tif`
	Config.ensureDir(Config.path("terrain"))
	local step = Run.content(
		"world dem",
		Run.tool("python"),
		{ "kit/world/dem.py", "fetch", "--out", out, table.unpack(args, 2) }
	)
	local r = step.result or {}
	return Run.report(
		"world-dem",
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`world dem: {r.summary or "crashed"}`,
		r.next_action or "read the error above"
	)
end

-- REAL GROUND COVER: an aerial picture of a box (USDA NAIP through the USGS National Map, public domain)
-- -> <terrain>/<Name>.img.png + its sidecar; kit world terrain <Name> ... --imagery reads it as the painter's roles
local function imageryCmd(args: { string }): number
	local name = args[1]
	if not name or string.sub(name, 1, 2) == "--" then
		return Run.report(
			"world-imagery",
			{},
			Run.CODES.USAGE,
			"world imagery: which name?",
			"lune run kit world imagery <Name> --bbox lon0,lat0,lon1,lat1 [--size 512]  (the same box as its kit world dem)"
		)
	end
	local out = `{Config.path("terrain")}/{name}.img.png`
	Config.ensureDir(Config.path("terrain"))
	local step = Run.content(
		"world imagery",
		Run.tool("python"),
		{ "kit/world/imagery.py", "fetch", "--out", out, table.unpack(args, 2) }
	)
	local r = step.result or {}
	return Run.report(
		"world-imagery",
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`world imagery: {r.summary or "crashed"}`,
		r.next_action or "read the error above"
	)
end

function WorldTerrain.register(ctx: any)
	ctx.add("terrain", {
		usage = "world terrain <Name> [--size --seed --relief --erosion --thermal --from <image> --flat x,z,r --stamp kind,x,z,radius,height[,turn][,worked] --climate wind=..,rain=..]",
		about = 'a heightmap: fractal noise or a picture (a DEM, a painted sketch) + thermal + hydraulic erosion -> assets/worlds/terrain/<Name>.hm.json + a shaded relief to look at; use it as a "heightmap" terrain op',
		run = terrainCmd,
	})
	ctx.add("rivers", {
		usage = "world rivers <Name> [--share 0.012] [--wide 0.0025] [--ribbons]",
		about = 'WATER in the valleys the rivers carved: D8 drainage over the heightmap; the cells where the most water gathers are painted as the "river" role (Water), the biggest widened, specks dropped -> the heightmap + a river map (run it once after kit world terrain)',
		run = riversCmd,
	})
	ctx.add("dem", {
		usage = "world dem <Name> --bbox lon0,lat0,lon1,lat1 [--size 512]",
		about = 'REAL land: USGS 3DEP elevation (public domain) for a box -> assets/worlds/terrain/<Name>.dem.tif; a terrain design\'s "dem" uses it as its base (slopes true, refined by the rivers / erosion / painter)',
		run = demCmd,
	})
	ctx.add("imagery", {
		usage = "world imagery <Name> --bbox lon0,lat0,lon1,lat1 [--size 512]",
		about = "REAL ground cover: a USDA NAIP aerial picture (public domain) of a box -> assets/worlds/terrain/<Name>.img.png, read as the painter's roles (green = meadow, dark green = lush, grey = rock, brown = dirt ...); kit world terrain <Name> --design <its dem design> --imagery <file> paints the real land by it. A read of colour, not a land-cover map",
		run = imageryCmd,
	})
	ctx.add("stamp", {
		usage = "world stamp <stamp|mask|tile> ...",
		about = "SDF building pads, foundation skirts, retaining walls, roadbeds, erosion protection masks, and seamless tiled heightmaps via kit/world/terrain_stamp.py",
		run = function(args: { string }): number
			return ctx.runPythonSub(
				"stamp",
				"kit/world/terrain_stamp.py",
				args,
				"lune run kit world stamp <stamp|mask|tile> ...",
				false
			)
		end,
	})
end

return WorldTerrain
