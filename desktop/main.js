const { app, BrowserWindow, Menu, dialog, shell } = require('electron');
const { spawn, spawnSync } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const http = require('http');
const net = require('net');
const path = require('path');

let mainWindow = null;
let splashWindow = null;
let backendProcess = null;
let backendPort = null;
let backendStderr = '';
let isQuitting = false;

const gotTheLock = app.requestSingleInstanceLock();
if (!gotTheLock) {
    app.quit();
} else {
    app.on('second-instance', () => {
        if (mainWindow) {
            if (mainWindow.isMinimized()) {
                mainWindow.restore();
            }
            mainWindow.focus();
        }
    });
}

function getProjectRoot() {
    if (app.isPackaged) {
        return path.join(process.resourcesPath, 'backend');
    }
    return path.resolve(__dirname, '..');
}

function getOrCreateSecretKey() {
    const keyPath = path.join(app.getPath('userData'), '.secret_key');
    try {
        if (fs.existsSync(keyPath)) {
            const existing = fs.readFileSync(keyPath, 'utf8').trim();
            if (existing.length >= 32) {
                return existing;
            }
        }
        const generated = crypto.randomBytes(32).toString('hex');
        fs.mkdirSync(path.dirname(keyPath), { recursive: true });
        fs.writeFileSync(keyPath, generated, { encoding: 'utf8', mode: 0o600 });
        return generated;
    } catch {
        return crypto.randomBytes(32).toString('hex');
    }
}

function getFreePort() {
    return new Promise((resolve, reject) => {
        const srv = net.createServer();
        srv.unref();
        srv.on('error', reject);
        srv.listen(0, '127.0.0.1', () => {
            const { port } = srv.address();
            srv.close(() => resolve(port));
        });
    });
}

function resolvePythonExecutable(projectRoot) {
    const candidates = [];
    if (process.env.VALIDAAPS_PYTHON || process.env.DIGISUS_PYTHON) {
        candidates.push(process.env.VALIDAAPS_PYTHON || process.env.DIGISUS_PYTHON);
    }
    if (process.platform === 'win32') {
        candidates.push(
            path.join(projectRoot, 'venv', 'Scripts', 'python.exe'),
            'python',
            'py',
        );
    } else {
        candidates.push(
            path.join(projectRoot, 'venv', 'bin', 'python'),
            'python3',
            'python',
        );
    }

    for (const cmd of candidates) {
        if (cmd.includes(path.sep) && !fs.existsSync(cmd)) {
            continue;
        }
        const check = spawnSync(cmd, ['--version'], {
            stdio: 'ignore',
            windowsHide: true,
        });
        if (check.status === 0) {
            return cmd;
        }
    }
    return process.platform === 'win32' ? 'python' : 'python3';
}

function buildPythonPath(projectRoot) {
    const entries = [projectRoot];
    const packagedSitePackages = path.join(projectRoot, 'site-packages');
    if (fs.existsSync(packagedSitePackages)) {
        entries.push(packagedSitePackages);
    }
    const venvSitePackages = path.join(projectRoot, 'venv', 'Lib', 'site-packages');
    if (fs.existsSync(venvSitePackages)) {
        entries.push(venvSitePackages);
    }
    if (process.env.PYTHONPATH) {
        entries.push(process.env.PYTHONPATH);
    }
    return entries.join(path.delimiter);
}

