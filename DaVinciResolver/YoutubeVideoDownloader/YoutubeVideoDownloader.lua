-- YoutubeVideoDownloader - DaVinci Resolve script (Workspace > Scripts > YoutubeVideoDownloader). Free Resolve.
-- PipelineService shows the window (YTDL_REQ), downloads the video into the Source folder and answers with the file
-- path; this script imports it and adds it to the Source track after the last clip there.
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local QUEUE = HOME .. SEP .. "Documents" .. SEP .. "DaVinci" .. SEP .. "Queue"
local PREFIX = "YTDL"
local TRACK = "Source"
local BIN_NAME = "Sources"
local WAIT_LIMIT = 3 * 3600

local function clean(s) return (tostring(s or ""):gsub("[\t\r\n]", " ")) end
local function say(text) printerr(PREFIX .. "_MSG\t" .. tostring(text):gsub("[\r\n]+", "\t")) end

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
      print("YoutubeVideoDownloader: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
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

local function find_track(tl, kind, name)
  for i = 1, tl:GetTrackCount(kind) do
    if tl:GetTrackName(kind, i) == name then return i end
  end
  return nil
end

local function main()
  local proj = resolve:GetProjectManager():GetCurrentProject()
  local tl = proj and proj:GetCurrentTimeline()
  if not tl then return say("Open the Source project and its timeline first.") end
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr(PREFIX .. "_REQ\t" .. id .. "\t" .. clean(proj:GetName()) .. "\t" .. clean(tl:GetName()))
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res then return end
  local path = payload(res, "p")
  if not path then return say("Bad answer from PipelineService.") end
  local mp = proj:GetMediaPool()
  local root = mp:GetRootFolder()
  local bin = nil
  for _, sub in ipairs(root:GetSubFolderList() or {}) do if sub:GetName() == BIN_NAME then bin = sub end end
  mp:SetCurrentFolder(bin or mp:AddSubFolder(root, BIN_NAME) or root)
  local items = mp:ImportMedia({ path })
  local mpi = items and items[1]
  if not mpi then return say("Downloaded, but Resolve could not import:\n" .. path) end
  local vt = find_track(tl, "video", TRACK)
  if not vt then
    tl:AddTrack("video")
    vt = tl:GetTrackCount("video")
    tl:SetTrackName("video", vt, TRACK)
  end
  local at = find_track(tl, "audio", TRACK) or 1
  local rec = tl:GetStartFrame()
  for _, it in ipairs(tl:GetItemListInTrack("video", vt) or {}) do rec = math.max(rec, it:GetEnd()) end
  local v = mp:AppendToTimeline({ { mediaPoolItem = mpi, mediaType = 1, trackIndex = vt, recordFrame = rec } })
  local a = mp:AppendToTimeline({ { mediaPoolItem = mpi, mediaType = 2, trackIndex = at, recordFrame = rec } })
  if not v or not v[1] then return say("Imported into the '" .. BIN_NAME .. "' bin, but could not add it to the timeline.") end
  if a and a[1] then pcall(function() tl:SetClipsLinked({ v[1], a[1] }, true) end) end
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
