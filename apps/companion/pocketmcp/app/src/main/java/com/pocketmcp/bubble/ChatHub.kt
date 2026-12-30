package com.pocketmcp.bubble

import android.content.Context
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong

/**
 * Shared message store between the floating bubble UI and the MCP client.
 * Also manages multiple local conversation sessions (DeepSeek/Kimi style):
 * each session has its own message list, title (auto from first user message)
 * and bridge session id mapping.
 */
object ChatHub {

    const val ROLE_USER = "user"
    const val ROLE_AGENT = "agent"
    const val ROLE_STEPS = "steps"

    private const val PREFS_NAME = "bubble_chat_state"
    private const val KEY_HISTORY = "history_json"      // legacy single-session history
    private const val KEY_SESSIONS = "sessions_json"
    private const val KEY_ACTIVE_SESSION = "active_session_id"
    private const val KEY_FEEDBACK = "feedback_json"
    private const val MAX_MESSAGES = 200
    private const val MAX_SESSIONS = 50
    private const val MAX_TITLE_CHARS = 32
    private const val DEFAULT_TITLE = "新会话"

    data class ChatMessage(
        val id: Long,
        val role: String,
        val text: String,
        val source: String,
        val timestamp: Long
    ) {
        fun toJson(): JSONObject = JSONObject().apply {
            put("id", id)
            put("role", role)
            put("text", text)
            put("source", source)
            put("timestamp", timestamp)
        }

        companion object {
            fun fromJson(item: JSONObject): ChatMessage = ChatMessage(
                id = item.optLong("id"),
                role = item.optString("role", ROLE_USER),
                text = item.optString("text"),
                source = item.optString("source", "text"),
                timestamp = item.optLong("timestamp")
            )
        }
    }

    /** Summary shown in Message page left session drawer. */
    data class ChatSessionSummary(
        val id: String,
        val title: String,
        val updatedAt: Long,
        val messageCount: Int,
        val preview: String
    )

    private data class ChatSession(
        val id: String,
        var title: String,
        val createdAt: Long,
        var updatedAt: Long,
        var bridgeSessionId: String = "",
        val messages: MutableList<ChatMessage> = mutableListOf()
    )

    @Volatile private var streamingMsgId: Long = -1L
    @Volatile private var stepsMsgId: Long = -1L

    private val lock = Any()
    private val sessions = mutableListOf<ChatSession>()
    private var activeId: String = ""
    private var messages: MutableList<ChatMessage> = mutableListOf()
    private val feedback = mutableMapOf<Long, String>()  // messageId -> "up" / "down"
    private val nextId = AtomicLong(1L)
    private val _state = MutableStateFlow<List<ChatMessage>>(emptyList())
    val state: StateFlow<List<ChatMessage>> = _state.asStateFlow()
    private val _sessions = MutableStateFlow<List<ChatSessionSummary>>(emptyList())
    val sessionsState: StateFlow<List<ChatSessionSummary>> = _sessions.asStateFlow()
    private val _activeSessionId = MutableStateFlow("")
    val activeSessionId: StateFlow<String> = _activeSessionId.asStateFlow()

    private val userMessageListeners = CopyOnWriteArrayList<() -> Unit>()
    private val agentStateListeners = CopyOnWriteArrayList<() -> Unit>()

    // Execution state reported by the Mac-side bridge through action=status.
    private val activeWaiters = AtomicInteger(0)
    @Volatile private var lastWaitAtMs = 0L
    @Volatile private var agentWorking = false
    @Volatile private var agentWorkingSinceMs = 0L
    @Volatile private var agentHeartbeatMs = 0L

    data class AgentStatus(
        val working: Boolean,
        val workingSinceMs: Long,
        val lastHeartbeatMs: Long,
        val activeWaiters: Int,
        val lastWaitAtMs: Long
    )

    @Volatile
    private var appContext: Context? = null

    fun init(context: Context) {
        if (appContext != null) return
        synchronized(lock) {
            if (appContext != null) return
            appContext = context.applicationContext
            loadLocked()
        }
    }

    // ------------------------------------------------------------ sessions

