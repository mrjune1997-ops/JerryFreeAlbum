package com.jerry.freealbum.ui.rate

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Check
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.jerry.freealbum.core.LocalStrings
import com.jerry.freealbum.core.RateQuote
import com.jerry.freealbum.ui.theme.BrandRed
import com.jerry.freealbum.ui.theme.StateGrey
import com.jerry.freealbum.ui.theme.StateOrange
import com.jerry.freealbum.ui.theme.glassBackdrop
import com.jerry.freealbum.ui.theme.isDarkNow
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * 手动汇率录入。
 *
 * 为什么需要这个页面
 * -----------------
 * 电脑端已经把「成本 → 覆盖价 → 册级加价率」算成终价下发，
 * 但展会现场**没有网络**，客户问「这个合多少美元」时，
 * 销售只能自己查银行牌价再口算。口算既慢又容易报错价 ——
 * 报错一次就是真金白银的损失。
 *
 * 所以这里允许现场录入当日牌价，全册价格按它重算。
 *
 * 三条设计约束
 * -----------
 * 1. **只存本机、不回传**：改的是「换算口径」不是「定价」。
 *    回传会被电脑端下次同步覆盖，现场改好的价默默变回去 —— 比不能改更糟。
 * 2. **存牌价原值**（100 外币 = x 本币）而不是比值：
 *    用户是照着银行页面抄的，存原值才能把他填的数原样回显给他对账。
 * 3. **不改前四道价格门**：未定价 / 单品隐藏 / 册级开关 / 全零占位
 *    的判断完全不受汇率影响。否则填了汇率会让本该「询价」的产品突然有价。
 */
