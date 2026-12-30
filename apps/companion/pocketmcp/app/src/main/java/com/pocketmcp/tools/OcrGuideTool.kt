package com.pocketmcp.tools

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import android.os.SystemClock
import android.util.DisplayMetrics
import android.view.WindowManager
import com.pocketmcp.accessibility.PhoneAccessibilityService
import com.pocketmcp.server.McpToolCallResult
import com.pocketmcp.server.McpToolHandler
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlin.math.abs
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject

/**
 * OCR guide (MVP): capture one frame via MediaProjection, run on-device Tesseract
 * OCR, return text boxes and optionally highlight them in a read-only overlay.
 * Never clicks or types; no frame is persisted or uploaded.
 */
class OcrGuideTool : McpToolHandler {
    override val name = "ocr_guide"
    override val description =
        "Read-only screen OCR guide: capture one frame (MediaProjection), run on-device OCR " +
            "(chi_sim+eng), return text boxes and highlight them in an overlay. Never clicks or types. " +
            "action=scan|clear|status|tap. " +
            "tap needs text (a visible label) and taps its center after re-verifying it did not move, " +
            "showing the verified boxes and a tap marker at the click point."

    override val inputSchema: JsonObject = buildJsonObject {
        put("type", "object")
        putJsonObject("properties") {
            putJsonObject("action") {
                put("type", "string")
                put("description", "scan (capture + OCR + highlight), tap (tap matched text + show marker), clear (hide overlay), status")
                put("enum", buildJsonArray {
                    add(JsonPrimitive("scan"))
                    add(JsonPrimitive("clear"))
                    add(JsonPrimitive("status"))
                    add(JsonPrimitive("tap"))
                })
            }
            putJsonObject("highlight") {
                put("type", "boolean")
                put("description", "Show highlight boxes overlay (default true)")
            }
            putJsonObject("duration_ms") {
                put("type", "integer")
                put("description", "Overlay auto-dismiss time in ms (default 20000)")
            }
            putJsonObject("max_boxes") {
                put("type", "integer")
                put("description", "Maximum number of boxes returned/highlighted (default 60)")
            }
            putJsonObject("text") {
                put("type", "string")
                put("description", "Visible label to tap (for action=tap)")
            }
            putJsonObject("occurrence") {
                put("type", "integer")
                put("description", "1-based match index when several boxes match (for action=tap)")
            }
        }
    }

    override suspend fun execute(args: JsonObject?, context: Context): McpToolCallResult {
        val action = argString(args, "action")?.trim()?.lowercase() ?: "scan"
        val highlight = argBoolean(args, "highlight") ?: true
        val durationMs = (argInt(args, "duration_ms") ?: 20_000).coerceIn(2_000, 120_000).toLong()
        val maxBoxes = (argInt(args, "max_boxes") ?: 60).coerceIn(1, 200)

        return when (action) {
            "clear" -> {
                OcrGuideOverlay.clear(context)
                resultJson(buildJsonObject {
                    put("action", "clear")
                    put("overlay_visible", OcrGuideOverlay.isShowing())
                })
            }
            "status" -> resultJson(buildJsonObject {
                put("action", "status")
                put("overlay_visible", OcrGuideOverlay.isShowing())
                put("capture_consent", ScreenCaptureManager.hasConsent())
            })
            "scan" -> scan(context, highlight, durationMs, maxBoxes)
            "tap" -> tapByLabel(
                context,
                argString(args, "text")?.trim().orEmpty(),
                argInt(args, "occurrence"),
                maxBoxes,
            )
            else -> resultError("Invalid action '$action'. Use scan, clear, or status.")
        }
    }