    fun createSession(title: String = ""): String {
        synchronized(lock) {
            val current = activeSession()
            if (current != null && current.messages.isEmpty() && title.isBlank()) {
                return current.id
            }
            val now = System.currentTimeMillis()
            val session = ChatSession(
                id = "s_${now}_${nextId.getAndIncrement()}",
                title = title.trim(),
                createdAt = now,
                updatedAt = now
            )
            sessions.add(session)
            while (sessions.size > MAX_SESSIONS) {
                val victim = sessions.filter { it.id != activeId }.minByOrNull { it.updatedAt }
                    ?: sessions.first()
                sessions.remove(victim)
            }
            activeId = session.id
            messages = session.messages
            streamingMsgId = -1L
            stepsMsgId = -1L
            persistLocked()
            emitLocked()
            return session.id
        }
    }

    fun switchSession(id: String): Boolean {
        synchronized(lock) {
            val session = sessions.firstOrNull { it.id == id } ?: return false
            activeId = session.id
            messages = session.messages
            streamingMsgId = -1L
            stepsMsgId = -1L
            persistLocked()
            emitLocked()
            return true
        }
    }

    /**
     * Backend detected context rotation (topic/idle/turns/chars). If the current
     * user message is already appended to the active session, move it (and any
     * following messages) into a fresh local session automatically so the
     * Message drawer splits conversations like DeepSeek/Kimi.
     */
    fun splitActiveSessionOnContextReset(reason: String = ""): Boolean {
        if (reason !in setOf("topic", "idle", "turns", "chars")) return false
        synchronized(lock) {
            val old = activeSession() ?: return false
            val lastUserIdx = old.messages.indexOfLast { it.role == ROLE_USER }
            if (lastUserIdx <= 0) return false
            val moved = old.messages.subList(lastUserIdx, old.messages.size).toMutableList()
            val firstUser = moved.firstOrNull { it.role == ROLE_USER }?.text.orEmpty()
            val now = System.currentTimeMillis()
            old.messages.subList(lastUserIdx, old.messages.size).clear()
            old.updatedAt = now
            val session = ChatSession(
                id = "s_${now}_${nextId.getAndIncrement()}",
                title = firstUser.lineSequence().firstOrNull()?.trim()
                    ?.take(MAX_TITLE_CHARS).orEmpty(),
                createdAt = now,
                updatedAt = now,
                bridgeSessionId = old.bridgeSessionId,
                messages = moved
            )
            sessions.add(session)
            while (sessions.size > MAX_SESSIONS) {
                val victim = sessions.filter { it.id != session.id }.minByOrNull { it.updatedAt }
                    ?: break
                sessions.remove(victim)
            }
            activeId = session.id
            messages = session.messages
            streamingMsgId = -1L
            stepsMsgId = -1L
            persistLocked()
            emitLocked()
            return true
        }
    }

    /** 切换角色后：当前空会话清掉旧 bridge 绑定；有消息就新开一个本地会话（各自独立对话与人格）。 */
    fun startSessionForCharacter(): String {
        synchronized(lock) {
            val current = activeSession()
            if (current != null && current.messages.isEmpty()) {
                current.bridgeSessionId = ""
                persistLocked()
                emitLocked()
                return current.id
            }
            return createSession("")
        }
    }

    fun activeBridgeSessionId(): String = synchronized(lock) {
        activeSession()?.bridgeSessionId.orEmpty()
    }

    fun setActiveBridgeSessionId(id: String) {
        synchronized(lock) {
            val session = activeSession() ?: return
            session.bridgeSessionId = id.trim()
            persistLocked()
        }
    }

    fun renameSession(id: String, title: String) {
        synchronized(lock) {
            val session = sessions.firstOrNull { it.id == id } ?: return
            session.title = title.trim()
            persistLocked()
            emitLocked()
        }
    }

    private fun activeSession(): ChatSession? = sessions.firstOrNull { it.id == activeId }

    // ------------------------------------------------------------ messages

