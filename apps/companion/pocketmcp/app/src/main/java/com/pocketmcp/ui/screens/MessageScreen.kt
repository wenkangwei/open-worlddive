package com.pocketmcp.ui.screens

import android.content.Intent
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.runtime.DisposableEffect
import androidx.compose.material3.Surface
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.layout.heightIn
import android.media.MediaPlayer
import android.widget.VideoView
import android.widget.MediaController
import androidx.compose.ui.viewinterop.AndroidView
import android.graphics.BitmapFactory
import android.net.Uri
import android.widget.Toast
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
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
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.pocketmcp.MainActivity
import com.pocketmcp.bubble.ChatHub
import com.pocketmcp.bubble.NijiBridge
import com.pocketmcp.ui.components.MarkdownText
import com.pocketmcp.ui.components.SegmentedControl
import com.pocketmcp.ui.theme.AppTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

enum class MessageTab(val label: String) {
    LOGS("日志"),
    KNOWLEDGE("知识库"),
    HISTORY("对话历史")
}

/** Bottom-nav "Message": top tabs Logs / 知识库 / 对话历史. */
@Composable
fun MessageScreen(
    logEvents: List<MainActivity.LogEvent>,
    onClearLogs: () -> Unit,
    onViewAllNotifications: () -> Unit,
    modifier: Modifier = Modifier
) {
    var tab by remember { mutableStateOf(MessageTab.KNOWLEDGE) }
    Column(modifier = modifier.fillMaxSize()) {
        SegmentedControl(
            labels = MessageTab.entries.map { it.label },
            selectedIndex = tab.ordinal,
            onSelect = { tab = MessageTab.entries[it] },
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp)
                .padding(top = 10.dp, bottom = 6.dp)
        )
        when (tab) {
            // 日志页保持与现有 LogsScreen 完全一致
            MessageTab.LOGS -> LogsScreen(
                logEvents = logEvents,
                onClearLogs = onClearLogs,
                onViewAllNotifications = onViewAllNotifications
            )
            MessageTab.KNOWLEDGE -> KnowledgeScreen()
            MessageTab.HISTORY -> ChatHistoryScreen()
        }
    }
}

// ---------------------------------------------------------------- 知识库

private data class InboxItem(
    val id: String,
    val title: String,
    val sourceApp: String,
    val collectedAt: String,
    val capture: String,
    val tags: List<String>,
    val hasImage: Boolean,
    val image: String,
    val feishuUrl: String,
    val excerpt: String
)

private fun parseInboxItem(o: JSONObject): InboxItem {
    val tags = mutableListOf<String>()
    o.optJSONArray("tags")?.let { arr ->
        for (i in 0 until arr.length()) tags.add(arr.optString(i))
    }
    return InboxItem(
        id = o.optString("id"),
        title = o.optString("title"),
        sourceApp = o.optString("source_app"),
        collectedAt = o.optString("collected_at"),
        capture = o.optString("capture", "文本"),
        tags = tags,
        hasImage = o.optBoolean("has_image", false),
        image = o.optString("image"),
        feishuUrl = o.optString("feishu_url"),
        excerpt = o.optString("excerpt")
    )
}

@Composable
private fun rememberInboxBitmap(path: String): androidx.compose.runtime.State<ImageBitmap?> {
    val context = LocalContext.current
    return produceState<ImageBitmap?>(initialValue = null, path) {
        value = if (path.isBlank()) null else withContext(Dispatchers.IO) {
            runCatching {
                val bytes = NijiBridge.inboxAssetSync(context, path) ?: return@runCatching null
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap()
            }.getOrNull()
        }
    }
}

private data class WorkbenchItem(
    val id: String,
    val title: String,
    val category: String,
    val kind: String,
    val date: String,
    val updated: String,
    val tags: List<String>,
    val summary: String
)

private data class WorkbenchList(
    val items: List<WorkbenchItem>,
    val total: Int,
    val categories: List<String>
)

private fun parseWorkbenchList(body: String): WorkbenchList {
    val root = JSONObject(body)
    val arr = root.optJSONArray("items")
    val items = mutableListOf<WorkbenchItem>()
    if (arr != null) for (i in 0 until arr.length()) {
        val o = arr.optJSONObject(i) ?: continue
        val tags = mutableListOf<String>()
        o.optJSONArray("tags")?.let { ta ->
            for (j in 0 until ta.length()) tags.add(ta.optString(j))
        }
        items.add(WorkbenchItem(
            id = o.optString("id"),
            title = o.optString("title"),
            category = o.optString("category").ifBlank { "知识库" },
            kind = o.optString("kind"),
            date = o.optString("date"),
            updated = o.optString("updated"),
            tags = tags,
            summary = o.optString("summary").ifBlank { o.optString("excerpt") }
        ))
    }
    val cats = mutableListOf<String>()
    root.optJSONObject("categories")?.let { co ->
        val it = co.keys()
        while (it.hasNext()) cats.add(it.next())
    }
    val order = listOf("调研笔记", "博主运营", "营销运营", "难点案例", "知识库", "项目管理", "角色设定", "世界实体", "基础")
    val ordered = order.filter { it in cats } + cats.filter { it !in order }.sorted()
    return WorkbenchList(items, root.optInt("total", items.size), ordered)
}

