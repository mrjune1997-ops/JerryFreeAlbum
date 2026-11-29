"""Compile the existing UI vocabulary plus customer document terminology."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Column order: English, Russian, Spanish, Portuguese, Arabic.
WORDS = {
    '公司确认': ['Company confirmation', 'Подтверждение компании', 'Confirmación de la empresa', 'Confirmação da empresa', 'تأكيد الشركة'],
    '电子章': ['Company stamp', 'Печать компании', 'Sello de la empresa', 'Carimbo da empresa', 'ختم الشركة'],
    '补充条款': ['Additional terms', 'Дополнительные условия', 'Condiciones adicionales', 'Condições adicionais', 'شروط إضافية'],
    '每件减免': ['Reduction per unit', 'Скидка за единицу', 'Descuento por unidad', 'Desconto por unidade', 'تخفيض لكل وحدة'],
    "绑定组合": ["Bundle", "Комплект", "Conjunto", "Conjunto", "مجموعة"],
    "潘俊杰": ["Pan Junjie", "Pan Junjie", "Pan Junjie", "Pan Junjie", "Pan Junjie"],
    "价格以正式报价单为准": ["Prices are subject to the confirmed quotation.", "Цены согласно подтверждённому предложению.", "Precios sujetos a la cotización confirmada.", "Preços sujeitos à cotação confirmada.", "الأسعار حسب العرض المعتمد."],
    "单位": ["Unit", "Ед.", "Unidad", "Unidade", "الوحدة"],
    "形式发票": ["PROFORMA INVOICE", "ПРОФОРМА-ИНВОЙС", "FACTURA PROFORMA", "FATURA PROFORMA", "فاتورة أولية"],
    "卖方": ["Seller", "Продавец", "Vendedor", "Vendedor", "البائع"],
    "买方": ["Buyer", "Покупатель", "Comprador", "Comprador", "المشتري"],
    "客户资料": ["Customer details", "Данные клиента", "Datos del cliente", "Dados do cliente", "بيانات العميل"],
    "成交方式": ["Trade terms", "Условия поставки", "Condiciones comerciales", "Condições comerciais", "شروط التجارة"],
    "银行信息": ["Bank details", "Банковские реквизиты", "Datos bancarios", "Dados bancários", "البيانات المصرفية"],
    "公司": ["Company", "Компания", "Empresa", "Empresa", "الشركة"],
    "地址": ["Address", "Адрес", "Dirección", "Endereço", "العنوان"],
    "电话": ["Phone", "Телефон", "Teléfono", "Telefone", "الهاتف"],
    "邮箱": ["Email", "Эл. почта", "Correo", "E-mail", "البريد الإلكتروني"],
    "付款方式": ["Payment terms", "Условия оплаты", "Condiciones de pago", "Condições de pagamento", "شروط الدفع"],
    "条款与付款": ["Terms & payment", "Условия и оплата", "Condiciones y pago", "Termos e pagamento", "الشروط والدفع"],
    "收款信息": ["Beneficiary bank details", "Реквизиты получателя", "Datos bancarios del beneficiario", "Dados bancários do beneficiário", "البيانات المصرفية للمستفيد"],
    "开户银行": ["Bank name", "Банк", "Banco", "Banco", "اسم البنك"],
    "账户名": ["Account name", "Получатель", "Titular", "Titular", "اسم الحساب"],
    "账号": ["Account number", "Номер счёта", "Número de cuenta", "Número da conta", "رقم الحساب"],
    "交期": ["Lead time", "Срок поставки", "Plazo de entrega", "Prazo de entrega", "مدة التسليم"],
    "报价有效期": ["Validity", "Срок действия", "Validez", "Validade", "صلاحية العرض"],
    "选购单": ["Quotation", "Предложение", "Cotización", "Cotação", "عرض أسعار"],
    "报价清单": ["Quotation", "Предложение", "Cotización", "Cotação", "عرض أسعار"],
    "产品清单": ["Product list", "Список товаров", "Lista de productos", "Lista de produtos", "قائمة المنتجات"],
    "产品分享": ["Product details", "Информация о товаре", "Detalles del producto", "Detalhes do produto", "تفاصيل المنتج"],
    "产品 / 型号": ["Product / Model", "Товар / Модель", "Producto / Modelo", "Produto / Modelo", "المنتج / الطراز"],
    "打印 / 另存为 PDF": ["Print / Save as PDF", "Печать / Сохранить PDF", "Imprimir / Guardar PDF", "Imprimir / Salvar PDF", "طباعة / حفظ PDF"],
    "按 Ctrl+P 可另存为 PDF；图片已随文件打包，转发这个 html 即可。": ["Press Ctrl+P to print or save as PDF. Images are embedded; this HTML file can be forwarded.", "Ctrl+P: печать или PDF. Изображения встроены в HTML.", "Ctrl+P para imprimir o guardar en PDF. Las imágenes están integradas en el HTML.", "Ctrl+P para imprimir ou salvar PDF. Imagens incorporadas no HTML.", "اضغط Ctrl+P للطباعة أو حفظ PDF. الصور مضمنة في ملف HTML."],
    "金额以双方确认的正式 PI 为准": ["Amounts are subject to the confirmed PI.", "Суммы согласно согласованной проформе.", "Importes sujetos a la PI confirmada.", "Valores sujeitos à PI confirmada.", "المبالغ حسب الفاتورة الأولية المعتمدة."],
    "这张选购单还没有项目": ["No items in this quotation", "Нет позиций", "Sin artículos", "Sem itens", "لا توجد عناصر"],
    "其中税额": ["Tax included", "Включая налог", "Impuesto incluido", "Imposto incluído", "الضريبة المشمولة"],
    "含税": ["tax included", "с налогом", "impuestos incluidos", "impostos incluídos", "شامل الضريبة"],
    "税额": ["Tax", "Налог", "Impuesto", "Imposto", "الضريبة"],
    "整单减免": ["Order discount", "Скидка на заказ", "Descuento del pedido", "Desconto do pedido", "خصم الطلب"],
    "合计金额": ["Total", "Итого", "Total", "Total", "الإجمالي"],
    "数量合计": ["Total quantity", "Общее количество", "Cantidad total", "Quantidade total", "إجمالي الكمية"],
    "数量": ["Quantity", "Количество", "Cantidad", "Quantidade", "الكمية"],
    "产品名称": ["Product", "Товар", "Producto", "Produto", "المنتج"],
    "型号": ["Model", "Модель", "Modelo", "Modelo", "الطراز"],
    "单价": ["Unit price", "Цена", "Precio unitario", "Preço unitário", "سعر الوحدة"],
    "小计": ["Subtotal", "Подытог", "Subtotal", "Subtotal", "المجموع الفرعي"],
    "运费": ["Freight", "Доставка", "Transporte", "Frete", "الشحن"],
    "合计": ["Total", "Итого", "Total", "Total", "الإجمالي"],
    "定金": ["Deposit", "Аванс", "Depósito", "Depósito", "العربون"],
    "尾款": ["Balance", "Остаток", "Saldo", "Saldo", "الرصيد"],
    "备注": ["Notes", "Примечания", "Notas", "Notas", "ملاحظات"],
    "单号": ["Order No.", "№ заказа", "N.º de pedido", "N.º do pedido", "رقم الطلب"],
    "日期": ["Date", "Дата", "Fecha", "Data", "التاريخ"],
    "币种": ["Currency", "Валюта", "Moneda", "Moeda", "العملة"],
    "客户": ["Customer", "Клиент", "Cliente", "Cliente", "العميل"],
    "图片": ["Image", "Фото", "Imagen", "Imagem", "صورة"],
    "无图": ["No image", "Нет фото", "Sin imagen", "Sem imagem", "لا توجد صورة"],
    "总报价": ["Total quotation", "Общая цена", "Cotización total", "Cotação total", "عرض السعر الإجمالي"],
    "询价": ["On request", "По запросу", "Consultar", "Sob consulta", "عند الطلب"],
    "套": ["set", "компл.", "juego", "conj.", "طقم"],
    "件": ["pcs", "шт.", "ud.", "un.", "قطعة"],
    "个": ["pcs", "шт.", "ud.", "un.", "قطعة"],
    "箱": ["carton", "коробка", "caja", "caixa", "كرتون"],
    "共": ["Items:", "Позиций:", "Artículos:", "Itens:", "العناصر:"],
    "项": ["items", "поз.", "artículos", "itens", "عناصر"],
    "款": ["products", "товаров", "productos", "produtos", "منتجات"],
    "生成": ["Generated", "Создано", "Generado", "Gerado", "تم الإنشاء"],
    "作者": ["Author", "Автор", "Autor", "Autor", "المؤلف"],
    "第": ["Installment", "Этап", "Cuota", "Parcela", "دفعة"],
    "期": ["", "", "", "", ""],
    "功率": ["Power", "Мощность", "Potencia", "Potência", "القدرة"],
    "瓦数": ["Wattage", "Мощность", "Potencia", "Potência", "القدرة"],
    "流明": ["Lumens", "Люмены", "Lúmenes", "Lúmens", "اللومن"],
    "色温": ["Color temperature", "Цветовая температура", "Temperatura de color", "Temperatura de cor", "درجة حرارة اللون"],
    "电压": ["Voltage", "Напряжение", "Voltaje", "Tensão", "الجهد"],
    "车灯": ["Automotive light", "Автомобильная лампа", "Luz de automóvil", "Luz automotiva", "مصباح سيارة"],
    "汽车大灯": ["Automotive headlight", "Автомобильная фара", "Faro de automóvil", "Farol automotivo", "مصباح أمامي للسيارة"],
    "未命名产品": ["Unnamed product", "Товар без названия", "Producto sin nombre", "Produto sem nome", "منتج بدون اسم"],
    "卖方签章": ["Seller (signature & stamp)", "Продавец (подпись и печать)", "Vendedor (firma y sello)", "Vendedor (assinatura e carimbo)", "البائع (التوقيع والختم)"],
    "买方签章": ["Buyer (signature & stamp)", "Покупатель (подпись и печать)", "Comprador (firma y sello)", "Comprador (assinatura e carimbo)", "المشتري (التوقيع والختم)"],
    "金额以最终确认为准，价格按出单日期报价。": ["Amounts are subject to final confirmation.  Prices quoted on the date of issue.", "Суммы подлежат окончательному подтверждению. Цены на дату выставления.", "Importes sujetos a confirmación final. Precios a la fecha de emisión.", "Valores sujeitos à confirmação final. Preços na data de emissão.", "المبالغ خاضعة للتأكيد النهائي. الأسعار بتاريخ الإصدار."],
}

SHEET_ALIASES = {
    "PROFORMA INVOICE": "形式发票", "Description": "产品名称", "Model": "型号",
    "Unit Price": "单价", "Qty": "数量", "Unit": "单位", "Amount": "小计",
    "To": "客户", "Date": "日期", "PI No.": "单号", "Tel": "电话",
    "Subtotal": "小计", "Order discount": "整单减免", "Freight": "运费",
    "Tax": "税额", "Tax (included)": "其中税额", "TOTAL": "合计",
    "Deposit": "定金", "Balance": "尾款", "Payment": "付款方式",
    "Lead time": "交期", "Validity": "报价有效期", "Bank": "开户银行",
    "Account name": "账户名", "Account No.": "账号",
    "Terms & payment": "条款与付款", "Bank details": "银行信息", "Note": "备注",
    "set": "套", "pc": "个", "ctn": "箱",
    "Seller (signature & stamp)": "卖方签章", "Buyer (signature & stamp)": "买方签章",
    "Amounts are subject to final confirmation.  Prices quoted on the date of issue.": "金额以最终确认为准，价格按出单日期报价。",
}

def build():
    base = json.loads((ROOT / "i18n/base.json").read_text(encoding="utf-8"))
    ui = json.loads((ROOT / "i18n/ui.json").read_text(encoding="utf-8"))
    out = {}
    for i, lang in enumerate(["en", "ru", "es", "pt", "ar"]):
        words = {source: base["strings"][lang].get(key, source) for key, source in base["strings"]["zh-Hans"].items()}
        words.update(ui[lang])
        words.update({source: values[i] for source, values in WORDS.items()})
        if lang != "en":
            words.update({alias: words[source] for alias, source in SHEET_ALIASES.items()})
        out[lang] = words
    dest = ROOT / "server/assets/export_i18n.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Export vocabulary compiled", dest)


if __name__ == "__main__":
    build()
