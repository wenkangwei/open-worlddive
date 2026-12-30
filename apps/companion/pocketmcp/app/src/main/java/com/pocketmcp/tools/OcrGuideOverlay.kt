package com.pocketmcp.tools

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PixelFormat
import android.graphics.RectF
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.util.DisplayMetrics
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.widget.TextView
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** Visual marker for a tap: drawn at the exact touch point in touch coordinate space. */
data class TapMarker(
    val x: Int,
    val y: Int,
    val touchW: Int,
    val touchH: Int,
    val label: String = "",
)

/**
 * Read-only guide overlay: highlights OCR boxes on top of the current screen and can
 * draw a cursor/tap marker at the tapped point. Never injects touches.
 * Has a small always-touchable stop button and auto-dismisses.
 */
object OcrGuideOverlay {
    private val mainHandler = Handler(Looper.getMainLooper())
    @Volatile private var showing = false
    private var overlayView: View? = null
    private var stopView: View? = null
    private var hideRunnable: Runnable? = null
    private var markerView: View? = null
    private var markerHideRunnable: Runnable? = null

    fun isShowing(): Boolean = showing || markerView != null

    fun show(
        context: Context,
        boxes: List<OcrBox>,
        screenW: Int,
        screenH: Int,
        durationMs: Long = 20_000L,
        tap: TapMarker? = null,
    ): Boolean {
        val app = context.applicationContext
        if (!Settings.canDrawOverlays(app)) return false
        var ok = false
        val latch = CountDownLatch(1)
        mainHandler.post {
            try {
                clearInternal(app)
                if ((boxes.isEmpty() && tap == null) || screenW <= 0 || screenH <= 0) {
                    ok = true
                    return@post
                }
                val wm = app.getSystemService(Context.WINDOW_SERVICE) as WindowManager
                val highlight = HighlightView(app, boxes, screenW, screenH, tap)
                val hiParams = WindowManager.LayoutParams(
                    WindowManager.LayoutParams.MATCH_PARENT,
                    WindowManager.LayoutParams.MATCH_PARENT,
                    overlayType(),
                    WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                        WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
                        WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
                    PixelFormat.TRANSLUCENT
                )
                hiParams.gravity = Gravity.TOP or Gravity.START
                wm.addView(highlight, hiParams)
                overlayView = highlight

                val stop = TextView(app).apply {
                    text = "× 停止引导"
                    setTextColor(Color.WHITE)
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
                    val padH = dp(app, 12)
                    val padV = dp(app, 7)
                    setPadding(padH, padV, padH, padV)
                    background = GradientDrawable().apply {
                        setColor(Color.parseColor("#DD111827"))
                        cornerRadius = dp(app, 18).toFloat()
                    }
                    setOnClickListener { clear(app) }
                }
                val stopParams = WindowManager.LayoutParams(
                    WindowManager.LayoutParams.WRAP_CONTENT,
                    WindowManager.LayoutParams.WRAP_CONTENT,
                    overlayType(),
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                        WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                    PixelFormat.TRANSLUCENT
                ).apply {
                    gravity = Gravity.TOP or Gravity.END
                    x = dp(app, 12)
                    y = dp(app, 64)
                }
                runCatching { wm.addView(stop, stopParams) }.onSuccess { stopView = stop }
                showing = true
                ok = true
                hideRunnable = Runnable { clearInternal(app) }.also {
                    mainHandler.postDelayed(it, durationMs)
                }
            } catch (e: Exception) {
                clearInternal(app)
            } finally {
                latch.countDown()
            }
        }
        latch.await(2, TimeUnit.SECONDS)
        return ok
    }

