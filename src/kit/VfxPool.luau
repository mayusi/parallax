-- VfxPool (ReplicatedStorage.kit.VfxPool) — zero-GC instance pool + 4-tier distance/FPS LOD evaluator.
-- Keeps active gameplay effects allocation-free on hot paths and scales emission/distortion/lights across
-- hero / mid / low / culled tiers based on camera distance and live frame rate.
local VfxPool = {}

export type LODResult = {
	tier: string,
	emitScale: number,
	allowDistortion: boolean,
	allowLights: boolean,
	stepRate: number,
}

local TIERS = { "hero", "mid", "low", "culled" }
local TIER_CONFIG: { [string]: LODResult } = {
	hero = { tier = "hero", emitScale = 1.0, allowDistortion = true, allowLights = true, stepRate = 60 },
	mid = { tier = "mid", emitScale = 0.6, allowDistortion = true, allowLights = true, stepRate = 30 },
	low = { tier = "low", emitScale = 0.25, allowDistortion = false, allowLights = false, stepRate = 15 },
	culled = { tier = "culled", emitScale = 0.0, allowDistortion = false, allowLights = false, stepRate = 0 },
}

function VfxPool.new<T>(factory: () -> T, resetFn: ((item: T) -> ())?, maxIdle: number?, destroyFn: ((item: T) -> ())?)
	local cap = math.max(0, math.floor(maxIdle or 32))
	local idle: { T } = {}
	local activeSet: { [any]: boolean } = {}
	local stats = {
		hits = 0,
		misses = 0,
		active = 0,
		idle = 0,
		evicted = 0,
	}

	local pool = {}

	function pool:prewarm(count: number)
		local target = math.min(cap, math.max(0, math.floor(count)))
		while #idle < target do
			local item = factory()
			if resetFn then
				resetFn(item)
			end
			table.insert(idle, item)
			stats.idle = #idle
		end
	end

	function pool:acquire(): T
		local item: T
		local n = #idle
		if n > 0 then
			item = idle[n]
			idle[n] = nil
			stats.hits += 1
			stats.idle = n - 1
		else
			item = factory()
			stats.misses += 1
		end
		activeSet[item] = true
		stats.active += 1
		return item
	end

	function pool:release(item: T)
		if item == nil or not activeSet[item] then
			return
		end
		activeSet[item] = nil
		stats.active = math.max(0, stats.active - 1)
		if resetFn then
			resetFn(item)
		end
		if #idle < cap then
			table.insert(idle, item)
			stats.idle = #idle
		else
			stats.evicted += 1
			if destroyFn then
				destroyFn(item)
			elseif type(item) == "table" and type((item :: any).Destroy) == "function" then
				(item :: any):Destroy()
			else
				pcall(function()
					(item :: any):Destroy()
				end)
			end
		end
	end

	function pool:clear()
		for _, item in idle do
			if destroyFn then
				destroyFn(item)
			elseif type(item) == "table" and type((item :: any).Destroy) == "function" then
				(item :: any):Destroy()
			else
				pcall(function()
					(item :: any):Destroy()
				end)
			end
		end
		table.clear(idle)
		stats.idle = 0
	end

	function pool:stats()
		return {
			hits = stats.hits,
			misses = stats.misses,
			active = stats.active,
			idle = stats.idle,
			evicted = stats.evicted,
		}
	end

	return pool
end

function VfxPool.evaluateLOD(
	distance: number,
	fps: number?,
	opts: { heroDist: number?, midDist: number?, lowDist: number? }?
): LODResult
	local cfg = opts or {}
	local dHero = cfg.heroDist or 45
	local dMid = cfg.midDist or 120
	local dLow = cfg.lowDist or 260
	local d = math.max(0, distance)
	local rate = fps or 60

	local idx: number
	if d <= dHero then
		idx = 1
	elseif d <= dMid then
		idx = 2
	elseif d <= dLow then
		idx = 3
	else
		idx = 4
	end

	if rate < 20 then
		idx = math.min(4, idx + 2)
	elseif rate < 30 then
		idx = math.min(4, idx + 1)
	elseif rate < 45 and idx == 1 then
		idx = 2
	end

	if rate < 20 and d > 90 then
		idx = 4
	end

	local key = TIERS[idx]
	local ref = TIER_CONFIG[key]
	return {
		tier = ref.tier,
		emitScale = ref.emitScale,
		allowDistortion = ref.allowDistortion,
		allowLights = ref.allowLights,
		stepRate = ref.stepRate,
	}
end

-- Step-rate throttle helper matching evaluateLOD().stepRate (60 / 30 / 15 / 0 Hz).
-- Returns (shouldUpdate, nextAccum, effectiveDt):
--   - stepRate <= 0 ("culled"): short-circuits visual layer updates
--   - stepRate >= 60 ("hero"): updates every frame with exact dt
--   - 30 / 15 Hz ("mid" / "low"): accumulates dt and steps at 1/stepRate intervals
function VfxPool.shouldStep(stepRate: number, accum: number, dt: number): (boolean, number, number)
	if stepRate <= 0 then
		return false, 0, 0
	end
	if stepRate >= 60 then
		return true, 0, dt
	end
	local interval = 1 / stepRate
	local nextAccum = accum + math.max(0, dt)
	if nextAccum >= interval - 1e-6 then
		return true, math.max(0, nextAccum - interval), nextAccum
	end
	return false, nextAccum, 0
end

return VfxPool
