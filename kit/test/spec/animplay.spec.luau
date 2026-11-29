-- animplay.spec.luau — tests B7 playedNext / Studio.record owner verdict prompt
local fs = require("@lune/fs")

local frk = require("../frk")
local test, check = frk.test, frk.check

local AnimCmd = require("../../cmd/anim")
local Studio = require("../../engines/roblox/anim/studio")

return function()
	test.suite("animplay: Studio play/record hands back owner verdict command", function()
		test.case("AnimCmd.playedNext equals Studio.playedNext and names the owner verdict command", function()
			check.equal(AnimCmd.playedNext, Studio.playedNext)
			local msg = AnimCmd.playedNext("KatanaKesa")
			check.equal(msg, Studio.playedNext("KatanaKesa"))
			check.truthy(string.find(msg, "show the owner KatanaKesa", 1, true) ~= nil)
			check.truthy(string.find(msg, "lune run kit verdict anim KatanaKesa", 1, true) ~= nil)
			check.equal(string.find(msg, "none — proceed", 1, true), nil)
			check.equal(string.find(msg, "none - proceed", 1, true), nil)
		end)

		test.case("Studio.record routes successful recordings through Studio.playedNext", function()
			local src = fs.readFile("kit/engines/roblox/anim/studio.luau")
			check.truthy(string.find(src, "Studio.playedNext(name)", 1, true) ~= nil)
			check.equal(string.find(src, "none — proceed", 1, true), nil)
		end)
	end)
end
