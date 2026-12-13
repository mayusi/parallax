--!strict
-- guardlog.luau — the guard's crashes, where the next model looks (B4 of
-- board/plans/2026-11-28-anim-pipeline-deep-dive.md). kit/scripts/parallax_guard.py lets the work through when it
-- crashes (a broken guard must never stop work) and keeps each crash as one JSON line in .verify/guard_crashes.jsonl
-- (log_crash). Before, one stderr line - which a model never sees on a pass - was all: a broken guard meant no gate,
-- and nobody knew. `kit status` and `kit start` print GuardLog.line(): the crashes of the last WINDOW_DAYS.
local DateTime = require("@lune/datetime")
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local GuardLog = {}

GuardLog.PATH = ".verify/guard_crashes.jsonl"
GuardLog.WINDOW_DAYS = 7

export type Recent = { count: number, newest: any?, newestAt: number }

-- the crashes logged in the last `days` (default WINDOW_DAYS) -> { count, newest = the latest record, newestAt }
function GuardLog.recent(path: string?, now: number?, days: number?): Recent
	local out: Recent = { count = 0, newest = nil, newestAt = 0 }
	local p = path or GuardLog.PATH
	if not fs.isFile(p) then
		return out
	end
	local okR, text = pcall(fs.readFile, p)
	if not okR then
		return out
	end
	local cutoff = (now or DateTime.now().unixTimestamp) - (days or GuardLog.WINDOW_DAYS) * 86400
	for _, line in string.split(text, "\n") do
		if string.match(line, "%S") then
			local ok, rec = pcall(serde.decode, "json" :: any, line)
			if ok and type(rec) == "table" and type(rec.at) == "string" then
				local okT, t = pcall(DateTime.fromIsoDate, rec.at)
				if okT and t and t.unixTimestamp >= cutoff then
					out.count += 1
					if out.newest == nil or t.unixTimestamp >= out.newestAt then
						out.newest, out.newestAt = rec, t.unixTimestamp
					end
				end
			end
		end
	end
	return out
end

-- the line `kit status` and `kit start` print, or nil when the guard has not crashed lately
function GuardLog.line(path: string?, now: number?): string?
	local r = GuardLog.recent(path, now)
	local n = r.newest
	if r.count == 0 or n == nil then
		return nil
	end
	local where = if type(n.where) == "table" and #n.where > 0 then ` at {table.concat(n.where, " < ")}` else ""
	return `-- THE GUARD CRASHED {r.count} time(s) in the last {GuardLog.WINDOW_DAYS} days (it let the work through: `
		.. `while it crashes nothing is gated) - newest {n.at}, the {tostring(n.hook)} hook`
		.. (if type(n.tool) == "string" then ` on {n.tool}` else "")
		.. `: {tostring(n.error)}{where}. Fix kit/scripts/parallax_guard.py; every crash: {path or GuardLog.PATH}`
end

return GuardLog
