--!strict
-- UiCanvasFx (ReplicatedStorage.kit.UiCanvasFx) — Procedural real-time Roblox EditableImage UI shader engine.
--
-- Strictly procedural via AssetService:CreateEditableImage + Content.fromObject (zero external asset-ID pixel
-- reads, avoiding Roblox creator-ownership traps). Every shader is split into:
--   1. Pure-Luau pixel-kernel math & RGBA buffer rasterizers (100% Lune-testable with zero Roblox DataModel):
--        UiCanvasFx.fluidLevel(xNorm, t, fill, slosh?)
--        UiCanvasFx.writeFluid(buf, w, h, t, fill, slosh?, opts?) / UiCanvasFx.renderFluid(...)
--        UiCanvasFx.crackSegments(seed, severity, w, h)
--        UiCanvasFx.writeCrack(buf, w, h, seed, severity, opts?) / UiCanvasFx.renderCrack(...)
--        UiCanvasFx.scopeWave(mode, t, samples?)
--        UiCanvasFx.writeScope(buf, w, h, mode, t, opts?) / UiCanvasFx.renderScope(...)
--        UiCanvasFx.dissolveAlpha(noise, progress, edgeWidth?)
--        UiCanvasFx.writeDissolve(buf, w, h, progress, opts?) / UiCanvasFx.renderDissolve(...)
--   2. Roblox runtime drivers returning callable cleanup handles ({ ..., stop, destroy } with __call = stop):
--        UiCanvasFx.fluid(img, opts?)     -> real-time sloshing fluid meniscus with inertia, bubbles & caustics
--        UiCanvasFx.crack(img, seed, sev) -> branching radial glass fractures with bright specular refraction rim
--        UiCanvasFx.scope(img, mode, opts)-> live "radar" sweep, "sonar" ping rings, or "ecg" heartbeat trace
--        UiCanvasFx.dissolve(img, opts?)  -> smooth burn / ink-bleed threshold shader with hot glowing edge
--
-- Respects GuiService.ReducedMotionEnabled and reduceFlashing (clamps animated sweep/flash to a calm static frame).

local UiCanvasFx = {}

export type RGB = { number }

export type CrackSegment = {
	x1: number,
	y1: number,
	x2: number,
	y2: number,
	width: number,
	depth: number,
	alpha: number,
}

export type FluidHandle = typeof(setmetatable(
	{} :: {
		setFill: (number) -> (),
		impulse: (number) -> (),
		stop: () -> (),
		destroy: () -> (),
	},
	{} :: { __call: (any) -> () }
))

export type CrackHandle = typeof(setmetatable(
	{} :: {
		setSeverity: (number) -> (),
		stop: () -> (),
		destroy: () -> (),
	},
	{} :: { __call: (any) -> () }
))

export type ScopeHandle = typeof(setmetatable(
	{} :: {
		setMode: (string) -> (),
		setData: (any) -> (),
		stop: () -> (),
		destroy: () -> (),
	},
	{} :: { __call: (any) -> () }
))

export type DissolveHandle = typeof(setmetatable(
	{} :: {
		setProgress: (number) -> (),
		stop: () -> (),
		destroy: () -> (),
	},
	{} :: { __call: (any) -> () }
))

local TWO_PI = math.pi * 2

-- ------------------------------------------------------------------ accessibility & lazy Roblox services
local reducedMotionOverride: boolean? = nil
local reduceFlashingFlag = false

local function getService(name: string): any
	local ok, svc = pcall(function()
		return game:GetService(name)
	end)
	return if ok then svc else nil
end

function UiCanvasFx.setReducedMotion(on: boolean?)
	if on == nil then
		reducedMotionOverride = nil
	else
		reducedMotionOverride = on == true
	end
end

function UiCanvasFx.setReduceFlashing(on: boolean?)
	reduceFlashingFlag = on == true
end

function UiCanvasFx.isReducedMotion(): boolean
	if reducedMotionOverride ~= nil then
		return reducedMotionOverride
	end
	local guiService = getService("GuiService")
	if not guiService then
		return false
	end
	local ok, on = pcall(function()
		return (guiService :: any).ReducedMotionEnabled
	end)
	return ok and on == true
end

function UiCanvasFx.isReduceFlashing(): boolean
	return reduceFlashingFlag
end

local function shouldFreeze(opts: { [string]: any }?): boolean
	if opts and opts.reducedMotion ~= nil then
		if opts.reducedMotion == true then
			return true
		end
	elseif UiCanvasFx.isReducedMotion() then
		return true
	end
	if opts and opts.reduceFlashing ~= nil then
		if opts.reduceFlashing == true then
			return true
		end
	elseif reduceFlashingFlag then
		return true
	end
	return false
end

-- ------------------------------------------------------------------ pure math & color helpers
local function clamp01(x: number): number
	if x ~= x then
		return 0
	end
	return math.clamp(x, 0, 1)
end

local function byte(x: number): number
	if x <= 0 then
		return 0
	elseif x >= 255 then
		return 255
	end
	return math.floor(x + 0.5)
end

local function lerp(a: number, b: number, t: number): number
	return a + (b - a) * t
end

local function smoothstep(edge0: number, edge1: number, x: number): number
	local span = edge1 - edge0
	if math.abs(span) < 1e-9 then
		return if x >= edge1 then 1 else 0
	end
	local t = math.clamp((x - edge0) / span, 0, 1)
	return t * t * (3 - 2 * t)
end

