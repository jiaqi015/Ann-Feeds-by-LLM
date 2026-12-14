import { esc, feedCopy, feedText } from './dom.js';
import { chartHtml } from './charts.js';

export function isKeyPost(p) {
  return p.recommendation?.key ?? p.tier === 'hero';
}
function houseCard(p) {
  const h = p.house;
  return (
    '<button class="house-card" data-qid="post:' +
    esc(p.id) +
    ':detail">' +
    '<span class="hc-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">' +
    '<path d="M4 11l8-7 8 7v9a1 1 0 0 1-1 1h-5v-6H10v6H5a1 1 0 0 1-1-1z" stroke-linecap="round" stroke-linejoin="round"/></svg></span>' +
    '<span class="hc-main"><span class="hc-name">' +
    feedText(h.name) +
    (h.status ? ' <span class="hc-badge">' + feedText(h.status) + '</span>' : '') +
    '</span>' +
    '<span class="hc-meta">' +
    feedText(h.meta) +
    '</span></span>' +
    '<span class="hc-price"><b>' +
    feedText(h.price) +
    '</b><small>' +
    feedText(h.unit) +
    '</small></span>' +
    '</button>'
  );
}

export function renderSector(sec) {
  return (
    '<div class="sector-hero"><h3>' +
    feedText(sec.head) +
    '</h3><p>' +
    feedText(sec.sub) +
    '</p></div>' +
    '<div class="sector-stats">' +
    sec.stats
      .map(
        (x) =>
          '<div class="sec-stat"><span class="sv">' +
          feedText(x[1]) +
          '</span><span class="sk">' +
          feedText(x[0]) +
          '</span></div>',
      )
      .join('') +
    '</div>' +
    '<section class="sector-block"><h4>这几年怎么变的</h4><ol class="sector-tl">' +
    sec.roadmap
      .map((x) => '<li><span class="tl-k">' + feedText(x[0]) + '</span><span class="tl-t">' + feedText(x[1]) + '</span></li>')
      .join('') +
    '</ol></section>' +
    '<section class="sector-block"><h4>对你家意味着什么</h4><p>' +
    feedText(sec.meaning) +
    '</p></section>' +
    '<section class="sector-block warn"><h4>要注意</h4><p>' +
    feedText(sec.risk) +
    '</p></section>' +
    '<section class="sector-block"><h4>可以做什么</h4><ol class="sector-do">' +
    sec.actions.map((x) => '<li>' + feedText(x) + '</li>').join('') +
    '</ol></section>' +
    '<div class="link-row sector-links">' +
    sec.chips.map((c) => '<button data-qid="' + feedText(c.qid) + '">' + feedText(c.label) + '</button>').join('') +
    '</div>' +
    '<p class="sector-src">' +
    feedText(sec.source) +
    '</p>'
  );
}

function renderPostPhoto(post, photo) {
  const illustration = post.illustration;
  if (illustration && /^ai-[a-f0-9]{64}\.jpg$/.test(illustration.file)) {
    const labels =
      illustration.labels?.length === 2
        ? illustration.labels.map((text) => '<span>' + esc(text) + '</span>').join('')
        : '';
    return (
      '<figure class="post-photo teaching"><img src="assets/feed-photos/' +
      illustration.file +
      '" alt="' +
      esc(illustration.alt) +
      '" width="800" height="533" loading="lazy" fetchpriority="low" decoding="async">' +
      '<span class="photo-source">AI 示意</span>' +
      '<figcaption>' +
      (labels || '<span>' + esc(illustration.caption) + '</span>') +
      '</figcaption></figure>'
    );
  }

  if (!photo || !/^[\w.-]+\.(?:webp|jpg|jpeg|png)$/i.test(photo.file)) return '';
  const captions = photo.captions
    ? '<figcaption>' +
      photo.captions.map((text) => '<span>' + esc(text) + '</span>').join('') +
      '</figcaption>'
    : '';
  return (
    '<figure class="post-photo"><img src="assets/feed-photos/' +
    photo.file +
    '" alt="' +
    esc(photo.alt) +
    '" loading="lazy" decoding="async">' +
    captions +
    '</figure>'
  );
}

