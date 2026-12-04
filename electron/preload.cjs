const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("codeagentDesktop", Object.freeze({
  isElectron: true,
  platform: process.platform,
  version: () => ipcRenderer.invoke("app:version")
}));
