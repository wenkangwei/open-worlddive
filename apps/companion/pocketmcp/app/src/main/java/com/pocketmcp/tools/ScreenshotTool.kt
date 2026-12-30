package com.pocketmcp.tools

import android.accessibilityservice.AccessibilityService
import android.app.Activity
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.Base64
import android.view.Display
import android.view.PixelCopy
import android.view.WindowManager
import androidx.core.content.ContextCompat
import com.pocketmcp.accessibility.PhoneAccessibilityService
import com.pocketmcp.bubble.NijiBridge
import com.pocketmcp.server.McpToolCallResult
import com.pocketmcp.server.McpToolHandler
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import java.io.ByteArrayOutputStream
import kotlin.coroutines.resume

class ScreenshotTool : McpToolHandler {
    override val name = "take_screenshot"
    override val description = "Take a screenshot of the current screen and return as base64 image"
    override val inputSchema: JsonObject = buildJsonObject {
        put("type", "object")
        putJsonObject("properties") {
            putJsonObject("format") {
                put("type", "string")
                put("description", "Image format: 'png' or 'jpg'")
                put("enum", buildJsonArray {
                    add(JsonPrimitive("png"))
                    add(JsonPrimitive("jpg"))
                })
            }
            putJsonObject("quality") {
                put("type", "integer")
                put("description", "Image quality for JPG (1-100, default: 90)")
                put("minimum", 1)
                put("maximum", 100)
            }
        }
    }

    override suspend fun execute(args: JsonObject?, context: Context): McpToolCallResult {
        val format = argString(args, "format")?.trim()?.lowercase() ?: "png"
        val quality = argInt(args, "quality") ?: 90

        if (format !in setOf("png", "jpg")) {
            return resultError("Invalid format. Use 'png' or 'jpg'")
        }

        if (quality !in 1..100) {
            return resultError("Quality must be between 1 and 100")
        }

        return try {
            val screenshotData = withContext(Dispatchers.Main) {
                captureScreenshot(context, format, quality)
            }

            val mime = if (format == "png") "image/png" else "image/jpeg"
            val meta = buildJsonObject {
                put("action", "take_screenshot")
                put("format", format)
                put("quality", quality)
                put("success", true)
                put("message", "Screenshot captured successfully")
                put("size", screenshotData.length)
                put("mime_type", mime)
            }
            // 文本元信息 + 标准 MCP image content block（模型可直接查看截图）
            McpToolCallResult(content = listOf(
                com.pocketmcp.server.McpContent(type = "text", text = meta.toString()),
                com.pocketmcp.server.McpContent(type = "image", data = screenshotData, mimeType = mime)
            ))
        } catch (e: Exception) {
            resultError("Failed to capture screenshot: ${e.message}")
        }
    }

