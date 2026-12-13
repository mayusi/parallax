-- VfxShells (ReplicatedStorage.kit.VfxShells) — static, pre-baked MeshPart VFX shell library.
-- Works in 100% of published Roblox games without EditableMesh or "Allow Mesh & Image APIs".
-- Layers without per-vertex deformation (wobble / sweep / seq) route here first; VfxMesh.build()
-- remains the fallback only when vertex deformation is required or a static template is absent.
-- Each shell name is backed by a zero-GC VfxPool so repeat casts reuse idle MeshPart clones.
local VfxPool = require("./VfxPool")

local VfxShells = {}

export type BuiltShell = {
	part: any,
	native: any,
	scroll: (offset: any) -> (),
	cell: (col: number, row: number, cols: number, rows: number, override: any?) -> (),
	destroy: () -> (),
	isStatic: boolean,
}

VfxShells.ALIASES = {
	arc = "slash_crescent",
	double_arc = "slash_double_arc",
	lance = "slash_thrust_lance",
	cone = "beam_cone",
	tube = "beam_cylinder_ribbed",
	cylinder = "beam_cylinder_ribbed",
	ring = "shockwave_ring",
	dome = "shockwave_dome",
	torus = "shockwave_torus",
	spiral = "vortex_spiral",
	bolt = "lightning_bolt",
	spikes = "aura_crown",
	crown = "aura_crown",
	disc = "ground_crack_disc",
	crater = "ground_crater_bowl",
	corona = "impact_starburst",
	starburst = "impact_starburst",
	sphere = "energy_sphere_layered",
	ribbon = "wind_ribbon_wrap",
	crystal = "crystal_spire_cluster",
	claw = "claw_rake_triple",
	wave = "wave_crest_curl",
	meteor = "meteor_boulder",
	tendril = "tendril_whip",
	chain = "chain_link_helix",
	rift = "portal_rift_tear",
	hex_dome = "shield_hex_dome",
	wing = "wing_feather_fan",
}

VfxShells.SHELL_SPECS = {
	slash_crescent = { pivot = "center", uvScrollAxis = "u", native = { 2.0463, 0.05, 1.1228 } },
	slash_double_arc = { pivot = "center", uvScrollAxis = "u", native = { 2.06, 0.145, 1.1464 } },
	slash_thrust_lance = { pivot = "base", uvScrollAxis = "v", native = { 1.12, 2.0, 1.12 } },
	beam_cone = { pivot = "base", uvScrollAxis = "v", native = { 2.0, 1.0, 2.0 } },
	beam_cylinder_ribbed = { pivot = "base", uvScrollAxis = "v", native = { 2.0, 1.0, 2.0 } },
	shockwave_ring = { pivot = "center", uvScrollAxis = "v", native = { 2.0, 0.05, 2.0 } },
	shockwave_dome = { pivot = "center", uvScrollAxis = "v", native = { 2.0, 1.0, 2.0 } },
	shockwave_torus = { pivot = "center", uvScrollAxis = "u", native = { 2.0, 0.4, 2.0 } },
	vortex_spiral = { pivot = "base", uvScrollAxis = "u", native = { 1.8875, 1.24, 1.775 } },
	lightning_bolt = { pivot = "base", uvScrollAxis = "v", native = { 0.5509, 1.0, 0.5944 } },
	aura_crown = { pivot = "base", uvScrollAxis = "v", native = { 1.9596, 0.9974, 1.9855 } },
	ground_crack_disc = { pivot = "center", uvScrollAxis = "none", native = { 2.0, 0.05, 2.0 } },
	ground_crater_bowl = { pivot = "center", uvScrollAxis = "v", native = { 2.0, 0.5533, 2.0 } },
	impact_starburst = { pivot = "center", uvScrollAxis = "v", native = { 1.8568, 1.7539, 1.6772 } },
	energy_sphere_layered = { pivot = "center", uvScrollAxis = "u", native = { 2.0, 2.0, 2.0 } },
	wind_ribbon_wrap = { pivot = "base", uvScrollAxis = "u", native = { 1.9845, 1.4, 1.9304 } },
	crystal_spire_cluster = { pivot = "base", uvScrollAxis = "v", native = { 1.5592, 2.0, 1.3574 } },
	claw_rake_triple = { pivot = "center", uvScrollAxis = "u", native = { 2.0682, 0.7103, 1.0731 } },
	wave_crest_curl = { pivot = "base", uvScrollAxis = "u", native = { 1.7711, 1.3183, 0.9263 } },
	meteor_boulder = { pivot = "center", uvScrollAxis = "none", native = { 1.9092, 1.8168, 1.8475 } },
	tendril_whip = { pivot = "base", uvScrollAxis = "v", native = { 0.806, 2.2118, 0.546 } },
	chain_link_helix = { pivot = "base", uvScrollAxis = "v", native = { 1.1428, 2.2719, 1.1602 } },
	portal_rift_tear = { pivot = "center", uvScrollAxis = "v", native = { 1.3239, 2.36, 0.28 } },
	shield_hex_dome = { pivot = "center", uvScrollAxis = "v", native = { 2.05, 1.0, 1.945 } },
	wing_feather_fan = { pivot = "base", uvScrollAxis = "u", native = { 1.8215, 1.1361, 0.4395 } },
}

