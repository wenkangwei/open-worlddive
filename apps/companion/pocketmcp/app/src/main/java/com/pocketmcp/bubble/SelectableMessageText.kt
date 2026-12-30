package com.pocketmcp.bubble

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.hypot
import kotlin.math.min

/**
 * 自绘聊天气泡文本：在 Service 悬浮窗里不依赖系统 ActionMode，
 * 长按 -> 选中词并显示双指针手柄（可拖动）-> 由宿主弹出自定义小选项表
 * （全文复制 / 选中复制 / 引用 / 赞踩）。
 */
class SelectableMessageText(
    context: Context,
    private val fullText: String,
    private val maxWidthPx: Int,
    textSizePx: Float,
    textColor: Int,
    private val onSelectionStarted: (SelectableMessageText) -> Unit
) : View(context) {

    var onSelectionCleared: (() -> Unit)? = null

    private val density = resources.displayMetrics.density
    private val handlePad = (9f * density).toInt()
    private val handleRadius = 8f * density
    private val handleHitRadius = 32f * density
    private val touchSlop = ViewConfiguration.get(context).scaledTouchSlop.toFloat()

    private val textPaint = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
        textSize = textSizePx
        color = textColor
    }
    private val highlightPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0x664F7BFF
        style = Paint.Style.FILL
    }
    private val handlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xFF4F7BFF.toInt()
        style = Paint.Style.FILL
    }
    private val handleCorePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.WHITE
        style = Paint.Style.FILL
    }

    private var layout: StaticLayout? = null
    private var laidOut = false
    private var selStart = -1
    private var selEnd = -1
    private var selecting = false
    private var draggingHandle = 0 // 0 none, 1 start, 2 end
    private var downX = 0f
    private var downY = 0f

    private val longPressRunnable = Runnable {
        if (!selecting || true) {
            beginSelectionAt(downX, downY)
        }
    }

    init {
        setWillNotDraw(false)
        isClickable = true
        isLongClickable = true
        contentDescription = fullText
    }

    fun selectedText(): String {
        if (selStart < 0 || selEnd <= selStart) return ""
        val s = selStart.coerceIn(0, fullText.length)
        val e = selEnd.coerceIn(0, fullText.length)
        return if (e > s) fullText.substring(s, e) else ""
    }

    fun hasSelection(): Boolean = selecting && selStart >= 0 && selEnd > selStart

    fun clearSelection() {
        if (!selecting && selStart < 0 && selEnd < 0) return
        parent?.requestDisallowInterceptTouchEvent(false)
        selecting = false
        draggingHandle = 0
        selStart = -1
        selEnd = -1
        invalidate()
    }

    private fun ensureLayout(width: Int): StaticLayout {
        val safeW = width.coerceAtLeast(1)
        val existing = layout
        if (existing != null && existing.width == safeW) return existing
        val l = StaticLayout.Builder.obtain(fullText, 0, fullText.length, textPaint, safeW)
            .setAlignment(Layout.Alignment.ALIGN_NORMAL)
            .setIncludePad(false)
            .setLineSpacing(0f, 1.15f)
            .build()
        layout = l
        laidOut = true
        return l
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val specW = MeasureSpec.getSize(widthMeasureSpec)
        val targetW = if (specW > 0) minOf(maxWidthPx, specW) else maxWidthPx
        val l = ensureLayout(targetW)
        var maxLineWidth = 1f
        for (i in 0 until l.lineCount) {
            maxLineWidth = maxOf(maxLineWidth, l.getLineWidth(i))
        }
        val w = minOf(targetW.toFloat(), ceil(maxLineWidth).toFloat() + 1f).toInt().coerceAtLeast(1)
        val h = l.height + handlePad * 2
        setMeasuredDimension(w, h)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val l = layout ?: return
        if (selecting && selStart >= 0 && selEnd > selStart) {
            val path = Path()
            l.getSelectionPath(selStart, selEnd, path)
            canvas.save()
            canvas.translate(0f, handlePad.toFloat())
            canvas.drawPath(path, highlightPaint)
            canvas.restore()
        }
        canvas.save()
        canvas.translate(0f, handlePad.toFloat())
        l.draw(canvas)
        canvas.restore()
        if (selecting && selStart >= 0) {
            val (sx, sy) = handlePoint(selStart, true)
            val (ex, ey) = handlePoint(selEnd, false)
            canvas.drawCircle(sx, sy, handleRadius, handlePaint)
            canvas.drawCircle(sx, sy, handleRadius * 0.42f, handleCorePaint)
            canvas.drawCircle(ex, ey, handleRadius, handlePaint)
            canvas.drawCircle(ex, ey, handleRadius * 0.42f, handleCorePaint)
        }
    }

    private fun handlePoint(offset: Int, isStart: Boolean): Pair<Float, Float> {
        val l = layout ?: return 0f to 0f
        val off = offset.coerceIn(0, fullText.length)
        val line = if (l.lineCount == 0) 0 else l.getLineForOffset(off).coerceIn(0, l.lineCount - 1)
        val left = l.getLineLeft(line)
        val right = l.getLineRight(line)
        var x = l.getPrimaryHorizontal(off)
        if (x < left - 1f) x = left
        if (x > right + 1f) x = right
        val y = if (isStart) {
            handlePad + l.getLineTop(line)
        } else {
            handlePad + l.getLineBottom(line)
        }
        return x to y.toFloat()
    }

    private fun offsetAt(x: Float, y: Float): Int {
        val l = layout ?: return 0
        if (l.lineCount == 0) return 0
        val ly = (y - handlePad).toInt().coerceIn(0, (l.height - 1).coerceAtLeast(0))
        val line = l.getLineForVertical(ly).coerceIn(0, l.lineCount - 1)
        val left = l.getLineLeft(line)
        val right = l.getLineRight(line).coerceAtLeast(left)
        val cx = x.coerceIn(left, right)
        return l.getOffsetForHorizontal(line, cx).coerceIn(0, fullText.length)
    }

    private fun isCjk(c: Char): Boolean {
        val script = Character.UnicodeScript.of(c.code)
        return script == Character.UnicodeScript.HAN ||
            script == Character.UnicodeScript.HIRAGANA ||
            script == Character.UnicodeScript.KATAKANA ||
            script == Character.UnicodeScript.HANGUL
    }

    private fun isWordChar(c: Char): Boolean = c.isLetterOrDigit() || c == '_'

    private fun wordRangeAt(offset: Int): Pair<Int, Int> {
        val len = fullText.length
        if (len <= 0) return 0 to 0
        var idx = offset.coerceIn(0, len - 1)
        if (fullText[idx].isWhitespace()) return idx to (idx + 1)
        val ch = fullText[idx]
        if (isCjk(ch)) {
            var s = idx
            if (Character.isLowSurrogate(fullText[s]) && s > 0) s -= 1
            var e = min(len, idx + 1)
            if (s + 1 < len && Character.isHighSurrogate(fullText[s]) && Character.isLowSurrogate(fullText[s + 1])) {
                e = s + 2
            }
            return s to e
        }
        if (!isWordChar(ch)) return idx to min(len, idx + 1)
        var s = idx
        while (s > 0 && isWordChar(fullText[s - 1])) s--
        var e = idx + 1
        while (e < len && isWordChar(fullText[e])) e++
        return s to e
    }

    private fun beginSelectionAt(x: Float, y: Float) {
        parent?.requestDisallowInterceptTouchEvent(true)
        val off = offsetAt(x, y)
        val (s, e) = wordRangeAt(off)
        selStart = s
        selEnd = e
        selecting = true
        draggingHandle = 0
        performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
        invalidate()
        onSelectionStarted(this)
    }

    private fun updateDrag(x: Float, y: Float) {
        val off = offsetAt(x, y)
        if (draggingHandle == 1) {
            selStart = off.coerceIn(0, maxOf(0, selEnd))
        } else if (draggingHandle == 2) {
            selEnd = off.coerceIn(maxOf(0, selStart), fullText.length)
        }
        invalidate()
    }

    private fun distTo(x: Float, y: Float, p: Pair<Float, Float>): Float =
        hypot(x - p.first, y - p.second)

    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                downX = event.x
                downY = event.y
                if (selecting) {
                    val (sx, sy) = handlePoint(selStart, true)
                    val (ex, ey) = handlePoint(selEnd, false)
                    val ds = hypot(event.x - sx, event.y - sy)
                    val de = hypot(event.x - ex, event.y - ey)
                    val minD = minOf(ds, de)
                    if (minD <= handleHitRadius) {
                        draggingHandle = if (ds <= de) 1 else 2
                        parent?.requestDisallowInterceptTouchEvent(true)
                        removeCallbacks(longPressRunnable)
                        return true
                    }
                    // 点在文字区域内也优先允许拖选（不一定正好压在手柄圆心）
                    val l = layout
                    if (l != null && event.y >= handlePad - handleHitRadius &&
                        event.y <= handlePad + l.height + handleHitRadius) {
                        draggingHandle = if (ds <= de) 1 else 2
                        parent?.requestDisallowInterceptTouchEvent(true)
                        removeCallbacks(longPressRunnable)
                        return true
                    }
                    // 点在其他地方：退出选择并通知宿主关闭选项表
                    parent?.requestDisallowInterceptTouchEvent(false)
                    clearSelection()
                    onSelectionCleared?.invoke()
                }
                postDelayed(longPressRunnable, ViewConfiguration.getLongPressTimeout().toLong())
                return true
            }
            MotionEvent.ACTION_MOVE -> {
                if (draggingHandle != 0) {
                    parent?.requestDisallowInterceptTouchEvent(true)
                    updateDrag(event.x, event.y)
                    return true
                }
                if (abs(event.x - downX) > touchSlop || abs(event.y - downY) > touchSlop) {
                    removeCallbacks(longPressRunnable)
                }
                return true
            }
            MotionEvent.ACTION_UP -> {
                removeCallbacks(longPressRunnable)
                parent?.requestDisallowInterceptTouchEvent(false)
                if (draggingHandle != 0) {
                    draggingHandle = 0
                    return true
                }
                if (!selecting) {
                    performClick()
                }
                return true
            }
            MotionEvent.ACTION_CANCEL -> {
                removeCallbacks(longPressRunnable)
                parent?.requestDisallowInterceptTouchEvent(false)
                draggingHandle = 0
                return true
            }
        }
        return super.onTouchEvent(event)
    }

    override fun performClick(): Boolean {
        super.performClick()
        return true
    }

    override fun onDetachedFromWindow() {
        removeCallbacks(longPressRunnable)
        super.onDetachedFromWindow()
    }
}
