-- WorldHlod.luau (kit, client) — lightweight StreamingEnabled HLOD proxy swapper.
-- Keeps each `KitWorldHlod` proxy `MeshPart` hidden while any corresponding streaming cell model
-- (`*_c<x>_<z>` or `KitHlodCell` attribute) is resident in Workspace, and restores it synchronously
-- the moment the last resident model for that cell streams out (zero pop-in gap, zero overlap flicker).
-- Horizon ring proxies (`KitHlodKind == "horizon"`) stay permanently visible.
--
-- `deps` (optional) stands in for the Roblox engine in headless Lune specs:
--   { root(), hlodRoot(root)?, warn(text)? }
local WorldHlod = {}

local activeController: any = nil

local function engine(): any
	local Workspace = game:GetService("Workspace")
	return {
		root = function()
			return Workspace:FindFirstChild("KitWorld") or Workspace
		end,
		warn = warn,
	}
end

-- Normalize cell identifiers across compiler (`*_c<x>_<z>`), baker (`cell_<x>_<z>` / `HLOD_cell_<x>_<z>`),
-- and explicit `KitHlodCell` attributes (`c<x>_<z>` / `<x>_<z>` / custom names) into one canonical key.
function WorldHlod.normalizeKey(raw: string): string
	local x, z = string.match(raw, "^HLOD_cell_(-?%d+)_(-?%d+)$")
	if x and z then
		return `{x}_{z}`
	end
	x, z = string.match(raw, "^cell_(-?%d+)_(-?%d+)$")
	if x and z then
		return `{x}_{z}`
	end
	x, z = string.match(raw, "^c(-?%d+)_(-?%d+)$")
	if x and z then
		return `{x}_{z}`
	end
	x, z = string.match(raw, "^(-?%d+)_(-?%d+)$")
	if x and z then
		return `{x}_{z}`
	end
	x, z = string.match(raw, "_c(-?%d+)_(-?%d+)$")
	if x and z then
		return `{x}_{z}`
	end
	return raw
end

-- Extract canonical HLOD cell key from an Instance's `KitHlodCell` attribute or `*_c<x>_<z>` name.
function WorldHlod.cellKey(inst: any): string?
	if inst == nil then
		return nil
	end
	if type(inst.GetAttribute) == "function" then
		local attr = inst:GetAttribute("KitHlodCell")
		if type(attr) == "string" and attr ~= "" then
			return WorldHlod.normalizeKey(attr)
		end
	end
	local name = inst.Name
	if type(name) == "string" then
		local x, z = string.match(name, "_c(-?%d+)_(-?%d+)$")
		if x and z then
			return `{x}_{z}`
		end
	end
	return nil
end

local function isBasePart(inst: any): boolean
	if inst == nil then
		return false
	end
	if type(inst.IsA) == "function" then
		return inst:IsA("BasePart")
	end
	return inst.ClassName == "MeshPart" or inst.ClassName == "Part" or inst.ClassName == "WedgePart"
end

local function isInHlod(inst: any, hlodFolder: any): boolean
	if not hlodFolder or not inst then
		return false
	end
	local cur = inst
	while cur ~= nil do
		if cur == hlodFolder then
			return true
		end
		cur = cur.Parent
	end
	return false
end

local function getAllDescendants(node: any): { any }
	if node == nil then
		return {}
	end
	if type(node.GetDescendants) == "function" then
		return node:GetDescendants()
	end
	local out = {}
	local function walk(cur: any)
		if type(cur.GetChildren) ~= "function" then
			return
		end
		for _, child in cur:GetChildren() do
			table.insert(out, child)
			walk(child)
		end
	end
	walk(node)
	return out
end

local function findHlodFolder(root: any, deps: any): any
	if type(deps.hlodRoot) == "function" then
		return deps.hlodRoot(root)
	end
	if not root then
		return nil
	end
	if root.Name == "KitWorldHlod" then
		return root
	end
	if type(root.FindFirstChild) == "function" then
		local direct = root:FindFirstChild("KitWorldHlod")
		if direct then
			return direct
		end
	end
	for _, d in getAllDescendants(root) do
		if d.Name == "KitWorldHlod" then
			return d
		end
	end
	return nil
end

local function hasResidentPart(inst: any): boolean
	if isBasePart(inst) then
		return true
	end
	for _, d in getAllDescendants(inst) do
		if isBasePart(d) then
			return true
		end
	end
	return false
end

local function isProxyPart(inst: any): boolean
	if not isBasePart(inst) then
		return false
	end
	if type(inst.GetAttribute) ~= "function" then
		return false
	end
	if inst:GetAttribute("KitHlodKind") == "horizon" or inst:GetAttribute("KitHlodHorizon") == true then
		return false
	end
	local attr = inst:GetAttribute("KitHlodCell")
	return type(attr) == "string" and attr ~= ""
end

