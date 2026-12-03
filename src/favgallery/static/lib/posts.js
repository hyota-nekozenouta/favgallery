// 投稿グリッド: fetch/タイル描画/削除/いいね&保存 + 未いいねビュー + リールモード +
// 動画サムネ取得。(Phase 4B: main.js から分離。library/lightbox/popovers/timeline と
// 相互参照 — ES module 循環 import で解決)
import { state } from 'state';
import { $, $$, escapeHtml } from 'dom';
import { showNotice } from 'notices';
import { confirmDialog } from 'dialog';
import { renderAuthorHeader, refreshFavoriteCount } from 'library';
import { openLightbox, renderLightbox } from 'lightbox';
import { observeNewTiles } from 'timeline';
import { icon } from 'icons';

// --- 連続マソンリー: JS 列コンテナ -----------------------------------
// CSS columns は新タイル追加のたび全タイルを各列へ流し直す（再分配）ため、無限
// スクロール中に「見ていた位置がずれる」。これを根治するため #masonry を列数ぶんの
// .mcol に分け、新タイルは「いちばん背が低い列」の下端へ積む。既存タイルは DOM 移動
// しないのでスクロール位置が完全に保たれる。(2026-06-11 位置ずれバグ修正)
let _cols = [];          // [{ el, h }]  各列の DOM と推定累積高さ（アスペクト比の和）
let _colCount = 0;       // 現在の列数 (2/3/4)
const DEFAULT_ASPECT = 1.25;          // メタ欠損時のフォールバック比 (height/width)
const VIDEO_DEFAULT_ASPECT = 9 / 16;  // 動画メタ欠損時（横長想定）

// CSS の column-count ブレークポイント (768/1024/1700) を JS にミラー。
// 表示サイズ(density)で列数を増減: 大=列を減らし画像大 / 小=列を増やし画像小。
const DENSITY_DELTA = { lg: -1, md: 0, sm: 1 };
function _currentColCount() {
  const w = window.innerWidth;
  const base = w >= 1700 ? 4 : w >= 1024 ? 3 : 2;
  const delta = DENSITY_DELTA[state.density] || 0;
  return Math.max(1, base + delta);
}

// 列幅は CSS(flex:1) 任せなので絶対 px は不要。全列同幅ゆえアスペクト比(高さ/幅)を
// 「相対高さ」の代理として積むだけで最短列の順位は正しく決まる。
function _estTileHeight(p) {
  if (p.width && p.height && p.width > 0) return p.height / p.width;
  const isVideo = p.media_type === 'video' || p.extension === 'mp4';
  return isVideo ? VIDEO_DEFAULT_ASPECT : DEFAULT_ASPECT;
}

function _shortestCol() {
  let min = 0;
  for (let i = 1; i < _cols.length; i++) if (_cols[i].h < _cols[min].h) min = i;
  return min;
}

function _makeCols(n) {
  const m = $('#masonry');
  const cols = [];
  for (let i = 0; i < n; i++) {
    const c = document.createElement('div');
    c.className = 'mcol';
    m.appendChild(c);
    cols.push({ el: c, h: 0 });
  }
  return cols;
}

function _buildColumns(n) {
  const m = $('#masonry');
  m.innerHTML = '';
  m.classList.add('masonry-js');
  _colCount = n;
  _cols = _makeCols(n);
}

function _teardownColumns() {
  $('#masonry').classList.remove('masonry-js');
  _cols = [];
  _colCount = 0;
}

// timeline「📍ここまで見た」境界。列分割下では全幅の水平線（flex-basis:100%）で引き、
// 線の前後で列セットを分ける（線以降は高さ 0 の新しい列へ積む）。
function _insertDividerBarrier() {
  $('#masonry').insertAdjacentHTML('beforeend',
    `<div class="seen-divider seen-divider-barrier">${icon('check')} ここまで見た</div>`);
  _cols = _makeCols(_colCount);
}

// delete/unlike 後の data-idx 振り直し。DOM 順（列ごと）に依存せず、削除した論理
// インデックスより大きい data-idx だけを 1 つ詰める。列分割でも 1 列でも正しい。
function _reindexAfterRemoval(removedIdx) {
  $$('#masonry .tile, #masonry .reel-item').forEach(node => {
    const v = parseInt(node.dataset.idx, 10);
    if (v > removedIdx) node.dataset.idx = v - 1;
  });
}

