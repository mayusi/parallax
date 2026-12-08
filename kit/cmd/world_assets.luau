-- world_assets.luau — world meshes, glTF imports, photogrammetry scans, PBR materials, decals, surface scatter,
-- facade kits, town plans/kits, modular architecture, interior dressing, and HLOD baking.
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local Config = require("../lib/config")
local Facade = require("../lib/worldfacade")
local Run = require("../lib/run")
local Town = require("../lib/worldtown")

local WorldAssets = {}

-- A DECAL'S PICTURE (kit/world/decals.py): a leak, a stain, a crack, moss or soot made by rule, its border clear
-- -> build/decals/<Name>.png + <Name>.decal.json; a world's "decal" step lays it (kit/lib/worlddecal.luau)
local function decalCmd(args: { string }): number
	local USE =
		"lune run kit world decal <Name> --kind leak|stain|crack|moss|soot [--seed n] [--size 256|512|1024] [--tint r,g,b]"
	local name = args[1]
	if not name or not string.match(name, "^[%w_]+$") then
		return Run.report(
			"world-decal",
			{},
			Run.CODES.USAGE,
			"world decal: which decal? (its name: letters, digits, _)",
			USE
		)
	end
	local out = Config.build("decals")
	Config.ensureDir(out)
	local run: { string } = { "kit/world/decals.py", "make", out, "--name", name }
	for i = 2, #args do
		if args[i] == "--name" then -- (the decal's name is the first word: a second one would make another decal)
			return Run.report(
				"world-decal",
				{},
				Run.CODES.USAGE,
				"world decal: the decal's name is the first word, not --name",
				USE
			)
		end
		table.insert(run, args[i])
	end
	local step = Run.content(`decal {name}`, Run.tool("python"), run)
	local r = step.result or {}
	return Run.report(
		"world-decal",
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`world decal: {r.summary or "crashed"}`,
		if step.ok
			then `LOOK at {out}/{name}.png; lay it in a world with a "decal" build step ("name": "{name}", "at", "size", "facing") - it is in a game only once it is uploaded`
			else (r.next_action or "read the error above")
	)
end

-- POINTS OVER A MESH'S SURFACE, by Geometry Nodes (kit/world/gnscatter_blender.py): the mesh kit world meshes made
-- -> build/worldmeshes/<mesh>.on.<name>.json; a mesh step sets things down on them ("on": { "points": "<name>" })
local function scatterOnCmd(args: { string }): number
	local USE =
		"lune run kit world scatter-on <mesh> --as <name> --gap <studs> [--facing up|side|down|any] [--steep 0.5] [--seed 1] [--most 400]"
	local mesh = args[1]
	if not mesh or string.sub(mesh, 1, 2) == "--" then
		return Run.report("world-scatter-on", {}, Run.CODES.USAGE, "world scatter-on: which mesh?", USE)
	end
	local name: string? = nil
	local pass: { string } = {}
	local i = 2
	while i <= #args do
		if args[i] == "--as" then
			name = args[i + 1]
			i += 2
		else
			table.insert(pass, args[i])
			i += 1
		end
	end
	if not string.match(mesh, "^[%w_%-]+$") then
		return Run.report(
			"world-scatter-on",
			{},
			Run.CODES.USAGE,
			`world scatter-on: "{mesh}" is no mesh's name (letters, digits, _ and -; no path)`,
			USE
		)
	end
	if not name or not string.match(name, "^[%w_]+$") then
		return Run.report(
			"world-scatter-on",
			{},
			Run.CODES.USAGE,
			"world scatter-on: --as <name> says what the points are called (letters, digits, _)",
			USE
		)
	end
	local out = Config.build("worldmeshes")
	local source = `{out}/{mesh}.mesh.json`
	if not fs.isFile(source) then
		return Run.report(
			"world-scatter-on",
			{},
			Run.CODES.USAGE,
			`world scatter-on: no world mesh "{mesh}" in {out}`,
			"make it first: lune run kit world meshes"
		)
	end
	local target = `{out}/{mesh}.on.{name}.json`
	local run: { string } = {
		"-b",
		"--factory-startup",
		"--python-exit-code",
		"2",
		"-P",
		"kit/world/gnscatter_blender.py",
		"--",
		source,
		target,
	}
	for _, word in pass do
		table.insert(run, word)
	end
	local step = Run.content(`scatter-on {mesh}`, Run.tool("blender"), run)
	return Run.report(
		"world-scatter-on",
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		if step.ok
			then `world scatter-on: points "{name}" on {mesh} -> {target}`
			else `world scatter-on: no points made on {mesh}`,
		if step.ok
			then `name them in the mesh's step: "on": \{ "points": "{name}", "part": \{ "size": [1, 0.4, 1], "mat": "<palette>" } }`
			else "read the step's last line above"
	)
end

-- every recipe in assets/worlds/meshes/*.json -> build/worldmeshes/ (one Blender process per asset: re-initialising
-- the renderer in one process crashed the GPU driver here)
local function meshesCmd(args: { string }): number
	local dir = Config.path("worlds") .. "/meshes"
	if not fs.isDir(dir) then
		return Run.report(
			"world-meshes",
			{},
			Run.CODES.USAGE,
			`world meshes: no recipes in {dir}`,
			`write {dir}/<set>.json: [\{ "name": "oak_a", "kind": "tree", ... \}] (kinds: kit/world/meshes_blender.py)`
		)
	end
	-- [<name>] = that one recipe; --set <file name without .json> = that recipe list only (a town's kit of houses:
	-- kit world town <Name> --kit writes town_<Name>.json)
	local only: string?, set: string? = nil, nil
	do
		local k = 1
		while k <= #args do
			if args[k] == "--set" then
				local value = args[k + 1]
				if not value or string.sub(value, 1, 2) == "--" then
					-- (with no name every list would be built: a town's 30 meshes asked for, the whole folder made)
					return Run.report(
						"world-meshes",
						{},
						Run.CODES.USAGE,
						"world meshes: --set needs a recipe list's name",
						`lune run kit world meshes --set <list> (a file {dir}/<list>.json)`
					)
				end
				set = value
				k += 2
			else
				if string.sub(args[k], 1, 2) ~= "--" then
					only = only or args[k]
				end
				k += 1
			end
		end
	end
	local out = Config.build("worldmeshes")
	Config.ensureDir(out)
	local steps, made = {}, 0
	for _, f in fs.readDir(dir) do
		if string.sub(f, -5) == ".json" and (not set or f == set .. ".json") then
			local ok, recipes = pcall(serde.decode, "json" :: any, fs.readFile(`{dir}/{f}`))
			if not ok or type(recipes) ~= "table" then
				table.insert(steps, Run.step(`recipes {f}`, false, "not a JSON list of recipes", {}))
				continue
			end
			for _, r in recipes do
				if only and r.name ~= only then
					continue
				end
				local step = Run.content(`mesh {r.name}`, Run.tool("blender"), {
					"-b",
					"--factory-startup",
					"--python-exit-code",
					"2",
					"-P",
					"kit/world/meshes_blender.py",
					"--",
					`{dir}/{f}`,
					out,
					"--only",
					r.name,
					-- (the world meshes already uploaded: a tree among them is not asked how its wood grows)
					"--ids",
					Config.path("ids"),
				})
				table.insert(steps, step)
				if step.ok then
					made += 1
				end
			end
		end
	end
	if set and #steps == 0 then
		-- (a list that is not there, or holds no recipe of that name, is not "0 made, all well")
		return Run.report(
			"world-meshes",
			{},
			Run.CODES.USAGE,
			`world meshes: no recipe to make in {dir}/{set}.json{if only then ` named "{only}"` else ""}`,
			`the lists are {dir}/*.json; a town's is written by: lune run kit world town <Name> --kit`
		)
	end
	local failed = #steps - made
	return Run.report(
		"world-meshes",
		steps,
		if failed == 0 then Run.CODES.PASS else Run.CODES.CONTENT,
		`world meshes: {made} made{if failed > 0 then `, {failed} failed` else ""} -> {out}`,
		if failed == 0
			then `LOOK at {out}/<name>.preview.png; then lune run kit upload (meshes + atlases) and lune run kit world (placeholders get their ids)`
			else "read the failing step above"
	)
end

-- a REAL thing photographed -> a world mesh at its real size (the 3D lane's photogrammetry route, kit/tools/photoscan.py,
-- read from the main checkout when this one has none)
local function scanCmd(args: { string }): number
	local name = args[1]
	if not name or string.sub(name, 1, 2) == "--" then
		return Run.report(
			"world-scan",
			{},
			Run.CODES.USAGE,
			"world scan: which name?",
			"lune run kit world scan <Name> --from <photos folder> --size <metres> [--axis height|length|width] [--quality low|medium|high]"
		)
	end
	local argv = { "kit/world/scan_world.py", table.unpack(args) }
	-- (the folders from the kit's config: the active game's build when one is active - where the compiler and kit upload
	-- read world meshes)
	for _, extra in
		{
			"--meshes",
			Config.build("worldmeshes"),
			"--scans",
			Config.build("worldscans"),
			"--work",
			`{Config.build("scan")}/{name}`,
		}
	do
		table.insert(argv, extra)
	end
	local step = Run.content("world scan", Run.tool("python"), argv)
	local r = step.result or {}
	return Run.report(
		"world-scan",
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`world {r.summary or "scan: crashed"}`,
		r.next_action or "read the error above"
	)
end

-- the scans as Roblox MaterialVariant maps: build/terrainmaps/<scan>__<color|normal|roughness>.png + terrainmaps.json
-- (kit upload -> ids.terrainmaps; kit world then writes the variants into MaterialService)
local function materialsCmd(args: { string }): number
	local step = Run.content(
		"world materials",
		Run.tool("python"),
		{ "kit/world/terrainmaps.py", Config.build("terrainmaps"), table.unpack(args, 1) }
	)
	local r = step.result or {}
	return Run.report(
		"world-materials",
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`world materials: {r.summary or "crashed"}`,
		r.next_action or "read the error above"
	)
end

-- vetted downloaded models (glTF: Poly Haven scans, Quaternius, ...) -> world meshes: every list in
-- <worlds>/imports/<set>.json (kit/world/import_blender.py: split sets, decimate to fit, real PNG textures)
local function importCmd(args: { string }): number
	local dir = Config.path("worlds") .. "/imports"
	if not fs.isDir(dir) then
		return Run.report(
			"world-import",
			{},
			Run.CODES.USAGE,
			`world import: no lists in {dir}`,
			`write {dir}/<set>.json: [\{ "name": "ph_boulder", "file": "<vetted>.gltf", "maxTris": 20000 \}]`
		)
	end
	local only = args[1]
	local out = Config.build("worldmeshes")
	Config.ensureDir(out)
	local steps, made = {}, 0
	for _, f in fs.readDir(dir) do
		if string.sub(f, -5) == ".json" and (not only or f == only .. ".json") then
			local step = Run.content(`import {f}`, Run.tool("blender"), {
				"-b",
				"--factory-startup",
				"--python-exit-code",
				"2",
				"-P",
				"kit/world/import_blender.py",
				"--",
				`{dir}/{f}`,
				out,
			})
			table.insert(steps, step)
			if step.ok then
				made += 1
			end
		end
	end
	local failed = #steps - made
	return Run.report(
		"world-import",
		steps,
		if failed == 0 and made > 0 then Run.CODES.PASS else Run.CODES.CONTENT,
		`world import: {made} list(s) imported{if failed > 0 then `, {failed} failed` else ""} -> {out}`,
		if failed == 0
			then 'use the names in forest / tree / scatter "meshes"; then lune run kit upload and lune run kit world'
			else "read the failing step above"
	)
end

-- kit world town <Name> --kit [--out <file.json>]: the KIT OF HOUSES a skinned town needs - one mesh recipe per
-- house type (kit world meshes kind "gothic_house"), cut for exactly the building the plan makes of that type, so
-- the compiler's skin check passes for every house. Read from the blueprint itself (a skinned town does not compile
-- until its meshes exist). Writes <worlds>/meshes/town_<World>.json; a town is changed in its blueprint, never there.
function WorldAssets.townKit(target: string, outPath: string?, meshesDir: string?): (Run.Step, string?)
	local path = if fs.isFile(target) then target else `{Config.path("worlds")}/{target}.json`
	if not fs.isFile(path) then
		return Run.step("world town kit", false, `no blueprint {path}`, {
			next_action = `create it: lune run kit new world {target}`,
		}),
			nil
	end
	local ok, bp = pcall(serde.decode, "json" :: any, fs.readFile(path))
	if not ok or type(bp) ~= "table" or type(bp.build) ~= "table" then
		return Run.step("world town kit", false, `{path}: not a blueprint`, { next_action = `fix the JSON in {path}` }),
			nil
	end
	local function refuse(message: string): (Run.Step, string?)
		return Run.step("world town kit", false, message, {
			status = "fail",
			summary = message,
			next_action = `fix {path}: {message}`,
		}),
			nil
	end
	if type(bp.name) ~= "string" or bp.name == "" then
		return refuse(`{path}: the blueprint has no "name" (the list is written as town_<name>.json)`)
	end
	local recipes: { any }, byName: { [string]: string } = {}, {}
	local towns, houses = 0, 0
	for i, step in bp.build do
		local kind, spec = next(step)
		if kind == "town" and type(spec) == "table" then
			local plan = Town.plan(spec)
			for _, issue in plan.issues do
				if issue.severity == "error" then
					return refuse(`build[{i}].town: {issue.message}`)
				end
			end
			local list, problem = Town.kit(plan, spec)
			if problem then
				return refuse(`build[{i}].town: {problem}`)
			end
			for _, r in list do
				local text = serde.encode("json", r)
				if byName[r.name] == nil then
					byName[r.name] = text
					table.insert(recipes, r)
				elseif byName[r.name] ~= text then
					-- (two towns, one prefix, the same type name for two different houses)
					return refuse(
						`build[{i}].town: the mesh "{r.name}" is already another town's, cut differently - give each town its own "skins" prefix`
					)
				end
			end
			towns += 1
			houses += #plan.lots
		end
	end
	if towns == 0 then
		return refuse(`{bp.name}: no "town" step in this world`)
	end
	local meshes = meshesDir or `{Config.path("worlds")}/meshes` -- (the lists kit world meshes reads)
	local own = `{meshes}/town_{bp.name}.json`
	local out = (string.gsub(outPath or own, "\\", "/"))
	-- every mesh lands in ONE registry by its name (build/worldmeshes/meshes.json): a name another world's list
	-- already cuts differently would be overwritten by whichever is made last
	if fs.isDir(meshes) then
		for _, f in fs.readDir(meshes) do
			local other = `{meshes}/{f}`
			if string.sub(f, -5) == ".json" and other ~= own and other ~= out then
				local okList, list = pcall(serde.decode, "json" :: any, fs.readFile(other))
				for _, r in if okList and type(list) == "table" then list else {} do
					if type(r) == "table" and byName[r.name] ~= nil and byName[r.name] ~= serde.encode("json", r) then
						return refuse(
							`the mesh "{r.name}" is already in {other}, cut differently - give this town another "skins" prefix`
						)
					end
				end
			end
		end
	end
	local dir = string.match(out, "^(.*)/[^/]+$")
	if dir then
		Config.ensureDir(dir)
	end
	fs.writeFile(out, serde.encode("json", recipes, true))
	local modules = 0
	for _, r in recipes do
		modules += if r.kind == "gothic_module" then 1 else 0
	end
	-- (a town with "facade": true needs modules, a handful for all its houses; one without, a mesh a house type)
	local what = if modules == #recipes
		then `{modules} facade module recipe(s)`
		elseif modules > 0 then `{#recipes - modules} house mesh and {modules} facade module recipe(s)`
		else `{#recipes} house mesh recipe(s)`
	local summary = `{bp.name}: {what} for {houses} house(s) in {towns} town(s) -> {out}`
	return Run.step("world town kit", true, out, {
		summary = summary,
		next_action = if out == own
			then `make them (about 7 s a mesh): lune run kit world meshes --set town_{bp.name}; then lune run kit world town {target} and lune run kit world look {target}`
			else `kit world meshes reads {meshes}/*.json only: copy {out} there as town_{bp.name}.json, then lune run kit world meshes --set town_{bp.name}`,
	}),
		out
end

-- kit world facade <Name> [--kit w3]: the FACADE MODULES a world's own "building" steps ask for - every building with
-- "facade": "<prefix>" (not a town's: kit world town --kit makes those), its storey heights, door and window gap read
-- from the buildings themselves (Facade.kit), so the compiler's Facade.problem passes for every house. One list a
-- prefix: <worlds>/meshes/<prefix>.json (then kit world meshes --set <prefix>). --kit w3: cut from the W3 modular
-- kit on its two shared trim sheets (kit/world/modkit_facade.py), a quoin a storey height with them.
function WorldAssets.facadeKit(target: string, kitName: string?, meshesDir: string?): Run.Step
	local path = if fs.isFile(target) then target else `{Config.path("worlds")}/{target}.json`
	local function refuse(message: string): Run.Step
		return Run.step("world facade", false, message, {
			status = "fail",
			summary = message,
			next_action = `fix {path}: {message}`,
		})
	end
	if not fs.isFile(path) then
		return refuse(`no blueprint {path}`)
	end
	if kitName ~= nil and not Facade.KITS[kitName] then
		return refuse(`no facade kit "{kitName}" (the kits: w3)`)
	end
	local ok, bp = pcall(serde.decode, "json" :: any, fs.readFile(path))
	if not ok or type(bp) ~= "table" or type(bp.build) ~= "table" then
		return refuse(`{path}: not a blueprint`)
	end
	-- the houses of each prefix: their storey heights; their door and window must be ONE size (one module a kind)
	local looks: { [string]: any } = {}
	local order: { string } = {}
	for i, step in bp.build do
		local b = if type(step) == "table" then step.building else nil
		if type(b) ~= "table" or type(b.facade) ~= "string" or b.facade == "" then
			continue
		end
		local fh = b.floorHeight or 14
		local win = b.windows or { width = 4, height = 8, sill = 3.5 } -- (the compiler's own defaults)
		local gap = { width = win.width or 4, height = (win.sill or 3.5) + (win.height or 5), sill = win.sill or 3.5 }
		local door = if type(b.door) == "table"
			then { width = b.door.width or 6, height = b.door.height or 8.5 }
			else { width = 6, height = 8.5 }
		local thick = (b.thickness or 1) + 0.2 -- (a module stands a hair proud of the wall it dresses, as a town's)
		local look = looks[b.facade]
		if not look then
			look = { prefix = b.facade, floorHeights = {}, thickness = thick, door = door, window = gap, kit = kitName }
			looks[b.facade] = look
			table.insert(order, b.facade)
		else
			-- (one prefix is one wall thickness too: a thicker house's invisible collision wall would stand proud of
			-- the stone it is dressed in - you would bump into nothing you can see)
			if math.abs(look.thickness - thick) > 0.05 then
				return refuse(
					`build[{i}].building "{b.name}": its wall thickness is {thick - 0.2}, another "{b.facade}" house's {look.thickness - 0.2} - one prefix is one kit: give it its own "facade" prefix`
				)
			end
			for _, pair in { { look.door, door, "door" }, { look.window, gap, "window" } } do
				for k, v in pair[2] do
					if math.abs(pair[1][k] - v) > 0.05 then
						return refuse(
							`build[{i}].building "{b.name}": its {pair[3]} {k} is {v}, another "{b.facade}" house's {pair[1][k]} - one prefix is one kit: give it its own "facade" prefix`
						)
					end
				end
			end
		end
		if not table.find(look.floorHeights, fh) then
			table.insert(look.floorHeights, fh)
		end
	end
	if #order == 0 then
		return refuse(`{bp.name or path}: no building wears a "facade"`)
	end
	local meshes = meshesDir or `{Config.path("worlds")}/meshes`
	Config.ensureDir(meshes)
	local written, count = {}, 0
	for _, prefix in order do
		local recipes = Facade.kit(looks[prefix])
		local own = `{meshes}/{prefix}.json`
		-- (one registry by name: a list elsewhere cutting one of these names differently would be overwritten)
		for _, f in fs.readDir(meshes) do
			local other = `{meshes}/{f}`
			if string.sub(f, -5) == ".json" and other ~= own then
				local okList, list = pcall(serde.decode, "json" :: any, fs.readFile(other))
				for _, r in if okList and type(list) == "table" then list else {} do
					for _, mine in recipes do
						if type(r) == "table" and r.name == mine.name then
							return refuse(
								`the mesh "{mine.name}" is already in {other} - give these houses another "facade" prefix`
							)
						end
					end
				end
			end
		end
		fs.writeFile(own, serde.encode("json", recipes, true))
		table.insert(written, prefix)
		count += #recipes
	end
	return Run.step("world facade", true, table.concat(written, ", "), {
		summary = `{bp.name or path}: {count} facade module recipe(s){if kitName then ` (kit {kitName})` else ""} for {#written} prefix(es) -> {meshes}/{table.concat(
			written,
			".json, "
		)}.json`,
		next_action = `make them: lune run kit world meshes --set {written[1]}; then lune run kit world and lune run kit world check {bp.name or target}`,
	})
end

local function facadeCmd(args: { string }): number
	local target = args[1]
	if not target or string.sub(target, 1, 2) == "--" then
		return Run.report(
			"world-facade",
			{},
			Run.CODES.USAGE,
			"world facade: which world?",
			"lune run kit world facade <Name> [--kit w3]"
		)
	end
	local at = table.find(args, "--kit")
	local kitName = if at then args[at + 1] else nil
	if at and (not kitName or string.sub(kitName, 1, 2) == "--") then
		return Run.report("world-facade", {}, Run.CODES.USAGE, "world facade: --kit needs a kit's name", "--kit w3")
	end
	local step = WorldAssets.facadeKit(target, kitName)
	local r = step.result or {}
	return Run.report(
		"world-facade",
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`world facade: {r.summary or step.tail}`,
		r.next_action or "read the error above"
	)
end

function WorldAssets.register(ctx: any)
	-- kit world town <Name|blueprint.json>: the plan of every "town" step from above (kit/world/townplan.py), one
	-- labelled page a town - what a session and the owner READ a layout by before anything is dressed
	local function town(target: string): ({ Run.Step }, number, string, string)
		local flat, out = ctx.flatten(target)
		if not out then
			return { flat },
				Run.CODES.CONTENT,
				`world town: {flat.tail}`,
				flat.result and flat.result.next_action or "fix the blueprint"
		end
		local step = Run.content(
			"world town",
			Run.tool("python"),
			{ "kit/world/townplan.py", out :: string, "--out", Config.build("worlds") .. "/town" }
		)
		local r = step.result or {}
		return { flat, step },
			if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
			`world town: {r.summary or "crashed"}`,
			r.next_action or "read the error above"
	end

	ctx.WorldCmd.town = town
	ctx.WorldCmd.townKit = WorldAssets.townKit
	ctx.WorldCmd.facadeKit = WorldAssets.facadeKit

	local function townCmd(args: { string }): number
		local target = args[1]
		if not target or string.sub(target, 1, 2) == "--" then
			return Run.report(
				"world-town",
				{},
				Run.CODES.USAGE,
				"world town: which world?",
				"lune run kit world town <Name> [--kit [--out <file.json>]]"
			)
		end
		if table.find(args, "--kit") then
			local at = table.find(args, "--out")
			local outPath: string? = nil
			if at then
				outPath = args[at + 1]
				if not outPath or string.sub(outPath, 1, 2) == "--" then
					return Run.report(
						"world-town",
						{},
						Run.CODES.USAGE,
						"world town: --out needs a file path",
						"lune run kit world town <Name> --kit [--out <file.json>]"
					)
				end
			end
			local step = WorldAssets.townKit(target, outPath)
			local r = step.result or {}
			return Run.report(
				"world-town",
				{ step },
				if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
				`world town: {r.summary or step.tail}`,
				r.next_action or "read the error above"
			)
		end
		local steps, code, summary, nextAction = town(target)
		return Run.report("world-town", steps, code, summary, nextAction)
	end

	ctx.add("town", {
		usage = "world town <Name|blueprint.json> [--kit [--out <file.json>]]",
		about = "the PLAN of a world's town steps from above (build/worlds/town/<World>_<Town>.png): a square entered at its corners, streets by name and width, every lot shaded by its storeys with its door, each gate's walk to the square in seconds, the landmark on the main gate's line of sight, T-junctions / crossings / dead ends, the layout's numbers and the kit of house types to make meshes for. Read it BEFORE dressing anything; the numbers are for reading, never a score. --kit writes the town's KIT OF HOUSES instead: one mesh recipe per house type (<worlds>/meshes/town_<World>.json; then kit world meshes --set town_<World>), each cut for exactly the house the plan makes, so a town with skins wears real meshes",
		run = townCmd,
	})
	ctx.add("facade", {
		usage = "world facade <Name|blueprint.json> [--kit w3]",
		about = 'the FACADE MODULES a world\'s own "building" steps wear ("facade": "<prefix>"): one recipe list a prefix (<worlds>/meshes/<prefix>.json), each module cut for exactly the storey height, door and window gap those houses have (kit/lib/worldfacade.luau Facade.kit). --kit w3 cuts them from the W3 modular kit on its two shared trim sheets (a SurfaceAppearance each; a quoin a storey height). Then kit world meshes --set <prefix>',
		run = facadeCmd,
	})
	ctx.add("materials", {
		usage = "world materials [--materials Grass,Rock,...]",
		about = "the scans (ambientCG 1K) as Roblox MaterialVariant maps (color / normal / roughness, 1024 PNG) -> build/terrainmaps; kit upload, then kit world writes the variants into MaterialService and the runtime overrides the painted materials with them",
		run = materialsCmd,
	})
	ctx.add("scan", {
		usage = "world scan <Name> --from <photos folder> --size <metres> [--axis height|length|width] [--quality low|medium|high]",
		about = "a REAL thing photographed all round (a rock, a statue, a well, a stump) -> a world mesh AT ITS REAL SIZE: the 3D lane's photogrammetry route (COLMAP: checked, levelled, metric, textured) makes it, the world's importer brings it in (decimated to a MeshPart's limit), its sizes in studs (0.28 m a stud) -> build/worldmeshes; a mesh / rocks / scatter step places it. --size is a size you know of the real thing: photos alone have none",
		run = scanCmd,
	})
	ctx.add("import", {
		usage = "world import [<set>]",
		about = "vetted downloaded glTF models (Poly Haven scans, Quaternius, ...) -> world meshes: sets split, scans decimated to a MeshPart's limit, textures as PNG",
		run = importCmd,
	})
	ctx.add("decal", {
		usage = "world decal <Name> --kind leak|stain|crack|moss|soot [--seed n] [--size 256|512|1024] [--tint r,g,b]",
		about = "A DECAL'S PICTURE made by rule (a leak under a ledge, a stain, a crack, moss, soot), its border clear so that no square shows -> build/decals/<Name>.png; a world's \"decal\" build step lays it on a wall or a floor (one where said, or many along a wall), and refuses one that lies on nothing. In a game only once uploaded (no blood: a tint that reads as blood is refused)",
		run = decalCmd,
	})
	ctx.add("scatter-on", {
		usage = "world scatter-on <mesh> --as <name> --gap <studs> [--facing up|side|down|any] [--steep 0.5] [--seed 1] [--most 400]",
		about = 'points over a world mesh\'s SURFACE by Geometry Nodes in Blender (Poisson disk: none closer than the gap; only the faces that face up, sideways or down) -> build/worldmeshes/<mesh>.on.<name>.json; a mesh step sets a part on each ("on": { "points": "<name>", "part": { "size", "mat" } }): moss on ledges, ivy on a wall',
		run = scatterOnCmd,
	})
	ctx.add("meshes", {
		usage = "world meshes [<name>] [--set <recipe list>]",
		about = 'a world\'s REAL meshes from recipes (assets/worlds/meshes/*.json): trees (branches + leaf cards + a bark / leaf atlas), rocks, cliffs, castle wall modules (modelled ashlar + a stone atlas, tiling), made in Blender -> build/worldmeshes (FBX for Roblox, arrays for the viewer, previews); forest / tree / scatter steps use them with "meshes" / "mesh"',
		run = meshesCmd,
	})
	ctx.add("arch", {
		usage = "world arch <list|build|trims|facade> [<style>] ...",
		about = "data-driven multi-style modular architecture and 2-sheet PBR trim compiler via kit/world/arch_kit.py",
		run = function(args: { string }): number
			return ctx.runPythonSub(
				"arch",
				"kit/world/arch_kit.py",
				args,
				"lune run kit world arch <list|build|trims|facade>",
				false
			)
		end,
	})
	ctx.add("dress", {
		usage = "world dress <spec.json> [--out out.json]",
		about = "semantic room furnishing and clustered street vignettes respecting R6/R15 clear footpaths via kit/world/interior_dresser.py",
		run = function(args: { string }): number
			return ctx.runPythonSub(
				"dress",
				"kit/world/interior_dresser.py",
				args,
				"lune run kit world dress <spec.json> [--out out.json]",
				false
			)
		end,
	})
	ctx.add("hlod", {
		usage = "world hlod <Name|blueprint.json> [--out DIR] [--cell 256] [--max-tris 2000]",
		about = "per-cell merged HLOD proxy MeshParts and shared skyline atlas baker via kit/world/hlod_baker.py",
		run = function(args: { string }): number
			return ctx.runPythonSub(
				"hlod",
				"kit/world/hlod_baker.py",
				args,
				"lune run kit world hlod <Name|blueprint.json> [--out DIR]",
				true
			)
		end,
	})
	ctx.add("rockpack", {
		usage = "world rockpack [--list] [--only rock_face_01,boulder_01] [--out DIR] [--max-tris 12000]",
		about = "import locally cached CC0 Poly Haven 3D photogrammetry rock/cliff scans with full PBR maps into build/worldmeshes via kit/world/polyhaven_pack.py",
		run = function(args: { string }): number
			return ctx.runPythonSub(
				"rockpack",
				"kit/world/polyhaven_pack.py",
				args,
				"lune run kit world rockpack [--list] [--only ...] [--out DIR]",
				false
			)
		end,
	})
	ctx.add("hero", {
		usage = 'world hero <Name> (--glb <file> | --image <png> | --prompt "<desc>") --height <studs> [--max-tris 16000] [--seed 7]',
		about = "build a full-PBR 3D hero world prop from a GLB, concept image, or local GPU FLUX.2+BiRefNet+TRELLIS.2 prompt into build/worldmeshes via kit/world/hero_gen.py",
		run = function(args: { string }): number
			return ctx.runPythonSub(
				"hero",
				"kit/world/hero_gen.py",
				args,
				'lune run kit world hero <Name> (--glb <file> | --image <png> | --prompt "<desc>") --height <studs>',
				false
			)
		end,
	})
	ctx.add("building", {
		usage = "world building build <spec.json> [--out build/worldmeshes] | world building roles",
		about = "compile a photoreal enterable multi-floor architectural building shell with punched apertures, 2K tiling PBR materials, recessed glazing, and walkable stairs via kit/world/building_shell.py",
		run = function(args: { string }): number
			return ctx.runPythonSub(
				"building",
				"kit/world/building_shell.py",
				args,
				"lune run kit world building build <spec.json> [--out build/worldmeshes]",
				false
			)
		end,
	})
	ctx.add("poi", {
		usage = "world poi compile <poi_spec.json> [--out out.json] | world poi validate <poi_spec.json>",
		about = "compile enterable building & area POI interactables (hinged/sliding doors, elevators, light switches, terminals, seats, area triggers) with R6/R15 clearance checks via kit/world/poi_builder.py",
		run = function(args: { string }): number
			return ctx.runPythonSub(
				"poi",
				"kit/world/poi_builder.py",
				args,
				"lune run kit world poi compile <poi_spec.json> [--out out.json]",
				false
			)
		end,
	})
	ctx.add("v4", {
		usage = "world v4 <status|fetch|build|critique|export-roblox> ...",
		about = "Blender-native World v4 environment pipeline: CC0 Poly Haven HDRIs/models/4K PBR, molded architecture, botanical foliage, multi-layer wet/weathered shaders, 3 style modes, Qwen3-VL visual critic, and Roblox Studio MeshPart+POI export via kit/world/v4/cli.py",
		run = function(args: { string }): number
			return ctx.runPythonSub(
				"v4",
				"kit/world/v4/cli.py",
				args,
				"lune run kit world v4 <status|fetch|build|critique|export-roblox>",
				false
			)
		end,
	})
end

return WorldAssets
