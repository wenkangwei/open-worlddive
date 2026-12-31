package com.pocketmcp.ui.screens

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.net.http.SslError
import android.util.Log
import android.webkit.RenderProcessGoneDetail
import android.webkit.SslErrorHandler
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import com.pocketmcp.bubble.NijiBridge
import com.pocketmcp.service.TsnetService
import com.pocketmcp.ui.theme.AppTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL

/**
 * World tab — Open Worlddive 世界。
 * 默认展示 PC 世界服务的像素地图页面（WebView 加载，经 update_server :8795 代理
 * world web + /api，手机端通过 tsnet 本地代理 127.0.0.1:18795 访问，不依赖 VPN App）；
 * 右上角可切到「列表」视图看居民状态 / 今日计划 / 反思 / 记忆流。
 */
@Composable
fun WorldScreen(modifier: Modifier = Modifier) {
    var mode by remember { mutableStateOf("world") }  // world | list
    val colors = AppTheme.colors

    Column(modifier = modifier.fillMaxSize()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp)
                .padding(top = 12.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column(Modifier.weight(1f)) {
                Text(
                    text = "World",
                    style = MaterialTheme.typography.headlineMedium,
                    fontWeight = FontWeight.Bold
                )
                Text(
                    text = "Open Worlddive · 虚拟世界",
                    fontSize = 12.sp,
                    color = colors.secondaryLabel
                )
            }
            TextButton(onClick = { mode = "world" }) {
                Text(
                    "像素世界",
                    fontWeight = if (mode == "world") FontWeight.Bold else FontWeight.Normal,
                    color = if (mode == "world") MaterialTheme.colorScheme.primary else colors.secondaryLabel
                )
            }
            TextButton(onClick = { mode = "list" }) {
                Text(
                    "列表",
                    fontWeight = if (mode == "list") FontWeight.Bold else FontWeight.Normal,
                    color = if (mode == "list") MaterialTheme.colorScheme.primary else colors.secondaryLabel
                )
            }
        }
        if (mode == "world") {
            WorldWebView(Modifier.weight(1f).fillMaxWidth())
        } else {
            WorldListView(
                Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 16.dp)
                    .padding(top = 8.dp, bottom = 24.dp)
            )
        }
    }
}

