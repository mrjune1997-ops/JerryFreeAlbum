package com.jerry.freealbum.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 价格语义测试。
 *
 * 这一层是全项目最容易出错、出错代价最高的地方：
 * 把「未定价」显示成 ¥0.00，客户会当场认为产品是白送的。
 * 所以四种状态各有独立用例，且覆盖两条覆盖规则。
 */
class PricePolicyTest {

    @Test
    fun `带汇率计算守住询价和册级隐藏语义`() {
        val quote = RateQuote.fromPer100("USD", 720.0)!!
        assertEquals(PriceDisplay.Inquiry, PricePolicy.resolveWithRate(null, true, true, false, "CNY", quote))
        assertEquals(PriceDisplay.HiddenByAlbum, PricePolicy.resolveWithRate(10000, true, false, false, "CNY", quote))
        assertEquals(PriceDisplay.PlaceholderZero, PricePolicy.resolveWithRate(0, true, true, true, "CNY", quote))
    }

    @Test
    fun `汇率牌价按百单位转换`() {
        val quote = RateQuote.fromPer100("USD", 720.0)!!
        assertEquals(
            PriceDisplay.Amount(1389, "USD", "$13.89"),
            PricePolicy.resolveWithRate(10000, true, true, false, "CNY", quote),
        )
    }

    @Test
    fun `同币种汇率不改变原价`() {
        val quote = RateQuote.fromPer100("CNY", 720.0)!!
        assertEquals(
            PriceDisplay.Amount(12800, "CNY", "¥128.00"),
            PricePolicy.resolveWithRate(12800, true, true, false, "CNY", quote),
        )
    }

    private fun resolve(
        cents: Int?,
        visible: Boolean = true,
        albumShow: Boolean = true,
        allZero: Boolean = false,
        currency: String = "CNY",
    ) = PricePolicy.resolve(cents, visible, albumShow, allZero, currency)

    @Test
    fun `未定价显示询价而不是零元`() {
        val d = resolve(null)
        assertEquals(PriceDisplay.Inquiry, d)
    }

    @Test
    fun `已定价为零是独立状态`() {
        val d = resolve(0)
        assertEquals(
            PriceDisplay.Amount(cents = 0, currency = "CNY", text = "¥0.00"),
            d,
        )
    }

    @Test
    fun `正常报价带币种符号`() {
        val d = resolve(12800)
        assertEquals(PriceDisplay.Amount(12800, "CNY", "¥128.00"), d)
    }

    @Test
    fun `册级开关关闭时一律隐藏`() {
        assertEquals(PriceDisplay.HiddenByAlbum, resolve(12800, albumShow = false))
        assertEquals(PriceDisplay.HiddenByAlbum, resolve(null, albumShow = false))
        assertEquals(PriceDisplay.HiddenByAlbum, resolve(0, albumShow = false))
    }

    @Test
    fun `册级开关优先于单品开关`() {
        // 单品明令隐藏，但册级总开关关掉时也应走 HiddenByAlbum ——
        // 语义是「这本画册就不报价」，与单品设置无关。
        assertEquals(
            PriceDisplay.HiddenByAlbum,
            resolve(12800, visible = false, albumShow = false),
        )
    }

    @Test
    fun `单品不可见时询价`() {
        assertEquals(PriceDisplay.Inquiry, resolve(12800, visible = false))
    }

    @Test
    fun `全零保护把零价降级为占位`() {
        // 全零册里 0 不能显示成 ¥0.00，否则满屏「免费」
        assertEquals(PriceDisplay.PlaceholderZero, resolve(0, allZero = true))
    }

    @Test
    fun `全零保护不影响真实报价`() {
        // allZero 只是「整册都是零」的兜底，不该连非零价也一起降级
        val d = resolve(12800, allZero = true)
        assertTrue(d is PriceDisplay.Amount)
        assertEquals(12800, (d as PriceDisplay.Amount).cents)
    }

    @Test
    fun `只有正数报价才能进分享卡片`() {
        assertFalse(PricePolicy.shareable(PriceDisplay.Inquiry))
        assertFalse(PricePolicy.shareable(PriceDisplay.HiddenByAlbum))
        assertFalse(PricePolicy.shareable(PriceDisplay.PlaceholderZero))
        // 零价虽然是 Amount，但分享出去等于说「这个不要钱」
        assertFalse(PricePolicy.shareable(resolve(0)))
        assertTrue(PricePolicy.shareable(resolve(12800)))
    }
}
