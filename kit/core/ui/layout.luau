--!strict
-- layout.luau — pure engine-agnostic size/position expression parsing, HUD slot & anchor presets,
-- responsive `at.<vp>` override merging/scaling, and safe-inset box math.
-- Zero Roblox or Rojo instance coupling.

local Layout = {}

export type Axis = { number } -- { scale, offset }
export type Pair = { Axis } -- { xAxis, yAxis }
export type RectBox = { x: number, y: number, w: number, h: number, x0: number, y0: number, x1: number, y1: number }

Layout.MARGIN = 24
Layout.TOPBAR_CLEARANCE = 72

Layout.ANCHORS = {
	topleft = { 0, 0 },
	top = { 0.5, 0 },
	topright = { 1, 0 },
	left = { 0, 0.5 },
	center = { 0.5, 0.5 },
	right = { 1, 0.5 },
	bottomleft = { 0, 1 },
	bottom = { 0.5, 1 },
	bottomright = { 1, 1 },
} :: { [string]: { number } }

-- HUD conventions: margins keep clear of screen edges; topLeft starts below Roblox top-bar buttons (260x58 px).
local M = Layout.MARGIN
Layout.SLOTS = {
	topLeft = { anchor = "topleft", pos = { M, Layout.TOPBAR_CLEARANCE } },
	top = { anchor = "top", pos = { "50%", M } },
	topRight = { anchor = "topright", pos = { `100%-{M}`, M } },
	left = { anchor = "left", pos = { M, "50%" } },
	center = { anchor = "center", pos = { "50%", "50%" } },
	right = { anchor = "right", pos = { `100%-{M}`, "50%" } },
	bottomLeft = { anchor = "bottomleft", pos = { M, `100%-{M}` } },
	bottom = { anchor = "bottom", pos = { "50%", `100%-{M}` } },
	bottomRight = { anchor = "bottomright", pos = { `100%-{M}`, `100%-{M}` } },
} :: { [string]: { anchor: string, pos: { any } } }

Layout.VIEWPORTS = {
	phone = true,
	tablet = true,
	desktop = true,
} :: { [string]: boolean }

-- "50%" -> { 0.5, 0 }; 120 -> { 0, 120 }; "100%-24" -> { 1, -24 } (hug an edge with a pixel margin)
function Layout.parseAxis(v: any): Axis?
	if type(v) == "number" then
		return { 0, v }
	end
	if type(v) == "string" then
		local pct, off = string.match(v, "^(%-?[%d%.]+)%%%s*([%+%-]%s*[%d%.]+)$")
		if pct and off then
			local pctNum = tonumber(pct)
			local offNum = tonumber((string.gsub(off, "%s", "")))
			if pctNum and offNum then
				return { pctNum / 100, offNum }
			end
		end
		local pctOnly = tonumber(string.match(v, "^(%-?[%d%.]+)%%$"))
		if pctOnly then
			return { pctOnly / 100, 0 }
		end
	end
	return nil
end

-- Parse a 2-element [x, y] size or position expression into {{sx, ox}, {sy, oy}}.
-- When roundOffset is true (default), pixel offsets are rounded to whole integers.
function Layout.parsePair(v: any, default: { any }?, roundOffset: boolean?): (Pair?, string?)
	local pair = if v ~= nil then v else default
	if type(pair) ~= "table" or #pair ~= 2 then
		return nil, 'must be [x, y] — numbers are pixels, "50%" is a fraction of the parent'
	end
	local x, y = Layout.parseAxis(pair[1]), Layout.parseAxis(pair[2])
	if not x or not y then
		return nil, 'each value must be a number (pixels), "N%" or "N%-px" / "N%+px"'
	end
	if roundOffset ~= false then
		x[2] = math.floor(x[2] + 0.5)
		y[2] = math.floor(y[2] + 0.5)
	end
	return { x, y }, nil
end

function Layout.resolveSlot(slotName: any): ({ anchor: string, pos: { any } }?, string?)
	if type(slotName) == "string" and Layout.SLOTS[slotName] then
		return Layout.SLOTS[slotName], nil
	end
	return nil, "slot must be topLeft | top | topRight | left | center | right | bottomLeft | bottom | bottomRight"
end

function Layout.resolveAnchor(anchorName: any): ({ number }?, string?)
	if type(anchorName) == "string" and Layout.ANCHORS[anchorName] then
		return Layout.ANCHORS[anchorName], nil
	end
	return nil, "anchor must be center | top | bottom | left | right | topleft | ... "
end

