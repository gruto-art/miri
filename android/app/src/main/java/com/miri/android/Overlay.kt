package com.miri.android

import android.Manifest
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import kotlin.math.abs

/**
 * Floating Miri button over all apps (TYPE_ACCESSIBILITY_OVERLAY, no extra permission).
 * Tap = listen. Long-press = stop the current task. Also shows a status line and the yes/no card.
 */
class Overlay(private val service: MiriAccessibilityService) {
    private val wm = service.getSystemService(WindowManager::class.java)
    private val main = Handler(Looper.getMainLooper())
    private var root: LinearLayout? = null
    private var status: TextView? = null
    private var params: WindowManager.LayoutParams? = null
    private var card: View? = null
    private val hideStatus = Runnable { status?.visibility = View.GONE }

    private val statusListener: (String) -> Unit = { s -> setStatus(s) }

    private val confirmUi = Confirmer.Ui { question, answer -> showConfirm(question, answer) }

    private fun dp(v: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), service.resources.displayMetrics).toInt()

    fun show() {
        if (root != null) return
        val bubble = TextView(service).apply {
            text = "מ"
            setTextColor(Color.WHITE)
            textSize = 24f
            gravity = Gravity.CENTER
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Color.parseColor("#7B3FE4"))
                setStroke(dp(2), Color.WHITE)
            }
            elevation = dp(6).toFloat()
            layoutParams = LinearLayout.LayoutParams(dp(54), dp(54))
            contentDescription = "מירי — הקשה להקשבה, לחיצה ארוכה לעצירה"
        }
        val st = TextView(service).apply {
            setTextColor(Color.WHITE)
            textSize = 13f
            setPadding(dp(10), dp(6), dp(10), dp(6))
            background = GradientDrawable().apply {
                cornerRadius = dp(14).toFloat()
                setColor(Color.parseColor("#E6222222"))
            }
            maxWidth = dp(240)
            visibility = View.GONE
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { marginStart = dp(6); gravity = Gravity.CENTER_VERTICAL }
        }
        val ll = LinearLayout(service).apply {
            orientation = LinearLayout.HORIZONTAL
            layoutDirection = View.LAYOUT_DIRECTION_LTR
            addView(bubble)
            addView(st)
        }
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.LEFT
            x = dp(8)
            y = dp(220)
        }
        attachTouch(bubble, ll, lp)
        try {
            wm.addView(ll, lp)
        } catch (e: Exception) {
            MiriLog.add("לא הצלחתי להציג את הכפתור הצף: ${e.message}")
            return
        }
        root = ll; status = st; params = lp
        Miri.addStatusListener(statusListener)
        Confirmer.register(confirmUi)
    }

    fun hide() {
        Miri.removeStatusListener(statusListener)
        Confirmer.unregister(confirmUi)
        main.post {
            card?.let { try { wm.removeView(it) } catch (_: Exception) {} }
            card = null
            root?.let { try { wm.removeView(it) } catch (_: Exception) {} }
            root = null
        }
    }

    private fun attachTouch(bubble: View, container: View, lp: WindowManager.LayoutParams) {
        val slop = ViewConfiguration.get(service).scaledTouchSlop
        val longTimeout = ViewConfiguration.getLongPressTimeout().toLong()
        var downX = 0f; var downY = 0f; var startX = 0; var startY = 0
        var dragging = false; var longFired = false
        val longPress = Runnable {
            longFired = true
            bubble.performHapticFeedback(android.view.HapticFeedbackConstants.LONG_PRESS)
            Miri.stop()
            setStatus("נעצר")
        }
        bubble.setOnTouchListener { _, e ->
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    downX = e.rawX; downY = e.rawY; startX = lp.x; startY = lp.y
                    dragging = false; longFired = false
                    main.postDelayed(longPress, longTimeout)
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = e.rawX - downX; val dy = e.rawY - downY
                    if (!dragging && (abs(dx) > slop || abs(dy) > slop)) {
                        dragging = true
                        main.removeCallbacks(longPress)
                    }
                    if (dragging) {
                        lp.x = (startX + dx).toInt(); lp.y = (startY + dy).toInt()
                        try { wm.updateViewLayout(container, lp) } catch (_: Exception) {}
                    }
                }
                MotionEvent.ACTION_UP -> {
                    main.removeCallbacks(longPress)
                    if (!dragging && !longFired) onTap()
                }
                MotionEvent.ACTION_CANCEL -> main.removeCallbacks(longPress)
            }
            true
        }
    }

    private fun onTap() {
        if (service.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            setStatus("צריך הרשאת מיקרופון — פתח את אפליקציית מירי")
            return
        }
        setStatus("מקשיבה…", sticky = true)
        Miri.voice(service).listen(object : Voice.Listener {
            override fun onPartial(text: String) = setStatus(text, sticky = true)
            override fun onFinal(text: String) {
                if (Answers.isStop(text)) {
                    Miri.stop(); setStatus("נעצר"); return
                }
                if (Miri.isRunning()) {
                    setStatus("מירי עוד עובדת — לחיצה ארוכה לעצירה"); return
                }
                Miri.start(service, text)
            }
            override fun onError(message: String) = setStatus(message)
        })
    }

    fun setStatus(text: String, sticky: Boolean = false) {
        main.post {
            val st = status ?: return@post
            st.text = text
            st.visibility = if (text.isEmpty()) View.GONE else View.VISIBLE
            main.removeCallbacks(hideStatus)
            val busy = sticky || text.startsWith("חושבת") || text.startsWith("מבצעת") || text.startsWith("מקשיבה")
            if (!busy) main.postDelayed(hideStatus, 6000)
        }
    }

    // ------------------------------------------------------------ confirm card

    private fun showConfirm(question: String, answer: (Boolean) -> Unit) {
        card?.let { try { wm.removeView(it) } catch (_: Exception) {} }
        var answered = false
        fun finish(yes: Boolean) {
            if (answered) return
            answered = true
            Miri.voice(service).stopListening()
            card?.let { try { wm.removeView(it) } catch (_: Exception) {} }
            card = null
            answer(yes)
        }
        val box = LinearLayout(service).apply {
            orientation = LinearLayout.VERTICAL
            layoutDirection = View.LAYOUT_DIRECTION_RTL
            setPadding(dp(18), dp(16), dp(18), dp(12))
            background = GradientDrawable().apply {
                cornerRadius = dp(18).toFloat()
                setColor(Color.WHITE)
                setStroke(dp(2), Color.parseColor("#7B3FE4"))
            }
            elevation = dp(10).toFloat()
        }
        box.addView(TextView(service).apply {
            text = "מירי מבקשת אישור"
            textSize = 15f
            setTextColor(Color.parseColor("#7B3FE4"))
        })
        box.addView(TextView(service).apply {
            text = question
            textSize = 17f
            setTextColor(Color.BLACK)
            setPadding(0, dp(6), 0, dp(10))
        })
        val row = LinearLayout(service).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.END }
        row.addView(Button(service).apply { text = "כן, לבצע"; setOnClickListener { finish(true) } })
        row.addView(Button(service).apply { text = "לא"; setOnClickListener { finish(false) } })
        box.addView(row)
        box.addView(TextView(service).apply {
            text = "אפשר גם להגיד \"כן\" או \"לא\""
            textSize = 12f
            setTextColor(Color.GRAY)
        })
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.CENTER
            horizontalMargin = 0.05f
        }
        try {
            wm.addView(box, lp)
            card = box
        } catch (e: Exception) {
            MiriLog.add("לא הצלחתי להציג כרטיס אישור: ${e.message}")
            answer(false)
            return
        }
        setStatus("מחכה לאישור שלך", sticky = true)
        if (service.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            main.postDelayed({
                if (answered) return@postDelayed
                Miri.voice(service).listen(object : Voice.Listener {
                    override fun onFinal(text: String) {
                        when {
                            Answers.isNo(text) -> main.post { finish(false) }
                            Answers.isYes(text) -> main.post { finish(true) }
                            else -> setStatus("לא הבנתי — הקש כן או לא", sticky = true)
                        }
                    }
                    override fun onError(message: String) = setStatus("הקש כן או לא", sticky = true)
                })
            }, 400)
        }
    }
}
