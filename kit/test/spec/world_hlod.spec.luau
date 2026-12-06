-- world_hlod.spec.luau — RojoEmitter.emitHlod (including live Rojo 7.7 build) and WorldHlod.luau runtime swapping.
local fs = require("@lune/fs")
local process = require("@lune/process")
local roblox = require("@lune/roblox")
local serde = require("@lune/serde")

local frk = require("../frk")
local test, check = frk.test, frk.check

local RojoEmitter = require("../../engines/roblox/world/rojo_emitter")
local WorldHlod = require("../../../src/kit/WorldHlod")

local function makeSignal()
	local listeners: { (any) -> () } = {}
	return {
		Connect = function(_, fn: (any) -> ())
			table.insert(listeners, fn)
			local connected = true
			return {
				Disconnect = function()
					if not connected then
						return
					end
					connected = false
					local idx = table.find(listeners, fn)
					if idx then
						table.remove(listeners, idx)
					end
				end,
			}
		end,
		Fire = function(_, ...)
			for _, fn in table.clone(listeners) do
				fn(...)
			end
		end,
		count = function(): number
			return #listeners
		end,
	}
end

local function makeMockInstance(class: string, props: any?): any
	local raw: any = {
		ClassName = class,
		Name = class,
		_attrs = {},
		_children = {},
		_parent = nil,
		ChildAdded = makeSignal(),
		ChildRemoved = makeSignal(),
		DescendantAdded = makeSignal(),
		DescendantRemoving = makeSignal(),
	}
	for k, v in props or {} do
		raw[k] = v
	end

	local self: any = {}
	local methods: any = {}

	local function getAncestors(node: any): { any }
		local list = {}
		local cur = node.Parent
		while cur do
			table.insert(list, cur)
			cur = cur.Parent
		end
		return list
	end

	local function getSubtree(node: any): { any }
		local out = { node }
		for _, c in node:GetChildren() do
			for _, d in getSubtree(c) do
				table.insert(out, d)
			end
		end
		return out
	end

	function methods.IsA(_, c: string): boolean
		return c == class or (c == "BasePart" and (class == "Part" or class == "MeshPart" or class == "WedgePart"))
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
	function methods.FindFirstChild(_, name: string): any
		for _, c in raw._children do
			if c.Name == name then
				return c
			end
		end
		return nil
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
				if old == v then
					return
				end
				if old then
					local subtree = getSubtree(self)
					local ancestors = getAncestors(self)
					-- Fire DescendantRemoving before detaching (matches Roblox engine order)
					for _, anc in ancestors do
						for _, node in subtree do
							anc.DescendantRemoving:Fire(node)
						end
					end
					local idx = table.find(old._children, self)
					if idx then
						table.remove(old._children, idx)
					end
					raw._parent = nil
					old.ChildRemoved:Fire(self)
				end
				raw._parent = v
				if v then
					table.insert(v._children, self)
					v.ChildAdded:Fire(self)
					local subtree = getSubtree(self)
					local ancestors = getAncestors(self)
					for _, anc in ancestors do
						for _, node in subtree do
							anc.DescendantAdded:Fire(node)
						end
					end
				end
			else
				raw[k] = v
			end
		end,
	})
end

local function sampleManifest(): any
	return {
		format = "parallax_hlod_manifest_v1",
		world = "HarborKeep",
		atlas = "build/worlds/hlod/hlod_skyline_atlas.png",
		atlas_normal = "build/worlds/hlod/hlod_skyline_normal.png",
		atlas_roughness = "build/worlds/hlod/hlod_skyline_roughness.png",
		atlas_size = 512,
		cell_size = 256,
		hlod_distance = 384,
		descriptors = {
			{
				Name = "HLOD_cell_0_0",
				ClassName = "MeshPart",
				kind = "cell",
				cell = { 0, 0 },
				cell_key = "cell_0_0",
				cell_id = "0_0",
				obj = "build/worlds/hlod/cell_0_0.obj",
				Properties = {
					Anchored = true,
					CanCollide = false,
					CanQuery = false,
					CanTouch = false,
					CastShadow = false,
					RenderFidelity = "Performance",
					Size = { Vector3 = { 210, 96, 200 } },
					InitialSize = { Vector3 = { 210, 96, 200 } },
					CFrame = {
						CFrame = {
							position = { 128, 48, 128 },
							orientation = { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } },
						},
					},
				},
			},
			{
				Name = "HLOD_cell_1_0",
				ClassName = "MeshPart",
				kind = "cell",
				cell = { 1, 0 },
				cell_key = "cell_1_0",
				cell_id = "1_0",
				obj = "build/worlds/hlod/cell_1_0.obj",
				Properties = {
					Anchored = true,
					CanCollide = false,
					CanQuery = false,
					CanTouch = false,
					CastShadow = false,
					RenderFidelity = "Performance",
					Size = { Vector3 = { 180, 60, 190 } },
					InitialSize = { Vector3 = { 180, 60, 190 } },
					CFrame = {
						CFrame = {
							position = { 384, 30, 128 },
							orientation = { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } },
						},
					},
				},
			},
			{
				Name = "HLOD_horizon_q1",
				ClassName = "MeshPart",
				kind = "horizon",
				quadrant = 1,
				cell_key = "horizon_q1",
				obj = "build/worlds/hlod/horizon_q1.obj",
				Properties = {
					Anchored = true,
					CanCollide = false,
					CanQuery = false,
					CanTouch = false,
					CastShadow = false,
					RenderFidelity = "Performance",
					Size = { Vector3 = { 1830, 460, 1830 } },
					InitialSize = { Vector3 = { 1830, 460, 1830 } },
					CFrame = {
						CFrame = {
							position = { 915, 230, 915 },
							orientation = { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } },
						},
					},
				},
			},
		},
	}
