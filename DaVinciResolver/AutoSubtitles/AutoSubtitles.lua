-- AutoSubtitles - DaVinci Resolve script (Workspace > Scripts > AutoSubtitles). Works in the free Resolve.
-- 1. Renders the whole timeline's audio to a WAV (audio-only render job, Deliver settings restored after).
-- 2. Asks PipelineService (AutoSubtitles module) (via an AUTOSUBS_REQ line in Resolve's log) to transcribe it
--    with faster-whisper; the answer comes back as marker files in the queue, read with MediaStorage:GetFileList.
-- 3. Builds one styled Text+ title per subtitle on a video track named "Subtitles" (old ones there are replaced).
-- Titles are created past the end of the timeline (InsertFusionTitleIntoTimeline is a ripple insert, so the
-- next title is inserted inside the previous one to cut it to length) and then moved into place with MoveItems.
-- Started by ChannelManager (Fusion RunScript) the global "resolve" may be missing: take it from bmd.
if not resolve then pcall(function() resolve = bmd.scriptapp("Resolve") end) end
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local DAVINCI = HOME .. SEP .. "Documents" .. SEP .. "DaVinci"
local QUEUE = DAVINCI .. SEP .. "Queue"
local APP = DAVINCI .. SEP .. "Plugins" .. SEP .. "AutoSubtitles"
local AUDIO = APP .. SEP .. "audio"
local SPACER = APP .. SEP .. "spacer.wav"  -- silent 3 min WAV made by the service (build area after the end)
local TRACK_NAME = "Subtitles"
local FILLER_TRACK = "TextFillers"  -- no subtitles over the clips of this track
local BATCH = 8                     -- titles built and moved per batch (a long insert chain crashed Resolve)
local WAIT_LIMIT = 3 * 3600

local function say(text)
  printerr("AUTOSUBS_MSG\t" .. tostring(text):gsub("[\r\n]+", "\t"))
end

local function info(text) -- information box (not an error)
  printerr("AUTOSUBS_INFO\t" .. tostring(text):gsub("[\r\n]+", "\t"))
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

-- Build area after the timeline end. Resolve keeps the playhead inside the timeline (at its end or its last frame),
-- and a ripple insert on the last frame would cut the user's last clips. So a silent spacer clip (made by the
-- service) is laid 1 s after the end on audio track 1: the timeline then reaches past the old end, titles are built
-- inside the spacer's span, where nothing of the user's lies, and everything after the old end is removed after.
local function add_spacer(proj, tl, fps)
  local old_end = tl:GetEndFrame()
  local mp = proj:GetMediaPool()
  local imported = mp:ImportMedia({ SPACER })
  local mpi = imported and imported[1]
  if not mpi then return nil, old_end, "Resolve could not import the spacer " .. SPACER end
  if tl:GetTrackCount("audio") < 1 then tl:AddTrack("audio", "stereo") end
  local placed = mp:AppendToTimeline({ { mediaPoolItem = mpi, mediaType = 2, trackIndex = 1,
    recordFrame = old_end + math.floor(fps + 0.5) } })
  if not placed or not placed[1] or tl:GetEndFrame() <= old_end + 60 * fps then
    pcall(function() mp:DeleteClips({ mpi }) end)
    return nil, old_end, "Could not lay the spacer after the timeline end."
  end
  return mpi, old_end
end

