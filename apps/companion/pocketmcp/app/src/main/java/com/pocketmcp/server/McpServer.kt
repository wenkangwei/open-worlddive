package com.pocketmcp.server

import android.content.Context
import android.util.Log
import com.pocketmcp.BuildConfig
import com.pocketmcp.bubble.BubbleOverlayService
import com.pocketmcp.tools.AccessibilityControlTool
import com.pocketmcp.tools.BubbleChatTool
import com.pocketmcp.tools.BubbleExpressionTool
import com.pocketmcp.tools.CallAudioTool
import com.pocketmcp.tools.CallTool
import com.pocketmcp.tools.ContactsSearchTool
import com.pocketmcp.tools.DeviceInfoTool
import com.pocketmcp.tools.FileReadTool
import com.pocketmcp.tools.FlashlightTool
import com.pocketmcp.tools.GlobalActionTool
import com.pocketmcp.tools.HumanCommandTool
import com.pocketmcp.tools.HttpProxyTool
import com.pocketmcp.tools.IntelligentActionTool
import com.pocketmcp.tools.LaunchAppTool
import com.pocketmcp.tools.ListAppsTool
import com.pocketmcp.tools.LocationTool
import com.pocketmcp.tools.McpToolRegistry
import com.pocketmcp.tools.MessagingTool
import com.pocketmcp.tools.NotificationTool
import com.pocketmcp.tools.PhoneAlertTool
import com.pocketmcp.tools.PresetAppActionsTool
import com.pocketmcp.tools.SearchScreenTool
import com.pocketmcp.tools.ScrollScreenTool
import com.pocketmcp.tools.ScreenStateTool
import com.pocketmcp.tools.SmartNotificationManager
import com.pocketmcp.tools.SocialMediaTool
import com.pocketmcp.tools.ShellCommandTool
import com.pocketmcp.tools.TranscribeAudioTool
import com.pocketmcp.tools.TranscribeFileTool
import com.pocketmcp.tools.VolumeControlTool
import com.pocketmcp.tools.VoiceRecordTool
import com.pocketmcp.tools.WorkflowAutomationTool
import com.pocketmcp.tools.WhatsAppAudioTranscribeTool
import com.pocketmcp.tools.WhatsAppAutomationTool
import com.pocketmcp.tools.WhatsAppBusinessSendTool
import com.pocketmcp.tools.WhatsAppSendTool
import com.pocketmcp.tools.NotificationDiagnosticTool
import com.pocketmcp.tools.ScreenshotTool
import com.pocketmcp.tools.ScreenStreamManager
import com.pocketmcp.tools.OcrGuideTool
import com.pocketmcp.tools.ScreenStreamTool
import com.pocketmcp.tools.TapTool
import io.ktor.http.*
import io.ktor.serialization.kotlinx.json.*
import io.ktor.server.application.*
import io.ktor.server.engine.*
import io.ktor.server.netty.*
import io.ktor.server.plugins.contentnegotiation.*
import io.ktor.server.plugins.cors.routing.*
import io.ktor.server.plugins.origin
import io.ktor.server.request.*
import io.ktor.server.response.*
import io.ktor.server.routing.*
import io.ktor.server.websocket.*
import io.ktor.websocket.*
import io.ktor.util.pipeline.PipelineContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import io.ktor.utils.io.writeFully
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.encodeToJsonElement
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong

private const val TAG = "PocketMCP"
private const val MCP_PROTOCOL_VERSION = "2024-11-05"
private val SERVER_VERSION: String = BuildConfig.VERSION_NAME

// Tools that read or drive the foreground screen. The bubble's full-screen
// panel sits above it, so collapse the panel before these run or the agent
// sees its own chat page instead of the app.
private val SCREEN_TOOLS = setOf(
    "tap", "scroll_screen", "screen_state", "take_screenshot", "screen_stream", "ocr_guide", "search_screen",
    "launch_app", "global_action", "shell", "app_actions", "human_command",
    "intelligent_action", "workflow_automation", "social_media", "send_message",
    "send_whatsapp_message", "send_whatsapp_business_message",
    "whatsapp_automation", "make_call", "accessibility_control",
)