private fun resolveKnowledgeLink(currentId: String, rawUrl: String): String? {
    val url = rawUrl.trim()
    if (url.startsWith("#") || url.startsWith("http://") || url.startsWith("https://") || url.startsWith("mailto:")) return null
    val pathOnly = url.substringBefore('#').substringBefore('?')
    if (pathOnly.isBlank()) return null
    val full = if (pathOnly.startsWith("/")) pathOnly.trimStart('/') else {
        val dir = currentId.substringBeforeLast('/', "")
        if (dir.isBlank()) pathOnly else "$dir/$pathOnly"
    }
    val parts = ArrayList<String>()
    for (seg in full.split('/')) {
        when (seg) {
            "", "." -> {}
            ".." -> if (parts.isNotEmpty()) parts.removeAt(parts.size - 1)
            else -> parts.add(seg)
        }
    }
    val norm = parts.joinToString("/")
    return if (norm.startsWith("knowledge/") && norm.endsWith(".md")) norm else null
}

@Composable
fun KnowledgeScreen() {
    val context = LocalContext.current
    var sourceTab by remember { mutableStateOf(0) } // 0 工作台知识, 1 我的收藏

    // 工作台正式知识库
    var wbItems by remember { mutableStateOf<List<WorkbenchItem>>(emptyList()) }
    var wbTotal by remember { mutableStateOf(0) }
    var wbCategories by remember { mutableStateOf<List<String>>(emptyList()) }
    var wbLoading by remember { mutableStateOf(true) }
    var wbError by remember { mutableStateOf<String?>(null) }
    var wbRefresh by remember { mutableStateOf(0) }
    var wbQuery by remember { mutableStateOf("") }
    var wbCat by remember { mutableStateOf("全部") }
    var selectedWbId by remember { mutableStateOf<String?>(null) }

    // 手机收藏（inbox，保持原有能力）
    var items by remember { mutableStateOf<List<InboxItem>>(emptyList()) }
    var inboxLoading by remember { mutableStateOf(false) }
    var inboxError by remember { mutableStateOf<String?>(null) }
    var inboxRefresh by remember { mutableStateOf(0) }
    var selectedId by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(wbRefresh) {
        wbLoading = true
        wbError = null
        val (body, err) = withContext(Dispatchers.IO) { NijiBridge.knowledgeListSync(context) }
        if (body.isNullOrBlank()) {
            wbError = err ?: "加载失败"
        } else {
            runCatching { parseWorkbenchList(body) }.onSuccess {
                wbItems = it.items
                wbTotal = it.total
                wbCategories = it.categories
            }.onFailure { wbError = it.message ?: "解析失败" }
        }
        wbLoading = false
    }

    LaunchedEffect(sourceTab, inboxRefresh) {
        if (sourceTab == 1) {
            inboxLoading = true
            inboxError = null
            val (body, err) = withContext(Dispatchers.IO) { NijiBridge.inboxListSync(context) }
            if (body.isNullOrBlank()) {
                inboxError = err ?: "加载失败"
            } else {
                runCatching {
                    val arr = JSONObject(body).optJSONArray("items")
                    val list = mutableListOf<InboxItem>()
                    if (arr != null) for (i in 0 until arr.length()) {
                        arr.optJSONObject(i)?.let { list.add(parseInboxItem(it)) }
                    }
                    items = list
                }.onFailure { inboxError = it.message ?: "解析失败" }
            }
            inboxLoading = false
        }
    }

    val wbSelected = selectedWbId
    if (wbSelected != null) {
        WorkbenchDetailScreen(
            id = wbSelected,
            onBack = { selectedWbId = null },
            onOpenDoc = { selectedWbId = it }
        )
        return
    }
    val inboxSelected = selectedId
    if (inboxSelected != null) {
        InboxDetailScreen(selectedId = inboxSelected, onBack = { selectedId = null })
        return
    }

    Column(modifier = Modifier.fillMaxSize()) {
        SegmentedControl(
            labels = listOf("工作台知识", "我的收藏"),
            selectedIndex = sourceTab,
            onSelect = { sourceTab = it },
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp)
                .padding(top = 2.dp, bottom = 6.dp)
        )
        if (sourceTab == 0) {
            WorkbenchListContent(
                items = wbItems,
                total = wbTotal,
                categories = wbCategories,
                loading = wbLoading,
                error = wbError,
                query = wbQuery,
                onQueryChange = { wbQuery = it },
                selectedCategory = wbCat,
                onSelectCategory = { wbCat = it },
                onRefresh = { wbRefresh++ },
                onOpen = { selectedWbId = it }
            )
        } else {
            InboxListContent(
                items = items,
                loading = inboxLoading,
                error = inboxError,
                onRetry = { inboxRefresh++ },
                onOpen = { selectedId = it }
            )
        }
    }
}

