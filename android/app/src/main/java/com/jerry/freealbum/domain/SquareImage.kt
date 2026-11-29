package com.jerry.freealbum.domain

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Rect
import androidx.exifinterface.media.ExifInterface
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException

/**
 * 把手机上传的图片整理成画册要的 1:1 正方形。
 *
 * 为什么必须在这里做，而不是交给电脑端
 * ----------------------------------
 * 电脑端的 `images.save()` 只做 EXIF 转正 + 缩放，**不填充**。
 * 如果手机上直接传一张 4:3 的图过去，电脑端会原样存成 4:3，
 * 画册里就会出现横向留白、缩略图与详情图比例不一致的问题 ——
 * 而这时候用户已经在现场了，回不去电脑上补。
 *
 * 所以约定：**手机端负责产出 1:1，电脑端只管存储**。
 * 服务端再收到 1:1 时不会二次填充（见 images.py 的判断）。
 *
 * 填充规则
 * --------
 * 非 1:1 的图居中放进正方形，四周用纯色补齐：
 *  · 白底：适配画册白纸与大多数棚拍图（默认）
 *  · 黑底：适配黑底棚拍、发光灯具类产品（本品牌的主打品类）
 * 补齐而非裁切：裁切会切掉灯体的边缘或接线口，客户看不到完整产品。
 *
 * 尺寸
 * ----
 * 输出长边固定 1400，与电脑端 VIEW_MAX 一致 ——
 * 再大也只是让上传变慢，画册里永远用不到那个分辨率。
 */
object SquareImage {

    /** 输出长边。与 PC 端 `images.VIEW_MAX` 保持一致。 */
    const val OUTPUT_SIDE = 1400

    /**
     * 解码时的采样上限。
     *
     * 手机原图常见 4000×3000。若先整张解码再缩放，峰值内存约 48MB
     * （ARGB_8888），在中低端机上直接 OOM。所以先用 inSampleSize
     * 粗降到接近目标尺寸，再精确缩放。
     */
    private const val DECODE_MAX = 2400

    /** JPEG 质量。82 与电脑端 VIEW_Q 一致。 */
    private const val QUALITY = 82

    /** 输入体积上限。与电脑端 MAX_BYTES 同量级，超出基本是误选的原图/RAW。 */
    const val MAX_INPUT_BYTES = 40L * 1024 * 1024

    enum class PadColor(val argb: Int) {
        WHITE(Color.WHITE),
        BLACK(Color.BLACK),
    }

    sealed interface Result {
        data class Ok(
            val bytes: ByteArray,
            val side: Int,
            /** 原图是否本来就是 1:1（用于界面提示「已自动补齐」）。 */
            val padded: Boolean,
        ) : Result

        /** 文件太大。 */
        data object TooLarge : Result

        /** 不是能解出来的图片。 */
        data object DecodeFailed : Result
    }

    /**
     * 从文件读取并转成 1:1。
     *
     * 整个过程在调用方的 IO 线程上跑（见 `ImageUploader`）——
     * 这里不做 Dispatchers 切换，避免「以为切了其实没切」。
     */
    fun fromFile(file: File, pad: PadColor): Result {
        if (!file.isFile) return Result.DecodeFailed
        if (file.length() > MAX_INPUT_BYTES) return Result.TooLarge

        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.absolutePath, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return Result.DecodeFailed

        val opts = BitmapFactory.Options().apply {
            inSampleSize = sampleSizeFor(bounds.outWidth, bounds.outHeight)
            inPreferredConfig = Bitmap.Config.ARGB_8888
        }
        val decoded = try {
            BitmapFactory.decodeFile(file.absolutePath, opts)
        } catch (e: OutOfMemoryError) {
            // OOM 是 Error 不是 Exception，必须单独接 ——
            // 不接的话整页直接崩，而这里完全可以降级为「换一张图」。
            null
        } ?: return Result.DecodeFailed

        val upright = applyExifRotation(file, decoded)
        return try {
            square(upright, pad)
        } finally {
            // 中间图用完就还：一本画册要传几十张，漏一次就是几十 MB 常驻。
            if (upright !== decoded) upright.recycle()
            decoded.recycle()
        }
    }

