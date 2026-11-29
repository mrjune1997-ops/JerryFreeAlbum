/* 多语言运行时。
 *
 * 设计要点
 * --------
 * 这个界面有 6000 行 HTML + 大量 JS 字符串拼接渲染，逐个给元素加 data-i18n
 * 既不现实，也一定会漏。所以这里走另一条路：**按中文原文匹配词典**。
 *
 *   - 词典是「中文原文 → 译文」，运行时遍历文本节点和 placeholder/title，
 *     命中原样替换，没收录的保留中文（不会出现一串 xxx.yyy 的 key）。
 *   - 原文存在 WeakMap 里，切回中文时能还原成原始文案，
 *     而不是拿「已经翻成英文的文本」再去查一遍词典。
 *   - 界面是 JS 动态拼的，所以挂 MutationObserver：新渲染出来的节点自动翻译，
 *     调用方不用在每个 render 函数末尾手动补一行。
 *
 * 为什么要 RTL 和别的语言分开处理
 * ------------------------------
 * 阿拉伯语不是「换字」，是整块版式镜像。只改文案会让侧栏留白、图标位置、
 * 进度条方向全错，所以同时设 <html dir> 和 html.i18n-rtl，CSS 里按需覆盖。
 */
(function () {
  'use strict';

  var D = window.I18N_DATA;
  if (!D) {
    // 没有数据就退化成空实现，让界面照常能用中文，不要抛错把整页打死
    window.I18N = {
      ready: false, lang: 'zh-Hans', langs: ['zh-Hans'],
      t: function (k) { return k; }, tr: function (s) { return s; },
      term: function (s) { return s; }, apply: function () {},
      setLang: function () { return Promise.resolve(); }
    };
    return;
  }

  var STORE_KEY = 'jerry.lang';
  var LANGS = D.langs || ['zh-Hans'];
  var DEF = D.default || 'zh-Hans';
  var RTL = D.rtl || [];

  var lang = DEF;

  /* 节点 → {src: 原文, out: 上次写进去的译文}
   * 两个字段都要存：应用自己会原地改文本（比如「0 个产品」→「168 个产品」），
   * 这时 src 必须跟着更新，否则切语言会把旧数字翻出来。 */
  var memo = new WeakMap();
  var suppress = false;
  var missed = false;       // 抑制期间发生过真实 DOM 变化，解除后要补扫一遍
  var observer = null;
  var pending = null;

  /* 译文缓存 + 预编译正则。
   *
   * 为什么必须有这一层
   * ------------------
   * 一次列表渲染会产生上千次文本节点翻译，而 translate() 原本每次都要
   * 对 70 条规则 new RegExp(...) —— 一遍列表就是几万个正则对象，
   * 界面从「点一下」变成「卡一下」，且随产品数线性变差。
   *
   * 正则和译文都与「文本 + 语言」一一对应，天然可缓存：
   *   rules / inlineRules  进程内编译一次
   *   cache                源文 → 译文，切语言时整体丢弃
   */
  var cache = new Map();
  var CACHE_MAX = 4000;
  var rules = null;
  var inlineRules = null;

  function prepare() {
    if (rules) return;
    rules = (D.patterns || []).map(function (r) {
      var copy = { re: null };
      for (var k in r) if (Object.prototype.hasOwnProperty.call(r, k)) copy[k] = r[k];
      try { copy.re = new RegExp(r.re); } catch (e) { copy.re = null; }
      return copy;
    });
    inlineRules = (D.inline || []).map(function (r) {
      var copy = { re: null };
      for (var k in r) if (Object.prototype.hasOwnProperty.call(r, k)) copy[k] = r[k];
      try { copy.re = new RegExp(r.re, 'g'); } catch (e) { copy.re = null; }
      return copy;
    });
  }

  function dict(l) {
    if (l === DEF) return null;
    var d = D.ui && D.ui[l];
    return d || null;
  }

  /* 单复数。中文「1 个产品」「2 个产品」同一个量词，英文却要 product/products。
   * 模板里若额外给了 en_one（ru_one 等）单数形式，数字正好是 1 时用它。
   *
   * 「数字是第几个捕获组」由规则自己声明 `count`（1 起算，默认 1）：
   * 「E2E 相册 · 1 个产品」里第 1 组是画册名，数量在第 2 组，
   * 按默认值判就会拿画册名去比 "1"，永远判不中，渲染成「1 products」。
   *
   * count 也可以是数组，表示「这几组数量全都是 1 才算单数」：
   * 「1 个产品 · 0 个型号 · 1 张图」里有 0，整句就不能用单数形式，
   * 否则会渲染成「1 product · 0 variant · 1 image」—— 0 配单数。
   */
  function pickTpl(rule, l, m) {
    /* 模板里已经内联了词形（{0|甲|乙}）就不再走 _one 分支。
     *
     * 两套机制并存是因为历史：早期只有「单数 / 复数」两档，用规则级的
     * `_one` 覆盖整句模板就够了（英/西/葡/阿至今如此）。俄语要三档，
     * 而且一条句子可能有多个名词各跟各的数字，整句覆盖做不到，
     * 才引入内联词形。若两者同时生效，内联的词形会被 _one 整句替换掉，
     * 等于白写 —— 所以有内联就以内联为准。 */
    if (rule[l] && /\{\d\|/.test(rule[l])) return rule[l];

    var idx = rule.count == null ? [1]
            : (Object.prototype.toString.call(rule.count) === '[object Array]'
               ? rule.count : [rule.count]);
    var allOne = true;
    for (var i = 0; i < idx.length; i++) {
      var g = m[idx[i]];
      if (g == null || String(g).trim() !== '1') { allOne = false; break; }
    }
    if (allOne) {
      var one = rule[l + '_one'];
      if (one) return one;
    }
    return rule[l];
  }

  /* 把一句中文原文翻成当前语言。
   * 三级命中：整句词典 → 整句模板 → 句中片段替换。
   * 第三级是给「Lang Test · 1 个产品」这种由后端数据拼出来的标题用的：
   * 整体匹配不上，但里面那一段该翻。
   *
   * nest=false 表示「这一层不要再往下翻」：只在模板填空时用，
   * 防止一条规则翻出来的结果又被拿去匹配规则，绕成死循环。 */
  function translate(text, l, nest) {
    if (!text || l === DEF) return text;

    var key = (nest === false ? '0' : '1') + l + '\u0000' + text;
    var hitCache = cache.get(key);
    if (hitCache !== undefined) return hitCache;

    prepare();
    var out = translateUncached(text, l, nest);

    // 超量就整体丢弃，而不是做 LRU：这里的值是纯函数结果，丢了最多重算一次，
    // 维护链表反而多一层出错面。
    if (cache.size >= CACHE_MAX) cache.clear();
    cache.set(key, out);
    return out;
  }

  function translateUncached(text, l, nest) {
    var d = dict(l);
    if (d) {
      var hit = d[text];
      if (hit != null) return hit;
    }

    var list = rules;
    for (var i = 0; i < list.length; i++) {
      if (!list[i][l] || !list[i].re) continue;
      var m = list[i].re.exec(text);
      if (!m) continue;
      var tpl = pickTpl(list[i], l, m);
      if (!tpl) continue;
      return fill(tpl, m, nest !== false);
    }

    var inl = inlineRules;
    if (inl.length) {
      var out = text;
      for (var j = 0; j < inl.length; j++) {
        var t2 = inl[j][l];
        if (!t2 || !inl[j].re) continue;
        inl[j].re.lastIndex = 0;      // 带 g 的正则是有状态的，复用前必须归零
        out = out.replace(inl[j].re, function () {
          // 回调参数是 (整段, 组1, 组2…, 位置, 原串)，后两个要丢掉
          return fill(t2, Array.prototype.slice.call(arguments, 0, -2));
        });
      }
      return out;
    }
    return text;
  }

  /* 把 {0}{1} 换成捕获组。m[0] 是整段，m[1] 起才是组。
   *
   * 捕获组自己也可能要翻：像「共 3 个产品 · 2 张图」这种句子，
   * 数字后面跟的量词在中文里是「个 / 张」，英文得变成 products / images。
   * 光把整句模板换成英文、把「3」原样填进去，会得到「Total 3 · 2」，
   * 量词整个丢掉。
   *
   * 但只对「数字开头 + 中文量词」的组再翻一层 —— 其余组多半是用户数据
   * （画册名、产品名、型号），按界面词典改写就是把数据当文案改了。
   * 例如「2027 户外照明画册」恰好也以数字开头，翻不到就原样返回，
   * 不会因为这条规则被改坏。 */
  var CN_QTY = /^\d+\s*[\u4e00-\u9fff]+$/;

  function shouldNest(g, l) {
    if (CN_QTY.test(g)) return true;
    // 整段就是一条词典键：那它一定是界面文案，不是用户数据
    var d = dict(l);
    return !!(d && d[g] != null);
  }

  /* 俄语（及未来任何多档语言）的词形选择。
   *
   * 为什么模板里要内联词形，而不是在外面配 _one/_few/_many
   * ----------------------------------------------------
   * 一条句子里可能有两个名词，各自跟着不同的数字：
   *   「r1 · 3 个产品」  →  r1 · 3 товара
   *   「1 个产品 · 0 个型号」→ 1 товар · 0 вариантов
   * 靠规则级的一个 count 声明「名词跟第几个数字」只能覆盖单名词的句子，
   * 多名词时必然有一半错。
   *
   * 所以词形写在它该出现的位置：`{1|товар|товара|товаров}`，
   * 运行时取第 1 组数字、按该语言的档位挑一个。名词和数字绑在一起，
   * 不会串。没有内联词形的 `{0}` 保持原义（直接填值）。
   *
   * 档位规则只实现俄语三档 —— 界面上只有「几个产品/几张图」这种计数，
   * 不需要 CLDR 全表。其他语言一律两档：1 用第一形，其余用第二形；
   * 只给两个词形时，第三个参数省略即自动复用第二形。
   */
  var RU_PLURAL = function (n) {
    var abs = Math.abs(n) % 100;
    var last = abs % 10;
    if (abs >= 11 && abs <= 14) return 2;      // 11–14 一律第三形
    if (last === 1) return 0;                   // 1, 21, 31
    if (last >= 2 && last <= 4) return 1;       // 2–4, 22–24
    return 2;                                   // 0, 5–20, 25–30
  };

  /* 按语言与数字挑词形。forms 是 | 分隔的候选，1–3 个。 */
  function pickForm(forms, l, num) {
    var n = forms.length;
    if (!n) return '';
    if (l === 'ru') {
      var k = RU_PLURAL(num);
      return forms[Math.min(k, n - 1)];
    }
    // 两档语言：1 → 第一形，其余 → 最后一形
    return (num === 1) ? forms[0] : forms[n - 1];
  }

  /* 把 {N} 换成捕获组，把 {N|甲|乙|丙} 换成「数字 + 按 N 变格的词」。
   *
   * 内联词形**自带数字**：写 `{0|товар|товара|товаров}` 而数字是 3，
   * 结果必须是 `3 товара`，不是 `товара`。中文原文「3 个产品」里的 3
   * 由占位符负责带出来 —— 词形只是替换量词「个产品」。
   *
   * 注意 `{0}` 与 `{0|...}` 的捕获组编号都是从 0 起算，与 m[1] 对应
   * （m[0] 是整段匹配），这个 +1 容易漏。 */
  function fill(tpl, m, nest) {
    return tpl.replace(/\{(\d)((?:\|[^}|]*)*)\}/g, function (_, n, forms) {
      var i = +n;
      var g = m[i + 1];
      if (g == null) return '';

      if (forms) {
        var num = parseInt(String(g).replace(/[^\d-]/g, ''), 10);
        if (isNaN(num)) return g;
        var word = pickForm(forms.slice(1).split('|'), lang, num);
        // 数字原样带出（保留原文写法，如 "007" 不该被吃掉前导零）
        return String(g).trim() + ' ' + word;
      }

      if (nest && shouldNest(g, lang)) {
        // 只做一层：组里再匹配到模板，结果是确定的，不会循环
        return translate(g, lang, false);
      }
      return g;
    });
  }

  var SKIP_TAGS = { SCRIPT: 1, STYLE: 1, TEXTAREA: 1, CODE: 1, PRE: 1, SVG: 1 };

  function isSkipped(el) {
    if (!el || el.nodeType !== 1) return true;
    var tag = String(el.nodeName || '').toUpperCase();
    if (SKIP_TAGS[tag]) return true;
    if (el.isContentEditable) return true;
    // 用户自己的数据（产品名、型号、目录名）不能按界面词典改写：
    // 一个产品恰好叫「包装」就会被翻成 Packaging，那是把数据当文案改了。
    if (el.hasAttribute && el.hasAttribute('data-i18n-skip')) return true;
    return false;
  }

  function trTextNode(node) {
    var parent = node.parentNode;
    if (isSkipped(parent)) return;

    var cur = node.nodeValue;
    if (!cur || !/\S/.test(cur)) return;

    var rec = memo.get(node);
    if (!rec) {
      rec = { src: cur, out: cur };
      memo.set(node, rec);
    } else if (cur !== rec.out) {
      // 应用原地改了这行，以它为准当作新的原文
      rec.src = cur;
    }

    /* 前后空白要留住。界面里大量这种拼接：
         '本地库 · <b>3</b> 本画册'
       文本节点是「本地库 · 」，带一个尾空格。按原样查词典永远不命中，
       所以只把中间那段去掉空白后去查，翻完再接回去。 */
    var m = /^(\s*)([\s\S]*?)(\s*)$/.exec(rec.src);
    var out = m[1] + translate(m[2], lang) + m[3];

    if (out !== cur) {
      node.nodeValue = out;
      rec.out = out;
    } else {
      rec.out = cur;
    }
  }

  var ATTRS = ['placeholder', 'title', 'aria-label', 'alt'];

  function trAttrs(el) {
    if (!el || el.nodeType !== 1) return;
    for (var i = 0; i < ATTRS.length; i++) {
      var a = ATTRS[i];
      if (!el.hasAttribute || !el.hasAttribute(a)) continue;
      var cur = el.getAttribute(a);
      if (!cur || !/\S/.test(cur)) continue;

      var key = '__i18n_' + a;
      if (el[key] == null) el[key] = cur;      // 首次记下原文
      else if (cur !== el['__i18n_out_' + a]) el[key] = cur;

      var out = translate(el[key], lang);
      if (out !== cur) {
        el.setAttribute(a, out);
        el['__i18n_out_' + a] = out;
      } else {
        el['__i18n_out_' + a] = cur;
      }
    }
  }

  function accept(n) {
    // 文本节点看父元素是否属于「不该翻」的区域；元素节点看自己。
    // FILTER_REJECT 会连带跳过整个子树，正是我们要的。
    var host = n.nodeType === 3 ? n.parentNode : n;
    return isSkipped(host) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
  }

  function walk(root) {
    if (!root) return;
    if (root.nodeType === 3) {
      if (!isSkipped(root.parentNode)) trTextNode(root);
      return;
    }
    if (root.nodeType !== 1 || isSkipped(root)) return;

    trAttrs(root);

    var w = document.createTreeWalker(
      root,
      NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT,
      { acceptNode: accept }
    );

    var n = w.nextNode();
    while (n) {
      if (n.nodeType === 3) trTextNode(n);
      else trAttrs(n);
      n = w.nextNode();
    }
  }

  function apply(root) {
    if (lang === DEF) return;         // 中文是原始语言，什么都不用做
    suppress = true;
    try {
      walk(root || document.body);
    } finally {
      // 自己写入会再次触发 observer。这里用宏任务解除抑制，
      // 期间若有业务代码在 i18n:changed 里重渲染（常见），
      // 那一批 DOM 会被抑制吞掉 —— 所以必须补跑一次，否则新渲染的内容停在中文。
      setTimeout(function () {
        suppress = false;
        if (missed) { missed = false; apply(document.body); }
      }, 0);
    }
  }

  /* 新增节点单独排队翻译。
   *
   * 以前无论变了多少只扫 document.body：一次列表渲染新增 200 行，
   * 就会把整页（几千个文本节点）从头翻一遍，还要翻好几轮 ——
   * 越翻越慢，且每次都在主线程上做。改成只扫「新加的那一小块」后，
   * 工作量与新增内容成正比，而不是与页面总大小成正比。 */
  var pendingNodes = [];

  /* 节点是否位于「不该翻」的区域里（含祖先）。
   *
   * 只扫新增节点时，walk() 看不到祖先链：某个 data-i18n-skip 元素后来被
   * innerHTML 重写，新增的子节点自己不带标记，就会被当成界面文案翻译 ——
   * 产品名里恰好出现「包装」就会变成 Packaging，等于改了用户数据。
   * 所以入队前先顺着 parentNode 往上问一遍。 */
  function inSkippedArea(n) {
    var el = n.nodeType === 3 ? n.parentNode : n;
    while (el && el.nodeType === 1) {
      if (isSkipped(el)) return true;
      el = el.parentNode;
    }
    return false;
  }

  function scheduleNodes(nodes) {
    for (var i = 0; i < nodes.length; i++) pendingNodes.push(nodes[i]);
    if (pending) return;
    pending = requestAnimationFrame(function () {
      pending = null;
      var batch = pendingNodes;
      pendingNodes = [];
      if (lang === DEF) return;
      suppress = true;
      try {
        for (var j = 0; j < batch.length; j++) {
          var n = batch[j];
          if (!n || !n.isConnected) continue;   // 已经又被移除的节点不用翻
          if (inSkippedArea(n)) continue;
          walk(n);
        }
      } finally {
        setTimeout(function () {
          suppress = false;
          if (missed) { missed = false; apply(document.body); }
        }, 0);
      }
    });
  }

  function startObserver() {
    if (observer || !window.MutationObserver) return;
    observer = new MutationObserver(function (muts) {
      if (lang === DEF) return;
      if (suppress) { missed = true; return; }
      var nodes = [];
      for (var i = 0; i < muts.length; i++) {
        var m = muts[i];
        if (m.type === 'childList') {
          for (var k = 0; k < m.addedNodes.length; k++) nodes.push(m.addedNodes[k]);
        } else if (m.type === 'characterData') {
          nodes.push(m.target);
        }
      }
      if (nodes.length) scheduleNodes(nodes);
    });
    observer.observe(document.body, {
      childList: true, subtree: true, characterData: true
    });
  }

  function applyDir(l) {
    var html = document.documentElement;
    var rtl = RTL.indexOf(l) >= 0;
    html.setAttribute('lang', l);
    html.setAttribute('dir', rtl ? 'rtl' : 'ltr');
    html.classList.toggle('i18n-rtl', rtl);
    html.classList.toggle('i18n-ltr', !rtl);
  }

  function persist(l) {
    try { localStorage.setItem(STORE_KEY, l); } catch (e) { /* 隐私模式 */ }
  }

  function restore() {
    var saved = '';
    try { saved = localStorage.getItem(STORE_KEY) || ''; } catch (e) { }
    if (saved && LANGS.indexOf(saved) >= 0) return saved;
    // 跟随系统：把 zh-CN / zh-TW / en-US 之类归一化到我们支持的语言
    var sys = (navigator.language || '').toLowerCase();
    if (sys.indexOf('zh') === 0) return DEF;
    for (var i = 0; i < LANGS.length; i++) {
      if (sys.indexOf(LANGS[i].toLowerCase().split('-')[0]) === 0) return LANGS[i];
    }
    return DEF;
  }

  function setLang(l, opts) {
    if (LANGS.indexOf(l) < 0) l = DEF;
    var prev = lang;
    lang = l;
    /* 缓存是「源文 → 某语言的译文」，换语言必须整体丢弃，
       否则会把上一种语言的译文当成这次的结果复用。 */
    cache.clear();
    applyDir(l);
    persist(l);

    if (l === DEF) {
      // 回中文要从原文档还原，不能只依赖 memo（有些节点是 innerHTML 重建的）
      suppress = true;
      try { restoreAll(); } finally { setTimeout(function () { suppress = false; }, 0); }
    } else {
      apply(document.body);
    }

    document.dispatchEvent(new CustomEvent('i18n:changed', {
      detail: { lang: l, prev: prev }
    }));
    return Promise.resolve(l);
  }

  /* 切回中文：把所有被翻译过的文本节点写回原文 */
  function restoreAll() {
    var w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, null);
    var n = w.nextNode();
    while (n) {
      var rec = memo.get(n);
      if (rec && n.nodeValue !== rec.src) n.nodeValue = rec.src;
      n = w.nextNode();
    }
    var els = document.querySelectorAll('[placeholder],[title],[aria-label],[alt]');
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      for (var j = 0; j < ATTRS.length; j++) {
        var a = ATTRS[j], k = '__i18n_' + a;
        if (el[k] != null && el.hasAttribute(a)) el.setAttribute(a, el[k]);
      }
    }
  }

  window.I18N = {
    ready: true,
    langs: LANGS,
    rtl: RTL,
    names: D.names || {},
    termNames: D.englishNames || {},
    get lang() { return lang; },
    get isRtl() { return RTL.indexOf(lang) >= 0; },

    /** 键式取值（手机端那套 key，桌面端也用得上） */
    t: function (key) {
      var vars = Array.prototype.slice.call(arguments, 1);
      var table = (D.strings && D.strings[lang]) || (D.strings && D.strings[DEF]) || {};
      var s = table[key];
      if (s == null) s = (D.strings && D.strings[DEF] && D.strings[DEF][key]) || key;
      return s.replace(/\{(\d)\}/g, function (_, i) {
        return vars[+i] != null ? vars[+i] : '';
      });
    },

    /** 中文原文 → 译文。未收录返回原样。 */
    tr: function (s) { return translate(s, lang); },

    /** 产品参数名（电压/流明…）的译文 */
    term: function (s) {
      if (lang === DEF) return s;
      var table = (D.terms && D.terms[lang]) || {};
      return table[s] != null ? table[s] : s;
    },

    /** 手动重扫。动态 innerHTML 之后可调用，但 observer 通常已经处理了。 */
    apply: function (root) { apply(root); },
    setLang: setLang
  };

  function boot() {
    lang = restore();
    applyDir(lang);
    if (lang !== DEF) apply(document.body);
    startObserver();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
