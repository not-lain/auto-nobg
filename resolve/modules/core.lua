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
