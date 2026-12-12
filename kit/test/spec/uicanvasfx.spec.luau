-- uicanvasfx.spec.luau — Parallax UI v10 Pillar E tests:
--   * Pure-Luau pixel-kernel math & RGBA buffer rasterizers in src/kit/UiCanvasFx.luau
--     (fluidLevel/renderFluid, crackSegments/renderCrack, scopeWave/renderScope, dissolveAlpha/renderDissolve)
--   * Reduced-motion & reduce-flashing static clamping
--   * Headless runtime handle safety & v10 runtime entrypoint / procedural-only contract checks
local fs = require("@lune/fs")

local frk = require("../frk")
local test, check = frk.test, frk.check

local Fx = require("../../../src/kit/UiCanvasFx")

local function buffersEqual(a: buffer, b: buffer): boolean
	local len = buffer.len(a)
	if len ~= buffer.len(b) then
		return false
	end
	for i = 0, len - 1 do
		if buffer.readu8(a, i) ~= buffer.readu8(b, i) then
			return false
		end
	end
	return true
end

local function pixelAt(buf: buffer, w: number, x: number, y: number): (number, number, number, number)
	local idx = (y * w + x) * 4
	return buffer.readu8(buf, idx),
		buffer.readu8(buf, idx + 1),
		buffer.readu8(buf, idx + 2),
		buffer.readu8(buf, idx + 3)
end

