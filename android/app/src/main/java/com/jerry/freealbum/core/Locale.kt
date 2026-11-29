package com.jerry.freealbum.core

import android.content.Context
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.Locale

/**
 * 语言与术语的运行时切换。
 *
 * 为什么不用 Android 原生的 `Configuration.locale`
 * ---------------------------------------------
 * 原生做法是 `createConfigurationContext()` + 重建 Activity：
 * 界面会闪一下，导航栈、滚动位置、已填的表单全丢，
 * 而本项目的识图页要拍照、对比页要横向滚动 —— 这些状态一重建就没了。
 *
 * 所以这里用「字符串表 + CompositionLocal」：
 * 切换只改一个 StateFlow，Compose 重组受影响的节点即可，
 * 页面状态（remember / ViewModel）原样保留。
 *
 * 语言包来源
 * ----------
 * 运行时读 `assets/i18n.json`，它由 `i18n/build.py` 从唯一数据源生成，
 * 与 PC 端共用同一套键。构建期另有 strings.xml 做缺键校验 ——
 * 运行时这份 JSON 是它的镜像，两份不会走偏（build.py 一次性产出）。
 */
object Locales {

    /** 语言代码。zh-Hans 是默认语言。 */
    const val DEFAULT = "zh-Hans"

    val supported: List<String> = listOf("zh-Hans", "en", "ru", "es", "pt", "ar")

    /** 从右到左的语言。切换到它们时整个界面要翻转方向。 */
    val rtl: Set<String> = setOf("ar")

    /** 每种语言的自称，用于切换器。 */
    val displayNames: Map<String, String> = mapOf(
        "zh-Hans" to "简体中文",
        "en" to "English",
        "ru" to "Русский",
        "es" to "Español",
        "pt" to "Português",
        "ar" to "العربية",
    )

    fun isRtl(lang: String): Boolean = lang in rtl
}

/**
 * 当前语言下的字符串表。
 *
 * 用 [staticCompositionLocalOf] 而不是 `compositionLocalOf`：
 * 语言切换属于「整页级」变更，所有消费者都需要重建；
 * 而 `compositionLocalOf` 会让每个读取点各自重组，白白多算一遍。
 */
val LocalStrings = staticCompositionLocalOf<Strings> {
    error("LocalStrings 未提供：请在根部包裹 CompositionLocalProvider(LocalStrings provides …)")
}

/** 当前语言代码。 */
val LocalLocale = staticCompositionLocalOf<String> { Locales.DEFAULT }

/**
 * 一份语言包。
 *
 * [get] 找不到键时返回键本身而不是抛异常：
 * 界面上出现 `albums.title` 这样的原始键，比整个页面崩溃要好得多，
 * 而且一眼就能看出是漏了哪条翻译。
 */
class Strings(private val map: Map<String, String>) {

    operator fun get(key: String): String = map[key] ?: key

    /**
     * 带参数的取法。
     *
     * 用 `{0}` 占位而不是 `%1$s`：后者在 Kotlin 里要 `String.format`，
     * 而阿拉伯语/俄语的复数与语序会让人想把词换个位置 ——
     * 占位符能让译文自由调整顺序，这是参数化翻译的基本要求。
     */
    fun format(key: String, vararg args: Any?): String {
        var out = get(key)
        args.forEachIndexed { index, value ->
            out = out.replace("{$index}", value?.toString() ?: "")
        }
        return out
    }

    /**
     * 具名占位符取法，如 `formatNamed("sel.count", "n" to 3, "q" to 12)`。
     *
     * 为什么并存两套：[format] 的 `{0}` 位置占位在语序变化时很别扭 ——
     * 俄语/阿拉伯语里「3 项 / 12 件」的顺序要整体倒过来，
     * 位置占位会逼译者把数字挪到句首。具名占位让译文自己决定顺序。
     *
     * 未匹配到的占位原样保留（而不是替换成空串）：
     * 那样界面上会露出 `{q}`，缺陷一眼可见，比静默显示「3 项 / 件」好排查。
     */
    fun formatNamed(key: String, vararg args: Pair<String, Any?>): String {
        var out = get(key)
        args.forEach { (name, value) ->
            out = out.replace("{$name}", value?.toString() ?: "")
        }
        return out
    }

