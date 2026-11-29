-- sprint8_verdicts.spec.luau — tests Sprint 8 N6 wiring in kit/cmd/vault.luau
local fs = require("@lune/fs")

local frk = require("../frk")
local test, check = frk.test, frk.check

return function()
	test.suite("sprint8: actionable anim verdicts", function()
		test.case("vault verdict wires verdict_actions reject (<=3) and auto-accept + keep (>=7)", function()
			local src = fs.readFile("kit/cmd/vault.luau")
			check.truthy(string.find(src, "kit/anim/verdict_actions.py", 1, true) ~= nil)
			check.truthy(string.find(src, "Accept.accept", 1, true) ~= nil)
			check.truthy(string.find(src, "score <= 3", 1, true) ~= nil)
			check.truthy(string.find(src, "score >= 7", 1, true) ~= nil)
		end)
	end)
end
