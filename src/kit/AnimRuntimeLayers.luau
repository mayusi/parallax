--!strict
-- AnimRuntimeLayers.luau — Unified gameplay animation runtime layers (pure Luau, zero Roblox Instance globals).
--
-- Composes with src/kit/AnimLayers.luau and src/kit/AnimMatch.luau to provide:
--   1. Unified single-clock event contract (`Hit`, `Swing`, `Step`) dispatching to SFX, VFX, and hitbox callbacks
--      with deterministic ordering, deduplication, loop wrap handling, and hit-stop clock freezing.
--   2. Procedural runtime layers:
--      - Turn-lean solver (banking roll + acceleration pitch)
--      - Target look-at head/torso blend (smoothly damped over AnimLayers.lookSplit)
--      - Slope foot-planting pelvis drop + foot pitch/roll/lift helper
--      - Hit-stop + camera-kick envelope bound to `Hit`
--      - Combo-tree cancel-window + input-buffer state machine
--   3. Clean bridge/adapter for `AnimMatch` locomotion with synchronized turn-lean, slope planting, and `Step` cues.

local AnimLayers = require("./AnimLayers")
local AnimMatch = require("./AnimMatch")

local AnimRuntimeLayers = {}

-- ---------------------------------------------------------------------------
-- 1. Unified single-clock event contract (`Hit`, `Swing`, `Step`)
-- ---------------------------------------------------------------------------

export type EventChannel = "hitbox" | "sfx" | "vfx" | "custom"

export type ClipEvent = {
	name: string,
	t: number,
	value: any?,
	payload: any?,
}

export type EventFire = {
	name: string,
	channel: EventChannel,
	index: number,
	time: number,
	clockTime: number,
	late: number,
	pass: number,
	value: any?,
	payload: any?,
}

export type EventCallback = (EventFire) -> ()

export type EventHandlers = {
	hitbox: EventCallback?,
	sfx: EventCallback?,
	vfx: EventCallback?,
	custom: EventCallback?,
}

export type EventClockOptions = {
	duration: number?,
	loop: boolean?,
	eps: number?,
}

type IndexedEvent = {
	name: string,
	t: number,
	origIndex: number,
	value: any?,
	payload: any?,
}

export type EventClock = {
	duration: number,
	loop: boolean,
	eps: number,
	pass: number,
	cancelled: boolean,
	enteredAt: number,
	lastTime: number,
	freezeRemaining: number,
	freezeUntil: number?,
	onChannel: (self: EventClock, eventName: string, channel: EventChannel, fn: EventCallback) -> (),
	on: (self: EventClock, eventName: string, handlers: EventHandlers) -> (),
	freeze: (self: EventClock, durationSeconds: number, now: number?) -> (),
	isFrozen: (self: EventClock, now: number?) -> boolean,
	cancel: (self: EventClock) -> (),
	reset: (self: EventClock, startTime: number?) -> (),
	advance: (self: EventClock, clockTime: number, dt: number?) -> { EventFire },
}

local CHANNEL_ORDER: { EventChannel } = { "hitbox", "sfx", "vfx", "custom" }

local function isFinite(n: any): boolean
	return type(n) == "number" and n == n and n ~= math.huge and n ~= -math.huge
end

