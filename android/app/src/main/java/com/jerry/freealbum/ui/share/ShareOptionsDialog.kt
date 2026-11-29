package com.jerry.freealbum.ui.share

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import com.jerry.freealbum.ui.common.SafeAlertDialog as AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.jerry.freealbum.data.quote.QuoteCustomerEntity

/** 分享前的公开资料选择，单产品和多产品分享共用。 */
@Composable
fun ShareOptionsDialog(
    initial: SharePublicInfo,
    customers: List<QuoteCustomerEntity>,
    busy: Boolean,
    onDismiss: () -> Unit,
    onConfirm: (SharePublicInfo) -> Unit,
) {
    var showSeller by remember(initial) { mutableStateOf(initial.showSeller) }
    var showSellerLogo by remember(initial) { mutableStateOf(initial.showSellerLogo) }
    var showCustomerLogo by remember(initial) { mutableStateOf(initial.showCustomerLogo) }
    var showSellerPersonal by remember(initial) { mutableStateOf(initial.showSellerPersonal) }
    var showSellerCompany by remember(initial) { mutableStateOf(initial.showSellerCompany) }
    var showCustomer by remember(initial) { mutableStateOf(initial.showCustomer) }
    var showPayment by remember(initial) { mutableStateOf(initial.showPayment) }
    var showBank by remember(initial) { mutableStateOf(initial.showBank) }
    var customer by remember(initial, customers) {
        mutableStateOf(customers.firstOrNull {
            it.name == initial.customerName && it.company == initial.customerCompany
        })
    }
    var customerName by remember(initial) { mutableStateOf(initial.customerName) }
    var customerCompany by remember(initial) { mutableStateOf(initial.customerCompany) }
    var customerContact by remember(initial) { mutableStateOf(initial.customerContact) }
    var customerPhone by remember(initial) { mutableStateOf(initial.customerPhone) }
    var customerEmail by remember(initial) { mutableStateOf(initial.customerEmail) }
    var customerAddress by remember(initial) { mutableStateOf(initial.customerAddress) }
    var customerTradeTerms by remember(initial) { mutableStateOf(initial.customerTradeTerms) }
    var customerPaymentTerms by remember(initial) { mutableStateOf(initial.customerPaymentTerms) }
    var customerBankDetails by remember(initial) { mutableStateOf(initial.customerBankDetails) }

    fun applyCustomer(value: QuoteCustomerEntity) {
        customer = value
        customerName = value.name
        customerCompany = value.company
        customerContact = value.contact
        customerPhone = value.phone
        customerEmail = value.email
        customerAddress = value.address
        customerTradeTerms = value.dealMethod
        customerPaymentTerms = value.paymentMethod
        customerBankDetails = value.bankDetails
        showCustomer = true
    }

    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text("选择分享资料") },
        text = {
            Column(
                Modifier
                    .heightIn(max = 560.dp)
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Text("本次分享可以单独选择公开哪些信息。默认资料可在“图册与价格设置”中维护。", style = MaterialTheme.typography.bodySmall)
                ShareToggle("我的品牌 Logo", showSellerLogo) { showSellerLogo = it }
                ShareToggle("客户 Logo", showCustomerLogo) { showCustomerLogo = it }
                ShareToggle("我的个人信息", showSeller && showSellerPersonal) {
                    showSeller = true
                    showSellerPersonal = it
                }
                ShareToggle("我的公司信息", showSeller && showSellerCompany) {
                    showSeller = true
                    showSellerCompany = it
                }
                ShareToggle("客户信息", showCustomer) { showCustomer = it }
                ShareToggle("付款方式、交期和有效期", showPayment) { showPayment = it }
                ShareToggle("银行资料", showBank) { showBank = it }
                if (showCustomer) {
                    Spacer(Modifier.heightIn(min = 6.dp))
                    HorizontalDivider()
                    Text("选择客户档案", style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 8.dp))
                    if (customers.isEmpty()) {
                        Text("暂无客户档案，可在离线报价单中新增。", style = MaterialTheme.typography.bodySmall)
                    } else {
                        customers.forEach { item ->
                            Row(
                                Modifier
                                    .fillMaxWidth()
                                    .clickable { applyCustomer(item) }
                                    .padding(vertical = 3.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                RadioButton(selected = customer?.id == item.id, onClick = { applyCustomer(item) })
                                Column(Modifier.weight(1f)) {
                                    Text(item.name.ifBlank { "未命名客户" })
                                    val detail = listOf(item.company, item.contact, item.phone).filter(String::isNotBlank).joinToString(" · ")
                                    if (detail.isNotBlank()) Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                        }
                    }
                    if (customer == null && customerName.isNotBlank()) {
                        Text("已使用上次填写的客户资料", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
        },
        confirmButton = {
            TextButton(enabled = !busy, onClick = {
                onConfirm(
                    initial.copy(
                        showSeller = showSeller && (showSellerPersonal || showSellerCompany),
                        showSellerLogo = showSellerLogo,
                        showCustomerLogo = showCustomerLogo,
                        showSellerPersonal = showSellerPersonal,
                        showSellerCompany = showSellerCompany,
                        showCustomer = showCustomer,
                        showPayment = showPayment,
                        showBank = showBank,
                        customerName = customerName.trim(),
                        customerCompany = customerCompany.trim(),
                        customerContact = customerContact.trim(),
                        customerPhone = customerPhone.trim(),
                        customerEmail = customerEmail.trim(),
                        customerAddress = customerAddress.trim(),
                        customerTradeTerms = customerTradeTerms.trim(),
                        customerPaymentTerms = customerPaymentTerms.trim(),
                        customerBankDetails = customerBankDetails.trim(),
                    ),
                )
            }) { Text("生成分享图") }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onDismiss) { Text("取消") } },
    )
}

@Composable
private fun ShareToggle(label: String, checked: Boolean, onCheckedChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, modifier = Modifier.weight(1f))
        Switch(checked = checked, onCheckedChange = onCheckedChange)
    }
}
