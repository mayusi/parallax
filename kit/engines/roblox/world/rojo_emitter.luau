-- rojo_emitter.luau — thin Roblox Rojo emitter for compiled worlds (parts, streaming cells, terrain chunks, scratch places).
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local Config = require("../../../lib/config")
local Math = require("../../../core/world/math")
local MeshPartEmitter = require("./meshpart_emitter")
local Stream = require("../../../lib/worldstream")

local RojoEmitter = {}

RojoEmitter.MODULE_CHARS = 100000

local SPARK = "rbxasset://textures/particles/sparkles_main.dds"
local SMOKE = "rbxasset://textures/particles/smoke_main.dds"

local function seq(points: { { number } }): any
	local k = {}
	for _, p in points do
		table.insert(k, { time = p[1], value = p[2], envelope = 0 })
	end
	return { NumberSequence = { keypoints = k } }
end

local function cseq(points: { { any } }): any
	local k = {}
	for _, p in points do
		table.insert(k, { time = p[1], color = p[2] })
	end
	return { ColorSequence = { keypoints = k } }
end

RojoEmitter.PARTICLES = {
	snowfall = {
		Texture = SMOKE,
		Rate = 260,
		Lifetime = { NumberRange = { 14, 20 } },
		Speed = { NumberRange = { 6, 9 } },
		EmissionDirection = { Enum = 4 },
		SpreadAngle = { Vector2 = { 12, 12 } },
		Acceleration = { Vector3 = { 1.5, 0, 0.6 } },
		RotSpeed = { NumberRange = { -60, 60 } },
		Size = seq({ { 0, 0.32 }, { 1, 0.26 } }),
		Transparency = seq({ { 0, 0.15 }, { 0.85, 0.3 }, { 1, 1 } }),
		Color = cseq({ { 0, { 1, 1, 1 } }, { 1, { 0.92, 0.95, 1 } } }),
		LightEmission = 0.2,
		LightInfluence = 0.8,
	},
	grace_motes = {
		Texture = SPARK,
		Rate = 7,
		Lifetime = { NumberRange = { 2, 4 } },
		Speed = { NumberRange = { 0.4, 1.4 } },
		SpreadAngle = { Vector2 = { 25, 25 } },
		Acceleration = { Vector3 = { 0, 1.2, 0 } },
		Size = seq({ { 0, 0.28 }, { 1, 0 } }),
		Transparency = seq({ { 0, 0.15 }, { 1, 1 } }),
		Color = cseq({ { 0, { 1, 0.86, 0.45 } }, { 1, { 1, 0.66, 0.2 } } }),
		LightEmission = 1,
		LightInfluence = 0,
	},
	golden_leaves = {
		Texture = SPARK,
		Rate = 14,
		Lifetime = { NumberRange = { 7, 12 } },
		Speed = { NumberRange = { 1, 3 } },
		SpreadAngle = { Vector2 = { 180, 180 } },
		Acceleration = { Vector3 = { 0.8, -1.1, 0.4 } },
		Size = seq({ { 0, 0.45 }, { 1, 0.3 } }),
		Transparency = seq({ { 0, 0.1 }, { 0.8, 0.3 }, { 1, 1 } }),
		Color = cseq({ { 0, { 1, 0.8, 0.3 } }, { 1, { 0.95, 0.55, 0.15 } } }),
		Rotation = { NumberRange = { 0, 360 } },
		RotSpeed = { NumberRange = { -80, 80 } },
		LightEmission = 0.7,
		LightInfluence = 0.3,
	},
	mist = {
		Texture = SMOKE,
		Rate = 2.5,
		Lifetime = { NumberRange = { 14, 20 } },
		Speed = { NumberRange = { 0.3, 0.9 } },
		SpreadAngle = { Vector2 = { 180, 10 } },
		Acceleration = { Vector3 = { 0.2, 0.02, 0 } },
		Size = seq({ { 0, 14 }, { 1, 26 } }),
		Transparency = seq({ { 0, 1 }, { 0.3, 0.82 }, { 0.7, 0.86 }, { 1, 1 } }),
		Color = cseq({ { 0, { 0.86, 0.9, 0.95 } }, { 1, { 0.78, 0.82, 0.9 } } }),
		LightEmission = 0.1,
		LightInfluence = 1,
	},
	embers = {
		Texture = SPARK,
		Rate = 10,
		Lifetime = { NumberRange = { 1.5, 3 } },
		Speed = { NumberRange = { 2, 4 } },
		SpreadAngle = { Vector2 = { 20, 20 } },
		Acceleration = { Vector3 = { 0.4, 2, 0 } },
		Size = seq({ { 0, 0.18 }, { 1, 0 } }),
		Transparency = seq({ { 0, 0 }, { 1, 1 } }),
		Color = cseq({ { 0, { 1, 0.6, 0.2 } }, { 1, { 1, 0.25, 0.05 } } }),
		LightEmission = 1,
		LightInfluence = 0,
	},
}
RojoEmitter.PARTICLE_NAMES = "grace_motes | golden_leaves | mist | embers"

