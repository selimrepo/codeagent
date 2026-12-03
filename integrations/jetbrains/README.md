# IntelliJ IDEA / Android Studio adapter

The adapter is a JetBrains Platform project service and runs inside IntelliJ IDEA and Android Studio. It binds to loopback port 47833 and exposes authenticated JSON commands.

## Build
Requires JDK 21 and Gradle 8. Run from this directory:

```bash
gradle buildPlugin
```

Install the generated ZIP from `build/distributions` using Settings → Plugins → Install Plugin from Disk.

## Commands
- `jetbrains.status`
- `jetbrains.run-configurations.list`
- `jetbrains.run-configurations.run` (exact configured name)
- `jetbrains.android.sdk`

The Android Studio build is the same plugin; Android SDK discovery uses `ANDROID_HOME` / `ANDROID_SDK_ROOT`. The adapter does not execute arbitrary Gradle tasks or shell commands. Android emulator/ADB orchestration and debugger event streaming remain separate capabilities and are not advertised yet.

The plugin currently uses a per-project token stored in IntelliJ's PropertiesComponent. A token-copy UI action is required before external CodeAgent clients can authenticate; do not expose the bridge outside loopback.
