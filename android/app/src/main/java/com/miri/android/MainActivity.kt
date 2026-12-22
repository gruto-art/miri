package com.miri.android

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.text.InputType
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.Switch
import android.widget.TextView
import android.widget.AdapterView
import android.widget.Toast
import rikka.shizuku.Shizuku

class MainActivity : Activity() {
    private lateinit var prefs: Prefs
    private lateinit var checklist: LinearLayout
    private lateinit var logView: TextView
    private lateinit var statusView: TextView
    private lateinit var logScroll: ScrollView
    private var dialog: AlertDialog? = null

    private val logListener: () -> Unit = { refreshLog() }
    private val statusListener: (String) -> Unit = { s -> statusView.text = s }
    private val shizukuListener = Shizuku.OnRequestPermissionResultListener { _, _ -> runOnUiThread { refreshChecklist() } }

    /** When the app is open, the confirm question is shown here as a dialog. */
    private val confirmUi = Confirmer.Ui { question, answer ->
        var done = false
        dialog?.dismiss()
        dialog = AlertDialog.Builder(this)
            .setTitle("מירי מבקשת אישור")
            .setMessage(question)
            .setPositiveButton("כן, לבצע") { _, _ -> if (!done) { done = true; answer(true) } }
            .setNegativeButton("לא") { _, _ -> if (!done) { done = true; answer(false) } }
            .setOnCancelListener { if (!done) { done = true; answer(false) } }
            .show()
    }

