'use strict';
// Exposes a tiny, fixed API to the chat UI. When this exists, chat.js routes the Stop / Restart buttons
// through the desktop app (which closes the window, restarts the server and reopens the window itself).
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('lucyDesktop', {
  isDesktop: true,
  stop: () => ipcRenderer.invoke('lucy:stop'),
  restart: () => ipcRenderer.invoke('lucy:restart'),
});
