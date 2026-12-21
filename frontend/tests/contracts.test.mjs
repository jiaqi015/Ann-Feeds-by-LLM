import test from 'node:test';
import assert from 'node:assert/strict';
import { createOwner } from '../src/owner.js';
import { api, bootstrap, conversation } from '../src/api.js';
import { chartHtml } from '../src/charts.js';
import { renderPost, renderSector } from '../src/cards.js';

test('initial data and API fallback use the same contract', async (t) => {
  const data = { posts: [{ id: 'one' }], tasks: [{ id: 'saved' }] };
  const fetch = t.mock.method(globalThis, 'fetch', async (path) => {
    assert.equal(path, 'api/bootstrap');
    return Response.json(data);
  });
  assert.deepEqual(await bootstrap(JSON.stringify(data)), data);
  assert.equal(fetch.mock.calls.length, 0);
  assert.deepEqual(await bootstrap('null'), data);
  await assert.rejects(bootstrap('{}'), /invalid bootstrap/);
});

test('two-part chat keeps Chinese text split across network chunks and the original post', async (t) => {
  const body = { post_id: 'p9', text: '哪种安排更合适？', history: [] };
  const messages = [
    { type: 'activity', phase: 'analyze' },
    { type: 'delta', part: 'opening', text: '先排周六。' },
    { type: 'delta', part: 'detail', text: '周日时间还没确认。' },
    { type: 'answer', data: { ok: true } },
  ];
  const bytes = new TextEncoder().encode(messages.map((e) => JSON.stringify(e) + '\n').join(''));
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, 'api/conversation/stream');
    assert.deepEqual(JSON.parse(options.body), body);
    return new Response(
      new ReadableStream({
        start(controller) {
          for (let i = 0; i < bytes.length; i += 2) controller.enqueue(bytes.slice(i, i + 2));
          controller.close();
        },
      }),
    );
  });
  const seen = [];
  const result = await conversation(
    body,
    undefined,
    (text, part) => seen.push([part, text]),
    (phase) => seen.push(phase),
  );
  assert.deepEqual(result, { ok: true });
  assert.deepEqual(seen, ['analyze', ['opening', '先排周六。'], ['detail', '周日时间还没确认。']]);
});

test('incomplete stream cannot be acknowledged as an answer', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => new Response('{"type":"delta","text":"一段"}\n'));
  await assert.rejects(
    conversation(
      {},
      undefined,
      () => {},
      () => {},
    ),
    /incomplete answer/,
  );
});

test('legacy headings and question labels do not edit the source record', () => {
  const post = Object.freeze({
    id: 'p',
    title: '较长的原始标题',
    kind: '复看',
    time: '09:00',
    tier: 'hero',
    q: [{ label: '和我家比', qid: 'post:p:compare' }],
    lead: '今天有人复看',
  });
  const view = { heading: '短标题', question: '我家怎么安排复看' };
  const html = renderPost(post, view, true, true);
  assert.match(html, /title="较长的原始标题">短标题</);
  assert.match(html, /data-qid="post:p:compare">我家怎么安排复看/);
  assert.match(renderPost(post, view, false, false), />和我家比</);
});

test('the card format controls layout across model providers and legacy cards stay inline', () => {
  const card = {
    id: 'one', kind: '带看', title: '入口调整', lead: '北门计划封闭。', analysis: '先确认集合点。',
    tier: 'brief', time: '10:00', q: [],
  };
  const render = (meta) => renderPost({ ...card, meta }, {}, false, false);
  const original = render({ prov: 'codex+evidence-review' });
  assert.match(original, /北门计划封闭。先确认集合点。/);
  const format_version = 'decision-feed-v1';
  const current = render({ prov: 'evidence-review', format_version });
  assert.match(current, /class="post-analysis">先确认集合点。/);
  assert.equal(current, render({ prov: 'codex+evidence-review', format_version }));
  assert.match(render({}), /class="post-analysis">先确认集合点。/);
  assert.doesNotMatch(render({}), /<details|<summary/);
});

test('feed text and relevance stay visible without a disclosure control', () => {
  for (const tier of ['brief', 'hero']) {
    const post = {
      id: 'service', kind: '养老驿站', title: '街道养老驿站开了', tier,
      lead: '提供助餐。', analysis: '向街道核实。', why: '就近咨询。', time: '11-29', q: [],
    };
    const html = renderPost(post, {}, false, false);
    assert.match(html, /提供助餐。<\/p><p class="post-analysis">向街道核实。<\/p><p class="post-why">就近咨询。/);
    assert.doesNotMatch(html, /<details|<summary/);
  }
});

