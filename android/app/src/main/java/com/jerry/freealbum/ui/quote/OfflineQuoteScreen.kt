package com.jerry.freealbum.ui.quote

import com.jerry.freealbum.ui.common.SafeAlertDialog as AlertDialog

import android.content.ClipData
import android.content.Intent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.jerry.freealbum.FreeAlbumApp
import com.jerry.freealbum.data.quote.OfflineQuoteEntity
import com.jerry.freealbum.data.quote.QuoteCustomerEntity
import com.jerry.freealbum.data.quote.OfflineQuotePdf
import com.jerry.freealbum.ui.share.ShareOptionsDialog
import com.jerry.freealbum.ui.share.ShareProfileStore
import com.jerry.freealbum.domain.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.math.BigDecimal

@Composable
fun OfflineQuoteScreen(albumId: Int, productId: Int, variantId: Int?, onBack: () -> Unit) {
    val context = LocalContext.current
    val app = context.applicationContext as FreeAlbumApp
    val vm: OfflineQuoteViewModel = viewModel(factory = OfflineQuoteViewModel.factory(app.container, albumId, productId, variantId))
    val quotes by vm.quotes.collectAsStateWithLifecycle()
    val quote by vm.current.collectAsStateWithLifecycle()
    val albums by vm.albums.collectAsStateWithLifecycle()
    val busy by vm.busy.collectAsStateWithLifecycle()
    val choice by vm.choice.collectAsStateWithLifecycle()
    val message by vm.message.collectAsStateWithLifecycle()
    val showArchived by vm.showArchived.collectAsStateWithLifecycle()
    val customerFilter by vm.customerFilter.collectAsStateWithLifecycle()
    val customerQuery by vm.customerQuery.collectAsStateWithLifecycle()
    val customerRows by vm.customers.collectAsStateWithLifecycle()
    val shareStore = remember(context) { ShareProfileStore(context) }
    var shareInfo by remember { mutableStateOf(shareStore.load()) }
    var shareQuote by remember { mutableStateOf<OfflineQuoteEntity?>(null) }
    var pickAlbum by remember { mutableStateOf(false) }
    var picker by remember { mutableStateOf(false) }
    var editMeta by remember { mutableStateOf<OfflineQuoteEntity?>(null) }
    var editLine by remember { mutableStateOf<Pair<String, OfflineQuoteLine>?>(null) }
    var deleting by remember { mutableStateOf<OfflineQuoteEntity?>(null) }
    var exportBusy by remember { mutableStateOf(false) }
    var manageCustomers by remember { mutableStateOf(false) }
    var customerPicker by remember { mutableStateOf<String?>(null) }
    var editingCustomer by remember { mutableStateOf<QuoteCustomerEntity?>(null) }
    var createCustomer by remember { mutableStateOf(false) }
    var pendingFile by rememberSaveable { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    val disabled = busy || exportBusy
    val savePdf = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/pdf")) { uri ->
        val source = pendingFile?.let(::File)
        pendingFile = null
        if (uri != null && source != null) scope.launch {
            exportBusy = true
            try {
                withContext(Dispatchers.IO) {
                    context.contentResolver.openOutputStream(uri, "wt")?.use { out -> source.inputStream().use { it.copyTo(out) } }
                        ?: error("无法保存 PDF")
                }
                vm.message.value = "PDF 已保存"
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) { vm.message.value = e.message ?: "保存失败，请检查可用空间" }
            finally { exportBusy = false }
        }
    }
    fun exportNow(current: OfflineQuoteEntity, share: Boolean) {
        if (disabled) return
        scope.launch {
            exportBusy = true
            try {
                val lines = vm.store.lines(current)
                val media = com.jerry.freealbum.data.quote.QuoteMedia.load(app.container.database, current.albumId, lines)
                val file = OfflineQuotePdf.write(context, current, lines, media)
                if (share) {
                    val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
                    context.startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).apply {
                        type = "application/pdf"
                        putExtra(Intent.EXTRA_STREAM, uri)
                        clipData = ClipData.newRawUri("报价单 PDF", uri)
                        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                    }, "分享报价单 PDF"))
                } else {
                    pendingFile = file.path
                    savePdf.launch("报价单-${current.id.take(8)}.pdf")
                }
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) { vm.message.value = e.message ?: "PDF 生成失败" }
            finally { exportBusy = false }
        }
    }
    fun export(current: OfflineQuoteEntity, share: Boolean) {
        if (share) {
            shareInfo = shareStore.load()
            shareQuote = current
        } else exportNow(current, false)
    }
    shareQuote?.let { current ->
        ShareOptionsDialog(
            initial = shareInfo,
            customers = customerRows,
            busy = disabled,
            onDismiss = { if (!disabled) shareQuote = null },
            onConfirm = { info ->
                shareInfo = info
                shareStore.save(info)
                shareQuote = null
                exportNow(current, true)
            },
        )
    }
    LazyColumn(Modifier.fillMaxSize().safeDrawingPadding(), contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item(key = "controls") { Column {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = onBack) { Text("返回") }
            Text("离线报价单", style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f))
            TextButton(enabled = !disabled, onClick = { manageCustomers = true }) { Text("客户") }
            TextButton(enabled = !disabled, onClick = {
                if (albumId != 0) vm.create(albumId) else pickAlbum = true
            }) { Text("新建") }
        }
        Text("本机保存 · 无需连接电脑 · 与电脑选购单分别管理", style = MaterialTheme.typography.bodySmall)
        com.jerry.freealbum.ui.common.WrappingRow {
            FilterChip(selected = !showArchived, onClick = { vm.showArchived.value = false }, label = { Text("未归档 PI") })
            Spacer(Modifier.width(8.dp))
            FilterChip(selected = showArchived, onClick = { vm.showArchived.value = true }, label = { Text("含已归档") })
            TextButton(onClick = { vm.filterCustomer(null) }) { Text(if (customerFilter == null) "全部客户" else "清除筛选") }
        }
        if (disabled) LinearProgressIndicator(Modifier.fillMaxWidth().padding(vertical = 6.dp))
        LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp), contentPadding = PaddingValues(vertical = 8.dp)) {
            items(quotes, key = { it.id }) { q ->
                FilterChip(enabled = !disabled, selected = quote?.id == q.id, onClick = { vm.select(q.id) },
                    label = { Text(q.title + if (q.customer.isNotBlank()) " · ${q.customer}" else " · ${q.createdAt.take(10)}") })
            }
        }
        } }
        val current = quote
        if (current == null) {
            item { Text("尚无离线报价单，点击「新建」开始。", modifier = Modifier.padding(vertical = 24.dp)) }
        } else {
            val parsed = runCatching { vm.store.lines(current) }
            val lines = parsed.getOrDefault(emptyList())
            if (parsed.isFailure) item { Text("报价明细无法读取，原始数据已保留。", color = MaterialTheme.colorScheme.error) }
            val total = OfflineQuoteRules.total(lines)
            item {
                Card(Modifier.fillMaxWidth()) { Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(current.title, style = MaterialTheme.typography.titleMedium)
                    Text("客户：${current.customer.ifBlank { "—" }}")
                    current.customerId?.let { customerId ->
                        val linkedCustomer = customerRows.firstOrNull { it.id == customerId }
                        Text("关联档案：${linkedCustomer?.name ?: "客户记录"}${linkedCustomer?.company?.takeIf(String::isNotBlank)?.let { " · $it" }.orEmpty()}", style = MaterialTheme.typography.bodySmall)
                    }
                    Text("${current.albumName} · ${current.currency} · ${current.createdAt.take(10)}", style = MaterialTheme.typography.bodySmall)
                    if (current.note.isNotBlank()) Text(current.note)
                    Column {
                        com.jerry.freealbum.ui.common.WrappingRow {
                            TextButton(enabled = !disabled, onClick = { editMeta = current }, modifier = Modifier.weight(1f)) { Text("编辑信息") }
                            TextButton(enabled = !disabled, onClick = { customerPicker = current.id }, modifier = Modifier.weight(1f)) { Text(if (current.customerId == null) "关联客户档案" else "更换客户") }
                        }
                        com.jerry.freealbum.ui.common.WrappingRow {
                            TextButton(enabled = !disabled, onClick = { vm.run { vm.store.duplicate(current.id).also(vm::select) } }, modifier = Modifier.widthIn(min = 120.dp).weight(1f)) { Text("复制为新 PI") }
                            TextButton(enabled = !disabled, onClick = { vm.run { vm.store.setArchived(current.id, !current.archived) } }, modifier = Modifier.widthIn(min = 120.dp).weight(1f)) { Text(if (current.archived) "恢复 PI" else "归档 PI") }
                            TextButton(enabled = !disabled, onClick = { deleting = current }, modifier = Modifier.widthIn(min = 120.dp).weight(1f)) { Text("删除报价单") }
                        }
                    }
                } }
            }
            items(lines, key = { it.id }) { line ->
                Card(Modifier.fillMaxWidth()) { Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(line.productName, style = MaterialTheme.typography.titleMedium)
                    Text(listOf(line.sku, line.variantLabel).filter(String::isNotBlank).joinToString(" · ") + if (line.pricingMode == "lump_sum") " · 整套报价" else "", style = MaterialTheme.typography.bodySmall)
                    Text("${line.qty} ${line.unit} × ${OfflineQuoteRules.unitPrice(line, current.currency)}")
                    Text("小计：${OfflineQuoteRules.subtotal(line, current.currency)}", color = MaterialTheme.colorScheme.primary)
                    if (line.priceNote.isNotBlank()) Text(line.priceNote, style = MaterialTheme.typography.bodySmall)
                    Row {
                        TextButton(enabled = !disabled, onClick = { editLine = current.id to line }) { Text("数量 / 商定价") }
                        TextButton(enabled = !disabled, onClick = { vm.run { vm.store.removeLine(current.id, line.id) } }) { Text("移除") }
                    }
                } }
            }
            item {
                OutlinedButton(enabled = !disabled && parsed.isSuccess && lines.size < OfflineQuoteRules.MAX_LINES,
                    onClick = { vm.beginPicker(current); picker = true }, modifier = Modifier.fillMaxWidth()) { Text("添加产品 / 型号") }
                Text("添加时保存本币价格快照。修改图册价格不会改写已有明细；商定价只影响本单。", style = MaterialTheme.typography.bodySmall)
            }
            item(key = "total-and-export") { Column {
            HorizontalDivider()
            Text("${if (total.pendingLines > 0) "已定价合计" else "合计"}：${OfflineQuoteRules.amount(total.minCents, total.maxCents, current.currency)}",
                style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(top = 8.dp))
            if (total.pendingLines > 0) Text("另有 ${total.pendingLines} 行面议 / 待定未计入，整单待确认。", color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
            Text("以 ${current.currency} 报价，未应用手动外币汇率", style = MaterialTheme.typography.bodySmall)
            Row(Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 12.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedButton(enabled = !disabled && lines.isNotEmpty() && parsed.isSuccess, onClick = { export(current, false) }, modifier = Modifier.weight(1f)) { Text("另存 PDF") }
                Button(enabled = !disabled && lines.isNotEmpty() && parsed.isSuccess, onClick = { export(current, true) }, modifier = Modifier.weight(1f)) { Text("分享 PDF") }
            }
            } }
        }
    }
    if (pickAlbum) AlertDialog(onDismissRequest = { pickAlbum = false }, title = { Text("选择图册") }, text = {
        LazyColumn {
            if (albums.isEmpty()) item { Text("请先导入或同步一本图册。") }
            items(albums, key = { it.id }) { album -> TextButton(onClick = { vm.create(album.id); pickAlbum = false }) { Text(album.name) } }
        }
    }, confirmButton = { TextButton(onClick = { pickAlbum = false }) { Text("关闭") } })
    if (manageCustomers || customerPicker != null) {
        val choosingFor = customerPicker
        AlertDialog(onDismissRequest = { manageCustomers = false; customerPicker = null },
            title = { Text(if (choosingFor != null) "关联客户档案" else "客户档案") }, text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    OutlinedTextField(customerQuery, { vm.customerQuery.value = it }, label = { Text("搜索客户、公司、电话") }, singleLine = true)
                    if (choosingFor == null) TextButton(onClick = { createCustomer = true }) { Text("新建客户档案") }
                    LazyColumn(Modifier.heightIn(max = 360.dp)) {
                        items(customerRows, key = { it.id }) { customer ->
                            Column(Modifier.fillMaxWidth()) {
                              Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                TextButton(enabled = !customer.archived || choosingFor == null, onClick = {
                                    if (choosingFor != null) vm.run { vm.store.assignCustomer(choosingFor, customer.id); customerPicker = null }
                                    else editingCustomer = customer
                                }, modifier = Modifier.weight(1f)) { Text(listOf(customer.name, customer.company).filter(String::isNotBlank).joinToString(" · ")) }
                                if (choosingFor == null) TextButton(onClick = { vm.run { vm.store.setCustomerArchived(customer.id, !customer.archived) } }) { Text(if (customer.archived) "恢复" else "归档") }
                              }
                              if (choosingFor == null) TextButton(onClick = { vm.filterCustomer(customer.id); manageCustomers = false; vm.customerQuery.value = "" }) { Text("查看此客户 PI") }
                            }
                        }
                    }
                }
            }, confirmButton = { TextButton(onClick = { manageCustomers = false; customerPicker = null; vm.customerQuery.value = "" }) { Text("关闭") } })
    }
    if (createCustomer || editingCustomer != null) {
        CustomerEditorDialog(editingCustomer, busy, onDismiss = { createCustomer = false; editingCustomer = null }) { fields ->
            vm.run { vm.store.saveCustomer(editingCustomer, fields[0], fields[1], fields[2], fields[3], fields[4], fields[5], fields[6], fields[7], fields[8], fields[9]); createCustomer = false; editingCustomer = null }
        }
    }
    if (picker) {
        val products by vm.products.collectAsStateWithLifecycle()
        val query by vm.query.collectAsStateWithLifecycle()
        AlertDialog(onDismissRequest = { picker = false }, title = { Text("添加产品") }, text = {
            Column {
                OutlinedTextField(value = query, onValueChange = { vm.query.value = it }, label = { Text("搜索产品名 / 编号") }, singleLine = true)
                LazyColumn(Modifier.heightIn(max = 380.dp)) {
                    if (products.isEmpty()) item { Text("没有匹配产品；原图册已移除时仍可导出现有报价。", modifier = Modifier.padding(12.dp)) }
                    items(products, key = { it.id }) { p ->
                        Column(Modifier.fillMaxWidth().clickable(enabled = !disabled) { vm.choose(p.id); picker = false }.padding(vertical = 12.dp)) {
                            Text(p.name); Text(p.sku, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
        }, confirmButton = { TextButton(onClick = { picker = false }) { Text("关闭") } })
    }
    choice?.let { selected ->
        val current = quote
        if (current != null) AddQuoteLineDialog(selected, current, busy, onDismiss = { vm.choice.value = null }) { variant, qty, amount ->
            vm.add(current.id, selected.product.id, variant, qty, amount)
        }
    }
    editLine?.let { (quoteId, line) ->
        QuoteAmountDialog("编辑数量与商定价", line.qty, line.agreedUnitCents,
            "留空沿用添加时的报价快照，仅修改此单。", onDismiss = { editLine = null }) { qty, amount ->
            vm.run { vm.store.updateLine(quoteId, line.id, qty, amount); editLine = null }
        }
    }
    editMeta?.let { q ->
        var title by remember(q.id) { mutableStateOf(q.title) }
        var customer by remember(q.id) { mutableStateOf(q.customer) }
        var note by remember(q.id) { mutableStateOf(q.note) }
        AlertDialog(onDismissRequest = { if (!busy) editMeta = null }, title = { Text("报价单信息") }, text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(title, { title = it }, label = { Text("标题") }, singleLine = true)
                OutlinedTextField(customer, { customer = it }, label = { Text("客户") })
                OutlinedTextField(note, { note = it }, label = { Text("备注") }, minLines = 2)
            }
        }, confirmButton = { TextButton(enabled = !busy && title.isNotBlank(), onClick = {
            vm.run { vm.store.updateMeta(q.id, title, customer, note); editMeta = null }
        }) { Text("保存") } }, dismissButton = { TextButton(enabled = !busy, onClick = { editMeta = null }) { Text("取消") } })
    }
    deleting?.let { q -> AlertDialog(onDismissRequest = { deleting = null }, title = { Text("删除报价单？") },
        text = { Text("将删除本机「${q.title}」及其明细，已导出的 PDF 会保留。") },
        confirmButton = { TextButton(enabled = !busy, onClick = { vm.run { vm.store.delete(q.id); deleting = null } }) { Text("删除") } },
        dismissButton = { TextButton(onClick = { deleting = null }) { Text("取消") } }) }
    message?.let { AlertDialog(onDismissRequest = { vm.message.value = null }, text = { Text(it) },
        confirmButton = { TextButton(onClick = { vm.message.value = null }) { Text("知道了") } }) }
}

@Composable
private fun CustomerEditorDialog(customer: QuoteCustomerEntity?, busy: Boolean, onDismiss: () -> Unit, onSave: (Array<String>) -> Unit) {
    val labels = listOf("客户名称", "公司", "联系人", "电话", "邮箱", "地址", "常用 PI 语种", "成交方式", "付款方式", "银行资料")
    val initial = customer?.let { listOf(it.name, it.company, it.contact, it.phone, it.email, it.address, it.language, it.dealMethod, it.paymentMethod, it.bankDetails) } ?: List(labels.size) { "" }
    val fields = remember(customer?.id) { androidx.compose.runtime.mutableStateListOf<String>().apply { addAll(initial) } }
    AlertDialog(onDismissRequest = { if (!busy) onDismiss() }, title = { Text(if (customer == null) "新建客户档案" else "编辑客户档案") },
        text = {
            Column(Modifier.heightIn(max = 480.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                labels.forEachIndexed { index, label ->
                    OutlinedTextField(value = fields[index], onValueChange = { fields[index] = it }, label = { Text(label) }, singleLine = index != 5 && index != 9, minLines = if (index == 5 || index == 9) 2 else 1)
                }
            }
        }, confirmButton = { TextButton(enabled = !busy && fields[0].isNotBlank(), onClick = { onSave(fields.toTypedArray()) }) { Text("保存") } },
        dismissButton = { TextButton(enabled = !busy, onClick = onDismiss) { Text("取消") } })
}

@Composable
private fun AddQuoteLineDialog(choice: QuoteProductChoice, quote: OfflineQuoteEntity, busy: Boolean,
                               onDismiss: () -> Unit, onAdd: (Int?, Int, Long?) -> Unit) {
    val lump = choice.product.pricingMode == "lump_sum"
    var variant by remember(choice.product.id) { mutableStateOf(choice.preferredVariantId?.takeIf { id -> choice.variants.any { it.id == id } } ?: choice.variants.firstOrNull()?.id) }
    var qty by remember { mutableStateOf("1") }
    var amount by remember { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    AlertDialog(onDismissRequest = { if (!busy) onDismiss() }, title = { Text("添加到「${quote.title}」") }, text = {
        Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(choice.product.name)
            if (!lump) choice.variants.forEach { v ->
                Row(Modifier.fillMaxWidth().clickable { variant = v.id }, verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(selected = variant == v.id, onClick = { variant = v.id })
                    Text(listOf(v.code, v.name).filter(String::isNotBlank).joinToString(" / "))
                }
            }
            Text(if (lump) "整套报价，按套计算；区间价保持上下限。" else "按选中型号计价；未填写型号价格时保持待定。", style = MaterialTheme.typography.bodySmall)
            OutlinedTextField(qty, { qty = it }, label = { Text("数量") }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), singleLine = true)
            OutlinedTextField(amount, { amount = it }, label = { Text("商定单价（${quote.currency}，可留空）") }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), singleLine = true)
            Text("留空使用当前图册本币价格。商定价只写入本单，可将面议 / 区间报价确认为具体金额。", style = MaterialTheme.typography.bodySmall)
            error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        }
    }, confirmButton = { TextButton(enabled = !busy, onClick = {
        try {
            val quantity = qty.toIntOrNull()?.takeIf { it in 1..OfflineQuoteRules.MAX_QTY } ?: error("请输入有效的正整数数量")
            onAdd(if (lump) null else variant, quantity, OfflineQuoteRules.parseAmount(amount))
        } catch (e: Exception) { error = e.message }
    }) { Text("添加") } }, dismissButton = { TextButton(enabled = !busy, onClick = onDismiss) { Text("取消") } })
}

@Composable
private fun QuoteAmountDialog(title: String, quantity: Int, agreed: Long?, hint: String, onDismiss: () -> Unit, onSave: (Int, Long?) -> Unit) {
    var qty by remember { mutableStateOf(quantity.toString()) }
    var amount by remember { mutableStateOf(agreed?.let { BigDecimal.valueOf(it, 2).toPlainString() }.orEmpty()) }
    var error by remember { mutableStateOf<String?>(null) }
    AlertDialog(onDismissRequest = onDismiss, title = { Text(title) }, text = {
        Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(qty, { qty = it }, label = { Text("数量") }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), singleLine = true)
            OutlinedTextField(amount, { amount = it }, label = { Text("商定单价（可留空）") }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), singleLine = true)
            Text(hint, style = MaterialTheme.typography.bodySmall)
            error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        }
    }, confirmButton = { TextButton(onClick = {
        try {
            val q = qty.toIntOrNull()?.takeIf { it in 1..OfflineQuoteRules.MAX_QTY } ?: error("请输入有效的正整数数量")
            onSave(q, OfflineQuoteRules.parseAmount(amount))
        } catch (e: Exception) { error = e.message }
    }) { Text("保存") } }, dismissButton = { TextButton(onClick = onDismiss) { Text("取消") } })
}
