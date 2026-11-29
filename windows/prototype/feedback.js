/* Album price policy. PI keeps its own monetary state. */
(function () {
  'use strict';
  var $=function(id){return document.getElementById(id);};
  var h=function(s){return escHtml(String(s==null?'':s));};
  var B=window.Feedback={tags:new Set()};
  var itemApi=window.selApi,itemQueue=Promise.resolve(),itemError=null;
  window.selApi=function(path,method,body){
    if(!method||method==='GET'||path.indexOf('/api/selection-items/')!==0)return itemApi.apply(this,arguments);
    var sid=SEL.sid;
    var request=itemQueue.catch(function(){}).then(function(){return itemApi(path,method,body);}).then(function(j){
      if(!j||j.ok!==true)throw new Error((j&&j.error&&j.error.message)||'明细保存失败');
      if(itemError&&itemError.sid===sid)itemError=null;return j;
    }).catch(function(e){itemError={sid:sid,error:e};throw e;});
    itemQueue=request;return request;
  };
  window.selFlushItems=async function(){
    Object.values(SEL.qtyJobs||{}).forEach(function(save){save();});
    await itemQueue;
    if(itemError&&itemError.sid===SEL.sid)throw itemError.error;
  };
  B.enabled=function(){return !curAlbum || curAlbum.show_price!==false;};
  B.paint=function(){
    var on=B.enabled();
    document.body.classList.toggle('album-price-disabled',!on);
    var price=$('pfirst');if(price)price.closest('.sec').classList.add('album-pricing-section');
    if($('pvis'))$('pvis').hidden=true;if($('pvz'))$('pvz').hidden=true;
    ['asetRule2','f140Pricing','fcUnpriced','fcHidden'].forEach(function(id){var el=$(id);if(el)el.hidden=!on;});
    var rule=$('asetRule2');if(rule)rule.closest('.fld').style.display=on?'':'none';
    var sort=document.querySelector('#f140Search select');if(sort){
      if(!B.sortOptions)B.sortOptions=sort.innerHTML;
      if(!on&&sort.querySelector('option[value="price_asc"]')){sort.querySelectorAll('option[value^="price_"]').forEach(function(o){o.remove();});if(/^price_/.test(F140.sort)){F140.sort='relevance';sort.value='relevance';F140.search();}}
      if(on&&!sort.querySelector('option[value="price_asc"]')){sort.innerHTML=B.sortOptions;sort.value=F140.sort;}
    }
    if($('prodSearch'))$('prodSearch').placeholder=on?'搜索：12V 6000K H7 / 200以下':'搜索名称、型号或参数';
    if(!on&&['unpriced','hidden'].indexOf(FILTER.chip)>=0)FILTER.chip='all';
    var done=$('doneRow');if(done)Array.from(done.children).slice(2).forEach(function(el){el.hidden=!on;});
  };
  ['fillForm','renderVariants','renderProductList','renderProductFoot','renderDone','_afterAlbumSaved','renderAlbumPage'].forEach(function(name){
    var old=window[name];if(typeof old!=='function')return;window[name]=function(){var r=old.apply(this,arguments);B.paint();return r;};
  });
  B.toggle=async function(id,on,input){
    input.disabled=true;input.closest('label').style.pointerEvents='none';
    try{if(typeof flushAllSync==='function')await flushAllSync();if(Object.values(SYNC).some(function(s){return s.pending||s.state==='retry'||s.state==='failed';}))throw new Error('请先完成产品保存后再切换价格');var j=await F140.api('/api/albums/'+id+'/price-visibility','PATCH',{enabled:on});
      applyAlbumSummary(j.album);if(curAlbum&&curAlbum.id===id){Object.assign(curAlbum,j.album);await loadProducts(id,curPid);B.paint();}
      if(F140.browseAlbumId===id)await F140.loadBrowseAlbum(id);
    }catch(e){input.checked=!on;toast(e.message);}finally{input.disabled=false;input.closest('label').style.pointerEvents='';}
  };
  var menu=window.openAlbumMenu;window.openAlbumMenu=function(ev,id){menu.apply(this,arguments);var a=ALBUMS.find(function(x){return x.id===id;}),el=$('albumMenu');if(!el||!a)return;var row=document.createElement('label');row.className='feedback-price-toggle';row.innerHTML='<span>价格</span><span class="switch"><input type="checkbox" aria-label="显示画册价格"'+(a.show_price!==false?' checked':'')+'><span></span></span>';row.querySelector('input').onchange=function(){B.toggle(id,this.checked,this);};var sep=el.querySelector('.sep');el.insertBefore(row,sep);el.style.top=Math.max(8,Math.min(parseFloat(el.style.top)||8,window.innerHeight-el.offsetHeight-8))+'px';};
  var settingsToggle=$('asetShowPrice2');if(settingsToggle)settingsToggle.closest('.fld').style.display='none';
  var albumSet=window.openAlbumSet;window.openAlbumSet=function(id){albumSet(id);var a=ALBUMS.find(function(x){return x.id===id;});if(a){$('asetRule').closest('.fld').style.display=a.show_price===false?'none':'';var currency=document.querySelector('#mAlbSet button[onclick*="openAlbumCur"]');if(currency)currency.style.display=a.show_price===false?'none':'';}};

  B.filter=function(name,on){if(on)B.tags.add(name);else B.tags.delete(name);F140.renderBrowse();};
  B.clear=function(){B.tags.clear();F140.renderBrowse();};
  var browse=F140.renderBrowse;F140.renderBrowse=function(){
    var data=F140.browseSource;if(!data)return;
    if(B.album!==F140.browseAlbumId){B.album=F140.browseAlbumId;B.tags.clear();}
    var names=new Set();(data.products||[]).forEach(function(p){Object.keys(p.spec||{}).forEach(function(k){names.add(k);});});
    B.tags.forEach(function(k){if(!names.has(k))B.tags.delete(k);});
    var bar=$('browseTagBar');if(!bar){bar=document.createElement('div');bar.id='browseTagBar';bar.className='feedback-filterbar';$('p-browse').appendChild(bar);}
    bar.innerHTML='<b>标签筛选</b><button class="btn sm" onclick="Feedback.clear()">全部</button>'+Array.from(names).sort().map(function(k){return '<label><input type="checkbox" data-tag="'+escAttr(k)+'"'+(B.tags.has(k)?' checked':'')+'>'+h(F140.label(k))+'</label>';}).join('')+'<span class="tiny">多选同时满足</span>';
    bar.querySelectorAll('input').forEach(function(el){el.onchange=function(){B.filter(el.dataset.tag,el.checked);};});
    var selected=Array.from(B.tags),filtered=(data.products||[]).filter(function(p){return selected.every(function(k){return Object.prototype.hasOwnProperty.call(p.spec||{},k);});});
    F140.browseSource=Object.assign({},data,{products:filtered});
    try{browse();$('f140BrowseCount').textContent=$('f140BrowseGrid').querySelectorAll('.f140-browse-card').length+' / '+data.products.length+' 个产品 · '+((data.album||{}).name||'');}
    finally{F140.browseSource=data;}
  };

  B.tierRow=function(t){return '<div class="feedback-tier"><input class="inp tier-min" type="number" min="1" placeholder="最少数量" value="'+h(t.min_qty||1)+'"><span>至</span><input class="inp tier-max" type="number" min="1" placeholder="无上限" value="'+h(t.max_qty==null?'':t.max_qty)+'"><input class="inp tier-price" inputmode="decimal" placeholder="单价 '+h(BASE_CUR)+'" value="'+h(t.price_cents==null?'':(t.price_cents/100).toFixed(2))+'"><button class="btn sm" type="button" onclick="this.parentElement.remove()">删除</button></div>';};
  B.addTier=function(){$('feedbackTiers').insertAdjacentHTML('beforeend',B.tierRow({min_qty:1}));};
  var meta=F140.variantMeta;F140.variantMeta=function(vid){meta(vid);if(!B.enabled())return;var p=productById(curPid),v=p.variants.find(function(x){return x.id===vid;}),d=$('f140Dialog').querySelector('.f140-body');
    var section=document.createElement('details');section.className='pi-details';section.innerHTML='<summary>PI 条件价 / 阶梯价</summary><p class="tiny">按本单每行数量匹配，整行使用一档。区间按从小到大填写，不能重叠；未命中时使用普通价。册级调整仍生效，仅 PI 使用这些规则。</p><div id="feedbackTiers">'+(v.price_tiers||[]).map(B.tierRow).join('')+'</div><button class="btn sm" onclick="Feedback.addTier()">添加档位</button><button class="btn sm" onclick="Feedback.saveTiers('+vid+')">保存阶梯价</button>';d.appendChild(section);
  };
  B.saveTiers=async function(vid){try{var tiers=Array.from($('feedbackTiers').children).map(function(row){var a=row.querySelector('.tier-min').value,b=row.querySelector('.tier-max').value,c=row.querySelector('.tier-price').value;if(!/^\d+$/.test(a)||(b&&!/^\d+$/.test(b))||!/^\d+(?:\.\d{1,2})?$/.test(c))throw new Error('请填写整数数量和最多两位小数的非负单价');return {min_qty:Number(a),max_qty:b?Number(b):null,price_cents:Math.round(Number(c)*100)};});var j=await F140.api('/api/variants/'+vid,'PATCH',{price_tiers:tiers});productById(curPid).variants=j.variants;if(j.album)applyAlbumSummary(j.album);renderVariants(productById(curPid));F140.close();}catch(e){toast(e.message);}};

  B.stampUI=function(){var p=PROFILES.find(function(x){return x.id===PROF_EDIT;}),box=$('feedbackStamp');if(!box){box=document.createElement('div');box.id='feedbackStamp';box.className='fld';$('profCompany').closest('.fld').after(box);}box.innerHTML='<div class="fl">公司电子章（PNG）</div>'+(p?'<div class="feedback-stamp-actions">'+(p.stamp_data?'<img src="'+escAttr(p.stamp_data)+'" alt="电子章预览">':'<span class="tiny">尚未上传电子章</span>')+'<input type="file" accept="image/png" aria-label="上传电子章" onchange="Feedback.uploadStamp(this)"><button class="btn sm" type="button" onclick="Feedback.deleteStamp()">删除电子章</button></div><p class="tiny">建议使用透明底正方形 PNG。新单据采用此章，已有 PI 可在卖方资料中更新电子章。</p>':'<p class="tiny">先保存公司资料，再上传电子章。</p>');};
  var prof=window.openProfile;window.openProfile=function(){prof.apply(this,arguments);B.stampUI();};
  B.uploadStamp=async function(input){var file=input.files[0],id=PROF_EDIT;if(!file||!id)return;input.disabled=true;try{var form=new FormData();form.append('file',file);var res=await fetch(FX_API+'/api/profiles/'+id+'/stamp',{method:'PUT',body:form}),j=await res.json();if(!res.ok||!j.ok)throw new Error((j.error||{}).message||'电子章保存失败');await loadProfiles();if(PROF_EDIT===id)B.stampUI();}catch(e){toast(e.message);}finally{input.disabled=false;}};
  B.deleteStamp=async function(){if(!PROF_EDIT)return;try{await F140.api('/api/profiles/'+PROF_EDIT+'/stamp','DELETE');await loadProfiles();B.stampUI();}catch(e){toast(e.message);}};
  var seller=$('piSellerPreview');if(seller){var btn=document.createElement('button');btn.className='btn sm';btn.textContent='更新本单电子章';btn.onclick=async function(){try{await PI141.save();SEL.data=await PI141.api('/api/selections/'+SEL.sid,'PATCH',{refresh_stamp:true});PI141.fill();}catch(e){PI141.error(e);}};seller.after(btn);}
  window.syncRename=function(token,current){var d=$('feedbackDevice');if(!d){d=document.createElement('dialog');d.id='feedbackDevice';document.body.appendChild(d);}d.innerHTML='<form method="dialog"><h3>设备备注</h3><p class="tiny">留空恢复设备名称</p><input class="inp" maxlength="40" id="feedbackDeviceName"><div class="f140-actions"><button class="btn" value="cancel">取消</button><button class="btn pri" id="feedbackDeviceSave" type="button">保存</button></div><p id="feedbackDeviceError" role="status"></p></form>';$('feedbackDeviceName').value=current||'';$('feedbackDeviceSave').onclick=async function(){try{await syncApi('/api/mobile/devices/'+encodeURIComponent(token),'PATCH',{name:$('feedbackDeviceName').value});d.close();syncRenderDevices();}catch(e){$('feedbackDeviceError').textContent=e.message;}};d.showModal();$('feedbackDeviceName').focus();};
  var style=document.createElement('style');style.textContent='.feedback-price-toggle .switch{display:inline-block;flex-shrink:0}.feedback-price-toggle .switch input{inset:0;width:100%;height:100%;margin:0;cursor:pointer}.feedback-price-toggle{display:flex;align-items:center;justify-content:space-between;gap:30px;padding:12px 16px;cursor:pointer}.album-price-disabled .album-pricing-section,.album-price-disabled #f140Pricing,.album-price-disabled #p-work .pti .m,.album-price-disabled #p-work .warn-d,.album-price-disabled #p-work .varprice,.album-price-disabled #p-work .rprice{display:none!important}.album-price-disabled #p-work .varrow{grid-template-columns:24px 1fr 24px}#p-browse.on{display:flex;flex-direction:column;min-height:calc(100vh - 94px)}.feedback-filterbar{position:sticky;bottom:0;background:var(--card,#fff);border:1px solid var(--line,#ddd);border-radius:12px;padding:12px;display:flex;align-items:center;gap:12px;overflow-x:auto;z-index:2;margin-top:auto;flex-shrink:0}.feedback-filterbar label{white-space:nowrap;display:flex;align-items:center;gap:5px}.feedback-tier{display:flex;gap:6px;margin:8px 0}.feedback-tier input{min-width:0;width:28%}.pi-clause-row{display:flex;gap:6px;align-items:flex-start;margin:8px 0}.pi-clause-row textarea{flex:1;min-height:68px;resize:vertical}.feedback-stamp-actions{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.feedback-stamp-actions img{width:96px;height:96px;object-fit:contain;border:1px solid #ddd}#feedbackDevice{border:1px solid #ddd;border-radius:12px;min-width:320px}#feedbackDevice::backdrop{background:#0006}';document.head.appendChild(style);B.paint();
})();
