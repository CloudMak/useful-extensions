-- VideoFiller - DaVinci Resolve script (Workspace > Scripts > ProductionPipeline > VideoFiller). Free Resolve.
-- Fills the empty picture from the playhead with N-second pieces of _Shared\Fillers clips on the VideoFillers track:
--   * up to the next clip on a picture track (Source, SourceFragments, ReconstructedFragments, VideoFillers, TextFillers);
--   * with no picture clip after the playhead - up to the end of the audio there;
--   * nothing after the playhead (no video, no audio) or the playhead already on a picture clip - a warning only.
-- PipelineService shows the window (VFILL_REQ) and answers with the pieces; this script places them (video only).
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local QUEUE = HOME .. SEP .. "Documents" .. SEP .. "DaVinci" .. SEP .. "Queue"
local PREFIX = "VFILL"
local TRACK = "VideoFillers"
local BIN_NAME = "Fillers"
local PICTURE = { Source = true, SourceFragments = true, ReconstructedFragments = true, VideoFillers = true,
  TextFillers = true }
local WAIT_LIMIT = 3600

local function clean(s) return (tostring(s or ""):gsub("[\t\r\n]", " ")) end
local function say(text) printerr(PREFIX .. "_MSG\t" .. tostring(text):gsub("[\r\n]+", "\t")) end
local function num(v, d) return tonumber(tostring(v or ""):match("[%d.]+")) or d end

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

local function decode(s)
  return (s:gsub("%%(%x%x)", function(h) return string.char(tonumber(h, 16)) end))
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
      print("VideoFiller: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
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

-- {start, end, reason} of the gap at the playhead, or nil + warning text.
local function find_gap(tl, ph)
  local next_pic = nil
  for i = 1, tl:GetTrackCount("video") do
    local name = tl:GetTrackName("video", i)
    if PICTURE[name] then
      for _, it in ipairs(tl:GetItemListInTrack("video", i) or {}) do
        local s, e = it:GetStart(), it:GetEnd()
        if s <= ph and e > ph then return nil, "The playhead is on a clip of the " .. name .. " track - move it to an empty place." end
        if s > ph and (not next_pic or s < next_pic) then next_pic = s end
      end
    end
  end
  if next_pic then return { ph, next_pic, "video" } end
  local audio_end = nil
  for i = 1, tl:GetTrackCount("audio") do
    for _, it in ipairs(tl:GetItemListInTrack("audio", i) or {}) do
      if it:GetEnd() > ph and (not audio_end or it:GetEnd() > audio_end) then audio_end = it:GetEnd() end
    end
  end
  if audio_end then return { ph, audio_end, "audio" } end
  return nil, "Nothing to fill: after the playhead there is neither video nor audio."
end

local function find_track(tl, name)
  for i = 1, tl:GetTrackCount("video") do
    if tl:GetTrackName("video", i) == name then return i end
  end
  tl:AddTrack("video")
  local n = tl:GetTrackCount("video")
  tl:SetTrackName("video", n, name)
  return n
end

local function main()
  local proj = resolve:GetProjectManager():GetCurrentProject()
  local tl = proj and proj:GetCurrentTimeline()
  if not tl then return say("Open a timeline first.") end
  local fps = num(tl:GetSetting("timelineFrameRate"), 25)
  local keep = tl:GetCurrentTimecode()
  local ph = tc_to_frame(keep, fps)
  local gap, warn = find_gap(tl, ph)
  if not gap then return say(warn) end
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr(table.concat({ PREFIX .. "_REQ", id, clean(proj:GetName()), clean(tl:GetName()), tostring(fps),
    tostring(gap[1]), tostring(gap[2]), gap[3] }, "\t"))
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res then return end
  local text = payload(res, "k")
  if not text then return say("Bad answer from PipelineService.") end

  local mp = proj:GetMediaPool()
  local root = mp:GetRootFolder()
  local bin = nil
  for _, sub in ipairs(root:GetSubFolderList() or {}) do if sub:GetName() == BIN_NAME then bin = sub end end
  mp:SetCurrentFolder(bin or mp:AddSubFolder(root, BIN_NAME) or root)
  local track, pool, placed, failed = find_track(tl, TRACK), {}, 0, 0
  for _, rec in ipairs(split(text, "\31")) do
    local f = split(rec, "\30")
    local path, src, at, frames = f[1], tonumber(f[2]) or 0, tonumber(f[3]), tonumber(f[4])
    if path and at and frames then
      if pool[path] == nil then
        local items = mp:ImportMedia({ path })
        pool[path] = items and items[1] or false
      end
      local mpi = pool[path]
      local ok = false
      if mpi then
        local cf = num(mpi:GetClipProperty("FPS"), fps)
        local first = math.floor(src * cf)
        local count = math.max(1, math.floor(frames * cf / fps + 0.5))
        local v = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = first, endFrame = first + count - 1,
          mediaType = 1, trackIndex = track, recordFrame = at } })
        ok = v and v[1] ~= nil
      end
      if ok then placed = placed + 1 else failed = failed + 1 end
    end
  end
  tl:SetCurrentTimecode(keep)
  if failed > 0 then say(placed .. " filler clip(s) placed, " .. failed .. " could not be placed.") end
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
