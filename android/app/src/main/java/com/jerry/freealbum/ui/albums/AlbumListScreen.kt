package com.jerry.freealbum.ui.albums

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.border
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CloudOff
import androidx.compose.material.icons.filled.FileDownload
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.PhotoLibrary
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Refresh
import com.jerry.freealbum.ui.common.SafeAlertDialog as AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.jerry.freealbum.core.AppError
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.ui.common.LanguageSwitcher
import com.jerry.freealbum.data.db.AlbumEntity
import com.jerry.freealbum.data.db.CatalogueMetadataEntity
import com.jerry.freealbum.data.db.ImageEntity
import com.jerry.freealbum.domain.SyncPhase
import com.jerry.freealbum.ui.common.MessageState
import com.jerry.freealbum.ui.common.StatusColors
import com.jerry.freealbum.ui.common.SyncStatusLine
import com.jerry.freealbum.ui.theme.BrandRed
import com.jerry.freealbum.ui.theme.glassBackdrop
import com.jerry.freealbum.ui.theme.isDarkNow
import com.jerry.freealbum.ui.theme.glassSurface
import com.jerry.freealbum.ui.theme.StateGrey
import com.jerry.freealbum.ui.theme.StateOrange
import coil.compose.AsyncImage
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.roundToInt

/**
 * 画册列表。
 *
 * 通常只有 1 本，所以不是「列表页」而更像「首页」：
 * 顶部一行同步状态，下面是画册卡片。文档 §6.2 的入口就是这里。
 *
 * `PullToRefreshBox` 在 Material3 1.3 里仍标着 @ExperimentalMaterial3Api，
 * 不 opt-in 会直接编译失败（RequiresOptIn 的默认级别是 ERROR）。
 */
