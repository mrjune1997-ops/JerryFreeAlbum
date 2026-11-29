package com.jerry.freealbum.ui.common

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.waitForUpOrCancellation
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.core.PriceDisplay
import com.jerry.freealbum.ui.theme.BrandRed
import com.jerry.freealbum.ui.theme.StateBlue
import com.jerry.freealbum.ui.theme.StateGrey
import com.jerry.freealbum.ui.theme.LiquidGlassHighlight
import com.jerry.freealbum.ui.theme.StateGreen
import com.jerry.freealbum.ui.theme.StateOrange
import com.jerry.freealbum.ui.theme.StateRed

/**
 * 价格标签。
 *
 * 四种状态的颜色刻意区分开：
 * - 正常报价：品牌红（客户一眼能看到数字）
 * - 询价：灰底无数字
 * - 全零占位：灰底 + 明确不显示 0.00
 *
 * 这里绝不允许把 PlaceholderZero 渲染成 "¥0.00" ——
 * 那正是文档 §8.4 要防的事故：客户看到满屏 0.00 会以为白送。
 */
@Composable
fun PriceTag(
    display: PriceDisplay,
    modifier: Modifier = Modifier,
    emphasized: Boolean = false,
) {
    val (text, fg, bg) = when (display) {
        is PriceDisplay.Amount -> Triple(
            display.text,
            Color.White,
            BrandRed,
        )
        PriceDisplay.Inquiry, PriceDisplay.PlaceholderZero ->
            Triple(LocalStrings.current["action.inquiry"], MaterialTheme.colorScheme.onSurfaceVariant,
                MaterialTheme.colorScheme.surfaceVariant)
        PriceDisplay.HiddenByAlbum ->
            Triple(LocalStrings.current["action.inquiry"], MaterialTheme.colorScheme.onSurfaceVariant,
                MaterialTheme.colorScheme.surfaceVariant)
    }

    Box(
        modifier = modifier
            .clip(RoundedCornerShape(if (emphasized) 14.dp else 10.dp))
            .background(bg.copy(alpha = if (display is PriceDisplay.Amount) 0.94f else 0.72f))
            .border(
                0.75.dp,
                if (display is PriceDisplay.Amount) LiquidGlassHighlight.copy(alpha = 0.36f)
                else MaterialTheme.colorScheme.outline.copy(alpha = 0.18f),
                RoundedCornerShape(if (emphasized) 14.dp else 10.dp),
            )
            .padding(
                horizontal = if (emphasized) 16.dp else 10.dp,
                vertical = if (emphasized) 8.dp else 5.dp,
            ),
    ) {
        Text(
            text = text,
            color = fg,
            style = if (emphasized) MaterialTheme.typography.headlineSmall
            else MaterialTheme.typography.labelMedium,
            fontWeight = FontWeight.SemiBold,
        )
    }
}

/** 同步状态一行（文档 §7.1 的文案与配色表）。 */
@Composable
fun SyncStatusLine(
    text: String,
    color: Color,
    progress: Float? = null,
    showDot: Boolean = false,
    onClick: (() -> Unit)? = null,
    /**
     * 行尾的附加动作（目前只用于「取消同步」）。
     *
     * 单独开一个插槽而不是复用 [onClick]：整行点击的语义是
     * 「把中断的同步继续下去」，而取消是**相反**的动作。
     * 两者共用一个点击区域，用户想继续却误触取消，
     * 25MB 下到一半就白费了。
     */
    trailing: (@Composable () -> Unit)? = null,
    modifier: Modifier = Modifier,
) {
    Column(modifier.fillMaxWidth()) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier
                .fillMaxWidth()
                .then(if (onClick != null) Modifier.clickable { onClick() } else Modifier)
                .padding(vertical = 2.dp),
        ) {
            if (showDot) {
                Box(
                    Modifier
                        .size(7.dp)
                        .clip(RoundedCornerShape(50))
                        .background(color)
                )
                Spacer(Modifier.width(6.dp))
            }
            Text(
                text = text,
                color = color,
                style = MaterialTheme.typography.labelMedium,
                fontWeight = FontWeight.Medium,
                modifier = Modifier.weight(1f, fill = false),
            )
            if (trailing != null) {
                Spacer(Modifier.width(8.dp))
                trailing()
            }
        }
        if (progress != null) {
            val animated by animateFloatAsState(progress, label = "syncProgress")
            Spacer(Modifier.height(6.dp))
            LinearProgressIndicator(
                progress = { animated },
                modifier = Modifier
                    .fillMaxWidth()
                    .height(3.dp)
                    .clip(RoundedCornerShape(2.dp)),
                color = color,
                trackColor = MaterialTheme.colorScheme.surfaceVariant,
                drawStopIndicator = {},
            )
        }
    }
}

