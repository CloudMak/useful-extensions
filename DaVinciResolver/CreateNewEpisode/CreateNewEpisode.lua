-- CreateNewEpisode - DaVinci Resolve script (Workspace > Scripts > CreateNewEpisode). Free Resolve.
-- Run it in a Source project with the cut clips selected (SourceFragments track).
-- 1. Sends the selected clips (source file, start/end in the original) to PipelineService (CNEP_REQ).
-- 2. The service window asks for the episode name, title/description/tags and FragmentDisclamer, creates the episode
--    folder with Cutlist.xml and answers with the Cutlist rows.
-- 3. This script exports Template to .drp, imports it as the episode project into Channel_<name>/Episodes, opens it,
--    lays the clips one after another from the timeline start on SourceFragments (video + audio, ClipId in a clip
--    marker) and puts a FragmentDisclamer label (Text+) over every clip on Labels. Then it reports CNEP_DONE.
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local QUEUE = HOME .. SEP .. "Documents" .. SEP .. "DaVinci" .. SEP .. "Queue"
local PREFIX = "CNEP"
local BIN_NAME = "Sources"
local WAIT_LIMIT = 3600

local function clean(s) return (tostring(s or ""):gsub("[\t\r\n]", " ")) end
local function say(text) printerr(PREFIX .. "_MSG\t" .. tostring(text):gsub("[\r\n]+", "\t")) end
local function num(v, d) return tonumber(tostring(v or ""):match("[%d.]+")) or d end

local function encode(s)
  return (tostring(s):gsub("[^%w ._()-]", function(c) return string.format("%%%02X", c:byte()) end))
end

local function decode(s)
  return (s:gsub("%%(%x%x)", function(h) return string.char(tonumber(h, 16)) end))
end

