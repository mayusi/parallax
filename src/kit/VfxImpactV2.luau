-- VfxImpactV2 (ReplicatedStorage.kit.VfxImpactV2) — AAA anime impact choreography coordinator.
-- Provides:
--   1. PostStack: single-coordinator ref-counted priority stack for ColorCorrection / Bloom / Exposure
--      so simultaneous impacts never stack or blow out the screen and always restore baseline cleanly.
--   2. projectSpeedLines: hit-point-projected radial speed lines anchored to world strike coordinates.
--   3. triggerFlash: 1-2 frame negative-flash / ink-silhouette inversion (hard-capped <= 2 frames).
--   4. spawnDistortion: Glass-material shockwave refraction dome/ring via VfxShells (static MeshPart).
local VfxShells = require("./VfxShells")

local VfxImpactV2 = {}

VfxImpactV2.MAX_FLASH_FRAMES = 2
VfxImpactV2.IMPACT_MODES = {
	flash = true,
	invert = true,
	bw_ink = true,
	slash_split = true,
}

-- ---------------------------------------------------------------- 1. Single-coordinator PostStack
export type PostStack = {
	push: (self: PostStack, token: any, priority: number, values: { [string]: any }) -> (),
	pop: (self: PostStack, token: any) -> (),
	holders: (self: PostStack) -> number,
	hasKey: (self: PostStack, key: string) -> boolean,
	baseOf: (self: PostStack, key: string) -> any,
	current: (self: PostStack) -> { [string]: any },
}

local POST_KEYS = {
	"contrast",
	"saturation",
	"brightness",
	"tintColor",
	"bloomIntensity",
	"bloomThreshold",
	"bloomSize",
	"exposure",
}

function VfxImpactV2.newPostStack(readKey: (key: string) -> any, writeKey: (key: string, value: any) -> ()): PostStack
	local base: { [string]: any } = {}
	local entries: { { token: any, priority: number, seq: number, values: { [string]: any } } } = {}
	local seq = 0

	local function applyAll()
		local merged: { [string]: any } = {}
		-- Sort ascending by priority, then seq, so highest priority/latest wins per key
		table.sort(entries, function(a, b)
			if a.priority ~= b.priority then
				return a.priority < b.priority
			end
			return a.seq < b.seq
		end)
		for _, k in POST_KEYS do
			if base[k] ~= nil then
				merged[k] = base[k]
			end
		end
		for _, entry in entries do
			for k, v in entry.values do
				merged[k] = v
			end
		end
		for k, v in merged do
			writeKey(k, v)
		end
		return merged
	end

	local stack: any = {}

	function stack:push(token: any, priority: number, values: { [string]: any })
		seq += 1
		for k in values do
			if base[k] == nil then
				base[k] = readKey(k)
			end
		end
		for _, entry in entries do
			if entry.token == token then
				entry.priority = priority
				entry.seq = seq
				entry.values = values
				applyAll()
				return
			end
		end
		table.insert(entries, { token = token, priority = priority, seq = seq, values = values })
		applyAll()
	end

	function stack:pop(token: any)
		for i = #entries, 1, -1 do
			if entries[i].token == token then
				table.remove(entries, i)
			end
		end
		if #entries == 0 then
			for k, v in base do
				writeKey(k, v)
			end
			table.clear(base)
		else
			applyAll()
		end
	end

	function stack:holders(): number
		return #entries
	end

	function stack:hasKey(key: string): boolean
		for _, entry in entries do
			if entry.values[key] ~= nil then
				return true
			end
		end
		return false
	end

	function stack:baseOf(key: string): any
		if base[key] ~= nil then
			return base[key]
		end
		return readKey(key)
	end

	function stack:current(): { [string]: any }
		return applyAll()
	end

	return stack :: PostStack
end

-- ---------------------------------------------------------------- 2. Hit-point-projected radial speed lines
local function vecXYZ(v: any): (number, number, number)
	if type(v) == "table" then
		return v.X or v[1] or 0, v.Y or v[2] or 0, v.Z or v[3] or 0
	end
	return v.X, v.Y, v.Z
end