function AnimRuntimeLayers.newEventClock(events: { ClipEvent }?, opts: EventClockOptions?): EventClock
	local o: EventClockOptions = opts or {}
	local sorted: { IndexedEvent } = {}
	local maxT = 0
	for i, ev in events or {} do
		if type(ev) == "table" and type(ev.name) == "string" and isFinite(ev.t) then
			table.insert(sorted, {
				name = ev.name,
				t = ev.t,
				origIndex = i,
				value = ev.value,
				payload = ev.payload,
			})
			if ev.t > maxT then
				maxT = ev.t
			end
		end
	end
	table.sort(sorted, function(a, b)
		if a.t ~= b.t then
			return a.t < b.t
		end
		return a.origIndex < b.origIndex
	end)

	local listeners: { [string]: { [EventChannel]: { EventCallback } } } = {}
	local fired: { [number]: boolean } = {}

	local clock: any = {
		duration = if isFinite(o.duration) and (o.duration :: number) > 0 then o.duration :: number else maxT,
		loop = o.loop == true,
		eps = if isFinite(o.eps) and (o.eps :: number) >= 0 then o.eps :: number else 1e-4,
		pass = 1,
		cancelled = false,
		enteredAt = 0,
		lastTime = -math.huge,
		freezeRemaining = 0,
		freezeUntil = nil,
	}

	function clock:onChannel(eventName: string, channel: EventChannel, fn: EventCallback)
		local byEvent = listeners[eventName]
		if not byEvent then
			byEvent = {}
			listeners[eventName] = byEvent
		end
		local list = byEvent[channel]
		if not list then
			list = {}
			byEvent[channel] = list
		end
		table.insert(list, fn)
	end

	function clock:on(eventName: string, handlers: EventHandlers)
		for _, ch in CHANNEL_ORDER do
			local fn = (handlers :: any)[ch]
			if type(fn) == "function" then
				self:onChannel(eventName, ch, fn)
			end
		end
	end

	function clock:freeze(durationSeconds: number, now: number?)
		if not isFinite(durationSeconds) or durationSeconds <= 0 then
			return
		end
		if isFinite(now) then
			local target = (now :: number) + durationSeconds
			if self.freezeUntil == nil or target > self.freezeUntil then
				self.freezeUntil = target
			end
		else
			self.freezeRemaining = math.max(self.freezeRemaining, durationSeconds)
		end
	end

	function clock:isFrozen(now: number?): boolean
		if self.freezeRemaining > 1e-6 then
			return true
		end
		if self.freezeUntil ~= nil and isFinite(now) then
			return (now :: number) < (self.freezeUntil :: number)
		end
		return false
	end

	function clock:cancel()
		self.cancelled = true
	end

	function clock:reset(startTime: number?)
		self.pass += 1
		self.cancelled = false
		self.enteredAt = if isFinite(startTime) then startTime :: number else 0
		self.lastTime = -math.huge
		self.freezeRemaining = 0
		self.freezeUntil = nil
		table.clear(fired)
	end

	local function fireDueUpTo(self: any, limitTime: number, clockTime: number, out: { EventFire })
		for idx, ev in sorted do
			if not fired[idx] and ev.t >= self.enteredAt - self.eps and ev.t <= limitTime + self.eps then
				fired[idx] = true
				local byEvent = listeners[ev.name]
				if byEvent then
					for _, ch in CHANNEL_ORDER do
						local list = byEvent[ch]
						if list then
							for _, fn in list do
								local rec: EventFire = {
									name = ev.name,
									channel = ch,
									index = ev.origIndex,
									time = ev.t,
									clockTime = clockTime,
									late = math.max(0, clockTime - ev.t),
									pass = self.pass,
									value = ev.value,
									payload = ev.payload,
								}
								table.insert(out, rec)
								fn(rec)
							end
						end
					end
				end
			end
		end
	end

	function clock:advance(clockTime: number, dt: number?): { EventFire }
		local out: { EventFire } = {}
		if self.cancelled or not isFinite(clockTime) then
			return out
		end
		if self.freezeRemaining > 0 then
			if isFinite(dt) and (dt :: number) > 0 then
				self.freezeRemaining = math.max(0, self.freezeRemaining - (dt :: number))
			end
			if self.freezeRemaining > 1e-6 then
				return out
			end
		end
		if self.freezeUntil ~= nil then
			if clockTime < (self.freezeUntil :: number) then
				return out
			end
			self.freezeUntil = nil
		end

		if self.loop and self.lastTime > -math.huge and clockTime + self.eps < self.lastTime then
			-- Finish tail markers before wrap, then begin new loop pass cleanly
			local tailEnd = if self.duration > 0 then self.duration else math.huge
			fireDueUpTo(self, tailEnd, self.duration > 0 and self.duration or self.lastTime, out)
			self.pass += 1
			self.enteredAt = 0
			table.clear(fired)
		elseif not self.loop and self.lastTime > -math.huge and clockTime < self.lastTime then
			-- Non-looping jitter/rewind never double-fires events already crossed in this pass
			return out
		end

		self.lastTime = clockTime
		fireDueUpTo(self, clockTime, clockTime, out)
		return out
	end

	return clock :: EventClock
end

-- ---------------------------------------------------------------------------
-- 2A. Procedural Turn-Lean Solver
-- ---------------------------------------------------------------------------

export type TurnLeanState = {
	rollRad: number,
	pitchRad: number,
	prevSpeed: number,
}

export type TurnLeanOptions = {
	maxRollDeg: number?,
	maxPitchDeg: number?,
	rollGain: number?,
	pitchGain: number?,
	speedNorm: number?,
	smoothHz: number?,
}

function AnimRuntimeLayers.newTurnLeanState(): TurnLeanState
	return { rollRad = 0, pitchRad = 0, prevSpeed = 0 }
end