    private suspend fun scan(
        context: Context,
        highlight: Boolean,
        durationMs: Long,
        maxBoxes: Int,
    ): McpToolCallResult {
        val app = context.applicationContext
        // Hide any previous highlight so it is not captured into the new frame.
        OcrGuideOverlay.clear(app)
        delay(250L)

        val hadConsent = ScreenCaptureManager.hasConsent()
        val granted = hadConsent || ScreenCaptureManager.awaitConsent {
            ScreenCaptureActivity.launch(context)
        }
        if (!granted) {
            return resultError("需要截屏授权：请在手机系统弹窗点『立即开始』后重试")
        }
        if (!hadConsent) delay(900L)

        val t0 = SystemClock.elapsedRealtime()
        val bitmap = withContext(Dispatchers.IO) {
            ScreenCaptureManager.capture(app)
        } ?: return resultError("MediaProjection 截图失败（重试或重新授权）")
        val captureMs = SystemClock.elapsedRealtime() - t0

        if (isBlankFrame(bitmap)) {
            bitmap.recycle()
            return resultJson(buildJsonObject {
                put("action", "scan")
                put("success", false)
                put("protected_screen", true)
                put("message", "画面是黑屏或纯色，可能是受保护页面（FLAG_SECURE），OCR 看不到内容")
                put("capture_ms", captureMs)
            })
        }

        val ocrStart = SystemClock.elapsedRealtime()
        val boxes = try {
            withContext(Dispatchers.Default) { OcrEngine.recognize(app, bitmap) }
        } catch (e: Exception) {
            return resultError("OCR 失败: ${e.message}")
        }
        val ocrMs = SystemClock.elapsedRealtime() - ocrStart
        val width = bitmap.width
        val height = bitmap.height
        val (lumaMean, brightRatio) = frameStats(bitmap)
        bitmap.recycle()

        val ordered = OcrTextLogic.readingOrder(boxes).take(maxBoxes)
        val (touchW, touchH) = realDisplaySize(app)
        val sx = touchW.toFloat() / width
        val sy = touchH.toFloat() / height
        var overlayShown = false
        if (highlight && ordered.isNotEmpty()) {
            overlayShown = OcrGuideOverlay.show(app, ordered, width, height, durationMs)
        }

        return resultJson(buildJsonObject {
            put("action", "scan")
            put("success", true)
            put("protected_screen", false)
            put("width", width)
            put("height", height)
            put("touch_width", touchW)
            put("touch_height", touchH)
            put("touch_scale_x", sx.toDouble())
            put("touch_scale_y", sy.toDouble())
            put("capture_ms", captureMs)
            put("ocr_ms", ocrMs)
            put("count", ordered.size)
            put("frame_luma", lumaMean)
            put("frame_bright_ratio", brightRatio)
            put("overlay_visible", overlayShown)
            put("text", ordered.joinToString("\n") { it.text })
            put("boxes", buildJsonArray {
                for (b in ordered) {
                    add(buildJsonObject {
                        put("text", b.text)
                        put("x", b.left)
                        put("y", b.top)
                        put("w", b.right - b.left)
                        put("h", b.bottom - b.top)
                        put("tap_x", ((b.left + b.right) / 2f * sx).toInt())
                        put("tap_y", ((b.top + b.bottom) / 2f * sy).toInt())
                    })
                }
            })
        })
    }

    /**
     * OCR-driven tap: capture -> OCR -> match label (exact normalized, then substring) ->
     * fresh re-capture to verify the target did not move -> tap its center in touch space.
     * Read-only until the final tap; never guesses when the match is missing or ambiguous.
     */
    private suspend fun tapByLabel(
        context: Context,
        label: String,
        occurrence: Int?,
        maxBoxes: Int,
    ): McpToolCallResult {
        if (label.isBlank()) return resultError("action=tap 需要 text（要点击的可见文字）")
        if (!PhoneAccessibilityService.isEnabled()) {
            return resultError("无障碍服务未开启，无法注入点击（可以只用 scan 查看文字坐标）")
        }
        val app = context.applicationContext
        OcrGuideOverlay.clear(app)

        val first = captureAndRecognize(app, label) ?: run {
            return resultError("需要截屏授权：请在手机系统弹窗点『立即开始』后重试")
        }
        val matches = OcrTextLogic.matchLabel(label, first.boxes)
        if (matches.isEmpty()) {
            return resultError("未找到匹配的文字：$label")
        }
        val picked = when {
            matches.size == 1 -> matches[0]
            occurrence != null -> matches.getOrNull(occurrence - 1)
                ?: return resultError("找第 ${occurrence} 个失败：共 ${matches.size} 个匹配")
            else -> return resultError(
                "找到 ${matches.size} 个相同的文字：${matches.take(5).joinToString(" | ") { it.text }}；请加 occurrence"
            )
        }

        // Fresh pass: same frame never clicks; target must still be there and near the same spot.
        val fresh = captureAndRecognize(app, label)
        if (fresh == null) return resultError("复核截图失败，已取消点击")
        val freshMatches = OcrTextLogic.matchLabel(label, fresh.boxes)
        val freshPicked = freshMatches.firstOrNull { it.text == picked.text }
            ?: freshMatches.firstOrNull()
        if (freshPicked == null) {
            return resultError("目标已消失，已取消点击：$label")
        }
        val sx = fresh.touchW.toFloat() / fresh.width
        val sy = fresh.touchH.toFloat() / fresh.height
        val oldCx = (picked.left + picked.right) / 2f * sx
        val oldCy = (picked.top + picked.bottom) / 2f * sy
        val newCx = (freshPicked.left + freshPicked.right) / 2f * sx
        val newCy = (freshPicked.top + freshPicked.bottom) / 2f * sy
        val tolerance = (fresh.height * 0.03f).coerceAtLeast(24f) * sy
        if (abs(newCx - oldCx) > tolerance || abs(newCy - oldCy) > tolerance) {
            return resultError("目标已移动，已取消点击，请重新扫描：$label")
        }
        val tx = newCx.toInt().coerceIn(0, fresh.touchW - 1)
        val ty = newCy.toInt().coerceIn(0, fresh.touchH - 1)
        // Show the freshly verified boxes plus a tap marker before injecting the tap,
        // so the highlight is visible on every operation (not only the first scan).
        OcrGuideOverlay.show(
            app,
            OcrTextLogic.readingOrder(fresh.boxes).take(maxBoxes),
            fresh.width,
            fresh.height,
            3_500L,
            tap = TapMarker(tx, ty, fresh.touchW, fresh.touchH, freshPicked.text.take(18)),
        )
        val tapped = PhoneAccessibilityService.runTap(tx, ty, 80L)
        return resultJson(buildJsonObject {
            put("action", "tap")
            put("success", tapped)
            put("label", label)
            put("matched_text", freshPicked.text)
            put("match_count", freshMatches.size)
            put("tap_x", tx)
            put("tap_y", ty)
            put("box", buildJsonObject {
                put("x", freshPicked.left)
                put("y", freshPicked.top)
                put("w", freshPicked.right - freshPicked.left)
                put("h", freshPicked.bottom - freshPicked.top)
            })
        })
    }