// ---------------------------------------------------------------- 像素世界 WebView
@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun WorldWebView(modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val colors = AppTheme.colors
    var pageUrl by remember { mutableStateOf<String?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var loading by remember { mutableStateOf(true) }
    var retryTick by remember { mutableStateOf(0) }
    var webView by remember { mutableStateOf<WebView?>(null) }
    var diag by remember { mutableStateOf<String?>(null) }
    var canGoBack by remember { mutableStateOf(false) }

    LaunchedEffect(retryTick) {
        loading = true
        error = null
        val base = withContext(Dispatchers.IO) { discoverWorldBase(context) }
        if (base == null) {
            error = "连不上世界服务（tsnet 代理 / Tailscale / 局域网都不可达）"
            pageUrl = null
        } else {
            pageUrl = "$base/?embed=1"
        }
        loading = false
    }

    DisposableEffect(Unit) {
        onDispose {
            runCatching { webView?.destroy() }
            webView = null
        }
    }

    // 预览/外链在同源 WebView 内打开后，系统返回键先回到业务线页面
    BackHandler(enabled = canGoBack) { webView?.goBack() }

    Box(modifier) {
        when {
            loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text("正在连接像素世界…", fontSize = 12.sp, color = colors.secondaryLabel)
            }
            error != null -> Column(
                Modifier.fillMaxSize().padding(24.dp),
                verticalArrangement = Arrangement.Center,
                horizontalAlignment = Alignment.CenterHorizontally
            ) {
                Text(error ?: "", fontSize = 12.sp, color = colors.secondaryLabel)
                TextButton(onClick = { retryTick++ }) { Text("重试") }
            }
            pageUrl != null -> {
                val target = pageUrl!!
                AndroidView(
                    modifier = Modifier.fillMaxSize(),
                    factory = { ctx ->
                        WebView(ctx).apply {
                            setBackgroundColor(android.graphics.Color.parseColor("#0b0f14"))
                            // beta.52 曾用 LAYER_TYPE_SOFTWARE 规避空白，但软件图层整页重绘在 2x 画布下只有 2fps；
                            // 空白根因是布局高度为 0（已修），恢复默认硬件加速渲染。
                            settings.javaScriptEnabled = true
                            settings.domStorageEnabled = true
                            settings.cacheMode = android.webkit.WebSettings.LOAD_DEFAULT
                            settings.useWideViewPort = true
                            settings.loadWithOverviewMode = true
                            settings.builtInZoomControls = true
                            settings.displayZoomControls = false
                            settings.setSupportZoom(true)
                            settings.mediaPlaybackRequiresUserGesture = false
                            webChromeClient = object : WebChromeClient() {
                                override fun onConsoleMessage(
                                    msg: android.webkit.ConsoleMessage?
                                ): Boolean {
                                    if (msg != null) {
                                        Log.i(TAG_WORLD, "console[${msg.messageLevel()}]: ${msg.message()} @${msg.lineNumber()}")
                                        if (msg.messageLevel() == android.webkit.ConsoleMessage.MessageLevel.ERROR) {
                                            diag = "JS错误: ${msg.message()?.take(80)}"
                                        }
                                    }
                                    return true
                                }
                            }
                            webViewClient = object : WebViewClient() {
                                override fun onPageStarted(view: WebView?, url: String?, favicon: Bitmap?) {
                                    diag = "加载中…"
                                }

                                override fun onPageFinished(view: WebView?, url: String?) {
                                    Log.i(TAG_WORLD, "page finished: $url")
                                    canGoBack = view?.canGoBack() == true
                                    fun collect(tag: String) {
                                        view?.evaluateJavascript(DIAG_JS) { raw ->
                                            val json = runCatching {
                                                val unquoted = org.json.JSONTokener(raw).nextValue() as? String ?: raw
                                                JSONObject(unquoted)
                                            }.getOrNull()
                                            val text = if (json != null) {
                                                val tb = json.optJSONArray("tb")
                                                val cv = json.optJSONArray("cv")
                                                val st = json.optJSONArray("st")
                                                val ly = json.optJSONArray("ly")
                                                fun pair(a: org.json.JSONArray?, i: Int = 0) =
                                                    if (a != null) "${a.optInt(i)}x${a.optInt(i + 1)}" else "无"
                                                "已加载[$tag] 视口${json.optInt("w")}x${json.optInt("h")} 布局${pair(ly, 1)} 舞台${pair(st)} 顶栏${pair(tb)} 画布${pair(cv)}/${if (cv != null) "${cv.optInt(2)}x${cv.optInt(3)}" else "无"} 时钟${json.optString("clock")} 居民${json.optString("agents")}"
                                            } else {
                                                "已加载（诊断解析失败: ${raw.take(60)}）"
                                            }
                                            Log.i(TAG_WORLD, "diag[$tag]: $text")
                                            diag = text
                                        }
                                    }
                                    collect("首次")
                                    view?.postDelayed({ collect("2.5s") }, 2500)
                                }

                                override fun onReceivedError(
                                    view: WebView?,
                                    request: WebResourceRequest?,
                                    err: WebResourceError?
                                ) {
                                    Log.w(TAG_WORLD, "resource error: ${request?.url} ${err?.description}")
                                    if (request?.isForMainFrame == true) {
                                        val desc = err?.description ?: "网络错误"
                                        error = "页面加载失败：$desc"
                                        diag = "主文档错误: $desc"
                                    }
                                }

                                override fun onReceivedHttpError(
                                    view: WebView?,
                                    request: WebResourceRequest?,
                                    errorResponse: WebResourceResponse?
                                ) {
                                    Log.w(TAG_WORLD, "http error: ${request?.url} ${errorResponse?.statusCode}")
                                    if (request?.isForMainFrame == true) {
                                        diag = "HTTP ${errorResponse?.statusCode} @ ${request.url}"
                                    }
                                }

                                override fun onRenderProcessGone(
                                    view: WebView?,
                                    detail: RenderProcessGoneDetail?
                                ): Boolean {
                                    Log.e(TAG_WORLD, "render process gone crash=${detail?.didCrash()}")
                                    diag = "WebView 渲染进程退出，点重试重新加载"
                                    return true
                                }

                                override fun onReceivedSslError(
                                    view: WebView?,
                                    handler: SslErrorHandler?,
                                    sslError: SslError?
                                ) {
                                    handler?.cancel()
                                }
                            }
                            loadUrl(target)
                            webView = this
                        }
                    },
                    update = { wv ->
                        // 只在首次空白时加载；不要在重组合时把 WebView 拽回首页，
                        // 否则点业务线里的预览链接会被 onPageStarted 触发的重组合强制跳回。
                        if (wv.url.isNullOrBlank()) {
                            wv.loadUrl(target)
                        }
                    }
                )
                // 诊断条只在异常时展示（正常诊断信息只写 logcat），点击可关闭；
                // 之前正常加载后也常驻半透明底栏，会遮住 agent 详情 / 通话页底部的按钮。
                val d = diag
                if (!d.isNullOrBlank() && isDiagProblem(d)) {
                    Text(
                        text = d,
                        fontSize = 9.5.sp,
                        color = colors.secondaryLabel,
                        modifier = Modifier
                            .align(Alignment.BottomCenter)
                            .fillMaxWidth()
                            .background(Color(0xCC0B0F14))
                            .clickable { diag = null }
                            .padding(horizontal = 8.dp, vertical = 3.dp)
                    )
                }
            }
        }
    }
}

