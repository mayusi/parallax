-- vfx_animation_curves.spec.luau — verifies v3.3 non-linear animation engine:
-- 18 evalEase curves, per-keyframe easing (leaving-ease a primary, b fallback), numAt/vecAt/vec2At/colorAt,
-- decalSpinAngle, VfxTech.orbit expansion, VfxValidate3 schema parity, and VfxStage runtime wiring.
local frk = require("../frk")
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local roblox = require("@lune/roblox")
local test, check = frk.test, frk.check

local VfxCompose = require("../../../src/kit/VfxCompose")
local VfxStageMath = require("../../../src/kit/VfxStageMath")
local VfxTech = require("../../../src/kit/VfxTech")
local VfxValidate3 = require("../../../src/kit/VfxValidate3")

local function loadStageHelpers(): any
	local src = fs.readFile("src/kit/vfx/StageHelpers.luau")
	local env = {
		game = {
			GetService = function(_self: any, _name: string)
				return {}
			end,
		},
		require = function(path: string)
			if path == "../VfxStageMath" then
				return VfxStageMath
			end
			error("unexpected require: " .. tostring(path))
		end,
		Color3 = (roblox :: any).Color3,
		Vector3 = (roblox :: any).Vector3,
		Vector2 = (roblox :: any).Vector2,
		CFrame = (roblox :: any).CFrame,
		NumberRange = (roblox :: any).NumberRange,
		NumberSequence = (roblox :: any).NumberSequence,
		NumberSequenceKeypoint = (roblox :: any).NumberSequenceKeypoint,
		ColorSequence = (roblox :: any).ColorSequence,
		ColorSequenceKeypoint = (roblox :: any).ColorSequenceKeypoint,
		Enum = (roblox :: any).Enum,
		typeof = (roblox :: any).typeof,
	}
	return luau.load(src, { debugName = "StageHelpers", environment = env })()
end

