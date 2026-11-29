package com.jerry.freealbum.ui.common

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Home
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.ui.theme.BrandRed
import com.jerry.freealbum.ui.theme.glassSurface
import com.jerry.freealbum.ui.theme.isDarkNow

/** 回主页入口统一放在 NavHost 外的独立布局行，至少 48dp 高，不覆盖页面操作。 */
@Composable
fun HomeFab(
    visible: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val strings = LocalStrings.current
    val label = strings["nav.home"]

    AnimatedVisibility(
        visible = visible,
        modifier = modifier,
        enter = fadeIn() + scaleIn(initialScale = 0.86f),
        exit = fadeOut() + scaleOut(targetScale = 0.86f),
    ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min=48.dp)
                    .clip(RoundedCornerShape(22.dp))
                    .glassSurface(
                        shape = RoundedCornerShape(22.dp),
                        elevation = 8.dp,
                    )
                    .clickable(role=Role.Button,onClick = onClick)
                    .padding(horizontal = 14.dp,vertical=8.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.Center,
            ) {
                Icon(
                    Icons.Filled.Home,
                    contentDescription = null,
                    tint = if (isDarkNow()) MaterialTheme.colorScheme.onSurface
                           else BrandRed,
                    modifier = Modifier.size(18.dp),
                )
                Spacer(Modifier.width(6.dp))
                Text(
                    text = label,
                    style = MaterialTheme.typography.labelLarge,
                    maxLines = 1,
                    overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                    color = if (isDarkNow()) MaterialTheme.colorScheme.onSurface
                            else BrandRed,
                )
            }
    }
}