@Composable
fun AlbumListScreen(
    onOpenAlbum: (Int) -> Unit,
    onRepair: () -> Unit,
) {
    val context = LocalContext.current
    val app = context.applicationContext as com.jerry.freealbum.FreeAlbumApp
    val repo = app.container.repository
    val strings = LocalStrings.current

    val viewModel: AlbumListViewModel = viewModel(
        factory = AlbumListViewModel.factory(repo) {
            com.jerry.freealbum.data.sample.SampleAlbum.ensureSeeded(
                app.container.database.albumDao(),
                app.container.database.syncDao(),
            )
        }
    )

    val albums by viewModel.albums.collectAsStateWithLifecycle()
    val phase by viewModel.phase.collectAsStateWithLifecycle()
    val refreshing by viewModel.refreshing.collectAsStateWithLifecycle()
    val deleting by viewModel.deleting.collectAsStateWithLifecycle()
    val pending by viewModel.pendingCount.collectAsStateWithLifecycle()
    val desktopOutdated by viewModel.desktopOutdated.collectAsStateWithLifecycle()
    val metadata by remember(app) { app.container.database.catalogueDao().allMetadata() }
        .collectAsStateWithLifecycle(emptyList())

    var askUpdate by remember { mutableStateOf<AlbumListEvent.AskUpdate?>(null) }
    var toast by remember { mutableStateOf<AlbumListEvent.Toast?>(null) }
    var deleteAlbum by remember { mutableStateOf<AlbumEntity?>(null) }

    LaunchedEffect(Unit) {
        viewModel.events.collect { e ->
            when (e) {
                is AlbumListEvent.AskUpdate -> askUpdate = e
                is AlbumListEvent.Toast -> toast = e
            }
        }
    }

    // 有新版本：明确询问，不静默替换（文档 §7.3）
    askUpdate?.let { ask ->
        AlertDialog(
            onDismissRequest = { askUpdate = null },
            title = { Text(strings["albums.update_available"]) },
            text = {
                Text(
                    strings.format(
                        "albums.update_prompt",
                        ask.albumName,
                        ask.revision,
                    )
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    viewModel.startSync(ask.albumId, force = true)
                    askUpdate = null
                }) { Text(strings["albums.update_now"]) }
            },
            dismissButton = {
                TextButton(onClick = { askUpdate = null }) {
                    Text(strings["albums.update_later"])
                }
            },
        )
    }

    toast?.let { event ->
        AlertDialog(
            onDismissRequest = { toast = null },
            confirmButton = {
                TextButton(onClick = { toast = null }) {
                    Text(strings["albums.got_it"])
                }
            },
            // 在这里才解析文案：用户可能刚切换过语言，
            // 事件里存的是「哪种结果」而不是拼好的中文。
            text = { Text(event.resolve(strings)) },
        )
    }

    deleteAlbum?.let { album ->
        AlertDialog(
            onDismissRequest = { deleteAlbum = null },
            title = { Text("删除本地画册？") },
            text = { Text("将删除手机上的「${album.name}」及其图片、联网选购单缓存和品牌资源。如有未回传的价格改动，请先回传后再删除。电脑端原始画册、本机离线 PI 和客户档案会保留。", Modifier.verticalScroll(rememberScrollState())) },
            confirmButton = {
                TextButton(enabled = album.id !in deleting, onClick = {
                    viewModel.deleteAlbum(album.id)
                    deleteAlbum = null
                }) { Text("删除", color = BrandRed) }
            },
            dismissButton = { TextButton(onClick = { deleteAlbum = null }) { Text("取消") } },
        )
    }

    Column(
        Modifier
            .fillMaxSize()
            .glassBackdrop(isDarkNow())
            .windowInsetsPadding(WindowInsets.safeDrawing)
    ) {
        // 顶部标题 + 状态行
        Column(Modifier.padding(horizontal = 20.dp, vertical = 14.dp)) {
            com.jerry.freealbum.ui.common.WrappingRow {
                Text(
                    strings["grid.title"],
                    style = MaterialTheme.typography.headlineSmall,
                    color = MaterialTheme.colorScheme.onBackground,
                )
                TextButton(
                    enabled = !refreshing,
                    onClick = { viewModel.refresh() },
                ) {
                    Icon(Icons.Filled.Refresh, null, modifier = Modifier.size(17.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("从电脑获取")
                }
                LanguageSwitcher(controller = app.container.localeController)
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (pending > 0) {
                    Text(
                        strings.format("albums.pending_uploads", pending),
                        style = MaterialTheme.typography.labelMedium,
                        color = StatusColors.pending,
                        modifier = Modifier
                            .clip(RoundedCornerShape(20.dp))
                            .background(StatusColors.pending.copy(alpha = 0.14f))
                            .clickable { viewModel.uploadPending() }
                            .padding(horizontal = 10.dp, vertical = 4.dp),
                    )
                    Spacer(Modifier.width(8.dp))
                }
            }
            Spacer(Modifier.height(6.dp))
            PhaseLine(
                strings = strings,
                phase = phase,
                onResume = { viewModel.resumeSync() },
                onRepair = onRepair,
                onCancel = { viewModel.cancelSync() },
                onFreeSpace = {
                    // 空间不足不是「清理垃圾」这类我们无权代劳的事，
                    // 直接跳到系统存储设置，让用户自己决定删什么。
                    // 这里只负责把路铺到那一步，不申请任何权限。
                    runCatching {
                        context.startActivity(
                            android.content.Intent(
                                android.provider.Settings.ACTION_INTERNAL_STORAGE_SETTINGS
                            ).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
                        )
                    }.onFailure {
                        // 少数精简 ROM 没有这个设置页：退回一句可执行的提示，
                        // 而不是抛 ActivityNotFoundException 崩掉页面。
                        toast = AlbumListEvent.Toast.of("banner.disk_full")
                    }
                },
            )
        }

        Box(Modifier.fillMaxSize()) {
            if (albums.isEmpty()) {
                // 空态必须给出口，不能是死胡同（文档 §12）
                Column(
                    Modifier
                        .fillMaxSize()
                        .padding(horizontal = 16.dp),
                ) {
                    MessageState(
                        title = strings["albums.empty"],
                        detail = if (repo.isPaired) {
                            strings["albums.empty_hint"]
                        } else {
                            strings["albums.empty_hint2"]
                        },
                        primaryLabel = if (repo.isPaired) strings["albums.recheck"]
                        else strings["albums.scan"],
                        onPrimary = {
                            if (repo.isPaired) viewModel.refresh() else onRepair()
                        },
                        secondaryLabel = strings["albums.view_sample"],
                        onSecondary = {
                            viewModel.useSample { }
                        },
                    )
                }
            } else {
                LazyColumn(
                    contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 24.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    // 电脑端版本过旧时先给一句明确的话。
                    //
                    // 不提示的话，用户看到的只是「分享包按钮没有」「型号是空的」，
                    // 会以为 APP 没做这些功能 —— 而真相是电脑端该升级了。
                    // 放在列表最上方、只出现一次，不打断操作。
                    if (desktopOutdated) {
                        item(key = "desktop-outdated") {
                            DesktopOutdatedBanner(
                                strings = strings,
                                onRepair = onRepair,
                            )
                        }
                    }
                    items(albums, key = { it.id }) { album ->
                        AlbumCard(
                            strings = strings,
                            album = album,
                            syncPhase = phase,
                            paired = repo.isPaired,
                            metadata = metadata.firstOrNull { it.albumId == album.id },
                            onOpen = { onOpenAlbum(album.id) },
                            onSync = { viewModel.startSync(album.id) },
                            onGetPack = { viewModel.downloadPack(album) },
                            onDelete = { deleteAlbum = album },
                            deleting = album.id in deleting,
                        )
                    }
                    if (albums.none { it.id == com.jerry.freealbum.data.sample.SampleAlbum.ALBUM_ID }) {
                        item {
                            TextButton(onClick = { viewModel.useSample { } }) {
                                Text(strings["albums.view_sample"], color = StateGrey)
                            }
                        }
                    }
                }
            }
        }
    }
}

/**
 * 「电脑端版本过旧」提示条。
 *
 * 出现的唯一条件：探测到电脑端缺少本版 APP 依赖的接口。
 * 措辞必须指向**电脑端**，而不是让用户以为手机出了问题 ——
 * 这条提示靠右的那个按钮会把他带回扫码页重新连接。
 */
@Composable
private fun DesktopOutdatedBanner(
    strings: com.jerry.freealbum.core.Strings,
    onRepair: () -> Unit,
) {
    Row(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(StateOrange.copy(alpha = 0.12f))
            .border(0.75.dp, StateOrange.copy(alpha = 0.34f), RoundedCornerShape(16.dp))
            .padding(horizontal = 13.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(
            Icons.Filled.Info, null,
            tint = StateOrange,
            modifier = Modifier.size(16.dp),
        )
        Spacer(Modifier.width(9.dp))
        Column(Modifier.weight(1f)) {
            Text(
                text = strings["pair.desktop_outdated"],
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurface,
                fontWeight = FontWeight.Medium,
            )
            Text(
                text = strings["pair.desktop_outdated_hint"],
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Spacer(Modifier.width(8.dp))
        TextButton(onClick = onRepair) {
            Text(
                strings["albums.repair"],
                style = MaterialTheme.typography.labelMedium,
                color = StateOrange,
                fontWeight = FontWeight.SemiBold,
            )
        }
    }
}

@Composable
private fun PhaseLine(
    strings: com.jerry.freealbum.core.Strings,
    phase: SyncPhase,
    onResume: () -> Unit,
    onRepair: () -> Unit,
    onCancel: () -> Unit,
    onFreeSpace: () -> Unit,
) {
    val (text, color, progress, showDot) = when (phase) {
        SyncPhase.NotPaired ->
            Quad(strings["albums.not_paired"], StateGrey, null, false)
        is SyncPhase.Idle ->
            if (phase.lastSyncedAt <= 0) Quad(strings["albums.never_synced"], StateGrey, null, false)
            else Quad(
                strings.format("albums.synced_at", fmtTime(phase.lastSyncedAt)),
                StateGrey, null, false,
            )
        is SyncPhase.Syncing -> Quad(
            if (phase.stage == com.jerry.freealbum.domain.SyncStage.META)
                strings["albums.fetching"]
            else strings.format("albums.syncing", phase.done, phase.total),
            StatusColors.syncing,
            if (phase.total > 0) phase.done.toFloat() / phase.total else null,
            true,
        )
        is SyncPhase.Paused -> Quad(
            strings["albums.paused"], StatusColors.paused, null, true,
        )
        is SyncPhase.DiskFull -> Quad(
            strings.format(
                "albums.disk_full",
                AppError.formatBytes(phase.neededBytes),
            ),
            StatusColors.diskFull, null, true,
        )
        is SyncPhase.Failed -> Quad(
            phase.error.text(strings), StatusColors.diskFull, null, true,
        )
        is SyncPhase.Uploading -> Quad(
            strings.format("albums.uploading", phase.count),
            StatusColors.pending, null, true,
        )
    }

    // 每一种「停下不动」的状态都必须有可达的下一步动作，
    // 否则顶部那一行就是一句无法执行的抱怨（文档 §12：不许死胡同）。
    // 特别是 401：此时没有可续传的画册，点「继续」只会反复弹同一句提示，
    // 唯一出路是重新扫码 —— 所以这里必须直连配对页。
    val action: (() -> Unit)? = when (phase) {
        SyncPhase.NotPaired -> onRepair
        is SyncPhase.Paused -> onResume
        // DiskFull 的主按钮是「去清理空间」，但清理完回来**必须**能重试，
        // 否则用户清完回来看到同一句「空间不足 · 点此查看」，
        // 再点又跳一次系统设置 —— 无限循环，永远下不动。
        // 所以这里给两个动作：点行 → 去看空间；行尾「重试」→ 重新同步。
        is SyncPhase.DiskFull -> onFreeSpace
        is SyncPhase.Failed ->
            if (phase.error is AppError.Unauthorized) onRepair else onResume
        else -> null
    }

    // 行尾动作：同步中给「取消」，磁盘满给「重试」。
    //
    // 显式标注类型 + 先算后传，而不是把 when 直接写在参数位上。
    // 双重大括号（when 分支体套一个 @Composable lambda）在
    // 参数位直接内联时，Kotlin 对「一侧是 lambda、一侧是 null」
    // 的跨分支公共类型推断很容易解析成 () -> Unit 而丢掉
    // @Composable 标注，进而在组合器里报「只能从 @Composable 函数调用」。
    val trailingSlot: (@Composable () -> Unit)? =
        if (phase is SyncPhase.Syncing) {
            {
                Text(
                    strings["action.cancel"],
                    style = MaterialTheme.typography.labelMedium,
                    color = StateGrey,
                    modifier = Modifier
                        .clip(RoundedCornerShape(6.dp))
                        .clickable { onCancel() }
                        .padding(horizontal = 8.dp, vertical = 2.dp),
                )
            }
        } else if (phase is SyncPhase.DiskFull) {
            {
                Text(
                    strings["action.retry"],
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.primary,
                    modifier = Modifier
                        .clip(RoundedCornerShape(6.dp))
                        .clickable { onResume() }
                        .padding(horizontal = 8.dp, vertical = 2.dp),
                )
            }
        } else null

    SyncStatusLine(
        text = text,
        color = color,
        progress = progress,
        showDot = showDot,
        onClick = action,
        // 同步中必须能取消。
        //
        // 原来整个界面**没有任何地方**调用 repo.cancelSync() ——
        // 一册 25MB 下到一半发现连错 WiFi、或者赶着出门，
        // 用户唯一的办法是强杀进程。而 kill 掉进程后
        // syncAlbum 的 finally 不会执行，phase 停在 Syncing，
        // 下次进来顶部一直写「正在同步 0/474」，看着像卡死。
        // 给一个显式的「取消」，比让他去猜强杀安全得多。
        trailing = trailingSlot,
    )
}

private data class Quad(
    val text: String,
    val color: androidx.compose.ui.graphics.Color,
    val progress: Float?,
    val dot: Boolean,
)

@Composable
private fun AlbumCard(
    strings: com.jerry.freealbum.core.Strings,
    album: AlbumEntity,
    syncPhase: SyncPhase,
    paired: Boolean,
    metadata: CatalogueMetadataEntity?,
    onOpen: () -> Unit,
    onSync: () -> Unit,
    onGetPack: () -> Unit,
    onDelete: () -> Unit,
    deleting: Boolean,
) {
    val isSample = album.id == com.jerry.freealbum.data.sample.SampleAlbum.ALBUM_ID
    val syncingThis = (syncPhase as? SyncPhase.Syncing)?.albumId == album.id
    // syncedAt == 0 表示「只知道有这本，内容还没下过」。
    // 这种册点进去是空的，所以主操作必须是「下载」，不能是「浏览」。
    val unsynced = album.syncedAt == 0L && !isSample

    val context = LocalContext.current
    var coverPath by remember(album.id, album.coverImageId, metadata?.coverPath) { mutableStateOf<String?>(null) }
    LaunchedEffect(album.id, album.coverImageId, metadata?.coverPath) {
        val metadataCandidate = metadata?.coverPath?.takeIf { it.isNotBlank() && File(it).isFile }
        val fallback = if (metadataCandidate == null) withContext(Dispatchers.IO) { runCatching {
                val dao = (context.applicationContext as com.jerry.freealbum.FreeAlbumApp).container.database.imageDao()
                val indexed = album.coverImageId?.let { dao.byId(it) }
                val candidates = listOfNotNull(indexed) + dao.byAlbum(album.id)
                candidates.asSequence().flatMap { sequenceOf(it.localPath, it.thumbPath) }
                    .firstOrNull { it.isNotBlank() && File(it).isFile }
            }.getOrNull() } else null
        coverPath = metadataCandidate ?: fallback
    }
        Column(
            Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(22.dp))
                .background(MaterialTheme.colorScheme.surface.copy(alpha = 0.9f))
                .border(0.75.dp, MaterialTheme.colorScheme.outline.copy(alpha = 0.2f), RoundedCornerShape(22.dp))
                .clickable(enabled = !syncingThis && !deleting) { onOpen() }
                .padding(16.dp),
        ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(
                Modifier
                    .size(96.dp)
                    .clip(RoundedCornerShape(12.dp))
                    .background(MaterialTheme.colorScheme.surfaceVariant),
                contentAlignment = Alignment.Center,
            ) {
                if (!coverPath.isNullOrBlank()) AsyncImage(File(coverPath!!), album.name, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
                else Icon(if (isSample) Icons.Filled.PhotoLibrary else Icons.Filled.CloudOff, null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(24.dp))
                val logo = metadata?.logoPath?.takeIf { it.isNotBlank() && File(it).isFile }
                if (logo != null) {
                    Surface(
                        modifier = Modifier.align(Alignment.BottomEnd).padding(4.dp).size(34.dp),
                        color = Color.White.copy(alpha = 0.94f),
                        shape = RoundedCornerShape(6.dp),
                        shadowElevation = 2.dp,
                    ) {
                        AsyncImage(File(logo), "品牌 Logo", Modifier.padding(3.dp), contentScale = ContentScale.Fit)
                    }
                }
            }
                Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(
                    album.name,
                    style = MaterialTheme.typography.titleLarge,
                    color = MaterialTheme.colorScheme.onSurface,
                )
                Spacer(Modifier.height(3.dp))
                Text(
                    strings.format(
                        "albums.summary",
                        album.productCount,
                        album.imageCount,
                        album.baseCurrency,
                    ),
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(6.dp))
                com.jerry.freealbum.ui.common.WrappingRow {
                    StatusChip(if (isSample) "示例" else if (metadata != null) "本地" else "电脑")
                    if (metadata?.logoPath?.isNotBlank() == true) StatusChip("品牌 Logo")
                    if (metadata?.customerLogoPath?.isNotBlank() == true) StatusChip("客户 Logo")
                }
            }
        }

        Spacer(Modifier.height(12.dp))

        when {
            deleting -> {
                androidx.compose.material3.LinearProgressIndicator(Modifier.fillMaxWidth())
                Text("正在删除本地画册…", style = MaterialTheme.typography.bodySmall)
            }
            syncingThis -> {
                val p = syncPhase as SyncPhase.Syncing
                Text(
                    if (p.total > 0) strings.format("albums.syncing", p.done, p.total)
                    else strings["albums.fetching"],
                    style = MaterialTheme.typography.labelMedium,
                    color = StatusColors.syncing,
                )
            }
            unsynced -> Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    strings["albums.not_downloaded"],
                    style = MaterialTheme.typography.labelMedium,
                    color = StatusColors.pending,
                )
                Spacer(Modifier.weight(1f))
                // 显式入口：用户关掉「有新版本」弹窗后仍能自己触发，
                // 否则这本画册就永远停在「尚未下载」上，没有任何可达路径。
                Text(
                    strings["action.download"],
                    style = MaterialTheme.typography.labelLarge,
                    color = Color.White,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier
                        .clip(RoundedCornerShape(8.dp))
                        .background(BrandRed)
                        .clickable { onSync() }
                        .padding(horizontal = 12.dp, vertical = 6.dp),
                )
            }
            album.allZero -> Text(
                strings["albums.price_missing"],
                style = MaterialTheme.typography.labelMedium,
                color = StatusColors.pending,
            )
            else -> Row(verticalAlignment = Alignment.CenterVertically) {
                Text(strings["action.browse"], style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (paired && !isSample) {
                    Spacer(Modifier.weight(1f))
                    TextButton(onClick = onSync, enabled = !syncingThis) { Text("从电脑更新", color = BrandRed) }
                }
            }
        }

        // 分享包入口。只在「电脑上真的有包文件」时出现 ——
        // 打包过但 zip 被删掉的情况服务端会报 available=false，
        // 此时露出按钮只会让用户点了必然失败。
        if (paired && album.packAvailable && !syncingThis && !deleting) {
            Spacer(Modifier.height(10.dp))
            Row(
                Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(12.dp))
                    .background(MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.6f))
                    .clickable { onGetPack() }
                    .padding(horizontal = 12.dp, vertical = 9.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(
                    Icons.Filled.FileDownload, strings["pack.download"],
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.size(17.dp),
                )
                Spacer(Modifier.width(8.dp))
                Column(Modifier.weight(1f)) {
                    Text(
                        text = strings["pack.title"],
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.onSurface,
                        fontWeight = FontWeight.Medium,
                    )
                    Text(
                        // 大小由本机格式化，不依赖服务端文案
                        text = strings["pack.ready"] +
                            (if (album.packBytes > 0)
                                " · ${com.jerry.freealbum.core.AppError.formatBytes(album.packBytes)}"
                            else ""),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                Text(
                    strings["pack.download"],
                    style = MaterialTheme.typography.labelMedium,
                    color = BrandRed,
                    fontWeight = FontWeight.SemiBold,
                )
            }
        }
        TextButton(
            enabled = !deleting && syncPhase !is SyncPhase.Syncing && syncPhase !is SyncPhase.Uploading,
            onClick = onDelete,
            modifier = Modifier.fillMaxWidth(),
        ) {
            Icon(Icons.Filled.Delete, null, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(6.dp))
            Text("删除本地画册")
        }
        }
}

@Composable
private fun StatusChip(text: String) {
    Box(Modifier.clip(RoundedCornerShape(6.dp)).background(MaterialTheme.colorScheme.surfaceVariant).padding(horizontal = 7.dp, vertical = 3.dp)) {
        Text(text, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

private fun fmtTime(epochMs: Long): String {
    // 日期格式跟随系统区域：不同地区的月/日顺序偏好不同，
    // 写死 zh-CN 会让英文用户在 12/25 与 25/12 之间困惑。
    val fmt = SimpleDateFormat("MM-dd HH:mm", Locale.getDefault())
    return fmt.format(Date(epochMs))
}
