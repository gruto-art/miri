package com.miri.android

import android.content.Context
import android.os.Handler
import android.os.Looper
import com.anthropic.client.AnthropicClient
import com.anthropic.client.okhttp.AnthropicOkHttpClient
import com.anthropic.core.JsonValue
import com.anthropic.errors.AnthropicServiceException
import com.anthropic.models.messages.Base64ImageSource
import com.anthropic.models.messages.CacheControlEphemeral
import com.anthropic.models.messages.ContentBlockParam
import com.anthropic.models.messages.ImageBlockParam
import com.anthropic.models.messages.MessageCreateParams
import com.anthropic.models.messages.MessageParam
import com.anthropic.models.messages.OutputConfig
import com.anthropic.models.messages.StopReason
import com.anthropic.models.messages.TextBlockParam
import com.anthropic.models.messages.Tool
import com.anthropic.models.messages.ToolResultBlockParam
import com.anthropic.models.messages.ToolUseBlock
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/** Process-wide controller: one task at a time, status listeners, shared Voice. */
object Miri {
    private val executor = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private val statusListeners = mutableListOf<(String) -> Unit>()
    @Volatile private var cancel: AtomicBoolean? = null
    private var voice: Voice? = null

    fun voice(ctx: Context): Voice = voice ?: Voice(ctx.applicationContext).also { voice = it }

    fun addStatusListener(l: (String) -> Unit) = synchronized(statusListeners) { statusListeners.add(l) }
    fun removeStatusListener(l: (String) -> Unit) = synchronized(statusListeners) { statusListeners.remove(l) }

    fun status(s: String) {
        val ls = synchronized(statusListeners) { statusListeners.toList() }
        main.post { ls.forEach { it(s) } }
    }

    fun isRunning() = cancel != null

    fun stop() {
        cancel?.set(true)
        voice?.stopTts()
        MiriLog.add("■ נעצר על ידי המשתמש")
    }

    fun start(ctx: Context, request: String) {
        val text = request.trim()
        if (text.isEmpty()) return
        if (isRunning()) {
            status("מירי עוד עובדת על הבקשה הקודמת")
            return
        }
        val flag = AtomicBoolean(false)
        cancel = flag
        val app = ctx.applicationContext
        MiriLog.add("🗣 $text")
        executor.execute {
            val prefs = Prefs(app)
            val reply = try {
                Agent(prefs, flag).run(text)
            } catch (e: Throwable) {
                "שגיאה: ${e.message ?: e.javaClass.simpleName}"
            } finally {
                cancel = null
            }
            MiriLog.add("מירי: $reply")
            status(if (reply.startsWith("שגיאה")) reply else "✓ $reply")
            if (prefs.speak && !flag.get()) voice(app).speak(reply)
        }
    }
}

/**
 * Manual tool-use loop (manual so that every risky action can be stopped for the user's yes/no).
 * Uses the official Anthropic Java SDK.
 */
class Agent(private val prefs: Prefs, private val cancelled: AtomicBoolean) {

    companion object {
        const val MAX_STEPS = 25

        val SYSTEM_PROMPT = """
את מירי, עוזרת קולית שרצה בתוך טלפון אנדרואיד ומפעילה אותו מבפנים בשביל המשתמש.
את מדברת על עצמך בלשון נקבה ופונה למשתמש בלשון זכר. עני תמיד בעברית, קצר (משפט או שניים) — התשובה גם מוקראת בקול.

איך לעבוד:
- פעלי מיד. כשמבקשים משימה רב-שלבית, פשוט בצעי את כל השלבים בלי לשאול באמצע.
- בכל תור תקבלי את המסך הנוכחי כרשימה ממוספרת: [מספר] סוג "טקסט" id=... (דגלים) @x,y.
  הקישי לפי מספר (tap) עדיף על פני קואורדינטות. אחרי כל פעולה תקבלי את המסך המעודכן.
- אם הרשימה לא מספיקה (משחק, תמונה, מפה, WebView ריק) בקשי צילום מסך עם screenshot.
- לפתיחת אפליקציה השתמשי ב-open_app עם השם שלה. לחזרה: global_action back. למסך הבית: home.
- shell מריץ פקודות טרמינל במכשיר (input, am, pm, settings, dumpsys, cmd, getprop, ls...). התוצאה תגיד איזה backend פעיל.
- כשסיימת, קראי ל-finish עם הודעה קצרה למשתמש על מה שנעשה (או מה לא הצליח ולמה).

בטיחות (נאכפת על ידי האפליקציה, לא על ידך):
- לחיצות על שליחה/תשלום/קנייה/הזמנה/מחיקה/התקנה/שיחה ופקודות שמשנות את המכשיר יעצרו לאישור המשתמש. זה בסדר — פשוט בקשי את הפעולה; אם המשתמש סירב, עצרי ודווחי.
- אסור להקליד סיסמאות, מספרי כרטיס אשראי, קודי אימות או CVV, וגם לא לנסות לעקוף את זה (למשל דרך shell). אם צריך — בקשי מהמשתמש להקליד בעצמו.
- אל תבצעי פעולות שהמשתמש לא ביקש.
""".trim()
    }

