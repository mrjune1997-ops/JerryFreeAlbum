package com.jerry.freealbum.ui

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.ui.unit.dp
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.navigation.NavHostController
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import com.jerry.freealbum.ui.albums.AlbumListScreen
import com.jerry.freealbum.ui.common.HomeFab
import com.jerry.freealbum.ui.compare.CompareScreen
import com.jerry.freealbum.ui.detail.ProductDetailScreen
import com.jerry.freealbum.ui.grid.ProductGridScreen
import com.jerry.freealbum.ui.match.MatchScreen
import com.jerry.freealbum.ui.pair.PairScreen
import com.jerry.freealbum.ui.rate.RateScreen
import com.jerry.freealbum.ui.selection.SelectionScreen
import com.jerry.freealbum.ui.quote.OfflineQuoteScreen

/**
 * 导航图。
 *
 * 只有一个 Activity，所有页面是 Compose destination。
 * 路由集中在这里声明，参数类型也在这里校验 ——
 * 分散在各处的 "product/12" 字符串是这类项目最常见的崩溃源。
 */
object Routes {
    const val SETTINGS = "catalogue-settings"
    const val PAIR = "pair"
    const val ALBUMS = "albums"

    /** 产品网格：专辑 id + 专辑名（避免进页后再查一次库） */
    const val GRID = "grid/{albumId}"
    fun grid(albumId: Int) = "grid/$albumId"

    const val DETAIL = "detail/{productId}"
    fun detail(productId: Int) = "detail/$productId"

    /** 拍照识图。albumId 用于把候选限制在本册。 */
    const val MATCH = "match/{albumId}"
    fun match(albumId: Int) = "match/$albumId"

    /** 横向对比，ids 为逗号串。 */
    const val COMPARE = "compare?ids={ids}&albumId={albumId}"
    fun compare(ids: List<Int>, albumId: Int = 0) = "compare?ids=${ids.joinToString(",")}&albumId=$albumId"

    /** 手动汇率录入。只影响本机显示，不回传电脑端。 */
    const val RATE = "rate/{albumId}"
    fun rate(albumId: Int) = "rate/$albumId"

    /** 选购单。 */
    const val SELECTION = "selection/{albumId}"
    fun selection(albumId: Int) = "selection/$albumId"

    const val OFFLINE_QUOTE = "offline-quote/{albumId}/{productId}/{variantId}"
    fun offlineQuote(albumId: Int, productId: Int = 0, variantId: Int? = null) =
        "offline-quote/$albumId/$productId/${variantId ?: 0}"
}

