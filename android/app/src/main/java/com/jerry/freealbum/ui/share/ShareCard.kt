package com.jerry.freealbum.ui.share

import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import android.text.TextUtils
import androidx.core.content.FileProvider
import com.jerry.freealbum.core.PriceDisplay
import com.jerry.freealbum.core.Strings
import com.jerry.freealbum.core.Terms
import com.jerry.freealbum.data.db.AlbumEntity
import com.jerry.freealbum.data.db.ProductEntity
import com.jerry.freealbum.domain.SpecParser
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.util.UUID

/** Windows 产品分享图的 Android 端离线实现。 */
object ShareCard {
    private const val W = 1080
    private const val PAD = 72
    private const val INNER = W - PAD * 2
    private val ink = Color.rgb(30, 40, 55)
    private val muted = Color.rgb(102, 112, 128)
    private val red = Color.rgb(179, 38, 30)

    data class Payload(
        val product: ProductEntity,
        val album: AlbumEntity?,
        val priceDisplay: PriceDisplay,
        val heroImagePath: String?,
        val priceText: String? = null,
        val logoPath: String? = null,
        val customerLogoPath: String? = null,
        val imagePaths: List<String> = emptyList(),
        val publicInfo: SharePublicInfo = SharePublicInfo(),
    )

    data class MultiPayload(
        val album: AlbumEntity?,
        val entries: List<Payload>,
        val logoPath: String? = null,
        val customerLogoPath: String? = null,
        val publicInfo: SharePublicInfo = SharePublicInfo(),
    )

