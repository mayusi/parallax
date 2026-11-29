-- animusage.spec.luau — tests Sprint 2 AnimUsage ledger + Routes.registry + B10 per-Pose easing
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local frk = require("../frk")
local test, check = frk.test, frk.check

local Anim = require("../../lib/anim")
local AnimUsage = require("../../lib/anim_usage")
local Routes = require("../../lib/routes")

local function collectPosesByName(node: any, target: string, out: { any })
	if type(node) ~= "table" then
		return
	end
	if node.ClassName == "Pose" and node.Name == target then
		table.insert(out, node)
	end
	for _, child in if type(node.Children) == "table" then node.Children else {} do
		collectPosesByName(child, target, out)
	end
end

return function()
	test.suite("animusage: Sprint 2 usage ledger and B10 per-part Pose easing", function()
		test.case("classify resolves subcommand, piece, <all>, and <build>", function()
			local known = { sheet = true, dossier = true, usage = true, auto = true }
			local s0, p0 = AnimUsage.classify({}, known)
			check.equal(s0, "<all>")
			check.equal(p0, nil)

			local s1, p1 = AnimUsage.classify({ "sheet", "Katana" }, known)
			check.equal(s1, "sheet")
			check.equal(p1, "Katana")

			local s2, p2 = AnimUsage.classify({ "Slash" }, known)
			check.equal(s2, "<build>")
			check.equal(p2, "Slash")

			local s3, p3 = AnimUsage.classify({ "dossier", "footage", "kesa" }, known)
			check.equal(s3, "dossier")
			check.equal(p3, "kesa")

			local s4, p4 = AnimUsage.classify({ "usage", "--json" }, known)
			check.equal(s4, "usage")
			check.equal(p4, nil)
		end)

		test.case("record appends JSONL with schema, tools from Routes.registry, and status", function()
			if not fs.isDir(".verify") then
				fs.writeDir(".verify")
			end
			local p = ".verify/_test_anim_usage.jsonl"
			if fs.isFile(p) then
				pcall(fs.removeFile, p)
			end
			local known = { sheet = true, auto = true, usage = true }
			local okWrite = AnimUsage.record({ "sheet", "Katana" }, { dossier = "katana_kesa" }, 0, known, p)
			check.truthy(okWrite)

			local ok, err = pcall(function()
				check.truthy(fs.isFile(p))
				local raw = fs.readFile(p)
				local rec = serde.decode("json" :: any, raw)
				check.equal(rec.schema, 1)
				check.equal(rec.sub, "sheet")
				check.equal(rec.piece, "Katana")
				check.equal(rec.dossier, "katana_kesa")
				check.equal(rec.exit, 0)
				check.equal(rec.ok, true)
				check.truthy(type(rec.tools) == "table" and #rec.tools >= 1)
			end)
			pcall(fs.removeFile, p)
			if not ok then
				error(err)
			end
		end)

		test.case("Routes.registry('anim') exposes Sprint 2 registry entries", function()
			local reg = Routes.registry("anim")
			check.truthy(type(reg) == "table")
			if type(reg) == "table" then
				check.truthy(reg.usage ~= nil)
				check.truthy(reg["<build>"] ~= nil)
				check.truthy(reg.sheet ~= nil)
				check.truthy(reg.auto ~= nil)
			end
		end)

		test.case("B10: modelFromClip preserves per-part EasingStyle and EasingDirection on each Pose", function()
			local clip: any = {
				name = "EaseTest",
				rig = "R6",
				fps = 60,
				loop = false,
				priority = "Action",
				times = { 0, 0.5 },
				events = {},
				joints = {
					["Right Arm"] = {
						keys = {
							{ t = 0, rot = { 10, 0, 0 }, pos = { 0, 0, 0 }, ease = "Linear", dir = "In" },
							{ t = 0.5, rot = { 30, 0, 0 }, pos = { 0, 0, 0 }, ease = "Linear", dir = "In" },
						},
					},
					["Left Arm"] = {
						keys = {
							{ t = 0, rot = { -10, 0, 0 }, pos = { 0, 0, 0 }, ease = "Bounce", dir = "Out" },
							{ t = 0.5, rot = { -30, 0, 0 }, pos = { 0, 0, 0 }, ease = "Bounce", dir = "Out" },
						},
					},
				},
			}
			local model, _, _issues = Anim.modelFromClip(clip, "R6")
			check.truthy(model ~= nil)
			if model then
				local rightPoses, leftPoses = {}, {}
				collectPosesByName(model, "Right Arm", rightPoses)
				collectPosesByName(model, "Left Arm", leftPoses)
				check.truthy(#rightPoses >= 1)
				check.truthy(#leftPoses >= 1)
				check.equal(rightPoses[1].Properties.EasingStyle, Anim.poseStyle("Linear"))
				check.equal(rightPoses[1].Properties.EasingDirection, Anim.poseDirection("In"))
				check.equal(leftPoses[1].Properties.EasingStyle, Anim.poseStyle("Bounce"))
				check.equal(leftPoses[1].Properties.EasingDirection, Anim.poseDirection("Out"))
			end
		end)
	end)
end
