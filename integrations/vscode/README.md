# CodeAgent VS Code Bridge

## Build
Requires Node.js 20+ and VS Code 1.90+.

```powershell
cd integrations/vscode
npm install
npm run compile
```

Package with `npx @vscode/vsce package` (install `@vscode/vsce` as a development tool).

## Enable
Install the generated VSIX, set `codeagent.bridge.enabled` to `true`, reload VS Code, then run **CodeAgent: Copy Bridge Token**. Store the token in the local environment variable `CODEAGENT_VSCODE_TOKEN`; do not commit it. Default endpoint: `http://127.0.0.1:47832`.

Supported commands: `vscode.status`, `vscode.workspace.info`, `vscode.diagnostics`, `vscode.tasks.list`, `vscode.tasks.run` (exact unique configured task name), `vscode.debug.status`, `vscode.debug.start` (named launch config), `vscode.debug.stop`, `vscode.editor.active`.

The adapter deliberately does not expose arbitrary terminal execution, arbitrary command IDs, or arbitrary file writes. Configure a reviewed VS Code task for build/test operations and invoke it by exact name. The bridge is disabled by default and binds only to loopback.
