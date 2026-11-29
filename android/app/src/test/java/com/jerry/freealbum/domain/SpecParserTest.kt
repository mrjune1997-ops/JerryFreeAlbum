package com.jerry.freealbum.domain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 规格解析测试。
 *
 * 核心约束：`spec` 的键顺序**有意义**（文档 §4.1）。
 * 一旦这里退化成 Map/HashMap，客户看到的参数表会变成随机顺序 ——
 * 功能上没坏，但看起来像是数据错乱。
 */
class SpecParserTest {

    @Test
    fun `解析保留原始键顺序`() {
        val json = """
            {"电压":"DC9-36V","电流":"13A","灯珠":"4687Chip","流明":"16000LM","色温/颜色":"6000K"}
        """.trimIndent()
        val rows = SpecParser.parse(json)
        assertEquals(
            listOf("电压", "电流", "灯珠", "流明", "色温/颜色"),
            rows.map { it.label },
        )
        assertEquals("DC9-36V", rows[0].value)
    }

    @Test
    fun `空与非法输入返回空列表而不抛异常`() {
        assertTrue(SpecParser.parse("").isEmpty())
        assertTrue(SpecParser.parse("   ").isEmpty())
        assertTrue(SpecParser.parse("not json").isEmpty())
        assertTrue(SpecParser.parse("[]").isEmpty())
    }

    @Test
    fun `非字符串值转成文本而不是丢弃`() {
        // 服务端理论上全推字符串，但推了数字也不该少一行参数
        val rows = SpecParser.parse("""{"功率":200,"防水":true}""")
        assertEquals(2, rows.size)
        assertEquals("200", rows.first { it.label == "功率" }.value)
        assertEquals("true", rows.first { it.label == "防水" }.value)
    }

    @Test
    fun `空白值被过滤`() {
        // 显示「色温：」比不显示更让人困惑
        val rows = SpecParser.parse("""{"电压":"DC12V","色温":""}""")
        assertEquals(1, rows.size)
        assertEquals("电压", rows[0].label)
    }

    @Test
    fun `null 值被过滤`() {
        val rows = SpecParser.parse("""{"电压":"DC12V","色温":null}""")
        assertEquals(1, rows.size)
    }

    @Test
    fun `摘要优先挑流明色温电压`() {
        val json = """
            {"品牌":"SAMPLE","型号":"X1","电压":"DC9-36V","功率":"55W","流明":"16000LM","色温/颜色":"6000K"}
        """.trimIndent()
        val picked = SpecParser.highlights(json, limit = 3)
        val labels = picked.map { it.label }
        // 卡片上要的是「16000LM · 6000K · 电压 DC9-36V」这类卖点
        assertTrue("应包含流明，实际 $labels", labels.any { it.contains("流明") })
        assertTrue("应包含色温，实际 $labels", labels.any { it.contains("色温") })
        assertEquals(3, picked.size)
    }

    @Test
    fun `摘要不足时用其余字段补满`() {
        val rows = SpecParser.highlights("""{"品牌":"SAMPLE","型号":"X1"}""", limit = 3)
        // 没有卖点字段，也不能返回空 —— 卡片会开天窗
        assertEquals(2, rows.size)
        assertEquals(listOf("品牌", "型号"), rows.map { it.label })
    }

    @Test
    fun `摘要不重复同一字段`() {
        val json = """{"流明":"16000LM","亮度":"16000LM","电压":"DC12V"}"""
        val rows = SpecParser.highlights(json, limit = 3)
        val labels = rows.map { it.label }
        assertEquals("不应出现重复标签：$labels", labels.distinct().size, labels.size)
    }

    @Test
    fun `摘要不超过指定条数`() {
        val json = """{"a":"1","b":"2","c":"3","d":"4","e":"5"}"""
        assertEquals(2, SpecParser.highlights(json, limit = 2).size)
        assertEquals(0, SpecParser.highlights(json, limit = 0).size)
    }
}
