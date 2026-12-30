package com.pocketmcp.tools

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.media.projection.MediaProjectionManager
import android.os.Bundle

/** 透明中转 Activity：请求系统 MediaProjection 截图授权并回传结果。 */
class ScreenCaptureActivity : Activity() {

    companion object {
        private const val REQ_CAPTURE = 2001
        fun launch(context: Context) {
            runCatching {
                context.startActivity(
                    Intent(context, ScreenCaptureActivity::class.java).apply {
                        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_MULTIPLE_TASK)
                    }
                )
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState != null) return
        val mgr = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        @Suppress("DEPRECATION")
        startActivityForResult(mgr.createScreenCaptureIntent(), REQ_CAPTURE)
    }

    @Suppress("DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == REQ_CAPTURE) {
            if (resultCode == RESULT_OK && data != null) {
                ScreenCaptureManager.setConsent(resultCode, data)
            } else {
                ScreenCaptureManager.cancelConsent()
            }
            finish()
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        if (isFinishing) {
            // Finish without consent callback (e.g. back pressed) → unblock waiter.
            if (!ScreenCaptureManager.hasConsent()) ScreenCaptureManager.cancelConsent()
        }
    }
}
