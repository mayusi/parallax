-- starter_worlds.spec.luau — End-to-end Luau verification of the 3 turnkey starter world blueprints
-- in examples/worlds/ across World.compile, StylePack, LightingCompiler, RojoEmitter, MeshPartEmitter,
-- live `rojo build`, and `@lune/roblox` place deserialization.
local fs = require("@lune/fs")
local process = require("@lune/process")
local roblox = require("@lune/roblox")
local serde = require("@lune/serde")

local frk = require("../frk")
local test, check = frk.test, frk.check

local Facade = require("../../lib/worldfacade")
local LightingCompiler = require("../../engines/roblox/world/lighting_compiler")
local MeshPartEmitter = require("../../engines/roblox/world/meshpart_emitter")
local RojoEmitter = require("../../engines/roblox/world/rojo_emitter")
local StylePack = require("../../core/world/style_pack")
local World = require("../../lib/world")
local WorldMath = require("../../core/world/math")
local ZoneMood = require("../../../src/kit/ZoneMood")

local STARTER_WORLDS = {
	{
		name = "HarborKeep",
		path = "examples/worlds/HarborKeep.json",
		style = "medieval_stone",
		expectTown = true,
		expectZones = 2,
		expectStampZones = 1,
		expectRamps = 0,
		expectLightingStyle = "Realistic",
	},
	{
		name = "KyotoShrine",
		path = "examples/worlds/KyotoShrine.json",
		style = "japanese_timber",
		expectTown = false,
		expectZones = 2,
		expectStampZones = 0,
		expectRamps = 1,
		expectLightingStyle = "Realistic",
	},
	{
		name = "NeonDistrict",
		path = "examples/worlds/NeonDistrict.json",
		style = "cyberpunk_concrete",
		expectTown = false,
		expectZones = 3,
		expectStampZones = 0,
		expectRamps = 1,
		expectLightingStyle = "Realistic",
	},
}

local function errorIssues(issues: { any }): { any }
	local out = {}
	for _, issue in issues do
		if issue.severity == "error" then
			table.insert(out, issue)
		end
	end
	return out
end

local function loadBlueprint(path: string): any
	check.is_true(fs.isFile(path), `missing starter world blueprint {path}`)
	local ok, bp = pcall(serde.decode, "json" :: any, fs.readFile(path))
	check.is_true(ok, `invalid JSON in {path}`)
	return bp
end

local function rm(dir: string)
	if fs.isDir(dir) then
		fs.removeDir(dir)
	end
end