    private fun dp(v: Int) = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).toInt()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        window.decorView.layoutDirection = View.LAYOUT_DIRECTION_RTL

        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(12), dp(16), dp(16))
            layoutDirection = View.LAYOUT_DIRECTION_RTL
        }
        val scroll = ScrollView(this).apply { addView(col) }
        setContentView(scroll)

        col.addView(header("מירי — עוזרת קולית שמפעילה את הטלפון"))

        // ---- checklist
        col.addView(section("מה צריך כדי שמירי תעבוד"))
        checklist = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        col.addView(checklist)

        // ---- API key
        col.addView(section("מפתח Claude API"))
        val keyField = EditText(this).apply {
            hint = if (prefs.apiKey.isNotBlank()) "מפתח שמור ✓ (הדבק כדי להחליף)" else "sk-ant-…"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            textDirection = View.TEXT_DIRECTION_LTR
        }
        col.addView(keyField)
        col.addView(button("שמור מפתח") {
            val k = keyField.text.toString().trim()
            if (k.isEmpty()) toast("המפתח ריק") else {
                prefs.apiKey = k
                keyField.setText("")
                keyField.hint = "מפתח שמור ✓ (הדבק כדי להחליף)"
                toast("המפתח נשמר בהצפנה")
                refreshChecklist()
            }
        })

        // ---- model + voice
        col.addView(section("מודל"))
        val spinner = Spinner(this)
        spinner.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, Prefs.MODELS)
        spinner.setSelection(Prefs.MODELS.indexOf(prefs.model).coerceAtLeast(0))
        spinner.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(p: AdapterView<*>?, v: View?, pos: Int, id: Long) { prefs.model = Prefs.MODELS[pos] }
            override fun onNothingSelected(p: AdapterView<*>?) {}
        }
        col.addView(spinner)
        col.addView(Switch(this).apply {
            text = "תשובות קוליות (מירי מדברת)"
            isChecked = prefs.speak
            setOnCheckedChangeListener { _, c -> prefs.speak = c }
            setPadding(0, dp(8), 0, dp(8))
        })

        // ---- ask
        col.addView(section("בקשה"))
        val req = EditText(this).apply {
            hint = "למשל: תפתחי את וואטסאפ ותראי לי את ההודעה האחרונה"
            minLines = 2
        }
        col.addView(req)
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        row.addView(button("שלחי") {
            val t = req.text.toString()
            if (t.isNotBlank()) { Miri.start(this, t); req.setText("") }
        })
        row.addView(button("🎤 דברי") { listen(req) })
        row.addView(button("עצרי") { Miri.stop() })
        row.addView(button("טרמינל") { startActivity(Intent(this, TerminalActivity::class.java)) })
        col.addView(row)
        statusView = TextView(this).apply { setPadding(0, dp(6), 0, dp(6)); setTextColor(Color.parseColor("#7B3FE4")) }
        col.addView(statusView)

        // ---- log
        col.addView(section("יומן פעולות"))
        logView = TextView(this).apply {
            typeface = Typeface.MONOSPACE
            textSize = 12f
            setTextIsSelectable(true)
            setPadding(dp(8), dp(8), dp(8), dp(8))
            setBackgroundColor(Color.parseColor("#F3EEFC"))
        }
        logScroll = ScrollView(this).apply {
            addView(logView)
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(260))
        }
        col.addView(logScroll)
        col.addView(TextView(this).apply {
            text = "כשמירי מופעלת בנגישות, מופיע כפתור סגול צף מעל כל האפליקציות: הקשה = מקשיבה, לחיצה ארוכה = עצירה, גרירה = הזזה."
            textSize = 12f
            setTextColor(Color.GRAY)
            setPadding(0, dp(8), 0, 0)
        })

        try { Shizuku.addRequestPermissionResultListener(shizukuListener) } catch (_: Throwable) {}
    }

    override fun onResume() {
        super.onResume()
        refreshChecklist()
        refreshLog()
        MiriLog.listen(logListener)
        Miri.addStatusListener(statusListener)
        Confirmer.register(confirmUi)
    }

    override fun onPause() {
        super.onPause()
        MiriLog.unlisten(logListener)
        Miri.removeStatusListener(statusListener)
        Confirmer.unregister(confirmUi)
    }

    override fun onDestroy() {
        try { Shizuku.removeRequestPermissionResultListener(shizukuListener) } catch (_: Throwable) {}
        super.onDestroy()
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        refreshChecklist()
    }

    private fun listen(target: EditText) {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1); return
        }
        statusView.text = "מקשיבה…"
        Miri.voice(this).listen(object : Voice.Listener {
            override fun onPartial(text: String) { statusView.text = text }
            override fun onFinal(text: String) {
                statusView.text = text
                if (Answers.isStop(text)) { Miri.stop(); return }
                Miri.start(this@MainActivity, text)
            }
            override fun onError(message: String) { statusView.text = message }
        })
    }

    private fun a11yEnabled(): Boolean {
        if (MiriAccessibilityService.instance != null) return true
        val enabled = Settings.Secure.getString(contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES) ?: return false
        val me = ComponentName(this, MiriAccessibilityService::class.java).flattenToString()
        return enabled.split(':').any { it.equals(me, ignoreCase = true) }
    }

    private fun refreshChecklist() {
        checklist.removeAllViews()
        val a11y = a11yEnabled()
        checklist.addView(item(a11y, "שירות הנגישות של מירי", "הפעל") {
            AlertDialog.Builder(this)
                .setTitle("הפעלת נגישות")
                .setMessage("במסך שייפתח: אפליקציות מותקנות / Installed apps ← מירי ← הפעל.\n\nאם האפשרות אפורה (אנדרואיד 13+): פתח פרטי אפליקציה של מירי ← ⋮ למעלה ← \"אפשר הגדרות מוגבלות\", ואז חזור לכאן.")
                .setPositiveButton("להגדרות נגישות") { _, _ -> startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }
                .setNeutralButton("פרטי האפליקציה") { _, _ ->
                    startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
                }
                .show()
        })
        val mic = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        checklist.addView(item(mic, "הרשאת מיקרופון", "אשר") {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1)
        })
        checklist.addView(item(prefs.apiKey.isNotBlank(), "מפתח Claude API", "קבל מפתח") {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://console.anthropic.com/settings/keys")))
        })
        val shizukuRunning = Shell.shizukuInstalledAndRunning()
        val shizukuOk = Shell.shizukuGranted()
        val label = when {
            shizukuOk -> "Shizuku (כוחות טרמינל) — פעיל"
            shizukuRunning -> "Shizuku רץ — צריך לאשר למירי"
            else -> "Shizuku (רשות; לכוחות טרמינל)"
        }
        checklist.addView(item(shizukuOk, label, if (shizukuRunning) "אשר" else "מה זה?") {
            if (shizukuRunning) Shell.requestShizuku()
            else startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://shizuku.rikka.app/guide/setup/")))
        })
    }

    private fun refreshLog() {
        logView.text = MiriLog.text().ifEmpty { "(עוד אין פעולות)" }
        logScroll.post { logScroll.fullScroll(View.FOCUS_DOWN) }
    }

    // ------------------------------------------------------------ small view helpers

    private fun header(t: String) = TextView(this).apply {
        text = t; textSize = 20f; setTypeface(typeface, Typeface.BOLD)
        setTextColor(Color.parseColor("#7B3FE4")); setPadding(0, 0, 0, dp(8))
    }

    private fun section(t: String) = TextView(this).apply {
        text = t; textSize = 16f; setTypeface(typeface, Typeface.BOLD); setPadding(0, dp(14), 0, dp(4))
    }

    private fun button(t: String, onClick: () -> Unit) = Button(this).apply {
        text = t; isAllCaps = false; setOnClickListener { onClick() }
    }

    private fun item(ok: Boolean, label: String, action: String, onClick: () -> Unit): View {
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(2), 0, dp(2))
        }
        row.addView(TextView(this).apply {
            text = (if (ok) "✅  " else "⬜  ") + label
            textSize = 15f
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        if (!ok) row.addView(button(action, onClick))
        return row
    }

    private fun toast(t: String) = Toast.makeText(this, t, Toast.LENGTH_SHORT).show()
}
