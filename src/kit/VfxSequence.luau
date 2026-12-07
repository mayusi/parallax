-- VfxSequence (kit) — V5: a CHOREOGRAPHED MULTI-SHOT sequence played on the client (LIMITATIONS_FIXES_V4 §3.4 step 3,
-- §13.3.3): Charge -> a 1-frame VfxMood beat + a B4 impact plate + a hitstop -> a multi-cut reveal, every beat on
-- the 60 fps clock. The rules (validation, the V5 shape, the timeline, the clock that never fires early and never pops
-- a 1-frame beat before it was drawn) are src/kit/VfxSequenceRules.luau - pure, proven in
-- kit/test/spec/vfxsequence.spec.luau. This file only turns the timeline's events into the engine's things.
--
--   VfxSequence.play(seq, opts) -> handle         seq: a .seq.json table (ReplicatedStorage.VfxPresets.sequences.<n>)
--     opts = {
--       at: CFrame,                              where the hit is (the shots are framed round it; layers play there)
--       victim: Model?,                          who is hit (victim_reaction -> VfxImpact.onVictimHit)
--       shots: { [shot]: (at: CFrame) -> CFrame }?   a game's own camera framings (else DEFAULT_SHOTS)
--       hitstop: ((seconds: number) -> ())?      the GAME's freeze (Moves' hitstop): the sequence only asks for it
--       sfx: ((event: string, at: CFrame) -> ())?, vfx: ((preset: string, at: CFrame) -> ())?
--       plates: { [key]: spec }?, textures: registry?    (else VfxPresets.plates / VfxPresets._textures)
--       handlers: { [kind]: (ev, ctx) -> () }?   replace one event kind's handler (a cutscene's own camera)
--     }
--     handle:stop()  ends it at once: the camera, field of view, mood and plates are given back
-- Client only. The camera goes Scriptable for the sequence's cuts and comes back as it was.
local Rules = require("./VfxSequenceRules")
local VfxImpactV2 = require("./VfxImpactV2")
local VfxPlate = require("./VfxPlate")

local VfxSequence = {}
VfxSequence.Rules = Rules

export type ChainStep = {
	at: number,
	preset: string | { [string]: any },
	origin: any?,
	target: any?,
	scale: number?,
	duration: number?,
	opts: { [string]: any }?,
	onStep: ((index: number, step: ChainStep, handle: any) -> ())?,
}

export type ChainOpts = {
	speed: number?,
	onComplete: (() -> ())?,
	stage: any?,
	postStack: VfxImpactV2.PostStack?,
	pool: any?,
	pools: { any }?,
	autoTick: boolean?,
}

export type ChainStats = {
	started: number,
	finished: number,
	poolReuses: number,
}

export type ChainHandle = {
	stop: (self: any?) -> (),
	isDone: (self: any?) -> boolean,
	elapsed: (self: any?) -> number,
	stepCount: (self: any?) -> number,
	stats: (self: any?) -> ChainStats,
	step: (selfOrDt: any, maybeDt: number?) -> (),
	activeHandles: (self: any?) -> number,
}

-- framings round the hit (the hit's CFrame: its LookVector the attacker's facing): distances in studs
local function look(from: Vector3, to: Vector3): CFrame
	return CFrame.lookAt(from, to)
end
VfxSequence.DEFAULT_SHOTS = {
	wide = function(at: CFrame): CFrame
		return look((at * CFrame.new(10, 6, 22)).Position, at.Position)
	end,
	close = function(at: CFrame): CFrame
		return look((at * CFrame.new(2.5, 1.5, 6)).Position, at.Position)
	end,
	low = function(at: CFrame): CFrame
		return look((at * CFrame.new(-4, -2, 9)).Position, at.Position + Vector3.new(0, 2, 0))
	end,
	high = function(at: CFrame): CFrame
		return look((at * CFrame.new(3, 16, 8)).Position, at.Position)
	end,
	over = function(at: CFrame): CFrame
		return look((at * CFrame.new(2, 3, 5)).Position, (at * CFrame.new(0, 1, -10)).Position)
	end,
	side = function(at: CFrame): CFrame
		return look((at * CFrame.new(14, 2, 0)).Position, at.Position)
	end,
	back = function(at: CFrame): CFrame
		return look((at * CFrame.new(0, 3, -12)).Position, at.Position)
	end,
	top = function(at: CFrame): CFrame
		return look(at.Position + Vector3.new(0, 24, 0.01), at.Position)
	end,
}