public class McpServer(
    private val context: Context,
    private val port: Int = 8080,
    private val apiKey: String? = null
) {
    @Volatile
    private var engine: ApplicationEngine? = null

    private val registry = McpToolRegistry()
    private val sseClients = CopyOnWriteArrayList<suspend (String) -> Unit>()
    private val json = Json { ignoreUnknownKeys = true; prettyPrint = false }
    private val apiKeyGuard = ApiKeyGuard(apiKey)

    // Telemetry
    private val _requestCount = AtomicInteger(0)
    private val _toolCallCount = AtomicInteger(0)
    private val _errorCount = AtomicInteger(0)
    private val _toolStats = ConcurrentHashMap<String, AtomicInteger>()
    private val _startTime = AtomicLong(0)

    public val requestCount: Int get() = _requestCount.get()
    public val toolCallCount: Int get() = _toolCallCount.get()
    public val errorCount: Int get() = _errorCount.get()
    public val activeConnections: Int get() = sseClients.size
    public val uptimeMs: Long get() = if (_startTime.get() > 0) System.currentTimeMillis() - _startTime.get() else 0

    init {
        registry.register(DeviceInfoTool())
        registry.register(BubbleExpressionTool())
        registry.register(LocationTool())
        registry.register(AccessibilityControlTool())
        registry.register(ContactsSearchTool())
        registry.register(ShellCommandTool())
        registry.register(HttpProxyTool())
        registry.register(FileReadTool())
        registry.register(FlashlightTool())
        registry.register(LaunchAppTool())
        registry.register(ListAppsTool())
        registry.register(GlobalActionTool())
        registry.register(ScrollScreenTool())
        registry.register(ScreenStateTool())
        registry.register(SearchScreenTool())
        registry.register(VolumeControlTool())
        registry.register(PhoneAlertTool())
        registry.register(VoiceRecordTool())
        registry.register(TranscribeAudioTool())
        registry.register(TranscribeFileTool())
        registry.register(HumanCommandTool())
        registry.register(IntelligentActionTool())
        registry.register(CallTool())
        registry.register(MessagingTool())
        registry.register(SocialMediaTool())
        registry.register(NotificationTool())
        registry.register(NotificationDiagnosticTool())
        registry.register(WhatsAppAutomationTool())
        registry.register(WhatsAppSendTool())
        registry.register(WhatsAppBusinessSendTool())
        registry.register(WhatsAppAudioTranscribeTool())
        registry.register(PresetAppActionsTool())
        registry.register(ScreenshotTool())
        registry.register(ScreenStreamTool())
        registry.register(OcrGuideTool())
        registry.register(TapTool())
        registry.register(WorkflowAutomationTool())
        registry.register(SmartNotificationManager())
        registry.register(BubbleChatTool())
        registry.register(CallAudioTool())
    }

    public fun registerTool(tool: McpToolHandler): Unit = registry.register(tool)

    public fun isRunning(): Boolean = engine != null

    @Synchronized
    public fun start(): Unit {
        if (engine != null) {
            Log.i(TAG, "MCP server already running on port $port")
            return
        }

        // Reset telemetry
        _requestCount.set(0)
        _toolCallCount.set(0)
        _errorCount.set(0)
        _toolStats.clear()
        _startTime.set(System.currentTimeMillis())

        val createdEngine = embeddedServer(Netty, port = port) {
            install(ContentNegotiation) {
                json(Json { ignoreUnknownKeys = true })
            }
            install(CORS) {
                anyHost()
                allowHeader(HttpHeaders.ContentType)
                allowHeader(HttpHeaders.Authorization)
                allowHeader("X-API-Key")
                allowMethod(HttpMethod.Post)
                allowMethod(HttpMethod.Get)
                allowMethod(HttpMethod.Options)
            }
            install(WebSockets)

            routing {
                intercept(ApplicationCallPipeline.Plugins) {
                    if (!apiKeyGuard.enabled) return@intercept

                    val path = call.request.path()
                    if (path == "/" || path == "/health") return@intercept

                    val host = call.request.origin.remoteHost
                    if (apiKeyGuard.isThrottled(host)) {
                        call.respondText(
                            "{\"error\":\"Too many failed API key attempts\"}",
                            ContentType.Application.Json,
                            HttpStatusCode.TooManyRequests
                        )
                        finish()
                        return@intercept
                    }

                    if (!apiKeyGuard.authorize(providedApiKey(call))) {
                        apiKeyGuard.recordFailure(host)
                        call.respondText(
                            "{\"error\":\"Invalid API key\"}",
                            ContentType.Application.Json,
                            HttpStatusCode.Unauthorized
                        )
                        finish()
                        return@intercept
                    }

                    apiKeyGuard.recordSuccess(host)
                }

                get("/") {
                    val payload = buildJsonObject {
                        put("name", "PocketMCP")
                        put("version", SERVER_VERSION)
                        put("protocol", MCP_PROTOCOL_VERSION)
                        put("port", port)
                        put("tools", registry.getAll().size)
                        put(
                            "endpoints", buildJsonArray {
                                add(JsonPrimitive("/mcp"))
                                add(JsonPrimitive("/sse"))
                                add(JsonPrimitive("/health"))
                                add(JsonPrimitive("/ws"))
                                add(JsonPrimitive("/stream/frame.jpg"))
                                add(JsonPrimitive("/stream/mjpeg"))
                                add(JsonPrimitive("/stream/stats"))
                            }
                        )
                    }
                    call.respondText(
                        payload.toString(),
                        ContentType.Application.Json
                    )
                }

                get("/health") {
                    val payload = buildJsonObject {
                        put("status", "ok")
                        put("running", isRunning())
                        put("port", port)
                        put("secured", !apiKey.isNullOrBlank())
                    }
                    call.respondText(
                        payload.toString(),
                        ContentType.Application.Json
                    )
                }

                post("/mcp") {
                    val body = call.receiveText()
                    Log.d(TAG, "MCP request: $body")

                    val request = try {
                        val request = json.decodeFromString<JsonRpcRequest>(body)
                        request
                    } catch (e: Exception) {
                        val error = JsonRpcResponse(
                            error = JsonRpcError(McpErrorCodes.PARSE_ERROR, "Parse error: ${e.message}")
                        )
                        val responseJson = encodeJsonRpcResponse(error)
                        Log.d(TAG, "MCP response (parse error): $responseJson")
                        call.respondText(responseJson, ContentType.Application.Json)
                        return@post
                    }

                    if (request.id == null) {
                        // JSON-RPC notifications must not receive a JSON-RPC response body.
                        handleNotification(request)
                        call.respond(HttpStatusCode.Accepted)
                        return@post
                    }

                    val response = handleRequest(request)
                    val responseJson = encodeJsonRpcResponse(response)
                    Log.d(TAG, "MCP response: $responseJson")
                    call.respondText(responseJson, ContentType.Application.Json)
                }

                get("/mcp") {
                    streamSse()
                }

                get("/sse") {
                    streamSse()
                }

                webSocket("/ws") {
                    Log.i(TAG, "WebSocket client connected.")
                    try {
                        for (frame in incoming) {
                            if (frame is Frame.Text) {
                                val body = frame.readText()
                                Log.d(TAG, "WS MCP request: $body")

                                val request = try {
                                    json.decodeFromString<JsonRpcRequest>(body)
                                } catch (e: Exception) {
                                    val error = JsonRpcResponse(
                                        error = JsonRpcError(McpErrorCodes.PARSE_ERROR, "Parse error: ${e.message}")
                                    )
                                    val responseJson = encodeJsonRpcResponse(error)
                                    Log.d(TAG, "WS MCP response (parse error): $responseJson")
                                    send(Frame.Text(responseJson))
                                    continue
                                }

                                if (request.id == null) {
                                    handleNotification(request)
                                    continue
                                }

                                val response = handleRequest(request)
                                val responseJson = encodeJsonRpcResponse(response)
                                Log.d(TAG, "WS MCP response: $responseJson")
                                send(Frame.Text(responseJson))
                            }
                        }
                    } catch (e: Exception) {
                        Log.e(TAG, "WebSocket error: ${e.message}")
                    } finally {
                        Log.i(TAG, "WebSocket client disconnected.")
                    }
                }

                get("/tools") {
                    val payload = buildJsonObject {
                        put(
                            "tools",
                            buildJsonArray {
                                registry.getAll().forEach { tool ->
                                    add(
                                        buildJsonObject {
                                            put("name", tool.name)
                                            put("description", tool.description)
                                            put("inputSchema", tool.inputSchema)
                                        }
                                    )
                                }
                            }
                        )
                    }
                    call.respondText(
                        payload.toString(),
                        ContentType.Application.Json
                    )
                }

                get("/stream/stats") {
                    val stats = ScreenStreamManager.stats()
                    val payload = buildJsonObject {
                        put("running", stats.running)
                        put("width", stats.width)
                        put("height", stats.height)
                        put("total_frames", stats.totalFrames)
                        put("fps", String.format(java.util.Locale.US, "%.2f", stats.fps).toDouble())
                        put("avg_fps", String.format(java.util.Locale.US, "%.2f", stats.avgFps).toDouble())
                        put("latest_frame_id", stats.latestFrameId)
                        put("latest_age_ms", stats.latestAgeMs)
                        put("uptime_ms", stats.uptimeMs)
                    }
                    call.respondText(payload.toString(), ContentType.Application.Json)
                }

                get("/stream/frame.jpg") {
                    val quality = (call.request.queryParameters["quality"]?.toIntOrNull() ?: 60).coerceIn(1, 100)
                    val scale = (call.request.queryParameters["scale"]?.toDoubleOrNull() ?: 1.0).coerceIn(0.1, 1.0)
                    if (!ScreenStreamManager.isRunning()) {
                        call.respondText(
                            "{\"error\":\"stream not running; call screen_stream start first\"}",
                            ContentType.Application.Json,
                            HttpStatusCode.Conflict
                        )
                        return@get
                    }
                    val t0 = System.currentTimeMillis()
                    val frame = ScreenStreamManager.grabFrame(1500L)
                    if (frame == null) {
                        call.respondText(
                            "{\"error\":\"no frame available\"}",
                            ContentType.Application.Json,
                            HttpStatusCode.ServiceUnavailable
                        )
                        return@get
                    }
                    val grabMs = System.currentTimeMillis() - t0
                    val jpeg = ScreenStreamManager.encodeJpeg(frame, quality, scale)
                    call.response.headers.append("X-Frame-Id", jpeg.frameId.toString())
                    call.response.headers.append("X-Frame-Age-Ms", jpeg.ageMs.toString())
                    call.response.headers.append("X-Encode-Ms", jpeg.encodeMs.toString())
                    call.response.headers.append("X-Grab-Ms", grabMs.toString())
                    call.response.headers.append("X-Out-Width", jpeg.outWidth.toString())
                    call.response.headers.append("X-Out-Height", jpeg.outHeight.toString())
                    call.respondBytes(jpeg.bytes, ContentType.Image.JPEG)
                }

                get("/stream/mjpeg") {
                    val quality = (call.request.queryParameters["quality"]?.toIntOrNull() ?: 60).coerceIn(1, 100)
                    val scale = (call.request.queryParameters["scale"]?.toDoubleOrNull() ?: 0.5).coerceIn(0.1, 1.0)
                    val fps = (call.request.queryParameters["fps"]?.toIntOrNull() ?: 10).coerceIn(1, 30)
                    if (!ScreenStreamManager.isRunning()) {
                        call.respondText(
                            "{\"error\":\"stream not running; call screen_stream start first\"}",
                            ContentType.Application.Json,
                            HttpStatusCode.Conflict
                        )
                        return@get
                    }
                    val boundary = "nijiframe"
                    call.respondBytesWriter(ContentType.parse("multipart/x-mixed-replace; boundary=$boundary")) {
                        val intervalMs = (1000L / fps).coerceAtLeast(1L)
                        try {
                            while (currentCoroutineContext().isActive && ScreenStreamManager.isRunning()) {
                                val tickStart = System.currentTimeMillis()
                                val frame = ScreenStreamManager.grabFrame(400L)
                                if (frame != null) {
                                    val jpeg = ScreenStreamManager.encodeJpeg(frame, quality, scale)
                                    val header = "--$boundary\r\n" +
                                        "Content-Type: image/jpeg\r\n" +
                                        "Content-Length: ${jpeg.bytes.size}\r\n" +
                                        "X-Frame-Id: ${jpeg.frameId}\r\n" +
                                        "X-Frame-Age-Ms: ${jpeg.ageMs}\r\n" +
                                        "X-Encode-Ms: ${jpeg.encodeMs}\r\n\r\n"
                                    writeFully(header.toByteArray(Charsets.US_ASCII))
                                    writeFully(jpeg.bytes)
                                    writeFully("\r\n".toByteArray(Charsets.US_ASCII))
                                    flush()
                                }
                                val elapsed = System.currentTimeMillis() - tickStart
                                if (elapsed < intervalMs) delay(intervalMs - elapsed)
                            }
                        } catch (e: CancellationException) {
                            throw e
                        } catch (_: Exception) {
                            // client disconnected or write aborted
                        }
                    }
                }
            }
        }

        createdEngine.start(wait = false)
        engine = createdEngine
        Log.i(TAG, "MCP server started on port $port")
    }

    public fun getToolStats(): Map<String, Int> = _toolStats.mapValues { it.value.get() }

    @Synchronized
    public fun stop(): Unit {
        val currentEngine = engine ?: return
        currentEngine.stop(1_000, 5_000)
        engine = null
        sseClients.clear()
        _startTime.set(0)
        Log.i(TAG, "MCP server stopped")
    }

    private fun providedApiKey(call: ApplicationCall): String? {
        return call.request.header("X-API-Key")
            ?: call.request.header(HttpHeaders.Authorization)?.removePrefix("Bearer ")?.trim()
            ?: call.request.queryParameters["key"]
            ?: call.request.queryParameters["api_key"]
    }

    private suspend fun handleRequest(request: JsonRpcRequest): JsonRpcResponse {
        _requestCount.incrementAndGet()
        return when (request.method) {
            "initialize" -> {
                val result = McpInitializeResult(
                    protocolVersion = MCP_PROTOCOL_VERSION,
                    serverInfo = McpServerInfo("PocketMCP", SERVER_VERSION),
                    capabilities = McpCapabilities(
                        tools = buildJsonObject { put("listChanged", JsonPrimitive(false)) }
                    )
                )
                JsonRpcResponse(
                    id = request.id,
                    result = json.encodeToJsonElement(McpInitializeResult.serializer(), result)
                )
            }

            "notifications/initialized" -> JsonRpcResponse(
                id = request.id,
                result = JsonObject(emptyMap())
            )

            "tools/list" -> {
                val toolInfos = registry.getAll().map {
                    McpToolInfo(
                        name = it.name,
                        description = it.description,
                        inputSchema = it.inputSchema
                    )
                }
                val result = McpToolsListResult(tools = toolInfos)
                JsonRpcResponse(
                    id = request.id,
                    result = json.encodeToJsonElement(McpToolsListResult.serializer(), result)
                )
            }

            "tools/call" -> {
                val params = request.params?.jsonObject
                    ?: return JsonRpcResponse(
                        id = request.id,
                        error = JsonRpcError(McpErrorCodes.INVALID_PARAMS, "Missing params")
                    )

                val toolName = params["name"]?.jsonPrimitive?.content
                    ?: return JsonRpcResponse(
                        id = request.id,
                        error = JsonRpcError(McpErrorCodes.INVALID_PARAMS, "Missing tool name")
                    )

                val tool = registry.get(toolName)
                    ?: return JsonRpcResponse(
                        id = request.id,
                        error = JsonRpcError(McpErrorCodes.TOOL_NOT_FOUND, "Tool not found: $toolName")
                    )

                try {
                    val args = params["arguments"] as? JsonObject
                    // 只读通知 list/active/clear/status 不碰前台屏幕，不能收起用户输入面板；
                    // 仅 notifications(action=open) 会通过 PendingIntent 打开别的 App 才需要收起。
                    // （notify-queue daemon 每 8s 调一次 notifications list，误收面板会导致输入被打断）
                    val notifAction = ((args?.get("action") as? JsonPrimitive)?.content ?: "list").lowercase()
                    val needsScreen = toolName in SCREEN_TOOLS ||
                        (toolName == "notifications" && notifAction == "open")
                    if (needsScreen) {
                        // 执行历史浮层：普通屏幕工具只需触摸穿透（不闪），截图类工具才临时隐身
                        val visualHideHistory = toolName == "take_screenshot"
                        BubbleOverlayService.hidePanelForAgent(visualHideHistory)
                        // Accessibility needs a moment to hand focus back to the app window.
                        delay(200)
                    }
                    val result = try {
                        tool.execute(args, context)
                    } finally {
                        if (needsScreen) BubbleOverlayService.restoreExecutionHistoryAfterScreenTool()
                    }
                    _toolCallCount.incrementAndGet()
                    _toolStats.getOrPut(toolName) { AtomicInteger(0) }.incrementAndGet()
                    JsonRpcResponse(
                        id = request.id,
                        result = json.encodeToJsonElement(McpToolCallResult.serializer(), result)
                    )
                } catch (e: Exception) {
                    Log.e(TAG, "Tool execution error", e)
                    _errorCount.incrementAndGet()
                    JsonRpcResponse(
                        id = request.id,
                        error = JsonRpcError(McpErrorCodes.INTERNAL_ERROR, e.message ?: "Tool error")
                    )
                }
            }

            else -> JsonRpcResponse(
                id = request.id,
                error = JsonRpcError(
                    McpErrorCodes.METHOD_NOT_FOUND,
                    "Method not found: ${request.method}"
                )
            )
        }
    }

    private suspend fun handleNotification(request: JsonRpcRequest): Unit {
        when (request.method) {
            "notifications/initialized" -> {
                Log.d(TAG, "Received notifications/initialized")
            }
            else -> {
                Log.d(TAG, "Ignoring notification method: ${request.method}")
            }
        }
    }

    private suspend fun PipelineContext<Unit, ApplicationCall>.streamSse(): Unit {
        call.response.header("Cache-Control", "no-cache")
        call.response.header("X-Accel-Buffering", "no")
        call.respondTextWriter(ContentType.parse("text/event-stream")) {
            write("data: {\"type\":\"connected\",\"server\":\"PocketMCP\"}\n\n")
            flush()

            val sender: suspend (String) -> Unit = { message ->
                write("data: $message\n\n")
                flush()
            }
            sseClients.add(sender)

            try {
                while (true) {
                    delay(15_000)
                    write(": ping\n\n")
                    flush()
                }
            } finally {
                sseClients.remove(sender)
            }
        }
    }

    public suspend fun broadcast(message: String): Unit {
        sseClients.forEach { it(message) }
    }
}
