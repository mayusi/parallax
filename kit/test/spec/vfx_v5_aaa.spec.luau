-- vfx_v5_aaa.spec.luau — verifies Parallax VFX v5.0 AAA Luau parity:
-- VfxTech.stepSpring, VfxTech.evalCatmullRom3, VfxTech.chainLinks (alternating 90-deg Bishop frames),
-- StageMesh (evalColorRamp, evalAlphaCutout, applyRefractGlass), StageEmitter (evalBreathe, stepVecSpring,
-- extractSpineFrame, resolveEmitAlongCF), VfxValidate3 v5.0 schema parity, and VfxStage runtime wiring.
local frk = require("../frk")
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local roblox = require("@lune/roblox")
local test, check = frk.test, frk.check

local StageMesh = require("../../../src/kit/vfx/StageMesh")
local VfxShells = require("../../../src/kit/VfxShells")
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

local function loadStageEmitter(stageHelpers: any): any
	local src = fs.readFile("src/kit/vfx/StageEmitter.luau")
	local env = {
		require = function(path: string)
			if path == "./StageHelpers" then
				return stageHelpers
			elseif path == "../VfxShells" then
				return VfxShells
			elseif path == "../VfxTech" then
				return VfxTech
			end
			error("unexpected require: " .. tostring(path))
		end,
		Vector3 = (roblox :: any).Vector3,
		CFrame = (roblox :: any).CFrame,
		Color3 = (roblox :: any).Color3,
		Enum = (roblox :: any).Enum,
		typeof = (roblox :: any).typeof,
	}
	return luau.load(src, { debugName = "StageEmitter", environment = env })()
end

