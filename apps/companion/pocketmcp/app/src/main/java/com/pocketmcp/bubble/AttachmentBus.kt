package com.pocketmcp.bubble

import android.graphics.Bitmap
import android.util.Log
import java.util.concurrent.atomic.AtomicLong

/** 气泡输入栏的单个附件（已上传 PC 的路径 + 本地预览缩略图）。 */
data class AttachmentItem(
    val id: Long,
    val path: String,
    val name: String,
    val mime: String,
    val size: Long,
    val preview: Bitmap?,
    val createdAtMs: Long = System.currentTimeMillis(),
) {
    val kind: String
        get() = when {
            mime.startsWith("image/") -> "image"
            mime.startsWith("video/") -> "video"
            mime.startsWith("audio/") -> "audio"
            else -> "file"
        }
}

/** AttachmentPickerActivity 上传完成后 → 通知 BubbleOverlayService 刷新预览栏。 */
object AttachmentBus {
    @Volatile
    var listener: ((AttachmentItem) -> Unit)? = null
    @Volatile
    var updateListener: ((Long, String, Long) -> Unit)? = null
    @Volatile
    var removeListener: ((Long) -> Unit)? = null
    @Volatile
    var onPickerFinished: (() -> Unit)? = null

    private val seq = AtomicLong(1L)
    fun nextId(): Long = seq.getAndIncrement()
    fun publish(item: AttachmentItem) {
        Log.i("AttachBus", "publish id=${item.id} name=${item.name} path=${item.path} listener=${listener != null}")
        listener?.invoke(item)
    }
    fun publishUpdate(id: Long, path: String, size: Long) {
        Log.i("AttachBus", "update id=$id path=$path size=$size listener=${updateListener != null}")
        updateListener?.invoke(id, path, size)
    }
    fun publishFailed(id: Long) {
        Log.i("AttachBus", "failed id=$id listener=${removeListener != null}")
        removeListener?.invoke(id)
    }
}
