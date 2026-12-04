--!strict
-- AnimRootGuard.luau — Server-side validator for client-owned root-motion travel (Deep-Dive Sec 4E).
--
-- Root motion runs smoothly on the owning client, but the server must never blindly trust an
-- arbitrary client position jump after a dash, lunge, or dodge roll. This module validates
-- claimed horizontal & vertical displacement against the move's declared root_travel envelope
-- plus an explicit network/physics grace margin.

export type MoveTravelSpec = {
	name: string,
	maxHorizontalStuds: number,
	maxVerticalStuds: number?,
	durationSeconds: number,
	graceStuds: number?,
}

export type ValidationResult = {
	ok: boolean,
	reason: string?,
	claimedHorizontal: number,
	allowedHorizontal: number,
	claimedVertical: number,
	allowedVertical: number,
	clampedPosition: { x: number, y: number, z: number }?,
}

local AnimRootGuard = {}

AnimRootGuard.DEFAULT_GRACE_STUDS = 1.75
AnimRootGuard.DEFAULT_MAX_VERTICAL_STUDS = 4.5
AnimRootGuard.DEFAULT_WARP_SCALE = 1.6

local function parseRowXZ(row: any): (number?, number?)
	if type(row) == "string" then
		local xs, zs = string.match(row, "^%s*([%-%.%d]+)%s+([%-%.%d]+)")
		local x, z = tonumber(xs), tonumber(zs)
		if x and z then
			return x, z
		end
	elseif type(row) == "table" then
		local x = tonumber(row[1] or row.x)
		local z = tonumber(row[2] or row.z)
		if x and z then
			return x, z
		end
	end
	return nil, nil
end

-- Compute maximum horizontal root travel (in studs) from Meta.<clip>.root rows ("x z yaw" strings or { x, z } rows).
function AnimRootGuard.maxTravelFromRows(rows: { any }?): number
	if type(rows) ~= "table" or #rows < 2 then
		return 0
	end
	local x0, z0 = parseRowXZ(rows[1])
	if x0 == nil or z0 == nil then
		return 0
	end
	local maxDist = 0
	for i = 2, #rows do
		local x, z = parseRowXZ(rows[i])
		if x ~= nil and z ~= nil then
			local dx, dz = x - x0, z - z0
			local d = math.sqrt(dx * dx + dz * dz)
			if d > maxDist then
				maxDist = d
			end
		end
	end
	return maxDist
end

-- Build a MoveTravelSpec from move data (explicit move.rootTravel) and/or compiled clip metadata (Meta.<clip>.root).
-- Returns nil for stationary moves that declare no root travel.
function AnimRootGuard.specFromMove(name: string, move: any, clipMeta: any?): MoveTravelSpec?
	if type(move) ~= "table" then
		return nil
	end
	local duration = 0.5
	if type(clipMeta) == "table" and type(clipMeta.duration) == "number" and clipMeta.duration > 0 then
		duration = clipMeta.duration
	elseif type(move.frames) == "table" then
		local fps = math.max(1, tonumber(move.frames.fps) or 60)
		local total = (tonumber(move.frames.startup) or 0)
			+ (tonumber(move.frames.active) or 1)
			+ (tonumber(move.frames.recovery) or 0)
		if total > 0 then
			duration = total / fps
		end
	end

	local explicit = move.rootTravel or move.root_travel
	if type(explicit) == "table" then
		local maxH = tonumber(explicit.maxHorizontalStuds or explicit.max_horizontal_studs)
		if maxH and maxH >= 0 then
			return {
				name = name,
				maxHorizontalStuds = maxH,
				maxVerticalStuds = tonumber(explicit.maxVerticalStuds or explicit.max_vertical_studs),
				durationSeconds = tonumber(explicit.durationSeconds or explicit.duration_seconds) or duration,
				graceStuds = tonumber(explicit.graceStuds or explicit.grace_studs),
			}
		end
	end

	if type(clipMeta) == "table" and type(clipMeta.root) == "table" and #clipMeta.root >= 2 then
		local rawTravel = AnimRootGuard.maxTravelFromRows(clipMeta.root)
		if rawTravel > 0.05 then
			local warp = move.warp or clipMeta.warp
			local scale = 1
			if type(warp) == "table" then
				local ms = tonumber(warp.maxScale or warp.max_scale)
				scale = if ms and ms > 1 then ms else AnimRootGuard.DEFAULT_WARP_SCALE
			end
			return {
				name = name,
				maxHorizontalStuds = rawTravel * scale,
				maxVerticalStuds = AnimRootGuard.DEFAULT_MAX_VERTICAL_STUDS,
				durationSeconds = duration,
				graceStuds = AnimRootGuard.DEFAULT_GRACE_STUDS,
			}
		end
	end

	return nil
