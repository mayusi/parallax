-- terrain_stream.spec.luau — Phase 3 runtime tiled terrain streaming, frame-budgeted WriteVoxels,
-- WorldStream arrival preloading, optional eviction air-clearing, and KitTerrainBaked skip.
local frk = require("../frk")
local test, check = frk.test, frk.check

local Environment = require("../../../src/kit/Environment")
local TerrainStream = require("../../../src/kit/TerrainStream")
local WorldStream = require("../../../src/kit/WorldStream")

-- Build a 4x4 grid of 1024x1024 tiled ground ops covering [-2048..2048]^2 (4096x4096 studs).
local function make4x4Ops(persistentIds: { [string]: boolean }?): { any }
	local ops = {}
	local tileSize = 1024
	for r = 0, 3 do
		for c = 0, 3 do
			local cx = -2048 + tileSize * (r + 0.5)
			local cz = -2048 + tileSize * (c + 0.5)
			local id = `r{r}_c{c}`
			table.insert(ops, {
				kind = "ground",
				spec = {
					center = { cx, 0, cz },
					size = { tileSize, tileSize },
					material = "Grass",
					under = "Rock",
					depth = 24,
					tiled = true,
					tileId = id,
					persistent = if persistentIds then persistentIds[id] == true else nil,
					samples = {
						nx = 2,
						nz = 2,
						heights = { 8, 8, 8, 8 },
						relief = 8,
					},
				},
			})
		end
	end
	return ops
end

-- Minimal Vector3/Region3/Terrain stand-ins so src/kit/Environment.luau runs directly in headless Lune.
local function mockVec3(x: number, y: number, z: number): any
	local mt: any = {}
	local function make(vx: number, vy: number, vz: number): any
		return setmetatable({ X = vx, Y = vy, Z = vz }, mt)
	end
	function mt.__add(a: any, b: any)
		return make(a.X + b.X, a.Y + b.Y, a.Z + b.Z)
	end
	function mt.__sub(a: any, b: any)
		return make(a.X - b.X, a.Y - b.Y, a.Z - b.Z)
	end
	function mt.__div(a: any, s: number)
		return make(a.X / s, a.Y / s, a.Z / s)
	end
	return make(x, y, z)
end

local function mockRegion3(a: any, b: any): any
	local function make(lo: any, hi: any): any
		local sz = mockVec3(hi.X - lo.X, hi.Y - lo.Y, hi.Z - lo.Z)
		local mid = mockVec3((lo.X + hi.X) * 0.5, (lo.Y + hi.Y) * 0.5, (lo.Z + hi.Z) * 0.5)
		local reg: any = { Size = sz, CFrame = { Position = mid } }
		function reg.ExpandToGrid(_, grid: number)
			local g = grid or 4
			local nlo = mockVec3(math.floor(lo.X / g) * g, math.floor(lo.Y / g) * g, math.floor(lo.Z / g) * g)
			local nhi = mockVec3(math.ceil(hi.X / g) * g, math.ceil(hi.Y / g) * g, math.ceil(hi.Z / g) * g)
			return make(nlo, nhi)
		end
		return reg
	end
	return make(a, b)
end

local function mockInstance(name: string, attrs: { [string]: any }?, parent: any?): any
	local a = table.clone(attrs or {})
	local kids: { any } = {}
	local obj: any = { Name = name, Parent = parent }
	function obj.GetAttribute(_, k: string)
		return a[k]
	end
	function obj.SetAttribute(_, k: string, v: any)
		a[k] = v
	end
	function obj.GetFullName(_)
		return name
	end
	function obj.FindFirstChild(_, n: string)
		for _, c in kids do
			if c.Name == n then
				return c
			end
		end
		return nil
	end
	function obj.GetDescendants(_)
		return table.clone(kids)
	end
	function obj.addChild(_, childObj: any)
		childObj.Parent = obj
		table.insert(kids, childObj)
	end
	return obj
end

