package com.miri.android

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.Rect
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.Base64
import android.view.Display
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import java.io.ByteArrayOutputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * The core of Miri on Android: reads the screen of whatever app is in front, performs taps, typing,
 * scrolling, swipes and global actions inside every app, and hosts the floating Miri button.
 */
class MiriAccessibilityService : AccessibilityService() {

    companion object {
        @Volatile
        var instance: MiriAccessibilityService? = null
            private set
        private const val MAX_NODES = 160
        private const val MAX_CHARS = 7000
    }

    private val main = Handler(Looper.getMainLooper())
    private val shotExecutor = Executors.newSingleThreadExecutor()
    private var overlay: Overlay? = null

    /** Nodes of the last screen snapshot; the model refers to them by index. */
    private val snapshot = mutableListOf<AccessibilityNodeInfo>()

    /** Scale of the last screenshot (real px = screenshot px * scale). */
    @Volatile var lastShotScale = 1.0
        private set

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
        overlay = Overlay(this).also { it.show() }
        MiriLog.add("שירות הנגישות של מירי פעיל")
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {}
    override fun onInterrupt() {}

    override fun onUnbind(intent: Intent?): Boolean {
        cleanup()
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        cleanup()
        super.onDestroy()
    }

    private fun cleanup() {
        if (instance === this) instance = null
        overlay?.hide()
        overlay = null
    }

    // ================================================================ screen reading

    data class Screen(val text: String, val usefulNodes: Int)

    private fun activeRoot(): AccessibilityNodeInfo? {
        rootInActiveWindow?.let { return it }
        // Fallback: the top application window.
        return try {
            windows.filter { it.type == AccessibilityWindowInfo.TYPE_APPLICATION }
                .maxByOrNull { it.layer }?.root
        } catch (e: Exception) { null }
    }

    fun screenSize(): Pair<Int, Int> {
        val wm = getSystemService(WindowManager::class.java)
        val b = wm.currentWindowMetrics.bounds
        return b.width() to b.height()
    }

    /** Builds a compact numbered list of the visible nodes of the active window. */
    @Synchronized
    fun readScreen(): Screen {
        snapshot.clear()
        val root = activeRoot() ?: return Screen("(אין גישה לחלון הפעיל — אולי מסך נעילה או אפליקציה מוגנת)", 0)
        val (w, h) = screenSize()
        val sb = StringBuilder()
        sb.append("אפליקציה: ").append(root.packageName ?: "?").append("  מסך: ").append(w).append('x').append(h).append('\n')
        var useful = 0
        val r = Rect()

        fun visit(n: AccessibilityNodeInfo?, depth: Int) {
            if (n == null || snapshot.size >= MAX_NODES || sb.length > MAX_CHARS || depth > 40) return
            if (!n.isVisibleToUser) return
            val text = nodeText(n)
            val interesting = text.isNotEmpty() || n.isClickable || n.isEditable || n.isScrollable || n.isCheckable
            if (interesting) {
                n.getBoundsInScreen(r)
                if (r.width() > 0 && r.height() > 0) {
                    val idx = snapshot.size
                    snapshot.add(n)
                    if (text.isNotEmpty()) useful++
                    sb.append('[').append(idx).append("] ").append(shortClass(n))
                    if (text.isNotEmpty()) sb.append(" \"").append(text).append('"')
                    n.viewIdResourceName?.substringAfterLast('/')?.let { if (it.isNotEmpty()) sb.append(" id=").append(it) }
                    val flags = mutableListOf<String>()
                    if (n.isClickable || n.isLongClickable) flags.add("click")
                    if (n.isEditable) flags.add("edit")
                    if (n.isScrollable) flags.add("scroll")
                    if (n.isCheckable) flags.add(if (n.isChecked) "checked" else "unchecked")
                    if (n.isFocused) flags.add("focused")
                    if (n.isSelected) flags.add("selected")
                    if (!n.isEnabled) flags.add("disabled")
                    if (flags.isNotEmpty()) sb.append(" (").append(flags.joinToString(",")).append(')')
                    sb.append(" @").append(r.centerX()).append(',').append(r.centerY()).append('\n')
                }
            }
            for (i in 0 until n.childCount) visit(n.getChild(i), depth + 1)
        }
        visit(root, 0)
        if (snapshot.size >= MAX_NODES || sb.length > MAX_CHARS) sb.append("…(המסך קוצר; גללי לראות עוד)\n")
        return Screen(sb.toString(), useful)
    }

