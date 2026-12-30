package com.pocketmcp.tools

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaPlayer
import android.media.MediaRecorder
import android.os.SystemClock
import androidx.core.content.ContextCompat
import com.pocketmcp.bubble.NijiBridge
import com.pocketmcp.server.McpToolCallResult
import com.pocketmcp.server.McpToolHandler
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import java.io.File
import java.io.FileOutputStream
import kotlin.math.sqrt

/**
 * 通话语音桥（实验性，受前端工具授权 voice_call 组控制）。
 *
 * 微信等语音通话没有开放下行音频给普通 App；这里走“扬声器声学回环”：
 *  - speaker_on：把音频切到通话/扬声器并拉高音量；
 *  - listen：用手机麦克风录一段 16k WAV → 调 PC bridge /v1/stt（SenseVoice）转文字；
 *  - speak：调 PC bridge /v1/tts（当前克隆声线）下载 WAV → MediaPlayer 外放，等播完返回；
 *  - status：查看麦克风权限/音频模式/扬声器状态。
 * 注意：录音可能需要用户明确授权且对方知情；微信 AEC 可能抑制外放声，效果需实机验证。
 */
class CallAudioTool : McpToolHandler {
    override val name = "call_audio"
    override val description =
        "实验性通话语音桥（需前端工具授权 voice_call）：扬声器开关、麦克风录音→PC STT、PC TTS→扬声器外放。"
    override val inputSchema: JsonObject = buildJsonObject {
        put("type", "object")
        putJsonObject("properties") {
            putJsonObject("action") {
                put("type", "string")
                put("description", "status | speaker_on | speaker_off | listen | speak")
            }
            putJsonObject("duration_seconds") {
                put("type", "integer")
                put("description", "listen 录音秒数，2-20（默认 6）")
            }
            putJsonObject("text") {
                put("type", "string")
                put("description", "speak 要朗读的文本（≤600 字，经 PC TTS 当前声线合成后外放）")
            }
        }
        put("required", kotlinx.serialization.json.buildJsonArray { add(kotlinx.serialization.json.JsonPrimitive("action")) })
    }

    override suspend fun execute(args: JsonObject?, context: Context): McpToolCallResult {
        val action = (argString(args, "action") ?: "status").trim().lowercase()
        val appContext = context.applicationContext
        return when (action) {
            "status" -> resultJson(statusPayload(appContext))
            "speaker_on" -> resultJson(setSpeaker(appContext, true))
            "speaker_off" -> resultJson(setSpeaker(appContext, false))
            "listen" -> listen(appContext, (argInt(args, "duration_seconds") ?: 6).coerceIn(2, 20))
            "speak" -> speak(appContext, argString(args, "text")?.trim().orEmpty())
            else -> resultError("Invalid action '$action'. Use status/speaker_on/speaker_off/listen/speak.")
        }
    }

    private fun audioManager(context: Context): AudioManager =
        context.getSystemService(Context.AUDIO_SERVICE) as AudioManager

    private fun statusPayload(context: Context): JsonObject {
        val am = audioManager(context)
        val mic = ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
        @Suppress("DEPRECATION")
        val speaker = runCatching { am.isSpeakerphoneOn }.getOrDefault(false)
        return buildJsonObject {
            put("action", "call_audio_status")
            put("mic_permission", mic)
            put("audio_mode", am.mode)
            put("speakerphone_on", speaker)
            put("voice_call_volume", runCatching { am.getStreamVolume(AudioManager.STREAM_VOICE_CALL) }.getOrDefault(-1))
            put("music_volume", runCatching { am.getStreamVolume(AudioManager.STREAM_MUSIC) }.getOrDefault(-1))
        }
    }