function startBackend(port) {
    const projectRoot = getProjectRoot();
    const pythonCmd = resolvePythonExecutable(projectRoot);
    const dbPath = app.isPackaged
        ? path.join(app.getPath('userData'), 'banco.db')
        : (process.env.VALIDAAPS_DB_PATH || process.env.DIGISUS_DB_PATH || path.join(projectRoot, 'banco.db'));

    const env = {
        ...process.env,
        PYTHONPATH: buildPythonPath(projectRoot),
        FLASK_SECRET_KEY: process.env.FLASK_SECRET_KEY || getOrCreateSecretKey(),
        VALIDAAPS_DB_PATH: dbPath,
        PYTHONUNBUFFERED: '1',
    };

    backendStderr = '';
    backendProcess = spawn(
        pythonCmd,
        ['-m', 'app.desktop_server', '--host', '127.0.0.1', '--port', String(port)],
        {
            cwd: projectRoot,
            env,
            windowsHide: true,
            stdio: ['ignore', 'pipe', 'pipe'],
        },
    );

    backendProcess.stderr.on('data', (chunk) => {
        backendStderr += chunk.toString();
        if (backendStderr.length > 4000) {
            backendStderr = backendStderr.slice(-4000);
        }
    });

    backendProcess.on('exit', (code) => {
        if (!isQuitting && mainWindow && !mainWindow.isDestroyed()) {
            dialog.showErrorBox(
                'Servidor Local Encerrado',
                `O servidor interno do ValidaAPS Mirador foi encerrado inesperadamente (código ${code}).`,
            );
            app.quit();
        }
    });
}

function stopBackend() {
    if (!backendProcess || backendProcess.killed) {
        return;
    }
    const pid = backendProcess.pid;
    backendProcess = null;
    if (!pid) {
        return;
    }

    if (process.platform === 'win32') {
        try {
            spawnSync('taskkill', ['/pid', String(pid), '/T', '/F'], {
                stdio: 'ignore',
                windowsHide: true,
            });
        } catch {
            // Ignora falha ao encerrar processo já finalizado
        }
    } else {
        try {
            process.kill(pid, 'SIGTERM');
        } catch {
            // Ignora falha ao encerrar processo já finalizado
        }
    }
}

function checkHealth(port) {
    return new Promise((resolve) => {
        const req = http.get(
            {
                hostname: '127.0.0.1',
                port,
                path: '/health',
                timeout: 1000,
            },
            (res) => {
                res.resume();
                resolve(res.statusCode === 200);
            },
        );
        req.on('error', () => resolve(false));
        req.on('timeout', () => {
            req.destroy();
            resolve(false);
        });
    });
}

async function waitForBackend(port, timeoutMs = 25000) {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
        if (backendProcess && backendProcess.exitCode !== null) {
            return false;
        }
        const ok = await checkHealth(port);
        if (ok) {
            return true;
        }
        await new Promise((r) => setTimeout(r, 250));
    }
    return false;
}

function createSplashWindow() {
    splashWindow = new BrowserWindow({
        width: 440,
        height: 360,
        frame: false,
        transparent: false,
        resizable: false,
        center: true,
        alwaysOnTop: true,
        icon: path.join(__dirname, 'assets', 'icon.png'),
        webPreferences: {
            contextIsolation: true,
            nodeIntegration: false,
            sandbox: true,
        },
    });
    splashWindow.loadFile(path.join(__dirname, 'splash.html'));
}

function navigateTo(routePath) {
    if (!mainWindow || mainWindow.isDestroyed() || !backendPort) {
        return;
    }
    mainWindow.loadURL(`http://127.0.0.1:${backendPort}${routePath}`);
}

