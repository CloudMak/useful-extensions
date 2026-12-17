-- YoutubeCover - DaVinci Resolve script (Workspace > Scripts > YoutubeCover). Works in the free Resolve.
-- Puts a styled title (red box per line, like the YouTube Cover Editor style) over the first frame(s) of the
-- timeline, so YouTube can use the first frame of the video as the cover.
-- The free Resolve's Lua sandbox has no file I/O, processes or HTTP, so the title form is shown by the background
-- PipelineService (YoutubeCover module): request = a COVER_REQ line in Resolve's log (printerr), answer = marker files in the
-- queue whose names carry the percent-encoded title and style (read with MediaStorage:GetFileList).
-- The Text+ title is created past the end of the timeline (InsertFusionTitleIntoTimeline is a ripple insert),
-- cut to length by a second insert, and moved onto the top video track "Cover" at the timeline start.
-- Started by ChannelManager (Fusion RunScript) the global "resolve" may be missing: take it from bmd.
if not resolve then pcall(function() resolve = bmd.scriptapp("Resolve") end) end
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local DAVINCI = HOME .. SEP .. "Documents" .. SEP .. "DaVinci"
local QUEUE = DAVINCI .. SEP .. "Queue"
local TRACK_NAME = "Cover"
local COVER_MARKER = "yt-cover-title"
local WAIT_LIMIT = 3 * 3600

local function say(text)
  printerr("COVER_MSG\t" .. tostring(text):gsub("[\r\n]+", "\t"))
end

