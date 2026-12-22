package com.miri.android

import android.app.Activity
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.util.TypedValue
import android.view.KeyEvent
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.util.concurrent.Executors

/**
 * A simple terminal the user drives himself. Commands typed here are the user's own, so only the
 * BLOCK part of the safety policy applies (su, wiping storage roots, factory reset...).
 */
class TerminalActivity : Activity() {
    private val exec = Executors.newSingleThreadExecutor()
    private lateinit var out: TextView
    private lateinit var scroll: ScrollView

    private fun dp(v: Int) = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).toInt()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(8), dp(8), dp(8))
            setBackgroundColor(Color.parseColor("#111111"))
            layoutDirection = View.LAYOUT_DIRECTION_LTR
        }
        out = TextView(this).apply {
            typeface = Typeface.MONOSPACE
            textSize = 12f
            setTextColor(Color.parseColor("#B8F5B0"))
            setTextIsSelectable(true)
            text = "backend: ${Shell.backendName()}\n"
        }
        scroll = ScrollView(this).apply {
            addView(out)
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f)
        }
        col.addView(scroll)
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val input = EditText(this).apply {
            typeface = Typeface.MONOSPACE
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            hint = "$ getprop ro.product.model"
            isSingleLine = true
            imeOptions = EditorInfo.IME_ACTION_GO
            textDirection = View.TEXT_DIRECTION_LTR
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        val run = Button(this).apply { text = "הרץ"; isAllCaps = false }
        row.addView(input)
        row.addView(run)
        col.addView(row)
        setContentView(col)

        fun go() {
            val cmd = input.text.toString().trim()
            if (cmd.isEmpty()) return
            input.setText("")
            append("\n$ $cmd\n")
            val d = SafetyPolicy.classifyShell(cmd)
            if (d.blocked) {
                append("חסום: ${d.reason}\n")
                return
            }
            exec.execute {
                val r = Shell.run(cmd, 30)
                runOnUiThread { append(r.output + (if (r.code != 0) "[exit ${r.code}]\n" else "")) }
            }
        }
        run.setOnClickListener { go() }
        input.setOnEditorActionListener { _, actionId, event ->
            if (actionId == EditorInfo.IME_ACTION_GO || event?.keyCode == KeyEvent.KEYCODE_ENTER) { go(); true } else false
        }
    }

    private fun append(t: String) {
        out.append(t)
        scroll.post { scroll.fullScroll(View.FOCUS_DOWN) }
    }

    override fun onDestroy() {
        exec.shutdownNow()
        super.onDestroy()
    }
}
