package com.jerry.freealbum

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.unit.LayoutDirection
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.jerry.freealbum.core.LocalLocale
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.core.LocalTerms
import com.jerry.freealbum.core.Locales
import com.jerry.freealbum.ui.FreeAlbumNavHost
import com.jerry.freealbum.ui.Routes
import com.jerry.freealbum.ui.theme.FreeAlbumTheme

class MainActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()

        setContent {
            val app = application as FreeAlbumApp
            val locale = app.container.localeController
            val lang by locale.lang.collectAsStateWithLifecycle()
            val strings by locale.strings.collectAsStateWithLifecycle()
            val terms by locale.terms.collectAsStateWithLifecycle()

            // 阿拉伯语等 RTL 语言的布局方向翻转。
            //
            // 用 LocalLayoutDirection 而不是 Configuration.setLayoutDirection：
            // 后者要重建 Activity 才能生效（会丢导航栈与页面状态）。
            // Compose 里改 LocalLayoutDirection 即可让 Row/Icon 等
            // 自动镜像，但 Text 的对齐需要显式 TextAlign.Start ——
            // Compose 的 Text 默认就是 Start 对齐，会跟着走。
            val direction = remember(lang) {
                if (Locales.isRtl(lang)) LayoutDirection.Rtl else LayoutDirection.Ltr
            }

            FreeAlbumTheme {
                CompositionLocalProvider(
                    LocalStrings provides strings,
                    LocalTerms provides terms,
                    LocalLocale provides lang,
                    LocalLayoutDirection provides direction,
                ) {
                    Surface(
                        modifier = Modifier.fillMaxSize(),
                        color = MaterialTheme.colorScheme.background,
                    ) {
                        val repo = app.container.repository

                        // 已配对直接进画册列表；否则首屏只有「扫一扫」（文档 §6.1）
                        val start = remember {
                            if (repo.isPaired) Routes.ALBUMS else Routes.PAIR
                        }
                        FreeAlbumNavHost(startDestination = start)
                    }
                }
            }
        }
    }
}
