--!strict
-- anim_runtime_layers.spec.luau — unit specs for src/kit/AnimRuntimeLayers.luau and AnimRootGuard server wiring helpers.
local frk = require("../frk")
local test, check = frk.test, frk.check

local AnimRootGuard = require("../../../src/kit/AnimRootGuard")
local AnimRuntimeLayers = require("../../../src/kit/AnimRuntimeLayers")

local function approx(a: number, b: number, eps: number?): boolean
	return math.abs(a - b) <= (eps or 1e-3)
end

return function()
	test.suite("AnimRuntimeLayers — unified single-clock event contract", function()
		test.case("dispatches Swing, Hit, Step in deterministic time and channel order without double-firing", function()
			local log: { string } = {}
			local clock = AnimRuntimeLayers.newEventClock({
				{ name = "Hit", t = 0.25, payload = { damage = 12 } },
				{ name = "Swing", t = 0.12, value = "heavy" },
				{ name = "Step", t = 0.05 },
			}, { duration = 0.5, loop = false })

			clock:on("Step", {
				sfx = function(ev)
					table.insert(log, `Step:sfx@{ev.pass}`)
				end,
			})
			clock:on("Swing", {
				vfx = function(ev)
					table.insert(log, `Swing:vfx:{tostring(ev.value)}`)
				end,
				sfx = function()
					table.insert(log, "Swing:sfx")
				end,
			})
			clock:on("Hit", {
				vfx = function()
					table.insert(log, "Hit:vfx")
				end,
				sfx = function()
					table.insert(log, "Hit:sfx")
				end,
				hitbox = function(ev)
					table.insert(log, `Hit:hitbox:{tostring(ev.payload and ev.payload.damage)}`)
				end,
			})

			local fired1 = clock:advance(0.15)
			check.equal(#fired1, 3)
			check.equal(log[1], "Step:sfx@1")
			-- Canonical channel order: hitbox -> sfx -> vfx -> custom
			check.equal(log[2], "Swing:sfx")
			check.equal(log[3], "Swing:vfx:heavy")

			-- Rewind jitter must never double-fire
			local jitter = clock:advance(0.10)
			check.equal(#jitter, 0)

			-- Advancing past Hit dispatches hitbox -> sfx -> vfx deterministically
			local fired2 = clock:advance(0.28)
			check.equal(#fired2, 3)
			check.equal(log[4], "Hit:hitbox:12")
			check.equal(log[5], "Hit:sfx")
			check.equal(log[6], "Hit:vfx")
			check.is_true(approx(fired2[1].time, 0.25, 1e-4))
			check.is_true(approx(fired2[1].late, 0.03, 1e-4))
		end)

		test.case("handles loop wrap and cancel/reset cleanly", function()
			local hits = 0
			local clock = AnimRuntimeLayers.newEventClock({
				{ name = "Step", t = 0.1 },
				{ name = "Step", t = 0.45 },
			}, { duration = 0.5, loop = true })
			clock:onChannel("Step", "sfx", function()
				hits += 1
			end)

			clock:advance(0.2)
			check.equal(hits, 1)
			-- Wrap from 0.2 -> 0.15: flushes tail 0.45 from pass 1, then fires 0.1 on pass 2
			clock:advance(0.15)
			check.equal(hits, 3)
			check.equal(clock.pass, 2)

			clock:cancel()
			clock:advance(0.49)
			check.equal(hits, 3)

			clock:reset(0.2) -- enter late past 0.1
			clock:advance(0.25)
			check.equal(hits, 3)
			clock:advance(0.46)
			check.equal(hits, 4)
		end)
	end)

	test.suite("AnimRuntimeLayers — procedural runtime layers", function()
		test.case("turn-lean solver banks proportionally to angular velocity and clamps to maxRollDeg", function()
			local st = AnimRuntimeLayers.newTurnLeanState()
			local roll, pitch = 0, 0
			for _ = 1, 20 do
				roll, pitch, st = AnimRuntimeLayers.solveTurnLean(4.0, 16.0, st, 1 / 60, {
					maxRollDeg = 15,
					maxPitchDeg = 10,
					rollGain = 0.2,
				})
			end
			check.is_true(roll < -0.1)
			check.is_true(math.abs(roll) <= math.rad(15) + 1e-4)
			check.is_true(math.abs(pitch) <= math.rad(10) + 1e-4)

			-- Stationary character turning in place leans ~0
			local still = AnimRuntimeLayers.newTurnLeanState()
			local r0, p0 = AnimRuntimeLayers.solveTurnLean(5.0, 0.0, still, 1 / 60)
			check.is_true(approx(r0, 0, 1e-4))
			check.is_true(approx(p0, 0, 1e-4))
		end)

		test.case("target look-at blends head and torso smoothly and releases when behind or disallowed", function()
			local st = AnimRuntimeLayers.newLookAtState()
			-- Target to the front-left (-X, 0, -Z) and slightly elevated (+Y)
			for _ = 1, 30 do
				st = AnimRuntimeLayers.solveLookAtBlend(-6, 2, -8, st, 1 / 60, {
					active = true,
					permit = 1,
					bodyShare = 0.35,
				})
			end
			check.is_true(st.weight > 0.9)
			check.is_true(st.bodyYaw > 0.1)
			check.is_true(st.headYaw > 0.1)
			check.is_true(st.headPitch > 0.05)

			-- Disable permit: blends smoothly back toward neutral
			local before = st.headYaw
			for _ = 1, 30 do
				st = AnimRuntimeLayers.solveLookAtBlend(-6, 2, -8, st, 1 / 60, { active = true, permit = 0 })
			end
			check.is_true(math.abs(st.headYaw) < math.abs(before) * 0.1)
			check.is_true(st.weight < 0.1)
		end)

		test.case("slope foot-planting pitches feet uphill, drops pelvis to lower foot, and clamps steep slopes", function()
			-- 20-degree uphill slope facing -Z: normal tilts toward +Z (0, cos20, sin20)
			local a = math.rad(20)
			local res = AnimRuntimeLayers.solveSlopeFootPlant(
				0.4, -- left foot higher
				-0.3, -- right foot lower
				3.0, -- rootY (expected floor at 0.0)
				0,
				math.cos(a),
				math.sin(a),
				0,
				-1
			)
			check.is_true(res.footPitchRad > 0.25)
			check.is_true(res.pelvisOffsetY < -0.25)
			check.is_true(res.leftFootOffsetY > res.rightFootOffsetY)
			check.is_true(approx(res.rightFootOffsetY, 0, 1e-3))

			-- Steep 75-degree slope clamps safely to maxSlopeDeg (30)
			local steep = math.rad(75)
			local clamped = AnimRuntimeLayers.solveSlopeFootPlant(
				0,
				0,
				3.0,
				0,
				math.cos(steep),
				math.sin(steep),
				0,
				-1,
				{ maxSlopeDeg = 30 }
			)
			check.is_true(clamped.footPitchRad <= math.rad(30) + 1e-4)
		end)

		test.case("hit-stop + camera-kick envelope binds to Hit event clock and decays cleanly", function()
			local clock = AnimRuntimeLayers.newEventClock({
				{ name = "Hit", t = 0.20, payload = { hitstop = 0.08, kickAmp = 0.45, kickDir = { 0, 0, 1 } } },
				{ name = "Step", t = 0.24 },
			}, { duration = 0.5 })
			local env = AnimRuntimeLayers.newImpactEnvelope()
			AnimRuntimeLayers.bindImpactToClock(clock, env, { freezeClock = true })

			local stepFired = false
			clock:onChannel("Step", "sfx", function()
				stepFired = true
			end)

			-- Cross Hit at t=0.20
			clock:advance(0.20)
			check.equal(env.hitCount, 1)
			local s0 = AnimRuntimeLayers.sampleImpact(env, 0.20)
			check.is_true(s0.frozen)
			check.equal(s0.timeScale, 0)
			check.is_true(approx(s0.kickMagnitude, 0.45, 1e-3))
			check.is_true(s0.cameraKickOffset.z > 0.4)

			-- During freeze (t=0.25 < 0.28): Step must NOT fire yet
			clock:advance(0.25)
			check.is_false(stepFired)
			check.is_true(clock:isFrozen(0.25))

			-- After freeze ends (t=0.30): Step fires and camera kick has decayed strongly
			clock:advance(0.30)
			check.is_true(stepFired)
			local s1 = AnimRuntimeLayers.sampleImpact(env, 0.55)
			check.is_false(s1.frozen)
			check.equal(s1.timeScale, 1)
			check.is_true(s1.kickMagnitude < 0.05)
		end)

		test.case("combo-tree state machine handles cancel windows, input buffering, and hit-stop pause", function()
			local comboTree = {
				nodes = {
					Slash1 = {
						duration = 0.50,
						cancel_windows = {
							{ into = { "Slash2", "Dash" }, from_s = 0.25, to_s = 0.45, crossfade_s = 0.06 },
						},
					},
					Slash2 = {
						duration = 0.55,
						cancel_windows = {
							{ into = { "Finisher" }, from_s = 0.30, to_s = 0.50, crossfade_s = 0.08 },
						},
					},
					Dash = { duration = 0.35, cancel_windows = {} },
					Finisher = { duration = 0.70, cancel_windows = {} },
				},
			}

			local cm = AnimRuntimeLayers.newComboMachine(comboTree, { bufferSeconds = 0.15, staleSeconds = 0.6 })
			local t0 = cm:start("Slash1", 1.0)
			check.is_true(t0.transitioned)
			check.equal(t0.to, "Slash1")
			check.equal(t0.comboStep, 1)

			-- Too early to buffer at t=0.02 (0.23s until cancel window, buffer is 0.15s)
			cm:step(0.02, 1.02, false)
			local early = cm:bufferInput("Slash2", 1.02)
			check.is_false(early.transitioned)
			check.equal(early.reason, "outside_buffer")

			-- Advance to t=0.18 (0.07s before cancel window): input is buffered
			cm:step(0.16, 1.18, false)
			local buf = cm:bufferInput("Slash2", 1.18)
			check.is_false(buf.transitioned)
			check.equal(buf.reason, "buffered")
			check.equal(cm:state().bufferedMove, "Slash2")

			-- During hitstop, move clock stays frozen and buffered move does not fire prematurely
			local frozenStep = cm:step(0.10, 1.28, true)
			check.is_false(frozenStep.transitioned)
			check.equal(frozenStep.reason, "hitstop")
			check.equal(cm:state().currentMove, "Slash1")

			-- Resume normal step across 0.25s cancel window -> buffered Slash2 fires automatically!
			local trans = cm:step(0.08, 1.36, false)
			check.is_true(trans.transitioned)
			check.equal(trans.from, "Slash1")
			check.equal(trans.to, "Slash2")
			check.equal(trans.reason, "buffered_cancel")
			check.equal(trans.comboStep, 2)
			check.is_true(approx(trans.blendSeconds, 0.06, 1e-4))
		end)
	end)

	test.suite("AnimRuntimeLayers — AnimMatch locomotion bridge", function()
		test.case("bridges AnimMatch.motionStep with steering, turn-lean, slope planting, and Step markers", function()
			-- Minimal 2-clip MotionDb: Idle (speed 0) and Run (speed 16 forward -> vz = -16)
			local db: any = {
				joints = { "Torso" },
				fps = 60,
				vel_weight = 0.1,
				stay = 0.05,
				speed = 16,
				turn = 4,
				traj_tol = 0.1,
				clips = {
					Idle = { first = 0, frames = 4, loop = true },
					Run = { first = 4, frames = 6, loop = true },
				},
				index = {
					{ "Idle", 0 },
					{ "Idle", 1 },
					{ "Idle", 2 },
					{ "Idle", 3 },
					{ "Run", 0 },
					{ "Run", 1 },
					{ "Run", 2 },
					{ "Run", 3 },
					{ "Run", 4 },
					{ "Run", 5 },
				},
				rows = {
					{ 0, 0, 0, 1, 0, 0, 0 },
					{ 0, 0, 0, 1, 0, 0, 0 },
					{ 0, 0, 0, 1, 0, 0, 0 },
					{ 0, 0, 0, 1, 0, 0, 0 },
					{ 0.05, 0, 0, 0.9987, 0, 0, 0 },
					{ 0.06, 0, 0, 0.9982, 0, 0, 0 },
					{ 0.05, 0, 0, 0.9987, 0, 0, 0 },
					{ 0.04, 0, 0, 0.9992, 0, 0, 0 },
					{ 0.05, 0, 0, 0.9987, 0, 0, 0 },
					{ 0.06, 0, 0, 0.9982, 0, 0, 0 },
				},
				traj = {
					{ 0, 0, 0 },
					{ 0, 0, 0 },
					{ 0, 0, 0 },
					{ 0, 0, 0 },
					{ 0, -16, 0 },
					{ 0, -16, 0 },
					{ 0, -16, 0 },
					{ 0, -16, 0 },
					{ 0, -16, 0 },
					{ 0, -16, 0 },
				},
			}

			local stepCount = 0
			local bridge = AnimRuntimeLayers.newLocomotionBridge(db, {
				crossfadeSeconds = 0.12,
				stepEventsByClip = {
					Run = { { name = "Step", t = 2 / 60 } },
				},
				onStep = {
					sfx = function()
						stepCount += 1
					end,
				},
			})

			local idleFrame = bridge:update({
				pose = { Torso = { 0, 0, 0, 1 } },
				dt = 1 / 60,
				moveX = 0,
				moveZ = 0,
				lookX = 0,
				lookZ = -1,
				speed = 0,
			})
			check.equal(idleFrame.clip, "Idle")

			-- Steer forward at 16 studs/s with right turn + gentle uphill slope
			local runFrame = bridge:update({
				pose = { Torso = { 0.05, 0, 0, 0.9987 } },
				dt = 1 / 60,
				moveX = 0,
				moveZ = -1,
				lookX = 0,
				lookZ = -1,
				speed = 16,
				angularVelRadPerSec = 2.0,
				slope = { leftHitY = 0.2, rightHitY = 0.0, rootY = 3.0, normalX = 0, normalY = 0.96, normalZ = 0.28 },
			})
			check.equal(runFrame.clip, "Run")
			check.is_true(runFrame.jump)
			check.is_true(approx(runFrame.crossfadeSeconds, 0.12, 1e-4))
			check.is_true(runFrame.turnLean.rollRad < 0)
			check.is_true(runFrame.slope ~= nil and runFrame.slope.footPitchRad > 0.1)

			-- Advance frames inside Run to cross the Step marker at frame 2
			for _ = 1, 3 do
				bridge:update({
					pose = { Torso = { 0.05, 0, 0, 0.9987 } },
					dt = 1 / 60,
					moveX = 0,
					moveZ = -1,
					lookX = 0,
					lookZ = -1,
					speed = 16,
				})
			end
			check.is_true(stepCount >= 1)
		end)
	end)

	test.suite("AnimRootGuard — specFromMove & maxTravelFromRows server wiring helpers", function()
		test.case("derives travel envelope from Meta.<clip>.root rows and warp scale", function()
			local clipMeta = {
				duration = 0.6,
				root = { "0.000 0.000 0.0000", "0.000 -4.000 0.0000", "0.000 -8.000 0.0000" },
			}
			check.is_true(approx(AnimRootGuard.maxTravelFromRows(clipMeta.root), 8.0, 1e-3))

			local specNoWarp = AnimRootGuard.specFromMove("Lunge", { frames = { fps = 60, startup = 10, active = 6, recovery = 20 } }, clipMeta)
			check.is_true(specNoWarp ~= nil)
			if specNoWarp then
				check.is_true(approx(specNoWarp.maxHorizontalStuds, 8.0, 1e-3))
				check.is_true(approx(specNoWarp.durationSeconds, 0.6, 1e-3))
			end

			local specWarp = AnimRootGuard.specFromMove("WarpLunge", { warp = { maxScale = 1.5 } }, clipMeta)
			check.is_true(specWarp ~= nil)
			if specWarp then
				check.is_true(approx(specWarp.maxHorizontalStuds, 12.0, 1e-3))
			end

			local stationary = AnimRootGuard.specFromMove("Jab", { frames = { fps = 60, startup = 6, active = 3, recovery = 12 } }, {})
			check.equal(stationary, nil)
		end)
	end)
end
