export async function request(path, method = 'GET') {
  const response = await fetch('/api/demo/' + path, {
    method,
    headers: method === 'GET' ? {} : {'X-Demo': '1'},
    credentials: 'same-origin',
    mode: 'same-origin',
    cache: 'no-store',
    signal: AbortSignal.timeout(15000)
  });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    const message = {
      401: 'Сеанс истёк. Откройте демо снова.',
      409: 'Анализ уже запускался в этом сеансе.',
      429: 'Сервер занят. Повторите попытку чуть позже.',
      503: 'Сервис временно недоступен. Повторите попытку позже.'
    }[response.status] || 'Сервер не ответил. Повторите попытку.';
    throw Object.assign(new Error(message), {status: response.status});
  }
  return data;
}
