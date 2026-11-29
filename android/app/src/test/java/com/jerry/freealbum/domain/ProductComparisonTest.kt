package com.jerry.freealbum.domain

import com.jerry.freealbum.data.db.*
import org.junit.Assert.*
import org.junit.Test

class ProductComparisonTest {
    private fun product(id: Int, spec: String = "{}") = ProductEntity(id,1,"SKU"+id,"Product","",null,true,spec,"",id,"")
    private fun rows(vararg values: String, unit: String = "W") = ProductComparison.rows(
        values.indices.map {product(it+1)},values.mapIndexed {i,v -> ProductParamEntity(i+1,"power",v,unit=unit)},
        listOf(ParamTagEntity(1,"power","功率",unit=unit)))

    @Test fun selectionCapsAtTenAndSupportsRemoveThenAdd() {
        var ids=(1..10).toList()
        assertEquals(ids,ProductComparison.toggle(ids,11))
        ids=ProductComparison.toggle(ids,4)
        assertEquals(10,ProductComparison.toggle(ids,11).size)
        assertEquals((1..10).toList(),ProductComparison.selection((1..11).toList()+1))
    }
    @Test fun higherScalarWinsAndTiesAreAllHighlighted() {
        assertEquals(setOf(1,2),rows("30","50","50").single().winners)
    }
    @Test fun decimalComparisonDoesNotConfuseLexicalOrder() {
        assertEquals(setOf(1),rows("9.9","100.01","100.00").single().winners)
    }
    @Test fun zeroAndNegativeValuesParticipate() {
        assertEquals(setOf(1),rows("-5","0","-2",unit="").single().winners)
    }
    @Test fun rangesUseSpanRatherThanUpperBound() {
        assertEquals(setOf(0),rows("10–100","50–120",unit="K").single().winners)
        assertEquals(setOf(0,1),rows("100–10","10-100",unit="K").single().winners)
    }
    @Test fun signedRangesAndUnicodeSeparatorsWork() {
        assertEquals(setOf(0),rows("-20～40","-5至20",unit="℃").single().winners)
    }
    @Test fun missingAndTextAreNeverZero() {
        val row=rows("","待定","-1",unit="").single()
        assertEquals("—",row.cells[0]);assertTrue(row.winners.isEmpty())
        assertEquals(setOf(2),rows("unknown","-3","-1",unit="").single().winners)
    }
    @Test fun unitsDoNotGetAppendedTwice() {
        assertEquals("30W",ProductParameters.display("30W","W"))
        assertEquals("30W",ProductParameters.display("30","W"))
        assertEquals("30瓦特",ProductParameters.display("30瓦特","W"))
        assertEquals("3000–6500K",ProductParameters.display("3000–6500K","K"))
    }
    @Test fun rowsAlignByStableTagIdAndKeepSameNamedTagsSeparate() {
        val tags=listOf(ParamTagEntity(1,"a","功率",unit="W"),ParamTagEntity(1,"b","功率",unit="W"))
        val rows=ProductComparison.rows(listOf(product(1),product(2)),listOf(
            ProductParamEntity(1,"a","30"),ProductParamEntity(2,"a","50"),ProductParamEntity(2,"b","10")),tags)
        assertEquals(2,rows.size);assertEquals(listOf("30W","50W"),rows[0].cells)
        assertEquals(listOf("—","10W"),rows[1].cells)
    }
    @Test fun unlikeUnitsAndMixedValueTypesDoNotRank() {
        val ps=listOf(ProductParamEntity(1,"p","30",unit="W"),ProductParamEntity(2,"p","50",unit="kW"))
        val row=ProductComparison.rows(listOf(product(1),product(2)),ps,listOf(ParamTagEntity(1,"p","功率"))).single()
        assertTrue(row.incompatible);assertTrue(row.winners.isEmpty())
        assertTrue(rows("30","10–100").single().winners.isEmpty())
    }
    @Test fun normalizedValuesTakePriorityOverStaleSpec() {
        val rows=ProductComparison.rows(listOf(product(1,"{\"功率\":\"999W\"}"),product(2)),
            listOf(ProductParamEntity(1,"p","30"),ProductParamEntity(2,"p","50")),listOf(ParamTagEntity(1,"p","新名称",unit="W",nameEn="Power")))
        assertEquals("新名称",rows.single().label);assertEquals("Power",rows.single().nameEn)
        assertEquals(setOf(1),rows.single().winners)
    }
    @Test fun oldFreeTextSpecsStillCompare() {
        val rows=ProductComparison.rows(listOf(product(1,"{\"功率\":\"30W\"}"),product(2,"{\"功率\":\"50W\"}")),emptyList(),emptyList())
        assertEquals(setOf(1),rows.single().winners)
    }
    @Test fun mobileSearchDoesNotTurnTagNamesOrNumbersIntoFilters() {
        assertEquals(listOf("功率","30"),ParameterSearch.parse("功率 30").textTokens)
        assertTrue(ParameterSearch.parse("30W").tagFilters.isEmpty())
        assertEquals(listOf("3000-6500K"),ParameterSearch.parse("3000 – 6500 K").textTokens)
        assertEquals(listOf("30W"),ParameterSearch.parse("30 W").textTokens)
        assertEquals(listOf("H7","lamp"),ParameterSearch.parse("H7 lamp").textTokens)
        assertEquals(listOf("95"),ParameterSearch.parse("95").textTokens)
        assertEquals(PriceFilter(max=200.0),ParameterSearch.parse("200以下").priceFilter)
    }
}
