local WORKER_VERSION = "1.0.8"
local activeDlg = nil
local activeErrDlg = nil
local activePollTimer = nil
local activeSaveTimer = nil
local activeDeferredTimer = nil
local activeCleanupTimer = nil
local cachedPaths = nil
local cachedPythonExe = nil
local legacyWorkersCleaned = false
local lastSavedJson = nil

local CUSTOM_MODEL_OPT = "(Browse Custom File Below)"
local NO_MODEL_OPT = "(No models in folder - click Download)"
local NONE_LORA_OPT = "(None)"
local CUSTOM_LORA_OPT = "(Browse Custom File Below)"
local MODELS_DIR_LABEL = "Models Dir"
local LORAS_DIR_LABEL = "LoRAs Dir"

local MODEL_MODE_OPTIONS = {
  "Local SDXL",
  "Local SD 1.5",
  "Auto Online SDXL",
  "Retro Diffusion Cloud"
}

local SPEED_PRESET_OPTIONS = {
  "High Quality (25 steps - Best)",
  "DreamShaper Lightning (6 steps - SDE)",
  "Balanced (20 steps)",
  "Ultra Detail (35 steps)",
  "Turbo 8-Step (LCM-LoRA)",
  "Creative (Euler a)"
}

local BG_MODE_OPTIONS = {
  "Remove BG (Smart AI - silueta)",
  "Remove BG (Fast AI - u2netp)",
  "Remove BG (Instant Flood-Fill)",
  "Keep Background"
}

local PALETTE_MODE_OPTIONS = {
  "Auto Quantize (CIELAB)",
  "Active Aseprite Palette (CIELAB)",
  "1930s Ink B&W (4 Colors)",
  "1930s Ink B&W (8 Colors)",
  "Game Boy (4 Colors)",
  "PICO-8 (16 Colors)",
  "Endesga 32 (32 Colors)"
}

local DOWNSCALE_OPTIONS = {
  "K-Centroid + Auto-Grid (Best)",
  "Crisp Grid Snap",
  "Contrast-Aware (PixelOE)",
  "Box Average",
  "Nearest Neighbor"
}

local DITHER_OPTIONS = {
  "None (Clean)",
  "Ordered Bayer 2x2 (Subtle)"
}

local PRECISION_OPTIONS = {
  "Auto (Safe Fallback)",
  "Force bfloat16",
  "Force float16",
  "Force float32"
}

local MEMORY_MODE_OPTIONS = {
  "Balanced (Auto-Free After 2 min)",
  "Low RAM (Unload After Sprite)",
  "Ultra-Low RAM (Low Peak + Unload)",
  "Keep Warm (15 min Fast Mode)"
}

local TARGET_SIZE_OPTIONS = { "16", "24", "32", "48", "64", "96", "128", "256" }

local RD_STYLE_OPTIONS = {
  "rd_fast__default",
  "rd_plus__default",
  "rd_pro__default",
  "rd_pro__spritesheet"
}

local SETTING_KEYS = {
  "model_mode",
  "model_select",
  "lora_select",
  "custom_model_path",
  "custom_lora_path",
  "rd_api_key",
  "rd_style",
  "speed_preset",
  "bg_mode",
  "palette_mode",
  "downscale_mode",
  "dither_mode",
  "precision_mode",
  "memory_mode",
  "palette_count",
  "alpha_cutoff",
  "lora_scale_pct",
  "prompt",
  "neg_prompt",
  "target_size",
  "steps",
  "cfg",
  "seed",
  "bw_mode",
  "smart_prompt",
  "add_outline",
  "auto_center"
}

local function listContains(tbl, val)
  for _, v in ipairs(tbl) do
    if v == val then return true end
  end
  return false
end

local function ensureOption(val, validOpts, fallback)
  if type(val) == "string" and listContains(validOpts, val) then
    return val
  end
  return fallback
end

local function normalizeModelMode(val)
  if type(val) ~= "string" then return "Local SDXL" end
  local low = val:lower()
  if low:find("retro") or low:find("cloud") then
    return "Retro Diffusion Cloud"
  elseif low:find("1%.5") or low:find("sd15") then
    return "Local SD 1.5"
  elseif low:find("online") or low:find("^auto") then
    return "Auto Online SDXL"
  else
    return "Local SDXL"
  end
end

local function safeReadKey(obj, key)
  local ok, val = pcall(function() return obj[key] end)
  if ok then return val end
  return nil
end

local function ensureDir(dir)
  if not dir or dir == "" then return end
  if app.fs.makeAllDirectories then
    pcall(function() app.fs.makeAllDirectories(dir) end)
  elseif app.fs.makeDirectory then
    pcall(function() app.fs.makeDirectory(dir) end)
  end
end

local function isWindowsOS()
  if app.os and app.os.windows ~= nil then
    return app.os.windows
  end
  return package.config:sub(1, 1) == "\\"
end

local function normalizeWinPath(p)
  if type(p) ~= "string" then return "" end
  return p:gsub("/", "\\")
end

local function isWorkerHeartbeatFresh(queueDir)
  if not queueDir or queueDir == "" then return false end
  local hbFile = app.fs.joinPath(queueDir, "heartbeat.txt")
  local verFile = app.fs.joinPath(queueDir, "worker_version.txt")
  local f = io.open(hbFile, "r")
  if not f then return false end
  local raw = f:read("*l")
  f:close()
  local hb = tonumber(raw)
  if not hb or math.abs(os.time() - hb) > 8 then return false end

  local vf = io.open(verFile, "r")
  if not vf then return false end
  local ver = (vf:read("*l") or ""):gsub("^%s+", ""):gsub("%s+$", "")
  vf:close()
  return ver == WORKER_VERSION
end

local function isHelperAlive(helperDir)
  if not helperDir or helperDir == "" then return false end
  local hbFile = app.fs.joinPath(helperDir, "helper_heartbeat.txt")
  local verFile = app.fs.joinPath(helperDir, "helper_version.txt")
  local f = io.open(hbFile, "r")
  if not f then return false end
  local raw = f:read("*l")
  f:close()
  local hb = tonumber(raw)
  if not hb or math.abs(os.time() - hb) > 8 then return false end

  local vf = io.open(verFile, "r")
  if not vf then return false end
  local ver = (vf:read("*l") or ""):gsub("^%s+", ""):gsub("%s+$", "")
  vf:close()
  return ver == WORKER_VERSION
end

local function writeIpcCommand(targetDir, payloadTbl)
  local encoded = json.encode(payloadTbl)
  local cmdId = tostring(os.time()) .. "_" .. tostring(math.random(10000, 99999))
  local tmpFile = app.fs.joinPath(targetDir, "cmd_" .. cmdId .. ".tmp")
  local cmdFile = app.fs.joinPath(targetDir, "cmd_" .. cmdId .. ".json")
  local f = io.open(tmpFile, "w")
  if not f then return false end
  f:write(encoded)
  f:close()
  local ok = pcall(os.rename, tmpFile, cmdFile)
  if not ok then
    local f2 = io.open(cmdFile, "w")
    if f2 then
      f2:write(encoded)
      f2:close()
      pcall(os.remove, tmpFile)
      return true
    end
    pcall(os.remove, tmpFile)
    return false
  end
  return true
end

-- Fast Path: dispatch to lightweight ~12MB ui_helper.py OR warm worker.py
-- (pure Lua io.open ~0.1ms, ZERO os.execute(), 0ms Aseprite UI block!).
local function dispatchToIpc(helperDir, queueDir, mode, arg1, arg2, arg3)
  if mode == "run_worker" then
    if isHelperAlive(helperDir) then
      return writeIpcCommand(helperDir, {
        action = "run_worker",
        python_exe = arg1,
        script_path = arg2,
        queue_dir = arg3
      })
    end
    return false
  end

  if not arg1 or arg1 == "" then return false end
  local payload = { action = mode, path = arg1 }
  if isHelperAlive(helperDir) then
    return writeIpcCommand(helperDir, payload)
  end
  if isWorkerHeartbeatFresh(queueDir) then
    return writeIpcCommand(queueDir, payload)
  end
  return false
end

local function signalStopHelper(helperDir)
  if not helperDir or helperDir == "" then return end
  local stopFile = app.fs.joinPath(helperDir, "helper_stop.flag")
  local sf = io.open(stopFile, "w")
  if sf then
    sf:write("STOP")
    sf:close()
  end
end

-- Runs a fallback OS command on the next UI tick so button click feedback & status text repaint immediately.
local function runDeferred(fn)
  if activeDeferredTimer then
    pcall(function() activeDeferredTimer:stop() end)
    activeDeferredTimer = nil
  end
  if Timer then
    activeDeferredTimer = Timer{
      interval = 0.01,
      ontick = function()
        if activeDeferredTimer then
          activeDeferredTimer:stop()
          activeDeferredTimer = nil
        end
        pcall(fn)
      end
    }
    activeDeferredTimer:start()
  else
    pcall(fn)
  end
end

