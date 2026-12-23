/* 数值日拆 · 图鉴(dex) + 卡牌库(cards) 交互脚本（无依赖） */
(function () {
  var dataEl = document.getElementById('app-data');
  if (!dataEl) return;
  var ENTRIES = JSON.parse(dataEl.textContent);
  var byDate = {};
  ENTRIES.forEach(function (e) { byDate[e.date] = e; });
  function $(s, r) { return (r || document).querySelector(s); }
  function $all(s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); }
  function esc(s) {
    var d = document.createElement('div');
    d.textContent = s == null ? '' : String(s);
    return d.innerHTML;
  }
  var dex = document.getElementById('dex-app');
  if (dex) initDex();
  var cards = document.getElementById('cards-app');
  if (cards) initCards();

  /* ---------------- 数值图鉴 ---------------- */
  function initDex() {
    var listEl = $('#dex-list'), qEl = $('#dex-q'), gameEl = $('#dex-game'), typeEl = $('#dex-type'), countEl = $('#dex-count');
    var state = { q: '', game: 'all', type: 'all', cur: '' };
    var games = [], types = [];
    ENTRIES.forEach(function (e) {
      if (games.indexOf(e.game) < 0) games.push(e.game);
      if (types.indexOf(e.point_type) < 0) types.push(e.point_type);
    });
    games.sort(); types.sort();
    fillSelect(gameEl, games, '全部游戏');
    fillSelect(typeEl, types, '全部小点类型');

    var max = { n_sources: 0, cites: 0, teardown_chars: 0, gameplay_chars: 0 };
    ENTRIES.forEach(function (e) {
      Object.keys(max).forEach(function (k) { if (e.stats[k] > max[k]) max[k] = e.stats[k]; });
    });

    function visible() {
      var q = state.q.trim().toLowerCase();
      return ENTRIES.filter(function (e) {
        if (state.game !== 'all' && e.game !== state.game) return false;
        if (state.type !== 'all' && e.point_type !== state.type) return false;
        if (!q) return true;
        return (e.game + ' ' + e.point_type + ' ' + e.title + ' ' + e.subtitle + ' ' + e.point_name + ' ' + e.date).toLowerCase().indexOf(q) >= 0;
      });
    }
    function renderList() {
      var vis = visible();
      listEl.innerHTML = '';
      if (countEl) countEl.textContent = vis.length + ' / ' + ENTRIES.length + ' 期';
      if (!vis.length) {
        var em = document.createElement('p');
        em.className = 'empty';
        em.textContent = '没有匹配的期，换个关键词试试。';
        listEl.appendChild(em);
        return;
      }
      vis.forEach(function (e) {
        var b = document.createElement('button');
        b.type = 'button';
        b.className = 'dex-item';
        b.setAttribute('role', 'option');
        b.setAttribute('aria-selected', e.date === state.cur ? 'true' : 'false');
        b.dataset.date = e.date;
        b.innerHTML = '<span class="no">#' + esc(e.no) + '</span>' +
          '<span class="gm">' + esc(e.game) + '</span>' +
          '<span class="tt">' + esc(e.title) + '</span>' +
          '<span class="ty">' + esc(e.point_type) + '</span>';
        b.addEventListener('click', function () { select(e.date); });
        listEl.appendChild(b);
      });
    }
    function addChip(parent, text, cls) {
      var s = document.createElement('span');
      s.className = 'chip' + (cls ? ' ' + cls : '');
      s.textContent = text;
      parent.appendChild(s);
    }
    function fillSelect(el, arr, allLabel) {
      if (!el) return;
      var o = document.createElement('option');
      o.value = 'all'; o.textContent = allLabel; el.appendChild(o);
      arr.forEach(function (x) {
        var op = document.createElement('option');
        op.value = x; op.textContent = x; el.appendChild(op);
      });
    }
    function select(date, keepHash) {
      var e = byDate[date];
      if (!e) return;
      state.cur = date;
      $all('.dex-item', listEl).forEach(function (b) {
        b.setAttribute('aria-selected', b.dataset.date === date ? 'true' : 'false');
      });
      $('#dx-kicker').textContent = '#' + e.no + ' · ' + e.date + ' · ' + e.game;
      $('#dx-title').textContent = e.title;
      $('#dx-sub').textContent = e.subtitle || '';
      $('#dx-open').href = 'entries/' + e.date + '.html';
      var chips = $('#dx-chips');
      chips.innerHTML = '';
      addChip(chips, '《' + e.game + '》', '');
      addChip(chips, e.point_type, 'pink');
      addChip(chips, e.stats.n_sources + ' 个来源', 'cyan');
      if (e.flags.table) addChip(chips, '含表格', 'line');
      if (e.flags.infer) addChip(chips, '含推演', 'line');
      if (e.flags.design) addChip(chips, '含设计值', 'line');
      var bars = $('#dx-bars');
      bars.innerHTML = '';
      [['引用来源', 'n_sources'], ['引用角标', 'cites'], ['拆解字数', 'teardown_chars'], ['玩法字数', 'gameplay_chars']].forEach(function (p) {
        var v = e.stats[p[1]] || 0;
        var w = max[p[1]] ? Math.max(3, Math.round(v / max[p[1]] * 100)) : 0;
        var row = document.createElement('div');
        row.className = 'bar-row';
        row.innerHTML = '<span class="k">' + p[0] + '</span>' +
          '<span class="bar-track"><span class="bar-fill" style="width:' + w + '%"></span></span>' +
          '<span class="v">' + v.toLocaleString() + '</span>';
        bars.appendChild(row);
      });
      $('#tab-teardown').innerHTML = '<div class="prose">' + e.teardown_html + '</div>';
      var gp = e.gameplay;
      $('#tab-gameplay').innerHTML = '<p class="gp-oneliner">' + esc(gp.one_liner) + '</p>' +
        '<h4 class="sub-h">核心循环</h4><div class="prose">' + gp.core_loop_html + '</div>' +
        '<h4 class="sub-h">完整规则</h4><div class="prose">' + gp.rules_html + '</div>' +
        '<h4 class="sub-h">数值框架</h4><div class="prose">' + gp.numbers_html + '</div>' +
        '<h4 class="sub-h">怎么验证可复现</h4><div class="prose">' + gp.validation_html + '</div>';
      var src = '<ol class="sources">';
      e.sources.forEach(function (s) {
        src += '<li><a href="' + esc(s.url) + '" target="_blank" rel="noopener">' + esc(s.title || s.url) + '</a>' +
          '<span class="src-host">' + esc(s.host || '') + '</span></li>';
      });
      src += '</ol>';
      $('#tab-sources').innerHTML = src;
      if (!keepHash) history.replaceState(null, '', '#' + e.date);
    }
    $all('.tab', dex).forEach(function (t) {
      t.addEventListener('click', function () {
        $all('.tab', dex).forEach(function (x) { x.setAttribute('aria-selected', x === t ? 'true' : 'false'); });
        $all('.tab-panel', dex).forEach(function (p) { p.hidden = p.id !== t.getAttribute('aria-controls'); });
      });
    });
    if (qEl) qEl.addEventListener('input', function () { state.q = qEl.value; renderList(); });
    if (gameEl) gameEl.addEventListener('change', function () { state.game = gameEl.value; renderList(); });
    if (typeEl) typeEl.addEventListener('change', function () { state.type = typeEl.value; renderList(); });
    listEl.addEventListener('keydown', function (ev) {
      if (ev.key !== 'ArrowDown' && ev.key !== 'ArrowUp') return;
      ev.preventDefault();
      var vis = visible();
      if (!vis.length) return;
      var i = vis.findIndex(function (e) { return e.date === state.cur; });
      i = ev.key === 'ArrowDown' ? Math.min(vis.length - 1, i + 1) : Math.max(0, i - 1);
      select(vis[i].date);
      var b = listEl.querySelector('.dex-item[data-date="' + vis[i].date + '"]');
      if (b) b.focus();
    });
    var h = (location.hash || '').replace('#', '');
    state.cur = byDate[h] ? h : (ENTRIES[0] && ENTRIES[0].date);
    renderList();
    if (state.cur) select(state.cur, true);
  }

  /* ---------------- 玩法卡牌库 ---------------- */
  function initCards() {
    var grid = $('#cards-grid'), qEl = $('#cards-q'), countEl = $('#cards-count'), savedEl = $('#cards-saved');
    var KEY = 'numeric-daily-favs';
    var favs = [];
    try { favs = JSON.parse(localStorage.getItem(KEY) || '[]'); } catch (err) { favs = []; }
    function saveFavs() { try { localStorage.setItem(KEY, JSON.stringify(favs)); } catch (err) {} }
    function stripTags(h) {
      var d = document.createElement('div');
      d.innerHTML = h;
      return (d.textContent || '').replace(/\s+/g, ' ').trim();
    }
    function render() {
      var q = ((qEl && qEl.value) || '').trim().toLowerCase();
      var items = ENTRIES.filter(function (e) {
        return !q || (e.game + ' ' + e.gameplay.name + ' ' + e.gameplay.one_liner).toLowerCase().indexOf(q) >= 0;
      });
      if (countEl) countEl.textContent = items.length + ' / ' + ENTRIES.length + ' 张';
      if (savedEl) savedEl.textContent = '已收藏 ' + favs.length + ' / ' + ENTRIES.length;
      grid.innerHTML = '';
      if (!items.length) {
        grid.innerHTML = '<p class="empty">没有匹配的玩法卡。</p>';
        return;
      }
      items.forEach(function (e) {
        var gp = e.gameplay;
        var fav = favs.indexOf(e.date) >= 0;
        var card = document.createElement('article');
        card.className = 'gcard';
        card.tabIndex = 0;
        card.dataset.date = e.date;
        card.innerHTML = '<div class="top"><span class="no">#' + esc(e.no) + ' · 《' + esc(e.game) + '》</span>' +
          '<button type="button" class="fav" aria-pressed="' + (fav ? 'true' : 'false') + '">' + (fav ? '★ 已收藏' : '☆ 收藏') + '</button></div>' +
          '<h3>' + esc(gp.name) + '</h3><p class="one">' + esc(gp.one_liner) + '</p>' +
          '<p class="loop">' + esc(stripTags(gp.core_loop_html)).slice(0, 120) + '…</p>' +
          '<div class="meta"><span class="tags"><span class="tag alt">' + esc(e.point_type) + '</span></span>' +
          '<span class="open">看卡面 →</span></div>';
        card.addEventListener('click', function (ev) {
          if (ev.target.closest('.fav')) return;
          openModal(e);
        });
        card.addEventListener('keydown', function (ev) {
          if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); openModal(e); }
        });
        card.querySelector('.fav').addEventListener('click', function (ev) {
          ev.stopPropagation();
          var i = favs.indexOf(e.date);
          if (i >= 0) favs.splice(i, 1); else favs.push(e.date);
          saveFavs();
          render();
        });
        grid.appendChild(card);
      });
    }
    var modal = $('#gmodal'), box = $('#gmodal-box');
    function openModal(e) {
      var gp = e.gameplay;
      box.innerHTML = '<button type="button" class="modal-close" aria-label="关闭">×</button>' +
        '<p class="kicker">#' + esc(e.no) + ' · ' + esc(e.date) + ' · 《' + esc(e.game) + '》 · ' + esc(e.point_type) + '</p>' +
        '<h2>' + esc(gp.name) + '</h2><p class="one">' + esc(gp.one_liner) + '</p>' +
        '<h3>核心循环</h3><div class="prose">' + gp.core_loop_html + '</div>' +
        '<h3>完整规则</h3><div class="prose">' + gp.rules_html + '</div>' +
        '<h3>数值框架</h3><div class="prose">' + gp.numbers_html + '</div>' +
        '<h3>怎么验证可复现</h3><div class="prose">' + gp.validation_html + '</div>' +
        '<a class="goto" href="entries/' + e.date + '.html">读这一期全文 →</a>';
      modal.classList.add('is-open');
      var closeBtn = box.querySelector('.modal-close');
      closeBtn.addEventListener('click', closeModal);
      closeBtn.focus();
    }
    function closeModal() { modal.classList.remove('is-open'); }
    modal.addEventListener('click', function (ev) { if (ev.target === modal) closeModal(); });
    document.addEventListener('keydown', function (ev) { if (ev.key === 'Escape') closeModal(); });
    if (qEl) qEl.addEventListener('input', render);
    render();
  }
})();
