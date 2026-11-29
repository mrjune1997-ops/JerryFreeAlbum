package com.jerry.freealbum.ui.selection

import android.content.Intent
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Share
import androidx.compose.material.icons.filled.Edit

import androidx.compose.material.icons.filled.PhotoLibrary
import com.jerry.freealbum.ui.common.SafeAlertDialog as AlertDialog
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.core.Money
import com.jerry.freealbum.core.Strings
import com.jerry.freealbum.data.db.ProductEntity
import com.jerry.freealbum.data.db.SelectionItemEntity
import com.jerry.freealbum.data.db.SelectionOrderEntity
import com.jerry.freealbum.data.db.VariantEntity
import com.jerry.freealbum.data.remote.TotalsDto
import com.jerry.freealbum.ui.common.MessageState
import com.jerry.freealbum.ui.common.PriceTag
import com.jerry.freealbum.ui.theme.BrandRed
import com.jerry.freealbum.ui.theme.StateGrey
import com.jerry.freealbum.ui.theme.StateOrange
import com.jerry.freealbum.ui.theme.glassBackdrop
import com.jerry.freealbum.ui.theme.glassSurface
import com.jerry.freealbum.ui.theme.isDarkNow
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * 选购单（桌面端 `p-select` 的移动端对应物）。
 *
 * 版式取舍
 * -------
 * 桌面端是「左挑货 / 右清单」双栏，因为 1440px 放得下。
 * 手机端不照搬：竖屏宽度只够一栏，硬塞两栏会让单价、数量、小计挤成
 * 三行省略号。所以改成**清单为主体 + 挑货走底部抽屉**——
 * 现场的真实动作是「客户指着一个产品问多少钱」，先看清单，
 * 需要加货时再拉抽屉，单手拇指能够到底部的按钮。
 *
 * 与桌面端一致的三件事（不可自行简化）：
 *  1. 单价是**下单时快照**，价变只提示不自动改；
 *  2. 合计用整数分相乘，绝不出现浮点尾差；
 *  3. 电脑端是唯一权威，写操作失败不回滚本地数据，只提示。
 */
