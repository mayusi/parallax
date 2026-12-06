-- street_dresser.luau — Pure Luau 2-pass junction-safe, Z-fight-free clustered street vignette dresser.
-- Reserves >= 7.5-stud central footpaths and doorway aprons across ALL intersecting street segments before
-- placing curated vignette clusters, reading shared style palettes and cluster templates from
-- `kit/world/furnish_catalog.json` (with built-in fallback).

local fs = require("@lune/fs")
local serde = require("@lune/serde")

local WorldMath = require("./math")

local StreetDresser = {}

StreetDresser.CATALOG_PATH = "kit/world/furnish_catalog.json"
StreetDresser.MIN_FOOTPATH = 7.5
StreetDresser.ZFIGHT_MIN_GAP = 0.02
StreetDresser.STYLES = {
	"medieval_stone",
	"japanese_timber",
	"cyberpunk_concrete",
	"modern_urban",
	"desert_sandstone",
	"scifi_industrial",
}

export type Rect = { number } -- { x0, z0, x1, z1 }
export type StylePalette = {
	wood: { number },
	metal: { number },
	fabric: { number },
	stone: { number },
	fire: { number },
	mat_wood: string,
	mat_stone: string,
	mat_metal: string,
	mat_fabric: string,
	mat_fire: string,
}
export type StreetDoor = {
	pos: { number },
	width: number?,
}
export type StreetSegment = {
	name: string?,
	from: { number },
	to: { number },
	width: number?,
	y: number?,
	doors: { StreetDoor }?,
}
export type Keepout = {
	name: string,
	rect: Rect,
}
export type StreetPart = {
	name: string,
	pos: { number },
	size: { number },
	rot: { { number } },
	class: string,
	material: string,
	color: { number },
	collide: boolean,
	canQuery: boolean,
	canTouch: boolean,
	castShadow: boolean,
	role: string,
	cluster: string?,
	style: string?,
	propMesh: string?,
	composite: string?,
}
export type DressOpts = {
	style: string?,
	seed: number?,
	footpathWidth: number?,
	catalogPath: string?,
	catalog: any?,
}

local FALLBACK_STYLES: { [string]: StylePalette } = {
	medieval_stone = {
		wood = { 112, 74, 46 },
		metal = { 72, 76, 82 },
		fabric = { 156, 46, 46 },
		stone = { 128, 122, 114 },
		fire = { 255, 148, 62 },
		mat_wood = "WoodPlanks",
		mat_stone = "Cobblestone",
		mat_metal = "Metal",
		mat_fabric = "Fabric",
		mat_fire = "Neon",
	},
	japanese_timber = {
		wood = { 148, 104, 62 },
		metal = { 48, 46, 46 },
		fabric = { 42, 74, 116 },
		stone = { 112, 112, 108 },
		fire = { 255, 178, 86 },
		mat_wood = "Wood",
		mat_stone = "Slate",
		mat_metal = "Metal",
		mat_fabric = "Fabric",
		mat_fire = "Neon",
	},
	cyberpunk_concrete = {
		wood = { 68, 74, 82 },
		metal = { 46, 52, 62 },
		fabric = { 18, 198, 224 },
		stone = { 84, 88, 96 },
		fire = { 0, 232, 255 },
		mat_wood = "Metal",
		mat_stone = "Concrete",
		mat_metal = "Metal",
		mat_fabric = "SmoothPlastic",
		mat_fire = "Neon",
	},
	modern_urban = {
		wood = { 132, 96, 66 },
		metal = { 62, 66, 74 },
		fabric = { 58, 104, 134 },
		stone = { 164, 160, 154 },
		fire = { 255, 224, 156 },
		mat_wood = "Wood",
		mat_stone = "SmoothPlastic",
		mat_metal = "Metal",
		mat_fabric = "Fabric",
		mat_fire = "Neon",
	},
	desert_sandstone = {
		wood = { 126, 86, 52 },
		metal = { 168, 128, 62 },
		fabric = { 184, 84, 42 },
		stone = { 196, 166, 122 },
		fire = { 255, 164, 68 },
		mat_wood = "Wood",
		mat_stone = "Sandstone",
		mat_metal = "Metal",
		mat_fabric = "Fabric",
		mat_fire = "Neon",
	},
	scifi_industrial = {
		wood = { 92, 100, 110 },
		metal = { 64, 72, 82 },
		fabric = { 212, 148, 38 },
		stone = { 114, 122, 132 },
		fire = { 86, 224, 255 },
		mat_wood = "Metal",
		mat_stone = "DiamondPlate",
		mat_metal = "Metal",
		mat_fabric = "SmoothPlastic",
		mat_fire = "Neon",
	},
}

