import * as vscode from "vscode";
import * as http from "node:http";
import * as crypto from "node:crypto";
import * as path from "node:path";

const MAX_BODY = 64 * 1024;
const PORT = 47832;
let server: http.Server | undefined;
let token = "";

type Reply = { id: string; ok: boolean; result?: unknown; error?: string };
function send(res: http.ServerResponse, status: number, body: unknown): void {
  const data = JSON.stringify(body);
  res.writeHead(status, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "x-content-type-options": "nosniff" });
  res.end(data);
}
function authorized(req: http.IncomingMessage): boolean {
  const value = req.headers.authorization ?? "";
  const expected = "Bearer " + token;
  const a = Buffer.from(value), b = Buffer.from(expected);
  return a.length === b.length && crypto.timingSafeEqual(a, b);
}
async function readBody(req: http.IncomingMessage): Promise<any> {
  let raw = "";
  for await (const chunk of req) {
    raw += chunk.toString("utf8");
    if (Buffer.byteLength(raw) > MAX_BODY) throw new Error("Request body exceeds 64 KiB");
  }
  return JSON.parse(raw);
}
async function execute(command: string, args: any): Promise<unknown> {
  switch (command) {
    case "vscode.status":
      return { appName: vscode.env.appName, version: vscode.version, uriScheme: vscode.env.uriScheme,
        workspace: vscode.workspace.workspaceFolders?.map(x => x.uri.fsPath) ?? [],
        activeEditor: vscode.window.activeTextEditor?.document.uri.fsPath ?? null,
        debug: vscode.debug.activeDebugSession?.name ?? null };
    case "vscode.workspace.info":
      return { folders: vscode.workspace.workspaceFolders?.map(x => ({ name: x.name, path: x.uri.fsPath })) ?? [],
        trusted: vscode.workspace.isTrusted };
    case "vscode.diagnostics":
      return vscode.languages.getDiagnostics().map(([uri, diagnostics]) => ({
        uri: uri.toString(), diagnostics: diagnostics.slice(0, 1000).map(d => ({
          message: d.message, severity: d.severity, code: d.code, source: d.source,
          range: { start: { line: d.range.start.line, character: d.range.start.character },
            end: { line: d.range.end.line, character: d.range.end.character } }
        }))
      }));
    case "vscode.tasks.list": {
      const tasks = await vscode.tasks.fetchTasks();
      return tasks.map(t => ({ name: t.name, source: t.source, group: t.group?.id ?? null, definition: t.definition }));
    }
    case "vscode.tasks.run": {
      if (args?.approved !== true) throw new Error("Task execution requires approved=true");
      if (typeof args?.name !== "string" || args.name.length > 200) throw new Error("A valid task name is required");
      const tasks = await vscode.tasks.fetchTasks();
      const matches = tasks.filter(t => t.name === args.name);
      if (matches.length !== 1) throw new Error("Task name must match exactly one configured VS Code task");
      const execution = await vscode.tasks.executeTask(matches[0]);
      return { started: true, taskName: matches[0].name, executionId: execution.task.name };
    }
    case "vscode.debug.status":
      return { active: !!vscode.debug.activeDebugSession, session: vscode.debug.activeDebugSession?.name ?? null,
        type: vscode.debug.activeDebugSession?.type ?? null, configuration: vscode.debug.activeDebugSession?.configuration ?? null };
    case "vscode.debug.start": {
      if (args?.approved !== true) throw new Error("Debug launch requires approved=true");
      if (typeof args?.configuration !== "string" || args.configuration.length > 200) throw new Error("A launch configuration name is required");
      const folders = vscode.workspace.workspaceFolders ?? [];
      if (folders.length !== 1) throw new Error("Debug start requires exactly one workspace folder");
      const configs = vscode.workspace.getConfiguration("launch", folders[0].uri).get<any[]>("configurations", []);
      if (!configs.some(c => c.name === args.configuration)) throw new Error("Launch configuration not found");
      return { started: await vscode.debug.startDebugging(folders[0], args.configuration) };
    }
    case "vscode.debug.stop":
      if (args?.approved !== true) throw new Error("Debug stop requires approved=true");
      return { stopped: await vscode.debug.stopDebugging() };
    case "vscode.debug.breakpoints.list":
      return vscode.debug.breakpoints.map(bp => ({
        enabled: bp.enabled,
        verified: bp instanceof vscode.SourceBreakpoint ? bp.location.uri.fsPath : null,
        line: bp instanceof vscode.SourceBreakpoint ? bp.location.range.start.line + 1 : null,
        column: bp instanceof vscode.SourceBreakpoint ? bp.location.range.start.character + 1 : null,
        condition: bp instanceof vscode.SourceBreakpoint ? bp.condition ?? null : null
      }));
    case "vscode.debug.breakpoints.add": {
      if (args?.approved !== true) throw new Error("Breakpoint changes require approved=true");
      if (typeof args?.file !== "string" || !Number.isInteger(args?.line) || args.line < 1) throw new Error("A workspace file and 1-based line are required");
      const folders = vscode.workspace.workspaceFolders ?? [];
      if (folders.length !== 1) throw new Error("Breakpoint management requires exactly one workspace folder");
      const absolutePath = path.isAbsolute(args.file) ? path.resolve(args.file) : path.resolve(folders[0].uri.fsPath, args.file);
      const uri = vscode.Uri.file(absolutePath);
      const folder = vscode.workspace.getWorkspaceFolder(uri);
      if (!folder || path.relative(folder.uri.fsPath, uri.fsPath).startsWith("..")) throw new Error("Breakpoint file must be inside an open workspace");
      const column = Number.isInteger(args.column) && args.column > 0 ? args.column : 1;
      const breakpoint = new vscode.SourceBreakpoint(new vscode.Location(uri, new vscode.Position(args.line - 1, column - 1)), args.enabled !== false,
        typeof args.condition === "string" ? args.condition.slice(0, 1000) : undefined);
      vscode.debug.addBreakpoints([breakpoint]);
      return { added: true, file: uri.fsPath, line: args.line, column };
    }
    case "vscode.debug.breakpoints.remove": {
      if (args?.approved !== true) throw new Error("Breakpoint changes require approved=true");
      if (typeof args?.file !== "string" || !Number.isInteger(args?.line) || args.line < 1) throw new Error("A workspace file and 1-based line are required");
      const folders = vscode.workspace.workspaceFolders ?? [];
      if (folders.length !== 1) throw new Error("Breakpoint management requires exactly one workspace folder");
      const target = path.isAbsolute(args.file) ? path.resolve(args.file) : path.resolve(folders[0].uri.fsPath, args.file);
      const matches = vscode.debug.breakpoints.filter(bp => bp instanceof vscode.SourceBreakpoint &&
        bp.location.uri.fsPath === target && bp.location.range.start.line + 1 === args.line);
      vscode.debug.removeBreakpoints(matches);
      return { removed: matches.length, file: target, line: args.line };
    }
    case "vscode.editor.active":
      return { file: vscode.window.activeTextEditor?.document.uri.fsPath ?? null,
        language: vscode.window.activeTextEditor?.document.languageId ?? null,
        selection: vscode.window.activeTextEditor ? {
          start: vscode.window.activeTextEditor.selection.start,
          end: vscode.window.activeTextEditor.selection.end
        } : null };
    default: throw new Error("Unsupported VS Code command: " + command);
  }
}