    /** 是否含有这个键（用于「缺翻译」的自检与占位符提示）。 */
    fun has(key: String): Boolean = map.containsKey(key)
}

/**
 * 产品规格术语表：把「电压」这样的原始字段名翻译成当前语言的名称。
 */
class Terms(private val map: Map<String, String>) {

    /**
     * 翻译一个字段名。
     *
     * 找不到就返回原文 —— 客户自定义的字段（「防水等级」「工作温度」）
     * 不在术语表里，保留原文远好过显示一个错误的近似译名。
     */
    fun translate(label: String): String = map[label] ?: label
}

val LocalTerms = staticCompositionLocalOf<Terms> { Terms(emptyMap()) }

/**
 * 语言状态与切换动作的持有者。
 *
 * 放在 Application 而不是 ViewModel：语言是全局设置，
 * 任何页面的 ViewModel 都不该为它操心，且切语言时
 * 没有任何 ViewModel 需要重建。
 */
class LocaleController(
    private val context: Context,
    private val store: LocaleStore,
) {

    private val _lang = MutableStateFlow(store.saved ?: detectSystem())
    val lang: StateFlow<String> = _lang.asStateFlow()

    private val _strings = MutableStateFlow(Strings(emptyMap()))
    val strings: StateFlow<Strings> = _strings.asStateFlow()

    private val _terms = MutableStateFlow(Terms(emptyMap()))
    val terms: StateFlow<Terms> = _terms.asStateFlow()

    init {
        reload(_lang.value)
    }

    /**
     * 猜测系统语言。
     *
     * 只认语言前缀：`en-US` 归到 `en`，`pt-BR` 归到 `pt`。
     * 中文简繁要特别处理 —— 系统报 `zh-TW`/`zh-HK` 时我们只有简体包，
     * 硬套简体比不匹配更糟，但完全不匹配又会退回中文，
     * 对繁体用户来说繁体中文仍然比英文好，所以中文一律取简体包。
     */
    private fun detectSystem(): String {
        val sys = Locale.getDefault().language
        if (sys == "zh") return "zh-Hans"
        return if (sys in Locales.supported) sys else Locales.DEFAULT
    }

    /**
     * 载入某个语言的字符串表。
     *
     * 语言包读不出来时保留空表：界面会显示键名而不是崩溃 ——
     * 这种情况只该出现在「assets 漏打包」这种严重错误下，
     * 但即使如此也不该让 APP 起不来。
     */
    private fun reload(lang: String) {
        try {
            val json = context.assets.open("i18n.json").bufferedReader().use { it.readText() }
            val root = org.json.JSONObject(json)
            val strings = root.getJSONObject("strings").getJSONObject(lang)
            val terms = root.getJSONObject("terms").getJSONObject(lang)

            _strings.value = Strings(stringsToMap(strings))
            _terms.value = Terms(stringsToMap(terms))
        } catch (e: Exception) {
            Logs.e("语言包载入失败：$lang", e)
            _strings.value = Strings(emptyMap())
            _terms.value = Terms(emptyMap())
        }
    }

    private fun stringsToMap(obj: org.json.JSONObject): Map<String, String> {
        val out = HashMap<String, String>(obj.length())
        val keys = obj.keys()
        while (keys.hasNext()) {
            val k = keys.next()
            out[k] = obj.optString(k, k)
        }
        return out
    }

    /** 切换语言。立即生效并持久化。 */
    fun setLanguage(lang: String) {
        if (lang !in Locales.supported) return
        if (lang == _lang.value) return
        store.saved = lang
        reload(lang)
        _lang.value = lang
    }
}

/**
 * 语言选择的持久化。
 *
 * 用 SharedPreferences 而不是 DataStore：只有一个字符串，
 * DataStore 的协程与依赖成本在这里没有必要。
 */
class LocaleStore(context: Context) {

    private val prefs = context.getSharedPreferences("free_album_locale", Context.MODE_PRIVATE)

    var saved: String?
        get() = prefs.getString(KEY, null)
        set(value) {
            prefs.edit().apply {
                if (value == null) remove(KEY) else putString(KEY, value)
            }.apply()
        }

    companion object {
        private const val KEY = "lang"
    }
}
