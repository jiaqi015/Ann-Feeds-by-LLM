import { $, toast } from './dom.js';

export function bindComposer(state, { sendFreeQuery, saveProfile, saveTaskStatus, submitTask }) {
  const composerInput = $('#composerInput');
  const composerSend = $('#composerSend');
  composerInput.addEventListener('input', () => {
    composerSend.disabled = !composerInput.value.trim();
  });
  $('#composerForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const query = composerInput.value.trim();
    if (!query) return;
    const memory =
      /^(?:小安[，、,\s]*)?(?:请|帮我)?\s*(?:修改|修正|更正|更新|记住)(?:一下)?(?:我家|我的)?(?:画像|记忆|卖房目标|出售目标)/.exec(
        query,
      );
    const taskUpdate = /^(?:小安[，、,\s]*)?(?:请|帮我)?\s*(暂停|恢复|结束|调整).{0,50}(?:跟进|任务)/.exec(
      query,
    );
    if (memory || taskUpdate) {
      const rows = memory ? state.profile : state.tasks;
      if (!rows.length) {
        toast(memory ? '还没有可修改的记忆' : '还没有跟进任务');
        return;
      }
      const dialog = document.createElement('dialog');
      dialog.className = 'owner-editor';
      const heading = document.createElement('strong');
      heading.textContent = memory ? '修改哪条记忆？' : '选择跟进任务';
      const pick = document.createElement('select');
      pick.className = 'owner-select';
      pick.setAttribute('aria-label', heading.textContent);
      rows.forEach((row, i) => pick.add(new Option(memory ? row.label : row.title, String(i))));
      const match = rows.findIndex((row) => query.includes(memory ? row.label : row.title));
      if (match >= 0) pick.selectedIndex = match;
      dialog.append(heading, pick);
      const action = (label, run) => {
        const btn = document.createElement('button');
        btn.className = 'page-action';
        btn.textContent = label;
        btn.onclick = async () => {
          const i = pick.selectedIndex;
          const buttons = dialog.querySelectorAll('button');
          buttons.forEach((b) => (b.disabled = true));
          try {
            if ((await run(i)) !== false) dialog.close();
          } finally {
            buttons.forEach((b) => (b.disabled = false));
          }
        };
        dialog.append(btn);
      };
      const consume = () => {
        composerInput.value = '';
        composerSend.disabled = true;
      };
      if (memory) {
        const original = document.createElement('p');
        const editor = document.createElement('textarea');
        original.className = 'memory-original';
        editor.className = 'memory-editor';
        editor.setAttribute('aria-label', '修改后的记忆');
        editor.maxLength = 300;
        editor.value = query.slice(memory[0].length).replace(/^(?:改?为|改?成|是|[：:，,\s])+/, '');
        const preview = () => {
          original.textContent = '原来记的是：' + rows[pick.selectedIndex].text;
        };
        pick.onchange = preview;
        preview();
        dialog.append(original, editor);
        action('保存记忆', async (i) => {
          const value = editor.value.trim();
          if (!value) {
            editor.focus();
            return false;
          }
          if (!(await saveProfile(i, { text: value }))) return false;
          consume();
        });
      } else {
        action('问进展', (i) => {
          const task = rows[i];
          consume();
          sendFreeQuery(
            '关于任务「' +
              task.title +
              '」：' +
              query +
              '\n当前任务记录：' +
              JSON.stringify({
                status: task.status,
                condition: task.cond,
                latest: task.latest,
                as_of: task.watch?.as_of,
              }),
          );
        });
        const status = document.createElement('select');
        status.setAttribute('aria-label', '跟进状态');
        for (const value of ['进行中', '已暂停', '已结束']) status.add(new Option(value, value));
        const progress = document.createElement('p');
        progress.className = 'memory-original';
        const preview = () => {
          const task = rows[pick.selectedIndex];
          const nextStatus = { 暂停: '已暂停', 恢复: '进行中', 结束: '已结束' }[taskUpdate[1]];
          status.value = nextStatus || task.status;
          progress.textContent =
            (task.latest || '暂无新进展') + (task.watch?.as_of ? ' · 周报 ' + task.watch.as_of : '');
        };
        pick.onchange = preview;
        preview();
        dialog.append(progress, status);
        action('保存状态', async (i) => {
          if (!(await saveTaskStatus(rows[i].id, status.value))) return false;
          consume();
          toast('已保存跟进状态');
        });
      }
      action('取消', () => composerInput.focus());
      dialog.addEventListener('close', () => dialog.remove(), { once: true });
      document.body.append(dialog);
      dialog.showModal();
      return;
    }
    composerInput.value = '';
    composerSend.disabled = true;
    sendFreeQuery(query);
  });
  $('#taskInput').addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.isComposing) {
      e.preventDefault();
      submitTask();
    }
  });
}