private const val TAG_WORLD = "NijiWorld"

/** 判断诊断文本是否属于异常（正常成功信息不显示浮层，避免遮挡页面按钮）。 */
private fun isDiagProblem(d: String): Boolean =
    d.contains("错误") || d.contains("失败") || d.contains("退出") ||
        d.contains("HTTP ") || d.contains("连不上") || d.contains("不可达")
private const val DIAG_JS = """(function(){
  try {
    function rect(id){ var e=document.getElementById(id); if(!e) return null; var r=e.getBoundingClientRect(); return [Math.round(r.width),Math.round(r.height)]; }
    var cv = document.getElementById('world');
    var cr = cv ? cv.getBoundingClientRect() : null;
    var ld = document.getElementById('loading');
    return JSON.stringify({
      t: document.title || '',
      w: window.innerWidth || 0, h: window.innerHeight || 0,
      dpr: window.devicePixelRatio || 1,
      ly: rect('layout'), st: rect('stage'), tb: rect('topbar'),
      cv: cr ? [Math.round(cr.width), Math.round(cr.height), cv.width, cv.height] : null,
      clock: (document.getElementById('worldClock') || {}).textContent || '',
      agents: (document.getElementById('agentCount') || {}).textContent || '',
      embed: document.body.classList.contains('embed'),
      ld: ld ? (ld.textContent || '').slice(0, 20) : 'none'
    });
  } catch (e) { return 'ERR ' + e.message; }
})()"""

