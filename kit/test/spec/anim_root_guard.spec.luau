--!strict
-- anim_root_guard.spec.luau — unit specs for server-side root-motion travel validation (src/kit/AnimRootGuard.luau).
local frk = require("../frk")
local test, check = frk.test, frk.check

local AnimRootGuard = require("../../../src/kit/AnimRootGuard")

return function()
	test.suite("AnimRootGuard — server validation of client root-motion travel", function()
		local rollSpec = {
			name = "DodgeRollFull",
			maxHorizontalStuds = 10.5,
			maxVerticalStuds = 3.0,
			durationSeconds = 0.9,
			graceStuds = 1.5,
		}

		test.case("accepts legitimate dodge roll travel within envelope", function()
			local res = AnimRootGuard.validateTravel(
				{ x = 0, y = 3, z = 0 },
				{ x = 0, y = 3.2, z = -10.8 },
				0.9,
				rollSpec
			)
			check.is_true(res.ok)
			check.equal(res.reason, nil)
		end)

		test.case("rejects horizontal teleport exploit and returns clamped fallback position", function()
			local res = AnimRootGuard.validateTravel(
				{ x = 0, y = 3, z = 0 },
				{ x = 0, y = 3, z = -42.0 },
				0.9,
				rollSpec
			)
			check.is_false(res.ok)
			check.is_true(res.reason ~= nil and string.find(res.reason, "root_travel_exceeded", 1, true) ~= nil)
			check.is_true(res.clampedPosition ~= nil)
			if res.clampedPosition then
				check.is_true(math.abs(res.clampedPosition.z) <= res.allowedHorizontal + 0.01)
			end
		end)

		test.case("rejects vertical sky-launch exploit", function()
			local res = AnimRootGuard.validateTravel(
				{ x = 0, y = 3, z = 0 },
				{ x = 0, y = 28, z = -2.0 },
				0.5,
				rollSpec
			)
			check.is_false(res.ok)
			check.is_true(res.reason ~= nil and string.find(res.reason, "root_vertical_exceeded", 1, true) ~= nil)
		end)

		test.case("scales allowed travel proportionally during early frames of a dash", function()
			local res = AnimRootGuard.validateTravel(
				{ x = 0, y = 3, z = 0 },
				{ x = 0, y = 3, z = -9.5 },
				0.1,
				rollSpec
			)
			check.is_false(res.ok)
		end)
	end)
end
