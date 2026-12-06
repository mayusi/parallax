-- TerrainStream.luau (kit, server) — runtime tile streamer for `tiled == true` terrain ground ops.
-- Tracks loaded tile IDs, streams in tiles within `loadRadius` around active player or arrival positions,
-- optionally air-clears tiles outside `evictRadius` for massive open worlds, and exposes:
--   TerrainStream.register(ops, applyTileFn, opts?, deps?) -> number
--   TerrainStream.step(positions?, opts?, deps?)           -> (loadedNow, evictedNow)
--   TerrainStream.preloadAt(pos, radius?, deps?)           -> loadedNow
--   TerrainStream.stats()                                  -> stats table
--   TerrainStream.configure(opts?, deps?)
--   TerrainStream.isLoaded(tileId)                         -> boolean
--   TerrainStream.startLoop(interval?, deps?)
--   TerrainStream.stopLoop()
--   TerrainStream.reset()
--
-- `deps` (optional) stands in for Roblox services in headless Lune specs (matching WorldStream.luau):
--   { clearTile(spec, center, size), playerPositions(), now(), wait(seconds?), spawn(fn), warn(text) }

local TerrainStream = {}

TerrainStream.DEFAULT_LOAD_RADIUS = 1024
TerrainStream.DEFAULT_POLL_INTERVAL = 0.5

export type TileEntry = {
	id: string,
	spec: any,
	applyTile: (any) -> (),
	cx: number,
	cy: number,
	cz: number,
	w: number,
	d: number,
	persistent: boolean,
	loaded: boolean,
	loadCount: number,
	evictCount: number,
}

local tiles: { TileEntry } = {}
local byId: { [string]: TileEntry } = {}
local config: {
	loadRadius: number,
	evictRadius: number?,
	maxTilesPerStep: number?,
	maxMsPerFrame: number?,
} = {
	loadRadius = TerrainStream.DEFAULT_LOAD_RADIUS,
	evictRadius = nil,
	maxTilesPerStep = nil,
	maxMsPerFrame = nil,
}
local defaultDeps: any = nil
local totalLoadCalls = 0
local totalEvictions = 0
local totalPreloadCalls = 0
local loopGeneration = 0

local function noop() end

local function engine(): any
	local Workspace = if game then game:GetService("Workspace") else nil
	local Players = if game then game:GetService("Players") else nil
	return {
		clearTile = function(_spec: any, center: { number }, size: { number })
			if Workspace and Workspace.Terrain then
				Workspace.Terrain:FillBlock(
					CFrame.new(center[1], center[2], center[3]),
					Vector3.new(size[1], size[2], size[3]),
					Enum.Material.Air
				)
			end
		end,
		playerPositions = function(): { any }
			local out = {}
			if Players then
				for _, player in Players:GetPlayers() do
					local char = player.Character
					if char then
						local root = char:FindFirstChild("HumanoidRootPart") or char.PrimaryPart
						if root and root.Position then
							table.insert(out, root.Position)
						end
					end
				end
			end
			return out
		end,
		now = os.clock,
		wait = if task then task.wait else noop,
		spawn = if task
			then task.spawn
			else function(fn: () -> ())
				fn()
			end,
		warn = warn,
	}
end

local function resolveDeps(given: any?): any
	local base = given or defaultDeps
	if base == nil then
		return engine()
	end
	return {
		clearTile = base.clearTile
			or function(_spec: any, center: { number }, size: { number })
				if base.terrain and type(base.terrain.FillBlock) == "function" then
					base.terrain:FillBlock(center, size, "Air")
				end
			end,
		playerPositions = base.playerPositions or function()
			return {}
		end,
		now = base.now or os.clock,
		wait = base.wait or noop,
		spawn = base.spawn or function(fn: () -> ())
			fn()
		end,
		warn = base.warn or noop,
	}
end

-- Extract (x, z) from Vector3, { X, Y, Z }, { x, y, z }, { x, y, z } array, or { x, z } array.
local function posXZ(pos: any): (number?, number?)
	if pos == nil then
		return nil, nil
	end
	local t = type(pos)
	if t == "userdata" or t == "vector" then
		return pos.X, pos.Z
	end
	if t == "table" then
		if type(pos.X) == "number" and type(pos.Z) == "number" then
			return pos.X, pos.Z
		end
		if type(pos.x) == "number" and type(pos.z) == "number" then
			return pos.x, pos.z
		end
		if type(pos[1]) == "number" then
			if type(pos[3]) == "number" then
				return pos[1], pos[3]
			elseif type(pos[2]) == "number" then
				return pos[1], pos[2]
			end
		end
	end
	return nil, nil
end

-- Euclidean XZ distance from point (px, pz) to a tile's axis-aligned footprint (0 if inside).
local function distToTile(entry: TileEntry, px: number, pz: number): number
	local dx = math.max(0, math.abs(px - entry.cx) - entry.w * 0.5)
	local dz = math.max(0, math.abs(pz - entry.cz) - entry.d * 0.5)
	return math.sqrt(dx * dx + dz * dz)
