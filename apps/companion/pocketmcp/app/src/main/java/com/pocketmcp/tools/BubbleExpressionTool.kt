package com.pocketmcp.tools

import android.content.Context
import com.pocketmcp.bubble.BubbleOverlayService
import com.pocketmcp.server.McpToolCallResult
import com.pocketmcp.server.McpToolHandler
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject

/** Agent 控制 Niji 悬浮气泡表情（7 态：default/happy/thinking/surprised/sleepy/wink/pout）。 */
class BubbleExpressionTool : McpToolHandler {
    override val name = "bubble_expression"
    override val description =
        "Set the expression of the Niji floating bubble (emotion). " +
        "Options: default, happy, thinking, surprised, sleepy, wink, pout."
    override val inputSchema: JsonObject = buildJsonObject {
        put("type", "object")
        putJsonObject("properties") {
            putJsonObject("expression") {
                put("type", "string")
                put("description", "default|happy|thinking|surprised|sleepy|wink|pout")
                put("enum", buildJsonArray {
                    for (e in BubbleOverlayService.EXPRESSIONS) add(JsonPrimitive(e))
                })
            }
        }
        put("required", buildJsonArray { add(JsonPrimitive("expression")) })
    }

    override suspend fun execute(args: JsonObject?, context: Context): McpToolCallResult {
        val expr = (argString(args, "expression") ?: "").trim().lowercase()
        if (expr.isEmpty()) {
            return resultError("Missing 'expression'. One of: ${BubbleOverlayService.EXPRESSIONS.joinToString("/")}")
        }
        return if (BubbleOverlayService.setExpressionByName(expr)) {
            resultText("Niji bubble expression set to '$expr'.")
        } else {
            resultError(
                "Cannot set expression '$expr' (invalid name or Niji bubble service not running). " +
                        "Valid: ${BubbleOverlayService.EXPRESSIONS.joinToString("/")}"
            )
        }
    }
}