local function mockEnvEngine(opts: {
	streamingEnabled: boolean?,
	isRunning: boolean?,
	writeCostSec: number?,
	kitWorldAttrs: { [string]: any }?,
}?): any
	local o = opts or {}
	local state: any = {
		clock = 10.0,
		writes = 0,
		fills = 0,
		replaces = 0,
		waits = 0,
		warnings = {},
		clearedTiles = {},
		lighting = {
			ClockTime = 12,
			Brightness = 2,
			Ambient = nil,
			OutdoorAmbient = nil,
		},
	}
	local kitWorld = mockInstance("KitWorld", o.kitWorldAttrs)
	local terrain: any = {}
	function terrain.WriteVoxels(_)
		state.writes += 1
		state.clock += o.writeCostSec or 0.001
	end
	function terrain.FillBlock(_)
		state.fills += 1
	end
	function terrain.ReplaceMaterial(_)
		state.replaces += 1
	end

	local workspace: any = {
		Terrain = terrain,
		StreamingEnabled = o.streamingEnabled == true,
		StreamingTargetRadius = 512,
	}
	function workspace.FindFirstChild(_, n: string)
		return if n == "KitWorld" then kitWorld else nil
	end

	local runService = {
		IsRunning = function()
			return if o.isRunning ~= nil then o.isRunning else true
		end,
		IsServer = function()
			return true
		end,
	}

	state.kitWorld = kitWorld
	state.deps = {
		workspace = workspace,
		terrain = terrain,
		lighting = state.lighting,
		runService = runService,
		terrainStream = TerrainStream,
		now = function()
			return state.clock
		end,
		wait = function()
			state.waits += 1
		end,
		warn = function(msg: string)
			table.insert(state.warnings, msg)
		end,
		region3 = mockRegion3,
		vector3 = mockVec3,
		cframe = function(x: number, y: number, z: number)
			return { Position = mockVec3(x, y, z) }
		end,
		material = function(name: string)
			return name
		end,
		clearTile = function(spec: any, center: { number }, size: { number })
			table.insert(state.clearedTiles, { id = spec.tileId, center = center, size = size })
		end,
	}
	return state
end

