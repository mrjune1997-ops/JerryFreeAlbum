package com.jerry.freealbum.ui.compare

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.jerry.freealbum.data.db.AlbumEntity
import com.jerry.freealbum.data.db.ImageEntity
import com.jerry.freealbum.data.db.ProductEntity
import com.jerry.freealbum.data.repository.AlbumRepository
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.update
import com.jerry.freealbum.domain.ProductComparison
import com.jerry.freealbum.domain.ComparisonRow
import kotlinx.coroutines.launch

@OptIn(ExperimentalCoroutinesApi::class)
class CompareViewModel(
    private val repo: AlbumRepository,
    private val productIds: List<Int>,
    private val requestedAlbumId: Int = 0,
) : ViewModel() {

    data class UiState(
        val products: List<ProductEntity> = emptyList(),
        val album: AlbumEntity? = null,
        val imageIndex: Map<Int, ImageEntity> = emptyMap(),
        /**
         * 是否还在首次加载。
         *
         * 没有这个标志的话，进入对比页的头几帧 [products] 还是空列表，
         * 界面会先闪一下「至少要选 2 个产品」再跳成表格 ——
         * 用户看到的是「刚进来就说我做错了」。
         * 加载期间应该什么都不判断，只显示加载态。
         */
        val loading: Boolean = true,
        val candidates: List<ProductEntity> = emptyList(),
        val rows: List<ComparisonRow> = emptyList(),
    ) {
        /** 取产品的首图本地路径，供表头缩略图使用。 */
        fun thumbOf(productId: Int): String? {
            val p = candidates.firstOrNull { it.id == productId } ?: products.firstOrNull { it.id == productId } ?: return null
            if (p.imageIds.isBlank()) return null
            val img = p.imageIds.split(',').firstNotNullOfOrNull { tok ->
                tok.trim().toIntOrNull()?.let { imageIndex[it] }
            } ?: return null
            return img.thumbPath.ifEmpty { img.localPath }.ifEmpty { null }
        }

        /**
         * 首图的 sha1，用作 Coil 内存缓存键。
         *
         * 图片文件按 imageId 命名，电脑端换图是同名覆盖、路径不变；
         * 缓存键不带内容版本时，换图后表头会一直显示旧图。
         */
        fun checksumOf(productId: Int): String? {
            val p = candidates.firstOrNull { it.id == productId } ?: products.firstOrNull { it.id == productId } ?: return null
            if (p.imageIds.isBlank()) return null
            return p.imageIds.split(',').firstNotNullOfOrNull { tok ->
                tok.trim().toIntOrNull()?.let { imageIndex[it]?.checksum }
            }
        }

        /**
         * 判断某一行是否为「差异行」。
         *
         * 客户关心的是差别在哪，所以数值不同的行用品牌色标签突出。
         * 全部相同的行（如都是 DC12V）弱化处理，减少视觉噪音。
         */
        fun isDifference(label: String, maps: List<Map<String, String>>): Boolean {
            if (maps.size < 2) return false
            val values = maps.map { it[label].orEmpty() }.toSet()
            return values.size > 1
        }
    }

    private val _state = MutableStateFlow(UiState())
    val state: StateFlow<UiState> = _state.asStateFlow()
    private val selection = MutableStateFlow(ProductComparison.selection(productIds))
    private val _limitReached = MutableStateFlow(false)
    val limitReached = _limitReached.asStateFlow()
    fun dismissLimit() { _limitReached.value=false }
    fun move(id: Int, direction: Int) {
        selection.update { ids ->
            val from = ids.indexOf(id)
            if (from < 0) ids else ids.toMutableList().apply {
                val to = (from + direction).coerceIn(0, lastIndex)
                add(to, removeAt(from))
            }
        }
    }
    fun toggle(id: Int) {
        if(id !in selection.value && selection.value.size>=ProductComparison.MAX_PRODUCTS) {
            _limitReached.value=true;return
        }
        _limitReached.value=false
        selection.update { ProductComparison.toggle(it,id) }
    }

    /**
     * 当前画册 id。
     *
     * 对比页是从产品 id 反查画册的，构造时还不知道 albumId，
     * 所以只能用中间 Flow 接一下：init 里查到之后把它填进去，
     * 汇率订阅才能接上。
     */
    private val albumIdFlow = MutableStateFlow<Int?>(null)

    /**
     * 手机端手动汇率。与画册页 / 详情页同一份，
     * 否则对比表里报的价跟详情页对不上。
     */
    val rate: StateFlow<com.jerry.freealbum.core.RateQuote?> = albumIdFlow
        .flatMapLatest { id ->
            if (id == null) flowOf(null) else repo.observeRateOverride(id)
        }
        .map { e ->
            e?.let {
                com.jerry.freealbum.core.RateQuote.fromPer100(
                    it.targetCurrency, it.ratePer100,
                )
            }
        }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), null)

    init {
        viewModelScope.launch {
            val albumId = requestedAlbumId.takeIf { it>0 } ?: productIds.firstNotNullOfOrNull { repo.product(it)?.albumId }
            if(albumId==null) { _state.value=UiState(loading=false);return@launch }
            albumIdFlow.value=albumId
            val data=combine(repo.observeAllProducts(albumId),repo.observeAlbum(albumId),
                repo.observeImageIndex(albumId),repo.observeParams(albumId),repo.observeTags(albumId)) { items,album,index,params,tags ->
                ComparisonData(items,album,index,params,tags)
            }
            combine(data,selection) { d,ids ->
                val index=d.products.associateBy {it.id}
                val selected=ids.mapNotNull {index[it]}
                UiState(selected,d.album,d.images,loading=false,candidates=d.products,
                    rows=ProductComparison.rows(selected,d.params,d.tags))
            }.collect { next ->
                _state.value=next
                val valid=next.candidates.map {it.id}.toSet()
                selection.update { ids -> ids.filter {it in valid} }
            }
        }
    }

    private data class ComparisonData(val products: List<ProductEntity>, val album: AlbumEntity?,
        val images: Map<Int,ImageEntity>, val params: List<com.jerry.freealbum.data.db.ProductParamEntity>,
        val tags: List<com.jerry.freealbum.data.db.ParamTagEntity>)

    companion object {
        fun factory(repo: AlbumRepository, ids: List<Int>, albumId: Int = 0) = object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T =
                CompareViewModel(repo, ids, albumId) as T
        }
    }
}
