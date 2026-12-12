-- StageHelpers (ReplicatedStorage.kit.vfx.StageHelpers) — value evaluation, sequence builders, palette checks,
-- SurfaceAppearance templates, 3D curl noise, view/lit variant pickers, raycast/point/material resolvers, and preload.
local Lighting = game:GetService("Lighting")
local Players = game:GetService("Players")
local Workspace = game:GetService("Workspace")

local VfxStageMath = require("../VfxStageMath")

local StageHelpers = {}

local isSeq = VfxStageMath.isSeq
local numAt = VfxStageMath.numAt

function StageHelpers.rgb(c: any, palette: any): Color3
	return Color3.new(VfxStageMath.rgbRaw(c, palette))
end

local COLOR_KEYS = { color = true, tint = true, fill = true, outline = true, zoomColor = true, streakColor = true }
local paletteChecked: { [any]: boolean } = setmetatable({} :: any, { __mode = "k" })

local function namesIn(v: any, out: { string })
	if type(v) == "string" then
		table.insert(out, v)
	elseif type(v) == "table" then
		for _, x in v do
			namesIn(x, out)
		end
	end
end

function StageHelpers.checkPalette(preset: any, label: string)
	if paletteChecked[preset] then
		return
	end
	paletteChecked[preset] = true
	local palette = if type(preset.palette) == "table" then preset.palette else {}
	local said = {}
	local function walk(node: any, layer: string)
		for k, v in node do
			if COLOR_KEYS[k] then
				local names = {}
				namesIn(v, names)
				for _, n in names do
					if palette[n] == nil and not said[layer .. "\0" .. n] then
						said[layer .. "\0" .. n] = true
						warn(`[VfxStage] {label} layer "{layer}": colour "{n}" is not in the palette (drawn magenta)`)
					end
				end
			elseif k ~= "palette" and type(v) == "table" then
				walk(v, if type(v.name) == "string" then v.name else layer)
			end
		end
	end
	walk(preset, "-")
end

