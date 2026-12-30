package com.pocketmcp.tools

import android.content.Context
import com.pocketmcp.bubble.ChatHub
import com.pocketmcp.server.McpToolCallResult
import com.pocketmcp.server.McpToolHandler
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject

/**
 * Bridge between the phone's floating bubble and the controlling agent.
 *
 * Typical agent loop:
 *   1. call action=history once to learn last_id
 *   2. call action=wait since_id=<last_id> (long-poll, up to 55s)
 *   3. answer with action=reply text="..."
 */
class BubbleChatTool : McpToolHandler {
    override val name = "bubble_chat"
    override val description =
        "Two-way chat with the phone's floating bubble. action=wait long-polls up to 55s " +
            "for new user messages typed or dictated on the bubble; action=reply posts the " +
            "agent's answer so it appears in the bubble; action=history lists recent messages; " +
            "action=status reports whether the agent is working so the bubble can show progress."

    override val inputSchema: JsonObject = buildJsonObject {
        put("type", "object")
        putJsonObject("properties") {
            putJsonObject("action") {
                put("type", "string")
                put("description", "One of: wait, history, reply, status, clear. Default: wait.")
            }
            putJsonObject("state") {
                put("type", "string")
                put("description", "For action=status: working, heartbeat, or idle.")
            }
            putJsonObject("since_id") {
                put("type", "integer")
                put("description", "For action=wait: only return user messages with id greater than this.")
            }
            putJsonObject("timeout_seconds") {
                put("type", "integer")
                put("description", "For action=wait: how long to wait, 1-55 seconds (default 25).")
            }
            putJsonObject("limit") {
                put("type", "integer")
                put("description", "For action=history: maximum messages to return (default 20).")
            }
            putJsonObject("text") {
                put("type", "string")
                put("description", "For action=reply: the message to show in the bubble.")
            }
            putJsonObject("source") {
                put("type", "string")
                put("description", "Optional reply source for action=reply: agent (Niji proactive, default) or queue (status log).")
            }
        }
    }

    override suspend fun execute(args: JsonObject?, context: Context): McpToolCallResult {
        ChatHub.init(context)
        val action = (argString(args, "action") ?: "wait").trim().lowercase()

        return when (action) {
            "wait" -> {
                val sinceId = argString(args, "since_id")?.toLongOrNull() ?: 0L
                val timeoutSeconds = (argInt(args, "timeout_seconds") ?: 25).coerceIn(1, 55)
                val received = ChatHub.awaitUserMessages(sinceId, timeoutSeconds * 1_000L)
                resultJson(
                    buildJsonObject {
                        put("action", "wait")
                        put("timed_out", received.isEmpty())
                        put("last_id", ChatHub.lastId())
                        put("messages", buildJsonArray {
                            received.forEach { message ->
                                add(buildJsonObject {
                                    put("id", message.id)
                                    put("text", message.text)
                                    put("source", message.source)
                                    put("timestamp", message.timestamp)
                                })
                            }
                        })
                    }
                )
            }

            "history" -> {
                val limit = (argInt(args, "limit") ?: 20).coerceIn(1, 200)
                resultJson(
                    buildJsonObject {
                        put("action", "history")
                        put("last_id", ChatHub.lastId())
                        put("messages", buildJsonArray {
                            ChatHub.history(limit).forEach { message ->
                                add(buildJsonObject {
                                    put("id", message.id)
                                    put("role", message.role)
                                    put("text", message.text)
                                    put("source", message.source)
                                    put("timestamp", message.timestamp)
                                })
                            }
                        })
                    }
                )
            }

            "reply" -> {
                val text = argString(args, "text")
                val source = (argString(args, "source") ?: "agent").trim().lowercase()
                val message = ChatHub.sendAgent(text.orEmpty(), source)
                    ?: return resultError("text is required for action=reply")
                resultJson(
                    buildJsonObject {
                        put("action", "reply")
                        put("id", message.id)
                        put("delivered", true)
                    }
                )
            }

            "status" -> {
                val state = (argString(args, "state") ?: "").trim().lowercase()
                if (state != "working" && state != "heartbeat" && state != "idle") {
                    return resultError("state is required for action=status: working, heartbeat, or idle")
                }
                ChatHub.setAgentState(state)
                resultJson(
                    buildJsonObject {
                        put("action", "status")
                        put("state", state)
                    }
                )
            }

            "clear" -> {
                ChatHub.clear()
                resultJson(
                    buildJsonObject {
                        put("action", "clear")
                        put("cleared", true)
                    }
                )
            }

            else -> resultError("Invalid action '$action'. Use wait, history, reply, status, or clear.")
        }
    }
}
