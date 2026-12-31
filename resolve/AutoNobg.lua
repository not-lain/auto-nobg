-- AutoNobg for DaVinci Resolve: Workspace > Scripts > Utility > AutoNobg.
-- It opens the app (through the app's login watcher) and serves its requests.
--
-- TEMPLATE. `blood run tools.bundle_lua.main` inlines resolve/modules into
-- AutoNobg.bundled.lua, and the app fills in the mailbox dir when it installs
-- that file. Do not edit the installed copy.
---@diagnostic disable: undefined-global

-- Reads as nil until the installer replaces it with a string literal.
local mailbox_dir = __AUTONOBG_MAILBOX_DIR__

-- Module name to source. The sandbox has no require, so every module travels
-- in this file and keeps its own chunk.
local module_bundle = __AUTONOBG_MODULE_BUNDLE__

local loaded = {}
local function require_module(name)
    if loaded[name] == nil then
        local chunk = assert(load(module_bundle[name], "=" .. name))
        loaded[name] = chunk()
    end
    return loaded[name]
end

require_module("bootstrap")(require_module, mailbox_dir)