@Composable
@OptIn(ExperimentalLayoutApi::class)
fun RateScreen(
    albumId: Int,
    onBack: () -> Unit,
) {
    val context = LocalContext.current
    val app = context.applicationContext as com.jerry.freealbum.FreeAlbumApp
    val repo = app.container.repository
    val strings = LocalStrings.current
    val scope = rememberCoroutineScope()

    val album by remember(albumId) { repo.observeAlbum(albumId) }
        .collectAsStateWithLifecycle(initialValue = null)
    val current by remember(albumId) { repo.observeRateOverride(albumId) }
        .collectAsStateWithLifecycle(initialValue = null)

    val baseCurrency = album?.baseCurrency ?: "CNY"

    // 输入框只放牌价数字本身，不带任何单位。用户抄的是「7.1234」这种。
    var input by remember { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    var saved by remember { mutableStateOf(false) }

    val focus = LocalFocusManager.current
    val kb = LocalSoftwareKeyboardController.current

    // 已录入时把原值回填：用户点进来通常是想「核对一下刚才填的对不对」，
    // 空白输入框会让他以为没保存成功。
    LaunchedEffect(current?.ratePer100) {
        val r = current?.ratePer100
        if (r != null && input.isBlank()) input = trimNumber(r)
    }

    // 可选的目标币种。只列常用外币，不给完整 ISO 列表 ——
    // 一个 180 项的滚动选择器在展会上比手输还慢。
    val targets = listOf("USD", "EUR", "RUB", "JPY", "GBP", "HKD", "AUD", "CAD")
        .filter { !it.equals(baseCurrency, ignoreCase = true) }
    var target by remember(baseCurrency) { mutableStateOf(targets.firstOrNull() ?: "USD") }

    LaunchedEffect(current?.targetCurrency) {
        current?.targetCurrency?.takeIf { it.isNotBlank() }?.let { target = it }
    }

    fun commit() {
        val v = input.trim().replace(',', '.').toDoubleOrNull()
        if (v == null || v <= 0.0) {
            error = strings["rate.invalid"]
            return
        }
        error = null
        scope.launch {
            val ok = repo.setRateOverride(albumId, baseCurrency, target, v)
            if (ok) {
                saved = true
                focus.clearFocus()
                kb?.hide()
                android.widget.Toast
                    .makeText(context, strings["rate.updated"], android.widget.Toast.LENGTH_SHORT)
                    .show()
            } else {
                error = strings["rate.invalid"]
            }
        }
    }

    Box(
        Modifier
            .fillMaxSize()
            .glassBackdrop(isDarkNow())
            .windowInsetsPadding(WindowInsets.safeDrawing)
            .imePadding()
    ) {
        Column(Modifier.fillMaxSize()) {

            // ---------- 顶栏 ----------
            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(start = 4.dp, end = 12.dp, top = 6.dp, bottom = 2.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onBack) {
                    Icon(
                        Icons.AutoMirrored.Filled.ArrowBack,
                        strings["action.back"],
                        tint = MaterialTheme.colorScheme.onSurface,
                    )
                }
                Column(Modifier.weight(1f)) {
                    Text(
                        strings["rate.title"],
                        style = MaterialTheme.typography.titleLarge,
                        color = MaterialTheme.colorScheme.onSurface,
                    )
                    Text(
                        baseCurrency,
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                // 有记录才给「清除」：没有记录时点它只会让人怀疑
                // 「是不是刚才清掉了什么」。
                if (current != null) {
                    TextButton(onClick = {
                        scope.launch {
                            repo.clearRateOverride(albumId)
                            input = ""
                            saved = false
                            error = null
                        }
                    }) {
                        Text(strings["rate.reset"], color = StateGrey)
                    }
                }
            }

            Column(
                Modifier
                    .weight(1f)
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 20.dp),
            ) {
                Spacer(Modifier.height(8.dp))

                // ---------- 当前状态 ----------
                val active = current
                Box(
                    Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(16.dp))
                        .background(
                            if (active != null) BrandRed.copy(alpha = 0.10f)
                            else MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.6f)
                        )
                        .border(
                            0.75.dp,
                            if (active != null) BrandRed.copy(alpha = 0.32f)
                            else MaterialTheme.colorScheme.outline.copy(alpha = 0.2f),
                            RoundedCornerShape(16.dp),
                        )
                        .padding(14.dp),
                ) {
                    if (active != null) {
                        Text(
                            strings.format(
                                "rate.active",
                                active.targetCurrency,
                                trimNumber(active.ratePer100 / 100.0),
                                baseCurrency,
                            ),
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurface,
                        )
                    } else {
                        Text(
                            strings["rate.not_set"],
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }

                Spacer(Modifier.height(20.dp))

                // ---------- 目标币种 ----------
                Text(
                    strings["rate.target"],
                    style = MaterialTheme.typography.titleSmall,
                    color = MaterialTheme.colorScheme.onSurface,
                )
                Spacer(Modifier.height(8.dp))
                FlowRow(
                    Modifier.fillMaxWidth().selectableGroup(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    targets.forEach { c ->
                        CurrencyChip(
                            c, target == c,
                            { target = c; saved = false },
                            modifier = Modifier.widthIn(min=80.dp),
                        )
                    }
                }

                Spacer(Modifier.height(20.dp))

                // ---------- 牌价输入 ----------
                Text(
                    strings.format("rate.per_hundred", target, baseCurrency),
                    style = MaterialTheme.typography.titleSmall,
                    color = MaterialTheme.colorScheme.onSurface,
                )
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(
                    value = input,
                    onValueChange = {
                        // 只收数字与一个小数点：银行牌价最多四位小数，
                        // 允许字母进来只会让「7.1O34」这种 O/0 混淆溜过去。
                        val cleaned = it.filter { ch ->
                            ch.isDigit() || ch == '.' || ch == ','
                        }.take(12)
                        input = cleaned
                        error = null
                        saved = false
                    },
                    modifier = Modifier.fillMaxWidth(),
                    singleLine = true,
                    isError = error != null,
                    placeholder = {
                        Text(
                            if (target == "JPY") "4.85" else "712.34",
                            style = MaterialTheme.typography.bodyMedium,
                        )
                    },
                    supportingText = {
                        val msg = error
                        if (msg != null) {
                            Text(msg, color = MaterialTheme.colorScheme.error)
                        } else {
                            Text(
                                strings["rate.hint"],
                                style = MaterialTheme.typography.labelSmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    },
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Decimal,
                        imeAction = ImeAction.Done,
                    ),
                    keyboardActions = KeyboardActions(onDone = { commit() }),
                    shape = RoundedCornerShape(14.dp),
                )

                Spacer(Modifier.height(6.dp))

                // 换算预览：填完立刻看到「100 USD = 712.34 CNY」这样的结果，
                // 用户能自己核对有没有把小数点抄错位。这一步比任何提示都有用。
                val preview = input.trim().replace(',', '.').toDoubleOrNull()
                if (preview != null && preview > 0) {
                    val q = RateQuote.fromPer100(target, preview)
                    if (q != null) {
                        val perUnit = q.ratePerUnit
                        Text(
                            "1 $target = ${fmtRate(perUnit)} $baseCurrency",
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }

                Spacer(Modifier.height(20.dp))

                // ---------- 保存 ----------
                Box(
                    Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(14.dp))
                        .background(
                            if (input.isBlank()) BrandRed.copy(alpha = 0.4f)
                            else BrandRed.copy(alpha = 0.94f)
                        )
                        .clickable(enabled = input.isNotBlank()) { commit() }
                        .padding(vertical = 14.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        if (saved) strings["rate.updated"] else strings["action.save"],
                        style = MaterialTheme.typography.titleSmall,
                        color = Color.White,
                        fontWeight = FontWeight.SemiBold,
                    )
                }

                Spacer(Modifier.height(18.dp))
                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                Spacer(Modifier.height(14.dp))

                // ---------- 离线说明 ----------
                // 必须写清楚「这个数只在这台手机上生效」：
                // 销售会担心「我改了会不会影响电脑上的报价」，
                // 不说清楚他就不敢用，或者用了之后反复去电脑上核对。
                Text(
                    strings["rate.offline_note"],
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )

                Spacer(Modifier.height(28.dp))
            }
        }
    }
}

@Composable
private fun CurrencyChip(
    code: String,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Box(
        modifier
            .heightIn(min=48.dp)
            .clip(RoundedCornerShape(10.dp))
            .background(
                if (selected) BrandRed else MaterialTheme.colorScheme.surface.copy(alpha = 0.8f)
            )
            .border(
                0.75.dp,
                if (selected) Color.Transparent
                else MaterialTheme.colorScheme.outline.copy(alpha = 0.24f),
                RoundedCornerShape(10.dp),
            )
            .selectable(selected=selected,role=Role.RadioButton,onClick=onClick)
            .padding(horizontal=12.dp,vertical = 10.dp),
        contentAlignment = Alignment.Center,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (selected) {
                Icon(
                    Icons.Filled.Check, null,
                    tint = Color.White,
                    modifier = Modifier.size(13.dp),
                )
                Spacer(Modifier.width(3.dp))
            }
            Text(
                code,
                style = MaterialTheme.typography.labelMedium,
                color = if (selected) Color.White else MaterialTheme.colorScheme.onSurface,
                fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
            )
        }
    }
}

/** 去掉浮点尾巴：7.1234000000001 → "7.1234"。 */
private fun trimNumber(v: Double): String {
    val s = String.format(Locale.US, "%.6f", v)
    return s.trimEnd('0').trimEnd('.')
}

/** 每单位汇率保留到有意义的小数位：JPY 这类小数位多的要 6 位。 */
private fun fmtRate(v: Double): String =
    if (v < 0.1) "%.6f".format(v) else "%.4f".format(v)

private fun fmtTime(ms: Long): String {
    if (ms <= 0) return "—"
    val f = SimpleDateFormat("MM-dd HH:mm", Locale.getDefault())
    return f.format(Date(ms))
}
