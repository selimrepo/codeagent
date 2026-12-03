package com.codeagent.jetbrains

import com.intellij.execution.ProgramRunnerUtil
import com.intellij.execution.RunManager
import com.intellij.execution.executors.DefaultRunExecutor
import com.intellij.openapi.Disposable
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.components.ProjectComponent
import com.intellij.openapi.project.Project
import com.intellij.openapi.util.SystemInfo
import com.intellij.xdebugger.XDebuggerManager
import com.intellij.ide.util.PropertiesComponent
import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpServer
import java.net.InetAddress
import java.net.InetSocketAddress
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.Executors

class CodeAgentProjectService(private val project: Project) : ProjectComponent, Disposable {
    private var server: HttpServer? = null
    private var executor: java.util.concurrent.ExecutorService? = null
    private val token: String = PropertiesComponent.getInstance(project).let { props ->
        props.getValue("codeagent.bridge.token") ?: UUID.randomUUID().toString().replace("-", "").also { props.setValue("codeagent.bridge.token", it) }
    }

    fun bridgeToken(): String = token

    override fun projectOpened() {
        try {
            val http = HttpServer.create(InetSocketAddress(InetAddress.getByName("127.0.0.1"), 47833), 16)
            executor = Executors.newFixedThreadPool(2)
            http.executor = executor
            http.createContext("/v1/health") { ex ->
                if (authorized(ex)) respond(ex, 200, """{"ok":true,"adapter":"jetbrains","version":"1.0.0","capabilities":["project","run-configurations","execution","android-sdk","adb","debugger"]}""")
            }
            http.createContext("/v1/command") { ex -> handleCommand(ex) }
            http.start()
            server = http
        } catch (e: Exception) { System.err.println("[CodeAgent] Bridge startup failed: " + e.message) }
    }

