package com.pocketmcp.service

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.util.Log

/**
 * Keeps an AudioRecord session open and discards every sample.
 *
 * Honor's PGManager freezes background apps while the screen is off, but it
 * leaves apps with an active microphone capture alone: audioserver holds a
 * PARTIAL_WAKE_LOCK 'AudioIn' attributed to the app for as long as the
 * recording runs. Measured on MagicOS 9: same app freezes within 20s with the
 * mic off, stays unfrozen for minutes with it on.
 */
class KeepAliveMic {

    private var record: AudioRecord? = null
    private var thread: Thread? = null

    @Volatile private var running = false

    @SuppressLint("MissingPermission")
    fun start(): Boolean {
        if (running) return true
        return try {
            val minBuffer = AudioRecord.getMinBufferSize(SAMPLE_RATE, CHANNEL, ENCODING)
            if (minBuffer <= 0) {
                Log.w(TAG, "Unsupported AudioRecord configuration: $minBuffer")
                return false
            }
            val bufferSize = maxOf(minBuffer * 2, 4096)
            val recorder = AudioRecord(
                MediaRecorder.AudioSource.MIC,
                SAMPLE_RATE,
                CHANNEL,
                ENCODING,
                bufferSize
            )
            if (recorder.state != AudioRecord.STATE_INITIALIZED) {
                Log.w(TAG, "AudioRecord failed to initialize")
                recorder.release()
                return false
            }
            recorder.startRecording()
            if (recorder.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
                Log.w(TAG, "AudioRecord did not enter recording state")
                recorder.release()
                return false
            }

            running = true
            val worker = Thread({
                val buffer = ByteArray(bufferSize)
                while (running) {
                    val read = recorder.read(buffer, 0, buffer.size)
                    if (read < 0) {
                        if (running) Log.w(TAG, "AudioRecord read failed: $read")
                        break
                    }
                }
            }, "PocketMCP-KeepAliveMic").apply { start() }

            record = recorder
            thread = worker
            Log.i(TAG, "Silent microphone keep-alive started")
            true
        } catch (e: Exception) {
            Log.e(TAG, "Failed to start microphone keep-alive", e)
            release()
            false
        }
    }

    fun stop() {
        running = false
        thread?.interrupt()
        thread = null
        release()
        Log.i(TAG, "Silent microphone keep-alive stopped")
    }

    private fun release() {
        runCatching { record?.stop() }
        runCatching { record?.release() }
        record = null
    }

    companion object {
        private const val TAG = "KeepAliveMic"
        private const val SAMPLE_RATE = 8000
        private const val CHANNEL = AudioFormat.CHANNEL_IN_MONO
        private const val ENCODING = AudioFormat.ENCODING_PCM_16BIT
    }
}