local presetsFolder: any = nil
local function presets(): any
	if presetsFolder == nil then
		presetsFolder = game:GetService("ReplicatedStorage"):FindFirstChild("VfxPresets") or false
	end
	return presetsFolder or nil
end

local function child(folder: any, name: string): any
	local f = presets()
	local sub = f and f:FindFirstChild(folder)
	local m = sub and sub:FindFirstChild(name)
	return if m and m:IsA("ModuleScript") then (require :: any)(m) else nil
end

local function isStepList(seqOrSteps: any): boolean
	if type(seqOrSteps) ~= "table" then
		return false
	end
	if seqOrSteps.beats ~= nil or seqOrSteps.schema ~= nil then
		return false
	end
	if #seqOrSteps > 0 then
		return true
	end
	return next(seqOrSteps) == nil
end

local function readPoolReuses(opts: ChainOpts, vfxStageMod: any): number
	local total = 0
	if opts.pool ~= nil and type(opts.pool.stats) == "function" then
		local st = opts.pool:stats()
		if type(st) == "table" then
			local n = if type(st.hits) == "number" then st.hits elseif type(st.reused) == "number" then st.reused else 0
			total += n
		end
	end
	if type(opts.pools) == "table" then
		for _, pool in opts.pools do
			if pool ~= nil and type(pool.stats) == "function" then
				local st = pool:stats()
				if type(st) == "table" then
					local n = if type(st.hits) == "number"
						then st.hits
						elseif type(st.reused) == "number" then st.reused
						else 0
					total += n
				end
			end
		end
	end
	if total == 0 and opts.pool == nil and opts.pools == nil and vfxStageMod ~= nil then
		if type(vfxStageMod.poolStats) == "function" then
			local ps = vfxStageMod.poolStats()
			if type(ps) == "table" then
				for _, key in { "parts", "attachments", "emitters", "lights", "beams" } do
					local entry = ps[key]
					if type(entry) == "table" then
						local n = if type(entry.hits) == "number"
							then entry.hits
							elseif type(entry.reused) == "number" then entry.reused
							else 0
						total += n
					end
				end
				if type(ps.shells) == "table" and type(ps.shells.poolHits) == "number" then
					total += ps.shells.poolHits
				end
			end
		end
	end
	return total
end

local function tryLoadSibling(name: string): any
	if script == nil or script.Parent == nil then
		return nil
	end
	local childMod = script.Parent:FindFirstChild(name)
	if not childMod then
		return nil
	end
	local ok, mod = pcall(require, childMod)
	return if ok then mod else nil
end

local function resolveOrigin(origin: any): any
	if origin ~= nil then
		if typeof ~= nil and typeof(origin) == "Vector3" and CFrame ~= nil then
			return CFrame.new(origin)
		end
		return origin
	end
	if typeof ~= nil and CFrame ~= nil then
		return CFrame.identity
	end
	return { X = 0, Y = 0, Z = 0 }
end

local function stopSubHandle(handle: any)
	if type(handle) == "function" then
		pcall(handle)
		return
	end
	if type(handle) ~= "table" then
		return
	end
	if type(handle.stop) == "function" then
		pcall(function()
			handle:stop()
		end)
	elseif type(handle.destroy) == "function" then
		pcall(function()
			handle:destroy()
		end)
	elseif type(handle.cancel) == "function" then
		pcall(function()
			handle:cancel()
		end)
	end
end

local function isSubFinished(handle: any): boolean
	if type(handle) ~= "table" then
		return false
	end
	if handle.finished == true or handle.stopped == true then
		return true
	end
	if type(handle.isDone) == "function" then
		local ok, doneVal = pcall(function()
			return handle:isDone()
		end)
		if ok and doneVal == true then
			return true
		end
	end
	return false
end

