package com.pocketmcp.tools

import org.junit.Assert.assertEquals
import org.junit.Test

class OcrTextLogicTest {
    @Test
    fun `merges split CJK fragments on the same line`() {
        val boxes = listOf(
            OcrBox("设", 100, 200, 130, 230),
            OcrBox("置", 132, 200, 162, 230),
            OcrBox("Wi", 300, 500, 340, 530),
            OcrBox("Fi", 342, 500, 370, 530),
        )
        val merged = OcrTextLogic.mergeSameLine(boxes)
        assertEquals(2, merged.size)
        assertEquals("设置", merged[0].text)
        assertEquals(100, merged[0].left)
        assertEquals(162, merged[0].right)
        assertEquals("Wi Fi", merged[1].text)
    }

    @Test
    fun `does not merge separate rows or distant boxes`() {
        val boxes = listOf(
            OcrBox("第一行", 100, 100, 300, 140),
            OcrBox("第二行", 100, 180, 300, 220),
            OcrBox("很远", 900, 100, 1000, 140),
        )
        val merged = OcrTextLogic.mergeSameLine(boxes)
        assertEquals(3, merged.size)
    }

    @Test
    fun `reading order sorts top to bottom then left to right`() {
        val boxes = listOf(
            OcrBox("B", 500, 204, 600, 230),
            OcrBox("A", 100, 200, 200, 230),
            OcrBox("C", 100, 600, 200, 630),
        )
        val ordered = OcrTextLogic.readingOrder(boxes)
        assertEquals(listOf("A", "B", "C"), ordered.map { it.text })
    }

    @Test
    fun `preprocess inverts dark background to dark text on light`() {
        // White text pixel on dark background -> should become dark, opaque.
        val dark = intArrayOf(
            0xFF000000.toInt(), 0xFF000000.toInt(),
            0xFF000000.toInt(), 0xFFFFFFFF.toInt(),
        )
        val out = OcrTextLogic.preprocessForOcr(dark)
        val bg = out[0]
        val fg = out[3]
        assertEquals(0xFF shl 24, bg ushr 24 shl 24) // opaque
        // After inversion background is light, text is dark.
        assertEquals(0xFF, (bg shr 16) and 0xFF)
        assertEquals(0x00, (fg shr 16) and 0xFF)
    }

    @Test
    fun `label matching ignores CJK spaces and case`() {
        val boxes = listOf(
            OcrBox("设置", 0, 0, 10, 10),
            OcrBox("第 3 页", 0, 20, 10, 30),
            OcrBox("Wi Fi", 0, 40, 10, 50),
        )
        assertEquals(listOf("第 3 页"), OcrTextLogic.matchLabel("第3页", boxes).map { it.text })
        assertEquals(listOf("Wi Fi"), OcrTextLogic.matchLabel("wi-fi".replace("-", " "), boxes).map { it.text })
        assertEquals(listOf("设置"), OcrTextLogic.matchLabel("设置", boxes).map { it.text })
        assertEquals(1, OcrTextLogic.matchLabel("设置", boxes).size)
    }
}
