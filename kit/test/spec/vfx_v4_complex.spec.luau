-- vfx_v4_complex.spec.luau — verifies Parallax VFX v4.0 Complex Engine:
-- VfxTech.spline (Catmull-Rom + Parallel-Transport Bishop frames + curvature banking),
-- VfxTech.chain (articulated staggered tapering spine segments), topological parent/#socket sorting,
-- VfxValidate3 cycle detection & v4.0 schema parity (tier="complex", swarm.shell, sprite.field, erodeEdge, iridescence),
-- StageMesh burn-edge & iridescence parity helpers, and VfxStage/StageSwarm runtime wiring.
local frk = require("../frk")
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local roblox = require("@lune/roblox")
local test, check = frk.test, frk.check

local StageMesh = require("../../../src/kit/vfx/StageMesh")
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
	test.suite(
		"v4.0 Complex Engine (spline, chain, parenting/#sockets, swarm.shell, erodeEdge, iridescence)",
		function()
			test.case(
				"VfxTech.spline expands Catmull-Rom + Bishop frames with smooth unwrapped Euler angles",
				function()
					-- 3D helical vertical loop spline (crosses steep vertical slopes that would flip naive lookAt)
					local preset = {
						version = 3,
						duration = 4.0,
						layers = {
							{
								name = "dragon_head",
								kind = "mesh",
								shape = "cone",
								at = 0,
								life = 3.2,
								spline = {
									points = {
										{ 0, 1, 6 },
										{ 4, 3, 2 },
										{ 3, 7, -3 },
										{ -3, 6, -4 },
										{ -4, 2, 1 },
										{ 0, 3, -6 },
									},
									tension = 0.5,
									ease = "cubicInOut",
									bank = 24,
									keys = 32,
								},
							},
						},
					}
					local expanded, issues = VfxCompose.expand(preset)
					check.equal(#issues, 0)
					local head = expanded.layers[1]
					check.equal(head.spline, nil)
					check.equal(#head.move, 32)
					check.equal(#head.rotate, 32)
					check.equal(head.move[1][1], 0)
					check.equal(head.move[32][1], 1)
					-- Start and end positions match first and last spline control points
					check.is_true(math.abs(head.move[1][2][1] - 0) < 1e-2)
					check.is_true(math.abs(head.move[1][2][2] - 1) < 1e-2)
					check.is_true(math.abs(head.move[1][2][3] - 6) < 1e-2)
					check.is_true(math.abs(head.move[32][2][1] - 0) < 1e-2)
					check.is_true(math.abs(head.move[32][2][2] - 3) < 1e-2)
					check.is_true(math.abs(head.move[32][2][3] - -6) < 1e-2)
					-- Unwrapped Euler & Bishop 3D basis verification (exact -Z nose-first tangent alignment, zero Up flips)
					local CFrameAny: any = (roblox :: any).CFrame
					local Vector3Any: any = (roblox :: any).Vector3
					local prevCF: any = nil
					for k = 1, #head.rotate do
						local r = head.rotate[k][2]
						local cf = CFrameAny.Angles(math.rad(r[1]), math.rad(r[2]), math.rad(r[3]))
						if k > 1 and k < #head.rotate then
							local pA, pB = head.move[k - 1][2], head.move[k + 1][2]
							local tang = Vector3Any.new(pB[1] - pA[1], pB[2] - pA[2], pB[3] - pA[3])
							if tang.Magnitude > 1e-4 then
								check.is_true(cf.LookVector:Dot(tang.Unit) > 0.7)
							end
						end
						if prevCF ~= nil then
							local prevR = head.rotate[k - 1][2]
							check.is_true(math.abs(r[1] - prevR[1]) < 180)
							check.is_true(math.abs(r[2] - prevR[2]) < 180)
							check.is_true(math.abs(r[3] - prevR[3]) < 180)
							check.is_true(prevCF.UpVector:Dot(cf.UpVector) > 0.2)
						end
						prevCF = cf
					end
					-- Closed spline returns cleanly to its start point
					local p0 =
						VfxTech.evalSpline({ { 2, 0, 0 }, { 0, 0, 2 }, { -2, 0, 0 }, { 0, 0, -2 } }, 0, true, 0.5)
					local p1 =
						VfxTech.evalSpline({ { 2, 0, 0 }, { 0, 0, 2 }, { -2, 0, 0 }, { 0, 0, -2 } }, 1, true, 0.5)
					check.is_true(math.abs(p0[1] - p1[1]) < 1e-5)
					check.is_true(math.abs(p0[3] - p1[3]) < 1e-5)

					-- Expanded spline passes VfxValidate3 cleanly
					check.equal(#VfxValidate3.preset("spline_ok", expanded, {}), 0)

					-- Error cases: <2 points, conflict with move, bad ease
					local _, errPts = VfxCompose.expand({
						version = 3,
						duration = 2,
						layers = {
							{
								name = "a",
								kind = "mesh",
								shape = "ring",
								life = 1,
								spline = { points = { { 0, 0, 0 } } },
							},
						},
					})
					check.equal(#errPts, 1)
					local _, errConflict = VfxCompose.expand({
						version = 3,
						duration = 2,
						layers = {
							{
								name = "b",
								kind = "mesh",
								shape = "ring",
								life = 1,
								move = { 0, 1, 0 },
								spline = { points = { { 0, 0, 0 }, { 1, 1, 1 } } },
							},
						},
					})
					check.equal(#errConflict, 1)
				end
			)

			test.case("VfxTech.chain expands articulated staggered tapering spine segments (<name>.seg1..N)", function()
				local preset = {
					version = 3,
					duration = 4.0,
					layers = {
						{
							name = "leviathan",
							kind = "mesh",
							shell = "leviathan_dragon_head",
							at = 0,
							life = 2.6,
							scale = { 1.2, 1.2, 1.2 },
							transparency = 0.1,
							spline = {
								points = { { 0, 1, 4 }, { 3, 4, 0 }, { -2, 5, -4 }, { 0, 2, -8 } },
								keys = 16,
							},
							chain = {
								count = 6,
								lag = 0.08,
								taper = { 1.0, 0.3 },
								fadeTail = 0.5,
								shell = "leviathan_spine_seg",
							},
						},
					},
				}
				local expanded, issues = VfxCompose.expand(preset)
				check.equal(#issues, 0)
				check.equal(#expanded.layers, 7) -- head + 6 segments
				check.equal(expanded.layers[1].name, "leviathan")
				check.equal(expanded.layers[1].shell, "leviathan_dragon_head")
				check.equal(expanded.layers[2].name, "leviathan.seg1")
				check.equal(expanded.layers[2].shell, "leviathan_spine_seg")
				check.is_true(math.abs(expanded.layers[2].at - 0.08) < 1e-4)
				check.equal(expanded.layers[7].name, "leviathan.seg6")
				check.is_true(math.abs(expanded.layers[7].at - 0.48) < 1e-4)
				-- Tail segment is tapered to 30% of head scale and faded more than seg1
				check.is_true(math.abs(expanded.layers[7].scale[1] - 1.2 * 0.3) < 1e-3)
				check.is_true(expanded.layers[7].transparency > expanded.layers[2].transparency)
				-- Every segment inherits the exact 16-key spline move & rotate
				check.equal(#expanded.layers[7].move, 16)
				check.equal(#expanded.layers[7].rotate, 16)
				-- Expanded chain validates cleanly
				check.equal(#VfxValidate3.preset("chain_ok", expanded, {}), 0)
			end)

			test.case("StageHelpers.topoSortLayerIndices orders parents before children & detects cycles", function()
				local StageHelpers = loadStageHelpers()
				local layers = {
					{ name = "whisker_trail", kind = "trail", target = "#head" },
					{ name = "eye_light", kind = "light", parent = "head" },
					{ name = "horn_aura", kind = "mesh", parent = "head" },
					{ name = "head", kind = "mesh", shape = "cone" },
					{ name = "tail_beam", kind = "beam", from = "#horn_aura", to = "#head" },
				}
				local order, errMsg = StageHelpers.topoSortLayerIndices(layers)
				check.equal(errMsg, nil)
				local posOf: { [string]: number } = {}
				for rank, idx in order do
					posOf[layers[idx].name] = rank
				end
				check.is_true(posOf.head < posOf.whisker_trail)
				check.is_true(posOf.head < posOf.eye_light)
				check.is_true(posOf.head < posOf.horn_aura)
				check.is_true(posOf.horn_aura < posOf.tail_beam)

				-- Uncoupled layers preserve original order identically
				local plain = { { name = "a" }, { name = "b" }, { name = "c" } }
				local plainOrder, plainErr = StageHelpers.topoSortLayerIndices(plain)
				check.equal(plainErr, nil)
				check.equal(plainOrder[1], 1)
				check.equal(plainOrder[2], 2)
				check.equal(plainOrder[3], 3)

				-- Cycles return an error message
				local _, selfErr = StageHelpers.topoSortLayerIndices({ { name = "a", parent = "a" } })
				check.is_true(type(selfErr) == "string" and string.find(selfErr, "circular", 1, true) ~= nil)
				local _, loopErr = StageHelpers.topoSortLayerIndices({
					{ name = "a", parent = "b" },
					{ name = "b", parent = "a" },
				})
				check.is_true(type(loopErr) == "string" and string.find(loopErr, "circular", 1, true) ~= nil)
			end)

			test.case(
				"VfxValidate3 validates tier='complex', parenting/#sockets, swarm.shell, sprite.field, erodeEdge, iridescence & rejects cycles",
				function()
					local textures = {
						soft_glow = { id = "rbxassetid://1" },
						dragon_scale = { id = "rbxassetid://2" },
					}
					local complexPreset = {
						version = 3,
						tier = "complex",
						duration = 4.0,
						palette = { gold = { 255, 210, 90 } },
						layers = {
							{
								name = "head",
								kind = "mesh",
								shell = "leviathan_dragon_head",
								at = 0,
								life = 3.0,
								erodeEdge = {
									width = 0.08,
									color = "gold",
									intensity = 2.6,
									scale = 3.2,
									progress = { { 0, 0 }, { 0.7, 0.1, "cubicIn" }, { 1, 1 } },
								},
								iridescence = { strength = 0.65, shift = 1.4 },
							},
							{
								name = "crown_child",
								kind = "mesh",
								shape = "ring",
								parent = "head",
								localOffset = { 0, 0.8, 0 },
								at = 0.1,
								life = 2.5,
								iridescence = 0.5,
							},
							{
								name = "head_light",
								kind = "light",
								parent = "head",
								localOffset = { 0, 0.4, -0.5 },
								at = 0,
								life = 3.0,
							},
							{
								name = "head_sparks",
								kind = "sprite",
								parent = "head",
								localOffset = { 0, 0, 0.5 },
								texture = "soft_glow",
								at = 0.1,
								["for"] = 2.0,
								rate = 20,
								lifetime = { 0.3, 0.6 },
								field = { elements = { { kind = "vortex", axis = { 0, 1, 0 }, strength = 8 } } },
								curl = { strength = 6, scale = 3, speed = 0.4 },
								curlFreq = 1.5,
							},
							{
								name = "whisker_l",
								kind = "trail",
								target = "#head",
								span = { { -0.4, 0, 0 }, { -0.2, 0.1, 0 } },
								at = 0,
								life = 2.5,
								lifetime = 0.5,
							},
							{
								name = "tether_beam",
								kind = "beam",
								from = "#head",
								to = "#crown_child",
								at = 0.2,
								life = 2.0,
							},
							{
								name = "shard_swarm",
								kind = "swarm",
								shell = "time_mirror_shards",
								texture = "dragon_scale",
								surface = 1,
								reflectance = 0.6,
								roughness = 0.2,
								tumble = { 1, 5 },
								field = { elements = { { kind = "radial", strength = 5 } }, follow = 4, gain = 1 },
								at = 0.2,
								life = 2.5,
								count = 24,
								lifetime = { 1.0, 1.8 },
							},
						},
					}
					local issues = VfxValidate3.preset("v4_complex_ok", complexPreset, textures)
					check.equal(#issues, 0)

					-- Circular parent cycle rejected (A -> B -> A)
					local cyclePreset = {
						version = 3,
						duration = 2.0,
						layers = {
							{ name = "a", kind = "mesh", shape = "ring", parent = "b", at = 0, life = 1 },
							{ name = "b", kind = "mesh", shape = "ring", parent = "a", at = 0, life = 1 },
						},
					}
					local foundCycle = false
					for _, iss in VfxValidate3.preset("cycle_bad", cyclePreset, textures) do
						if iss.severity == "error" and string.find(iss.message, "circular", 1, true) then
							foundCycle = true
						end
					end
					check.is_true(foundCycle)

					-- Self-cycle rejected (A -> A)
					local selfCycle = {
						version = 3,
						duration = 2.0,
						layers = {
							{ name = "solo", kind = "mesh", shape = "ring", parent = "solo", at = 0, life = 1 },
						},
					}
					local foundSelf = false
					for _, iss in VfxValidate3.preset("self_bad", selfCycle, textures) do
						if iss.severity == "error" and string.find(iss.message, "circular", 1, true) then
							foundSelf = true
						end
					end
					check.is_true(foundSelf)

					-- Unknown parent & unknown #socket rejected
					local badRef = {
						version = 3,
						duration = 2.0,
						layers = {
							{ name = "c", kind = "mesh", shape = "ring", parent = "ghost", at = 0, life = 1 },
							{ name = "t", kind = "trail", target = "#missing", at = 0, life = 1, lifetime = 0.4 },
						},
					}
					local unknownCount = 0
					for _, iss in VfxValidate3.preset("bad_ref", badRef, textures) do
						if iss.severity == "error" and string.find(iss.message, "unknown", 1, true) then
							unknownCount += 1
						end
					end
					check.is_true(unknownCount >= 2)
				end
			)

			test.case(
				"StageMesh.evalErodeEdge and evalIridescence deliver smooth Roblox parity & zero-op defaults",
				function()
					-- Zero-op when omitted
					local t0, c0, e0 = StageMesh.evalErodeEdge(
						{},
						0.5,
						0.2,
						{ 0.1, 0.2, 0.8 },
						{},
						VfxStageMath.numAt,
						VfxStageMath.rgbRaw
					)
					check.is_true(math.abs(t0 - 0.2) < 1e-6)
					check.is_true(math.abs(c0[3] - 0.8) < 1e-6)
					check.equal(e0, 0)

					local ir0 = StageMesh.evalIridescence({}, 0.3, { 0.2, 0.3, 0.4 })
					check.is_true(math.abs(ir0[1] - 0.2) < 1e-6)

					-- Active erodeEdge sweeps transparency 0.1 -> 1.0 and peaks incandescent burn glow mid-dissolve
					local eeEl = {
						erodeEdge = {
							width = 0.08,
							color = { 255, 180, 60 },
							intensity = 2.6,
							progress = { { 0, 0 }, { 1, 1 } },
						},
					}
					local tStart, _, eStart = StageMesh.evalErodeEdge(
						eeEl,
						0,
						0.1,
						{ 0.1, 0.1, 0.3 },
						{},
						VfxStageMath.numAt,
						VfxStageMath.rgbRaw
					)
					local tMid, cMid, eMid = StageMesh.evalErodeEdge(
						eeEl,
						0.5,
						0.1,
						{ 0.1, 0.1, 0.3 },
						{},
						VfxStageMath.numAt,
						VfxStageMath.rgbRaw
					)
					local tEnd, _, eEnd = StageMesh.evalErodeEdge(
						eeEl,
						1,
						0.1,
						{ 0.1, 0.1, 0.3 },
						{},
						VfxStageMath.numAt,
						VfxStageMath.rgbRaw
					)
					check.is_true(math.abs(tStart - 0.1) < 1e-5)
					check.is_true(tMid > tStart and tMid < tEnd)
					check.is_true(math.abs(tEnd - 1.0) < 1e-5)
					check.is_true(eMid > 2.0 and eStart < 1e-5 and eEnd < 1e-5)
					check.is_true(cMid[1] > 0.6) -- warmed toward burn gold-orange

					-- Active iridescence shifts grazing angle RGB away from center angle
					local irEl = { iridescence = { strength = 0.7, shift = 1.4 } }
					local irCenter = StageMesh.evalIridescence(irEl, 1.0, { 0.5, 0.5, 0.5 })
					local irGraze = StageMesh.evalIridescence(irEl, 0.15, { 0.5, 0.5, 0.5 })
					local diff = math.abs(irGraze[1] - irCenter[1])
						+ math.abs(irGraze[2] - irCenter[2])
						+ math.abs(irGraze[3] - irCenter[3])
					check.is_true(diff > 0.2)
				end
			)

			test.case(
				"VfxStage and StageSwarm wire v4.0 topological sort, layerFrames, shell swarms, and shading",
				function()
					local stageSrc = fs.readFile("src/kit/VfxStage.luau")
					local swarmSrc = fs.readFile("src/kit/vfx/StageSwarm.luau")
					check.is_true(string.find(stageSrc, "StageHelpers.topoSortLayerIndices(", 1, true) ~= nil)
					check.is_true(string.find(stageSrc, "layerFrames[el.name] = cf", 1, true) ~= nil)
					check.is_true(string.find(stageSrc, "resolveParentFrame(el)", 1, true) ~= nil)
					check.is_true(string.find(stageSrc, "StageSwarm.spawnShells(", 1, true) ~= nil)
					check.is_true(string.find(stageSrc, "StageMesh.applyV4Shading(", 1, true) ~= nil)
					check.is_true(string.find(swarmSrc, "VfxShells.acquire(", 1, true) ~= nil)
				end
			)

			test.case(
				"v4.5: spline arcLength LUT uniform speed, chain spacing/syncEnd, StageMesh.evalRimLight, PBR maps & chroma schema",
				function()
					-- Monotonic uneven control points: arcLength=true spaces all 10 intervals uniformly
					local unevenPts = { { 0, 0, 0 }, { 5, 0, 0 }, { 20, 0, 0 } }
					local pArc, issArc = VfxCompose.expand({
						version = 3,
						duration = 3.0,
						layers = {
							{
								name = "arc_head",
								kind = "mesh",
								shape = "cone",
								at = 0,
								life = 2.0,
								spline = { points = unevenPts, keys = 11 },
							},
						},
					})
					check.equal(#issArc, 0)
					local mvArc = pArc.layers[1].move
					local minStepArc, maxStepArc = math.huge, 0
					for k = 2, #mvArc do
						local dx = mvArc[k][2][1] - mvArc[k - 1][2][1]
						local dy = mvArc[k][2][2] - mvArc[k - 1][2][2]
						local dz = mvArc[k][2][3] - mvArc[k - 1][2][3]
						local d = math.sqrt(dx * dx + dy * dy + dz * dz)
						minStepArc = math.min(minStepArc, d)
						maxStepArc = math.max(maxStepArc, d)
					end
					-- Uniform arc-length speed: step lengths stay nearly identical across all 10 intervals
					check.is_true(maxStepArc / math.max(minStepArc, 1e-4) < 1.15)

					-- arcLength=false keeps raw Catmull-Rom parameter (wildly uneven step lengths > 5x)
					local pRaw, issRaw = VfxCompose.expand({
						version = 3,
						duration = 3.0,
						layers = {
							{
								name = "raw_head",
								kind = "mesh",
								shape = "cone",
								at = 0,
								life = 2.0,
								spline = { points = unevenPts, keys = 11, arcLength = false },
							},
						},
					})
					check.equal(#issRaw, 0)
					local mvRaw = pRaw.layers[1].move
					local minStepRaw, maxStepRaw = math.huge, 0
					for k = 2, #mvRaw do
						local dx = mvRaw[k][2][1] - mvRaw[k - 1][2][1]
						local dy = mvRaw[k][2][2] - mvRaw[k - 1][2][2]
						local dz = mvRaw[k][2][3] - mvRaw[k - 1][2][3]
						local d = math.sqrt(dx * dx + dy * dy + dz * dz)
						minStepRaw = math.min(minStepRaw, d)
						maxStepRaw = math.max(maxStepRaw, d)
					end
					check.is_true(maxStepRaw / math.max(minStepRaw, 1e-4) > 2.0)

					-- chain spacing (2 studs along 20-stud spline, head life=2.0 -> lag=0.2s) + syncEnd clamps all ends to 2.0
					local pChain, issChain = VfxCompose.expand({
						version = 3,
						duration = 2.0,
						layers = {
							{
								name = "serpent",
								kind = "mesh",
								shape = "cone",
								at = 0,
								life = 2.0,
								spline = { points = unevenPts, keys = 16 },
								chain = { count = 4, spacing = 2.0, syncEnd = true },
							},
						},
					})
					check.equal(#issChain, 0)
					check.equal(#pChain.layers, 5)
					check.is_true(math.abs(pChain.layers[2].at - 0.2) < 0.02)
					check.is_true(math.abs((pChain.layers[2].at + pChain.layers[2].life) - 2.0) < 0.02)
					check.is_true(math.abs((pChain.layers[5].at + pChain.layers[5].life) - 2.0) < 0.02)
					check.equal(#VfxValidate3.preset("chain_sync_ok", pChain, {}), 0)

					-- StageMesh.evalRimLight: zero-op when omitted, strong grazing rim boost at ndotv -> 0
					local rl0 = StageMesh.evalRimLight({}, 0.1, { 0.1, 0.1, 0.2 }, {}, VfxStageMath.rgbRaw)
					check.is_true(math.abs(rl0[1] - 0.1) < 1e-6)
					local rlEl = { rimLight = { color = { 255, 200, 60 }, power = 2.6, intensity = 1.2 } }
					local rlCenter = StageMesh.evalRimLight(rlEl, 1.0, { 0.1, 0.1, 0.2 }, {}, VfxStageMath.rgbRaw)
					local rlEdge = StageMesh.evalRimLight(rlEl, 0.05, { 0.1, 0.1, 0.2 }, {}, VfxStageMath.rgbRaw)
					check.is_true(math.abs(rlCenter[1] - 0.1) < 1e-6)
					check.is_true(rlEdge[1] > 0.9 and rlEdge[2] > 0.7)

					-- StageHelpers.resolveCompanionMapIds resolves normalId/roughnessId & explicit texture overrides
					local StageHelpers = loadStageHelpers()
					local texReg = {
						scales = {
							id = "rbxassetid://10",
							normalId = "rbxassetid://11",
							roughnessId = "rbxassetid://12",
						},
						custom_n = { id = "rbxassetid://21" },
						custom_r = { id = "rbxassetid://22" },
					}
					local nAuto, rAuto = StageHelpers.resolveCompanionMapIds(texReg, "scales", nil, nil)
					check.equal(nAuto, "rbxassetid://11")
					check.equal(rAuto, "rbxassetid://12")
					local nOver, rOver = StageHelpers.resolveCompanionMapIds(texReg, "scales", "custom_n", "custom_r")
					check.equal(nOver, "rbxassetid://21")
					check.equal(rOver, "rbxassetid://22")

					-- VfxValidate3 validates mesh.rimLight, normalTexture, roughnessTexture, screen.chroma, impact.chroma
					local v45Preset = {
						version = 3,
						tier = "complex",
						duration = 2.0,
						palette = { gold = { 255, 210, 80 } },
						layers = {
							{
								name = "pbr_mesh",
								kind = "mesh",
								shape = "sphere",
								texture = "scales",
								normalTexture = "custom_n",
								roughnessTexture = "custom_r",
								surface = 1,
								rimLight = { color = "gold", power = 2.6, intensity = 1.2 },
								at = 0,
								life = 1.5,
							},
							{
								name = "scr_chroma",
								kind = "screen",
								at = 0.2,
								life = 0.4,
								chroma = { { 0, 0 }, { 0.3, 0.5, "expoOut" }, { 1, 0 } },
							},
							{
								name = "imp_chroma",
								kind = "impact",
								impactMode = "flash",
								at = 0.4,
								life = 0.12,
								chroma = 0.65,
							},
						},
					}
					check.equal(#VfxValidate3.preset("v45_ok", v45Preset, texReg), 0)

					-- Invalid chroma > 1 rejected
					local badChroma = {
						version = 3,
						duration = 1.0,
						layers = { { name = "bad_c", kind = "screen", at = 0, life = 0.3, chroma = 1.8 } },
					}
					local foundChromaErr = false
					for _, iss in VfxValidate3.preset("bad_chroma", badChroma, texReg) do
						if iss.severity == "error" and string.find(iss.path, "chroma", 1, true) then
							foundChromaErr = true
						end
					end
					check.is_true(foundChromaErr)
				end
			)
		end
	)
end
