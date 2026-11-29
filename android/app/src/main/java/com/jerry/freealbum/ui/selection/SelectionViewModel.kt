package com.jerry.freealbum.ui.selection

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.jerry.freealbum.core.AppError
import com.jerry.freealbum.core.Strings
import com.jerry.freealbum.data.db.AlbumEntity
import com.jerry.freealbum.data.db.ProductEntity
import com.jerry.freealbum.data.db.SelectionItemEntity
import com.jerry.freealbum.data.db.SelectionOrderEntity
import com.jerry.freealbum.data.db.VariantEntity
import com.jerry.freealbum.data.remote.SelectionDetailResponse
import com.jerry.freealbum.data.remote.SelectionItemDto
import com.jerry.freealbum.data.remote.TotalsDto
import com.jerry.freealbum.data.repository.AlbumRepository
import com.jerry.freealbum.data.repository.SelectionLoadResult
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import java.io.File

/**
 * 选购单的视图模型。
 *
 * 与桌面端 `selRender / selAdd / selQty` 一一对应，但有三处刻意不同：
 *
 * 1. **写操作串行**：桌面端靠 `SEL.busy` 挡重复点击，手机端用
 *    [writing] 一个布尔挡住整页 —— 手指比鼠标更容易连击，
 *    而「加了两行同样的货」在报价单上是真金白银的错。
 * 2. **本地缓存优先呈现**：断网时打开单据仍有内容，但界面必须显示
 *    「离线快照 · 时间」。桌面端没有这个态（它永远有库）。
 * 3. **合并行提示走一次事件**：`merged=true` 说明这行本来就在单里、
 *    数量 +1。桌面端用 toast，手机端用 [notice]，避免 Snackbar 与
 *    重组耦合。
 */
