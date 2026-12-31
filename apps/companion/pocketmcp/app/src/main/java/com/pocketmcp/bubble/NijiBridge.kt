package com.pocketmcp.bubble

import android.content.Context
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.NetworkCapabilities
import io.ktor.client.HttpClient
import io.ktor.client.engine.okhttp.OkHttp
import io.ktor.client.plugins.HttpTimeout
import io.ktor.client.plugins.timeout
import io.ktor.client.request.header
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.Proxy
import java.net.URL
import java.nio.charset.StandardCharsets
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Direct chat link between the floating bubble and the PC-side Niji bridge
 * (apps/companion/backend/bridge.py, backed by Claude Code headless).
 *
 * Flow: POST /v1/sessions (once) then POST /v1/chat/stream and consume the
 * SSE events (delta / done / error). Falls back to the original MCP-driven
 * agent flow whenever no bridge URL is configured or the request fails.
 */
object NijiBridge {

    private const val PREFS = "pocket_mcp_prefs"
    private const val KEY_URL = "niji_bridge_url"
    private const val KEY_TOKEN = "niji_bridge_token"
    private const val KEY_SESSION = "niji_bridge_session"
    private const val KEY_CHARACTER = "niji_character"

    /** 陪伴角色（与 persona-engine packs/registry.json 对齐）。 */
    val CHARACTER_IDS: List<String> = listOf("niji", "yuzu", "aoi", "mio", "rei")

    fun currentCharacter(context: Context): String {
        val c = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString(KEY_CHARACTER, "niji").orEmpty()
        return if (c in CHARACTER_IDS) c else "niji"
    }

    /** 切换陪伴角色；换了角色就丢掉旧的 bridge 会话 id，下次对话会按新人格新建会话。 */
    fun setCharacter(context: Context, id: String): String {
        val c = if (id in CHARACTER_IDS) id else "niji"
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val prev = prefs.getString(KEY_CHARACTER, "niji").orEmpty()
        val edit = prefs.edit().putString(KEY_CHARACTER, c)
        if (prev != c) edit.remove(KEY_SESSION)
        edit.apply()
        return c
    }
    private const val KEY_TOOL_GRANTS = "niji_tool_grants"

    data class ToolGrantGroup(val id: String, val title: String, val desc: String)

    /** 与后端 claude_code_backend.TOOL_GROUPS 对齐；仅本机 UI 可修改。 */
    val TOOL_GROUPS: List<ToolGrantGroup> = listOf(
        ToolGrantGroup("web_search", "WebSearch · 联网搜索", "允许她联网搜索公开资料"),
        ToolGrantGroup("web_fetch", "WebFetch · 网页读取", "允许她抓取/阅读网页内容"),
        ToolGrantGroup("agent", "Agent / Task · 子代理", "允许拆分复杂任务给子代理"),
        ToolGrantGroup("pocketmcp", "PocketMCP · 手机操作", "点击/读屏/启动 App/气泡/通知等 15 个工具"),
        ToolGrantGroup("feishu", "飞书知识库", "读写飞书文档/搜索等 7 个工具"),
        ToolGrantGroup("localfiles", "本地文件/语音/队列", "用户附件读取、声线克隆、通知队列等 10 个工具"),
        ToolGrantGroup("workspace", "Workspace · 电脑工作区", "按 agent 分区的独立工作区读写/搜索"),
        ToolGrantGroup("pcuse", "PC Use · 电脑控制", "截屏/窗口/鼠标键盘/启动程序（受电脑端权限闸门独立门控）"),
        ToolGrantGroup("voice_call", "Voice Call · 通话语音桥", "实验性：扬声器+录音转写+PC TTS外放（默认关闭）"),
        ToolGrantGroup("claude_bash", "Claude Bash · 终端命令", "高权限：允许执行电脑 shell（默认关闭）"),
        ToolGrantGroup("claude_read", "Claude Read/Glob/Grep · 读搜文件", "高权限：原生读取/搜索电脑文件（默认关闭）"),
        ToolGrantGroup("claude_write", "Claude Write/Edit · 写改文件", "高权限：原生写入/编辑文件（默认关闭）"),
        ToolGrantGroup("claude_skills", "Claude Skills · skill-creator 等", "高权限：启用原生 Skill 工具与已安装技能（默认关闭）"),
    )
    val DEFAULT_TOOL_GROUP_IDS: Set<String> = setOf(
        "web_search", "web_fetch", "agent", "pocketmcp", "feishu", "localfiles", "workspace", "pcuse"
    )

    private const val KEY_TOOL_GRANTS_SEED = "niji_tool_grants_seed"
    private const val TOOL_GRANTS_SEED_VERSION = 1

    fun toolGrants(context: Context): Set<String> {
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val stored = prefs.getStringSet(KEY_TOOL_GRANTS, null)
        val known = TOOL_GROUPS.map { it.id }.toSet()
        if (stored == null) {
            return DEFAULT_TOOL_GROUP_IDS.filter { it in known }.toSet()
        }
        var base = stored.toSet()
        // 老版本存过工具授权的设备：一次性补上新增的默认组（pcuse）
        if (prefs.getInt(KEY_TOOL_GRANTS_SEED, 0) < TOOL_GRANTS_SEED_VERSION) {
            base = base + "pcuse"
            prefs.edit()
                .putStringSet(KEY_TOOL_GRANTS, base)
                .putInt(KEY_TOOL_GRANTS_SEED, TOOL_GRANTS_SEED_VERSION)
                .apply()
        }
        return base.filter { it in known }.toSet()
    }

    fun setToolGrant(context: Context, groupId: String, enabled: Boolean): Set<String> {
        val next = toolGrants(context).toMutableSet()
        if (enabled) next.add(groupId) else next.remove(groupId)
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putStringSet(KEY_TOOL_GRANTS, next.toSet()).apply()
        return next
    }

    /** Ktor OkHttp 客户端：二进制上传/STT 走它（系统 HttpURLConnection 经 funnel 会卡死）。 */
    private val httpClient: HttpClient by lazy {
        HttpClient(OkHttp) { install(HttpTimeout) }
    }