    private suspend fun captureScreenshot(context: Context, format: String, quality: Int): String {
        if (context is Activity && Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            return captureScreenshotWithPixelCopy(context, format, quality)
        }
        // MCP tool calls run from the service, so there is no Activity window to
        // PixelCopy. The accessibility service can capture the whole display instead.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val fromAccessibility = captureScreenshotWithAccessibility(format, quality)
            if (fromAccessibility != null) return fromAccessibility
        }
        // Android 10 服务上下文：原生 MediaProjection 截图（首次弹系统授权，同进程复用）
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val hadConsent = ScreenCaptureManager.hasConsent()
            val granted = hadConsent || ScreenCaptureManager.awaitConsent {
                ScreenCaptureActivity.launch(context)
            }
            if (!granted) {
                throw IllegalStateException("需要截图授权：请在手机系统弹窗点『立即开始』后重试")
            }
            if (!hadConsent) {
                // 等中转授权 Activity 退场，避免首张截到它的黑屏窗口
                kotlinx.coroutines.delay(900L)
            }
            val bitmap = withContext(Dispatchers.IO) {
                ScreenCaptureManager.capture(context.applicationContext)
            } ?: throw IllegalStateException("MediaProjection 截图失败（重试或重新授权）")
            return bitmapToBase64(bitmap, format, quality)
        }
        return captureScreenshotLegacy(context, format, quality)
    }

    private suspend fun captureScreenshotWithAccessibility(
        format: String,
        quality: Int
    ): String? = suspendCancellableCoroutine { continuation ->
        val service = PhoneAccessibilityService.getInstance()
        if (service == null) {
            continuation.resume(null)
            return@suspendCancellableCoroutine
        }
        try {
            service.takeScreenshot(
                Display.DEFAULT_DISPLAY,
                ContextCompat.getMainExecutor(service),
                object : AccessibilityService.TakeScreenshotCallback {
                    override fun onSuccess(screenshot: AccessibilityService.ScreenshotResult) {
                        try {
                            val buffer = screenshot.hardwareBuffer
                            val wrapped = Bitmap.wrapHardwareBuffer(buffer, screenshot.colorSpace)
                            val bitmap = wrapped?.copy(Bitmap.Config.ARGB_8888, false)
                            buffer.close()
                            if (bitmap == null) {
                                continuation.resumeWith(
                                    Result.failure(Exception("Could not read screenshot pixels"))
                                )
                            } else {
                                continuation.resume(bitmapToBase64(bitmap, format, quality))
                            }
                        } catch (e: Exception) {
                            continuation.resumeWith(Result.failure(e))
                        }
                    }

                    override fun onFailure(errorCode: Int) {
                        continuation.resumeWith(
                            Result.failure(Exception("Accessibility screenshot failed: $errorCode"))
                        )
                    }
                }
            )
        } catch (e: Exception) {
            continuation.resumeWith(Result.failure(e))
        }
    }

    private suspend fun captureScreenshotWithPixelCopy(context: Context, format: String, quality: Int): String = suspendCancellableCoroutine { continuation ->
        try {
            val activity = context as? Activity
                ?: throw IllegalStateException("PixelCopy screenshot requires an Activity context")

            val decorView = activity.window.decorView
            val width = if (decorView.width > 0) decorView.width else activity.resources.displayMetrics.widthPixels
            val height = if (decorView.height > 0) decorView.height else activity.resources.displayMetrics.heightPixels
            val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)

            PixelCopy.request(
                activity.window,
                null,
                bitmap,
                { result ->
                    if (result == PixelCopy.SUCCESS) {
                        val base64 = bitmapToBase64(bitmap, format, quality)
                        continuation.resume(base64)
                    } else {
                        continuation.resumeWith(Result.failure(Exception("PixelCopy failed with result: $result")))
                    }
                },
                Handler(Looper.getMainLooper())
            )
        } catch (e: Exception) {
            continuation.resumeWith(Result.failure(e))
        }
    }

    @Suppress("DEPRECATION")
    private suspend fun captureScreenshotLegacy(context: Context, format: String, quality: Int): String {
        throw IllegalStateException(
            "Screenshot capture requires Android 8.0+ (API 26) with PixelCopy. " +
            "Current device is running API ${Build.VERSION.SDK_INT}."
        )
    }

    /** 通过 PC bridge（adb screencap）截图；需要 PC bridge 在线且 adb 连着手机。 */
    private suspend fun captureScreenshotViaBridge(context: Context, format: String, quality: Int): String? {
        val png = withContext(Dispatchers.IO) {
            runCatching { NijiBridge.screenshotPngSync(context.applicationContext) }.getOrNull()
        } ?: return null
        val bitmap = android.graphics.BitmapFactory.decodeByteArray(png, 0, png.size) ?: return null
        return bitmapToBase64(bitmap, format, quality)
    }

    private fun bitmapToBase64(bitmap: Bitmap, format: String, quality: Int): String {
        val outputStream = ByteArrayOutputStream()
        
        when (format) {
            "png" -> {
                bitmap.compress(Bitmap.CompressFormat.PNG, 100, outputStream)
            }
            "jpg" -> {
                bitmap.compress(Bitmap.CompressFormat.JPEG, quality, outputStream)
            }
        }
        
        val byteArray = outputStream.toByteArray()
        return Base64.encodeToString(byteArray, Base64.NO_WRAP)
    }
}