// ウィンドウ幅で列数が変わったら全タイルを新列数へ再配置（リサイズはユーザー操作
// 起因なので既存が動いてよい）。既存ノードを appendChild で「移動」するだけなので
// 画像は再ロードされず bind/observer も保たれる。
let _resizeTimer = null;
function _reflowColumns(force = false) {
  if (!_cols.length) return;
  const want = _currentColCount();
  if (!force && want === _colCount) return;
  // data-idx 昇順で論理順を復元してから配置（DOM 順は列ごとで論理順と一致しない）。
  const tiles = $$('#masonry .tile').sort(
    (a, b) => parseInt(a.dataset.idx, 10) - parseInt(b.dataset.idx, 10)
  );
  _buildColumns(want);
  for (const el of tiles) {
    const col = _cols[_shortestCol()];
    col.el.appendChild(el);
    const p = state.posts[parseInt(el.dataset.idx, 10)];
    if (p) col.h += _estTileHeight(p);
  }
}

// 表示サイズ切替: state.density を更新し保存、マソンリー表示中なら即座に再配置。
// （画像は appendChild で移動するだけなので再ロードなし）
export function setDensity(mode) {
  if (!Object.hasOwn(DENSITY_DELTA, mode)) return;
  state.density = mode;
  try { localStorage.setItem('fg_density', mode); } catch { /* private mode */ }
  if (state.layout === 'masonry' && state.tab !== 'bookshelf' && !state.unliked.active) {
    _reflowColumns(true);
  }
}
window.addEventListener('resize', () => {
  if (state.layout !== 'masonry' || state.tab === 'bookshelf' || state.unliked.active) return;
  clearTimeout(_resizeTimer);
  _resizeTimer = setTimeout(_reflowColumns, 200);
});

// --- Video thumbnail capture (Canvas API) -------------------------
const videoCapObserver = new IntersectionObserver((entries) => {
  entries.forEach(e => {
    if (!e.isIntersecting) return;
    const img = e.target;
    if (img.dataset.vcap) return;
    img.dataset.vcap = '1';
    videoCapObserver.unobserve(img);
    _captureVideoFrame(img.dataset.videoSrc, img);
  });
}, { rootMargin: '400px' });

function _captureVideoFrame(src, imgEl) {
  const v = document.createElement('video');
  v.muted = true;
  v.preload = 'metadata';
  // /api/media は R2 の presigned URL へ 302 する = 別オリジン。crossOrigin を
  // 付けずに描画した canvas は汚染され toDataURL() が SecurityError になるため、
  // CORS 付きで取得する（src 代入より前に設定する必要がある）。R2 バケット側にも
  // このオリジンからの GET を許可する CORS 設定が要る。
  v.crossOrigin = 'anonymous';
  // 取得できなくても「透明なタイル」にしない。プレースホルダを必ず見せる。
  const giveUp = () => imgEl.classList.add('loaded');
  v.addEventListener('error', giveUp, { once: true });
  v.addEventListener('loadeddata', () => { v.currentTime = 0; }, { once: true });
  v.addEventListener('seeked', () => {
    try {
      const c = document.createElement('canvas');
      c.width = v.videoWidth || 640;
      c.height = v.videoHeight || 360;
      c.getContext('2d').drawImage(v, 0, 0);
      imgEl.src = c.toDataURL('image/jpeg', 0.85);
    } catch {
      giveUp();     // tainted canvas 等。黒プレースホルダ + ▶ を見せる
    }
    v.removeAttribute('src');
    v.load();
  }, { once: true });
  v.src = src;
}

// --- Unliked-author mode -------------------------------------------
const UNLIKED_PAGE_SIZE = 60;

export async function enterUnlikedMode(author) {
  if (state.unliked.active && state.unliked.author === author) return;
  state.unliked = {
    active: true, author, items: [],
    offset: 0, limit: UNLIKED_PAGE_SIZE,
    hasMore: false, loading: true, loadingMore: false, error: '',
  };
  // Replace grid contents with a loading placeholder.
  _teardownColumns();   // 未いいねは 1 列直積み。連続マソンリーの flex 列を解除
  $('#masonry').innerHTML = `<div class="text-zinc-400 text-sm p-6">${icon('loader','icon-spin')} X から @${escapeHtml(author)} の投稿を取得中… (10〜20秒かかることがあります)</div>`;
  $('#resultCount').textContent = '取得中…';
  renderAuthorHeader();
  try {
    const data = await fetchUnlikedPage(author, 0);
    if (!state.unliked.active || state.unliked.author !== author) return;
    state.unliked.items = data.items || [];
    state.unliked.offset = data.offset + data.limit;
    state.unliked.hasMore = !!data.has_more;
    state.unliked.loading = false;
    renderUnlikedGrid();
    renderAuthorHeader();
  } catch (err) {
    if (!state.unliked.active || state.unliked.author !== author) return;
    state.unliked.loading = false;
    state.unliked.error = err.message || String(err);
    $('#masonry').innerHTML = `<div class="text-red-400 text-sm p-6">取得失敗: ${escapeHtml(state.unliked.error)}</div>`;
    $('#resultCount').textContent = '';
  }
}

