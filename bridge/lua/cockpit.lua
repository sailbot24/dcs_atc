-- DCS-ATC cockpit radio sampling (Export.lua environment).
-- Pulls Radio 1 / Radio 2 from GetDevice():get_frequency() per airframe.

DCS_ATC_COCKPIT = DCS_ATC_COCKPIT or {}

-- Device IDs from each module's Cockpit/Scripts/devices.lua (community-validated).
-- radio1 = primary COM, radio2 = secondary COM.
local RADIO_MAP = {
    ["A-10C"] = {
        { id = 54, name = "UHF" },
        { id = 55, name = "VHF AM" },
    },
    ["A-10C_2"] = {
        { id = 54, name = "UHF" },
        { id = 55, name = "VHF AM" },
    },
    ["A-10CII"] = {
        { id = 54, name = "UHF" },
        { id = 55, name = "VHF AM" },
    },
    ["F-16C_50"] = {
        { id = 36, name = "COMM1" },
        { id = 38, name = "COMM2" },
    },
    ["FA-18C_hornet"] = {
        { id = 38, name = "COMM1" },
        { id = 39, name = "COMM2" },
    },
    ["F-15ESE"] = {
        { id = 7, name = "UHF 1" },
        { id = 8, name = "UHF 2" },
    },
    ["AH-64D_BLK_II"] = {
        { id = 57, name = "VHF AM" },
        { id = 58, name = "UHF" },
    },
}

