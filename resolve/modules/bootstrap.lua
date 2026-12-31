-- Runs inside Resolve's sandboxed Lua state: no io, ffi, package, require,
-- loadfile, dofile or os.execute. Owns the file mailbox (docs/bridge.md), the
-- handshake that keeps one resident loop, and the "open the app" request.
--
-- Handshake keys, all under Global.AutoNobgBridge and kept in memory:
--   Probe/ProbeAck: a launch asks a running loop whether it is alive.
--   Owner: token of the launch that holds the bridge; other loops exit.
--   Stop: a launch asks running loops to exit.
---@diagnostic disable: undefined-global

local PREFIX = "Global.AutoNobgBridge."
local POLL_SECONDS = 0.05
local STALE_MS = 120000
local MAX_ID_DIGITS = 40
-- fu: calls go through Resolve's UI event queue, and one landing during
-- shutdown can crash it, so the idle loop reads prefs only ~2x per second.
local PREF_TICKS = 10

local function platform()
    local jit_global = rawget(_G, "jit")
    if jit_global and jit_global.os then
        if jit_global.os == "Windows" or jit_global.os == "OSX" then
            return jit_global.os
        end
        return "Linux"
    end
    if os.getenv("WINDIR") then
        return "Windows"
    end
    return bmd.direxists("/Applications") and "OSX" or "Linux"
end

-- Only for a launcher the app never filled in. Same rule as
-- core.install.mailbox_dir.
local function default_mailbox_dir(os_name)
    if os_name == "Windows" then
        local base = os.getenv("LOCALAPPDATA") or ""
        if base:find("[\128-\255]") then
            base = os.getenv("PROGRAMDATA") or "C:\\ProgramData"
        end
        return base .. "/com.autonobg/resolve-bridge"
    elseif os_name == "OSX" then
        return (os.getenv("HOME") or "") .. "/Library/Application Support/com.autonobg/resolve-bridge"
    end
    local data = os.getenv("XDG_DATA_HOME")
    if not data or data == "" then
        data = (os.getenv("HOME") or "") .. "/.local/share"
    end
    return data .. "/com.autonobg/resolve-bridge"
end

local function fusion_object()
    local fu = rawget(_G, "fusion") or rawget(_G, "fu")
    if fu == nil then
        local r = rawget(_G, "resolve")
        if r and type(r.Fusion) == "function" then
            fu = r:Fusion()
        end
    end
    return fu
end

local function resolve_object()
    local r = rawget(_G, "resolve")
    if r then
        return r
    end
    local factory = rawget(_G, "Resolve")
    if factory then
        return factory()
    end
    local application = rawget(_G, "app")
    return application and application:GetResolve()
end

local function token()
    local address = tostring({}):gsub("^table:%s*", "")
    return tostring(os.time()) .. " " .. address
end

local function get_pref(fu, key)
    local ok, value = pcall(fu.GetPrefs, fu, PREFIX .. key)
    if ok and type(value) == "string" then
        return value
    end
    return ""
end

local function set_pref(fu, key, value)
    pcall(fu.SetPrefs, fu, PREFIX .. key, value)
end

-- The script cannot start programs. The app's login-item watcher reads
-- Fusion.prefs from disk, so this is the one flush a launch makes.
local function request_app_launch(fu)
    pcall(function()
        fu:SetPrefs(PREFIX .. "LaunchRequest", token())
        if type(fu.SavePrefs) == "function" then
            fu:SavePrefs()
        else
            fu:SetData("AutoNobgBridge.Flush", tostring(os.time()))
        end
    end)
end

local function bridge_alive(fu)
    local probe = token()
    set_pref(fu, "Probe", probe)
    for _ = 1, 30 do
        bmd.wait(POLL_SECONDS)
        if get_pref(fu, "ProbeAck") == probe then
            return true
        end
    end
    return false
end

-- Ask any running loop to exit, then claim the bridge. Returns the owner token,
-- or nil when a launch racing this one won.
local function take_over(fu)
    set_pref(fu, "Stop", token())
    if get_pref(fu, "Owner") ~= "" and bridge_alive(fu) then
        local deadline = os.time() + 4
        while os.time() < deadline do
            bmd.wait(0.1)
            if get_pref(fu, "Stop") == "" then
                break
            end
        end
    end
    local owner = token()
    set_pref(fu, "Owner", owner)
    bmd.wait(0.3)
    if get_pref(fu, "Owner") == owner then
        return owner
    end
    return nil
end

