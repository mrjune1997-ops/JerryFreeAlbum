package com.jerry.freealbum.ui.theme

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.isSystemInDarkTheme

/**
 * 液态玻璃材质。
 *
 * 为什么不用 `Modifier.blur()`
 * ---------------------------
 * Compose 的 `blur` 是**把元素自己模糊**，不是模糊它背后的内容。
 * 想要 CSS `backdrop-filter` 那种效果，只能把背景再画一遍并模糊，
 * 在一屏放几十张卡片的网格里等于每帧多渲染几十个全屏图层 ——
 * 中低端机直接掉到 20fps。
 *
 * 所以这里走「**看起来**是玻璃」的路线：
 * 半透明底色 + 顶部斜向高光渐变 + 1px 内高光边 + 柔和外阴影。
 * 背景本身是柔和的渐变色块（见 [GlassBackdrop]），
 * 透过半透明卡面时自然形成层次，观感与真模糊非常接近，
 * 而代价只是一次渐变绘制。
 */

/** 圆角尺度。统一在这里改，所有卡面跟着变。 */
object GlassRadius {
    val card = 22.dp
    val chip = 14.dp
    val bar = 18.dp
    val field = 16.dp
}

/**
 * 当前主题下的玻璃配色。
 *
 * 深浅两套必须分开：深色下「半透明白」是提亮，浅色下同样的值
 * 会让卡片变成一片惨白、和背景糊在一起。浅色要改用低透明度白 +
 * 深一点的描边，才能既透又立得住。
 */
private data class GlassPalette(
    val fill: Color,
    val edge: Color,
    val bottomGlow: Color,
    val shadow: Color,
    val highlight: Color,
)

@Composable
@ReadOnlyComposable
private fun glassPalette(dark: Boolean = isSystemInDarkTheme()): GlassPalette =
    if (dark) {
        GlassPalette(
            fill = Color(0x1FFFFFFF),      // 12% 白
            edge = Color(0x33FFFFFF),      // 20% 白描边
            bottomGlow = Color(0x0DFFFFFF),
            shadow = Color(0x66000000),
            highlight = Color(0x42FFFFFF),
        )
    } else {
        GlassPalette(
            fill = Color(0xB8FFFFFF),      // 72% 白，浅色下更实一点保证对比度
            edge = Color(0x40FFFFFF),
            bottomGlow = Color(0x08FFFFFF),
            shadow = Color(0x1F000000),
            highlight = Color(0xCCFFFFFF),
        )
    }

/**
 * 玻璃卡面。
 *
 * @param shape 外形，默认 [GlassRadius.card] 圆角
 * @param elevation 阴影高度。浮层（对比条、悬浮按钮）给大一些，
 *                  平铺卡片给小一些 —— 层级靠高度区分，不靠颜色。
 * @param tint 叠加色。强调态（品牌红）传进来即可，不用另写一套。
 */
