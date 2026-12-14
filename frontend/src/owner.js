import { $, esc, toast, flash } from './dom.js';
import { api } from './api.js';

export function createOwner(boot, state, renderFeed) {
  const { posts: POSTS, prefs: PREFS = [] } = boot;
  const home = boot.me || {};
  async function save(request, error) {
    try {
      return await request;
    } catch (failure) {
      toast(failure.status === 409 ? '跟进任务已达上限，已有任务仍可查看和修改。' : error);
      return null;
    }
  }
  function buildDecisionSheet() {
    const lines = ['# 安住 · 卖房决策单', '', '生成时间：' + new Date().toLocaleString('zh-CN'), ''];
    lines.push(
      '## 我家',
      [home.name, home.layout, home.area, home.price, home.unit, home.listed, home.shows]
        .filter(Boolean)
        .join(' · '),
      '',
    );
    lines.push('## 我确认的底线价', state.floorPrice ? state.floorPrice + ' 万（已确认）' : '未确认', '');
    lines.push('## 在盯的任务');
    (state.tasks || []).forEach(function (t, i) {
      lines.push(i + 1 + '. ' + t.title + ' — ' + (t.status || '进行中'));
      if (t.cond) lines.push('   条件：' + t.cond);
      if (t.latest) lines.push('   最新：' + t.latest);
    });
    lines.push('', '## 小安记住的画像');
    (state.profile || []).forEach(function (p) {
      lines.push('- ' + p.label + '：' + p.text + '（' + (p.src || '') + '）');
    });
    lines.push('', '## 今天值得看的 3 条');
    const today = POSTS.filter(function (p) {
      return p.group === 'today';
    }).slice(0, 3);
    today.forEach(function (p) {
      lines.push('- ' + p.title + '（' + (p.kind || '') + '）');
    });
    if (boot.simulated) lines.push('', '> 示例数据仅供演示。');
    return lines.join('\n');
  }

  const taskPlaceholders = [
    '当前状态已记录，有变化我会提醒你。',
    '已开始，我会在变化时提醒你。',
    '我会在下一次数据更新时告诉你。',
    '已创建，明早开始。',
  ];

  let taskRevision = 0;

  async function refreshTasks() {
    const version = taskRevision;
    const data = await api.tasks().catch(() => null);
    if (
      !Array.isArray(data) ||
      version !== taskRevision ||
      JSON.stringify(data) === JSON.stringify(state.tasks)
    )
      return;
    state.tasks = data;
    if (state.screen === 'follow') renderTasks();
  }

  function renderTasks() {
    const list = state.tasks
      .map((t) => {
        const paused = t.status === '已暂停';
        const statusClass = paused ? 'paused' : t.status === '已结束' || t.statusCls === 'done' ? 'done' : '';
        const labels = { waiting_for_baseline: '等待首查', monitoring: '自动跟进' };
        const status = t.status === '进行中' ? labels[t.watch?.phase] || '已记录' : t.status;
        const actions = (t.actions || [])
          .map((a) => {
            const toggle = a.act === 'pause:' + t.id;
            if (toggle && t.status === '已结束') return '';
            const label = toggle ? (paused ? '恢复' : '暂停') : a.label;
            return (
              '<button class="' +
              (toggle ? 'ghost-link' : 'text-link') +
              '" data-act="' +
              esc(a.act) +
              '">' +
              esc(label) +
              '</button>'
            );
          })
          .join('');
        const condition = esc(t.cond || '').replace(/&lt;(\/?b)&gt;/g, '<$1>');
        const hasUpdate = t.latest && !taskPlaceholders.includes(t.latest);
        const updateLabel = boot.sample_updates?.[t.id] === t.latest ? '示例进展' : '进展';
        const time = t.watch?.as_of
          ? '周报 ' + t.watch.as_of
          : t.latestTag === '刚刚创建'
            ? '新建'
            : t.latestTag;
        return (
          '<article class="task" data-id="' +
          esc(t.id) +
          '">' +
          '<div class="t-top"><span class="t-status ' +
          statusClass +
          '">' +
          esc(status || '已记录') +
          '</span>' +
          (time && time !== '新建' ? '<span class="t-time">' + esc(time) + '</span>' : '') +
          (actions ? '<div class="t-actions">' + actions + '</div>' : '') +
          '</div>' +
          '<h3>' +
          esc(t.title) +
          '</h3>' +
          (condition ? '<div class="t-cond">' + condition + '</div>' : '') +
          (hasUpdate
            ? '<div class="t-latest"><span class="tl-tag">' +
              updateLabel +
              '</span>' +
              esc(t.latest) +
              '</div>'
            : '') +
          '</article>'
        );
      })
      .join('');
    $('#taskList').innerHTML = list || '<p class="page-empty">这里还没有跟进任务。</p>';
    $('#taskCount').textContent = state.tasks.length + ' 条记录';
  }

  async function createTask(title, cond) {
    const id =
      't-' + (crypto.randomUUID?.() || Date.now().toString(36) + Math.random().toString(36).slice(2));
    const task = await save(api.createTask({ id, title, cond }), '任务没保存成功，请再试一次');
    if (!task) return false;
    taskRevision += 1;
    state.tasks = [task, ...state.tasks.filter((item) => item.id !== task.id)];
    renderTasks();
    toast('已保存任务');
    return true;
  }

  async function saveTaskStatus(id, status) {
    const saved = await save(api.setTask(id, status), '任务状态没保存成功');
    if (!saved) return false;
    taskRevision++;
    state.tasks = state.tasks.map((task) => (task.id === saved.id ? saved : task));
    renderTasks();
    return true;
  }
  async function saveFloor(price) {
    const saved = await save(api.preferences({ floor: { price } }), '底线价没保存成功');
    if (!saved) return;
    state.floorPrice = saved.floor.price;
    renderMine();
    toast('底线价已确认：' + state.floorPrice + ' 万');
  }
  function renderMine() {
    const floor = state.floorPrice ? '已确认 ' + state.floorPrice + ' 万' : '未确认';
    $('.floor-row').innerHTML =
      '<span id="floorValue">' +
      esc(floor) +
      '</span><button class="page-action" id="editFloor">设定</button>';
    const metrics = [
      ['已挂牌', String(home.listed ?? '—').replace(/^已挂\s*/, '')],
      [
        '近 7 天浏览',
        String(home.views ?? '—')
          .replace(/^近\s*7\s*天\s*/, '')
          .replace(/\s*浏览$/, ' 次'),
      ],
      ['近 7 天带看', String(home.shows ?? '—').replace(/\s*带看$/, ' 组')],
      ['累计带看', home.totalShows ?? '—'],
    ];
    $('#mineHouse').innerHTML =
      '<div class="mh-top"><div><div class="mh-title">' +
      esc(home.name || '我家') +
      (boot.simulated ? '<span class="mh-source">示例房源</span>' : '') +
      '</div>' +
      '<div class="mh-sub">' +
      esc([home.layout, home.area, home.unit].filter(Boolean).join(' · ')) +
      '</div>' +
      '</div>' +
      '<div class="mh-price"><span class="k">挂牌价</span><span class="v">' +
      esc(home.price ?? '—') +
      '</span></div></div>' +
      '<div class="mh-stats">' +
      metrics
        .map(
          ([label, value]) =>
            '<div class="mh-stat"><span>' + label + '</span><b>' + esc(value) + '</b></div>',
        )
        .join('') +
      '</div>';

    $('#profileRows').innerHTML = state.profile
      .map((row, i) => {
        const edited = row.src.indexOf('你改的') === 0;
        return (
          '<div class="prow' +
          (edited ? ' edited' : '') +
          '" data-idx="' +
          i +
          '">' +
          '<div class="p-label">' +
          esc(row.label) +
          '</div>' +
          '<div class="p-text">' +
          esc(row.text) +
          '</div>' +
          '<div class="p-actions"><span class="p-src">' +
          esc(row.src) +
          '</span>' +
          '<button class="ok" data-edit="' +
          i +
          '">修正</button>' +
          '<button data-keep="' +
          i +
          '">这条对</button></div></div>'
        );
      })
      .join('');

    $('#prefs').innerHTML = PREFS.map(
      (p) =>
        '<div class="pref" data-pref="' +
        p.key +
        '"><div class="pf-main"><div class="pf-title">' +
        p.title +
        '</div>' +
        '<div class="pf-sub">' +
        p.sub +
        '</div></div>' +
        '<button class="switch' +
        (state.prefs[p.key] ? ' on' : '') +
        '" data-toggle="' +
        p.key +
        '" role="switch" aria-checked="' +
        Boolean(state.prefs[p.key]) +
        '" aria-label="' +
        p.title +
        '"></button></div>',
    ).join('');
  }

  async function setPref(key, value) {
    const saved = await save(api.preferences({ prefs: { [key]: value } }), '偏好没保存成功，请再试一次');
    if (!saved) return;
    state.prefs = saved.preferences;
    renderMine();
    renderFeed();
    const p = PREFS.find((x) => x.key === key);
    toast(value ? '已开启「' + p.title + '」' : '已关闭「' + p.title + '」');
    flash(document.querySelector('.pref[data-pref="' + key + '"]'));
  }

  function startEditProfile(idx) {
    const row = state.profile[idx];
    const el = document.querySelector('.prow[data-idx="' + idx + '"]');
    if (!el) return;
    el.classList.add('editing');
    el.innerHTML =
      '<div class="p-label"><span>' +
      esc(row.label) +
      '</span><span class="p-src">' +
      esc(row.src) +
      '</span></div>' +
      '<input class="page-input" id="editInput" aria-label="' +
      esc(row.label) +
      '" value="' +
      esc(row.text) +
      '">' +
      '<div class="p-actions"><button class="ok" data-save="' +
      idx +
      '">保存</button><button data-cancel="' +
      idx +
      '">取消</button></div>';
    const input = $('#editInput');
    input.focus();
    input.select();
  }

  async function saveProfile(idx, changes) {
    const original = state.profile[idx];
    if (!original) return;
    const saved = await save(api.editProfile(idx, changes), '画像没保存成功，请再试一次');
    if (!saved) return;
    state.profile[idx] = saved;
    renderMine();
    toast(changes.confirm ? '已确认' : '已保存记忆');
    return true;
  }

  function trackPost(id) {
    const post = POSTS.find((p) => p.id === id);
    if (!post) return;
    const title = '盯住：' + (post.chat ? post.chat.name : post.title);
    let cond = '有新的变化就告诉我';
    if (id === 'visit') {
      cond = '单周带看超过 <b>5 组</b>就告诉我';
    } else if (id === 'price') {
      cond = '再降价就告诉我';
    } else {
      cond = '「' + post.title.slice(0, 18) + (post.title.length > 18 ? '…' : '') + '」有变化就告诉我';
    }
    createTask(title, cond);
  }
  async function submitTask() {
    const input = $('#taskInput');
    const v = input.value.trim();
    if (!v) {
      toast('先写一句想跟进的事');
      input.focus();
      return;
    }
    const submit = $('#taskSubmit');
    if (submit.disabled) return;
    submit.disabled = true;
    if ((await createTask('盯住：' + v, '')) && input.value.trim() === v) input.value = '';
    submit.disabled = false;
  }

  function renderTaskTemplates() {
    const tpls = ['同户型降价就告诉我', '单周带看超过 5 组就提醒我', '我家周报每周一发'];
    $('#taskTpl').innerHTML = tpls
      .map((t) => '<button class="tpl" data-text="' + t + '">' + t + '</button>')
      .join('');
  }

  return {
    buildDecisionSheet,
    renderTasks,
    refreshTasks,
    renderMine,
    createTask,
    saveTaskStatus,
    saveFloor,
    setPref,
    startEditProfile,
    saveProfile,
    trackPost,
    submitTask,
    renderTaskTemplates,
  };
}
