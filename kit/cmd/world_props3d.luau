-- world_props3d.luau — World-integrated full 3D model crafting pipeline (`kit world prop ...`).
-- Bridges the self-contained copied Parallax 3D engine under kit/world/prop3d/ (full rbx.Asset
-- CAD/sculpt/materials/wear/stamps/UVs/optimize/look_sheet + multi-engine synthesis, guided clean,
-- Instant Meshes/QuadriFlow pure-quad retopo + 4-map PBR bake, FLUX.2 sharpen, CoACD hulls, QA gates,
-- and world manifest audit) directly into build/worldmeshes/meshes.json without touching standalone 3D.
local Config = require("../lib/config")
local Run = require("../lib/run")

local WorldProps3D = {}

local VALID_SUBS: { [string]: boolean } = {
	new = true,
	build = true,
	optimize = true,
	look = true,
	publish = true,
	manifest = true,
	make = true,
	clean = true,
	retopo = true,
	sharpen = true,
	lookdev = true,
	check = true,
	cad = true,
}

local USAGE =
	"lune run kit world prop <new|build|optimize|look|publish|manifest|make|clean|retopo|sharpen|lookdev|check|cad> ..."

local function propCmd(args: { string }): number
	local sub = args[1]
	if not sub or not VALID_SUBS[sub] then
		return Run.report(
			"world-prop",
			{},
			Run.CODES.USAGE,
			`world prop: expected new|build|optimize|look|publish|manifest|make|clean|retopo|sharpen|lookdev|check|cad (got "{tostring(
				sub
			)}")`,
			USAGE
		)
	end

	-- Pass active game/project build directories automatically when --out / --work / --meshes are not explicitly given
	local hasOut, hasWork, hasMeshes = false, false, false
	for _, a in args do
		if a == "--out" then
			hasOut = true
		elseif a == "--work" then
			hasWork = true
		elseif a == "--meshes" then
			hasMeshes = true
		end
	end

	local pyArgs: { string } = { "kit/world/prop3d/pipeline.py" }
	for _, a in args do
		table.insert(pyArgs, a)
	end
	if sub == "make" or sub == "cad" or sub == "publish" then
		if not hasOut then
			table.insert(pyArgs, "--out")
			table.insert(pyArgs, Config.build("worldmeshes"))
		end
		if not hasWork then
			table.insert(pyArgs, "--work")
			table.insert(pyArgs, Config.build("worldprops"))
		end
	elseif sub == "build" or sub == "optimize" then
		if not hasWork then
			table.insert(pyArgs, "--work")
			table.insert(pyArgs, Config.build("worldprops"))
		end
	elseif sub == "look" then
		if not hasWork then
			table.insert(pyArgs, "--work")
			table.insert(pyArgs, Config.build("worldprops"))
		end
		if not hasMeshes then
			table.insert(pyArgs, "--meshes")
			table.insert(pyArgs, Config.build("worldmeshes"))
		end
	elseif (sub == "lookdev" or sub == "check" or sub == "manifest") and not hasMeshes then
		table.insert(pyArgs, "--meshes")
		table.insert(pyArgs, Config.build("worldmeshes"))
	end

	local step = Run.content(`world prop {sub}`, Run.tool("python"), pyArgs)
	local r = step.result or {}
	return Run.report(
		`world-prop-{sub}`,
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`world prop {sub}: {r.summary or step.tail}`,
		r.next_action or "done"
	)
end

function WorldProps3D.register(ctx: any)
	ctx.add("prop", {
		usage = "world prop <new|build|optimize|look|publish|manifest|make|clean|retopo|sharpen|lookdev|check|cad> ...",
		about = "self-contained World-integrated Parallax 3D model pipeline (kit/world/prop3d/): full rbx.Asset craft engine (new/build/optimize/look/publish/manifest) + multi-engine synthesis, clean, quad retopo, FLUX.2 sharpen, CAD, CoACD hulls, QA gates -> build/worldmeshes",
		run = propCmd,
	})
end

return WorldProps3D