-- Removes everything that starts after old_end (built titles, their leftovers, spacer pieces) and the spacer clip.
local function remove_build_area(proj, tl, old_end, mpi)
  for _, kind in ipairs({ "video", "audio" }) do
    local junk = {}
    for ti = 1, tl:GetTrackCount(kind) do
      for _, x in ipairs(tl:GetItemListInTrack(kind, ti) or {}) do
        if x:GetStart() >= old_end then junk[#junk + 1] = x end
      end
    end
    if #junk > 0 then tl:DeleteClips(junk, false) end
  end
  if mpi then pcall(function() proj:GetMediaPool():DeleteClips({ mpi }) end) end
end

local function place(proj, tl, cues, st, fps, drop, t0, keep_tc)
  local track = subtitle_track(tl)
  local spacer, old_end, serr = add_spacer(proj, tl, fps)
  if not spacer then
    tl:SetCurrentTimecode(keep_tc)
    return say(serr)
  end
  -- Titles are built 2 s after the old end, inside the spacer's span.
  local stage0 = old_end + 2 * math.floor(fps + 0.5)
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
  -- Titles are built in batches of BATCH at the timeline end: each insert lands inside the previous title and cuts
  -- it to length, and every cut leaves a leftover piece (a copy of the Fusion comp) behind. With the whole list in
  -- one chain Resolve crashed after ~27 titles, so every batch is moved onto the Subtitles track and its leftovers
  -- are deleted before the next batch starts.
  local placed, failed = 0, 0
  -- Playhead to `at`; false when Resolve put it elsewhere (then nothing may be inserted there).
  local function seek(at)
    tl:SetCurrentTimecode(frame_tc(at, fps, drop))
    return tl:GetCurrentTimecode() == frame_tc(at, fps, drop), tl:GetCurrentTimecode()
  end
  local function fail(i, at, playhead, it, why)
    printerr(diag(tl, i, at, frame_tc(at, fps, drop), playhead, it, D, stage0))
    remove_build_area(proj, tl, old_end, spacer)
    tl:SetCurrentTimecode(keep_tc)
    return say(why .. " (subtitle " .. i .. "; " .. placed .. " placed before it). Details: AUTOSUBS_DIAG in ResolveDebug.txt.")
  end
  for first = 1, #cues, BATCH do
    pos, plan = stage0, {}
    for i = first, math.min(first + BATCH - 1, #cues) do
      local c = cues[i]
      local it, playhead, at_pos
      for attempt = 1, 4 do -- Resolve sometimes refuses an insert right after the previous one: wait and retry
        if attempt > 1 then wait(0.3 * attempt) end
        at_pos, playhead = seek(pos)
        if not at_pos then return fail(i, pos, playhead, nil, "The playhead did not reach the build area") end
        it = tl:InsertFusionTitleIntoTimeline("Text+")
        if it then break end
      end
      if not it or it:GetStart() ~= pos then return fail(i, pos, playhead, it, "Could not insert a Text+ title") end
      D = D or it:GetDuration()
      local d = math.max(1, math.min(c.e - c.s, D))
      plan[#plan + 1] = { start = c.s, dur = d, stage = pos, text = c.text }
      pos = pos + d
      wait(0.2) -- let Resolve settle between inserts
    end
    local at_pos, playhead = seek(pos) -- cuts the batch's last title
    if not at_pos then return fail(#plan, pos, playhead, nil, "The playhead did not reach the build area") end
    tl:InsertFusionTitleIntoTimeline("Text+")
    wait(0.3)

    local by_stage, junk = {}, {}
    for _, p in ipairs(plan) do by_stage[p.stage] = p end
    for _, x in ipairs(items_from(tl, stage0)) do
      local p = by_stage[x:GetStart()]
      if p and not p.item and x:GetDuration() == p.dur then p.item = x else junk[#junk + 1] = x end
    end
    if #junk > 0 then tl:DeleteClips(junk, false) end

    -- Playhead back to the user's position, so the viewer does not redraw the titles being edited.
    tl:SetCurrentTimecode(keep_tc)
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
    wait(0.5) -- a breath between batches
  end
  remove_build_area(proj, tl, old_end, spacer)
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

-- ---------- subtitle track (Resolve's own subtitles: one SRT import, no Fusion titles) ----------

-- 'cover_end|s-e,s-e' in seconds from the timeline start: cover frames and TextFillers clips get no subtitles
-- (the service filters the cues before it writes the SRT for the subtitle track).
local function blocked_spec(tl, fps, t0)
  local cover_end = t0
  local spans = {}
  for i = 1, tl:GetTrackCount("video") do
    local name = tl:GetTrackName("video", i)
    for _, x in ipairs(tl:GetItemListInTrack("video", i) or {}) do
      if name == "Cover" and x:GetStart() <= t0 then
        cover_end = math.max(cover_end, x:GetDuration() <= 2 * fps and x:GetEnd() or t0 + 1)
      elseif name == FILLER_TRACK then
        spans[#spans + 1] = string.format("%.3f-%.3f", (x:GetStart() - t0) / fps, (x:GetEnd() - t0) / fps)
      end
    end
  end
  return string.format("%.3f", (cover_end - t0) / fps) .. "|" .. table.concat(spans, ",")
end

-- Index of the subtitle track `name`; created (and named) when missing and create is true.
local function subtitle_track_index(tl, name, create)
  for i = 1, tl:GetTrackCount("subtitle") do
    if tl:GetTrackName("subtitle", i) == name then return i end
  end
  if not create or not tl:AddTrack("subtitle") then return nil end
  local n = tl:GetTrackCount("subtitle")
  tl:SetTrackName("subtitle", n, name)
  return n
end

-- Checks the subtitle settings against the plugin's settings and applies the plugin's values where they differ:
-- project subtitle limits (chars per line, max seconds per subtitle), the subtitle track (exists, named, on,
-- unlocked in "track" mode) and which of the two outputs is shown (the other one is switched off, never deleted).
-- Returns the subtitle track index and the list of corrections. Font and look of the subtitle track are not
-- reachable by Resolve's scripting API: they come from the track style in the Template project.
local function check_track_settings(proj, tl, name, limits, mode)
  local fixed, failed = {}, {}
  local cpl, dur = tostring(limits):match("^(%d+);([%d.]+)$")
  for key, want in pairs({ limitSubtitleCPL = cpl, limitSubtitleCaptionDurationSec = dur }) do
    local have = tostring((proj:GetSetting(key)) or "")
    if want and tonumber(have) ~= tonumber(want) then
      -- Counted as set only when the project reads it back (SetSetting can say true and keep the old value).
      if proj:SetSetting(key, want) and tonumber(tostring((proj:GetSetting(key)) or "")) == tonumber(want) then
        fixed[#fixed + 1] = key .. " " .. have .. " -> " .. want
      else
        failed[#failed + 1] = key .. " is " .. have .. ", could not set " .. want
      end
    end
  end
  local on_track = mode == "track"
  local had = false
  for i = 1, tl:GetTrackCount("subtitle") do if tl:GetTrackName("subtitle", i) == name then had = true end end
  local idx = subtitle_track_index(tl, name, on_track)
  if on_track and not idx then failed[#failed + 1] = "subtitle track " .. name .. " could not be created" end
  if idx and not had then fixed[#fixed + 1] = "subtitle track " .. name .. " created" end
  if idx then
    if (tl:GetIsTrackEnabled("subtitle", idx) and true or false) ~= on_track then
      tl:SetTrackEnable("subtitle", idx, on_track)
      fixed[#fixed + 1] = "subtitle track " .. name .. (on_track and " switched on" or " switched off")
    end
    if on_track and tl:GetIsTrackLocked("subtitle", idx) then
      tl:SetTrackLock("subtitle", idx, false)
      fixed[#fixed + 1] = "subtitle track " .. name .. " unlocked"
    end
  end
  for i = 1, tl:GetTrackCount("video") do -- Text+ subtitles: shown only in "textplus" mode
    if tl:GetTrackName("video", i) == TRACK_NAME and #(tl:GetItemListInTrack("video", i) or {}) > 0
        and (tl:GetIsTrackEnabled("video", i) and true or false) ~= not on_track then
      tl:SetTrackEnable("video", i, not on_track)
      fixed[#fixed + 1] = "Text+ track " .. TRACK_NAME .. (on_track and " switched off" or " switched on")
    end
  end
  return idx, fixed, failed
end

-- Report of the settings check: an error box only when something could not be set, else an information box.
local function report_settings(fixed, failed, prefix)
  if #failed > 0 then
    say((prefix or "") .. "Subtitle settings NOT applied: " .. table.concat(failed, "; ")
      .. (#fixed > 0 and ("\nCorrected: " .. table.concat(fixed, "; ")) or ""))
  elseif #fixed > 0 then
    info((prefix or "") .. "Subtitle settings corrected to the plugin's values: " .. table.concat(fixed, "; "))
  end
end

local function subtitle_items(tl, idx)
  return #(tl:GetItemListInTrack("subtitle", idx) or {})
end

-- The service's SRT onto the subtitle track from the timeline start; the old subtitles there are replaced.
local function place_track(proj, tl, idx, srt, first, fixed, failed) -- first = frame of the first subtitle
  if not idx then return say("Could not create the subtitle track. Add a subtitle track by hand and run again.") end
  if not srt or srt == "" then return say("No subtitles left after removing the cover and TextFillers parts.") end
  local old = tl:GetItemListInTrack("subtitle", idx) or {}
  if #old > 0 then tl:DeleteClips(old, false) end
  local mp = proj:GetMediaPool()
  local root = mp:GetRootFolder()
  local bin = nil
  for _, sub in ipairs(root:GetSubFolderList() or {}) do if sub:GetName() == "AutoSubtitles" then bin = sub end end
  bin = bin or mp:AddSubFolder(root, "AutoSubtitles") or root
  for _, clip in ipairs(bin:GetClipList() or {}) do -- the previous import of the same SRT
    if clip:GetClipProperty("File Path") == srt then pcall(function() mp:DeleteClips({ clip }) end) end
  end
  mp:SetCurrentFolder(bin)
  local imported = mp:ImportMedia({ srt })
  local mpi = imported and imported[1]
  if not mpi then return say("Resolve did not import the subtitles. Drag the SRT onto the subtitle track by hand:\n" .. srt) end
  local counts = {}
  for i = 1, tl:GetTrackCount("subtitle") do counts[i] = subtitle_items(tl, i) end
  pcall(function() return mp:AppendToTimeline({ { mediaPoolItem = mpi, recordFrame = first, trackIndex = idx } }) end)
  if subtitle_items(tl, idx) == 0 then
    for i = 1, tl:GetTrackCount("subtitle") do
      if i ~= idx and subtitle_items(tl, i) > (counts[i] or 0) then
        return say("The subtitles went to subtitle track " .. i .. " ('" .. tostring(tl:GetTrackName("subtitle", i))
          .. "') instead of '" .. tostring(tl:GetTrackName("subtitle", idx)) .. "'.")
      end
    end
    return say("The subtitles were saved, but did not get onto the timeline. Drag the SRT onto the subtitle track:\n" .. srt)
  end
  -- AppendToTimeline ignores recordFrame for subtitles and adds them at the end of the timeline: move them all so
  -- the first one starts at its own time (MoveItems keeps the others' spacing relative to the leftmost item).
  local items = tl:GetItemListInTrack("subtitle", idx) or {}
  local left = nil
  for _, x in ipairs(items) do if not left or x:GetStart() < left then left = x:GetStart() end end
  if left and left ~= first then
    if not tl:MoveItems(items, { startFrame = first }) then
      local back = nil
      for _, x in ipairs(tl:GetItemListInTrack("subtitle", idx) or {}) do
        if not back or x:GetStart() < back then back = x:GetStart() end
      end
      if back ~= first then
        return say("The subtitles were added at the end of the timeline and could not be moved to its start."
          .. " Select them all on '" .. tostring(tl:GetTrackName("subtitle", idx)) .. "' and drag them to the start.")
      end
    end
  end
  report_settings(fixed, failed, "Subtitles placed.\n")
end

-- ---------- one Fusion clip with all subtitles ("fusion" mode) ----------
-- One plain video clip (the service's black host video) goes straight onto the "Subtitles" video track at the
-- timeline start with AppendToTimeline - no ripple insert, nothing built after the end, no spacer. Its Fusion comp
-- ignores the picture: a transparent Background, then per subtitle a Text+ (the same style_tool as the Text+ titles,
-- so the look is exactly the same) merged on top, its Merge shown (Blend 1) only from the subtitle's start to end.
local function place_fusion(proj, tl, cues, st, fps, t0, host, fixed, failed)
  if not host or host == "" then return say("The service did not make the subtitle clip (see the service log).") end
  local track = subtitle_track(tl) -- the "Subtitles" video track, its old clips removed
  local mp = proj:GetMediaPool()
  local root = mp:GetRootFolder()
  local bin = nil
  for _, sub in ipairs(root:GetSubFolderList() or {}) do if sub:GetName() == "AutoSubtitles" then bin = sub end end
  bin = bin or mp:AddSubFolder(root, "AutoSubtitles") or root
  for _, clip in ipairs(bin:GetClipList() or {}) do -- the previous host clip of this timeline (the file is remade)
    if clip:GetClipProperty("File Path") == host then pcall(function() mp:DeleteClips({ clip }) end) end
  end
  mp:SetCurrentFolder(bin)
  local imported = mp:ImportMedia({ host })
  local mpi = imported and imported[1]
  if not mpi then return say("Resolve did not import the subtitle clip:\n" .. host) end
  local clip_fps = tonumber(tostring(mpi:GetClipProperty("FPS")):match("[%d.]+")) or fps
  local frames = tonumber(mpi:GetClipProperty("Frames") or "")
  if not frames or frames < 1 then
    local e = cues[#cues].e
    frames = math.floor(e * clip_fps / 1000 + 0.5) + math.floor(clip_fps / 2)
  end
  local placed = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = 0, endFrame = frames - 1, mediaType = 1,
    trackIndex = track, recordFrame = t0 } })
  local item = placed and placed[1]
  if not item then return say("Could not put the subtitle clip on the '" .. TRACK_NAME .. "' track.") end
  if item:GetStart() ~= t0 then
    pcall(function() tl:MoveItems({ item }, { startFrame = t0 }) end)
  end

  local comp = item:AddFusionComp() or item:GetFusionCompByIndex(1)
  if not comp then return say("Could not add a Fusion composition to the subtitle clip.") end
  local attrs = comp:GetAttrs() or {}
  local base = tonumber(attrs.COMPN_GlobalStart) or tonumber(attrs.COMPN_RenderStart) or 0
  local start = item:GetStart()
  comp:Lock()
  local bg = comp:AddTool("Background")
  bg:SetInput("TopLeftRed", 0); bg:SetInput("TopLeftGreen", 0); bg:SetInput("TopLeftBlue", 0)
  bg:SetInput("TopLeftAlpha", 0)
  -- The Edit page shows a clip's comp only when its MediaIn feeds the output (else it plays the raw clip - black):
  -- MediaIn goes in through a Merge with Blend 0, so it is connected but adds nothing to the transparent frame.
  local prev = bg
  local media_in = comp:FindToolByID("MediaIn")
  if media_in then
    local m0 = comp:AddTool("Merge")
    m0:ConnectInput("Background", bg)
    m0:ConnectInput("Foreground", media_in)
    m0:SetInput("Blend", 0)
    prev = m0
  end
  for _, c in ipairs(cues) do
    local fs = base + t0 + math.floor(c.s * fps / 1000 + 0.5) - start
    local fe = base + t0 + math.floor(c.e * fps / 1000 + 0.5) - start
    if fe > fs then
      local tp = comp:AddTool("TextPlus")
      style_tool(tp, st, c.text)
      local m = comp:AddTool("Merge")
      m:ConnectInput("Background", prev)
      m:ConnectInput("Foreground", tp)
      m:AddModifier("Blend", "BezierSpline")
      if fs - 1 >= base then m:SetInput("Blend", 0, fs - 1) end
      m:SetInput("Blend", 1, fs)
      m:SetInput("Blend", 1, fe - 1)
      m:SetInput("Blend", 0, fe)
      -- AddModifier leaves a key of its own (value 1 at the comp's current time, frame 0 here): without fixing it the
      -- subtitle fades in from that key up to its start and the subtitles pile up. Every other key gets the value the
      -- subtitle has there (0 outside it, 1 inside). SetKeyFrames(keys, true) does not replace the keys in Resolve.
      local out_ = m.Blend and m.Blend:GetConnectedOutput()
      local spline = out_ and out_:GetTool()
      for f, _ in pairs(spline and spline:GetKeyFrames() or {}) do
        if f ~= fs - 1 and f ~= fs and f ~= fe - 1 and f ~= fe then
          m:SetInput("Blend", (f > fs and f < fe) and 1 or 0, f)
        end
      end
      prev = m
    end
  end
  local out = comp:FindToolByID("MediaOut")
  if out then out:ConnectInput("Input", prev) end
  comp:Unlock()
  if not out then return say("The subtitle clip has no MediaOut node - the subtitles are not shown.") end
  report_settings(fixed, failed, "Subtitles placed.\n")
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
  local w = tonumber(tostring(tl:GetSetting("timelineResolutionWidth"))) or 1080
  local h = tonumber(tostring(tl:GetSetting("timelineResolutionHeight"))) or 1920
  printerr("AUTOSUBS_REQ\t" .. id .. "\tsubs\t" .. clean(proj:GetName()) .. "\t" .. clean(tl:GetName()) .. "\t" .. wav
    .. "\t" .. blocked_spec(tl, fps, t0) .. "\t" .. w .. ";" .. h .. ";" .. fps)
  local res = wait_answer(ms, id)
  if not res then return end
  local st = parse_style(payload(res, "s"))
  local cues = parse_cues(payload(res, "c"))
  local mode = payload(res, "m") or "textplus"
  local idx, fixed, failed = check_track_settings(proj, tl, payload(res, "n") or "SubtitlesVideo", payload(res, "l") or "", mode)
  if #cues == 0 then return end
  if mode == "track" then
    place_track(proj, tl, idx, payload(res, "f"), t0 + math.floor(cues[1].s * fps / 1000 + 0.5), fixed, failed)
  elseif mode == "fusion" then
    place_fusion(proj, tl, cues, st, fps, t0, payload(res, "h"), fixed, failed)
  else
    place(proj, tl, cues, st, fps, drop, t0, keep_tc)
    report_settings(fixed, failed)
  end
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