    /** PC's Tailscale address; overridable via SharedPreferences. */
    const val DEFAULT_URL = "http://100.64.0.3:8791"

    /** 局域网兜底：Windows portproxy 转发到 WSL bridge（tailscale 半死时的生命线）。
     *  需 PC 上管理员执行一次 netsh portproxy + 防火墙放行（见 PROGRESS）。 */
    const val LAN_URL = "http://192.168.1.21:8791"

    /** 公网兜底：tailscale funnel（手机出站 HTTPS，无需手机 tailscale/防火墙/portproxy）。
     *  PC 侧 `tailscale funnel --bg 8791` 开启；所有请求带 X-Niji-Token 鉴权。 */
    const val FUNNEL_URL = "https://niji-phone.example.ts.net"

    /** funnel 已关闭（公网暴露面收窄 + 大包 POST 超时）；需要远程访问时改 true 并
     *  在 PC 执行 `tailscale funnel --bg 8791` 即可恢复。 */
    private const val USE_FUNNEL = false

    /** 首选：PC 侧 `adb reverse tcp:8791 tcp:8791` 后，手机 127.0.0.1:8791 = PC bridge。
     *  adb 连着时走它（大文件上传/STT 都秒回）；没挂 reverse 时连接被拒 <1ms，自动回落。 */
    const val REVERSE_URL = "http://127.0.0.1:8791"

    /** 内置 tsnet helper 的本地桥：127.0.0.1:18791 -> PC bridge（走内嵌 tailnet，不依赖 VPN App）。 */
    const val TSNET_URL = "http://127.0.0.1:18791"

    @Volatile private var activeBase: String? = null  // 最近一次成功的 base（sticky）
    @Volatile private var activeHealthy = true        // 最近一次 healthSync 是否成功；失败后不再优先 sticky

    /** 本地代理候选（tsnet 18791 / adb reverse 8791）探测超时要短：挂起时快速切到主通道，
     *  失败一次后冷却 60s 不再优先尝试（避免每次对话都白等满超时）。 */
    private const val LOCAL_PROBE_CONNECT_MS = 1_000
    private const val LOCAL_PROBE_READ_MS = 2_000
    private const val LOCAL_FAIL_COOLDOWN_MS = 60_000L
    private val localDownUntil = java.util.concurrent.ConcurrentHashMap<String, Long>()

    private fun isLocalBase(base: String): Boolean = base.startsWith("http://127.0.0.1")

    private fun markLocalDown(base: String) {
        if (isLocalBase(base)) localDownUntil[base] = System.currentTimeMillis() + LOCAL_FAIL_COOLDOWN_MS
    }

    private fun isLocalDown(base: String): Boolean {
        if (!isLocalBase(base)) return false
        val until = localDownUntil[base] ?: return false
        if (System.currentTimeMillis() >= until) {
            localDownUntil.remove(base)
            return false
        }
        return true
    }

    /** 手机当前是否在同一家庭 Wi-Fi 网段（192.168.1.x）：是则优先走 LAN 兜底，减少 Tailscale 控制面抖动影响。 */
    private fun isOnHomeLan(context: Context): Boolean {
        return runCatching {
            val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
                ?: return@runCatching false
            val network = cm.activeNetwork ?: return@runCatching false
            val props: LinkProperties = cm.getLinkProperties(network) ?: return@runCatching false
            props.linkAddresses.any { link ->
                val host = (link.address as? Inet4Address)?.hostAddress ?: return@any false
                host.startsWith("192.168.1.")
            }
        }.getOrDefault(false)
    }

    /** 系统级 VPN（如 Tailscale App，tun0）是否在线。在线时优先走它的主通道，
     *  内置 tsnet（userspace 节点、走公共中继）只作兜底，避免两个 tailnet 客户端并存时拖慢或卡成断线。 */
    private fun isSystemVpnActive(context: Context): Boolean {
        return runCatching {
            val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
                ?: return@runCatching false
            val network = cm.activeNetwork ?: return@runCatching false
            val caps = cm.getNetworkCapabilities(network) ?: return@runCatching false
            caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
        }.getOrDefault(false)
    }

    private fun candidateBases(context: Context): List<String> {
        val primary = url(context)
        val list = mutableListOf<String>()
        val onLan = isOnHomeLan(context)
        if (isSystemVpnActive(context)) {
            // 系统 VPN 在线：主通道优先（直走 VPN App 的 tailnet 路由），本地代理只作兜底
            if (primary !in list) list.add(primary)
            if (activeHealthy) activeBase?.let { if (it !in list && !isLocalDown(it)) list.add(it) }
            if (onLan && LAN_URL !in list) list.add(LAN_URL)
            if (!isLocalDown(TSNET_URL)) list.add(TSNET_URL)
            if (!isLocalDown(REVERSE_URL)) list.add(REVERSE_URL)
            if (LAN_URL !in list) list.add(LAN_URL)
            if (USE_FUNNEL && FUNNEL_URL !in list) list.add(FUNNEL_URL)
            return list
        }
        // 无系统 VPN：内嵌 tsnet 本地桥 / adb reverse 回环先试（未启动时秒失败）
        if (!isLocalDown(TSNET_URL)) list.add(TSNET_URL)
        if (!isLocalDown(REVERSE_URL)) list.add(REVERSE_URL)
        if (onLan && LAN_URL !in list) list.add(LAN_URL)
        if (activeHealthy) activeBase?.let { if (it !in list) list.add(it) }   // sticky 优先
        if (primary !in list) list.add(primary)
        if (LAN_URL !in list) list.add(LAN_URL)
        if (USE_FUNNEL && FUNNEL_URL !in list) list.add(FUNNEL_URL)
        return list
    }

    private fun markActive(base: String) {
        localDownUntil.remove(base)
        activeBase = base
        activeHealthy = true
    }

    /** 网络切换（Wi-Fi/蜂窝切换、重连）时调用：清掉旧 base 缓存，下次探测重新选路。 */
    fun resetRouting() {
        activeBase = null
        activeHealthy = true
    }

