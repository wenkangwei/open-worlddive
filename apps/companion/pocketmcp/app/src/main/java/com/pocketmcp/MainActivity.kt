package com.pocketmcp

import android.Manifest
import android.content.*
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.Settings
import android.view.HapticFeedbackConstants
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.*
import androidx.compose.animation.core.*
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import com.pocketmcp.accessibility.PhoneAccessibilityService
import com.pocketmcp.bubble.BubbleOverlayService
import com.pocketmcp.bubble.NijiBridge
import com.pocketmcp.security.SecurePrefs
import com.pocketmcp.service.McpServerService
import com.pocketmcp.service.TsnetService
import com.pocketmcp.tools.NotificationListenerService
import com.pocketmcp.ui.components.AppTabBar
import com.pocketmcp.ui.components.NavPage
import com.pocketmcp.ui.screens.*
import com.pocketmcp.ui.theme.PocketMCPTheme
import com.pocketmcp.util.AccessibilitySetup
import com.pocketmcp.util.ApiKeyGenerator
import com.pocketmcp.util.McpConfigBuilder
import com.pocketmcp.util.UpdateChecker
import com.pocketmcp.util.UpdateManifest
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.net.Inet4Address
import java.net.NetworkInterface
import java.time.LocalTime
import java.time.format.DateTimeFormatter

public class MainActivity : ComponentActivity() {

    private val preferences by lazy {
        getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
    }

    public data class LogEvent(
        public val timestamp: String,
        public val message: String,
        public val level: LogLevel
    )
    public enum class LogLevel { INFO, TOOL, REQUEST, ERROR }

    /** One reachable IPv4 address, tagged with the interface it lives on (wlan0, ap0, ...). */
    public data class LocalIp(
        public val address: String,
        public val interfaceName: String
    )

    private val logEvents = mutableStateListOf<LogEvent>()

    // State holders for Compose
    private var isServerRunning by mutableStateOf(false)
    private var serverStatusText by mutableStateOf("")
    private var serverStatusDetail by mutableStateOf("")
    private var serverHasError by mutableStateOf(false)
    private var isSecured by mutableStateOf(false)
    private var ipAddress by mutableStateOf("")
    private var localIps by mutableStateOf(listOf<LocalIp>())
    // User-pinned endpoint address; null = follow the active network automatically.
    private var endpointIpOverride by mutableStateOf<String?>(null)
    private var endpoint by mutableStateOf("")
    private var portText by mutableStateOf("8080")
    private var apiKeyText by mutableStateOf("")
    private var mcpConfigText by mutableStateOf("")

    // Server stats
    private var uptimeMs by mutableStateOf(0L)
    private var requestCount by mutableStateOf(0)
    private var toolCallCount by mutableStateOf(0)
    private var errorCount by mutableStateOf(0)
    private var connectionCount by mutableStateOf(0)

    private var accessibilityEnabled by mutableStateOf(false)
    private var secureSettingsGranted by mutableStateOf(false)
    private var notificationAccessEnabled by mutableStateOf(false)
    private var mediaAccessEnabled by mutableStateOf(false)
    private var smsPermissionGranted by mutableStateOf(false)
    private var contactsPermissionGranted by mutableStateOf(false)
    private var callPermissionGranted by mutableStateOf(false)
    private var locationPermissionGranted by mutableStateOf(false)
    private var recordAudioPermissionGranted by mutableStateOf(false)
    private var cameraPermissionGranted by mutableStateOf(false)
    private var tailscaleEnabled by mutableStateOf(false)
    private var developerModeEnabled by mutableStateOf(false)
    private var keepAliveEnabled by mutableStateOf(true)
    private var keepAliveReady by mutableStateOf(false)
    private var bubbleEnabled by mutableStateOf(false)
    private var overlayPermissionGranted by mutableStateOf(false)
    private var notificationPermissionGranted by mutableStateOf(false)
    private var safetyFilterMode by mutableStateOf(SAFETY_STRICT)

    // First-run setup guide
    private var showSetupChoice by mutableStateOf(false)
    private var showAdbInstructions by mutableStateOf(false)
    private var showSetupGuide by mutableStateOf(false)
    private var setupGuideStartIndex by mutableStateOf(0)
    private var honorStartupConfirmed by mutableStateOf(false)
    private var batteryWhitelisted by mutableStateOf(false)

    // True while the server start is waiting on the microphone permission prompt.
    private var pendingStartAfterGrant = false

    // Connection info keeps itself fresh: system network callbacks catch link changes
    // instantly, and a slow tick covers the case where an interface flaps without
    // the default network changing (e.g. hotspot AP IP reassigned).
    private var networkCallback: ConnectivityManager.NetworkCallback? = null
    private val networkRefreshHandler = Handler(Looper.getMainLooper())
    private val networkRefreshTick = object : Runnable {
        override fun run() {
            renderConnectionInfo()
            networkRefreshHandler.postDelayed(this, NETWORK_REFRESH_INTERVAL_MS)
        }
    }

    // In-app updater state. NOTE: never read preferences from a field initializer —
    // the Activity context is not attached during construction and the app crashes
    // instantly on launch. The saved source URL is restored in restoreSavedSettings().
    private val updateScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var updateSourceUrl by mutableStateOf(UpdateChecker.DEFAULT_SOURCE_URL)
    private var updateStatus by mutableStateOf("Installed build: v${BuildConfig.VERSION_NAME}")
    private var updateAvailable by mutableStateOf(false)
    private var updateManifest by mutableStateOf<UpdateManifest?>(null)
    private var isUpdateInstalling by mutableStateOf(false)
    private var lastAutoUpdateCheckMs = 0L

