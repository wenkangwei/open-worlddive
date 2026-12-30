package com.pocketmcp.tools

import android.content.Context
import com.pocketmcp.accessibility.PhoneAccessibilityService
import com.pocketmcp.server.McpToolCallResult
import com.pocketmcp.server.McpToolHandler
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray

class WorkflowAutomationTool : McpToolHandler {
    override val name = "workflow_automation"
    override val description = "Execute complex automation workflows with multiple steps. Supports app launching, searching, tapping, and waiting with intelligent verification."
    
    override val inputSchema: JsonObject = buildJsonObject {
        put("type", "object")
        putJsonObject("properties") {
            putJsonObject("workflow_name") {
                put("type", "string")
                put("description", "Name of the workflow to execute.")
            }
            putJsonObject("steps") {
                put("type", "array")
                put("description", "Array of workflow steps to execute.")
                putJsonObject("items") {
                    put("type", "object")
                    putJsonObject("properties") {
                        putJsonObject("action") {
                            put("type", "string")
                            put("description", "Action type: launch_app, search, tap, wait, swipe, type.")
                        }
                        putJsonObject("parameters") {
                            put("type", "object")
                            put("description", "Action-specific parameters.")
                        }
                        putJsonObject("verification") {
                            put("type", "object")
                            put("description", "Verification settings for this step.")
                        }
                    }
                }
            }
            putJsonObject("continue_on_error") {
                put("type", "boolean")
                put("description", "Continue workflow even if a step fails (default: false).")
            }
            putJsonObject("timeout_ms") {
                put("type", "integer")
                put("description", "Overall workflow timeout in milliseconds (default: 30000).")
            }
        }
        put(
            "required",
            buildJsonArray {
                add(JsonPrimitive("workflow_name"))
                add(JsonPrimitive("steps"))
            }
        )
    }

    override suspend fun execute(args: JsonObject?, context: Context): McpToolCallResult {
        if (!PhoneAccessibilityService.isEnabled()) {
            return resultError(
                "workflow_automation requires accessibility service. Enable PocketMCP Accessibility Service."
            )
        }

        val workflowName = argString(args, "workflow_name") 
            ?: return resultError("workflow_name is required")
        val steps = argJsonArray(args, "steps")
            ?: return resultError("steps array is required")
        val continueOnError = argBoolean(args, "continue_on_error") ?: false
        val overallTimeoutMs = (argInt(args, "timeout_ms") ?: 30000).toLong()

        val results = mutableListOf<JsonObject>()
        val startTime = System.currentTimeMillis()
        var workflowSuccess = true

        for ((index, stepElement) in steps.withIndex()) {
            if (System.currentTimeMillis() - startTime > overallTimeoutMs) {
                workflowSuccess = false
                results.add(buildJsonObject {
                    put("step_index", index)
                    put("success", false)
                    put("error", "Workflow timeout exceeded")
                })
                break
            }

            val step = stepElement as? JsonObject
            if (step == null) {
                workflowSuccess = false
                results.add(buildJsonObject {
                    put("step_index", index)
                    put("success", false)
                    put("error", "Invalid step format")
                })
                if (!continueOnError) {
                    break
                } else {
                    continue
                }
            }

            val stepResult = executeWorkflowStep(step, index, context)
            results.add(stepResult)

            val stepSuccess = stepResult["success"]?.toString()?.toBooleanStrictOrNull() ?: false
            if (!stepSuccess) {
                workflowSuccess = false
                if (!continueOnError) break
            }

            // Brief delay between steps for stability
            delay(500)
        }

        val payload = buildJsonObject {
            put("workflow_name", workflowName)
            put("success", workflowSuccess)
            put("total_steps", steps.size)
            put("completed_steps", results.size)
            put("duration_ms", System.currentTimeMillis() - startTime)
            put("continue_on_error", continueOnError)
            put("results", buildJsonArray {
                results.forEach { add(it) }
            })
        }

        return resultJson(payload)
    }