-- Evaluate a parsed size + position + anchor against a reference viewport (refW x refH)
function Layout.resolveRect(sizePair: Pair, posPair: Pair, anchor: { number }?, refW: number, refH: number): RectBox
	local w = sizePair[1][1] * refW + sizePair[1][2]
	local h = sizePair[2][1] * refH + sizePair[2][2]
	local ax = if anchor then anchor[1] else 0
	local ay = if anchor then anchor[2] else 0
	local x0 = posPair[1][1] * refW + posPair[1][2] - ax * w
	local y0 = posPair[2][1] * refH + posPair[2][2] - ay * h
	return {
		x = x0,
		y = y0,
		w = w,
		h = h,
		x0 = x0,
		y0 = y0,
		x1 = x0 + w,
		y1 = y0 + h,
	}
end

-- Safe-inset box math: inset can be a uniform number (px), { x, y }, { top, right, bottom, left },
-- or a keyed table { top?, right?, bottom?, left? }. Clamps safely so w >= 0 and h >= 0.
function Layout.safeInsetBox(viewportW: number, viewportH: number, inset: any): RectBox
	local top, right, bottom, left = 0, 0, 0, 0
	if type(inset) == "number" then
		top, right, bottom, left = inset, inset, inset, inset
	elseif type(inset) == "table" then
		if inset.top ~= nil or inset.right ~= nil or inset.bottom ~= nil or inset.left ~= nil then
			top = tonumber(inset.top) or 0
			right = tonumber(inset.right) or 0
			bottom = tonumber(inset.bottom) or 0
			left = tonumber(inset.left) or 0
		elseif #inset == 2 then
			local ix = tonumber(inset[1]) or 0
			local iy = tonumber(inset[2]) or 0
			left, right = ix, ix
			top, bottom = iy, iy
		elseif #inset == 4 then
			top = tonumber(inset[1]) or 0
			right = tonumber(inset[2]) or 0
			bottom = tonumber(inset[3]) or 0
			left = tonumber(inset[4]) or 0
		end
	end
	local x0 = math.max(0, left)
	local y0 = math.max(0, top)
	local x1 = math.max(x0, viewportW - math.max(0, right))
	local y1 = math.max(y0, viewportH - math.max(0, bottom))
	return {
		x = x0,
		y = y0,
		w = x1 - x0,
		h = y1 - y0,
		x0 = x0,
		y0 = y0,
		x1 = x1,
		y1 = y1,
	}
end

-- Check whether `rect` fits cleanly inside `container` (with optional pixel tolerance)
function Layout.isInsideBox(rect: RectBox, container: RectBox, tol: number?): boolean
	local eps = tol or 0
	return rect.x0 >= container.x0 - eps
		and rect.y0 >= container.y0 - eps
		and rect.x1 <= container.x1 + eps
		and rect.y1 <= container.y1 + eps
end

-- HUD center-blocking check (1280x720 normalized space): returns true if a non-fullscreen box
-- overlaps the central 20% action zone [0.4, 0.6] x [0.4, 0.6].
function Layout.blocksCenter(sizePair: Pair, posPair: Pair, anchor: { number }?): boolean
	local w = sizePair[1][1] + sizePair[1][2] / 1280
	local h = sizePair[2][1] + sizePair[2][2] / 720
	local ax = if anchor then anchor[1] else 0
	local ay = if anchor then anchor[2] else 0
	local x0 = posPair[1][1] + posPair[1][2] / 1280 - ax * w
	local y0 = posPair[2][1] + posPair[2][2] / 720 - ay * h
	return w < 0.95 and h < 0.95 and x0 < 0.6 and x0 + w > 0.4 and y0 < 0.6 and y0 + h > 0.4
end

-- True when a container spans the full screen so child % coordinates remain screen fractions
function Layout.spansScreen(sizePair: Pair?): boolean
	if sizePair == nil then
		return true
	end
	return sizePair[1][1] >= 0.95
		and sizePair[2][1] >= 0.95
		and math.abs(sizePair[1][2]) < 40
		and math.abs(sizePair[2][2]) < 40
end

-- Merge inherited viewport scale multipliers with a node's own `at.<vp>.scale`
function Layout.mergeAtScale(
	parentAtScale: { [string]: number },
	nodeAt: any,
	path: string,
	onErr: ((string, string) -> ())?
): { [string]: number }
	local myAtScale: { [string]: number } = table.clone(parentAtScale)
	if type(nodeAt) == "table" then
		for vp, over in nodeAt do
			if type(over) == "table" and over.scale ~= nil then
				if type(over.scale) ~= "number" or over.scale <= 0 or over.scale > 2 then
					if onErr then
						onErr(`{path}.at.{vp}.scale`, "scale must be a number in (0, 2]")
					end
				else
					myAtScale[vp] = (myAtScale[vp] or 1) * over.scale
				end
			end
		end
	end
	return myAtScale
end