return function()
	test.suite("v3.3 Animation Engine (evalEase, eased keyframes, VfxTech.orbit, dynamic beam/decal)", function()
		local ALL_EASES = {
			"linear",
			"quadIn",
			"quadOut",
			"quadInOut",
			"cubicIn",
			"cubicOut",
			"cubicInOut",
			"expoIn",
			"expoOut",
			"expoInOut",
			"backIn",
			"backOut",
			"elasticOut",
			"bounceOut",
			"snap",
			"anticipate",
			"settle",
			"smooth",
		}

		test.case("evalEase: all 18 eases match exact endpoints, clamping, formulas, and VfxTech.EASES", function()
			check.equal(#ALL_EASES, 18)
			for _, name in ALL_EASES do
				check.is_true(type(VfxStageMath.EASES[name]) == "function")
				check.equal(VfxTech.EASES[name], VfxStageMath.EASES[name])
				check.is_true(math.abs(VfxStageMath.evalEase(0, name) - 0) < 1e-6)
				check.is_true(math.abs(VfxStageMath.evalEase(1, name) - 1) < 1e-6)
				check.is_true(math.abs(VfxStageMath.evalEase(-0.5, name) - 0) < 1e-6)
				check.is_true(math.abs(VfxStageMath.evalEase(1.5, name) - 1) < 1e-6)
				for step = 0, 20 do
					local v = VfxStageMath.evalEase(step / 20, name)
					check.is_true(v == v and math.abs(v) < 10)
				end
			end

			-- Exact spot-checks for newly added & canonical eases
			check.is_true(math.abs(VfxStageMath.evalEase(0.5, "cubicIn") - 0.125) < 1e-6)
			check.is_true(math.abs(VfxStageMath.evalEase(0.5, "cubicOut") - 0.875) < 1e-6)
			check.is_true(math.abs(VfxStageMath.evalEase(0.25, "cubicInOut") - 0.0625) < 1e-6)
			check.is_true(math.abs(VfxStageMath.evalEase(0.5, "cubicInOut") - 0.5) < 1e-6)
			check.is_true(math.abs(VfxStageMath.evalEase(0.75, "cubicInOut") - 0.9375) < 1e-6)
			check.is_true(math.abs(VfxStageMath.evalEase(0.5, "expoInOut") - 0.5) < 1e-6)
			check.is_true(math.abs(VfxStageMath.evalEase(0.25, "expoInOut") - 2 ^ -5 / 2) < 1e-6)
			check.is_true(math.abs(VfxStageMath.evalEase(0.25, "smooth") - (0.0625 * 2.5)) < 1e-6)
			check.is_true(math.abs(VfxStageMath.evalEase(0.5, "smooth") - 0.5) < 1e-6)
			check.is_true(VfxStageMath.evalEase(0.2, "snap") > 0.9)
			check.is_true(VfxStageMath.evalEase(0.3, "anticipate") < 0)
			check.is_true(VfxStageMath.evalEase(0.6, "backOut") > 1)
			check.is_true(VfxStageMath.evalEase(0.35, "settle") > 1)
			-- unknown ease falls back to linear
			check.is_true(math.abs(VfxStageMath.evalEase(0.37, "unknown_ease") - 0.37) < 1e-6)
		end)

		test.case(
			"per-keyframe easing (leaving-ease a primary, b fallback) on numAt, vecAt, vec2At, and envelope jitter",
			function()
				-- Multi-segment leaving ease: 0..0.4 uses anticipate (< 0 dip), 0.4..1 uses backOut (> 20 overshoot)
				local multi = {
					{ 0, 0, "anticipate" },
					{ 0.4, 10, "backOut" },
					{ 1, 20 },
				}
				check.is_true(VfxStageMath.numAt(multi, 0.12, 0) < 0)
				check.is_true(math.abs(VfxStageMath.numAt(multi, 0.4, 0) - 10) < 1e-6)
				check.is_true(VfxStageMath.numAt(multi, 0.76, 0) > 20)
				check.is_true(math.abs(VfxStageMath.numAt(multi, 1, 0) - 20) < 1e-6)

				-- 2-point b fallback: [[0, 0], [1, 10, "expoOut"]]
				local twoPt = { { 0, 0 }, { 1, 10, "expoOut" } }
				local expectedHalf = 10 * VfxStageMath.evalEase(0.5, "expoOut")
				check.is_true(math.abs(VfxStageMath.numAt(twoPt, 0.5, 0) - expectedHalf) < 1e-6)

				-- Numeric 3rd entry remains envelope jitter `e`
				local jittered = { { 0, 10, 2 }, { 1, 20, 4 } }
				check.is_true(math.abs(VfxStageMath.numAt(jittered, 0, 0, 0.5) - 11) < 1e-6)
				check.is_true(math.abs(VfxStageMath.numAt(jittered, 1, 0, 0.5) - 22) < 1e-6)
				check.is_true(math.abs(VfxStageMath.numAt(jittered, 0.5, 0, 0.5) - 16.5) < 1e-6)

				-- vecAt with eased animated rotate keyframes
				local rotSeq = {
					{ 0, { 0, 0, 0 }, "cubicOut" },
					{ 1, { 0, 180, 40 } },
				}
				local rMid = VfxStageMath.vecAt(rotSeq, 0.5)
				check.is_true(math.abs(rMid.Y - 180 * 0.875) < 1e-5)
				check.is_true(math.abs(rMid.Z - 40 * 0.875) < 1e-5)

				-- vec2At for static and keyframed eased beam.curve
				local cDef = VfxStageMath.vec2At(nil, 0.5, { 1, -1 })
				check.equal(cDef[1], 1)
				check.equal(cDef[2], -1)
				local cStat = VfxStageMath.vec2At({ 3, -2 }, 0.5)
				check.equal(cStat[1], 3)
				check.equal(cStat[2], -2)
				local cSeq = {
					{ 0, { 0, 0 }, "quadOut" },
					{ 1, { 8, -4 } },
				}
				local cMid = VfxStageMath.vec2At(cSeq, 0.5)
				check.is_true(math.abs(cMid[1] - 6) < 1e-5)
				check.is_true(math.abs(cMid[2] - -3) < 1e-5)
			end
		)

		test.case(
			"StageHelpers.colorAt eases colors and clamps overshoot eases to [0, 1]; numberSeq ignores string ease",
			function()
				local StageHelpers = loadStageHelpers()
				local cSeq = {
					{ 0, { 0, 0, 255 }, "quadOut" },
					{ 1, { 255, 0, 0 } },
				}
				local mid = StageHelpers.colorAt(cSeq, 0.5, {})
				-- quadOut(0.5) = 0.75 -> R = 0.75, B = 0.25
				check.is_true(math.abs(mid.R - 0.75) < 1e-4)
				check.is_true(math.abs(mid.B - 0.25) < 1e-4)

				-- backOut overshoots > 1 at u = 0.6 -> colorAt clamps k to [0, 1]
				local overSeq = {
					{ 0, { 0, 100, 0 }, "backOut" },
					{ 1, { 255, 255, 255 } },
				}
				local clamped = StageHelpers.colorAt(overSeq, 0.6, {})
				check.is_true(clamped.R <= 1 + 1e-6 and clamped.R >= 0)
				check.is_true(clamped.G <= 1 + 1e-6 and clamped.G >= 0)

				-- numberSeq safely treats string 3rd element (ease) as 0 envelope instead of crashing
				local ns = StageHelpers.numberSeq({ { 0, 1, "expoOut" }, { 1, 2 } }, 1)
				check.equal(#ns.Keypoints, 2)
				check.equal(ns.Keypoints[1].Envelope, 0)
			end
		)

		test.case("decalSpinAngle integrates scalar, vec3, and keyframed speed curves cleanly", function()
			check.equal(VfxStageMath.decalSpinAngle(nil, 0.5, 1), 0)
			check.is_true(math.abs(VfxStageMath.decalSpinAngle(90, 0.5, 1) - 45) < 1e-6)
			check.is_true(math.abs(VfxStageMath.decalSpinAngle({ 0, 120, 0 }, 0.5, 1) - 60) < 1e-6)
			local ramp = { { 0, 0 }, { 1, 180 } }
			-- Integral of linear 0 -> 180 deg/s over 1s is 90 deg
			check.is_true(math.abs(VfxStageMath.decalSpinAngle(ramp, 1, 1) - 90) < 1e-5)
			local easedRamp = { { 0, 0, "quadOut" }, { 1, 180 } }
			-- Integral of 180 * (1 - (1 - t)^2) over [0, 1] is 180 * (2/3) = 120 deg
			check.is_true(math.abs(VfxStageMath.decalSpinAngle(easedRamp, 1, 1) - 120) < 0.5)
		end)

		test.case(
			"VfxTech.orbit expands into curved 3D move + tangent-banked rotate keyframes and passes VfxValidate3",
			function()
				local preset = {
					version = 3,
					duration = 2.0,
					layers = {
						{
							name = "orbiter",
							kind = "mesh",
							shape = "ring",
							at = 0,
							life = 1.6,
							orbit = {
								radius = { 2, 4 },
								height = { 0, 3 },
								turns = 1.5,
								phase = 30,
								tilt = 15,
								bank = -20,
								ease = "cubicInOut",
								keys = 16,
							},
							echo = { count = 2, lag = 0.04, fade = 0.4, shrink = 0.95 },
						},
					},
				}
				local expanded, techIssues = VfxCompose.expand(preset)
				check.equal(#techIssues, 0)
				check.equal(#expanded.layers, 3) -- main + 2 echoes
				local main = expanded.layers[1]
				check.equal(main.orbit, nil)
				check.equal(#main.move, 16)
				check.equal(#main.rotate, 16)
				check.equal(main.move[1][1], 0)
				check.equal(main.move[16][1], 1)
				check.equal(main.rotate[1][1], 0)
				check.equal(main.rotate[16][1], 1)
				-- bank applied to Z roll
				check.is_true(math.abs(main.rotate[1][2][3] - -20) < 0.2)
				-- echoes inherit expanded move & rotate
				check.equal(#expanded.layers[2].move, 16)
				check.equal(#expanded.layers[2].rotate, 16)

				-- Expanded preset validates cleanly with 0 issues
				local valIssues = VfxValidate3.preset("orbit_ok", expanded, {})
				check.equal(#valIssues, 0)

				-- Conflicts & invalid usage report errors
				local _, errKind = VfxCompose.expand({
					version = 3,
					duration = 1,
					layers = { { name = "bad", kind = "light", life = 1, orbit = { radius = 2, turns = 1 } } },
				})
				check.equal(#errKind, 1)
				local _, errMove = VfxCompose.expand({
					version = 3,
					duration = 1,
					layers = {
						{
							name = "bad2",
							kind = "mesh",
							shape = "ring",
							life = 1,
							move = { 0, 1, 0 },
							orbit = { radius = 2, turns = 1 },
						},
					},
				})
				check.equal(#errMove, 1)
				local _, errEase = VfxCompose.expand({
					version = 3,
					duration = 1,
					layers = {
						{
							name = "bad3",
							kind = "mesh",
							shape = "ring",
							life = 1,
							orbit = { radius = 2, turns = 1, ease = "nope" },
						},
					},
				})
				check.equal(#errEase, 1)
			end
		)

		test.case(
			"VfxValidate3 validates eased keyframes, animated mesh.rotate, dynamic beam, and decal.spin",
			function()
				local textures = { soft_glow = { id = "rbxassetid://1" } }
				local good = {
					version = 3,
					duration = 2.0,
					layers = {
						{
							name = "m_anim",
							kind = "mesh",
							shape = "flame",
							at = 0,
							life = 1.5,
							scale = { { 0, 0.2, "anticipate" }, { 0.3, 1.4, "backOut" }, { 1, 1.0 } },
							rotate = { { 0, { 0, 0, 0 }, "cubicOut" }, { 1, { 15, 220, -10 } } },
							color = { { 0, { 255, 200, 100 }, "expoOut" }, { 1, { 180, 40, 255 } } },
						},
						{
							name = "b_dyn",
							kind = "beam",
							at = 0.1,
							life = 1.2,
							from = { 0, 2, 0 },
							to = { 0, 2, -10 },
							fromMove = { { 0, { 0, 0, 0 }, "smooth" }, { 1, { 1, 0.5, 0 } } },
							toMove = { { 0, { 0, 0, 0 }, "expoOut" }, { 1, { -1.5, 1, -2 } } },
							curve = { { 0, { 0, 0 }, "backOut" }, { 0.5, { 4, -4 }, "cubicIn" }, { 1, { 0, 0 } } },
							color = { { 0, { 100, 220, 255 }, "quadOut" }, { 1, { 255, 255, 255 } } },
						},
						{
							name = "d_spin",
							kind = "decal",
							texture = "soft_glow",
							at = 0,
							life = 1.5,
							spin = { { 0, 0, "expoOut" }, { 0.5, 240, "cubicIn" }, { 1, 20 } },
						},
					},
				}
				local issues = VfxValidate3.preset("v33_anim_ok", good, textures)
				check.equal(#issues, 0)

				-- Unknown keyframe ease rejected
				local badEase = {
					version = 3,
					duration = 2.0,
					layers = {
						{
							name = "bad_ease",
							kind = "mesh",
							shape = "ring",
							at = 0,
							life = 1,
							scale = { { 0, 1, "made_up_ease" }, { 1, 2 } },
						},
					},
				}
				local foundBadEase = false
				for _, iss in VfxValidate3.preset("bad_ease", badEase, textures) do
					if iss.severity == "error" and string.find(iss.message, "unknown keyframe ease", 1, true) then
						foundBadEase = true
					end
				end
				check.is_true(foundBadEase)
			end
		)

		test.case("VfxStage and StageSpriteBeam wire animated rotate, dynamic beam, and decal spin", function()
			local stageSrc = fs.readFile("src/kit/VfxStage.luau")
			local beamSrc = fs.readFile("src/kit/vfx/StageSpriteBeam.luau")
			check.is_true(string.find(stageSrc, "frameAt(el.point, el.aim, el.rotate, u)", 1, true) ~= nil)
			check.is_true(string.find(stageSrc, "VfxStageMath.vec2At(el.curve", 1, true) ~= nil)
			check.is_true(string.find(stageSrc, "el.fromMove", 1, true) ~= nil)
			check.is_true(string.find(stageSrc, "el.toMove", 1, true) ~= nil)
			check.is_true(string.find(stageSrc, "VfxStageMath.decalSpinAngle(el.spin", 1, true) ~= nil)
			check.is_true(string.find(beamSrc, "ColorSequence.new(col)", 1, true) ~= nil)
			-- fromMove/toMove evaluated BEFORE raycast wall clamp
			local movePos = string.find(stageSrc, "el.fromMove", 1, true)
			local rayPos = string.find(stageSrc, "VfxInteract.traceBeam", 1, true)
			check.is_true(movePos ~= nil and rayPos ~= nil and movePos < rayPos)
		end)
	end)
end
