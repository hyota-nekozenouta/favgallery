// ポップオーバー: ⚙ オプションポップオーバー。
// (旧「リスト追加ポップオーバー」は お気に入り★ ワンタップ化に伴い廃止)
import { $ } from 'dom';
import { loadCookieStatus } from 'cookies';

// --- Options popover -----------------------------------------------
$('#optionsBtn').addEventListener('click', (e) => {
  e.stopPropagation();
  // スマホ (767px 以下) は案 C の設定の画面を開く (main.js が受ける)。吹き出しは 2 段目に使う。
  if (window.matchMedia('(max-width: 767px)').matches) {
    document.dispatchEvent(new CustomEvent('fg:open-settings'));
    return;
  }
  const pop = $('#optionsPopover');
  if (!pop.classList.contains('hidden')) { pop.classList.add('hidden'); return; }
  const rect = e.currentTarget.getBoundingClientRect();
  pop.style.top = (rect.bottom + 4 + window.scrollY) + 'px';
  // ビューポートクランプ (Phase 5 スマホ操作性): 右端の ⚙ から開くと
  // 280px 幅のポップオーバーが画面外へはみ出していた
  pop.style.left = Math.max(8, Math.min(rect.left, window.innerWidth - 288)) + 'px';
  pop.classList.remove('hidden');
  loadCookieStatus();
});
document.addEventListener('click', (e) => {
  const pop = $('#optionsPopover');
  if (pop.classList.contains('hidden')) return;
  // スマホの設定の 2 段目として全画面で出している時は「戻る」で閉じる (外のクリックでは閉じない)
  if (pop.dataset.mpanel) return;
  if (pop.contains(e.target) || e.target.id === 'optionsBtn') return;
  pop.classList.add('hidden');
});