@Composable
private fun WorkbenchListContent(
    items: List<WorkbenchItem>,
    total: Int,
    categories: List<String>,
    loading: Boolean,
    error: String?,
    query: String,
    onQueryChange: (String) -> Unit,
    selectedCategory: String,
    onSelectCategory: (String) -> Unit,
    onRefresh: () -> Unit,
    onOpen: (String) -> Unit
) {
    when {
        loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Text("加载工作台知识中…", color = AppTheme.colors.secondaryLabel)
        }
        error != null -> Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text("工作台知识加载失败：$error", color = AppTheme.colors.secondaryLabel)
                Spacer(Modifier.height(8.dp))
                TextButton(onClick = onRefresh) { Text("重试") }
            }
        }
        items.isEmpty() -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Text("工作台还没有可展示的知识", color = AppTheme.colors.secondaryLabel)
        }
        else -> {
            val filtered = remember(items, query, selectedCategory) {
                val q = query.trim().lowercase()
                items.filter { item ->
                    (selectedCategory == "全部" || item.category == selectedCategory) &&
                        (q.isEmpty() || listOf(
                            item.title, item.category, item.summary, item.tags.joinToString(" ")
                        ).joinToString(" ").lowercase().contains(q))
                }
            }
            Column(Modifier.fillMaxSize()) {
                OutlinedTextField(
                    value = query,
                    onValueChange = onQueryChange,
                    placeholder = { Text("搜索标题 / 标签 / 摘要", fontSize = 13.sp) },
                    singleLine = true,
                    textStyle = MaterialTheme.typography.bodySmall,
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp)
                )
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .horizontalScroll(rememberScrollState())
                        .padding(horizontal = 16.dp, vertical = 8.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    val catList = listOf("全部") + categories
                    catList.forEach { cat ->
                        val active = selectedCategory == cat
                        Text(
                            text = if (cat == "全部") "全部 $total" else cat,
                            fontSize = 11.5.sp,
                            color = if (active) Color.White else AppTheme.colors.secondaryLabel,
                            modifier = Modifier
                                .clip(RoundedCornerShape(999.dp))
                                .background(if (active) MaterialTheme.colorScheme.primary else AppTheme.colors.fieldFill)
                                .clickable { onSelectCategory(cat) }
                                .padding(horizontal = 10.dp, vertical = 5.dp)
                        )
                    }
                }
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 20.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "共 ${filtered.size} 篇 · 工作台知识",
                        fontSize = 11.sp,
                        color = AppTheme.colors.secondaryLabel,
                        modifier = Modifier.weight(1f)
                    )
                    TextButton(onClick = onRefresh) { Text("刷新", fontSize = 12.sp) }
                }
                if (filtered.isEmpty()) {
                    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        Text("没有匹配的知识", color = AppTheme.colors.secondaryLabel)
                    }
                } else {
                    LazyColumn(
                        modifier = Modifier.fillMaxSize(),
                        contentPadding = androidx.compose.foundation.layout.PaddingValues(
                            start = 16.dp, end = 16.dp, top = 2.dp, bottom = 24.dp
                        ),
                        verticalArrangement = Arrangement.spacedBy(12.dp)
                    ) {
                        items(filtered, key = { it.id }) { item ->
                            WorkbenchCard(item = item, onClick = { onOpen(item.id) })
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun WorkbenchCard(item: WorkbenchItem, onClick: () -> Unit) {
    val colors = AppTheme.colors
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(18.dp))
            .background(colors.card)
            .clickable(onClick = onClick)
            .padding(12.dp),
        verticalAlignment = Alignment.Top
    ) {
        Box(
            modifier = Modifier
                .size(56.dp)
                .clip(RoundedCornerShape(13.dp))
                .background(MaterialTheme.colorScheme.primaryContainer),
            contentAlignment = Alignment.Center
        ) {
            Text("📘", fontSize = 24.sp)
        }
        Spacer(Modifier.width(12.dp))
        Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                Text(
                    text = item.category,
                    fontSize = 10.sp,
                    fontWeight = FontWeight.Bold,
                    color = MaterialTheme.colorScheme.primary,
                    modifier = Modifier
                        .clip(RoundedCornerShape(6.dp))
                        .background(colors.fieldFill)
                        .padding(horizontal = 6.dp, vertical = 2.dp)
                )
                if (item.date.isNotBlank()) {
                    Text(item.date, fontSize = 10.sp, color = colors.secondaryLabel)
                }
            }
            Text(
                text = item.title,
                fontSize = 13.5.sp,
                fontWeight = FontWeight.SemiBold,
                color = MaterialTheme.colorScheme.onSurface,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis
            )
            if (item.summary.isNotBlank()) {
                Text(
                    text = item.summary,
                    fontSize = 11.5.sp,
                    lineHeight = 17.sp,
                    color = colors.secondaryLabel,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis
                )
            }
            if (item.tags.isNotEmpty()) {
                Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                    item.tags.take(3).forEach { tag ->
                        Text(
                            text = "#$tag",
                            fontSize = 10.sp,
                            color = colors.secondaryLabel
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun InboxListContent(
    items: List<InboxItem>,
    loading: Boolean,
    error: String?,
    onRetry: () -> Unit,
    onOpen: (String) -> Unit
) {
    when {
        loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Text("加载知识库中…", color = AppTheme.colors.secondaryLabel)
        }
        error != null -> Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text("知识库加载失败：$error", color = AppTheme.colors.secondaryLabel)
                Spacer(Modifier.height(8.dp))
                TextButton(onClick = onRetry) { Text("重试") }
            }
        }
        items.isEmpty() -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Text("还没有收藏，长按气泡试试～", color = AppTheme.colors.secondaryLabel)
        }
        else -> LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(
                start = 16.dp, end = 16.dp, top = 6.dp, bottom = 24.dp
            ),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            item {
                Text(
                    text = "共 ${items.size} 条 · 收藏自手机",
                    style = MaterialTheme.typography.bodySmall,
                    color = AppTheme.colors.secondaryLabel,
                    modifier = Modifier.padding(horizontal = 4.dp)
                )
            }
            items(items, key = { it.id }) { item ->
                InboxCard(item = item, onClick = { onOpen(item.id) })
            }
        }
    }
}

