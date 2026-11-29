package com.jerry.freealbum.ui.grid

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.CameraAlt
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.CurrencyExchange
import androidx.compose.material.icons.filled.GridView
import androidx.compose.material.icons.filled.ReceiptLong
import androidx.compose.material.icons.filled.Share
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.core.LocalTerms
import com.jerry.freealbum.core.PricePolicy
import com.jerry.freealbum.data.db.ImageEntity
import com.jerry.freealbum.data.db.ProductEntity
import com.jerry.freealbum.ui.common.AllZeroBanner
import com.jerry.freealbum.ui.common.MessageState
import com.jerry.freealbum.ui.common.PriceTag
import com.jerry.freealbum.ui.common.ProductThumb
import com.jerry.freealbum.ui.theme.BrandRed
import com.jerry.freealbum.ui.theme.GlassRadius
import com.jerry.freealbum.ui.theme.glassBackdrop
import com.jerry.freealbum.ui.theme.isDarkNow
import com.jerry.freealbum.ui.theme.glassSurface
import com.jerry.freealbum.ui.share.ShareCard
import com.jerry.freealbum.ui.share.ShareOptionsDialog
import com.jerry.freealbum.ui.share.ShareProfileStore
import com.jerry.freealbum.domain.ExportMediaRules
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/**
 * 产品网格（文档 §6.2）。
 *
 * 主场景是「客户问有没有 300W 的，销售在列表里翻」，
 * 所以搜索框常驻、品类 chips 一行可横滑、缩略图优先。
 */