export async function loadMoreUnliked() {
  const u = state.unliked;
  if (!u.active || u.loading || u.loadingMore || !u.hasMore) return;
  u.loadingMore = true;
  updateUnlikedCountLabel();
  const author = u.author;
  try {
    const data = await fetchUnlikedPage(author, u.offset);
    if (!state.unliked.active || state.unliked.author !== author) return;
    const newItems = data.items || [];
    const before = state.unliked.items.length;
    state.unliked.items.push(...newItems);
    state.unliked.offset = data.offset + data.limit;
    state.unliked.hasMore = !!data.has_more;
    appendUnlikedTiles(newItems, before);
  } catch {
    // soft fail; user can retry by scrolling further
  } finally {
    state.unliked.loadingMore = false;
    updateUnlikedCountLabel();
  }
}

async function fetchUnlikedPage(author, offset) {
  const r = await fetch(
    `/api/authors/${encodeURIComponent(author)}/unliked?limit=${UNLIKED_PAGE_SIZE}&offset=${offset}`,
  );
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

export function exitUnlikedMode() {
  if (!state.unliked.active) return;
  state.unliked = {
    active: false, author: null, items: [],
    offset: 0, limit: UNLIKED_PAGE_SIZE,
    hasMore: false, loading: false, loadingMore: false, error: '',
  };
}

function updateUnlikedCountLabel() {
  const u = state.unliked;
  const suffix = u.loadingMore ? '・読み込み中…' : (u.hasMore ? '・スクロールで続き' : '・全件表示');
  $('#resultCount').textContent = `${u.items.length.toLocaleString()} 件 (未いいね${suffix})`;
}

function renderUnlikedGrid() {
  const items = state.unliked.items;
  const m = $('#masonry');
  _teardownColumns();   // 未いいねは 1 列直積み（flex 列を解除）
  if (items.length === 0 && !state.unliked.hasMore) {
    m.innerHTML = `<div class="text-zinc-400 text-sm p-6">未いいねの投稿はありません。</div>`;
    $('#resultCount').textContent = '0 件 (未いいね)';
    return;
  }
  m.innerHTML = '';
  appendUnlikedTiles(items, 0);
  updateUnlikedCountLabel();
}

function appendUnlikedTiles(newItems, startIdx) {
  if (newItems.length === 0) return;
  const html = newItems.map((p, i) => unlikedTileHtml(p, startIdx + i)).join('');
  $('#masonry').insertAdjacentHTML('beforeend', html);
  $$('#masonry .tile:not([data-unliked-bound])').forEach(el => {
    el.dataset.unlikedBound = '1';
    el.addEventListener('click', (e) => {
      if (e.target.classList.contains('like-btn')) return;
      openUnlikedLightbox(parseInt(el.dataset.idx, 10));
    });
    const lb = el.querySelector('.like-btn');
    if (lb) lb.addEventListener('click', async (e) => {
      e.stopPropagation();
      const i = parseInt(el.dataset.idx, 10);
      await likeAndSavePost(state.unliked.items[i], lb);
    });
  });
}

function dropUnlikedByTweetId(tweetId) {
  const u = state.unliked;
  if (!u.active) return;
  let removed = 0;
  for (let i = u.items.length - 1; i >= 0; i--) {
    if (u.items[i].tweet_id !== tweetId) continue;
    const tile = document.querySelector(`#masonry .tile[data-idx="${i}"], #masonry .reel-item[data-idx="${i}"]`);
    if (tile && tile.parentNode) tile.parentNode.removeChild(tile);
    u.items.splice(i, 1);
    _reindexAfterRemoval(i);
    removed++;
  }
  if (removed === 0) return;
  updateUnlikedCountLabel();
  // Top up if we just emptied the visible list but more pages exist.
  if (u.items.length === 0 && u.hasMore) loadMoreUnliked();
}

function unlikedTileHtml(p, idx) {
  return `<div class="tile cursor-pointer" data-idx="${idx}">
    <img src="${p.thumb_url}" loading="lazy" decoding="async" alt="" />
    <div class="like-btn" title="X でいいね + 保存">${icon('heart')}</div>
    <div class="info">
      <div class="truncate">${escapeHtml(p.author_nick || p.author_name)} <span class="text-zinc-400">@${escapeHtml(p.author_name)}</span></div>
      ${p.favorite_count ? `<div class="text-zinc-400 text-[11px] inline-flex items-center gap-1">${icon('heart')} ${p.favorite_count.toLocaleString()}</div>` : ''}
    </div>
  </div>`;
}

function openUnlikedLightbox(idx) {
  // Reuse the lightbox plumbing — items become the navigation set.
  const items = state.unliked.items;
  const p = items[idx];
  if (!p) return;
  state.lb = { items: items.slice(), pos: idx, gridIdx: -1, source: 'unliked' };
  $('#lightbox').classList.remove('hidden');
  $('#lightbox').classList.add('flex');
  renderLightbox();
}

// --- Posts fetch ---------------------------------------------------
export async function fetchPosts() {
  if (state.tab === 'bookshelf') return;
  if (state.loading) return;
  state.loading = true;
  // Keep the author header in sync with whatever author filter is active.
  renderAuthorHeader();
  let endpoint, params = new URLSearchParams();
  if (state.tab === 'timeline') {
    endpoint = '/api/timeline';
    if (state.filter.media_type) params.set('media_type', state.filter.media_type);
    if (state.hideLiked) params.set('hide_liked', 'true');
    params.set('limit', state.limit); params.set('offset', state.offset);
  } else {
    endpoint = '/api/posts';
    if (state.filter.author) params.set('author', state.filter.author);
    if (state.filter.tag) params.set('tag', state.filter.tag);
    if (state.filter.media_type) params.set('media_type', state.filter.media_type);
    if (state.filter.q) params.set('q', state.filter.q);
    if (state.filter.favorite) params.set('favorite', '1');
    if (state.sort && state.sort !== 'new') params.set('sort', state.sort);  // 既定(new)は送らず現状のURLを維持
    params.set('limit', state.limit); params.set('offset', state.offset);
  }
  // 初回 / フィルタ変更直後 (グリッドが空) はスケルトンを敷いて体感を埋める
  // (Phase 3 / 2026-06-10。真っ白画面の不安をなくす)
  const masonryEl = document.getElementById('masonry');
  const showSkeleton = state.offset === 0 && masonryEl && !masonryEl.children.length;
  if (showSkeleton) {
    _teardownColumns();   // skeleton は CSS columns で見せる（flex の .masonry-js を外す）
    masonryEl.innerHTML = Array.from({ length: 12 }, (_, i) =>
      `<div class="tile-skeleton" style="height:${160 + (i % 4) * 60}px"></div>`
    ).join('');
  }
  try {
    const r = await fetch(`${endpoint}?${params}`);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();
    const items = data.items || [];
    state.total = data.total ?? 0;
    state.posts.push(...items);
    $('#resultCount').textContent = `${state.total.toLocaleString()} 件`;
    appendTiles(items);  // offset===0 なら appendTiles が skeleton ごとクリアする
    state.offset += items.length;
    state.loading = false;
  } catch (e) {
    if (showSkeleton) masonryEl.innerHTML = '';
    // Used to fail silently (empty grid). Surface it instead. Keep state.loading
    // true briefly so the infinite-scroll sentinel doesn't hammer a failing
    // endpoint, then clear it so a transient blip can still resume (don't pin
    // state.total, which would permanently stop pagination).
    showNotice('投稿の読み込みに失敗しました: ' + (e.message || e), { kind: 'error' });
    setTimeout(() => { state.loading = false; }, 5000);
  }
}

export function compareIds(a, b) {
  // Twitter snowflakes are monotonically increasing; compare as BigInt for safety.
  try {
    const la = BigInt(a), lb = BigInt(b);
    return la < lb ? -1 : la > lb ? 1 : 0;
  } catch {
    return a < b ? -1 : a > b ? 1 : 0;
  }
}

function emptyStateHtml() {
  // Phase 5: 結果ゼロの真っ白画面を案内に変える
  const filtered = !!(state.filter.author || state.filter.tag || state.filter.q
    || state.filter.media_type || state.filter.favorite);
  if (filtered) {
    return `<div class="empty-state"><div class="glyph">∅</div>
      <div class="title">この条件に合う投稿はありません</div>
      <div class="hint">フィルタを外すか、別の条件をお試しください</div></div>`;
  }
  if (state.tab === 'timeline') {
    return `<div class="empty-state"><div class="glyph">✦</div>
      <div class="title">タイムラインはまだ空です</div>
      <div class="hint">右上の「取得」ボタンでフォロー中の投稿を読み込めます</div></div>`;
  }
  return `<div class="empty-state"><div class="glyph">✦</div>
    <div class="title">まだ投稿がありません</div>
    <div class="hint">ヘッダーの「同期」ボタンで X のいいねを同期できます</div></div>`;
}

function appendTiles(items) {
  return state.layout === 'reel' ? _appendReelTiles(items) : _appendMasonryTiles(items);
}

// 連続マソンリー: 新タイルを最短列の下端へ積む（既存タイルは DOM 移動しない）。
function _appendMasonryTiles(items) {
  const m = $('#masonry');
  if (state.offset === 0) {
    state.dividerInserted = false;
    _buildColumns(_currentColCount());
  }
  if (!items.length && state.posts.length === 0) {
    _teardownColumns();
    m.innerHTML = emptyStateHtml();
    return;
  }
  if (!_cols.length) _buildColumns(_currentColCount());   // 念のための再構築ガード
  const lastSeen = state.lastSeenTimeline;
  const newTiles = [];
  for (let i = 0; i < items.length; i++) {
    const p = items[i];
    const idx = state.posts.length - items.length + i;
    if (
      state.tab === 'timeline' && lastSeen && !state.dividerInserted &&
      compareIds(p.tweet_id, lastSeen) <= 0
    ) {
      _insertDividerBarrier();
      state.dividerInserted = true;
    }
    const col = _cols[_shortestCol()];
    col.el.insertAdjacentHTML('beforeend', tileHtml(p, idx));
    col.h += _estTileHeight(p);
    newTiles.push(col.el.lastElementChild);
  }
  if (state.tab === 'timeline') observeNewTiles(newTiles);
  $$('#masonry img[data-video-src]:not([data-vcap])').forEach(img => videoCapObserver.observe(img));
  _bindTiles(newTiles);
}

// リール: 1 列縦積み（列分割しない）。従来どおり #masonry へ直接 append。
function _appendReelTiles(items) {
  const m = $('#masonry');
  if (state.offset === 0) {
    _teardownColumns();
    m.innerHTML = '';
    state.dividerInserted = false;
  }
  if (!items.length && state.posts.length === 0) {
    m.innerHTML = emptyStateHtml();
    return;
  }
  const lastSeen = state.lastSeenTimeline;
  let html = '';
  for (let i = 0; i < items.length; i++) {
    const p = items[i];
    const idx = state.posts.length - items.length + i;
    let isSeenBoundary = false;
    if (
      state.tab === 'timeline' && lastSeen && !state.dividerInserted &&
      compareIds(p.tweet_id, lastSeen) <= 0
    ) {
      isSeenBoundary = true;
      state.dividerInserted = true;
    }
    html += reelItemHtml(p, idx, isSeenBoundary);
  }
  m.insertAdjacentHTML('beforeend', html);
  const newTiles = $$('#masonry .reel-item:not([data-bound])');
  if (state.tab === 'timeline') observeNewTiles(newTiles);
  setupReelObserver();
  $$('#masonry img[data-video-src]:not([data-vcap])').forEach(img => videoCapObserver.observe(img));
  _bindTiles(newTiles);
}

// タイル/リール共通のイベント bind（click→lightbox / お気に入り / いいね）。
function _bindTiles(tiles) {
  tiles.forEach(el => {
    el.dataset.bound = '1';
    el.addEventListener('click', (e) => {
      if (e.target.classList.contains('fav-btn')) return;
      if (e.target.classList.contains('like-btn')) return;
      openLightbox(parseInt(el.dataset.idx, 10));
    });
    const fb = el.querySelector('.fav-btn');
    if (fb) fb.addEventListener('click', async (e) => {
      e.stopPropagation();
      await toggleFavoritePost(state.posts[parseInt(el.dataset.idx, 10)], fb);
    });
    const lb = el.querySelector('.like-btn');
    if (lb) lb.addEventListener('click', async (e) => {
      e.stopPropagation();
      await likeAndSave(parseInt(el.dataset.idx, 10), lb);
    });
  });
}

export async function deletePost(idx, tileEl) {
  const p = state.posts[idx];
  if (!p) return;
  const ok = await confirmDialog({
    title: '画像を削除しますか？',
    message: `@${p.author_name} / ${p.tweet_id}\n\n次回の同期でも再ダウンロードされません。`,
    confirmLabel: '削除', danger: true,
  });
  if (!ok) return;
  const r = await fetch(`/api/posts/${encodeURIComponent(p.tweet_id)}/${p.num}`, { method: 'DELETE' });
  if (!r.ok) {
    showNotice('削除に失敗しました: ' + r.status, { kind: 'error' });
    return;
  }
  // Remove from in-memory list and from the DOM, keep scroll position.
  state.posts.splice(idx, 1);
  state.total = Math.max(0, state.total - 1);
  $('#resultCount').textContent = `${state.total.toLocaleString()} 件`;
  if (tileEl && tileEl.parentNode) tileEl.parentNode.removeChild(tileEl);
  // data-idx を詰める（列分割でも 1 列でも正しい数値方式 / DOM 順非依存）。
  _reindexAfterRemoval(idx);
  // 削除でお気に入りからも外れる（サーバ側で削除済み）ので件数を取り直す。
  if (p.is_favorite) refreshFavoriteCount();
}

async function likeAndSave(idx, btn) {
  const p = state.posts[idx];
  if (!p) return;
  await likeAndSavePost(p, btn);
}

// 結果 { liked, saved, message } を返す (★の toggleFavoritePost が成否で分かれる)。
// ♥ の呼び出し元は今までどおり返り値を使わない。
export async function likeAndSavePost(p, btn) {
  if (!p) return { liked: false, saved: false, message: '' };
  btn.classList.add('busy');
  btn.title = 'X いいね + 保存中…';
  try {
    const r = await fetch('/api/timeline/like-and-save', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ tweet_id: p.tweet_id, author_name: p.author_name }),
    });
    const d = await r.json();
    btn.classList.remove('busy');
    if (d.liked) {
      btn.classList.add('done');
      btn.title = d.saved ? '✓ いいね & 保存済み' : `✓ いいね (保存失敗: ${d.save_message || '?'})`;
      markLikedEverywhere(p.tweet_id, d.saved);
    } else {
      btn.title = `✗ ${d.like_message || 'failed'}`;
      btn.style.background = '#7c2d3a';
    }
    return {
      liked: !!d.liked,
      saved: !!d.saved,
      message: (d.liked ? d.save_message : d.like_message) || '',
    };
  } catch (e) {
    btn.classList.remove('busy');
    btn.title = '✗ ' + e.message;
    btn.style.background = '#7c2d3a';
    return { liked: false, saved: false, message: e.message || '' };
  }
}

