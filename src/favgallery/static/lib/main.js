// エントリポイント: タブ切替 / 起動処理 / グローバル UI (サイドバー・無限スクロール・
// Esc・スクロールロック)。機能本体は各モジュールに分離済み (Phase 4B)。
// index.html の import map が bare specifier を ?v= 資産ハッシュ付き URL へ解決する。
import { state } from 'state';
import { $, $$ } from 'dom';
import { showNotice } from 'notices';
import { cancelActiveDialog } from 'dialog';
import { closeReader } from 'reader';
import { closeLightbox } from 'lightbox';
import { fetchBooks, loadBookTags } from 'bookshelf';
import { fetchPosts, loadMoreUnliked, exitUnlikedMode, setDensity } from 'posts';
import { loadLibrary, refreshFavoriteCount, loadFavoriteAuthors, renderFilterChips } from 'library';
import { loadLastSeen, setupSeenObserver } from 'timeline';
import { pollSync } from 'sync';
import { loadMe } from 'mylikes';
import { loadCookieStatus } from 'cookies';
import { icon } from 'icons';
// ⚙ のクリック処理は popovers.js がトップレベルで付ける (副作用 import)。
// c71f2b1 で最後の import が消えて ⚙ が動かなくなっていた (audit B-1)。
import 'popovers';

// --- Tabs ----------------------------------------------------------
function switchTab(tab) {
  if (state.tab === tab) return;
  state.tab = tab;
  $('#tabLikes').classList.toggle('active', tab === 'likes');
  $('#tabTimeline').classList.toggle('active', tab === 'timeline');
  $('#tabBookshelf').classList.toggle('active', tab === 'bookshelf');
  $('#timelineRefreshBtn').classList.toggle('hidden', tab !== 'timeline');
  $('#markSeenBtn').classList.toggle('hidden', tab !== 'timeline');
  // Toggle sidebar sections
  $('#sidebarPosts').classList.toggle('hidden', tab === 'bookshelf');
  $('#sidebarBooks').classList.toggle('hidden', tab !== 'bookshelf');
  $('#sidebarPostsHeader').classList.toggle('hidden', tab === 'bookshelf');
  // 並び替え/表示サイズは「いいね」タブ専用に表示する。
  // ・並び替え: /api/posts(いいね) にしか効かない。
  // ・表示サイズ: timeline で reflow すると「ここまで見た」線が消える既存挙動を踏むため、
  //   いいねタブ限定にして回避（timeline はリサイズ以外で列を組み直さない）。
  $('#sortSelect')?.classList.toggle('hidden', tab !== 'likes');
  $('#densitySelect')?.classList.toggle('hidden', tab !== 'likes');
  exitUnlikedMode();
  state.offset = 0; state.posts = []; state.dividerInserted = false;
  setupSeenObserver();          // turn observer on for timeline, off otherwise
  if (tab === 'bookshelf') {
    $('#masonry').classList.remove('masonry-js');  // 本棚は CSS columns 表示。列 flex を解除
    $('#masonry').innerHTML = '';
    fetchBooks();
    loadBookTags();
  } else {
    fetchPosts();
  }
  syncMobileChrome();
}
$('#tabLikes').addEventListener('click', () => switchTab('likes'));
$('#tabTimeline').addEventListener('click', () => switchTab('timeline'));
$('#tabBookshelf').addEventListener('click', () => switchTab('bookshelf'));
// 本棚サイドバーのバインディングは bookshelf.js へ分離 (Phase 4B)

function updateReelHeight() {
  const h = document.getElementById('grid').clientHeight;
  document.documentElement.style.setProperty('--reel-height', h + 'px');
}

function setLayout(mode) {
  state.layout = mode;
  $('#grid').classList.toggle('reel-mode', mode === 'reel');
  $('#layoutToggle').innerHTML = icon(mode === 'reel' ? 'rows' : 'grid');
  if (mode === 'reel') updateReelHeight();
  state.offset = 0; state.posts = [];
  fetchPosts();
}

window.addEventListener('resize', () => {
  if (state.layout === 'reel') updateReelHeight();
});
$('#layoutToggle').addEventListener('click', () => {
  setLayout(state.layout === 'masonry' ? 'reel' : 'masonry');
});

