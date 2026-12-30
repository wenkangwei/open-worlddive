package com.pocketmcp.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.IBinder
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.File

/**
 * Foreground service running the embedded tsnet helper (jniLibs/libtsnet.so).
 *
 * The helper is a userspace Tailscale/Headscale node: it proxies
 * 127.0.0.1:18791 -> PC bridge (tailnet) and exposes the phone's PocketMCP
 * :8080 on the node's tailnet IP. No Android VpnService / separate VPN app.
 */
class TsnetService : Service() {

    companion object {
        const val PREFS = "pocket_mcp_prefs"
        const val PREF_ENABLED = "pref_tsnet_enabled"
        const val PREF_AUTH_KEY = "pref_tsnet_auth_key"
        const val PREF_CONTROL_URL = "pref_tsnet_control_url"
        const val PREF_PC_ADDR = "pref_tsnet_pc_addr"
        const val PREF_HOSTNAME = "pref_tsnet_hostname"

        const val ACTION_START = "com.pocketmcp.tsnet.START"
        const val ACTION_STOP = "com.pocketmcp.tsnet.STOP"
        const val DEFAULT_PC_ADDR = "100.64.0.3:8791"
        const val BRIDGE_LOCAL = "127.0.0.1:18791"
        const val UPDATE_LOCAL = "127.0.0.1:18795"

        private const val CHANNEL_ID = "niji_tsnet_service"
        private const val NOTIFICATION_ID = 4301

        private fun prefs(context: Context) =
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

        fun isEnabled(context: Context): Boolean =
            prefs(context).getBoolean(PREF_ENABLED, false)

        fun start(context: Context) {
            ContextCompat.startForegroundService(
                context,
                Intent(context, TsnetService::class.java).apply { action = ACTION_START }
            )
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, TsnetService::class.java).apply { action = ACTION_STOP })
        }

        fun sync(context: Context) {
            if (isEnabled(context)) start(context) else stop(context)
        }

        fun statusFile(context: Context): File = File(context.filesDir, "tsnet-status.json")

        fun readStatus(context: Context): JSONObject? = runCatching {
            val f = statusFile(context)
            if (!f.exists()) null else JSONObject(f.readText(Charsets.UTF_8))
        }.getOrNull()
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var monitorJob: Job? = null
    private var process: Process? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "Niji Tailnet", NotificationManager.IMPORTANCE_LOW)
        )
        val notification: Notification = Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("Niji Phone")
            .setContentText("Tailnet (tsnet) 网关运行中")
            .setSmallIcon(android.R.drawable.ic_menu_compass)
            .setOngoing(true)
            .build()
        startForeground(NOTIFICATION_ID, notification)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        ensureMonitor()
        return START_STICKY
    }

    override fun onDestroy() {
        monitorJob?.cancel()
        monitorJob = null
        runCatching { process?.destroy() }
        process = null
        scope.cancel()
        super.onDestroy()
    }

    private fun ensureMonitor() {
        if (monitorJob?.isActive == true) {
            // 配置可能刚改过：若进程在跑先重启一次以应用新的 auth key/地址
            return
        }
        monitorJob = scope.launch {
            while (isActive) {
                if (!isEnabled(this@TsnetService)) {
                    stopHelper()
                    stopSelf()
                    break
                }
                val p = process
                if (p == null || !p.isAlive) {
                    val startedAt = System.currentTimeMillis()
                    startHelper()
                    if (process == null) {
                        delay(10_000)
                        continue
                    }
                    // 快速退出（错误）时退避，避免热循环
                    val cur = process
                    if (cur != null && !cur.isAlive && System.currentTimeMillis() - startedAt < 3_000) {
                        delay(5_000)
                    }
                }
                delay(3_000)
            }
        }
    }

    private fun startHelper(): Boolean {
        val bin = File(applicationInfo.nativeLibraryDir, "libtsnet.so")
        if (!bin.exists()) {
            writeLocalError("libtsnet.so 不存在: ${bin.absolutePath}")
            return false
        }
        runCatching { bin.setExecutable(true) }
        val p = prefs(this)
        val stateDir = File(filesDir, "tsnet-state").apply { mkdirs() }
        statusFile(this).delete()
        val logFile = File(filesDir, "tsnet.log")
        val hostname = p.getString(PREF_HOSTNAME, "niji-phone")?.trim().orEmpty().ifBlank { "niji-phone" }
        val pcAddr = p.getString(PREF_PC_ADDR, DEFAULT_PC_ADDR)?.trim().orEmpty().ifBlank { DEFAULT_PC_ADDR }
        val controlUrl = p.getString(PREF_CONTROL_URL, "")?.trim().orEmpty()
        val authKey = p.getString(PREF_AUTH_KEY, "")?.trim().orEmpty()
        val cmd = mutableListOf(
            bin.absolutePath,
            "--state-dir", stateDir.absolutePath,
            "--hostname", hostname,
            "--pc-addr", pcAddr,
            "--bridge-local", BRIDGE_LOCAL,
            "--update-local", UPDATE_LOCAL,
            "--mcp-tailnet-port", "8080",
            "--mcp-local", "127.0.0.1:8080",
            "--status-file", statusFile(this).absolutePath,
        )
        if (controlUrl.isNotBlank()) cmd.addAll(listOf("--control-url", controlUrl))
        return try {
            val pb = ProcessBuilder(cmd)
                .redirectErrorStream(true)
                .redirectOutput(ProcessBuilder.Redirect.appendTo(logFile))
            if (authKey.isNotBlank()) pb.environment()["TS_AUTHKEY"] = authKey
            else pb.environment().remove("TS_AUTHKEY")
            process = pb.start()
            true
        } catch (e: Exception) {
            writeLocalError("启动 tsnet helper 失败: ${e.message}")
            false
        }
    }

    private fun stopHelper() {
        val p = process
        process = null
        runCatching { p?.destroy() }
        val f = statusFile(this)
        runCatching {
            if (!f.exists() || JSONObject(f.readText()).optString("state") == "running") {
                f.writeText("{\"state\":\"stopped\"}")
            }
        }
    }

    private fun writeLocalError(msg: String) {
        runCatching {
            statusFile(this).writeText(
                JSONObject().put("state", "error").put("error", msg).toString()
            )
        }
    }
}