local function startHiddenPython(pluginPath, pyExe, scriptPath, targetDir)
  if isWindowsOS() then
    local winPy = normalizeWinPath(pyExe)
    local winScript = normalizeWinPath(scriptPath)
    local winDir = normalizeWinPath(targetDir)
    local lowPy = winPy:lower()
    -- pythonw.exe is already a native GUI subsystem executable: zero console window, zero wscript.exe, zero .vbs AMSI scan!
    if lowPy:match("pythonw%.exe$") or lowPy == "pythonw" then
      os.execute(string.format('start "" "%s" "%s" "%s"', winPy, winScript, winDir))
    else
      local launcher = normalizeWinPath(app.fs.joinPath(pluginPath, "launcher.vbs"))
      os.execute(string.format(
        'start "" wscript.exe //B //Nologo "%s" "run_worker" "%s" "%s" "%s"',
        launcher, winPy, winScript, winDir
      ))
    end
  else
    os.execute(string.format('"%s" "%s" "%s" >/dev/null 2>&1 &', pyExe, scriptPath, targetDir))
  end
end

-- Best-practice non-blocking external launcher:
-- [1] Warm ~12MB stdlib ui_helper.py (or warm worker.py) -> pure Lua JSON IPC (0ms UI freeze, foreground Win32 open!)
-- [2] Cold lazy-start: if Python is installed, pre-queue the command & start pythonw ui_helper.py directly (zero VBS/AMSI!)
--     so the folder opens foreground AND every subsequent click is 0ms freeze without ever freezing window startup!
local function launchAsync(pluginPath, helperDir, queueDir, mode, arg1, arg2, arg3, pyExeHint)
  if dispatchToIpc(helperDir, queueDir, mode, arg1, arg2, arg3) then
    return
  end

  local isWin = isWindowsOS()

  -- Lazy-start ui_helper.py on the very first cold UI action (folder/log/bat) when Python is available
  if isWin and mode ~= "run_worker" and mode ~= "run_helper" and arg1 and arg1 ~= "" and pyExeHint and pyExeHint ~= "" and pyExeHint ~= "pythonw" then
    local helperScript = app.fs.joinPath(pluginPath, "ui_helper.py")
    if app.fs.isFile(pyExeHint) and app.fs.isFile(helperScript) then
      if mode == "open_folder" then ensureDir(arg1) end
      if writeIpcCommand(helperDir, { action = mode, path = arg1 }) then
        runDeferred(function()
          startHiddenPython(pluginPath, pyExeHint, helperScript, helperDir)
        end)
        return
      end
    end
  end

  if isWin then
    if mode == "open_folder" and arg1 then
      ensureDir(arg1)
      local winPath = normalizeWinPath(arg1)
      runDeferred(function()
        os.execute(string.format('start "" "%s"', winPath))
      end)
    elseif mode == "open_file" and arg1 then
      local winPath = normalizeWinPath(arg1)
      runDeferred(function()
        os.execute(string.format('start "" notepad.exe "%s"', winPath))
      end)
    elseif mode == "run_bat" and arg1 then
      local winPath = normalizeWinPath(arg1)
      local batDir = normalizeWinPath(app.fs.filePath(arg1) or pluginPath)
      runDeferred(function()
        os.execute(string.format('start "" /D "%s" "%s"', batDir, winPath))
      end)
    elseif (mode == "run_worker" or mode == "run_helper") and arg1 and arg2 and arg3 then
      startHiddenPython(pluginPath, arg1, arg2, arg3)
    end
  else
    if mode == "open_folder" and arg1 then
      ensureDir(arg1)
      runDeferred(function()
        if app.os and app.os.macos then
          os.execute(string.format('open "%s" >/dev/null 2>&1 &', arg1))
        else
          os.execute(string.format('xdg-open "%s" >/dev/null 2>&1 &', arg1))
        end
      end)
    elseif mode == "open_file" and arg1 then
      runDeferred(function()
        if app.os and app.os.macos then
          os.execute(string.format('open -t "%s" >/dev/null 2>&1 &', arg1))
        else
          os.execute(string.format('xdg-open "%s" >/dev/null 2>&1 &', arg1))
        end
      end)
    elseif (mode == "run_worker" or mode == "run_helper") and arg1 and arg2 and arg3 then
      startHiddenPython(pluginPath, arg1, arg2, arg3)
    end
  end
end

local function getActiveAsepritePalette()
  local spr = app.activeSprite
  if not spr or not spr.palettes or #spr.palettes == 0 then
    return {}, nil
  end
  local pal = spr.palettes[1]
  local n = #pal
  if n < 2 then return {}, nil end
  local limit = math.min(n, 256)
  local colors = {}
  local seen = {}
  for i = 0, limit - 1 do
    local c = pal:getColor(i)
    if c and c.alpha > 0 then
      local key = c.red .. "," .. c.green .. "," .. c.blue
      if not seen[key] then
        seen[key] = true
        table.insert(colors, { c.red, c.green, c.blue })
      end
    end
  end
  return colors, pal
end

local function getMainLogPath(baseDir)
  return app.fs.joinPath(baseDir, "localsprite_log.txt")
end

local function appendExtensionLog(baseDir, message)
  if not baseDir or baseDir == "" then return end
  ensureDir(baseDir)
  local mainLog = getMainLogPath(baseDir)
  local ts = os.date("%Y-%m-%d %H:%M:%S")
  local lf = io.open(mainLog, "a")
  if lf then
    lf:write(string.format("[%s] %s\n", ts, tostring(message or "")))
    lf:close()
  end
end

local function ensureLogFileReady(baseDir, gpuNotice, modelsDir, lorasDir)
  ensureDir(baseDir)
  local mainLog = getMainLogPath(baseDir)
  if not app.fs.isFile(mainLog) then
    local lf = io.open(mainLog, "w")
    if lf then
      local ts = os.date("%Y-%m-%d %H:%M:%S")
      local aseVer = tostring(app.version or "unknown")
      local osName = isWindowsOS() and "Windows" or ((app.os and app.os.macos) and "macOS" or "Linux")
      lf:write(string.format("============================================================\n"))
      lf:write(string.format("LocalSprite v%s Log File\n", WORKER_VERSION))
      lf:write(string.format("Created    : %s\n", ts))
      lf:write(string.format("OS         : %s\n", osName))
      lf:write(string.format("Aseprite   : %s\n", aseVer))
      lf:write(string.format("GPU        : %s\n", tostring(gpuNotice or "Pending detection")))
      lf:write(string.format("Models Dir : %s\n", tostring(modelsDir or "")))
      lf:write(string.format("LoRAs Dir  : %s\n", tostring(lorasDir or "")))
      lf:write(string.format("============================================================\n"))
      lf:write(string.format("[%s] [UI] Log file initialized. Run a generation to record worker diagnostics.\n", ts))
      lf:close()
    end
  end
  return mainLog
end