function AnimRuntimeLayers.solveTurnLean(
	angularVelRadPerSec: number,
	forwardSpeed: number,
	state: TurnLeanState,
	dt: number,
	opts: TurnLeanOptions?
): (number, number, TurnLeanState)
	local o: TurnLeanOptions = opts or {}
	if not isFinite(dt) or dt <= 0 then
		return state.rollRad, state.pitchRad, state
	end
	local ang = if isFinite(angularVelRadPerSec) then angularVelRadPerSec else 0
	local spd = if isFinite(forwardSpeed) then math.max(0, forwardSpeed) else 0

	local maxRoll = math.rad(if isFinite(o.maxRollDeg) then math.abs(o.maxRollDeg :: number) else 18)
	local maxPitch = math.rad(if isFinite(o.maxPitchDeg) then math.abs(o.maxPitchDeg :: number) else 12)
	local rollGain = if isFinite(o.rollGain) then o.rollGain :: number else 0.14
	local pitchGain = if isFinite(o.pitchGain) then o.pitchGain :: number else 0.008
	local speedNorm = if isFinite(o.speedNorm) and (o.speedNorm :: number) > 1e-4 then o.speedNorm :: number else 16
	local smoothHz = if isFinite(o.smoothHz) and (o.smoothHz :: number) > 0 then o.smoothHz :: number else 10

	local speedFactor = math.clamp(spd / speedNorm, 0, 1.5)
	local targetRoll = math.clamp(-ang * rollGain * speedFactor, -maxRoll, maxRoll)
	local accel = math.clamp((spd - state.prevSpeed) / math.max(dt, 1e-4), -120, 120)
	local targetPitch = math.clamp(accel * pitchGain, -maxPitch, maxPitch)

	local alpha = 1 - math.exp(-smoothHz * math.min(dt, 0.25))
	local nextState: TurnLeanState = {
		rollRad = state.rollRad + (targetRoll - state.rollRad) * alpha,
		pitchRad = state.pitchRad + (targetPitch - state.pitchRad) * alpha,
		prevSpeed = spd,
	}
	return nextState.rollRad, nextState.pitchRad, nextState
end

-- ---------------------------------------------------------------------------
-- 2B. Target Look-At Head/Torso Blend
-- ---------------------------------------------------------------------------

export type LookAtState = {
	bodyYaw: number,
	headYaw: number,
	headPitch: number,
	weight: number,
}

export type LookAtOptions = {
	active: boolean?,
	permit: number?,
	bodyShare: number?,
	maxBodyDeg: number?,
	maxYawDeg: number?,
	maxPitchDeg: number?,
	blendSpeed: number?,
	twist: number?,
}

function AnimRuntimeLayers.newLookAtState(): LookAtState
	return { bodyYaw = 0, headYaw = 0, headPitch = 0, weight = 0 }
end

function AnimRuntimeLayers.solveLookAtBlend(
	localX: number,
	localY: number,
	localZ: number,
	state: LookAtState,
	dt: number,
	opts: LookAtOptions?
): LookAtState
	local o: LookAtOptions = opts or {}
	local active = if o.active == nil then true else o.active
	local permit = if isFinite(o.permit) then math.clamp(o.permit :: number, 0, 1) else 1
	local speed = if isFinite(o.blendSpeed) and (o.blendSpeed :: number) > 0 then o.blendSpeed :: number else 12
	local alpha = if isFinite(dt) and dt > 0 then 1 - math.exp(-speed * math.min(dt, 0.25)) else 1

	local tBody, tHead, tPitch, tWeight = 0, 0, 0, 0
	if active and permit > 0 and isFinite(localX) and isFinite(localY) and isFinite(localZ) then
		local rawYaw, rawPitch = AnimLayers.lookRaw(localX, localY, localZ)
		local bodyShare = if isFinite(o.bodyShare) then o.bodyShare :: number else 0.35
		local bYaw, hYaw, hPitch = AnimLayers.lookSplit(
			rawYaw,
			rawPitch,
			bodyShare,
			o.maxBodyDeg or 24,
			o.maxYawDeg or 65,
			o.maxPitchDeg or 32,
			o.twist or 0
		)
		tBody = bYaw * permit
		tHead = hYaw * permit
		tPitch = hPitch * permit
		tWeight = permit * AnimLayers.lookWeight(rawYaw, (o.maxBodyDeg or 24) + (o.maxYawDeg or 65))
	end

	return {
		bodyYaw = state.bodyYaw + (tBody - state.bodyYaw) * alpha,
		headYaw = state.headYaw + (tHead - state.headYaw) * alpha,
		headPitch = state.headPitch + (tPitch - state.headPitch) * alpha,
		weight = state.weight + (tWeight - state.weight) * alpha,
	}
end

-- ---------------------------------------------------------------------------
-- 2C. Slope Foot-Planting Pitch/Offset Helper
-- ---------------------------------------------------------------------------

export type SlopePlantOptions = {
	maxStepDrop: number?,
	maxFootLift: number?,
	maxSlopeDeg: number?,
	footBaseOffset: number?,
}

export type SlopePlantResult = {
	pelvisOffsetY: number,
	leftFootOffsetY: number,
	rightFootOffsetY: number,
	footPitchRad: number,
	footRollRad: number,
	slopeAngleRad: number,
}