local function enc(v)
    local t = type(v)
    if t == "nil" then return "null"
    elseif t == "boolean" then return v and "true" or "false"
    elseif t == "number" then return tostring(v)
    elseif t == "string" then return string.format("%q", v)
    elseif t == "table" then
        local parts = {}
        if #v > 0 then
            for i, item in ipairs(v) do parts[i] = enc(item) end
            return "[" .. table.concat(parts, ",") .. "]"
        end
        for k, item in pairs(v) do
            parts[#parts + 1] = string.format("%q", tostring(k)) .. ":" .. enc(item)
        end
        return "{" .. table.concat(parts, ",") .. "}"
    end
    return "null"
end

function DCS_ATC_COCKPIT.write_radios(tbl)
    local path = lfs.writedir() .. "Scripts/DCS-ATC/cockpit-radios.json"
    local f = io.open(path, "w")
    if not f then return end
    f:write(enc(tbl))
    f:close()
end

local function hz_to_mhz(hz)
    if hz == nil then return nil end
    hz = tonumber(hz)
    if not hz or hz < 1e6 then return nil end
    local mhz = hz / 1000000.0
    -- Round to 1 kHz to kill DCS fractional noise
    return math.floor(mhz * 1000.0 + 0.5) / 1000.0
end

local function read_hint_aircraft()
    -- Python control UI writes selected airframe so Export can pick device IDs
    local path = lfs.writedir() .. "Scripts/DCS-ATC/cockpit-hint.json"
    local f = io.open(path, "r")
    if not f then return nil end
    local body = f:read("*a")
    f:close()
    if not body then return nil end
    local ac = string.match(body, '"aircraft"%s*:%s*"([^"]+)"')
    return ac
end

local function aircraft_type()
    local hinted = read_hint_aircraft()
    if hinted and hinted ~= "" then return hinted end
    if not LoGetSelfData then return nil end
    local s = LoGetSelfData()
    if not s then return nil end
    if type(s.TypeName) == "string" and s.TypeName ~= "" then return s.TypeName end
    if type(s.UnitType) == "string" and s.UnitType ~= "" then return s.UnitType end
    local t = s.Type
    if type(t) == "string" then return t end
    -- Level codes alone are not enough to key RADIO_MAP — probe instead
    return s.Name or s.UnitName
end

local function read_device(dev_id)
    if not GetDevice then return nil, false end
    local ok, dev = pcall(GetDevice, dev_id)
    if not ok or not dev then return nil, false end
    local on = true
    if dev.is_on then
        local ok2, v = pcall(function() return dev:is_on() end)
        if ok2 then on = (v == true or v == 1 or v == true) end
    end
    if not dev.get_frequency then return nil, on end
    local ok3, hz = pcall(function() return dev:get_frequency() end)
    if not ok3 then return nil, on end
    return hz_to_mhz(hz), on
end

local function try_map(type_name)
    if not type_name then return nil end
    if RADIO_MAP[type_name] then return RADIO_MAP[type_name], type_name end
    -- Fuzzy match (A-10C substring, etc.)
    for k, v in pairs(RADIO_MAP) do
        if string.find(type_name, k, 1, true) or string.find(k, type_name, 1, true) then
            return v, k
        end
    end
    return nil, type_name
end

--- Probe common radio device IDs when airframe map is unknown.
local function probe_radios()
    local found = {}
    local candidates = {54, 55, 56, 36, 38, 39, 7, 8, 57, 58, 20, 22, 23}
    for _, id in ipairs(candidates) do
        local mhz, on = read_device(id)
        if mhz and mhz > 30 and mhz < 400 then
            found[#found + 1] = { id = id, mhz = mhz, on = on }
        end
        if #found >= 2 then break end
    end
    return found
end

local function sample_map(map)
    if not map or not map[1] then return nil end
    local mhz1, o1 = read_device(map[1].id)
    local mhz2, o2 = nil, false
    local name2 = "RADIO 2"
    if map[2] then
        mhz2, o2 = read_device(map[2].id)
        name2 = map[2].name or name2
    end
    if not mhz1 and not mhz2 then return nil end
    return {
        radio1 = mhz1,
        radio2 = mhz2,
        on1 = o1,
        on2 = o2,
        name1 = map[1].name or "RADIO 1",
        name2 = name2,
    }
end

function DCS_ATC_COCKPIT.sample_fuel()
    local internal, external = nil, nil
    local source = "none"
    if LoGetEngineInfo then
        local ok, info = pcall(LoGetEngineInfo)
        if ok and type(info) == "table" then
            internal = tonumber(info.fuel_internal)
            external = tonumber(info.fuel_external)
            if internal or external then
                source = "engine"
            end
        end
    end
    local total = nil
    if internal or external then
        total = (internal or 0) + (external or 0)
    end
    return {
        fuel_kg = total,
        fuel_internal_kg = internal,
        fuel_external_kg = external,
        fuel_source = source,
    }
end

local function payload_station(i, s)
    -- LoGetPayloadInfo station.weapon is a wsType table, not a display name.
    -- ED's Export sample resolves it with LoGetNameByType(level1..level4).
    local weapon = s.weapon or s.Weapon
    local l1, l2, l3, l4 = 0, 0, 0, 0
    local name = nil
    if type(weapon) == "table" then
        l1 = tonumber(weapon.level1) or 0
        l2 = tonumber(weapon.level2) or 0
        l3 = tonumber(weapon.level3) or 0
        l4 = tonumber(weapon.level4) or 0
        if LoGetNameByType and (l1 ~= 0 or l2 ~= 0 or l3 ~= 0 or l4 ~= 0) then
            local ok, n = pcall(LoGetNameByType, l1, l2, l3, l4)
            if ok and type(n) == "string" and n ~= "" then
                name = n
            end
        end
    elseif type(weapon) == "string" and weapon ~= "" then
        name = weapon
    end
    if name == nil then
        if type(s.name) == "string" and s.name ~= "" then
            name = s.name
        elseif type(s.CLSID) == "string" and s.CLSID ~= "" then
            name = s.CLSID
        elseif type(s.clsid) == "string" and s.clsid ~= "" then
            name = s.clsid
        end
    end
    if l1 == 0 and l2 == 0 and l3 == 0 and l4 == 0 and name == nil then
        return nil
    end
    return {
        id = i,
        name = name,
        CLSID = s.CLSID or s.clsid,
        count = s.count or s.Count,
        level1 = l1,
        level2 = l2,
        level3 = l3,
        level4 = l4,
    }
end

function DCS_ATC_COCKPIT.sample_payload()
    local stations = {}
    local source = "none"
    if LoGetPayloadInfo then
        local ok, info = pcall(LoGetPayloadInfo)
        if ok and type(info) == "table" then
            source = "payload"
            local st = info.Stations or info.stations or info
            if type(st) == "table" then
                for i, s in pairs(st) do
                    if type(s) == "table" then
                        local rec = payload_station(i, s)
                        if rec then
                            stations[#stations + 1] = rec
                        end
                    end
                end
            end
        end
    end
    return {
        stations = stations,
        weapons_source = source,
    }
end

function DCS_ATC_COCKPIT.sample_radios()
    local ac = aircraft_type()
    local map, matched = try_map(ac)
    local radio1, radio2 = nil, nil
    local name1, name2 = "RADIO 1", "RADIO 2"
    local on1, on2 = false, false
    local source = "none"

    if map then
        local hit = sample_map(map)
        if hit then
            source = "map:" .. tostring(matched)
            radio1, radio2 = hit.radio1, hit.radio2
            on1, on2 = hit.on1, hit.on2
            name1, name2 = hit.name1, hit.name2
        end
    end

    -- If hint/type missed, try every known airframe map until devices answer
    if not radio1 and not radio2 then
        for k, m in pairs(RADIO_MAP) do
            local hit = sample_map(m)
            if hit and hit.radio1 and hit.radio2 then
                source = "scan:" .. tostring(k)
                radio1, radio2 = hit.radio1, hit.radio2
                on1, on2 = hit.on1, hit.on2
                name1, name2 = hit.name1, hit.name2
                break
            end
            if hit and (hit.radio1 or hit.radio2) and not radio1 and not radio2 then
                source = "scan:" .. tostring(k)
                radio1, radio2 = hit.radio1, hit.radio2
                on1, on2 = hit.on1, hit.on2
                name1, name2 = hit.name1, hit.name2
            end
        end
    end

    if not radio1 and not radio2 then
        local probed = probe_radios()
        if probed[1] then
            radio1, on1 = probed[1].mhz, probed[1].on
            name1 = "DEV " .. tostring(probed[1].id)
            source = "probe"
        end
        if probed[2] then
            radio2, on2 = probed[2].mhz, probed[2].on
            name2 = "DEV " .. tostring(probed[2].id)
        end
    end

    local out = {
        aircraft = ac,
        source = source,
        radio1_mhz = radio1,
        radio2_mhz = radio2,
        radio1_name = name1,
        radio2_name = name2,
        radio1_on = on1,
        radio2_on = on2,
        -- Back-compat
        freq_mhz = radio1 or radio2,
        comm1_mhz = radio1,
        comm2_mhz = radio2,
    }
    DCS_ATC_COCKPIT.write_radios(out)
    return out
end
