-- meshpart_emitter.spec.luau — native MeshPart + SurfaceAppearance emission, perf defaults, offline KitMesh fallback,
-- and WorldMeshes runtime no-op on already-native MeshParts.
local fs = require("@lune/fs")
local process = require("@lune/process")
local serde = require("@lune/serde")

local frk = require("../frk")
local test, check = frk.test, frk.check

local Facade = require("../../lib/worldfacade")
local MeshPartEmitter = require("../../engines/roblox/world/meshpart_emitter")
local RojoEmitter = require("../../engines/roblox/world/rojo_emitter")
local World = require("../../lib/world")
local WorldMeshes = require("../../../src/kit/WorldMeshes")

local PALETTE = {
	stone = { material = "Slate", color = { 120, 124, 130 } },
	wood = { material = "WoodPlanks", color = { 140, 100, 68 } },
}

local function findNodes(node: any, pred: (any) -> boolean, out: { any }?)
	local list = out or {}
	if pred(node) then
		table.insert(list, node)
	end
	for _, c in node.Children or {} do
		findNodes(c, pred, list)
	end
	return list
end

local function makeMockInstance(class: string, props: any?): any
	local raw: any = { ClassName = class, _attrs = {}, _children = {}, _parent = nil }
	for k, v in props or {} do
		raw[k] = v
	end
	local self: any = {}
	local methods: any = {}
	function methods.IsA(_, c: string): boolean
		return c == class or (c == "BasePart" and (class == "Part" or class == "MeshPart"))
	end
	function methods.GetAttribute(_, k: string): any
		return raw._attrs[k]
	end
	function methods.SetAttribute(_, k: string, v: any)
		raw._attrs[k] = v
	end
	function methods.GetChildren(_): { any }
		return table.clone(raw._children)
	end
	function methods.GetDescendants(_): { any }
		local out = {}
		local function walk(n: any)
			for _, c in n:GetChildren() do
				table.insert(out, c)
				walk(c)
			end
		end
		walk(self)
		return out
	end
	return setmetatable(self, {
		__index = function(_, k)
			if k == "Parent" then
				return raw._parent
			end
			return methods[k] or raw[k]
		end,
		__newindex = function(_, k, v)
			if k == "Parent" then
				local old = raw._parent
				if old then
					local idx = table.find(old._children, self)
					if idx then
						table.remove(old._children, idx)
					end
				end
				raw._parent = v
				if v then
					table.insert(v._children, self)
				end
			else
				raw[k] = v
			end
		end,
	})
end

