-- animaside.spec.luau — tests Pipeline.setAside / AnimCmd.setAside & B2 session hygiene
local fs = require("@lune/fs")

local frk = require("../frk")
local test, check = frk.test, frk.check

local AnimCmd = require("../../cmd/anim")
local Pipeline = require("../../core/anim/pipeline")

return function()
	test.suite("animaside: setting aside someone else's uncommitted anim work", function()
		test.case("flags untracked pre-session untouched source and preserves touched, new, or tracked ones", function()
			check.equal(AnimCmd.setAside, Pipeline.setAside)
			check.equal(AnimCmd.writtenAt, Pipeline.writtenAt)

			local sources = {
				{ name = "Theirs", move = "assets/animations/Theirs.move.json" },
				{ name = "MineTouched", move = "assets/animations/MineTouched.move.json" },
				{ name = "MineFresh", move = "assets/animations/MineFresh.move.json" },
				{ name = "Tracked", move = "assets/animations/Tracked.move.json" },
			}
			local untracked = {
				["assets/animations/theirs.move.json"] = true,
				["assets/animations/minetouched.move.json"] = true,
				["assets/animations/minefresh.move.json"] = true,
			}
			local touched = {
				["assets/animations/minetouched.move.json"] = true,
			}
			local mtimes = {
				["assets/animations/Theirs.move.json"] = 100,
				["assets/animations/MineTouched.move.json"] = 100,
				["assets/animations/MineFresh.move.json"] = 250,
				["assets/animations/Tracked.move.json"] = 100,
			}
			local aside = AnimCmd.setAside(sources, untracked, touched, 200, function(p)
				return mtimes[p]
			end)
			check.truthy(type(aside.Theirs) == "string")
			if type(aside.Theirs) == "string" then
				check.truthy(string.find(aside.Theirs, "untracked", 1, true) ~= nil)
				check.truthy(string.find(aside.Theirs, "set aside", 1, true) ~= nil)
			end
			check.equal(aside.MineTouched, nil)
			check.equal(aside.MineFresh, nil)
			check.equal(aside.Tracked, nil)
		end)

		test.case("writtenAt returns nil on missing file and positive timestamp on existing file", function()
			check.equal(AnimCmd.writtenAt("kit/cmd/_does_not_exist_12345.luau"), nil)
			local ts = AnimCmd.writtenAt("kit/cmd/anim.luau")
			check.truthy(type(ts) == "number" and ts > 0)
		end)

		test.case("pipeline, anim cmd, and session keep cross-restart aside tracking intact", function()
			local pipeSrc = fs.readFile("kit/core/anim/pipeline.luau")
			check.truthy(string.find(pipeSrc, "s.first_started_at", 1, true) ~= nil)
			check.truthy(string.find(pipeSrc, "s.touched_before", 1, true) ~= nil)
			check.truthy(string.find(pipeSrc, "s.session_id ~= id", 1, true) ~= nil)

			local cmdSrc = fs.readFile("kit/cmd/anim.luau")
			check.truthy(string.find(cmdSrc, "[warn]", 1, true) ~= nil)
			check.truthy(string.find(cmdSrc, "Pipeline.aside", 1, true) ~= nil)

			local sessSrc = fs.readFile("kit/prompt/session.py")
			check.truthy(string.find(sessSrc, "first_started_at", 1, true) ~= nil)
			check.truthy(string.find(sessSrc, "touched_before", 1, true) ~= nil)
		end)
	end)
end
