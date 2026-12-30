package com.pocketmcp.tools

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.Image
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Handler
import android.os.Looper
import kotlinx.coroutines.CompletableDeferred
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Android 10 (API 29) 原生截图：MediaProjection + VirtualDisplay + ImageReader。
 *
 * 首次需要用户授权（系统弹窗，Activity 由 ScreenCaptureActivity 拉起中转）；
 * 授权结果保存在进程内，同进程内后续截图复用；进程重启后需重新授权一次。
 */
object ScreenCaptureManager {
    private val lock = Any()
    private var resultCode: Int = 0
    private var resultData: Intent? = null
    private var projection: MediaProjection? = null
    private var consentWaiter: CompletableDeferred<Boolean>? = null

    fun hasConsent(): Boolean = synchronized(lock) { resultData != null }

    /** 取当前进程复用的 MediaProjection（需已有授权）。 */
    fun currentProjection(context: Context): MediaProjection? = obtainProjection(context.applicationContext)

    /** 记录授权结果（ScreenCaptureActivity 调用）。 */
    fun setConsent(code: Int, data: Intent) {
        synchronized(lock) {
            resultCode = code
            resultData = data
            projection = null
        }
        synchronized(lock) {
            consentWaiter?.complete(true)
            consentWaiter = null
        }
    }

    fun cancelConsent() {
        synchronized(lock) {
            consentWaiter?.complete(false)
            consentWaiter = null
        }
    }

    /** 等待系统授权（由 ScreenCaptureActivity 拉起弹窗后回调）。 */
    suspend fun awaitConsent(activityLauncher: () -> Unit): Boolean {
        if (hasConsent()) return true
        val waiter: CompletableDeferred<Boolean>
        synchronized(lock) {
            if (resultData != null) return true
            waiter = consentWaiter ?: CompletableDeferred<Boolean>().also { consentWaiter = it }
        }
        activityLauncher()
        return kotlinx.coroutines.withTimeoutOrNull(45_000L) { waiter.await() } ?: false
    }

    /** 截图一张（需已在后台线程调用；内部用独立 Handler 收 ImageReader 回调）。 */
    fun capture(context: Context): Bitmap? {
        val mp = obtainProjection(context) ?: return null
        val metrics = context.resources.displayMetrics
        val width = metrics.widthPixels
        val height = metrics.heightPixels
        val density = metrics.densityDpi
        val reader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2)
        val latch = CountDownLatch(1)
        var captured: Image? = null
        val handler = Handler(Looper.getMainLooper())
        reader.setOnImageAvailableListener({ r ->
            val img = runCatching { r.acquireLatestImage() }.getOrNull()
            if (img != null) {
                captured = img
                latch.countDown()
            }
        }, handler)
        var virtualDisplay: VirtualDisplay? = null
        try {
            virtualDisplay = mp.createVirtualDisplay(
                "niji-screenshot",
                width, height, density,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                reader.surface, null, handler
            )
            latch.await(6, TimeUnit.SECONDS)
            val image = captured ?: return null
            return try {
                imageToBitmap(image, width, height)
            } finally {
                image.close()
            }
        } catch (_: Exception) {
            return null
        } finally {
            runCatching { virtualDisplay?.release() }
            runCatching { reader.close() }
        }
    }

    private fun obtainProjection(context: Context): MediaProjection? {
        synchronized(lock) {
            projection?.let { return it }
            val data = resultData ?: return null
            val mgr = context.getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            val mp = runCatching { mgr.getMediaProjection(resultCode, data) }.getOrNull() ?: return null
            mp.registerCallback(object : MediaProjection.Callback() {
                override fun onStop() {
                    synchronized(lock) {
                        if (projection === mp) projection = null
                    }
                }
            }, Handler(Looper.getMainLooper()))
            projection = mp
            return mp
        }
    }

    private fun imageToBitmap(image: Image, width: Int, height: Int): Bitmap {
        val plane = image.planes[0]
        val buffer = plane.buffer
        val pixelStride = plane.pixelStride
        val rowStride = plane.rowStride
        val rowPadding = rowStride - pixelStride * width
        val paddedWidth = width + rowPadding / pixelStride
        val raw = Bitmap.createBitmap(paddedWidth, height, Bitmap.Config.ARGB_8888)
        raw.copyPixelsFromBuffer(buffer)
        return if (rowPadding == 0) raw else Bitmap.createBitmap(raw, 0, 0, width, height)
    }
}
