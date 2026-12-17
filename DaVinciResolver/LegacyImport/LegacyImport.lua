-- LegacyImport - DaVinci Resolve script (Workspace > Scripts > ProductionPipeline > LegacyImport). Free Resolve.
-- Moves an old (pre-pipeline) project into the pipeline format. The episode folder and the job are prepared by
-- legacy_import.py (prepare); this script asks PipelineService for the job (LEGI_REQ), creates the episode project from
-- Template.drp in Channel_<name>/Episodes, lays the clips at their old timeline positions - fragments on
-- SourceFragments (ClipId marker + FragmentDisclamer label), fillers on VideoFillers, voiceovers on NarratorVoice
-- (text marker), long source pieces on Source, AI videos on ReconstructedFragments, music on BgSound - and
-- reports LEGI_DONE; then it takes the next job until the queue (Plugins\LegacyImport\Jobs.json) is empty. The old project and the source media are not changed.
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local QUEUE = HOME .. SEP .. "Documents" .. SEP .. "DaVinci" .. SEP .. "Queue"
local PREFIX = "LEGI"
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
      print("LegacyImport: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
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

-- ---------------------------------------------------------------- legacy import

local function bin_folder(mp, name)
  local root = mp:GetRootFolder()
  for _, sub in ipairs(root:GetSubFolderList() or {}) do if sub:GetName() == name then return sub end end
  return mp:AddSubFolder(root, name) or root
end

local function import_into(mp, pool, bin, path)
  if pool[path] == nil then
    mp:SetCurrentFolder(bin)
    local imported = mp:ImportMedia({ path })
    pool[path] = imported and imported[1] or false
  end
  return pool[path]
end

local function rows_of(text)
  local rows = {}
  for _, rec in ipairs(split(text or "", "\31")) do
    if rec ~= "" and rec ~= " " then rows[#rows + 1] = split(rec, "\30") end
  end
  return rows
end

-- Clips at their old timeline positions (offsets in seconds from the timeline start).
local function build_legacy(proj, rows, disclaimer, st)
  local frags, fillers, voices = rows.k, rows.x, rows.n
  local tl = proj:GetCurrentTimeline() or proj:GetTimelineByIndex(1)
  local mp = proj:GetMediaPool()
  if not tl then tl = mp:CreateEmptyTimeline("Timeline_Ru") end
  if not tl then return "The episode project has no timeline." end
  proj:SetCurrentTimeline(tl)
  local fps = num(tl:GetSetting("timelineFrameRate"), 25)
  local drop = tostring(tl:GetSetting("timelineDropFrameTimecode")) == "1"
  local t0 = tl:GetStartFrame()
  local vt, at = find_track(tl, "video", "SourceFragments"), find_track(tl, "audio", "SourceFragments")
  local lt, ft = find_track(tl, "video", "Labels"), find_track(tl, "video", "VideoFillers")
  local nt = find_track(tl, "audio", "NarratorVoice")
  local st_v = find_track(tl, "video", "Source")
  local pool, problems, spans = {}, {}, {}
  local counts = { f = 0, x = 0, n = 0, r = 0, a = 0, m = 0 }

  local src_bin = bin_folder(mp, "Sources")
  for _, r in ipairs(frags) do
    local cid, path, s, e, off = r[1], r[2], tonumber(r[3]) or 0, tonumber(r[4]) or 0, tonumber(r[5]) or 0
    local mpi = import_into(mp, pool, src_bin, path)
    if not mpi then problems[#problems + 1] = "import " .. path
    else
      local cf = clip_fps_of(mpi, fps)
      local first, frames = math.floor(s * cf + 0.5), math.max(1, math.floor((e - s) * cf + 0.5))
      local rec = t0 + math.floor(off * fps + 0.5)
      local v = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = first, endFrame = first + frames - 1,
        mediaType = 1, trackIndex = vt, recordFrame = rec } })
      local a = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = first, endFrame = first + frames - 1,
        mediaType = 2, trackIndex = at, recordFrame = rec } })
      if v and v[1] then
        if a and a[1] then pcall(function() tl:SetClipsLinked({ v[1], a[1] }, true) end) end
        v[1]:AddMarker(0, "Green", "ClipId", cid, 1, "clip:" .. cid)
        spans[#spans + 1] = { v[1]:GetStart(), v[1]:GetEnd() }
        counts.f = counts.f + 1
      else problems[#problems + 1] = "place " .. cid end
    end
  end

  -- long source pieces (the source laid out for cutting) -> Source, picture only
  for _, r in ipairs(rows.r) do
    local path, s, e, off = r[1], tonumber(r[2]) or 0, tonumber(r[3]) or 0, tonumber(r[4]) or 0
    local mpi = import_into(mp, pool, src_bin, path)
    if mpi then
      local cf = clip_fps_of(mpi, fps)
      local first, frames = math.floor(s * cf + 0.5), math.max(1, math.floor((e - s) * cf + 0.5))
      local v = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = first, endFrame = first + frames - 1,
        mediaType = 1, trackIndex = st_v, recordFrame = t0 + math.floor(off * fps + 0.5) } })
      if v and v[1] then counts.r = counts.r + 1 else problems[#problems + 1] = "place source piece" end
    end
  end

  -- AI reconstructions -> ReconstructedFragments (video + audio, linked)
  if #rows.a > 0 then
    local rv, ra = find_track(tl, "video", "ReconstructedFragments"), find_track(tl, "audio", "ReconstructedFragments")
    local ai_bin = bin_folder(mp, "AiVideoReconstructor")
    for _, r in ipairs(rows.a) do
      local path, off, dur, inn = r[1], tonumber(r[2]) or 0, tonumber(r[3]) or 0, tonumber(r[4]) or 0
      local mpi = import_into(mp, pool, ai_bin, path)
      if not mpi then problems[#problems + 1] = "import " .. path
      else
        local cf = clip_fps_of(mpi, fps)
        local first, frames = math.floor(inn * cf + 0.5), math.max(1, math.floor(dur * cf + 0.5))
        local rec = t0 + math.floor(off * fps + 0.5)
        local v = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = first, endFrame = first + frames - 1,
          mediaType = 1, trackIndex = rv, recordFrame = rec } })
        local a = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = first, endFrame = first + frames - 1,
          mediaType = 2, trackIndex = ra, recordFrame = rec } })
        if v and v[1] then
          if a and a[1] then pcall(function() tl:SetClipsLinked({ v[1], a[1] }, true) end) end
          counts.a = counts.a + 1
        else problems[#problems + 1] = "place AI video " .. path end
      end
    end
  end

  -- music -> BgSound
  if #rows.m > 0 then
    local bt = find_track(tl, "audio", "BgSound")
    local mus_bin = bin_folder(mp, "Music")
    for _, r in ipairs(rows.m) do
      local path, off, dur, inn = r[1], tonumber(r[2]) or 0, tonumber(r[3]) or 0, tonumber(r[4]) or 0
      local mpi = import_into(mp, pool, mus_bin, path)
      if mpi then
        local cf = clip_fps_of(mpi, fps)
        local first, frames = math.floor(inn * cf + 0.5), math.max(1, math.floor(dur * cf + 0.5))
        local a = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = first, endFrame = first + frames - 1,
          mediaType = 2, trackIndex = bt, recordFrame = t0 + math.floor(off * fps + 0.5) } })
        if a and a[1] then counts.m = counts.m + 1 else problems[#problems + 1] = "place music " .. path end
      end
    end
  end

  local fill_bin = bin_folder(mp, "VideoFillers")
  for _, r in ipairs(fillers) do
    local path, off, dur, inn = r[1], tonumber(r[2]) or 0, tonumber(r[3]) or 0, tonumber(r[4]) or 0
    local mpi = import_into(mp, pool, fill_bin, path)
    if not mpi then problems[#problems + 1] = "import " .. path
    else
      local cf = clip_fps_of(mpi, fps)
      local first, frames = math.floor(inn * cf + 0.5), math.max(1, math.floor(dur * cf + 0.5))
      local v = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = first, endFrame = first + frames - 1,
        mediaType = 1, trackIndex = ft, recordFrame = t0 + math.floor(off * fps + 0.5) } })
      if v and v[1] then counts.x = counts.x + 1 else problems[#problems + 1] = "place filler " .. path end
    end
  end

  local vo_bin = bin_folder(mp, "FishVoiceover")
  for _, r in ipairs(voices) do
    local path, off, dur, text = r[1], tonumber(r[2]) or 0, tonumber(r[3]) or 0, r[4] or ""
    local mpi = import_into(mp, pool, vo_bin, path)
    if not mpi then problems[#problems + 1] = "import " .. path
    else
      local cf = clip_fps_of(mpi, fps)
      local frames = math.max(1, math.floor(dur * cf + 0.5))
      local a = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = 0, endFrame = frames - 1,
        mediaType = 2, trackIndex = nt, recordFrame = t0 + math.floor(off * fps + 0.5) } })
      if a and a[1] then
        if text ~= "" then a[1]:AddMarker(0, "Blue", "text", text, 1) end
        counts.n = counts.n + 1
      else problems[#problems + 1] = "place voiceover " .. path end
    end
  end

  if disclaimer ~= "" then
    for _, sp in ipairs(spans) do
      if not place_label(tl, fps, drop, lt, sp[1], sp[2], st, disclaimer) then
        problems[#problems + 1] = "FragmentDisclamer label"
        break
      end
    end
  end
  tl:SetCurrentTimecode(frame_tc(t0, fps, drop))
  local summary = string.format("fragments %d, source pieces %d, fillers %d, AI videos %d, voiceovers %d, music %d",
    counts.f, counts.r, counts.x, counts.a, counts.n, counts.m)
  if #problems > 0 then summary = summary .. "; problems: " .. table.concat(problems, ", ") end
  return nil, summary
end

-- Main (Russian) timeline of an episode project: Timeline_Ru, else the first one not ending in _En / _Vn.
local function main_timeline(proj)
  local first = nil
  for i = 1, proj:GetTimelineCount() do
    local tl = proj:GetTimelineByIndex(i)
    local n = tl and tl:GetName() or ""
    if n:match("_Ru$") then return tl end
    if not first and not n:match("_En$") and not n:match("_Vn$") then first = tl end
  end
  return first or proj:GetCurrentTimeline()
end

-- Re-writes the "text" marker of the NarratorVoice clips at the given offsets (seconds from the timeline start).
local function update_markers(pm, name, pm_path, rows)
  if not open_pm_path(pm, split(pm_path, "/")) then return nil, "Could not open the Project Manager folder " .. pm_path end
  if not pm:LoadProject(name) then return nil, "Could not open " .. name end
  local proj = pm:GetCurrentProject()
  local tl = main_timeline(proj)
  if not tl then return nil, "No timeline in " .. name end
  proj:SetCurrentTimeline(tl)
  local fps, t0 = num(tl:GetSetting("timelineFrameRate"), 25), tl:GetStartFrame()
  local items = {}
  for i = 1, tl:GetTrackCount("audio") do
    if tl:GetTrackName("audio", i) == "NarratorVoice" then
      for _, it in ipairs(tl:GetItemListInTrack("audio", i) or {}) do items[#items + 1] = it end
    end
  end
  local done, missed = 0, 0
  for _, r in ipairs(rows) do
    local at, text = t0 + math.floor((tonumber(r[1]) or 0) * fps + 0.5), r[2] or ""
    local hit = nil
    for _, it in ipairs(items) do
      if math.abs(it:GetStart() - at) <= 2 then hit = it break end
    end
    if hit and text ~= "" then
      for frame, m in pairs(hit:GetMarkers() or {}) do
        if m.name == "text" then hit:DeleteMarkerAtFrame(frame) end
      end
      hit:AddMarker(0, "Blue", "text", text, 1)
      done = done + 1
    else
      missed = missed + 1
    end
  end
  pm:SaveProject()
  return string.format("text markers %d", done) .. (missed > 0 and string.format(", not found %d", missed) or "")
end

-- One job: make the project and lay the clips; returns false when the queue is empty or the answer is missing.
local function import_one(pm)
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr(PREFIX .. "_REQ\t" .. id)
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res then return false end
  if payload(res, "y") == "markers" then
    local pname = payload(res, "p") or ""
    local summary, err = update_markers(pm, pname, payload(res, "f") or "", rows_of(payload(res, "n")))
    if summary then
      printerr(PREFIX .. "_DONE\t" .. id .. "\t" .. pname .. "\t" .. clean(summary))
    else
      printerr(PREFIX .. "_FAIL\t" .. id .. "\t" .. pname .. "\t" .. clean(err))
    end
    wait(1)
    return true
  end
  local name, drp, pm_path, template = payload(res, "p"), payload(res, "d"), payload(res, "f"), payload(res, "t")
  if not name or not drp then say("Bad answer from PipelineService."); return false end
  local st = {}
  for k, v in (payload(res, "s") or ""):gmatch("([%w_]+)=([^;]*)") do st[k] = v end
  local ok, err = create_from_template(pm, template or "Template", drp, pm_path, name)
  if not ok then
    printerr(PREFIX .. "_FAIL\t" .. id .. "\t" .. name .. "\t" .. clean(err))
    return true
  end
  local rows = {}
  for _, k in ipairs({ "k", "r", "x", "a", "n", "m" }) do rows[k] = rows_of(payload(res, k)) end
  local disclaimer = payload(res, "l") or ""
  if disclaimer == " " then disclaimer = "" end
  local perr, summary = build_legacy(pm:GetCurrentProject(), rows, disclaimer, st)
  pm:SaveProject()
  if perr then
    printerr(PREFIX .. "_FAIL\t" .. id .. "\t" .. name .. "\t" .. clean(perr))
  else
    printerr(PREFIX .. "_DONE\t" .. id .. "\t" .. name .. "\t" .. clean(summary))
  end
  wait(1) -- let PipelineService take the job off the queue before the next request
  return true
end

local function main()
  local pm = resolve:GetProjectManager()
  for _ = 1, 50 do
    if not import_one(pm) then break end
  end
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
