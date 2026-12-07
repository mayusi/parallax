-- meshpart_emitter.luau — emit native Roblox MeshPart + SurfaceAppearance in Rojo .model.json when uploaded IDs
-- exist, with automatic perf flags on decorative/non-colliding meshes and clean KitMesh placeholder fallback for
-- offline drafts.
local Rules = require("../../../../src/kit/WorldMeshRules")

local MeshPartEmitter = {}

local IDENTITY = { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } }

local function toUri(id: any): string?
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

local function cloneAttrs(src: { [string]: any }?): { [string]: any }
	local out: { [string]: any } = {}
	if type(src) == "table" then
		for k, v in src do
			out[k] = v
		end
	end
	return out
end

local function hasSurfaceChild(childrenList: { any }?): boolean
	for _, c in childrenList or {} do
		if c.kind == "surface" then
			return true
		end
	end
	return false
end

-- Emit a Rojo node for a compiled world mesh Part:
--   * Uploaded (`meshId` present): native `MeshPart` with `CollisionFidelity`, `RenderFidelity`, child `SurfaceAppearance`
--     (or `TextureID` fallback), and `CanQuery=false, CanTouch=false, CastShadow=false` defaults when non-colliding.
--   * Offline draft (`meshId` missing): invisible `KitMesh` `Part` placeholder so `WorldMeshes.luau` / `KitBlockout`
--     fallback preserves visual & collision parity.
function MeshPartEmitter.emit(
	p: any,
	encodeChildren: ({ any }?, { [string]: any }?) -> { any }?,
	encodeAttributes: ({ [string]: any }) -> { [string]: any },
	particles: { [string]: any }?
): any
	local attrs = cloneAttrs(p.attributes)
	local meshId = toUri(p.meshId or attrs.MeshId)
	local textureId = toUri(p.textureId or attrs.TextureId)
	local collide = (p.meshCollide == true) or (attrs.Collide == true) or (p.collide == true)

	if meshId then
		local defaultCollision, defaultRender = Rules.fidelity(collide)
		local canQuery: boolean? = nil
		local canTouch: boolean? = nil
		local castShadow: boolean? = nil

		if not collide then
			-- Decorative trim, foliage, clutter, and unseen-collision shells should not pay raycast, touch, or shadow cost
			-- unless explicitly requested.
			canQuery = if p.query == true then nil else false
			canTouch = if p.touch == true then nil else false
			castShadow = if p.castShadow == true then nil else false
		else
			if p.query == false then
				canQuery = false
			end
			if p.touch == false then
				canTouch = false
			end
			if p.castShadow == false then
				castShadow = false
			end
		end

		local props: { [string]: any } = {
			Anchored = if p.anchored == nil then true else p.anchored,
			CanCollide = collide,
			CanQuery = canQuery,
			CanTouch = canTouch,
			CastShadow = castShadow,
			CollisionFidelity = p.collisionFidelity or defaultCollision,
			RenderFidelity = p.renderFidelity or defaultRender,
			MeshId = meshId,
			Size = { Vector3 = p.size },
			CFrame = { CFrame = { position = p.pos, orientation = p.rot or IDENTITY } },
			Color = { Color3uint8 = { math.floor(p.color[1]), math.floor(p.color[2]), math.floor(p.color[3]) } },
			Material = p.material,
			Transparency = if p.meshTransparency ~= nil then p.meshTransparency else 0,
		}
		if type(p.meshInitialSize) == "table" then
			props.InitialSize = { Vector3 = p.meshInitialSize }
		end

		local hasSurface = hasSurfaceChild(p.children)
		local autoSurfaceProps: { [string]: any }? = nil
		if not hasSurface and type(p.surfaceMaps) == "table" then
			local sm = p.surfaceMaps
			local colorMap = toUri(sm.ColorMap or sm.color or sm.colorMap)
			local normalMap = toUri(sm.NormalMap or sm.normal or sm.normalMap)
			local roughMap = toUri(sm.RoughnessMap or sm.roughness or sm.roughnessMap)
			local metalMap = toUri(sm.MetalnessMap or sm.metallic or sm.metalness or sm.metalnessMap)
			if colorMap or normalMap or roughMap or metalMap then
				autoSurfaceProps = {
					ColorMap = colorMap,
					NormalMap = normalMap,
					RoughnessMap = roughMap,
					MetalnessMap = metalMap,
					AlphaMode = sm.AlphaMode or "Overlay",
				}
				hasSurface = true
			end
		end
		if not hasSurface and textureId then
			props.TextureID = textureId
		end

		-- Stamp lightweight native metadata; MeshId/TextureId are already first-class properties on the MeshPart.
		attrs.KitMesh = attrs.KitMesh or p.mesh
		attrs.KitNativeMesh = true
		attrs.MeshId = nil
		attrs.TextureId = nil
		if next(attrs) ~= nil then
			props.Attributes = encodeAttributes(attrs)
		end

		local kids = if encodeChildren then encodeChildren(p.children, particles) else nil
		if autoSurfaceProps then
			kids = kids or {}
			table.insert(kids, {
				Name = "SurfaceAppearance",
				ClassName = "SurfaceAppearance",
				Properties = autoSurfaceProps,
			})
		end
		return {
			Name = p.mesh or p.name,
			ClassName = "MeshPart",
			Properties = props,
			Children = kids,
		}
	end

	-- Offline draft fallback: invisible Part placeholder named "KitMesh"
	local props: { [string]: any } = {
		Anchored = if p.anchored == nil then true else p.anchored,
		CanCollide = p.collide == true,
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
	if p.attributes then
		props.Attributes = encodeAttributes(p.attributes)
	end
	local kids = if encodeChildren then encodeChildren(p.children, particles) else nil
	return {
		Name = p.name,
		ClassName = p.class or "Part",
		Properties = props,
		Children = kids,
	}
end

return MeshPartEmitter
