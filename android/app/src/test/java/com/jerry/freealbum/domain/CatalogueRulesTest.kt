package com.jerry.freealbum.domain

import com.jerry.freealbum.data.catalogue.*
import com.jerry.freealbum.data.db.*
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test
import java.io.File
import java.util.zip.*

class CatalogueRulesTest {
    @Test fun variantDetailUsesSelectedCurrencyAndAlbumVisibility() {
        val album=AlbumEntity(1,"Feedback","CNY",0.0,0,1,0,0,0,false,true,null,null,false,"",0,0)
        val variant=VariantEntity(1,1,1,"H7","",7200,true,null,0,"")
        val usd=com.jerry.freealbum.core.RateQuote.fromPer100("USD",720.0)!!
        val eur=com.jerry.freealbum.core.RateQuote.fromPer100("EUR",800.0)!!
        assertEquals("$10.00",CatalogueRules.formatVariantPrice(variant,album,usd))
        assertEquals("€9.00",CatalogueRules.formatVariantPrice(variant,album,eur))
        assertEquals("¥72.00",CatalogueRules.formatVariantPrice(variant,album))
        assertEquals("面议",CatalogueRules.formatVariantPrice(variant,album.copy(showPrice=false),usd))
        assertEquals("面议",CatalogueRules.formatVariantPrice(variant,album,usd,productVisible=false))
    }
    private fun fixture()=javaClass.getResourceAsStream("/catalogue180/desktop_parity.json")!!.bufferedReader().use {Json.parseToJsonElement(it.readText()).jsonObject}
    private fun tags()=fixture().getValue("tags").jsonArray.map {r->
        val t=r.jsonObject;ParamTagEntity(1,t.text("id"),t.text("name"),t.array("aliases").toString(),unit=t.text("unit"),useCount=1)
    }
    @Test fun desktopQueryParity() {
        fixture().getValue("queries").jsonArray.forEach {r->
            val row=r.jsonObject;val q=row.text("input");val expected=row.obj("expected");val actual=CatalogueRules.parseQuery(q,tags())
            assertEquals(q,expected.array("textTokens").map {it.jsonPrimitive.content},actual.textTokens)
            assertEquals(q,expected.array("tagFilters").map {raw->val t=raw.jsonObject;TagFilter(t.text("tagId"),t["valueNum"]?.jsonPrimitive?.doubleOrNull,t["min"]?.jsonPrimitive?.doubleOrNull,t["max"]?.jsonPrimitive?.doubleOrNull)},actual.tagFilters)
            val p=expected["priceFilter"] as? JsonObject
            assertEquals(q,p?.let {PriceFilter(it["min"]?.jsonPrimitive?.doubleOrNull,it["max"]?.jsonPrimitive?.doubleOrNull)},actual.priceFilter)
        }
    }
    @Test fun desktopPriceParityForThirtyCases() {
        fixture().getValue("prices").jsonArray.forEach {raw->
            val r=raw.jsonObject;val p=r.obj("product");val rule=r.real("rule");val currency=r.text("currency")
            val amount=if(p.text("pricing_mode")=="lump_sum") CatalogueRules.adjusted(when(p.text("lump_type")){"fixed"->p.long("lump_price_cents");"range"->p.long("lump_min_cents");else->null},rule)
                else p.array("variants").mapNotNull {v->val t=v.jsonObject;CatalogueRules.adjusted(t.long("price_override_cents") ?: t.long("price_base_cents"),rule)}.minOrNull() ?: CatalogueRules.adjusted(p.long("price_base_cents"),rule)
            val product=ProductEntity(1,1,"","","",amount,true,"{}","",0,"",
                p.text("pricing_mode"),p.text("lump_type"),p.long("lump_price_cents"),p.long("lump_min_cents"),p.long("lump_max_cents"),variantCount=p.array("variants").size)
            val album=AlbumEntity(1,"",currency,rule,0,1,0,0,0,false,true,null,null,false,"",0,0)
            assertEquals(r.toString(),r.text("expected"),CatalogueRules.formatPrice(product,album))
        }
    }
    @Test fun parametersKeepTextAndNormalizeUnits() {
        assertEquals("V",CatalogueRules.parseParamValue("≈12伏特")!!.unit)
        assertEquals(12.0,CatalogueRules.parseParamValue("~12 v")!!.valueNum!!,0.0)
        val range=CatalogueRules.parseParamValue("24至12伏")!!
        assertEquals(12.0,range.valueMin!!,0.0);assertEquals(24.0,range.valueMax!!,0.0)
        assertEquals("待定",CatalogueRules.parseParamValue("待定")!!.valueText)
        assertNull(CatalogueRules.parseParamValue("自由文本"))
    }
    @Test fun fixedBucketsFollowDesktopCorrection() {
        val buckets=CatalogueRules.buckets(listOf(5500.0 to 1,6000.0 to 1,6500.0 to 1),500.0,"K")
        assertEquals(listOf("5500–6000K","6000–6500K","6500–7000K"),buckets.map {it.label})
        assertEquals(listOf(5.0,45.0,50.0),CatalogueRules.buckets(listOf(5.0 to 1,50.0 to 1,48.0 to 1),5.0,"W").map {it.min})
        assertEquals(23,CatalogueRules.buckets(listOf(12.0 to 23),1.0,"V").single().count)
    }
    @Test fun reportOnlyContainsSourcePriceFields() {
        val p=ProductEntity(10,1,"private","name","cat",14080,true,"{}","1",0,"secret",dirty=1,sourcePriceCents=12800)
        val v=VariantEntity(20,1,10,"H7","",14080,true,null,0,"",sourcePriceCents=12800)
        val item=CatalogueStore.priceReportItem(p,listOf(v))
        assertFalse(item.containsKey("name"));assertFalse(item.containsKey("params"));assertFalse(item.containsKey("images"))
        assertEquals(12800L,item.array("variants").single().jsonObject.long("price_cents"))
        assertEquals(JsonNull,CatalogueStore.priceReportItem(p,listOf(v.copy(sourcePriceCents=null))).array("variants").single().jsonObject["price_cents"])
    }
    @Test fun priceDraftValidationPreservesZeroAndRejectsRanges() {
        CatalogueStore.validateDraft(PriceDraft("per_variant",null,null,null,null,"",mapOf(1 to 0L,2 to null)))
        assertThrows(IllegalArgumentException::class.java) {CatalogueStore.validateDraft(PriceDraft("lump_sum","range",null,200,100,"",emptyMap()))}
    }
    @Test fun actualDesktopArchiveParses() {
        val file=File.createTempFile("desktop140",".catalogue")
        try {
            javaClass.getResourceAsStream("/catalogue180/desktop140.catalogue")!!.use {input->file.outputStream().use {input.copyTo(it)}}
            val p=CatalogueArchive.parse(file)
            assertEquals(2,p.products.size);assertEquals(4,p.tags.size);assertEquals(1,p.albumId);assertTrue(p.importId.isNotBlank())
            assertEquals(4,p.products[0].array("params").size)
        } finally {file.delete()}
    }
    @Test fun currentFeedbackDesktopArchiveParses() {
        val file=File.createTempFile("feedback147",".catalogue")
        try {
            javaClass.getResourceAsStream("/catalogue180/feedback147.catalogue")!!.use {input->file.outputStream().use {input.copyTo(it)}}
            val parsed=CatalogueArchive.parse(file)
            assertEquals("CNY",parsed.currency)
            assertEquals(3,parsed.products.size)
            assertEquals(12000L,parsed.products.first().array("variants").first().jsonObject.long("price_cents"))
            assertTrue(parsed.importId.isNotBlank())
        } finally {file.delete()}
    }
    @Test fun maliciousArchivePathsRejected() {
        listOf("../data.json","/data.json","C:/data.json","images/../data.json").forEach {assertFalse(CatalogueArchive.safeMember(it))}
        assertFalse(CatalogueArchive.safeMember("images"+92.toChar()+"bad.jpg"))
    }
    @Test fun querySqlBindsAllUserInput() {
        val q=CatalogueSearch.build(1,null,QueryAst(textTokens=listOf("x' OR 1=1--"),tagFilters=listOf(TagFilter("v",valueNum=12.0))))
        assertFalse(q.sql.contains("OR 1=1"));assertTrue(q.sql.contains("EXISTS"));assertEquals(7,q.argCount)
    }
    @Test fun initialAliasWorksWithoutEditingTags() {
        assertEquals("v",CatalogueRules.parseQuery("dy",tags()).tagFilters.single().tagId)
    }
    @Test fun produceDesktopInteropReport() {
        val pack=File.createTempFile("interop",".catalogue")
        try {
            javaClass.getResourceAsStream("/catalogue180/desktop140.catalogue")!!.use {input->pack.outputStream().use {input.copyTo(it)}}
            val parsed=CatalogueArchive.parse(pack);val raw=parsed.products.first();val pid=raw.int("id")
            val p=ProductEntity(pid,parsed.albumId,"","","",null,true,"{}","",0,"",
                raw.text("pricing_mode"),raw.text("lump_type").ifBlank { null },raw.long("lump_price_cents"),raw.long("lump_min_cents"),raw.long("lump_max_cents"),raw.text("lump_note"),updatedAt="2026-11-26T01:30:00+08:00",dirty=1)
            val variants=raw.array("variants").mapIndexed {i,r->val v=r.jsonObject;VariantEntity(v.int("id"),parsed.albumId,pid,v.text("code"),v.text("name"),null,true,null,i,"",sourcePriceCents=if(i==0)12888 else v.long("price_cents"))}
            val report=buildJsonObject {put("schemaVersion",1);put("baseImportId",parsed.importId);put("albumId",parsed.albumId);put("currency",parsed.currency);put("exportedAt","2026-11-26T01:30:00+08:00");put("products",JsonArray(listOf(CatalogueStore.priceReportItem(p,variants))))}
            val output=File("build/interop/price_report.json");output.parentFile.mkdirs();output.writeText(report.toString())
        } finally {pack.delete()}
    }
    @Test fun produceCurrentDesktopInteropReport() {
        val pack=File.createTempFile("interop",".catalogue")
        try {
            javaClass.getResourceAsStream("/catalogue180/feedback147.catalogue")!!.use {input->pack.outputStream().use {input.copyTo(it)}}
            val parsed=CatalogueArchive.parse(pack);val raw=parsed.products.first();val pid=raw.int("id")
            val p=ProductEntity(pid,parsed.albumId,"","","",null,true,"{}","",0,"",
                raw.text("pricing_mode"),raw.text("lump_type").ifBlank { null },raw.long("lump_price_cents"),raw.long("lump_min_cents"),raw.long("lump_max_cents"),raw.text("lump_note"),updatedAt="2026-11-26T01:30:00+08:00",dirty=1)
            val variants=raw.array("variants").mapIndexed {i,r->val v=r.jsonObject;VariantEntity(v.int("id"),parsed.albumId,pid,v.text("code"),v.text("name"),null,true,null,i,"",sourcePriceCents=if(i==0)12888 else v.long("price_cents"))}
            val report=buildJsonObject {put("schemaVersion",1);put("baseImportId",parsed.importId);put("albumId",parsed.albumId);put("currency",parsed.currency);put("exportedAt","2026-11-26T01:30:00+08:00");put("products",JsonArray(listOf(CatalogueStore.priceReportItem(p,variants))))}
            val output=File("build/interop/feedback147_price_report.json");output.parentFile.mkdirs();output.writeText(report.toString())
        } finally {pack.delete()}
    }
}