/** 依次探测可用的世界入口：tsnet 更新代理 → bridge 同机 :8795/:8787 → Tailscale → 局域网。 */
private fun discoverWorldBase(context: Context): String? {
    val candidates = LinkedHashSet<String>()
    if (TsnetService.isEnabled(context)) {
        val status = TsnetService.readStatus(context)
        if (status?.optString("state") == "running") {
            val local = status.optString("update_local").takeIf { it.isNotBlank() } ?: TsnetService.UPDATE_LOCAL
            candidates.add("http://$local")
        }
    }
    candidates.add("http://127.0.0.1:18795")
    val bridgeHost = runCatching { URI(NijiBridge.activeUrl(context)).host }.getOrNull()
    if (!bridgeHost.isNullOrBlank() && bridgeHost != "127.0.0.1") {
        candidates.add("http://$bridgeHost:8795")
        candidates.add("http://$bridgeHost:8787")
    }
    val customHost = runCatching { URI(NijiBridge.url(context)).host }.getOrNull()
    if (!customHost.isNullOrBlank() && customHost != "127.0.0.1") {
        candidates.add("http://$customHost:8795")
        candidates.add("http://$customHost:8787")
    }
    candidates.add("http://100.64.0.3:8795")
    candidates.add("http://100.64.0.3:8787")
    candidates.add("http://192.168.1.21:8795")
    candidates.add("http://192.168.1.21:8787")
    for (base in candidates) {
        if (probeWorld("$base/api/health")) return base
    }
    return null
}

private fun probeWorld(url: String): Boolean {
    return try {
        val conn = URL(url).openConnection() as HttpURLConnection
        conn.connectTimeout = 1200
        conn.readTimeout = 1500
        conn.requestMethod = "GET"
        conn.useCaches = false
        try {
            if (conn.responseCode != 200) {
                false
            } else {
                val text = conn.inputStream.bufferedReader().use { it.readText() }
                text.contains("\"ok\":true") || text.contains("\"ok\": true")
            }
        } finally {
            conn.disconnect()
        }
    } catch (_: Exception) {
        false
    }
}