// --- 並び替え / 表示サイズ (localStorage 記憶) --------------------------
(function initSortDensity() {
  let savedSort = 'new', savedDensity = 'md';
  try {
    savedSort = localStorage.getItem('fg_sort') || 'new';
    savedDensity = localStorage.getItem('fg_density') || 'md';
  } catch { /* private mode */ }
  if (savedSort === 'old') state.sort = 'old';
  if (['sm', 'md', 'lg'].includes(savedDensity)) state.density = savedDensity;

  const sortSel = $('#sortSelect');
  const densitySel = $('#densitySelect');
  if (sortSel) {
    sortSel.value = state.sort;
    sortSel.addEventListener('change', () => {
      state.sort = sortSel.value === 'old' ? 'old' : 'new';
      try { localStorage.setItem('fg_sort', state.sort); } catch { /* private mode */ }
      state.offset = 0; state.posts = [];
      fetchPosts();
    });
  }
  if (densitySel) {
    densitySel.value = state.density;
    densitySel.addEventListener('change', () => setDensity(densitySel.value));
  }
})();

// --- Search / media-type chips -------------------------------------
let searchTimer = null;
$('#searchBox').addEventListener('input', (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    state.filter.q = e.target.value.trim();
    state.offset = 0; state.posts = [];
    renderFilterChips(); fetchPosts();
  }, 200);
});
$$('.mt-btn').forEach(b => b.addEventListener('click', () => {
  $$('.mt-btn').forEach(x => x.classList.remove('active'));
  b.classList.add('active');
  state.filter.media_type = b.dataset.mt;
  state.offset = 0; state.posts = [];
  renderFilterChips(); fetchPosts();
}));

// --- モバイルサイドバー制御 ----------------------------------------
// closeSidebar は戻るボタンハンドラ(closeTopmostLayer)からも呼ぶためモジュール scope に公開。
let _closeSidebar = () => {};
let _openSidebar = () => {};
(function() {
  const sidebar   = document.getElementById('app-sidebar');
  const overlay   = document.getElementById('sidebar-overlay');
  const hamburger = document.getElementById('hamburger-btn');
  function openSidebar()  { sidebar.classList.add('open');    overlay.classList.add('active'); }
  function closeSidebar() { sidebar.classList.remove('open'); overlay.classList.remove('active'); }
  _closeSidebar = closeSidebar;
  _openSidebar = openSidebar;
  hamburger.addEventListener('click', () =>
    sidebar.classList.contains('open') ? closeSidebar() : openSidebar()
  );
  overlay.addEventListener('click', closeSidebar);
  sidebar.addEventListener('click', (e) => {
    if (window.innerWidth < 768 && e.target.closest('[data-author], [data-tag], .list-btn'))
      closeSidebar();
  });
})();

// --- スマホ (767px 以下) の案 C「写真が主役」 ----------------------------
// 下に浮いた丸いタブ (#mDock)・上のうすい帯の「タブ名 件数」(#mTitle)・設定の入口 (#mSettings)
// と 2 段目 (#mViewPanel / #mSyncPanel / #optionsPopover[data-mpanel])。PC では CSS で出さない。
// 既存の部品 (#tabLikes 等・#sortSelect・#manualSyncBtn・#optionsPopover) をそのまま使い回す。
const TAB_NAMES = { likes: 'いいね', timeline: 'フォロー中', bookshelf: '本棚' };

function _mOpen(id) {
  const el = document.getElementById(id);
  return !!(el && el.classList.contains('m-open'));
}
function _optPanelOpen() {
  const pop = document.getElementById('optionsPopover');
  return !!(pop && pop.dataset.mpanel && !pop.classList.contains('hidden'));
}
function mobilePanelOpen() { return _mOpen('mViewPanel') || _mOpen('mSyncPanel') || _optPanelOpen(); }
function mobileSettingsOpen() { return _mOpen('mSettings'); }