local function markers(ms, prefix)
  local out = {}
  for _, p in ipairs(ms:GetFileList(QUEUE) or {}) do
    if type(p) == "string" then
      local name = p:match("([^\\/]+)$") or ""
      if name:sub(1, #prefix) == prefix then out[#out + 1] = name:sub(#prefix + 1, -5) end
    end
  end
  return out
end

local function has(list, value)
  for _, v in ipairs(list) do if v == value then return true end end
  return false
end

local function wait_answer(ms, id)
  local started, acked = os.time(), false
  while true do
    wait(0.3)
    local res = markers(ms, "res_" .. id .. "_")
    if has(res, "cancel") then return nil end
    if has(res, "end") then return res end
    acked = acked or #markers(ms, "ack_" .. id) > 0
    if not acked and os.time() - started > 10 then
      print("CreateNewEpisode: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
      return nil
    end
    if os.time() - started > WAIT_LIMIT then return nil end
  end
end

local function payload(res, kind)
  local parts, count = {}, 0
  for _, m in ipairs(res) do
    local k, n, chunk = m:match("^(%a)(%d%d%d%d)_(.*)$")
    if k == kind then parts[tonumber(n) + 1] = chunk; count = count + 1 end
  end
  for i = 1, count do if not parts[i] then return nil end end
  return decode(table.concat(parts))
end

local function split(s, sep)
  local out = {}
  for piece in (s .. sep):gmatch("(.-)" .. sep:gsub("%p", "%%%0")) do out[#out + 1] = piece end
  return out
end

local function tc_to_frame(tc, fps)
  local h, m, s, f = tostring(tc):match("(%d+)[:;.](%d+)[:;.](%d+)[:;.](%d+)")
  if not h then return 0 end
  local base = math.floor(fps + 0.5)
  return ((tonumber(h) * 60 + tonumber(m)) * 60 + tonumber(s)) * base + tonumber(f)
end

local function frame_tc(frame, fps, drop)
  local base = math.floor(fps + 0.5)
  if drop and (base == 30 or base == 60) then
    local d = base == 30 and 2 or 4
    local per10, per1 = base * 600 - d * 9, base * 60 - d
    local tens, rem = math.floor(frame / per10), frame % per10
    frame = frame + d * 9 * tens + (rem > d and d * math.floor((rem - d) / per1) or 0)
  end
  return string.format("%02d:%02d:%02d%s%02d", math.floor(frame / (base * 3600)), math.floor(frame / (base * 60)) % 60,
    math.floor(frame / base) % 60, drop and ";" or ":", frame % base)
end

-- ---------------------------------------------------------------- Source project: selected clips

local function track_of(item)
  local ok, a, b = pcall(function() return item:GetTrackTypeAndIndex() end)
  if not ok then return nil, nil end
  if type(a) == "table" then return a[1], tonumber(a[2]) end
  return a, tonumber(b)
end

local function selected_clips(tl)
  local list = {}
  local ok, sel = pcall(function() return tl:GetSelectedClips() end)
  if ok and type(sel) == "table" then
    for _, it in pairs(sel) do
      if type(it) ~= "number" and (track_of(it)) == "video" then list[#list + 1] = it end
    end
  end
  if #list == 0 then
    local it = tl:GetCurrentVideoItem()
    if it then list[1] = it end
  end
  table.sort(list, function(a, b) return a:GetStart() < b:GetStart() end)
  return list
end

local function source_in(item, clip_fps)
  local ok, t = pcall(function() return item:GetSourceStartTime() end)
  if ok and tonumber(t) then return tonumber(t) end
  ok, t = pcall(function() return item:GetSourceStartFrame() end)
  if ok and tonumber(t) then return tonumber(t) / clip_fps end
  return (tonumber(item:GetLeftOffset()) or 0) / clip_fps
end

local function describe_clips(items, fps)
  local recs = {}
  for _, it in ipairs(items) do
    local mpi = it:GetMediaPoolItem()
    local path = mpi and mpi:GetClipProperty("File Path") or ""
    if path ~= "" then
      local clip_fps = num(mpi:GetClipProperty("FPS"), fps)
      local s = source_in(it, clip_fps)
      local e = s + (it:GetEnd() - it:GetStart()) / fps
      recs[#recs + 1] = string.format("%s,%.4f,%.4f", encode(path), s, e)
    end
  end
  return table.concat(recs, ";")
end

-- ---------------------------------------------------------------- Project Manager

local function open_pm_path(pm, names)
  pm:GotoRootFolder()
  for _, name in ipairs(names) do
    if name ~= "" and not pm:OpenFolder(name) then
      pm:CreateFolder(name)
      if not pm:OpenFolder(name) then return false end
    end
  end
  return true
end

local function create_from_template(pm, template, drp, pm_path, name)
  local cur = pm:GetCurrentProject()
  if cur then pm:SaveProject() end
  local exported = pm:ExportProject(template, drp, false)
  if not exported then
    pm:GotoRootFolder()
    exported = pm:ExportProject(template, drp, false)
  end
  if not open_pm_path(pm, split(pm_path, "/")) then return false, "Could not open the Project Manager folder " .. pm_path end
  if not pm:ImportProject(drp, name) then
    return false, (exported and "" or ("Could not export the project '" .. template .. "'. "))
      .. "Could not import " .. drp .. " as " .. name
  end
  if not pm:LoadProject(name) then return false, "Imported, but could not open " .. name end
  return true
end

-- ---------------------------------------------------------------- episode timeline

local function find_track(tl, kind, name)
  for i = 1, tl:GetTrackCount(kind) do
    if tl:GetTrackName(kind, i) == name then return i end
  end
  if kind == "audio" then tl:AddTrack("audio", "stereo") else tl:AddTrack(kind) end
  local n = tl:GetTrackCount(kind)
  tl:SetTrackName(kind, n, name)
  return n
end

local function items_from(tl, first)
  local out = {}
  for ti = 1, tl:GetTrackCount("video") do
    for _, x in ipairs(tl:GetItemListInTrack("video", ti) or {}) do
      if x:GetStart() >= first then out[#out + 1] = x end
    end
  end
  return out
end

-- A Text+ title of at most `length` frames built past the end of the timeline (ripple insert, cut by a 2nd insert).
local function make_title(tl, fps, drop, length)
  local stage = tl:GetEndFrame()  -- Resolve keeps the playhead at the timeline end at most
  tl:SetCurrentTimecode(frame_tc(stage, fps, drop))
  -- Resolve may stop the playhead on the last frame instead of the end: an insert there would cut the last
  -- clips, so nothing is inserted unless the playhead is exactly at the end.
  if tl:GetCurrentTimecode() ~= frame_tc(stage, fps, drop) then return nil end
  local it = tl:InsertFusionTitleIntoTimeline("Text+")
  if not it or it:GetStart() ~= stage then
    local junk = items_from(tl, stage)
    if #junk > 0 then tl:DeleteClips(junk, false) end
    return nil
  end
  if length < it:GetDuration() then
    tl:SetCurrentTimecode(frame_tc(stage + length, fps, drop))
    tl:InsertFusionTitleIntoTimeline("Text+")
  end
  local title, junk = nil, {}
  for _, x in ipairs(items_from(tl, stage)) do
    if not title and x:GetStart() == stage then title = x else junk[#junk + 1] = x end
  end
  if #junk > 0 then tl:DeleteClips(junk, false) end
  return title
end

local function rgb(hex)
  hex = tostring(hex or "FFFFFF"):gsub("#", "")
  return (tonumber(hex:sub(1, 2), 16) or 255) / 255, (tonumber(hex:sub(3, 4), 16) or 255) / 255,
    (tonumber(hex:sub(5, 6), 16) or 255) / 255
end

local function style_title(item, st, text)
  local comp = item:GetFusionCompByIndex(1)
  local tp = comp and comp:FindToolByID("TextPlus")
  if not tp then return end
  comp:Lock()
  tp:SetInput("StyledText", text)
  tp:SetInput("Font", st.font or "Arial")
  tp:SetInput("Style", st.font_style or "Bold")
  tp:SetInput("Size", num(st.size, 0.045))
  tp:SetInput("Center", { 0.5, num(st.pos_y, 0.88) })
  local r, g, b = rgb(st.text_color)
  tp:SetInput("Red1", r); tp:SetInput("Green1", g); tp:SetInput("Blue1", b); tp:SetInput("Alpha1", 1)
  if st.box == "1" then
    r, g, b = rgb(st.box_color or "000000")
    tp:SetInput("Enabled3", 1)
    tp:SetInput("ElementShape3", 2)
    tp:SetInput("Level3", 1)
    tp:SetInput("Red3", r); tp:SetInput("Green3", g); tp:SetInput("Blue3", b); tp:SetInput("Alpha3", 1)
    tp:SetInput("Opacity3", num(st.box_opacity, 0.6))
    tp:SetInput("ExtendHorizontal3", num(st.box_pad_x, 0.012))
    tp:SetInput("ExtendVertical3", num(st.box_pad_y, 0.008))
  end
  comp:Unlock()
end

-- Label over [s, e): consecutive Text+ pieces (a title is at most the standard title length).
local function place_label(tl, fps, drop, track, s, e, st, text)
  local pos = s
  while pos < e do
    local item = make_title(tl, fps, drop, e - pos)
    if not item then return false end
    local d = item:GetDuration()
    style_title(item, st, text)
    if not tl:MoveItems({ item }, { trackIndex = track, startFrame = pos }) then
      tl:DeleteClips({ item }, false)
      return false
    end
    pos = pos + d
  end
  return true
end

local function clip_fps_of(mpi, fps)
  return num(mpi:GetClipProperty("FPS"), fps)
end

local function build_episode(proj, rows, vname, lname, disclaimer, st)
  local tl = proj:GetCurrentTimeline() or proj:GetTimelineByIndex(1)
  local mp = proj:GetMediaPool()
  if not tl then tl = mp:CreateEmptyTimeline("Timeline") end
  if not tl then return 0, "The episode project has no timeline." end
  proj:SetCurrentTimeline(tl)
  local fps = num(tl:GetSetting("timelineFrameRate"), 25)
  local drop = tostring(tl:GetSetting("timelineDropFrameTimecode")) == "1"
  local vt, at = find_track(tl, "video", vname), find_track(tl, "audio", vname)
  local lt = find_track(tl, "video", lname)
  local root = mp:GetRootFolder()
  local bin = nil
  for _, sub in ipairs(root:GetSubFolderList() or {}) do if sub:GetName() == BIN_NAME then bin = sub end end
  mp:SetCurrentFolder(bin or mp:AddSubFolder(root, BIN_NAME) or root)
  local pool, pos, placed, spans = {}, tl:GetStartFrame(), 0, {}
  for _, r in ipairs(rows) do
    local cid, path, s, e = r[1], r[2], tonumber(r[3]) or 0, tonumber(r[4]) or 0
    if not pool[path] then
      local imported = mp:ImportMedia({ path })
      pool[path] = imported and imported[1] or false
    end
    local mpi = pool[path]
    if not mpi then return placed, "Resolve could not import " .. path end
    local cf = clip_fps_of(mpi, fps)
    local first = math.floor(s * cf + 0.5)
    local frames = math.max(1, math.floor((e - s) * cf + 0.5))
    local span = math.max(1, math.floor((e - s) * fps + 0.5))
    local v = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = first, endFrame = first + frames - 1,
      mediaType = 1, trackIndex = vt, recordFrame = pos } })
    local a = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = first, endFrame = first + frames - 1,
      mediaType = 2, trackIndex = at, recordFrame = pos } })
    if not v or not v[1] then return placed, "Could not place " .. cid .. " on the timeline." end
    if a and a[1] then pcall(function() tl:SetClipsLinked({ v[1], a[1] }, true) end) end
    v[1]:AddMarker(0, "Green", "ClipId", cid, 1, "clip:" .. cid)
    spans[#spans + 1] = { v[1]:GetStart(), v[1]:GetEnd() }
    pos = v[1]:GetEnd()
    placed = placed + 1
  end
  local keep = tl:GetCurrentTimecode()
  if disclaimer ~= "" then
    for _, sp in ipairs(spans) do
      if not place_label(tl, fps, drop, lt, sp[1], sp[2], st, disclaimer) then
        say("Clips placed, but a FragmentDisclamer label could not be created.")
        break
      end
    end
  end
  tl:SetCurrentTimecode(frame_tc(tl:GetStartFrame(), fps, drop))
  return placed
end

local function main()
  local pm = resolve:GetProjectManager()
  local proj = pm:GetCurrentProject()
  local tl = proj and proj:GetCurrentTimeline()
  if not tl then return say("Open the Source project and its timeline first.") end
  local fps = num(tl:GetSetting("timelineFrameRate"), 25)
  local clips = describe_clips(selected_clips(tl), fps)
  if clips == "" then return say("Select the cut clips (SourceFragments) on the timeline first.") end
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr(table.concat({ PREFIX .. "_REQ", id, clean(proj:GetName()), clean(tl:GetName()), tostring(fps), clips }, "\t"))
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res then return end
  local name, drp, pm_path, template = payload(res, "p"), payload(res, "d"), payload(res, "f"), payload(res, "t")
  local channel, folder, rows_text = payload(res, "c"), payload(res, "o"), payload(res, "k")
  if not name or not drp or not rows_text then return say("Bad answer from PipelineService.") end
  local rows = {}
  for _, rec in ipairs(split(rows_text, "\31")) do
    if rec ~= "" then rows[#rows + 1] = split(rec, "\30") end
  end
  local st = {}
  for k, v in (payload(res, "s") or ""):gmatch("([%w_]+)=([^;]*)") do st[k] = v end
  local ok, err = create_from_template(pm, template or "Template", drp, pm_path, name)
  if not ok then
    printerr(PREFIX .. "_FAIL\t" .. id .. "\t" .. clean(err))
    return
  end
  local placed, perr = build_episode(pm:GetCurrentProject(), rows, payload(res, "v") or "SourceFragments",
    payload(res, "b") or "Labels", payload(res, "l") or "", st)
  pm:SaveProject()
  if perr then say(perr) end
  printerr(PREFIX .. "_DONE\t" .. id .. "\t" .. name .. "\t" .. clean(channel) .. "\t" .. clean(folder) .. "\t" .. placed)
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
