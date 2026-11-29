/* Customer files and PI history. This is a local desktop module; orders remain the source of truth. */
(function () {
  'use strict';
  var C = window.CustomerManager = {
    page: 0, limit: 25, query: '', status: 'active', customers: [], total: 0,
    selected: null, detail: null, orders: [], orderTotal: 0, orderOffset: 0,
    orderQuery: '', fromDate: '', toDate: '', currency: '', albumId: '',
    albums: [], listSeq: 0, orderSeq: 0, searchTimer: null, unlinked: [], unlinkedTotal: 0,
    unlinkedOffset: 0, unlinkedQuery: '', unlinkedIds: new Set(),
    creating: false, createExpanded: true, createPrevious: null
  };
  var $ = function (id) { return document.getElementById(id); };
  var h = function (v) { return escHtml(String(v == null ? '' : v)); };
  var a = function (v) { return escAttr(String(v == null ? '' : v)); };
  var api = function (path, method, body) { return PI141.api(path, method, body); };
  function money(cents, currency) {
    var amount = Number(cents || 0) / 100;
    try { return new Intl.NumberFormat(undefined, {style:'currency', currency:currency || 'CNY', maximumFractionDigits:2}).format(amount); }
    catch (_) { return (currency || '') + ' ' + amount.toFixed(2); }
  }
  function orderDate(order) { return order.order_date || (order.created_at || '').slice(0, 10) || '—'; }
  function safeSpec(spec) {
    if (!spec || typeof spec !== 'object') return '';
    return Object.keys(spec).filter(function (key) { return String(spec[key] == null ? '' : spec[key]).trim(); })
      .map(function (key) { return key + '：' + spec[key]; }).join('　·　');
  }
  function showDialog(title, body, width) {
    var d = $('customerDialog');
    if (!d) { d = document.createElement('dialog'); d.id = 'customerDialog'; document.body.appendChild(d); }
    d.style.width = width || 'min(760px,94vw)';
    d.innerHTML = '<div class="cm-dialog-head"><b>' + h(title) + '</b><button class="btn sm" onclick="CustomerManager.closeDialog()">关闭</button></div><div class="cm-dialog-body">' + body + '</div>';
    if (!d.open) d.showModal();
  }
  C.closeDialog = function () { var d = $('customerDialog'); if (d && d.open) d.close(); };
  C.error = function (error) { toast((error && error.message) || String(error)); };
  C.message = function (message) { var el = $('cmStatus'); if (el) el.textContent = message || ''; };

  C.open = async function () {
    try {
      if (!C.albums.length) { var result = await api('/api/albums'); C.albums = result.albums || []; }
      await C.loadCustomers();
      if (C.selected) await C.select(C.selected);
      else if (C.customers.length) await C.select(C.customers[0].id);
    } catch (error) { C.message('读取客户数据失败：' + error.message); }
  };
  C.loadCustomers = async function () {
    var seq = ++C.listSeq;
    var result = await api('/api/customers?q=' + encodeURIComponent(C.query.trim()) + '&status=' + encodeURIComponent(C.status) + '&limit=' + C.limit + '&offset=' + (C.page * C.limit));
    if (seq !== C.listSeq) return;
    C.customers = result.customers || []; C.total = result.total || 0;
    if (C.selected && !C.customers.some(function (item) { return item.id === C.selected; })) {
      if (C.customers.length) C.selected = C.customers[0].id;
      else { C.selected = null; C.detail = null; C.orders = []; }
    }
    C.drawCustomers(); C.drawDetail();
    C.message(C.total ? '共 ' + C.total + ' 位客户' : '还没有符合条件的客户。可以先新建档案，再关联已有 PI。');
  };
  C.search = function () {
    C.query = $('cmSearch').value; C.page = 0; clearTimeout(C.searchTimer);
    C.searchTimer = setTimeout(function () { C.loadCustomers().then(function () { if (C.selected) return C.select(C.selected); if (C.customers.length) return C.select(C.customers[0].id); }).catch(C.error); }, 180);
  };
  C.setStatus = function (status) {
    C.status = status; C.page = 0; C.selected = null; C.detail = null; C.orders = [];
    document.querySelectorAll('.cm-status-switch button').forEach(function (button) { button.classList.toggle('on', button.dataset.status === status); });
    C.loadCustomers().then(function () { if (C.customers.length) C.select(C.customers[0].id); }).catch(C.error);
  };
  C.pageBy = function (delta) {
    var pages = Math.max(1, Math.ceil(C.total / C.limit)); C.page = Math.max(0, Math.min(pages - 1, C.page + delta)); C.loadCustomers().catch(C.error);
  };
  C.select = async function (id) {
    C.selected = Number(id); ++C.orderSeq; C.orderOffset = 0; C.orderQuery = ''; C.fromDate = ''; C.toDate = ''; C.currency = ''; C.albumId = ''; C.orderTotal = 0;
    C.detail = null; C.orders = []; C.drawCustomers(); C.drawDetail();
    try { var result = await api('/api/customers/' + C.selected); if (C.selected !== Number(id)) return; C.detail = result; C.drawDetail(); await C.loadOrders(); }
    catch (error) { C.message('读取客户详情失败：' + error.message); }
  };
  C.loadOrders = async function () {
    if (!C.selected) return;
    var seq = ++C.orderSeq, params = new URLSearchParams();
    params.set('limit', String(C.limit)); params.set('offset', String(C.orderOffset));
    if (C.orderQuery.trim()) params.set('q', C.orderQuery.trim());
    if (C.fromDate) params.set('from_date', C.fromDate);
    if (C.toDate) params.set('to_date', C.toDate);
    if (C.currency) params.set('currency', C.currency);
    if (C.albumId) params.set('album_id', C.albumId);
    try { var result = await api('/api/customers/' + C.selected + '/orders?' + params.toString()); if (seq !== C.orderSeq) return; C.orders = result.orders || []; C.orderTotal = result.total || 0; C.drawOrders(); }
    catch (error) { C.message('读取 PI 历史失败：' + error.message); }
  };
  C.filterOrders = function () {
    C.orderQuery = $('cmOrderSearch').value; C.fromDate = $('cmFrom').value; C.toDate = $('cmTo').value;
    C.currency = $('cmCurrency').value; C.albumId = $('cmAlbum').value; C.orderOffset = 0; C.loadOrders();
  };
  C.ordersBy = function (delta) { C.orderOffset = Math.max(0, Math.min(Math.max(0, C.orderTotal - 1), C.orderOffset + delta * C.limit)); C.loadOrders(); };

  C.drawCustomers = function () {
    var host = $('cmCustomerList'); if (!host) return;
    host.innerHTML = C.customers.map(function (customer) {
      var active = customer.id === C.selected;
      return '<button type="button" class="cm-customer' + (active ? ' active' : '') + '" onclick="CustomerManager.select(' + customer.id + ')"><span class="cm-avatar">' + h((customer.name || '?').slice(0,1).toUpperCase()) + '</span><span class="cm-customer-copy"><b>' + h(customer.name) + '</b><small>' + h(customer.company || customer.contact || customer.phone || '未填写公司 / 联系方式') + '</small></span><span class="cm-count">' + Number(customer.order_count || 0) + '<small>PI</small></span></button>';
    }).join('') || '<div class="cm-list-empty">没有客户档案</div>';
    var pages = Math.max(1, Math.ceil(C.total / C.limit));
    $('cmCustomerPage').textContent = C.total ? (C.page + 1) + ' / ' + pages : '0 / 0';
    $('cmPrevCustomer').disabled = C.page <= 0; $('cmNextCustomer').disabled = C.page + 1 >= pages;
    document.querySelectorAll('.cm-status-switch button').forEach(function (button) { button.classList.toggle('on', button.dataset.status === C.status); });
  };
  C.drawDetail = function () {
    var host = $('cmDetail'); if (!host) return;
    if (C.creating) {
      host.innerHTML = '<section class="cm-new-card"><button type="button" class="cm-new-card-head" aria-expanded="' + (C.createExpanded ? 'true' : 'false') + '" onclick="CustomerManager.toggleCreate()"><span class="cm-avatar cm-new-avatar">＋</span><span class="cm-new-card-title"><b>新建客户档案</b><small>填写后即可查看客户与 PI 历史</small></span><span class="cm-card-toggle">' + (C.createExpanded ? '收起' : '展开') + '</span></button>' + (C.createExpanded ? '<div class="cm-new-card-body">' + C.customerForm(null, true) + '</div>' : '') + '</section>';
      return;
    }
    if (!C.detail || !C.detail.customer) { host.innerHTML = '<div class="cm-empty"><span>▣</span><b>' + (C.selected ? '正在读取客户档案…' : '选择一位客户开始查看') + '</b><p>客户档案与 PI 历史会集中显示在这里。</p>' + (!C.selected ? '<button type="button" class="btn primary" onclick="CustomerManager.create()">＋ 新建客户档案</button>' : '') + '</div>'; return; }
    var customer = C.detail.customer, summary = C.detail.summary || {}, archived = customer.status === 'archived';
    var currencies = summary.currencies || [];
    var moneyCards = currencies.map(function (item) { return '<div class="cm-stat cm-stat-money"><span>' + h(item.currency || '—') + ' PI 金额</span><b>' + h(money(item.total_cents, item.currency)) + '</b><small>' + Number(item.order_count || 0) + ' 张 PI</small></div>'; }).join('');
    var albumOptions = C.albums.map(function (album) { return '<option value="' + album.id + '">' + h(album.name) + '</option>'; }).join('');
    var currencyOptions = currencies.map(function (item) { return '<option value="' + a(item.currency) + '">' + h(item.currency) + '</option>'; }).join('');
    host.innerHTML = '<div class="cm-detail-head"><div class="cm-profile-head"><span class="cm-avatar cm-profile-avatar">' + h((customer.name || '?').slice(0,1).toUpperCase()) + '</span><div><div class="cm-eyebrow">客户档案</div><h2>' + h(customer.name) + (archived ? '<span class="cm-archived">已归档</span>' : '') + '</h2><p>' + h([customer.company, customer.contact, customer.country].filter(Boolean).join(' · ') || '尚未补充公司与联系人信息') + '</p></div></div><div class="cm-head-actions"><button class="btn" onclick="CustomerManager.edit(' + customer.id + ')">编辑档案</button>' + (archived ? '<button class="btn" onclick="CustomerManager.setArchived(false)">恢复客户</button>' : '<button class="btn" onclick="CustomerManager.linkDialog()">关联历史 PI</button><button class="btn primary" onclick="CustomerManager.newOrder()">＋ 新建 PI</button><button class="btn sm cm-more" onclick="CustomerManager.setArchived(true)">归档</button>') + '</div></div>' +
      '<div class="cm-stats"><div class="cm-stat"><span>历史 PI</span><b>' + Number(summary.order_count || 0) + '<small> 张</small></b><small>可按单号、日期、币种和画册查询</small></div><div class="cm-stat"><span>最近下单</span><b>' + h(summary.last_order_date || '—') + '</b><small>以 PI 日期为准</small></div>' + moneyCards + '</div>' +
      '<div class="cm-contact-row"><div><small>电话 / 邮箱</small><b>' + h([customer.phone, customer.email].filter(Boolean).join(' · ') || '—') + '</b></div><div><small>地址</small><b>' + h(customer.address || '—') + '</b></div><div><small>成交 / 付款</small><b>' + h([customer.trade_terms, customer.payment_terms].filter(Boolean).join(' · ') || '—') + '</b></div></div>' + (customer.note ? '<p class="cm-note">备注：' + h(customer.note) + '</p>' : '') +
      '<div class="cm-history-head"><div><h3>PI 历史</h3><span>每张单保留创建时的价格快照；复制后形成一张独立新单。</span></div><b id="cmHistoryCount">' + C.orderTotal + ' 张</b></div>' +
      '<div class="cm-filters"><input class="inp" id="cmOrderSearch" placeholder="搜索单号、标题、画册" value="' + a(C.orderQuery) + '" onkeydown="if(event.key===\'Enter\')CustomerManager.filterOrders()"><input class="inp" id="cmFrom" type="date" aria-label="开始日期" value="' + a(C.fromDate) + '"><span class="cm-date-sep">至</span><input class="inp" id="cmTo" type="date" aria-label="结束日期" value="' + a(C.toDate) + '"><select class="inp" id="cmCurrency" aria-label="币种"><option value="">所有币种</option>' + currencyOptions + '</select><select class="inp" id="cmAlbum" aria-label="画册"><option value="">所有画册</option>' + albumOptions + '</select><button class="btn" onclick="CustomerManager.filterOrders()">筛选</button></div>' +
      '<div class="cm-orders" id="cmOrders"></div><div class="cm-pager"><span id="cmOrderPage"></span><div><button class="btn sm" id="cmPrevOrder" onclick="CustomerManager.ordersBy(-1)">上一页</button><button class="btn sm" id="cmNextOrder" onclick="CustomerManager.ordersBy(1)">下一页</button></div></div>';
    $('cmCurrency').value = C.currency; $('cmAlbum').value = C.albumId; C.drawOrders();
  };
  C.drawOrders = function () {
    var host = $('cmOrders'); if (!host) return;
    host.innerHTML = C.orders.map(function (order) {
      var no = order.no || order.order_no || ('S' + String(order.id).padStart(4,'0'));
      return '<article class="cm-order"><button class="cm-order-main" onclick="CustomerManager.viewOrder(' + order.id + ')"><span class="cm-order-date">' + h(orderDate(order)) + '</span><span class="cm-order-title"><b>' + h(no) + '</b><small>' + h(order.title || 'PI') + ' · ' + h(order.album_name || '未知画册') + '</small></span><span class="cm-order-meta">' + Number(order.item_count || 0) + ' 项 · ' + Number(order.qty_total || 0) + ' 套</span><strong>' + h(money(order.total_cents, order.currency)) + '</strong><span class="cm-chevron">›</span></button><button class="btn sm" onclick="CustomerManager.copyOrder(' + order.id + ')">复制为新单</button></article>';
    }).join('') || '<div class="cm-history-empty">没有找到符合条件的 PI。新建订单后会自动出现在这里。</div>';
    var pages = Math.max(1, Math.ceil(C.orderTotal / C.limit));
    if ($('cmOrderPage')) $('cmOrderPage').textContent = C.orderTotal ? (Math.floor(C.orderOffset / C.limit) + 1) + ' / ' + pages + ' 页 · 显示 ' + (C.orderOffset + 1) + '–' + Math.min(C.orderOffset + C.orders.length, C.orderTotal) + ' 张' : '0 张';
    if ($('cmHistoryCount')) $('cmHistoryCount').textContent = C.orderTotal + ' 张';
    if ($('cmPrevOrder')) $('cmPrevOrder').disabled = C.orderOffset <= 0;
    if ($('cmNextOrder')) $('cmNextOrder').disabled = C.orderOffset + C.limit >= C.orderTotal;
  };

  C.customerForm = function (customer, inlineCreate) {
    customer = customer || {};
    var fields = [['name','客户名称','text','wide'],['company','公司','text',''],['contact','联系人','text',''],['phone','电话','tel',''],['email','邮箱','email',''],['country','国家 / 地区','text',''],['address','地址','textarea','wide'],['language','常用 PI 语种','language',''],['trade_terms','成交方式','text',''],['payment_terms','付款方式','text',''],['bank_info','银行信息','textarea','wide'],['note','备注','textarea','wide']];
    var content = fields.map(function (field) {
      var value = String(customer[field[0]] || ''), cls = field[3] ? ' cm-wide' : '', input;
      if (field[2] === 'textarea') input = '<textarea class="inp" name="' + field[0] + '" maxlength="2000">' + h(value) + '</textarea>';
      else if (field[2] === 'language') input = '<select class="inp" name="language">' + [['zh-Hans','简体中文'],['en','English'],['ru','Русский'],['es','Español'],['pt','Português'],['ar','العربية']].map(function (item) { return '<option value="' + item[0] + '"' + ((value || 'zh-Hans') === item[0] ? ' selected' : '') + '>' + item[1] + '</option>'; }).join('') + '</select>';
      else input = '<input class="inp" name="' + field[0] + '" type="' + field[2] + '" maxlength="300" value="' + a(value) + '">';
      return '<label class="cm-field' + cls + '"><span>' + field[1] + (field[0] === 'name' ? ' <i>*</i>' : '') + '</span>' + (field[0] === 'name' && !customer.id ? input.replace('<input ', '<input required ') : input) + '</label>';
    }).join('');
    return '<form id="cmCustomerForm" class="cm-form" onsubmit="return CustomerManager.saveCustomer(event,' + (customer.id || 'null') + ')">' + content + '<div class="cm-form-actions"><span id="cmFormError" role="status"></span><button type="button" class="btn" onclick="' + (inlineCreate ? 'CustomerManager.cancelCreate()' : 'CustomerManager.closeDialog()') + '">取消</button><button class="btn primary" type="submit">保存档案</button></div></form>';
  };
  C.create = function () { C.createPrevious = C.selected; C.creating = true; C.createExpanded = true; C.selected = null; C.detail = null; C.orders = []; C.drawCustomers(); C.drawDetail(); var field = document.querySelector('#cmCustomerForm [name="name"]'); if (field) field.focus(); };
  C.toggleCreate = function () { C.createExpanded = !C.createExpanded; C.drawDetail(); };
  C.cancelCreate = function () { var previous = C.createPrevious; C.createPrevious = null; C.creating = false; C.drawCustomers(); if (previous) C.select(previous); else C.drawDetail(); };
  C.edit = function (id) { var customer = C.detail && C.detail.customer; if (customer && customer.id === Number(id)) showDialog('编辑客户档案', C.customerForm(customer)); };
  C.saveCustomer = async function (event, id) {
    event.preventDefault(); var form = $('cmCustomerForm'), body = {};
    new FormData(form).forEach(function (value, key) { body[key] = String(value).trim(); });
    var error = $('cmFormError'), button = form.querySelector('[type=submit]'); button.disabled = true;
    try { var result = await api(id ? '/api/customers/' + id : '/api/customers', id ? 'PATCH' : 'POST', body); if (id) C.closeDialog(); else { C.creating = false; C.createPrevious = null; } C.page = 0; C.query = ''; $('cmSearch').value = ''; await C.loadCustomers(); await C.select(result.customer.id); toast(id ? '客户档案已保存' : '客户档案已创建'); }
    catch (failure) { error.textContent = failure.message; button.disabled = false; }
    return false;
  };
  C.setArchived = async function (archived) {
    var customer = C.detail && C.detail.customer; if (!customer) return;
    if (archived && !confirm('归档“' + customer.name + '”？历史 PI 会继续保留，也可以随时恢复。')) return;
    try { await api('/api/customers/' + customer.id, 'PATCH', {status:archived ? 'archived' : 'active'}); C.selected = null; C.detail = null; C.page = 0; await C.loadCustomers(); if (C.customers.length) await C.select(C.customers[0].id); toast(archived ? '客户已归档，历史 PI 保留' : '客户档案已恢复'); }
    catch (error) { C.error(error); }
  };
  C.newOrder = function () {
    var customer = C.detail && C.detail.customer; if (!customer || customer.status !== 'active') return;
    if (!C.albums.length) { toast('请先创建或导入画册'); return; }
    var options = C.albums.map(function (album) { return '<option value="' + album.id + '"' + (curAlbum && curAlbum.id === album.id ? ' selected' : '') + '>' + h(album.name) + '</option>'; }).join('');
    showDialog('为 ' + customer.name + ' 新建 PI', '<p class="cm-dialog-hint">客户资料会自动带入新单；产品、报价与付款条件可继续在单据中调整。</p><label class="cm-field cm-wide"><span>选择画册</span><select id="cmNewAlbum" class="inp">' + options + '</select></label><label class="cm-field cm-wide"><span>PI 标题（可留空）</span><input id="cmNewTitle" class="inp" maxlength="120" placeholder="留空时按画册和日期自动命名"></label><div class="cm-form-actions"><span id="cmNewError" role="status"></span><button class="btn" onclick="CustomerManager.closeDialog()">取消</button><button class="btn primary" onclick="CustomerManager.createOrder()">新建并打开</button></div>');
  };
  C.createOrder = async function () {
    var customer = C.detail && C.detail.customer, album = Number($('cmNewAlbum').value), title = $('cmNewTitle').value.trim();
    try { var result = await api('/api/customers/' + customer.id + '/orders', 'POST', {album_id:album, title:title}); C.closeDialog(); toast('已创建新 PI，客户资料已带入'); await C.openOrder(result.order.id, result.order.album_id); }
    catch (error) { $('cmNewError').textContent = error.message; }
  };
  C.viewOrder = async function (id) {
    showDialog('正在读取 PI…', '<div class="cm-loading">正在载入订单详情</div>', 'min(1080px,96vw)');
    try { C.renderOrder(await api('/api/selections/' + id)); } catch (error) { C.closeDialog(); C.error(error); }
  };
  C.renderOrder = function (result) {
    var order = result.order || {}, items = result.items || [], currency = result.currency || order.currency || 'CNY';
    var rows = items.map(function (item) { return '<tr><td><b>' + h(item.product_sku || '') + '</b><small>' + h(item.product_name || '') + '</small></td><td>' + h(item.variant_label || item.variant_name || item.variant_code || '—') + '</td><td>' + h(safeSpec(item.spec) || '—') + '</td><td>' + Number(item.qty || 0) + ' ' + h(item.unit || '套') + '</td><td>' + h(money(item.effective_unit_cents, currency)) + '</td><td>' + h(money(item.subtotal_cents, currency)) + '</td></tr>'; }).join('');
    var no = order.no || order.order_no || ('S' + String(order.id).padStart(4,'0'));
    var amounts = '<div class="cm-order-summary"><div><small>订单编号</small><b>' + h(no) + '</b></div><div><small>PI 日期</small><b>' + h(orderDate(order)) + '</b></div><div><small>画册</small><b>' + h(result.album && result.album.name) + '</b></div><div><small>项目 / 数量</small><b>' + Number(result.count || 0) + ' 项 · ' + Number(result.qty_total || 0) + ' 套</b></div><div class="cm-total"><small>PI 合计</small><b>' + h(money(result.total_cents, currency)) + '</b></div></div>';
    var body = '<div class="cm-order-toolbar"><div><div class="cm-eyebrow">历史价格快照</div><h2>' + h(order.title || no) + '</h2><p>' + h(order.customer || '') + ' · ' + h(currency) + '</p></div><div><button class="btn" onclick="CustomerManager.copyOrder(' + order.id + ')">复制为新单</button><button class="btn primary" onclick="CustomerManager.openOrder(' + order.id + ',' + order.album_id + ')">打开并编辑</button></div></div>' + amounts + '<div class="cm-order-table-wrap"><table class="cm-order-table"><thead><tr><th>产品</th><th>型号</th><th>参数</th><th>数量</th><th>单价</th><th>小计</th></tr></thead><tbody>' + (rows || '<tr><td colspan="6" class="cm-history-empty">这张 PI 还没有产品明细</td></tr>') + '</tbody></table></div>' + (order.note ? '<p class="cm-note">订单备注：' + h(order.note) + '</p>' : '');
    showDialog('PI ' + no, body, 'min(1080px,96vw)');
  };
  C.openOrder = async function (selectionId, albumId) {
    var album = C.albums.find(function (item) { return item.id === Number(albumId); }) || (window.ALBUMS || []).find(function (item) { return item.id === Number(albumId); });
    if (!album) { C.error(new Error('订单所关联的画册不存在')); return; }
    try {
      if (typeof flushAllSync === 'function') flushAllSync();
      curAlbum = {id:album.id, name:album.name, cur:album.base_currency}; BASE_CUR = album.base_currency;
      ALBUM_CNT = album.product_count || 0; ALBUM_UNPRICED = album.unpriced_count || 0;
      if (QUOTE_CUR === BASE_CUR) QUOTE_CUR = BASE_CUR === 'USD' ? 'CNY' : 'USD';
      PACK_DONE = null; GAPS = {summary:null, gaps:[], unclaimed:[]};
      await loadProducts(album.id); SEL.aid = album.id; SEL.sid = Number(selectionId); C.closeDialog(); go('select');
    } catch (error) { C.error(error); }
  };
  C.copyOrder = async function (id) {
    var button = document.activeElement; if (button) button.disabled = true;
    try { var result = await api('/api/selections/' + id + '/copy', 'POST', {}); toast('已复制为独立新 PI，原单未修改'); await C.openOrder(result.order.id, result.order.album_id); }
    catch (error) { C.error(error); if (button) button.disabled = false; }
  };
  C.linkDialog = async function () {
    C.unlinkedOffset = 0; C.unlinkedQuery = ''; C.unlinkedIds.clear();
    showDialog('关联已有 PI', '<p class="cm-dialog-hint">只关联客户关系，不会改写历史 PI 上保存的客户资料、币种或金额快照。</p><div class="cm-link-search"><input class="inp" id="cmUnlinkedSearch" placeholder="按单号、标题或画册搜索" onkeydown="if(event.key===\'Enter\')CustomerManager.loadUnlinked()"><button class="btn" onclick="CustomerManager.loadUnlinked()">搜索</button></div><div id="cmUnlinkedList" class="cm-unlinked-list"></div><div class="cm-link-actions"><span id="cmUnlinkedPage"></span><button class="btn sm" onclick="CustomerManager.unlinkedPage(-1)">上一页</button><button class="btn sm" onclick="CustomerManager.unlinkedPage(1)">下一页</button><button class="btn primary" onclick="CustomerManager.linkSelected()">关联所选 PI</button></div>');
    await C.loadUnlinked();
  };
  C.loadUnlinked = async function () {
    C.unlinkedQuery = $('cmUnlinkedSearch').value.trim();
    try {
      var result = await api('/api/customer-unlinked-orders?q=' + encodeURIComponent(C.unlinkedQuery) + '&limit=' + C.limit + '&offset=' + C.unlinkedOffset);
      C.unlinked = result.orders || []; C.unlinkedTotal = result.total || 0;
      $('cmUnlinkedList').innerHTML = C.unlinked.map(function (order) { var checked = C.unlinkedIds.has(order.id); return '<label class="cm-unlinked-row"><input type="checkbox" ' + (checked ? 'checked ' : '') + 'onchange="CustomerManager.toggleUnlinked(' + order.id + ',this.checked)"><span><b>' + h(order.no || order.order_no || ('S' + String(order.id).padStart(4,'0'))) + ' · ' + h(order.title || 'PI') + '</b><small>' + h(orderDate(order)) + ' · ' + h(order.album_name) + '</small></span><strong>' + h(money(order.total_cents, order.currency)) + '</strong></label>'; }).join('') || '<div class="cm-history-empty">没有待关联的订单</div>';
      $('cmUnlinkedPage').textContent = C.unlinkedTotal ? (C.unlinkedOffset + 1) + '–' + Math.min(C.unlinkedOffset + C.unlinked.length, C.unlinkedTotal) + ' / ' + C.unlinkedTotal : '0 张';
    } catch (error) { C.error(error); }
  };
  C.toggleUnlinked = function (id, checked) { if (checked) C.unlinkedIds.add(Number(id)); else C.unlinkedIds.delete(Number(id)); };
  C.unlinkedPage = function (delta) { C.unlinkedOffset = Math.max(0, Math.min(Math.max(0, C.unlinkedTotal - 1), C.unlinkedOffset + delta * C.limit)); C.loadUnlinked(); };
  C.linkSelected = async function () {
    if (!C.unlinkedIds.size) { toast('请先勾选要关联的 PI'); return; }
    try { var ids = Array.from(C.unlinkedIds); await api('/api/customers/' + C.selected + '/link-orders', 'POST', {order_ids:ids}); C.closeDialog(); toast('已关联 ' + ids.length + ' 张历史 PI'); await C.select(C.selected); await C.loadCustomers(); }
    catch (error) { C.error(error); }
  };

  function install() {
    var compare = document.querySelector('.nav button[data-p="compare"]'), nav = document.createElement('button');
    nav.type = 'button'; nav.dataset.p = 'customers';
    nav.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20v-1.5A4.5 4.5 0 0 1 7 14h4a4.5 4.5 0 0 1 4.5 4.5V20M16 5a3.5 3.5 0 0 1 0 6.8M18 14.5a4.5 4.5 0 0 1 3.5 4.2V20"/></svg>客户管理';
    nav.onclick = function () { go('customers'); };
    if (compare) compare.after(nav); else document.querySelector('.nav').appendChild(nav);
    var page = document.createElement('section'); page.id = 'p-customers'; page.className = 'page';
    page.innerHTML = '<div class="cm-shell"><aside class="cm-sidebar"><div class="cm-side-head"><div><div class="cm-eyebrow">客户与 PI 台账</div><h2>客户管理</h2></div><button class="btn primary" onclick="CustomerManager.create()">＋ 新建</button></div><input class="inp cm-search" id="cmSearch" placeholder="搜索客户、公司、电话" oninput="CustomerManager.search()"><div class="cm-status-switch"><button data-status="active" class="on" onclick="CustomerManager.setStatus(\'active\')">正常</button><button data-status="archived" onclick="CustomerManager.setStatus(\'archived\')">已归档</button><button data-status="all" onclick="CustomerManager.setStatus(\'all\')">全部</button></div><div class="cm-customer-list" id="cmCustomerList"></div><div class="cm-pager cm-list-pager"><button class="btn sm" id="cmPrevCustomer" onclick="CustomerManager.pageBy(-1)">‹</button><span id="cmCustomerPage"></span><button class="btn sm" id="cmNextCustomer" onclick="CustomerManager.pageBy(1)">›</button></div><p id="cmStatus" class="cm-status" role="status" aria-live="polite"></p></aside><main class="cm-main"><div id="cmDetail"></div></main></div>';
    document.querySelector('.page-wrap').appendChild(page); titles.customers = '客户管理'; stepMap.customers = -1;
    var oldGo = window.go; window.go = function (name) { var result = oldGo.apply(this, arguments); if (name === 'customers') C.open(); return result; };
    C.drawCustomers(); C.drawDetail();
  }
  install();
})();
