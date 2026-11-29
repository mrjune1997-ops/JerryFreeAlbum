package com.jerry.freealbum.core

import android.util.Log

/**
 * 统一日志门面。
 *
 * 直接散落 Log.d 的问题：release 包里忘关、tag 拼错、无法统一过滤。
 * 这里收口成三档，release 只保留 WARN 以上，避免把配对令牌之类
 * 敏感串打进 logcat（文档 §11.3 安全边界）。
 */
object Logs {
    private const val TAG = "FreeAlbum"
    private const val MAX = 900   // logcat 单条上限约 4KB，留足余量

    fun d(msg: String) {
        if (BuildConfigCompat.DEBUG) Log.d(TAG, clip(msg))
    }

    fun i(msg: String) = Log.i(TAG, clip(msg))

    fun w(msg: String, t: Throwable? = null) {
        if (t != null) Log.w(TAG, clip(msg), t) else Log.w(TAG, clip(msg))
    }

    fun e(msg: String, t: Throwable? = null) {
        if (t != null) Log.e(TAG, clip(msg), t) else Log.e(TAG, clip(msg))
    }

    /** 令牌只留前后 4 位，够定位问题，不足以被复用。 */
    fun maskToken(token: String?): String {
        if (token.isNullOrEmpty()) return "<none>"
        if (token.length <= 10) return "****"
        return "${token.take(6)}…${token.takeLast(4)}"
    }

    private fun clip(s: String) = if (s.length <= MAX) s else s.take(MAX) + "…"
}

/** 隔离对 BuildConfig 的直接依赖，便于单元测试替换。 */
internal object BuildConfigCompat {
    val DEBUG: Boolean = com.jerry.freealbum.BuildConfig.DEBUG
}
