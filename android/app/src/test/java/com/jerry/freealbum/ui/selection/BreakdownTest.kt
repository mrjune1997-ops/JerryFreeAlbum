package com.jerry.freealbum.ui.selection

import com.jerry.freealbum.core.Strings
import com.jerry.freealbum.data.remote.InstallmentDto
import com.jerry.freealbum.data.remote.TotalsDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 报价构成（金额分解）的行生成逻辑。
 *
 * 为什么值得单测
 * -------------
 * 这些行里的每个数字都是给客户看的，而且**符号和顺序**本身就是信息：
 * 折扣必须是负的、税必须在合计之前、有分期就不能再列一遍定金尾款。
 * 在真机上点一遍只能看到某一种组合；这里把组合穷举出来，
 * 免得「加了分期之后定金又冒出来」这种错要等客户指出来才发现。
 *
 * 文案用中文写死：本测试考的是**取哪一行、什么符号**，
 * 不是翻译。译文是否齐全由 `tools/check_android_i18n.py` 负责。
 */
class BreakdownTest {

    private val strings = Strings(
        mapOf(
            "sel.total" to "合计",
            "sel.bd_subtotal" to "小计",
            "sel.bd_line_discount" to "行折扣让利",
            "sel.bd_order_discount" to "整单减免",
            "sel.bd_freight" to "运费",
            "sel.bd_tax" to "税额（{p}%）",
            "sel.bd_tax_included" to "其中税额（含税 {p}%）",
            "sel.bd_deposit" to "定金（{p}%）",
            "sel.bd_balance" to "尾款",
            "sel.bd_capped" to "比例合计超过 100%，已按 100% 分配",
        )
    )

    private fun totals(
        gross: Long = 30000,
        lineDiscount: Long = 0,
        subtotal: Long = 30000,
        orderDiscount: Long = 0,
        freight: Long = 0,
        taxPercent: Double = 0.0,
        tax: Long = 0,
        taxIncluded: Boolean = false,
        total: Long = 30000,
        depositPercent: Double = 0.0,
        deposit: Long = 0,
        balance: Long = 0,
        installments: List<InstallmentDto> = emptyList(),
        capped: Boolean = false,
    ) = TotalsDto(
        qtyTotal = 3,
        grossCents = gross,
        lineDiscountCents = lineDiscount,
        subtotalCents = subtotal,
        orderDiscountCents = orderDiscount,
        afterDiscountCents = subtotal - orderDiscount,
        freightCents = freight,
        taxableCents = subtotal - orderDiscount + freight,
        taxPercent = taxPercent,
        taxCents = tax,
        taxIncluded = taxIncluded,
        totalCents = total,
        depositPercent = depositPercent,
        depositCents = deposit,
        balanceCents = balance,
        installments = installments,
        installmentCapped = capped,
    )

    @Test
    fun `没有任何调整项时只有小计和合计`() {
        val lines = breakdownLines(totals(), strings)
        val labels = lines.filter { !it.rule }.map { it.label }
        assertEquals(listOf("小计", "合计"), labels)
        assertEquals(1, lines.count { it.rule })
    }

    @Test
    fun `分隔线在合计之前`() {
        val lines = breakdownLines(totals(freight = 3000, total = 33000), strings)
        val iRule = lines.indexOfFirst { it.rule }
        val iTotal = lines.indexOfFirst { it.emphasis }
        assertTrue("分隔线必须存在", iRule >= 0)
        assertTrue("合计必须在分隔线之后", iTotal > iRule)
    }

    @Test
    fun `折扣是负数并排在对应位置`() {
        val lines = breakdownLines(
            totals(lineDiscount = 3000, subtotal = 27000, orderDiscount = 2000,
                freight = 3000, taxPercent = 10.0, tax = 2800, total = 30800),
            strings,
        )
        val idx = lines.map { it.label }
        // 行折扣在小计之前，整单减免在小计之后、运费之前
        assertTrue(idx.indexOf("行折扣让利") < idx.indexOf("小计"))
        assertTrue(idx.indexOf("小计") < idx.indexOf("整单减免"))
        assertTrue(idx.indexOf("整单减免") < idx.indexOf("运费"))

        assertTrue(lines[indexOfLabel(lines, "行折扣让利")].negate)
        assertTrue(lines[indexOfLabel(lines, "整单减免")].negate)
        assertFalse(lines[indexOfLabel(lines, "运费")].negate)
    }