// タブの選択・帯のタブ名と件数・設定中の背景ぼかしを、今の状態に合わせる (何度呼んでも同じ)。
function syncMobileChrome() {
  const settings = mobileSettingsOpen() || mobilePanelOpen();
  const sidebar = document.getElementById('app-sidebar');
  const cur = settings ? 'settings' : (sidebar && sidebar.classList.contains('open') ? 'search' : state.tab);
  for (const b of $$('#mDock [data-dock]')) {
    const on = b.dataset.dock === cur;
    b.classList.toggle('on', on);
    if (on) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  }
  const name = $('#mTitleName');
  if (name) name.textContent = TAB_NAMES[state.tab] || '';
  syncMobileCount();
  document.body.classList.toggle('m-settings-open', settings);
  document.body.classList.toggle('m-panel-open', mobilePanelOpen());   // 2 段目の下の入口を隠す
  // 並び替え/表示サイズは「いいね」タブ専用 (switchTab の #sortSelect と同じ決まり)
  const likes = state.tab === 'likes';
  for (const sel of $$('select[data-mirror]')) sel.disabled = !likes;
  const note = $('#mViewNote');
  if (note) note.classList.toggle('hidden', likes);
}

// 帯の件数は #resultCount (posts.js が本物の total を書く) の数字を写す。本棚は件数を出さない。
function syncMobileCount() {
  const el = $('#mTitleCount');
  if (!el) return;
  const m = state.tab === 'bookshelf' ? null : ($('#resultCount').textContent || '').match(/[\d,]+/);
  el.textContent = m ? m[0] : '';
}
new MutationObserver(syncMobileCount)
  .observe($('#resultCount'), { childList: true, characterData: true, subtree: true });

// 上に浮いた帯の押せる部品の下端 (= 帯の高さ − 下のぼかしの余白) を --m-band-h に写す。
// スマホの CSS が一覧 (#grid) の上にこの分の余白を取り、いちばん上の段のタイルの★/♥ が
// 帯の下に隠れないようにする。帯は件数・ボタン・絞り込みの札で段数が変わるので測って追う。
// PC では帯は浮いていないので、この値は使われない。
function syncBandHeight() {
  const hdr = $('#mainHeader');
  const pad = parseFloat(getComputedStyle(hdr).paddingBottom) || 0;
  const h = Math.max(0, Math.round(hdr.offsetHeight - pad));
  document.documentElement.style.setProperty('--m-band-h', h + 'px');
}
new ResizeObserver(syncBandHeight).observe($('#mainHeader'));

// 写しの select (data-mirror="sortSelect" など) ⇄ 元の select。変更は元の change 処理に任せる。
function syncMirrors() {
  for (const sel of $$('select[data-mirror]')) {
    const src = document.getElementById(sel.dataset.mirror);
    if (src) sel.value = src.value;
  }
}
for (const sel of $$('select[data-mirror]')) {
  sel.addEventListener('change', () => {
    const src = document.getElementById(sel.dataset.mirror);
    if (!src) return;
    src.value = sel.value;
    src.dispatchEvent(new Event('change'));
    syncMirrors();
    renderMobileSettingsDesc();
  });
}
syncMirrors();

// 入口の説明の行。本物の状態だけを使い、取れない値は出さない。
function _setDesc(id, text) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = text || '';
  el.classList.toggle('hidden', !text);
}
function renderMobileSettingsDesc() {
  const sortSel = $('#sortSelect'), densitySel = $('#densitySelect');
  const view = [sortSel, densitySel].map(s => s?.selectedOptions[0]?.textContent.trim()).filter(Boolean);
  _setDesc('mDescView', view.join('・'));
  _setDesc('mDescMe', ($('#meStatus').textContent || '').trim() || 'マイいいね設定');
}
async function refreshMobileSettings() {
  renderMobileSettingsDesc();
  await Promise.all([
    (async () => {
      await loadCookieStatus();   // ⚙ の吹き出しと同じ文言 (#cookieStatus) を使う
      // 先頭の絵文字と「 — 」から後ろ (長い案内) は 2 段目に任せ、1 行に収める
      const t = ($('#cookieStatus').textContent || '').replace(/^[^\p{L}\p{N}]+/u, '').split(' — ')[0].trim();
      _setDesc('mDescCookies', t);
    })(),
    refreshSyncStatus(),
  ]);
}
// 同期の状態 (/api/sync/status)。文言は今の画面の通知と同じ物を使う。
async function refreshSyncStatus() {
  let text = '';
  try {
    const r = await fetch('/api/sync/status');
    if (r.ok) {
      const s = await r.json();
      if (s.running) text = '同期中…';
      else if (s.finished_at && (s.auth_error || s.error)) text = '同期エラー';
      else if (s.finished_at && s.last_added > 0) text = `新着 ${s.last_added} 件を取り込みました`;
      else if (s.finished_at) text = '同期完了：新着なし';
    }
  } catch { /* 取れない時は出さない */ }
  _setDesc('mDescSync', text);
  const st = $('#mSyncStatus');
  if (st) { st.textContent = text; st.classList.toggle('hidden', !text); }
}