// Mark every visible occurrence of `tweet_id` as liked: grid tiles, lightbox
// like button, and the "未いいね" view (if active) drops the post entirely.
export function markLikedEverywhere(tweetId, saved) {
  const title = saved ? '✓ いいね & 保存済み' : '✓ いいね (保存失敗)';
  state.posts.forEach((p, idx) => {
    if (p.tweet_id !== tweetId) return;
    const tile = document.querySelector(`#masonry .tile[data-idx="${idx}"], #masonry .reel-item[data-idx="${idx}"]`);
    if (!tile) return;
    const lb = tile.querySelector('.like-btn');
    if (lb) {
      lb.classList.remove('busy');
      lb.classList.add('done');
      lb.title = title;
    }
  });
  // Sync the lightbox's like button if it's currently showing this tweet.
  if (!$('#lightbox').classList.contains('hidden')) {
    const cur = state.lb.items[state.lb.pos];
    if (cur && cur.tweet_id === tweetId) {
      const lbLike = $('#lbLikeBtn');
      if (lbLike) {
        lbLike.disabled = true;
        lbLike.textContent = title;
        lbLike.classList.remove('bg-rose-600', 'hover:bg-rose-500');
        lbLike.classList.add('bg-rose-700');
      }
    }
  }
  // If the unliked-author view is active, drop matching posts from it
  // (DOM-level removal preserves scroll position).
  dropUnlikedByTweetId(tweetId);
}

