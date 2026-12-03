# IntelliJ IDEA / Android Studio adapter

The adapter is a JetBrains Platform project component and runs inside IntelliJ IDEA and Android Studio. It binds to loopback port 47833 and exposes authenticated JSON commands.

## Build
Requires JDK 21 and Gradle 8. Run from this directory:

```bash
gradle buildPlugin
```

Install the generated ZIP from `build/distributions` using Settings → Plugins → Install Plugin from Disk. The Gradle build currently targets IntelliJ IDEA Community 2024.2; verify compatibility with your Android Studio release before deployment.

## Enable and authenticate
Open a project, choose **Tools → CodeAgent: Copy Bridge Token**, and set `CODEAGENT_JETBRAINS_TOKEN` in the environment of the CodeAgent process. Restart CodeAgent after changing the environment. The token is stored in project-level IDE properties and is never exposed over the HTTP API.

## Commands
- `jetbrains.status`
- `jetbrains.run-configurations.list`
- `jetbrains.run-configurations.run` (exact configured name; requires `arguments.approved=true`)
- `jetbrains.android.sdk`
- `android.adb.devices` (fixed ADB executable and fixed `devices -l` arguments; 8-second timeout)
- `android.emulator.list` / `android.emulator.start` (installed AVD discovery; start requires `approved=true`)
- `android.gradle.run` / `android.gradle.status` (asynchronous wrapper execution; only `assembleDebug`, `assembleRelease`, `testDebugUnitTest`, `testReleaseUnitTest`, `lintDebug`, `lintRelease`, `bundleRelease`, and `connectedDebugAndroidTest` are allowed; start requires `approved=true`)

The Android Studio build uses the same adapter. Arbitrary Gradle tasks and arbitrary process execution are deliberately not exposed. Debugger stepping commands are available only when a debug session is active and require explicit approval.