    private suspend fun executeWorkflowStep(step: JsonObject, stepIndex: Int, context: Context): JsonObject {
        val action = argString(step, "action")?.trim()?.lowercase()
            ?: return buildStepError(stepIndex, "action is required")
        val parameters = argJsonObject(step, "parameters") ?: buildJsonObject {}
        val verification = argJsonObject(step, "verification") ?: buildJsonObject {}

        return try {
            when (action) {
                "launch_app" -> executeLaunchStep(parameters, stepIndex, context, verification)
                "search" -> executeSearchStep(parameters, stepIndex, context, verification)
                "tap" -> executeTapStep(parameters, stepIndex, verification)
                "wait" -> executeWaitStep(parameters, stepIndex, verification)
                "swipe" -> executeSwipeStep(parameters, stepIndex, verification)
                "type" -> executeTypeStep(parameters, stepIndex, context, verification)
                else -> buildStepError(stepIndex, "Unknown action: $action")
            }
        } catch (error: Exception) {
            buildStepError(stepIndex, "Step execution failed: ${error.message}")
        }
    }

    private suspend fun executeLaunchStep(
        params: JsonObject, 
        stepIndex: Int, 
        context: Context,
        verification: JsonObject
    ): JsonObject {
        val appName = argString(params, "app_name")?.trim()
        val packageName = argString(params, "package_name")?.trim()
        val verifyLaunch = argBoolean(verification, "verify") ?: true
        val timeoutMs = (argInt(verification, "timeout_ms") ?: 8000).toLong()

        if (appName.isNullOrBlank() && packageName.isNullOrBlank()) {
            return buildStepError(stepIndex, "app_name or package_name required")
        }

        val apps = getLaunchableApps(context)
        val resolved = resolveLaunchableApp(
            apps = apps,
            packageNameArg = packageName.orEmpty(),
            appNameArg = appName.orEmpty()
        )
        val matched = resolved.match
            ?: return buildStepError(stepIndex, "App not found: ${appName ?: packageName}")

        return try {
            val launchIntent = context.packageManager
                .getLaunchIntentForPackage(matched.packageName)
                ?.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
                ?: return buildStepError(stepIndex, "Cannot launch app: ${matched.packageName}")

            context.startActivity(launchIntent)

            var launchVerified = false
            if (verifyLaunch && PhoneAccessibilityService.isEnabled()) {
                launchVerified = waitForForegroundPackage(setOf(matched.packageName), timeoutMs) != null
            }

            buildJsonObject {
                put("step_index", stepIndex)
                put("action", "launch_app")
                put("success", true)
                put("app_name", matched.appName)
                put("package_name", matched.packageName)
                put("launch_verified", launchVerified)
            }
        } catch (error: Exception) {
            buildStepError(stepIndex, "Launch failed: ${error.message}")
        }
    }

