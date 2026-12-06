-- SmmPublisher - DaVinci Resolve script (Workspace > Scripts > SmmPublisher). Works in the free Resolve.
-- Renders the current timeline to MP4 and publishes it to YouTube (title from the cover, first frame = thumbnail).
-- The free Resolve runs only Lua scripts from the menu and its Lua has no file I/O, processes or HTTP, so the
-- PipelineService (SmmPublisher module) does the form and the upload: request = a PUBLISH_REQ line in Resolve's
-- log (printerr), answer = marker files in the queue whose names carry the percent-encoded render folder and name
-- (read with MediaStorage:GetFileList). After rendering, PUBLISH_DONE / PUBLISH_FAIL tells the helper the result.
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local DAVINCI = HOME .. SEP .. "Documents" .. SEP .. "DaVinci"
local QUEUE = DAVINCI .. SEP .. "Queue"
local COVER_MARKER = "yt-cover-title"
local WAIT_LIMIT = 3 * 3600

local function clean(s)
  return (tostring(s or ""):gsub("%s+", " "):gsub("^ ", ""):gsub(" $", ""))
end

local function say(text)
  printerr("PUBLISH_MSG\t" .. clean(text))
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
      print("SmmPublisher: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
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

local function num(v, d) return tonumber(tostring(v or ""):match("[%d.]+")) or d end
local function norm(p) return (tostring(p or ""):gsub("/", "\\"):lower()) end

local function source_in(item, clip_fps)
  local ok, t = pcall(function() return item:GetSourceStartTime() end)
  if ok and tonumber(t) then return tonumber(t) end
  ok, t = pcall(function() return item:GetSourceStartFrame() end)
  if ok and tonumber(t) then return tonumber(t) / clip_fps end
  return (tonumber(item:GetLeftOffset()) or 0) / clip_fps
end

local function clip_id_of(item)
  for _, m in pairs(item:GetMarkers() or {}) do
    local id = tostring(m.customData or ""):match("^clip:(.+)$")
    if id then return id end
  end
  return nil
end

-- Fragments whose source the free Resolve can't render (VP9 / AV1) were exported by the service into new H.264 files
-- (rows: ClipId, file, start, end, source). Their video on SourceFragments is swapped for those files: same track,
-- place and length; the ClipId marker is kept; audio stays. Clips are found by the ClipId marker, else source + time.
local function swap_fragments(proj, tl, text)
  local rows = {}
  for _, rec in ipairs(split(text or "", "\31")) do
    if rec ~= "" then
      local f = split(rec, "\30")
      rows[#rows + 1] = { id = f[1], path = f[2], s = tonumber(f[3]) or 0, e = tonumber(f[4]) or 0, src = f[5] or "" }
    end
  end
  if #rows == 0 then return end
  local fps = num(tl:GetSetting("timelineFrameRate"), 25)
  local mp = proj:GetMediaPool()
  local root = mp:GetRootFolder()
  local bin = nil
  for _, sub in ipairs(root:GetSubFolderList() or {}) do if sub:GetName() == "Fragments" then bin = sub end end
  mp:SetCurrentFolder(bin or mp:AddSubFolder(root, "Fragments") or root)
  for ti = 1, tl:GetTrackCount("video") do
    if tl:GetTrackName("video", ti) == "SourceFragments" then
      for _, item in ipairs(tl:GetItemListInTrack("video", ti) or {}) do
        local mpi = item:GetMediaPoolItem()
        local path = mpi and mpi:GetClipProperty("File Path") or ""
        local sin = source_in(item, num(mpi and mpi:GetClipProperty("FPS"), fps))
        local cid, row = clip_id_of(item), nil
        for _, r in ipairs(rows) do
          if (cid and cid == r.id) or (not cid and norm(path) == norm(r.src) and sin >= r.s - 0.05 and sin < r.e) then
            row = r
          end
        end
        if row and norm(path) == norm(row.src) then
          local imported = mp:ImportMedia({ row.path })
          local frag = imported and imported[1]
          if not frag then error("Resolve could not import the exported fragment " .. row.path, 0) end
          local ffps = num(frag:GetClipProperty("FPS"), fps)
          local first = math.max(0, math.floor((sin - row.s) * ffps + 0.5))
          local start, dur = item:GetStart(), item:GetDuration()
          local frames = math.max(1, math.floor(dur * ffps / fps + 0.5))
          tl:DeleteClips({ item }, false)
          local v = mp:AppendToTimeline({ { mediaPoolItem = frag, startFrame = first, endFrame = first + frames - 1,
            mediaType = 1, trackIndex = ti, recordFrame = start } })
          if not v or not v[1] then error("Could not put the exported fragment " .. row.id .. " on SourceFragments.", 0) end
          v[1]:AddMarker(0, "Green", "ClipId", row.id, 1, "clip:" .. row.id)
        end
      end
    end
  end
end

-- "1" when the timeline has a cover: a clip on the video track "Cover" (made by YoutubeCover) on its first frame.
local function has_cover(tl)
  local start = tl:GetStartFrame()
  for i = 1, tl:GetTrackCount("video") do
    if tl:GetTrackName("video", i) == "Cover" then
      for _, item in ipairs(tl:GetItemListInTrack("video", i) or {}) do
        if item:GetStart() <= start and item:GetEnd() > start then return "1" end
      end
    end
  end
  return "0"
end

-- Title saved by the Cover plugin (marker), else the text of a Text+ on the first frame.
local function cover_title(tl)
  local ms, frames = tl:GetMarkers() or {}, {}
  for f in pairs(ms) do frames[#frames + 1] = f end
  table.sort(frames)
  for _, f in ipairs(frames) do
    local m = ms[f]
    if m.customData == COVER_MARKER and clean(m.note) ~= "" then return clean(m.note) end
  end
  local start = tl:GetStartFrame()
  for track = tl:GetTrackCount("video"), 1, -1 do -- top track first
    for _, item in ipairs(tl:GetItemListInTrack("video", track) or {}) do
      if item:GetStart() <= start and item:GetEnd() > start then
        local ok, text = pcall(function()
          for i = 1, (item:GetFusionCompCount() or 0) do
            local comp = item:GetFusionCompByIndex(i)
            for _, tool in pairs(comp and comp:GetToolList(false, "TextPlus") or {}) do
              local t = clean(tool:GetInput("StyledText"))
              if t ~= "" then return t end
            end
          end
        end)
        if ok and text then return text end
      end
    end
  end
  return ""
end

-- Render settings + a render job; nil when Resolve refuses the job.
local function add_job(proj, tl, dir, base)
  -- Start from a stock preset: the render settings may be left audio-only (e.g. by AutoSubtitles), and
  -- SetRenderSettings({ExportVideo = true}) alone does not turn video export back on.
  for _, p in ipairs({ "H.264 Master", "YouTube - 1080p", "YouTube" }) do
    local ok, loaded = pcall(function() return proj:LoadRenderPreset(p) end)
    if ok and loaded then break end
  end
  if not proj:SetCurrentRenderFormatAndCodec("mp4", "H264") then error("Can't set MP4 / H.264 render format.", 0) end
  proj:SetCurrentRenderMode(1) -- single clip
  local settings = { SelectAllFrames = true, TargetDir = dir, CustomName = base, ExportVideo = true, ExportAudio = true }
  local w = tonumber(tl:GetSetting("timelineResolutionWidth"))
  local h = tonumber(tl:GetSetting("timelineResolutionHeight"))
  if w and h then settings.FormatWidth, settings.FormatHeight = w, h end
  proj:SetRenderSettings(settings)
  proj:SetRenderSettings({ ExportVideo = true })
  return proj:AddRenderJob()
end

local function render(proj, tl, dir, base)
  -- The render runs from the current page: switching the UI to Deliver crashed Resolve in the NVIDIA OpenGL driver
  -- (nvoglv64.dll, twice on 2026-12-03/04). Deliver is opened only when Resolve refuses the job without it.
  local prev, switched = resolve:GetCurrentPage(), false
  local job = add_job(proj, tl, dir, base)
  local started = job and proj:StartRendering(job)
  if not started then
    if job then pcall(function() proj:DeleteRenderJob(job) end) end
    resolve:OpenPage("deliver")
    switched = true
    job = add_job(proj, tl, dir, base)
    started = job and proj:StartRendering(job)
  end
  if not job then
    if switched and prev then resolve:OpenPage(prev) end
    error("Can't add render job.", 0)
  end
  local ok, err = pcall(function()
    if not started then error("Can't start rendering.", 0) end
    wait(1)
    while proj:IsRenderingInProgress() do wait(1) end
    local st = proj:GetRenderJobStatus(job) or {}
    if st.JobStatus ~= "Complete" then
      error("Render failed: " .. tostring(st.JobStatus) .. " " .. tostring(st.Error or ""), 0)
    end
  end)
  local out = dir .. "\\" .. base .. ".mp4"
  pcall(function() -- the job list also holds non-table entries in Lua
    for _, j in pairs(proj:GetRenderJobList() or {}) do
      if type(j) == "table" and j.JobId == job and j.OutputFilename then
        out = (j.TargetDir or dir) .. "\\" .. j.OutputFilename
      end
    end
  end)
  pcall(function() proj:DeleteRenderJob(job) end)
  if switched and prev then resolve:OpenPage(prev) end
  if not ok then error(err, 0) end
  return out
end

local function main()
  local proj = resolve:GetProjectManager():GetCurrentProject()
  local tl = proj and proj:GetCurrentTimeline()
  if not tl then return say("Open a timeline first.") end
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr("PUBLISH_REQ\t" .. id .. "\t" .. clean(proj:GetName()) .. "\t" .. clean(tl:GetName()) .. "\t" .. cover_title(tl)
    .. "\t" .. has_cover(tl))
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res then return end
  local dir, base = payload(res, "d"), payload(res, "b")
  if not dir or not base then return say("Bad answer from the helper.") end
  local ok, out = pcall(swap_fragments, proj, tl, payload(res, "k"))  -- only when the service exported something
  if ok then ok, out = pcall(render, proj, tl, dir, base) end
  if ok then
    printerr("PUBLISH_DONE\t" .. id .. "\t" .. out)
  else
    printerr("PUBLISH_FAIL\t" .. id .. "\t" .. clean(out))
  end
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
