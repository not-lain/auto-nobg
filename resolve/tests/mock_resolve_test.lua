-- Drives resolve/AutoNobg.bundled.lua through the real file mailbox against a
-- mock Resolve, inside an environment shaped like Resolve's sandbox.
--   luajit resolve/tests/mock_resolve_test.lua

local HERE = (arg[0]:match("^(.*)[/\\]") or ".")
local ROOT = HERE .. "/.."

local function read_file(path)
    local f = assert(io.open(path, "rb"), "cannot open " .. path)
    local text = f:read("*a")
    f:close()
    return text
end

local mock = dofile(HERE .. "/mock_resolve.lua")
local file_exists, media_item = mock.file_exists, mock.media_item

local json = assert(loadfile(ROOT .. "/modules/json.lua"))()

local TMP = (os.getenv("TEMP") or os.getenv("TMPDIR") or "/tmp"):gsub("\\", "/")
local run_id = tostring(os.time()) .. "-" .. tostring({}):match("0x(%x+)")

-- One mailbox dir per world, so a failed test cannot leak files into the next.
local function make_mailbox(name)
    local dir = TMP .. "/autonobg-test-" .. run_id .. "-" .. name
    local command = package.config:sub(1, 1) == "\\"
        and ('mkdir "' .. dir:gsub("/", "\\") .. '"')
        or ("mkdir -p '" .. dir .. "'")
    local status = os.execute(command)
    assert(status == 0 or status == true, "could not create " .. dir)
    return dir
end

local bundle = read_file(ROOT .. "/AutoNobg.bundled.lua")

local function step(w, count)
    for _ = 1, count or 1 do
        for _, co in ipairs(w.loops) do
            if coroutine.status(co) == "suspended" then
                assert(coroutine.resume(co))
            end
        end
    end
end

