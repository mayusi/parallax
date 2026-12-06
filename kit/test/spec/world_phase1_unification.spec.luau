-- world_phase1_unification.spec.luau — Phase 1 Blueprint & Compiler Unification verification:
-- StylePack loader/validator across all 6 built-in style packs, Facade.styleKit,
-- World.compile blueprint "style", "terrace" stampSpec extraction, "hlod" config validation,
-- and Environment.compile "dof" + "lightingZones".
local serde = require("@lune/serde")

local frk = require("../frk")
local test, check = frk.test, frk.check

local Environment = require("../../lib/environment")
local Facade = require("../../lib/worldfacade")
local StylePack = require("../../core/world/style_pack")
local World = require("../../lib/world")
local ZoneMood = require("../../../src/kit/ZoneMood")

local PALETTE = {
	cobble = { material = "Cobblestone", color = { 84, 82, 80 } },
	pave = { material = "Slate", color = { 98, 96, 94 } },
	plaster = { material = "Concrete", color = { 190, 184, 170 } },
	slate = { material = "Slate", color = { 58, 60, 68 } },
}

local EXPECTED_STYLES = {
	"cyberpunk_concrete",
	"desert_sandstone",
	"japanese_timber",
	"medieval_stone",
	"modern_urban",
	"scifi_industrial",
}

local function near(a: number, b: number, eps: number?): boolean
	return math.abs(a - b) <= (eps or 1e-4)
end

local function errorIssues(issues: { any }): { any }
	local out = {}
	for _, issue in issues do
		if issue.severity == "error" then
			table.insert(out, issue)
		end
	end
	return out
end

local function registryFromRecipes(recipes: { any }): { [string]: any }
	local reg = {}
	for _, r in recipes do
		reg[r.name] = {
			kind = r.kind,
			module = r.module,
			style = r.style,
			floorHeight = r.floorHeight,
			gap = r.gap,
			size = r.size,
			min = { -r.size[1] / 2, 0, -r.size[3] / 2 },
		}
	end
	return reg
end