function buildAppMenu() {
    const template = [
        {
            label: 'Arquivo',
            submenu: [
                {
                    label: 'Ir para Login',
                    click: () => navigateTo('/login'),
                },
                { type: 'separator' },
                {
                    label: 'Sair',
                    accelerator: 'CmdOrCtrl+Q',
                    click: () => app.quit(),
                },
            ],
        },
        {
            label: 'Navegação',
            submenu: [
                { label: 'Painel', click: () => navigateTo('/painel') },
                { label: 'Produção', click: () => navigateTo('/producao') },
                { label: 'UBS', click: () => navigateTo('/ubs') },
                { label: 'Usuários', click: () => navigateTo('/usuarios') },
                { type: 'separator' },
                {
                    label: 'Exportar Inconsistências (CSV)',
                    click: () => navigateTo('/painel/exportar-inconsistencias'),
                },
            ],
        },
        {
            label: 'Exibir',
            submenu: [
                { label: 'Recarregar', accelerator: 'F5', role: 'reload' },
                { label: 'Zoom +', accelerator: 'CmdOrCtrl+=', role: 'zoomIn' },
                { label: 'Zoom -', accelerator: 'CmdOrCtrl+-', role: 'zoomOut' },
                { label: 'Zoom Padrão', accelerator: 'CmdOrCtrl+0', role: 'resetZoom' },
                { type: 'separator' },
                { label: 'Tela Cheia', accelerator: 'F11', role: 'togglefullscreen' },
                { label: 'Ferramentas de Desenvolvedor', accelerator: 'F12', role: 'toggleDevTools' },
            ],
        },
        {
            label: 'Ajuda',
            submenu: [
                {
                    label: 'Sobre o ValidaAPS Mirador',
                    click: () => {
                        dialog.showMessageBox(mainWindow, {
                            type: 'info',
                            title: 'Sobre o ValidaAPS Mirador',
                            message: 'ValidaAPS Mirador — Versão Desktop',
                            detail: 'Sistema de auditoria de cadastros SUS, controle por UBS e produção ambulatorial.\nExecução local com Electron + Flask + SQLite.',
                        });
                    },
                },
            ],
        },
    ];
    Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function createMainWindow(port) {
    mainWindow = new BrowserWindow({
        width: 1340,
        height: 840,
        minWidth: 1024,
        minHeight: 680,
        show: false,
        title: 'ValidaAPS Mirador',
        icon: path.join(__dirname, 'assets', 'icon.png'),
        webPreferences: {
            preload: path.join(__dirname, 'preload.js'),
            contextIsolation: true,
            nodeIntegration: false,
            sandbox: true,
        },
    });

    buildAppMenu();

    const allowedOrigin = `http://127.0.0.1:${port}`;
    mainWindow.webContents.setWindowOpenHandler(({ url }) => {
        if (url.startsWith(allowedOrigin)) {
            return { action: 'allow' };
        }
        shell.openExternal(url);
        return { action: 'deny' };
    });

    mainWindow.webContents.on('will-navigate', (event, url) => {
        if (!url.startsWith(allowedOrigin)) {
            event.preventDefault();
            shell.openExternal(url);
        }
    });

    mainWindow.once('ready-to-show', () => {
        if (splashWindow && !splashWindow.isDestroyed()) {
            splashWindow.close();
            splashWindow = null;
        }
        mainWindow.show();
    });

    mainWindow.on('closed', () => {
        mainWindow = null;
    });

    mainWindow.loadURL(`${allowedOrigin}/login`);
}

if (gotTheLock) {
    app.whenReady().then(async () => {
        createSplashWindow();
        try {
            backendPort = await getFreePort();
            startBackend(backendPort);
            const ready = await waitForBackend(backendPort);
            if (!ready) {
                if (splashWindow && !splashWindow.isDestroyed()) {
                    splashWindow.close();
                }
                dialog.showErrorBox(
                    'Erro ao Iniciar o ValidaAPS Mirador',
                    `Não foi possível iniciar o servidor local Flask na porta ${backendPort}.\n\nDetalhes:\n${backendStderr || 'Tempo limite esgotado.'}`,
                );
                stopBackend();
                app.quit();
                return;
            }
            createMainWindow(backendPort);
        } catch (err) {
            if (splashWindow && !splashWindow.isDestroyed()) {
                splashWindow.close();
            }
            dialog.showErrorBox('Erro ao Iniciar', String(err));
            stopBackend();
            app.quit();
        }
    });

    app.on('before-quit', () => {
        isQuitting = true;
        stopBackend();
    });

    app.on('window-all-closed', () => {
        isQuitting = true;
        stopBackend();
        if (process.platform !== 'darwin') {
            app.quit();
        }
    });
}