    /** 鉴权头：bridge 开了 NIJI_BRIDGE_TOKEN 就必须带（funnel/局域网暴露面的锁）。 */
    private fun authHeaders(context: Context): Map<String, String> {
        val t = token(context)
        return if (t.isNotBlank()) mapOf("X-Niji-Token" to t) else emptyMap()
    }

    /** 供 ttsUrl 等「只取当前最优 base」的场景。 */
    fun activeUrl(context: Context): String = activeBase ?: url(context)

    private val busy = AtomicBoolean(false)
    @Volatile private var activeConn: HttpURLConnection? = null
    @Volatile private var cancelRequested = false

    @Volatile private var busySinceMs = 0L
    private const val BUSY_STALE_MS = 90_000L

    fun url(context: Context): String =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString(KEY_URL, DEFAULT_URL)?.trim().orEmpty()
            .trimEnd('/').ifEmpty { DEFAULT_URL }

    fun token(context: Context): String =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString(KEY_TOKEN, "").orEmpty()

    fun isBusy(): Boolean = busy.get()

    // 离线排队消息（跨进程重启保留）：断线期间用户又发的消息，重连/上一条完成后自动续发
    private const val KEY_PENDING_QUEUE = "niji_pending_queue"

    fun pendingQueue(context: Context): List<String> {
        val raw = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString(KEY_PENDING_QUEUE, "") ?: ""
        if (raw.isBlank()) return emptyList()
        return runCatching {
            val arr = org.json.JSONArray(raw)
            (0 until arr.length()).map { arr.optString(it) }.filter { it.isNotBlank() }
        }.getOrDefault(emptyList())
    }

    fun savePendingQueue(context: Context, items: List<String>) {
        val arr = org.json.JSONArray()
        items.forEach { arr.put(it) }
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString(KEY_PENDING_QUEUE, arr.toString()).apply()
    }

    fun ttsUrl(context: Context, text: String, turnId: String = ""): String {
        val encoded = java.net.URLEncoder.encode(text.take(500), "UTF-8")
        val turn = if (turnId.isBlank()) "" else "&turn=" + java.net.URLEncoder.encode(turnId, "UTF-8")
        return "${activeUrl(context)}/v1/tts?text=$encoded$turn"
    }

    /**
     * 流式 TTS 预取：下载一段 /v1/tts 音频到本地文件（可并发预取下一段）。
     * 返回下载耗时 ms；失败 null。阻塞 IO，调用方需在 IO 线程。
     */
    fun fetchTtsAudio(context: Context, text: String, turnId: String, dest: File): Long? {
        val encoded = java.net.URLEncoder.encode(text.take(500), "UTF-8")
        val headers = authHeaders(context).toMutableMap()
        if (turnId.isNotBlank()) headers["X-Niji-Turn"] = turnId
        val t0 = System.currentTimeMillis()
        for (base in candidateBases(context)) {
            val conn = open("$base/v1/tts?text=$encoded", "GET", headers)
            try {
                conn.connectTimeout = 4_000
                conn.readTimeout = 25_000
                if (conn.responseCode in 200..299) {
                    val bytes = conn.inputStream.use { it.readBytes() }
                    if (bytes.size > 44) {
                        dest.writeBytes(bytes)
                        markActive(base)
                        return System.currentTimeMillis() - t0
                    }
                } else {
                    conn.errorStream?.close()
                }
            } catch (e: Exception) {
                android.util.Log.w("NijiBridge", "tts fetch failed on $base: $e")
            } finally {
                conn.disconnect()
            }
        }
        return null
    }

    /** 手机端耗时埋点回传（失败静默；一次最多几十字节，不阻塞播放）。 */
    fun sendTiming(context: Context, turnId: String, payload: JSONObject): Boolean {
        val headers = mapOf("Content-Type" to "application/json; charset=utf-8") +
            authHeaders(context) +
            if (turnId.isNotBlank()) mapOf("X-Niji-Turn" to turnId) else emptyMap()
        val body = payload.toString().toByteArray(StandardCharsets.UTF_8)
        for (base in candidateBases(context)) {
            val conn = open("$base/v1/timing", "POST", headers)
            try {
                conn.connectTimeout = 2_000
                conn.readTimeout = 4_000
                conn.doOutput = true
                conn.outputStream.use { it.write(body) }
                if (conn.responseCode in 200..299) {
                    markActive(base)
                    return true
                }
            } catch (_: Exception) {
            } finally {
                conn.disconnect()
            }
        }
        return false
    }

    /** 通用 GET 文本（带 token、候选轮询、sticky）。 */
    private fun getTextSync(context: Context, pathAndQuery: String, timeoutMs: Int = 15_000): Pair<String?, String?> {
        for (base in candidateBases(context)) {
            val conn = open("$base$pathAndQuery", "GET", authHeaders(context))
            try {
                conn.connectTimeout = 5_000
                conn.readTimeout = timeoutMs
                if (conn.responseCode in 200..299) {
                    markActive(base)
                    return conn.inputStream.bufferedReader().use(BufferedReader::readText) to null
                }
                android.util.Log.w("NijiBridge", "GET $pathAndQuery HTTP ${conn.responseCode} on $base")
            } catch (e: Exception) {
                android.util.Log.w("NijiBridge", "GET $pathAndQuery unreachable on $base", e)
            } finally {
                conn.disconnect()
            }
        }
        return null to "PC 不可达"
    }

    /** GET /v1/inbox → 收藏知识库列表 JSON 字符串。 */
    fun inboxListSync(context: Context, limit: Int = 100): Pair<String?, String?> =
        getTextSync(context, "/v1/inbox?limit=$limit")

    /** GET /v1/knowledge → 工作台正式知识库列表（canonical knowledge/，不含手机收藏）。 */
    fun knowledgeListSync(context: Context, limit: Int = 300): Pair<String?, String?> =
        getTextSync(context, "/v1/knowledge?limit=$limit", 20_000)

    /** GET /v1/knowledge/item?id=knowledge/... → 某篇工作台知识详情（元数据 + Markdown 正文）。 */
    fun knowledgeItemSync(context: Context, id: String): Pair<String?, String?> =
        getTextSync(context, "/v1/knowledge/item?id=" + java.net.URLEncoder.encode(id, "UTF-8"), 20_000)

