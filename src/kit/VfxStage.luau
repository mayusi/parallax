-- VfxStage (ReplicatedStorage.kit.VfxStage) — plays version-3 VFX presets (assets/effects/<name>.json with
-- "version": 3) the way pro Roblox effects are built: MANY layers, usually one sprite each, every one timed, all on
-- ONE clock. Because the clock is ours, an effect can freeze (hit-stop), run in slow motion and be held at an exact
-- moment for capture (kit vfx booth).
--   local stage = VfxStage.play(preset, cframe, { scale = 1, target = Vector3?, textures = registry, anchors = {} })
--   stage:freeze()  stage:resume()  stage:setTimeScale(0.25)  stage:advanceTo(1.2)  stage:stop()  stage.time
--   stage:release()  stops DRAWING (trails and sprites emit nothing new) while what is drawn fades by itself and
--   the rest plays out: a new swing on the same blade takes over from the last one without stacking on it
-- Layer kinds: sprite (ParticleEmitter, every engine property), beam (scrolling, growing, curved), mesh (runtime
-- EditableMesh with flowing UVs, or a primitive), decal (ground marks that glow), light, debris (on the clock),
-- screen (colour flash / grade / blur / bloom boost), impact (anime impact frame), shake, fov, sound.
-- Times: every layer has "at" (seconds) and runs over "life"; sequences ([[u, v], ...], u 0..1) run over that life.
-- Points: [x, y, z] studs in the effect's own space (x right, y up, -z forward; `scale` multiplies), a name from
-- preset.points, "target" (the caller's target, else points.target) or "@<anchor>" (a part/attachment passed in
-- opts.anchors — follows it every frame, e.g. "@blade").
-- opts.palette = { name = [r, g, b] } overrides the preset's palette for this play (an impact's chips in the hit wall's
-- colour); opts.material = the surface name `onMaterial` picks by (default: one raycast down).
local Lighting = game:GetService("Lighting")
local Players = game:GetService("Players")
local RunService = game:GetService("RunService")
local Workspace = game:GetService("Workspace")

local CraterRefs = require("./CraterRefs")
local VfxBounce = require("./VfxBounce")
local VfxBudget = require("./VfxBudget")
local VfxDebris = require("./VfxDebris")
local VfxEmit = require("./VfxEmit")
local VfxHighlight = require("./VfxHighlight")
local VfxImpactV2 = require("./VfxImpactV2")
local VfxInteract = require("./VfxInteract")
local VfxMesh = require("./VfxMesh")
local VfxMood = require("./VfxMood")
local VfxNet = require("./VfxNet")
local VfxPool = require("./VfxPool")
local VfxRockRing = require("./VfxRockRing")
local VfxShells = require("./VfxShells")
local VfxStageMath = require("./VfxStageMath")

local StageDebris = require("./vfx/StageDebris")
local StageEmitter = require("./vfx/StageEmitter")
local StageHelpers = require("./vfx/StageHelpers")
local StageImpact = require("./vfx/StageImpact")
local StageMesh = require("./vfx/StageMesh")
local StagePools = require("./vfx/StagePools")
local StagePost = require("./vfx/StagePost")
local StageSpriteBeam = require("./vfx/StageSpriteBeam")
local StageSwarm = require("./vfx/StageSwarm")

local VfxStage = {}

export type Stage = {
	time: number,
	duration: number,
	frozen: boolean,
	timeScale: number,
	finished: boolean,
	released: boolean,
	freeze: (self: Stage) -> (),
	resume: (self: Stage) -> (),
	setTimeScale: (self: Stage, s: number) -> (),
	advanceTo: (self: Stage, t: number) -> (),
	stop: (self: Stage) -> (),
	release: (self: Stage) -> (),
	[string]: any,
}

local rng = Random.new()

-- the client's ONE mood stack (src/kit/VfxMood.luau): every world layer and impact frame pushes what it wants into
-- it; the scene's own Lighting / Atmosphere value of a key is read once and written back when the last effect lets go
local LIGHT_KEYS = {
	exposure = "ExposureCompensation",
	brightness = "Brightness",
	ambient = "OutdoorAmbient",
	fogEnd = "FogEnd",
	fogStart = "FogStart",
	fogColor = "FogColor",
}
local ATMO_KEYS = {
	["atmo.density"] = "Density",
	["atmo.offset"] = "Offset",
	["atmo.color"] = "Color",
	["atmo.decay"] = "Decay",
	["atmo.glare"] = "Glare",
	["atmo.haze"] = "Haze",
}
local mood = VfxMood.new(function(key: string): any
	local l = LIGHT_KEYS[key]
	if l then
		return (Lighting :: any)[l]
	end
	local a = ATMO_KEYS[key]
	local atmo = if a then Lighting:FindFirstChildOfClass("Atmosphere") else nil
	return if atmo then (atmo :: any)[a] else nil
end, function(key: string, value: any)
	local l = LIGHT_KEYS[key]
	if l then
		(Lighting :: any)[l] = value
		return
	end
	local a = ATMO_KEYS[key]
	local atmo = if a then Lighting:FindFirstChildOfClass("Atmosphere") else nil
	if atmo then
		(atmo :: any)[a] = value
	end
end)
VfxStage._mood = mood -- (read by the specs and a Studio probe: how many effects hold the scene's mood)

-- the client's Highlight slots (src/kit/VfxHighlight.luau): the engine draws 31 at most; every Highlight the runtime
-- turns on claims one first - a fighter's aura and the impact frame's silhouettes as HEROES, an effect's outlines
-- below them - so a busy fight never loses the attacker's or the victim's rim to a far spark's outline
local highlightSlots = VfxHighlight.new()
VfxStage._highlights = highlightSlots

-- the terrain cells the client's crater layers hold (src/kit/CraterRefs.luau): two bowls that overlap give the ground
-- back only when the last of them ends, as it was before the first (each wrote its own snapshot back: clobbered)
local craterCells = CraterRefs.new()
VfxStage._craterCells = craterCells

-- single-coordinator post-processing stack (src/kit/VfxImpactV2.luau): manages ONE shared ColorCorrectionEffect +
-- BloomEffect + Lighting exposure (routed through mood) so screen and impact layers never stack duplicate CCs
local sharedCC: ColorCorrectionEffect? = nil
local function getSharedCC(create: boolean): ColorCorrectionEffect?
	if sharedCC and sharedCC.Parent then
		return sharedCC
	end
	local existing = Lighting:FindFirstChild("KitVfxPostCC")
	if existing and existing:IsA("ColorCorrectionEffect") then
		sharedCC = existing
		return existing
	end
	if not create then
		return nil
	end
	local cc = Instance.new("ColorCorrectionEffect")
	cc.Name = "KitVfxPostCC"
	cc.Enabled = false
	cc.Parent = Lighting
	sharedCC = cc
	return cc
end

local postExposureToken = {}
local postStack: VfxImpactV2.PostStack
postStack = VfxImpactV2.newPostStack(function(key: string): any
	return StagePost.readPostKey(key, mood, getSharedCC)
end, function(key: string, value: any)
	StagePost.writePostKey(key, value, postStack, mood, postExposureToken, getSharedCC)
end)
VfxStage._postStack = postStack

-- zero-GC instance pools (src/kit/VfxPool.luau) for stage plain parts, attachments, emitters, lights, and beams
local partPool = VfxPool.new(StagePools.createPart, StagePools.resetPart, 128)
local attachmentPool = VfxPool.new(StagePools.createAttachment, StagePools.resetAttachment, 128)
local emitterPool = VfxPool.new(StagePools.createEmitter, StagePools.resetEmitter, 128)
local lightPool = VfxPool.new(StagePools.createLight, StagePools.resetLight, 64)
local beamPool = VfxPool.new(StagePools.createBeam, StagePools.resetBeam, 64)

VfxStage._partPool = partPool
VfxStage._attachmentPool = attachmentPool
VfxStage._emitterPool = emitterPool
VfxStage._lightPool = lightPool
VfxStage._beamPool = beamPool

function VfxStage.prewarmPools(
	parts: number?,
	attachments: number?,
	emittersCount: number?,
	lightsCount: number?,
	beamsCount: number?
)
	partPool:prewarm(parts or 24)
	attachmentPool:prewarm(attachments or 32)
	emitterPool:prewarm(emittersCount or 32)
	lightPool:prewarm(lightsCount or 12)
	beamPool:prewarm(beamsCount or 16)
end

function VfxStage.poolStats()
	return {
		parts = partPool:stats(),
		attachments = attachmentPool:stats(),
		emitters = emitterPool:stats(),
		lights = lightPool:stats(),
		beams = beamPool:stats(),
		shells = VfxShells.stats(),
	}
end

-- lightweight rolling client FPS EMA for VfxPool.evaluateLOD(distance, fps)
local fpsEma = 60
local fpsTracked = false
local function trackFps()
	if fpsTracked or not RunService:IsClient() then
		return
	end
	fpsTracked = true
	RunService.Heartbeat:Connect(function(dt: number)
		if dt > 1e-4 and dt < 1 then
			local instFps = math.clamp(1 / dt, 1, 240)
			fpsEma = fpsEma * 0.9 + instFps * 0.1
		end
	end)
end
trackFps()

function VfxStage.fps(): number
	return fpsEma
end

-- turn a Highlight on (if it gets a slot) or off (giving its slot back); a hero that took a lower one's slot turns
-- that one off - its own updater asks again next frame and is refused while the client is full
local function lightUp(h: Highlight, priority: number, on: boolean)
	if not on then
		highlightSlots:release(h)
		h.Enabled = false
		return
	end
	local ok, lost = highlightSlots:claim(h, priority)
	if lost ~= nil and typeof(lost) == "Instance" and (lost :: Instance):IsA("Highlight") then
		(lost :: Highlight).Enabled = false
	end
	h.Enabled = ok
end

-- ---------------------------------------------------------------- value helpers
local rgb = StageHelpers.rgb
local checkPalette = StageHelpers.checkPalette

-- which cell of a sheet a mesh layer shows now (pure: no game API; kit/selftest/vfx/dissolve/run.py runs THIS text and
-- the player's twin on one sweep, so the game and the player cannot drift apart). OneShot spreads the cells over the
-- layer's life u, or - "over": [u0, u1] - over that part of it: the first cell until u0, the last from u1 (a baked
-- dissolve, kit vfx dissolve: the texture whole, then breaking up, then gone). Any other mode runs at fps
local function sheetFrame(fb: any, u: number, age: number, frames: number, start: number): number
	if fb.mode == "OneShot" then
		local uu = u
		if type(fb.over) == "table" then
			local u0 = if type(fb.over[1]) == "number" then fb.over[1] else 0
			local u1 = if type(fb.over[2]) == "number" then fb.over[2] else 1
			uu = math.clamp((u - u0) / math.max(u1 - u0, 1e-4), 0, 1)
		end
		return math.min(math.floor(uu * frames), frames - 1)
	end
	return (math.floor(age * (fb.fps or 24)) + start) % frames
end
-- (end of sheetFrame)

-- A LENS FLARE's pictures for a light at (lx, ly) of the screen (0,0 top left): a glow on the light, a level streak
-- through it, and ghosts on the line from the light through the middle of the screen (kit/vfx/flare.py `marks` is
-- the rule; kit/vfx/player/player.js `flareMarks` is the same text in JavaScript; kit/selftest/vfx/flare/run.py
-- parity runs all three). Sizes are shares of the screen's HEIGHT
local FLARE_K = { 0.35, 0.62, 0.9, 1.25, 1.6, 1.85, 2.1, 2.4 }
local FLARE_S = { 0.22, 0.4, 0.16, 0.6, 0.3, 0.9, 0.25, 0.5 }
local FLARE_A = { 0.5, 0.35, 0.6, 0.25, 0.4, 0.18, 0.45, 0.2 }
local function flareMarks(lx: number, ly: number, aspect: number, f: any): { any }
	local size = if type(f.size) == "number" then f.size else 0.18
	local n = math.clamp(math.floor(if type(f.ghosts) == "number" then f.ghosts else 5), 0, 8)
	local streak = if type(f.streak) == "number" then f.streak else 0
	local squeeze = math.clamp(if type(f.squeeze) == "number" then f.squeeze else 1, 1, 3)
	local d = math.max(math.abs(lx - 0.5), math.abs(ly - 0.5)) * 2
	local vis = if d <= 1 then 1 elseif d >= 1.3 then 0 else 1 - (d - 1) / 0.3
	local out: { any } = {}
	if vis <= 0 then
		return out
	end
	table.insert(out, { kind = 1, i = 0, x = lx, y = ly, w = size, h = size, a = vis, c = 0 })
	if streak > 0 then
		table.insert(
			out,
			{ kind = 2, i = 0, x = lx, y = ly, w = streak * aspect, h = size * 0.35, a = vis * 0.9, c = 0 }
		)
	end
	for i = 1, n do
		local s = size * FLARE_S[i]
		table.insert(out, {
			kind = 3,
			i = i,
			x = lx + (0.5 - lx) * FLARE_K[i],
			y = ly + (0.5 - ly) * FLARE_K[i],
			w = s * squeeze,
			h = s,
			a = vis * FLARE_A[i],
			c = i / n,
		})
	end
	return out
end
-- (end of flareMarks)

-- A MESH TRAIL'S HISTORY (the owner's limitations file, F-R01): the ribbon is drawn through the places its host was.
-- A stage that is RELEASED stops emitting (its particles and its flat Trails did; the ribbon went on taking samples
-- for as long as its layer lived): no new sample is taken, the tail it has ages out, and then the ribbon is done.
-- does the ribbon take a sample at time t (its layer alive, its host there, the stage not released)
local function ribbonEmits(t: number, at: number, life: number, hostThere: boolean, released: boolean): boolean
	return t >= at and (t - at) / life <= 1 and hostThere and not released
