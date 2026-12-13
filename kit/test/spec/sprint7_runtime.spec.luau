-- sprint7_runtime.spec.luau — tests Sprint 7 runtime wiring (AnimGrip auto-attach, Moves template, AnimAim/AnimProp)
local fs = require("@lune/fs")

local frk = require("../frk")
local test, check = frk.test, frk.check

local AnimGrip = require("../../../src/kit/AnimGrip")

local function mockPart(name: string, className: string, attrs: { [string]: any }?, children: { [string]: any }?)
	local a = attrs or {}
	local c = children or {}
	return {
		Name = name,
		IsA = function(_self, cls: string): boolean
			return cls == className
		end,
		GetAttribute = function(_self, key: string): any
			return a[key]
		end,
		FindFirstChild = function(_self, childName: string): any
			return c[childName]
		end,
	}
end

return function()
	test.suite("sprint7: game runtime AnimGrip & Moves template wiring", function()
		test.case("AnimGrip.shouldAutoAttach respects Tool+Handle and KitNoAutoGrip opt-outs", function()
			local handle = mockPart("Handle", "BasePart")
			local tool = mockPart("Katana", "Tool", nil, { Handle = handle })
			local char = mockPart("Dummy", "Model")
			local ok, h = AnimGrip.shouldAutoAttach(char, tool)
			check.truthy(ok)
			check.equal(h, handle)

			local optOutChar = mockPart("Dummy", "Model", { KitNoAutoGrip = true })
			local ok2 = AnimGrip.shouldAutoAttach(optOutChar, tool)
			check.equal(ok2, false)

			local optOutTool = mockPart("Katana", "Tool", { KitNoAutoGrip = true }, { Handle = handle })
			local ok3 = AnimGrip.shouldAutoAttach(char, optOutTool)
			check.equal(ok3, false)

			local noHandle = mockPart("Katana", "Tool")
			local ok4 = AnimGrip.shouldAutoAttach(char, noHandle)
			check.equal(ok4, false)
		end)

		test.case("AnimGrip.transform and AnimGrip.place compose cleanly", function()
			local arm = {
				{ 1, 0, 0, 0.5 },
				{ 0, 1, 0, 2.0 },
				{ 0, 0, 1, -1.0 },
				{ 0, 0, 0, 1.0 },
			}
			local desired = {
				{ 1, 0, 0, 1.0 },
				{ 0, 1, 0, 1.5 },
				{ 0, 0, 1, -2.0 },
				{ 0, 0, 0, 1.0 },
			}
			local tr = AnimGrip.transform(arm, desired)
			local placed = AnimGrip.place(arm, tr)
			check.truthy(math.abs(placed[1][4] - desired[1][4]) < 1e-6)
			check.truthy(math.abs(placed[2][4] - desired[2][4]) < 1e-6)
			check.truthy(math.abs(placed[3][4] - desired[3][4]) < 1e-6)
		end)

		test.case("AnimRoot, AnimGrip.server, Game template, and SKILL.md carry Sprint 7 N7 wiring", function()
			local rootSrc = fs.readFile("src/kit/client/AnimRoot.client.luau")
			check.truthy(string.find(rootSrc, "AnimGrip.watchCharacter", 1, true) ~= nil)
			check.truthy(string.find(rootSrc, "AnimAim", 1, true) ~= nil)
			check.truthy(string.find(rootSrc, "AnimProp.attach", 1, true) ~= nil)
			check.equal(string.find(rootSrc, "_AnimProp", 1, true), nil)

			check.truthy(fs.isFile("src/kit/server/AnimGrip.server.luau"))
			local srvSrc = fs.readFile("src/kit/server/AnimGrip.server.luau")
			check.truthy(string.find(srvSrc, "AnimGrip.watchCharacter", 1, true) ~= nil)

			local gameSrc = fs.readFile("kit/cmd/game.luau")
			check.truthy(string.find(gameSrc, "MovesBootstrap.server.luau", 1, true) ~= nil)
			check.truthy(string.find(gameSrc, "Moves.serve", 1, true) ~= nil)

			local skill = fs.readFile("kit/skills/parallax-anim/SKILL.md")
			check.truthy(string.find(skill, "AnimGrip", 1, true) ~= nil)
			check.truthy(string.find(skill, "AnimCurve", 1, true) ~= nil)
		end)
	end)
end