// お気に入り★ボタン。未追加=暗いグレーの輪郭 / 追加済み=黄色の塗り (CSS .is-fav)。
function favBtnHtml(p) {
  const on = !!p.is_favorite;
  return `<div class="fav-btn${on ? ' is-fav' : ''}" role="button" aria-pressed="${on}" title="${on ? 'お気に入りから外す' : 'お気に入りに追加'}" aria-label="お気に入り">${icon('star')}</div>`;
}

// お気に入りのトグル（ワンタップ）。タイムラインの投稿はまだ手元に無いので、
// 先に「X でいいね + 保存」してから登録する（旧リスト追加時と同じ挙動）。
// 外すときは手元に在るので、いいね + 保存をもう一度は呼ばない。
// いいね + 保存が失敗したら (いいねできない・保存できない・通信の失敗) お気に入りには
// 入れず、★を押す前の見た目に戻して短い知らせを出す。♥ は X で本当にいいねできた時だけ
// いいね済みになる (markLikedEverywhere) ので、いいねできなければ押す前のまま。
// 1 枚表示の★と、一覧のタイル/リールの★（いいね・フォロー中）の両方がここを通る。
export async function toggleFavoritePost(p, btn) {
  if (!p || btn?.dataset.busy) return;
  if (btn) btn.dataset.busy = '1';
  try {
    if (state.tab === 'timeline' && !p.is_favorite) {
      const dummy = { classList: { add: () => {}, remove: () => {} }, title: '', style: {} };
      const res = await likeAndSavePost(p, dummy);
      if (!res.liked || !res.saved) {
        // 押す前の見た目 (未登録の★) に戻す。登録の API は呼ばない
        if (btn) {
          btn.classList.remove('is-fav');
          if (btn.classList.contains('fav-btn')) btn.setAttribute('aria-pressed', 'false');
          btn.title = 'お気に入りに追加';
        }
        syncFavButtons(p);
        const why = res.liked ? 'X でいいねしましたが保存できませんでした' : 'X でいいね + 保存できませんでした';
        showNotice(`${why}。お気に入りには入れていません${res.message ? `（${res.message}）` : ''}`,
          { kind: 'error' });
        return;
      }
    }
    // 望む状態を明示して送る（トグルにしない）。表示が実際とズレていても、
    // 取り違えて既存のお気に入りを消してしまう事故が起きない。
    const want = p.is_favorite ? 0 : 1;
    const r = await fetch(
      `/api/posts/${encodeURIComponent(p.tweet_id)}/${p.num}/favorite?on=${want}`,
      { method: 'POST' });
    if (!r.ok) { showNotice('お気に入りの更新に失敗しました: ' + r.status, { kind: 'error' }); return; }
    const d = await r.json();
    p.is_favorite = !!d.favorite;
    if (btn) {
      btn.classList.toggle('is-fav', p.is_favorite);
      if (btn.classList.contains('fav-btn')) btn.setAttribute('aria-pressed', String(p.is_favorite));
      btn.title = p.is_favorite ? 'お気に入りから外す' : 'お気に入りに追加';
    }
    syncFavButtons(p);
    refreshFavoriteCount();
  } finally {
    if (btn) delete btn.dataset.busy;
  }
}

