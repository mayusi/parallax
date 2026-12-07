--!strict
-- PoiInteract.luau — Roblox Studio runtime for Enterable Building & Area POIs.
-- Discovers CollectionService-tagged (or KitPoiTags-attributed) interactables across Workspace,
-- attaches ergonomic ProximityPrompts, tweens hinged/sliding doors, drives elevators & light switches,
-- publishes terminal/seat events onto Bus, and tracks area enter/exit transitions.

local Bus = require(script.Parent:WaitForChild("Bus") :: ModuleScript)
local PoiRules = require(script.Parent:WaitForChild("PoiRules") :: ModuleScript)

local PoiInteract = {}

local function numAttr(inst: Instance, key: string, fallback: number): number
	local v = inst:GetAttribute(key)
	return if type(v) == "number" then v else fallback
end

local function strAttr(inst: Instance, key: string, fallback: string): string
	local v = inst:GetAttribute(key)
	return if type(v) == "string" and v ~= "" then v else fallback
end

local function boolAttr(inst: Instance, key: string, fallback: boolean): boolean
	local v = inst:GetAttribute(key)
	return if type(v) == "boolean" then v else fallback
end

local function ensurePrompt(part: BasePart, actionText: string, objectText: string, range: number): ProximityPrompt
	local existing = part:FindFirstChild("KitPoiPrompt")
	if existing and existing:IsA("ProximityPrompt") then
		return existing
	end
	local prompt = Instance.new("ProximityPrompt")
	prompt.Name = "KitPoiPrompt"
	prompt.ActionText = actionText
	prompt.ObjectText = objectText
	prompt.MaxActivationDistance = range
	prompt.RequiresLineOfSight = false
	prompt.HoldDuration = 0
	prompt.Parent = part
	return prompt
end

