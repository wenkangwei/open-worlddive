package com.pocketmcp.util

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

@Serializable
public data class UpdateManifest(
    public val versionName: String,
    public val versionCode: Int,
    public val apkUrl: String,
    public val notes: String? = null,
)

/**
 * Lightweight in-app updater. Fetches a small JSON manifest from a
 * configurable source, compares its versionCode with the running build, and
 * downloads the APK for the system package installer.
 *
 * Manifest shape:
 * {
 *   "versionName": "1.0.0-beta.9",
 *   "versionCode": 9,
 *   "apkUrl": "http://host:port/PocketMCP-debug.apk",
 *   "notes": "optional changelog"
 * }
 */
public object UpdateChecker {
    public const val PREF_UPDATE_URL: String = "update_source_url"
    // No URL ships with the app: set your own manifest URL in
    // Settings → App Updates (stored only on the device). Personal endpoints
    // are never committed or baked into builds.
    public const val DEFAULT_SOURCE_URL: String = ""

    private val json = Json { ignoreUnknownKeys = true }
    private const val CONNECT_TIMEOUT_MS = 5_000
    private const val READ_TIMEOUT_MS = 20_000

    public fun parseManifest(raw: String): UpdateManifest? =
        runCatching { json.decodeFromString(UpdateManifest.serializer(), raw) }
            .getOrNull()
            ?.takeIf { it.versionCode > 0 && it.apkUrl.isNotBlank() }

    public fun isNewer(manifest: UpdateManifest, currentVersionCode: Int): Boolean =
        manifest.versionCode > currentVersionCode

    /** Tailnet CGNAT (100.64.0.0/10) or MagicDNS (*.ts.net) host names. */
    public fun isTailnetHost(host: String?): Boolean {
        val h = host?.trim()?.lowercase().orEmpty()
        if (h.isEmpty()) return false
        if (h.endsWith(".ts.net")) return true
        val parts = h.split(".")
        if (parts.size != 4) return false
        val nums = parts.map { it.toIntOrNull() ?: return false }
        if (nums.any { it !in 0..255 }) return false
        return nums[0] == 100 && nums[1] in 64..127
    }

    /**
     * When the embedded tsnet node is running, rewrite update URLs pointing at a
     * tailnet host (the PC update server on :8795) so they go through the local
     * update proxy (e.g. http://127.0.0.1:18795/path). Loopback, LAN and
     * non-tailnet third-party URLs are returned unchanged.
     */
    public fun resolveThroughTsnet(url: String, proxyBase: String?): String {
        if (proxyBase.isNullOrBlank()) return url
        return runCatching {
            val parsed = URL(url)
            if (!parsed.protocol.equals("http", ignoreCase = true)) return url
            if (!isTailnetHost(parsed.host)) return url
            if (parsed.port != -1 && parsed.port != 8795) return url
            val path = parsed.file.ifBlank { "/" }
            proxyBase.trimEnd('/') + path
        }.getOrDefault(url)
    }

    /** Auto-update prompt policy: newer than installed and not already auto-prompted for this code. */
    public fun shouldAutoPrompt(
        manifest: UpdateManifest,
        currentVersionCode: Int,
        promptedVersionCode: Int
    ): Boolean =
        isNewer(manifest, currentVersionCode) && manifest.versionCode > promptedVersionCode

    public suspend fun fetch(sourceUrl: String): Result<UpdateManifest> = withContext(Dispatchers.IO) {
        runCatching {
            val connection = (URL(sourceUrl).openConnection() as HttpURLConnection).apply {
                connectTimeout = CONNECT_TIMEOUT_MS
                readTimeout = READ_TIMEOUT_MS
                requestMethod = "GET"
            }
            try {
                val status = connection.responseCode
                check(status in 200..299) { "Update server returned HTTP $status" }
                val body = connection.inputStream.bufferedReader().use { it.readText() }
                parseManifest(body) ?: error("Update manifest is not valid JSON")
            } finally {
                connection.disconnect()
            }
        }
    }

    public suspend fun download(apkUrl: String, target: File): Result<File> = withContext(Dispatchers.IO) {
        runCatching {
            target.parentFile?.mkdirs()
            val connection = (URL(apkUrl).openConnection() as HttpURLConnection).apply {
                connectTimeout = CONNECT_TIMEOUT_MS
                readTimeout = READ_TIMEOUT_MS
                requestMethod = "GET"
            }
            try {
                val status = connection.responseCode
                check(status in 200..299) { "Download failed with HTTP $status" }
                connection.inputStream.use { input ->
                    target.outputStream().use { output -> input.copyTo(output, bufferSize = 64 * 1024) }
                }
                check(target.length() > 0) { "Downloaded file is empty" }
                target
            } finally {
                connection.disconnect()
            }
        }
    }
}
