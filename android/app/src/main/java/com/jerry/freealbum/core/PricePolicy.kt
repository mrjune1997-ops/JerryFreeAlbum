package com.jerry.freealbum.core

/**
 * 价格语义。
 *
 * 这是全项目最容易出错的地方，PC 端已有明确约定（mobile_api.py 头注释），
 * 手机端必须逐字对齐：
 *
 *   priceCents == null  → 未定价，显示「询价」，不显示数字
 *   priceCents == 0     → 已定价为零（占位/赠品），可显示 0.00
 *   priceCents >  0     → 正常报价
 *
 * 加两条覆盖规则：
 *   1. 册级 showPrice == false 时，一律「询价」——这是对外报价总开关。
 *   2. 全零保护：all_zero 为真时默认降级为「询价」，避免满屏 ¥0.00
 *      被客户理解成白送（文档 §4.4 / §8.4）。
 *
 * 用 sealed class 而不是「传一堆 boolean」的原因：
 * 调用点必须穷举四种状态，编译器替我们守着，新增状态不会静默漏渲染。
 */
sealed interface PriceDisplay {

    /** 未定价：显示灰底「询价」。 */
    data object Inquiry : PriceDisplay

    /** 册级开关关闭，强制询价。 */
    data object HiddenByAlbum : PriceDisplay

    /** 全零占位：显示「询价」，并保留原始 0 值以便调试与分享卡片剔除。 */
    data object PlaceholderZero : PriceDisplay

    /** 正常报价，携带格式化后的金额与币种。 */
    data class Amount(val cents: Int, val currency: String, val text: String) : PriceDisplay
}

object PricePolicy {

    /**
     * 决定单个产品该怎么显示价格。
     *
     * @param priceCents    接口原样给的 `price_cents`，null 表示未定价
     * @param priceVisible  单品是否允许显示价格
     * @param albumShowPrice 册级「对外报价总开关」
     * @param allZero       整册是否处于全零占位状态
     * @param currency      要显示在数字前面的币种（未换算时 = 画册本币）
     */
    fun resolve(
        priceCents: Int?,
        priceVisible: Boolean,
        albumShowPrice: Boolean,
        allZero: Boolean,
        currency: String,
    ): PriceDisplay = when {
        !albumShowPrice -> PriceDisplay.HiddenByAlbum
        !priceVisible -> PriceDisplay.Inquiry
        priceCents == null -> PriceDisplay.Inquiry
        // 全零占位：即使单品 priceVisible=true 也不给客户看 0.00。
        allZero && priceCents == 0 -> PriceDisplay.PlaceholderZero
        else -> PriceDisplay.Amount(priceCents, currency, Money.format(priceCents, currency))
    }

    /**
     * 带手动汇率的价格解析。
     *
     * 与原版 [resolve] 的区别只在「拿到数字之后」：
     * 前四道门（册开关 / 单品可见 / 未定价 / 全零）的判断完全一致 ——
     * 汇率只改变**换算口径**，不应该让一个本该「询价」的产品
     * 因为填了汇率就突然有了价格。
     *
     * @param quote 手动汇率。null 表示未录入，按本币原价显示。
     */
    fun resolveWithRate(
        priceCents: Int?,
        priceVisible: Boolean,
        albumShowPrice: Boolean,
        allZero: Boolean,
        baseCurrency: String,
        quote: RateQuote?,
    ): PriceDisplay {
        val base = resolve(
            priceCents = priceCents,
            priceVisible = priceVisible,
            albumShowPrice = albumShowPrice,
            allZero = allZero,
            currency = baseCurrency,
        )
        // 只有「真的要显示金额」时才换算。
        // Inquiry / HiddenByAlbum / PlaceholderZero 直接透传，
        // 免得把「未定价」错算成 0 然后显示出来。
        if (base !is PriceDisplay.Amount) return base
        val q = quote ?: return base
        if (q.targetCurrency.equals(baseCurrency, ignoreCase = true)) return base

        val converted = Money.convert(base.cents, baseCurrency, q.targetCurrency, q.ratePerUnit)
            // 汇率异常（<=0）时宁可显示本币原价，也不要显示空白：
            // 客户看到「询价」会以为没报价，而实际只是汇率没填对。
            ?: return base
        return PriceDisplay.Amount(
            cents = converted,
            currency = q.targetCurrency,
            text = Money.format(converted, q.targetCurrency),
        )
    }

    /** 该产品是否可以出现在分享卡片上（价格未录入则不带价格）。 */
    fun shareable(display: PriceDisplay): Boolean =
        display is PriceDisplay.Amount && display.cents > 0
}

/**
 * 一条可用的汇率。
 *
 * 由 [RateOverrideEntity] 的「100 外币 = x 本币」换算成「1 外币 = ? 本币」，
 * 因为 [Money.convert] 的口径是后者。这个转换只在这里做一次，
 * 避免每个调用点各自除 100（除以 100 写错了不会报错，只会价格差两个数量级）。
 */
data class RateQuote(
    val targetCurrency: String,
    /** 1 单位目标币 = 多少本币。 */
    val ratePerUnit: Double,
) {
    companion object {
        /** 银行牌价的计价单位：100 外币。与 PC 端 BOC_DIVISOR 一致。 */
        const val PER_UNIT = 100.0

        fun fromPer100(targetCurrency: String, per100: Double): RateQuote? =
            if (per100 <= 0.0) null else RateQuote(targetCurrency, per100 / PER_UNIT)
    }
}

object Money {

    /** 币种符号。未知币种退回代码本身，不吞掉信息。 */
    private val SYMBOLS = mapOf(
        "CNY" to "¥", "RMB" to "¥", "USD" to "$", "EUR" to "€",
        "JPY" to "¥", "GBP" to "£", "HKD" to "HK$", "AUD" to "A$",
        "CAD" to "C$", "RUB" to "₽", "KRW" to "₩", "SGD" to "S$",
    )

    fun symbol(currency: String): String =
        SYMBOLS[currency.uppercase()] ?: currency.uppercase()

    /**
     * 分 → 展示金额。
     *
     * 小数位数按币种惯例：JPY/KRW 无小数，其余两位。
     * 用整数运算拼字符串而不是 String.format("%.2f", cents/100.0)，
     * 后者在 12345 分这类值上会因二进制浮点出现 123.44999… 的尾差。
     */
    fun format(cents: Int, currency: String): String {
        val zeroDecimal = currency.uppercase() in setOf("JPY", "KRW", "VND", "CLP")
        val sign = if (cents < 0) "-" else ""
        val abs = kotlin.math.abs(cents.toLong())
        val sym = symbol(currency)

        if (zeroDecimal) {
            val whole = abs / 100
            return "$sign$sym$whole"
        }
        val whole = abs / 100
        val frac = (abs % 100).toString().padStart(2, '0')
        return "$sign$sym$whole.$frac"
    }

    /**
     * 按外币汇率折算。
     *
     * rate 的含义是「1 单位外币 = rate 单位本币」，与 PC 端
     * fx_latest.json 的 mid 口径一致。银行牌价给的是「100 外币 = x 本币」，
     * 调用方应先用 [RateQuote.fromPer100] 除 100，不要在这里自己算。
     *
     * 汇率缺失返回 null，调用方应隐藏对比行而不是显示 0。
     */
    fun convert(baseCents: Int, baseCurrency: String, target: String, rate: Double?): Int? {
        if (rate == null || rate <= 0.0) return null
        if (target.equals(baseCurrency, ignoreCase = true)) return baseCents
        // base → target：本币金额 / (每单位外币的本币数)
        return kotlin.math.round(baseCents / rate).toInt()
    }
}
