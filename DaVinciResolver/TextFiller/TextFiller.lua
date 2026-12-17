-- TextFiller - DaVinci Resolve script (Workspace > Scripts > ProductionPipeline > TextFiller). Free Resolve.
-- Puts a text slide on a dark background over the whole length of the selected audio: Text+ on the TextFillers
-- track from the first selected audio clip's start to the last one's end (no selection: the audio clip under the
-- playhead, NarratorVoice first). PipelineService shows the window (TXTF_REQ): text, style preset, colors, size;
-- when every chosen clip is on NarratorVoice, the window can take the text of their "text" markers (FishVoiceover).
-- This script builds the Text+ pieces (a title is at most the standard title length, so a long span is made of
-- consecutive pieces with the same text and style). A missing TextFillers track is inserted right under
-- VideoFillers (Notion "Template structure"), so Labels, Cover and Subtitles stay above it.
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local QUEUE = HOME .. SEP .. "Documents" .. SEP .. "DaVinci" .. SEP .. "Queue"
local PREFIX = "TXTF"
local TRACK = "TextFillers"
local BELOW = "VideoFillers"  -- a new TextFillers track goes right under it
local VOICE_TRACK = "NarratorVoice"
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
      print("TextFiller: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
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

local function track_of(item)
  local ok, a, b = pcall(function() return item:GetTrackTypeAndIndex() end)
  if not ok then return nil, nil end
  if type(a) == "table" then return a[1], tonumber(a[2]) end
  return a, tonumber(b)
end

-- Selected audio clips; without a selection - the audio clip under the playhead (NarratorVoice first).
local function audio_clips(tl, ph)
  local list = {}
  local ok, sel = pcall(function() return tl:GetSelectedClips() end)
  if ok and type(sel) == "table" then
    for _, it in pairs(sel) do
      if type(it) ~= "number" and (track_of(it)) == "audio" then list[#list + 1] = it end
    end
  end
  if #list > 0 then return list end
  local best = nil
  for i = 1, tl:GetTrackCount("audio") do
    for _, it in ipairs(tl:GetItemListInTrack("audio", i) or {}) do
      if it:GetStart() <= ph and it:GetEnd() > ph then
        if not best or tl:GetTrackName("audio", i) == VOICE_TRACK then best = it end
      end
    end
  end
  return best and { best } or {}
end

-- Text of the clips' "text" markers (FishVoiceover puts the voiced text there), in timeline order.
local function marker_text(clips)
  table.sort(clips, function(a, b) return a:GetStart() < b:GetStart() end)
  local texts = {}
  for _, it in ipairs(clips) do
    local ok, ms = pcall(function() return it:GetMarkers() end)
    if ok and type(ms) == "table" then
      for _, m in pairs(ms) do
        if type(m) == "table" and m.name == "text" and (m.note or "") ~= "" then texts[#texts + 1] = m.note end
      end
    end
  end
  return table.concat(texts, "\n")
end

local function track_index(tl, name)
  for i = 1, tl:GetTrackCount("video") do
    if tl:GetTrackName("video", i) == name then return i end
  end
  return nil
end

-- TextFillers; when missing, inserted right under VideoFillers (on top if this Resolve can't insert at an index).
local function find_track(tl, name)
  local i = track_index(tl, name)
  if i then return i end
  local below = track_index(tl, BELOW)
  local count = tl:GetTrackCount("video")
  if below then
    -- Template structure: TextFillers is the track right under VideoFillers -> insert at VideoFillers' index.
    local ok = pcall(function() return tl:AddTrack("video", { index = below }) end)
    if ok and tl:GetTrackCount("video") == count + 1 then
      -- Inserted at the index: VideoFillers moved up by one. Otherwise the new track was appended on top.
      if tl:GetTrackName("video", below + 1) == BELOW then
        tl:SetTrackName("video", below, name)
        return below
      end
      tl:SetTrackName("video", count + 1, name)
      say("The " .. name .. " track was added on top - move it under Labels / Cover / Subtitles in the timeline.")
      return count + 1
    end
  end
  tl:AddTrack("video")
  local n = tl:GetTrackCount("video")
  tl:SetTrackName("video", n, name)
  if below then say("The " .. name .. " track was added on top - move it under Labels / Cover / Subtitles in the timeline.") end
  return n
end

-- "1" when every chosen clip lies on NarratorVoice (only then the window offers their marker text).
local function all_narrator(tl, clips)
  for _, it in ipairs(clips) do
    local kind, idx = track_of(it)
    if kind ~= "audio" or tl:GetTrackName("audio", idx) ~= VOICE_TRACK then return "0" end
  end
  return #clips > 0 and "1" or "0"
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

-- Background (frame-size solid color) -> Merge.Background, Text+ -> Merge.Foreground, Merge -> MediaOut.
-- Returns false when the comp can't be rebuilt (the caller then uses the Text+ box).
local function full_background(comp, tp, r, g, b, opacity)
  local ok, done = pcall(function()
    local out = comp:FindToolByID("MediaOut")
    if not out then return false end
    local bg = comp:AddTool("Background", -32768, -32768)
    local mg = comp:AddTool("Merge", -32768, -32768)
    if not bg or not mg then return false end
    bg:SetInput("UseFrameFormatSettings", 1)  -- the timeline's frame size (1080x1920)
    bg:SetInput("Type", "Solid")               -- a text id: a number here breaks the tool and it renders black
    bg:SetInput("TopLeftRed", r); bg:SetInput("TopLeftGreen", g); bg:SetInput("TopLeftBlue", b)
    bg:SetInput("TopLeftAlpha", opacity)
    mg:ConnectInput("Background", bg)
    mg:ConnectInput("Foreground", tp)
    out:ConnectInput("Input", mg)
    return true
  end)
  return ok and done
end

local function style_title(item, st, text)
  local comp = item:GetFusionCompByIndex(1)
  local tp = comp and comp:FindToolByID("TextPlus")
  if not tp then return end
  comp:Lock()
  tp:SetInput("StyledText", text)
  tp:SetInput("Font", st.font or "Montserrat")
  tp:SetInput("Style", st.font_style or "Bold")
  tp:SetInput("Size", num(st.size, 0.075))
  tp:SetInput("LineSpacing", num(st.line_spacing, 1.1))
  tp:SetInput("Center", { 0.5, num(st.pos_y, 0.5) })
  local r, g, b = rgb(st.text_color)
  tp:SetInput("Red1", r); tp:SetInput("Green1", g); tp:SetInput("Blue1", b); tp:SetInput("Alpha1", 1)
  tp:SetInput("Enabled2", 0)
  tp:SetInput("Enabled4", 0)
  local full = st.full_frame == "1"
  r, g, b = rgb(st.bg_color or "000000")
  -- Whole frame: a solid Background tool under the Text+ in the title's Fusion comp (a Text+ box can't be padded
  -- beyond a limit, so it covered only a band of the 9:16 frame).
  if full and full_background(comp, tp, r, g, b, num(st.bg_opacity, 1)) then
    tp:SetInput("Enabled3", 0)
    comp:Unlock()
    return
  end
  -- Element 3 = a box behind the whole text (level 0) or a box per line (level 1); also the fallback for the
  -- whole frame when the comp can't be changed (padded as far as the Text+ allows).
  tp:SetInput("Enabled3", 1)
  tp:SetInput("ElementShape3", 2)
  tp:SetInput("Level3", full and 0 or (tonumber(st.box_level) or 0))
  tp:SetInput("Offset3", { 0, 0 })
  tp:SetInput("Red3", r); tp:SetInput("Green3", g); tp:SetInput("Blue3", b); tp:SetInput("Alpha3", 1)
  tp:SetInput("Opacity3", num(st.bg_opacity, 1))
  tp:SetInput("ExtendHorizontal3", full and 4 or num(st.box_pad_x, 0.03))
  tp:SetInput("ExtendVertical3", full and 4 or num(st.box_pad_y, 0.02))
  tp:SetInput("Round3", full and 0 or num(st.box_round, 0))
  comp:Unlock()
end

local function main()
  local proj = resolve:GetProjectManager():GetCurrentProject()
  local tl = proj and proj:GetCurrentTimeline()
  if not tl then return say("Open a timeline first.") end
  local fps = num(tl:GetSetting("timelineFrameRate"), 25)
  local drop = tostring(tl:GetSetting("timelineDropFrameTimecode")) == "1"
  local keep = tl:GetCurrentTimecode()
  local clips = audio_clips(tl, tc_to_frame(keep, fps))
  if #clips == 0 then return say("Select the audio clip(s) the text should cover (or put the playhead on one).") end
  local s, e = nil, nil
  for _, it in ipairs(clips) do
    s = s and math.min(s, it:GetStart()) or it:GetStart()
    e = e and math.max(e, it:GetEnd()) or it:GetEnd()
  end
  local narrator = all_narrator(tl, clips)
  local track = find_track(tl, TRACK)
  for _, it in ipairs(tl:GetItemListInTrack("video", track) or {}) do
    if it:GetStart() < e and it:GetEnd() > s then
      return say("The " .. TRACK .. " track already has a clip in " .. frame_tc(s, fps, drop) .. " - "
        .. frame_tc(e, fps, drop) .. ". Remove it first.")
    end
  end
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr(table.concat({ PREFIX .. "_REQ", id, clean(proj:GetName()), clean(tl:GetName()), tostring(fps),
    tostring(s), tostring(e), narrator, encode(narrator == "1" and marker_text(clips) or "") }, "\t"))
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res then return end
  local text, style = payload(res, "t"), payload(res, "s")
  if not text or not style then return say("Bad answer from PipelineService.") end
  local st = {}
  for k, v in style:gmatch("([%w_]+)=([^;]*)") do st[k] = v end

  local pos, pieces = s, 0
  while pos < e do
    local item = make_title(tl, fps, drop, e - pos)
    if not item then
      tl:SetCurrentTimecode(keep)
      return say("Could not insert a Text+ title (" .. pieces .. " piece(s) placed).")
    end
    local d = item:GetDuration()
    style_title(item, st, text)
    if not tl:MoveItems({ item }, { trackIndex = track, startFrame = pos }) then
      tl:DeleteClips({ item }, false)
      tl:SetCurrentTimecode(keep)
      return say("A Text+ title could not be moved onto the " .. TRACK .. " track (" .. pieces .. " piece(s) placed).")
    end
    pos = pos + d
    pieces = pieces + 1
  end
  tl:SetCurrentTimecode(keep)
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