@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
fun SelectionScreen(
    albumId: Int,
    onBack: () -> Unit,
    onOpenProduct: (Int) -> Unit,
) {
    val context = LocalContext.current
    val app = context.applicationContext as com.jerry.freealbum.FreeAlbumApp
    val repo = app.container.repository
    val strings = LocalStrings.current

    val vm: SelectionViewModel = viewModel(
        key = "selection-$albumId",
        factory = SelectionViewModel.factory(repo, albumId),
    )

    val album by vm.album.collectAsStateWithLifecycle()
    val orders by vm.orders.collectAsStateWithLifecycle()
    val current by vm.current.collectAsStateWithLifecycle()
    val items by vm.items.collectAsStateWithLifecycle()
    val writing by vm.writing.collectAsStateWithLifecycle()
    val notice by vm.notice.collectAsStateWithLifecycle()
    val snapshotAt by vm.snapshotAt.collectAsStateWithLifecycle()
    val currentId by vm.currentId.collectAsStateWithLifecycle()
    val loading by vm.loading.collectAsStateWithLifecycle()
    val loadError by vm.loadError.collectAsStateWithLifecycle()

    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    var showPicker by remember { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf(false) }
    var showMeta by remember { mutableStateOf(false) }
    var showPi by remember { mutableStateOf(false) }
    var editingLine by remember { mutableStateOf<SelectionItemEntity?>(null) }
    val shareFile by vm.shareRequest.collectAsStateWithLifecycle()

    /* 报价图跟随界面主题：暗色环境下给客户看白底图很刺眼，
       而这一张是要在手机上直接递过去看的。 */
    val cardTheme = if (isDarkNow()) "dark" else "light"

    // 报价单到手就交给系统分享面板。
    // 用 FileProvider 生成 content:// Uri：Android 7+ 直接传 file:// 会抛
    // FileUriExposedException。
    LaunchedEffect(shareFile) {
        val f = shareFile ?: return@LaunchedEffect
        vm.consumeShare()
        runCatching {
            val uri = androidx.core.content.FileProvider.getUriForFile(
                context,
                "${context.packageName}.fileprovider",
                f,
            )
            val send = Intent(Intent.ACTION_SEND).apply {
                type = if (f.extension.equals("pdf", true)) "application/pdf" else "text/html"
                putExtra(Intent.EXTRA_STREAM, uri)
                putExtra(Intent.EXTRA_SUBJECT, current?.title.orEmpty())
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            context.startActivity(Intent.createChooser(send, strings["sel.share"]))
        }.onFailure {
            com.jerry.freealbum.core.Logs.e("分享报价单失败", it)
            snackbar.showSnackbar(strings["sel.share_failed"])
        }
    }

    // 提示统一在这里落地：ViewModel 只声明「发生了什么」，
    // 具体文案与语言由界面决定 —— 否则切换语言后旧提示仍是旧语种。
    LaunchedEffect(notice) {
        val n = notice ?: return@LaunchedEffect
        val text = when (n) {
            Notice.Created -> strings["sel.created"]
            Notice.Deleted -> strings["sel.deleted"]
            Notice.Added -> strings["sel.added"]
            Notice.Merged -> strings["sel.merged"]
            Notice.NeedList -> strings["sel.pick_need_list"]
            is Notice.CardSaved -> strings.formatNamed("sel.card_saved", "name" to n.name)
            is Notice.Error -> n.textOf(strings)
        }
        vm.consumeNotice()
        snackbar.showSnackbar(text)
    }

    val currency = current?.currency?.takeIf { it.isNotBlank() }
        ?: album?.baseCurrency ?: "CNY"

    /* 电脑下发的整单金额。合计、定金、分期全部从这里取 ——
       本地只留一个「没有分解时」的兜底，绝不自己再算一遍：
       金额只有一个实现（selection_money.py），两端各算一遍必然对不上。 */
    val totals = remember(current?.totalsJson) { parseTotals(current?.totalsJson.orEmpty()) }
    if (album?.showPrice == false) {
        MessageState(title = "画册价格已隐藏", detail = "请在电脑端开启画册价格后再查看和编辑 PI。",
            primaryLabel = strings["action.back"], onPrimary = onBack, modifier = Modifier.fillMaxSize())
        return
    }

    Column(
        Modifier
            .fillMaxSize()
            .glassBackdrop(isDarkNow())
            .windowInsetsPadding(WindowInsets.safeDrawing)
    ) {
        Column(Modifier.weight(1f)) {

            // ---------- 顶栏 ----------
            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(start = 4.dp, end = 8.dp, top = 6.dp, bottom = 2.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onBack) {
                    Icon(
                        Icons.AutoMirrored.Filled.ArrowBack, strings["action.back"],
                        tint = MaterialTheme.colorScheme.onSurface,
                    )
                }
                Column(Modifier.weight(1f)) {
                    Text(
                        text = strings["sel.title"],
                        style = MaterialTheme.typography.titleLarge,
                        color = MaterialTheme.colorScheme.onSurface,
                    )
                    Text(
                        text = album?.let { "${it.name} · " } + strings["sel.sub"],
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            LazyColumn(Modifier.weight(1f).fillMaxWidth(),
                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item(key = "controls") { Column {
            if (currentId != null) {
                com.jerry.freealbum.ui.common.WrappingRow(Modifier.padding(horizontal = 8.dp)) {
                    TextButton(onClick = { showPi = true }, enabled = !writing) { Text("PI 设置") }
                    // 同步当前价：显式按钮，绝不自动执行。
                    // 已经发出去的单子如果自动跟着调价，
                    // 客户手里的报价和单子对不上。
                    IconButton(onClick = { vm.syncPrices() }, enabled = !writing) {
                        Icon(
                            Icons.Filled.Refresh, strings["sel.sync_prices"],
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                    // 存报价图：电脑渲染好的长图直接落相册。
                    // 与「分享」分开两个按钮：分享发出去的是 HTML（可点、可打印），
                    // 存相册的是一张图（发微信用），用途不同，不能合成一个。
                    IconButton(
                        onClick = { vm.saveCard(cardTheme) },
                        enabled = !writing,
                    ) {
                        Icon(
                            Icons.Filled.PhotoLibrary, strings["sel.save_card"],
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                    // 分享给客户：生成报价单。
                    IconButton(onClick = { vm.share() }, enabled = !writing) {
                        Icon(
                            Icons.Filled.Share, strings["sel.share"],
                            tint = BrandRed,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                    IconButton(onClick = { confirmDelete = true }, enabled = !writing) {
                        Icon(
                            Icons.Filled.Delete, strings["sel.delete_list"],
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                }
            }

            // ---------- 选购单切换 ----------
            if (orders.isNotEmpty()) {
                LazyRow(
                    contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    items(orders, key = { it.id }) { o ->
                        OrderChip(
                            label = o.title.ifBlank { strings["sel.title"] + " #" + o.id },
                            count = o.itemCount,
                            selected = o.id == currentId,
                            onClick = { vm.open(o.id) },
                        )
                    }
                    item {
                        OrderChip(
                            label = strings["sel.new"],
                            count = -1,
                            selected = false,
                            onClick = { if (!writing) vm.create() },
                            emphasized = true,
                        )
                    }
                }
            }

            // ---------- 离线快照提示 ----------
            if (snapshotAt > 0L) {
                OfflineBanner(snapshotAt, strings)
            }
            } }

            // ---------- 主体 ----------
            when {
                // 一张单都没有：给「下一步做什么」，不留空白
                currentId == null && orders.isEmpty() -> item {
                    MessageState(
                        title = strings["sel.empty_title"],
                        detail = strings["sel.empty_detail"],
                        primaryLabel = strings["sel.new"],
                        onPrimary = { vm.create() },
                        scrollable = false,
                    )
                }

                // 有单但还在读（或读失败还没有缓存）
                loadError != null && current?.detailCached != true -> item { MessageState(
                    title = "暂时无法读取 PI", detail = loadError?.let { Notice.Error(it).textOf(strings) }.orEmpty(),
                    primaryLabel = "重试", onPrimary = { currentId?.let(vm::open) ?: vm.refresh() }, scrollable = false) }

                currentId == null && orders.isNotEmpty() && !loading -> item { MessageState(
                    title = "请选择一张 PI", detail = "点击上方单据名称打开",
                    primaryLabel = "打开第一张", onPrimary = { orders.firstOrNull()?.let { vm.open(it.id) } }, scrollable = false) }

                current == null || (current?.detailCached != true && loading) -> item {
                    Box(Modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) {
                        Text(
                            strings["action.loading"],
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }

                else -> selectionBodyItems(
                    items = items,
                    currency = currency,
                    writing = writing,
                    strings = strings,
                    onQty = vm::setQty,
                    onRemove = vm::removeItem,
                    onOpenProduct = onOpenProduct,
                    order = current,
                    onEditMeta = { showMeta = true },
                    totals = totals,
                    onAdd = { showPicker = true },
                    onEditLine = { editingLine = it },
                )
            }
            }
        }

        SnackbarHost(hostState = snackbar)

    }
    if (showPi) current?.let { PiEditor(it, { showPi = false }, vm::savePi) }
    editingLine?.let { line -> PiLineEditor(line, currency, { editingLine = null }) { cents, pct, reduction -> vm.savePiLine(line.id, cents, pct, reduction) } }

    // ---------- 挑货抽屉 ----------
    if (showPicker) {
        val pickerSheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
        ModalBottomSheet(
            onDismissRequest = { showPicker = false },
            sheetState = pickerSheet,
            containerColor = MaterialTheme.colorScheme.surface,
        ) {
            PickerSheet(
                vm = vm,
                currency = currency,
                strings = strings,
                writing = writing,
                onPick = { pid, vid ->
                    vm.add(pid, vid)
                    // 刻意不关抽屉：现场往往要连加好几样，
                    // 每加一样就关一次会让销售反复拉抽屉。
                },
            )
        }
    }

    // ---------- 删除确认 ----------
    if (confirmDelete) {        val name = current?.title?.ifBlank { "${strings["sel.title"]} #${currentId ?: 0}" } ?: ""
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            title = { Text(strings["sel.delete_list"]) },
            text = { Text(strings.formatNamed("sel.delete_confirm", "name" to name)) },
            confirmButton = {
                TextButton(onClick = {
                    confirmDelete = false
                    vm.deleteCurrent()
                }) { Text(strings["action.delete"], color = BrandRed) }
            },
            dismissButton = {
                TextButton(onClick = { confirmDelete = false }) { Text(strings["action.cancel"]) }
            },
        )
    }

    // ---------- 单头编辑 ----------
    if (showMeta) {
        val o = current
        if (o != null) {
            MetaDialog(
                order = o,
                strings = strings,
                onDismiss = { showMeta = false },
                onSave = { t, c, n -> vm.saveMeta(t, c, n) },
            )
        } else {
            showMeta = false
        }
    }
}

/** 单切换 chip。count = -1 时表示「新建」那个特殊项。 */
@Composable
private fun OrderChip(
    label: String,
    count: Int,
    selected: Boolean,
    onClick: () -> Unit,
    emphasized: Boolean = false,
) {
    val bg = when {
        selected -> BrandRed
        emphasized -> MaterialTheme.colorScheme.surfaceVariant
        else -> MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.62f)
    }
    val fg = if (selected) Color.White else MaterialTheme.colorScheme.onSurfaceVariant
    Row(
        modifier = Modifier
            .clip(RoundedCornerShape(20.dp))
            .background(bg)
            .border(
                0.75.dp,
                if (emphasized) BrandRed.copy(alpha = 0.42f)
                else Color.Transparent,
                RoundedCornerShape(20.dp),
            )
            .clickable { onClick() }
            .padding(horizontal = 13.dp, vertical = 7.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.labelMedium,
            color = fg,
            fontWeight = if (selected || emphasized) FontWeight.SemiBold else FontWeight.Normal,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        if (count >= 0) {
            Spacer(Modifier.width(6.dp))
            Text(
                text = "$count",
                style = MaterialTheme.typography.labelSmall,
                color = fg.copy(alpha = 0.72f),
            )
        }
    }
}

/**
 * 离线快照横幅。
 *
 * 必须显式写出时间。只写「离线数据」不写时间，销售无法判断
 * 这是十分钟前还是三天前的报价 —— 而这两者的可信度天差地别。
 */
@Composable
private fun OfflineBanner(at: Long, strings: Strings) {
    val whenText = remember(at) {
        SimpleDateFormat("MM-dd HH:mm", Locale.getDefault()).format(Date(at))
    }
    Row(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 4.dp)
            .clip(RoundedCornerShape(14.dp))
            .background(StateOrange.copy(alpha = 0.12f))
            .border(0.75.dp, StateOrange.copy(alpha = 0.3f), RoundedCornerShape(14.dp))
            .padding(horizontal = 12.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(
            Icons.Filled.Info, null,
            tint = StateOrange,
            modifier = Modifier.size(15.dp),
        )
        Spacer(Modifier.width(8.dp))
        Column {
            Text(
                text = strings.formatNamed("sel.snapshot", "when" to whenText),
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurface,
                fontWeight = FontWeight.Medium,
            )
            Text(
                text = strings["sel.snapshot_hint"],
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

/** 单头卡片：显示标题/客户/备注，点「编辑」改。 */
@Composable
private fun MetaCard(
    order: SelectionOrderEntity,
    strings: Strings,
    onEdit: () -> Unit,
) {
    Column(
        Modifier
            .fillMaxWidth()
            .glassSurface(shape = RoundedCornerShape(18.dp))
            .clickable { onEdit() }
            .padding(horizontal = 14.dp, vertical = 11.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = order.title.ifBlank { "${strings["sel.title"]} #${order.id}" },
                style = MaterialTheme.typography.titleSmall,
                color = MaterialTheme.colorScheme.onSurface,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.weight(1f),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            Icon(
                Icons.Filled.Edit, null,
                tint = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.7f),
                modifier = Modifier.size(15.dp),
            )
        }
        // 客户与备注都可能为空：空着就不显示标签，
        // 免得出现「客户：—」这种占位噪音。
        if (order.customer.isNotBlank()) {
            Spacer(Modifier.height(3.dp))
            Text(
                text = order.customer,
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
        if (order.note.isNotBlank()) {
            Spacer(Modifier.height(2.dp))
            Text(
                text = order.note,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.86f),
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

/** 单头编辑框。三项一起提交，与桌面端 onchange 全量提交一致。 */
@Composable
private fun MetaDialog(
    order: SelectionOrderEntity,
    strings: Strings,
    onDismiss: () -> Unit,
    onSave: (String, String, String) -> Unit,
) {
    var title by remember(order.id) { mutableStateOf(order.title) }
    var customer by remember(order.id) { mutableStateOf(order.customer) }
    var note by remember(order.id) { mutableStateOf(order.note) }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(strings["sel.title"]) },
        text = {
            Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState())) {
                OutlinedTextField(
                    value = title,
                    onValueChange = { title = it.take(60) },
                    singleLine = true,
                    label = { Text(strings["sel.title"]) },
                    placeholder = { Text(strings["sel.name_hint"], style = MaterialTheme.typography.bodySmall) },
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(14.dp),
                )
                Spacer(Modifier.height(10.dp))
                OutlinedTextField(
                    value = customer,
                    onValueChange = { customer = it.take(60) },
                    singleLine = true,
                    label = { Text(strings["sel.customer_hint"]) },
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(14.dp),
                )
                Spacer(Modifier.height(10.dp))
                OutlinedTextField(
                    value = note,
                    onValueChange = { note = it.take(200) },
                    label = { Text(strings["sel.note_hint"]) },
                    modifier = Modifier.fillMaxWidth(),
                    minLines = 2,
                    maxLines = 4,
                    shape = RoundedCornerShape(14.dp),
                )
            }
        },
        confirmButton = {
            TextButton(onClick = {
                onSave(title.trim(), customer.trim(), note.trim())
                onDismiss()
            }) { Text(strings["action.save"]) }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text(strings["action.cancel"]) }
        },
    )
}

/** 清单主体：单头字段 + 明细行。 */
private fun LazyListScope.selectionBodyItems(
    items: List<SelectionItemEntity>,
    currency: String,
    writing: Boolean,
    strings: Strings,
    onQty: (Int, Int) -> Unit,
    onRemove: (Int) -> Unit,
    onOpenProduct: (Int) -> Unit,
    order: SelectionOrderEntity?,
    onEditMeta: () -> Unit,
    totals: TotalsDto?,
    onAdd: () -> Unit,
    onEditLine: (SelectionItemEntity) -> Unit,
) {
    // 明细为空时仍要能编辑单头 —— 新建的单子第一件事就是起名字和填客户。
        // 单头：标题 / 客户 / 备注。这三项会印在报价单上，
        // 所以必须能在手机上填 —— 桌面端也是这么做的。
        if (order != null) {
            item(key = "meta") {
                MetaCard(order = order, strings = strings, onEdit = onEditMeta)
            }
        }

        if (items.isEmpty()) {
            item {
                Column(
                    Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(18.dp))
                        .background(MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.5f))
                        .padding(20.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Text(
                        strings["sel.empty_cart"],
                        style = MaterialTheme.typography.titleSmall,
                        color = MaterialTheme.colorScheme.onSurface,
                    )
                    Spacer(Modifier.height(6.dp))
                    Text(
                        strings["sel.empty_cart_hint"],
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }

        itemsIndexed(items, key = { _, it -> it.id }) { index, item ->
            SelectionRow(
                item = item,
                currency = currency,
                enabled = !writing,
                strings = strings,
                onQty = onQty,
                onRemove = onRemove,
                onOpenProduct = onOpenProduct,
                onEditLine = { onEditLine(item) },
                /** 最后一行下面画分隔线，视觉上收口，不留悬空。 */
                showDivider = index != items.lastIndex,
            )
        }

        /* 报价构成：只有存在行折扣 / 减免 / 运费 / 税 / 分期时才出现。
           一张普通单子多印五行 0.00 的费用，会让人以为哪里填错了。
           数字全部来自电脑下发的 totals，本页不参与任何金额计算。 */
        if (totals != null && needsBreakdown(totals)) {
            item(key = "breakdown") {
                MoneyBreakdown(totals = totals, currency = currency, strings = strings)
            }
        }
        item(key = "total-actions") { BottomTotalBar(items, totals, currency, strings, onAdd) }
}

/**
 * 整单金额分解卡。
 *
 * 行内容（哪一行、什么符号）由 [breakdownLines] 算好 —— 那是纯函数、有单测。
 * 这里只负责画：不再各自判断一次「有没有运费」，否则界面和测试会走成两套规则。
 *
 * 行序与桌面端长图（`card._paint_sel_totals`）、分享 HTML、Excel 保持一致：
 * 行折扣让利 → 小计 → 整单减免 → 运费 → 税 → 合计 → 定金/尾款（或分期）。
 */
@Composable
private fun MoneyBreakdown(
    totals: TotalsDto,
    currency: String,
    strings: Strings,
) {
    val lines = remember(totals, strings) { breakdownLines(totals, strings) }
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(18.dp))
            .background(MaterialTheme.colorScheme.surface.copy(alpha = 0.62f))
            .border(
                1.dp,
                MaterialTheme.colorScheme.outline.copy(alpha = 0.16f),
                RoundedCornerShape(18.dp),
            )
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(
            text = strings["sel.bd_title"],
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        lines.forEach { ln ->
            when {
                ln.rule -> HorizontalDivider(
                    color = MaterialTheme.colorScheme.outline.copy(alpha = 0.2f))
                ln.note -> Text(
                    text = ln.label,
                    style = MaterialTheme.typography.labelSmall,
                    color = StateOrange,
                )
                else -> BdRow(
                    label = ln.label,
                    amount = money(ln.cents, currency),
                    negate = ln.negate,
                    muted = ln.muted,
                    emphasis = ln.emphasis,
                )
            }
        }
    }
}

/**
 * 一行「标签 —— 金额」。金额右对齐，扫一眼就能对成一列。
 *
 * 折扣前面加「−」而不是括号：打印、截图、读屏时「−」都不容易被漏掉。
 */
@Composable
private fun BdRow(
    label: String,
    amount: String,
    negate: Boolean = false,
    muted: Boolean = false,
    emphasis: Boolean = false,
) {
    val labelColor = when {
        emphasis -> MaterialTheme.colorScheme.onSurface
        muted -> MaterialTheme.colorScheme.onSurfaceVariant
        else -> MaterialTheme.colorScheme.onSurface
    }
    com.jerry.freealbum.ui.common.WrappingRow {
        Text(
            text = label,
            style = if (emphasis) MaterialTheme.typography.titleSmall
            else MaterialTheme.typography.bodySmall,
            color = labelColor,
            modifier = Modifier.widthIn(min = 100.dp).weight(1f),
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
        Spacer(Modifier.width(10.dp))
        Text(
            text = if (negate) "−$amount" else amount,
            style = if (emphasis) MaterialTheme.typography.titleSmall
            else MaterialTheme.typography.bodySmall,
            fontWeight = if (emphasis) FontWeight.Bold else FontWeight.Normal,
            color = if (emphasis) BrandRed else labelColor,
        )
    }
}

/** 一行明细：缩略占位 + 产品/型号 + 单价 + 数量 + 小计 + 移除。 */
@Composable
private fun SelectionRow(
    item: SelectionItemEntity,
    currency: String,
    enabled: Boolean,
    strings: Strings,
    onQty: (Int, Int) -> Unit,
    onRemove: (Int) -> Unit,
    onOpenProduct: (Int) -> Unit,
    onEditLine: () -> Unit,
    showDivider: Boolean,
) {
    Column(
        Modifier
            .fillMaxWidth()
            .glassSurface(shape = RoundedCornerShape(18.dp))
            .padding(horizontal = 12.dp, vertical = 10.dp),
    ) {
        Row(verticalAlignment = Alignment.Top) {
            // 产品名做成可点：现场客户常问「这个长什么样」，需要跳详情看大图。
            Column(
                Modifier
                    .weight(1f)
                    .clickable { onOpenProduct(item.productId) }
            ) {
                Text(
                    text = item.productName,
                    style = MaterialTheme.typography.titleSmall,
                    color = MaterialTheme.colorScheme.onSurface,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                val sub = buildString {
                    if (item.variantLabel.isNotBlank()) append(item.variantLabel)
                    if (item.productSku.isNotBlank() && !item.productName.contains(item.productSku)) {
                        if (isNotEmpty()) append(" · ")
                        append(item.productSku)
                    }
                }
                if (sub.isNotBlank()) {
                    Text(
                        text = sub,
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            Spacer(Modifier.width(8.dp))
            IconButton(
                onClick = { onRemove(item.id) },
                enabled = enabled,
                modifier = Modifier.size(28.dp),
            ) {
                Icon(
                    Icons.Filled.Close, strings["sel.remove"],
                    tint = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.7f),
                    modifier = Modifier.size(16.dp),
                )
            }
        }

        Spacer(Modifier.height(8.dp))

        com.jerry.freealbum.ui.common.WrappingRow {
            // 单价（下单时快照）。价变只标记，绝不自动改数字 ——
            // 客户手里那张纸上的价格必须和这里一模一样。
            Column(Modifier.widthIn(min = 140.dp).weight(1f).clickable(enabled = enabled, onClick = onEditLine)) {
                Text(
                    text = strings["sel.unit_price"],
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                com.jerry.freealbum.ui.common.WrappingRow {
                    Text(
                        text = if (item.hasPrice) {
                            money(piLine(item.desktopJson)?.effectiveUnitCents ?: item.unitPriceCents, currency)
                        } else strings["action.inquiry"],
                        style = MaterialTheme.typography.bodyMedium,
                        fontWeight = FontWeight.SemiBold,
                        color = if (item.hasPrice) MaterialTheme.colorScheme.onSurface
                        else MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    if (item.priceChanged) {
                        Spacer(Modifier.width(5.dp))
                        val cur = item.currentUnitPriceCents
                        Box(
                            Modifier
                                .clip(RoundedCornerShape(6.dp))
                                .background(StateOrange.copy(alpha = 0.16f))
                                .padding(horizontal = 5.dp, vertical = 1.dp)
                        ) {
                            Text(
                                text = if (cur != null) money(cur, currency)
                                else strings["sel.price_changed"],
                                style = MaterialTheme.typography.labelSmall,
                                color = StateOrange,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                    }
                }
                val extra = piLine(item.desktopJson)
                if (extra != null && extra.discountPercent != 0.0) Text("折扣 ${trimPercent(extra.discountPercent)}%", style = MaterialTheme.typography.bodySmall)
                Text("修改单价 / 折扣", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary)
                if (!extra?.sourceAlbumName.isNullOrBlank()) Text(extra!!.sourceAlbumName, style = MaterialTheme.typography.bodySmall)
            }

            // 数量步进。用 −/+ 而不是纯输入框：
            // 展会现场是「再来两套」，步进比唤起键盘快得多。
            QtyStepper(
                qty = item.qty,
                enabled = enabled,
                strings = strings,
                onChange = { onQty(item.id, it) },
            )

            Spacer(Modifier.width(10.dp))

            Column(horizontalAlignment = Alignment.End) {
                Text(
                    text = strings["sel.subtotal"],
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Text(
                    text = if (item.hasPrice) money(subtotalOf(item), currency) else "—",
                    style = MaterialTheme.typography.bodyMedium,
                    fontWeight = FontWeight.Bold,
                    color = if (item.hasPrice) BrandRed
                    else MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }

        if (showDivider) {
            Spacer(Modifier.height(6.dp))
        }
    }
}

/** − / 数字 / +。数字本身也可点开手输（大量订货时点 50 次不现实）。 */
@Composable
private fun QtyStepper(
    qty: Int,
    enabled: Boolean,
    strings: Strings,
    onChange: (Int) -> Unit,
) {
    var editing by remember { mutableStateOf(false) }
    var text by remember(qty) { mutableStateOf(qty.toString()) }
    val focus = LocalFocusManager.current
    val kb = LocalSoftwareKeyboardController.current

    Row(
        Modifier
            .clip(RoundedCornerShape(12.dp))
            .background(MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.7f))
            .border(
                0.75.dp,
                MaterialTheme.colorScheme.outline.copy(alpha = 0.16f),
                RoundedCornerShape(12.dp),
            ),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        StepButton("−", enabled && qty > 1) { onChange((qty - 1).coerceAtLeast(1)) }
        if (editing) {
            OutlinedTextField(
                value = text,
                onValueChange = { v -> text = v.filter { it.isDigit() }.take(5) },
                modifier = Modifier.width(56.dp),
                singleLine = true,
                textStyle = MaterialTheme.typography.bodyMedium,
                keyboardOptions = KeyboardOptions(
                    keyboardType = KeyboardType.Number,
                    imeAction = ImeAction.Done,
                ),
                keyboardActions = KeyboardActions(onDone = {
                    // 空输入按 1 处理：直接删光再确定，意图是「不重要」而非「归零」。
                    onChange(text.toIntOrNull()?.coerceAtLeast(1) ?: 1)
                    editing = false
                    focus.clearFocus()
                    kb?.hide()
                }),
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = Color.Transparent,
                    unfocusedBorderColor = Color.Transparent,
                    focusedContainerColor = Color.Transparent,
                    unfocusedContainerColor = Color.Transparent,
                ),
            )
        } else {
            Text(
                text = qty.toString(),
                style = MaterialTheme.typography.bodyMedium,
                fontWeight = FontWeight.SemiBold,
                color = MaterialTheme.colorScheme.onSurface,
                modifier = Modifier
                    .clickable(enabled = enabled) { editing = true }
                    .padding(horizontal = 14.dp, vertical = 6.dp),
            )
        }
        StepButton("＋", enabled) { onChange(qty + 1) }
    }
}

@Composable
private fun StepButton(label: String, enabled: Boolean, onClick: () -> Unit) {
    Box(
        Modifier
            .size(width = 48.dp, height = 48.dp)
            .clip(CircleShape)
            .clickable(enabled = enabled) { onClick() },
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodyMedium,
            fontWeight = FontWeight.SemiBold,
            color = if (enabled) MaterialTheme.colorScheme.onSurface
            else MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.36f),
        )
    }
}

/**
 * 底部合计栏 + 挑货按钮。
 *
 * 合计单独一行压在底部而不是藏在表格末尾：客户问的第一个数字就是它。
 * 桌面端也是这么做的（`#selFtCount` 单独一行）。
 *
 * **合计取电脑下发的 `totals.totalCents`，不是本地把明细乘一遍**。
 * 本地那一遍既没有行折扣也没有整单减免/运费/税，同一张单会比电脑算出
 * 一个偏大的数 —— 销售照着手机报价会多报，这是真金白银的错。
 * 只有在没有分解（老版本电脑端 / 还没拉到详情）时才退回本地估算。
 */
@Composable
private fun BottomTotalBar(
    items: List<SelectionItemEntity>,
    totals: TotalsDto?,
    currency: String,
    strings: Strings,
    onAdd: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val total = totals?.totalCents ?: totalCents(items)
    val qty = totals?.qtyTotal ?: qtyTotal(items)
    val hasAnyPrice = items.any { it.hasPrice }
    // 有额外项时，底栏给一句「已含运费·税」之类的提示，
    // 否则客户会拿明细小计之和去质疑合计为什么更高。
    val extra = totals != null && totals.hasAdjustments

    Column(
        modifier = modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 10.dp)
            .glassSurface(shape = RoundedCornerShape(20.dp))
            .padding(start = 16.dp, end = 8.dp, top = 10.dp, bottom = 10.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Column(Modifier.fillMaxWidth()) {
            if (items.isNotEmpty()) {
                Column {
                    Text(
                        text = strings.formatNamed("sel.count", "n" to items.size, "q" to qty),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    if (extra) {
                        Text(
                            /* 「含调整项」而不是「含税」：这一行同一个位置
                               可能代表减免、运费、税里的任意几项，
                               写死一个会误导。具体分解在金额卡里。 */
                            text = strings["sel.adjusted_total"],
                            style = MaterialTheme.typography.labelSmall,
                            color = BrandRed.copy(alpha = 0.86f),
                        )
                    }
                }
            }
            Column {
                Text(
                    text = strings["sel.total"],
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(bottom = 2.dp),
                )
                Text(
                    text = if (hasAnyPrice) money(total, currency) else "—",
                    style = MaterialTheme.typography.titleLarge,
                    fontWeight = FontWeight.Bold,
                    color = if (hasAnyPrice) BrandRed else MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        ExtendedFloatingActionButton(
            onClick = onAdd,
            modifier = Modifier.align(Alignment.End),
            containerColor = BrandRed,
            contentColor = Color.White,
            icon = { Icon(Icons.Filled.Add, null, Modifier.size(18.dp)) },
            text = { Text(strings["sel.pick"], fontWeight = FontWeight.SemiBold) },
        )
    }
}

/** 挑货抽屉：搜索 + 产品列表，有型号的产品展开显示型号行。 */
@Composable
private fun PickerSheet(
    vm: SelectionViewModel,
    currency: String,
    strings: Strings,
    writing: Boolean,
    onPick: (Int, Int?) -> Unit,
) {
    val products by vm.products.collectAsStateWithLifecycle()
    val variants by vm.variants.collectAsStateWithLifecycle()
    val query by vm.pickQuery.collectAsStateWithLifecycle()
    val focus = LocalFocusManager.current
    val kb = LocalSoftwareKeyboardController.current

    Column(
        Modifier
            .fillMaxWidth()
            .fillMaxHeight(0.9f)
            .imePadding()
    ) {
        Row(
            Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                strings["sel.pick"],
                style = MaterialTheme.typography.titleMedium,
                color = MaterialTheme.colorScheme.onSurface,
                modifier = Modifier.weight(1f),
            )
            Text(
                text = "${products.size}",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Spacer(Modifier.height(8.dp))
        OutlinedTextField(
            value = query,
            onValueChange = vm::setPickQuery,
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp),
            singleLine = true,
            placeholder = { Text(strings["sel.search_hint"], style = MaterialTheme.typography.bodySmall) },
            leadingIcon = {
                Icon(
                    Icons.Filled.Search, null,
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.size(17.dp),
                )
            },
            shape = RoundedCornerShape(18.dp),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = {
                focus.clearFocus()
                kb?.hide()
            }),
            colors = OutlinedTextFieldDefaults.colors(
                focusedBorderColor = MaterialTheme.colorScheme.primary.copy(alpha = 0.4f),
                unfocusedBorderColor = MaterialTheme.colorScheme.outline.copy(alpha = 0.18f),
            ),
        )
        Spacer(Modifier.height(10.dp))

        LazyColumn(Modifier.weight(1f), contentPadding = PaddingValues(bottom = 24.dp)) {
            items(products, key = { it.id }) { p ->
                PickRow(
                    product = p,
                    variants = variants[p.id].orEmpty(),
                    currency = currency,
                    strings = strings,
                    enabled = !writing,
                    onPick = onPick,
                )
            }
        }
    }
}

/**
 * 挑货行。
 *
 * 有意型号的产品显示型号行（H4 / H7 …），点型号才加入 ——
 * 「客户问 H4 多少钱」时，加进去的必须带型号，
 * 否则清单上只有产品名，报价时无法确认是哪一款。
 *
 * 无型号的产品（按产品卖）直接点产品行加入，不强制展开。
 */
@Composable
private fun PickRow(
    product: ProductEntity,
    variants: List<VariantEntity>,
    currency: String,
    strings: Strings,
    enabled: Boolean,
    onPick: (Int, Int?) -> Unit,
) {
    Column(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 3.dp)
            .glassSurface(shape = RoundedCornerShape(16.dp))
            .padding(horizontal = 12.dp, vertical = 10.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(
                Modifier
                    .weight(1f)
                    .clickable(enabled = enabled && variants.isEmpty()) {
                        onPick(product.id, null)
                    }
            ) {
                Text(
                    text = product.name,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurface,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(
                    text = if (product.category.isNotBlank()) {
                        "${product.sku} · ${product.category}"
                    } else product.sku,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                )
            }
            if (variants.isEmpty()) {
                // 无型号：显示起价 + 加号，一眼知道能不能直接加
                Text(
                    text = priceLabel(product.priceCents, product.priceVisible, currency, strings),
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.width(6.dp))
                IconButton(
                    onClick = { onPick(product.id, null) },
                    enabled = enabled,
                    modifier = Modifier.size(30.dp),
                ) {
                    Icon(
                        Icons.Filled.Add, strings["action.add"],
                        tint = BrandRed,
                        modifier = Modifier.size(19.dp),
                    )
                }
            }
        }

        // 型号行：有的产品型号多（H1/H3/H4/H7/H11…），
        // 用竖向小行而不是横向 chips —— 型号常带功率后缀，
        // 横排会被截断成 "H4 300W…" 看不出差别。
        if (variants.isNotEmpty()) {
            Spacer(Modifier.height(7.dp))
            variants.forEach { v ->
                Row(
                    Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(10.dp))
                        .clickable(enabled = enabled) { onPick(product.id, v.id) }
                        .padding(vertical = 5.dp, horizontal = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = if (v.name.isNotBlank()) "${v.code} · ${v.name}" else v.code,
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.onSurface,
                        modifier = Modifier.weight(1f),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        text = priceLabel(v.priceCents, v.priceVisible, currency, strings),
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Spacer(Modifier.width(4.dp))
                    Icon(
                        Icons.Filled.Add, strings["action.add"],
                        tint = BrandRed.copy(alpha = if (enabled) 1f else 0.4f),
                        modifier = Modifier.size(17.dp),
                    )
                }
            }
        }
    }
}

/**
 * 挑货时的价格文案。
 *
 * 这里不套 [PriceDisplay] 的全套规则（册级开关、全零保护）：
 * 挑货是**销售自己看**的内部分界面，不是在给客户报价。
 * 若也做全零降级，销售会完全看不到价格、无法判断加哪个，
 * 反而妨碍工作。对外报价一律以清单和分享单为准。
 */
private fun priceLabel(
    cents: Int?,
    visible: Boolean,
    currency: String,
    strings: Strings,
): String = when {
    !visible -> strings["action.inquiry"]
    cents == null -> strings["action.inquiry"]
    else -> money(cents.toLong(), currency)
}

/** 金额格式化。分 → "¥1,234.00"，与桌面端 fmtMoney 同口径。 */
internal fun money(cents: Long, currency: String): String {
    val value = java.math.BigDecimal.valueOf(cents, 2)
    val digits = if (currency.uppercase() in setOf("JPY", "KRW", "VND", "CLP")) 0 else 2
    return (if (cents < 0) "-" else "") + Money.symbol(currency) + value.abs().setScale(digits, java.math.RoundingMode.DOWN).toPlainString()
}