local function showSafeErrorDialog(pluginPath, helperDir, queueDir, baseDir, rawErr)
  local fullText = tostring(rawErr or "Unknown error.")
  local logFile = app.fs.joinPath(baseDir, "last_error.log")

  local lf = io.open(logFile, "w")
  if lf then
    lf:write(fullText)
    lf:close()
  end
  appendExtensionLog(baseDir, "[UI ERROR] " .. fullText)

  local summary = fullText:match("^(.-)%-%-%- Full Traceback %-%-%-") or fullText
  summary = summary:gsub("\r\n", "\n"):gsub("\r", "\n"):gsub("^%s+", ""):gsub("%s+$", "")

  local lines = {}
  local maxLineLen = 64
  local maxLines = 6
  local truncated = (#fullText > #summary)

  for rawLine in (summary .. "\n"):gmatch("(.-)\n") do
    local s = rawLine:gsub("\t", "  ")
    if s == "" then
      if #lines < maxLines and #lines > 0 then
        table.insert(lines, " ")
      end
    else
      while #s > 0 do
        if #lines >= maxLines then
          truncated = true
          break
        end
        if #s <= maxLineLen then
          table.insert(lines, s)
          s = ""
        else
          table.insert(lines, s:sub(1, maxLineLen))
          s = s:sub(maxLineLen + 1)
        end
      end
    end
    if #lines >= maxLines then break end
  end

  if #lines == 0 then
    table.insert(lines, "An error occurred during generation.")
  end

  if activeErrDlg then
    pcall(function() activeErrDlg:close() end)
    activeErrDlg = nil
  end

  local errDlg = Dialog{
    title = "LocalSprite - Error",
    onclose = function()
      activeErrDlg = nil
    end
  }
  activeErrDlg = errDlg

  for i, ln in ipairs(lines) do
    errDlg:label{ id = "err_l_" .. tostring(i), text = ln }
    errDlg:newrow()
  end

  if truncated then
    errDlg:separator()
    errDlg:label{ id = "err_more", text = "(Full details saved to last_error.log)" }
    errDlg:newrow()
  end

  errDlg:separator()
  errDlg:button{
    id = "open_log",
    text = "Open Full Error Log",
    onclick = function()
      launchAsync(pluginPath, helperDir, queueDir, "open_file", logFile, nil, nil, cachedPythonExe)
    end
  }
  errDlg:button{
    id = "close_err",
    text = "Close",
    focus = true,
    onclick = function()
      errDlg:close()
    end
  }

  errDlg:show{ wait = false }
end

local function readGpuNotice(queueDir)
  local gpuFile = app.fs.joinPath(queueDir, "gpu_info.json")
  local f = io.open(gpuFile, "r")
  if not f then
    return "Auto-detecting GPU on 1st run (bf16/fp16/fp32 fallback)"
  end
  local raw = f:read("*a")
  f:close()
  local ok, parsed = pcall(json.decode, raw)
  if ok and parsed ~= nil then
    local notice = safeReadKey(parsed, "notice")
    if type(notice) == "string" and notice ~= "" then
      return notice
    end
  end
  return "Auto-detecting GPU on 1st run (bf16/fp16/fp32 fallback)"
end

local function getBaseDirs()
  if not cachedPaths then
    local userProfile = os.getenv("USERPROFILE") or os.getenv("HOME") or app.fs.userConfigPath
    local baseDir = app.fs.joinPath(userProfile, "LocalSprite")
    local modelsDir = app.fs.joinPath(baseDir, "models")
    local lorasDir = app.fs.joinPath(baseDir, "loras")
    local legacyBaseDir = app.fs.joinPath(userProfile, "AsepritePixelAI")
    local legacyModelsDir = app.fs.joinPath(legacyBaseDir, "models")
    local legacyLorasDir = app.fs.joinPath(legacyBaseDir, "loras")
    local queueDir = app.fs.joinPath(app.fs.tempPath, "LocalSprite_Worker_v108")
    local helperDir = app.fs.joinPath(app.fs.tempPath, "LocalSprite_Helper_v108")

    ensureDir(baseDir)
    ensureDir(modelsDir)
    ensureDir(lorasDir)
    ensureDir(queueDir)
    ensureDir(helperDir)

    cachedPaths = {
      baseDir = baseDir,
      modelsDir = modelsDir,
      lorasDir = lorasDir,
      queueDir = queueDir,
      helperDir = helperDir,
      legacyBaseDir = legacyBaseDir,
      legacyModelsDir = legacyModelsDir,
      legacyLorasDir = legacyLorasDir
    }
  end

  return cachedPaths.baseDir, cachedPaths.modelsDir, cachedPaths.lorasDir, cachedPaths.queueDir,
         cachedPaths.legacyBaseDir, cachedPaths.legacyModelsDir, cachedPaths.legacyLorasDir, cachedPaths.helperDir
end

local function scheduleLegacyCleanup()
  if legacyWorkersCleaned then return end
  legacyWorkersCleaned = true
  if activeCleanupTimer then
    pcall(function() activeCleanupTimer:stop() end)
    activeCleanupTimer = nil
  end
  if not Timer then return end
  activeCleanupTimer = Timer{
    interval = 1.5,
    ontick = function()
      if activeCleanupTimer then
        activeCleanupTimer:stop()
        activeCleanupTimer = nil
      end
      local oldQueues = {
        "AsepritePixelAI_Worker", "AsepritePixelAI_Worker_v182", "AsepritePixelAI_Worker_v183",
        "AsepritePixelAI_Worker_v184", "AsepritePixelAI_Worker_v190", "AsepritePixelAI_Worker_v191",
        "LocalSprite_Worker_v100", "LocalSprite_Worker_v101", "LocalSprite_Worker_v102",
        "LocalSprite_Worker_v103", "LocalSprite_Worker_v104", "LocalSprite_Worker_v105", "LocalSprite_Worker_v106", "LocalSprite_Worker_v107"
      }
      for _, name in ipairs(oldQueues) do
        local oldQ = app.fs.joinPath(app.fs.tempPath, name)
        if app.fs.isFile(app.fs.joinPath(oldQ, "heartbeat.txt")) then
          local sf = io.open(app.fs.joinPath(oldQ, "stop.flag"), "w")
          if sf then sf:write("STOP"); sf:close() end
        end
      end
      for _, hName in ipairs({ "LocalSprite_Helper_v104", "LocalSprite_Helper_v105", "LocalSprite_Helper_v106", "LocalSprite_Helper_v107" }) do
        local oldHelper = app.fs.joinPath(app.fs.tempPath, hName)
        if app.fs.isFile(app.fs.joinPath(oldHelper, "helper_heartbeat.txt")) then
          local sf = io.open(app.fs.joinPath(oldHelper, "helper_stop.flag"), "w")
          if sf then sf:write("STOP"); sf:close() end
        end
      end
    end
  }
  activeCleanupTimer:start()
end

local function scanModelFilesMulti(dirs, excludeLcm)
  local found = {}
  local pathMap = {}
  for _, dir in ipairs(dirs) do
    if dir and app.fs.isDirectory(dir) then
      local ok, files = pcall(app.fs.listFiles, dir)
      if ok and type(files) == "table" then
        for _, fname in ipairs(files) do
          local low = fname:lower()
          local isModel = low:match("%.safetensors$") or low:match("%.ckpt$")
          if isModel and not (excludeLcm and low:find("lcm%-lora")) then
            if not pathMap[fname] then
              pathMap[fname] = app.fs.joinPath(dir, fname)
              table.insert(found, fname)
            end
          end
        end
      end
    end
  end
  table.sort(found)
  return found, pathMap
end

local function buildModelDropdown(modelDirs, savedSelection)
  local files, pathMap = scanModelFilesMulti(modelDirs, false)
  local opts = {}
  for _, f in ipairs(files) do
    table.insert(opts, f)
  end
  if #opts == 0 then
    table.insert(opts, NO_MODEL_OPT)
  end
  table.insert(opts, CUSTOM_MODEL_OPT)

  local chosen = savedSelection
  if not chosen or not listContains(opts, chosen) then
    if listContains(opts, "DreamShaperXL_Lightning-SFW.safetensors") then
      chosen = "DreamShaperXL_Lightning-SFW.safetensors"
    elseif listContains(opts, "sd_xl_base_1.0.safetensors") then
      chosen = "sd_xl_base_1.0.safetensors"
    else
      chosen = opts[1]
    end
  end
  return opts, chosen, pathMap
end

local function buildLoraDropdown(loraDirs, savedSelection)
  local files, pathMap = scanModelFilesMulti(loraDirs, true)
  local opts = { NONE_LORA_OPT }
  for _, f in ipairs(files) do
    table.insert(opts, f)
  end
  table.insert(opts, CUSTOM_LORA_OPT)

  local chosen = savedSelection
  if not chosen or not listContains(opts, chosen) then
    if listContains(opts, "pixel-art-xl.safetensors") then
      chosen = "pixel-art-xl.safetensors"
    elseif #files > 0 then
      chosen = files[1]
    else
      chosen = NONE_LORA_OPT
    end
  end
  return opts, chosen, pathMap
end

-- Resolves the TRUE active folder containing the user's selected checkpoint/LoRA
-- (custom file folder -> selected file's actual folder -> LocalSprite folder -> legacy AsepritePixelAI folder -> LocalSprite folder).
local function resolveActiveFolder(selectedName, pathMap, primaryDir, legacyDir, customFilePath, customOpt)
  if selectedName == customOpt and customFilePath and customFilePath ~= "" then
    local customDir = app.fs.filePath(customFilePath)
    if customDir and customDir ~= "" and app.fs.isDirectory(customDir) then
      return customDir
    end
  end
  if selectedName and pathMap and pathMap[selectedName] then
    local mappedDir = app.fs.filePath(pathMap[selectedName])
    if mappedDir and mappedDir ~= "" and app.fs.isDirectory(mappedDir) then
      return mappedDir
    end
  end
  -- Check any already-scanned entry in pathMap before touching disk
  if pathMap then
    for _, fullPath in pairs(pathMap) do
      local d = app.fs.filePath(fullPath)
      if d and d ~= "" and app.fs.isDirectory(d) then
        return d
      end
    end
  end
  ensureDir(primaryDir)
  return primaryDir
end

local function isWorkerAlive(queueDir)
  return isWorkerHeartbeatFresh(queueDir)
end

local function signalStopWorker(queueDir)
  if not queueDir or queueDir == "" then return end
  local stopFile = app.fs.joinPath(queueDir, "stop.flag")
  local sf = io.open(stopFile, "w")
  if sf then
    sf:write("STOP")
    sf:close()
  end
end

local function loadSettings(baseDir, legacyBaseDir, prefs)
  local defaults = {
    settings_version = WORKER_VERSION,
    model_mode = "Local SDXL",
    model_select = "DreamShaperXL_Lightning-SFW.safetensors",
    lora_select = "pixel-art-xl.safetensors",
    custom_model_path = "",
    custom_lora_path = "",
    rd_api_key = "",
    rd_style = "rd_fast__default",
    speed_preset = "High Quality (25 steps - Best)",
    bg_mode = "Remove BG (Smart AI - silueta)",
    palette_mode = "Auto Quantize (CIELAB)",
    downscale_mode = "K-Centroid + Auto-Grid (Best)",
    dither_mode = "None (Clean)",
    precision_mode = "Auto (Safe Fallback)",
    memory_mode = "Balanced (Auto-Free After 2 min)",
    palette_count = 16,
    alpha_cutoff = 128,
    lora_scale_pct = 100,
    prompt = "top-down RPG fantasy knight holding a silver sword, crisp outlines, game sprite",
    neg_prompt = "3d render, photo, realistic, blurry, smooth shading, anti-aliasing, noisy, drop shadow, cropped, multiple views",
    target_size = "64",
    steps = 25,
    cfg = 7,
    seed = -1,
    bw_mode = false,
    smart_prompt = true,
    add_outline = false,
    auto_center = true
  }

  local settingsFile = app.fs.joinPath(baseDir, "settings.json")
  local f = io.open(settingsFile, "r")
  if not f and legacyBaseDir then
    f = io.open(app.fs.joinPath(legacyBaseDir, "settings.json"), "r")
  end
  if f then
    local raw = f:read("*a")
    f:close()
    local ok, parsed = pcall(json.decode, raw)
    if ok and parsed ~= nil then
      local savedVer = safeReadKey(parsed, "settings_version")
      local isModern = (
        type(savedVer) == "string"
        and (savedVer:match("^1%.0") or savedVer:match("^1%.8") or savedVer:match("^1%.9") or savedVer:match("^2%."))
      )

      if isModern then
        for _, k in ipairs(SETTING_KEYS) do
          local v = safeReadKey(parsed, k)
          if v ~= nil then
            defaults[k] = v
          end
        end
        if savedVer:match("^1%.8") and defaults.downscale_mode == "Crisp Grid Snap (Recommended)" then
          defaults.downscale_mode = "K-Centroid + Auto-Grid (Best)"
        end
      else
        local legacyPrompt = safeReadKey(parsed, "prompt")
        if type(legacyPrompt) == "string" and legacyPrompt ~= "" then defaults.prompt = legacyPrompt end
        local legacyNeg = safeReadKey(parsed, "neg_prompt")
        if type(legacyNeg) == "string" and legacyNeg ~= "" then defaults.neg_prompt = legacyNeg end
        local legacyKey = safeReadKey(parsed, "rd_api_key")
        if type(legacyKey) == "string" and legacyKey ~= "" then defaults.rd_api_key = legacyKey end
        local legacyStyle = safeReadKey(parsed, "rd_style")
        if type(legacyStyle) == "string" and legacyStyle ~= "" then defaults.rd_style = legacyStyle end
      end
    end
  end

  if prefs then
    for _, k in ipairs(SETTING_KEYS) do
      if prefs[k] ~= nil then
        defaults[k] = prefs[k]
      end
    end
  end

  if defaults.rd_api_key == "" then
    local keyFiles = { app.fs.joinPath(baseDir, "rd_api_key.txt") }
    if legacyBaseDir then
      table.insert(keyFiles, app.fs.joinPath(legacyBaseDir, "rd_api_key.txt"))
    end
    for _, kfPath in ipairs(keyFiles) do
      local kf = io.open(kfPath, "r")
      if kf then
        local key = kf:read("*l") or ""
        kf:close()
        key = key:gsub("^%s+", ""):gsub("%s+$", "")
        if key ~= "" then
          defaults.rd_api_key = key
          break
        end
      end
    end
  end

  defaults.model_mode = normalizeModelMode(defaults.model_mode)
  defaults.speed_preset = ensureOption(defaults.speed_preset, SPEED_PRESET_OPTIONS, "High Quality (25 steps - Best)")
  defaults.bg_mode = ensureOption(defaults.bg_mode, BG_MODE_OPTIONS, "Remove BG (Smart AI - silueta)")
  defaults.palette_mode = ensureOption(defaults.palette_mode, PALETTE_MODE_OPTIONS, "Auto Quantize (CIELAB)")
  defaults.downscale_mode = ensureOption(defaults.downscale_mode, DOWNSCALE_OPTIONS, "K-Centroid + Auto-Grid (Best)")
  defaults.dither_mode = ensureOption(defaults.dither_mode, DITHER_OPTIONS, "None (Clean)")
  defaults.precision_mode = ensureOption(defaults.precision_mode, PRECISION_OPTIONS, "Auto (Safe Fallback)")
  defaults.memory_mode = ensureOption(defaults.memory_mode, MEMORY_MODE_OPTIONS, "Balanced (Auto-Free After 2 min)")
  defaults.target_size = ensureOption(tostring(defaults.target_size or "64"), TARGET_SIZE_OPTIONS, "64")
  defaults.rd_style = ensureOption(defaults.rd_style, RD_STYLE_OPTIONS, "rd_fast__default")

  return defaults
end

local function saveSettings(baseDir, prefs, data)
  if not data then return end

  local toSave = {
    settings_version = WORKER_VERSION,
    model_mode = normalizeModelMode(data.model_mode),
    model_select = data.model_select,
    lora_select = data.lora_select,
    custom_model_path = data.custom_model_path or "",
    custom_lora_path = data.custom_lora_path or "",
    rd_api_key = (data.rd_api_key or ""):gsub("^%s+", ""):gsub("%s+$", ""),
    rd_style = ensureOption(data.rd_style, RD_STYLE_OPTIONS, "rd_fast__default"),
    speed_preset = ensureOption(data.speed_preset, SPEED_PRESET_OPTIONS, "High Quality (25 steps - Best)"),
    bg_mode = ensureOption(data.bg_mode, BG_MODE_OPTIONS, "Remove BG (Smart AI - silueta)"),
    palette_mode = ensureOption(data.palette_mode, PALETTE_MODE_OPTIONS, "Auto Quantize (CIELAB)"),
    downscale_mode = ensureOption(data.downscale_mode, DOWNSCALE_OPTIONS, "K-Centroid + Auto-Grid (Best)"),
    dither_mode = ensureOption(data.dither_mode, DITHER_OPTIONS, "None (Clean)"),
    precision_mode = ensureOption(data.precision_mode, PRECISION_OPTIONS, "Auto (Safe Fallback)"),
    memory_mode = ensureOption(data.memory_mode, MEMORY_MODE_OPTIONS, "Balanced (Auto-Free After 2 min)"),
    palette_count = math.floor(tonumber(data.palette_count) or 16),
    alpha_cutoff = math.floor(tonumber(data.alpha_cutoff) or 128),
    lora_scale_pct = math.floor(tonumber(data.lora_scale_pct) or 100),
    prompt = data.prompt or "",
    neg_prompt = data.neg_prompt or "",
    target_size = ensureOption(tostring(data.target_size or "64"), TARGET_SIZE_OPTIONS, "64"),
    steps = math.floor(tonumber(data.steps) or 25),
    cfg = math.floor(tonumber(data.cfg) or 7),
    seed = math.floor(tonumber(data.seed) or -1),
    bw_mode = (data.bw_mode == true),
    smart_prompt = (data.smart_prompt == true),
    add_outline = (data.add_outline == true),
    auto_center = (data.auto_center == true)
  }

  if prefs then
    for _, k in ipairs(SETTING_KEYS) do
      if toSave[k] ~= nil then
        prefs[k] = toSave[k]
      end
    end
    prefs.settings_version = WORKER_VERSION
  end

  local ok, encoded = pcall(json.encode, toSave)
  if ok and encoded and encoded ~= lastSavedJson then
    local settingsFile = app.fs.joinPath(baseDir, "settings.json")
    local f = io.open(settingsFile, "w")
    if f then
      f:write(encoded)
      f:close()
      lastSavedJson = encoded
    end
  end
end

local function resolvePythonExe(pluginPath, baseDir, legacyBaseDir, forceRefresh)
  if (not forceRefresh) and cachedPythonExe and cachedPythonExe ~= "" then
    return cachedPythonExe
  end
  local pyExe = nil
  local candidates = {
    app.fs.joinPath(pluginPath, "python_path.txt"),
    app.fs.joinPath(baseDir, "python_path.txt")
  }
  if legacyBaseDir then
    table.insert(candidates, app.fs.joinPath(legacyBaseDir, "python_path.txt"))
  end
  for _, pathFile in ipairs(candidates) do
    local pf = io.open(pathFile, "r")
    if pf then
      local saved = pf:read("*l")
      pf:close()
      if saved then
        saved = saved:gsub("^%s+", ""):gsub("%s+$", "")
        if app.fs.isFile(saved) then
          pyExe = saved
          break
        end
      end
    end
  end

  if not pyExe then
    local localAppData = os.getenv("LOCALAPPDATA")
    if localAppData then
      local py311 = app.fs.joinPath(localAppData, "Programs", "Python", "Python311", "python.exe")
      if app.fs.isFile(py311) then
        pyExe = py311
      end
    end
  end

  if pyExe then
    local pyw = pyExe:gsub("python%.exe$", "pythonw.exe")
    if app.fs.isFile(pyw) then
      cachedPythonExe = pyw
      return pyw
    end
    cachedPythonExe = pyExe
    return pyExe
  end

  return "pythonw"
end

function init(plugin)
  plugin:newCommand{
    id = "LocalSprite",
    title = "LocalSprite...",
    group = "file_scripts",
    onclick = function()
      if activePollTimer then
        activePollTimer:stop()
        activePollTimer = nil
      end
      if activeDlg then
        pcall(function() activeDlg:close() end)
        activeDlg = nil
      end

      local baseDir, modelsDir, lorasDir, queueDir, legacyBaseDir, legacyModelsDir, legacyLorasDir, helperDir = getBaseDirs()
      local modelDirs = { modelsDir, legacyModelsDir }
      local loraDirs = { lorasDir, legacyLorasDir }
      local prefs = plugin.preferences
      local cfg = loadSettings(baseDir, legacyBaseDir, prefs)
      local modelOpts, modelChosen, modelPathMap = buildModelDropdown(modelDirs, cfg.model_select)
      local loraOpts, loraChosen, loraPathMap = buildLoraDropdown(loraDirs, cfg.lora_select)
      local warm = isWorkerAlive(queueDir)
      local gpuNotice = readGpuNotice(queueDir)
      local isGenerating = false
      local uiReady = false

      if activeSaveTimer then
        activeSaveTimer:stop()
        activeSaveTimer = nil
      end

      local dlg = nil
      local saveDirty = false
      local lastEditClock = 0

      local function persistNow()
        saveDirty = false
        if activeSaveTimer then
          activeSaveTimer:stop()
        end
        if uiReady and dlg and dlg.data then
          pcall(saveSettings, baseDir, prefs, dlg.data)
        end
      end

      -- Single reusable debounced Timer: zero Timer allocations while typing or tweaking controls!
      activeSaveTimer = Timer{
        interval = 0.25,
        ontick = function()
          if not saveDirty then
            if activeSaveTimer then activeSaveTimer:stop() end
            return
          end
          if (os.clock() - lastEditClock) >= 0.45 then
            saveDirty = false
            if activeSaveTimer then activeSaveTimer:stop() end
            if uiReady and dlg and dlg.data then
              pcall(saveSettings, baseDir, prefs, dlg.data)
            end
          end
        end
      }

      local function scheduleSave()
        if not uiReady then return end
        saveDirty = true
        lastEditClock = os.clock()
        if activeSaveTimer and not activeSaveTimer.isRunning then
          activeSaveTimer:start()
        end
      end

      local function rememberWindowBounds()
        if prefs and dlg and dlg.bounds then
          local b = dlg.bounds
          if b.x and b.y and b.x >= 0 and b.y >= 0 and b.width and b.width > 100 then
            prefs.win_x = b.x
            prefs.win_y = b.y
          end
        end
      end

      dlg = Dialog{
        title = "LocalSprite (v" .. WORKER_VERSION .. ")",
        onclose = function()
          rememberWindowBounds()
          persistNow()
          if activeSaveTimer then
            activeSaveTimer:stop()
            activeSaveTimer = nil
          end
          if activePollTimer then
            activePollTimer:stop()
            activePollTimer = nil
          end
          activeDlg = nil
        end
      }
      activeDlg = dlg

      local hasTabs = (dlg.tab ~= nil and dlg.endtabs ~= nil)

      -- ==================== TAB 1: GENERATE ====================
      if hasTabs then
        dlg:tab{ id = "tab_gen", text = "Generate" }
      end

      dlg:entry{
        id = "prompt",
        label = "Prompt:",
        text = cfg.prompt,
        onchange = scheduleSave
      }
      dlg:entry{
        id = "neg_prompt",
        label = "Negative:",
        text = cfg.neg_prompt,
        onchange = scheduleSave
      }
      dlg:combobox{
        id = "target_size",
        label = "Grid Size:",
        option = cfg.target_size,
        options = TARGET_SIZE_OPTIONS,
        onchange = scheduleSave
      }
      dlg:combobox{
        id = "speed_preset",
        label = "Quality:",
        option = cfg.speed_preset,
        options = SPEED_PRESET_OPTIONS,
        onchange = function()
          local p = dlg.data.speed_preset
          if p == "DreamShaper Lightning (6 steps - SDE)" then
            dlg:modify{ id = "steps", value = 6 }
            dlg:modify{ id = "cfg", value = 2 }
          elseif p == "Turbo 8-Step (LCM-LoRA)" then
            dlg:modify{ id = "steps", value = 8 }
            dlg:modify{ id = "cfg", value = 2 }
          elseif p == "Balanced (20 steps)" then
            dlg:modify{ id = "steps", value = 20 }
            dlg:modify{ id = "cfg", value = 7 }
          elseif p == "High Quality (25 steps - Best)" then
            dlg:modify{ id = "steps", value = 25 }
            dlg:modify{ id = "cfg", value = 7 }
          elseif p == "Ultra Detail (35 steps)" then
            dlg:modify{ id = "steps", value = 35 }
            dlg:modify{ id = "cfg", value = 7 }
          elseif p == "Creative (Euler a)" then
            dlg:modify{ id = "steps", value = 25 }
            dlg:modify{ id = "cfg", value = 7 }
          end
          scheduleSave()
        end
      }
      dlg:combobox{
        id = "bg_mode",
        label = "Background:",
        option = cfg.bg_mode,
        options = BG_MODE_OPTIONS,
        onchange = scheduleSave
      }
      dlg:combobox{
        id = "palette_mode",
        label = "Palette:",
        option = cfg.palette_mode,
        options = PALETTE_MODE_OPTIONS,
        onchange = scheduleSave
      }
      dlg:check{ id = "bw_mode", label = "Style:", text = "1930s B&W Mode", selected = cfg.bw_mode, onclick = scheduleSave }
      dlg:check{ id = "smart_prompt", text = "Smart Prompt Boost", selected = cfg.smart_prompt, onclick = scheduleSave }
      dlg:newrow()
      dlg:check{ id = "auto_center", label = "Polish:", text = "Auto-Center & Clean", selected = cfg.auto_center, onclick = scheduleSave }
      dlg:check{ id = "add_outline", text = "1px Ink Outline", selected = cfg.add_outline, onclick = scheduleSave }

      -- ==================== TAB 2: MODELS & LORA ====================
      if hasTabs then
        dlg:tab{ id = "tab_models", text = "Models" }
      else
        dlg:separator{ text = "Models & LoRA" }
      end

      dlg:combobox{
        id = "model_mode",
        label = "Engine:",
        option = cfg.model_mode,
        options = MODEL_MODE_OPTIONS,
        onchange = scheduleSave
      }
      local resettingDirWidget = false

      local function applyModelAutoTune(modelName)
        local sel = (modelName or ""):lower()
        if sel:find("lightning") then
          dlg:modify{ id = "speed_preset", option = "DreamShaper Lightning (6 steps - SDE)" }
          dlg:modify{ id = "steps", value = 6 }
          dlg:modify{ id = "cfg", value = 2 }
          dlg:modify{ id = "lora_scale_pct", value = 95 }
          dlg:modify{ id = "status_lbl", text = "DreamShaper Lightning selected -> auto-tuned (6 steps, CFG 2, SDE)" }
        elseif sel:find("sd_xl_base") then
          dlg:modify{ id = "speed_preset", option = "High Quality (25 steps - Best)" }
          dlg:modify{ id = "steps", value = 25 }
          dlg:modify{ id = "cfg", value = 7 }
          dlg:modify{ id = "lora_scale_pct", value = 115 }
        end
      end

      local function syncDirPickers()
        if not uiReady or not dlg or not dlg.data then return end
        local activeMDir = resolveActiveFolder(
          dlg.data.model_select, modelPathMap, modelsDir, legacyModelsDir,
          dlg.data.custom_model_path, CUSTOM_MODEL_OPT
        )
        local activeLDir = resolveActiveFolder(
          dlg.data.lora_select, loraPathMap, lorasDir, legacyLorasDir,
          dlg.data.custom_lora_path, CUSTOM_LORA_OPT
        )
        resettingDirWidget = true
        pcall(function()
          dlg:modify{ id = "open_models", filename = app.fs.joinPath(activeMDir, MODELS_DIR_LABEL) }
          dlg:modify{ id = "open_loras", filename = app.fs.joinPath(activeLDir, LORAS_DIR_LABEL) }
        end)
        resettingDirWidget = false
      end

      local initialModelsDir = resolveActiveFolder(
        modelChosen, modelPathMap, modelsDir, legacyModelsDir,
        cfg.custom_model_path, CUSTOM_MODEL_OPT
      )
      local initialLorasDir = resolveActiveFolder(
        loraChosen, loraPathMap, lorasDir, legacyLorasDir,
        cfg.custom_lora_path, CUSTOM_LORA_OPT
      )

      dlg:combobox{
        id = "model_select",
        label = "Model:",
        option = modelChosen,
        options = modelOpts,
        onchange = function()
          applyModelAutoTune(dlg.data.model_select)
          syncDirPickers()
          scheduleSave()
        end
      }
      dlg:combobox{
        id = "lora_select",
        label = "Style LoRA:",
        option = loraChosen,
        options = loraOpts,
        onchange = function()
          syncDirPickers()
          scheduleSave()
        end
      }
      dlg:slider{
        id = "lora_scale_pct",
        label = "LoRA (%):",
        min = 0,
        max = 200,
        value = math.max(0, math.min(200, math.floor(tonumber(cfg.lora_scale_pct) or 100))),
        onrelease = scheduleSave
      }
      dlg:button{
        id = "refresh_models",
        label = "Folders:",
        text = "Refresh Lists",
        onclick = function()
          local newMOpts, newMChosen, newMMap = buildModelDropdown(modelDirs, dlg.data.model_select)
          local newLOpts, newLChosen, newLMap = buildLoraDropdown(loraDirs, dlg.data.lora_select)
          modelPathMap = newMMap
          loraPathMap = newLMap
          dlg:modify{ id = "model_select", options = newMOpts, option = newMChosen }
          dlg:modify{ id = "lora_select", options = newLOpts, option = newLChosen }
          syncDirPickers()
          scheduleSave()
          dlg:modify{ id = "status_lbl", text = "Refreshed models & LoRAs folders." }
        end
      }
      -- Native C++ Aseprite File Dialogs pre-pointed to the active folders:
      -- 0ms freeze, zero os.execute(), zero Python boot, never opens minimized!
      dlg:file{
        id = "open_models",
        title = "Models Folder (Paste / Drop / Select .safetensors or .ckpt)",
        filename = app.fs.joinPath(initialModelsDir, MODELS_DIR_LABEL),
        open = true,
        filetypes = { "safetensors", "ckpt" },
        onchange = function()
          if resettingDirWidget then return end
          local picked = dlg.data.open_models or ""
          local newMOpts, newMChosen, newMMap = buildModelDropdown(modelDirs, dlg.data.model_select)
          modelPathMap = newMMap

          if picked ~= "" and app.fs.isFile(picked) then
            local fname = app.fs.fileName(picked)
            if newMMap[fname] and normalizeWinPath(newMMap[fname]):lower() == normalizeWinPath(picked):lower() then
              newMChosen = fname
              dlg:modify{ id = "model_select", options = newMOpts, option = newMChosen }
              applyModelAutoTune(newMChosen)
              dlg:modify{ id = "status_lbl", text = "Selected model: " .. fname }
            else
              dlg:modify{ id = "custom_model_path", filename = picked }
              dlg:modify{ id = "model_select", options = newMOpts, option = CUSTOM_MODEL_OPT }
              applyModelAutoTune(fname)
              dlg:modify{ id = "status_lbl", text = "Selected custom model: " .. fname }
            end
          else
            dlg:modify{ id = "model_select", options = newMOpts, option = newMChosen }
            dlg:modify{ id = "status_lbl", text = "Refreshed Models folder." }
          end

          syncDirPickers()
          scheduleSave()
        end
      }
      dlg:file{
        id = "open_loras",
        title = "LoRAs Folder (Paste / Drop / Select .safetensors)",
        filename = app.fs.joinPath(initialLorasDir, LORAS_DIR_LABEL),
        open = true,
        filetypes = { "safetensors" },
        onchange = function()
          if resettingDirWidget then return end
          local picked = dlg.data.open_loras or ""
          local newLOpts, newLChosen, newLMap = buildLoraDropdown(loraDirs, dlg.data.lora_select)
          loraPathMap = newLMap

          if picked ~= "" and app.fs.isFile(picked) then
            local fname = app.fs.fileName(picked)
            if newLMap[fname] and normalizeWinPath(newLMap[fname]):lower() == normalizeWinPath(picked):lower() then
              newLChosen = fname
              dlg:modify{ id = "lora_select", options = newLOpts, option = newLChosen }
              dlg:modify{ id = "status_lbl", text = "Selected LoRA: " .. fname }
            else
              dlg:modify{ id = "custom_lora_path", filename = picked }
              dlg:modify{ id = "lora_select", options = newLOpts, option = CUSTOM_LORA_OPT }
              dlg:modify{ id = "status_lbl", text = "Selected custom LoRA: " .. fname }
            end
          else
            dlg:modify{ id = "lora_select", options = newLOpts, option = newLChosen }
            dlg:modify{ id = "status_lbl", text = "Refreshed LoRAs folder." }
          end

          syncDirPickers()
          scheduleSave()
        end
      }
      dlg:label{ id = "custom_lbl", text = "Custom Path (if Dropdown = Browse Custom):" }
      dlg:file{
        id = "custom_model_path",
        label = "Custom Model:",
        title = "Select Local Checkpoint (.safetensors / .ckpt)",
        filename = cfg.custom_model_path,
        open = true,
        filetypes = { "safetensors", "ckpt" },
        onchange = function()
          if dlg.data.custom_model_path ~= "" then
            dlg:modify{ id = "model_select", option = CUSTOM_MODEL_OPT }
          end
          syncDirPickers()
          scheduleSave()
        end
      }
      dlg:file{
        id = "custom_lora_path",
        label = "Custom LoRA:",
        title = "Select Optional Local LoRA (.safetensors)",
        filename = cfg.custom_lora_path,
        open = true,
        filetypes = { "safetensors" },
        onchange = function()
          if dlg.data.custom_lora_path ~= "" then
            dlg:modify{ id = "lora_select", option = CUSTOM_LORA_OPT }
          end
          syncDirPickers()
          scheduleSave()
        end
      }

      -- ==================== TAB 3: TUNING SLIDERS ====================
      if hasTabs then
        dlg:tab{ id = "tab_tuning", text = "Tuning" }
      else
        dlg:separator{ text = "Tuning Sliders" }
      end

      dlg:slider{
        id = "steps",
        label = "Steps:",
        min = 4,
        max = 50,
        value = math.max(4, math.min(50, math.floor(tonumber(cfg.steps) or 25))),
        onrelease = scheduleSave
      }
      dlg:slider{
        id = "cfg",
        label = "CFG Scale:",
        min = 1,
        max = 15,
        value = math.max(1, math.min(15, math.floor(tonumber(cfg.cfg) or 7))),
        onrelease = scheduleSave
      }
      dlg:slider{
        id = "palette_count",
        label = "Auto Colors:",
        min = 0,
        max = 64,
        value = math.max(0, math.min(64, math.floor(tonumber(cfg.palette_count) or 16))),
        onrelease = scheduleSave
      }
      dlg:slider{
        id = "alpha_cutoff",
        label = "BG Cutoff:",
        min = 10,
        max = 240,
        value = math.max(10, math.min(240, math.floor(tonumber(cfg.alpha_cutoff) or 128))),
        onrelease = scheduleSave
      }
      dlg:combobox{
        id = "downscale_mode",
        label = "Pixelizer:",
        option = cfg.downscale_mode,
        options = DOWNSCALE_OPTIONS,
        onchange = scheduleSave
      }
      dlg:combobox{
        id = "dither_mode",
        label = "Dithering:",
        option = cfg.dither_mode,
        options = DITHER_OPTIONS,
        onchange = scheduleSave
      }
      dlg:combobox{
        id = "precision_mode",
        label = "GPU Precision:",
        option = cfg.precision_mode,
        options = PRECISION_OPTIONS,
        onchange = scheduleSave
      }
      dlg:combobox{
        id = "memory_mode",
        label = "RAM Mode:",
        option = cfg.memory_mode,
        options = MEMORY_MODE_OPTIONS,
        onchange = function()
          local mm = dlg.data.memory_mode or ""
          if (mm:find("Low RAM") or mm:find("Ultra")) and (not isGenerating) and isWorkerAlive(queueDir) then
            signalStopWorker(queueDir)
            dlg:modify{ id = "status_lbl", text = "Low-RAM mode active — idle worker stopped (0 MB RAM)." }
          end
          scheduleSave()
        end
      }
      dlg:number{
        id = "seed",
        label = "Seed (-1=rand):",
        text = tostring(cfg.seed),
        decimals = 0,
        onchange = scheduleSave
      }
      dlg:button{
        id = "reset_defaults",
        text = "Reset Best Quality Defaults",
        onclick = function()
          local sel = (dlg.data.model_select or ""):lower()
          dlg:modify{ id = "model_mode", option = "Local SDXL" }
          if sel:find("lightning") then
            dlg:modify{ id = "speed_preset", option = "DreamShaper Lightning (6 steps - SDE)" }
            dlg:modify{ id = "steps", value = 6 }
            dlg:modify{ id = "cfg", value = 2 }
            dlg:modify{ id = "lora_scale_pct", value = 95 }
          else
            dlg:modify{ id = "speed_preset", option = "High Quality (25 steps - Best)" }
            dlg:modify{ id = "steps", value = 25 }
            dlg:modify{ id = "cfg", value = 7 }
            dlg:modify{ id = "lora_scale_pct", value = 115 }
          end
          dlg:modify{ id = "palette_count", value = 16 }
          dlg:modify{ id = "alpha_cutoff", value = 128 }
          dlg:modify{ id = "palette_mode", option = "Auto Quantize (CIELAB)" }
          dlg:modify{ id = "downscale_mode", option = "K-Centroid + Auto-Grid (Best)" }
          dlg:modify{ id = "dither_mode", option = "None (Clean)" }
          dlg:modify{ id = "precision_mode", option = "Auto (Safe Fallback)" }
          dlg:modify{ id = "memory_mode", option = "Balanced (Auto-Free After 2 min)" }
          dlg:modify{ id = "bg_mode", option = "Remove BG (Smart AI - silueta)" }
          dlg:modify{ id = "smart_prompt", selected = true }
          scheduleSave()
          dlg:modify{ id = "status_lbl", text = "Restored best quality defaults (prompts kept)." }
        end
      }

      -- ==================== TAB 4: CLOUD & SETUP ====================
      if hasTabs then
        dlg:tab{ id = "tab_setup", text = "Cloud & Setup" }
      else
        dlg:separator{ text = "Cloud & Setup" }
      end

      dlg:entry{
        id = "rd_api_key",
        label = "RD API Key:",
        text = cfg.rd_api_key,
        onchange = scheduleSave
      }
      dlg:combobox{
        id = "rd_style",
        label = "RD Style:",
        option = cfg.rd_style,
        options = RD_STYLE_OPTIONS,
        onchange = scheduleSave
      }
      dlg:label{ id = "setup_lbl", text = "One-Click Local Installer:" }
      dlg:button{
        id = "install_deps",
        text = "1. Install / Update Python & AI",
        onclick = function()
          cachedPythonExe = nil  -- Re-detect Python after user runs installer
          local batScript = app.fs.joinPath(plugin.path, "install_deps.bat")
          local pyHint = resolvePythonExe(plugin.path, baseDir, legacyBaseDir, true)
          dlg:modify{ id = "status_lbl", text = "Opening installer window..." }
          launchAsync(plugin.path, helperDir, queueDir, "run_bat", batScript, nil, nil, pyHint)
        end
      }
      dlg:newrow()
      dlg:button{
        id = "download_models",
        text = "2. Download Free Models (DreamShaper / SDXL)",
        onclick = function()
          local dlScript = app.fs.joinPath(plugin.path, "download_models.bat")
          local pyHint = resolvePythonExe(plugin.path, baseDir, legacyBaseDir)
          dlg:modify{ id = "status_lbl", text = "Opening model downloader window..." }
          launchAsync(plugin.path, helperDir, queueDir, "run_bat", dlScript, nil, nil, pyHint)
        end
      }
      dlg:newrow()
      dlg:button{
        id = "stop_worker",
        text = "Free RAM & VRAM Now (Stop Worker)",
        onclick = function()
          signalStopWorker(queueDir)
          if isGenerating then
            dlg:modify{ id = "status_lbl", text = "Will free RAM & VRAM as soon as current sprite finishes." }
          else
            dlg:modify{ id = "status_lbl", text = "RAM & VRAM freed — Python worker stopped (0 MB)." }
          end
        end
      }
      dlg:newrow()
      dlg:button{
        id = "open_logs_btn",
        text = "Open Logs File",
        onclick = function()
          local logFilePath = ensureLogFileReady(baseDir, gpuNotice, modelsDir, lorasDir)
          local pyHint = resolvePythonExe(plugin.path, baseDir, legacyBaseDir)
          dlg:modify{ id = "status_lbl", text = "Opened logs: " .. logFilePath }
          launchAsync(plugin.path, helperDir, queueDir, "open_file", logFilePath, nil, nil, pyHint)
        end
      }

      if hasTabs then
        dlg:endtabs{ id = "tabs", selected = "tab_gen" }
      end

      -- ==================== ALWAYS-VISIBLE PINNED FOOTER ====================
      dlg:separator()
      dlg:label{
        id = "gpu_lbl",
        label = "GPU:",
        text = gpuNotice
      }
      dlg:newrow()
      dlg:label{
        id = "status_lbl",
        text = warm and "Ready  |  AI Worker: WARM (Fast)" or "Ready  |  AI Worker: COLD (Warms on 1st run)"
      }
      dlg:newrow()
      dlg:button{
        id = "generate_btn",
        text = "Generate Sprite",
        onclick = function()
          if isGenerating then return end

          local data = dlg.data
          saveSettings(baseDir, prefs, data)

          local resolvedModelPath = ""
          if data.model_select == CUSTOM_MODEL_OPT then
            resolvedModelPath = data.custom_model_path or ""
          elseif data.model_select and data.model_select ~= NO_MODEL_OPT then
            resolvedModelPath = modelPathMap[data.model_select] or app.fs.joinPath(modelsDir, data.model_select)
          end

          local resolvedLoraPath = ""
          local loraExplicitNone = false
          if data.lora_select == NONE_LORA_OPT then
            loraExplicitNone = true
          elseif data.lora_select == CUSTOM_LORA_OPT then
            resolvedLoraPath = data.custom_lora_path or ""
          elseif data.lora_select and data.lora_select ~= "" then
            resolvedLoraPath = loraPathMap[data.lora_select] or app.fs.joinPath(lorasDir, data.lora_select)
          end

          local capturedPaletteColors = {}
          local capturedPaletteObj = nil
          local selectedPaletteMode = ensureOption(data.palette_mode, PALETTE_MODE_OPTIONS, "Auto Quantize (CIELAB)")
          if selectedPaletteMode == "Active Aseprite Palette (CIELAB)" then
            capturedPaletteColors, capturedPaletteObj = getActiveAsepritePalette()
          end

          local runId = tostring(os.time()) .. "_" .. tostring(math.random(1000, 9999))
          local tempDir = app.fs.tempPath
          local outFile = app.fs.joinPath(tempDir, "localsprite_out_" .. runId .. ".png")
          local errFile = app.fs.joinPath(tempDir, "localsprite_err_" .. runId .. ".txt")
          local statusFile = app.fs.joinPath(tempDir, "localsprite_status_" .. runId .. ".txt")
          local doneFile = outFile .. ".done"
          local jobFile = app.fs.joinPath(queueDir, "job_" .. runId .. ".json")

          local logFilePath = ensureLogFileReady(baseDir, gpuNotice, modelsDir, lorasDir)

          local payload = {
            out_file = outFile,
            err_file = errFile,
            status_file = statusFile,
            log_file = logFilePath,
            model_mode = normalizeModelMode(data.model_mode),
            rd_api_key = (data.rd_api_key or ""):gsub("^%s+", ""):gsub("%s+$", ""),
            rd_style = ensureOption(data.rd_style, RD_STYLE_OPTIONS, "rd_fast__default"),
            speed_preset = ensureOption(data.speed_preset, SPEED_PRESET_OPTIONS, "High Quality (25 steps - Best)"),
            bg_mode = ensureOption(data.bg_mode, BG_MODE_OPTIONS, "Remove BG (Smart AI - silueta)"),
            palette_mode = selectedPaletteMode,
            active_palette = capturedPaletteColors,
            downscale_mode = ensureOption(data.downscale_mode, DOWNSCALE_OPTIONS, "K-Centroid + Auto-Grid (Best)"),
            dither_mode = ensureOption(data.dither_mode, DITHER_OPTIONS, "None (Clean)"),
            precision_mode = ensureOption(data.precision_mode, PRECISION_OPTIONS, "Auto (Safe Fallback)"),
            memory_mode = ensureOption(data.memory_mode, MEMORY_MODE_OPTIONS, "Balanced (Auto-Free After 2 min)"),
            palette_count = math.floor(tonumber(data.palette_count) or 16),
            alpha_cutoff = math.floor(tonumber(data.alpha_cutoff) or 128),
            lora_scale = (tonumber(data.lora_scale_pct) or 100) / 100.0,
            lora_explicit_none = loraExplicitNone,
            model_path = resolvedModelPath,
            lora_path = resolvedLoraPath,
            models_dir = modelsDir,
            loras_dir = lorasDir,
            legacy_models_dir = legacyModelsDir,
            legacy_loras_dir = legacyLorasDir,
            prompt = data.prompt,
            negative_prompt = data.neg_prompt,
            target_size = tonumber(data.target_size) or 64,
            steps = math.floor(tonumber(data.steps) or 25),
            cfg = tonumber(data.cfg) or 7,
            seed = math.floor(tonumber(data.seed) or -1),
            bw_mode = data.bw_mode,
            smart_prompt = data.smart_prompt,
            add_outline = data.add_outline,
            auto_center = data.auto_center
          }

          local f = io.open(jobFile, "w")
          if not f then
            return showSafeErrorDialog(plugin.path, helperDir, queueDir, baseDir, "Failed to write job file to: " .. jobFile)
          end
          f:write(json.encode(payload))
          f:close()

          if not isWorkerAlive(queueDir) then
            local workerScript = app.fs.joinPath(plugin.path, "worker.py")
            local pythonExe = resolvePythonExe(plugin.path, baseDir, legacyBaseDir)
            launchAsync(plugin.path, helperDir, queueDir, "run_worker", pythonExe, workerScript, queueDir)
          end

          isGenerating = true
          local startTime = os.time()
          local tickCount = 0
          local lastRenderedStatus = ""
          local gpuResolved = (gpuNotice ~= "Auto-detecting GPU on 1st run (bf16/fp16/fp32 fallback)")

          dlg:modify{ id = "generate_btn", enabled = false, text = "Generating..." }
          if selectedPaletteMode == "Active Aseprite Palette (CIELAB)" and #capturedPaletteColors == 0 then
            lastRenderedStatus = "No open sprite palette; using Auto CIELAB... (0s)"
          else
            lastRenderedStatus = "Starting generation... (0s)"
          end
          dlg:modify{ id = "status_lbl", text = lastRenderedStatus }

          if activePollTimer then
            activePollTimer:stop()
            activePollTimer = nil
          end

          activePollTimer = Timer{
            interval = 0.5,
            ontick = function()
              if not isGenerating or not activeDlg then
                if activePollTimer then activePollTimer:stop(); activePollTimer = nil end
                return
              end

              tickCount = tickCount + 1
              local elapsed = os.time() - startTime
              local statusText = "Working in background..."
              local sf = io.open(statusFile, "r")
              if sf then
                local st = sf:read("*a")
                sf:close()
                if st and st ~= "" then
                  statusText = st
                end
              end
              local rendered = string.format("%s (%ds)", statusText, elapsed)
              if rendered ~= lastRenderedStatus then
                lastRenderedStatus = rendered
                pcall(function() dlg:modify{ id = "status_lbl", text = rendered } end)
              end

              -- Check GPU notice only until resolved (or every 6 ticks) to avoid unnecessary disk reads
              if (not gpuResolved) or (tickCount % 6 == 0) then
                local latestGpu = readGpuNotice(queueDir)
                if latestGpu ~= gpuNotice then
                  gpuNotice = latestGpu
                  gpuResolved = true
                  pcall(function() dlg:modify{ id = "gpu_lbl", text = gpuNotice } end)
                end
              end

              if app.fs.isFile(errFile) then
                isGenerating = false
                if activePollTimer then activePollTimer:stop(); activePollTimer = nil end
                pcall(function()
                  dlg:modify{ id = "generate_btn", enabled = true, text = "Generate Sprite" }
                  dlg:modify{ id = "status_lbl", text = "Error — see compact error window." }
                end)
                local ef = io.open(errFile, "r")
                local errMsg = "Unknown error."
                if ef then
                  errMsg = ef:read("*a")
                  ef:close()
                end
                pcall(os.remove, statusFile)
                pcall(os.remove, errFile)
                showSafeErrorDialog(plugin.path, helperDir, queueDir, baseDir, errMsg)
                return
              end

              if app.fs.isFile(doneFile) and app.fs.isFile(outFile) then
                isGenerating = false
                if activePollTimer then activePollTimer:stop(); activePollTimer = nil end
                pcall(function()
                  dlg:modify{ id = "generate_btn", enabled = true, text = "Generate Sprite" }
                  local doneMemMode = payload.memory_mode or ""
                  local memNote = "Warm (auto-frees in 2m)"
                  if doneMemMode:find("Low RAM") or doneMemMode:find("Ultra") then
                    memNote = "RAM Freed (0 MB idle)"
                  elseif doneMemMode:find("Keep Warm") then
                    memNote = "Warm (15m fast mode)"
                  end
                  dlg:modify{
                    id = "status_lbl",
                    text = string.format("Done in %ds!  |  %s", elapsed, memNote)
                  }
                end)
                pcall(os.remove, statusFile)
                pcall(os.remove, doneFile)
                local newSpr = app.open(outFile)
                if newSpr and capturedPaletteObj then
                  pcall(function()
                    app.transaction("Apply Active Palette", function()
                      newSpr:setPalette(capturedPaletteObj)
                    end)
                  end)
                end
                app.refresh()
                return
              end
            end
          }
          activePollTimer:start()
        end
      }
      dlg:button{
        id = "free_ram_btn",
        text = "Free RAM",
        onclick = function()
          signalStopWorker(queueDir)
          if isGenerating then
            dlg:modify{ id = "status_lbl", text = "Will free RAM & VRAM right after this sprite finishes." }
          else
            dlg:modify{ id = "status_lbl", text = "RAM & VRAM freed — Python worker stopped (0 MB)." }
          end
        end
      }
      dlg:button{
        id = "close_btn",
        text = "Close",
        onclick = function()
          persistNow()
          dlg:close()
        end
      }

      uiReady = true
      local showOpts = { wait = false }
      if app.apiVersion and app.apiVersion >= 26 then
        showOpts.autoscrollbars = true
      end
      dlg:show(showOpts)
      if prefs and type(prefs.win_x) == "number" and type(prefs.win_y) == "number" then
        pcall(function()
          local b = dlg.bounds
          if b then
            dlg.bounds = Rectangle(prefs.win_x, prefs.win_y, b.width, b.height)
          end
        end)
      end

      -- Seed memoized settings snapshot so closing the dialog without edits performs ZERO disk writes.
      if not lastSavedJson and dlg and dlg.data then
        pcall(function()
          local snap = {
            settings_version = WORKER_VERSION,
            model_mode = normalizeModelMode(dlg.data.model_mode),
            model_select = dlg.data.model_select,
            lora_select = dlg.data.lora_select,
            custom_model_path = dlg.data.custom_model_path or "",
            custom_lora_path = dlg.data.custom_lora_path or "",
            rd_api_key = (dlg.data.rd_api_key or ""):gsub("^%s+", ""):gsub("%s+$", ""),
            rd_style = ensureOption(dlg.data.rd_style, RD_STYLE_OPTIONS, "rd_fast__default"),
            speed_preset = ensureOption(dlg.data.speed_preset, SPEED_PRESET_OPTIONS, "High Quality (25 steps - Best)"),
            bg_mode = ensureOption(dlg.data.bg_mode, BG_MODE_OPTIONS, "Remove BG (Smart AI - silueta)"),
            palette_mode = ensureOption(dlg.data.palette_mode, PALETTE_MODE_OPTIONS, "Auto Quantize (CIELAB)"),
            downscale_mode = ensureOption(dlg.data.downscale_mode, DOWNSCALE_OPTIONS, "K-Centroid + Auto-Grid (Best)"),
            dither_mode = ensureOption(dlg.data.dither_mode, DITHER_OPTIONS, "None (Clean)"),
            precision_mode = ensureOption(dlg.data.precision_mode, PRECISION_OPTIONS, "Auto (Safe Fallback)"),
            memory_mode = ensureOption(dlg.data.memory_mode, MEMORY_MODE_OPTIONS, "Balanced (Auto-Free After 2 min)"),
            palette_count = math.floor(tonumber(dlg.data.palette_count) or 16),
            alpha_cutoff = math.floor(tonumber(dlg.data.alpha_cutoff) or 128),
            lora_scale_pct = math.floor(tonumber(dlg.data.lora_scale_pct) or 100),
            prompt = dlg.data.prompt or "",
            neg_prompt = dlg.data.neg_prompt or "",
            target_size = ensureOption(tostring(dlg.data.target_size or "64"), TARGET_SIZE_OPTIONS, "64"),
            steps = math.floor(tonumber(dlg.data.steps) or 25),
            cfg = math.floor(tonumber(dlg.data.cfg) or 7),
            seed = math.floor(tonumber(dlg.data.seed) or -1),
            bw_mode = (dlg.data.bw_mode == true),
            smart_prompt = (dlg.data.smart_prompt == true),
            add_outline = (dlg.data.add_outline == true),
            auto_center = (dlg.data.auto_center == true)
          }
          lastSavedJson = json.encode(snap)
        end)
      end

      -- Run one-time legacy worker cleanup after 1.5s so opening the window has ZERO extra I/O or subprocess launches!
      scheduleLegacyCleanup()
    end
  }
end

function exit(plugin)
  if activeDlg and activeDlg.data and cachedPaths then
    pcall(saveSettings, cachedPaths.baseDir, plugin.preferences, activeDlg.data)
  end
  if cachedPaths and cachedPaths.queueDir then
    pcall(signalStopWorker, cachedPaths.queueDir)
  end
  if cachedPaths and cachedPaths.helperDir then
    pcall(signalStopHelper, cachedPaths.helperDir)
  end
  if activeCleanupTimer then
    pcall(function() activeCleanupTimer:stop() end)
    activeCleanupTimer = nil
  end
  if activeErrDlg then
    pcall(function() activeErrDlg:close() end)
    activeErrDlg = nil
  end
  if activeDeferredTimer then
    pcall(function() activeDeferredTimer:stop() end)
    activeDeferredTimer = nil
  end
  if activeSaveTimer then
    pcall(function() activeSaveTimer:stop() end)
    activeSaveTimer = nil
  end
  if activePollTimer then
    pcall(function() activePollTimer:stop() end)
    activePollTimer = nil
  end
end