@OptIn(ExperimentalCoroutinesApi::class)
class SelectionViewModel(
    private val repo: AlbumRepository,
    private val albumId: Int,
) : ViewModel() {

    val album: StateFlow<AlbumEntity?> = repo.observeAlbum(albumId)
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), null)

    /** 本册的所有选购单（摘要）。 */
    val orders: StateFlow<List<SelectionOrderEntity>> = repo.observeSelections(albumId)
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    /** 挑货池：本册全部产品。与网格页不同，这里不做品类筛选（有搜索框）。 */
    private val _pickQuery = MutableStateFlow("")
    val pickQuery: StateFlow<String> = _pickQuery.asStateFlow()

    val products: StateFlow<List<ProductEntity>> = combine(
        repo.observeProducts(albumId, null, ""),
        _pickQuery,
    ) { list, q ->
        val needle = q.trim().lowercase()
        if (needle.isEmpty()) list
        else list.filter { p ->
            p.searchText.contains(needle) ||
                p.name.lowercase().contains(needle) ||
                p.sku.lowercase().contains(needle)
        }
    }.stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    /** 型号按产品分组。挑货时展开产品看到的就是它。 */
    val variants: StateFlow<Map<Int, List<VariantEntity>>> =
        repo.observeVariantsByAlbum(albumId)
            .map { list -> list.groupBy { it.productId } }
            .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyMap())

    /** 当前打开的单。null = 还没选单（或单被删了）。 */
    private val _currentId = MutableStateFlow<Int?>(null)
    val currentId: StateFlow<Int?> = _currentId.asStateFlow()

    /**
     * 当前单的明细。
     *
     * 直接从库里读，不在这里另存一份 DTO ——
     * 写操作成功后仓库会把整单回填缓存，界面自动跟着变，
     * 不需要「先改本地再改服务端」的双写逻辑（那必然会不一致）。
     *
     * 用 flatMapLatest 而不是 combine(MutableStateFlow(Unit))：
     * 后者只是为了让 id 变化重新触发，写法绕且容易漏取消旧订阅；
     * flatMapLatest 在切单时会自动取消上一条 Room 观察流。
     */
    val items: StateFlow<List<SelectionItemEntity>> = _currentId
        .flatMapLatest { id ->
            if (id == null) flowOf(emptyList())
            else repo.observeSelectionItems(id)
        }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    /** 当前单的头（标题/客户/备注）。 */
    val current: StateFlow<SelectionOrderEntity?> = _currentId
        .flatMapLatest { id ->
            if (id == null) flowOf(null)
            else repo.observeSelection(id)
        }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), null)

    /** 正在写：挡住整页的重复提交。 */
    private val _writing = MutableStateFlow(false)
    val writing: StateFlow<Boolean> = _writing.asStateFlow()

    /** 一次性提示（已加入 / 已在清单 / 错误）。 */
    private val _notice = MutableStateFlow<Notice?>(null)
    val notice: StateFlow<Notice?> = _notice.asStateFlow()

    /** 离线快照时间（epoch ms）。0 = 当前展示的是电脑上的实时数据。 */
    private val _snapshotAt = MutableStateFlow(0L)
    val snapshotAt: StateFlow<Long> = _snapshotAt.asStateFlow()
    private val _loading = MutableStateFlow(false)
    val loading: StateFlow<Boolean> = _loading.asStateFlow()
    private val _loadError = MutableStateFlow<Throwable?>(null)
    val loadError: StateFlow<Throwable?> = _loadError.asStateFlow()
    private var openJob: kotlinx.coroutines.Job? = null

    init {
        // 进页面先拉一次列表：本地缓存可能只有摘要，标题在别的设备上改过。
        refresh()
    }

    fun refresh() {
        viewModelScope.launch {
            repo.refreshSelections(albumId)
            // 没有打开任何单时，自动选第一张 —— 桌面端也是这个行为，
            // 「进页面看到一张空白的挑货区」会让用户以为单丢了。
            if (_currentId.value == null) {
                repo.observeSelections(albumId).first().firstOrNull()?.let { open(it.id) }
            }
        }
    }

    fun setPickQuery(q: String) {
        _pickQuery.value = q
    }

    /** 打开一张单：有网取最新，无网用缓存并标记快照时间。 */
    fun open(orderId: Int) {
        openJob?.cancel()
        _currentId.value = orderId
        _loading.value = true
        _loadError.value = null
        openJob = viewModelScope.launch {
            try { when (val r = repo.openSelection(orderId)) {
                is SelectionLoadResult.Loaded -> _snapshotAt.value = 0L
                is SelectionLoadResult.Cached -> _snapshotAt.value = r.order.cachedAt
                is SelectionLoadResult.Failed -> {
                    _loadError.value = r.error
                    _notice.value = Notice.Error(r.error)
                    // 打开失败也要把 id 留着：界面上会显示错误态，
                    // 清掉 id 反而会让用户以为「这张单不存在」。
                }
            } } finally { _loading.value = false }
        }
    }

    fun create() {
        if (_writing.value) return
        viewModelScope.launch {
            _writing.value = true
            repo.createSelection(albumId)
                .onSuccess { resp ->
                    _currentId.value = resp.order.id
                    _snapshotAt.value = 0L
                    _notice.value = Notice.Created
                    repo.refreshSelections(albumId)
                }
                .onFailure { _notice.value = Notice.Error(it) }
            _writing.value = false
        }
    }

    fun deleteCurrent() {
        val id = _currentId.value ?: return
        if (_writing.value) return
        viewModelScope.launch {
            _writing.value = true
            repo.deleteSelection(id)
                .onSuccess {
                    _currentId.value = null
                    _snapshotAt.value = 0L
                    _notice.value = Notice.Deleted
                    repo.refreshSelections(albumId)
                    repo.observeSelections(albumId).first().firstOrNull()?.let { open(it.id) }
                }
                .onFailure { _notice.value = Notice.Error(it) }
            _writing.value = false
        }
    }

    /** 保存单头。三个字段一起提交：桌面端也是 onchange 全量提交。 */
    fun saveMeta(title: String, customer: String, note: String) {
        val id = _currentId.value ?: return
        viewModelScope.launch {
            repo.updateSelection(id, title, customer, note)
                .onFailure { _notice.value = Notice.Error(it) }
        }
    }

    fun savePi(patch: com.jerry.freealbum.data.remote.SelectionPatchRequest) {
        val id = _currentId.value ?: return
        if (_writing.value) return
        _writing.value = true
        viewModelScope.launch {
            try {
                repo.updatePi(id, patch).onSuccess { _snapshotAt.value = 0L }
                    .onFailure { _notice.value = Notice.Error(it) }
            } finally { _writing.value = false }
        }
    }

    fun savePiLine(itemId: Int, cents: Long, discount: Double, reduction: Long) {
        if (_writing.value) return
        _writing.value = true
        viewModelScope.launch {
            try {
                repo.updatePiLine(itemId, cents, discount, reduction).onSuccess { _snapshotAt.value = 0L }
                    .onFailure { _notice.value = Notice.Error(it) }
            } finally { _writing.value = false }
        }
    }

    /**
     * 加一行。
     *
     * `merged=true` 表示服务端把它并进了已有行（同产品同型号），
     * 此时提示「已在清单里，数量 +1」而不是「已加入」——
     * 与桌面端 toast 一致，否则用户会以为清单里出现了两条。
     */
    fun add(productId: Int, variantId: Int?) {
        val id = _currentId.value
        if (id == null) {
            _notice.value = Notice.NeedList
            return
        }
        if (_writing.value) return
        viewModelScope.launch {
            _writing.value = true
            repo.addSelectionItem(id, productId, variantId)
                .onSuccess { resp ->
                    _snapshotAt.value = 0L
                    _notice.value = if (resp.merged) Notice.Merged else Notice.Added
                }
                .onFailure { _notice.value = Notice.Error(it) }
            _writing.value = false
        }
    }

    /** 改数量。qty 会被服务端夹到 >=1，这里不预夹，避免和服务端口径打架。 */
    fun setQty(itemId: Int, qty: Int) {
        if (_writing.value) return
        viewModelScope.launch {
            _writing.value = true
            repo.updateSelectionItemQty(itemId, qty)
                .onSuccess { _snapshotAt.value = 0L }
                .onFailure { _notice.value = Notice.Error(it) }
            _writing.value = false
        }
    }

    fun removeItem(itemId: Int) {
        if (_writing.value) return
        viewModelScope.launch {
            _writing.value = true
            repo.deleteSelectionItem(itemId)
                .onSuccess { _snapshotAt.value = 0L }
                .onFailure { _notice.value = Notice.Error(it) }
            _writing.value = false
        }
    }

    /**
     * 同步当前价。
     *
     * 桌面端把这个做成显式按钮而不是自动执行：已经发出去的单子
     * 如果自动跟着调价，客户手里的报价和单子对不上。
     */
    fun syncPrices() {
        val id = _currentId.value ?: return
        if (_writing.value) return
        viewModelScope.launch {
            _writing.value = true
            repo.syncSelectionPrices(id)
                .onSuccess { _snapshotAt.value = 0L }
                .onFailure { _notice.value = Notice.Error(it) }
            _writing.value = false
        }
    }

    fun consumeNotice() {
        _notice.value = null
    }

    /**
     * 生成并分享报价单。
     *
     * 为什么必须由电脑端生成：报价单里是桌面模板渲染的单页 HTML
     * （含汇率快照、公司抬头、条款）。手机重做一遍必然与电脑发出的
     * 版本不一致 ——「客户收到的文件和电脑上看到的不一样」是最难解释的问题。
     *
     * 所以这里只做三件事：拉 HTML → 落盘 → 交给系统分享。
     */
    fun share() {
        val id = _currentId.value
        if (id == null) {
            _notice.value = Notice.NeedList
            return
        }
        if (_writing.value) return
        viewModelScope.launch {
            _writing.value = true
            repo.downloadSelectionShare(id)
                .onSuccess { file ->
                    _shareRequest.value = file
                }
                .onFailure { _notice.value = Notice.Error(it) }
            _writing.value = false
        }
    }

    /**
     * 把报价单长图存进相册。
     *
     * @param theme 与界面主题一致（暗色环境给暗色图），
     *   客户在车间/展位上眯着眼看白底图很刺眼。
     */
    fun saveCard(theme: String) {
        val id = _currentId.value
        if (id == null) {
            _notice.value = Notice.NeedList
            return
        }
        if (_writing.value) return
        viewModelScope.launch {
            _writing.value = true
            repo.saveQuoteCard(id, theme)
                .onSuccess { f -> _notice.value = Notice.CardSaved(f.name) }
                .onFailure { _notice.value = Notice.Error(it) }
            _writing.value = false
        }
    }

    /**
     * 待分享的报价单文件。界面消费后调用 [consumeShare]。
     *
     * 不在这里直接 startActivity：ViewModel 持有 Application context 也没有
     * Activity 栈，用 NEW_TASK 起分享面板会丢失调用方身份，
     * 部分 ROM 会直接抛 ActivityNotFoundException。交给界面做。
     */
    private val _shareRequest = MutableStateFlow<File?>(null)
    val shareRequest: StateFlow<File?> = _shareRequest.asStateFlow()

    fun consumeShare() {
        _shareRequest.value = null
    }

    fun isSample() = albumId == com.jerry.freealbum.data.sample.SampleAlbum.ALBUM_ID

    companion object {
        fun factory(repo: AlbumRepository, albumId: Int) = object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T =
                SelectionViewModel(repo, albumId) as T
        }
    }
}