local FALLBACK_PROP_MESHES: { [string]: { mesh: string, composite: string } } = {
	StallCounter = { mesh = "prop_stall_counter", composite = "counter_panel" },
	StallCanopy = { mesh = "prop_stall_canopy", composite = "canopy_cloth" },
	StallCrate = { mesh = "prop_crate", composite = "crate_framed" },
	StreetBench = { mesh = "prop_bench", composite = "bench_slatted" },
	PlanterBox = { mesh = "prop_planter", composite = "planter_rimmed" },
	CargoCrateA = { mesh = "prop_crate", composite = "crate_framed" },
	CargoBarrel = { mesh = "prop_barrel", composite = "cylinder_banded" },
	CargoTarp = { mesh = "prop_tarp", composite = "flat_cloth" },
	LampPost = { mesh = "prop_lamp_post", composite = "lamp_lantern" },
	LampLantern = { mesh = "prop_lantern", composite = "lantern_glow" },
}

local FALLBACK_CLUSTERS = {
	footpath_min_width = 7.5,
	band_margin = 2.4,
	slot_spacing = 22.0,
	cluster_pad = 0.4,
	keepout_pad = 0.1,
	zfight_min_gap = 0.02,
	order = { "market_stall", "seating_nook", "cargo_stack", "lantern_post" },
	clusters = {
		market_stall = {
			{
				name = "StallCounter",
				offset_t = 0.0,
				offset_n = 0.0,
				y_offset = 1.6,
				size = { 5.0, 3.2, 2.2 },
				tone = "wood",
				collide = true,
				cast_shadow = true,
				role = "street_vignette",
			},
			{
				name = "StallCanopy",
				offset_t = 0.0,
				offset_n = 0.0,
				y_offset = 5.6,
				size = { 5.6, 0.3, 3.0 },
				tone = "fabric",
				collide = false,
				cast_shadow = false,
				role = "decor_clutter",
			},
			{
				name = "StallCrate",
				offset_t = 3.8,
				offset_n = 0.0,
				y_offset = 0.8,
				size = { 1.8, 1.6, 1.8 },
				tone = "wood",
				collide = true,
				cast_shadow = true,
				role = "street_vignette",
			},
		},
		seating_nook = {
			{
				name = "StreetBench",
				offset_t = 0.0,
				offset_n = 0.0,
				y_offset = 0.9,
				size = { 4.2, 1.8, 1.6 },
				tone = "wood",
				collide = true,
				cast_shadow = true,
				role = "street_vignette",
			},
			{
				name = "PlanterBox",
				offset_t = 3.4,
				offset_n = 0.0,
				y_offset = 1.0,
				size = { 1.6, 2.0, 1.6 },
				tone = "stone",
				collide = true,
				cast_shadow = true,
				role = "street_vignette",
			},
		},
		cargo_stack = {
			{
				name = "CargoCrateA",
				offset_t = 0.0,
				offset_n = 0.0,
				y_offset = 1.1,
				size = { 2.4, 2.2, 2.4 },
				tone = "wood",
				collide = true,
				cast_shadow = true,
				role = "street_vignette",
			},
			{
				name = "CargoBarrel",
				offset_t = 2.5,
				offset_n = 0.0,
				y_offset = 0.95,
				size = { 1.6, 1.9, 1.6 },
				tone = "metal",
				mat_tone = "wood",
				collide = true,
				cast_shadow = true,
				role = "street_vignette",
			},
			{
				name = "CargoTarp",
				offset_t = 0.0,
				offset_n = 0.0,
				y_offset = 2.31,
				size = { 2.0, 0.14, 2.0 },
				tone = "fabric",
				collide = false,
				cast_shadow = false,
				role = "decor_clutter",
			},
		},
		lantern_post = {
			{
				name = "LampPost",
				offset_t = 0.0,
				offset_n = 0.0,
				y_offset = 5.0,
				size = { 1.0, 10.0, 1.0 },
				tone = "metal",
				collide = true,
				cast_shadow = true,
				role = "street_vignette",
			},
			{
				name = "LampLantern",
				offset_t = 0.0,
				offset_n = 0.0,
				y_offset = 10.45,
				size = { 1.4, 0.8, 1.4 },
				tone = "fire",
				collide = false,
				cast_shadow = false,
				role = "decor_clutter",
			},
		},
	},
}

