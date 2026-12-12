--!strict
-- UiArchetypes.luau — Pure-Luau math + guarded Roblox runtime binders for Parallax UI v10's 6 AAA archetypes:
--   1. radial     — polar-projected pie/weapon wheel (radialAngle, radialPositions, bindRadial)
--   2. skilltree  — pan/zoom node graph with cubic Bézier Path2D edges (skilltreeBezier, bindSkilltree)
--   3. card       — cursor-tracking multi-layer parallax foil card (cardTiltOffset, bindCardTilt)
--   4. drum       — mechanical rolling digit odometer with carry physics (drumDigits, bindDrum)
--   5. slider / draggable — native UIDragDetector track/thumb slider & snap-group drag (sliderNormalize, bindSlider, bindDrag)
--   6. inspect3d  — interactive ViewportFrame 3D model orbit + turntable (bindInspect3d)
--
-- All math helpers are 100% pure Luau (zero Roblox DataModel required; specced directly in Lune).
-- Runtime binders guard Roblox service lookups lazily so they are safe to require in Lune and clean in Studio.

local UiArchetypes = {}

export type RadialSlot = {
	x: number,
	y: number,
	deg: number,
}

export type CardTiltResult = {
	dx: number,
	dy: number,
	rot: number,
	foilOffset: number,
}

export type DrumColumn = {
	digit: number,
	carry: number,
}

-- ------------------------------------------------------------------ pure math (Lune-testable)