end

-- Minimum XZ distance from a tile to any valid position in `coords`.
local function minDistToTile(entry: TileEntry, coords: { { number } }): number
	local best = math.huge
	for _, c in coords do
		local dist = distToTile(entry, c[1], c[2])
		if dist < best then
			best = dist
		end
	end
	return best
end

-- Compute the 3D air-clear box for a tile spec when evicting it.
local function clearBox(entry: TileEntry): ({ number }, { number })
	local spec = entry.spec
	local depth = spec.depth or 24
	local amp = (spec.noise and spec.noise.amplitude) or 0
	if spec.samples and type(spec.samples.relief) == "number" then
		amp = math.max(amp, spec.samples.relief)
	elseif spec.samples and type(spec.samples.heights) == "table" then
		local top = 0
		for _, v in spec.samples.heights do
			if v > top then
				top = v
			end
		end
		amp = math.max(amp, top)
	end
	local yMin = entry.cy - depth - amp
	if type(spec.floor) == "number" then
		yMin = math.min(yMin, spec.floor)
	end
	local yMax = entry.cy + amp * 1.2 + 8
	local height = math.max(8, yMax - yMin)
	return { entry.cx, (yMin + yMax) * 0.5, entry.cz }, { entry.w, height, entry.d }
end

local function normalizePositions(positions: { any }?): { { number } }
	local coords = {}
	if type(positions) ~= "table" then
		return coords
	end
	for _, pos in positions do
		local x, z = posXZ(pos)
		if x ~= nil and z ~= nil then
			table.insert(coords, { x, z })
		end
	end
	return coords
end

function TerrainStream.configure(opts: any?, deps: any?)
	if type(opts) == "table" then
		if type(opts.loadRadius) == "number" and opts.loadRadius >= 0 then
			config.loadRadius = opts.loadRadius
		end
		if opts.evictRadius == false then
			config.evictRadius = nil
		elseif type(opts.evictRadius) == "number" and opts.evictRadius > 0 then
			config.evictRadius = opts.evictRadius
		end
		if opts.maxTilesPerStep == false then
			config.maxTilesPerStep = nil
		elseif type(opts.maxTilesPerStep) == "number" and opts.maxTilesPerStep > 0 then
			config.maxTilesPerStep = math.floor(opts.maxTilesPerStep)
		end
		if opts.maxMsPerFrame == false then
			config.maxMsPerFrame = nil
		elseif type(opts.maxMsPerFrame) == "number" and opts.maxMsPerFrame >= 0 then
			config.maxMsPerFrame = opts.maxMsPerFrame
		end
	end
	if deps ~= nil then
		defaultDeps = deps
	end
end

function TerrainStream.register(ops: { any }, applyTileFn: (any) -> (), opts: any?, deps: any?): number
	if opts ~= nil or deps ~= nil then
		TerrainStream.configure(opts, deps)
	end
	if type(ops) ~= "table" or type(applyTileFn) ~= "function" then
		return 0
	end
	local added = 0
	for i, op in ops do
		local spec = if type(op) == "table"
				and op.kind == "ground"
				and type(op.spec) == "table"
			then op.spec
			elseif type(op) == "table" and op.kind == nil then op
			else nil
		if spec and spec.tiled == true and type(spec.center) == "table" and type(spec.size) == "table" then
			local id = if type(spec.tileId) == "string" and spec.tileId ~= ""
				then spec.tileId
				elseif type(spec.id) == "string" and spec.id ~= "" then spec.id
				else `tile_{#tiles + 1}_{i}`
			local entry: TileEntry = {
				id = id,
				spec = spec,
				applyTile = applyTileFn,
				cx = spec.center[1] or 0,
				cy = spec.center[2] or 0,
				cz = spec.center[3] or 0,
				w = spec.size[1] or 0,
				d = spec.size[2] or 0,
				persistent = spec.persistent == true or spec.backdrop == true,
				loaded = false,
				loadCount = 0,
				evictCount = 0,
			}
			local existing = byId[id]
			if existing then
				for idx, t in tiles do
					if t.id == id then
						tiles[idx] = entry
						break
					end
				end
			else
				table.insert(tiles, entry)
			end
			byId[id] = entry
			added += 1
		end
	end
	return added
end