function openMobileSettings() {
  _closeSidebar();
  $('#mSettings').classList.add('m-open');
  syncMobileChrome();
  refreshMobileSettings();
}
function closeMobilePanel() {
  const pop = $('#optionsPopover');
  if (pop.dataset.mpanel) { pop.classList.add('hidden'); delete pop.dataset.mpanel; }
  $('#mViewPanel').classList.remove('m-open');
  $('#mSyncPanel').classList.remove('m-open');
  syncMobileChrome();
  if (mobileSettingsOpen()) refreshMobileSettings();
}
function closeMobileSettings() {
  closeMobilePanel();
  $('#mSettings').classList.remove('m-open');
  syncMobileChrome();
}
function openMobilePanel(kind) {
  if (kind === 'cookies' || kind === 'me') {
    const pop = $('#optionsPopover');
    pop.dataset.mpanel = kind;
    $('#optPanelTitle').textContent = kind === 'me' ? '自分のいいね' : 'X との接続';
    pop.classList.remove('hidden');
    if (kind === 'cookies') loadCookieStatus();
  } else if (kind === 'view') {
    syncMirrors();
    $('#mViewPanel').classList.add('m-open');
  } else if (kind === 'sync') {
    $('#mSyncPanel').classList.add('m-open');
    refreshSyncStatus();
  }
  syncMobileChrome();
}

$('#mDock').addEventListener('click', (e) => {
  const b = e.target.closest('[data-dock]');
  if (!b) return;
  const k = b.dataset.dock;
  if (k === 'settings') {
    if (mobileSettingsOpen()) closeMobileSettings(); else openMobileSettings();
    return;
  }
  closeMobileSettings();
  if (k === 'search') {
    const open = $('#app-sidebar').classList.contains('open');
    if (open) _closeSidebar(); else _openSidebar();
  } else {
    _closeSidebar();
    switchTab(k);
  }
  syncMobileChrome();
});
$('#mSearchBtn').addEventListener('click', () => { closeMobileSettings(); _openSidebar(); });
$('#mSettingsClose').addEventListener('click', closeMobileSettings);
$$('#mSettings [data-mpanel]').forEach(b => b.addEventListener('click', () => openMobilePanel(b.dataset.mpanel)));
$$('.m-panel-back').forEach(b => b.addEventListener('click', closeMobilePanel));
function _syncNow() {
  $('#manualSyncBtn').click();     // sync.js の手動同期と同じ処理・同じ通知
  setTimeout(refreshSyncStatus, 1500);
}
$('#mSyncNowBtn').addEventListener('click', _syncNow);
$('#mSyncPanelBtn').addEventListener('click', _syncNow);
$('#mLayoutBtn').addEventListener('click', () => {
  $('#layoutToggle').click();
  $('#mLayoutBtn').innerHTML = $('#layoutToggle').innerHTML;
});
// ⚙ (サイドバーの中) はスマホでは設定の画面を開く (popovers.js が知らせる)
document.addEventListener('fg:open-settings', openMobileSettings);
syncMobileChrome();

// --- Infinite scroll ----------------------------------------------
const sentinel = $('#sentinel');
const io = new IntersectionObserver((entries) => {
  if (!entries[0].isIntersecting) return;
  if (state.tab === 'bookshelf') return;
  if (state.unliked.active) {
    loadMoreUnliked();
    return;
  }
  if (state.posts.length < state.total) fetchPosts();
});
io.observe(sentinel);

