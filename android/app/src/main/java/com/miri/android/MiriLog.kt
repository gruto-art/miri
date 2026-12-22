package com.miri.android

import android.os.Handler
import android.os.Looper
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** In-memory log of recent actions, shown in the main screen. Never receives the API key. */
object MiriLog {
    private const val MAX = 300
    private val lines = ArrayDeque<String>()
    private val listeners = mutableListOf<() -> Unit>()
    private val main = Handler(Looper.getMainLooper())
    private val fmt = SimpleDateFormat("HH:mm:ss", Locale.US)

    @Synchronized
    fun add(msg: String) {
        lines.addLast("${fmt.format(Date())}  $msg")
        while (lines.size > MAX) lines.removeFirst()
        main.post { listeners.toList().forEach { it() } }
    }

    @Synchronized
    fun text(): String = lines.joinToString("\n")

    fun listen(l: () -> Unit) { main.post { listeners.add(l) } }
    fun unlisten(l: () -> Unit) { main.post { listeners.remove(l) } }
}