return function()
	test.suite("meshpart_emitter: native MeshPart and SurfaceAppearance emission", function()
		test.case("uploaded mesh emits native MeshPart with SurfaceAppearance and InitialSize", function()
			local reg = {
				statue = {
					kind = "prop",
					size = { 4, 8, 4 },
					min = { -2, 0, -2 },
					pbr = { color = "st_c", normal = "st_n" },
				},
			}
			local ids = {
				worldmeshes = { statue = "rbxassetid://1001" },
				worldtextures = { st_c = "2001", st_n = "2002" },
			}
			local model, _, issues = World.compile({
				name = "T",
				palette = PALETTE,
				build = {
					{ mesh = { mesh = "statue", pos = { 0, 0, 0 }, height = 12, collide = true, mat = "stone" } },
				},
			}, { meshes = reg, ids = ids })
			for _, i in issues do
				check.truthy(i.severity ~= "error", i.message)
			end
			local meshes = findNodes(model, function(n)
				return n.ClassName == "MeshPart"
			end)
			check.equal(#meshes, 1)
			local m = meshes[1]
			check.equal(m.Name, "statue")
			check.equal(m.Properties.MeshId, "rbxassetid://1001")
			check.equal(m.Properties.CanCollide, true)
			check.equal(m.Properties.CollisionFidelity, "Default")
			check.equal(m.Properties.RenderFidelity, "Automatic")
			check.equal(m.Properties.Transparency, 0)
			check.equal(m.Properties.InitialSize.Vector3[2], 8)
			check.equal(m.Properties.Size.Vector3[2], 12)
			check.equal(m.Properties.CanQuery, nil) -- colliding structural keeps queries enabled
			check.equal(m.Properties.CastShadow, nil) -- colliding keeps shadow casting
			check.equal(m.Properties.Attributes.Attributes.KitNativeMesh.Bool, true)
			local sa = findNodes(m, function(n)
				return n.ClassName == "SurfaceAppearance"
			end)
			check.equal(#sa, 1)
			check.equal(sa[1].Properties.ColorMap, "rbxassetid://2001")
			check.equal(sa[1].Properties.NormalMap, "rbxassetid://2002")
		end)

		test.case("decorative non-colliding mesh sets CanQuery/CanTouch/CastShadow=false unless overridden", function()
			local node = MeshPartEmitter.emit({
				name = "KitMesh",
				mesh = "leaf_cluster",
				meshId = "5555",
				textureId = "6666",
				size = { 4, 4, 4 },
				pos = { 0, 2, 0 },
				rot = { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } },
				color = { 90, 140, 70 },
				material = "Grass",
				collide = false,
			}, RojoEmitter.encodeChildren, RojoEmitter.encodeAttributes)
			check.equal(node.ClassName, "MeshPart")
			check.equal(node.Properties.MeshId, "rbxassetid://5555")
			check.equal(node.Properties.TextureID, "rbxassetid://6666")
			check.equal(node.Properties.CollisionFidelity, "Box")
			check.equal(node.Properties.CanCollide, false)
			check.equal(node.Properties.CanQuery, false)
			check.equal(node.Properties.CanTouch, false)
			check.equal(node.Properties.CastShadow, false)

			local override = MeshPartEmitter.emit({
				name = "KitMesh",
				mesh = "roof_slab",
				meshId = "7777",
				size = { 10, 4, 10 },
				pos = { 0, 10, 0 },
				rot = { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } },
				color = { 100, 100, 100 },
				material = "Slate",
				collide = false,
				castShadow = true,
				query = true,
			}, RojoEmitter.encodeChildren, RojoEmitter.encodeAttributes)
			check.equal(override.Properties.CastShadow, nil)
			check.equal(override.Properties.CanQuery, nil)
			check.equal(override.Properties.CanTouch, false)
		end)

		test.case("partial PBR trim sheet emits SurfaceAppearance when ColorMap is uploaded", function()
			local recipes = Facade.kit({
				prefix = "fx",
				floorHeights = { 14 },
				thickness = 1.2,
				door = { width = 5, height = 8.5 },
				window = { width = 4, height = 10.5, sill = 3.5 },
			})
			local reg: { [string]: any } = {}
			local meshIds: { [string]: string } = {}
			for i, r in recipes do
				reg[r.name] = {
					kind = r.kind,
					module = r.module,
					floorHeight = r.floorHeight,
					gap = r.gap,
					trim = "stone",
					size = r.size,
					min = { -r.size[1] / 2, 0, -r.size[3] / 2 },
				}
				meshIds[r.name] = tostring(9000 + i)
			end
			local ids = {
				worldmeshes = meshIds,
				worldtextures = { kit_trim_stone_color = "9011", kit_trim_stone_normal = "9012" },
			}
			local model, _, issues = World.compile({
				name = "T",
				palette = PALETTE,
				scale = "r6",
				build = {
					{
						building = {
							center = { 0, 0, 0 },
							size = { 23, 24 },
							floors = 1,
							floorHeight = 14,
							thickness = 1.2,
							mat = "stone",
							roof = "gable",
							roofMat = "stone",
							facade = "fx",
							seed = 2,
							door = { side = "S", width = 5, height = 8.5 },
							windows = { every = 10, width = 4, height = 7, sill = 3.5, sides = { "S", "E" } },
						},
					},
				},
			}, { meshes = reg, ids = ids })
			local meshes = findNodes(model, function(n)
				return n.ClassName == "MeshPart"
			end)
			check.truthy(#meshes > 0)
			local sa = findNodes(meshes[1], function(n)
				return n.ClassName == "SurfaceAppearance"
			end)
			check.equal(#sa, 1)
			check.equal(sa[1].Properties.ColorMap, "rbxassetid://9011")
			check.equal(sa[1].Properties.NormalMap, "rbxassetid://9012")
			check.equal(sa[1].Properties.RoughnessMap, nil)
			local warned = false
			for _, i in issues do
				warned = warned or string.find(i.message, "kit_trim_stone_roughness", 1, true) ~= nil
			end
			check.truthy(warned)

			-- scratchModel keeps native MeshParts visible without un-hiding KitBlockout walls
			local scratch, shown, skins = World.scratchModel(model)
			check.equal(shown, 0)
			check.equal(skins, 0)
			local scratchMeshes = findNodes(scratch, function(n)
				return n.ClassName == "MeshPart"
			end)
			check.truthy(#scratchMeshes > 0)
			check.equal(scratchMeshes[1].Properties.Transparency, 0)
		end)

		test.case("offline un-uploaded draft falls back to invisible KitMesh placeholder", function()
			local reg = { rock = { kind = "rock", size = { 4, 4, 4 }, min = { -2, 0, -2 } } }
			local model = World.compile({
				name = "T",
				palette = PALETTE,
				build = {
					{ mesh = { mesh = "rock", pos = { 0, 0, 0 }, height = 4, collide = true, mat = "stone" } },
				},
			}, { meshes = reg, ids = {} })
			local placeholders = findNodes(model, function(n)
				return n.ClassName == "Part" and n.Name == "KitMesh"
			end)
			check.equal(#placeholders, 1)
			check.equal(placeholders[1].Properties.Transparency, 1)
			check.equal(placeholders[1].Properties.Attributes.Attributes.KitNativeMesh, nil)
		end)

		test.case("WorldMeshes runtime swapper skips already-native MeshParts", function()
			WorldMeshes._reset()
			local root = makeMockInstance("Folder", { Name = "KitWorld" })
			local native = makeMockInstance("MeshPart", { Name = "statue", MeshId = "rbxassetid://1001" })
			native:SetAttribute("KitMesh", "statue")
			native:SetAttribute("KitNativeMesh", true)
			native.Parent = root

			local calls = 0
			local made, left, missing = WorldMeshes.swapAll({
				root = function()
					return root
				end,
				create = function()
					calls += 1
					return makeMockInstance("MeshPart", {})
				end,
				now = function()
					return 0
				end,
				wait = function() end,
				spawn = function() end,
				warn = function() end,
			})
			check.equal(calls, 0)
			check.equal(made, 0)
			check.equal(left, 0)
			check.equal(missing, 0)
			check.equal(root:GetAttribute("KitMeshesReady"), true)
		end)

		test.case("Rojo 7.7 builds compiled MeshPart + SurfaceAppearance model cleanly", function()
			local tmp = "build/_spec_meshpart_rojo"
			if fs.isDir(tmp) then
				fs.removeDir(tmp)
			end
			fs.writeDir(tmp)
			local reg = {
				pillar = {
					kind = "prop",
					size = { 2, 10, 2 },
					min = { -1, 0, -1 },
					pbr = { color = "p_c", roughness = "p_r" },
				},
			}
			local model = World.compile({
				name = "RojoProbe",
				palette = PALETTE,
				build = {
					{ mesh = { mesh = "pillar", pos = { 0, 0, 0 }, height = 10, collide = true, mat = "stone" } },
				},
			}, {
				meshes = reg,
				ids = { worldmeshes = { pillar = "123456" }, worldtextures = { p_c = "234567", p_r = "345678" } },
			})
			fs.writeFile(`{tmp}/RojoProbe.model.json`, serde.encode("json", model, true))
			fs.writeFile(
				`{tmp}/default.project.json`,
				serde.encode("json", {
					name = "RojoProbe",
					tree = {
						["$className"] = "DataModel",
						Workspace = {
							["$className"] = "Workspace",
							RojoProbe = { ["$path"] = "RojoProbe.model.json" },
						},
					},
				}, true)
			)
			local res = process.exec("rojo", { "build", `{tmp}/default.project.json`, "-o", `{tmp}/out.rbxlx` })
			local okBuild = res.ok and fs.isFile(`{tmp}/out.rbxlx`)
			local xml = if okBuild then fs.readFile(`{tmp}/out.rbxlx`) else ""
			fs.removeDir(tmp)
			check.truthy(okBuild, res.stderr)
			check.truthy(string.find(xml, '<Item class="MeshPart"', 1, true) ~= nil)
			check.truthy(string.find(xml, "rbxassetid://123456", 1, true) ~= nil)
			check.truthy(string.find(xml, '<Item class="SurfaceAppearance"', 1, true) ~= nil)
			check.truthy(string.find(xml, "rbxassetid://234567", 1, true) ~= nil)
		end)
	end)
end
