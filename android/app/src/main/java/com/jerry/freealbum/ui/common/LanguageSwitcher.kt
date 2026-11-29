package com.jerry.freealbum.ui.common

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Language
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import com.jerry.freealbum.core.LocalLocale
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.core.Locales
import com.jerry.freealbum.core.LocaleController

/**
 * 统一语言切换器。
 *
 * 独立成组件是为了让配对页、画册页和设置页使用同一套交互：
 * 图标 + 当前语言名作为触发器，选项显示各语言自称；
 * 不把语言名翻译成当前语言，用户能通过熟悉的文字找到自己的语言。
 */
@Composable
fun LanguageSwitcher(
    controller: LocaleController,
    modifier: Modifier = Modifier,
) {
    val strings = LocalStrings.current
    val current = LocalLocale.current
    var expanded by remember { mutableStateOf(false) }

    Box(modifier) {
        Row(
            modifier = Modifier
                .clip(RoundedCornerShape(14.dp))
                .background(MaterialTheme.colorScheme.surface.copy(alpha = 0.72f))
                .clickable { expanded = true }
                .padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                Icons.Filled.Language,
                contentDescription = strings["lang.switch"],
                tint = MaterialTheme.colorScheme.primary,
            )
            Spacer(Modifier.width(7.dp))
            Text(
                Locales.displayNames[current] ?: current,
                style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.onSurface,
            )
        }
        DropdownMenu(
            expanded = expanded,
            onDismissRequest = { expanded = false },
        ) {
            Locales.supported.forEach { language ->
                DropdownMenuItem(
                    text = {
                        Row(
                            Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(Locales.displayNames[language] ?: language)
                            if (language == current) {
                                Text("✓", color = MaterialTheme.colorScheme.primary)
                            }
                        }
                    },
                    onClick = {
                        controller.setLanguage(language)
                        expanded = false
                    },
                )
            }
        }
    }
}
