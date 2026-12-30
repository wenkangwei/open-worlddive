package com.pocketmcp.bubble

import android.content.Context
import org.json.JSONObject
import org.vosk.Model
import org.vosk.Recognizer
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Offline transcription for the bubble's hold-to-talk WAV files, matching the
 * fallback paradise-agent uses. Expects a 16 kHz mono PCM16 WAV and a Vosk
 * model directory (`vosk-model-small-cn`) either in the app's files dir or in
 * external app storage.
 */
object VoskTranscriber {

    private const val MODEL_DIR = "vosk-model-small-cn"
    private const val SAMPLE_RATE = 16000f
    private const val CHUNK_SAMPLES = 8000

    @Volatile
    private var model: Model? = null

    fun isAvailable(context: Context): Boolean = resolveModelDir(context) != null

    /** Returns null when no model is installed, empty when nothing was heard. */
    fun transcribe(context: Context, wavFile: File): String? {
        val dir = resolveModelDir(context) ?: return null
        return runCatching {
            val loaded = model ?: Model(dir.absolutePath).also { model = it }
            val recognizer = Recognizer(loaded, SAMPLE_RATE)
            try {
                val bytes = wavFile.readBytes()
                if (bytes.size <= 44) return@runCatching ""
                val pcm = ByteBuffer.wrap(bytes, 44, bytes.size - 44)
                    .order(ByteOrder.LITTLE_ENDIAN)
                val shorts = ShortArray(pcm.remaining() / 2)
                pcm.asShortBuffer().get(shorts)
                var offset = 0
                while (offset < shorts.size) {
                    val len = minOf(CHUNK_SAMPLES, shorts.size - offset)
                    recognizer.acceptWaveForm(shorts.copyOfRange(offset, offset + len), len)
                    offset += len
                }
                val json = JSONObject(recognizer.finalResult)
                json.optString("text").replace(" ", "")
            } finally {
                runCatching { recognizer.close() }
            }
        }.getOrElse { "" }
    }

    private fun resolveModelDir(context: Context): File? {
        val candidates = listOfNotNull(
            File(context.filesDir, MODEL_DIR),
            context.getExternalFilesDir(null)?.let { File(it, MODEL_DIR) }
        )
        return candidates.firstOrNull { File(it, "am/final.mdl").exists() }
    }
}