local DEFAULT_POOL_CAP = 16
local poolCap = DEFAULT_POOL_CAP
local templates: { [string]: any } = {}
local templateFolder: any = nil
local shellPools: { [string]: any } = {}
local poolNatives: { [string]: any } = {}
local stats = {
	acquired = 0,
	released = 0,
	staticHits = 0,
	fallbacks = 0,
	poolHits = 0,
	poolMisses = 0,
}

local function destroyPart(part: any)
	if type(part) == "table" and type(part.Destroy) == "function" then
		part:Destroy()
	elseif type(part) ~= "table" and part ~= nil then
		pcall(function()
			part:Destroy()
		end)
	end
end

local function resetShellPart(part: any, native: any)
	if part == nil then
		return
	end
	pcall(function()
		part.Parent = nil
	end)
	pcall(function()
		part.Anchored = true
		part.CanCollide = false
		part.CanQuery = false
		part.CanTouch = false
		part.CastShadow = false
		part.Massless = true
		part.Transparency = 1
		part.Reflectance = 0
		if native ~= nil then
			part.Size = native
		end
		if typeof ~= nil and CFrame ~= nil then
			part.CFrame = CFrame.identity
		end
		if typeof ~= nil and Color3 ~= nil then
			part.Color = Color3.new(1, 1, 1)
		end
		if typeof ~= nil and Enum ~= nil and Enum.Material ~= nil then
			part.Material = Enum.Material.SmoothPlastic
		end
	end)
	pcall(function()
		local sa = if type(part) == "table"
			then part.surfaceAppearance
			else part:FindFirstChildOfClass("SurfaceAppearance")
		if sa ~= nil then
			if typeof ~= nil and Color3 ~= nil then
				sa.EmissiveTint = Color3.new(1, 1, 1)
				sa.Color = Color3.new(1, 1, 1)
			end
			sa.EmissiveStrength = 0
		end
	end)
	pcall(function()
		local list = if type(part) == "table" and type(part.textures) == "table"
			then part.textures
			else part:GetChildren()
		for _, ch in list do
			if type(ch) == "table" or (ch.IsA and ch:IsA("Texture")) then
				pcall(function()
					ch.OffsetStudsU = 0
					ch.OffsetStudsV = 0
				end)
			end
		end
	end)
	if type(part) == "table" then
		part._scrollU = 0
		part._scrollV = 0
		part._cellCol = nil
		part._cellRow = nil
		part._cellIndex = nil
	end
end

local function clearPools()
	for _, pool in shellPools do
		pool:clear()
	end
	table.clear(shellPools)
	table.clear(poolNatives)
end

local function toVec3(x: number, y: number, z: number): any
	if typeof ~= nil and Vector3 ~= nil then
		return Vector3.new(x, y, z)
	end
	return { X = x, Y = y, Z = z }
end

local function cloneFrom(entry: any): (any?, any?)
	if type(entry) == "function" then
		local part, native = entry()
		return part, native
	end
	if type(entry) == "table" then
		if type(entry.clone) == "function" then
			local part = entry.clone()
			return part, entry.native or (part and part.Size)
		end
		if entry.part ~= nil then
			local p = entry.part
			local cloned = if type(p) == "table" and type(p.Clone) == "function" then p:Clone() else p
			return cloned, entry.native or (cloned and cloned.Size)
		end
		return nil, nil
	end
	-- Roblox Instance (MeshPart)
	local ok, cloned = pcall(function()
		return entry:Clone()
	end)
	if ok and cloned then
		return cloned, cloned.Size
	end
	return nil, nil
end

local function lookupTemplate(name: string): any
	if templates[name] ~= nil then
		return templates[name]
	end
	if templateFolder ~= nil then
		local ok, child = pcall(function()
			return templateFolder:FindFirstChild(name)
		end)
		if ok and child ~= nil then
			return child
		end
	end
	return nil
end

function VfxShells.register(map: { [string]: any })
	for name, tmpl in map do
		if shellPools[name] ~= nil then
			shellPools[name]:clear()
			shellPools[name] = nil
			poolNatives[name] = nil
		end
		templates[name] = tmpl
	end
