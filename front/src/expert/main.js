import '../../../prototype/tokens.css';
import '../../../prototype/base.css';
import '../../../prototype/ui.css';
import './style.css';
import {request} from './api.js';
import {validReport} from './report.js';
import {welcome, workspace} from './view.js';

const app = document.querySelector('#app');
const root = document.documentElement;
const key = 'mma.workspace.mode';
const state = {session: null, example: null, live: false, version: 1};
let generation = 0;
let pollTimer;
let expiryTimer;

try {
  if (localStorage.getItem(key) === 'dark') root.dataset.mode = 'dark';
} catch {}

function updateTheme() {
  const dark = root.dataset.mode === 'dark';
  for (const button of app.querySelectorAll('.theme')) {
    button.setAttribute('aria-checked', String(dark));
    button.title = button.querySelector('span').textContent = dark ? 'Светлая тема' : 'Тёмная тема';
  }
}

function render(focus) {
  app.innerHTML = state.session && state.example ? workspace(state) : welcome();
  document.title = state.session && state.example
    ? 'Договор Д-17 — ' + (state.live ? 'Анализ модели' : 'Учебный пример') + ' — MacroMind'
    : 'Демонстрация проверки сделки — MacroMind';
  updateTheme();
  if (focus) app.querySelector(focus)?.focus({preventScroll: true});
}

function notice(message) {
  const target = document.querySelector('#notice');
  target.textContent = message;
  if (message) target.scrollIntoView({block: 'nearest'});
}

function reset(message = '') {
  generation++;
  clearTimeout(pollTimer);
  clearTimeout(expiryTimer);
  Object.assign(state, {session: null, example: null, live: false, version: 1});
  render('h1');
  notice(message);
}

function expired() {
  reset('Сеанс истёк. Чтобы продолжить, откройте демо снова.');
}

function accept(session, opening) {
  if (!session.active) {
    if (opening) reset();
    else expired();
    return;
  }
  const remaining = Date.parse(session.expiresAt) - Date.now();
  if (!Number.isFinite(remaining) || remaining <= 0) return expired();
  clearTimeout(expiryTimer);
  expiryTimer = setTimeout(expired, remaining);
  const changed = session.status !== state.session?.status;
  if (session.status === 'done') {
    session.report = validReport(session.report);
    if (changed) state.live = true;
  } else {
    state.live = false;
  }
  state.session = session;
  const selector = opening ? 'h1' : '[data-action="switch"]';
  if (opening || changed) render(selector);
  else notice('');
  if (session.status === 'queued' || session.status === 'running') schedulePoll();
}

function schedulePoll(ms = 3000) {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(() => refresh('poll'), ms);
}

async function refresh(action) {
  const attempt = ++generation;
  clearTimeout(pollTimer);
  const opening = action === 'open' || action === 'enter';
  if (opening) {
    const button = app.querySelector('[data-action="enter"]');
    button.disabled = true;
    button.textContent = 'Открываем…';
  }
  if (action === 'run') {
    state.session.status = 'starting';
    render();
  }
  if (action === 'leave') {
    for (const button of app.querySelectorAll('button')) button.disabled = true;
  }
  try {
    let next;
    if (action === 'leave') {
      await request('session', 'DELETE');
      if (attempt === generation) reset();
      return;
    }
    if (action === 'run') next = await request('run', 'POST');
    else next = await request('session', action === 'enter' ? 'POST' : 'GET');
    if (attempt !== generation) return;
    if (next.active && !state.example) {
      const example = validReport(await request('example'));
      if (attempt !== generation) return;
      state.example = example;
    }
    accept(next, opening);
  } catch (error) {
    if (attempt !== generation) return;
    if (error.status === 401) return expired();
    const message = error.status ? error.message : 'Не удалось получить данные. Проверьте соединение и повторите попытку.';
    if (opening) return reset(message);
    if (action === 'leave') {
      render();
      notice('Не удалось завершить сеанс. Попробуйте ещё раз.');
    } else {
      notice(action === 'poll' ? 'Статус проверки временно недоступен. Повторяем запрос…' : message);
    }
    if (['starting', 'running', 'queued'].includes(state.session?.status)) schedulePoll(5000);
  }
}

app.addEventListener('click', event => {
  const button = event.target.closest('button');
  if (!button || button.disabled) return;
  const {action, version} = button.dataset;
  if (version) {
    state.version = Number(version);
    render(`[data-version="${version}"]`);
  } else if (action === 'theme') {
    root.dataset.mode = root.dataset.mode === 'dark' ? 'light' : 'dark';
    try { localStorage.setItem(key, root.dataset.mode); } catch {}
    updateTheme();
  } else if (action === 'print') {
    window.print();
  } else if (action === 'switch') {
    state.live = !state.live;
    render('[data-action="switch"]');
    app.querySelector('.versions').scrollIntoView({block: 'nearest'});
  } else if (['enter', 'leave', 'run'].includes(action)) {
    refresh(action);
  }
});

window.addEventListener('pageshow', event => {
  if (event.persisted) {
    reset();
    refresh('open');
  }
});
render();
refresh('open');
