-- AutoNobg for DaVinci Resolve: Workspace > Scripts > Utility > AutoNobg.
-- It opens the app (through the app's login watcher) and serves its requests.
--
-- TEMPLATE. `blood run tools.bundle_lua.main` inlines resolve/modules into
-- AutoNobg.bundled.lua, and the app fills in the mailbox dir when it installs
-- that file. Do not edit the installed copy.
---@diagnostic disable: undefined-global

-- Reads as nil until the installer replaces it with a string literal.
local mailbox_dir = __AUTONOBG_MAILBOX_DIR__

-- Module name to source. The sandbox has no require, so every module travels
-- in this file and keeps its own chunk.
local module_bundle = {
["base64"] = [=[
-- Standard-alphabet base64 with padding, in plain Lua (no bit library).
local CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"

local function char_at(n)
    return CHARS:sub(n + 1, n + 1)
end

return function(data)
    local out = {}
    for i = 1, #data, 3 do
        local a, b, c = data:byte(i, i + 2)
        local n = a * 65536 + (b or 0) * 256 + (c or 0)
        out[#out + 1] = char_at(math.floor(n / 262144))
            .. char_at(math.floor(n / 4096) % 64)
            .. (b and char_at(math.floor(n / 64) % 64) or "=")
            .. (c and char_at(n % 64) or "=")
    end
    return table.concat(out)
end
]=],
["bootstrap"] = [=[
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
]=],
["core"] = [=[
-- Request handlers (docs/bridge.md). All frames are integers; record frames are
-- in the timeline's frame rate and ranges are half-open.
---@diagnostic disable: undefined-global

local DEFAULT_BIN = "auto-nobg"
-- The app leaves tracks starting with "auto-nobg" out of its sources.
local CUTOUT_TRACK = "auto-nobg cutout"
-- Mattes go on tracks with this name, which get disabled. Nothing else is ever
-- placed on them, so disabling one cannot hide a cutout or the user's clips.
local MATTE_TRACK = "auto-nobg matte"

return function(deps)
    local resolve, json = deps.resolve, deps.json
    -- The running or last finished render batch. Jobs run one at a time because
    -- each one needs its own set of enabled tracks.
    local render = nil

    local function fail(message)
        error(message, 0)
    end

    local function int(x)
        return math.floor(x + 0.5)
    end

    local function or_null(value)
        if value == nil then
            return json.null
        end
        return value
    end

    local function fps_string(value)
        if type(value) == "number" then
            return value == math.floor(value) and string.format("%d", value) or tostring(value)
        end
        return type(value) == "string" and value:match("[%d%.]+") or nil
    end

    local function current_project()
        local project = resolve:GetProjectManager():GetCurrentProject()
        if not project then
            fail("no project is open")
        end
        return project
    end

    local function current_timeline()
        local project = current_project()
        local timeline = project:GetCurrentTimeline()
        if not timeline then
            fail("no timeline is open")
        end
        return timeline, project
    end

    local function timeline_fps(timeline)
        local text = fps_string(timeline:GetSetting("timelineFrameRate"))
        if not tonumber(text) then
            fail("could not read the timeline frame rate")
        end
        return text, tonumber(text)
    end

    local function track_items(timeline, track)
        return timeline:GetItemListInTrack("video", track) or {}
    end

    local function find_items(timeline, item_ids)
        if type(item_ids) ~= "table" or #item_ids == 0 then
            fail("item_ids is empty")
        end
        local by_id = {}
        for track = 1, timeline:GetTrackCount("video") do
            for _, item in ipairs(track_items(timeline, track)) do
                by_id[item:GetUniqueId()] = { item = item, track = track }
            end
        end
        local found = {}
        for i, id in ipairs(item_ids) do
            local entry = by_id[id]
            if not entry then
                fail("clip not found on the current timeline: " .. tostring(id))
            end
            found[i] = { id = id, item = entry.item, track = entry.track }
        end
        return found
    end

    local function clip_property(media, key)
        local ok, value = pcall(function() return media:GetClipProperty(key) end)
        if ok then
            return value
        end
        return nil
    end

    -- Returns source_start, source_end (half-open) and whether it is retimed.
    local function source_range(item, record_len, source_fps, fps)
        if type(item.GetSourceStartFrame) ~= "function" then
            local offset = int(item:GetLeftOffset())
            return offset, offset + record_len, false
        end
        local first, last = item:GetSourceStartFrame(), item:GetSourceEndFrame()
        if not first or not last then
            return 0, record_len, false
        end
        first, last = int(first), int(last)
        local expected = int(record_len * source_fps / fps)
        -- The docs do not say whether GetSourceEndFrame is inclusive, so take
        -- the reading that agrees with the record length.
        if math.abs(last - first + 1 - expected) < math.abs(last - first - expected) then
            last = last + 1
        end
        return first, last, math.abs(last - first - expected) > 1
    end

    local function clip_source(found, fps_text, fps)
        local item = found.item
        local record_start, record_end = int(item:GetStart()), int(item:GetEnd())
        local media = item:GetMediaPoolItem()
        local file_path, source_fps = "", fps_text
        if media then
            file_path = clip_property(media, "File Path") or ""
            source_fps = fps_string(clip_property(media, "FPS")) or fps_text
        end
        local first, last, retimed = source_range(item, record_end - record_start,
            tonumber(source_fps) or fps, fps)
        local reason = nil
        if not media then
            reason = "generator or title with no media"
        elseif file_path == "" then
            reason = "no source file (compound clip, Fusion clip or generator)"
        elseif file_path:find("%[%d+%-%d+%]") then
            reason = "image sequence"
        elseif (item:GetFusionCompCount() or 0) > 0 then
            reason = "has a Fusion composition"
        elseif retimed then
            reason = "retimed clip"
        end
        return {
            item_id = found.id,
            name = item:GetName(),
            file_path = file_path,
            track = found.track,
            record_start = record_start,
            record_end = record_end,
            source_start = first,
            source_end = last,
            source_fps = source_fps,
            needs_render = reason ~= nil,
            reason = or_null(reason),
        }
    end

    local function timeline_info()
        local timeline, project = current_timeline()
        local start_frame, end_frame = int(timeline:GetStartFrame()), int(timeline:GetEndFrame())
        local marks = timeline.GetMarkInOut and timeline:GetMarkInOut() or {}
        -- Mark values are relative to the timeline start and include the out frame.
        local mark = marks.video or marks.audio or {}
        local range_start = mark["in"] and start_frame + mark["in"] or nil
        local range_end = mark["out"] and start_frame + mark["out"] + 1 or nil
        local current = timeline:GetCurrentVideoItem()
        local current_id = current and current:GetUniqueId()
        local tracks, items = {}, {}
        for track = 1, timeline:GetTrackCount("video") do
            local enabled = timeline:GetIsTrackEnabled("video", track) and true or false
            tracks[#tracks + 1] = {
                index = track,
                name = timeline:GetTrackName("video", track),
                enabled = enabled,
                locked = timeline:GetIsTrackLocked("video", track) and true or false,
            }
            for _, item in ipairs(enabled and track_items(timeline, track) or {}) do
                local first, last = int(item:GetStart()), int(item:GetEnd())
                if (not range_start or last > range_start) and (not range_end or first < range_end) then
                    local id = item:GetUniqueId()
                    items[#items + 1] = {
                        item_id = id,
                        name = item:GetName(),
                        track = track,
                        start = first,
                        ["end"] = last,
                        selected = id == current_id,
                    }
                end
            end
        end
        return {
            project = project:GetName(),
            timeline = timeline:GetName(),
            timeline_id = timeline:GetUniqueId(),
            fps = (timeline_fps(timeline)),
            start_frame = start_frame,
            end_frame = end_frame,
            tracks = tracks,
            items = items,
        }
    end

    -----------------------------------------------------------------------
    -- Rendering
    -----------------------------------------------------------------------

    local function save_user_state(timeline)
        local saved = {
            page = resolve:GetCurrentPage(),
            marks = timeline.GetMarkInOut and (timeline:GetMarkInOut() or {}) or nil,
            enabled = {},
        }
        for track = 1, timeline:GetTrackCount("video") do
            saved.enabled[track] = timeline:GetIsTrackEnabled("video", track)
        end
        return saved
    end

    -- A temporary preset is the only way to read the whole Deliver state back.
    local function save_render_settings(project, saved)
        local name = "AutoNobg-Backup-" .. os.time() .. "-" .. math.random(1000, 9999)
        if project:SaveAsNewRenderPreset(name) then
            saved.preset = name
        end
        saved.format_codec = project:GetCurrentRenderFormatAndCodec()
        saved.mode = project:GetCurrentRenderMode()
    end

    local function restore_marks(timeline, marks)
        if not marks then
            return
        end
        for _, kind in ipairs({ "video", "audio" }) do
            local mark = marks[kind]
            if mark and (mark["in"] or mark["out"]) then
                local last = timeline:GetEndFrame() - timeline:GetStartFrame() - 1
                timeline:SetMarkInOut(mark["in"] or 0, mark["out"] or last, kind)
            else
                timeline:ClearMarkInOut(kind)
            end
        end
    end

    local function restore_user_state(batch)
        local project, timeline, saved = batch.project, batch.timeline, batch.saved
        local function attempt(what, action)
            local ok, err = pcall(action)
            if not ok then
                print("[AutoNobg] Could not restore " .. what .. ": " .. tostring(err))
            end
        end
        for _, job in ipairs(batch.jobs) do
            if job.id then
                attempt("the render queue", function() project:DeleteRenderJob(job.id) end)
            end
        end
        attempt("render settings", function()
            if saved.preset then
                project:LoadRenderPreset(saved.preset)
                project:DeleteRenderPreset(saved.preset)
                return
            end
            if saved.format_codec then
                project:SetCurrentRenderFormatAndCodec(saved.format_codec.format, saved.format_codec.codec)
            end
            if saved.mode then
                project:SetCurrentRenderMode(saved.mode)
            end
            project:SetRenderSettings({ SelectAllFrames = true, ExportVideo = true, ExportAudio = true })
        end)
        attempt("track states", function()
            for track, enabled in ipairs(saved.enabled) do
                timeline:SetTrackEnable("video", track, enabled)
            end
        end)
        attempt("the page", function()
            if saved.page then
                resolve:OpenPage(saved.page)
            end
        end)
        attempt("In/Out marks", function() restore_marks(timeline, saved.marks) end)
    end

    -- Only the clip's own track renders, so clips above it stay out of the cutout.
    local function isolate_track(timeline, keep)
        for track = 1, timeline:GetTrackCount("video") do
            timeline:SetTrackEnable("video", track, track == keep)
        end
    end

    local function prores_codec(project)
        for _, codec in pairs(project:GetRenderCodecs("mov") or {}) do
            if codec == "ProRes422HQ" then
                return codec
            end
        end
        for description, codec in pairs(project:GetRenderCodecs("mov") or {}) do
            if description:find("422 HQ", 1, true) and description:find("ProRes", 1, true) then
                return codec
            end
        end
        return "ProRes422HQ"
    end

    local function add_job(batch, job)
        local project, timeline = batch.project, batch.timeline
        isolate_track(timeline, job.track)
        local settings = {
            SelectAllFrames = false,
            MarkIn = job.record_start,
            MarkOut = job.record_end - 1,
            TargetDir = batch.dir,
            CustomName = job.name,
            ExportVideo = true,
            ExportAudio = false,
            ExportSubtitle = false,
            ReplaceExistingFilesInPlace = true,
        }
        settings.FormatWidth = tonumber(timeline:GetSetting("timelineResolutionWidth"))
        settings.FormatHeight = tonumber(timeline:GetSetting("timelineResolutionHeight"))
        if not project:SetRenderSettings(settings) then
            fail("Resolve rejected the render settings")
        end
        local id = project:AddRenderJob()
        if not id or id == "" then
            fail("Resolve did not add a render job")
        end
        job.id = id
    end

    local function start_job(batch, job)
        batch.project:SetCurrentTimeline(batch.timeline)
        isolate_track(batch.timeline, job.track)
        if batch.project:StartRendering(job.id) then
            return true
        end
        -- The Deliver page sometimes refuses the first start while it settles.
        bmd.wait(0.5)
        return batch.project:StartRendering(job.id) and true or false
    end

    local function finish_batch(batch)
        batch.finished = true
        restore_user_state(batch)
    end

    local function job_status(batch, job)
        local status = batch.project:GetRenderJobStatus(job.id)
        return type(status) == "table" and status or {}
    end

    -- Move the batch forward once Resolve stops rendering the active job.
    local function tick()
        local batch = render
        if not batch or batch.finished or batch.project:IsRenderingInProgress() then
            return
        end
        local job = batch.jobs[batch.index]
        local status = job_status(batch, job)
        local problem = status.Error and tostring(status.Error) or ""
        -- JobStatus is localized, so only Error and CompletionPercentage count.
        local percent = tonumber(status.CompletionPercentage)
        if problem == "" and (percent == nil or percent == 0) and not job.restarted then
            job.restarted = true
            if start_job(batch, job) then
                return
            end
        end
        if problem == "" and percent and percent < 100 then
            problem = "render incomplete (" .. percent .. "%)"
        -- bmd cannot be trusted with non-ASCII Windows paths, so only ASCII ones
        -- are checked; the app looks for the file either way.
        elseif problem == "" and not job.path:find("[\128-\255]") and not bmd.fileexists(job.path) then
            problem = "Resolve wrote no file at " .. job.path
        end
        job.done = true
        job.error = problem ~= "" and problem or nil
        while true do
            batch.index = batch.index + 1
            local following = batch.jobs[batch.index]
            if not following then
                finish_batch(batch)
                return
            end
            if start_job(batch, following) then
                return
            end
            following.done = true
            following.error = "Resolve refused to start the render"
        end
    end

    local function render_clips(req)
        if render and not render.finished then
            fail("a render is already running")
        end
        if type(req.dir) ~= "string" or req.dir == "" then
            fail("dir is missing")
        end
        local timeline, project = current_timeline()
        local dir = req.dir:gsub("[/\\]+$", "")
        local jobs = {}
        for i, found in ipairs(find_items(timeline, req.item_ids)) do
            local name = found.id:gsub("[^%w%-_]", "_")
            jobs[i] = {
                item_id = found.id,
                name = name,
                path = dir .. "/" .. name .. ".mov",
                track = found.track,
                record_start = int(found.item:GetStart()),
                record_end = int(found.item:GetEnd()),
            }
        end
        local batch = { project = project, timeline = timeline, dir = dir, jobs = jobs, index = 1,
            saved = save_user_state(timeline) }
        local ok, err = pcall(function()
            resolve:OpenPage("deliver")
            save_render_settings(project, batch.saved)
            if not project:SetCurrentRenderFormatAndCodec("mov", prores_codec(project)) then
                fail("Resolve cannot render ProRes 422 HQ")
            end
            project:SetCurrentRenderMode(1)
            for _, job in ipairs(jobs) do
                add_job(batch, job)
            end
            if not start_job(batch, jobs[1]) then
                fail("Resolve refused to start the render")
            end
        end)
        if not ok then
            finish_batch(batch)
            error(err, 0)
        end
        render = batch
        local job_ids = {}
        for i, job in ipairs(jobs) do
            job_ids[i] = job.id
        end
        return { started = true, job_ids = job_ids }
    end

    local function render_progress()
        tick()
        local batch = render
        if not batch then
            return { active = false, progress = 0, status = "Idle", done = true, renders = {} }
        end
        local renders, finished, failed = {}, 0, false
        for i, job in ipairs(batch.jobs) do
            if job.done then
                finished = finished + 1
                failed = failed or job.error ~= nil
            end
            renders[i] = {
                item_id = job.item_id,
                path = job.path,
                ok = job.done == true and job.error == nil,
                error = or_null(job.error),
            }
        end
        local status = "Rendering"
        if batch.finished then
            status = batch.cancelled and "Cancelled" or (failed and "Failed" or "Completed")
        elseif batch.project:IsRenderingInProgress() then
            local percent = tonumber(job_status(batch, batch.jobs[batch.index]).CompletionPercentage)
            finished = finished + (percent or 0) / 100
        end
        return {
            active = not batch.finished,
            progress = math.floor(finished / #batch.jobs * 100),
            status = status,
            done = batch.finished == true,
            renders = renders,
        }
    end

    local function cancel_render()
        local batch = render
        if batch and not batch.finished then
            batch.project:StopRendering()
            local deadline = os.time() + 5
            while batch.project:IsRenderingInProgress() and os.time() < deadline do
                bmd.wait(0.1)
            end
            for _, job in ipairs(batch.jobs) do
                if not job.done then
                    job.done = true
                    job.error = "cancelled"
                end
            end
            batch.cancelled = true
            finish_batch(batch)
        end
        return { cancelled = true }
    end

    -----------------------------------------------------------------------
    -- Import
    -----------------------------------------------------------------------

    local function bin_folder(media_pool, name)
        local root = media_pool:GetRootFolder()
        for _, folder in ipairs(root:GetSubFolderList() or {}) do
            if folder:GetName() == name then
                return folder
            end
        end
        return media_pool:AddSubFolder(root, name) or fail("could not create the bin " .. name)
    end

    local function import_media(media_pool, folder, result)
        local source = result.path
        if result.kind == "png_seq" then
            source = { FilePath = result.path, StartIndex = result.start_index, EndIndex = result.end_index }
        end
        media_pool:SetCurrentFolder(folder)
        local imported = media_pool:ImportMedia({ source })
        if imported and imported[1] then
            return imported[1]
        end
        -- Importing a file that is already in the bin can return nothing.
        for _, clip in ipairs(folder:GetClipList() or {}) do
            if clip_property(clip, "File Path") == result.path then
                return clip
            end
        end
        fail("Resolve could not import " .. tostring(result.path))
    end

    local function range_empty(timeline, track, first, last)
        for _, item in ipairs(track_items(timeline, track)) do
            if item:GetStart() < last and item:GetEnd() > first then
                return false
            end
        end
        return true
    end

    -- Returns the track and whether it was added for this clip.
    local function pick_track(timeline, above, first, last, matte)
        for track = above + 1, timeline:GetTrackCount("video") do
            local is_matte = timeline:GetTrackName("video", track) == MATTE_TRACK
            local usable = is_matte == matte
                and not timeline:GetIsTrackLocked("video", track)
                and (matte or timeline:GetIsTrackEnabled("video", track))
            if usable and range_empty(timeline, track, first, last) then
                return track, false
            end
        end
        if not timeline:AddTrack("video") then
            fail("could not add a video track")
        end
        local track = timeline:GetTrackCount("video")
        timeline:SetTrackName("video", track, matte and MATTE_TRACK or CUTOUT_TRACK)
        return track, true
    end

    -- A blocked append returns a dead item whose methods answer nothing.
    local function append(media_pool, media, record_start, track, end_frame)
        local items = media_pool:AppendToTimeline({ {
            mediaPoolItem = media,
            startFrame = 0,
            endFrame = end_frame,
            recordFrame = record_start,
            trackIndex = track,
            mediaType = 1,
        } })
        local item = items and items[1]
        if not item then
            return nil
        end
        local ok, start, stop = pcall(function() return item:GetStart(), item:GetEnd() end)
        if ok and start and stop then
            return item, start, stop
        end
        return nil
    end

    local function source_frames(media, result, record_len, fps)
        local media_fps = tonumber(fps_string(clip_property(media, "FPS"))) or fps
        local wanted = int(record_len * media_fps / fps)
        local available = tonumber(clip_property(media, "Frames"))
        if result.kind == "png_seq" then
            available = result.end_index - result.start_index + 1
        end
        if available and available > 0 and available < wanted then
            wanted = available
        end
        return math.max(1, wanted)
    end

    local function place(timeline, media_pool, media, result, found, fps)
        local record_start, record_end = int(found.item:GetStart()), int(found.item:GetEnd())
        local record_len = record_end - record_start
        local matte = result.kind == "matte"
        local track, added = pick_track(timeline, found.track, record_start, record_end, matte)
        local function give_up(message, item)
            if item then
                timeline:DeleteClips({ item }, false)
            end
            if added then
                timeline:DeleteTrack("video", track)
            elseif matte then
                timeline:SetTrackEnable("video", track, false)
            end
            fail(message)
        end
        if matte then
            timeline:SetTrackEnable("video", track, true)
        end
        local frames = source_frames(media, result, record_len, fps)
        local item, start, stop = append(media_pool, media, record_start, track, frames - 1)
        -- Some Resolve builds treat endFrame as exclusive and place one frame
        -- short, so ask for one more and keep it only if it fits exactly.
        if item and start == record_start and stop == record_end - 1 then
            timeline:DeleteClips({ item }, false)
            item, start, stop = append(media_pool, media, record_start, track, frames)
            if not item or stop ~= record_end then
                if item then
                    timeline:DeleteClips({ item }, false)
                end
                item, start = append(media_pool, media, record_start, track, frames - 1)
            end
        end
        if not item then
            give_up("Resolve did not place the clip")
        end
        if start ~= record_start then
            give_up("Resolve placed the clip at frame " .. tostring(start) .. " instead of "
                .. record_start, item)
        end
        if matte then
            timeline:SetTrackEnable("video", track, false)
        end
        return track
    end

    local function import_results(req)
        if render and not render.finished then
            fail("a render is running")
        end
        if req.placement and req.placement ~= "track_above" then
            fail("unknown placement: " .. tostring(req.placement))
        end
        if type(req.results) ~= "table" or #req.results == 0 then
            fail("results is empty")
        end
        local timeline, project = current_timeline()
        local _, fps = timeline_fps(timeline)
        local media_pool = project:GetMediaPool()
        local previous = media_pool:GetCurrentFolder()
        local folder = bin_folder(media_pool, req.bin or DEFAULT_BIN)

        -- Cutouts first, so they sit below the mattes.
        local order = {}
        for _, wants_matte in ipairs({ false, true }) do
            for i, result in ipairs(req.results) do
                if (result.kind == "matte") == wants_matte then
                    order[#order + 1] = i
                end
            end
        end

        local placed = {}
        for _, i in ipairs(order) do
            local result = req.results[i]
            local ok, outcome = pcall(function()
                local found = find_items(timeline, { result.item_id })[1]
                local media = import_media(media_pool, folder, result)
                return place(timeline, media_pool, media, result, found, fps)
            end)
            placed[i] = {
                item_id = or_null(result.item_id),
                kind = or_null(result.kind),
                track = ok and outcome or json.null,
                ok = ok,
                error = ok and json.null or tostring(outcome),
            }
        end
        if previous then
            media_pool:SetCurrentFolder(previous)
        end
        return { placed = placed }
    end

    -----------------------------------------------------------------------
    -- Dispatch
    -----------------------------------------------------------------------

    local handlers = {
        Ping = function()
            return { ok = true, version = deps.version, resolve = resolve:GetVersionString(),
                product = resolve:GetProductName() }
        end,
        GetTimelineInfo = timeline_info,
        GetClipSources = function(req)
            local timeline = current_timeline()
            local fps_text, fps = timeline_fps(timeline)
            local clips = {}
            for i, found in ipairs(find_items(timeline, req.item_ids)) do
                clips[i] = clip_source(found, fps_text, fps)
            end
            return { clips = clips }
        end,
        RenderClips = render_clips,
        GetRenderProgress = render_progress,
        CancelRender = cancel_render,
        ImportResults = import_results,
        Exit = function() return { ok = true } end,
    }

    local function failure(message, func)
        return json.encode({ error = true, message = message, func = or_null(func) })
    end

    -- Returns the response JSON and whether the loop should stop.
    local function handle(body)
        local req = json.decode(body)
        if type(req) ~= "table" then
            return failure("invalid JSON request"), false
        end
        local handler = handlers[req.func]
        if not handler then
            return failure("unknown function", req.func), false
        end
        print("[AutoNobg] " .. req.func)
        local ok, response = pcall(function() return json.encode(handler(req)) end)
        if not ok then
            print("[AutoNobg] " .. req.func .. " failed: " .. tostring(response))
            return failure(tostring(response), req.func), false
        end
        return response, req.func == "Exit"
    end

    return { handle = handle, tick = tick, shutdown = cancel_render }
end
]=],
["json"] = [=[
-- Module options:
-- dkjson 2.5 (MIT, license below) as adapted for Resolve: the lpeg path is off
-- because the sandbox has no require.
local always_try_using_lpeg = false
local register_global_module_table = false
local global_module_name = 'json'

--[==[

David Kolf's JSON module for Lua 5.1/5.2

Version 2.5


For the documentation see the corresponding readme.txt or visit
<http://dkolf.de/src/dkjson-lua.fsl/>.

You can contact the author by sending an e-mail to 'david' at the
domain 'dkolf.de'.


Copyright (C) 2010-2014 David Heiko Kolf

Permission is hereby granted, free of charge, to any person obtaining
a copy of this software and associated documentation files (the
"Software"), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Software, and to
permit persons to whom the Software is furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be
included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS
BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN
ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

--]==]

-- global dependencies:
local pairs, type, tostring, tonumber, getmetatable, setmetatable, rawset =
      pairs, type, tostring, tonumber, getmetatable, setmetatable, rawset
local error, pcall, select = error, pcall, select
local floor, huge = math.floor, math.huge
local strrep, gsub, strsub, strbyte, strchar, strfind, strlen, strformat =
      string.rep, string.gsub, string.sub, string.byte, string.char,
      string.find, string.len, string.format
local strmatch = string.match
local concat = table.concat

local json = { version = "dkjson 2.5" }

if register_global_module_table then
  _G[global_module_name] = json
end

local _ENV = nil -- blocking globals in Lua 5.2

json.null = setmetatable ({}, {
  __tojson = function () return "null" end
})

local function isarray (tbl)
  local max, n, arraylen = 0, 0, 0
  for k,v in pairs (tbl) do
    if k == 'n' and type(v) == 'number' then
      arraylen = v
      if v > max then
        max = v
      end
    else
      if type(k) ~= 'number' or k < 1 or floor(k) ~= k then
        return false
      end
      if k > max then
        max = k
      end
      n = n + 1
    end
  end
  if max > 10 and max > arraylen and max > n * 2 then
    return false -- don't create an array with too many holes
  end
  return true, max
end

local escapecodes = {
  ["\""] = "\\\"", ["\\"] = "\\\\", ["\b"] = "\\b", ["\f"] = "\\f",
  ["\n"] = "\\n",  ["\r"] = "\\r",  ["\t"] = "\\t"
}

local function escapeutf8 (uchar)
  local value = escapecodes[uchar]
  if value then
    return value
  end
  local a, b, c, d = strbyte (uchar, 1, 4)
  a, b, c, d = a or 0, b or 0, c or 0, d or 0
  if a <= 0x7f then
    value = a
  elseif 0xc0 <= a and a <= 0xdf and b >= 0x80 then
    value = (a - 0xc0) * 0x40 + b - 0x80
  elseif 0xe0 <= a and a <= 0xef and b >= 0x80 and c >= 0x80 then
    value = ((a - 0xe0) * 0x40 + b - 0x80) * 0x40 + c - 0x80
  elseif 0xf0 <= a and a <= 0xf7 and b >= 0x80 and c >= 0x80 and d >= 0x80 then
    value = (((a - 0xf0) * 0x40 + b - 0x80) * 0x40 + c - 0x80) * 0x40 + d - 0x80
  else
    return ""
  end
  if value <= 0xffff then
    return strformat ("\\u%.4x", value)
  elseif value <= 0x10ffff then
    -- encode as UTF-16 surrogate pair
    value = value - 0x10000
    local highsur, lowsur = 0xD800 + floor (value/0x400), 0xDC00 + (value % 0x400)
    return strformat ("\\u%.4x\\u%.4x", highsur, lowsur)
  else
    return ""
  end
end

local function fsub (str, pattern, repl)
  -- gsub always builds a new string in a buffer, even when no match
  -- exists. First using find should be more efficient when most strings
  -- don't contain the pattern.
  if strfind (str, pattern) then
    return gsub (str, pattern, repl)
  else
    return str
  end
end

local function quotestring (value)
  -- based on the regexp "escapable" in https://github.com/douglascrockford/JSON-js
  value = fsub (value, "[%z\1-\31\"\\\127]", escapeutf8)
  if strfind (value, "[\194\216\220\225\226\239]") then
    value = fsub (value, "\194[\128-\159\173]", escapeutf8)
    value = fsub (value, "\216[\128-\132]", escapeutf8)
    value = fsub (value, "\220\143", escapeutf8)
    value = fsub (value, "\225\158[\180\181]", escapeutf8)
    value = fsub (value, "\226\128[\140-\143\168-\175]", escapeutf8)
    value = fsub (value, "\226\129[\160-\175]", escapeutf8)
    value = fsub (value, "\239\187\191", escapeutf8)
    value = fsub (value, "\239\191[\176-\191]", escapeutf8)
  end
  return "\"" .. value .. "\""
end
json.quotestring = quotestring

local function replace(str, o, n)
  local i, j = strfind (str, o, 1, true)
  if i then
    return strsub(str, 1, i-1) .. n .. strsub(str, j+1, -1)
  else
    return str
  end
end

-- locale independent num2str and str2num functions
local decpoint, numfilter

local function updatedecpoint ()
  decpoint = strmatch(tostring(0.5), "([^05+])")
  -- build a filter that can be used to remove group separators
  numfilter = "[^0-9%-%+eE" .. gsub(decpoint, "[%^%$%(%)%%%.%[%]%*%+%-%?]", "%%%0") .. "]+"
end

updatedecpoint()

local function num2str (num)
  return replace(fsub(tostring(num), numfilter, ""), decpoint, ".")
end

local function str2num (str)
  local num = tonumber(replace(str, ".", decpoint))
  if not num then
    updatedecpoint()
    num = tonumber(replace(str, ".", decpoint))
  end
  return num
end

local function addnewline2 (level, buffer, buflen)
  buffer[buflen+1] = "\n"
  buffer[buflen+2] = strrep ("  ", level)
  buflen = buflen + 2
  return buflen
end

function json.addnewline (state)
  if state.indent then
    state.bufferlen = addnewline2 (state.level or 0,
                           state.buffer, state.bufferlen or #(state.buffer))
  end
end

local encode2 -- forward declaration

local function addpair (key, value, prev, indent, level, buffer, buflen, tables, globalorder, state)
  local kt = type (key)
  if kt ~= 'string' and kt ~= 'number' then
    return nil, "type '" .. kt .. "' is not supported as a key by JSON."
  end
  if prev then
    buflen = buflen + 1
    buffer[buflen] = ","
  end
  if indent then
    buflen = addnewline2 (level, buffer, buflen)
  end
  buffer[buflen+1] = quotestring (key)
  buffer[buflen+2] = ":"
  return encode2 (value, indent, level, buffer, buflen + 2, tables, globalorder, state)
end

local function appendcustom(res, buffer, state)
  local buflen = state.bufferlen
  if type (res) == 'string' then
    buflen = buflen + 1
    buffer[buflen] = res
  end
  return buflen
end

local function exception(reason, value, state, buffer, buflen, defaultmessage)
  defaultmessage = defaultmessage or reason
  local handler = state.exception
  if not handler then
    return nil, defaultmessage
  else
    state.bufferlen = buflen
    local ret, msg = handler (reason, value, state, defaultmessage)
    if not ret then return nil, msg or defaultmessage end
    return appendcustom(ret, buffer, state)
  end
end

function json.encodeexception(reason, value, state, defaultmessage)
  return quotestring("<" .. defaultmessage .. ">")
end

encode2 = function (value, indent, level, buffer, buflen, tables, globalorder, state)
  local valtype = type (value)
  local valmeta = getmetatable (value)
  valmeta = type (valmeta) == 'table' and valmeta -- only tables
  local valtojson = valmeta and valmeta.__tojson
  if valtojson then
    if tables[value] then
      return exception('reference cycle', value, state, buffer, buflen)
    end
    tables[value] = true
    state.bufferlen = buflen
    local ret, msg = valtojson (value, state)
    if not ret then return exception('custom encoder failed', value, state, buffer, buflen, msg) end
    tables[value] = nil
    buflen = appendcustom(ret, buffer, state)
  elseif value == nil then
    buflen = buflen + 1
    buffer[buflen] = "null"
  elseif valtype == 'number' then
    local s
    if value ~= value or value >= huge or -value >= huge then
      -- This is the behaviour of the original JSON implementation.
      s = "null"
    else
      s = num2str (value)
    end
    buflen = buflen + 1
    buffer[buflen] = s
  elseif valtype == 'boolean' then
    buflen = buflen + 1
    buffer[buflen] = value and "true" or "false"
  elseif valtype == 'string' then
    buflen = buflen + 1
    buffer[buflen] = quotestring (value)
  elseif valtype == 'table' then
    if tables[value] then
      return exception('reference cycle', value, state, buffer, buflen)
    end
    tables[value] = true
    level = level + 1
    local isa, n = isarray (value)
    if n == 0 and valmeta and valmeta.__jsontype == 'object' then
      isa = false
    end
    local msg
    if isa then -- JSON array
      buflen = buflen + 1
      buffer[buflen] = "["
      for i = 1, n do
        buflen, msg = encode2 (value[i], indent, level, buffer, buflen, tables, globalorder, state)
        if not buflen then return nil, msg end
        if i < n then
          buflen = buflen + 1
          buffer[buflen] = ","
        end
      end
      buflen = buflen + 1
      buffer[buflen] = "]"
    else -- JSON object
      local prev = false
      buflen = buflen + 1
      buffer[buflen] = "{"
      local order = valmeta and valmeta.__jsonorder or globalorder
      if order then
        local used = {}
        n = #order
        for i = 1, n do
          local k = order[i]
          local v = value[k]
          if v then
            used[k] = true
            buflen, msg = addpair (k, v, prev, indent, level, buffer, buflen, tables, globalorder, state)
            prev = true -- add a seperator before the next element
          end
        end
        for k,v in pairs (value) do
          if not used[k] then
            buflen, msg = addpair (k, v, prev, indent, level, buffer, buflen, tables, globalorder, state)
            if not buflen then return nil, msg end
            prev = true -- add a seperator before the next element
          end
        end
      else -- unordered
        for k,v in pairs (value) do
          buflen, msg = addpair (k, v, prev, indent, level, buffer, buflen, tables, globalorder, state)
          if not buflen then return nil, msg end
          prev = true -- add a seperator before the next element
        end
      end
      if indent then
        buflen = addnewline2 (level - 1, buffer, buflen)
      end
      buflen = buflen + 1
      buffer[buflen] = "}"
    end
    tables[value] = nil
  else
    return exception ('unsupported type', value, state, buffer, buflen,
      "type '" .. valtype .. "' is not supported by JSON.")
  end
  return buflen
end

function json.encode (value, state)
  state = state or {}
  local oldbuffer = state.buffer
  local buffer = oldbuffer or {}
  state.buffer = buffer
  updatedecpoint()
  local ret, msg = encode2 (value, state.indent, state.level or 0,
                   buffer, state.bufferlen or 0, state.tables or {}, state.keyorder, state)
  if not ret then
    error (msg, 2)
  elseif oldbuffer == buffer then
    state.bufferlen = ret
    return true
  else
    state.bufferlen = nil
    state.buffer = nil
    return concat (buffer)
  end
end

local function loc (str, where)
  local line, pos, linepos = 1, 1, 0
  while true do
    pos = strfind (str, "\n", pos, true)
    if pos and pos < where then
      line = line + 1
      linepos = pos
      pos = pos + 1
    else
      break
    end
  end
  return "line " .. line .. ", column " .. (where - linepos)
end

local function unterminated (str, what, where)
  return nil, strlen (str) + 1, "unterminated " .. what .. " at " .. loc (str, where)
end

local function scanwhite (str, pos)
  while true do
    pos = strfind (str, "%S", pos)
    if not pos then return nil end
    local sub2 = strsub (str, pos, pos + 1)
    if sub2 == "\239\187" and strsub (str, pos + 2, pos + 2) == "\191" then
      -- UTF-8 Byte Order Mark
      pos = pos + 3
    elseif sub2 == "//" then
      pos = strfind (str, "[\n\r]", pos + 2)
      if not pos then return nil end
    elseif sub2 == "/*" then
      pos = strfind (str, "*/", pos + 2)
      if not pos then return nil end
      pos = pos + 2
    else
      return pos
    end
  end
end

local escapechars = {
  ["\""] = "\"", ["\\"] = "\\", ["/"] = "/", ["b"] = "\b", ["f"] = "\f",
  ["n"] = "\n", ["r"] = "\r", ["t"] = "\t"
}

local function unichar (value)
  if value < 0 then
    return nil
  elseif value <= 0x007f then
    return strchar (value)
  elseif value <= 0x07ff then
    return strchar (0xc0 + floor(value/0x40),
                    0x80 + (floor(value) % 0x40))
  elseif value <= 0xffff then
    return strchar (0xe0 + floor(value/0x1000),
                    0x80 + (floor(value/0x40) % 0x40),
                    0x80 + (floor(value) % 0x40))
  elseif value <= 0x10ffff then
    return strchar (0xf0 + floor(value/0x40000),
                    0x80 + (floor(value/0x1000) % 0x40),
                    0x80 + (floor(value/0x40) % 0x40),
                    0x80 + (floor(value) % 0x40))
  else
    return nil
  end
end

local function scanstring (str, pos)
  local lastpos = pos + 1
  local buffer, n = {}, 0
  while true do
    local nextpos = strfind (str, "[\"\\]", lastpos)
    if not nextpos then
      return unterminated (str, "string", pos)
    end
    if nextpos > lastpos then
      n = n + 1
      buffer[n] = strsub (str, lastpos, nextpos - 1)
    end
    if strsub (str, nextpos, nextpos) == "\"" then
      lastpos = nextpos + 1
      break
    else
      local escchar = strsub (str, nextpos + 1, nextpos + 1)
      local value
      if escchar == "u" then
        value = tonumber (strsub (str, nextpos + 2, nextpos + 5), 16)
        if value then
          local value2
          if 0xD800 <= value and value <= 0xDBff then
            -- we have the high surrogate of UTF-16. Check if there is a
            -- low surrogate escaped nearby to combine them.
            if strsub (str, nextpos + 6, nextpos + 7) == "\\u" then
              value2 = tonumber (strsub (str, nextpos + 8, nextpos + 11), 16)
              if value2 and 0xDC00 <= value2 and value2 <= 0xDFFF then
                value = (value - 0xD800)  * 0x400 + (value2 - 0xDC00) + 0x10000
              else
                value2 = nil -- in case it was out of range for a low surrogate
              end
            end
          end
          value = value and unichar (value)
          if value then
            if value2 then
              lastpos = nextpos + 12
            else
              lastpos = nextpos + 6
            end
          end
        end
      end
      if not value then
        value = escapechars[escchar] or escchar
        lastpos = nextpos + 2
      end
      n = n + 1
      buffer[n] = value
    end
  end
  if n == 1 then
    return buffer[1], lastpos
  elseif n > 1 then
    return concat (buffer), lastpos
  else
    return "", lastpos
  end
end

local scanvalue -- forward declaration

local function scantable (what, closechar, str, startpos, nullval, objectmeta, arraymeta)
  local len = strlen (str)
  local tbl, n = {}, 0
  local pos = startpos + 1
  if what == 'object' then
    setmetatable (tbl, objectmeta)
  else
    setmetatable (tbl, arraymeta)
  end
  while true do
    pos = scanwhite (str, pos)
    if not pos then return unterminated (str, what, startpos) end
    local char = strsub (str, pos, pos)
    if char == closechar then
      return tbl, pos + 1
    end
    local val1, err
    val1, pos, err = scanvalue (str, pos, nullval, objectmeta, arraymeta)
    if err then return nil, pos, err end
    pos = scanwhite (str, pos)
    if not pos then return unterminated (str, what, startpos) end
    char = strsub (str, pos, pos)
    if char == ":" then
      if val1 == nil then
        return nil, pos, "cannot use nil as table index (at " .. loc (str, pos) .. ")"
      end
      pos = scanwhite (str, pos + 1)
      if not pos then return unterminated (str, what, startpos) end
      local val2
      val2, pos, err = scanvalue (str, pos, nullval, objectmeta, arraymeta)
      if err then return nil, pos, err end
      tbl[val1] = val2
      pos = scanwhite (str, pos)
      if not pos then return unterminated (str, what, startpos) end
      char = strsub (str, pos, pos)
    else
      n = n + 1
      tbl[n] = val1
    end
    if char == "," then
      pos = pos + 1
    end
  end
end

scanvalue = function (str, pos, nullval, objectmeta, arraymeta)
  pos = pos or 1
  pos = scanwhite (str, pos)
  if not pos then
    return nil, strlen (str) + 1, "no valid JSON value (reached the end)"
  end
  local char = strsub (str, pos, pos)
  if char == "{" then
    return scantable ('object', "}", str, pos, nullval, objectmeta, arraymeta)
  elseif char == "[" then
    return scantable ('array', "]", str, pos, nullval, objectmeta, arraymeta)
  elseif char == "\"" then
    return scanstring (str, pos)
  else
    local pstart, pend = strfind (str, "^%-?[%d%.]+[eE]?[%+%-]?%d*", pos)
    if pstart then
      local number = str2num (strsub (str, pstart, pend))
      if number then
        return number, pend + 1
      end
    end
    pstart, pend = strfind (str, "^%a%w*", pos)
    if pstart then
      local name = strsub (str, pstart, pend)
      if name == "true" then
        return true, pend + 1
      elseif name == "false" then
        return false, pend + 1
      elseif name == "null" then
        return nullval, pend + 1
      end
    end
    return nil, pos, "no valid JSON value at " .. loc (str, pos)
  end
end

local function optionalmetatables(...)
  if select("#", ...) > 0 then
    return ...
  else
    return {__jsontype = 'object'}, {__jsontype = 'array'}
  end
end

function json.decode (str, pos, nullval, ...)
  local objectmeta, arraymeta = optionalmetatables(...)
  return scanvalue (str, pos, nullval, objectmeta, arraymeta)
end

function json.use_lpeg ()
  -- lpeg can only be loaded through `require`, which Resolve's sandboxed
  -- scripting state removes entirely so the pure-Lua decoder is always used.
  error("lpeg is not available in this environment")
end

if always_try_using_lpeg then
  pcall (json.use_lpeg)
end

return json

]=],
["version"] = [=[
return "0.1.0"
]=],
}

local loaded = {}
local function require_module(name)
    if loaded[name] == nil then
        local chunk = assert(load(module_bundle[name], "=" .. name))
        loaded[name] = chunk()
    end
    return loaded[name]
end

require_module("bootstrap")(require_module, mailbox_dir)
