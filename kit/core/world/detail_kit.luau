-- detail_kit.luau — Reusable high-detail architectural blueprint generators:
--   - truss_bridge: steel I-beam girders, Warren diagonal bracing, diamond-plate deck, curbs, stanchions, conduits
--   - console_bank: curved multi-panel workstation with beveled desk, rear spine, monitor bezels, per-panel HUD meshes, SurfaceLight
--   - vitrine: stepped plinth, steel mullions, inset glass panes, downlight halo + SpotLight, optional interior display mesh
-- Pure Luau (100% generic, zero IP, zero Z-fighting, R6+R15 clearance aware).

local WorldMath = require("./math")

local M = {}

local function rotateLocal(lx: number, ly: number, lz: number, r: { { number } }): { number }
	return {
		r[1][1] * lx + r[1][2] * ly + r[1][3] * lz,
		r[2][1] * lx + r[2][2] * ly + r[2][3] * lz,
		r[3][1] * lx + r[3][2] * ly + r[3][3] * lz,
	}
end

local function worldPoint(
	ox: number,
	oy: number,
	oz: number,
	lx: number,
	ly: number,
	lz: number,
	r: { { number } }
): { number }
	local v = rotateLocal(lx, ly, lz, r)
	return { ox + v[1], oy + v[2], oz + v[3] }
end

