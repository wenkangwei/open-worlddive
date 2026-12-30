package com.pocketmcp.tools

import android.content.Context
import android.util.Base64
import com.pocketmcp.server.McpContent
import com.pocketmcp.server.McpToolCallResult
import com.pocketmcp.server.McpToolHandler
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject

/**
 * 连续截屏流控制工具：start / latest / stats / stop。
 * 只保留最新一帧，不做长队列；HTTP 侧还有 /stream/frame.jpg 与 /stream/mjpeg 用于测真实帧率。
 */
class ScreenStreamTool : McpToolHandler {
    override val name = "screen_stream"
    override val description =
        "Low-fps screen stream: reuse one MediaProjection virtual display and keep only the latest frame (no queue). " +
            "action=start|latest|stats|stop."

    override val inputSchema: JsonObject = buildJsonObject {
        put("type", "object")
        putJsonObject("properties") {
            putJsonObject("action") {
                put("type", "string")
                put("description", "start (start stream), latest (grab latest frame as JPEG), stats, stop")
                put("enum", buildJsonArray {
                    add(JsonPrimitive("start"))
                    add(JsonPrimitive("latest"))
                    add(JsonPrimitive("stats"))
                    add(JsonPrimitive("stop"))
                })
            }
            putJsonObject("quality") {
                put("type", "integer")
                put("description", "JPEG quality 1-100 (default: 60)")
            }
            putJsonObject("scale") {
                put("type", "number")
                put("description", "Frame scale 0.1-1.0 (default: 1.0)")
            }
        }
    }

    override suspend fun execute(args: JsonObject?, context: Context): McpToolCallResult {
        val action = (argString(args, "action")?.trim()?.lowercase() ?: "latest")
        val quality = (argInt(args, "quality") ?: 60).coerceIn(1, 100)
        val scale = (argDouble(args, "scale") ?: 1.0).coerceIn(0.1, 1.0)

        return when (action) {
            "start" -> start(context)
            "latest" -> latest(context, quality, scale)
            "stats" -> resultJson(statsJson())
            "stop" -> {
                val stopped = ScreenStreamManager.stop()
                resultJson(buildJsonObject {
                    put("action", "stop")
                    put("stopped", stopped)
                    put("running", ScreenStreamManager.isRunning())
                })
            }
            else -> resultError("Invalid action '$action'. Use start, latest, stats, or stop.")
        }
    }

    private suspend fun start(context: Context): McpToolCallResult {
        val hadConsent = ScreenCaptureManager.hasConsent()
        if (!hadConsent) {
            val granted = ScreenCaptureManager.awaitConsent {
                ScreenCaptureActivity.launch(context)
            }
            if (!granted) {
                return resultError("需要截图授权：请在手机系统弹窗点『立即开始』后重试")
            }
            // 等中转授权 Activity 退场，避免首帧截到它的黑屏窗口
            delay(900L)
        }
        val stats = ScreenStreamManager.start(context)
            ?: return resultError("MediaProjection 启动失败（请重试或重新授权）")
        return resultJson(buildJsonObject {
            put("action", "start")
            put("running", stats.running)
            put("width", stats.width)
            put("height", stats.height)
            put("waiting_for_first_frame", stats.totalFrames == 0L)
        })
    }

    private suspend fun latest(context: Context, quality: Int, scale: Double): McpToolCallResult {
        if (!ScreenStreamManager.isRunning()) {
            return resultError("screen stream not running; call action=start first")
        }
        val t0 = System.currentTimeMillis()
        val frame = ScreenStreamManager.grabFrame(1500L)
            ?: return resultError("no frame available yet (virtual display produced no frames)")
        val grabMs = System.currentTimeMillis() - t0
        val jpeg = ScreenStreamManager.encodeJpeg(frame, quality, scale)
        val meta = buildJsonObject {
            put("action", "latest")
            put("format", "jpg")
            put("quality", jpeg.quality)
            put("scale", jpeg.scale)
            put("width", jpeg.outWidth)
            put("height", jpeg.outHeight)
            put("size", jpeg.bytes.size)
            put("mime_type", "image/jpeg")
            put("frame_id", jpeg.frameId)
            put("frame_age_ms", jpeg.ageMs)
            put("grab_ms", grabMs)
            put("encode_ms", jpeg.encodeMs)
        }
        val base64 = Base64.encodeToString(jpeg.bytes, Base64.NO_WRAP)
        return McpToolCallResult(content = listOf(
            McpContent(type = "text", text = meta.toString()),
            McpContent(type = "image", data = base64, mimeType = "image/jpeg")
        ))
    }

    private fun statsJson(): JsonObject {
        val s = ScreenStreamManager.stats()
        return buildJsonObject {
            put("action", "stats")
            put("running", s.running)
            put("width", s.width)
            put("height", s.height)
            put("total_frames", s.totalFrames)
            put("fps", String.format(java.util.Locale.US, "%.2f", s.fps).toDouble())
            put("avg_fps", String.format(java.util.Locale.US, "%.2f", s.avgFps).toDouble())
            put("latest_frame_id", s.latestFrameId)
            put("latest_age_ms", s.latestAgeMs)
            put("uptime_ms", s.uptimeMs)
        }
    }
}