@Composable
private fun WorkbenchDetailScreen(id: String, onBack: () -> Unit, onOpenDoc: (String) -> Unit) {
    val context = LocalContext.current
    var data by remember { mutableStateOf<JSONObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var retry by remember { mutableStateOf(0) }

    LaunchedEffect(id, retry) {
        data = null
        error = null
        val (body, err) = withContext(Dispatchers.IO) { NijiBridge.knowledgeItemSync(context, id) }
        if (body.isNullOrBlank()) {
            error = err ?: "加载失败"
        } else {
            runCatching { data = JSONObject(body) }.onFailure { error = it.message ?: "解析失败" }
        }
    }

    Column(modifier = Modifier.fillMaxSize()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 10.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            TextButton(onClick = onBack) { Text("← 返回") }
            Text(
                text = data?.optString("title")?.ifBlank { "知识详情" } ?: "知识详情",
                fontSize = 16.sp,
                fontWeight = FontWeight.Bold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f)
            )
        }
        val obj = data
        if (error != null) {
            Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    Text("加载失败：$error", color = AppTheme.colors.secondaryLabel)
                    Spacer(Modifier.height(8.dp))
                    TextButton(onClick = { retry++ }) { Text("重试") }
                }
            }
            return@Column
        }
        if (obj == null) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text("加载中…", color = AppTheme.colors.secondaryLabel)
            }
            return@Column
        }
        val category = obj.optString("category")
        val kind = obj.optString("kind")
        val date = obj.optString("date")
        val tags = mutableListOf<String>()
        obj.optJSONArray("tags")?.let { ta ->
            for (j in 0 until ta.length()) tags.add(ta.optString(j))
        }
        Column(
            modifier = Modifier
                .weight(1f)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp, vertical = 6.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                if (category.isNotBlank()) {
                    Text(
                        text = category,
                        fontSize = 10.sp,
                        fontWeight = FontWeight.Bold,
                        color = MaterialTheme.colorScheme.primary,
                        modifier = Modifier
                            .clip(RoundedCornerShape(6.dp))
                            .background(AppTheme.colors.fieldFill)
                            .padding(horizontal = 6.dp, vertical = 2.dp)
                    )
                }
                if (kind.isNotBlank() && kind != category) {
                    Text(
                        text = kind,
                        fontSize = 10.sp,
                        color = AppTheme.colors.secondaryLabel,
                        modifier = Modifier
                            .clip(RoundedCornerShape(6.dp))
                            .background(AppTheme.colors.fieldFill)
                            .padding(horizontal = 6.dp, vertical = 2.dp)
                    )
                }
                if (date.isNotBlank()) {
                    Text(date, fontSize = 10.sp, color = AppTheme.colors.secondaryLabel)
                }
            }
            if (tags.isNotEmpty()) {
                Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                    tags.take(5).forEach { tag ->
                        Text(
                            text = "#$tag",
                            fontSize = 10.sp,
                            color = AppTheme.colors.secondaryLabel,
                            modifier = Modifier
                                .clip(RoundedCornerShape(6.dp))
                                .background(AppTheme.colors.fieldFill)
                                .padding(horizontal = 6.dp, vertical = 1.dp)
                        )
                    }
                }
            }
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(1.dp)
                    .background(AppTheme.colors.separator)
            )
            MarkdownText(
                markdown = obj.optString("body"),
                modifier = Modifier.fillMaxWidth(),
                onLinkClick = { raw ->
                    val target = resolveKnowledgeLink(id, raw)
                    if (target != null) {
                        onOpenDoc(target)
                    } else if (raw.startsWith("http://") || raw.startsWith("https://") || raw.startsWith("mailto:")) {
                        runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(raw))) }
                    }
                }
            )
            Spacer(Modifier.height(20.dp))
        }
    }
}