end

function VfxShells.setFolder(folder: any)
	if templateFolder ~= folder then
		clearPools()
	end
	templateFolder = folder
end

function VfxShells.setPoolCap(cap: number)
	local nextCap = math.max(0, math.floor(cap))
	if nextCap ~= poolCap then
		clearPools()
		poolCap = nextCap
	end
end

function VfxShells.clear()
	clearPools()
	table.clear(templates)
	templateFolder = nil
	poolCap = DEFAULT_POOL_CAP
	stats.acquired = 0
	stats.released = 0
	stats.staticHits = 0
	stats.fallbacks = 0
	stats.poolHits = 0
	stats.poolMisses = 0
end

function VfxShells.resolveName(el: any): string?
	if type(el) ~= "table" then
		return nil
	end
	if type(el.shell) == "string" and el.shell ~= "" then
		return el.shell
	end
	local shape = el.shape or "ring"
	if VfxShells.SHELL_SPECS[shape] ~= nil then
		return shape
	end
	return VfxShells.ALIASES[shape]
end

function VfxShells.hasTemplate(name: string?): boolean
	if type(name) ~= "string" or name == "" then
		return false
	end
	return lookupTemplate(name) ~= nil
end

function VfxShells.canUseStatic(el: any): boolean
	if type(el) ~= "table" then
		return false
	end
	if el.wobble ~= nil or el.sweep ~= nil or el.shape == "seq" then
		return false
	end
	local name = VfxShells.resolveName(el)
	return VfxShells.hasTemplate(name)
end

function VfxShells.recordFallback()
	stats.fallbacks += 1
end

local function getShellPool(name: string, entry: any): any
	local pool = shellPools[name]
	if pool ~= nil then
		return pool
	end
	local spec = VfxShells.SHELL_SPECS[name]
	local fallbackNative = if spec then toVec3(spec.native[1], spec.native[2], spec.native[3]) else toVec3(1, 1, 1)
	local newPool = VfxPool.new(function()
		local part, native = cloneFrom(entry)
		if native ~= nil then
			poolNatives[name] = native
		elseif poolNatives[name] == nil then
			poolNatives[name] = fallbackNative
		end
		return part
	end, function(part: any)
		resetShellPart(part, poolNatives[name] or fallbackNative)
	end, poolCap, destroyPart)
	shellPools[name] = newPool
	return newPool
end

