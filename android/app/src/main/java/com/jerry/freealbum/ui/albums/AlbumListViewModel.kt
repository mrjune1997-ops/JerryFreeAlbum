package com.jerry.freealbum.ui.albums

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.jerry.freealbum.core.AppError
import com.jerry.freealbum.data.db.AlbumEntity
import com.jerry.freealbum.data.repository.AlbumRepository
import com.jerry.freealbum.domain.SyncOutcome
import com.jerry.freealbum.domain.SyncPhase
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch

/**
 * 一次性事件：不重复弹出的提示与询问。
 *
 * [Toast] 不存最终文案，只存「哪种结果」。原因是语言可以在运行时切换：
 * 若在这里就把中文拼好，用户切到英文后弹的仍是中文。
 * 解析推迟到界面层（[Toast.resolve]），那里才拿得到当前语言包。
 */
sealed interface AlbumListEvent {
    /** 有新版本，询问是否更新（文档 §7.3：不静默替换） */
    data class AskUpdate(val albumId: Int, val albumName: String, val revision: Int) :
        AlbumListEvent

    data class Toast(
        private val error: AppError? = null,
        private val key: String? = null,
        private val args: List<String> = emptyList(),
    ) : AlbumListEvent {

        /** 按当前语言取出要显示的文案。 */
        fun resolve(strings: com.jerry.freealbum.core.Strings): String = when {
            error != null -> error.text(strings)
            key != null -> if (args.isEmpty()) strings[key]
            else strings.format(key, *args.toTypedArray())
            else -> ""
        }

        companion object {
            /** 来自数据层的错误：自带语言键，交给 [AppError.text] 解析。 */
            fun of(error: AppError) = Toast(error = error)

            /** 纯界面提示：只给键，参数按需补。 */
            fun of(key: String, vararg args: String) =
                Toast(key = key, args = args.toList())
        }
    }
}