function PoiInteract.start(root: Instance?): () -> ()
	local CollectionService = game:GetService("CollectionService")
	local Players = game:GetService("Players")
	local RunService = game:GetService("RunService")
	local TweenService = game:GetService("TweenService")
	local Workspace = game:GetService("Workspace")

	local scope: Instance = root or Workspace
	local conns: { RBXScriptConnection } = {}
	local bound: { [Instance]: boolean } = {}
	local lastHit: { [string]: number } = {}
	local doorState: { [BasePart]: { open: boolean, closedCFrame: CFrame } } = {}
	local switchState: { [string]: boolean } = {}
	local elevatorStop: { [BasePart]: number } = {}
	local areas: { BasePart } = {}
	local playerArea: { [Player]: string? } = {}

	local function allowTrigger(poiId: string, player: Player, cooldown: number): boolean
		local key = `{poiId}:{player.UserId}`
		local now = os.clock()
		if not PoiRules.canTrigger(lastHit[key], now, cooldown) then
			return false
		end
		lastHit[key] = now
		return true
	end

	local function bindDoor(part: BasePart)
		local poiId = strAttr(part, "KitPoiId", part.Name)
		local style = strAttr(part, "KitPoiDoorStyle", "hinged")
		local openAngle = numAttr(part, "KitPoiOpenAngle", 92)
		local slideStuds = numAttr(part, "KitPoiSlideStuds", part.Size.X)
		local range = numAttr(part, "KitPoiRange", PoiRules.DEFAULT_RANGE)
		local cooldown = numAttr(part, "KitPoiCooldown", PoiRules.DEFAULT_COOLDOWN)
		local startsOpen = boolAttr(part, "KitPoiStartsOpen", false)

		local state = { open = startsOpen, closedCFrame = part.CFrame }
		doorState[part] = state
		local prompt =
			ensurePrompt(part, if startsOpen then "Close" else "Open", strAttr(part, "KitPoiPrompt", "Door"), range)

		table.insert(
			conns,
			prompt.Triggered:Connect(function(player: Player)
				if not allowTrigger(poiId, player, cooldown) then
					return
				end
				state.open = not state.open
				local motion = PoiRules.doorTargetOffset(state.open, style, openAngle, slideStuds, part.Size.X)
				local targetCFrame = state.closedCFrame
					* CFrame.new(motion.dx, motion.dy, motion.dz)
					* CFrame.Angles(0, math.rad(motion.yawDeg), 0)
				TweenService:Create(
					part,
					TweenInfo.new(0.45, Enum.EasingStyle.Quad, Enum.EasingDirection.Out),
					{ CFrame = targetCFrame }
				):Play()
				part.CanCollide = not state.open
				prompt.ActionText = if state.open then "Close" else "Open"
				Bus.publish("poi:door", {
					id = poiId,
					open = state.open,
					player = player,
					at = part.Position,
				}, { near = 80 })
			end)
		)
	end

	local function bindSwitch(part: BasePart)
		local poiId = strAttr(part, "KitPoiId", part.Name)
		local targetName = strAttr(part, "KitPoiTarget", "")
		local range = numAttr(part, "KitPoiRange", PoiRules.DEFAULT_RANGE)
		local cooldown = numAttr(part, "KitPoiCooldown", PoiRules.DEFAULT_COOLDOWN)
		local prompt = ensurePrompt(part, "Toggle", strAttr(part, "KitPoiPrompt", "Lights"), range)
		if switchState[targetName] == nil then
			switchState[targetName] = true
		end

		table.insert(
			conns,
			prompt.Triggered:Connect(function(player: Player)
				if not allowTrigger(poiId, player, cooldown) then
					return
				end
				local nextOn = not switchState[targetName]
				switchState[targetName] = nextOn
				for _, desc in scope:GetDescendants() do
					if desc:IsA("Light") then
						local p = desc.Parent
						if
							targetName == ""
							or (p and (p.Name == targetName or p:GetAttribute("KitPoiGroup") == targetName))
						then
							desc.Enabled = nextOn
						end
					end
				end
				Bus.publish("poi:switch", {
					id = poiId,
					target = targetName,
					enabled = nextOn,
					player = player,
					at = part.Position,
				}, { near = 80 })
			end)
		)
	end

	local function bindElevator(part: BasePart)
		local poiId = strAttr(part, "KitPoiId", part.Name)
		local range = numAttr(part, "KitPoiRange", PoiRules.DEFAULT_RANGE)
		local cooldown = numAttr(part, "KitPoiCooldown", 1.2)
		local prompt = ensurePrompt(part, "Ride", strAttr(part, "KitPoiPrompt", "Elevator"), range)
		local baseY = part.Position.Y
		elevatorStop[part] = 1

		table.insert(
			conns,
			prompt.Triggered:Connect(function(player: Player)
				if not allowTrigger(poiId, player, cooldown) then
					return
				end
				local floorHeight = numAttr(part, "KitPoiFloorHeight", 13)
				local floorCount = math.max(2, math.floor(numAttr(part, "KitPoiFloorCount", 2)))
				local nextIdx = PoiRules.nextStopIndex(elevatorStop[part] or 1, floorCount)
				elevatorStop[part] = nextIdx
				local targetY = baseY + (nextIdx - 1) * floorHeight
				local targetCFrame = CFrame.new(part.Position.X, targetY, part.Position.Z) * part.CFrame.Rotation
				TweenService:Create(
					part,
					TweenInfo.new(1.4, Enum.EasingStyle.Sine, Enum.EasingDirection.InOut),
					{ CFrame = targetCFrame }
				):Play()
				Bus.publish("poi:elevator", {
					id = poiId,
					floor = nextIdx,
					player = player,
					at = part.Position,
				}, { near = 90 })
			end)
		)
	end

	local function bindGenericInteract(part: BasePart, eventName: string, actionLabel: string)
		local poiId = strAttr(part, "KitPoiId", part.Name)
		local range = numAttr(part, "KitPoiRange", PoiRules.DEFAULT_RANGE)
		local cooldown = numAttr(part, "KitPoiCooldown", PoiRules.DEFAULT_COOLDOWN)
		local prompt = ensurePrompt(part, actionLabel, strAttr(part, "KitPoiPrompt", part.Name), range)

		table.insert(
			conns,
			prompt.Triggered:Connect(function(player: Player)
				if not allowTrigger(poiId, player, cooldown) then
					return
				end
				Bus.publish(eventName, {
					id = poiId,
					action = strAttr(part, "KitPoiAction", eventName),
					group = strAttr(part, "KitPoiGroup", ""),
					player = player,
					at = part.Position,
				}, { near = 60 })
			end)
		)
	end

	local function registerInstance(inst: Instance, forcedTag: string?)
		if bound[inst] or not inst:IsA("BasePart") then
			return
		end
		local tag = forcedTag
		if not tag then
			local attrTags = PoiRules.parseTags(inst:GetAttribute("KitPoiTags"))
			tag = attrTags[1]
		end
		if not tag then
			return
		end
		bound[inst] = true
		if tag == PoiRules.TAG_BY_TYPE.door then
			bindDoor(inst)
		elseif tag == PoiRules.TAG_BY_TYPE.switch then
			bindSwitch(inst)
		elseif tag == PoiRules.TAG_BY_TYPE.elevator then
			bindElevator(inst)
		elseif tag == PoiRules.TAG_BY_TYPE.terminal then
			bindGenericInteract(inst, "poi:terminal", "Use")
		elseif tag == PoiRules.TAG_BY_TYPE.seat then
			bindGenericInteract(inst, "poi:seat", "Sit")
		elseif tag == PoiRules.TAG_BY_TYPE.area_trigger then
			table.insert(areas, inst)
		end
	end

	-- Discover CollectionService tags + attribute-based POIs emitted by Rojo
	for _, tag in PoiRules.TAG_BY_TYPE do
		for _, inst in CollectionService:GetTagged(tag) do
			registerInstance(inst, tag)
		end
		table.insert(
			conns,
			CollectionService:GetInstanceAddedSignal(tag):Connect(function(inst: Instance)
				registerInstance(inst, tag)
			end)
		)
	end
	for _, desc in scope:GetDescendants() do
		if desc:IsA("BasePart") and desc:GetAttribute("KitPoiTags") ~= nil then
			registerInstance(desc, nil)
		end
	end
	table.insert(
		conns,
		scope.DescendantAdded:Connect(function(desc: Instance)
			if desc:IsA("BasePart") and desc:GetAttribute("KitPoiTags") ~= nil then
				registerInstance(desc, nil)
			end
		end)
	)

	-- Area trigger enter/exit tracking (4 Hz) -> publishes poi:area_enter / poi:area_exit for ZoneMood & Acoustics
	local acc = 0
	table.insert(
		conns,
		RunService.Heartbeat:Connect(function(dt: number)
			if #areas == 0 then
				return
			end
			acc += dt
			if acc < 0.25 then
				return
			end
			acc = 0
			for _, player in Players:GetPlayers() do
				local char = player.Character
				local hrp = char and char:FindFirstChild("HumanoidRootPart")
				if hrp and hrp:IsA("BasePart") then
					local foundId: string? = nil
					local foundMood: string? = nil
					for _, vol in areas do
						if vol.Parent then
							local rel = vol.CFrame:PointToObjectSpace(hrp.Position)
							local half = vol.Size * 0.5
							if
								math.abs(rel.X) <= half.X
								and math.abs(rel.Y) <= half.Y
								and math.abs(rel.Z) <= half.Z
							then
								foundId = strAttr(vol, "KitPoiId", vol.Name)
								foundMood = strAttr(vol, "KitPoiMood", "")
								break
							end
						end
					end
					local prev = playerArea[player]
					if prev ~= foundId then
						if prev then
							Bus.publish(
								"poi:area_exit",
								{ id = prev, player = player, at = hrp.Position },
								{ near = 80 }
							)
						end
						playerArea[player] = foundId
						if foundId then
							Bus.publish("poi:area_enter", {
								id = foundId,
								mood = foundMood,
								player = player,
								at = hrp.Position,
							}, { near = 80 })
						end
					end
				end
			end
		end)
	)

	return function()
		for _, c in conns do
			c:Disconnect()
		end
		table.clear(conns)
		table.clear(bound)
		table.clear(areas)
		table.clear(playerArea)
	end
end

return PoiInteract
