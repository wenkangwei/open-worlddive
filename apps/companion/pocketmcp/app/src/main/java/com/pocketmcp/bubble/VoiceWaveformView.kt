package com.pocketmcp.bubble

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.os.Handler
import android.os.Looper
import android.view.View
import kotlin.math.abs
import kotlin.math.sin

/**
 * 录音时的声波线条：多根竖线随麦克风电平起伏并持续流动。
 * 放在输入栏文字区域，录音时替换 EditText 显示。
 */
class VoiceWaveformView(context: Context) : View(context) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xFFB9C0D4.toInt()
        strokeWidth = 3f * resources.displayMetrics.density
        strokeCap = Paint.Cap.ROUND
    }
    private val handler = Handler(Looper.getMainLooper())
    private var running = false
    private var phase = 0f
    private var level = 0f        // 当前显示电平 0..1
    private var targetLevel = 0f  // 麦克风最新电平 0..1
    private var barCount = 32

    private val tick = object : Runnable {
        override fun run() {
            if (!running) return
            phase += 0.18f
            // 电平平滑跟随（说话时快升，停顿时缓降）
            level += (targetLevel - level) * if (targetLevel > level) 0.45f else 0.12f
            invalidate()
            handler.postDelayed(this, 33L)
        }
    }

    fun setLevel(v: Float) {
        targetLevel = v.coerceIn(0f, 1f)
    }

    fun startWave() {
        if (running) return
        running = true
        phase = 0f
        level = 0f
        targetLevel = 0f
        handler.post(tick)
    }

    fun stopWave() {
        running = false
        handler.removeCallbacks(tick)
        level = 0f
        targetLevel = 0f
    }

    override fun onDetachedFromWindow() {
        stopWave()
        super.onDetachedFromWindow()
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0f || h <= 0f) return
        val count = barCount.coerceAtMost((w / (paint.strokeWidth * 3.2f)).toInt().coerceAtLeast(8))
        val step = w / count
        val cy = h / 2f
        val maxHalf = (h * 0.38f).coerceAtLeast(paint.strokeWidth * 2f)
        val baseHalf = paint.strokeWidth * 1.6f
        // 电平越小波幅越收敛；说话时中央起伏最大，两侧稍微衰减
        val energy = 0.18f + level * 0.82f
        for (i in 0 until count) {
            val x = step * (i + 0.5f)
            val t = i / (count - 1f).coerceAtLeast(1f)
            val envelope = 0.55f + 0.45f * sin((t * Math.PI).toFloat())
            val wave = 0.22f + 0.78f * abs(sin(phase + i * 0.55f)) *
                (0.55f + 0.45f * abs(sin(phase * 0.53f + i * 0.21f)))
            val half = (baseHalf + (maxHalf - baseHalf) * wave * envelope * energy)
                .coerceIn(baseHalf, maxHalf)
            canvas.drawLine(x, cy - half, x, cy + half, paint)
        }
    }
}
