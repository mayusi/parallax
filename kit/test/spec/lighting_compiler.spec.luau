-- lighting_compiler.spec.luau — compile lighting presets, REFS.md/identity.json, colorscript zones, Sky,
-- DepthOfField, and Rojo Lighting/Clouds trees, plus smooth ZoneMood LightingZone crossfades.
local fs = require("@lune/fs")
local process = require("@lune/process")
local serde = require("@lune/serde")

local frk = require("../frk")
local test, check = frk.test, frk.check

local LightingCompiler = require("../../engines/roblox/world/lighting_compiler")
local RojoEmitter = require("../../engines/roblox/world/rojo_emitter")
local ZoneMood = require("../../../src/kit/ZoneMood")

local function near(a: number, b: number, eps: number?): boolean
	return math.abs(a - b) <= (eps or 1e-4)
end

return function()
	test.suite("lighting_compiler: Roblox Lighting, Atmosphere, Post-FX, Sky, and Zones", function()
		test.case("compiles preset + Sky + DepthOfField into Rojo Lighting and Clouds nodes", function()
			local compiled = LightingCompiler.compile({
				lighting = { preset = "golden", clockTime = 17.5 },
				sky = {
					SkyboxBk = "rbxassetid://101",
					SkyboxDn = "rbxassetid://102",
					SkyboxFt = "rbxassetid://103",
					SkyboxLf = "rbxassetid://104",
					SkyboxRt = "rbxassetid://105",
					SkyboxUp = "rbxassetid://106",
					starCount = 1200,
					sunAngularSize = 18,
				},
				dof = { farIntensity = 0.28, focusDistance = 55, inFocusRadius = 30, nearIntensity = 0.05 },
			})

			local ls = compiled.lightingService
			check.equal(ls["$className"], "Lighting")
			check.equal(ls["$properties"].Technology, "Future")
			check.equal(ls["$properties"].LightingStyle, "Realistic")
			check.equal(ls["$properties"].ClockTime, 17.5)
			check.truthy(ls.KitAtmosphere ~= nil)
			check.equal(ls.KitAtmosphere["$className"], "Atmosphere")
			check.truthy(ls.KitBloom ~= nil)
			check.equal(ls.KitBloom["$className"], "BloomEffect")
			check.truthy(ls.KitColorCorrection ~= nil)
			check.equal(ls.KitColorCorrection["$className"], "ColorCorrectionEffect")
			check.truthy(ls.KitSunRays ~= nil)
			check.equal(ls.KitSunRays["$className"], "SunRaysEffect")
			check.truthy(ls.KitDepthOfField ~= nil)
			check.equal(ls.KitDepthOfField["$properties"].FarIntensity, 0.28)
			check.truthy(ls.KitSky ~= nil)
			check.equal(ls.KitSky["$properties"].SkyboxFt, "rbxassetid://103")
			check.equal(ls.KitSky["$properties"].StarCount, 1200)
			check.truthy(compiled.clouds ~= nil)
			check.equal(compiled.clouds["$className"], "Clouds")
		end)

		test.case(
			"REFS.md and identity.json calibrate Atmosphere, exposure, and tint while respecting overrides",
			function()
				local refsMd = [[
# MistValley references
**Identity (median of 6):** horizon 34.2 % (spread 4.1), values sky 0.72 / far 0.58 / mid 0.36 / near 0.22, haze 0.65.

Palette: rgb(160, 185, 220) 55 %, rgb(80, 95, 110) 45 %
]]
				local compiled = LightingCompiler.compile({
					lighting = { preset = "noon", atmosphere = { glare = 0.45 } },
					refs = refsMd,
				})
				local atm = compiled.lightingService.KitAtmosphere["$properties"]
				check.is_true(near(atm.Density, 0.18 + 0.65 * 0.44))
				check.is_true(near(atm.Haze, 0.5 + 0.65 * 3.5))
				check.equal(atm.Glare, 0.45) -- explicit override kept
				check.truthy(compiled.lightingService.KitDepthOfField ~= nil) -- high haze auto-enables subtle DOF
				check.is_true(compiled.lightingService["$properties"].ExposureCompensation < 0) -- dark near value lowers exposure
			end
		)

		test.case(
			"colorscript compiles into LightingZones and ZoneMood.blendLightingZones crossfades smoothly",
			function()
				local compiled = LightingCompiler.compile({
					lighting = "noon",
					colorscript = {
						{
							name = "WarmPlaza",
							value = 0.72,
							warmth = 0.28,
							center = { 0, 0, 0 },
							radius = 60,
							palette = { { 245, 200, 140 } },
						},
						{
							name = "DeepCrypt",
							value = 0.2,
							warmth = -0.35,
							center = { 120, 0, 0 },
							radius = 60,
							palette = { { 90, 120, 180 } },
						},
					},
				})
				check.equal(#compiled.zones, 2)
				local z1, z2 = compiled.zones[1], compiled.zones[2]
				check.is_true(z1.colorCorrection.brightness > z2.colorCorrection.brightness)
				check.is_true(z1.atmosphere.density < z2.atmosphere.density)
				check.is_true(z1.colorCorrection.tint[1] > z2.colorCorrection.tint[1])

				-- Spatial weights at midpoint between center 0 and 120 (fade reaches across boundary)
				local wInside = ZoneMood.zoneWeights(compiled.zones, 0, 0)
				check.equal(wInside.WarmPlaza, 1)
				check.equal(wInside.DeepCrypt, nil)

				local blended = ZoneMood.blendLightingZones(compiled.zones, { WarmPlaza = 0.5, DeepCrypt = 0.5 })
				check.truthy(blended ~= nil)
				check.is_true(near(blended.atmosphere.density, (z1.atmosphere.density + z2.atmosphere.density) / 2))
				check.is_true(
					near(
						blended.colorCorrection.brightness,
						(z1.colorCorrection.brightness + z2.colorCorrection.brightness) / 2
					)
				)
				check.is_true(near(blended.bloom.intensity, (z1.bloom.intensity + z2.bloom.intensity) / 2))
			end
		)

		test.case(
			"scratchProject with compiled lighting builds valid Rojo .rbxlx containing Atmosphere and Post-FX",
			function()
				local tmp = "build/_spec_lighting_rojo"
				if fs.isDir(tmp) then
					fs.removeDir(tmp)
				end
				fs.writeDir(tmp)
				local compiled = LightingCompiler.compile({
					lighting = "desert",
					dof = { farIntensity = 0.2, focusDistance = 70, inFocusRadius = 50, nearIntensity = 0 },
					sky = {
						SkyboxBk = "rbxassetid://1",
						SkyboxDn = "rbxassetid://2",
						SkyboxFt = "rbxassetid://3",
						SkyboxLf = "rbxassetid://4",
						SkyboxRt = "rbxassetid://5",
						SkyboxUp = "rbxassetid://6",
					},
				})
				fs.writeFile(`{tmp}/Probe.model.json`, serde.encode("json", { ClassName = "Model" }, true))
				local proj = RojoEmitter.scratchProject("Probe", nil, "build-1", compiled)
				local services = 0
				for k in proj.tree do
					if string.sub(k, 1, 1) ~= "$" then
						services += 1
					end
				end
				check.equal(services, 3)
				fs.writeFile(`{tmp}/default.project.json`, serde.encode("json", proj, true))
				local res = process.exec("rojo", { "build", `{tmp}/default.project.json`, "-o", `{tmp}/out.rbxlx` })
				local okBuild = res.ok and fs.isFile(`{tmp}/out.rbxlx`)
				local xml = if okBuild then fs.readFile(`{tmp}/out.rbxlx`) else ""
				fs.removeDir(tmp)
				check.truthy(okBuild, res.stderr)
				check.truthy(string.find(xml, '<Item class="Atmosphere"', 1, true) ~= nil)
				check.truthy(string.find(xml, '<Item class="BloomEffect"', 1, true) ~= nil)
				check.truthy(string.find(xml, '<Item class="ColorCorrectionEffect"', 1, true) ~= nil)
				check.truthy(string.find(xml, '<Item class="SunRaysEffect"', 1, true) ~= nil)
				check.truthy(string.find(xml, '<Item class="DepthOfFieldEffect"', 1, true) ~= nil)
				check.truthy(string.find(xml, '<Item class="Sky"', 1, true) ~= nil)
				check.truthy(string.find(xml, '<Item class="Clouds"', 1, true) ~= nil)
			end
		)
	end)
end