    private fun handleCommand(ex: HttpExchange) {
        if (!authorized(ex)) return
        if (ex.requestMethod != "POST") { respond(ex, 405, """{"ok":false,"error":"POST required"}"""); return }
        val bytes = ex.requestBody.use { it.readNBytes(65537) }
        if (bytes.size > 65536) { respond(ex, 413, """{"ok":false,"error":"Payload too large"}"""); return }
        val body = bytes.toString(Charsets.UTF_8)
        val id = Regex(""""id"\s*:\s*"([^"]{1,128})"""").find(body)?.groupValues?.get(1) ?: ""
        val command = Regex(""""command"\s*:\s*"([^"]{1,128})"""").find(body)?.groupValues?.get(1) ?: ""
        val name = Regex(""""name"\s*:\s*"([^"]{1,200})"""").find(body)?.groupValues?.get(1) ?: ""
        if (id.isBlank() || command.isBlank()) { respond(ex, 400, """{"ok":false,"error":"Invalid envelope"}"""); return }
        try {
            when (command) {
                "jetbrains.status" -> respond(ex, 200, """{"id":"$id","ok":true,"result":{"project":"${escape(project.name)}","basePath":"${escape(project.basePath ?: "")}","disposed":${project.isDisposed}}}""")
                "jetbrains.run-configurations.list" -> {
                    val names = ApplicationManager.getApplication().runReadAction<List<String>> { RunManager.getInstance(project).allSettings.map { it.name } }
                    val json = names.joinToString(",") { "\"${escape(it)}\"" }
                    respond(ex, 200, """{"id":"$id","ok":true,"result":{"configurations":[$json]}}""")
                }
                "jetbrains.run-configurations.run" -> {
                    if (!Regex(""""approved"\s*:\s*true""").containsMatchIn(body)) throw SecurityException("Run configuration execution requires approved=true")
                    if (name.isBlank()) throw IllegalArgumentException("Exact run configuration name required")
                    ApplicationManager.getApplication().invokeLater {
                        try {
                            val settings = RunManager.getInstance(project).allSettings.singleOrNull { it.name == name }
                                ?: throw IllegalArgumentException("Configuration name must match exactly one run configuration")
                            ProgramRunnerUtil.executeConfiguration(settings, DefaultRunExecutor.getRunExecutorInstance())
                        } catch (e: Exception) { System.err.println("[CodeAgent] Run failed: " + e.message) }
                    }
                    respond(ex, 200, """{"id":"$id","ok":true,"result":{"accepted":true,"configuration":"${escape(name)}"}}""")
                }
                "jetbrains.debugger.status" -> {
                    val session = XDebuggerManager.getInstance(project).currentSession
                    respond(ex, 200, """{"id":"$id","ok":true,"result":{"active":${session != null},"session":"${escape(session?.sessionName ?: "")}"}}""")
                }
                "jetbrains.debugger.resume", "jetbrains.debugger.pause", "jetbrains.debugger.stepOver",
                "jetbrains.debugger.stepInto", "jetbrains.debugger.stepOut", "jetbrains.debugger.stop" -> {
                    if (!Regex(""""approved"\s*:\s*true""").containsMatchIn(body)) throw SecurityException("Debugger control requires approved=true")
                    val session = XDebuggerManager.getInstance(project).currentSession
                        ?: throw IllegalStateException("No active debugger session")
                    ApplicationManager.getApplication().invokeLater {
                        when (command) {
                            "jetbrains.debugger.resume" -> session.resume()
                            "jetbrains.debugger.pause" -> session.pause()
                            "jetbrains.debugger.stepOver" -> session.stepOver(false)
                            "jetbrains.debugger.stepInto" -> session.stepInto()
                            "jetbrains.debugger.stepOut" -> session.stepOut()
                            "jetbrains.debugger.stop" -> session.stop()
                        }
                    }
                    respond(ex, 200, """{"id":"$id","ok":true,"result":{"accepted":true,"command":"$command"}}""")
                }
                "android.adb.devices" -> {
                    val sdk = System.getenv("ANDROID_HOME") ?: System.getenv("ANDROID_SDK_ROOT")
                        ?: throw IllegalStateException("ANDROID_HOME or ANDROID_SDK_ROOT is not configured")
                    val adb = java.io.File(sdk, if (SystemInfo.isWindows) "platform-tools/adb.exe" else "platform-tools/adb")
                    if (!adb.isFile) throw IllegalStateException("ADB executable not found in Android SDK")
                    val process = ProcessBuilder(adb.absolutePath, "devices", "-l").redirectErrorStream(true).start()
                    if (!process.waitFor(8, java.util.concurrent.TimeUnit.SECONDS)) {
                        process.destroyForcibly()
                        throw IllegalStateException("ADB devices timed out")
                    }
                    val output = process.inputStream.bufferedReader().use { it.readText().take(16000) }
                    if (process.exitValue() != 0) throw IllegalStateException("ADB failed: " + output)
                    respond(ex, 200, """{"id":"$id","ok":true,"result":{"output":"${escape(output)}"}}""")
                }
                "jetbrains.android.sdk" -> {
                    val sdk = System.getenv("ANDROID_HOME") ?: System.getenv("ANDROID_SDK_ROOT") ?: ""
                    respond(ex, 200, """{"id":"$id","ok":true,"result":{"sdk":"${escape(sdk)}","available":${sdk.isNotBlank()}}}""")
                }
                else -> respond(ex, 400, """{"id":"$id","ok":false,"error":"Unsupported command: ${escape(command)}"}""")
            }
        } catch (e: Exception) { respond(ex, 200, """{"id":"$id","ok":false,"error":"${escape(e.message ?: "Command failed")}"}""") }
    }

    private fun authorized(ex: HttpExchange): Boolean {
        if (!ex.remoteAddress.address.isLoopbackAddress) { respond(ex, 403, """{"ok":false,"error":"Loopback only"}"""); return false }
        val supplied = ex.requestHeaders.getFirst("Authorization") ?: ""
        val ok = MessageDigest.isEqual(supplied.toByteArray(), "Bearer $token".toByteArray())
        if (!ok) respond(ex, 401, """{"ok":false,"error":"Unauthorized"}""")
        return ok
    }
    private fun respond(ex: HttpExchange, status: Int, body: String) {
        val data = body.toByteArray(Charsets.UTF_8)
        ex.responseHeaders.add("Content-Type", "application/json; charset=utf-8")
        ex.responseHeaders.add("Cache-Control", "no-store")
        ex.sendResponseHeaders(status, data.size.toLong())
        ex.responseBody.use { it.write(data) }
    }
    private fun escape(s: String): String = s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n").replace("\r", "\\r")
    override fun dispose() { server?.stop(0); server = null; executor?.shutdownNow(); executor = null }
}