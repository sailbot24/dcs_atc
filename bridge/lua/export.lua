-- DCS-ATC Export entry. Loaded from Saved Games Scripts/Export.lua
local ok_c, err_c = pcall(function()
    dofile(lfs.writedir() .. "Scripts/DCS-ATC/cockpit.lua")
end)
if not ok_c then
    log.write("DCS-ATC", log.ERROR, "Failed to load cockpit.lua: " .. tostring(err_c))
end

local ok, err = pcall(function()
    dofile(lfs.writedir() .. "Scripts/DCS-ATC/telemetry.lua")
end)
if not ok then
    log.write("DCS-ATC", log.ERROR, "Failed to load telemetry.lua: " .. tostring(err))
end