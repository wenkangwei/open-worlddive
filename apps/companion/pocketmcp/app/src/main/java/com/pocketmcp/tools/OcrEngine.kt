package com.pocketmcp.tools

import android.content.Context
import android.graphics.Bitmap
import android.util.Log
import com.googlecode.tesseract.android.TessBaseAPI
import java.io.File

/**
 * On-device OCR using Tesseract4Android (chi_sim + eng, tessdata_fast).
 * Models live in assets/tessdata and are copied once into filesDir/tessdata.
 * Nothing leaves the device.
 */
object OcrEngine {
    private const val TAG = "OcrEngine"
    private const val ASSET_DIR = "tessdata"
    private const val LANG = "chi_sim+eng"

    private val lock = Any()
    private var api: TessBaseAPI? = null

    private fun ensureModel(context: Context) {
        val target = File(context.filesDir, ASSET_DIR)
        if (!target.exists()) target.mkdirs()
        val assets = context.assets
        for (name in listOf("chi_sim.traineddata", "eng.traineddata")) {
            val out = File(target, name)
            if (out.exists() && out.length() > 1024) continue
            assets.open("$ASSET_DIR/$name").use { input ->
                out.outputStream().use { output -> input.copyTo(output) }
            }
        }
    }

    private fun getApi(context: Context): TessBaseAPI {
        api?.let { return it }
        ensureModel(context)
        val created = TessBaseAPI()
        val ok = created.init(context.filesDir.absolutePath, LANG, TessBaseAPI.OEM_LSTM_ONLY)
        if (!ok) {
            created.recycle()
            throw IllegalStateException("Tesseract init failed (missing tessdata?)")
        }
        created.setPageSegMode(TessBaseAPI.PageSegMode.PSM_SPARSE_TEXT)
        api = created
        return created
    }

    /** Recognize a bitmap; returns merged boxes in bitmap pixel coordinates. */
    fun recognize(context: Context, bitmap: Bitmap): List<OcrBox> = synchronized(lock) {
        val tess = getApi(context)
        val w = bitmap.width
        val h = bitmap.height
        val pixels = IntArray(w * h)
        bitmap.getPixels(pixels, 0, w, 0, 0, w, h)
        val grayPixels = OcrTextLogic.preprocessForOcr(pixels)
        val gray = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        gray.setPixels(grayPixels, 0, w, 0, 0, w, h)
        try {
            var raw = runPass(tess, gray, w, h, TessBaseAPI.PageSegMode.PSM_SPARSE_TEXT, "sparse")
            if (raw.isEmpty()) {
                raw = runPass(tess, gray, w, h, TessBaseAPI.PageSegMode.PSM_AUTO, "auto")
            }
            val merged = OcrTextLogic.mergeSameLine(raw)
            Log.i(TAG, "recognize: ${raw.size} lines -> ${merged.size} boxes")
            merged
        } finally {
            tess.clear()
            gray.recycle()
        }
    }

    private fun runPass(
        tess: TessBaseAPI,
        gray: Bitmap,
        w: Int,
        h: Int,
        psm: Int,
        tag: String,
    ): List<OcrBox> {
        tess.setPageSegMode(psm)
        tess.setImage(gray)
        // Force recognition first: getUTF8Text() runs the engine; the result iterator
        // may be null/empty before a recognition pass has completed.
        val allText = runCatching { tess.getUTF8Text() }.getOrNull().orEmpty()
        val meanConf = runCatching { tess.meanConfidence() }.getOrDefault(-1)
        Log.i(TAG, "[$tag] psm=$psm textLen=${allText.length} meanConf=$meanConf preview=${allText.replace('\n', ' ').take(120)}")
        val raw = mutableListOf<OcrBox>()
        val level = TessBaseAPI.PageIteratorLevel.RIL_TEXTLINE
        val iterator = tess.resultIterator
        if (iterator == null) {
            Log.w(TAG, "[$tag] resultIterator is null")
            return raw
        }
        var totalLines = 0
        var droppedLowConf = 0
        try {
            iterator.begin()
            do {
                val text = iterator.getUTF8Text(level)?.replace('\n', ' ')?.trim().orEmpty()
                if (text.isEmpty()) continue
                totalLines++
                val rect = iterator.getBoundingRect(level)
                val conf = runCatching { iterator.confidence(level) }.getOrDefault(100f)
                if (rect.width() < 4 || rect.height() < 4 || conf < 25f) {
                    droppedLowConf++
                    continue
                }
                raw.add(
                    OcrBox(
                        text = text,
                        left = rect.left.coerceAtLeast(0),
                        top = rect.top.coerceAtLeast(0),
                        right = rect.right.coerceAtMost(w),
                        bottom = rect.bottom.coerceAtMost(h),
                    )
                )
            } while (iterator.next(level))
        } finally {
            iterator.delete()
        }
        Log.i(TAG, "[$tag] lines=$totalLines kept=${raw.size} dropped=$droppedLowConf")
        return raw
    }
}
