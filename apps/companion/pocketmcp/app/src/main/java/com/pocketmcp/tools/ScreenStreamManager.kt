package com.pocketmcp.tools

import android.content.Context
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.Image
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import kotlin.math.max

/**
 * 连续截屏流（低帧率测试用）：复用一块 MediaProjection 虚拟屏，持续向
 * ImageReader 推帧，只保留“最新一帧”（不排队，旧帧直接丢）。
 *
 * - 帧缓冲：ImageReader maxImages=3（生产侧环形缓冲）+ 持有最新一张 Image，
 *   取帧时按需转成 Bitmap/JPEG，闲时零拷贝。
 * - 帧率由虚拟屏自身刷新/变化驱动，消费端（frame.jpg / mjpeg）按需取最新帧。
 */
object ScreenStreamManager {
    data class Frame(
        val bitmap: Bitmap,
        val frameId: Long,
        val capturedAtElapsedMs: Long,
        val ageMs: Long,
        val width: Int,
        val height: Int,
        val imageTimestampNs: Long,
        val capturedAtMs: Long,
    )

    data class JpegFrame(
        val bytes: ByteArray,
        val quality: Int,
        val scale: Double,
        val outWidth: Int,
        val outHeight: Int,
        val grabMs: Long,
        val encodeMs: Long,
        val frameId: Long,
        val ageMs: Long,
        val capturedAtMs: Long,
    )

    data class Stats(
        val running: Boolean,
        val width: Int,
        val height: Int,
        val totalFrames: Long,
        val fps: Double,
        val avgFps: Double,
        val latestFrameId: Long,
        val latestAgeMs: Long,
        val latestImageTimestampNs: Long,
        val uptimeMs: Long,
    )

    private val lock = Any()
    @Volatile
    private var running = false

    private var width = 0
    private var height = 0
    private var density = 0
    private var projection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var handlerThread: HandlerThread? = null

    private var latestImage: Image? = null
    private var latestFrameId = 0L
    private var latestAcquiredAtMs = 0L
    private var latestAcquiredAtWallMs = 0L
    private var latestImageTimestampNs = 0L
    private var cacheFrameId = -1L
    private var cacheBitmap: Bitmap? = null

    private var totalFrames = 0L
    private var startedAtMs = 0L
    private val recentTimestampsMs = LongArray(FPS_WINDOW_CAPACITY)
    private var recentWriteIndex = 0
    private var recentCount = 0

    fun isRunning(): Boolean = running

    fun start(context: Context): Stats? = synchronized(lock) {
        if (running) return statsLocked()
        val app = context.applicationContext
        val mp = ScreenCaptureManager.currentProjection(app) ?: return null
        val metrics = app.resources.displayMetrics
        val w = metrics.widthPixels
        val h = metrics.heightPixels
        val d = metrics.densityDpi
        if (w <= 0 || h <= 0) return null

        val reader = ImageReader.newInstance(w, h, PixelFormat.RGBA_8888, MAX_IMAGES)
        val thread = HandlerThread("niji-screen-stream").also { it.start() }
        val handler = Handler(thread.looper)
        reader.setOnImageAvailableListener({ r ->
            val img = runCatching { r.acquireLatestImage() }.getOrNull() ?: return@setOnImageAvailableListener
            synchronized(lock) {
                if (!running) {
                    runCatching { img.close() }
                    return@synchronized
                }
                val old = latestImage
                latestImage = img
                runCatching { old?.close() }
                latestFrameId += 1
                val now = SystemClock.elapsedRealtime()
                latestAcquiredAtMs = now
                latestAcquiredAtWallMs = System.currentTimeMillis()
                latestImageTimestampNs = img.timestamp
                totalFrames += 1
                recentTimestampsMs[recentWriteIndex] = now
                recentWriteIndex = (recentWriteIndex + 1) % FPS_WINDOW_CAPACITY
                if (recentCount < FPS_WINDOW_CAPACITY) recentCount += 1
            }
        }, handler)

        val vd = runCatching {
            mp.createVirtualDisplay(
                "niji-screen-stream",
                w, h, d,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                reader.surface, null, handler
            )
        }.getOrNull()
        if (vd == null) {
            runCatching { reader.close() }
            thread.quitSafely()
            return null
        }

        width = w
        height = h
        density = d
        projection = mp
        virtualDisplay = vd
        imageReader = reader
        handlerThread = thread
        latestImage = null
        cacheFrameId = -1L
        cacheBitmap = null
        latestFrameId = 0L
        latestAcquiredAtMs = 0L
        latestAcquiredAtWallMs = 0L
        latestImageTimestampNs = 0L
        totalFrames = 0L
        startedAtMs = SystemClock.elapsedRealtime()
        recentWriteIndex = 0
        recentCount = 0
        running = true
        statsLocked()
    }