    /** GET /v1/knowledge/asset?path=... → 工作台知识图片字节。 */
    fun knowledgeAssetSync(context: Context, path: String): ByteArray? {
        val encoded = java.net.URLEncoder.encode(path, "UTF-8")
        for (base in candidateBases(context)) {
            val conn = open("$base/v1/knowledge/asset?path=$encoded", "GET", authHeaders(context))
            try {
                conn.connectTimeout = 5_000
                conn.readTimeout = 20_000
                if (conn.responseCode in 200..299) {
                    markActive(base)
                    return conn.inputStream.use { it.readBytes() }
                }
            } catch (e: Exception) {
                android.util.Log.w("NijiBridge", "knowledge asset failed on $base", e)
            } finally {
                conn.disconnect()
            }
        }
        return null
    }

    /** GET /v1/world/status → PC Open Worlddive world 状态（bridge 代理 :8787/api/health）。 */
    fun worldStatusSync(context: Context): Pair<String?, String?> =
        getTextSync(context, "/v1/world/status", 6_000)

    /** GET /v1/inbox/item?id=... → 某条收藏详情 JSON（原文 + 飞书笔记）。 */
    fun inboxItemSync(context: Context, id: String): Pair<String?, String?> =
        getTextSync(context, "/v1/inbox/item?id=" + java.net.URLEncoder.encode(id, "UTF-8"))

    /** GET /v1/inbox/asset?path=... → 图片字节。 */
    fun inboxAssetSync(context: Context, path: String): ByteArray? {
        val encoded = java.net.URLEncoder.encode(path, "UTF-8")
        for (base in candidateBases(context)) {
            val conn = open("$base/v1/inbox/asset?path=$encoded", "GET", authHeaders(context))
            try {
                conn.connectTimeout = 5_000
                conn.readTimeout = 20_000
                if (conn.responseCode in 200..299) {
                    markActive(base)
                    return conn.inputStream.use { it.readBytes() }
                }
            } catch (e: Exception) {
                android.util.Log.w("NijiBridge", "asset failed on $base", e)
            } finally {
                conn.disconnect()
            }
        }
        return null
    }

    /** GET /v1/attachment?path=... — 取 PC 上已上传附件/草图字节（气泡里渲染缩略图/文件图标用）。 */
    fun fetchAttachmentSync(context: Context, relPath: String): ByteArray? {
        if (relPath.isBlank()) return null
        val enc = java.net.URLEncoder.encode(relPath, "UTF-8")
        for (base in candidateBases(context)) {
            val conn = open("$base/v1/attachment?path=$enc", "GET", authHeaders(context))
            try {
                conn.connectTimeout = 5_000
                conn.readTimeout = 60_000
                if (conn.responseCode !in 200..299) {
                    conn.errorStream?.close()
                    continue
                }
                val bytes = conn.inputStream.use { it.readBytes() }
                if (bytes.isNotEmpty()) {
                    markActive(base)
                    return bytes
                }
            } catch (e: Exception) {
                android.util.Log.w("NijiBridge", "attachment fetch failed on $base: $e")
            } finally {
                conn.disconnect()
            }
        }
        return null
    }

    /** GET /v1/screenshot — 通过 PC bridge(adb) 截当前手机屏，返回 PNG 字节（失败 null）。 */
    fun screenshotPngSync(context: Context): ByteArray? {
        for (base in candidateBases(context)) {
            val conn = open("$base/v1/screenshot", "GET", authHeaders(context))
            try {
                conn.connectTimeout = 4_000
                conn.readTimeout = 25_000
                if (conn.responseCode !in 200..299) {
                    conn.errorStream?.close()
                    continue
                }
                val bytes = conn.inputStream.use { it.readBytes() }
                if (bytes.size > 1000 && bytes[0] == 0x89.toByte() && bytes[1] == 'P'.code.toByte()) {
                    markActive(base)
                    return bytes
                }
            } catch (e: Exception) {
                android.util.Log.w("NijiBridge", "screenshot failed on $base: $e")
            } finally {
                conn.disconnect()
            }
        }
        return null
    }

    /** POST /v1/upload — 上传任意附件字节（图片/视频/文件），返回仓库相对路径（失败 null）。 */
    fun uploadFileSync(context: Context, fileName: String, mime: String, bytes: ByteArray): String? {
        val encName = java.net.URLEncoder.encode(fileName, "UTF-8")
        val candidates = candidateBases(context)
        val hdrs = authHeaders(context)
        android.util.Log.i("NijiBridge", "upload start ${bytes.size}B candidates=$candidates")
        for (base in candidates) {
            val t0 = System.currentTimeMillis()
            try {
                val pair = runBlocking {
                    val resp = httpClient.post("$base/v1/upload") {
                        hdrs.forEach { (k, v) -> header(k, v) }
                        header("X-File-Name", encName)
                        header("X-File-Mime", mime)
                        contentType(ContentType.Application.OctetStream)
                        setBody(bytes)
                        timeout {
                            connectTimeoutMillis = 4_000
                            socketTimeoutMillis = 30_000
                            requestTimeoutMillis = 35_000
                        }
                    }
                    resp.status.value to resp.bodyAsText()
                }
                val code = pair.first
                if (code !in 200..299) {
                    android.util.Log.w("NijiBridge", "upload HTTP $code on $base (${System.currentTimeMillis()-t0}ms)")
                    continue
                }
                markActive(base)
                val path = JSONObject(pair.second).optString("path")
                android.util.Log.i("NijiBridge", "upload ok on $base in ${System.currentTimeMillis()-t0}ms path=$path")
                if (path.isNotBlank()) return path
            } catch (e: Exception) {
                android.util.Log.w("NijiBridge", "upload failed on $base in ${System.currentTimeMillis()-t0}ms: $e")
            }
        }
        return null
    }

