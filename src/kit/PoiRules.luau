--!strict
-- PoiRules.luau — Pure rules & validation for Enterable Building and Area POI interactivity.
-- Zero Roblox globals so Lune unit tests verify door kinematics, cooldown gating, tag parsing,
-- and spec validation directly offline.

local PoiRules = {}

PoiRules.VALID_TYPES = {
	door = true,
	elevator = true,
	switch = true,
	terminal = true,
	seat = true,
	area_trigger = true,
}

PoiRules.TAG_BY_TYPE = {
	door = "KitPoiDoor",
	elevator = "KitPoiElevator",
	switch = "KitPoiSwitch",
	terminal = "KitPoiTerminal",
	seat = "KitPoiSeat",
	area_trigger = "KitPoiArea",
}

PoiRules.MIN_DOOR_WIDTH = 4.5
PoiRules.MIN_DOOR_HEIGHT = 8.5
PoiRules.DEFAULT_RANGE = 9.0
PoiRules.DEFAULT_COOLDOWN = 0.5

export type DoorMotion = {
	dx: number,
	dy: number,
	dz: number,
	yawDeg: number,
}

local function finite(x: unknown): boolean
	return type(x) == "number" and x == x and x ~= math.huge and x ~= -math.huge
end

-- Validate a single POI descriptor table; returns (ok, issues).
function PoiRules.validateSpec(spec: any): (boolean, { string })
	local issues: { string } = {}
	if type(spec) ~= "table" then
		return false, { "POI spec must be a table" }
	end
	local kind = if type(spec.type) == "string" then string.lower(spec.type) else ""
	if not PoiRules.VALID_TYPES[kind] then
		table.insert(issues, `unknown POI type "{kind}"`)
		return false, issues
	end
	if type(spec.id) ~= "string" or spec.id == "" then
		table.insert(issues, "POI spec requires non-empty string 'id'")
	end
	if spec.cooldown ~= nil then
		if not finite(spec.cooldown) or (spec.cooldown :: number) < 0 then
			table.insert(issues, "cooldown must be a non-negative number")
		end
	end
	if spec.range ~= nil then
		if not finite(spec.range) or (spec.range :: number) < 2 or (spec.range :: number) > 40 then
			table.insert(issues, "range must be in [2, 40] studs")
		end
	end
	if kind == "door" then
		local style = if type(spec.style) == "string" then string.lower(spec.style) else "hinged"
		if style ~= "hinged" and style ~= "sliding" then
			table.insert(issues, `door style must be "hinged" or "sliding" (got "{style}")`)
		end
		if type(spec.size) == "table" then
			local w, h = spec.size[1], spec.size[2]
			if
				not finite(w)
				or not finite(h)
				or (w :: number) < PoiRules.MIN_DOOR_WIDTH
				or (h :: number) < PoiRules.MIN_DOOR_HEIGHT
			then
				table.insert(
					issues,
					`door size must be >= {PoiRules.MIN_DOOR_WIDTH}x{PoiRules.MIN_DOOR_HEIGHT} studs for R6/R15 clearance`
				)
			end
		end
	elseif kind == "elevator" then
		if type(spec.stops) ~= "table" or #spec.stops < 2 then
			table.insert(issues, "elevator requires 'stops' list with at least 2 floors")
		end
	elseif kind == "switch" then
		if type(spec.target) ~= "string" or spec.target == "" then
			table.insert(issues, "switch requires non-empty 'target' light group")
		end
	end
	return #issues == 0, issues
end

-- Compute deterministic door target local offset & yaw rotation for hinged or sliding leaves.
-- Hinged doors pivot around their left edge (-width/2) by `angleDeg`; sliding doors translate along +X.
function PoiRules.doorTargetOffset(
	isOpen: boolean,
	style: string?,
	angleDeg: number?,
	slideStuds: number?,
	doorWidth: number?
): DoorMotion
	if not isOpen then
		return { dx = 0, dy = 0, dz = 0, yawDeg = 0 }
	end
	local mode = if type(style) == "string" then string.lower(style) else "hinged"
	if mode == "sliding" then
		local dist = if finite(slideStuds) then slideStuds :: number else (doorWidth or 5.2)
		return { dx = dist, dy = 0, dz = 0, yawDeg = 0 }
	end
	-- Hinged swing around left jamb (-w/2, 0, 0)
	local deg = if finite(angleDeg) then angleDeg :: number else 92
	local halfW = (if finite(doorWidth) then doorWidth :: number else 5.2) * 0.5
	local rad = math.rad(deg)
	-- Center moves from (0, 0) around hinge (-halfW, 0):
	-- new_cx = -halfW + halfW * cos(rad), new_cz = halfW * sin(rad)
	local dx = -halfW + halfW * math.cos(rad)
	local dz = halfW * math.sin(rad)
	return { dx = dx, dy = 0, dz = dz, yawDeg = deg }
end

-- Check whether an interaction is off cooldown.
function PoiRules.canTrigger(lastTime: number?, now: number, cooldown: number?): boolean
	if not finite(now) then
		return false
	end
	local cd = if finite(cooldown) then math.max(0, cooldown :: number) else PoiRules.DEFAULT_COOLDOWN
	if not finite(lastTime) then
		return true
	end
	return (now - (lastTime :: number)) >= cd
end

-- Advance elevator stop index circularly (1-based).
function PoiRules.nextStopIndex(current: number, stopCount: number): number
	if stopCount <= 1 then
		return 1
	end
	local cur = math.floor(current)
	if cur < 1 or cur >= stopCount then
		return 1
	end
	return cur + 1
end

-- Parse comma-separated KitPoiTags attribute into a clean list of tag strings.
function PoiRules.parseTags(raw: unknown): { string }
	local out: { string } = {}
	if type(raw) ~= "string" or raw == "" then
		return out
	end
	for token in string.gmatch(raw, "[^,%s]+") do
		table.insert(out, token)
	end
	return out
end

return PoiRules
