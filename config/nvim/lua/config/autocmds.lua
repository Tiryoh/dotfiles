-- Autocmds are automatically loaded on the VeryLazy event
-- Default autocmds that are always set: https://github.com/LazyVim/LazyVim/blob/main/lua/lazyvim/config/autocmds.lua
--
-- Add any additional autocmds here
-- with `vim.api.nvim_create_autocmd`
--
-- Or remove existing autocmds by their group name (which is prefixed with `lazyvim_` for the defaults)
-- e.g. vim.api.nvim_del_augroup_by_name("lazyvim_wrap_spell")

local function show_whitespace()
  vim.o.listchars = "tab:>-,space:·,trail:·,nbsp:␣"
  vim.wo.list = true
end

local function highlight_whitespace()
  vim.api.nvim_set_hl(0, "Whitespace", { fg = "#6f737b" })
end

vim.api.nvim_create_autocmd("User", {
  pattern = "VeryLazy",
  callback = function()
    show_whitespace()
    highlight_whitespace()
  end,
})

vim.api.nvim_create_autocmd({ "BufWinEnter", "WinEnter" }, {
  callback = show_whitespace,
})

vim.api.nvim_create_autocmd("ColorScheme", {
  callback = highlight_whitespace,
})

local function has_editorconfig(buf)
  local name = vim.api.nvim_buf_get_name(buf)
  if name == "" then
    return false
  end

  return vim.fs.find(".editorconfig", {
    path = vim.fs.dirname(name),
    upward = true,
    type = "file",
  })[1] ~= nil
end

local function set_default_indent_width(buf)
  if has_editorconfig(buf) then
    return
  end

  vim.bo[buf].tabstop = 4
  vim.bo[buf].shiftwidth = 4
  vim.bo[buf].softtabstop = 4
end

vim.api.nvim_create_autocmd({ "BufReadPost", "BufNewFile", "BufEnter" }, {
  desc = "Use four-column indents unless .editorconfig is present",
  callback = function(event)
    set_default_indent_width(event.buf)
  end,
})

vim.api.nvim_create_autocmd("FileType", {
  pattern = "make",
  desc = "Use hard tabs in Makefiles",
  callback = function(event)
    vim.bo[event.buf].expandtab = false
    vim.bo[event.buf].tabstop = 4
    vim.bo[event.buf].shiftwidth = 4
    vim.bo[event.buf].softtabstop = 0
  end,
})

local function disable_autoformat_with_editorconfig(event)
  if has_editorconfig(event.buf) then
    vim.b[event.buf].autoformat = false
  end
end

vim.api.nvim_create_autocmd({ "BufReadPost", "BufNewFile", "BufWritePre" }, {
  desc = "Disable save-time formatting when .editorconfig is present",
  callback = disable_autoformat_with_editorconfig,
})

set_default_indent_width(0)
show_whitespace()
highlight_whitespace()
