package com.pocketmcp.bubble

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.util.Log
import android.view.MotionEvent
import android.view.View
import java.io.ByteArrayOutputStream

/** 手绘画板：手指绘制笔迹；clear() 清空；toPngBytes() 导出 PNG。 */
class SketchPadView(context: Context) : View(context) {

    private val paint = Paint().apply {
        color = Color.WHITE
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
        strokeWidth = 6f
        isAntiAlias = true
    }
    private val paths = mutableListOf<Path>()
    private var current: Path? = null

    override fun onDraw(canvas: Canvas) {
        canvas.drawColor(Color.argb(255, 20, 23, 34)) // 深色画布
        for (p in paths) canvas.drawPath(p, paint)
        current?.let { canvas.drawPath(it, paint) }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        val x = event.x
        val y = event.y
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                current = Path().apply { moveTo(x, y) }
                performClick()
            }
            MotionEvent.ACTION_MOVE -> current?.lineTo(x, y)
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                current?.lineTo(x, y)
                current?.let { paths.add(it) }
                current = null
            }
            else -> return false
        }
        invalidate()
        return true
    }

    override fun performClick(): Boolean {
        super.performClick()
        return true
    }

    fun clear() {
        paths.clear()
        current = null
        invalidate()
    }

    fun hasInk(): Boolean = paths.isNotEmpty() || current != null

    fun toPngBytes(): ByteArray {
        val bitmap = Bitmap.createBitmap(
            width.coerceAtLeast(1), height.coerceAtLeast(1), Bitmap.Config.ARGB_8888
        )
        draw(Canvas(bitmap))
        val out = ByteArrayOutputStream()
        bitmap.compress(Bitmap.CompressFormat.PNG, 100, out)
        bitmap.recycle()
        return out.toByteArray()
    }

    companion object {
        private const val TAG = "SketchPadView"
        fun logSafe(msg: String) = Log.d(TAG, msg)
    }
}
