package com.jerry.freealbum.ui.pair

import com.jerry.freealbum.ui.common.SafeAlertDialog as AlertDialog

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.QrCodeScanner
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.jerry.freealbum.core.AppError
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.ui.common.LanguageSwitcher
import com.jerry.freealbum.ui.theme.BrandRed
import com.jerry.freealbum.ui.theme.glassBackdrop
import com.jerry.freealbum.ui.theme.isDarkNow
import com.jerry.freealbum.ui.theme.glassSurface
import com.jerry.freealbum.ui.theme.StateGrey
import kotlinx.coroutines.launch

/**
 * 首次使用页。
 *
 * 文档 §6.1 的设计约束：**首次使用不允许出现任何需要阅读的说明文字**。
 * 所以这里只有一个主按钮、一个次要入口、一行状态 ——
 * 销售看到三段话就会放弃。
 *
 * 配对失败时也只给一句话 + 下一步动作（文档 §8.1），
 * 不展示技术细节。
 */
@Composable
fun PairScreen(
    onPaired: () -> Unit,
    onBrowseSample: () -> Unit,
) {
    val context = LocalContext.current
    val app = context.applicationContext as com.jerry.freealbum.FreeAlbumApp
    val container = app.container
    val strings = LocalStrings.current
    val viewModel: PairViewModel = viewModel(
        factory = PairViewModel.factory(container.repository)
    )
    val state by viewModel.state.collectAsStateWithLifecycle()
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    var imageBusy by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(false) }
    var imageError by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf<String?>(null) }
    val qrPicker = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri != null) scope.launch {
            imageBusy = true
            imageError = null
            try {
                val payload = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                    val bounds = android.graphics.BitmapFactory.Options().apply { inJustDecodeBounds = true }
                    context.contentResolver.openInputStream(uri)?.use { android.graphics.BitmapFactory.decodeStream(it, null, bounds) }
                    val options = android.graphics.BitmapFactory.Options().apply {
                        inSampleSize = 1
                        while (maxOf(bounds.outWidth, bounds.outHeight) / inSampleSize > 2048) inSampleSize *= 2
                    }
                    val bitmap = context.contentResolver.openInputStream(uri)?.use { android.graphics.BitmapFactory.decodeStream(it, null, options) }
                        ?: error("无法读取图片")
                    try {
                        val pixels = IntArray(bitmap.width * bitmap.height)
                        bitmap.getPixels(pixels, 0, bitmap.width, 0, 0, bitmap.width, bitmap.height)
                        com.jerry.freealbum.core.PairingQr.decode(pixels, bitmap.width, bitmap.height)
                    } finally { bitmap.recycle() }
                }
                if (payload == null) imageError = "未识别到二维码，请选择电脑端连接页面的完整二维码截图。"
                else viewModel.pair(payload, onPaired)
            } catch (e: kotlinx.coroutines.CancellationException) { throw e }
            catch (e: Exception) { imageError = e.message ?: "读取二维码失败" }
            finally { imageBusy = false }
        }
    }
    val showManual = androidx.compose.runtime.remember {
        androidx.compose.runtime.mutableStateOf(false)
    }

    val scanLauncher = rememberLauncherForActivityResult(PortraitScanContract()) { payload ->
        // null = 用户自己退出了扫码页（按返回或手势返回）。
        // 这不能当失败处理：他可能是想改用「先看示例」，
        // 弹一句「连接失败」只会让人以为出了错。
        if (!payload.isNullOrBlank()) {
            viewModel.pair(payload, onPaired)
        } else {
            viewModel.reportScanCancelled()
        }
    }

    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            scanLauncher.launch(PortraitScanContract.Request(strings["pair.scan_hint"]))
        } else {
            viewModel.reportPermissionDenied()
        }
    }

    fun startScan() {
        val granted = ContextCompat.checkSelfPermission(
            context, Manifest.permission.CAMERA
        ) == PackageManager.PERMISSION_GRANTED
        if (granted) {
            scanLauncher.launch(PortraitScanContract.Request(strings["pair.scan_hint"]))
        } else {
            permissionLauncher.launch(Manifest.permission.CAMERA)
        }
    }

    Box(
        Modifier
            .fillMaxSize()
            .glassBackdrop(isDarkNow())
            .windowInsetsPadding(WindowInsets.safeDrawing)
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 28.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.Center,
        ) {
            // 品牌区：一个色块 + 应用名，克制到只需一秒扫过
            Box(
                Modifier
                    .size(72.dp)
                    .glassSurface(
                        shape = RoundedCornerShape(24.dp),
                        elevation = 10.dp,
                        tint = BrandRed.copy(alpha = 0.88f),
                    ),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    "JA",
                    color = Color.White,
                    style = MaterialTheme.typography.headlineMedium,
                    fontWeight = FontWeight.Bold,
                )
            }

            Spacer(Modifier.height(20.dp))
            Text(
                text = strings["app.name"],
                style = MaterialTheme.typography.headlineMedium,
                color = MaterialTheme.colorScheme.onBackground,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                text = strings["app.tagline"],
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            Spacer(Modifier.height(48.dp))

            when (val s = state) {
                is PairUiState.Idle, is PairUiState.Error -> {
                    Button(
                        enabled = !imageBusy,
                        onClick = { startScan() },
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min=58.dp),
                        shape = RoundedCornerShape(18.dp),
                    ) {
                        Icon(Icons.Filled.QrCodeScanner, null, Modifier.size(20.dp))
                        Spacer(Modifier.width(10.dp))
                        Text(strings["pair.scan"], style = MaterialTheme.typography.titleMedium)
                    }

                    if (s is PairUiState.Error) {
                        Spacer(Modifier.height(14.dp))
                        ErrorHint(s.error)
                        TextButton(onClick = { viewModel.retry(onPaired) }) { Text("重新连接") }
                    }
                    TextButton(enabled = !imageBusy, onClick = { qrPicker.launch("image/*") }) {
                        Text(if (imageBusy) "正在识别二维码…" else "从图片识别配对码")
                    }
                    imageError?.let { Text(it, color = MaterialTheme.colorScheme.error) }

                    // 手动连接入口。故意放在扫码失败提示之后：
                    // 扫码成功时它不该抢视线，扫码失败时它是唯一出路。
                    Spacer(Modifier.height(10.dp))
                    TextButton(onClick = { showManual.value = true }) {
                        Text(
                            strings["pair.manual"],
                            style = MaterialTheme.typography.labelLarge,
                            color = StateGrey,
                        )
                    }
                }

                is PairUiState.Pairing -> {
                    CircularProgressIndicator(
                        color = BrandRed,
                        modifier = Modifier.size(28.dp),
                        strokeWidth = 2.5.dp,
                    )
                    Spacer(Modifier.height(14.dp))
                    Text(
                        text = if (s.stepArgs.isEmpty()) strings[s.stepKey]
                        else strings.format(s.stepKey, *s.stepArgs.toTypedArray()),
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        textAlign = TextAlign.Center,
                    )
                    TextButton(onClick = viewModel::cancel) { Text(strings["action.cancel"]) }
                }

                is PairUiState.Done -> {
                    Text(
                        text = strings.format("pair.connected", s.serverName),
                        style = MaterialTheme.typography.titleMedium,
                        color = MaterialTheme.colorScheme.onBackground,
                    )
                }
            }

            Spacer(Modifier.height(18.dp))

            TextButton(
                onClick = {
                    // 「先看示例」必须真的能看到东西：
                    // 先灌入内置示例画册，再进列表页（文档 §6.1 第二入口）
                    //
                    // 用 rememberCoroutineScope 是**安全**的，但要清楚它的边界：
                    // 这个 scope 绑定在本页面，页面一销毁协程就被取消。
                    // 所以顺序必须是「先写完 → 再导航」，而 onBrowseSample()
                    // 内部会 popUpTo(PAIR){inclusive=true} 把本页销毁。
                    // 如果把 ensureSeeded 放到导航之后，它一定会被掐断，
                    // 用户进到列表页看到的是空画册。
                    scope.launch {
                        try {
                            com.jerry.freealbum.data.sample.SampleAlbum.ensureSeeded(
                                container.database.albumDao(),
                                container.database.syncDao(),
                            )
                        } catch (e: kotlinx.coroutines.CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            // 灌示例失败（极少见：磁盘满/库损坏）不能把用户
                            // 堵在这一屏。仍然放他进列表页 —— 那里有空态，
                            // 而且空态给了「重新检测」和「扫一扫」两个出口。
                            com.jerry.freealbum.core.Logs.e("灌入示例画册失败", e)
                        }
                        onBrowseSample()
                    }
                }
            ) {
                Text(
                    strings["pair.sample"],
                    style = MaterialTheme.typography.labelLarge,
                    color = StateGrey,
                )
            }

            Spacer(Modifier.height(24.dp))
            // 语言切换放在首屏的次要位置：首次使用就要能用，但不能抢主按钮的视线。
            LanguageSwitcher(controller = container.localeController)
        }
    }

    if (showManual.value) {
        ManualConnectDialog(
            strings = strings,
            onDismiss = { showManual.value = false },
            onConnect = { host, port, token ->
                showManual.value = false
                viewModel.pairManual(host, port, token, onPaired)
            },
        )
    }
}