fun Modifier.glassSurface(
    shape: Shape = RoundedCornerShape(GlassRadius.card),
    elevation: Dp = 8.dp,
    tint: Color = Color.Transparent,
): Modifier = composed {
    val palette = glassPalette()

    this
        // 阴影先画：它必须落在半透明卡面之外，否则会被半透明层吃掉。
        .shadow(
            elevation = elevation,
            shape = shape,
            ambientColor = palette.shadow,
            spotColor = palette.shadow,
        )
        .clip(shape)
        .background(palette.fill)
        .background(tint)
        .drawBehind {
            // 顶部斜向高光：模拟光线从左上打过来时玻璃表面的反射。
            // 到 62% 高度就完全消失 —— 高光铺到底部就不是玻璃，是发白的卡片。
            drawRect(
                brush = Brush.linearGradient(
                    colors = listOf(
                        palette.highlight.copy(alpha = 0.55f),
                        palette.highlight.copy(alpha = 0.10f),
                        Color.Transparent,
                    ),
                    start = Offset.Zero,
                    end = Offset(size.width * 0.35f, size.height * 0.62f),
                ),
                size = Size(size.width, size.height),
            )
            // 底部反光：很淡的一层，让卡片下缘不至于突然切断。
            drawRect(
                brush = Brush.verticalGradient(
                    colors = listOf(Color.Transparent, palette.bottomGlow),
                    startY = size.height * 0.72f,
                    endY = size.height,
                ),
            )
            // 内高光边用 drawBehind 而不是 border()：
            // border 画在裁剪之外会被切掉一半，内侧 0.9dp 才是玻璃该有的亮边。
            // Resolve the actual outline from the supplied shape. A fixed pixel
            // radius breaks asymmetric corners and non-rounded custom shapes.
            val outline = shape.createOutline(size, layoutDirection, this)
            val outlinePath = androidx.compose.ui.graphics.Path().apply {
                when (outline) {
                    is androidx.compose.ui.graphics.Outline.Rounded -> addRoundRect(outline.roundRect)
                    is androidx.compose.ui.graphics.Outline.Rectangle -> addRect(outline.rect)
                    is androidx.compose.ui.graphics.Outline.Generic -> addPath(outline.path)
                }
            }
            drawPath(
                path = outlinePath,
                color = palette.edge,
                style = Stroke(width = 0.9.dp.toPx()),
            )
        }
}

/** 只有描边、没有填充的玻璃层，用于分隔线与次级容器。 */
fun Modifier.glassOutline(
    shape: Shape = RoundedCornerShape(GlassRadius.chip),
): Modifier = composed {
    this.border(0.9.dp, glassPalette().edge, shape)
}

/**
 * 背景。作为**根容器的背景**使用，不是一个独立的兄弟节点。
 *
 * 为什么不做成 `@Composable GlassBackdrop()` 插在页面里：
 * 各个页面的根容器有的是 Column、有的是 Box。往 Column 里插一个
 * fillMaxSize 的兄弟节点，会把真正的内容挤出屏幕 —— 这类布局回归
 * 在编译期完全看不出来。用 Modifier 就永远只影响被修饰的那一个节点。
 *
 * 用大半径径向渐变而不是 blur：渐变本身就是软的，
 * 不需要额外的模糊通道，省一层 GPU 开销。
 */
fun Modifier.glassBackdrop(dark: Boolean): Modifier = this.drawBehind {
    val base = if (dark) Color(0xFF090A0F) else Color(0xFFF2F4F8)
    drawRect(base)

    // 深色下用低饱和的冷紫、品牌红、青蓝；浅色下用更淡的同色系。
    // 半径按屏幕短边比例给，避免在平板上出现几团巨大的色斑。
    val unit = minOf(size.width, size.height)
    val blobs = if (dark) {
        listOf(
            Triple(Color(0xFF2B1B4A), 0.06f to 0.02f, 0.85f),
            Triple(Color(0xFF4A1210), 0.72f to 0.14f, 0.78f),
            Triple(Color(0xFF102A3E), 0.30f to 0.86f, 0.82f),
        )
    } else {
        listOf(
            Triple(Color(0xFFC9D8FF), 0.06f to 0.02f, 0.85f),
            Triple(Color(0xFFFFD9D2), 0.72f to 0.14f, 0.78f),
            Triple(Color(0xFFD6F0FF), 0.30f to 0.86f, 0.82f),
        )
    }
    blobs.forEach { (color, position, ratio) ->
        val center = Offset(size.width * position.first, size.height * position.second)
        val radius = unit * ratio
        drawCircle(
            brush = Brush.radialGradient(
                colors = listOf(color, Color.Transparent),
                center = center,
                radius = radius,
            ),
            radius = radius,
            center = center,
        )
    }
}

/** 暗色与否由调用方决定，避免在 Modifier 里读主题。 */
@Composable
@ReadOnlyComposable
fun isDarkNow(): Boolean = isSystemInDarkTheme()