    private fun nodeText(n: AccessibilityNodeInfo): String {
        if (n.isPassword) return "[שדה סיסמה]"
        val t = n.text?.toString()?.trim().orEmpty()
        val d = n.contentDescription?.toString()?.trim().orEmpty()
        val s = when {
            t.isNotEmpty() && d.isNotEmpty() && d != t -> "$t | $d"
            t.isNotEmpty() -> t
            d.isNotEmpty() -> d
            n.isEditable -> n.hintText?.toString()?.trim()?.let { if (it.isNotEmpty()) "רמז: $it" else "" }.orEmpty()
            else -> ""
        }
        val one = s.replace('\n', ' ')
        return if (one.length > 80) one.take(80) + "…" else one
    }

    private fun shortClass(n: AccessibilityNodeInfo): String =
        n.className?.toString()?.substringAfterLast('.') ?: "View"

    @Synchronized
    private fun node(index: Int): AccessibilityNodeInfo? {
        val n = snapshot.getOrNull(index) ?: return null
        return if (n.refresh()) n else null
    }

    /** Everything a human would read on/around a control: used by the safety policy. */
    fun labelOf(n: AccessibilityNodeInfo): String {
        val parts = mutableListOf<String>()
        fun add(x: AccessibilityNodeInfo, depth: Int) {
            if (parts.size > 12) return
            x.text?.toString()?.let { if (it.isNotBlank()) parts.add(it) }
            x.contentDescription?.toString()?.let { if (it.isNotBlank()) parts.add(it) }
            x.viewIdResourceName?.substringAfterLast('/')?.let { if (it.isNotBlank()) parts.add(it.replace('_', ' ')) }
            x.tooltipText?.toString()?.let { if (it.isNotBlank()) parts.add(it) }
            if (depth < 3) for (i in 0 until x.childCount) x.getChild(i)?.let { add(it, depth + 1) }
        }
        add(n, 0)
        return parts.joinToString(" ")
    }

    private fun clickableAncestor(n: AccessibilityNodeInfo): AccessibilityNodeInfo? {
        var cur: AccessibilityNodeInfo? = n
        var hops = 0
        while (cur != null && hops < 8) {
            if (cur.isClickable) return cur
            cur = cur.parent
            hops++
        }
        return null
    }

    /** Deepest visible node containing (x, y) in the active window. */
    fun nodeAt(x: Int, y: Int): AccessibilityNodeInfo? {
        val root = activeRoot() ?: return null
        val r = Rect()
        var best: AccessibilityNodeInfo? = null
        fun visit(n: AccessibilityNodeInfo?, depth: Int) {
            if (n == null || depth > 40 || !n.isVisibleToUser) return
            n.getBoundsInScreen(r)
            if (!r.contains(x, y)) return
            best = n
            for (i in 0 until n.childCount) visit(n.getChild(i), depth + 1)
        }
        visit(root, 0)
        return best
    }

    /** Label of what a tap at (x, y) would hit, including its clickable ancestor. */
    fun labelAt(x: Int, y: Int): String {
        val n = nodeAt(x, y) ?: return ""
        val anc = clickableAncestor(n)
        return if (anc != null && anc != n) labelOf(n) + " " + labelOf(anc) else labelOf(n)
    }

    /** Label for a node index (the node itself plus its clickable ancestor). */
    fun labelForIndex(index: Int): String? {
        val n = node(index) ?: return null
        val anc = clickableAncestor(n)
        return if (anc != null && anc != n) labelOf(n) + " " + labelOf(anc) else labelOf(n)
    }

    fun fieldInfo(index: Int): Pair<Boolean, String>? {
        val n = editableFor(node(index) ?: return null) ?: return null
        val info = listOfNotNull(
            n.hintText?.toString(), n.viewIdResourceName, n.contentDescription?.toString(),
            n.paneTitle?.toString(), n.text?.toString()?.take(40)
        ).joinToString(" ")
        return n.isPassword to info
    }

    // ================================================================ actions

    fun tap(index: Int): String {
        val n = node(index) ?: return "שגיאה: אין רכיב [$index] (קראי את המסך מחדש)"
        val target = clickableAncestor(n)
        if (target != null && target.performAction(AccessibilityNodeInfo.ACTION_CLICK)) return "הוקש [$index]"
        val r = Rect().also { n.getBoundsInScreen(it) }
        return if (tapXy(r.centerX(), r.centerY())) "הוקש [$index] במחווה" else "שגיאה: ההקשה על [$index] נכשלה"
    }

