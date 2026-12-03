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
(function() {
  const sidebar   = document.getElementById('app-sidebar');
  const overlay   = document.getElementById('sidebar-overlay');
  const hamburger = document.getElementById('hamburger-btn');
  function openSidebar()  { sidebar.classList.add('open');    overlay.classList.add('active'); }
  function closeSidebar() { sidebar.classList.remove('open'); overlay.classList.remove('active'); }
  _closeSidebar = closeSidebar;
  hamburger.addEventListener('click', () =>
    sidebar.classList.contains('open') ? closeSidebar() : openSidebar()
  );
  overlay.addEventListener('click', closeSidebar);
  sidebar.addEventListener('click', (e) => {
    if (window.innerWidth < 768 && e.target.closest('[data-author], [data-tag], .list-btn'))
      closeSidebar();
  });
})();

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
    || (document.getElementById('app-sidebar') && document.getElementById('app-sidebar').classList.contains('open')));
  document.body.classList.toggle('scroll-locked', locked);
}
// スクロールロックと「戻るボタンのガード」を、オーバーレイの開閉に合わせて一括再同期。
const _lockWatch = new MutationObserver(() => { syncScrollLock(); reconcileGuard(); });
_lockWatch.observe(document.body, { childList: true });
for (const id of ['app-sidebar', 'readerModal', 'lightbox', 'optionsPopover', 'readerStrip']) {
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
    || _shown('optionsPopover') || _sidebarOpen();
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
