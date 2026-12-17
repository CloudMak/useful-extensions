-- CornerBlur - DaVinci Resolve script (Workspace > Scripts > ProductionPipeline > CornerBlur). Free Resolve.
-- Blurs corners of the picture of the selected clips of the SourceFragments track only (watermark, logo). PipelineService shows the window
-- (CBLUR_REQ): corners, size, margins, blur strength, soft edge. For every selected clip this script inserts, in the
-- clip's Fusion comp right before MediaOut, one Blur per corner masked by a RectangleMask (nodes named CornerBlur_*).
-- Running it again replaces these nodes; "Remove blur" takes them out and reconnects MediaOut as it was.
-- The source file and the clips themselves are not changed (no delete / re-insert on the timeline).
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local QUEUE = HOME .. SEP .. "Documents" .. SEP .. "DaVinci" .. SEP .. "Queue"
local PREFIX = "CBLUR"
local NAME = "CornerBlur"
local WAIT_LIMIT = 3600

local function clean(s) return (tostring(s or ""):gsub("[\t\r\n]", " ")) end
local function say(text) printerr(PREFIX .. "_MSG\t" .. tostring(text):gsub("[\r\n]+", "\t")) end
local function num(v, d) return tonumber(tostring(v or ""):match("[%d.]+")) or d end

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
      print("CornerBlur: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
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

local function track_of(item)
  local ok, a, b = pcall(function() return item:GetTrackTypeAndIndex() end)
  if not ok then return nil, nil end
  if type(a) == "table" then return a[1], tonumber(a[2]) end
  return a, tonumber(b)
end

-- Only video clips with a media file on the SourceFragments track are blurred: never labels, covers, subtitles or
-- clips of other tracks (a blur on a Text+ label breaks it: "No frame available for MediaOut1").
local TRACK = "SourceFragments"

local function on_fragments(tl, it)
  local kind, idx = track_of(it)
  if kind ~= "video" or not idx or tl:GetTrackName("video", idx) ~= TRACK then return false end
  local ok, path = pcall(function() local m = it:GetMediaPoolItem(); return m and m:GetClipProperty("File Path") end)
  return ok and path ~= nil and path ~= ""
end

-- Selected SourceFragments clips (Resolve 21.0.4+); without a selection the SourceFragments clip under the playhead.
-- Returns the clips and how many selected clips were skipped (other tracks / no media file).
local function selected_clips(tl)
  local list, skipped, any = {}, 0, false
  local ok, sel = pcall(function() return tl:GetSelectedClips() end)
  if ok and type(sel) == "table" then
    for _, it in pairs(sel) do
      if type(it) ~= "number" and (track_of(it)) == "video" then  -- linked audio parts are ignored silently
        any = true
        if on_fragments(tl, it) then list[#list + 1] = it else skipped = skipped + 1 end
      end
    end
  end
  if not any then
    local fps = num(tl:GetSetting("timelineFrameRate"), 25)
    local h, m, s, f = tostring(tl:GetCurrentTimecode()):match("(%d+)[:;.](%d+)[:;.](%d+)[:;.](%d+)")
    local now = h and (((tonumber(h) * 60 + tonumber(m)) * 60 + tonumber(s)) * math.floor(fps + 0.5) + tonumber(f)) or -1
    for i = 1, tl:GetTrackCount("video") do
      if tl:GetTrackName("video", i) == TRACK then
        for _, it in ipairs(tl:GetItemListInTrack("video", i) or {}) do
          if it:GetStart() <= now and it:GetEnd() > now and on_fragments(tl, it) then list[#list + 1] = it end
        end
      end
    end
  end
  return list, skipped
end

-- ---------------------------------------------------------------- Fusion nodes

local function tool_name(tool)
  local ok, attrs = pcall(function() return tool:GetAttrs() end)
  return ok and attrs and attrs.TOOLS_Name or ""
end

local function is_ours(tool)
  return tool and tool_name(tool):sub(1, #NAME) == NAME
end

local function upstream(tool, input)
  local ok, t = pcall(function()
    local out = tool[input]:GetConnectedOutput()
    return out and out:GetTool()
  end)
  return ok and t or nil
end

-- Takes the CornerBlur chain out from right before MediaOut; returns the tool MediaOut is fed from now.
local function remove_chain(comp, out)
  local t, doomed = upstream(out, "Input"), {}
  while is_ours(t) do
    doomed[#doomed + 1] = t
    local mask = upstream(t, "EffectMask")
    if is_ours(mask) then doomed[#doomed + 1] = mask end
    t = upstream(t, "Input")
  end
  if #doomed > 0 then
    if t then out:ConnectInput("Input", t) end
    for _, d in ipairs(doomed) do pcall(function() d:Delete() end) end
  end
  return t, #doomed > 0
end

-- Rectangle of a corner in Fusion terms, relative to the clip's own picture (the Blur works on MediaIn, so a
-- 16:9 source inside a 9:16 timeline gets its own corners blurred): Center x/y in 0..1 of width/height (y up),
-- Width in fractions of the picture width, Height in fractions of its height (checked in Resolve 21).
local function rect(corner, st)
  local w, h, mx, my = st.w, st.h, st.mx, st.my
  local x = corner:find("Left") and (mx + w / 2) or (1 - mx - w / 2)
  local y = corner:find("Top") and (1 - my - h / 2) or (my + h / 2)
  return x, y, w, h
end

-- After "Remove": a Fusion comp left with only MediaIn -> MediaOut (the one AddFusionComp made) is deleted, so the
-- clip goes back to playing without Fusion (a comp on some H.264 sources shows "No frame available for MediaOut1").
local function drop_empty_comps(item)
  pcall(function()
    for _, name in pairs(item:GetFusionCompNameList() or {}) do
      local comp = item:GetFusionCompByName(name)
      local tools, extra = comp and comp:GetToolList(false) or {}, false
      for _, t in pairs(tools) do
        local id = t:GetAttrs().TOOLS_RegID
        if id ~= "MediaIn" and id ~= "MediaOut" then extra = true end
      end
      if comp and not extra then item:DeleteFusionCompByName(name) end
    end
  end)
end

local function apply_item(item, st, mode)
  local comp = nil
  if (item:GetFusionCompCount() or 0) > 0 then comp = item:GetFusionCompByIndex(1) end
  if not comp then
    if mode == "remove" then return false end
    comp = item:AddFusionComp()
  end
  if not comp then return nil end
  local out = comp:FindToolByID("MediaOut")
  if not out then return nil end
  comp:Lock()
  local ok, err = pcall(function()
    local src, removed = remove_chain(comp, out)
    if mode == "remove" then return removed end
    if not src then error("MediaOut has no input") end
    local prev = src
    for corner in (st.corners or ""):gmatch("[^,]+") do
      local x, y, mw, mh = rect(corner, st)
      local mask = comp:AddTool("RectangleMask", -32768, -32768)
      mask:SetAttrs({ TOOLS_Name = NAME .. "_" .. corner .. "Mask" })
      mask:SetInput("Center", { x, y })
      mask:SetInput("Width", mw)
      mask:SetInput("Height", mh)
      mask:SetInput("SoftEdge", st.soft)
      mask:SetInput("CornerRadius", st.round)
      local blur = comp:AddTool("Blur", -32768, -32768)
      blur:SetAttrs({ TOOLS_Name = NAME .. "_" .. corner })
      blur:SetInput("XBlurSize", st.blur)
      blur:ConnectInput("Input", prev)
      blur:ConnectInput("EffectMask", mask)
      prev = blur
    end
    out:ConnectInput("Input", prev)
    return true
  end)
  comp:Unlock()
  if not ok then error(err, 0) end
  if mode == "remove" then drop_empty_comps(item) end
  return err
end

-- ---------------------------------------------------------------- grade template (Color page blur as DRX)

-- Grabs a still of the clip that is current on the Color page, exports its grade as DRX into `folder`,
-- removes the still from the gallery again and reports CBLUR_SAVED (the service keeps it as Default.drx).
local function save_template(proj, tl, id, folder)
  local page = resolve:GetCurrentPage()
  local ok, err = pcall(function()
    resolve:OpenPage("color")
    wait(0.5)
    local still = tl:GrabStill()
    if not still then error("Resolve could not grab a still (open the clip on the Color page).") end
    local album = proj:GetGallery():GetCurrentStillAlbum()
    local exported = album:ExportStills({ still }, folder, "CornerBlurTemplate", "drx")
    pcall(function() album:DeleteStills({ still }) end)
    if not exported then error("Resolve did not export the grade (DRX).") end
  end)
  if page then resolve:OpenPage(page) end
  printerr(table.concat({ PREFIX .. "_SAVED", id, folder, ok and "1" or "0", clean(proj:GetName()), clean(tl:GetName()) }, "\t"))
  if not ok then say("Template not saved: " .. tostring(err)) end
end

-- Default.drx -> Color page grade of the selected clips (replaces their grade).
-- The API differs between Resolve versions: Graph:ApplyGradeFromDRX (per clip, Resolve 19+), then the older
-- Timeline:ApplyGradeFromDRX(path, mode, items). Returns true when the clip's grade was replaced.
local function apply_drx(tl, item, drx)
  local ok, done = pcall(function()
    local graph = item:GetNodeGraph()
    return graph and graph.ApplyGradeFromDRX and graph:ApplyGradeFromDRX(drx, 0)
  end)
  if ok and done then return true end
  ok, done = pcall(function() return tl.ApplyGradeFromDRX and tl:ApplyGradeFromDRX(drx, 0, { item }) end)
  if ok and done then return true end
  ok, done = pcall(function() return tl.ApplyGradeFromDRX and tl:ApplyGradeFromDRX(drx, 0, item) end)
  return ok and done and true or false
end

local function apply_template(tl, clips, id, drx)
  local page = resolve:GetCurrentPage()  -- applying a grade opens the Color page; go back afterwards
  local changed = 0
  for _, item in ipairs(clips) do
    pcall(apply_item, item, {}, "remove")  -- Fusion corner nodes from earlier runs would stack with the template
    if apply_drx(tl, item, drx) then changed = changed + 1 end
  end
  if page and resolve:GetCurrentPage() ~= page then resolve:OpenPage(page) end
  printerr(table.concat({ PREFIX .. "_DONE", id, "tapply", tostring(changed), tostring(#clips - changed) }, "\t"))
  if changed < #clips then say((#clips - changed) .. " clip(s): the blur template was not applied (Resolve refused the "
    .. "DRX grade).\n" .. drx) end
end

local function main()
  local proj = resolve:GetProjectManager():GetCurrentProject()
  local tl = proj and proj:GetCurrentTimeline()
  if not tl then return say("Open a timeline first.") end
  local clips, skipped = selected_clips(tl)
  if skipped > 0 then say(skipped .. " selected clip(s) are not on the " .. TRACK .. " track - they are left as they are.") end
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr(table.concat({ PREFIX .. "_REQ", id, clean(proj:GetName()), clean(tl:GetName()), tostring(#clips) }, "\t"))
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res then return end
  local mode = payload(res, "m") or "apply"
  if mode == "tsave" then return save_template(proj, tl, id, payload(res, "f") or "") end
  if #clips == 0 then return end
  if mode == "tapply" then return apply_template(tl, clips, id, payload(res, "d") or "") end
  local st = {}
  for k, v in (payload(res, "s") or ""):gmatch("([%w_]+)=([^;]*)") do st[k] = v end
  for _, k in ipairs({ "w", "h", "mx", "my", "blur", "soft", "round" }) do st[k] = num(st[k], 0) end
  local changed, failed, errors = 0, 0, {}
  for _, item in ipairs(clips) do
    local ok, done = pcall(apply_item, item, st, mode)
    if ok and done then changed = changed + 1
    elseif not ok then failed = failed + 1; errors[#errors + 1] = clean(item:GetName()) .. ": " .. tostring(done) end
  end
  printerr(table.concat({ PREFIX .. "_DONE", id, mode, tostring(changed), tostring(failed) }, "\t"))
  if failed > 0 then say(failed .. " clip(s) not changed:\n" .. table.concat(errors, "\n")) end
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
