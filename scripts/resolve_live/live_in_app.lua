-- Free edition path: the same setup, verify and teardown, run inside Resolve.
-- Nothing is installed. In Workspace > Console, with the Lua tab selected:
--   fu:SetData("AutoNobgLive", "setup"); fu:RunScript([[<repo>\scripts\resolve_live\live_in_app.lua]])
-- and the same with "verify" or "teardown". Run make_media.py first.
-- The sandbox has no io, require or dofile, so this file is self-contained.
---@diagnostic disable: undefined-global

local PREFIX = "autonobg-live-test-"
local TIMELINE, BIN, MATTE = "autonobg-live", "auto-nobg", "auto-nobg matte"
local FPS, FRAMES, B_OFFSET = 24, 72, 96

local fu = fu or fusion or resolve:Fusion()
local resolve = resolve or Resolve()
local manager = resolve:GetProjectManager()
local work = os.getenv("LOCALAPPDATA"):gsub("\\", "/") .. "/com.autonobg/resolve-live-test"
local state_file = work .. "/state.json"

local function fail(message)
    error("[autonobg-live] " .. message, 0)
end

local function read(path)
    local file = fu:OpenFile(path, 1)
    if not file then
        return ""
    end
    local parts, line = {}, file:ReadLine()
    while type(line) == "string" do
        parts[#parts + 1] = line
        line = file:ReadLine()
    end
    file:Close()
    return table.concat(parts)
end

local function write(path, text)
    local file = fu:OpenFile(path, 2)
    if not file then
        fail("cannot write " .. path .. " (run make_media.py first, it creates the folder)")
    end
    file:WriteLine(text)
    file:Close()
end

local function quote(text)
    return '"' .. tostring(text):gsub("\\", "\\\\"):gsub('"', '\\"'):gsub("%c", " ") .. '"'
end

local function load_state()
    local text = read(state_file)
    local state = {
        project = text:match('"project":%s*"([^"]*)"'),
        items = {},
    }
    for label, first, last, stem in text:gmatch(
        '"label":%s*"(%a+)",%s*"item_id":%s*"[^"]+",%s*"start":%s*(%d+),%s*"end":%s*(%d+),%s*"stem":%s*"([^"]+)"') do
        state.items[#state.items + 1] = { label = label, start = tonumber(first), stop = tonumber(last), stem = stem }
    end
    return state
end

local function listed(name)
    for _, other in ipairs(manager:GetProjectListInCurrentFolder() or {}) do
        if other == name then
            return true
        end
    end
    return false
end

local function import_one(pool, path)
    local imported = pool:ImportMedia({ path })
    return imported and imported[1] or fail("could not import " .. path .. " (run make_media.py first)")
end

local function append(pool, media, record_frame, frames)
    local items = pool:AppendToTimeline({ { mediaPoolItem = media, startFrame = 0, endFrame = frames - 1,
        recordFrame = record_frame, trackIndex = 1, mediaType = 1 } })
    local item = items and items[1]
    if not item or not item:GetStart() then
        fail("Resolve did not place a clip at frame " .. record_frame)
    end
    return item
end

local function setup()
    local current = manager:GetCurrentProject()
    local name = current and current:GetName()
    local state = load_state()
    if name and name == state.project and #state.items == 2 then
        print("[autonobg-live] already set up: " .. name)
        return
    end
    if name and name ~= "Untitled Project" and name:sub(1, #PREFIX) ~= PREFIX then
        fail("'" .. name .. "' is open. Save it, create a new untitled project, then run setup again.")
    end
    manager:GotoRootFolder()
    if state.project and listed(state.project) then
        fail(state.project .. " already exists. Run teardown first.")
    end
    name = PREFIX .. os.date("%Y%m%d-%H%M%S")
    local project = manager:CreateProject(name) or fail("could not create " .. name)
    -- Recorded before anything else can fail, so teardown can find the project.
    write(state_file, '{"project": ' .. quote(name) .. '}')
    project:SetSetting("timelineFrameRate", tostring(FPS))
    project:SetSetting("timelineResolutionWidth", "1920")
    project:SetSetting("timelineResolutionHeight", "1080")
    local pool = project:GetMediaPool()
    local media_a = import_one(pool, work .. "/clip_a.mp4")
    local media_b = import_one(pool, work .. "/clip_b.mp4")
    local timeline = pool:CreateEmptyTimeline(TIMELINE) or fail("could not create the timeline")
    project:SetCurrentTimeline(timeline)
    local start = timeline:GetStartFrame()
    local a = append(pool, media_a, start, FRAMES)
    local b = append(pool, media_b, start + B_OFFSET, FRAMES)
    local retime = "SetSpeed 50%"
    if type(b.SetSpeed) ~= "function" or not b:SetSpeed({ Percentage = 50, RippleTimeline = false })
        or math.abs(((b:GetSpeed() or {}).Percentage or 0) - 50) > 0.01 then
        retime = "ffmpeg-slowed file (SetSpeed unavailable, clip B is not retimed inside Resolve)"
        timeline:DeleteClips({ b }, false)
        b = append(pool, import_one(pool, work .. "/clip_half.mp4"), start + B_OFFSET, 2 * FRAMES)
    end
    local rows = {}
    for label, item in pairs({ a = a, b = b }) do
        rows[label == "a" and 1 or 2] = '{"label": ' .. quote(label) .. ', "item_id": ' .. quote(item:GetUniqueId())
            .. ', "start": ' .. math.floor(item:GetStart()) .. ', "end": ' .. math.floor(item:GetEnd())
            .. ', "stem": ' .. quote((item:GetName():gsub("%.%w+$", ""))) .. '}'
    end
    write(state_file, '{"project": ' .. quote(name)
        .. ', "timeline": ' .. quote(TIMELINE) .. ', "clip_b_retime": ' .. quote(retime)
        .. ', "items": [' .. table.concat(rows, ", ") .. ']}')
    manager:SaveProject()
    resolve:OpenPage("edit")
    for _, row in ipairs(rows) do
        print("[autonobg-live] " .. row)
    end
    print("[autonobg-live] created " .. name .. " (clip B: " .. retime .. ")")
end

local function verify()
    local state = load_state()
    local project = manager:GetCurrentProject()
    if not state.project or not project or project:GetName() ~= state.project then
        fail("open the test project first: " .. tostring(state.project))
    end
    local timeline = project:GetCurrentTimeline()
    local checks, failed = {}, 0
    local function expect(name, passed, detail)
        failed = failed + (passed and 0 or 1)
        print("[autonobg-live] " .. (passed and "PASS " or "FAIL ") .. name)
        checks[#checks + 1] = '{"name": ' .. quote(name) .. ', "status": "' .. (passed and "pass" or "fail")
            .. '", "detail": ' .. quote(detail or "") .. '}'
    end
    local clips = {}
    for _, folder in ipairs(project:GetMediaPool():GetRootFolder():GetSubFolderList() or {}) do
        if folder:GetName() == BIN then
            for _, clip in ipairs(folder:GetClipList() or {}) do
                clips[#clips + 1] = clip:GetName()
            end
        end
    end
    for _, source in ipairs(state.items) do
        local stem, imported = source.stem, false
        for _, clip in ipairs(clips) do
            imported = imported or (clip:sub(1, #stem) == stem and clip:find("_nobg%.mov$") ~= nil)
        end
        expect(source.label .. ": media pool has the _nobg.mov", imported, table.concat(clips, ", "))
        local cutout, matte, seen = false, false, {}
        for track = 2, timeline:GetTrackCount("video") do
            local is_matte = timeline:GetTrackName("video", track) == MATTE
            for _, item in ipairs(timeline:GetItemListInTrack("video", track) or {}) do
                if item:GetStart() == source.start then
                    seen[#seen + 1] = track .. ":" .. item:GetName()
                    matte = matte or (is_matte and not timeline:GetIsTrackEnabled("video", track))
                    cutout = cutout or (not is_matte and item:GetName():find("_nobg", 1, true) ~= nil
                        and item:GetEnd() == source.stop)
                end
            end
        end
        expect(source.label .. ": cutout above with the source's record range", cutout, table.concat(seen, ", "))
        expect(source.label .. ": matte on a disabled track", matte, table.concat(seen, ", "))
    end
    write(work .. "/report_in_app.json", '{"ok": ' .. tostring(failed == 0 and #checks > 0)
        .. ', "project": ' .. quote(state.project) .. ', "checks": [' .. table.concat(checks, ", ") .. ']}')
    print("[autonobg-live] " .. failed .. " failed, report in " .. work .. "/report_in_app.json")
end

local function teardown()
    local name = load_state().project
    if not name or name:sub(1, #PREFIX) ~= PREFIX then
        fail("no test project recorded, nothing deleted")
    end
    local current = manager:GetCurrentProject()
    if current and current:GetName() == name and not manager:CloseProject(current) then
        fail("could not close " .. name)
    end
    manager:GotoRootFolder()
    if listed(name) and not manager:DeleteProject(name) then
        fail("could not delete " .. name)
    end
    write(state_file, "{}")
    print("[autonobg-live] deleted " .. name)
end

local actions = { setup = setup, verify = verify, teardown = teardown }
local action = fu:GetData("AutoNobgLive") or "setup"
;(actions[action] or fail("unknown action " .. tostring(action)))()
