package com.jerry.freealbum.ui.share

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RectF
import androidx.exifinterface.media.ExifInterface
import java.io.File

/** Decode one bounded bitmap at a time; PDF and cards use the same fit and EXIF rules. */
object ExportImages {
    fun decode(paths: List<String>, maxSide: Int): Bitmap? {
        for (path in paths) {
            if (path.isBlank() || !File(path).isFile) continue
            try {
                val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeFile(path, bounds)
                if (bounds.outWidth <= 0 || bounds.outHeight <= 0) continue
                var sample = 1
                while (maxOf(bounds.outWidth, bounds.outHeight) / (sample * 2) >= maxSide) sample *= 2
                val original = BitmapFactory.decodeFile(path, BitmapFactory.Options().apply { inSampleSize = sample }) ?: continue
                val orientation = runCatching { ExifInterface(path).getAttributeInt(ExifInterface.TAG_ORIENTATION, 1) }.getOrDefault(1)
                val matrix = Matrix().apply {
                    when (orientation) {
                        2 -> setScale(-1f, 1f)
                        3 -> setRotate(180f)
                        4 -> setScale(1f, -1f)
                        5 -> { setRotate(90f); postScale(-1f, 1f) }
                        6 -> setRotate(90f)
                        7 -> { setRotate(-90f); postScale(-1f, 1f) }
                        8 -> setRotate(-90f)
                    }
                }
                if (matrix.isIdentity) return original
                val rotated = try { Bitmap.createBitmap(original, 0, 0, original.width, original.height, matrix, true) }
                    finally { original.recycle() }
                return rotated
            } catch (_: Exception) { /* Try a thumbnail or the next product image. */ }
        }
        return null
    }

    fun drawFit(canvas: Canvas, bitmap: Bitmap, box: RectF) {
        val scale = minOf(box.width() / bitmap.width, box.height() / bitmap.height)
        val width = bitmap.width * scale
        val height = bitmap.height * scale
        val left = box.centerX() - width / 2
        val top = box.centerY() - height / 2
        canvas.drawBitmap(bitmap, null, RectF(left, top, left + width, top + height), Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG))
    }
}