    private val statusReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action != McpServerService.ACTION_STATUS) return

            val running = intent.getBooleanExtra(McpServerService.EXTRA_RUNNING, false)
            val status = intent.getStringExtra(McpServerService.EXTRA_STATUS)
            val error = intent.getStringExtra(McpServerService.EXTRA_ERROR)
            val secured = intent.getBooleanExtra(
                McpServerService.EXTRA_SECURED,
                !apiKeyText.isNullOrBlank()
            )

            isServerRunning = running
            serverStatusText = resolveStatusText(running, status)
            serverStatusDetail = when {
                !error.isNullOrBlank() -> "Error: $error"
                running -> "Listening for MCP connections"
                else -> "Server idle"
            }
            serverHasError = !error.isNullOrBlank()
            isSecured = secured

            uptimeMs = intent.getLongExtra(McpServerService.EXTRA_UPTIME_MS, 0L)
            requestCount = intent.getIntExtra(McpServerService.EXTRA_REQUEST_COUNT, 0)
            toolCallCount = intent.getIntExtra(McpServerService.EXTRA_TOOL_CALL_COUNT, 0)
            errorCount = intent.getIntExtra(McpServerService.EXTRA_ERROR_COUNT, 0)
            connectionCount = intent.getIntExtra(McpServerService.EXTRA_CONNECTION_COUNT, 0)

            addRuntimeLog("Status update: ${resolveStatusText(running, status)}", LogLevel.INFO)
        }
    }

    private val requestPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { _ ->
        refreshPermissionStates()
    }

    private val micPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        val shouldStart = pendingStartAfterGrant
        pendingStartAfterGrant = false

        keepAliveReady = granted
        if (granted) {
            addRuntimeLog("Microphone permission granted — keep-alive ready", LogLevel.INFO)
        } else {
            addRuntimeLog(
                "Microphone permission denied — server runs without keep-alive",
                LogLevel.ERROR
            )
        }

        when {
            shouldStart -> launchServerProcess()
            granted && isServerRunning -> startService(
                Intent(this, McpServerService::class.java).apply {
                    action = McpServerService.ACTION_START_KEEPALIVE
                }
            )
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        restoreSavedSettings()
        restoreUiPreferences()
        honorStartupConfirmed = preferences.getBoolean(PREF_HONOR_STARTUP_CONFIRMED, false)
        showSetupChoice = !preferences.getBoolean(PREF_SETUP_COMPLETED, false)
        refreshPermissionStates()
        renderConnectionInfo()
        registerNetworkMonitoring()

        setContent {
            PocketMCPTheme {
                MainScreen()
            }
        }

        addRuntimeLog("Dashboard loaded", LogLevel.INFO)
        handleShareIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleShareIntent(intent)
    }

    /** 系统分享面板入口：微信文章/小红书/浏览器 → 分享 → Niji 收藏 → /v1/collect；
     *  图片分享（ACTION_SEND / SEND_MULTIPLE，image 类型）→ 上传 bridge → 添加到气泡输入栏。 */
    private fun handleShareIntent(intent: Intent?) {
        val action = intent?.action
        if ((action == Intent.ACTION_SEND || action == Intent.ACTION_SEND_MULTIPLE) &&
            intent?.type.orEmpty().startsWith("image/")
        ) {
            handleSharedImages(intent!!, action)
            return
        }
        if (action != Intent.ACTION_SEND) return
        val shared = intent.getStringExtra(Intent.EXTRA_TEXT)?.trim().orEmpty()
        if (shared.isBlank()) return
        val appContext = applicationContext
        CoroutineScope(Dispatchers.IO).launch {
            // 分享文本通常是「标题 + 换行 + 链接」，链接行单独提给 organizer 抓全文
            val lines = shared.lines()
            val url = lines.firstOrNull { it.startsWith("http") }.orEmpty()
            val text = lines.filter { !it.startsWith("http") }.joinToString("\n").trim()
                .ifEmpty { url }
            val (resp, err) = NijiBridge.collectSync(appContext, text, url, "share")
            withContext(Dispatchers.Main) {
                android.widget.Toast.makeText(
                    appContext,
                    if (resp != null) "已收藏到知识库 ✓（agent 整理中）" else "收藏失败：$err",
                    android.widget.Toast.LENGTH_LONG
                ).show()
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun handleSharedImages(intent: Intent, action: String?) {
        val uris = mutableListOf<Uri>()
        if (action == Intent.ACTION_SEND_MULTIPLE) {
            intent.getParcelableArrayListExtra<Uri>(Intent.EXTRA_STREAM)?.let { uris.addAll(it) }
            if (uris.isEmpty()) {
                intent.clipData?.let { clip ->
                    for (i in 0 until clip.itemCount) clip.getItemAt(i)?.uri?.let { uris.add(it) }
                }
            }
        } else {
            val u = intent.getParcelableExtra<Uri>(Intent.EXTRA_STREAM)
                ?: intent.clipData?.getItemAt(0)?.uri
            if (u != null) uris.add(u)
        }
        if (uris.isEmpty()) return
        val appContext = applicationContext
        CoroutineScope(Dispatchers.IO).launch {
            var added = 0
            var uploadedButNoBubble = false
            for (uri in uris) {
                val name = queryShareName(uri)
                val mime = contentResolver.getType(uri) ?: guessShareMime(name)
                val raw = runCatching {
                    contentResolver.openInputStream(uri)?.use { it.readBytes() }
                }.getOrNull() ?: continue
                val bytes = compressShareImage(raw)
                val path = NijiBridge.uploadFileSync(appContext, name, mime, bytes) ?: continue
                val item = com.pocketmcp.bubble.AttachmentItem(
                    id = com.pocketmcp.bubble.AttachmentBus.nextId(),
                    path = path, name = name, mime = mime,
                    size = bytes.size.toLong(), preview = decodeShareThumb(bytes),
                )
                if (BubbleOverlayService.deliverSharedAttachment(appContext, item)) added++
                else uploadedButNoBubble = true
            }
            val msg = when {
                added > 0 -> "已添加 $added 张图片到气泡输入栏，说句话或直接发送 ✓"
                uploadedButNoBubble -> "图片已上传，但气泡面板未开启：请先在 Niji 里开启气泡面板"
                else -> "图片分享失败：PC 不可达或读取失败"
            }
            withContext(Dispatchers.Main) {
                android.widget.Toast.makeText(appContext, msg, android.widget.Toast.LENGTH_LONG).show()
            }
        }
    }

    private fun queryShareName(uri: Uri): String {
        var name = ""
        runCatching {
            contentResolver.query(uri, null, null, null, null)?.use { c ->
                if (c.moveToFirst()) {
                    val idx = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
                    if (idx >= 0) c.getString(idx)?.takeIf { it.isNotBlank() }?.let { name = it }
                }
            }
        }
        if (name.isBlank()) name = "share_${System.currentTimeMillis()}.jpg"
        return name
    }

    private fun guessShareMime(name: String): String = when (name.substringAfterLast('.', "").lowercase()) {
        "png" -> "image/png"
        "gif" -> "image/gif"
        "webp" -> "image/webp"
        else -> "image/jpeg"
    }

    /** 图片上传前压缩：长边 ≤1568px JPEG（与 AttachmentPickerActivity 同策略）。 */
    private fun compressShareImage(bytes: ByteArray): ByteArray {
        return try {
            val bounds = android.graphics.BitmapFactory.Options().apply { inJustDecodeBounds = true }
            android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return bytes
            var sample = 1
            val maxDim = maxOf(bounds.outWidth, bounds.outHeight)
            while (maxDim / sample > 1568) sample *= 2
            val bmp = android.graphics.BitmapFactory.decodeByteArray(
                bytes, 0, bytes.size,
                android.graphics.BitmapFactory.Options().apply { inSampleSize = sample }
            ) ?: return bytes
            val out = java.io.ByteArrayOutputStream()
            bmp.compress(android.graphics.Bitmap.CompressFormat.JPEG, 82, out)
            val compressed = out.toByteArray()
            if (compressed.isNotEmpty() && compressed.size < bytes.size) compressed else bytes
        } catch (_: Exception) {
            bytes
        } catch (_: OutOfMemoryError) {
            bytes
        }
    }

    private fun decodeShareThumb(bytes: ByteArray): android.graphics.Bitmap? {
        return try {
            val opts = android.graphics.BitmapFactory.Options().apply { inJustDecodeBounds = true }
            android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)
            var sample = 1
            val maxDim = maxOf(opts.outWidth, opts.outHeight)
            while (maxDim / sample > 320) sample *= 2
            android.graphics.BitmapFactory.decodeByteArray(
                bytes, 0, bytes.size,
                android.graphics.BitmapFactory.Options().apply { inSampleSize = sample }
            )
        } catch (_: Exception) {
            null
        } catch (_: OutOfMemoryError) {
            null
        }
    }

    override fun onStart() {
        super.onStart()
        ContextCompat.registerReceiver(
            this,
            statusReceiver,
            IntentFilter(McpServerService.ACTION_STATUS),
            ContextCompat.RECEIVER_NOT_EXPORTED
        )
    }

    override fun onResume() {
        super.onResume()
        queryServiceStatus()
        refreshPermissionStates()
        renderConnectionInfo()
        TsnetService.sync(this)
        maybeAutoCheckForUpdates()
        networkRefreshHandler.removeCallbacks(networkRefreshTick)
        networkRefreshHandler.postDelayed(networkRefreshTick, NETWORK_REFRESH_INTERVAL_MS)
        if (bubbleEnabled && overlayPermissionGranted && isServerRunning) {
            BubbleOverlayService.startIfPermitted(this)
        }
    }

    override fun onPause() {
        networkRefreshHandler.removeCallbacks(networkRefreshTick)
        super.onPause()
    }

    override fun onStop() {
        runCatching { unregisterReceiver(statusReceiver) }
        super.onStop()
    }

    override fun onDestroy() {
        networkRefreshHandler.removeCallbacksAndMessages(null)
        networkCallback?.let { callback ->
            runCatching {
                (getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager)
                    ?.unregisterNetworkCallback(callback)
            }
        }
        networkCallback = null
        super.onDestroy()
    }

    // --- Compose UI ---

    @OptIn(ExperimentalMaterial3Api::class)
    @Composable
    private fun MainScreen() {
        var selectedPage by remember { mutableStateOf(NavPage.Message) }
        val snackbarHostState = remember { SnackbarHostState() }
        val scope = rememberCoroutineScope()

        fun showSnackbar(message: String) {
            scope.launch {
                snackbarHostState.showSnackbar(message, duration = SnackbarDuration.Short)
            }
        }

        val serverScreen: @Composable () -> Unit = {
            DashboardScreen(
                                isRunning = isServerRunning,
                                statusText = serverStatusText.ifBlank { "Stopped" },
                                statusDetail = serverStatusDetail.ifBlank { "Server idle" },
                                hasError = serverHasError,
                                isSecured = isSecured,
                                ipAddress = ipAddress,
                                endpoint = endpoint,
                                localIps = localIps,
                                selectedEndpointIp = endpointIpOverride,
                                onSelectEndpointIp = { ip ->
                                    endpointIpOverride = ip
                                    if (ip == null) {
                                        preferences.edit().remove(PREF_ENDPOINT_IP).apply()
                                    } else {
                                        preferences.edit().putString(PREF_ENDPOINT_IP, ip).apply()
                                    }
                                    renderConnectionInfo()
                                    addRuntimeLog(
                                        if (ip == null) "Endpoint follows the active network"
                                        else "Endpoint pinned to $ip",
                                        LogLevel.INFO
                                    )
                                },
                                port = portText,
                                apiKey = apiKeyText,
                                mcpConfigPreview = mcpConfigText,
                                uptimeMs = uptimeMs,
                                requestCount = requestCount,
                                toolCallCount = toolCallCount,
                                errorCount = errorCount,
                                connectionCount = connectionCount,
                                onToggleServer = { toggleServerWithHaptic() },
                                onPortChange = {
                                    portText = it
                                    saveSettings()
                                    renderConnectionInfo()
                                },
                                onApiKeyChange = {
                                    apiKeyText = it
                                    saveSettings()
                                    renderConnectionInfo()
                                    refreshPermissionStates()
                                },
                                onGenerateKey = {
                                    apiKeyText = ApiKeyGenerator.generate()
                                    saveSettings()
                                    renderConnectionInfo()
                                    refreshPermissionStates()
                                    showSnackbar(getString(R.string.api_key_generated))
                                    addRuntimeLog("API key regenerated", LogLevel.INFO)
                                },
                                onCopyEndpoint = {
                                    copyToClipboard("MCP endpoint", endpoint)
                                    showSnackbar(getString(R.string.endpoint_copied))
                                    addRuntimeLog("Endpoint copied to clipboard", LogLevel.INFO)
                                },
                                onCopyConfig = {
                                    copyToClipboard("MCP config", mcpConfigText)
                                    showSnackbar(getString(R.string.config_copied))
                                    addRuntimeLog("MCP config copied to clipboard", LogLevel.INFO)
                                },
                                onCopyIp = {
                                    copyToClipboard("IP address", ipAddress)
                                    showSnackbar("IP address copied")
                                    addRuntimeLog("IP address copied to clipboard", LogLevel.INFO)
                                }
                            )
        }
        val toolsScreen: @Composable () -> Unit = {
            ToolsScreen(
                                accessibilityEnabled = accessibilityEnabled,
                                notificationAccessEnabled = notificationAccessEnabled,
                                mediaAccessEnabled = mediaAccessEnabled,
                                smsPermissionGranted = smsPermissionGranted,
                                contactsPermissionGranted = contactsPermissionGranted,
                                callPermissionGranted = callPermissionGranted,
                                locationPermissionGranted = locationPermissionGranted,
                                recordAudioPermissionGranted = recordAudioPermissionGranted,
                                cameraPermissionGranted = cameraPermissionGranted
                            )
        }
        val preferencesScreen: @Composable () -> Unit = {
            SettingsScreen(
                                isApiAuthEnabled = apiKeyText.isNotBlank(),
                                isTailscaleEnabled = tailscaleEnabled,
                                isNotificationAccessEnabled = notificationAccessEnabled,
                                isFileStorageEnabled = mediaAccessEnabled,
                                isDeveloperModeEnabled = developerModeEnabled,
                                isKeepAliveEnabled = keepAliveEnabled,
                                keepAliveReady = keepAliveReady,
                                isBubbleEnabled = bubbleEnabled,
                                hasOverlayPermission = overlayPermissionGranted,
                                accessibilityEnabled = accessibilityEnabled,
                                secureSettingsGranted = secureSettingsGranted,
                                safetyFilterMode = safetyFilterMode,
                                onToggleApiAuth = { enabled ->
                                    if (enabled) {
                                        if (apiKeyText.isBlank()) {
                                            apiKeyText = ApiKeyGenerator.generate()
                                            showSnackbar(getString(R.string.api_key_generated))
                                        }
                                        addRuntimeLog("API key auth enabled", LogLevel.INFO)
                                    } else {
                                        apiKeyText = ""
                                        addRuntimeLog("API key auth disabled", LogLevel.INFO)
                                    }
                                    saveSettings()
                                    renderConnectionInfo()
                                    refreshPermissionStates()
                                },
                                onToggleTailscale = { enabled ->
                                    tailscaleEnabled = enabled
                                    preferences.edit().putBoolean(PREF_TAILSCALE_ENABLED, enabled).apply()
                                    addRuntimeLog(if (enabled) "Tailscale integration enabled" else "Tailscale integration disabled", LogLevel.INFO)
                                },
                                onToggleNotificationAccess = {
                                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
                                        ContextCompat.checkSelfPermission(
                                            this@MainActivity,
                                            Manifest.permission.POST_NOTIFICATIONS
                                        ) != PackageManager.PERMISSION_GRANTED
                                    ) {
                                        requestPermissionLauncher.launch(
                                            arrayOf(Manifest.permission.POST_NOTIFICATIONS)
                                        )
                                    }
                                    startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
                                    addRuntimeLog("Opened notification listener settings", LogLevel.INFO)
                                },
                                onToggleFileStorage = { enabled ->
                                    if (enabled) {
                                        requestMediaPermissionIfMissing()
                                        addRuntimeLog("Requested file storage permission", LogLevel.INFO)
                                    } else {
                                        showSnackbar("Disable file access from Android settings")
                                        refreshPermissionStates()
                                    }
                                },
                                onToggleDeveloperMode = { enabled ->
                                    developerModeEnabled = enabled
                                    preferences.edit().putBoolean(PREF_DEVELOPER_MODE, enabled).apply()
                                    addRuntimeLog(if (enabled) "Developer mode enabled" else "Developer mode disabled", LogLevel.INFO)
                                },
                                onToggleKeepAlive = { enabled ->
                                    keepAliveEnabled = enabled
                                    preferences.edit().putBoolean(PREF_KEEPALIVE_ENABLED, enabled).apply()
                                    syncKeepAliveFlag()
                                    if (enabled) {
                                        if (!hasRecordAudioPermission()) {
                                            requestMicPermission(startAfterGrant = false)
                                        } else if (isServerRunning) {
                                            startService(
                                                Intent(this@MainActivity, McpServerService::class.java).apply {
                                                    action = McpServerService.ACTION_START_KEEPALIVE
                                                }
                                            )
                                        }
                                    } else if (isServerRunning) {
                                        startService(
                                            Intent(this@MainActivity, McpServerService::class.java).apply {
                                                action = McpServerService.ACTION_STOP_KEEPALIVE
                                            }
                                        )
                                    }
                                    addRuntimeLog(
                                        if (enabled) "Background keep-alive enabled" else "Background keep-alive disabled",
                                        LogLevel.INFO
                                    )
                                },
                                onAuthorizeKeepAlive = {
                                    requestMicPermission(startAfterGrant = false)
                                },
                                onToggleBubble = { enabled ->
                                    bubbleEnabled = enabled
                                    preferences.edit()
                                        .putBoolean(BubbleOverlayService.KEY_BUBBLE_ENABLED, enabled)
                                        .apply()
                                    if (enabled) {
                                        if (Settings.canDrawOverlays(this@MainActivity)) {
                                            overlayPermissionGranted = true
                                            BubbleOverlayService.start(this@MainActivity)
                                        } else {
                                            runCatching {
                                                startActivity(
                                                    Intent(
                                                        Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                                                        Uri.parse("package:$packageName")
                                                    )
                                                )
                                            }
                                        }
                                    } else {
                                        BubbleOverlayService.stop(this@MainActivity)
                                    }
                                    addRuntimeLog(
                                        if (enabled) "Floating bubble enabled" else "Floating bubble disabled",
                                        LogLevel.INFO
                                    )
                                },
                                onOpenAccessibilitySettings = {
                                    startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                                    addRuntimeLog("Opened accessibility settings", LogLevel.INFO)
                                },
                                onToggleAccessibility = { target ->
                                    if (AccessibilitySetup.setServiceEnabled(this@MainActivity, target)) {
                                        refreshPermissionStates()
                                        addRuntimeLog(
                                            if (target) {
                                                "Accessibility enabled via secure settings"
                                            } else {
                                                "Accessibility disabled via secure settings"
                                            },
                                            LogLevel.INFO
                                        )
                                    } else {
                                        copyToClipboard("PocketMCP ADB unlock command", AccessibilitySetup.ADB_GRANT_COMMAND)
                                        showSnackbar("One-time ADB grant needed — command copied")
                                        addRuntimeLog("Accessibility unlock needs the one-time ADB grant", LogLevel.INFO)
                                    }
                                },
                                onCopyAccessibilityUnlock = {
                                    copyToClipboard("PocketMCP ADB unlock command", AccessibilitySetup.ADB_GRANT_COMMAND)
                                    showSnackbar("Unlock command copied — run it once over ADB")
                                    addRuntimeLog("Copied the accessibility ADB unlock command", LogLevel.INFO)
                                },
                                onCycleSafetyFilter = {
                                    val next = when (safetyFilterMode) {
                                        SAFETY_STRICT -> SAFETY_BALANCED
                                        SAFETY_BALANCED -> SAFETY_OFF
                                        else -> SAFETY_STRICT
                                    }
                                    safetyFilterMode = next
                                    preferences.edit().putString(PREF_SAFETY_FILTER_MODE, next).apply()
                                    addRuntimeLog("Safety filter set to $next", LogLevel.INFO)
                                },
                                onManageKeys = {
                                    val key = if (apiKeyText.isNotBlank()) apiKeyText else {
                                        apiKeyText = ApiKeyGenerator.generate()
                                        saveSettings()
                                        renderConnectionInfo()
                                        refreshPermissionStates()
                                        apiKeyText
                                    }
                                    copyToClipboard("PocketMCP API key", key)
                                    showSnackbar("API key copied")
                                    addRuntimeLog("API key copied from settings", LogLevel.INFO)
                                },
                                onOpenSetupGuide = { openSetupGuide() },
                                updateStatus = updateStatus,
                                updateAvailable = updateAvailable,
                                updateSourceUrl = updateSourceUrl,
                                onUpdateSourceUrlChange = { url ->
                                    updateSourceUrl = url
                                    preferences.edit().putString(UpdateChecker.PREF_UPDATE_URL, url).apply()
                                },
                                onCheckForUpdates = { checkForUpdates(manual = true) },
                                onInstallUpdate = {
                                    val manifest = updateManifest
                                    when {
                                        manifest == null -> updateStatus = "Nothing to install"
                                        !packageManager.canRequestPackageInstalls() -> {
                                            updateStatus = "Allow installs, then tap Install again"
                                            runCatching {
                                                startActivity(
                                                    Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES)
                                                        .setData(Uri.parse("package:$packageName"))
                                                )
                                            }
                                            addRuntimeLog("Opened 'Install unknown apps' settings for PocketMCP", LogLevel.INFO)
                                        }
                                        else -> downloadAndInstallUpdate(manifest)
                                    }
                                }
                            )
        }
        val diagnosticsScreen: @Composable () -> Unit = {
            LogsScreen(
                logEvents = logEvents,
                onClearLogs = { logEvents.clear() },
                onViewAllNotifications = {
                    showSnackbar("Notification history view coming next")
                    addRuntimeLog("Notification history requested", LogLevel.INFO)
                }
            )
        }

        Scaffold(
            snackbarHost = { SnackbarHost(snackbarHostState) },
            bottomBar = {
                AppTabBar(
                    selectedPage = selectedPage,
                    onPageSelected = { selectedPage = it }
                )
            },
            containerColor = MaterialTheme.colorScheme.background
        ) { paddingValues ->
            Box(modifier = Modifier.padding(paddingValues).fillMaxSize()) {
                // World 页内含 WebView：不放进 AnimatedContent 的缩放/淡入动画层，
                // 避免部分机型（EMUI WebView）在 Compose 变换层里只画背景不画网页内容。
                if (selectedPage == NavPage.World) {
                    WorldScreen()
                } else {
                    AnimatedContent(
                        targetState = selectedPage,
                        transitionSpec = {
                            (fadeIn(tween(240, easing = FastOutSlowInEasing)) +
                                    scaleIn(initialScale = 0.985f, animationSpec = tween(300, easing = FastOutSlowInEasing))) togetherWith
                                    fadeOut(tween(160))
                        },
                        label = "pageTransition"
                    ) { page ->
                        when (page) {
                            NavPage.Message -> MessageSessionsScreen()
                            NavPage.Knowledge -> Column(modifier = Modifier.fillMaxSize()) {
                                PageTitle("Knowledge")
                                Box(modifier = Modifier.weight(1f).fillMaxWidth()) { KnowledgeScreen() }
                            }
                            NavPage.World -> WorldScreen()
                            NavPage.Agent -> AgentScreen()
                            NavPage.Settings -> SettingsHubScreen(
                                serverContent = serverScreen,
                                toolsContent = toolsScreen,
                                preferencesContent = preferencesScreen,
                                diagnosticsContent = diagnosticsScreen
                            )
                        }
                    }
                }
            }
        }

        if (showSetupChoice) {
            SetupChoiceDialog(
                onUseAdb = {
                    showSetupChoice = false
                    showAdbInstructions = true
                },
                onManual = { openSetupGuide() },
                onLater = { showSetupChoice = false }
            )
        }

        if (showAdbInstructions) {
            AdbInstructionsDialog(
                command = getString(R.string.setup_adb_command),
                onContinue = { openSetupGuide() },
                onBack = {
                    showAdbInstructions = false
                    showSetupChoice = true
                }
            )
        }

        if (showSetupGuide) {
            SetupGuideDialog(
                steps = buildSetupSteps(),
                startIndex = setupGuideStartIndex,
                onClose = { showSetupGuide = false },
                onFinished = { finishSetupGuide() }
            )
        }
    }

    @Composable
    private fun PageTitle(title: String) {
        Text(
            text = title,
            style = MaterialTheme.typography.headlineMedium,
            fontWeight = FontWeight.Bold,
            modifier = Modifier
                .fillMaxWidth()
                .padding(start = 16.dp, end = 64.dp, top = 12.dp, bottom = 4.dp)
        )
    }

    // --- Business Logic ---

    private fun toggleServerWithHaptic() {
        window.decorView.performHapticFeedback(HapticFeedbackConstants.CONTEXT_CLICK)
        if (isServerRunning) {
            stopServer()
        } else {
            startServer()
        }
    }

    private fun startServer() {
        val port = portText.toIntOrNull()?.takeIf { it in 1..65535 }
        if (port == null) {
            addRuntimeLog("Invalid port: $portText", LogLevel.ERROR)
            return
        }

        saveSettings()

        // On Honor, PGManager freezes the server seconds after the screen turns
        // off unless an active microphone capture is running. Ask for the mic
        // permission before starting the service.
        if (keepAliveEnabled && !hasRecordAudioPermission()) {
            requestMicPermission(startAfterGrant = true)
            return
        }

        launchServerProcess()
    }

    private fun launchServerProcess() {
        val port = portText.toIntOrNull()?.takeIf { it in 1..65535 }
        if (port == null) {
            addRuntimeLog("Invalid port: $portText", LogLevel.ERROR)
            return
        }

        syncKeepAliveFlag()

        val apiKey = apiKeyText.trim()
        if (apiKey.isBlank()) {
            addRuntimeLog("Security warning: no API key set", LogLevel.ERROR)
        }

        val startIntent = Intent(this, McpServerService::class.java).apply {
            action = McpServerService.ACTION_START
            putExtra(McpServerService.EXTRA_PORT, port)
            if (apiKey.isNotBlank()) {
                putExtra(McpServerService.EXTRA_API_KEY, apiKey)
            }
        }
        ContextCompat.startForegroundService(this, startIntent)
        BubbleOverlayService.startIfPermitted(this)

        isServerRunning = true
        serverStatusText = getString(R.string.server_status_starting)
        serverStatusDetail = "Initializing server..."
        serverHasError = false
        isSecured = apiKey.isNotBlank()
        addRuntimeLog("Server start requested on port $port", LogLevel.INFO)
    }

    private fun stopServer() {
        val stopIntent = Intent(this, McpServerService::class.java).apply {
            action = McpServerService.ACTION_STOP
        }
        startService(stopIntent)
        BubbleOverlayService.stop(this)

        isServerRunning = false
        serverStatusText = getString(R.string.server_status_stopping)
        serverStatusDetail = "Shutting down..."
        serverHasError = false
        uptimeMs = 0L
        connectionCount = 0
        addRuntimeLog("Server stop requested", LogLevel.INFO)
    }

    private fun queryServiceStatus() {
        val queryIntent = Intent(this, McpServerService::class.java).apply {
            action = McpServerService.ACTION_QUERY_STATUS
        }
        startService(queryIntent)
    }

    private fun hasRecordAudioPermission(): Boolean =
        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED

    private fun requestMicPermission(startAfterGrant: Boolean) {
        pendingStartAfterGrant = startAfterGrant
        micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
    }

    // --- First-run setup guide ---

    private fun openSetupGuide() {
        val steps = buildSetupSteps()
        setupGuideStartIndex = steps.indexOfFirst { !it.done }.let {
            if (it >= 0) it else steps.lastIndex
        }
        showSetupChoice = false
        showAdbInstructions = false
        showSetupGuide = true
    }

    private fun finishSetupGuide() {
        preferences.edit().putBoolean(PREF_SETUP_COMPLETED, true).apply()
        showSetupGuide = false
        showAdbInstructions = false
        showSetupChoice = false
    }

    private fun buildSetupSteps(): List<SetupStep> {
        val honor = Build.MANUFACTURER.equals("HONOR", true) ||
            Build.MANUFACTURER.equals("HUAWEI", true)

        return listOf(
            SetupStep(
                key = "overlay",
                title = getString(R.string.setup_step_overlay_title),
                description = getString(R.string.setup_step_overlay_desc),
                done = overlayPermissionGranted,
                actionLabel = getString(R.string.setup_step_overlay_action),
                onAction = { openOverlaySettings() }
            ),
            SetupStep(
                key = "accessibility",
                title = getString(R.string.setup_step_accessibility_title),
                description = getString(R.string.setup_step_accessibility_desc),
                done = accessibilityEnabled,
                actionLabel = if (secureSettingsGranted) {
                    getString(R.string.setup_step_accessibility_action_fast)
                } else {
                    getString(R.string.setup_step_accessibility_action)
                },
                onAction = {
                    if (secureSettingsGranted &&
                        AccessibilitySetup.setServiceEnabled(this, true)
                    ) {
                        refreshPermissionStates()
                    } else {
                        runCatching {
                            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                        }
                    }
                }
            ),
            SetupStep(
                key = "notification_access",
                title = getString(R.string.setup_step_notification_title),
                description = getString(R.string.setup_step_notification_desc),
                done = notificationAccessEnabled,
                actionLabel = getString(R.string.setup_step_notification_action),
                onAction = { openNotificationAccessSettings() }
            ),
            SetupStep(
                key = "microphone",
                title = getString(R.string.setup_step_mic_title),
                description = getString(R.string.setup_step_mic_desc),
                done = recordAudioPermissionGranted,
                actionLabel = getString(R.string.setup_step_mic_action),
                onAction = { requestMicPermission(startAfterGrant = false) }
            ),
            SetupStep(
                key = "notifications",
                title = getString(R.string.setup_step_notification_perm_title),
                description = getString(R.string.setup_step_notification_perm_desc),
                done = notificationPermissionGranted,
                actionLabel = getString(R.string.setup_step_notification_perm_action),
                onAction = { requestNotificationPermission() }
            ),
            SetupStep(
                key = "battery_opt",
                title = getString(R.string.setup_step_battery_title),
                description = getString(R.string.setup_step_battery_desc),
                done = batteryWhitelisted,
                actionLabel = getString(R.string.setup_step_battery_action),
                onAction = { requestIgnoreBatteryOptimization() }
            ),
            SetupStep(
                key = "honor_startup",
                title = getString(R.string.setup_step_honor_title),
                description = if (honor) {
                    getString(R.string.setup_step_honor_desc)
                } else {
                    getString(R.string.setup_step_honor_skip)
                },
                done = !honor || honorStartupConfirmed,
                actionLabel = getString(R.string.setup_step_honor_action),
                manual = honor,
                onAction = { openHonorStartupManager() },
                onManualConfirm = if (honor) {
                    {
                        honorStartupConfirmed = true
                        preferences.edit()
                            .putBoolean(PREF_HONOR_STARTUP_CONFIRMED, true)
                            .apply()
                    }
                } else {
                    null
                }
            ),
            SetupStep(
                key = "keepalive",
                title = getString(R.string.setup_step_keepalive_title),
                description = getString(R.string.setup_step_keepalive_desc),
                done = keepAliveEnabled && keepAliveReady,
                actionLabel = getString(R.string.setup_step_keepalive_action),
                onAction = { enableKeepAliveFromGuide() }
            ),
            SetupStep(
                key = "bubble",
                title = getString(R.string.setup_step_bubble_title),
                description = getString(R.string.setup_step_bubble_desc),
                done = bubbleEnabled && overlayPermissionGranted,
                actionLabel = getString(R.string.setup_step_bubble_action),
                onAction = { enableBubbleFromGuide() }
            ),
            SetupStep(
                key = "server",
                title = getString(R.string.setup_step_server_title),
                description = getString(R.string.setup_step_server_desc),
                done = isServerRunning,
                actionLabel = getString(R.string.setup_step_server_action),
                onAction = { startServer() }
            )
        )
    }

    private fun openOverlaySettings() {
        runCatching {
            startActivity(
                Intent(
                    Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    Uri.parse("package:$packageName")
                )
            )
        }
    }

    private fun openNotificationAccessSettings() {
        runCatching {
            startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
        }
    }

    private fun requestNotificationPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            requestPermissionLauncher.launch(
                arrayOf(Manifest.permission.POST_NOTIFICATIONS)
            )
        }
    }

    private fun openHonorStartupManager() {
        val candidates = listOf(
            Intent().setClassName(
                "com.hihonor.systemmanager",
                "com.hihonor.systemmanager.startupmgr.ui.StartupNormalAppListActivity"
            ),
            Intent().setClassName(
                "com.huawei.systemmanager",
                "com.huawei.systemmanager.startupmgr.ui.StartupNormalAppListActivity"
            ),
            Intent().setClassName(
                "com.huawei.systemmanager",
                "com.huawei.systemmanager.appcontrol.activity.StartupAppControlActivity"
            ),
            Intent().setClassName(
                "com.huawei.systemmanager",
                "com.huawei.systemmanager.optimize.process.ProtectActivity"
            ),
            Intent(
                Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                Uri.parse("package:$packageName")
            )
        )
        for (intent in candidates) {
            if (runCatching { startActivity(intent) }.isSuccess) return
        }
    }

    /** 弹系统「忽略电池优化」授权窗口（一键允许）；系统不支持时退回电池优化列表页。 */
    private fun requestIgnoreBatteryOptimization() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && batteryWhitelisted) {
            addRuntimeLog("Battery optimization already ignored", LogLevel.INFO)
            return
        }
        val ok = runCatching {
            startActivity(
                Intent(
                    Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    Uri.parse("package:$packageName")
                )
            )
        }.isSuccess
        if (!ok) {
            runCatching {
                startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
            }
        }
    }

    private fun enableKeepAliveFromGuide() {
        keepAliveEnabled = true
        preferences.edit().putBoolean(PREF_KEEPALIVE_ENABLED, true).apply()
        syncKeepAliveFlag()
        if (!hasRecordAudioPermission()) {
            requestMicPermission(startAfterGrant = false)
        } else if (isServerRunning) {
            startService(
                Intent(this, McpServerService::class.java).apply {
                    action = McpServerService.ACTION_START_KEEPALIVE
                }
            )
        }
    }

    private fun enableBubbleFromGuide() {
        bubbleEnabled = true
        preferences.edit()
            .putBoolean(BubbleOverlayService.KEY_BUBBLE_ENABLED, true)
            .apply()
        if (Settings.canDrawOverlays(this)) {
            overlayPermissionGranted = true
            BubbleOverlayService.start(this)
        } else {
            openOverlaySettings()
        }
    }

    private fun syncKeepAliveFlag() {
        getSharedPreferences(McpServerService.STATE_PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putBoolean(McpServerService.KEY_KEEPALIVE_ENABLED, keepAliveEnabled)
            .apply()
    }

    private fun renderConnectionInfo() {
        val port = portText.toIntOrNull() ?: 8080
        val ips = resolveLocalIps()
        localIps = ips
        val addresses = ips.map { it.address }

        // A pinned address is only usable while the phone still holds it. When the
        // hotspot restarts and hands out a new lease, drop the pin and go back to
        // following whichever network the system is actually on.
        val pinned = endpointIpOverride?.takeIf { it in addresses }
        if (endpointIpOverride != null && pinned == null) {
            endpointIpOverride = null
            preferences.edit().remove(PREF_ENDPOINT_IP).apply()
            addRuntimeLog("Pinned endpoint IP is gone; following the active network", LogLevel.INFO)
        }

        val chosen = pinned ?: activeNetworkIp() ?: addresses.firstOrNull()
        ipAddress = addresses.joinToString(", ").ifBlank { getString(R.string.ip_unknown) }
        endpoint = if (chosen != null) "http://$chosen:$port/mcp" else getString(R.string.ip_unknown)
        mcpConfigText = McpConfigBuilder.build(endpoint, apiKeyText)
        isSecured = apiKeyText.isNotBlank()
    }

    /** Every non-loopback IPv4 on an up interface, tagged with its interface name. */
    private fun resolveLocalIps(): List<LocalIp> {
        return try {
            val interfaces = NetworkInterface.getNetworkInterfaces() ?: return emptyList()
            val result = mutableListOf<LocalIp>()
            for (iface in interfaces) {
                if (!iface.isUp || iface.isLoopback) continue
                for (address in iface.inetAddresses) {
                    if (address is Inet4Address && !address.isLoopbackAddress) {
                        address.hostAddress?.let { result.add(LocalIp(it, iface.name)) }
                    }
                }
            }
            result
        } catch (_: Exception) {
            emptyList()
        }
    }

    /** IPv4 of the network the system is currently routing through (default network). */
    private fun activeNetworkIp(): String? {
        return try {
            val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
            val network = cm?.activeNetwork ?: return null
            val props: LinkProperties = cm.getLinkProperties(network) ?: return null
            props.linkAddresses
                .map { it.address }
                .firstOrNull { it is Inet4Address && !it.isLoopbackAddress }
                ?.hostAddress
        } catch (_: Exception) {
            null
        }
    }

    private fun registerNetworkMonitoring() {
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = runOnUiThread { NijiBridge.resetRouting(); renderConnectionInfo() }
            override fun onLost(network: Network) = runOnUiThread { NijiBridge.resetRouting(); renderConnectionInfo() }
            override fun onLinkPropertiesChanged(network: Network, linkProperties: LinkProperties) =
                runOnUiThread { renderConnectionInfo() }
        }
        try {
            cm.registerDefaultNetworkCallback(callback)
            networkCallback = callback
        } catch (_: Exception) {
            // Already registered or CM unavailable; the periodic tick still covers us.
        }
    }

    private fun restoreSavedSettings() {
        val savedPort = preferences.getInt(PREF_PORT, 8080)
        portText = savedPort.toString()
        endpointIpOverride = preferences.getString(PREF_ENDPOINT_IP, null)

        updateSourceUrl = preferences.getString(UpdateChecker.PREF_UPDATE_URL, null)
            ?: UpdateChecker.DEFAULT_SOURCE_URL

        val encryptedKey = SecurePrefs.getApiKey(this)
        val legacyKey = preferences.getString(PREF_API_KEY, null)?.takeIf { it.isNotBlank() }
        apiKeyText = when {
            !encryptedKey.isNullOrBlank() -> encryptedKey
            legacyKey != null -> {
                preferences.edit().remove(PREF_API_KEY).apply()
                SecurePrefs.setApiKey(this, legacyKey)
                addRuntimeLog("Migrated API key to encrypted storage", LogLevel.INFO)
                legacyKey
            }
            else -> ApiKeyGenerator.generate().also { SecurePrefs.setApiKey(this, it) }
        }
    }

    private fun restoreUiPreferences() {
        tailscaleEnabled = preferences.getBoolean(PREF_TAILSCALE_ENABLED, false)
        developerModeEnabled = preferences.getBoolean(PREF_DEVELOPER_MODE, false)
        keepAliveEnabled = preferences.getBoolean(PREF_KEEPALIVE_ENABLED, true)
        bubbleEnabled = preferences.getBoolean(BubbleOverlayService.KEY_BUBBLE_ENABLED, false)
        safetyFilterMode = preferences.getString(PREF_SAFETY_FILTER_MODE, SAFETY_STRICT) ?: SAFETY_STRICT
    }

    private fun refreshPermissionStates() {
        keepAliveReady = hasRecordAudioPermission()
        overlayPermissionGranted = Settings.canDrawOverlays(this)
        accessibilityEnabled = isAccessibilityServiceEnabled()
        secureSettingsGranted = AccessibilitySetup.hasSecureSettingsAccess(this)
        notificationAccessEnabled = isNotificationListenerEnabled()
        mediaAccessEnabled = hasMediaPermission()
        smsPermissionGranted = ContextCompat.checkSelfPermission(this, Manifest.permission.SEND_SMS) == PackageManager.PERMISSION_GRANTED
        contactsPermissionGranted = ContextCompat.checkSelfPermission(this, Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED
        callPermissionGranted = ContextCompat.checkSelfPermission(this, Manifest.permission.CALL_PHONE) == PackageManager.PERMISSION_GRANTED
        locationPermissionGranted = ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
        recordAudioPermissionGranted = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        cameraPermissionGranted = ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED
        batteryWhitelisted = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            (getSystemService(Context.POWER_SERVICE) as? PowerManager)
                ?.isIgnoringBatteryOptimizations(packageName) == true
        } else {
            true
        }
        notificationPermissionGranted = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED
        } else {
            true
        }
    }

    private fun saveSettings() {
        val port = portText.toIntOrNull() ?: 8080
        preferences.edit().putInt(PREF_PORT, port).apply()
        if (apiKeyText.isBlank()) {
            SecurePrefs.clearApiKey(this)
        } else {
            SecurePrefs.setApiKey(this, apiKeyText)
        }
    }

    private fun requestMediaPermissionIfMissing() {
        val permission = mediaPermissionForVersion()
        if (ContextCompat.checkSelfPermission(this, permission) == PackageManager.PERMISSION_GRANTED) {
            refreshPermissionStates()
            return
        }
        requestPermissionLauncher.launch(arrayOf(permission))
    }

    private fun mediaPermissionForVersion(): String {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            Manifest.permission.READ_MEDIA_AUDIO
        } else {
            Manifest.permission.READ_EXTERNAL_STORAGE
        }
    }

    private fun hasMediaPermission(): Boolean {
        return ContextCompat.checkSelfPermission(
            this,
            mediaPermissionForVersion()
        ) == PackageManager.PERMISSION_GRANTED
    }

    private fun isAccessibilityServiceEnabled(): Boolean {
        val expectedComponent = "${packageName}/${PhoneAccessibilityService::class.java.name}"
        val raw = Settings.Secure.getString(
            contentResolver,
            Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES
        ) ?: return false
        return raw.split(':').any { it.equals(expectedComponent, ignoreCase = true) }
    }

    private fun isNotificationListenerEnabled(): Boolean {
        val expectedComponent = "${packageName}/${NotificationListenerService::class.java.name}"
        val raw = Settings.Secure.getString(
            contentResolver,
            "enabled_notification_listeners"
        ) ?: return false
        return raw.split(':').any { it.equals(expectedComponent, ignoreCase = true) }
    }

    private fun addRuntimeLog(message: String, level: LogLevel = LogLevel.INFO) {
        val timestamp = LocalTime.now().format(DateTimeFormatter.ofPattern("HH:mm:ss"))
        if (logEvents.size >= 100) {
            logEvents.removeAt(0)
        }
        logEvents.add(LogEvent(timestamp, message, level))
    }

    private fun copyToClipboard(label: String, text: String) {
        val clipboard = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        clipboard.setPrimaryClip(ClipData.newPlainText(label, text))
    }

    /**
     * Local base URL of the embedded tsnet update proxy (127.0.0.1:18795 -> PC :8795)
     * when tsnet is enabled and its node is running; null otherwise.
     */
    private fun tsnetUpdateProxyBase(): String? {
        if (!TsnetService.isEnabled(this)) return null
        val status = TsnetService.readStatus(this) ?: return null
        if (status.optString("state") != "running") return null
        val local = status.optString("update_local").takeIf { it.isNotBlank() } ?: TsnetService.UPDATE_LOCAL
        return "http://$local"
    }

    /** 手动/自动共用的更新检查；自动路径在发现新版时直接下载并拉起系统安装器。 */
    private fun checkForUpdates(manual: Boolean) {
        val rawSource = updateSourceUrl.trim()
        if (rawSource.isBlank()) {
            if (manual) updateStatus = "Set an update source URL below first"
            return
        }
        val source = UpdateChecker.resolveThroughTsnet(rawSource, tsnetUpdateProxyBase())
        if (source != rawSource) {
            android.util.Log.i("NijiUpdater", "update source via tsnet proxy: $rawSource -> $source")
        }
        if (manual) {
            updateStatus = "Checking…"
            updateAvailable = false
            updateManifest = null
        }
        updateScope.launch {
            UpdateChecker.fetch(source)
                .onSuccess { manifest ->
                    android.util.Log.i(
                        "NijiUpdater",
                        "check manual=$manual manifest=${manifest.versionCode} current=${BuildConfig.VERSION_CODE}"
                    )
                    if (UpdateChecker.isNewer(manifest, BuildConfig.VERSION_CODE)) {
                        updateManifest = manifest
                        updateAvailable = true
                        updateStatus = "Update available: v${manifest.versionName}"
                        addRuntimeLog("Update available: ${manifest.versionName}", LogLevel.INFO)
                        if (!manual) maybeAutoInstallUpdate(manifest)
                    } else {
                        updateManifest = null
                        updateAvailable = false
                        updateStatus = "Up to date — v${BuildConfig.VERSION_NAME}"
                        if (manual) addRuntimeLog("Update check: already up to date", LogLevel.INFO)
                    }
                }
                .onFailure { error ->
                    updateStatus = "Check failed: ${error.message ?: "unreachable"}"
                    if (manual) addRuntimeLog("Update check failed: ${error.message}", LogLevel.ERROR)
                }
        }
    }

    /** 前台每次 resume 自动检查更新（10s 防抖）；发现新版后自动下载并打开系统安装器。 */
    private fun maybeAutoCheckForUpdates() {
        val now = System.currentTimeMillis()
        if (now - lastAutoUpdateCheckMs < AUTO_UPDATE_CHECK_DEBOUNCE_MS) return
        if (updateSourceUrl.isBlank() || isUpdateInstalling) return
        lastAutoUpdateCheckMs = now
        checkForUpdates(manual = false)
    }

    /**
     * 自动更新：每个 versionCode 只自动拉一次系统安装器（用户仍需在安装器点 INSTALL，
     * Android 不允许普通 App 静默安装）；用户取消后设置页仍保留手动 Install Update。
     */
    private fun maybeAutoInstallUpdate(manifest: UpdateManifest) {
        if (isUpdateInstalling) return
        val promptedCode = preferences.getInt(PREF_UPDATE_AUTO_PROMPTED_CODE, 0)
        if (!UpdateChecker.shouldAutoPrompt(manifest, BuildConfig.VERSION_CODE, promptedCode)) {
            android.util.Log.i("NijiUpdater", "auto skip prompted=$promptedCode manifest=${manifest.versionCode}")
            return
        }
        // 息屏/锁屏时系统会拦截或立刻结束安装器转场；不消耗该版本的自动提示名额，亮屏 resume 再试
        val powerManager = getSystemService(Context.POWER_SERVICE) as? PowerManager
        if (powerManager != null && !powerManager.isInteractive) {
            android.util.Log.i("NijiUpdater", "auto defer: screen not interactive")
            return
        }
        // 锁屏界面下系统会拦截/立即结束安装器转场；等解锁回到 App 再试（不消耗自动提示名额）
        val keyguardManager = getSystemService(Context.KEYGUARD_SERVICE) as? android.app.KeyguardManager
        if (keyguardManager != null && keyguardManager.isKeyguardLocked) {
            android.util.Log.i("NijiUpdater", "auto defer: keyguard locked")
            return
        }
        if (!packageManager.canRequestPackageInstalls()) {
            updateStatus = "Update available: v${manifest.versionName} (allow installs in Settings)"
            android.util.Log.i("NijiUpdater", "auto skip: cannot request package installs")
            return
        }
        android.util.Log.i("NijiUpdater", "auto install start manifest=${manifest.versionCode}")
        addRuntimeLog("Auto-update: downloading ${manifest.versionName}", LogLevel.INFO)
        downloadAndInstallUpdate(manifest)
    }

    private fun downloadAndInstallUpdate(manifest: UpdateManifest) {
        if (isUpdateInstalling) return
        isUpdateInstalling = true
        preferences.edit().putInt(PREF_UPDATE_AUTO_PROMPTED_CODE, manifest.versionCode).apply()
        updateStatus = "Downloading update…"
        updateScope.launch {
            val target = File(cacheDir, "updates/pocketmcp-update.apk")
            val apkUrl = UpdateChecker.resolveThroughTsnet(manifest.apkUrl, tsnetUpdateProxyBase())
            android.util.Log.i("NijiUpdater", "download start url=$apkUrl (manifest=${manifest.apkUrl})")
            UpdateChecker.download(apkUrl, target)
                .onSuccess { file ->
                    isUpdateInstalling = false
                    updateStatus = "Opening installer…"
                    android.util.Log.i("NijiUpdater", "download ok bytes=${file.length()} launching installer")
                    runCatching {
                        val apkUri = FileProvider.getUriForFile(
                            this@MainActivity,
                            "com.pocketmcp.fileprovider",
                            file
                        )
                        val intent = Intent(Intent.ACTION_VIEW)
                            .setDataAndType(apkUri, "application/vnd.android.package-archive")
                            .addFlags(
                                Intent.FLAG_GRANT_READ_URI_PERMISSION or
                                    Intent.FLAG_ACTIVITY_NEW_TASK
                            )
                        val resolved = intent.resolveActivity(packageManager)
                        android.util.Log.i(
                            "NijiUpdater",
                            "startActivity uri=$apkUri resolved=${resolved?.flattenToShortString()}"
                        )
                        startActivity(intent)
                        android.util.Log.i("NijiUpdater", "startActivity returned")
                    }.onFailure { error ->
                        android.util.Log.e("NijiUpdater", "installer launch failed", error)
                        updateStatus = "Install failed: ${error.message}"
                    }
                }
                .onFailure { error ->
                    isUpdateInstalling = false
                    android.util.Log.e("NijiUpdater", "download failed: ${error.message}", error)
                    // 下载失败不占掉该版本的自动提示名额，下次 resume 可重试
                    preferences.edit().remove(PREF_UPDATE_AUTO_PROMPTED_CODE).apply()
                    updateStatus = "Download failed: ${error.message}"
                    addRuntimeLog("Update download failed: ${error.message}", LogLevel.ERROR)
                }
        }
    }

    private fun resolveStatusText(running: Boolean, statusText: String?): String {
        val normalized = statusText?.trim()?.lowercase()
        return when (normalized) {
            null, "", "status" -> if (running) getString(R.string.server_status_running) else getString(R.string.server_status_stopped)
            "running" -> getString(R.string.server_status_running)
            "stopped", "stop", "stopping", "stopped by user" -> getString(R.string.server_status_stopped)
            "starting" -> getString(R.string.server_status_starting)
            "failed", "error" -> getString(R.string.server_status_failed)
            else -> statusText
        }
    }

    private companion object {
        private const val NETWORK_REFRESH_INTERVAL_MS = 5_000L
        private const val PREFS_NAME = "pocket_mcp_prefs"
        private const val PREF_PORT = "pref_port"
        private const val PREF_API_KEY = "pref_api_key"
        private const val PREF_ENDPOINT_IP = "pref_endpoint_ip"
        private const val PREF_TAILSCALE_ENABLED = "pref_tailscale_enabled"
        private const val PREF_DEVELOPER_MODE = "pref_developer_mode"
        private const val PREF_KEEPALIVE_ENABLED = "pref_keepalive_enabled"
        private const val PREF_SAFETY_FILTER_MODE = "pref_safety_filter_mode"
        private const val PREF_SETUP_COMPLETED = "pref_setup_completed"
        private const val PREF_HONOR_STARTUP_CONFIRMED = "pref_honor_startup_confirmed"
        private const val PREF_UPDATE_AUTO_PROMPTED_CODE = "pref_update_auto_prompted_code"
        private const val AUTO_UPDATE_CHECK_DEBOUNCE_MS = 10_000L

        private const val SAFETY_STRICT = "Strict"
        private const val SAFETY_BALANCED = "Balanced"
        private const val SAFETY_OFF = "Off"
    }
}
