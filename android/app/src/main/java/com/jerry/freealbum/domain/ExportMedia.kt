package com.jerry.freealbum.domain

import com.jerry.freealbum.data.db.CatalogueMetadataEntity
import com.jerry.freealbum.data.db.ImageEntity
import com.jerry.freealbum.data.db.ProductEntity
import com.jerry.freealbum.data.db.VariantEntity

data class ExportBranding(val logoPath: String? = null, val customerLogoPath: String? = null)

/** Ordered candidates, not a persisted device path: a new catalogue can replace its files. */
object ExportMediaRules {
    fun branding(albumId: Int, metadata: CatalogueMetadataEntity?): ExportBranding =
        if (metadata?.albumId != albumId) ExportBranding() else ExportBranding(
            metadata.logoPath.takeIf(String::isNotBlank), metadata.customerLogoPath.takeIf(String::isNotBlank))

    fun imagePaths(albumId: Int, product: ProductEntity?, variant: VariantEntity?,
                   images: List<ImageEntity>): List<String> {
        if (product == null || product.albumId != albumId) return emptyList()
        val scoped = images.filter { it.albumId == albumId }
        val byId = scoped.associateBy { it.id }
        fun ordered(ids: String) = ids.split(',').mapNotNull { it.trim().toIntOrNull() }
            .mapNotNull(byId::get).filter { it.productId == null || it.productId == product.id }
        val model = variant?.takeIf { it.albumId == albumId && it.productId == product.id }
        val candidates = ordered(model?.imageIds.orEmpty()) + ordered(product.imageIds) +
            scoped.filter { it.productId == product.id }.sortedBy { it.id }
        // A missing/corrupt original must still fall back to its thumbnail or the next image.
        return candidates.distinctBy { it.id }.flatMap { listOf(it.localPath, it.thumbPath) }
            .filter(String::isNotBlank).distinct()
    }
}