    /**
     * Show only a tap marker (cursor + ring) at touch coordinates. Independent of the
     * OCR highlight: does not clear existing boxes and auto-dismisses on its own.
     */
    fun showTapMarker(
        context: Context,
        x: Int,
        y: Int,
        touchW: Int,
        touchH: Int,
        durationMs: Long = 2_500L,
        label: String = "",
    ): Boolean {
        val app = context.applicationContext
        if (!Settings.canDrawOverlays(app)) return false
        if (touchW <= 0 || touchH <= 0) return false
        var ok = false
        val latch = CountDownLatch(1)
        mainHandler.post {
            try {
                removeMarker(app)
                val wm = app.getSystemService(Context.WINDOW_SERVICE) as WindowManager
                val marker = MarkerOnlyView(app, TapMarker(x, y, touchW, touchH, label))
                val params = WindowManager.LayoutParams(
                    WindowManager.LayoutParams.MATCH_PARENT,
                    WindowManager.LayoutParams.MATCH_PARENT,
                    overlayType(),
                    WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                        WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
                        WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
                    PixelFormat.TRANSLUCENT
                )
                params.gravity = Gravity.TOP or Gravity.START
                wm.addView(marker, params)
                markerView = marker
                ok = true
                markerHideRunnable = Runnable { removeMarker(app) }.also {
                    mainHandler.postDelayed(it, durationMs)
                }
            } catch (e: Exception) {
                removeMarker(app)
            } finally {
                latch.countDown()
            }
        }
        latch.await(2, TimeUnit.SECONDS)
        return ok
    }

    fun clear(context: Context) {
        val app = context.applicationContext
        val latch = CountDownLatch(1)
        mainHandler.post {
            clearInternal(app)
            latch.countDown()
        }
        latch.await(1, TimeUnit.SECONDS)
    }

    fun realDisplaySize(context: Context): Pair<Int, Int> {
        val wm = context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
        val dm = DisplayMetrics()
        @Suppress("DEPRECATION")
        wm.defaultDisplay.getRealMetrics(dm)
        val w = if (dm.widthPixels > 0) dm.widthPixels else context.resources.displayMetrics.widthPixels
        val h = if (dm.heightPixels > 0) dm.heightPixels else context.resources.displayMetrics.heightPixels
        return w to h
    }

    private fun removeMarker(context: Context) {
        markerHideRunnable?.let { mainHandler.removeCallbacks(it) }
        markerHideRunnable = null
        val wm = context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
        markerView?.let { runCatching { wm.removeView(it) } }
        markerView = null
    }

    private fun clearInternal(context: Context) {
        hideRunnable?.let { mainHandler.removeCallbacks(it) }
        hideRunnable = null
        removeMarker(context)
        val wm = context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
        overlayView?.let { runCatching { wm.removeView(it) } }
        stopView?.let { runCatching { wm.removeView(it) } }
        overlayView = null
        stopView = null
        showing = false
    }