function RojoEmitter.encodeAttributes(attributes: { [string]: any }): { [string]: any }
	local attrs = {}
	for k, v in attributes do
		attrs[k] = if type(v) == "boolean"
			then { Bool = v }
			elseif type(v) == "number" then { Float64 = v }
			else { String = tostring(v) }
	end
	return { Attributes = attrs }
end

function RojoEmitter.encodeChildren(childrenList: { any }?, particles: { [string]: any }?): { any }?
	local particlesMap = particles or RojoEmitter.PARTICLES
	local kids = nil
	for _, c in childrenList or {} do
		kids = kids or {}
		if c.kind == "light" then
			local l = c.spec
			local col = l.color or { 255, 214, 140 }
			local cls = if l.type == "spot"
				then "SpotLight"
				elseif l.type == "surface" then "SurfaceLight"
				else "PointLight"
			local lp: { [string]: any } = {
				Brightness = l.brightness or 2,
				Range = math.clamp(l.range or 16, 0, 60),
				Color = { Color3 = { col[1] / 255, col[2] / 255, col[3] / 255 } },
				Shadows = l.shadows == true,
			}
			if cls == "SpotLight" or cls == "SurfaceLight" then
				lp.Angle = l.angle or 60
				if type(l.face) == "string" then
					lp.Face = l.face
				end
			end
			table.insert(kids, { Name = "KitLight", ClassName = cls, Properties = lp })
		elseif c.kind == "decal" then
			local dp: { [string]: any } = { Texture = c.id, Face = c.face, Transparency = c.transparency or 0 }
			if c.tint then
				dp.Color3 = { Color3 = { c.tint[1] / 255, c.tint[2] / 255, c.tint[3] / 255 } }
			end
			table.insert(kids, { Name = "KitDecal", ClassName = "Decal", Properties = dp })
		elseif c.kind == "particles" then
			table.insert(kids, { Name = c.preset, ClassName = "ParticleEmitter", Properties = particlesMap[c.preset] })
		elseif c.kind == "surface" then
			table.insert(kids, { Name = "SurfaceAppearance", ClassName = "SurfaceAppearance", Properties = c.maps })
		end
	end
	return kids
end

local IDENTITY = { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } }

