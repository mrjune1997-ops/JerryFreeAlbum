package com.jerry.freealbum.ui.detail

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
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
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.CameraAlt
import androidx.compose.material.icons.filled.Share
import androidx.compose.material.icons.filled.ReceiptLong
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import coil.compose.AsyncImage
import com.jerry.freealbum.core.PriceDisplay
import com.jerry.freealbum.core.PricePolicy
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.core.LocalTerms
import com.jerry.freealbum.domain.SpecParser
import com.jerry.freealbum.ui.common.MessageState
import com.jerry.freealbum.ui.common.PriceTag
import com.jerry.freealbum.ui.common.ProductThumb
import com.jerry.freealbum.ui.share.ShareCard
import com.jerry.freealbum.ui.share.ShareProfileStore
import com.jerry.freealbum.ui.share.SharePublicInfo
import com.jerry.freealbum.ui.share.ShareOptionsDialog
import com.jerry.freealbum.data.quote.QuoteCustomerEntity
import com.jerry.freealbum.ui.theme.BrandRed
import com.jerry.freealbum.ui.theme.glassBackdrop
import com.jerry.freealbum.ui.theme.isDarkNow
import com.jerry.freealbum.ui.theme.glassSurface
import kotlinx.coroutines.launch
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.CancellationException
import java.io.File

/**
 * 产品详情（文档 §6.2）。
 *
 * 结构固定为：图片轮播 → 型号/名称/品类 → 参数表 → 价格 → 底部固定操作栏。
 * 底部栏常驻不随滚动消失：客户问价时销售不需要先找按钮。
 */
