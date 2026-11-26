--!strict
-- kit/core/anim/paths.luau — Engine-agnostic animation paths, specs, JSON/SHA helpers, and Blender args.
local fs = require("@lune/fs")
local process = require("@lune/process")
local serde = require("@lune/serde")

local Anim = require("../../lib/anim")
local Config = require("../../lib/config")

local Paths = {}

Paths.OWNER_RIG = process.env.PARALLAX_R6_RIG or "assets/rigs/R6_IK.blend"

function Paths.blenderArgs(script: string, extra: { string }): { string }
	local args = { "-b", "--factory-startup", "--python-exit-code", "2", "-P", script, "--" }
	for _, a in extra do
		table.insert(args, a)
	end
	return args
end

function Paths.readJson(path: string): (boolean, any)
	return pcall(function()
		return serde.decode("json", fs.readFile(path))
	end)
end

function Paths.sha256(path: string): string
	return serde.hash("sha256", fs.readFile(path))
end

function Paths.sha256Of(paths: { string }): string
	local parts = {}
	for _, path in paths do
		table.insert(parts, fs.readFile(path))
	end
	return serde.hash("sha256", table.concat(parts))
end

function Paths.upstreamChanged(source: { [string]: any }): boolean
	local okU, up = Paths.readJson(source.from)
	if not okU or type(up) ~= "table" or type(up.source) ~= "table" then
		return true
	end
	return up.source.sha256 ~= source.from_sha256 or up.source.tool_sha256 ~= source.from_tool_sha256
end

function Paths.clipPathOf(name: string, rigName: string?): string
	return Config.build("animations") .. (if rigName == "R6" then `/{name}.r6.clip.json` else `/{name}.clip.json`)
end

function Paths.sheetClip(name: string): string
	return if fs.isFile(Paths.clipPathOf(name, "R6")) then Paths.clipPathOf(name, "R6") else Paths.clipPathOf(name)
end

function Paths.rigBlend(rigName: string): string
	return Config.build("animations/rigs") .. `/{string.lower(rigName)}.blend`
end

function Paths.rigOfSpec(spec: any): string
	if type(spec) == "table" and type(spec.rig) == "string" and Anim.RIGS[spec.rig] and spec.rig ~= "R6" then
		return spec.rig
	end
	return "R15"
end

return Paths
