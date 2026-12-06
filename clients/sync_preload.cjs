// Standalone sandboxed Electron preload for the configured main window.
const { contextBridge, ipcRenderer } = require('electron');
if (process.isMainFrame) {
  contextBridge.exposeInMainWorld('agentTogetherSync', {
    findLocalApps: () => ipcRenderer.invoke('agenttogether:find-local-apps'),
    chooseWorkspace: () => ipcRenderer.invoke('agenttogether:choose-workspace'),
    invoke: (operation, request = {}) => ipcRenderer.invoke('agenttogether:sync', operation, request),
  });
}