// 同じ投稿を指す他の★（グリッド/リール/ライトボックス）の見た目を揃える。
// ライトボックスの items は by-tweet 取得で別オブジェクトになりうるので、
// オブジェクト同一性ではなく tweet_id + num で突き合わせる（削除処理と同じ方式）。
function syncFavButtons(p) {
  const idx = state.posts.findIndex(x => x.tweet_id === p.tweet_id && x.num === p.num);
  if (idx >= 0) {
    state.posts[idx].is_favorite = !!p.is_favorite;
    $$(`#masonry [data-idx="${idx}"] .fav-btn`).forEach(b => {
      b.classList.toggle('is-fav', !!p.is_favorite);
      b.setAttribute('aria-pressed', String(!!p.is_favorite));
      b.title = p.is_favorite ? 'お気に入りから外す' : 'お気に入りに追加';
    });
  }
  const cur = state.lb.items?.[state.lb.pos];
  const lbFav = document.getElementById('lbFavBtn');
  if (lbFav && cur && cur.tweet_id === p.tweet_id && cur.num === p.num) {
    cur.is_favorite = !!p.is_favorite;
    lbFav.classList.toggle('is-fav', !!p.is_favorite);
  }
}

function tileHtml(p, idx) {
  const isVideo = p.media_type === 'video' || p.extension === 'mp4';
  const thumbSrc = `${p.thumb_url}${p.thumb_url.includes('?') ? '&' : '?'}size=600`;
  const dims = (p.width && p.height) ? ` width="${p.width}" height="${p.height}"` : '';
  const media = isVideo
    ? `<img src="" alt="" class="video-poster" data-video-src="${p.media_url}"${dims} style="background:#111;min-height:80px" />`
    : `<img src="${thumbSrc}" loading="lazy" decoding="async" alt=""${dims} />`;
  // 削除はタイルには出さない（画像を開いた時＝ライトボックスでのみ）。
  const sideBtn = state.tab === 'timeline'
    ? `<div class="like-btn" title="X でいいね + 保存">${icon('heart')}</div>`
    : '';
  const favBtn = favBtnHtml(p);
  const playBadge = isVideo ? `<div class="play-badge" aria-hidden="true">${icon('play')}</div>` : '';
  return `<div class="tile cursor-pointer" data-idx="${idx}">
    ${media}
    ${playBadge}
    ${sideBtn}
    ${favBtn}
    <div class="info">
      <div class="truncate">${escapeHtml(p.author_nick || p.author_name)} <span class="text-zinc-400">@${escapeHtml(p.author_name)}</span></div>
      ${p.favorite_count ? `<div class="text-zinc-400 text-[11px] inline-flex items-center gap-1">${icon('heart')} ${p.favorite_count.toLocaleString()}</div>` : ''}
    </div>
  </div>`;
}