/**
 * 手动连接对话框。
 *
 * 三个字段对应二维码里的 `h` / `p` / `t`。地址默认填电脑端界面显示的
 * IPv4（形如 192.168.0.102），端口默认 8899 —— 桌面端绝大多数情况就是这个，
 * 写死成默认值能省掉用户一次翻屏幕。
 *
 * 配对码是 16 位十六进制（桌面端 secrets.token_hex(8)），
 * 这里不限制长度只做字符集校验，将来服务端改长度也不用改 APP。
 */
@Composable
private fun ManualConnectDialog(
    strings: com.jerry.freealbum.core.Strings,
    onDismiss: () -> Unit,
    onConnect: (String, String, String) -> Unit,
) {
    var host by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
    var port by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("8899") }
    var token by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }

    com.jerry.freealbum.ui.common.SafeAlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(strings["pair.manual_title"]) },
        text = {
            Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState())) {
                androidx.compose.material3.Text(
                    text = strings["pair.manual_hint"],
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(12.dp))
                androidx.compose.material3.OutlinedTextField(
                    value = host,
                    onValueChange = { host = it.trim().take(40) },
                    singleLine = true,
                    label = { Text(strings["pair.manual_host"]) },
                    placeholder = { Text("192.168.0.102") },
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(14.dp),
                    keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(
                        keyboardType = androidx.compose.ui.text.input.KeyboardType.Uri,
                    ),
                )
                Spacer(Modifier.height(9.dp))
                androidx.compose.material3.OutlinedTextField(
                    value = port,
                    onValueChange = { port = it.filter { c -> c.isDigit() }.take(5) },
                    singleLine = true,
                    label = { Text(strings["pair.manual_port"]) },
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(14.dp),
                    keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(
                        keyboardType = androidx.compose.ui.text.input.KeyboardType.Number,
                    ),
                )
                Spacer(Modifier.height(9.dp))
                androidx.compose.material3.OutlinedTextField(
                    value = token,
                    onValueChange = { token = it.trim().take(64) },
                    singleLine = true,
                    label = { Text(strings["pair.manual_token"]) },
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(14.dp),
                )
            }
        },
        confirmButton = {
            TextButton(onClick = { onConnect(host, port, token) }) {
                Text(strings["pair.connect"])
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text(strings["action.cancel"]) }
        },
    )
}