/** 界面提示。走 sealed 而不是 String，让调用点必须穷举并各自选文案。 */
sealed interface Notice {
    data object Created : Notice
    data object Deleted : Notice
    data object Added : Notice
    data object Merged : Notice
    data object NeedList : Notice

    /**
     * 报价单长图已存进相册。
     *
     * 带上文件名：手机相册里同一天可能有多张报价单，
     * 只提示「已保存」等于让用户自己翻。
     */
    data class CardSaved(val name: String) : Notice

    /**
     * 写操作失败。
     *
     * 收 Throwable 而不是 AppError：Result.onFailure 给的就是 Throwable，
     * 仓库里绝大多数分支包成了 AppError，但 `runCatching` 兜底的那几条
     * 仍可能是原始异常。界面统一用 [textOf] 解析，不让调用点各处 is 判断。
     */
    data class Error(val cause: Throwable) : Notice
}

/** 失败文案：AppError 走语言键，其余走异常自带消息。 */
internal fun Notice.Error.textOf(strings: com.jerry.freealbum.core.Strings): String =
    when (val e = cause) {
        is AppError -> e.text(strings)
        else -> e.message ?: strings["error.read_failed"]
    }

/** 明细行的合计。整数分相乘，绝不出现浮点尾差。 */
internal fun totalCents(items: List<SelectionItemEntity>): Long =
    items.sumOf { it.subtotalCents }

