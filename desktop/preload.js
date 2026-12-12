const { contextBridge } = require('electron');

contextBridge.exposeInMainWorld('digisusDesktop', {
    isDesktop: true,
    platform: process.platform,
    version: '1.0.0',
});