function VfxShells.acquire(name: string, opts: any?): (BuiltShell?, string?)
	local entry = lookupTemplate(name)
	if entry == nil then
		return nil, `no static shell template registered for "{name}"`
	end
	local pool = getShellPool(name, entry)
	local before = pool:stats()
	local part = pool:acquire()
	if not part then
		return nil, `failed to instantiate static shell "{name}"`
	end
	local after = pool:stats()
	if after.hits > before.hits then
		stats.poolHits += 1
	else
		stats.poolMisses += 1
	end

	local spec = VfxShells.SHELL_SPECS[name]
	local native = poolNatives[name]
	if native == nil then
		local ns = if spec then spec.native else { 1, 1, 1 }
		native = toVec3(ns[1], ns[2], ns[3])
		poolNatives[name] = native
	end

	pcall(function()
		part.Anchored = true
		part.CanCollide = false
		part.CanQuery = false
		part.CanTouch = false
		part.CastShadow = false
		part.Massless = true
	end)

	local textures: { any } = {}
	pcall(function()
		for _, ch in part:GetChildren() do
			if ch:IsA("Texture") then
				table.insert(textures, ch)
			end
		end
	end)
	if type(part) == "table" and type(part.textures) == "table" then
		textures = part.textures
	end

	local lastScrollX, lastScrollY = 0, 0
	local lastCellIdx: number? = nil
	local swappedSurface: any = nil
	local destroyed = false
	local cfg = if type(opts) == "table" then opts else {}
	stats.acquired += 1
	stats.staticHits += 1

	local function getSurfaceAppearance(): any
		if swappedSurface ~= nil then
			return swappedSurface
		end
		if type(part) == "table" and part.surfaceAppearance ~= nil then
			return part.surfaceAppearance
		end
		local ok, sa = pcall(function()
			return part:FindFirstChildOfClass("SurfaceAppearance")
		end)
		return if ok then sa else nil
	end

	local function scroll(offset: any)
		local ox = if type(offset) == "table" then (offset.X or offset[1] or 0) else offset.X
		local oy = if type(offset) == "table" then (offset.Y or offset[2] or 0) else offset.Y
		if math.abs(ox - lastScrollX) < 1e-4 and math.abs(oy - lastScrollY) < 1e-4 then
			return
		end
		lastScrollX, lastScrollY = ox, oy
		for _, tex in textures do
			pcall(function()
				tex.OffsetStudsU = ox
				tex.OffsetStudsV = oy
			end)
		end
		if type(part) == "table" then
			part._scrollU = ox
			part._scrollV = oy
		end
	end

	local function cell(col: number, row: number, cols: number, rows: number, override: any?)
		if cols <= 0 or rows <= 0 then
			return
		end
		local idx0 = row * cols + col
		local idx1 = idx0 + 1
		if idx0 == lastCellIdx and override == nil then
			return
		end
		lastCellIdx = idx0

		local uOff = col / cols
		local vOff = row / rows
		for _, tex in textures do
			pcall(function()
				local tileU = if type(tex.StudsPerTileU) == "number" and tex.StudsPerTileU > 0
					then tex.StudsPerTileU
					else 1
				local tileV = if type(tex.StudsPerTileV) == "number" and tex.StudsPerTileV > 0
					then tex.StudsPerTileV
					else 1
				tex.OffsetStudsU = uOff * tileU
				tex.OffsetStudsV = vOff * tileV
			end)
		end

		local frameEntry: any = if type(override) == "table" then override else nil
		if frameEntry == nil and type(cfg.surfaceFrames) == "table" then
			frameEntry = cfg.surfaceFrames[idx1] or cfg.surfaceFrames[idx0]
		end
		local wantTint = if frameEntry ~= nil
			then (frameEntry.emissiveTint or frameEntry.tint)
			elseif type(cfg.emissiveTints) == "table" then (cfg.emissiveTints[idx1] or cfg.emissiveTints[idx0])
			else nil
		local wantColorMap = if frameEntry ~= nil
			then frameEntry.colorMap
			elseif type(cfg.colorMaps) == "table" then (cfg.colorMaps[idx1] or cfg.colorMaps[idx0])
			else nil
		local wantTemplate = if frameEntry ~= nil
			then frameEntry.surface
			elseif type(cfg.surfaceTemplates) == "table" then (cfg.surfaceTemplates[idx1] or cfg.surfaceTemplates[idx0])
			else nil

		if wantTemplate ~= nil then
			local okClone, cloned = pcall(function()
				return wantTemplate:Clone()
			end)
			if okClone and cloned then
				local prev = getSurfaceAppearance()
				if prev and prev ~= cloned then
					pcall(function()
						prev:Destroy()
					end)
				end
				pcall(function()
					cloned.Parent = part
				end)
				swappedSurface = cloned
				if type(part) == "table" then
					part.surfaceAppearance = cloned
				end
			end
		end

		local sa = getSurfaceAppearance()
		if sa ~= nil then
			if wantTint ~= nil then
				pcall(function()
					sa.EmissiveTint = wantTint
				end)
			end
			if wantColorMap ~= nil then
				pcall(function()
					(sa :: any).ColorMap = wantColorMap
				end)
			end
		end

		if type(part) == "table" then
			part._cellCol = col
			part._cellRow = row
			part._cellIndex = idx0
			if wantTint ~= nil then
				part._emissiveTint = wantTint
			end
			if wantColorMap ~= nil then
				part._colorMap = wantColorMap
			end
		end
	end

	local function destroy()
		if destroyed then
			return
		end
		destroyed = true
		stats.released += 1
		if swappedSurface ~= nil then
			pcall(function()
				swappedSurface:Destroy()
			end)
			swappedSurface = nil
		end
		if shellPools[name] == pool then
			pool:release(part)
		else
			destroyPart(part)
		end
	end

	return {
		part = part,
		native = native,
		scroll = scroll,
		cell = cell,
		destroy = destroy,
		isStatic = true,
	},
		nil
end

function VfxShells.poolStats()
	local hits, misses, active, idle, evicted = 0, 0, 0, 0, 0
	for _, pool in shellPools do
		local st = pool:stats()
		hits += st.hits
		misses += st.misses
		active += st.active
		idle += st.idle
		evicted += st.evicted
	end
	return {
		hits = hits,
		misses = misses,
		active = active,
		idle = idle,
		evicted = evicted,
		cap = poolCap,
	}
end

function VfxShells.stats()
	local ps = VfxShells.poolStats()
	return {
		acquired = stats.acquired,
		released = stats.released,
		staticHits = stats.staticHits,
		fallbacks = stats.fallbacks,
		poolHits = stats.poolHits,
		poolMisses = stats.poolMisses,
		active = ps.active,
		idle = ps.idle,
	}
end

return VfxShells