function reelItemHtml(p, idx, isSeenBoundary = false) {
  const isVideo = p.media_type === 'video' || p.extension === 'mp4';
  const thumbSrc = `${p.thumb_url}${p.thumb_url.includes('?') ? '&' : '?'}size=600`;
  const media = isVideo
    ? `<img src="" alt="" class="reel-poster video-poster" data-video-src="${p.media_url}" />
       <video data-src="${p.media_url}" preload="none" muted loop playsinline class="reel-media"></video>`
    : `<img src="${p.media_url}" loading="lazy" decoding="async" alt="" />`;
  const sideBtn = state.tab === 'timeline'
    ? `<div class="like-btn" title="X でいいね + 保存">${icon('heart')}</div>`
    : '';
  const favBtn = favBtnHtml(p);
  const seenBadge = isSeenBoundary ? `<div class="reel-seen-badge">${icon('check')} ここまで見た</div>` : '';
  return `<div class="reel-item cursor-pointer" data-idx="${idx}">
    ${seenBadge}
    ${media}
    ${sideBtn}
    ${favBtn}
    <div class="reel-info">
      <div class="truncate">${escapeHtml(p.author_nick || p.author_name)} <span class="opacity-60">@${escapeHtml(p.author_name)}</span></div>
      ${p.favorite_count ? `<div class="opacity-60 text-[11px] inline-flex items-center gap-1">${icon('heart')} ${p.favorite_count.toLocaleString()}</div>` : ''}
    </div>
  </div>`;
}