return function()
	test.suite("StylePack: loader, validator, and dims across all 6 built-in packs", function()
		test.case("listStyles returns all 6 built-in style packs in sorted order", function()
			local styles = StylePack.listStyles()
			check.equal(#styles, #EXPECTED_STYLES)
			for i, name in EXPECTED_STYLES do
				check.equal(styles[i], name)
			end
		end)

		test.case("loads, validates, and extracts dims for every built-in style pack", function()
			for _, name in EXPECTED_STYLES do
				local pack, errMsg = StylePack.load(name)
				check.equal(errMsg, nil)
				check.truthy(type(pack) == "table")
				check.equal(pack.name, name)
				check.equal(#StylePack.validate(pack), 0)

				local dims, dErr = StylePack.dims(name)
				check.equal(dErr, nil)
				check.truthy(dims ~= nil)
				check.equal((dims :: any).name, name)
				check.is_true((dims :: any).grid > 0)
				check.is_true((dims :: any).floorHeight >= 10)
				check.is_true((dims :: any).thickness > 0.2)
				check.is_true((dims :: any).door.width >= 4.5)
				check.is_true((dims :: any).door.height >= 8.5)
				check.is_true((dims :: any).window.width > 0)
				check.is_true((dims :: any).window.height > 0)
				check.is_true((dims :: any).window.sill >= 0)

				-- dims also accepts an already-loaded pack table
				local dimsFromTable, tErr = StylePack.dims(pack)
				check.equal(tErr, nil)
				check.equal((dimsFromTable :: any).floorHeight, (dims :: any).floorHeight)
			end

			local jp = StylePack.dims("japanese_timber") :: any
			check.equal(jp.floorHeight, 13.0)
			check.equal(jp.thickness, 1.0)
			check.equal(jp.door.width, 5.2)
			check.equal(jp.door.height, 8.8)
			check.equal(jp.roof.kind, "eaves")
			check.equal(jp.roof.blueprintRoof, "gable")

			local urban = StylePack.dims("modern_urban") :: any
			check.equal(urban.floorHeight, 13.5)
			check.equal(urban.roof.kind, "flat")
			check.equal(urban.roof.blueprintRoof, "flat")
		end)

		test.case("rejects unknown pack names and invalid pack tables cleanly", function()
			local missing, errMsg = StylePack.load("nonexistent_pack")
			check.equal(missing, nil)
			check.truthy(errMsg ~= nil and string.find(errMsg :: string, "unknown style pack", 1, true) ~= nil)

			local badIssues = StylePack.validate({
				name = "",
				grid = 0,
				floor_height = 8,
				wall_thickness = 0.1,
				door = { width = 3.0, height = 6.0 },
				trim_sheets = {},
			})
			check.is_true(#badIssues >= 6)
		end)
	end)

	test.suite("Facade: styleKit and style-pack facade compilation", function()
		test.case("Facade.styleKit builds valid arch_module recipes for all 6 built-in styles", function()
			for _, name in EXPECTED_STYLES do
				local recipes, errMsg = Facade.styleKit(name)
				check.equal(errMsg, nil)
				check.truthy(recipes ~= nil)
				check.equal(#(recipes :: { any }), 8)
				for _, r in recipes :: { any } do
					check.equal(r.kind, "arch_module")
					check.equal(r.style, name)
					check.truthy(string.sub(r.name, 1, #`arch_{name}_`) == `arch_{name}_`)
				end
			end

			local badRecipes, badErr = Facade.styleKit("not_a_style")
			check.equal(badRecipes, nil)
			check.truthy(badErr ~= nil)
		end)

		test.case("building with style + matching Facade.styleKit registry compiles cleanly with 0 errors", function()
			local recipes, errMsg = Facade.styleKit("japanese_timber")
			check.equal(errMsg, nil)
			local reg = registryFromRecipes(recipes :: { any })

			local _, parts, issues = World.compile({
				name = "StyledFacade",
				palette = PALETTE,
				build = {
					{
						building = {
							name = "TeaHouse",
							center = { 0, 0, 0 },
							size = { 24, 24 },
							floors = 2,
							mat = "plaster",
							roofMat = "slate",
							style = "japanese_timber",
							facade = "arch_japanese_timber",
							door = { side = "S" },
							seed = 7,
						},
					},
				},
			}, { meshes = reg })

			local errs = errorIssues(issues)
			check.equal(#errs, 0)
			local archModules = 0
			for _, p in parts do
				if p.mesh and string.sub(p.mesh, 1, 21) == "arch_japanese_timber_" then
					archModules += 1
				end
			end
			check.is_true(archModules > 10)
		end)
	end)

	test.suite("World.compile: style, terrace stampSpec, and hlod", function()
		test.case("building inherits style-pack defaults and respects explicit overrides", function()
			local _, partsJp, issuesJp, extrasJp = World.compile({
				name = "StyleBuilding",
				palette = PALETTE,
				build = {
					{
						building = {
							name = "ShrineHall",
							center = { 0, 0, 0 },
							size = { 24, 24 },
							floors = 2,
							mat = "plaster",
							roofMat = "slate",
							style = "japanese_timber",
							door = { side = "S" },
						},
					},
				},
			})
			check.equal(#errorIssues(issuesJp), 0)
			-- japanese_timber has floor_height = 13 -> floor 1 ceiling fit is 12 (13 - 1 slab)
			local doorFit, floor1Ceil = nil, nil
			for _, f in extrasJp.fits do
				if f.kind == "opening" then
					doorFit = f
				elseif f.kind == "ceiling" and f.name == "ShrineHall floor 1" then
					floor1Ceil = f
				end
			end
			check.truthy(doorFit ~= nil)
			check.is_true(near(doorFit.size[1], 5.2))
			check.is_true(near(doorFit.size[2], 8.8))
			check.truthy(floor1Ceil ~= nil)
			check.is_true(near(floor1Ceil.size[2], 12.0))
			-- japanese_timber roof.kind = "eaves" -> gable wedges emitted
			local hasRoofWedge = false
			for _, p in partsJp do
				if p.name == "RoofN" or p.name == "RoofS" then
					hasRoofWedge = true
				end
			end
			check.is_true(hasRoofWedge)

			-- modern_urban roof.kind = "flat" -> flat Roof slab (and explicit floorHeight override wins)
			local _, partsUrban, issuesUrban, extrasUrban = World.compile({
				name = "UrbanBuilding",
				palette = PALETTE,
				build = {
					{
						building = {
							name = "Office",
							center = { 0, 0, 0 },
							size = { 24, 24 },
							floors = 2,
							floorHeight = 16,
							mat = "plaster",
							style = "modern_urban",
						},
					},
				},
			})
			check.equal(#errorIssues(issuesUrban), 0)
			local hasFlatRoof, hasWedge = false, false
			for _, p in partsUrban do
				if p.name == "Roof" then
					hasFlatRoof = true
				elseif p.name == "RoofN" or p.name == "RoofS" then
					hasWedge = true
				end
			end
			check.is_true(hasFlatRoof)
			check.is_false(hasWedge)
			check.is_true(near(extrasUrban.fits[1].size[2], 15.0)) -- 16 - 1 slab

			-- unknown style emits a clean error
			local _, _, badIssues = World.compile({
				name = "BadStyle",
				palette = PALETTE,
				build = {
					{
						building = {
							name = "Bad",
							center = { 0, 0, 0 },
							size = { 20, 20 },
							mat = "plaster",
							style = "unknown_pack",
						},
					},
				},
			})
			local badErrs = errorIssues(badIssues)
			check.is_true(#badErrs >= 1)
			check.equal(badErrs[1].path, "build[1].style")
		end)

		test.case("town step supports style pack and terrace stampSpec extraction", function()
			local _, _, issues, extras = World.compile({
				name = "StyledTown",
				palette = PALETTE,
				build = {
					{
						town = {
							name = "HillTown",
							center = { 0, 0, 0 },
							area = { 240, 240 },
							seed = 3,
							style = "japanese_timber",
							terrace = { blend = 14, margin = 20, skirts = true, retaining = true },
							mats = { street = "cobble", block = "pave", wall = "plaster", roof = "slate" },
						},
					},
				},
			})
			check.equal(#errorIssues(issues), 0)
			check.equal(#extras.towns, 1)
			check.equal(extras.towns[1].style, "japanese_timber")
			check.truthy(extras.stampSpec ~= nil)
			check.equal(#extras.stampSpec.zones, 1)
			check.equal(extras.stampSpec.zones[1].name, "HillTown")
			check.equal(extras.stampSpec.zones[1].margin, 20)
			check.equal(extras.stampSpec.zones[1].blend, 14)
			check.is_true(#extras.stampSpec.pads > 0)
			check.equal(extras.stampSpec.pads[1].blend, 14)
			check.equal(extras.stampSpec.pads[1].skirts, true)
			check.equal(extras.stampSpec.pads[1].retaining, true)
		end)

		test.case("terrace on building and rotated room extracts pads into extras.stampSpec", function()
			local _, _, issues, extras = World.compile({
				name = "TerraceProbe",
				palette = PALETTE,
				build = {
					{
						building = {
							name = "Keep",
							center = { 40, 12, -20 },
							size = { 28, 22 },
							mat = "plaster",
							terrace = true,
						},
					},
					{
						room = {
							name = "Gatehouse",
							center = { -30, 8, 10 },
							size = { 16, 14 },
							mat = "plaster",
							turn = 30,
							terrace = { blend = 8, height = 10, mode = "fixed", skirts = true, retaining = false },
						},
					},
				},
			})
			check.equal(#errorIssues(issues), 0)
			check.truthy(extras.stampSpec ~= nil)
			check.equal(#extras.stampSpec.pads, 2)
			check.equal(extras.stampSpec.pads[1].name, "Keep")
			check.equal(extras.stampSpec.pads[1].center[1], 40)
			check.equal(extras.stampSpec.pads[1].center[2], -20)
			check.equal(extras.stampSpec.pads[1].blend, 12)
			check.equal(extras.stampSpec.pads[1].skirts, true)
			check.equal(extras.stampSpec.pads[1].retaining, true)

			check.equal(extras.stampSpec.pads[2].name, "Gatehouse")
			check.equal(extras.stampSpec.pads[2].yaw, 30)
			check.equal(extras.stampSpec.pads[2].blend, 8)
			check.equal(extras.stampSpec.pads[2].height, 10)
			check.equal(extras.stampSpec.pads[2].mode, "fixed")
			check.equal(extras.stampSpec.pads[2].retaining, false)

			-- blueprint without terrace keeps stampSpec nil
			local _, _, plainIssues, plainExtras = World.compile({
				name = "Plain",
				palette = PALETTE,
				build = {
					{ building = { name = "Box", center = { 0, 0, 0 }, size = { 20, 20 }, mat = "plaster" } },
				},
			})
			check.equal(#errorIssues(plainIssues), 0)
			check.equal(plainExtras.stampSpec, nil)
		end)

		test.case("hlod blueprint config validates defaults, custom values, and invalid bounds", function()
			local _, _, issuesDef, extrasDef = World.compile({
				name = "HlodDefault",
				palette = PALETTE,
				hlod = true,
				build = { { part = { size = { 10, 10, 10 }, pos = { 0, 5, 0 }, mat = "plaster" } } },
			})
			check.equal(#errorIssues(issuesDef), 0)
			check.truthy(extrasDef.hlod ~= nil)
			check.equal(extrasDef.hlod.enabled, true)
			check.equal(extrasDef.hlod.cell, 256)
			check.equal(extrasDef.hlod.maxTris, 2000)
			check.equal(extrasDef.hlod.distance, 384)

			local _, _, issuesCust, extrasCust = World.compile({
				name = "HlodCustom",
				palette = PALETTE,
				hlod = { cell = 512, maxTris = 1500, distance = 600, atlasSize = 1024 },
				build = { { part = { size = { 10, 10, 10 }, pos = { 0, 5, 0 }, mat = "plaster" } } },
			})
			check.equal(#errorIssues(issuesCust), 0)
			check.equal(extrasCust.hlod.cell, 512)
			check.equal(extrasCust.hlod.maxTris, 1500)
			check.equal(extrasCust.hlod.distance, 600)
			check.equal(extrasCust.hlod.atlasSize, 1024)

			local _, _, issuesOff, extrasOff = World.compile({
				name = "HlodOff",
				palette = PALETTE,
				hlod = false,
				build = { { part = { size = { 10, 10, 10 }, pos = { 0, 5, 0 }, mat = "plaster" } } },
			})
			check.equal(#errorIssues(issuesOff), 0)
			check.equal(extrasOff.hlod, nil)

			local _, _, badIssues = World.compile({
				name = "HlodBad",
				palette = PALETTE,
				hlod = { cell = 4096, maxTris = 5000, distance = 8 },
				build = { { part = { size = { 10, 10, 10 }, pos = { 0, 5, 0 }, mat = "plaster" } } },
			})
			local errs = errorIssues(badIssues)
			check.equal(#errs, 3)
		end)
	end)

	test.suite("Environment.compile: dof and lightingZones", function()
		test.case("normalizes bp.dof into env.lighting.depthOfField without mutating presets", function()
			local env, issues = Environment.compile({
				lighting = "golden",
				dof = { farIntensity = 0.3, focusDistance = 75, inFocusRadius = 40, nearIntensity = 0.05 },
			})
			check.equal(#issues, 0)
			check.truthy(env ~= nil and env.lighting ~= nil and env.lighting.depthOfField ~= nil)
			check.equal(env.lighting.depthOfField.enabled, true)
			check.is_true(near(env.lighting.depthOfField.farIntensity, 0.3))
			check.equal(env.lighting.depthOfField.focusDistance, 75)
			check.equal(env.lighting.depthOfField.inFocusRadius, 40)
			check.is_true(near(env.lighting.depthOfField.nearIntensity, 0.05))
			-- Preset table must remain unmutated
			check.equal(Environment.LIGHTING.golden.depthOfField, nil)

			-- bp.dof = false suppresses depthOfField cleanly
			local envOff, issuesOff = Environment.compile({
				lighting = { preset = "noon", depthOfField = { farIntensity = 0.2 } },
				dof = false,
			})
			check.equal(#issuesOff, 0)
			check.equal(envOff.lighting.depthOfField, nil)
		end)

		test.case("normalizes bp.lightingZones into ZoneMood-compatible env.lightingZones", function()
			local env, issues = Environment.compile({
				lighting = "noon",
				dof = { farIntensity = 0.2, focusDistance = 60, inFocusRadius = 35 },
				lightingZones = {
					{
						name = "SunPlaza",
						value = 0.75,
						warmth = 0.3,
						center = { 0, 0, 0 },
						radius = 60,
						fade = 24,
						palette = { { 245, 200, 140 } },
					},
					{
						name = "MistGrove",
						value = 0.25,
						warmth = -0.3,
						center = { 140, 0, 0 },
						radius = 60,
						atmosphere = { density = 0.62 },
					},
				},
			})
			check.equal(#issues, 0)
			check.truthy(env ~= nil and type(env.lightingZones) == "table")
			check.equal(#env.lightingZones, 2)
			local z1, z2 = env.lightingZones[1], env.lightingZones[2]
			check.equal(z1.name, "SunPlaza")
			check.equal(z1.fade, 24)
			check.is_true(z1.colorCorrection.brightness > z2.colorCorrection.brightness)
			check.is_true(near(z2.atmosphere.density, 0.62))
			check.truthy(z1.depthOfField ~= nil)

			-- Compatible with ZoneMood spatial weighting and blending
			local w = ZoneMood.zoneWeights(env.lightingZones, 0, 0)
			check.equal(w.SunPlaza, 1)
			check.equal(w.MistGrove, nil)
			local blended = ZoneMood.blendLightingZones(env.lightingZones, { SunPlaza = 0.5, MistGrove = 0.5 })
			check.truthy(blended ~= nil)
			check.is_true(near(blended.atmosphere.density, (z1.atmosphere.density + z2.atmosphere.density) / 2))
		end)

		test.case("rejects malformed dof and lightingZones and carries valid ones through World.compile", function()
			local _, badIssues = Environment.compile({
				dof = "blurry",
				lightingZones = {
					{ name = "", center = { 1 }, radius = -5 },
				},
			})
			check.is_true(#errorIssues(badIssues) >= 4)

			local model, _, issues = World.compile({
				name = "EnvCarry",
				palette = PALETTE,
				lighting = "golden",
				dof = { farIntensity = 0.22, focusDistance = 50, inFocusRadius = 30 },
				lightingZones = {
					{ name = "Courtyard", center = { 0, 0, 0 }, radius = 40, value = 0.65, warmth = 0.2 },
				},
				build = {
					{ part = { size = { 10, 2, 10 }, pos = { 0, 1, 0 }, mat = "pave" } },
				},
			})
			check.equal(#errorIssues(issues), 0)
			local rawEnv = model.Properties.Attributes.Attributes.KitEnvironment.String
			local decoded = serde.decode("json" :: any, rawEnv)
			check.truthy(decoded.lighting.depthOfField ~= nil)
			check.is_true(near(decoded.lighting.depthOfField.farIntensity, 0.22))
			check.equal(#decoded.lightingZones, 1)
			check.equal(decoded.lightingZones[1].name, "Courtyard")
		end)
	end)
end