@Composable
private fun InboxCard(item: InboxItem, onClick: () -> Unit) {
    val colors = AppTheme.colors
    val bitmap by rememberInboxBitmap(item.image)
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(18.dp))
            .background(colors.card)
            .clickable(onClick = onClick)
            .padding(12.dp),
        verticalAlignment = Alignment.Top
    ) {
        Box(
            modifier = Modifier
                .size(74.dp)
                .clip(RoundedCornerShape(13.dp))
                .background(MaterialTheme.colorScheme.primaryContainer),
            contentAlignment = Alignment.Center
        ) {
            val bm = bitmap
            if (bm != null) {
                Image(
                    bitmap = bm,
                    contentDescription = null,
                    contentScale = ContentScale.Crop,
                    modifier = Modifier.fillMaxSize()
                )
            } else {
                Text("📄", fontSize = 26.sp)
            }
        }
        Spacer(Modifier.width(12.dp))
        Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            if (item.feishuUrl.isNotBlank()) {
                Text(
                    text = "已入飞书",
                    fontSize = 10.sp,
                    fontWeight = FontWeight.Bold,
                    color = Color(0xFF0F8A5F),
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .background(Color(0xFFE8F8F1))
                        .padding(horizontal = 7.dp, vertical = 2.dp)
                )
            }
            Text(
                text = item.title,
                fontSize = 13.5.sp,
                fontWeight = FontWeight.SemiBold,
                color = MaterialTheme.colorScheme.onSurface,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis
            )
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                if (item.sourceApp.isNotBlank()) {
                    Text(
                        text = item.sourceApp,
                        fontSize = 10.sp,
                        color = AppTheme.colors.secondaryLabel,
                        modifier = Modifier
                            .clip(RoundedCornerShape(6.dp))
                            .background(colors.fieldFill)
                            .padding(horizontal = 6.dp, vertical = 2.dp)
                    )
                }
                Text(
                    text = item.collectedAt,
                    fontSize = 10.sp,
                    color = AppTheme.colors.secondaryLabel
                )
                Text(text = "·", fontSize = 10.sp, color = AppTheme.colors.secondaryLabel)
                Text(
                    text = item.capture,
                    fontSize = 10.sp,
                    color = AppTheme.colors.secondaryLabel
                )
            }
            if (item.tags.isNotEmpty()) {
                Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                    item.tags.take(3).forEach { tag ->
                        Text(
                            text = tag,
                            fontSize = 10.sp,
                            color = AppTheme.colors.secondaryLabel,
                            modifier = Modifier
                                .clip(RoundedCornerShape(6.dp))
                                .background(colors.fieldFill)
                                .padding(horizontal = 6.dp, vertical = 1.dp)
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun InboxDetailScreen(selectedId: String, onBack: () -> Unit) {
    val context = LocalContext.current
    var data by remember { mutableStateOf<JSONObject?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var detailTab by remember { mutableStateOf(0) } // 0 飞书笔记 1 原文

    LaunchedEffect(selectedId) {
        val (body, err) = withContext(Dispatchers.IO) { NijiBridge.inboxItemSync(context, selectedId) }
        if (body.isNullOrBlank()) {
            error = err ?: "加载失败"
        } else {
            runCatching { data = JSONObject(body) }.onFailure { error = it.message }
        }
    }

    Column(modifier = Modifier.fillMaxSize()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 10.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            TextButton(onClick = onBack) { Text("← 返回") }
            Text(
                text = data?.optString("title")?.ifBlank { "收藏详情" } ?: "收藏详情",
                fontSize = 16.sp,
                fontWeight = FontWeight.Bold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f)
            )
        }
        val obj = data
        if (error != null) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text("加载失败：$error", color = AppTheme.colors.secondaryLabel)
            }
            return@Column
        }
        if (obj == null) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text("加载中…", color = AppTheme.colors.secondaryLabel)
            }
            return@Column
        }
        val meta = buildString {
            val src = obj.optString("source_app")
            if (src.isNotBlank()) append("$src · ")
            append(obj.optString("collected_at"))
            append(" · ")
            append(obj.optString("capture", "文本"))
            if (obj.optString("feishu_url").isNotBlank()) append(" · 已入飞书 ✓")
        }
        Text(
            text = meta,
            fontSize = 11.sp,
            color = AppTheme.colors.secondaryLabel,
            modifier = Modifier.padding(horizontal = 18.dp)
        )
        SegmentedControl(
            labels = listOf("飞书笔记", "原文"),
            selectedIndex = detailTab,
            onSelect = { detailTab = it },
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp)
                .padding(top = 10.dp, bottom = 6.dp)
        )
        Column(
            modifier = Modifier
                .weight(1f)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp, vertical = 6.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            val imagePath = obj.optString("image")
            if (imagePath.isNotBlank()) {
                val bitmap by rememberInboxBitmap(imagePath)
                val bm = bitmap
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(180.dp)
                        .clip(RoundedCornerShape(14.dp))
                        .background(AppTheme.colors.fieldFill),
                    contentAlignment = Alignment.Center
                ) {
                    if (bm != null) {
                        Image(
                            bitmap = bm,
                            contentDescription = "收藏截图",
                            contentScale = ContentScale.Crop,
                            modifier = Modifier.fillMaxSize()
                        )
                    } else {
                        Text("截图加载中…", fontSize = 11.sp, color = AppTheme.colors.secondaryLabel)
                    }
                }
            }
            if (detailTab == 0) {
                val note = obj.optString("note")
                if (note.isBlank()) {
                    Text("还没有飞书笔记（整理中或未生成）", fontSize = 13.sp, color = AppTheme.colors.secondaryLabel)
                } else {
                    MarkdownText(
                        markdown = note,
                        modifier = Modifier.fillMaxWidth(),
                        skipImagePaths = setOf(imagePath).filter { it.isNotBlank() }.toSet()
                    )
                }
                val feishuUrl = obj.optString("feishu_url")
                if (feishuUrl.isNotBlank()) {
                    Button(
                        onClick = {
                            runCatching {
                                context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(feishuUrl)))
                            }.onFailure {
                                Toast.makeText(context, "无法打开飞书链接", Toast.LENGTH_SHORT).show()
                            }
                        },
                        modifier = Modifier.padding(top = 4.dp)
                    ) { Text("在飞书知识库打开 ↗") }
                }
            } else {
                val raw = obj.optString("raw").ifBlank { "（无原文）" }
                MarkdownText(
                    markdown = raw,
                    modifier = Modifier.fillMaxWidth(),
                    skipImagePaths = setOf(imagePath).filter { it.isNotBlank() }.toSet()
                )
            }
            Spacer(Modifier.height(20.dp))
        }
    }
}

