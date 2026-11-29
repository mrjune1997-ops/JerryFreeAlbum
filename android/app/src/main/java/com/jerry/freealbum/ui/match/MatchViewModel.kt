package com.jerry.freealbum.ui.match

import android.content.Context
import android.net.Uri
import androidx.core.content.FileProvider
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.jerry.freealbum.core.AppError
import com.jerry.freealbum.core.Logs
import com.jerry.freealbum.data.db.AlbumEntity
import com.jerry.freealbum.data.db.ImageEntity
import com.jerry.freealbum.data.db.ProductEntity
import com.jerry.freealbum.data.remote.MatchCandidate
import com.jerry.freealbum.data.repository.AlbumRepository
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.security.MessageDigest

sealed interface MatchUiState {

    /**
     * 初始化中：还在查「服务端支不支持识图」。
     *
     * 单独一个状态是必须的。原来初始值直接是
     * `Ready(false)`，而 false 的副标题是
     * 「当前未连接电脑，可按外观浏览挑选」——
     * 已配对的用户每次进识图页都会先看到这句话，
     * 几十毫秒后才变回「自动匹配出型号与报价」。
     * 用户读到的第一句就是「你没连电脑」，而事实相反。
     */
    data object Initializing : MatchUiState

    /** 初始态。matchAvailable 决定文案：能识别 vs 只能浏览。 */
    data class Ready(val matchAvailable: Boolean) : MatchUiState

    data object Uploading : MatchUiState

    data class Result(
        val candidates: List<MatchCandidate>,
        val productsById: Map<Int, ProductEntity>,
        val album: AlbumEntity?,
        val imageIndex: Map<Int, ImageEntity>,
        /** 用户点了「不对，换一个」后展示 Top5 供点选 */
        val showAlternatives: Boolean = false,
        val feedbackSaved: Boolean = false,
    ) : MatchUiState {
        fun imageOf(imageId: Int?): ImageEntity? = imageId?.let { imageIndex[it] }
        fun imageOfProduct(productId: Int): String? {
            val p = productsById[productId] ?: return null
            if (p.imageIds.isBlank()) return null
            val first = p.imageIds.split(',').firstNotNullOfOrNull {
                it.trim().toIntOrNull()?.let { id -> imageIndex[id] }
            } ?: return null
            return first.thumbPath.ifEmpty { first.localPath }.ifEmpty { null }
        }

        /**
         * 首图的 sha1，用作 Coil 内存缓存键。
         *
         * 图片文件按 imageId 命名，电脑端换图是**同名覆盖**、路径不变；
         * 缓存键不带内容版本的话，换图后手机上会一直显示旧图。
         */
        fun checksumOfProduct(productId: Int): String? {
            val p = productsById[productId] ?: return null
            if (p.imageIds.isBlank()) return null
            return p.imageIds.split(',').firstNotNullOfOrNull {
                it.trim().toIntOrNull()?.let { id -> imageIndex[id]?.checksum }
            }
        }
    }

    /** 未配对或服务端不支持识图：直接给「按外观浏览」。 */
    data class BrowseOnly(val products: List<ProductEntity>, val imageIndex: Map<Int, ImageEntity>) :
        MatchUiState {
        fun imageOfProduct(productId: Int): String? {
            val p = products.firstOrNull { it.id == productId } ?: return null
            if (p.imageIds.isBlank()) return null
            val first = p.imageIds.split(',').firstNotNullOfOrNull {
                it.trim().toIntOrNull()?.let { id -> imageIndex[id] }
            } ?: return null
            return first.thumbPath.ifEmpty { first.localPath }.ifEmpty { null }
        }

        fun checksumOfProduct(productId: Int): String? {
            val p = products.firstOrNull { it.id == productId } ?: return null
            if (p.imageIds.isBlank()) return null
            return p.imageIds.split(',').firstNotNullOfOrNull {
                it.trim().toIntOrNull()?.let { id -> imageIndex[id]?.checksum }
            }
        }
    }

    /**
     * 失败态。
     *
     * [canShoot] 区分两种截然不同的失败：
     *  · true  —— 拍照/识别环节的问题（没权限、识别失败）。「再试一次」
     *             就是重新拍一张，是正确出口。
     *  · false —— 本地数据读不出来（库损坏、磁盘满）。这时候相机本身
     *             是好的，点「再试一次」只会让用户重新拍一张、再等一次
     *             上传，然后得到同样的结果。正确的出口是「返回」。
     *             把这两种混成一个「再试一次」，等于给了个假按钮。
     */
    /**
     * [messageKey] 存语言键而不是成品文案：错误产生时界面可能正被
     * 切换到另一种语言，存死了中文就再也变不回来。
     */
    data class Error(val messageKey: String, val canShoot: Boolean = true) : MatchUiState
}