@Composable
fun ProductGridScreen(
    albumId: Int,
    onOpenProduct: (Int) -> Unit,
    onOpenMatch: () -> Unit,
    onOpenCompare: (List<Int>) -> Unit,
    onOpenRate: (Int) -> Unit,
    onOpenSelection: () -> Unit,
    onOpenOfflineQuote: () -> Unit,
    onBack: () -> Unit,
) {
    val context = LocalContext.current
    val app = context.applicationContext as com.jerry.freealbum.FreeAlbumApp
    val repo = app.container.repository
    val strings = LocalStrings.current
    val terms = LocalTerms.current

    val vm: ProductGridViewModel = viewModel(
        key = "grid-$albumId",
        factory = ProductGridViewModel.factory(repo, albumId),
    )

    val album by vm.album.collectAsStateWithLifecycle()
    val products by vm.products.collectAsStateWithLifecycle()
    val categories by vm.categories.collectAsStateWithLifecycle()
    val query by vm.query.collectAsStateWithLifecycle()
    val category by vm.category.collectAsStateWithLifecycle()
    val columns by vm.columns.collectAsStateWithLifecycle()
    val selected by vm.selected.collectAsStateWithLifecycle()
    val rate by vm.rate.collectAsStateWithLifecycle()
    val tags by vm.tags.collectAsStateWithLifecycle()
    val filters by vm.filters.collectAsStateWithLifecycle()
    var filterOpen by remember { mutableStateOf(false) }
    var gallery by remember { mutableStateOf<ProductEntity?>(null) }
    var shareOptions by remember { mutableStateOf(false) }
    var shareBusy by remember { mutableStateOf(false) }
    var shareToast by remember { mutableStateOf<String?>(null) }
    val shareStore = remember(context) { ShareProfileStore(context) }
    val shareCustomers by remember(app) { app.container.database.quoteCustomerDao().observe(false, "") }
        .collectAsStateWithLifecycle(emptyList())
    val allProducts by remember(albumId) { repo.observeAllProducts(albumId) }
        .collectAsStateWithLifecycle(emptyList())
    val shareScope = rememberCoroutineScope()
    val importHistory by remember(app) {app.container.catalogue.imports}.collectAsStateWithLifecycle(emptyList())
    val isImported=importHistory.any {it.albumId==albumId && it.source != "sync"}

    // 图片索引：一次订阅整册，避免每个 cell 各自查库。
    // 用 produceState 而不是「remember { flow }.collectAsStateWithLifecycle()」：
    // 后者在 albumId 变化时旧 Flow 的收集器不会被取消，
    // 快速来回切画册会叠加多个数据库观察者。
    val imageIndex by remember(albumId) { repo.observeImageIndex(albumId) }
        .collectAsStateWithLifecycle(emptyMap())

    var bannerDismissed by remember(albumId) { mutableStateOf(false) }
    val gridState = rememberLazyGridState()
    // 搜完要能收起键盘。用户按「搜索」或点「清除筛选」后，
    // 若焦点还留在输入框上，键盘会一直占着半屏 ——
    // 而这时他要做的正是「看结果」，屏幕却被键盘吃掉一半。
    val focus = LocalFocusManager.current
    val kb = LocalSoftwareKeyboardController.current

    // 示例画册没有配对、也没有服务端，识图必然失败。
    // 与其让用户举机拍照、上传超时后收到一句「网络连接失败」，
    // 不如在这里就把入口换成说明 —— 承诺不了的事不要露出按钮。
    val matchEnabled = !vm.isSample() && repo.isPaired && !isImported

    LaunchedEffect(shareToast) {
        val message = shareToast ?: return@LaunchedEffect
        android.widget.Toast.makeText(context, message, android.widget.Toast.LENGTH_LONG).show()
        shareToast = null
    }

    gallery?.let { p ->
        val paths=p.imageIds.split(',').mapNotNull { it.toIntOrNull() }.mapNotNull { imageIndex[it] }
            .map {it.localPath.ifBlank {it.thumbPath}}.filter {it.isNotBlank() && java.io.File(it).isFile}
        com.jerry.freealbum.ui.common.FullScreenGallery(paths,p.name,onDismiss={gallery=null})
    }
    if (filterOpen) com.jerry.freealbum.ui.catalogue.CatalogueFilterSheet(
        albumId,tags,app.container.catalogue,filters,vm::setFilters,products.size,
        categories,category,vm::setCategory,onDismiss={filterOpen=false},showPrice=album?.showPrice != false,
    )
    if (shareOptions) {
        ShareOptionsDialog(
            initial = shareStore.load(),
            customers = shareCustomers,
            busy = shareBusy,
            onDismiss = { if (!shareBusy) shareOptions = false },
            onConfirm = { info ->
                shareStore.save(info)
                shareOptions = false
                shareBusy = true
                shareScope.launch {
                    try {
                        val productsForShare = allProducts.filter { it.id in selected }
                        if (productsForShare.size < 2) {
                            shareToast = "至少选择 2 个产品后再生成长图"
                            return@launch
                        }
                        val (branding, entries) = withContext(Dispatchers.IO) {
                            val db = app.container.database
                            val branding = ExportMediaRules.branding(albumId, db.catalogueDao().metadataSnapshot(albumId))
                            val entries = productsForShare.map { product ->
                                val paths = product.imageIds.split(',')
                                    .mapNotNull { it.trim().toIntOrNull() }
                                    .mapNotNull { imageIndex[it] }
                                    .flatMap { listOf(it.localPath, it.thumbPath) }
                                    .filter { it.isNotBlank() && File(it).isFile }
                                    .distinct()
                                val display = PricePolicy.resolveWithRate(
                                    priceCents = product.priceCents,
                                    priceVisible = product.priceVisible,
                                    albumShowPrice = album?.showPrice ?: true,
                                    allZero = album?.allZero ?: false,
                                    baseCurrency = album?.baseCurrency ?: "CNY",
                                    quote = rate,
                                )
                                ShareCard.Payload(
                                    product = product,
                                    album = album,
                                    priceDisplay = display,
                                    priceText = com.jerry.freealbum.domain.CatalogueRules.formatPrice(product, album, rate),
                                    heroImagePath = paths.firstOrNull(),
                                    imagePaths = paths,
                                    logoPath = branding.logoPath,
                                    customerLogoPath = branding.customerLogoPath,
                                    publicInfo = info,
                                )
                            }
                            branding to entries
                        }
                        val file = ShareCard.renderMulti(
                            context,
                            ShareCard.MultiPayload(album, entries, branding.logoPath, branding.customerLogoPath, info),
                            strings,
                            terms,
                        )
                        if (file != null) {
                            runCatching { ShareCard.share(context, file, "${album?.name.orEmpty()} · ${entries.size} 个产品") }
                                .onFailure { shareToast = "没有可用的分享应用" }
                        } else shareToast = "生成分享图失败，请检查存储空间"
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        com.jerry.freealbum.core.Logs.e("生成多产品分享图失败", e)
                        shareToast = "生成分享图失败"
                    } finally {
                        shareBusy = false
                    }
                }
            },
        )
    }

    BoxWithConstraints(
        Modifier
            .fillMaxSize()
            // 玻璃卡面要靠这层柔光背景才有层次（见 Glass.kt）。
            .glassBackdrop(isDarkNow())
            .windowInsetsPadding(WindowInsets.safeDrawing)
    ) {
        val fontScale = androidx.compose.ui.platform.LocalDensity.current.fontScale
        val displayColumns = minOf(columns, (maxWidth.value / (108f * fontScale.coerceAtLeast(1f))).toInt().coerceAtLeast(1))
        Column(Modifier.fillMaxSize()) {
        Column(Modifier.weight(1f)) {

            // ---------- 顶栏 ----------
            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(start = 4.dp, end = 12.dp, top = 6.dp, bottom = 2.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onBack) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, strings["action.back"], tint = MaterialTheme.colorScheme.onSurface)
                }
                Column(Modifier.weight(1f)) {
                    Text(
                        text = album?.name ?: strings["grid.title"],
                        style = MaterialTheme.typography.titleLarge,
                        color = MaterialTheme.colorScheme.onSurface,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        text = strings.format("grid.count", products.size) + if (category != null) " · $category" else "",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                // 列数切换：给「想多看几个」的用户一个显式入口，
                // 双指缩放仍可用但不可发现，两种方式并存
                IconButton(onClick = { vm.cycleColumns() }) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(
                            Icons.Filled.GridView, strings["grid.columns"],
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.size(18.dp),
                        )
                        Text(
                            "$displayColumns",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.padding(start = 2.dp),
                        )
                    }
                }
            }

                LazyVerticalGrid(
                    columns = GridCells.Fixed(displayColumns),
                    state = gridState,
                    contentPadding = PaddingValues(
                        start = 14.dp, end = 14.dp,
                        top = 6.dp,
                        bottom = 14.dp,
                    ),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                    // 双指缩放手势：捏合切换 2/3/4 列（文档 §6.2）
                    //
                    // 这里**绝不能**直接用 detectTransformGestures。
                    // 它内部会 awaitFirstDown 并消费所有指针事件，单指上下拖
                    // 也会被它吃掉 —— 结果是整个 253 项网格拖不动，
                    // 用户只能看着一屏内容，误以为 APP 卡死。
                    // 正确做法：只有 ≥2 指时才拦事件并消费；
                    // 单指一律不消费，交还给 LazyVerticalGrid 正常滚动。
                    modifier = Modifier.fillMaxWidth().weight(1f).pointerInput(columns) {
                        awaitEachGesture {
                            // down 也在 Initial 阶段等，与下面的循环保持同一 pass，
                            // 否则 down 被 Main 阶段先消费掉、后续事件我们只能看到
                            // 已被处理过的版本，缩放量会失真。
                            awaitFirstDown(
                                requireUnconsumed = false,
                                pass = PointerEventPass.Initial,
                            )
                            var zoomTotal = 1f
                            var sawMultiTouch = false
                            // 循环到所有手指抬起为止
                            while (true) {
                                // 用 Initial 阶段而不是默认的 Main：
                                // Main 阶段是从子节点往父节点冒泡，而
                                // LazyVerticalGrid 的滚动处理器在子节点，
                                // 双指的位移会先被它消费掉，我们就拿不到干净
                                // 的缩放量。Initial 是从父往子，能先看到原始事件。
                                val event = awaitPointerEvent(PointerEventPass.Initial)
                                val pressed = event.changes.count { it.pressed }
                                if (pressed == 0) break
                                if (pressed >= 2) {
                                    sawMultiTouch = true
                                    val z = event.calculateZoom()
                                    if (z != 1f) {
                                        zoomTotal *= z
                                        // 双指阶段必须消费：否则缩放的同时
                                        // 网格会跟着一起滚，屏幕上下乱窜。
                                        event.changes.forEach { it.consume() }
                                    }
                                }
                                // 单指阶段什么都不做、也不消费 ——
                                // 这正是滚动能恢复的关键。
                            }
                            // 一次捏合只切换一档。若逐帧切换，
                            // 3 列会被一次连续捏合直接打到 2 列。
                            if (sawMultiTouch) {
                                if (zoomTotal > 1.25f) vm.setColumns(columns - 1)
                                else if (zoomTotal < 0.8f) vm.setColumns(columns + 1)
                            }
                        }
                    },
                ) {
                    item(key = "filters", span = { GridItemSpan(maxLineSpan) }) { Column(Modifier.fillMaxWidth()) {
            // Named actions scroll independently instead of squeezing the album title.
            if(album!=null) androidx.compose.foundation.lazy.LazyRow(
                contentPadding=PaddingValues(horizontal=16.dp),
                horizontalArrangement=Arrangement.spacedBy(12.dp),
            ) {
                item {TextButton(onClick=onOpenOfflineQuote,modifier=Modifier.heightIn(min=48.dp)) {
                    Text(strings["quote.entry"])
                }}
                if(!vm.isSample() && !isImported) item {
                    TextButton(onClick=onOpenSelection,modifier=Modifier.heightIn(min=48.dp)) {Text(strings["sel.open"])}
                }
                item {TextButton(onClick={onOpenRate(albumId)},modifier=Modifier.heightIn(min=48.dp)) {
                    Icon(Icons.Filled.CurrencyExchange,null,modifier=Modifier.size(18.dp),
                        tint=if(rate!=null) BrandRed else MaterialTheme.colorScheme.onSurfaceVariant)
                    Spacer(Modifier.width(6.dp))
                    Text(strings["rate.title"])
                }}
            }

            // ---------- 搜索 ----------
            OutlinedTextField(
                value = query,
                onValueChange = { vm.setQuery(it) },
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp),
                singleLine = true,
                placeholder = {
                    Text(strings["grid.search_hint"], style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                },
                leadingIcon = {
                    Icon(
                        Icons.Filled.Search, null,
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.size(18.dp),
                    )
                },
                trailingIcon = {
                    if (query.isNotEmpty()) {
                        IconButton(onClick = { vm.setQuery("") }) {
                            Icon(
                                Icons.Filled.Close, strings["grid.clear_search"],
                                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.size(18.dp),
                            )
                        }
                    }
                },
                shape = RoundedCornerShape(20.dp),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = {
                    focus.clearFocus()
                    kb?.hide()
                }),
                colors = OutlinedTextFieldDefaults.colors(
                    focusedContainerColor = MaterialTheme.colorScheme.surface.copy(alpha = 0.88f),
                    unfocusedContainerColor = MaterialTheme.colorScheme.surface.copy(alpha = 0.72f),
                    focusedBorderColor = MaterialTheme.colorScheme.primary.copy(alpha = 0.42f),
                    unfocusedBorderColor = MaterialTheme.colorScheme.outline.copy(alpha = 0.2f),
                ),
            )

            // ---------- 品类 chips ----------
            androidx.compose.foundation.lazy.LazyRow(contentPadding=PaddingValues(horizontal=16.dp),
                horizontalArrangement=Arrangement.spacedBy(12.dp)) {
                item {TextButton(onClick={filterOpen=true},modifier=Modifier.heightIn(min=48.dp)) {
                    Text(strings.format("grid.filter_count",products.size))
                }}
                item {TextButton(onClick={onOpenCompare(selected.toList())},modifier=Modifier.heightIn(min=48.dp)) {
                    Text(strings["compare.entry"])
                }}
            }
            androidx.compose.foundation.lazy.LazyRow(contentPadding=PaddingValues(horizontal=16.dp),horizontalArrangement=Arrangement.spacedBy(6.dp)) {
                items(filters.tags.size) {i->val f=filters.tags[i]
                    androidx.compose.material3.InputChip(selected=true,onClick={vm.setFilters(filters.copy(tags=filters.tags-f))},label={Text("${tags.firstOrNull {it.id==f.tagId}?.name ?: f.tagId} ${f.valueNum ?: f.min ?: ""}${f.max?.let {"–$it"} ?: ""} ×")})
                }
                if(filters.price!=null) item {androidx.compose.material3.InputChip(selected=true,onClick={vm.setFilters(filters.copy(price=null))},label={Text("价格 ×")})}
                if(filters.imagesOnly) item {androidx.compose.material3.InputChip(selected=true,onClick={vm.setFilters(filters.copy(imagesOnly=false))},label={Text("仅有图 ×")})}
                if(filters.tags.isNotEmpty() || filters.price!=null || filters.imagesOnly || query.isNotBlank()) item {
                    androidx.compose.material3.TextButton(onClick={vm.setFilters(com.jerry.freealbum.data.catalogue.CatalogueFilters());vm.setQuery("");vm.setCategory(null)}) {Text("清除全部")}
                }
            }
            if (categories.isNotEmpty()) {
                androidx.compose.foundation.lazy.LazyRow(
                    contentPadding = PaddingValues(horizontal = 16.dp, vertical = 10.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    item {
                        CategoryChip(
                            label = strings["action.all"],
                            selected = category == null,
                            onClick = {
                                vm.setCategory(null)
                                // 点品类意味着「我要看筛选结果了」，
                                // 此时还留着键盘只会挡住列表
                                focus.clearFocus()
                                kb?.hide()
                            },
                        )
                    }
                    items(categories.size) { i ->
                        val c = categories[i]
                        CategoryChip(
                            label = c,
                            selected = category == c,
                            onClick = {
                                vm.setCategory(if (category == c) null else c)
                                focus.clearFocus()
                                kb?.hide()
                            },
                        )
                    }
                }
            } else {
                Spacer(Modifier.height(6.dp))
            }

            // ---------- 全零价格横幅（文档 §8.4）----------
            if (album?.allZero == true && !bannerDismissed) {
                AllZeroBanner(
                    onDismiss = { bannerDismissed = true },
                    modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp),
                )
            }


                    } }
                    if (products.isEmpty()) { item(span = { GridItemSpan(maxLineSpan) }) {
                val empty = query.isNotBlank() || category != null || filters!=com.jerry.freealbum.data.catalogue.CatalogueFilters()
                MessageState(
                    title = if (empty) strings["grid.empty_filtered"] else strings["grid.empty_album"],
                    detail = if (empty) strings["grid.empty_filtered_hint"] else strings["grid.empty_album_hint"],
                    primaryLabel = if (empty) strings["grid.clear_filters"] else strings["action.back"],
                    onPrimary = {
                        if (empty) {
                            vm.setQuery("")
                            vm.setCategory(null)
                            vm.setFilters(com.jerry.freealbum.data.catalogue.CatalogueFilters())
                            // 清完筛选要立刻能看到全部产品，
                            // 而不是还对着键盘和半屏空白
                            focus.clearFocus()
                            kb?.hide()
                        } else {
                            onBack()
                        }
                    },
                    modifier = Modifier.fillMaxWidth().heightIn(max = 360.dp),
                )
                    } }

                    items(products, key = { it.id }) { p ->
                        ProductCell(
                            product = p,
                            image = firstImage(p, imageIndex),
                            album = album,
                            rate = rate,
                            selected = p.id in selected,
                            onClick = { onOpenProduct(p.id) },
                            onLongClick = { if(!vm.toggleCompare(p.id)) android.widget.Toast.makeText(context,strings["compare.limit"],android.widget.Toast.LENGTH_SHORT).show() },
                            onImageClick = { gallery = p },
                        )
                    }
                }
        }

        // Measured action area: camera, comparison and global Home occupy separate rows.
        Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        // ---------- 识图入口 ----------
        // 未配对（含示例画册）时不展示：服务端不存在，拍照只会白等一场。
        if (matchEnabled) {
            ExtendedFloatingActionButton(
                onClick = onOpenMatch,
                modifier = Modifier
                    .align(Alignment.End)
                    .padding(end = 18.dp),
                containerColor = BrandRed,
                contentColor = Color.White,
                icon = { Icon(Icons.Filled.CameraAlt, null, Modifier.size(20.dp)) },
                text = { Text(strings["grid.match"]) },
            )
        } else if (vm.isSample()) {
            // 示例册给一句说明，避免用户以为功能缺失
            Surface(
                modifier = Modifier
                    .align(Alignment.End)
                    .padding(horizontal = 18.dp),
                color = MaterialTheme.colorScheme.surfaceVariant,
                shape = RoundedCornerShape(10.dp),
            ) {
                Text(
                    strings["grid.match_locked"],
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                )
            }
        }

        // ---------- 对比条 ----------
        if (selected.isNotEmpty()) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .glassSurface(
                        shape = RoundedCornerShape(
                            topStart = GlassRadius.bar,
                            topEnd = GlassRadius.bar,
                        ),
                        elevation = 16.dp,
                    ),
            ) {
                Column(
                    Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 18.dp, vertical = 12.dp),
                ) {
                    Text(
                        strings.format("grid.selected", selected.size),
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurface,
                    )
                    com.jerry.freealbum.ui.common.WrappingRow {
                    Text(
                        strings["action.clear"],
                        style = MaterialTheme.typography.labelLarge,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier
                            .widthIn(min = 96.dp).weight(1f)
                            .heightIn(min = 48.dp)
                            .clip(RoundedCornerShape(8.dp))
                            .clickable { vm.clearCompare() }
                            .padding(horizontal = 10.dp, vertical = 6.dp),
                    )
                    Box(
                        Modifier
                            .widthIn(min = 96.dp).weight(1f)
                            .heightIn(min = 48.dp)
                            .clip(RoundedCornerShape(10.dp))
                            .background(BrandRed)
                            .clickable(enabled = selected.size >= 2) {
                                onOpenCompare(selected.toList())
                            }
                            .padding(horizontal = 16.dp, vertical = 8.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(
                            strings["action.compare"],
                            style = MaterialTheme.typography.labelLarge,
                            color = if (selected.size >= 2) Color.White
                            else Color.White.copy(alpha = 0.5f),
                            fontWeight = FontWeight.SemiBold,
                        )
                    }
                    Box(
                        Modifier
                            .widthIn(min = 96.dp).weight(1f)
                            .heightIn(min = 48.dp)
                            .clip(RoundedCornerShape(10.dp))
                            .background(if (selected.size >= 2 && !shareBusy) BrandRed else MaterialTheme.colorScheme.surfaceVariant)
                            .clickable(enabled = selected.size >= 2 && !shareBusy) { shareOptions = true }
                            .padding(horizontal = 12.dp, vertical = 8.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                            Icon(Icons.Filled.Share, null, Modifier.size(17.dp), tint = if (selected.size >= 2 && !shareBusy) Color.White else MaterialTheme.colorScheme.onSurfaceVariant)
                            Text("分享长图", color = if (selected.size >= 2 && !shareBusy) Color.White else MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.labelLarge)
                        }
                    }
                    }
                }
            }
        }
        }
        }
    }
}

