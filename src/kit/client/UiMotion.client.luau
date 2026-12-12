-- UiMotion.client.luau (kit) — plays the motion of every kit screen: hover / press / loop attributes on each node,
-- the spec's per-viewport scale, the ENTER choreography (delays, container stagger) of each ScreenGui the moment it
-- is enabled, plus v10 UI foley (hover pitch-ramp, press, open, close), ambient particle layers (Kit_Ambient), and
-- interactive archetype auto-binding (Kit_Archetype: card, radial, slider, draggable, inspect3d, skilltree, drum).
-- Nothing to call; see ReplicatedStorage.kit.Ui.
local Players = game:GetService("Players")
local ReplicatedStorage = game:GetService("ReplicatedStorage")

local Ui = require(ReplicatedStorage:WaitForChild("kit"):WaitForChild("Ui"))

local gui = Players.LocalPlayer:WaitForChild("PlayerGui")
Ui.clientBound = true -- (this script owns the enters of every kit screen the moment it is enabled: Ui.show defers)

local wiredNodes: { [Instance]: boolean } = setmetatable({}, { __mode = "k" }) :: any

local function siblingPitchIndex(btn: GuiObject): number
	local parent = btn.Parent
	if not parent then
		return 1
	end
	local siblings: { GuiObject } = {}
	for _, child in parent:GetChildren() do
		if child:IsA("GuiButton") and child.Visible then
			table.insert(siblings, child)
		end
	end
	if #siblings <= 1 then
		return 1
	end
	table.sort(siblings, function(a, b)
		if a.LayoutOrder ~= b.LayoutOrder then
			return a.LayoutOrder < b.LayoutOrder
		end
		if math.abs(a.AbsolutePosition.Y - b.AbsolutePosition.Y) > 2 then
			return a.AbsolutePosition.Y < b.AbsolutePosition.Y
		end
		return a.AbsolutePosition.X < b.AbsolutePosition.X
	end)
	for i, s in siblings do
		if s == btn then
			return i
		end
	end
	return 1
end

local function wireNode(d: Instance)
	Ui.bind(d)
	if wiredNodes[d] or not d:IsA("GuiObject") then
		return
	end
	wiredNodes[d] = true
	local node = d :: GuiObject

	-- Auto-wire v10 UI foley on interactive buttons (respecting legacy Kit_Snd_* to avoid double triggers)
	if node:IsA("GuiButton") then
		local btn = node :: GuiButton
		if btn:GetAttribute("Kit_Snd_hover") == nil then
			btn.MouseEnter:Connect(function()
				Ui.playFoley(btn, "hover", siblingPitchIndex(btn))
			end)
		end
		if btn:GetAttribute("Kit_Snd_press") == nil then
			btn.Activated:Connect(function()
				Ui.playFoley(btn, "press")
			end)
		end
	end

	-- Auto-bind v10 interactive UI archetypes via Kit_Archetype
	local archetype = node:GetAttribute("Kit_Archetype")
	if type(archetype) == "string" and archetype ~= "" then
		if archetype == "card" then
			Ui.cardTilt(node)
		elseif archetype == "radial" then
			Ui.radial(node)
		elseif archetype == "slider" then
			Ui.slider(node)
		elseif archetype == "draggable" then
			Ui.drag(node)
		elseif archetype == "inspect3d" and node:IsA("ViewportFrame") then
			Ui.inspect3d(node :: ViewportFrame)
		elseif archetype == "skilltree" then
			Ui.skilltree(node)
		elseif archetype == "drum" then
			Ui.drum(node)
		end
	end

	-- Optional declarative secondary pendulum sway
	if node:GetAttribute("Kit_Pendulum") ~= nil then
		Ui.pendulum(node)
	end
end

local function bindAmbient(screen: ScreenGui)
	local preset = screen:GetAttribute("Kit_Ambient")
	if type(preset) == "string" and preset ~= "" then
		Ui.ambient(screen, preset)
	end
end

local function bindScreen(screen: ScreenGui)
	screen:SetAttribute("Kit_Bound", true) -- (Ui.show leaves the enters to this script: they play once)
	for _, d in screen:GetDescendants() do
		wireNode(d)
	end
	screen.DescendantAdded:Connect(function(d)
		task.defer(wireNode, d) -- attributes are set right after the instance appears
	end)
	Ui.gamepad(screen) -- (focus piece, d-pad neighbours, firstFocus, pad glyphs)
	bindAmbient(screen)
	screen:GetAttributeChangedSignal("Kit_Ambient"):Connect(function()
		bindAmbient(screen)
	end)
	if screen.Enabled then
		-- (already on: its art first, up to 3 s, so it does not pop in piece by piece as assets stream)
		task.spawn(function()
			Ui.preload(screen, 3)
			Ui.scale(screen)
			Ui.reveal(screen)
		end)
	else
		task.spawn(Ui.preload, screen) -- (off: fetched in the background, ready when it is shown)
	end
	screen:GetPropertyChangedSignal("Enabled"):Connect(function()
		if screen.Enabled then
			Ui.scale(screen)
			Ui.reveal(screen)
			Ui.playFoley(screen, "open")
		else
			Ui.playFoley(screen, "close")
		end
		Ui.backdrop(screen, screen.Enabled) -- (a menu with a "backdrop" blurs the world while it is open)
	end)
	if screen.Enabled then
		Ui.backdrop(screen, true)
	end
	local camera = workspace.CurrentCamera
	if camera then
		local sized = camera:GetPropertyChangedSignal("ViewportSize"):Connect(function()
			if screen.Enabled then
				Ui.scale(screen)
			end
		end)
		screen.Destroying:Once(function()
			sized:Disconnect()
		end)
	end
end

for _, s in gui:GetChildren() do
	if s:IsA("ScreenGui") and s:GetAttribute("Kit_Kind") ~= nil then
		bindScreen(s)
	end
end
gui.ChildAdded:Connect(function(s)
	if s:IsA("ScreenGui") then
		local screen: ScreenGui = s
		task.defer(function()
			if screen:GetAttribute("Kit_Kind") ~= nil then
				bindScreen(screen)
			end
		end)
	end
end)