function VfxSequence.playChain(steps: { ChainStep }, opts: ChainOpts?): ChainHandle
	local o: ChainOpts = opts or {}
	local speed = if type(o.speed) == "number" and o.speed > 0 then o.speed else 1
	local ordered: { { index: number, at: number, step: ChainStep } } = {}
	for i, s in steps do
		if type(s) == "table" then
			local at = if type(s.at) == "number" and s.at == s.at and s.at >= 0 then s.at else 0
			table.insert(ordered, { index = i, at = at, step = s })
		end
	end
	table.sort(ordered, function(a, b)
		if a.at ~= b.at then
			return a.at < b.at
		end
		return a.index < b.index
	end)

	local stageArg = o.stage
	local vfxStageMod: any = nil
	local vfxMod: any = nil
	if stageArg == nil then
		vfxStageMod = tryLoadSibling("VfxStage")
		vfxMod = tryLoadSibling("Vfx")
	elseif type(stageArg) == "table" and type(stageArg.poolStats) == "function" then
		vfxStageMod = stageArg
	end

	local postStack: VfxImpactV2.PostStack? = o.postStack
	if postStack == nil and vfxStageMod ~= nil and vfxStageMod._postStack ~= nil then
		postStack = vfxStageMod._postStack
	end

	local basePoolReuses = readPoolReuses(o, vfxStageMod)
	local totalSteps = #ordered
	local nextIndex = 1
	local elapsedTime = 0
	local startedCount = 0
	local finishedCount = 0
	local done = false
	local completeCalled = false
	local conn: any = nil

	type ActiveEntry = {
		index: number,
		handle: any,
		endsAt: number?,
		postTokens: { any },
		flashes: { any },
		cleaned: boolean,
	}
	local active: { ActiveEntry } = {}

	local function cleanupEntry(entry: ActiveEntry)
		if entry.cleaned then
			return
		end
		entry.cleaned = true
		stopSubHandle(entry.handle)
		for _, fl in entry.flashes do
			if type(fl) == "table" and type(fl.cancel) == "function" then
				pcall(fl.cancel)
			end
		end
		table.clear(entry.flashes)
		if postStack ~= nil then
			for _, tok in entry.postTokens do
				pcall(function()
					postStack:pop(tok)
				end)
			end
		end
		table.clear(entry.postTokens)
		finishedCount += 1
	end

	local function finalize(invokeComplete: boolean)
		if conn ~= nil then
			local c = conn
			conn = nil
			pcall(function()
				c:Disconnect()
			end)
		end
		for i = #active, 1, -1 do
			cleanupEntry(active[i])
			table.remove(active, i)
		end
		done = true
		if invokeComplete and not completeCalled and type(o.onComplete) == "function" then
			completeCalled = true
			pcall(o.onComplete)
		end
	end

	local function launchStep(item: { index: number, at: number, step: ChainStep })
		local st = item.step
		local origin = resolveOrigin(st.origin)
		local entry: ActiveEntry = {
			index = item.index,
			handle = nil,
			endsAt = nil,
			postTokens = {},
			flashes = {},
			cleaned = false,
		}
		local stepOpts: { [string]: any } = if type(st.opts) == "table" then table.clone(st.opts) else {}
		if st.target ~= nil then
			stepOpts.target = st.target
		end
		if st.scale ~= nil then
			stepOpts.scale = st.scale
		end
		if postStack ~= nil then
			stepOpts.postStack = postStack
			stepOpts.trackPostToken = function(tok: any)
				table.insert(entry.postTokens, tok)
			end
			stepOpts.triggerFlash = function(flashOpts: any)
				local fl = VfxImpactV2.triggerFlash(postStack :: VfxImpactV2.PostStack, flashOpts)
				table.insert(entry.flashes, fl)
				return fl
			end
		end

		local handle: any = nil
		if type(stageArg) == "function" then
			handle = stageArg(st.preset, origin, stepOpts, item.index, st)
		elseif type(stageArg) == "table" and type(stageArg.play) == "function" then
			handle = stageArg.play(st.preset, origin, stepOpts)
		elseif type(st.preset) == "table" and vfxStageMod ~= nil and type(vfxStageMod.play) == "function" then
			handle = vfxStageMod.play(st.preset, origin, stepOpts)
		elseif type(st.preset) == "string" and vfxMod ~= nil and type(vfxMod.play) == "function" then
			handle = vfxMod.play(st.preset, origin, st.scale, nil, st.target)
		end

		entry.handle = handle
		if type(handle) == "table" then
			if handle.postToken ~= nil then
				table.insert(entry.postTokens, handle.postToken)
			end
			if handle.impactFlash ~= nil then
				table.insert(entry.flashes, handle.impactFlash)
			end
		end

		local dur: number? = st.duration
		if dur == nil and type(handle) == "table" and type(handle.duration) == "number" then
			dur = handle.duration
		elseif dur == nil and type(st.preset) == "table" and type(st.preset.duration) == "number" then
			dur = st.preset.duration
		end
		if dur ~= nil then
			entry.endsAt = item.at + math.max(0, dur)
		end

		startedCount += 1
		if type(st.onStep) == "function" then
			pcall(st.onStep, item.index, st, handle)
		end

		if isSubFinished(handle) or (handle == nil and dur == nil) then
			cleanupEntry(entry)
		else
			table.insert(active, entry)
		end
	end

	local function stepClock(dt: number)
		if done then
			return
		end
		if type(dt) ~= "number" or dt ~= dt or dt < 0 or dt == math.huge then
			return
		end
		local effDt = dt * speed
		elapsedTime += effDt

		-- Advance active handles and reclaim finished ones before launching new steps at this timestamp
		for i = #active, 1, -1 do
			local entry = active[i]
			for _, fl in entry.flashes do
				if type(fl) == "table" and type(fl.isActive) == "function" and fl.isActive() and effDt > 0 then
					pcall(fl.step)
				end
			end
			if type(entry.handle) == "table" and type(entry.handle.step) == "function" and effDt > 0 then
				pcall(function()
					entry.handle.step(effDt)
				end)
			end
			local expired = entry.endsAt ~= nil and elapsedTime >= (entry.endsAt :: number) - 1e-9
			if isSubFinished(entry.handle) or expired then
				cleanupEntry(entry)
				table.remove(active, i)
			end
		end

		-- Launch every step whose scheduled time has been reached
		while not done and nextIndex <= totalSteps and ordered[nextIndex].at <= elapsedTime + 1e-9 do
			local item = ordered[nextIndex]
			nextIndex += 1
			launchStep(item)
		end

		if not done and nextIndex > totalSteps and #active == 0 then
			finalize(true)
		end
	end

	-- Fire any t = 0 steps immediately (and complete immediately if sequence is empty)
	if totalSteps == 0 then
		finalize(true)
	else
		stepClock(0)
		local wantAutoTick = if o.autoTick ~= nil then o.autoTick else true
		if not done and wantAutoTick and typeof ~= nil and game ~= nil then
			local ok, runService = pcall(function()
				return game:GetService("RunService")
			end)
			if ok and runService ~= nil and runService.Heartbeat ~= nil then
				conn = runService.Heartbeat:Connect(function(dt: number)
					stepClock(dt)
				end)
			end
		end
	end

	local handleObj: ChainHandle = {
		stop = function(_self: any?)
			if done then
				return
			end
			nextIndex = totalSteps + 1
			finalize(false)
		end,
		isDone = function(_self: any?): boolean
			return done
		end,
		elapsed = function(_self: any?): number
			return elapsedTime
		end,
		stepCount = function(_self: any?): number
			return totalSteps
		end,
		stats = function(_self: any?): ChainStats
			local reuses = math.max(0, readPoolReuses(o, vfxStageMod) - basePoolReuses)
			return {
				started = startedCount,
				finished = finishedCount,
				poolReuses = reuses,
			}
		end,
		step = function(selfOrDt: any, maybeDt: number?)
			local dt = if type(selfOrDt) == "number" then selfOrDt else maybeDt
			if type(dt) == "number" then
				stepClock(dt)
			end
		end,
		activeHandles = function(_self: any?): number
			return #active
		end,
	}
	return handleObj
