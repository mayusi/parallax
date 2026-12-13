-- StageEmitter.luau — v5.0 living motion (spring/breathe), `shape: "links"` pooled 3D chain links,
-- and `emitAlong` spine/head/tail attachment tracking for VfxStage.
local StageHelpers = require("./StageHelpers")
local VfxShells = require("../VfxShells")
local VfxTech = require("../VfxTech")

local StageEmitter = {}

-- Evaluates sinusoidal v5.0 `breathe` scale multiplier along optional `axis` (default [1, 1, 1]).
function StageEmitter.evalBreathe(cfg: any, age: number): { number }
	if type(cfg) ~= "table" then
		return { 1, 1, 1 }
	end
	local amp = if type(cfg.amp) == "number" then cfg.amp else 0.06
	local freq = if type(cfg.freq) == "number" then cfg.freq else 2.2
	local axis = if type(cfg.axis) == "table" then cfg.axis else { 1, 1, 1 }
	local s = math.sin(age * freq * (math.pi * 2)) * amp
	return {
		1 + s * (axis[1] or 1),
		1 + s * (axis[2] or 1),
		1 + s * (axis[3] or 1),
	}
end

-- Steps a 3D spring state table { pos = {x,y,z}, vel = {x,y,z}, init = bool } toward target {x,y,z}.
function StageEmitter.stepVecSpring(state: any, target: { number }, dt: number, cfg: any): { number }
	if not state.init then
		state.init = true
		state.pos = { target[1], target[2], target[3] }
		state.vel = { 0, 0, 0 }
		return state.pos
	end
	local nextPos, nextVel = VfxTech.stepSpring(state.pos, state.vel, target, dt, cfg.freq, cfg.damp, cfg.response)
	state.pos = nextPos
	state.vel = nextVel
	return nextPos
end

