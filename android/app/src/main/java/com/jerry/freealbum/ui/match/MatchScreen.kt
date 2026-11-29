package com.jerry.freealbum.ui.match

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.PhotoCamera
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.core.PricePolicy
import com.jerry.freealbum.data.db.ImageEntity
import com.jerry.freealbum.data.db.ProductEntity
import com.jerry.freealbum.ui.common.PriceTag
import com.jerry.freealbum.ui.common.ProductThumb
import com.jerry.freealbum.ui.theme.BrandRed
import com.jerry.freealbum.ui.theme.glassBackdrop
import com.jerry.freealbum.ui.theme.isDarkNow
import com.jerry.freealbum.ui.theme.glassSurface
import com.jerry.freealbum.ui.theme.StateGrey
import java.io.File

/**
 * 拍照识图（文档 §6.3）。手机端存在的核心理由。
 *
 * 三个必须成立的规则：
 * 1. **三步内出结果**：点相机 → 拍 → 看到候选，不做多余确认页。
 * 2. **「不对，换一个」是必须功能**：识别率不可能 100%，
 *    点不对后展示候选并允许点选正确产品，回传纠错样本。
 * 3. **离线不能是死胡同**：没连电脑时直接进「按外观浏览」，
 *    而不是弹一句"请先连接电脑"把用户堵在门口。
 */