    fun stop(): Boolean = synchronized(lock) {
        if (!running) return false
        running = false
        latestImage?.let { runCatching { it.close() } }
        latestImage = null
        runCatching { virtualDisplay?.release() }
        virtualDisplay = null
        runCatching { imageReader?.close() }
        imageReader = null
        handlerThread?.quitSafely()
        handlerThread = null
        projection = null
        // 不主动 recycle cacheBitmap：可能仍有在途 JPEG 编码在读它，交给 GC。
        cacheBitmap = null
        cacheFrameId = -1L
        true
    }

    fun stats(): Stats = synchronized(lock) { statsLocked() }

    private fun statsLocked(): Stats {
        val now = SystemClock.elapsedRealtime()
        val uptime = if (startedAtMs > 0) (now - startedAtMs).coerceAtLeast(0) else 0
        val windowMs = minOf(uptime, 2000L).coerceAtLeast(1L)
        var inWindow = 0
        if (running) {
            for (i in 0 until recentCount) {
                val idx = (recentWriteIndex - 1 - i + FPS_WINDOW_CAPACITY * 2) % FPS_WINDOW_CAPACITY
                if (now - recentTimestampsMs[idx] <= 2000L) inWindow += 1
            }
        }
        val fps = if (inWindow > 0) inWindow * 1000.0 / windowMs else 0.0
        val avgFps = if (uptime > 0) totalFrames * 1000.0 / uptime else 0.0
        return Stats(
            running = running,
            width = width,
            height = height,
            totalFrames = totalFrames,
            fps = fps,
            avgFps = avgFps,
            latestFrameId = latestFrameId,
            latestAgeMs = if (latestAcquiredAtMs > 0) (now - latestAcquiredAtMs).coerceAtLeast(0) else -1L,
            latestImageTimestampNs = latestImageTimestampNs,
            uptimeMs = uptime,
        )
    }

    /** 取最新一帧（没有新帧时返回同一帧 + 其 age）。超时返回 null。 */
    suspend fun grabFrame(timeoutMs: Long = 1500L): Frame? {
        val deadline = SystemClock.elapsedRealtime() + timeoutMs
        while (true) {
            val frame = tryGrab()
            if (frame != null) return frame
            if (!running) return null
            if (SystemClock.elapsedRealtime() >= deadline) return null
            delay(10)
        }
    }

    private fun tryGrab(): Frame? = synchronized(lock) {
        if (!running) return null
        val img = latestImage ?: return null
        val fid = latestFrameId
        val bmp = if (cacheFrameId == fid && cacheBitmap != null) {
            cacheBitmap
        } else {
            val converted = imageToBitmap(img, width, height) ?: return null
            cacheBitmap = converted
            cacheFrameId = fid
            converted
        } ?: return null
        val now = SystemClock.elapsedRealtime()
        Frame(
            bitmap = bmp,
            frameId = fid,
            capturedAtElapsedMs = latestAcquiredAtMs,
            ageMs = (now - latestAcquiredAtMs).coerceAtLeast(0),
            width = width,
            height = height,
            imageTimestampNs = latestImageTimestampNs,
            capturedAtMs = latestAcquiredAtWallMs,
        )
    }

    suspend fun encodeJpeg(frame: Frame, quality: Int, scale: Double): JpegFrame = withContext(Dispatchers.Default) {
        val q = quality.coerceIn(1, 100)
        val s = scale.coerceIn(0.1, 1.0)
        val encodeStart = SystemClock.elapsedRealtime()
        val outW = max(1, (frame.width * s).toInt())
        val outH = max(1, (frame.height * s).toInt())
        val scaled = if (outW != frame.width || outH != frame.height) {
            Bitmap.createScaledBitmap(frame.bitmap, outW, outH, true)
        } else {
            frame.bitmap
        }
        try {
            val out = ByteArrayOutputStream()
            scaled.compress(Bitmap.CompressFormat.JPEG, q, out)
            JpegFrame(
                bytes = out.toByteArray(),
                quality = q,
                scale = s,
                outWidth = scaled.width,
                outHeight = scaled.height,
                grabMs = 0L,
                encodeMs = SystemClock.elapsedRealtime() - encodeStart,
                frameId = frame.frameId,
                ageMs = frame.ageMs,
                capturedAtMs = frame.capturedAtMs,
            )
        } finally {
            if (scaled !== frame.bitmap) runCatching { scaled.recycle() }
        }
    }

    private fun imageToBitmap(image: Image, targetWidth: Int, targetHeight: Int): Bitmap? = runCatching {
        val plane = image.planes[0]
        val buffer = plane.buffer
        buffer.rewind()
        val pixelStride = plane.pixelStride
        val rowStride = plane.rowStride
        val rowPadding = rowStride - pixelStride * targetWidth
        val paddedWidth = targetWidth + rowPadding / pixelStride
        val raw = Bitmap.createBitmap(paddedWidth, targetHeight, Bitmap.Config.ARGB_8888)
        raw.copyPixelsFromBuffer(buffer)
        if (rowPadding == 0) {
            raw
        } else {
            val cropped = Bitmap.createBitmap(raw, 0, 0, targetWidth, targetHeight)
            raw.recycle()
            cropped
        }
    }.getOrNull()

    private const val MAX_IMAGES = 3
    private const val FPS_WINDOW_CAPACITY = 512
}
