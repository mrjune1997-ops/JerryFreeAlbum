package com.jerry.freealbum.core

/**
 * 面向用户的错误。每条都必须能回答「下一步做什么」（文档 §8.1）。
 *
 * **必须继承 Exception**，原因有三，缺一都编译不过：
 *  1. 配对流程里用 `throw AppError.NotSyncService` 主动中断；
 *  2. 网络层用 `catch (e: AppError) { throw e }` 原样上抛；
 *  3. [Network] 子类调 `initCause(cause)`，那是 Throwable 的方法。
 * 早前把它写成纯 `sealed class`（不继承任何 Throwable），
 * 会让 `throw` 与 `initCause` 同时报类型错误。
 *
 * 多语言
 * ------
 * 错误在数据层产生，而数据层不知道当前界面语言 —— 也不该知道。
 * 所以这里携带的是**语言键** [messageKey] 与可选参数 [messageArgs]，
 * 由界面层用当前语言解析（见 [text]）。
 * 如果直接存中文串，切换语言后所有错误提示仍然是中文。
 *
 * [userMessage] 保留给日志与兜底：日志要的是人能直接读的一行，
 * 而不是一个键名；万一某个键在语言包里缺失，退回中文也比
 * 在界面上露出 `pair.timeout` 这样的原始键容易理解。
 */
sealed class AppError(
    val code: String,
    open val userMessage: String,
    /** 语言包里的键；界面用它取当前语言的文案。 */
    val messageKey: String?,
    val messageArgs: List<String> = emptyList(),
) : Exception(userMessage) {

    /**
     * 服务端返回的业务错误，带 code 便于日志定位。
     *
     * [messageKey] 可选：服务端自己给的中文文案无法翻译，
     * 但「电脑没有返回画册列表」这类由本机判断出来的情况，
     * 键在本地，能翻。两种并存，所以它是可空参数而不是必填。
     */
    class Server(
        val httpStatus: Int,
        val serverCode: String,
        override val userMessage: String,
        messageKey: String? = null,
        args: List<String> = emptyList(),
    ) : AppError(serverCode, userMessage, messageKey, args)

    /** 网络层失败，已按场景翻译成人话。 */
    class Network(
        key: String,
        cause: Throwable? = null,
        args: List<String> = emptyList(),
    ) : AppError("NETWORK", FALLBACK[key] ?: "网络连接失败", key, args) {
        init {
            if (cause != null) initCause(cause)
        }
    }

    /** 令牌失效（401）：需要重新扫码，但本地数据保留（文档 §8.7）。 */
    object Unauthorized : AppError(
        "UNAUTHORIZED",
        "电脑已更换或设备已被移除，需要重新配对",
        "pair.removed",
    )

    /** 存储空间不足（文档 §8.3）。 */
    class DiskFull(
        needBytes: Long,
        freeBytes: Long = 0L,
    ) : AppError(
        "DISK_FULL",
        "存储空间不足：需要 ${formatBytes(needBytes)}，可用 ${formatBytes(freeBytes)}",
        "error.disk_full",
        listOf(formatBytes(needBytes), formatBytes(freeBytes)),
    )

    /** 目标的不是画册服务：扫码扫到了别的二维码。 */
    object NotSyncService : AppError(
        "NOT_SYNC_SERVICE",
        "这个二维码不是画册服务的，请在电脑上点「手机同步」重新生成",
        "pair.wrong_qr",
    )

    /** 服务端版本与 APP 不兼容。 */
    class VersionMismatch(val serverVersion: String) : AppError(
        "VERSION_MISMATCH",
        "电脑端版本较新（$serverVersion），请先升级 APP",
        "pair.server_newer",
        listOf(serverVersion),
    )

    /**
     * 取当前语言下的文案。
     *
     * 没有 key（服务端自带的业务错误）时原样返回服务端文案 ——
     * 那是服务端按自己的语言给的，本地无从翻译，也不该假装能翻译。
     */
    fun text(strings: Strings): String {
        val key = messageKey ?: return userMessage
        if (!strings.has(key)) return userMessage
        return if (messageArgs.isEmpty()) {
            strings[key]
        } else {
            strings.format(key, *messageArgs.toTypedArray())
        }
    }

    companion object {
        /**
         * 字节格式化。
         *
         * 单位（GB/MB）本身不翻译：国际电工符号在六种语言里写法一致，
         * 而把 GB 译成「吉字节」反而让习惯了 GB 的人认不出来。
         */
        fun formatBytes(bytes: Long): String = when {
            bytes >= 1024L * 1024 * 1024 ->
                "%.1f GB".format(bytes / (1024.0 * 1024 * 1024))
            bytes >= 1024L * 1024 ->
                "%.0f MB".format(bytes / (1024.0 * 1024))
            else -> "%.0f KB".format(bytes / 1024.0)
        }

        /**
         * 语言包缺失时的兜底文案。
         *
         * 这些串同时被写进异常消息与日志，所以必须是能直接读的中文，
         * 不能是键名。正常情况下界面走 [text]，永远用不到这里。
         */
        private val FALLBACK = mapOf(
            "pair.timeout" to "连接超时。请确认手机和电脑在同一个 WiFi，电脑上的同步服务处于开启状态",
            "pair.no_response" to "电脑上的同步服务没有响应。请在电脑上重新点「开启」，或检查防火墙",
            "pair.not_found" to "找不到这个地址。二维码可能已失效，请重新扫码",
            "pair.mobile_data" to "手机连不上电脑。请关闭移动数据，改用与电脑相同的 WiFi",
            "pair.closed" to "电脑上的同步服务已关闭。请在电脑上重新启动同步",
            "pair.network" to "网络连接失败。请检查是否与电脑处在同一个 WiFi",
        )
    }
}

/**
 * 把网络异常翻译成「用户能照着做」的文案。
 *
 * 文档 §8.1 的核心要求：每条错误都要给出下一步，不能只显示错误码。
 * 这里按 SocketTimeout / ConnectException / UnknownHost 分三类，
 * 因为三者的处置动作完全不同（等一等 / 检查同一 WiFi / 检查地址）。
 */
object ErrorTranslator {

    fun fromNetwork(t: Throwable): AppError {
        val msg = (t.message ?: "").lowercase()
        return when {
            t is java.net.SocketTimeoutException -> AppError.Network("pair.timeout", t)

            t is java.net.ConnectException -> AppError.Network("pair.no_response", t)

            t is java.net.UnknownHostException -> AppError.Network("pair.not_found", t)

            t is java.net.NoRouteToHostException -> AppError.Network("pair.mobile_data", t)

            msg.contains("econnrefused") -> AppError.Network("pair.closed", t)

            msg.contains("timeout") -> AppError.Network("pair.timeout", t)

            else -> AppError.Network("pair.network", t)
        }
    }
}
