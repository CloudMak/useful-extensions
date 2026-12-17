-- VideoLocalizer - DaVinci Resolve script (Workspace > Scripts > ProductionPipeline > VideoLocalizer). Free Resolve.
-- Run it on the episode's main timeline (Timeline_Ru). It sends every clip of every track to PipelineService
-- (LOC_REQ); the service window asks for the language, translates and voices everything (FishVoiceover,
-- ClipDubber) and answers with the plan of Timeline_<Lang>. This script then:
--   deletes the old Timeline_<Lang> (only when the user confirmed it in the window), duplicates the main timeline
--   (tracks, names, settings) and empties it; places the media clips (copied picture, quieter original speech,
--   translated narrator audio with its text marker, dubs on SourceFragmentsTranslation); makes the labels and text
--   slides as copies of the main timeline's Text+ (new text for the slides); the cover on Cover; subtitles on
--   Subtitles (not over the cover frames and the TextFillers clips). Then it reports LOC_DONE.
-- Started by ChannelManager (Fusion RunScript) the global "resolve" may be missing: take it from bmd.
if not resolve then pcall(function() resolve = bmd.scriptapp("Resolve") end) end
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local QUEUE = HOME .. SEP .. "Documents" .. SEP .. "DaVinci" .. SEP .. "Queue"
local PREFIX = "LOC"
local BIN_NAME = "VideoLocalizer"
local WAIT_LIMIT = 6 * 3600

local function clean(s) return (tostring(s or ""):gsub("[\t\r\n]", " ")) end
local function say(text) printerr(PREFIX .. "_MSG\t" .. tostring(text):gsub("[\r\n]+", "\t")) end
local function num(v, d) return tonumber(tostring(v or ""):match("-?[%d.]+")) or d end

