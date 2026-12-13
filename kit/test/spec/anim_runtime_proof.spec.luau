-- anim_runtime_proof.spec.luau — End-to-end headless runtime proof in Lune for
-- AnimWarp, AnimMatch, AnimLayers, AnimProp, AnimPaired, secondary sway, and root-motion integration.
local frk = require("../frk")
local test, check = frk.test, frk.check

local AnimLayers = require("../../../src/kit/AnimLayers")
local AnimMatch = require("../../../src/kit/AnimMatch")
local AnimPaired = require("../../../src/kit/AnimPaired")
local AnimProp = require("../../../src/kit/AnimProp")
local AnimWarp = require("../../../src/kit/AnimWarp")

return function()
	test.suite("Anim runtime proof (post-Animator math, paired sync, secondary sway & locomotion)", function()
		test.case("AnimWarp + AnimLayers root motion scales, turns, and stops short of obstacles", function()
			local rawRoot = {}
			for i = 0, 36 do
				local u = i / 36
				table.insert(rawRoot, { 0, 0, 0, 1, 0, 0, -8 * u })
			end
			local rows = AnimWarp.rows(rawRoot)
			check.equal(#rows, 37)

			local window = { from = 0.2, to = 0.9, contact = 2.0, pace = true }
			local wallCast: AnimWarp.Cast = function(_ax, az, _bx, bz, extra)
				if bz < az and az > -5.0 and az - -5.0 <= math.abs(bz - az) + extra then
					return az - -5.0
				end
				return nil
			end

			local state = AnimWarp.begin(rows, 30, 0, { x = 0, z = 0, yaw = 0 }, window, { 0, -10 }, wallCast)
			local lastX, lastZ = 0, 0
			for f = 1, 36 do
				lastX, lastZ =
					AnimWarp.step(state, rows, 30, f / 30, 1 / 30, lastX, lastZ, window, { 0, -10 }, wallCast)
			end
			check.truthy(lastZ > -5.0)
			check.truthy(lastZ < -2.0)

			local _, wz, _ = AnimLayers.warpedRootAt(rows, 30, 0.9, { from = 0.2, to = 0.9, scale = 1.25, turn = 0 })
			check.truthy(wz < -7.0)
		end)

		test.case("AnimMatch motionStep steers across idle/walk/run locomotion database", function()
			local db: AnimMatch.MotionDb = {
				joints = { "Torso" },
				rows = {
					{ 0, 0, 0, 1, 0, 0, 0 },
					{ 0.05, 0, 0, 0.99875, 0.2, 0, 0 },
					{ 0.14, 0, 0, 0.99015, 0.5, 0, 0 },
				},
				index = { { "idle", 0 }, { "walk", 0 }, { "run", 0 } },
				clips = {
					idle = { first = 1, frames = 1, loop = true },
					walk = { first = 2, frames = 1, loop = true },
					run = { first = 3, frames = 1, loop = true },
				},
				vel_weight = 0.1,
				stay = 0.05,
				fps = 30,
				rest = "idle",
				traj = {
					{ 0, 0, 0 },
					{ 0, -8, 0 },
					{ 0, -16, 0 },
				},
				traj_weight = 1.0,
				traj_tol = 0.1,
				speed = 16,
				turn = 3,
			}

			local wantWalk = AnimMatch.wanted(0, -1, 0, -1, 8, nil)
			check.truthy(math.abs(wantWalk[2] - -8) < 1e-4)

			local clipWalk = AnimMatch.motionStep(db, nil, { Torso = { 0, 0, 0, 1 } }, 1 / 30, nil, wantWalk)
			check.equal(clipWalk, "walk")

			local wantRun = AnimMatch.wanted(0, -1, 0, -1, 16, nil)
			local clipRun = AnimMatch.motionStep(
				db,
				{ Torso = { 0.1, 0, 0, 0.995 } },
				{ Torso = { 0.14, 0, 0, 0.99015 } },
				1 / 30,
				{ "walk", 0 },
				wantRun
			)
			check.equal(clipRun, "run")
		end)

		test.case("AnimLayers inertial transition decays offset cleanly without overshoot", function()
			local v0 = AnimLayers.offsetRate(0.2, 0.3, 1 / 60)
			check.truthy(v0 < 0)
			local y0 = AnimLayers.inertial(0.4, v0, 0.2, 0)
			local yMid = AnimLayers.inertial(0.4, v0, 0.2, 0.05)
			local yEnd = AnimLayers.inertial(0.4, v0, 0.2, 0.2)
			check.truthy(math.abs(y0 - 0.4) < 1e-6)
			check.truthy(yMid > 0 and yMid < 0.4)
			check.equal(yEnd, 0)
		end)

		test.case("AnimProp lockstep clock tracks character time and fires markers once per pass", function()
			local link: AnimProp.Link = { offset = 0.1, rate = 1.0, length = 0.5, loop = false }
			local marks = AnimProp.marks({
				{ name = "Draw", t = 0.05 },
				{ name = "Lock", t = 0.35 },
			}, 0)

			local t1, c1 = AnimProp.timeFor(0.2, link)
			check.truthy(math.abs(t1 - 0.1) < 1e-6)
			local e1 = AnimProp.cross(marks, t1, link.length, false, c1)
			check.equal(#e1, 1)
			check.equal(e1[1].name, "Draw")

			local eRew = AnimProp.cross(marks, 0.06, link.length, false, c1)
			check.equal(#eRew, 0)

			local t2, c2 = AnimProp.timeFor(0.5, link)
			local e2 = AnimProp.cross(marks, t2, link.length, false, c2)
			check.equal(#e2, 1)
			check.equal(e2[1].name, "Lock")
		end)

		test.case("AnimPaired arbitrates commit, stun, separation, and fatal finisher rules", function()
			local rule: AnimPaired.Rule = { commit = 0.45, maxApart = 3.0, stun = true, fatal = { victim = true } }
			local order = { "attacker", "victim" }

			-- Before commit: stun breaks move for attacker
			local vStun = AnimPaired.verdict(rule, 0.20, order, {
				attacker = { present = true, alive = true, stunned = true, apart = 0.1 },
				victim = { present = true, alive = true, stunned = false, apart = 0.1 },
			})
			check.truthy(vStun ~= nil and vStun.reason == "stun" and vStun.who == "attacker")

			-- After commit: stun & victim fatal death do NOT break finisher
			local vCommit = AnimPaired.verdict(rule, 0.60, order, {
				attacker = { present = true, alive = true, stunned = true, apart = 0.2 },
				victim = { present = true, alive = false, stunned = false, apart = 0.2 },
			})
			check.equal(vCommit, nil)

			-- Attacker death always breaks even after commit
			local vDead = AnimPaired.verdict(rule, 0.60, order, {
				attacker = { present = true, alive = false },
				victim = { present = true, alive = true },
			})
			check.truthy(vDead ~= nil and vDead.reason == "death" and vDead.who == "attacker")
		end)

		test.case("AnimLayers secondary spring sway lags acceleration and settles within class limits", function()
			local sx: AnimLayers.Swing = { x = 0, v = 0 }
			local sz: AnimLayers.Swing = { x = 0, v = 0 }
			local opt: AnimLayers.SwayOptions = { stiffness = 60, damping = 0.45, gain = 0.025, max = 25 }
			local rx1, rx2, rz2 = 0, 0, 0
			sx, sz, rx1 = AnimLayers.sway(sx, sz, 10, 40, 1 / 60, opt)
			sx, sz, rx2, rz2 = AnimLayers.sway(sx, sz, 10, 40, 1 / 60, opt)
			check.truthy(math.abs(rx2) > math.abs(rx1))
			check.truthy(math.abs(rx2) <= math.rad(25) + 1e-6)
			check.truthy(math.abs(rz2) <= math.rad(25) + 1e-6)
			for _ = 1, 240 do
				sx, sz, rx2, rz2 = AnimLayers.sway(sx, sz, 0, 0, 1 / 60, opt)
			end
			check.truthy(math.abs(rx2) < 0.02 and math.abs(rz2) < 0.02)
		end)
	end)
end
