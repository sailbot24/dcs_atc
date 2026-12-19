-- DCS-ATC telemetry exporter: UDP JSON to localhost
local socket = require("socket")

local HOST = "127.0.0.1"
local PORT = 19090
local INTERVAL = 0.2
local MAX_UNITS = 80

local udp = socket.udp()
udp:settimeout(0)
udp:setpeername(HOST, PORT)

local seq = 0
local last = 0

local function deg(rad)
    if rad == nil then return 0 end
    return rad * 180.0 / math.pi
end

local function type_name(t)
    if type(t) == "string" then return t end
    if type(t) == "table" then
        return tostring(t.level1 or t.Level1 or t[1] or "unknown")
    end
    if t ~= nil then return tostring(t) end
    return nil
end

-- LoGetSelfData.Name is the module (A-10C_2). Type is a wsType table whose
-- level1 is 1 for every aircraft — that digit is not a catalog id.
local function aircraft_module(s)
    if type(s) ~= "table" then return nil end
    if type(s.TypeName) == "string" and s.TypeName ~= "" then return s.TypeName end
    if type(s.UnitType) == "string" and s.UnitType ~= "" then return s.UnitType end
    if type(s.Type) == "string" and s.Type ~= "" then return s.Type end
    if type(s.Name) == "string" and s.Name ~= "" then return s.Name end
    return nil
end

local function unit_record(id, u)
    if not u then return nil end
    local ll = u.LatLongAlt or {}
    local flags = u.Flags or {}
    local lat = ll.Lat or ll.lat
    local lon = ll.Long or ll.lon or ll.Lng
    if lat == nil or lon == nil then return nil end
    return {
        id = id,
        name = u.UnitName or u.Name,
        group = u.GroupName,
        type = type_name(u.Type),
        country = u.Country,
        coalition = u.Coalition,
        coalition_id = u.CoalitionID,
        lat = lat,
        lon = lon,
        alt = ll.Alt or ll.alt,
        heading_deg = deg(u.Heading),
        -- Flags may be boolean true or integer 1 depending on Export build.
        -- Missing flags stay false (nil must not count as Born).
        human = flags.Human == true or flags.Human == 1,
        ai = flags.AI_ON == true or flags.AI_ON == 1,
        born = flags.Born == true or flags.Born == 1,
        static = flags.Static == true or flags.Static == 1,
    }
end

local function collect_units()
    local out = {}
    if not LoIsObjectExportAllowed or not LoIsObjectExportAllowed() then
        return out
    end
    local objects = LoGetWorldObjects("units")
    if not objects then return out end
    local n = 0
    for id, u in pairs(objects) do
        local rec = unit_record(id, u)
        if rec and rec.born ~= false then
            n = n + 1
            out[n] = rec
            if n >= MAX_UNITS then break end
        end
    end
    return out
end

local function collect_airdromes()
    local out = {}
    if not LoGetWorldObjects then return out end
    local objects = LoGetWorldObjects("airdromes")
    if not objects then return out end
    local n = 0
    for id, a in pairs(objects) do
        local ll = a.LatLongAlt or {}
        n = n + 1
        out[n] = {
            id = id,
            name = a.Name,
            lat = ll.Lat,
            lon = ll.Long,
            alt = ll.Alt,
            heading_deg = deg(a.Heading),
        }
    end
    return out
end

local function ownship()
    if not LoGetSelfData then return nil end
    local s = LoGetSelfData()
    if not s then return nil end
    local ll = s.LatLongAlt or {}
    local lat = ll.Lat or ll.lat
    local lon = ll.Long or ll.lon or ll.Lng
    local alt = ll.Alt or ll.alt
    -- Reject empty / invalid coords (would plot at 0,0 off the AO)
    if lat == nil or lon == nil then return nil end
    if math.abs(lat) < 0.01 and math.abs(lon) < 0.01 then return nil end
    local on_gnd = nil
    if LoGetVerticalVelocity then
        on_gnd = math.abs(LoGetVerticalVelocity() or 0) < 1.0
    end
    local ac = aircraft_module(s)
    return {
        name = s.UnitName or s.Name or "PLAYER",
        group = s.GroupName,
        type = ac,
        type_name = ac,
        coalition = s.Coalition,
        coalition_id = s.CoalitionID,
        lat = lat,
        lon = lon,
        alt = alt,
        heading_deg = deg(s.Heading),
        ias = LoGetIndicatedAirSpeed and LoGetIndicatedAirSpeed() or nil,
        alt_baro = LoGetAltitudeAboveSeaLevel and LoGetAltitudeAboveSeaLevel() or nil,
        on_ground = on_gnd,
        human = true,
    }
end

local function weather()
    local wind = LoGetVectorWindVelocity and LoGetVectorWindVelocity() or nil
    local temp = LoGetTemperature and LoGetTemperature() or nil
    return {
        wind = wind,
        temperature_c = temp,
        pressure = LoGetBasicAtmospherePressure and LoGetBasicAtmospherePressure() or nil,
    }