/**
 * 错误提示。每条都必须带「下一步做什么」（文档 §8.1），
 * 所以不是单纯显示 message，而是 message + 一句可执行提示。
 */
@Composable
private fun ErrorHint(error: AppError) {
    val strings = LocalStrings.current
    Column(
        modifier = Modifier.fillMaxWidth(),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            text = error.text(strings),
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.error,
            textAlign = TextAlign.Center,
        )
        Spacer(Modifier.height(6.dp))
        Text(
            text = hintFor(error, strings),
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center,
        )
    }
}

/**
 * 「下一步做什么」。
 *
 * 每个分支都指向一个具体动作，而不是一句安慰。
 * 这些键与 [AppError] 的主文案分开维护：主文案说「发生了什么」，
 * 这里说「现在该做什么」，两者在译文里的措辞完全不同。
 */
private fun hintFor(error: AppError, strings: com.jerry.freealbum.core.Strings): String =
    when (error) {
        is AppError.Network -> strings["pair.hint"]
        AppError.NotSyncService -> strings["pair.regen_qr"]
        is AppError.VersionMismatch -> strings["pair.upgrade"]
        is AppError.Server -> strings["pair.regen_qr"]
        AppError.Unauthorized -> strings["pair.repair"]
        is AppError.DiskFull -> strings["banner.disk_full"]
    }
