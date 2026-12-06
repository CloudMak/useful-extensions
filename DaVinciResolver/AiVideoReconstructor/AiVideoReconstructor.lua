-- AiVideoReconstructor - DaVinci Resolve script (Workspace > Scripts > AiVideoReconstructor). Free Resolve.
-- Reconstructs the selected clips with an AI avatar video:
-- 1. sends the selected clips (one after another on one track) to PipelineService (AiVideoReconstructor module) via an AIVR_REQ
--    line in Resolve's log (printerr) - the free Resolve's Lua has no files, processes or HTTP;
-- 2. the helper's window runs the steps (subtitles -> OpenAI scenario -> HeyGen Avatar III -> download);
-- 3. the answer comes back as marker files in the queue (MediaStorage:GetFileList); verbatim subtitles (SRT)
--    go on the subtitle track; this script imports the videos and places them on the ReconstructedFragments
--    video track, starting where the first original clip starts; audio goes to the ReconstructedFragments audio
--    track, linked to the video (tracks are created when the timeline has none).
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local DAVINCI = HOME .. SEP .. "Documents" .. SEP .. "DaVinci"
local QUEUE = DAVINCI .. SEP .. "Queue"
local BIN_NAME = "AI Video Reconstructor"
local TRACK_NAME = "ReconstructedFragments"  -- video and audio track of the Template
local WAIT_LIMIT = 8 * 3600

local function say(text)
  printerr("AIVR_MSG\t" .. tostring(text):gsub("[\r\n]+", "\t"))
end

local function clean(s)
  return (tostring(s or ""):gsub("[\t\r\n]", " "))
end

local function encode(s)
  return (tostring(s):gsub("[^%w ._()-]", function(c) return string.format("%%%02X", c:byte()) end))
end

local function decode(s)
  return (s:gsub("%%(%x%x)", function(h) return string.char(tonumber(h, 16)) end))
end

local function num(v, default)
  return tonumber(tostring(v or ""):match("[%d.]+")) or default
end

local function tc_to_frame(tc, fps)
  local h, m, s, f = tostring(tc):match("(%d+)[:;.](%d+)[:;.](%d+)[:;.](%d+)")
  if not h then return 0 end
  h, m, s, f = tonumber(h), tonumber(m), tonumber(s), tonumber(f)
  local base = math.floor(fps + 0.5)
  local total = ((h * 60 + m) * 60 + s) * base + f
  if tostring(tc):find(";") and (base == 30 or base == 60) then
    local drop = base == 30 and 2 or 4
    local mins = h * 60 + m
    total = total - drop * (mins - math.floor(mins / 10))
  end
  return total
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

local function payload(res)
  local parts, count = {}, 0
  for _, m in ipairs(res) do
    local n, chunk = m:match("^a(%d%d%d%d)_(.*)$")
    if n then parts[tonumber(n) + 1] = chunk; count = count + 1 end
  end
  for i = 1, count do if not parts[i] then return nil end end
  return decode(table.concat(parts))
end