internal fun qtyTotal(items: List<SelectionItemEntity>): Int = items.sumOf { it.qty }

/**
 * 缓存里的金额分解专用解析器。
 *
 * 提到文件级而不是每次 `Json {}`：`BottomTotalBar` 与明细卡都会读它，
 * 每次新建实例在滚动时会被反复调用（编译器也会就此告警）。
 * `ignoreUnknownKeys` 是必需的：电脑端将来给 totals 加字段时，
 * 老版本手机不能因为多一个键就整块解析失败。
 */
private val TOTALS_JSON = kotlinx.serialization.json.Json { ignoreUnknownKeys = true }

/**
 * 从缓存里取回电脑下发的金额分解。
 *
 * 解析失败返回 null 而不是抛：这份 JSON 是上一版电脑端写的、字段将来会变，
 * 为一个显示用的快照把整页搞崩不值得 —— 界面会退回「只有合计」。
 */
internal fun parseTotals(json: String): TotalsDto? {
    if (json.isBlank()) return null
    return runCatching {
        TOTALS_JSON.decodeFromString(TotalsDto.serializer(), json)
    }.getOrNull()
}

/**
 * 金额分解的一行。
 *
 * 把「哪一行、什么符号、什么样式」拆成数据而不是直接写在 Composable 里，
 * 是为了能单测：这类行有十几种组合（含税 / 分期 / 减免上限…），
 * 靠肉眼点界面穷举不出来，而错一个符号就是给客户报错价。
 */
internal data class BdLine(
    val label: String = "",
    val cents: Long = 0,
    /** 折扣类，显示时前面加「−」。 */
    val negate: Boolean = false,
    /** 次要信息（税、定金、尾款、分期），字号与颜色都降一档。 */
    val muted: Boolean = false,
    /** 合计行，加重并染品牌红。 */
    val emphasis: Boolean = false,
    /** 合计之前的分隔线，没有金额也没有文字。 */
    val rule: Boolean = false,
    /** 纯提示（分期比例超过 100%），没有金额。 */
    val note: Boolean = false,
)

