package com.pocketmcp.ui.screens

import androidx.compose.ui.platform.LocalContext
import androidx.compose.runtime.setValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.LaunchedEffect
import android.net.Uri
import android.content.Intent
import android.content.Context
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Accessibility
import androidx.compose.material.icons.rounded.Bolt
import androidx.compose.material.icons.rounded.Chat
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.Key
import androidx.compose.material.icons.rounded.NetworkCheck
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.MicNone
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material.icons.rounded.SystemUpdate
import androidx.compose.material.icons.rounded.VpnKey
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import com.pocketmcp.BuildConfig
import com.pocketmcp.R
import com.pocketmcp.service.TsnetService
import com.pocketmcp.ui.components.GroupedCard
import com.pocketmcp.ui.components.GroupedSection
import com.pocketmcp.ui.components.ListRow
import com.pocketmcp.ui.components.RowChevron
import com.pocketmcp.ui.components.RowTile
import com.pocketmcp.ui.components.sectionEntrance
import com.pocketmcp.ui.theme.AppTheme
import com.pocketmcp.ui.theme.BlueLight
import com.pocketmcp.ui.theme.GrayLight
import com.pocketmcp.ui.theme.GreenLight
import com.pocketmcp.ui.theme.IndigoLight
import com.pocketmcp.ui.theme.OrangeLight
import com.pocketmcp.ui.theme.RedLight
import org.json.JSONObject

