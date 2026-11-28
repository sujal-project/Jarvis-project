package com.jarvismobile

import android.app.*
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.core.app.NotificationCompat
import okhttp3.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.IOException

/**
 * A foreground service that keeps listening for the wake word even when the
 * app is closed or the screen is off — this is what makes "always
 * listening" real, instead of only working while the app is open (which is
 * all the JS-level loop in VoicePipeline.ts can do on its own).
 *
 * Deliberately talks to the brain server directly over HTTP from Kotlin,
 * rather than routing through React Native's JS thread (which may not even
 * be running when the app is fully closed) — this is simpler and more
 * reliable than a Headless JS Task bridge for something this small.
 *
 * Honest limit worth knowing: some phone makers — Vivo included — are
 * aggressive about killing background services and background mic access to
 * save battery. If this stops listening after a while, go into your phone's
 * battery settings and turn off battery optimization for this app, and check
 * "auto-start" / "background activity" is allowed. That's a real Android
 * restriction some manufacturers add, not a bug in this code.
 */
class JarvisListenerService : Service(), RecognitionListener {

    private var recognizer: SpeechRecognizer? = null
    private val channelId = "jarvis_listener_channel"
    private val httpClient = OkHttpClient()
    private val reminderHandler = android.os.Handler(android.os.Looper.getMainLooper())
    private val reminderPollIntervalMs = 60_000L // 1 minute — reminders should never wait much longer than this
    // The assistant's name is changeable by voice and stored server-side.
    // This service keeps running with the app closed, so it can't receive
    // a live push — it asks the server for the current name at startup and
    // on every reminder poll instead (about once a minute). @Volatile
    // because the HTTP callback thread writes this and the speech
    // recognition callback reads it.
    @Volatile private var wakePhrases: List<String> = listOf("hey jarvis", "jarvis")

    // Same two values as mobile-app/src/App.tsx — keep them in sync, or move
    // both to a shared native config file once you're past the prototype stage.
    private val brainUrl = "http://your-ec2-public-dns:8000"
    private val brainSharedSecret = "must-match-cloud-server-value"