    suspend fun render(context: Context, payload: Payload, strings: Strings, terms: Terms): File? =
        withContext(Dispatchers.Default) {
            val dir = File(context.cacheDir, "shares")
            val file = File(dir, "share_${payload.product.id}_${UUID.randomUUID()}.jpg")
            try {
                check(dir.isDirectory || dir.mkdirs())
                val bitmap = draw(payload, strings, terms)
                try { file.outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.JPEG, 92, it)) } }
                finally { bitmap.recycle() }
                file
            } catch (e: kotlinx.coroutines.CancellationException) { file.delete(); throw e }
            catch (e: Exception) { file.delete(); com.jerry.freealbum.core.Logs.e("生成分享卡片失败", e); null }
        }

    suspend fun renderMulti(context: Context, payload: MultiPayload, strings: Strings, terms: Terms): File? =
        withContext(Dispatchers.Default) {
            val dir = File(context.cacheDir, "shares")
            val file = File(dir, "shares_${UUID.randomUUID()}.jpg")
            try {
                require(payload.entries.isNotEmpty())
                check(dir.isDirectory || dir.mkdirs())
                val bitmap = drawMulti(payload, strings, terms)
                try { file.outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.JPEG, 92, it)) } }
                finally { bitmap.recycle() }
                file
            } catch (e: kotlinx.coroutines.CancellationException) { file.delete(); throw e }
            catch (e: Exception) { file.delete(); com.jerry.freealbum.core.Logs.e("生成多产品分享图失败", e); null }
        }

    private fun text(size: Float, color: Int = ink, bold: Boolean = false) = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
        textSize = size; this.color = color
        typeface = Typeface.create("sans-serif", if (bold) Typeface.BOLD else Typeface.NORMAL)
    }

    private fun layout(value: String, size: Float, width: Int = INNER, color: Int = ink, bold: Boolean = false, maxLines: Int = 8) =
        StaticLayout.Builder.obtain(value, 0, value.length, text(size, color, bold), width)
            .setAlignment(Layout.Alignment.ALIGN_NORMAL).setIncludePad(false)
            .setLineSpacing(8f, 1f).setMaxLines(maxLines).setEllipsize(TextUtils.TruncateAt.END).build()

    private fun draw(payload: Payload, strings: Strings, terms: Terms): Bitmap {
        val info = payload.publicInfo
        val album = layout(payload.album?.name.orEmpty().ifBlank { payload.product.category.ifBlank { payload.product.sku } }, 30f, bold = true, maxLines = 3)
        val profile = headerLayouts(info)
        val sku = layout(payload.product.sku.ifBlank { payload.product.name }, 52f, bold = true, maxLines = 4)
        val name = layout(payload.product.name, 34f, color = muted)
        val highlights = SpecParser.highlights(payload.product.specJson, 3).joinToString("  ·  ") { r ->
            val label = terms.translate(r.label); if (label.length <= 14) "$label ${r.value}" else r.value
        }
        val specs = layout(highlights, 30f, maxLines = 12)
        val price = layout(payload.priceText ?: (payload.priceDisplay as? PriceDisplay.Amount)?.text ?: strings["action.inquiry"], 46f, color = red, bold = true)
        val footer = footerLayouts(info)
        val sellerLogo = payload.logoPath.takeIf { info.showSellerLogo }
        val customerLogo = payload.customerLogoPath.takeIf { info.showCustomerLogo }
        val header = headerHeight(sellerLogo, customerLogo, album, profile)
        val imageTop = PAD + header + 28; val imageBottom = imageTop + 660
        val contentBottom = imageBottom + 48 + sku.height + 18 + name.height +
            (if (highlights.isBlank()) 0 else 28 + specs.height) + 32 + price.height
        val height = maxOf(1440, contentBottom + footer.sumOf { it.height } + (if (footer.isNotEmpty()) 22 else 0) + 170)
        val bitmap = Bitmap.createBitmap(W, height, Bitmap.Config.ARGB_8888)
        try {
            val canvas = Canvas(bitmap); canvas.drawColor(Color.WHITE)
            drawHeader(canvas, sellerLogo, customerLogo, album, profile)
            drawImageBox(canvas, RectF(PAD.toFloat(), imageTop.toFloat(), (W - PAD).toFloat(), imageBottom.toFloat()), payload.imagePaths + listOfNotNull(payload.heroImagePath), strings)
            var y = imageBottom + 48; block(canvas, sku, y); y += sku.height + 18
            block(canvas, name, y); y += name.height
            if (highlights.isNotBlank()) { y += 28; block(canvas, specs, y); y += specs.height }
            y += 32; block(canvas, price, y); drawFooter(canvas, footer, height)
            return bitmap
        } catch (e: Throwable) { bitmap.recycle(); throw e }
    }

    private fun drawMulti(payload: MultiPayload, strings: Strings, terms: Terms): Bitmap {
        val info = payload.publicInfo
        val album = layout(payload.album?.name.orEmpty().ifBlank { "分享产品清单" }, 34f, bold = true, maxLines = 3)
        val profile = headerLayouts(info)
        val sellerLogo = payload.logoPath.takeIf { info.showSellerLogo }
        val customerLogo = payload.customerLogoPath.takeIf { info.showCustomerLogo }
        val header = headerHeight(sellerLogo, customerLogo, album, profile)
        val rowHeight = 228; val footer = footerLayouts(info)
        val height = maxOf(1440, PAD + header + 28 + payload.entries.size * rowHeight + footer.sumOf { it.height } + 240)
        val bitmap = Bitmap.createBitmap(W, height, Bitmap.Config.ARGB_8888)
        try {
            val canvas = Canvas(bitmap); canvas.drawColor(Color.WHITE); drawHeader(canvas, sellerLogo, customerLogo, album, profile)
            val rowTop = PAD + header + 28
            payload.entries.forEachIndexed { index, entry ->
                val top = rowTop + index * rowHeight
                val row = RectF(PAD.toFloat(), top.toFloat(), (W - PAD).toFloat(), (top + rowHeight - 16).toFloat())
                canvas.drawRoundRect(row, 18f, 18f, Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.rgb(246, 248, 251) })
                val photo = ExportImages.decode((entry.imagePaths + listOfNotNull(entry.heroImagePath)).distinct(), 300)
                if (photo != null) { try { ExportImages.drawFit(canvas, photo, RectF(row.left + 16, row.top + 16, row.left + 204, row.bottom - 16)) } finally { photo.recycle() } }
                val left = row.left + 232; val width = (row.right - left - 18).toInt()
                val title = layout(entry.product.sku.ifBlank { entry.product.name }, 32f, width, bold = true, maxLines = 2)
                val name = layout(entry.product.name, 24f, width, color = muted, maxLines = 2)
                val highlights = SpecParser.highlights(entry.product.specJson, 3).joinToString(" · ") { r -> "${terms.translate(r.label)} ${r.value}" }
                val specs = layout(highlights, 21f, width, color = muted, maxLines = 3)
                block(canvas, title, left.toInt(), row.top.toInt() + 22); block(canvas, name, left.toInt(), row.top.toInt() + 28 + title.height)
                if (highlights.isNotBlank()) block(canvas, specs, left.toInt(), row.top.toInt() + 36 + title.height + name.height)
                val price = layout(entry.priceText ?: (entry.priceDisplay as? PriceDisplay.Amount)?.text ?: strings["action.inquiry"], 28f, width, red, true, 1)
                block(canvas, price, left.toInt(), row.bottom.toInt() - price.height - 22)
            }
            drawFooter(canvas, footer, height); return bitmap
        } catch (e: Throwable) { bitmap.recycle(); throw e }
    }

    private fun headerLayouts(info: SharePublicInfo): List<StaticLayout> {
        val result = mutableListOf<StaticLayout>()
        if (info.showSeller && info.showSellerPersonal && info.sellerPersonalLine.isNotBlank()) result += layout("联系人：${info.sellerPersonalLine}", 23f, color = muted, maxLines = 2)
        if (info.showSeller && info.showSellerPersonal && info.sellerContactLine.isNotBlank()) result += layout(info.sellerContactLine, 21f, color = muted, maxLines = 2)
        if (info.showSeller && info.showSellerPersonal && info.sellerAddress.isNotBlank()) result += layout(info.sellerAddress, 20f, color = muted, maxLines = 2)
        if (info.showSeller && info.showSellerCompany && info.sellerCompanyLine.isNotBlank()) result += layout("公司：${info.sellerCompanyLine}", 23f, color = muted, maxLines = 2)
        if (info.showCustomer && info.customerLine.isNotBlank()) result += layout("客户：${info.customerLine}", 22f, color = muted, maxLines = 2)
        if (info.showCustomer && info.customerContactLine.isNotBlank()) result += layout(info.customerContactLine, 20f, color = muted, maxLines = 2)
        if (info.showCustomer && info.customerAddress.isNotBlank()) result += layout(info.customerAddress, 20f, color = muted, maxLines = 2)
        return result
    }

    private fun footerLayouts(info: SharePublicInfo): List<StaticLayout> {
        val result = mutableListOf<StaticLayout>()
        if (info.showPayment) info.paymentLines.forEach { result += layout(it, 21f, color = muted, maxLines = 2) }
        if (info.showBank) info.bankLines.forEach { result += layout(it, 20f, color = muted, maxLines = 2) }
        return result
    }

    private fun headerHeight(logoPath: String?, customerLogoPath: String?, album: StaticLayout, profile: List<StaticLayout>) =
        (if (logoPath != null || customerLogoPath != null) 104 else 0) + album.height + profile.sumOf { it.height } + profile.size * 6 + 22

    private fun drawHeader(canvas: Canvas, logoPath: String?, customerLogoPath: String?, album: StaticLayout, profile: List<StaticLayout>) {
        val logo = ExportImages.decode(listOfNotNull(logoPath), 640); val customerLogo = ExportImages.decode(listOfNotNull(customerLogoPath), 640)
        try {
            if (logo != null) ExportImages.drawFit(canvas, logo, RectF(PAD.toFloat(), PAD.toFloat(), PAD + 360f, PAD + 80f))
            if (customerLogo != null) ExportImages.drawFit(canvas, customerLogo, RectF((W - PAD - 360).toFloat(), PAD.toFloat(), (W - PAD).toFloat(), PAD + 80f))
            var y = PAD + if (logo != null || customerLogo != null) 104 else 0
            block(canvas, album, y); y += album.height + 6
            profile.forEach { block(canvas, it, y); y += it.height + 6 }
        } finally { logo?.recycle(); customerLogo?.recycle() }
    }

    private fun drawImageBox(canvas: Canvas, box: RectF, paths: List<String>, strings: Strings) {
        canvas.drawRoundRect(box, 20f, 20f, Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.rgb(246, 248, 251) })
        val photo = ExportImages.decode(paths.distinct(), INNER)
        if (photo != null) { try { ExportImages.drawFit(canvas, photo, RectF(box).apply { inset(12f, 12f) }) } finally { photo.recycle() } }
        else block(canvas, layout(strings["detail.no_images"], 30f, color = muted, maxLines = 3), box.left.toInt(), (box.centerY() - 42).toInt())
    }

    private fun drawFooter(canvas: Canvas, footer: List<StaticLayout>, height: Int) {
        val lineY = height - 154f - footer.sumOf { it.height }; val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.rgb(222, 227, 234); strokeWidth = 2f }
        canvas.drawLine(PAD.toFloat(), lineY, (W - PAD).toFloat(), lineY, line)
        var y = lineY + 22f; footer.forEach { block(canvas, it, PAD, y.toInt()); y += it.height + 4 }
        val foot = text(22f, muted); canvas.drawText("Jerry Free Album · v${com.jerry.freealbum.BuildConfig.VERSION_NAME}", PAD.toFloat(), height - 68f, foot)
        val date = java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.CHINA).format(java.util.Date())
        canvas.drawText(date, W - PAD - foot.measureText(date), height - 68f, foot)
    }

    private fun block(canvas: Canvas, value: StaticLayout, x: Int, top: Int) { canvas.save(); canvas.translate(x.toFloat(), top.toFloat()); value.draw(canvas); canvas.restore() }
    private fun block(canvas: Canvas, value: StaticLayout, top: Int) = block(canvas, value, PAD, top)

    fun share(context: Context, file: File, title: String) {
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
        val intent = Intent(Intent.ACTION_SEND).apply { type = "image/jpeg"; putExtra(Intent.EXTRA_STREAM, uri); putExtra(Intent.EXTRA_TEXT, title); clipData = ClipData.newRawUri(title, uri); addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION) }
        context.startActivity(Intent.createChooser(intent, title).apply { addFlags(Intent.FLAG_ACTIVITY_NEW_TASK) })
    }
}