    private lateinit var client: AnthropicClient
    private val svc get() = MiriAccessibilityService.instance

    fun run(request: String): String {
        val key = prefs.apiKey
        if (key.isBlank()) return "שגיאה: חסר מפתח API — הדבק אותו במסך ההגדרות של מירי"
        client = AnthropicOkHttpClient.builder().apiKey(key).build()

        val messages = mutableListOf<MessageParam>()
        val first = mutableListOf<ContentBlockParam>()
        val screen = currentScreenText()
        first.add(textBlock("בקשת המשתמש: $request\n\nshell backend: ${Shell.backendName()}\n\nהמסך הנוכחי:\n${screen.first}"))
        if (screen.second < 3) screenshotBlock()?.let { first.add(ContentBlockParam.ofImage(it)) }
        messages.add(MessageParam.ofUserOfContentBlockParams(first))

        var lastText = ""
        for (step in 1..MAX_STEPS) {
            if (cancelled.get()) return "עצרתי."
            Miri.status("חושבת… ($step)")
            val builder = MessageCreateParams.builder()
                .model(prefs.model)
                .maxTokens(8000L)
                .system(SYSTEM_PROMPT)
                .messages(messages)
                .outputConfig(OutputConfig.builder().effort(OutputConfig.Effort.LOW).build())
                .cacheControl(CacheControlEphemeral.builder().build())
            TOOLS.forEach { builder.addTool(it) }
            val params = builder.build()

            val response = try {
                client.messages().create(params)
            } catch (e: AnthropicServiceException) {
                val code = e.statusCode()
                return when (code) {
                    401 -> "שגיאה: מפתח ה-API לא תקין"
                    429 -> "שגיאה: יותר מדי בקשות, נסה שוב עוד רגע"
                    529, 503 -> "שגיאה: השרת עמוס, נסה שוב"
                    else -> "שגיאה מהשרת ($code): ${e.message?.take(200)}"
                }
            } catch (e: Exception) {
                return "שגיאה: אין חיבור לשרת (${e.message?.take(120)})"
            }
            if (cancelled.get()) return "עצרתי."

            // Always keep the full assistant content (thinking blocks included, unchanged).
            messages.add(response.toParam())

            val uses = mutableListOf<ToolUseBlock>()
            val texts = mutableListOf<String>()
            for (block in response.content()) {
                block.toolUse().ifPresent { uses.add(it) }
                block.text().ifPresent { if (it.text().isNotBlank()) texts.add(it.text()) }
            }
            if (texts.isNotEmpty()) lastText = texts.joinToString(" ")

            val stop = response.stopReason().orElse(null)
            if (stop == StopReason.REFUSAL) return "אני לא יכולה לעזור בזה."
            if (stop == StopReason.MAX_TOKENS) {
                // A tool_use cut off by max_tokens may be partial: never execute it.
                return if (lastText.isNotBlank()) lastText else "שגיאה: התשובה נקטעה באמצע"
            }
            if (uses.isEmpty()) {
                return lastText.ifBlank { "סיימתי." }
            }

            val results = mutableListOf<ContentBlockParam>()
            var finishMessage: String? = null
            val lastActionIdx = uses.indexOfLast { it.name() !in setOf("finish", "get_screen", "screenshot", "wait") }
            for ((i, use) in uses.withIndex()) {
                if (cancelled.get()) return "עצרתי."
                val input = try {
                    @Suppress("UNCHECKED_CAST")
                    (use._input().convert(Map::class.java) as? Map<String, Any?>) ?: emptyMap()
                } catch (e: Exception) { emptyMap() }
                if (use.name() == "finish") {
                    finishMessage = input["message"]?.toString() ?: "סיימתי."
                    results.add(toolResult(use.id(), "ok"))
                    continue
                }
                Miri.status("מבצעת: ${use.name()}")
                val r = execute(use.name(), input, attachScreen = i == lastActionIdx)
                MiriLog.add("• ${use.name()} ${brief(input)} → ${r.text.lineSequence().firstOrNull()?.take(100) ?: ""}")
                results.add(
                    if (r.imageB64 != null) toolResultWithImage(use.id(), r.text, r.imageB64)
                    else toolResult(use.id(), r.text, r.error)
                )
            }
            if (finishMessage != null) return finishMessage
            messages.add(MessageParam.ofUserOfContentBlockParams(results))
        }
        return "עצרתי אחרי $MAX_STEPS צעדים. ${lastText.take(200)}".trim()
    }