@Composable
fun FreeAlbumNavHost(
    startDestination: String,
    navController: NavHostController = rememberNavController(),
) {
    // 当前路由决定底部导航区的入口。
    // 用 currentBackStackEntryAsState 而不是自己记一个 var：
    // 手势返回、系统返回键、代码 navigate 都会改栈，自己记必然漏。
    // 变量名不叫 entry：下面每个 composable 块都有 `{ entry -> }`，
    // 同名会让阅读时误以为是同一个对象。
    val curEntry by navController.currentBackStackEntryAsState()
    val curRoute = curEntry?.destination?.route

    Column(Modifier.fillMaxSize()
        .safeDrawingPadding()
        .imePadding()) {
        NavHost(navController = navController, startDestination = startDestination,
            modifier=Modifier.weight(1f).fillMaxWidth()) {
            composable(Routes.SETTINGS) {
                com.jerry.freealbum.ui.catalogue.CatalogueSettings(
                    onBack = { navController.popBackStack() },
                    onBrowse = { navController.navigate(Routes.ALBUMS) { launchSingleTop = true } },
                    onOfflineQuotes = { navController.navigate(Routes.offlineQuote(0)) },
                )
            }

            composable(Routes.PAIR) {
                PairScreen(
                    onPaired = {
                        navController.navigate(Routes.ALBUMS) {
                            // 配对完成后移除配对页，返回键不再回到扫码
                            popUpTo(Routes.PAIR) { inclusive = true }
                        }
                    },
                    onBrowseSample = {
                        navController.navigate(Routes.ALBUMS) {
                            popUpTo(Routes.PAIR) { inclusive = true }
                        }
                    },
                )
            }

            composable(Routes.ALBUMS) {
                AlbumListScreen(
                    onOpenAlbum = { id -> navController.navigate(Routes.grid(id)) },
                    onRepair = {
                        navController.navigate(Routes.PAIR) {
                            popUpTo(Routes.ALBUMS) { inclusive = true }
                        }
                    },
                )
            }

            composable(
                route = Routes.GRID,
                arguments = listOf(navArgument("albumId") { type = NavType.IntType }),
            ) { entry ->
                val albumId = entry.arguments?.getInt("albumId") ?: return@composable
                ProductGridScreen(
                    albumId = albumId,
                    onOpenProduct = { pid -> navController.navigate(Routes.detail(pid)) },
                    onOpenMatch = { navController.navigate(Routes.match(albumId)) },
                    onOpenCompare = { ids -> navController.navigate(Routes.compare(ids,albumId)) },
                    onOpenRate = { id -> navController.navigate(Routes.rate(id)) },
                    onOpenSelection = { navController.navigate(Routes.selection(albumId)) },
                    onOpenOfflineQuote = { navController.navigate(Routes.offlineQuote(albumId)) },
                    onBack = { navController.popBackStack() },
                )
            }

            composable(
                route = Routes.SELECTION,
                arguments = listOf(navArgument("albumId") { type = NavType.IntType }),
            ) { entry ->
                val albumId = entry.arguments?.getInt("albumId") ?: return@composable
                SelectionScreen(
                    albumId = albumId,
                    onBack = { navController.popBackStack() },
                    onOpenProduct = { pid -> navController.navigate(Routes.detail(pid)) },
                )
            }

            composable(
                route = Routes.RATE,
                arguments = listOf(navArgument("albumId") { type = NavType.IntType }),
            ) { entry ->
                val albumId = entry.arguments?.getInt("albumId") ?: return@composable
                RateScreen(
                    albumId = albumId,
                    onBack = { navController.popBackStack() },
                )
            }

            composable(
                route = Routes.DETAIL,
                arguments = listOf(navArgument("productId") { type = NavType.IntType }),
            ) { entry ->
                val productId = entry.arguments?.getInt("productId") ?: return@composable
                ProductDetailScreen(
                    productId = productId,
                    onBack = { navController.popBackStack() },
                    onOpenMatch = { albumId -> navController.navigate(Routes.match(albumId)) },
                    onOpenOfflineQuote = { albumId, productId, variantId -> navController.navigate(Routes.offlineQuote(albumId, productId, variantId)) },
                )
            }

            composable(
                route = Routes.OFFLINE_QUOTE,
                arguments = listOf(
                    navArgument("albumId") { type = NavType.IntType },
                    navArgument("productId") { type = NavType.IntType },
                    navArgument("variantId") { type = NavType.IntType; defaultValue = 0 },
                ),
            ) { entry ->
                OfflineQuoteScreen(
                    albumId = entry.arguments?.getInt("albumId") ?: 0,
                    productId = entry.arguments?.getInt("productId") ?: 0,
                    variantId = entry.arguments?.getInt("variantId")?.takeIf { it != 0 },
                    onBack = { navController.popBackStack() },
                )
            }

            composable(
                route = Routes.MATCH,
                arguments = listOf(navArgument("albumId") { type = NavType.IntType }),
            ) { entry ->
                val albumId = entry.arguments?.getInt("albumId") ?: return@composable
                MatchScreen(
                    albumId = albumId,
                    onBack = { navController.popBackStack() },
                    onOpenProduct = { pid ->
                        navController.navigate(Routes.detail(pid)) {
                            popUpTo(Routes.MATCH) { inclusive = true }
                        }
                    },
                    onBrowseAll = {
                        navController.navigate(Routes.grid(albumId)) {
                            popUpTo(Routes.MATCH) { inclusive = true }
                        }
                    },
                )
            }

            composable(
                route = Routes.COMPARE,
                arguments = listOf(navArgument("ids") {
                    type = NavType.StringType
                    defaultValue = ""
                },navArgument("albumId") { type=NavType.IntType;defaultValue=0 }),
            ) { entry ->
                val raw = entry.arguments?.getString("ids").orEmpty()
                val ids = raw.split(',').mapNotNull { it.trim().toIntOrNull() }
                CompareScreen(
                    productIds = ids,
                    albumId = entry.arguments?.getInt("albumId") ?: 0,
                    onBack = { navController.popBackStack() },
                    onOpenProduct = { pid -> navController.navigate(Routes.detail(pid)) },
                )
            }
        }

        // Column measures this row before allocating the remaining space to NavHost.
        // System bars, keyboard and font size never require a guessed bottom offset.
        if (WindowInsets.ime.getBottom(androidx.compose.ui.platform.LocalDensity.current) == 0)
        Row(Modifier.fillMaxWidth().padding(horizontal=12.dp,vertical=6.dp),
            verticalAlignment=androidx.compose.ui.Alignment.CenterVertically,
            horizontalArrangement=androidx.compose.foundation.layout.Arrangement.spacedBy(12.dp)) {
            HomeFab(visible=curRoute!=null && curRoute!=Routes.PAIR,modifier=Modifier.weight(1f),onClick={
                navController.navigate(Routes.PAIR) {
                    popUpTo(navController.graph.id) {inclusive=true}
                    launchSingleTop=true
                }
            })
            if(curRoute==Routes.PAIR || curRoute==Routes.ALBUMS) {
                androidx.compose.material3.TextButton(
                    onClick={navController.navigate(Routes.SETTINGS){launchSingleTop=true}},
                    modifier=Modifier.weight(1f).heightIn(min=48.dp)) {
                    androidx.compose.material3.Text(com.jerry.freealbum.core.LocalStrings.current["nav.settings"],maxLines=1,
                        overflow=androidx.compose.ui.text.style.TextOverflow.Ellipsis)
                }
            }
        }
    }
}
