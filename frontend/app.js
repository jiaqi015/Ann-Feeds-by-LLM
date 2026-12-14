import { $, $$, esc, toast, flash } from './src/dom.js';
import { api, bootstrap } from './src/api.js';
import { createFeed } from './src/feed.js';
import { createChat } from './src/chat.js';
import { createOwner } from './src/owner.js';
import { bindComposer } from './src/composer.js';
import { bindGuide } from './src/guide.js';

function start(boot) {
  const SECTORS = boot.sectors || {};
  const POSTS = boot.posts;
  const state = {
    screen: 'feed',
    prefs: { ...boot.preferences },
    tasks: boot.tasks || [],
    profile: [...(boot.profile || [])],
    chat: { postId: '', thread: [], history: [] },
    houseFilter: null,
    readIds: [...new Set(boot.reads || [])],
    floorPrice: Number(boot.floor?.price) || null,
    step: -1,
  };
  const feed = createFeed(boot, state);
  const { renderFeed, syncFeedHeader } = feed;
  const chat = createChat(boot, state, showScreen, feed.markRead);
  const {
    renderChatLanding,
    scrollChat,
    openConversation,
    sendFreeQuery,
    showCite,
    showAiSummary,
  } = chat;
  const owner = createOwner(boot, state, renderFeed);
  const {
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
  } = owner;
  bindComposer(state, { sendFreeQuery, saveProfile, saveTaskStatus, submitTask });
  const { renderGuide, setStep } = bindGuide({ showScreen, openConversation, state });
  /* ==================== 屏幕 ==================== */
  function showScreen(name) {
    if (name === 'chat' && !state.chat.thread.length) renderChatLanding();
    state.screen = name;
    $('.device').dataset.view = name;
    $$('.screen').forEach((s) => s.classList.toggle('active', s.dataset.screen === name));
    const nav = $('.tabbar');
    const section = name === 'sector' ? 'feed' : name;
    nav.dataset.current = section;
    $$('.tab', nav).forEach((tab) => {
      const active = tab.dataset.tab === section;
      tab.classList.toggle('active', active);
      tab.setAttribute('aria-current', active ? 'page' : 'false');
    });
    const date = boot.as_of?.slice(5, 16).replace('T', ' ');
    $('#composerNote').textContent =
      name === 'feed' ? '内容由 AI 整理' + (date ? ' · 数据截至 ' + date : '') : '';
    const pageActivity = { mine: '在看我家资料', follow: '在看跟进任务', sector: '在看板块动态' };
    $('#pageActivity').textContent =
      pageActivity[name] || (boot.pool_size ? '在关注 ' + boot.pool_size + ' 套房' : '在关注相似房');
    syncFeedHeader();
    if (name === 'follow') {
      renderTasks();
      refreshTasks();
    }
    if (name === 'mine') renderMine();
    if (name === 'chat') scrollChat();
  }
  function goFeed(flashId) {
    showScreen('feed');
    if (flashId) {
      const el = document.querySelector('.post[data-id="' + flashId + '"]');
      if (el) flash(el);
    }
  }

  /* ==================== 动作 ==================== */

  function openSector(id) {
    const sec = SECTORS[id];
    if (!sec) {
      toast('这个板块还在准备中');
      return;
    }
    $('#sectorKicker').textContent = '板块 · ' + sec.kind;
    $('#sectorTitle').textContent = sec.title;
    $('#sectorTag').textContent = sec.tag || '';
    $('#sectorBody').innerHTML =
      '<div class="sector-hero"><h3>' +
      sec.head +
      '</h3><p>' +
      sec.sub +
      '</p></div>' +
      '<div class="sector-stats">' +
      sec.stats
        .map(
          (x) =>
            '<div class="sec-stat"><span class="sv">' +
            x[1] +
            '</span><span class="sk">' +
            x[0] +
            '</span></div>',
        )
        .join('') +
      '</div>' +
      '<section class="sector-block"><h4>这几年怎么变的</h4><ol class="sector-tl">' +
      sec.roadmap
        .map((x) => '<li><span class="tl-k">' + x[0] + '</span><span class="tl-t">' + x[1] + '</span></li>')
        .join('') +
      '</ol></section>' +
      '<section class="sector-block"><h4>对你家意味着什么</h4><p>' +
      sec.meaning +
      '</p></section>' +
      '<section class="sector-block warn"><h4>要注意</h4><p>' +
      sec.risk +
      '</p></section>' +
      '<section class="sector-block"><h4>可以做什么</h4><ol class="sector-do">' +
      sec.actions.map((x) => '<li>' + x + '</li>').join('') +
      '</ol></section>' +
      '<div class="link-row sector-links">' +
      sec.chips.map((c) => '<button data-qid="' + c.qid + '">' + c.label + '</button>').join('') +
      '</div>' +
      '<p class="sector-src">' +
      sec.source +
      '</p>';
    showScreen('sector');
    const screen = $('.screen[data-screen="sector"]');
    if (screen) screen.scrollTop = 0;
  }

  async function handleAct(act) {
    if (!act) return;
    if (act.indexOf('sector:') === 0) {
      openSector(act.slice(7));
      return;
    }
    if (act.indexOf('go:') === 0) {
      const target = act.slice(3);
      if (target === 'follow') showScreen('follow');
      else if (target === 'mine') showScreen('mine');
      else if (target === 'feed') goFeed();
      return;
    }
    if (act.indexOf('chat:') === 0) {
      const map = { visit: 'post:visit:detail', analyze: 'analyze:visit', open: 'post:open:detail' };
      openConversation(map[act.slice(5)] || 'analyze:visit');
      return;
    }
    if (act.indexOf('track:') === 0) {
      const id = act.slice(6);
      if (id === 'digest') {
        createTask('关注房价格变化日报', '每天 09:00 把调价整理成一条动态');
        return;
      }
      const post = POSTS.find((x) => x.id === id);
      if (post) {
        trackPost(id);
        return;
      }
      return;
    }
    if (act === 'watch:openhouse-weekly') {
      if (await createTask('跟进开放日公开周报', '开放日周报更新后在任务页提醒我')) showScreen('follow');
      return;
    }
    if (act === 'ask:openhouse-weekly') {
      sendFreeQuery('开放日公开周报最近更新了什么？');
      return;
    }
    if (act === 'unfold') {
      setPref('foldBrief', false);
      return;
    }
    if (act === 'noop') {
      toast('演示里先不展开这个入口');
      return;
    }
    if (act.indexOf('pause:') === 0) {
      const id = act.slice(6);
      const t = state.tasks.find((x) => x.id === id);
      if (!t) return;
      const status = t.status === '已暂停' ? '进行中' : '已暂停';
      if (!(await saveTaskStatus(id, status))) return;
      toast(status === '已暂停' ? '已暂停任务' : '已恢复任务');
      return;
    }
  }

  document.addEventListener('click', async function (e) {
    if (!(e.target instanceof Element)) return;
    const t = e.target.closest('button');
    if (!t) return;
    if (feed.filter(t)) return;
    if (t.dataset.summary !== undefined || t.id === 'regenBtn') {
      showAiSummary();
      return;
    }
    if (t.dataset.tab) {
      showScreen(t.dataset.tab);
      return;
    }
    if (t.dataset.go) {
      showScreen(t.dataset.go);
      return;
    }
    if (t.dataset.back) {
      showScreen(t.dataset.back);
      return;
    }
    if (t.dataset.sector) {
      openSector(t.dataset.sector);
      return;
    }
    if (t.dataset.ask) {
      sendFreeQuery(t.dataset.ask);
      return;
    }
    if (t.hasAttribute('data-retry-chat')) {
      chat.retry();
      return;
    }
    if (t.dataset.cite) {
      showCite(t.dataset.cite);
      return;
    }
    if (t.dataset.qid !== undefined) {
      openConversation(
        t.dataset.qid,
        t.matches('.act, .s-chip') ? t.textContent.trim() : '',
        t.closest('.post')?.getAttribute('data-id'),
      );
      return;
    }
    if (t.dataset.act) {
      handleAct(t.dataset.act);
      return;
    }
    if (t.dataset.toggle) {
      setPref(t.dataset.toggle, !state.prefs[t.dataset.toggle]);
      return;
    }

    if (t.dataset.edit) {
      startEditProfile(Number(t.dataset.edit));
      return;
    }
    if (t.dataset.keep) {
      saveProfile(Number(t.dataset.keep), { confirm: true });
      return;
    }
    if (t.dataset.cancel) {
      renderMine();
      return;
    }
    if (t.dataset.save) {
      const idx = Number(t.dataset.save);
      const val = $('#editInput');
      if (val && val.value.trim()) {
        saveProfile(idx, { text: val.value.trim() });
      }
      return;
    }

    if (t.id === 'taskSubmit') {
      submitTask();
      return;
    }
    if (t.id === 'editFloor') {
      const row = document.querySelector('.floor-row');
      if (!row) return;
      row.innerHTML =
        '<input class="page-input" id="floorInput" aria-label="底线价，单位万" inputmode="decimal" ' +
        'placeholder="例如 520（单位 万）" value="' +
        esc(state.floorPrice || '') +
        '">' +
        ' <button class="page-action" id="floorSave">保存</button> <button class="page-action" id="floorCancel">取消</button>';
      const inp = $('#floorInput');
      if (inp) {
        inp.focus();
        inp.select();
      }
      return;
    }
    if (t.id === 'floorSave') {
      const inp = $('#floorInput');
      const v = inp ? Number(inp.value) : NaN;
      if (!v || v < 100 || v > 5000) {
        toast('填一个 100–5000 之间的数（单位：万）');
        return;
      }
      await saveFloor(v);
      return;
    }
    if (t.id === 'floorCancel') {
      renderMine();
      return;
    }
    if (t.id === 'exportBtn') {
      const md = buildDecisionSheet();
      const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = '安住-决策单-' + new Date().toISOString().slice(0, 10) + '.md';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
      toast('决策单已导出（Markdown）');
      return;
    }
    if (t.id === 'editProfile') {
      $('#profileRows [data-edit]')?.focus();
      return;
    }
    if (t.id === 'prevStep') {
      setStep(state.step - 1);
      return;
    }
    if (t.id === 'nextStep') {
      setStep(state.step + 1);
      return;
    }
    if (t.id === 'resetDemo') {
      resetDemo();
      return;
    }
    if (t.classList.contains('tpl')) {
      $('#taskInput').value = t.dataset.text || '';
      $('#taskInput').focus();
    }
  });

  function resetDemo() {
    state.prefs = { ...boot.preferences };
    state.houseFilter = null;
    state.step = -1;
    chat.resetChat();
    renderFeed();
    renderTasks();
    renderMine();
    renderGuide();
    showScreen('feed');
    toast('已重置演示');
  }

  feed.mount();
  renderTasks();
  renderMine();
  renderTaskTemplates();
  setInterval(() => {
    if (state.screen === 'follow') refreshTasks();
  }, 15000);
  showScreen('feed');
  if (/[?&]guide=1/.test(location.search)) {
    document.querySelector('.guide').classList.add('show');
  }
}

export async function load() {
  const feed = $('#feed');
  const panel = $('#feedLoad');
  const retry = $('#feedLoadRetry');
  const skeleton = panel.querySelector('.feed-skeleton');
  const status = panel.querySelector('p');
  retry.onclick = load;
  panel.hidden = false;
  retry.hidden = true;
  skeleton.hidden = false;
  status.textContent = '小安在整理动态';
  feed.setAttribute('aria-busy', 'true');
  try {
    const seed = $('#feed-seed');
    const boot = await bootstrap(seed.textContent);
    start(boot);
    seed.remove();
    panel.hidden = true;
    const motion = $('.working-portrait source[data-srcset]');
    if (motion)
      setTimeout(() => {
        motion.srcset = motion.dataset.srcset;
      }, 550);
  } catch (error) {
    status.textContent = '动态暂时没加载出来';
    skeleton.hidden = true;
    retry.hidden = false;
    console.error('bootstrap failed', error);
  } finally {
    feed.removeAttribute('aria-busy');
  }
}