-- ---------------------------------------------------------------- truss_bridge
function M.truss_bridge(ctx: any, path: string, spec: any): boolean
	local add, between, err = ctx.add, ctx.between, ctx.err
	if type(spec.from) ~= "table" or type(spec.to) ~= "table" then
		err(path, 'truss_bridge needs "from": [x, z] and "to": [x, z]')
		return false
	end
	if type(spec.mat) ~= "string" then
		err(path, 'truss_bridge needs "mat" (palette entry)')
		return false
	end
	local fx, fz = spec.from[1], spec.from[2]
	local tx, tz = spec.to[1], spec.to[2]
	local dx, dz = tx - fx, tz - fz
	local len = math.sqrt(dx * dx + dz * dz)
	if len < 2 then
		err(path, "truss_bridge span length must be >= 2 studs")
		return false
	end

	local y = spec.y or 0
	local width = math.max(5.0, spec.width or 8.0) -- >= 5 studs keeps R6 & R15 clear
	local deckT = spec.thickness or 0.7
	local trussDepth = math.max(1.2, spec.trussDepth or 3.0)
	local bayLen = math.max(4.0, spec.bayLength or 8.0)
	local railH = spec.railHeight or 3.6
	local deckMat = spec.deckMat or spec.mat
	local steelMat = spec.mat
	local accentMat = spec.accentMat or steelMat
	local wantRails = spec.rails ~= false
	local wantConduits = spec.conduits ~= false

	local yaw = math.deg(math.atan2(-dz, dx))
	local r = WorldMath.rotation({ 0, yaw, 0 })
	local mx, mz = (fx + tx) / 2, (fz + tz) / 2

	-- 1. Walkable bridge deck (top surface sits cleanly at y)
	add(path, { name = "TrussDeck", mat = deckMat }, { len, deckT, width }, { mx, y - deckT / 2, mz }, r)

	-- 2. Side curbs + steel I-beam girders (offset cleanly outside deck edge to guarantee zero Z-fighting)
	local sideOff = width / 2 + 0.34
	local curbW = 0.56
	local curbH = 0.42
	local webT = 0.24
	local flangeW = 0.58
	local flangeT = 0.24
	local upperChordY = y - deckT - flangeT / 2 - 0.04
	local lowerChordY = y - deckT - trussDepth
	local webH = math.max(0.4, (upperChordY - flangeT / 2) - (lowerChordY + flangeT / 2) - 0.04)

	local bays = math.max(2, math.floor(len / bayLen + 0.5))
	local stepX = len / bays

	for _, side in { -1, 1 } do
		local lz = side * sideOff
		-- Edge curb rising above deck
		add(
			path,
			{ name = "BridgeCurb", mat = accentMat },
			{ len - 0.08, curbH, curbW },
			worldPoint(mx, y + curbH / 2 + 0.02, mz, 0, 0, lz, r),
			r
		)
		-- Upper I-beam flange
		add(
			path,
			{ name = "GirderTopFlange", mat = steelMat, collide = false },
			{ len - 0.04, flangeT, flangeW },
			worldPoint(mx, upperChordY, mz, 0, 0, lz, r),
			r
		)
		-- Lower I-beam flange
		add(
			path,
			{ name = "GirderBottomFlange", mat = steelMat, collide = false },
			{ len - 0.04, flangeT, flangeW },
			worldPoint(mx, lowerChordY, mz, 0, 0, lz, r),
			r
		)
		-- Perforated side stiffener plates at bridge ends
		for _, endSign in { -1, 1 } do
			local ex = endSign * (len / 2 - 0.4)
			add(
				path,
				{ name = "EndStiffener", mat = steelMat, collide = false },
				{ 0.5, webH, webT },
				worldPoint(mx, (upperChordY + lowerChordY) / 2, mz, ex, 0, lz, r),
				r
			)
		end

		-- Warren diagonal truss struts along every bay
		for b = 0, bays - 1 do
			local x0 = -len / 2 + b * stepX
			local x1 = x0 + stepX
			local pTop0 = worldPoint(mx, upperChordY - flangeT / 2, mz, x0 + 0.15, 0, lz, r)
			local pBot0 = worldPoint(mx, lowerChordY + flangeT / 2, mz, x0 + 0.15, 0, lz, r)
			local pTop1 = worldPoint(mx, upperChordY - flangeT / 2, mz, x1 - 0.15, 0, lz, r)
			local pBot1 = worldPoint(mx, lowerChordY + flangeT / 2, mz, x1 - 0.15, 0, lz, r)
			-- Vertical node post
			between(path, { name = "TrussPost", mat = steelMat, collide = false }, pBot0, pTop0, 0.14)
			-- Alternating Warren diagonals
			if b % 2 == 0 then
				between(path, { name = "TrussDiag", mat = accentMat, collide = false }, pBot0, pTop1, 0.12)
			else
				between(path, { name = "TrussDiag", mat = accentMat, collide = false }, pTop0, pBot1, 0.12)
			end
		end
		-- Final end node post
		local pTopEnd = worldPoint(mx, upperChordY - flangeT / 2, mz, len / 2 - 0.15, 0, lz, r)
		local pBotEnd = worldPoint(mx, lowerChordY + flangeT / 2, mz, len / 2 - 0.15, 0, lz, r)
		between(path, { name = "TrussPost", mat = steelMat, collide = false }, pBotEnd, pTopEnd, 0.14)

		-- Stanchion railings cleanly outside walkable width
		if wantRails then
			local railZ = side * (width / 2 + 0.42)
			for b = 0, bays do
				local rx = -len / 2 + b * stepX
				add(
					path,
					{ name = "RailPost", mat = steelMat, collide = false },
					{ 0.24, railH - curbH - 0.04, 0.24 },
					worldPoint(mx, y + curbH + (railH - curbH) / 2 + 0.04, mz, rx, 0, railZ, r),
					r
				)
			end
			-- Top handrail
			add(
				path,
				{ name = "HandrailTop", mat = accentMat, collide = false },
				{ len + 0.2, 0.2, 0.28 },
				worldPoint(mx, y + railH + 0.12, mz, 0, 0, railZ, r),
				r
			)
			-- Mid safety bar
			add(
				path,
				{ name = "HandrailMid", mat = steelMat, collide = false },
				{ len - 0.1, 0.14, 0.16 },
				worldPoint(mx, y + railH * 0.56, mz, 0, 0, railZ, r),
				r
			)
		end
	end

	-- 3. Transverse under-deck cross-beams at every bay node
	local crossSpan = width + 0.12
	for b = 0, bays do
		local cx = -len / 2 + b * stepX
		add(
			path,
			{ name = "CrossBeam", mat = steelMat, collide = false },
			{ 0.36, 0.36, crossSpan },
			worldPoint(mx, lowerChordY + 0.24, mz, cx, 0, 0, r),
			r
		)
	end

	-- 4. Industrial under-deck conduit pipes
	if wantConduits then
		local pipeY = y - deckT - 0.58
		for _, side in { -1, 1 } do
			local pz = side * (width * 0.26)
			local a = worldPoint(mx, pipeY, mz, -len / 2 + 0.3, 0, pz, r)
			local b = worldPoint(mx, pipeY, mz, len / 2 - 0.3, 0, pz, r)
			between(path, { name = "ConduitPipe", mat = accentMat, collide = false }, a, b, 0.18)
		end
	end

	-- 5. Optional under-deck architectural light fixtures
	if type(spec.underLights) == "table" then
		local ul = spec.underLights
		local lightCount = math.max(1, math.floor(len / 20))
		for k = 1, lightCount do
			local lx = -len / 2 + (k / (lightCount + 1)) * len
			add(path, {
				name = "BridgeLight",
				mat = ul.mat or accentMat,
				collide = false,
				light = {
					type = ul.type or "point",
					color = ul.color or { 160, 210, 255 },
					range = ul.range or 22,
					brightness = ul.brightness or 1.4,
					shadows = ul.shadows == true,
				},
			}, { 1.2, 0.22, 0.5 }, worldPoint(mx, lowerChordY - 0.22, mz, lx, 0, 0, r), r)
		end
	end

	return true
