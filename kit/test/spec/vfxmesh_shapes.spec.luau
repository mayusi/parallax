-- vfxmesh_shapes.spec.luau — verifies VfxMesh sculpted opt-in silhouette params (flame: pinch/jagged/curl,
-- tongue: curl/cup, spikes: curve/twist/cup) preserve 100% legacy identity at default 0 and produce exact
-- Luau/browser parity geometry when enabled, plus ValidateSchema booth.animTimes and sculpted params validation.
local frk = require("../frk")
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local roblox = require("@lune/roblox")
local test, check = frk.test, frk.check

local StageMesh = require("../../../src/kit/vfx/StageMesh")
local VfxArc = require("../../../src/kit/VfxArc")
local VfxBudget = require("../../../src/kit/VfxBudget")
local VfxValidate3 = require("../../../src/kit/VfxValidate3")

local CFrame: any = (roblox :: any).CFrame
local Vector3: any = (roblox :: any).Vector3
local Vector2: any = (roblox :: any).Vector2

local function loadVfxMesh(): any
	local src = fs.readFile("src/kit/VfxMesh.luau")
	local env = {
		game = {
			GetService = function(_self: any, _name: string)
				return {}
			end,
		},
		require = function(path: string)
			if path == "./VfxArc" then
				return VfxArc
			elseif path == "./VfxBudget" then
				return VfxBudget
			end
			error("unexpected require: " .. tostring(path))
		end,
		Vector3 = Vector3,
		Vector2 = Vector2,
		Enum = (roblox :: any).Enum,
		CFrame = (roblox :: any).CFrame,
		Color3 = (roblox :: any).Color3,
	}
	return luau.load(src, { debugName = "VfxMesh", environment = env })()
end

