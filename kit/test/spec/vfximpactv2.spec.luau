-- vfximpactv2.spec.luau — verifies PostStack priority/restoration, 2f flash cap, hit-point speed line
-- projection, and Glass-material refraction distortion cleanup.
local frk = require("../frk")
local fs = require("@lune/fs")
local test, check = frk.test, frk.check

local VfxImpactV2 = require("../../../src/kit/VfxImpactV2")
local VfxValidate3 = require("../../../src/kit/VfxValidate3")

return function()
	test.suite("VfxImpactV2", function()
		test.case("PostStack prevents stacking blowout and restores baseline in any pop order", function()
			local live = { contrast = 0, saturation = 0, bloomIntensity = 0.2, exposure = 0 }
			local stack = VfxImpactV2.newPostStack(function(k)
				return live[k]
			end, function(k, v)
				live[k] = v
			end)

			local hitA, hitB = {}, {}
			stack:push(hitA, 50, { contrast = 0.8, bloomIntensity = 0.7 })
			check.equal(live.contrast, 0.8)
			check.equal(live.bloomIntensity, 0.7)

			stack:push(hitB, 100, { contrast = 1.6, bloomIntensity = 1.2, saturation = -1 })
			check.equal(live.contrast, 1.6)
			check.equal(live.saturation, -1)

			-- Popping lower priority first leaves hero grade active
			stack:pop(hitA)
			check.equal(live.contrast, 1.6)
			check.equal(stack:holders(), 1)

			-- Popping last holder restores exact baseline
			stack:pop(hitB)
			check.equal(live.contrast, 0)
			check.equal(live.saturation, 0)
			check.equal(live.bloomIntensity, 0.2)
			check.equal(stack:holders(), 0)
		end)

		test.case("triggerFlash supports bw_ink, invert, and flash modes with 2-frame cap and clean restore", function()
			local live = {
				contrast = 0,
				saturation = 0,
				brightness = 0,
				exposure = 0,
				bloomIntensity = 0.1,
				tintColor = { 1, 1, 1 },
			}
			local stack = VfxImpactV2.newPostStack(function(k)
				return live[k]
			end, function(k, v)
				live[k] = v
			end)

			-- 1. invert mode: negative contrast (-1.8) + -0.35 saturation + stark tint, capped to 2 frames
			local inv = VfxImpactV2.triggerFlash(stack, { mode = "invert", frames = 10 })
			check.equal(inv.frames, VfxImpactV2.MAX_FLASH_FRAMES)
			check.is_true(inv.isActive())
			check.equal(live.contrast, -1.8)
			check.equal(live.saturation, -0.35)
			check.is_true(inv.step()) -- frame 1 -> still active for frame 2
			check.is_true(not inv.step()) -- frame 2 -> ends & pops
			check.is_true(not inv.isActive())
			check.equal(live.contrast, 0)
			check.equal(live.saturation, 0)
			check.equal(live.bloomIntensity, 0.1)

			-- 2. bw_ink mode: full desaturation (-1.0) + high contrast (1.4) + clean restore
			local bw = VfxImpactV2.triggerFlash(stack, { mode = "bw_ink", frames = 5 })
			check.equal(bw.frames, 2)
			check.equal(live.saturation, -1.0)
			check.equal(live.contrast, 1.4)
			bw.cancel()
			check.is_true(not bw.isActive())
			check.equal(live.contrast, 0)
			check.equal(live.saturation, 0)

			-- 3. flash mode: crisp brightness + exposure pop + 1-frame duration
			local fl = VfxImpactV2.triggerFlash(stack, { mode = "flash", frames = 1 })
			check.equal(fl.frames, 1)
			check.is_true(live.brightness > 0.5)
			check.is_true(live.exposure > 0.3)
			check.is_true(not fl.step())
			check.equal(live.brightness, 0)
			check.equal(live.exposure, 0)

			-- 4. slash_split mode: high-contrast anime screen-bisecting cut, capped to 2 frames & clean restore
			local sl = VfxImpactV2.triggerFlash(stack, { mode = "slash_split", frames = 8 })
			check.equal(sl.frames, VfxImpactV2.MAX_FLASH_FRAMES)
			check.is_true(sl.isActive())
			check.equal(live.contrast, 1.55)
			check.equal(live.saturation, -0.65)
			check.equal(live.exposure, 0.35)
			check.is_true(sl.step()) -- frame 1
			check.is_true(not sl.step()) -- frame 2 -> ends & restores
			check.is_true(not sl.isActive())
			check.equal(live.contrast, 0)
			check.equal(live.saturation, 0)
			check.equal(live.exposure, 0)
			check.equal(live.bloomIntensity, 0.1)
			check.equal(stack:holders(), 0)
		end)

		test.case("projectSpeedLines anchors radial rays onto projected world hit point", function()
			local res = VfxImpactV2.projectSpeedLines(
				{ 0, 2, -10 },
				{ pos = { 0, 2, 0 }, look = { 0, 2, -5 }, fov = 70, aspect = 16 / 9 },
				{ rayCount = 24, innerRadius = 0.12 }
			)
			check.is_true(res.visible)
			check.is_true(math.abs(res.originU - 0.5) < 1e-3)
			check.is_true(math.abs(res.originV - 0.5) < 1e-3)
			check.equal(#res.rays, 24)
		end)

		test.case("spawnDistortion uses Glass material and destroys cleanly at end of life", function()
			local destroyed = false
			local fakePart = { Material = "Neon", Transparency = 0, Reflectance = 0, Size = { X = 1, Y = 1, Z = 1 } }
			local dist, why = VfxImpactV2.spawnDistortion({
				shape = "shockwave_dome",
				scaleStart = 1,
				scaleEnd = 9,
				life = 0.2,
				factory = function()
					return {
						part = fakePart,
						native = { X = 2, Y = 1, Z = 2 },
						destroy = function()
							destroyed = true
						end,
					}
				end,
			})
			check.equal(why, nil)
			check.equal(fakePart.Material, "Glass")
			check.is_true(dist ~= nil)
			if dist then
				check.is_true(dist.update(0.1))
				check.is_true(fakePart.Size.X > 1)
				check.is_true(not dist.update(0.25))
				check.is_true(destroyed)
			end
		end)

		test.case("PostStack baseOf and hasKey keep baseline stable across overlapping pushes", function()
			local live = { bloomIntensity = 0.25, contrast = 0 }
			local stack = VfxImpactV2.newPostStack(function(k)
				return live[k]
			end, function(k, v)
				live[k] = v
			end)
			local a, b = {}, {}
			check.is_true(not stack:hasKey("bloomIntensity"))
			check.equal(stack:baseOf("bloomIntensity"), 0.25)
			stack:push(a, 10, { bloomIntensity = 0.9 })
			check.is_true(stack:hasKey("bloomIntensity"))
			check.equal(stack:baseOf("bloomIntensity"), 0.25)
			stack:push(b, 20, { contrast = 1.2 })
			check.equal(stack:baseOf("bloomIntensity"), 0.25)
			stack:pop(a)
			check.is_true(not stack:hasKey("bloomIntensity"))
			check.equal(live.bloomIntensity, 0.25)
			stack:pop(b)
			check.equal(live.contrast, 0)
		end)

		test.case("VfxStage wires single PostStack coordinator, projectSpeedLines, and LOD-gated distortion", function()
			local stage = fs.readFile("src/kit/VfxStage.luau")
			check.is_true(string.find(stage, "VfxImpactV2.newPostStack(", 1, true) ~= nil)
			check.is_true(string.find(stage, "VfxImpactV2.projectSpeedLines(", 1, true) ~= nil)
			check.is_true(string.find(stage, "VfxImpactV2.spawnDistortion(", 1, true) ~= nil)
			check.is_true(string.find(stage, "lod.allowDistortion", 1, true) ~= nil)
			-- Only the single shared KitVfxPostCC coordinator creates a ColorCorrectionEffect in VfxStage
			local n, at = 0, 1
			while true do
				local i = string.find(stage, 'Instance.new("ColorCorrectionEffect")', at, true)
				if not i then
					break
				end
				n, at = n + 1, i + 1
			end
			check.equal(n, 1)
		end)

		test.case(
			"StagePost wires el.impactMode to VfxImpactV2.triggerFlash and ValidateScreen checks impactMode",
			function()
				local post = fs.readFile("src/kit/vfx/StagePost.luau")
				check.is_true(string.find(post, "VfxImpactV2.triggerFlash(", 1, true) ~= nil)
				check.is_true(string.find(post, "el.impactMode", 1, true) ~= nil)

				for _, mode in { "flash", "invert", "bw_ink", "slash_split" } do
					local okPreset = {
						version = 3,
						duration = 1,
						layers = {
							{ name = "scr", kind = "screen", at = 0.1, life = 0.1, impactMode = mode },
							{ name = "imp", kind = "impact", at = 0.2, life = 0.08, impactMode = mode },
						},
					}
					local issues = VfxValidate3.preset("ok_" .. mode, okPreset, {})
					check.equal(#issues, 0)
				end

				local badPreset = {
					version = 3,
					duration = 1,
					layers = {
						{ name = "scr", kind = "screen", at = 0.1, life = 0.1, impactMode = "bogus_mode" },
						{ name = "imp", kind = "impact", at = 0.2, life = 0.08, impactMode = "bogus_mode" },
					},
				}
				local badIssues = VfxValidate3.preset("bad_mode", badPreset, {})
				local errCount = 0
				for _, iss in badIssues do
					if iss.severity == "error" and string.find(iss.path, "impactMode", 1, true) then
						errCount += 1
					end
				end
				check.equal(errCount, 2)
			end
		)
	end)
end
