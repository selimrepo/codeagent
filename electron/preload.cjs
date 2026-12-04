const { contextBridge } = require("electron");

contextBridge.exposeInMainWorld("codeagentDesktop", Object.freeze({
  isElectron: true,
  platform: process.platform
}));
