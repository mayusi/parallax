--!strict
-- rojo_emitter.luau — thin Roblox Rojo `.model.json` instance emission builders for compiled UI trees.
-- Keeps all Roblox/Rojo serialization details isolated behind kit/engines/roblox/ui/ so future
-- Godot/Unity/Unreal emitters can share the same engine-agnostic kit/core/ui/ core.

local RojoEmitter = {}

export type StrokeOpts = {
	name: string?,
	color: { number },
	thickness: number?,
	transparency: number?,
	mode: string?,
	children: { any }?,
}

export type GradientOpts = {
	name: string?,
	color: any?,
	transparency: any?,
	rotation: number?,
	offset: { number }?,
}

export type ListLayoutOpts = {
	name: string?,
	dir: string?,
	gap: number?,
	sortOrder: string?,
	hAlign: string?,
	vAlign: string?,
	wraps: boolean?,
	hFlex: string?,
	vFlex: string?,
	lineAlign: string?,
}

export type GridLayoutOpts = {
	name: string?,
	cellW: number,
	cellH: number,
	gap: number?,
	gapX: number?,
	gapY: number?,
	sortOrder: string?,
	hAlign: string?,
}

export type FlexItemOpts = {
	name: string?,
	mode: string,
	grow: number?,
	shrink: number?,
	lineAlign: string?,
}

export type DragDetectorOpts = {
	name: string?,
	style: string?,
	axis: { number }?,
	response: string?,
}

export type ShadowOpts = {
	name: string?,
	blur: number,
	offsetX: number,
	offsetY: number,
	spread: number,
	color: { number },
	transparency: number,
	mode: string?,
}

local function roundPx(v: number): number
	return math.floor(v + 0.5)
end

-- Primitive Rojo property value wrappers
function RojoEmitter.color3(rgb: { number }): { Color3: { number } }
	return { Color3 = rgb }
end

function RojoEmitter.udim(scale: number, offset: number): { UDim: { number } }
	return { UDim = { scale, roundPx(offset) } }
end

function RojoEmitter.udim2(x: { number }, y: { number }): { UDim2: { { number } } }
	return { UDim2 = { { x[1], roundPx(x[2]) }, { y[1], roundPx(y[2]) } } }
end

function RojoEmitter.vec2(x: number, y: number): { Vector2: { number } }
	return { Vector2 = { x, y } }
end

function RojoEmitter.vec3(v: { number }): { Vector3: { number } }
	return { Vector3 = v }
end

function RojoEmitter.rect(l: number, t: number, r: number, b: number): { Rect: { { number } } }
	return { Rect = { { l, t }, { r, b } } }
end

function RojoEmitter.colorSeq(a: { number }, b: { number }): any
	return { ColorSequence = { keypoints = { { time = 0, color = a }, { time = 1, color = b } } } }
end

function RojoEmitter.colorSeqStops(keypoints: { { time: number, color: { number } } }): any
	return { ColorSequence = { keypoints = keypoints } }
end

function RojoEmitter.numberSeq(points: { { number } }): any
	local kp = {}
	for _, p in points do
		table.insert(kp, { time = p[1], value = p[2], envelope = 0 })
	end
	return { NumberSequence = { keypoints = kp } }
end

-- Encode a plain Luau map into a Rojo Attributes property value (returns nil if empty)
function RojoEmitter.attrs(map: { [string]: any }): any?
	if next(map) == nil then
		return nil
	end
	local typed: { [string]: any } = {}
	for k, v in map do
		typed[k] = if type(v) == "number"
			then { Float64 = v }
			elseif type(v) == "boolean" then { Bool = v }
			else { String = tostring(v) }
	end
	return { Attributes = typed }
end

-- Generic Rojo instance node builder (omits Children when empty so Luau tables never serialize as {})
function RojoEmitter.node(
	name: string,
	className: string,
	properties: { [string]: any }?,
	children: { any }?
): { [string]: any }
	return {
		Name = name,
		ClassName = className,
		Properties = properties,
		Children = if children and #children > 0 then children else nil,
	}
end

-- UI modifier / constraint / layout instance builders
function RojoEmitter.corner(radiusPx: number, name: string?): { [string]: any }
	return RojoEmitter.node(name or "Corner", "UICorner", {
		CornerRadius = RojoEmitter.udim(0, radiusPx),
	})
end

function RojoEmitter.stroke(opts: StrokeOpts): { [string]: any }
	return RojoEmitter.node(opts.name or "Stroke", "UIStroke", {
		Color = RojoEmitter.color3(opts.color),
		Thickness = opts.thickness or 1.5,
		Transparency = opts.transparency or 0,
		ApplyStrokeMode = opts.mode or "Border",
	}, opts.children)
end

function RojoEmitter.gradient(opts: GradientOpts): { [string]: any }
	local props: { [string]: any } = {}
	if opts.color ~= nil then
		props.Color = opts.color
	end
	if opts.transparency ~= nil then
		props.Transparency = opts.transparency
	end
	if opts.rotation ~= nil then
		props.Rotation = opts.rotation
	end
	if opts.offset ~= nil then
		props.Offset = RojoEmitter.vec2(opts.offset[1], opts.offset[2])
	end
	return RojoEmitter.node(opts.name or "Gradient", "UIGradient", props)