local function read_text_file(fu, path)
    local file = fu:OpenFile(path, rawget(_G, "FILE_MODE_READ") or 1)
    if not file then
        return nil
    end
    local parts = {}
    local line = file:ReadLine()
    while type(line) == "string" do
        parts[#parts + 1] = line
        line = file:ReadLine()
    end
    file:Close()
    return table.concat(parts)
end

-- WriteLine because file:Write only takes a MemBlock and silently writes
-- nothing for a string.
local function write_text_file(fu, path, text)
    local file = fu:OpenFile(path, rawget(_G, "FILE_MODE_WRITE") or 2)
    if not file then
        error("could not open " .. path)
    end
    file:WriteLine(text)
    file:Close()
end

local function reply(fu, path, value)
    for _ = 1, 5 do
        local ok, err = pcall(write_text_file, fu, path, value)
        if ok then
            return
        end
        print("[AutoNobg] " .. tostring(err))
        bmd.wait(POLL_SECONDS)
    end
end

-- Returns false when another loop removed the request first.
local function claim_request(fu, path)
    if type(os.remove) == "function" then
        return os.remove(path) and true or false
    end
    pcall(write_text_file, fu, path, "")
    return true
end

-- request.lua is parsed, never loaded: loading it would let any process that
-- can write the mailbox run code inside Resolve. Only the two shapes that
-- core.bridge.request_chunk writes pass (one piece, or table.concat of pieces).
-- Newlines between tokens are optional because ReadLine may drop them.
local function parse_request(text)
    local at, level = 1, nil
    local function skip(literal)
        if text:sub(at, at + #literal - 1) ~= literal then
            return false
        end
        at = at + #literal
        return true
    end
    local function expect(literal)
        if not skip(literal) then
            error("expected '" .. literal .. "' at byte " .. at, 0)
        end
    end
    local function newlines()
        at = text:match("^[\r\n]*()", at)
    end
    local function piece()
        local eq = text:match("^%[(=+)%[", at)
        if not eq or (level and eq ~= level) then
            error("bad long bracket at byte " .. at, 0)
        end
        level = eq
        local first, close = at + #eq + 2, "]" .. eq .. "]"
        local last = text:find(close, first, true)
        if not last then
            error("unclosed string at byte " .. at, 0)
        end
        at = last + #close
        return text:sub(first, last - 1)
    end

    expect('return { id = "')
    local id = text:match("^%d+", at)
    if not id or #id > MAX_ID_DIGITS then
        error("id is not 1 to " .. MAX_ID_DIGITS .. " digits", 0)
    end
    at = at + #id
    expect('", body = ')
    local body
    if skip("table.concat({") then
        local pieces = {}
        repeat
            newlines()
            pieces[#pieces + 1] = piece()
            expect(",")
            newlines()
        until skip("}) }")
        body = table.concat(pieces)
    else
        body = piece()
        expect(" }")
    end
    newlines()
    if at <= #text then
        error("text after the request at byte " .. at, 0)
    end
    return { id = id, body = body }
end

local function read_request(fu, path)
    if not bmd.fileexists(path) then
        return nil
    end
    local text = read_text_file(fu, path)
    -- A blank file is one claim_request emptied where os.remove is missing.
    if not text or not text:find("%S") then
        return nil
    end
    local ok, request = pcall(parse_request, text)
    if ok then
        return request
    end
    print("[AutoNobg] Rejected request: " .. tostring(request))
    claim_request(fu, path)
    return nil
end

-- An id starts with the 13 digits of the app's unix time in milliseconds.
local function is_stale(id)
    return os.time() * 1000 - tonumber(id:sub(1, 13)) > STALE_MS
end

local function serve(fu, mailbox, owner, core, json, base64)
    local request_path = mailbox .. "/request.lua"
    local ack_path = mailbox .. "/ack.txt"
    local response_path = mailbox .. "/response.txt"

    local stop_at_start = get_pref(fu, "Stop")
    local last_probe = get_pref(fu, "Probe")
    local last_id = nil
    local ticks = 0
    local quit = false

    print("[AutoNobg] Bridge ready: " .. mailbox)
    while not quit do
        ticks = ticks + 1
        if ticks >= PREF_TICKS then
            ticks = 0
            local stop = get_pref(fu, "Stop")
            local probe = get_pref(fu, "Probe")
            local current = get_pref(fu, "Owner")
            if stop ~= "" and stop ~= stop_at_start then
                quit = true
            end
            if probe ~= "" and probe ~= last_probe then
                last_probe = probe
                set_pref(fu, "ProbeAck", probe)
            end
            if current ~= "" and current ~= owner then
                quit = true
            end
            local ok, err = pcall(core.tick)
            if not ok then
                print("[AutoNobg] Render tick failed: " .. tostring(err))
            end
        end

        local request = not quit and read_request(fu, request_path)
        if request and request.id ~= last_id then
            last_id = request.id
            if is_stale(request.id) then
                print("[AutoNobg] Ignoring stale request " .. request.id)
                claim_request(fu, request_path)
            else
                -- Ack first: it is the app's only liveness signal.
                reply(fu, ack_path, request.id .. ":")
                if claim_request(fu, request_path) then
                    local body, should_quit = core.handle(request.body)
                    reply(fu, response_path, request.id .. ":" .. base64(body))
                    quit = should_quit
                end
            end
        end

        if not quit then
            bmd.wait(POLL_SECONDS)
        end
    end

    pcall(core.shutdown)
    local current = get_pref(fu, "Owner")
    if current == "" or current == owner then
        set_pref(fu, "Stop", "")
        set_pref(fu, "Probe", "")
        set_pref(fu, "ProbeAck", "")
        set_pref(fu, "Owner", "")
    end
    print("[AutoNobg] Bridge stopped.")
end

-- mailbox_dir is nil when the launcher was never filled in by the app.
return function(require_module, mailbox_dir)
    local fu = fusion_object()
    local resolve = resolve_object()
    if not fu or not resolve then
        print("[AutoNobg] Run this from Workspace > Scripts inside DaVinci Resolve.")
        return
    end
    request_app_launch(fu)
    local owner = take_over(fu)
    if not owner then
        return
    end
    local os_name = platform()
    local json = require_module("json")
    local core = require_module("core")({
        resolve = resolve,
        json = json,
        version = require_module("version"),
    })
    serve(fu, mailbox_dir or default_mailbox_dir(os_name), owner, core, json, require_module("base64"))
end
