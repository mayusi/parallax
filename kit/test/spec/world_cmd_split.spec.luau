-- world_cmd_split.spec.luau — Verifies the modular split of kit/cmd/world.luau into
-- world_terrain.luau, world_look.luau, world_assets.luau, and world_audit.luau,
-- backwards-compatible exports, scrubbed stale references, and the `world demo` subcommand.
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local frk = require("../frk")
local test, check = frk.test, frk.check

local Run = require("../../lib/run")
local WorldAssets = require("../../cmd/world_assets")
local WorldAudit = require("../../cmd/world_audit")
local WorldCmd = require("../../cmd/world")
local WorldLook = require("../../cmd/world_look")
local WorldTerrain = require("../../cmd/world_terrain")

local function rmTree(path: string)
	if fs.isDir(path) then
		fs.removeDir(path)
	end
end

local function captureRunOut(fn: () -> number): (number, { string })
	local prev = Run.out
	local lines: { string } = {}
	Run.out = function(...)
		local parts = {}
		for i = 1, select("#", ...) do
			table.insert(parts, tostring(select(i, ...)))
		end
		table.insert(lines, table.concat(parts, "\t"))
	end
	local ok, codeOrErr = pcall(fn)
	Run.out = prev
	if not ok then
		error(codeOrErr)
	end
	return codeOrErr, lines
end

local function makeStarterBlueprint(name: string, style: string): any
	return {
		name = name,
		style = style,
		description = `Starter {style} showcase plaza`,
		scale = "r6",
		palette = {
			stone = { material = "Cobblestone", color = { 120, 118, 114 } },
			wall = { material = "Brick", color = { 145, 110, 96 } },
			spawn = { material = "Neon", color = { 80, 220, 120 } },
		},
		build = {
			{ floor = { name = "PlazaFloor", center = { 0, -1, 0 }, size = { 64, 64 }, thickness = 2, mat = "stone" } },
			{ building = { name = "NorthKeep", center = { 0, 0, -18 }, size = { 16, 16 }, floors = 2, mat = "wall" } },
			{ spawn = { pos = { 0, 0, 16 }, mat = "spawn" } },
		},
	}
end