local FALLBACK_CATALOG = {
	version = "1.0",
	styles = FALLBACK_STYLES,
	prop_meshes = FALLBACK_PROP_MESHES,
	street_clusters = FALLBACK_CLUSTERS,
}

local cachedCatalog: any = nil

local function round3(v: number): number
	return math.floor(v * 1000 + 0.5) / 1000
end

local function cloneColor(c: { number }): { number }
	return { c[1], c[2], c[3] }
end

local function partAabbXZ(part: StreetPart): Rect
	local px, pz = part.pos[1], part.pos[3]
	local sx, sz = part.size[1], part.size[3]
	local r = part.rot or WorldMath.IDENTITY
	local hx = math.abs(r[1][1]) * (sx * 0.5) + math.abs(r[1][3]) * (sz * 0.5)
	local hz = math.abs(r[3][1]) * (sx * 0.5) + math.abs(r[3][3]) * (sz * 0.5)
	return { px - hx, pz - hz, px + hx, pz + hz }
end

local function partAabb3D(part: StreetPart): (number, number, number, number, number, number)
	local xz = partAabbXZ(part)
	local py, hy = part.pos[2], part.size[2] * 0.5
	return xz[1], py - hy, xz[2], xz[3], py + hy, xz[4]
end

local function rectsOverlap(a: Rect, b: Rect, pad: number?): boolean
	local p = pad or 0.0
	return (a[1] < b[3] + p) and (a[3] > b[1] - p) and (a[2] < b[4] + p) and (a[4] > b[2] - p)
end

-- Check whether two 3D AABBs overlap or sit closer than minGap along one axis while overlapping on the other two.
local function zfightPair(a: StreetPart, b: StreetPart, minGap: number): (boolean, string?, number?)
	local ax0, ay0, az0, ax1, ay1, az1 = partAabb3D(a)
	local bx0, by0, bz0, bx1, by1, bz1 = partAabb3D(b)

	local gx = math.max(ax0 - bx1, bx0 - ax1)
	local gy = math.max(ay0 - by1, by0 - ay1)
	local gz = math.max(az0 - bz1, bz0 - az1)

	-- Strictly separated by >= minGap on at least one axis -> safe from both overlap and Z-fighting
	if gx >= minGap - 1e-6 or gy >= minGap - 1e-6 or gz >= minGap - 1e-6 then
		return false, nil, nil
	end

	-- Otherwise overlapping in 3D or within minGap on all 3 axes (coplanar face touch)
	if gx >= gy and gx >= gz then
		return true, "x", gx
	elseif gy >= gx and gy >= gz then
		return true, "y", gy
	end
	return true, "z", gz
end

local function resolveTone(pal: StylePalette, tone: string, matTone: string?): (string, { number })
	local colorKey = tone
	local matKey = matTone or tone
	local color = (pal :: any)[colorKey] or pal.wood
	local material = "Wood"
	if matKey == "stone" then
		material = pal.mat_stone or "Cobblestone"
	elseif matKey == "metal" then
		material = pal.mat_metal or "Metal"
	elseif matKey == "fabric" or matKey == "cloth" then
		material = pal.mat_fabric or "Fabric"
	elseif matKey == "fire" then
		material = pal.mat_fire or "Neon"
	else
		material = pal.mat_wood or "WoodPlanks"
	end
	return material, cloneColor(color)
end

