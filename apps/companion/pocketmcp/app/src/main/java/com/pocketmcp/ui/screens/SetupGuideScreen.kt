package com.pocketmcp.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.pocketmcp.R
import com.pocketmcp.ui.components.AppButton
import com.pocketmcp.ui.components.AppButtonStyle
import com.pocketmcp.ui.theme.AppTheme
import kotlinx.coroutines.delay

/** One step in the first-run setup guide. */
data class SetupStep(
    val key: String,
    val title: String,
    val description: String,
    val done: Boolean,
    val actionLabel: String,
    val manual: Boolean = false,
    val onAction: () -> Unit,
    val onManualConfirm: (() -> Unit)? = null
)

/** First-run chooser: ADB on the computer, or the in-app manual wizard. */
@Composable
fun SetupChoiceDialog(
    onUseAdb: () -> Unit,
    onManual: () -> Unit,
    onLater: () -> Unit
) {
    Dialog(
        onDismissRequest = onLater,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Surface(
            modifier = Modifier
                .fillMaxWidth()
                .padding(24.dp),
            shape = RoundedCornerShape(20.dp),
            color = MaterialTheme.colorScheme.surface,
            tonalElevation = 6.dp
        ) {
            Column(
                modifier = Modifier.padding(24.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp)
            ) {
                Text(
                    text = stringResource(R.string.setup_choice_title),
                    style = MaterialTheme.typography.headlineSmall,
                    fontWeight = FontWeight.Bold
                )
                Text(
                    text = stringResource(R.string.setup_choice_body),
                    style = MaterialTheme.typography.bodyMedium,
                    color = AppTheme.colors.secondaryLabel
                )
                AppButton(
                    text = stringResource(R.string.setup_choice_adb),
                    onClick = onUseAdb
                )
                AppButton(
                    text = stringResource(R.string.setup_choice_manual),
                    onClick = onManual,
                    style = AppButtonStyle.Tinted
                )
                TextButton(
                    onClick = onLater,
                    modifier = Modifier.align(Alignment.CenterHorizontally)
                ) {
                    Text(stringResource(R.string.setup_choice_later))
                }
            }
        }
    }
}

/** Explains the one-time ADB command; the app cannot run ADB itself. */
@Composable
fun AdbInstructionsDialog(
    command: String,
    onContinue: () -> Unit,
    onBack: () -> Unit
) {
    Dialog(
        onDismissRequest = onBack,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Surface(
            modifier = Modifier
                .fillMaxWidth()
                .padding(24.dp),
            shape = RoundedCornerShape(20.dp),
            color = MaterialTheme.colorScheme.surface,
            tonalElevation = 6.dp
        ) {
            Column(
                modifier = Modifier.padding(24.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp)
            ) {
                Text(
                    text = stringResource(R.string.setup_adb_title),
                    style = MaterialTheme.typography.headlineSmall,
                    fontWeight = FontWeight.Bold
                )
                Text(
                    text = stringResource(R.string.setup_adb_body),
                    style = MaterialTheme.typography.bodyMedium,
                    color = AppTheme.colors.secondaryLabel
                )
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = AppTheme.colors.codeBackground
                ) {
                    Text(
                        text = command,
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(12.dp),
                        fontFamily = FontFamily.Monospace,
                        style = MaterialTheme.typography.bodySmall
                    )
                }
                AppButton(
                    text = stringResource(R.string.setup_adb_continue),
                    onClick = onContinue
                )
                TextButton(
                    onClick = onBack,
                    modifier = Modifier.align(Alignment.CenterHorizontally)
                ) {
                    Text(stringResource(R.string.setup_adb_back))
                }
            }
        }
    }
}

