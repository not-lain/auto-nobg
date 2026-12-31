-- A mock Resolve object model and its script sandbox, shared by
-- mock_resolve_test.lua and tests/e2e/mock_resolve.lua.

local M = {}

function M.file_exists(path)
    local f = io.open(path, "rb")
    if f then
        f:close()
        return true
    end
    return false
end

local next_id = 0
local function new_id(prefix)
    next_id = next_id + 1
    return prefix .. "-" .. next_id
end

function M.media_item(props)
    local m = { props = props }
    function m:GetClipProperty(key) return self.props[key] end
    return m
end

function M.timeline_item(spec)
    local it = spec
    it.id = it.id or new_id("item")
    function it:GetUniqueId() return self.id end
    function it:GetName() return self.name end
    function it:GetStart() return self.start end
    function it:GetEnd() return self.stop end
    function it:GetDuration() return self.stop - self.start end
    function it:GetLeftOffset() return self.source_start or 0 end
    function it:GetSourceStartFrame() return self.source_start end
    function it:GetSourceEndFrame() return self.source_end end
    function it:GetMediaPoolItem() return self.media end
    function it:GetFusionCompCount() return self.comps or 0 end
    return it
end

local function dead_item()
    return setmetatable({}, { __index = function() return function() return nil end end })
end

function M.new_timeline()
    local tl = { tracks = {}, marks = {}, current = nil,
        settings = { timelineFrameRate = "24", timelineResolutionWidth = "1920",
            timelineResolutionHeight = "1080" } }
    function tl:add(name)
        self.tracks[#self.tracks + 1] = { name = name or ("Video " .. (#self.tracks + 1)),
            enabled = true, locked = false, items = {} }
        return #self.tracks
    end
    function tl:put(track, spec)
        local item = M.timeline_item(spec)
        table.insert(self.tracks[track].items, item)
        return item
    end
    function tl:GetName() return "Edit 1" end
    function tl:GetUniqueId() return "timeline-1" end
    function tl:GetStartFrame() return 86400 end
    function tl:GetEndFrame() return 87600 end
    function tl:GetSetting(key) return self.settings[key] end
    function tl:GetTrackCount() return #self.tracks end
    function tl:GetTrackName(_, i) return self.tracks[i].name end
    function tl:SetTrackName(_, i, name) self.tracks[i].name = name return true end
    function tl:GetIsTrackEnabled(_, i) return self.tracks[i].enabled end
    function tl:SetTrackEnable(_, i, on) self.tracks[i].enabled = on return true end
    function tl:GetIsTrackLocked(_, i) return self.tracks[i].locked end
    function tl:AddTrack() self:add() return true end
    function tl:DeleteTrack(_, i) table.remove(self.tracks, i) return true end
    function tl:GetItemListInTrack(_, i) return self.tracks[i].items end
    function tl:DeleteClips(items)
        for _, victim in ipairs(items) do
            for _, track in ipairs(self.tracks) do
                for i = #track.items, 1, -1 do
                    if track.items[i] == victim then table.remove(track.items, i) end
                end
            end
        end
        return true
    end
    function tl:GetCurrentVideoItem() return self.current end
    function tl:GetMarkInOut() return self.marks end
    function tl:SetMarkInOut(i, o, kind) self.marks[kind] = { ["in"] = i, out = o } return true end
    function tl:ClearMarkInOut(kind) self.marks[kind] = nil return true end
    return tl
end

