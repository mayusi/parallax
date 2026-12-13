-- StageImpact (ReplicatedStorage.kit.vfx.StageImpact) — impact frame GUI/plate/grading helpers and world-layer
-- Lighting/Atmosphere/SunRays/DOF calculators (mood pushes & Highlight creation stay in VfxStage.luau).
local Lighting = game:GetService("Lighting")
local Players = game:GetService("Players")
local Workspace = game:GetService("Workspace")

local StageHelpers = require("./StageHelpers")
local VfxStageMath = require("../VfxStageMath")

local StageImpact = {}

local numAt = VfxStageMath.numAt
local rgb = StageHelpers.rgb
local colorAt = StageHelpers.colorAt
local textureId = StageHelpers.textureId

local function resolveNamedColor(v: any, palette: any, fallback: Color3): Color3
	if v == "white" then
		return Color3.new(1, 1, 1)
	elseif v == "black" then
		return Color3.new(0, 0, 0)
	elseif v ~= nil then
		return rgb(v, palette)
	end
	return fallback
end

function StageImpact.createPlateGui(el: any, textures: any, isClient: boolean): ScreenGui
	local gui = Instance.new("ScreenGui")
	gui.Name = "KitVfxPlate"
	gui.IgnoreGuiInset = true
	gui.DisplayOrder = 1000
	gui.ResetOnSpawn = false
	gui.Enabled = false
	local img = Instance.new("ImageLabel")
	img.Size = UDim2.fromScale(1, 1)
	img.BackgroundTransparency = 1
	img.ScaleType = Enum.ScaleType.Crop
	img.Image = textureId(textures, el.image)
	img.ImageTransparency = el.imageTransparency or 0
	img.Parent = gui
	local player = if isClient then Players.LocalPlayer else nil
	gui.Parent = if player then player:WaitForChild("PlayerGui") else game:GetService("StarterGui")
	return gui
end

function StageImpact.resolveFrameColors(el: any, palette: any): (Color3, Color3)
	local paper = resolveNamedColor(el.paper, palette, Color3.new(1, 1, 1))
	local light = paper.R * 0.3 + paper.G * 0.59 + paper.B * 0.11 > 0.5
	local ink = resolveNamedColor(el.ink, palette, if light then Color3.new(0, 0, 0) else Color3.new(1, 1, 1))
	return paper, ink
end

function StageImpact.collectFrameModels(anchors: any, isClient: boolean): { Model }
	local models: { Model } = {}
	for _, a in anchors do
		local m = (a :: Instance):FindFirstAncestorOfClass("Model")
		if m and not table.find(models, m) then
			table.insert(models, m)
		end
	end
	if isClient then
		local lp = Players.LocalPlayer
		local ch = if lp then lp.Character else nil
		if ch and not table.find(models, ch) then
			table.insert(models, ch)
		end
	end
	return models
end

function StageImpact.createFrameGui(
	el: any,
	textures: any,
	palette: any,
	ink: Color3,
	isClient: boolean
): (ScreenGui, ImageLabel?)
	local gui = Instance.new("ScreenGui")
	gui.Name = "KitVfxFrame"
	gui.IgnoreGuiInset = true
	gui.DisplayOrder = 999
	gui.ResetOnSpawn = false
	gui.Enabled = false
	local lines: ImageLabel? = nil
	if el.lines ~= "none" then
		local img = Instance.new("ImageLabel")
		img.BackgroundTransparency = 1
		img.AnchorPoint = Vector2.new(0.5, 0.5)
		img.ScaleType = Enum.ScaleType.Stretch
		local linesKey = el.lines
		if
			linesKey == nil
			or linesKey == "fine"
			or linesKey == "bold"
			or linesKey == "both"
			or linesKey == "perspective"
			or linesKey == "cut"
		then
			linesKey = "speed_lines"
		end
		img.Image = textureId(textures, linesKey)
		img.ImageColor3 = resolveNamedColor(el.linesColor, palette, ink)
		img.Parent = gui
		lines = img
	end
	local lp = if isClient then Players.LocalPlayer else nil
	gui.Parent = if lp then lp:WaitForChild("PlayerGui") else game:GetService("StarterGui")
	return gui, lines
end

