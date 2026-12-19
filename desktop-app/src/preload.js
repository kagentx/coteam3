// The main window's page learns two things from the app: that it is in the app, and that the window has no title bar.
const { contextBridge } = require('electron')
contextBridge.exposeInMainWorld('latShell', true)
contextBridge.exposeInMainWorld('latOverlay', true)