-- Resolves live attachment CFrame for v5.0 `emitAlong = { layer: string, mode?: "spine"|"head"|"tail" }`.
-- Falls back cleanly to `fallbackCF` when target layer frame is absent.
function StageEmitter.resolveEmitAlongCF(
	el: any,
	u: number,
	layerFrames: { [string]: any }?,
	layerSpines: { [string]: { any } }?,
	fallbackCF: any
): any
	local ea = el.emitAlong
	if type(ea) ~= "table" or type(ea.layer) ~= "string" or ea.layer == "" then
		return fallbackCF
	end
	local mode = ea.mode or "head"
	local spine = layerSpines and layerSpines[ea.layer]
	if type(spine) == "table" and #spine > 0 then
		local idx = 1
		if mode == "tail" then
			idx = #spine
		elseif mode == "spine" then
			idx = math.clamp(math.floor(math.clamp(u, 0, 1) * (#spine - 1) + 0.5) + 1, 1, #spine)
		end
		local entry = spine[idx]
		if entry ~= nil and entry.cframe ~= nil then
			return entry.cframe
		end
	end
	local lf = layerFrames and layerFrames[ea.layer]
	if lf ~= nil then
		return lf
	end
	return fallbackCF
end

-- Extracts spine polyline points from a baked spine sequence frame (supports both [[x,y,z], ...] and flat [x,y,z,...]).
function StageEmitter.extractSpineFrame(seqData: any, age: number, fps: number?, loop: boolean?): { { number } }
	if type(seqData) ~= "table" or type(seqData.frames) ~= "table" or #seqData.frames == 0 then
		return {}
	end
	local frames = seqData.frames
	local n = #frames
	local rate = if type(fps) == "number" and fps > 0 then fps else (seqData.fps or 30)
	local f = age * rate
	f = if loop == true then f % n else math.clamp(f, 0, n - 1)
	local a = math.floor(f)
	local b = if loop == true then (a + 1) % n else math.min(a + 1, n - 1)
	local t = f - a
	local fa, fb = frames[a + 1], frames[b + 1]
	if type(fa) ~= "table" or #fa == 0 then
		return {}
	end
	local out: { { number } } = {}
	if type(fa[1]) == "table" then
		for i = 1, #fa do
			local pa, pb = fa[i], fb[i] or fa[i]
			table.insert(out, {
				pa[1] + (pb[1] - pa[1]) * t,
				pa[2] + (pb[2] - pa[2]) * t,
				pa[3] + (pb[3] - pa[3]) * t,
			})
		end
	else
		local count = #fa // 3
		for i = 0, count - 1 do
			local k = i * 3
			table.insert(out, {
				fa[k + 1] + ((fb[k + 1] or fa[k + 1]) - fa[k + 1]) * t,
				fa[k + 2] + ((fb[k + 2] or fa[k + 2]) - fa[k + 2]) * t,
				fa[k + 3] + ((fb[k + 3] or fa[k + 3]) - fa[k + 3]) * t,
			})
		end
	end
	return out
end

-- Builds a pooled VfxShells link assembly for `shape: "links"` (e.g. forged 3D iron chain links along a Verlet spine).
function StageEmitter.buildLinksAssembly(
	el: any,
	o: any,
	root: Instance,
	textures: any,
	scale: number,
	layerSpines: { [string]: { any } }?
): any
	local params = if type(el.params) == "table" then el.params else {}
	local shellName = if type(el.shell) == "string" and el.shell ~= "" then el.shell else "chain_link_forged"
	local maxCount = math.clamp(math.floor(if type(params.count) == "number" then params.count else 28), 1, 64)
	local linkLen = if type(params.linkLength) == "number" then params.linkLength else 0.45
	local twist90 = params.twist90 ~= false
	local seqData = if o.seq and type(params.seq) == "string" then o.seq(params.seq) else params.data
	local folder = Instance.new("Folder")
	folder.Name = "Links_" .. tostring(el.name or "")
	folder.Parent = root

	local poolLinks: { any } = {}
	for _ = 1, maxCount do
		local b = VfxShells.acquire(shellName)
		if b then
			StageHelpers.configureMeshPart(b.part, el, textures, folder)
			table.insert(poolLinks, b)
		else
			local p = Instance.new("Part")
			p.Name = "Link"
			p.Anchored, p.CanCollide, p.CanQuery, p.CanTouch, p.CastShadow, p.Massless =
				true, false, false, false, false, true
			p.Size = Vector3.new(0.3, 0.25, linkLen)
			StageHelpers.configureMeshPart(p, el, textures, folder)
			table.insert(poolLinks, {
				part = p,
				native = p.Size,
				destroy = function()
					p:Destroy()
				end,
			})
		end
	end

	return {
		update = function(age: number, baseCF: CFrame, grow: Vector3, transp: number, col: Color3)
			local pts = StageEmitter.extractSpineFrame(seqData, age, params.fps, params.loop == true)
			local scaledPts: { { number } } = table.create(#pts)
			for i, pt in pts do
				scaledPts[i] = { pt[1] * scale, pt[2] * scale, pt[3] * scale }
			end
			local links = VfxTech.chainLinks(scaledPts, linkLen * scale, twist90, #poolLinks)
			if layerSpines and type(el.name) == "string" then
				local worldLinks = table.create(#links)
				for i, lk in links do
					worldLinks[i] = {
						cframe = if lk.cframe ~= nil then baseCF * lk.cframe else baseCF,
					}
				end
				layerSpines[el.name] = worldLinks
			end
			for i, b in poolLinks do
				local lk = links[i]
				if lk and lk.cframe ~= nil then
					b.part.Size = b.native * grow
					b.part.CFrame = baseCF * lk.cframe
					b.part.Transparency = transp
					b.part.Color = col
				else
					b.part.Transparency = 1
				end
			end
		end,
		hide = function()
			for _, b in poolLinks do
				b.part.Transparency = 1
			end
		end,
		destroy = function()
			for _, b in poolLinks do
				b.destroy()
			end
			folder:Destroy()
		end,
	}
end

return StageEmitter