function StreetDresser.loadCatalog(path: string?): any
	local target = path or StreetDresser.CATALOG_PATH
	if path == nil and cachedCatalog ~= nil then
		return cachedCatalog
	end
	local loaded: any = nil
	local okExists, exists = pcall(fs.isFile, target)
	if okExists and exists then
		local okRead, raw = pcall(fs.readFile, target)
		if okRead and type(raw) == "string" then
			local okDec, decoded = pcall(serde.decode, "json", raw)
			if okDec and type(decoded) == "table" then
				loaded = decoded
			end
		end
	end
	local catalog = loaded or FALLBACK_CATALOG
	if path == nil then
		cachedCatalog = catalog
	end
	return catalog
end

function StreetDresser.palette(style: string?, catalog: any?): StylePalette
	local cat = catalog or StreetDresser.loadCatalog()
	local styles = if type(cat) == "table" and type(cat.styles) == "table" then cat.styles else FALLBACK_STYLES
	local key = if type(style) == "string" and styles[style] then style else "medieval_stone"
	return styles[key] or FALLBACK_STYLES.medieval_stone
end

function StreetDresser.verifyClearance(
	parts: { StreetPart },
	keepouts: { Keepout }
): {
	passed: boolean,
	violations: { { part: string, pos: { number }, keepout: string } },
}
	local violations = {}
	for _, p in parts do
		if p.collide ~= false then
			local prect = partAabbXZ(p)
			for _, k in keepouts do
				if rectsOverlap(prect, k.rect, -1e-4) then
					table.insert(violations, {
						part = p.name,
						pos = p.pos,
						keepout = k.name,
					})
				end
			end
		end
	end
	return { passed = #violations == 0, violations = violations }
end

function StreetDresser.verifyZFight(
	parts: { StreetPart },
	minGap: number?
): {
	passed: boolean,
	violations: { { a: string, b: string, axis: string, gap: number } },
}
	local gapThreshold = minGap or StreetDresser.ZFIGHT_MIN_GAP
	local violations = {}
	for i = 1, #parts do
		for j = i + 1, #parts do
			local bad, axis, gap = zfightPair(parts[i], parts[j], gapThreshold)
			if bad then
				table.insert(violations, {
					a = parts[i].name,
					b = parts[j].name,
					axis = axis or "y",
					gap = round3(gap or 0),
				})
			end
		end
	end
	return { passed = #violations == 0, violations = violations }
end

local function segmentIntersection2D(
	ax: number,
	az: number,
	bx: number,
	bz: number,
	cx: number,
	cz: number,
	dx: number,
	dz: number
): (boolean, number, number)
	local r1x, r1z = bx - ax, bz - az
	local r2x, r2z = dx - cx, dz - cz
	local denom = r1x * r2z - r1z * r2x
	if math.abs(denom) < 1e-6 then
		return false, 0, 0
	end
	local qpx, qpz = cx - ax, cz - az
	local t = (qpx * r2z - qpz * r2x) / denom
	local u = (qpx * r1z - qpz * r1x) / denom
	if t >= -0.05 and t <= 1.05 and u >= -0.05 and u <= 1.05 then
		return true, ax + t * r1x, az + t * r1z
	end
	return false, 0, 0
end

local function makePart(
	name: string,
	pos: { number },
	size: { number },
	yaw: number,
	material: string,
	color: { number },
	collide: boolean,
	castShadow: boolean,
	role: string,
	cluster: string,
	styleName: string,
	propMeshes: any
): StreetPart
	local meshInfo = if type(propMeshes) == "table" then propMeshes[name] else nil
	local isClutter = (role == "decor_clutter") or not collide
	local finalCollide = if isClutter then false else collide
	local finalShadow = if isClutter then false else castShadow
	return {
		name = name,
		pos = { round3(pos[1]), round3(pos[2]), round3(pos[3]) },
		size = { round3(size[1]), round3(size[2]), round3(size[3]) },
		rot = WorldMath.turnMatrix(yaw),
		class = "Part",
		material = material,
		color = color,
		collide = finalCollide,
		canQuery = finalCollide,
		canTouch = finalCollide,
		castShadow = finalShadow,
		role = role,
		cluster = cluster,
		style = styleName,
		propMesh = if type(meshInfo) == "table" then meshInfo.mesh else nil,
		composite = if type(meshInfo) == "table" then meshInfo.composite else nil,
	}
end

function StreetDresser.dress(
	segments: { StreetSegment },
	optsOrStyle: (DressOpts | string)?,
	seedArg: number?,
	footpathArg: number?
): {
	style: string,
	parts: { StreetPart },
	keepouts: { Keepout },
	clearance: { passed: boolean, violations: { any } },
	zfight: { passed: boolean, violations: { any } },
}
	local opts: DressOpts = if type(optsOrStyle) == "table"
		then optsOrStyle
		else {
			style = if type(optsOrStyle) == "string" then optsOrStyle else nil,
			seed = seedArg,
			footpathWidth = footpathArg,
		}

	local catalog = opts.catalog or StreetDresser.loadCatalog(opts.catalogPath)
	local stylesTbl = if type(catalog.styles) == "table" then catalog.styles else FALLBACK_STYLES
	local styleName = if type(opts.style) == "string" and stylesTbl[opts.style] then opts.style else "medieval_stone"
	local pal = StreetDresser.palette(styleName, catalog)
	local clusterCfg = if type(catalog.street_clusters) == "table" then catalog.street_clusters else FALLBACK_CLUSTERS
	local propMeshes = if type(catalog.prop_meshes) == "table" then catalog.prop_meshes else FALLBACK_PROP_MESHES

	local minFoot = clusterCfg.footpath_min_width or StreetDresser.MIN_FOOTPATH
	local footpathWidth = math.max(minFoot, opts.footpathWidth or minFoot)
	local halfFoot = footpathWidth * 0.5
	local bandMargin = clusterCfg.band_margin or 2.4
	local slotSpacing = clusterCfg.slot_spacing or 22.0
	local clusterPad = clusterCfg.cluster_pad or 0.4
	local keepoutPad = clusterCfg.keepout_pad or 0.1
	local zfightGap = clusterCfg.zfight_min_gap or StreetDresser.ZFIGHT_MIN_GAP

	local clusterOrder: { string } = clusterCfg.order or FALLBACK_CLUSTERS.order
	local clusterDefs: { [string]: { any } } = clusterCfg.clusters or FALLBACK_CLUSTERS.clusters

	local rng = WorldMath.lcg(opts.seed or 1)

	local parts: { StreetPart } = {}
	local keepouts: { Keepout } = {}
	local placedRects: { Rect } = {}

	-- Pass 1: reserve ALL street footpaths, intersecting junctions, and doorway aprons BEFORE placing any prop.
	local segGeom: { any } = {}
	for sidx, seg in segments or {} do
		local a, b = seg.from, seg.to
		local width = seg.width or 20.0
		local y = seg.y or 0.0
		local ax, az = a[1], a[#a]
		local bx, bz = b[1], b[#b]
		local dx, dz = bx - ax, bz - az
		local length = math.sqrt(dx * dx + dz * dz)
		if length >= 6.0 and width > halfFoot * 2.0 + 3.0 then
			local tx, tz = dx / length, dz / length
			local nx, nz = -tz, tx
			local yaw = math.deg(math.atan2(-tz, tx))

			-- Dense keepout coverage along centerline (step <= halfFoot) so no gaps occur on straight or diagonal lanes
			local stepSize = math.min(4.0, halfFoot)
			local steps = math.max(2, math.ceil(length / stepSize))
			for k = 0, steps do
				local t = k / steps
				local px, pz = ax + dx * t, az + dz * t
				table.insert(keepouts, {
					name = `footpath_{sidx}_{k}`,
					rect = { px - halfFoot, pz - halfFoot, px + halfFoot, pz + halfFoot },
				})
			end

			for didx, door in seg.doors or {} do
				local dp = door.pos
				local dw = door.width or 5.0
				local pad = dw * 0.5 + 1.5
				local dpx, dpz = dp[1], dp[#dp]
				table.insert(keepouts, {
					name = `street_{sidx}_door_{didx}`,
					rect = { dpx - pad, dpz - pad, dpx + pad, dpz + pad },
				})
			end

			table.insert(segGeom, {
				sidx = sidx,
				width = width,
				y = y,
				ax = ax,
				az = az,
				bx = bx,
				bz = bz,
				length = length,
				tx = tx,
				tz = tz,
				nx = nx,
				nz = nz,
				yaw = yaw,
			})
		end
	end

	-- Explicit junction keepouts wherever two segments cross or meet
	for i = 1, #segGeom do
		for j = i + 1, #segGeom do
			local sa, sb = segGeom[i], segGeom[j]
			local hit, ix, iz = segmentIntersection2D(sa.ax, sa.az, sa.bx, sa.bz, sb.ax, sb.az, sb.bx, sb.bz)
			if hit then
				local jPad = halfFoot + 1.0
				table.insert(keepouts, {
					name = `junction_{sa.sidx}_{sb.sidx}`,
					rect = { ix - jPad, iz - jPad, ix + jPad, iz + jPad },
				})
			end
		end
	end

	-- Pass 2: place clustered vignettes along outer edges clear of every junction, doorway, and existing prop.
	local bandOffset = halfFoot + bandMargin
	for _, sg in segGeom do
		if bandOffset + 1.8 <= sg.width * 0.5 then
			local nSlots = math.max(1, math.floor(sg.length / slotSpacing))
			for slot = 0, nSlots - 1 do
				local sDist = (slot + 0.5) * (sg.length / nSlots)
				local sideSgn = if slot % 2 == 0 then -1.0 else 1.0
				local cx = sg.ax + sg.tx * sDist + sg.nx * sideSgn * bandOffset
				local cz = sg.az + sg.tz * sDist + sg.nz * sideSgn * bandOffset
				local jitter = if rng() < 0.5 then 0 else 1
				local kindIdx = ((slot + sg.sidx + jitter) % #clusterOrder) + 1
				local kind = clusterOrder[kindIdx]
				local templates = clusterDefs[kind] or {}
				local cname = `{kind}_{sg.sidx}_{slot}`

				local cands: { StreetPart } = {}
				for _, tpl in templates do
					local offT = tpl.offset_t or 0.0
					local offN = tpl.offset_n or 0.0
					local px = cx + sg.tx * offT + sg.nx * sideSgn * offN
					local pz = cz + sg.tz * offT + sg.nz * sideSgn * offN
					local py = sg.y + (tpl.y_offset or (tpl.size[2] * 0.5))
					local mat, col = resolveTone(pal, tpl.tone or "wood", tpl.mat_tone)
					local part = makePart(
						tpl.name,
						{ px, py, pz },
						tpl.size,
						sg.yaw,
						mat,
						col,
						tpl.collide ~= false,
						tpl.cast_shadow ~= false,
						tpl.role or "street_vignette",
						cname,
						styleName,
						propMeshes
					)
					table.insert(cands, part)
				end

				-- Verify colliding parts clear of all keepouts & placed clusters, AND all parts Z-fight-free
				local colRects: { Rect } = {}
				local ok = #cands > 0
				for i, p in cands do
					if p.collide then
						local cr = partAabbXZ(p)
						table.insert(colRects, cr)
						for _, k in keepouts do
							if rectsOverlap(cr, k.rect, keepoutPad) then
								ok = false
								break
							end
						end
						if ok then
							for _, pr in placedRects do
								if rectsOverlap(cr, pr, clusterPad) then
									ok = false
									break
								end
							end
						end
					end
					if ok then
						for _, existing in parts do
							local bad = zfightPair(p, existing, zfightGap)
							if bad then
								ok = false
								break
							end
						end
					end
					if ok then
						for j = 1, i - 1 do
							local bad = zfightPair(p, cands[j], zfightGap)
							if bad then
								ok = false
								break
							end
						end
					end
					if not ok then
						break
					end
				end

				if ok then
					for _, p in cands do
						table.insert(parts, p)
					end
					for _, cr in colRects do
						table.insert(placedRects, cr)
					end
				end
			end
		end
	end

	local clearance = StreetDresser.verifyClearance(parts, keepouts)
	local zfight = StreetDresser.verifyZFight(parts, zfightGap)
	return {
		style = styleName,
		parts = parts,
		keepouts = keepouts,
		clearance = clearance,
		zfight = zfight,
	}
end

return StreetDresser