    /** 直接处理字节（相机拍照走内存，不落临时文件）。 */
    fun fromBytes(data: ByteArray, pad: PadColor): Result {
        if (data.isEmpty()) return Result.DecodeFailed
        if (data.size > MAX_INPUT_BYTES) return Result.TooLarge

        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(data, 0, data.size, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return Result.DecodeFailed

        val opts = BitmapFactory.Options().apply {
            inSampleSize = sampleSizeFor(bounds.outWidth, bounds.outHeight)
            inPreferredConfig = Bitmap.Config.ARGB_8888
        }
        val decoded = try {
            BitmapFactory.decodeByteArray(data, 0, data.size, opts)
        } catch (e: OutOfMemoryError) {
            null
        } ?: return Result.DecodeFailed

        // 相机拍的 JPEG 也可能带 EXIF 方向（部分机型竖拍仍写 Orientation）。
        // 从内存解出来的 Bitmap 不带 EXIF，只能从原始字节读。
        val upright = applyExifRotation(data, decoded)
        return try {
            square(upright, pad)
        } finally {
            if (upright !== decoded) upright.recycle()
            decoded.recycle()
        }
    }

    // ------------------------------------------------------------------ 内部

    /**
     * 采样率取 2 的幂，且不小于 1。
     *
     * 取 2 的幂是因为 BitmapFactory 内部只认 2 的幂（其它值会被向下取整），
     * 自己算个 3 出来反而拿不到预期尺寸。
     */
    private fun sampleSizeFor(width: Int, height: Int): Int {
        var sample = 1
        var longSide = maxOf(width, height)
        while (longSide / 2 >= DECODE_MAX) {
            longSide /= 2
            sample *= 2
        }
        return sample
    }

    /**
     * 按 EXIF 把图转正。
     *
     * 手机竖拍时像素是横的，靠 EXIF 的 Orientation 告诉看图软件转过来。
     * 不处理的话客户在画册里看到的灯是躺着的 —— 这是画册类 App 最常见的事故。
     */
    private fun applyExifRotation(file: File, src: Bitmap): Bitmap {
        val orientation = try {
            ExifInterface(file.absolutePath)
                .getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL)
        } catch (e: IOException) {
            ExifInterface.ORIENTATION_NORMAL
        }
        return rotate(src, orientation)
    }

    private fun applyExifRotation(data: ByteArray, src: Bitmap): Bitmap {
        val orientation = try {
            ExifInterface(data.inputStream())
                .getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL)
        } catch (e: IOException) {
            ExifInterface.ORIENTATION_NORMAL
        }
        return rotate(src, orientation)
    }

    private fun rotate(src: Bitmap, orientation: Int): Bitmap {
        val matrix = android.graphics.Matrix()
        when (orientation) {
            ExifInterface.ORIENTATION_ROTATE_90 -> matrix.postRotate(90f)
            ExifInterface.ORIENTATION_ROTATE_180 -> matrix.postRotate(180f)
            ExifInterface.ORIENTATION_ROTATE_270 -> matrix.postRotate(270f)
            ExifInterface.ORIENTATION_FLIP_HORIZONTAL -> matrix.postScale(-1f, 1f)
            ExifInterface.ORIENTATION_FLIP_VERTICAL -> matrix.postScale(1f, -1f)
            ExifInterface.ORIENTATION_TRANSPOSE -> {
                matrix.postRotate(90f); matrix.postScale(-1f, 1f)
            }
            ExifInterface.ORIENTATION_TRANSVERSE -> {
                matrix.postRotate(270f); matrix.postScale(-1f, 1f)
            }
            else -> return src
        }
        return try {
            Bitmap.createBitmap(src, 0, 0, src.width, src.height, matrix, true)
        } catch (e: OutOfMemoryError) {
            // 转不动就保留原方向：躺着的图也比崩溃好，用户至少能看出是哪个产品。
            src
        }
    }

    /**
     * 居中放入正方形并编码为 JPEG。
     *
     * 分两步缩放（先缩到边长，再画进画布）而不是「直接 drawBitmap 带目标矩形」：
     * 后者在源图远大于目标时由 Canvas 内部做一次降采样，画质明显更糊
     * （尤其灯珠这种高频细节）。先 createScaledBitmap 用 filter=true
     * 得到干净的中间图，再 1:1 贴上去，细节保留得更好。
     */
    private fun square(src: Bitmap, pad: PadColor): Result {
        val w = src.width
        val h = src.height
        if (w <= 0 || h <= 0) return Result.DecodeFailed

        val isSquare = w == h
        val side = OUTPUT_SIDE

        val canvasBitmap = try {
            Bitmap.createBitmap(side, side, Bitmap.Config.ARGB_8888)
        } catch (e: OutOfMemoryError) {
            return Result.DecodeFailed
        }

        try {
            val canvas = Canvas(canvasBitmap)
            // 先铺底色：正方形图也会走这一步，成本可忽略，
            // 但能顺便把 PNG 的透明区域变成确定的底色（否则 JPEG 编码后变黑）。
            canvas.drawColor(pad.argb)

            // 等比缩放到「刚好装进正方形」
            val scale = side.toFloat() / maxOf(w, h)
            val drawW = (w * scale).toInt().coerceAtLeast(1)
            val drawH = (h * scale).toInt().coerceAtLeast(1)

            val scaled = if (w == drawW && h == drawH) {
                src
            } else {
                Bitmap.createScaledBitmap(src, drawW, drawH, true)
            }

            val left = ((side - drawW) / 2).toFloat()
            val top = ((side - drawH) / 2).toFloat()

            canvas.drawBitmap(
                scaled,
                Rect(0, 0, scaled.width, scaled.height),
                Rect(left.toInt(), top.toInt(), left.toInt() + drawW, top.toInt() + drawH),
                Paint(Paint.FILTER_BITMAP_FLAG),
            )
            if (scaled !== src) scaled.recycle()

            val out = ByteArrayOutputStream(256 * 1024)
            canvasBitmap.compress(Bitmap.CompressFormat.JPEG, QUALITY, out)
            return Result.Ok(out.toByteArray(), side, padded = !isSquare)
        } catch (e: OutOfMemoryError) {
            return Result.DecodeFailed
        } finally {
            canvasBitmap.recycle()
        }
    }
}
