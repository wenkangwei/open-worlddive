package com.pocketmcp.bubble

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Color
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.Gravity
import android.view.View
import android.webkit.JavascriptInterface
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.ImageView
import com.pocketmcp.R
import java.io.ByteArrayInputStream

/**
 * 交互模式角色视图：真实分层 Live2D 模型（PSD2Live 生成的 WebAssembly 运行时）。
 *
 * 资产位于 assets/characters/：player.html + p2l.js + p2l_runtime.wasm + models/<角色>.p2lrt。
 * 支持多角色切换（setCharacter）：霓霓 niji / 小柚 yuzu / 小葵 aoi / 澪 mio / 零 rei。
 * 通过 WebViewClient 拦截 https://niji.local/ 直接从 assets 提供文件，离线可用、无需网络。
 *
 * 健壮性：Android WebView 在切网络/后台恢复/低内存时可能丢失 WebGL 上下文或渲染进程，
 * 导致空白画布；这里用本地静态表情图兜底，并在 WebGL 丢失/加载失败/渲染进程销毁时自动重建 WebView。
 */
class InteractiveCharacterView(context: Context) : FrameLayout(context) {
    var onCharacterTap: (() -> Unit)? = null

    private val handler = Handler(Looper.getMainLooper())
    private var webView: WebView? = null
    private var loaded = false
    private var pageReady = false
    private var running = false
    private var pendingMood = "default"
    private var pendingSpeaking = false
    private var loadGen = 0
    private var retries = 0
    private var loadedFromData = false
    private var characterId = "niji"

    private val fallback = ImageView(context).apply {
        scaleType = ImageView.ScaleType.FIT_CENTER
        setBackgroundColor(Color.TRANSPARENT)
        visibility = View.VISIBLE
        contentDescription = "Niji Live2D fallback"
    }

    private inner class JsBridge {
        @JavascriptInterface
        fun onReady() {
            post {
                Log.i(TAG, "page ready")
                loadGen++
                pageReady = true
                loaded = true
                retries = 0
                fallback.visibility = View.GONE
                webView?.visibility = View.VISIBLE
                applyStateToPage()
            }
        }

        @JavascriptInterface
        fun onError(message: String?) {
            Log.e(TAG, "Live2D page error: $message")
            post {
                fallback.visibility = View.VISIBLE
                if (message?.contains("webglcontextlost", ignoreCase = true) == true) {
                    scheduleReload(500L)
                } else {
                    // 页面脚本异常/资源加载失败：显示静态表情兜底，稍后重试
                    webView?.visibility = View.INVISIBLE
                    scheduleReload(1500L)
                }
            }
        }

        @JavascriptInterface
        fun onCharacterTap(hit: String?) {
            post {
                if (!pageReady) {
                    // 兜底图状态下点角色也允许重试加载
                    scheduleReload(100L)
                } else {
                    onCharacterTap?.invoke()
                }
            }
        }
    }