-- Given a pointer or thumbstick offset (dx, dy) from the wheel center (screen space: +X right, +Y down) and `count`
-- slices starting at `startDeg` (default -90 = 12 o'clock, clockwise), returns the 1-based slice index or nil inside
-- the center deadzone (default 12 px).
function UiArchetypes.radialAngle(dx: number, dy: number, count: number, deadzone: number?, startDeg: number?): number?
	local n = math.floor(count)
	if n < 1 then
		return nil
	end
	local dz = if type(deadzone) == "number" then math.max(0, deadzone) else 12
	local dist = math.sqrt(dx * dx + dy * dy)
	if dist < dz or dist <= 1e-9 then
		return nil
	end
	local start = if type(startDeg) == "number" then startDeg else -90
	local step = 360 / n
	local deg = math.deg(math.atan2(dy, dx))
	-- Shift by half a wedge so slice 1 is centered on `start`
	local rel = (deg - (start - step / 2)) % 360
	local idx = math.floor(rel / step) % n + 1
	return idx
end

-- Polar coordinates for `count` evenly spaced radial slots on a circle of `radius` starting at `startDeg` (default -90).
function UiArchetypes.radialPositions(count: number, radius: number, startDeg: number?): { RadialSlot }
	local out: { RadialSlot } = {}
	local n = math.floor(count)
	if n < 1 then
		return out
	end
	local start = if type(startDeg) == "number" then startDeg else -90
	local step = 360 / n
	for i = 1, n do
		local deg = start + (i - 1) * step
		local rad = math.rad(deg)
		table.insert(out, {
			x = math.cos(rad) * radius,
			y = math.sin(rad) * radius,
			deg = deg,
		})
	end
	return out
end

-- Smooth cubic Bézier polyline from p0 = {x0, y0} to p1 = {x1, y1} for skill-tree node links.
-- Uses tangent handles aligned along the dominant axis so horizontal trees branch sideways and vertical trees flow down.
function UiArchetypes.skilltreeBezier(p0: { number }, p1: { number }, steps: number?): { { number } }
	local n = math.max(2, math.floor(steps or 12))
	local x0, y0 = p0[1], p0[2]
	local x1, y1 = p1[1], p1[2]
	local dx, dy = x1 - x0, y1 - y0
	local c0x: number, c0y: number, c1x: number, c1y: number
	if math.abs(dx) >= math.abs(dy) then
		c0x, c0y = x0 + dx * 0.5, y0
		c1x, c1y = x1 - dx * 0.5, y1
	else
		c0x, c0y = x0, y0 + dy * 0.5
		c1x, c1y = x1, y1 - dy * 0.5
	end
	local out: { { number } } = {}
	for i = 0, n do
		local t = i / n
		local u = 1 - t
		local u2, u3 = u * u, u * u * u
		local t2, t3 = t * t, t * t * t
		local bx = u3 * x0 + 3 * u2 * t * c0x + 3 * u * t2 * c1x + t3 * x1
		local by = u3 * y0 + 3 * u2 * t * c0y + 3 * u * t2 * c1y + t3 * y1
		table.insert(out, { bx, by })
	end
	return out
end

-- Parallax depth shift, card roll angle, and foil gradient sweep offset for normalized cursor coordinates nx, ny in [-1, 1].
function UiArchetypes.cardTiltOffset(
	nx: number,
	ny: number,
	depth: number,
	maxShift: number?,
	maxTilt: number?
): CardTiltResult
	local cx = math.clamp(nx, -1, 1)
	local cy = math.clamp(ny, -1, 1)
	local shift = if type(maxShift) == "number" then maxShift else 10
	local tilt = if type(maxTilt) == "number" then maxTilt else 12
	return {
		dx = cx * depth * shift,
		dy = cy * depth * shift,
		rot = math.clamp(cx * tilt, -math.abs(tilt), math.abs(tilt)),
		foilOffset = math.clamp(cx * 0.75 + cy * 0.25, -1, 1),
	}
end

-- Mechanical odometer columns (most-significant index 1 .. least-significant index `cols`).
-- Each column carries its current integer `digit` (0..9) and fractional `carry` (0..1) rolling toward (digit + 1) % 10.
-- Higher columns only carry when every lower column is sitting at 9 (authentic mechanical ratchet carry).
function UiArchetypes.drumDigits(value: number, cols: number): { DrumColumn }
	local n = math.max(1, math.floor(cols))
	local v = math.max(0, value)
	local intPart = math.floor(v)
	local fracPart = v - intPart
	local out: { DrumColumn } = table.create(n)
	local place = 1
	for p = 0, n - 1 do
		local idx = n - p
		local digit = math.floor(intPart / place) % 10
		local carry = 0
		if p == 0 or (intPart % place) == (place - 1) then
			carry = fracPart
		end
		out[idx] = { digit = digit, carry = carry }
		place *= 10
	end
	return out
end

-- Convert a horizontal pixel offset `px` along a track of width `trackW` into a clamped, optionally stepped (value, ratio).
function UiArchetypes.sliderNormalize(
	px: number,
	trackW: number,
	minV: number,
	maxV: number,
	step: number?
): (number, number)
	local span = maxV - minV
	if span == 0 then
		return minV, 0
	end
	local ratio = if trackW > 0 then math.clamp(px / trackW, 0, 1) else 0
	local raw = minV + ratio * span
	if type(step) == "number" and step > 0 then
		local snapped = minV + math.floor((raw - minV) / step + 0.5) * step
		local lo, hi = math.min(minV, maxV), math.max(minV, maxV)
		snapped = math.clamp(snapped, lo, hi)
		-- Clean floating-point representation noise (e.g. 0.30000000000000004 -> 0.3)
		snapped = math.floor(snapped * 1e9 + 0.5) / 1e9
		local snappedRatio = math.clamp((snapped - minV) / span, 0, 1)
		return snapped, snappedRatio
	end
	return raw, ratio
end

-- ------------------------------------------------------------------ guarded Roblox helpers

local function noop() end

local function getService(name: string): any?
	local ok, svc = pcall(function()
		return (game :: any):GetService(name)
	end)
	return if ok then svc else nil
end

local function isReducedMotion(): boolean
	local gs = getService("GuiService")
	if not gs then
		return false
	end
	local ok, v = pcall(function()
		return (gs :: any).ReducedMotionEnabled
	end)
	return ok and v == true
end

local function attrNum(inst: any, key: string, default: number): number
	local ok, v = pcall(function()
		return inst:GetAttribute(key)
	end)
	return if ok and type(v) == "number" then v else default
end

local function attrStr(inst: any, key: string, default: string): string
	local ok, v = pcall(function()
		return inst:GetAttribute(key)
	end)
	return if ok and type(v) == "string" then v else default
end

local function attrBool(inst: any, key: string, default: boolean): boolean
	local ok, v = pcall(function()
		return inst:GetAttribute(key)
	end)
	return if ok and type(v) == "boolean" then v else default
end

local function disconnectAll(conns: { any })
	for _, c in conns do
		pcall(function()
			c:Disconnect()
		end)
	end
	table.clear(conns)
end

-- ------------------------------------------------------------------ runtime binders (delegated from Ui.luau)

-- Radial / Pie Wheel binder: tracks pointer angle & gamepad thumbstick around `node`, expands hovered slice,
-- updates `Center` readout, and fires `onPick(index, item)` on click/confirm.
function UiArchetypes.bindRadial(node: any, items: { any }?, onPick: ((number, any) -> ())?): () -> ()
	if not node then
		return noop
	end
	local uis = getService("UserInputService")
	local tweenSvc = getService("TweenService")
	local httpSvc = getService("HttpService")
	if not uis then
		return noop
	end

	local list: { any } = {}
	if type(items) == "table" and #items > 0 then
		list = items
	else
		local raw = attrStr(node, "Kit_RadialSlices", "")
		if raw ~= "" and httpSvc then
			local ok, decoded = pcall(function()
				return httpSvc:JSONDecode(raw)
			end)
			if ok and type(decoded) == "table" then
				list = decoded
			end
		end
	end

	local slots: { any } = {}
	for i = 1, math.max(#list, 12) do
		local s = node:FindFirstChild(`Slice_{i}`)
		if s then
			table.insert(slots, s)
		elseif i > #list then
			break
		end
	end
	local count = math.max(#list, #slots)
	if count < 2 then
		return noop
	end

	local deadzone = attrNum(node, "Kit_RadialInnerRadius", 28)
	local activeIdx: number? = attrNum(node, "Kit_RadialActive", 0)
	if activeIdx == 0 then
		activeIdx = nil
	end
	local center = node:FindFirstChild("Center")
	local centerLabel = if center then (center:FindFirstChild("Label") or center) else nil
	local conns: { any } = {}

	local function setActive(idx: number?)
		if activeIdx == idx then
			return
		end
		activeIdx = idx
		node:SetAttribute("Kit_RadialActive", idx or 0)
		local reduce = isReducedMotion()
		for i, slot in slots do
			local isHot = (idx == i)
			local sc = slot:FindFirstChild("KitRadialScale")
			if not sc then
				local ok, made = pcall(Instance.new, "UIScale")
				if ok and made then
					made.Name = "KitRadialScale"
					made.Parent = slot
					sc = made
				end
			end
			if sc then
				local goal = if isHot then 1.12 else 1.0
				if reduce or not tweenSvc then
					sc.Scale = goal
				else
					tweenSvc
						:Create(
							sc,
							TweenInfo.new(0.14, Enum.EasingStyle.Back, Enum.EasingDirection.Out),
							{ Scale = goal }
						)
						:Play()
				end
			end
			local hi = slot:FindFirstChild("Highlight")
			if hi then
				hi.Visible = isHot
			end
		end
		if centerLabel and idx then
			local item = list[idx]
			local txt = if type(item) == "table"
				then tostring(item.label or item.name or `Slice {idx}`)
				elseif type(item) == "string" then item
				else `Slice {idx}`
			pcall(function()
				centerLabel.Text = txt
			end)
		end
	end

	for i, slot in slots do
		if slot:IsA("GuiButton") then
			table.insert(
				conns,
				slot.MouseEnter:Connect(function()
					setActive(i)
				end)
			)
			table.insert(
				conns,
				slot.Activated:Connect(function()
					setActive(i)
					if onPick then
						onPick(i, list[i])
					end
				end)
			)
		end
	end

	table.insert(
		conns,
		uis.InputChanged:Connect(function(input: any)
			if not node.Visible then
				return
			end
			if input.UserInputType == Enum.UserInputType.MouseMovement then
				local ap, as = node.AbsolutePosition, node.AbsoluteSize
				local dx = input.Position.X - (ap.X + as.X * 0.5)
				local dy = input.Position.Y - (ap.Y + as.Y * 0.5)
				if math.abs(dx) <= as.X * 0.65 and math.abs(dy) <= as.Y * 0.65 then
					local idx = UiArchetypes.radialAngle(dx, dy, count, deadzone)
					if idx then
						setActive(idx)
					end
				end
			elseif input.KeyCode == Enum.KeyCode.Thumbstick1 or input.KeyCode == Enum.KeyCode.Thumbstick2 then
				local pos = input.Position
				local idx = UiArchetypes.radialAngle(pos.X * 100, -pos.Y * 100, count, 25)
				if idx then
					setActive(idx)
				end
			end
		end)
	)

	if activeIdx then
		local init = activeIdx
		activeIdx = nil
		setActive(init)
	end

	return function()
		disconnectAll(conns)
	end
end

-- Skill Tree binder: constructs Path2D Bézier links under `Edges`, wires pan detector, and handles node clicks / states.
function UiArchetypes.bindSkilltree(node: any, graph: any?, onUnlock: ((string, string) -> ())?): () -> ()
	if not node then
		return noop
	end
	local conns: { any } = {}
	local edgesFolder = node:FindFirstChild("Edges")
	if edgesFolder then
		for _, edge in edgesFolder:GetChildren() do
			local enc = attrStr(edge, "Kit_Path", "")
			if enc ~= "" then
				pcall(function()
					local p2 = edge:FindFirstChild("KitPath")
					if not p2 then
						p2 = Instance.new("Path2D")
						p2.Name = "KitPath"
						p2.Parent = edge
					end
					local pts = {}
					for pair in string.gmatch(enc, "[^;]+") do
						local sx, sy = string.match(pair, "^([^,]+),([^,]+)$")
						local x, y = tonumber(sx), tonumber(sy)
						if x and y then
							table.insert(pts, Path2DControlPoint.new(UDim2.fromScale(x, y)))
						end
					end
					if #pts >= 2 then
						p2.Thickness = attrNum(edge, "Kit_PathThickness", 3)
						local hexCol = attrStr(edge, "Kit_PathColor", "#4fd8ff")
						if string.sub(hexCol, 1, 1) == "#" then
							p2.Color3 = Color3.fromHex(hexCol)
						end
						p2:SetControlPoints(pts)
					end
				end)
			end
		end
	end

	local nodesHost = node:FindFirstChild("Nodes") or node
	for _, child in nodesHost:GetChildren() do
		local id = attrStr(child, "Kit_NodeId", "")
		if id ~= "" and child:IsA("GuiButton") then
			table.insert(
				conns,
				child.Activated:Connect(function()
					local st = attrStr(child, "Kit_NodeState", "locked")
					if onUnlock then
						onUnlock(id, st)
					end
				end)
			)
		end
	end

	-- Optional graph override for runtime state updates
	if type(graph) == "table" and type(graph.nodes) == "table" then
		for _, nd in graph.nodes do
			if type(nd) == "table" and type(nd.id) == "string" then
				local btn = nodesHost:FindFirstChild(`Node_{nd.id}`)
				if btn and type(nd.state) == "string" then
					btn:SetAttribute("Kit_NodeState", nd.state)
				end
			end
		end
	end

	return function()
		disconnectAll(conns)
	end
end

-- Parallax Foil Card binder: tracks pointer over `node`, shifts depth layers (`Bg`, `Mid`, `Fg`, `Foil`, `Frame`) by
-- `Kit_Depth`, tilts card rotation, and sweeps `Foil`'s `UIGradient.Offset`. Respects `ReducedMotionEnabled`.
function UiArchetypes.bindCardTilt(node: any, opts: { [string]: any }?): () -> ()
	if not node then
		return noop
	end
	local uis = getService("UserInputService")
	local tweenSvc = getService("TweenService")
	if not uis then
		return noop
	end
	local o = opts or {}
	local maxTilt = if type(o.maxTilt) == "number" then o.maxTilt else attrNum(node, "Kit_CardMaxTilt", 12)
	local maxShift = if type(o.parallax) == "number" then o.parallax else attrNum(node, "Kit_CardParallax", 10)
	local baseRot = node.Rotation
	local layerHomes: { { inst: any, depth: number, home: any } } = {}
	local foilGrad: any = nil

	for _, child in node:GetChildren() do
		local depth = child:GetAttribute("Kit_Depth")
		if type(depth) == "number" and child:IsA("GuiObject") then
			table.insert(layerHomes, { inst = child, depth = depth, home = child.Position })
		end
		if child.Name == "Foil" then
			foilGrad = child:FindFirstChildOfClass("UIGradient")
		end
	end

	local hovered = false
	local conns: { any } = {}

	local function apply(nx: number, ny: number)
		if isReducedMotion() then
			return
		end
		local res = UiArchetypes.cardTiltOffset(nx, ny, 1, maxShift, maxTilt)
		node.Rotation = baseRot + res.rot * 0.25
		for _, entry in layerHomes do
			local off = UiArchetypes.cardTiltOffset(nx, ny, entry.depth, maxShift, maxTilt)
			local h = entry.home
			entry.inst.Position = UDim2.new(h.X.Scale, h.X.Offset + off.dx, h.Y.Scale, h.Y.Offset + off.dy)
		end
		if foilGrad then
			foilGrad.Offset = Vector2.new(res.foilOffset, 0)
		end
	end

	local function reset()
		hovered = false
		if tweenSvc and not isReducedMotion() then
			local ti = TweenInfo.new(0.22, Enum.EasingStyle.Quad, Enum.EasingDirection.Out)
			tweenSvc:Create(node, ti, { Rotation = baseRot }):Play()
			for _, entry in layerHomes do
				tweenSvc:Create(entry.inst, ti, { Position = entry.home }):Play()
			end
			if foilGrad then
				tweenSvc:Create(foilGrad, ti, { Offset = Vector2.new(0, 0) }):Play()
			end
		else
			node.Rotation = baseRot
			for _, entry in layerHomes do
				entry.inst.Position = entry.home
			end
			if foilGrad then
				foilGrad.Offset = Vector2.new(0, 0)
			end
		end
	end

	table.insert(
		conns,
		node.MouseEnter:Connect(function()
			hovered = true
		end)
	)
	table.insert(conns, node.MouseLeave:Connect(reset))
	table.insert(
		conns,
		uis.InputChanged:Connect(function(input: any)
			if not hovered or input.UserInputType ~= Enum.UserInputType.MouseMovement then
				return
			end
			local ap, as = node.AbsolutePosition, node.AbsoluteSize
			if as.X <= 0 or as.Y <= 0 then
				return
			end
			local nx = ((input.Position.X - ap.X) / as.X) * 2 - 1
			local ny = ((input.Position.Y - ap.Y) / as.Y) * 2 - 1
			apply(nx, ny)
		end)
	)

	return function()
		disconnectAll(conns)
		reset()
	end
end

-- Mechanical Drum Odometer binder: smoothly rolls `Col_1..N`'s vertical `Strip` using `drumDigits` carry-over physics.
local drumLoops: { [any]: any } = setmetatable({}, { __mode = "k" }) :: any

function UiArchetypes.bindDrum(node: any, value: number?, seconds: number?): () -> ()
	if not node then
		return noop
	end
	local cols = math.max(1, math.floor(attrNum(node, "Kit_DrumDigits", 4)))
	local fromVal = attrNum(node, "Kit_DrumValue", 0)
	local toVal = if type(value) == "number" then value else fromVal
	node:SetAttribute("Kit_DrumValue", toVal)

	local function renderValue(v: number)
		local state = UiArchetypes.drumDigits(v, cols)
		for i = 1, cols do
			local col = node:FindFirstChild(`Col_{i}`)
			local strip = if col then col:FindFirstChild("Strip") else nil
			if strip and strip:IsA("GuiObject") then
				local stepY = state[i].digit + state[i].carry
				-- Strip holds 11 stacked cells (0..9 + wrap 0), each 100% of column height
				strip.Position = UDim2.fromScale(0, -stepY)
			end
		end
	end

	if drumLoops[node] then
		pcall(function()
			drumLoops[node]:Disconnect()
		end)
		drumLoops[node] = nil
	end

	local runSvc = getService("RunService")
	local dur = if type(seconds) == "number" then seconds else 0.45
	if not runSvc or isReducedMotion() or dur <= 0 or math.abs(toVal - fromVal) < 1e-6 then
		renderValue(toVal)
		return noop
	end

	local t0 = os.clock()
	local conn: any
	conn = runSvc.Heartbeat:Connect(function()
		if not node.Parent then
			conn:Disconnect()
			drumLoops[node] = nil
			return
		end
		local k = math.clamp((os.clock() - t0) / dur, 0, 1)
		local eased = 1 - (1 - k) ^ 3
		renderValue(fromVal + (toVal - fromVal) * eased)
		if k >= 1 then
			conn:Disconnect()
			drumLoops[node] = nil
		end
	end)
	drumLoops[node] = conn
	return function()
		if drumLoops[node] == conn then
			conn:Disconnect()
			drumLoops[node] = nil
		end
	end
end

-- Native UIDragDetector draggable container binder: supports snap targets (`Kit_SnapGroup`) and drop callbacks.
function UiArchetypes.bindDrag(node: any, opts: { [string]: any }?): () -> ()
	if not node then
		return noop
	end
	local o = opts or {}
	local snapGroup = if type(o.snapGroup) == "string" then o.snapGroup else attrStr(node, "Kit_SnapGroup", "")
	local det = node:FindFirstChildWhichIsA("UIDragDetector")
	if not det then
		local ok, made = pcall(Instance.new, "UIDragDetector")
		if not ok or not made then
			return noop
		end
		made.Name = "Drag"
		made.DragStyle = Enum.UIDragDetectorDragStyle.TranslatePlane
		made.Parent = node
		det = made
	end
	local conns: { any } = {}
	local startPos = node.Position

	table.insert(
		conns,
		det.DragStart:Connect(function()
			startPos = node.Position
			if type(o.onStart) == "function" then
				o.onStart(node)
			end
		end)
	)
	table.insert(
		conns,
		det.DragEnd:Connect(function()
			local bestTarget: any = nil
			if snapGroup ~= "" and node.Parent then
				local center = node.AbsolutePosition + node.AbsoluteSize * 0.5
				local bestDist = if type(o.snapRadius) == "number" then o.snapRadius else 80
				for _, sib in node.Parent:GetChildren() do
					if sib ~= node and sib:IsA("GuiObject") and attrStr(sib, "Kit_SnapGroup", "") == snapGroup then
						local sc = sib.AbsolutePosition + sib.AbsoluteSize * 0.5
						local d = (center - sc).Magnitude
						if d <= bestDist then
							bestDist = d
							bestTarget = sib
						end
					end
				end
			end
			if bestTarget then
				node.Position = bestTarget.Position
			elseif o.revertOnMiss == true then
				node.Position = startPos
			end
			if type(o.onDrop) == "function" then
				o.onDrop(node, bestTarget)
			end
		end)
	)

	return function()
		disconnectAll(conns)
	end
end

-- Native UIDragDetector slider binder: synchronizes `Thumb`, `Fill`, `Kit_Value`, and `onChange(value, ratio)`.
function UiArchetypes.bindSlider(node: any, minV: number?, maxV: number?, onChange: ((number, number) -> ())?): () -> ()
	if not node then
		return noop
	end
	local lo = if type(minV) == "number" then minV else attrNum(node, "Kit_Min", 0)
	local hi = if type(maxV) == "number" then maxV else attrNum(node, "Kit_Max", 100)
	local stepAttr = attrNum(node, "Kit_Step", 0)
	local step: number? = if stepAttr > 0 then stepAttr else nil
	local track = node:FindFirstChild("Track") or node
	local fill = track:FindFirstChild("Fill")
	local thumb = node:FindFirstChild("Thumb") or track:FindFirstChild("Thumb")
	local valueLabel = node:FindFirstChild("Value")
	local conns: { any } = {}

	local function applyRatio(val: number, ratio: number, notify: boolean)
		node:SetAttribute("Kit_Value", val)
		if fill and fill:IsA("GuiObject") then
			fill.Size = UDim2.fromScale(ratio, 1)
		end
		if thumb and thumb:IsA("GuiObject") then
			thumb.Position = UDim2.fromScale(ratio, 0.5)
		end
		if valueLabel and valueLabel:IsA("TextLabel") then
			valueLabel.Text = tostring(math.floor(val * 100 + 0.5) / 100)
		end
		if notify and onChange then
			onChange(val, ratio)
		end
	end

	local initialVal = attrNum(node, "Kit_Value", lo)
	local initRatio = if hi ~= lo then math.clamp((initialVal - lo) / (hi - lo), 0, 1) else 0
	applyRatio(initialVal, initRatio, false)

	local det = (if thumb then thumb:FindFirstChildWhichIsA("UIDragDetector") else nil)
		or node:FindFirstChildWhichIsA("UIDragDetector")
	if det then
		local function syncFromPointer(inputPos: any)
			local ap, as = track.AbsolutePosition, track.AbsoluteSize
			local px = inputPos.X - ap.X
			local val, ratio = UiArchetypes.sliderNormalize(px, as.X, lo, hi, step)
			applyRatio(val, ratio, true)
		end
		table.insert(conns, det.DragStart:Connect(syncFromPointer))
		table.insert(conns, det.DragContinue:Connect(syncFromPointer))
	end

	return function()
		disconnectAll(conns)
	end
end

-- Interactive 3D Model Inspection ViewportFrame binder: mounts WorldModel + Camera, wires scriptable UIDragDetector
-- orbit + idle turntable spin (paused while dragging, disabled under ReducedMotionEnabled).
function UiArchetypes.bindInspect3d(viewport: any, modelName: string?, opts: { [string]: any }?): () -> ()
	if not viewport then
		return noop
	end
	local rs = getService("ReplicatedStorage")
	local runSvc = getService("RunService")
	local o = opts or {}
	local name = if type(modelName) == "string" and modelName ~= ""
		then modelName
		else attrStr(viewport, "Kit_Model", "")
	local fov = if type(o.fov) == "number" then o.fov else attrNum(viewport, "Kit_Fov", 35)
	local orbitOn = if type(o.orbit) == "boolean" then o.orbit else attrBool(viewport, "Kit_Orbit", true)
	local turntableDeg = if type(o.turntable) == "number" then o.turntable else attrNum(viewport, "Kit_Turntable", 15)

	local conns: { any } = {}
	local world = viewport:FindFirstChildOfClass("WorldModel")
	if not world then
		local ok, wm = pcall(Instance.new, "WorldModel")
		if ok and wm then
			wm.Name = "World"
			wm.Parent = viewport
			world = wm
		end
	end

	local center = Vector3.new(0, 0, 0)
	local dist = 6
	if rs and name ~= "" and world then
		local models = rs:FindFirstChild("KitModels")
		local src = if models then models:FindFirstChild(name) else nil
		if src then
			for _, c in world:GetChildren() do
				c:Destroy()
			end
			local clone = src:Clone()
			clone.Parent = world
			if clone:IsA("Model") then
				local cf, sz = clone:GetBoundingBox()
				center = cf.Position
				dist = math.max(2, sz.Magnitude * 1.6)
			elseif clone:IsA("BasePart") then
				center = clone.Position
				dist = math.max(2, clone.Size.Magnitude * 1.6)
			end
		end
	end

	local cam = viewport:FindFirstChildOfClass("Camera")
	if not cam then
		local ok, made = pcall(Instance.new, "Camera")
		if ok and made then
			made.Name = "InspectCamera"
			made.Parent = viewport
			cam = made
		end
	end
	if not cam then
		return noop
	end
	cam.FieldOfView = fov
	viewport.CurrentCamera = cam

	local yaw, pitch = 0, math.rad(14)
	local held = false
	local startX, startY, fromYaw, fromPitch = 0, 0, 0, 0

	local function updateCamera()
		local rot = CFrame.Angles(0, yaw, 0) * CFrame.Angles(-pitch, 0, 0)
		local eye = center + rot:VectorToWorldSpace(Vector3.new(0, 0, dist))
		cam.CFrame = CFrame.new(eye, center)
	end
	updateCamera()

	if orbitOn then
		local det = viewport:FindFirstChildWhichIsA("UIDragDetector")
		if not det then
			local ok, made = pcall(Instance.new, "UIDragDetector")
			if ok and made then
				made.Name = "Orbit"
				made.DragStyle = Enum.UIDragDetectorDragStyle.Scriptable
				made.Parent = viewport
				det = made
			end
		end
		if det then
			table.insert(
				conns,
				det.DragStart:Connect(function(pos: any)
					held = true
					startX, startY = pos.X, pos.Y
					fromYaw, fromPitch = yaw, pitch
				end)
			)
			table.insert(
				conns,
				det.DragContinue:Connect(function(pos: any)
					yaw = fromYaw - (pos.X - startX) * 0.012
					pitch = math.clamp(fromPitch + (pos.Y - startY) * 0.01, -math.rad(70), math.rad(70))
					updateCamera()
				end)
			)
			table.insert(
				conns,
				det.DragEnd:Connect(function()
					held = false
				end)
			)
		end
	end

	if runSvc and turntableDeg ~= 0 then
		local radPerSec = math.rad(turntableDeg)
		table.insert(
			conns,
			runSvc.Heartbeat:Connect(function(dt: number)
				if not viewport.Parent then
					disconnectAll(conns)
					return
				end
				if not held and not isReducedMotion() then
					yaw += radPerSec * dt
					updateCamera()
				end
			end)
		)
	end

	return function()
		disconnectAll(conns)
	end
end

return UiArchetypes