// --- Init ----------------------------------------------------------
(async () => {
  // 一覧 (fetchPosts) も他の初期取得と同時に始める。起動時は必ず「いいね」タブで、
  // その一覧は作者/タグ/既読位置/マイいいね/お気に入り作者のどれも使わないため、
  // 以前のように 5 本を待ってから取ると 1 往復ぶん最初のタイルが遅れていた。
  // setupSeenObserver は timeline タブ用 (いいねタブでは監視を外すだけ) なので先に呼ぶ。
  setupSeenObserver();
  await Promise.all([
    loadLibrary(), refreshFavoriteCount(), loadLastSeen(), loadMe(), loadFavoriteAuthors(),
    fetchPosts(),
  ]);
  // Auto-sync on page load — runs in background, does not block UI.
  // ?auto=1: サーバー側 10 分クールダウン対象 (Phase 2B)。429 = クールダウン中
  // は正常系なので無言スキップ (409 = 実行中も同様)。
  try {
    const syncRes = await fetch('/api/sync/start?auto=1', { method: 'POST' });
    if (!syncRes.ok && syncRes.status !== 409 && syncRes.status !== 429) {
      const d = await syncRes.json().catch(() => ({}));
      const reason = d.reason || `HTTP ${syncRes.status}`;
      showNotice('同期エラー: ' + reason, { kind: 'error', sticky: true });
    }
  } catch { /* network error during sync start — ignore */ }
  await pollSync();
})();

// --- Phase 5 スマホ/キーボード操作性 -------------------------------------
// Esc は「最前面のもの」から 1 つずつ閉じる (lightbox は既存ハンドラが処理)
document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  const cookie = document.getElementById('cookieModal');
  if (cookie) { cookie.remove(); return; }
  const upload = document.getElementById('bookUploadModal');
  if (upload) { upload.remove(); return; }
  const reader = document.getElementById('readerModal');
  if (reader && !reader.classList.contains('hidden')) { closeReader(); return; }
  if (mobilePanelOpen()) { closeMobilePanel(); return; }
  if (mobileSettingsOpen()) { closeMobileSettings(); return; }
  const op = document.getElementById('optionsPopover');
  if (op && !op.classList.contains('hidden')) { op.classList.add('hidden'); }
});

// モーダル/サイドバー/リーダー/ライトボックス表示中は背面スクロールをロック。
// 呼び出し箇所に依存しないよう MutationObserver で物理監視 (open/close 漏れゼロ)
function syncScrollLock() {
  const locked = !!(document.getElementById('cookieModal')
    || document.getElementById('appDialog')
    || document.getElementById('bookUploadModal')
    || (document.getElementById('readerModal') && !document.getElementById('readerModal').classList.contains('hidden'))
    || (document.getElementById('lightbox') && !document.getElementById('lightbox').classList.contains('hidden'))
    || (document.getElementById('app-sidebar') && document.getElementById('app-sidebar').classList.contains('open'))
    || mobileSettingsOpen() || mobilePanelOpen());
  document.body.classList.toggle('scroll-locked', locked);
}
// スクロールロックと「戻るボタンのガード」を、オーバーレイの開閉に合わせて一括再同期。
const _lockWatch = new MutationObserver(() => { syncScrollLock(); reconcileGuard(); syncMobileChrome(); });
_lockWatch.observe(document.body, { childList: true });
for (const id of ['app-sidebar', 'readerModal', 'lightbox', 'optionsPopover', 'readerStrip',
  'mSettings', 'mViewPanel', 'mSyncPanel']) {
  const n = document.getElementById(id);
  if (n) _lockWatch.observe(n, { attributes: true, attributeFilter: ['class'] });
}

// --- Android 戻るボタンで「最前面のオーバーレイを1つだけ閉じる」 -------------
// 方式: 何か開いている間だけダミー履歴(ガード)を1つ積む。端末の戻る=popstate で
// 最前面を1つ閉じ、まだ開いていれば積み直す。全部閉じたら通常のページ戻り。
// プログラム操作(ボタン/Esc)で全部閉じたら、ぶら下がったガードを自前で回収する。
// 既存の history 利用は皆無なので衝突なし。既存の Esc 連鎖・各閉じ処理は不変。
let _navArmed = false;   // ガード(ダミー履歴)を積んでいるか
let _selfPop = false;    // 自前 history.back() による popstate を無視するフラグ

