package com.pocketmcp.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.ClickableText
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.pocketmcp.ui.theme.AppTheme

/**
 * Lightweight Markdown renderer for Niji Phone's knowledge-base detail view.
 *
 * Supports headings, paragraphs, unordered/ordered lists (with indented
 * continuations), blockquotes, fenced code blocks, horizontal rules,
 * inline bold/italic/code, links and markdown images (rendered as a chip or
 * skipped when the screenshot is already shown above).
 */
private sealed interface MdBlock {
    data class Heading(val level: Int, val text: String) : MdBlock
    data class Paragraph(val text: String) : MdBlock
    data class Quote(val text: String) : MdBlock
    data class ListItem(val indent: Int, val marker: String, val text: String) : MdBlock
    data class Code(val lang: String, val code: String) : MdBlock
    data class Image(val alt: String, val src: String) : MdBlock
    data class Table(val rows: List<List<String>>) : MdBlock
    data object Rule : MdBlock
}

private val HEADING_RE = Regex("^(#{1,6})\\s+(.*)$")
private val RULE_RE = Regex("^(-{3,}|\\*{3,}|_{3,})$")
private val IMAGE_RE = Regex("^!\\[([^]]*)]\\(([^)]+)\\)$")
private val TABLE_SEP_RE = Regex("^\\s*\\|?\\s*:?-{2,}:?\\s*(\\|\\s*:?-{2,}:?\\s*)+\\|?\\s*$")
private val UL_RE = Regex("^([-*+•])\\s+(.*)$")
private val OL_RE = Regex("^(\\d{1,3})[.)]\\s+(.*)$")

private fun isBlockStart(line: String): Boolean {
    val t = line.trim()
    return t.startsWith("```") || HEADING_RE.matches(t) || RULE_RE.matches(t) ||
        t.startsWith(">") || UL_RE.matches(t) || OL_RE.matches(t) || IMAGE_RE.matches(t) || t.startsWith("|")
}

private fun parseMarkdown(md: String): List<MdBlock> {
    val text = md.replace("\r\n", "\n").replace('\r', '\n')
    val lines = text.split('\n')
    val out = ArrayList<MdBlock>()
    var i = 0
    while (i < lines.size) {
        val line = lines[i]
        val trimmed = line.trim()
        if (trimmed.isEmpty()) {
            i++
            continue
        }
        // fenced code block
        if (trimmed.startsWith("```")) {
            val lang = trimmed.removePrefix("```").trim()
            val code = StringBuilder()
            i++
            while (i < lines.size && !lines[i].trim().startsWith("```")) {
                code.append(lines[i]).append('\n')
                i++
            }
            if (i < lines.size) i++
            out.add(MdBlock.Code(lang, code.toString().trimEnd()))
            continue
        }
        val headingMatch = HEADING_RE.matchEntire(trimmed)
        if (headingMatch != null) {
            out.add(MdBlock.Heading(headingMatch.groupValues[1].length, headingMatch.groupValues[2].trim()))
            i++
            continue
        }
        if (RULE_RE.matches(trimmed)) {
            out.add(MdBlock.Rule)
            i++
            continue
        }
        // markdown table: lines starting with "|" (header + optional separator + rows)
        if (trimmed.startsWith("|") && trimmed.count { it == '|' } >= 2) {
            val rows = ArrayList<List<String>>()
            while (i < lines.size) {
                val t = lines[i].trim()
                if (!t.startsWith("|")) break
                if (!TABLE_SEP_RE.matches(t)) {
                    rows.add(t.trim('|').split('|').map { it.trim() })
                }
                i++
            }
            if (rows.isNotEmpty()) out.add(MdBlock.Table(rows))
            continue
        }
        val imageMatch = IMAGE_RE.matchEntire(trimmed)
        if (imageMatch != null) {
            out.add(MdBlock.Image(imageMatch.groupValues[1].trim(), imageMatch.groupValues[2].trim()))
            i++
            continue
        }
        // blockquote: consecutive "> " lines (or ">")
        if (trimmed.startsWith(">")) {
            val buf = StringBuilder()
            while (i < lines.size) {
                val t = lines[i].trim()
                if (!t.startsWith(">")) break
                val content = t.removePrefix(">").trimStart()
                if (buf.isNotEmpty()) buf.append('\n')
                buf.append(content)
                i++
            }
            out.add(MdBlock.Quote(buf.toString().trim()))
            continue
        }
        // list item (bullet or ordered); absorb indented continuation lines
        val ul = UL_RE.matchEntire(trimmed)
        val ol = OL_RE.matchEntire(trimmed)
        if (ul != null || ol != null) {
            val indent = (line.length - line.trimStart().length) / 2
            val marker = if (ul != null) "•" else ol!!.groupValues[1] + "."
            val content = StringBuilder(ul?.groupValues?.get(2)?.trim() ?: ol!!.groupValues[2].trim())
            i++
            while (i < lines.size) {
                val next = lines[i]
                if (next.isBlank()) break
                val nt = next.trim()
                val ind = next.length - next.trimStart().length
                val isNewBlock = ind < 2 && (HEADING_RE.matches(nt) || UL_RE.matches(nt) ||
                    OL_RE.matches(nt) || nt.startsWith("```") || nt.startsWith(">") || RULE_RE.matches(nt))
                if (ind >= 2 && !isBlockStart(nt)) {
                    if (content.isNotEmpty()) {
                        val last = content.last()
                        val first = nt.first()
                        val noSpace = isCjk(last) || isCjk(first)
                        if (!noSpace) content.append(' ')
                    }
                    content.append(nt)
                    i++
                } else {
                    break
                }
            }
            out.add(MdBlock.ListItem(indent, marker, content.toString()))
            continue
        }
        // paragraph: until blank or another block starter
        val para = StringBuilder()
        while (i < lines.size && lines[i].isNotBlank() && !isBlockStart(lines[i])) {
            if (para.isNotEmpty()) para.append('\n')
            para.append(lines[i].trim())
            i++
        }
        if (para.isNotEmpty()) out.add(MdBlock.Paragraph(para.toString()))
    }
    return out
}