/**
 * 全零价格横幅（文档 §8.4）。
 *
 * 设计取舍：不遮挡内容、可关闭，但**每次启动重现** ——
 * 「关掉就永久不再提示」会让销售在正式报价时忘掉这件事。
 */
@Composable
fun AllZeroBanner(onDismiss: () -> Unit, modifier: Modifier = Modifier) {
    Row(
        modifier = modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(StateOrange.copy(alpha = 0.12f))
            .border(0.75.dp, StateOrange.copy(alpha = 0.34f), RoundedCornerShape(16.dp))
            .padding(start = 14.dp, end = 6.dp, top = 12.dp, bottom = 12.dp),
        verticalAlignment = Alignment.Top,
    ) {
        Icon(
            Icons.Filled.Warning,
            contentDescription = null,
            tint = StateOrange,
            modifier = Modifier.size(18.dp).padding(top = 1.dp),
        )
        Spacer(Modifier.width(9.dp))
        Text(
            text = LocalStrings.current["banner.all_zero"],
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurface,
            modifier = Modifier.weight(1f),
        )
        Icon(
            Icons.Filled.Close,
            contentDescription = LocalStrings.current["banner.dismiss"],
            tint = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier
                .size(30.dp)
                .clip(RoundedCornerShape(50))
                .clickable { onDismiss() }
                .padding(7.dp),
        )
    }
}

/**
 * 空态/错误态。
 *
 * 文档 §12 要求「所有空态、错误态都有明确引导，不出现纯文字死胡同」，
 * 所以 primary 动作是必填参数，调用点必须想清楚「让用户做什么」。
 */
@Composable
fun MessageState(
    title: String,
    detail: String = "",
    primaryLabel: String,
    onPrimary: () -> Unit,
    secondaryLabel: String? = null,
    onSecondary: (() -> Unit)? = null,
    tint: Color = StateGrey,
    modifier: Modifier = Modifier,
    scrollable: Boolean = true,
) {
    val pressed = androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(false) }
    val pressModifier = Modifier.pointerInput(Unit) {
        awaitEachGesture {
            awaitFirstDown(requireUnconsumed = false)
            pressed.value = true
            waitForUpOrCancellation()
            pressed.value = false
        }
    }
    val scale by animateFloatAsState(
        targetValue = if (pressed.value) 0.97f else 1f,
        animationSpec = spring(dampingRatio = 0.72f, stiffness = 650f),
        label = "messageButtonPress",
    )
    Column(
        modifier = modifier
            .fillMaxWidth()
            .then(if (scrollable) Modifier.verticalScroll(rememberScrollState()) else Modifier)
            .padding(horizontal = 32.dp, vertical = 24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Text(
            text = title,
            style = MaterialTheme.typography.titleLarge,
            color = MaterialTheme.colorScheme.onSurface,
        )
        if (detail.isNotBlank()) {
            Spacer(Modifier.height(8.dp))
            Text(
                text = detail,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Spacer(Modifier.height(20.dp))
        androidx.compose.material3.Button(
            onClick = onPrimary,
            modifier = Modifier
                .heightIn(min=48.dp)
                .then(pressModifier)
                .graphicsLayer(scaleX = scale, scaleY = scale),
            shape = RoundedCornerShape(14.dp),
            colors = androidx.compose.material3.ButtonDefaults.buttonColors(
                containerColor = MaterialTheme.colorScheme.primary,
            ),
        ) { Text(primaryLabel) }

        if (secondaryLabel != null && onSecondary != null) {
            Spacer(Modifier.height(8.dp))
            androidx.compose.material3.TextButton(onClick = onSecondary) {
                Text(secondaryLabel)
            }
        }
    }
}

/** 状态色映射，供列表顶部一行使用。 */
object StatusColors {
    val syncing = StateBlue
    val paused = StateOrange
    val diskFull = StateRed
    val pending = StateBlue
    val ok = StateGreen
    val idle = StateGrey
}