@Composable
fun SettingsScreen(
    isApiAuthEnabled: Boolean,
    isTailscaleEnabled: Boolean,
    isNotificationAccessEnabled: Boolean,
    isFileStorageEnabled: Boolean,
    isDeveloperModeEnabled: Boolean,
    isKeepAliveEnabled: Boolean,
    keepAliveReady: Boolean,
    isBubbleEnabled: Boolean,
    hasOverlayPermission: Boolean,
    accessibilityEnabled: Boolean,
    secureSettingsGranted: Boolean,
    safetyFilterMode: String,
    onToggleApiAuth: (Boolean) -> Unit,
    onToggleTailscale: (Boolean) -> Unit,
    onToggleNotificationAccess: () -> Unit,
    onToggleFileStorage: (Boolean) -> Unit,
    onToggleDeveloperMode: (Boolean) -> Unit,
    onToggleKeepAlive: (Boolean) -> Unit,
    onAuthorizeKeepAlive: () -> Unit,
    onToggleBubble: (Boolean) -> Unit,
    onOpenAccessibilitySettings: () -> Unit,
    onToggleAccessibility: (Boolean) -> Unit,
    onCopyAccessibilityUnlock: () -> Unit,
    onCycleSafetyFilter: () -> Unit,
    onManageKeys: () -> Unit,
    onOpenSetupGuide: () -> Unit,
    updateStatus: String,
    updateAvailable: Boolean,
    updateSourceUrl: String,
    onUpdateSourceUrlChange: (String) -> Unit,
    onCheckForUpdates: () -> Unit,
    onInstallUpdate: () -> Unit,
    modifier: Modifier = Modifier
) {
    val scrollState = rememberScrollState()
    val colors = AppTheme.colors
    val tsnetContext = LocalContext.current
    val tsnetPrefs = remember {
        tsnetContext.getSharedPreferences(TsnetService.PREFS, Context.MODE_PRIVATE)
    }
    var tsnetEnabled by remember {
        mutableStateOf(tsnetPrefs.getBoolean(TsnetService.PREF_ENABLED, false))
    }
    var tsnetAuthKey by remember {
        mutableStateOf(tsnetPrefs.getString(TsnetService.PREF_AUTH_KEY, "").orEmpty())
    }
    var tsnetAuthKeyVisible by remember { mutableStateOf(false) }
    var tsnetControlUrl by remember {
        mutableStateOf(tsnetPrefs.getString(TsnetService.PREF_CONTROL_URL, "").orEmpty())
    }
    var tsnetPcAddr by remember {
        mutableStateOf(
            tsnetPrefs.getString(TsnetService.PREF_PC_ADDR, TsnetService.DEFAULT_PC_ADDR)
                .orEmpty().ifBlank { TsnetService.DEFAULT_PC_ADDR }
        )
    }
    var tsnetStatus by remember { mutableStateOf<JSONObject?>(null) }
    LaunchedEffect(Unit) {
        while (true) {
            tsnetStatus = TsnetService.readStatus(tsnetContext)
            kotlinx.coroutines.delay(1500)
        }
    }

    Column(
        modifier = modifier
            .fillMaxSize()
            .verticalScroll(scrollState)
            .padding(horizontal = 16.dp)
            .padding(top = 12.dp, bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(24.dp)
    ) {
        Text(
            text = "Settings",
            style = MaterialTheme.typography.headlineLarge,
            color = MaterialTheme.colorScheme.onBackground,
            modifier = Modifier.sectionEntrance(0)
        )

        GroupedSection(title = "Setup", modifier = Modifier.sectionEntrance(1)) {
            GroupedCard {
                SettingsActionRow(
                    title = stringResource(R.string.setup_guide_row_title),
                    subtitle = stringResource(R.string.setup_guide_row_subtitle),
                    icon = Icons.Rounded.Shield,
                    tileColor = BlueLight,
                    onClick = onOpenSetupGuide
                )
            }
        }

        GroupedSection(title = "Authentication", modifier = Modifier.sectionEntrance(2)) {
            GroupedCard {
                SettingsToggleRow(
                    title = "API Key Auth",
                    subtitle = "Require key for MCP requests",
                    icon = Icons.Rounded.VpnKey,
                    tileColor = GreenLight,
                    checked = isApiAuthEnabled,
                    onCheckedChange = onToggleApiAuth,
                    showDivider = true
                )
                SettingsToggleRow(
                    title = "Tailscale",
                    subtitle = "Enable Tailscale networking",
                    icon = Icons.Rounded.NetworkCheck,
                    tileColor = IndigoLight,
                    checked = isTailscaleEnabled,
                    onCheckedChange = onToggleTailscale,
                    showDivider = true
                )
                SettingsActionRow(
                    title = "Manage Keys",
                    subtitle = "Copy current API key",
                    icon = Icons.Rounded.Key,
                    tileColor = GrayLight,
                    onClick = onManageKeys
                )
            }
        }

        GroupedSection(title = "System Permissions", modifier = Modifier.sectionEntrance(2)) {
            GroupedCard {
                if (secureSettingsGranted) {
                    SettingsToggleRow(
                        title = "Accessibility Service",
                        subtitle = if (accessibilityEnabled) {
                            "Enabled"
                        } else {
                            "Tap to enable instantly"
                        },
                        icon = Icons.Rounded.Accessibility,
                        tileColor = BlueLight,
                        checked = accessibilityEnabled,
                        onCheckedChange = onToggleAccessibility,
                        showDivider = true
                    )
                    SettingsActionRow(
                        title = "System Accessibility Screen",
                        subtitle = "Open the stock settings screen",
                        icon = Icons.Rounded.Accessibility,
                        tileColor = GrayLight,
                        onClick = onOpenAccessibilitySettings,
                        showDivider = true
                    )
                } else {
                    SettingsActionRow(
                        title = "Accessibility Service",
                        subtitle = if (accessibilityEnabled) {
                            "Enabled in settings"
                        } else {
                            "Missing — tap to try settings"
                        },
                        subtitleColor = if (accessibilityEnabled) colors.success else colors.warning,
                        icon = Icons.Rounded.Accessibility,
                        tileColor = BlueLight,
                        onClick = onOpenAccessibilitySettings,
                        showDivider = true
                    )
                    SettingsActionRow(
                        title = "Unlock Without Settings (ADB)",
                        subtitle = "Copy one-time command — bypasses Auto Blocker",
                        icon = Icons.Rounded.Key,
                        tileColor = OrangeLight,
                        onClick = onCopyAccessibilityUnlock,
                        showDivider = true
                    )
                }
                SettingsToggleRow(
                    title = "Notification Access",
                    subtitle = "Read notification stream",
                    icon = Icons.Rounded.NotificationsActive,
                    tileColor = RedLight,
                    checked = isNotificationAccessEnabled,
                    onCheckedChange = { onToggleNotificationAccess() },
                    showDivider = true
                )
                SettingsToggleRow(
                    title = "File Storage",
                    subtitle = "Access media and documents",
                    icon = Icons.Rounded.FolderOpen,
                    tileColor = OrangeLight,
                    checked = isFileStorageEnabled,
                    onCheckedChange = onToggleFileStorage
                )
            }
        }

        GroupedSection(title = "Advanced", modifier = Modifier.sectionEntrance(3)) {
            GroupedCard {
                SettingsToggleRow(
                    title = "Background Keep-Alive",
                    subtitle = when {
                        !isKeepAliveEnabled -> "Off — Honor may freeze the server in background"
                        keepAliveReady -> "Ready — silent mic session runs with the server (no audio saved)"
                        else -> "Needs microphone permission"
                    },
                    icon = Icons.Rounded.Bolt,
                    tileColor = GreenLight,
                    checked = isKeepAliveEnabled,
                    onCheckedChange = onToggleKeepAlive,
                    showDivider = isKeepAliveEnabled && !keepAliveReady
                )
                if (isKeepAliveEnabled && !keepAliveReady) {
                    SettingsActionRow(
                        title = "Authorize Microphone",
                        subtitle = "Mic stays open, audio is discarded — keeps the server alive",
                        icon = Icons.Rounded.MicNone,
                        tileColor = IndigoLight,
                        onClick = onAuthorizeKeepAlive,
                        showDivider = true
                    )
                }
                SettingsToggleRow(
                    title = "Floating Bubble",
                    subtitle = when {
                        !isBubbleEnabled -> "Off — tap to chat with the agent on screen"
                        !hasOverlayPermission -> "Needs 'Display over other apps' permission"
                        else -> "Tap to chat, long-press to dictate"
                    },
                    icon = Icons.Rounded.Chat,
                    tileColor = BlueLight,
                    checked = isBubbleEnabled,
                    onCheckedChange = onToggleBubble,
                    showDivider = true
                )
                SettingsActionRow(
                    title = "Safety Filter",
                    subtitle = "Mode: $safetyFilterMode",
                    subtitleColor = when (safetyFilterMode) {
                        "Strict" -> colors.success
                        "Balanced" -> colors.warning
                        else -> MaterialTheme.colorScheme.error
                    },
                    icon = Icons.Rounded.Shield,
                    tileColor = OrangeLight,
                    onClick = onCycleSafetyFilter,
                    showDivider = true
                )
                SettingsToggleRow(
                    title = "Developer Mode",
                    subtitle = "Show debug information",
                    icon = Icons.Rounded.Code,
                    tileColor = GrayLight,
                    checked = isDeveloperModeEnabled,
                    onCheckedChange = onToggleDeveloperMode
                )
            }
        }

        GroupedSection(title = "App Updates", modifier = Modifier.sectionEntrance(4)) {
            GroupedCard {
                SettingsActionRow(
                    title = "Check for Updates",
                    subtitle = updateStatus,
                    subtitleColor = if (updateAvailable) colors.success else null,
                    icon = Icons.Rounded.SystemUpdate,
                    tileColor = IndigoLight,
                    onClick = onCheckForUpdates,
                    showDivider = true
                )
                if (updateAvailable) {
                    SettingsActionRow(
                        title = "Install Update",
                        subtitle = "Download and install the new build",
                        icon = Icons.Rounded.SystemUpdate,
                        tileColor = GreenLight,
                        onClick = onInstallUpdate,
                        showDivider = true
                    )
                }
                OutlinedTextField(
                    value = updateSourceUrl,
                    onValueChange = onUpdateSourceUrlChange,
                    label = { Text("Update source URL") },
                    singleLine = true,
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(12.dp)
                )
            }
        }

        GroupedSection(title = "Tailnet (tsnet)", modifier = Modifier.sectionEntrance(5)) {
            GroupedCard {
                SettingsToggleRow(
                    title = "Embedded tsnet",
                    subtitle = "Built-in Tailscale/Headscale node (no separate VPN app)",
                    icon = Icons.Rounded.NetworkCheck,
                    tileColor = IndigoLight,
                    checked = tsnetEnabled,
                    onCheckedChange = { on ->
                        tsnetEnabled = on
                        tsnetPrefs.edit().putBoolean(TsnetService.PREF_ENABLED, on).apply()
                        if (on) TsnetService.start(tsnetContext) else TsnetService.stop(tsnetContext)
                    },
                    showDivider = true
                )
                val state = tsnetStatus?.optString("state").orEmpty()
                val ip = tsnetStatus?.optString("tailscale_ip").orEmpty()
                val authUrl = tsnetStatus?.optString("auth_url").orEmpty()
                val err = tsnetStatus?.optString("error").orEmpty()
                val statusText = when {
                    !tsnetEnabled -> "Disabled (Tailscale/LAN candidates remain as fallback)"
                    state == "running" -> "Online · node IP $ip · bridge 18791 · update 18795"
                    state == "needs_auth" -> "Waiting for Tailnet authorization…"
                    state == "starting" -> "Starting…"
                    state == "error" -> "Error: $err"
                    state == "stopped" -> "Stopped"
                    else -> "State: ${state.ifBlank { "starting…" }}"
                }
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 14.dp, vertical = 8.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    Text(
                        text = statusText,
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.secondaryLabel
                    )
                    if (tsnetEnabled && authUrl.isNotBlank()) {
                        Text(
                            text = authUrl,
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.secondaryLabel
                        )
                    }
                }
                if (tsnetEnabled && authUrl.isNotBlank()) {
                    SettingsActionRow(
                        title = "Open authorization link",
                        subtitle = "Complete Tailnet login in browser",
                        icon = Icons.Rounded.VpnKey,
                        tileColor = GreenLight,
                        onClick = {
                            runCatching {
                                tsnetContext.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(authUrl)))
                            }
                        },
                        showDivider = true
                    )
                }
                OutlinedTextField(
                    value = tsnetAuthKey,
                    onValueChange = { tsnetAuthKey = it },
                    label = { Text("Auth key (optional)") },
                    singleLine = true,
                    visualTransformation = if (tsnetAuthKeyVisible) VisualTransformation.None
                        else PasswordVisualTransformation(),
                    trailingIcon = {
                        TextButton(onClick = { tsnetAuthKeyVisible = !tsnetAuthKeyVisible }) {
                            Text(if (tsnetAuthKeyVisible) "Hide" else "Show")
                        }
                    },
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 12.dp)
                        .padding(top = 8.dp)
                )
                OutlinedTextField(
                    value = tsnetControlUrl,
                    onValueChange = { tsnetControlUrl = it },
                    label = { Text("Control URL (Headscale, empty = Tailscale)") },
                    singleLine = true,
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 12.dp)
                )
                OutlinedTextField(
                    value = tsnetPcAddr,
                    onValueChange = { tsnetPcAddr = it },
                    label = { Text("PC bridge address (tailnet IP:8791)") },
                    singleLine = true,
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 12.dp)
                )
                SettingsActionRow(
                    title = "Apply & reconnect",
                    subtitle = "Save tsnet settings and restart helper",
                    icon = Icons.Rounded.SystemUpdate,
                    tileColor = IndigoLight,
                    onClick = {
                        tsnetPrefs.edit()
                            .putString(TsnetService.PREF_AUTH_KEY, tsnetAuthKey.trim())
                            .putString(TsnetService.PREF_CONTROL_URL, tsnetControlUrl.trim())
                            .putString(
                                TsnetService.PREF_PC_ADDR,
                                tsnetPcAddr.trim().ifBlank { TsnetService.DEFAULT_PC_ADDR }
                            )
                            .putBoolean(TsnetService.PREF_ENABLED, true)
                            .apply()
                        tsnetEnabled = true
                        TsnetService.stop(tsnetContext)
                        TsnetService.start(tsnetContext)
                    }
                )
            }
        }

        Box(
            modifier = Modifier
                .fillMaxWidth()
                .sectionEntrance(5),
            contentAlignment = Alignment.Center
        ) {
            Text(
                text = "PocketMCP v${BuildConfig.VERSION_NAME}",
                style = MaterialTheme.typography.labelSmall,
                color = colors.secondaryLabel
            )
        }
    }
}