export function activate(context: vscode.ExtensionContext): void {
  token = context.globalState.get<string>("bridgeToken", "");
  if (!token) {
    token = crypto.randomBytes(32).toString("base64url");
    void context.globalState.update("bridgeToken", token);
  }
  context.subscriptions.push(vscode.commands.registerCommand("codeagent.copyBridgeToken", async () => {
    await vscode.env.clipboard.writeText(token);
    void vscode.window.showInformationMessage("CodeAgent bridge token copied. Set CODEAGENT_VSCODE_TOKEN to this value.");
  }));
  const config = vscode.workspace.getConfiguration("codeagent");
  const enabled = config.get<boolean>("bridge.enabled", false);
  if (!enabled) return;
  const port = config.get<number>("bridge.port", PORT);
  if (!Number.isInteger(port) || port < 1024 || port > 65535) {
    void vscode.window.showErrorMessage("CodeAgent bridge port must be between 1024 and 65535.");
    return;
  }
  server = http.createServer(async (req, res) => {
    if (req.socket.remoteAddress !== "127.0.0.1" && req.socket.remoteAddress !== "::1" && req.socket.remoteAddress !== "::ffff:127.0.0.1") {
      send(res, 403, { ok: false, error: "Loopback connections only" }); return;
    }
    if (!authorized(req)) { send(res, 401, { ok: false, error: "Unauthorized" }); return; }
    if (req.method === "GET" && req.url === "/v1/health") {
      send(res, 200, { ok: true, adapter: "vscode", version: "1.0.0", capabilities: ["workspace", "diagnostics", "tasks", "debug", "breakpoints", "editor"] }); return;
    }
    if (req.method !== "POST" || req.url !== "/v1/command") { send(res, 404, { ok: false, error: "Not found" }); return; }
    let request: any;
    try { request = await readBody(req); }
    catch (error) { send(res, 400, { ok: false, error: String(error) }); return; }
    if (!request?.id || typeof request.id !== "string" || request.id.length > 128 || typeof request.command !== "string") {
      send(res, 400, { ok: false, error: "Invalid command envelope" }); return;
    }
    try {
      const result = await execute(request.command, request.arguments ?? {});
      send(res, 200, { id: request.id, ok: true, result } satisfies Reply);
    } catch (error) {
      send(res, 200, { id: request.id, ok: false, error: String(error) } satisfies Reply);
    }
  });
  server.on("error", error => void vscode.window.showErrorMessage("CodeAgent bridge failed: " + error.message));
  server.listen(port, "127.0.0.1");
  context.subscriptions.push({ dispose: () => server?.close() });
  void vscode.window.showInformationMessage("CodeAgent VS Code bridge listening on 127.0.0.1:" + port);
}
export function deactivate(): void { server?.close(); }