// ---------------------------------------------------------------- 列表视图（快照）
@Composable
private fun WorldListView(modifier: Modifier = Modifier) {
    val context = LocalContext.current
    var data by remember { mutableStateOf<JSONObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var loading by remember { mutableStateOf(true) }
    var refreshTick by remember { mutableStateOf(0) }
    var expandedId by remember { mutableStateOf<String?>(null) }
    val colors = AppTheme.colors

    LaunchedEffect(refreshTick) {
        if (data == null) loading = true
        val (body, err) = withContext(Dispatchers.IO) { NijiBridge.worldStatusSync(context) }
        if (body.isNullOrBlank()) {
            error = err ?: "World 不可达"
        } else {
            runCatching { JSONObject(body) }
                .onSuccess { data = it; error = null }
                .onFailure { error = it.message ?: "解析失败" }
        }
        loading = false
    }

    LaunchedEffect(Unit) {
        while (true) {
            delay(8_000)
            refreshTick++
        }
    }

    Column(
        modifier = modifier,
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        val world = data?.optJSONObject("world")
        val brain = world?.optJSONObject("brain")
        val residents = world?.optJSONArray("residents").toObjects()
        val events = world?.optJSONArray("events").toObjects()

        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(18.dp))
                .background(colors.card)
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            val online = data?.optBoolean("ok") == true
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(
                    modifier = Modifier
                        .size(9.dp)
                        .clip(RoundedCornerShape(999.dp))
                        .background(if (online) Color(0xFF17E18A) else colors.secondaryLabel)
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    text = when {
                        loading -> "连接世界中…"
                        online -> "World 在线"
                        else -> "World 未连接"
                    },
                    fontSize = 13.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = MaterialTheme.colorScheme.onSurface
                )
                if (error != null && online) {
                    Spacer(Modifier.width(8.dp))
                    Text("刷新失败，显示上次数据", fontSize = 10.sp, color = colors.warning)
                }
            }
            when {
                loading -> Text("正在获取世界状态…", fontSize = 11.sp, color = colors.secondaryLabel)
                error != null && data == null -> Text(
                    "连接失败：$error",
                    fontSize = 11.sp,
                    color = colors.secondaryLabel
                )
                else -> {
                    val obj = data
                    if (obj != null) {
                        val clock = world?.optString("clock") ?: obj.optString("clock", "--")
                        val count = residents.size.takeIf { it > 0 } ?: obj.optInt("agents", 0)
                        Text(
                            text = "世界时间 ${clock.ifBlank { "--" }} · 居民 ${count} 位",
                            fontSize = 12.sp,
                            color = colors.secondaryLabel
                        )
                        val mode = brain?.optString("mode") ?: "off"
                        val modeLabel = when (mode) {
                            "llm" -> "LLM 大脑 · 已调用 ${brain?.optInt("calls", 0) ?: 0} 次"
                            "rule" -> "规则模式 · 模板计划 / 规则反思（不调 LLM）"
                            else -> "规则模式（大脑已关闭）"
                        }
                        Text(
                            text = modeLabel,
                            fontSize = 11.5.sp,
                            color = if (mode == "llm") colors.success else colors.secondaryLabel
                        )
                    }
                }
            }
            TextButton(onClick = { refreshTick++ }) { Text("刷新状态") }
        }

        if (residents.isNotEmpty()) {
            Text(
                text = "居民 · ${residents.size}",
                fontSize = 14.sp,
                fontWeight = FontWeight.SemiBold,
                color = MaterialTheme.colorScheme.onSurface
            )
            residents.forEach { res ->
                val rid = res.optString("id")
                ResidentCard(
                    res = res,
                    expanded = expandedId == rid,
                    onToggle = { expandedId = if (expandedId == rid) null else rid },
                    secondary = colors.secondaryLabel,
                    cardColor = colors.card,
                    separator = colors.separator
                )
            }
        }

        if (events.isNotEmpty() || world != null) {
            Text(
                text = "世界动态",
                fontSize = 14.sp,
                fontWeight = FontWeight.SemiBold,
                color = MaterialTheme.colorScheme.onSurface
            )
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(18.dp))
                    .background(colors.card)
                    .padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                if (events.isEmpty()) {
                    Text("暂无动态", fontSize = 11.5.sp, color = colors.secondaryLabel)
                } else {
                    events.reversed().take(8).forEach { e ->
                        val icon = e.optString("icon")
                        val clock = e.optString("clock")
                        val text = e.optString("text")
                        Row {
                            Text("$icon $clock", fontSize = 11.sp, color = colors.secondaryLabel)
                            Spacer(Modifier.width(6.dp))
                            Text(
                                text = text,
                                fontSize = 11.5.sp,
                                lineHeight = 17.sp,
                                color = MaterialTheme.colorScheme.onSurface,
                                modifier = Modifier.weight(1f)
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ResidentCard(
    res: JSONObject,
    expanded: Boolean,
    onToggle: () -> Unit,
    secondary: Color,
    cardColor: Color,
    separator: Color
) {
    val dotColor = remember(res.optString("color")) { parseHexColor(res.optString("color")) }
    val name = res.optString("name")
    val role = res.optString("role")
    val org = res.optString("org")
    val stateLabel = res.optString("state_label")
    val zone = res.optString("zone")
    val districtName = res.optString("district_name")
    val balance = res.optDouble("balance", 0.0)
    val bubble = res.optString("bubble").takeIf { it.isNotBlank() && it != "null" }
    val plan = res.optJSONObject("plan")
    val brain = res.optJSONObject("brain")
    val reflection = res.optString("reflection")
    val memory = res.optJSONArray("memory").toStrings()
    val dialogue = res.optJSONArray("dialogue").toObjects()

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(cardColor)
            .clickable(onClick = onToggle)
            .padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(5.dp)
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(
                modifier = Modifier
                    .size(10.dp)
                    .clip(RoundedCornerShape(999.dp))
                    .background(dotColor)
            )
            Spacer(Modifier.width(8.dp))
            Column(Modifier.weight(1f)) {
                Text(
                    text = name,
                    fontSize = 14.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = MaterialTheme.colorScheme.onSurface
                )
                Text(
                    text = "$role · $org",
                    fontSize = 11.sp,
                    color = secondary
                )
            }
            Column(horizontalAlignment = Alignment.End) {
                Text(
                    text = stateLabel.ifBlank { "--" },
                    fontSize = 11.5.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = MaterialTheme.colorScheme.onSurface
                )
                Text(
                    text = String.format("%.0f TKN", balance),
                    fontSize = 10.5.sp,
                    color = secondary
                )
            }
        }
        Text(
            text = listOf(districtName, zone).filter { it.isNotBlank() }.joinToString(" · "),
            fontSize = 11.sp,
            color = secondary
        )
        if (plan != null) {
            val act = plan.optString("activity")
            val bld = plan.optString("building").takeIf { it.isNotBlank() && it != "null" }
            val start = plan.optString("start")
            val end = plan.optString("end")
            val where = if (bld != null) " · $bld" else ""
            Text(
                text = "今日计划 $start–$end\n$act$where",
                fontSize = 11.5.sp,
                lineHeight = 16.sp,
                color = MaterialTheme.colorScheme.onSurface
            )
        }
        if (bubble != null) {
            Text(
                text = "“$bubble”",
                fontSize = 11.5.sp,
                color = secondary
            )
        }
        if (expanded) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(1.dp)
                    .background(separator)
            )
            Spacer(Modifier.height(2.dp))
            SectionLabel("反思", secondary)
            Text(
                text = reflection.ifBlank { "暂无反思" },
                fontSize = 11.5.sp,
                lineHeight = 17.sp,
                color = MaterialTheme.colorScheme.onSurface
            )
            SectionLabel("记忆流（近 ${memory.size} 条）", secondary)
            if (memory.isEmpty()) {
                Text("暂无记忆", fontSize = 11.5.sp, color = secondary)
            } else {
                memory.forEach { m ->
                    Text("· $m", fontSize = 11.5.sp, lineHeight = 17.sp, color = MaterialTheme.colorScheme.onSurface)
                }
            }
            if (dialogue.isNotEmpty()) {
                SectionLabel("最近对话", secondary)
                dialogue.forEach { ln ->
                    Text(
                        text = "${ln.optString("speaker")}：${ln.optString("text")}",
                        fontSize = 11.5.sp,
                        lineHeight = 17.sp,
                        color = MaterialTheme.colorScheme.onSurface
                    )
                }
            }
            if (brain != null) {
                SectionLabel("记忆大脑", secondary)
                Text(
                    text = "节点 ${brain.optInt("nodes")} · 想法 ${brain.optInt("thoughts")} · 深度 ${brain.optInt("depth")} · 计划来源 ${
                        when (brain.optString("plan_source")) {
                            "llm" -> "LLM"
                            "template" -> "模板"
                            "none" -> "未生成"
                            else -> brain.optString("plan_source")
                        }
                    }",
                    fontSize = 11.sp,
                    color = secondary
                )
            }
        } else {
            Text("点开查看反思 / 记忆流", fontSize = 10.sp, color = secondary)
        }
    }
}

@Composable
private fun SectionLabel(text: String, color: Color) {
    Text(text = text, fontSize = 10.5.sp, fontWeight = FontWeight.SemiBold, color = color)
}

private fun JSONArray?.toObjects(): List<JSONObject> {
    if (this == null) return emptyList()
    val out = ArrayList<JSONObject>(length())
    for (i in 0 until length()) {
        optJSONObject(i)?.let { out.add(it) }
    }
    return out
}

private fun JSONArray?.toStrings(): List<String> {
    if (this == null) return emptyList()
    val out = ArrayList<String>(length())
    for (i in 0 until length()) {
        val s = optString(i, "")
        if (s.isNotBlank()) out.add(s)
    }
    return out
}

private fun parseHexColor(hex: String): Color {
    return runCatching {
        Color(android.graphics.Color.parseColor(hex.ifBlank { "#888888" }))
    }.getOrDefault(Color(0xFF888888))
}
