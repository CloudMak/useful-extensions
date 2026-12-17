-- ChannelManager - DaVinci Resolve script (Workspace > Scripts > ProductionPipeline > ChannelManager). Free Resolve.
-- PipelineService (CHMGR_REQ) shows the list of the channel's episodes with the state of every language.
-- For Create cover / Create subtitles / Localize / Publish the answer names the episode's Resolve project, the timeline
-- and the plugin script (empty for Open in Resolve): this script opens the project (Channel_<name>/Episodes in the Project Manager) and the
-- timeline, then starts that plugin's script; if Resolve can't start a script from a script, it says which one to run.
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local QUEUE = HOME .. SEP .. "Documents" .. SEP .. "DaVinci" .. SEP .. "Queue"
local PREFIX = "CHMGR"
local WAIT_LIMIT = 8 * 3600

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

-- Every queue check is a call into Resolve, and Resolve shows its busy cursor for it: while the window waits for the
-- user (minutes, hours) the script checks only every 2 s; fast checks (0.3 s) only right after a request.
local function wait_answer(ms, id)
  local started, acked = os.time(), false
  while true do
    wait(os.time() - started < 5 and 0.3 or 2)
    local res = markers(ms, "res_" .. id .. "_")
    if has(res, "cancel") then return nil end
    if has(res, "end") then return res end
    acked = acked or #markers(ms, "ack_" .. id) > 0
    if not acked and os.time() - started > 10 then
      print("ChannelManager: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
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
  for piece in (s .. sep):gmatch("(.-)" .. sep:gsub("%p", "%%%0")) do if piece ~= "" then out[#out + 1] = piece end end
  return out
end

local function open_pm_path(pm, names)
  pm:GotoRootFolder()
  for _, name in ipairs(names) do
    if not pm:OpenFolder(name) then return false end
  end
  return true
end

-- The episode's project: already open, else from Channel_<name>/Episodes (or the root) of the Project Manager.
local function open_project(pm, name, pm_path)
  local cur = pm:GetCurrentProject()
  if cur and cur:GetName() == name then return cur end
  if cur then pm:SaveProject() end
  if open_pm_path(pm, split(pm_path, "/")) and pm:LoadProject(name) then return pm:GetCurrentProject() end
  pm:GotoRootFolder()
  if pm:LoadProject(name) then return pm:GetCurrentProject() end
  return nil
end

local function open_timeline(proj, name)
  for i = 1, proj:GetTimelineCount() do
    local tl = proj:GetTimelineByIndex(i)
    if tl and tl:GetName() == name then
      proj:SetCurrentTimeline(tl)
      return tl
    end
  end
  return nil
end

local function new_id()
  return os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
end

-- One operation: open the project and the timeline, start the plugin's script. Returns "" or a message for the window.
local function run(pm, res)
  local project, timeline, plugin = payload(res, "p"), payload(res, "t"), payload(res, "n")
  local pm_path, script = payload(res, "f") or "", payload(res, "x")
  if not project or not timeline or not script then return "Bad answer from PipelineService." end
  local p = open_project(pm, project, pm_path)
  if not p then return "Could not open the Resolve project " .. project .. " (Project Manager: " .. pm_path .. ")." end
  if not open_timeline(p, timeline) then return "The project " .. project .. " has no timeline " .. timeline .. "." end
  if script == "" then return "" end -- Open in Resolve: only the project and the timeline
  -- Start the plugin's script on this timeline (the Fusion object of Resolve runs script files).
  local ok, err = pcall(function()
    local fu = resolve:Fusion()
    if not fu then error("no Fusion object", 0) end
    fu:RunScript(script)
  end)
  if not ok then
    return "Opened " .. project .. " / " .. timeline .. ". Now run Workspace > Scripts > ProductionPipeline > " .. plugin
      .. " (it could not be started from ChannelManager: " .. tostring(err) .. ")."
  end
  return ""
end

-- The window stays open: after each operation this script reports CHMGR_DONE <id> <next id> <message> and waits
-- for the next one under the next id, until the window is closed (cancel).
local function main()
  local pm = resolve:GetProjectManager()
  local proj = pm:GetCurrentProject()
  local ms = resolve:GetMediaStorage()
  local id = new_id()
  printerr(PREFIX .. "_REQ\t" .. id .. "\t" .. clean(proj and proj:GetName() or ""))
  while true do
    local res = wait_answer(ms, id)
    if not res then return end
    local okr, msg = pcall(run, pm, res)
    if not okr then msg = "Script error: " .. tostring(msg) end
    local next_id = new_id()
    printerr(PREFIX .. "_DONE\t" .. id .. "\t" .. next_id .. "\t" .. clean(msg))
    id = next_id
  end
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