local function parseRGB(c: any, dr: number, dg: number, db: number): (number, number, number)
	if c == nil then
		return dr, dg, db
	end
	if typeof(c) == "Color3" then
		local col = c :: Color3
		return byte(col.R * 255), byte(col.G * 255), byte(col.B * 255)
	end
	if type(c) == "string" then
		local hr, hg, hb = string.match(c, "^#?(%x%x)(%x%x)(%x%x)$")
		if hr and hg and hb then
			return tonumber(hr, 16) :: number, tonumber(hg, 16) :: number, tonumber(hb, 16) :: number
		end
	elseif type(c) == "table" then
		local r = tonumber(c[1] or c.r or c.R)
		local g = tonumber(c[2] or c.g or c.G)
		local b = tonumber(c[3] or c.b or c.B)
		if r and g and b then
			if r <= 1 and g <= 1 and b <= 1 and (r > 0 or g > 0 or b > 0) then
				-- treat unit RGB tables like {0.2, 0.8, 1.0} if any fractional component exists
				if r ~= math.floor(r) or g ~= math.floor(g) or b ~= math.floor(b) then
					return byte(r * 255), byte(g * 255), byte(b * 255)
				end
			end
			return byte(r), byte(g), byte(b)
		end
	end
	return dr, dg, db
end

-- deterministic 32-bit xorshift PRNG (pure Luau, never mutates math.random state)
local function makeRng(seed: number): () -> number
	local state = bit32.bxor(math.floor(math.abs(seed or 1)) % 0xFFFFFFFF, 0x9E3779B9)
	if state == 0 then
		state = 0x6D2B79F5
	end
	return function(): number
		state = bit32.bxor(state, bit32.lshift(state, 13))
		state = bit32.bxor(state, bit32.rshift(state, 17))
		state = bit32.bxor(state, bit32.lshift(state, 5))
		return state / 4294967296
	end
end

local function hash2D(ix: number, iy: number, seed: number): number
	local h = bit32.bxor(ix * 374761393, iy * 668265263)
	h = bit32.bxor(h, math.floor(seed) * 1442695041)
	h = bit32.bxor(h, bit32.rshift(h, 13))
	h = (h * 1274126177) % 4294967296
	h = bit32.bxor(h, bit32.rshift(h, 16))
	return h / 4294967296
end

function UiCanvasFx.valueNoise2D(x: number, y: number, seed: number?): number
	local s = seed or 1
	local ix = math.floor(x)
	local iy = math.floor(y)
	local fx = x - ix
	local fy = y - iy
	local u = fx * fx * (3 - 2 * fx)
	local v = fy * fy * (3 - 2 * fy)
	local a = hash2D(ix, iy, s)
	local b = hash2D(ix + 1, iy, s)
	local c = hash2D(ix, iy + 1, s)
	local d = hash2D(ix + 1, iy + 1, s)
	return lerp(lerp(a, b, u), lerp(c, d, u), v)
end

function UiCanvasFx.fbm2D(x: number, y: number, seed: number?, octaves: number?): number
	local s = seed or 1
	local oct = math.clamp(math.floor(octaves or 3), 1, 6)
	local sum = 0
	local amp = 0.5
	local norm = 0
	local freq = 1
	for i = 1, oct do
		sum += UiCanvasFx.valueNoise2D(x * freq, y * freq, s + i * 31) * amp
		norm += amp
		amp *= 0.5
		freq *= 2.03
	end
	return if norm > 0 then sum / norm else 0
end

local function ensureBuffer(buf: buffer?, w: number, h: number): buffer
	local need = w * h * 4
	if buf and buffer.len(buf) >= need then
		return buf
	end
	return buffer.create(need)
end

local function writePixel(buf: buffer, idx: number, r: number, g: number, b: number, a: number)
	buffer.writeu8(buf, idx, byte(r))
	buffer.writeu8(buf, idx + 1, byte(g))
	buffer.writeu8(buf, idx + 2, byte(b))
	buffer.writeu8(buf, idx + 3, byte(a))
end

local function blendPixel(buf: buffer, idx: number, r: number, g: number, b: number, a: number)
	if a <= 0 then
		return
	end
	local sa = math.clamp(a / 255, 0, 1)
	local dr = buffer.readu8(buf, idx)
	local dg = buffer.readu8(buf, idx + 1)
	local db = buffer.readu8(buf, idx + 2)
	local da = buffer.readu8(buf, idx + 3) / 255
	local outA = sa + da * (1 - sa)
	if outA <= 1e-6 then
		writePixel(buf, idx, 0, 0, 0, 0)
		return
	end
	local outR = (r * sa + dr * da * (1 - sa)) / outA
	local outG = (g * sa + dg * da * (1 - sa)) / outA
	local outB = (b * sa + db * da * (1 - sa)) / outA
	writePixel(buf, idx, outR, outG, outB, outA * 255)
end

-- ------------------------------------------------------------------ 1. FLUID SHADER (sloshing meniscus, bubbles, caustics)
function UiCanvasFx.fluidLevel(xNorm: number, t: number, fill: number, slosh: number?): number
	local f = clamp01(fill)
	if f <= 0 then
		return 0
	elseif f >= 1 then
		return 1
	end
	local x = clamp01(xNorm)
	local sl = math.clamp(slosh or 0, -1, 1)
	local edgeDamp = math.min(1, f * 4, (1 - f) * 4)
	-- inertial tilt across vessel width
	local tilt = sl * (x - 0.5) * 0.28 * edgeDamp
	-- dual traveling capillary + gravity waves
	local waveAmp = (0.018 + math.abs(sl) * 0.048) * edgeDamp
	local w1 = math.sin(x * math.pi * 2.4 + t * 3.2) * 0.65
	local w2 = math.sin(x * math.pi * 5.1 - t * 4.9 + 1.35) * 0.35
	-- capillary meniscus curve hugging the left/right glass walls
	local meniscus = 0.015 * (math.exp(-x * 14) + math.exp(-(1 - x) * 14)) * edgeDamp
	return clamp01(f + tilt + (w1 + w2) * waveAmp + meniscus)
end