    init {
        setBackgroundColor(Color.TRANSPARENT)
        setWillNotDraw(true)
        characterId = NijiBridge.currentCharacter(context)
        fallback.setImageResource(moodRes("default"))
        addView(fallback, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
    }

    /** 切换角色模型：重新加载 player.html?model=<id>；同角色调用无副作用。 */
    fun setCharacter(id: String) {
        val safe = if (id in NijiBridge.CHARACTER_IDS) id else "niji"
        if (safe == characterId) return
        characterId = safe
        fallback.setImageResource(moodRes(pendingMood))
        if (!loaded) return
        pageReady = false
        retries = 0
        loadedFromData = false
        fallback.visibility = View.VISIBLE
        loadPage()
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun ensureWebView(): WebView {
        webView?.let { return it }
        val wv = WebView(context).apply {
            setBackgroundColor(Color.TRANSPARENT)
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = false
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.setSupportZoom(false)
            settings.builtInZoomControls = false
            settings.displayZoomControls = false
            settings.mediaPlaybackRequiresUserGesture = false
            settings.cacheMode = WebSettings.LOAD_NO_CACHE
            settings.useWideViewPort = true
            settings.loadWithOverviewMode = true
            webViewClient = object : WebViewClient() {
                override fun shouldInterceptRequest(
                    view: WebView,
                    request: WebResourceRequest
                ): WebResourceResponse? {
                    val uri = request.url ?: return null
                    if (uri.host != ASSET_HOST) return null
                    return serveAsset(uri.path.orEmpty())
                }

                override fun onPageFinished(view: WebView, url: String?) {
                    Log.i(TAG, "page finished: $url ready=$pageReady")
                }

                override fun onReceivedError(
                    view: WebView,
                    request: WebResourceRequest,
                    error: WebResourceError
                ) {
                    Log.w(TAG, "web resource error: ${request.url} ${error.errorCode} ${error.description}")
                    if (request.isForMainFrame) {
                        post {
                            fallback.visibility = View.VISIBLE
                            webView?.visibility = View.INVISIBLE
                            if (!loadedFromData) {
                                fallbackLoadFromAssets()
                            } else {
                                scheduleReload(2000L)
                            }
                        }
                    }
                }

                override fun onReceivedHttpError(
                    view: WebView,
                    request: WebResourceRequest,
                    errorResponse: WebResourceResponse
                ) {
                    Log.w(TAG, "http error: ${request.url} ${errorResponse.statusCode}")
                }

                override fun onRenderProcessGone(
                    view: WebView,
                    detail: RenderProcessGoneDetail?
                ): Boolean {
                    Log.e(TAG, "render process gone didCrash=${detail?.didCrash()}")
                    post {
                        fallback.visibility = View.VISIBLE
                        handleRenderProcessGone()
                    }
                    return true
                }
            }
            webChromeClient = object : WebChromeClient() {
                override fun onConsoleMessage(
                    consoleMessage: android.webkit.ConsoleMessage
                ): Boolean {
                    Log.i(TAG, "console[${consoleMessage.messageLevel()}]: ${consoleMessage.message()}")
                    return true
                }
            }
            addJavascriptInterface(JsBridge(), "NijiHost")
        }
        // WebView 放在 fallback 下面：加载期间/失败时由本地表情图盖住，不会露出白屏
        addView(wv, 0, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        webView = wv
        return wv
    }

    private fun serveAsset(path: String): WebResourceResponse {
        val requested = path.trimStart('/')
        val normalized = when {
            requested == "" || requested == "player.html" -> "characters/player.html"
            requested == "p2l.js" -> "characters/p2l.js"
            requested == "p2l_runtime.wasm" -> "characters/p2l_runtime.wasm"
            else -> "characters/$requested"
        }
        val isModel = normalized.startsWith("characters/models/") && normalized.endsWith(".p2lrt") &&
            normalized.removePrefix("characters/models/").removeSuffix(".p2lrt") in NijiBridge.CHARACTER_IDS
        val allowed = normalized == "characters/player.html" || normalized == "characters/p2l.js" ||
            normalized == "characters/p2l_runtime.wasm" || isModel
        if (!allowed) {
            Log.w(TAG, "asset not allowed: $path")
            return WebResourceResponse("text/plain", "utf-8", 404, "Not Found", emptyMap(),
                ByteArrayInputStream(ByteArray(0)))
        }
        val mime = when {
            normalized.endsWith(".html") -> "text/html"
            normalized.endsWith(".js") -> "text/javascript"
            normalized.endsWith(".wasm") -> "application/wasm"
            else -> "application/octet-stream"
        }
        val encoding = if (normalized.endsWith(".html") || normalized.endsWith(".js")) "utf-8" else null
        return try {
            val stream = context.assets.open(normalized)
            val headers = mapOf(
                "Cache-Control" to "no-store",
                "Access-Control-Allow-Origin" to "*"
            )
            WebResourceResponse(mime, encoding, 200, "OK", headers, stream)
        } catch (e: Exception) {
            Log.e(TAG, "asset open failed: $normalized", e)
            WebResourceResponse("text/plain", "utf-8", 404, "Not Found", emptyMap(),
                ByteArrayInputStream(ByteArray(0)))
        }
    }

    private fun loadPage() {
        pageReady = false
        fallback.visibility = View.VISIBLE
        loadedFromData = false
        val wv = ensureWebView()
        wv.visibility = View.VISIBLE
        loadGen++
        val gen = loadGen
        Log.i(TAG, "load page gen=$gen")
        runCatching { wv.loadUrl("https://$ASSET_HOST/player.html?t=${System.currentTimeMillis()}&model=$characterId") }
            .onFailure { e ->
                Log.e(TAG, "webview load failed", e)
                fallback.visibility = View.VISIBLE
                scheduleReload(1500L)
            }
        handler.postDelayed({
            if (gen == loadGen && !pageReady) {
                Log.w(TAG, "page load timeout gen=$gen data=$loadedFromData retries=$retries")
                if (!loadedFromData) {
                    fallbackLoadFromAssets()
                } else {
                    webView?.visibility = View.INVISIBLE
                    fallback.visibility = View.VISIBLE
                    scheduleReload(2500L)
                }
            }
        }, 8000L)
    }

    /** 主文档走 https 拦截失败时的兜底：直接用本地 assets HTML 内容加载，子资源仍由 intercept 提供。 */
    private fun fallbackLoadFromAssets() {
        if (loadedFromData) {
            scheduleReload(2000L)
            return
        }
        loadedFromData = true
        loadGen++
        val gen = loadGen
        Log.i(TAG, "fallback loadDataWithBaseURL gen=$gen")
        val html = runCatching {
            context.assets.open("characters/player.html").bufferedReader(Charsets.UTF_8).use { it.readText() }
        }.getOrNull()
        if (html == null) {
            fallback.visibility = View.VISIBLE
            scheduleReload(2000L)
            return
        }
        val wv = ensureWebView()
        wv.visibility = View.VISIBLE
        wv.loadDataWithBaseURL("https://$ASSET_HOST/?model=$characterId", html, "text/html", "utf-8", null)
        handler.postDelayed({
            if (gen == loadGen && !pageReady) {
                Log.w(TAG, "fallback loadData timeout")
                wv.visibility = View.INVISIBLE
                fallback.visibility = View.VISIBLE
                scheduleReload(3000L)
            }
        }, 8000L)
    }

    private fun scheduleReload(delayMs: Long) {
        if (!running && visibility != View.VISIBLE) return
        fallback.visibility = View.VISIBLE
        retries++
        val cappedDelay = if (retries > 4) 10_000L else delayMs
        Log.i(TAG, "schedule reload in ${cappedDelay}ms retries=$retries")
        handler.postDelayed({
            if (visibility == View.VISIBLE && webView != null) {
                if (pageReady) return@postDelayed
                reloadExistingWebView()
            }
        }, cappedDelay)
    }

    private fun reloadExistingWebView() {
        if (visibility != View.VISIBLE) return
        pageReady = false
        fallback.visibility = View.VISIBLE
        val wv = webView
        if (wv == null) {
            loaded = false
            ensureLoaded()
            return
        }
        wv.visibility = View.VISIBLE
        runCatching { wv.onResume() }
        loadPage()
    }

    private fun handleRenderProcessGone() {
        val old = webView
        webView = null
        loaded = false
        pageReady = false
        running = false
        loadedFromData = false
        if (old != null) {
            runCatching { removeView(old) }
            runCatching { old.destroy() }
        }
        fallback.visibility = View.VISIBLE
        retries++
        val delay = if (retries > 4) 10_000L else 1200L
        handler.postDelayed({
            if (visibility == View.VISIBLE) {
                running = false
                start()
            }
        }, delay)
    }

    private fun ensureLoaded() {
        if (loaded) return
        loaded = true
        try {
            ensureWebView()
            loadPage()
        } catch (e: Exception) {
            Log.e(TAG, "webview init failed", e)
            loaded = false
            fallback.visibility = View.VISIBLE
            scheduleReload(2000L)
        }
    }

    fun start() {
        if (running || visibility != View.VISIBLE) return
        running = true
        ensureLoaded()
        runCatching { webView?.onResume() }
    }

    fun stop() {
        running = false
        runCatching { webView?.onPause() }
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        if (visibility == View.VISIBLE) start()
    }

    override fun onDetachedFromWindow() {
        stop()
        super.onDetachedFromWindow()
    }

    override fun onWindowVisibilityChanged(visibility: Int) {
        super.onWindowVisibilityChanged(visibility)
        if (visibility == View.VISIBLE) {
            if (this.visibility == View.VISIBLE) start()
        } else {
            stop()
        }
    }

    override fun setVisibility(visibility: Int) {
        super.setVisibility(visibility)
        if (visibility == View.VISIBLE) start() else stop()
    }

    /** 跟随 agent 表情状态切换 Live2D 表情/动作。 */
    fun setMood(state: String) {
        pendingMood = state
        fallback.setImageResource(moodRes(state))
        val safe = if (state.all { it.isLetterOrDigit() || it == '_' || it == '-' }) state else "default"
        eval("window.NijiPlayer && window.NijiPlayer.setMood('$safe')")
    }

    /** AI 语音播放时开口说话（外部音频振幅驱动口型）。 */
    fun setSpeaking(speaking: Boolean) {
        pendingSpeaking = speaking
        eval("window.NijiPlayer && window.NijiPlayer.setSpeaking(${if (speaking) "true" else "false"})")
    }

    /** Android 侧从 TTS WAV 振幅包络算出的 0..1 口型开合。 */
    fun setMouth(level: Float) {
        val v = level.coerceIn(0f, 1f)
        val text = String.format(java.util.Locale.US, "%.3f", v)
        eval("window.NijiPlayer && window.NijiPlayer.setMouth($text)")
    }

    private fun applyStateToPage() {
        val safe = if (pendingMood.all { it.isLetterOrDigit() || it == '_' || it == '-' }) pendingMood else "default"
        eval("window.NijiPlayer && window.NijiPlayer.setMood('$safe')")
        eval("window.NijiPlayer && window.NijiPlayer.setSpeaking(${if (pendingSpeaking) "true" else "false"})")
    }

    private fun eval(script: String) {
        if (!loaded || !pageReady) return
        webView?.evaluateJavascript(script, null)
    }

    private fun moodKey(state: String): String = when (state.lowercase()) {
        "happy", "smile", "wink" -> "happy"
        "thinking", "shy", "confused" -> "thinking"
        "surprised", "panic" -> "surprised"
        "sleepy" -> "sleepy"
        "pout", "angry" -> "pout"
        "sad" -> "sad"
        "gloomy", "gloom" -> "gloomy"
        else -> "default"
    }

    private fun moodRes(state: String): Int {
        if (characterId != "niji") {
            val key = moodKey(state)
            val res = resources.getIdentifier("${characterId}_live2d_$key", "drawable", context.packageName)
            if (res != 0) return res
            val def = resources.getIdentifier("${characterId}_live2d_default", "drawable", context.packageName)
            if (def != 0) return def
        }
        return when (state.lowercase()) {
            "happy" -> R.drawable.niji_live2d_happy
            "smile" -> R.drawable.niji_live2d_smile
            "wink" -> R.drawable.niji_live2d_wink
            "thinking" -> R.drawable.niji_live2d_thinking
            "surprised" -> R.drawable.niji_live2d_surprised
            "sleepy" -> R.drawable.niji_live2d_sleepy
            "pout", "angry" -> R.drawable.niji_live2d_pout
            "shy" -> R.drawable.niji_live2d_shy
            "serious" -> R.drawable.niji_live2d_serious
            "sad" -> R.drawable.niji_live2d_sad
            "gloomy", "gloom" -> R.drawable.niji_live2d_gloomy
            "confused" -> R.drawable.niji_live2d_confused
            "panic" -> R.drawable.niji_live2d_panic
            "determined" -> R.drawable.niji_live2d_determined
            else -> R.drawable.niji_live2d_default
        }
    }

    companion object {
        private const val TAG = "NijiLive2D"
        private const val ASSET_HOST = "niji.local"
    }
}