end

-- ---------------------------------------------------------------- console_bank
function M.console_bank(ctx: any, path: string, spec: any): boolean
	local add, err, placeMesh, meshReg = ctx.add, ctx.err, ctx.placeMesh, ctx.meshReg
	if type(spec.center) ~= "table" or #spec.center < 3 then
		err(path, 'console_bank needs "center": [x, y, z]')
		return false
	end
	if type(spec.mat) ~= "string" then
		err(path, 'console_bank needs "mat" (palette entry)')
		return false
	end

	local cx, cy, cz = spec.center[1], spec.center[2], spec.center[3]
	local baseYaw = spec.yaw or 0
	local panels = math.max(1, math.floor(spec.panels or 5))
	local panelW = math.max(2.0, spec.panelWidth or 4.2)
	local panelH = math.max(1.8, spec.panelHeight or 3.4)
	local arcDeg = spec.arcDeg or 48
	local radius = math.max(panelW * 1.5, spec.radius or 14.0)
	local deskH = spec.deskHeight or 3.1
	local deskD = spec.deskDepth or 3.2
	local frameMat = spec.mat
	local deskMat = spec.deskMat or frameMat
	local accentMat = spec.accentMat or frameMat
	local screenMat = spec.screenMat or accentMat
	local screenMeshes = if type(spec.screenMeshes) == "table" then spec.screenMeshes else nil
	local tierRows = math.max(1, math.min(2, math.floor(spec.rows or 1)))

	local rBase = WorldMath.rotation({ 0, baseYaw, 0 })
	local midIdx = (panels + 1) / 2
	local stepDeg = if panels > 1 then arcDeg / (panels - 1) else 0
	local screenIdx = 1

	for i = 1, panels do
		local rel = i - midIdx
		local segYawDeg = -rel * stepDeg
		local segRad = math.rad(rel * stepDeg)

		-- Place panels on a gentle concave arc facing +Z (toward the operator at +Z)
		local lx, lz
		if math.abs(arcDeg) < 0.5 then
			lx = rel * (panelW + 0.35)
			lz = 0
		else
			lx = math.sin(segRad) * radius
			lz = (1 - math.cos(segRad)) * radius
		end

		local segYaw = baseYaw + segYawDeg
		local rSeg = WorldMath.rotation({ 0, segYaw, 0 })
		local pOrigin = worldPoint(cx, cy, cz, lx, 0, lz, rBase)
		local segW = panelW - 0.14

		-- Lower cabinet plinth (recessed slightly from desk front)
		add(
			path,
			{ name = "ConsolePlinth", mat = frameMat },
			{ segW - 0.24, deskH - 0.36, deskD - 0.9 },
			worldPoint(pOrigin[1], cy + (deskH - 0.36) / 2, pOrigin[3], 0, 0, -0.35, rSeg),
			rSeg
		)
		-- Main beveled desk top
		add(
			path,
			{ name = "ConsoleDesk", mat = deskMat },
			{ segW, 0.28, deskD },
			worldPoint(pOrigin[1], cy + deskH - 0.14, pOrigin[3], 0, 0, 0, rSeg),
			rSeg
		)
		-- Angled control / keyboard wedge deck
		add(
			path,
			{ name = "ControlDeck", mat = accentMat, shape = "Wedge", collide = false },
			{ segW - 0.5, 0.38, 1.25 },
			worldPoint(pOrigin[1], cy + deskH + 0.21, pOrigin[3], 0, 0, 0.25, rSeg),
			rSeg
		)

		-- Rear structural monitor spine riser (positioned cleanly behind desk back face to prevent coplanar z-fighting)
		local spineH = deskH + panelH * tierRows + 1.4
		local spineZ = -deskD / 2 - 0.34
		add(
			path,
			{ name = "ConsoleRiser", mat = frameMat },
			{ 0.52, spineH, 0.48 },
			worldPoint(pOrigin[1], cy + spineH / 2, pOrigin[3], 0, 0, spineZ, rSeg),
			rSeg
		)

		-- Monitor tiers (1 or 2 stacked rows)
		for row = 1, tierRows do
			local monCenterY = cy + deskH + 0.75 + (row - 1) * (panelH + 0.48) + panelH / 2
			local monZ = -deskD / 2 + 0.45
			-- Solid mounting arm linking MonitorBezel directly into ConsoleRiser
			add(
				path,
				{ name = "MonitorArm", mat = frameMat },
				{ 0.38, 0.42, 0.72 },
				worldPoint(pOrigin[1], monCenterY, pOrigin[3], 0, 0, (spineZ + monZ) / 2, rSeg),
				rSeg
			)
			-- Outer dark bezel housing
			add(
				path,
				{ name = "MonitorBezel", mat = frameMat },
				{ panelW - 0.18, panelH + 0.26, 0.36 },
				worldPoint(pOrigin[1], monCenterY, pOrigin[3], 0, 0, monZ, rSeg),
				rSeg
			)
			-- Top glare hood visor
			add(
				path,
				{ name = "MonitorVisor", mat = accentMat, collide = false },
				{ panelW - 0.14, 0.16, 0.62 },
				worldPoint(pOrigin[1], monCenterY + panelH / 2 + 0.22, pOrigin[3], 0, 0, monZ + 0.18, rSeg),
				rSeg
			)

			local meshName = if screenMeshes then screenMeshes[screenIdx] else nil
			screenIdx += 1

			local screenPos = worldPoint(pOrigin[1], monCenterY, pOrigin[3], 0, 0, monZ + 0.24, rSeg)
			if meshName and meshReg[meshName] then
				placeMesh(
					path,
					meshName,
					screenPos[1],
					monCenterY - (panelH - 0.24) / 2,
					screenPos[3],
					panelH - 0.24,
					segYaw,
					false,
					screenMat
				)
			else
				local isCenter = (row == 1) and (i == math.floor(midIdx + 0.5))
				local lightSpec = nil
				if isCenter and spec.light ~= false then
					local lcfg = if type(spec.light) == "table" then spec.light else {}
					lightSpec = {
						type = lcfg.type or "surface",
						face = lcfg.face or "Front",
						color = lcfg.color or { 95, 195, 255 },
						range = lcfg.range or 26,
						brightness = lcfg.brightness or 2.2,
						shadows = lcfg.shadows == true,
					}
				end
				add(path, {
					name = "MonitorScreen",
					mat = screenMat,
					collide = false,
					light = lightSpec,
				}, { panelW - 0.52, panelH - 0.26, 0.1 }, screenPos, rSeg)
			end
		end
	end

	-- If screenMeshes replaced the center panel's part, still emit the console SurfaceLight cleanly without blocking displays
	if screenMeshes and spec.light ~= false then
		local lcfg = if type(spec.light) == "table" then spec.light else {}
		local lightPos = worldPoint(cx, cy + deskH + panelH * tierRows + 0.9, cz, 0, 0, -deskD / 2 + 0.8, rBase)
		add(path, {
			name = "ConsoleLightBar",
			mat = accentMat,
			transparency = 1,
			collide = false,
			light = {
				type = lcfg.type or "surface",
				face = lcfg.face or "Front",
				color = lcfg.color or { 95, 195, 255 },
				range = lcfg.range or 28,
				brightness = lcfg.brightness or 2.4,
				shadows = lcfg.shadows == true,
			},
		}, { panelW * 0.7, 0.18, 0.18 }, lightPos, rBase)
	end

	return true