private fun isCjk(ch: Char): Boolean {
    val code = ch.code
    return code in 0x4E00..0x9FFF || code in 0x3000..0x303F || code in 0xFF00..0xFFEF
}

private const val LINK_TAG = "MD_LINK"

private fun AnnotatedString.Builder.appendInline(
    src: String,
    linkColor: Color,
    codeBg: Color,
    codeColor: Color
) {
    var i = 0
    while (i < src.length) {
        val rest = src
        when {
            rest.startsWith("![", i) -> {
                val closeBracket = rest.indexOf(']', i + 2)
                val openParen = if (closeBracket > 0 && closeBracket + 1 < rest.length && rest[closeBracket + 1] == '(') closeBracket + 1 else -1
                val closeParen = if (openParen > 0) rest.indexOf(')', openParen + 1) else -1
                if (openParen > 0 && closeParen > openParen) {
                    val alt = rest.substring(i + 2, closeBracket).trim()
                    append("🖼 ")
                    append(alt.ifBlank { "图片" })
                    i = closeParen + 1
                } else {
                    append(rest[i])
                    i++
                }
            }
            rest.startsWith("**", i) -> {
                val end = rest.indexOf("**", i + 2)
                if (end > i + 2) {
                    pushStyle(SpanStyle(fontWeight = FontWeight.Bold))
                    appendInline(rest.substring(i + 2, end), linkColor, codeBg, codeColor)
                    pop()
                    i = end + 2
                } else {
                    append(rest[i])
                    i++
                }
            }
            rest[i] == '*' -> {
                val end = rest.indexOf('*', i + 1)
                if (end > i + 1 && !rest.startsWith("**", i + 1)) {
                    pushStyle(SpanStyle(fontStyle = FontStyle.Italic))
                    appendInline(rest.substring(i + 1, end), linkColor, codeBg, codeColor)
                    pop()
                    i = end + 1
                } else {
                    append(rest[i])
                    i++
                }
            }
            rest[i] == '`' -> {
                val end = rest.indexOf('`', i + 1)
                if (end > i + 1) {
                    pushStyle(
                        SpanStyle(
                            fontFamily = FontFamily.Monospace,
                            background = codeBg,
                            color = codeColor
                        )
                    )
                    append(rest.substring(i + 1, end))
                    pop()
                    i = end + 1
                } else {
                    append(rest[i])
                    i++
                }
            }
            rest[i] == '[' -> {
                val closeBracket = rest.indexOf(']', i + 1)
                val openParen = if (closeBracket > 0 && closeBracket + 1 < rest.length && rest[closeBracket + 1] == '(') closeBracket + 1 else -1
                val closeParen = if (openParen > 0) rest.indexOf(')', openParen + 1) else -1
                if (openParen > 0 && closeParen > openParen) {
                    val label = rest.substring(i + 1, closeBracket).ifBlank { rest.substring(openParen + 1, closeParen) }
                    val url = rest.substring(openParen + 1, closeParen).trim()
                    pushStringAnnotation(LINK_TAG, url)
                    pushStyle(SpanStyle(color = linkColor, textDecoration = TextDecoration.Underline))
                    append(label)
                    pop()
                    pop()
                    i = closeParen + 1
                } else {
                    append(rest[i])
                    i++
                }
            }
            else -> {
                append(rest[i])
                i++
            }
        }
    }
}

@Suppress("DEPRECATION")
@Composable
private fun MarkdownInline(
    text: String,
    style: TextStyle,
    modifier: Modifier = Modifier,
    onLinkClick: ((String) -> Unit)? = null
) {
    val colors = AppTheme.colors
    val linkColor = MaterialTheme.colorScheme.primary
    val annotated = buildAnnotatedString {
        appendInline(text, linkColor, colors.fieldFill, colors.codeBackground)
    }
    val hasLinks = annotated.getStringAnnotations(LINK_TAG, 0, annotated.length).isNotEmpty()
    if (!hasLinks) {
        Text(text = annotated, style = style, modifier = modifier)
        return
    }
    val uriHandler = LocalUriHandler.current
    ClickableText(text = annotated, style = style, modifier = modifier) { offset ->
        annotated.getStringAnnotations(LINK_TAG, offset, offset).firstOrNull()?.let { ann ->
            if (onLinkClick != null) {
                onLinkClick(ann.item)
            } else {
                runCatching { uriHandler.openUri(ann.item) }
            }
        }
    }
}

