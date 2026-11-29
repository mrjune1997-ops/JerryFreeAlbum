package com.jerry.freealbum.core

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 局域网白名单测试。
 *
 * 这是唯一的「数据不出局域网」技术防线（见 NetworkGuard 注释）。
 * 一旦这里放行了公网地址，配对二维码被篡改就能把整册产品图与价格
 * 导出到外网 —— 所以边界值必须逐条钉住。
 */
class NetworkGuardTest {

    @Test
    fun `RFC1918 三段私有网段放行`() {
        assertTrue(NetworkGuard.isLanAddress("10.0.0.1"))
        assertTrue(NetworkGuard.isLanAddress("10.255.255.254"))
        assertTrue(NetworkGuard.isLanAddress("172.16.0.1"))
        assertTrue(NetworkGuard.isLanAddress("172.31.255.254"))
        assertTrue(NetworkGuard.isLanAddress("192.168.0.1"))
        assertTrue(NetworkGuard.isLanAddress("192.168.1.100"))
    }

    @Test
    fun `回环与链路本地放行`() {
        assertTrue(NetworkGuard.isLanAddress("127.0.0.1"))
        assertTrue(NetworkGuard.isLanAddress("localhost"))
        assertTrue(NetworkGuard.isLanAddress("169.254.1.1"))
    }

    @Test
    fun `172 段边界不外溢`() {
        // 172.16.0.0/12 只覆盖第二段 16..31
        assertFalse(NetworkGuard.isLanAddress("172.15.255.255"))
        assertFalse(NetworkGuard.isLanAddress("172.32.0.1"))
        assertFalse(NetworkGuard.isLanAddress("172.0.0.1"))
    }

    @Test
    fun `公网地址一律拒绝`() {
        assertFalse(NetworkGuard.isLanAddress("8.8.8.8"))
        assertFalse(NetworkGuard.isLanAddress("1.1.1.1"))
        assertFalse(NetworkGuard.isLanAddress("203.0.113.5"))
    }

    @Test
    fun `相似前缀不能误放行`() {
        // 「192.168」开头但段数不对、或第二段不对，都不该被当成内网
        assertFalse(NetworkGuard.isLanAddress("192.169.1.1"))
        assertFalse(NetworkGuard.isLanAddress("10.0.0"))
        assertFalse(NetworkGuard.isLanAddress("192.168.1.1.1"))
    }

    @Test
    fun `非法输入不崩溃且拒绝`() {
        assertFalse(NetworkGuard.isLanAddress(""))
        assertFalse(NetworkGuard.isLanAddress("   "))
        assertFalse(NetworkGuard.isLanAddress("abc"))
        assertFalse(NetworkGuard.isLanAddress("192.168.1.256"))
        assertFalse(NetworkGuard.isLanAddress("192.168.1.-1"))
        // 0.0.0.0 是通配地址，不是可连接目标
        assertFalse(NetworkGuard.isLanAddress("0.0.0.0"))
    }

    @Test
    fun `域名形式一律拒绝`() {
        // 只接受点分十进制与 localhost，避免通过 DNS 绕到公网
        assertFalse(NetworkGuard.isLanAddress("evil.example.com"))
        assertFalse(NetworkGuard.isLanAddress("192.168.1.1.nip.io"))
    }

    @Test
    fun `端口非法时抛异常`() {
        val bad = listOf(0, -1, 65536)
        for (p in bad) {
            val threw = try {
                NetworkGuard.baseUrl("192.168.1.1", p)
                false
            } catch (e: IllegalArgumentException) {
                true
            }
            assertTrue("端口 $p 应当被拒绝", threw)
        }
    }

    @Test
    fun `Windows QR 参数严格校验`() {
        assertTrue(NetworkGuard.validatePairingPayload(1, "192.168.1.24", 8899, "a7f3c9e2d1b4", "JERRY-PC"))
        assertTrue(NetworkGuard.validatePairingPayload(1, "10.0.0.3", 8918, "dt_abc-123_X", "销售电脑"))
        assertFalse(NetworkGuard.validatePairingPayload(2, "192.168.1.24", 8899, "token", "PC"))
        assertFalse(NetworkGuard.validatePairingPayload(1, "localhost", 8899, "token", "PC"))
        assertFalse(NetworkGuard.validatePairingPayload(1, "192.168.1.24", 0, "token", "PC"))
        assertFalse(NetworkGuard.validatePairingPayload(1, "192.168.1.24", 65536, "token", "PC"))
        assertFalse(NetworkGuard.validatePairingPayload(1, "192.168.1.24", 8899, "token with spaces", "PC"))
        // 这里必须是真正的换行符（Kotlin 里写 "\n"），
        // 写成 "\\n" 得到的是反斜杠 + 字母 n，不含任何控制字符，
        // 断言就会变成「期望拒绝一个完全合法的字符串」而永远失败。
        assertFalse(NetworkGuard.validatePairingPayload(1, "192.168.1.24", 8899, "token", "Bad\nPC"))
    }

    @Test
    fun `合法地址拼出正确 baseUrl`() {
        assertTrue(
            NetworkGuard.baseUrl("192.168.1.5", 8899) == "http://192.168.1.5:8899"
        )
    }
}
