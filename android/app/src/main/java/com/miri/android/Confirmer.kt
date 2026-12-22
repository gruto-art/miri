package com.miri.android

import android.os.Handler
import android.os.Looper
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Asks the human yes/no before a risky action. The agent thread blocks here until the user answers
 * (buttons on the confirm card / dialog, or voice "כן"/"לא"). No answer in time = NO.
 */
object Confirmer {
    /** A UI that can show a yes/no card. Calls [answer] exactly once. */
    fun interface Ui {
        fun show(question: String, answer: (Boolean) -> Unit)
    }

    private val uis = mutableListOf<Ui>()
    private val main = Handler(Looper.getMainLooper())

    @Synchronized fun register(ui: Ui) { uis.remove(ui); uis.add(ui) }
    @Synchronized fun unregister(ui: Ui) { uis.remove(ui) }
    @Synchronized private fun current(): Ui? = uis.lastOrNull()

    /** Blocking; never call on the main thread. */
    fun ask(question: String, timeoutSec: Long = 45): Boolean {
        val ui = current() ?: run {
            MiriLog.add("אין מסך לאישור — הפעולה בוטלה: $question")
            return false
        }
        val latch = CountDownLatch(1)
        val done = AtomicBoolean(false)
        var result = false
        main.post {
            ui.show(question) { yes ->
                if (done.compareAndSet(false, true)) {
                    result = yes
                    latch.countDown()
                }
            }
        }
        val answered = latch.await(timeoutSec, TimeUnit.SECONDS)
        if (!answered) {
            done.set(true)
            MiriLog.add("לא התקבלה תשובה — בוטל")
            return false
        }
        MiriLog.add(if (result) "המשתמש אישר: $question" else "המשתמש סירב: $question")
        return result
    }
}