end

-- ---------------------------------------------------------------- vitrine
function M.vitrine(ctx: any, path: string, spec: any): boolean
	local add, err, placeMesh, meshReg = ctx.add, ctx.err, ctx.placeMesh, ctx.meshReg
	if type(spec.center) ~= "table" or #spec.center < 3 then
		err(path, 'vitrine needs "center": [x, y, z]')
		return false
	end
	if type(spec.mat) ~= "string" or type(spec.glassMat) ~= "string" then
		err(path, 'vitrine needs "mat" and "glassMat" (palette entries)')
		return false
	end

	local cx, cy, cz = spec.center[1], spec.center[2], spec.center[3]
	local yaw = spec.yaw or 0
	local radius = math.max(1.8, spec.radius or 3.6)
	local totalH = math.max(5.0, spec.height or 11.5)
	local baseH = math.max(0.8, spec.baseHeight or 1.4)
	local capH = math.max(0.6, spec.capHeight or 1.0)
	local sides = math.max(4, math.min(12, math.floor(spec.sides or 8)))
	local metalMat = spec.mat
	local glassMat = spec.glassMat
	local accentMat = spec.accentMat or metalMat
	local haloMat = spec.haloMat or accentMat
	local glassCollide = spec.collide ~= false

	local rBase = WorldMath.rotation({ 0, yaw, 0 })
	local chamberH = math.max(2.0, totalH - baseH - capH)

	-- 1. Stepped circular plinth (Cylinder in Roblox has axis along X, rotated 90 deg about Z to stand upright)
	local cylRot = WorldMath.rotation({ 0, yaw, 90 })
	local step1H = baseH * 0.36
	local step2H = baseH - step1H - 0.04
	add(
		path,
		{ name = "VitrineBaseOuter", mat = metalMat, shape = "Cylinder" },
		{ step1H, (radius + 0.65) * 2, (radius + 0.65) * 2 },
		{ cx, cy + step1H / 2, cz },
		cylRot
	)
	add(
		path,
		{ name = "VitrinePedestal", mat = accentMat, shape = "Cylinder" },
		{ step2H, radius * 2, radius * 2 },
		{ cx, cy + step1H + step2H / 2 + 0.02, cz },
		cylRot
	)

	-- 2. Vertical corner mullions + neatly inset architectural thin glass panels
	local mullionR = radius - 0.14
	local mullionSize = 0.24
	local paneT = 0.10
	local sideChord = 2 * mullionR * math.sin(math.pi / sides)
	local paneW = math.max(0.4, sideChord - mullionSize - 0.12)
	local apothem = mullionR * math.cos(math.pi / sides)
	local chamberMidY = cy + baseH + chamberH / 2

	for k = 0, sides - 1 do
		local aCorner = (k / sides) * 2 * math.pi + math.pi / sides
		local mx = math.cos(aCorner) * mullionR
		local mz = math.sin(aCorner) * mullionR
		local mYaw = yaw - math.deg(aCorner)
		add(
			path,
			{ name = "VitrineMullion", mat = metalMat, collide = glassCollide },
			{ mullionSize, chamberH - 0.06, mullionSize },
			worldPoint(cx, chamberMidY, cz, mx, 0, mz, rBase),
			WorldMath.rotation({ 0, mYaw, 0 })
		)

		local aFace = ((k + 0.5) / sides) * 2 * math.pi + math.pi / sides
		local px = math.cos(aFace) * apothem
		local pz = math.sin(aFace) * apothem
		local faceYaw = yaw - math.deg(aFace) + 90
		add(
			path,
			{ name = "VitrineGlass", mat = glassMat, collide = glassCollide },
			{ paneW, chamberH - 0.14, paneT },
			worldPoint(cx, chamberMidY, cz, px, 0, pz, rBase),
			WorldMath.rotation({ 0, faceYaw, 0 })
		)
	end

	-- 3. Top canopy crown + recessed downlight halo + SpotLight
	local capBottomY = cy + baseH + chamberH + 0.02
	add(
		path,
		{ name = "VitrineCanopy", mat = metalMat, shape = "Cylinder" },
		{ capH * 0.65, (radius + 0.45) * 2, (radius + 0.45) * 2 },
		{ cx, capBottomY + capH * 0.325, cz },
		cylRot
	)
	add(
		path,
		{ name = "VitrineCrown", mat = accentMat, shape = "Cylinder" },
		{ capH * 0.32, (radius * 0.78) * 2, (radius * 0.78) * 2 },
		{ cx, capBottomY + capH * 0.65 + capH * 0.16 + 0.02, cz },
		cylRot
	)

	local spotSpec = nil
	if spec.spotLight ~= false then
		local sl = if type(spec.spotLight) == "table" then spec.spotLight else {}
		spotSpec = {
			type = "spot",
			face = "Bottom",
			color = sl.color or { 195, 225, 255 },
			range = sl.range or math.max(16, totalH + 6),
			brightness = sl.brightness or 3.2,
			angle = sl.angle or 54,
			shadows = sl.shadows == true,
		}
	end
	add(path, {
		name = "VitrineHalo",
		mat = haloMat,
		shape = "Cylinder",
		collide = false,
		light = spotSpec,
	}, { 0.16, (radius * 0.62) * 2, (radius * 0.62) * 2 }, { cx, capBottomY - 0.12, cz }, cylRot)

	-- 4. Optional interior hero display mesh standing cleanly on top of the plinth
	if type(spec.displayMesh) == "string" and spec.displayMesh ~= "" then
		if meshReg[spec.displayMesh] then
			local dispH = spec.displayHeight or (chamberH * 0.84)
			local dispYaw = yaw + (spec.displayYaw or 0)
			placeMesh(path, spec.displayMesh, cx, cy + baseH, cz, dispH, dispYaw, false, spec.displayMat or accentMat)
		else
			err(path .. ".displayMesh", `unknown world mesh "{spec.displayMesh}"`)
			return false
		end
	end

	return true
end

M.HANDLERS = {
	truss_bridge = M.truss_bridge,
	console_bank = M.console_bank,
	vitrine = M.vitrine,
}

return M