// --- Reel: 1-item-at-a-time scroll control --------------------------
let _reelScrollLocked = false;
let _reelCurrentIndex = 0;
let _reelTouchStartY = 0;
let _reelWheelHandler = null;
let _reelTouchStartHandler = null;
let _reelTouchMoveHandler = null;
let _reelTouchEndHandler = null;

function _reelScrollBy(direction) {
  if (_reelScrollLocked) return;
  const grid = $('#grid');
  const items = grid.querySelectorAll('.reel-item');
  if (!items.length) return;
  _reelCurrentIndex = Math.max(0, Math.min(items.length - 1, _reelCurrentIndex + direction));
  _reelScrollLocked = true;
  grid.scrollTo({ top: _reelCurrentIndex * grid.clientHeight, behavior: 'smooth' });
  setTimeout(() => { _reelScrollLocked = false; }, 550);
}

function setupReelScrollControl() {
  const grid = $('#grid');
  // Clean up previous handlers
  if (_reelWheelHandler) grid.removeEventListener('wheel', _reelWheelHandler);
  if (_reelTouchStartHandler) grid.removeEventListener('touchstart', _reelTouchStartHandler);
  if (_reelTouchMoveHandler) grid.removeEventListener('touchmove', _reelTouchMoveHandler);
  if (_reelTouchEndHandler) grid.removeEventListener('touchend', _reelTouchEndHandler);
  _reelWheelHandler = null; _reelTouchStartHandler = null; _reelTouchMoveHandler = null; _reelTouchEndHandler = null;

  if (state.layout !== 'reel') return;

  _reelCurrentIndex = 0;

  _reelWheelHandler = (e) => {
    e.preventDefault();
    _reelScrollBy(e.deltaY >= 0 ? 1 : -1);
  };
  _reelTouchStartHandler = (e) => {
    _reelTouchStartY = e.touches[0].clientY;
  };
  _reelTouchMoveHandler = (e) => {
    e.preventDefault(); // prevent native inertia scroll stacking
  };
  _reelTouchEndHandler = (e) => {
    const dy = _reelTouchStartY - e.changedTouches[0].clientY;
    if (Math.abs(dy) < 30) return;
    _reelScrollBy(dy > 0 ? 1 : -1);
  };

  grid.addEventListener('wheel', _reelWheelHandler, { passive: false });
  grid.addEventListener('touchstart', _reelTouchStartHandler, { passive: true });
  grid.addEventListener('touchmove', _reelTouchMoveHandler, { passive: false });
  grid.addEventListener('touchend', _reelTouchEndHandler, { passive: true });
}

let reelObserver = null;
function setupReelObserver() {
  if (reelObserver) reelObserver.disconnect();
  if (state.layout !== 'reel') { reelObserver = null; setupReelScrollControl(); return; }
  setupReelScrollControl();
  reelObserver = new IntersectionObserver(entries => {
    entries.forEach(e => {
      const video = e.target.querySelector('video.reel-media');
      if (!video) return;
      if (e.isIntersecting) {
        if (video.dataset.src && !video.src) {
          video.src = video.dataset.src;
          video.load();
          const poster = e.target.querySelector('.reel-poster');
          video.addEventListener('canplay', () => {
            if (poster) poster.style.display = 'none';
          }, { once: true });
        }
        video.play().catch(() => {});
      } else {
        video.pause();
      }
    });
  }, { root: $('#grid'), threshold: 0.6 });
  $$('#masonry .reel-item').forEach(el => reelObserver.observe(el));
}