function VfxImpactV2.projectHitPoint(
	hitPoint: any,
	camPos: any,
	camLook: any,
	fovDeg: number?,
	aspect: number?
): (number, number, boolean)
	local hx, hy, hz = vecXYZ(hitPoint)
	local cx, cy, cz = vecXYZ(camPos)
	local lx, ly, lz = vecXYZ(camLook)

	local fx, fy, fz = lx - cx, ly - cy, lz - cz
	local fm = math.sqrt(fx * fx + fy * fy + fz * fz)
	if fm < 1e-6 then
		return 0.5, 0.5, false
	end
	fx, fy, fz = fx / fm, fy / fm, fz / fm

	-- right = normalize(fwd x up(0,1,0))
	local rx, ry, rz = -fz, 0, fx
	local rm = math.sqrt(rx * rx + rz * rz)
	if rm < 1e-5 then
		rx, ry, rz = 1, 0, 0
	else
		rx, rz = rx / rm, rz / rm
	end
	-- up = right x fwd
	local ux = ry * fz - rz * fy
	local uy = rz * fx - rx * fz
	local uz = rx * fy - ry * fx

	local dx, dy, dz = hx - cx, hy - cy, hz - cz
	local z = dx * fx + dy * fy + dz * fz
	if z <= 1e-3 then
		return 0.5, 0.5, false
	end
	local x = dx * rx + dy * ry + dz * rz
	local y = dx * ux + dy * uy + dz * uz

	local tanY = math.tan(math.rad(math.clamp(fovDeg or 70, 10, 160)) * 0.5)
	local tanX = tanY * math.max(0.25, aspect or (16 / 9))
	local ndcX = x / (z * tanX)
	local ndcY = y / (z * tanY)
	local u = math.clamp(0.5 + 0.5 * ndcX, 0, 1)
	local v = math.clamp(0.5 - 0.5 * ndcY, 0, 1)
	return u, v, math.abs(ndcX) <= 1.2 and math.abs(ndcY) <= 1.2
end

function VfxImpactV2.projectSpeedLines(hitPoint: any, cameraOrSpec: any, opts: any?)
	local cfg = opts or {}
	local u, v, visible = 0.5, 0.5, true
	if type(cameraOrSpec) == "table" and type(cameraOrSpec.project) == "function" then
		u, v, visible = cameraOrSpec.project(hitPoint)
	elseif type(cameraOrSpec) == "table" and cameraOrSpec.pos and cameraOrSpec.look then
		u, v, visible = VfxImpactV2.projectHitPoint(
			hitPoint,
			cameraOrSpec.pos,
			cameraOrSpec.look,
			cameraOrSpec.fov,
			cameraOrSpec.aspect
		)
	elseif typeof ~= nil and typeof(cameraOrSpec) == "Instance" and cameraOrSpec:IsA("Camera") then
		local vp = cameraOrSpec.ViewportSize
		local pos3, inFront = cameraOrSpec:WorldToViewportPoint(hitPoint)
		if vp.X > 0 and vp.Y > 0 then
			u = math.clamp(pos3.X / vp.X, 0, 1)
			v = math.clamp(pos3.Y / vp.Y, 0, 1)
		end
		visible = inFront
	end

	local count = math.max(6, math.floor(cfg.rayCount or 20))
	local innerR = cfg.innerRadius or 0.1
	local outerR = cfg.outerStretch or 0.85
	local rays = {}
	for i = 1, count do
		local ang = ((i - 1) / count) * math.pi * 2
		table.insert(rays, {
			angle = ang,
			inner = innerR,
			outer = outerR * (0.85 + 0.3 * ((i % 3) / 2)),
			thickness = if i % 2 == 0 then 0.006 else 0.0035,
		})
	end
	return {
		originU = u,
		originV = v,
		visible = visible,
		rays = rays,
		holdFrames = math.clamp(math.floor(cfg.holdFrames or 2), 1, 3),
	}
end

-- ---------------------------------------------------------------- 3. 1-2f Negative-Flash / B&W Ink / Flash / Slash-Split Impact Modes
local function makeColor(r: number, g: number, b: number): any
	if typeof ~= nil and Color3 ~= nil then
		return Color3.new(r, g, b)
	end
	return { r, g, b }
end

local function spawnSlashSplitOverlay(tintColor: any): Instance?
	if typeof == nil or game == nil or Instance == nil then
		return nil
	end
	local ok, gui = pcall(function(): Instance?
		local runService = game:GetService("RunService")
		local players = game:GetService("Players")
		local lp = if runService:IsClient() then players.LocalPlayer else nil
		local parent: Instance? = if lp then lp:FindFirstChildOfClass("PlayerGui") else game:GetService("StarterGui")
		if not parent then
			return nil
		end
		local sg = Instance.new("ScreenGui")
		sg.Name = "KitVfxSlashSplit"
		sg.IgnoreGuiInset = true
		sg.DisplayOrder = 1001
		sg.ResetOnSpawn = false
		local bar = Instance.new("Frame")
		bar.Name = "CutSeam"
		bar.AnchorPoint = Vector2.new(0.5, 0.5)
		bar.Position = UDim2.fromScale(0.5, 0.5)
		bar.Size = UDim2.fromScale(1.6, 0.012)
		bar.Rotation = -33
		bar.BorderSizePixel = 0
		bar.BackgroundColor3 = if typeof(tintColor) == "Color3" then tintColor else Color3.new(1, 1, 1)
		bar.Parent = sg
		sg.Parent = parent
		return sg
	end)
	return if ok then gui else nil
end

