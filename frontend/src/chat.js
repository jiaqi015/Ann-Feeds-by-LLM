import { $, esc, toast } from './dom.js';
import { conversation } from './api.js';
import { isKeyPost } from './cards.js';

export function createChat(boot, state, showScreen, markRead) {
  const POSTS = boot.posts;
  const ChatAPI = {
    reqId: 0,
    ctrl: null,
    sources: {},
    begin() {
      this.reqId += 1;
      if (this.ctrl) {
        try {
          this.ctrl.abort();
        } catch (e) {}
      }
      this.ctrl = new AbortController();
      return this.reqId;
    },
    alive(id) {
      return id === this.reqId;
    },
    remember(d, question, postId) {
      (d.sources || []).forEach(function (s) {
        ChatAPI.sources[s.id] = s;
      });
      state.chat.history = state.chat.history || [];
      state.chat.history.push({ role: 'user', text: question, post_id: postId });
      state.chat.history.push({
        role: 'assistant',
        text: plainOf(d.steps),
        source_ids: (d.sources || []).map((source) => source.id).slice(0, 5),
      });
      state.chat.history = state.chat.history.slice(-(boot.chat?.history || 12));
    },
  };

  function plainOf(steps) {
    const body = document.createElement('template');
    body.innerHTML = (steps || []).join(' ');
    body.content.querySelectorAll('.cite').forEach((node) => node.remove());
    return body.content.textContent.replace(/\s+/g, ' ').trim().slice(0, 500);
  }

  function fmtValue(v) {
    if (v === null || v === undefined) return '';
    if (Array.isArray(v)) return v.join('、');
    if (typeof v === 'object')
      return Object.keys(v)
        .map(function (k) {
          return k + '=' + v[k];
        })
        .join('、');
    return String(v);
  }

  function showCite(cid) {
    const s = ChatAPI.sources[cid];
    if (!s) {
      toast('这条来源已经翻篇了');
      return;
    }
    if (s.type === 'post') {
      const el = $('.post[data-id="' + s.key + '"]');
      if (!el) {
        toast('这条动态被当前筛选收起了');
        return;
      }
      showScreen('feed');
      const sc = document.querySelector('.screen[data-screen="feed"]');
      if (sc) sc.scrollTop = el.offsetTop - parseFloat(getComputedStyle(sc).scrollPaddingTop);
      el.classList.add('flash');
      setTimeout(function () {
        el.classList.remove('flash');
      }, 1600);
      return;
    }
    toast(s.label + '：' + fmtValue(s.value) + '（' + (s.source || '') + ' · ' + (s.as_of || '') + '）');
  }

  async function askApi(question, opts) {
    opts = opts || {};
    const q = String(question || '').trim();
    if (!q) return;
    const postId = opts.postId || '';
    state.chat.postId = postId;
    const id = ChatAPI.begin();
    $('#chatAnnouncement').textContent = '';
    const ctrl = ChatAPI.ctrl;
    const timer = setTimeout(() => ctrl.abort(), 85000);
    const { signal } = ctrl;
    showScreen('chat');
    $('#chatSuggest').innerHTML = '';
    setChatActivity(q, true);
    const previous = state.chat.thread.filter((message) => !message.typing);
    const turn = previous.concat({ role: 'me', html: esc(q) });
    const pending = { role: 'ai', html: '', typing: true };
    const screen = $('.screen[data-screen="chat"]');
    const thinkingDots = '<span class="typing" aria-hidden="true"><i></i><i></i><i></i></span>';
    let opening = '';
    let draft = '';
    let waiting = true;
    pending.html = pendingMarkup();
    state.chat.thread = turn.concat(pending);
    renderThread();
    scrollChat();

    function nearLatest() {
      return screen.scrollHeight - screen.scrollTop - screen.clientHeight < 52;
    }

    function pendingMarkup() {
      return (
        '<p class="chat-stream-lead"' +
        (opening ? '' : ' hidden') +
        '>' +
        esc(opening) +
        '</p>' +
        '<div class="chat-stream-text"' +
        (draft ? '' : ' hidden') +
        '>' +
        esc(draft) +
        '</div>' +
        '<div class="chat-thinking" role="status"' +
        (waiting ? '' : ' hidden') +
        '>思考中' +
        thinkingDots +
        '</div>'
      );
    }

    function paintPending() {
      const follow = nearLatest();
      pending.html = pendingMarkup();
      const bubble = $('#chatThread .msg.ai:last-child .bubble');
      const detail = bubble?.querySelector('.chat-stream-text');
      if (detail) {
        const lead = bubble.querySelector('.chat-stream-lead');
        if (lead.textContent !== opening) lead.textContent = opening;
        lead.hidden = !opening;
        if (detail.textContent !== draft) detail.textContent = draft;
        detail.hidden = !draft;
        bubble.querySelector('.chat-thinking').hidden = !waiting;
      } else {
        renderThread();
      }
      if (follow) scrollChat();
    }

    function onDelta(text, part) {
      if (!ChatAPI.alive(id) || !text) return;
      if (part === 'opening') {
        opening += text;
      } else {
        if (!draft && !text.trim()) return;
        if (!draft) setChatActivity(q, true, '在回答');
        draft += draft ? text : text.trimStart();
        const divider = opening ? -1 : draft.indexOf('\n\n');
        if (divider > 0) {
          opening = draft.slice(0, divider);
          draft = draft.slice(divider).trimStart();
        }
        waiting = !draft && !!opening;
      }
      paintPending();
    }

    try {
      const d = await conversation(
        { text: q, post_id: postId, history: state.chat.history || [] },
        signal,
        onDelta,
        (phase) => {
          if (!ChatAPI.alive(id)) return;
          const label = { analyze: '在分析', lookup: '在查资料', respond: '在组织答复' }[phase];
          if (label) setChatActivity(q, true, label);
        },
      );
      if (!ChatAPI.alive(id)) return;
      if (!d?.steps?.length || d.source === 'fallback') throw new Error('invalid answer');
      const follow = nearLatest();
      let html = d.steps.join('');
      const numbers = d.meta?.unverified_numbers || [];
      if (numbers.length) {
        html += '<div class="chat-warn">这些数字还需核对：' + esc(numbers.join('、')) + '</div>';
      }
      state.chat.thread = turn.concat({ role: 'ai', html });
      ChatAPI.remember(d, q, postId);
      renderThread();
      // Announce the completed turn once, without replaying history or individual deltas.
      $('#chatAnnouncement').textContent = '小安回答，' + $('#chatThread .msg.ai:last-child .bubble').innerText;
      renderChips(d.chips || []);
      if (follow) scrollChat();
    } catch (error) {
      if (!ChatAPI.alive(id)) return;
      const message = opening || draft ? '回答断开了。' : '刚才没能连上小安。';
      const retry =
        '<div class="chat-err">' + message + '<button class="retry-btn" data-retry-chat="' + turn.length + '">重试</button></div>';
      waiting = false;
      $('#chatAnnouncement').textContent = message + '可以重试。';
      state.chat.thread = turn.concat({ role: 'ai', html: pendingMarkup() + retry, retry: { q, postId } });
      renderThread();
      scrollChat();
    } finally {
      clearTimeout(timer);
      if (ChatAPI.alive(id)) setChatActivity(q);
    }
  }

  function retry(index) {
    const thread = state.chat.thread;
    const request = thread[index]?.retry;
    if (!request) return;
    // Replace only the last failed pair. Older retries must preserve intervening turns.
    if (index === thread.length - 1) state.chat.thread = thread.slice(0, -2);
    askApi(request.q, { postId: request.postId });
  }

  function openConversation(qid, label, cardId) {
    const m = /^post:([^:]+):(detail|compare)$/.exec(qid);
    const postId = cardId || m?.[1] || (state.screen === 'chat' ? state.chat.postId : '');
    const action = POSTS.find((p) => p.id === postId)?.q?.find((q) => q.qid === qid);
    const question = action?.ask || label || action?.label || boot.shared?.[qid]?.user;
    if (!question) return toast('这条还在准备中');
    state.traffic?.question(postId, Boolean(cardId));
    if (postId) markRead(postId);
    askApi(question, { postId });
  }

  function sendFreeQuery(text) {
    if (state.screen === 'chat' && text.trim()) state.traffic?.question(state.chat.postId, false);
    askApi(text, { postId: state.screen === 'chat' ? state.chat.postId : '' });
  }

  function showAiSummary() {
    askApi('帮我总结今天的动态');
  }

  function renderChatLanding() {
    setChatActivity('');
    const top = POSTS.filter(isKeyPost).slice(0, 3);
    $('#chatThread').innerHTML =
      '<div class="chat-suggest"><h1 class="cs-title">今日</h1><div class="cs-grid">' +
      top
        .map(
          (p) =>
            '<button class="cs-item" data-qid="' +
            esc(p.q[0].qid) +
            '">' +
            '<span><span>' +
            esc(p.title) +
            '</span>' +
            '<span class="cs-sub">' +
            esc(p.time) +
            ' · ' +
            esc(p.kind) +
            '</span></span><span class="cs-arrow">›</span></button>',
        )
        .join('') +
      '</div></div>';
    const ideas = [
      [
        '做一次深度的挂牌推理',
        '做一次深度的挂牌推理。结合我家的卖房目标和最近的挂牌进展，从被看见、被点开、约上带看到拿到报价，把可能卡住的环节逐个排除。对比最可能的两种原因，给这周的验证顺序和出现什么反馈就要调整。',
      ],
      [
        '做一次全面的客群分析',
        '做一次全面的客群分析。把我家现有的客户聚合按需求、看房阶段和重合竞品看一遍，区分值得优先跟进的客群和暂时观望的客群。给维护人可核对的判断信号、两条追问和下一步安排。',
      ],
      [
        '做一次同类房竞争分析',
        '做一次同类房竞争分析。选可比的在售和已成交房源，逐一核对有哪些条件能比、哪些会扭曲判断。说清我家的优势、接下来值得盯的变化以及这变化会怎么影响我的选择。',
      ],
      [
        '做一次签约路径推演',
        '做一次签约路径推演。按我家的卖房目标、时间和家人安排，从签约往前拆出报价准备、复看和带看节点。推演顺利和中间卡住时各怎么推进，列出这周最该确认的条件。',
      ],
    ];
    const ideaIcons = [
      '<path d="M3 20h18M5 16v-4m6 4V9m6 7v-5M4 8l6-4 5 3 5-4"/>',
      '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20v-1a6.5 5.5 0 0 1 13 0v1M16 5a3.5 3.5 0 0 1 0 6.7M18 14a5 5 0 0 1 3.5 5v1"/>',
      '<path d="M3 9 9 4l6 5v11H3zM8 20v-6h3v6M14 5l2-1 5 4v12h-3"/>',
      '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 10h18M9 15l2 2 4-4"/>',
    ];
    $('#chatSuggest').innerHTML =
      '<div class="cs-title inspiration-title">' +
      '<svg viewBox="0 0 18 18" fill="none" aria-hidden="true"><path d="M9 2.2 10.4 7.6 15.8 9l-5.4 1.4L9 15.8l-1.4-5.4L2.2 9l5.4-1.4L9 2.2Z" stroke="currentColor" stroke-width="1.35" stroke-linejoin="round"/></svg>' +
      '灵感</div><div class="suggest-chips inspiration-chips">' +
      ideas
        .map(
          ([label, question], i) =>
            '<button class="s-chip" data-ask="' +
            esc(question) +
            '" aria-label="' +
            esc(label) +
            '">' +
            '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' +
            ideaIcons[i] +
            '</svg>' +
            esc(label.replace(/^做一次/, '').replace('的', '')) +
            '</button>',
        )
        .join('') +
      '</div>';
  }

  function setChatActivity(question, busy = false, label = '正在看') {
    const activity = $('#chatActivity');
    const topic = state.chat.postId && POSTS.find((p) => p.id === state.chat.postId)?.kind;
    let status = '等你提问';
    if (busy) {
      status = label === '正在看' ? (topic ? '在看这条动态' : '在读你的问题') : label;
    } else if (question) {
      status = topic && topic.length <= 5 ? '在聊 · ' + topic : '等你接着问';
    }
    activity.textContent = status;
    activity.title = question || status;
    $('#workingBadge').classList.toggle('busy', busy);
  }

  function renderChips(chips) {
    if (!chips || !chips.length) return;
    $('#chatSuggest').innerHTML =
      '<div class="cs-title">接着问</div><div class="suggest-chips">' +
      chips
        .map(
          (c) =>
            '<button class="s-chip"' +
            (c.ask ? ' data-ask="' + esc(c.ask) + '"' : '') +
            (c.qid ? ' data-qid="' + esc(c.qid) + '"' : '') +
            (c.act ? ' data-act="' + esc(c.act) + '"' : '') +
            '>' +
            esc(c.label) +
            '</button>',
        )
        .join('') +
      '</div>';
  }

  function renderThread() {
    $('#chatThread').innerHTML = state.chat.thread
      .map(
        (m) =>
          '<div class="msg ' +
          (m.role === 'me' ? 'me' : 'ai') +
          '">' +
          '<div class="who">' +
          (m.role === 'me' ? '你' : '小安') +
          '</div>' +
          '<div class="bubble">' +
          m.html +
          '</div></div>',
      )
      .join('');
  }
  function scrollChat() {
    const screen = $('.screen[data-screen="chat"]');
    requestAnimationFrame(() => {
      if (screen) screen.scrollTop = screen.scrollHeight;
    });
  }

  function resetChat() {
    ChatAPI.begin();
    state.chat = { postId: '', thread: [], history: [] };
    $('#chatThread').replaceChildren();
    $('#chatAnnouncement').textContent = '';
    $('#chatSuggest').replaceChildren();
    ChatAPI.sources = {};
    setChatActivity('');
  }
  return {
    openConversation,
    sendFreeQuery,
    renderChatLanding,
    showAiSummary,
    scrollChat,
    showCite,
    resetChat,
    retry,
  };
}
