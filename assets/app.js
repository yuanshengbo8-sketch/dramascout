/* 剧探 DramaScout —— 纯静态页面，没有构建步骤。
   数据：data/dramas.json（人工维护）。追剧清单：存在访问者自己浏览器的 localStorage 里。
   所有来自数据文件的文字都经过 esc() 再放进页面，链接只认 http/https。 */
(() => {
  'use strict';

  const SITE = '剧探';
  const SITE_FULL = '剧探 DramaScout';
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const safeUrl = u => (/^https?:\/\//i.test(u || '') ? u : '');

  /* ------------------------------------------------------------ 图标（Lucide 线条风格） */
  const ICONS = {
    compass: '<circle cx="12" cy="12" r="10"/><polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76"/>',
    clock: '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
    bookmark: '<path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z"/>',
    plus: '<path d="M5 12h14"/><path d="M12 5v14"/>',
    minus: '<path d="M5 12h14"/>',
    send: '<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/>',
    info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
    bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>',
    rss: '<path d="M4 11a9 9 0 0 1 9 9"/><path d="M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1"/>',
    out: '<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
    search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    back: '<path d="m12 19-7-7 7-7"/><path d="M19 12H5"/>',
    download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/>',
    upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" x2="12" y1="3" y2="15"/>',
    flame: '<path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/>',
    film: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M7 3v18"/><path d="M3 7.5h4"/><path d="M3 12h18"/><path d="M3 16.5h4"/><path d="M17 3v18"/><path d="M17 7.5h4"/><path d="M17 16.5h4"/>',
  };
  const ic = name => `<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ''}</svg>`;

  /* ------------------------------------------------------------ 本地存储 */
  const LS = { follows: 'scjc.follows', settings: 'scjc.settings' };
  const load = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } };
  const save = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* 无痕模式等情况存不了，忽略 */ } };
  let follows = load(LS.follows, {});     // id -> { at, ack, watched, notified }
  let settings = load(LS.settings, { notify: false });
  if (!follows || typeof follows !== 'object' || Array.isArray(follows)) follows = {};

  /* ------------------------------------------------------------ 数据 */
  let DB = { updated: '', genres: [], dramas: [] };
  let dramas = [];
  let byId = {};
  let rawText = '';
  let lastFetch = 0;
  const state = { q: '', genre: '', tag: '', status: '', sort: 'updated', onlyMine: false, hot: 'plays' };

  const hash = s => { let h = 0; for (const c of s) h = (h * 31 + c.codePointAt(0)) >>> 0; return h; };
  const GENRE_COLOR = { 美高: 'indigo', 欧美: 'indigo', 日韩风: 'purple', 校园: 'teal', 爱情: 'pink', 悬疑: 'brown', 科幻: 'cyan', 奇幻: 'grass', 古风: 'amber', 志怪: 'brown', 喜剧: 'amber', 现实: 'cyan', 运动: 'tomato', 体育: 'tomato', 动画: 'grass' };
  const COLORS = ['tomato', 'pink', 'purple', 'indigo', 'cyan', 'teal', 'grass', 'amber', 'brown'];
  const genreColor = g => GENRE_COLOR[g] || COLORS[hash(g) % COLORS.length];
  const STATUS_CLASS = { 连载中: 'st-on', 已完结: 'st-end', 久未更新: 'st-stop', 停更: 'st-stop' };
  const STATUS_TIP = { 连载中: '最近 60 天内有新一集', 已完结: '作者自己说这部剧或这一季完结了', 久未更新: '超过 60 天没有新一集，作者也没说完结' };

  function ingest(db) {
    DB = db;
    dramas = (db.dramas || []).map(d => {
      const log = (d.log || []).slice().sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : (b.ep || 0) - (a.ep || 0)));
      const episodes = (d.episodes || []).filter(e => e && Number(e.ep) > 0).slice().sort((a, b) => b.ep - a.ep);
      const eps = Math.max(log.reduce((m, e) => Math.max(m, Number(e.ep) || 0), 0), episodes[0]?.ep || 0) || null;
      const updatedAt = [log[0]?.date || '', ...episodes.map(e => e.date || '')].sort().pop() || '';
      const creators = d.creators || [];
      const num = v => (Number.isFinite(Number(v)) && Number(v) > 0 ? Number(v) : 0);
      const h = d.heat && typeof d.heat === 'object' ? d.heat : {};
      const topLikes = Math.max(num(h.topLikes), ...episodes.map(e => num(e.likes)), 0);
      const plays = num(h.plays), followers = num(h.followers);
      const sumIn = days => episodes.reduce((s, e) => s + (daysAgo(e.date) <= days ? num(e.likes) : 0), 0);
      const firstLikes = num(episodes[episodes.length - 1]?.likes) || topLikes;
      const tier = ['爆款', '热门', '新剧观察'].includes(d.tier) ? d.tier
        : plays >= 1e8 || topLikes >= 1e6 ? '爆款'
        : topLikes >= 1e5 || plays >= 1e7 ? '热门'
        : daysAgo(d.premiere) <= 30 && firstLikes >= 3e4 ? '新剧观察' : '';
      return {
        ...d,
        genres: d.genres || [], creators, platforms: d.platforms || [], sources: d.sources || [], account: d.account || {},
        highlights: (d.highlights || []).filter(x => typeof x === 'string' && x),
        reasons: (d.reasons || []).filter(x => typeof x === 'string' && x),
        extras: (d.extras || []).filter(x => x && x.title && safeUrl(x.url)),
        log, episodes, eps, updatedAt,
        heat: { topLikes, plays, followers, asOf: typeof h.asOf === 'string' ? h.asOf : '' },
        week: sumIn(7), month: sumIn(30), tier,
        oneLine: typeof d.oneLine === 'string' ? d.oneLine.trim() : '',
        cover: /^assets\/covers\/[\w.-]+\.(jpe?g|png|webp)$/i.test(d.cover || '') ? d.cover : '',
        url: safeUrl(d.url),
        stamp: `${eps || 0}|${updatedAt}`,
        hue: hash(d.id) % 360,
        by: creators.join(' · ') || d.account?.name || '作者待补充',
      };
    });
    byId = Object.fromEntries(dramas.map(d => [d.id, d]));
  }

  async function fetchData() {
    const r = await fetch('data/dramas.json', { cache: 'no-store' });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const text = await r.text();
    lastFetch = Date.now();
    if (text === rawText) return false;
    ingest(JSON.parse(text));
    rawText = text;
    return true;
  }

  /* ------------------------------------------------------------ 小工具 */
  const now = () => new Date();
  const today = () => { const d = now(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
  function fmtDate(s) {
    if (!s) return '';
    const [y, m, d] = s.split('-');
    if (!d) return `${y} 年 ${Number(m)} 月`;
    return String(now().getFullYear()) === y ? `${m}-${d}` : `${y}-${m}-${d}`;
  }
  const daysAgo = s => (s && s.length >= 10 ? Math.floor((now() - new Date(s + 'T00:00:00')) / 864e5) : Infinity);
  const fmtNum = n => (n >= 1e8 ? `${+(n / 1e8).toFixed(1)} 亿` : n >= 1e4 ? `${+(n / 1e4).toFixed(1)} 万` : String(Math.round(n)));
  const heatText = d => [
    d.heat.topLikes && `单集最高 ${fmtNum(d.heat.topLikes)} 赞`,
    d.heat.plays && `合集播放 ${fmtNum(d.heat.plays)}`,
    d.heat.followers && `作者 ${fmtNum(d.heat.followers)} 粉丝`,
  ].filter(Boolean).join('，') + (d.heat.asOf ? `（${fmtDate(d.heat.asOf)} 查看）` : '');
  const isNewShow = d => daysAgo(d.premiere) <= 45;
  const isLong = t => [...t].reduce((n, c) => n + (c.charCodeAt(0) > 255 ? 2 : 1), 0) > 18;
  const glyph = t => [...t.replace(/^the\s+/i, '')][0] || '剧';
  const hasNews = d => !!follows[d.id] && follows[d.id].ack !== d.stamp;
  const newsList = () => dramas.filter(hasNews);
  const epText = d => (d.eps ? `更新到第 ${d.eps} 集` : '集数待补充');
  const logText = e => [e.ep ? `确认更新到第 ${e.ep} 集` : '', e.note || ''].filter(Boolean).join(' · ') || '有新动态';
  const douyinSearch = (kw, user) => `https://www.douyin.com/search/${encodeURIComponent(kw)}${user ? '?type=user' : ''}`;

  function detectRepo() {
    const meta = $('meta[name=repo]')?.content.trim();
    if (meta) return meta;
    const m = location.hostname.match(/^([\w-]+)\.github\.io$/i);
    if (!m) return '';
    const seg = location.pathname.split('/').filter(Boolean)[0];
    return seg && !/\.html?$/i.test(seg) ? `${m[1]}/${seg}` : `${m[1]}/${m[1]}.github.io`;
  }
  const REPO = detectRepo();
  const repoUrl = REPO ? `https://github.com/${REPO}` : '';
  const issueUrl = (tpl, title) => (REPO ? `${repoUrl}/issues/new?template=${tpl}${title ? '&title=' + encodeURIComponent(title) : ''}` : '');

  let toastTimer;
  function toast(msg) {
    $('.toast')?.remove();
    const el = document.createElement('div');
    el.className = 'toast'; el.setAttribute('role', 'status'); el.textContent = msg;
    document.body.appendChild(el);
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.remove(), 2800);
  }

  /* ------------------------------------------------------------ 组件 */
  const tag = (g, link) => (link
    ? `<a class="tag c-${genreColor(g)}" href="#/?g=${encodeURIComponent(g)}">${esc(g)}</a>`
    : `<span class="tag c-${genreColor(g)}">${esc(g)}</span>`);
  const hl = (t, link) => (link
    ? `<a class="tag hl" href="#/?t=${encodeURIComponent(t)}">${esc(t)}</a>`
    : `<span class="tag hl">${esc(t)}</span>`);
  const TIER_CLASS = { 爆款: 'tier-top', 热门: 'tier-hot', 新剧观察: 'tier-new' };
  const tierTag = d => (d.tier ? `<span class="tag ${TIER_CLASS[d.tier]}" title="按抖音公开的点赞和播放量分档">${esc(d.tier)}</span>` : '');
  const statusTag = d => `<span class="tag ${STATUS_CLASS[d.status] || ''}" title="${STATUS_TIP[d.status] || ''}">${esc(d.status === '未知' ? '状态待确认' : d.status || '状态待确认')}</span>`;

  function followBtn(d, big) {
    const on = !!follows[d.id];
    const cls = big ? (on ? 'btn on' : 'btn primary') : (on ? 'btn sm on' : 'btn sm');
    return `<button class="${cls}" data-follow="${esc(d.id)}" data-big="${big ? 1 : ''}" aria-pressed="${on}">${on ? ic('check') + '在追' : ic('plus') + '追剧'}</button>`;
  }

  // 右上角的小火苗：按合集播放量显示热度，过亿最红；没有合集的剧，改用单集最高点赞
  function heatBadge(d) {
    const n = d.heat.plays, when = d.heat.asOf ? `（${esc(d.heat.asOf)} 查看）` : '';
    if (n) {
      const lv = n >= 1e8 ? 'h3' : n >= 1e7 ? 'h2' : 'h1';
      return `<span class="p-heat ${lv}" title="抖音合集播放 ${fmtNum(n)}${when}">${ic('flame')}${fmtNum(n).replace(' ', '')}</span>`;
    }
    const t = d.heat.topLikes;
    if (!t) return '';
    const lv = t >= 1e6 ? 'h3' : t >= 1e5 ? 'h2' : 'h1';
    return `<span class="p-heat ${lv}" title="这部剧没有合集，显示的是单集最高点赞 ${fmtNum(t)}${when}">${ic('flame')}${fmtNum(t).replace(' ', '')}赞</span>`;
  }

  function poster(d, asLink) {
    const inner = `
      ${d.cover ? `<img class="p-img" src="${esc(d.cover)}" alt="" loading="lazy" onerror="this.parentNode.classList.remove('has-cover');this.remove()">` : ''}
      <span class="p-top">
        <span class="p-badge">${esc(d.genres[0] || '待分类')}</span>
        ${hasNews(d) ? '<span class="p-badge new">有更新</span>' : ''}
        ${heatBadge(d)}
      </span>
      <span class="p-glyph" aria-hidden="true">${esc(glyph(d.title))}</span>
      <span class="p-title${isLong(d.title) ? ' long' : ''}">${esc(d.title)}</span>
      ${d.aka ? `<span class="p-aka">${esc(d.aka)}</span>` : ''}`;
    return asLink
      ? `<a class="poster${d.cover ? ' has-cover' : ''}" href="#/d/${esc(d.id)}" style="--h:${d.hue}" aria-label="${esc(d.title)}，查看详情">${inner}</a>`
      : `<div class="poster${d.cover ? ' has-cover' : ''}" style="--h:${d.hue}" role="img" aria-label="${esc(d.title)} 封面">${inner}</div>`;
  }

  const card = (d, i) => `
    <article class="vcard" style="--i:${Math.min(i, 12)}">
      ${poster(d, true)}
      <div class="vbody">
        <h3 class="vby" title="${esc(d.by)}">${esc(d.by)}</h3>
        ${d.oneLine ? `<p class="vline">${esc(d.oneLine)}</p>` : ''}
        ${d.highlights.length ? `<div class="tags vtags">${d.highlights.slice(0, 2).map(t => hl(t)).join('')}</div>` : ''}
        <div class="vep">${esc(epText(d))}${d.updatedAt ? `<span>${esc(fmtDate(d.updatedAt))} 确认</span>` : ''}</div>
        <div class="vfoot">${followBtn(d)}<span class="spacer"></span>${statusTag(d)}</div>
      </div>
    </article>`;

  const mini = d => (d.cover
    ? `<a class="mini has-cover" href="#/d/${esc(d.id)}" style="--h:${d.hue};background-image:url('${esc(d.cover)}')" aria-hidden="true" tabindex="-1"></a>`
    : `<a class="mini" href="#/d/${esc(d.id)}" style="--h:${d.hue}" aria-hidden="true" tabindex="-1">${esc(glyph(d.title))}</a>`);
  const watchUrl = d => d.url || douyinSearch(d.aka && !/[一-龥]/.test(d.title) ? d.aka : d.title);
  const latestEpUrl = d => (hasNews(d) ? safeUrl(d.episodes[0]?.url) : '');

  function newsBanner() {
    const list = newsList();
    if (!list.length) return '';
    const names = list.slice(0, 3).map(d => `《${esc(d.title)}》`).join('');
    return `<div class="banner info fade-in">${ic('bell')}<span>你追的 <b>${names}</b>${list.length > 3 ? ` 等 ${list.length} 部` : ''}有更新。</span>
      <span class="spacer"></span><a class="btn sm" href="#/mine">去看看</a></div>`;
  }

  /* ------------------------------------------------------------ 导航 */
  const NAV = [['/', '发现', 'compass'], ['/hot', '热度榜', 'flame'], ['/updates', '最近更新', 'clock'], ['/mine', '我的追剧', 'bookmark'], null, ['/submit', '提交新剧', 'send'], ['/about', '关于', 'info']];
  function paintNav(path) {
    if (path !== undefined) paintNav.cur = path;
    const cur = paintNav.cur || '/';
    const n = newsList().length;
    $('#nav').innerHTML = NAV.map(x => {
      if (!x) return '<span class="gap"></span>';
      const [p, label, icon] = x;
      const on = p === '/' ? (cur === '/' || cur.startsWith('/d/')) : cur === p;
      return `<a href="#${p}" class="${on ? 'on' : ''}"${on ? ' aria-current="page"' : ''}>${ic(icon)}${label}${p === '/mine' && n ? `<span class="pill" aria-label="${n} 部有更新">${n}</span>` : ''}</a>`;
    }).join('');
    $('#foot').textContent = dramas.length ? `收录 ${dramas.length} 部\n资料更新于 ${DB.updated || '—'}\n只留数据最好的 150 部` : '';
  }

  /* ------------------------------------------------------------ 发现页 */
  function filtered() {
    const q = state.q.trim().toLowerCase();
    const list = dramas.filter(d =>
      (!state.genre || d.genres.includes(state.genre)) &&
      (!state.tag || d.highlights.includes(state.tag)) &&
      (!state.status || d.status === state.status) &&
      (!q || [d.title, d.aka, d.by, d.account.name, d.account.id, d.summary, ...d.genres, ...d.highlights].join(' ').toLowerCase().includes(q)));
    const cmp = {
      updated: (a, b) => (b.updatedAt > a.updatedAt ? 1 : b.updatedAt < a.updatedAt ? -1 : (b.eps || 0) - (a.eps || 0)),
      eps: (a, b) => (b.eps || 0) - (a.eps || 0),
      hot: (a, b) => b.heat.topLikes - a.heat.topLikes || b.heat.plays - a.heat.plays,
      premiere: (a, b) => (b.premiere || '') > (a.premiere || '') ? 1 : (b.premiere || '') < (a.premiere || '') ? -1 : 0,
      name: (a, b) => a.title.localeCompare(b.title, 'zh-Hans-CN'),
    }[state.sort];
    return list.sort(cmp);
  }

  function paintHome() {
    const counts = {};
    dramas.forEach(d => d.genres.forEach(g => { counts[g] = (counts[g] || 0) + 1; }));
    const genres = [...(DB.genres || []), ...Object.keys(counts).filter(g => !(DB.genres || []).includes(g))].filter(g => counts[g]);
    $('#chips').innerHTML =
      `<button class="chip${state.genre ? '' : ' on'}" data-genre="" aria-pressed="${!state.genre}">全部题材</button>` +
      genres.map(g => `<button class="chip${state.genre === g ? ' on' : ''}" data-genre="${esc(g)}" aria-pressed="${state.genre === g}">${esc(g)}<i>${counts[g]}</i></button>`).join('');
    const tc = {};
    dramas.forEach(d => d.highlights.forEach(t => { tc[t] = (tc[t] || 0) + 1; }));
    const tags = Object.keys(tc).sort((a, b) => tc[b] - tc[a] || a.localeCompare(b, 'zh-Hans-CN')).slice(0, 14);
    if (state.tag && !tags.includes(state.tag)) tags.unshift(state.tag);
    $('#tagchips').hidden = !tags.length;
    $('#tagchips').innerHTML = '<span class="chips-label">看点</span>' +
      tags.map(t => `<button class="chip hl${state.tag === t ? ' on' : ''}" data-tag="${esc(t)}" aria-pressed="${state.tag === t}">${esc(t)}</button>`).join('');
    $$('#status button').forEach(b => { const on = b.dataset.status === state.status; b.classList.toggle('on', on); b.setAttribute('aria-pressed', on); });

    const list = filtered();
    const filtering = state.q.trim() || state.genre || state.tag || state.status;
    $('#count').textContent = filtering ? `找到 ${list.length} 部` : `全部剧集`;
    $('#grid').innerHTML = list.map(card).join('');
    $('#none').hidden = list.length > 0;
    $('#grid').hidden = list.length === 0;
  }

  function viewHome(q) {
    if (q.has('g')) { state.genre = q.get('g'); state.tag = ''; }
    if (q.has('t')) { state.tag = q.get('t'); state.genre = ''; }
    const active = dramas.filter(d => d.status === '连载中').length;
    const recent = dramas.filter(d => daysAgo(d.updatedAt) <= 30).length;
    const mine = dramas.filter(d => follows[d.id]).length;
    const hot = hotList('month').slice(0, 5);
    const fresh = dramas.filter(d => d.premiere).sort((a, b) => (b.premiere > a.premiere ? 1 : b.premiere < a.premiere ? -1 : 0)).slice(0, 5);
    $('#main').innerHTML = `
      <div class="head">
        <h1>抖音最火 AI 短剧，帮你先看一遍</h1>
        <p class="muted">剧探追踪抖音上创作者自己做的 AI 原创短剧：按题材分类，写清简介、集数和更新进度，附一句话点评。不用在信息流里乱刷，点开就知道值得看什么。每部剧都直接跳到原作者的抖音观看。</p>
      </div>
      ${newsBanner()}
      <div class="tiles">
        <div class="tile"><b>${dramas.length}</b><span>部已收录</span></div>
        <div class="tile"><b>${active}</b><span>部连载中</span></div>
        <div class="tile"><b>${recent}</b><span>部近 30 天有动态</span></div>
        <div class="tile"><b>${mine}</b><span>部我在追</span></div>
      </div>
      ${hot.length ? `<div class="sec-head"><h2>本月最火</h2><span class="muted small">按近 30 天新发的集的点赞排，前 5 名</span><span class="spacer"></span><a class="small" href="#/hot?b=month">看完整榜单</a></div>
        <div class="card"><div class="list">${hot.map((x, i) => rankRow(x, i, 'month')).join('')}</div></div>` : ''}
      ${fresh.length ? `<div class="sec-head"><h2>新剧速递</h2><span class="muted small">最新开播的 5 部，新的在前</span></div>
        <div class="grid five">${fresh.map(card).join('')}</div>` : ''}
      <div class="sec-head"><h2>找剧</h2></div>
      <div class="toolbar">
        <label class="search-wrap">${ic('search')}<input class="search" id="q" type="search" placeholder="搜剧名、作者、题材" aria-label="搜索剧集" value="${esc(state.q)}"></label>
        <div class="seg" id="status" role="group" aria-label="按状态筛选">
          <button data-status="">全部</button><button data-status="连载中">连载中</button><button data-status="已完结">已完结</button><button data-status="久未更新">久未更新</button>
        </div>
        <select class="select" id="sort" aria-label="排序方式">
          <option value="updated">最近有动态</option><option value="hot">热度最高</option><option value="premiere">最新开播</option><option value="eps">集数最多</option><option value="name">按剧名</option>
        </select>
      </div>
      <div class="chips" id="chips" role="group" aria-label="按题材筛选"></div>
      <div class="chips" id="tagchips" role="group" aria-label="按看点筛选" hidden></div>
      <div class="sec-head"><h2 id="count"></h2></div>
      <div class="grid" id="grid"></div>
      <div class="card empty-state" id="none" hidden>
        <div class="es-art">${ic('search')}</div>
        <h2>没找到符合条件的剧</h2>
        <p>换个关键词试试，或者把你知道的这部剧推荐给我们。</p>
        <div class="row"><button class="btn" id="clear">清空筛选</button><a class="btn ghost" href="#/submit">推荐新剧</a></div>
      </div>`;
    $('#sort').value = state.sort;
    paintHome();
  }

  /* ------------------------------------------------------------ 详情页 */
  function viewDetail(id) {
    const d = byId[id];
    if (!d) {
      $('#main').innerHTML = `<a class="back" href="#/">${ic('back')}返回发现</a>
        <div class="card empty-state"><div class="es-art">${ic('film')}</div><h2>没找到这部剧</h2><p>可能是链接写错了，或者这部剧已经从清单里移除。</p><a class="btn primary" href="#/">回到发现</a></div>`;
      return SITE;
    }
    const f = follows[d.id];
    const wasNew = hasNews(d);
    if (f && wasNew) { f.ack = d.stamp; save(LS.follows, follows); }

    const acct = d.account.name ? `${esc(d.account.name)}${d.account.id ? `<span class="muted">（抖音号 ${esc(d.account.id)}）</span>` : ''}` : '<span class="muted">待补充</span>';
    const facts = [
      ['作者', d.creators.length ? esc(d.creators.join('、')) : '<span class="muted">待补充</span>'],
      ['抖音账号', acct],
      ['更新进度', `${esc(epText(d))}${d.updatedAt ? `<span class="muted">（${esc(fmtDate(d.updatedAt))} 确认）</span>` : ''}`],
      d.premiere && ['首播', esc(fmtDate(d.premiere))],
      d.schedule && ['更新节奏', esc(d.schedule)],
      (heatText(d) || d.stats) && ['热度', esc(heatText(d) || d.stats)],
      d.platforms.length && ['其他平台', esc(d.platforms.join('、'))],
    ].filter(Boolean);
    const acctUrl = safeUrl(d.account.url) || (d.account.name ? douyinSearch(d.account.id || d.account.name, true) : '');
    const report = issueUrl('report-update.yml', `[更新] ${d.title}`);

    $('#main').innerHTML = `
      <a class="back" href="#/">${ic('back')}返回发现</a>
      <div class="detail">
        ${poster(d, false)}
        <div>
          <div class="d-head">
            <h1>${esc(d.title)}</h1>
            ${d.aka ? `<div class="d-aka">又名：${esc(d.aka)}</div>` : ''}
            <div class="tags">${statusTag(d)}${tierTag(d)}${d.genres.map(g => tag(g, true)).join('') || '<span class="tag">题材待补充</span>'}${d.highlights.map(t => hl(t, true)).join('')}</div>
          </div>
          ${wasNew ? `<div class="banner info" style="margin:16px 0 0">${ic('bell')}<span>你上次看过之后，这部剧有新动态：${esc(logText(d.log[0]))}</span></div>` : ''}
          ${d.oneLine ? `<p class="d-line">${esc(d.oneLine)}</p>` : ''}
          <p class="d-sum">${esc(d.summary || '简介待补充。')}</p>
          <div class="d-actions">
            ${followBtn(d, true)}
            <a class="btn" href="${esc(watchUrl(d))}" target="_blank" rel="noopener noreferrer">${ic('out')}${d.url ? '去抖音看合集' : '在抖音搜这部剧'}</a>
            ${acctUrl ? `<a class="btn" href="${esc(acctUrl)}" target="_blank" rel="noopener noreferrer">${ic('out')}找作者账号</a>` : ''}
          </div>
          ${reasonCard(d)}
          <div id="progress">${progressCard(d)}</div>
          ${episodeCard(d)}
          <div class="card">
            <h2>基本信息</h2>
            <dl class="facts">${facts.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('')}</dl>
          </div>
          <div class="card">
            <h2>更新记录</h2>
            <div class="list">
              ${d.log.map(e => `<div class="list-row"><span class="when">${esc(fmtDate(e.date))}</span><div class="t">${esc(logText(e))}</div>
                ${safeUrl(e.source) ? `<a class="small" href="${esc(e.source)}" target="_blank" rel="noopener noreferrer">来源</a>` : ''}</div>`).join('') || '<p class="muted">还没有记录。</p>'}
            </div>
            <p class="muted small" style="margin:14px 0 0">日期是「确认到这一集」的日子，不一定是当集上线的那天。</p>
          </div>
          <div class="card">
            <h2>资料来源</h2>
            ${d.sources.filter(s => safeUrl(s.url)).length
              ? `<div class="list">${d.sources.filter(s => safeUrl(s.url)).map(s => `<div class="list-row"><div class="t"><a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title || s.url)}</a></div></div>`).join('')}</div>`
              : '<p class="muted" style="margin:0">这部剧的资料来自作者的抖音主页，还没有可以引用的公开报道。</p>'}
            <hr class="divider">
            <div class="row"><span class="muted small">集数不对，或者信息有误？</span><span class="spacer"></span>
              <a class="btn sm ghost" href="${esc(report || '#/submit')}"${report ? ' target="_blank" rel="noopener noreferrer"' : ''}>报更新</a></div>
          </div>
        </div>
      </div>`;
    return d.title;
  }

  function reasonCard(d) {
    const write = issueUrl('recommend.yml', `[推荐理由] ${d.title}`);
    const btn = `<a class="btn sm ghost" href="${esc(write || '#/submit')}"${write ? ' target="_blank" rel="noopener noreferrer"' : ''}>${d.reasons.length ? '补一条' : '来写第一条'}</a>`;
    if (!d.reasons.length) {
      return `<div class="card" style="margin-bottom:16px"><div class="row"><div><h2 style="margin:0 0 2px">为什么值得看</h2>
        <span class="muted small">还没有人写推荐理由。你看过的话，说说它哪里好看。</span></div><span class="spacer"></span>${btn}</div></div>`;
    }
    return `<div class="card" style="margin-bottom:16px">
      <h2>为什么值得看</h2>
      <ul class="why">${d.reasons.map(r => `<li>${esc(r)}</li>`).join('')}</ul>
      <hr class="divider">
      <div class="row"><span class="muted small">${esc(d.reasonsBy || '根据公开报道整理，不代表每个人的口味。')}</span><span class="spacer"></span>${btn}</div>
    </div>`;
  }

  function episodeCard(d) {
    if (!d.episodes.length) return '';
    const LIMIT = 8;
    const extras = d.extras.map(x => `<div class="list-row"><span class="when muted" style="font-weight:400">另外</span>
      <div class="t">${esc(x.title)}</div>
      <a class="btn sm" href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${ic('out')}去看</a></div>`).join('');
    const row = (e, i) => `<div class="list-row"${i >= LIMIT ? ' data-more hidden' : ''}><span class="when">第 ${e.ep} 集</span>
      <div class="t">${esc(e.title || '')}${e.date ? `<span class="muted small"> ${e.title ? '· ' : ''}${esc(fmtDate(e.date))}</span>` : ''}${Number(e.likes) > 0 ? `<span class="muted small"> · ${fmtNum(Number(e.likes))} 赞</span>` : ''}</div>
      ${safeUrl(e.url) ? `<a class="btn sm" href="${esc(e.url)}" target="_blank" rel="noopener noreferrer" aria-label="去抖音看第 ${e.ep} 集">${ic('out')}去看</a>` : ''}</div>`;
    return `<div class="card" style="margin-bottom:16px">
      <h2>分集</h2>
      <div class="list eps">${d.episodes.map(row).join('')}${extras}</div>
      ${d.episodes.length > LIMIT ? `<div style="margin-top:14px"><button class="btn sm" id="moreEps">展开全部 ${d.episodes.length} 集</button></div>` : ''}
      <p class="muted small" style="margin:14px 0 0">链接直接打开作者发在抖音的原视频。</p>
    </div>`;
  }

  function progressCard(d) {
    const f = follows[d.id];
    if (!f || !d.eps) return '';
    const w = Math.min(f.watched || 0, d.eps);
    const left = d.eps - w;
    return `<div class="card" style="margin-bottom:16px"><div class="row">
      <div><b>我的进度</b><div class="muted small">${w === 0 ? '还没开始看' : left > 0 ? `还有 ${left} 集没看` : '已经追平了'}</div></div>
      <span class="spacer"></span>${stepper(d, w)}</div></div>`;
  }
  const stepper = (d, w) => `<div class="stepper" role="group" aria-label="${esc(d.title)} 看到第几集">
      <button data-step="${esc(d.id)}:-1" aria-label="少看一集" ${w <= 0 ? 'disabled' : ''}>${ic('minus')}</button>
      <span>${w ? `看到第 ${w} 集` : '还没看'}</span>
      <button data-step="${esc(d.id)}:1" aria-label="多看一集" ${w >= d.eps ? 'disabled' : ''}>${ic('plus')}</button></div>`;

  /* ------------------------------------------------------------ 热度榜 */
  const HOT = {
    plays: ['播放量', '合集总播放', d => d.heat.plays],
    week: ['本周', '近 7 天新集点赞', d => d.week],
    month: ['本月', '近 30 天新集点赞', d => d.month],
    all: ['单集点赞', '单集最高点赞', d => d.heat.topLikes],
  };
  const hotList = key => dramas.map(d => ({ d, v: HOT[key][2](d) })).filter(x => x.v > 0).sort((a, b) => b.v - a.v);
  const rankRow = ({ d, v }, i, key) => `<div class="list-row"><span class="rank${i < 3 ? ' top' : ''}">${i + 1}</span>${mini(d)}
      <div class="t"><b><a href="#/d/${esc(d.id)}">${esc(d.title)}</a></b>
        <span class="muted small">${esc(d.by)}${d.oneLine ? ` · ${esc(d.oneLine)}` : ''}</span></div>
      <div class="rank-v"><b>${fmtNum(v)}</b><span>${HOT[key][1]}</span></div></div>`;

  function viewHot(q) {
    if (q && HOT[q.get('b')]) state.hot = q.get('b');
    const key = HOT[state.hot] ? state.hot : 'plays';
    const list = hotList(key);
    const asOf = dramas.map(d => d.heat.asOf).filter(Boolean).sort().pop();
    $('#main').innerHTML = `
      <div class="head"><h1>热度榜</h1><p class="muted">按抖音上公开能看到的点赞和播放量排。本周、本月只算这段时间里新发的集。</p></div>
      <div class="toolbar"><div class="seg" role="group" aria-label="榜单">
        ${Object.entries(HOT).map(([k, x]) => `<button data-hot="${k}" class="${k === key ? 'on' : ''}" aria-pressed="${k === key}">${x[0]}</button>`).join('')}</div></div>
      ${list.length ? `<div class="card"><div class="list">${list.map((x, i) => rankRow(x, i, key)).join('')}</div></div>`
        : `<div class="card empty-state"><div class="es-art">${ic('flame')}</div><h2>${key === 'week' ? '这一周还没有新集' : '这个榜暂时没有数据'}</h2><p>换一个榜看看。</p></div>`}
      <p class="muted small" style="margin:14px 4px 0">${asOf ? `数字是 ${esc(fmtDate(asOf))} 在抖音上看到的，之后的变化要等下次更新资料。` : ''}没有点赞数据的剧不进榜。</p>`;
    return '热度榜';
  }

  /* ------------------------------------------------------------ 最近更新 */
  function viewUpdates() {
    let items = dramas.flatMap(d => d.log.map(e => ({ d, e })));
    if (state.onlyMine) items = items.filter(x => follows[x.d.id]);
    items.sort((a, b) => (b.e.date > a.e.date ? 1 : b.e.date < a.e.date ? -1 : 0));
    let html = '', cur = '';
    for (const { d, e } of items) {
      const [y, m] = e.date.split('-');
      const key = `${y} 年 ${Number(m)} 月`;
      if (key !== cur) { html += `${cur ? '</div></div>' : ''}<h2 class="month">${key}</h2><div class="card"><div class="list">`; cur = key; }
      html += `<div class="list-row"><span class="when">${esc(e.date.slice(5) || e.date)}</span>${mini(d)}
        <div class="t"><b><a href="#/d/${esc(d.id)}">${esc(d.title)}</a></b><span class="muted small">${esc(logText(e))}</span></div>
        ${follows[d.id] ? '<span class="tag st-on">在追</span>' : ''}</div>`;
    }
    if (cur) html += '</div></div>';
    const empty = `<div class="card empty-state"><div class="es-art">${ic('clock')}</div><h2>${state.onlyMine ? '你追的剧还没有更新记录' : '还没有更新记录'}</h2>
      <p>${state.onlyMine ? '先去发现页挑几部想追的剧。' : '数据文件里还没有内容。'}</p><a class="btn primary" href="#/">去发现</a></div>`;
    $('#main').innerHTML = `
      <div class="head"><h1>最近更新</h1><p class="muted">每部剧确认更新到第几集的记录，新的在前。想在别处收到，可以用 <a href="feed.xml">RSS 订阅</a>。</p></div>
      <div class="toolbar"><div class="seg" role="group" aria-label="范围">
        <button data-mine="0" class="${state.onlyMine ? '' : 'on'}" aria-pressed="${!state.onlyMine}">全部</button>
        <button data-mine="1" class="${state.onlyMine ? 'on' : ''}" aria-pressed="${state.onlyMine}">只看我追的</button></div></div>
      ${html || empty}`;
    return '最近更新';
  }

  /* ------------------------------------------------------------ 我的追剧 */
  function viewMine() {
    const list = dramas.filter(d => follows[d.id]).sort((a, b) => (hasNews(b) - hasNews(a)) || (b.updatedAt > a.updatedAt ? 1 : -1));
    const notifyOn = settings.notify && 'Notification' in window && Notification.permission === 'granted';
    const rows = list.map(d => {
      const f = follows[d.id];
      const w = Math.min(f.watched || 0, d.eps || 0);
      return `<div class="list-row">${mini(d)}
        <div class="t"><b>${hasNews(d) ? '<span class="dot-new" title="有更新"></span>' : ''}<a href="#/d/${esc(d.id)}">${esc(d.title)}</a></b>
          <span class="muted small">${esc(epText(d))}${d.updatedAt ? ` · ${esc(fmtDate(d.updatedAt))} 确认` : ''}${hasNews(d) ? ' · <b style="display:inline;color:var(--new)">有更新</b>' : ''}</span></div>
        <div class="row acts">${d.eps ? stepper(d, w) : ''}
          <a class="btn sm" href="${esc(latestEpUrl(d) || watchUrl(d))}" target="_blank" rel="noopener noreferrer">${ic('out')}${latestEpUrl(d) ? '看最新一集' : '去抖音'}</a>
          <button class="btn sm ghost" data-unfollow="${esc(d.id)}">不追了</button></div></div>`;
    }).join('');
    const hasAny = list.length > 0;
    $('#main').innerHTML = `
      <div class="head"><h1>我的追剧</h1><p class="muted">清单存在你这台设备的浏览器里，不用注册，也不会上传到任何地方。</p></div>
      ${hasAny ? `
        ${newsList().length ? `<div class="banner info">${ic('bell')}<span>有 <b>${newsList().length}</b> 部剧更新了。</span><span class="spacer"></span><button class="btn sm" id="ackAll">全部标为已知道</button></div>` : ''}
        <div class="card"><div class="list">${rows}</div></div>` : `
        <div class="card empty-state"><div class="es-art">${ic('bookmark')}</div><h2>还没有在追的剧</h2>
          <p>在发现页点「追剧」，这部剧一更新，这里和左边的导航都会提醒你。</p><a class="btn primary" href="#/">去发现</a></div>`}
      <div class="sec-head"><h2>更新提醒</h2></div>
      <div class="card">
        <div class="switch-row">
          <div class="t"><b>系统通知</b><span class="muted small">开着这个网页的时候，你追的剧有更新会弹一条系统通知。关掉网页就收不到了。</span></div>
          <input class="switch" id="notify" type="checkbox" role="switch" aria-label="系统通知" ${notifyOn ? 'checked' : ''}>
        </div>
        <hr class="divider">
        <div class="switch-row">
          <div class="t"><b>RSS 订阅</b><span class="muted small">把订阅地址加进 RSS 阅读器（Feedly、Inoreader、Reeder 都行），任何一部剧更新都会推给你，不用开着网页。</span></div>
          <div class="row"><a class="btn sm" href="feed.xml" target="_blank" rel="noopener">${ic('rss')}打开</a><button class="btn sm" id="copyFeed">复制地址</button></div>
        </div>
        ${repoUrl ? `<hr class="divider"><div class="switch-row">
          <div class="t"><b>GitHub 邮件</b><span class="muted small">在仓库页面点 Watch，资料每次更新 GitHub 都会发邮件给你。</span></div>
          <a class="btn sm" href="${esc(repoUrl)}" target="_blank" rel="noopener noreferrer">${ic('out')}打开仓库</a></div>` : ''}
      </div>
      <div class="sec-head"><h2>换设备</h2></div>
      <div class="card"><div class="switch-row">
        <div class="t"><b>导出和导入清单</b><span class="muted small">换电脑或换浏览器时，先在旧的这边导出一个文件，再到新的那边导入。导入会和现有清单合并。</span></div>
        <div class="row"><button class="btn sm" id="export" ${hasAny ? '' : 'disabled'}>${ic('download')}导出</button><button class="btn sm" id="import">${ic('upload')}导入</button>
          <input type="file" id="importFile" accept="application/json,.json" hidden></div>
      </div></div>`;
    return '我的追剧';
  }

  /* ------------------------------------------------------------ 提交 / 关于 */
  function viewSubmit() {
    const dis = REPO ? '' : ' aria-disabled="true" tabindex="-1" style="opacity:.4;pointer-events:none"';
    $('#main').innerHTML = `
      <div class="head"><h1>提交新剧、报更新</h1><p class="muted">抖音没有公开的数据接口，集数不会自动同步。这里的资料靠追剧的人一起维护：谁先看到更新，谁来说一声。</p></div>
      ${REPO ? '' : `<div class="banner warn">${ic('info')}<span>网站还没有连上 GitHub 仓库，下面的提交按钮暂时点不了。发布到 GitHub 之后会自动可用。</span></div>`}
      <div class="steps">
        <div class="card"><h2>报更新</h2><p>你追的剧出了新一集，这里还停在旧集数？告诉我们剧名和最新集数就行。</p>
          <div><a class="btn primary" href="${esc(issueUrl('report-update.yml'))}" target="_blank" rel="noopener noreferrer"${dis}>${ic('send')}报更新</a></div></div>
        <div class="card"><h2>推荐新剧</h2><p>发现了一部创作者自己做的 AI 短剧？填上剧名、作者的抖音账号和一句话简介。</p>
          <div><a class="btn" href="${esc(issueUrl('new-drama.yml'))}" target="_blank" rel="noopener noreferrer"${dis}>${ic('plus')}推荐新剧</a></div></div>
        <div class="card"><h2>写推荐理由</h2><p>看过哪部觉得好看？写两三句它好看在哪，再打几个看点标签，比如「女主很帅」「反转多」。</p>
          <div><a class="btn" href="${esc(issueUrl('recommend.yml'))}" target="_blank" rel="noopener noreferrer"${dis}>${ic('plus')}写推荐理由</a></div></div>
        <div class="card"><h2>直接改数据</h2><p>会用 GitHub 的话，可以直接改 <code>data/dramas.json</code> 然后提一个 Pull Request，格式写在 README 里。</p>
          <div><a class="btn" href="${esc(repoUrl)}" target="_blank" rel="noopener noreferrer"${dis}>${ic('out')}打开仓库</a></div></div>
      </div>
      <div class="sec-head"><h2>什么样的剧会收录</h2></div>
      <div class="card prose"><ul>
        <li>主要用 AI 生成画面的连续剧情作品，至少已经发了 2 集。</li>
        <li>够火：单集最高点赞 10 万以上，或合集播放 1000 万以上；刚开播 30 天内的新剧，第一集点赞 3 万以上可以先进「新剧观察」。</li>
        <li>片库只留 150 部，新剧的数据要比最后一名好，才会把它顶掉。</li>
        <li>由个人创作者或小团队制作，发在创作者自己的抖音账号里。</li>
        <li>不收红果等平台批量上架的漫剧，那类剧有专门的榜单可以看。</li>
        <li>不收搬运号、盗版合集和「全集免费看」之类的站外链接。</li>
      </ul></div>`;
    return '提交新剧';
  }

  function viewAbout() {
    $('#main').innerHTML = `
      <div class="head"><h1>关于剧探</h1><p class="muted">不用刷，好剧我们帮你挑。</p></div>
      <div class="card prose">
        <h2>这是什么</h2>
        <p>抖音上有一批创作者，一个人或者两三个人，用 AI 工具把一部连续剧做了出来。这些剧不像平台短剧那样集中上架，而是散在各自的账号里，想追只能一个个去翻主页。</p>
        <p>剧探（DramaScout）把它们列在一起：谁做的、什么题材、更新到第几集、有多火、去哪里看。</p>
        <h2>多火才会收录</h2>
        <ul>
          <li><b>基本条件：</b>主要用 AI 生成的连续剧情，至少发了 2 集，由创作者自己的账号首发。</li>
          <li><b>热度线（满足一条）：</b>单集最高点赞 10 万以上；或合集播放 1000 万以上；或作者有 10 万以上粉丝并且这部剧是账号的主要内容。</li>
          <li><b>分三档：</b>「爆款」是合集播放过亿或单集点赞过百万；「热门」是达到热度线；「新剧观察」是开播 30 天内、第一集点赞 3 万以上，满 30 天还没到热度线就移出。</li>
        </ul>
        <h2>只留 150 部</h2>
        <p>片库始终保持 150 部以内，按「普通一集有多少赞」排，也就是每集点赞的中位数。不看最高那一集，免得只有一集火的剧排到前面。有数据更好的新剧进来，就顶掉最后一名；被顶掉的剧资料还留着，数据涨回来可以再上架。</p>
        <h2>连载中、已完结是怎么定的</h2>
        <ul class="plain">
          <li><b>已完结：</b>只有作者自己说了才算，比如把某一集标成「大结局」，或者写「第一季已完结」。作者说还有下一季的，会在更新节奏里写明，下一季开播后改回连载中。</li>
          <li><b>连载中：</b>最近 60 天内有新的一集。</li>
          <li><b>久未更新：</b>超过 60 天没有新的一集，作者也没说完结。我们不替作者宣布完结。</li>
        </ul>
        <h2>这里没有什么</h2>
        <ul>
          <li><b>没有视频。</b>不存片、不搬运、不嵌入播放。每部剧只给一个去抖音找它的链接，播放量和关注都留给作者。</li>
          <li><b>封面只是指路牌。</b>有的剧用了作者视频封面的一张小图，点进去就是作者的原视频；还没有封面的，用剧名排一张字报。作者不希望用，说一声就撤。</li>
          <li><b>没有账号。</b>追剧清单存在你自己的浏览器里，网站不收集任何个人信息。</li>
        </ul>
        <h2>资料准不准</h2>
        <p>集数和热度来自作者的抖音主页和公开报道，每条都标了确认日期和来源。它是人工更新的，可能比实际慢几天。看到不对的地方，欢迎到「<a href="#/submit">提交新剧</a>」页说一声。</p>
        <h2>开源</h2>
        <p>网站代码和全部资料都是公开的${repoUrl ? `，仓库在 <a href="${esc(repoUrl)}" target="_blank" rel="noopener noreferrer">${esc(REPO)}</a>` : ''}。代码用 MIT 许可，资料可以自由引用，注明出处即可。</p>
        <p class="muted small">本站和抖音、以及收录的任何创作者都没有隶属关系。如果你是作者，希望修改或撤下自己作品的条目，提一个 issue 就会处理。</p>
      </div>`;
    return '关于';
  }

  /* ------------------------------------------------------------ 路由 */
  let lastPath = null;
  function render() {
    const raw = location.hash.replace(/^#/, '') || '/';
    const [path, qs] = raw.split('?');
    const q = new URLSearchParams(qs || '');
    let title;
    if (path.startsWith('/d/')) title = viewDetail(decodeURIComponent(path.slice(3)));
    else if (path === '/hot') title = viewHot(q);
    else if (path === '/updates') title = viewUpdates();
    else if (path === '/mine') title = viewMine();
    else if (path === '/submit') title = viewSubmit();
    else if (path === '/about') title = viewAbout();
    else { viewHome(q); title = ''; }
    document.title = title && title !== SITE ? `${title} · ${SITE}` : `${SITE_FULL} · 抖音最火 AI 短剧，帮你先看一遍`;
    paintNav(path);
    if (lastPath !== null && lastPath !== path) { window.scrollTo(0, 0); $('#main').focus({ preventScroll: true }); }
    lastPath = path;
  }

  /* ------------------------------------------------------------ 追剧与提醒 */
  function setFollow(id, on) {
    const d = byId[id];
    if (!d) return;
    if (on) follows[id] = { at: today(), ack: d.stamp, watched: 0, notified: d.stamp };
    else delete follows[id];
    save(LS.follows, follows);
    toast(on ? `已开始追《${d.title}》，更新了会提醒你` : `已不再追《${d.title}》`);
  }

  function refreshFollowButtons(id) {
    const d = byId[id];
    $$(`[data-follow="${CSS.escape(id)}"]`).forEach(b => { b.outerHTML = followBtn(d, !!b.dataset.big); });
    const p = $('#progress');
    if (p && location.hash.includes('/d/' + encodeURIComponent(id))) p.innerHTML = progressCard(d);
    paintNav();
  }

  async function setNotify(on) {
    if (on) {
      if (!('Notification' in window)) { toast('这个浏览器不支持系统通知，可以改用 RSS 订阅'); return false; }
      let p = Notification.permission;
      if (p === 'default') p = await Notification.requestPermission();
      if (p !== 'granted') { toast('通知被浏览器拦住了。点地址栏左边的图标，把「通知」改成允许再试'); return false; }
    }
    settings.notify = on;
    save(LS.settings, settings);
    if (on) {
      try { new Notification(SITE, { body: '通知已打开。你追的剧有更新时会在这里提醒。', icon: 'assets/logo.svg' }); } catch { /* 个别浏览器只允许 Service Worker 发通知 */ }
    }
    toast(on ? '系统通知已打开' : '系统通知已关闭');
    return true;
  }

  function pushNews() {
    const can = settings.notify && 'Notification' in window && Notification.permission === 'granted';
    let changed = false;
    for (const d of dramas) {
      const f = follows[d.id];
      if (!f || f.notified === d.stamp) continue;
      if (can) {
        try { new Notification(`《${d.title}》有更新`, { body: logText(d.log[0] || {}), tag: 'scjc-' + d.id, icon: 'assets/logo.svg' }); } catch { /* 同上 */ }
      }
      f.notified = d.stamp; changed = true;
    }
    if (changed) save(LS.follows, follows);
  }

  async function poll() {
    try {
      const changed = await fetchData();
      if (!changed) return;
      pushNews();
      const typing = document.activeElement && document.activeElement.id === 'q';
      if (typing) { paintHome(); paintNav(); } else render();
    } catch { /* 断网时安静地等下一次 */ }
  }

  function exportFollows() {
    const blob = new Blob([JSON.stringify({ app: 'shoucuo-juchang', exported: today(), follows }, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = `追剧清单-${today()}.json`;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  async function importFollows(file) {
    try {
      const data = JSON.parse(await file.text());
      const src = data && typeof data.follows === 'object' && !Array.isArray(data.follows) ? data.follows : null;
      if (!src) throw new Error('bad');
      let n = 0;
      for (const [id, f] of Object.entries(src)) {
        const d = byId[id];
        if (!d || !f || typeof f !== 'object') continue;
        const old = follows[id];
        follows[id] = {
          at: typeof f.at === 'string' ? f.at.slice(0, 10) : today(),
          ack: typeof f.ack === 'string' ? f.ack : d.stamp,
          watched: Math.max(Number(f.watched) || 0, old?.watched || 0),
          notified: d.stamp,
        };
        n++;
      }
      save(LS.follows, follows);
      toast(n ? `导入了 ${n} 部剧` : '文件里没有这个网站认识的剧');
      render();
    } catch {
      toast('这个文件读不了。请选之前在这里导出的「追剧清单」文件');
    }
  }

  /* ------------------------------------------------------------ 事件 */
  document.addEventListener('click', e => {
    const t = e.target.closest('[data-follow],[data-unfollow],[data-step],[data-genre],[data-tag],[data-status],[data-mine],[data-hot],#clear,#ackAll,#copyFeed,#export,#import,#moreEps');
    if (!t) return;
    if (t.dataset.follow !== undefined) {
      const id = t.dataset.follow;
      setFollow(id, !follows[id]);
      refreshFollowButtons(id);
    } else if (t.dataset.unfollow !== undefined) {
      setFollow(t.dataset.unfollow, false); render();
    } else if (t.dataset.step !== undefined) {
      const i = t.dataset.step.lastIndexOf(':');
      const id = t.dataset.step.slice(0, i), delta = Number(t.dataset.step.slice(i + 1));
      const d = byId[id], f = follows[id];
      if (!d || !f) return;
      f.watched = Math.max(0, Math.min(d.eps || 0, (f.watched || 0) + delta));
      save(LS.follows, follows);
      const host = t.closest('#progress');
      if (host) host.innerHTML = progressCard(d);
      else t.closest('.stepper').outerHTML = stepper(d, f.watched);
    } else if (t.dataset.genre !== undefined) {
      state.genre = t.dataset.genre;
      if (location.hash.includes('?')) history.replaceState(null, '', '#/');
      paintHome();
    } else if (t.dataset.tag !== undefined) {
      state.tag = state.tag === t.dataset.tag ? '' : t.dataset.tag;
      if (location.hash.includes('?')) history.replaceState(null, '', '#/');
      paintHome();
    } else if (t.dataset.status !== undefined) {
      state.status = t.dataset.status; paintHome();
    } else if (t.dataset.hot !== undefined) {
      state.hot = t.dataset.hot; render();
    } else if (t.dataset.mine !== undefined) {
      state.onlyMine = t.dataset.mine === '1'; render();
    } else if (t.id === 'clear') {
      state.q = ''; state.genre = ''; state.tag = ''; state.status = ''; $('#q').value = ''; paintHome();
    } else if (t.id === 'ackAll') {
      newsList().forEach(d => { follows[d.id].ack = d.stamp; });
      save(LS.follows, follows); render();
    } else if (t.id === 'copyFeed') {
      const url = new URL('feed.xml', location.href.split('#')[0]).href;
      (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject()).then(
        () => toast('订阅地址已复制'), () => toast('复制没成功，地址是：' + url));
    } else if (t.id === 'moreEps') {
      $$('[data-more]').forEach(el => { el.hidden = false; });
      t.parentNode.remove();
    } else if (t.id === 'export') {
      exportFollows();
    } else if (t.id === 'import') {
      $('#importFile').click();
    }
  });
  document.addEventListener('input', e => {
    if (e.target.id === 'q') { state.q = e.target.value; paintHome(); }
  });
  document.addEventListener('change', async e => {
    if (e.target.id === 'sort') { state.sort = e.target.value; paintHome(); }
    else if (e.target.id === 'notify') { const ok = await setNotify(e.target.checked); if (!ok) e.target.checked = false; }
    else if (e.target.id === 'importFile' && e.target.files[0]) importFollows(e.target.files[0]);
  });
  // 换页面时顺手看一眼资料有没有变（一分钟内不重复看），这样一直开着的网页也能及时发现更新
  window.addEventListener('hashchange', () => { render(); if (Date.now() - lastFetch > 60e3) poll(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && Date.now() - lastFetch > 5 * 60e3) poll(); });
  setInterval(() => { if (!document.hidden) poll(); }, 20 * 60e3);

  /* ------------------------------------------------------------ 启动 */
  (async () => {
    try {
      await fetchData();
      pushNews();
      render();
    } catch (err) {
      paintNav('/');
      $('#main').innerHTML = `<div class="card empty-state"><div class="es-art">${ic('info')}</div><h2>剧集资料没加载出来</h2>
        <p>可能是网络不稳，刷新一下试试。${location.protocol === 'file:' ? '直接双击打开网页文件是读不到资料的，请按 README 里的办法在本地起一个预览。' : ''}</p>
        <button class="btn primary" onclick="location.reload()">刷新</button></div>`;
    }
  })();
})();
