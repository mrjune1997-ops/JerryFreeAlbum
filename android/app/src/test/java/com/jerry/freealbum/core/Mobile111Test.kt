package com.jerry.freealbum.core

import com.jerry.freealbum.data.remote.*
import com.jerry.freealbum.ui.selection.amountCents
import com.jerry.freealbum.ui.selection.money
import kotlinx.serialization.json.Json
import org.junit.Assert.*
import org.junit.Test
import java.io.DataInputStream

class Mobile111Test {
    private val json = Json { ignoreUnknownKeys = true }
    @Test fun decodesRealDesktopQrAndInvertedScreenshot() {
        val input = DataInputStream(javaClass.getResourceAsStream("/mobile111/desktop-qr.argb"))
        val width = input.readInt(); val height = input.readInt()
        val expected = javaClass.getResourceAsStream("/mobile111/desktop-qr.json")!!.bufferedReader().readText()
        val pixels = IntArray(width * height) { input.readInt() }; input.close()
        assertEquals(expected, PairingQr.decode(pixels, width, height))
        assertEquals(expected, PairingQr.decode(pixels.map { it xor 0x00ffffff }.toIntArray(), width, height))
        val payload = json.decodeFromString(PairPayload.serializer(), expected)
        assertTrue(NetworkGuard.validatePairingPayload(payload.v,payload.h,payload.p,payload.t,payload.n))
    }
    @Test fun desktopPiMetadataAndDiscountSurviveRoundTrip() {
        val text = javaClass.getResourceAsStream("/mobile111/selection-detail.json")!!.bufferedReader().readText()
        val detail = json.decodeFromString(SelectionDetailResponse.serializer(), text)
        assertTrue(detail.ok)
        assertEquals("PI-MOBILE-111", detail.order.orderNo)
        assertEquals(12.5, detail.items.first().discountPercent, 0.0)
        assertEquals(detail.items.first().effectiveUnitCents!! * detail.items.first().qty, detail.items.first().subtotalCents)
        val cached = json.encodeToString(SelectionOrderDto.serializer(), detail.order)
        assertEquals(detail.order, json.decodeFromString(SelectionOrderDto.serializer(), cached))
        assertEquals(detail.totalCents, detail.totals!!.totalCents)
    }
    @Test fun monetaryInputsAndLargeTotalsAreExact() {
        assertEquals(12345L,amountCents("123.45"))
        assertEquals(0L,amountCents("0"))
        assertNull(amountCents("-1"))
        assertNull(amountCents("1.234"))
        assertNull(amountCents("999999999999999999999999"))
        assertEquals("$50000000.00", money(5_000_000_000,"USD"))
        assertEquals("-$92233720368547758.08", money(Long.MIN_VALUE,"USD"))
    }
    @Test fun acceptsDesktopSqliteAndJsonBooleans() {
        listOf("1", "true").forEach {
            assertTrue(json.decodeFromString(SelectionOrderDto.serializer(), "{\"tax_included\":$it}").taxIncluded)
        }
        listOf("0", "false").forEach {
            assertFalse(json.decodeFromString(SelectionOrderDto.serializer(), "{\"tax_included\":$it}").taxIncluded)
        }
        assertEquals("zh-Hans", SelectionOrderDto().language)
    }
    @Test fun preservesDirectDiscountAndNegotiatesOlderDesktop() {
        val line = json.decodeFromString(SelectionItemDto.serializer(),
            "{\"unit_price_cents\":12345,\"unit_reduction_cents\":2345,\"effective_unit_cents\":10000}")
        assertEquals(2345L, line.unitReductionCents)
        assertEquals(line, json.decodeFromString(SelectionItemDto.serializer(), json.encodeToString(SelectionItemDto.serializer(),line)))
        assertFalse(json.decodeFromString(MobileCapabilities.serializer(), "{\"ok\":true}").selectionAmountDiscount)
        val bodyJson = Json { encodeDefaults = false; explicitNulls = false }
        val patch = bodyJson.encodeToString(SelectionItemPatchRequest.serializer(), SelectionItemPatchRequest(unitReductionCents = 2345))
        assertTrue(patch.contains("unit_reduction_cents")); assertFalse(patch.contains("discount_percent"))
    }
}