    fun uploadSketchSync(context: Context, png: ByteArray): String? {
        val b64 = android.util.Base64.encodeToString(png, android.util.Base64.NO_WRAP)
        val body = org.json.JSONObject().put("image_b64", b64).toString()
        val hdrs = authHeaders(context)
        for (base in candidateBases(context)) {
            try {
                val pair = runBlocking {
                    val resp = httpClient.post("$base/v1/sketch") {
                        hdrs.forEach { (k, v) -> header(k, v) }
                        contentType(ContentType.Application.Json)
                        setBody(body)
                        timeout {
                            connectTimeoutMillis = 5_000
                            socketTimeoutMillis = 25_000
                            requestTimeoutMillis = 30_000
                        }
                    }
                    resp.status.value to resp.bodyAsText()
                }
                if (pair.first !in 200..299) continue
                markActive(base)
                val path = JSONObject(pair.second).optString("path")
                return path.ifBlank { null }
            } catch (e: Exception) {
                android.util.Log.w("NijiBridge", "sketch upload failed on $base", e)
            }
        }
        return null
    }

    /** GET /v1/health 探活（阻塞，IO 线程调用）；候选轮询 + sticky，全失败清 sticky 以便下次重新选路。 */
    fun healthSync(context: Context): Boolean {
        for (base in candidateBases(context)) {
            val conn = open("$base/v1/health", "GET", authHeaders(context))
            try {
                conn.connectTimeout = 2_000
                conn.readTimeout = 2_500
                if (conn.responseCode in 200..299) {
                    markActive(base)
                    return true
                }
            } catch (_: Exception) {
            } finally {
                conn.disconnect()
            }
        }
        activeHealthy = false
        activeBase = null
        return false
    }

    /**
     * POST /v1/shot — 请求 PC 用 adb 截当前手机屏（滚动采集逐屏调用）。
     * 返回仓库相对图片路径（knowledge/inbox/raw/assets/...png），失败 null。
     */
    fun screenshotSync(context: Context): String? {
        for (base in candidateBases(context)) {
            val conn = open(
                "$base/v1/shot",
                "POST",
                mapOf("Content-Type" to "application/json; charset=utf-8") + authHeaders(context),
            )
            try {
                conn.connectTimeout = 5_000
                conn.readTimeout = 20_000
                conn.doOutput = true
                conn.outputStream.use { it.write("{}".toByteArray(StandardCharsets.UTF_8)) }
                if (conn.responseCode !in 200..299) continue
                markActive(base)
                val body = conn.inputStream.bufferedReader().use(BufferedReader::readText)
                val img = JSONObject(body).optString("image")
                return img.ifBlank { null }
            } catch (e: Exception) {
                android.util.Log.w("NijiBridge", "shot failed on $base", e)
            } finally {
                conn.disconnect()
            }
        }
        return null
    }

    /**
     * POST /v1/collect — 收藏内容到 PC 知识库（原文落盘 + agent 异步整理）。
     * 阻塞式，调用方需在 IO dispatcher；返回 (server 响应, error)，不抛异常。
     */
    fun collectSync(
        context: Context, text: String, url: String, source: String,
        screenshot: Boolean = false, images: List<String> = emptyList(),
    ): Pair<String?, String?> {
        val body = org.json.JSONObject()
            .put("text", text.take(20_000))
            .put("url", url)
            .put("source", source)
            .put("screenshot", screenshot)
            .put("images", org.json.JSONArray(images))
            .toString()
        for (base in candidateBases(context)) {
            val conn = open(
                "$base/v1/collect",
                "POST",
                mapOf("Content-Type" to "application/json; charset=utf-8") + authHeaders(context),
            )
            try {
                conn.connectTimeout = 5_000
                conn.readTimeout = 20_000
                conn.doOutput = true
                conn.outputStream.use { it.write(body.toByteArray(StandardCharsets.UTF_8)) }
                if (conn.responseCode in 200..299) {
                    markActive(base)
                    return conn.inputStream.bufferedReader().use(BufferedReader::readText) to null
                }
                android.util.Log.w("NijiBridge", "collect HTTP ${conn.responseCode} on $base")
            } catch (e: Exception) {
                android.util.Log.w("NijiBridge", "collect unreachable on $base", e)
            } finally {
                conn.disconnect()
            }
        }
        return null to "PC 不可达（tailscale/局域网都不通）"
    }

    fun transcribeSync(context: Context, wav: java.io.File): Pair<String?, String?> {
        val bytes = runCatching { wav.readBytes() }.getOrNull()
            ?: return null to "录音文件读取失败"
        val hdrs = authHeaders(context)
        for (base in candidateBases(context)) {
            try {
                val pair = runBlocking {
                    val resp = httpClient.post("$base/v1/stt") {
                        hdrs.forEach { (k, v) -> header(k, v) }
                        contentType(ContentType.parse("audio/wav"))
                        setBody(bytes)
                        timeout {
                            connectTimeoutMillis = 5_000
                            socketTimeoutMillis = 30_000
                            requestTimeoutMillis = 35_000
                        }
                    }
                    resp.status.value to resp.bodyAsText()
                }
                if (pair.first !in 200..299) {
                    android.util.Log.w("NijiBridge", "stt HTTP ${pair.first} on $base: ${pair.second.take(120)}")
                    continue
                }
                markActive(base)
                val text = JSONObject(pair.second).optString("text").trim()
                return if (text.isEmpty()) null to "PC 未识别到语音" else text to null
            } catch (e: Exception) {
                android.util.Log.w("NijiBridge", "stt unreachable on $base", e)
            }
        }
        return null to "PC 转写不可达"
    }

    /**
     * Streams one reply. Safe to call from the main thread; callbacks are
     * invoked on the caller's dispatcher via [scope].
     */
    private class StreamCtx(var seq: Int = 0, var finalText: String? = null)

    private const val RES_UNREACHABLE = 0
    private const val RES_HANDLED = 1
    private const val RES_DISCONNECTED = 2
    private const val RES_NO_TURN = 3