@Composable
private fun RenderBlock(block: MdBlock, skipImagePaths: Set<String>, onLinkClick: ((String) -> Unit)? = null) {
    val colors = AppTheme.colors
    val baseStyle = MaterialTheme.typography.bodyMedium.copy(
        fontSize = 13.5.sp,
        lineHeight = 22.sp,
        color = MaterialTheme.colorScheme.onSurface
    )
    when (block) {
        is MdBlock.Heading -> {
            val size = when (block.level) {
                1 -> 19.sp
                2 -> 17.sp
                3 -> 15.5.sp
                else -> 14.5.sp
            }
            MarkdownInline(
                text = block.text,
                style = baseStyle.copy(
                    fontSize = size,
                    lineHeight = (size.value * 1.35f).sp,
                    fontWeight = FontWeight.Bold,
                    color = if (block.level <= 2) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface
                ),
                modifier = Modifier.padding(top = if (block.level <= 2) 4.dp else 2.dp),
                onLinkClick = onLinkClick
            )
        }
        is MdBlock.Paragraph -> {
            MarkdownInline(text = block.text, style = baseStyle, onLinkClick = onLinkClick)
        }
        is MdBlock.Quote -> {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(colors.fieldFill, RoundedCornerShape(10.dp))
                    .padding(horizontal = 10.dp, vertical = 8.dp)
            ) {
                Box(
                    modifier = Modifier
                        .width(3.dp)
                        .height(18.dp)
                        .background(MaterialTheme.colorScheme.primary, RoundedCornerShape(2.dp))
                )
                Column(modifier = Modifier.padding(start = 8.dp)) {
                    block.text.split('\n').forEachIndexed { idx, line ->
                        MarkdownInline(
                            text = line,
                            style = baseStyle.copy(
                                fontSize = 12.5.sp,
                                lineHeight = 20.sp,
                                color = colors.secondaryLabel
                            ),
                            modifier = if (idx == 0) Modifier else Modifier.padding(top = 4.dp),
                            onLinkClick = onLinkClick
                        )
                    }
                }
            }
        }
        is MdBlock.ListItem -> {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(start = (block.indent * 12).dp)
            ) {
                Text(
                    text = block.marker,
                    style = baseStyle,
                    color = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.width(if (block.marker == "•") 14.dp else 22.dp)
                )
                MarkdownInline(
                    text = block.text,
                    style = baseStyle,
                    modifier = Modifier.weight(1f),
                    onLinkClick = onLinkClick
                )
            }
        }
        is MdBlock.Code -> {
            CodeBlock(text = block.code)
        }
        is MdBlock.Rule -> {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(vertical = 4.dp)
                    .height(1.dp)
                    .background(colors.separator)
            )
        }
        is MdBlock.Table -> {
            val maxCols = block.rows.maxOfOrNull { it.size } ?: 0
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .horizontalScroll(rememberScrollState())
                    .background(colors.fieldFill, RoundedCornerShape(10.dp))
                    .padding(6.dp)
            ) {
                block.rows.forEachIndexed { rowIdx, row ->
                    Row(
                        modifier = Modifier
                            .background(if (rowIdx == 0) colors.card else Color.Transparent)
                            .padding(vertical = 3.dp)
                    ) {
                        for (c in 0 until maxCols) {
                            val cell = row.getOrElse(c) { "" }
                            MarkdownInline(
                                text = cell,
                                style = baseStyle.copy(
                                    fontSize = 11.5.sp,
                                    lineHeight = 17.sp,
                                    fontWeight = if (rowIdx == 0) FontWeight.SemiBold else FontWeight.Normal
                                ),
                                modifier = Modifier.width(124.dp).padding(horizontal = 4.dp),
                                onLinkClick = onLinkClick
                            )
                        }
                    }
                }
            }
        }
        is MdBlock.Image -> {
            if (block.src in skipImagePaths) return
            Text(
                text = "🖼 ${block.alt.ifBlank { "图片" }}",
                fontSize = 12.sp,
                color = colors.secondaryLabel,
                modifier = Modifier
                    .background(colors.fieldFill, RoundedCornerShape(8.dp))
                    .padding(horizontal = 8.dp, vertical = 4.dp)
            )
        }
    }
}

@Composable
fun MarkdownText(
    markdown: String,
    modifier: Modifier = Modifier,
    skipImagePaths: Set<String> = emptySet(),
    onLinkClick: ((String) -> Unit)? = null
) {
    val blocks = parseMarkdown(markdown)
    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(7.dp)
    ) {
        blocks.forEach { RenderBlock(it, skipImagePaths, onLinkClick) }
    }
}