    fun longPress(index: Int): String {
        val n = node(index) ?: return "שגיאה: אין רכיב [$index]"
        var cur: AccessibilityNodeInfo? = n
        var hops = 0
        while (cur != null && hops < 8) {
            if (cur.isLongClickable && cur.performAction(AccessibilityNodeInfo.ACTION_LONG_CLICK)) return "לחיצה ארוכה על [$index]"
            cur = cur.parent; hops++
        }
        val r = Rect().also { n.getBoundsInScreen(it) }
        return if (gesture(linePath(r.centerX(), r.centerY(), r.centerX(), r.centerY()), 800)) "לחיצה ארוכה על [$index] במחווה"
        else "שגיאה: לחיצה ארוכה נכשלה"
    }

    fun longPressXy(x: Int, y: Int): Boolean = gesture(linePath(x, y, x, y), 800)

    fun tapXy(x: Int, y: Int): Boolean = gesture(linePath(x, y, x, y), 60)

    fun swipe(x1: Int, y1: Int, x2: Int, y2: Int, ms: Long): Boolean =
        gesture(linePath(x1, y1, x2, y2), ms.coerceIn(50, 5000))

    private fun linePath(x1: Int, y1: Int, x2: Int, y2: Int) = Path().apply {
        moveTo(x1.toFloat().coerceAtLeast(0f), y1.toFloat().coerceAtLeast(0f))
        lineTo(x2.toFloat().coerceAtLeast(0f) + if (x1 == x2 && y1 == y2) 1f else 0f, y2.toFloat().coerceAtLeast(0f))
    }

