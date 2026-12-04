-- ProjectMigration - DaVinci Resolve script (Workspace > Scripts > ProductionPipeline > ProjectMigration). Free Resolve.
-- Applies a pending migration from PipelineService (MIGR_REQ): for every project of the job it opens the project
-- (by its old or new name), re-points media pool clips whose files were moved (ReplaceClip, old folder -> new folder),
-- renames the project, saves it, and finally reports MIGR_DONE with one line per project. Media files are not touched.
-- A project whose Project Manager folder changes (MoveTo, e.g. a common source -> Sources at the root) is moved the
-- only way the API allows: export to .drp, import into the new folder, then the old copy is deleted - only after the
-- import succeeded and the imported copy opened.
local HOME = os.getenv("USERPROFILE") or os.getenv("HOME") or ""
local SEP = os.getenv("USERPROFILE") and "\\" or "/"
local QUEUE = HOME .. SEP .. "Documents" .. SEP .. "DaVinci" .. SEP .. "Queue"
local WORK = HOME .. SEP .. "Documents" .. SEP .. "DaVinci" .. SEP .. "Plugins" .. SEP .. "ProjectMigration"
local PREFIX = "MIGR"
local WAIT_LIMIT = 600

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
      print("ProjectMigration: PipelineService is not running (task 'DaVinci Pipeline for Resolve').")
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

local function records(text)
  local out = {}
  for _, rec in ipairs(split(text or "", "\31")) do
    if rec ~= "" then out[#out + 1] = split(rec, "\30") end
  end
  return out
end

local function open_pm_path(pm, path, create)
  pm:GotoRootFolder()
  for _, name in ipairs(split(path or "", "/")) do
    if name ~= "" and not pm:OpenFolder(name) then
      if not create then return false end
      pm:CreateFolder(name)
      if not pm:OpenFolder(name) then return false end
    end
  end
  return true
end

-- Every media pool clip whose file lies under an old folder gets the same file under the new folder.
local function relink(proj, maps)
  local done, failed = 0, 0
  local function walk(folder)
    for _, clip in ipairs(folder:GetClipList() or {}) do
      local path = clip:GetClipProperty("File Path") or ""
      local low = path:lower()
      for _, m in ipairs(maps) do
        local old, new = m[1], m[2]
        if old ~= "" and low:sub(1, #old + 1) == (old .. SEP):lower() then
          if clip:ReplaceClip(new .. path:sub(#old + 1)) then done = done + 1 else failed = failed + 1 end
          break
        end
      end
    end
    for _, sub in ipairs(folder:GetSubFolderList() or {}) do walk(sub) end
  end
  walk(proj:GetMediaPool():GetRootFolder())
  return done, failed
end

local function folder_has(pm, path, name)
  if not open_pm_path(pm, path, false) then return false end
  for _, n in ipairs(pm:GetProjectListInCurrentFolder() or {}) do
    if n == name then return true end
  end
  return false
end

-- Moves project `name` (saved, current) from Project Manager folder `from` to `to`: export .drp -> import into `to`
-- -> open the imported copy -> delete the copy in `from`. Returns nil or an error text.
local function move_project(pm, old_proj, name, from, to)
  if folder_has(pm, to, name) then return "a project '" .. name .. "' already exists in " .. to end
  local drp = WORK .. SEP .. name .. ".drp"
  if not open_pm_path(pm, from, false) then return "folder " .. from .. " not found" end
  if not pm:ExportProject(name, drp, true) then return "export to .drp failed" end
  if not open_pm_path(pm, to, true) then return "could not open/create folder " .. to end
  if not pm:ImportProject(drp, name) then return "import into " .. to .. " failed (the project stays in " .. from .. ")" end
  if not pm:LoadProject(name) then return "imported into " .. to .. " but it does not open; the old copy is kept in " .. from end
  -- With Dynamic Project Switching the old copy stays loaded in memory and can't be deleted until it is closed.
  pcall(function() pm:CloseProject(old_proj) end)
  open_pm_path(pm, from, false)
  if not pm:DeleteProject(name) then return "copied into " .. to .. ", but the old copy in " .. from .. " could not be deleted" end
  open_pm_path(pm, to, false)
  return nil
end

local function main()
  local pm = resolve:GetProjectManager()
  local id = os.date("%Y%m%d%H%M%S") .. string.sub(bmd.createuuid(), 1, 6)
  printerr(PREFIX .. "_REQ\t" .. id)
  local res = wait_answer(resolve:GetMediaStorage(), id)
  if not res then return end
  local projects, maps = records(payload(res, "j")), records(payload(res, "m"))
  local lines = {}
  local back = pm:GetCurrentProject() and pm:GetCurrentProject():GetName()
  for _, p in ipairs(projects) do
    local old, new, folder, move_to = p[1], p[2], p[3], p[4]
    local proj, name = nil, old
    if open_pm_path(pm, folder, false) then
      proj = pm:LoadProject(old)
      if not proj then proj = pm:LoadProject(new); name = new end
    end
    if not proj and open_pm_path(pm, move_to, false) then
      proj = pm:LoadProject(new) or pm:LoadProject(old)
    end
    if not proj then
      lines[#lines + 1] = "FAIL " .. old .. ": project not found in " .. folder
    else
      local done, failed = relink(proj, maps)
      local renamed = (name == new) or proj:SetName(new)
      pm:SaveProject()
      local moved, merr = "", nil
      if renamed and move_to ~= "" and move_to ~= folder and folder_has(pm, folder, new) then
        merr = move_project(pm, proj, new, folder, move_to)
        moved = merr and (", NOT moved: " .. merr) or (", moved to " .. move_to)
      end
      lines[#lines + 1] = (renamed and failed == 0 and not merr and "OK   " or "FAIL ") .. new .. ": " .. done
        .. " clip(s) relinked" .. (failed > 0 and (", " .. failed .. " failed") or "")
        .. (renamed and "" or ", rename failed") .. moved
    end
  end
  pm:GotoRootFolder()
  printerr(PREFIX .. "_DONE\t" .. id .. "\t" .. table.concat(lines, "\t"))
end

local ok, err = pcall(main)
if not ok then say("Script error: " .. tostring(err)) end