return function()
	test.suite("TerrainStream: 4x4 4096x4096 tiled world streaming", function()
		test.case("registers 16 tiles, streams in only tiles within loadRadius, and avoids duplicate loads", function()
			TerrainStream.reset()
			local ops = make4x4Ops()
			local loadOrder: { string } = {}
			local deps = {
				now = os.clock,
				wait = function() end,
				warn = function() end,
				clearTile = function() end,
			}

			local count = TerrainStream.register(ops, function(spec: any)
				table.insert(loadOrder, spec.tileId)
			end, { loadRadius = 300 }, deps)
			check.equal(count, 16)

			local st0 = TerrainStream.stats()
			check.equal(st0.total, 16)
			check.equal(st0.loaded, 0)
			check.equal(st0.unloaded, 16)

			-- Stand inside corner tile r0_c0 centered at (-1536, -1536), > 300 studs from neighbors
			local loaded1, evicted1 = TerrainStream.step({ { -1536, 0, -1536 } }, nil, deps)
			check.equal(loaded1, 1)
			check.equal(evicted1, 0)
			check.is_true(TerrainStream.isLoaded("r0_c0"))
			check.is_false(TerrainStream.isLoaded("r3_c3"))

			-- Stepping again at the same spot does not reload r0_c0
			local loadedRepeat = TerrainStream.step({ { -1536, 0, -1536 } }, nil, deps)
			check.equal(loadedRepeat, 0)

			-- Stand at world origin (0, 0): corner shared by r1_c1, r1_c2, r2_c1, r2_c2 (all at dist 0)
			local loaded2 = TerrainStream.step({ { 0, 0, 0 } }, nil, deps)
			check.equal(loaded2, 4)
			for _, id in { "r1_c1", "r1_c2", "r2_c1", "r2_c2" } do
				check.is_true(TerrainStream.isLoaded(id))
			end

			local st = TerrainStream.stats()
			check.equal(st.loaded, 5)
			check.equal(st.unloaded, 11)
			check.equal(st.loadCalls, 5)
			check.equal(#loadOrder, 5)
		end)

		test.case(
			"preloadAt streams destination tile immediately and integrates with WorldStream arrive/ahead",
			function()
				TerrainStream.reset()
				local ops = make4x4Ops()
				local log: { string } = {}
				local tsDeps = {
					now = os.clock,
					wait = function() end,
					warn = function() end,
					clearTile = function() end,
				}

				TerrainStream.register(ops, function(spec: any)
					table.insert(log, `tile {spec.tileId}`)
				end, { loadRadius = 256 }, tsDeps)

				-- Direct preloadAt on far NE corner (1536, 0, 1536) -> loads r3_c3
				local pre = TerrainStream.preloadAt({ 1536, 0, 1536 }, 256, tsDeps)
				check.equal(pre, 1)
				check.is_true(TerrainStream.isLoaded("r3_c3"))
				check.equal(TerrainStream.stats().preloadCalls, 1)

				-- Wire WorldStream.arrive + WorldStream.ahead to preload SE tile r3_c0 at (1536, 0, -1536)
				local arrivalPos = mockVec3(1536, 10, -1536)
				local arrivalPart = {
					Position = arrivalPos,
					GetAttribute = function(_, k: string)
						return if k == "KitArrival" then "SouthPort" else nil
					end,
				}
				local folder = {
					GetChildren = function()
						return { arrivalPart }
					end,
				}
				local root = {
					FindFirstChild = function(_, n: string)
						return if n == "KitArrivals" then folder else nil
					end,
				}
				local clock = 50
				local wsDeps = {
					root = function()
						return root
					end,
					preloadTerrain = function(pos: any)
						table.insert(log, "preloadTerrain")
						TerrainStream.preloadAt(pos, 256, tsDeps)
					end,
					request = function(player: any, _pos: any, _timeout: number)
						table.insert(log, `request {player.Name}`)
						clock += 0.2
					end,
					place = function(character: any, _pos: any)
						table.insert(log, `place {character.Name}`)
					end,
					now = function()
						return clock
					end,
					warn = function() end,
				}
				local player = { Name = "Kai", Parent = {}, Character = { Name = "KaiChar", Parent = {} } }

				log = {}
				local ok, why = WorldStream.arrive(player, "SouthPort", wsDeps)
				check.equal(ok, true)
				check.equal(why, nil)
				check.is_true(TerrainStream.isLoaded("r3_c0"))
				-- Terrain preload MUST happen before Roblox stream request and before character teleport!
				check.equal(table.concat(log, " | "), "preloadTerrain | tile r3_c0 | request Kai | place KaiChar")

				-- WorldStream.ahead also triggers preloadTerrain (idempotent since r3_c0 already loaded)
				log = {}
				local okAhead = WorldStream.ahead(player, "SouthPort", wsDeps)
				check.equal(okAhead, true)
				check.equal(table.concat(log, " | "), "preloadTerrain | request Kai")
			end
		)

		test.case("evictRadius air-clears far non-persistent tiles and keeps persistent landmarks loaded", function()
			TerrainStream.reset()
			local ops = make4x4Ops({ r0_c0 = true }) -- r0_c0 marked persistent
			local cleared: { { id: string, center: { number }, size: { number } } } = {}
			local deps = {
				now = os.clock,
				wait = function() end,
				warn = function() end,
				clearTile = function(spec: any, center: { number }, size: { number })
					table.insert(cleared, { id = spec.tileId, center = center, size = size })
				end,
			}

			TerrainStream.register(ops, function() end, {
				loadRadius = 300,
				evictRadius = 900,
			}, deps)

			-- Load both r0_c0 (persistent) and r0_c1 (non-persistent) near (-1536, -1024)
			local l1 = TerrainStream.step({ { -1536, 0, -1024 } }, nil, deps)
			check.equal(l1, 2)
			check.is_true(TerrainStream.isLoaded("r0_c0"))
			check.is_true(TerrainStream.isLoaded("r0_c1"))

			-- Move player to opposite corner (1536, 0, 1536) -> loads r3_c3, evicts r0_c1, keeps persistent r0_c0
			local l2, ev2 = TerrainStream.step({ { 1536, 0, 1536 } }, nil, deps)
			check.equal(l2, 1)
			check.equal(ev2, 1)
			check.is_true(TerrainStream.isLoaded("r0_c0"))
			check.is_false(TerrainStream.isLoaded("r0_c1"))
			check.is_true(TerrainStream.isLoaded("r3_c3"))
			check.equal(#cleared, 1)
			check.equal(cleared[1].id, "r0_c1")
			check.equal(cleared[1].size[1], 1024)
			check.equal(cleared[1].size[3], 1024)
			check.truthy(cleared[1].size[2] >= 32)

			local st = TerrainStream.stats()
			check.equal(st.evictions, 1)
			check.equal(st.loaded, 2)

			-- Returning to r0_c1 reloads it cleanly
			local l3 = TerrainStream.step({ { -1536, 0, -512 } }, nil, deps)
			check.equal(l3, 1)
			check.is_true(TerrainStream.isLoaded("r0_c1"))
		end)
	end)

	test.suite("Environment runtime: KitTerrainBaked skip, frame budgeting, and tiled streaming", function()
		test.case("skips runtime terrain synthesis when holder or KitWorld has KitTerrainBaked == true", function()
			local eng = mockEnvEngine()
			local holder = mockInstance("WorldA", { KitTerrainBaked = true }, eng.kitWorld)
			local env = {
				lighting = { clockTime = 16.5, brightness = 2.4 },
				terrain = {
					{
						kind = "ground",
						spec = {
							center = { 0, 0, 0 },
							size = { 64, 64 },
							material = "Grass",
							under = "Rock",
							depth = 8,
						},
					},
					{
						kind = "water",
						spec = { center = { 0, -4, 0 }, size = { 64, 8, 64 } },
					},
				},
				contact = { material = "Ground", cells = { 0, 0, 0 } },
			}

			Environment.apply(env, holder, nil, eng.deps)
			-- Lighting still applied, terrain synthesis + contact skipped completely (0 ms join cost)
			check.equal(eng.lighting.ClockTime, 16.5)
			check.equal(eng.writes, 0)
			check.equal(eng.fills, 0)
			check.equal(eng.replaces, 0)

			-- Also skips when KitTerrainBaked = true is stamped on Workspace.KitWorld (parent)
			local engRoot = mockEnvEngine({ kitWorldAttrs = { KitTerrainBaked = true } })
			local childHolder = mockInstance("WorldB", {}, engRoot.kitWorld)
			Environment.apply(env, childHolder, nil, engRoot.deps)
			check.equal(engRoot.writes, 0)
			check.equal(engRoot.fills, 0)

			-- Explicit { bake = true } overrides KitTerrainBaked so offline Studio re-baking writes voxels
			Environment.apply(env, holder, { bake = true, maxMsPerFrame = 0 }, eng.deps)
			check.truthy(eng.writes > 0)
			check.equal(eng.fills, 1)
		end)

		test.case("frame-budgets WriteVoxels loops and yields when maxMsPerFrame is exceeded", function()
			-- 512x512 ground = 2x2 = 4 sub-tiles of 256x256; each WriteVoxels takes 5ms -> budget 8ms yields twice
			local eng = mockEnvEngine({ writeCostSec = 0.005 })
			local holder = mockInstance("WorldBudget", {}, eng.kitWorld)
			local ops = {
				{
					kind = "ground",
					spec = {
						center = { 0, 0, 0 },
						size = { 512, 512 },
						material = "Grass",
						under = "Rock",
						depth = 8,
					},
				},
			}

			Environment.terrain(ops, holder, { maxMsPerFrame = 8 }, eng.deps)
			check.equal(eng.writes, 4)
			check.equal(eng.waits, 2)
		end)

		test.case("registers tiled == true ground ops with TerrainStream when streaming mode is active", function()
			TerrainStream.reset()
			local eng = mockEnvEngine({ streamingEnabled = true, isRunning = true })
			local holder = mockInstance("TiledWorld", {}, eng.kitWorld)
			-- Use compact 256x256 tiles in a 4x4 grid so each WriteVoxels call stays fast in Lune
			local ops = {}
			for r = 0, 3 do
				for c = 0, 3 do
					local cx = -512 + 256 * (r + 0.5)
					local cz = -512 + 256 * (c + 0.5)
					table.insert(ops, {
						kind = "ground",
						spec = {
							center = { cx, 0, cz },
							size = { 256, 256 },
							material = "Grass",
							under = "Rock",
							depth = 8,
							tiled = true,
							tileId = `t_{r}_{c}`,
							samples = { nx = 2, nz = 2, heights = { 4, 4, 4, 4 }, relief = 4 },
						},
					})
				end
			end

			Environment.terrain(ops, holder, { loadRadius = 64 }, eng.deps)
			-- Boot does NOT synchronously write all 16 tiles!
			check.equal(eng.writes, 0)
			check.equal(TerrainStream.stats().total, 16)
			check.equal(TerrainStream.stats().loaded, 0)

			-- Preloading at tile t_0_0 center (-384, -384) synthesizes ONLY that tile
			local loaded = TerrainStream.preloadAt({ -384, 0, -384 }, 64, eng.deps)
			check.equal(loaded, 1)
			check.equal(eng.writes, 1)
			check.is_true(TerrainStream.isLoaded("t_0_0"))
			check.is_false(TerrainStream.isLoaded("t_3_3"))
		end)
	end)
end
