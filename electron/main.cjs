const { app, BrowserWindow, Menu, dialog, shell } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");

let mainWindow;
let backend;
let backendPort;
let backendLogPath;
let backendExit;
let activeWorkspace = process.env.CODEAGENT_WORKSPACE || process.argv.find((arg) => arg.startsWith("--workspace="))?.slice("--workspace=".length) || process.cwd();

function reservePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close((error) => error ? reject(error) : resolve(port));
    });
  });
}

function backendCommand() {
  if (app.isPackaged) {
    const executable = process.platform === "win32" ? "codeagent-web.exe" : "codeagent-web";
    return { command: path.join(process.resourcesPath, "backend", "codeagent-web", executable), args: [] };
  }
  return {
    command: process.env.CODEAGENT_PYTHON || (process.platform === "win32" ? "py" : "python3"),
    args: process.platform === "win32"
      ? ["-3.12", "-m", "codeagent.web_workspace"]
      : ["-m", "codeagent.web_workspace"]
  };
}

function appendBackendLog(stream, label, data) {
  const line = data.toString();
  stream.write(`[${new Date().toISOString()}] [${label}] ${line}${line.endsWith("\n") ? "" : "\n"}`);
  if (label === "stderr") console.error("[CodeAgent backend]", line.trimEnd());
  else console.log("[CodeAgent backend]", line.trimEnd());
}

async function startBackend(workspace) {
  if (backend) {
    backend.kill();
    backend = undefined;
  }
  backendExit = undefined;
  const port = await reservePort();
  const spec = backendCommand();
  const args = [...spec.args, "--workspace", workspace, "--host", "127.0.0.1", "--port", String(port)];
  const logDirectory = path.join(app.getPath("userData"), "logs");
  fs.mkdirSync(logDirectory, { recursive: true });
  backendLogPath = path.join(logDirectory, "backend.log");
  const logStream = fs.createWriteStream(backendLogPath, { flags: "a" });
  logStream.write(`\n[${new Date().toISOString()}] Starting backend\ncommand: ${spec.command}\nargs: ${JSON.stringify(args)}\nworkspace: ${workspace}\n`);

  backend = spawn(spec.command, args, {
    cwd: workspace,
    windowsHide: true,
    stdio: ["ignore", "pipe", "pipe"],
    env: { ...process.env, PYTHONUNBUFFERED: "1" }
  });
  backend.stdout.on("data", (data) => appendBackendLog(logStream, "stdout", data));
  backend.stderr.on("data", (data) => appendBackendLog(logStream, "stderr", data));
  backend.once("error", (error) => {
    logStream.write(`[${new Date().toISOString()}] [spawn-error] ${error.stack || error.message}\n`);
    dialog.showErrorBox("CodeAgent backend error", `${error.message}\n\nBackend log: ${backendLogPath}`);
  });
  backend.once("exit", (code, signal) => {
    backendExit = { code, signal };
    logStream.write(`[${new Date().toISOString()}] Backend exited: code=${code}, signal=${signal}\n`);
    logStream.end();
  });
  backendPort = port;

  const endpoint = `http://127.0.0.1:${port}`;
  const deadline = Date.now() + 45000;
  while (Date.now() < deadline) {
    if (backendExit || !backend || backend.exitCode !== null) {
      const exit = backendExit || { code: backend?.exitCode, signal: backend?.signalCode };
      throw new Error(`CodeAgent backend exited before becoming ready (exit code: ${exit.code}, signal: ${exit.signal || "none"}). Log: ${backendLogPath}`);
    }
    try {
      const response = await fetch(`${endpoint}/api/health`);
      if (response.ok) return endpoint;
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`CodeAgent backend did not become ready within 45 seconds. Log: ${backendLogPath}`);
}

function createWindow(url) {
  mainWindow = new BrowserWindow({
    width: 1600,
    height: 1000,
    minWidth: 1100,
    minHeight: 700,
    title: "CodeAgent",
    backgroundColor: "#17191f",
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true
    }
  });
  mainWindow.loadURL(url);
  mainWindow.webContents.setWindowOpenHandler(({ url: target }) => {
    if (target.startsWith("https://")) shell.openExternal(target);
    return { action: "deny" };
  });
  mainWindow.on("closed", () => { mainWindow = null; });
}

async function chooseWorkspace() {
  const result = await dialog.showOpenDialog(mainWindow, { properties: ["openDirectory", "createDirectory"] });
  if (result.canceled || !result.filePaths[0]) return;
  activeWorkspace = result.filePaths[0];
  const endpoint = await startBackend(activeWorkspace);
  await mainWindow.loadURL(endpoint);
}

function installMenu() {
  const template = [
    { label: "File", submenu: [
      { label: "Open Workspace…", accelerator: "CmdOrCtrl+O", click: () => chooseWorkspace().catch(showError) },
      { type: "separator" }, { role: "quit" }
    ]},
    { label: "Edit", submenu: [{ role: "undo" }, { role: "redo" }, { type: "separator" },
      { role: "cut" }, { role: "copy" }, { role: "paste" }, { role: "selectAll" }]},
    { label: "View", submenu: [{ role: "reload" }, { role: "forceReload" }, { type: "separator" },
      { role: "toggleDevTools" }, { role: "resetZoom" }, { role: "zoomIn" }, { role: "zoomOut" }, { role: "togglefullscreen" }]},
    { label: "Help", submenu: [{ label: "About CodeAgent", click: () => dialog.showMessageBox(mainWindow, {
      type: "info", title: "About CodeAgent", message: "CodeAgent", detail: "Electron desktop shell · local Python API · offline Monaco editor"
    }) }]}
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function showError(error) {
  dialog.showErrorBox("CodeAgent", error?.message || String(error));
}

app.whenReady().then(async () => {
  installMenu();
  try {
    const hasExplicitWorkspace = Boolean(process.env.CODEAGENT_WORKSPACE || process.argv.some((arg) => arg.startsWith("--workspace=")));
    if (app.isPackaged && !hasExplicitWorkspace) {
      activeWorkspace = path.join(app.getPath("documents"), "CodeAgentWorkspace");
      fs.mkdirSync(activeWorkspace, { recursive: true });
    }
    const endpoint = await startBackend(activeWorkspace);
    createWindow(endpoint);
  } catch (error) {
    showError(error);
    app.quit();
  }
  app.on("activate", () => { if (BrowserWindow.getAllWindows().length === 0 && backendPort) createWindow(`http://127.0.0.1:${backendPort}`); });
});

app.on("before-quit", () => { if (backend && !backend.killed) backend.kill(); });
app.on("window-all-closed", () => { if (process.platform !== "darwin") app.quit(); });
