package com.miri.android

import android.content.pm.PackageManager
import rikka.shizuku.Shizuku
import java.io.InputStream
import java.util.concurrent.TimeUnit

/**
 * Runs shell commands. Backend 1: Shizuku (adb shell user: input, am, pm, settings, dumpsys, cmd...).
 * Backend 2: plain Runtime.exec inside the app sandbox (very limited).
 * Safety is NOT checked here; callers must run SafetyPolicy.classifyShell first.
 */
object Shell {
    data class Result(val code: Int, val output: String, val backend: String)

    fun shizukuInstalledAndRunning(): Boolean = try { Shizuku.pingBinder() } catch (e: Throwable) { false }

    fun shizukuGranted(): Boolean = try {
        Shizuku.pingBinder() && !Shizuku.isPreV11() &&
            Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED
    } catch (e: Throwable) { false }

    fun requestShizuku(requestCode: Int = 77) {
        try { if (Shizuku.pingBinder()) Shizuku.requestPermission(requestCode) } catch (_: Throwable) {}
    }

    fun backendName(): String = if (shizukuGranted()) "shizuku (adb shell)" else "sandbox (מוגבל, בלי Shizuku)"

    fun run(command: String, timeoutSec: Long = 20): Result {
        val useShizuku = shizukuGranted()
        val backend = if (useShizuku) "shizuku" else "sandbox"
        return try {
            val proc: Process = if (useShizuku) newShizukuProcess(arrayOf("sh", "-c", command))
            else Runtime.getRuntime().exec(arrayOf("sh", "-c", command))
            val out = StringBuilder()
            val t1 = Thread { readInto(proc.inputStream, out) }
            val t2 = Thread { readInto(proc.errorStream, out) }
            t1.start(); t2.start()
            val finished = proc.waitFor(timeoutSec, TimeUnit.SECONDS)
            if (!finished) proc.destroy()
            t1.join(1000); t2.join(1000)
            val code = if (finished) proc.exitValue() else -1
            var text = synchronized(out) { out.toString() }
            if (!finished) text += "\n[נעצר אחרי ${timeoutSec} שניות]"
            if (text.length > 6000) text = text.take(6000) + "\n…[קוצר]"
            Result(code, text, backend)
        } catch (e: Throwable) {
            Result(-1, "שגיאה: ${e.message}", backend)
        }
    }

    private fun readInto(s: InputStream, out: StringBuilder) {
        try {
            s.bufferedReader().useLines { seq ->
                for (line in seq) {
                    synchronized(out) {
                        if (out.length < 20000) out.append(line).append('\n')
                    }
                }
            }
        } catch (_: Throwable) {}
    }

    /** Shizuku.newProcess is private in API 13; reflection is the documented workaround for simple commands. */
    private fun newShizukuProcess(cmd: Array<String>): Process {
        val m = Shizuku::class.java.getDeclaredMethod(
            "newProcess", Array<String>::class.java, Array<String>::class.java, String::class.java
        )
        m.isAccessible = true
        return m.invoke(null, cmd, null, null) as Process
    }
}
