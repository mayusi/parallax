-- guardlog.spec.luau — tests kit/lib/guardlog.luau (B4)
local DateTime = require("@lune/datetime")
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local frk = require("../frk")
local test, check = frk.test, frk.check

local GuardLog = require("../../lib/guardlog")

return function()
	test.suite("guardlog: persistent guard crash log", function()
		test.case("missing log returns empty count and nil line", function()
			local p = ".verify/_missing_guardlog_test.jsonl"
			local r = GuardLog.recent(p)
			check.equal(r.count, 0)
			check.equal(r.newest, nil)
			check.equal(GuardLog.line(p), nil)
		end)

		test.case("counts only recent crashes inside WINDOW_DAYS and formats warning line", function()
			if not fs.isDir(".verify") then
				fs.writeDir(".verify")
			end
			local p = ".verify/_test_guardlog.jsonl"
			local now = 1795900000
			local oldIso = DateTime.fromUnixTimestamp(now - 10 * 86400):toIsoDate()
			local recentIso = DateTime.fromUnixTimestamp(now - 3600):toIsoDate()
			local lines = {
				serde.encode(
					"json",
					{ at = oldIso, hook = "pre", tool = "Edit", error = "old boom", where = { "guard.py:5" } }
				),
				serde.encode(
					"json",
					{ at = recentIso, hook = "pre", tool = "Edit", error = "boom", where = { "guard.py:12" } }
				),
			}
			fs.writeFile(p, table.concat(lines, "\n") .. "\n")

			local ok, err = pcall(function()
				local r = GuardLog.recent(p, now, 7)
				check.equal(r.count, 1)
				check.truthy(r.newest ~= nil)
				check.equal(r.newest.error, "boom")
				local msg = GuardLog.line(p, now)
				check.truthy(type(msg) == "string")
				if type(msg) == "string" then
					check.truthy(string.find(msg, "THE GUARD CRASHED 1 time(s)", 1, true) ~= nil)
					check.truthy(string.find(msg, "kit/scripts/parallax_guard.py", 1, true) ~= nil)
					check.truthy(string.find(msg, p, 1, true) ~= nil)
				end
			end)
			pcall(fs.removeFile, p)
			if not ok then
				error(err)
			end
		end)
	end)
end