    fun chat(
        scope: CoroutineScope,
        context: Context,
        text: String,
        onDelta: (String) -> Unit,
        onDone: (String) -> Unit,
        onError: (String) -> Unit,
        onToolCall: (String) -> Unit = {},
        onNotice: (String, String) -> Unit = { _, _ -> },
        turnId: String = "",
        sessionId: String = "",
        onSessionAssigned: (String) -> Unit = {},
    ) {
        val appContext = context.applicationContext
        // A request hung on a dead network must not block the bubble forever.
        if (busy.get() && System.currentTimeMillis() - busySinceMs > BUSY_STALE_MS) {
            busy.set(false)
        }
        if (!busy.compareAndSet(false, true)) {
            onError("霓霓还在回复上一条…")
            return
        }
        busySinceMs = System.currentTimeMillis()
        cancelRequested = false
        android.util.Log.i("NijiBridge", "chat start: ${text.take(30)}")
        val ctx = StreamCtx()
        scope.launch(Dispatchers.IO) {
            var handled = false
            var lastNoticeAt = 0L
            try {
                // 断线可续：PC 端已把 turn 与连接解耦；手机端断线时自动 attach 续传，
                // 完全连不上则保留这条消息周期重试（重连后自动发出去），不再直接丢。
                while (!cancelRequested) {
                    for (base in candidateBases(appContext)) {
                        if (cancelRequested) break
                        val r = runStream(appContext, base, text, onDelta, onDone, onError, onToolCall, onNotice,
                            turnId, sessionId, onSessionAssigned, attach = false, ctx = ctx)
                        when (r) {
                            RES_HANDLED -> {
                                markActive(base)
                                handled = true
                                break
                            }
                            RES_DISCONNECTED -> {
                                markActive(base)
                                android.util.Log.w("NijiBridge", "stream dropped, attach-resume from seq=${ctx.seq}")
                                when (resumeAttach(appContext, text, turnId, sessionId, onSessionAssigned,
                                        onDelta, onDone, onError, onToolCall, onNotice, ctx)) {
                                    RES_HANDLED -> {
                                        handled = true
                                        break
                                    }
                                    RES_NO_TURN -> {
                                        // 后台没有这个 turn 了（已完成确认或 PC 重启丢状态）：
                                        // 若已收到过 done 文本直接收尾，否则从头发一遍（同 turnId 幂等）
                                        if (ctx.finalText != null) {
                                            onDone(ctx.finalText ?: "")
                                            handled = true
                                            break
                                        }
                                        ctx.seq = 0
                                        ctx.finalText = null
                                    }
                                    else -> { /* 续传期间仍不可达：回到外层重试 */ }
                                }
                                if (handled) break
                            }
                            else -> android.util.Log.w("NijiBridge", "chat base unreachable: $base")
                        }
                    }
                    if (handled || cancelRequested) break
                    val now = System.currentTimeMillis()
                    if (now - lastNoticeAt > 15_000) {
                        lastNoticeAt = now
                        onNotice("连接断了，这条消息我先记着，重连后自动续上…", "")
                    }
                    kotlinx.coroutines.delay(2_000)
                }
                if (!handled && !cancelRequested) onError("PC 不可达（tailscale/局域网都不通）")
                android.util.Log.i("NijiBridge", "chat finished handled=$handled")
            } catch (t: Throwable) {
                android.util.Log.e("NijiBridge", "chat failed", t)
                onError(t.message ?: t.javaClass.simpleName)
            } finally {
                busy.set(false)
            }
        }
    }

    /** 断流后续传：反复尝试 /v1/chat/attach，直到拿到收尾事件或用户取消。 */
    private suspend fun resumeAttach(
        context: Context,
        text: String,
        turnId: String,
        sessionId: String,
        onSessionAssigned: (String) -> Unit,
        onDelta: (String) -> Unit,
        onDone: (String) -> Unit,
        onError: (String) -> Unit,
        onToolCall: (String) -> Unit,
        onNotice: (String, String) -> Unit,
        ctx: StreamCtx,
    ): Int {
        var round = 0
        while (!cancelRequested) {
            round++
            for (base in candidateBases(context)) {
                if (cancelRequested) return RES_HANDLED
                val r = runStream(context, base, text, onDelta, onDone, onError, onToolCall, onNotice,
                    turnId, sessionId, onSessionAssigned, attach = true, ctx = ctx)
                when (r) {
                    RES_HANDLED -> {
                        markActive(base)
                        return RES_HANDLED
                    }
                    RES_NO_TURN -> {
                        if (ctx.finalText != null) {
                            onDone(ctx.finalText ?: "")
                            return RES_HANDLED
                        }
                        return RES_NO_TURN
                    }
                    RES_DISCONNECTED -> { /* 又断：继续重试 */ }
                    else -> { /* 这个 base 不可达，换下一个 */ }
                }
            }
            kotlinx.coroutines.delay(if (round <= 3) 1_000 else 2_000)
        }
        return RES_HANDLED
    }

