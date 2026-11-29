-- DCS-ATC mission hook (optional). Samples mission start and writes a snapshot.
local function log_msg(msg)
    log.write("DCS-ATC", log.INFO, msg)
end

local function onMissionLoadEnd()
    log_msg("Mission load end — DCS-ATC hook active")
end

local callbacks = {
    onMissionLoadEnd = onMissionLoadEnd,
}

DCS.setUserCallbacks(callbacks)