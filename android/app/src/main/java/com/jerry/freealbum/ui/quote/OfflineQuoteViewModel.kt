package com.jerry.freealbum.ui.quote

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.jerry.freealbum.AppContainer
import com.jerry.freealbum.data.db.ProductEntity
import com.jerry.freealbum.data.db.VariantEntity
import com.jerry.freealbum.data.quote.OfflineQuoteEntity
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.FlowPreview
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.*
import kotlinx.coroutines.launch

data class QuoteProductChoice(val product: ProductEntity, val variants: List<VariantEntity>, val preferredVariantId: Int?)

@OptIn(ExperimentalCoroutinesApi::class, FlowPreview::class)
class OfflineQuoteViewModel(private val container: AppContainer, val albumId: Int, productId: Int, variantId: Int?) : ViewModel() {
    val store = container.offlineQuotes
    val showArchived = MutableStateFlow(false)
    val customerFilter = MutableStateFlow<String?>(null)
    val customerQuery = MutableStateFlow("")
    val quotes = combine(showArchived, customerFilter) { archived, customer -> archived to customer }
        .flatMapLatest { (archived, customer) -> store.observe(albumId.takeIf { it != 0 }, archived, customer) }
        .stateIn(viewModelScope, SharingStarted.Eagerly, emptyList())
    val customers = combine(customerQuery, showArchived) { query, archived -> query to archived }
        .flatMapLatest { (query, _) -> store.observeCustomers(true, query.trim()) }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5000), emptyList())
    val albums = container.database.albumDao().observeAll().stateIn(viewModelScope, SharingStarted.WhileSubscribed(5000), emptyList())
    private val selected = MutableStateFlow<String?>(null)
    val current = combine(quotes, selected) { all, id -> all.firstOrNull { it.id == id } ?: all.firstOrNull() }
        .stateIn(viewModelScope, SharingStarted.Eagerly, null)
    val busy = MutableStateFlow(false)
    val message = MutableStateFlow<String?>(null)
    val choice = MutableStateFlow<QuoteProductChoice?>(null)
    val query = MutableStateFlow("")
    private val pickerAlbum = MutableStateFlow(albumId)
    val products = combine(pickerAlbum, query.debounce(300)) { id, q -> id to q }
        .flatMapLatest { (id, q) -> container.database.productDao().observeFiltered(id, null, q.trim().lowercase()) }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5000), emptyList())

    init {
        if (productId != 0) run {
            val quote = store.observe(albumId).first().firstOrNull()
            selected.value = quote?.id ?: store.create(albumId)
            prepare(productId, variantId)
        }
    }
    fun run(action: suspend () -> Unit) {
        if (busy.value) return
        viewModelScope.launch {
            busy.value = true
            try { action() } catch (e: CancellationException) { throw e }
            catch (e: Exception) { message.value = e.message ?: "操作失败，请重试" }
            finally { busy.value = false }
        }
    }
    fun select(id: String) { selected.value = id; choice.value = null }
    fun filterCustomer(id: String?) { customerFilter.value = id; selected.value = null }
    fun create(id: Int) = run { selected.value = store.create(id) }
    fun beginPicker(quote: OfflineQuoteEntity) { pickerAlbum.value = quote.albumId; query.value = "" }
    private suspend fun prepare(productId: Int, variantId: Int?) {
        val product = container.database.productDao().byId(productId) ?: error("产品已不存在")
        choice.value = QuoteProductChoice(product, container.database.variantDao().byProduct(productId), variantId)
    }
    fun choose(productId: Int) = run { prepare(productId, null) }
    fun add(quoteId: String, productId: Int, variantId: Int?, qty: Int, agreed: Long?) = run {
        store.add(quoteId, productId, variantId, qty, agreed); choice.value = null
    }

    companion object {
        fun factory(container: AppContainer, albumId: Int, productId: Int, variantId: Int?) = object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T = OfflineQuoteViewModel(container, albumId, productId, variantId) as T
        }
    }
}
