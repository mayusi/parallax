-- sprint3_gates.spec.luau — tests N9 (case-registry gates) and N12 (accept anim extensions & diff note)
local fs = require("@lune/fs")

local frk = require("../frk")
local test, check = frk.test, frk.check

local Accept = require("../../qa/accept")
local Enforcer = require("../../lib/enforcer")

return function()
	test.suite("sprint3: case gates & accept floors", function()
		test.case("N9: every mandatory_gate in kit/knowledge/cases/anim.json maps to real code on disk", function()
			local ok, problems = Enforcer.verifyCaseGates("kit/knowledge/cases/anim.json")
			check.truthy(ok, table.concat(problems, "\n"))
			check.equal(#problems, 0)
		end)

		test.case("N12: Accept.compare emits anim before/after diff pointer on changed hashes", function()
			local floor = {
				kind = "anim",
				name = "BoxingIdle",
				numbers = { problems = 0 },
				hashes = { source = "oldhash" },
				verdict = { score = 8 },
			}
			local now = {
				numbers = { problems = 0 },
				hashes = { source = "newhash" },
			}
			local fails, notes = Accept.compare(floor, now)
			check.equal(#fails, 0)
			check.truthy(#notes == 1)
			check.truthy(string.find(notes[1], "lune run kit anim diff BoxingIdle", 1, true) ~= nil)
		end)

		test.case("N12: Accept.measure recognizes .pose.json and .move.json anim sources", function()
			check.truthy(fs.isFile("assets/animations/BoxingIdle.pose.json"))
			local m = Accept.measure("anim", "BoxingIdle", "", nil)
			check.equal(m.missing, nil)
			check.truthy(type(m.hashes.source) == "string" and m.hashes.source ~= "")
		end)
	end)
end
