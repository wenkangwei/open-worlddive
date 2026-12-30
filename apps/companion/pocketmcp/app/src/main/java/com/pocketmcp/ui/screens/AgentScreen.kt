package com.pocketmcp.ui.screens

import android.widget.Toast
import androidx.compose.foundation.Image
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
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
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.pocketmcp.R
import com.pocketmcp.bubble.BubbleOverlayService
import com.pocketmcp.bubble.NijiBridge
import com.pocketmcp.ui.theme.AppTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext

private data class AgentExpression(
    val id: String,
    val label: String,
    val qRes: Int
)

private data class Live2dExpression(
    val id: String,
    val label: String,
    val res: Int
)

private val EXPRESSIONS = listOf(
    AgentExpression("default", "Default", R.drawable.niji_bubble_default),
    AgentExpression("happy", "Happy", R.drawable.niji_bubble_happy),
    AgentExpression("thinking", "Thinking", R.drawable.niji_bubble_thinking),
    AgentExpression("surprised", "Surprised", R.drawable.niji_bubble_surprised),
    AgentExpression("sleepy", "Sleepy", R.drawable.niji_bubble_sleepy),
    AgentExpression("wink", "Wink", R.drawable.niji_bubble_wink),
    AgentExpression("pout", "Pout", R.drawable.niji_bubble_pout)
)

// Live2D celluloid expression stills extracted from presenter-niji talk_* clips (frame 0).
private val LIVE2D_EXPRESSIONS = listOf(
    Live2dExpression("default", "Default", R.drawable.niji_live2d_default),
    Live2dExpression("happy", "Happy", R.drawable.niji_live2d_happy),
    Live2dExpression("smile", "Smile", R.drawable.niji_live2d_smile),
    Live2dExpression("wink", "Wink", R.drawable.niji_live2d_wink),
    Live2dExpression("thinking", "Thinking", R.drawable.niji_live2d_thinking),
    Live2dExpression("surprised", "Surprised", R.drawable.niji_live2d_surprised),
    Live2dExpression("sleepy", "Sleepy", R.drawable.niji_live2d_sleepy),
    Live2dExpression("pout", "Pout", R.drawable.niji_live2d_pout),
    Live2dExpression("shy", "Shy", R.drawable.niji_live2d_shy),
    Live2dExpression("serious", "Serious", R.drawable.niji_live2d_serious),
    Live2dExpression("sad", "Sad", R.drawable.niji_live2d_sad),
    Live2dExpression("gloomy", "Gloomy", R.drawable.niji_live2d_gloomy),
    Live2dExpression("confused", "Confused", R.drawable.niji_live2d_confused),
    Live2dExpression("panic", "Panic", R.drawable.niji_live2d_panic),
    Live2dExpression("determined", "Determined", R.drawable.niji_live2d_determined)
)

/**
 * Agent tab: view/set agent info and expression pack.
 * MVP: current agent Niji + bubble expressions; multi-agent picker placeholder.
 */
@Composable
fun AgentScreen(modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val colors = AppTheme.colors
    var bridgeOnline by remember { mutableStateOf<Boolean?>(null) }
    var selectedExpression by remember { mutableStateOf("default") }
    var selectedLive2d by remember { mutableStateOf("default") }

    LaunchedEffect(Unit) {
        while (true) {
            bridgeOnline = withContext(Dispatchers.IO) { NijiBridge.healthSync(context) }
            delay(8_000)
        }
    }

    Column(
        modifier = modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp)
            .padding(top = 12.dp, bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        Text(
            text = "Agent",
            style = MaterialTheme.typography.headlineMedium,
            fontWeight = FontWeight.Bold
        )

        // Current agent card
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(18.dp))
                .background(colors.card)
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(
                    modifier = Modifier
                        .size(44.dp)
                        .clip(CircleShape)
                        .background(Color(0xFF2F8CFF)),
                    contentAlignment = Alignment.Center
                ) {
                    Text("霓", color = Color.White, fontSize = 18.sp, fontWeight = FontWeight.Bold)
                }
                Column(modifier = Modifier.padding(start = 12.dp).weight(1f)) {
                    Text(
                        text = "霓霓 Niji",
                        fontSize = 15.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = MaterialTheme.colorScheme.onSurface
                    )
                    Text(
                        text = "当前 Agent · 手机陪伴助手",
                        fontSize = 10.5.sp,
                        color = colors.secondaryLabel
                    )
                }
                val statusColor = when (bridgeOnline) {
                    true -> Color(0xFF17E18A)
                    false -> Color(0xFFFF5D73)
                    null -> colors.secondaryLabel
                }
                Box(
                    modifier = Modifier
                        .size(9.dp)
                        .clip(CircleShape)
                        .background(statusColor)
                )
            }
            Text(
                text = "PC bridge：${
                    when (bridgeOnline) {
                        true -> "在线"
                        false -> "离线"
                        null -> "检测中…"
                    }
                } · 表情包 ${EXPRESSIONS.size} 个",
                fontSize = 11.5.sp,
                color = colors.secondaryLabel
            )
        }

        // Expression pack: separate Q-style and original interaction-mode packs
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(18.dp))
                .background(colors.card)
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Text(
                text = "表情包 / Expression Pack",
                fontSize = 14.sp,
                fontWeight = FontWeight.SemiBold
            )
            Text(
                text = "点按任意表情可切换当前气泡表情。",
                fontSize = 10.5.sp,
                color = colors.secondaryLabel
            )
            val onSelect: (AgentExpression) -> Unit = { item ->
                selectedExpression = item.id
                val ok = BubbleOverlayService.setExpressionByName(item.id)
                Toast.makeText(
                    context,
                    if (ok) "已切换表情：${item.label}" else "气泡服务未运行",
                    Toast.LENGTH_SHORT
                ).show()
            }
            ExpressionSection(
                title = "Q版表情包",
                subtitle = "Q-style bubble icons",
                expressions = EXPRESSIONS,
                selectedId = selectedExpression,
                onSelect = onSelect
            )
            Spacer(Modifier.height(2.dp))
            Live2dExpressionSection(
                title = "交互模式原版表情包",
                subtitle = "Live2D celluloid expressions (interaction mode)",
                expressions = LIVE2D_EXPRESSIONS,
                selectedId = selectedLive2d,
                onSelect = { item ->
                    selectedLive2d = item.id
                    val bubbleId = when (item.id) {
                        "default" -> "default"
                        "happy", "smile" -> "happy"
                        "wink" -> "wink"
                        "thinking" -> "thinking"
                        "surprised" -> "surprised"
                        "sleepy" -> "sleepy"
                        "pout" -> "pout"
                        else -> null
                    }
                    if (bubbleId != null) BubbleOverlayService.setExpressionByName(bubbleId)
                    Toast.makeText(
                        context,
                        if (bubbleId != null) "已切换表情：${item.label}" else "Live2D 表情预览：${item.label}",
                        Toast.LENGTH_SHORT
                    ).show()
                }
            )
        }

        // Multi-agent placeholder
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(18.dp))
                .background(colors.card)
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)
        ) {
            Text(
                text = "多 Agent（规划中）",
                fontSize = 14.sp,
                fontWeight = FontWeight.SemiBold
            )
            Text(
                text = "后续在这里查看/切换多个 Agent 的信息、表情包与在线状态。",
                fontSize = 11.sp,
                lineHeight = 17.sp,
                color = colors.secondaryLabel
            )
        }
    }
}