    private fun setSpeaker(context: Context, on: Boolean): JsonObject {
        val am = audioManager(context)
        val ok = runCatching {
            if (on) {
                am.mode = AudioManager.MODE_IN_COMMUNICATION
                @Suppress("DEPRECATION")
                am.isSpeakerphoneOn = true
                val maxVc = am.getStreamMaxVolume(AudioManager.STREAM_VOICE_CALL)
                val maxMedia = am.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
                runCatching { am.setStreamVolume(AudioManager.STREAM_VOICE_CALL, maxVc, 0) }
                runCatching { am.setStreamVolume(AudioManager.STREAM_MUSIC, maxMedia, 0) }
            } else {
                @Suppress("DEPRECATION")
                am.isSpeakerphoneOn = false
                am.mode = AudioManager.MODE_NORMAL
            }
            true
        }.getOrDefault(false)
        val payload = statusPayload(context)
        return buildJsonObject {
            put("action", if (on) "speaker_on" else "speaker_off")
            put("ok", ok)
            put("mic_permission", payload["mic_permission"].toString().trim('"'))
            put("audio_mode", payload["audio_mode"].toString().trim('"'))
            put("speakerphone_on", payload["speakerphone_on"].toString().trim('"'))
        }
    }

    private suspend fun listen(context: Context, durationSeconds: Int): McpToolCallResult {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            return resultError("RECORD_AUDIO permission is not granted. Enable microphone permission for Niji Phone.")
        }
        val file = File(context.cacheDir, "call_listen_${System.currentTimeMillis()}.wav")
        val rec = withContext(Dispatchers.IO) { recordWav(file, durationSeconds * 1000) }
        if (rec.error != null) {
            file.delete()
            return resultError(rec.error)
        }
        val (text, sttErr) = withContext(Dispatchers.IO) { NijiBridge.transcribeSync(context, file) }
        file.delete()
        if (text.isNullOrBlank()) {
            return resultError(sttErr ?: "PC STT 未识别到语音（可能是静音/回声/麦克风被占用）")
        }
        return resultJson(buildJsonObject {
            put("action", "listen")
            put("ok", true)
            put("text", text)
            put("duration_seconds", durationSeconds)
            put("duration_ms", rec.durationMs)
            put("rms", rec.rms)
            put("audio_source", rec.sourceName)
        })
    }

    private suspend fun speak(context: Context, text: String): McpToolCallResult {
        if (text.isBlank()) return resultError("speak 需要 text")
        val clean = text.take(600)
        val file = File(context.cacheDir, "call_speak_${System.currentTimeMillis()}.wav")
        val ms = withContext(Dispatchers.IO) {
            NijiBridge.fetchTtsAudio(context, clean, "", file)
        }
        if (ms == null || !file.exists() || file.length() <= 44) {
            file.delete()
            return resultError("PC TTS 合成/下载失败（检查 bridge 连接与声线服务）")
        }
        val played = withContext(Dispatchers.IO) { playFile(file) }
        file.delete()
        if (!played) return resultError("TTS 播放失败")
        return resultJson(buildJsonObject {
            put("action", "speak")
            put("ok", true)
            put("chars", clean.length)
            put("tts_fetch_ms", ms)
        })
    }

    private data class RecResult(val error: String? = null, val durationMs: Long = 0, val rms: Double = 0.0,
                                 val sourceName: String = "")

    private fun recordWav(file: File, durationMs: Int): RecResult {
        val sampleRate = 16_000
        val channel = AudioFormat.CHANNEL_IN_MONO
        val encoding = AudioFormat.ENCODING_PCM_16BIT
        val minBuf = AudioRecord.getMinBufferSize(sampleRate, channel, encoding)
        if (minBuf <= 0) return RecResult(error = "AudioRecord 不支持 16k mono PCM16")
        val sources = listOf(
            MediaRecorder.AudioSource.VOICE_RECOGNITION to "VOICE_RECOGNITION",
            MediaRecorder.AudioSource.MIC to "MIC",
        )
        var record: AudioRecord? = null
        var sourceName = ""
        for ((src, name) in sources) {
            val r = runCatching {
                AudioRecord(src, sampleRate, channel, encoding, maxOf(minBuf * 2, 4096))
            }.getOrNull() ?: continue
            if (r.state == AudioRecord.STATE_INITIALIZED) {
                record = r
                sourceName = name
                break
            }
            runCatching { r.release() }
        }
        val rec = record ?: return RecResult(error = "无法初始化 AudioRecord（麦克风可能被微信通话占用）")
        val pcm = File(file.parentFile, file.name + ".pcm")
        val buf = ShortArray(maxOf(minBuf, 1600))
        var sumSq = 0.0
        var samples = 0L
        val started = SystemClock.elapsedRealtime()
        try {
            rec.startRecording()
            FileOutputStream(pcm).use { out ->
                while (SystemClock.elapsedRealtime() - started < durationMs) {
                    val n = rec.read(buf, 0, buf.size)
                    if (n <= 0) continue
                    val bytes = ByteArray(n * 2)
                    for (i in 0 until n) {
                        val s = buf[i]
                        sumSq += s.toDouble() * s.toDouble()
                        samples++
                        bytes[i * 2] = (s.toInt() and 0xff).toByte()
                        bytes[i * 2 + 1] = ((s.toInt() shr 8) and 0xff).toByte()
                    }
                    out.write(bytes)
                }
            }
        } catch (e: Exception) {
            pcm.delete()
            runCatching { rec.stop() }
            runCatching { rec.release() }
            return RecResult(error = "录音失败：${e.message ?: e.javaClass.simpleName}")
        } finally {
            runCatching { rec.stop() }
            runCatching { rec.release() }
        }
        val pcmData = pcm.readBytes()
        pcm.delete()
        if (pcmData.isEmpty()) return RecResult(error = "录音为空")
        writeWav(file, pcmData, sampleRate, 1, 16)
        val rms = if (samples > 0) sqrt(sumSq / samples) / 32768.0 else 0.0
        return RecResult(durationMs = durationMs.toLong(), rms = (rms * 10000).toInt() / 10000.0, sourceName = sourceName)
    }

    private fun writeWav(file: File, pcm: ByteArray, sampleRate: Int, channels: Int, bits: Int) {
        val byteRate = sampleRate * channels * bits / 8
        val blockAlign = channels * bits / 8
        val header = ByteArray(44)
        fun putStr(off: Int, s: String) { for (i in s.indices) header[off + i] = s[i].code.toByte() }
        fun putIntLE(off: Int, v: Int) {
            header[off] = (v and 0xff).toByte()
            header[off + 1] = ((v shr 8) and 0xff).toByte()
            header[off + 2] = ((v shr 16) and 0xff).toByte()
            header[off + 3] = ((v shr 24) and 0xff).toByte()
        }
        fun putShortLE(off: Int, v: Int) {
            header[off] = (v and 0xff).toByte()
            header[off + 1] = ((v shr 8) and 0xff).toByte()
        }
        putStr(0, "RIFF"); putIntLE(4, 36 + pcm.size); putStr(8, "WAVE")
        putStr(12, "fmt "); putIntLE(16, 16); putShortLE(20, 1); putShortLE(22, channels)
        putIntLE(24, sampleRate); putIntLE(28, byteRate); putShortLE(32, blockAlign); putShortLE(34, bits)
        putStr(36, "data"); putIntLE(40, pcm.size)
        FileOutputStream(file).use { it.write(header); it.write(pcm) }
    }

    private suspend fun playFile(file: File): Boolean {
        val mp = runCatching { MediaPlayer() }.getOrNull() ?: return false
        return try {
            mp.setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build()
            )
            mp.setDataSource(file.absolutePath)
            mp.prepare()
            val done = CompletableDeferred<Boolean>()
            mp.setOnCompletionListener { done.complete(true) }
            mp.setOnErrorListener { _, _, _ -> done.complete(false); true }
            mp.start()
            val ok = withTimeoutOrNull(90_000L) { done.await() } ?: false
            runCatching { mp.stop() }
            runCatching { mp.release() }
            ok
        } catch (e: Exception) {
            runCatching { mp.release() }
            false
        }
    }
}
