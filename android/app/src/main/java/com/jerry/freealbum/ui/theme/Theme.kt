package com.jerry.freealbum.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

/**
 * 主题。
 *
 * 视觉基调取自 YOBIS 品牌：近黑底 + 一道红点缀（与 PC 端海报风格一致）。
 * 深色是默认值 —— 展会现场环境光复杂、客户围看时深色底更能压住
 * 产品图的高光，也让缩略图网格显得整齐。
 */

// 品牌色（保留 YOBIS 经典红点缀，并增加极光液态高光色）
val BrandRed = Color(0xFFE53935)
val BrandRedLight = Color(0xFFFF5252)
val LiquidGlassHighlight = Color(0x42FFFFFF)
val LiquidGlassShadow = Color(0x55000000)
val LiquidGlassTint = Color(0x14FFFFFF)

// 卡面配色与圆角等材质令牌集中在 Glass.kt ——
// 它们要与「高光位置、描边宽度」一起调，分开放会调不准。

// 深色（苹果液态玻璃深色主题：多层半透明深度）
private val DarkBg = Color(0xFF090A0F)
private val DarkSurface = Color(0xCC161B22) // 半透明毛玻璃底色
private val DarkSurfaceHigh = Color(0xEE1E242C)
private val DarkOutline = Color(0x38FFFFFF) // 细微边缘高光
private val DarkText = Color(0xFFF0F3F6)
private val DarkTextDim = Color(0xFF8B949E)

// 浅色（苹果液态玻璃浅色主题）
private val LightBg = Color(0xFFF2F4F8)
private val LightSurface = Color(0xE6FFFFFF)
private val LightSurfaceHigh = Color(0xFFE4E7EC)
private val LightOutline = Color(0x26000000)
private val LightText = Color(0xFF1A1D24)
private val LightTextDim = Color(0xFF656D76)

// 状态色（文档 §7.1 的颜色约定）
val StateBlue = Color(0xFF3D8BFD)
val StateOrange = Color(0xFFD98324)
val StateRed = Color(0xFFD9382C)
val StateGreen = Color(0xFF2E9E5B)
val StateGrey = Color(0xFF7C8590)

private val DarkScheme = darkColorScheme(
    primary = BrandRedLight,
    onPrimary = Color.White,
    primaryContainer = Color(0xFF4A1210),
    onPrimaryContainer = Color(0xFFFFDAD6),
    secondary = Color(0xFFB8C2CF),
    onSecondary = Color(0xFF1A1F26),
    background = DarkBg,
    onBackground = DarkText,
    surface = DarkSurface,
    onSurface = DarkText,
    surfaceVariant = DarkSurfaceHigh,
    onSurfaceVariant = DarkTextDim,
    outline = DarkOutline,
    outlineVariant = Color(0xFF232830),
    error = StateRed,
    onError = Color.White,
)

private val LightScheme = lightColorScheme(
    primary = BrandRed,
    onPrimary = Color.White,
    primaryContainer = Color(0xFFFFDAD6),
    onPrimaryContainer = Color(0xFF410002),
    secondary = Color(0xFF515B67),
    onSecondary = Color.White,
    background = LightBg,
    onBackground = LightText,
    surface = LightSurface,
    onSurface = LightText,
    surfaceVariant = LightSurfaceHigh,
    onSurfaceVariant = LightTextDim,
    outline = LightOutline,
    outlineVariant = Color(0xFFE6E9EF),
    error = StateRed,
    onError = Color.White,
)

/**
 * 字号刻意偏大。
 *
 * 使用场景是「销售举着手机给客户看」，观看距离比日常使用远，
 * 客户也常是中老年人。正文 16sp 起步，产品名 18sp。
 */
private val AppTypography = Typography(
    displaySmall = TextStyle(fontSize = 32.sp, fontWeight = FontWeight.SemiBold, lineHeight = 38.sp, letterSpacing = (-0.4).sp),
    headlineMedium = TextStyle(fontSize = 26.sp, fontWeight = FontWeight.SemiBold, lineHeight = 32.sp, letterSpacing = (-0.2).sp),
    headlineSmall = TextStyle(fontSize = 21.sp, fontWeight = FontWeight.SemiBold, lineHeight = 27.sp),
    titleLarge = TextStyle(fontSize = 19.sp, fontWeight = FontWeight.SemiBold, lineHeight = 25.sp),
    titleMedium = TextStyle(fontSize = 16.sp, fontWeight = FontWeight.Medium, lineHeight = 22.sp),
    bodyLarge = TextStyle(fontSize = 16.sp, fontWeight = FontWeight.Normal, lineHeight = 24.sp),
    bodyMedium = TextStyle(fontSize = 14.sp, fontWeight = FontWeight.Normal, lineHeight = 20.sp),
    labelLarge = TextStyle(fontSize = 15.sp, fontWeight = FontWeight.Medium, lineHeight = 20.sp),
    labelMedium = TextStyle(fontSize = 13.sp, fontWeight = FontWeight.Medium, lineHeight = 18.sp),
    labelSmall = TextStyle(fontSize = 11.sp, fontWeight = FontWeight.Medium, lineHeight = 14.sp),
)

@Composable
fun FreeAlbumTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit,
) {
    MaterialTheme(
        colorScheme = if (darkTheme) DarkScheme else LightScheme,
        typography = AppTypography,
        content = content,
    )
}