end

local function vecDelta(
	startPos: { x: number, y: number, z: number },
	endPos: { x: number, y: number, z: number }
): (number, number, number)
	local dx = endPos.x - startPos.x
	local dy = endPos.y - startPos.y
	local dz = endPos.z - startPos.z
	return dx, dy, dz
end

function AnimRootGuard.validateTravel(
	startPos: { x: number, y: number, z: number },
	endPos: { x: number, y: number, z: number },
	elapsedSeconds: number,
	spec: MoveTravelSpec
): ValidationResult
	local dx, dy, dz = vecDelta(startPos, endPos)
	local horiz = math.sqrt(dx * dx + dz * dz)
	local vert = math.abs(dy)
	local grace = if spec.graceStuds ~= nil then math.max(0, spec.graceStuds) else AnimRootGuard.DEFAULT_GRACE_STUDS
	local maxVert = if spec.maxVerticalStuds ~= nil
		then math.max(0, spec.maxVerticalStuds)
		else AnimRootGuard.DEFAULT_MAX_VERTICAL_STUDS

	local dur = math.max(0.05, spec.durationSeconds)
	local frac = math.clamp(math.max(0, elapsedSeconds) / dur, 0, 1.25)
	-- Scale allowed envelope smoothly with elapsed fraction while preserving grace buffer for latency jitter
	local allowedHoriz = math.max(0, spec.maxHorizontalStuds) * math.min(1, frac + 0.15) + grace
	local allowedVert = maxVert + grace * 0.5

	if horiz > allowedHoriz then
		local scale = if horiz > 1e-5 then allowedHoriz / horiz else 0
		return {
			ok = false,
			reason = string.format(
				"root_travel_exceeded: %s moved %.2f studs horizontally (allowed %.2f)",
				spec.name,
				horiz,
				allowedHoriz
			),
			claimedHorizontal = horiz,
			allowedHorizontal = allowedHoriz,
			claimedVertical = vert,
			allowedVertical = allowedVert,
			clampedPosition = {
				x = startPos.x + dx * scale,
				y = startPos.y + math.clamp(dy, -allowedVert, allowedVert),
				z = startPos.z + dz * scale,
			},
		}
	end

	if vert > allowedVert then
		return {
			ok = false,
			reason = string.format(
				"root_vertical_exceeded: %s moved %.2f studs vertically (allowed %.2f)",
				spec.name,
				vert,
				allowedVert
			),
			claimedHorizontal = horiz,
			allowedHorizontal = allowedHoriz,
			claimedVertical = vert,
			allowedVertical = allowedVert,
			clampedPosition = {
				x = endPos.x,
				y = startPos.y + math.clamp(dy, -allowedVert, allowedVert),
				z = endPos.z,
			},
		}
	end

	return {
		ok = true,
		reason = nil,
		claimedHorizontal = horiz,
		allowedHorizontal = allowedHoriz,
		claimedVertical = vert,
		allowedVertical = allowedVert,
		clampedPosition = nil,
	}
end

return AnimRootGuard