function StageImpact.positionFrameLines(lines: ImageLabel, focusWorldPos: Vector3, linesScale: number)
	local cam = Workspace.CurrentCamera
	if cam then
		local v = cam:WorldToViewportPoint(focusWorldPos)
		local vp = cam.ViewportSize
		local size = math.max(vp.X, vp.Y) * linesScale
		lines.Position = UDim2.fromOffset(v.X, v.Y)
		lines.Size = UDim2.fromOffset(size, size)
	end
end

function StageImpact.impactModeGrade(mode: string): (number, number, number)
	if mode == "flash" then
		return 1, 0, 0
	elseif mode == "ink" then
		return -1, 2.5, 0
	elseif mode == "black" then
		return -0.6, 3, -1
	elseif mode == "mono" then
		return 0.1, 2.5, -1
	elseif mode == "invert" then
		return 0, -2, 0
	end
	return 0.9, 1.5, -0.6
end

function StageImpact.createWorldExtras(el: any): (SunRaysEffect?, DepthOfFieldEffect?)
	local rays: SunRaysEffect? = nil
	if el.sunRays then
		local r = Instance.new("SunRaysEffect")
		r.Name = "KitVfxStage"
		r.Intensity = 0
		r.Spread = 1
		r.Parent = Lighting
		rays = r
	end
	local dof: DepthOfFieldEffect? = nil
	if el.dof then
		local d = Instance.new("DepthOfFieldEffect")
		d.Name = "KitVfxStage"
		d.FarIntensity = 0
		d.NearIntensity = 0
		d.InFocusRadius = 30
		d.Parent = Lighting
		dof = d
	end
	return rays, dof
end

function StageImpact.computeWorldWant(
	el: any,
	u: number,
	k: number,
	hasAtmo: boolean,
	mood: any,
	palette: any
): { [string]: any }
	local function scene(key: string, fallback: any): any
		local v = mood:baseOf(key)
		return if v == nil then fallback else v
	end
	local want: { [string]: any } = {}
	want.exposure = scene("exposure", 0) + numAt(el.exposure, u, 0) * k
	want.brightness = scene("brightness", 1) * (1 + (numAt(el.sun, u, 1) - 1) * k)
	local amb = 1 + (numAt(el.ambient, u, 1) - 1) * k
	local ambient: Color3 = scene("ambient", Color3.new(0.5, 0.5, 0.5))
	want.ambient = Color3.new(math.min(ambient.R * amb, 1), math.min(ambient.G * amb, 1), math.min(ambient.B * amb, 1))
	local fog = 1 + (numAt(el.fog, u, 1) - 1) * k
	local fogMix = numAt(el.fogAmount, u, if el.fogColor then 1 else 0) * k
	local fogColor: Color3 = scene("fogColor", Color3.new(1, 1, 1))
	local fogCol = if el.fogColor then colorAt(el.fogColor, u, palette) else fogColor
	if hasAtmo then
		want["atmo.density"] = math.clamp(scene("atmo.density", 0) * fog, 0, 1)
		want["atmo.haze"] = math.clamp(scene("atmo.haze", 0) * fog, 0, 10)
		want["atmo.color"] = (scene("atmo.color", Color3.new(1, 1, 1)) :: Color3):Lerp(fogCol, fogMix)
		if el.sky then
			want["atmo.decay"] = (scene("atmo.decay", Color3.new(1, 1, 1)) :: Color3):Lerp(
				colorAt(el.sky, u, palette),
				numAt(el.skyAmount, u, 1) * k
			)
		end
	else
		want.fogEnd = scene("fogEnd", 100000) / math.max(fog, 0.05)
		want.fogColor = fogColor:Lerp(fogCol, fogMix)
	end
	return want
end

function StageImpact.updateWorldExtras(
	rays: SunRaysEffect?,
	dof: DepthOfFieldEffect?,
	el: any,
	u: number,
	k: number,
	wherePos: Vector3,
	scale: number
)
	if rays then
		rays.Intensity = math.clamp(numAt(el.sunRays, u, 0) * k, 0, 1)
	end
	if dof then
		dof.FarIntensity = math.clamp(numAt(el.dof, u, 0) * k, 0, 1)
		local cam = Workspace.CurrentCamera
		dof.FocusDistance = if el.focus
			then el.focus * scale
			elseif cam then (cam.CFrame.Position - wherePos).Magnitude
			else 30
	end
end

return StageImpact