    private fun overlayType(): Int =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
        } else {
            @Suppress("DEPRECATION")
            WindowManager.LayoutParams.TYPE_PHONE
        }

    private fun dp(context: Context, value: Int): Int =
        (value * context.resources.displayMetrics.density).toInt()

    /** Shared painter for the tap marker: ring, crosshair, cursor arrow and optional label. */
    private fun drawTapMarker(
        canvas: Canvas,
        marker: TapMarker,
        viewW: Int,
        viewH: Int,
        density: Float,
    ) {
        if (viewW <= 0 || viewH <= 0 || marker.touchW <= 0 || marker.touchH <= 0) return
        val mx = marker.x.toFloat() / marker.touchW * viewW
        val my = marker.y.toFloat() / marker.touchH * viewH
        val d = density.coerceAtLeast(1f)
        val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#33FFB300")
            style = Paint.Style.FILL
        }
        val ring = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#FFB300")
            style = Paint.Style.STROKE
            strokeWidth = 4f * d
        }
        val dot = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            style = Paint.Style.FILL
        }
        val ringR = 26f * d
        val innerR = 10f * d
        canvas.drawCircle(mx, my, ringR, fill)
        canvas.drawCircle(mx, my, ringR, ring)
        canvas.drawCircle(mx, my, innerR, ring)
        // crosshair arms
        val arm = 40f * d
        val gap = 12f * d
        canvas.drawLine(mx - arm, my, mx - gap, my, ring)
        canvas.drawLine(mx + gap, my, mx + arm, my, ring)
        canvas.drawLine(mx, my - arm, mx, my - gap, ring)
        canvas.drawLine(mx, my + gap, mx, my + arm, ring)
        // cursor arrow with tip exactly at the tap point
        val u = 30f * d
        val path = Path().apply {
            moveTo(mx, my)
            lineTo(mx, my + 1.12f * u)
            lineTo(mx + 0.28f * u, my + 0.86f * u)
            lineTo(mx + 0.46f * u, my + 1.24f * u)
            lineTo(mx + 0.62f * u, my + 1.17f * u)
            lineTo(mx + 0.44f * u, my + 0.80f * u)
            lineTo(mx + 0.80f * u, my + 0.78f * u)
            close()
        }
        val arrowFill = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#FFC107")
            style = Paint.Style.FILL
        }
        val arrowStroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#1F2937")
            style = Paint.Style.STROKE
            strokeWidth = 2.5f * d
        }
        canvas.drawPath(path, arrowFill)
        canvas.drawPath(path, arrowStroke)
        canvas.drawCircle(mx, my, 4f * d, dot)

        if (marker.label.isNotBlank()) {
            val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = Color.WHITE
                textSize = 13f * d
            }
            val label = "点击 · " + marker.label.take(18)
            val tw = textPaint.measureText(label)
            val padH = 8f * d
            val padV = 5f * d
            val th = textPaint.textSize
            var lx = mx - tw / 2f - padH
            lx = lx.coerceIn(0f, (viewW - tw - padH * 2).coerceAtLeast(0f))
            var ly = my + 48f * d
            if (ly + th + padV * 2 > viewH) ly = my - 48f * d - th - padV * 2
            val bg = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = Color.parseColor("#E6111827")
                style = Paint.Style.FILL
            }
            canvas.drawRoundRect(RectF(lx, ly, lx + tw + padH * 2, ly + th + padV * 2), 8f * d, 8f * d, bg)
            canvas.drawText(label, lx + padH, ly + padV + th * 0.85f, textPaint)
        }
    }

    private class MarkerOnlyView(
        context: Context,
        private val marker: TapMarker,
    ) : View(context) {
        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            drawTapMarker(canvas, marker, width, height, resources.displayMetrics.density)
        }
    }

    private class HighlightView(
        context: Context,
        private val boxes: List<OcrBox>,
        private val srcW: Int,
        private val srcH: Int,
        private val tap: TapMarker?,
    ) : View(context) {
        private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#2200E5FF")
            style = Paint.Style.FILL
        }
        private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#00E5FF")
            style = Paint.Style.STROKE
            strokeWidth = 3f * resources.displayMetrics.density
        }
        private val labelBgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#E6111827")
            style = Paint.Style.FILL
        }
        private val labelTextPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 12f * resources.displayMetrics.scaledDensity
        }

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            if (width <= 0 || height <= 0 || srcW <= 0 || srcH <= 0) return
            val sx = width.toFloat() / srcW
            val sy = height.toFloat() / srcH
            for (box in boxes) {
                val r = RectF(
                    box.left * sx,
                    box.top * sy,
                    box.right * sx,
                    box.bottom * sy,
                )
                canvas.drawRoundRect(r, 8f, 8f, fillPaint)
                canvas.drawRoundRect(r, 8f, 8f, strokePaint)
                val label = box.text.take(18)
                if (label.isBlank()) continue
                val tw = labelTextPaint.measureText(label)
                val th = labelTextPaint.textSize
                val pad = 4f * resources.displayMetrics.density
                var lx = r.left
                var ly = r.top - th - pad * 2
                if (ly < 0) ly = r.bottom
                lx = lx.coerceIn(0f, (width - tw - pad * 2).coerceAtLeast(0f))
                val bg = RectF(lx, ly, lx + tw + pad * 2, ly + th + pad * 2)
                canvas.drawRoundRect(bg, 6f, 6f, labelBgPaint)
                canvas.drawText(label, lx + pad, ly + pad + th, labelTextPaint)
            }
            tap?.let { drawTapMarker(canvas, it, width, height, resources.displayMetrics.density) }
        }
    }
}