function StageHelpers.colorAt(v: any, u: number, palette: any): Color3
	if v == nil then
		return Color3.new(1, 1, 1)
	end
	if not isSeq(v) then
		return StageHelpers.rgb(v, palette)
	end
	for i = 1, #v - 1 do
		local a, b = v[i], v[i + 1]
		if u <= b[1] then
			local rawK = math.clamp(if b[1] > a[1] then (u - a[1]) / (b[1] - a[1]) else 0, 0, 1)
			local en = if type(a[3]) == "string" then a[3] elseif type(b[3]) == "string" then b[3] else nil
			local k = if en then math.clamp(VfxStageMath.evalEase(rawK, en), 0, 1) else rawK
			return StageHelpers.rgb(a[2], palette):Lerp(StageHelpers.rgb(b[2], palette), k)
		end
	end
	return StageHelpers.rgb(v[#v][2], palette)
end

function StageHelpers.range(v: any, k: number): NumberRange
	if v == nil then
		return NumberRange.new(0)
	end
	if type(v) == "number" then
		return NumberRange.new(v * k)
	end
	return NumberRange.new(v[1] * k, v[2] * k)
end

function StageHelpers.numberSeq(v: any, k: number): NumberSequence
	if type(v) == "number" then
		return NumberSequence.new(v * k)
	end
	local kps = {}
	for _, kp in v do
		local env = if type(kp[3]) == "number" then kp[3] else 0
		table.insert(kps, NumberSequenceKeypoint.new(kp[1], kp[2] * k, env * k))
	end
	return NumberSequence.new(kps)
end

function StageHelpers.colorSeq(v: any, palette: any): ColorSequence
	if not isSeq(v) then
		return ColorSequence.new(StageHelpers.rgb(v or { 255, 255, 255 }, palette))
	end
	local kps = {}
	for _, kp in v do
		table.insert(kps, ColorSequenceKeypoint.new(math.clamp(kp[1], 0, 1), StageHelpers.rgb(kp[2], palette)))
	end
	return ColorSequence.new(kps)
end

StageHelpers.colorSeqOverLength = StageHelpers.colorSeq

function StageHelpers.fadedSeq(v: any, visible: number): NumberSequence
	if v == nil or type(v) == "number" then
		local t = if v == nil then 0 else v
		return NumberSequence.new(1 - (1 - t) * visible)
	end
	local kps = {}
	for _, kp in v do
		table.insert(kps, NumberSequenceKeypoint.new(kp[1], 1 - (1 - kp[2]) * visible))
	end
	return NumberSequence.new(kps)
end

function StageHelpers.softEnds(seq: NumberSequence, se: number): NumberSequence
	if se <= 0 then
		return seq
	end
	local function at(t: number): number
		local kps = seq.Keypoints
		for i = 1, #kps - 1 do
			local a, b = kps[i], kps[i + 1]
			if t <= b.Time then
				local k = if b.Time > a.Time then (t - a.Time) / (b.Time - a.Time) else 0
				return a.Value + (b.Value - a.Value) * k
			end
		end
		return kps[#kps].Value
	end
	local times = { 0, se * 0.5, se, 1 - se, 1 - se * 0.5, 1 }
	for _, kp in seq.Keypoints do
		if kp.Time > se and kp.Time < 1 - se then
			table.insert(times, kp.Time)
		end
	end
	table.sort(times)
	local out = {}
	local last = -1
	for _, t in times do
		if t > last + 1e-4 then
			local e = math.min(1, t / se) * math.min(1, (1 - t) / se)
			e = e * e * (3 - 2 * e)
			table.insert(out, NumberSequenceKeypoint.new(t, 1 - (1 - at(t)) * e))
			last = t
		end
	end
	if #out > 20 then
		local thin = {}
		local step = (#out - 1) / 19
		for i = 0, 19 do
			table.insert(thin, out[math.floor(i * step + 0.5) + 1])
		end
		out = thin
	end
	return NumberSequence.new(out)
end

function StageHelpers.ease(k: number, style: string?): number
	k = math.clamp(k, 0, 1)
	if style == "in" then
		return k * k
	elseif style == "linear" then
		return k
	end
	return 1 - (1 - k) * (1 - k) * (1 - k)
end

function StageHelpers.textureId(textures: any, key: string?): string
	if not key or not textures then
		return ""
	end
	local e = textures[key]
	if type(e) ~= "table" then
		return ""
	end
	if type(e.id) == "string" and e.id ~= "" then
		return e.id
	end
	return e.fallback or ""
end

local surfaceWarned = false

function StageHelpers.resolveCompanionMapIds(
	textures: any,
	key: string?,
	normalKey: string?,
	roughnessKey: string?
): (string, string)
	if type(textures) ~= "table" then
		return "", ""
	end
	local base = if type(key) == "string" then textures[key] else nil
	local normalId = ""
	if type(normalKey) == "string" and normalKey ~= "" then
		normalId = StageHelpers.textureId(textures, normalKey)
	elseif type(base) == "table" and type(base.normalId) == "string" then
		normalId = base.normalId
	end
	local roughnessId = ""
	if type(roughnessKey) == "string" and roughnessKey ~= "" then
		roughnessId = StageHelpers.textureId(textures, roughnessKey)
	elseif type(base) == "table" and type(base.roughnessId) == "string" then
		roughnessId = base.roughnessId
	end
	return normalId, roughnessId
end

function StageHelpers.applySurface(
	mp: MeshPart,
	key: string,
	id: string,
	strength: number,
	textures: any?,
	normalKey: string?,
	roughnessKey: string?
): boolean
	local rs = game:GetService("ReplicatedStorage")
	local presets = rs:FindFirstChild("VfxPresets")
	local folder = (presets and presets:FindFirstChild("_surfaces")) or rs:FindFirstChild("VfxSurfaces")
	local template = folder and folder:FindFirstChild(key)
	local sa: SurfaceAppearance? = nil
	if template and template:IsA("SurfaceAppearance") then
		sa = template:Clone() :: SurfaceAppearance
	else
		local ok, made = pcall(function()
			local s = Instance.new("SurfaceAppearance")
			s.AlphaMode = Enum.AlphaMode.Transparency
			local untyped: any = s
			untyped.ColorMap = id
			s.EmissiveMaskContent = Content.fromUri(id)
			return s
		end)
		if ok then
			sa = made
		elseif not surfaceWarned then
			surfaceWarned = true
			warn(
				`[VfxStage] surface "{key}": no ReplicatedStorage.VfxSurfaces.{key} template and this context cannot set ColorMap — drawing it with TextureID (opaque ground)`
			)
		end
	end
	if not sa then
		return false
	end
	local s = sa :: SurfaceAppearance
	local normalId, roughnessId = StageHelpers.resolveCompanionMapIds(textures, key, normalKey, roughnessKey)
	if normalId ~= "" then
		pcall(function()
			(s :: any).NormalMap = normalId
		end)
	end
	if roughnessId ~= "" then
		pcall(function()
			(s :: any).RoughnessMap = roughnessId
		end)
	end
	pcall(function()
		s.EmissiveStrength = strength
	end)
	s.Parent = mp
	return true
end

function StageHelpers.configureMeshPart(mp: BasePart, el: any, textures: any, parent: Instance)
	mp.Name = el.name or "Mesh"
	mp.Material = (Enum.Material :: any)[if el.toon then "SmoothPlastic" else (el.material or "Neon")]
	mp.Reflectance = if type(el.reflectance) == "number" then el.reflectance else 0
	if el.texture and mp:IsA("MeshPart") then
		local id = StageHelpers.textureId(textures, el.texture)
		local strength = if type(el.surface) == "number" then el.surface else 5
		if
			not (
				el.surface ~= nil
				and id ~= ""
				and StageHelpers.applySurface(
					mp :: MeshPart,
					el.texture,
					id,
					strength,
					textures,
					el.normalTexture,
					el.roughnessTexture
				)
			)
		then
			(mp :: MeshPart).TextureID = id
		end
	end
	mp.Transparency = 1
	mp.Parent = parent
end

local BASE_PIVOT_SHAPES: { [string]: boolean } = {
	tube = true,
	crown = true,
	cone = true,
	spiral = true,
	flame = true,
	tongue = true,
	bolt = true,
	spikes = true,
}

function StageHelpers.defaultPivot(el: any, shape: string): string
	return el.pivot or (if BASE_PIVOT_SHAPES[shape] then "base" else "center")
end

function StageHelpers.updateBuiltMesh(
	built: any,
	el: any,
	age: number,
	u: number,
	flipStart: number,
	sheetFrameFn: (any, number, number, number, number) -> number
)
	local scroll = el.uvScroll
	if scroll then
		built.scroll(Vector2.new(scroll[1] * age, scroll[2] * age))
	end
	if built.deform then
		built.deform(age)
	end
	if built.erode then
		built.erode(u)
	end
	if built.sweep and type(el.sweep) == "table" then
		built.sweep(numAt(el.sweep.tail, u, 0), numAt(el.sweep.head, u, 1))
	end
	local fb = el.flipbook
	if fb then
		local n = ({ ["2x2"] = 2, ["4x4"] = 4, ["8x8"] = 8 })[fb.layout or "4x4"] or 4
		local f = sheetFrameFn(fb, u, age, n * n, flipStart)
		built.cell(f % n, f // n, n, n)
	end
end

function StageHelpers.hash3(i: number, j: number, k: number): number
	local x = math.sin(i * 127.1 + j * 311.7 + k * 74.7) * 43758.5453
	return x - math.floor(x)
end

function StageHelpers.noise3(x: number, y: number, z: number): number
	local i, j, k = math.floor(x), math.floor(y), math.floor(z)
	local fx, fy, fz = x - i, y - j, z - k
	local ux, uy, uz = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy), fz * fz * (3 - 2 * fz)
	local function lerp(a: number, b: number, t: number): number
		return a + (b - a) * t
	end
	local h = StageHelpers.hash3
	local x00 = lerp(h(i, j, k), h(i + 1, j, k), ux)
	local x10 = lerp(h(i, j + 1, k), h(i + 1, j + 1, k), ux)
	local x01 = lerp(h(i, j, k + 1), h(i + 1, j, k + 1), ux)
	local x11 = lerp(h(i, j + 1, k + 1), h(i + 1, j + 1, k + 1), ux)
	return lerp(lerp(x00, x10, uy), lerp(x01, x11, uy), uz) * 2 - 1
end

function StageHelpers.curl3(x: number, y: number, z: number): Vector3
	local e = 0.1
	local n3 = StageHelpers.noise3
	local function psi(px: number, py: number, pz: number): Vector3
		return Vector3.new(n3(px, py, pz), n3(px + 31.4, py + 7.1, pz + 2.9), n3(px + 11.3, py + 53.7, pz + 17.2))
	end
	local dx1, dx0 = psi(x + e, y, z), psi(x - e, y, z)
	local dy1, dy0 = psi(x, y + e, z), psi(x, y - e, z)
	local dz1, dz0 = psi(x, y, z + e), psi(x, y, z - e)
	local k = 1 / (2 * e)
	return Vector3.new(
		((dy1.Z - dy0.Z) - (dz1.Y - dz0.Y)) * k,
		((dz1.X - dz0.X) - (dx1.Z - dx0.Z)) * k,
		((dx1.Y - dx0.Y) - (dy1.X - dy0.X)) * k
	)
end

local LIT_ORDER = { "top", "left", "right", "front", "back" }

function StageHelpers.pickLit(lit: any): string?
	local camera = Workspace.CurrentCamera
	local sunDir = Lighting:GetSunDirection()
	local want = "top"
	if camera and sunDir.Y < 0.6 then
		local travel = Vector3.new(-sunDir.X, 0, -sunDir.Z)
		local right = camera.CFrame.RightVector
		local look = Vector3.new(camera.CFrame.LookVector.X, 0, camera.CFrame.LookVector.Z)
		local dr, df = travel:Dot(right), travel:Dot(if look.Magnitude > 1e-3 then look.Unit else look)
		if math.abs(dr) >= math.abs(df) then
			want = if dr > 0 then "left" else "right"
		else
			want = if df > 0 then "front" else "back"
		end
	end
	if lit[want] then
		return lit[want]
	end
	for _, k in LIT_ORDER do
		if lit[k] then
			return lit[k]
		end
	end
	return nil
end

function StageHelpers.pickView(views: any, frame: CFrame): string?
	local camera = Workspace.CurrentCamera
	local yaw = 0
	if camera then
		local rel = frame:PointToObjectSpace(camera.CFrame.Position)
		yaw = math.deg(math.atan2(-rel.X, rel.Z)) % 360
	end
	local best, bestD = nil, math.huge
	for key, tex in views do
		local k = tonumber(key)
		if k then
			local d = math.abs(((yaw - k) + 180) % 360 - 180)
			if d < bestD then
				best, bestD = tex, d
			end
		end
	end
	return best
end

function StageHelpers.falloff(pos: Vector3, radius: number?): number
	local camera = Workspace.CurrentCamera
	if not camera or not radius then
		return 1
	end
	return math.clamp(1 - (camera.CFrame.Position - pos).Magnitude / radius, 0, 1)
end

function StageHelpers.preload(preset: any, textures: any)
	local ids: { Instance }, seen = {}, {}
	for _, el in preset.layers or {} do
		local id = StageHelpers.textureId(textures, el.texture)
		if id ~= "" and not seen[id] then
			seen[id] = true
			local d = Instance.new("Decal")
			d.Texture = id
			table.insert(ids, d)
		end
		if el.surface ~= nil and id ~= "" and not seen["sa:" .. id] then
			seen["sa:" .. id] = true
			pcall(function()
				local sa: any = Instance.new("SurfaceAppearance")
				sa.ColorMap = id
				sa.EmissiveMaskContent = Content.fromUri(id)
				table.insert(ids, sa)
			end)
		end
	end
	if #ids > 0 then
		pcall(function()
			game:GetService("ContentProvider"):PreloadAsync(ids)
		end)
	end
	for _, d in ids do
		d:Destroy()
	end
end

function StageHelpers.makeNoopStage(preset: any, lod: any): any
	return {
		time = 0,
		duration = preset.duration or (if preset.mode == "attach" then math.huge else 5),
		frozen = false,
		timeScale = 1,
		finished = true,
		released = true,
		lod = lod,
		culled = true,
		root = nil,
		freeze = function() end,
		resume = function() end,
		setTimeScale = function() end,
		advanceTo = function() end,
		stop = function() end,
		release = function() end,
	}
end

function StageHelpers.makeRaycastFn(o: any, root: Instance, extraIgnore: { Instance }?): (any, any) -> any
	if type(o.raycastFn) == "function" then
		return o.raycastFn
	end
	local rp = RaycastParams.new()
	rp.FilterType = Enum.RaycastFilterType.Exclude
	rp.RespectCanCollide = true
	local skip: { Instance } = { root }
	for _, x in o.ignore or {} do
		table.insert(skip, x)
	end
	if extraIgnore then
		for _, x in extraIgnore do
			table.insert(skip, x)
		end
	end
	rp.FilterDescendantsInstances = skip
	return function(orig: any, dirVec: any)
		return Workspace:Raycast(Vector3.new(orig.X, orig.Y, orig.Z), Vector3.new(dirVec.X, dirVec.Y, dirVec.Z), rp)
	end
end

function StageHelpers.makePointResolvers(
	preset: any,
	o: any,
	anchors: any,
	scale: number,
	getWhere: () -> CFrame,
	layerFrames: { [string]: CFrame }?
)
	local function localPoint(v: any): Vector3
		if type(v) == "table" then
			return Vector3.new(v[1], v[2], v[3]) * scale
		end
		if v == "target" and o.target then
			return getWhere():PointToObjectSpace(o.target)
		end
		local named = (preset.points or {})[v]
		if named then
			return Vector3.new(named[1], named[2], named[3]) * scale
		end
		return Vector3.zero
	end

	local function worldPoint(v: any): Vector3
		local where = getWhere()
		if type(v) == "string" then
			local prefix = string.sub(v, 1, 1)
			if prefix == "#" then
				local lf = layerFrames and layerFrames[string.sub(v, 2)]
				if lf ~= nil then
					return lf.Position
				end
				return where.Position
			elseif prefix == "@" then
				local name, along = string.match(v, "^@([%w_]+)%^(%-?[%d%.]+)$")
				local a = anchors[name or string.sub(v, 2)]
				local dist = if along then tonumber(along) or 0 else 0
				if a and a:IsA("Attachment") then
					local cf = (a :: Attachment).WorldCFrame
					return cf.Position + cf.UpVector * dist * scale
				elseif a and a:IsA("BasePart") then
					local cf = (a :: BasePart).CFrame
					return cf.Position + cf.UpVector * dist * scale
				end
				return where.Position
			end
		end
		return where:PointToWorldSpace(localPoint(v or { 0, 0, 0 }))
	end

	local function frameAt(point: any, aim: any, rot: any, u: number?): CFrame
		local where = getWhere()
		local p = worldPoint(point)
		local cf: CFrame
		if aim ~= nil then
			local a = worldPoint(aim)
			if (a - p).Magnitude > 1e-3 then
				cf = CFrame.lookAt(p, a) * CFrame.Angles(-math.pi / 2, 0, 0)
			else
				cf = CFrame.new(p) * where.Rotation
			end
		else
			cf = CFrame.new(p) * where.Rotation
		end
		if rot then
			if VfxStageMath.isSeq(rot) then
				local rv = VfxStageMath.vecAt(rot, u or 0)
				cf *= CFrame.Angles(math.rad(rv.X), math.rad(rv.Y), math.rad(rv.Z))
			else
				cf *= CFrame.Angles(math.rad(rot[1] or 0), math.rad(rot[2] or 0), math.rad(rot[3] or 0))
			end
		end
		return cf
	end

	return localPoint, worldPoint, frameAt
end

-- Collects all referenced parent/socket layer names for a single layer (el.parent and #<layer_name> sockets).
function StageHelpers.layerDependencies(el: any): { string }
	local deps: { string } = {}
	local seen: { [string]: boolean } = {}
	local function addDep(name: any)
		if type(name) == "string" and name ~= "" and not seen[name] then
			seen[name] = true
			table.insert(deps, name)
		end
	end
	if type(el) ~= "table" then
		return deps
	end
	if type(el.parent) == "string" and el.parent ~= "" then
		addDep(el.parent)
	end
	for _, k in { "point", "aim", "from", "to", "target" } do
		local v = el[k]
		if type(v) == "string" and string.sub(v, 1, 1) == "#" then
			addDep(string.sub(v, 2))
		end
	end
	return deps
end

-- Stable Kahn topological sort so every parent/socketed mesh updates BEFORE children referencing it.
-- Preserves original preset order when there are no parent/#socket dependencies.
-- Returns (sortedIndices, cycleErrorMessage?).
function StageHelpers.topoSortLayerIndices(layers: { any }): ({ number }, string?)
	local n = #layers
	local nameToIdx: { [string]: number } = {}
	for i, el in layers do
		if type(el) == "table" and type(el.name) == "string" and el.name ~= "" and nameToIdx[el.name] == nil then
			nameToIdx[el.name] = i
		end
	end
	local indeg: { number } = table.create(n, 0)
	local children: { { number } } = table.create(n)
	for i = 1, n do
		children[i] = {}
	end
	for i, el in layers do
		for _, depName in StageHelpers.layerDependencies(el) do
			local pIdx = nameToIdx[depName]
			if pIdx ~= nil then
				if pIdx == i then
					local out = {}
					for k = 1, n do
						out[k] = k
					end
					return out, `circular parent/socket dependency: "{depName}" references itself`
				end
				table.insert(children[pIdx], i)
				indeg[i] += 1
			end
		end
	end
	local ready: { number } = {}
	for i = 1, n do
		if indeg[i] == 0 then
			table.insert(ready, i)
		end
	end
	local sorted: { number } = {}
	while #ready > 0 do
		table.sort(ready)
		local cur = table.remove(ready, 1) :: number
		table.insert(sorted, cur)
		for _, ch in children[cur] do
			indeg[ch] -= 1
			if indeg[ch] == 0 then
				table.insert(ready, ch)
			end
		end
	end
	if #sorted < n then
		local inSorted: { [number]: boolean } = {}
		for _, idx in sorted do
			inSorted[idx] = true
		end
		local cycleNames: { string } = {}
		for i = 1, n do
			if not inSorted[i] then
				table.insert(sorted, i)
				local el = layers[i]
				table.insert(cycleNames, if type(el) == "table" and type(el.name) == "string" then el.name else `#{i}`)
			end
		end
		return sorted, `circular parent/socket dependency involving: {table.concat(cycleNames, " -> ")}`
	end
	return sorted, nil
end

function StageHelpers.makeMuteChecker(muteList: any): (any) -> boolean
	local muted: { [string]: boolean } = {}
	local mutedPrefixes: { string } = {}
	for _, m in muteList or {} do
		if string.sub(m, -1) == "*" then
			table.insert(mutedPrefixes, string.sub(m, 1, -2))
		else
			muted[m] = true
		end
	end
	return function(name: any): boolean
		if type(name) ~= "string" then
			return false
		end
		if muted[name] then
			return true
		end
		for _, pre in mutedPrefixes do
			if string.sub(name, 1, #pre) == pre then
				return true
			end
		end
		return false
	end
end

function StageHelpers.makeMaterialResolver(o: any, root: Instance, getWhere: () -> CFrame): (any) -> any?
	local groundMaterial: string? = o.material
	local function groundAt(): string
		if groundMaterial then
			return groundMaterial
		end
		local params = RaycastParams.new()
		params.FilterType = Enum.RaycastFilterType.Exclude
		local ignore: { Instance } = { root }
		for _, x in o.ignore or {} do
			table.insert(ignore, x)
		end
		params.FilterDescendantsInstances = ignore
		local hit = Workspace:Raycast(getWhere().Position + Vector3.new(0, 3, 0), Vector3.new(0, -40, 0), params)
		local found = if hit then hit.Material.Name else "Air"
		groundMaterial = found
		return found
	end
	return function(el: any): any?
		local om = el.onMaterial
		if type(om) ~= "table" then
			return el
		end
		local mat = groundAt()
		local pick = nil
		for pattern, over in om do
			if pattern ~= "*" and table.find(string.split(pattern, "|"), mat) then
				pick = over
			end
		end
		pick = pick or om["*"]
		if pick == nil then
			return el
		end
		if pick.mute then
			return nil
		end
		local c = table.clone(el)
		c.onMaterial = nil
		for k, v in pick do
			c[k] = v
		end
		return c
	end
end

function StageHelpers.groundUnder(root: Instance, at: Vector3): RaycastResult?
	local rp = RaycastParams.new()
	rp.FilterType = Enum.RaycastFilterType.Exclude
	rp.RespectCanCollide = true
	local skip: { Instance } = { root }
	for _, pl in Players:GetPlayers() do
		if pl.Character then
			table.insert(skip, pl.Character)
		end
	end
	rp.FilterDescendantsInstances = skip
	return Workspace:Raycast(at + Vector3.new(0, 3, 0), Vector3.new(0, -12, 0), rp)
end

function StageHelpers.computeWrapBox(el: any, scale: number, reach: number): number
	local most = 0
	for k = 0, 8 do
		local sz = VfxStageMath.vecAt(el.size or 10, k / 8) * scale
		most = math.max(most, sz.X, sz.Z)
	end
	return math.max(64 * scale, most * 0.75 + reach + 1)
end

function StageHelpers.tintWrappedSheet(sheetPart: BasePart, c: Color3, glow: number)
	local tint = Color3.new(math.min(c.R * glow, 1), math.min(c.G * glow, 1), math.min(c.B * glow, 1))
	sheetPart.Color = tint
	local sa = sheetPart:FindFirstChildOfClass("SurfaceAppearance")
	if sa then
		pcall(function()
			sa.Color = tint
			sa.EmissiveTint = c
			sa.EmissiveStrength = math.max(glow - 1, 0)
		end)
	end
end

function StageHelpers.timewarpRate(w: any, now: number): number
	if type(w) == "table" and #w > 0 then
		if now >= w[1][1] and now <= w[#w][1] then
			for i = 1, #w - 1 do
				local a, b = w[i], w[i + 1]
				if now <= b[1] then
					return a[2] + (b[2] - a[2]) * ((now - a[1]) / math.max(1e-6, b[1] - a[1]))
				end
			end
		end
	end
	return 1
end

return StageHelpers