function _shown(id) {   // 要素が存在し hidden でない
  const el = document.getElementById(id);
  return !!(el && !el.classList.contains('hidden'));
}
function _present(id) { return !!document.getElementById(id); }   // 動的生成モーダルは存在=開
function _sidebarOpen() {
  const el = document.getElementById('app-sidebar');
  return !!(el && el.classList.contains('open'));
}
function _readerStripOpen() {
  return _shown('readerModal') && _shown('readerStrip');
}

// いま「戻るで閉じられる」オーバーレイが1つでも開いているか。
function anyOverlayOpen() {
  return _present('appDialog') || _present('bookUploadModal') || _present('cookieModal')
    || _shown('readerModal') || _shown('lightbox')
    || _shown('optionsPopover') || _sidebarOpen()
    || mobileSettingsOpen() || mobilePanelOpen();
}

// 最前面の1層だけ閉じる。閉じたら true、何も開いていなければ false。優先順=最前面から。
function closeTopmostLayer() {
  // 優先順は最前面(z-index高)から。appDialog(9990) は他モーダルの上に重なり得る。
  // cookieModal(z-[70]) / bookUploadModal(z-50) は現状の導線で同時オープンしない前提だが、
  // 仮に共存しても最前面を先に閉じるよう z 順に並べておく。
  if (_present('appDialog')) { cancelActiveDialog(); return true; }
  if (_present('cookieModal')) {
    const c = document.getElementById('cookieCloseBtn');
    if (c) c.click(); else document.getElementById('cookieModal').remove();
    return true;
  }
  if (_present('bookUploadModal')) {
    const b = document.getElementById('bookCancelBtn');
    if (b) b.click(); else document.getElementById('bookUploadModal').remove();
    return true;
  }
  if (_readerStripOpen()) { document.getElementById('readerStrip').classList.add('hidden'); return true; }
  if (_shown('readerModal')) { closeReader(); return true; }
  if (_shown('lightbox')) { closeLightbox(); return true; }
  if (mobilePanelOpen()) { closeMobilePanel(); return true; }
  if (mobileSettingsOpen()) { closeMobileSettings(); return true; }
  if (_shown('optionsPopover')) { document.getElementById('optionsPopover').classList.add('hidden'); return true; }
  if (_sidebarOpen()) { _closeSidebar(); return true; }
  return false;
}

// ガード(ダミー履歴)を開閉状態に同期。べき等 (popstate と observer から重複で呼ばれても安全)。
function reconcileGuard() {
  const open = anyOverlayOpen();
  if (open && !_navArmed) {
    // push 成功後にのみ armed にする。pushState はブラウザのレート制限で throw し得るため、
    // 先にフラグを立てると「ガード未積載なのに armed」になり、後で history.back() が実ページ
    // 履歴を消費してユーザーをアプリ外へ飛ばす。順序でこの desync を防ぐ。
    history.pushState({ fgGuard: 1 }, '');
    _navArmed = true;
  } else if (!open && _navArmed) {
    _navArmed = false;
    _selfPop = true;      // これから起こす back の popstate は無視する
    history.back();       // ぶら下がったガードを1つ回収
  }
}

window.addEventListener('popstate', () => {
  if (_selfPop) { _selfPop = false; return; }   // 自前 back を無視
  _navArmed = false;         // この pop でガードは消費された
  closeTopmostLayer();       // 最前面を1つ閉じる（無ければ何もしない=通常のページ戻り）
  reconcileGuard();          // まだ開いていれば積み直す
});

// --- 画像フェードイン (Phase B) -----------------------------------------
// load イベントはバブルしないが capture フェーズなら document で捕まえられる。
// タイル画像とライトボックス画像だけを対象に .loaded を付け、CSS で opacity 0→1。
// error 時も .loaded を付けて「壊れた画像が永久に透明」になるのを防ぐ。
function _markImgLoaded(e) {
  const t = e.target;
  if (t && t.tagName === 'IMG' && (t.closest('.tile') || t.closest('#lbMedia'))) {
    t.classList.add('loaded');
  }
}
document.addEventListener('load', _markImgLoaded, true);
document.addEventListener('error', _markImgLoaded, true);
