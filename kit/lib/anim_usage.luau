--!strict
-- anim_usage.luau — append-only activation ledger for `lune run kit anim ...` (Sprint 2 of
-- board/plans/2026-11-28-anim-pipeline-deep-dive.md: N2). Recorded on every anim command (and NEVER wiped by
-- `kit start`), so `kit anim usage` can measure which tools ran in the last 30 days and flag what never switches on.
local DateTime = require("@lune/datetime")
local fs = require("@lune/fs")
local process = require("@lune/process")
local serde = require("@lune/serde")

local Routes = require("./routes")

local AnimUsage = {}

AnimUsage.PATH = ".verify/anim_usage.jsonl"

-- subcommand -> its entry in kit/knowledge/routes.json `anim.registry` (or nil)
local function registryEntry(sub: string): any?
	local reg = Routes.registry("anim")
	return if type(reg) == "table" then reg[sub] else nil
end

local DossierVerbs = { new = true, check = true, measure = true, footage = true }

-- resolve { sub, piece } from parsed (pos, flags) and the dispatcher's known subcommands
function AnimUsage.classify(pos: { string }, knownSubs: { [string]: boolean }?): (string, string?)
	local p1 = pos[1]
	if type(p1) ~= "string" or p1 == "" then
		return "<all>", nil
	end
	if knownSubs and knownSubs[p1] then
		local piece: string? = nil
		if p1 == "dossier" and type(pos[2]) == "string" and DossierVerbs[pos[2]] and type(pos[3]) == "string" then
			piece = pos[3]
		elseif
			p1 ~= "rig"
			and p1 ~= "book"
			and p1 ~= "usage"
			and p1 ~= "direct"
			and p1 ~= "loco-pack"
			and p1 ~= "motionbricks"
			and p1 ~= "probe-runtime"
			and type(pos[2]) == "string"
			and pos[2] ~= ""
			and string.sub(pos[2], 1, 2) ~= "--"
		then
			piece = pos[2]
		end
		return p1, piece
	end
	return "<build>", p1
end

-- append one compact JSON line to .verify/anim_usage.jsonl (or logPath / PARALLAX_ANIM_USAGE_LOG); never raises
function AnimUsage.record(
	pos: { string },
	flags: { [string]: any },
	exitCode: number,
	knownSubs: { [string]: boolean }?,
	logPath: string?
): boolean
	local ok = pcall(function()
		local sub, piece = AnimUsage.classify(pos, knownSubs)
		local entry = registryEntry(sub)
		local tools = if entry and type(entry.tools) == "table" then entry.tools else {}
		local target = logPath
			or (
				if type(process.env.PARALLAX_ANIM_USAGE_LOG) == "string"
						and process.env.PARALLAX_ANIM_USAGE_LOG ~= ""
					then process.env.PARALLAX_ANIM_USAGE_LOG
					else AnimUsage.PATH
			)
		local dir = string.match(target, "^(.*)[/\\][^/\\]+$")
		if dir and dir ~= "" and not fs.isDir(dir) then
			fs.writeDir(dir)
		end
		local rec: { [string]: any } = {
			schema = 1,
			at = DateTime.now():toIsoDate(),
			sub = sub,
			tools = tools,
			exit = exitCode,
			ok = exitCode == 0,
		}
		if piece ~= nil then
			rec.piece = piece
		end
		if type(flags.dossier) == "string" then
			rec.dossier = flags.dossier
		end
		local line = serde.encode("json", rec) .. "\n"
		local prev = if fs.isFile(target) then fs.readFile(target) else ""
		if prev ~= "" and string.sub(prev, -1) ~= "\n" then
			prev ..= "\n"
		end
		fs.writeFile(target, prev .. line)
	end)
	return ok
end

return AnimUsage