    override fun onCreate() {
        super.onCreate()
        startForegroundWithNotification()
        refreshWakePhrases()
        startListening()
        startReminderPolling()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_STICKY

    /**
     * Checks in with the server every minute for any reminders that came
     * due while nobody was actively connected — this is what makes a
     * reminder reliable even if the phone was asleep or the app fully
     * closed at the exact moment it was supposed to fire.
     */
    private fun startReminderPolling() {
        val poll = object : Runnable {
            override fun run() {
                checkDueReminders()
                refreshWakePhrases()
                reminderHandler.postDelayed(this, reminderPollIntervalMs)
            }
        }
        reminderHandler.postDelayed(poll, reminderPollIntervalMs)
    }

    private fun refreshWakePhrases() {
        val request = Request.Builder()
            .url("$brainUrl/identity")
            .authorized(this@JarvisListenerService, brainSharedSecret)
            .get()
            .build()
        httpClient.newCall(request).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {} // keep the name we already have
            override fun onResponse(call: Call, response: Response) {
                val bodyText = response.body?.string()
                response.close()
                if (bodyText == null) return
                try {
                    val phrases = JSONObject(bodyText).getJSONArray("wake_phrases")
                    val parsed = (0 until phrases.length()).map { phrases.getString(it) }
                    if (parsed.isNotEmpty()) wakePhrases = parsed
                } catch (e: Exception) { /* malformed reply — keep the current name */ }
            }
        })
    }

    private fun checkDueReminders() {
        val request = Request.Builder()
            .url("$brainUrl/reminders/due")
            .authorized(this@JarvisListenerService, brainSharedSecret)
            .get()
            .build()
        httpClient.newCall(request).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {} // just try again next minute
            override fun onResponse(call: Call, response: Response) {
                val bodyText = response.body?.string()
                response.close()
                if (bodyText == null) return
                try {
                    val json = JSONObject(bodyText)
                    val due = json.getJSONArray("reminders")
                    for (i in 0 until due.length()) {
                        val audioBase64 = due.getJSONObject(i).optString("audio_base64", "")
                        if (audioBase64.isNotEmpty()) playReplyAudio(audioBase64)
                    }
                } catch (e: Exception) { /* nothing to play, nothing to crash over */ }
            }
        })
    }

    private fun startForegroundWithNotification() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(channelId, "Jarvis Listener", NotificationManager.IMPORTANCE_LOW)
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
        val notification = NotificationCompat.Builder(this, channelId)
            .setContentTitle("Jarvis is listening")
            .setContentText("Say \"Hey Jarvis\" any time")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setOngoing(true)
            .build()
        startForeground(1, notification)
    }

    // True while the server is asking us to prove it is really you (the spoken three-word check),
    // so the always-on recognizer must stay quiet and leave the microphone free.
    @Volatile private var verifying = false
    private val SPEECH_RMS = 900.0   // louder than this counts as speech when deciding the command has ended; raise it if a noisy room never "ends"

    /** Starts listening: the offline wake-word engine (keeps the audio, so one-breath commands can be voice-checked)
     *  if the Vosk model is bundled in the app, otherwise the old Android SpeechRecognizer path (see startRecognizerFallback). */
    private fun startListening() {
        if (verifying || engineRunning) return
        val modelDir = ensureVoskModel()
        if (modelDir != null) startWakeEngine(modelDir) else startRecognizerFallback()
    }

    private fun startRecognizerFallback() {
        if (verifying) return
        recognizer = SpeechRecognizer.createSpeechRecognizer(this)
        recognizer?.setRecognitionListener(this)
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)
        }
        recognizer?.startListening(intent)
    }

    // ------------------------------------------------------------------------------------------------------------
    // Always-on wake word that KEEPS THE AUDIO.
    // Android's SpeechRecognizer owns the microphone and returns only text, so "Jarvis, is Rakuten hiring ..." said in
    // one breath could never be voice-checked. Here this service owns the microphone: Vosk (offline, free) listens for
    // the wake word only; a 1.5 s pre-roll keeps the start of the wake word; the whole clip (wake word + command) goes
    // to the server, which confirms the wake word, matches YOUR VOICE, transcribes it and runs it.
    // Needs the Vosk model bundled in assets/vosk-model (see BUILD_APK.md). Without it, the fallback above is used.
    // ------------------------------------------------------------------------------------------------------------
    // Lab mode (hands-free work / study session): the server says "lab mode is on for N more seconds" in every answer.
    // While that clock runs, any speech is captured and sent WITHOUT the wake word. The server still matches YOUR voice on
    // each utterance and silently ignores everyone else. Costs battery and data: everything said near the phone is uploaded
    // for the voice check until lab mode ends.
    @Volatile private var labUntilMs = 0L
    private fun labActive() = System.currentTimeMillis() < labUntilMs

    @Volatile private var engineRunning = false
    private var engineThread: Thread? = null
    private var voskChecked = false
    private var voskModelDir: String? = null
    private val FRAME_BYTES = 3200                  // 100 ms of 16 kHz 16-bit mono
    private val PRE_ROLL_FRAMES = 15                // the last 1.5 s are kept so the whole wake word is in the clip
    private val MIN_COMMAND_SPEECH_MS = 900L        // less loud speech than this after the wake word = only the wake word was said

    private fun ensureVoskModel(): String? {
        if (voskChecked) return voskModelDir
        voskChecked = true
        try {
            val target = java.io.File(filesDir, "vosk-model")
            val marker = java.io.File(target, ".copied")
            if (!marker.exists()) {
                if (assets.list("vosk-model").isNullOrEmpty()) return null      // model not bundled: use the fallback
                copyAssetDir("vosk-model", target)
                marker.writeText("ok")
            }
            voskModelDir = target.absolutePath
        } catch (e: Exception) { voskModelDir = null }
        return voskModelDir
    }

    private fun copyAssetDir(assetPath: String, dest: java.io.File) {
        val children = assets.list(assetPath) ?: return
        if (children.isEmpty()) {
            dest.parentFile?.mkdirs()
            assets.open(assetPath).use { input -> dest.outputStream().use { out -> input.copyTo(out) } }
        } else {
            dest.mkdirs()
            for (c in children) copyAssetDir("$assetPath/$c", java.io.File(dest, c))
        }
    }

    private fun newAudioRecord(): android.media.AudioRecord? {
        return try {
            val rate = 16000
            val minBuf = android.media.AudioRecord.getMinBufferSize(rate, android.media.AudioFormat.CHANNEL_IN_MONO, android.media.AudioFormat.ENCODING_PCM_16BIT)
            val rec = android.media.AudioRecord(android.media.MediaRecorder.AudioSource.MIC, rate, android.media.AudioFormat.CHANNEL_IN_MONO,
                android.media.AudioFormat.ENCODING_PCM_16BIT, maxOf(minBuf, rate))
            if (rec.state == android.media.AudioRecord.STATE_INITIALIZED) rec else { rec.release(); null }
        } catch (e: Exception) { null }
    }

    private fun grammarJson(phrases: List<String>): String = org.json.JSONArray(phrases + listOf("[unk]")).toString()

    private fun heardWakeWord(json: String, phrases: List<String>): Boolean {
        val said = try {
            val o = JSONObject(json)
            (o.optString("partial", "") + " " + o.optString("text", "")).lowercase().trim()
        } catch (e: Exception) { "" }
        return said.isNotEmpty() && phrases.any { said.contains(it) }
    }

    private fun startWakeEngine(modelDir: String) {
        engineRunning = true
        engineThread = Thread { wakeEngineLoop(modelDir) }.also { it.isDaemon = true; it.start() }
    }

    private fun wakeEngineLoop(modelDir: String) {
        var model: org.vosk.Model? = null
        var audio: android.media.AudioRecord? = null
        var vosk: org.vosk.Recognizer? = null
        try {
            val loaded = org.vosk.Model(modelDir)
            model = loaded
            var grammarKey = ""
            var cooldownUntil = 0L
            var loudFrames = 0
            val ring = java.util.ArrayDeque<ByteArray>()
            val frame = ByteArray(FRAME_BYTES)
            while (engineRunning) {
                if (verifying) {
                    // The reply is being fetched / played, or a spoken check is running: give the microphone back
                    // (and don't hear Jarvis's own voice).
                    audio?.let { try { it.stop(); it.release() } catch (e: Exception) {} }
                    audio = null
                    ring.clear()
                    Thread.sleep(150)
                    continue
                }
                if (audio == null) {
                    val fresh = newAudioRecord()
                    if (fresh == null) { Thread.sleep(1000); continue }
                    fresh.startRecording()
                    audio = fresh
                }
                val mic = audio ?: continue
                val phrases = wakePhrases
                val key = phrases.joinToString("|")
                if (vosk == null || key != grammarKey) {       // the wake name can be changed by voice
                    vosk?.close()
                    vosk = org.vosk.Recognizer(loaded, 16000f, grammarJson(phrases))
                    grammarKey = key
                }
                val engine = vosk ?: continue
                val n = mic.read(frame, 0, frame.size)
                if (n <= 0) { Thread.sleep(50); continue }
                ring.addLast(frame.copyOf(n))
                while (ring.size > PRE_ROLL_FRAMES) ring.removeFirst()
                val json = if (engine.acceptWaveForm(frame, n)) engine.result else engine.partialResult
                val nowMs = System.currentTimeMillis()
                if (nowMs > cooldownUntil && heardWakeWord(json, phrases)) {
                    loudFrames = 0
                    val clip = captureCommandAfterWake(mic, ring.toList())
                    engine.reset()
                    ring.clear()
                    cooldownUntil = System.currentTimeMillis() + 2000
                    if (clip != null) {
                        verifying = true     // the loop above releases the microphone while the server answers and the reply plays
                        sendCommandToServer("", clip, wakeInAudio = true)
                    }
                } else if (nowMs > cooldownUntil && labActive() && rmsLevel(frame, n) > SPEECH_RMS) {
                    // Lab mode: someone is talking and no wake word is needed. Two loud frames in a row (~0.2 s) = speech, not a click.
                    if (++loudFrames >= 2) {
                        loudFrames = 0
                        val clip = captureUtterance(mic, ring.toList())
                        engine.reset()
                        ring.clear()
                        cooldownUntil = System.currentTimeMillis() + 1000
                        if (clip != null) {
                            verifying = true
                            sendCommandToServer("", clip, wakeFree = true)
                        }
                    }
                } else {
                    loudFrames = 0
                }
            }
        } catch (e: Throwable) {
            // Model would not load (corrupt / wrong folder): fall back to the old recognizer so Jarvis still listens.
            voskModelDir = null
            android.os.Handler(android.os.Looper.getMainLooper()).post { engineRunning = false; startRecognizerFallback() }
        } finally {
            audio?.let { try { it.stop(); it.release() } catch (e: Exception) {} }
            try { vosk?.close() } catch (e: Exception) {}
            try { model?.close() } catch (e: Exception) {}
            engineRunning = false
        }
    }

    /**
     * Lab mode: speech started without the wake word. Record the whole sentence (until ~1 s of silence, 15 s at most) and
     * return it as base64 WAV, or null if it was too short to be a sentence. The server decides if it is YOU and what it says.
     */
    private fun captureUtterance(audio: android.media.AudioRecord, preRoll: List<ByteArray>): String? {
        val pcm = java.io.ByteArrayOutputStream()
        for (c in preRoll) pcm.write(c)
        val frame = ByteArray(FRAME_BYTES)
        val start = System.currentTimeMillis()
        var lastVoice = start
        var speechMs = 0L
        while (engineRunning) {
            val n = audio.read(frame, 0, frame.size)
            if (n <= 0) break
            pcm.write(frame, 0, n)
            val now = System.currentTimeMillis()
            if (rmsLevel(frame, n) > SPEECH_RMS) { lastVoice = now; speechMs += 100 }
            if (now - lastVoice > 1000) break          // finished the sentence
            if (now - start > 15000) break             // hard limit
        }
        if (speechMs < 500) return null
        return android.util.Base64.encodeToString(pcmToWav(pcm.toByteArray(), 16000), android.util.Base64.NO_WRAP)
    }

    /**
     * The wake word was just heard. Keep recording until the command is finished (about 1.3 s of silence after at
     * least ~0.9 s of speech). If only the wake word was said ("Jarvis ..." then quiet), beep and wait up to 7 s for the
     * command. Returns the whole clip (pre-roll + wake word + command) as base64 WAV, or null if nothing followed.
     */
    private fun captureCommandAfterWake(audio: android.media.AudioRecord, preRoll: List<ByteArray>): String? {
        val pcm = java.io.ByteArrayOutputStream()
        for (c in preRoll) pcm.write(c)
        val frame = ByteArray(FRAME_BYTES)
        val start = System.currentTimeMillis()
        var lastVoice = start
        var speechMs = 0L
        var beeped = false
        while (engineRunning) {
            val n = audio.read(frame, 0, frame.size)
            if (n <= 0) break
            pcm.write(frame, 0, n)
            val now = System.currentTimeMillis()
            if (rmsLevel(frame, n) > SPEECH_RMS) { lastVoice = now; speechMs += 100 }
            val silent = now - lastVoice
            if (speechMs >= MIN_COMMAND_SPEECH_MS && silent > 1300) break          // the command is finished
            if (speechMs < MIN_COMMAND_SPEECH_MS && silent > 1000 && !beeped) {     // only the wake word: ask for the command
                beeped = true
                try {
                    android.media.ToneGenerator(android.media.AudioManager.STREAM_NOTIFICATION, 80)
                        .startTone(android.media.ToneGenerator.TONE_PROP_BEEP, 150)
                    Thread.sleep(300)
                    repeat(4) { audio.read(frame, 0, frame.size) }      // throw away the beep so it is not counted or sent
                } catch (e: Exception) { /* no beep is fine */ }
                lastVoice = System.currentTimeMillis()
            }
            if (beeped && speechMs < MIN_COMMAND_SPEECH_MS && now - start > 8000) return null   // nobody said anything
            if (now - start > 15000) break                                           // hard limit
        }
        if (speechMs < MIN_COMMAND_SPEECH_MS) return null
        return android.util.Base64.encodeToString(pcmToWav(pcm.toByteArray(), 16000), android.util.Base64.NO_WRAP)
    }

    override fun onResults(results: Bundle) {
        val matches = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
        val transcript = matches?.firstOrNull()?.lowercase()?.trim() ?: ""
        val matchedWake = wakePhrases.firstOrNull { transcript.startsWith(it) }
        if (matchedWake != null) {
            val commandText = transcript.removePrefix(matchedWake).trim()
            if (commandText.isEmpty()) {
                // Just "Hey Jarvis": beep, then record the command ourselves so the server can match YOUR VOICE on it.
                // (The recognizer must stop first — it and a raw recorder cannot share the microphone.)
                verifying = true
                recognizer?.cancel()
                recordCommandAndSend()
                return
            }
            // Said in one breath ("Hey Jarvis open Chrome"): the recognizer used up the audio, so there is nothing to
            // voice-check. The server refuses text-only requests and speaks how to do it (wake word, beep, command).
            sendCommandToServer(commandText)
        }
        startListening() // loop forever
    }

    private fun sendCommandToServer(text: String, voiceSampleWav: String? = null, wakeInAudio: Boolean = false, wakeFree: Boolean = false) {
        val json = JSONObject().apply {
            put("text", text)
            put("source", "phone_background")
            if (voiceSampleWav != null) put("audio_base64", voiceSampleWav)   // the recorded command (or the answer to the spoken check)
            if (wakeFree) put("wake_free", true)                               // lab mode: said without the wake word
            if (wakeInAudio) put("wake_in_audio", true)                        // the clip starts with the wake word: the server confirms it first
        }
        val body = json.toString().toRequestBody("application/json".toMediaType())
        val request = Request.Builder()
            .url("$brainUrl/command")
            .authorized(this@JarvisListenerService, brainSharedSecret)
            .post(body)
            .build()
        httpClient.newCall(request).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                if (voiceSampleWav != null) finishVerifying()   // never leave the listener stuck waiting
                // Silent — this runs in the background with no UI to show an error in.
                // Check the notification is still showing; if it disappeared, Android
                // likely killed the service (see the battery-optimization note above).
            }
            override fun onResponse(call: Call, response: Response) {
                val bodyText = response.body?.string()
                response.close()
                if (bodyText == null) { if (voiceSampleWav != null) finishVerifying(); return }
                try {
                    val json = JSONObject(bodyText)
                    val audioBase64 = json.optString("audio_base64", "")
                    labUntilMs = if (json.optBoolean("lab_mode_active", false)) System.currentTimeMillis() + json.optInt("lab_mode_expires_in", 0) * 1000L else 0L
                    if (json.optBoolean("await_voice", false)) {
                        // "Voice check, sir — please say: amber, falcon, bridge." Say it, then record the answer.
                        val words = json.optJSONArray("challenge_words")
                        val spoken = (0 until (words?.length() ?: 0)).joinToString(" ") { words!!.getString(it) }
                        verifying = true
                        recognizer?.cancel()
                        val afterReply = { recordAndSendVoiceCheck(spoken) }
                        if (audioBase64.isNotEmpty()) playReplyAudio(audioBase64, afterReply) else afterReply()
                    } else {
                        if (audioBase64.isNotEmpty()) playReplyAudio(audioBase64) { if (voiceSampleWav != null) finishVerifying() }
                        else if (voiceSampleWav != null) finishVerifying()   // nothing to say (e.g. a false wake-word trigger was ignored): resume listening
                    }
                } catch (e: Exception) {
                    if (voiceSampleWav != null) finishVerifying()
                    // Malformed response — nothing to play, nothing to crash over.
                }
            }
        })
    }

    /**
     * Plays the spoken reply straight from this background service — same
     * WAV-over-base64 format every other client (web, laptop) gets back
     * from /command, decoded here with plain android.media.MediaPlayer so
     * this doesn't need react-native-sound or any JS bridge at all.
     */
    private fun playReplyAudio(audioBase64: String, onDone: (() -> Unit)? = null) {
        try {
            val audioBytes = android.util.Base64.decode(audioBase64, android.util.Base64.DEFAULT)
            val tempFile = java.io.File.createTempFile("jarvis_reply", ".wav", cacheDir)
            tempFile.writeBytes(audioBytes)
            val player = android.media.MediaPlayer()
            player.setDataSource(tempFile.absolutePath)
            player.setOnCompletionListener {
                it.release()
                tempFile.delete()
                onDone?.invoke()
            }
            player.prepare()
            player.start()
        } catch (e: Exception) {
            // Playback failure shouldn't crash a background service — the
            // command still reached the server and ran either way.
            onDone?.invoke()
        }
    }

    override fun onError(error: Int) { startListening() } // just keep going
    override fun onReadyForSpeech(params: Bundle?) {}
    override fun onBeginningOfSpeech() {}
    override fun onRmsChanged(rmsdB: Float) {}
    override fun onBufferReceived(buffer: ByteArray?) {}
    override fun onEndOfSpeech() {}
    override fun onPartialResults(partialResults: Bundle?) {}
    override fun onEvent(eventType: Int, params: Bundle?) {}

    private fun finishVerifying() {
        verifying = false
        android.os.Handler(android.os.Looper.getMainLooper()).post { startListening() }
    }

    /** Records about 4.5 s of the user's voice (the spoken check), sends it as a WAV, then resumes listening. */
    private fun recordAndSendVoiceCheck(expectedWords: String) {
        Thread {
            var wavBase64: String? = null
            try {
                val rate = 16000
                val minBuf = android.media.AudioRecord.getMinBufferSize(rate, android.media.AudioFormat.CHANNEL_IN_MONO, android.media.AudioFormat.ENCODING_PCM_16BIT)
                val rec = android.media.AudioRecord(android.media.MediaRecorder.AudioSource.MIC, rate, android.media.AudioFormat.CHANNEL_IN_MONO,
                    android.media.AudioFormat.ENCODING_PCM_16BIT, maxOf(minBuf, rate))
                val pcm = java.io.ByteArrayOutputStream()
                val buf = ByteArray(4096)
                rec.startRecording()
                val end = System.currentTimeMillis() + 4500
                while (System.currentTimeMillis() < end) {
                    val n = rec.read(buf, 0, buf.size)
                    if (n > 0) pcm.write(buf, 0, n)
                }
                rec.stop(); rec.release()
                wavBase64 = android.util.Base64.encodeToString(pcmToWav(pcm.toByteArray(), rate), android.util.Base64.NO_WRAP)
            } catch (e: Exception) { /* mic busy or denied — fall through and resume listening */ }
            if (wavBase64 != null) sendCommandToServer(expectedWords, wavBase64) else finishVerifying()
        }.start()
    }

    /**
     * After "Hey Jarvis": play a short beep, then record the spoken command (stops after ~1.2 s of silence, or 9 s at
     * most, or 5 s if nothing is said) and send ONLY the recording. The server matches your voice on it, transcribes
     * it itself, and runs it — random words are asked only for risky commands.
     */
    private fun recordCommandAndSend() {
        Thread {
            var wavBase64: String? = null
            try {
                try {
                    android.media.ToneGenerator(android.media.AudioManager.STREAM_NOTIFICATION, 80)
                        .startTone(android.media.ToneGenerator.TONE_PROP_BEEP, 150)
                    Thread.sleep(250)   // let the beep finish so it is not recorded
                } catch (e: Exception) { /* no beep is fine */ }
                val rate = 16000
                val minBuf = android.media.AudioRecord.getMinBufferSize(rate, android.media.AudioFormat.CHANNEL_IN_MONO, android.media.AudioFormat.ENCODING_PCM_16BIT)
                val rec = android.media.AudioRecord(android.media.MediaRecorder.AudioSource.MIC, rate, android.media.AudioFormat.CHANNEL_IN_MONO,
                    android.media.AudioFormat.ENCODING_PCM_16BIT, maxOf(minBuf, rate))
                val pcm = java.io.ByteArrayOutputStream()
                val buf = ByteArray(4096)
                rec.startRecording()
                val start = System.currentTimeMillis()
                var lastVoice = start
                var heardSpeech = false
                while (true) {
                    val n = rec.read(buf, 0, buf.size)
                    if (n <= 0) break
                    pcm.write(buf, 0, n)
                    val now = System.currentTimeMillis()
                    if (rmsLevel(buf, n) > SPEECH_RMS) { heardSpeech = true; lastVoice = now }
                    if (heardSpeech && now - lastVoice > 1200) break          // finished speaking
                    if (!heardSpeech && now - start > 5000) break             // nothing said
                    if (now - start > 9000) break                             // hard limit
                }
                rec.stop(); rec.release()
                if (heardSpeech) wavBase64 = android.util.Base64.encodeToString(pcmToWav(pcm.toByteArray(), rate), android.util.Base64.NO_WRAP)
            } catch (e: Exception) { /* mic busy or denied — fall through and resume listening */ }
            if (wavBase64 != null) sendCommandToServer("", wavBase64) else finishVerifying()
        }.start()
    }

    /** Loudness of a 16-bit mono PCM chunk (0..32767). */
    private fun rmsLevel(buf: ByteArray, n: Int): Double {
        var sum = 0.0
        var count = 0
        var i = 0
        while (i + 1 < n) {
            val v = ((buf[i + 1].toInt() shl 8) or (buf[i].toInt() and 0xFF)).toShort().toInt()
            sum += v.toDouble() * v.toDouble()
            count++
            i += 2
        }
        return if (count == 0) 0.0 else Math.sqrt(sum / count)
    }

    private fun pcmToWav(pcm: ByteArray, rate: Int): ByteArray {
        val total = pcm.size + 36
        val h = java.nio.ByteBuffer.allocate(44).order(java.nio.ByteOrder.LITTLE_ENDIAN)
        h.put("RIFF".toByteArray()); h.putInt(total); h.put("WAVE".toByteArray()); h.put("fmt ".toByteArray())
        h.putInt(16); h.putShort(1); h.putShort(1); h.putInt(rate); h.putInt(rate * 2); h.putShort(2); h.putShort(16)
        h.put("data".toByteArray()); h.putInt(pcm.size)
        return h.array() + pcm
    }

    override fun onDestroy() {
        engineRunning = false
        recognizer?.destroy()
        reminderHandler.removeCallbacksAndMessages(null)
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