    // ------------------------------------------------------------ tool execution

    private data class R(val text: String, val error: Boolean = false, val imageB64: String? = null)

    private fun currentScreenText(): Pair<String, Int> {
        val s = svc ?: return "(שירות הנגישות של מירי כבוי — אין גישה למסך. בקשי מהמשתמש להפעיל אותו בהגדרות > נגישות)" to 0
        val sc = s.readScreen()
        return sc.text to sc.usefulNodes
    }

    private fun screenshotBlock(): ImageBlockParam? {
        val b64 = svc?.screenshotJpegBase64() ?: return null
        return ImageBlockParam.builder()
            .source(Base64ImageSource.builder().data(b64).mediaType(Base64ImageSource.MediaType.IMAGE_JPEG).build())
            .build()
    }

    private fun Map<String, Any?>.int(k: String): Int? = when (val v = this[k]) {
        is Number -> v.toInt()
        is String -> v.trim().toDoubleOrNull()?.toInt()
        else -> null
    }

    private fun Map<String, Any?>.str(k: String): String? = this[k]?.toString()

    private fun Map<String, Any?>.bool(k: String): Boolean = when (val v = this[k]) {
        is Boolean -> v
        is String -> v.equals("true", true)
        else -> false
    }

    private fun needService(): MiriAccessibilityService? = svc

    private fun afterAction(text: String, attachScreen: Boolean): R {
        if (!attachScreen) return R(text)
        Thread.sleep(700)
        return R(text + "\n\nהמסך עכשיו:\n" + currentScreenText().first)
    }

    private fun confirmOrDeny(decision: SafetyPolicy.Decision, what: String): String? {
        return when (decision.level) {
            SafetyPolicy.Level.ALLOW -> null
            SafetyPolicy.Level.BLOCK -> "חסום על ידי מדיניות הבטיחות: ${decision.reason}"
            SafetyPolicy.Level.CONFIRM -> {
                Miri.status("מחכה לאישור: ${decision.reason}")
                if (Confirmer.ask(what)) null else "המשתמש לא אישר את הפעולה (${decision.reason}). אל תנסי שוב; דווחי לו."
            }
        }
    }

