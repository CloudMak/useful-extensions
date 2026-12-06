-- ClipDubber - DaVinci Resolve script (Workspace > Scripts > ProductionPipeline > ClipDubber). Free Resolve.
-- Select fragment clips on SourceFragments or ReconstructedFragments in an episode and run it: PipelineService
-- (CLIPDUB_REQ) translates and voices every clip, fitted to its length; this script puts each dub on the
-- SourceFragmentsTranslation audio track under its clip (an old dub there is replaced), translation in a marker.
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local QUEUE = HOME .. SEP .. "Documents" .. SEP .. "DaVinci" .. SEP .. "Queue"
local PREFIX = "CLIPDUB"
local BIN_NAME = "ClipDubber"
local WAIT_LIMIT = 3 * 3600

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
      print("ClipDubber: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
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

-- "enc_path,in,out,record_start,record_end,enc_track;..."
local function describe_clips(tl, items, fps)
  local recs = {}
  for _, it in ipairs(items) do
    local mpi = it:GetMediaPoolItem()
    local path = mpi and mpi:GetClipProperty("File Path") or ""
    local _, idx = track_of(it)
    if path ~= "" and idx then
      local clip_fps = num(mpi:GetClipProperty("FPS"), fps)
      local s = source_in(it, clip_fps)
      local e = s + (it:GetEnd() - it:GetStart()) / fps
      recs[#recs + 1] = string.format("%s,%.4f,%.4f,%d,%d,%s", encode(path), s, e, it:GetStart(), it:GetEnd(),
        encode(tl:GetTrackName("video", idx) or ""))
    end
  end
  return table.concat(recs, ";")
end

local function find_track(tl, kind, name)
  for i = 1, tl:GetTrackCount(kind) do
    if tl:GetTrackName(kind, i) == name then return i end
  end
  tl:AddTrack(kind, "stereo")
  local n = tl:GetTrackCount(kind)
  tl:SetTrackName(kind, n, name)
  return n
end

local function place(proj, tl, rows, track_name)
  local mp = proj:GetMediaPool()
  local root = mp:GetRootFolder()
  local bin = nil
  for _, sub in ipairs(root:GetSubFolderList() or {}) do if sub:GetName() == BIN_NAME then bin = sub end end
  mp:SetCurrentFolder(bin or mp:AddSubFolder(root, BIN_NAME) or root)
  local at = find_track(tl, "audio", track_name)
  local placed = 0
  for _, r in ipairs(rows) do
    local s, e, path, text = tonumber(r[1]), tonumber(r[2]), r[3], r[4] or ""
    local old = {}
    for _, it in ipairs(tl:GetItemListInTrack("audio", at) or {}) do
      if it:GetStart() < e and it:GetEnd() > s then old[#old + 1] = it end
    end
    if #old > 0 then tl:DeleteClips(old, false) end
    local items = mp:ImportMedia({ path })
    local mpi = items and items[1]
    if not mpi then return say("Resolve could not import:\n" .. path) end
    local v = mp:AppendToTimeline({ { mediaPoolItem = mpi, mediaType = 2, trackIndex = at, recordFrame = s } })
    if v and v[1] then
      if text ~= "" then v[1]:AddMarker(0, "Cyan", "translation", text, 1) end
      placed = placed + 1
    else
      say("Could not place the dub on " .. track_name .. ":\n" .. path)
    end
  end
  return placed
end

local function main()
  local proj = resolve:GetProjectManager():GetCurrentProject()
  local tl = proj and proj:GetCurrentTimeline()
  if not tl then return say("Open the episode timeline first.") end
  local fps = num(tl:GetSetting("timelineFrameRate"), 25)
  local clips = describe_clips(tl, selected_clips(tl), fps)
  if clips == "" then return say("Select fragment clips on SourceFragments or ReconstructedFragments first.") end
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr(table.concat({ PREFIX .. "_REQ", id, clean(proj:GetName()), clean(tl:GetName()), tostring(fps), clips }, "\t"))
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res then return end
  local rows = {}
  for _, rec in ipairs(split(payload(res, "k") or "", "\31")) do
    if rec ~= "" then rows[#rows + 1] = split(rec, "\30") end
  end
  if #rows == 0 then return end
  local keep = tl:GetCurrentTimecode()
  place(proj, tl, rows, payload(res, "t") or "SourceFragmentsTranslation")
  tl:SetCurrentTimecode(keep)
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
