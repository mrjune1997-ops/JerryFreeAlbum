package com.jerry.freealbum.ui.detail

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.jerry.freealbum.data.db.AlbumEntity
import com.jerry.freealbum.data.db.ImageEntity
import com.jerry.freealbum.data.db.ProductEntity
import com.jerry.freealbum.data.repository.AlbumRepository
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.launch

@OptIn(ExperimentalCoroutinesApi::class)
class ProductDetailViewModel(
    private val repo: AlbumRepository,
    private val productId: Int,
) : ViewModel() {

    data class UiState(
        val product: ProductEntity? = null,
        val album: AlbumEntity? = null,
        val images: List<ImageEntity> = emptyList(),
        /** 手动汇率（已转成换算口径）。null = 未录入。 */
        val quote: com.jerry.freealbum.core.RateQuote? = null,
        /**
         * 型号列表。桌面端 1.2.0 起「产品 → 型号」两层：
         * 有型号的产品**整体**按型号价报价，产品级价格不参与。
         * 空列表 = 按产品卖。
         */
        val variants: List<com.jerry.freealbum.data.db.VariantEntity> = emptyList(),
        /** 当前选中的型号。null = 无型号产品，或用户还没选。 */
        val selectedVariant: com.jerry.freealbum.data.db.VariantEntity? = null,
        val loading: Boolean = true,
        val parameters: List<com.jerry.freealbum.domain.DisplayParameter> = emptyList(),
    )

    private val _state = MutableStateFlow(UiState())
    val state: StateFlow<UiState> = _state.asStateFlow()

    init {
        viewModelScope.launch {
            // 五层 Flow 都必须跟随，缺一层就会「看得见产品但看不见图」：
            //  · product  —— 型号/参数/价格可能被同步更新
            //  · album    —— 册级 show_price / all_zero 变了要重算价格
            //  · 图片表    —— 同步时图片是**一张一张**落库的
            //  · 汇率     —— 销售改完汇率回来，价格必须立刻换币种
            //  · 型号     —— 1.2.0 起有型号的产品按型号价报价
            //
            // 原来只 collect(product)：用户在同步途中点进某产品，满屏
            // 「图片尚未下载」；同步完成后 product 行内容其实没变，
            // Room 的 Flow 不会重发，于是轮播永远停在占位，
            // 必须退出重进才看得到图。
            repo.observeProduct(productId)
                .flatMapLatest { p: ProductEntity? ->
                    if (p == null) {
                        flowOf(null)
                    } else {
                        combine(
                            repo.observeAlbum(p.albumId),
                            repo.observeImagesOf(p.id),
                            repo.observeRateOverride(p.albumId),
                            repo.observeVariants(p.id),
                            combine(repo.observeProductParams(p.id),repo.observeTags(p.albumId)) {params,tags ->
                                com.jerry.freealbum.domain.ProductParameters.rows(p,params,tags)
                            },
                        ) { album, imgs, rate, variants, parameters ->
                            DetailBundle(
                                p,
                                album,
                                imgs,
                                rate?.let {
                                    com.jerry.freealbum.core.RateQuote.fromPer100(
                                        it.targetCurrency, it.ratePer100)
                                },
                                variants,
                                parameters,
                            )
                        }
                    }
                }
                .collect { b ->
                    if (b == null) {
                        // 产品已被 PC 端删除并同步过来：不能把旧数据留在屏上
                        _state.value = UiState(product = null, loading = false)
                        return@collect
                    }
                    val prevSelected = _state.value.selectedVariant
                    // 选中的型号要跟着型号列表一起校正：
                    //  · 之前选的型号被删了 → 回落到第一个有价的
                    //  · 列表从空变成有 → 自动选第一个，否则详情页价格是产品级
                    //    （产品级在有型号时**不参与报价**，会显示成「询价」）
                    val selected = pickVariant(b.variants, prevSelected?.id)
                    _state.value = UiState(
                        product = b.product,
                        album = b.album,
                        images = orderImages(b.product, b.images),
                        quote = b.quote,
                        variants = b.variants,
                        selectedVariant = selected,
                        loading = false,
                        parameters = b.parameters,
                    )
                }
        }
    }

    /** 用户点了某个型号。 */
    fun selectVariant(variantId: Int) {
        val v = _state.value.variants.firstOrNull { it.id == variantId } ?: return
        _state.value = _state.value.copy(selectedVariant = v)
    }

    /**
     * 选定默认型号。
     *
     * 优先保留用户已选的（列表刷新时不要把他的选择弄丢），
     * 其次取第一个**有价**的 —— 客户点进来最想先看到的是能报价的那款，
     * 把未定价的排在前面会让人以为整款都没价。
     */
    private fun pickVariant(
        list: List<com.jerry.freealbum.data.db.VariantEntity>,
        keepId: Int?,
    ): com.jerry.freealbum.data.db.VariantEntity? {
        if (list.isEmpty()) return null
        list.firstOrNull { it.id == keepId }?.let { return it }
        return list.firstOrNull { it.priceCents != null } ?: list.first()
    }

    /**
     * 四元组。用命名 data class 而不是 Triple + 单独参数：
     * 汇率变化时整组重发，价格和图片不会出现「一个更新了、一个还是旧的」。
     */
    /**
     * 五元组。用命名 data class 而不是 Triple + 单独参数：
     * 汇率变化时整组重发，价格和图片不会出现「一个更新了、一个还是旧的」。
     */
    private data class DetailBundle(
        val product: ProductEntity,
        val album: AlbumEntity?,
        val images: List<ImageEntity>,
        val quote: com.jerry.freealbum.core.RateQuote?,
        val variants: List<com.jerry.freealbum.data.db.VariantEntity>,
        val parameters: List<com.jerry.freealbum.domain.DisplayParameter>,
    )

    private fun orderImages(p: ProductEntity, imgs: List<ImageEntity>): List<ImageEntity> {
        if (p.imageIds.isBlank()) return imgs
        val byId = imgs.associateBy { it.id }
        val ordered = p.imageIds.split(',')
            .mapNotNull { it.trim().toIntOrNull() }
            .mapNotNull { byId[it] }
        // 表里有但 imageIds 没列出的（理论上不会有），补在末尾避免丢图
        val extra = imgs.filter { it.id !in ordered.map { o -> o.id } }
        return ordered + extra
    }

    companion object {
        fun factory(repo: AlbumRepository, productId: Int) = object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T =
                ProductDetailViewModel(repo, productId) as T
        }
    }
}
