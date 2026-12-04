-- CreateNewSource - DaVinci Resolve script (Workspace > Scripts > CreateNewSource). Free Resolve.
-- The window is shown by PipelineService (CNSRC_REQ in Resolve's log, answer = queue markers). Then this script
-- exports the Template project to _Templates\Template\Template.drp, imports it under the new name into
-- Channel_<name>/Sources of the Project Manager (Template is not overwritten), opens it and reports CNSRC_DONE.
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local QUEUE = HOME .. SEP .. "Documents" .. SEP .. "DaVinci" .. SEP .. "Queue"
local PREFIX = "CNSRC"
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
      print("CreateNewSource: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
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
    if not pm:OpenFolder(name) then
      pm:CreateFolder(name)
      if not pm:OpenFolder(name) then return false end
    end
  end
  return true
end

-- Template -> .drp -> new project <name> in the Project Manager folder pm_path; opens it.
local function create_from_template(pm, template, drp, pm_path, name)
  local cur = pm:GetCurrentProject()
  if cur and cur:GetName() == template then pm:SaveProject() end
  local exported = pm:ExportProject(template, drp, false)
  if not exported then
    pm:GotoRootFolder()
    exported = pm:ExportProject(template, drp, false)
  end
  if not open_pm_path(pm, split(pm_path, "/")) then return false, "Could not open the Project Manager folder " .. pm_path end
  if not pm:ImportProject(drp, name) then
    return false, (exported and "" or ("Could not export the project '" .. template .. "' (open it once, or put it in the root folder). "))
      .. "Could not import " .. drp .. " as " .. name
  end
  if not pm:LoadProject(name) then return false, "Imported, but could not open " .. name end
  return true
end

local function main()
  local pm = resolve:GetProjectManager()
  local proj = pm:GetCurrentProject()
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr(PREFIX .. "_REQ\t" .. id .. "\t" .. clean(proj and proj:GetName() or ""))
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res then return end
  local name, drp, pm_path, template = payload(res, "p"), payload(res, "d"), payload(res, "f"), payload(res, "t")
  local channel, folder = payload(res, "c"), payload(res, "o")
  if not name or not drp or not pm_path then return say("Bad answer from PipelineService.") end
  local ok, err = create_from_template(pm, template or "Template", drp, pm_path, name)
  if not ok then
    printerr(PREFIX .. "_FAIL\t" .. id .. "\t" .. clean(err))
    return
  end
  printerr(PREFIX .. "_DONE\t" .. id .. "\t" .. name .. "\t" .. clean(channel) .. "\t" .. clean(folder))
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