    private data class CaptureResult(
        val boxes: List<OcrBox>,
        val width: Int,
        val height: Int,
        val touchW: Int,
        val touchH: Int,
    )

    private suspend fun captureAndRecognize(app: Context, label: String): CaptureResult? {
        val hadConsent = ScreenCaptureManager.hasConsent()
        val granted = hadConsent || ScreenCaptureManager.awaitConsent {
            ScreenCaptureActivity.launch(app)
        }
        if (!granted) return null
        if (!hadConsent) delay(900L)
        val bitmap = withContext(Dispatchers.IO) { ScreenCaptureManager.capture(app) } ?: return null
        val (w, h) = bitmap.width to bitmap.height
        val boxes = try {
            if (isBlankFrame(bitmap)) emptyList()
            else withContext(Dispatchers.Default) { OcrEngine.recognize(app, bitmap) }
        } catch (_: Exception) {
            emptyList()
        } finally {
            bitmap.recycle()
        }
        val (touchW, touchH) = realDisplaySize(app)
        return CaptureResult(boxes, w, h, touchW, touchH)
    }

    /** Physical display size used by touch/gesture coordinates (may differ from capture frame). */
    private fun realDisplaySize(context: Context): Pair<Int, Int> {
        val wm = context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
        val dm = DisplayMetrics()
        @Suppress("DEPRECATION")
        wm.defaultDisplay.getRealMetrics(dm)
        val w = if (dm.widthPixels > 0) dm.widthPixels else context.resources.displayMetrics.widthPixels
        val h = if (dm.heightPixels > 0) dm.heightPixels else context.resources.displayMetrics.heightPixels
        return w to h
    }

    /** Diagnostics: sampled mean luminance (0-255) and ratio of bright pixels (>128). */
    private fun frameStats(bitmap: Bitmap): Pair<Int, Double> {
        val w = bitmap.width
        val h = bitmap.height
        val stepX = (w / 32).coerceAtLeast(1)
        val stepY = (h / 32).coerceAtLeast(1)
        var sum = 0L
        var bright = 0
        var total = 0
        var y = stepY / 2
        while (y < h) {
            var x = stepX / 2
            while (x < w) {
                val c = bitmap.getPixel(x, y)
                val l = (Color.red(c) * 299 + Color.green(c) * 587 + Color.blue(c) * 114) / 1000
                sum += l
                if (l > 128) bright++
                total++
                x += stepX
            }
            y += stepY
        }
        if (total == 0) return 0 to 0.0
        return (sum / total).toInt() to (bright.toDouble() / total)
    }

    /** Heuristic: a protected/black or single-color frame yields (almost) no distinct samples. */
    private fun isBlankFrame(bitmap: Bitmap): Boolean {
        val w = bitmap.width
        val h = bitmap.height
        if (w <= 0 || h <= 0) return true
        val stepX = (w / 24).coerceAtLeast(1)
        val stepY = (h / 24).coerceAtLeast(1)
        val buckets = HashSet<Int>()
        var total = 0
        var y = stepY / 2
        while (y < h) {
            var x = stepX / 2
            while (x < w) {
                val c = bitmap.getPixel(x, y)
                val r = Color.red(c) / 32
                val g = Color.green(c) / 32
                val b = Color.blue(c) / 32
                buckets.add((r shl 6) or (g shl 3) or b)
                total++
                x += stepX
            }
            y += stepY
        }
        return total == 0 || buckets.size <= 2
    }
}
