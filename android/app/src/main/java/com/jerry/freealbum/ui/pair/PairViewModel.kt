package com.jerry.freealbum.ui.pair

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.jerry.freealbum.core.AppError
import com.jerry.freealbum.data.repository.AlbumRepository
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

sealed interface PairUiState {
    data object Idle : PairUiState
    /**
     * [stepKey] 与 [stepArgs] 是语言键而不是成品文案：
     * 连接过程中用户仍可能切换语言，存死了中文就换不回来。
     */
    data class Pairing(
        val stepKey: String,
        val stepArgs: List<String> = emptyList(),
    ) : PairUiState
    data class Done(val serverName: String) : PairUiState
    data class Error(val error: AppError) : PairUiState
}

class PairViewModel(private val repo: AlbumRepository) : ViewModel() {

    private val _state = MutableStateFlow<PairUiState>(PairUiState.Idle)
    val state: StateFlow<PairUiState> = _state.asStateFlow()
    private var lastPayload: String? = null
    private var pairingJob: kotlinx.coroutines.Job? = null
    fun retry(onSuccess: () -> Unit) { lastPayload?.let { pair(it, onSuccess) } }
    fun cancel() {
        pairingJob?.cancel()
        _state.value = PairUiState.Idle
    }

    fun pair(payload: String, onSuccess: () -> Unit) {
        if (_state.value is PairUiState.Pairing) return
        lastPayload = payload
        // Build.MODEL 是平台保证非空的 String，但个别定制 ROM 会给出空串，
        // 所以只对空串兜底，不需要处理 null（写 ?. 会被编译器警告）。
        val model = android.os.Build.MODEL.orEmpty().trim()
        // 设备名为空时退回 "Android"：这是平台名而非界面文案，
        // 六种语言里都写作 Android，不需要翻译。
        // 原来在这里拼「Android 设备」，会让俄语用户在电脑端
        // 的设备列表里看到一串中文。
        val deviceName = (model.ifEmpty { "Android" }).take(40)

        pairingJob = viewModelScope.launch {
            _state.value = PairUiState.Pairing("pair.connecting")
            val result = repo.pair(payload, deviceName)

            result.onSuccess { info ->
                _state.value = PairUiState.Pairing(
                    "pair.fetching",
                    listOf(info.serverName),
                )
                // 配对成功即探一次版本，让用户立刻知道有没有画册可下。
                //
                // **必须接住异常**：checkManifest 内部已把网络类错误翻成
                // SyncOutcome.Failed 返回，但数据库异常（磁盘满、库文件损坏）
                // 仍会往上抛。这里不接住的话，整个 launch 会崩，
                // 下面的 Done 与 onSuccess() 都不会执行 ——
                // 用户明明已经配对成功（令牌已落库），却永远停在
                // 「正在获取画册信息…」这一屏，重进 APP 也不会自动跳转。
                // 探活失败不该否定「配对成功」这个事实。
                runCatching { kotlinx.coroutines.withTimeoutOrNull(8_000) { repo.checkManifest() } }
                    .onFailure { com.jerry.freealbum.core.Logs.w("配对后探测画册失败", it) }
                _state.value = PairUiState.Done(info.serverName)
                onSuccess()
            }.onFailure { t ->
                // pair() 内部已把所有异常归一到 AppError；
                // 这里仍留兜底，避免将来新增异常类型时界面拿到一个空白提示。
                _state.value = PairUiState.Error(
                    t as? AppError ?: AppError.Network("error.connect_failed")
                )
            }
        }
    }

    fun reportPermissionDenied() {
        _state.value = PairUiState.Error(
            AppError.Network("pair.no_camera")
        )
    }

    /**
     * 手动连接：用「地址 + 配对码」代替扫码。
     *
     * 为什么必须有这条路：二维码印在屏幕上，扫码失败的真实原因非常多 ——
     * 屏幕反光、缩放导致模块粘连、相机对焦在暗光下反复拉风箱、
     * 手机摄像头有油污。这些都不是代码能修的，但用户此刻就想连上。
     *
     * 桌面端二维码下方始终显示 8 位配对码，本来就是为这条路准备的。
     * 所以这里把它拼成与二维码**完全相同**的 JSON 再走同一套配对流程 ——
     * 不另写一条分支，避免「扫码能连、手输连不上」这种分裂。
     */
    fun pairManual(host: String, portText: String, token: String, onSuccess: () -> Unit) {
        if (_state.value is PairUiState.Pairing) return

        val h = host.trim()
        val port = portText.trim().toIntOrNull()
        val t = token.trim()

        // 先把明显的输入错误就地挡掉，给出具体是哪个字段不对 ——
        // 直接扔给 NetworkGuard 只会得到一句「这个二维码不是画册服务的」，
        // 而用户明明是手输的，那句话对他毫无帮助。
        val invalid = when {
            h.isEmpty() -> "pair.manual_host"
            port == null || port !in 1..65535 -> "pair.manual_port"
            t.isEmpty() -> "pair.manual_token"
            else -> null
        }
        if (invalid != null) {
            _state.value = PairUiState.Error(AppError.Network(invalid))
            return
        }

        // 与 sync_server.pair_payload() 同样的字段与顺序。
        // n 留空：电脑名只用于界面显示，配对成功后服务端会回真实的那个。
        val payload = kotlinx.serialization.json.Json.encodeToString(
            com.jerry.freealbum.data.remote.PairPayload.serializer(),
            com.jerry.freealbum.data.remote.PairPayload(h = h, p = requireNotNull(port), t = t),
        )
        pair(payload, onSuccess)
    }

    /** 用户主动退出扫码：回到空闲，不展示错误（这不属于失败）。 */
    fun reportScanCancelled() {
        if (_state.value !is PairUiState.Pairing) _state.value = PairUiState.Idle
    }

    companion object {
        fun factory(repo: AlbumRepository) = object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T =
                PairViewModel(repo) as T
        }
    }
}
