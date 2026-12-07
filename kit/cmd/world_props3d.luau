-- world_props3d.luau — World-integrated 3D prop crafting pipeline (`kit world prop ...`).
-- Bridges the self-contained 3D prop core under kit/world/prop3d/ (multi-engine synthesis,
-- guided mesh cleaning/denoising/lathe, Instant Meshes / QuadriFlow pure-quad retopo + 4-map PBR bake,
-- multi-view FLUX.2 texture sharpening, build123d CAD props, CoACD hulls, QA gates, and 6-view Cycles lookdev)
-- directly into build/worldmeshes/meshes.json without touching the standalone Parallax 3D pipeline.
local Config = require("../lib/config")
local Run = require("../lib/run")

local WorldProps3D = {}

local USAGE =
	'lune run kit world prop <make|clean|retopo|sharpen|lookdev|check|cad> ... (e.g. world prop make <Name> --prompt "<desc>" --height <studs>)'

local function propCmd(args: { string }): number
	local sub = args[1]
	if
		sub ~= "make"
		and sub ~= "clean"
		and sub ~= "retopo"
		and sub ~= "sharpen"
		and sub ~= "lookdev"
		and sub ~= "check"
		and sub ~= "cad"
	then
		return Run.report(
			"world-prop",
			{},
			Run.CODES.USAGE,
			`world prop: expected make | clean | retopo | sharpen | lookdev | check | cad (got "{tostring(sub)}")`,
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
	if sub == "make" or sub == "cad" then
		if not hasOut then
			table.insert(pyArgs, "--out")
			table.insert(pyArgs, Config.build("worldmeshes"))
		end
		if not hasWork then
			table.insert(pyArgs, "--work")
			table.insert(pyArgs, Config.build("worldprops"))
		end
	elseif (sub == "lookdev" or sub == "check") and not hasMeshes then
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
		usage = "world prop <make|clean|retopo|sharpen|lookdev|check|cad> ...",
		about = "self-contained World-integrated 3D prop crafting pipeline (kit/world/prop3d/): multi-engine synthesis (TRELLIS.2/Hunyuan/PartCrafter/Pixal3D), guided hard-surface clean/denoise/lathe, Instant Meshes/QuadriFlow pure-quad retopo + 4-map PBR bake, multi-view FLUX.2 sharpen, build123d CAD props, CoACD hulls, Roblox QA gate, and 6-view Cycles lookdev sheets -> build/worldmeshes",
		run = propCmd,
	})
end

return WorldProps3D
