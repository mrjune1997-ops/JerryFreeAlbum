package com.jerry.freealbum.ui.catalogue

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
import com.jerry.freealbum.data.db.*
import com.jerry.freealbum.data.catalogue.*
import kotlinx.coroutines.launch
import java.math.BigDecimal

@Composable
fun PriceEditor(product: ProductEntity, variants: List<VariantEntity>, currency: String,
    store: CatalogueStore, importId: String, onDismiss: () -> Unit) {
    var mode by remember {mutableStateOf(product.pricingMode)}
    val openedImportId=remember {importId}
    val openedUpdatedAt=remember {product.updatedAt}
    var kind by remember {mutableStateOf(product.lumpType ?: "fixed")}
    fun text(v:Long?) = v?.let {BigDecimal.valueOf(it,2).toPlainString()} ?: ""
    var price by remember {mutableStateOf(text(product.lumpPriceCents))}
    var low by remember {mutableStateOf(text(product.lumpMinCents))}
    var high by remember {mutableStateOf(text(product.lumpMaxCents))}
    var note by remember {mutableStateOf(product.lumpNote)}
    val prices=remember {mutableStateMapOf<Int,String>().apply {variants.forEach {put(it.id,text(it.sourcePriceCents))}}}
    var error by remember {mutableStateOf<String?>(null)}
    var busy by remember {mutableStateOf(false)}
    val scope=rememberCoroutineScope()
    fun cents(s:String):Long? = if(s.isBlank()) null else {
        require(Regex("[0-9]+(?:[.][0-9]{1,2})?").matches(s.trim())) {"金额必须是非负数，最多两位小数"}
        BigDecimal(s.trim()).movePointRight(2).longValueExact()
    }
    AlertDialog(onDismissRequest={if(!busy)onDismiss()},title={Text("价格与报价模式 · $currency")},text={
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(8.dp)) {
            Text(product.name,style=MaterialTheme.typography.titleSmall)
            Text("输入册级调整前的价格。切换模式保留两套金额。",style=MaterialTheme.typography.bodySmall)
            com.jerry.freealbum.ui.common.WrappingRow {
                FilterChip(mode=="per_variant",{mode="per_variant"},label={Text("按型号")})
                FilterChip(mode=="lump_sum",{mode="lump_sum"},label={Text("总报价")})
            }
            variants.forEach {v->
                OutlinedTextField(prices[v.id].orEmpty(),{prices[v.id]=it},label={Text(v.code.ifBlank {v.name}.ifBlank {"型号 ${v.id}"})},enabled=mode=="per_variant" && !busy,
                    keyboardOptions=KeyboardOptions(keyboardType=KeyboardType.Decimal),singleLine=true,modifier=Modifier.fillMaxWidth())
            }
            if(mode=="per_variant" && variants.isEmpty()) Text("本产品无型号，可切换总报价设置价格。")
            if(mode=="lump_sum") {
                com.jerry.freealbum.ui.common.WrappingRow {
                    listOf("fixed" to "固定","range" to "区间","negotiable" to "面议").forEach {(id,label)->FilterChip(kind==id,{kind=id},label={Text(label)})}
                }
                if(kind=="fixed") OutlinedTextField(price,{price=it},label={Text("总价")},keyboardOptions=KeyboardOptions(keyboardType=KeyboardType.Decimal),singleLine=true)
                if(kind=="range") {
                    OutlinedTextField(low,{low=it},label={Text("最低价")},keyboardOptions=KeyboardOptions(keyboardType=KeyboardType.Decimal),singleLine=true)
                    OutlinedTextField(high,{high=it},label={Text("最高价")},keyboardOptions=KeyboardOptions(keyboardType=KeyboardType.Decimal),singleLine=true)
                }
                OutlinedTextField(note,{note=it},label={Text("报价说明")})
            }
            error?.let {Text(it,color=MaterialTheme.colorScheme.error)}
        }
    },confirmButton={TextButton(enabled=!busy,onClick={
        scope.launch {
            busy=true
            try {store.savePrices(product.id,PriceDraft(mode,kind,cents(price),cents(low),cents(high),note,prices.mapValues {cents(it.value)}),openedImportId,openedUpdatedAt);onDismiss()}
            catch(e:kotlinx.coroutines.CancellationException){throw e}
            catch(e:Exception){error=e.message ?: "保存失败"}
            finally {busy=false}
        }
    }){Text(if(busy) "保存中…" else "保存")}},dismissButton={TextButton(enabled=!busy,onClick=onDismiss){Text("放弃修改")}})
}
