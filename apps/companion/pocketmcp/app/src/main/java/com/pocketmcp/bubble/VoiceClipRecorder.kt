package com.pocketmcp.bubble

import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.sqrt

/**
 * Hold-to-talk recorder in the same shape as paradise-agent's VoiceInput:
 * AudioRecord @ 16 kHz mono PCM16, RMS callbacks for the UI, and a WAV file
 * on stop so the recorder is not tied to a streaming recognizer.
 *
 * Also supports [snapshotWav] for "realtime" transcription: while capture is
 * running the accumulated PCM is wrapped as a WAV snapshot so the caller can
 * periodically re-transcribe the growing utterance via PC SenseVoice.
 */
class VoiceClipRecorder(private val cacheDir: File) {

    fun interface LevelListener {
        fun onLevel(rms: Float)
    }

    @Volatile
    private var running = false
    private var thread: Thread? = null
    @Volatile
    private var wavFile: File? = null
    @Volatile
    private var pcmFile: File? = null

    fun start(listener: LevelListener): Boolean {
        if (running) return false
        val sampleRate = SAMPLE_RATE
        val minBuffer = AudioRecord.getMinBufferSize(
            sampleRate,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        )
        if (minBuffer <= 0) return false
        val stamp = System.currentTimeMillis()
        val wav = File(cacheDir, "bubble_voice_$stamp.wav")
        val pcm = File(cacheDir, "bubble_voice_$stamp.pcm")
        wavFile = wav
        pcmFile = pcm
        running = true
        thread = Thread {
            var record: AudioRecord? = null
            try {
                record = AudioRecord(
                    MediaRecorder.AudioSource.MIC,
                    sampleRate,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    minBuffer * 2
                )
                if (record.state != AudioRecord.STATE_INITIALIZED) return@Thread
                val buffer = ShortArray(minBuffer)
                pcm.outputStream().use { out ->
                    record.startRecording()
                    while (running) {
                        val read = record.read(buffer, 0, buffer.size)
                        if (read <= 0) continue
                        var sum = 0L
                        val chunk = ByteBuffer.allocate(read * 2).order(ByteOrder.LITTLE_ENDIAN)
                        for (i in 0 until read) {
                            val sample = buffer[i]
                            sum += sample.toLong() * sample
                            chunk.putShort(sample)
                        }
                        out.write(chunk.array(), 0, read * 2)
                        listener.onLevel(
                            (sqrt(sum.toDouble() / read) / 32768.0).toFloat().coerceIn(0f, 1f)
                        )
                    }
                    runCatching { record.stop() }
                }
                pcmToWav(pcm, wav, sampleRate)
            } catch (_: Exception) {
                runCatching { wav.delete() }
            } finally {
                runCatching { record?.release() }
                runCatching { pcm.delete() }
            }
        }.apply {
            name = "VoiceClipRecorder"
            start()
        }
        return true
    }

    /**
     * Wraps the PCM captured so far into a WAV at [dest] without stopping
     * capture. Returns null when nothing has been captured yet. Call from a
     * background thread.
     */
    fun snapshotWav(dest: File): File? {
        if (!running) return wavFile?.takeIf { it.exists() }
        val pcm = pcmFile ?: return null
        val data = runCatching { pcm.readBytes() }.getOrNull() ?: return null
        val evenLen = data.size and 1.inv()
        if (evenLen <= 0) return null
        val bytes = if (evenLen == data.size) data else data.copyOf(evenLen)
        return runCatching {
            writeWav(bytes, dest, SAMPLE_RATE)
            dest.takeIf { it.exists() && it.length() > 44 }
        }.getOrNull()
    }

    /** Stops capture and returns the WAV once the writer thread has finished. */
    fun stop(): File? {
        if (!running) return null
        running = false
        thread?.let { runCatching { it.join(1_500) } }
        thread = null
        return wavFile?.takeIf { it.exists() && it.length() > MIN_WAV_BYTES }
    }

    private fun pcmToWav(pcmFile: File, wavFile: File, sampleRate: Int) {
        if (!pcmFile.exists()) return
        val pcmData = pcmFile.readBytes()
        if (pcmData.isEmpty()) return
        writeWav(pcmData, wavFile, sampleRate)
    }

    private fun writeWav(pcmData: ByteArray, wavFile: File, sampleRate: Int) {
        val channels = 1
        val bitsPerSample = 16
        val byteRate = sampleRate * channels * bitsPerSample / 8
        val blockAlign = channels * bitsPerSample / 8
        val header = ByteBuffer.allocate(44 + pcmData.size).order(ByteOrder.LITTLE_ENDIAN)
        header.put("RIFF".toByteArray())
        header.putInt(36 + pcmData.size)
        header.put("WAVE".toByteArray())
        header.put("fmt ".toByteArray())
        header.putInt(16)
        header.putShort(1)
        header.putShort(channels.toShort())
        header.putInt(sampleRate)
        header.putInt(byteRate)
        header.putShort(blockAlign.toShort())
        header.putShort(bitsPerSample.toShort())
        header.put("data".toByteArray())
        header.putInt(pcmData.size)
        header.put(pcmData)
        wavFile.writeBytes(header.array())
    }

    private companion object {
        const val SAMPLE_RATE = 16_000

        // ~0.25 s of audio; anything shorter is a stray tap.
        const val MIN_WAV_BYTES = 8_000L
    }
}
