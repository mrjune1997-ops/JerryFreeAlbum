package com.jerry.freealbum.ui.selection

import com.jerry.freealbum.ui.common.SafeAlertDialog as AlertDialog

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.jerry.freealbum.data.db.SelectionOrderEntity
import com.jerry.freealbum.data.db.SelectionItemEntity
import com.jerry.freealbum.data.remote.SelectionPatchRequest
import java.math.BigDecimal

internal fun amountCents(text: String): Long? = runCatching {
    BigDecimal(text.trim()).movePointRight(2).longValueExact().also { require(it >= 0) }
}.getOrNull()
private fun amount(cents: Long) = BigDecimal.valueOf(cents, 2).toPlainString()

@Composable
internal fun PiEditor(order: SelectionOrderEntity, onDismiss: () -> Unit, onSave: (SelectionPatchRequest) -> Unit) {
    val original = remember(order.id) { piOrder(order.desktopJson) }
    var number by remember { mutableStateOf(original?.orderNo.orEmpty()) }
    var date by remember { mutableStateOf(original?.orderDate.orEmpty()) }
    var language by remember { mutableStateOf(original?.language ?: "zh-Hans") }
    var currency by remember { mutableStateOf(order.currency) }
    var fx by remember { mutableStateOf("") }
    var freight by remember { mutableStateOf(amount(original?.freightCents ?: 0)) }
    var discount by remember { mutableStateOf(amount(original?.discountCents ?: 0)) }
    var tax by remember { mutableStateOf(trimPercent(original?.taxPercent ?: 0.0)) }
    var included by remember { mutableStateOf(original?.taxIncluded ?: false) }
    var deposit by remember { mutableStateOf(trimPercent(original?.depositPercent ?: 0.0)) }
    var note by remember { mutableStateOf(order.note) }
    val clauses = remember { mutableStateListOf<String>().apply { addAll(original?.freeClauses.orEmpty()) } }
    val info = remember { mutableStateMapOf<String, String>().apply { putAll(original?.customerInfo.orEmpty()) } }
    var error by remember { mutableStateOf<String?>(null) }
    AlertDialog(onDismissRequest = onDismiss, title = { Text("PI 报价设置") }, text = {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("保存到已连接电脑；PDF 和长图使用电脑的同一份数据与电子章。", style = MaterialTheme.typography.bodySmall)
            PiField("PI 单号", number) { number = it.take(120) }
            PiField("日期（YYYY-MM-DD）", date) { date = it.take(10) }
            PiField("语言（zh-Hans / en / ru / es / pt / ar）", language) { language = it.take(12) }
            PiField("币种（CNY / USD / EUR…）", currency) { currency = it.uppercase().take(3) }
            PiField("换币汇率：1 目标币 = 多少人民币", fx, true) { fx = it }
            Text("未换币时留空汇率；换币由电脑锁定报价快照。", style = MaterialTheme.typography.bodySmall)
            listOf("company" to "客户公司", "phone" to "电话", "email" to "邮箱", "address" to "地址",
                "trade_terms" to "贸易条款", "payment_terms" to "付款条款", "bank_info" to "银行信息").forEach { (key, label) ->
                PiField(label, info[key].orEmpty()) { info[key] = it.take(2000) }
            }
            PiField("整单减免金额", discount, true) { discount = it }
            PiField("运费金额", freight, true) { freight = it }
            PiField("税率 %", tax, true) { tax = it }
            Row { Text("报价已含税", Modifier.weight(1f)); Switch(included, { included = it }) }
            PiField("定金比例 %", deposit, true) { deposit = it }
            if (original?.paymentPlan?.isNotEmpty() == true) Text("此 PI 使用电脑设置的分期计划；本次保存保留分期。", style = MaterialTheme.typography.bodySmall)
            OutlinedTextField(note, { note = it.take(2000) }, label = { Text("备注") }, modifier = Modifier.fillMaxWidth(), minLines = 2)
            Text("自由条款", style = MaterialTheme.typography.titleSmall)
            clauses.forEachIndexed { index, value ->
                OutlinedTextField(value, { clauses[index] = it }, label = { Text("条款 ${index + 1}") }, modifier = Modifier.fillMaxWidth(), minLines = 2)
                TextButton(onClick = { clauses.removeAt(index) }) { Text("移除此条款") }
            }
            OutlinedButton(onClick = { clauses.add("") }, modifier = Modifier.fillMaxWidth()) { Text("添加条款") }
            error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        }
    }, confirmButton = { TextButton(onClick = {
        val d = amountCents(discount); val f = amountCents(freight)
        val t = tax.toDoubleOrNull(); val p = deposit.toDoubleOrNull()
        val rate = fx.takeIf { it.isNotBlank() }?.toDoubleOrNull()
        when {
            d == null || f == null -> error = "金额须为非负数，最多两位小数"
            t == null || p == null || !t.isFinite() || !p.isFinite() || t !in 0.0..100.0 || p !in 0.0..100.0 -> error = "税率和定金须为 0–100"
            !currency.matches(Regex("[A-Z]{3}")) -> error = "请填写三位币种代码"
            language !in listOf("zh-Hans", "en", "ru", "es", "pt", "ar") -> error = "请选择支持的语言代码"
            fx.isNotBlank() && (rate == null || !rate.isFinite() || rate <= 0.0) -> error = "汇率须大于零"
            else -> {
                onSave(SelectionPatchRequest(note = note, orderNo = number, orderDate = date, language = language,
                    currency = currency.takeIf { it != order.currency }, fxRate = rate, customerInfo = info.toMap(),
                    discountCents = d, freightCents = f, taxPercent = t, taxIncluded = included,
                    depositPercent = p.takeIf { original?.paymentPlan.isNullOrEmpty() }, clauses = clauses.toList()))
                onDismiss()
            }
        }
    }) { Text("保存到电脑") } }, dismissButton = { TextButton(onClick = onDismiss) { Text("取消") } })
}