local function loadCandidates(
	coords: { { number } },
	radius: number,
	maxCount: number?,
	maxMs: number?,
	deps: any
): number
	if #coords == 0 or #tiles == 0 then
		return 0
	end
	local candidates: { { entry: TileEntry, dist: number } } = {}
	for _, entry in tiles do
		if not entry.loaded then
			local dist = minDistToTile(entry, coords)
			if dist <= radius then
				table.insert(candidates, { entry = entry, dist = dist })
			end
		end
	end
	if #candidates == 0 then
		return 0
	end
	table.sort(candidates, function(a, b)
		if a.dist ~= b.dist then
			return a.dist < b.dist
		end
		return a.entry.id < b.entry.id
	end)
	local budgetSec = if type(maxMs) == "number" and maxMs > 0 and maxMs < math.huge then maxMs / 1000 else 0
	local slice = deps.now()
	local loadedNow = 0
	for _, item in candidates do
		if maxCount and loadedNow >= maxCount then
			break
		end
		local entry = item.entry
		local ok, err = pcall(entry.applyTile, entry.spec)
		if ok then
			entry.loaded = true
			entry.loadCount += 1
			totalLoadCalls += 1
			loadedNow += 1
		else
			deps.warn(`[TerrainStream] failed to load tile "{entry.id}": {tostring(err)}`)
		end
		if budgetSec > 0 and (deps.now() - slice) >= budgetSec then
			deps.wait()
			slice = deps.now()
		end
	end
	return loadedNow
end

function TerrainStream.step(positions: { any }?, opts: any?, givenDeps: any?): (number, number)
	local deps = resolveDeps(givenDeps)
	local rawPositions = if positions ~= nil then positions else deps.playerPositions()
	local coords = normalizePositions(rawPositions)
	if #coords == 0 then
		return 0, 0
	end

	local loadRadius = if type(opts) == "table" and type(opts.loadRadius) == "number"
		then opts.loadRadius
		else config.loadRadius
	local evictRadius = if type(opts) == "table" and opts.evictRadius ~= nil
		then (if type(opts.evictRadius) == "number" then opts.evictRadius else nil)
		else config.evictRadius
	local maxTiles = if type(opts) == "table" and type(opts.maxTilesPerStep) == "number"
		then opts.maxTilesPerStep
		else config.maxTilesPerStep
	local maxMs = if type(opts) == "table" and type(opts.maxMsPerFrame) == "number"
		then opts.maxMsPerFrame
		else config.maxMsPerFrame

	local loadedNow = loadCandidates(coords, loadRadius, maxTiles, maxMs, deps)

	local evictedNow = 0
	if type(evictRadius) == "number" and evictRadius > 0 then
		local threshold = math.max(evictRadius, loadRadius)
		for _, entry in tiles do
			if entry.loaded and not entry.persistent then
				local dist = minDistToTile(entry, coords)
				if dist > threshold then
					local center, size = clearBox(entry)
					local ok, err = pcall(deps.clearTile, entry.spec, center, size)
					if ok then
						entry.loaded = false
						entry.evictCount += 1
						totalEvictions += 1
						evictedNow += 1
					else
						deps.warn(`[TerrainStream] failed to evict tile "{entry.id}": {tostring(err)}`)
					end
				end
			end
		end
	end

	return loadedNow, evictedNow
end

function TerrainStream.preloadAt(pos: any, radius: number?, givenDeps: any?): number
	local deps = resolveDeps(givenDeps)
	local x, z = posXZ(pos)
	if x == nil or z == nil then
		return 0
	end
	totalPreloadCalls += 1
	local loadRadius = if type(radius) == "number" and radius >= 0 then radius else config.loadRadius
	return loadCandidates({ { x, z } }, loadRadius, nil, config.maxMsPerFrame, deps)
end

function TerrainStream.isLoaded(tileId: string): boolean
	local entry = byId[tileId]
	return if entry then entry.loaded else false
end

function TerrainStream.stats(): {
	total: number,
	loaded: number,
	unloaded: number,
	loadCalls: number,
	evictions: number,
	preloadCalls: number,
	loadRadius: number,
	evictRadius: number?,
	loadedIds: { string },
}
	local loadedIds = {}
	for _, entry in tiles do
		if entry.loaded then
			table.insert(loadedIds, entry.id)
		end
	end
	table.sort(loadedIds)
	return {
		total = #tiles,
		loaded = #loadedIds,
		unloaded = #tiles - #loadedIds,
		loadCalls = totalLoadCalls,
		evictions = totalEvictions,
		preloadCalls = totalPreloadCalls,
		loadRadius = config.loadRadius,
		evictRadius = config.evictRadius,
		loadedIds = loadedIds,
	}
end

function TerrainStream.startLoop(interval: number?, givenDeps: any?)
	local deps = resolveDeps(givenDeps)
	local period = if type(interval) == "number" and interval > 0 then interval else TerrainStream.DEFAULT_POLL_INTERVAL
	loopGeneration += 1
	local myGen = loopGeneration
	deps.spawn(function()
		while loopGeneration == myGen do
			TerrainStream.step(nil, nil, deps)
			deps.wait(period)
		end
	end)
end

function TerrainStream.stopLoop()
	loopGeneration += 1
end

function TerrainStream.reset()
	loopGeneration += 1
	tiles = {}
	byId = {}
	config = {
		loadRadius = TerrainStream.DEFAULT_LOAD_RADIUS,
		evictRadius = nil,
		maxTilesPerStep = nil,
		maxMsPerFrame = nil,
	}
	defaultDeps = nil
	totalLoadCalls = 0
	totalEvictions = 0
	totalPreloadCalls = 0
end

return TerrainStream