    /** 在指定 base 上跑一轮对话或续传。
     *  返回 RES_HANDLED=已收尾（成功或报错）；RES_UNREACHABLE=连接层失败（换候选）；
     *  RES_DISCONNECTED=已开始响应后断流（调用方 attach 续传）；RES_NO_TURN=attach 时无此 turn。 */
    private fun runStream(
        context: Context,
        base: String,
        text: String,
        onDelta: (String) -> Unit,
        onDone: (String) -> Unit,
        onError: (String) -> Unit,
        onToolCall: (String) -> Unit,
        onNotice: (String, String) -> Unit = { _, _ -> },
        turnId: String = "",
        sessionOverride: String = "",
        onSessionAssigned: (String) -> Unit = {},
        attach: Boolean = false,
        ctx: StreamCtx = StreamCtx(),
    ): Int {
        var session = sessionOverride.trim()
        if (session.isBlank()) {
            session = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .getString(KEY_SESSION, "").orEmpty()
        }
        if (session.isBlank()) {
            val created = createSession(context, base)
            if (created.isNullOrBlank()) return RES_UNREACHABLE
            session = created
            onSessionAssigned(session)
        }

        val path = if (attach) "/v1/chat/attach" else "/v1/chat/stream"
        val conn = open(
            "$base$path",
            "POST",
            mapOf(
                "Content-Type" to "application/json; charset=utf-8",
                "Accept" to "text/event-stream",
            ) + authHeaders(context) +
                if (turnId.isNotBlank()) mapOf("X-Niji-Turn" to turnId) else emptyMap(),
        )
        activeConn = conn
        @Suppress("UNUSED_VARIABLE")
        var gotResponse = false
        try {
            val local = isLocalBase(base)
            conn.connectTimeout = if (local) LOCAL_PROBE_CONNECT_MS else 4_000
            // 先给响应头一个短超时：Tailscale 半死/断流时别卡 300s；响应后靠 5s 心跳重置读超时
            conn.readTimeout = if (local) LOCAL_PROBE_READ_MS else 15_000
            conn.doOutput = true
            val grantsArray = org.json.JSONArray()
            toolGrants(context).sorted().forEach { grantsArray.put(it) }
            val body = JSONObject()
                .put("session_id", session)
                .put("character", currentCharacter(context))
            if (attach) {
                body.put("turn", turnId)
                body.put("from", ctx.seq)
            } else {
                body.put("text", text)
                body.put("tool_grants", grantsArray)
            }
            conn.outputStream.use { it.write(body.toString().toByteArray(StandardCharsets.UTF_8)) }
            if (conn.responseCode !in 200..299) {
                gotResponse = true
                val err = conn.errorStream?.bufferedReader()?.use(BufferedReader::readText).orEmpty()
                if (attach) {
                    android.util.Log.i("NijiBridge", "attach HTTP ${conn.responseCode}: ${err.take(120)}")
                    return if (conn.responseCode == 404) RES_NO_TURN else RES_UNREACHABLE
                }
                // A stale bridge session id is the common failure — drop and retry once.
                if (conn.responseCode == 404) {
                    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                        .remove(KEY_SESSION).apply()
                    onSessionAssigned("")
                }
                android.util.Log.e("NijiBridge", "stream HTTP ${conn.responseCode}: ${err.take(200)}")
                onError("HTTP ${conn.responseCode}: ${err.take(120)}")
                return RES_HANDLED
            }
            gotResponse = true
            // bridge 静默期每 5s 发 SSE heartbeat；25s 无任何行说明隧道已断，快速续传
            conn.readTimeout = 25_000
            var sawDoneFrame = false
            BufferedReader(InputStreamReader(conn.inputStream, StandardCharsets.UTF_8)).use { reader ->
                while (true) {
                    val line = reader.readLine() ?: break
                    if (!line.startsWith("data:")) continue
                    val payload = line.removePrefix("data:").trim()
                    if (payload == "[DONE]") {
                        sawDoneFrame = true
                        break
                    }
                    if (cancelRequested) return RES_HANDLED
                    if (payload.isEmpty()) continue
                    val obj = runCatching { JSONObject(payload) }.getOrNull() ?: continue
                    when (obj.optString("type")) {
                        "delta" -> {
                            ctx.seq++
                            val delta = obj.optString("text")
                            if (delta.isNotEmpty()) onDelta(delta)
                        }

                        "done" -> {
                            ctx.seq++
                            ctx.finalText = obj.optString("text").orEmpty()
                        }

                        "notice" -> {
                            ctx.seq++
                            val notice = obj.optString("text")
                            val reason = obj.optString("reason")
                            if (notice.isNotBlank()) onNotice(notice, reason)
                        }

                        // 心跳证明「agent 还活着」，重置无心跳计时；心跳不计入事件序号
                        "heartbeat", "tool_result" -> {
                            if (obj.optString("type") == "tool_result") ctx.seq++
                            ChatHub.setAgentState("heartbeat")
                        }

                        "tool_call" -> {
                            ctx.seq++
                            ChatHub.setAgentState("heartbeat")
                            val name = obj.optString("name")
                            val input = obj.optJSONObject("input")
                            val label = formatToolLabel(name, input)
                            if (label.isNotBlank()) onToolCall(label)
                        }

                        "error" -> {
                            ctx.seq++
                            onError(obj.optString("message", "bridge 错误"))
                            return RES_HANDLED
                        }
                    }
                }
            }
            if (sawDoneFrame) {
                onDone(ctx.finalText ?: "")
                return RES_HANDLED
            }
            if (cancelRequested) return RES_HANDLED
            // 没等到 [DONE] 就 EOF：按断流处理，交给上层续传
            activeHealthy = false
            return RES_DISCONNECTED
        } catch (e: java.io.IOException) {
            if (cancelRequested) return RES_HANDLED
            if (gotResponse) {
                // 已开始响应后断流：不换候选重发正文（防重复），改为 attach 续传
                activeHealthy = false
                activeBase = null
                android.util.Log.w("NijiBridge", "stream interrupted (attach=$attach): ${e.message ?: "IO"}")
                return RES_DISCONNECTED
            }
            markLocalDown(base)
            return RES_UNREACHABLE  // 连接层失败 → 换下一个候选
        } finally {
            if (activeConn === conn) activeConn = null
            conn.disconnect()
        }
    }