function AnimRuntimeLayers.solveSlopeFootPlant(
	leftHitY: number?,
	rightHitY: number?,
	rootY: number,
	normalX: number,
	normalY: number,
	normalZ: number,
	forwardX: number,
	forwardZ: number,
	opts: SlopePlantOptions?
): SlopePlantResult
	local o: SlopePlantOptions = opts or {}
	local maxDrop = if isFinite(o.maxStepDrop) then math.max(0, o.maxStepDrop :: number) else 1.15
	local maxLift = if isFinite(o.maxFootLift) then math.max(0, o.maxFootLift :: number) else 1.25
	local maxSlope = math.rad(if isFinite(o.maxSlopeDeg) then math.abs(o.maxSlopeDeg :: number) else 35)
	local baseOffset = if isFinite(o.footBaseOffset) then o.footBaseOffset :: number else 3.0

	-- Normalize terrain normal & character heading
	local nx = if isFinite(normalX) then normalX else 0
	local ny = if isFinite(normalY) then normalY else 1
	local nz = if isFinite(normalZ) then normalZ else 0
	local nLen = math.sqrt(nx * nx + ny * ny + nz * nz)
	if nLen > 1e-6 then
		nx, ny, nz = nx / nLen, ny / nLen, nz / nLen
	else
		nx, ny, nz = 0, 1, 0
	end

	local fx = if isFinite(forwardX) then forwardX else 0
	local fz = if isFinite(forwardZ) then forwardZ else -1
	local fLen = math.sqrt(fx * fx + fz * fz)
	if fLen > 1e-6 then
		fx, fz = fx / fLen, fz / fLen
	else
		fx, fz = 0, -1
	end
	-- Character right vector on XZ plane (forward x up = (-fz, 0, fx))
	local rx, rz = -fz, fx

	local slopeAngle = math.acos(math.clamp(ny, -1, 1))
	local fwdDot = nx * fx + nz * fz
	local rightDot = nx * rx + nz * rz
	-- Uphill (+fwdDot < 0 when facing into slope normal) pitches toes UP (+pitch)
	local footPitch = math.clamp(math.atan2(-fwdDot, math.max(ny, 1e-4)), -maxSlope, maxSlope)
	local footRoll = math.clamp(math.atan2(rightDot, math.max(ny, 1e-4)), -maxSlope, maxSlope)

	local expectedFloorY = (if isFinite(rootY) then rootY else 0) - baseOffset
	local leftDelta = if isFinite(leftHitY) then (leftHitY :: number) - expectedFloorY else 0
	local rightDelta = if isFinite(rightHitY) then (rightHitY :: number) - expectedFloorY else 0

	-- Drop pelvis only down to reach the lower foot without stretching, lift higher foot to stay out of terrain
	local lowDelta = math.min(leftDelta, rightDelta)
	local pelvisOffsetY = if lowDelta < 0 then math.clamp(lowDelta, -maxDrop, 0) else 0
	local leftFootOffsetY = math.clamp(leftDelta - pelvisOffsetY, -maxDrop, maxLift)
	local rightFootOffsetY = math.clamp(rightDelta - pelvisOffsetY, -maxDrop, maxLift)

	return {
		pelvisOffsetY = pelvisOffsetY,
		leftFootOffsetY = leftFootOffsetY,
		rightFootOffsetY = rightFootOffsetY,
		footPitchRad = footPitch,
		footRollRad = footRoll,
		slopeAngleRad = slopeAngle,
	}
end

-- ---------------------------------------------------------------------------
-- 2D. Hit-Stop + Camera-Kick Envelope Tied to `Hit`
-- ---------------------------------------------------------------------------

export type ImpactEnvelopeOptions = {
	defaultHitstopSeconds: number?,
	defaultKickAmp: number?,
	defaultHalflife: number?,
	defaultKickDir: { number }?,
}

export type ImpactTriggerOptions = {
	hitstopSeconds: number?,
	kickAmp: number?,
	halflife: number?,
	kickDir: { number }?,
}

export type ImpactEnvelope = {
	defaultHitstopSeconds: number,
	defaultKickAmp: number,
	defaultHalflife: number,
	defaultKickDir: { number },
	hitTime: number?,
	freezeUntil: number,
	kickAmp: number,
	kickHalflife: number,
	kickDir: { number },
	hitCount: number,
}

export type ImpactSample = {
	frozen: boolean,
	timeScale: number,
	freezeRemaining: number,
	kickMagnitude: number,
	cameraKickOffset: { x: number, y: number, z: number },
}

local function normalizeDir3(dir: { number }?): { number }
	if type(dir) ~= "table" then
		return { 0, 0, 1 }
	end
	local x = if isFinite(dir[1]) then dir[1] else 0
	local y = if isFinite(dir[2]) then dir[2] else 0
	local z = if isFinite(dir[3]) then dir[3] else 0
	local m = math.sqrt(x * x + y * y + z * z)
	if m < 1e-6 then
		return { 0, 0, 1 }
	end
	return { x / m, y / m, z / m }
end

function AnimRuntimeLayers.newImpactEnvelope(opts: ImpactEnvelopeOptions?): ImpactEnvelope
	local o: ImpactEnvelopeOptions = opts or {}
	return {
		defaultHitstopSeconds = if isFinite(o.defaultHitstopSeconds)
			then math.max(0, o.defaultHitstopSeconds :: number)
			else 0.06,
		defaultKickAmp = if isFinite(o.defaultKickAmp) then math.max(0, o.defaultKickAmp :: number) else 0.35,
		defaultHalflife = if isFinite(o.defaultHalflife) and (o.defaultHalflife :: number) > 0
			then o.defaultHalflife :: number
			else 0.035,
		defaultKickDir = normalizeDir3(o.defaultKickDir),
		hitTime = nil,
		freezeUntil = -math.huge,
		kickAmp = 0,
		kickHalflife = 0.035,
		kickDir = { 0, 0, 1 },
		hitCount = 0,
	}