    private fun execute(name: String, a: Map<String, Any?>, attachScreen: Boolean): R {
        val s = needService()
        val noService = R("שירות הנגישות של מירי כבוי — אי אפשר לפעול על המסך", true)
        return try {
            when (name) {
                "get_screen" -> R(currentScreenText().first)
                "screenshot" -> {
                    val b64 = s?.screenshotJpegBase64() ?: return R("צילום המסך נכשל (אולי חלון מוגן)", true)
                    val scale = s.lastShotScale
                    R("צילום מסך. קנה מידה: פיקסל בתמונה × ${"%.2f".format(scale)} = פיקסל אמיתי. " +
                        "ב-tap_xy אפשר לשלוח space=\"screenshot\" ולתת קואורדינטות מהתמונה.", imageB64 = b64)
                }
                "tap", "long_press" -> {
                    s ?: return noService
                    val idx = a.int("index") ?: return R("חסר index", true)
                    val label = s.labelForIndex(idx) ?: return R("אין רכיב [$idx] — קראי את המסך מחדש", true)
                    confirmOrDeny(SafetyPolicy.classifyTap(label), "ללחוץ על \"${label.take(60)}\"?")?.let { return R(it, true) }
                    val res = if (name == "tap") s.tap(idx) else s.longPress(idx)
                    afterAction(res, attachScreen)
                }
                "tap_xy" -> {
                    s ?: return noService
                    var x = a.int("x") ?: return R("חסר x", true)
                    var y = a.int("y") ?: return R("חסר y", true)
                    if (a.str("space") == "screenshot") {
                        x = (x * s.lastShotScale).toInt(); y = (y * s.lastShotScale).toInt()
                    }
                    val label = s.labelAt(x, y)
                    confirmOrDeny(SafetyPolicy.classifyTap(label), "ללחוץ על \"${label.take(60).ifBlank { "$x,$y" }}\"?")?.let { return R(it, true) }
                    val ok = if (a.bool("long")) s.longPressXy(x, y) else s.tapXy(x, y)
                    afterAction(if (ok) "הוקש ב-$x,$y" else "ההקשה נכשלה", attachScreen)
                }
                "type_text" -> {
                    s ?: return noService
                    val idx = a.int("index") ?: return R("חסר index", true)
                    val text = a.str("text") ?: return R("חסר text", true)
                    val (isPwd, info) = s.fieldInfo(idx) ?: return R("[$idx] אינו שדה טקסט", true)
                    val d = SafetyPolicy.classifyType(text, isPwd, info)
                    if (d.blocked) return R("חסום: ${d.reason}. בקשי מהמשתמש להקליד בעצמו.", true)
                    val enter = a.bool("press_enter")
                    if (enter) {
                        confirmOrDeny(SafetyPolicy.classifyEnter(info), "להקליד \"${text.take(40)}\" וללחוץ Enter (שליחה)?")
                            ?.let { return R(it, true) }
                    }
                    afterAction(s.type(idx, text, enter), attachScreen)
                }
                "scroll" -> {
                    s ?: return noService
                    afterAction(s.scroll(a.int("index"), a.str("direction") ?: "down"), attachScreen)
                }
                "swipe" -> {
                    s ?: return noService
                    val x1 = a.int("x1"); val y1 = a.int("y1"); val x2 = a.int("x2"); val y2 = a.int("y2")
                    if (x1 == null || y1 == null || x2 == null || y2 == null) return R("חסרות קואורדינטות", true)
                    val ok = s.swipe(x1, y1, x2, y2, (a.int("ms") ?: 300).toLong())
                    afterAction(if (ok) "הוחלק" else "ההחלקה נכשלה", attachScreen)
                }
                "global_action" -> {
                    s ?: return noService
                    afterAction(s.global(a.str("action") ?: ""), attachScreen)
                }
                "open_app" -> {
                    s ?: return noService
                    val res = s.openApp(a.str("name") ?: return R("חסר name", true))
                    if (attachScreen) Thread.sleep(800)
                    afterAction(res, attachScreen)
                }
                "shell" -> {
                    val cmd = a.str("command")?.trim() ?: return R("חסר command", true)
                    confirmOrDeny(SafetyPolicy.classifyShell(cmd), "להריץ בטרמינל:\n$cmd")?.let { return R(it, true) }
                    val res = Shell.run(cmd)
                    val text = "[backend: ${res.backend}] exit=${res.code}\n${res.output.ifBlank { "(אין פלט)" }}"
                    if (attachScreen && s != null) afterAction(text, true) else R(text, res.code != 0)
                }
                "wait" -> {
                    val sec = (a.int("seconds") ?: 1).coerceIn(1, 10)
                    var waited = 0
                    while (waited < sec * 10 && !cancelled.get()) { Thread.sleep(100); waited++ }
                    R("חיכיתי $sec שניות\n\nהמסך עכשיו:\n" + currentScreenText().first)
                }
                else -> R("כלי לא מוכר: $name", true)
            }
        } catch (e: Exception) {
            R("שגיאה בביצוע $name: ${e.message}", true)
        }
    }

    private fun brief(a: Map<String, Any?>): String =
        a.entries.joinToString(" ") { "${it.key}=${it.value.toString().take(40)}" }

    // ------------------------------------------------------------ SDK helpers

    private fun textBlock(t: String) = ContentBlockParam.ofText(TextBlockParam.builder().text(t).build())

    private fun toolResult(id: String, text: String, isError: Boolean = false) =
        ContentBlockParam.ofToolResult(
            ToolResultBlockParam.builder().toolUseId(id).content(text).isError(isError).build()
        )

    private fun toolResultWithImage(id: String, text: String, b64: String): ContentBlockParam {
        val img = ImageBlockParam.builder()
            .source(Base64ImageSource.builder().data(b64).mediaType(Base64ImageSource.MediaType.IMAGE_JPEG).build())
            .build()
        return ContentBlockParam.ofToolResult(
            ToolResultBlockParam.builder()
                .toolUseId(id)
                .contentOfBlocks(
                    listOf(
                        ToolResultBlockParam.Content.Block.ofText(TextBlockParam.builder().text(text).build()),
                        ToolResultBlockParam.Content.Block.ofImage(img)
                    )
                )
                .build()
        )
    }
}

