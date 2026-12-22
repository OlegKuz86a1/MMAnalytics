import test from 'node:test';
import assert from 'node:assert/strict';
import {request} from '../src/expert/api.js';
import {escape, sourceIds, validReport} from '../src/expert/report.js';

function normal() {
  const versions = [1, 2].map(version => ({
    version, request: '',
    items: [
      {key: 'plan', status: 'planned', text: 'План', sources: [1]},
      {key: 'delivery', status: 'confirmed', text: 'Акт', sources: [1, 2]},
      {key: 'payment', status: version === 1 ? 'unconfirmed' : 'confirmed',
        text: 'Оплата', sources: version === 1 ? [1, 3] : [3, 4]}
    ]
  }));
  return {versions, model: 'Учебный пример'};
}

test('Выписка относится только ко второй версии досье', () => {
  const report = validReport(normal());
  assert.deepEqual(sourceIds(1), [1, 2, 3]);
  assert.deepEqual(sourceIds(2), [1, 2, 3, 4]);
  assert.deepEqual(report.versions.map(v => v.items[1].status), ['unconfirmed', 'confirmed']);
  const mixed = normal();
  mixed.versions[0].items[2].sources = [4];
  assert.throws(() => validReport(mixed));
});

test('Каждый проверенный факт имеет источник и допустимый статус', () => {
  for (const patch of [{sources: []}, {sources: ['1']}, {sources: [5]}, {key:'other'},
    {text: '  '}, {status: 'invalid'}, {key:'payment'}]) {
    const input = normal();
    Object.assign(input.versions[1].items[0], patch);
    assert.throws(() => validReport(input));
  }
  assert.throws(() => validReport({versions:[]}));
});

test('Текст вывода и имя модели экранируются перед показом', () => {
  assert.equal(escape('<p title="Счёт">А & Б</p>'), '&lt;p title=&quot;Счёт&quot;&gt;А &amp; Б&lt;/p&gt;');
});

test('Запросы входа и запуска идут с заголовком только на свой домен', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json({active: true}));
  await request('session');
  await request('session', 'POST');
  await request('run', 'POST');
  await request('session', 'DELETE');
  const calls = fetch.mock.calls.map(call => call.arguments);
  assert.deepEqual(calls.map(([url]) => url),
    ['/api/demo/session','/api/demo/session','/api/demo/run','/api/demo/session']);
  assert.deepEqual(calls.map(([, opts]) => opts.headers['X-Demo']), [undefined,'1','1','1']);
  assert.ok(calls.every(([, opts]) => opts.credentials === 'same-origin' &&
    opts.cache === 'no-store' && opts.mode === 'same-origin'));
});

test('Завершение сессии обходится без тела ответа, ошибка не раскрывает детали сервера', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => new Response(null, {status:204}));
  assert.equal(await request('session','DELETE'), null);
  fetch.mock.mockImplementation(async () => Response.json({message:'Внутренние данные'}, {status:401}));
  await assert.rejects(request('example'), {status:401, message:'Сеанс истёк. Откройте демо снова.'});
});