end

function AnimRuntimeLayers.triggerHit(env: ImpactEnvelope, hitTime: number, opts: ImpactTriggerOptions?)
	if not isFinite(hitTime) then
		return
	end
	local o: ImpactTriggerOptions = opts or {}
	local dur = if isFinite(o.hitstopSeconds) then math.max(0, o.hitstopSeconds :: number) else env.defaultHitstopSeconds
	local amp = if isFinite(o.kickAmp) then math.max(0, o.kickAmp :: number) else env.defaultKickAmp
	local hl = if isFinite(o.halflife) and (o.halflife :: number) > 0 then o.halflife :: number else env.defaultHalflife
	local dir = if o.kickDir ~= nil then normalizeDir3(o.kickDir) else env.defaultKickDir

	env.hitTime = hitTime
	env.freezeUntil = math.max(env.freezeUntil, hitTime + dur)
	env.kickAmp = amp
	env.kickHalflife = hl
	env.kickDir = dir
	env.hitCount += 1
end

function AnimRuntimeLayers.sampleImpact(env: ImpactEnvelope, now: number): ImpactSample
	if not isFinite(now) or env.hitTime == nil then
		return {
			frozen = false,
			timeScale = 1,
			freezeRemaining = 0,
			kickMagnitude = 0,
			cameraKickOffset = { x = 0, y = 0, z = 0 },
		}
	end
	local freezeRem = math.max(0, env.freezeUntil - now)
	local frozen = freezeRem > 1e-6
	local elapsed = now - (env.hitTime :: number)
	local mag = if elapsed >= 0 then AnimLayers.kick(elapsed, env.kickAmp, env.kickHalflife) else 0
	if mag < 1e-5 then
		mag = 0
	end
	return {
		frozen = frozen,
		timeScale = if frozen then 0 else 1,
		freezeRemaining = freezeRem,
		kickMagnitude = mag,
		cameraKickOffset = {
			x = env.kickDir[1] * mag,
			y = env.kickDir[2] * mag,
			z = env.kickDir[3] * mag,
		},
	}
end

-- Bind an ImpactEnvelope directly to an EventClock's `Hit` events so hit-stop + camera kick run on the single clock.
function AnimRuntimeLayers.bindImpactToClock(
	clock: EventClock,
	env: ImpactEnvelope,
	opts: { freezeClock: boolean?, hitstopSeconds: number?, kickAmp: number?, kickDir: { number }? }?
)
	local o = opts or {}
	local freezeClock = if o.freezeClock == nil then true else o.freezeClock
	clock:onChannel("Hit", "vfx", function(ev: EventFire)
		local p = if type(ev.payload) == "table" then ev.payload else {}
		local hs = if isFinite(p.hitstop)
			then p.hitstop
			elseif isFinite(o.hitstopSeconds) then o.hitstopSeconds
			else env.defaultHitstopSeconds
		local amp = if isFinite(p.kickAmp) then p.kickAmp else o.kickAmp
		local dir = if type(p.kickDir) == "table" then p.kickDir else o.kickDir
		AnimRuntimeLayers.triggerHit(env, ev.clockTime, {
			hitstopSeconds = hs,
			kickAmp = amp,
			kickDir = dir,
		})
		if freezeClock and hs > 0 then
			clock:freeze(hs, ev.clockTime)
		end
	end)
end

-- ---------------------------------------------------------------------------
-- 2E. Combo-Tree Cancel-Window / Input-Buffer State Machine
-- ---------------------------------------------------------------------------

export type CancelWindow = {
	into: { string },
	fromSeconds: number,
	toSeconds: number,
	blendSeconds: number?,
}

export type ComboNode = {
	name: string,
	durationSeconds: number,
	cancels: { CancelWindow },
}

export type ComboTransition = {
	transitioned: boolean,
	from: string?,
	to: string?,
	reason: string?,
	blendSeconds: number,
	comboStep: number,
}

export type ComboSnapshot = {
	currentMove: string?,
	moveTime: number,
	comboStep: number,
	bufferedMove: string?,
	inCancelWindow: boolean,
}

export type ComboMachineOptions = {
	bufferSeconds: number?,
	staleSeconds: number?,
	comboResetGap: number?,
	defaultBlend: number?,
}

export type ComboMachine = {
	start: (self: ComboMachine, moveName: string, now: number) -> ComboTransition,
	bufferInput: (self: ComboMachine, targetMove: string, now: number) -> ComboTransition,
	canCancelNow: (self: ComboMachine, targetMove: string) -> (boolean, number),
	step: (self: ComboMachine, dt: number, now: number, hitstopActive: boolean?) -> ComboTransition,
	state: (self: ComboMachine) -> ComboSnapshot,
}