function M.new_media_pool(tl)
    local mp = { imports = {}, appends = {}, exclusive_end = false, blocked = false }
    local function folder(name)
        local f = { name = name, subs = {}, clips = {} }
        function f:GetName() return self.name end
        function f:GetSubFolderList() return self.subs end
        function f:GetClipList() return self.clips end
        return f
    end
    local root = folder("Master")
    local current = root
    function mp:GetRootFolder() return root end
    function mp:AddSubFolder(parent, name)
        local f = folder(name)
        table.insert(parent.subs, f)
        return f
    end
    function mp:GetCurrentFolder() return current end
    function mp:SetCurrentFolder(f) current = f return true end
    -- Whether Resolve could read the source. Replaceable.
    function mp:accepts(source)
        local path = type(source) == "table" and source.FilePath or source
        return not path:find("missing", 1, true)
    end
    function mp:ImportMedia(list)
        local source = list[1]
        self.imports[#self.imports + 1] = { source = source, folder = current.name }
        local path = type(source) == "table" and source.FilePath or source
        if not self:accepts(source) then return {} end
        local m = M.media_item({ ["File Path"] = path, FPS = 24 })
        table.insert(current.clips, m)
        return { m }
    end
    function mp:AppendToTimeline(infos)
        local info = infos[1]
        self.appends[#self.appends + 1] = info
        for _, key in ipairs({ "startFrame", "endFrame", "recordFrame", "trackIndex" }) do
            assert(info[key] == math.floor(info[key]), key .. " is not an integer")
        end
        local track = tl.tracks[info.trackIndex]
        if self.blocked or not track then return { dead_item() } end
        local length = info.endFrame - info.startFrame + (self.exclusive_end and 0 or 1)
        local item = M.timeline_item({ name = "appended", start = info.recordFrame,
            stop = info.recordFrame + length, media = info.mediaPoolItem })
        table.insert(track.items, item)
        return { item }
    end
    return mp
end

function M.new_project(tl, mp)
    local p = {
        settings = { TargetDir = "C:/user/out", CustomName = "mine", SelectAllFrames = true },
        format = { format = "mp4", codec = "H264" },
        mode = 0,
        presets = {},
        jobs = {},
        started = {},
        rendering = nil,
        ticks_per_job = 2,
        fail_jobs = {},
    }
    local function copy(t)
        local out = {}
        for k, v in pairs(t) do out[k] = v end
        return out
    end
    function p:GetName() return "Demo" end
    function p:GetCurrentTimeline() return tl end
    function p:SetCurrentTimeline() return true end
    function p:GetMediaPool() return mp end
    function p:SaveAsNewRenderPreset(name)
        self.presets[name] = { settings = copy(self.settings), format = copy(self.format), mode = self.mode }
        return true
    end
    function p:LoadRenderPreset(name)
        local preset = self.presets[name]
        if not preset then return false end
        self.settings, self.format, self.mode = copy(preset.settings), copy(preset.format), preset.mode
        return true
    end
    function p:DeleteRenderPreset(name) self.presets[name] = nil return true end
    function p:GetCurrentRenderFormatAndCodec() return copy(self.format) end
    function p:SetCurrentRenderFormatAndCodec(f, c) self.format = { format = f, codec = c } return true end
    function p:GetCurrentRenderMode() return self.mode end
    function p:SetCurrentRenderMode(m) self.mode = m return true end
    function p:GetRenderCodecs() return { ["Apple ProRes 422 HQ"] = "ProRes422HQ" } end
    function p:SetRenderSettings(s)
        for k, v in pairs(s) do self.settings[k] = v end
        return true
    end
    function p:AddRenderJob()
        local job = { id = new_id("job"), settings = copy(self.settings), format = copy(self.format),
            percent = 0, error = nil }
        self.jobs[job.id] = job
        return job.id
    end
    function p:DeleteRenderJob(id) self.jobs[id] = nil return true end
    function p:StartRendering(id)
        local enabled = {}
        for i, track in ipairs(tl.tracks) do
            if track.enabled then enabled[#enabled + 1] = i end
        end
        self.started[#self.started + 1] = { id = id, enabled = table.concat(enabled, ",") }
        self.rendering = { job = self.jobs[id], left = self.ticks_per_job }
        return true
    end
    -- What finishing a job does. Replaceable.
    function p:render(job)
        if self.fail_jobs[job.settings.CustomName] then
            job.error = "disk full"
            return
        end
        job.percent = 100
        local f = assert(io.open(job.settings.TargetDir .. "/" .. job.settings.CustomName .. ".mov", "wb"))
        f:write("mov")
        f:close()
    end
    function p:IsRenderingInProgress()
        local r = self.rendering
        if not r then return false end
        if r.left > 0 then
            r.left = r.left - 1
            r.job.percent = 50
            return true
        end
        self:render(r.job)
        self.rendering = nil
        return false
    end
    function p:GetRenderJobStatus(id)
        local job = self.jobs[id]
        return { JobStatus = "Terminado", CompletionPercentage = job.percent, Error = job.error }
    end
    function p:StopRendering() self.rendering = nil end
    return p
end

-- A Resolve instance and the sandboxed environment its script runs in. The
-- script's output goes to w.log and bmd.wait yields, unless host overrides them.
function M.new_world(host)
    host = host or {}
    local w = { prefs = {}, flushed = nil, loops = {}, log = {} }
    w.timeline = M.new_timeline()
    w.pool = M.new_media_pool(w.timeline)
    w.project = M.new_project(w.timeline, w.pool)
    w.page = "edit"

    local resolve = {}
    function resolve:GetProjectManager()
        return { GetCurrentProject = function() return w.project end }
    end
    function resolve:GetCurrentPage() return w.page end
    function resolve:OpenPage(page) w.page = page return true end
    function resolve:GetVersionString() return "21.1.2" end
    function resolve:GetProductName() return "DaVinci Resolve" end

    -- No SavePrefs, like Resolve 21.1.2.
    local fu = {}
    function fu:SetPrefs(key, value) w.prefs[key] = value end
    function fu:GetPrefs(key) return w.prefs[key] end
    function fu:SetData(key, value)
        w.flushed = { key = key, value = value, request = w.prefs["Global.AutoNobgBridge.LaunchRequest"] }
    end
    function fu:OpenFile(path, mode)
        local f = io.open(path, mode == 2 and "wb" or "rb")
        if not f then return nil end
        local data = mode ~= 2 and f:read("*a") or nil
        local at = 1
        local file = {}
        function file:ReadLine()
            if at > #data then return nil end
            local newline = data:find("\n", at, true) or #data
            local stop = math.min(newline, at + 65534)
            local line = data:sub(at, stop)
            at = stop + 1
            return line
        end
        function file:WriteLine(text) f:write(text, "\n") end
        function file:Close() f:close() end
        return file
    end

    local env = {
        string = string, table = table, math = math, jit = jit,
        tostring = tostring, tonumber = tonumber, type = type, pairs = pairs, ipairs = ipairs,
        pcall = pcall, error = error, assert = assert, select = select, unpack = unpack,
        getmetatable = getmetatable, setmetatable = setmetatable, rawget = rawget,
        os = { time = os.time, date = os.date, getenv = os.getenv, remove = os.remove },
        print = host.print or function(line) w.log[#w.log + 1] = line end,
        resolve = resolve, fusion = fu,
        bmd = {
            wait = host.wait or function() coroutine.yield() end,
            fileexists = M.file_exists,
        },
    }
    env._G = env
    env.load = function(text, name)
        local chunk, err = load(text, name)
        if chunk then setfenv(chunk, env) end
        return chunk, err
    end
    w.env = env
    return w
end

return M
