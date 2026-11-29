package com.jerry.freealbum.ui.share

import android.content.Context

/**
 * 本机分享资料。字段对应 Windows PI 的 profile/customer 输出字段，
 * 只保存用户明确填写或选择的内容，不参与画册同步。
 */
data class SharePublicInfo(
    val sellerName: String = "",
    val sellerTitle: String = "",
    val sellerCompany: String = "",
    val sellerPhone: String = "",
    val sellerWhatsapp: String = "",
    val sellerEmail: String = "",
    val sellerAddress: String = "",
    val paymentTerms: String = "",
    val leadTime: String = "",
    val validity: String = "",
    val bankName: String = "",
    val bankAccountName: String = "",
    val bankAccount: String = "",
    val bankSwift: String = "",
    val customerName: String = "",
    val customerCompany: String = "",
    val customerContact: String = "",
    val customerPhone: String = "",
    val customerEmail: String = "",
    val customerAddress: String = "",
    val customerTradeTerms: String = "",
    val customerPaymentTerms: String = "",
    val customerBankDetails: String = "",
    val showSeller: Boolean = true,
    val showSellerLogo: Boolean = true,
    val showCustomerLogo: Boolean = false,
    val showSellerPersonal: Boolean = true,
    val showSellerCompany: Boolean = true,
    val showCustomer: Boolean = false,
    val showPayment: Boolean = false,
    val showBank: Boolean = false,
) {
    val sellerLine: String
        get() = listOf(sellerName, sellerTitle, sellerCompany).filter(String::isNotBlank).joinToString(" · ")
    val sellerPersonalLine: String
        get() = listOf(sellerName, sellerTitle).filter(String::isNotBlank).joinToString(" · ")
    val sellerCompanyLine: String
        get() = sellerCompany.trim()
    val sellerContactLine: String
        get() = listOf(sellerPhone, sellerWhatsapp, sellerEmail).filter(String::isNotBlank).distinct().joinToString(" · ")
    val customerLine: String
        get() = listOf(customerName, customerCompany, customerContact).filter(String::isNotBlank).joinToString(" · ")
    val customerContactLine: String
        get() = listOf(customerPhone, customerEmail).filter(String::isNotBlank).distinct().joinToString(" · ")
    val paymentLines: List<String>
        get() = listOf(
            paymentTerms.takeIf(String::isNotBlank)?.let { "付款方式：$it" },
            leadTime.takeIf(String::isNotBlank)?.let { "交期：$it" },
            validity.takeIf(String::isNotBlank)?.let { "报价有效期：$it" },
            customerTradeTerms.takeIf { showPayment && it.isNotBlank() }?.let { "成交方式：$it" },
            customerPaymentTerms.takeIf { showPayment && it.isNotBlank() }?.let { "客户付款方式：$it" },
        ).filterNotNull()
    val bankLines: List<String>
        get() = buildList {
            bankName.takeIf(String::isNotBlank)?.let { add("开户银行：$it") }
            bankAccountName.takeIf(String::isNotBlank)?.let { add("账户名：$it") }
            bankAccount.takeIf(String::isNotBlank)?.let { add("账号：$it") }
            bankSwift.takeIf(String::isNotBlank)?.let { add("SWIFT/BIC：$it") }
            customerBankDetails.takeIf { showCustomer && showBank && it.isNotBlank() }?.let { add("客户银行资料：$it") }
        }
}

class ShareProfileStore(context: Context) {
    private val prefs = context.getSharedPreferences("share_profile", Context.MODE_PRIVATE)

    fun load(): SharePublicInfo = SharePublicInfo(
        sellerName = prefs.s("seller_name"), sellerTitle = prefs.s("seller_title"),
        sellerCompany = prefs.s("seller_company"), sellerPhone = prefs.s("seller_phone"),
        sellerWhatsapp = prefs.s("seller_whatsapp"), sellerEmail = prefs.s("seller_email"),
        sellerAddress = prefs.s("seller_address"), paymentTerms = prefs.s("payment_terms"),
        leadTime = prefs.s("lead_time"), validity = prefs.s("validity"),
        bankName = prefs.s("bank_name"), bankAccountName = prefs.s("bank_account_name"),
        bankAccount = prefs.s("bank_account"), bankSwift = prefs.s("bank_swift"),
        customerName = prefs.s("customer_name"), customerCompany = prefs.s("customer_company"),
        customerContact = prefs.s("customer_contact"), customerPhone = prefs.s("customer_phone"),
        customerEmail = prefs.s("customer_email"), customerAddress = prefs.s("customer_address"),
        customerTradeTerms = prefs.s("customer_trade_terms"),
        customerPaymentTerms = prefs.s("customer_payment_terms"),
        customerBankDetails = prefs.s("customer_bank_details"),
        showSeller = prefs.getBoolean("show_seller", true),
        showSellerLogo = prefs.getBoolean("show_seller_logo", true),
        showCustomerLogo = prefs.getBoolean("show_customer_logo", false),
        showSellerPersonal = prefs.getBoolean("show_seller_personal", true),
        showSellerCompany = prefs.getBoolean("show_seller_company", true),
        showCustomer = prefs.getBoolean("show_customer", false),
        showPayment = prefs.getBoolean("show_payment", false),
        showBank = prefs.getBoolean("show_bank", false),
    )

    fun save(info: SharePublicInfo) {
        prefs.edit()
            .putString("seller_name", info.sellerName.trim())
            .putString("seller_title", info.sellerTitle.trim())
            .putString("seller_company", info.sellerCompany.trim())
            .putString("seller_phone", info.sellerPhone.trim())
            .putString("seller_whatsapp", info.sellerWhatsapp.trim())
            .putString("seller_email", info.sellerEmail.trim())
            .putString("seller_address", info.sellerAddress.trim())
            .putString("payment_terms", info.paymentTerms.trim())
            .putString("lead_time", info.leadTime.trim())
            .putString("validity", info.validity.trim())
            .putString("bank_name", info.bankName.trim())
            .putString("bank_account_name", info.bankAccountName.trim())
            .putString("bank_account", info.bankAccount.trim())
            .putString("bank_swift", info.bankSwift.trim())
            .putString("customer_name", info.customerName.trim())
            .putString("customer_company", info.customerCompany.trim())
            .putString("customer_contact", info.customerContact.trim())
            .putString("customer_phone", info.customerPhone.trim())
            .putString("customer_email", info.customerEmail.trim())
            .putString("customer_address", info.customerAddress.trim())
            .putString("customer_trade_terms", info.customerTradeTerms.trim())
            .putString("customer_payment_terms", info.customerPaymentTerms.trim())
            .putString("customer_bank_details", info.customerBankDetails.trim())
            .putBoolean("show_seller", info.showSeller)
            .putBoolean("show_seller_logo", info.showSellerLogo)
            .putBoolean("show_customer_logo", info.showCustomerLogo)
            .putBoolean("show_seller_personal", info.showSellerPersonal)
            .putBoolean("show_seller_company", info.showSellerCompany)
            .putBoolean("show_customer", info.showCustomer)
            .putBoolean("show_payment", info.showPayment)
            .putBoolean("show_bank", info.showBank)
            .apply()
    }

    private fun android.content.SharedPreferences.s(key: String) = getString(key, "").orEmpty()
}