@Composable
fun ProductDetailScreen(
    productId: Int,
    onBack: () -> Unit,
    onOpenMatch: (Int) -> Unit,
    onOpenOfflineQuote: (Int, Int, Int?) -> Unit,
) {
    val context = LocalContext.current
    val app = context.applicationContext as com.jerry.freealbum.FreeAlbumApp
    val repo = app.container.repository
    val strings = LocalStrings.current
    val terms = LocalTerms.current

    val vm: ProductDetailViewModel = viewModel(
        key = "detail-$productId",
        factory = ProductDetailViewModel.factory(repo, productId),
    )
    val state by vm.state.collectAsStateWithLifecycle()
    val canEdit by app.container.catalogue.editing.collectAsStateWithLifecycle()
    var editorOpen by remember { mutableStateOf(false) }
    val importHistory by remember(app) { app.container.catalogue.imports }.collectAsStateWithLifecycle(emptyList())
    val importInfo=importHistory.firstOrNull { it.albumId==state.product?.albumId }
    val scope = rememberCoroutineScope()
    val shareStore = remember(context) { ShareProfileStore(context) }
    val customers by remember(app) { app.container.database.quoteCustomerDao().observe(false, "") }
        .collectAsStateWithLifecycle(emptyList())
    var shareOptions by remember { mutableStateOf(false) }

    val product = state.product
    val album = state.album

    // 价格口径：有型号的产品**整体**按型号价报价，产品级价格不参与。
    // 这与桌面端一致（pricing.py: 有 variant 时 product 价被忽略）——
    // 若这里仍用 product.priceCents，客户看到的价格会和电脑上不同。
    val selectedVariant = state.selectedVariant
    val shownImages=remember(state.images,selectedVariant,product) {
        val ids=selectedVariant?.takeIf {product?.pricingMode=="per_variant"}?.imageIds.orEmpty().split(',').mapNotNull {it.toIntOrNull()}
        val specific=ids.mapNotNull {id->state.images.firstOrNull {it.id==id}}
        specific.ifEmpty {state.images}
    }
    val display: PriceDisplay = remember(product, album, state.quote, selectedVariant) {
        if (product == null) PriceDisplay.Inquiry
        else PricePolicy.resolveWithRate(
            priceCents = if(product.pricingMode=="lump_sum" || selectedVariant == null) product.priceCents else selectedVariant.priceCents,
            priceVisible = product.priceVisible && (selectedVariant?.priceVisible ?: true),
            albumShowPrice = album?.showPrice ?: true,
            allZero = album?.allZero ?: false,
            baseCurrency = album?.baseCurrency ?: "CNY",
            quote = state.quote,
        )
    }

    var shareBusy by remember { mutableStateOf(false) }
    var toast by remember { mutableStateOf<String?>(null) }
    // 加图面板开关。放在这里而不是 ImagePager 内部：
    // ImagePager 是顶层私有函数，管不了 "要不要弹 sheet" 这种页面级状态。
    var uploadOpen by remember { mutableStateOf(false) }

    // 用系统 Toast 而不是自绘 Snackbar：详情页没有 Scaffold，
    // 自绘需要额外占位、还要处理与底部操作栏的遮挡。
    // 这类一次性提示用 Toast 最省事，也不会挡住任何内容。
    LaunchedEffect(toast) {
        val msg = toast ?: return@LaunchedEffect
        android.widget.Toast.makeText(context, msg, android.widget.Toast.LENGTH_LONG).show()
        toast = null
    }

    Box(
        Modifier
            .fillMaxSize()
            .glassBackdrop(isDarkNow())
            .windowInsetsPadding(WindowInsets.safeDrawing)
    ) {
        if (product == null) {
            if (state.loading) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    Text(
                        strings["action.loading"],
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            } else {
                // 这里原来是「一行灰字 + return@Box」，而浮在图片上的那个
                // 返回键写在 return 之后 —— 提前返回后它根本不会被组合。
                // 结果：产品被电脑端删掉后，用户看到的是一句
                // 「这个产品已不在画册中」，屏幕上没有任何可点的东西，
                // 只能靠系统返回手势脱身。典型的死胡同（文档 §12）。
                MessageState(
                    title = strings["detail.deleted"],
                    detail = strings["detail.deleted_hint"],
                    primaryLabel = strings["compare.back_to_list"],
                    onPrimary = onBack,
                    modifier = Modifier.fillMaxSize(),
                )
            }
            return@Box
        }

        Column(Modifier.fillMaxSize()) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = onBack) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, strings["action.back"])
                }
                Text(product.sku.ifBlank { product.name }, Modifier.weight(1f),
                    style = MaterialTheme.typography.titleMedium)
                if (canEdit && importInfo?.schemaVersion == 2 && album?.showPrice != false) {
                    IconButton(onClick = { editorOpen = true }) { Icon(Icons.Filled.Edit, "编辑价格") }
                }
            }

            Column(
                Modifier
                    .weight(1f)
                    .verticalScroll(rememberScrollState()),
            ) {
                // ---------- 图片轮播 ----------
                ImagePager(
                    images = shownImages.map { it.localPath },
                    thumbs = shownImages.map { it.thumbPath },
                    // 每张图的 sha1，作为 Coil 缓存键的一部分。
                    // ImagePager 是顶层函数，拿不到外层的 state，
                    // 所以必须在这里摊平传进去。
                    checksums = shownImages.map { it.checksum },
                    productName = product.name,
                    product = product,
                    strings = strings,
                    // 示例册没有服务端，传上去也没人接。
                    onAddImage = null,
                )

                // ---------- 基本信息 ----------
                Column(Modifier.padding(horizontal = 20.dp, vertical = 16.dp)) {
                    Text(
                        text = product.sku.ifBlank { "—" },
                        style = MaterialTheme.typography.headlineSmall,
                        color = MaterialTheme.colorScheme.onBackground,
                    )
                    Spacer(Modifier.height(4.dp))
                    Text(
                        text = product.name,
                        style = MaterialTheme.typography.bodyLarge,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    if (product.category.isNotBlank()) {
                        Spacer(Modifier.height(10.dp))
                        Box(
                            Modifier
                                .clip(RoundedCornerShape(6.dp))
                                .background(MaterialTheme.colorScheme.surfaceVariant)
                                .padding(horizontal = 8.dp, vertical = 3.dp),
                        ) {
                            Text(
                                product.category,
                                style = MaterialTheme.typography.labelSmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }

                    // ---------- 型号选择 ----------
                    // 只在真有型号时出现。桌面端把型号做成一排可点的卡片；
                    // 手机端用横向 chips：型号可能十几个，竖排会把
                    // 「价格」整个挤出首屏，而价格才是客户最先要的。
                    if (product.pricingMode=="per_variant" && state.variants.size > 1) {
                        Spacer(Modifier.height(14.dp))
                        Text(
                            strings["detail.variants"],
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        Spacer(Modifier.height(7.dp))
                        LazyRow(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            items(items = state.variants, key = { it.id }) { v ->
                                VariantChip(
                                    label = v.code,
                                    sub = v.name,
                                    priceText = if (album?.showPrice == false) null else
                                        com.jerry.freealbum.domain.CatalogueRules.formatVariantPrice(v, album, state.quote, product.priceVisible),
                                    selected = v.id == selectedVariant?.id,
                                    onClick = { vm.selectVariant(v.id) },
                                )
                            }
                        }
                    }
                }

                // ---------- 参数表 ----------
                // 型号的 spec 三态必须原样区分（见 SyncEngine 的说明）：
                //  · null  → 跟随产品级参数
                //  · "{}"  → 该型号明确没有单独参数，显示产品级
                //  · 有内容 → 用型号自己的参数表
                // 用 isNullOrBlank 会把「明确空表」也当成跟随，
                // 结果是一样的（都回落产品级），所以这里判断可以简化；
                // 但**不能**反过来把型号参数与产品参数合并 ——
                // 合并会出现「电压是产品级的、功率是型号级的」这种
                // 桌面端不存在的组合，销售照着念就会报错数。
                val specVariant=state.selectedVariant.takeIf {product.pricingMode=="per_variant"}
                val specSource = specVariant?.specJson ?: com.jerry.freealbum.domain.ProductParameters.specJson(state.parameters)
                val rows = remember(specSource) {
                    SpecParser.parse(specSource)
                }
                if (rows.isNotEmpty()) {
                    HorizontalDivider(
                        Modifier.padding(horizontal = 20.dp),
                        color = MaterialTheme.colorScheme.outlineVariant,
                    )
                    Column(Modifier.padding(horizontal = 20.dp, vertical = 6.dp)) {
                        Text(
                            strings["detail.specs"],
                            style = MaterialTheme.typography.titleMedium,
                            color = MaterialTheme.colorScheme.onBackground,
                            modifier = Modifier.padding(vertical = 10.dp),
                        )
                        rows.forEach { r ->
                            // 双列：标签左、数值右（文档 §6.2）
                            Row(
                                Modifier
                                    .fillMaxWidth()
                                    .padding(vertical = 7.dp),
                                verticalAlignment = Alignment.Top,
                            ) {
                                Text(
                                    // 字段名走术语表翻译；客户自定义的键
                                    // 不在表里就原样显示，避免误译。
                                    terms.translate(r.label),
                                    style = MaterialTheme.typography.bodyMedium,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    modifier = Modifier.weight(0.4f).padding(end = 12.dp),
                                )
                                Text(
                                    r.value,
                                    style = MaterialTheme.typography.bodyMedium,
                                    color = if(specVariant!=null && (specVariant.specJson==null ||
                                        (specVariant.paramMode=="overlay" && !com.jerry.freealbum.domain.SpecParser.parse(specVariant.overridesJson).any {it.label==r.label}))) Color(0xFF888888) else MaterialTheme.colorScheme.onBackground,
                                    textAlign = TextAlign.End,
                                    modifier = Modifier.weight(0.6f),
                                )
                            }
                        }
                    }
                }

                // ---------- 价格区 ----------
                if (album?.showPrice != false) {
                HorizontalDivider(
                    Modifier.padding(horizontal = 20.dp),
                    color = MaterialTheme.colorScheme.outlineVariant,
                )
                Column(Modifier.padding(horizontal = 20.dp, vertical = 18.dp)) {
                    Text(
                        strings["detail.price"],
                        style = MaterialTheme.typography.titleMedium,
                        color = MaterialTheme.colorScheme.onBackground,
                    )
                    Spacer(Modifier.height(10.dp))
                    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(if (product.pricingMode == "per_variant" && selectedVariant != null)
                            com.jerry.freealbum.domain.CatalogueRules.formatVariantPrice(selectedVariant, album, state.quote, product.priceVisible)
                            else com.jerry.freealbum.domain.CatalogueRules.formatPrice(product,album,state.quote),
                            style=MaterialTheme.typography.titleLarge,color=MaterialTheme.colorScheme.primary)
                        Text(
                            strings["detail.price_snapshot"],
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    if(product.pricingMode=="per_variant" && selectedVariant!=null) {
                        Text(selectedVariant.code, style=MaterialTheme.typography.bodyMedium)
                        if(selectedVariant.paramMode=="overlay" || selectedVariant.specJson==null) Text("未填项沿用产品参数",color=Color(0xFF888888),style=MaterialTheme.typography.bodySmall)
                    }
                    if(product.lumpNote.isNotBlank() && product.pricingMode=="lump_sum") Text(product.lumpNote)
                    if(product.dirty==1) Text("● 价格改动未回传",color=MaterialTheme.colorScheme.primary)
                    if(canEdit && importInfo?.schemaVersion==2) {
                        androidx.compose.material3.TextButton(onClick={editorOpen=true}) {Text("编辑价格与报价模式")}
                    }
                    if (album?.allZero == true) {
                        Spacer(Modifier.height(8.dp))
                        Text(
                            strings["detail.price_missing"],
                            style = MaterialTheme.typography.labelSmall,
                            color = com.jerry.freealbum.ui.theme.StateOrange,
                        )
                    }
                }
                }

                Spacer(Modifier.height(24.dp))

            // Actions stay in the scroll flow on short screens and large fonts.
            Surface(
                color = MaterialTheme.colorScheme.surface.copy(alpha = 0.92f),
                shadowElevation = 14.dp,
                tonalElevation = 4.dp,
            ) {
                Row(
                    Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 10.dp),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    if(importInfo == null || importInfo.source == "sync") ActionButton(
                        icon = Icons.Filled.CameraAlt,
                        label = strings["detail.match"],
                        modifier = Modifier.weight(1f),
                        onClick = { onOpenMatch(product.albumId) },
                    )
                    ActionButton(
                        icon = Icons.Filled.ReceiptLong,
                        label = strings["quote.add"],
                        modifier = Modifier.weight(1f),
                        primary = true,
                        onClick = { onOpenOfflineQuote(product.albumId, product.id, selectedVariant?.id) },
                    )
                    ActionButton(
                        icon = Icons.Filled.Share,
                        label = if (shareBusy) strings["action.generating"] else strings["detail.share"],
                        modifier = Modifier.weight(1f),
                        primary = true,
                        enabled = !shareBusy,
                        onClick = {
                            shareOptions = true
                        },
                    )
                }
            }
            }
        }

        // 分享资料先由用户选择，本次选择只影响这张图；基础资料与默认开关
        // 仍保存在「设置 → 分享资料」中。
        if (shareOptions) {
            ShareOptionsDialog(
                initial = shareStore.load(),
                customers = customers,
                busy = shareBusy,
                onDismiss = { if (!shareBusy) shareOptions = false },
                onConfirm = { info ->
                    shareStore.save(info)
                    shareOptions = false
                    shareBusy = true
                    scope.launch {
                        try {
                                    val (branding, imagePaths) = withContext(Dispatchers.IO) {
                                        val db = app.container.database
                                        com.jerry.freealbum.domain.ExportMediaRules.branding(product.albumId,
                                            db.catalogueDao().metadataSnapshot(product.albumId)) to
                                            com.jerry.freealbum.domain.ExportMediaRules.imagePaths(product.albumId, product, null,
                                                db.imageDao().byAlbum(product.albumId))
                                    }
                                    val file = ShareCard.render(
                                        context,
                                        ShareCard.Payload(
                                            product = product,
                                            album = album,
                                            priceDisplay = display,
                                            priceText = if (product.pricingMode == "per_variant" && selectedVariant != null)
                                                com.jerry.freealbum.domain.CatalogueRules.formatVariantPrice(selectedVariant,album,state.quote,product.priceVisible)
                                                else com.jerry.freealbum.domain.CatalogueRules.formatPrice(product,album,state.quote),
                                            logoPath = branding.logoPath,
                                            customerLogoPath = branding.customerLogoPath,
                                            imagePaths = imagePaths,
                                            heroImagePath = state.images.firstOrNull()
                                                ?.let { it.localPath.ifEmpty { it.thumbPath } }
                                                ?.takeIf { File(it).isFile },
                                            publicInfo = info,
                                        ),
                                        // 卡片画成像素后就固化了，必须在绘制时
                                        // 传入当前语言，不能画完再说。
                                        strings = strings,
                                        terms = terms,
                                    )
                                    if (file != null) {
                                        // startActivity 在极少数机器上会抛
                                        // ActivityNotFoundException（没有任何
                                        // 能接收图片的应用，或被 ROM 精简掉了）。
                                        // 不接住的话整个页面直接崩。
                                        runCatching {
                                            ShareCard.share(
                                                context, file,
                                                product.sku.ifBlank { product.name },
                                            )
                                        }.onFailure {
                                            toast = strings["detail.no_share_app"]
                                        }
                                    } else {
                                        // 原来这里什么都不做：按钮从「生成中…」变回
                                        // 「分享」，用户以为没点着，会反复点。
                                        // 卡片生成失败基本只有一种原因 ——
                                        // 缓存目录写不进去（空间满/权限异常），
                                        // 所以要给一句能照着做的提示。
                                        toast = strings["detail.share_failed"]
                                    }
                                } catch (e: CancellationException) { throw e }
                                catch (e: Exception) {
                                    com.jerry.freealbum.core.Logs.e("生成分享卡片失败", e)
                                    toast = strings["detail.share_failed"]
                        } finally { shareBusy = false }
                    }
                },
            )
        }

        if(editorOpen && canEdit && album?.showPrice != false) com.jerry.freealbum.ui.catalogue.PriceEditor(product,state.variants,album?.baseCurrency ?: "CNY",app.container.catalogue,importInfo?.importId.orEmpty(),onDismiss={editorOpen=false})
        // ModalBottomSheet 需要一个全屏层级的宿主，塞进带 aspectRatio
        // 的图片容器里会被裁掉一半。
        if (uploadOpen) {
            ImageUploadSheet(
                albumId = product.albumId,
                productId = product.id,
                onDismiss = { uploadOpen = false },
                onQueued = {
                    uploadOpen = false
                    toast = strings["upload.queued"]
                },
                onMessage = { toast = it },
            )
        }
    }
}

/**
 * 图片轮播。
 *
 * 支持左右滑（HorizontalPager）与双击放大复位（文档 §6.2）。
 * 双指连续缩放在这里只做「双击复位」的简化版本 ——
 * 真正的自由缩放需要处理边界回弹与平移，性价比低于收益，
 * 而客户看图的实际需求是「能看清标签」，双击到 2x 已足够。
 */
@Composable
private fun ImagePager(
    images: List<String>, thumbs: List<String>, checksums: List<String>,
    productName: String, product: com.jerry.freealbum.data.db.ProductEntity,
    strings: com.jerry.freealbum.core.Strings, onAddImage: (() -> Unit)? = null,
) {
    val paths = images.mapIndexed { i,path -> path.ifBlank { thumbs.getOrElse(i) { "" } } }
        .filter { it.isNotBlank() && File(it).isFile }
    var opened by remember { mutableStateOf(false) }
    val pager = rememberPagerState(pageCount = { maxOf(paths.size,1) })
    if(opened) com.jerry.freealbum.ui.common.FullScreenGallery(paths,productName,pager.currentPage,onDismiss={opened=false})
    Box(Modifier.fillMaxWidth().aspectRatio(1f)) {
        if(paths.isEmpty()) ProductThumb(product=product,imagePath=null,modifier=Modifier.fillMaxSize())
        else HorizontalPager(state=pager,modifier=Modifier.fillMaxSize()) {i->
            AsyncImage(model=coil.request.ImageRequest.Builder(LocalContext.current).data(File(paths[i]))
                .memoryCacheKey(paths[i]+checksums.getOrElse(i) { "" }).size(1600).crossfade(200).build(),
                contentDescription=productName,contentScale=ContentScale.Fit,
                modifier=Modifier.fillMaxSize().pointerInput(paths,i) {detectTapGestures(onTap={opened=true})})
        }
        if(paths.size>1) Text("${pager.currentPage+1}/${paths.size}",color=Color.White,
            modifier=Modifier.align(Alignment.BottomCenter).padding(12.dp).background(Color.Black.copy(alpha=.5f)).padding(8.dp))
    }
}

@Composable
private fun ActionButton(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    modifier: Modifier = Modifier,
    primary: Boolean = false,
    enabled: Boolean = true,
    onClick: () -> Unit,
) {
    val bg = if (primary) BrandRed else MaterialTheme.colorScheme.surfaceVariant
    val fg = if (primary) Color.White else MaterialTheme.colorScheme.onSurface
    Column(
        modifier = modifier
            .clip(RoundedCornerShape(16.dp))
            .background(if (enabled) bg.copy(alpha = if (primary) 0.94f else 0.72f) else bg.copy(alpha = 0.4f))
            .border(0.75.dp, if (primary) Color.White.copy(alpha = 0.2f) else MaterialTheme.colorScheme.outline.copy(alpha = 0.2f), RoundedCornerShape(16.dp))
            .clickable(enabled = enabled,role=Role.Button) { onClick() }
            .heightIn(min = 72.dp)
            .padding(horizontal = 4.dp, vertical = 8.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Icon(icon, null, tint = fg, modifier = Modifier.size(18.dp))
        Text(label, style = MaterialTheme.typography.labelSmall, color = fg,
            fontWeight = FontWeight.Medium, textAlign = TextAlign.Center)
    }
}

/**
 * 型号 chip。
 *
 * 显示「代码 + 价格」，名称放第二行：
 * 客户嘴里说的是 "H4"，价格是他紧接着要问的，
 * 型号全名（"H4 CSP 6000K 前大灯"）反而没人念全。
 *
 * 未定价的型号显示「询价」而不是 0.00 —— 与 PricePolicy 同一口径，
 * 这里不调 PriceTag 是因为 chip 里塞一个带底色的圆角标签会让
 * 一排 chips 高低不齐，横向滑动时视觉跳动明显。
 */
@Composable
private fun VariantChip(
    label: String,
    sub: String,
    priceText: String?,
    selected: Boolean,
    onClick: () -> Unit,
) {
    val bg = if (selected) BrandRed else MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.7f)
    val fg = if (selected) Color.White else MaterialTheme.colorScheme.onSurface
    val subFg = if (selected) Color.White.copy(alpha = 0.78f)
    else MaterialTheme.colorScheme.onSurfaceVariant
    Column(
        Modifier
            .clip(RoundedCornerShape(12.dp))
            .background(bg)
            .border(
                0.75.dp,
                if (selected) Color.White.copy(alpha = 0.22f)
                else MaterialTheme.colorScheme.outline.copy(alpha = 0.18f),
                RoundedCornerShape(12.dp),
            )
            .clickable { onClick() }
            .padding(horizontal = 12.dp, vertical = 8.dp),
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.labelLarge,
            fontWeight = FontWeight.SemiBold,
            color = fg,
            maxLines = 1,
        )
        if (sub.isNotBlank()) {
            Text(
                text = sub,
                style = MaterialTheme.typography.labelSmall,
                color = subFg,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.widthIn(max = 140.dp),
            )
        }
        if (priceText != null) Text(
            text = priceText,
            style = MaterialTheme.typography.labelSmall,
            color = subFg,
            fontWeight = FontWeight.Medium,
        )
    }
}