// ---------------------------------------------------------------- 对话历史

@Composable
fun ChatHistoryScreen() {
    val context = LocalContext.current
    LaunchedEffect(Unit) { ChatHub.init(context) }
    val messages by ChatHub.state.collectAsState()
    val timeFmt = remember { SimpleDateFormat("MM-dd HH:mm", Locale.getDefault()) }
    val listState = rememberLazyListState()
    val scope = rememberCoroutineScope()
    val canScrollUp by remember {
        derivedStateOf {
            listState.firstVisibleItemIndex > 0 || listState.firstVisibleItemScrollOffset > 0
        }
    }
    val canScrollDown by remember {
        derivedStateOf {
            val info = listState.layoutInfo
            val last = info.visibleItemsInfo.lastOrNull() ?: return@derivedStateOf false
            last.index < info.totalItemsCount - 1 || last.offset + last.size > info.viewportEndOffset
        }
    }

    if (messages.isEmpty()) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Text("还没有对话记录", color = AppTheme.colors.secondaryLabel)
        }
        return
    }
    Box(Modifier.fillMaxSize()) {
        LazyColumn(
            state = listState,
            modifier = Modifier.fillMaxSize(),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(
                start = 16.dp, end = 16.dp, top = 8.dp, bottom = 24.dp
            ),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            items(messages, key = { it.id }) { msg ->
                if (msg.role == ChatHub.ROLE_STEPS) {
                    HistoryStepsBubble(
                        text = msg.text,
                        meta = "${sourceLabel(msg.source)} · ${timeFmt.format(Date(msg.timestamp))}"
                    )
                } else {
                    val isUser = msg.role == ChatHub.ROLE_USER
                    Column(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalAlignment = if (isUser) Alignment.End else Alignment.Start
                    ) {
                        Text(
                            text = "${if (isUser) "你" else "霓霓"} · ${sourceLabel(msg.source)} · ${timeFmt.format(Date(msg.timestamp))}",
                            fontSize = 10.sp,
                            color = AppTheme.colors.secondaryLabel
                        )
                        Spacer(Modifier.height(3.dp))
                        val (mainText, chatAtts) = remember(msg.id, msg.text) { splitChatAttachments(msg.text) }
                        if (mainText.isNotBlank()) {
                            Text(
                                text = mainText,
                                fontSize = 12.5.sp,
                                lineHeight = 19.sp,
                                color = if (isUser) Color.White else MaterialTheme.colorScheme.onSurface,
                                modifier = Modifier
                                    .clip(RoundedCornerShape(15.dp))
                                    .background(if (isUser) Color(0xFF0A84FF) else AppTheme.colors.card)
                                    .padding(horizontal = 12.dp, vertical = 9.dp)
                            )
                        }
                        chatAtts.forEach { att ->
                            Spacer(Modifier.height(6.dp))
                            ChatAttachmentCard(att)
                        }
                    }
                }
            }
        }
        // 长历史悬浮上/下箭头（类似 DeepSeek）：非顶显示 ↑，非底显示 ↓
        Column(
            modifier = Modifier
                .align(Alignment.BottomEnd)
                .padding(end = 12.dp, bottom = 14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            if (canScrollUp) {
                HistoryJumpButton("↑") {
                    scope.launch { listState.animateScrollToItem(0) }
                }
            }
            if (canScrollDown) {
                HistoryJumpButton("↓") {
                    scope.launch { listState.animateScrollToItem(messages.lastIndex) }
                }
            }
        }
    }
}

@Composable
private fun HistoryJumpButton(label: String, onClick: () -> Unit) {
    Box(
        modifier = Modifier
            .size(36.dp)
            .clip(CircleShape)
            .background(AppTheme.colors.card)
            .clickable(onClick = onClick),
        contentAlignment = Alignment.Center
    ) {
        Text(
            text = label,
            fontSize = 16.sp,
            fontWeight = FontWeight.SemiBold,
            color = MaterialTheme.colorScheme.onSurface
        )
    }
}

@Composable
private fun HistoryStepsBubble(text: String, meta: String) {
    val lines = remember(text) { text.lines().filter { it.isNotBlank() } }
    var expanded by remember { mutableStateOf(false) }
    Column(
        modifier = Modifier.fillMaxWidth(),
        horizontalAlignment = Alignment.Start
    ) {
        Text(
            text = "霓霓 · $meta",
            fontSize = 10.sp,
            color = AppTheme.colors.secondaryLabel
        )
        Spacer(Modifier.height(3.dp))
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(13.dp))
                .background(AppTheme.colors.card)
                .clickable { expanded = !expanded }
                .padding(horizontal = 12.dp, vertical = 8.dp)
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = if (expanded) "▾" else "▸",
                    fontSize = 12.sp,
                    color = AppTheme.colors.secondaryLabel
                )
                Spacer(Modifier.width(6.dp))
                Text(
                    text = "执行过程 · ${lines.size} 步",
                    fontSize = 11.5.sp,
                    color = AppTheme.colors.secondaryLabel
                )
            }
            if (expanded) {
                Spacer(Modifier.height(5.dp))
                lines.forEachIndexed { index, line ->
                    Text(
                        text = "${index + 1}. $line",
                        fontSize = 10.5.sp,
                        lineHeight = 16.sp,
                        color = AppTheme.colors.secondaryLabel
                    )
                }
            }
        }
    }
}