return function()
	test.suite("starter_worlds: compile, lighting, HLOD, and emitter checks", function()
		test.case("all 3 starter world blueprints compile with 0 errors and valid v3.2 metadata", function()
			for _, entry in STARTER_WORLDS do
				local bp = loadBlueprint(entry.path)
				check.equal(bp.name, entry.name)
				check.equal(bp.style, entry.style)

				local pack, packErr = StylePack.load(bp.style)
				check.equal(packErr, nil)
				check.truthy(pack ~= nil)
				check.equal(#StylePack.validate(pack), 0)

				local model, parts, issues, extras = World.compile(bp)
				local errs = errorIssues(issues)
				if #errs > 0 then
					for _, e in errs do
						print(`COMPILE_ERR [{entry.name}] {e.path}: {e.message}`)
					end
				end
				check.equal(#errs, 0, `{entry.name} compile errors`)
				check.truthy(model ~= nil)
				check.equal(model.ClassName, "Model")
				check.is_true(#parts >= 20, `{entry.name} should emit rich geometry`)
				check.is_true(#parts <= 3000, `{entry.name} should stay compact and mobile-friendly`)

				-- Verify KitEnvironment attribute was encoded cleanly
				local rawEnv = model.Properties
					and model.Properties.Attributes
					and model.Properties.Attributes.Attributes
					and model.Properties.Attributes.Attributes.KitEnvironment
					and model.Properties.Attributes.Attributes.KitEnvironment.String
				check.truthy(type(rawEnv) == "string" and #rawEnv > 0)
				local decodedEnv = serde.decode("json" :: any, rawEnv)
				check.truthy(type(decodedEnv.lighting) == "table")
				check.truthy(type(decodedEnv.lighting.depthOfField) == "table")
				check.equal(decodedEnv.lighting.depthOfField.enabled, true)
				check.truthy(type(decodedEnv.lightingZones) == "table")
				check.equal(#decodedEnv.lightingZones, entry.expectZones)

				-- Verify LightingCompiler output matches blueprint intent
				local compiledLight = LightingCompiler.compile({
					lighting = bp.lighting,
					dof = bp.dof,
					zones = bp.lightingZones,
				})
				check.equal(compiledLight.lightingService["$className"], "Lighting")
				check.equal(compiledLight.lightingService["$properties"].Technology, "Future")
				check.equal(compiledLight.lightingService["$properties"].LightingStyle, entry.expectLightingStyle)
				check.truthy(compiledLight.lightingService.KitAtmosphere ~= nil)
				check.truthy(compiledLight.lightingService.KitDepthOfField ~= nil)
				check.equal(#compiledLight.zones, entry.expectZones)

				-- Verify ZoneMood spatial weight lookup & blending on compiled lightingZones
				local firstZone = decodedEnv.lightingZones[1]
				local weights = ZoneMood.zoneWeights(decodedEnv.lightingZones, firstZone.center[1], firstZone.center[3])
				check.equal(weights[firstZone.name], 1)
				local blended = ZoneMood.blendLightingZones(decodedEnv.lightingZones, weights)
				check.truthy(blended ~= nil and blended.atmosphere ~= nil)

				-- Verify extras.hlod
				check.truthy(extras.hlod ~= nil)
				check.equal(extras.hlod.enabled, true)
				check.is_true(extras.hlod.cell >= 32 and extras.hlod.cell <= 2048)
				check.is_true(extras.hlod.maxTris >= 12 and extras.hlod.maxTris <= World.HLOD_TRIS)
				check.is_true(extras.hlod.distance >= 32)

				-- Verify extras.stampSpec
				check.truthy(extras.stampSpec ~= nil)
				check.is_true(#extras.stampSpec.pads > 0)
				check.equal(#extras.stampSpec.zones, entry.expectStampZones)

				-- Verify shadow budgeting when configured
				check.truthy(extras.shadows ~= nil)
				check.is_true(extras.shadows.worst <= bp.shadows.most)

				-- Verify town style pack for HarborKeep
				if entry.expectTown then
					check.equal(#extras.towns, 1)
					check.equal(extras.towns[1].style, entry.style)
				end

				-- Verify playable WedgePart ramps (<= 38 deg) where expected
				local solidRamps = 0
				for _, p in parts do
					if p.class == "WedgePart" and p.collide then
						solidRamps += 1
						local slopeDeg = math.deg(math.atan2(p.size[2], p.size[3]))
						check.is_true(slopeDeg <= 38, `{entry.name} ramp {p.name} slope {slopeDeg} > 38 deg`)
					end
				end
				check.is_true(solidRamps >= entry.expectRamps)

				-- Verify RojoEmitter.partModel and MeshPartEmitter native MeshPart emission
				local sampleRojo = RojoEmitter.partModel(parts[1], nil)
				check.truthy(sampleRojo ~= nil and type(sampleRojo.ClassName) == "string")

				local recipes, recErr = Facade.styleKit(entry.style)
				check.equal(recErr, nil)
				local firstRecipe = (recipes :: { any })[1]
				local meshNode = MeshPartEmitter.emit({
					name = firstRecipe.name,
					pos = { 0, 7, 0 },
					size = firstRecipe.size,
					rot = WorldMath.IDENTITY,
					color = { 160, 155, 148 },
					material = "SmoothPlastic",
					collide = false,
					mesh = firstRecipe.name,
					meshId = "rbxassetid://910001",
					meshInitialSize = firstRecipe.size,
					children = {
						{
							kind = "surface",
							maps = {
								ColorMap = "rbxassetid://910002",
								NormalMap = "rbxassetid://910003",
								RoughnessMap = "rbxassetid://910004",
							},
						},
					},
				}, RojoEmitter.encodeChildren, RojoEmitter.encodeAttributes, nil)
				check.equal(meshNode.ClassName, "MeshPart")
				check.equal(meshNode.Properties.MeshId, "rbxassetid://910001")
				check.equal(meshNode.Properties.CanQuery, false)
				check.equal(meshNode.Children[1].ClassName, "SurfaceAppearance")
			end
		end)
	end)

	test.suite("starter_worlds: live rojo build and @lune/roblox place verification", function()
		test.case("builds starter worlds into .rbxlx via rojo build and deserializes cleanly", function()
			for _, entry in STARTER_WORLDS do
				local bp = loadBlueprint(entry.path)
				local model, _, issues = World.compile(bp)
				check.equal(#errorIssues(issues), 0)

				local compiledLight = LightingCompiler.compile({
					lighting = bp.lighting,
					dof = bp.dof,
					zones = bp.lightingZones,
				})
				local scratchModel = RojoEmitter.scratchModel(model)

				local root = `build/selftest/_spec_starter_{entry.name}`
				rm(root)
				fs.writeDir(root)

				fs.writeFile(`{root}/{entry.name}.model.json`, serde.encode("json", scratchModel, true))
				fs.writeFile(
					`{root}/default.project.json`,
					serde.encode(
						"json",
						RojoEmitter.scratchProject(entry.name, nil, "starter-verify", compiledLight),
						true
					)
				)

				local outPath = `{root}/{entry.name}.rbxlx`
				local res = process.exec("rojo", { "build", `{root}/default.project.json`, "-o", outPath })
				local okBuild = res.ok and fs.isFile(outPath)
				local xml = if okBuild then fs.readFile(outPath) else ""
				rm(root)

				check.equal(res.code, 0, res.stderr)
				check.is_true(okBuild, `rojo build failed for {entry.name}: {res.stderr}`)
				check.is_true(#xml > 0)

				local place = roblox.deserializePlace(xml)
				local ws = place:GetService("Workspace")
				local kitWorld = ws:FindFirstChild("KitWorld")
				check.truthy(kitWorld ~= nil, `{entry.name} missing Workspace.KitWorld`)
				local builtWorld = kitWorld and kitWorld:FindFirstChild(entry.name)
				check.truthy(builtWorld ~= nil, `{entry.name} missing compiled world Model`)
				check.truthy(builtWorld:GetAttribute("KitEnvironment") ~= nil)
				check.is_true(#builtWorld:GetDescendants() >= 20)

				local lightingSvc = place:GetService("Lighting")
				check.truthy(lightingSvc:FindFirstChild("KitAtmosphere") ~= nil)
				check.truthy(lightingSvc:FindFirstChild("KitDepthOfField") ~= nil)
			end
		end)
	end)
end