@Composable
private fun ExpressionSection(
    title: String,
    subtitle: String,
    expressions: List<AgentExpression>,
    selectedId: String,
    onSelect: (AgentExpression) -> Unit
) {
    val colors = AppTheme.colors
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Column(verticalArrangement = Arrangement.spacedBy(1.dp)) {
            Text(
                text = title,
                fontSize = 12.5.sp,
                fontWeight = FontWeight.SemiBold,
                color = MaterialTheme.colorScheme.onSurface
            )
            Text(
                text = subtitle,
                fontSize = 9.5.sp,
                color = colors.secondaryLabel
            )
        }
        expressions.chunked(4).forEach { rowItems ->
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                rowItems.forEach { item ->
                    val selected = item.id == selectedId
                    Column(
                        modifier = Modifier
                            .weight(1f)
                            .clip(RoundedCornerShape(12.dp))
                            .background(
                                if (selected) MaterialTheme.colorScheme.primary.copy(alpha = 0.22f)
                                else colors.fieldFill
                            )
                            .clickable { onSelect(item) }
                            .padding(vertical = 9.dp),
                        horizontalAlignment = Alignment.CenterHorizontally
                    ) {
                        Image(
                            painter = painterResource(item.qRes),
                            contentDescription = "Q版 ${item.label}",
                            modifier = Modifier.size(34.dp)
                        )
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = item.label,
                            fontSize = 9.sp,
                            color = if (selected) MaterialTheme.colorScheme.primary else colors.secondaryLabel,
                            textAlign = TextAlign.Center,
                            maxLines = 1
                        )
                    }
                }
                repeat(4 - rowItems.size) { Spacer(modifier = Modifier.weight(1f)) }
            }
        }
    }
}

@Composable
private fun Live2dExpressionSection(
    title: String,
    subtitle: String,
    expressions: List<Live2dExpression>,
    selectedId: String,
    onSelect: (Live2dExpression) -> Unit
) {
    val colors = AppTheme.colors
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Column(verticalArrangement = Arrangement.spacedBy(1.dp)) {
            Text(
                text = title,
                fontSize = 12.5.sp,
                fontWeight = FontWeight.SemiBold,
                color = MaterialTheme.colorScheme.onSurface
            )
            Text(
                text = subtitle,
                fontSize = 9.5.sp,
                color = colors.secondaryLabel
            )
        }
        expressions.chunked(5).forEach { rowItems ->
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                rowItems.forEach { item ->
                    val selected = item.id == selectedId
                    Column(
                        modifier = Modifier
                            .weight(1f)
                            .clip(RoundedCornerShape(10.dp))
                            .background(
                                if (selected) MaterialTheme.colorScheme.primary.copy(alpha = 0.22f)
                                else colors.fieldFill
                            )
                            .clickable { onSelect(item) }
                            .padding(vertical = 6.dp, horizontal = 2.dp),
                        horizontalAlignment = Alignment.CenterHorizontally
                    ) {
                        Image(
                            painter = painterResource(item.res),
                            contentDescription = "Live2D ${item.label}",
                            modifier = Modifier.size(width = 44.dp, height = 66.dp)
                        )
                        Spacer(Modifier.height(3.dp))
                        Text(
                            text = item.label,
                            fontSize = 8.sp,
                            color = if (selected) MaterialTheme.colorScheme.primary else colors.secondaryLabel,
                            textAlign = TextAlign.Center,
                            maxLines = 1
                        )
                    }
                }
                repeat(5 - rowItems.size) { Spacer(modifier = Modifier.weight(1f)) }
            }
        }
    }
}