local function launch(w)
    local source, replaced = bundle:gsub("__AUTONOBG_MAILBOX_DIR__", function()
        return string.format("%q", w.mailbox)
    end)
    assert(replaced == 1, "mailbox placeholder count: " .. replaced)
    local chunk = assert(load(source, "=AutoNobg"))
    setfenv(chunk, w.env)
    local co = coroutine.create(chunk)
    w.loops[#w.loops + 1] = co
    step(w, 10)
    return co
end

local function world(name)
    local w = mock.new_world()
    w.mailbox = make_mailbox(name)
    launch(w)
    return w
end

---------------------------------------------------------------------------
-- The app's side of the mailbox
---------------------------------------------------------------------------
local B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
local B64_VALUE = {}
for i = 1, 64 do B64_VALUE[B64:sub(i, i)] = i - 1 end

local function unbase64(text)
    local out = {}
    for a, b, c, d in text:gmatch("(.)(.)(.)(.)") do
        local n = B64_VALUE[a] * 262144 + B64_VALUE[b] * 4096
            + (B64_VALUE[c] or 0) * 64 + (B64_VALUE[d] or 0)
        out[#out + 1] = string.char(math.floor(n / 65536))
        if c ~= "=" then out[#out + 1] = string.char(math.floor(n / 256) % 256) end
        if d ~= "=" then out[#out + 1] = string.char(n % 256) end
    end
    return table.concat(out)
end

local counter = 0
local function fresh_id(age_seconds)
    counter = counter + 1
    return string.format("%.0f", (os.time() - (age_seconds or 0)) * 1000000 + counter)
end

-- The two shapes core.bridge.request_chunk writes.
local function one_piece(id, body, eq)
    eq = eq or "=="
    return 'return { id = "' .. id .. '", body = [' .. eq .. "[" .. body .. "]" .. eq .. "] }\n"
end

local function many_pieces(id, body, eq, size)
    eq, size = eq or "==", size or 60000
    local lines = {}
    for at = 1, #body, size do
        lines[#lines + 1] = "[" .. eq .. "[" .. body:sub(at, at + size - 1) .. "]" .. eq .. "],"
    end
    return 'return { id = "' .. id .. '", body = table.concat({\n'
        .. table.concat(lines, "\n") .. "\n}) }\n"
end

local function write_file(w, text)
    local f = assert(io.open(w.mailbox .. "/request.lua.tmp", "wb"))
    f:write(text)
    f:close()
    os.remove(w.mailbox .. "/request.lua")
    assert(os.rename(w.mailbox .. "/request.lua.tmp", w.mailbox .. "/request.lua"))
end

local function write_request(w, id, body)
    write_file(w, many_pieces(id, body))
end

local function await(w, id)
    for _ = 1, 400 do
        step(w)
        local path = w.mailbox .. "/response.txt"
        if file_exists(path) then
            local got, data = read_file(path):match("^(%d+):([%w+/=]*)\n$")
            if got == id then
                assert(read_file(w.mailbox .. "/ack.txt") == id .. ":\n", "ack mismatch")
                assert(not file_exists(w.mailbox .. "/request.lua"), "request not claimed")
                return assert(json.decode(unbase64(data))), unbase64(data)
            end
        end
    end
    error("no response for request " .. id)
end

local function call(w, payload)
    local id = fresh_id()
    write_request(w, id, json.encode(payload))
    return await(w, id)
end

---------------------------------------------------------------------------
-- Tests
---------------------------------------------------------------------------
local tests = {}
local function test(name, fn) tests[#tests + 1] = { name = name, fn = fn } end

local function equal(got, want, label)
    if got ~= want then
        error(string.format("%s: expected %s, got %s", label, tostring(want), tostring(got)), 2)
    end
end

local function video(path, fps)
    return media_item({ ["File Path"] = path or "C:/media/clip.mp4", FPS = fps or 24 })
end

local function clip(start, stop, extra)
    local spec = { name = "clip.mp4", start = start, stop = stop, media = video(),
        source_start = 120, source_end = 120 + (stop - start) }
    for k, v in pairs(extra or {}) do spec[k] = v end
    return spec
end

test("launch asks the app to open and flushes with SetData", function()
    local w = world("launch")
    assert(w.flushed and w.flushed.key == "AutoNobgBridge.Flush", "no flush")
    assert(w.flushed.request:match("^%d+ %S+$"), "launch request: " .. tostring(w.flushed.request))
end)

test("Ping and errors", function()
    local w = world("ping")
    local r = call(w, { func = "Ping" })
    equal(r.ok, true, "ok")
    equal(r.version, "0.1.0", "version")
    equal(r.resolve, "21.1.2", "resolve")
    local u = call(w, { func = "Nope" })
    equal(u.error, true, "error")
    equal(u.message, "unknown function", "message")
    equal(u.func, "Nope", "func")
    local e = call(w, { func = "GetClipSources", item_ids = { "gone" } })
    equal(e.error, true, "error")
    equal(e.message, "clip not found on the current timeline: gone", "message")
end)

test("GetTimelineInfo honours marks and disabled tracks", function()
    local w = world("info")
    local tl = w.timeline
    tl:add(); tl:add()
    local first = tl:put(1, clip(86400, 86640))
    tl:put(1, clip(86640, 86700))
    tl:put(2, clip(86400, 86500))
    tl.tracks[2].enabled = false
    tl.current = first
    local all = call(w, { func = "GetTimelineInfo" })
    equal(all.fps, "24", "fps")
    equal(all.start_frame, 86400, "start")
    equal(#all.tracks, 2, "tracks")
    equal(#all.items, 2, "items")
    equal(all.items[1].selected, true, "selected")
    equal(all.items[1]["end"], 86640, "end")
    tl.marks = { video = { ["in"] = 0, out = 239 } }
    equal(#call(w, { func = "GetTimelineInfo" }).items, 1, "items inside the marks")
end)

test("GetClipSources: normal, retimed, compound, mixed rate", function()
    local w = world("sources")
    local tl = w.timeline
    tl:add()
    local normal = tl:put(1, clip(86400, 86640))
    local inclusive = tl:put(1, clip(86640, 86880, { source_end = 120 + 239 }))
    local retimed = tl:put(1, clip(86880, 86980, { source_end = 320 }))
    local compound = tl:put(1, clip(86980, 87080, { media = media_item({ ["File Path"] = "", FPS = 24 }) }))
    local mixed = tl:put(1, clip(87080, 87200, { media = video(nil, 48), source_end = 120 + 240 }))
    local r = call(w, { func = "GetClipSources",
        item_ids = { normal.id, inclusive.id, retimed.id, compound.id, mixed.id } })
    local c = r.clips
    equal(c[1].needs_render, false, "normal")
    equal(c[1].reason, nil, "normal reason")
    equal(c[1].file_path, "C:/media/clip.mp4", "path")
    equal(c[1].source_start, 120, "source_start")
    equal(c[1].source_end, 360, "source_end")
    equal(c[1].source_fps, "24", "source_fps")
    equal(c[1].track, 1, "track")
    equal(c[2].source_end, 360, "inclusive end is made half-open")
    equal(c[2].needs_render, false, "inclusive")
    equal(c[3].needs_render, true, "retimed")
    equal(c[3].reason, "retimed clip", "retimed reason")
    equal(c[4].needs_render, true, "compound")
    assert(c[4].reason:match("compound"), c[4].reason)
    equal(c[5].needs_render, false, "48 fps source on a 24 fps timeline is not retimed")
end)

test("ImportResults places above, PNG dict form, matte disabled", function()
    local w = world("import")
    local tl = w.timeline
    tl:add(); tl:add()
    local source = tl:put(1, clip(86400, 86640))
    tl:put(2, clip(86500, 86520)) -- track 2 is occupied over the range
    local r = call(w, { func = "ImportResults", bin = "auto-nobg", placement = "track_above", results = {
        { item_id = source.id, kind = "matte", path = "C:/out/clip_matte.mov" },
        { item_id = source.id, kind = "prores4444", path = "C:/out/clip_nobg.mov" },
        { item_id = source.id, kind = "png_seq", path = "C:/out/clip_%06d.png", start_index = 0, end_index = 239 },
    } })
    local matte, mov, seq = r.placed[1], r.placed[2], r.placed[3]
    equal(matte.ok, true, "matte ok " .. tostring(matte.error))
    equal(mov.ok, true, "mov ok " .. tostring(mov.error))
    equal(seq.ok, true, "seq ok " .. tostring(seq.error))
    equal(mov.track, 3, "first free track above")
    equal(seq.track, 4, "next free track")
    equal(matte.track, 5, "matte track")
    equal(tl.tracks[5].enabled, false, "matte disabled")
    equal(tl.tracks[5].name, "auto-nobg matte", "matte name")
    equal(tl.tracks[3].enabled, true, "cutout enabled")
    equal(tl.tracks[3].name, "auto-nobg cutout", "added cutout track name")
    equal(tl.tracks[4].name, "auto-nobg cutout", "added sequence track name")
    local a = w.pool.appends[1]
    equal(a.startFrame, 0, "startFrame")
    equal(a.endFrame, 239, "endFrame")
    equal(a.recordFrame, 86400, "recordFrame")
    equal(w.pool.imports[1].folder, "auto-nobg", "bin")
    local dict = w.pool.imports[2].source
    equal(dict.FilePath, "C:/out/clip_%06d.png", "FilePath")
    equal(dict.StartIndex, 0, "StartIndex")
    equal(dict.EndIndex, 239, "EndIndex")
    equal(w.pool:GetCurrentFolder():GetName(), "Master", "folder restored")

    -- A later cutout at another time must avoid the disabled matte track.
    local other = tl:put(1, clip(86700, 86800))
    local again = call(w, { func = "ImportResults", results = {
        { item_id = other.id, kind = "prores4444", path = "C:/out/b.mov" },
        { item_id = other.id, kind = "matte", path = "C:/out/b_matte.mov" },
    } })
    equal(again.placed[1].track, 2, "cutout reuses a free enabled track")
    equal(tl.tracks[2].name, "Video 2", "a reused track keeps its name")
    equal(again.placed[2].track, 5, "matte reuses the matte track")
    equal(tl.tracks[5].enabled, false, "still disabled")
end)

test("ImportResults corrects an exclusive endFrame", function()
    local w = world("exclusive")
    w.timeline:add()
    w.pool.exclusive_end = true
    local source = w.timeline:put(1, clip(86400, 86640))
    local r = call(w, { func = "ImportResults",
        results = { { item_id = source.id, kind = "prores4444", path = "C:/out/a.mov" } } })
    equal(r.placed[1].ok, true, "ok")
    local items = w.timeline.tracks[2].items
    equal(#items, 1, "one clip")
    equal(items[1]:GetEnd(), 86640, "full length")
end)

test("ImportResults detects a dead append and a failed import", function()
    local w = world("dead")
    w.timeline:add()
    local source = w.timeline:put(1, clip(86400, 86640))
    w.pool.blocked = true
    local r = call(w, { func = "ImportResults", results = {
        { item_id = source.id, kind = "prores4444", path = "C:/out/a.mov" },
        { item_id = source.id, kind = "prores4444", path = "C:/out/missing.mov" },
    } })
    equal(r.placed[1].ok, false, "dead append")
    equal(r.placed[1].error, "Resolve did not place the clip", "error")
    equal(r.placed[2].ok, false, "failed import")
    assert(r.placed[2].error:match("could not import"), r.placed[2].error)
    equal(w.timeline:GetTrackCount(), 1, "the added track is removed")
end)

test("a failed matte disables the reused matte track again", function()
    local w = world("mattefail")
    local tl = w.timeline
    tl:add(); tl:add("auto-nobg matte")
    tl.tracks[2].enabled = false
    local source = tl:put(1, clip(86400, 86640))
    w.pool.blocked = true
    local r = call(w, { func = "ImportResults",
        results = { { item_id = source.id, kind = "matte", path = "C:/out/a_matte.mov" } } })
    equal(r.placed[1].ok, false, "dead append")
    equal(tl:GetTrackCount(), 2, "the matte track stays")
    equal(tl.tracks[2].enabled, false, "matte track disabled")
end)

local function render_world(name)
    local w = world(name)
    local tl = w.timeline
    tl:add(); tl:add(); tl:add()
    local low = tl:put(1, clip(86400, 86640))
    local high = tl:put(2, clip(86700, 86800))
    tl.tracks[3].enabled = false
    tl.marks = { video = { ["in"] = 10, out = 500 } }
    return w, low, high
end

local function check_restored(w, label)
    local p = w.project
    equal(p.settings.TargetDir, "C:/user/out", label .. " TargetDir")
    equal(p.settings.CustomName, "mine", label .. " CustomName")
    equal(p.settings.SelectAllFrames, true, label .. " SelectAllFrames")
    equal(p.format.codec, "H264", label .. " codec")
    equal(p.mode, 0, label .. " mode")
    equal(w.page, "edit", label .. " page")
    equal(next(p.presets), nil, label .. " backup preset deleted")
    equal(next(p.jobs), nil, label .. " jobs deleted")
    equal(w.timeline.tracks[1].enabled, true, label .. " track 1")
    equal(w.timeline.tracks[2].enabled, true, label .. " track 2")
    equal(w.timeline.tracks[3].enabled, false, label .. " track 3")
    equal(w.timeline.marks.video["in"], 10, label .. " mark in")
    equal(w.timeline.marks.video.out, 500, label .. " mark out")
end

test("RenderClips renders one track at a time and restores settings", function()
    local w, low, high = render_world("render")
    local seen = {}
    local add = w.project.AddRenderJob
    w.project.AddRenderJob = function(self)
        local id = add(self)
        seen[#seen + 1] = { settings = self.jobs[id].settings, format = self.jobs[id].format }
        return id
    end
    w.project.ticks_per_job = 30
    local r = call(w, { func = "RenderClips", item_ids = { low.id, high.id }, dir = w.mailbox })
    equal(r.started, true, "started")
    equal(#r.job_ids, 2, "job ids")
    equal(seen[1].format.codec, "ProRes422HQ", "codec")
    equal(seen[1].settings.MarkIn, 86400, "MarkIn")
    equal(seen[1].settings.MarkOut, 86639, "MarkOut")
    equal(seen[2].settings.MarkIn, 86700, "second MarkIn")
    equal(seen[1].settings.ExportAudio, false, "no audio")
    local busy = call(w, { func = "RenderClips", item_ids = { low.id }, dir = w.mailbox })
    equal(busy.message, "a render is already running", "busy")
    local p = call(w, { func = "GetRenderProgress" })
    equal(p.active, true, "active")
    equal(p.done, false, "not done")
    equal(p.status, "Rendering", "status")
    equal(p.progress, 25, "progress")
    -- The loop advances the batch on its own, without polls.
    step(w, 1000)
    local done = call(w, { func = "GetRenderProgress" })
    equal(done.done, true, "done")
    equal(done.status, "Completed", "status")
    equal(done.progress, 100, "progress")
    equal(done.renders[1].ok, true, "render 1 " .. tostring(done.renders[1].error))
    equal(done.renders[1].path, w.mailbox .. "/" .. low.id .. ".mov", "path")
    equal(done.renders[2].ok, true, "render 2")
    equal(w.project.started[1].enabled, "1", "only track 1 for the first job")
    equal(w.project.started[2].enabled, "2", "only track 2 for the second job")
    check_restored(w, "after render")
end)

test("a failed render job is reported and settings restored", function()
    local w, low = render_world("renderfail")
    w.project.fail_jobs[low.id] = true
    call(w, { func = "RenderClips", item_ids = { low.id }, dir = w.mailbox })
    step(w, 100)
    local r = call(w, { func = "GetRenderProgress" })
    equal(r.status, "Failed", "status")
    equal(r.renders[1].ok, false, "ok")
    equal(r.renders[1].error, "disk full", "error")
    check_restored(w, "after failure")
end)

test("CancelRender and Exit restore settings", function()
    local w, low, high = render_world("cancel")
    w.project.ticks_per_job = 10000
    call(w, { func = "RenderClips", item_ids = { low.id, high.id }, dir = w.mailbox })
    equal(call(w, { func = "CancelRender" }).cancelled, true, "cancelled")
    local r = call(w, { func = "GetRenderProgress" })
    equal(r.status, "Cancelled", "status")
    equal(r.renders[2].ok, false, "pending job cancelled")
    check_restored(w, "after cancel")
    call(w, { func = "RenderClips", item_ids = { low.id }, dir = w.mailbox })
    call(w, { func = "Exit" })
    step(w, 5)
    equal(coroutine.status(w.loops[1]), "dead", "loop ended")
    equal(w.prefs["Global.AutoNobgBridge.Owner"], "", "owner cleared")
    check_restored(w, "after exit")
end)

test("stale requests are ignored", function()
    local w = world("stale")
    write_request(w, fresh_id(600), json.encode({ func = "Exit" }))
    step(w, 20)
    assert(not file_exists(w.mailbox .. "/ack.txt"), "stale request was acked")
    assert(not file_exists(w.mailbox .. "/response.txt"), "stale request was answered")
    assert(not file_exists(w.mailbox .. "/request.lua"), "stale request left behind")
    equal(call(w, { func = "Ping" }).ok, true, "still serving")
end)

test("requests in both of the app's shapes are served", function()
    local w = world("shapes")
    local ping = json.encode({ func = "Ping" })
    for _, build in ipairs({
        function(id) return one_piece(id, ping, "=") end,
        function(id) return one_piece(id, '{"func":"Ping","x":"a]=]b"}', "==") end,
        function(id) return many_pieces(id, ping, "===", 3) end,
        -- ReadLine may or may not keep line ends.
        function(id) return (many_pieces(id, ping, "=", 4):gsub("\n", "")) end,
        function(id) return (many_pieces(id, ping, "=", 4):gsub("\n", "\r\n")) end,
    }) do
        local id = fresh_id()
        write_file(w, build(id))
        equal(await(w, id).ok, true, "ok")
    end
end)

test("anything but the request template is rejected and deleted", function()
    local w = world("reject")
    local body = '{"func":"Exit"}'
    local id = fresh_id()
    local good = many_pieces(id, body, "=", 6)
    local single = one_piece(id, body, "=")
    local bad = {
        ["code after the table"] = good .. "pwned = true\n",
        ["code after one piece"] = single .. "pwned = true\n",
        ["code on the same line"] = single:gsub(" }\n", " }, (function() pwned = true end)()\n"),
        ["statement before return"] = "pwned = true\n" .. good,
        ["call as the id"] = 'return { id = (function() pwned = true return "1" end)(), body = [=[x]=] }\n',
        ["call as a piece"] = good:gsub("}%) }", "tostring(1),\n}) }"),
        ["extra field"] = single:gsub(" }\n", ", x = os.exit() }\n"),
        ["concatenated piece"] = single:gsub(" }\n", " .. os.date() }\n"),
        ["level differs between pieces"] = good:gsub("%[=%[", "[==[", 1):gsub("%]=%]", "]==]", 1),
        ["close of a different level"] = single:gsub("%]=%]", "]==]"),
        ["level zero"] = one_piece(id, body, ""),
        ["empty table"] = 'return { id = "' .. id .. '", body = table.concat({\n}) }\n',
        ["truncated"] = good:sub(1, -5),
        ["no digits in the id"] = one_piece("", body, "="),
        ["letters in the id"] = one_piece(id .. "a", body, "="),
        ["41 digit id"] = one_piece(id .. string.rep("1", 41 - #id), body, "="),
        ["huge id"] = one_piece(string.rep("9", 100000), body, "="),
    }
    for label, text in pairs(bad) do
        w.log = {}
        write_file(w, text)
        step(w, 5)
        assert(not file_exists(w.mailbox .. "/request.lua"), label .. ": request left behind")
        assert(not file_exists(w.mailbox .. "/ack.txt"), label .. ": acked")
        equal(w.env.pwned, nil, label .. ": ran code")
        equal(#w.log, 1, label .. ": log lines")
        assert(w.log[1]:find("Rejected request", 1, true), label .. ": " .. w.log[1])
    end
    equal(call(w, { func = "Ping" }).ok, true, "still serving")
end)

test("ids of up to 40 digits are accepted and age by their leading milliseconds", function()
    local w = world("ids")
    local id = fresh_id()
    id = id .. string.rep("7", 40 - #id)
    write_request(w, id, json.encode({ func = "Ping" }))
    equal(await(w, id).ok, true, "40 digits")
    os.remove(w.mailbox .. "/ack.txt")
    write_request(w, fresh_id(600) .. "43210", json.encode({ func = "Exit" }))
    step(w, 20)
    assert(not file_exists(w.mailbox .. "/ack.txt"), "a long stale id was acked")
    equal(call(w, { func = "Ping" }).ok, true, "still serving")
end)

test("without os.remove a claimed request is emptied and stays quiet", function()
    local w = world("noremove")
    w.env.os.remove = nil
    w.log = {}
    write_file(w, "junk")
    step(w, 20)
    equal(#w.log, 1, "one rejection")
    assert(not read_file(w.mailbox .. "/request.lua"):find("%S"), "request not emptied")
end)

test("large request and response round trip", function()
    local w = world("large")
    w.timeline:add()
    local ids = {}
    for i = 1, 2000 do
        local start = 86400 + (i - 1) * 10
        ids[i] = w.timeline:put(1, clip(start, start + 10,
            { id = string.format("item-%040d", i), name = "clip ]==] \195\169 " .. i })).id
    end
    local response, raw = call(w, { func = "GetClipSources", item_ids = ids })
    assert(#raw > 65536, "response is only " .. #raw .. " bytes")
    equal(#response.clips, 2000, "clips")
    equal(response.clips[2000].name, "clip ]==] \195\169 2000", "non-ASCII survives")
end)

test("a second launch takes over", function()
    local w = world("takeover")
    local first = w.loops[1]
    local second = launch(w)
    step(w, 200)
    equal(coroutine.status(first), "dead", "first loop")
    equal(coroutine.status(second), "suspended", "second loop")
    equal(call(w, { func = "Ping" }).ok, true, "second serves")
end)

test("the committed bundle carries the current modules", function()
    for _, name in ipairs({ "base64", "bootstrap", "core", "json", "version" }) do
        local source = read_file(ROOT .. "/modules/" .. name .. ".lua"):gsub("\r\n", "\n")
        assert(bundle:gsub("\r\n", "\n"):find(source, 1, true), name .. " is stale in the bundle")
    end
end)

local failed = 0
for _, t in ipairs(tests) do
    local ok, err = xpcall(t.fn, debug.traceback)
    print((ok and "ok   " or "FAIL ") .. t.name)
    if not ok then
        failed = failed + 1
        print(err)
    end
end

-- Remove the temp mailboxes.
if package.config:sub(1, 1) == "\\" then
    os.execute('for /d %d in ("' .. TMP:gsub("/", "\\") .. "\\autonobg-test-" .. run_id .. '-*") do @rmdir /s /q "%d"')
else
    os.execute("rm -rf '" .. TMP .. "/autonobg-test-" .. run_id .. "-'*")
end

print(string.format("%d passed, %d failed", #tests - failed, failed))
os.exit(failed == 0 and 0 or 1)
