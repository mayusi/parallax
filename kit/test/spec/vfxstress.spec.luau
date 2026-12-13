-- vfxstress.spec.luau — Mobile multi-caster stress benchmark (8 simultaneous 75-layer casts across
-- hero / mid / low / culled distances and 60 / 38 / 24 / 18 FPS). Verifies zero-GC shell & instance
-- pool reuse, zero active leaks on cleanup, LOD stepRate update throttling, and low-tier light/distortion gating.
local frk = require("../frk")
local test, check = frk.test, frk.check

local VfxPool = require("../../../src/kit/VfxPool")
local VfxShells = require("../../../src/kit/VfxShells")

local SHELL_NAMES = {
	"slash_crescent",
	"beam_cone",
	"shockwave_ring",
	"shockwave_dome",
	"shockwave_torus",
	"vortex_spiral",
	"lightning_bolt",
	"aura_crown",
}

local function makeMockInstance(kind: string, id: number)
	local inst: any = {
		ClassName = kind,
		Name = `{kind}_{id}`,
		Parent = "Workspace",
		Enabled = true,
		Rate = 20,
		Brightness = 4,
		Transparency = 0,
		Attachment0 = "A0",
		Attachment1 = "A1",
		Cleared = false,
		Destroyed = false,
		Size = { X = 2, Y = 1, Z = 2 },
		textures = { { OffsetStudsU = 0, OffsetStudsV = 0 } },
	}
	function inst:Clone()
		local c = table.clone(self)
		c.textures = { { OffsetStudsU = 0, OffsetStudsV = 0 } }
		c.Destroyed = false
		return c
	end
	function inst:Clear()
		self.Cleared = true
	end
	function inst:Destroy()
		self.Destroyed = true
	end
	return inst
end