end

local function sampleIds(): any
	return {
		worldmeshes = {
			HLOD_cell_0_0 = "700001",
			cell_1_0 = "rbxassetid://700002",
			horizon_q1 = "700003",
		},
		worldtextures = {
			hlod_skyline_atlas = "800001",
			hlod_skyline_normal = "800002",
			hlod_skyline_roughness = "800003",
		},
	}
end

return function()
	test.suite("RojoEmitter.emitHlod: Persistent KitWorldHlod MeshParts and live Rojo build", function()
		test.case("emits Persistent Model with non-colliding MeshParts, SurfaceAppearance, and KitHlodCell", function()
			check.equal(RojoEmitter.emitHlod(nil, nil), nil)
			check.equal(RojoEmitter.emitHlod({ descriptors = {} }, {}), nil)

			local model = RojoEmitter.emitHlod(sampleManifest(), sampleIds())
			check.truthy(model ~= nil)
			check.equal(model.Name, "KitWorldHlod")
			check.equal(model.ClassName, "Model")
			check.equal(model.Properties.ModelStreamingMode, "Persistent")
			check.equal(model.Properties.Attributes.Attributes.KitHlodWorld.String, "HarborKeep")
			check.equal(model.Properties.Attributes.Attributes.KitHlodCellSize.Float64, 256)
			check.equal(model.Properties.Attributes.Attributes.KitHlodDistance.Float64, 384)
			check.equal(#model.Children, 3)

			local c0 = model.Children[1]
			check.equal(c0.Name, "HLOD_cell_0_0")
			check.equal(c0.ClassName, "MeshPart")
			check.equal(c0.Properties.Anchored, true)
			check.equal(c0.Properties.CanCollide, false)
			check.equal(c0.Properties.CanQuery, false)
			check.equal(c0.Properties.CanTouch, false)
			check.equal(c0.Properties.CastShadow, false)
			check.equal(c0.Properties.RenderFidelity, "Performance")
			check.equal(c0.Properties.MeshId, "rbxassetid://700001")
			check.equal(c0.Properties.Attributes.Attributes.KitHlodCell.String, "c0_0")
			check.equal(c0.Properties.Attributes.Attributes.KitHlodKind.String, "cell")
			check.equal(c0.Properties.Attributes.Attributes.KitNativeMesh.Bool, true)
			check.equal(#c0.Children, 1)
			local sa = c0.Children[1]
			check.equal(sa.ClassName, "SurfaceAppearance")
			check.equal(sa.Properties.ColorMap, "rbxassetid://800001")
			check.equal(sa.Properties.NormalMap, "rbxassetid://800002")
			check.equal(sa.Properties.RoughnessMap, "rbxassetid://800003")

			local c1 = model.Children[2]
			check.equal(c1.Properties.MeshId, "rbxassetid://700002")
			check.equal(c1.Properties.Attributes.Attributes.KitHlodCell.String, "c1_0")

			-- Horizon quarter has KitHlodHorizon=true and NO KitHlodCell so it stays permanently visible
			local h1 = model.Children[3]
			check.equal(h1.Name, "HLOD_horizon_q1")
			check.equal(h1.Properties.MeshId, "rbxassetid://700003")
			check.equal(h1.Properties.Attributes.Attributes.KitHlodKind.String, "horizon")
			check.equal(h1.Properties.Attributes.Attributes.KitHlodHorizon.Bool, true)
			check.equal(h1.Properties.Attributes.Attributes.KitHlodCell, nil)
		end)

		test.case("Rojo 7.7 builds KitWorldHlod model cleanly into valid .rbxlx", function()
			local tmp = "build/_spec_hlod_rojo"
			if fs.isDir(tmp) then
				fs.removeDir(tmp)
			end
			fs.writeDir(tmp)

			local hlodModel = RojoEmitter.emitHlod(sampleManifest(), sampleIds())
			fs.writeFile(`{tmp}/KitWorldHlod.model.json`, serde.encode("json", hlodModel, true))
			fs.writeFile(
				`{tmp}/default.project.json`,
				serde.encode("json", {
					name = "HlodProbe",
					tree = {
						["$className"] = "DataModel",
						Workspace = {
							["$className"] = "Workspace",
							KitWorld = {
								["$className"] = "Folder",
								KitWorldHlod = { ["$path"] = "KitWorldHlod.model.json" },
							},
						},
					},
				}, true)
			)

			local res = process.exec("rojo", { "build", `{tmp}/default.project.json`, "-o", `{tmp}/out.rbxlx` })
			local okBuild = res.ok and fs.isFile(`{tmp}/out.rbxlx`)
			local xml = if okBuild then fs.readFile(`{tmp}/out.rbxlx`) else ""
			fs.removeDir(tmp)

			check.truthy(okBuild, res.stderr)
			check.truthy(string.find(xml, "KitWorldHlod", 1, true) ~= nil)
			check.truthy(string.find(xml, '<Item class="MeshPart"', 1, true) ~= nil)
			check.truthy(string.find(xml, "rbxassetid://700001", 1, true) ~= nil)
			check.truthy(string.find(xml, '<Item class="SurfaceAppearance"', 1, true) ~= nil)
			check.truthy(string.find(xml, "rbxassetid://800001", 1, true) ~= nil)
			check.truthy(string.find(xml, "rbxassetid://800002", 1, true) ~= nil)
			check.truthy(string.find(xml, "rbxassetid://800003", 1, true) ~= nil)
			check.truthy(string.find(xml, "AttributesSerialize", 1, true) ~= nil)

			local place = roblox.deserializePlace(xml)
			local ws = place:GetService("Workspace")
			local kw = ws:FindFirstChild("KitWorld")
			local builtHlod = kw and kw:FindFirstChild("KitWorldHlod")
			check.truthy(builtHlod ~= nil)
			check.equal(builtHlod:GetAttribute("KitHlodWorld"), "HarborKeep")
			local builtC0 = builtHlod:FindFirstChild("HLOD_cell_0_0")
			check.truthy(builtC0 ~= nil)
			check.equal(builtC0:GetAttribute("KitHlodCell"), "c0_0")
			check.equal(builtC0:GetAttribute("KitNativeMesh"), true)
			check.equal(builtC0.CanCollide, false)
			check.equal(builtC0.CanQuery, false)
			check.equal(builtC0.CanTouch, false)
			check.equal(builtC0.CastShadow, false)
			local builtH1 = builtHlod:FindFirstChild("HLOD_horizon_q1")
			check.truthy(builtH1 ~= nil)
			check.equal(builtH1:GetAttribute("KitHlodHorizon"), true)
			check.equal(builtH1:GetAttribute("KitHlodCell"), nil)
		end)
	end)

	test.suite("WorldHlod runtime controller: StreamingEnabled proxy visibility swapper", function()
		local function makeScene()
			local root = makeMockInstance("Folder", { Name = "KitWorld" })
			local hlod = makeMockInstance("Model", { Name = "KitWorldHlod" })
			hlod.Parent = root

			local p00 = makeMockInstance("MeshPart", { Name = "HLOD_cell_0_0", Transparency = 0 })
			p00:SetAttribute("KitHlodCell", "c0_0")
			p00:SetAttribute("KitHlodKind", "cell")
			p00.Parent = hlod

			local p10 = makeMockInstance("MeshPart", { Name = "HLOD_cell_1_0", Transparency = 0 })
			p10:SetAttribute("KitHlodCell", "c1_0")
			p10:SetAttribute("KitHlodKind", "cell")
			p10.Parent = hlod

			local horizon = makeMockInstance("MeshPart", { Name = "HLOD_horizon_q1", Transparency = 0 })
			horizon:SetAttribute("KitHlodKind", "horizon")
			horizon:SetAttribute("KitHlodHorizon", true)
			horizon.Parent = hlod

			local deps = {
				root = function()
					return root
				end,
				warn = function() end,
			}
			return root, hlod, p00, p10, horizon, deps
		end

		test.case("normalizes cell keys across compiler, baker, and attribute formats", function()
			check.equal(WorldHlod.normalizeKey("c0_0"), "0_0")
			check.equal(WorldHlod.normalizeKey("cell_-2_5"), "-2_5")
			check.equal(WorldHlod.normalizeKey("HLOD_cell_3_-1"), "3_-1")
			check.equal(WorldHlod.normalizeKey("District_c4_-2"), "4_-2")
			check.equal(WorldHlod.normalizeKey("KeepPlaza"), "KeepPlaza")
		end)

		test.case("hides proxy on cell mount, avoids multi-group flicker, restores synchronously on unmount", function()
			local root, _, p00, p10, horizon, deps = makeScene()
			local ctrl = WorldHlod.attach(deps)

			-- Initially all proxies visible
			check.equal(p00.Transparency, 0)
			check.equal(p10.Transparency, 0)
			check.equal(horizon.Transparency, 0)
			check.equal(ctrl.isHidden("c0_0"), false)
			check.equal(ctrl.stats().proxies, 2)
			check.equal(ctrl.stats().hidden, 0)

			-- Stream in first cell group for (0, 0)
			local buildings00 = makeMockInstance("Model", { Name = "Buildings_c0_0" })
			buildings00.Parent = root
			check.equal(p00.Transparency, 1)
			check.equal(p10.Transparency, 0)
			check.equal(horizon.Transparency, 0)
			check.equal(ctrl.isHidden("0_0"), true)
			check.equal(ctrl.stats().hideWrites, 1)
			check.equal(ctrl.stats().showWrites, 0)

			-- Stream in second group for SAME cell (0, 0): stays hidden with ZERO redundant writes/flicker
			local streets00 = makeMockInstance("Model", { Name = "Streets_c0_0" })
			streets00.Parent = root
			check.equal(p00.Transparency, 1)
			check.equal(ctrl.stats().residentModels, 2)
			check.equal(ctrl.stats().hideWrites, 1)

			-- Unmount first group while second group is still resident: MUST remain hidden (zero overlap/gap flicker)
			buildings00.Parent = nil
			check.equal(p00.Transparency, 1)
			check.equal(ctrl.isHidden("c0_0"), true)
			check.equal(ctrl.stats().showWrites, 0)

			-- Unmount last group for cell (0, 0): proxy restores synchronously (zero pop-in gap)
			streets00.Parent = nil
			check.equal(p00.Transparency, 0)
			check.equal(ctrl.isHidden("c0_0"), false)
			check.equal(ctrl.stats().showWrites, 1)
			check.equal(horizon.Transparency, 0)

			-- Explicit KitHlodCell attribute matching on a model without _c<x>_<z> suffix
			local customCell = makeMockInstance("Model", { Name = "HarborQuarter" })
			customCell:SetAttribute("KitHlodCell", "cell_1_0")
			customCell.Parent = root
			check.equal(p10.Transparency, 1)
			check.equal(p00.Transparency, 0)
			customCell.Parent = nil
			check.equal(p10.Transparency, 0)

			ctrl.stop()
		end)

		test.case("handles pre-resident cells, requireParts mode, and clean stop() teardown", function()
			local root, _, p00, p10, _, deps = makeScene()

			-- Pre-resident cell already mounted before controller starts
			local pre = makeMockInstance("Model", { Name = "Town_c0_0" })
			local prePart = makeMockInstance("Part", { Name = "Floor" })
			prePart.Parent = pre
			pre.Parent = root

			local ctrl = WorldHlod.start(deps, { requireParts = true })
			check.equal(p00.Transparency, 1)
			check.equal(p10.Transparency, 0)

			-- Empty streaming container for cell (1, 0) arrives before its geometry: proxy stays visible (zero gap)
			local emptyCell = makeMockInstance("Model", { Name = "Town_c1_0" })
			emptyCell.Parent = root
			check.equal(p10.Transparency, 0)

			-- First geometry part arrives inside container: proxy hides immediately
			local wall = makeMockInstance("Part", { Name = "Wall" })
			wall.Parent = emptyCell
			check.equal(p10.Transparency, 1)

			-- Geometry streams out of container: proxy restores immediately
			wall.Parent = nil
			check.equal(p10.Transparency, 0)

			-- stop() disconnects listeners and restores all proxies
			WorldHlod.stop()
			check.equal(p00.Transparency, 0)
			check.equal(p10.Transparency, 0)
			check.equal(root.DescendantAdded.count(), 0)
			check.equal(root.DescendantRemoving.count(), 0)

			-- Mounting after stop() has no effect
			local after = makeMockInstance("Model", { Name = "After_c1_0" })
			after.Parent = root
			check.equal(p10.Transparency, 0)
			check.equal(ctrl.stats().residentModels, 0)
		end)
	end)
end