/** Full-screen, one-step-at-a-time permission guide. */
@Composable
fun SetupGuideDialog(
    steps: List<SetupStep>,
    startIndex: Int,
    onClose: () -> Unit,
    onFinished: () -> Unit
) {
    if (steps.isEmpty()) return

    var index by remember(startIndex) {
        mutableIntStateOf(startIndex.coerceIn(0, steps.lastIndex))
    }
    var armed by remember { mutableStateOf(false) }
    var summary by remember { mutableStateOf(steps.all { it.done }) }
    val step = steps[index]

    LaunchedEffect(index, step.done, summary) {
        if (!summary && armed && step.done) {
            delay(450)
            if (index < steps.lastIndex) {
                index += 1
                armed = false
            } else {
                summary = true
            }
        }
    }

    Dialog(
        onDismissRequest = onClose,
        properties = DialogProperties(
            usePlatformDefaultWidth = false,
            dismissOnClickOutside = false
        )
    ) {
        Surface(
            modifier = Modifier.fillMaxSize(),
            color = MaterialTheme.colorScheme.background
        ) {
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .statusBarsPadding()
                    .navigationBarsPadding()
                    .padding(horizontal = 20.dp, vertical = 12.dp)
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        text = stringResource(R.string.setup_guide_title),
                        style = MaterialTheme.typography.headlineMedium,
                        fontWeight = FontWeight.Bold,
                        modifier = Modifier.weight(1f)
                    )
                    IconButton(onClick = onClose) {
                        Icon(
                            imageVector = Icons.Rounded.Close,
                            contentDescription = stringResource(R.string.setup_close)
                        )
                    }
                }

                if (summary) {
                    SummaryContent(
                        steps = steps,
                        onFinished = onFinished,
                        onReview = {
                            summary = false
                            index = 0
                            armed = false
                        }
                    )
                } else {
                    Text(
                        text = stringResource(R.string.setup_step_of, index + 1, steps.size),
                        style = MaterialTheme.typography.labelLarge,
                        color = AppTheme.colors.secondaryLabel
                    )
                    Spacer(Modifier.height(8.dp))
                    LinearProgressIndicator(
                        progress = (index + 1f) / steps.size,
                        modifier = Modifier.fillMaxWidth()
                    )
                    Spacer(Modifier.height(24.dp))

                    Column(
                        modifier = Modifier
                            .weight(1f)
                            .verticalScroll(rememberScrollState())
                    ) {
                        StatusChip(done = step.done)
                        Spacer(Modifier.height(16.dp))
                        Text(
                            text = step.title,
                            style = MaterialTheme.typography.headlineSmall,
                            fontWeight = FontWeight.SemiBold
                        )
                        Spacer(Modifier.height(10.dp))
                        Text(
                            text = step.description,
                            style = MaterialTheme.typography.bodyLarge,
                            color = AppTheme.colors.secondaryLabel
                        )
                    }

                    AppButton(
                        text = if (step.done) {
                            stringResource(R.string.setup_next)
                        } else {
                            step.actionLabel
                        },
                        onClick = {
                            if (step.done) {
                                if (index < steps.lastIndex) {
                                    index += 1
                                } else {
                                    summary = true
                                }
                                armed = false
                            } else {
                                armed = true
                                step.onAction()
                            }
                        }
                    )

                    if (step.manual && !step.done && step.onManualConfirm != null) {
                        TextButton(
                            onClick = {
                                armed = true
                                step.onManualConfirm.invoke()
                            },
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Text(stringResource(R.string.setup_manual_confirm))
                        }
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        if (index > 0) {
                            TextButton(
                                onClick = {
                                    index -= 1
                                    armed = false
                                }
                            ) {
                                Text(stringResource(R.string.setup_back))
                            }
                        } else {
                            Spacer(Modifier.height(1.dp))
                        }
                        TextButton(
                            onClick = {
                                armed = false
                                if (index < steps.lastIndex) {
                                    index += 1
                                } else {
                                    summary = true
                                }
                            }
                        ) {
                            Text(stringResource(R.string.setup_skip))
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun StatusChip(done: Boolean) {
    val color = if (done) AppTheme.colors.success else AppTheme.colors.warning
    Row(
        modifier = Modifier
            .background(color.copy(alpha = 0.14f), RoundedCornerShape(50))
            .padding(horizontal = 10.dp, vertical = 5.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Icon(
            imageVector = if (done) Icons.Rounded.CheckCircle else Icons.Rounded.Info,
            contentDescription = null,
            tint = color
        )
        Text(
            text = stringResource(
                if (done) R.string.setup_status_done else R.string.setup_status_pending
            ),
            style = MaterialTheme.typography.labelMedium,
            color = color
        )
    }
}

@Composable
private fun SummaryContent(
    steps: List<SetupStep>,
    onFinished: () -> Unit,
    onReview: () -> Unit
) {
    val allDone = steps.all { it.done }
    Column(modifier = Modifier.fillMaxSize()) {
        Spacer(Modifier.height(12.dp))
        Text(
            text = stringResource(R.string.setup_summary_title),
            style = MaterialTheme.typography.headlineSmall,
            fontWeight = FontWeight.Bold
        )
        Spacer(Modifier.height(8.dp))
        Text(
            text = stringResource(
                if (allDone) R.string.setup_summary_body else R.string.setup_summary_pending
            ),
            style = MaterialTheme.typography.bodyLarge,
            color = AppTheme.colors.secondaryLabel
        )
        Spacer(Modifier.height(20.dp))
        Column(
            modifier = Modifier
                .weight(1f)
                .verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            steps.forEach { item ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(
                        imageVector = if (item.done) {
                            Icons.Rounded.CheckCircle
                        } else {
                            Icons.Rounded.Info
                        },
                        contentDescription = null,
                        tint = if (item.done) AppTheme.colors.success else AppTheme.colors.warning
                    )
                    Spacer(Modifier.width(10.dp))
                    Text(
                        text = item.title,
                        style = MaterialTheme.typography.bodyLarge,
                        modifier = Modifier.weight(1f)
                    )
                    Text(
                        text = stringResource(
                            if (item.done) R.string.setup_status_done else R.string.setup_status_pending
                        ),
                        style = MaterialTheme.typography.labelMedium,
                        color = if (item.done) AppTheme.colors.success else AppTheme.colors.warning
                    )
                }
            }
        }
        Spacer(Modifier.height(12.dp))
        AppButton(
            text = stringResource(R.string.setup_finish),
            onClick = onFinished
        )
        TextButton(
            onClick = onReview,
            modifier = Modifier.fillMaxWidth()
        ) {
            Text(stringResource(R.string.setup_review))
        }
    }
}