return function()
	test.suite("v5.0 AAA Luau Parity (spring, Catmull-Rom, chainLinks, shaders, refract, emitAlong)", function()
		test.case("VfxTech.stepSpring converges with underdamped overshoot and stays unconditionally stable", function()
			-- Underdamped scalar spring (freq=3, damp=0.35, response=0.5) overshoots > 1.0 then settles at 1.0
			local pos, vel = 0, 0
			local peak = 0
			for _ = 1, 180 do
				pos, vel = VfxTech.stepSpring(pos, vel, 1.0, 1 / 60, 3.0, 0.35, 0.5)
				peak = math.max(peak, pos)
			end
			check.is_true(peak > 1.15)
			check.is_true(math.abs(pos - 1.0) < 0.02)

			-- Vector3 table spring + large dt (0.05) stays finite & stable
			local vp, vv = { 0, 0, 0 }, { 0, 0, 0 }
			for _ = 1, 60 do
				vp, vv = VfxTech.stepSpring(vp, vv, { 4, -2, 6 }, 0.05, 8.0, 0.6, 0)
				check.is_true(vp[1] == vp[1] and math.abs(vp[1]) < 20)
			end
			check.is_true(math.abs(vp[1] - 4) < 0.05)
			check.is_true(math.abs(vp[2] - -2) < 0.05)
			check.is_true(math.abs(vp[3] - 6) < 0.05)
		end)

		test.case("VfxTech.evalCatmullRom3 matches evalSpline 1:1 and preserves endpoints", function()
			local pts = { { 0, 1, 4 }, { 3, 4, 1 }, { -2, 5, -3 }, { 0, 2, -6 } }
			for step = 0, 10 do
				local u = step / 10
				local a = VfxTech.evalCatmullRom3(pts, u)
				local b = VfxTech.evalSpline(pts, u, false, 0.5)
				check.is_true(math.abs(a[1] - b[1]) < 1e-6)
				check.is_true(math.abs(a[2] - b[2]) < 1e-6)
				check.is_true(math.abs(a[3] - b[3]) < 1e-6)
			end
			local p0 = VfxTech.evalCatmullRom3(pts, 0)
			local p1 = VfxTech.evalCatmullRom3(pts, 1)
			check.is_true(math.abs(p0[3] - 4) < 1e-6)
			check.is_true(math.abs(p1[3] - -6) < 1e-6)
		end)

		test.case(
			"VfxTech.chainLinks places alternating 90-degree twisted Bishop-framed links along a 3D spine",
			function()
				local spine = {}
				for i = 0, 20 do
					local t = i / 20
					table.insert(spine, { math.sin(t * math.pi) * 2.0, t * 4.0, -t * 6.0 })
				end
				local links = VfxTech.chainLinks(spine, 0.45, true, 28)
				check.is_true(#links >= 10 and #links <= 28)
				-- Verify consecutive links have alternating ~90-degree roll twist (right vectors nearly orthogonal)
				for i = 2, #links do
					local rA, rB = links[i - 1].right, links[i].right
					local dot = math.abs(rA[1] * rB[1] + rA[2] * rB[2] + rA[3] * rB[3])
					check.is_true(dot < 0.25)
					check.is_true(type(links[i].position) == "table" and #links[i].position == 3)
					check.is_true(type(links[i].euler) == "table" and #links[i].euler == 3)
				end
				-- With twist90 = false, consecutive right vectors stay parallel (dot > 0.9)
				local untwisted = VfxTech.chainLinks(spine, 0.45, false, 28)
				for i = 2, #untwisted do
					local rA, rB = untwisted[i - 1].right, untwisted[i].right
					local dot = rA[1] * rB[1] + rA[2] * rB[2] + rA[3] * rB[3]
					check.is_true(dot > 0.9)
				end
			end
		)

		test.case("StageMesh v5.0 helpers: evalColorRamp, evalAlphaCutout, and applyRefractGlass", function()
			local palette = { hot = { 255, 220, 80 }, ember = { 240, 90, 20 }, ash = { 30, 20, 40 } }
			local ramp = { { 0, "ash" }, { 0.5, "ember" }, { 1, "hot" } }
			local c0 = StageMesh.evalColorRamp(ramp, 0, palette, VfxStageMath.rgbRaw)
			local cMid = StageMesh.evalColorRamp(ramp, 0.5, palette, VfxStageMath.rgbRaw)
			local c1 = StageMesh.evalColorRamp(ramp, 1, palette, VfxStageMath.rgbRaw)
			check.is_true(math.abs(c0[1] - 30 / 255) < 1e-4)
			check.is_true(math.abs(cMid[1] - 240 / 255) < 1e-4)
			check.is_true(math.abs(c1[1] - 1.0) < 1e-4)

			-- alphaCutout sweeps transparency cleanly and boosts edge color mid-progress
			local ac = {
				progress = { { 0, 0 }, { 1, 1 } },
				edgeWidth = 0.08,
				edgeColor = { 255, 200, 60 },
				edgeIntensity = 2.4,
			}
			local t0, _, b0 = StageMesh.evalAlphaCutout(
				ac,
				0,
				0.1,
				{ 0.1, 0.1, 0.2 },
				palette,
				VfxStageMath.numAt,
				VfxStageMath.rgbRaw
			)
			local tMid, rgbMid, bMid = StageMesh.evalAlphaCutout(
				ac,
				0.5,
				0.1,
				{ 0.1, 0.1, 0.2 },
				palette,
				VfxStageMath.numAt,
				VfxStageMath.rgbRaw
			)
			local t1, _, b1 = StageMesh.evalAlphaCutout(
				ac,
				1,
				0.1,
				{ 0.1, 0.1, 0.2 },
				palette,
				VfxStageMath.numAt,
				VfxStageMath.rgbRaw
			)
			check.is_true(math.abs(t0 - 0.1) < 1e-5)
			check.is_true(tMid > t0 and tMid < t1)
			check.is_true(math.abs(t1 - 1.0) < 1e-5)
			check.is_true(bMid > 2.0 and b0 < 1e-5 and b1 < 1e-5)
			check.is_true(rgbMid[1] > 0.6)

			-- applyRefractGlass configures Roblox Glass material & ~0.96 transparency
			local mockPart: any = { Material = nil, Transparency = 0, Reflectance = 0 }
			check.is_false(StageMesh.applyRefractGlass(mockPart, nil))
			check.is_true(StageMesh.applyRefractGlass(mockPart, { strength = 0.5, fresnel = 1.2 }))
			check.is_true(mockPart.Transparency >= 0.94 and mockPart.Transparency <= 0.99)
			check.is_true(mockPart.Reflectance > 0.1)
		end)

		test.case("StageEmitter v5.0 helpers: evalBreathe, extractSpineFrame, resolveEmitAlongCF", function()
			local StageHelpers = loadStageHelpers()
			local StageEmitter = loadStageEmitter(StageHelpers)

			-- breathe modulates along specified axis
			local br0 = StageEmitter.evalBreathe({ amp = 0.1, freq = 1.0, axis = { 1, 0, 1 } }, 0.25)
			check.is_true(math.abs(br0[1] - 1.1) < 1e-4)
			check.is_true(math.abs(br0[2] - 1.0) < 1e-4)
			check.is_true(math.abs(br0[3] - 1.1) < 1e-4)

			-- extractSpineFrame handles nested [[x,y,z], ...] (chain_whip_spine.json) with linear interpolation
			local seqData = {
				fps = 30,
				frames = {
					{ { 0, 0, 0 }, { 0, 1, 0 } },
					{ { 0, 0, 0 }, { 2, 1, 0 } },
				},
			}
			local midPts = StageEmitter.extractSpineFrame(seqData, 0.5 / 30, 30, false)
			check.equal(#midPts, 2)
			check.is_true(math.abs(midPts[2][1] - 1.0) < 1e-4)

			-- resolveEmitAlongCF picks head / spine / tail cleanly
			local cfA = (roblox :: any).CFrame.new(1, 0, 0)
			local cfB = (roblox :: any).CFrame.new(5, 0, 0)
			local cfC = (roblox :: any).CFrame.new(9, 0, 0)
			local spines = { whip = { { cframe = cfA }, { cframe = cfB }, { cframe = cfC } } }
			local headCF = StageEmitter.resolveEmitAlongCF(
				{ emitAlong = { layer = "whip", mode = "head" } },
				0.5,
				{},
				spines,
				cfA
			)
			local spineCF = StageEmitter.resolveEmitAlongCF(
				{ emitAlong = { layer = "whip", mode = "spine" } },
				0.5,
				{},
				spines,
				cfA
			)
			local tailCF = StageEmitter.resolveEmitAlongCF(
				{ emitAlong = { layer = "whip", mode = "tail" } },
				0.5,
				{},
				spines,
				cfA
			)
			check.is_true(math.abs(headCF.Position.X - 1) < 1e-5)
			check.is_true(math.abs(spineCF.Position.X - 5) < 1e-5)
			check.is_true(math.abs(tailCF.Position.X - 9) < 1e-5)
		end)

		test.case("VfxValidate3 accepts all v5.0 fields cleanly and rejects invalid values", function()
			local textures = {
				flow_curl_seamless = { id = "rbxassetid://1" },
				soft_glow = { id = "rbxassetid://2" },
			}
			local v5Preset = {
				version = 3,
				tier = "complex",
				duration = 3.0,
				booth = { stage = "studio", sky = "studio_dark", shutter = 0.5 },
				palette = { gold = { 255, 210, 80 }, obsidian = { 18, 20, 32 } },
				layers = {
					{
						name = "iron_whip",
						kind = "mesh",
						shape = "links",
						shell = "chain_link_forged",
						params = {
							seq = "chain_whip_spine",
							linkLength = 0.42,
							count = 28,
							fps = 30,
							loop = false,
							twist90 = true,
						},
						uvDistort = { map = "flow_curl_seamless", scroll = { 0.4, -0.2 }, strength = 0.15, scale = 2.0 },
						colorRamp = { { 0, "obsidian" }, { 0.5, { 180, 70, 20 } }, { 1, "gold" } },
						alphaCutout = {
							progress = { { 0, 0 }, { 0.8, 0 }, { 1, 1 } },
							edgeWidth = 0.08,
							edgeColor = "gold",
							edgeIntensity = 2.4,
						},
						depthFade = 0.8,
						spring = { freq = 4.0, damp = 0.45, response = 0.5, target = "scale" },
						breathe = { amp = 0.05, freq = 2.0, axis = { 1, 1, 1 } },
						at = 0,
						life = 2.5,
					},
					{
						name = "heat_refract",
						kind = "mesh",
						shape = "sphere",
						refract = { strength = 0.45, scale = 2.5, scroll = { 0.2, 0.5 }, fresnel = 1.4 },
						at = 0.2,
						life = 1.5,
					},
					{
						name = "spark_streaks",
						kind = "swarm",
						orientVelocity = true,
						stretch = 3.2,
						at = 0.3,
						life = 1.8,
						count = 30,
						lifetime = { 0.4, 0.8 },
					},
					{
						name = "whip_embers",
						kind = "sprite",
						texture = "soft_glow",
						emitAlong = { layer = "iron_whip", mode = "spine" },
						depthFade = 1.0,
						flowBlend = 0.6,
						litSmoke = { keyColor = "gold", shadowColor = "obsidian", rimStrength = 0.8 },
						at = 0.1,
						["for"] = 1.5,
						rate = 25,
						lifetime = { 0.3, 0.6 },
					},
				},
			}
			local issues = VfxValidate3.preset("v5_ok", v5Preset, textures)
			check.equal(#issues, 0)

			-- Invalid spring.target & out-of-range booth.shutter rejected
			local badPreset = {
				version = 3,
				duration = 2.0,
				booth = { shutter = 1.5 },
				layers = {
					{
						name = "m",
						kind = "mesh",
						shape = "ring",
						spring = { target = "color" },
						colorRamp = { { 0, { 255, 0, 0 } } }, -- needs >= 2 stops
						at = 0,
						life = 1.0,
					},
				},
			}
			local errs = 0
			for _, iss in VfxValidate3.preset("v5_bad", badPreset, textures) do
				if iss.severity == "error" then
					errs += 1
				end
			end
			check.is_true(errs >= 3)
		end)

		test.case("VfxStage wires StageEmitter links, spring, breathe, emitAlong, and color-over-length", function()
			local stageSrc = fs.readFile("src/kit/VfxStage.luau")
			check.is_true(string.find(stageSrc, "StageEmitter.buildLinksAssembly(", 1, true) ~= nil)
			check.is_true(string.find(stageSrc, "StageEmitter.stepVecSpring(", 1, true) ~= nil)
			check.is_true(string.find(stageSrc, "StageEmitter.evalBreathe(", 1, true) ~= nil)
			check.is_true(string.find(stageSrc, "StageEmitter.resolveEmitAlongCF(", 1, true) ~= nil)
		end)
	end)
end