-- Build a deterministic 75-layer AAA spell template:
--   28 sprite, 20 static mesh shells, 8 beams, 7 point lights, 6 Glass distortion shells, 6 decals
local function make75LayerSpell(): { any }
	local layers = {}
	for i = 1, 28 do
		table.insert(layers, { kind = "sprite", name = `sp_{i}`, count = 12, rate = 24 })
	end
	for i = 1, 20 do
		local sh = SHELL_NAMES[((i - 1) % #SHELL_NAMES) + 1]
		table.insert(layers, { kind = "mesh", name = `sh_{i}`, shell = sh })
	end
	for i = 1, 8 do
		table.insert(layers, { kind = "beam", name = `bm_{i}` })
	end
	for i = 1, 7 do
		table.insert(layers, { kind = "light", name = `lt_{i}` })
	end
	for i = 1, 6 do
		table.insert(layers, { kind = "mesh", name = `dist_{i}`, shell = "shockwave_dome", distortion = true })
	end
	for i = 1, 6 do
		table.insert(layers, { kind = "decal", name = `dc_{i}` })
	end
	return layers
end

return function()
	test.suite("VfxStress (8x75-layer multi-caster benchmark)", function()
		test.case(
			"8 simultaneous 75-layer casts reuse pools, throttle stepRate, gate lights/distortion, and leak zero instances",
			function()
				VfxShells.clear()
				VfxShells.setPoolCap(32)
				local tmpls: { [string]: any } = {}
				for idx, name in SHELL_NAMES do
					tmpls[name] = { part = makeMockInstance("MeshPart", idx), native = { X = 2, Y = 1, Z = 2 } }
				end
				VfxShells.register(tmpls)

				local seq = 0
				local function nextId(): number
					seq += 1
					return seq
				end

				local partPool = VfxPool.new(function()
					return makeMockInstance("Part", nextId())
				end, function(p)
					p.Parent = nil
					p.Transparency = 1
				end, 512)

				local attachmentPool = VfxPool.new(function()
					return makeMockInstance("Attachment", nextId())
				end, function(a)
					a.Parent = nil
				end, 512)

				local emitterPool = VfxPool.new(function()
					return makeMockInstance("ParticleEmitter", nextId())
				end, function(e)
					e.Enabled = false
					e.Rate = 0
					e:Clear()
					e.Parent = nil
				end, 256)

				local lightPool = VfxPool.new(function()
					return makeMockInstance("PointLight", nextId())
				end, function(l)
					l.Enabled = false
					l.Brightness = 0
					l.Parent = nil
				end, 128)

				local beamPool = VfxPool.new(function()
					return makeMockInstance("Beam", nextId())
				end, function(b)
					b.Enabled = false
					b.Attachment0 = nil
					b.Attachment1 = nil
					b.Parent = nil
				end, 128)

				local spell = make75LayerSpell()
				check.equal(#spell, 75)

				-- 8 simultaneous casters covering all 4 LOD distances and 4 FPS regimes (60 / 38 / 24 / 18 FPS)
				local casters = {
					{ id = 1, dist = 18, fps = 60, expectTier = "hero" },
					{ id = 2, dist = 35, fps = 60, expectTier = "hero" },
					{ id = 3, dist = 30, fps = 38, expectTier = "mid" },
					{ id = 4, dist = 85, fps = 60, expectTier = "mid" },
					{ id = 5, dist = 80, fps = 24, expectTier = "low" },
					{ id = 6, dist = 190, fps = 60, expectTier = "low" },
					{ id = 7, dist = 110, fps = 18, expectTier = "culled" },
					{ id = 8, dist = 320, fps = 60, expectTier = "culled" },
				}

				local function runWave()
					local stages = {}
					for _, c in casters do
						local lod = VfxPool.evaluateLOD(c.dist, c.fps)
						check.equal(lod.tier, c.expectTier)
						local st = {
							caster = c,
							lod = lod,
							time = 0,
							duration = 1.0,
							finished = lod.tier == "culled",
							accum = 0,
							updates = 0,
							lightsSpawned = 0,
							distortionsSpawned = 0,
							parts = {} :: { any },
							atts = {} :: { any },
							emitters = {} :: { any },
							lights = {} :: { any },
							beams = {} :: { any },
							shells = {} :: { any },
						}
						if not st.finished then
							table.insert(st.parts, partPool:acquire()) -- Origin
							for _, el in spell do
								if el.kind == "sprite" then
									table.insert(st.parts, partPool:acquire())
									table.insert(st.atts, attachmentPool:acquire())
									table.insert(st.emitters, emitterPool:acquire())
								elseif el.kind == "mesh" then
									if el.distortion then
										if lod.allowDistortion then
											local sh = VfxShells.acquire(el.shell)
											if sh then
												table.insert(st.shells, sh)
												st.distortionsSpawned += 1
											end
										end
									else
										local sh = VfxShells.acquire(el.shell)
										if sh then
											table.insert(st.shells, sh)
										end
									end
								elseif el.kind == "beam" then
									table.insert(st.atts, attachmentPool:acquire())
									table.insert(st.atts, attachmentPool:acquire())
									table.insert(st.beams, beamPool:acquire())
								elseif el.kind == "light" then
									if lod.allowLights then
										table.insert(st.atts, attachmentPool:acquire())
										table.insert(st.lights, lightPool:acquire())
										st.lightsSpawned += 1
									end
								elseif el.kind == "decal" then
									table.insert(st.parts, partPool:acquire())
								end
							end
						end
						table.insert(stages, st)
					end

					-- Simulate 60 frames (1.0s) with LOD stepRate throttling
					local dt = 1 / 60
					for _ = 1, 60 do
						for _, st in stages do
							if not st.finished then
								st.time += dt
								local stepNow, nextAccum = VfxPool.shouldStep(st.lod.stepRate, st.accum, dt)
								st.accum = nextAccum
								if stepNow then
									st.updates += 1
								end
								if st.time >= st.duration - 1e-6 then
									st.finished = true
									for _, e in st.emitters do
										emitterPool:release(e)
									end
									for _, l in st.lights do
										lightPool:release(l)
									end
									for _, b in st.beams do
										beamPool:release(b)
									end
									for _, a in st.atts do
										attachmentPool:release(a)
									end
									for _, p in st.parts do
										partPool:release(p)
									end
									for _, sh in st.shells do
										sh.destroy()
									end
								end
							end
						end
					end
					return stages
				end

				-- Wave 1 warms pools; Wave 2 proves zero-GC pool reuse on repeat 8x75 casts
				local wave1 = runWave()
				local shellStatsAfterW1 = VfxShells.stats()
				check.equal(shellStatsAfterW1.active, 0)

				local wave2 = runWave()
				local shellStatsAfterW2 = VfxShells.stats()

				-- 1. Shell & instance pool reuse on repeat casts
				check.is_true(shellStatsAfterW2.poolHits > 0)
				check.is_true(partPool:stats().hits > 0)
				check.is_true(attachmentPool:stats().hits > 0)
				check.is_true(emitterPool:stats().hits > 0)
				check.is_true(lightPool:stats().hits > 0)
				check.is_true(beamPool:stats().hits > 0)

				-- 2. Zero leaked active instances across every pool after cleanup
				check.equal(partPool:stats().active, 0)
				check.equal(attachmentPool:stats().active, 0)
				check.equal(emitterPool:stats().active, 0)
				check.equal(lightPool:stats().active, 0)
				check.equal(beamPool:stats().active, 0)
				check.equal(shellStatsAfterW2.active, 0)

				-- 3. stepRate throttling reduces update calls at mid (30 Hz) & low (15 Hz), and 0 at culled
				for _, wave in { wave1, wave2 } do
					local heroUpdates, midUpdates, lowUpdates, culledUpdates = 0, 0, 0, 0
					for _, st in wave do
						check.is_true(st.finished)
						if st.lod.tier == "hero" then
							heroUpdates = st.updates
							check.equal(st.lightsSpawned, 7)
							check.equal(st.distortionsSpawned, 6)
						elseif st.lod.tier == "mid" then
							midUpdates = st.updates
							check.equal(st.lightsSpawned, 7)
							check.equal(st.distortionsSpawned, 6)
						elseif st.lod.tier == "low" then
							lowUpdates = st.updates
							-- 4. Low tier suppresses lights & Glass distortion
							check.equal(st.lightsSpawned, 0)
							check.equal(st.distortionsSpawned, 0)
						elseif st.lod.tier == "culled" then
							culledUpdates = st.updates
							check.equal(st.lightsSpawned, 0)
							check.equal(st.distortionsSpawned, 0)
						end
					end
					check.equal(heroUpdates, 60)
					check.equal(midUpdates, 30)
					check.equal(lowUpdates, 15)
					check.equal(culledUpdates, 0)
				end

				partPool:clear()
				attachmentPool:clear()
				emitterPool:clear()
				lightPool:clear()
				beamPool:clear()
				VfxShells.clear()
			end
		)
	end)
end