end
-- one frame of the history: a new sample when `sample` is given (asked for only then), samples older than `lifetime`
-- dropped, never more than `samples` of them
local function ribbonHistory(hist: { any }, t: number, lifetime: number, samples: number, sample: (() -> (any, any))?)
	if sample then
		local last = hist[#hist]
		if not last or t > last.t then
			local a, b = sample()
			table.insert(hist, { t = t, a = a, b = b })
		end
	end
	while hist[1] and t - hist[1].t > lifetime do
		table.remove(hist, 1)
	end
	while #hist > samples do
		table.remove(hist, 1)
	end
end
-- is the ribbon finished (back to the pool now): its tail is gone AND it will take no more samples - its layer's
-- life is over (u > 1) or its stage was released
local function ribbonDone(u: number, released: boolean, count: number): boolean
	return count == 0 and (u > 1 or released)
end
-- (end of the ribbon's rules)

-- THE MIDDLE OF A BAKED FRAME'S BOX (the VFX methods audit, stage 26): the engine centres a MeshPart on the bounds of
-- the mesh it was made from - for a mesh sequence, its FIRST frame's - so the file's own origin (the water at rest,
-- the ground the sand lies on, the pole a cloth hangs from) is NOT where the layer's point is. With "pivot": "origin"
-- the stage moves the part by this middle, and the file's origin sits on the point. frame = { x, y, z, x, y, z ... }
local function seqMiddle(frame: { number }): (number, number, number)
	local x0, x1, y0, y1, z0, z1 = math.huge, -math.huge, math.huge, -math.huge, math.huge, -math.huge
	for k = 1, #frame - 2, 3 do
		x0, x1 = math.min(x0, frame[k]), math.max(x1, frame[k])
		y0, y1 = math.min(y0, frame[k + 1]), math.max(y1, frame[k + 1])
		z0, z1 = math.min(z0, frame[k + 2]), math.max(z1, frame[k + 2])
	end
	if x0 > x1 then
		return 0, 0, 0
	end
	return (x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2
end
-- (end of seqMiddle)

-- A PIECE THAT COMES TO REST: one step of a fracture piece's flight when its debris layer says "rest" - it falls,
-- bounces losing most of its speed, slides to a stop, tips onto its nearest flat face and lies there
-- (kit/vfx/settle.py `step` is the rule; kit/vfx/player/player.js `debrisStep` is the same arithmetic;
-- kit/selftest/vfx/settle/run.py parity runs all three). s = { x, y, z, vx, vy, vz, tilt, yaw, tilt speed,
-- yaw speed, at rest 0 / 1 }; hy = half the piece's thickness, hw = half its width
local function debrisStep(s: { number }, dt: number, g: number, floor: number, hy: number, hw: number): { number }
	local x, y, z, vx, vy, vz, tilt, yaw, wt, wy, rest =
		s[1], s[2], s[3], s[4], s[5], s[6], s[7], s[8], s[9], s[10], s[11]
	if rest == 1 then
		return s
	end
	vy = vy - g * dt
	x = x + vx * dt
	y = y + vy * dt
	z = z + vz * dt
	tilt = tilt + wt * dt
	yaw = yaw + wy * dt
	local h = math.abs(math.cos(tilt)) * hy + math.abs(math.sin(tilt)) * hw
	if y <= floor + h then
		y = floor + h
		if vy < 0 then
			if -vy > g * dt * 2 then
				vy = -vy * 0.3
				vx = vx * 0.6
				vz = vz * 0.6
				wt = wt * 0.5
				wy = wy * 0.6
			else
				vy = 0
			end
		end
		if vy == 0 then
			local k = math.max(0, 1 - 6 * dt)
			vx = vx * k
			vz = vz * k
			wy = wy * k
			wt = 0
			local target = math.floor(tilt / math.pi + 0.5) * math.pi
			tilt = tilt + (target - tilt) * math.min(1, 10 * dt)
			y = floor + math.abs(math.cos(tilt)) * hy + math.abs(math.sin(tilt)) * hw
			if math.sqrt(vx * vx + vz * vz) < g * 0.004 and math.abs(target - tilt) < 0.01 then
				rest = 1
				tilt = target
				vx = 0
				vz = 0
				wy = 0
				y = floor + hy
			end
		end
	end
	return { x, y, z, vx, vy, vz, tilt, yaw, wt, wy, rest }
end
-- (end of debrisStep)

-- PIECES THAT MEET (the VFX methods audit, stage 23): ALL the pieces of a "rest" debris layer that have left the slab,
-- one step - what each lies ON (the floor, or the top of a piece on the ground under its middle), pieces on the ground
-- that lie IN each other pushed apart (the lighter gives way more, a slide not a jump), then every piece's own
-- debrisStep. kit/vfx/settle.py `meet` is the rule; kit/vfx/player/player.js `debrisMeet` is the same arithmetic
-- (kit/selftest/vfx/settle/run.py parity runs all three). shapes: each piece's flat outline { x, z, x, z ... } about
-- its state's x, z; H, W: half its thickness and half its width; A: its area
-- turn: the yaw of the frame the slab is played in (a piece is drawn frame x yaw x tilt: the mirror of a piece on its
-- other face is about its OWN z, so the outline is mirrored first and turned after); unit: the play's scale
local DEBRIS_SKIN, DEBRIS_PART, DEBRIS_NUDGE, DEBRIS_HITCH = 0.02, 8, 0.001, 1 / 30
local function debrisLying(s: { number }, shape: { number }, turn: number): { number }
	local flip = math.floor(s[7] / math.pi + 0.5) % 2 ~= 0
	local c, n = math.cos(s[8] + turn), math.sin(s[8] + turn)
	local out = table.create(#shape)
	for k = 1, #shape, 2 do
		local px, pz = shape[k], shape[k + 1]
		if flip then
			pz = -pz
		end
		out[k] = s[1] + px * c + pz * n
		out[k + 1] = s[3] - px * n + pz * c
	end
	return out
end
local function debrisWithin(poly: { number }, x: number, z: number): boolean
	local pos, neg, n = false, false, #poly
	for k = 1, n, 2 do
		local ax, az = poly[k], poly[k + 1]
		local bx, bz = poly[(k + 1) % n + 1], poly[(k + 2) % n + 1]
		local cr = (bx - ax) * (z - az) - (bz - az) * (x - ax)
		if cr > 0 then
			pos = true
		elseif cr < 0 then
			neg = true
		end
	end
	return not (pos and neg)
end
local function debrisApart(a: { number }, b: { number }): (number, number, number)
	local best, bx, bz = math.huge, 0, 0
	for which = 1, 2 do
		local poly = if which == 1 then a else b
		local n = #poly
		for k = 1, n, 2 do
			local ex, ez = poly[(k + 1) % n + 1] - poly[k], poly[(k + 2) % n + 1] - poly[k + 1]
			local ln = math.sqrt(ex * ex + ez * ez)
			if ln >= 1e-9 then
				local nx, nz = ez / ln, -ex / ln
				local a0, a1, b0, b1 = math.huge, -math.huge, math.huge, -math.huge
				for q = 1, #a, 2 do
					local d = a[q] * nx + a[q + 1] * nz
					a0, a1 = math.min(a0, d), math.max(a1, d)
				end
				for q = 1, #b, 2 do
					local d = b[q] * nx + b[q + 1] * nz
					b0, b1 = math.min(b0, d), math.max(b1, d)
				end
				local o = math.min(a1, b1) - math.max(a0, b0)
				if o <= 0 then
					return 0, 0, 0
				end
				if o < best - 1e-9 then -- (two ways out as deep as each other: the first, in every runtime)
					best = o
					if a0 + a1 < b0 + b1 then
						bx, bz = -nx, -nz
					else
						bx, bz = nx, nz
					end
				end
			end
		end
	end
	if best == math.huge then
		return 0, 0, 0
	end
	return best, bx, bz
end
local function debrisMeet(
	states: { { number } },
	shapes: { { number } },
	H: { number },
	W: { number },
	A: { number },
	dt: number,
	g: number,
	base: number,
	turn: number,
	unit: number
): ({ { number } }, { number }, boolean)
	local n = #states
	local overlapped = false -- (any two pieces deeper in each other than the skin: the early stop is not taken then)
	local skin, pushMost = DEBRIS_SKIN * unit, DEBRIS_PART * unit * math.min(dt, DEBRIS_HITCH)
	local mvx: { number }, mvz: { number }, lies: { boolean } = table.create(n, 0), table.create(n, 0), table.create(n)
	local S: { { number } } = table.create(n)
	local half: { number }, poly: { { number } }, reach: { number } = table.create(n), table.create(n), table.create(n)
	local order: { number }, floor: { number }, down: { boolean } = table.create(n), table.create(n), table.create(n)
	local pushed: { boolean } = table.create(n)
	for i = 1, n do
		S[i] = table.clone(states[i])
		lies[i] = math.abs(S[i][7] - math.floor(S[i][7] / math.pi + 0.5) * math.pi) < 0.01
		half[i] = math.abs(math.cos(S[i][7])) * H[i] + math.abs(math.sin(S[i][7])) * W[i]
		poly[i] = debrisLying(S[i], shapes[i], turn)
		local r = 0
		for k = 1, #shapes[i], 2 do
			r = math.max(r, shapes[i][k] * shapes[i][k] + shapes[i][k + 1] * shapes[i][k + 1])
		end
		reach[i] = math.sqrt(r)
		order[i] = i
		floor[i] = base
		down[i] = false
		pushed[i] = false
	end
	for a = 2, n do -- from the lowest up: what a piece lies on is always lower than it
		local k = order[a]
		local b = a - 1
		while b >= 1 and S[order[b]][2] > S[k][2] do
			order[b + 1] = order[b]
			b -= 1
		end
		order[b + 1] = k
	end
	for a = 1, n do
		local i = order[a]
		local bottom = S[i][2] - half[i]
		local fell = math.max(0, -S[i][5] * dt) -- (a falling piece is caught by a top it passed in this step)
		for b = 1, a - 1 do
			local j = order[b]
			local top = S[j][2] + half[j]
			if
				down[j]
				and lies[j]
				and top > floor[i]
				and top <= bottom + fell + 1e-6
				and debrisWithin(poly[j], S[i][1], S[i][3])
			then
				floor[i] = top
			end
		end
		down[i] = S[i][5] == 0 and bottom <= floor[i] + 1e-6
		if S[i][11] == 1 and math.abs(bottom - floor[i]) > 1e-6 then
			S[i][11] = 0 -- what it lay on has gone (or come): it is not at rest
		end
	end
	for i = 1, n do
		for j = i + 1, n do
			if not (down[i] and down[j]) then
				continue
			end
			if
				math.min(S[i][2] + half[i], S[j][2] + half[j]) - math.max(S[i][2] - half[i], S[j][2] - half[j]) <= 1e-4
			then
				continue -- one lies ON the other, or over it
			end
			local dx, dz = S[i][1] - S[j][1], S[i][3] - S[j][3]
			if dx * dx + dz * dz >= (reach[i] + reach[j]) * (reach[i] + reach[j]) then
				continue
			end
			local deep, nx, nz = debrisApart(poly[i], poly[j])
			if deep <= skin + 1e-9 then
				continue
			end
			overlapped = true
			local m = math.min(deep - skin / 2, pushMost) -- (parted to HALF the skin: not at the edge of being pushed again)
			local wi = A[j] / (A[i] + A[j])
			local mi, mj = m * wi, m * (1 - wi)
			-- (all the pushes of a step are worked out from where the pieces lay at its start, and added)
			mvx[i] += nx * mi
			mvz[i] += nz * mi
			mvx[j] -= nx * mj
			mvz[j] -= nz * mj
		end
	end
	for i = 1, n do
		local d = math.sqrt(mvx[i] * mvx[i] + mvz[i] * mvz[i])
		if d > DEBRIS_NUDGE * unit then -- pushes that cancel (a piece jammed between others) move nothing: it can rest
			local k = math.min(1, pushMost / d)
			S[i][1] += mvx[i] * k
			S[i][3] += mvz[i] * k
			pushed[i] = true
			S[i][11] = 0
		end
	end
	local out: { { number } } = table.create(n)
	for i = 1, n do
		out[i] = debrisStep(S[i], dt, g, floor[i], H[i], W[i])
		if pushed[i] then
			out[i][11] = 0 -- (a piece that is being pushed is not at rest, however slow it is)
		end
	end
	return out, floor, overlapped
end
-- (end of debrisMeet)

-- A PIECE AS IT SITS IN THE SLAB (stage 10's leftover: the start was read side by side, never run against the rule):
-- a plan's piece -> (its eleven numbers in the layer's own frame, half its height, half its width). x, z is the
-- middle of the piece's BOX (the MeshPart sits and turns there); speeds are the plan's push x the layer's scale and
-- push. kit/vfx/settle.py `start` is the rule, kit/vfx/player/player.js `debrisStart` the same arithmetic
-- (kit/selftest/vfx/settle/run.py parity runs all three)
local function debrisStart(
	pc: any,
	thick: number,
	scale: number,
	push: number
): ({ number }, number, number, { number })
	local x0, x1, z0, z1 = math.huge, -math.huge, math.huge, -math.huge
	for _, q in pc.points do
		x0, x1, z0, z1 = math.min(x0, q[1]), math.max(x1, q[1]), math.min(z0, q[2]), math.max(z1, q[2])
	end
	local ox, oz = (x0 + x1) / 2, (z0 + z1) / 2
	local k = scale * push
	-- its flat outline about the middle of its box, in its OWN axes (debrisMeet turns it by the frame's yaw)
	local shape = table.create(#pc.points * 2)
	for _, q in pc.points do
		table.insert(shape, (q[1] - ox) * scale)
		table.insert(shape, (q[2] - oz) * scale)
	end
	return {
		(pc.centre[1] + ox) * scale,
		thick * scale / 2,
		(pc.centre[2] + oz) * scale,
		pc.vel[1] * k,
		pc.vel[2] * k,
		pc.vel[3] * k,
		0,
		0,
		pc.spin[1] * push, -- (a layer's speed scales the plan's spin as well as its push)
		pc.spin[2] * push,
		0,
	},
		thick * scale / 2,
		math.max(z1 - z0, 0.05) * scale / 2,
		shape
end
-- (end of debrisStart)

-- the frame's YAW, the turn about the up axis a slab's pieces are met by (Roblox's CFrame:ToOrientation, whose Y is the
-- yaw of a Y-X-Z turn; kit/vfx/player/player.js `frameYaw` reads the same from its quaternion - the settle parity runs
-- both on the same turns, tilted ones too)
local function frameYaw(cf: CFrame): number
	local _, yaw = cf:ToOrientation() -- (one value: select(2, ...) passed the roll along too)
	return yaw
end
-- (end of frameYaw)

-- AN AUTHORED VECTOR FIELD's velocity at a place (studs from the swarm layer's point, world axes): the sum of its
-- elements - wind, vortex, point, path (kit/vfx/field.py `at` is the rule and says each; kit/vfx/player/player.js
-- `fieldAt` is the same arithmetic; kit/selftest/vfx/field/run.py parity runs all three)
local function fieldAt(elements: { any }, x: number, y: number, z: number): { number }
	local vx, vy, vz = 0, 0, 0
	for _, e in elements do
		local kind = e.kind
		if kind == "wind" then
			local d = e.dir
			local n = math.sqrt(d[1] * d[1] + d[2] * d[2] + d[3] * d[3])
			if n > 1e-9 then
				local s = e.speed / n
				vx = vx + d[1] * s
				vy = vy + d[2] * s
				vz = vz + d[3] * s
			end
		elseif kind == "vortex" then
			local a = e.at
			local ax = e.axis
			if type(ax) ~= "table" or #ax ~= 3 then
				ax = { 0, 1, 0 }
			end
			local n = math.sqrt(ax[1] * ax[1] + ax[2] * ax[2] + ax[3] * ax[3])
			local rad = e.radius
			if n > 1e-9 and rad > 1e-9 then
				local nx, ny, nz = ax[1] / n, ax[2] / n, ax[3] / n
				local rx, ry, rz = x - a[1], y - a[2], z - a[3]
				local h = rx * nx + ry * ny + rz * nz
				local px, py, pz = rx - h * nx, ry - h * ny, rz - h * nz
				local d = math.sqrt(px * px + py * py + pz * pz)
				local lift = (e.lift or 0) * math.exp(-((d / (2 * rad)) * (d / (2 * rad))))
				vx = vx + nx * lift
				vy = vy + ny * lift
				vz = vz + nz * lift
				if d > 1e-9 then
					local f = (d / rad) * math.exp(1 - d / rad)
					local ux, uy, uz = px / d, py / d, pz / d
					local turn = e.speed * f
					local pull = (e.pull or 0) * f
					vx = vx + (ny * uz - nz * uy) * turn - ux * pull
					vy = vy + (nz * ux - nx * uz) * turn - uy * pull
					vz = vz + (nx * uy - ny * ux) * turn - uz * pull
				end
			end
		elseif kind == "point" then
			local a = e.at
			local rx, ry, rz = x - a[1], y - a[2], z - a[3]
			local d = math.sqrt(rx * rx + ry * ry + rz * rz)
			local rad = e.radius
			if d > 1e-9 and rad > 1e-9 then
				local core = d / (0.25 * rad)
				local s = e.speed * math.exp(-((d / rad) * (d / rad))) * (1 - math.exp(-(core * core))) / d
				vx = vx + rx * s
				vy = vy + ry * s
				vz = vz + rz * s
			end
		elseif kind == "path" then
			local pts = e.points
			local best = -1
			local cx, cy, cz, tx, ty, tz = 0, 0, 0, 0, 0, 0
			for i = 1, #pts - 1 do
				local p0, p1 = pts[i], pts[i + 1]
				local sx, sy, sz = p1[1] - p0[1], p1[2] - p0[2], p1[3] - p0[3]
				local ln = math.sqrt(sx * sx + sy * sy + sz * sz)
				if ln > 1e-9 then
					local u = ((x - p0[1]) * sx + (y - p0[2]) * sy + (z - p0[3]) * sz) / (ln * ln)
					u = math.max(0, math.min(1, u))
					local qx, qy, qz = p0[1] + sx * u, p0[2] + sy * u, p0[3] + sz * u
					local dd = (x - qx) * (x - qx) + (y - qy) * (y - qy) + (z - qz) * (z - qz)
					if best < 0 or dd < best then
						best = dd
						cx, cy, cz = qx, qy, qz
						tx, ty, tz = sx / ln, sy / ln, sz / ln
					end
				end
			end
			local rad = e.radius
			if best >= 0 and rad > 1e-9 then
				local w = math.exp(-(best / (rad * rad)))
				local along = e.speed * w
				local pull = (e.pull or 0) / rad * w
				vx = vx + tx * along + (cx - x) * pull
				vy = vy + ty * along + (cy - y) * pull
				vz = vz + tz * along + (cz - z) * pull
			end
		end
	end
	return { vx, vy, vz }
end
-- (end of fieldAt)

-- A POINT CLOUD (a swarm layer's "cloud"): the new speed, along one axis, of a particle `d` from its point moving at
-- `v`, pulled at `w` over a step `dt` - a critically damped spring stepped implicitly: it never overshoots or blows
-- up, whatever the step (kit/vfx/points.py `pull` is the rule; kit/vfx/player/player.js `cloudPull` is the same
-- arithmetic; kit/selftest/vfx/points/run.py parity runs all three)
local function cloudPull(d: number, v: number, w: number, dt: number): number
	return (v - w * w * d * dt) / (1 + 2 * w * dt + w * w * dt * dt)
end
-- (end of cloudPull)

-- FORCED PERSPECTIVE: the size multiplier of a mesh layer `dist` studs from the camera - (dist / ref) ^ keep, held
-- between min and max (keep 1 = it holds its size ON THE SCREEN at any distance; kit/vfx/forced.py `scale` is the
-- rule; kit/vfx/player/player.js `forcedScale` is the same arithmetic; kit/selftest/vfx/forced/run.py parity)
local function forcedScale(dist: number, f: any): number
	local ref = f.ref
	local keep = if type(f.keep) == "number" then f.keep else 1
	local lo = if type(f.min) == "number" then f.min else 0.25
	local hi = if type(f.max) == "number" then f.max else 4
	if type(ref) ~= "number" or not (ref > 1e-6) then
		return 1
	end
	local s = math.pow(math.max(dist, 1e-3) / ref, keep)
	return math.max(lo, math.min(hi, s))
end
-- (end of forcedScale)

local numAt = VfxStageMath.numAt
local vecAt = VfxStageMath.vecAt
local spinAngle = VfxStageMath.spinAngle
local colorAt = StageHelpers.colorAt
local ease = StageHelpers.ease
local textureId = StageHelpers.textureId
local applySurface = StageHelpers.applySurface
local falloff = StageHelpers.falloff

local function smoothstep(edge0: number, edge1: number, x: number): number
	local t = math.clamp((x - edge0) / math.max(edge1 - edge0, 1e-5), 0, 1)
	return t * t * (3 - 2 * t)
end

local ribbonWarned = false -- mesh trails are drawn as flat Trails from now on (ribbons failed RIBBON_GIVE_UP times running)
local RIBBON_GIVE_UP = 3
local ribbonFails = 0

-- WHERE A WRAPPED MARK'S POINTS LIE (the decal layer's "wrap"; a pure rule: a spec runs it against made ground).
-- cells x cells cells over a mark of w x d studs in `frame`; find(point on the mark's own plane) -> (where the ground
-- is, its normal) or nothing. A point lies a little off the ground along its normal (LIFT: a mark in the surface
-- flickers); one that finds no ground lies on the mark's own plane. Row by row, cells + 1 a row: VfxMesh.sheet's order.
local WRAP_LIFT = 0.06
local function wrapPoints(
	cells: number,
	w: number,
	d: number,
	frame: CFrame,
	find: (Vector3) -> (Vector3?, Vector3?)
): { Vector3 }
	local out = table.create((cells + 1) * (cells + 1))
	for j = 0, cells do
		for i = 0, cells do
			local flat = frame:PointToWorldSpace(Vector3.new((i / cells - 0.5) * w, 0, (j / cells - 0.5) * d))
			local hit, normal = find(flat)
			if hit then
				table.insert(out, hit + (if normal then normal else frame.UpVector) * WRAP_LIFT)
			else
				table.insert(out, flat + frame.UpVector * WRAP_LIFT)
			end
		end
	end
	return out
end

-- WHEN a wrapped mark is laid again: its place, its size and how it is turned, each to a share of one cell (a
-- hundredth of a stud had a growing mark cast its rays every frame; a mark that only turned was never laid again)
local function wrapKey(cells: number, w: number, d: number, frame: CFrame): string
	local step = math.max(math.min(w, d) / cells / 4, 0.02)
	local function q(v: number): number
		return math.floor(v / step + 0.5)
	end
	local p, look = frame.Position, frame.LookVector
	return string.format(
		"%d %d %d %d %d %d %d %d",
		q(p.X),
		q(p.Y),
		q(p.Z),
		q(w),
		q(d),
		math.floor(look.X * 64 + 0.5),
		math.floor(look.Y * 64 + 0.5),
		math.floor(look.Z * 64 + 0.5)
	)
end

-- how many mesh layers have shown their stand-in on this client (VfxStage.standIns: a playtest reads it)
local standInsShown = 0

local function plainPart(name: string, parent: Instance): Part
	local p = Instance.new("Part")
	p.Name = name
	p.Anchored = true
	p.CanCollide = false
	p.CanQuery = false
	p.CanTouch = false
	p.CastShadow = false
	p.Massless = true
	p.Transparency = 1
	p.Size = Vector3.one * 0.2
	p.Parent = parent
	return p
end

-- ---------------------------------------------------------------- camera feel (shared by every stage)
local live: { [any]: boolean } = {}
local feelCtrl = StagePost.newFeel(live)

VfxStage.preload = StageHelpers.preload

-- ---------------------------------------------------------------- the stage
function VfxStage.play(preset: any, where: CFrame, opts: any?): Stage
	local o = opts or {}
	local scale = o.scale or 1
	local isClient = RunService:IsClient()
	local booth = o.booth == true -- edit-mode capture: camera feel is applied directly, every frame
	local lod: VfxPool.LODResult
	if o.forceHero == true or booth or not isClient then
		lod = { tier = "hero", emitScale = 1.0, allowDistortion = true, allowLights = true, stepRate = 60 }
	else
		local cam = Workspace.CurrentCamera
		local dist = if type(o.distance) == "number"
			then o.distance
			elseif cam then (cam.CFrame.Position - where.Position).Magnitude
			else 0
		local fps = if type(o.fps) == "number" then o.fps else fpsEma
		lod = VfxPool.evaluateLOD(dist, fps, o.lodOpts)
	end
	if lod.tier == "culled" and not o.forceHero then
		return StageHelpers.makeNoopStage(preset, lod) :: Stage
	end

	local palette = preset.palette or {}
	if type(o.palette) == "table" then
		palette = table.clone(palette)
		for k, v in o.palette do
			palette[k] = v
		end
	end
	checkPalette(preset, tostring(o.name or "effect"))
	local textures = o.textures
	local anchors = o.anchors or {}
	local root = Instance.new("Folder")
	root.Name = "VfxStage_" .. tostring(o.name or "effect")
	root.Parent = o.parent or Workspace

	local pooledParts: { Part } = {}
	local pooledPartSet: { [Part]: boolean } = {}
	local pooledAttachments: { Attachment } = {}
	local pooledAttSet: { [Attachment]: boolean } = {}
	local pooledEmitters: { ParticleEmitter } = {}
	local pooledEmitterSet: { [ParticleEmitter]: boolean } = {}
	local pooledLights: { PointLight } = {}
	local pooledLightSet: { [PointLight]: boolean } = {}
	local pooledBeams: { Beam } = {}
	local pooledBeamSet: { [Beam]: boolean } = {}
	local function releasePooledPart(p: BasePart?)
		if p and pooledPartSet[p :: Part] then
			pooledPartSet[p :: Part] = nil
			partPool:release(p :: Part)
		end
	end
	local function releasePooledAttachment(a: Attachment?)
		if a and pooledAttSet[a] then
			pooledAttSet[a] = nil
			attachmentPool:release(a)
		end
	end
	local function releasePooledEmitter(pe: ParticleEmitter?)
		if pe and pooledEmitterSet[pe] then
			pooledEmitterSet[pe] = nil
			emitterPool:release(pe)
		end
	end
	local function releasePooledLight(l: PointLight?)
		if l and pooledLightSet[l] then
			pooledLightSet[l] = nil
			lightPool:release(l)
		end
	end
	local function releasePooledBeam(b: Beam?)
		if b and pooledBeamSet[b] then
			pooledBeamSet[b] = nil
			beamPool:release(b)
		end
	end
	local function stagePart(name: string, parent: Instance): Part
		local p = partPool:acquire()
		p.Name = name
		p.Anchored = true
		p.CanCollide = false
		p.CanQuery = false
		p.CanTouch = false
		p.CastShadow = false
		p.Massless = true
		p.Transparency = 1
		p.Size = Vector3.one * 0.2
		p.Parent = parent
		pooledPartSet[p] = true
		table.insert(pooledParts, p)
		return p
	end
	local function stageAttachment(name: string, parent: Instance): Attachment
		local a = attachmentPool:acquire()
		a.Name = name
		a.CFrame = CFrame.identity
		a.Parent = parent
		pooledAttSet[a] = true
		table.insert(pooledAttachments, a)
		return a
	end
	local function stageEmitter(name: string): ParticleEmitter
		local pe = emitterPool:acquire()
		pe.Name = name
		pe.Enabled = false
		pe.Rate = 0
		pooledEmitterSet[pe] = true
		table.insert(pooledEmitters, pe)
		return pe
	end
	local function stagePointLight(): PointLight
		local l = lightPool:acquire()
		l.Enabled = false
		l.Brightness = 0
		pooledLightSet[l] = true
		table.insert(pooledLights, l)
		return l
	end
	local function stageBeam(name: string): Beam
		local b = beamPool:acquire()
		b.Name = name
		b.Enabled = false
		pooledBeamSet[b] = true
		table.insert(pooledBeams, b)
		return b
	end

	local function makeStageRaycastFn(extraIgnore: { Instance }?): (any, any) -> any
		return StageHelpers.makeRaycastFn(o, root, extraIgnore)
	end

	local base = stagePart("Origin", root)
	base.CFrame = where
	-- attach: the effect rides o.follow (a part) at o.offset; `where` is re-read every frame (the closures below
	-- see the new value) and the stage runs until stop() unless the preset gives a duration
	local followPart: BasePart? = o.follow
	local followOffset: CFrame = o.offset or CFrame.identity
	local attachMode = preset.mode == "attach"

	local self: any = {
		contrib = { shake = 0, fov = 0, bloom = 0, kickX = 0, kickY = 0 },
		lastTick = os.clock(),
		time = 0,
		duration = preset.duration or (if attachMode then math.huge else 5),
		frozen = false,
		timeScale = 1,
		finished = false,
		released = false,
		lod = lod,
	}
	local cleanups: { () -> () } = {}
	local updaters: { (t: number, dt: number) -> () } = {}
	-- want: the layer wants this emitter emitting (rate layers); it is only Enabled while the clock runs — a frozen
	-- emitter (TimeScale 0) still EMITS, so a freeze / hit-stop / capture hold would pile sprites up (measured 2026-10-10)
	local emitters: { { pe: ParticleEmitter, scale: number, want: boolean } } = {}
	local clockRunning = true
	local scrolling: { { beam: Beam, speed: number } } = {} -- beam textures scroll on the stage clock too
	-- the low-graphics guard (src/kit/VfxEmit.luau): at a low graphics level (or Automatic: the engine may have chosen
	-- one) the engine throttles a ParticleEmitter's Rate by 50-80 %, so a sprite's `rate` is thrown by Emit(n) on the
	-- stage's own clock instead (o.emitGuard = true / false forces it; read once a play: the setting can change)
	local emitGuard = VfxEmit.guarded(
		VfxEmit.levelOf((function(): any
			local ok, saved = pcall(function(): any
				return (UserSettings():GetService("UserGameSettings") :: any).SavedQualityLevel
			end)
			return if ok then saved else nil
		end)()),
		o.emitGuard
	)
	self.emitGuard = emitGuard -- (read by the specs and a Studio probe: whether this play throws its rates itself)

	-- points --------------------------------------------------------------
	local function getWhere(): CFrame
		return where
	end
	local function getLod(): VfxPool.LODResult
		return lod
	end
	local layerFrames: { [string]: CFrame } = {}
	local layerSpines: { [string]: { any } } = {}
	local _, worldPoint, frameAt = StageHelpers.makePointResolvers(preset, o, anchors, scale, getWhere, layerFrames)

	local function resolveParentFrame(el: any): CFrame?
		if type(el.parent) ~= "string" or el.parent == "" then
			return nil
		end
		local pcf = layerFrames[el.parent]
		if pcf == nil then
			return nil
		end
		if type(el.localOffset) == "table" then
			pcf *= CFrame.new(
				(el.localOffset[1] or 0) * scale,
				(el.localOffset[2] or 0) * scale,
				(el.localOffset[3] or 0) * scale
			)
		end
		return pcf
	end

	local function lifeOf(el: any): number
		return math.max(el.life or 1, 1e-3)
	end

	-- builders: each registers an updater (called every frame with the stage time) -------------------------
	local builders: { [string]: (el: any, flat: boolean?) -> () } = {}

	-- shared context passed to Stage* submodule builders (outlined and makeSpeedLinesOverlay populated below)
	local stageCtx: any = {
		self = self,
		preset = preset,
		o = o,
		scale = scale,
		isClient = isClient,
		booth = booth,
		palette = palette,
		textures = textures,
		anchors = anchors,
		root = root,
		base = base,
		followPart = followPart,
		cleanups = cleanups,
		updaters = updaters,
		emitters = emitters,
		scrolling = scrolling,
		postStack = postStack,
		lifeOf = lifeOf,
		getWhere = getWhere,
		getLod = getLod,
		plainPart = stagePart,
		stageAttachment = stageAttachment,
		stageEmitter = stageEmitter,
		stagePointLight = stagePointLight,
		stageBeam = stageBeam,
		worldPoint = worldPoint,
		frameAt = frameAt,
		layerFrames = layerFrames,
	}

	builders.sprite = function(el)
		local holder = stagePart("Sprite_" .. tostring(el.name or ""), root)
		local groundLift = if type(el.groundLift) == "number" and el.groundLift > 0 then el.groundLift * scale else 0
		local liftVec = Vector3.new(0, groundLift, 0)
		local baseCF = frameAt(el.point, el.aim, el.rotate)
		local parentFor: Instance = holder
		local spriteAtt: Attachment? = nil
		if el.shape then
			holder.CFrame = baseCF + liftVec
			local sz = el.shape.size or { 4, 4, 4 }
			holder.Size = Vector3.new(sz[1], sz[2], sz[3]) * scale
		else
			holder.CFrame = baseCF
			local att = stageAttachment("SpriteAtt", holder)
			if groundLift > 0 then
				att.Position = baseCF:VectorToObjectSpace(liftVec)
			end
			spriteAtt = att
			parentFor = att
		end
		local follow = (
			type(el.point) == "string" and (string.sub(el.point, 1, 1) == "@" or string.sub(el.point, 1, 1) == "#")
		)
			or (type(el.parent) == "string" and el.parent ~= "")
			or (type(el.emitAlong) == "table")
		local main = StageSpriteBeam.buildSpriteEmitter(stageCtx, el, {}, parentFor, follow)
		local twin = if el.twin
			then StageSpriteBeam.buildSpriteEmitter(stageCtx, el, el.twin, parentFor, follow)
			else nil
		local function want(pe: ParticleEmitter, on: boolean)
			for _, e in emitters do
				if e.pe == pe then
					e.want = on
					pe.Enabled = on and clockRunning and not self.released
					return
				end
			end
		end
		local emitted, enabled = false, false
		local emitScale = lod.emitScale
		local burstCount = if (el.count or 0) > 0 and emitScale > 0
			then math.max(1, math.floor(el.count * emitScale + 0.5))
			else 0
		local twinBurst = if el.twin
				and (el.twin.count or el.count or 0) > 0
				and emitScale > 0
			then math.max(1, math.floor((el.twin.count or el.count) * emitScale + 0.5))
			else 0
		local rate = (el.rate or 0) * emitScale
		local twinRate = if el.twin then (el.twin.rate or el.rate or 0) * emitScale else 0
		local for_ = el["for"] or (if attachMode then math.huge else 0)
		local paidTo: number? = nil
		local carry, twinCarry = 0, 0
		table.insert(updaters, function(t)
			if follow then
				local pcf = resolveParentFrame(el)
				local nextCF: CFrame
				if pcf ~= nil then
					nextCF = pcf
					if el.rotate ~= nil and not VfxStageMath.isSeq(el.rotate) then
						nextCF *= CFrame.Angles(
							math.rad(el.rotate[1] or 0),
							math.rad(el.rotate[2] or 0),
							math.rad(el.rotate[3] or 0)
						)
					end
				else
					nextCF = frameAt(el.point, el.aim, el.rotate)
				end
				if type(el.emitAlong) == "table" then
					local eaDur = math.max(if for_ > 0 then for_ else 1, 1e-3)
					local eaU = math.clamp((t - (el.at or 0)) / eaDur, 0, 1)
					nextCF = StageEmitter.resolveEmitAlongCF(el, eaU, layerFrames, layerSpines, nextCF)
				end
				if el.shape then
					holder.CFrame = nextCF + liftVec
				else
					holder.CFrame = nextCF
					if spriteAtt and groundLift > 0 then
						spriteAtt.Position = nextCF:VectorToObjectSpace(liftVec)
					end
				end
			end
			if t < (el.at or 0) then
				return
			end
			if not emitted and burstCount > 0 and not self.released then
				emitted = true
				main:Emit(burstCount)
				if twin and twinBurst > 0 then
					twin:Emit(twinBurst)
				end
			end
			if rate > 0 and emitGuard then
				local at = el.at or 0
				local stopAt = at + for_
				local from = paidTo or at
				local upTo = math.min(t, stopAt)
				paidTo = math.max(from, upTo)
				if upTo > from and clockRunning and not self.released then
					local n
					n, carry = VfxEmit.step(rate, upTo - from, carry)
					if n > 0 then
						main:Emit(n)
					end
					if twin and twinRate > 0 then
						n, twinCarry = VfxEmit.step(twinRate, upTo - from, twinCarry)
						if n > 0 then
							twin:Emit(n)
						end
					end
				end
			elseif rate > 0 then
				local on = t < (el.at or 0) + for_
				if on ~= enabled then
					enabled = on
					main.Rate = rate
					want(main, on)
					if twin then
						twin.Rate = twinRate
						want(twin, on)
					end
				end
			end
		end)
	end

	builders.beam = function(el)
		local life = lifeOf(el)
		local made, copies, plane = StageSpriteBeam.buildBeamInstances(stageCtx, el, rng)
		local width = el.width or 1
		local taper = el.taper or { 1, 1 }
		local rayFn = if el.raycast == true then makeStageRaycastFn() else nil
		local splashFired = false
		table.insert(updaters, function(t)
			local at = el.at or 0
			local u = (t - at) / life
			local alive = t >= at and u <= 1
			for _, m in made do
				m.b.Enabled = alive
			end
			if not alive then
				return
			end
			local p0 = worldPoint(el.from)
			local p1 = worldPoint(el.to)
			if el.fromMove ~= nil then
				p0 += where:VectorToWorldSpace(vecAt(el.fromMove, u) * scale)
			end
			if el.toMove ~= nil then
				p1 += where:VectorToWorldSpace(vecAt(el.toMove, u) * scale)
			end
			if el.raycast == true and rayFn then
				local delta = p1 - p0
				local maxRange = delta.Magnitude
				if maxRange > 1e-4 then
					local hitRes = VfxInteract.traceBeam(p0, delta, maxRange, rayFn)
					if hitRes.hit then
						p1 = hitRes.endPoint
						if not splashFired and hitRes.splashPoint then
							splashFired = true
							if type(o.onHit) == "function" then
								pcall(o.onHit, hitRes, el)
							end
							StageSpriteBeam.spawnBeamSplash(stageCtx, el, hitRes.splashPoint)
						end
					end
				end
			end
			local grow = if el.grow then ease((t - at) / el.grow, el.growEase) else 1
			local w = numAt(width, u, 1) * scale
			local vis = 1 - numAt(el.fade, u, 0)
			local bright = numAt(el.brightness, u, 1)
			local curve = VfxStageMath.vec2At(el.curve, u, { 0, 0 })
			local beamCol = if VfxStageMath.isSeq(el.color) then colorAt(el.color, u, palette) else nil
			StageSpriteBeam.orientBeamCopies(
				made,
				el,
				p0,
				p1,
				plane,
				copies,
				grow,
				w,
				taper,
				curve,
				bright,
				vis,
				where,
				scale,
				beamCol
			)
		end)
	end

	-- outlines: ONE Model holding every outlined part of the effect, ONE Highlight on it (31 Highlights per client)
	local outlineModel: Model? = nil
	local function outlined(color: any): Instance
		if not outlineModel then
			local m = Instance.new("Model")
			m.Name = "Outlined"
			m.Parent = root
			local h = Instance.new("Highlight")
			h.FillTransparency = 1
			h.OutlineColor = colorAt(color, 0, palette)
			h.OutlineTransparency = 0
			h.DepthMode = Enum.HighlightDepthMode.Occluded
			h.Enabled = false
			h.Adornee = m
			h.Parent = m
			outlineModel = m
			lightUp(h, VfxHighlight.AMBIENT, true)
			table.insert(updaters, function()
				if not highlightSlots:holds(h) then
					lightUp(h, VfxHighlight.AMBIENT, true)
				end
			end)
			table.insert(cleanups, function()
				highlightSlots:release(h)
			end)
		end
		return outlineModel :: Model
	end
	stageCtx.outlined = outlined

	builders.mesh = function(el)
		local isDistortion = (el.distortion ~= nil and el.distortion ~= false) or el.material == "Glass"
		if isDistortion and not lod.allowDistortion then
			return
		end
		if el.shape == "links" then
			local life = lifeOf(el)
			local linksAsm = StageEmitter.buildLinksAssembly(el, o, root, textures, scale, layerSpines)
			table.insert(cleanups, function()
				linksAsm.destroy()
			end)
			table.insert(updaters, function(t)
				local at = el.at or 0
				local u = (t - at) / life
				if t < at or u > 1 then
					linksAsm.hide()
					if type(el.name) == "string" then
						layerFrames[el.name] = nil
						layerSpines[el.name] = nil
					end
					return
				end
				local age = t - at
				local grow = vecAt(el.scale or 1, u) * scale
				local cf = resolveParentFrame(el) or frameAt(el.point, el.aim, el.rotate, u)
				if el.move ~= nil then
					cf *= CFrame.new(vecAt(el.move, u) * scale)
				end
				if type(el.name) == "string" then
					layerFrames[el.name] = cf
				end
				local transp = math.clamp(numAt(el.transparency, u, 0), 0, 1)
				local col = colorAt(el.color, u, palette)
				linksAsm.update(age, cf, grow, transp, col)
			end)
			return
		end
		local life = lifeOf(el)
		if el.distortion == true or type(el.distortion) == "table" then
			local dCfg = if type(el.distortion) == "table" then el.distortion else {}
			local distObj = VfxImpactV2.spawnDistortion({
				shape = dCfg.shape or el.shell or VfxShells.resolveName(el) or "shockwave_ring",
				transparency = dCfg.transparency
					or (if type(el.transparency) == "number" then el.transparency else 0.92),
				reflectance = dCfg.reflectance or (if type(el.reflectance) == "number" then el.reflectance else 0.15),
				scaleStart = (dCfg.scaleStart or 0.8) * scale,
				scaleEnd = (dCfg.scaleEnd or 8.5) * scale,
				life = dCfg.life or life,
			})
			if distObj then
				distObj.part.Name = el.name or "Distortion"
				distObj.part.Parent = root
				table.insert(cleanups, function()
					distObj.destroy()
				end)
				table.insert(updaters, function(t)
					local at = el.at or 0
					if t < at then
						distObj.part.Transparency = 1
						return
					end
					distObj.part.CFrame = frameAt(el.point, el.aim, el.rotate)
					distObj.update(t - at)
				end)
				return
			end
		end
		local flipStart = if el.flipbook and el.flipbook.startRandom then math.random(0, 63) else 0
		local groundRayFn = if el.groundConform == true then makeStageRaycastFn() else nil
		local built: VfxMesh.Built? = nil
		local part: BasePart? = nil
		local native = Vector3.one
		local middle = Vector3.zero -- (a sequence's first frame's middle, in the file's own units: "pivot": "origin")
		local shape = el.shape or "ring"

		local function configurePart(mp: BasePart)
			StageHelpers.configureMeshPart(mp, el, textures, if el.outline ~= nil then outlined(el.outline) else root)
		end

		-- Static pre-baked MeshPart shell path (primary route: zero EditableMesh dependency, zero Ball pop-in)
		local staticName = if VfxShells.canUseStatic(el) then VfxShells.resolveName(el) else nil
		if staticName ~= nil then
			local sb, sWhy = VfxShells.acquire(staticName, { root = root })
			if sb then
				built = sb :: any
				part = sb.part
				native = sb.native
				if part then
					configurePart(part)
				end
			else
				VfxShells.recordFallback()
				warn(
					`[VfxStage] mesh layer "{el.name}": static shell "{staticName}" unavailable ({tostring(sWhy)}), falling back to VfxMesh`
				)
				staticName = nil
			end
		elseif el.wobble ~= nil or el.sweep ~= nil or shape == "seq" then
			VfxShells.recordFallback()
		end

		-- A STAND-IN while a dynamic EditableMesh is built (and fallback when static shell is unavailable)
		local standin: Part? = nil
		local standinShown = false
		if built == nil then
			if VfxMesh.SHAPES[el.shape or "ring"] then
				local p = plainPart("MeshStandIn", root)
				p.Shape = Enum.PartType.Ball
				p.Material = (Enum.Material :: any)[if el.toon then "SmoothPlastic" else (el.material or "Neon")]
				if el.outline ~= nil then -- (outlined as the mesh will be)
					p.Parent = outlined(el.outline)
				end
				standin = p
			end
			task.spawn(function()
				if VfxMesh.SHAPES[shape] then
					local params = el.params
					if shape == "seq" then -- the baked frames: o.seq(name) (Vfx passes VfxPresets.seq.<name>)
						params = table.clone(el.params or {})
						params.data = if o.seq and params.seq then o.seq(params.seq) else nil
						if
							type(params.data) == "table"
							and type(params.data.frames) == "table"
							and type(params.data.frames[1]) == "table"
						then
							middle = Vector3.new(seqMiddle(params.data.frames[1]))
						end
						if params.data == nil then
							warn(
								`[VfxStage] mesh layer "{el.name}": no sequence "{tostring(params.seq)}" (kit/vfx/meshseq.py)`
							)
						end
					end
					params = StageMesh.mergeFadeParams(el, params)
					local b, why = VfxMesh.build(shape, params, el.wobble, el.erode, el.critical)
					if b and self.finished then -- the stage ended while the mesh was being built (it yields)
						b.destroy()
						return
					end
					if b then
						built = b
						part = b.part
						native = b.native
						if standin then -- the mesh is here: its stand-in goes
							standin:Destroy()
							standin = nil
						end
					elseif why and string.sub(why, 1, 20) ~= "over the mesh budget" then
						-- (a build the budget turned away is counted in VfxMesh.stats(), not warned of: a burst would
						-- print a line a layer)
						warn(`[VfxStage] mesh layer "{el.name}" skipped: {why}`)
					end
				else
					if el.shell ~= nil then
						warn(
							`[VfxStage] mesh layer "{el.name}": static shell "{tostring(el.shell)}" not registered, using primitive stand-in`
						)
					end
					local p = stagePart("Mesh", root)
					p.Shape = (Enum.PartType :: any)[shape] or Enum.PartType.Ball
					p.Transparency = 0
					part = p
				end
				local mp = part
				if not mp then
					return
				end
				configurePart(mp)
			end)
		end
		table.insert(cleanups, function()
			if built then
				built.destroy()
			end
			if standin then
				standin:Destroy()
				standin = nil
			end
		end)
		-- forced perspective held on a drawing ("step"): the multiplier and the drawing it was read in
		local forcedHeld: number? = nil
		local forcedDrawing: number? = nil
		local springLastT: number? = nil
		local springScale = { init = false }
		local springMove = { init = false }
		local springRot = { init = false }
		local springCfg = if type(el.spring) == "table" then el.spring else nil
		local springTarget = if springCfg then (springCfg.target or "scale") else nil
		table.insert(updaters, function(t)
			local mp: BasePart? = part or standin
			if not mp then
				return
			end
			local at = el.at or 0
			if mp == standin and t >= at and (t - at) / life <= 1 and not standinShown then
				standinShown = true
				standInsShown += 1
			end
			if t < at or (t - at) / life > 1 then
				mp.Transparency = 1
				if type(el.name) == "string" then
					layerFrames[el.name] = nil
				end
				local b = built
				if b and t >= at then -- faded (the clock only runs forward): its EditableMesh back to the pool now
					built, part = nil, nil
					b.destroy()
				end
				return
			end
			-- step: the layer's clock held on drawings (12 = "on twos", the anime cadence)
			local age = if el.step then math.floor((t - at) * el.step) / el.step else t - at
			local u = age / life
			local springDt = if springLastT ~= nil then math.clamp(t - springLastT, 0, 0.05) else 0
			springLastT = t
			local grow = vecAt(el.scale or 1, u) * scale -- (studs to one of the mesh's own units)
			if springCfg and (springTarget == "scale" or springTarget == "all") then
				local sp = StageEmitter.stepVecSpring(springScale, { grow.X, grow.Y, grow.Z }, springDt, springCfg)
				grow = Vector3.new(math.max(sp[1], 1e-4), math.max(sp[2], 1e-4), math.max(sp[3], 1e-4))
			end
			if type(el.breathe) == "table" then
				local br = StageEmitter.evalBreathe(el.breathe, age)
				grow = Vector3.new(grow.X * br[1], grow.Y * br[2], grow.Z * br[3])
			end
			local size = native * grow
			local spin = spinAngle(el.spin, age, life)
			local isAnimRot = VfxStageMath.isSeq(el.rotate)
			local parentCF = resolveParentFrame(el)
			local cf: CFrame
			if parentCF ~= nil then
				cf = parentCF
				if not isAnimRot and el.rotate ~= nil then
					cf *= CFrame.Angles(
						math.rad(el.rotate[1] or 0),
						math.rad(el.rotate[2] or 0),
						math.rad(el.rotate[3] or 0)
					)
				end
			elseif isAnimRot then
				cf = frameAt(el.point, el.aim, nil, u)
			else
				cf = frameAt(el.point, el.aim, el.rotate, u)
			end
			if type(el.forced) == "table" then -- forced perspective: the layer's size answers the camera's distance
				local cam = Workspace.CurrentCamera
				-- (a layer held on drawings - "step" - keeps its size for the whole drawing: read once when a drawing
				-- starts. It changed every frame: a layer on twos that still grew between its drawings)
				local drawing = if el.step then math.floor((t - at) * el.step) else nil
				if cam and (drawing == nil or drawing ~= forcedDrawing or forcedHeld == nil) then
					forcedHeld = forcedScale((cam.CFrame.Position - cf.Position).Magnitude, el.forced) -- (studs: `ref` is studs)
					forcedDrawing = drawing
				end
				if forcedHeld then
					size *= forcedHeld
					grow *= forcedHeld
				end
			end
			if el.move ~= nil then -- a position offset over life in the layer's frame (a cloud that rises, a cap that climbs)
				local mv = vecAt(el.move, u) * scale
				if springCfg and (springTarget == "move" or springTarget == "all") then
					local sm = StageEmitter.stepVecSpring(springMove, { mv.X, mv.Y, mv.Z }, springDt, springCfg)
					mv = Vector3.new(sm[1], sm[2], sm[3])
				end
				cf *= CFrame.new(mv)
			end
			if isAnimRot then
				local rv = vecAt(el.rotate, u)
				if springCfg and (springTarget == "rotate" or springTarget == "all") then
					local sr = StageEmitter.stepVecSpring(springRot, { rv.X, rv.Y, rv.Z }, springDt, springCfg)
					rv = Vector3.new(sr[1], sr[2], sr[3])
				end
				cf *= CFrame.Angles(math.rad(rv.X), math.rad(rv.Y), math.rad(rv.Z))
			end
			if el.groundConform == true and groundRayFn then
				local conformed = VfxInteract.groundConformPath({ cf.Position }, groundRayFn, 0.12 * scale)
				local c0 = conformed[1]
				if c0 and c0.grounded then
					local aligned = VfxInteract.alignToSurface(c0.position, c0.normal, frameYaw(cf), 0)
					if aligned.cframe then
						cf = aligned.cframe
					else
						cf = CFrame.new(c0.position) * cf.Rotation
					end
				end
			end
			local pivot = StageHelpers.defaultPivot(el, shape)
			if pivot == "base" then
				cf *= CFrame.new(0, size.Y / 2, 0)
			end
			cf *= CFrame.Angles(math.rad(spin.X), math.rad(spin.Y), math.rad(spin.Z))
			if pivot == "origin" then
				-- a sequence's OWN origin on the point (and it spins about that): the part is centred on its first frame's
				-- box, so it goes where that box's middle is (the player draws the mesh from its origin: the same place)
				cf *= CFrame.new(middle * grow)
			end
			if type(el.name) == "string" then
				layerFrames[el.name] = cf
			end
			local baseTransp = numAt(el.transparency, u, 0)
			local hasPovTilt = type(el.povTilt) == "number" and el.povTilt > 0
			local hasEdgeFade = type(el.edgeFade) == "number" and el.edgeFade > 0
			if hasPovTilt or hasEdgeFade then
				local cam = Workspace.CurrentCamera
				if cam then
					local toCam = cam.CFrame.Position - cf.Position
					if toCam.Magnitude > 1e-4 then
						local viewDir = toCam.Unit
						local up = cf.UpVector
						local rawDot = up:Dot(viewDir)
						local ndotv = math.abs(rawDot)
						if hasPovTilt then
							local tiltBias = math.clamp(el.povTilt, 0, 1)
							local targetUp = if rawDot >= 0 then viewDir else -viewDir
							local w = math.clamp(tiltBias * (1 - ndotv), 0, 0.75)
							local axis = up:Cross(targetUp)
							if axis.Magnitude > 1e-4 and w > 1e-4 then
								local theta = math.acos(math.clamp(up:Dot(targetUp), -1, 1))
								cf = CFrame.new(cf.Position) * CFrame.fromAxisAngle(axis.Unit, theta * w) * cf.Rotation
								ndotv = math.abs(cf.UpVector:Dot(viewDir))
							end
						end
						if hasEdgeFade then
							local k = smoothstep(0.02, el.edgeFade, ndotv)
							baseTransp = 1 - (1 - baseTransp) * k
						end
					end
				end
			end
			if StageMesh.hasFade(el) then
				local cam = Workspace.CurrentCamera
				baseTransp =
					StageMesh.applyMeshFade(mp, el, baseTransp, cf, if cam then cam.CFrame.Position else nil, built)
			end
			local meshColor = colorAt(el.color, u, palette)
			if StageMesh.hasV4Shading(el) then
				local cam = Workspace.CurrentCamera
				baseTransp, meshColor = StageMesh.applyV4Shading(
					mp,
					el,
					u,
					cf,
					if cam then cam.CFrame.Position else nil,
					baseTransp,
					meshColor,
					palette,
					numAt,
					VfxStageMath.rgbRaw
				)
			end
			if mp:IsA("Part") and (mp :: Part).Shape == Enum.PartType.Cylinder then
				size = Vector3.new(size.Y, size.X, size.Z)
				cf *= CFrame.Angles(0, 0, math.rad(90))
			end
			mp.Size = size
			mp.CFrame = cf
			mp.Transparency = math.clamp(baseTransp, 0, 1)
			mp.Color = meshColor
			if el.surface ~= nil then -- the glow takes the layer's colour too
				local sa = mp:FindFirstChildOfClass("SurfaceAppearance")
				if sa then
					sa.EmissiveTint = mp.Color
				end
			end
			if built then
				StageHelpers.updateBuiltMesh(built, el, age, u, flipStart, sheetFrame)
			end
		end)
	end

	-- decal: a mark on the ground - a flat Decal on a thin part at the effect's height.
	-- "wrap": N (or true = 8) - the mark DRAPED over the real ground: Roblox has no projector (a Decal sits on one face
	-- of one part, so on a slope, a step or rubble a flat mark floats or is cut off), so the mark is a mesh sheet of
	-- N x N cells whose points are where rays cast down find the place (VfxMesh.sheet), its picture through a
	-- SurfaceAppearance (`kit vfx surfaces` makes its template: without one a live game cannot give a runtime mesh
	-- a picture with alpha). "reach" (studs, default 8): how far above and below the mark's own height the ground is
	-- looked for; a point that finds none lies at the mark's height. Players' characters, parts that do not collide
	-- and parts that cannot be seen are not ground (an NPC is). Laid again only when the mark moved, turned or grew by
	-- a share of a cell - ground that moves under a still mark is not followed. On a client only; the server's copy,
	-- a place with no EditableMesh and the browser player (its ground is flat) draw the flat mark.
	builders.decal = function(el)
		local life = lifeOf(el)
		local p = stagePart("Decal_" .. tostring(el.name or ""), root)
		local d = Instance.new("Decal")
		d.Face = Enum.NormalId.Top
		d.Texture = textureId(textures, el.texture)
		d.Transparency = 1
		d.Parent = p
		local cells = if el.wrap == true
			then 8
			elseif type(el.wrap) == "number" then math.clamp(math.floor(el.wrap), 2, 16)
			else 0
		local reach = (if type(el.reach) == "number" then el.reach else 8) * scale
		local sheet: VfxMesh.Sheet? = nil
		-- while the sheet is being built the flat mark is NOT shown (on uneven ground it would show cut off or floating
		-- for a few frames, then jump to the draped one); it stands in only once the build has failed
		local building = false
		if cells > 0 and isClient then
			building = true
			local box = StageHelpers.computeWrapBox(el, scale, reach)
			task.spawn(function()
				local s = VfxMesh.sheet(cells, cells, box)
				building = false
				if not s then
					return -- (no mesh to be had: the flat mark stands)
				end
				if self.finished then
					s.destroy()
					return
				end
				local mp = s.part
				mp.Name = "Mark_" .. tostring(el.name or "")
				mp.Material = Enum.Material.SmoothPlastic
				local id = textureId(textures, el.texture)
				if id ~= "" and not applySurface(mp, el.texture, id, 0) then
					mp.TextureID = id
				end
				mp.Transparency = 1
				mp.Parent = root
				sheet = s
			end)
			table.insert(cleanups, function()
				if sheet then
					sheet.destroy()
				end
			end)
		end
		local laid: string? = nil -- where the sheet was last laid (rays are cast again only when the mark moved, turned or grew)
		local alignRayFn = if el.alignNormal == true then makeStageRaycastFn() else nil
		local alignedCache: CFrame? = nil
		local alignedAt: Vector3? = nil
		table.insert(updaters, function(t)
			local at = el.at or 0
			local u = (t - at) / life
			if t < at or u > 1 then
				d.Transparency = 1
				if sheet then
					sheet.part.Transparency = 1
				end
				return
			end
			local sz = vecAt(el.size or 10, u) * scale
			local rot = if VfxStageMath.isSeq(el.rotate) then vecAt(el.rotate, u) else (el.rotate or { 0, 0, 0 })
			local rotY = if type(rot) == "table" then (rot[2] or 0) else rot.Y
			local spinY = VfxStageMath.decalSpinAngle(el.spin, t - at, life)
			local centre = worldPoint(el.point or { 0, 0, 0 })
			local frame = CFrame.new(centre) * where.Rotation * CFrame.Angles(0, math.rad(rotY + spinY), 0)
			local alignedNormal = false
			if el.alignNormal == true and alignRayFn then
				if alignedAt == nil or (centre - alignedAt).Magnitude > 0.05 then
					alignedAt = centre
					local hit = alignRayFn(
						{ X = centre.X, Y = centre.Y + reach, Z = centre.Z },
						{ X = 0, Y = -reach * 2, Z = 0 }
					)
					if hit then
						local aligned = VfxInteract.alignToSurface(hit.Position, hit.Normal, math.rad(rotY), 0.03)
						alignedCache = aligned.cframe
					else
						alignedCache = nil
					end
				end
				if alignedCache then
					frame = alignedCache * CFrame.Angles(0, math.rad(spinY), 0)
					alignedNormal = true
				end
			end
			local glow = numAt(el.glow, u, 1)
			local c = colorAt(el.color, u, palette)
			local s = sheet
			if s then
				d.Transparency = 1
				local key = wrapKey(cells, sz.X, sz.Z, frame)
				if key ~= laid then
					laid = key
					local rp = RaycastParams.new()
					rp.FilterType = Enum.RaycastFilterType.Exclude
					rp.RespectCanCollide = true -- (a trigger or a zone part is not ground)
					local skip: { Instance } = { root }
					for _, pl in Players:GetPlayers() do
						if pl.Character then
							table.insert(skip, pl.Character)
						end
					end
					rp.FilterDescendantsInstances = skip
					local up = frame.UpVector
					local points = wrapPoints(cells, sz.X, sz.Z, frame, function(from: Vector3): (Vector3?, Vector3?)
						local hit = Workspace:Raycast(from + up * reach, -up * reach * 2, rp)
						if hit and hit.Instance.Transparency < 1 then -- (nothing you cannot see is ground either)
							return hit.Position, hit.Normal
						end
						return nil, nil
					end)
					s.set(points, centre)
				end
				StageHelpers.tintWrappedSheet(s.part, c, glow)
				s.part.Transparency = numAt(el.transparency, u, 0)
				return
			end
			if building then
				d.Transparency = 1
				return
			end
			p.Size = Vector3.new(sz.X, 0.05, sz.Z)
			p.CFrame = if alignedNormal then frame else frame + Vector3.new(0, 0.03, 0)
			d.Color3 = Color3.new(c.R * glow, c.G * glow, c.B * glow)
			d.Transparency = numAt(el.transparency, u, 0)
		end)
	end

	builders.light = function(el)
		if not lod.allowLights then
			return
		end
		if type(el.parent) == "string" and el.parent ~= "" then
			local childCtx = table.clone(stageCtx)
			childCtx.worldPoint = function(pt: any): Vector3
				local pcf = resolveParentFrame(el)
				if pcf ~= nil then
					return pcf.Position
				end
				return worldPoint(pt)
			end
			childCtx.frameAt = function(pt: any, aim: any, rot: any): CFrame
				local pcf = resolveParentFrame(el)
				if pcf ~= nil then
					local out = pcf
					if rot ~= nil and not VfxStageMath.isSeq(rot) then
						out *= CFrame.Angles(math.rad(rot[1] or 0), math.rad(rot[2] or 0), math.rad(rot[3] or 0))
					end
					return out
				end
				return frameAt(pt, aim, rot)
			end
			StageSpriteBeam.buildLight(childCtx, el)
		else
			StageSpriteBeam.buildLight(stageCtx, el)
		end
	end

	builders.debris = function(el)
		local life = lifeOf(el)
		local chunks: { any } = {}
		local size = StageDebris.pair(el.size, { 0.5, 1.5 })
		local speed = StageDebris.pair(el.speed, { 20, 40 })
		local spread = math.rad(el.spread or 60)
		local g = (el.gravity or 120) * scale
		local world = el.floor == "world" and isClient
		local started = false
		local rocks: { VfxMesh.Built } = {}
		local stillAt: number? = nil
		local plan, lost = StageDebris.loadPlan(el, o)
		local shards: { [number]: VfxMesh.Built } = {}
		if plan then
			task.spawn(function()
				for i, pc in plan.pieces do
					local b = VfxMesh.build("piece", {
						points = pc.points,
						height = plan.size[3],
						centre = pc.centre,
						slab = { plan.size[1], plan.size[2] },
					})
					if not b then
						break
					end
					if self.finished then
						b.destroy()
						break
					end
					shards[i] = b
					if not started then
						b.part.Parent = nil
						continue
					end
					for _, ch in chunks do
						if ch.shard == i then
							local old: BasePart = ch.part
							b.part.Size = old.Size
							b.part.Color = old.Color
							b.part.Material = old.Material
							b.part.Transparency = old.Transparency
							b.part.CFrame = old.CFrame
							b.part.Parent = old.Parent
							if not old.Anchored then
								b.part.CanCollide = true
								VfxDebris.mark(b.part)
								b.part.Massless = false
								b.part.CustomPhysicalProperties = old.CustomPhysicalProperties
								b.part.Anchored = false
								b.part.AssemblyLinearVelocity = old.AssemblyLinearVelocity
								b.part.AssemblyAngularVelocity = old.AssemblyAngularVelocity
							end
							ch.part = b.part
							if pooledPartSet[old :: Part] then
								releasePooledPart(old)
							else
								old:Destroy()
							end
						end
					end
				end
			end)
			table.insert(cleanups, function()
				for _, b in shards do
					b.destroy()
				end
			end)
		end
		if el.shape == "rock" then
			StageDebris.spawnRocks(el, rocks, function()
				return self.finished
			end, function()
				return started
			end)
			table.insert(cleanups, function()
				for _, b in rocks do
					b.destroy()
				end
			end)
		end
		table.insert(updaters, function(t, dt)
			local at = el.at or 0
			if t < at then
				return
			end
			if not started then
				started = true
				local cf = frameAt(el.point, el.aim, el.rotate)
				StageDebris.warnIfTilted(o, el, plan, cf)
				if plan then
					local thick = plan.size[3]
					local made = if type(plan.made) == "table" and type(plan.made.speed) == "number"
						then plan.made.speed
						else 0
					local push = if type(el.speed) == "number" and made > 0 then el.speed / made else 1
					for i, pc in plan.pieces do
						local ch, s0, s0shape, c =
							StageDebris.makePlanChunk(stageCtx, el, i, pc, thick, push, cf, shards, rng, debrisStart)
						table.insert(chunks, ch)
						if el.rest == true and not world then
							ch.st = {
								ch.pos.X,
								ch.pos.Y,
								ch.pos.Z,
								ch.vel.X,
								ch.vel.Y,
								ch.vel.Z,
								0,
								0,
								s0[9],
								s0[10],
								0,
							}
							ch.hy = c.Size.Y / 2
							ch.hw = c.Size.Z / 2
							ch.shape = s0shape
							ch.turn = frameYaw(cf)
							ch.area = math.max(if type(pc.area) == "number" then pc.area else 0, 1e-6)
						end
						c.CFrame = CFrame.new(ch.pos) * cf.Rotation
					end
				end
				for i = 1, if plan or lost then 0 else (el.count or 6) do
					table.insert(
						chunks,
						StageDebris.makeFreeChunk(stageCtx, el, i, cf, size, speed, spread, world, rocks, rng)
					)
				end
			end
			local u = (t - at) / life
			if plan and el.rest == true and u <= 1 then
				local moving, S, shapes, H, W, A = {}, {}, {}, {}, {}, {}
				for _, ch in chunks do
					if ch.st and not (ch.wait and t - at < ch.wait) then
						table.insert(moving, ch)
						table.insert(S, ch.st)
						table.insert(shapes, ch.shape)
						table.insert(H, ch.hy)
						table.insert(W, ch.hw)
						table.insert(A, ch.area)
					end
				end
				if #moving > 0 and stillAt ~= #moving then
					local new, _, overlapped =
						debrisMeet(S, shapes, H, W, A, dt, g, moving[1].floor, moving[1].turn, scale)
					local same = not overlapped
					for i, ch in moving do
						local a, b = ch.st, new[i]
						if b[11] ~= 1 then
							same = false
						else
							for k = 1, 11 do
								if a[k] ~= b[k] then
									same = false
									break
								end
							end
						end
						ch.st = b
					end
					if dt * DEBRIS_PART > DEBRIS_NUDGE then
						stillAt = if same then #moving else nil
					end
				end
			end
			for _, ch in chunks do
				if u > 1 then
					ch.part.Transparency = 1
					if world then
						ch.part.Anchored = true
						ch.part.CanCollide = false
					end
					continue
				end
				if world then
					if ch.wait ~= nil and not ch.let then
						if t - at < ch.wait then
							continue
						end
						ch.let = true
						local c: BasePart = ch.part
						c.CanCollide = true
						VfxDebris.mark(c)
						c.Massless = false
						c.CustomPhysicalProperties = PhysicalProperties.new(0.7, 0.4, 0.35)
						c.Anchored = false
						c.AssemblyLinearVelocity = ch.vel
						c.AssemblyAngularVelocity = ch.spin
					end
					local from = if ch.wait ~= nil and el.rest == true then 0.85 else 0.7
					ch.part.Transparency = math.clamp((u - from) / (1 - from), 0, 1)
					continue
				end
				if ch.wait and t - at < ch.wait then
					continue
				end
				if ch.st then
					local st = ch.st
					ch.part.Transparency = math.clamp((u - 0.85) / 0.15, 0, 1)
					ch.part.CFrame = CFrame.new(st[1], st[2], st[3])
						* ch.rot
						* CFrame.Angles(0, st[8], 0)
						* CFrame.Angles(st[7], 0, 0)
					continue
				end
				StageDebris.stepFreeChunk(ch, dt, g, u)
			end
		end)
	end

	-- Helper for hit-point-projected radial speed lines (VfxImpactV2.projectSpeedLines) shared by impact & lens layers
	local function makeSpeedLinesOverlay(el: any, defaultColor: Color3)
		if not (el.speedLines == true or type(el.speedLines) == "table") then
			return nil
		end
		local gui, slCfg, renderProjection =
			StagePost.createSpeedLinesGui(el, defaultColor, palette, isClient, cleanups)
		if not gui or not renderProjection then
			return nil
		end
		local focusPt = el.focus or el.point or "target"
		return function(alive: boolean)
			if not alive then
				gui.Enabled = false
				return
			end
			local proj = VfxImpactV2.projectSpeedLines(worldPoint(focusPt), Workspace.CurrentCamera, slCfg)
			renderProjection(proj)
		end
	end
	stageCtx.makeSpeedLinesOverlay = makeSpeedLinesOverlay

	builders.screen = function(el)
		StagePost.buildScreen(stageCtx, el)
	end

	-- impact frame: the anime beat where the world turns to stark black / white for a few frames
	builders.impact = function(el)
		if not (isClient or booth) then
			return
		end
		local life = lifeOf(el)
		local postToken = {}
		table.insert(cleanups, function()
			postStack:pop(postToken)
		end)
		local updateSpeedLines =
			makeSpeedLinesOverlay(el, if el.linesColor ~= nil then rgb(el.linesColor, palette) else Color3.new(1, 1, 1))
		local distObj: any = nil
		if (el.distortion == true or type(el.distortion) == "table") and lod.allowDistortion then
			local dCfg = if type(el.distortion) == "table" then el.distortion else {}
			distObj = VfxImpactV2.spawnDistortion({
				shape = dCfg.shape or "shockwave_ring",
				transparency = dCfg.transparency or 0.92,
				reflectance = dCfg.reflectance or 0.15,
				scaleStart = (dCfg.scaleStart or 0.8) * scale,
				scaleEnd = (dCfg.scaleEnd or 8.5) * scale,
				life = dCfg.life or math.max(life, 0.2),
			})
			if distObj then
				distObj.part.Name = (el.name or "Impact") .. "_Distortion"
				distObj.part.Parent = root
				table.insert(cleanups, function()
					distObj.destroy()
				end)
			end
		end
		local plate: ScreenGui? = nil
		if type(el.image) == "string" then
			local gui = StageImpact.createPlateGui(el, textures, isClient)
			plate = gui
			table.insert(cleanups, function()
				gui:Destroy()
			end)
		end
		local frame: { [string]: any }? = nil
		if el.style == "frame" then
			local paper, ink = StageImpact.resolveFrameColors(el, palette)
			local highlights: { Highlight } = {}
			for _, m in StageImpact.collectFrameModels(anchors, isClient) do
				local h = Instance.new("Highlight")
				h.FillColor = ink
				h.FillTransparency = 0
				h.OutlineTransparency = 1
				h.DepthMode = Enum.HighlightDepthMode.AlwaysOnTop
				h.Enabled = false
				h.Adornee = m
				h.Parent = m
				table.insert(highlights, h)
			end
			local gui, lines = StageImpact.createFrameGui(el, textures, palette, ink, isClient)
			local id = {}
			frame = {
				paper = paper,
				highlights = highlights,
				gui = gui,
				lines = lines,
				scale = el.linesScale or 1.6,
				focus = el.focus or el.point or "target",
				id = id,
				on = false,
			}
			table.insert(cleanups, function()
				mood:pop(id)
				for _, h in highlights do
					highlightSlots:release(h)
					h:Destroy()
				end
				gui:Destroy()
			end)
		end
		local mode = el.mode or (if plate or frame or el.impactMode ~= nil then "none" else "white")
		local driveImpactMode = StagePost.makeImpactModeDriver(postStack, el, 50, function(_u: number)
			return rgb(el.tint or { 255, 255, 255 }, palette)
		end, cleanups)
		table.insert(updaters, function(t)
			local at = el.at or 0
			local alive = t >= at and t <= at + life
			if driveImpactMode then
				driveImpactMode(
					alive and falloff(where.Position, el.radius) > 0,
					t,
					at,
					math.clamp((t - at) / life, 0, 1)
				)
			end
			if plate then
				plate.Enabled = alive
			end
			if frame then
				if alive and not frame.on then
					frame.on = true
					mood:push(frame.id, 10, {
						fogColor = frame.paper,
						fogStart = 0,
						fogEnd = 1,
						["atmo.density"] = 1,
						["atmo.offset"] = 0,
						["atmo.color"] = frame.paper,
						["atmo.decay"] = frame.paper,
						["atmo.glare"] = 0,
						["atmo.haze"] = 10,
					})
					for _, h in frame.highlights do
						lightUp(h, VfxHighlight.HERO, true)
					end
					frame.gui.Enabled = true
				elseif not alive and frame.on then
					frame.on = false
					mood:pop(frame.id)
					for _, h in frame.highlights do
						lightUp(h, VfxHighlight.HERO, false)
					end
					frame.gui.Enabled = false
				end
				if alive and frame.lines then
					StageImpact.positionFrameLines(frame.lines, worldPoint(frame.focus), frame.scale)
				end
			end
			if updateSpeedLines then
				updateSpeedLines(alive and falloff(where.Position, el.radius) > 0)
			end
			if distObj then
				if t < at then
					distObj.part.Transparency = 1
				else
					distObj.part.CFrame = CFrame.new(worldPoint(el.focus or el.point or { 0, 0, 0 }))
					distObj.update(t - at)
				end
			end
			local ccActive = alive and mode ~= "none" and falloff(where.Position, el.radius) > 0
			if ccActive then
				local br, ct, sat = StageImpact.impactModeGrade(mode)
				local vals: { [string]: any } = {
					brightness = br,
					contrast = ct,
					saturation = sat,
					tintColor = rgb(el.tint or { 255, 255, 255 }, palette),
				}
				if el.bloom ~= nil then
					vals.bloomIntensity = numAt(el.bloom, math.clamp((t - at) / life, 0, 1), 0)
				end
				if el.exposure ~= nil then
					vals.exposure = numAt(el.exposure, math.clamp((t - at) / life, 0, 1), 0)
				end
				postStack:push(postToken, el.priority or 50, vals)
			else
				postStack:pop(postToken)
			end
		end)
	end

	builders.shake = function(el)
		StagePost.buildShake(stageCtx, el)
	end

	builders.fov = function(el)
		StagePost.buildFov(stageCtx, el)
	end

	-- glow: an anchored part of the caller's (a sword blade: "@blade") turns to light over the layer's life, then
	-- gets its own colour / material back
	-- trail: a Roblox Trail between two points: on a part the caller passes ("target": "@blade", "span": two local
	-- offsets along it: a sword's trail) or between two effect points ("from" / "to", re-read every frame)
	-- trail "mesh": true - the RIBBON: the same swept surface as real geometry (VfxMesh.ribbon), its texture's alpha + glow
	-- through a SurfaceAppearance (`surface` = the glow strength, 0 = none), u / v as the player draws it, never turned
	-- to the camera (a Roblox Trail's FaceCamera twisted a blade's smear toward the viewer: Sample Game 2026-10-28,
	-- the owner: "they don't look proper"). The engine ignores vertex alpha, so the fade along the trail is the
	-- texture's; `transparency` runs over the LAYER's life, the whole ribbon at once.
	local function meshRibbon(el: any, host: BasePart)
		local life = lifeOf(el)
		local lifetime = el.lifetime or 0.5
		local samples = math.clamp(el.samples or 48, 4, 120)
		local span = el.span or { { 0, -1, 0 }, { 0, 1, 0 } }
		local s0 = Vector3.new(span[1][1], span[1][2], span[1][3]) * scale
		local s1 = Vector3.new(span[2][1], span[2][2], span[2][3]) * scale
		local hist: { { t: number, a: Vector3, b: Vector3 } } = {}
		local ribbon: VfxMesh.Ribbon? = nil
		local groundRayFn = if el.groundConform == true then makeStageRaycastFn() else nil
		task.spawn(function()
			local r, why = VfxMesh.ribbon(samples, (el.reach or 12) * scale, el.critical)
			if r and self.finished then
				r.destroy()
				return
			end
			if not r then
				-- no EditableMesh (the memory budget, or a place with "Allow Mesh & Image APIs" off): the same smear as a
				-- FLAT Roblox Trail - never facing the camera - its glow from `surface`, its fade along the trail as a trail's
				ribbonFails += 1
				if ribbonFails >= RIBBON_GIVE_UP and not ribbonWarned then
					ribbonWarned = true
					warn(`[VfxStage] mesh trails drawn as flat Trails (enable Allow Mesh & Image APIs): {why}`)
				end
				if not self.finished then
					builders.trail(el, true)
				end
				return
			end
			ribbonFails = 0
			local mp = r.part
			mp.Name = el.name or "Ribbon"
			mp.Material = (Enum.Material :: any)[el.material or "SmoothPlastic"]
			local id = textureId(textures, el.texture)
			local strength = if type(el.surface) == "number" then el.surface else 0
			if id ~= "" and not applySurface(mp, el.texture, id, strength) then
				mp.TextureID = id
			end
			mp.Color = colorAt(el.color, 0, palette)
			mp.Transparency = 1
			mp.Parent = root
			ribbon = r
		end)
		table.insert(cleanups, function()
			if ribbon then
				ribbon.destroy()
			end
		end)
		table.insert(updaters, function(t)
			local at = el.at or 0
			local u = (t - at) / life
			-- (a released stage takes no new sample: the tail it has fades out - ribbonEmits)
			local takes = ribbonEmits(t, at, life, host.Parent ~= nil, self.released)
			ribbonHistory(
				hist,
				t,
				lifetime,
				samples,
				if takes
					then function()
						local cf = host.CFrame
						local pa, pb = cf:PointToWorldSpace(s0), cf:PointToWorldSpace(s1)
						if el.groundConform == true and groundRayFn then
							local conformed = VfxInteract.groundConformPath({ pa, pb }, groundRayFn, 0.12 * scale)
							if conformed[1] then
								pa = conformed[1].position
							end
							if conformed[2] then
								pb = conformed[2].position
							end
						end
						return pa, pb
					end
					else nil
			)
			local r = ribbon
			if not r then
				return
			end
			if ribbonDone(u, self.released, #hist) then -- its tail aged out and no sample will come: back to the pool now
				ribbon = nil
				r.destroy()
				return
			end
			if #hist < 2 then
				r.part.Transparency = 1
				return
			end
			local ends = table.create(#hist)
			for i, h in hist do
				-- widthScale over the sample's age, about the span's middle (as the player's trail)
				local ws = numAt(el.widthScale, (t - h.t) / lifetime, 1)
				local mid = h.a:Lerp(h.b, 0.5)
				ends[i] = { mid:Lerp(h.a, ws), mid:Lerp(h.b, ws) }
			end
			r.set(ends, hist[#hist].a:Lerp(hist[#hist].b, 0.5))
			r.part.Transparency = numAt(el.transparency, math.clamp(u, 0, 1), 0)
		end)
	end

	-- flat: draw a mesh trail as a flat Trail now (its ribbon could not be built)
	builders.trail = function(el, flat: boolean?)
		local life = lifeOf(el)
		local host: BasePart = base
		if el.mesh and not flat and not ribbonWarned then -- once ribbons are given up, every later one is flat at once
			local target = el.target
			local a = if type(target) == "string" and string.sub(target, 1, 1) == "@"
				then anchors[string.sub(target, 2)]
				else nil
			if a and a:IsA("BasePart") then
				meshRibbon(el, a :: BasePart)
				return
			end
		end
		local target = el.target
		local socketName: string? = nil
		if type(target) == "string" then
			local prefix = string.sub(target, 1, 1)
			if prefix == "@" then
				local a = anchors[string.sub(target, 2)]
				if a and a:IsA("BasePart") then
					host = a :: BasePart
				end
			elseif prefix == "#" then
				socketName = string.sub(target, 2)
			end
		end
		local trail, a0, a1 = StageSpriteBeam.createFlatTrail(stageCtx, el, host)
		local span = el.span or { { 0, -1, 0 }, { 0, 1, 0 } }
		local groundRayFn = if el.groundConform == true then makeStageRaycastFn() else nil
		table.insert(cleanups, function()
			trail:Destroy()
			releasePooledAttachment(a0)
			releasePooledAttachment(a1)
		end)
		table.insert(updaters, function(t)
			local at = el.at or 0
			local u = (t - at) / life
			local alive = t >= at and u <= 1
			trail.Enabled = alive and not self.released
			if alive and host == base then
				local p0: Vector3, p1: Vector3
				local lf = if socketName then layerFrames[socketName] else nil
				if lf ~= nil then
					p0 = lf:PointToWorldSpace(Vector3.new(span[1][1], span[1][2], span[1][3]) * scale)
					p1 = lf:PointToWorldSpace(Vector3.new(span[2][1], span[2][2], span[2][3]) * scale)
				else
					p0 = worldPoint(el.from or { 0, -1, 0 })
					p1 = worldPoint(el.to or { 0, 1, 0 })
				end
				if el.groundConform == true and groundRayFn then
					local conformed = VfxInteract.groundConformPath({ p0, p1 }, groundRayFn, 0.12 * scale)
					if conformed[1] then
						p0 = conformed[1].position
					end
					if conformed[2] then
						p1 = conformed[2].position
					end
				end
				a0.WorldPosition = p0
				a1.WorldPosition = p1
			end
		end)
	end

	-- highlight: Roblox's Highlight on a model or part the caller passes in ("@body" = the character): the body takes
	-- the effect's colour (fill) and a glowing rim (outline) — an aura lighting its fighter. 31 Highlights per client.
	builders.highlight = function(el)
		local a = anchors[string.sub(tostring(el.target or ""), 2)]
		if not (a and (a:IsA("Model") or a:IsA("BasePart"))) then
			return
		end
		local life = lifeOf(el)
		local h = Instance.new("Highlight")
		h.Name = "Highlight_" .. tostring(el.name or "")
		h.Adornee = a
		h.Enabled = false
		h.DepthMode = (Enum.HighlightDepthMode :: any)[el.depthMode or "Occluded"]
		h.Parent = root
		table.insert(cleanups, function()
			highlightSlots:release(h)
			h:Destroy()
		end)
		table.insert(updaters, function(t)
			local at = el.at or 0
			local u = (t - at) / life
			if t < at or u > 1 then
				lightUp(h, VfxHighlight.HERO, false)
				return
			end
			lightUp(h, VfxHighlight.HERO, true)
			h.FillColor = colorAt(el.fill, u, palette)
			h.OutlineColor = colorAt(el.outline, u, palette)
			h.FillTransparency = numAt(el.fillTransparency, u, 0.6)
			h.OutlineTransparency = numAt(el.outlineTransparency, u, 0)
		end)
	end

	builders.glow = function(el)
		StagePost.buildGlow(stageCtx, el)
	end

	builders.swarm = function(el)
		local count = math.clamp(el.count or 40, 1, if el.shape == "Rock" then 40 else 150)
		local folder = Instance.new("Folder")
		folder.Name = "Swarm_" .. tostring(el.name or "")
		folder.Parent = root
		local parts, state, rngS = StageSwarm.createParticles(el, count, scale, folder)
		local stones: { VfxMesh.Built } = {}
		local native: { [number]: Vector3 } = {}
		if type(el.shell) == "string" and el.shell ~= "" then
			StageSwarm.spawnShells(el, count, parts, state, rngS, folder, native, stones, textures, function()
				return self.finished
			end)
		elseif el.shape == "Rock" then
			StageSwarm.spawnRocks(el, count, parts, state, rngS, folder, native, stones, function()
				return self.finished
			end)
		end
		table.insert(cleanups, function()
			for _, b in stones do
				b.part.Reflectance = 0
				b.destroy()
			end
			folder:Destroy()
		end)
		local cfs: { CFrame } = table.create(count)
		local curl = el.curl
		local att = el.attract
		local fieldEls = StageSwarm.loadField(el, o)
		local cloudPts = StageSwarm.loadCloud(el, o)
		local grav = (el.gravity or 0) * scale
		local drag = el.drag or 0
		local floor = el.floor
		local onBounce = if type(floor) == "table" and type(floor.onBounce) == "table" then floor.onBounce else nil
		local subAt: Attachment? = nil
		local subEm: ParticleEmitter? = nil
		local subUsed = 0
		if onBounce then
			local at, em = StageSwarm.createBounceEmitter(onBounce, scale, palette, folder, stageEmitter)
			subAt, subEm = at, em
			table.insert(cleanups, 1, function()
				releasePooledEmitter(subEm)
				subEm = nil
			end)
		end
		local last = nil :: number?
		local stride, frameN = 1, 0
		table.insert(updaters, function(t)
			local frameDt = if last then math.clamp(t - last, 0, 1 / 15) else 0
			last = t
			local cam = Workspace.CurrentCamera
			if cam and VfxBudget.swarmCulled((cam.CFrame.Position - worldPoint(el.point or { 0, 0, 0 })).Magnitude) then
				return
			end
			frameN += 1
			local spent = os.clock()
			for i, q in state do
				local part = parts[i]
				local age = t - q.born
				if age < 0 or age > q.life then
					part.Transparency = 1
					cfs[i] = part.CFrame
					if age < 0 then
						q.pos = nil
					end
					q.moved = nil
					continue
				end
				if q.pos ~= nil and q.moved ~= nil and not VfxBudget.swarmMoves(i, frameN, stride) then
					continue
				end
				local dt = if q.moved ~= nil then math.clamp(t - q.moved, 0, 0.25) else frameDt
				q.moved = t
				if q.pos == nil then
					q.pos = worldPoint(el.point or { 0, 0, 0 }) + q.off
				end
				local pos = q.pos :: Vector3
				local v = StageSwarm.stepForces(
					q,
					i,
					pos,
					q.vel,
					t,
					dt,
					el,
					scale,
					curl,
					att,
					fieldEls,
					cloudPts,
					grav,
					drag,
					worldPoint,
					fieldAt,
					cloudPull
				)
				pos += v * dt
				if floor then
					local fy = worldPoint({ 0, floor.y or 0, 0 }).Y
					local hit, y2, vy2, land = VfxBounce.contact(pos.Y, v.Y, fy, floor.bounce)
					if hit then
						pos = Vector3.new(pos.X, y2, pos.Z)
						v = Vector3.new(v.X * 0.8, vy2, v.Z * 0.8)
						local n = if onBounce then VfxBounce.burst(onBounce, land / scale, subUsed) else 0
						if n > 0 and subAt and subEm then
							subUsed += 1
							subAt.WorldPosition = pos
							subEm:Emit(n)
						end
					end
				end
				q.pos, q.vel = pos, v
				local u = age / q.life
				local size = numAt(el.size, u, 0.3) * scale
				local own = native[i]
				part.Size = if own
					then own * (math.max(size, 0.05) / math.max(own.X, own.Y, own.Z, 1e-3))
					else Vector3.one * math.max(size, 0.05)
				part.Color = colorAt(el.color, u, palette)
				part.Transparency = numAt(el.transparency, u, 0)
				cfs[i] = if q.axis
					then CFrame.new(pos) * CFrame.fromAxisAngle(q.axis, q.rate * age)
					else CFrame.new(pos)
			end
			Workspace:BulkMoveTo(parts, cfs, Enum.BulkMoveMode.FireCFrameChanged)
			self.swarmMs = (os.clock() - spent) * 1000
			stride = VfxBudget.swarmStride((os.clock() - spent) * 1000, stride)
		end)
	end

	builders.lens = function(el)
		StagePost.buildLens(stageCtx, el, flareMarks)
	end

	-- crater: the ground is CHANGED (board/plans/archive/aaa-vfx-research.md, world interaction) - terrain under `point` carved
	-- to Air in a ball of `radius` studs sunk `depth` below the surface, at `at`; the voxels it took come back when the
	-- layer's life ends (or the stage stops), so a replayed effect never digs a hole to the core. On a PART floor (no
	-- terrain under the point: most arenas, the booth's own floor) the ROCK RING instead (src/kit/VfxRockRing.luau): the
	-- rock_ring mark laid on that part's face in its colour, and a ring of chunks of its material thrown up round the
	-- rim, leaning out from the hit, sinking back and fading over the last quarter of the life. "rocks": the number of
	-- chunks (default about one a stud of radius; 0 = the mark alone), "texture": the mark (default rock_ring)
	builders.crater = function(el)
		if not (isClient or booth) then
			return
		end
		local terrain = Workspace.Terrain
		local life = lifeOf(el)
		local saved: any = nil
		local region: Region3? = nil
		local mode: string? = nil -- what was under the point when it went off: "terrain" | "part" | "none"
		local ring: { folder: Folder, plate: Part, mark: Decal, chunks: { { part: BasePart, rest: CFrame, height: number } } }? =
			nil
		local function dropRing()
			if ring then
				releasePooledPart(ring.plate)
				for _, c in ring.chunks do
					releasePooledPart(c.part)
				end
				ring.folder:Destroy()
				ring = nil
			end
		end
		table.insert(cleanups, dropRing)
		local function groundUnder(at: Vector3): RaycastResult?
			return StageHelpers.groundUnder(root, at)
		end
		local function layRing(hit: RaycastResult)
			local floorPart = hit.Instance :: BasePart
			local r = (el.radius or 6) * scale
			local frame: CFrame
			if el.alignNormal == true then
				local rot = el.rotate or { 0, 0, 0 }
				local aligned = VfxInteract.alignToSurface(hit.Position, hit.Normal, math.rad(rot[2] or 0), 0)
				frame = aligned.cframe or CFrame.new(hit.Position)
			else
				local up = hit.Normal
				local side = if math.abs(up.Y) < 0.95
					then Vector3.new(0, 1, 0):Cross(up)
					else Vector3.new(1, 0, 0):Cross(up)
				frame = CFrame.fromMatrix(hit.Position, side.Unit, up)
			end
			local folder = Instance.new("Folder")
			folder.Name = "RockRing_" .. tostring(el.name or "")
			folder.Parent = root
			local w = VfxRockRing.decalWidth(r)
			local plate = stagePart("RockRingMark", folder)
			plate.Size = Vector3.new(w, 0.05, w)
			plate.CFrame = frame * CFrame.new(0, 0.03, 0)
			local mark = Instance.new("Decal")
			mark.Face = Enum.NormalId.Top
			mark.Texture = textureId(textures, el.texture or VfxRockRing.TEXTURE)
			mark.Color3 = floorPart.Color -- the grey mark in the floor's own colour
			mark.Parent = plate
			local chunks: { { part: BasePart, rest: CFrame, height: number } } = {}
			for i, rock in VfxRockRing.plan(r, el.seed or 1, el.rocks) do
				local p = stagePart("RockRingChunk", folder)
				p.Size = Vector3.new(rock.size[1], rock.size[2], rock.size[3])
				p.Material = floorPart.Material
				p.MaterialVariant = floorPart.MaterialVariant
				p.Color = floorPart.Color:Lerp(Color3.new(0, 0, 0), 0.06 + 0.12 * VfxRockRing.hash(i, 9, el.seed or 1))
				p.CastShadow = true
				p.Transparency = 0
				-- round the rim, turned its own way, then leaned OUT from the hit about the rim's tangent
				local out = Vector3.new(math.cos(rock.angle), 0, math.sin(rock.angle))
				local rest = frame
					* CFrame.new(out * rock.distance)
					* CFrame.fromAxisAngle(Vector3.new(-out.Z, 0, out.X), -rock.tilt)
					* CFrame.Angles(0, rock.yaw, 0)
				table.insert(chunks, { part = p :: BasePart, rest = rest, height = rock.size[2] })
			end
			ring = { folder = folder, plate = plate, mark = mark, chunks = chunks }
		end
		local function poseRing(lt: number)
			local rg = ring
			if not rg then
				return
			end
			local up = VfxRockRing.rise(lt, life)
			for _, c in rg.chunks do
				-- sunk: its top at the floor; up: 85 % of it stands out of the floor
				c.part.CFrame = c.rest * CFrame.new(0, c.height * (up * 0.85 - 0.5), 0)
			end
			rg.mark.Transparency = VfxRockRing.fade(lt, life)
		end
		local function restore()
			if saved and region then
				local back = CraterRefs.give(craterCells, saved.keys)
				if next(back) ~= nil then
					local mats, occ = terrain:ReadVoxels(region, 4)
					for k, cell in back do
						local i = saved.at[k]
						mats[i[1]][i[2]][i[3]] = cell.material
						occ[i[1]][i[2]][i[3]] = cell.occupancy
					end
					terrain:WriteVoxels(region, 4, mats, occ)
				end
				saved = nil
			end
		end
		table.insert(cleanups, restore)
		table.insert(updaters, function(t)
			local at = el.at or 0
			if t < at then
				return
			end
			if mode == nil and t <= at + life then
				-- what is under the point decides, once: terrain is carved, a part gets the rock ring
				local hit = groundUnder(worldPoint(el.point or { 0, 0, 0 }))
				mode = VfxRockRing.ground(if hit then { terrain = hit.Instance == terrain } else nil)
				if mode == "part" and hit then
					layRing(hit)
				end
			end
			if mode == "part" then
				if t > at + life then
					dropRing()
				else
					poseRing(t - at)
				end
				return
			end
			if t > at + life then
				restore()
				return
			end
			if saved or region then
				return
			end
			local r = (el.radius or 6) * scale
			local depth = math.min((el.depth or (el.radius or 6) * 0.4) * scale, r) -- the bowl's depth below the surface
			local centre = worldPoint(el.point or { 0, 0, 0 }) + Vector3.new(0, r - depth, 0)
			local pad = Vector3.one * (r + 4)
			local reg = Region3.new(centre - pad, centre + pad):ExpandToGrid(4)
			region = reg
			local materials, occupancies = terrain:ReadVoxels(reg, 4)
			local corner = reg.CFrame.Position - reg.Size / 2
			local n = materials.Size
			local keys, cellAt = CraterRefs.grid(
				math.round(corner.X / 4),
				math.round(corner.Y / 4),
				math.round(corner.Z / 4),
				n.X,
				n.Y,
				n.Z
			)
			CraterRefs.take(craterCells, keys, function(k: string): CraterRefs.Cell
				local i = cellAt[k]
				return { material = materials[i[1]][i[2]][i[3]], occupancy = occupancies[i[1]][i[2]][i[3]] }
			end)
			saved = { keys = keys, at = cellAt }
			terrain:FillBall(centre, r, Enum.Material.Air)
		end)
	end

	builders.world = function(el)
		if not (isClient or booth) then
			return
		end
		local life = lifeOf(el)
		local hasAtmo = Lighting:FindFirstChildOfClass("Atmosphere") ~= nil
		local id = {}
		local rays, dof = StageImpact.createWorldExtras(el)
		table.insert(cleanups, function()
			mood:pop(id)
			if rays then
				rays:Destroy()
			end
			if dof then
				dof:Destroy()
			end
		end)
		table.insert(updaters, function(t)
			local at = el.at or 0
			local u = (t - at) / life
			local alive = t >= at and u <= 1
			if not alive then
				mood:pop(id)
				if rays then
					rays.Intensity = 0
				end
				if dof then
					dof.FarIntensity = 0
				end
				return
			end
			local k = falloff(where.Position, el.radius)
			local want = StageImpact.computeWorldWant(el, u, k, hasAtmo, mood, palette)
			mood:push(id, 0, want)
			StageImpact.updateWorldExtras(rays, dof, el, u, k, where.Position, scale)
		end)
	end

	builders.sound = function(el)
		local played = false
		table.insert(updaters, function(t)
			if played or t < (el.at or 0) or not o.assets then
				return
			end
			played = true
			if self.catchTo and (el.at or 0) < self.catchTo - 0.1 then
				return -- a late start: this sound's moment is past (played now it would sound with every other one)
			end
			local pitch = el.pitch or 1
			o.assets.play(el.sound, worldPoint(el.point or { 0, 0, 0 }), {
				Volume = el.volume or 1,
				PlaybackSpeed = if type(pitch) == "table" then rng:NextNumber(pitch[1], pitch[2]) else pitch,
				RollOffMaxDistance = el.radius or 500,
			})
		end)
	end

	local isMuted = StageHelpers.makeMuteChecker(o.mute)
	local withMaterial = StageHelpers.makeMaterialResolver(o, root, getWhere)
	-- DETAIL TIERS (the owner's limitations file, F-R06): played at a detail level (opts.detail: Low | Medium | High),
	-- a layer whose tier is above it is not built at all, and one with a tierCount for it emits that share of its
	-- count and rate (VfxBudget.layerAt). A layer's tier is its own ("tier" / "tierCount") or, where it says none,
	-- the kit's rule (VfxBudget.auto: every effect is tiered). With no level, everything plays as it is written
	local tiers = if o.detail ~= nil then VfxBudget.auto(preset.layers) else {}
	local rawLayers = preset.layers or {}
	local sortedIndices, cycleErr = StageHelpers.topoSortLayerIndices(rawLayers)
	if cycleErr then
		warn(`[VfxStage] {cycleErr}`)
	end
	for _, index in sortedIndices do
		local raw = rawLayers[index]
		local el = VfxBudget.layerAt(withMaterial(raw), o.detail, tiers[index])
		if el == nil then
			continue
		end
		local b = builders[el.kind]
		if isMuted(el.name) then
			continue
		end
		if b then
			b(el)
		else
			warn(`[VfxStage] unknown layer kind "{el.kind}"`)
		end
	end

	-- clock -------------------------------------------------------------------------------------------------
	local target: number? = nil
	local holdUntil: number? = nil
	local catching = false -- a late start is running the clock forward (below): steps are the effect's own time
	local conn: RBXScriptConnection
	local function applyScale()
		local s = if self.frozen or holdUntil then 0 else self.timeScale
		clockRunning = s > 0
		for _, e in emitters do
			e.pe.TimeScale = math.clamp(s * e.scale, 0, 1)
			e.pe.Enabled = e.want and clockRunning and not self.released
		end
		for _, sc in scrolling do
			sc.beam.TextureSpeed = sc.speed * s
		end
	end
	local function finish()
		if self.finished then
			return
		end
		self.finished = true
		conn:Disconnect()
		for _, c in cleanups do
			pcall(c)
		end
		for _, e in emitters do
			e.pe.Enabled = false
		end
		-- release pooled emitters, lights, beams BEFORE attachments, parts, and root:Destroy() so all return intact
		for _, pe in pooledEmitters do
			releasePooledEmitter(pe)
		end
		table.clear(pooledEmitters)
		for _, l in pooledLights do
			releasePooledLight(l)
		end
		table.clear(pooledLights)
		for _, b in pooledBeams do
			releasePooledBeam(b)
		end
		table.clear(pooledBeams)
		for _, a in pooledAttachments do
			releasePooledAttachment(a)
		end
		table.clear(pooledAttachments)
		for _, p in pooledParts do
			releasePooledPart(p)
		end
		table.clear(pooledParts)
		root:Destroy()
		live[self] = nil
		feelCtrl.applyBloom()
		if booth then
			feelCtrl.applyFeel(0)
		end
	end
	-- a step moves the clock by the frame's time, but never by more than the REAL time since the last step (or since
	-- the stage was made): a Heartbeat's dt is the whole PREVIOUS frame, and an effect played inside a long frame (the
	-- avatar arriving hitches a client 0.3 to 1.3 s) jumped that far into its life on its first step - seen in Studio,
	-- 2026-11-16: 1.35 s of the effect gone 0.02 s after it was played
	local stepClock = os.clock()
	local lodAccum = 0
	local firstStepDone = false
	local function step(dt: number)
		if self.finished then
			return
		end
		if not catching then
			dt, stepClock = VfxNet.stepBy(dt, os.clock(), stepClock)
		end
		self.lastTick = os.clock()
		if followPart then
			if not followPart.Parent then
				finish()
				return
			end
			where = followPart.CFrame * followOffset
			base.CFrame = where
		end
		if isClient and not booth and not o.forceHero and not catching then
			local cam = Workspace.CurrentCamera
			local dist = if type(o.distance) == "number"
				then o.distance
				elseif cam then (cam.CFrame.Position - where.Position).Magnitude
				else 0
			local fps = if type(o.fps) == "number" then o.fps else fpsEma
			lod = VfxPool.evaluateLOD(dist, fps, o.lodOpts)
			self.lod = lod
		end
		-- hit-stop: preset.hitstop = [{ at, hold }] freezes the clock for `hold` REAL seconds when it crosses `at`
		if holdUntil then
			if os.clock() < holdUntil then
				for _, u in updaters do -- layers still get their frame (anchors move, camera feel settles)
					pcall(u, self.time, 0)
				end
				return
			end
			holdUntil = nil
			applyScale()
		end
		local warp = StageHelpers.timewarpRate(preset.timewarp, self.time)
		local d = if self.frozen then 0 elseif catching then dt else dt * self.timeScale * warp
		local t = self.time + d
		if target and t >= target then
			d = math.max(0, target - self.time)
			t = target
			target = nil
			self.frozen = true
			applyScale()
		end
		for _, h in preset.hitstop or {} do
			if not catching and self.time < h.at and t >= h.at then
				t = h.at
				d = h.at - self.time
				holdUntil = os.clock() + (h.hold or 0.08)
				applyScale()
				break
			end
		end
		self.time = t
		-- LOD stepRate throttling (60 Hz hero / 30 Hz mid / 15 Hz low / 0 Hz culled)
		local forceUpdate = (not firstStepDone) or catching or booth or target ~= nil
		local doUpdate = forceUpdate
		local effDt = d
		if not forceUpdate then
			local stepNow, nextAccum, stepDt = VfxPool.shouldStep(lod.stepRate, lodAccum, d)
			lodAccum = nextAccum
			doUpdate = stepNow
			effDt = stepDt
		else
			lodAccum = 0
		end
		if doUpdate then
			firstStepDone = true
			-- one broken layer must not keep the whole effect alive: it is warned about once and dropped
			for i, u in updaters do
				local ok, err = (pcall :: any)(u, t, effDt)
				if not ok then
					warn(`[VfxStage] {o.name or "effect"}: a layer failed and was dropped: {err}`)
					updaters[i] = function() end
				end
			end
			feelCtrl.applyBloom()
		end
		if booth then
			feelCtrl.applyBoothCamera(o, t, d)
		end
		if t >= self.duration then
			finish()
		end
	end
	if not booth then
		feelCtrl.bindFeel()
	end
	live[self] = true
	conn = RunService.Heartbeat:Connect(step)
	applyScale()
	step(0)
	-- a LATE start (a broadcast that arrived o.late REAL seconds late): the effect's clock is run to where it would be
	-- by now - VfxNet.clockAt counts the hit-stops it would have held at and its slow motion - in small steps of its
	-- own time, before the first frame is drawn. A hit-stop passed over does not hold again; one it lands IN is held
	-- for what is left of it. A sound whose moment is over 0.1 s past is not played (a second late, fifteen sounds
	-- would sound at once). What it cannot do: particles emitted in those steps are all born now (a burst that
	-- should be half faded is fresh)
	local catchTo, holdLeft = VfxNet.clockAt(o.late, self.duration, preset.hitstop, preset.timewarp)
	if catchTo > 0 then
		catching = true
		self.catchTo = catchTo
		for _, d in VfxNet.catchUp(catchTo) do
			if self.finished then
				break
			end
			step(d)
		end
		catching = false
		self.catchTo = nil
		if holdLeft > 0 and not self.finished then
			holdUntil = os.clock() + holdLeft
			applyScale()
		end
	end

	function self.freeze(s: any)
		s.frozen = true
		applyScale()
	end
	function self.resume(s: any)
		s.frozen = false
		applyScale()
	end
	-- 0..1: particles cannot run faster than real time, so neither does the rest of the stage
	function self.setTimeScale(s: any, k: number)
		s.timeScale = math.clamp(k, 0, 1)
		applyScale()
	end
	-- run (at the current time scale) until the clock reaches t, then freeze exactly there; the clock never runs
	-- backwards (an earlier t just freezes now)
	function self.advanceTo(s: any, t: number)
		if t <= s.time + 1e-6 then
			s.frozen = true
			applyScale()
			return
		end
		target = t
		s.frozen = false
		applyScale()
	end
	function self.stop(_s: any)
		finish()
	end
	function self.release(s: any)
		s.released = true
		applyScale()
	end
	self.root = root
	return self :: Stage
end

-- how many mesh layers drew their stand-in shape at least one frame, because their mesh was not built yet or
-- never was (a playtest holds a game to 0 once its effects are warmed: Vfx.prewarmAtSpawn)
function VfxStage.standIns(): number
	return standInsShown
end

return VfxStage