local function split(s, sep)
  local out = {}
  for piece in (s .. sep):gmatch("(.-)" .. sep) do out[#out + 1] = piece end
  return out
end

local function track_of(item)
  local ok, a, b = pcall(function() return item:GetTrackTypeAndIndex() end)
  if not ok then return nil, nil end
  if type(a) == "table" then return a[1], tonumber(a[2]) end
  return a, tonumber(b)
end

-- Selected video clips sorted by start; Timeline:GetSelectedClips needs Resolve 21.0.4+,
-- older versions fall back to the clip under the playhead.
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

-- "path,source_in,duration,record_start,record_end;..." plus the track, or an error text.
local function describe_clips(items, fps)
  if #items == 0 then return "", 0, "Select the video clips on the timeline first." end
  local recs, track = {}, nil
  for i, it in ipairs(items) do
    local _, idx = track_of(it)
    if track and idx ~= track then return "", 0, "Selected clips must be on one video track." end
    track = idx
    if i > 1 and math.abs(it:GetStart() - items[i - 1]:GetEnd()) > 1 then
      return "", 0, "Selected clips must go one by one, without gaps."
    end
    local mpi = it:GetMediaPoolItem()
    local path = mpi and mpi:GetClipProperty("File Path") or ""
    if path == "" then return "", 0, "Clip '" .. clean(it:GetName()) .. "' has no source file (compound or generated clip)." end
    local clip_fps = num(mpi:GetClipProperty("FPS"), fps)
    local dur = (it:GetEnd() - it:GetStart()) / fps
    recs[#recs + 1] = string.format("%s,%.4f,%.4f,%d,%d", encode(path), source_in(it, clip_fps), dur, it:GetStart(), it:GetEnd())
  end
  return table.concat(recs, ";"), track or 0, ""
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
      print("AiVideoReconstructor: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
      return nil
    end
    if os.time() - started > WAIT_LIMIT then return nil end
  end
end

local function get_bin(mp)
  local root = mp:GetRootFolder()
  for _, sub in ipairs(root:GetSubFolderList() or {}) do
    if sub:GetName() == BIN_NAME then return sub end
  end
  return mp:AddSubFolder(root, BIN_NAME) or root
end

local function busy(tl, kind, idx, s, e)
  for _, it in ipairs(tl:GetItemListInTrack(kind, idx) or {}) do
    if it:GetStart() < e and it:GetEnd() > s then return true end
  end
  return false
end

-- Track right below the original clips; a new one is inserted there if it is missing or taken.
local function target_video_track(tl, track, s, e)
  if track and track > 1 and not tl:GetIsTrackLocked("video", track - 1) and not busy(tl, "video", track - 1, s, e) then
    return track - 1
  end
  if not track or track < 1 then
    for i = 1, tl:GetTrackCount("video") do
      if not tl:GetIsTrackLocked("video", i) and not busy(tl, "video", i, s, e) then return i end
    end
    tl:AddTrack("video")
    return tl:GetTrackCount("video")
  end
  local ok = pcall(function() return tl:AddTrack("video", { index = track }) end)
  if ok and not busy(tl, "video", track, s, e) then
    tl:SetTrackName("video", track, TRACK_NAME)
    return track
  end
  if not ok then tl:AddTrack("video") end
  local top = tl:GetTrackCount("video")
  tl:SetTrackName("video", top, TRACK_NAME)
  say("This Resolve version can't insert a track below - the AI video was placed on the top video track V" .. top .. ".")
  return top
end

local function free_audio_track(tl, s, e)
  for i = 1, tl:GetTrackCount("audio") do
    if not tl:GetIsTrackLocked("audio", i) and not busy(tl, "audio", i, s, e) then return i end
  end
  tl:AddTrack("audio", "stereo")
  return tl:GetTrackCount("audio")
end

-- Track named `name` (created when missing).
local function named_track(tl, kind, name)
  for i = 1, tl:GetTrackCount(kind) do
    if tl:GetTrackName(kind, i) == name then return i end
  end
  if kind == "audio" then tl:AddTrack("audio", "stereo") else tl:AddTrack(kind) end
  local n = tl:GetTrackCount(kind)
  tl:SetTrackName(kind, n, name)
  return n
end

local function clip_frames(item, fps)
  local clip_fps = num(item:GetClipProperty("FPS"), fps)
  local frames = tonumber(item:GetClipProperty("Frames") or "")
  if not frames or frames < 1 then
    frames = tc_to_frame(tostring(item:GetClipProperty("Duration")), clip_fps)
  end
  return math.max(frames, 1), clip_fps
end

local function subtitle_count(tl)
  local n = 0
  for i = 1, tl:GetTrackCount("subtitle") do n = n + #(tl:GetItemListInTrack("subtitle", i) or {}) end
  return n
end

-- Verbatim SRT (times from the first clip's start) -> subtitle track, starting at the first clip.
local function place_srt(mp, tl, base, path)
  local manual = "Перетащите SRT на subtitle-трек вручную:\n" .. path
  local imported = mp:ImportMedia({ path })
  local mpi = imported and imported[1]
  if not mpi then return say("Resolve не импортировал субтитры. " .. manual) end
  if tl:GetTrackCount("subtitle") < 1 then pcall(function() tl:AddTrack("subtitle") end) end
  local before = subtitle_count(tl)
  local ok = pcall(function() return mp:AppendToTimeline({ { mediaPoolItem = mpi, recordFrame = base } }) end)
  if not ok or subtitle_count(tl) <= before then
    pcall(function() return mp:AppendToTimeline({ { mediaPoolItem = mpi, recordFrame = base, trackIndex = 1 } }) end)
  end
  if subtitle_count(tl) <= before then say("Субтитры сохранены, но не попали на таймлайн. " .. manual) end
end

local function place(proj, tl, fps, text)
  local recs = split(text, "\31")
  local head = split(recs[1], "\30")
  local base, track = tonumber(head[1]), tonumber(head[2])
  if not base or base < 0 then base = tc_to_frame(tl:GetCurrentTimecode(), fps) end
  local mp = proj:GetMediaPool()
  mp:SetCurrentFolder(get_bin(mp))
  if head[3] and head[3] ~= "" then place_srt(mp, tl, base, head[3]) end
  local items, s, e = {}, nil, nil
  for i = 2, #recs do
    local f = split(recs[i], "\30")
    local imported = mp:ImportMedia({ f[3] })
    local mpi = imported and imported[1]
    if not mpi then return say("Resolve could not import:\n" .. f[3]) end
    local frames, clip_fps = clip_frames(mpi, fps)
    local span = math.ceil(frames * fps / clip_fps)
    local max = tonumber(f[2]) or 0
    if max > 0 and span > max then span = max end
    local rec = base + (tonumber(f[1]) or 0)
    items[#items + 1] = { mpi = mpi, rec = rec, src_end = math.max(math.floor(span * clip_fps / fps) - 1, 0), span = span, text = f[4] or "" }
    s = s and math.min(s, rec) or rec
    e = e and math.max(e, rec + span) or rec + span
  end
  if #items == 0 then return end
  local vt = named_track(tl, "video", TRACK_NAME)
  local at = named_track(tl, "audio", TRACK_NAME)
  for _, it in ipairs(items) do
    local v = mp:AppendToTimeline({ { mediaPoolItem = it.mpi, startFrame = 0, endFrame = it.src_end, mediaType = 1, trackIndex = vt, recordFrame = it.rec } })
    local a = mp:AppendToTimeline({ { mediaPoolItem = it.mpi, startFrame = 0, endFrame = it.src_end, mediaType = 2, trackIndex = at, recordFrame = it.rec } })
    if not v or not v[1] then return say("Could not place on the timeline:\n" .. it.mpi:GetClipProperty("File Path")) end
    if a and a[1] then pcall(function() tl:SetClipsLinked({ v[1], a[1] }, true) end) end
    if it.text ~= "" then v[1]:AddMarker(0, "Purple", "scenario", it.text, 1) end
  end
end

local function main()
  local proj = resolve:GetProjectManager():GetCurrentProject()
  local tl = proj and proj:GetCurrentTimeline()
  if not tl then return say("Open a timeline first.") end
  local fps = num(tl:GetSetting("timelineFrameRate"), 25)
  local w = num(tl:GetSetting("timelineResolutionWidth"), 1920)
  local h = num(tl:GetSetting("timelineResolutionHeight"), 1080)
  local clips, track, err = describe_clips(selected_clips(tl), fps)
  local ms = resolve:GetMediaStorage()
  local tc = tl:GetCurrentTimecode()
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr(table.concat({ "AIVR_REQ", id, clean(proj:GetName()), clean(tl:GetName()), tostring(fps), tostring(w), tostring(h),
    tostring(track), clips, encode(err) }, "\t"))
  local res = wait_answer(ms, id)
  if not res then return end
  local text = payload(res)
  if not text then return say("The helper's answer was incomplete - run the script again and start from step 5.") end
  place(proj, tl, fps, text)
  tl:SetCurrentTimecode(tc)
end

local ok, e = pcall(main)
if not ok then say("Script error: " .. tostring(e)) end
