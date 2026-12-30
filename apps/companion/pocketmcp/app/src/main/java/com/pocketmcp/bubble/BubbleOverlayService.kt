package com.pocketmcp.bubble

import android.Manifest
import android.animation.ObjectAnimator
import android.animation.ValueAnimator
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import android.os.VibrationEffect
import android.os.Vibrator
import android.provider.Settings
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.view.MenuItem
import android.view.Menu
import android.view.ActionMode
import android.view.HapticFeedbackConstants
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.ViewTreeObserver
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import android.widget.VideoView
import android.widget.MediaController
import android.widget.Toast
import android.media.MediaPlayer
import android.net.ConnectivityManager
import android.net.Network
import android.net.Uri
import android.speech.tts.TextToSpeech
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import com.pocketmcp.R
import com.pocketmcp.accessibility.PhoneAccessibilityService
import com.pocketmcp.service.TsnetService
import com.pocketmcp.tools.TranscribeAudioTool
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.math.hypot

/**
 * Screen-recorder style floating bubble.
 *
 * - tap: open a full-screen transparent chat page (input at the bottom,
 *   collapsible history above it); the bubble hides while the page is open and
 *   comes back docked half-hidden at the nearest edge when it closes
 * - drag: move the bubble; dropping it at a screen edge docks it half-hidden
 * - the panel's action button is press-and-hold to record when the field is
 *   empty, and turns into a send button once there is text
 *
 * Messages travel through [ChatHub]; the controlling agent reads them with the
 * `bubble_chat` MCP tool.
 */
class BubbleOverlayService : Service() {

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val handler = Handler(Looper.getMainLooper())
    private lateinit var windowManager: WindowManager

    private var bubbleView: FrameLayout? = null
    private var unreadDot: View? = null
    private var bubbleParams: WindowManager.LayoutParams? = null
    private var bubbleIconView: ImageView? = null
    private var panelAvatar: ImageView? = null
    private var tts: TextToSpeech? = null
    private var ttsEnabled = true
    @Volatile
    private var ttsFallbackSpeaking = false
    private var ttsToggle: TextView? = null
    private var mediaPlayer: MediaPlayer? = null
    private var speakGeneration = 0
    private var speakTimeout: Runnable? = null
    private val speechItems = mutableListOf<SpeechItem>()
    private var speechPlayIndex = 0
    private var speechPlaying = false
    private val speechBuffer = StringBuilder()
    private var speechTurnId = ""
    private var speechFileSeq = 0
    private var activeTurnId = ""
    private var turnStartElapsed = 0L
    private var turnFirstDeltaElapsed = -1L
    private var turnDoneElapsed = -1L
    private var turnFirstChunkElapsed = -1L
    private var turnFirstAudioElapsed = -1L
    private var turnAudioDoneElapsed = -1L
    private var turnChunkCount = 0
    private var turnAudioCompleted = false
    private var turnSpeechFinalized = false
    private var turnTimingSent = false
    private var pendingFinalText: String? = null
    private var assistantFinalized = true
    private var revealSpeechToChat = false
    private var speechFallbackActive = false
    private var restorePanelAfterAgent = false
    private var restoreInteractionAfterAgent = false
    private var avatarSpeakAnimator: ObjectAnimator? = null
    private var mouthSyncRunnable: Runnable? = null
    private var tapExpressionIndex = 0
    private var bubbleHidden = false

    private var panelView: FrameLayout? = null
    private var historyContainer: LinearLayout? = null
    private var historyScroll: ScrollView? = null
    private var historyScrollWrap: FrameLayout? = null
    private var scrollUpButton: TextView? = null
    private var scrollDownButton: TextView? = null
    private var historyBarTitle: TextView? = null
    private var historyChevron: ImageView? = null
    private var historyExpanded = false  // 对话文字默认收起，点小箭头展开
    private var arrowButton: ImageView? = null
    private var trayBox: LinearLayout? = null
    private var plusButton: ImageView? = null
    private var sketchPad: SketchPadView? = null
    private var panelBottom: LinearLayout? = null
    private var historyBoxView: LinearLayout? = null
    private var historyHeaderView: LinearLayout? = null
    private var historyArrowRow: FrameLayout? = null
    private var canvasBoxView: LinearLayout? = null
    private var inputRowView: LinearLayout? = null
    private var inputCapsuleView: LinearLayout? = null
    private var voiceWaveView: VoiceWaveformView? = null
    private var voiceCapsuleHeight = 0
    private var voiceSampleMode = false
    private var interactionMode = false
    private var interactionChatVisible = false
    private var interactionView: InteractiveCharacterView? = null
    private var characterChipView: TextView? = null
    private var characterSheetViews: List<View>? = null
    private var currentCharacterId = "niji"
    private var interactionHintView: View? = null
    private var interactionSpeechView: TextView? = null
    private var interactionSpeechHide: Runnable? = null
    private var interactionSpeechPageRunnable: Runnable? = null
    private var interactionSpeechFullText = ""
    private var interactionSpeechPages: List<String> = emptyList()
    private var interactionSpeechPageIndex = 0
    private var interactionExecBadge: LinearLayout? = null
    private var interactionExecLabel: TextView? = null
    private var interactionInputHideRunnable: Runnable? = null
    private var execBadgeView: LinearLayout? = null
    private var execBadgeParams: WindowManager.LayoutParams? = null
    private var execBadgeLabel: TextView? = null
    private var execBadgeShown = false
    private var execHistoryView: LinearLayout? = null
    private var execHistoryParams: WindowManager.LayoutParams? = null
    private var execHistoryContainer: LinearLayout? = null
    private var execHistoryScroll: ScrollView? = null
    private var execHistoryTitle: TextView? = null
    private var execHistorySpinner: ProgressBar? = null
    private var execHistoryShown = false
    private var execHistoryHiddenForTool = false
    private var execHistoryTouchPassThrough = false
    private var execHistoryRenderScheduled = false
    private var execHistoryLastSig = ""
    private val execHistoryRenderRunnable = Runnable {
        execHistoryRenderScheduled = false
        renderExecutionHistoryNow()
    }
    private var lastToolStatusText = ""
    private var execUiTickerPosted = false
    private var lastExpressionState = "default"
    private var modeButtonView: TextView? = null
    private var aiResponding = false
    private var aiCancelled = false
    private val queuedUserMessages = ArrayDeque<String>()   // 断线/忙碌期间发来的消息，完成后自动续发
    private var messageActionViews: List<View>? = null
    private var inputActionViews: List<View>? = null
    private var attachmentPreviewViews: List<View>? = null
    private var previewMediaPlayer: android.media.MediaPlayer? = null
    private var previewAudioFile: File? = null
    private var previewVideoView: VideoView? = null
    private var previewVideoFile: File? = null
    private var attachmentPreviewGen = 0
    private var selectionActionViews: List<View>? = null
    private var selectionActionTarget: SelectableMessageText? = null
    private var avatarPositioned = false
    private var avatarUserDragged = false
    private var canvasActive = false
    private val layoutListener = ViewTreeObserver.OnGlobalLayoutListener { adjustPanelLayout() }
    private var historyBarView: LinearLayout? = null
    private var attachmentBar: android.widget.HorizontalScrollView? = null
    private var attachmentRow: LinearLayout? = null
    private val attachments = mutableListOf<AttachmentItem>()
    private data class QuoteRef(val id: Long, val author: String, val text: String)
    private val quotedMessages = mutableListOf<QuoteRef>()
    private val attachmentThumbCache = java.util.concurrent.ConcurrentHashMap<String, android.graphics.Bitmap>()
    private var toolsPage: LinearLayout? = null
    private var canvasPage: LinearLayout? = null
    private var ttsIconView: TextView? = null
    private var ttsLabelView: TextView? = null
    private var inputField: EditText? = null
    private var statusView: TextView? = null
    private var progressRow: LinearLayout? = null
    private var progressSpinner: ProgressBar? = null
    private var progressLabel: TextView? = null
    private var progressJob: Job? = null
    private var dotPulse: ObjectAnimator? = null
    private var panelShown = false
    private var panelOpenedAt = 0L
    private var stateJob: Job? = null

    // Wi-Fi 高性能锁：防 EMUI 锁屏后 Wi-Fi 省电掐断后台出站流量
    // （症状：tailscale「半死」——进得来出不去，手机→PC 全超时）
    private var wifiLock: android.net.wifi.WifiManager.WifiLock? = null

    private var lastSeenId = 0L
    private var lastProactiveId = 0L
    private val expandedStepIds = mutableSetOf<Long>()

    // Drag tracking
    private val touchSlop by lazy { ViewConfiguration.get(this).scaledTouchSlop }
    private var downRawX = 0f
    private var downRawY = 0f
    private var initialWindowX = 0
    private var initialWindowY = 0
    private var dragged = false

    // 长按气泡 = 收藏当前屏幕内容到 PC 知识库（/v1/collect）
    private val longPressHandler = android.os.Handler(android.os.Looper.getMainLooper())
    private var longPressPending: Runnable? = null
    private var longPressed = false

    // bridge 健康看护：20s 轮询，状态翻转时提示（自动重连感知，SSE 本身按请求建连）
    private var healthWatchJob: Job? = null
    private var bridgeNetworkCallback: ConnectivityManager.NetworkCallback? = null
    private var bridgeOnline: Boolean? = null

