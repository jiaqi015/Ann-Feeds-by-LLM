import { api } from './api.js';

const choices = { unchanged: '没改变计划', adopt: '会采纳建议', decision: '改变了下一步', confused: '没看明白' };

export function createTraffic(spec, refresh) {
  if (!spec || navigator.doNotTrack === '1' || navigator.globalPrivacyControl ||
      !window.crypto?.getRandomValues || !window.IntersectionObserver) return null;
  const key = 'f1-traffic-' + spec.id;
  let browser, arm, vote, enrolled = false, hidden = false, clicked = false;
  let timer, observer, target, queue = Promise.resolve();
  const seen = new Set();
  try {
    const saved = JSON.parse(localStorage.getItem(key) || 'null');
    if (saved && saved.expires > Date.now()) browser = saved.browser;
    else localStorage.removeItem(key);
  } catch { return null; }
  function show(message) {
    const status = target?.querySelector('.traffic-note');
    if (status) status.textContent = message;
  }
  function send(event) {
    const data = { experiment: spec.id, browser, event };
    const next = queue.then(() => api.traffic(data));
    queue = next.catch(() => {});
    return next;
  }
  function note(event) {
    if (!arm || seen.has(event) || hidden) return;
    seen.add(event);
    send(event).catch(() => seen.delete(event));
  }
  function stop() {
    clearTimeout(timer);
    observer?.disconnect();
    observer = null;
  }
  function track() {
    stop();
    if (!target || !arm || document.hidden || seen.has('read')) return;
    const node = target;
    observer = new IntersectionObserver(([entry], current) => {
      if (current !== observer) return;
      clearTimeout(timer);
      if (!entry.isIntersecting || document.hidden || entry.intersectionRatio < 0.35) return;
      note('exposed');
      timer = setTimeout(() => {
        if (node.isConnected && !document.hidden && current === observer) note('read');
      }, 3000);
    }, { threshold: 0.35 });
    observer.observe(node);
  }
  async function join() {
    try {
      if (!browser) {
        browser = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2,'0')).join('');
        localStorage.setItem(key, JSON.stringify({ browser, expires: Date.now()+30*86400000 }));
      }
      const result = await send('join');
      enrolled = true;
      arm = result.arm;
      vote = result.vote;
      refresh();
    } catch {
      browser = null;
      refresh();
      show('暂时无法参加，请稍后再试');
    }
  }
  async function respond(event) {
    if (event === 'join') return join();
    if (event === 'skip') { hidden = true; refresh(); return; }
    if (event === 'leave') {
      stop();
      try {
        await send('leave');
        localStorage.removeItem(key);
        arm = null;
        hidden = true;
        refresh();
      } catch { show('退出未完成，请重试'); }
      return;
    }
    if (!arm || !Object.hasOwn(choices, event)) return;
    note('exposed');
    note('read');
    try {
      const result = await send(event);
      vote = result.vote;
      show('已记录 · ' + choices[vote]);
    } catch { show('未能保存，请重试'); }
  }
  function attach(feed) {
    stop();
    target = [...feed.querySelectorAll('article.post')].find(p => p.dataset.id === spec.post);
    if (!target || hidden) return;
    target.querySelector('.traffic-choice')?.remove();
    const lead = target.querySelector('.post-lead');
    const advice = target.querySelector('.post-analysis');
    if (!lead || !advice) return;
    if (arm === 'advice') lead.before(advice);
    else advice.before(lead);
    if (!enrolled) {
      for (const child of target.children) {
        if (!child.classList.contains('post-meta')) child.hidden = true;
      }
      target.classList.add('traffic-pending');
    }
    if (browser && !enrolled) return;
    const box = document.createElement('aside');
    box.className = 'traffic-choice';
    const label = document.createElement('span');
    label.className = 'traffic-note';
    label.setAttribute('role','status');
    label.textContent = !enrolled
      ? '愿意参与这条动态的排版测试吗？参加后将随机分组，以匿名浏览器编号记录浏览、提问行为和所选反馈，仅统计近 30 天，可退出删除。'
      : arm ? (vote ? '已记录 · ' + choices[vote] : '这条动态对你的下一步有什么影响？') : '本次未抽中测试';
    box.append(label);
    const options = !enrolled ? {join:'参加',skip:'暂不参加'} : {...(arm ? choices : {}), leave:'退出并删除'};
    for (const [action, text] of Object.entries(options)) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = text;
      button.dataset.traffic = action;
      button.onclick = async () => {
        for (const b of box.querySelectorAll('button')) b.disabled = true;
        await respond(action);
        for (const b of box.querySelectorAll('button')) b.disabled = false;
      };
      box.append(button);
    }
    target.append(box);
    track();
  }
  document.addEventListener('visibilitychange', track);
  if (browser) join();
  return {
    attach,
    question(id, fromCard) {
      if (!arm || id !== spec.post) return;
      if (fromCard) {
        note('exposed');
        note('click');
        clicked = true;
      } else if (clicked) note('followup');
    },
  };
}
