-- AutoSubtitles - DaVinci Resolve script (Workspace > Scripts > AutoSubtitles). Works in the free Resolve.
-- 1. Renders the whole timeline's audio to a WAV (audio-only render job, Deliver settings restored after).
-- 2. Asks PipelineService (AutoSubtitles module) (via an AUTOSUBS_REQ line in Resolve's log) to transcribe it
--    with faster-whisper; the answer comes back as marker files in the queue, read with MediaStorage:GetFileList.
-- 3. Builds one styled Text+ title per subtitle on a video track named "Subtitles" (old ones there are replaced).
-- Titles are created past the end of the timeline (InsertFusionTitleIntoTimeline is a ripple insert, so the
-- next title is inserted inside the previous one to cut it to length) and then moved into place with MoveItems.
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local DAVINCI = HOME .. SEP .. "Documents" .. SEP .. "DaVinci"
local QUEUE = DAVINCI .. SEP .. "Queue"
local APP = DAVINCI .. SEP .. "Plugins" .. SEP .. "AutoSubtitles"
local AUDIO = APP .. SEP .. "audio"
local TRACK_NAME = "Subtitles"
local FILLER_TRACK = "TextFillers"  -- no subtitles over the clips of this track
local WAIT_LIMIT = 3 * 3600

local function say(text)
  printerr("AUTOSUBS_MSG\t" .. tostring(text):gsub("[\r\n]+", "\t"))
end

local function clean(s)
  return (tostring(s or ""):gsub("[\t\r\n]", " "))
end

-- Names (without ".wav") of queue markers starting with prefix, prefix stripped.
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
      print("AutoSubtitles: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
      return nil
    end
    if os.time() - started > WAIT_LIMIT then return nil end
  end
end

-- Concatenated, decoded payload of one kind ("s" = style, "c" = cues).
local function payload(res, kind)
  local parts, count = {}, 0
  for _, m in ipairs(res) do
    local k, n, chunk = m:match("^(%a)(%d%d%d%d)_(.*)$")
    if k == kind then parts[tonumber(n) + 1] = chunk; count = count + 1 end
  end
  for i = 1, count do if not parts[i] then return nil end end
  return decode(table.concat(parts))
end

local function parse_style(s)
  local st = {}
  for k, v in (s or ""):gmatch("([%w_]+)=([^;]*)") do st[k] = v end
  return st
end

local function parse_cues(s)
  local cues = {}
  for rec in ((s or "") .. "\31"):gmatch("(.-)\31") do
    local a, b, text = rec:match("^(%d+)\30(%d+)\30(.*)$")
    if a then cues[#cues + 1] = { s = tonumber(a), e = tonumber(b), text = text } end
  end
  return cues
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

local function rgb(hex)
  hex = tostring(hex or "FFFFFF"):gsub("#", "")
  return (tonumber(hex:sub(1, 2), 16) or 255) / 255, (tonumber(hex:sub(3, 4), 16) or 255) / 255,
    (tonumber(hex:sub(5, 6), 16) or 255) / 255
end

local function num(v, d) return tonumber(v) or d end

-- Applies the helper's style to a Text+ tool; text = nil keeps the current text.
local function style_tool(tp, st, text)
  if text then tp:SetInput("StyledText", text) end
  tp:SetInput("Font", st.font or "Arial")
  tp:SetInput("Style", st.font_style or "Bold")
  tp:SetInput("Size", num(st.size, 0.082))
  tp:SetInput("Center", { 0.5, num(st.pos_y, 0.25) })
  local r, g, b = rgb(st.text_color)
  tp:SetInput("Red1", r); tp:SetInput("Green1", g); tp:SetInput("Blue1", b); tp:SetInput("Alpha1", 1)
  local ow = num(st.outline, 0)
  tp:SetInput("Enabled2", ow > 0 and 1 or 0)
  if ow > 0 then
    r, g, b = rgb(st.outline_color)
    tp:SetInput("ElementShape2", 1)
    tp:SetInput("Thickness2", ow)
    tp:SetInput("Red2", r); tp:SetInput("Green2", g); tp:SetInput("Blue2", b); tp:SetInput("Alpha2", 1)
  end
  local box = st.box == "1"
  tp:SetInput("Enabled3", box and 1 or 0)
  if box then
    r, g, b = rgb(st.box_color or "000000")
    tp:SetInput("ElementShape3", 2) -- border fill
    tp:SetInput("Level3", 1)        -- one box per line
    tp:SetInput("Offset3", { 0, 0 })
    tp:SetInput("Red3", r); tp:SetInput("Green3", g); tp:SetInput("Blue3", b); tp:SetInput("Alpha3", 1)
    tp:SetInput("Opacity3", num(st.box_opacity, 1))
    tp:SetInput("ExtendHorizontal3", num(st.box_pad_x, 0.012))
    tp:SetInput("ExtendVertical3", num(st.box_pad_y, 0.006))
    tp:SetInput("Round3", num(st.box_round, 0))
  end
  tp:SetInput("Enabled4", 0)
end

local function style_item(item, st, text)
  local comp = item:GetFusionCompByIndex(1)
  local tp = comp and comp:FindToolByID("TextPlus")
  if not tp then return false end
  comp:Lock()
  style_tool(tp, st, text)
  comp:Unlock()
  return true
end

local function subtitle_track(tl)
  for i = 1, tl:GetTrackCount("video") do
    if tl:GetTrackName("video", i) == TRACK_NAME then
      local old = tl:GetItemListInTrack("video", i) or {}
      if #old > 0 then tl:DeleteClips(old, false) end
      return i
    end
  end
  tl:AddTrack("video")
  local n = tl:GetTrackCount("video")
  tl:SetTrackName("video", n, TRACK_NAME)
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

-- One log line describing a failed title insert (page, playhead, what came back, every video track).
local function diag(tl, i, pos, want_tc, playhead, it, D, stage0)
  local parts = { "AUTOSUBS_DIAG", "cue=" .. i, "pos=" .. pos, "want=" .. tostring(want_tc),
    -- (call()) keeps one value: a Resolve call that returns nothing would make tostring() fail.
    "playhead=" .. tostring(playhead), "page=" .. tostring((resolve:GetCurrentPage())),
    "D=" .. tostring(D), "stage0=" .. tostring(stage0), "end=" .. tostring((tl:GetEndFrame())) }
  if it then
    local ok, kind, idx = pcall(function() return it:GetTrackTypeAndIndex() end)
    if ok and type(kind) == "table" then kind, idx = kind[1], kind[2] end
    parts[#parts + 1] = string.format("got=start %s dur %s track %s/%s", tostring((it:GetStart())), tostring((it:GetDuration())),
      tostring(kind), tostring(idx))
  else
    parts[#parts + 1] = "got=nil"
  end
  for t = 1, tl:GetTrackCount("video") do
    local here = 0
    for _, x in ipairs(tl:GetItemListInTrack("video", t) or {}) do
      if x:GetStart() <= pos and x:GetEnd() > pos then here = here + 1 end
    end
    parts[#parts + 1] = string.format("V%d=%s lock=%s on=%s items=%d atpos=%d", t, tostring((tl:GetTrackName("video", t))),
      tostring((tl:GetIsTrackLocked("video", t))), tostring((tl:GetIsTrackEnabled("video", t))),
      #(tl:GetItemListInTrack("video", t) or {}), here)
  end
  return table.concat(parts, "\t")
end

local function place(tl, cues, st, fps, drop, t0, keep_tc)
  local track = subtitle_track(tl)
  local stage0 = tl:GetEndFrame() + math.floor(fps * 10)
  local pos, plan, D = stage0, {}, nil
  -- Keep only the YouTube cover frame(s) free of subtitles - they become the thumbnail. A title on the
  -- "Cover" track that starts at the timeline start but runs longer than 2 s is a label shown over the
  -- video, not the cover: only its first frame is kept free, subtitles run under the rest of it.
  local cover_end = t0
  for i = 1, tl:GetTrackCount("video") do
    if tl:GetTrackName("video", i) == "Cover" then
      for _, x in ipairs(tl:GetItemListInTrack("video", i) or {}) do
        if x:GetStart() <= t0 then
          local free = x:GetDuration() <= 2 * fps and x:GetEnd() or t0 + 1
          cover_end = math.max(cover_end, free)
        end
      end
    end
  end
  -- No subtitles while a clip lies on the TextFillers track (a text slide is on screen).
  local blocked = {}
  for i = 1, tl:GetTrackCount("video") do
    if tl:GetTrackName("video", i) == FILLER_TRACK then
      for _, x in ipairs(tl:GetItemListInTrack("video", i) or {}) do
        blocked[#blocked + 1] = { x:GetStart(), x:GetEnd() }
      end
    end
  end
  local kept = {}
  for _, c in ipairs(cues) do
    local s = t0 + math.floor(c.s * fps / 1000 + 0.5)
    local e = t0 + math.floor(c.e * fps / 1000 + 0.5)
    if s < cover_end then s = cover_end end
    -- A cue cut by a TextFillers clip keeps its longest free part (the text is not shown twice).
    local pieces = { { s, e } }
    for _, b in ipairs(blocked) do
      local next_pieces = {}
      for _, p in ipairs(pieces) do
        if b[2] <= p[1] or b[1] >= p[2] then
          next_pieces[#next_pieces + 1] = p
        else
          if b[1] > p[1] then next_pieces[#next_pieces + 1] = { p[1], b[1] } end
          if b[2] < p[2] then next_pieces[#next_pieces + 1] = { b[2], p[2] } end
        end
      end
      pieces = next_pieces
    end
    local best = nil
    for _, p in ipairs(pieces) do
      if not best or p[2] - p[1] > best[2] - best[1] then best = p end
    end
    if best and best[2] > best[1] then kept[#kept + 1] = { s = best[1], e = best[2], text = c.text } end
  end
  cues = kept
  -- Contiguous titles past the end; each insert lands inside the previous title and cuts it to length.
  for i, c in ipairs(cues) do
    local it, playhead
    for attempt = 1, 4 do -- Resolve sometimes refuses an insert right after the previous one: wait and retry
      if attempt > 1 then wait(0.3 * attempt) end
      tl:SetCurrentTimecode(frame_tc(pos, fps, drop))
      playhead = tl:GetCurrentTimecode()
      it = tl:InsertFusionTitleIntoTimeline("Text+")
      if it then break end
    end
    if not it or it:GetStart() ~= pos then
      printerr(diag(tl, i, pos, frame_tc(pos, fps, drop), playhead, it, D, stage0))
      local junk = items_from(tl, stage0)
      if #junk > 0 then tl:DeleteClips(junk, false) end
      tl:SetCurrentTimecode(keep_tc)
      return say("Could not insert a Text+ title (subtitle " .. i .. "). Details: AUTOSUBS_DIAG in ResolveDebug.txt.")
    end
    D = D or it:GetDuration()
    local s, e = c.s, c.e
    local d = math.max(1, math.min(e - s, D))
    plan[i] = { start = s, dur = d, stage = pos, text = c.text }
    pos = pos + d
  end
  tl:SetCurrentTimecode(frame_tc(pos, fps, drop)) -- cuts the last title
  tl:InsertFusionTitleIntoTimeline("Text+")

  local by_stage, junk = {}, {}
  for _, p in ipairs(plan) do by_stage[p.stage] = p end
  for _, x in ipairs(items_from(tl, stage0)) do
    local p = by_stage[x:GetStart()]
    if p and not p.item and x:GetDuration() == p.dur then p.item = x else junk[#junk + 1] = x end
  end
  if #junk > 0 then tl:DeleteClips(junk, false) end

  local placed, failed = 0, 0
  for _, p in ipairs(plan) do
    if p.item then
      style_item(p.item, st, p.text)
      if tl:MoveItems({ p.item }, { trackIndex = track, startFrame = p.start }) then
        placed = placed + 1
      else
        failed = failed + 1
      end
    else
      failed = failed + 1
    end
  end
  local left = items_from(tl, stage0)
  if #left > 0 then tl:DeleteClips(left, false) end
  tl:SetCurrentTimecode(keep_tc)
  if failed > 0 then say(placed .. " subtitles placed, " .. failed .. " could not be placed.") end
end

local function render_audio(proj, id)
  if proj:IsRenderingInProgress() then return nil, "Resolve is already rendering - try again when it finishes." end
  local page = resolve:GetCurrentPage()
  local prev = proj:GetCurrentRenderFormatAndCodec() or {}
  local prev_mode = proj:GetCurrentRenderMode()
  -- Resolve sometimes refuses the job right after timeline edits (deleted titles etc.):
  -- do it from the Deliver page, check every step and retry a few times.
  local status, step = {}, "?"
  for attempt = 1, 4 do
    if attempt > 1 then wait(1.5) end
    resolve:OpenPage("deliver")
    wait(0.3)
    proj:SetCurrentRenderMode(1)
    proj:SetCurrentRenderFormatAndCodec("mp4", "H264")
    local name = attempt == 1 and id or (id .. "_" .. attempt)
    local ok = proj:SetRenderSettings({
      SelectAllFrames = true, TargetDir = AUDIO, CustomName = name,
      ExportVideo = false, ExportAudio = true,
      AudioFormat = "wav", AudioCodec = "lpcm", AudioBitDepth = 16, AudioSampleRate = 48000,
    })
    local job = ok and proj:AddRenderJob() or nil
    status, step = {}, not ok and "render settings rejected" or not job and "render job not added" or "render did not start"
    if job and proj:StartRendering(job) then
      wait(0.5)
      while proj:IsRenderingInProgress() do wait(0.25) end
      status = proj:GetRenderJobStatus(job) or {}
      step = "render status " .. tostring(status.JobStatus) .. " " .. tostring(status.Error or "")
    end
    if job then proj:DeleteRenderJob(job) end
    if status.JobStatus == "Complete" then id = name; break end
  end
  -- Put the Deliver page back the way it was (video export on, previous format).
  proj:SetRenderSettings({ ExportVideo = true, ExportAudio = true, SelectAllFrames = true })
  if prev.format and prev.codec and prev.format ~= "" then proj:SetCurrentRenderFormatAndCodec(prev.format, prev.codec) end
  if prev_mode then proj:SetCurrentRenderMode(prev_mode) end
  if page then resolve:OpenPage(page) end
  if status.JobStatus ~= "Complete" then
    return nil, "Audio render failed after 4 tries (" .. step .. ")."
  end
  return AUDIO .. SEP .. id .. ".wav"
end

local function main()
  local proj = resolve:GetProjectManager():GetCurrentProject()
  local tl = proj and proj:GetCurrentTimeline()
  if not tl then return say("Open a timeline first.") end
  local fps = tonumber(tostring(tl:GetSetting("timelineFrameRate")):match("[%d.]+")) or 25
  local drop = tostring(tl:GetSetting("timelineDropFrameTimecode")) == "1"
  local t0 = tl:GetStartFrame()
  local ms = resolve:GetMediaStorage()
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  local keep_tc = tl:GetCurrentTimecode()

  local wav, err = render_audio(proj, id)
  tl:SetCurrentTimecode(keep_tc)
  if not wav then return say(err) end
  printerr("AUTOSUBS_REQ\t" .. id .. "\tsubs\t" .. clean(proj:GetName()) .. "\t" .. clean(tl:GetName()) .. "\t" .. wav)
  local res = wait_answer(ms, id)
  if not res then return end
  local st = parse_style(payload(res, "s"))
  local cues = parse_cues(payload(res, "c"))
  if #cues == 0 then return end
  place(tl, cues, st, fps, drop, t0, keep_tc)
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
