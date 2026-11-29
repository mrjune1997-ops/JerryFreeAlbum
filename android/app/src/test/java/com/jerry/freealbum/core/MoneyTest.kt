package com.jerry.freealbum.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * 金额格式化测试。
 *
 * 用整数运算拼字符串而不是 `String.format("%.2f", cents/100.0)`，
 * 就是为了避开二进制浮点的尾差。这里用几个典型值把这个保证钉住。
 */
class MoneyTest {

    @Test
    fun `两位小数币种`() {
        assertEquals("¥128.00", Money.format(12800, "CNY"))
        assertEquals("¥0.01", Money.format(1, "CNY"))
        assertEquals("¥0.99", Money.format(99, "CNY"))
        assertEquals("$12.34", Money.format(1234, "USD"))
    }

    @Test
    fun `零小数币种不显示小数位`() {
        // 日元/韩元没有小数概念，显示 128.00 会让客户以为是 128 円 0 分
        assertEquals("¥128", Money.format(12800, "JPY"))
        assertEquals("₩1500", Money.format(150000, "KRW"))
    }

    @Test
    fun `大额不丢精度`() {
        // 12345 分 = 123.45；若用 Double 相除可能出现 123.44999…
        assertEquals("¥123.45", Money.format(12345, "CNY"))
        assertEquals("¥99999.99", Money.format(9999999, "CNY"))
    }

    @Test
    fun `负数保留符号`() {
        // 折后价理论上可能出现负数（异常数据），至少要看得出来
        assertEquals("-¥12.00", Money.format(-1200, "CNY"))
        assertEquals("-¥12", Money.format(-1200, "JPY"))
    }

    @Test
    fun `未知币种退回代码本身`() {
        // 不能因为查不到符号就吞掉信息 —— 显示 XXX 比显示 ¥ 更诚实
        assertEquals("XXX12.00", Money.format(1200, "XXX"))
        assertEquals("XXX", Money.symbol("XXX"))
    }

    @Test
    fun `币种大小写不敏感`() {
        assertEquals("¥12.00", Money.format(1200, "cny"))
        assertEquals("$12.00", Money.format(1200, "usd"))
    }

    @Test
    fun `汇率缺失时不做折算`() {
        // 返回 null 让调用方隐藏对比行，而不是显示 0
        assertNull(Money.convert(12800, "CNY", "USD", null))
        assertNull(Money.convert(12800, "CNY", "USD", 0.0))
        assertNull(Money.convert(12800, "CNY", "USD", -1.0))
    }

    @Test
    fun `同币种折算返回原值`() {
        assertEquals(12800, Money.convert(12800, "CNY", "CNY", 7.2))
        assertEquals(12800, Money.convert(12800, "CNY", "cny", 7.2))
    }

    @Test
    fun `跨币种按每单位外币的本币数折算`() {
        // rate = 7.2 表示 1 USD = 7.2 CNY，所以 720 CNY → 100 USD
        assertEquals(10000, Money.convert(72000, "CNY", "USD", 7.2))
    }
}
