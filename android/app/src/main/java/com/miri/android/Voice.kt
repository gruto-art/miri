package com.miri.android

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import java.util.Locale

/** Hebrew speech recognition (he-IL) and Hebrew text-to-speech. All calls on the main thread. */
class Voice(private val context: Context) {
    private val main = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var tts: TextToSpeech? = null
    private var ttsReady = false

    interface Listener {
        fun onPartial(text: String) {}
        fun onFinal(text: String)
        fun onError(message: String)
    }

    fun listen(listener: Listener) {
        main.post {
            if (!SpeechRecognizer.isRecognitionAvailable(context)) {
                listener.onError("אין זיהוי דיבור במכשיר")
                return@post
            }
            stopTts()
            recognizer?.destroy()
            val r = SpeechRecognizer.createSpeechRecognizer(context)
            recognizer = r
            r.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {}
                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(rmsdB: Float) {}
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onEndOfSpeech() {}
                override fun onEvent(eventType: Int, params: Bundle?) {}
                override fun onPartialResults(partialResults: Bundle?) {
                    val t = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
                    if (!t.isNullOrBlank()) listener.onPartial(t)
                }
                override fun onResults(results: Bundle?) {
                    val t = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
                    if (t.isNullOrBlank()) listener.onError("לא שמעתי") else listener.onFinal(t)
                }
                override fun onError(error: Int) {
                    listener.onError(errorText(error))
                }
            })
            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, "he-IL")
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, "he-IL")
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
                putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
                putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, context.packageName)
            }
            try {
                r.startListening(intent)
            } catch (e: Exception) {
                listener.onError("המיקרופון לא זמין: ${e.message}")
            }
        }
    }

    fun stopListening() {
        main.post { recognizer?.cancel() }
    }

    fun speak(text: String) {
        if (text.isBlank()) return
        main.post {
            val t = tts
            if (t == null) {
                tts = TextToSpeech(context) { status ->
                    if (status == TextToSpeech.SUCCESS) {
                        tts?.language = Locale.forLanguageTag("he-IL")
                        ttsReady = true
                        tts?.speak(text.take(400), TextToSpeech.QUEUE_FLUSH, null, "miri")
                    }
                }
            } else if (ttsReady) {
                t.speak(text.take(400), TextToSpeech.QUEUE_FLUSH, null, "miri")
            }
        }
    }

    fun stopTts() { try { tts?.stop() } catch (_: Exception) {} }

    fun destroy() {
        main.post {
            recognizer?.destroy(); recognizer = null
            tts?.shutdown(); tts = null; ttsReady = false
        }
    }

    private fun errorText(code: Int): String = when (code) {
        SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "לא שמעתי"
        SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "אין הרשאת מיקרופון"
        SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> "בעיית רשת בזיהוי דיבור"
        SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> "זיהוי הדיבור עסוק"
        SpeechRecognizer.ERROR_AUDIO -> "בעיית מיקרופון"
        else -> "שגיאת זיהוי דיבור ($code)"
    }
}
