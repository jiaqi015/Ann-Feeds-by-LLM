import { $, flash } from './dom.js';

export function bindGuide({ showScreen, openConversation, state }) {
  const GUIDE_STEPS = [
    {
      title: '先给结论标题，不给房源列表',
      text: '先看变化，再看与你家的关系，最后用追问把决定聊清楚。',
      run: () => {
        showScreen('feed');
        flash(document.querySelector('.post[data-id="visit"] .post-title'));
      },
    },
    {
      title: '结论下面只留两个追问',
      text: '「他家最近流量」「和我家比」——一条动态只给两个入口，不堆按钮。',
      run: () => {
        showScreen('feed');
        flash(document.querySelector('.post[data-id="visit"] .actions-row'));
      },
    },
    {
      title: '追问先给结论，再展开分析',
      text: '第一句先稳住你，再给依据和下一步；分析只讲和数据有关的部分，不铺陈。',
      run: () => {
        openConversation('post:visit:detail');
      },
    },
    {
      title: '一条动态可以变成一件跟进',
      text: '「盯住这套」会生成任务卡：盯什么、多久看一次、最新进展。',
      run: () => {
        showScreen('follow');
        flash(document.querySelector('.task[data-id="t1"]'));
      },
    },
    {
      title: '关于我家可看可改，改了动态就变',
      text: '关掉「少看社区与居住类」，动态立刻少几条。画像不是黑箱。',
      run: () => {
        showScreen('mine');
        flash(document.querySelector('.pref'));
      },
    },
  ];

  /* ==================== 讲解 ==================== */
  function renderGuide() {
    $('#guideSteps').innerHTML = GUIDE_STEPS.map(
      (s, i) =>
        '<li class="step' +
        (state.step === i ? ' active' : '') +
        '" data-step="' +
        i +
        '">' +
        '<span class="s-idx">' +
        (i + 1) +
        '</span>' +
        '<div class="s-body"><h3>' +
        s.title +
        '</h3><p>' +
        s.text +
        '</p></div></li>',
    ).join('');
  }
  function setStep(i) {
    state.step = Math.max(0, Math.min(GUIDE_STEPS.length - 1, i));
    renderGuide();
    GUIDE_STEPS[state.step].run();
  }
  document.addEventListener(
    'click',
    function (e) {
      if (!(e.target instanceof Element)) return;
      const step = e.target.closest('.step');
      if (step) setStep(Number(step.getAttribute('data-step')));
    },
    true,
  );

  renderGuide();
  return { renderGuide, setStep };
}