end

function VfxSequence.play(seq: any, opts: any?)
	if isStepList(seq) then
		return VfxSequence.playChain(seq, opts)
	end
	local o = opts or {}
	local tl = Rules.compile(seq) -- raises (naming every fault) on a sequence that does not validate
	local RunService = game:GetService("RunService")
	local camera = workspace.CurrentCamera
	local at: CFrame = o.at or CFrame.new()
	local clock = Rules.clock()
	local shots = o.shots or VfxSequence.DEFAULT_SHOTS
	local saved = { type = camera.CameraType, cf = camera.CFrame, fov = camera.FieldOfView }
	local cutCF: CFrame? = nil
	local fovs: { [any]: { delta: number, frames: number, from: number } } = {}
	local shakes: { [any]: { amp: number, frames: number, from: number } } = {}
	local plates: { [any]: { handle: any, from: number } } = {}
	local moodIds: { [any]: any } = {}
	local mood = nil
	local frame = 0
	local rng = Random.new()
	local ctx = { at = at, camera = camera, victim = o.victim, timeline = tl }

	local function stageMood(): any
		if mood == nil then
			local ok, VfxStage = pcall(require, script.Parent:FindFirstChild("VfxStage"))
			mood = if ok and VfxStage then VfxStage._mood else false
		end
		return mood or nil
	end

	local H: { [string]: (ev: any) -> () } = {}
	H.camera_cut = function(ev)
		local shot = shots[ev.data.shot] or VfxSequence.DEFAULT_SHOTS[ev.data.shot]
		camera.CameraType = Enum.CameraType.Scriptable
		cutCF = shot(at)
		camera.CFrame = cutCF :: CFrame
	end
	H.fov_punch = function(ev)
		fovs[ev] = { delta = ev.data.delta, frames = ev.data.frames, from = frame }
	end
	H.shake = function(ev)
		shakes[ev] = { amp = ev.data.amp, frames = ev.data.frames, from = frame }
	end
	H.mood_push = function(ev)
		local m = stageMood()
		if m then
			local id = {}
			moodIds[ev.beat] = id
			m:push(id, ev.data.priority or 50, ev.data.values)
		end
	end
	H.mood_push_end = function(ev)
		local m, id = stageMood(), moodIds[ev.beat]
		if m and id then
			m:pop(id)
			moodIds[ev.beat] = nil
		end
	end
	H.impact_plate = function(ev)
		local spec = (o.plates and o.plates[ev.data.plate]) or child("plates", ev.data.plate .. ".plate")
		if not spec then
			warn(`[VfxSequence] no plate "{ev.data.plate}" (kit vfx plate {ev.data.plate} --kind ...)`)
			return
		end
		local textures = o.textures
		if not textures then
			local f = presets()
			local t = f and f:FindFirstChild("_textures")
			textures = if t then (require :: any)(t) else {}
		end
		local s = table.clone(spec)
		s.rate = ev.data.rate or s.rate
		plates[ev.beat] = { handle = VfxPlate.show(s, { textures = textures, mode = "Hold" }), from = frame }
	end
	H.impact_plate_end = function(ev)
		local p = plates[ev.beat]
		if p then
			p.handle:destroy()
			plates[ev.beat] = nil
		end
	end
	H.hitstop = function(ev)
		if o.hitstop then
			o.hitstop(ev.data.frames / Rules.FPS)
		end
	end
	H.vfx_layers = function(ev)
		for _, name in ev.data do
			if o.vfx then
				o.vfx(name, at)
			else
				local ok, Vfx = pcall(require, script.Parent:FindFirstChild("Vfx"))
				if ok and Vfx then
					Vfx.play(name, at)
				end
			end
		end
	end
	H.sfx_event = function(ev)
		if o.sfx then
			o.sfx(ev.data, at)
		end
	end
	H.victim_reaction = function(ev)
		if o.victim then
			local ok, VfxImpact = pcall(require, script.Parent:FindFirstChild("VfxImpact"))
			if ok and VfxImpact and VfxImpact.onVictimHit then
				local n = ev.data.normal
				local normal = if n then Vector3.new(n[1], n[2], n[3]) else at.RightVector
				VfxImpact.onVictimHit(o.victim, at, normal, ev.data.power)
			end
		end
	end
	for kind, fn in o.handlers or {} do
		H[kind] = function(ev)
			fn(ev, ctx)
		end
	end

	local conn: RBXScriptConnection? = nil
	local stopped = false
	local function stop()
		if stopped then
			return
		end
		stopped = true
		if conn then
			conn:Disconnect()
		end
		for _, p in plates do
			p.handle:destroy()
		end
		local m = stageMood()
		for _, id in moodIds do
			if m then
				m:pop(id)
			end
		end
		camera.FieldOfView = saved.fov
		if cutCF then
			camera.CFrame = saved.cf
			camera.CameraType = saved.type
		end
	end

	conn = RunService.RenderStepped:Connect(function(dt: number)
		for _, ev in Rules.step(tl, clock, dt) do
			local fn = H[ev.kind]
			if fn then
				local ok, err = pcall(function()
					fn(ev)
				end)
				if not ok then
					warn(`[VfxSequence] {seq.name}: {ev.kind} at frame {ev.frame}: {err}`)
				end
			end
		end
		frame = math.max(clock.frame, 0)
		-- what lasts over frames: the field of view punches back, the shake dies down, the plates step their cells
		local fov = 0
		for ev, f in fovs do
			local u = (frame - f.from) / f.frames
			if u >= 1 then
				fovs[ev] = nil
			else
				fov += f.delta * (1 - u) * (1 - u)
			end
		end
		camera.FieldOfView = saved.fov + fov
		local base = cutCF or camera.CFrame
		local amp = 0
		for ev, s in shakes do
			local u = (frame - s.from) / s.frames
			if u >= 1 then
				shakes[ev] = nil
			else
				amp += s.amp * (1 - u)
			end
		end
		if cutCF then
			local r = math.rad(amp)
			camera.CFrame = base * CFrame.Angles(rng:NextNumber(-r, r), rng:NextNumber(-r, r), 0)
		end
		for _, p in plates do
			p.handle:step(frame - p.from)
		end
		if Rules.done(tl, clock) and frame >= tl.frames then
			stop()
		end
	end)
	return { stop = stop, timeline = tl }
end

return VfxSequence