local function normalizeComboNodes(tree: any, defaultBlend: number): { [string]: ComboNode }
	local nodes: { [string]: ComboNode } = {}
	if type(tree) ~= "table" then
		return nodes
	end

	local rawMap = tree.nodes or tree.moves or tree
	if type(rawMap) ~= "table" then
		return nodes
	end

	for key, raw in rawMap do
		if type(raw) == "table" then
			local name = if type(raw.name) == "string" then raw.name elseif type(key) == "string" then key else nil
			if not name then
				continue
			end
			local fps = 60
			local dur = 0.5
			if type(raw.frames) == "table" then
				fps = math.max(1, tonumber(raw.frames.fps) or 60)
				local total = (tonumber(raw.frames.startup) or 0)
					+ (tonumber(raw.frames.active) or 1)
					+ (tonumber(raw.frames.recovery) or 0)
				if total > 0 then
					dur = total / fps
				end
			elseif isFinite(raw.fps) and (raw.fps :: number) > 0 then
				fps = raw.fps
			end
			if isFinite(raw.duration) and (raw.duration :: number) > 0 then
				dur = raw.duration
			elseif isFinite(raw.durationSeconds) and (raw.durationSeconds :: number) > 0 then
				dur = raw.durationSeconds
			end

			local cancels: { CancelWindow } = {}
			local function addCancelWindow(w: any)
				if type(w) ~= "table" then
					return
				end
				local targets: { string } = {}
				if type(w.into) == "table" then
					for _, t in w.into do
						if type(t) == "string" then
							table.insert(targets, t)
						end
					end
				elseif type(w.into) == "string" then
					table.insert(targets, w.into)
				elseif type(w.to) == "string" and w.fromSeconds ~= nil then
					table.insert(targets, w.to)
				end
				if #targets == 0 then
					return
				end
				local fromS: number
				local toS: number
				if isFinite(w.fromSeconds) or isFinite(w.toSeconds) then
					fromS = if isFinite(w.fromSeconds) then w.fromSeconds else 0
					toS = if isFinite(w.toSeconds) then w.toSeconds else dur
				elseif isFinite(w.from_s) or isFinite(w.to_s) then
					fromS = if isFinite(w.from_s) then w.from_s else 0
					toS = if isFinite(w.to_s) then w.to_s else dur
				else
					local fromF = if isFinite(w.from) then w.from else 0
					local toF = if isFinite(w.to) then w.to else math.floor(dur * fps)
					fromS = fromF / fps
					toS = toF / fps
				end
				table.insert(cancels, {
					into = targets,
					fromSeconds = math.max(0, fromS),
					toSeconds = math.max(fromS, toS),
					blendSeconds = if isFinite(w.blendSeconds)
						then w.blendSeconds
						elseif isFinite(w.blend) then w.blend
						elseif isFinite(w.crossfade_s) then w.crossfade_s
						else defaultBlend,
				})
			end

			if type(raw.cancel) == "table" then
				addCancelWindow(raw.cancel)
			end
			for _, w in raw.cancels or raw.cancel_windows or {} do
				addCancelWindow(w)
			end

			nodes[name] = {
				name = name,
				durationSeconds = dur,
				cancels = cancels,
			}
		end
	end

	-- Support top-level edges / transitions list: { { from, to, cancel_from_s/from, cancel_to_s/to, blend_s } }
	for _, edge in tree.transitions or tree.edges or {} do
		if type(edge) == "table" and type(edge.from) == "string" and type(edge.to) == "string" then
			local src = nodes[edge.from]
			if src then
				local fromS = if isFinite(edge.cancel_from_s)
					then edge.cancel_from_s
					elseif isFinite(edge.from_s) then edge.from_s
					elseif isFinite(edge.window_start) then edge.window_start
					else src.durationSeconds * 0.5
				local toS = if isFinite(edge.cancel_to_s)
					then edge.cancel_to_s
					elseif isFinite(edge.to_s) then edge.to_s
					elseif isFinite(edge.window_end) then edge.window_end
					else src.durationSeconds
				table.insert(src.cancels, {
					into = { edge.to },
					fromSeconds = math.max(0, fromS),
					toSeconds = math.max(fromS, toS),
					blendSeconds = if isFinite(edge.crossfade_s)
						then edge.crossfade_s
						elseif isFinite(edge.blend) then edge.blend
						else defaultBlend,
				})
			end
		end
	end

	return nodes
end

