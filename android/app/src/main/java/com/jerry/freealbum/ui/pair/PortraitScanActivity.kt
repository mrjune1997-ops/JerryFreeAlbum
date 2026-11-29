package com.jerry.freealbum.ui.pair

import android.app.Activity
import android.content.Intent
import android.content.pm.ActivityInfo
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.FlashOff
import androidx.compose.material.icons.filled.FlashOn
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.google.zxing.BarcodeFormat
import com.google.zxing.ResultPoint
import com.jerry.freealbum.FreeAlbumApp
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.ui.theme.FreeAlbumTheme
import com.journeyapps.barcodescanner.BarcodeCallback
import com.journeyapps.barcodescanner.BarcodeResult
import com.journeyapps.barcodescanner.DecoratedBarcodeView
import com.journeyapps.barcodescanner.DefaultDecoderFactory
import com.journeyapps.barcodescanner.camera.CameraConfigurationUtils
import com.journeyapps.barcodescanner.camera.CameraSettings

/**
 * 竖屏扫码页。
 *
 * 为什么自建而不是用库的 CaptureActivity
 * -------------------------------------
 * `com.journeyapps:zxing-android-embedded:4.3.0` 的 aar 里，`CaptureActivity`
 * 被硬编码成 `android:screenOrientation="sensorLandscape"`。
 * 因此 `ScanOptions.setOrientationLocked(true)` 只能「锁定当前方向」，
 * 而当前方向已经是横屏 —— 这条路上无论怎么配都是横屏。
 *
 * 本页在 manifest 里声明 `portrait`，并在 onCreate 里再锁一次
 * （部分 ROM 会忽略 manifest 的方向声明，运行时锁更稳）。
 *
 * 三个交互
 * --------
 * 1. 返回键：左上角固定位置，不依赖系统手势 —— 展会现场有人用的是
 *    三键导航，也有人开着手势导航，给一个确定的出口最省心。
 * 2. 点击屏幕对焦：连续把焦点推到无穷远再拉回 AUTO，强制相机驱动
 *    重启一次对焦循环。只设 AUTO 是不够的 —— 当前模式已经是 AUTO 时，
 *    setParameters 不会触发新的对焦。
 * 3. 补光：暗光环境（展馆常见）下二维码对比度不足，补光比调曝光有效。
 *
 * 结果协议
 * --------
 * `EXTRA_RESULT` 带回二维码原文；用户取消时 `RESULT_CANCELED`，
 * 由 [PortraitScanContract] 翻译成 null。
 */
class PortraitScanActivity : ComponentActivity() {

    companion object {
        const val EXTRA_PROMPT = "com.jerry.freealbum.extra.SCAN_PROMPT"
        const val EXTRA_RESULT = "com.jerry.freealbum.extra.SCAN_RESULT"

        /**
         * 识别成功到关页之间的停顿。
         *
         * 不能立刻 finish：取景器刚闪一下就被关掉，用户会怀疑「到底扫上没有」。
         * 给 180ms 让激光框和震动反馈落地，主观上才算「确认了」。
         */
        private const val FINISH_DELAY_MS = 180L
    }

    private var barcodeView: DecoratedBarcodeView? = null
    private val mainHandler = Handler(Looper.getMainLooper())

    /** 只接受第一个结果。单次解码下正常只会回调一次，但相机帧率抖动时可能重入。 */
    @Volatile
    private var handled = false

    /** 相机打开失败时的提示（null 表示正常）。 */
    private var cameraError by mutableStateOf<String?>(null)

    private var torchOn by mutableStateOf(false)