    // Hold-to-talk recording (mic button lives in the panel)
    private var voiceRecorder: VoiceClipRecorder? = null
    private var voiceActive = false
    private var voiceReleased = false
    private var micBusy = false
    private var actionButton: ImageView? = null
    // 交互模式实时转写：录音期间周期性把累积音频发 PC STT，文字实时填进输入框；
    // 检测到说完停顿（或再点停止）后自动发送。
    private var voiceRealtime = false
    private var voiceLiveJob: Job? = null
    private var voiceLiveText = ""
    private var voiceLiveSpeechDetected = false
    private var voiceLiveLastSpeechAt = 0L
    private var voiceLiveStartedAt = 0L
    // 持续监听会话（豆包式）：交互模式点一次麦克风开启，自动分段发送并在 TTS 回复结束后自动继续听，
    // 直到用户再点一次停止（或面板关闭/切模式/销毁）。
    private var voiceContinuous = false
    private var voiceWaitingReply = false
    private var continuousResumeRunnable: Runnable? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        enterForeground()
        ttsEnabled = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getBoolean(KEY_TTS_ENABLED, true)
        tts = TextToSpeech(this) { code ->
            if (code == TextToSpeech.SUCCESS) {
                tts?.language = java.util.Locale.CHINA
                tts?.setPitch(1.12f)
                tts?.setSpeechRate(1.03f)
            }
        }
        tts?.setOnUtteranceProgressListener(object : android.speech.tts.UtteranceProgressListener() {
            private fun sync(speaking: Boolean) {
                ttsFallbackSpeaking = speaking
                handler.post { updateActionButton() }
            }
            override fun onStart(utteranceId: String?) = sync(true)
            override fun onDone(utteranceId: String?) = sync(false)
            @Deprecated("Deprecated in Java")
            override fun onError(utteranceId: String?) = sync(false)
            override fun onStop(utteranceId: String?, interrupted: Boolean) = sync(false)
        })
        windowManager = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        TsnetService.sync(this)
        registerBridgeNetworkMonitoring()
        ChatHub.init(this)
        currentCharacterId = NijiBridge.currentCharacter(this)
        lastSeenId = ChatHub.lastId()
        lastProactiveId = lastSeenId
        ChatHub.addAgentStateListener(agentStateListener)
        instanceRef = this
        queuedUserMessages.addAll(NijiBridge.pendingQueue(this))
        if (queuedUserMessages.isNotEmpty()) {
            handler.postDelayed({ flushQueuedUserMessages() }, 2_500L)
        }
    }

    /**
     * EMUI silently strips network from background processes, which blackholes
     * NijiBridge requests. Promote this service to foreground so the bubble
     * keeps chatting after MainActivity closes (McpServerService does the
     * same for the MCP server).
     */
    private fun enterForeground() {
        val manager = getSystemService(Context.NOTIFICATION_SERVICE) as android.app.NotificationManager
        manager.createNotificationChannel(
            android.app.NotificationChannel(
                CHANNEL_ID,
                "Niji 气泡",
                android.app.NotificationManager.IMPORTANCE_LOW,
            )
        )
        val notification = android.app.Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("Niji Phone")
            .setContentText("霓霓待机中，点气泡唤醒")
            .setSmallIcon(android.R.drawable.ic_menu_compass)
            .setOngoing(true)
            .build()
        runCatching { startForeground(NOTIFICATION_ID, notification) }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        android.util.Log.i("BubbleOverlay", "onStartCommand ${intent?.action}")
        when (intent?.action) {
            ACTION_HIDE -> {
                hidePanel()
                removeBubble()
                stopSelf()
                return START_NOT_STICKY
            }

            else -> {
                if (!Settings.canDrawOverlays(this)) {
                    stopSelf()
                    return START_NOT_STICKY
                }
                showBubble()
                if (pendingShared.isNotEmpty()) {
                    handler.post { openSharedAttachments() }
                }
            }
        }
        return START_STICKY
    }

    /** 系统分享面板分享的图片：打开气泡面板并把图片放进输入栏（等用户加句话或直接发送）。 */
    private fun openSharedAttachments() {
        val items = synchronized(pendingShared) {
            pendingShared.toList().also { pendingShared.clear() }
        }
        if (items.isEmpty()) return
        if (!panelShown) showPanel()
        for (item in items) {
            if (attachments.none { it.id == item.id }) attachments.add(item)
        }
        renderAttachmentBar()
        panelView?.post { adjustPanelLayout() }
        android.util.Log.i("BubbleOverlay", "shared attach opened count=${items.size}")
    }

    override fun onDestroy() {
        android.util.Log.i("BubbleOverlay", "onDestroy")
        if (instanceRef === this) instanceRef = null
        ChatHub.removeAgentStateListener(agentStateListener)
        stateJob?.cancel()
        healthWatchJob?.cancel()
        bridgeNetworkCallback?.let { cb ->
            runCatching {
                (getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager)
                    ?.unregisterNetworkCallback(cb)
            }
        }
        bridgeNetworkCallback = null
        runCatching { wifiLock?.release() }
        wifiLock = null
        stopProgressTicker()
        dotPulse?.cancel()
        dotPulse = null
        voiceRecorder?.stop()
        voiceRecorder = null
        voiceLiveJob?.cancel()
        voiceLiveJob = null
        continuousResumeRunnable?.let { handler.removeCallbacks(it) }
        continuousResumeRunnable = null
        voiceRealtime = false
        voiceContinuous = false
        voiceWaitingReply = false
        closeModeSheet()
        closeCharacterSheet()
        closeToolAuthSheet()
        closeMessageActions()
        closeInputActions()
        closeAttachmentPreview()
        closeSelectionActions()
        cancelInteractionSpeechTimers()
        cancelInteractionInputAutoHide()
        handler.removeCallbacks(execUiRunnable)
        closeExecutionHistory()
        hideExecBadge()
        hidePanel()
        removeBubble()
        stopSpeak()
        tts?.shutdown()
        tts = null
        serviceScope.cancel()
        super.onDestroy()
    }

    // ---------------------------------------------------------------- bubble

    private fun showBubble() {
        if (bubbleView != null) return

        val size = dp(BUBBLE_DP)
        val frame = FrameLayout(this).apply {
            elevation = dp(6).toFloat()
        }

        val icon = ImageView(this).apply {
            setImageResource(R.drawable.niji_bubble_default)
            scaleType = ImageView.ScaleType.FIT_CENTER
            contentDescription = "Niji"
        }
        frame.addView(
            icon,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        )
        bubbleIconView = icon

        val dot = View(this).apply {
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(0xFFFF4D4F.toInt())
            }
            visibility = View.GONE
        }
        frame.addView(
            dot,
            FrameLayout.LayoutParams(dp(10), dp(10), Gravity.TOP or Gravity.END)
        )
        unreadDot = dot

        val metrics = resources.displayMetrics
        val params = WindowManager.LayoutParams(
            size,
            size,
            overlayType(),
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = (metrics.widthPixels - size - dp(10)).coerceAtLeast(0)
            y = metrics.heightPixels / 2
        }
        bubbleParams = params

        frame.setOnTouchListener { _, event -> handleBubbleTouch(event) }

        runCatching { windowManager.addView(frame, params) }
            .onFailure { return }
        bubbleView = frame

        runCatching {
            val wm = applicationContext.getSystemService(android.content.Context.WIFI_SERVICE)
                    as android.net.wifi.WifiManager
            @Suppress("DEPRECATION")
            wifiLock = wm.createWifiLock(
                android.net.wifi.WifiManager.WIFI_MODE_FULL_HIGH_PERF, "niji-bubble-wifi"
            ).apply { setReferenceCounted(false); acquire() }
        }
        startHealthWatch()

        stateJob = serviceScope.launch {
            ChatHub.state.collectLatest { messages -> onMessagesChanged(messages) }
        }
    }

    private fun removeBubble() {
        val view = bubbleView
        if (view != null && !bubbleHidden) {
            runCatching { windowManager.removeView(view) }
        }
        bubbleView = null
        bubbleIconView = null
        unreadDot = null
        bubbleParams = null
        bubbleHidden = false
        hideExecBadge()
        closeExecutionHistory()
    }

    /** The full-screen chat page owns the screen; take the bubble off-screen. */
    private fun hideBubbleForPanel() {
        val view = bubbleView ?: return
        if (bubbleHidden) return
        runCatching { windowManager.removeViewImmediate(view) }
        bubbleHidden = true
        hideExecBadge()
    }

    /** Re-show the bubble half-hidden on the screen edge nearest to its old spot. */
    private fun showDockedBubble() {
        if (!bubbleHidden) return
        val view = bubbleView ?: return
        val params = bubbleParams ?: return
        val metrics = resources.displayMetrics
        val size = if (view.width > 0) view.width else dp(BUBBLE_DP)
        val centerX = params.x + size / 2f
        params.x = if (centerX <= metrics.widthPixels / 2f) {
            -((size * DOCK_HIDDEN_FRACTION).toInt())
        } else {
            metrics.widthPixels - (size * (1f - DOCK_HIDDEN_FRACTION)).toInt()
        }
        runCatching { windowManager.addView(view, params) }.onFailure {
            android.util.Log.w("BubbleOverlay", "bubble re-add failed", it)
            bubbleView = null
            unreadDot = null
            bubbleParams = null
        }
        bubbleHidden = false
        refreshBubbleDot()
        updateExecutionUi()
    }

    private fun handleBubbleTouch(event: MotionEvent): Boolean {
        val params = bubbleParams ?: return false
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                downRawX = event.rawX
                downRawY = event.rawY
                initialWindowX = params.x
                initialWindowY = params.y
                dragged = false
                longPressed = false
                scheduleLongPress()
                return true
            }

            MotionEvent.ACTION_MOVE -> {
                val dx = event.rawX - downRawX
                val dy = event.rawY - downRawY
                if (!dragged && hypot(dx, dy) > touchSlop) {
                    dragged = true
                    cancelLongPress()
                    if (panelShown) hidePanel()
                }
                if (dragged) {
                    val metrics = resources.displayMetrics
                    val size = bubbleView?.width ?: dp(BUBBLE_DP)
                    params.x = (initialWindowX + dx.toInt())
                        .coerceIn(0, (metrics.widthPixels - size).coerceAtLeast(0))
                    params.y = (initialWindowY + dy.toInt())
                        .coerceIn(0, (metrics.heightPixels - size - dp(48)).coerceAtLeast(0))
                    bubbleView?.let {
                        runCatching { windowManager.updateViewLayout(it, params) }
                    }
                    repositionExecBadge()
                }
                return true
            }

            MotionEvent.ACTION_UP -> {
                cancelLongPress()
                if (dragged) {
                    dockIfNearEdge()
                    repositionExecBadge()
                } else if (longPressed) {
                    // 长按动作（执行中=中断任务；空闲=收藏当前屏幕）已在回调里处理，吃掉本次抬手
                    longPressed = false
                } else {
                    if (execHistoryShown) {
                        closeExecutionHistory()
                    } else if (isAgentExecuting()) {
                        // 执行中轻点：只展开对话历史查看进度；中断改为长按气泡
                        openExecutionHistory()
                    } else {
                        togglePanel()
                    }
                }
                return true
            }

            MotionEvent.ACTION_CANCEL -> {
                cancelLongPress()
                return true
            }
        }
        return false
    }

    /** 长按 550ms 且未拖动：执行中 → 中断当前 AI 任务；空闲 → 收藏当前屏幕到 PC 知识库。 */
    private fun scheduleLongPress() {
        cancelLongPress()
        val runnable = Runnable {
            longPressed = true
            performHapticFeedback()
            if (isAgentExecuting()) {
                closeExecutionHistory()
                interruptAgentFromBubble()
            } else {
                collectCurrentScreen()
            }
        }
        longPressPending = runnable
        longPressHandler.postDelayed(runnable, 550L)
    }

    private fun cancelLongPress() {
        longPressPending?.let { longPressHandler.removeCallbacks(it) }
        longPressPending = null
    }

    private fun performHapticFeedback() {
        bubbleView?.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
    }

    /** 部分 EMUI 机型上 View.performHapticFeedback 会被系统忽略，收藏开始用 Vibrator 直接反馈。 */
    private fun vibrateCollectFeedback() {
        runCatching {
            val vibrator = getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator ?: return@runCatching
            vibrator.vibrate(VibrationEffect.createOneShot(45L, 200))
        }
    }

    /** 抓当前屏幕无障碍文本 → /v1/collect（原文落盘 + agent 异步整理）。
     *  多屏滚动采集（B2）：自动下滑最多 MAX_CAPTURE_SCROLLS 屏，行去重合并，抓完滚回原位。 */
    private fun collectCurrentScreen() {
        // 长按触发后立即震动 + 文案反馈（采集多屏要几秒，避免看起来没反应）
        vibrateCollectFeedback()
        notifyUser("正在收藏当前页面…")
        val first = PhoneAccessibilityService.captureScreenSnapshot(120)
        if (first == null) {
            notifyUser("收藏失败：无障碍服务未就绪")
            return
        }
        serviceScope.launch(Dispatchers.Main) {
            val allTexts = LinkedHashSet<String>()
            fun absorb(s: com.pocketmcp.accessibility.ScreenSnapshot): Int {
                var added = 0
                for (n in s.nodes) {
                    val t = n.text.ifBlank { n.contentDescription }
                    if (t.isNotBlank() && t.length > 1 && allTexts.add(t)) added++
                }
                return added
            }
            fun detectUrl(s: com.pocketmcp.accessibility.ScreenSnapshot): String {
                val texts = s.nodes.map { it.text.ifBlank { it.contentDescription } }
                val fullUrlRegex = Regex("""https?://[^\s<>"'，。；、）)]+""")
                val bareHostRegex = Regex("""^(?:www\.)?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?:/[^\s]*)?$""")
                return texts.asSequence().mapNotNull { fullUrlRegex.find(it)?.value }.firstOrNull()
                    ?: texts.asSequence().map { it.trim() }
                        .firstOrNull { bareHostRegex.matches(it) && it.contains(".") }
                        ?.let { if (it.startsWith("http")) it else "https://$it" }
                        .orEmpty()
            }

            val appContext = applicationContext
            val bubble = bubbleView
            val shots = mutableListOf<String>()
            // 滚动截屏期间隐藏气泡，避免它出现在每屏截图右侧
            bubble?.visibility = View.INVISIBLE
            try {
                absorb(first)
                var url = detectUrl(first)
                var screens = 1
                var scrolls = 0
                var lastAdded = Int.MAX_VALUE
                // 首屏截图（PC adb）
                withContext(Dispatchers.IO) { NijiBridge.screenshotSync(appContext) }?.let { shots.add(it) }
                while (scrolls < MAX_CAPTURE_SCROLLS) {
                    val ok = PhoneAccessibilityService.runSwipe("up", 0.65f, 420)
                    if (!ok) break
                    scrolls++
                    delay(700)
                    val s = PhoneAccessibilityService.captureScreenSnapshot(120) ?: break
                    if (url.isEmpty()) url = detectUrl(s)
                    val added = absorb(s)
                    screens++
                    // 不能再翻出整屏新内容（到底了/弹窗）就停
                    if (added == 0 && lastAdded == 0) break
                    if (added < 3 && lastAdded < 3 && screens >= 3) break
                    lastAdded = added
                    withContext(Dispatchers.IO) { NijiBridge.screenshotSync(appContext) }?.let { shots.add(it) }
                }
                // 滚回原位置（视觉上恢复原样）
                if (scrolls > 0) {
                    repeat(scrolls) {
                        PhoneAccessibilityService.runSwipe("down", 0.65f, 260)
                        delay(180)
                    }
                }
                val text = allTexts.joinToString("\n").take(12000)
                if (text.isBlank()) {
                    notifyUser("当前页面没有可收藏的文本")
                    return@launch
                }
                val (resp, err) = withContext(Dispatchers.IO) {
                    NijiBridge.collectSync(
                        appContext, text, url, first.packageName,
                        screenshot = shots.isEmpty(), images = shots,
                    )
                }
                notifyUser(
                    if (resp != null) "已收藏到知识库 ✓（${screens} 屏，agent 整理中）"
                    else "收藏失败：$err"
                )
            } finally {
                bubble?.visibility = View.VISIBLE
            }
        }
    }

    /** Wi-Fi/蜂窝切换或断网重连：清掉 NijiBridge 旧 base 缓存，避免继续死磕已失效的 Tailscale/LAN 地址。 */
    private fun registerBridgeNetworkMonitoring() {
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                NijiBridge.resetRouting()
            }
            override fun onLost(network: Network) {
                NijiBridge.resetRouting()
            }
            override fun onLinkPropertiesChanged(network: Network, linkProperties: android.net.LinkProperties) {
                NijiBridge.resetRouting()
            }
        }
        try {
            cm.registerDefaultNetworkCallback(callback)
            bridgeNetworkCallback = callback
        } catch (_: Exception) {
        }
    }

    /** 每 20s 探活 bridge，状态翻转即时提示（断联恢复不用重开面板才知道）。 */
    private fun startHealthWatch() {
        if (healthWatchJob != null) return
        healthWatchJob = serviceScope.launch {
            while (true) {
                val appContext = applicationContext
                val online = withContext(Dispatchers.IO) { NijiBridge.healthSync(appContext) }
                val prev = bridgeOnline
                if (prev != null && prev != online) {
                    withContext(Dispatchers.Main) {
                        notifyUser(if (online) "PC bridge 已连接 ✓" else "PC bridge 连接断开")
                    }
                }
                bridgeOnline = online
                kotlinx.coroutines.delay(10_000L)
            }
        }
    }

    /** Half-hides the bubble when it is dropped at the left or right edge. */
    private fun dockIfNearEdge() {
        val params = bubbleParams ?: return
        val view = bubbleView ?: return
        val metrics = resources.displayMetrics
        val size = view.width
        val threshold = dp(28)
        val centerX = params.x + size / 2f
        val leftDock = -((size * DOCK_HIDDEN_FRACTION).toInt())
        val rightDock = metrics.widthPixels - (size * (1f - DOCK_HIDDEN_FRACTION)).toInt()

        when {
            centerX <= threshold -> params.x = leftDock
            centerX >= metrics.widthPixels - threshold -> params.x = rightDock
        }
        runCatching { windowManager.updateViewLayout(view, params) }
    }

    /** Mic icon while the field is empty, send icon once there is text. */
    private fun updateActionButton() {
        val button = actionButton ?: return
        val hasText = hasSendableContent()
        if (voiceActive && !micBusy) {
            button.setImageResource(R.drawable.ic_stop)
            button.contentDescription = when {
                voiceContinuous -> "停止持续监听"
                interactionMode -> "停止录音"
                else -> "正在录音"
            }
            button.background = gradient(
                intArrayOf(0xFFFF7A5C.toInt(), 0xFFE33A3A.toInt()),
                dp(20).toFloat()
            )
            button.isEnabled = true
            button.scaleX = 1f
            button.scaleY = 1f
            button.alpha = 1f
            return
        }
        if (isAssistantAudioActive()) {
            // 等待/流式回复期间：发送按钮变为中断按钮
            button.setImageResource(R.drawable.ic_stop)
            button.contentDescription = if (interactionMode) "打断并说话" else "停止响应"
            button.background = gradient(
                intArrayOf(0xFF4F7BFF.toInt(), 0xFF3A5BFF.toInt()),
                dp(20).toFloat()
            )
            button.isEnabled = true
            button.scaleX = 1f
            button.scaleY = 1f
            button.alpha = 1f
            return
        }
        button.setImageResource(if (hasText) R.drawable.ic_send else R.drawable.ic_mic)
        button.contentDescription = when {
            hasText -> "发送"
            interactionMode -> "点击录音"
            else -> "按住录音"
        }
        button.background = if (hasText) {
            gradient(intArrayOf(0xFF4F7BFF.toInt(), 0xFF3A5BFF.toInt()), dp(20).toFloat())
        } else {
            GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(0xFF2A2D33.toInt())
            }
        }
        button.isEnabled = !micBusy
        button.scaleX = 1f
        button.scaleY = 1f
        button.alpha = if (micBusy) 0.5f else 1f
    }

    private fun setMicTranscribing(transcribing: Boolean) {
        micBusy = transcribing
        updateActionButton()
    }

    private fun setMicLevel(rms: Float) {
        val button = actionButton ?: return
        val level = rms.coerceIn(0f, 1f)
        val scale = 1f + level * 0.12f
        button.scaleX = scale
        button.scaleY = scale
        button.alpha = 0.75f + level * 0.25f
        voiceWaveView?.setLevel(level)
    }

    private val agentStateListener: () -> Unit = {
        handler.post {
            if (ChatHub.agentStatus().working) setExpression("thinking")
            refreshBubbleDot()
            updateExecutionUi()
        }
    }

    private fun onMessagesChanged(messages: List<ChatHub.ChatMessage>) {
        handleProactiveMessage(messages)
        if (panelShown) {
            renderMessages(messages)
            val last = messages.lastOrNull()
            if (last != null && last.role == ChatHub.ROLE_AGENT && last.source == "niji") {
                lastSeenId = last.id
                if (interactionMode) showInteractionSpeech(last.text)
            }
            unreadDot?.visibility = View.GONE
        } else {
            refreshBubbleDot(messages)
        }
        if (execHistoryShown) scheduleExecutionHistoryRender()
        updateExecutionUi()
    }

    /** Niji 主动发来的消息（bubble_chat source=agent，非队列日志/普通回复）→ 用交互模型形象出来说话。 */
    private fun handleProactiveMessage(messages: List<ChatHub.ChatMessage>) {
        val maxId = messages.maxOfOrNull { it.id } ?: return
        if (lastProactiveId <= 0L) {
            lastProactiveId = maxId
            return
        }
        val fresh = messages.filter { it.id > lastProactiveId }
        if (fresh.isEmpty()) return
        lastProactiveId = maxId
        val proactive = fresh.lastOrNull {
            it.role == ChatHub.ROLE_AGENT && (it.source == "agent" || it.source == "proactive")
        }
        if (proactive != null) showProactive(proactive)
    }

    private fun showProactive(message: ChatHub.ChatMessage) {
        val pm = getSystemService(Context.POWER_SERVICE) as android.os.PowerManager
        val km = getSystemService(Context.KEYGUARD_SERVICE) as android.app.KeyguardManager
        // 熄屏/锁屏时不强弹，保留未读红点，并补一条系统通知（否则用户完全收不到主动消息/审批提醒）
        if (!pm.isInteractive || km.isKeyguardLocked) {
            postProactiveNotification(message.text)
            return
        }
        if (!panelShown) showPanel()
        if (!interactionMode) setInteractionMode(true, announce = false)
        interactionChatVisible = false
        applyInteractionUi()
        setExpression("happy")
        showInteractionSpeech(message.text)
        speak(message.text)
    }

    /** 熄屏/锁屏时用高优先级系统通知兜底：点通知直接回 App 看消息/审批。 */
    private fun postProactiveNotification(text: String) {
        runCatching {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as android.app.NotificationManager
            val channelId = "niji_proactive"
            nm.createNotificationChannel(
                android.app.NotificationChannel(
                    channelId,
                    "霓霓主动消息与审批提醒",
                    android.app.NotificationManager.IMPORTANCE_HIGH,
                ).apply {
                    description = "熄屏时接收霓霓的主动提醒和审批通知"
                    enableVibration(true)
                }
            )
            val intent = Intent(this, com.pocketmcp.MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
                putExtra("open_messages", true)
            }
            val pi = android.app.PendingIntent.getActivity(
                this, 4302, intent,
                android.app.PendingIntent.FLAG_UPDATE_CURRENT or android.app.PendingIntent.FLAG_IMMUTABLE
            )
            val n = android.app.Notification.Builder(this, channelId)
                .setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentTitle("霓霓有提醒")
                .setContentText(text.take(120))
                .setStyle(android.app.Notification.BigTextStyle().bigText(text))
                .setAutoCancel(true)
                .setContentIntent(pi)
                .setPriority(android.app.Notification.PRIORITY_HIGH)
                .setDefaults(android.app.Notification.DEFAULT_ALL)
                .build()
            nm.notify(4302, n)
        }
    }

    /**
     * Red dot = unread agent reply. Pulsing blue dot = the agent is executing
     * right now, which is the only signal available while the panel is closed.
     */
    private fun refreshBubbleDot(messages: List<ChatHub.ChatMessage> = ChatHub.history(20)) {
        val dot = unreadDot ?: return
        if (panelShown) {
            stopDotPulse()
            dot.visibility = View.GONE
            return
        }
        val newestAgent = messages.lastOrNull { it.role == ChatHub.ROLE_AGENT }
        val unread = newestAgent != null && newestAgent.id > lastSeenId
        when {
            unread -> {
                stopDotPulse()
                dot.background = GradientDrawable().apply {
                    shape = GradientDrawable.OVAL
                    setColor(0xFFFF4D4F.toInt())
                }
                dot.visibility = View.VISIBLE
            }

            ChatHub.agentStatus().working -> {
                dot.background = GradientDrawable().apply {
                    shape = GradientDrawable.OVAL
                    setColor(0xFF4F7BFF.toInt())
                }
                dot.visibility = View.VISIBLE
                startDotPulse()
            }

            else -> {
                stopDotPulse()
                dot.visibility = View.GONE
            }
        }
    }

    private fun startDotPulse() {
        if (dotPulse?.isStarted == true) return
        val dot = unreadDot ?: return
        dotPulse = ObjectAnimator.ofFloat(dot, View.ALPHA, 1f, 0.25f).apply {
            duration = 700L
            repeatCount = ValueAnimator.INFINITE
            repeatMode = ValueAnimator.REVERSE
            start()
        }
    }

    private fun stopDotPulse() {
        dotPulse?.cancel()
        dotPulse = null
        unreadDot?.alpha = 1f
    }

    // ----------------------------------------------------------------- panel

    /** 是否正在被 Niji 执行/操机：主对话流式回复、bridge 队列 worker、或气泡处于 thinking 执行态。 */
    private fun isAgentExecuting(): Boolean {
        return aiResponding || NijiBridge.isBusy() || ChatHub.agentStatus().working ||
            lastExpressionState == "thinking"
    }

    /** 点悬浮气泡直接中断当前 AI 对手机的操作/响应。 */
    private fun interruptAgentFromBubble() {
        if (aiResponding) {
            cancelAiResponse()
            notifyUser("已中断 Niji 的响应和手机操作")
            return
        }
        // 队列 worker/其他会话：取消 bridge 所有活跃会话，恢复气泡默认并清理状态
        NijiBridge.cancel(this, all = true, sessionId = ChatHub.activeBridgeSessionId())
        stopSpeak()
        lastToolStatusText = ""
        closeExecutionHistory()
        ChatHub.setAgentState("idle")
        setExpression("default")
        hideStatusNow()
        updateExecutionUi()
        notifyUser("已中断 Niji 的手机操作")
    }

    // ------------------------------------------------------- execution UX

    private fun latestToolLabel(): String {
        if (lastToolStatusText.isNotBlank()) return lastToolStatusText
        val steps = ChatHub.history(60).lastOrNull { it.role == ChatHub.ROLE_STEPS } ?: return ""
        return steps.text.lines().lastOrNull { it.isNotBlank() }?.trim().orEmpty()
    }

    private fun executionStatusText(compact: Boolean = false): String {
        val status = ChatHub.agentStatus()
        val now = System.currentTimeMillis()
        val tool = latestToolLabel()
        return when {
            status.working -> {
                val age = secondsSince(status.lastHeartbeatMs, now)
                if (age > HEARTBEAT_STALE_S) {
                    if (compact) "等待心跳 ${age}s"
                    else "执行中，但 ${age}s 无心跳 · 网络或 bridge 可能异常"
                } else {
                    val elapsed = secondsSince(status.workingSinceMs, now)
                    when {
                        tool.isNotBlank() && compact -> "执行中 · ${tool.take(10)}"
                        tool.isNotBlank() -> "执行中 · $tool（${elapsed}s）"
                        compact -> "执行中 · ${elapsed}s"
                        else -> "agent 执行中 · ${elapsed}s"
                    }
                }
            }
            aiResponding -> if (compact) "执行中…" else (
                if (tool.isNotBlank()) "执行中 · $tool" else "正在连接/生成…")
            lastExpressionState == "thinking" -> "执行中…"
            else -> ""
        }
    }

    private fun updateExecutionUi() {
        val executing = isAgentExecuting()
        val showBubbleBadge = executing && !panelShown && !bubbleHidden && bubbleView != null
        if (showBubbleBadge) {
            showExecBadge()
            execBadgeLabel?.text = executionStatusText(compact = true)
        } else {
            hideExecBadge()
        }
        val showInteractionBadge = panelShown && interactionMode && !interactionChatVisible && executing
        interactionExecBadge?.let { badge ->
            if (showInteractionBadge) {
                badge.visibility = View.VISIBLE
                interactionExecLabel?.text = executionStatusText(compact = false)
            } else {
                badge.visibility = View.GONE
            }
        }
        if (execHistoryShown && !execHistoryHiddenForTool) updateExecutionHistoryHeader()
        if (executing) scheduleExecUiTick()
    }

    private fun scheduleExecUiTick() {
        if (execUiTickerPosted) return
        execUiTickerPosted = true
        handler.postDelayed(execUiRunnable, 1000L)
    }

    private val execUiRunnable = object : Runnable {
        override fun run() {
            execUiTickerPosted = false
            updateExecutionUi()
        }
    }

    private fun ensureExecBadge(): LinearLayout {
        execBadgeView?.let { return it }
        val badge = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(8), dp(3), dp(8), dp(3))
            background = GradientDrawable().apply {
                cornerRadius = dp(14).toFloat()
                setColor(0xEE1A1D29.toInt())
                setStroke(dp(1), 0x664F7BFF.toInt())
            }
            elevation = dp(8).toFloat()
        }
        val spinner = ProgressBar(this).apply {
            isIndeterminate = true
            indeterminateTintList = ColorStateList.valueOf(0xFF8FB0FF.toInt())
        }
        val label = TextView(this).apply {
            textSize = 10f
            setTextColor(0xFFF1F4FF.toInt())
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END
        }
        badge.addView(spinner, LinearLayout.LayoutParams(dp(13), dp(13)).apply { marginEnd = dp(5) })
        badge.addView(label, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        execBadgeLabel = label
        execBadgeView = badge
        return badge
    }

    private fun showExecBadge() {
        val badge = ensureExecBadge()
        val metrics = resources.displayMetrics
        val w = minOf(dp(116), (metrics.widthPixels - dp(8)).coerceAtLeast(dp(72)))
        val h = dp(26)
        val bp = bubbleParams
        val bubbleSize = bubbleView?.width?.takeIf { it > 0 } ?: dp(BUBBLE_DP)
        val bx = bp?.x ?: (metrics.widthPixels - bubbleSize - dp(10))
        val by = bp?.y ?: (metrics.heightPixels / 2)
        var x = bx + (bubbleSize - w) / 2
        var y = by - dp(30)
        if (y < dp(4)) y = by + bubbleSize + dp(4)
        x = x.coerceIn(dp(4), (metrics.widthPixels - w - dp(4)).coerceAtLeast(dp(4)))
        val params = WindowManager.LayoutParams(
            w, h, overlayType(),
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            this.x = x
            this.y = y
        }
        execBadgeParams = params
        if (!execBadgeShown) {
            runCatching { windowManager.addView(badge, params) }.onSuccess { execBadgeShown = true }
        } else {
            runCatching { windowManager.updateViewLayout(badge, params) }
        }
    }

    private fun repositionExecBadge() {
        if (!execBadgeShown) return
        val badge = execBadgeView ?: return
        val old = execBadgeParams ?: return
        val metrics = resources.displayMetrics
        val bp = bubbleParams ?: return
        val bubbleSize = bubbleView?.width?.takeIf { it > 0 } ?: dp(BUBBLE_DP)
        var x = bp.x + (bubbleSize - old.width) / 2
        var y = bp.y - dp(30)
        if (y < dp(4)) y = bp.y + bubbleSize + dp(4)
        old.x = x.coerceIn(dp(4), (metrics.widthPixels - old.width - dp(4)).coerceAtLeast(dp(4)))
        old.y = y
        runCatching { windowManager.updateViewLayout(badge, old) }
    }

    private fun hideExecBadge() {
        if (!execBadgeShown) return
        execBadgeShown = false
        execBadgeView?.let { runCatching { windowManager.removeView(it) } }
    }

    private fun openExecutionHistory() {
        val dm = resources.displayMetrics
        if (execHistoryView == null) {
            val card = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(12), dp(10), dp(12), dp(10))
                background = GradientDrawable().apply {
                    cornerRadius = dp(16).toFloat()
                    setColor(0xCC12141C.toInt())
                    setStroke(dp(1), 0x33FFFFFF.toInt())
                }
                isClickable = true
            }
            val header = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
            }
            val spinner = ProgressBar(this).apply {
                isIndeterminate = true
                indeterminateTintList = ColorStateList.valueOf(0xFF8FB0FF.toInt())
            }
            val title = TextView(this).apply {
                textSize = 12f
                setTextColor(0xFFF1F4FF.toInt())
                maxLines = 1
                ellipsize = android.text.TextUtils.TruncateAt.END
                setPadding(dp(6), 0, dp(6), 0)
            }
            val close = TextView(this).apply {
                text = "✕"
                textSize = 14f
                setTextColor(0xFFC7CBD1.toInt())
                setPadding(dp(8), dp(2), dp(4), dp(2))
                contentDescription = "关闭执行历史"
                setOnClickListener { closeExecutionHistory() }
            }
            header.addView(spinner, LinearLayout.LayoutParams(dp(15), dp(15)))
            header.addView(title, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            header.addView(close, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT))
            val scroll = ScrollView(this).apply {
                isFillViewport = true
                isVerticalScrollBarEnabled = true
                setPadding(0, dp(6), 0, 0)
            }
            val container = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
            }
            scroll.addView(container, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT))
            val hint = TextView(this).apply {
                text = "长按悬浮气泡可中断任务 · 轻点气泡收起"
                textSize = 9.5f
                setTextColor(0xFF9AA1B8.toInt())
                gravity = Gravity.CENTER
                setPadding(0, dp(6), 0, 0)
            }
            card.addView(header, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
            card.addView(scroll, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
            card.addView(hint, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
            execHistoryView = card
            execHistoryContainer = container
            execHistoryScroll = scroll
            execHistoryTitle = title
            execHistorySpinner = spinner
        }
        // 与对话面板里的「对话记录」折叠框同一位置/宽度：底部输入栏上方、左右各留 8dp
        val w = (dm.widthPixels - dp(16)).coerceAtLeast(dp(200))
        val h = (dm.heightPixels * 0.40f).toInt().coerceIn(dp(180), dp(460))
        val navId = resources.getIdentifier("navigation_bar_height", "dimen", "android")
        val navH = if (navId > 0) resources.getDimensionPixelSize(navId) else dp(48)
        val inputH = inputCapsuleView?.height?.takeIf { it > 0 } ?: dp(48)
        // panel 的 bottom 容器 paddingBottom=nav+12dp，historyBox 在 inputCapsule 上方再留 6dp
        val bottomReserve = navH + dp(12) + inputH + dp(6)
        val y = (dm.heightPixels - h - bottomReserve).coerceAtLeast(dp(8))
        val params = WindowManager.LayoutParams(
            w, h, overlayType(),
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = dp(8)
            this.y = y
        }
        execHistoryParams = params
        if (!execHistoryShown) {
            runCatching { windowManager.addView(execHistoryView, params) }.onFailure { return }
        } else {
            runCatching { windowManager.updateViewLayout(execHistoryView, params) }
        }
        execHistoryShown = true
        execHistoryHiddenForTool = false
        execHistoryTouchPassThrough = false
        execHistoryLastSig = ""
        execHistoryView?.visibility = View.VISIBLE
        renderExecutionHistoryNow()
        updateExecutionHistoryHeader()
    }

    private fun scheduleExecutionHistoryRender(delayMs: Long = 60L) {
        if (!execHistoryShown || execHistoryHiddenForTool) return
        if (execHistoryRenderScheduled) return
        execHistoryRenderScheduled = true
        handler.postDelayed(execHistoryRenderRunnable, delayMs)
    }

    private fun renderExecutionHistory() {
        scheduleExecutionHistoryRender()
    }

    private fun renderExecutionHistoryNow() {
        val container = execHistoryContainer ?: return
        if (!execHistoryShown) return
        val messages = ChatHub.history(60)
        val last = messages.lastOrNull()
        val sig = "${messages.size}:${last?.id}:${last?.role}:${last?.text?.hashCode()}"
        if (sig == execHistoryLastSig) return
        execHistoryLastSig = sig
        val scroll = execHistoryScroll
        val prevY = scroll?.scrollY ?: 0
        val wasNearBottom = scroll == null || run {
            val content = scroll.getChildAt(0)?.height ?: 0
            val maxScroll = (content - scroll.height).coerceAtLeast(0)
            maxScroll - prevY <= dp(24)
        }
        container.removeAllViews()
        messages.forEach { msg ->
            container.addView(buildMessageRow(msg), LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        }
        scroll?.post {
            if (wasNearBottom) scroll.fullScroll(View.FOCUS_DOWN) else scroll.scrollTo(0, prevY)
        }
    }

    private fun updateExecutionHistoryHeader() {
        val executing = isAgentExecuting()
        execHistorySpinner?.visibility = if (executing) View.VISIBLE else View.GONE
        execHistoryTitle?.text = if (executing) {
            val st = executionStatusText(compact = false)
            if (st.isBlank()) "执行中 · 对话历史" else "$st · 对话历史"
        } else {
            "对话历史"
        }
    }

    private fun closeExecutionHistory() {
        val view = execHistoryView
        if (view != null && execHistoryShown) {
            runCatching { windowManager.removeView(view) }
        }
        execHistoryShown = false
        execHistoryHiddenForTool = false
        execHistoryTouchPassThrough = false
        execHistoryLastSig = ""
        handler.removeCallbacks(execHistoryRenderRunnable)
        execHistoryRenderScheduled = false
    }

    /**
     * Agent 屏幕工具执行前调用：悬浮历史卡片窗口不增删（避免每次工具调用闪一下），
     * 只把窗口设为触摸穿透；只有真正需要干净画面的工具（截图等 visualHide=true）才临时隐身。
     */
    private fun hideExecutionHistoryForTool(visualHide: Boolean = true) {
        val view = execHistoryView ?: return
        val params = execHistoryParams ?: return
        if (!execHistoryShown) return
        if (!execHistoryTouchPassThrough) {
            execHistoryTouchPassThrough = true
            params.flags = params.flags or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
            runCatching { windowManager.updateViewLayout(view, params) }
        }
        if (visualHide) {
            execHistoryHiddenForTool = true
            // 只切 visibility，不 remove/add 窗口
            if (view.visibility != View.INVISIBLE) view.visibility = View.INVISIBLE
        }
    }

    private fun restoreExecutionHistoryAfterTool() {
        val view = execHistoryView ?: return
        val params = execHistoryParams ?: return
        if (!execHistoryShown) return
        if (execHistoryTouchPassThrough) {
            execHistoryTouchPassThrough = false
            params.flags = params.flags and WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE.inv()
            runCatching { windowManager.updateViewLayout(view, params) }
        }
        if (execHistoryHiddenForTool) {
            execHistoryHiddenForTool = false
            view.visibility = View.VISIBLE
            scheduleExecutionHistoryRender(0L)
            updateExecutionHistoryHeader()
        }
    }

    private fun togglePanel() {
        if (panelShown) {
            hidePanel()
        } else {
            restorePanelAfterAgent = false
            restoreInteractionAfterAgent = false
            showPanel()
            if (interactionMode) {
                // 点悬浮气泡打开虚拟角色后直接显示文字输入栏；30s 无操作再收起成提示
                showInteractionInput(showKeyboard = false)
            }
        }
    }

    private fun showPanel() {
        if (panelShown) return
        closeExecutionHistory()
        val root = panelView ?: buildPanel().also { panelView = it }
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            overlayType(),
            // Do NOT add LAYOUT_IN_SCREEN / LAYOUT_NO_LIMITS here: they prevent
            // the IME from resizing the overlay, which hid the input bar.
            WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            // 实测有效组合：不用 LAYOUT_IN_SCREEN/NO_LIMITS + ADJUST_RESIZE，
            // 再由 root 的 insets 监听按 ime 高度整体上移（EMUI overlay 下 resize
            // 单独也不够，两者叠加输入栏稳定浮在键盘上方）
            softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE or
                WindowManager.LayoutParams.SOFT_INPUT_STATE_UNSPECIFIED
        }
        runCatching { windowManager.addView(root, params) }.onFailure {
            android.util.Log.w("BubbleOverlay", "panel add failed", it)
            return
        }
        panelShown = true
        panelOpenedAt = SystemClock.elapsedRealtime()
        vibrateOpen()
        hideBubbleForPanel()
        ViewCompat.requestApplyInsets(root)
        statusView?.visibility = View.GONE
        renderMessages(ChatHub.history(60))
        lastSeenId = ChatHub.lastId()
        unreadDot?.visibility = View.GONE
        historyScroll?.post { historyScroll?.fullScroll(View.FOCUS_DOWN) }
        // 面板可能被移除后重新 addView：重新挂布局监听并立即按当前高度布局
        runCatching { root.viewTreeObserver.removeOnGlobalLayoutListener(layoutListener) }
        runCatching { root.viewTreeObserver.addOnGlobalLayoutListener(layoutListener) }
        root.post { adjustPanelLayout() }
        if (interactionMode) {
            interactionChatVisible = false
            applyInteractionUi()
        }
        updateExecutionUi()
        startProgressTicker()
    }

    private fun vibrateOpen() {
        val vibrator = getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator ?: return
        runCatching {
            vibrator.vibrate(VibrationEffect.createOneShot(30L, VibrationEffect.DEFAULT_AMPLITUDE))
        }
    }

    private fun hidePanel(byAgent: Boolean = false) {
        if (!panelShown) return
        if (!byAgent) {
            restorePanelAfterAgent = false
            restoreInteractionAfterAgent = false
        }
        if (voiceActive || voiceContinuous || voiceWaitingReply) abortVoiceSession()
        cancelInteractionInputAutoHide()
        closeModeSheet()
        closeCharacterSheet()
        closeToolAuthSheet()
        panelShown = false
        closeMessageActions()
        closeInputActions()
        closeAttachmentPreview()
        stopProgressTicker()
        hideKeyboard()
        panelView?.let {
            runCatching { it.viewTreeObserver.removeOnGlobalLayoutListener(layoutListener) }
            runCatching { windowManager.removeView(it) }
        }
        statusView?.visibility = View.GONE
        showDockedBubble()
        updateExecutionUi()
    }

    private fun buildPanel(): FrameLayout {
        val root = object : FrameLayout(this) {
            override fun dispatchKeyEvent(event: KeyEvent): Boolean {
                if (event.keyCode == KeyEvent.KEYCODE_BACK && event.action == KeyEvent.ACTION_UP) {
                    hidePanel()
                    return true
                }
                return super.dispatchKeyEvent(event)
            }
        }.apply {
            setBackgroundColor(Color.TRANSPARENT)
            isFocusableInTouchMode = true
            requestFocus()
            setOnClickListener {
                if (SystemClock.elapsedRealtime() - panelOpenedAt > 250L) hidePanel()
            }
        }
        val bottom = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.BOTTOM
        }
        panelBottom = bottom

        // ---- 对话历史折叠框（默认折叠，中间箭头展开；画板复用该区域） ----
        val scroll = ScrollView(this).apply {
            visibility = View.GONE
            var downX = 0f
            var downY = 0f
            var moved = false
            setOnTouchListener { _, event ->
                // 手在对话记录上滑动 = 用户正在阅读，交互模式下不要把输入栏/历史收起
                bumpInteractionInputTimer()
                when (event.actionMasked) {
                    MotionEvent.ACTION_DOWN -> {
                        downX = event.rawX; downY = event.rawY; moved = false
                    }
                    MotionEvent.ACTION_MOVE -> {
                        if (hypot(event.rawX - downX, event.rawY - downY) > touchSlop) moved = true
                    }
                    MotionEvent.ACTION_UP -> { if (!moved) performClick() }
                    else -> {}
                }
                false
            }
        }
        val historyContainer = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        scroll.addView(
            historyContainer,
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
        )
        historyScroll = scroll
        this.historyContainer = historyContainer

        val header = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(12), dp(6), dp(8), dp(2))
            visibility = if (historyExpanded) View.VISIBLE else View.GONE
        }
        historyHeaderView = header
        val barTitle = TextView(this).apply {
            text = "对话记录"
            textSize = 10f
            setTextColor(0xFFB9C0D4.toInt())
        }
        historyBarTitle = barTitle
        val clear = TextView(this).apply {
            text = "清空"
            textSize = 10f
            setTextColor(0xFF9AA0A6.toInt())
            setPadding(dp(8), dp(6), dp(8), dp(6))
            setOnClickListener { ChatHub.clear(); renderMessages(emptyList()) }
        }
        header.addView(barTitle, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        header.addView(clear)

        val arrowRow = FrameLayout(this).apply { setPadding(0, dp(1), 0, dp(1)) }
        historyArrowRow = arrowRow
        val arrow = ImageView(this).apply {
            setImageResource(if (historyExpanded) R.drawable.ic_expand_more else R.drawable.ic_chevron_up)
            setColorFilter(0xFFB9C0D4.toInt())
            scaleType = ImageView.ScaleType.CENTER_INSIDE
            setPadding(dp(7), dp(5), dp(7), dp(5))
            contentDescription = if (historyExpanded) "收起对话记录" else "展开对话记录"
            setOnClickListener { toggleHistory() }
        }
        arrowButton = arrow
        arrowRow.addView(arrow, FrameLayout.LayoutParams(dp(34), dp(26), Gravity.CENTER))

        val historyBox = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = dp(16).toFloat()
                setColor(0xCC12141C.toInt())
                setStroke(dp(1), 0x33FFFFFF.toInt())
            }
            setPadding(dp(2), dp(2), dp(2), dp(2))
        }
        historyBoxView = historyBox
        historyBox.addView(header, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))
        // 对话记录滚动区 + 悬浮上/下箭头（内容超屏时出现，类似 DeepSeek）
        val svc = this
        val scrollWrap = FrameLayout(this).apply {
            addView(scroll, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT
            ))
            fun arrowChip(txt: String, desc: String, onClick: () -> Unit): TextView =
                TextView(svc).apply {
                    text = txt
                    textSize = 13f
                    gravity = Gravity.CENTER
                    setTextColor(0xFFE8ECF8.toInt())
                    background = GradientDrawable().apply {
                        shape = GradientDrawable.OVAL
                        setColor(0xD91E2230.toInt())
                        setStroke(dp(1), 0x55FFFFFF.toInt())
                    }
                    contentDescription = desc
                    setOnClickListener { onClick() }
                }
            val up = arrowChip("↑", "回到顶部") { historyScroll?.smoothScrollTo(0, 0) }
            val down = arrowChip("↓", "回到底部") {
                historyScroll?.post {
                    historyScroll?.fullScroll(View.FOCUS_DOWN)
                    updateHistoryScrollButtons()
                }
            }
            addView(up, FrameLayout.LayoutParams(dp(30), dp(30), Gravity.END or Gravity.TOP).apply {
                topMargin = dp(6); rightMargin = dp(6)
            })
            addView(down, FrameLayout.LayoutParams(dp(30), dp(30), Gravity.END or Gravity.BOTTOM).apply {
                bottomMargin = dp(6); rightMargin = dp(6)
            })
            up.visibility = View.GONE
            down.visibility = View.GONE
            scrollUpButton = up
            scrollDownButton = down
            scroll.setOnScrollChangeListener { _, _, _, _, _ -> updateHistoryScrollButtons() }
        }
        historyScrollWrap = scrollWrap
        historyBox.addView(scrollWrap, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
        historyBox.addView(arrowRow, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(28)))

        // ---- 画板（复用历史折叠框区域；完成/清除/取消） ----
        val canvasBox = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            setPadding(dp(6), dp(4), dp(6), dp(6))
        }
        val canvasHeader = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        fun canvasBtn(text: String, color: Int, onClick: () -> Unit): TextView = TextView(this).apply {
            this.text = text
            textSize = 12f
            setTextColor(color)
            setPadding(dp(10), dp(5), dp(10), dp(5))
            setOnClickListener { onClick() }
        }
        canvasHeader.addView(canvasBtn("取消", 0xFF9AA1B8.toInt()) { cancelSketch() })
        canvasHeader.addView(TextView(this).apply {
            text = "画板"
            textSize = 11f
            setTextColor(0xFFCDD3E4.toInt())
            setPadding(dp(4), 0, 0, 0)
        }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        canvasHeader.addView(canvasBtn("清除", 0xFFCDD3E4.toInt()) { sketchPad?.clear() })
        canvasHeader.addView(canvasBtn("完成", 0xFFD9D5FF.toInt()) { attachSketch() })
        canvasBox.addView(canvasHeader, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))
        val sketchPadView = SketchPadView(this).apply {
            background = GradientDrawable().apply {
                cornerRadius = dp(12).toFloat()
                setColor(0xFF141722.toInt())
            }
            clipToOutline = true
        }
        sketchPad = sketchPadView
        canvasBox.addView(sketchPadView, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ).apply { topMargin = dp(4) })
        canvasBoxView = canvasBox
        historyBox.addView(canvasBox, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))

        // ---- Q版角色：可自由拖动的陪伴助手（悬浮在输入栏上方，不占布局空间） ----
        val avatar = ImageView(this).apply {
            setImageResource(R.drawable.niji_face_default)
            scaleType = ImageView.ScaleType.FIT_CENTER
            contentDescription = "Niji"
        }
        panelAvatar = avatar
        var avStartX = 0f
        var avStartY = 0f
        var avLeft = 0
        var avTop = 0
        avatar.setOnTouchListener { v, ev ->
            val lp = v.layoutParams as? FrameLayout.LayoutParams ?: return@setOnTouchListener false
            when (ev.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    avStartX = ev.rawX; avStartY = ev.rawY
                    avLeft = lp.leftMargin; avTop = lp.topMargin
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val maxX = (root.width - v.width).coerceAtLeast(0)
                    val maxY = (root.height - v.height).coerceAtLeast(0)
                    lp.leftMargin = (avLeft + (ev.rawX - avStartX).toInt()).coerceIn(0, maxX)
                    lp.topMargin = (avTop + (ev.rawY - avStartY).toInt()).coerceIn(0, maxY)
                    v.layoutParams = lp
                    avatarPositioned = true
                    avatarUserDragged = true
                    true
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> true
                else -> false
            }
        }

        // ---- 状态 / 进度 ----
        val status = TextView(this).apply {
            textSize = 11f
            setTextColor(0xFFFFB74D.toInt())
            setPadding(0, 0, 0, 0)
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END
            visibility = View.GONE
        }
        statusView = status
        // 状态/进度统一贴在折叠栏箭头同一行（左侧），不再出现在历史框外面
        historyArrowRow?.addView(status, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT,
            FrameLayout.LayoutParams.MATCH_PARENT,
            Gravity.START or Gravity.CENTER_VERTICAL
        ).apply { leftMargin = dp(10); rightMargin = dp(190) })
        val progress = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, 0)
            visibility = View.GONE
        }
        val spinner = ProgressBar(this).apply { isIndeterminate = true }
        val label = TextView(this).apply {
            textSize = 11f
            setTextColor(0xFFC7CBD1.toInt())
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END
        }
        progress.addView(spinner, LinearLayout.LayoutParams(dp(14), dp(14)).apply { marginEnd = dp(8) })
        progress.addView(label, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))
        progressRow = progress
        progressSpinner = spinner
        progressLabel = label
        // 进度日志贴在对话历史折叠框的箭头所在边（左侧，箭头保持居中）
        historyArrowRow?.addView(progress, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT,
            FrameLayout.LayoutParams.MATCH_PARENT,
            Gravity.START or Gravity.CENTER_VERTICAL
        ).apply { leftMargin = dp(10); rightMargin = dp(190) })

        // ---- 附件预览栏（输入栏上方；多附件卡片横向滚动，纯图片/文件卡片） ----
        val attachRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(10), 0, dp(10), 0)
        }
        attachmentRow = attachRow
        val attachScroll = HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            visibility = View.GONE
            setPadding(0, dp(2), 0, 0)
            addView(
                attachRow,
                android.view.ViewGroup.LayoutParams(
                    android.view.ViewGroup.LayoutParams.WRAP_CONTENT,
                    dp(72)
                )
            )
        }
        attachmentBar = attachScroll

        // ---- 胶囊输入栏：附件预览（属于输入框内部）+ 文字/声波 + 发送/录音 + 工具 ----
        val inputRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val input = EditText(this).apply {
            hint = "输入消息，发给 agent…"
            isFocusableInTouchMode = true
            setHintTextColor(0xFF8C9096.toInt())
            setTextColor(Color.WHITE)
            textSize = 14f
            background = null
            setPadding(dp(8), dp(9), dp(4), dp(9))
            // 多行自动换行 + 自动增高，超过最大高度后可上下滚动
            isSingleLine = false
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or
                InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            gravity = Gravity.START or Gravity.CENTER_VERTICAL
            setHorizontallyScrolling(false)
            minLines = 1
            maxLines = 5
            setMaxHeight(dp(122))
            setVerticalScrollBarEnabled(true)
            imeOptions = EditorInfo.IME_ACTION_SEND
            setOnEditorActionListener { _, actionId, event ->
                val sendNow = actionId == EditorInfo.IME_ACTION_SEND ||
                    (event != null && event.keyCode == KeyEvent.KEYCODE_ENTER && event.action == KeyEvent.ACTION_DOWN)
                if (sendNow) { sendTypedInput(); true } else false
            }
        }
        inputField = input
        val voiceWave = VoiceWaveformView(this).apply { visibility = View.GONE }
        voiceWaveView = voiceWave
        val inputArea = FrameLayout(this)
        inputArea.addView(input, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT
        ))
        inputArea.addView(voiceWave, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT
        ))
        input.setOnClickListener {
            bumpInteractionInputTimer()
            closeTray()
            showKeyboard(input)
        }
        input.setOnFocusChangeListener { _, hasFocus ->
            bumpInteractionInputTimer()
            if (hasFocus) { closeTray(); showKeyboard(input) }
        }
        input.setOnTouchListener { _, _ ->
            bumpInteractionInputTimer()
            false
        }
        input.isLongClickable = true
        input.setOnLongClickListener {
            performHapticFeedback()
            showInputActionsPopup(input)
            true
        }

        val action = ImageView(this).apply {
            setImageResource(R.drawable.ic_mic)
            setColorFilter(Color.WHITE)
            scaleType = ImageView.ScaleType.CENTER_INSIDE
            setPadding(dp(9), dp(9), dp(9), dp(9))
            contentDescription = "按住录音"
            background = null
            setOnClickListener {
                bumpInteractionInputTimer()
                when {
                    interactionMode && voiceContinuous && voiceActive -> {
                        // 持续监听会话进行中：再点一次停止（若正在录当前这段则先收尾发送）
                        stopContinuousVoiceSession()
                    }
                    interactionMode && voiceActive -> stopVoiceInput()
                    interactionMode && isAssistantAudioActive() -> {
                        // 豆包式 barge-in：停掉当前回复/播报并立即进入持续监听
                        bargeInStopAssistant()
                        hideKeyboard()
                        closeTray()
                        voiceContinuous = true
                        startVoiceInput()
                        updateActionButton()
                    }
                    aiResponding -> cancelAiResponse()
                    hasSendableContent() -> sendTypedInput()
                    interactionMode -> {
                        // 交互模式：点击开启持续监听（实时转写 + 自动分段发送 + 回复后自动继续听）
                        hideKeyboard()
                        closeTray()
                        if (isAssistantAudioActive()) bargeInStopAssistant()
                        voiceContinuous = true
                        startVoiceInput()
                        updateActionButton()
                    }
                }
            }
            setOnTouchListener { _, event ->
                bumpInteractionInputTimer()
                // 交互模式统一走点击开关；非交互模式保留长按录音
                if (aiResponding || hasSendableContent() || interactionMode) return@setOnTouchListener false
                when (event.actionMasked) {
                    MotionEvent.ACTION_DOWN -> {
                        if (!voiceActive) { hideKeyboard(); closeTray(); startVoiceInput() }
                        true
                    }
                    MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                        if (voiceActive) stopVoiceInput()
                        true
                    }
                    else -> false
                }
            }
        }
        actionButton = action

        val modeBtn = TextView(this).apply {
            text = "↑"
            textSize = 15f
            setTextColor(0xFFB9C0D4.toInt())
            gravity = Gravity.CENTER
            setPadding(dp(10), dp(4), dp(6), dp(4))
            contentDescription = "切换交互模式"
            setOnClickListener { showModeSheet() }
        }
        modeButtonView = modeBtn

        val plus = ImageView(this).apply {
            setImageResource(R.drawable.ic_add)
            setColorFilter(0xFFB9C0D4.toInt())
            scaleType = ImageView.ScaleType.CENTER_INSIDE
            setPadding(dp(9), dp(9), dp(9), dp(9))
            contentDescription = "工具栏"
            background = null
            setOnClickListener {
                bumpInteractionInputTimer()
                if (trayBox?.visibility == View.VISIBLE) {
                    closeTray()
                } else {
                    hideKeyboard()
                    showToolsPage()
                    trayBox?.visibility = View.VISIBLE
                    rotation = 45f
                    root.post { adjustPanelLayout() }
                }
            }
        }
        plusButton = plus

        input.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
            override fun afterTextChanged(s: Editable?) {
                bumpInteractionInputTimer()
                updateActionButton()
                input.requestLayout()
                panelView?.post { adjustPanelLayout() }
            }
        })

        inputRow.addView(modeBtn, LinearLayout.LayoutParams(dp(34), dp(40)))
        inputRow.addView(inputArea, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        inputRow.addView(action, LinearLayout.LayoutParams(dp(38), dp(38)))
        inputRow.addView(plus, LinearLayout.LayoutParams(dp(38), dp(38)))
        updateActionButton()

        // 胶囊外框：把附件预览栏包进输入框（有附件时上边界自动上移）
        val inputCapsule = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = dp(26).toFloat()
                setColor(0xFF262A33.toInt())
            }
            setPadding(dp(8), dp(4), dp(8), dp(4))
        }
        inputCapsule.addView(attachScroll, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = dp(2); bottomMargin = dp(2) })
        inputCapsule.addView(inputRow, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))
        inputCapsuleView = inputCapsule

        // ---- 工具托盘（＋ 展开；位于输入栏下方）：工具页 / 画板页 整页切换 ----
        val tray = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = dp(18).toFloat()
                setColor(0xF21A1D29.toInt())
                setStroke(dp(1), 0x1AFFFFFF.toInt())
            }
            setPadding(dp(10), dp(10), dp(10), dp(10))
            visibility = View.GONE
        }

        fun pluginTile(icon: String, label: String, iconSize: Int = 21, labelSize: Float = 10.5f,
                       onClick: () -> Unit): LinearLayout {
            val tile = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER
                setPadding(dp(4), dp(8), dp(4), dp(8))
                background = GradientDrawable().apply {
                    cornerRadius = dp(16).toFloat()
                    setColor(0x1FFFFFFF.toInt())
                    setStroke(dp(1), 0x14FFFFFF.toInt())
                }
                setOnClickListener { onClick() }
            }
            tile.addView(TextView(this).apply {
                text = icon; textSize = iconSize.toFloat(); gravity = Gravity.CENTER
            })
            tile.addView(TextView(this).apply {
                text = label; textSize = labelSize; setTextColor(0xFFCDD3E4.toInt())
                gravity = Gravity.CENTER; setPadding(0, dp(4), 0, 0)
            })
            return tile
        }

        val toolsPage = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        toolsPage.addView(TextView(this).apply {
            text = "小工具 / 插件"
            textSize = 10f
            setTextColor(0xFF8F96AB.toInt())
            setPadding(dp(4), 0, dp(4), dp(8))
        })
        val toolsRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        fun addTool(icon: String, label: String, onClick: () -> Unit): TextView {
            val tile = pluginTile(icon, label, onClick = onClick)
            toolsRow.addView(
                tile,
                LinearLayout.LayoutParams(0, dp(72), 1f).apply { marginStart = if (toolsRow.childCount == 0) 0 else dp(8) }
            )
            return tile.getChildAt(0) as TextView
        }
        addTool("✏️", "画板") { showCanvasInHistory() }
        addTool("📷", "拍照") { launchPicker(AttachmentPickerActivity.KIND_CAMERA) }
        addTool("📎", "文件") { launchPicker(AttachmentPickerActivity.KIND_FILES) }
        // 语音播报开关（icon 随状态切换）
        val ttsTile = pluginTile(if (ttsEnabled) "🔊" else "🔇", "语音播报", onClick = { toggleTts() })
        ttsIconView = ttsTile.getChildAt(0) as TextView
        toolsRow.addView(
            ttsTile,
            LinearLayout.LayoutParams(0, dp(72), 1f).apply { marginStart = dp(8) }
        )
        toolsPage.addView(toolsRow)
        toolsPageRef = toolsPage
        tray.addView(toolsPage)

        trayBox = tray

        // ---- 组装（自上而下） ----
        bottom.addView(historyBox, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply {
            marginStart = dp(8); marginEnd = dp(8); bottomMargin = dp(6)
        })
        bottom.addView(inputCapsule, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))
        inputRowView = inputCapsule
        bottom.addView(tray, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = dp(8) })

        root.addView(
            bottom,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM
            )
        )
        root.addView(avatar, FrameLayout.LayoutParams(dp(76), dp(76), Gravity.TOP or Gravity.START).apply {
            leftMargin = resources.displayMetrics.widthPixels - dp(76) - dp(16)
            topMargin = resources.displayMetrics.heightPixels - dp(240)
        })
        // ---- 交互模式：正常比例角色 2.5D 动态视图 ----
        val character = InteractiveCharacterView(this).apply {
            visibility = View.GONE
            onCharacterTap = {
                val picks = listOf("happy", "wink", "pout", "surprised")
                val pick = picks[tapExpressionIndex % picks.size]
                tapExpressionIndex++
                setExpression(pick)
                scheduleExpressionReset(3_500L)
            }
        }
        interactionView = character
        val charHint = FrameLayout(this).apply {
            visibility = View.GONE
            setOnClickListener { showInteractionChat() }
        }
        charHint.addView(TextView(this).apply {
            text = "轻点底部唤出输入栏 · 轻点角色互动"
            textSize = 11f
            setTextColor(0xFFE3E8F7.toInt())
            gravity = Gravity.CENTER
            setPadding(dp(12), dp(7), dp(12), dp(7))
            background = GradientDrawable().apply {
                cornerRadius = dp(16).toFloat()
                setColor(0xB3101218.toInt())
                setStroke(dp(1), 0x22FFFFFF.toInt())
            }
        }, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.CENTER_HORIZONTAL or Gravity.BOTTOM
        ).apply { bottomMargin = dp(22) })
        interactionHintView = charHint
        val charSpeech = TextView(this).apply {
            textSize = 13f
            setTextColor(Color.WHITE)
            setLineSpacing(0f, 1.15f)
            gravity = Gravity.CENTER
            setPadding(dp(12), dp(8), dp(12), dp(8))
            maxWidth = dp(300)
            maxLines = 5
            ellipsize = android.text.TextUtils.TruncateAt.END
            background = GradientDrawable().apply {
                cornerRadius = dp(16).toFloat()
                setColor(0xE61A1D29.toInt())
                setStroke(dp(1), 0x2AFFFFFF.toInt())
            }
            visibility = View.GONE
            setOnClickListener { showInteractionChat() }
        }
        interactionSpeechView = charSpeech
        root.addView(character, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT
        ))
        root.addView(charSpeech, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL
        ).apply { bottomMargin = dp(88) })
        root.addView(charHint, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, dp(84), Gravity.BOTTOM
        ))
        val charChip = TextView(this).apply {
            visibility = View.GONE
            textSize = 11.5f
            setTextColor(0xFFE3E8F7.toInt())
            setPadding(dp(12), dp(6), dp(12), dp(6))
            background = GradientDrawable().apply {
                cornerRadius = dp(16).toFloat()
                setColor(0xB3101218.toInt())
                setStroke(dp(1), 0x33FFFFFF.toInt())
            }
            setOnClickListener { showCharacterSheet() }
        }
        characterChipView = charChip
        root.addView(charChip, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.TOP or Gravity.CENTER_HORIZONTAL
        ).apply { topMargin = dp(14) })
        updateCharacterChip()
        // 交互模式执行提醒：Live2D 角色头顶进度条/工具状态（非文字执行时也可见）
        val interactionExec = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(12), dp(6), dp(12), dp(6))
            background = GradientDrawable().apply {
                cornerRadius = dp(16).toFloat()
                setColor(0xE61A1D29.toInt())
                setStroke(dp(1), 0x554F7BFF.toInt())
            }
            visibility = View.GONE
        }
        val interactionSpinner = ProgressBar(this).apply {
            isIndeterminate = true
            indeterminateTintList = ColorStateList.valueOf(0xFF8FB0FF.toInt())
        }
        val interactionLabel = TextView(this).apply {
            text = "执行中…"
            textSize = 12f
            setTextColor(0xFFF1F4FF.toInt())
            maxLines = 1
            maxWidth = dp(280)
            ellipsize = android.text.TextUtils.TruncateAt.END
            setPadding(dp(7), 0, 0, 0)
        }
        interactionExec.addView(interactionSpinner, LinearLayout.LayoutParams(dp(15), dp(15)))
        interactionExec.addView(interactionLabel, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        interactionExecBadge = interactionExec
        interactionExecLabel = interactionLabel
        root.addView(interactionExec, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT,
            FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.TOP or Gravity.CENTER_HORIZONTAL
        ).apply { topMargin = dp(72) })
        ViewCompat.setOnApplyWindowInsetsListener(root) { _, insets ->
            val nav = insets.getInsets(WindowInsetsCompat.Type.navigationBars()).bottom
            val statusTop = insets.getInsets(WindowInsetsCompat.Type.statusBars()).top
            bottom.setPadding(0, statusTop + dp(8), 0, nav + dp(12))
            bottom.translationY = 0f
            insets
        }
        applyHistoryModeUI()
        AttachmentBus.listener = { item ->
            handler.post {
                if (attachments.none { it.id == item.id }) attachments.add(item)
                android.util.Log.i("BubbleOverlay", "attach add id=${item.id} total=${attachments.size}")
                renderAttachmentBar()
                root.post { adjustPanelLayout() }
            }
        }
        AttachmentBus.updateListener = { id, path, size ->
            handler.post {
                val idx = attachments.indexOfFirst { it.id == id }
                android.util.Log.i("BubbleOverlay", "attach update id=$id idx=$idx")
                if (idx >= 0) {
                    attachments[idx] = attachments[idx].copy(path = path, size = size)
                    renderAttachmentBar()
                }
            }
        }
        AttachmentBus.removeListener = { id ->
            handler.post {
                attachments.removeAll { it.id == id }
                renderAttachmentBar()
                notifyUser("附件上传失败")
                root.post { adjustPanelLayout() }
            }
        }
        return root
    }

    private var toolsPageRef: LinearLayout? = null
    private var canvasPageRef: LinearLayout? = null

    private fun showToolsPage() {
        toolsPageRef?.visibility = View.VISIBLE
        canvasPageRef?.visibility = View.GONE
    }

    private fun closeTray() {
        trayBox?.visibility = View.GONE
        plusButton?.rotation = 0f
        panelView?.post { adjustPanelLayout() }
    }

    /** 点击画板：复用历史折叠框区域进入画板（不再显示在输入栏下方）。 */
    private fun showCanvasInHistory() {
        hideKeyboard()
        closeTray()
        canvasActive = true
        sketchPad?.clear()
        applyHistoryModeUI()
        adjustPanelLayout()
        panelView?.post { adjustPanelLayout() }
    }

    private fun cancelSketch() {
        canvasActive = false
        sketchPad?.clear()
        historyExpanded = true
        applyHistoryModeUI()
        adjustPanelLayout()
        panelView?.post { adjustPanelLayout() }
        if (historyExpanded) historyScroll?.post { historyScroll?.fullScroll(View.FOCUS_DOWN) }
    }

    private fun applyHistoryModeUI() {
        val expanded = historyExpanded && !canvasActive
        historyHeaderView?.visibility = if (expanded) View.VISIBLE else View.GONE
        historyScroll?.visibility = if (expanded) View.VISIBLE else View.GONE
        // scrollWrap 与 canvasBox 都是 weight=1；不隐藏 scrollWrap 会在画板模式下平分高度，
        // 导致画板顶部出现大片空白、实际绘图区只剩一半
        historyScrollWrap?.visibility = if (expanded) View.VISIBLE else View.GONE
        historyArrowRow?.visibility = if (canvasActive) View.GONE else View.VISIBLE
        canvasBoxView?.visibility = if (canvasActive) View.VISIBLE else View.GONE
        arrowButton?.setImageResource(if (historyExpanded) R.drawable.ic_expand_more else R.drawable.ic_chevron_up)
        arrowButton?.contentDescription = if (historyExpanded) "收起对话记录" else "展开对话记录"
        if (expanded) {
            historyScroll?.post { updateHistoryScrollButtons() }
        } else {
            scrollUpButton?.visibility = View.GONE
            scrollDownButton?.visibility = View.GONE
        }
    }

    /** 对话记录超屏时：非顶部显示 ↑、非底部显示 ↓；收起/画板时隐藏。 */
    private fun updateHistoryScrollButtons() {
        val s = historyScroll ?: return
        val up = scrollUpButton ?: return
        val down = scrollDownButton ?: return
        val expanded = historyExpanded && !canvasActive && s.visibility == View.VISIBLE
        val childH = s.getChildAt(0)?.height ?: 0
        val maxScroll = (childH - s.height).coerceAtLeast(0)
        val show = expanded && s.height > 0 && maxScroll > dp(4)
        up.visibility = if (show && s.scrollY > dp(6)) View.VISIBLE else View.GONE
        down.visibility = if (show && s.scrollY < maxScroll - dp(6)) View.VISIBLE else View.GONE
    }

    private fun toggleTts() {
        ttsEnabled = !ttsEnabled
        getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).edit()
            .putBoolean(KEY_TTS_ENABLED, ttsEnabled).apply()
        if (!ttsEnabled) {
            stopSpeak()
        }
        ttsIconView?.text = if (ttsEnabled) "🔊" else "🔇"
        notifyUser(if (ttsEnabled) "语音播报已开启" else "语音播报已关闭")
    }

    private var pickerActive = false

    private fun launchPicker(kind: String) {
        hideKeyboard()
        closeTray()
        // 选择器/相机是普通 Activity，会被 TYPE_APPLICATION_OVERLAY 悬浮窗盖住 →
        // 打开期间彻底移除面板与气泡，返回后自动重开面板
        pickerActive = true
        AttachmentBus.onPickerFinished = {
            handler.post {
                if (pickerActive) {
                    pickerActive = false
                    if (!panelShown) {
                        showPanel()
                        if (interactionMode) showInteractionInput(showKeyboard = false)
                    }
                    panelView?.post { adjustPanelLayout() }
                }
            }
        }
        hidePanel()
        hideBubbleForPanel()  // hidePanel 会显示贴边气泡，这里再收起（保留引用，关面板时恢复）
        runCatching {
            startActivity(
                Intent(this, AttachmentPickerActivity::class.java).apply {
                    putExtra(AttachmentPickerActivity.EXTRA_KIND, kind)
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_MULTIPLE_TASK)
                }
            )
        }.onFailure {
            AttachmentBus.onPickerFinished = null
            pickerActive = false
            if (!panelShown) showPanel()
            notifyUser("无法打开选择器")
        }
    }

    private fun attachmentsUploading(): Boolean {
        val now = System.currentTimeMillis()
        val stale = attachments.filter { it.path.isBlank() && now - it.createdAtMs > 60_000L }
        if (stale.isNotEmpty()) {
            attachments.removeAll(stale.toSet())
            renderAttachmentBar()
            notifyUser("有 ${stale.size} 个附件上传超时，已移除")
        }
        val uploading = attachments.any { it.path.isBlank() }
        if (uploading) {
            android.util.Log.i("BubbleOverlay", "attachmentsUploading: " +
                attachments.joinToString { "${it.id}:${it.name}:path='${it.path}'" })
        }
        return uploading
    }

    /** 键盘/托盘/画板变化时动态调整历史框高度，保证输入栏总在键盘上方可见。 */
    private fun adjustPanelLayout() {
        val root = panelView ?: return
        val bottom = panelBottom ?: return
        val box = historyBoxView ?: return
        val rootH = root.height
        if (rootH <= 0) return
        var fixed = bottom.paddingTop + bottom.paddingBottom
        for (i in 0 until bottom.childCount) {
            val c = bottom.getChildAt(i)
            if (c === box) continue
            if (c.visibility != View.VISIBLE) continue
            val lp = c.layoutParams as? LinearLayout.LayoutParams
            fixed += c.height + (lp?.topMargin ?: 0) + (lp?.bottomMargin ?: 0)
        }
        val boxLp = box.layoutParams as? LinearLayout.LayoutParams ?: return
        val boxMargins = boxLp.topMargin + boxLp.bottomMargin
        val avail = (rootH - fixed - boxMargins - dp(2)).coerceAtLeast(dp(34))
        if (canvasActive) {
            val target = minOf(avail, dp(250)).coerceAtLeast(dp(140))
            if (boxLp.height != target) { boxLp.height = target; box.requestLayout() }
        } else if (historyExpanded) {
            val maxH = (resources.displayMetrics.heightPixels * 0.40f).toInt()
            val target = avail.coerceIn(dp(64), maxH)
            if (boxLp.height != target) { boxLp.height = target; box.requestLayout() }
        } else {
            if (boxLp.height != LinearLayout.LayoutParams.WRAP_CONTENT) {
                boxLp.height = LinearLayout.LayoutParams.WRAP_CONTENT
                box.requestLayout()
            }
        }
        historyScroll?.post { updateHistoryScrollButtons() }
        positionAvatarIfNeeded()
    }

    /** Q版陪伴助手：首次放到输入栏上方右侧，之后保持用户拖动位置并夹在屏内。 */
    private fun positionAvatarIfNeeded() {
        val root = panelView ?: return
        val av = panelAvatar ?: return
        val lp = av.layoutParams as? FrameLayout.LayoutParams ?: return
        if (root.width <= 0 || root.height <= 0) return
        if (avatarUserDragged) {
            val maxX = (root.width - av.width).coerceAtLeast(0)
            val maxY = (root.height - av.height).coerceAtLeast(0)
            val nx = lp.leftMargin.coerceIn(0, maxX)
            val ny = lp.topMargin.coerceIn(0, maxY)
            if (nx != lp.leftMargin || ny != lp.topMargin) {
                lp.leftMargin = nx; lp.topMargin = ny; av.layoutParams = lp
            }
            return
        }
        // 用户未拖动时始终跟随在输入胶囊（含附件/多行文字）上方
        val inputRow = inputRowView ?: return
        if (inputRow.height <= 0) return
        val rootLoc = IntArray(2); root.getLocationInWindow(rootLoc)
        val inLoc = IntArray(2); inputRow.getLocationInWindow(inLoc)
        val inputTopInRoot = inLoc[1] - rootLoc[1]
        val nx = (root.width - dp(76) - dp(16)).coerceAtLeast(0)
        val ny = (inputTopInRoot - dp(76) - dp(4)).coerceAtLeast(dp(8))
        if (nx != lp.leftMargin || ny != lp.topMargin) {
            lp.leftMargin = nx; lp.topMargin = ny; av.layoutParams = lp
        }
        avatarPositioned = true
    }

    private fun renderAttachmentBar() {
        val row = attachmentRow ?: return
        row.removeAllViews()
        val bar = attachmentBar ?: return
        if (attachments.isEmpty() && quotedMessages.isEmpty()) {
            bar.visibility = View.GONE
            updateActionButton()
            return
        }
        bar.visibility = View.VISIBLE
        quotedMessages.forEach { q ->
            row.addView(buildQuoteCard(q),
                LinearLayout.LayoutParams(dp(150), dp(72)).apply { marginEnd = dp(8) })
        }
        attachments.forEach { item ->
            row.addView(buildAttachmentCard(item),
                LinearLayout.LayoutParams(dp(72), dp(72)).apply { marginEnd = dp(8) })
        }
        updateActionButton()
    }

    private fun buildQuoteCard(q: QuoteRef): View {
        val card = FrameLayout(this).apply {
            background = GradientDrawable().apply {
                cornerRadius = dp(12).toFloat()
                setColor(0xFF2A2E3A.toInt())
                setStroke(dp(1), 0x33FFFFFF.toInt())
            }
        }
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(9), dp(8), dp(26), dp(8))
        }
        col.addView(TextView(this).apply {
            text = "💬 引用 · ${q.author}"
            textSize = 9.5f
            setTextColor(0xFF9AA1B8.toInt())
            maxLines = 1
        })
        col.addView(TextView(this).apply {
            text = q.text
            textSize = 10.5f
            setTextColor(Color.WHITE)
            maxLines = 2
            ellipsize = android.text.TextUtils.TruncateAt.END
            setPadding(0, dp(3), 0, 0)
        })
        card.addView(col, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT,
            FrameLayout.LayoutParams.MATCH_PARENT
        ))
        val del = TextView(this).apply {
            text = "×"
            textSize = 11f
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(0xCC000000.toInt())
            }
            setOnClickListener {
                quotedMessages.remove(q)
                renderAttachmentBar()
                panelView?.post { adjustPanelLayout() }
            }
        }
        card.addView(del, FrameLayout.LayoutParams(dp(20), dp(20), Gravity.TOP or Gravity.END).apply {
            topMargin = dp(2); rightMargin = dp(2)
        })
        return card
    }

    private fun buildAttachmentCard(item: AttachmentItem): View {
        val card = FrameLayout(this).apply {
            background = GradientDrawable().apply {
                cornerRadius = dp(12).toFloat()
                setColor(0xFF2A2E3A.toInt())
            }
            clipToOutline = true
        }
        if (item.preview != null) {
            card.addView(
                ImageView(this).apply {
                    setImageBitmap(item.preview)
                    scaleType = ImageView.ScaleType.CENTER_CROP
                },
                FrameLayout.LayoutParams(
                    FrameLayout.LayoutParams.MATCH_PARENT,
                    FrameLayout.LayoutParams.MATCH_PARENT
                )
            )
        } else {
            val icon = when (item.kind) {
                "video" -> "🎬"
                "image" -> "🖼️"
                "audio" -> "🎙️"
                else -> "📄"
            }
            val col = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER
                setPadding(dp(2), dp(2), dp(2), dp(2))
            }
            col.addView(TextView(this).apply {
                text = icon; textSize = 22f; gravity = Gravity.CENTER
            })
            col.addView(TextView(this).apply {
                text = item.name.take(10)
                textSize = 8.5f
                setTextColor(0xFFD9DCE8.toInt())
                gravity = Gravity.CENTER
                maxLines = 1
                ellipsize = android.text.TextUtils.TruncateAt.END
            })
            card.addView(col, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            ))
        }
        val del = TextView(this).apply {
            text = "×"
            textSize = 11f
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(0xCC000000.toInt())
            }
            setOnClickListener {
                attachments.remove(item)
                renderAttachmentBar()
                panelView?.post { adjustPanelLayout() }
            }
        }
        card.addView(
            del,
            FrameLayout.LayoutParams(dp(20), dp(20), Gravity.TOP or Gravity.END).apply {
                topMargin = dp(2); rightMargin = dp(2)
            }
        )
        return card
    }

    private fun buildMessageWithAttachments(original: String): String {
        val parts = mutableListOf<String>()
        if (original.isNotBlank()) parts.add(original)
        quotedMessages.forEach { q -> parts.add("（引用 ${q.author}：「${q.text}」）") }
        attachments.forEach { parts.add("（附件：${it.name} → ${it.path}）") }
        return parts.joinToString("\n")
    }

    private fun clearAttachments() {
        attachments.clear()
        quotedMessages.clear()
        renderAttachmentBar()
        panelView?.post { adjustPanelLayout() }
    }

    private fun hasSendableContent(): Boolean =
        inputField?.text?.isNullOrBlank() == false ||
            attachments.isNotEmpty() || quotedMessages.isNotEmpty()

    private fun toggleHistory() {
        if (canvasActive) return
        historyExpanded = !historyExpanded
        applyHistoryModeUI()
        adjustPanelLayout()
        panelView?.post { adjustPanelLayout() }
        if (historyExpanded) {
            historyScroll?.post { historyScroll?.fullScroll(View.FOCUS_DOWN) }
        }
        // 展开 = 用户在看对话记录：重置交互模式自动收起计时；收起后再按空闲重新计时
        bumpInteractionInputTimer()
        if (!historyExpanded) resetInteractionInputAutoHide()
    }

    private fun attachSketch() {
        val pad = sketchPad ?: return
        if (!pad.hasInk()) {
            notifyUser("画板还是空的")
            return
        }
        val bytes = pad.toPngBytes()
        val name = "sketch-" + SimpleDateFormat("yyyyMMdd-HHmmss", Locale.getDefault()).format(Date()) + ".png"
        val preview = android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
        val id = AttachmentBus.nextId()
        // 立即放占位卡片到附件预览栏（缩略图秒出），上传后台完成再回填路径
        AttachmentBus.publish(
            AttachmentItem(
                id = id, path = "", name = name, mime = "image/png",
                size = bytes.size.toLong(), preview = preview,
            )
        )
        pad.clear()
        canvasActive = false
        historyExpanded = true
        applyHistoryModeUI()
        notifyUser("草图已添加")
        adjustPanelLayout()
        panelView?.post { adjustPanelLayout() }
        historyScroll?.post { historyScroll?.fullScroll(View.FOCUS_DOWN) }
        serviceScope.launch(Dispatchers.IO) {
            val path = runCatching {
                NijiBridge.uploadFileSync(applicationContext, name, "image/png", bytes)
            }.getOrNull() ?: runCatching {
                NijiBridge.uploadSketchSync(applicationContext, bytes)
            }.getOrNull()
            if (path != null) AttachmentBus.publishUpdate(id, path, bytes.size.toLong())
            else AttachmentBus.publishFailed(id)
        }
    }

    /** ↑ 模式选择（对话 / 交互占位）。 */
    private var modeSheetViews: List<View>? = null

    /** ↑ 模式选择：WindowManager 悬浮 bottom sheet（Service 里 AlertDialog 不显示）。 */
    private fun showModeSheet() {
        if (modeSheetViews != null) return
        hideKeyboard()
        closeTray()
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager

        val backdrop = FrameLayout(this).apply {
            setBackgroundColor(0x88000000.toInt())
            setOnClickListener { closeModeSheet() }
        }
        val sheet = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = dp(24).toFloat()
                setColor(0xF71A1D29.toInt())
                setStroke(dp(1), 0x1AFFFFFF.toInt())
            }
            setPadding(dp(14), dp(12), dp(14), dp(14))
        }
        sheet.addView(TextView(this).apply {
            text = "选择交互模式"
            textSize = 12f
            setTextColor(0xFF9AA1B8.toInt())
            setPadding(dp(6), dp(2), dp(6), dp(10))
        })
        val service = this@BubbleOverlayService
        fun modeCard(icon: String, title: String, desc: String, onPick: () -> Unit) {
            val card = LinearLayout(service).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(12), dp(11), dp(12), dp(11))
                background = GradientDrawable().apply {
                    cornerRadius = dp(16).toFloat()
                    setColor(0x14FFFFFF.toInt())
                    setStroke(dp(1), 0x1AFFFFFF.toInt())
                }
                setPadding(dp(12), dp(11), dp(12), dp(11))
                setOnClickListener { closeModeSheet(); onPick() }
            }
            card.addView(TextView(service).apply {
                text = icon
                textSize = 19f
                setPadding(0, 0, dp(12), 0)
            })
            val txtCol = LinearLayout(service).apply {
                orientation = LinearLayout.VERTICAL
            }
            txtCol.addView(TextView(service).apply {
                text = title
                textSize = 12.5f
                setTextColor(Color.WHITE)
                setTypeface(null, Typeface.BOLD)
            })
            txtCol.addView(TextView(service).apply {
                text = desc
                textSize = 10.5f
                setTextColor(0xFF9AA1B8.toInt())
                setPadding(0, dp(2), 0, 0)
            })
            card.addView(txtCol, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            sheet.addView(card, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(8) })
        }
        modeCard("💬", "对话模式", "气泡面板 · 文字 / 语音 / 收藏") {
            setInteractionMode(false)
            setVoiceSampleMode(false)
            notifyUser("已切换到对话模式")
        }
        modeCard("👤", "交互模式", "正常比例角色 · 动作互动 · 点底部唤出输入") {
            setInteractionMode(true)
        }
        modeCard("🎙️", "语音样本模式", "长按录音 → 上传原始 WAV 附件 + 转写文字（用于换声线/克隆）") {
            setInteractionMode(false)
            setVoiceSampleMode(true)
            notifyUser("已切换到语音样本模式：录音松手会附加 WAV 文件")
        }
        modeCard("👧", "切换角色", "霓霓 / 小柚 / 小葵 / 澪 / 零 · 人格与形象一起换") {
            showCharacterSheet()
        }
        modeCard("🧰", "工具授权", "选择开放给霓霓的 tools（仅本机手动开关）") {
            showToolAuthSheet()
        }

        val lpBack = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        )
        val lpSheet = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.BOTTOM
        }
        wm.addView(backdrop, lpBack)
        wm.addView(sheet, lpSheet)
        modeSheetViews = listOf(backdrop, sheet)
    }

    private fun setVoiceSampleMode(enabled: Boolean) {
        voiceSampleMode = enabled
        if (enabled) {
            interactionMode = false
            interactionChatVisible = false
            applyInteractionUi()
        }
        updateModeButton()
    }

    private fun setInteractionMode(enabled: Boolean, announce: Boolean = true) {
        if (!enabled && (voiceActive || voiceContinuous || voiceWaitingReply)) abortVoiceSession()
        interactionMode = enabled
        if (enabled) voiceSampleMode = false
        interactionChatVisible = enabled && panelShown
        if (enabled) historyExpanded = false
        if (!enabled) hideKeyboard()
        closeTray()
        closeModeSheet()
        applyInteractionUi()
        if (enabled) resetInteractionInputAutoHide() else cancelInteractionInputAutoHide()
        updateModeButton()
        if (announce) notifyUser(if (enabled) "已进入交互模式：点角色互动，底部输入栏 30 秒无操作会收起" else "已切换到对话模式")
    }

    private fun updateModeButton() {
        modeButtonView?.text = when {
            interactionMode -> "◆"
            voiceSampleMode -> "🎙"
            else -> "↑"
        }
        modeButtonView?.contentDescription = when {
            interactionMode -> "交互模式（点此切换）"
            voiceSampleMode -> "语音样本模式（点此切换）"
            else -> "切换交互模式"
        }
    }

    private fun applyInteractionUi() {
        val bottom = panelBottom
        val hint = interactionHintView
        val speech = interactionSpeechView
        val char = interactionView
        if (interactionMode) {
            if (interactionChatVisible) {
                bottom?.visibility = View.VISIBLE
                hint?.visibility = View.GONE
                panelAvatar?.visibility = View.GONE
                applyHistoryModeUI()
            } else {
                bottom?.visibility = View.GONE
                hint?.visibility = if (panelShown) View.VISIBLE else View.GONE
                panelAvatar?.visibility = View.GONE
                speech?.visibility = View.GONE
            }
            char?.visibility = View.VISIBLE
            char?.setCharacter(currentCharacterId)
            char?.setMood(lastExpressionState)
            char?.start()
            characterChipView?.visibility = if (panelShown) View.VISIBLE else View.GONE
            if (panelShown) characterChipView?.bringToFront()
            if (interactionChatVisible) {
                // 角色是 MATCH_PARENT WebView，必须把输入栏/按钮提到最上层，否则触摸全被角色吃掉
                bottom?.visibility = View.VISIBLE
                bottom?.bringToFront()
            }
            if (panelShown && interactionChatVisible) panelView?.post { adjustPanelLayout() }
        } else {
            char?.stop()
            char?.visibility = View.GONE
            hint?.visibility = View.GONE
            speech?.visibility = View.GONE
            characterChipView?.visibility = View.GONE
            panelAvatar?.visibility = View.VISIBLE
            bottom?.visibility = View.VISIBLE
            bottom?.bringToFront()
            interactionChatVisible = false
            applyHistoryModeUI()
            if (panelShown) panelBottom?.post { adjustPanelLayout() }
        }
        if (!interactionMode || !interactionChatVisible) cancelInteractionInputAutoHide()
        updateExecutionUi()
    }

    private fun showInteractionChat() {
        if (!interactionMode) return
        showInteractionInput(showKeyboard = true)
    }

    private fun showInteractionInput(showKeyboard: Boolean) {
        if (!interactionMode) return
        // 交互模式输入栏默认收起对话历史，避免历史面板遮住角色
        interactionChatVisible = true
        historyExpanded = false
        applyInteractionUi()
        panelBottom?.post { adjustPanelLayout() }
        if (showKeyboard) inputField?.let { showKeyboard(it) }
        resetInteractionInputAutoHide()
    }

    private fun cancelInteractionInputAutoHide() {
        interactionInputHideRunnable?.let { handler.removeCallbacks(it) }
        interactionInputHideRunnable = null
    }

    private fun resetInteractionInputAutoHide(delayMs: Long = 30_000L) {
        cancelInteractionInputAutoHide()
        if (!interactionMode || !interactionChatVisible || !panelShown) return
        val runnable = object : Runnable {
            override fun run() {
                if (!panelShown || !interactionMode || !interactionChatVisible) return
                if (historyExpanded) {
                    // 用户正展开对话记录在阅读：不自动收起，稍后继续检查（收起/操作会重置计时）
                    handler.postDelayed(this, delayMs)
                    return
                }
                // 30s 未操作输入栏且没在看历史：收起输入栏，恢复底部「轻点唤出输入栏」提示
                interactionChatVisible = false
                hideKeyboard()
                applyInteractionUi()
                panelBottom?.post { adjustPanelLayout() }
            }
        }
        interactionInputHideRunnable = runnable
        handler.postDelayed(runnable, delayMs)
    }

    private fun bumpInteractionInputTimer() {
        if (interactionMode && interactionChatVisible) resetInteractionInputAutoHide()
    }

    private fun cleanInteractionSpeech(text: String): String =
        text.lines().filterNot {
            it.trim().startsWith("（附件：") || it.trim().startsWith("（引用 ")
        }.joinToString(" ").trim()

    private fun paginateInteractionSpeech(text: String, maxChars: Int = 64): List<String> {
        val clean = text.trim()
        if (clean.length <= maxChars) return listOf(clean)
        val pages = mutableListOf<String>()
        var start = 0
        while (start < clean.length) {
            var end = minOf(clean.length, start + maxChars)
            if (end < clean.length) {
                var cut = -1
                for (i in end - 1 downTo (start + maxChars / 2)) {
                    if (clean[i] in "。！？!?；;\n") { cut = i + 1; break }
                }
                if (cut < 0) {
                    for (i in end - 1 downTo (start + maxChars / 2)) {
                        if (clean[i] in "，,、：: ") { cut = i + 1; break }
                    }
                }
                if (cut > start) end = cut
            }
            val piece = clean.substring(start, end).trim()
            if (piece.isNotEmpty()) pages.add(piece)
            start = end
        }
        return pages.ifEmpty { listOf(clean) }
    }

    private fun cancelInteractionSpeechTimers() {
        interactionSpeechHide?.let { handler.removeCallbacks(it) }
        interactionSpeechHide = null
        interactionSpeechPageRunnable?.let { handler.removeCallbacks(it) }
        interactionSpeechPageRunnable = null
    }

    private fun renderInteractionSpeechPage() {
        val view = interactionSpeechView ?: return
        val page = interactionSpeechPages.getOrNull(interactionSpeechPageIndex) ?: return
        view.text = page
        view.visibility = View.VISIBLE
    }

    private fun scheduleInteractionSpeechPage(delayMs: Long = 3_200L) {
        interactionSpeechPageRunnable?.let { handler.removeCallbacks(it) }
        if (interactionSpeechPageIndex >= interactionSpeechPages.lastIndex) return
        val runnable = Runnable {
            if (!interactionMode || interactionChatVisible || !panelShown) return@Runnable
            val view = interactionSpeechView ?: return@Runnable
            if (view.visibility != View.VISIBLE) return@Runnable
            if (interactionSpeechPageIndex < interactionSpeechPages.lastIndex) {
                interactionSpeechPageIndex++
                renderInteractionSpeechPage()
                if (interactionSpeechPageIndex < interactionSpeechPages.lastIndex) {
                    scheduleInteractionSpeechPage()
                } else {
                    scheduleInteractionSpeechHide(6_000L)
                }
            }
        }
        interactionSpeechPageRunnable = runnable
        handler.postDelayed(runnable, delayMs)
    }

    private fun scheduleInteractionSpeechHide(delayMs: Long = 8_000L) {
        interactionSpeechHide?.let { handler.removeCallbacks(it) }
        val hide = object : Runnable {
            override fun run() {
                val view = interactionSpeechView ?: return
                if (!panelShown || !interactionMode || interactionChatVisible) return
                if (speechPlaying || aiResponding) {
                    handler.postDelayed(this, 1_500L)
                } else {
                    view.visibility = View.GONE
                }
            }
        }
        interactionSpeechHide = hide
        handler.postDelayed(hide, delayMs)
    }

    private fun showInteractionSpeech(text: String) {
        if (!interactionMode || interactionChatVisible) return
        val view = interactionSpeechView ?: return
        val clean = cleanInteractionSpeech(text)
        if (clean.isEmpty()) return
        if (clean == interactionSpeechFullText && view.visibility == View.VISIBLE) return
        val continuation = interactionSpeechFullText.isNotEmpty() &&
            (clean.startsWith(interactionSpeechFullText) || interactionSpeechFullText.startsWith(clean))
        val pages = paginateInteractionSpeech(clean)
        interactionSpeechFullText = clean
        interactionSpeechPages = pages
        if (!continuation) interactionSpeechPageIndex = 0
        interactionSpeechPageIndex = interactionSpeechPageIndex.coerceIn(0, pages.lastIndex)
        cancelInteractionSpeechTimers()
        renderInteractionSpeechPage()
        if (interactionSpeechPageIndex < pages.lastIndex) {
            scheduleInteractionSpeechPage()
        } else {
            scheduleInteractionSpeechHide(if (speechPlaying || aiResponding) 1_500L else 8_000L)
        }
    }

    private fun closeModeSheet() {
        modeSheetViews?.let { views ->
            val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
            views.forEach { runCatching { wm.removeView(it) } }
        }
        modeSheetViews = null
    }

    private fun characterName(id: String): String = when (id) {
        "yuzu" -> "小柚"
        "aoi" -> "小葵"
        "mio" -> "澪"
        "rei" -> "零"
        else -> "霓霓"
    }

    private fun characterDesc(id: String): String = when (id) {
        "niji" -> "元气见习生 · 工作台宇宙"
        "yuzu" -> "治愈系 · 午后热可可般的倾听者"
        "aoi" -> "元气系 · 永远满格电的向日葵搭档"
        "mio" -> "御姐系 · 端着红茶的从容姐姐"
        "rei" -> "脸瘫系 · 冷面吐槽机，其实很在意你"
        else -> ""
    }

    private fun updateCharacterChip() {
        characterChipView?.text = "角色：${characterName(currentCharacterId)} ⇄"
    }

    private fun switchCharacter(id: String) {
        val next = if (id in NijiBridge.CHARACTER_IDS) id else "niji"
        if (next == currentCharacterId) return
        currentCharacterId = NijiBridge.setCharacter(this, next)
        ChatHub.startSessionForCharacter()
        interactionView?.setCharacter(currentCharacterId)
        updateCharacterChip()
        setExpression(lastExpressionState)
        notifyUser("已切换到${characterName(currentCharacterId)}（${characterDesc(currentCharacterId)}）")
    }

    private fun fallbackRes(kind: String, state: String): Int? {
        val key = when (state.lowercase()) {
            "happy", "smile", "wink" -> "happy"
            "thinking", "shy", "confused" -> "thinking"
            "surprised", "panic" -> "surprised"
            "sleepy" -> "sleepy"
            "pout", "angry" -> "pout"
            "sad" -> "sad"
            "gloomy", "gloom" -> "gloomy"
            else -> "default"
        }
        val res = resources.getIdentifier("${currentCharacterId}_${kind}_$key", "drawable", packageName)
        if (res != 0) return res
        val def = resources.getIdentifier("${currentCharacterId}_${kind}_default", "drawable", packageName)
        return if (def != 0) def else null
    }

    private fun showCharacterSheet() {
        if (characterSheetViews != null) return
        hideKeyboard()
        closeTray()
        closeModeSheet()
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        val backdrop = FrameLayout(this).apply {
            setBackgroundColor(0x88000000.toInt())
            setOnClickListener { closeCharacterSheet() }
        }
        val sheet = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = dp(24).toFloat()
                setColor(0xF71A1D29.toInt())
                setStroke(dp(1), 0x1AFFFFFF.toInt())
            }
            setPadding(dp(14), dp(12), dp(14), dp(14))
        }
        sheet.addView(TextView(this).apply {
            text = "选择陪伴角色"
            textSize = 12f
            setTextColor(0xFF9AA1B8.toInt())
            setPadding(dp(6), dp(2), dp(6), dp(10))
        })
        val service = this@BubbleOverlayService
        NijiBridge.CHARACTER_IDS.forEach { id ->
            val iconRes = resources.getIdentifier("${id}_bubble_default", "drawable", packageName)
                .let { if (it != 0) it else R.drawable.niji_bubble_default }
            val card = LinearLayout(service).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(10), dp(8), dp(12), dp(8))
                background = GradientDrawable().apply {
                    cornerRadius = dp(16).toFloat()
                    setColor(if (id == currentCharacterId) 0x334F7BFF else 0x14FFFFFF)
                    setStroke(dp(1), if (id == currentCharacterId) 0xAA8FB0FF.toInt() else 0x1AFFFFFF)
                }
                setOnClickListener {
                    closeCharacterSheet()
                    switchCharacter(id)
                }
            }
            card.addView(ImageView(service).apply {
                setImageResource(iconRes)
                scaleType = ImageView.ScaleType.CENTER_CROP
            }, LinearLayout.LayoutParams(dp(42), dp(42)).apply { marginEnd = dp(10) })
            val col = LinearLayout(service).apply { orientation = LinearLayout.VERTICAL }
            col.addView(TextView(service).apply {
                text = if (id == currentCharacterId) "✓ ${characterName(id)}" else characterName(id)
                textSize = 13.5f
                setTextColor(Color.WHITE)
                setTypeface(null, Typeface.BOLD)
            })
            col.addView(TextView(service).apply {
                text = characterDesc(id)
                textSize = 10.5f
                setTextColor(0xFF9AA1B8.toInt())
                setPadding(0, dp(2), 0, 0)
            })
            card.addView(col, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            sheet.addView(card, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(8) })
        }
        val lpBack = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        )
        val lpSheet = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply { gravity = Gravity.BOTTOM }
        wm.addView(backdrop, lpBack)
        wm.addView(sheet, lpSheet)
        characterSheetViews = listOf(backdrop, sheet)
    }

    private fun closeCharacterSheet() {
        characterSheetViews?.let { views ->
            val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
            views.forEach { runCatching { wm.removeView(it) } }
        }
        characterSheetViews = null
    }

    private var toolAuthViews: List<View>? = null

    private fun closeToolAuthSheet() {
        toolAuthViews?.let { views ->
            val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
            views.forEach { runCatching { wm.removeView(it) } }
        }
        toolAuthViews = null
    }

    /** 工具授权列表：只能由本机触摸修改；面板设为无障碍不可见，且 agent 屏幕工具前会强制收起。 */
    private fun showToolAuthSheet() {
        if (toolAuthViews != null) return
        hideKeyboard()
        closeTray()
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        val backdrop = FrameLayout(this).apply {
            setBackgroundColor(0x99000000.toInt())
            setOnClickListener { closeToolAuthSheet() }
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        }
        val sheet = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), dp(12), dp(14), dp(14))
            background = GradientDrawable().apply {
                cornerRadius = dp(24).toFloat()
                setColor(0xF71A1D29.toInt())
                setStroke(dp(1), 0x1AFFFFFF.toInt())
            }
            isClickable = true
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        }
        sheet.addView(TextView(this).apply {
            text = "工具授权（仅本机手动控制）"
            textSize = 13f
            setTextColor(Color.WHITE)
            setTypeface(null, Typeface.BOLD)
            setPadding(dp(4), dp(2), dp(4), dp(4))
        })
        sheet.addView(TextView(this).apply {
            text = "点击开关决定是否对霓霓开放；她无法通过屏幕操作自行打开或切换。"
            textSize = 10.5f
            setTextColor(0xFF9AA1B8.toInt())
            setPadding(dp(4), 0, dp(4), dp(8))
        })
        val scroll = ScrollView(this)
        val list = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val current = NijiBridge.toolGrants(this)
        NijiBridge.TOOL_GROUPS.forEach { grp ->
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(10), dp(9), dp(10), dp(9))
                background = GradientDrawable().apply {
                    cornerRadius = dp(14).toFloat()
                    setColor(0x14FFFFFF.toInt())
                    setStroke(dp(1), 0x1AFFFFFF.toInt())
                }
            }
            val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
            col.addView(TextView(this).apply {
                text = grp.title
                textSize = 12.5f
                setTextColor(Color.WHITE)
                setTypeface(null, Typeface.BOLD)
            })
            col.addView(TextView(this).apply {
                text = grp.desc
                textSize = 10.5f
                setTextColor(0xFF9AA1B8.toInt())
                setPadding(0, dp(2), 0, 0)
            })
            row.addView(col, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            val sw = android.widget.Switch(this).apply {
                isChecked = grp.id in current
                setOnCheckedChangeListener { _, checked ->
                    NijiBridge.setToolGrant(this@BubbleOverlayService, grp.id, checked)
                    notifyUser("工具授权：${grp.title} 已${if (checked) "开启" else "关闭"}")
                }
            }
            row.addView(sw)
            list.addView(row, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(7) })
        }
        scroll.addView(list, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT
        ))
        val maxListH = minOf(dp(380), (resources.displayMetrics.heightPixels * 0.52f).toInt())
        sheet.addView(scroll, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, maxListH
        ))
        sheet.addView(TextView(this).apply {
            text = "完成"
            textSize = 12.5f
            gravity = Gravity.CENTER
            setTextColor(0xFFD9D5FF.toInt())
            setPadding(dp(10), dp(11), dp(10), dp(11))
            background = GradientDrawable().apply {
                cornerRadius = dp(14).toFloat()
                setColor(0x26FFFFFF.toInt())
            }
            setOnClickListener { closeToolAuthSheet() }
        }, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = dp(10) })

        val lpBack = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        )
        val lpSheet = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply { gravity = Gravity.BOTTOM }
        wm.addView(backdrop, lpBack)
        wm.addView(sheet, lpSheet)
        toolAuthViews = listOf(backdrop, sheet)
    }

    private fun renderMessages(messages: List<ChatHub.ChatMessage>) {
        closeSelectionActions()
        historyBarTitle?.text =
            if (messages.isEmpty()) "对话记录" else "对话记录 · ${messages.size}"
        val container = historyContainer ?: return
        container.removeAllViews()
        messages.takeLast(60).forEach { message ->
            container.addView(buildMessageRow(message))
        }
        historyScroll?.post {
            historyScroll?.fullScroll(View.FOCUS_DOWN)
            updateHistoryScrollButtons()
        }
        historyScroll?.postDelayed({ updateHistoryScrollButtons() }, 120L)
    }

    private data class ParsedAttachment(val name: String, val path: String)
    private data class ParsedQuote(val author: String, val text: String)

    private fun parseMessageContent(raw: String): Triple<String, List<ParsedQuote>, List<ParsedAttachment>> {
        val attRe = Regex("^（附件：(.+?) → (.+?)）$")
        val quoteRe = Regex("^（引用 (.+?)：「(.*)」）$")
        val main = mutableListOf<String>()
        val quotes = mutableListOf<ParsedQuote>()
        val atts = mutableListOf<ParsedAttachment>()
        raw.lines().forEach { line ->
            val t = line.trim()
            val qm = quoteRe.matchEntire(t)
            if (qm != null) {
                quotes.add(ParsedQuote(qm.groupValues[1], qm.groupValues[2]))
                return@forEach
            }
            val am = attRe.matchEntire(t)
            if (am != null) {
                atts.add(ParsedAttachment(am.groupValues[1], am.groupValues[2]))
                return@forEach
            }
            main.add(line)
        }
        return Triple(main.joinToString("\n").trim(), quotes, atts)
    }

    private fun isImageAttachment(att: ParsedAttachment): Boolean {
        val s = att.name.lowercase() + " " + att.path.lowercase()
        return Regex("\\.(png|jpe?g|webp|gif|bmp)(\\s|$)").containsMatchIn(s)
    }

    private fun attachmentIcon(att: ParsedAttachment): String {
        val s = att.name.lowercase() + " " + att.path.lowercase()
        return when {
            isImageAttachment(att) -> "🖼️"
            Regex("\\.(mp4|mov|webm|mkv|avi|3gp)(\\s|$)").containsMatchIn(s) -> "🎬"
            Regex("\\.(wav|mp3|m4a|aac|flac|ogg|opus)(\\s|$)").containsMatchIn(s) -> "🎙️"
            else -> "📄"
        }
    }

    private fun buildQuoteBubbleCard(q: ParsedQuote): View {
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = dp(10).toFloat()
                setColor(0x33FFFFFF.toInt())
            }
            setPadding(dp(8), dp(6), dp(8), dp(6))
        }
        col.addView(TextView(this).apply {
            text = "💬 引用 · ${q.author}"
            textSize = 9.5f
            setTextColor(0xFFC7CBD1.toInt())
            maxWidth = dp(210)
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END
        })
        col.addView(TextView(this).apply {
            text = q.text
            textSize = 10.5f
            setTextColor(Color.WHITE)
            maxWidth = dp(210)
            maxLines = 3
            ellipsize = android.text.TextUtils.TruncateAt.END
            setPadding(0, dp(2), 0, 0)
        })
        return col
    }

    private fun loadAttachmentThumb(path: String, image: ImageView, placeholder: TextView) {
        val cached = attachmentThumbCache[path]
        if (cached != null) {
            image.setImageBitmap(cached)
            placeholder.visibility = View.GONE
            return
        }
        serviceScope.launch(Dispatchers.IO) {
            val bytes = runCatching { NijiBridge.fetchAttachmentSync(applicationContext, path) }.getOrNull()
                ?: return@launch
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
            var sample = 1
            val maxDim = maxOf(bounds.outWidth, bounds.outHeight, 1)
            while (maxDim / sample > 480) sample *= 2
            val bmp = runCatching {
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })
            }.getOrNull() ?: return@launch
            attachmentThumbCache[path] = bmp
            handler.post {
                image.setImageBitmap(bmp)
                placeholder.visibility = View.GONE
            }
        }
    }

    private fun buildMessageAttachmentCard(att: ParsedAttachment): View {
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = dp(10).toFloat()
                setColor(0xFF2A2E3A.toInt())
            }
            setPadding(dp(7), dp(7), dp(7), dp(7))
            isClickable = true
            setOnClickListener { openAttachmentPreview(att) }
        }
        if (isImageAttachment(att)) {
            val frame = FrameLayout(this).apply {
                background = GradientDrawable().apply {
                    cornerRadius = dp(8).toFloat()
                    setColor(0xFF141722.toInt())
                }
                clipToOutline = true
            }
            val ph = TextView(this).apply {
                text = "🖼️"
                textSize = 24f
                gravity = Gravity.CENTER
            }
            frame.addView(ph, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT
            ))
            val img = ImageView(this).apply {
                scaleType = ImageView.ScaleType.CENTER_CROP
                contentDescription = "附件图片 ${att.name}"
            }
            frame.addView(img, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT
            ))
            card.addView(frame, LinearLayout.LayoutParams(dp(200), dp(130)))
            loadAttachmentThumb(att.path, img, ph)
        } else {
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
            }
            row.addView(TextView(this).apply {
                text = attachmentIcon(att)
                textSize = 22f
                setPadding(0, 0, dp(8), 0)
            })
            val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
            col.addView(TextView(this).apply {
                text = att.name
                textSize = 11f
                setTextColor(Color.WHITE)
                maxWidth = dp(170)
                maxLines = 1
                ellipsize = android.text.TextUtils.TruncateAt.END
            })
            col.addView(TextView(this).apply {
                text = att.path + " · 点击预览"
                textSize = 8.5f
                setTextColor(0xFF9AA1B8.toInt())
                maxWidth = dp(170)
                maxLines = 1
                ellipsize = android.text.TextUtils.TruncateAt.MIDDLE
            })
            row.addView(col)
            card.addView(row)
            return card
        }
        card.addView(TextView(this).apply {
            text = att.name
            textSize = 10.5f
            setTextColor(Color.WHITE)
            maxWidth = dp(186)
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END
            setPadding(0, dp(4), 0, 0)
        })
        card.addView(TextView(this).apply {
            text = att.path + " · 点击预览"
            textSize = 8.5f
            setTextColor(0xFF9AA1B8.toInt())
            maxWidth = dp(186)
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.MIDDLE
        })
        return card
    }

    private fun buildStepsRow(message: ChatHub.ChatMessage): View {
        val lines = message.text.lines().filter { it.isNotBlank() }
        val expanded = expandedStepIds.contains(message.id)
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = dp(12).toFloat()
                setColor(0xCC20242F.toInt())
                setStroke(dp(1), 0x22FFFFFF.toInt())
            }
            setPadding(dp(10), dp(7), dp(10), dp(7))
            isClickable = true
        }
        val header = TextView(this).apply {
            text = (if (expanded) "▾ " else "▸ ") + "执行过程 · ${lines.size} 步"
            textSize = 11.5f
            setTextColor(0xFFB9C0D4.toInt())
            contentDescription = "展开或折叠执行过程"
        }
        val detail = TextView(this).apply {
            text = lines.mapIndexed { i, l -> "${i + 1}. $l" }.joinToString("\n")
            textSize = 10.5f
            setTextColor(0xFF9AA1B8.toInt())
            setLineSpacing(0f, 1.15f)
            maxWidth = dp(240)
            visibility = if (expanded) View.VISIBLE else View.GONE
            setPadding(0, dp(4), 0, 0)
        }
        card.addView(header)
        card.addView(detail)
        card.setOnClickListener {
            val willExpand = detail.visibility != View.VISIBLE
            detail.visibility = if (willExpand) View.VISIBLE else View.GONE
            header.text = (if (willExpand) "▾ " else "▸ ") + "执行过程 · ${lines.size} 步"
            if (willExpand) expandedStepIds.add(message.id) else expandedStepIds.remove(message.id)
        }
        return LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.START
            setPadding(0, dp(3), 0, dp(3))
            addView(card)
        }
    }

    private fun buildMessageRow(message: ChatHub.ChatMessage): View {
        if (message.role == ChatHub.ROLE_STEPS) return buildStepsRow(message)
        val isUser = message.role == ChatHub.ROLE_USER
        val (mainText, quotes, atts) = parseMessageContent(message.text)
        val bubble = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(9), dp(8), dp(9), dp(8))
            background = GradientDrawable().apply {
                cornerRadius = dp(13).toFloat()
                setColor(if (isUser) 0xFF3B6EF6.toInt() else 0xFF31353C.toInt())
            }
        }
        if (mainText.isNotEmpty()) {
            val msgText = SelectableMessageText(
                context = this,
                fullText = mainText,
                maxWidthPx = dp(232),
                textSizePx = android.util.TypedValue.applyDimension(
                    android.util.TypedValue.COMPLEX_UNIT_SP, 13f, resources.displayMetrics
                ),
                textColor = Color.WHITE
            ) { view ->
                showSelectionActionsPopup(view, message, mainText, isUser)
            }
            msgText.onSelectionCleared = { closeSelectionActions(clearSelection = false) }
            bubble.addView(msgText)
        } else {
            bubble.isLongClickable = true
            bubble.setOnLongClickListener {
                performHapticFeedback()
                showMessageActions(message, bubble)
                true
            }
        }
        quotes.forEach { q ->
            bubble.addView(buildQuoteBubbleCard(q), LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = if (bubble.childCount > 0) dp(6) else 0 })
        }
        atts.forEach { att ->
            bubble.addView(buildMessageAttachmentCard(att), LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = if (bubble.childCount > 0) dp(6) else 0 })
        }
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = (if (isUser) Gravity.END else Gravity.START) or Gravity.CENTER_VERTICAL
            setPadding(0, dp(3), 0, dp(3))
            addView(bubble)
        }
        if (!isUser) {
            val fb = ChatHub.feedbackFor(message.id)
            if (fb == "up" || fb == "down") {
                row.addView(TextView(this).apply {
                    text = if (fb == "up") "👍" else "👎"
                    textSize = 11f
                    setPadding(dp(4), 0, 0, 0)
                })
            }
        }
        return row
    }

    /** 气泡长按：AI=赞/踩/复制/引用；用户=复制/引用。小浮窗靠近气泡弹出。 */
    private fun showMessageActions(message: ChatHub.ChatMessage, anchor: View) {
        closeMessageActions()
        val isAgent = message.role != ChatHub.ROLE_USER
        val backdrop = FrameLayout(this).apply {
            setBackgroundColor(0x22000000.toInt())
            setOnClickListener { closeMessageActions() }
        }
        val popup = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = dp(14).toFloat()
                setColor(0xF7232733.toInt())
                setStroke(dp(1), 0x33FFFFFF.toInt())
            }
            setPadding(dp(4), dp(4), dp(4), dp(4))
            isClickable = true
        }
        fun actionButton(label: String, onClick: () -> Unit) {
            popup.addView(TextView(this).apply {
                text = label
                textSize = 12f
                setTextColor(0xFFE8EAF2.toInt())
                setPadding(dp(11), dp(8), dp(11), dp(8))
                setOnClickListener { closeMessageActions(); onClick() }
            })
        }
        if (isAgent) {
            actionButton("👍 赞") { setMessageFeedback(message, "up") }
            actionButton("👎 踩") { setMessageFeedback(message, "down") }
        }
        actionButton("复制") { copyMessageText(message) }
        actionButton("引用") { quoteMessage(message) }

        popup.measure(
            View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED),
            View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED)
        )
        val pw = popup.measuredWidth
        val ph = popup.measuredHeight
        val loc = IntArray(2)
        anchor.getLocationOnScreen(loc)
        val dm = resources.displayMetrics
        val x = loc[0].coerceIn(dp(8), (dm.widthPixels - pw - dp(8)).coerceAtLeast(dp(8)))
        var y = loc[1] - ph - dp(6)
        if (y < dp(48)) y = loc[1] + anchor.height + dp(6)
        y = y.coerceIn(dp(8), (dm.heightPixels - ph - dp(8)).coerceAtLeast(dp(8)))
        backdrop.addView(popup, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT,
            FrameLayout.LayoutParams.WRAP_CONTENT
        ).apply { leftMargin = x; topMargin = y })
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            overlayType(),
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT
        ).apply { gravity = Gravity.TOP or Gravity.START }
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        runCatching { wm.addView(backdrop, params) }.onSuccess {
            messageActionViews = listOf(backdrop)
        }
    }

    private fun closeMessageActions() {
        val views = messageActionViews ?: return
        messageActionViews = null
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        views.forEach { runCatching { wm.removeView(it) } }
    }

    private fun setMessageFeedback(message: ChatHub.ChatMessage, rating: String) {
        val cur = ChatHub.feedbackFor(message.id)
        val next = if (cur == rating) null else rating
        ChatHub.setFeedback(message.id, next)
        if (panelShown) renderMessages(ChatHub.history(60))
        notifyUser(when (next) {
            "up" -> "已点赞"
            "down" -> "已点踩"
            else -> "已取消评价"
        })
    }

    private fun closeInputActions() {
        val views = inputActionViews ?: return
        inputActionViews = null
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        views.forEach { runCatching { wm.removeView(it) } }
    }

    private fun copyTextToClipboard(label: String, text: String) {
        runCatching {
            val cm = getSystemService(Context.CLIPBOARD_SERVICE) as android.content.ClipboardManager
            cm.setPrimaryClip(android.content.ClipData.newPlainText(label, text))
            notifyUser("已复制")
        }
    }

    private fun pasteIntoInput() {
        val input = inputField ?: return
        val clip = runCatching {
            val cm = getSystemService(Context.CLIPBOARD_SERVICE) as android.content.ClipboardManager
            val c = cm.primaryClip
            if (c == null || c.itemCount == 0) "" else c.getItemAt(0).coerceToText(this).toString()
        }.getOrDefault("")
        if (clip.isEmpty()) {
            notifyUser("剪贴板为空")
            return
        }
        val text = input.text ?: return
        val selStart = input.selectionStart.takeIf { it >= 0 }?.coerceAtMost(text.length) ?: text.length
        val selEnd = input.selectionEnd.takeIf { it >= 0 }?.coerceAtMost(text.length) ?: text.length
        val start = minOf(selStart, selEnd)
        val end = maxOf(selStart, selEnd)
        text.replace(start, end, clip)
        val pos = (start + clip.length).coerceAtMost(input.text?.length ?: 0)
        input.setSelection(pos)
        input.requestFocus()
        showKeyboard(input)
        bumpInteractionInputTimer()
        updateActionButton()
        panelView?.post { adjustPanelLayout() }
    }

    /** 输入框长按：提供显式「粘贴」菜单（并保留全选/复制/清空），避免系统剪贴板菜单在悬浮窗里不出现。 */
    private fun showInputActionsPopup(anchor: View) {
        closeInputActions()
        closeMessageActions()
        val backdrop = FrameLayout(this).apply {
            setBackgroundColor(0x22000000.toInt())
            setOnClickListener { closeInputActions() }
        }
        val popup = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = dp(14).toFloat()
                setColor(0xF7232733.toInt())
                setStroke(dp(1), 0x33FFFFFF.toInt())
            }
            setPadding(dp(4), dp(4), dp(4), dp(4))
            isClickable = true
        }
        fun actionButton(label: String, onClick: () -> Unit) {
            popup.addView(TextView(this).apply {
                text = label
                textSize = 12f
                setTextColor(0xFFE8EAF2.toInt())
                setPadding(dp(11), dp(8), dp(11), dp(8))
                setOnClickListener { closeInputActions(); onClick() }
            })
        }
        actionButton("粘贴") { pasteIntoInput() }
        val cur = inputField?.text?.toString().orEmpty()
        if (cur.isNotEmpty()) {
            actionButton("全选") { inputField?.selectAll() }
            actionButton("复制") { copyTextToClipboard("输入框", cur) }
            actionButton("清空") {
                inputField?.setText("")
                updateActionButton()
                bumpInteractionInputTimer()
                panelView?.post { adjustPanelLayout() }
            }
        }
        popup.measure(
            View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED),
            View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED)
        )
        val pw = popup.measuredWidth
        val ph = popup.measuredHeight
        val loc = IntArray(2)
        anchor.getLocationOnScreen(loc)
        val dm = resources.displayMetrics
        val x = loc[0].coerceIn(dp(8), (dm.widthPixels - pw - dp(8)).coerceAtLeast(dp(8)))
        var y = loc[1] - ph - dp(6)
        if (y < dp(48)) y = loc[1] + anchor.height + dp(6)
        y = y.coerceIn(dp(8), (dm.heightPixels - ph - dp(8)).coerceAtLeast(dp(8)))
        backdrop.addView(popup, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT,
            FrameLayout.LayoutParams.WRAP_CONTENT
        ).apply { leftMargin = x; topMargin = y })
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            overlayType(),
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT
        ).apply { gravity = Gravity.TOP or Gravity.START }
        runCatching { windowManager.addView(backdrop, params) }.onSuccess {
            inputActionViews = listOf(backdrop)
        }
    }

    private fun isAudioAttachment(att: ParsedAttachment): Boolean {
        val s = att.name.lowercase() + " " + att.path.lowercase()
        return Regex("\\.(wav|mp3|m4a|aac|flac|ogg|opus)(\\s|$)").containsMatchIn(s)
    }

    private fun isVideoAttachment(att: ParsedAttachment): Boolean {
        val s = att.name.lowercase() + " " + att.path.lowercase()
        return Regex("\\.(mp4|mov|webm|mkv|avi|3gp)(\\s|$)").containsMatchIn(s)
    }

    private fun isTextPreviewAttachment(att: ParsedAttachment): Boolean {
        val s = att.name.lowercase() + " " + att.path.lowercase()
        return Regex("\\.(csv|tsv|txt|md|json|jsonl|log|xml|ya?ml|html?|ini|conf|py|js|ts|java|kt)(\\s|$)").containsMatchIn(s)
    }

    private fun stopPreviewAudio() {
        previewMediaPlayer?.let { mp ->
            runCatching { mp.stop() }
            runCatching { mp.release() }
        }
        previewMediaPlayer = null
    }

    private fun closeAttachmentPreview() {
        attachmentPreviewGen++
        stopPreviewAudio()
        previewAudioFile?.let { runCatching { it.delete() } }
        previewAudioFile = null
        previewVideoView?.let { runCatching { it.stopPlayback() } }
        previewVideoView = null
        previewVideoFile?.let { runCatching { it.delete() } }
        previewVideoFile = null
        val views = attachmentPreviewViews ?: return
        attachmentPreviewViews = null
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        views.forEach { runCatching { wm.removeView(it) } }
    }

    /** 点击气泡里的附件（图片/音频/CSV 等）打开预览浮层；再点背景或 ✕ 关闭。 */
    private fun openAttachmentPreview(att: ParsedAttachment) {
        closeAttachmentPreview()
        closeMessageActions()
        closeInputActions()
        val gen = ++attachmentPreviewGen
        val dm = resources.displayMetrics
        val backdrop = FrameLayout(this).apply {
            setBackgroundColor(0xCC000000.toInt())
            setOnClickListener { closeAttachmentPreview() }
        }
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = dp(16).toFloat()
                setColor(0xF21A1D29.toInt())
                setStroke(dp(1), 0x334F7BFF.toInt())
            }
            setPadding(dp(14), dp(12), dp(14), dp(12))
            isClickable = true
        }
        val header = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        header.addView(TextView(this).apply {
            text = att.name
            textSize = 14f
            setTextColor(Color.WHITE)
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END
        }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        header.addView(TextView(this).apply {
            text = "✕"
            textSize = 18f
            setTextColor(0xFFC7CBD1.toInt())
            setPadding(dp(12), dp(2), dp(2), dp(2))
            setOnClickListener { closeAttachmentPreview() }
        })
        card.addView(header)
        val body = FrameLayout(this)
        val status = TextView(this).apply {
            text = "正在加载附件…"
            textSize = 12f
            setTextColor(0xFF9AA1B8.toInt())
            setPadding(dp(2), dp(6), dp(2), dp(6))
        }
        body.addView(status)
        card.addView(body, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = dp(8) })
        val cardWidth = (dm.widthPixels - dp(32)).coerceAtLeast(dp(240))
        backdrop.addView(card, FrameLayout.LayoutParams(
            cardWidth, FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.CENTER
        ))
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            overlayType(),
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply { gravity = Gravity.TOP or Gravity.START }
        runCatching { windowManager.addView(backdrop, params) }.onFailure { return }
        attachmentPreviewViews = listOf(backdrop)

        serviceScope.launch(Dispatchers.IO) {
            val bytes = runCatching {
                NijiBridge.fetchAttachmentSync(applicationContext, att.path)
            }.getOrNull()
            handler.post {
                if (gen != attachmentPreviewGen || attachmentPreviewViews == null) return@post
                if (bytes == null || bytes.isEmpty()) {
                    status.text = "附件加载失败：${att.path}"
                    return@post
                }
                when {
                    isImageAttachment(att) -> {
                        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
                        var sample = 1
                        val maxDim = maxOf(bounds.outWidth, bounds.outHeight, 1)
                        while (maxDim / sample > 1400) sample *= 2
                        val bmp = runCatching {
                            BitmapFactory.decodeByteArray(
                                bytes, 0, bytes.size,
                                BitmapFactory.Options().apply { inSampleSize = sample }
                            )
                        }.getOrNull()
                        if (bmp == null) {
                            status.text = "图片解析失败"
                        } else {
                            body.removeAllViews()
                            val img = ImageView(this@BubbleOverlayService).apply {
                                scaleType = ImageView.ScaleType.FIT_CENTER
                                setImageBitmap(bmp)
                                contentDescription = "附件图片 ${att.name}"
                            }
                            body.addView(img, FrameLayout.LayoutParams(
                                FrameLayout.LayoutParams.MATCH_PARENT, dp(420)
                            ))
                        }
                    }
                    isAudioAttachment(att) -> {
                        val ext = att.name.substringAfterLast('.', "").ifBlank { "audio" }
                        val file = File(cacheDir, "attachment_preview_${System.currentTimeMillis()}.$ext")
                        val ok = runCatching {
                            file.writeBytes(bytes)
                            file.length() > 0
                        }.getOrDefault(false)
                        if (!ok) {
                            status.text = "音频保存失败"
                        } else {
                            previewAudioFile = file
                            body.removeAllViews()
                            val playBtn = TextView(this@BubbleOverlayService).apply {
                                text = "▶ 播放"
                                textSize = 13f
                                setTextColor(Color.WHITE)
                                gravity = Gravity.CENTER
                                background = GradientDrawable().apply {
                                    cornerRadius = dp(12).toFloat()
                                    setColor(0xFF3B6EF6.toInt())
                                }
                                setPadding(dp(14), dp(9), dp(14), dp(9))
                                isClickable = true
                                setOnClickListener {
                                    if (previewMediaPlayer != null) {
                                        stopPreviewAudio()
                                        text = "▶ 播放"
                                        status.text = "已停止"
                                    } else {
                                        val mp = MediaPlayer()
                                        val started = runCatching {
                                            mp.setDataSource(file.absolutePath)
                                            mp.prepare()
                                            mp.start()
                                        }.isSuccess
                                        if (started) {
                                            previewMediaPlayer = mp
                                            text = "⏹ 停止"
                                            status.text = "正在播放… ${att.name}"
                                            mp.setOnCompletionListener {
                                                stopPreviewAudio()
                                                text = "▶ 播放"
                                                status.text = "播放完毕（可再次点播放）"
                                            }
                                            mp.setOnErrorListener { _, _, _ ->
                                                stopPreviewAudio()
                                                text = "▶ 播放"
                                                status.text = "播放失败"
                                                true
                                            }
                                        } else {
                                            runCatching { mp.release() }
                                            status.text = "音频播放失败"
                                        }
                                    }
                                }
                            }
                            body.addView(playBtn, FrameLayout.LayoutParams(
                                FrameLayout.LayoutParams.WRAP_CONTENT,
                                FrameLayout.LayoutParams.WRAP_CONTENT,
                                Gravity.CENTER
                            ).apply { topMargin = dp(8) })
                        }
                    }
                    isVideoAttachment(att) -> {
                        val ext = att.name.substringAfterLast('.', "").ifBlank { "mp4" }
                        val file = File(cacheDir, "attachment_preview_${System.currentTimeMillis()}.$ext")
                        val ok = runCatching { file.writeBytes(bytes); file.length() > 0 }.getOrDefault(false)
                        if (!ok) {
                            status.text = "视频保存失败"
                        } else {
                            previewVideoFile = file
                            body.removeAllViews()
                            status.text = "正在播放：${att.name}"
                            val vv = VideoView(this@BubbleOverlayService)
                            val mc = MediaController(this@BubbleOverlayService).apply { setAnchorView(vv) }
                            vv.setMediaController(mc)
                            vv.setVideoPath(file.absolutePath)
                            vv.setOnPreparedListener { mp ->
                                mp.isLooping = false
                                vv.start()
                            }
                            vv.setOnErrorListener { _, _, _ ->
                                status.text = "视频播放失败：${att.name}"
                                true
                            }
                            vv.setOnCompletionListener { status.text = "播放完毕（点视频可重播）" }
                            previewVideoView = vv
                            body.addView(vv, FrameLayout.LayoutParams(
                                LinearLayout.LayoutParams.MATCH_PARENT, dp(360)
                            ))
                        }
                    }
                    isTextPreviewAttachment(att) -> {
                        val text = String(bytes, Charsets.UTF_8).trimStart('﻿')
                        val preview = text.take(200_000)
                        val tv = TextView(this@BubbleOverlayService).apply {
                            this.text = preview.ifBlank { "（空文件）" }
                            textSize = 10.5f
                            typeface = Typeface.MONOSPACE
                            setTextColor(0xFFE8EAF2.toInt())
                            setLineSpacing(0f, 1.15f)
                            setPadding(dp(8), dp(6), dp(8), dp(6))
                            setTextIsSelectable(true)
                        }
                        val scroll = ScrollView(this@BubbleOverlayService).apply {
                            background = GradientDrawable().apply {
                                cornerRadius = dp(10).toFloat()
                                setColor(0xFF141722.toInt())
                            }
                            addView(tv, FrameLayout.LayoutParams(
                                FrameLayout.LayoutParams.MATCH_PARENT,
                                FrameLayout.LayoutParams.WRAP_CONTENT
                            ))
                        }
                        body.removeAllViews()
                        val bodyH = if (preview.length > 800) dp(420) else maxOf(dp(80), minOf(dp(420), dp(26) * (preview.lines().size.coerceAtLeast(1)).coerceAtMost(16)))
                        body.addView(scroll, FrameLayout.LayoutParams(
                            FrameLayout.LayoutParams.MATCH_PARENT, bodyH
                        ))
                    }
                    else -> {
                        status.text = "暂不支持预览此类型\n${att.path}\n${bytes.size} bytes"
                    }
                }
            }
        }
    }

    private fun selectedTextOf(tv: TextView): String {
        val s = tv.selectionStart
        val e = tv.selectionEnd
        if (s < 0 || e < 0) return ""
        val lo = minOf(s, e)
        val hi = maxOf(s, e)
        if (lo == hi || hi > (tv.text?.length ?: 0)) return ""
        return tv.text.subSequence(lo, hi).toString()
    }

    /** 气泡文字长按选择后的自定义浮动选项表：全文复制 / 选中复制 / 引用 /（仅 agent）赞/踩。 */
    private fun buildMessageSelectionCallback(
        tv: TextView,
        message: ChatHub.ChatMessage,
        fullText: String,
        isUser: Boolean
    ): ActionMode.Callback = object : ActionMode.Callback {
        override fun onCreateActionMode(mode: ActionMode?, menu: Menu?): Boolean {
            menu?.clear()
            menu?.add(Menu.NONE, MENU_COPY_ALL, 0, "全文复制")
            menu?.add(Menu.NONE, MENU_COPY_SELECTED, 1, "选中复制")
            menu?.add(Menu.NONE, MENU_QUOTE, 2, "引用")
            if (!isUser) {
                menu?.add(Menu.NONE, MENU_UPVOTE, 3, "👍 赞")
                menu?.add(Menu.NONE, MENU_DOWNVOTE, 4, "👎 踩")
            }
            return true
        }

        override fun onPrepareActionMode(mode: ActionMode?, menu: Menu?): Boolean = true

        override fun onActionItemClicked(mode: ActionMode?, item: MenuItem?): Boolean {
            when (item?.itemId) {
                MENU_COPY_ALL -> copyTextToClipboard("消息", fullText)
                MENU_COPY_SELECTED -> {
                    val selected = selectedTextOf(tv)
                    if (selected.isEmpty()) notifyUser("请先拖选要复制的文字")
                    else copyTextToClipboard("选中文字", selected)
                }
                MENU_QUOTE -> quoteText(message, selectedTextOf(tv).ifEmpty { fullText })
                MENU_UPVOTE -> handler.post { setMessageFeedback(message, "up") }
                MENU_DOWNVOTE -> handler.post { setMessageFeedback(message, "down") }
            }
            mode?.finish()
            return true
        }

        override fun onDestroyActionMode(mode: ActionMode?) {}
    }

    private fun closeSelectionActions(clearSelection: Boolean = true) {
        val target = selectionActionTarget
        selectionActionTarget = null
        if (clearSelection) target?.clearSelection()
        val views = selectionActionViews ?: return
        selectionActionViews = null
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        views.forEach { runCatching { wm.removeView(it) } }
    }

    /** 长按气泡并拖选文字后的小选项表：全文复制 / 选中复制 / 引用 /（仅 agent）赞踩。 */
    private fun showSelectionActionsPopup(
        selectionView: SelectableMessageText,
        message: ChatHub.ChatMessage,
        fullText: String,
        isUser: Boolean
    ) {
        closeSelectionActions(clearSelection = true)
        closeMessageActions()
        closeInputActions()
        selectionActionTarget = selectionView
        // 注意：不再用全屏 backdrop，否则会盖住面板拦截手柄拖动；只创建菜单自身的小窗口，
        // 菜单外的手势透传给下面的气泡文本，拖手柄可实时改选区。
        val popup = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = dp(14).toFloat()
                setColor(0xF7232733.toInt())
                setStroke(dp(1), 0x33FFFFFF.toInt())
            }
            setPadding(dp(3), dp(3), dp(3), dp(3))
            isClickable = true
        }
        fun actionButton(label: String, onClick: () -> Unit) {
            popup.addView(TextView(this).apply {
                text = label
                textSize = 11f
                setTextColor(0xFFE8EAF2.toInt())
                setPadding(dp(7), dp(8), dp(7), dp(8))
                isClickable = true
                setOnClickListener { onClick() }
            })
        }
        actionButton("全文复制") {
            closeSelectionActions(clearSelection = true)
            copyTextToClipboard("消息", fullText)
        }
        actionButton("选中复制") {
            val selected = selectionView.selectedText()
            closeSelectionActions(clearSelection = true)
            if (selected.isEmpty()) notifyUser("请先拖选要复制的文字")
            else copyTextToClipboard("选中文字", selected)
        }
        actionButton("引用") {
            val selected = selectionView.selectedText().ifEmpty { fullText }
            closeSelectionActions(clearSelection = true)
            quoteText(message, selected)
        }
        if (!isUser) {
            actionButton("👍 赞") {
                closeSelectionActions(clearSelection = true)
                handler.post { setMessageFeedback(message, "up") }
            }
            actionButton("👎 踩") {
                closeSelectionActions(clearSelection = true)
                handler.post { setMessageFeedback(message, "down") }
            }
        }
        popup.measure(
            View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED),
            View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED)
        )
        val pw = popup.measuredWidth
        val ph = popup.measuredHeight
        val loc = IntArray(2)
        selectionView.getLocationOnScreen(loc)
        val dm = resources.displayMetrics
        val x = loc[0].coerceIn(dp(8), (dm.widthPixels - pw - dp(8)).coerceAtLeast(dp(8)))
        var y = loc[1] - ph - dp(8)
        if (y < dp(48)) y = loc[1] + selectionView.height + dp(8)
        y = y.coerceIn(dp(8), (dm.heightPixels - ph - dp(8)).coerceAtLeast(dp(8)))
        val params = WindowManager.LayoutParams(
            pw,
            ph,
            overlayType(),
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            this.x = x
            this.y = y
        }
        runCatching { windowManager.addView(popup, params) }.onSuccess {
            selectionActionViews = listOf(popup)
        }
    }

    private fun copyMessageText(message: ChatHub.ChatMessage) {
        runCatching {
            val cm = getSystemService(Context.CLIPBOARD_SERVICE) as android.content.ClipboardManager
            cm.setPrimaryClip(android.content.ClipData.newPlainText("消息", message.text))
            notifyUser("已复制")
        }
    }

    private fun quoteMessage(message: ChatHub.ChatMessage) {
        quoteText(message, message.text)
    }

    private fun quoteText(message: ChatHub.ChatMessage, text: String) {
        if (!panelShown) return
        val who = if (message.role == ChatHub.ROLE_USER) "我" else "霓霓"
        val quote = text.lines().joinToString(" ") { it.trim() }.take(120)
        if (quote.isBlank()) return
        quotedMessages.add(QuoteRef(AttachmentBus.nextId(), who, quote))
        renderAttachmentBar()
        panelView?.post { adjustPanelLayout() }
        notifyUser("已引用")
    }

    private fun sendTypedInput() {
        val input = inputField ?: return
        val text = input.text?.toString()?.trim().orEmpty()
        val hasAttach = attachments.isNotEmpty() || quotedMessages.isNotEmpty()
        if (text.isEmpty() && !hasAttach) return
        if (attachmentsUploading()) {
            notifyUser("附件还在上传中，请稍候…")
            return
        }
        val message = buildMessageWithAttachments(text)
        if (message.isBlank()) return
        clearAttachments()
        if (!interactionMode && !historyExpanded) toggleHistory()  // 对话模式发送时自动展开对话气泡
        ChatHub.sendUser(message, "text")
        input.setText("")
        renderMessages(ChatHub.history(60))
        if (interactionMode) {
            hideKeyboard()
            interactionChatVisible = false
            applyInteractionUi()
        } else {
            hideKeyboard()
        }
        askNiji(message)
    }

    /** 取出排队消息里最早的一条继续发（上一条完成/失败/取消后调用）。 */
    private fun flushQueuedUserMessages() {
        handler.post {
            if (queuedUserMessages.isEmpty() || NijiBridge.isBusy() || aiResponding) return@post
            val next = queuedUserMessages.removeFirst()
            NijiBridge.savePendingQueue(this, queuedUserMessages.toList())
            askNiji(next)
        }
    }

    /** Sends the message to the PC-side Niji bridge and streams the reply. */
    private fun askNiji(text: String) {
        android.util.Log.i("NijiBridge", "askNiji: ${text.take(30)} busy=${NijiBridge.isBusy()}")
        if (NijiBridge.isBusy()) {
            // 上一条还在跑（或正在断线重试）：不丢消息，排队等它完成后自动发送
            queuedUserMessages.addLast(text)
            NijiBridge.savePendingQueue(this, queuedUserMessages.toList())
            showStatus("已排队，稍后自动发送（共 ${queuedUserMessages.size} 条）")
            hideStatusLater(2_000L)
            return
        }
        aiResponding = true
        aiCancelled = false
        updateActionButton()
        ChatHub.setAgentState("working")
        lastToolStatusText = ""
        setExpression("thinking")
        showStatus("霓霓在想…")
        updateExecutionUi()
        val turn = java.util.UUID.randomUUID().toString().take(8)
        activeTurnId = turn
        turnStartElapsed = SystemClock.elapsedRealtime()
        turnFirstDeltaElapsed = -1L
        turnDoneElapsed = -1L
        turnFirstChunkElapsed = -1L
        turnFirstAudioElapsed = -1L
        turnAudioDoneElapsed = -1L
        turnChunkCount = 0
        turnAudioCompleted = false
        turnSpeechFinalized = false
        turnTimingSent = false
        pendingFinalText = null
        assistantFinalized = true
        val speechGen = beginStreamingSpeech(turn)
        revealSpeechToChat = speechGen >= 0
        NijiBridge.chat(
            scope = serviceScope,
            context = this,
            text = text,
            turnId = turn,
            onDelta = { delta ->
                handler.post {
                    if (aiCancelled) return@post
                    if (turnFirstDeltaElapsed < 0L) turnFirstDeltaElapsed = SystemClock.elapsedRealtime()
                    if (speechGen >= 0) {
                        // 语音开启：文本先缓冲，等对应语音段真正开始播放时再逐段“打字”显示
                        feedStreamingSpeech(speechGen, delta)
                    } else {
                        ChatHub.streamAgent(delta)
                        hideStatusNow()
                    }
                }
            },
            onToolCall = { label ->
                handler.post {
                    if (!aiCancelled) {
                        lastToolStatusText = label
                        ChatHub.appendToolStep(label)
                        hideStatusNow()
                        setExpression("thinking")
                        updateExecutionUi()
                    }
                }
            },
            sessionId = ChatHub.activeBridgeSessionId(),
            onSessionAssigned = { id -> ChatHub.setActiveBridgeSessionId(id) },
            onNotice = { notice, reason ->
                handler.post {
                    if (!aiCancelled && notice.isNotBlank()) {
                        if (reason.isNotBlank()) {
                            ChatHub.splitActiveSessionOnContextReset(reason)
                        }
                        ChatHub.sendAgent(notice, "session")
                    }
                }
            },
            onDone = { finalText ->
                handler.post {
                    if (aiCancelled) {
                        aiCancelled = false
                        return@post
                    }
                    aiResponding = false
                    lastToolStatusText = ""
                    updateActionButton()
                    ChatHub.setAgentState("idle")
                    setExpression("happy")
                    turnDoneElapsed = SystemClock.elapsedRealtime()
                    updateExecutionUi()
                    if (speechGen >= 0) {
                        pendingFinalText = finalText
                        assistantFinalized = false
                    } else {
                        ChatHub.endAgentStream(finalText)
                    }
                    restorePanelAfterTask(finalText)
                    if (speechGen >= 0) {
                        finishStreamingSpeech(speechGen, finalText)
                    } else {
                        finishStreamingSpeech(speechGen, finalText)
                        scheduleExpressionReset()
                    }
                    flushQueuedUserMessages()
                }
            },
            onError = { message ->
                handler.post {
                    if (aiCancelled) {
                        aiCancelled = false
                        return@post
                    }
                    aiResponding = false
                    lastToolStatusText = ""
                    updateActionButton()
                    ChatHub.endAgentStream(null)
                    ChatHub.setAgentState("idle")
                    updateExecutionUi()
                    val errText = "哎呀，刚才连接出问题了（$message）……再发一次试试？"
                    // 追加失败气泡收尾：清掉 pending 态，不再永远显示「发送失败」
                    if (ChatHub.history(1).lastOrNull()?.role == ChatHub.ROLE_USER) {
                        ChatHub.sendAgent(errText, "system")
                    }
                    turnDoneElapsed = SystemClock.elapsedRealtime()
                    stopSpeak()
                    pendingFinalText = null
                    assistantFinalized = true
                    revealSpeechToChat = false
                    turnSpeechFinalized = true
                    maybeSendTurnTiming()
                    restorePanelAfterTask("", errText)
                    setExpression("surprised")
                    showStatus("bridge：$message")
                    hideStatusLater(4_000L)
                    scheduleExpressionReset()
                }
            },
        )
    }

    /** 是否有助手音频/回复在进行中（含流式 TTS、兜底系统 TTS、等待回复）。 */
    private fun isAssistantAudioActive(): Boolean {
        if (aiResponding || speechPlaying || speechPlayIndex < speechItems.size) return true
        if (speechFallbackActive) {
            if (ttsFallbackSpeaking) return true
            if (runCatching { tts?.isSpeaking == true }.getOrDefault(false)) return true
        }
        return false
    }

    /**
     * 豆包式打断（barge-in）：停掉当前回复和 TTS 播报（若有），不往聊天里塞
     * “已停止响应”系统消息，紧接着由调用方 startVoiceInput() 开始听用户说话。
     */
    private fun bargeInStopAssistant() {
        continuousResumeRunnable?.let { handler.removeCallbacks(it) }
        continuousResumeRunnable = null
        voiceWaitingReply = false
        if (aiResponding) {
            cancelAiResponse(announce = false)
        } else {
            stopSpeak()
            maybeFinalizeAssistantText()
            hideStatusNow()
            updateActionButton()
        }
    }

    /** 中断 AI 响应：断开流 + 通知 PC cancel，保留已生成的部分文本。 */
    private fun cancelAiResponse(announce: Boolean = true) {
        if (!aiResponding) return
        aiCancelled = true
        aiResponding = false
        lastToolStatusText = ""
        NijiBridge.cancel(this, sessionId = ChatHub.activeBridgeSessionId())
        turnDoneElapsed = SystemClock.elapsedRealtime()
        stopSpeak()
        pendingFinalText = null
        assistantFinalized = true
        revealSpeechToChat = false
        restorePanelAfterAgent = false
        restoreInteractionAfterAgent = false
        turnSpeechFinalized = true
        maybeSendTurnTiming()
        ChatHub.endAgentStream(null)
        if (announce && ChatHub.history(1).lastOrNull()?.role == ChatHub.ROLE_USER) {
            ChatHub.sendAgent("（已停止响应）", "system")
        }
        ChatHub.setAgentState("idle")
        setExpression("default")
        updateExecutionUi()
        hideStatusNow()
        if (announce) {
            showStatus("已停止响应")
            hideStatusLater(1_500L)
        }
        updateActionButton()
        flushQueuedUserMessages()
    }

    /** Agent 任务完成：若面板曾因操控手机被自动收起，按原模式自动打开并展示结果。 */
    private fun restorePanelAfterTask(finalText: String, messageText: String = finalText) {
        if (!restorePanelAfterAgent) return
        val wasInteraction = restoreInteractionAfterAgent
        restorePanelAfterAgent = false
        restoreInteractionAfterAgent = false
        if (!panelShown) showPanel()
        setInteractionMode(wasInteraction, announce = false)
        setExpression("happy")
        if (wasInteraction) {
            interactionChatVisible = false
            applyInteractionUi()
            if (messageText.isNotBlank()) showInteractionSpeech(messageText)
        } else {
            renderMessages(ChatHub.history(60))
        }
        updateExecutionUi()
    }

    /** 对话模式：Q版头像随语音播放轻微上下律动，表示正在说话。 */
    private fun startAvatarSpeaking() {
        if (interactionMode) return
        val av = panelAvatar ?: return
        if (avatarSpeakAnimator?.isRunning == true) return
        avatarSpeakAnimator = ObjectAnimator.ofFloat(
            av, "translationY", 0f, -dp(5).toFloat(), 0f
        ).apply {
            duration = 320L
            repeatCount = ValueAnimator.INFINITE
            start()
        }
    }

    private fun stopAvatarSpeaking() {
        avatarSpeakAnimator?.cancel()
        avatarSpeakAnimator = null
        panelAvatar?.translationY = 0f
    }

    /** 用 TTS WAV 的真实振幅包络驱动 Live2D 口型（替代原来的正弦噪声口型）。 */
    private fun startMouthSync(gen: Int, mp: MediaPlayer, item: SpeechItem) {
        stopMouthSync(resetMouth = false)
        val levels = item.mouthLevels ?: return
        if (levels.isEmpty()) return
        val tick = object : Runnable {
            override fun run() {
                if (gen != speakGeneration || mediaPlayer !== mp || !speechPlaying) return
                val pos = runCatching { mp.currentPosition }.getOrDefault(0)
                val idx = (pos / 50).coerceIn(0, levels.size - 1)
                interactionView?.setMouth(levels[idx])
                handler.postDelayed(this, 50L)
            }
        }
        mouthSyncRunnable = tick
        handler.post(tick)
    }

    private fun stopMouthSync(resetMouth: Boolean = true) {
        mouthSyncRunnable?.let { handler.removeCallbacks(it) }
        mouthSyncRunnable = null
        if (resetMouth) interactionView?.setMouth(0f)
    }

    /** 解析 16-bit PCM WAV，按 50ms 窗口算 RMS 包络，归一化到 0..0.85 供口型使用。 */
    private fun computeMouthLevels(file: File): FloatArray? {
        return try {
            val bytes = file.readBytes()
            if (bytes.size < 44 || String(bytes, 0, 4, Charsets.ISO_8859_1) != "RIFF") return null
            fun le16(off: Int) = (bytes[off].toInt() and 0xff) or ((bytes[off + 1].toInt() and 0xff) shl 8)
            fun le32(off: Int) = le16(off) or (le16(off + 2) shl 16)
            var pos = 12
            var format = 0
            var channels = 1
            var sampleRate = 24000
            var bits = 16
            var dataOff = -1
            var dataLen = 0
            while (pos + 8 <= bytes.size) {
                val id = String(bytes, pos, 4, Charsets.ISO_8859_1)
                val size = le32(pos + 4)
                val body = pos + 8
                if (size < 0) break
                if (id == "fmt " && size >= 16 && body + 16 <= bytes.size) {
                    format = le16(body)
                    channels = le16(body + 2).coerceAtLeast(1)
                    sampleRate = le32(body + 4).coerceAtLeast(8000)
                    bits = le16(body + 14)
                } else if (id == "data") {
                    dataOff = body
                    dataLen = minOf(size, bytes.size - body)
                    break
                }
                val next = body + size + (size and 1)
                if (next <= pos) break
                pos = next
            }
            if (dataOff < 0 || format != 1 || bits != 16) return null
            val frameBytes = channels * 2
            val frames = dataLen / frameBytes
            if (frames <= 0) return null
            val hop = (sampleRate * 50 / 1000).coerceAtLeast(1)
            val count = (frames + hop - 1) / hop
            val raw = FloatArray(count)
            var maxRms = 1e-7f
            for (i in 0 until count) {
                val start = i * hop
                val end = minOf(frames, start + hop)
                var sum = 0.0
                for (f in start until end) {
                    val off = dataOff + f * frameBytes
                    var s = 0
                    for (c in 0 until channels) {
                        val v = le16(off + c * 2).toShort().toInt()
                        s += v
                    }
                    val mono = s.toDouble() / channels
                    sum += mono * mono
                }
                val rms = kotlin.math.sqrt(sum / maxOf(1, end - start)).toFloat() / 32768f
                raw[i] = rms
                if (rms > maxRms) maxRms = rms
            }
            if (maxRms <= 1e-6f) return null
            for (i in raw.indices) {
                val norm = (raw[i] / maxRms).coerceIn(0f, 1f)
                raw[i] = if (norm < 0.04f) 0f else
                    (0.10f + 0.70f * Math.pow(norm.toDouble(), 0.65).toFloat()).coerceIn(0f, 0.85f)
            }
            raw
        } catch (_: Exception) {
            null
        }
    }

    private fun hideStatusNow() {
        statusView?.visibility = View.GONE
    }

    private fun scheduleExpressionReset(delayMs: Long = 6_000L) {
        handler.removeCallbacks(expressionReset)
        handler.postDelayed(expressionReset, delayMs)
    }

    private val expressionReset: Runnable = object : Runnable {
        override fun run() {
            // 说话/执行中不把表情重置回 default（避免看起来随机跳表情）
            if (speechPlaying || aiResponding) {
                handler.postDelayed(this, 2_000L)
                return
            }
            setExpression("default")
        }
    }

    private fun splitForSpeech(raw: String, maxChars: Int = 48): List<String> {
        // 长回复分段合成/播放：每段 ≤ ~48 字（强标点优先断句），既保证每段 CosyVoice
        // 合成在 20s 准备超时内，又避免整段 >300 字被 bridge 降级 Piper / 超时转系统 TTS。
        val text = raw.replace(Regex("\\s+"), " ").trim()
        if (text.isEmpty()) return emptyList()
        val parts = ArrayList<String>()
        val buf = StringBuilder()
        val strong = "。！？!?；;".toSet()
        val soft = "，,、：:".toSet()
        for (ch in text) {
            buf.append(ch)
            val len = buf.length
            if (ch in strong || len >= maxChars || (ch in soft && len >= maxChars / 2)) {
                val piece = buf.toString().trim()
                if (piece.isNotEmpty()) parts.add(piece)
                buf.setLength(0)
            }
        }
        if (buf.isNotEmpty()) {
            val piece = buf.toString().trim()
            if (piece.isNotEmpty()) parts.add(piece)
        }
        // 合并过短碎片（尽量每段 ≤ 64 字），减少请求次数
        val merged = ArrayList<String>()
        for (piece in parts) {
            if (merged.isNotEmpty() &&
                (piece.length < 8 || merged[merged.size - 1].length < 8) &&
                merged[merged.size - 1].length + piece.length <= 64) {
                merged[merged.size - 1] = merged[merged.size - 1] + piece
            } else {
                merged.add(piece)
            }
        }
        return merged
    }

    private data class SpeechItem(
        val text: String,
        var file: File? = null,
        var ready: Boolean = false,
        var failed: Boolean = false,
        var prefetchStarted: Boolean = false,
        var mouthLevels: FloatArray? = null,
    )

    /** 从流式文本缓冲里切一段可读文本：句末优先级最高，避免等整段回复。 */
    private fun takeSpeechChunk(flush: Boolean): String? {
        if (speechBuffer.isEmpty()) return null
        val strong = "。！？!?；;\n".toSet()
        val soft = "，,、：:".toSet()
        val first = speechItems.isEmpty()
        val strongMin = if (first) 4 else 8
        val softMin = if (first) 8 else 20
        val maxLen = if (first) 16 else 48
        var cut = -1
        val len = speechBuffer.length
        for (i in 0 until len) {
            val ch = speechBuffer[i]
            when {
                ch in strong && (i + 1 >= strongMin || flush) -> { cut = i + 1; break }
                ch in soft && (i + 1 >= softMin || flush) -> { cut = i + 1; break }
                i + 1 >= maxLen -> { cut = i + 1; break }
            }
        }
        if (cut < 0 && flush) cut = len
        if (cut <= 0) return null
        val raw = speechBuffer.substring(0, cut).trim()
        speechBuffer.delete(0, cut)
        return raw.ifEmpty { null }
    }

    private fun drainSpeechBuffer(gen: Int, flush: Boolean) {
        if (gen < 0 || gen != speakGeneration) return
        while (true) {
            val chunk = takeSpeechChunk(flush) ?: break
            enqueueSpeechChunk(gen, chunk)
        }
    }

    private fun beginStreamingSpeech(turn: String): Int {
        stopSpeak()
        speechBuffer.setLength(0)
        speechItems.clear()
        speechPlayIndex = 0
        speechPlaying = false
        speechTurnId = turn
        turnSpeechFinalized = false
        speechFallbackActive = false
        if (!ttsEnabled) return -1
        return speakGeneration
    }

    private fun feedStreamingSpeech(gen: Int, delta: String) {
        if (gen < 0 || gen != speakGeneration) return
        speechBuffer.append(delta)
        drainSpeechBuffer(gen, flush = false)
    }

    private fun finishStreamingSpeech(gen: Int, finalText: String) {
        if (gen >= 0 && gen == speakGeneration) {
            if (speechFallbackActive) {
                if (revealSpeechToChat && finalText.isNotBlank() && speechBuffer.isEmpty()) {
                    // 兜底系统 TTS 已在播；剩余文本在 drain 里按块补显
                }
                drainSpeechBuffer(gen, flush = true)
            } else {
                drainSpeechBuffer(gen, flush = true)
                if (speechItems.isEmpty() && finalText.isNotBlank()) {
                    splitForSpeech(finalText).forEach { enqueueSpeechChunk(gen, it) }
                }
            }
        }
        turnSpeechFinalized = true
        if (gen >= 0 && gen == speakGeneration) {
            checkSpeechIdle(gen)
            // 兜底：文字整段到达或流式合成迟迟没出声时，超时后改用系统 TTS 把文字读出来
            if (speechItems.isNotEmpty() && finalText.isNotBlank()) {
                handler.postDelayed({
                    if (gen == speakGeneration && !speechPlaying && !speechFallbackActive &&
                        turnFirstAudioElapsed < 0L && speechPlayIndex < speechItems.size) {
                        android.util.Log.w("NijiSpeech", "stream TTS stalled, fallback to system TTS")
                        fallbackSystemTts(gen, remainingSpeechText().ifBlank { finalText })
                    }
                }, 12_000L)
            }
        } else {
            maybeSendTurnTiming()
            maybeFinalizeAssistantText()
        }
    }

    private fun enqueueSpeechChunk(gen: Int, text: String) {
        if (gen < 0 || gen != speakGeneration) return
        val clean = text.trim()
        if (clean.isEmpty()) return
        if (speechFallbackActive) {
            if (revealSpeechToChat) {
                ChatHub.streamAgent(clean)
                hideStatusNow()
            }
            return
        }
        speechItems.add(SpeechItem(clean))
        if (speechTurnId.isNotBlank() && speechTurnId == activeTurnId) {
            turnChunkCount++
            if (turnFirstChunkElapsed < 0L) turnFirstChunkElapsed = SystemClock.elapsedRealtime()
        }
        kickSpeechPrefetch(gen)
        playNextSpeech(gen)
    }

    /** 最多提前预取当前+下一段，播放当前段时后台合成下一段，消掉段间空档。 */
    private fun kickSpeechPrefetch(gen: Int) {
        if (gen < 0 || gen != speakGeneration) return
        val limit = minOf(speechItems.size, speechPlayIndex + 2)
        for (idx in speechPlayIndex until limit) {
            val item = speechItems[idx]
            if (item.prefetchStarted) continue
            item.prefetchStarted = true
            val turn = speechTurnId
            val dest = File(cacheDir, "tts_${turn.ifBlank { "x" }}_${speechFileSeq++}.wav")
            serviceScope.launch(Dispatchers.IO) {
                val ms = NijiBridge.fetchTtsAudio(applicationContext, item.text, turn, dest)
                val levels = if (ms != null) computeMouthLevels(dest) else null
                handler.post {
                    if (gen != speakGeneration || idx >= speechItems.size || speechItems[idx] !== item) {
                        dest.delete()
                        return@post
                    }
                    item.ready = true
                    item.failed = (ms == null)
                    item.file = if (ms != null) dest else null
                    item.mouthLevels = levels
                    if (ms == null) dest.delete()
                    playNextSpeech(gen)
                }
            }
        }
    }

    private fun remainingSpeechText(): String {
        val sb = StringBuilder()
        for (i in speechPlayIndex until speechItems.size) sb.append(speechItems[i].text)
        sb.append(speechBuffer)
        return sb.toString().trim()
    }

    private fun playNextSpeech(gen: Int) {
        if (gen < 0 || gen != speakGeneration || speechPlaying) return
        if (speechPlayIndex >= speechItems.size) {
            checkSpeechIdle(gen)
            return
        }
        val item = speechItems[speechPlayIndex]
        if (!item.ready) return
        val file = item.file
        if (item.failed || file == null || !file.exists()) {
            fallbackSystemTts(gen, remainingSpeechText())
            return
        }
        speechPlaying = true
        runCatching {
            val mp = MediaPlayer()
            var started = false
            mp.setDataSource(file.absolutePath)
            mp.setOnPreparedListener {
                if (gen != speakGeneration) {
                    runCatching { it.release() }
                    return@setOnPreparedListener
                }
                started = true
                val now = SystemClock.elapsedRealtime()
                if (speechTurnId.isNotBlank() && speechTurnId == activeTurnId && turnFirstAudioElapsed < 0L) {
                    turnFirstAudioElapsed = now
                }
                android.util.Log.i("NijiLatency", "speech_chunk_start idx=$speechPlayIndex at=${now - turnStartElapsed}ms")
                if (revealSpeechToChat && item.text.isNotBlank()) {
                    ChatHub.streamAgent(item.text)
                    hideStatusNow()
                }
                interactionView?.setSpeaking(true)
                if (!interactionMode) startAvatarSpeaking() else stopAvatarSpeaking()
                startMouthSync(gen, mp, item)
                it.start()
            }
            mp.setOnCompletionListener {
                it.release()
                if (mediaPlayer === mp) mediaPlayer = null
                if (gen != speakGeneration) return@setOnCompletionListener
                val finished = speechPlayIndex
                speakTimeout?.let { r -> handler.removeCallbacks(r) }
                speakTimeout = null
                stopMouthSync()
                speechPlayIndex++
                speechPlaying = false
                speechItems.getOrNull(finished)?.file?.delete()
                android.util.Log.i("NijiLatency", "speech_chunk_done idx=$finished at=${SystemClock.elapsedRealtime() - turnStartElapsed}ms")
                kickSpeechPrefetch(gen)
                playNextSpeech(gen)
                maybeFinalizeAssistantText()
            }
            mp.setOnErrorListener { player, _, _ ->
                player.release()
                if (mediaPlayer === mp) mediaPlayer = null
                if (gen == speakGeneration) {
                    speechPlaying = false
                    fallbackSystemTts(gen, remainingSpeechText())
                }
                true
            }
            mediaPlayer = mp
            mp.prepareAsync()
            val timeout = Runnable {
                if (gen == speakGeneration && speechPlaying && mediaPlayer === mp && !started) {
                    runCatching {
                        mp.setOnErrorListener(null)
                        mp.release()
                        if (mediaPlayer === mp) mediaPlayer = null
                        speechPlaying = false
                        fallbackSystemTts(gen, remainingSpeechText())
                    }
                }
            }
            speakTimeout = timeout
            handler.postDelayed(timeout, 12_000L)
        }.onFailure {
            speechPlaying = false
            if (gen == speakGeneration) fallbackSystemTts(gen, remainingSpeechText())
        }
    }

    private fun fallbackSystemTts(gen: Int, text: String) {
        if (gen != speakGeneration) return
        speakTimeout?.let { handler.removeCallbacks(it) }
        speakTimeout = null
        speechPlaying = false
        mediaPlayer?.let { runCatching { it.release() } }
        mediaPlayer = null
        stopMouthSync()
        speechItems.forEach { it.file?.delete() }
        speechItems.clear()
        speechPlayIndex = 0
        speechBuffer.setLength(0)
        interactionView?.setSpeaking(false)
        stopAvatarSpeaking()
        speechFallbackActive = true
        if (revealSpeechToChat && text.isNotBlank()) {
            ChatHub.streamAgent(text)
            hideStatusNow()
        }
        if (text.isNotBlank()) {
            runCatching { tts?.speak(text.take(1200), TextToSpeech.QUEUE_FLUSH, null, "niji") }
        }
        turnAudioCompleted = false
        turnAudioDoneElapsed = SystemClock.elapsedRealtime()
        scheduleExpressionReset()
        maybeSendTurnTiming()
        maybeFinalizeAssistantText()
    }

    private fun checkSpeechIdle(gen: Int) {
        if (gen != speakGeneration) return
        if (speechPlaying || speechPlayIndex < speechItems.size) return
        stopMouthSync()
        interactionView?.setSpeaking(false)
        stopAvatarSpeaking()
        if (!turnSpeechFinalized) return
        if (speechTurnId.isNotBlank() && speechTurnId == activeTurnId && !turnTimingSent) {
            turnAudioDoneElapsed = SystemClock.elapsedRealtime()
            turnAudioCompleted = true
        }
        scheduleExpressionReset()
        maybeSendTurnTiming()
        maybeFinalizeAssistantText()
    }

    private fun maybeFinalizeAssistantText() {
        if (assistantFinalized) return
        if (revealSpeechToChat && (speechPlaying || speechPlayIndex < speechItems.size)) return
        val finalText = pendingFinalText
        ChatHub.endAgentStream(finalText)
        pendingFinalText = null
        assistantFinalized = true
        revealSpeechToChat = false
    }

    private fun maybeSendTurnTiming() {
        if (turnTimingSent || activeTurnId.isBlank() || !turnSpeechFinalized) return
        if (speechTurnId == activeTurnId && (speechPlaying || speechPlayIndex < speechItems.size)) return
        turnTimingSent = true
        val payload = JSONObject()
            .put("turn_id", activeTurnId)
            .put("first_delta_ms", if (turnFirstDeltaElapsed >= 0L) turnFirstDeltaElapsed - turnStartElapsed else JSONObject.NULL)
            .put("done_ms", if (turnDoneElapsed >= 0L) turnDoneElapsed - turnStartElapsed else JSONObject.NULL)
            .put("first_tts_chunk_ms", if (turnFirstChunkElapsed >= 0L) turnFirstChunkElapsed - turnStartElapsed else JSONObject.NULL)
            .put("first_audio_ms", if (turnFirstAudioElapsed >= 0L) turnFirstAudioElapsed - turnStartElapsed else JSONObject.NULL)
            .put("audio_done_ms", if (turnAudioDoneElapsed >= 0L) turnAudioDoneElapsed - turnStartElapsed else JSONObject.NULL)
            .put("chunks", turnChunkCount)
            .put("audio_completed", turnAudioCompleted)
        android.util.Log.i("NijiLatency", "turn_timing $payload")
        val ctx = applicationContext
        val tid = activeTurnId
        serviceScope.launch(Dispatchers.IO) { NijiBridge.sendTiming(ctx, tid, payload) }
    }

    private fun stopSpeak() {
        speakGeneration++
        speakTimeout?.let { handler.removeCallbacks(it) }
        speakTimeout = null
        mediaPlayer?.let { runCatching { it.release() } }
        mediaPlayer = null
        speechPlaying = false
        speechItems.forEach { it.file?.delete() }
        speechItems.clear()
        speechPlayIndex = 0
        speechBuffer.setLength(0)
        runCatching { tts?.stop() }
        ttsFallbackSpeaking = false
        stopMouthSync()
        interactionView?.setSpeaking(false)
        stopAvatarSpeaking()
    }

    private fun speak(text: String) {
        if (!ttsEnabled || text.isBlank()) return
        stopSpeak()
        speechTurnId = ""
        speechPlayIndex = 0
        speechPlaying = false
        speechBuffer.setLength(0)
        speechFallbackActive = false
        revealSpeechToChat = false
        turnSpeechFinalized = true
        val gen = speakGeneration
        val chunks = splitForSpeech(text)
        if (chunks.isEmpty()) return
        chunks.forEach { enqueueSpeechChunk(gen, it) }
    }

    private fun setExpression(state: String) {
        handler.removeCallbacks(expressionReset)
        val bubbleRes = if (currentCharacterId != "niji") {
            fallbackRes("bubble", state) ?: R.drawable.niji_bubble_default
        } else when (state) {
            "happy" -> R.drawable.niji_bubble_happy
            "thinking" -> R.drawable.niji_bubble_thinking
            "surprised" -> R.drawable.niji_bubble_surprised
            "sleepy" -> R.drawable.niji_bubble_sleepy
            "wink" -> R.drawable.niji_bubble_wink
            "pout" -> R.drawable.niji_bubble_pout
            else -> R.drawable.niji_bubble_default
        }
        val faceRes = if (currentCharacterId != "niji") {
            fallbackRes("face", state) ?: R.drawable.niji_face_default
        } else when (state) {
            "happy" -> R.drawable.niji_face_happy
            "thinking" -> R.drawable.niji_face_thinking
            "surprised" -> R.drawable.niji_face_surprised
            "sleepy" -> R.drawable.niji_face_sleepy
            "wink" -> R.drawable.niji_face_wink
            "pout" -> R.drawable.niji_face_pout
            else -> R.drawable.niji_face_default
        }
        bubbleIconView?.setImageResource(bubbleRes)
        panelAvatar?.setImageResource(faceRes)
        lastExpressionState = state
        interactionView?.setMood(state)
        updateExecutionUi()
    }

    private fun showKeyboard(view: View) {
        view.requestFocus()
        val manager = getSystemService(Context.INPUT_METHOD_SERVICE) as? InputMethodManager
        view.postDelayed({
            runCatching { manager?.showSoftInput(view, InputMethodManager.SHOW_IMPLICIT) }
        }, 120L)
        // 展开历史+键盘时 EMUI 的 resize 时机不稳定，多拍几次布局修正
        panelView?.postDelayed({ adjustPanelLayout() }, 160L)
        panelView?.postDelayed({ adjustPanelLayout() }, 380L)
        panelView?.postDelayed({ adjustPanelLayout() }, 700L)
    }

    private fun hideKeyboard() {
        val input = inputField ?: return
        val manager = getSystemService(Context.INPUT_METHOD_SERVICE) as? InputMethodManager
        val token = input.windowToken ?: panelView?.windowToken
        if (token != null) runCatching { manager?.hideSoftInputFromWindow(token, 0) }
        input.clearFocus()
        // 交互模式发送后底部输入栏会 GONE；EMUI overlay 下再补一次延迟收起，确保 IME 真的落下
        panelView?.postDelayed({
            runCatching {
                val t = input.windowToken ?: panelView?.windowToken
                if (t != null) manager?.hideSoftInputFromWindow(t, 0)
            }
        }, 100L)
    }

    // ----------------------------------------------------------------- voice

    private fun restoreInputCapsuleHeight() {
        val cap = inputCapsuleView ?: return
        if (voiceCapsuleHeight > 0) {
            voiceCapsuleHeight = 0
            val lp = cap.layoutParams
            lp.height = LinearLayout.LayoutParams.WRAP_CONTENT
            cap.layoutParams = lp
            cap.requestLayout()
            panelView?.post { adjustPanelLayout() }
        }
    }

    private fun startVoiceInput() {
        if (voiceActive) return
        if (interactionMode && isAssistantAudioActive()) {
            // 防御：任何路径开始录音前先停掉霓霓播报，避免把自己的 TTS 录回去
            bargeInStopAssistant()
        }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            notifyUser("缺少麦克风权限")
            return
        }

        val realtime = interactionMode
        val recorder = VoiceClipRecorder(cacheDir)
        val started = recorder.start { rms ->
            handler.post {
                setMicLevel(rms)
                if (voiceRealtime) handleRealtimeVoiceLevel(rms)
            }
        }
        if (!started) {
            notifyUser("无法启动录音")
            return
        }

        voiceRecorder = recorder
        voiceActive = true
        voiceReleased = false
        voiceRealtime = realtime
        actionButton?.background = gradient(
            intArrayOf(0xFFFF7A5C.toInt(), 0xFFE33A3A.toInt()),
            dp(20).toFloat()
        )
        if (realtime) {
            // 交互模式实时转写：输入框保持可见，边说边把识别文字填进去；停顿后自动发送
            inputField?.visibility = View.VISIBLE
            voiceWaveView?.stopWave()
            voiceWaveView?.visibility = View.GONE
            inputField?.let {
                it.setText("")
                it.requestLayout()
            }
            showStatus("正在听…说完停顿会自动发送")
            startVoiceLiveLoop()
        } else {
            // 输入栏形状保持不变：固定当前胶囊高度，文字区切换为声波线条
            inputCapsuleView?.let { cap ->
                val h = cap.height
                if (h > 0) {
                    voiceCapsuleHeight = h
                    val lp = cap.layoutParams
                    lp.height = h
                    cap.layoutParams = lp
                }
            }
            inputField?.visibility = View.INVISIBLE
            voiceWaveView?.visibility = View.VISIBLE
            voiceWaveView?.startWave()
            hideStatusNow()
        }
        setMicLevel(0f)
        updateActionButton()
        bumpInteractionInputTimer()
    }

    /** 交互模式实时转写循环：周期性把累积 PCM 快照发 PC STT，用全量文本刷新输入框。 */
    private fun startVoiceLiveLoop() {
        voiceLiveJob?.cancel()
        voiceLiveText = ""
        voiceLiveSpeechDetected = false
        voiceLiveLastSpeechAt = 0L
        voiceLiveStartedAt = SystemClock.elapsedRealtime()
        voiceLiveJob = serviceScope.launch {
            while (voiceActive && voiceRealtime) {
                delay(VOICE_LIVE_INTERVAL_MS)
                if (!voiceActive || !voiceRealtime) break
                val recorder = voiceRecorder ?: break
                val snap = File(cacheDir, "bubble_voice_live_${System.currentTimeMillis()}.wav")
                val ok = withContext(Dispatchers.IO) {
                    runCatching { recorder.snapshotWav(snap) != null }.getOrDefault(false)
                }
                if (!ok) continue
                val (text, _) = withContext(Dispatchers.IO) {
                    NijiBridge.transcribeSync(applicationContext, snap)
                }
                runCatching { snap.delete() }
                if (!voiceActive || !voiceRealtime) break
                val cleaned = text?.trim().orEmpty()
                if (cleaned.isNotEmpty()) {
                    voiceLiveText = cleaned
                    handler.post {
                        if (voiceActive && voiceRealtime) {
                            inputField?.let { field ->
                                if (field.text?.toString() != cleaned) {
                                    field.setText(cleaned)
                                    field.setSelection(cleaned.length)
                                }
                            }
                            panelView?.post { adjustPanelLayout() }
                        }
                    }
                }
            }
        }
    }

    /** RMS 语音活动检测：说完静音一段后自动停止发送；超长强制结束。 */
    private fun handleRealtimeVoiceLevel(rms: Float) {
        if (!voiceRealtime || !voiceActive) return
        val now = SystemClock.elapsedRealtime()
        if (rms >= VOICE_SPEECH_RMS) {
            voiceLiveSpeechDetected = true
            voiceLiveLastSpeechAt = now
        } else if (voiceLiveSpeechDetected &&
            now - voiceLiveLastSpeechAt >= VOICE_SILENCE_END_MS &&
            now - voiceLiveStartedAt >= VOICE_SPEECH_MIN_MS
        ) {
            stopVoiceInput()
            return
        }
        if (now - voiceLiveStartedAt >= VOICE_MAX_RECORD_MS) {
            stopVoiceInput()
        }
    }

    /** 用户再点一次麦克风：结束持续监听会话（若当前这段已有语音，先走完发送）。 */
    private fun stopContinuousVoiceSession() {
        voiceContinuous = false
        voiceWaitingReply = false
        continuousResumeRunnable?.let { handler.removeCallbacks(it) }
        continuousResumeRunnable = null
        if (voiceActive && !voiceReleased) {
            stopVoiceInput()
        } else {
            showStatus("已停止持续监听")
            hideStatusLater(1_200L)
            updateActionButton()
        }
    }

    /** 持续监听：等霓霓回复文本与 TTS 播完后，自动重新开始录制下一段。 */
    private fun scheduleContinuousResume(delayMs: Long = 350L) {
        if (!voiceContinuous || !interactionMode) return
        continuousResumeRunnable?.let { handler.removeCallbacks(it) }
        voiceWaitingReply = true
        val runnable = object : Runnable {
            override fun run() {
                continuousResumeRunnable = null
                if (!voiceContinuous || !interactionMode || voiceActive) {
                    voiceWaitingReply = false
                    return
                }
                if (!isAssistantAudioActive() && !NijiBridge.isBusy()) {
                    voiceWaitingReply = false
                    if (!panelShown) {
                        voiceContinuous = false
                        return
                    }
                    showInteractionInput(showKeyboard = false)
                    startVoiceInput()
                } else {
                    continuousResumeRunnable = this
                    handler.postDelayed(this, 250L)
                }
            }
        }
        continuousResumeRunnable = runnable
        handler.postDelayed(runnable, delayMs)
    }

    /** 静默终止当前语音会话（关闭面板/切模式/销毁时，不发送、不转写）。 */
    private fun abortVoiceSession() {
        voiceContinuous = false
        voiceWaitingReply = false
        continuousResumeRunnable?.let { handler.removeCallbacks(it) }
        continuousResumeRunnable = null
        voiceRealtime = false
        voiceLiveJob?.cancel()
        voiceLiveJob = null
        if (voiceActive) {
            voiceReleased = true
            val file = voiceRecorder?.stop()
            voiceRecorder = null
            runCatching { file?.delete() }
            voiceActive = false
            micBusy = false
            voiceLiveText = ""
            voiceWaveView?.stopWave()
            voiceWaveView?.visibility = View.GONE
            inputField?.visibility = View.VISIBLE
            restoreInputCapsuleHeight()
            actionButton?.scaleX = 1f
            actionButton?.scaleY = 1f
            updateActionButton()
        }
    }

    private fun stopVoiceInput() {
        if (!voiceActive || voiceReleased) return
        voiceReleased = true
        val wasRealtime = voiceRealtime
        val liveFallback = voiceLiveText
        voiceRealtime = false
        voiceLiveJob?.cancel()
        voiceLiveJob = null
        val file = voiceRecorder?.stop()
        voiceRecorder = null
        // 松手先恢复文字输入框，识别完把文字填进去
        voiceWaveView?.stopWave()
        voiceWaveView?.visibility = View.GONE
        inputField?.visibility = View.VISIBLE
        restoreInputCapsuleHeight()
        actionButton?.scaleX = 1f
        actionButton?.scaleY = 1f
        setMicTranscribing(true)
        showStatus("正在识别…")
        if (file == null) {
            finishVoice(null, if (wasRealtime) "录音太短，请再说一次" else "录音太短，请按住多说一会")
            return
        }
        if (voiceSampleMode) {
            // 语音样本模式：原始 WAV（16k mono PCM16）作为附件上传，同时转写文字填入输入框
            showStatus("正在保存录音样本…")
            val bytes = runCatching { file.readBytes() }.getOrNull()
            if (bytes != null && bytes.isNotEmpty()) {
                val stamp = SimpleDateFormat("yyyyMMdd-HHmmss", Locale.getDefault()).format(Date())
                val name = "voice-sample-$stamp.wav"
                val id = AttachmentBus.nextId()
                AttachmentBus.publish(
                    AttachmentItem(
                        id = id, path = "", name = name, mime = "audio/wav",
                        size = bytes.size.toLong(), preview = null,
                    )
                )
                serviceScope.launch(Dispatchers.IO) {
                    val path = runCatching {
                        NijiBridge.uploadFileSync(applicationContext, name, "audio/wav", bytes)
                    }.getOrNull()
                    if (path != null) AttachmentBus.publishUpdate(id, path, bytes.size.toLong())
                    else AttachmentBus.publishFailed(id)
                }
            }
            serviceScope.launch {
                val (text, error) = transcribe(file)
                runCatching { file.delete() }
                finishVoice(text, error)
            }
            return
        }
        serviceScope.launch {
            val (text, error) = transcribe(file)
            runCatching { file.delete() }
            val finalText = if (text.isNullOrBlank() && wasRealtime) liveFallback else text
            val finalError = if (finalText.isNullOrBlank()) error else null
            finishVoice(finalText, finalError, autoSend = wasRealtime && interactionMode)
        }
    }

    private suspend fun transcribe(file: File): Pair<String?, String?> {
        // ① PC bridge SenseVoice（中文质量最好，RTX5070/CPU 亚秒级）；
        // ② Vosk 离线兜底；③ 系统 injected-audio 转写（Android 12+ 才可用）。
        val viaBridge = withContext(Dispatchers.IO) {
            NijiBridge.transcribeSync(this@BubbleOverlayService, file)
        }
        if (viaBridge.first != null) return viaBridge

        // Prefer the offline model when one is installed: injected-audio
        // recognition times out on this device's engine.
        if (VoskTranscriber.isAvailable(this)) {
            val text = withContext(Dispatchers.IO) { VoskTranscriber.transcribe(this@BubbleOverlayService, file) }
                ?.trim().orEmpty()
            return if (text.isNotEmpty()) text to null else null to "未识别到语音"
        }

        val args = buildJsonObject {
            put("action", "transcribe_file")
            put("audio_path", file.absolutePath)
            put("language_tag", Locale.getDefault().toLanguageTag())
            put("prefer_offline", false)
            put("timeout_seconds", 40)
        }
        val result = runCatching { TranscribeAudioTool().execute(args, this) }.getOrElse {
            return null to "识别失败：${it.message ?: "unknown"}"
        }
        if (result.isError) {
            return null to (result.toolError ?: "识别失败")
        }
        val raw = result.content.firstOrNull()?.text.orEmpty()
        val json = runCatching { JSONObject(raw) }.getOrNull()
            ?: return null to "识别结果解析失败"
        val text = json.optString("text").trim()
        return if (text.isNotEmpty()) text to null else null to "未识别到语音"
    }

    private fun finishVoice(text: String?, error: String?, autoSend: Boolean = false) {
        if (!voiceActive) return
        voiceActive = false
        voiceReleased = false
        voiceRealtime = false
        voiceLiveJob?.cancel()
        voiceLiveJob = null
        voiceLiveText = ""
        setMicTranscribing(false)
        voiceWaveView?.stopWave()
        voiceWaveView?.visibility = View.GONE
        inputField?.visibility = View.VISIBLE
        restoreInputCapsuleHeight()

        if (!text.isNullOrBlank()) {
            val input = inputField
            if (input != null) {
                input.setText(text)
                input.setSelection(text.length)
                input.requestLayout()
                updateActionButton()
                panelView?.post { adjustPanelLayout() }
                if (autoSend) {
                    // 交互模式实时转写：说完自动发送（不再等用户点发送）
                    hideStatusNow()
                    sendTypedInput()
                    if (voiceContinuous && interactionMode) {
                        // 持续监听：等回复/TTS 结束后自动开始下一段
                        scheduleContinuousResume()
                    }
                } else {
                    // 普通/长按模式：只转成文字填进输入栏，由用户确认后点发送
                    showStatus("已转写，点发送")
                    hideStatusLater(1_500L)
                }
            } else {
                notifyUser(text)
            }
        } else {
            val message = error ?: "未识别到语音"
            if (voiceContinuous && interactionMode) {
                // 持续监听中某段没识别到：闪一下提示后自动继续听
                showStatus(message)
                scheduleContinuousResume(800L)
            } else if (panelShown) {
                showStatus(message)
                hideStatusLater(2_500L)
            } else {
                notifyUser(message)
            }
        }
    }

    private fun notifyUser(message: String) {
        runCatching { Toast.makeText(this, message, Toast.LENGTH_SHORT).show() }
    }

    private fun showStatus(text: String) {
        progressRow?.visibility = View.GONE
        statusView?.text = text
        statusView?.visibility = View.VISIBLE
    }

    private fun hideStatusLater(delayMs: Long) {
        handler.postDelayed({ statusView?.visibility = View.GONE }, delayMs)
    }

    // -------------------------------------------------------------- progress

    private data class ProgressState(val text: String, val warn: Boolean)

    private fun startProgressTicker() {
        progressJob?.cancel()
        progressJob = serviceScope.launch {
            while (true) {
                updateProgress()
                delay(1_000L)
            }
        }
    }

    private fun stopProgressTicker() {
        progressJob?.cancel()
        progressJob = null
        progressRow?.visibility = View.GONE
    }

    /**
     * Distinguishes "agent is executing" from "nobody is listening" — the phone
     * cannot otherwise tell a slow task from a dead bridge or a broken network.
     */
    private fun updateProgress() {
        val row = progressRow ?: return
        if (!panelShown) {
            row.visibility = View.GONE
            return
        }
        val now = System.currentTimeMillis()
        val status = ChatHub.agentStatus()
        val last = ChatHub.history(1).lastOrNull()
        val pendingUser = last != null && last.role == ChatHub.ROLE_USER
        val state = when {
            status.working && pendingUser && last != null && last.timestamp > status.workingSinceMs ->
                ProgressState(
                    "排队中 · 上一个任务结束后执行（已等 ${secondsSince(status.workingSinceMs, now)}s）",
                    false
                )

            status.working -> {
                val elapsed = secondsSince(status.workingSinceMs, now)
                val heartbeatAge = secondsSince(status.lastHeartbeatMs, now)
                when {
                    heartbeatAge > HEARTBEAT_STALE_S -> ProgressState(
                        "执行中，但 ${heartbeatAge}s 无心跳 · 网络或 bridge 可能异常",
                        true
                    )

                    elapsed >= LONG_TASK_S -> ProgressState(
                        "agent 执行中 · ${elapsed}s（任务较长，请继续等待）",
                        false
                    )

                    else -> ProgressState("agent 执行中 · ${elapsed}s", false)
                }
            }

            pendingUser && last != null -> {
                val elapsed = secondsSince(last.timestamp, now)
                val bridgeFresh = status.lastWaitAtMs > 0 &&
                    secondsSince(status.lastWaitAtMs, now) <= BRIDGE_FRESH_S
                when {
                    status.activeWaiters > 0 ->
                        ProgressState("agent 已接入，准备执行…（${elapsed}s）", false)

                    elapsed >= PENDING_FAIL_S -> ProgressState(
                        "发送失败 · ${elapsed}s 无响应（bridge 掉线或网络中断），请重试",
                        true
                    )

                    elapsed < 5 -> ProgressState("等待 agent 接入…（${elapsed}s）", false)

                    bridgeFresh -> ProgressState("agent 已收到，正在处理…（${elapsed}s）", false)

                    else -> ProgressState(
                        "agent 未连接 · 请检查 PC 上的 bridge（${elapsed}s）",
                        true
                    )
                }
            }

            else -> null
        }
        if (state == null) {
            row.visibility = View.GONE
            return
        }
        statusView?.visibility = View.GONE
        row.visibility = View.VISIBLE
        val color = if (state.warn) PROGRESS_WARN else PROGRESS_RUNNING
        progressLabel?.text = state.text
        progressLabel?.setTextColor(color)
        progressSpinner?.indeterminateTintList = ColorStateList.valueOf(color)
    }

    private fun secondsSince(sinceMs: Long, nowMs: Long): Long =
        ((nowMs - sinceMs).coerceAtLeast(0L) / 1000L)

    // ---------------------------------------------------------------- helpers

    private fun overlayType(): Int =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
        } else {
            @Suppress("DEPRECATION")
            WindowManager.LayoutParams.TYPE_PHONE
        }

    private fun gradient(colors: IntArray, radius: Float) = GradientDrawable(
        GradientDrawable.Orientation.TL_BR,
        colors
    ).apply { cornerRadius = radius }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    companion object {
        const val ACTION_SHOW = "com.pocketmcp.bubble.SHOW"
        const val ACTION_HIDE = "com.pocketmcp.bubble.HIDE"

        // Same ballpark as the system screen recorder's floating ball.
        const val BUBBLE_DP = 44
        const val DOCK_HIDDEN_FRACTION = 0.45f

        private val PROGRESS_RUNNING = 0xFF8FB0FF.toInt()
        private val PROGRESS_WARN = 0xFFFFB74D.toInt()
        private const val HEARTBEAT_STALE_S = 25L
        private const val LONG_TASK_S = 180L
        private const val BRIDGE_FRESH_S = 40L
        private const val PENDING_FAIL_S = 60L  // pending 无响应上限：显示发送失败而非永远等待
        private const val MAX_CAPTURE_SCROLLS = 6  // 长按收藏多屏滚动上限

        private const val CHANNEL_ID = "niji_bubble_service"
        private const val NOTIFICATION_ID = 4201
        private const val MENU_COPY_ALL = 1001
        private const val MENU_COPY_SELECTED = 1002
        private const val MENU_QUOTE = 1003
        private const val MENU_UPVOTE = 1004
        private const val MENU_DOWNVOTE = 1005

        // 交互模式实时转写：每 0.9s 重转写整段累积音频（SenseVoice 全上下文，避免碎片错字）；
        // RMS 阈值用于语音活动检测，说完静音 2s 自动停止并发送；最长 120s 兜底。
        // 2026-12-26 饲主反馈：说话中途被自动发送；旧值 1.3s/30s + 0.025 阈值太激进，
        // 容易把轻柔说话/换气当成说完了，或长句撞上 30s 硬上限。放宽为 2s/120s/0.015。
        private const val VOICE_LIVE_INTERVAL_MS = 900L
        private const val VOICE_SPEECH_RMS = 0.015f
        private const val VOICE_SILENCE_END_MS = 2_000L
        private const val VOICE_SPEECH_MIN_MS = 500L
        private const val VOICE_MAX_RECORD_MS = 120_000L

        const val PREFS_NAME = "pocket_mcp_prefs"
        const val KEY_BUBBLE_ENABLED = "pref_bubble_enabled"
        const val KEY_TTS_ENABLED = "niji_tts_enabled"

        fun isEnabled(context: Context): Boolean =
            context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .getBoolean(KEY_BUBBLE_ENABLED, false)

        fun start(context: Context) {
            if (!Settings.canDrawOverlays(context)) return
            runCatching {
                context.startService(
                    Intent(context, BubbleOverlayService::class.java).apply {
                        action = ACTION_SHOW
                    }
                )
            }
        }

        fun startIfPermitted(context: Context) {
            if (!isEnabled(context)) return
            start(context)
        }

        // 系统分享面板 → MainActivity 上传完成后的待投递附件（服务未启动时先攒着）
        private val pendingShared = mutableListOf<AttachmentItem>()

        /** 把分享上传好的图片投递给气泡输入栏；气泡未开启或无悬浮窗权限返回 false。 */
        fun deliverSharedAttachment(context: Context, item: AttachmentItem): Boolean {
            if (!isEnabled(context) || !Settings.canDrawOverlays(context)) return false
            synchronized(pendingShared) { pendingShared.add(item) }
            start(context)
            return true
        }

        fun stop(context: Context) {
            runCatching { context.stopService(Intent(context, BubbleOverlayService::class.java)) }
        }

        @Volatile
        private var instanceRef: BubbleOverlayService? = null

        val EXPRESSIONS = listOf("default", "happy", "thinking", "surprised", "sleepy", "wink", "pout")

        /** Agent（MCP 工具）控制表情的入口；8 秒后（非 default/thinking）自动回落默认。 */
        fun setExpressionByName(name: String): Boolean {
            val normalized = name.trim().lowercase()
            if (normalized !in EXPRESSIONS) return false
            val service = instanceRef ?: return false
            service.handler.post {
                service.setExpression(normalized)
                if (normalized != "default" && normalized != "thinking") {
                    service.scheduleExpressionReset(8_000L)
                }
            }
            return true
        }

        /** The panel's full-screen window would block the agent's screen reads and taps. */
        fun hidePanelForAgent(visualHideHistory: Boolean = true) {
            val service = instanceRef ?: return
            if (Looper.myLooper() == Looper.getMainLooper()) {
                // agent 任何屏幕工具前强制收起模式/工具授权 sheet，防止它点击 UI 改授权或切模式
                service.closeModeSheet()
                service.closeToolAuthSheet()
                service.hideExecutionHistoryForTool(visualHideHistory)
                if (service.panelShown) {
                    service.restorePanelAfterAgent = true
                    service.restoreInteractionAfterAgent = service.interactionMode
                    service.hidePanel(byAgent = true)
                }
                return
            }
            // Wait for the main thread so the next MCP tool sees the real screen.
            val done = CountDownLatch(1)
            val posted = service.handler.post {
                try {
                    service.closeModeSheet()
                    service.closeToolAuthSheet()
                    service.hideExecutionHistoryForTool(visualHideHistory)
                    if (service.panelShown) {
                        service.restorePanelAfterAgent = true
                        service.restoreInteractionAfterAgent = service.interactionMode
                        service.hidePanel(byAgent = true)
                    }
                } finally {
                    done.countDown()
                }
            }
            if (posted) runCatching { done.await(1, TimeUnit.SECONDS) }
        }

        /** MCP 屏幕工具执行结束后恢复用户打开的执行历史浮层（工具执行期间临时移除，避免遮挡/被读入屏幕树）。 */
        fun restoreExecutionHistoryAfterScreenTool() {
            val service = instanceRef ?: return
            service.handler.post { service.restoreExecutionHistoryAfterTool() }
        }
    }
}
