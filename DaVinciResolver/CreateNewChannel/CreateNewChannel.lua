-- CreateNewChannel - DaVinci Resolve script (Workspace > Scripts > CreateNewChannel). Free Resolve.
-- The window is shown by PipelineService (request = CNCH_REQ line in Resolve's log, answer = queue markers).
-- After OK the service has created Channel_<name> in Channels Project Folder; this script creates the channel
-- folder (with Sources and Episodes) in Resolve's Project Manager and reports CNCH_DONE.
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local QUEUE = HOME .. SEP .. "Documents" .. SEP .. "DaVinci" .. SEP .. "Queue"
local PREFIX = "CNCH"
local WAIT_LIMIT = 3600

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
      print("CreateNewChannel: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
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

-- Opens (creating when missing) a folder path in the Project Manager, starting at the root.
local function open_pm_path(pm, names)
  pm:GotoRootFolder()
  for _, name in ipairs(names) do
    if not pm:OpenFolder(name) then
      pm:CreateFolder(name)
      if not pm:OpenFolder(name) then return false end
    end
  end
  return true
end

local function main()
  local pm = resolve:GetProjectManager()
  local proj = pm:GetCurrentProject()
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr(PREFIX .. "_REQ\t" .. id .. "\t" .. clean(proj and proj:GetName() or ""))
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res then return end
  local name, folder = payload(res, "n"), payload(res, "f")
  if not name or not folder then return say("Bad answer from PipelineService.") end
  local ok = open_pm_path(pm, { folder, "Sources" }) and open_pm_path(pm, { folder, "Episodes" })
  pm:GotoRootFolder()
  if not ok then say("The channel folder was created on disk, but not in the Project Manager: " .. folder) end
  printerr(PREFIX .. "_DONE\t" .. id .. "\t" .. name .. "\t" .. folder)
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
