package com.pocketmcp.bubble

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Bundle
import android.provider.MediaStore
import android.provider.OpenableColumns
import androidx.core.content.FileProvider
import java.io.File

/** 透明中转 Activity：从气泡输入栏拉起系统拍照 / 文件选择（图片、视频、文件），
 *  读取字节 → 上传 PC bridge /v1/upload → 通过 AttachmentBus 把附件回传给气泡面板。 */
class AttachmentPickerActivity : Activity() {

    companion object {
        const val EXTRA_KIND = "kind"
        const val KIND_CAMERA = "camera"
        const val KIND_FILES = "files"
        private const val REQ_FILES = 101
        private const val REQ_CAMERA = 102
        private const val REQ_CAMERA_PERM = 103
    }

    private var cameraFile: File? = null
    private var finishedOnce = false

    override fun finish() {
        super.finish()
        if (!finishedOnce) {
            finishedOnce = true
            val cb = AttachmentBus.onPickerFinished
            AttachmentBus.onPickerFinished = null
            cb?.invoke()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState != null) return
        when (intent.getStringExtra(EXTRA_KIND)) {
            KIND_CAMERA -> {
                if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                    launchCamera()
                } else {
                    requestPermissions(arrayOf(Manifest.permission.CAMERA), REQ_CAMERA_PERM)
                }
            }
            KIND_FILES -> launchFiles()
            else -> finish()
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQ_CAMERA_PERM) {
            if (grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED) launchCamera() else finish()
        }
    }

    private fun launchCamera() {
        try {
            val dir = File(cacheDir, "captures").apply { mkdirs() }
            val file = File(dir, "capture_${System.currentTimeMillis()}.jpg")
            cameraFile = file
            val uri: Uri = FileProvider.getUriForFile(this, "com.pocketmcp.fileprovider", file)
            val i = Intent(MediaStore.ACTION_IMAGE_CAPTURE).apply {
                putExtra(MediaStore.EXTRA_OUTPUT, uri)
                addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION or Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            startActivityForResult(i, REQ_CAMERA)
        } catch (e: Exception) {
            finish()
        }
    }

    private fun launchFiles() {
        try {
            val i = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE)
                type = "*/*"
                putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
            }
            startActivityForResult(i, REQ_FILES)
        } catch (e: Exception) {
            finish()
        }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (resultCode != RESULT_OK) {
            finish()
            return
        }
        when (requestCode) {
            REQ_CAMERA -> {
                val f = cameraFile
                if (f == null || !f.exists()) { finish(); return }
                val name = f.name
                val mime = "image/jpeg"
                val id = AttachmentBus.nextId()
                // 立即读小图预览并发布占位卡片（上传在后台继续）
                val bytes = runCatching { f.readBytes() }.getOrNull()
                if (bytes == null) { finish(); return }
                AttachmentBus.publish(
                    AttachmentItem(
                        id = id, path = "", name = name, mime = mime,
                        size = bytes.size.toLong(), preview = decodeThumb(bytes),
                    )
                )
                Thread {
                    val uploadBytes = compressImage(bytes)
                    val path = runCatching {
                        NijiBridge.uploadFileSync(applicationContext, name, mime, uploadBytes)
                    }.getOrNull()
                    if (path != null) AttachmentBus.publishUpdate(id, path, uploadBytes.size.toLong())
                    else AttachmentBus.publishFailed(id)
                }.start()
                finish()
            }
            REQ_FILES -> {
                val uris = mutableListOf<Uri>()
                data?.data?.let { uris.add(it) }
                data?.clipData?.let { clip ->
                    for (i in 0 until clip.itemCount) clip.getItemAt(i)?.uri?.let { uris.add(it) }
                }
                if (uris.isEmpty()) { finish(); return }
                for (uri in uris) {
                    val (name, mime) = queryMeta(uri)
                    val id = AttachmentBus.nextId()
                    // 立即发布占位卡片（图片同步取缩略图；字节读取/上传后台进行）
                    val preview = if (mime.startsWith("image/")) decodeThumbFromUri(uri) else null
                    AttachmentBus.publish(
                        AttachmentItem(
                            id = id, path = "", name = name, mime = mime,
                            size = 0L, preview = preview,
                        )
                    )
                    Thread {
                        try {
                            val bytes = contentResolver.openInputStream(uri)?.use { it.readBytes() }
                            if (bytes == null) {
                                AttachmentBus.publishFailed(id); return@Thread
                            }
                            val uploadBytes = if (mime.startsWith("image/")) compressImage(bytes) else bytes
                            val path = NijiBridge.uploadFileSync(applicationContext, name, mime, uploadBytes)
                            if (path != null) AttachmentBus.publishUpdate(id, path, uploadBytes.size.toLong())
                            else AttachmentBus.publishFailed(id)
                        } catch (_: Exception) {
                            AttachmentBus.publishFailed(id)
                        }
                    }.start()
                }
                finish()
            }
        }
    }

    private fun queryMeta(uri: Uri): Pair<String, String> {
        var name = "file"
        contentResolver.query(uri, null, null, null, null)?.use { c ->
            if (c.moveToFirst()) {
                val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (idx >= 0) c.getString(idx)?.takeIf { it.isNotBlank() }?.let { name = it }
            }
        }
        val mime = contentResolver.getType(uri) ?: guessMime(name)
        return name to mime
    }

    private fun guessMime(name: String): String = when (name.substringAfterLast('.', "").lowercase()) {
        "jpg", "jpeg" -> "image/jpeg"
        "png" -> "image/png"
        "gif" -> "image/gif"
        "webp" -> "image/webp"
        "mp4" -> "video/mp4"
        "mov" -> "video/quicktime"
        "pdf" -> "application/pdf"
        "txt", "md" -> "text/plain"
        else -> "application/octet-stream"
    }

    /** 图片上传前压缩：长边 ≤1568px JPEG，显著减小体积提升上传速度。 */
    private fun compressImage(bytes: ByteArray): ByteArray {
        return try {
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return bytes
            var sample = 1
            val maxDim = maxOf(bounds.outWidth, bounds.outHeight)
            while (maxDim / sample > 1568) sample *= 2
            val bmp = BitmapFactory.decodeByteArray(
                bytes, 0, bytes.size,
                BitmapFactory.Options().apply { inSampleSize = sample }
            ) ?: return bytes
            val out = java.io.ByteArrayOutputStream()
            bmp.compress(android.graphics.Bitmap.CompressFormat.JPEG, 82, out)
            val compressed = out.toByteArray()
            if (compressed.isNotEmpty() && compressed.size < bytes.size) compressed else bytes
        } catch (_: Exception) {
            bytes
        } catch (_: OutOfMemoryError) {
            bytes
        }
    }

    private fun decodeThumbFromUri(uri: Uri): android.graphics.Bitmap? {
        return try {
            val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, opts) }
            var sample = 1
            val maxDim = maxOf(opts.outWidth, opts.outHeight)
            while (maxDim / sample > 320) sample *= 2
            val decodeOpts = BitmapFactory.Options().apply { inSampleSize = sample }
            contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, decodeOpts) }
        } catch (_: Exception) {
            null
        } catch (_: OutOfMemoryError) {
            null
        }
    }

    private fun decodeThumb(bytes: ByteArray): android.graphics.Bitmap? {
        return try {
            val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)
            var sample = 1
            val maxDim = maxOf(opts.outWidth, opts.outHeight)
            while (maxDim / sample > 320) sample *= 2
            val decodeOpts = BitmapFactory.Options().apply { inSampleSize = sample }
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size, decodeOpts)
        } catch (_: Exception) {
            null
        } catch (_: OutOfMemoryError) {
            null
        }
    }
}