function postHeading(title, compact) {
  return '<h3 class="post-title" title="' + feedText(title) + '">' + (compact ? esc(compact) : feedCopy(title)) + '</h3>';
}

// 部分旧稿把同一份清单既写在导语又画在进度图里。保留完整条目和状态。
function checklistLead(p) {
  if (p.chart?.type !== 'progress' || !p.lead.startsWith('①') || /[<>]/.test(p.lead)) return '';
  const labels = p.lead
    .split(/[①-⑩]/)
    .slice(1)
    .map((s) => s.trim().replace(/。$/, ''));
  if (labels.length !== p.chart.items.length || labels.some((s) => !s)) return '';
  const items = p.chart.items.map((item, i) => ({ ...item, label: labels[i] }));
  return chartHtml({ ...p.chart, caption: '', items });
}

export function renderPost(p, view, read, chatAvailable) {
  const edited = !!p.brief_visual || p.meta?.format_version === 'decision-feed-v1';
  const checklist = edited || !view.checklist ? '' : checklistLead(p);
  if (checklist && view.analysis) p = { ...p, analysis: view.analysis, why: view.why };
  const readCls = read ? ' read' : '';
  const actions = (p.q || [])
    .slice(0, 2)
    .map((a, i) => {
      const attr = a.act ? ' data-act="' + esc(a.act) + '"' : ' data-qid="' + esc(a.qid) + '"';
      const canAsk = chatAvailable && !a.ask && a.qid === 'post:' + p.id + ':compare';
      const label = canAsk && a.label === '和我家比' && view.question ? esc(view.question) : feedText(a.label);
      return '<button class="act' + (i === 0 ? ' primary' : '') + '"' + attr + '>' + label + '</button>';
    })
    .join('');
  if (edited) {
    // Markdown and HTML never come from the writer. The server formats an optional focus span.
    const kind = p.kind.replace(/^虚构演练 · /, '');
    const photo = p.brief_visual === 'photo' || p.illustration ? renderPostPhoto(p, view.photo) : '';
    return (
      '<article class="post ' +
      (p.tier === 'hero' ? 'hero' : 'brief') +
      readCls +
      '" data-id="' +
      esc(p.id) +
      '">' +
      '<div class="post-meta"><span>' +
      feedText(p.time) +
      '</span><span class="pm-kind">' +
      feedText(kind) +
      '</span></div>' +
      postHeading(p.title, view.heading) +
      '<p class="post-lead">' +
      feedCopy(p.lead) +
      '</p>' +
      (p.analysis ? '<p class="post-analysis">' + feedCopy(p.analysis) + '</p>' : '') +
      (photo || chartHtml(p.chart)) +
      (p.house ? houseCard(p) : '') +
      '<div class="actions-row">' +
      actions +
      '</div></article>'
    );
  }
  const agent = p.meta?.prov === 'codex+evidence-review';
  const simulated = p.meta?.source_mode === 'simulated';
  const kind = simulated ? p.kind.replace(/^虚构演练 · /, '') : p.kind;
  const meta =
    '<div class="post-meta"><span>' +
    feedText(p.time) +
    '</span><span class="pm-kind">' +
    feedText(kind) +
    '</span>' +
    (simulated ? '<span class="post-sim">模拟</span>' : '') +
    '</div>';
  const photo = renderPostPhoto(p, view.photo);
  const figure = photo || (checklist ? '' : chartHtml(p.chart));
  const title = postHeading(p.title, view.heading);
  const body =
    (checklist || '<p class="post-lead">' + feedCopy(p.lead) + (agent && p.analysis ? feedCopy(p.analysis) : '') + '</p>') +
    (!agent && p.analysis ? '<p class="post-analysis">' + feedCopy(p.analysis) + '</p>' : '') +
    (!agent && p.why ? '<p class="post-why">' + feedCopy(p.why) + '</p>' : '');
  return (
    '<article class="post ' +
    (isKeyPost(p) ? 'hero' : 'brief') +
    readCls +
    '" data-id="' +
    esc(p.id) +
    '">' +
    meta +
    title +
    body +
    figure +
    (p.house ? houseCard(p) : '') +
    '<div class="actions-row">' +
    actions +
    '</div></article>'
  );
}
