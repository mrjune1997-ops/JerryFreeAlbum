/* Product columns stay intact: one ranked row sorts columns, multiple rows do not. */
(function () {
  'use strict';
  var C = window.ProductComparison = {albumId: null, products: [], ids: [], tags: new Set(), data: null, seq: 0, loaded: false, pending: false};
  var $ = function (id) { return document.getElementById(id); };
  var h = function (value) { return escHtml(String(value == null ? '' : value)); };
  var attr = function (value) { return escAttr(String(value == null ? '' : value)); };

  C.message = function (text) { $('compareStatus').textContent = text; };
  C.resetResult = function () {
    C.data = null;
    C.message('参数或产品已调整，请点击“一键对比”。');
    C.draw();
  };
  C.open = async function () {
    try {
      var response = await F140.api('/api/albums');
      var albums = response.albums || [];
      var id = C.albumId || (curAlbum && curAlbum.id) || (albums[0] && albums[0].id);
      $('compareAlbum').innerHTML = albums.map(function (album) {
        return '<option value="' + album.id + '">' + h(album.name) + '</option>';
      }).join('');
      if (!albums.some(function (album) { return album.id === id; })) id = albums[0] && albums[0].id;
      if (!id) { C.message('请先创建或导入画册。'); return; }
      $('compareAlbum').value = String(id);
      await C.load(id);
    } catch (error) { C.message('读取失败：' + error.message); }
  };
  C.load = async function (id) {
    var seq = ++C.seq;
    var changed = C.albumId !== id;
    C.albumId = id;
    C.loaded = false;
    if (changed) { C.ids = []; C.tags.clear(); }
    C.products = []; C.data = null; C.preview = null; C.pending = true;
    $('compareFilter').value = '';
    C.drawPicker(); C.draw(); C.message('正在读取产品…');
    try {
      var result = await F140.api('/api/albums/' + id + '/products');
      if (seq !== C.seq) return;
      C.products = result.products || [];
      C.images = result.images || {}; C.variantImages = result.variant_images || {};
      C.ids = C.ids.filter(function (pid) { return C.products.some(function (p) { return p.id === pid; }); });
      C.loaded = true; C.drawPicker();
      await C.fetch(false);
    } catch (error) { if (seq === C.seq) { C.pending = false; C.draw(); C.message('读取失败：' + error.message); } }
  };
  C.drawPicker = function () {
    var query = $('compareFilter').value.trim().toLocaleLowerCase();
    var list = C.products.filter(function (p) { return (p.sku + ' ' + p.name).toLocaleLowerCase().indexOf(query) >= 0; });
    $('compareCount').textContent = '已选 ' + C.ids.length + ' / 10 款';
    $('compareProducts').innerHTML = list.map(function (p) {
      var checked = C.ids.indexOf(p.id) >= 0;
      return '<label class="compare-product"><input type="checkbox" data-product-id="' + p.id + '" ' + (checked ? 'checked ' : '') + (!checked && C.ids.length >= 10 ? 'disabled ' : '') +
        'onchange="ProductComparison.choose(' + p.id + ',this.checked)">' + C.cover(p) + '<span><b>' + h(p.sku) + '</b><small>' + h(p.name) + '</small></span></label>';
    }).join('') || '<p class="tiny">' + (C.loaded ? '没有匹配的产品。' : '正在读取…') + '</p>';
    $('compareLimit').hidden = C.ids.length < 10;
  };
  C.choose = function (pid, on) {
    if (on && C.ids.length >= 10) { toast('最多对比 10 款，请先移除一款'); C.drawPicker(); return; }
    if (on && C.ids.indexOf(pid) < 0) C.ids.push(pid);
    if (!on) C.ids = C.ids.filter(function (id) { return id !== pid; });
    C.data = null; C.preview = null; C.drawPicker(); C.draw();
    C.fetch(false);
  };
  C.cover = function(p) {
    var source=C.products.find(function(x){return x.id===p.id;})||p, images=(C.images||{})[p.id]||[];
    if(!images.length)(source.variants||[]).some(function(v){images=(C.variantImages||{})[v.id]||[];return images.length;});
    return images.length ? '<img class="compare-cover" src="'+attr(picUrl(images[0].id,'thumb'))+'" alt="" loading="lazy">' : '<span class="compare-cover compare-no-image">无图</span>';
  };
  C.move = function(pid, target) {
    var shown=C.data||C.preview;if(!shown||pid===target)return;
    var ids=shown.products.map(function(p){return p.id;});
    var from=ids.indexOf(pid),to=ids.indexOf(target);if(from<0||to<0)return;
    ids.splice(from,1);ids.splice(to,0,pid);C.ids=ids;
    ++C.seq; C.pending=false; C.data=null;
    C.preview=Object.assign({},shown,{products:ids.map(function(id){return shown.products.find(function(p){return p.id===id;});}),
      rows:shown.rows.map(function(row){return Object.assign({},row,{cells:ids.map(function(id){return row.cells.find(function(c){return c.productId===id;});})});})});
    C.draw(); C.message('产品顺序已调整，请点击“一键对比”。');
  };
  C.toggle = function (tagId, on) {
    if (on) C.tags.add(tagId); else C.tags.delete(tagId);
    ++C.seq; // An in-flight ranking must not repaint after the selection changes.
    C.pending = false;
    C.resetResult();
  };
  C.clearTags = function () { C.tags.clear(); ++C.seq; C.pending = false; C.resetResult(); };
  C.fetch = async function (rank) {
    var seq = ++C.seq;
    C.pending = true; C.draw();
    if (!C.ids.length) {
      C.pending = false; C.preview = C.data = null;
      C.message('先在左侧选择产品，再勾选需要排名的参数。'); C.draw(); return;
    }
    C.message(rank ? '正在对比…' : '正在对齐参数…');
    try {
      var result = await F140.api('/api/desktop/product-comparison', 'POST', {
        productIds: C.ids.slice(), rankTagIds: rank ? Array.from(C.tags) : []
      });
      if (seq !== C.seq) return;
      C.pending = false;
      // Preview is always returned to the original selection order after changes.
      if (!rank) {
        C.preview = result;
        var current = new Set(result.rows.map(function (row) { return row.tagId; }));
        C.tags.forEach(function (tag) { if (!current.has(tag)) C.tags.delete(tag); });
        C.data = null;
        C.message('勾选参数后点击“一键对比”。只选一项会排序，多选则保持产品选入顺序。');
      } else {
        C.data = result;
        var skipped = result.rows.filter(function (row) { return row.selected && !row.comparable; }).length;
        C.message((result.sortedColumns ? '已按所选参数从高到低排列整列产品。' : C.tags.size > 1 ? '已按产品手动基准顺序展示，各行独立排名。' : '该参数暂不能排名，产品顺序不变。') +
          (skipped ? ' ' + skipped + ' 项无法排名，原因见参数行。' : ''));
      }
      C.draw();
    } catch (error) {
      if (seq === C.seq) { C.pending = false; C.data = null; C.draw(); C.message('对比失败：' + error.message); }
    }
  };
  C.run = function () {
    if (C.ids.length < 2) { toast('请至少选择两款产品'); return; }
    if (!C.tags.size) { toast('请勾选需要排名的参数'); return; }
    C.fetch(true);
  };
  C.displayValue = function (cell, row) {
    if (cell.value == null || !String(cell.value).trim()) return '—';
    var value = String(cell.value), unit = cell.unit || row.unit;
    // Legacy values already include units; independently configured units do not.
    if (unit && /^\s*(?:≈|~)?\s*-?\d+(?:\.\d+)?(?:\s*[-–~至到]\s*-?\d+(?:\.\d+)?)?\s*$/.test(value)) value += ' ' + unit;
    return value;
  };
  C.draw = function () {
    var data = C.data || C.preview;
    $('compareRun').disabled = C.pending || C.ids.length < 2 || !C.tags.size;
    $('compareRule').textContent = C.tags.size === 1 ? '已选 1 项：对比后整列产品从高到低排列。' : C.tags.size > 1 ? '已选 ' + C.tags.size + ' 项：保留产品手动基准顺序，各行独立排名。' : '尚未勾选排名参数。';
    if (!data || !data.products.length) {
      $('compareTable').innerHTML = '<div class="compare-empty">' + (C.ids.length ? '正在对齐所选产品的参数…' : '在左侧勾选产品，每列一个产品，最多 10 款。') + '</div>';
      return;
    }
    $('compareTable').innerHTML = '<table class="compare-table"><thead><tr><th scope="col">排名参数</th>' + data.products.map(function (p) {
      return '<th scope="col" draggable="true" tabindex="0" title="拖动调整顺序，或使用 Alt 加左右方向键" data-product-id="' + p.id + '">'+C.cover(p)+'<b>' + h(p.sku) + '</b><small>' + h(p.name) + '</small><button class="btn sm" onclick="ProductComparison.choose(' + p.id + ',false)" aria-label="移除 ' + attr(p.sku) + '">移除</button></th>';
    }).join('') + '</tr></thead><tbody>' + data.rows.map(function (row) {
      var selected = C.tags.has(row.tagId), active = selected && !!C.data;
      return '<tr data-tag-id="' + attr(row.tagId) + '" class="' + (selected ? 'compare-selected' : 'compare-neutral') + '"><th scope="row"><label><input type="checkbox" data-tag-id="' + attr(row.tagId) + '" ' + (selected ? 'checked ' : '') +
        'onchange="ProductComparison.toggle(this.dataset.tagId,this.checked)"><span>' + h(row.name) + '</span></label>' +
        (!row.comparable ? '<small>' + h(row.reason) + '</small>' : '') + '</th>' + row.cells.map(function (cell) {
          var win = active && cell.winner;
          return '<td data-product-id="' + cell.productId + '" class="' + (win ? 'compare-winner' : '') + '">' + h(C.displayValue(cell, row)) + '</td>';
        }).join('') + '</tr>';
    }).join('') + (data.rows.length ? '' : '<tr><td colspan="' + (data.products.length + 1) + '">所选产品暂无产品级参数，可先到产品管理添加。</td></tr>') + '</tbody></table>';
    $('compareTable').querySelectorAll('thead th[data-product-id]').forEach(function(th){
      var id=Number(th.dataset.productId);
      th.ondragstart=function(ev){C.dragId=id;ev.dataTransfer.setData('text/plain',String(id));ev.dataTransfer.effectAllowed='move';};
      th.ondragover=function(ev){if(C.dragId!=null)ev.preventDefault();};
      th.ondrop=function(ev){ev.preventDefault();if(C.dragId!=null)C.move(C.dragId,id);C.dragId=null;};
      th.ondragend=function(){C.dragId=null;};
      th.onkeydown=function(ev){if(!ev.altKey||['ArrowLeft','ArrowRight'].indexOf(ev.key)<0)return;ev.preventDefault();var ids=data.products.map(function(p){return p.id;}),i=ids.indexOf(id)+(ev.key==='ArrowLeft'?-1:1);if(ids[i]!=null){C.move(id,ids[i]);var el=$('compareTable').querySelector('th[data-product-id="'+id+'"]');if(el)el.focus();}};
    });
  };

  function install() {
    var nav = document.createElement('button'); nav.type = 'button'; nav.dataset.p = 'compare';
    nav.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 20V9h4v11M10 20V4h4v16M16 20V12h4v8"/></svg>产品对比';
    nav.onclick = function () { go('compare'); };
    var other = Array.from(document.querySelectorAll('.nav .lbl')).find(function (node) { return node.textContent.trim() === '其他'; });
    if (other) other.after(nav); else document.querySelector('.nav').appendChild(nav);
    var page = document.createElement('section'); page.id = 'p-compare'; page.className = 'page';
    page.innerHTML = '<div class="compare-head"><h2>产品横向对比</h2><p>每列一个产品，每行一个参数。先选产品，再勾选参数，最后一键对比。</p></div>' +
      '<div class="compare-layout"><aside class="compare-picker"><label for="compareAlbum">选择画册</label><select class="inp" id="compareAlbum" onchange="ProductComparison.load(Number(this.value))"></select>' +
      '<input class="inp" id="compareFilter" placeholder="搜索产品名称 / 编号" aria-label="搜索对比产品" oninput="ProductComparison.drawPicker()"><b id="compareCount">已选 0 / 10 款</b>' +
      '<p id="compareLimit" class="tiny" hidden>已达 10 款上限，移除一款后可继续添加。</p><div id="compareProducts"></div></aside>' +
      '<div class="compare-results"><div class="compare-toolbar"><button class="btn primary" id="compareRun" onclick="ProductComparison.run()" disabled>一键对比</button>' +
      '<button class="btn" onclick="ProductComparison.clearTags()">取消参数勾选</button><button class="btn" onclick="ProductComparison.open()">刷新数据</button><span id="compareRule"></span></div>' +
      '<p class="compare-legend"><span class="compare-winner">红色：所选参数中的最高值</span><span>未勾选：仅展示</span><span>范围按上限，缺失不当作 0</span></p>' +
      '<p id="compareStatus" role="status" aria-live="polite"></p><div id="compareTable" class="compare-scroll" tabindex="0" aria-label="产品参数对比表，可横向滚动"></div></div></div>';
    document.querySelector('.page-wrap').appendChild(page);
    titles.compare = '产品对比'; stepMap.compare = -1;
    var oldGo = window.go;
    window.go = function (name) { var result = oldGo.apply(this, arguments); if (name === 'compare') C.open(); return result; };
    C.draw();
  }
  install();
})();
