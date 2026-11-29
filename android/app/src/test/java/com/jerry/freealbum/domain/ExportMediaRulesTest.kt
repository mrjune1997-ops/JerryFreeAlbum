package com.jerry.freealbum.domain

import com.jerry.freealbum.data.db.*
import org.junit.Assert.*
import org.junit.Test

class ExportMediaRulesTest {
    private val product = ProductEntity(1, 10, "LED", "灯", "", 100, true, "{}", "2,1", 0, "")
    private val variant = VariantEntity(7, 10, 1, "H7", "", 100, true, null, 0, "3")
    private fun image(id: Int, album: Int = 10, owner: Int? = 1) = ImageEntity(
        id, album, owner, "original-$id", "thumb-$id", 800, 800, 100, "")
    private val images = listOf(image(1), image(2), image(3), image(4))

    @Test fun variantPhotoComesBeforeProductOrderAndOriginalBeforeThumbnail() {
        assertEquals(listOf("original-3", "thumb-3", "original-2", "thumb-2",
            "original-1", "thumb-1", "original-4", "thumb-4"),
            ExportMediaRules.imagePaths(10, product, variant, images))
    }
    @Test fun productCardUsesProductOrderWithoutAnArbitraryVariant() {
        assertEquals("original-2", ExportMediaRules.imagePaths(10, product, null, images).first())
    }
    @Test fun blankOriginalKeepsThumbnailAndNextPhotoAsDecodeFallbacks() {
        val paths = ExportMediaRules.imagePaths(10, product.copy(imageIds = "2,3"), null,
            listOf(image(2).copy(localPath = ""), image(3)))
        assertEquals(listOf("thumb-2", "original-3", "thumb-3"), paths)
    }
    @Test fun missingProductOrDeletedCatalogueNeverBorrowsAnotherCatalogueImage() {
        assertTrue(ExportMediaRules.imagePaths(11, product, variant, images).isEmpty())
        assertTrue(ExportMediaRules.imagePaths(10, null, variant, images).isEmpty())
        assertTrue(ExportMediaRules.imagePaths(10, product, variant, listOf(image(2, album = 11))).isEmpty())
    }
    @Test fun foreignVariantAndOtherProductImagesAreIgnored() {
        val paths = ExportMediaRules.imagePaths(10, product, variant.copy(productId = 99),
            listOf(image(1), image(2, owner = 99), image(3, owner = 99)))
        assertEquals(listOf("original-1", "thumb-1"), paths)
    }
    @Test fun orderedUnownedModelImageIsAllowedAndDuplicatesAreRemoved() {
        val paths = ExportMediaRules.imagePaths(10, product.copy(imageIds = "3,3,x"), variant, listOf(image(3, owner = null)))
        assertEquals(listOf("original-3", "thumb-3"), paths)
    }
    @Test fun brandingStaysScopedAndNeverSubstitutesCustomerLogoForBrandLogo() {
        val metadata = CatalogueMetadataEntity(10, "{}", "{}", "cover", "brand", "customer", 0)
        assertEquals(ExportBranding("brand", "customer"), ExportMediaRules.branding(10, metadata))
        assertEquals(ExportBranding(), ExportMediaRules.branding(11, metadata))
        assertNull(ExportMediaRules.branding(10, metadata.copy(logoPath = "")).logoPath)
        assertEquals(ExportBranding(), ExportMediaRules.branding(10, null))
    }
}
