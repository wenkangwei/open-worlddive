package com.pocketmcp.tools

/**
 * Pure text-box post-processing for the OCR guide prototype (unit-testable).
 */
data class OcrBox(
    val text: String,
    val left: Int,
    val top: Int,
    val right: Int,
    val bottom: Int,
) {
    val width: Int get() = right - left
    val height: Int get() = bottom - top
}

object OcrTextLogic {
    private fun isCjk(c: Char): Boolean {
        val block = Character.UnicodeBlock.of(c)
        return block == Character.UnicodeBlock.CJK_UNIFIED_IDEOGRAPHS ||
            block == Character.UnicodeBlock.CJK_UNIFIED_IDEOGRAPHS_EXTENSION_A ||
            block == Character.UnicodeBlock.CJK_SYMBOLS_AND_PUNCTUATION ||
            block == Character.UnicodeBlock.HIRAGANA ||
            block == Character.UnicodeBlock.KATAKANA ||
            block == Character.UnicodeBlock.HANGUL_SYLLABLES ||
            block == Character.UnicodeBlock.HALFWIDTH_AND_FULLWIDTH_FORMS ||
            c in '　'..'〿' || c in '＀'..'￯'
    }

    private fun joinText(a: String, b: String): String {
        if (a.isEmpty()) return b
        if (b.isEmpty()) return a
        val left = a.last()
        val right = b.first()
        val noSpace = isCjk(left) || isCjk(right) || left in "，。、！？：；（）【】《》" || right in "，。、！？：；（）【】《》"
        return if (noSpace) a + b else "$a $b"
    }

    /**
     * Merge OCR fragments that sit on the same visual line and are separated by a
     * small horizontal gap (Tesseract often splits Chinese runs or button labels).
     */
    fun mergeSameLine(input: List<OcrBox>): List<OcrBox> {
        if (input.size <= 1) return input
        val sorted = input.sortedWith(compareBy({ it.top }, { it.left }))
        val result = mutableListOf<OcrBox>()
        for (box in sorted) {
            val prev = result.lastOrNull()
            if (prev != null) {
                val overlap = minOf(prev.bottom, box.bottom) - maxOf(prev.top, box.top)
                val minHeight = minOf(prev.height, box.height).coerceAtLeast(1)
                val sameLine = overlap.toFloat() / minHeight >= 0.6f
                val gap = box.left - prev.right
                val maxGap = (maxOf(prev.height, box.height) * 1.2f).toInt().coerceAtLeast(8)
                if (sameLine && gap >= -8 && gap <= maxGap) {
                    result[result.size - 1] = OcrBox(
                        text = joinText(prev.text, box.text),
                        left = minOf(prev.left, box.left),
                        top = minOf(prev.top, box.top),
                        right = maxOf(prev.right, box.right),
                        bottom = maxOf(prev.bottom, box.bottom),
                    )
                    continue
                }
            }
            result.add(box)
        }
        return result
    }

    /** Reading order: top-to-bottom, left-to-right for near-equal rows. */
    fun readingOrder(input: List<OcrBox>): List<OcrBox> {
        return input.sortedWith(compareBy({ it.top / 12 }, { it.left }))
    }

    /**
     * Prepare ARGB pixels for Tesseract: opaque grayscale, auto-invert dark
     * themes (white-on-dark text yields 0 lines in Tesseract), stretch contrast.
     * Pure JVM so it can be unit-tested.
     */
    fun preprocessForOcr(argb: IntArray): IntArray {
        val n = argb.size
        if (n == 0) return argb
        val luma = IntArray(n)
        var sum = 0L
        for (i in 0 until n) {
            val c = argb[i]
            val r = (c shr 16) and 0xFF
            val g = (c shr 8) and 0xFF
            val b = c and 0xFF
            val l = (r * 299 + g * 587 + b * 114) / 1000
            luma[i] = l
            sum += l
        }
        val mean = (sum / n).toInt()
        if (mean < 128) {
            for (i in 0 until n) luma[i] = 255 - luma[i]
        }
        var min = 255
        var max = 0
        for (v in luma) {
            if (v < min) min = v
            if (v > max) max = v
        }
        val range = max - min
        val out = IntArray(n)
        for (i in 0 until n) {
            val v = if (range >= 16) ((luma[i] - min) * 255 / range).coerceIn(0, 255) else luma[i]
            out[i] = (0xFF shl 24) or (v shl 16) or (v shl 8) or v
        }
        return out
    }

    private val CJK_CLASS = "\\u4e00-\\u9fff\\u3040-\\u30ff\\u3000-\\u303f\\uff00-\\uffef"
    private val CJK_SPACE_BEFORE = Regex("(?<=[$CJK_CLASS])\\s+")
    private val CJK_SPACE_AFTER = Regex("\\s+(?=[$CJK_CLASS])")
    private val MULTI_SPACE = Regex("\\s+")

    /** Normalize a label for OCR matching (NFKC, CJK spaces stripped, lowercase). */
    fun normalizeLabel(text: String): String {
        val nfkc = java.text.Normalizer.normalize(text, java.text.Normalizer.Form.NFKC)
        return nfkc.trim()
            .replace(CJK_SPACE_BEFORE, "")
            .replace(CJK_SPACE_AFTER, "")
            .replace(MULTI_SPACE, " ")
            .lowercase()
    }

    /** Find boxes matching a spoken/typed label: exact normalized first, then substring. */
    fun matchLabel(label: String, boxes: List<OcrBox>): List<OcrBox> {
        val target = normalizeLabel(label)
        if (target.isEmpty()) return emptyList()
        val exact = boxes.filter { normalizeLabel(it.text) == target }
        if (exact.isNotEmpty()) return exact
        return boxes.filter { normalizeLabel(it.text).contains(target) }
    }
}
