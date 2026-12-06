-- vfxpool.spec.luau — verifies zero-GC pooling and 4-tier distance/FPS LOD evaluation.
local frk = require("../frk")
local fs = require("@lune/fs")
local test, check = frk.test, frk.check

local VfxPool = require("../../../src/kit/VfxPool")

return function()
	test.suite("VfxPool", function()
		test.case("prewarm, acquire, idempotent release, and maxIdle eviction work without leaks", function()
			local created, destroyed, resets = 0, 0, 0
			local pool = VfxPool.new(
				function()
					created += 1
					return { id = created, active = true }
				end,
				function(item)
					resets += 1
					item.active = false
				end,
				2,
				function()
					destroyed += 1
				end
			)

			pool:prewarm(2)
			check.equal(created, 2)
			check.equal(pool:stats().idle, 2)

			local a = pool:acquire()
			local b = pool:acquire()
			local c = pool:acquire() -- miss: allocates 3rd
			check.equal(created, 3)
			check.equal(pool:stats().hits, 2)
			check.equal(pool:stats().misses, 1)
			check.equal(pool:stats().active, 3)

			pool:release(a)
			pool:release(a) -- double-release must be ignored
			check.equal(pool:stats().active, 2)
			pool:release(b)
			pool:release(c) -- exceeds maxIdle=2 -> evicted
			check.equal(pool:stats().idle, 2)
			check.equal(pool:stats().evicted, 1)
			check.equal(destroyed, 1)
			check.is_true(resets >= 4)

			pool:clear()
			check.equal(pool:stats().idle, 0)
			check.equal(destroyed, 3)
		end)

		test.case("evaluateLOD steps across hero/mid/low/culled and degrades under low FPS", function()
			local hero = VfxPool.evaluateLOD(20, 60)
			check.equal(hero.tier, "hero")
			check.equal(hero.emitScale, 1.0)
			check.is_true(hero.allowDistortion and hero.allowLights)

			local mid = VfxPool.evaluateLOD(80, 60)
			check.equal(mid.tier, "mid")
			check.equal(mid.emitScale, 0.6)

			local low = VfxPool.evaluateLOD(180, 60)
			check.equal(low.tier, "low")
			check.is_true(not low.allowDistortion and not low.allowLights)

			local culled = VfxPool.evaluateLOD(300, 60)
			check.equal(culled.tier, "culled")
			check.equal(culled.emitScale, 0.0)

			-- Low FPS downgrades hero -> low and culls > 90 studs
			local degraded = VfxPool.evaluateLOD(20, 18)
			check.equal(degraded.tier, "low")
			local farLowFps = VfxPool.evaluateLOD(100, 18)
			check.equal(farLowFps.tier, "culled")
		end)

		test.case("VfxStage and Vfx wire part/attachment pooling, FPS EMA, and 4-tier LOD gating", function()
			local stage = fs.readFile("src/kit/VfxStage.luau")
			local kit = fs.readFile("src/kit/Vfx.luau")
			check.is_true(string.find(stage, "local partPool = VfxPool.new(", 1, true) ~= nil)
			check.is_true(string.find(stage, "local attachmentPool = VfxPool.new(", 1, true) ~= nil)
			check.is_true(string.find(stage, "VfxPool.evaluateLOD(", 1, true) ~= nil)
			check.is_true(string.find(stage, 'lod.tier == "culled" and not o.forceHero', 1, true) ~= nil)
			check.is_true(string.find(stage, "lod.emitScale", 1, true) ~= nil)
			check.is_true(string.find(stage, "lod.allowLights", 1, true) ~= nil)
			check.is_true(string.find(stage, "lod.allowDistortion", 1, true) ~= nil)
			check.is_true(string.find(stage, "fpsEma", 1, true) ~= nil)
			-- Pooled attachments and parts are released BEFORE root:Destroy() (comments stripped)
			local stripped = {}
			for line in string.gmatch(stage, "[^\n]+") do
				local cut = string.find(line, "--", 1, true)
				table.insert(stripped, if cut then string.sub(line, 1, cut - 1) else line)
			end
			local codeText = table.concat(stripped, "\n")
			local relAttPos = string.find(codeText, "releasePooledAttachment(a)", 1, true)
			local relPartPos = string.find(codeText, "releasePooledPart(p)", 1, true)
			local rootDesPos = string.find(codeText, "root:Destroy()", 1, true)
			check.is_true(
				relAttPos ~= nil
					and relPartPos ~= nil
					and rootDesPos ~= nil
					and relAttPos < relPartPos
					and relPartPos < rootDesPos
			)
			-- Vfx.luau prewarms pools and wires VfxPool
			check.is_true(string.find(kit, 'require("./VfxPool")', 1, true) ~= nil)
			check.is_true(string.find(kit, "VfxStage.prewarmPools()", 1, true) ~= nil)
		end)
	end)
end
