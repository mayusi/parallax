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