function AnimRuntimeLayers.newComboMachine(comboTree: any, opts: ComboMachineOptions?): ComboMachine
	local o: ComboMachineOptions = opts or {}
	local bufferWindow = if isFinite(o.bufferSeconds) then math.max(0, o.bufferSeconds :: number) else 0.2
	local staleSeconds = if isFinite(o.staleSeconds) then math.max(0.05, o.staleSeconds :: number) else 0.8
	local resetGap = if isFinite(o.comboResetGap) then math.max(0, o.comboResetGap :: number) else 0.9
	local defaultBlend = if isFinite(o.defaultBlend) then math.max(0, o.defaultBlend :: number) else 0.08
	local nodes = normalizeComboNodes(comboTree, defaultBlend)

	local currentMove: string? = nil
	local moveTime = 0
	local comboStep = 0
	local lastEndedAt = -math.huge
	local buffered: { target: string, madeAt: number }? = nil

	local function noTransition(reason: string?): ComboTransition
		return {
			transitioned = false,
			from = currentMove,
			to = nil,
			reason = reason,
			blendSeconds = 0,
			comboStep = comboStep,
		}
	end

	local function findCancelWindow(node: ComboNode, targetMove: string): (boolean, number, number)
		-- Returns (allowedNow, waitSeconds, blendSeconds)
		local bestWait = math.huge
		local bestBlend = defaultBlend
		for _, w in node.cancels do
			if table.find(w.into, targetMove) ~= nil then
				if moveTime >= w.fromSeconds - 1e-6 and moveTime <= w.toSeconds + 1e-6 then
					return true, 0, w.blendSeconds or defaultBlend
				elseif moveTime < w.fromSeconds then
					local wait = w.fromSeconds - moveTime
					if wait < bestWait then
						bestWait = wait
						bestBlend = w.blendSeconds or defaultBlend
					end
				end
			end
		end
		-- Fallback: move end
		local toEnd = math.max(0, node.durationSeconds - moveTime)
		if toEnd < bestWait then
			bestWait = toEnd
		end
		return false, bestWait, bestBlend
	end

	local machine: any = {}

	function machine:canCancelNow(targetMove: string): (boolean, number)
		if not currentMove then
			return false, defaultBlend
		end
		local node = nodes[currentMove]
		if not node then
			return false, defaultBlend
		end
		local ok, _, blend = findCancelWindow(node, targetMove)
		return ok, blend
	end

	function machine:start(moveName: string, now: number): ComboTransition
		if not nodes[moveName] then
			return noTransition("unknown_move")
		end
		local prev = currentMove
		if not prev and (now - lastEndedAt > resetGap) then
			comboStep = 0
		end
		comboStep += 1
		currentMove = moveName
		moveTime = 0
		buffered = nil
		return {
			transitioned = true,
			from = prev,
			to = moveName,
			reason = if prev then "cancel" else "start",
			blendSeconds = if prev then defaultBlend else 0,
			comboStep = comboStep,
		}
	end

	function machine:bufferInput(targetMove: string, now: number): ComboTransition
		if not nodes[targetMove] then
			return noTransition("unknown_move")
		end
		if not currentMove then
			return self:start(targetMove, now)
		end
		local node = nodes[currentMove]
		local canNow, waitS, blend = findCancelWindow(node, targetMove)
		if canNow then
			local prev = currentMove
			comboStep += 1
			currentMove = targetMove
			moveTime = 0
			buffered = nil
			return {
				transitioned = true,
				from = prev,
				to = targetMove,
				reason = "cancel",
				blendSeconds = blend,
				comboStep = comboStep,
			}
		end
		if waitS <= bufferWindow + 1e-6 then
			buffered = { target = targetMove, madeAt = now }
			return noTransition("buffered")
		end
		return noTransition("outside_buffer")
	end

	function machine:step(dt: number, now: number, hitstopActive: boolean?): ComboTransition
		if buffered and (now - buffered.madeAt) > staleSeconds then
			buffered = nil
		end
		if not currentMove then
			if buffered then
				local target = buffered.target
				buffered = nil
				return self:start(target, now)
			end
			return noTransition("idle")
		end
		if hitstopActive == true then
			return noTransition("hitstop")
		end
		if isFinite(dt) and dt > 0 then
			moveTime += dt
		end
		local node = nodes[currentMove]
		if buffered then
			local canNow, _, blend = findCancelWindow(node, buffered.target)
			if canNow then
				local prev = currentMove
				local target = buffered.target
				comboStep += 1
				currentMove = target
				moveTime = 0
				buffered = nil
				return {
					transitioned = true,
					from = prev,
					to = target,
					reason = "buffered_cancel",
					blendSeconds = blend,
					comboStep = comboStep,
				}
			end
		end
		if moveTime >= node.durationSeconds - 1e-6 then
			local ended = currentMove
			currentMove = nil
			moveTime = 0
			lastEndedAt = now
			if buffered then
				local target = buffered.target
				buffered = nil
				local res = self:start(target, now)
				res.from = ended
				res.reason = "buffered_chain"
				res.blendSeconds = defaultBlend
				return res
			end
			return {
				transitioned = true,
				from = ended,
				to = nil,
				reason = "completed",
				blendSeconds = 0,
				comboStep = comboStep,
			}
		end
		return noTransition("playing")
	end

	function machine:state(): ComboSnapshot
		local inCancel = false
		if currentMove then
			local node = nodes[currentMove]
			for _, w in node.cancels do
				if moveTime >= w.fromSeconds - 1e-6 and moveTime <= w.toSeconds + 1e-6 then
					inCancel = true
					break
				end
			end
		end
		return {
			currentMove = currentMove,
			moveTime = moveTime,
			comboStep = comboStep,
			bufferedMove = if buffered then buffered.target else nil,
			inCancelWindow = inCancel,
		}
	end

	return machine :: ComboMachine
end