function UiCanvasFx.writeFluid(
	buf: buffer?,
	w: number,
	h: number,
	t: number,
	fill: number,
	slosh: number?,
	opts: { [string]: any }?
): buffer
	local width = math.max(1, math.floor(w))
	local height = math.max(1, math.floor(h))
	local out = ensureBuffer(buf, width, height)
	local o = opts or {}
	local frozen = shouldFreeze(o)
	local te = if frozen then 0 else t
	local sl = if frozen then 0 else (slosh or 0)
	local f = clamp01(fill)

	local topR, topG, topB = parseRGB(o.color or o.topColor, 46, 224, 212)
	local deepR, deepG, deepB = parseRGB(o.deepColor or o.color2, 10, 86, 128)
	local foamR, foamG, foamB = parseRGB(o.foamColor, 224, 255, 252)
	local maxAlpha = math.clamp(tonumber(o.alpha) or 0.94, 0, 1)

	-- precompute meniscus height for each column
	local surface = table.create(width, 0)
	for x = 0, width - 1 do
		surface[x + 1] = UiCanvasFx.fluidLevel((x + 0.5) / width, te, f, sl)
	end

	-- deterministic rising bubbles
	local bubbleCount = math.clamp(math.floor(tonumber(o.bubbles) or 10), 0, 24)
	local bx = table.create(bubbleCount, 0)
	local by = table.create(bubbleCount, 0)
	local br = table.create(bubbleCount, 0)
	if bubbleCount > 0 and f > 0.02 then
		local rng = makeRng(tonumber(o.seed) or 17)
		for i = 1, bubbleCount do
			local x0 = 0.08 + rng() * 0.84
			local y0 = rng()
			local spd = 0.14 + rng() * 0.24
			local rad = 0.018 + rng() * 0.028
			local sway = math.sin(te * (1.8 + rng() * 1.4) + i * 1.9) * 0.025
			bx[i] = clamp01(x0 + sway)
			by[i] = (y0 + te * spd) % math.max(0.05, f)
			br[i] = rad
		end
	end

	local rimBand = math.max(2.2 / height, 0.024)
	local aspect = width / height
	for y = 0, height - 1 do
		local yFill = 1 - (y + 0.5) / height -- 0 = bottom, 1 = top
		local rowOff = y * width * 4
		for x = 0, width - 1 do
			local idx = rowOff + x * 4
			local surf = surface[x + 1]
			local depth = surf - yFill
			if depth <= -1 / height then
				writePixel(out, idx, 0, 0, 0, 0)
			else
				local xNorm = (x + 0.5) / width
				local cov = math.clamp(depth * height + 0.5, 0, 1)
				local depthRatio = clamp01(depth / math.max(0.08, surf))
				local r = lerp(topR, deepR, depthRatio)
				local g = lerp(topG, deepG, depthRatio)
				local b = lerp(topB, deepB, depthRatio)

				-- caustic shimmer stronger near surface
				local cWave = math.sin(xNorm * 16 + te * 2.4 + math.sin(yFill * 10 - te * 1.8) * 1.3)
				local caustic = math.max(0, cWave) ^ 2 * (1 - depthRatio * 0.65) * 0.24
				r = lerp(r, foamR, caustic)
				g = lerp(g, foamG, caustic)
				b = lerp(b, foamB, caustic)

				-- side glass tube subtle fresnel highlight
				local wall = math.exp(-xNorm * 12) + math.exp(-(1 - xNorm) * 12)
				if wall > 0.02 then
					local rim = math.min(0.32, wall * 0.28)
					r = lerp(r, foamR, rim)
					g = lerp(g, foamG, rim)
					b = lerp(b, foamB, rim)
				end

				-- rising bubbles clipped below surface
				for i = 1, bubbleCount do
					if by[i] < surf - rimBand * 0.5 then
						local dx = (xNorm - bx[i]) * aspect
						local dy = yFill - by[i]
						local dist2 = dx * dx + dy * dy
						local rad = br[i]
						if dist2 < rad * rad then
							local d = math.sqrt(dist2) / rad
							local ring = smoothstep(0.45, 0.92, d) * (1 - smoothstep(0.92, 1.0, d))
							local fillGlow = (1 - d) * 0.22
							local mix = math.min(0.85, ring * 0.72 + fillGlow)
							r = lerp(r, foamR, mix)
							g = lerp(g, foamG, mix)
							b = lerp(b, foamB, mix)
						end
					end
				end

				-- luminous meniscus foam rim
				if depth >= 0 and depth < rimBand then
					local foam = 1 - smoothstep(0, rimBand, depth)
					r = lerp(r, foamR, foam * 0.82)
					g = lerp(g, foamG, foam * 0.82)
					b = lerp(b, foamB, foam * 0.82)
				end

				writePixel(out, idx, r, g, b, cov * maxAlpha * 255)
			end
		end
	end
	return out
end

function UiCanvasFx.renderFluid(
	w: number,
	h: number,
	t: number,
	fill: number,
	slosh: number?,
	opts: { [string]: any }?
): buffer
	return UiCanvasFx.writeFluid(nil, w, h, t, fill, slosh, opts)
end