function VfxImpactV2.triggerFlash(
	stack: PostStack,
	opts: { mode: string?, frames: number?, priority: number?, tintColor: any? }?
)
	local cfg = opts or {}
	local frames = math.clamp(math.floor(cfg.frames or 1), 1, VfxImpactV2.MAX_FLASH_FRAMES)
	local mode = cfg.mode or "invert"
	local priority = cfg.priority or 100
	local token = {}
	local active = true

	local grade: { [string]: any }
	local overlay: Instance? = nil
	if mode == "bw_ink" or mode == "ink_silhouette" then
		-- Anime monochrome high-contrast ink silhouette: pure desaturation + crisp contrast snap
		grade = {
			contrast = 1.4,
			saturation = -1.0,
			brightness = 0.05,
			exposure = -0.25,
			bloomIntensity = 0.35,
			tintColor = cfg.tintColor or makeColor(1, 1, 1),
		}
	elseif mode == "slash_split" then
		-- 1-2f anime screen-bisecting cut: stark high-contrast pop + diagonal cut-seam bar on live clients
		local tint = cfg.tintColor or makeColor(1, 1, 1)
		grade = {
			contrast = 1.55,
			saturation = -0.65,
			brightness = 0.2,
			exposure = 0.35,
			bloomIntensity = 1.0,
			tintColor = tint,
		}
		overlay = spawnSlashSplitOverlay(tint)
	elseif mode == "flash" then
		-- Crisp white/tinted exposure & brightness pop (capped <= 2 frames)
		grade = {
			contrast = 0.25,
			saturation = -0.15,
			brightness = 0.65,
			exposure = 0.45,
			bloomIntensity = 1.1,
			tintColor = cfg.tintColor or makeColor(1, 1, 1),
		}
	else
		-- Anime negative-flash inversion: negative contrast + desaturated stark tint
		grade = {
			contrast = -1.8,
			saturation = -0.35,
			brightness = 0.08,
			exposure = 0.1,
			bloomIntensity = 0.75,
			tintColor = cfg.tintColor or makeColor(0.96, 0.97, 1),
		}
	end

	local function cleanupOverlay()
		if overlay then
			local g = overlay
			overlay = nil
			pcall(function()
				g:Destroy()
			end)
		end
	end

	stack:push(token, priority, grade)
	local elapsedFrames = 0
	return {
		frames = frames,
		mode = mode,
		isActive = function(): boolean
			return active
		end,
		step = function(): boolean
			if not active then
				return false
			end
			elapsedFrames += 1
			if elapsedFrames >= frames then
				active = false
				cleanupOverlay()
				stack:pop(token)
			end
			return active
		end,
		cancel = function()
			if active then
				active = false
				cleanupOverlay()
				stack:pop(token)
			end
		end,
	}
end

-- ---------------------------------------------------------------- 4. Glass Refraction Distortion Dome / Ring
function VfxImpactV2.spawnDistortion(opts: {
	shape: string?,
	transparency: number?,
	reflectance: number?,
	scaleStart: number?,
	scaleEnd: number?,
	life: number?,
	factory: ((shellName: string) -> any)?,
}?)
	local cfg = opts or {}
	local shellName = cfg.shape or "shockwave_ring"
	local built: any = nil
	local why: string? = nil

	if type(cfg.factory) == "function" then
		built = cfg.factory(shellName)
	else
		built, why = VfxShells.acquire(shellName)
	end
	if not built then
		return nil, why or `distortion shell "{shellName}" unavailable`
	end

	local part = built.part
	pcall(function()
		if Enum ~= nil and Enum.Material ~= nil then
			part.Material = Enum.Material.Glass
		else
			part.Material = "Glass"
		end
		part.Transparency = cfg.transparency or 0.92
		part.Reflectance = cfg.reflectance or 0.15
	end)

	local s0 = cfg.scaleStart or 0.8
	local s1 = cfg.scaleEnd or 8.5
	local life = math.max(0.05, cfg.life or 0.25)
	local alive = true

	return {
		part = part,
		shell = shellName,
		update = function(age: number): boolean
			if not alive then
				return false
			end
			local u = math.clamp(age / life, 0, 1)
			local ease = 1 - (1 - u) ^ 3
			local s = s0 + (s1 - s0) * ease
			local tr = (cfg.transparency or 0.92) + (1 - (cfg.transparency or 0.92)) * (u ^ 2)
			pcall(function()
				part.Transparency = tr
				if type(part.Size) == "table" then
					part.Size = { X = s, Y = s, Z = s }
				elseif Vector3 ~= nil then
					part.Size = built.native * s
				end
			end)
			if u >= 1 then
				alive = false
				built.destroy()
			end
			return alive
		end,
		destroy = function()
			if alive then
				alive = false
				built.destroy()
			end
		end,
	},
		nil
end

return VfxImpactV2