local function clean(s)
  return (tostring(s or ""):gsub("[\t\r\n]", " "))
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
      print("YoutubeCover: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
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

local function parse_style(s)
  local st = {}
  for k, v in (s or ""):gmatch("([%w_]+)=([^;]*)") do st[k] = v end
  return st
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

local function style_tool(tp, st, text)
  tp:SetInput("StyledText", text)
  tp:SetInput("Font", st.font or "Montserrat")
  tp:SetInput("Style", st.font_style or "Black")
  tp:SetInput("Size", num(st.size, 0.1))
  tp:SetInput("LineSpacing", num(st.line_spacing, 1.0))
  tp:SetInput("Center", { 0.5, num(st.pos_y, 0.2) })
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
    r, g, b = rgb(st.box_color or "FF0000")
    tp:SetInput("ElementShape3", 2) -- border fill
    tp:SetInput("Level3", 1)        -- one box per line
    tp:SetInput("Offset3", { 0, 0 })
    tp:SetInput("Red3", r); tp:SetInput("Green3", g); tp:SetInput("Blue3", b); tp:SetInput("Alpha3", 1)
    tp:SetInput("Opacity3", num(st.box_opacity, 1))
    tp:SetInput("ExtendHorizontal3", num(st.box_pad_x, 0.02))
    tp:SetInput("ExtendVertical3", num(st.box_pad_y, 0.012))
    tp:SetInput("Round3", num(st.box_round, 0.1))
  end
  tp:SetInput("Enabled4", 0)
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

-- Top video track named "Cover" (old cover there is removed); a new track is added on top if needed.
local function cover_track(tl)
  for i = tl:GetTrackCount("video"), 1, -1 do
    if tl:GetTrackName("video", i) == TRACK_NAME then
      local old = tl:GetItemListInTrack("video", i) or {}
      if #old > 0 then tl:DeleteClips(old, false) end
      if i == tl:GetTrackCount("video") then return i end
      tl:DeleteTrack("video", i) -- not on top any more: recreate it above everything
    end
  end
  local n
  tl:AddTrack("video")
  n = tl:GetTrackCount("video")
  tl:SetTrackName("video", n, TRACK_NAME)
  return n
end

-- A Text+ title of `length` frames, built past the end of the timeline (returns the item, still there).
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
    tl:SetCurrentTimecode(frame_tc(stage + length, fps, drop)) -- cuts the title to length
    tl:InsertFusionTitleIntoTimeline("Text+")
  end
  local title, junk = nil, {}
  for _, x in ipairs(items_from(tl, stage)) do
    if not title and x:GetStart() == stage then title = x else junk[#junk + 1] = x end
  end
  if #junk > 0 then tl:DeleteClips(junk, false) end
  return title, stage
end

local function text_tool(item)
  local comp = item:GetFusionCompByIndex(1)
  return comp, comp and comp:FindToolByID("TextPlus")
end

-- Subtitles under the cover frames would show on the thumbnail: re-create the first one(s) starting after the cover.
local function free_cover_frames(tl, fps, drop, cover_end)
  for i = 1, tl:GetTrackCount("video") do
    if tl:GetTrackName("video", i) == "Subtitles" then
      for _, x in ipairs(tl:GetItemListInTrack("video", i) or {}) do
        if x:GetStart() < cover_end then
          local e0 = x:GetEnd()
          local _, old = text_tool(x)
          local settings = {}
          if old then
            for _, inp in pairs(old:GetInputList() or {}) do
              local idn = inp:GetAttrs().INPS_ID
              local v = old:GetInput(idn)
              if idn and v ~= nil then settings[#settings + 1] = { idn, v } end
            end
          end
          if #settings == 0 then settings = nil end
          tl:DeleteClips({ x }, false)
          if settings and e0 > cover_end then
            local item, stage = make_title(tl, fps, drop, e0 - cover_end)
            if item then
              local comp, tp = text_tool(item)
              if tp then
                comp:Lock()
                for _, kv in ipairs(settings) do pcall(function() tp:SetInput(kv[1], kv[2]) end) end
                comp:Unlock()
              end
              if not tl:MoveItems({ item }, { trackIndex = i, startFrame = cover_end }) then
                local left = items_from(tl, stage)
                if #left > 0 then tl:DeleteClips(left, false) end
              end
            end
          end
        end
      end
    end
  end
end

-- The first frame (with the cover) as an image file: Project:ExportCurrentFrameAsStill at the timeline start.
-- It works only on the Color page (on Edit/Deliver it returns false), so the page is switched there and back.
-- The service reports the result (COVER_SAVED ... ok|fail).
local function save_cover_file(proj, tl, fps, drop, t0, id, file)
  local keep, page = tl:GetCurrentTimecode(), resolve:GetCurrentPage()
  resolve:OpenPage("color")
  tl:SetCurrentTimecode(frame_tc(t0, fps, drop))
  wait(1) -- let the viewer show the frame
  local ok, saved = pcall(function() return proj:ExportCurrentFrameAsStill(file) end)
  tl:SetCurrentTimecode(keep)
  if page then resolve:OpenPage(page) end
  printerr("COVER_SAVED\t" .. id .. "\t" .. clean(proj:GetName()) .. "\t" .. clean(tl:GetName()) .. "\t" .. file
    .. "\t" .. ((ok and saved) and "ok" or "fail"))
end

local function main()
  local proj = resolve:GetProjectManager():GetCurrentProject()
  local tl = proj and proj:GetCurrentTimeline()
  if not tl then return say("Open a timeline first.") end
  local fps = tonumber(tostring(tl:GetSetting("timelineFrameRate")):match("[%d.]+")) or 25
  local drop = tostring(tl:GetSetting("timelineDropFrameTimecode")) == "1"
  local t0 = tl:GetStartFrame()
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr("COVER_REQ\t" .. id .. "\t" .. clean(proj:GetName()) .. "\t" .. clean(tl:GetName()))
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res then return end
  local file = payload(res, "f")
  if payload(res, "m") == "save" then -- only save the cover that is already on the first frame
    return save_cover_file(proj, tl, fps, drop, t0, id, file)
  end
  local st = parse_style(payload(res, "s"))
  local title = payload(res, "t") or ""
  if title == "" then return end
  local frames = math.max(1, math.floor(num(st.frames, 1)))

  local track = cover_track(tl)
  local cover, stage = make_title(tl, fps, drop, frames)
  if not cover then return say("Could not insert a Text+ title.") end
  local comp, tp = text_tool(cover)
  if tp then
    comp:Lock()
    style_tool(tp, st, title)
    comp:Unlock()
  end
  if not tl:MoveItems({ cover }, { trackIndex = track, startFrame = t0 }) then
    tl:SetCurrentTimecode(frame_tc(stage, fps, drop))
    return say("The cover title was created past the end of the timeline but could not be moved to the start.")
  end
  free_cover_frames(tl, fps, drop, t0 + frames)
  -- The title (only the first word capitalized) is saved on the timeline for SmmPublisher.
  local plain = payload(res, "r") or title:gsub("%s+", " ")
  tl:DeleteMarkerByCustomData(COVER_MARKER)
  tl:AddMarker(0, "Red", "YouTube title", plain, 1, COVER_MARKER)
  tl:SetCurrentTimecode(frame_tc(t0, fps, drop))
  if file and file ~= "" then save_cover_file(proj, tl, fps, drop, t0, id, file) end
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