    @Test
    fun `含税与不含税的标签不同`() {
        val outTax = breakdownLines(totals(taxPercent = 10.0, tax = 3000), strings)
        assertEquals("税额（10%）", outTax[indexOfLabel(outTax, "税额（10%）")].label)

        val incTax = breakdownLines(
            totals(taxPercent = 12.5, tax = 3000, taxIncluded = true), strings)
        val lab = incTax.first { it.label.startsWith("其中税额") }.label
        assertEquals("其中税额（含税 12.5%）", lab)
    }

    @Test
    fun `有分期时不再列定金尾款`() {
        val lines = breakdownLines(
            totals(
                depositPercent = 30.0, deposit = 9000, balance = 21000,
                installments = listOf(
                    InstallmentDto(index = 1, label = "T/T", percent = 30.0, cents = 9000),
                    InstallmentDto(index = 2, label = "余额", percent = 0.0, cents = 21000),
                ),
            ),
            strings,
        )
        val labels = lines.map { it.label }
        assertFalse("分期单里不该再出现定金行", labels.any { it.startsWith("定金") })
        assertFalse("分期单里不该再出现尾款行", labels.contains("尾款"))
        // 第一期带百分比，余额那条没有百分比就不该硬拼一个（0%）
        assertTrue(labels.contains("T/T（30%）"))
        assertTrue(labels.contains("余额"))
    }

    @Test
    fun `分期比例超上限时给出提示`() {
        val lines = breakdownLines(
            totals(
                installments = listOf(
                    InstallmentDto(index = 1, label = "第 1 期", percent = 60.0, cents = 18000),
                ),
                capped = true,
            ),
            strings,
        )
        val note = lines.firstOrNull { it.note }
        assertTrue("超上限必须有提示行", note != null)
        assertEquals("比例合计超过 100%，已按 100% 分配", note!!.label)
    }

    @Test
    fun `定金与尾款两行都在`() {
        val lines = breakdownLines(
            totals(depositPercent = 30.0, deposit = 9000, balance = 21000), strings)
        val dep = lines[indexOfLabel(lines, "定金（30%）")]
        val bal = lines[indexOfLabel(lines, "尾款")]
        assertEquals(9000L, dep.cents)
        assertEquals(21000L, bal.cents)
        assertTrue(dep.muted && bal.muted)
    }

    @Test
    fun `没有定金也没有分期时不出现这两行`() {
        val labels = breakdownLines(totals(), strings).map { it.label }
        assertFalse(labels.any { it.startsWith("定金") })
        assertFalse(labels.contains("尾款"))
    }

    @Test
    fun `百分比按桌面端口径修剪`() {
        assertEquals("10", trimPercent(10.0))
        assertEquals("12.5", trimPercent(12.5))
        assertEquals("0", trimPercent(0.0))
        assertEquals("100", trimPercent(100.0))
    }

    @Test
    fun `只有定金时也要显示构成`() {
        // 纸面 PI 上印着「定金 / 尾款」，手机上不显示的话，
        // 客户当场问「定金多少」，销售只能翻电脑。
        assertTrue(needsBreakdown(totals(depositPercent = 30.0, deposit = 9000, balance = 21000)))
    }

    @Test
    fun `什么都没有时不显示构成`() {
        assertFalse(needsBreakdown(totals()))
    }

    @Test
    fun `有运费就显示构成`() {
        assertTrue(needsBreakdown(totals(freight = 3000, total = 33000)))
    }

    @Test
    fun `金额一律取自下发的合计不自己乘`() {
        // 明细 3 件 × 100.00 看起来该是 300.00，
        // 但电脑算出来 308.00（含运费与税）。界面必须显示 308.00。
        val t = totals(gross = 30000, subtotal = 30000, freight = 3000,
            taxPercent = 10.0, tax = 2800, total = 30800)
        val lines = breakdownLines(t, strings)
        assertEquals(30800L, lines.first { it.emphasis }.cents)
    }

    private fun indexOfLabel(lines: List<BdLine>, label: String): Int {
        val i = lines.indexOfFirst { it.label == label }
        assertTrue("没找到行：$label（实际 ${lines.map { it.label }}）", i >= 0)
        return i
    }
}