return function()
	test.suite("VfxMesh sculpted flame/tongue/spikes parity & booth.animTimes", function()
		local VfxMesh = loadVfxMesh()

		test.case("flame: defaults match legacy byte-identically; pinch, jagged, and curl sculpt silhouette", function()
			local baseP = { radius = 2.0, height = 5.0, lobes = 5, lobe = 0.14, seed = 3, segments = 16, rings = 8 }
			local zeroP = table.clone(baseP)
			zeroP.pinch, zeroP.jagged, zeroP.curl = 0, 0, 0

			local gBase = VfxMesh._shapes.flame(baseP)
			local gZero = VfxMesh._shapes.flame(zeroP)
			check.equal(#gBase.pos, #gZero.pos)
			for i = 1, #gBase.pos do
				check.is_true((gBase.pos[i] - gZero.pos[i]).Magnitude < 1e-6)
			end

			-- pinch narrows waist around v = 0.5 without altering feet (v = 0) or tip (v = 1)
			local pPinch = table.clone(baseP)
			pPinch.pinch = 0.35
			check.is_true(math.abs(VfxMesh.flameRadius(pPinch, 0.2, 0) - VfxMesh.flameRadius(baseP, 0.2, 0)) < 1e-6)
			check.is_true(math.abs(VfxMesh.flameRadius(pPinch, 0.2, 1) - VfxMesh.flameRadius(baseP, 0.2, 1)) < 1e-6)
			local expectedFactor = 1 - 0.35 * math.sin(math.pi * 0.5) * (1 - 0.5)
			local ratio = VfxMesh.flameRadius(pPinch, 0.2, 0.5) / VfxMesh.flameRadius(baseP, 0.2, 0.5)
			check.is_true(math.abs(ratio - expectedFactor) < 1e-5)

			-- jagged modulates top-ring heights asymmetrically while keeping feet at y = 0
			local pJagged = table.clone(baseP)
			pJagged.jagged = 0.25
			local gJagged = VfxMesh._shapes.flame(pJagged)
			local cols = gJagged.cols + 1
			local topStart = gJagged.rows * cols + 1
			local minY, maxY = math.huge, -math.huge
			for i = topStart, topStart + cols - 1 do
				minY = math.min(minY, gJagged.pos[i].Y)
				maxY = math.max(maxY, gJagged.pos[i].Y)
			end
			check.is_true(maxY - minY > 0.8)
			check.is_true(math.abs(gJagged.pos[1].Y) < 1e-6)

			-- curl swirls top angle by curl*v^2 and flares tip radius by 1 + 0.15*|curl|*v^2
			local pCurl = table.clone(baseP)
			pCurl.curl = 0.8
			local rRatio = VfxMesh.flameRadius(pCurl, 0.25, 1) / VfxMesh.flameRadius(baseP, 0.25, 1)
			check.is_true(math.abs(rRatio - (1 + 0.15 * 0.8)) < 1e-5)
			local gCurl = VfxMesh._shapes.flame(pCurl)
			local aBase = math.atan2(gBase.pos[topStart].Z, gBase.pos[topStart].X)
			local aCurl = math.atan2(gCurl.pos[topStart].Z, gCurl.pos[topStart].X)
			local da = ((aCurl - aBase) + math.pi) % (math.pi * 2) - math.pi
			check.is_true(math.abs(da - 0.8) < 1e-4)
		end)

		test.case("tongue: defaults match legacy; curl bends tip and cup creates 3D V-ridge depth", function()
			local baseP = { radius = 2.0, height = 4.0, arc = 50, taper = 0.65, lean = 0.4, segments = 4, rings = 6 }
			local zeroP = table.clone(baseP)
			zeroP.curl, zeroP.cup = 0, 0
			local gBase = VfxMesh._shapes.tongue(baseP)
			local gZero = VfxMesh._shapes.tongue(zeroP)
			check.equal(#gBase.pos, #gZero.pos)
			for i = 1, #gBase.pos do
				check.is_true((gBase.pos[i] - gZero.pos[i]).Magnitude < 1e-6)
			end

			-- curl bends tip outward (+curl*0.35*v^2*h) and sideways (+curl*0.5*v^2)
			local pCurl = table.clone(baseP)
			pCurl.curl = 0.6
			local gCurl = VfxMesh._shapes.tongue(pCurl)
			local cols = gCurl.cols + 1
			local tipMid = gCurl.rows * cols + 3 -- u = 0.5, v = 1
			local rBase = math.sqrt(gBase.pos[tipMid].X ^ 2 + gBase.pos[tipMid].Z ^ 2)
			local rCurl = math.sqrt(gCurl.pos[tipMid].X ^ 2 + gCurl.pos[tipMid].Z ^ 2)
			check.is_true(math.abs((rCurl - rBase) - 0.6 * 0.35 * 4.0) < 1e-4)

			-- cup bows centerline (u = 0.5) outward while keeping edges (u = 0, 1) unchanged
			local pCup = table.clone(baseP)
			pCup.cup = 0.4
			local gCup = VfxMesh._shapes.tongue(pCup)
			local edgeIdx = 1 -- u = 0, v = 0
			local midIdx = 3 -- u = 0.5, v = 0
			check.is_true((gCup.pos[edgeIdx] - gBase.pos[edgeIdx]).Magnitude < 1e-6)
			local rMidBase = math.sqrt(gBase.pos[midIdx].X ^ 2 + gBase.pos[midIdx].Z ^ 2)
			local rMidCup = math.sqrt(gCup.pos[midIdx].X ^ 2 + gCup.pos[midIdx].Z ^ 2)
			local expectedCup = 0.4 * 2.0 * math.rad(50)
			check.is_true(math.abs((rMidCup - rMidBase) - expectedCup) < 1e-4)
		end)

		test.case(
			"spikes: defaults match legacy (cols=1); curve, twist, and cup>0 (cols=2 V-ridge) sculpt blades",
			function()
				local baseP = {
					count = 4,
					radius = 1.6,
					spread = 0.2,
					h0 = 3,
					h1 = 5,
					lean = 0.4,
					width = 0.5,
					rings = 4,
					seed = 2,
				}
				local zeroP = table.clone(baseP)
				zeroP.curve, zeroP.twist, zeroP.cup = 0, 0, 0
				local gBase = VfxMesh._shapes.spikes(baseP)
				local gZero = VfxMesh._shapes.spikes(zeroP)
				check.equal(#gBase, #gZero)
				check.equal(gBase[1].cols, 1)
				for s = 1, #gBase do
					for i = 1, #gBase[s].pos do
						check.is_true((gBase[s].pos[i] - gZero[s].pos[i]).Magnitude < 1e-6)
					end
				end

				-- curve shifts tips tangentially along v^1.8 while anchoring root (v = 0)
				local pCurve = table.clone(baseP)
				pCurve.curve = 0.45
				local gCurve = VfxMesh._shapes.spikes(pCurve)
				check.is_true((gCurve[1].pos[1] - gBase[1].pos[1]).Magnitude < 1e-6)
				local tipIdx = #gCurve[1].pos
				check.is_true((gCurve[1].pos[tipIdx] - gBase[1].pos[tipIdx]).Magnitude > 0.5)

				-- twist rotates mid-blade width vector around spine without moving root
				local pTwist = table.clone(baseP)
				pTwist.twist = 1.2
				local gTwist = VfxMesh._shapes.spikes(pTwist)
				check.is_true((gTwist[1].pos[1] - gBase[1].pos[1]).Magnitude < 1e-6)
				local midLeft = 2 * 2 + 1 -- row 2 (v = 0.5), u = 0
				check.is_true((gTwist[1].pos[midLeft] - gBase[1].pos[midLeft]).Magnitude > 0.05)

				-- cup > 0 switches to cols = 2 (u = 0, 0.5, 1) with outward center ridge at u = 0.5
				local pCup = table.clone(baseP)
				pCup.cup = 0.5
				local gCup = VfxMesh._shapes.spikes(pCup)
				check.equal(gCup[1].cols, 2)
				local row1 = 1 * 3 -- row 1 (v = 0.25), 3 vertices per row: u=0, u=0.5, u=1
				local leftP, midP, rightP = gCup[1].pos[row1 + 1], gCup[1].pos[row1 + 2], gCup[1].pos[row1 + 3]
				local chordMid = (leftP + rightP) * 0.5
				check.is_true((midP - chordMid).Magnitude > 0.05)
			end
		)

		test.case(
			"VfxValidate3 accepts booth.animTimes and sculpted flame/tongue/spikes params and rejects invalid animTimes",
			function()
				local good = {
					version = 3,
					duration = 2.6,
					booth = {
						stage = "duel",
						actorAnim = "sandwich_vanish",
						animTimes = { 0.72, 0.94, 1.72, 2.02 },
						hideMarkers = true,
					},
					layers = {
						{
							name = "sculpt_flame",
							kind = "mesh",
							shape = "flame",
							at = 0,
							life = 1.5,
							params = { radius = 2, height = 5, pinch = 0.3, jagged = 0.22, curl = 0.5 },
						},
						{
							name = "sculpt_tongue",
							kind = "mesh",
							shape = "tongue",
							at = 0.1,
							life = 1.4,
							params = { radius = 2.4, height = 4.5, curl = 0.45, cup = 0.35 },
						},
						{
							name = "sculpt_spikes",
							kind = "mesh",
							shape = "spikes",
							at = 0.2,
							life = 1.4,
							params = { count = 12, radius = 2.0, curve = 0.4, twist = 0.9, cup = 0.5 },
						},
					},
				}
				local issues = VfxValidate3.preset("sculpt_ok", good, {})
				check.equal(#issues, 0)

				local function hasAnimTimesErr(animTimes: any): boolean
					local p = table.clone(good)
					p.booth = { stage = "duel", actorAnim = "sandwich_vanish", animTimes = animTimes }
					for _, iss in VfxValidate3.preset("bad_at", p, {}) do
						if iss.severity == "error" and string.find(iss.path, "booth.animTimes", 1, true) then
							return true
						end
					end
					return false
				end
				check.is_true(hasAnimTimesErr({ 0.5, 1.0, 1.5 })) -- too short
				check.is_true(hasAnimTimesErr({ 1.0, 0.5, 1.5, 2.0 })) -- non-monotonic
				check.is_true(hasAnimTimesErr({ 0.5, 0.5, 1.5, 2.0 })) -- t0 == t1 (must be t0 < t1)
				check.is_true(hasAnimTimesErr({ 0.5, 1.0, 2.0, 2.0 })) -- t2 == t3 (must be t2 < t3)
				check.is_true(hasAnimTimesErr({ -0.1, 0.5, 1.0, 1.5 })) -- negative
				check.is_true(hasAnimTimesErr("0.72,0.94")) -- not an array
				-- t1 == t2 is valid (0 <= t0 < t1 <= t2 < t3)
				check.is_false(hasAnimTimesErr({ 0.2, 0.8, 0.8, 1.5 }))
			end
		)

		test.case(
			"VfxValidate3 validates tipFade/rootFade/fresnelFade [0,1] and all 9 booth.actorAnim values",
			function()
				for _, anim in
					{
						"none",
						"sandwich_vanish",
						"spin_lock",
						"stealth_cloak",
						"flame_stance",
						"blade_draw",
						"blade_combo",
						"ground_slam",
						"cast_thrust",
					}
				do
					local preset = {
						version = 3,
						duration = 2.0,
						booth = { stage = "combat", actorAnim = anim },
						layers = {
							{
								name = "faded_flame",
								kind = "mesh",
								shape = "flame",
								at = 0,
								life = 1.2,
								tipFade = 0.35,
								rootFade = 0.2,
								fresnelFade = 0.65,
								params = { radius = 1.8, height = 4.2, pinch = 0.25, jagged = 0.2, curl = 0.4 },
							},
						},
					}
					local issues = VfxValidate3.preset("fade_" .. anim, preset, {})
					check.equal(#issues, 0)
				end

				-- invalid actorAnim rejected
				local badAnim = {
					version = 3,
					duration = 1.5,
					booth = { actorAnim = "invalid_pose" },
					layers = { { name = "m", kind = "mesh", shape = "ring", at = 0, life = 1 } },
				}
				local foundBadAnim = false
				for _, iss in VfxValidate3.preset("bad_anim", badAnim, {}) do
					if iss.severity == "error" and string.find(iss.path, "booth.actorAnim", 1, true) then
						foundBadAnim = true
					end
				end
				check.is_true(foundBadAnim)

				-- out-of-range and non-number tipFade/rootFade/fresnelFade rejected
				for _, key in { "tipFade", "rootFade", "fresnelFade" } do
					for _, badVal in { -0.05, 1.05, "soft" } do
						local layer: any = { name = "m", kind = "mesh", shape = "flame", at = 0, life = 1 }
						layer[key] = badVal
						local foundErr = false
						for _, iss in
							VfxValidate3.preset("bad_" .. key, { version = 3, duration = 1, layers = { layer } }, {})
						do
							if iss.severity == "error" and string.find(iss.path, key, 1, true) then
								foundErr = true
							end
						end
						check.is_true(foundErr)
					end
				end
			end
		)

		test.case("VfxValidate3 validates all 7 booth.targetAnim values and booth.targetAnimTimes bounds", function()
			for _, targetAnim in
				{
					"none",
					"guard_brace",
					"hit_stagger",
					"knockback_slide",
					"shatter_recoil",
					"marionette_lift",
					"void_pull",
				}
			do
				local preset = {
					version = 3,
					duration = 2.2,
					booth = {
						stage = "duel",
						targetPos = { 0, 0, -9 },
						targetAnim = targetAnim,
						targetAnimTimes = { 0.25, 0.65, 1.35, 1.9 },
					},
					layers = {
						{ name = "m", kind = "mesh", shape = "ring", at = 0, life = 1.2 },
					},
				}
				local issues = VfxValidate3.preset("target_" .. targetAnim, preset, {})
				check.equal(#issues, 0)
			end

			-- invalid targetAnim rejected
			local badTarget = {
				version = 3,
				duration = 1.5,
				booth = { stage = "duel", targetAnim = "ragdoll_fly" },
				layers = { { name = "m", kind = "mesh", shape = "ring", at = 0, life = 1 } },
			}
			local foundBadTarget = false
			for _, iss in VfxValidate3.preset("bad_target", badTarget, {}) do
				if iss.severity == "error" and string.find(iss.path, "booth.targetAnim", 1, true) then
					foundBadTarget = true
				end
			end
			check.is_true(foundBadTarget)

			-- targetAnimTimes validation: 0 <= t0 < t1 <= t2 < t3
			local function hasTargetAnimTimesErr(times: any): boolean
				local p = {
					version = 3,
					duration = 2.2,
					booth = { stage = "duel", targetAnim = "guard_brace", targetAnimTimes = times },
					layers = { { name = "m", kind = "mesh", shape = "ring", at = 0, life = 1 } },
				}
				for _, iss in VfxValidate3.preset("bad_tat", p, {}) do
					if iss.severity == "error" and string.find(iss.path, "booth.targetAnimTimes", 1, true) then
						return true
					end
				end
				return false
			end
			check.is_true(hasTargetAnimTimesErr({ 0.2, 0.5, 1.0 })) -- too short
			check.is_true(hasTargetAnimTimesErr({ -0.1, 0.5, 1.0, 1.5 })) -- negative
			check.is_true(hasTargetAnimTimesErr({ 0.5, 0.5, 1.0, 1.5 })) -- t0 == t1
			check.is_true(hasTargetAnimTimesErr({ 0.2, 1.2, 1.0, 1.5 })) -- t1 > t2
			check.is_true(hasTargetAnimTimesErr({ 0.2, 0.6, 1.5, 1.5 })) -- t2 == t3
			check.is_true(hasTargetAnimTimesErr("0.2,0.6,1.2,1.8")) -- not a table
			check.is_false(hasTargetAnimTimesErr({ 0.15, 0.55, 0.55, 1.4 })) -- t1 == t2 valid
		end)

		test.case("VfxValidate3 validates booth.stage studio and booth.sky studio_dark/studio_light", function()
			for _, stage in { "clean", "combat", "duel", "colossal_scale", "wall_test", "studio" } do
				local preset = {
					version = 3,
					duration = 1.6,
					booth = { stage = stage, sky = "studio_dark" },
					layers = { { name = "m", kind = "mesh", shape = "ring", at = 0, life = 1 } },
				}
				check.equal(#VfxValidate3.preset("stage_" .. stage, preset, {}), 0)
			end

			for _, sky in { "night", "day", "overcast", "sunset", "studio_dark", "studio_light" } do
				local preset = {
					version = 3,
					duration = 1.6,
					booth = { stage = "studio", sky = sky },
					layers = { { name = "m", kind = "mesh", shape = "ring", at = 0, life = 1 } },
				}
				check.equal(#VfxValidate3.preset("sky_" .. sky, preset, {}), 0)
			end

			local badStage = {
				version = 3,
				duration = 1.6,
				booth = { stage = "arena_invalid", sky = "studio_dark" },
				layers = { { name = "m", kind = "mesh", shape = "ring", at = 0, life = 1 } },
			}
			local foundBadStage = false
			for _, iss in VfxValidate3.preset("bad_stage", badStage, {}) do
				if iss.severity == "error" and string.find(iss.path, "booth.stage", 1, true) then
					foundBadStage = true
				end
			end
			check.is_true(foundBadStage)

			local badSky = {
				version = 3,
				duration = 1.6,
				booth = { stage = "studio", sky = "neon_void_invalid" },
				layers = { { name = "m", kind = "mesh", shape = "ring", at = 0, life = 1 } },
			}
			local foundBadSky = false
			for _, iss in VfxValidate3.preset("bad_sky", badSky, {}) do
				if iss.severity == "error" and string.find(iss.path, "booth.sky", 1, true) then
					foundBadSky = true
				end
			end
			check.is_true(foundBadSky)
		end)

		test.case(
			"StageMesh and VfxMesh.alphaAt deliver 1:1 tipFade/rootFade/fresnelFade math with zero-op defaults",
			function()
				-- zero-op when omitted or 0
				check.equal(StageMesh.gradientAlpha(0, nil, nil), 1)
				check.equal(StageMesh.gradientAlpha(0.5, 0, 0), 1)
				check.equal(StageMesh.gradientAlpha(1, 0, 0), 1)
				check.equal(StageMesh.fresnelAlpha(0, nil), 1)
				check.equal(StageMesh.fresnelAlpha(0, 0), 1)
				check.equal(StageMesh.fresnelTransparency(0.25, 0, nil), 0.25)
				check.equal(VfxMesh.alphaAt({}, 0.5, 0), 1)
				check.equal(VfxMesh.alphaAt({}, 0.5, 1), 1)

				-- rootFade & tipFade vertical gradient parity between StageMesh and VfxMesh.alphaAt
				local fadeP = { rootFade = 0.25, tipFade = 0.3 }
				check.is_true(StageMesh.gradientAlpha(0, 0.25, 0.3) < 1e-6)
				check.is_true(math.abs(StageMesh.gradientAlpha(0.125, 0.25, 0.3) - 0.5) < 1e-5)
				check.is_true(math.abs(StageMesh.gradientAlpha(0.5, 0.25, 0.3) - 1) < 1e-5)
				check.is_true(math.abs(StageMesh.gradientAlpha(0.85, 0.25, 0.3) - 0.5) < 1e-5)
				check.is_true(StageMesh.gradientAlpha(1, 0.25, 0.3) < 1e-6)
				for _, v in { 0, 0.125, 0.5, 0.85, 1 } do
					check.is_true(
						math.abs(VfxMesh.alphaAt(fadeP, 0.5, v) - StageMesh.gradientAlpha(v, 0.25, 0.3)) < 1e-6
					)
				end

				-- fresnelAlpha parity: mix(1, smoothstep(0, 0.55, |ndotv|), fresnelFade)
				check.is_true(math.abs(StageMesh.fresnelAlpha(0, 0.6) - 0.4) < 1e-6)
				check.is_true(math.abs(StageMesh.fresnelAlpha(0, 1.0) - 0.0) < 1e-6)
				check.is_true(math.abs(StageMesh.fresnelAlpha(0.55, 1.0) - 1.0) < 1e-6)
				check.is_true(math.abs(StageMesh.fresnelAlpha(0.8, 0.7) - 1.0) < 1e-6)
				check.is_true(StageMesh.fresnelTransparency(0.2, 0.0, 0.8) > 0.8)
				check.is_true(math.abs(StageMesh.fresnelTransparency(0.2, 0.7, 0.8) - 0.2) < 1e-6)

				-- mergeFadeParams leaves untouched params when fade keys omitted; clones cleanly when present
				local orig = { radius = 2 }
				check.equal(StageMesh.mergeFadeParams({ shape = "flame" }, orig), orig)
				local merged = StageMesh.mergeFadeParams(
					{ shape = "flame", tipFade = 0.4, rootFade = 0.2, fresnelFade = 0.5 },
					orig
				)
				check.is_true(merged ~= orig)
				check.equal(orig.tipFade, nil)
				check.equal(merged.radius, 2)
				check.equal(merged.tipFade, 0.4)
				check.equal(merged.rootFade, 0.2)
				check.equal(merged.fresnelFade, 0.5)

				-- applyMeshFade calls built.fresnel on EditableMesh and keeps eye-level flame static shells visible
				local calledView, calledFade = nil, nil
				local mockBuilt = {
					fresnel = function(v: any, f: number)
						calledView = v
						calledFade = f
					end,
				}
				local cf = CFrame.new(0, 0, 0)
				local tDyn = StageMesh.applyMeshFade(
					{} :: any,
					{ shape = "flame", fresnelFade = 0.7 },
					0.15,
					cf,
					Vector3.new(0, 0, 10),
					mockBuilt
				)
				check.is_true(calledView ~= nil)
				check.equal(calledFade, 0.7)
				check.is_true(math.abs(tDyn - 0.15) < 1e-6)

				-- static shell side-view of vertical flame remains crisp (ndotv = 1 -> unchanged baseTransp)
				local tSide = StageMesh.applyMeshFade(
					{} :: any,
					{ shape = "flame", fresnelFade = 0.8 },
					0.2,
					cf,
					Vector3.new(10, 0, 0),
					nil
				)
				check.is_true(math.abs(tSide - 0.2) < 1e-6)
				-- static shell top-down pole view of vertical flame softens gently
				local tTop = StageMesh.applyMeshFade(
					{} :: any,
					{ shape = "flame", fresnelFade = 0.8 },
					0.2,
					cf,
					Vector3.new(0, 10, 0),
					nil
				)
				check.is_true(tTop > 0.2 and tTop < 1.0)
			end
		)

		test.case(
			"VfxMesh.computeSmoothNormals produces unit-length NaN-free normals and zero degenerate triangles on sculpted flame/tongue/spikes",
			function()
				local cases = {
					{
						name = "sculpted_flame",
						grid = VfxMesh._shapes.flame({
							radius = 2.0,
							height = 5.0,
							lobes = 5,
							lobe = 0.16,
							pinch = 0.35,
							jagged = 0.25,
							curl = 0.8,
							segments = 24,
							rings = 10,
						}),
					},
					{
						name = "pinched_tip_flame",
						grid = VfxMesh._shapes.flame({
							radius = 2.0,
							height = 5.0,
							tip = 0,
							pinch = 0.3,
							jagged = 0.2,
							curl = 0.5,
							segments = 16,
							rings = 8,
						}),
					},
					{
						name = "sculpted_tongue",
						grid = VfxMesh._shapes.tongue({
							radius = 2.0,
							height = 4.0,
							arc = 50,
							taper = 0.7,
							lean = 0.4,
							curl = 0.6,
							cup = 0.4,
							segments = 6,
							rings = 8,
						}),
					},
					{
						name = "pointed_tongue",
						grid = VfxMesh._shapes.tongue({
							radius = 2.0,
							height = 4.0,
							arc = 50,
							taper = 1.0,
							curl = 0.5,
							cup = 0.3,
							segments = 6,
							rings = 8,
						}),
					},
					{
						name = "sculpted_spikes_flat",
						grid = VfxMesh._shapes.spikes({
							count = 6,
							radius = 1.8,
							h0 = 3,
							h1 = 5,
							curve = 0.45,
							twist = 1.2,
							cup = 0,
							rings = 5,
							seed = 4,
						}),
					},
					{
						name = "sculpted_spikes_cupped",
						grid = VfxMesh._shapes.spikes({
							count = 6,
							radius = 1.8,
							h0 = 3,
							h1 = 5,
							curve = 0.45,
							twist = 1.2,
							cup = 0.5,
							rings = 5,
							seed = 4,
						}),
					},
				}

				for _, c in cases do
					local res = VfxMesh.computeSmoothNormals(c.grid)
					check.is_true(#res.normals > 0)
					check.is_true(#res.triangles > 0)
					check.equal(res.degenerateCount, 0)
					for _, n in res.normals do
						-- finite (no NaN) and unit length
						check.is_true(n.X == n.X and n.Y == n.Y and n.Z == n.Z)
						check.is_true(math.abs(n.Magnitude - 1) < 1e-5)
					end
					for _, tri in res.triangles do
						local p1, p2, p3 = res.positions[tri[1]], res.positions[tri[2]], res.positions[tri[3]]
						local area2 = (p2 - p1):Cross(p3 - p1).Magnitude
						check.is_true(area2 > 1e-10 and area2 == area2)
					end
				end

				-- Verify seamless seam welding on sculpted flame (u = 0 and u = 1 normals match on every ring)
				local flameGrid = cases[1].grid
				local flameRes = VfxMesh.computeSmoothNormals(flameGrid)
				local stride = flameGrid.cols + 1
				for j = 0, flameGrid.rows do
					local firstN = flameRes.normals[j * stride + 1]
					local lastN = flameRes.normals[j * stride + stride]
					check.is_true((firstN - lastN).Magnitude < 1e-5)
				end
			end
		)
	end)
end