@Composable
private fun CategoryChip(label: String, selected: Boolean, onClick: () -> Unit) {
    val bg = if (selected) BrandRed else MaterialTheme.colorScheme.surface
    val fg = if (selected) Color.White else MaterialTheme.colorScheme.onSurfaceVariant
    Box(
        Modifier
            .clip(RoundedCornerShape(22.dp))
            .background(bg.copy(alpha = if (selected) 0.94f else 0.62f))
            .border(
                1.dp,
                if (selected) Color.Transparent else MaterialTheme.colorScheme.outlineVariant,
                RoundedCornerShape(22.dp),
            )
            .clickable { onClick() }
            .padding(horizontal = 14.dp, vertical = 7.dp),
    ) {
        Text(label, style = MaterialTheme.typography.labelMedium, color = fg)
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun ProductCell(
    product: ProductEntity,
    image: ImageEntity?,
    album: com.jerry.freealbum.data.db.AlbumEntity?,
    rate: com.jerry.freealbum.core.RateQuote?,
    selected: Boolean,
    onClick: () -> Unit,
    onLongClick: () -> Unit,
    onImageClick: () -> Unit,
) {
    val display = PricePolicy.resolveWithRate(
        priceCents = product.priceCents,
        priceVisible = product.priceVisible,
        albumShowPrice = album?.showPrice ?: true,
        allZero = album?.allZero ?: false,
        baseCurrency = album?.baseCurrency ?: "CNY",
        quote = rate,
    )

    Column(
        Modifier
            .clip(RoundedCornerShape(18.dp))
            .background(MaterialTheme.colorScheme.surface.copy(alpha = 0.82f))
            .border(
                width = 0.75.dp,
                color = if (selected) BrandRed else MaterialTheme.colorScheme.outline.copy(alpha = 0.2f),
                shape = RoundedCornerShape(18.dp)
            )
            .combinedClickable(
                onClick = onClick,
                onLongClick = onLongClick,
            )
            .padding(8.dp),
    ) {
        Box(
            Modifier
                .fillMaxWidth()
                .aspectRatio(1f)
                .clickable(onClick=onImageClick)
                .clip(RoundedCornerShape(13.dp))
                .background(MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.84f)),
        ) {
            ProductThumb(
                product = product,
                imagePath = thumbPath(image),
                // 传 checksum：电脑端换图后文件同名覆盖，
                // 不带版本号的话缓存会一直吐旧图。
                cacheKey = image?.checksum,
            )
            if (selected) {
                Box(
                    Modifier
                        .align(Alignment.TopEnd)
                        .padding(5.dp)
                        .size(20.dp)
                        .clip(CircleShape)
                        .background(BrandRed),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(
                        Icons.Filled.Check, null,
                        tint = Color.White,
                        modifier = Modifier.size(13.dp),
                    )
                }
            }
        }

        Spacer(Modifier.height(7.dp))
        Text(
            text = product.sku.ifBlank { product.name },
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurface,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        Spacer(Modifier.height(3.dp))
        if (album?.showPrice != false) Text(com.jerry.freealbum.domain.CatalogueRules.formatPrice(product,album,rate),style=MaterialTheme.typography.labelMedium,color=MaterialTheme.colorScheme.primary)
        if(product.variantCount>1) Text("${product.variantCount} 个型号",style=MaterialTheme.typography.labelSmall)
        if(product.dirty==1) Text("● 未回传",color=BrandRed,style=MaterialTheme.typography.labelSmall)
    }
}

/** 取产品的第一张图对应的本地记录。 */
private fun firstImage(
    product: ProductEntity,
    index: Map<Int, ImageEntity>,
): ImageEntity? {
    if (product.imageIds.isBlank()) return null
    for (token in product.imageIds.split(',')) {
        val id = token.trim().toIntOrNull() ?: continue
        index[id]?.let { return it }
    }
    return null
}

private fun thumbPath(image: ImageEntity?): String? {
    if (image == null) return null
    return image.thumbPath.ifEmpty { image.localPath }.ifEmpty { null }
}
