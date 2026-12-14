const $ = (sel, root) => (root || document).querySelector(sel);
const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}
// The feed may already contain entities produced by Python html.escape.
// Only literal, attribute-free bold pairs in editorial copy become markup.
export function feedText(value) {
  return esc(value ?? '').replace(/&amp;(amp|lt|gt|quot|#x27);/g, '&$1;');
}

export function feedCopy(value) {
  return String(value ?? '').split(/(<b>[^<>]*<\/b>)/g).map((part, i) =>
    i % 2 ? '<b>' + feedText(part.slice(3, -4)) + '</b>' : feedText(part),
  ).join('');
}
let toastTimer = null;
function toast(msg) {
  const el = $('#toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2200);
}
function flash(el) {
  if (!el) return;
  el.classList.remove('flash');
  void el.offsetWidth;
  el.classList.add('flash');
  setTimeout(() => el.classList.remove('flash'), 1100);
}
export { $, $$, esc, toast, flash };
