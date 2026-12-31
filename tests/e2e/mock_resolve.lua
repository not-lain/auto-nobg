-- Drives the shared mock Resolve (resolve/tests/mock_resolve.lua) for the installed AutoNobg.lua: one timeline, one selected clip.
--   luajit mock_resolve.lua <script> <work_dir> <clip> <source_start> <source_end> <record_length>
-- record_length different from the source length makes the clip retimed, which
-- forces the render fallback. Writes what happened to <work_dir>/report.lua.txt
-- and exits when <work_dir>/stop appears.

local ffi = require("ffi")
local script, work, clip = arg[1], arg[2], arg[3]
local source_start, source_end = tonumber(arg[4]), tonumber(arg[5])
local record_length = tonumber(arg[6])
local RECORD_START = 86400
local DEADLINE = os.time() + 1800
local mock = dofile((arg[0]:match("^(.*)[/\\]") or ".") .. "/../../resolve/tests/mock_resolve.lua")
local exists = mock.file_exists

local sleep
if ffi.os == "Windows" then
    ffi.cdef("void Sleep(unsigned long ms);")
    sleep = function(s) ffi.C.Sleep(s * 1000) end
else
    ffi.cdef("int usleep(unsigned int us);")
    sleep = function(s) ffi.C.usleep(s * 1000000) end
end

local function record(kind, fields)
    local f = assert(io.open(work .. "/report.lua.txt", "ab"))
    f:write(kind)
    for _, pair in ipairs(fields) do f:write("\t", pair[1], "=", tostring(pair[2])) end
    f:write("\n")
    f:close()
end

local w = mock.new_world({
    print = function(...) print(...) io.stdout:flush() end,
    wait = function(seconds)
        if exists(work .. "/stop") or os.time() > DEADLINE then os.exit(0) end
        sleep(seconds)
    end,
})
local timeline, pool, project = w.timeline, w.pool, w.project
timeline.settings.timelineResolutionWidth = "320"
timeline.settings.timelineResolutionHeight = "240"
timeline:add()
timeline.current = timeline:put(1, { id = "item-1", name = "shot.mp4", start = RECORD_START,
    stop = RECORD_START + record_length, source_start = source_start, source_end = source_end,
    media = mock.media_item({ ["File Path"] = clip, FPS = 24 }) })

-- Like Resolve, refuse what is not on disk. A sequence is checked frame by frame.
function pool:accepts(source)
    if type(source) ~= "table" then return exists(source) end
    for i = source.StartIndex, source.EndIndex do
        if not exists(string.format(source.FilePath, i)) then return false end
    end
    return true
end

local import = pool.ImportMedia
function pool:ImportMedia(list)
    local imported = import(self, list)
    local source = list[1]
    local dict = type(source) == "table"
    record("import", { { "path", dict and source.FilePath or source }, { "ok", imported[1] ~= nil },
        { "bin", self:GetCurrentFolder():GetName() },
        { "start_index", dict and source.StartIndex or "" },
        { "end_index", dict and source.EndIndex or "" } })
    return imported
end

local append = pool.AppendToTimeline
function pool:AppendToTimeline(infos)
    local info = infos[1]
    record("append", { { "path", info.mediaPoolItem:GetClipProperty("File Path") },
        { "start", info.startFrame }, { "end", info.endFrame },
        { "record", info.recordFrame }, { "track", info.trackIndex } })
    return append(self, infos)
end

project.ticks_per_job = 0
function project:render(job)
    local s = job.settings
    local out = s.TargetDir .. "/" .. s.CustomName .. ".mov"
    -- The render covers the record range: cut it from the clip starting at source_start.
    local command = string.format(
        'ffmpeg -hide_banner -loglevel error -y -i "%s" -vf "trim=start_frame=%d:end_frame=%d,setpts=PTS-STARTPTS" -r 24 -an -c:v prores_ks -profile:v 3 "%s"',
        clip, source_start, source_start + (s.MarkOut - s.MarkIn + 1), out)
    local status = os.execute(command)
    if status == 0 or status == true then
        job.percent = 100
        record("render", { { "path", out }, { "frames", s.MarkOut - s.MarkIn + 1 } })
    else
        job.error = "mock render failed"
    end
end

local chunk = assert(loadfile(script))
setfenv(chunk, w.env)
chunk()