    /**
     * 由相机状态监听回调进来。
     *
     * 单独开一个方法而不是在 Composable 里直接写 mutableStateOf：
     * 相机错误回调在非主线程的相机线程上，
     * 而写 Compose 的 MutableState 必须在主线程 —— 不切线程会偶发
     * "Reading a state that was created after the snapshot was taken" 一类异常。
     */
    internal fun setCameraError(message: String) {
        mainHandler.post { cameraError = message }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // manifest 已声明 portrait；这里再锁一次，防止个别 ROM 忽略静态声明。
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_PORTRAIT

        val prompt = intent.getStringExtra(EXTRA_PROMPT).orEmpty()
        val app = application as FreeAlbumApp
        val locale = app.container.localeController

        setContent {
            val strings by locale.strings.collectAsStateWithLifecycle()

            FreeAlbumTheme {
                CompositionLocalProvider(LocalStrings provides strings) {
                    ScanScreen(
                        prompt = prompt,
                        strings = strings,
                        errorText = cameraError,
                        torchOn = torchOn,
                        onBack = { finish() },
                        onTapToFocus = { requestFocus() },
                        onToggleTorch = { toggleTorch() },
                        onViewReady = { view ->
                            barcodeView = view
                            view.decodeSingle(resultCallback)
                            view.resume()
                        },
                    )
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        // 从后台回来（接过电话、切过应用）必须重新开相机。
        // 用 null 判断而不是 lateinit：AndroidView 的 factory 可能还没跑。
        barcodeView?.resume()
    }

    override fun onPause() {
        // 先暂停再交给 super：相机是独占资源，
        // 不释放的话回到前台时可能拿到「相机被占用」的假故障。
        barcodeView?.pause()
        super.onPause()
    }

    override fun onDestroy() {
        mainHandler.removeCallbacksAndMessages(null)
        barcodeView = null
        super.onDestroy()
    }

    // ------------------------------------------------------------------ 解码

    private val resultCallback = object : BarcodeCallback {

        override fun barcodeResult(result: BarcodeResult) {
            val text = result.text
            if (handled || text.isNullOrBlank()) return
            handled = true

            // 立刻停解码：让用户看到取景框定住，同时避免相机继续跑。
            barcodeView?.pause()

            mainHandler.postDelayed({
                if (isFinishing || isDestroyed) return@postDelayed
                setResult(
                    Activity.RESULT_OK,
                    Intent().putExtra(EXTRA_RESULT, text),
                )
                finish()
            }, FINISH_DELAY_MS)
        }

        override fun possibleResultPoints(points: List<ResultPoint>?) {
            // 把识别到的定位点交给取景器画出来 —— 这是「扫到了」的最直接反馈，
            // 尤其在二维码很小、用户不确定有没有对准的时候。
            val view = barcodeView ?: return
            val finder = view.viewFinder ?: return
            points?.forEach { finder.addPossibleResultPoint(it) }
        }
    }

    // ------------------------------------------------------------------ 对焦

    /**
     * 点击屏幕触发一次对焦。
     *
     * 两步走的原因：Android Camera1 的 `setParameters` 在「对焦模式没变」时
     * 通常不会重启自动对焦循环。所以先推到 INFINITY（释放当前锁定），
     * 再设回 AUTO —— 参数两次都变了，驱动一定会重新跑一轮 AF。
     *
     * 不支持 INFINITY 的设备上 `safeMode=true` 会保持原模式，
     * 此时退化为「设置中心对焦区域 + AUTO」，仍是社区通用做法。
     */
    private fun requestFocus() {
        val view = barcodeView ?: return

        view.changeCameraParameters { params ->
            runCatching {
                CameraConfigurationUtils.setFocus(params, CameraSettings.FocusMode.INFINITY, true)
            }
            params
        }

        view.changeCameraParameters { params ->
            runCatching {
                // 中心区域优先对焦：二维码一般就在取景框正中。
                CameraConfigurationUtils.setFocusArea(params)
                CameraConfigurationUtils.setFocus(params, CameraSettings.FocusMode.AUTO, true)
            }
            params
        }
    }

    private fun toggleTorch() {
        val view = barcodeView ?: return
        torchOn = !torchOn
        runCatching {
            if (torchOn) view.setTorchOn() else view.setTorchOff()
        }.onFailure {
            // 没有闪光灯的机型会抛异常。回滚开关状态，
            // 否则按钮会一直显示「已开」而实际没有光。
            torchOn = false
        }
    }
}

// ---------------------------------------------------------------------- UI

/**
 * 取景界面。
 *
 * 层次：相机预览（底层）→ 半透明遮罩与取景框（库自带的 ViewfinderView）→
 * 本层的按钮与提示。按钮都在安全区内，避免被刘海或手势条压住。
 */
@Composable
private fun ScanScreen(
    prompt: String,
    strings: com.jerry.freealbum.core.Strings,
    errorText: String?,
    torchOn: Boolean,
    onBack: () -> Unit,
    onTapToFocus: () -> Unit,
    onToggleTorch: () -> Unit,
    onViewReady: (DecoratedBarcodeView) -> Unit,
) {
    val context = LocalContext.current

    // 相机错误回调发生在相机线程，且可能在切语言之后才触发。
    // 用 rememberUpdatedState 把「最新的字符串表」递进 factory 闭包：
    // factory 只会跑一次，直接捕获 strings 会永远停留在首次组合的语言。
    val latestStrings by rememberUpdatedState(strings)

    Box(Modifier.fillMaxSize().background(Color.Black)) {

        // ---------- 相机预览 ----------
        AndroidView(
            modifier = Modifier.fillMaxSize(),
            factory = { ctx ->
                DecoratedBarcodeView(ctx).apply {
                    // 只认二维码：现场也贴着一堆条形码和公众号码，
                    // 放开全部格式只会让「扫到别人的码」变成常态。
                    decoderFactory = DefaultDecoderFactory(listOf(BarcodeFormat.QR_CODE))
                    // 库自带的底部提示是英文且不可翻译，清空后用自己的。
                    setStatusText("")
                    // 连续对焦关掉，改由点击触发：持续对焦在暗光下会
                    // 反复拉风箱，预览画面一直在抖，反而更难对准。
                    cameraSettings = CameraSettings().apply {
                        isAutoFocusEnabled = true
                        isContinuousFocusEnabled = false
                        isBarcodeSceneModeEnabled = true
                        focusMode = CameraSettings.FocusMode.AUTO
                    }
                    barcodeView.addStateListener(object :
                        com.journeyapps.barcodescanner.CameraPreview.StateListener {
                        override fun previewSized() = Unit
                        override fun previewStarted() = Unit
                        override fun previewStopped() = Unit
                        override fun cameraClosed() = Unit
                        override fun cameraError(e: Exception) {
                            // 相机被别的应用占用（微信视频、相机 App 没退干净）
                            // 是现场最常见的失败，必须给出可执行的提示。
                            (ctx as? PortraitScanActivity)?.setCameraError(
                                latestStrings["scan.no_camera"]
                            )
                        }
                    })
                    onViewReady(this)
                }
            },
        )

        // ---------- 点击对焦层 ----------
        //
        // 铺满全屏、放在按钮之下。用 clickable 而不是 pointerInput：
        // clickable 自带无障碍语义与触摸反馈，且不会吃掉子元素的点击。
        Box(
            Modifier
                .fillMaxSize()
                .clickable(
                    // 关掉水波纹：全屏水波纹会盖住取景框，观感很差。
                    indication = null,
                    interactionSource = remember { androidx.compose.foundation.interaction.MutableInteractionSource() },
                ) { onTapToFocus() }
        )

        // ---------- 顶部：返回 ----------
        Row(
            Modifier
                .fillMaxWidth()
                .windowInsetsPadding(WindowInsets.safeDrawing)
                .padding(horizontal = 8.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(
                onClick = onBack,
                modifier = Modifier
                    .size(42.dp)
                    .clip(CircleShape)
                    .background(Color.Black.copy(alpha = 0.45f)),
            ) {
                Icon(
                    Icons.AutoMirrored.Filled.ArrowBack,
                    contentDescription = strings["action.back"],
                    tint = Color.White,
                )
            }
        }

        // ---------- 底部：提示 + 补光 ----------
        Column(
            Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .windowInsetsPadding(WindowInsets.safeDrawing)
                .padding(bottom = 34.dp, start = 24.dp, end = 24.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            if (errorText != null) {
                // 相机打不开时，除了提示还要给一条出路：
                // 这里只能返回，但至少用户知道该去关掉别的应用再来。
                Text(
                    text = errorText,
                    style = MaterialTheme.typography.bodyMedium,
                    color = Color.White,
                    textAlign = TextAlign.Center,
                    modifier = Modifier
                        .clip(RoundedCornerShape(14.dp))
                        .background(Color(0xCCB3261E))
                        .padding(horizontal = 16.dp, vertical = 12.dp),
                )
                Spacer(Modifier.height(16.dp))
            }

            // 主提示：扫什么
            if (prompt.isNotBlank()) {
                Text(
                    text = prompt,
                    style = MaterialTheme.typography.titleMedium,
                    color = Color.White,
                    fontWeight = FontWeight.Medium,
                    textAlign = TextAlign.Center,
                    modifier = Modifier
                        .clip(RoundedCornerShape(50))
                        .background(Color.Black.copy(alpha = 0.52f))
                        .padding(horizontal = 18.dp, vertical = 9.dp),
                )
                Spacer(Modifier.height(10.dp))
            }

            // 次提示：怎么对焦。这是本次新增的能力，不写出来没人会去点屏幕。
            Text(
                text = strings["scan.focus_hint"],
                style = MaterialTheme.typography.labelMedium,
                color = Color.White.copy(alpha = 0.78f),
                textAlign = TextAlign.Center,
                modifier = Modifier
                    .clip(RoundedCornerShape(50))
                    .background(Color.Black.copy(alpha = 0.34f))
                    .padding(horizontal = 14.dp, vertical = 6.dp),
            )

            Spacer(Modifier.height(18.dp))

            // 补光
            Row(
                modifier = Modifier
                    .clip(RoundedCornerShape(50))
                    .background(Color.Black.copy(alpha = 0.45f))
                    .border(0.75.dp, Color.White.copy(alpha = 0.22f), RoundedCornerShape(50))
                    .clickable { onToggleTorch() }
                    .padding(horizontal = 16.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.Center,
            ) {
                Icon(
                    if (torchOn) Icons.Filled.FlashOn else Icons.Filled.FlashOff,
                    contentDescription = null,
                    tint = if (torchOn) Color(0xFFFFD54F) else Color.White.copy(alpha = 0.8f),
                    modifier = Modifier.size(18.dp),
                )
                Spacer(Modifier.width(7.dp))
                Text(
                    text = strings[if (torchOn) "scan.torch_off" else "scan.torch_on"],
                    style = MaterialTheme.typography.labelMedium,
                    color = Color.White,
                )
            }
        }
    }
}
