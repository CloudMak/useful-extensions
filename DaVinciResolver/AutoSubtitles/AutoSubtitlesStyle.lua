-- AutoSubtitlesStyle (Workspace > Scripts > AutoSubtitlesStyle).
-- Opens the helper's style/settings window; "Apply to subtitles" restyles every Text+ title on the
-- "Subtitles" video track of the current timeline. The style is also saved for the next Auto Subtitles run.
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local DAVINCI = HOME .. SEP .. "Documents" .. SEP .. "DaVinci"
local QUEUE = DAVINCI .. SEP .. "Queue"
local TRACK_NAME = "Subtitles"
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

local function main()
  local proj = resolve:GetProjectManager():GetCurrentProject()
  local tl = proj and proj:GetCurrentTimeline()
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  local pname = proj and clean(proj:GetName()) or ""
  local tname = tl and clean(tl:GetName()) or ""
  printerr("AUTOSUBS_REQ\t" .. id .. "\tstyle\t" .. pname .. "\t" .. tname .. "\t-")
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res or not tl then return end
  local st = parse_style(payload(res, "s"))
  local done = 0
  for i = 1, tl:GetTrackCount("video") do
    if tl:GetTrackName("video", i) == TRACK_NAME then
      for _, item in ipairs(tl:GetItemListInTrack("video", i) or {}) do
        if style_item(item, st, nil) then done = done + 1 end
      end
    end
  end
  if done == 0 then say("Style saved. No Text+ subtitles found on a track named '" .. TRACK_NAME .. "' - it will be used for the next Auto Subtitles run.") end
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end