@Composable
private fun SettingsToggleRow(
    title: String,
    subtitle: String,
    icon: ImageVector,
    tileColor: Color,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
    showDivider: Boolean = false
) {
    ListRow(
        leading = { RowTile(icon, tileColor) },
        title = title,
        subtitle = subtitle,
        trailing = {
            Switch(
                checked = checked,
                onCheckedChange = onCheckedChange,
                colors = iosSwitchColors()
            )
        },
        showDivider = showDivider
    )
}

@Composable
private fun SettingsActionRow(
    title: String,
    subtitle: String,
    icon: ImageVector,
    tileColor: Color,
    onClick: () -> Unit,
    subtitleColor: Color? = null,
    showDivider: Boolean = false
) {
    ListRow(
        leading = { RowTile(icon, tileColor) },
        title = title,
        subtitle = subtitle,
        subtitleColor = subtitleColor,
        trailing = { RowChevron() },
        showDivider = showDivider,
        onClick = onClick
    )
}

@Composable
private fun iosSwitchColors() = SwitchDefaults.colors(
    checkedThumbColor = Color.White,
    checkedTrackColor = AppTheme.colors.success,
    checkedBorderColor = Color.Transparent,
    uncheckedThumbColor = Color.White,
    uncheckedTrackColor = AppTheme.colors.fieldFill,
    uncheckedBorderColor = Color.Transparent
)