class AlbumListViewModel(
    private val repo: AlbumRepository,
    private val seedSample: suspend () -> Unit,
) : ViewModel() {

    val albums: StateFlow<List<AlbumEntity>> = repo.observeAlbums()
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    val phase: StateFlow<SyncPhase> = repo.syncPhase

    val pendingCount: StateFlow<Int> = repo.observePendingCount()
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), 0)

    private val _events = Channel<AlbumListEvent>(Channel.BUFFERED)
    val events: Flow<AlbumListEvent> = _events.receiveAsFlow()

    private val _refreshing = MutableStateFlow(false)
    val refreshing: StateFlow<Boolean> = _refreshing.asStateFlow()
    private val _deleting = MutableStateFlow<Set<Int>>(emptySet())
    val deleting = _deleting.asStateFlow()

    /** 冷启动探活（文档 §7.3：APP 冷启动拉 manifest，<2KB）。 */
    fun onStart() {
        // 未配对时不探活。
        //
        // 用户此刻可能刚在首屏点了「暂不连接，先看示例画册」——
        // 若仍然去打 manifest，必然拿到「尚未连接电脑，请先扫码配对」，
        // 然后弹一个弹窗把他刚做的选择否掉。用户明确说了先不连，
        // 就不要再问第二次。
        if (!repo.isPaired) return

        viewModelScope.launch {
            _refreshing.value = true
            val outcome = repo.checkManifest()
            _refreshing.value = false
            handleOutcome(outcome)
            // 顺手探一次能力：连上了但功能缺失，也要让用户知道原因。
            checkDesktopCaps()
        }
    }

    /** 下拉刷新：强制拉 manifest。 */
    fun refresh() {
        viewModelScope.launch {
            _refreshing.value = true
            val outcome = repo.checkManifest()
            _refreshing.value = false
            handleOutcome(outcome)
        }
    }

    private fun handleOutcome(outcome: SyncOutcome) {
        when (outcome) {
            is SyncOutcome.HasUpdate -> viewModelScope.launch {
                _events.send(
                    AlbumListEvent.AskUpdate(outcome.albumId, outcome.albumName, outcome.revision)
                )
            }
            is SyncOutcome.Failed -> viewModelScope.launch {
                _events.send(AlbumListEvent.Toast.of(outcome.error))
            }
            else -> Unit
        }
    }

    /** 用户确认后开始整册同步。 */
    fun startSync(albumId: Int, force: Boolean = true) {
        viewModelScope.launch {
            val outcome = repo.syncAlbum(albumId, force)
            when (outcome) {
                is SyncOutcome.Completed -> _events.send(AlbumListEvent.Toast.of("albums.sync_done"))
                is SyncOutcome.Failed -> _events.send(
                    AlbumListEvent.Toast.of(outcome.error)
                )
                SyncOutcome.Aborted -> _events.send(AlbumListEvent.Toast.of("albums.sync_paused_toast"))
                else -> Unit
            }
        }
    }

    /** 用户主动取消正在进行的同步（列表顶部「取消」）。 */
    fun cancelSync() {
        repo.cancelSync()
    }

    /** 删除手机上的本地副本；电脑端原始画册不受影响。 */
    fun deleteAlbum(albumId: Int) {
        if (albumId in _deleting.value) return
        _deleting.value = _deleting.value + albumId
        viewModelScope.launch {
            try {
                repo.clearAlbum(albumId)
                _events.send(AlbumListEvent.Toast.of("albums.delete_done"))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                _events.send(AlbumListEvent.Toast.of("albums.delete_failed", e.message ?: ""))
            } finally {
                _deleting.value = _deleting.value - albumId
            }
        }
    }

    fun resumeSync() {
        val p = phase.value
        val id = when (p) {
            is SyncPhase.Paused -> p.albumId
            is SyncPhase.Failed -> p.albumId
            else -> null
        }
        // albumId <= 0 表示这次失败发生在**探测列表阶段**（见
        // SyncEngine.checkManifest 的 catch），根本没有画册可续传。
        // 这种情况必须退回「重新探一次 manifest」，不能什么都不做 ——
        // 否则顶部那行写着「同步已暂停 · 点此继续」，用户点了毫无反应，
        // 正好是文档 §12 明令禁止的死胡同。
        if (id == null || id <= 0) {
            when {
                // 只有「令牌失效」没有别的出路，必须重新扫码。
                p is SyncPhase.Failed && p.error is AppError.Unauthorized -> {
                    viewModelScope.launch {
                        _events.send(AlbumListEvent.Toast.of(p.error))
                    }
                }
                // 其他探测失败：重探一次 manifest 就是正确的「继续」。
                repo.isPaired -> refresh()
                // 未配对时连重探都没意义，给一句能照着做的提示。
                else -> viewModelScope.launch {
                    val failed = (p as? SyncPhase.Failed)?.error
                    _events.send(
                        if (failed != null) AlbumListEvent.Toast.of(failed)
                        else AlbumListEvent.Toast.of("albums.need_repair")
                    )
                }
            }
            return
        }
        // 两种「继续」的语义并不相同：
        //
        //  · Paused（断网/用户取消）：真正的中断，本地 revision 还没推进，
        //    用 force=false 就够 —— 符合「续传」本意，也不会多做一次判断。
        //
        //  · Failed（下载失败、bundle 拉不下来、写库异常…）：用户点的是
        //    「重试」，必须 force=true。否则一旦本地 revision 因为某种
        //    边界情况已经等于远端值，syncAlbum 会立刻返回 UpToDate ——
        //    顶部那行的错误提示消失了、什么都没下载、什么都没提示，
        //    用户会认为这个按钮是坏的。强制重试的代价只是一次
        //    200KB 的 bundle，而 computeMissing 仍会跳过已下好的图。
        startSync(id, force = p is SyncPhase.Failed)
    }

    /** 进入示例画册：灌一次内置数据。 */
    fun useSample(onReady: () -> Unit) {
        viewModelScope.launch {
            try {
                seedSample()
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                // 灌示例失败必须让用户知道。
                // 原来是空实现 + 静默 catch（甚至连 catch 都没有）：
                // 磁盘满或库损坏时点「查看示例画册」毫无反应，
                // 而这一屏正是用户第一次接触 APP 的地方 ——
                // 点了没反应，他会直接卸载。
                com.jerry.freealbum.core.Logs.e("灌入示例画册失败", e)
                _events.send(
                    AlbumListEvent.Toast.of("albums.sample_failed")
                )
                return@launch
            }
            onReady()
        }
    }

    fun uploadPending() {
        viewModelScope.launch {
            val ok = repo.uploadPending()
            _events.send(AlbumListEvent.Toast.of(if (ok) "albums.upload_done" else "albums.upload_partial"))
        }
    }

    /**
     * 接收分享包：把电脑上已打包的 zip 取到手机「下载」目录。
     *
     * 全程给提示不只是礼貌：一个上百 MB 的包在展会现场 WiFi 下要几十秒，
     * 期间界面没有任何变化，用户会怀疑点了没反应而复点，
     * 结果是两个下载任务抢同一条带宽。
     */
    fun downloadPack(album: AlbumEntity) {
        if (_packBusy.value != 0) return
        viewModelScope.launch {
            _packBusy.value = album.id
            _events.send(AlbumListEvent.Toast.of("pack.downloading"))
            repo.downloadPack(album.id, album.name)
                .onSuccess { file ->
                    _events.send(
                        AlbumListEvent.Toast.of("pack.saved_to", file.name)
                    )
                }
                .onFailure { e ->
                    val err = e as? AppError ?: AppError.Network("pair.network", e)
                    _events.send(AlbumListEvent.Toast.of(err))
                }
            _packBusy.value = 0
        }
    }

    /** 正在下载哪一本的分享包。0 = 空闲。 */
    private val _packBusy = MutableStateFlow(0)
    val packBusy: StateFlow<Int> = _packBusy.asStateFlow()

    /**
     * 电脑端能力缺失提示。null = 电脑端版本足够新，不打扰用户。
     *
     * 这一条专门用来解决「功能静默缺失」：旧版电脑端不返回 pack、
     * 没有 selections 路由，APP 端不报错，只是那些入口不出现。
     * 用户看到的是「这个功能没做」，而不是「电脑端该升级了」。
     */
    private val _desktopOutdated = MutableStateFlow(false)
    val desktopOutdated: StateFlow<Boolean> = _desktopOutdated.asStateFlow()

    /** 探一次电脑端能力。只在已配对时才有意义。 */
    fun checkDesktopCaps() {
        if (!repo.isPaired) return
        viewModelScope.launch {
            val caps = runCatching { repo.desktopCapabilities() }.getOrNull() ?: return@launch
            _desktopOutdated.value = caps.outdated
        }
    }

    companion object {
        fun factory(
            repo: AlbumRepository,
            seedSample: suspend () -> Unit,
        ) = object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T =
                AlbumListViewModel(repo, seedSample) as T
        }
    }
}