    /** 把 MCP 工具调用转成对话历史里折叠气泡的一行简短步骤。 */
    private fun formatToolLabel(name: String, input: JSONObject?): String {
        if (name.isBlank()) return ""
        val short = name.removePrefix("mcp__").replace("__", ".")
        val hint: String? = when {
            name.endsWith("screen_state") -> "查看屏幕"
            name.endsWith("tap") -> input?.optString("text")?.takeIf { it.isNotBlank() }
                ?.let { "点「${it.take(12)}」" } ?: "点击"
            name.endsWith("scroll_screen") -> "滑动"
            name.endsWith("take_screenshot") -> "截图"
            name.endsWith("workflow_automation") -> input?.optString("workflow_name")
                ?.takeIf { it.isNotBlank() }?.let { "流程 ${it.take(16)}" }
            name.endsWith("shell") -> input?.optString("command")?.takeIf { it.isNotBlank() }
                ?.let { "shell ${it.take(20)}" }
            name.endsWith("launch_app") -> (input?.optString("package_name")?.takeIf { it.isNotBlank() }
                ?: input?.optString("app_name")?.takeIf { it.isNotBlank() })?.let { "打开 ${it.take(16)}" }
            name.endsWith("phone_skill") -> (input?.optString("name")?.takeIf { it.isNotBlank() }
                ?: input?.optString("query")?.takeIf { it.isNotBlank() }?.take(12))?.let { "子技能 $it" }
            name.endsWith("read_file") -> input?.optString("path")?.substringAfterLast('/')
                ?.takeIf { it.isNotBlank() }?.let { "读 ${it.take(20)}" }
            name.endsWith("notify_queue") -> input?.optString("action")?.takeIf { it.isNotBlank() }
                ?.let { "队列 $it" }
            name.endsWith("bubble_expression") -> input?.optString("expression")?.takeIf { it.isNotBlank() }
                ?.let { "表情 $it" }
            name.endsWith("bubble_chat") -> input?.optString("action")?.takeIf { it.isNotBlank() }
                ?.let { "气泡 $it" }
            name == "WebSearch" -> input?.optString("query")?.takeIf { it.isNotBlank() }?.let { "搜索 ${it.take(16)}" }
                ?: "联网搜索"
            name == "WebFetch" -> input?.optString("url")?.takeIf { it.isNotBlank() }?.let { "读网页 ${it.take(24)}" }
                ?: "读网页"
            name == "Agent" || name == "Task" -> input?.optString("description")?.takeIf { it.isNotBlank() }
                ?.let { "子代理 ${it.take(12)}" } ?: "子代理"
            name.endsWith("workspace") -> input?.optString("action")?.takeIf { it.isNotBlank() }
                ?.let { "工作区 $it" } ?: "工作区"
            name == "Bash" -> input?.optString("command")?.takeIf { it.isNotBlank() }?.let { "终端 ${it.take(20)}" } ?: "终端"
            name == "Read" -> input?.optString("file_path")?.substringAfterLast('/')?.let { "读 $it" } ?: "读文件"
            name == "Write" -> input?.optString("file_path")?.substringAfterLast('/')?.let { "写 $it" } ?: "写文件"
            name == "Edit" -> input?.optString("file_path")?.substringAfterLast('/')?.let { "改 $it" } ?: "编辑文件"
            name == "Glob" || name == "Grep" -> input?.optString("pattern")?.takeIf { it.isNotBlank() }?.let { "搜 ${it.take(16)}" } ?: "搜索文件"
            name == "Skill" -> input?.optString("skill")?.takeIf { it.isNotBlank() }?.let { "技能 ${it.take(20)}" } ?: "技能"
            name.endsWith("call_audio") -> input?.optString("action")?.takeIf { it.isNotBlank() }?.let { "通话语音 $it" } ?: "通话语音"
            name.endsWith("voice_record") -> input?.optString("action")?.takeIf { it.isNotBlank() }?.let { "录音 $it" } ?: "录音"
            name.endsWith("transcribe_audio") -> input?.optString("action")?.takeIf { it.isNotBlank() }?.let { "转写 $it" } ?: "转写"
            else -> null
        }
        return if (hint.isNullOrBlank()) short else "$short · $hint"
    }

    /** 中断当前流式响应/执行：断开流连接 + 通知 PC bridge cancel（默认取消所有活跃会话，含队列 worker）。 */
    fun cancel(context: Context, all: Boolean = true, sessionId: String = "") {
        val ctx = context.applicationContext
        cancelRequested = true
        runCatching { activeConn?.disconnect() }
        activeConn = null
        busy.set(false)
        var session = sessionId.trim()
        if (session.isBlank()) {
            session = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .getString(KEY_SESSION, "").orEmpty()
        }
        if (session.isBlank() && !all) return
        Thread {
            for (base in candidateBases(ctx)) {
                val conn = open(
                    "$base/v1/cancel", "POST",
                    mapOf("Content-Type" to "application/json; charset=utf-8") + authHeaders(ctx)
                )
                try {
                    conn.connectTimeout = 3_000
                    conn.readTimeout = 3_000
                    conn.doOutput = true
                    val body = JSONObject().put("session_id", session).put("all", all).toString()
                    conn.outputStream.use { it.write(body.toByteArray(StandardCharsets.UTF_8)) }
                    if (conn.responseCode in 200..299) {
                        markActive(base)
                        break
                    }
                } catch (_: Exception) {
                } finally {
                    conn.disconnect()
                }
            }
        }.start()
    }

    private fun createSession(context: Context, base: String): String? {
        val conn = open("$base/v1/sessions", "POST", mapOf("Content-Type" to "application/json; charset=utf-8") + authHeaders(context))
        val local = isLocalBase(base)
        return try {
            conn.connectTimeout = if (local) LOCAL_PROBE_CONNECT_MS else 10_000
            conn.readTimeout = if (local) LOCAL_PROBE_READ_MS else 15_000
            conn.doOutput = true
            val payload = JSONObject()
                .put("title", "Niji Phone")
                .put("character", currentCharacter(context))
                .toString()
            conn.outputStream.use { it.write(payload.toByteArray(StandardCharsets.UTF_8)) }
            if (conn.responseCode !in 200..299) return null
            val text = conn.inputStream.bufferedReader().use(BufferedReader::readText)
            val id = JSONObject(text).optString("id")
            if (id.isBlank()) null
            else {
                context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                    .putString(KEY_SESSION, id).apply()
                id
            }
        } catch (e: Exception) {
            android.util.Log.e("NijiBridge", "createSession failed", e)
            markLocalDown(base)
            null
        } finally {
            conn.disconnect()
        }
    }

    private fun open(address: String, method: String, headers: Map<String, String>): HttpURLConnection =
        (URL(address).openConnection(Proxy.NO_PROXY) as HttpURLConnection).apply {
            requestMethod = method
            headers.forEach { (k, v) -> setRequestProperty(k, v) }
            // funnel/Tailscale 会回收空闲连接，复用失效 keep-alive 会让 POST 卡到 readTimeout
            setRequestProperty("Connection", "close")
            useCaches = false
        }
}