-- Compute responsive scaled Size / Position / TextSize override tokens from inherited/own scale multipliers
function Layout.computeScaledAt(
	baseSize: Pair?,
	basePos: Pair?,
	myAtScale: { [string]: number },
	parentAtScale: { [string]: number },
	nodeAt: any,
	textInfo: { text: any, textSize: any, roleSize: number? }?
): { [string]: { string } }
	local scaledAt: { [string]: { string } } = {}
	for vp, k in myAtScale do
		if k ~= 1 and (baseSize or basePos) then
			local over = if type(nodeAt) == "table" and type(nodeAt[vp]) == "table" then nodeAt[vp] else {}
			local parts: { string } = {}
			if baseSize and over.size == nil then
				table.insert(
					parts,
					`Size={baseSize[1][1]},{math.floor(baseSize[1][2] * k + 0.5)},{baseSize[2][1]},{math.floor(
						baseSize[2][2] * k + 0.5
					)}`
				)
			end
			if basePos and over.pos == nil and parentAtScale[vp] ~= nil and parentAtScale[vp] ~= 1 then
				local pk = parentAtScale[vp]
				table.insert(
					parts,
					`Position={basePos[1][1]},{math.floor(basePos[1][2] * pk + 0.5)},{basePos[2][1]},{math.floor(
						basePos[2][2] * pk + 0.5
					)}`
				)
			end
			if over.textSize == nil and textInfo ~= nil and type(textInfo.text) == "string" and textInfo.text ~= "" then
				local ts = tonumber(textInfo.textSize) or textInfo.roleSize
				if ts then
					ts = math.min(ts, 100)
					table.insert(parts, `TextSize={math.max(8, math.floor(ts * k + 0.5))}`)
				end
			end
			if #parts > 0 then
				scaledAt[vp] = parts
			end
		end
	end
	return scaledAt
end

-- Validate and encode a node's `at` block merged with `scaledAt` into deterministic
-- `vp -> "Anchor=...|Position=...|Size=...|TextSize=...|Visible=..."` strings.
function Layout.encodeAtOverrides(
	nodeAt: any,
	scaledAt: { [string]: { string } },
	path: string,
	onErr: ((string, string) -> ())?
): { [string]: string }
	local out: { [string]: string } = {}
	local remaining: { [string]: { string } } = table.clone(scaledAt)
	if nodeAt ~= nil then
		if type(nodeAt) ~= "table" then
			if onErr then
				onErr(
					path .. ".at",
					'at must be {"phone": {"size": [...], "pos": [...], "textSize": n, "visible": false}, "tablet": {...}}'
				)
			end
		else
			for vp, over in nodeAt do
				if not Layout.VIEWPORTS[vp] or type(over) ~= "table" then
					if onErr then
						onErr(path .. ".at." .. tostring(vp), "at keys: phone | tablet | desktop, each an object")
					end
				else
					local parts: { string } = {}
					for k, v in over do
						if k == "size" or k == "pos" then
							local pair, perr = Layout.parsePair(v, { 0, 0 }, true)
							if pair then
								local a, b = pair[1], pair[2]
								table.insert(
									parts,
									`{if k == "size" then "Size" else "Position"}={a[1]},{a[2]},{b[1]},{b[2]}`
								)
							elseif onErr and perr then
								onErr(`{path}.at.{vp}.{k}`, perr)
							end
						elseif k == "textSize" then
							if type(v) ~= "number" or v < 8 or v > 100 then
								if onErr then
									onErr(
										`{path}.at.{vp}.textSize`,
										"textSize must be 8..100 (an at-override cannot scale)"
									)
								end
							else
								table.insert(parts, `TextSize={v}`)
							end
						elseif k == "scale" then
							continue
						elseif k == "visible" then
							table.insert(parts, `Visible={if v then "true" else "false"}`)
						elseif k == "anchor" then
							local a = if type(v) == "string" then Layout.ANCHORS[v] else nil
							if not a then
								if onErr then
									onErr(
										`{path}.at.{vp}.anchor`,
										"anchor must be center | top | bottom | left | right | topleft | ..."
									)
								end
							else
								table.insert(parts, `Anchor={a[1]},{a[2]}`)
							end
						else
							if onErr then
								onErr(
									`{path}.at.{vp}.{tostring(k)}`,
									"at overrides: size, pos, scale, textSize, visible, anchor"
								)
							end
						end
					end
					for _, sp in remaining[vp] or {} do
						table.insert(parts, sp)
					end
					remaining[vp] = nil
					if #parts > 0 then
						table.sort(parts)
						out[vp] = table.concat(parts, "|")
					end
				end
			end
		end
	end
	for vp, parts in remaining do
		local sorted = table.clone(parts)
		table.sort(sorted)
		out[vp] = table.concat(sorted, "|")
	end
	return out
end

return Layout
