const { contextBridge } = require('electron');

contextBridge.exposeInMainWorld('validaapsDesktop', {
    isDesktop: true,
    platform: process.platform,
    version: '1.0.0',
});