return function()
	test.suite("UiCanvasFx: fluid shader", function()
		test.case("fluidLevel respects [0, 1] bounds, fill monotonicity, slosh tilt, and wave oscillation", function()
			check.equal(Fx.fluidLevel(0.5, 1.2, 0, 0.5), 0)
			check.equal(Fx.fluidLevel(0.5, 1.2, 1, -0.5), 1)

			local lo = Fx.fluidLevel(0.5, 0, 0.25, 0)
			local mid = Fx.fluidLevel(0.5, 0, 0.50, 0)
			local hi = Fx.fluidLevel(0.5, 0, 0.75, 0)
			check.is_true(lo < mid and mid < hi)

			-- positive slosh raises the right side above the left side; negative slosh reverses it
			local leftPos = Fx.fluidLevel(0.1, 0, 0.5, 0.85)
			local rightPos = Fx.fluidLevel(0.9, 0, 0.5, 0.85)
			check.is_true(rightPos > leftPos + 0.1)

			local leftNeg = Fx.fluidLevel(0.1, 0, 0.5, -0.85)
			local rightNeg = Fx.fluidLevel(0.9, 0, 0.5, -0.85)
			check.is_true(leftNeg > rightNeg + 0.1)

			-- capillary wall meniscus lifts edges slightly when calm
			local wall = Fx.fluidLevel(0.01, 0, 0.5, 0)
			local center = Fx.fluidLevel(0.5, 0, 0.5, 0)
			check.is_true(wall > center - 0.02)

			-- wave animates across time without leaving [0, 1]
			local changed = false
			local prev = Fx.fluidLevel(0.35, 0, 0.5, 0.2)
			for step = 1, 10 do
				local v = Fx.fluidLevel(0.35, step * 0.25, 0.5, 0.2)
				check.is_true(v == v and v >= 0 and v <= 1)
				if math.abs(v - prev) > 1e-4 then
					changed = true
				end
			end
			check.is_true(changed)
		end)

		test.case(
			"renderFluid / writeFluid rasterizes meniscus, foam rim, bubbles, and freezes on reducedMotion",
			function()
				Fx.setReducedMotion(false)
				Fx.setReduceFlashing(false)
				local w, h = 32, 32
				local buf = Fx.renderFluid(w, h, 0.4, 0.5, 0.25)
				check.equal(buffer.len(buf), w * h * 4)

				-- top row (well above 50% fill) must be transparent; bottom row must be opaque liquid
				local _, _, _, topA = pixelAt(buf, w, 16, 1)
				local _, _, _, botA = pixelAt(buf, w, 16, h - 2)
				check.equal(topA, 0)
				check.is_true(botA >= 200)

				-- foam meniscus near the middle should be brighter than deep liquid at the bottom
				local br, bg, bb = pixelAt(buf, w, 16, h - 2)
				local botLum = br + bg + bb
				local maxFoamLum = 0
				for y = 12, 19 do
					local r, g, b, a = pixelAt(buf, w, 16, y)
					if a > 120 and (r + g + b) > maxFoamLum then
						maxFoamLum = r + g + b
					end
				end
				check.is_true(maxFoamLum > botLum + 40)

				-- live frames differ over time; writeFluid reuses the provided buffer
				local reused = Fx.writeFluid(buf, w, h, 2.1, 0.5, -0.3)
				check.equal(reused, buf)
				local frameA = Fx.renderFluid(w, h, 0.2, 0.5, 0.3)
				local frameB = Fx.renderFluid(w, h, 2.7, 0.5, -0.3)
				check.is_false(buffersEqual(frameA, frameB))

				-- reduced motion freezes fluid to calm static frame
				local stillA = Fx.renderFluid(w, h, 0.2, 0.5, 0.6, { reducedMotion = true })
				local stillB = Fx.renderFluid(w, h, 5.4, 0.5, -0.8, { reducedMotion = true })
				check.is_true(buffersEqual(stillA, stillB))
			end
		)
	end)

	test.suite("UiCanvasFx: procedural glass cracks", function()
		test.case(
			"crackSegments is deterministic, monotonic with severity, bounded, and branches at high severity",
			function()
				check.equal(#Fx.crackSegments(42, 0, 128, 128), 0)

				local low = Fx.crackSegments(42, 0.2, 128, 128)
				local high = Fx.crackSegments(42, 0.85, 128, 128)
				local highRepeat = Fx.crackSegments(42, 0.85, 128, 128)
				local otherSeed = Fx.crackSegments(99, 0.85, 128, 128)

				check.is_true(#low >= 4)
				check.is_true(#high > #low)
				check.equal(#high, #highRepeat)
				check.equal(high[1].x2, highRepeat[1].x2)
				check.is_true(
					math.abs(high[1].x2 - otherSeed[1].x2) > 1e-3 or math.abs(high[1].y2 - otherSeed[1].y2) > 1e-3
				)

				local hasBranch = false
				for _, seg in high do
					check.is_true(seg.x1 >= 0 and seg.x1 <= 128 and seg.x2 >= 0 and seg.x2 <= 128)
					check.is_true(seg.y1 >= 0 and seg.y1 <= 128 and seg.y2 >= 0 and seg.y2 <= 128)
					check.is_true(seg.width > 0 and seg.alpha > 0 and seg.alpha <= 1)
					if seg.depth >= 1 then
						hasBranch = true
					end
				end
				check.is_true(hasBranch)
			end
		)

		test.case("renderCrack draws bright specular refraction rim and stays empty at zero severity", function()
			local w, h = 48, 48
			local empty = Fx.renderCrack(w, h, 7, 0)
			check.equal(buffer.len(empty), w * h * 4)
			local nonZeroEmpty = 0
			for i = 0, buffer.len(empty) - 1 do
				if buffer.readu8(empty, i) ~= 0 then
					nonZeroEmpty += 1
				end
			end
			check.equal(nonZeroEmpty, 0)

			local cracked = Fx.renderCrack(w, h, 7, 0.8)
			local brightRim = 0
			local darkCore = 0
			for y = 0, h - 1 do
				for x = 0, w - 1 do
					local r, g, b, a = pixelAt(cracked, w, x, y)
					if a > 80 and r > 170 and g > 180 and b > 190 then
						brightRim += 1
					elseif a > 100 and r < 80 and g < 80 and b < 90 then
						darkCore += 1
					end
				end
			end
			check.is_true(brightRim > 10)
			check.is_true(darkCore > 10)
		end)
	end)

	test.suite("UiCanvasFx: scopeWave and live scopes", function()
		test.case("scopeWave generates valid radar, sonar, and ecg profiles that animate with time", function()
			for _, mode in { "radar", "sonar", "ecg" } do
				local a = Fx.scopeWave(mode, 0.1, 64)
				local b = Fx.scopeWave(mode, 1.35, 64)
				check.equal(#a, 64)
				check.equal(#b, 64)
				local diff = 0
				for i = 1, 64 do
					check.is_true(a[i] == a[i] and a[i] >= 0 and a[i] <= 1)
					check.is_true(b[i] == b[i] and b[i] >= 0 and b[i] <= 1)
					diff += math.abs(a[i] - b[i])
				end
				check.is_true(diff > 0.5)
			end

			-- ECG has a crisp R-spike (> 0.85) and S-dip (< 0.35)
			local ecg = Fx.scopeWave("ecg", 0.0, 128)
			local lo, hi = 1, 0
			for _, v in ecg do
				lo = math.min(lo, v)
				hi = math.max(hi, v)
			end
			check.is_true(hi > 0.85)
			check.is_true(lo < 0.35)
		end)

		test.case("renderScope draws all 3 modes and clamps sweeps under reducedMotion / reduceFlashing", function()
			Fx.setReducedMotion(false)
			Fx.setReduceFlashing(false)
			local w, h = 40, 40
			for _, mode in { "radar", "sonar", "ecg" } do
				local f1 = Fx.renderScope(w, h, mode, 0.2)
				local f2 = Fx.renderScope(w, h, mode, 1.9)
				check.equal(buffer.len(f1), w * h * 4)
				check.is_false(buffersEqual(f1, f2))

				local lit = 0
				for y = 0, h - 1 do
					for x = 0, w - 1 do
						local _, g, _, a = pixelAt(f1, w, x, y)
						if a > 120 and g > 120 then
							lit += 1
						end
					end
				end
				check.is_true(lit > 8)

				-- reducedMotion freezes scope frame
				local rm1 = Fx.renderScope(w, h, mode, 0.2, { reducedMotion = true })
				local rm2 = Fx.renderScope(w, h, mode, 4.1, { reducedMotion = true })
				check.is_true(buffersEqual(rm1, rm2))
			end

			-- module-level reduceFlashing freezes live radar sweep too
			Fx.setReduceFlashing(true)
			local rf1 = Fx.renderScope(w, h, "radar", 0.1)
			local rf2 = Fx.renderScope(w, h, "radar", 3.4)
			Fx.setReduceFlashing(false)
			check.is_true(buffersEqual(rf1, rf2))
		end)
	end)

	test.suite("UiCanvasFx: dissolve threshold shader", function()
		test.case("dissolveAlpha transitions smoothly from intact to dissolved with a hot edge peak", function()
			local a0, e0 = Fx.dissolveAlpha(0.3, 0, 0.1)
			check.equal(a0, 1)
			check.equal(e0, 0)

			local a1, e1 = Fx.dissolveAlpha(0.7, 1, 0.1)
			check.equal(a1, 0)
			check.equal(e1, 0)

			local lowA, lowE = Fx.dissolveAlpha(0.1, 0.5, 0.1)
			local midA, midE = Fx.dissolveAlpha(0.5, 0.5, 0.1)
			local highA, highE = Fx.dissolveAlpha(0.9, 0.5, 0.1)

			check.equal(lowA, 0)
			check.equal(lowE, 0)
			check.is_true(midA > 0.1 and midA < 0.9)
			check.is_true(midE > 0.7)
			check.equal(highA, 1)
			check.equal(highE, 0)
		end)

		test.case("valueNoise2D / fbm2D and renderDissolve produce burn edge and respect reducedMotion", function()
			Fx.setReducedMotion(false)
			Fx.setReduceFlashing(false)
			local n1 = Fx.fbm2D(1.5, 2.25, 13, 3)
			local n2 = Fx.fbm2D(1.5, 2.25, 13, 3)
			check.equal(n1, n2)
			check.is_true(n1 >= 0 and n1 <= 1)

			local w, h = 32, 32
			local intact = Fx.renderDissolve(w, h, 0)
			local gone = Fx.renderDissolve(w, h, 1)
			local mid = Fx.renderDissolve(w, h, 0.5, { edgeWidth = 0.14 })
			check.equal(buffer.len(mid), w * h * 4)

			local _, _, _, intactA = pixelAt(intact, w, 10, 10)
			local _, _, _, goneA = pixelAt(gone, w, 10, 10)
			check.equal(intactA, 255)
			check.equal(goneA, 0)

			local transparentPx, opaquePx, glowingEdgePx = 0, 0, 0
			for y = 0, h - 1 do
				for x = 0, w - 1 do
					local r, _, b, a = pixelAt(mid, w, x, y)
					if a == 0 then
						transparentPx += 1
					elseif a > 200 and r > 150 and r > b + 60 then
						glowingEdgePx += 1
					elseif a > 200 then
						opaquePx += 1
					end
				end
			end
			check.is_true(transparentPx > 20)
			check.is_true(opaquePx > 20)
			check.is_true(glowingEdgePx > 10)

			-- reduced motion snaps cleanly without glowing mid-transition flash
			local calmLow = Fx.renderDissolve(w, h, 0.25, { reducedMotion = true })
			local calmHigh = Fx.renderDissolve(w, h, 0.75, { reducedMotion = true })
			check.is_true(buffersEqual(calmLow, intact))
			check.is_true(buffersEqual(calmHigh, gone))
		end)
	end)

	test.suite("UiCanvasFx & v10 runtime contracts", function()
		test.case("headless runtime drivers degrade safely and return callable cleanup handles", function()
			local f = Fx.fluid(nil, { fill = 0.5 })
			f.setFill(0.8)
			f.impulse(0.4)
			f()

			local c = Fx.crack(nil, 5, 0.6)
			c.setSeverity(0.9)
			c.stop()

			local s = Fx.scope(nil, "radar")
			s.setMode("sonar")
			s.setData({ { x = 0.2, y = -0.3 } })
			s()

			local d = Fx.dissolve(nil, { progress = 0.4 })
			d.setProgress(0.8)
			d.destroy()
			check.is_true(true)
		end)

		test.case("procedural-only EditableImage guarantee and v10 Ui / UiMotion entrypoints present", function()
			local canvasSrc = fs.readFile("src/kit/UiCanvasFx.luau")
			check.is_true(string.find(canvasSrc, "CreateEditableImage", 1, true) ~= nil)
			check.is_true(string.find(canvasSrc, "Content.fromObject", 1, true) ~= nil)
			check.is_true(string.find(canvasSrc, "CreateEditableImageAsync", 1, true) == nil)

			local uiSrc = fs.readFile("src/kit/Ui.luau")
			for _, sym in
				{
					"function Ui.ambient(",
					"function Ui.pendulum(",
					"function Ui.playFoley(",
					"Ui.canvasFx =",
					"function Ui.radial(",
					"function Ui.skilltree(",
					"function Ui.cardTilt(",
					"function Ui.drum(",
					"function Ui.drag(",
					"function Ui.slider(",
					"function Ui.inspect3d(",
					'kind == "holo_sweep"',
					'kind == "press_ripple"',
					'kind == "chromatic_punch"',
					'kind == "scanline_drift"',
				}
			do
				check.is_true(string.find(uiSrc, sym, 1, true) ~= nil)
			end

			local motionSrc = fs.readFile("src/kit/client/UiMotion.client.luau")
			for _, sym in
				{
					"Ui.playFoley",
					"Kit_Ambient",
					"Kit_Archetype",
					"Ui.cardTilt",
					"Ui.radial",
					"Ui.slider",
					"Ui.drag",
					"Ui.inspect3d",
				}
			do
				check.is_true(string.find(motionSrc, sym, 1, true) ~= nil)
			end
		end)
	end)
end