@Composable
fun MatchScreen(
    albumId: Int,
    onBack: () -> Unit,
    onOpenProduct: (Int) -> Unit,
    onBrowseAll: () -> Unit,
) {
    val context = LocalContext.current
    val app = context.applicationContext as com.jerry.freealbum.FreeAlbumApp
    val repo = app.container.repository
    val strings = LocalStrings.current

    val vm: MatchViewModel = viewModel(
        key = "match-$albumId",
        factory = MatchViewModel.factory(repo, albumId, context),
    )
    val state by vm.state.collectAsStateWithLifecycle()
    // 与画册页、详情页共用同一份手动汇率。
    val rate by vm.rate.collectAsStateWithLifecycle()

    val takePicture = rememberLauncherForActivityResult(
        ActivityResultContracts.TakePicture()
    ) { ok -> if (ok) vm.onPhotoTaken() }

    val permission = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) vm.newCaptureFile()?.let { takePicture.launch(it) }
        else vm.reportNoCamera()
    }

    fun shoot() {
        val granted = ContextCompat.checkSelfPermission(
            context, Manifest.permission.CAMERA
        ) == PackageManager.PERMISSION_GRANTED
        if (granted) vm.newCaptureFile()?.let { takePicture.launch(it) }
        else permission.launch(Manifest.permission.CAMERA)
    }

    Box(
        Modifier
            .fillMaxSize()
            .glassBackdrop(isDarkNow())
            .windowInsetsPadding(WindowInsets.safeDrawing)
    ) {
        Column(Modifier.fillMaxSize()) {

            // ---------- 顶栏 ----------
            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(start = 4.dp, end = 16.dp, top = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onBack) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, strings["action.back"], tint = MaterialTheme.colorScheme.onSurface)
                }
                Text(
                    strings["match.title"],
                    style = MaterialTheme.typography.titleLarge,
                    color = MaterialTheme.colorScheme.onSurface,
                )
            }

            when (val s = state) {
                // ---------- 初始化：还在探测服务端能力 ----------
                // 这一帧很短（一次 /health + 一次 HEAD），但不能省：
                // 否则已配对用户会先看到「当前未连接电脑」，是事实错误。
                is MatchUiState.Initializing -> {
                    Column(
                        Modifier.fillMaxSize(),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.Center,
                    ) {
                        CircularProgressIndicator(color = BrandRed)
                        Spacer(Modifier.height(16.dp))
                        Text(
                            strings["match.checking"],
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }

                // ---------- 初始：引导拍照 ----------
                is MatchUiState.Ready -> {
                    Column(
                        Modifier
                            .fillMaxSize()
                            .verticalScroll(rememberScrollState())
                            .padding(horizontal = 28.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.Center,
                    ) {
                        Box(
                            Modifier
                                .size(120.dp)
                                .clip(CircleShape)
                                .background(BrandRed.copy(alpha = 0.12f))
                                .clickable { shoot() },
                            contentAlignment = Alignment.Center,
                        ) {
                            Icon(
                                Icons.Filled.PhotoCamera, strings["match.shoot"],
                                tint = BrandRed, modifier = Modifier.size(48.dp),
                            )
                        }
                        Spacer(Modifier.height(20.dp))
                        Text(
                            strings["match.shoot_hint"],
                            style = MaterialTheme.typography.titleLarge,
                            color = MaterialTheme.colorScheme.onSurface,
                        )
                        Spacer(Modifier.height(8.dp))
                        Text(
                            // 与 BrowseOnly 同一个理由：已配对但服务端没这个能力时，
                            // 说「未连接电脑」是错误信息，会把人引到 WiFi 上去排查。
                            when {
                                s.matchAvailable -> strings["match.subtitle_ready"]
                                repo.isPaired -> strings["match.subtitle_no_service"]
                                else -> strings["match.subtitle_not_paired"]
                            },
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            textAlign = TextAlign.Center,
                        )
                        Spacer(Modifier.height(28.dp))
                        Button(
                            onClick = { shoot() },
                            modifier = Modifier
                                .fillMaxWidth()
                                .heightIn(min=52.dp),
                            shape = RoundedCornerShape(14.dp),
                        ) { Text(strings["match.shoot"]) }

                        Spacer(Modifier.height(10.dp))
                        androidx.compose.material3.TextButton(onClick = onBrowseAll) {
                            Text(strings["match.browse_all"], color = StateGrey)
                        }
                    }
                }

                // ---------- 上传中 ----------
                is MatchUiState.Uploading -> {
                    Column(
                        Modifier.fillMaxSize(),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.Center,
                    ) {
                        CircularProgressIndicator(color = BrandRed)
                        Spacer(Modifier.height(16.dp))
                        Text(
                            strings["match.recognizing"],
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }

                // ---------- 有候选：Top1 大卡片 + 换一个 ----------
                is MatchUiState.Result -> {
                    val top = s.candidates.firstOrNull()
                    if (top == null) {
                        NoMatch(
                            onRetry = { shoot() },
                            onBrowse = onBrowseAll,
                            strings = strings,
                        )
                    } else {
                        Column(
                            Modifier
                                .fillMaxSize()
                                .verticalScroll(rememberScrollState())
                                .padding(horizontal = 20.dp),
                        ) {
                            Spacer(Modifier.height(8.dp))

                            // 匹配度低时不假装自信（文档 §8.5：阈值 0.6）
                            val confident = top.score >= 0.6
                            if (!confident) {
                                Text(
                                    strings["match.low_confidence"],
                                    style = MaterialTheme.typography.labelMedium,
                                    color = com.jerry.freealbum.ui.theme.StateOrange,
                                )
                                Spacer(Modifier.height(8.dp))
                            }

                            CandidateCard(
                                candidate = top,
                                image = s.imageOf(top.thumbImageId),
                                product = s.productsById[top.productId],
                                album = s.album,
                                onOpen = { onOpenProduct(top.productId) },
                                rate = rate,
                                strings = strings,
                            )

                            Spacer(Modifier.height(14.dp))
                            Row(
                                Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                Button(
                                    onClick = { onOpenProduct(top.productId) },
                                    modifier = Modifier
                                        .weight(1f)
                                        .heightIn(min=48.dp),
                                    shape = RoundedCornerShape(12.dp),
                                ) { Text(strings["match.this_one"]) }

                                Button(
                                    onClick = { vm.rejectTop(top) },
                                    modifier = Modifier
                                        .weight(1f)
                                        .heightIn(min=48.dp),
                                    shape = RoundedCornerShape(12.dp),
                                    colors = androidx.compose.material3.ButtonDefaults
                                        .buttonColors(
                                            containerColor = MaterialTheme.colorScheme.surfaceVariant,
                                            contentColor = MaterialTheme.colorScheme.onSurface,
                                        ),
                                ) { Text(strings["match.wrong_one"]) }
                            }

                            // 换一个之后展示 Top 5 供点选
                            if (s.showAlternatives) {
                                Spacer(Modifier.height(14.dp))
                                Text(
                                    strings["match.pick_prompt"],
                                    style = MaterialTheme.typography.titleMedium,
                                    color = MaterialTheme.colorScheme.onSurface,
                                )
                                Spacer(Modifier.height(8.dp))
                                // The whole result scrolls so the primary actions and
                                // all alternatives remain reachable with large text.
                                Column(
                                    Modifier.fillMaxWidth(),
                                    verticalArrangement = Arrangement.spacedBy(8.dp),
                                ) {
                                    s.candidates.drop(1).forEach { c ->
                                        AlternativeRow(
                                            candidate = c,
                                            image = s.imageOf(c.thumbImageId),
                                            onPick = {
                                                // 先入队、后跳转：onOpenProduct 会
                                                // 把这个页面连同 ViewModel 一起销毁，
                                                // 反过来写会让纠错样本永远入不了库。
                                                vm.confirmCorrect(top, c.productId) {
                                                    onOpenProduct(c.productId)
                                                }
                                            },
                                        )
                                    }
                                }
                            } else {
                                if (s.feedbackSaved) {
                                    Text(
                                        strings["match.feedback_saved"],
                                        style = MaterialTheme.typography.labelMedium,
                                        color = com.jerry.freealbum.ui.theme.StateGreen,
                                    )
                                }
                            }
                            Spacer(Modifier.height(16.dp))
                            androidx.compose.material3.TextButton(
                                onClick = { shoot() },
                                modifier = Modifier.fillMaxWidth(),
                            ) { Text(strings["match.retake"], color = StateGrey) }
                            Spacer(Modifier.height(8.dp))
                        }
                    }
                }

                // ---------- 离线降级：按外观浏览 ----------
                is MatchUiState.BrowseOnly -> {
                    Column(Modifier.fillMaxSize()) {
                        Text(
                            // 文案要区分两种情况：
                            //  · 没连电脑 → 说清楚原因
                            //  · 连上了但服务端没有 /match 路由（当前 PC 端的真实状态）
                            //    → 不能再说「未连接电脑」，用户会跑去改 WiFi，
                            //      而他无论怎么连都等不到这个能力。
                            if (repo.isPaired) {
                                strings["match.browse_intro_no_service"]
                            } else {
                                strings["match.browse_intro_not_paired"]
                            },
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp),
                        )
                        LazyVerticalGrid(
                            columns = GridCells.Fixed(3),
                            contentPadding = PaddingValues(16.dp),
                            horizontalArrangement = Arrangement.spacedBy(10.dp),
                            verticalArrangement = Arrangement.spacedBy(12.dp),
                            modifier = Modifier.weight(1f),
                        ) {
                            items(s.products, key = { it.id }) { p ->
                                Column(
                                    Modifier
                                        .clip(RoundedCornerShape(10.dp))
                                        .background(MaterialTheme.colorScheme.surface)
                                        .clickable { onOpenProduct(p.id) }
                                        .padding(6.dp),
                                ) {
                                    Box(
                                        Modifier
                                            .fillMaxWidth()
                                            .aspectRatio(1f)
                                            .clip(RoundedCornerShape(8.dp)),
                                    ) {
                                        ProductThumb(
                                            product = p,
                                            imagePath = s.imageOfProduct(p.id),
                                            cacheKey = s.checksumOfProduct(p.id),
                                        )
                                    }
                                    Spacer(Modifier.height(6.dp))
                                    Text(
                                        p.sku.ifBlank { p.name },
                                        style = MaterialTheme.typography.labelSmall,
                                        color = MaterialTheme.colorScheme.onSurface,
                                        maxLines = 1,
                                    )
                                }
                            }
                        }
                        Button(
                            onClick = { vm.retryMatchAvailability() },
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(16.dp)
                                .heightIn(min=48.dp),
                            shape = RoundedCornerShape(12.dp),
                        ) { Text(strings["match.retry_after_connect"]) }
                    }
                }

                is MatchUiState.Error -> {
                    Column(
                        Modifier
                            .fillMaxSize()
                            .verticalScroll(rememberScrollState())
                            .padding(horizontal = 28.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.Center,
                    ) {
                        Text(
                            strings[s.messageKey],
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.error,
                            textAlign = TextAlign.Center,
                        )
                        Spacer(Modifier.height(20.dp))
                        Button(
                            // 本地数据读不出来时，重拍没有意义（理由见
                            // MatchUiState.Error.canShoot 的注释）。
                            onClick = { if (s.canShoot) shoot() else onBack() },
                            modifier = Modifier.fillMaxWidth().heightIn(min=48.dp),
                            shape = RoundedCornerShape(12.dp),
                        ) { Text(if (s.canShoot) strings["match.try_again"] else strings["action.back"]) }
                        if (s.canShoot) {
                            Spacer(Modifier.height(8.dp))
                            androidx.compose.material3.TextButton(onClick = onBrowseAll) {
                                Text(strings["match.browse_all"], color = StateGrey)
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun CandidateCard(
    candidate: com.jerry.freealbum.data.remote.MatchCandidate,
    image: ImageEntity?,
    product: ProductEntity?,
    album: com.jerry.freealbum.data.db.AlbumEntity?,
    onOpen: () -> Unit,
    /** 手机端手动汇率。null = 未录入，按本币原价显示。 */
    rate: com.jerry.freealbum.core.RateQuote? = null,
    /** 显式传入：本函数是顶层私有 Composable，作用域外拿不到调用方的 strings。 */
    strings: com.jerry.freealbum.core.Strings,
) {
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(MaterialTheme.colorScheme.surface)
            .clickable { onOpen() }
            .padding(12.dp),
    ) {
        Box(
            Modifier
                .fillMaxWidth()
                .aspectRatio(1.2f)
                .clip(RoundedCornerShape(12.dp))
                .background(MaterialTheme.colorScheme.surfaceVariant),
        ) {
            if (product != null) {
                ProductThumb(
                    product = product,
                    imagePath = image?.let { it.localPath.ifEmpty { it.thumbPath } },
                    cacheKey = image?.checksum,
                )
            }
        }
        Spacer(Modifier.height(10.dp))
        Text(
            candidate.sku.ifBlank { candidate.name },
            style = MaterialTheme.typography.headlineSmall,
            color = MaterialTheme.colorScheme.onSurface,
        )
        Text(
            candidate.name,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Spacer(Modifier.height(8.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(
                Modifier
                    .clip(RoundedCornerShape(6.dp))
                    .background(BrandRed.copy(alpha = 0.14f))
                    .padding(horizontal = 8.dp, vertical = 3.dp),
            ) {
                Text(
                    strings.format("match.score", (candidate.score * 100).toInt()),
                    style = MaterialTheme.typography.labelSmall,
                    color = BrandRed,
                    fontWeight = FontWeight.SemiBold,
                )
            }
            Spacer(Modifier.weight(1f))
            if (product != null) {
                val display = PricePolicy.resolveWithRate(
                    priceCents = product.priceCents,
                    priceVisible = product.priceVisible,
                    albumShowPrice = album?.showPrice ?: true,
                    allZero = album?.allZero ?: false,
                    baseCurrency = album?.baseCurrency ?: "CNY",
                    quote = rate,
                )
                PriceTag(display)
            }
        }
    }
}

@Composable
private fun AlternativeRow(
    candidate: com.jerry.freealbum.data.remote.MatchCandidate,
    image: ImageEntity?,
    onPick: () -> Unit,
) {
    // 必须在这里重新取：Composable 之间不共享局部变量，
    // 直接引用外层 MatchScreen 里的 context 是编译不过的。
    val context = LocalContext.current
    Row(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(10.dp))
            .background(MaterialTheme.colorScheme.surface)
            .clickable { onPick() }
            .padding(8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            Modifier
                .size(52.dp)
                .clip(RoundedCornerShape(8.dp))
                .background(MaterialTheme.colorScheme.surfaceVariant),
        ) {
            val p = image?.let { it.thumbPath.ifEmpty { it.localPath } }
            if (p != null && File(p).isFile) {
                coil.compose.AsyncImage(
                    // 显式包成 ImageRequest：Coil 2.x 虽然支持直接传 File，
                    // 但走 Builder 才能明确指定缓存策略。
                    // memoryCacheKey 带上 sha1：文件按 imageId 命名、
                    // 换图是覆盖，路径不变，不带版本号会一直命中旧图。
                    // 本地文件也不需要 Coil 的磁盘缓存。
                    model = coil.request.ImageRequest.Builder(context)
                        .data(File(p))
                        .memoryCacheKey("$p#${image?.checksum.orEmpty()}")
                        .diskCachePolicy(coil.request.CachePolicy.DISABLED)
                        .crossfade(120)
                        .build(),
                    contentDescription = candidate.name,
                    contentScale = ContentScale.Crop,
                    modifier = Modifier.fillMaxSize(),
                )
            }
        }
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f)) {
            Text(
                candidate.sku,
                style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.onSurface,
            )
            Text(
                candidate.name,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
            )
        }
        Text(
            "${(candidate.score * 100).toInt()}%",
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun NoMatch(
    onRetry: () -> Unit,
    onBrowse: () -> Unit,
    /** 显式传入：本函数是顶层私有 Composable，作用域外拿不到调用方的 strings。 */
    strings: com.jerry.freealbum.core.Strings,
) {
    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 28.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Text(
            strings["match.not_found"],
            style = MaterialTheme.typography.titleLarge,
            color = MaterialTheme.colorScheme.onSurface,
        )
        Spacer(Modifier.height(8.dp))
        Text(
            strings["match.not_found_hint"],
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center,
        )
        Spacer(Modifier.height(24.dp))
        Button(
            onClick = onBrowse,
            modifier = Modifier.fillMaxWidth().heightIn(min=48.dp),
            shape = RoundedCornerShape(12.dp),
        ) { Text(strings["match.browse_all_products"]) }
        Spacer(Modifier.height(8.dp))
        androidx.compose.material3.TextButton(onClick = onRetry) {
            Text(strings["match.retake"], color = StateGrey)
        }
    }
}
