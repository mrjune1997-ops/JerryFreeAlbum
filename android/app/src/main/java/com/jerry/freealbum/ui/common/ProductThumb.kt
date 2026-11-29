package com.jerry.freealbum.ui.common

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import coil.compose.AsyncImage
import coil.request.CachePolicy
import coil.request.ImageRequest
import com.jerry.freealbum.data.db.ProductEntity
import java.io.File

/**
 * 产品缩略图。
 *
 * 三级降级，任何一级能出图就不算失败：
 *   1. 本地 thumb 文件（最快，离线可用）
 *   2. 本地 view 文件（详情图，缩略图缺失时兜底）
 *   3. 品类首字占位块（无图产品，如当前 32 张待认领图对应的产品）
 *
 * 第 3 级不是"偷懒"：文档 §8.3 的「只同步缩略图」降级路径下，
 * 必然有产品没有图；此时显示一个带品类的色块，让网格仍是整齐的
 * 视觉节奏，比一堆灰色破图图标好得多。
 */
@Composable
fun ProductThumb(
    product: ProductEntity,
    imagePath: String?,
    modifier: Modifier = Modifier,
    contentScale: ContentScale = ContentScale.Crop,
    /**
     * 缓存版本标识，通常传图片的 sha1（[com.jerry.freealbum.data.db.ImageEntity.checksum]）。
     *
     * **改图后必须传**，否则手机上永远是旧图 —— 理由见 [localImageRequest]。
     */
    cacheKey: String? = null,
) {
    val ctx = LocalContext.current

    if (imagePath != null && File(imagePath).isFile) {
        AsyncImage(
            model = localImageRequest(ctx, imagePath, cacheKey),
            contentDescription = product.name,
            contentScale = contentScale,
            modifier = modifier.fillMaxSize(),
        )
        return
    }

    PlaceholderThumb(product, modifier)
}

/**
 * 构造本地图片的加载请求。
 *
 * 两个设置都针对同一个问题：**图片文件名里不含内容版本**。
 *
 * 同步时文件按 `{imageId}_v.jpg` 命名（见 SyncEngine.fileOf）。电脑端
 * 换了图之后，手机端是把**同名文件直接覆盖**，路径一个字符都没变。
 * 而 Coil 默认拿路径当缓存键 —— 于是：
 *   · 内存缓存命中 → 屏幕上还是改图前的旧图；
 *   · 磁盘缓存也命中 → 杀进程重进依然旧图。
 * 用户会以为同步没生效，其实是缓存把自己骗了，而且极难自查。
 *
 * 所以：
 *  1. `memoryCacheKey` 拼上 [cacheKey]（sha1）。内容一变键就变，自然失效。
 *  2. `diskCachePolicy = DISABLED`。文件本来就在本地磁盘上，
 *     再往 Coil 的磁盘缓存里存一份是纯双倍占用 ——
 *     一册 474 张图会白白多吃几十 MB。
 */
private fun localImageRequest(
    ctx: android.content.Context,
    path: String,
    cacheKey: String?,
) = ImageRequest.Builder(ctx)
    .data(File(path))
    .memoryCacheKey(if (cacheKey.isNullOrBlank()) path else "$path#$cacheKey")
    .diskCachePolicy(CachePolicy.DISABLED)
    .crossfade(120)
    .build()

/** 无图占位：品类首字 + 型号尾段，能让人大致认出是哪一类。 */
@Composable
private fun PlaceholderThumb(product: ProductEntity, modifier: Modifier = Modifier) {
    val label = remember(product.category, product.sku) {
        val head = product.category.take(1)
        if (head.isNotBlank()) head else product.sku.take(2).uppercase()
    }
    Box(
        modifier = modifier
            .fillMaxSize()
            .background(MaterialTheme.colorScheme.surfaceVariant),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.headlineMedium,
            fontWeight = FontWeight.Bold,
            color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.45f),
            textAlign = TextAlign.Center,
        )
    }
}