function RojoEmitter.partModel(p: any, particles: { [string]: any }?): any
	if p.mesh ~= nil then
		return MeshPartEmitter.emit(p, RojoEmitter.encodeChildren, RojoEmitter.encodeAttributes, particles)
	end
	local props: { [string]: any } = {
		Anchored = p.anchored,
		CanCollide = p.collide,
		CanQuery = if p.query == false then false else nil,
		CanTouch = if p.touch == false then false else nil,
		Size = { Vector3 = p.size },
		CFrame = { CFrame = { position = p.pos, orientation = p.rot or IDENTITY } },
		Color = { Color3uint8 = { math.floor(p.color[1]), math.floor(p.color[2]), math.floor(p.color[3]) } },
		Material = p.material,
		Transparency = p.transparency,
		CastShadow = if p.castShadow == false then false else nil,
		TopSurface = "Smooth",
		BottomSurface = "Smooth",
	}
	if p.shape and p.class == "Part" then
		props.Shape = p.shape
	end
	if p.class == "SpawnLocation" then
		props.Neutral = true
		props.Duration = 0
	end
	if p.attributes or (type(p.tags) == "table" and #p.tags > 0) then
		local merged = if type(p.attributes) == "table" then table.clone(p.attributes) else {}
		if type(p.tags) == "table" and #p.tags > 0 then
			if merged.KitPoiTags == nil then
				merged.KitPoiTags = table.concat(p.tags, ",")
			end
			props.Tags = p.tags
		end
		props.Attributes = RojoEmitter.encodeAttributes(merged)
	end
	local kids = RojoEmitter.encodeChildren(p.children, particles)
	return { Name = p.name, ClassName = p.class, Properties = props, Children = kids }
end

function RojoEmitter.emitGroups(
	groups: { any },
	parts: { any },
	bp: any,
	groundAt: (number, number) -> number?,
	err: (string, string) -> (),
	warn: (string, string) -> (),
	partBuilder: ((any) -> any)?
): ({ any }, any)
	local buildPart = partBuilder or RojoEmitter.partModel
	local streaming = if type(bp.streaming) == "table" then bp.streaming else nil
	local cellSize = if streaming then math.max(64, tonumber(streaming.cell) or 256) else math.huge
	local lodProps = if streaming and streaming.lod ~= false then { LevelOfDetail = "StreamingMesh" } else nil
	if streaming then
		local _, intentProblems = Stream.intent(streaming)
		for _, problem in intentProblems do
			err("streaming", problem)
		end
	end
	local always = 0
	local children = {}
	for _, g in groups do
		if #g.parts > 0 then
			local x0, x1, z0, z1 = math.huge, -math.huge, math.huge, -math.huge
			for _, p in g.parts do
				x0, x1 = math.min(x0, p.pos[1]), math.max(x1, p.pos[1])
				z0, z1 = math.min(z0, p.pos[3]), math.max(z1, p.pos[3])
			end
			local backdrop = true
			for _, p in g.parts do
				backdrop = backdrop and p.backdrop == true
			end
			local mode, badWord = Stream.mode(g.stream)
			if badWord then
				err(`{g.name}.stream`, badWord)
				mode = ""
			elseif g.stream ~= nil and not streaming then
				warn(`{g.name}.stream`, '"stream" does nothing: the blueprint has no "streaming" block')
				mode = ""
			end
			if streaming and (backdrop or mode == "Persistent") then
				if not backdrop then
					always += #g.parts
				end
				local kids = {}
				for _, p in g.parts do
					table.insert(kids, buildPart(p))
				end
				table.insert(children, {
					Name = g.name,
					ClassName = "Model",
					Properties = { ModelStreamingMode = "Persistent" },
					Children = kids,
				})
			elseif streaming and mode == "Atomic" then
				local kids = {}
				for _, p in g.parts do
					table.insert(kids, buildPart(p))
				end
				local ax0, ax1, az0, az1 = math.huge, -math.huge, math.huge, -math.huge
				for _, p in g.parts do
					local ex = math.abs(p.rot[1][1]) * p.size[1] / 2
						+ math.abs(p.rot[1][2]) * p.size[2] / 2
						+ math.abs(p.rot[1][3]) * p.size[3] / 2
					local ez = math.abs(p.rot[3][1]) * p.size[1] / 2
						+ math.abs(p.rot[3][2]) * p.size[2] / 2
						+ math.abs(p.rot[3][3]) * p.size[3] / 2
					ax0, ax1 = math.min(ax0, p.pos[1] - ex), math.max(ax1, p.pos[1] + ex)
					az0, az1 = math.min(az0, p.pos[3] - ez), math.max(az1, p.pos[3] + ez)
				end
				local across = math.max(ax1 - ax0, az1 - az0)
				if across > 2 * cellSize then
					warn(
						`{g.name}.stream`,
						`"whole": {math.floor(across + 0.5)} studs across arrives all at once, as soon as any part of it is near a player - more than two cells ({cellSize} studs each) is a lot to send in one piece`
					)
				end
				local props: { [string]: any } = { ModelStreamingMode = "Atomic" }
				for k, v in lodProps or {} do
					props[k] = v
				end
				table.insert(children, { Name = g.name, ClassName = "Model", Properties = props, Children = kids })
			elseif streaming and (x1 - x0 > cellSize or z1 - z0 > cellSize) then
				local cells: { [string]: { any } } = {}
				local order = {}
				for _, p in g.parts do
					local key = `{math.floor(p.pos[1] / cellSize)}_{math.floor(p.pos[3] / cellSize)}`
					if not cells[key] then
						cells[key] = {}
						table.insert(order, key)
					end
					table.insert(cells[key], buildPart(p))
				end
				table.sort(order)
				for _, key in order do
					table.insert(
						children,
						{ Name = `{g.name}_c{key}`, ClassName = "Model", Properties = lodProps, Children = cells[key] }
					)
				end
			else
				local kids = {}
				for _, p in g.parts do
					table.insert(kids, buildPart(p))
				end
				table.insert(children, { Name = g.name, ClassName = "Model", Properties = lodProps, Children = kids })
			end
		end
	end
	if always > Stream.ALWAYS_MOST then
		err(
			"streaming",
			`{always} parts are marked "stream": "always" - Roblox keeps them loaded for every player wherever they stand, and its own page says that is for a few things only: {Stream.ALWAYS_MOST} at most (a landmark's silhouette, not a district)`
		)
	end
	local streamExtra: any = nil
	if streaming then
		local arrivals, arrivalProblems = Stream.arrivals(streaming)
		for _, problem in arrivalProblems do
			err("streaming.arrivals", problem)
		end
		local kids = {}
		for _, a in arrivals do
			local x, y, z = a.pos[1], a.pos[2], a.pos[3]
			local function under(p: any, fromY: number): number?
				local ox, oy, oz = x - p.pos[1], fromY - p.pos[2], z - p.pos[3]
				local r = p.rot
				local t0, t1 = 0, math.huge
				for axis = 1, 3 do
					local o = ox * r[1][axis] + oy * r[2][axis] + oz * r[3][axis]
					local d = -r[2][axis]
					local half = p.size[axis] / 2
					if math.abs(d) < 1e-9 then
						if math.abs(o) > half then
							return nil
						end
					else
						local ta, tb = (-half - o) / d, (half - o) / d
						if ta > tb then
							ta, tb = tb, ta
						end
						t0, t1 = math.max(t0, ta), math.min(t1, tb)
						if t0 > t1 then
							return nil
						end
					end
				end
				return fromY - t0
			end
			local floor = false
			local land = groundAt(x, z)
			if land ~= nil and land <= y + 0.5 and y - land <= Stream.ARRIVAL_DROP then
				floor = true
			end
			local within: string? = nil
			if land ~= nil and land > y + 0.5 then
				within = "the land"
			end
			for _, p in parts do
				if p.collide and not p.backdrop and p.class ~= "SpawnLocation" then
					local top = under(p, y + 0.5)
					if top ~= nil and y - top <= Stream.ARRIVAL_DROP then
						floor = true
					end
					local head = under(p, y + 5.5)
					if head ~= nil and head > y + 0.5 + 1e-6 then
						within = within or p.name
					end
				end
			end
			if not floor then
				err(
					"streaming.arrivals",
					`arrival "{a.name}" at ({x}, {y}, {z}) stands on nothing: no floor of the world within {Stream.ARRIVAL_DROP} studs under it (a player sent there falls)`
				)
			elseif within then
				err(
					"streaming.arrivals",
					`arrival "{a.name}" at ({x}, {y}, {z}) stands inside {within}: a body 5.5 studs tall has no room there ("pos" is where the feet stand)`
				)
			end
			table.insert(kids, {
				Name = a.name,
				ClassName = "Part",
				Properties = {
					Anchored = true,
					CanCollide = false,
					CanQuery = false,
					CanTouch = false,
					Transparency = 1,
					Size = { Vector3 = { 1, 1, 1 } },
					CFrame = { CFrame = { position = { x, y, z }, orientation = Math.IDENTITY } },
					Attributes = { Attributes = { KitArrival = { String = a.name } } },
				},
			})
		end
		if #kids > 0 then
			table.insert(children, {
				Name = "KitArrivals",
				ClassName = "Model",
				Properties = { ModelStreamingMode = "Persistent" },
				Children = kids,
			})
		end
		local intent = Stream.intent(streaming)
		streamExtra = { need = Stream.need(intent), always = always, arrivals = arrivals }
	end
	return children, streamExtra
end

function RojoEmitter.emitTerrainModules(env: any, children: { any }, moduleChars: number?)
	local limit = moduleChars or RojoEmitter.MODULE_CHARS
	for i, op in env.terrain or {} do
		local s = op.spec and op.spec.samples
		if s and s.heights then
			local names = {}
			local part, size, k = {}, 0, 0
			local function flush()
				if #part == 0 then
					return
				end
				k += 1
				local name = `KitTerrain{i}_{k}`
				table.insert(names, name)
				table.insert(children, {
					Name = name,
					ClassName = "ModuleScript",
					Properties = {
						Source = `-- generated by kit world (heightmap samples, chunk {k})\nreturn \{ `
							.. table.concat(part, ",")
							.. " }\n",
					},
				})
				part, size = {}, 0
			end
			for _, v in s.heights do
				local t = tostring(v)
				if size + #t + 1 > limit then
					flush()
				end
				table.insert(part, t)
				size += #t + 1
			end
			flush()
			local splatNames = nil
			if type(s.splat) == "string" then
				splatNames = {}
				for j = 1, math.ceil(#s.splat / limit) do
					local name = `KitTerrainPaint{i}_{j}`
					table.insert(splatNames, name)
					table.insert(children, {
						Name = name,
						ClassName = "ModuleScript",
						Properties = {
							Source = "-- generated by kit world (terrain paint: roles per cell)\nreturn "
								.. string.format("%q", string.sub(s.splat, (j - 1) * limit + 1, j * limit))
								.. "\n",
						},
					})
				end
			end
			op.spec = table.clone(op.spec)
			op.spec.samples = { nx = s.nx, nz = s.nz, modules = names, splatModules = splatNames, palette = s.palette }
		end
	end
end

function RojoEmitter.emitTerrainMaterials(env: any, mapIds: { [string]: any }, warn: (string, string) -> ()): any?
	local materialsModel = nil
	if not (env and env.terrain) then
		return nil
	end
	local used: { [string]: boolean } = {}
	for _, op in env.terrain do
		if op.kind == "ground" and op.spec then
			for _, m in (op.spec.samples and op.spec.samples.palette) or {} do
				used[m] = true
			end
			for _, m in { op.spec.material, op.spec.rock, op.spec.under } do
				if type(m) == "string" then
					used[m] = true
				end
			end
		end
	end
	local reg: { [string]: any } = {}
	local rp = Config.build("terrainmaps") .. "/terrainmaps.json"
	if fs.isFile(rp) then
		local ok, r = pcall(serde.decode, "json" :: any, fs.readFile(rp))
		if ok and type(r) == "table" then
			reg = r
		end
	end
	local function idOf(file: any): string?
		local stem = if type(file) == "string" then string.match(file, "^([%w_]+)%.png$") else nil
		local id = stem and mapIds[stem]
		return if id then `rbxassetid://{string.match(tostring(id), "%d+")}` else nil
	end
	local names = {}
	for m in used do
		table.insert(names, m)
	end
	table.sort(names)
	local variants, waiting, overrides = {}, {}, {}
	for _, m in names do
		local r = reg[m]
		if r then
			local c, n, ro = idOf(r.color), idOf(r.normal), idOf(r.roughness)
			if c and n and ro then
				table.insert(variants, {
					Name = `Kit{m}`,
					ClassName = "MaterialVariant",
					Properties = {
						BaseMaterial = m,
						ColorMap = c,
						NormalMap = n,
						RoughnessMap = ro,
						StudsPerTile = r.studs or 10,
						MaterialPattern = "Organic",
					},
				})
				table.insert(overrides, { material = m, variant = `Kit{m}` })
			else
				table.insert(waiting, m)
			end
		end
	end
	if #variants > 0 then
		materialsModel = { ClassName = "Folder", Children = variants }
		env.materialVariants = overrides
	end
	if #waiting > 0 then
		warn(
			"materials",
			`{#waiting} terrain material(s) have scanned maps not uploaded yet ({table.concat(waiting, ", ")}): lune run kit upload, then lune run kit world`
		)
	end
	return materialsModel
end

-- A compiled world model as Roblox Studio can show it with NOTHING uploaded.
function RojoEmitter.scratchModel(model: any): (any, number, number)
	local function deep(v: any): any
		if type(v) ~= "table" then
			return v
		end
		local out = {}
		for k, x in v do
			out[k] = deep(x)
		end
		return out
	end
	local shown, skins = 0, 0
	local function walk(node: any, underSkin: boolean)
		local children = if type(node.Children) == "table" then node.Children else {}
		local here = underSkin
		for _, child in children do
			if child.Name == "KitMesh" and child.ClassName ~= "MeshPart" then
				here = true
			end
		end
		for _, child in children do
			local props = child.Properties
			if type(props) == "table" and props.Size ~= nil and props.Transparency == 1 then
				if child.Name == "KitMesh" and child.ClassName ~= "MeshPart" then
					skins += 1
				elseif here then
					props.Transparency = 0
					shown += 1
				end
			end
			walk(child, here)
		end
	end
	local root = deep(model)
	walk(root, false)
	return root, shown, skins
end

function RojoEmitter.scratchName(name: string): string
	return `KitWorldScratch_{name}`
end

function RojoEmitter.scratchProject(name: string, kitPath: string?, build: string?, lighting: any?): any
	local lightingService = if type(lighting) == "table" and lighting.lightingService
		then lighting.lightingService
		elseif type(lighting) == "table" and lighting["$className"] == "Lighting" then lighting
		else { ["$className"] = "Lighting", ["$properties"] = { Technology = "Future" } }
	local clouds = if type(lighting) == "table" then lighting.clouds else nil
	local workspace: { [string]: any } = {
		["$className"] = "Workspace",
		KitWorldScratch = {
			["$className"] = "StringValue",
			["$properties"] = { Value = name },
			Build = { ["$className"] = "StringValue", ["$properties"] = { Value = build or "" } },
		},
		KitWorld = { ["$className"] = "Folder", [name] = { ["$path"] = `{name}.model.json` } },
	}
	if clouds then
		workspace.Terrain = {
			["$className"] = "Terrain",
			KitClouds = clouds,
		}
	end
	return {
		name = RojoEmitter.scratchName(name),
		tree = {
			["$className"] = "DataModel",
			Lighting = lightingService,
			ReplicatedStorage = {
				["$className"] = "ReplicatedStorage",
				kit = if kitPath then { ["$path"] = kitPath } else nil,
			},
			ServerScriptService = if kitPath
				then {
					["$className"] = "ServerScriptService",
					KitEnvironment = { ["$path"] = `{kitPath}/server/Environment.server.luau` },
				}
				else nil,
			StarterPlayer = if kitPath
				then {
					["$className"] = "StarterPlayer",
					StarterPlayerScripts = {
						["$className"] = "StarterPlayerScripts",
						KitAmbient = { ["$path"] = `{kitPath}/client/Ambient.client.luau` },
					},
				}
				else nil,
			Workspace = workspace,
		},
	}
end

local function toAssetUri(id: any): string?
	if type(id) ~= "string" and type(id) ~= "number" then
		return nil
	end
	local s = tostring(id)
	if string.sub(s, 1, 13) == "rbxassetid://" then
		return s
	end
	local digits = string.match(s, "%d+")
	return if digits then `rbxassetid://{digits}` else nil
end

local function fileStem(path: any): string?
	if type(path) ~= "string" or path == "" then
		return nil
	end
	local base = string.match(path, "([^/\\]+)$") or path
	return string.match(base, "^(.+)%.[^%.]+$") or base
end

local function lookupAsset(ids: any, tables: { string }, keys: { string? }): string?
	if type(ids) ~= "table" then
		return nil
	end
	for _, tblName in tables do
		local bucket = ids[tblName]
		if type(bucket) == "table" then
			for _, k in keys do
				if type(k) == "string" and bucket[k] ~= nil then
					local uri = toAssetUri(bucket[k])
					if uri then
						return uri
					end
				end
			end
		end
	end
	for _, k in keys do
		if type(k) == "string" and ids[k] ~= nil then
			local uri = toAssetUri(ids[k])
			if uri then
				return uri
			end
		end
	end
	return nil
end

local function hlodCellTag(desc: any): string?
	if desc.kind == "horizon" then
		return nil
	end
	if type(desc.cell) == "table" and type(desc.cell[1]) == "number" and type(desc.cell[2]) == "number" then
		return `c{math.floor(desc.cell[1])}_{math.floor(desc.cell[2])}`
	end
	if type(desc.cell_id) == "string" and desc.cell_id ~= "" then
		return if string.sub(desc.cell_id, 1, 1) == "c" then desc.cell_id else `c{desc.cell_id}`
	end
	local src = if type(desc.cell_key) == "string" and desc.cell_key ~= ""
		then desc.cell_key
		elseif type(desc.Name) == "string" then desc.Name
		else nil
	if src then
		local cx, cz = string.match(src, "cell_(-?%d+)_(-?%d+)$")
		if cx and cz then
			return `c{cx}_{cz}`
		end
		local sx, sz = string.match(src, "c(-?%d+)_(-?%d+)$")
		if sx and sz then
			return `c{sx}_{sz}`
		end
		return src
	end
	return nil
end

local function normalizeVec3Prop(raw: any): any
	if type(raw) ~= "table" then
		return nil
	end
	if raw.Vector3 ~= nil then
		return raw
	end
	if type(raw[1]) == "number" and type(raw[2]) == "number" and type(raw[3]) == "number" then
		return { Vector3 = { raw[1], raw[2], raw[3] } }
	end
	return nil
end

local function normalizeCFrameProp(raw: any): any
	if type(raw) ~= "table" then
		return nil
	end
	if raw.CFrame ~= nil then
		return raw
	end
	if type(raw.position) == "table" then
		return { CFrame = { position = raw.position, orientation = raw.orientation or IDENTITY } }
	end
	return nil
end

-- Emit a Persistent Rojo Model (`KitWorldHlod`) from an `hlod_baker.py` manifest and uploaded asset IDs.
-- Returns nil when manifest is missing or contains no descriptors.
function RojoEmitter.emitHlod(manifest: any, ids: any?): any?
	if type(manifest) ~= "table" or type(manifest.descriptors) ~= "table" or #manifest.descriptors == 0 then
		return nil
	end

	local atlases = if type(manifest.atlases) == "table" then manifest.atlases else {}
	local colorMap = lookupAsset(
		ids,
		{ "worldtextures", "textures", "hlod" },
		{ fileStem(manifest.atlas or atlases.color), "hlod_skyline_atlas", "atlas", "color", "ColorMap" }
	)
	local normalMap = lookupAsset(ids, { "worldtextures", "textures", "hlod" }, {
		fileStem(manifest.atlas_normal or atlases.normal),
		"hlod_skyline_normal",
		"atlas_normal",
		"normal",
		"NormalMap",
	})
	local roughnessMap = lookupAsset(ids, { "worldtextures", "textures", "hlod" }, {
		fileStem(manifest.atlas_roughness or atlases.roughness),
		"hlod_skyline_roughness",
		"atlas_roughness",
		"roughness",
		"RoughnessMap",
	})

	local surfaceProps: { [string]: any } = {}
	if colorMap then
		surfaceProps.ColorMap = colorMap
	end
	if normalMap then
		surfaceProps.NormalMap = normalMap
	end
	if roughnessMap then
		surfaceProps.RoughnessMap = roughnessMap
	end
	local hasSurface = next(surfaceProps) ~= nil

	local hlodDistance = tonumber(manifest.hlod_distance or manifest.distance)
	local children = {}
	for i, desc in manifest.descriptors do
		if type(desc) == "table" then
			local srcProps = if type(desc.Properties) == "table" then desc.Properties else {}
			local name = if type(desc.Name) == "string" and desc.Name ~= "" then desc.Name else `HLOD_{i}`
			local meshId = lookupAsset(
				ids,
				{ "worldmeshes", "hlod", "meshes" },
				{ name, desc.cell_key, fileStem(desc.obj) }
			) or toAssetUri(desc.meshId or srcProps.MeshId)

			local sizeProp = normalizeVec3Prop(srcProps.Size or desc.size) or { Vector3 = { 1, 1, 1 } }
			local initSizeProp = normalizeVec3Prop(srcProps.InitialSize or desc.initialSize) or sizeProp
			local cframeProp = normalizeCFrameProp(srcProps.CFrame or desc.cframe)
				or { CFrame = { position = desc.anchor or { 0, 0, 0 }, orientation = IDENTITY } }

			local kind = if type(desc.kind) == "string" then desc.kind else "cell"
			local attrs: { [string]: any } = {
				KitHlodKind = kind,
				KitNativeMesh = true,
			}
			local cellTag = hlodCellTag(desc)
			if cellTag then
				attrs.KitHlodCell = cellTag
			end
			if kind == "horizon" then
				attrs.KitHlodHorizon = true
				if type(desc.quadrant) == "number" then
					attrs.KitHlodQuadrant = desc.quadrant
				end
			end
			if hlodDistance then
				attrs.KitHlodDistance = hlodDistance
			end

			local props: { [string]: any } = {
				Anchored = true,
				CanCollide = false,
				CanQuery = false,
				CanTouch = false,
				CastShadow = false,
				CollisionFidelity = "Box",
				RenderFidelity = "Performance",
				Transparency = 0,
				Size = sizeProp,
				InitialSize = initSizeProp,
				CFrame = cframeProp,
				Attributes = RojoEmitter.encodeAttributes(attrs),
			}
			if meshId then
				props.MeshId = meshId
			end

			local kids: { any }? = nil
			if hasSurface then
				kids = {
					{
						Name = "SurfaceAppearance",
						ClassName = "SurfaceAppearance",
						Properties = table.clone(surfaceProps),
					},
				}
			end

			table.insert(children, {
				Name = name,
				ClassName = "MeshPart",
				Properties = props,
				Children = kids,
			})
		end
	end

	if #children == 0 then
		return nil
	end

	local modelAttrs: { [string]: any } = {
		KitHlodWorld = tostring(manifest.world or "world"),
	}
	if type(manifest.cell_size) == "number" then
		modelAttrs.KitHlodCellSize = manifest.cell_size
	end
	if hlodDistance then
		modelAttrs.KitHlodDistance = hlodDistance
	end

	return {
		Name = "KitWorldHlod",
		ClassName = "Model",
		Properties = {
			ModelStreamingMode = "Persistent",
			Attributes = RojoEmitter.encodeAttributes(modelAttrs),
		},
		Children = children,
	}
end

return RojoEmitter
