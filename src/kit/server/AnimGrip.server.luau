--!strict
-- AnimGrip.server.luau (kit) — authoritative server-side Tool Motor6D wiring (Sprint 7 N7).
-- Replaces Tool RightGrip welds with the animated Motor6D "Handle" on the server so sword-blade keyframes replicate cleanly to every client in multiplayer.
local CollectionService = game:GetService("CollectionService")
local Players = game:GetService("Players")
local ReplicatedStorage = game:GetService("ReplicatedStorage")

local gripMod = ReplicatedStorage:WaitForChild("kit"):FindFirstChild("AnimGrip")
if not gripMod or not gripMod:IsA("ModuleScript") then
	return
end
local AnimGrip = require(gripMod) :: any
if type(AnimGrip.watchCharacter) ~= "function" then
	return
end

local watched: { [Model]: () -> () } = {}

local function attach(character: Model)
	if watched[character] then
		return
	end
	local cleanup = AnimGrip.watchCharacter(character)
	watched[character] = cleanup
	character.Destroying:Once(function()
		local fn = watched[character]
		watched[character] = nil
		if fn then
			fn()
		end
	end)
end

local function watchPlayer(p: Player)
	if p.Character then
		task.spawn(attach, p.Character)
	end
	p.CharacterAdded:Connect(attach)
end

for _, p in Players:GetPlayers() do
	watchPlayer(p)
end
Players.PlayerAdded:Connect(watchPlayer)

for _, npc in CollectionService:GetTagged("KitCharacter") do
	if npc:IsA("Model") then
		task.spawn(attach, npc)
	end
end
CollectionService:GetInstanceAddedSignal("KitCharacter"):Connect(function(npc)
	if npc:IsA("Model") then
		attach(npc)
	end
end)