class MatchViewModel(
    private val repo: AlbumRepository,
    private val albumId: Int,
    private val context: Context,
) : ViewModel() {

    private val _state = MutableStateFlow<MatchUiState>(MatchUiState.Initializing)
    val state: StateFlow<MatchUiState> = _state.asStateFlow()

    /**
     * 手机端手动录入的汇率。
     *
     * 识图结果页也会报价，所以这里必须跟画册页用同一份汇率 ——
     * 否则用户先改了汇率、再来识图，看到的是两个价，
     * 现场就只能靠嘴圆了。
     */
    val rate: StateFlow<com.jerry.freealbum.core.RateQuote?> =
        repo.observeRateOverride(albumId)
            .map { e ->
                e?.let {
                    com.jerry.freealbum.core.RateQuote.fromPer100(
                        it.targetCurrency, it.ratePer100,
                    )
                }
            }
            .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), null)

    private var photoFile: File? = null
    private var photoSha1: String = ""
    private var album: AlbumEntity? = null
    private var imageIndex: Map<Int, ImageEntity> = emptyMap()
    private var productsById: Map<Int, ProductEntity> = emptyMap()
    private var allProducts: List<ProductEntity> = emptyList()

    init {
        viewModelScope.launch {
            // 整个初始化包一层：里面三次库查询 + 最多两次网络探测，
            // 任何一步抛异常（库损坏、磁盘满、Room 表缺失）
            // 都会让协程默默结束，而 _state 仍停在 Initializing ——
            // 界面永远是一个转圈。这里必须先保证能脱离那个状态。
            try {
                album = repo.album(albumId)
                allProducts = loadProductsOnce()
                productsById = allProducts.associateBy { it.id }
                imageIndex = repo.snapshotImageIndex(albumId)

                val available = if (repo.isPaired) {
                    runCatching { repo.matchAvailable() }.getOrDefault(false)
                } else false

                _state.value = if (available) MatchUiState.Ready(true) else {
                    // 文档 §6.3 离线降级：不给死胡同，直接进按外观浏览
                    MatchUiState.Ready(false)
                }
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                Logs.e("识图页初始化失败", e)
                // 库都读不出来时，按外观浏览也不可能是空的 ——
                // 给一个明确的错误页，而不是让用户看着圈转。
                // canShoot = false：相机没坏，重拍只会再失败一次。
                _state.value = MatchUiState.Error(
                    "match.init_failed",
                    canShoot = false,
                )
            }
        }
    }

    /**
     * 创建拍照输出文件。
     *
     * 走 FileProvider 而不是直接给路径：Android 7+ 直接传 file://
     * 会被 FileUriExposedException 拦掉。
     */
    fun newCaptureFile(): Uri? {
        return try {
            val dir = File(context.cacheDir, "captures").apply { mkdirs() }
            val f = File(dir, "cap_${System.currentTimeMillis()}.jpg")
            photoFile = f
            FileProvider.getUriForFile(
                context, "${context.packageName}.fileprovider", f,
            )
        } catch (e: Exception) {
            Logs.e("创建拍照文件失败", e)
            null
        }
    }

    fun onPhotoTaken() {
        val f = photoFile ?: return
        if (!f.isFile || f.length() == 0L) {
            _state.value = MatchUiState.Error("match.no_photo")
            return
        }
        viewModelScope.launch {
            _state.value = MatchUiState.Uploading
            try {
                photoSha1 = withContext(Dispatchers.IO) { sha1Of(f) }
                // 文档 §6.3：缩到长边 1024，约 200KB 再上传
                val bytes = withContext(Dispatchers.IO) { downscale(f, 1024) }

                val resp = repo.matchPhoto(bytes, albumId, topK = 5)
                _state.value = MatchUiState.Result(
                    candidates = resp.candidates.sortedByDescending { it.score },
                    productsById = productsById,
                    album = album,
                    imageIndex = imageIndex,
                )
            } catch (e: AppError) {
                // 服务端未实现 /match（当前 PC 端只有 /match/health）
                // → 降级为按外观浏览，而不是报「识别失败」
                Logs.w("识图不可用，降级为按外观浏览: ${e.userMessage}")
                _state.value = MatchUiState.BrowseOnly(allProducts, imageIndex)
            } catch (e: kotlinx.coroutines.CancellationException) {
                // 用户在这个节点退出了页面：协程被取消不是「识别失败」。
                // 若被下面的 catch (Exception) 接住，界面会闪一下错误页，
                // 而且 ViewModel 已销毁、这个状态也永远不会被消费。
                throw e
            } catch (e: Exception) {
                Logs.e("识图失败", e)
                _state.value = MatchUiState.Error("match.failed")
            }
        }
    }

    /** 用户点「不对，换一个」：展开 Top5 供点选。 */
    fun rejectTop(top: MatchCandidate) {
        val s = _state.value as? MatchUiState.Result ?: return
        _state.value = s.copy(showAlternatives = true)
    }

    /**
     * 用户点选了正确产品 → 作为纠错样本入队，回传后 PC 侧入库。
     * 文档 §6.3：这条闭环让识别率随使用逐步提升。
     *
     * 返回 null 表示没有可挂载的图片 id，此时不入队 ——
     * 强行入队只会产出一条会被服务端以 BAD_PAYLOAD 丢弃的记录。
     *
     * **必须回调而不是直接导航**：调用方原来写成
     * ```
     * vm.confirmCorrect(top, c.productId)
     * onOpenProduct(c.productId)      // ← 立刻 popUpTo(MATCH){inclusive=true}
     * ```
     * 而 onOpenProduct 会把 MatchScreen 连同它的 ViewModel 一起销毁，
     * viewModelScope 随之取消 —— 上面那个 launch 里的
     * queueMatchFeedback 十有八九还没跑到 insert 就被掐断。
     * 表现是：用户每次都认真点了「不对，换一个」，但电脑端
     * 一条纠错样本都收不到，识别率永远不涨，而且完全不报错。
     * 所以入队完成后再回调导航。
     */
    fun confirmCorrect(wrong: MatchCandidate, rightProductId: Int, onDone: () -> Unit) {
        viewModelScope.launch {
            val queued = repo.queueMatchFeedback(
                wrongProductId = wrong.productId.takeIf { it != rightProductId },
                rightProductId = rightProductId,
                photoSha1 = photoSha1,
                imageId = wrong.thumbImageId,
            )
            val s = _state.value as? MatchUiState.Result ?: run {
                onDone()
                return@launch
            }
            // 队列满/无图可挂时也照常跳转，只是不显示「已记录」的承诺
            _state.value = s.copy(feedbackSaved = queued != null, showAlternatives = false)
            onDone()
        }
    }

    fun retryMatchAvailability() {
        viewModelScope.launch {
            // 先回 Initializing：这个探测要发两次请求（/health + HEAD），
            // 局域网慢的时候能有一两秒。不切状态的话，
            // BrowseOnly 页面上那个按钮点下去毫无变化，
            // 用户会连点好几次，每点一次多排一轮请求。
            _state.value = MatchUiState.Initializing
            val ok = if (repo.isPaired) {
                runCatching { repo.matchAvailable() }.getOrDefault(false)
            } else false
            _state.value = if (ok) MatchUiState.Ready(true) else {
                // 仍然不可用：回到按外观浏览（而不是 Ready(false)），
                // 这样用户还留在能挑产品的页面上，不会被打回首页。
                MatchUiState.BrowseOnly(allProducts, imageIndex)
            }
        }
    }

    fun reportNoCamera() {
        _state.value = MatchUiState.Error(
            "match.no_camera_permission",
            // canShoot = true 仍然成立：用户可能已经在设置里开了权限回来，
            // 这时点「再试一次」会走 shoot()，它能正确重新申请并启动相机。
            canShoot = true,
        )
    }

    private suspend fun loadProductsOnce(): List<ProductEntity> {
        // 需要一次性快照：直接读库
        return repo.snapshotProducts(albumId)
    }

    private fun sha1Of(f: File): String {
        val md = MessageDigest.getInstance("SHA-1")
        f.inputStream().use { input ->
            val buf = ByteArray(8 * 1024)
            while (true) {
                val n = input.read(buf)
                if (n <= 0) break
                md.update(buf, 0, n)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    /**
     * 降采样到长边 maxSide 并重编码为 JPEG。
     *
     * 服务端拿 200KB 就够匹配，原图 5MB 只会让上传慢十倍。
     */
    private fun downscale(f: File, maxSide: Int): ByteArray {
        val bounds = android.graphics.BitmapFactory.Options().apply { inJustDecodeBounds = true }
        android.graphics.BitmapFactory.decodeFile(f.absolutePath, bounds)

        var sample = 1
        val longest = maxOf(bounds.outWidth, bounds.outHeight)
        while (longest / (sample * 2) >= maxSide) sample *= 2

        val bmp = android.graphics.BitmapFactory.decodeFile(
            f.absolutePath,
            android.graphics.BitmapFactory.Options().apply { inSampleSize = sample },
        ) ?: throw IllegalStateException("图片解码失败")

        val scale = maxSide.toFloat() / maxOf(bmp.width, bmp.height)
        val target = if (scale < 1f) {
            android.graphics.Bitmap.createScaledBitmap(
                bmp,
                (bmp.width * scale).toInt().coerceAtLeast(1),
                (bmp.height * scale).toInt().coerceAtLeast(1),
                true,
            )
        } else bmp

        val out = java.io.ByteArrayOutputStream()
        target.compress(android.graphics.Bitmap.CompressFormat.JPEG, 82, out)
        if (target !== bmp) target.recycle()
        bmp.recycle()
        return out.toByteArray()
    }

    companion object {
        fun factory(repo: AlbumRepository, albumId: Int, context: Context) =
            object : ViewModelProvider.Factory {
                @Suppress("UNCHECKED_CAST")
                override fun <T : ViewModel> create(modelClass: Class<T>): T =
                    MatchViewModel(repo, albumId, context) as T
            }
    }
}