    private suspend fun executeSearchStep(
        params: JsonObject,
        stepIndex: Int,
        context: Context,
        verification: JsonObject
    ): JsonObject {
        val query = argString(params, "query")?.trim()
            ?: return buildStepError(stepIndex, "query required")
        val appName = argString(params, "app_name")?.trim()
        val packageName = argString(params, "package_name")?.trim()

        // Launch app if specified
        if (!appName.isNullOrBlank() || !packageName.isNullOrBlank()) {
            val launchResult = executeLaunchStep(
                buildJsonObject {
                    put("app_name", appName ?: "")
                    put("package_name", packageName ?: "")
                },
                stepIndex,
                context,
                verification
            )
            if (!(launchResult["success"]?.toString()?.toBooleanStrictOrNull() ?: false)) {
                return launchResult
            }
            delay(2000) // Wait for app to fully load
        }

        // Execute search using search_screen tool logic
        return try {
            val expectedPkg = packageName?.takeIf { it.isNotBlank() }
                ?: PhoneAccessibilityService.captureScreenSnapshot(5)?.packageName.orEmpty()
            if (expectedPkg.isBlank()) {
                return buildStepError(stepIndex, "Cannot resolve foreground package for search")
            }
            val searchResult = runUiSearchQuery(
                UiSearchRequest(
                    query = query,
                    expectedPackage = expectedPkg,
                    searchTriggerHints = listOf("search", "find", "look"),
                    searchInputIdHints = listOf("search", "query", "input"),
                    dismissHints = listOf("close", "dismiss", "cancel"),
                    submitHints = listOf("search", "go", "submit"),
                    closePopups = true,
                    submitSearch = true,
                    maxAttempts = 5
                )
            )

            buildJsonObject {
                put("step_index", stepIndex)
                put("action", "search")
                put("success", searchResult.success)
                put("query", query)
                put("typed", searchResult.typed)
                put("input_found", searchResult.inputFound)
                put("submitted", searchResult.submitted)
                if (!searchResult.success) {
                    put("error", searchResult.error)
                }
            }
        } catch (error: Exception) {
            buildStepError(stepIndex, "Search failed: ${error.message}")
        }
    }

    private suspend fun executeTapStep(
        params: JsonObject,
        stepIndex: Int,
        verification: JsonObject
    ): JsonObject {
        val text = argString(params, "text")?.trim()
        val contentDescription = argString(params, "content_description")?.trim()
        val x = argInt(params, "x")
        val y = argInt(params, "y")

        return try {
            val success = when {
                !text.isNullOrBlank() -> {
                    val result = PhoneAccessibilityService.tapVisibleNodeByText(text, false, 1)
                    result.success
                }
                !contentDescription.isNullOrBlank() -> {
                    val result = PhoneAccessibilityService.tapVisibleNodeByText(contentDescription, false, 1)
                    result.success
                }
                x != null && y != null -> PhoneAccessibilityService.runTap(x, y, 80L)
                else -> return buildStepError(stepIndex, "text, content_description, or coordinates required")
            }

            buildJsonObject {
                put("step_index", stepIndex)
                put("action", "tap")
                put("success", success)
                put("target", text ?: contentDescription ?: "${x},${y}")
            }
        } catch (error: Exception) {
            buildStepError(stepIndex, "Tap failed: ${error.message}")
        }
    }

    private suspend fun executeWaitStep(
        params: JsonObject,
        stepIndex: Int,
        verification: JsonObject
    ): JsonObject {
        val durationMs = (argInt(params, "duration_ms") ?: 1000).toLong()
        val waitForText = argString(params, "wait_for_text")?.trim()
        val timeoutMs = (argInt(params, "timeout_ms") ?: 5000).toLong()

        return try {
            if (!waitForText.isNullOrBlank()) {
                // Wait for specific text to appear
                val startTime = System.currentTimeMillis()
                var textFound = false
                
                while (System.currentTimeMillis() - startTime < timeoutMs) {
                    val snapshot = PhoneAccessibilityService.captureScreenSnapshot(100)
                    if (snapshot != null && snapshotContainsText(snapshot, waitForText)) {
                        textFound = true
                        break
                    }
                    delay(200)
                }
                
                buildJsonObject {
                    put("step_index", stepIndex)
                    put("action", "wait")
                    put("success", textFound)
                    put("wait_type", "text_appeared")
                    put("target_text", waitForText)
                    put("duration_ms", System.currentTimeMillis() - startTime)
                }
            } else {
                // Simple duration wait
                delay(durationMs)
                buildJsonObject {
                    put("step_index", stepIndex)
                    put("action", "wait")
                    put("success", true)
                    put("wait_type", "duration")
                    put("duration_ms", durationMs)
                }
            }
        } catch (error: Exception) {
            buildStepError(stepIndex, "Wait failed: ${error.message}")
        }
    }