/**
 * 要不要显示「报价构成」这张卡。
 *
 * 不能直接用 `TotalsDto.hasAdjustments`：那个判断不含定金 —— 而一张
 * 「只有 30% 定金、没有折扣运费税」的单子，纸面 PI 上印着「定金 / 尾款」，
 * 手机上却什么都不显示，销售被客户问「定金多少」时只能翻电脑。
 *
 * 反过来，什么都没有的单子也不该出现这张卡：五行 0.00 会让人以为填错了。
 */
internal fun needsBreakdown(t: TotalsDto): Boolean =
    t.hasAdjustments || t.depositCents != 0L || t.depositPercent != 0.0

/**
 * 把电脑下发的合计拆成可显示的行。
 *
 * 行序与桌面端完全一致（`card._paint_sel_totals` / 分享 HTML / Excel）：
 * 行折扣让利 → 小计 → 整单减免 → 运费 → 税 → ── → 合计 → 定金/尾款或分期。
 * 四个地方口径一样，客户拿到两张纸才对得上账。
 */
internal fun breakdownLines(t: TotalsDto, strings: Strings): List<BdLine> {
    val out = mutableListOf<BdLine>()

    if (t.lineDiscountCents != 0L) {
        out += BdLine(strings["sel.bd_line_discount"], t.lineDiscountCents, negate = true)
    }
    out += BdLine(strings["sel.bd_subtotal"], t.subtotalCents)
    if (t.orderDiscountCents != 0L) {
        out += BdLine(strings["sel.bd_order_discount"], t.orderDiscountCents, negate = true)
    }
    if (t.freightCents != 0L) {
        out += BdLine(strings["sel.bd_freight"], t.freightCents)
    }
    if (t.taxCents != 0L) {
        val key = if (t.taxIncluded) "sel.bd_tax_included" else "sel.bd_tax"
        out += BdLine(
            strings.formatNamed(key, "p" to trimPercent(t.taxPercent)),
            t.taxCents,
            muted = true,
        )
    }

    out += BdLine(rule = true)
    out += BdLine(strings["sel.total"], t.totalCents, emphasis = true)

    if (t.installments.isNotEmpty()) {
        /* 有分期表就只列分期，不再列定金/尾款：同一个数字印两遍，
           客户会以为要付两次定金。分期名由电脑下发（可以叫「T/T 30%」），
           原样显示，不做本地化改写。 */
        if (t.installmentCapped) {
            out += BdLine(strings["sel.bd_capped"], note = true)
        }
        t.installments.forEach { inst ->
            val label = if (inst.percent > 0) {
                "${inst.label}（${trimPercent(inst.percent)}%）"
            } else {
                inst.label
            }
            out += BdLine(label, inst.cents, muted = true)
        }
    } else if (t.depositCents != 0L || t.depositPercent != 0.0) {
        out += BdLine(
            strings.formatNamed("sel.bd_deposit", "p" to trimPercent(t.depositPercent)),
            t.depositCents,
            muted = true,
        )
        out += BdLine(strings["sel.bd_balance"], t.balanceCents, muted = true)
    }
    return out
}

/**
 * 百分比显示：10.0 → "10"，12.5 → "12.5"。
 *
 * 与桌面端 `{:g}` 同口径 —— 同一张单在电脑上写「10%」、手机上写「10.0%」，
 * 客户会以为两边的税率不一样。
 */
internal fun trimPercent(p: Double): String =
    if (p == p.toLong().toDouble()) p.toLong().toString()
    else String.format(java.util.Locale.US, "%.1f", p)

/**
 * 单行小计。
 *
 * 刻意用**下单时单价**而不是当前价：报价单上「单价 × 数量 = 小计」
 * 必须自洽，否则客户拿计算器一按就对不上。
 */
internal fun subtotalOf(item: SelectionItemEntity): Long =
    item.subtotalCents

internal fun piOrder(json: String): com.jerry.freealbum.data.remote.SelectionOrderDto? =
    runCatching { TOTALS_JSON.decodeFromString(com.jerry.freealbum.data.remote.SelectionOrderDto.serializer(), json) }.getOrNull()

internal fun piLine(json: String): SelectionItemDto? =
    runCatching { TOTALS_JSON.decodeFromString(SelectionItemDto.serializer(), json) }.getOrNull()

/** 从服务端响应里取明细（写操作后用于即时反馈，缓存会异步跟上）。 */
internal fun SelectionDetailResponse.itemDtos(): List<SelectionItemDto> = items
