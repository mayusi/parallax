-- post_sprint8_runtime.spec.luau — Runtime + registry checks for post-Sprint-8 completion.
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local frk = require("../frk")
local test, check = frk.test, frk.check

local AnimCurve = require("../../../src/kit/AnimCurve")
local AnimGrip = require("../../../src/kit/AnimGrip")

local function mockObj(name: string, cls: string, attrs: { [string]: any }?, children: { [string]: any }?)
	local a = attrs or {}
	local c = children or {}
	return {
		Name = name,
		IsA = function(_self: any, kind: string): boolean
			return kind == cls
		end,
		GetAttribute = function(_self: any, k: string): any
			return a[k]
		end,
		FindFirstChild = function(_self: any, child: string): any
			return c[child]
		end,
	}
end

return function()
	test.suite("post-sprint8: runtime, curve loss & registry wiring", function()
		test.case("AnimGrip.shouldAutoAttach handles character + tool + opt-out cleanly", function()
			local handle = mockObj("Handle", "BasePart")
			local tool = mockObj("Katana", "Tool", nil, { Handle = handle })
			local char = mockObj("Hero", "Model")
			local noHandle = mockObj("EmptyTool", "Tool")
			local optedChar = mockObj("Hero2", "Model", { KitNoAutoGrip = true })

			local ok, h = AnimGrip.shouldAutoAttach(char, tool)
			check.truthy(ok)
			check.equal(h, handle)
			check.equal(AnimGrip.shouldAutoAttach(char, noHandle), false)
			check.equal(AnimGrip.shouldAutoAttach(optedChar, tool), false)
		end)

		test.case("AnimCurve.lost reports 0 on 30Hz and nonzero on off-grid 60Hz spike", function()
			local lerpNum = function(a: number, b: number, u: number): number
				return a + (b - a) * u
			end
			local distNum = function(a: number, b: number): number
				return math.abs(a - b)
			end
			local t30 = { 0, 1 / 30, 2 / 30 }
			local v30 = { 0, 10, 20 }
			check.equal(AnimCurve.lost(t30, v30, lerpNum, distNum), 0)

			local t60 = { 0, 1 / 60, 2 / 60 }
			local v60 = { 0, 15, 0 }
			check.truthy(AnimCurve.lost(t60, v60, lerpNum, distNum) > 10)
		end)

		test.case("routes.json registers ref-board, evidence, fidelity, probe-features", function()
			local routes = serde.decode("json" :: any, fs.readFile("kit/knowledge/routes.json"))
			local reg = routes.anim.registry
			for _, sub in { "ref-board", "evidence", "fidelity", "probe-features" } do
				check.truthy(reg[sub] ~= nil)
				check.truthy(#reg[sub].tools > 0)
			end
		end)
	end)
end