@Composable
internal fun PiLineEditor(item: SelectionItemEntity, currency: String, onDismiss: () -> Unit, onSave: (Long, Double, Long) -> Unit) {
    val original = remember(item.id) { piLine(item.desktopJson) }
    var price by remember { mutableStateOf(amount(item.unitPriceCents)) }
    var discount by remember { mutableStateOf(trimPercent(original?.discountPercent ?: 0.0)) }
    var reduction by remember { mutableStateOf(amount(original?.unitReductionCents ?: 0)) }
    var error by remember { mutableStateOf<String?>(null) }
    AlertDialog(onDismissRequest = onDismiss, title = { Text("PI 单价与折扣") }, text = {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text(item.productName + " · " + item.variantLabel)
            PiField("单价（$currency，折扣前）", price, true) { price = it }
            PiField("折扣百分比（减免 %）", discount, true) { discount = it; reduction = "0.00" }
            PiField("每件减免金额（$currency）", reduction, true) { reduction = it; discount = "0" }
            Text("百分比与减免金额二选一，编辑其中一项会清零另一项。", style = MaterialTheme.typography.bodySmall)
            Text("修改只影响本张 PI；电脑统一计算阶梯价、折扣和合计。", style = MaterialTheme.typography.bodySmall)
            error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        }
    }, confirmButton = { TextButton(onClick = {
        val cents = amountCents(price); val pct = discount.toDoubleOrNull(); val cut = amountCents(reduction)
        if (cents == null || cut == null || cut > cents || pct == null || !pct.isFinite() || pct !in 0.0..100.0) error = "请填写有效金额和 0–100 的折扣；每件减免不能超过单价"
        else { onSave(cents, pct, cut); onDismiss() }
    }) { Text("保存") } }, dismissButton = { TextButton(onClick = onDismiss) { Text("取消") } })
}

@Composable
private fun PiField(label: String, value: String, numeric: Boolean = false, onChange: (String) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(label, style = MaterialTheme.typography.labelLarge)
        OutlinedTextField(value, onChange, modifier = Modifier.fillMaxWidth(), singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = if (numeric) KeyboardType.Decimal else KeyboardType.Text))
    }
}