local function connectSignal(conns: { any }, signal: any, fn: (any) -> ())
	if signal ~= nil and type(signal.Connect) == "function" then
		local conn = signal:Connect(fn)
		if conn ~= nil then
			table.insert(conns, conn)
		end
	end
end

-- Attach an HLOD visibility controller to `deps.root()` (defaulting to `Workspace.KitWorld` / `Workspace`).
-- `opts` (optional): `{ requireParts = boolean? }` — when true, waits until a streaming cell Model has at least
-- one resident BasePart before hiding its proxy (zero pop-in gap when StreamingMesh containers mount empty).
function WorldHlod.attach(givenDeps: any?, opts: any?): any
	local deps = givenDeps or engine()
	local requireParts = type(opts) == "table" and opts.requireParts == true
	local root = deps.root()

	local hlodFolder: any = findHlodFolder(root, deps)
	local proxiesByCell: { [string]: { any } } = {}
	local registeredProxies: { [any]: string } = {}
	local origTransparency: { [any]: number } = {}
	local proxyHidden: { [any]: boolean } = {}
	local residentByCell: { [string]: { [any]: boolean } } = {}
	local residentCount: { [string]: number } = {}
	local trackedCellByInst: { [any]: string } = {}
	local watchedCells: { [any]: { any } } = {}
	local conns: { any } = {}
	local hlodWatched = false
	local stopped = false
	local hideWrites = 0
	local showWrites = 0

	local function applyCellVisibility(key: string)
		local list = proxiesByCell[key]
		if not list then
			return
		end
		local shouldHide = (residentCount[key] or 0) > 0
		for _, proxy in list do
			if proxyHidden[proxy] ~= shouldHide then
				if shouldHide then
					proxy.Transparency = 1
					proxyHidden[proxy] = true
					hideWrites += 1
				else
					proxy.Transparency = origTransparency[proxy] or 0
					proxyHidden[proxy] = false
					showWrites += 1
				end
			end
		end
	end

	local function registerProxy(inst: any)
		if registeredProxies[inst] ~= nil or not isProxyPart(inst) then
			return
		end
		local key = WorldHlod.cellKey(inst)
		if not key then
			return
		end
		registeredProxies[inst] = key
		origTransparency[inst] = if type(inst.Transparency) == "number" then inst.Transparency else 0
		proxyHidden[inst] = false
		local list = proxiesByCell[key]
		if not list then
			list = {}
			proxiesByCell[key] = list
		end
		table.insert(list, inst)
		applyCellVisibility(key)
	end

	local function unregisterProxy(inst: any)
		local key = registeredProxies[inst]
		if not key then
			return
		end
		registeredProxies[inst] = nil
		local list = proxiesByCell[key]
		if list then
			local idx = table.find(list, inst)
			if idx then
				table.remove(list, idx)
			end
			if #list == 0 then
				proxiesByCell[key] = nil
			end
		end
		proxyHidden[inst] = nil
		origTransparency[inst] = nil
	end

	local function setCellResident(inst: any, key: string, resident: boolean)
		local set = residentByCell[key]
		local was = set ~= nil and set[inst] == true
		if resident == was then
			return
		end
		if resident then
			if not set then
				set = {}
				residentByCell[key] = set
			end
			set[inst] = true
			residentCount[key] = (residentCount[key] or 0) + 1
			trackedCellByInst[inst] = key
		else
			if set then
				set[inst] = nil
			end
			local nextCount = math.max(0, (residentCount[key] or 1) - 1)
			residentCount[key] = nextCount
			if nextCount == 0 then
				residentByCell[key] = nil
			end
			trackedCellByInst[inst] = nil
		end
		applyCellVisibility(key)
	end

	local function unwatchCell(inst: any)
		local list = watchedCells[inst]
		if list then
			for _, conn in list do
				pcall(conn.Disconnect, conn)
			end
			watchedCells[inst] = nil
		end
	end

	local function trackStreamingCell(inst: any, key: string)
		if requireParts and not isBasePart(inst) then
			if not watchedCells[inst] then
				local cellConns = {}
				watchedCells[inst] = cellConns
				local function checkParts()
					if stopped then
						return
					end
					setCellResident(inst, key, hasResidentPart(inst))
				end
				if inst.DescendantAdded ~= nil then
					connectSignal(cellConns, inst.DescendantAdded, checkParts)
					connectSignal(cellConns, inst.DescendantRemoving, function(removing: any)
						if stopped then
							return
						end
						-- Check if any other BasePart remains after `removing` detaches
						local remaining = false
						for _, d in getAllDescendants(inst) do
							if d ~= removing and isBasePart(d) then
								remaining = true
								break
							end
						end
						setCellResident(inst, key, remaining)
					end)
				elseif inst.ChildAdded ~= nil then
					connectSignal(cellConns, inst.ChildAdded, checkParts)
					connectSignal(cellConns, inst.ChildRemoved, checkParts)
				end
			end
			setCellResident(inst, key, hasResidentPart(inst))
		else
			setCellResident(inst, key, true)
		end
	end

	local function untrackStreamingCell(inst: any)
		unwatchCell(inst)
		local key = trackedCellByInst[inst]
		if key then
			setCellResident(inst, key, false)
		end
	end

	local function watchHlodFolder(folder: any)
		if not folder or hlodWatched then
			return
		end
		hlodFolder = folder
		hlodWatched = true
		for _, d in getAllDescendants(folder) do
			registerProxy(d)
		end
		if not isInHlod(folder, root) or (root and root.DescendantAdded == nil) then
			if folder.DescendantAdded ~= nil then
				connectSignal(conns, folder.DescendantAdded, function(inst: any)
					if not stopped then
						registerProxy(inst)
					end
				end)
				connectSignal(conns, folder.DescendantRemoving, function(inst: any)
					if not stopped then
						unregisterProxy(inst)
					end
				end)
			elseif folder.ChildAdded ~= nil then
				connectSignal(conns, folder.ChildAdded, function(inst: any)
					if not stopped then
						registerProxy(inst)
					end
				end)
				connectSignal(conns, folder.ChildRemoved, function(inst: any)
					if not stopped then
						unregisterProxy(inst)
					end
				end)
			end
		end
	end

	local function handleAdded(inst: any)
		if stopped or inst == nil then
			return
		end
		if inst.Name == "KitWorldHlod" then
			watchHlodFolder(inst)
			return
		end
		if hlodFolder and isInHlod(inst, hlodFolder) then
			registerProxy(inst)
			return
		end
		if type(inst.GetAttribute) == "function" and inst:GetAttribute("KitHlodKind") ~= nil then
			return
		end
		local key = WorldHlod.cellKey(inst)
		if key then
			trackStreamingCell(inst, key)
		end
	end

	local function handleRemoving(inst: any)
		if stopped or inst == nil then
			return
		end
		if registeredProxies[inst] ~= nil then
			unregisterProxy(inst)
			return
		end
		untrackStreamingCell(inst)
	end

	local function scanInitial()
		if hlodFolder then
			watchHlodFolder(hlodFolder)
		end
		if not root then
			return
		end
		for _, d in getAllDescendants(root) do
			handleAdded(d)
		end
	end

	scanInitial()

	if root then
		if root.DescendantAdded ~= nil then
			connectSignal(conns, root.DescendantAdded, handleAdded)
			connectSignal(conns, root.DescendantRemoving, handleRemoving)
		elseif root.ChildAdded ~= nil then
			connectSignal(conns, root.ChildAdded, handleAdded)
			connectSignal(conns, root.ChildRemoved, handleRemoving)
		end
	end

	local controller: any = {}

	function controller.onAdded(inst: any)
		handleAdded(inst)
	end

	function controller.onRemoving(inst: any)
		handleRemoving(inst)
	end

	function controller.refresh()
		if stopped then
			return
		end
		if not hlodFolder then
			hlodFolder = findHlodFolder(root, deps)
		end
		scanInitial()
		for key in proxiesByCell do
			applyCellVisibility(key)
		end
	end

	function controller.isHidden(rawKey: string): boolean
		local key = WorldHlod.normalizeKey(rawKey)
		local list = proxiesByCell[key]
		if not list or #list == 0 then
			return false
		end
		return proxyHidden[list[1]] == true
	end

	function controller.stats(): { [string]: number }
		local proxies, cells, hidden, visible, residentModels = 0, 0, 0, 0, 0
		for _, list in proxiesByCell do
			cells += 1
			for _, proxy in list do
				proxies += 1
				if proxyHidden[proxy] then
					hidden += 1
				else
					visible += 1
				end
			end
		end
		for _, n in residentCount do
			residentModels += n
		end
		return {
			proxies = proxies,
			cells = cells,
			hidden = hidden,
			visible = visible,
			residentModels = residentModels,
			hideWrites = hideWrites,
			showWrites = showWrites,
		}
	end

	function controller.stop()
		if stopped then
			return
		end
		stopped = true
		for _, conn in conns do
			pcall(conn.Disconnect, conn)
		end
		table.clear(conns)
		for inst in watchedCells do
			unwatchCell(inst)
		end
		for proxy, orig in origTransparency do
			proxy.Transparency = orig
			proxyHidden[proxy] = false
		end
		table.clear(residentByCell)
		table.clear(residentCount)
		table.clear(trackedCellByInst)
	end

	return controller
end

function WorldHlod.start(givenDeps: any?, opts: any?): any
	WorldHlod.stop()
	activeController = WorldHlod.attach(givenDeps, opts)
	return activeController
end

function WorldHlod.stop()
	if activeController then
		activeController.stop()
		activeController = nil
	end
end

function WorldHlod.stats(): { [string]: number }
	if activeController then
		return activeController.stats()
	end
	return {
		proxies = 0,
		cells = 0,
		hidden = 0,
		visible = 0,
		residentModels = 0,
		hideWrites = 0,
		showWrites = 0,
	}
end

return WorldHlod