-- ---------------------------------------------------------------------------
-- 3. AnimMatch Locomotion Bridge / Adapter
-- ---------------------------------------------------------------------------

export type LocomotionBridgeOptions = {
	crossfadeSeconds: number?,
	turnLean: TurnLeanOptions?,
	slope: SlopePlantOptions?,
	stepEventsByClip: { [string]: { ClipEvent } }?,
	onStep: EventHandlers?,
}

export type LocomotionSlopeInput = {
	leftHitY: number?,
	rightHitY: number?,
	rootY: number,
	normalX: number,
	normalY: number,
	normalZ: number,
}

export type LocomotionInput = {
	pose: { [string]: { number } },
	dt: number,
	moveX: number,
	moveZ: number,
	lookX: number,
	lookZ: number,
	speed: number,
	angularVelRadPerSec: number?,
	turnIn: number?,
	allowedClips: { [string]: boolean }?,
	slope: LocomotionSlopeInput?,
}

export type LocomotionFrame = {
	clip: string,
	frame: number,
	timeSeconds: number,
	jump: boolean,
	crossfadeSeconds: number,
	want: { number },
	turnLean: { rollRad: number, pitchRad: number },
	slope: SlopePlantResult?,
	stepEvents: { EventFire },
}

export type LocomotionBridge = {
	update: (self: LocomotionBridge, input: LocomotionInput) -> LocomotionFrame,
	reset: (self: LocomotionBridge) -> (),
	current: (self: LocomotionBridge) -> { any }?,
}

function AnimRuntimeLayers.newLocomotionBridge(db: AnimMatch.MotionDb, opts: LocomotionBridgeOptions?): LocomotionBridge
	local o: LocomotionBridgeOptions = opts or {}
	local crossfade = if isFinite(o.crossfadeSeconds) and (o.crossfadeSeconds :: number) >= 0
		then o.crossfadeSeconds :: number
		else 0.14
	local prevPose: { [string]: { number } }? = nil
	local cur: { any }? = nil
	local leanState = AnimRuntimeLayers.newTurnLeanState()
	local stepClocks: { [string]: EventClock } = {}

	if type(o.stepEventsByClip) == "table" then
		for clipName, evs in o.stepEventsByClip do
			local span = db.clips[clipName]
			local dur = if span and db.fps > 0 then span.frames / db.fps else 0
			local clk = AnimRuntimeLayers.newEventClock(evs, {
				duration = dur,
				loop = if span then span.loop else true,
			})
			if o.onStep then
				clk:on("Step", o.onStep)
			end
			stepClocks[clipName] = clk
		end
	end

	local bridge: any = {}

	function bridge:reset()
		prevPose = nil
		cur = nil
		leanState = AnimRuntimeLayers.newTurnLeanState()
		for _, clk in stepClocks do
			clk:reset(0)
		end
	end

	function bridge:current(): { any }?
		return cur
	end

	function bridge:update(input: LocomotionInput): LocomotionFrame
		local rawWant = AnimMatch.wanted(input.moveX, input.moveZ, input.lookX, input.lookZ, input.speed, input.turnIn)
		-- Normalize IEEE-754 -0.0 to +0.0 so AnimMatch's string cellKey lookup matches {0, 0, 0} cleanly
		local want = { rawWant[1] + 0, rawWant[2] + 0, (rawWant[3] or 0) + 0 }
		local clipName, frame, jump = AnimMatch.motionStep(db, prevPose, input.pose, input.dt, cur, want, input.allowedClips)

		local prevClip = if cur then cur[1] else nil
		prevPose = input.pose
		cur = { clipName, frame }

		local fps = if isFinite(db.fps) and db.fps > 0 then db.fps else 60
		local timeSeconds = frame / fps
		local angVel = if isFinite(input.angularVelRadPerSec) then input.angularVelRadPerSec :: number else want[3]
		local rollRad, pitchRad, nextLean =
			AnimRuntimeLayers.solveTurnLean(angVel, input.speed, leanState, input.dt, o.turnLean)
		leanState = nextLean

		local slopeRes: SlopePlantResult? = nil
		if input.slope then
			local sl = input.slope
			slopeRes = AnimRuntimeLayers.solveSlopeFootPlant(
				sl.leftHitY,
				sl.rightHitY,
				sl.rootY,
				sl.normalX,
				sl.normalY,
				sl.normalZ,
				input.lookX,
				input.lookZ,
				o.slope
			)
		end

		local stepEvents: { EventFire } = {}
		local clk = stepClocks[clipName]
		if clk then
			if prevClip ~= clipName then
				clk:reset(timeSeconds)
			end
			stepEvents = clk:advance(timeSeconds, input.dt)
		end

		return {
			clip = clipName,
			frame = frame,
			timeSeconds = timeSeconds,
			jump = jump,
			crossfadeSeconds = if jump then crossfade else 0,
			want = want,
			turnLean = { rollRad = rollRad, pitchRad = pitchRad },
			slope = slopeRes,
			stepEvents = stepEvents,
		}
	end

	return bridge :: LocomotionBridge
end

return AnimRuntimeLayers