private fun sourceLabel(source: String): String = when (source) {
    "text" -> "文本"
    "voice" -> "语音"
    "agent" -> "主动消息"
    "proactive" -> "主动消息"
    "niji" -> "回复"
    "queue" -> "队列状态"
    "session" -> "会话整理"
    "system" -> "系统"
    "tool" -> "执行过程"
    "collect" -> "收藏"
    else -> source.ifBlank { "消息" }
}
// ---------------------------------------------------------------- chat attachments

private data class ChatAttachment(val name: String, val path: String)

private fun splitChatAttachments(raw: String): Pair<String, List<ChatAttachment>> {
    val attRe = Regex("^（附件：(.+?) → (.+?)）$")
    val main = mutableListOf<String>()
    val atts = mutableListOf<ChatAttachment>()
    raw.lines().forEach { line ->
        val t = line.trim()
        val m = attRe.matchEntire(t)
        if (m != null) atts.add(ChatAttachment(m.groupValues[1], m.groupValues[2]))
        else main.add(line)
    }
    return main.joinToString("\n").trim() to atts
}

private fun attIsImage(att: ChatAttachment): Boolean =
    Regex("\\.(png|jpe?g|webp|gif|bmp)(\\s|$)").containsMatchIn(att.name.lowercase() + " " + att.path.lowercase())

private fun attIsAudio(att: ChatAttachment): Boolean =
    Regex("\\.(wav|mp3|m4a|aac|flac|ogg|opus)(\\s|$)").containsMatchIn(att.name.lowercase() + " " + att.path.lowercase())

private fun attIsVideo(att: ChatAttachment): Boolean =
    Regex("\\.(mp4|mov|webm|mkv|avi|3gp)(\\s|$)").containsMatchIn(att.name.lowercase() + " " + att.path.lowercase())

private fun attIsText(att: ChatAttachment): Boolean =
    Regex("\\.(csv|tsv|txt|md|json|jsonl|log|xml|ya?ml|html?|ini|conf|py|js|ts|java|kt)(\\s|$)")
        .containsMatchIn(att.name.lowercase() + " " + att.path.lowercase())

private fun attIcon(att: ChatAttachment): String = when {
    attIsImage(att) -> "🖼️"
    attIsAudio(att) -> "🎙️"
    attIsVideo(att) -> "🎬"
    attIsText(att) -> "📄"
    else -> "📎"
}

@Composable
private fun rememberAttachmentBitmap(path: String): androidx.compose.runtime.State<ImageBitmap?> {
    val context = LocalContext.current
    return produceState<ImageBitmap?>(initialValue = null, path) {
        value = if (path.isBlank()) null else withContext(Dispatchers.IO) {
            runCatching {
                val bytes = NijiBridge.fetchAttachmentSync(context, path) ?: return@runCatching null
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap()
            }.getOrNull()
        }
    }
}