test('only complete repeated statements disappear, even across bold markup', () => {
  const card = Object.freeze({
    id: 'repeat', title: '如何安排', lead: '先核实时间。', kind: '带看',
    analysis: '先问<b>经纪人</b>：下午有空吗？', why: '先问经纪人。', time: '11:00',
  });
  const show = (patch) => renderPost({ ...card, ...patch }, {}, false, true);
  assert.doesNotMatch(show({}), /post-why/);
  assert.match(show({ why: '先问经纪人能否改期。' }), /post-why/);
  assert.match(show({ analysis: '不用先问经纪人。' }), /post-why/);
  assert.match(show({ analysis: '不要这样说：先问经纪人。' }), /post-why/);
  assert.doesNotMatch(show({ analysis: '<b>先核实时间</b>。' }), /post-analysis/);
  assert.equal(card.why, '先问经纪人。');
});

test('a legacy clarification only changes display text, preserving actions and simulation labels', () => {
  const card = Object.freeze({
    id: 'example', title: '成交变化', lead: '均价持平。', analysis: '旧判断', why: '旧说明',
    kind: '虚构演练 · 成交', q: [{ qid: 'post:example:detail', label: '怎么判断' }],
  });
  const view = { clarification: { analysis: '先对比同类房。', why: '' } };
  const html = renderPost(card, view, false, true);
  assert.match(html, /先对比同类房/);
  assert.doesNotMatch(html, /旧判断|旧说明|post-why/);
  assert.match(html, /data-qid="post:example:detail">怎么判断/);
  const current = renderPost({ ...card, meta: { format_version: 'decision-feed-v1' } }, view, false, true);
  assert.match(current, /post-sim">模拟/);
  assert.match(current, /旧判断/);
  assert.equal(card.analysis, '旧判断');
});

test('only paired editorial bold survives, with no double escaping of stored entities', () => {
  const raw = '<em title="sample">demo</em>';
  const post = {
    id: 'entry" sample="test', time: raw, title: raw, kind: raw, lead: '<b>重点 &amp; 详情</b>' + raw,
    analysis: '<b class="extra">text</b>', why: raw, tier: 'brief',
    house: { name: raw, meta: raw, price: raw, unit: raw, status: raw },
    q: [{ qid: raw, label: raw }],
  };
  for (const meta of [{}, { format_version: 'decision-feed-v1' }]) {
    const html = renderPost({ ...post, meta }, {}, false, true);
    assert.match(html, /<b>重点 &amp; 详情<\/b>/);
    assert.doesNotMatch(html, /<em|<b class="extra"| sample="test"|&amp;amp;/);
    assert.match(html, /&lt;em/);
  }
  for (const chart of [
    { type: 'vs', sides: [{ label: raw, value: raw, sub: raw }] },
    { type: 'progress', items: [{ label: raw, value: raw }] },
    { type: 'quote', items: [{ display: raw }] },
    { type: 'timeline', items: [[raw, raw]] },
    { type: 'steps', points: [[raw, raw]] },
    { type: 'spark', points: [1, 2], labels: [raw, raw] },
  ]) {
    assert.doesNotMatch(chartHtml({ ...chart, caption: raw, note: raw }), /<em/);
  }
});


test('sector details escape both text and question identifiers', () => {
  const raw = '<em title="demo">test</em>';
  const html = renderSector({
    head: raw, sub: raw, meaning: raw, risk: raw, source: raw,
    stats: [[raw, raw]], roadmap: [[raw, raw]], actions: [raw],
    chips: [{ qid: raw, label: raw }],
  });
  assert.doesNotMatch(html, /<em|title="demo"/);
  assert.equal(html.match(/&lt;em/g).length, 12);
});

test('late task polls cannot overwrite the newer list', async (t) => {
  const pending = [];
  t.mock.method(api, 'tasks', () => new Promise((resolve) => pending.push(resolve)));
  const state = { screen: 'feed', tasks: [] };
  const owner = createOwner({}, state);
  const first = owner.refreshTasks();
  const second = owner.refreshTasks();
  const fresh = [{ id: 'one', status: '已暂停' }];
  pending[1](fresh);
  await second;
  pending[0]([{ id: 'one', status: '进行中' }]);
  await first;
  assert.deepEqual(state.tasks, fresh);
});

test('primary questions keep their text and stay distinct from task actions', () => {
  const question = { label: '这算买家嫌吵吗', qid: 'post:noise:detail' };
  const track = { label: '跟进', act: 'track:noise' };
  const render = (q) => renderPost({ id: 'noise', title: '关窗', tier: 'brief', q }, {}, false, false);
  assert.match(render([question, track]), /class="act primary" data-qid="post:noise:detail">这算买家嫌吵吗<\/button>/);
  assert.match(render([track, question]), /class="act primary" data-act="track:noise">跟进<\/button>/);
});
