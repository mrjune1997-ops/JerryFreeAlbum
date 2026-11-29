package com.jerry.freealbum.core

/**
 * 局域网地址白名单。
 *
 * 存在的理由
 * ----------
 * `network_security_config` 只认精确主机名，不支持 CIDR，所以平台层
 * 无法把明文 HTTP 限制在私有网段（见 res/xml/network_security_config.xml）。
 * 而同步地址是扫码时才拿到的，构建期不可穷举。
 *
 * 于是把「只允许私有网段」这条约束移到应用层：任何请求发出前先过这里。
 * 这样即使配对二维码被篡改成公网地址，请求也会在本地被拒，
 * 数据不会离开局域网 —— 与文档 §11.3 的安全边界一致。
 */
object NetworkGuard {

    /**
     * 是否为本机/局域网地址。
     *
     * 覆盖 RFC1918 三段私有网段、回环段与链路本地段。
     * 刻意不接受:0.0.0.0（通配地址不是可连接目标）与 IPv6 全局地址，
     * 本项目不涉及 IPv6 局域网场景。
     */
    fun isLanAddress(host: String): Boolean {
        val h = host.trim().lowercase()
        if (h.isEmpty()) return false
        if (h == "localhost") return true

        val parts = h.split('.')
        if (parts.size != 4) return false
        val octets = parts.map { it.toIntOrNull() ?: return false }
        if (octets.any { it !in 0..255 }) return false

        val (a, b) = octets[0] to octets[1]
        return when {
            a == 127 -> true                       // 回环 127.0.0.0/8
            a == 10 -> true                        // 10.0.0.0/8
            a == 172 && b in 16..31 -> true        // 172.16.0.0/12
            a == 192 && b == 168 -> true           // 192.168.0.0/16
            a == 169 && b == 254 -> true           // 链路本地 169.254.0.0/16
            else -> false
        }
    }

    /** QR host must be a connectable private IPv4 address, not localhost or a hostname. */
    fun isPairingHost(host: String): Boolean =
        host == host.trim() && !host.equals("localhost", ignoreCase = true) && isLanAddress(host)

    /**
     * Validate the Windows QR contract before any network request is made.
     * Windows emits v/h/p/t/n; unknown JSON keys remain forward-compatible.
     */
    fun validatePairingPayload(
        version: Int,
        host: String,
        port: Int,
        token: String,
        hostName: String,
    ): Boolean = version == 1 &&
        isPairingHost(host) &&
        port in 1..65535 &&
        token.matches(Regex("[A-Za-z0-9_-]{1,128}")) &&
        hostName.length <= 64 &&
        hostName.none { it.isISOControl() }

    /**
     * 校验并返回 baseUrl；不属于局域网则抛 [InsecureHostException]。
     *
     * 统一在这里拼 URL，避免各处手写 "http://$h:$p" 时漏掉校验。
     */
    fun baseUrl(host: String, port: Int): String {
        require(port in 1..65535) { "端口不合法: $port" }
        if (!isLanAddress(host)) throw InsecureHostException(host)
        return "http://$host:$port"
    }
}

/** 目标地址不在允许的局域网范围内。属于配置/扫码内容问题，不可重试。 */
class InsecureHostException(val host: String) :
    IllegalArgumentException("拒绝连接非局域网地址: $host")
