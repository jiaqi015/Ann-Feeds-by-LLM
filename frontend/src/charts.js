import { feedText } from './dom.js';

function chartQuantity(text, funnel) {
  const match = String(text)
    .trim()
    .match(/^(?:大约|约|至少|最多|超过|不足)?\s*([+−-]?\d[\d,]*(?:\.\d+)?)\s*(\D*)$/);
  if (!match) return null;
  const amount = Number(match[1].replace(/,/g, '').replace('−', '-'));
  let unit = match[2]
    .split(/[（(·]/)[0]
    .trim()
    .replace('％', '%')
    .replace(/^万元$/, '万');
  if (funnel && /^(?:组|个|位|次|人|套|户)?$/.test(unit)) unit = '计数';
  return amount >= 0 ? { amount, unit } : null;
}

function chartMetrics(items, funnel) {
  const rows = items.map((item) => {
    const display = item.display ?? item.value;
    return { item, display, quantity: chartQuantity(display, funnel) };
  });
  const counts = new Map();
  for (const { quantity } of rows) {
    if (quantity) counts.set(quantity.unit, (counts.get(quantity.unit) || 0) + 1);
  }
  const groups = [...counts].sort((a, b) => b[1] - a[1]);
  const comparable = groups[0]?.[1] >= 2 && groups[0][1] !== groups[1]?.[1];
  const unit = comparable ? groups[0][0] : null;
  const values = rows.filter((row) => row.quantity?.unit === unit).map((row) => row.quantity.amount);
  const scale = Math.max(unit === '%' ? 100 : 1, ...values);
  return (
    '<div class="c-meters' +
    (comparable ? '' : ' only-values') +
    '">' +
    rows
      .map(({ item, display, quantity }) => {
        const track =
          quantity?.unit === unit
            ? '<span class="c-meter-track" aria-hidden="true"><span class="c-meter-fill' +
              (item.hl ? ' hl' : '') +
              '" style="width:' +
              (quantity.amount / scale) * 100 +
              '%"></span></span>'
            : '';
        return (
          '<div class="c-meter-row' +
          (track ? '' : ' only-value') +
          '"><span class="c-meter-label">' +
          feedText(item.label) +
          '</span>' +
          track +
          '<span class="c-meter-value">' +
          feedText(display) +
          '</span></div>'
        );
      })
      .join('') +
    '</div>'
  );
}

function chartEdgeLabel(label, value) {
  return label ? String(label).replace(/\d[\d,]*(?:\.\d+)?/, String(value)) : String(value);
}

function chartRatio(c) {
  const segments = Array.isArray(c.segments) ? c.segments.filter((it) => Number(it.pct) > 0) : [];
  if (segments.length > 1) {
    const total = segments.reduce((sum, item) => sum + Number(item.pct), 0);
    return (
      '<div class="c-composition">' +
      '<div class="c-composition-track" aria-hidden="true">' +
      segments
        .map((item) => '<span style="width:' + (Number(item.pct) / total) * 100 + '%"></span>')
        .join('') +
      '</div><div class="c-composition-labels">' +
      segments
        .map(
          (item) => '<div><strong>' + feedText(item.pct) + '%</strong><span>' + feedText(item.label) + '</span></div>',
        )
        .join('') +
      '</div></div>'
    );
  }
  const value = String(c.value ?? '');
  const ratio = /^[\d.]+\s*%$/.test(value) && Number.isFinite(Number(c.pct));
  const track = ratio
    ? '<div class="c-meter-track" aria-hidden="true"><span class="c-meter-fill hl" style="width:' +
      Math.min(100, Math.max(0, Number(c.pct))) +
      '%"></span></div>'
    : '';
  return (
    '<div class="c-ratio"><div><strong>' +
    feedText(value) +
    '</strong>' +
    (c.label && !String(c.caption || '').includes(c.label) ? '<span>' + feedText(c.label) + '</span>' : '') +
    '</div>' +
    track +
    '</div>'
  );
}

// Structured, validated facts only. Layout stays local, the writer never supplies HTML.
function ownerFigure(c) {
  const rows = c.items;
  if (c.type === 'quote') return '<blockquote class="buyer-voice">' + feedText(rows[0].display) + '</blockquote>';
  if (c.type === 'week') {
    return (
      '<div class="open-week">' +
      c.sessions
        .map(
          (group, i) =>
            '<div><b>' +
            feedText(rows[i].label) +
            '</b><section>' +
            group
              .map(
                ([day, start, end]) =>
                  '<span>' + feedText(day) + ' <time>' + feedText(start) + ' – ' + feedText(end) + '</time></span>',
              )
              .join('') +
            '</section></div>',
        )
        .join('') +
      '</div>'
    );
  }
  if (c.type === 'gap') {
    const node = (i) =>
      '<div><b>' +
      feedText(c.dates[i].slice(5).replace('-', '.')) +
      '</b><span>' +
      feedText(rows[i].label) +
      '</span></div>';
    return (
      '<div class="handoff">' +
      node(0) +
      '<strong>相隔 ' +
      Number(c.days) +
      ' 天</strong>' +
      node(1) +
      '</div>'
    );
  }
  const icon = (label) => {
    const path = label.includes('床')
      ? 'M6 29V9h32v20M10 16v-4h10v4m4 0v-4h10v4M5 29V17h34v12zm2 0v3m30-3v3'
      : label.includes('桌')
        ? 'M4 12h36v4H4zM7 16v16m30-16v16M14 32v-8h13v8M14 24v-5h13v5M30 16v4h7'
        : 'M5 14h34v14H5zM11 14v6m6-6v4m5-4v6m6-6v4m5-4v6';
    return (
      '<svg aria-hidden="true" viewBox="0 0 44 40" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round"><path d="' +
      path +
      '"/></svg>'
    );
  };
  return (
    '<div class="furniture">' +
    rows
      .map(
        (row) => '<div>' + icon(row.label) + '<span>' + feedText(row.label) + '<b>' + feedText(row.display) + '</b></span></div>',
      )
      .join('') +
    '</div>'
  );
}

export function chartHtml(c) {
  if (!c) return '';
  let body = '';
  if (['week', 'gap', 'room', 'quote'].includes(c.type)) {
    body = ownerFigure(c);
  } else if (c.type === 'bars' || c.type === 'funnel') {
    body = chartMetrics(c.items || c.steps || [], c.type === 'funnel');
  } else if (c.type === 'vs') {
    body =
      '<div class="c-vs">' +
      c.sides
        .map(
          (sd) =>
            '<div class="c-vs-side' +
            (sd.hl ? ' hl' : '') +
            '"><span class="c-vs-k">' +
            feedText(sd.label) +
            '</span>' +
            '<span class="c-vs-v">' +
            feedText(sd.value) +
            '</span>' +
            (sd.sub ? '<span class="c-vs-s">' + feedText(sd.sub) + '</span>' : '') +
            '</div>',
        )
        .join('') +
      '</div>';
  } else if (c.type === 'steps') {
    body =
      '<ol class="c-steps" style="--step-columns:' +
      (c.points.length === 3 ? 3 : Math.min(2, c.points.length)) +
      '">' +
      c.points
        .map(
          (pt, i) =>
            '<li class="c-step' +
            (i === c.points.length - 1 ? ' now' : '') +
            '"><span class="c-step-d">' +
            feedText(pt[0]) +
            '</span><b>' +
            feedText(pt[1]) +
            '</b></li>',
        )
        .join('') +
      '</ol>';
  } else if (c.type === 'spark') {
    const pts = c.points,
      W = 300,
      H = 65,
      pad = 9;
    const high = Math.max(...pts),
      low = Math.min(...pts);
    const range = Math.max(high - low, Math.abs(high) * 0.08, 1);
    const start = (high + low - range) / 2;
    const step = (W - pad * 2) / Math.max(1, pts.length - 1);
    const y = (v) => H - pad - ((v - start) / range) * (H - pad * 2);
    const poly = pts.map((v, i) => pad + i * step + ',' + y(v)).join(' ');
    const lx = pad + (pts.length - 1) * step,
      ly = y(pts[pts.length - 1]);
    body =
      '<svg class="c-spark" viewBox="0 0 300 65" preserveAspectRatio="none" aria-hidden="true">' +
      '<path d="M0 33H300M0 56H300" fill="none" stroke="#e9eef5" vector-effect="non-scaling-stroke"/>' +
      '<polyline points="' +
      poly +
      '" fill="none" stroke="#658fc9" stroke-width="2" vector-effect="non-scaling-stroke"/>' +
      '<circle cx="' +
      lx +
      '" cy="' +
      ly +
      '" r="3" fill="#376dcc"/>' +
      '</svg>' +
      '<div class="c-spark-x"><span>' +
      feedText(c.labels[0]) +
      '</span><span class="c-spark-range">' +
      (low === high ? low : low + '–' + high) +
      '</span><span>' +
      feedText(c.labels[c.labels.length - 1]) +
      '</span></div>';
  } else if (c.type === 'band') {
    const span = c.max - c.min || 1;
    const x = (value) => Math.max(0, Math.min(100, ((value - c.min) / span) * 100)) + '%';
    const stack = new Map();
    const dots = c.dots
      .map((d) => {
        const count = stack.get(d.value) || 0;
        stack.set(d.value, count + 1);
        return (
          '<span class="c-band-dot' +
          (d.mine ? ' mine' : '') +
          '" style="left:' +
          x(d.value) +
          ';bottom:' +
          (6 + count * 6) +
          'px"></span>'
        );
      })
      .join('');
    const height = (Math.max(1, ...stack.values()) + 2) * 6;
    body =
      '<div class="c-band">' +
      (c.me !== undefined && c.meLabel ? '<div class="c-band-focus">' + feedText(c.meLabel) + '</div>' : '') +
      '<div class="c-band-track" aria-hidden="true" style="height:' +
      height +
      'px">' +
      dots +
      (c.me !== undefined ? '<span class="c-band-me" style="left:' + x(c.me) + '"></span>' : '') +
      '</div><div class="c-band-x"><span>' +
      feedText(chartEdgeLabel(c.minLabel, c.min)) +
      '</span><span>' +
      feedText(chartEdgeLabel(c.maxLabel, c.max)) +
      '</span></div></div>';
  } else if (c.type === 'progress') {
    body =
      '<div class="c-prog">' +
      c.items
        .map(
          (it) =>
            '<div class="c-prog-row"><span class="c-prog-dot' +
            (it.done ? ' on' : '') +
            '"></span>' +
            '<span class="c-prog-t">' +
            feedText(it.label) +
            '</span>' +
            (it.value ? '<span class="c-prog-v">' + feedText(it.value) + '</span>' : '') +
            '</div>',
        )
        .join('') +
      '</div>';
  } else if (c.type === 'timeline') {
    body =
      '<div class="c-tl">' +
      c.items
        .map(
          (it) =>
            '<div class="c-tl-row"><span class="c-tl-d">' +
            feedText(it[0]) +
            '</span><span class="c-tl-t">' +
            feedText(it[1]) +
            '</span></div>',
        )
        .join('') +
      '</div>';
  } else if (c.type === 'donut') {
    body = chartRatio(c);
  }
  return (
    '<div class="chart chart-' +
    feedText(c.type) +
    '">' +
    (c.caption ? '<div class="chart-cap">' + feedText(c.caption) + '</div>' : '') +
    body +
    (c.note ? '<div class="chart-note">' + feedText(c.note) + '</div>' : '') +
    '</div>'
  );
}
