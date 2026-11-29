/* Offline desktop enhancements. Keep legacy public names and native page structure. */
(function () {
  'use strict';
  var F = window.F140 = {tags: [], params: {}, filters: [], searchIds: null, sort: 'relevance', seq: 0, selectedVariant: null};
  var $ = function (id) { return document.getElementById(id); };
  var h = function (s) { return escHtml(String(s == null ? '' : s)); };
  var attr = function (s) { return escAttr(String(s == null ? '' : s)); };
  var product = function () { return productById(curPid); };
  var aid = function () { return curAlbum && curAlbum.id; };
  var error = function (e) { toast(e.message || String(e)); };
  F.api = async function (path, method, data) {
    var res = await fetch(FX_API + path, {method: method || 'GET', cache: 'no-store',
      headers: data ? {'Content-Type': 'application/json'} : {}, body: data ? JSON.stringify(data) : undefined});
    var j = await res.json();
    if (!res.ok || j.ok === false) throw new Error((j.error && j.error.message) || j.detail || '操作失败');
    return j;
  };
  function button(text, action, extra) { return '<button type="button" class="btn sm" '+(extra || '')+' onclick="'+action+'">'+text+'</button>'; }
  function input(id, value, type) { return '<input class="inp" id="'+id+'" type="'+(type || 'text')+'" value="'+attr(value)+'">'; }
  function field(label, html) { return '<label class="f140-field"><span>'+label+'</span>'+html+'</label>'; }
  function modal(title, html, wide) {
    var d = $('f140Dialog');
    if (!d) {
      d = document.createElement('dialog'); d.id = 'f140Dialog'; document.body.appendChild(d);
      d.addEventListener('click', function (e) { if (e.target === d) { var r=d.getBoundingClientRect(); if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)d.close(); } });
    }
    d.style.width = wide ? '980px' : '670px';
    d.innerHTML = '<div class="f140-head"><b>'+h(title)+'</b>'+button('关闭', "document.getElementById('f140Dialog').close()")+'</div><div class="f140-body">'+html+'</div>';
    if (!d.open) d.showModal();
  }
  F.close = function () { $('f140Dialog').close(); };
  F.reloadTags = async function () { F.tags = (await F.api('/api/param-tags?include_merged=true')).tags; return F.tags; };
  F.tag = function (name) { var key=String(name).toLowerCase(); return F.tags.find(function(t){return [t.name].concat(t.aliases).some(function(n){return n.toLowerCase()===key;});}); };
  F.label = function (name) { var known=SPEC_LABELS.find(function(x){return x[0]===name;}); return known ? known[1]+' ('+name+')' : name; };
  F.accept = function (p) {
    var old=productById(p.id); if(old) Object.assign(old,p);
    if(p.id===curPid){ renderSpecRows(p.spec); renderVariants(p); F.detail(); recalcPrice(); }
    renderProductList();
  };
  F.refresh = async function () { if(aid()) await loadProducts(aid(),curPid); if(F.searchIds) F.search(); };

  /* The same pure formatter serves list, detail, search and quotation picking. */
  F.amount = function (p, rule) {
    if(!p)return null;
    var value;
    if(p.pricing_mode==='lump_sum') value=p.lump_type==='fixed'?p.lump_price_cents:p.lump_type==='range'?p.lump_min_cents:null;
    else {
      var prices=(p.variants||[]).map(function(v){return v.price_override_cents!=null?v.price_override_cents:v.price_base_cents;}).filter(function(v){return v!=null;});
      value=prices.length?Math.min.apply(null,prices):p.price_override_cents!=null?p.price_override_cents:p.price_base_cents;
    }
    return value==null?null:Math.round(value*(1+Number(rule==null?RULE_PCT:rule)/100));
  };
  F.price = function (p, rule, currency) {
    if(!p)return '—';
    rule=rule==null?RULE_PCT:Number(rule);currency=currency||BASE_CUR;
    if(p.pricing_mode==='lump_sum') {
      if(p.lump_type==='negotiable')return '面议';
      if(p.lump_type==='range')return p.lump_min_cents!=null&&p.lump_max_cents!=null?fmtMoney(F.amount(p,rule),currency)+'–'+fmtMoney(Math.round(p.lump_max_cents*(1+rule/100)),currency):'—';
    }
    var c=F.amount(p,rule); return c==null?(p.pricing_mode==='lump_sum'?'—':'面议'):fmtMoney(c,currency)+((p.pricing_mode!=='lump_sum'&&(p.variants||[]).length>1)?' 起':'');
  };
  window.finalCents=F.amount;
  window.rowPriceParts=function(p){return {cls:F.amount(p)==null?'p off':'p',full:F.price(p),plain:F.price(p)};};
  var oldRecalc=window.recalcPrice;
  window.recalcPrice=function(){oldRecalc.apply(this,arguments); var p=product(); if(!p)return;
    if($('qMain'))$('qMain').textContent=F.price(p);
    if($('cc3'))$('cc3').textContent=F.price(p);
    if(p.pricing_mode==='lump_sum') {
      var c=F.amount(p),projected=c==null?null:project(c,BASE_CUR,QUOTE_CUR);
      if($('qSub'))$('qSub').textContent=projected&&projected.ok?fmtMoney(Math.round(projected.value*100),QUOTE_CUR)+' · 外币折算':'总报价 · '+(p.lump_note||'');
      if($('psecond'))$('psecond').value=projected&&projected.ok?projected.value.toFixed(2):'—';
      if($('cc1'))$('cc1').textContent='总报价 · '+BASE_CUR;
      if($('cc4'))$('cc4').textContent=String(RULE_PCT)+'%';
      if($('cc2'))$('cc2').textContent=projected&&projected.ok?projected.value.toFixed(2):'—';
      if($('cc5'))$('cc5').textContent=projected&&projected.ok?fmtMoney(Math.round(projected.value*100),QUOTE_CUR):'—';
    }
  };

  window.renderSpec=function(spec){
    var box=$('specBox'); if(!box)return;
    box.innerHTML=Object.keys(spec||{}).map(function(k){return '<div class="spec-k">'+h(F.label(k))+'</div><div class="spec-v" data-i18n-skip>'+h(spec[k])+'</div>';}).join('')||'<div class="spec-empty">暂无参数</div>';
  };
  window.renderSpecRows=function(spec){
    var host=$('specRows'); if(!host)return;
    var keys=Object.keys(spec||{});
    host.innerHTML=keys.map(function(k){var t=F.tag(k); return '<div class="param-row" data-k="'+attr(k)+'" data-tag="'+attr(t?t.id:'')+'">'
      +'<input class="inp spk" readonly title="在标签库中统一改名" value="'+attr(F.label(k))+'">'
      +'<input class="inp spv" aria-label="'+attr(k)+' 参数值" value="'+attr(spec[k])+'" onchange="F140.value(this)" onkeydown="if(event.key===\'Enter\')this.blur()">'
      +'<span class="f140-unit">'+h(t?t.unit:'')+'</span><button class="del-x" type="button" aria-label="删除参数" onclick="F140.removeParam(this)">×</button></div>';}).join('');
    if($('specCount'))$('specCount').textContent=keys.length;
    if($('specEmptyHint'))$('specEmptyHint').style.display=keys.length?'none':'';
  };
  F.value=async function(el){
    var row=el.closest('.param-row'), t=F.tag(row.dataset.k),p=product(); if(!t||!p)return;
    try{var j=await F.api('/api/products/'+p.id+'/params','POST',{tag_id:t.id,value:el.value,replace:true});el.classList.remove('invalid'); F.accept(j.product);}
    catch(e){el.classList.add('invalid');el.setAttribute('aria-invalid','true');el.focus();error(e);}
  };
  F.removeParam=async function(el){var row=el.closest('.param-row'),t=F.tag(row.dataset.k);if(!t)return;
    try{F.accept((await F.api('/api/products/'+curPid+'/params','POST',{tag_id:t.id,delete:true})).product);}catch(e){error(e);}
  };
  window.addSpecRow=function(){
    if(!product()){toast('先选中一个产品');return;}
    if($('f140NewParam')){$('f140TagInput').focus();return;}
    var row=document.createElement('div');row.id='f140NewParam';row.className='f140-new';
    row.innerHTML='<div class="f140-picker"><input class="inp" id="f140TagInput" placeholder="选择或新建标签" oninput="F140.picker()" onfocus="F140.picker()" onkeydown="if(event.key===\'Enter\'){event.preventDefault();F140.chooseInput()}"><div id="f140Options" role="listbox"></div></div>'
      +'<input class="inp" id="f140ValueInput" placeholder="数值，如 12V" onkeydown="if(event.key===\'Enter\')F140.addParam()">'
      +'<span id="f140Unit"></span>'+button('添加','F140.addParam()');
    $('specRows').appendChild(row); $('specEmptyHint').style.display='none';$('f140TagInput').focus();
  };
  F.picker=function(){var q=$('f140TagInput').value.toLowerCase(),list=F.tags.filter(function(t){return t.status==='active'&&[t.name].concat(t.aliases).some(function(n){return n.toLowerCase().indexOf(q)>=0;});});
    $('f140Options').innerHTML=(q&&!F.tag(q)?button('＋ 新建标签：'+h(q),'F140.newTagFromPicker()'):'')+list.slice(0,q?30:8).map(function(t){return button(h(F.label(t.name))+(t.unit?' · '+h(t.unit):''),"F140.chooseTag('"+t.id+"')");}).join('');
  };
  F.chooseTag=function(tid){var t=F.tags.find(function(x){return x.id===tid;}),p=product();
    if(t&&p&&Object.keys(p.spec||{}).some(function(k){var old=F.tag(k);return old&&old.id===tid;})){
      var row=Array.from($('specRows').querySelectorAll('.param-row')).find(function(r){return r.dataset.tag===tid;});
      if(row)row.querySelector('.spv').focus();toast('已有该标签，保留原值');return false;
    }
    if(t){$('f140TagInput').value=t.name;$('f140TagInput').dataset.id=tid;$('f140Unit').textContent=t.unit;$('f140Options').innerHTML='';$('f140ValueInput').focus();}return true;
  };
  F.chooseInput=function(){var t=F.tag($('f140TagInput').value);if(t)F.chooseTag(t.id);else F.newTagFromPicker();};
  F.newTagFromPicker=async function(){try{var name=$('f140TagInput').value.trim(),j=await F.api('/api/param-tags','POST',{name:name});await F.reloadTags();F.chooseTag(j.tag_id);}catch(e){error(e);}};
  F.addParam=async function(){var t=F.tag($('f140TagInput').value);if(!t){await F.newTagFromPicker();t=F.tag($('f140TagInput').value);}if(!t)return;
    try{var j=await F.api('/api/products/'+curPid+'/params','POST',{tag_id:t.id,value:$('f140ValueInput').value});
      if(j.duplicate){F.chooseTag(t.id);return;} F.accept(j.product);await F.reloadTags();toast('参数已添加');
    }catch(e){$('f140ValueInput').classList.add('invalid');$('f140ValueInput').focus();error(e);}
  };

  F.manageTags=async function(){try{await F.reloadTags();modal('参数标签库', '<div class="f140-actions">'+button('新建标签','F140.editTag()')+'<span class="tiny">改名保留旧名别名；合并前自动备份</span></div><div class="f140-scroll"><table class="f140-table"><thead><tr><th>标签 / 别名</th><th>类型 / 单位 / 步长</th><th>分组 / 排序</th><th>引用 / 状态</th><th>操作</th></tr></thead><tbody>'+F.tags.map(function(t){return '<tr><td>'+h(F.label(t.name))+'<small>'+h(t.aliases.join(' / '))+'</small></td><td>'+h(t.data_type)+' / '+h(t.unit||'—')+' / '+t.step+'</td><td>'+h(t.group_id||'—')+' / '+t.sort_order+'</td><td>'+t.use_count+' / '+(t.status==='active'?'启用':'停用')+'</td><td>'+button('编辑',"F140.editTag('"+t.id+"')")+button('合并',"F140.mergeTag('"+t.id+"')")+'</td></tr>';}).join('')+'</tbody></table></div>',true);}catch(e){error(e);}};
  F.editTag=function(tid){var t=F.tags.find(function(x){return x.id===tid;})||{name:'',aliases:[],data_type:'number',unit:'',step:1,group_id:'',sort_order:0,status:'active'}; F.editingTag=tid;
    modal(tid?'编辑标签':'新建标签','<div class="f140-grid">'+field('名称',input('ftName',t.name))+field('别名（逗号分隔）',input('ftAliases',t.aliases.join(', ')))+field('类型','<select class="inp" id="ftType">'+['number','text','enum'].map(function(x){return '<option '+(x===t.data_type?'selected':'')+'>'+x+'</option>';}).join('')+'</select>')+field('单位',input('ftUnit',t.unit))+field('分档步长',input('ftStep',t.step,'number'))+field('分组',input('ftGroup',t.group_id))+field('排序',input('ftSort',t.sort_order,'number'))+field('状态','<select class="inp" id="ftStatus"><option value="active">启用</option><option value="inactive" '+(t.status==='inactive'?'selected':'')+'>停用</option></select>')+'</div><div class="f140-actions">'+button('保存','F140.saveTag()')+button('返回标签库','F140.manageTags()')+'</div>');
  };
  F.saveTag=async function(){try{await F.api('/api/param-tags'+(F.editingTag?'/'+F.editingTag:''),F.editingTag?'PATCH':'POST',{
    name:$('ftName').value,aliases:$('ftAliases').value.split(/[,，]/).map(function(s){return s.trim();}).filter(Boolean),data_type:$('ftType').value,
    unit:$('ftUnit').value,step:Number($('ftStep').value),group_id:$('ftGroup').value,sort_order:Number($('ftSort').value),status:$('ftStatus').value});await F.refresh();F.manageTags();}catch(e){error(e);}};
  F.mergeTag=function(tid){F.mergeSource=tid;modal('合并标签','<p>将来源标签迁移到目标标签。不同值冲突会阻止合并，请先人工整理。</p><p>来源：'+h(F.tags.find(function(t){return t.id===tid;}).name)+'</p><select class="inp" id="ftTarget">'+F.tags.filter(function(t){return t.id!==tid&&t.status==='active';}).map(function(t){return '<option value="'+t.id+'">'+h(t.name)+'</option>';}).join('')+'</select><div class="f140-actions">'+button('备份并合并','F140.confirmMerge()')+button('返回','F140.manageTags()')+'</div>');};
  F.confirmMerge=async function(){try{await F.api('/api/param-tags/'+F.mergeSource+'/merge/'+$('ftTarget').value,'POST',{});await F.refresh();toast('标签已合并，旧名可继续搜索');F.manageTags();}catch(e){error(e);}};

  F.copyDialog=function(){if(!product())return;modal('复制其他产品参数',field('来源产品','<select class="inp" id="fCopySource" onchange="F140.copyPreview()"><option value="">请选择</option>'+PRODUCTS.filter(function(p){return p.id!==curPid;}).map(function(p){return '<option value="'+p.id+'">'+h(p.name||p.sku)+'</option>';}).join('')+'</select>')+'<div id="fCopyTags" class="f140-actions"></div>'+button('复制所选，跳过已有标签','F140.copyCommit()'));};
  F.copyPreview=async function(){try{var j=await F.api('/api/products/'+$('fCopySource').value+'/params');$('fCopyTags').innerHTML=j.params.map(function(r){return '<label><input type="checkbox" checked value="'+r.tag_id+'"> '+h(r.name)+' · '+h(r.value_text)+'</label>';}).join('');}catch(e){error(e);}};
  F.copyCommit=async function(){try{var j=await F.api('/api/products/'+curPid+'/params/copy','POST',{source_product_id:Number($('fCopySource').value),tag_ids:Array.from($('fCopyTags').querySelectorAll('input:checked')).map(function(c){return c.value;})});await F.refresh();F.close();toast('已复制 '+j.copied+' 项');}catch(e){error(e);}};
  F.pasteDialog=function(){if(!product())return;modal('Excel 两列粘贴','<p class="tiny">从 Excel 复制标签、值两列；同标签保留已有值。文本值请使用 text 类型标签。</p><textarea class="inp" id="fPasteText" rows="7" placeholder="电压&#9;12V&#10;功率&#9;50W"></textarea><div class="f140-actions">'+button('预览','F140.pastePreview()')+'<label><input type="checkbox" id="fCreateMissing"> 一键新建未匹配标签</label></div><div id="fPastePreview"></div>'+button('确认导入','F140.pasteCommit()','id="fPasteCommit" disabled'));};
  F.pastePreview=async function(){try{var j=await F.api('/api/products/'+curPid+'/params/paste','POST',{text:$('fPasteText').value});F.pasteText=$('fPasteText').value;$('fPastePreview').innerHTML='<table class="f140-table">'+j.rows.map(function(r){return '<tr class="'+(r.missing?'missing':'')+'"><td>'+h(r.name)+'</td><td>'+h(r.value)+'</td><td>'+h(r.duplicate?'跳过：已有值':r.error|| (r.missing?'未匹配，将新建':'可导入'))+'</td></tr>';}).join('')+'</table>';$('fPasteCommit').disabled=!j.rows.length||j.rows.some(function(r){return r.error&&!r.duplicate;});}catch(e){error(e);}};
  F.pasteCommit=async function(){try{if(F.pasteText!==$('fPasteText').value)throw new Error('内容已变更，请重新预览');var j=await F.api('/api/products/'+curPid+'/params/paste','POST',{text:F.pasteText,commit:true,create_missing:$('fCreateMissing').checked});await F.reloadTags();await F.refresh();F.close();toast('已导入 '+j.inserted+' 项');}catch(e){error(e);}};

  F.pricing=function(p){var host=$('f140Pricing');if(!host||!p)return;
    var lump=p.pricing_mode==='lump_sum',kind=p.lump_type||'fixed';
    host.innerHTML='<div class="f140-segment">'+button('统一报价',"F140.variantPricing('uniform')",'id="f140UniformPrice"')+button('型号单独报价',"F140.variantPricing('individual')",'id="f140IndividualPrice"')+'</div><div class="tiny">统一填写各型号单价后，仍可单独修改。单独报价会先将全部型号设为询价。</div>'+(lump?'<details open><summary>旧版总报价正在生效 · 选择上方任一方式可改为型号报价</summary><div class="f140-lump"><label>总报价类型 <select class="inp" id="fLumpType" onchange="F140.lumpKind()"><option value="fixed" '+(kind==='fixed'?'selected':'')+'>固定金额</option><option value="range" '+(kind==='range'?'selected':'')+'>区间</option><option value="negotiable" '+(kind==='negotiable'?'selected':'')+'>面议</option></select></label><div id="fLumpAmounts" class="f140-actions" '+(kind==='negotiable'?'hidden':'')+'>'+field(BASE_CUR+' 金额 / 最低',input('fLumpLow',kind==='range'?centsValue(p.lump_min_cents):centsValue(p.lump_price_cents),'number'))+field('最高',input('fLumpHigh',centsValue(p.lump_max_cents),'number'))+'</div>'+field('报价说明',input('fLumpNote',p.lump_note||''))+button('保存总报价','F140.saveLump()')+'</div></details>':'')+'<div class="tiny">'+h(F.price(p))+'</div>';
    if(lump&&kind!=='range'&&$('fLumpHigh'))$('fLumpHigh').closest('label').hidden=true;
  };
  function centsValue(c){return c==null?'':(c/100).toFixed(2);}
  function cents(id){var raw=$(id).value;if(raw==='')return null;if(!/^[0-9]+(?:[.][0-9]{1,2})?$/.test(raw))throw new Error('金额需为非负数，最多两位小数');return Math.round(Number(raw)*100);}
  F.variantPricing=async function(mode){try{if(typeof flushAllSync==='function')await flushAllSync();var p=product();if(!p)return;var preview=await F.api('/api/products/'+p.id+'/variant-pricing');F.variantPriceAction={pid:p.id,mode:mode,preview:preview};
    modal(mode==='uniform'?'统一报价':'型号单独报价','<p>产品：'+h(p.name||p.sku)+' · 共 '+preview.variantCount+' 个型号，已有 '+preview.pricedCount+' 个型号填写价格。</p>'+(mode==='uniform'?field('每个型号的录入单价（'+BASE_CUR+'，与型号价格输入框一致）',input('f140CommonPrice','','number'))+'<p class="tiny">一次填入全部型号；后续可单独修改任一型号。册级调整继续生效。</p>':'<p>确认后，全部型号将设为“询价”，产品级回落价也会清空，再由你逐个填写。</p>')+'<p class="tiny">此操作会替换现有型号录入价和覆盖价；原报价单快照不变。</p><div class="f140-actions">'+button(mode==='uniform'?'应用到全部型号':'确认全部设为询价','F140.applyVariantPricing()','id="f140ApplyVariantPrice"')+button('取消','F140.close()')+'</div>');if(mode==='uniform')$('f140CommonPrice').focus();
    }catch(e){error(e);}};
  F.applyVariantPricing=async function(){var action=F.variantPriceAction;if(!action)return;try{var value=action.mode==='uniform'?cents('f140CommonPrice'):null;if(action.mode==='uniform'&&value==null)throw new Error('请填写统一单价');var body={mode:action.mode,expectedFingerprint:action.preview.expectedFingerprint};if(action.mode==='uniform')body.price_cents=value;var j=await F.api('/api/products/'+action.pid+'/variant-pricing','POST',body);if(j.album)applyAlbumSummary(j.album);F.accept(j.product);F.close();F.variantPriceAction=null;toast(action.mode==='uniform'?'已统一填写，各型号仍可单独修改':'全部型号已设为询价，可逐个填写');}catch(e){error(e);}};
  F.mode=async function(mode){try{var j=await F.api('/api/products/'+curPid+'/pricing','PATCH',{pricing_mode:mode});F.accept(j.product);toast('报价模式已切换，双方价格均已保留');}catch(e){error(e);}};
  F.lumpKind=function(){var k=$('fLumpType').value;$('fLumpAmounts').hidden=k==='negotiable';$('fLumpHigh').closest('label').hidden=k!=='range';};
  F.saveLump=async function(){try{var k=$('fLumpType').value,body={lump_type:k,lump_note:$('fLumpNote').value};if(k==='fixed')body.lump_price_cents=cents('fLumpLow');if(k==='range'){body.lump_min_cents=cents('fLumpLow');body.lump_max_cents=cents('fLumpHigh');}F.accept((await F.api('/api/products/'+curPid+'/pricing','PATCH',body)).product);toast('总报价已保存');}catch(e){error(e);}};
  var oldVariants=window.renderVariants;
  window.renderVariants=function(p){oldVariants(p);F.pricing(p);if(!p)return;var lump=p.pricing_mode==='lump_sum';
    $('varList').querySelectorAll('.varitem').forEach(function(row){var v=p.variants.find(function(x){return x.id===Number(row.dataset.vid);});if(!v)return;
      var price=row.querySelector('.varprice');price.value=centsValue(v.price_override_cents!=null?v.price_override_cents:v.price_base_cents);price.title=v.price_override_cents!=null?'当前为覆盖价；录入价 '+centsValue(v.price_base_cents):'录入价';price.readOnly=lump;price.classList.toggle('f140-readonly',lump);price.classList.toggle('invalid',!lump&&v.price_base_cents==null&&v.price_override_cents==null);
      var extra=document.createElement('div');extra.className='f140-varmeta';extra.innerHTML='<span class="tiny">'+h(v.barcode||'无条码')+' · 起订 '+h(v.min_qty==null?'—':v.min_qty)+' · 排序 '+v.sort_order+'</span>'+button('更多', 'F140.variantMeta('+v.id+')');row.appendChild(extra);
    });
    $('varHint').textContent=lump?'型号价格已保留。总报价模式下型号价格只读。':'型号缺价可暂存，导出 .catalogue 时会列入警告。';
    if($('pfirst'))$('pfirst').readOnly=lump||(p.variants||[]).length>0;
    if($('povr'))$('povr').readOnly=lump;
  };
  F.variantMeta=function(vid){var v=product().variants.find(function(x){return x.id===vid;});F.metaVid=vid;modal('型号：'+v.code,'<div class="f140-grid">'+field('条码',input('fvBarcode',v.barcode))+field('起订量',input('fvQty',v.min_qty,'number'))+field('排序',input('fvSort',v.sort_order,'number'))+'</div><div class="f140-actions">'+button('保存','F140.saveVariantMeta()')+button('参数覆盖','F140.variantParams('+vid+')')+'</div>');};
  var oldSaveVariant=window.saveVariant;window.saveVariant=async function(vid,field,value){if(field!=='price')return oldSaveVariant(vid,field,value);var p=product(),v=p&&(p.variants||[]).find(function(x){return x.id===vid;});if(!v||p.pricing_mode==='lump_sum')return;
    try{var raw=String(value).trim(),body={};if(raw===''){body.clear_price=true;body.clear_override=true;}else{if(!/^[0-9]+(?:[.][0-9]{1,2})?$/.test(raw))throw new Error('金额需为非负数，最多两位小数');body[v.price_override_cents!=null?'price_override_cents':'price_base_cents']=Math.round(Number(raw)*100);}var j=await F.api('/api/variants/'+vid,'PATCH',body);p.variants=j.variants;if(j.album)applyAlbumSummary(j.album);renderVariants(p);renderProductList();recalcPrice();}catch(e){error(e);renderVariants(p);}
  };
  F.saveVariantMeta=async function(){try{var j=await F.api('/api/variants/'+F.metaVid+'/metadata','PATCH',{barcode:$('fvBarcode').value,min_qty:$('fvQty').value===''?null:Number($('fvQty').value),sort_order:Number($('fvSort').value)});product().variants=j.variants;renderVariants(product());F.close();}catch(e){error(e);}};
  window.openVariantSpec=function(vid){F.variantParams(vid);};
  F.variantParams=function(vid){var p=product(),v=p.variants.find(function(x){return x.id===vid;});F.paramVid=vid;var own=v.param_overrides||v.spec||{},all=Object.assign({},p.spec,own);
    modal('型号参数覆盖：'+v.code,'<p class="tiny">未填项沿用产品参数；灰色为继承值。保存后按同名标签覆盖。</p><table class="f140-table">'+Object.keys(all).map(function(k){var t=F.tag(k),inherited=!Object.prototype.hasOwnProperty.call(own,k)||v.spec_mode==='inherit';return '<tr class="'+(inherited?'inherited':'')+'" title="'+(inherited?'未填项沿用产品参数':'型号覆盖')+'"><td>'+h(F.label(k))+'</td><td>'+h(all[k])+'</td><td>'+(t?button('覆盖',"F140.chooseOverride('"+t.id+"')")+(!inherited?button('删除覆盖',"F140.deleteOverride('"+t.id+"')"):''):'')+'</td></tr>';}).join('')+'</table><div class="f140-actions"><select class="inp" id="fvTag">'+F.tags.filter(function(t){return t.status==='active';}).map(function(t){return '<option value="'+t.id+'">'+h(F.label(t.name))+'</option>';}).join('')+'</select>'+input('fvValue','')+button('保存覆盖','F140.saveOverride()')+'</div>');
  };
  F.chooseOverride=function(tid){$('fvTag').value=tid;$('fvValue').focus();};
  F.saveOverride=async function(){try{var j=await F.api('/api/products/'+curPid+'/params','POST',{tag_id:$('fvTag').value,value:$('fvValue').value,replace:true,variant_id:F.paramVid});F.accept(j.product);F.variantParams(F.paramVid);}catch(e){$('fvValue').classList.add('invalid');error(e);}};
  F.deleteOverride=async function(tid){try{F.accept((await F.api('/api/products/'+curPid+'/params','POST',{tag_id:tid,delete:true,variant_id:F.paramVid})).product);F.variantParams(F.paramVid);}catch(e){error(e);}};
  F.detail=function(){var p=product();if(!p)return;var v=(p.variants||[]).find(function(x){return x.id===F.selectedVariant;});
    var bar=$('f140DetailVariants');if(!bar)return;
    bar.innerHTML=p.pricing_mode==='lump_sum'?'':button('产品参数','F140.selectVariant(null)')+(p.variants||[]).map(function(x){return button(h(x.code),'F140.selectVariant('+x.id+')','aria-pressed="'+(F.selectedVariant===x.id)+'"');}).join('');
    var spec=v?(v.spec==null?p.spec:v.spec):p.spec;renderSpec(spec||{});
    if(v){var own=v.param_overrides||v.spec||{};Array.from($('specBox').querySelectorAll('.spec-k')).forEach(function(k,i){var key=Object.keys(spec||{})[i];if(v.spec_mode==='inherit'||(v.spec_mode==='overlay'&&!Object.prototype.hasOwnProperty.call(own,key))){k.classList.add('inherited');k.nextElementSibling.classList.add('inherited');k.title=k.nextElementSibling.title='未填项沿用产品参数';}});}
  };
  F.selectVariant=function(vid){F.selectedVariant=vid;F.detail();};
  var oldFill=window.fillForm;window.fillForm=function(p){oldFill(p);F.detail();};

  /* Search keeps existing category/status controls, adds AND tag filters and ranking. */
  var oldPass=window.passFilter;
  window.passFilter=function(p){var q=FILTER.q;FILTER.q='';var keep=oldPass(p);FILTER.q=q;return keep&&(F.searchIds===null||F.searchIds.indexOf(p.id)>=0);};
  window.visibleProducts=function(){var list=PRODUCTS.filter(passFilter);if(F.searchIds)list.sort(function(a,b){return F.searchIds.indexOf(a.id)-F.searchIds.indexOf(b.id);});return list;};
  window.onSearchInput=function(q){FILTER.q=q.trim();clearTimeout(F.searchTimer);F.searchTimer=setTimeout(F.search,250);};
  var oldReset=window.resetFilter;window.resetFilter=function(){F.filters=[];F.searchIds=null;F.seq++;oldReset();F.search();};
  F.search=async function(){var album=aid();if(!album)return;var seq=++F.seq;try{var j=await F.api('/api/albums/'+album+'/search?q='+encodeURIComponent(FILTER.q||'')+'&sort='+F.sort+'&filters='+encodeURIComponent(JSON.stringify(F.filters)));if(seq!==F.seq||album!==aid())return;
    F.searchIds=j.products.map(function(p){return p.id;});j.products.forEach(function(p){var old=productById(p.id);if(old)Object.assign(old,p);});renderProductList();
    $('f140SearchCount').textContent=j.count+' 款';
    $('f140Chips').innerHTML=F.filters.map(function(f,i){var t=F.tags.find(function(t){return t.id===f.tagId;});return button(h(t?t.name:f.tagId)+(f.valueNum!=null?' '+f.valueNum:f.min!=null?' '+f.min+'–'+(f.max==null?f.maxExclusive:f.max):'')+' ×','F140.dropFilter('+i+')');}).join('')+((FILTER.q||F.filters.length)?button('清空','resetFilter()'):'');
    $('f140Suggestions').innerHTML=j.suggestions.map(function(s){var label=s.tagId?(F.tags.find(function(t){return t.id===s.tagId;})||{}).name:s.price?'价格':j.query.textTokens[s.textIndex];return button('去掉 '+h(label||'条件')+' 后 '+s.count+' 款','F140.suggest('+attr(JSON.stringify(s))+')');}).join('');
    F.lastQuery=j.query;
    $('f140Aggregate').innerHTML=(j.query.aggregateTags||[]).map(function(tid){var t=F.tags.find(function(x){return x.id===tid;});return button('聚合：'+h(t?t.name:tid),"F140.aggregate('"+tid+"')");}).join('');
    var counts={};j.facets.forEach(function(f){counts[f.tag_id]=f.count;});
    var groups={};F.tags.filter(function(t){return t.status==='active';}).forEach(function(t){(groups[t.group_id||'未分组']||(groups[t.group_id||'未分组']=[])).push(t);});
    $('f140FacetList').innerHTML=Object.keys(groups).map(function(group){return '<details open><summary>'+h(group)+'</summary>'+groups[group].map(function(t){return '<div class="f140-facet"><label><input type="checkbox" '+(F.filters.some(function(f){return f.tagId===t.id;})?'checked':'')+' onchange="F140.toggleFilter(\''+t.id+'\',this.checked)"> '+h(F.label(t.name))+' ('+(counts[t.id]||0)+')</label>'+button('分档',"F140.aggregate('"+t.id+"')")+'</div>';}).join('')+'</details>';}).join('');
  }catch(e){if(seq===F.seq)error(e);}};
  F.dropFilter=function(i){F.filters.splice(i,1);F.search();};
  F.toggleFilter=function(tid,on){F.filters=F.filters.filter(function(f){return f.tagId!==tid;});if(on)F.filters.push({tagId:tid});F.search();};
  F.suggest=function(s){if(s.next){F.filters=s.next.filters;FILTER.q=s.next.q;$('prodSearch').value=FILTER.q;F.search();return;}var a=F.lastQuery;if(s.tagId){if(s.tagIndex>=a.tagFilters.length-F.filters.length)F.filters.splice(s.tagIndex-(a.tagFilters.length-F.filters.length),1);else FILTER.q=FILTER.q.split(/\s+/).filter(function(t){var tag=F.tag(t);return !tag||tag.id!==s.tagId;}).join(' ');}else if(s.price)FILTER.q=FILTER.q.split(/\s+/).filter(function(t){return !/元|以下|以上|≤|≥|^[0-9.]+-[0-9.]+$/.test(t);}).join(' ');else FILTER.q=FILTER.q.split(/\s+/).filter(function(t){return t!==a.textTokens[s.textIndex];}).join(' ');$('prodSearch').value=FILTER.q;F.search();};
  F.aggregate=async function(tid){try{var j=await F.api('/api/param-tags/'+tid+'/buckets?album_id='+aid()),t=F.tags.find(function(x){return x.id===tid;});F.aggregateTag=tid;F.aggregateData=j;
    if(!j.buckets.length){modal('标签聚合：'+t.name,'<p>暂无可分档数值。文本参数可用标签筛选。</p>');return;}
    var lo=j.buckets[0].min,hi=j.buckets[j.buckets.length-1].max;
    modal('标签聚合：'+t.name,'<p class="tiny">固定步长 '+j.step+h(t.unit)+' · 左闭右开区间</p><div class="f140-actions">'+j.buckets.map(function(b){return button(h(b.label)+' ('+b.count+')','F140.rangeFilter('+b.min+','+b.max+',true)',b.count?'':'disabled');}).join('')+'</div><details><summary>单值</summary><div class="f140-actions">'+j.values.map(function(v){return button(v.value+h(t.unit)+' ('+v.count+')','F140.singleFilter('+v.value+')');}).join('')+'</div></details><div class="f140-range">'+field('最低','<input id="fRangeLow" type="range" min="'+lo+'" max="'+hi+'" step="'+j.step+'" value="'+lo+'" oninput="F140.rangePreview()">')+field('最高','<input id="fRangeHigh" type="range" min="'+lo+'" max="'+hi+'" step="'+j.step+'" value="'+hi+'" oninput="F140.rangePreview()">')+'<p id="fRangeCount"></p>'+button('应用区间','F140.rangeApply()')+'</div>');F.rangePreview();}catch(e){error(e);}};
  F.rangeFilter=function(lo,hi,exclusive){F.filters=F.filters.filter(function(f){return f.tagId!==F.aggregateTag;});var f={tagId:F.aggregateTag,min:lo};f[exclusive?'maxExclusive':'max']=hi;F.filters.push(f);F.close();F.search();};
  F.singleFilter=function(v){F.filters=F.filters.filter(function(f){return f.tagId!==F.aggregateTag;});F.filters.push({tagId:F.aggregateTag,valueNum:v});F.close();F.search();};
  F.rangeBounds=function(){var a=Number($('fRangeLow').value),b=Number($('fRangeHigh').value);return [Math.min(a,b),Math.max(a,b)];};
  F.rangePreview=async function(){var bounds=F.rangeBounds(),seq=F.rangeSeq=(F.rangeSeq||0)+1;$('fRangeCount').textContent=bounds[0]+'–'+bounds[1]+' · 查询中…';try{var j=await F.api('/api/albums/'+aid()+'/search?q='+encodeURIComponent(FILTER.q||'')+'&filters='+encodeURIComponent(JSON.stringify(F.filters.filter(function(f){return f.tagId!==F.aggregateTag;}).concat([{tagId:F.aggregateTag,min:bounds[0],max:bounds[1]}]))));if(seq===F.rangeSeq&&$('fRangeCount'))$('fRangeCount').textContent=bounds[0]+'–'+bounds[1]+' · 命中 '+j.count+' 款';}catch(e){error(e);}};
  F.rangeApply=function(){var b=F.rangeBounds();F.rangeFilter(b[0],b[1],false);};
  var oldLoad=window.loadProducts;window.loadProducts=function(){F.seq++;F.searchIds=null;var r=oldLoad.apply(this,arguments);return Promise.resolve(r).then(function(v){F.search();F.api('/api/desktop/info').then(function(j){F.info=j;var el=$('f140Version');if(el)el.title='v'+j.version+' · 数据包 v'+j.schemaVersion+' · '+j.productCount+' 款产品';}).catch(function(){});return v;});};

  /* Fullscreen lampbox holds only one decoded image; no image cloning cache. */
  F.light={opened:false,scale:1,x:0,y:0,index:0,images:[]};
  F.lightOpen=function(images,index,thumb){if(!images||!images.length)return;var l=F.light;l.images=images.slice();l.index=index||0;l.opened=true;l.scale=1;l.x=l.y=0;l.focus=document.activeElement;l.origin=thumb&&thumb.getBoundingClientRect?thumb.getBoundingClientRect():null;
    var d=$('f140Light');if(!d){d=document.createElement('dialog');d.id='f140Light';d.innerHTML='<div class="f140-lightbar"><span id="fLightCount"></span><button type="button" id="fLightZoomOut" aria-label="缩小">−</button><button type="button" id="fLightZoomIn" aria-label="放大">＋</button><button type="button" id="fLightClose" aria-label="关闭灯箱">×</button></div><button class="f140-prev" aria-label="上一张">‹</button><img id="fLightImage" draggable="false" alt="产品图片"><button class="f140-next" aria-label="下一张">›</button>';document.body.appendChild(d);
      $('fLightClose').onclick=F.lightClose;$('fLightZoomOut').onclick=function(){F.lightZoom(-.25);};$('fLightZoomIn').onclick=function(){F.lightZoom(.25);};d.querySelector('.f140-prev').onclick=function(){F.lightStep(-1);};d.querySelector('.f140-next').onclick=function(){F.lightStep(1);};
      d.addEventListener('cancel',function(e){e.preventDefault();F.lightClose();});d.addEventListener('keydown',function(e){if(e.key==='ArrowLeft'){e.preventDefault();F.lightStep(-1);}if(e.key==='ArrowRight'){e.preventDefault();F.lightStep(1);}});
      d.addEventListener('wheel',function(e){e.preventDefault();F.lightZoom(e.deltaY<0?.25:-.25);},{passive:false});
      d.addEventListener('pointerdown',function(e){if(e.target.tagName==='BUTTON')return;l.start={x:e.clientX,y:e.clientY,px:l.x,py:l.y,target:e.target};d.setPointerCapture(e.pointerId);});
      d.addEventListener('pointermove',function(e){if(!l.start||l.scale===1)return;l.x=l.start.px+e.clientX-l.start.x;l.y=l.start.py+e.clientY-l.start.y;F.lightTransform();});
      d.addEventListener('pointerup',function(e){if(!l.start)return;var dx=e.clientX-l.start.x,dy=e.clientY-l.start.y,moved=Math.abs(dx)+Math.abs(dy),target=l.start.target;l.start=null;
        if(l.scale===1&&Math.abs(dx)>d.clientWidth*.25)F.lightStep(dx<0?1:-1);
        else if(moved<7){if(target.id!=='fLightImage'||l.scale===1)F.lightClose();else{l.scale=1;l.x=l.y=0;F.lightTransform();}}
      });d.addEventListener('pointercancel',function(){l.start=null;});
    }
    d.showModal();F.lightRender();
    if(thumb&&thumb.getBoundingClientRect){var r=thumb.getBoundingClientRect(),im=$('fLightImage'),end=im.getBoundingClientRect();if(r.width&&end.width)im.animate([{transform:'translate('+(r.left+r.width/2-innerWidth/2)+'px,'+(r.top+r.height/2-innerHeight/2)+'px) scale('+r.width/end.width+')',opacity:.3},{transform:'translate(0,0) scale(1)',opacity:1}],{duration:180});}
  };
  F.lightRender=function(){var l=F.light,im=$('fLightImage');l.scale=1;l.x=l.y=0;im.src=picUrl(l.images[l.index].id);$('fLightCount').textContent=(l.index+1)+' / '+l.images.length;F.lightTransform();};
  F.lightTransform=function(){var l=F.light;$('fLightImage').style.transform='translate('+l.x+'px,'+l.y+'px) scale('+l.scale+')';$('fLightImage').style.cursor=l.scale>1?'grab':'zoom-in';};
  F.lightZoom=function(delta){var l=F.light;l.scale=Math.max(1,Math.min(4,l.scale+delta));if(l.scale===1)l.x=l.y=0;F.lightTransform();};
  F.lightStep=function(delta){var l=F.light;l.index=(l.index+delta+l.images.length)%l.images.length;F.lightRender();};
  F.lightClose=function(){var l=F.light;if(!l.opened)return;l.opened=false;l.start=null;var d=$('f140Light'),im=$('fLightImage');var r=l.origin,end=r?{opacity:.1,transform:'translate('+(r.left+r.width/2-innerWidth/2)+'px,'+(r.top+r.height/2-innerHeight/2)+'px) scale('+(r.width/(innerWidth*.9))+')'}:{opacity:0,transform:'scale(.96)'};var a=im.animate([{opacity:1},end],{duration:180});a.onfinish=function(){d.close();im.removeAttribute('src');l.images=[];l.scale=1;l.x=l.y=0;if(l.focus&&l.focus.isConnected)l.focus.focus();};};
  function openImage(e,editing){var img=e.target.closest('img');if(!img)return false;var slot=img.closest('#slotGrid .slot,.varthumb');if(slot&&!editing)return false;
    var row=img.closest('.pti[data-pid]'),gallery=img.closest('.cf-item'),arr,index=0;
    if(slot){var vid=slot.closest('.varitem');arr=vid?VARIANT_IMAGES[Number(vid.dataset.vid)]||[]:IMAGES[curPid]||[];index=arr.findIndex(function(i){return i.id===Number(slot.dataset.iid);});}
    else if(row){var p=productById(Number(row.dataset.pid));arr=IMAGES[Number(row.dataset.pid)]||[];if(!arr.length&&p)arr=(p.variants||[]).reduce(function(all,v){return all.concat(VARIANT_IMAGES[v.id]||[]);},[]);}
    else if(gallery){arr=galleryList();index=Number(gallery.dataset.i)||0;}
    else return false;
    if(!arr||!arr.length)return false;e.preventDefault();e.stopImmediatePropagation();F.lightOpen(arr,Math.max(0,index),img);return true;
  }
  document.addEventListener('click',function(e){openImage(e,false);},true);
  document.addEventListener('dblclick',function(e){openImage(e,true);},true);
  var oldSlots=window.renderSlots;if(oldSlots)window.renderSlots=function(){oldSlots.apply(this,arguments);$('slotGrid').querySelectorAll('.slot[data-iid]').forEach(function(s){var b=document.createElement('button');b.type='button';b.className='f140-zoom';b.title='全屏查看';b.textContent='⛶';b.onclick=function(e){e.stopPropagation();var arr=IMAGES[curPid]||[];F.lightOpen(arr,Math.max(0,arr.findIndex(function(i){return i.id===Number(s.dataset.iid);})),s.querySelector('img'));};s.appendChild(b);});};
  var oldReloadImages=window.reloadProductImages;window.reloadProductImages=function(){return Promise.resolve(oldReloadImages.apply(this,arguments)).then(function(v){renderProductList();return v;});};

  F.exportCatalogue=function(){if(!aid()){toast('先选择画册');return;}F.download('/api/albums/'+aid()+'/catalogue');};
  F.download=async function(path){try{var res=await fetch(FX_API+path,{cache:'no-store'});if(!res.ok){var j=await res.json();throw new Error(j.detail||'导出失败');}var blob=await res.blob(),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;var disp=res.headers.get('Content-Disposition')||'',utf=disp.match(/filename\*=UTF-8''([^;]+)/i),plain=disp.match(/filename="([^"]+)"/);a.download=utf?decodeURIComponent(utf[1]):plain?plain[1]:'export';document.body.appendChild(a);a.click();a.remove();setTimeout(function(){URL.revokeObjectURL(url);},1500);}catch(e){error(e);}};
  F.importPrices=function(){var el=document.createElement('input');el.type='file';el.accept='.json';el.onchange=async function(){try{F.report=JSON.parse(await el.files[0].text());F.review=await F.api('/api/desktop/price-report/preview','POST',F.report);F.reportDialog();}catch(e){error(e);}};el.click();};
  F.fullArchive=async function(){if(!aid()){toast('先选中一本画册');return;}try{var j=await F.api('/api/albums/'+aid()+'/full-archive/summary');F.archiveAlbum=aid();
    modal('导出同事完整画册包','<p>包含录入价、覆盖价、加价设置、产品与型号参数、图片、封面和两种 Logo，以及本册单据及其名片／收款资料。适合同事之间继续编辑。</p><p>共 '+j.counts.products+' 款产品、'+j.counts.product_variants+' 个型号、'+j.counts.images+' 张图片。</p>'+
      (j.albums.length>1?'<p>为保持引用完整，将一并包含以下画册：</p><ul>'+j.albums.map(function(a){return '<li>'+h(a.name)+'</li>';}).join('')+'</ul>':'')+
      '<p class="tiny">客户分享包仍使用原来的打包入口。完整包导入时新建画册，保留本机原有资料；标签冲突需点选处理。</p><div class="f140-actions">'+button('导出完整 ZIP','F140.saveFullArchive()','id="f140SaveFullArchive"')+button('取消','F140.close()')+'</div>');
    }catch(e){error(e);}};
  F.saveFullArchive=async function(){var el=$('f140SaveFullArchive');if(el)el.disabled=true;await F.download('/api/albums/'+F.archiveAlbum+'/full-archive');if(el)el.disabled=false;};
  F.archiveConflicts=function(file,j){F.pendingArchive={file:file,review:j};modal('完整包：选择标签处理方式','<p>尚未写入任何画册。请逐项选择；另建标签会保留导入单位，本机标签不变。</p><table class="f140-table"><thead><tr><th>完整包标签</th><th>本机标签</th><th>处理方式</th></tr></thead><tbody>'+j.tagConflicts.map(function(c){
    function describe(t){return h(t.name)+'<small>'+h(({number:'数值',text:'文本',enum:'枚举'})[t.data_type]||t.data_type)+' / '+h(t.unit||'无单位')+' / '+h(t.group_id||'未分组')+' / 步长 '+h(t.step)+'</small><small>别名：'+h(JSON.parse(t.aliases||'[]').join('、')||'无')+' · 排序 '+h(t.sort_order)+' · '+h(({active:'启用',inactive:'停用',merged:'已合并'})[t.status]||t.status)+'</small>';}
    return '<tr><td>'+describe(c.incoming)+'</td><td>'+c.desktop.map(describe).join('<br>')+'</td><td><select class="inp f140-archive-resolution" data-tag="'+attr(c.tagId)+'"><option value="">请选择</option><option value="separate">另建导入标签（保留双方）</option>'+c.localChoices.map(function(t){return '<option value="local:'+attr(t.id)+'">使用本机定义：'+h(t.name)+'</option>';}).join('')+'</select></td></tr>';
    }).join('')+'</tbody></table><div class="f140-actions">'+button('按选择导入','F140.applyArchiveChoices()')+button('取消','F140.cancelArchive()')+'</div>',true);};
  F.cancelArchive=function(){F.pendingArchive=null;F.close();};
  F.applyArchiveChoices=function(){try{var pending=F.pendingArchive;if(!pending)return;var choices={};$('f140Dialog').querySelectorAll('.f140-archive-resolution').forEach(function(el){if(!el.value)throw new Error('请逐项选择标签处理方式');choices[el.dataset.tag]=el.value;});F.close();uploadPack(pending.file,choices,pending.review.tagFingerprint);}catch(e){error(e);}};
  F.reportDialog=function(){var j=F.review;modal('价格合并预览',(j.staleBase?'<p class="missing">基于旧数据，请仔细核对冲突。</p>':'')+'<p>'+j.changes.length+' 个价格字段待变更 · '+j.skipped.length+' 项跳过。冲突需逐项人工选择。</p><table class="f140-table"><thead><tr><th>产品 / 字段</th><th>桌面值 / 更新时间</th><th>手机值 / 更新时间</th><th>选择</th></tr></thead><tbody>'+j.changes.map(function(c,i){return '<tr><td>'+c.productId+' / '+h(c.variantId?'型号 '+c.variantId:c.field)+'</td><td>'+h(c.desktop)+'<small>'+h(c.desktopTime)+'</small></td><td>'+h(c.mobile)+'<small>'+h(c.mobileTime)+'</small></td><td>'+(c.conflict?'<select class="inp f140-resolution" data-key="'+attr(c.key)+'"><option value="">请选择</option><option value="desktop">桌面值</option><option value="mobile">手机值</option></select>':'手机值（桌面未改）')+'</td></tr>';}).join('')+'</tbody></table><p class="tiny">金额以分显示，仅合并报价模式、总报价及型号价格；应用前自动备份。</p><div class="f140-actions">'+button('备份并应用','F140.applyReport()')+button('取消','F140.close()')+'</div>',true);};
  F.applyReport=async function(){try{var resolutions={};$('f140Dialog').querySelectorAll('.f140-resolution').forEach(function(el){if(!el.value)throw new Error('请逐项选择冲突字段');resolutions[el.dataset.key]=el.value;});var j=await F.api('/api/desktop/price-report/apply','POST',{report:F.report,expectedFingerprint:F.review.expectedFingerprint,resolutions:resolutions});await F.refresh();F.close();toast('已合并 '+j.changes+' 项价格，支持撤销');}catch(e){error(e);}};
  F.undoReport=async function(){try{await F.api('/api/desktop/price-report/undo','POST',{});await F.refresh();toast('已恢复上次合并前的价格');}catch(e){error(e);}};
  F.about=async function(){try{var j=await F.api('/api/desktop/info');F.info=j;F.versionText='Jerry Free Album v'+j.version+'\n构建日期：'+j.buildDate+'\n数据包 schema：'+j.schemaVersion+'\n数据库 schema：'+j.databaseSchemaVersion+'\n产品数：'+j.productCount+'\n上次导入：'+(j.lastImportTime||'—')+'\n作者：'+j.author.name+' / '+j.author.contact+(j.author.email?' / '+j.author.email:'')+'\n许可：仅限非商业使用 · License: Noncommercial only';modal('关于 / 数据维护','<pre class="f140-version">'+h(F.versionText)+'</pre><div class="f140-actions">'+button('复制版本信息','F140.copyVersion()')+button('查看迁移报告','F140.migrationReport()')+button('合并价格报告','F140.importPrices()')+button('撤销本次合并','F140.undoReport()')+button('导出 .catalogue','F140.exportCatalogue()')+'</div>');}catch(e){error(e);}};
  F.copyVersion=async function(){try{await navigator.clipboard.writeText(F.versionText);toast('版本信息已复制');}catch(e){var el=document.createElement('textarea');el.value=F.versionText;document.body.appendChild(el);el.select();document.execCommand('copy');el.remove();toast('版本信息已复制');}};
  F.migrationReport=async function(){try{var j=await F.api('/api/desktop/migration-report');modal('数据库迁移报告','<pre class="f140-version">'+h(JSON.stringify(j.report,null,2))+'</pre>');}catch(e){error(e);}};

  F.pickSource = null;
  F.pickSearchText = '';
  F.previewTarget = 360;
  try { F.previewTarget = Math.max(180, Math.min(640, Number(localStorage.getItem('jfa.previewSize')) || 360)); } catch (e) {}
  F.pickRule = function(){return Number((SEL && SEL.pickAlbum && SEL.pickAlbum.rule_percent) || 0);};
  F.pickBase = function(p){
    if(!p)return null;
    if(p.pricing_mode==='lump_sum') return p.lump_type==='fixed'?p.lump_price_cents:(p.lump_type==='range'?p.lump_min_cents:null);
    var values=(p.variants||[]).map(function(v){return v.price_override_cents!=null?v.price_override_cents:v.price_base_cents;}).filter(function(v){return v!=null;});
    return values.length?Math.min.apply(null,values):(p.price_override_cents!=null?p.price_override_cents:p.price_base_cents);
  };
  F.pickAmount = function(p){var n=F.pickBase(p);return n==null?null:Math.round(n*(1+F.pickRule()/100));};
  F.pickVariantAmount = function(v){var n=v.price_override_cents!=null?v.price_override_cents:v.price_base_cents;return n==null?null:Math.round(n*(1+F.pickRule()/100));};
  F.pickThumb = function(p){
    var a=(SEL.pickImages||{})[p.id]||[];
    if(a.length)return a[0];
    for(var i=0;i<(p.variants||[]).length;i++){var v=(SEL.pickVariantImages||{})[p.variants[i].id]||[];if(v.length)return v[0];}
    return null;
  };
  F.loadPickAlbum = async function(id){
    id=Number(id);if(!id)return;
    try{
      var payload=await F.api('/api/albums/'+id+'/products');
      if(!SEL||Number(SEL.pickAid)!==id)return;
      SEL.pickAid=id;SEL.pickProducts=payload.products||[];SEL.pickImages=payload.images||{};
      SEL.pickVariantImages=payload.variant_images||{};SEL.pickAlbum=payload.album||{};
      F.renderPickAlbums();window.selRenderPick();
    }catch(e){if(SEL&&Number(SEL.pickAid)===id)error(e);}
  };
  F.renderPickAlbums = function(){
    var box=$('f140SelAlbum');if(!box)return;
    var albums=ALBUMS||[];
    if(!albums.length&&curAlbum&&curAlbum.id)albums=[{id:curAlbum.id,name:curAlbum.name,base_currency:BASE_CUR}];
    box.innerHTML=albums.map(function(a){return '<option value="'+a.id+'"'+(Number(a.id)===Number(SEL.pickAid)?' selected':'')+'>'+h(a.name||('画册 '+a.id))+'</option>';}).join('');
    box.disabled=!albums.length;
  };
  F.prepareSelectionPicker = function(){
    if(!SEL||!SEL.aid)return;
    if(F.lastSelectionAid!==SEL.aid){F.lastSelectionAid=SEL.aid;SEL.pickAid=SEL.aid;}
    if(!(ALBUMS||[]).some(function(a){return Number(a.id)===Number(SEL.pickAid);}))SEL.pickAid=SEL.aid;
    F.renderPickAlbums();F.pickAlbumChanged(SEL.pickAid);
  };
  F.pickAlbumChanged = function(id){SEL.pickAid=Number(id);SEL.pickProducts=[];SEL.pickImages={};SEL.pickVariantImages={};var list=$('selProdList');if(list)list.innerHTML='<div class="selempty">正在读取画册…</div>';F.loadPickAlbum(SEL.pickAid);};
  F.pickMatch = function(p){
    var q=(SEL.q||'').trim().toLowerCase();if(!q)return true;
    var text=[p.name,p.sku,p.category].concat((p.variants||[]).reduce(function(a,v){a.push(v.code,v.name);return a;},[])).join(' ').toLowerCase();
    return text.indexOf(q)>=0;
  };
  window.selRenderPick = function(){
    var host=$('selProdList'),hint=$('selPickHint');if(!host)return;
    var products=SEL.pickProducts||PRODUCTS||[],album=SEL.pickAlbum||{},cur=album.base_currency||BASE_CUR;
    var list=products.filter(F.pickMatch);
    if(hint)hint.textContent=(SEL.q?list.length+' / ':'')+products.length+' 个产品 · '+(album.name||curAlbum.name||'本册')+' · '+cur;
    if(!products.length){host.innerHTML='<div class="selempty">这本画册还没有产品。<br>先导入产品后再回来挑货。</div>';return;}
    if(!list.length){host.innerHTML='<div class="selempty">没有匹配的产品<br>换个关键词试试</div>';return;}
    host.innerHTML=list.map(function(p){
      var th=F.pickThumb(p),pic=th?'<img src="'+picUrl(th.id,'thumb')+'" alt="" loading="lazy">':'<svg><use href="#i-lamp"/></svg>';
      var amount=F.pickAmount(p),vs=p.variants||[],priceTxt=amount==null?'未定价':(((window.I18N&&I18N.ready)?I18N.tr('起'):'起')+' '+fmtMoney(amount,cur));
      if(p.pricing_mode==='lump_sum'&&p.lump_type==='range'&&p.lump_max_cents!=null)priceTxt=fmtMoney(amount,cur)+'–'+fmtMoney(Math.round(p.lump_max_cents*(1+F.pickRule()/100)),cur);
      var body;
      if(p.pricing_mode==='lump_sum'){
        body='<div class="sadd">'+(amount==null?button('输入协商单价','F140.negotiated('+p.id+')'):button('＋ 加入选购单','selAdd('+p.id+',null,this)'))+'</div>';
      }else if(vs.length){
        body='<div class="varchips">'+vs.map(function(v){var vp=F.pickVariantAmount(v),txt=vp==null?'未定价':fmtMoney(vp,cur);return '<button class="varchip"'+(vp==null?' disabled':'')+' title="'+attr((v.code||'')+(v.name?' · '+v.name:'')+' · '+txt)+'" onclick="selAdd('+p.id+','+v.id+',this)"><b data-i18n-skip>'+h(v.code||'型号')+'</b>'+(v.name?'<span data-i18n-skip style="color:var(--text-3)">'+h(v.name)+'</span>':'')+'<i>'+txt+'</i><span class="plus">＋</span></button>';}).join('')+'</div>';
      }else{body=amount==null?'<div class="sadd tiny" style="color:var(--warn)">未定价 · 先到产品管理填写价格</div>':'<div class="sadd">'+button('＋ 加入选购单','selAdd('+p.id+',null,this)')+'</div>'; }
      return '<div class="selrow" data-pid="'+p.id+'"><div class="simg">'+pic+'</div><div class="sbody"><div class="sname" data-i18n-skip>'+h(p.name||('未命名 '+p.sku))+'</div><div class="ssku" data-i18n-skip>'+h(p.sku||'')+(p.category?' · '+h(p.category):'')+'</div><div class="sprice'+(amount==null?' off':'')+'">'+priceTxt+'</div>'+body+'</div></div>';
    }).join('');
  };
  var oldSelEnter=window.selEnter;window.selEnter=function(){var r=oldSelEnter.apply(this,arguments);F.prepareSelectionPicker();return r;};

  F.bindSelected = {};
  F.bindItems = async function(action,ids){
    if(!SEL.sid){toast('先新建一张选购单');return;}
    ids=ids||Object.keys(F.bindSelected).filter(function(id){return F.bindSelected[id];}).map(Number);
    try{var j=await F.api('/api/selections/'+SEL.sid+'/bind','POST',{action:action,item_ids:ids});SEL.data=j;F.bindSelected={};selRender();toast(action==='bind'?'已绑定为一组':'已解除绑定');}
    catch(e){error(e);}
  };
  F.unbindGroup = function(group){var ids=(SEL.data.items||[]).filter(function(it){return Number(it.binding_group_id)===Number(group);}).map(function(it){return it.id;});F.bindItems('unbind',ids);};
  F.renderBindCart = function(){
    var host=$('selTable'),items=(SEL.data&&SEL.data.items)||[];if(!host)return;
    var alive={};items.forEach(function(it){alive[it.id]=true;});Object.keys(F.bindSelected).forEach(function(id){if(!alive[id])delete F.bindSelected[id];});var table=host.querySelector('.seltab'),tbody=table&&table.querySelector('tbody'),bar=$('f140BindBar');if(bar)bar.hidden=!tbody;if(!tbody)return;
    var rows={};Array.prototype.forEach.call(tbody.querySelectorAll('tr[data-iid]'),function(r){rows[Number(r.dataset.iid)]=r;});
    var blocks=[],seen={};items.forEach(function(it,index){var key=it.binding_group_id!=null?'g'+it.binding_group_id:'i'+it.id;if(seen[key]===undefined){seen[key]=blocks.length;blocks.push({key:key,group:it.binding_group_id,items:[]});}blocks[seen[key]].items.push(it);});
    var out=[],groupNumber=0;blocks.forEach(function(b){if(b.group!=null){var label='组合 '+(++groupNumber);out.push('<tr class="f140-bind-head"><td colspan="7">'+h(label)+' <button type="button" class="btn sm" onclick="F140.unbindGroup('+Number(b.group)+')">解除绑定</button></td></tr>');}
      b.items.forEach(function(it,index){var row=rows[it.id];if(!row)return;row.classList.toggle('f140-bound-item',b.group!=null);row.classList.toggle('f140-bound-last',b.group!=null&&index===b.items.length-1);row.insertAdjacentHTML('afterbegin','<td class="f140-bind-check"><input type="checkbox" aria-label="选择绑定商品"'+(F.bindSelected[it.id]?' checked':'')+' onchange="F140.bindSelected['+it.id+']=this.checked;F140.updateBindHint()"></td>');var cells=row.querySelectorAll('td');if(cells.length>2){if(it.source_album_name&&Number(it.source_album_id)!==Number((SEL.data.album||{}).id)){var source=document.createElement('div');source.className='f140-source-album';source.textContent=it.source_album_name;cells[2].appendChild(source);}var spec=Object.keys(it.spec||{}).map(function(k){return k+'：'+it.spec[k];}).join(' · ');if(spec){var el=document.createElement('div');el.className='f140-item-spec';el.textContent=spec;cells[2].appendChild(el);}}out.push(row);});
    });
    tbody.innerHTML='';out.forEach(function(row){if(typeof row==='string'){tbody.insertAdjacentHTML('beforeend',row);}else tbody.appendChild(row);});
    var head=table.querySelector('thead tr');if(head&&!head.querySelector('.f140-bind-check'))head.insertAdjacentHTML('afterbegin','<th class="f140-bind-check"></th>');var hint=$('f140BindHint');if(hint)hint.textContent='已勾选 '+Object.keys(F.bindSelected).filter(function(id){return F.bindSelected[id];}).length+' 项 · 勾选两个或以上可绑定';
  };
  var oldCart=window.selRenderCart;window.selRenderCart=function(){oldCart.apply(this,arguments);F.renderBindCart();};
  F.updateBindHint=function(){var hint=$('f140BindHint');if(hint)hint.textContent='已勾选 '+Object.keys(F.bindSelected).filter(function(id){return F.bindSelected[id];}).length+' 项 · 勾选两个或以上可绑定';};
  F.bindAction=function(action){var ids=Object.keys(F.bindSelected).filter(function(id){return F.bindSelected[id];}).map(Number);if(action==='bind'&&ids.length<2){toast('至少勾选两个商品');return;}if(!ids.length){toast('先勾选清单商品');return;}F.bindItems(action,ids);};

  F.renderBrowse = function(){
    var host=$('f140BrowseGrid'),q=String(($('f140BrowseSearch')||{}).value||'').trim().toLowerCase();if(!host||!F.browseSource)return;
    var data=F.browseSource,album=data.album||{},products=(data.products||[]).filter(function(p){return !q||((p.name||'')+' '+(p.sku||'')+' '+(p.category||'')+' '+JSON.stringify(p.spec||{})+' '+(p.variants||[]).map(function(v){return (v.code||'')+' '+(v.name||'')+' '+JSON.stringify(v.spec||{});}).join(' ')).toLowerCase().indexOf(q)>=0;});
    host.innerHTML=products.map(function(p){var arr=(data.images||{})[p.id]||(data.images||{})[String(p.id)]||[],all=arr.slice();(p.variants||[]).forEach(function(v){all=all.concat((data.variant_images||{})[v.id]||(data.variant_images||{})[String(v.id)]||[]);});var image=all[0];var specs=Object.keys(p.spec||{}).map(function(k){return '<div><b>'+h(k)+'</b><span>'+h(p.spec[k])+'</span></div>';}).join('');var variants=(p.variants||[]).map(function(v){return '<span class="f140-browse-variant">'+h(v.code||'型号')+(v.name?' · '+h(v.name):'')+'</span>';}).join('');return '<article class="f140-browse-card" data-pid="'+p.id+'"><button type="button" class="f140-browse-photo"'+(image?' onclick="F140.openBrowseImage('+image.id+',this)"':'')+'>'+(image?'<img src="'+picUrl(image.id,'view')+'" loading="lazy" alt="">':'<svg><use href="#i-lamp"/></svg>')+'</button><div class="f140-browse-content"><b class="f140-browse-name">'+h(p.name||p.sku||'未命名产品')+'</b><div class="f140-browse-meta">'+h(p.sku||'')+(p.category?' · '+h(p.category):'')+'</div>'+'<div class="f140-browse-price">'+h(album.show_price===false?'':F.price(p,album.rule_percent,album.base_currency||'CNY'))+'</div>'+(variants?'<div class="f140-browse-variants">'+variants+'</div>':'')+(specs?'<div class="f140-browse-specs">'+specs+'</div>':'<div class="f140-browse-empty">暂无参数</div>')+'</div></article>';}).join('')||'<div class="selempty">没有找到产品</div>';
    var count=$('f140BrowseCount');if(count)count.textContent=products.length+' / '+(data.products||[]).length+' 个产品 · '+(album.name||'');
  };
  F.openBrowseImage=function(imageId,el){var data=F.browseSource;if(!data)return;var pid=Number(el.closest('.f140-browse-card').dataset.pid),arr=((data.images||{})[pid]||[]).slice(),p=(data.products||[]).find(function(x){return Number(x.id)===pid;});(p&&p.variants||[]).forEach(function(v){arr=arr.concat((data.variant_images||{})[v.id]||[]);});var index=arr.findIndex(function(im){return Number(im.id)===Number(imageId);});if(arr.length)F.lightOpen(arr,Math.max(0,index),el.querySelector('img'));};
  F.loadBrowseAlbum=async function(id){id=Number(id);try{var data=await F.api('/api/albums/'+id+'/products');if(Number(F.browseAlbumId)!==id)return;F.browseSource=data;F.renderBrowse();}catch(e){if(Number(F.browseAlbumId)===id)error(e);}};
  F.browseEnter=function(){var sel=$('f140BrowseAlbum');if(!sel)return;var albums=ALBUMS||[];if(!albums.length){F.api('/api/albums').then(function(j){ALBUMS=j.albums||[];F.fillBrowseAlbums();}).catch(error);return;}F.fillBrowseAlbums();};
  F.fillBrowseAlbums=function(){var sel=$('f140BrowseAlbum');if(!sel)return;var albums=ALBUMS||[];if(!albums.length)return;var want=Number(F.browseAlbumId||curAlbum.id||albums[0].id);if(!albums.some(function(a){return Number(a.id)===want;}))want=Number(albums[0].id);sel.innerHTML=albums.map(function(a){return '<option value="'+a.id+'"'+(Number(a.id)===want?' selected':'')+'>'+h(a.name)+'</option>';}).join('');F.browseAlbumId=want;F.loadBrowseAlbum(want);};
  F.browseAlbumChanged=function(id){F.browseAlbumId=Number(id);F.browseSource=null;$('f140BrowseGrid').innerHTML='<div class="selempty">正在读取画册…</div>';F.loadBrowseAlbum(F.browseAlbumId);};
  var oldGo=window.go;window.go=function(p){var r=oldGo.apply(this,arguments);if(p==='browse')F.browseEnter();return r;};
  var oldCfLayout=window.cfLayout;window.cfLayout=function(){if(oldCfLayout)oldCfLayout.apply(this,arguments);var st=document.querySelector('.cf-stage');if(!st)return;var rect=st.getBoundingClientRect(),iz=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--iz'))||1,w=rect.width/iz,hgt=rect.height/iz;var side=Math.max(60,Math.min(F.previewTarget,Math.floor(w*.94),Math.floor(hgt*.94)));window.CF_SIDE=side;document.querySelectorAll('#cf .cf-item').forEach(function(el){el.style.width=side+'px';el.style.height=side+'px';});if(typeof renderCF==='function')renderCF();};
  F.previewSizeChanged=function(v){F.previewTarget=Number(v)||360;var label=$('f140PreviewValue');if(label)label.textContent=F.previewTarget+' px';try{localStorage.setItem('jfa.previewSize',String(F.previewTarget));}catch(e){}if(window.cfLayout)window.cfLayout();};
  F.negotiated=function(pid){F.negotiatedPid=pid;modal('协商总报价',field(((SEL.data&&SEL.data.currency)||BASE_CUR)+' 单价',input('fNegotiated','','number'))+button('加入选购单','F140.addNegotiated()'));};
  F.addNegotiated=async function(){try{var value=cents('fNegotiated');if(value==null)throw new Error('请填写协商金额');var j=await F.api('/api/selections/'+SEL.sid+'/items','POST',{product_id:F.negotiatedPid,qty:1,unit_price_cents:value});F.close();SEL.data=j;selRender();}catch(e){error(e);}};
  function install(){
    var style=document.createElement('link');style.rel='stylesheet';style.href=FX_API+'/features140.css';document.head.appendChild(style);
    var pricing=document.createElement('div');pricing.id='f140Pricing';$('varSec').insertBefore(pricing,$('varList'));
    var variants=document.createElement('div');variants.id='f140DetailVariants';variants.className='f140-actions';$('specSec').insertBefore(variants,$('specBox'));
    var actions=document.createElement('div');actions.className='f140-actions';actions.innerHTML=button('标签库','F140.manageTags()')+button('复制参数','F140.copyDialog()')+button('Excel 粘贴','F140.pasteDialog()');$('specRows').parentNode.insertBefore(actions,$('specRows'));
    var search=document.createElement('div');search.id='f140Search';search.innerHTML='<div class="f140-actions"><span class="tiny" id="f140SearchCount"></span><select class="inp" aria-label="搜索排序" onchange="F140.sort=this.value;F140.search()"><option value="relevance">相关度</option><option value="price_asc">价格升序</option><option value="price_desc">价格降序</option><option value="updated_at">最近更新</option></select></div><div id="f140Chips" class="f140-actions"></div><div id="f140Aggregate"></div><details><summary>标签筛选 / 数值分档</summary><div id="f140FacetList"></div></details><div id="f140Suggestions" class="f140-actions"></div>';$('prodSearch').closest('.search-w').after(search);$('prodSearch').placeholder='搜索：12V 6000K H7 / 200以下';
    var ver=document.createElement('button');ver.type='button';ver.id='f140Version';ver.className='btn sm';ver.textContent='版本信息';ver.onclick=F.about;document.querySelector('.sidebar').appendChild(ver);
    var settings=document.createElement('div');settings.className='f140-actions';settings.innerHTML=button('关于 / 版本','F140.about()')+button('参数标签库','F140.manageTags()')+button('合并价格报告','F140.importPrices()')+button('撤销价格合并','F140.undoReport()');$('p-set').prepend(settings);
    var pack=document.createElement('div');pack.className='f140-actions';pack.innerHTML=button('导出同事完整包','F140.fullArchive()','id="f140FullArchive"')+button('导出 .catalogue 数据包','F140.exportCatalogue()');$('p-pack').prepend(pack);
    if(!document.getElementById('p-browse')){
      var workNav=document.querySelector('.nav button[data-p="work"]');
      if(workNav){var browseNav=document.createElement('button');browseNav.type='button';browseNav.dataset.p='browse';browseNav.title='只读浏览产品，不进入编辑';browseNav.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/><path d="M8 10.5h5M10.5 8v5"/></svg>浏览';browseNav.onclick=function(){go('browse');};workNav.after(browseNav);}
      var page=document.createElement('section');page.className='page';page.id='p-browse';page.innerHTML='<div class="between f140-browse-head"><div><h2>浏览产品</h2><div class="muted">只读浏览画册内容，不会进入编辑模式</div></div><div class="f140-browse-tools"><select class="inp" id="f140BrowseAlbum" onchange="F140.browseAlbumChanged(this.value)"></select><input class="inp" id="f140BrowseSearch" placeholder="搜索名称、型号或参数" oninput="F140.renderBrowse()"></div></div><div class="tiny f140-browse-count" id="f140BrowseCount"></div><div class="f140-browse-grid" id="f140BrowseGrid"></div>';
      var pages=document.querySelector('.page-wrap'),selectPage=$('p-select');if(pages&&selectPage)pages.insertBefore(page,selectPage);
    }
    if(window.titles)window.titles.browse='浏览';if(window.stepMap)window.stepMap.browse=-1;
    var galbar=document.querySelector('#p-work .gal-bar'),tools=galbar&&galbar.children[1];
    if(tools&&!$('f140PreviewSize')){var size=document.createElement('label');size.className='f140-preview-control';size.innerHTML='<span>图片大小</span><input id="f140PreviewSize" type="range" min="180" max="640" step="10" value="'+F.previewTarget+'" oninput="F140.previewSizeChanged(this.value)"><b id="f140PreviewValue">'+F.previewTarget+' px</b>';tools.insertBefore(size,tools.firstChild);}
    var selSearch=$('selSearch');if(selSearch&&!$('f140SelAlbum')){var albumSel=document.createElement('select');albumSel.id='f140SelAlbum';albumSel.className='inp f140-sel-album';albumSel.title='选择用于挑货的画册';albumSel.onchange=function(){F.pickAlbumChanged(this.value);};selSearch.parentNode.insertBefore(albumSel,selSearch);}
    var selTable=$('selTable');if(selTable&&!$('f140BindBar')){var bind=document.createElement('div');bind.id='f140BindBar';bind.className='f140-bind-bar';bind.innerHTML='<span id="f140BindHint">勾选多个商品，可绑定成一组一起查看</span><button class="btn sm" type="button" onclick="F140.bindAction(\'bind\')">绑定所选</button><button class="btn sm" type="button" onclick="F140.bindAction(\'unbind\')">解除所选绑定</button>';selTable.before(bind);}
    var oldOpen=window.selOpen;if(oldOpen)window.selOpen=function(){F.bindSelected={};return oldOpen.apply(this,arguments);};
    var sheet=$('selSheetBtn');if(sheet){var pdf=document.createElement('button');pdf.type='button';pdf.className='btn';pdf.id='f140Pdf';pdf.textContent='导出 PDF';pdf.onclick=function(){if(SEL.sid)F.download('/api/selections/'+SEL.sid+'/pdf');else toast('先选择选购单');};sheet.after(pdf);}
    F.reloadTags().then(function(){if(product()){renderSpecRows(product().spec);renderVariants(product());F.detail();}F.search();}).catch(error);
    F.api('/api/desktop/info').then(function(j){F.info=j;ver.textContent='v'+j.version+' · 关于';ver.title='v'+j.version+' · 数据包 v'+j.schemaVersion+' · '+j.productCount+' 款产品';}).catch(function(){});
  }
  install();
})();