// ---------------------------------------------------------------- tool definitions

private fun prop(type: String, desc: String, enum: List<String>? = null): Map<String, Any> {
    val m = mutableMapOf<String, Any>("type" to type, "description" to desc)
    if (enum != null) m["enum"] = enum
    return m
}

private fun tool(name: String, desc: String, props: Map<String, Map<String, Any>>, required: List<String> = emptyList()): Tool {
    val p = Tool.InputSchema.Properties.builder()
    props.forEach { (k, v) -> p.putAdditionalProperty(k, JsonValue.from(v)) }
    return Tool.builder()
        .name(name)
        .description(desc)
        .inputSchema(Tool.InputSchema.builder().properties(p.build()).required(required).build())
        .build()
}

val TOOLS: List<Tool> = listOf(
    tool("get_screen", "Read the current screen again as a numbered list. Call when you need a fresh view without acting.", emptyMap()),
    tool("screenshot", "Take a screenshot (JPEG) of the screen. Call only when the numbered list is not enough (games, images, maps, empty WebViews).", emptyMap()),
    tool(
        "tap", "Tap an element by its [index] from the latest screen list. Preferred way to press buttons, list items and fields.",
        mapOf("index" to prop("integer", "Element index from the latest screen list")), listOf("index")
    ),
    tool(
        "tap_xy", "Tap at screen coordinates. Use only when the element has no index.",
        mapOf(
            "x" to prop("integer", "X in pixels"), "y" to prop("integer", "Y in pixels"),
            "space" to prop("string", "'screen' (default, real pixels as in the list's @x,y) or 'screenshot' (pixels of the last screenshot)", listOf("screen", "screenshot")),
            "long" to prop("boolean", "Long-press instead of tap")
        ), listOf("x", "y")
    ),
    tool(
        "long_press", "Long-press an element by index (context menus, selecting messages).",
        mapOf("index" to prop("integer", "Element index")), listOf("index")
    ),
    tool(
        "type_text", "Type text into an editable field (replaces its content). Tap the field first if needed.",
        mapOf(
            "index" to prop("integer", "Index of the field (or a container holding it)"),
            "text" to prop("string", "Text to type"),
            "press_enter" to prop("boolean", "Press the keyboard's Enter/Search/Go after typing")
        ), listOf("index", "text")
    ),
    tool(
        "scroll", "Scroll a list or the whole screen.",
        mapOf(
            "direction" to prop("string", "Direction of the content movement the user wants to see: down = see more below", listOf("down", "up", "left", "right")),
            "index" to prop("integer", "Optional index of the scrollable element; omit for the main list on screen")
        ), listOf("direction")
    ),
    tool(
        "swipe", "Swipe gesture from (x1,y1) to (x2,y2) in real screen pixels.",
        mapOf(
            "x1" to prop("integer", "start x"), "y1" to prop("integer", "start y"),
            "x2" to prop("integer", "end x"), "y2" to prop("integer", "end y"),
            "ms" to prop("integer", "duration in ms (default 300)")
        ), listOf("x1", "y1", "x2", "y2")
    ),
    tool(
        "global_action", "System navigation: back, home, recents, notifications shade, quick settings, lock screen, power dialog.",
        mapOf("action" to prop("string", "Which action", listOf("back", "home", "recents", "notifications", "quick_settings", "lock_screen", "power_dialog"))),
        listOf("action")
    ),
    tool(
        "open_app", "Open an installed app by its name (Hebrew or English, e.g. 'וואטסאפ', 'Chrome', 'הגדרות').",
        mapOf("name" to prop("string", "App name as the user said it")), listOf("name")
    ),
    tool(
        "shell", "Run a shell command on the phone (terminal level). With Shizuku it runs as the adb shell user (input, am, pm, settings, dumpsys, cmd, getprop...). Without Shizuku it runs inside the app sandbox (limited). Commands that change things need the user's approval.",
        mapOf("command" to prop("string", "The command line")), listOf("command")
    ),
    tool(
        "wait", "Wait a few seconds for something to load, then get the screen.",
        mapOf("seconds" to prop("integer", "1-10")), listOf("seconds")
    ),
    tool(
        "finish", "Call when the task is done (or cannot be done). The message is shown and spoken to the user.",
        mapOf("message" to prop("string", "Short Hebrew message to the user")), listOf("message")
    )
)