end

function RojoEmitter.padding(
	pxOrSides: number | { top: number?, bottom: number?, left: number?, right: number? },
	name: string?
): { [string]: any }
	if type(pxOrSides) == "table" then
		return RojoEmitter.node(name or "Padding", "UIPadding", {
			PaddingTop = RojoEmitter.udim(0, pxOrSides.top or 0),
			PaddingBottom = RojoEmitter.udim(0, pxOrSides.bottom or 0),
			PaddingLeft = RojoEmitter.udim(0, pxOrSides.left or 0),
			PaddingRight = RojoEmitter.udim(0, pxOrSides.right or 0),
		})
	end
	local p = RojoEmitter.udim(0, tonumber(pxOrSides) or 0)
	return RojoEmitter.node(name or "Padding", "UIPadding", {
		PaddingTop = p,
		PaddingBottom = p,
		PaddingLeft = p,
		PaddingRight = p,
	})
end

function RojoEmitter.listLayout(opts: ListLayoutOpts): { [string]: any }
	local props: { [string]: any } = {
		FillDirection = opts.dir or "Vertical",
		Padding = RojoEmitter.udim(0, opts.gap or 8),
		SortOrder = opts.sortOrder or "LayoutOrder",
	}
	if opts.hAlign ~= nil then
		props.HorizontalAlignment = opts.hAlign
	end
	if opts.vAlign ~= nil then
		props.VerticalAlignment = opts.vAlign
	end
	if opts.wraps then
		props.Wraps = true
	end
	if opts.hFlex ~= nil then
		props.HorizontalFlex = opts.hFlex
	end
	if opts.vFlex ~= nil then
		props.VerticalFlex = opts.vFlex
	end
	if opts.lineAlign ~= nil then
		props.ItemLineAlignment = opts.lineAlign
	end
	return RojoEmitter.node(opts.name or "Layout", "UIListLayout", props)
end

function RojoEmitter.gridLayout(opts: GridLayoutOpts): { [string]: any }
	local gx = if opts.gapX ~= nil then opts.gapX else (opts.gap or 8)
	local gy = if opts.gapY ~= nil then opts.gapY else (opts.gap or 8)
	return RojoEmitter.node(opts.name or "Layout", "UIGridLayout", {
		CellSize = { UDim2 = { { 0, opts.cellW }, { 0, opts.cellH } } },
		CellPadding = RojoEmitter.udim2({ 0, gx }, { 0, gy }),
		SortOrder = opts.sortOrder or "LayoutOrder",
		HorizontalAlignment = opts.hAlign or "Center",
	})
end

function RojoEmitter.flexItem(opts: FlexItemOpts): { [string]: any }
	local props: { [string]: any } = {
		FlexMode = opts.mode,
	}
	if opts.grow ~= nil then
		props.GrowRatio = opts.grow
	end
	if opts.shrink ~= nil then
		props.ShrinkRatio = opts.shrink
	end
	if opts.lineAlign ~= nil then
		props.ItemLineAlignment = opts.lineAlign
	end
	return RojoEmitter.node(opts.name or "Flex", "UIFlexItem", props)
end

function RojoEmitter.dragDetector(opts: DragDetectorOpts): { [string]: any }
	local props: { [string]: any } = {
		DragStyle = tostring(opts.style or "TranslatePlane"),
	}
	if type(opts.axis) == "table" and type(opts.axis[1]) == "number" and type(opts.axis[2]) == "number" then
		props.DragAxis = RojoEmitter.vec2(opts.axis[1], opts.axis[2])
	end
	if type(opts.response) == "string" then
		props.ResponseStyle = opts.response
	end
	return RojoEmitter.node(opts.name or "Drag", "UIDragDetector", props)
end

function RojoEmitter.aspectRatio(ratio: number, name: string?): { [string]: any }
	return RojoEmitter.node(name or "Aspect", "UIAspectRatioConstraint", {
		AspectRatio = ratio,
	})
end

function RojoEmitter.scale(scaleVal: number, name: string?): { [string]: any }
	return RojoEmitter.node(name or "Scale", "UIScale", {
		Scale = scaleVal,
	})
end

function RojoEmitter.shadow(opts: ShadowOpts): { [string]: any }
	return RojoEmitter.node(opts.name or "Shadow", "UIShadow", {
		BlurRadius = RojoEmitter.udim(0, opts.blur),
		Offset = RojoEmitter.udim2({ 0, opts.offsetX }, { 0, opts.offsetY }),
		Spread = RojoEmitter.udim2({ 0, opts.spread }, { 0, opts.spread }),
		Color = RojoEmitter.color3(opts.color),
		Transparency = opts.transparency,
		Mode = opts.mode or "Shape",
	})
end

function RojoEmitter.screenGui(props: { [string]: any }, children: { any }): { [string]: any }
	return {
		ClassName = "ScreenGui",
		Properties = props,
		Children = children,
	}
end

function RojoEmitter.worldGui(className: string, props: { [string]: any }, children: { any }): { [string]: any }
	return {
		ClassName = className,
		Properties = props,
		Children = children,
	}
end

return RojoEmitter
