package com.jerry.freealbum.ui.catalogue

import com.jerry.freealbum.ui.common.SafeAlertDialog as AlertDialog

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.jerry.freealbum.BuildConfig
import com.jerry.freealbum.FreeAlbumApp
import com.jerry.freealbum.data.catalogue.PendingPrices
import com.jerry.freealbum.ui.share.ShareProfileStore
import com.jerry.freealbum.ui.share.SharePublicInfo
import kotlinx.coroutines.launch
import java.io.File

@Composable
fun CatalogueSettings(onBack: () -> Unit, onBrowse: () -> Unit, onOfflineQuotes: () -> Unit) {
    val context=LocalContext.current;val app=context.applicationContext as FreeAlbumApp
    val store=app.container.catalogue;val scope=rememberCoroutineScope()
    val enabled by store.editing.collectAsStateWithLifecycle()
    val imports by remember(store){store.imports}.collectAsStateWithLifecycle(emptyList())
    val albums by remember(app){app.container.repository.observeAlbums()}.collectAsStateWithLifecycle(emptyList())
    val metadata by remember(app){app.container.database.catalogueDao().allMetadata()}.collectAsStateWithLifecycle(emptyList())
    val dirty by remember(app){app.container.database.catalogueDao().dirtyTotal()}.collectAsStateWithLifecycle(0)
    val paired by app.container.repository.pairing.collectAsStateWithLifecycle()
    val devicePrefs = remember(context) { context.getSharedPreferences("device_note", Context.MODE_PRIVATE) }
    var deviceNote by remember { mutableStateOf(devicePrefs.getString("name", android.os.Build.MODEL).orEmpty()) }
    val shareStore = remember(context) { ShareProfileStore(context) }
    var shareInfo by remember { mutableStateOf(shareStore.load()) }
    fun updateShare(transform: (SharePublicInfo) -> SharePublicInfo) {
        shareInfo = transform(shareInfo)
        shareStore.save(shareInfo)
    }
    var busy by remember {mutableStateOf(false)}
    var message by remember {mutableStateOf<String?>(null)}
    var pendingUri by remember {mutableStateOf<Uri?>(null)}
    var pendingCount by remember {mutableIntStateOf(0)}
    var report by remember {mutableStateOf<Pair<Int,File>?>(null)}
    var sentAlbum by remember {mutableStateOf<Int?>(null)}
    fun importFile(uri: Uri, discard: Boolean = false) {
        scope.launch {
            busy=true
            try {
                val info=store.importUri(uri,discard)
                message="导入完成：${info.productCount} 款，缺少 ${info.missingImages} 张图片。"
                pendingUri=null
            } catch(e:kotlinx.coroutines.CancellationException){throw e}
            catch(e:PendingPrices){pendingUri=uri;pendingCount=e.count}
            catch(e:Exception){message=e.message ?: "导入失败，原画册已保留"}
            finally {busy=false}
        }
    }
    val picker=rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) {uri->
        if(uri!=null) {runCatching {context.contentResolver.takePersistableUriPermission(uri,Intent.FLAG_GRANT_READ_URI_PERMISSION)};importFile(uri)}
    }
    val saveReport=rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/zip")) {uri->
        val current=report
        if(uri!=null && current!=null) scope.launch {
            busy=true
            try {kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                context.contentResolver.openOutputStream(uri,"wt")?.use {out->current.second.inputStream().use {it.copyTo(out)}} ?: error("无法保存回传包")
            };sentAlbum=current.first;message="已保存回传包。发送并在电脑合并后，再点「确认已发送」。"}
            catch(e:kotlinx.coroutines.CancellationException){throw e}
            catch(e:Exception){message=e.message}
            finally{busy=false}
        }
    }
    val saveJson=rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/json")) {uri->
        val current=report
        if(uri!=null && current!=null) scope.launch {
            busy=true
            try {kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                java.util.zip.ZipFile(current.second).use {zip->
                    context.contentResolver.openOutputStream(uri,"wt")?.use {out->zip.getInputStream(zip.getEntry("price_report.json")).use {it.copyTo(out)}} ?: error("无法保存报告")
                }
            };sentAlbum=current.first;message="price_report.json 已保存，可在电脑端「导入价格报告」中选择。"}
            catch(e:kotlinx.coroutines.CancellationException){throw e}
            catch(e:Exception){message=e.message}
            finally {busy=false}
        }
    }
    Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(20.dp),verticalArrangement=Arrangement.spacedBy(12.dp)) {
        Row(verticalAlignment=Alignment.CenterVertically) {TextButton(onClick=onBack){Text("返回")};Text("图册与价格设置",style=MaterialTheme.typography.titleLarge)}
        Text("APP v${BuildConfig.VERSION_NAME}",style=MaterialTheme.typography.titleMedium)
        paired?.let { target ->
            Card(Modifier.fillMaxWidth()) { Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("已配对：${target.serverName}", style = MaterialTheme.typography.titleSmall)
                Text("${target.host}:${target.port}", style = MaterialTheme.typography.bodySmall)
                OutlinedTextField(deviceNote, { deviceNote = it.take(40) }, label = { Text("本手机在电脑端的名称备注") }, modifier = Modifier.fillMaxWidth(), singleLine = true)
                OutlinedButton(enabled = !busy && deviceNote.isNotBlank(), onClick = { scope.launch {
                    busy = true
                    try {
                        check(app.container.api.capabilities().deviceRename) { "请更新配套桌面版后再修改设备备注" }
                        check(app.container.api.renameDevice(deviceNote.trim()).ok) { "电脑未保存设备备注" }
                        devicePrefs.edit().putString("name", deviceNote.trim()).apply()
                        message = "设备备注已同步到电脑"
                    } catch (e: kotlinx.coroutines.CancellationException) { throw e }
                    catch (e: Exception) { message = e.message ?: "保存失败，请检查电脑连接" }
                    finally { busy = false }
                } }) { Text("保存设备备注到电脑") }
            } }
        }
        Text("作者：潘俊杰 ｜ 1172972274")
        Text("邮箱：jerrypaul@qq.com")
        Text("许可：仅限非商业使用，商用需买断授权")
        TextButton(onClick={
            val text="APP v${BuildConfig.VERSION_NAME}\n作者：潘俊杰 ｜ 1172972274\n邮箱：jerrypaul@qq.com\n许可：仅限非商业使用，商用需买断授权\n"+imports.joinToString("\n") {"图册数据 ${it.importedAt} · ${it.productCount} 款（来源：${it.author}）\n基准：${it.importId}"}
            (context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText("版本信息",text));message="已复制版本信息"
        }) {Text("复制版本信息")}
        HorizontalDivider()
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("分享资料", style = MaterialTheme.typography.titleMedium)
                Text("这些资料只保存在手机，用于产品分享图、多个产品长图和 PI。每次分享前仍可单独选择公开项目。", style = MaterialTheme.typography.bodySmall)
                ShareSettingField("我的姓名", shareInfo.sellerName) { value -> updateShare { it.copy(sellerName = value) } }
                ShareSettingField("职位", shareInfo.sellerTitle) { value -> updateShare { it.copy(sellerTitle = value) } }
                ShareSettingField("公司名称", shareInfo.sellerCompany) { value -> updateShare { it.copy(sellerCompany = value) } }
                ShareSettingField("电话", shareInfo.sellerPhone) { value -> updateShare { it.copy(sellerPhone = value) } }
                ShareSettingField("WhatsApp", shareInfo.sellerWhatsapp) { value -> updateShare { it.copy(sellerWhatsapp = value) } }
                ShareSettingField("邮箱", shareInfo.sellerEmail) { value -> updateShare { it.copy(sellerEmail = value) } }
                ShareSettingField("地址", shareInfo.sellerAddress, minLines = 2) { value -> updateShare { it.copy(sellerAddress = value) } }
                ShareSettingField("付款方式", shareInfo.paymentTerms, minLines = 2) { value -> updateShare { it.copy(paymentTerms = value) } }
                ShareSettingField("交期", shareInfo.leadTime) { value -> updateShare { it.copy(leadTime = value) } }
                ShareSettingField("报价有效期", shareInfo.validity) { value -> updateShare { it.copy(validity = value) } }
                ShareSettingField("开户行", shareInfo.bankName) { value -> updateShare { it.copy(bankName = value) } }
                ShareSettingField("账户名", shareInfo.bankAccountName) { value -> updateShare { it.copy(bankAccountName = value) } }
                ShareSettingField("账号", shareInfo.bankAccount) { value -> updateShare { it.copy(bankAccount = value) } }
                ShareSettingField("SWIFT / BIC", shareInfo.bankSwift) { value -> updateShare { it.copy(bankSwift = value) } }
                ShareSettingSwitch("默认公开我的品牌 Logo", shareInfo.showSellerLogo) { value -> updateShare { it.copy(showSellerLogo = value) } }
                ShareSettingSwitch("默认公开客户 Logo", shareInfo.showCustomerLogo) { value -> updateShare { it.copy(showCustomerLogo = value) } }
                ShareSettingSwitch("默认公开我的个人信息", shareInfo.showSellerPersonal) { value -> updateShare { it.copy(showSellerPersonal = value, showSeller = value || it.showSellerCompany) } }
                ShareSettingSwitch("默认公开我的公司信息", shareInfo.showSellerCompany) { value -> updateShare { it.copy(showSellerCompany = value, showSeller = value || it.showSellerPersonal) } }
                ShareSettingSwitch("默认公开客户信息", shareInfo.showCustomer) { value -> updateShare { it.copy(showCustomer = value) } }
                ShareSettingSwitch("默认公开付款与交期", shareInfo.showPayment) { value -> updateShare { it.copy(showPayment = value) } }
                ShareSettingSwitch("默认公开银行资料", shareInfo.showBank) { value -> updateShare { it.copy(showBank = value) } }
            }
        }
        Button(enabled=!busy,onClick={picker.launch(arrayOf("*/*"))}){Text(if(busy) "处理中…" else "导入 .catalogue 图册")}
        Text("在电脑端导出新版图册包，通过文件传入手机。导入失败会保留原数据。",style=MaterialTheme.typography.bodySmall)
        OutlinedButton(onClick=onBrowse,enabled=!busy){Text("浏览本地图册")}
        OutlinedButton(onClick=onOfflineQuotes,enabled=!busy){Text("本机离线报价单 / PDF")}
        Row(verticalAlignment=Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {Text("允许手机端编辑");Text("仅价格与报价模式",style=MaterialTheme.typography.bodySmall)}
            Switch(enabled=!busy,checked=enabled,onCheckedChange=store::setEditing)
        }
        if(dirty>0) Text("$dirty 项价格改动未回传",color=MaterialTheme.colorScheme.primary)
        if(busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        imports.forEach {info->
            val album=albums.firstOrNull {it.id==info.albumId}
            Card(Modifier.fillMaxWidth()) {Column(Modifier.padding(16.dp),verticalArrangement=Arrangement.spacedBy(8.dp)) {
                Text(album?.name ?: "图册 ${info.albumId}",style=MaterialTheme.typography.titleMedium)
                Text("图册数据 ${info.importedAt.take(19)} · ${info.productCount} 款（来源：${info.author}）",style=MaterialTheme.typography.bodySmall)
                Text("缺图 ${info.missingImages} · 基准 ${info.importId.take(12)}",style=MaterialTheme.typography.bodySmall)
                metadata.firstOrNull {it.albumId==info.albumId}?.let { data ->
                    CatalogueIdentity(data)
                }
                if(enabled && info.schemaVersion==2 && album?.showPrice != false) {
                    Text("离线无法确认电脑是否已更新。若电脑重新导出过图册，此回传可能基于旧数据，合并前请核对。",style=MaterialTheme.typography.bodySmall)
                    Button(enabled=!busy,onClick={scope.launch {
                        busy=true
                        try {val file=store.exportPrices(info.albumId);report=info.albumId to file;saveReport.launch(file.name)}
                        catch(e:kotlinx.coroutines.CancellationException){throw e}
                        catch(e:Exception){message=e.message}
                        finally {busy=false}
                    }}){Text("回传价格改动")}
                    OutlinedButton(enabled=!busy,onClick={scope.launch {
                        busy=true
                        try {val file=store.exportPrices(info.albumId);report=info.albumId to file;saveJson.launch("price_report.json")}
                        catch(e:kotlinx.coroutines.CancellationException){throw e}
                        catch(e:Exception){message=e.message}
                        finally {busy=false}
                    }}){Text("另存 JSON 报告（供电脑导入）")}
                    if(sentAlbum==info.albumId) {
                        TextButton(onClick={val file=report?.second ?: return@TextButton
                            runCatching {
                                val uri=FileProvider.getUriForFile(context,"${context.packageName}.fileprovider",file)
                                context.startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).apply {type="application/zip";putExtra(Intent.EXTRA_STREAM,uri);addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)},"发送价格回传包"))
                            }.onFailure {message=it.message}
                        }){Text("分享回传包")}
                        TextButton(onClick={scope.launch {
                            try{store.confirmSent(info.albumId);sentAlbum=null;message="已确认。导出后继续修改的价格仍保留未回传标记。"}
                            catch(e:Exception){message=e.message}
                        }}){Text("确认已发送")}
                    }
                }
            }}
        }
        Spacer(Modifier.height(72.dp))
    }
    message?.let {AlertDialog(onDismissRequest={message=null},text={Text(it)},confirmButton={TextButton(onClick={message=null}){Text("知道了")}})}
    pendingUri?.let {uri->AlertDialog(onDismissRequest={pendingUri=null},title={Text("有 $pendingCount 项价格改动未回传")},text={Text("先回传可保留价格改动；放弃并更新会用新图册替换这些改动。")},
        confirmButton={TextButton(onClick={pendingUri=null}){Text("先回传")}},
        dismissButton={TextButton(onClick={pendingUri=null;importFile(uri,true)}){Text("放弃改动并更新")}})}
}

@Composable
private fun ShareSettingField(
    label: String,
    value: String,
    minLines: Int = 1,
    onValueChange: (String) -> Unit,
) {
    OutlinedTextField(
        value = value,
        onValueChange = onValueChange,
        label = { Text(label) },
        modifier = Modifier.fillMaxWidth(),
        singleLine = minLines == 1,
        minLines = minLines,
    )
}

@Composable
private fun ShareSettingSwitch(label: String, checked: Boolean, onCheckedChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, modifier = Modifier.weight(1f))
        Switch(checked = checked, onCheckedChange = onCheckedChange)
    }
}