    private fun gesture(path: Path, durationMs: Long): Boolean {
        val g = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(path, 0, durationMs))
            .build()
        val latch = CountDownLatch(1)
        var ok = false
        val started = dispatchGesture(g, object : GestureResultCallback() {
            override fun onCompleted(gestureDescription: GestureDescription?) { ok = true; latch.countDown() }
            override fun onCancelled(gestureDescription: GestureDescription?) { latch.countDown() }
        }, main)
        if (!started) return false
        latch.await(durationMs + 3000, TimeUnit.MILLISECONDS)
        return ok
    }

    private fun editableFor(n: AccessibilityNodeInfo): AccessibilityNodeInfo? {
        if (n.isEditable) return n
        // search children
        fun find(x: AccessibilityNodeInfo, depth: Int): AccessibilityNodeInfo? {
            if (x.isEditable) return x
            if (depth > 4) return null
            for (i in 0 until x.childCount) x.getChild(i)?.let { c -> find(c, depth + 1)?.let { return it } }
            return null
        }
        return find(n, 0) ?: activeRoot()?.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)?.takeIf { it.isEditable }
    }

    /** Type text. The caller has ALREADY run SafetyPolicy.classifyType. Refuses password fields again here. */
    fun type(index: Int, text: String, pressEnter: Boolean): String {
        val n0 = node(index) ?: return "שגיאה: אין רכיב [$index]"
        val n = editableFor(n0) ?: return "שגיאה: [$index] אינו שדה טקסט"
        if (n.isPassword) return "חסום: מירי לא מקלידה בשדות סיסמה"
        n.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
        }
        if (!n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)) return "שגיאה: ההקלדה נכשלה"
        if (pressEnter) {
            val ok = n.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)
            return if (ok) "הוקלד ונלחץ Enter" else "הוקלד (Enter נכשל)"
        }
        return "הוקלד"
    }

    fun scroll(index: Int?, direction: String): String {
        val forward = direction in setOf("down", "right", "forward")
        val target: AccessibilityNodeInfo? = if (index != null) {
            var cur = node(index)
            var hops = 0
            while (cur != null && !cur.isScrollable && hops < 8) { cur = cur.parent; hops++ }
            cur
        } else largestScrollable()
        if (target != null) {
            val action = if (forward) AccessibilityNodeInfo.ACTION_SCROLL_FORWARD else AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
            if (target.performAction(action)) return "נגלל $direction"
        }
        // Fallback: swipe on the screen.
        val (w, h) = screenSize()
        val cx = w / 2
        val cy = h / 2
        val ok = when (direction) {
            "down" -> swipe(cx, (h * 0.75).toInt(), cx, (h * 0.3).toInt(), 350)
            "up" -> swipe(cx, (h * 0.3).toInt(), cx, (h * 0.75).toInt(), 350)
            "right" -> swipe((w * 0.8).toInt(), cy, (w * 0.2).toInt(), cy, 300)
            else -> swipe((w * 0.2).toInt(), cy, (w * 0.8).toInt(), cy, 300)
        }
        return if (ok) "נגלל $direction (מחווה)" else "שגיאה: הגלילה נכשלה"
    }

    private fun largestScrollable(): AccessibilityNodeInfo? {
        val root = activeRoot() ?: return null
        var best: AccessibilityNodeInfo? = null
        var bestArea = 0
        val r = Rect()
        fun visit(n: AccessibilityNodeInfo?, depth: Int) {
            if (n == null || depth > 40 || !n.isVisibleToUser) return
            if (n.isScrollable) {
                n.getBoundsInScreen(r)
                val a = r.width() * r.height()
                if (a > bestArea) { bestArea = a; best = n }
            }
            for (i in 0 until n.childCount) visit(n.getChild(i), depth + 1)
        }
        visit(root, 0)
        return best
    }

    fun global(name: String): String {
        val action = when (name) {
            "back" -> GLOBAL_ACTION_BACK
            "home" -> GLOBAL_ACTION_HOME
            "recents" -> GLOBAL_ACTION_RECENTS
            "notifications" -> GLOBAL_ACTION_NOTIFICATIONS
            "quick_settings" -> GLOBAL_ACTION_QUICK_SETTINGS
            "lock_screen" -> GLOBAL_ACTION_LOCK_SCREEN
            "power_dialog" -> GLOBAL_ACTION_POWER_DIALOG
            else -> return "שגיאה: פעולה לא מוכרת $name"
        }
        return if (performGlobalAction(action)) "בוצע $name" else "שגיאה: $name נכשל"
    }

    fun launcherApps(): List<AppMatcher.App> {
        val pm = packageManager
        val intent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        return pm.queryIntentActivities(intent, 0).map {
            AppMatcher.App(it.loadLabel(pm).toString(), it.activityInfo.packageName)
        }.distinctBy { it.packageName }
    }

    fun openApp(name: String): String {
        val apps = launcherApps()
        val app = AppMatcher.best(name, apps)
            ?: return "לא נמצאה אפליקציה בשם \"$name\". הכי קרובות: " +
                AppMatcher.top(name, apps).joinToString(", ") { it.label }
        val launch = packageManager.getLaunchIntentForPackage(app.packageName)
            ?: return "שגיאה: אי אפשר לפתוח את ${app.label}"
        launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED)
        return try {
            startActivity(launch)
            "נפתחה ${app.label} (${app.packageName})"
        } catch (e: Exception) {
            "שגיאה בפתיחת ${app.label}: ${e.message}"
        }
    }

    /** Screenshot as base64 JPEG, long side ~1000px. Null on failure (e.g. secure window). */
    fun screenshotJpegBase64(): String? {
        val latch = CountDownLatch(1)
        var result: String? = null
        try {
            takeScreenshot(Display.DEFAULT_DISPLAY, shotExecutor, object : TakeScreenshotCallback {
                override fun onSuccess(screenshot: ScreenshotResult) {
                    try {
                        val hb = screenshot.hardwareBuffer
                        val hw = Bitmap.wrapHardwareBuffer(hb, screenshot.colorSpace)
                        val bmp = hw?.copy(Bitmap.Config.ARGB_8888, false)
                        hb.close()
                        if (bmp != null) {
                            val long = maxOf(bmp.width, bmp.height)
                            val scale = if (long > 1000) 1000.0 / long else 1.0
                            val out = if (scale < 1.0) Bitmap.createScaledBitmap(
                                bmp, (bmp.width * scale).toInt(), (bmp.height * scale).toInt(), true
                            ) else bmp
                            lastShotScale = 1.0 / scale
                            val bos = ByteArrayOutputStream()
                            out.compress(Bitmap.CompressFormat.JPEG, 70, bos)
                            result = Base64.encodeToString(bos.toByteArray(), Base64.NO_WRAP)
                        }
                    } catch (e: Exception) {
                        MiriLog.add("צילום מסך נכשל: ${e.message}")
                    } finally {
                        latch.countDown()
                    }
                }

                override fun onFailure(errorCode: Int) {
                    MiriLog.add("צילום מסך נכשל (קוד $errorCode)")
                    latch.countDown()
                }
            })
        } catch (e: Exception) {
            MiriLog.add("צילום מסך נכשל: ${e.message}")
            return null
        }
        latch.await(5, TimeUnit.SECONDS)
        return result
    }

    fun overlay(): Overlay? = overlay
}
