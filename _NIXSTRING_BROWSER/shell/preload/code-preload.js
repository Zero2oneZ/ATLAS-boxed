// atlas-browser · preload for atlas://code/<name> tabs
// Exposes only what a sandboxed code tab is supposed to touch: the
// workspace-scoped filesystem API plus a few parent hooks (open a browser
// tab, hold a capture, query captures). No tabs/nav/inject/eval reach in.

const { contextBridge, ipcRenderer } = require('electron');
const call = (ch, args) => ipcRenderer.invoke(ch, args);

contextBridge.exposeInMainWorld('atlas', {
  code: {
    // filesystem (workspace-jailed)
    listWorkspaces:  ()               => call('code:list_workspaces'),
    createWorkspace: (name)           => call('code:create_workspace', { name }),
    workspacePath:   (name)           => call('code:workspace_path',   { name }),
    readdir:         (workspace, rel) => call('code:readdir',          { workspace, rel }),
    readFile:        (workspace, rel) => call('code:read_file',        { workspace, rel }),
    writeFile:       (workspace, rel, content) =>
                                          call('code:write_file',       { workspace, rel, content }),
    mkdir:           (workspace, rel) => call('code:mkdir',            { workspace, rel }),
    unlink:          (workspace, rel) => call('code:unlink',           { workspace, rel }),
    stat:            (workspace, rel) => call('code:stat',             { workspace, rel }),
  },
  // Bounded parent hooks
  browser: {
    openTab:      (url)       => call('tabs:new',     { url }),
    hold:         (cid, opts) => call('capture:hold', { capture_cid: cid, ...(opts || {}) }),
    captureQuery: (filter)    => call('capture:query', filter || {}),
  },
});