end

local function radios()
    -- Prefer live cockpit GetDevice sampling (Radio 1 / Radio 2)
    if DCS_ATC_COCKPIT and DCS_ATC_COCKPIT.sample_radios then
        local ok, sampled = pcall(DCS_ATC_COCKPIT.sample_radios)
        if ok and type(sampled) == "table" then
            return sampled
        end
    end
    -- Fallback: last written cockpit-radios.json
    local path = lfs.writedir() .. "Scripts/DCS-ATC/cockpit-radios.json"
    local f = io.open(path, "r")
    if not f then return {} end
    local body = f:read("*a")
    f:close()
    return { file = body }
end

local function fuel()
    if DCS_ATC_COCKPIT and DCS_ATC_COCKPIT.sample_fuel then
        local ok, sampled = pcall(DCS_ATC_COCKPIT.sample_fuel)
        if ok and type(sampled) == "table" then
            return sampled
        end
    end
    return {}
end

local function payload_info()
    if DCS_ATC_COCKPIT and DCS_ATC_COCKPIT.sample_payload then
        local ok, sampled = pcall(DCS_ATC_COCKPIT.sample_payload)
        if ok and type(sampled) == "table" then
            return sampled
        end
    end
    return {}
end

local function mission_info()
    local name = nil
    if DCS and DCS.getMissionName then
        name = DCS.getMissionName()
    end
    return name
end

-- LoGetModelTime is seconds since mission start, not the wall clock.
-- LoGetMissionStartTime is seconds from midnight. ATIS Zulu is the sum.
local function mission_start_seconds()
    if not LoGetMissionStartTime then return nil end
    local ok, start_s = pcall(LoGetMissionStartTime)
    if ok and type(start_s) == "number" then return start_s end
    return nil
end

local function tick()
    seq = seq + 1
    local payload = {
        seq = seq,
        model_time = LoGetModelTime and LoGetModelTime() or 0,
        mission_start_time = mission_start_seconds(),
        mission_name = mission_info(),
        ownship = ownship(),
        units = collect_units(),
        airdromes = collect_airdromes(),
        weather = weather(),
        radios = radios(),
        fuel = fuel(),
        payload = payload_info(),
    }
    -- Minimal JSON encoder for our flat structures
    local ok, cjson = pcall(require, "cjson")
    local encoded
    if ok and cjson then
        encoded = cjson.encode(payload)
    else
        -- Fallback: require LuaSocket JSON is unavailable; skip
        return
    end
    udp:send(encoded)
end

-- Prefer cjson; if missing, use a tiny encoder
local function encode_number(v)
    -- NaN / inf are not valid JSON; one bad value would drop the whole frame.
    if v ~= v or v == math.huge or v == -math.huge then
        return "null"
    end
    -- LoGetWorldObjects keys sit near 2^24 and differ by 1 (ED's sample prints
    -- them with %d). %.6g rounds 16777472 and 16777473 to the same
    -- 1.67775e+07, so the picture dict keeps one contact and AWACS/JTAC lose
    -- the other. Integers stay exact; other numbers keep sub-meter lat/lon.
    local formatted
    if math.floor(v) == v and math.abs(v) < 1e15 then
        formatted = string.format("%.0f", v)
    else
        formatted = string.format("%.8f", v)
    end
    -- sprintf follows the process locale. A comma decimal is not JSON.
    return (formatted:gsub(",", "."))
end

local function encode_value(v)
    local t = type(v)
    if t == "nil" then return "null"
    elseif t == "boolean" then return v and "true" or "false"
    elseif t == "number" then return encode_number(v)
    elseif t == "string" then return string.format("%q", v)
    elseif t == "table" then
        local is_array = (#v > 0)
        if is_array then
            local parts = {}
            for i, item in ipairs(v) do
                parts[i] = encode_value(item)
            end
            return "[" .. table.concat(parts, ",") .. "]"
        else
            local parts = {}
            for k, item in pairs(v) do
                parts[#parts + 1] = string.format("%q", tostring(k)) .. ":" .. encode_value(item)
            end
            return "{" .. table.concat(parts, ",") .. "}"
        end
    end
    return "null"
end

local function send_payload(payload)
    udp:send(encode_value(payload))
end

function LuaExportStart()
    last = 0
    seq = 0
end

function LuaExportStop()
end

function LuaExportActivityNextEvent(t)
    local tNext = t
    local now = LoGetModelTime and LoGetModelTime() or t
    if now - last >= INTERVAL then
        last = now
        seq = seq + 1
        local payload = {
            seq = seq,
            model_time = now,
            mission_start_time = mission_start_seconds(),
            mission_name = mission_info(),
            ownship = ownship(),
            units = collect_units(),
            airdromes = collect_airdromes(),
            weather = weather(),
            radios = radios(),
            fuel = fuel(),
            payload = payload_info(),
        }
        send_payload(payload)
    end
    return t + INTERVAL
end