local function encode(s)
  return (tostring(s or ""):gsub("[^%w ._()-]", function(c) return string.format("%%%02X", c:byte()) end))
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
      print("VideoLocalizer: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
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

local function rows_of(text)
  local rows = {}
  for _, rec in ipairs(split(text or "", "\31")) do
    if rec ~= "" then rows[#rows + 1] = split(rec, "\30") end
  end
  return rows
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

-- ---------------------------------------------------------------- the main timeline -> request

local function source_in(item, clip_fps)
  local ok, t = pcall(function() return item:GetSourceStartTime() end)
  if ok and tonumber(t) then return tonumber(t) end
  ok, t = pcall(function() return item:GetSourceStartFrame() end)
  if ok and tonumber(t) then return tonumber(t) / clip_fps end
  return (tonumber(item:GetLeftOffset()) or 0) / clip_fps
end

local function text_tool(item)
  local ok, comp = pcall(function() return item:GetFusionCompByIndex(1) end)
  if not ok or not comp then return nil, nil end
  return comp, comp:FindToolByID("TextPlus")
end

local function item_text(item)
  local _, tp = text_tool(item)
  if not tp then return "" end
  local ok, t = pcall(function() return tp:GetInput("StyledText") end)
  return ok and tostring(t or "") or ""
end

-- Voiced text of a FishVoiceover clip: its marker named "text" (else the first marker with notes).
local function marker_text(item)
  local ok, ms = pcall(function() return item:GetMarkers() end)
  if not ok or type(ms) ~= "table" then return "" end
  local first = ""
  for _, m in pairs(ms) do
    if type(m) == "table" and m.note and m.note ~= "" then
      if m.name == "text" then return m.note end
      if first == "" then first = m.note end
    end
  end
  return first
end

local function enabled(item)
  local ok, v = pcall(function() return item:GetClipEnabled() end)
  if ok and v == false then return "0" end
  return "1"
end

-- "kind,track_index,enc_track,start,end,enc_path,src_in,clip_fps,enabled,enc_text,enc_marker;..."
local function describe(tl, fps)
  local recs = {}
  for _, kind in ipairs({ "video", "audio" }) do
    for i = 1, tl:GetTrackCount(kind) do
      local name = tl:GetTrackName(kind, i) or ""
      for _, it in ipairs(tl:GetItemListInTrack(kind, i) or {}) do
        local mpi = it:GetMediaPoolItem()
        local path = mpi and mpi:GetClipProperty("File Path") or ""
        local cf = mpi and num(mpi:GetClipProperty("FPS"), fps) or fps
        local text = kind == "video" and path == "" and item_text(it) or ""
        local mark = kind == "audio" and marker_text(it) or ""
        recs[#recs + 1] = string.format("%s,%d,%s,%d,%d,%s,%.4f,%.3f,%s,%s,%s", kind == "video" and "V" or "A", i,
          encode(name), it:GetStart(), it:GetEnd(), encode(path), path ~= "" and source_in(it, cf) or 0, cf,
          enabled(it), encode(text), encode(mark))
      end
    end
  end
  return table.concat(recs, ";")
end

local function timeline_names(proj)
  local out = {}
  for i = 1, proj:GetTimelineCount() do
    local t = proj:GetTimelineByIndex(i)
    if t then out[#out + 1] = encode(t:GetName()) end
  end
  return table.concat(out, ";")
end

-- ---------------------------------------------------------------- building Timeline_<Lang>

local function find_timeline(proj, name)
  for i = 1, proj:GetTimelineCount() do
    local t = proj:GetTimelineByIndex(i)
    if t and t:GetName() == name then return t end
  end
  return nil
end

local function find_track(tl, kind, name)
  for i = 1, tl:GetTrackCount(kind) do
    if tl:GetTrackName(kind, i) == name then return i end
  end
  if kind == "audio" then tl:AddTrack("audio", "stereo") else tl:AddTrack(kind) end
  local n = tl:GetTrackCount(kind)
  tl:SetTrackName(kind, n, name)
  return n
end

local function find_item(tl, kind, name, start)
  for i = 1, tl:GetTrackCount(kind) do
    if tl:GetTrackName(kind, i) == name then
      for _, it in ipairs(tl:GetItemListInTrack(kind, i) or {}) do
        if it:GetStart() == start then return it end
      end
    end
  end
  return nil
end

-- A copy of the main timeline with every clip removed (keeps the tracks, their names and the settings).
local function new_timeline(proj, src, name)
  local mp = proj:GetMediaPool()
  local ok, tl = pcall(function() return src:DuplicateTimeline(name) end)
  if ok and tl then
    for _, kind in ipairs({ "video", "audio", "subtitle" }) do
      for i = 1, tl:GetTrackCount(kind) do
        local items = tl:GetItemListInTrack(kind, i) or {}
        if #items > 0 then tl:DeleteClips(items, false) end
      end
    end
    pcall(function() tl:DeleteMarkerByColor("All") end)
  else
    tl = mp:CreateEmptyTimeline(name)
    if not tl then return nil end
    for _, kind in ipairs({ "video", "audio" }) do
      for i = 1, src:GetTrackCount(kind) do find_track(tl, kind, src:GetTrackName(kind, i)) end
    end
  end
  proj:SetCurrentTimeline(tl)
  return tl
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
  local it
  for attempt = 1, 4 do -- Resolve sometimes refuses an insert right after the previous one: wait and retry
    if attempt > 1 then wait(0.3 * attempt) end
    tl:SetCurrentTimecode(frame_tc(stage, fps, drop))
    -- Resolve may stop the playhead on the last frame instead of the end: an insert there would cut the last
    -- clips, so nothing is inserted unless the playhead is exactly at the end.
    if tl:GetCurrentTimecode() ~= frame_tc(stage, fps, drop) then return nil end
    it = tl:InsertFusionTitleIntoTimeline("Text+")
    if it then break end
  end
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

-- Text+ over [s, e) on track: consecutive pieces (a title is at most the standard title length); apply(tool).
local function put_title(tl, fps, drop, track, s, e, apply)
  local pos = s
  while pos < e do
    local item = make_title(tl, fps, drop, e - pos)
    if not item then return false end
    local d = item:GetDuration()
    local comp, tp = text_tool(item)
    if tp then
      comp:Lock()
      apply(tp, comp)
      comp:Unlock()
    end
    if not tl:MoveItems({ item }, { trackIndex = track, startFrame = pos }) then
      tl:DeleteClips({ item }, false)
      return false
    end
    pos = pos + d
  end
  return true
end

-- Inputs that describe the image / the tool, not the look of the text: copying them from another title broke the
-- new title's composition (render: "The Fusion composition ... could not be processed", log: "No frame available
-- for MediaOut1"). The new Text+ keeps its own values for these.
local NOT_COPIED = { Width = true, Height = true, UseFrameFormatSettings = true, Depth = true, PixelAspect = true,
  ImageOrigin = true, GlobalIn = true, GlobalOut = true, Comments = true, FrameRenderScript = true,
  StartRenderScripts = true, EndRenderScripts = true, StartRenderScript = true, EndRenderScript = true,
  EffectMask = true, Blend = true, ProcessWhenBlendIs00 = true, ApplyMaskInverted = true, MultiplyByMask = true,
  FitMask = true, MaskChannel = true, MaskLow = true, MaskHigh = true, ApplyMode = true }

local function read_inputs(item)
  local _, tp = text_tool(item)
  local out = {}
  if not tp then return out end
  for _, inp in pairs(tp:GetInputList() or {}) do
    local ok, idn = pcall(function() return inp:GetAttrs().INPS_ID end)
    if ok and idn and not NOT_COPIED[idn] then
      local v = tp:GetInput(idn)
      if v ~= nil then out[#out + 1] = { idn, v } end
    end
  end
  return out
end

-- A TextFiller slide's whole-frame background: a Background tool merged under the Text+ in the title's comp.
-- Returns {r, g, b, a} of the reference title, or nil when it has none.
local function read_background(item)
  local comp = select(1, text_tool(item))
  if not comp then return nil end
  local ok, bg = pcall(function() return comp:FindToolByID("Background") end)
  if not ok or not bg then return nil end
  return { bg:GetInput("TopLeftRed") or 0, bg:GetInput("TopLeftGreen") or 0, bg:GetInput("TopLeftBlue") or 0,
    bg:GetInput("TopLeftAlpha") or 1 }
end

-- Same tool chain as TextFiller: Background -> Merge.Background, Text+ -> Merge.Foreground, Merge -> MediaOut.
local function full_background(comp, tp, c)
  local ok, done = pcall(function()
    local out = comp:FindToolByID("MediaOut")
    if not out then return false end
    local bg = comp:AddTool("Background", -32768, -32768)
    local mg = comp:AddTool("Merge", -32768, -32768)
    if not bg or not mg then return false end
    bg:SetInput("UseFrameFormatSettings", 1)
    bg:SetInput("Type", "Solid")
    bg:SetInput("TopLeftRed", c[1]); bg:SetInput("TopLeftGreen", c[2]); bg:SetInput("TopLeftBlue", c[3])
    bg:SetInput("TopLeftAlpha", c[4])
    mg:ConnectInput("Background", bg)
    mg:ConnectInput("Foreground", tp)
    out:ConnectInput("Input", mg)
    return true
  end)
  return ok and done
end

local function rgb(hex)
  hex = tostring(hex or "FFFFFF"):gsub("#", "")
  return (tonumber(hex:sub(1, 2), 16) or 255) / 255, (tonumber(hex:sub(3, 4), 16) or 255) / 255,
    (tonumber(hex:sub(5, 6), 16) or 255) / 255
end

-- AutoSubtitles / YoutubeCover style string -> Text+ inputs.
local function style_tool(tp, st, text)
  tp:SetInput("StyledText", text)
  tp:SetInput("Font", st.font or "Arial")
  tp:SetInput("Style", st.font_style or "Bold")
  tp:SetInput("Size", num(st.size, 0.08))
  if st.line_spacing then tp:SetInput("LineSpacing", num(st.line_spacing, 1.0)) end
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
    tp:SetInput("ElementShape3", 2)
    tp:SetInput("Level3", 1)
    tp:SetInput("Offset3", { 0, 0 })
    tp:SetInput("Red3", r); tp:SetInput("Green3", g); tp:SetInput("Blue3", b); tp:SetInput("Alpha3", 1)
    tp:SetInput("Opacity3", num(st.box_opacity, 1))
    tp:SetInput("ExtendHorizontal3", num(st.box_pad_x, 0.012))
    tp:SetInput("ExtendVertical3", num(st.box_pad_y, 0.006))
    tp:SetInput("Round3", num(st.box_round, 0))
  end
  tp:SetInput("Enabled4", 0)
end

local function parse_style(s)
  local st = {}
  for k, v in (s or ""):gmatch("([%w_]+)=([^;]*)") do st[k] = v end
  return st
end

local function get_bin(mp)
  local root = mp:GetRootFolder()
  for _, sub in ipairs(root:GetSubFolderList() or {}) do
    if sub:GetName() == BIN_NAME then return sub end
  end
  return mp:AddSubFolder(root, BIN_NAME) or root
end

-- rows: kind, track, path, src_in_sec, src_out_sec, record_frame, marker_name, marker_note, marker_color
local function place_media(proj, tl, rows, shift, fps, shared)
  local mp = proj:GetMediaPool()
  mp:SetCurrentFolder(get_bin(mp))
  local pool, placed, failed, replaced = {}, 0, {}, 0
  local filler_end = nil  -- VideoFillers pieces go back to back (no black frame from frame-rate rounding)
  local function media(path)
    if pool[path] == nil then
      local imported = mp:ImportMedia({ path })
      pool[path] = imported and imported[1] or false
    end
    return pool[path]
  end
  -- A VideoFillers piece Resolve refused: the same place from the start of a shared filler long enough for it
  -- (shared = {{path, seconds}, ...}, longest first; the refused file itself is tried last).
  local next_shared = 0
  local function shared_fill(rec, span, refused)
    local idx = find_track(tl, "video", "VideoFillers")
    for k = 1, #shared do
      local cand = shared[(next_shared + k - 1) % #shared + 1]
      if cand[1] ~= refused and (tonumber(cand[2]) or 0) * fps >= span + 3 then
        local mpi = media(cand[1])
        if mpi then
          local cf = num(mpi:GetClipProperty("FPS"), fps)
          local n = math.max(1, math.floor(span * cf / fps + 0.5))
          local res = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = 0, endFrame = n - 1, mediaType = 1,
            trackIndex = idx, recordFrame = rec } })
          if res and res[1] then
            next_shared = (next_shared + k) % #shared
            return res[1]
          end
        end
      end
    end
    return nil
  end
  for _, r in ipairs(rows) do
    local mtype, track, path = tonumber(r[1]), r[2], r[3]
    local s_in, s_out, rec = tonumber(r[4]) or 0, tonumber(r[5]) or 0, (tonumber(r[6]) or 0) + shift
    local mpi = media(path)
    local filler = mtype == 1 and track == "VideoFillers"
    local done = false
    if mpi then
      local cf = num(mpi:GetClipProperty("FPS"), fps)
      local first = math.floor(s_in * cf + 0.5)
      local frames = math.max(1, math.floor((s_out - s_in) * cf + 0.5))
      if filler then
        local target_end = rec + math.floor((s_out - s_in) * fps + 0.5)
        if filler_end and math.abs(filler_end - rec) <= 3 then rec = filler_end end
        frames = math.max(1, math.floor((target_end - rec) * cf / fps + 0.5))
        local total = tonumber(mpi:GetClipProperty("Frames") or "")
        if total and total > 0 and first + frames > total then first = math.max(0, total - frames) end
      end
      local idx = find_track(tl, mtype == 1 and "video" or "audio", track)
      local res = mp:AppendToTimeline({ { mediaPoolItem = mpi, startFrame = first, endFrame = first + frames - 1,
        mediaType = mtype, trackIndex = idx, recordFrame = rec } })
      if res and res[1] and filler then filler_end = res[1]:GetEnd() end
      if res and res[1] then
        placed, done = placed + 1, true
        if r[7] and r[7] ~= "" then res[1]:AddMarker(0, r[9] ~= "" and r[9] or "Blue", r[7], r[8] or "", 1) end
      end
    end
    if not done and filler then
      if filler_end and math.abs(filler_end - rec) <= 3 then rec = filler_end end
      local item = shared_fill(rec, math.max(1, math.floor((s_out - s_in) * fps + 0.5)), path)
      if item then
        filler_end, placed, replaced, done = item:GetEnd(), placed + 1, replaced + 1, true
      end
    end
    if not done then failed[#failed + 1] = (mpi and (track .. ": ") or "import: ") .. path end
  end
  return placed, failed, replaced
end

-- rows: track, start, end, ref_track, ref_start, text ("" = keep the original text)
local function place_copies(src, tl, rows, shift, fps, drop)
  local done, failed = 0, 0
  local cache = {}
  for _, r in ipairs(rows) do
    local key = r[4] .. "@" .. r[5]
    if not cache[key] then
      local ref = find_item(src, "video", r[4], tonumber(r[5]))
      cache[key] = { inputs = ref and read_inputs(ref) or {}, bg = ref and read_background(ref) or nil }
    end
    local inputs, bg, text = cache[key].inputs, cache[key].bg, r[6] or ""
    local track = find_track(tl, "video", r[1])
    local ok = put_title(tl, fps, drop, track, tonumber(r[2]) + shift, tonumber(r[3]) + shift, function(tp, comp)
      for _, kv in ipairs(inputs) do pcall(function() tp:SetInput(kv[1], kv[2]) end) end
      if text ~= "" then tp:SetInput("StyledText", text) end
      if bg then full_background(comp, tp, bg) end
    end)
    if ok then done = done + 1 else failed = failed + 1 end
  end
  return done, failed
end

local function place_subtitles(tl, cues, st, fps, drop, t0, cover_end)
  local track = find_track(tl, "video", "Subtitles")
  local blocked = {}
  for i = 1, tl:GetTrackCount("video") do
    if tl:GetTrackName("video", i) == "TextFillers" then
      for _, x in ipairs(tl:GetItemListInTrack("video", i) or {}) do blocked[#blocked + 1] = { x:GetStart(), x:GetEnd() } end
    end
  end
  local done = 0
  for _, c in ipairs(cues) do
    local s, e = c.s, c.e
    if s < cover_end then s = cover_end end
    -- A cue cut by a TextFillers clip keeps its longest free part (the text is not shown twice).
    local pieces = { { s, e } }
    for _, b in ipairs(blocked) do
      local nxt = {}
      for _, p in ipairs(pieces) do
        if b[2] <= p[1] or b[1] >= p[2] then nxt[#nxt + 1] = p
        else
          if b[1] > p[1] then nxt[#nxt + 1] = { p[1], b[1] } end
          if b[2] < p[2] then nxt[#nxt + 1] = { b[2], p[2] } end
        end
      end
      pieces = nxt
    end
    local best = nil
    for _, p in ipairs(pieces) do if not best or p[2] - p[1] > best[2] - best[1] then best = p end end
    if best and best[2] > best[1] then
      if put_title(tl, fps, drop, track, best[1], best[2], function(tp) style_tool(tp, st, c.text) end) then
        done = done + 1
      end
    end
  end
  return done
end

local function main()
  local pm = resolve:GetProjectManager()
  local proj = pm:GetCurrentProject()
  local src = proj and proj:GetCurrentTimeline()
  if not src then return say("Open the episode's main timeline first.") end
  local fps = num(src:GetSetting("timelineFrameRate"), 25)
  local drop = tostring(src:GetSetting("timelineDropFrameTimecode")) == "1"
  local t0 = src:GetStartFrame()
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr(table.concat({ PREFIX .. "_REQ", id, clean(proj:GetName()), clean(src:GetName()), tostring(fps), tostring(t0),
    describe(src, fps), timeline_names(proj) }, "\t"))
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res then return end
  local name, lang = payload(res, "n"), payload(res, "g")
  if not name or not lang then return say("Bad answer from PipelineService.") end
  local keep_tc = src:GetCurrentTimecode()

  local old = find_timeline(proj, name)
  if old then
    if payload(res, "x") ~= "1" then return say(name .. " exists and was not confirmed for deletion.") end
    if not proj:GetMediaPool():DeleteTimelines({ old }) then return say("Could not delete the old " .. name .. ".") end
  end
  local tl = new_timeline(proj, src, name)
  if not tl then return say("Could not create " .. name .. ".") end
  local shift = tl:GetStartFrame() - t0

  local placed, failed, replaced = place_media(proj, tl, rows_of(payload(res, "m")), shift, fps, rows_of(payload(res, "f")))
  local copies, copy_failed = place_copies(src, tl, rows_of(payload(res, "l")), shift, fps, drop)

  -- cover on the first frame(s)
  local cover_end = tl:GetStartFrame()
  local ctext, cst = payload(res, "v") or "", parse_style(payload(res, "w"))
  if ctext ~= "" then
    local frames = math.max(1, math.floor(num(cst.frames, 1)))
    if put_title(tl, fps, drop, find_track(tl, "video", "Cover"), tl:GetStartFrame(), tl:GetStartFrame() + frames,
      function(tp) style_tool(tp, cst, ctext) end) then
      cover_end = tl:GetStartFrame() + frames
    end
  end

  local cues = {}
  for _, r in ipairs(rows_of(payload(res, "c"))) do
    cues[#cues + 1] = { s = tonumber(r[1]) + shift, e = tonumber(r[2]) + shift, text = r[3] or "" }
  end
  local subs = place_subtitles(tl, cues, parse_style(payload(res, "s")), fps, drop, tl:GetStartFrame(), cover_end)

  tl:SetCurrentTimecode(frame_tc(tl:GetStartFrame(), fps, drop))
  pm:SaveProject()
  local report = string.format("%d clips, %d labels/slides, %d subtitles", placed, copies, subs)
  if replaced > 0 then report = report .. string.format(" (%d filler piece(s) replaced by shared fillers)", replaced) end
  if #failed > 0 or copy_failed > 0 then
    report = report .. string.format(". Not placed: %d clip(s), %d title(s)", #failed, copy_failed)
    for i = 1, math.min(#failed, 5) do report = report .. " | " .. failed[i] end
  end
  printerr(PREFIX .. "_DONE\t" .. id .. "\t" .. clean(proj:GetName()) .. "\t" .. clean(name) .. "\t" .. clean(lang)
    .. "\t" .. clean(report))
  src:SetCurrentTimecode(keep_tc)
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