return function()
	test.suite("world_cmd_split: modular submodules and router registration", function()
		test.case("all 4 extracted submodules load cleanly without circular requires", function()
			check.equal(type(WorldTerrain), "table")
			check.equal(type(WorldTerrain.register), "function")
			check.equal(type(WorldLook), "table")
			check.equal(type(WorldLook.register), "function")
			check.equal(type(WorldLook.discoverBlueprints), "function")
			check.equal(type(WorldLook.planDemo), "function")
			check.equal(type(WorldLook.renderGalleryHtml), "function")
			check.equal(type(WorldAssets), "table")
			check.equal(type(WorldAssets.register), "function")
			check.equal(type(WorldAssets.townKit), "function")
			check.equal(type(WorldAssets.facadeKit), "function")
			check.equal(type(WorldAudit), "table")
			check.equal(type(WorldAudit.register), "function")
		end)

		test.case("every expected subcommand is registered in WorldCmd with usage, about, and run", function()
			local expected = {
				-- world_terrain
				"terrain",
				"rivers",
				"dem",
				"imagery",
				"stamp",
				-- world_look
				"look",
				"studio",
				"web",
				"shots",
				"gallery",
				"demo",
				"greybox",
				"corner",
				"frame",
				"light",
				"colorscript",
				"board",
				"sky",
				-- world_assets
				"meshes",
				"import",
				"scan",
				"materials",
				"decal",
				"scatter-on",
				"facade",
				"town",
				"arch",
				"dress",
				"hlod",
				-- world_audit
				"check",
				"nav",
				"bible",
				"refs",
				"lessons",
				"plan",
				"direction",
			}
			for _, verb in expected do
				check.is_true(WorldCmd.has(verb))
				local sub = WorldCmd.SUBS[verb]
				check.equal(type(sub), "table")
				check.equal(type(sub.usage), "string")
				check.truthy(#sub.usage > 0)
				check.equal(type(sub.about), "string")
				check.truthy(#sub.about > 0)
				check.equal(type(sub.run), "function")
			end
			check.is_false(WorldCmd.has("nonexistent_subcommand_xyz"))
		end)

		test.case("backwards-compatible exports and constants remain on WorldCmd", function()
			check.equal(WorldCmd.LOOK_RES, "1920x1080")
			check.equal(WorldCmd.BUILD_LOOKS, 2)
			check.equal(WorldCmd.TOWN_LOOKS, 4)
			for _, fnName in
				{
					"flatten",
					"checkStep",
					"refsDir",
					"look",
					"mtime",
					"olderThan",
					"buildLooks",
					"hasTown",
					"townLooks",
					"scratchPlace",
					"dropStaleCapture",
					"studio",
					"studioStep",
					"town",
					"townKit",
					"facadeKit",
					"demo",
					"discoverDemoBlueprints",
					"renderDemoGalleryHtml",
					"has",
					"run",
					"add",
				}
			do
				check.equal(type((WorldCmd :: any)[fnName]), "function")
			end
		end)

		test.case("stale/private references are scrubbed from world command modules", function()
			local files = {
				"kit/cmd/world.luau",
				"kit/cmd/world_terrain.luau",
				"kit/cmd/world_look.luau",
				"kit/cmd/world_assets.luau",
				"kit/cmd/world_audit.luau",
			}
			local forbidden = {
				"SampleRegion",
				"SamplePeak",
				"GothicCourtyard",
				"board/plans/archive",
			}
			for _, path in files do
				local src = fs.readFile(path)
				for _, token in forbidden do
					check.falsy(string.find(src, token, 1, true))
				end
			end
		end)
	end)

	test.suite("world_cmd_split: demo subcommand and deterministic gallery HTML", function()
		local tmpRoot = "build/selftest/_spec_world_cmd_split"
		local tmpExamples = `{tmpRoot}/examples`
		local tmpOut = `{tmpRoot}/gallery`

		local function clean()
			rmTree(tmpRoot)
			if fs.isFile(".verify/world-demo.json") then
				fs.removeFile(".verify/world-demo.json")
			end
		end

		test.case("handles missing or empty starter directory gracefully", function()
			clean()
			local missingDir = `{tmpRoot}/does_not_exist`
			local found = WorldLook.discoverBlueprints(missingDir)
			check.equal(#found, 0)

			local code, lines = captureRunOut(function()
				return WorldCmd.run({ "demo", "--list", "--dir", missingDir })
			end)
			check.equal(code, Run.CODES.PASS)
			local joined = table.concat(lines, "\n")
			check.truthy(string.find(joined, "does not exist", 1, true))
			clean()
		end)

		test.case("demo --list and --dry-run work deterministically on starter blueprints", function()
			clean()
			fs.writeDir(tmpExamples)
			fs.writeFile(
				`{tmpExamples}/beta_desert.json`,
				serde.encode("json", makeStarterBlueprint("BetaDesert", "desert_sandstone"), true)
			)
			fs.writeFile(
				`{tmpExamples}/alpha_keep.json`,
				serde.encode("json", makeStarterBlueprint("AlphaKeep", "medieval_stone"), true)
			)

			local discovered = WorldLook.discoverBlueprints(tmpExamples)
			check.equal(#discovered, 2)
			-- deterministic alphabetical filename order
			check.equal(discovered[1].slug, "alpha_keep")
			check.equal(discovered[1].name, "AlphaKeep")
			check.equal(discovered[1].style, "medieval_stone")
			check.equal(discovered[2].slug, "beta_desert")
			check.equal(discovered[2].name, "BetaDesert")
			check.equal(discovered[2].style, "desert_sandstone")

			local listCode, listLines = captureRunOut(function()
				return WorldCmd.run({ "demo", "--list", "--dir", tmpExamples })
			end)
			check.equal(listCode, Run.CODES.PASS)
			local listOut = table.concat(listLines, "\n")
			check.truthy(string.find(listOut, "AlphaKeep", 1, true))
			check.truthy(string.find(listOut, "medieval_stone", 1, true))
			check.truthy(string.find(listOut, "BetaDesert", 1, true))

			local dryCode, dryLines = captureRunOut(function()
				return WorldCmd.run({
					"demo",
					"--dry-run",
					"--world",
					"AlphaKeep",
					"--dir",
					tmpExamples,
					"--out",
					tmpOut,
				})
			end)
			check.equal(dryCode, Run.CODES.PASS)
			local dryOut = table.concat(dryLines, "\n")
			check.truthy(string.find(dryOut, "[dry-run] AlphaKeep", 1, true))
			check.truthy(string.find(dryOut, "nav_audit.py", 1, true))
			check.truthy(string.find(dryOut, "hlod_baker.py", 1, true))
			-- dry-run must not write gallery output
			check.is_false(fs.isFile(`{tmpOut}/index.html`))

			-- unknown --world returns USAGE
			local badCode = captureRunOut(function()
				return WorldCmd.run({ "demo", "--world", "NoSuchWorld", "--dir", tmpExamples })
			end)
			check.equal(badCode, Run.CODES.USAGE)
			clean()
		end)

		test.case("renderGalleryHtml produces deterministic, escaped HTML with stats and badges", function()
			local entries = {
				{
					name = "Alpha <Keep> & Plaza",
					slug = "alpha_keep",
					style = "medieval_stone",
					description = "Stone courtyard & belltower",
					parts = 42,
					navPassed = true,
					navErrors = 0,
					navWarnings = 0,
					hlodSourceTris = 504,
					hlodProxyTris = 120,
					hlodReduction = 4.2,
					hlodCells = 2,
					compiledJson = "alpha_keep/alpha_keep.json",
					hlodManifest = "alpha_keep/hlod/hlod_manifest.json",
					rbxlx = "alpha_keep/alpha_keep.rbxlx",
				},
				{
					name = "Neon District",
					slug = "neon_district",
					style = "cyberpunk_concrete",
					parts = 18,
					navPassed = false,
					navErrors = 2,
					navWarnings = 1,
					hlodSourceTris = 216,
					hlodProxyTris = 80,
					hlodReduction = 2.7,
					hlodCells = 1,
				},
			}
			local htmlA = WorldLook.renderGalleryHtml(entries)
			local htmlB = WorldLook.renderGalleryHtml(entries)
			check.equal(htmlA, htmlB)
			check.truthy(string.find(htmlA, "<!DOCTYPE html>", 1, true))
			check.truthy(string.find(htmlA, "Alpha &lt;Keep&gt; &amp; Plaza", 1, true))
			check.truthy(string.find(htmlA, "medieval_stone", 1, true))
			check.truthy(string.find(htmlA, "NAV PASS", 1, true))
			check.truthy(string.find(htmlA, "NAV FAIL (2 err)", 1, true))
			check.truthy(string.find(htmlA, "504 &rarr; 120 tris (4.20x, 2 cells)", 1, true))
			check.truthy(string.find(htmlA, "Total Parts: <strong>60</strong>", 1, true))
			check.truthy(string.find(htmlA, "Nav Passed: <strong>1/2</strong>", 1, true))
			check.truthy(string.find(htmlA, 'href="alpha_keep/alpha_keep.rbxlx"', 1, true))
		end)

		test.case("demo build compiles a starter world, runs nav_audit + hlod_baker, and emits index.html", function()
			clean()
			fs.writeDir(tmpExamples)
			fs.writeFile(
				`{tmpExamples}/plaza_starter.json`,
				serde.encode("json", makeStarterBlueprint("PlazaStarter", "medieval_stone"), true)
			)

			local code = captureRunOut(function()
				return WorldCmd.run({
					"demo",
					"--world",
					"PlazaStarter",
					"--dir",
					tmpExamples,
					"--out",
					tmpOut,
				})
			end)
			check.equal(code, Run.CODES.PASS)
			check.is_true(fs.isFile(`{tmpOut}/plaza_starter/plaza_starter.json`))
			check.is_true(fs.isFile(`{tmpOut}/plaza_starter/nav/PlazaStarter.nav_audit.json`))
			check.is_true(fs.isFile(`{tmpOut}/plaza_starter/hlod/hlod_manifest.json`))
			check.is_true(fs.isFile(`{tmpOut}/index.html`))

			local indexHtml = fs.readFile(`{tmpOut}/index.html`)
			check.truthy(string.find(indexHtml, "PlazaStarter", 1, true))
			check.truthy(string.find(indexHtml, "medieval_stone", 1, true))
			check.truthy(string.find(indexHtml, "NAV PASS", 1, true))
			check.truthy(string.find(indexHtml, "hlod_manifest.json", 1, true))
			clean()
		end)
	end)
end