-- ------------------------------------------------------------------ 2. GLASS CRACK SHADER (radial branching fractures)
function UiCanvasFx.crackSegments(seed: number, severity: number, w: number, h: number): { CrackSegment }
	local sev = clamp01(severity)
	if sev <= 0 then
		return {}
	end
	local width = math.max(1, w)
	local height = math.max(1, h)
	local rng = makeRng(seed)

	-- impact epicenter slightly offset from center
	local cx = width * (0.38 + rng() * 0.24)
	local cy = height * (0.38 + rng() * 0.24)
	local maxReach = math.sqrt(width * width + height * height) * (0.18 + sev * 0.55)
	local rayCount = math.floor(4 + sev * 9 + 0.5)
	local segments: { CrackSegment } = {}

	local function clampPt(px: number, py: number): (number, number)
		return math.clamp(px, 0, width), math.clamp(py, 0, height)
	end

	local rayTips: { { x: number, y: number, ang: number } } = {}
	for r = 1, rayCount do
		local baseAng = ((r - 1) / rayCount) * TWO_PI + (rng() - 0.5) * (TWO_PI / rayCount) * 0.55
		local steps = math.floor(2 + sev * 5 + rng() * 2)
		local rayReach = maxReach * (0.55 + rng() * 0.55)
		local px, py = cx, cy
		local ang = baseAng
		for s = 1, steps do
			local stepLen = (rayReach / steps) * (0.75 + rng() * 0.5)
			ang += (rng() - 0.5) * 0.42
			local nx, ny = clampPt(px + math.cos(ang) * stepLen, py + math.sin(ang) * stepLen)
			local frac = s / steps
			table.insert(segments, {
				x1 = px,
				y1 = py,
				x2 = nx,
				y2 = ny,
				width = lerp(1.9, 0.75, frac) * (0.7 + sev * 0.5),
				depth = 0,
				alpha = lerp(1.0, 0.65, frac),
			})

			-- spawn secondary branching fracture on intermediate joints
			if s >= 1 and s < steps and rng() < (0.28 + sev * 0.52) then
				local side = if rng() < 0.5 then -1 else 1
				local bAng = ang + side * (0.35 + rng() * 0.55)
				local bSteps = math.floor(1 + sev * 2.5)
				local bpx, bpy = nx, ny
				local bLen = stepLen * (0.55 + rng() * 0.45)
				for bs = 1, bSteps do
					bAng += (rng() - 0.5) * 0.45
					local bnx, bny = clampPt(bpx + math.cos(bAng) * bLen, bpy + math.sin(bAng) * bLen)
					table.insert(segments, {
						x1 = bpx,
						y1 = bpy,
						x2 = bnx,
						y2 = bny,
						width = lerp(1.1, 0.55, bs / bSteps),
						depth = 1,
						alpha = lerp(0.85, 0.45, bs / bSteps),
					})
					bpx, bpy = bnx, bny
					bLen *= 0.75
				end
			end

			if s == math.max(1, math.floor(steps * 0.45)) then
				table.insert(rayTips, { x = nx, y = ny, ang = ang })
			end
			px, py = nx, ny
		end
	end

	-- concentric spiderweb stress ring arcs at moderate-to-high severity
	if sev >= 0.35 and #rayTips >= 3 then
		table.sort(rayTips, function(a, b)
			return a.ang < b.ang
		end)
		for i = 1, #rayTips do
			if rng() < (0.35 + sev * 0.5) then
				local a = rayTips[i]
				local b = rayTips[(i % #rayTips) + 1]
				table.insert(segments, {
					x1 = a.x,
					y1 = a.y,
					x2 = b.x,
					y2 = b.y,
					width = 0.85,
					depth = 2,
					alpha = 0.65 * sev,
				})
			end
		end
	end

	return segments
end

local function distPointSegment(px: number, py: number, x1: number, y1: number, x2: number, y2: number): number
	local dx = x2 - x1
	local dy = y2 - y1
	local len2 = dx * dx + dy * dy
	if len2 < 1e-6 then
		local ex = px - x1
		local ey = py - y1
		return math.sqrt(ex * ex + ey * ey)
	end
	local t = math.clamp(((px - x1) * dx + (py - y1) * dy) / len2, 0, 1)
	local cx = x1 + t * dx
	local cy = y1 + t * dy
	local ex = px - cx
	local ey = py - cy
	return math.sqrt(ex * ex + ey * ey)
end

function UiCanvasFx.writeCrack(
	buf: buffer?,
	w: number,
	h: number,
	seed: number,
	severity: number,
	opts: { [string]: any }?
): buffer
	local width = math.max(1, math.floor(w))
	local height = math.max(1, math.floor(h))
	local out = ensureBuffer(buf, width, height)
	buffer.fill(out, 0, 0, width * height * 4)

	local segs = UiCanvasFx.crackSegments(seed, severity, width, height)
	if #segs == 0 then
		return out
	end

	local o = opts or {}
	local rimR, rimG, rimB = parseRGB(o.rimColor or o.color, 232, 248, 255)
	local coreR, coreG, coreB = parseRGB(o.coreColor, 18, 28, 38)

	for _, seg in segs do
		local pad = math.ceil(seg.width + 2.5)
		local minX = math.max(0, math.floor(math.min(seg.x1, seg.x2)) - pad)
		local maxX = math.min(width - 1, math.ceil(math.max(seg.x1, seg.x2)) + pad)
		local minY = math.max(0, math.floor(math.min(seg.y1, seg.y2)) - pad)
		local maxY = math.min(height - 1, math.ceil(math.max(seg.y1, seg.y2)) + pad)

		local dx = seg.x2 - seg.x1
		local dy = seg.y2 - seg.y1
		local invL = 1 / math.max(1e-4, math.sqrt(dx * dx + dy * dy))
		-- perpendicular offset for bright specular glass refraction edge
		local nx = -dy * invL * 1.05
		local ny = dx * invL * 1.05

		for y = minY, maxY do
			local py = y + 0.5
			local rowOff = y * width * 4
			for x = minX, maxX do
				local px = x + 0.5
				local idx = rowOff + x * 4
				-- bright specular highlight offset slightly beside the fracture crease
				local dSpec = distPointSegment(px - nx, py - ny, seg.x1, seg.y1, seg.x2, seg.y2)
				local specCov = 1 - smoothstep(seg.width * 0.35, seg.width + 1.1, dSpec)
				if specCov > 0.01 then
					blendPixel(out, idx, rimR, rimG, rimB, specCov * seg.alpha * 220)
				end
				-- crisp dark refraction core along the fracture line
				local dCore = distPointSegment(px, py, seg.x1, seg.y1, seg.x2, seg.y2)
				local coreCov = 1 - smoothstep(seg.width * 0.25, seg.width * 0.75 + 0.5, dCore)
				if coreCov > 0.01 then
					blendPixel(out, idx, coreR, coreG, coreB, coreCov * seg.alpha * 235)
				end
			end
		end
	end
	return out
end

function UiCanvasFx.renderCrack(w: number, h: number, seed: number, severity: number, opts: { [string]: any }?): buffer
	return UiCanvasFx.writeCrack(nil, w, h, seed, severity, opts)
end

-- ------------------------------------------------------------------ 3. SCOPE SHADER ("radar" | "sonar" | "ecg")
local function ecgSample(phase: number): number
	local p = phase % 1
	-- P-wave, Q-dip, sharp R-spike, S-dip, T-wave around 0.5 baseline
	local pWave = 0.075 * math.exp(-((p - 0.16) / 0.042) ^ 2)
	local qDip = -0.075 * math.exp(-((p - 0.28) / 0.014) ^ 2)
	local rPeak = 0.46 * math.exp(-((p - 0.315) / 0.013) ^ 2)
	local sDip = -0.22 * math.exp(-((p - 0.35) / 0.016) ^ 2)
	local tWave = 0.14 * math.exp(-((p - 0.54) / 0.068) ^ 2)
	return clamp01(0.5 + pWave + qDip + rPeak + sDip + tWave)
end

function UiCanvasFx.scopeWave(mode: string, t: number, samples: number?): { number }
	local n = math.max(4, math.floor(samples or 64))
	local out = table.create(n, 0)
	local m = string.lower(mode or "ecg")

	if m == "radar" then
		-- azimuth intensity around 360 deg with exponential phosphor trail behind the sweep beam
		local sweep = (t * 1.35) % TWO_PI
		for i = 1, n do
			local ang = ((i - 1) / n) * TWO_PI
			local behind = (sweep - ang) % TWO_PI
			local trail = math.exp(-behind * 2.2)
			-- crisp leading beam spike
			local beam = if behind < 0.08 then 1 - behind / 0.08 else 0
			out[i] = clamp01(math.max(trail, beam))
		end
	elseif m == "sonar" then
		-- radial expanding ping rings from r = 0 (center) to r = 1 (perimeter)
		local rings = 2
		for i = 1, n do
			local r = (i - 1) / math.max(1, n - 1)
			local best = 0
			for k = 0, rings - 1 do
				local front = (t * 0.48 + k / rings) % 1
				local d = math.abs(r - front)
				local ring = math.exp(-(d / 0.055) ^ 2) * (1 - front * 0.55)
				if ring > best then
					best = ring
				end
			end
			out[i] = clamp01(best)
		end
	else
		-- "ecg" live cardiac heartbeat waveform scrolling left-to-right
		local scroll = t * 0.85
		for i = 1, n do
			local u = (i - 1) / math.max(1, n - 1)
			out[i] = ecgSample(u * 1.4 - scroll)
		end
	end
	return out
end

function UiCanvasFx.writeScope(
	buf: buffer?,
	w: number,
	h: number,
	mode: string,
	t: number,
	opts: { [string]: any }?
): buffer
	local width = math.max(4, math.floor(w))
	local height = math.max(4, math.floor(h))
	local out = ensureBuffer(buf, width, height)
	local o = opts or {}
	local frozen = shouldFreeze(o)
	local te = if frozen then 0.25 else t
	local m = string.lower(mode or "ecg")

	local phosR, phosG, phosB = parseRGB(o.color, 68, 255, 168)
	local gridR, gridG, gridB = parseRGB(o.gridColor, 20, 90, 62)
	local bgR, bgG, bgB = parseRGB(o.bgColor, 6, 18, 14)
	local bgAlpha = math.clamp(tonumber(o.bgAlpha) or 0.78, 0, 1)

	if m == "radar" or m == "sonar" then
		local cx = width * 0.5
		local cy = height * 0.5
		local rad = math.min(cx, cy) - 1.5
		local invRad = 1 / math.max(1, rad)
		local wave = UiCanvasFx.scopeWave(m, te, 128)
		local nWave = #wave

		-- optional deterministic radar/sonar contacts
		local blips: { { x: number, y: number, ang: number } } = {}
		if type(o.blips) == "table" then
			for _, bp in o.blips do
				if type(bp) == "table" and tonumber(bp.x) and tonumber(bp.y) then
					local bx = tonumber(bp.x) :: number
					local by = tonumber(bp.y) :: number
					table.insert(blips, { x = bx, y = by, ang = math.atan2(by, bx) % TWO_PI })
				end
			end
		else
			local rng = makeRng(tonumber(o.seed) or 41)
			for _ = 1, 4 do
				local a = rng() * TWO_PI
				local d = 0.22 + rng() * 0.62
				table.insert(blips, { x = math.cos(a) * d, y = math.sin(a) * d, ang = a })
			end
		end

		for y = 0, height - 1 do
			local dy = (y + 0.5 - cy) * invRad
			local rowOff = y * width * 4
			for x = 0, width - 1 do
				local dx = (x + 0.5 - cx) * invRad
				local idx = rowOff + x * 4
				local r = math.sqrt(dx * dx + dy * dy)
				if r > 1.02 then
					writePixel(out, idx, 0, 0, 0, 0)
				else
					local edgeCov = 1 - smoothstep(0.96, 1.02, r)
					local cr, cg, cb = bgR, bgG, bgB
					local ca = bgAlpha

					-- concentric range rings + crosshairs
					local ringDist = math.min(math.abs(r - 0.33), math.abs(r - 0.66), math.abs(r - 0.96))
					local crossDist = math.min(math.abs(dx), math.abs(dy))
					local grid = math.max(
						1 - smoothstep(0.012, 0.032, ringDist),
						(1 - smoothstep(0.008, 0.025, crossDist)) * 0.55
					)
					if grid > 0 then
						cr = lerp(cr, gridR, grid * 0.8)
						cg = lerp(cg, gridG, grid * 0.8)
						cb = lerp(cb, gridB, grid * 0.8)
						ca = math.max(ca, grid * 0.85)
					end

					local glow = 0
					if m == "radar" then
						local ang = math.atan2(dy, dx) % TWO_PI
						local wi = (math.floor((ang / TWO_PI) * nWave) % nWave) + 1
						glow = wave[wi] * (0.28 + 0.72 * (1 - r * 0.25))
						if not frozen then
							for _, bp in blips do
								local bdx = dx - bp.x
								local bdy = dy - bp.y
								local bd = math.sqrt(bdx * bdx + bdy * bdy)
								if bd < 0.085 then
									local bi = (math.floor((bp.ang / TWO_PI) * nWave) % nWave) + 1
									local ping = (1 - smoothstep(0.02, 0.085, bd)) * (0.25 + 0.75 * wave[bi])
									if ping > glow then
										glow = ping
									end
								end
							end
						end
					else
						local wi = math.clamp(math.floor(r * (nWave - 1)) + 1, 1, nWave)
						glow = wave[wi]
						for _, bp in blips do
							local bdx = dx - bp.x
							local bdy = dy - bp.y
							local bd = math.sqrt(bdx * bdx + bdy * bdy)
							if bd < 0.075 then
								local br = math.sqrt(bp.x * bp.x + bp.y * bp.y)
								local bi = math.clamp(math.floor(br * (nWave - 1)) + 1, 1, nWave)
								local echo = (1 - smoothstep(0.02, 0.075, bd)) * (0.2 + 0.8 * wave[bi])
								if echo > glow then
									glow = echo
								end
							end
						end
					end

					if glow > 0.01 then
						local gMix = math.min(1, glow)
						cr = lerp(cr, phosR, gMix)
						cg = lerp(cg, phosG, gMix)
						cb = lerp(cb, phosB, gMix)
						ca = math.max(ca, gMix * 0.95)
					end
					writePixel(out, idx, cr, cg, cb, ca * edgeCov * 255)
				end
			end
		end
	else
		-- "ecg" oscilloscope trace
		local wave = UiCanvasFx.scopeWave("ecg", te, width)
		local headX = if frozen then width - 1 else math.floor(((te * 0.65) % 1) * width)
		for y = 0, height - 1 do
			local yNorm = 1 - (y + 0.5) / height
			local rowOff = y * width * 4
			local hGrid = if (y % math.max(4, math.floor(height / 4))) == 0 then 0.35 else 0
			for x = 0, width - 1 do
				local idx = rowOff + x * 4
				local vGrid = if (x % math.max(6, math.floor(width / 6))) == 0 then 0.35 else 0
				local grid = math.max(hGrid, vGrid)
				local cr = lerp(bgR, gridR, grid)
				local cg = lerp(bgG, gridG, grid)
				local cb = lerp(bgB, gridB, grid)
				local ca = bgAlpha

				local wv = wave[x + 1]
				local prev = wave[math.max(1, x)]
				local lo = math.min(wv, prev)
				local hi = math.max(wv, prev)
				local d = if yNorm < lo then lo - yNorm elseif yNorm > hi then yNorm - hi else 0
				local trace = 1 - smoothstep(0.8 / height, 2.4 / height, d)
				local halo = (1 - smoothstep(0, 6.0 / height, d)) * 0.35

				-- phosphor fade behind scan head when live
				local persist = 1
				if not frozen then
					local behind = ((headX - x) % width) / width
					persist = 0.25 + 0.75 * math.exp(-behind * 2.2)
				end

				local glow = math.min(1, (trace + halo) * persist)
				-- bright leading dot on live ECG
				if not frozen and math.abs(x - headX) <= 1 then
					local dd = math.abs(yNorm - wv) * height
					if dd < 2.2 then
						glow = math.max(glow, 1 - dd / 2.2)
					end
				end

				if glow > 0.01 then
					cr = lerp(cr, phosR, glow)
					cg = lerp(cg, phosG, glow)
					cb = lerp(cb, phosB, glow)
					ca = math.max(ca, glow)
				end
				writePixel(out, idx, cr, cg, cb, ca * 255)
			end
		end
	end
	return out
end

function UiCanvasFx.renderScope(w: number, h: number, mode: string, t: number, opts: { [string]: any }?): buffer
	return UiCanvasFx.writeScope(nil, w, h, mode, t, opts)
end

-- ------------------------------------------------------------------ 4. DISSOLVE SHADER (burn / ink-bleed reveal)
-- Contract:
--   progress = 0 -> intact (alpha = 1, edgeGlow = 0)
--   progress = 1 -> fully dissolved (alpha = 0, edgeGlow = 0)
--   0 < progress < 1 -> smoothstep threshold at `noise ~= progress` + hot glowing edge band of width `edgeWidth`.
function UiCanvasFx.dissolveAlpha(noise: number, progress: number, edgeWidth: number?): (number, number)
	local p = clamp01(progress)
	local n = clamp01(noise)
	local ew = math.clamp(edgeWidth or 0.08, 0.005, 0.5)
	if p <= 0 then
		return 1, 0
	elseif p >= 1 then
		return 0, 0
	end
	-- remap threshold across [-ew*0.5, 1 + ew*0.5] so endpoints settle cleanly
	local thresh = p * (1 + ew) - ew * 0.5
	local half = ew * 0.5
	local alpha = smoothstep(thresh - half, thresh + half, n)
	local dist = math.abs(n - thresh)
	local edge = (1 - smoothstep(0, ew, dist)) * (1 - smoothstep(0.92, 1.0, p)) * smoothstep(0.0, 0.04, p)
	return clamp01(alpha), clamp01(edge)
end

function UiCanvasFx.writeDissolve(
	buf: buffer?,
	w: number,
	h: number,
	progress: number,
	opts: { [string]: any }?
): buffer
	local width = math.max(1, math.floor(w))
	local height = math.max(1, math.floor(h))
	local out = ensureBuffer(buf, width, height)
	local o = opts or {}
	local frozen = shouldFreeze(o)
	local p = clamp01(progress)
	if frozen then
		p = if p >= 0.5 then 1 else 0
	end
	local ew = math.clamp(tonumber(o.edgeWidth) or 0.09, 0.005, 0.5)
	local scale = math.max(1, tonumber(o.scale) or 5)
	local seed = tonumber(o.seed) or 13
	local baseR, baseG, baseB = parseRGB(o.baseColor or o.color, 26, 22, 30)
	local edgeR, edgeG, edgeB = parseRGB(o.edgeColor, 255, 142, 42)
	local hotR, hotG, hotB = parseRGB(o.hotColor, 255, 244, 196)

	for y = 0, height - 1 do
		local ny = (y + 0.5) / height * scale
		local rowOff = y * width * 4
		for x = 0, width - 1 do
			local nx = (x + 0.5) / width * scale
			local idx = rowOff + x * 4
			local n = UiCanvasFx.fbm2D(nx, ny, seed, 3)
			local alpha, edge = UiCanvasFx.dissolveAlpha(n, p, ew)
			if alpha <= 0.002 and edge <= 0.002 then
				writePixel(out, idx, 0, 0, 0, 0)
			else
				local hot = edge * edge
				local r = lerp(lerp(baseR, edgeR, edge), hotR, hot * 0.7)
				local g = lerp(lerp(baseG, edgeG, edge), hotG, hot * 0.7)
				local b = lerp(lerp(baseB, edgeB, edge), hotB, hot * 0.7)
				local outA = math.max(alpha, edge * 0.9)
				writePixel(out, idx, r, g, b, outA * 255)
			end
		end
	end
	return out
end

function UiCanvasFx.renderDissolve(w: number, h: number, progress: number, opts: { [string]: any }?): buffer
	return UiCanvasFx.writeDissolve(nil, w, h, progress, opts)
end

-- ------------------------------------------------------------------ Roblox EditableImage runtime drivers
local function createProceduralImage(img: any, w: number, h: number): (any?, (() -> ())?)
	if not img then
		return nil, nil
	end
	local assetService = getService("AssetService")
	if not assetService then
		return nil, nil
	end
	local okCreate, editable = pcall(function()
		return assetService:CreateEditableImage({ Size = Vector2.new(w, h) })
	end)
	if not okCreate or not editable then
		return nil, nil
	end
	local okBind = pcall(function()
		local contentGlobal = Content :: any
		if contentGlobal and type(contentGlobal.fromObject) == "function" then
			img.ImageContent = contentGlobal.fromObject(editable)
		end
	end)
	if not okBind then
		pcall(function()
			editable:Destroy()
		end)
		return nil, nil
	end
	local alive = true
	local function cleanup()
		if not alive then
			return
		end
		alive = false
		pcall(function()
			editable:Destroy()
		end)
	end
	return editable, cleanup
end

local function flushBuffer(editable: any, w: number, h: number, buf: buffer)
	if not editable then
		return
	end
	pcall(function()
		editable:WritePixelsBuffer(Vector2.zero, Vector2.new(w, h), buf)
	end)
end

local function makeCallableHandle<T>(tbl: T, stopFn: () -> ()): T
	return setmetatable(tbl :: any, {
		__call = function()
			stopFn()
		end,
	}) :: any
end

local activeDrivers: { [any]: () -> () } = setmetatable({}, { __mode = "k" }) :: any

local function registerDriver(img: any, stopFn: () -> ())
	if img and activeDrivers[img] then
		pcall(activeDrivers[img])
	end
	if img then
		activeDrivers[img] = stopFn
	end
end

function UiCanvasFx.fluid(img: any, opts: { [string]: any }?): FluidHandle
	local o = opts or {}
	local w = math.clamp(math.floor(tonumber(o.width) or 96), 16, 256)
	local h = math.clamp(math.floor(tonumber(o.height) or 96), 16, 256)
	local fps = math.clamp(tonumber(o.fps) or 30, 5, 60)
	local minDt = 1 / fps

	local targetFill = clamp01(tonumber(o.fill) or 0.65)
	local curFill = targetFill
	local sloshPos = 0
	local sloshVel = 0
	local elapsed = 0
	local accum = 0
	local stopped = false
	local buf = buffer.create(w * h * 4)

	local editable, destroyEditable = createProceduralImage(img, w, h)
	local conn: any = nil
	local destroyConn: any = nil

	local function drawNow()
		if not editable or stopped then
			return
		end
		UiCanvasFx.writeFluid(buf, w, h, elapsed, curFill, sloshPos, o)
		flushBuffer(editable, w, h, buf)
	end

	local function stop()
		if stopped then
			return
		end
		stopped = true
		if conn then
			pcall(function()
				conn:Disconnect()
			end)
			conn = nil
		end
		if destroyConn then
			pcall(function()
				destroyConn:Disconnect()
			end)
			destroyConn = nil
		end
		if destroyEditable then
			destroyEditable()
		end
		if img and activeDrivers[img] == stop then
			activeDrivers[img] = nil
		end
	end

	registerDriver(img, stop)
	drawNow()

	local runService = getService("RunService")
	if editable and runService then
		if img and img.Destroying then
			pcall(function()
				destroyConn = img.Destroying:Once(stop)
			end)
		end
		if not shouldFreeze(o) then
			conn = runService.Heartbeat:Connect(function(dt: number)
				if stopped or not img or not img.Parent then
					stop()
					return
				end
				local hdt = math.min(dt, 1 / 20)
				elapsed += hdt
				-- spring-damped slosh inertia
				local omega = 7.5
				local damp = 0.28
				local acc = -omega * omega * sloshPos - 2 * damp * omega * sloshVel
				sloshVel += acc * hdt
				sloshPos = math.clamp(sloshPos + sloshVel * hdt, -1, 1)
				curFill += (targetFill - curFill) * math.min(1, hdt * 8)

				accum += hdt
				if accum >= minDt then
					accum = 0
					drawNow()
				end
			end)
		end
	end

	return makeCallableHandle({
		setFill = function(v: number)
			local nv = clamp01(v)
			local delta = nv - targetFill
			targetFill = nv
			if shouldFreeze(o) then
				curFill = nv
				drawNow()
			else
				sloshVel = math.clamp(sloshVel + delta * 9.5, -8, 8)
			end
		end,
		impulse = function(dv: number)
			if not shouldFreeze(o) and type(dv) == "number" then
				sloshVel = math.clamp(sloshVel + dv * 6.0, -8, 8)
			end
		end,
		stop = stop,
		destroy = stop,
	}, stop)
end

function UiCanvasFx.crack(img: any, seed: number?, severity: number?, opts: { [string]: any }?): CrackHandle
	local o = opts or {}
	local w = math.clamp(math.floor(tonumber(o.width) or 128), 16, 256)
	local h = math.clamp(math.floor(tonumber(o.height) or 128), 16, 256)
	local s = tonumber(seed) or 7
	local sev = clamp01(tonumber(severity) or 0.5)
	local stopped = false
	local buf = buffer.create(w * h * 4)

	local editable, destroyEditable = createProceduralImage(img, w, h)
	local destroyConn: any = nil

	local function drawNow()
		if not editable or stopped then
			return
		end
		UiCanvasFx.writeCrack(buf, w, h, s, sev, o)
		flushBuffer(editable, w, h, buf)
	end

	local function stop()
		if stopped then
			return
		end
		stopped = true
		if destroyConn then
			pcall(function()
				destroyConn:Disconnect()
			end)
			destroyConn = nil
		end
		if destroyEditable then
			destroyEditable()
		end
		if img and activeDrivers[img] == stop then
			activeDrivers[img] = nil
		end
	end

	registerDriver(img, stop)
	if editable and img and img.Destroying then
		pcall(function()
			destroyConn = img.Destroying:Once(stop)
		end)
	end
	drawNow()

	return makeCallableHandle({
		setSeverity = function(newSev: number)
			sev = clamp01(newSev)
			drawNow()
		end,
		stop = stop,
		destroy = stop,
	}, stop)
end

function UiCanvasFx.scope(img: any, mode: string?, opts: { [string]: any }?): ScopeHandle
	local o = table.clone(opts or {})
	local w = math.clamp(math.floor(tonumber(o.width) or 128), 16, 256)
	local h = math.clamp(math.floor(tonumber(o.height) or 128), 16, 256)
	local fps = math.clamp(tonumber(o.fps) or 30, 5, 60)
	local minDt = 1 / fps
	local curMode = mode or "radar"
	local elapsed = 0
	local accum = 0
	local stopped = false
	local buf = buffer.create(w * h * 4)

	local editable, destroyEditable = createProceduralImage(img, w, h)
	local conn: any = nil
	local destroyConn: any = nil

	local function drawNow()
		if not editable or stopped then
			return
		end
		UiCanvasFx.writeScope(buf, w, h, curMode, elapsed, o)
		flushBuffer(editable, w, h, buf)
	end

	local function stop()
		if stopped then
			return
		end
		stopped = true
		if conn then
			pcall(function()
				conn:Disconnect()
			end)
			conn = nil
		end
		if destroyConn then
			pcall(function()
				destroyConn:Disconnect()
			end)
			destroyConn = nil
		end
		if destroyEditable then
			destroyEditable()
		end
		if img and activeDrivers[img] == stop then
			activeDrivers[img] = nil
		end
	end

	registerDriver(img, stop)
	drawNow()

	local runService = getService("RunService")
	if editable and runService then
		if img and img.Destroying then
			pcall(function()
				destroyConn = img.Destroying:Once(stop)
			end)
		end
		if not shouldFreeze(o) then
			conn = runService.Heartbeat:Connect(function(dt: number)
				if stopped or not img or not img.Parent then
					stop()
					return
				end
				local hdt = math.min(dt, 1 / 20)
				elapsed += hdt
				accum += hdt
				if accum >= minDt then
					accum = 0
					drawNow()
				end
			end)
		end
	end

	return makeCallableHandle({
		setMode = function(newMode: string)
			curMode = newMode
			drawNow()
		end,
		setData = function(data: any)
			if type(data) == "table" then
				o.blips = data.blips or data
			end
			drawNow()
		end,
		stop = stop,
		destroy = stop,
	}, stop)
end

function UiCanvasFx.dissolve(img: any, opts: { [string]: any }?): DissolveHandle
	local o = opts or {}
	local w = math.clamp(math.floor(tonumber(o.width) or 96), 16, 256)
	local h = math.clamp(math.floor(tonumber(o.height) or 96), 16, 256)
	local fps = math.clamp(tonumber(o.fps) or 30, 5, 60)
	local minDt = 1 / fps
	local reveal = o.reveal == true
	local duration = tonumber(o.duration)
	local progress = if o.progress ~= nil then clamp01(tonumber(o.progress) or 0) else (if reveal then 1 else 0)
	local stopped = false
	local buf = buffer.create(w * h * 4)

	local editable, destroyEditable = createProceduralImage(img, w, h)
	local conn: any = nil
	local destroyConn: any = nil

	local function drawNow()
		if not editable or stopped then
			return
		end
		UiCanvasFx.writeDissolve(buf, w, h, progress, o)
		flushBuffer(editable, w, h, buf)
	end

	local function stop()
		if stopped then
			return
		end
		stopped = true
		if conn then
			pcall(function()
				conn:Disconnect()
			end)
			conn = nil
		end
		if destroyConn then
			pcall(function()
				destroyConn:Disconnect()
			end)
			destroyConn = nil
		end
		if destroyEditable then
			destroyEditable()
		end
		if img and activeDrivers[img] == stop then
			activeDrivers[img] = nil
		end
	end

	registerDriver(img, stop)
	if editable and img and img.Destroying then
		pcall(function()
			destroyConn = img.Destroying:Once(stop)
		end)
	end

	if duration and duration > 0 then
		if shouldFreeze(o) then
			progress = if reveal then 0 else 1
			drawNow()
			if type(o.onDone) == "function" then
				pcall(o.onDone)
			end
		else
			drawNow()
			local runService = getService("RunService")
			if editable and runService then
				local elapsed = 0
				local accum = 0
				conn = runService.Heartbeat:Connect(function(dt: number)
					if stopped or not img or not img.Parent then
						stop()
						return
					end
					elapsed += math.min(dt, 1 / 20)
					local k = clamp01(elapsed / duration)
					progress = if reveal then (1 - k) else k
					accum += dt
					if accum >= minDt or k >= 1 then
						accum = 0
						drawNow()
					end
					if k >= 1 then
						if conn then
							pcall(function()
								conn:Disconnect()
							end)
							conn = nil
						end
						if type(o.onDone) == "function" then
							pcall(o.onDone)
						end
					end
				end)
			end
		end
	else
		drawNow()
	end

	return makeCallableHandle({
		setProgress = function(p: number)
			progress = clamp01(p)
			drawNow()
		end,
		stop = stop,
		destroy = stop,
	}, stop)
end

return UiCanvasFx