    fun sendUser(text: String, source: String = "text"): ChatMessage? {
        val trimmed = text.trim()
        if (trimmed.isEmpty()) return null
        val message = append(ROLE_USER, trimmed, source)
        synchronized(lock) {
            val session = activeSession()
            if (session != null && session.title.isBlank() && message != null) {
                session.title = trimmed.lineSequence().firstOrNull()?.trim()
                    ?.take(MAX_TITLE_CHARS).orEmpty()
                persistLocked()
                emitLocked()
            }
        }
        userMessageListeners.forEach { it() }
        return message
    }

    fun sendAgent(text: String, source: String = "agent"): ChatMessage? {
        val trimmed = text.trim()
        if (trimmed.isEmpty()) return null
        return append(ROLE_AGENT, trimmed, source.ifBlank { "agent" })
    }

    /** 展开/折叠用的执行过程气泡：同一轮工具调用聚合成一条 ROLE_STEPS 消息（UI 折叠显示）。 */
    fun appendToolStep(label: String) {
        val safe = label.trim().ifEmpty { return }
        synchronized(lock) {
            val index = messages.indexOfFirst { it.id == stepsMsgId }
            if (index >= 0) {
                val cur = messages[index]
                val nextText = if (cur.text.lines().lastOrNull() == safe) cur.text else (cur.text + "\n" + safe).trim()
                messages[index] = cur.copy(text = nextText)
            } else {
                val message = ChatMessage(
                    id = nextId.getAndIncrement(),
                    role = ROLE_STEPS,
                    text = safe,
                    source = "tool",
                    timestamp = System.currentTimeMillis()
                )
                messages.add(message)
                stepsMsgId = message.id
            }
            trimAndTouchLocked()
            persistLocked()
            emitLocked()
        }
    }

    fun history(limit: Int): List<ChatMessage> = synchronized(lock) {
        messages.takeLast(limit.coerceIn(1, MAX_MESSAGES))
    }

    fun lastId(): Long = synchronized(lock) { messages.lastOrNull()?.id ?: 0L }

    /**
     * The bridge reports "working" when it starts handling a message and sends
     * "heartbeat" while the agent runs, so the bubble can tell "still executing"
     * apart from "bridge is gone / network is down".
     */
    fun setAgentState(state: String) {
        val now = System.currentTimeMillis()
        val changed = synchronized(lock) {
            when (state) {
                "working" -> {
                    val wasWorking = agentWorking
                    if (!wasWorking) agentWorkingSinceMs = now
                    agentWorking = true
                    agentHeartbeatMs = now
                    !wasWorking
                }
                "heartbeat" -> {
                    if (agentWorking) agentHeartbeatMs = now
                    false
                }
                "idle" -> {
                    val wasWorking = agentWorking
                    agentWorking = false
                    agentHeartbeatMs = now
                    wasWorking
                }
                else -> false
            }
        }
        if (changed) agentStateListeners.forEach { it() }
    }

    fun agentStatus(): AgentStatus = synchronized(lock) {
        AgentStatus(
            working = agentWorking,
            workingSinceMs = agentWorkingSinceMs,
            lastHeartbeatMs = agentHeartbeatMs,
            activeWaiters = activeWaiters.get(),
            lastWaitAtMs = lastWaitAtMs
        )
    }

    fun addAgentStateListener(listener: () -> Unit) {
        agentStateListeners.add(listener)
    }

    fun removeAgentStateListener(listener: () -> Unit) {
        agentStateListeners.remove(listener)
    }

    /**
     * Appends [delta] onto the in-flight agent message, creating it on first
     * use. Used by NijiBridge while streaming a reply.
     */
    fun streamAgent(delta: String) {
        if (delta.isEmpty()) return
        synchronized(lock) {
            val index = messages.indexOfFirst { it.id == streamingMsgId }
            if (index >= 0) {
                val current = messages[index]
                messages[index] = current.copy(text = current.text + delta)
            } else {
                val message = ChatMessage(
                    id = nextId.getAndIncrement(),
                    role = ROLE_AGENT,
                    text = delta,
                    source = "niji",
                    timestamp = System.currentTimeMillis()
                )
                messages.add(message)
                streamingMsgId = message.id
            }
            trimAndTouchLocked()
            persistLocked()
            emitLocked()
        }
    }

