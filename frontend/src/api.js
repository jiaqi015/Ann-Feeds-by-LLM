// All HTTP and stream parsing lives here. Views own feedback and retry decisions.
async function request(path, method = 'GET', body, signal) {
  const response = await fetch('api/' + path, {
    method,
    signal,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok)
    throw Object.assign(new Error(path + ' HTTP ' + response.status), { status: response.status });
  return response.json();
}

export async function bootstrap(seed) {
  const data = JSON.parse(seed) ?? (await request('bootstrap'));
  if (!Array.isArray(data.posts)) throw new Error('invalid bootstrap');
  return data;
}

export const api = {
  traffic: (data) => request('traffic', 'POST', data),
  tasks: () => request('tasks'),
  createTask: (data) => request('tasks', 'POST', data),
  setTask: (id, status) => request('tasks/' + encodeURIComponent(id), 'PATCH', { status }),
  editProfile: (index, data) => request('profile/' + index, 'PATCH', data),
  preferences: (data) => request('prefs', 'POST', data),
  markRead: (id) => request('reads', 'POST', { ids: [id] }),
  tail: (revision, signal) =>
    request('feed-tail?v=' + encodeURIComponent(revision), 'GET', undefined, signal),
};

export async function conversation(data, signal, onDelta, onActivity) {
  const response = await fetch('api/conversation/stream', {
    method: 'POST',
    signal,
    headers: { 'Content-Type': 'application/json', Accept: 'application/x-ndjson' },
    body: JSON.stringify(data),
  });
  return readAnswer(response, onDelta, onActivity);
}

async function readAnswer(response, onDelta, onActivity) {
  if (!response.ok || !response.body) throw new Error('chat HTTP ' + response.status);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop();
      for (const line of lines) {
        if (!line) continue;
        const event = JSON.parse(line);
        if (event.type === 'delta') onDelta(event.text, event.part);
        if (event.type === 'activity') onActivity(event.phase);
        if (event.type === 'answer') return event.data;
        if (event.type === 'error') throw new Error(event.error);
      }
    }
    throw new Error('incomplete answer');
  } finally {
    reader.cancel().catch(() => {});
  }
}
