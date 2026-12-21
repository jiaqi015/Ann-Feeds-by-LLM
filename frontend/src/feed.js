import { $, $$, esc } from './dom.js';
import { isKeyPost, renderPost } from './cards.js';
import { api } from './api.js';
import { createTraffic } from './traffic.js';

function swatch(color) {
  return /^#(?:[a-f\d]{3}|[a-f\d]{6})$/i.test(color) ? color : 'transparent';
}

export function createFeed(boot, state) {
  const { posts: POSTS, display = {} } = boot;
  state.traffic = createTraffic(boot.traffic, () => renderFeed());
  const HOUSE_OF = boot.house_of || {};
  const HOUSES = boot.houses || [];
  const card = (p) => renderPost(p, display[p.id] || {}, state.readIds.includes(p.id), boot.chat?.available);
  function renderHome() {
    const home = boot.me || {};
    $('.home-name').textContent = home.name || '我家';
    $('.home-layout').textContent = home.layout || '';
    const values = [
      [home.price, '万'],
      [home.listed, '天'],
      [home.shows, '组'],
    ];
    $$('.home-stat strong').forEach((el, index) => {
      const [value, unit] = values[index];
      const number = String(value ?? '').match(/[\d,.]+/)?.[0];
      const suffix = document.createElement('small');
      suffix.textContent = unit;
      if (number) el.replaceChildren(number, suffix);
      else el.textContent = '—';
    });
  }
  function markRead(id) {
    if (!id || state.readIds.indexOf(id) >= 0) return;
    state.readIds.push(id);
    if (state.readIds.length > 400) state.readIds = state.readIds.slice(-400);
    api.markRead(id).catch(() => {});
    const el = document.querySelector('.post[data-id="' + id + '"]');
    if (el) el.classList.add('read');
  }
  function visiblePosts() {
    return POSTS.filter((p) => {
      if (state.houseFilter && HOUSE_OF[p.id] !== state.houseFilter) return false;
      const topic = display[p.id]?.topic;
      if (topic === 'life' && state.prefs.lessLife) return false;
      if (topic === 'money' && state.prefs.lessMoney) return false;
      if (state.prefs.foldBrief && !isKeyPost(p)) return false;
      return true;
    });
  }
  function renderHouseStrip() {
    const strip = $('#houseStrip');
    if (!strip.firstElementChild) {
      strip.innerHTML =
        '<button class="hh hh-all" data-house-filter=""><span class="hh-av">' +
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><rect x="4" y="4" width="7" height="7" rx="2"/><rect x="13" y="4" width="7" height="7" rx="2"/><rect x="4" y="13" width="7" height="7" rx="2"/><rect x="13" y="13" width="7" height="7" rx="2"/></svg>' +
        '</span><span class="hh-label">推荐</span></button>' +
        '<button class="hh hh-ai" data-summary="1"><span class="hh-av ai">AI</span><span class="hh-label">AI总结</span></button>' +
        HOUSES.map(
          (h) =>
            '<button class="hh" data-house-filter="' +
            esc(h.key) +
            '">' +
            '<span class="hh-av" style="--c1:' +
            swatch(h.c1) +
            ';--c2:' +
            swatch(h.c2) +
            '">' +
            esc(h.short) +
            '</span>' +
            '<span class="hh-label">' +
            esc(h.label) +
            '</span></button>',
        ).join('');
    }

    const filter = state.houseFilter || '';
    for (const button of strip.querySelectorAll('[data-house-filter]')) {
      const selected = button.dataset.houseFilter === filter;
      button.classList.toggle('on', selected);
      button.setAttribute('aria-pressed', String(selected));
    }
  }

  function enableHouseStripDrag(strip) {
    let drag = null;
    strip.addEventListener('pointerdown', (e) => {
      if (e.pointerType !== 'mouse' || e.button !== 0 || strip.scrollWidth <= strip.clientWidth) return;
      drag = { pointerId: e.pointerId, startX: e.clientX, startScroll: strip.scrollLeft };
    });
    strip.addEventListener('pointermove', (e) => {
      if (!drag || drag.pointerId !== e.pointerId || !(e.buttons & 1)) return;
      const distance = drag.startX - e.clientX;
      if (!strip.hasPointerCapture(e.pointerId)) {
        if (Math.abs(distance) < 6) return;
        // 捕获拖动指针，让松手时的点击落在头像条上，避免误选房源。
        strip.setPointerCapture(e.pointerId);
        strip.classList.add('dragging');
      }
      strip.scrollLeft = drag.startScroll + distance;
    });
    const endDrag = (e) => {
      if (!drag || drag.pointerId !== e.pointerId) return;
      drag = null;
      strip.classList.remove('dragging');
    };
    strip.addEventListener('pointerup', endDrag);
    strip.addEventListener('pointercancel', endDrag);
    strip.addEventListener('lostpointercapture', endDrag);
    strip.addEventListener('pointerleave', (e) => {
      if (!strip.hasPointerCapture(e.pointerId)) endDrag(e);
    });
  }

  let feedChannel = '推荐';

  // The first page stays interactive and keeps its DOM while the rest downloads.
  const tail = boot.tail;
  let feedPending = !!tail;
  let feedError = '';
  function renderFeedStatus() {
    const foot = $('#feedFoot');
    const retry = document.createElement('button');
    if (feedError) {
      retry.className = 'page-action';
      retry.textContent = feedError === 'changed' ? '动态有更新，刷新查看' : '其余动态加载失败，点击重试';
      retry.onclick = feedError === 'changed' ? () => location.reload() : loadFeedTail;
      foot.replaceChildren(retry);
    } else {
      foot.innerHTML = '<p role="status" class="page-empty">正在加载更多动态…</p>';
    }
  }

  async function loadFeedTail() {
    if (!feedPending) return;
    feedError = '';
    renderFeedStatus();
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 45000);
    try {
      const more = await api.tail(tail.revision, ctrl.signal);
      if (
        !Array.isArray(more) ||
        more.length !== tail.count ||
        new Set(POSTS.concat(more).map((p) => p.id)).size !== POSTS.length + more.length
      ) {
        throw new Error('incomplete feed');
      }
      POSTS.push(...more);
      feedPending = false;
      renderFeed(true);
      syncFeedHeader();
    } catch (error) {
      if (!feedPending) throw error;
      feedError = error.status === 409 ? 'changed' : 'offline';
      renderFeedStatus();
    } finally {
      clearTimeout(timer);
    }
  }

  function renderFeed(append = false) {
    const bar = $('#feedTopics');
    const available = visiblePosts();
    const channelOf = (post) => display[post.id]?.channel || post.channel;
    bar.hidden = !!state.houseFilter;
    const channels = ['推荐', ...(boot.channels || [])];
    if (!channels.includes(feedChannel)) feedChannel = '推荐';
    if (!bar.childElementCount || bar.dataset.channels !== channels.join('|')) {
      bar.replaceChildren(
        ...channels.map((name) => {
          const btn = document.createElement('button');
          btn.textContent = btn.dataset.channel = name;
          return btn;
        }),
      );
      bar.dataset.channels = channels.join('|');
    }
    for (const btn of bar.children)
      btn.setAttribute('aria-pressed', String(btn.dataset.channel === feedChannel));
    const posts =
      bar.hidden || feedChannel === '推荐'
        ? available
        : available.filter((p) => channelOf(p) === feedChannel);
    const tl = $('#todayLine');
    tl.hidden = !state.houseFilter;
    if (state.houseFilter) {
      const h = HOUSES.find((x) => x.key === state.houseFilter);
      tl.textContent =
        '只看 ' +
        h.name +
        ' · ' +
        h.meta +
        ' · ' +
        posts.length +
        ' 条动态' +
        (feedPending ? '（加载中）' : '');
    }
    renderHouseStrip();

    const feed = $('#feed');
    if (append && feed.firstElementChild?.matches('article')) {
      // Reuse the current channel, home filter and preferences, even if changed in flight.
      feed.insertAdjacentHTML('beforeend', posts.slice(feed.childElementCount).map(card).join(''));
    } else {
      $('#feed').innerHTML = posts.length
        ? posts.map(card).join('')
        : feedPending
          ? ''
          : '<p class="page-empty">这组暂时没有动态</p>';
    }
    state.traffic?.attach(feed);
    if (feedPending) {
      renderFeedStatus();
      return;
    }
    $('#feedFoot').innerHTML =
      '<div class="feed-guess">' +
      '<button data-qid="misc:rank">' +
      (boot.pool_size ? esc(boot.pool_size) + ' 套' : '') +
      '关注房怎么排</button>' +
      '<button data-qid="misc:priceadvice">我家要不要降</button></div>';
  }

  const feedScreen = $('.screen[data-screen="feed"]');
  const feedTopics = $('#feedTopics');
  const device = $('.device');
  function topicsStart() {
    return Math.max(0, $('.feed-head').offsetHeight - parseFloat(getComputedStyle(feedTopics).top));
  }
  function syncFeedHeader() {
    // 按未变换的文档位置判断，避免分类移上去后无法回落。
    const pinned = state.screen === 'feed' && !feedTopics.hidden && feedScreen.scrollTop >= topicsStart() - 1;
    device.classList.toggle('feed-topics-pinned', pinned);
  }
  feedScreen.addEventListener('scroll', syncFeedHeader, { passive: true });
  window.addEventListener('resize', syncFeedHeader);

  function filter(t) {
    if (t.dataset.channel) {
      const scroller = $('.screen[data-screen="feed"]');
      const pinned = device.classList.contains('feed-topics-pinned');
      feedChannel = t.dataset.channel;
      renderFeed();
      // 切换分类时只横向移入选中项，首条内容始终从吸顶分类下开始。
      if (pinned) scroller.scrollTop = topicsStart();
      const tab = t.getBoundingClientRect();
      const row = feedTopics.getBoundingClientRect();
      if (tab.left < row.left || tab.right > row.right - 12) {
        feedTopics.scrollLeft += tab.left + tab.width / 2 - row.left - row.width / 2;
      }
      syncFeedHeader();
      return true;
    }
    if (t.dataset.houseFilter !== undefined) {
      feedChannel = '推荐';
      const k = t.dataset.houseFilter || null;
      state.houseFilter = k && state.houseFilter === k ? null : k;
      renderFeed();
      const sc = document.querySelector('.screen[data-screen="feed"]');
      if (sc) sc.scrollTop = 0;
      return true;
    }
    return false;
  }
  function mount() {
    renderHome();
    renderFeed();
    enableHouseStripDrag($('#houseStrip'));
    if (feedPending) requestAnimationFrame(() => setTimeout(loadFeedTail, 0));
  }
  return { mount, renderFeed, markRead, syncFeedHeader, filter };
}