    /** Replaces the streamed text with the final reply and ends the stream. */
    fun endAgentStream(finalText: String?) {
        synchronized(lock) {
            val index = messages.indexOfFirst { it.id == streamingMsgId }
            if (index >= 0) {
                if (!finalText.isNullOrBlank()) {
                    messages[index] = messages[index].copy(text = finalText)
                }
                activeSession()?.let { it.updatedAt = System.currentTimeMillis() }
                persistLocked()
                emitLocked()
            }
            streamingMsgId = -1L
            stepsMsgId = -1L
        }
    }

    fun clear() {
        streamingMsgId = -1L
        stepsMsgId = -1L
        synchronized(lock) {
            messages.clear()
            activeSession()?.let { it.updatedAt = System.currentTimeMillis() }
            persistLocked()
            emitLocked()
        }
    }

    fun feedbackFor(id: Long): String? = synchronized(lock) { feedback[id] }

    fun setFeedback(id: Long, rating: String?) {
        synchronized(lock) {
            if (rating == null) feedback.remove(id) else feedback[id] = rating
            persistFeedbackLocked()
        }
    }

    private fun persistFeedbackLocked() {
        val context = appContext ?: return
        val obj = JSONObject()
        feedback.forEach { (k, v) -> obj.put(k.toString(), v) }
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit().putString(KEY_FEEDBACK, obj.toString()).apply()
    }

    /**
     * Suspends until at least one user message newer than [sinceId] exists or
     * [timeoutMs] elapses. Returns every matching user message.
     */
    suspend fun awaitUserMessages(sinceId: Long, timeoutMs: Long): List<ChatMessage> {
        fun pending() = synchronized(lock) {
            messages.filter { it.id > sinceId && it.role == ROLE_USER }
        }

        if (pending().isNotEmpty()) return pending()

        val signal = CompletableDeferred<Unit>()
        val listener: () -> Unit = { signal.complete(Unit) }
        userMessageListeners.add(listener)
        activeWaiters.incrementAndGet()
        lastWaitAtMs = System.currentTimeMillis()
        try {
            if (pending().isNotEmpty()) signal.complete(Unit)
            withTimeoutOrNull(timeoutMs.coerceAtLeast(1L)) { signal.await() }
        } finally {
            activeWaiters.decrementAndGet()
            lastWaitAtMs = System.currentTimeMillis()
            userMessageListeners.remove(listener)
        }
        return pending()
    }

    private fun append(role: String, text: String, source: String): ChatMessage? {
        synchronized(lock) {
            val session = activeSession() ?: return null
            val message = ChatMessage(
                id = nextId.getAndIncrement(),
                role = role,
                text = text,
                source = source,
                timestamp = System.currentTimeMillis()
            )
            messages.add(message)
            trimAndTouchLocked()
            persistLocked()
            emitLocked()
            return message
        }
    }

    private fun trimAndTouchLocked() {
        while (messages.size > MAX_MESSAGES) {
            messages.removeAt(0)
        }
        activeSession()?.let { it.updatedAt = System.currentTimeMillis() }
    }

    private fun sessionTitle(session: ChatSession): String {
        if (session.title.isNotBlank()) return session.title
        val firstUser = session.messages.firstOrNull { it.role == ROLE_USER }?.text.orEmpty()
        val firstLine = firstUser.lineSequence().firstOrNull()?.trim().orEmpty()
        return firstLine.take(MAX_TITLE_CHARS).ifBlank { DEFAULT_TITLE }
    }

    private fun summariesLocked(): List<ChatSessionSummary> =
        sessions.sortedByDescending { it.updatedAt }.map { s ->
            val preview = s.messages.lastOrNull { it.role != ROLE_STEPS }?.text
                ?.replace('\n', ' ')?.take(60).orEmpty()
            ChatSessionSummary(
                id = s.id,
                title = sessionTitle(s),
                updatedAt = s.updatedAt,
                messageCount = s.messages.count { it.role != ROLE_STEPS },
                preview = preview
            )
        }

    private fun emitLocked() {
        _state.value = messages.toList()
        _activeSessionId.value = activeId
        _sessions.value = summariesLocked()
    }