    private suspend fun executeSwipeStep(
        params: JsonObject,
        stepIndex: Int,
        verification: JsonObject
    ): JsonObject {
        val direction = argString(params, "direction")?.trim()?.lowercase()
            ?: return buildStepError(stepIndex, "direction required")
        val duration = (argInt(params, "duration_ms") ?: 500).toLong()

        return try {
            val success = when (direction) {
                "up" -> PhoneAccessibilityService.runGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_RECENTS)
                "down" -> PhoneAccessibilityService.runGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_NOTIFICATIONS)
                "left" -> performSwipeGesture(0.8f, 0.5f, 0.2f, 0.5f, duration)
                "right" -> performSwipeGesture(0.2f, 0.5f, 0.8f, 0.5f, duration)
                else -> return buildStepError(stepIndex, "Invalid direction: $direction")
            }

            buildJsonObject {
                put("step_index", stepIndex)
                put("action", "swipe")
                put("success", success)
                put("direction", direction)
                put("duration_ms", duration)
            }
        } catch (error: Exception) {
            buildStepError(stepIndex, "Swipe failed: ${error.message}")
        }
    }

    private suspend fun performSwipeGesture(
        fromX: Float, fromY: Float, toX: Float, toY: Float, durationMs: Long
    ): Boolean {
        val direction = when {
            fromX > toX -> "left"
            fromX < toX -> "right"
            fromY > toY -> "up"
            else -> "down"
        }
        return PhoneAccessibilityService.runSwipe(direction, 0.6f, durationMs)
    }

    private suspend fun executeTypeStep(
        params: JsonObject,
        stepIndex: Int,
        context: Context,
        verification: JsonObject
    ): JsonObject {
        val text = argString(params, "text")?.trim()
            ?: return buildStepError(stepIndex, "text required")
        val targetHint = argString(params, "target_hint")?.trim()
        val clearFirst = argBoolean(params, "clear_first") ?: false

        return try {
            val success = typeTextViaAccessibility(context, text, targetHint, clearFirst)
            buildJsonObject {
                put("step_index", stepIndex)
                put("action", "type")
                put("success", success)
                put("text", text)
                put("target_hint", targetHint ?: "")
                put("clear_first", clearFirst)
            }
        } catch (error: Exception) {
            buildStepError(stepIndex, "Type failed: ${error.message}")
        }
    }

    private suspend fun typeTextViaAccessibility(
        context: Context,
        text: String,
        targetHint: String?,
        clearFirst: Boolean
    ): Boolean {
        val snapshot = PhoneAccessibilityService.captureScreenSnapshot(120) ?: return false

        val editableNodes = snapshot.nodes.filter { it.editable }
        val hintNode = if (!targetHint.isNullOrBlank()) {
            val q = targetHint.lowercase()
            (editableNodes + snapshot.nodes).firstOrNull { node ->
                val merged = "${node.text} ${node.contentDescription} ${node.hint}".lowercase()
                merged.contains(q)
            }
        } else null
        val targetNode = hintNode
            ?: editableNodes.firstOrNull { it.focused }
            ?: editableNodes.firstOrNull()
            ?: snapshot.nodes.firstOrNull { it.focused }

        if (targetNode == null) return false

        // Tap to focus the field
        val bounds = targetNode.bounds
        val tapped = PhoneAccessibilityService.runTap(bounds.centerX(), bounds.centerY(), 80L)
        if (!tapped) return false

        delay(300)

        val service = PhoneAccessibilityService.getInstance() ?: return false
        val root = service.rootInActiveWindow ?: return false

        // 优先当前焦点可编辑节点；找不到则取界面唯一的可编辑节点
        val focusedNode = findFocusedEditable(root)
            ?: findFirstEditable(root)
        if (focusedNode != null) {
            val ok = PhoneAccessibilityService.setTextOnNode(focusedNode, text)
            runCatching { focusedNode.recycle() }
            return ok
        }
        runCatching { root.recycle() }
        return false
    }

    private fun findFocusedEditable(root: android.view.accessibility.AccessibilityNodeInfo?): android.view.accessibility.AccessibilityNodeInfo? {
        if (root == null) return null
        if (root.isFocused && PhoneAccessibilityService.isEditableNode(root)) {
            return root
        }
        for (i in 0 until root.childCount) {
            val child = root.getChild(i)
            val found = findFocusedEditable(child)
            if (found != null) return found
            child?.recycle()
        }
        return null
    }

    private fun findFirstEditable(root: android.view.accessibility.AccessibilityNodeInfo?): android.view.accessibility.AccessibilityNodeInfo? {
        if (root == null) return null
        if (PhoneAccessibilityService.isEditableNode(root)) return root
        for (i in 0 until root.childCount) {
            val child = root.getChild(i)
            val found = findFirstEditable(child)
            if (found != null) return found
            child?.recycle()
        }
        return null
    }

    private fun buildStepError(stepIndex: Int, error: String): JsonObject {
        return buildJsonObject {
            put("step_index", stepIndex)
            put("success", false)
            put("error", error)
        }
    }

    // Helper functions needed from other tools
    private suspend fun waitForForegroundPackage(
        expectedPackages: Set<String>,
        timeoutMs: Long = 10_000L,
        pollMs: Long = 280L
    ): String? {
        val endAt = System.currentTimeMillis() + timeoutMs
        while (System.currentTimeMillis() < endAt) {
            val snapshot = PhoneAccessibilityService.captureScreenSnapshot(120)
            if (snapshot != null && snapshot.packageName in expectedPackages) {
                return snapshot.packageName
            }
            delay(pollMs)
        }
        return null
    }

    private fun snapshotContainsText(snapshot: com.pocketmcp.accessibility.ScreenSnapshot?, value: String): Boolean {
        if (snapshot == null) return false
        val searchValue = value.trim().lowercase()
        return snapshot.nodes.any { node ->
            val merged = "${node.text} ${node.contentDescription}".trim().lowercase()
            merged.contains(searchValue)
        }
    }

    // Helper functions for app launching
    private data class LaunchableApp(
        val packageName: String,
        val appName: String
    )

    private data class AppResolution(
        val match: LaunchableApp?,
        val suggestions: List<String>
    )

    private fun getLaunchableApps(context: Context): List<LaunchableApp> {
        val packageManager = context.packageManager
        val intent = android.content.Intent(android.content.Intent.ACTION_MAIN).apply {
            addCategory(android.content.Intent.CATEGORY_LAUNCHER)
        }
        
        return packageManager.queryIntentActivities(intent, 0)
            .map { resolveInfo ->
                val packageName = resolveInfo.activityInfo.packageName
                val appName = resolveInfo.loadLabel(packageManager).toString()
                LaunchableApp(packageName, appName)
            }
            .sortedBy { it.appName.lowercase() }
    }

    private fun resolveLaunchableApp(
        apps: List<LaunchableApp>,
        packageNameArg: String,
        appNameArg: String
    ): AppResolution {
        if (packageNameArg.isNotBlank()) {
            val exactPackage = apps.find { it.packageName.equals(packageNameArg, ignoreCase = true) }
            if (exactPackage != null) {
                return AppResolution(exactPackage, emptyList())
            }
        }

        if (appNameArg.isNotBlank()) {
            val exactName = apps.find { it.appName.equals(appNameArg, ignoreCase = true) }
            if (exactName != null) {
                return AppResolution(exactName, emptyList())
            }

            val containsName = apps.find { it.appName.contains(appNameArg, ignoreCase = true) }
            if (containsName != null) {
                return AppResolution(containsName, emptyList())
            }
        }

        val suggestions = apps
            .filter { app ->
                app.appName.contains(appNameArg, ignoreCase = true) ||
                app.packageName.contains(packageNameArg, ignoreCase = true)
            }
            .take(5)
            .map { it.appName }

        return AppResolution(null, suggestions)
    }
}