@Composable
private fun ChatAttachmentCard(att: ChatAttachment) {
    val colors = AppTheme.colors
    var showPreview by remember { mutableStateOf(false) }
    val isImg = attIsImage(att)
    val bitmap by rememberAttachmentBitmap(if (isImg) att.path else "")
    Row(
        modifier = Modifier
            .fillMaxWidth(0.92f)
            .clip(RoundedCornerShape(12.dp))
            .background(colors.card)
            .clickable { showPreview = true }
            .padding(8.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        if (isImg) {
            Box(
                modifier = Modifier
                    .size(58.dp)
                    .clip(RoundedCornerShape(8.dp))
                    .background(colors.fieldFill),
                contentAlignment = Alignment.Center
            ) {
                val bm = bitmap
                if (bm != null) {
                    Image(bitmap = bm, contentDescription = "附件图片 ${att.name}", contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
                } else {
                    Text("🖼️", fontSize = 22.sp)
                }
            }
            Spacer(Modifier.width(8.dp))
        } else {
            Text(attIcon(att), fontSize = 22.sp, modifier = Modifier.padding(horizontal = 6.dp))
        }
        Column(modifier = Modifier.weight(1f)) {
            Text(att.name, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, color = MaterialTheme.colorScheme.onSurface, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(att.path, fontSize = 9.sp, color = colors.secondaryLabel, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Text("预览", fontSize = 10.sp, color = MaterialTheme.colorScheme.primary, modifier = Modifier.padding(start = 6.dp))
    }
    if (showPreview) {
        ChatAttachmentPreviewDialog(att = att, onDismiss = { showPreview = false })
    }
}

@Composable
private fun ChatAttachmentPreviewDialog(att: ChatAttachment, onDismiss: () -> Unit) {
    val context = LocalContext.current
    var bytes by remember(att.path) { mutableStateOf<ByteArray?>(null) }
    var error by remember(att.path) { mutableStateOf<String?>(null) }
    var playing by remember { mutableStateOf(false) }
    var audioFile by remember { mutableStateOf<File?>(null) }
    var videoFile by remember { mutableStateOf<File?>(null) }
    var mediaPlayer by remember { mutableStateOf<MediaPlayer?>(null) }
    LaunchedEffect(att.path) {
        val loaded = withContext(Dispatchers.IO) {
            runCatching { NijiBridge.fetchAttachmentSync(context, att.path) }.getOrNull()
        }
        if (loaded == null || loaded.isEmpty()) error = "加载失败" else bytes = loaded
    }
    fun stopAudio() {
        runCatching { mediaPlayer?.stop() }
        runCatching { mediaPlayer?.release() }
        mediaPlayer = null
        playing = false
    }
    DisposableEffect(Unit) {
        onDispose {
            stopAudio()
            audioFile?.let { runCatching { it.delete() } }
            videoFile?.let { runCatching { it.delete() } }
        }
    }
    Dialog(onDismissRequest = { stopAudio(); onDismiss() }) {
        Surface(
            modifier = Modifier
                .fillMaxWidth(0.92f)
                .widthIn(max = 520.dp)
                .heightIn(max = 620.dp),
            shape = RoundedCornerShape(18.dp),
            color = AppTheme.colors.card
        ) {
            Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(att.name, fontSize = 15.sp, fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                    TextButton(onClick = { stopAudio(); onDismiss() }) { Text("关闭") }
                }
                when {
                    error != null -> Text("附件加载失败：$error", color = AppTheme.colors.secondaryLabel)
                    bytes == null -> Box(Modifier.fillMaxWidth().height(120.dp), contentAlignment = Alignment.Center) {
                        Text("加载中…", color = AppTheme.colors.secondaryLabel)
                    }
                    attIsImage(att) -> {
                        val bm = remember(bytes) {
                            bytes?.let { b -> BitmapFactory.decodeByteArray(b, 0, b.size)?.asImageBitmap() }
                        }
                        if (bm != null) {
                            Image(bitmap = bm, contentDescription = "预览 ${att.name}", contentScale = ContentScale.Fit, modifier = Modifier.fillMaxWidth().heightIn(max = 460.dp))
                        } else {
                            Text("图片解析失败", color = AppTheme.colors.secondaryLabel)
                        }
                    }
                    attIsAudio(att) -> {
                        Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text(if (playing) "正在播放…" else "点击播放音频", fontSize = 12.sp, color = AppTheme.colors.secondaryLabel)
                            Button(onClick = {
                                if (playing) {
                                    stopAudio()
                                } else {
                                    val data = bytes ?: return@Button
                                    val ext = att.name.substringAfterLast('.', "").ifBlank { "audio" }
                                    val file = audioFile ?: File(context.cacheDir, "compose_preview_${System.currentTimeMillis()}.$ext").also {
                                        it.writeBytes(data)
                                        audioFile = it
                                    }
                                    val mp = MediaPlayer()
                                    val ok = runCatching {
                                        mp.setDataSource(file.absolutePath)
                                        mp.prepare()
                                        mp.start()
                                    }.isSuccess
                                    if (ok) {
                                        mediaPlayer = mp
                                        playing = true
                                        mp.setOnCompletionListener { stopAudio() }
                                        mp.setOnErrorListener { _, _, _ -> stopAudio(); true }
                                    } else {
                                        runCatching { mp.release() }
                                        error = "播放失败"
                                    }
                                }
                            }) { Text(if (playing) "⏹ 停止" else "▶ 播放") }
                        }
                    }
                    attIsVideo(att) -> {
                        val data = bytes
                        if (data != null) {
                            val file = remember(data) {
                                val ext = att.name.substringAfterLast('.', "").ifBlank { "mp4" }
                                File(context.cacheDir, "compose_preview_${System.currentTimeMillis()}.$ext").also { it.writeBytes(data) }
                            }
                            videoFile = file
                            AndroidView(
                                factory = { ctx ->
                                    VideoView(ctx).apply {
                                        val mc = MediaController(ctx)
                                        setMediaController(mc)
                                        mc.setAnchorView(this)
                                        setVideoPath(file.absolutePath)
                                        setOnPreparedListener { start() }
                                    }
                                },
                                modifier = Modifier.fillMaxWidth().height(320.dp)
                            )
                        }
                    }
                    attIsText(att) -> {
                        val text = remember(bytes) {
                            bytes?.let { String(it, Charsets.UTF_8).trimStart('﻿').take(200000) }.orEmpty()
                        }
                        SelectionContainer {
                            Box(modifier = Modifier.fillMaxWidth().heightIn(max = 420.dp).verticalScroll(rememberScrollState())) {
                                Text(text.ifBlank { "（空文件）" }, fontFamily = FontFamily.Monospace, fontSize = 10.5.sp, lineHeight = 16.sp)
                            }
                        }
                    }
                    else -> Text("暂不支持预览此类型（${bytes?.size ?: 0} bytes）", color = AppTheme.colors.secondaryLabel)
                }
            }
        }
    }
}