    private fun persistLocked() {
        val context = appContext ?: return
        val arr = JSONArray()
        sessions.forEach { s ->
            val obj = JSONObject().apply {
                put("id", s.id)
                put("title", s.title)
                put("created_at", s.createdAt)
                put("updated_at", s.updatedAt)
                put("bridge_session_id", s.bridgeSessionId)
                val msgs = JSONArray()
                s.messages.forEach { msgs.put(it.toJson()) }
                put("messages", msgs)
            }
            arr.put(obj)
        }
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putString(KEY_SESSIONS, arr.toString())
            .putString(KEY_ACTIVE_SESSION, activeId)
            .apply()
    }

    private fun loadLocked() {
        val context = appContext ?: return
        val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        runCatching {
            val fbRaw = prefs.getString(KEY_FEEDBACK, null)
            if (!fbRaw.isNullOrBlank()) {
                val obj = JSONObject(fbRaw)
                obj.keys().forEach { key ->
                    val id = key.toLongOrNull()
                    val v = obj.optString(key)
                    if (id != null && (v == "up" || v == "down")) feedback[id] = v
                }
            }
        }
        val rawSessions = prefs.getString(KEY_SESSIONS, null)
        if (!rawSessions.isNullOrBlank()) {
            runCatching {
                val arr = JSONArray(rawSessions)
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    val session = ChatSession(
                        id = o.optString("id").ifBlank { "s_${System.currentTimeMillis()}_$i" },
                        title = o.optString("title"),
                        createdAt = o.optLong("created_at", System.currentTimeMillis()),
                        updatedAt = o.optLong("updated_at", System.currentTimeMillis()),
                        bridgeSessionId = o.optString("bridge_session_id", "")
                    )
                    val msgs = o.optJSONArray("messages")
                    if (msgs != null) {
                        for (j in 0 until msgs.length()) {
                            val m = ChatMessage.fromJson(msgs.getJSONObject(j))
                            if (m.text.isNotBlank()) session.messages.add(m)
                        }
                    }
                    sessions.add(session)
                }
            }
        }
        if (sessions.isEmpty()) {
            // Migrate legacy single-session history.
            val legacy = mutableListOf<ChatMessage>()
            val raw = prefs.getString(KEY_HISTORY, null)
            if (!raw.isNullOrBlank()) {
                runCatching {
                    val array = JSONArray(raw)
                    for (index in 0 until array.length()) {
                        val item = array.getJSONObject(index)
                        val text = item.optString("text")
                        if (text.isBlank()) continue
                        legacy.add(ChatMessage.fromJson(item))
                    }
                }
            }
            val now = System.currentTimeMillis()
            val createdAt = legacy.firstOrNull()?.timestamp ?: now
            val updatedAt = legacy.lastOrNull()?.timestamp ?: now
            val bridgeId = runCatching {
                context.getSharedPreferences("pocket_mcp_prefs", Context.MODE_PRIVATE)
                    .getString("niji_bridge_session", "").orEmpty()
            }.getOrDefault("")
            val session = ChatSession(
                id = "s_${now}_0",
                title = "",
                createdAt = createdAt,
                updatedAt = updatedAt,
                bridgeSessionId = bridgeId,
                messages = legacy
            )
            sessions.add(session)
        }
        if (sessions.size > 1) {
            val nonEmpty = sessions.filter { it.messages.isNotEmpty() }
            if (nonEmpty.isNotEmpty()) {
                sessions.clear()
                sessions.addAll(nonEmpty)
            }
        }
        val savedActive = prefs.getString(KEY_ACTIVE_SESSION, null).orEmpty()
        activeId = sessions.firstOrNull { it.id == savedActive }?.id
            ?: sessions.maxByOrNull { it.updatedAt }?.id
            ?: sessions.first().id
        messages = activeSession()?.messages ?: mutableListOf()
        val maxId = sessions.flatMap { it.messages }.maxOfOrNull { it.id } ?: 0L
        if (nextId.get() <= maxId) nextId.set(maxId + 1)
        emitLocked()
    }
}
