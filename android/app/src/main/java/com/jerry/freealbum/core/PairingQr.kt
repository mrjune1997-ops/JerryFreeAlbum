package com.jerry.freealbum.core

import com.google.zxing.BarcodeFormat
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.MultiFormatReader
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer

/** Shared by the image picker and the desktop-generated QR compatibility tests. */
object PairingQr {
    fun decode(pixels: IntArray, width: Int, height: Int): String? {
        val source = RGBLuminanceSource(width, height, pixels)
        val hints = mapOf(DecodeHintType.POSSIBLE_FORMATS to listOf(BarcodeFormat.QR_CODE),
            DecodeHintType.TRY_HARDER to true, DecodeHintType.CHARACTER_SET to "UTF-8")
        return sequenceOf(source, source.invert()).firstNotNullOfOrNull { image ->
            runCatching { MultiFormatReader().decode(BinaryBitmap(HybridBinarizer(image)), hints).text }.getOrNull()
        }
    }
}
