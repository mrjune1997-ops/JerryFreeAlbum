package com.jerry.freealbum.ui.grid

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.jerry.freealbum.data.db.AlbumEntity
import com.jerry.freealbum.data.db.ProductEntity
import com.jerry.freealbum.data.repository.AlbumRepository
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.FlowPreview
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.debounce
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn

/**
 * 产品网格的视图模型。
 *
 * 筛选与搜索走「三个 StateFlow 合并成一条查询」而不是每次手写
 * repo 调用：这样搜索框、品类、专辑变化任何一项都会自动重查，
 * 也不会出现「改了关键词但列表没变」的典型漏依赖 bug。
 */
@OptIn(ExperimentalCoroutinesApi::class, FlowPreview::class)
class ProductGridViewModel(
    private val repo: AlbumRepository,
    private val albumId: Int,
) : ViewModel() {

    private val _query = MutableStateFlow("")
    val query: StateFlow<String> = _query.asStateFlow()

    private val _category = MutableStateFlow<String?>(null)
    val category: StateFlow<String?> = _category.asStateFlow()

    private val _filters = MutableStateFlow(com.jerry.freealbum.data.catalogue.CatalogueFilters())
    val filters = _filters.asStateFlow()
    val tags = repo.observeTags(albumId).stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())
    fun setFilters(f: com.jerry.freealbum.data.catalogue.CatalogueFilters) { _filters.value=f }

    /** 列数，双指缩放切换 2/3/4（文档 §6.2）。默认 3 列。 */
    private val _columns = MutableStateFlow(3)
    val columns: StateFlow<Int> = _columns.asStateFlow()

    val album: StateFlow<AlbumEntity?> = repo.observeAlbum(albumId)
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), null)

    val categories: StateFlow<List<String>> = repo.observeCategories(albumId)
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    /** 搜索输入防抖 180ms：253 项本地查询够快，但逐字符查会白耗 CPU。 */
    val products: StateFlow<List<ProductEntity>> = combine(
        _query.debounce(300),
        _category,
        _filters,
    ) { q, c, f -> Triple(q.trim(), c, f) }
        .flatMapLatest { (q, c, f) -> repo.observeCatalogueSearch(albumId, c, q, f) }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    /** 手机使用横向滚动表格，最多十款。 */
    private val _selected = MutableStateFlow<Set<Int>>(emptySet())
    val selected: StateFlow<Set<Int>> = _selected.asStateFlow()

    /**
     * 当前生效的手动汇率。null = 未录入，价格按本币原价显示。
     *
     * 在这里转成 [com.jerry.freealbum.core.RateQuote] 而不是把
     * `RateOverrideEntity` 直接传给 UI：界面只关心「怎么换算」，
     * 不该自己拿 `ratePer100 / 100` —— 那除法写错不会报错，
     * 只会让价格差两个数量级。
     */
    val rate: StateFlow<com.jerry.freealbum.core.RateQuote?> =
        repo.observeRateOverride(albumId)
            .map { e ->
                e?.let {
                    com.jerry.freealbum.core.RateQuote.fromPer100(
                        it.targetCurrency, it.ratePer100)
                }
            }
            .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), null)

    fun setQuery(q: String) {
        _query.value = q
    }

    fun setCategory(c: String?) {
        _category.value = c
    }

    fun cycleColumns() {
        _columns.value = when (_columns.value) {
            2 -> 3
            3 -> 4
            else -> 2
        }
    }

    fun setColumns(n: Int) {
        _columns.value = n.coerceIn(2, 4)
    }

    fun toggleCompare(productId: Int): Boolean {
        val cur = _selected.value
        if(productId !in cur && cur.size>=com.jerry.freealbum.domain.ProductComparison.MAX_PRODUCTS) return false
        _selected.value = if (productId in cur) cur - productId
        else cur + productId
        return true
    }

    fun clearCompare() {
        _selected.value = emptySet()
    }

    fun isSample() = albumId == com.jerry.freealbum.data.sample.SampleAlbum.ALBUM_ID

    companion object {
        fun factory(repo: AlbumRepository, albumId: Int) = object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T =
                ProductGridViewModel(repo, albumId) as T
        }
    }
}
