-- vfxstagemath.spec.luau — verifies pure sequence, vector, spin integration, and palette math extracted from VfxStage.
local frk = require("../frk")
local test, check = frk.test, frk.check

local M = require("../../../src/kit/VfxStageMath")

return function()
	test.suite("VfxStageMath", function()
		test.case("numAt and vecAt interpolate keyframes and clamp endpoints", function()
			local curve = { { 0, 0 }, { 0.5, 10 }, { 1, 2 } }
			check.equal(M.numAt(curve, 0, 99), 0)
			check.equal(M.numAt(curve, 0.25, 99), 5)
			check.equal(M.numAt(curve, 0.75, 99), 6)
			check.equal(M.numAt(nil, 0.5, 42), 42)

			local vCurve = { { 0, { 0, 0, 0 } }, { 1, { 10, 20, 30 } } }
			local vMid = M.vecAt(vCurve, 0.5)
			check.equal(vMid.X, 5)
			check.equal(vMid.Y, 10)
			check.equal(vMid.Z, 15)
		end)

		test.case("spinAngle integrates speed keyframes over layer life", function()
			local constSpin = M.spinAngle({ 0, 90, 0 }, 0.5, 1.0)
			check.equal(constSpin.Y, 45)

			-- Linear ramp 0 -> 180 deg/s over 1.0 s -> integral at t=1 is 90 deg
			local rampSpin = M.spinAngle({ { 0, { 0, 0, 0 } }, { 1, { 0, 180, 0 } } }, 1.0, 1.0)
			check.is_true(math.abs(rampSpin.Y - 90) < 1e-4)
		end)

		test.case("rgbRaw resolves palette keys and magenta fallback", function()
			local r, g, b = M.rgbRaw("ember", { ember = { 255, 128, 0 } })
			check.equal(r, 1)
			check.is_true(math.abs(g - 128 / 255) < 1e-4)
			check.equal(b, 0)

			local mr, mg, mb = M.rgbRaw("missing", {})
			check.equal(mr, 1)
			check.equal(mg, 0)
			check.equal(mb, 1)
		end)
	end)
end
