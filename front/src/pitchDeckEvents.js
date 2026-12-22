import {draft,ordered,wirePicker} from './render/attachments.js';
import {connectDocuments} from './render/documents.js';
import {uploadDocuments} from './api/documents.js';
import { renderSlidePreview } from "./render/pitchDeck.js";
import { state } from './state.js';
import { autoVerify, verifyDeck, deleteAnalysis, fetchModelStatus, getAnalysis, listAnalyses } from './api/pitchDeck.js';

const POLL_MS = 3000;
let pollTimer = null;

function hasRunning(items) {
  return items.some(item => item.status === 'queued' || item.status === 'running' || ['checking','pending'].includes(item.verification_state));
}

async function refreshList(renderApp) {
  try {
    state.pitchDeckList = await listAnalyses();
    const active = state.pitchDeckActive;
    if (active) {
      const current = state.pitchDeckList.find(item => item.id === active.id);
      if (current?.status === 'done' && (!active.result || current.verification_state !== active.verification_state)) {
        const updated=await getAnalysis(active.id);
        if (state.pitchDeckActive?.id===active.id) state.pitchDeckActive=updated;
      } else if (active.result && current && document.querySelector('.project-session')?.dataset.analysis===active.id && ['checking','pending'].includes(current.verification_state)) {
        schedulePoll(renderApp);
        return;
      }
    }
    state.pitchDeckError = null;
  } catch {
    state.pitchDeckError = 'Сервис анализа недоступен. Проверьте, что API запущен.';
  }
  schedulePoll(renderApp);
  if (!state.pitchDeckUploading && document.querySelector('#new-documents .file-card') && !state.pitchDeckActive && !document.querySelector('#layout .pitch')) return;
  const panel=document.querySelector('.project-session');
  const same=panel?.dataset.analysis===state.pitchDeckActive?.id && panel?.dataset.analysis;
  renderApp();
  if (same && panel.querySelector('textarea')) document.querySelector('.project-session')?.replaceWith(panel);
}

function schedulePoll(renderApp) {
  clearTimeout(pollTimer);
  pollTimer = null;
  if (hasRunning(state.pitchDeckList) && state.currentFundTab === 'pitch-decks') {
    pollTimer = setTimeout(() => refreshList(renderApp), POLL_MS);
  }
}

/** Load model status and the deck list once when the tab opens. */
export async function loadPitchDeckTab(renderApp) {
  try {
    state.pitchDeckModel = await fetchModelStatus();
  } catch {
    state.pitchDeckModel = { available: false, message: 'Сервис анализа недоступен' };
  }
  await refreshList(renderApp);
}

export function setupPitchDeckListeners(renderApp,queue=draft()) {
  const box=document.getElementById('new-documents');
  if(box)wirePicker(box.querySelector('[data-picker]'),queue,{
    drop:box,disabled:state.pitchDeckUploading,
    onChange:q=>{document.getElementById('pitchdeck-upload').disabled=state.pitchDeckUploading||!q.files.length;}
  });
  const panel=document.querySelector('.project-session');
  if(panel && state.pitchDeckActive?.result){panel.dataset.analysis=state.pitchDeckActive.id;connectDocuments(panel,state.pitchDeckActive.id);}
  document.getElementById('pd-auto')?.addEventListener('click', async event => {
    const button=event.currentTarget, active=state.pitchDeckActive;
    if (!active?.id || button.disabled) return;
    button.disabled=true;
    try {
      await autoVerify(active.id);
      if (state.pitchDeckActive?.id!==active.id) return;
      active.verification_state='pending';
      active.verification_message='';
      renderApp();
      await refreshList(renderApp);
    } catch (e) {
      button.disabled=false;
      button.nextElementSibling.textContent=e.message;
    }
  });
  document.querySelector('.pd-to-rivals')?.addEventListener('click', () => {
    document.getElementById('pd-rivals')?.scrollIntoView({block:'start'});
  });
  document.querySelector('.pd-jump:not(.pd-to-rivals)')?.addEventListener('click', () => {
    document.getElementById('pd-verification')?.scrollIntoView({block:'start'});
  });
  document.getElementById('pd-verify')?.addEventListener('submit', async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const id = state.pitchDeckActive?.id;
    const action = form.querySelector('button');
    if (!id || action.disabled) return;
    const status = form.querySelector('[role=status]');
    action.disabled = true;
    status.textContent = 'Сверяем реквизиты, отчётность и страницы источников. Это может занять несколько минут.';
    try {
      const result = await verifyDeck(id, Object.fromEntries(new FormData(form)));
      if (state.currentFundTab !== 'pitch-decks' || state.pitchDeckActive?.id !== id) return;
      state.pitchDeckActive.verification = result;
      state.pitchDeckActive.verification_message = '';
      state.pitchDeckActive.verification_state = result.alerts?.length?'partial':'complete';
      renderApp();
      document.getElementById('pd-verification')?.scrollIntoView({block:'start'});
    } catch (error) {
      status.textContent = error.message || 'Ошибка соединения. Откройте отчёт заново.';
    } finally {
      action.disabled = false;
    }
  });

  document.getElementById('pitchdeck-upload')?.addEventListener('click', async () => {
    const files=ordered(queue);
    if (!files.length) {
      state.pitchDeckError = 'Выберите входящие документы';
      renderApp();
      return;
    }
    state.pitchDeckUploading = true;
    state.pitchDeckError = null;
    renderApp();
    try {
      const created = await uploadDocuments(files);
      Object.assign(queue,draft());
      if (state.currentFundTab !== 'pitch-decks') {state.pitchDeckUploading=false;return;}
      state.pitchDeckActive = { id: created.id, result: null };
      if (document.querySelector('#layout .pitch')) history.replaceState(null, '', '#pitch/' + encodeURIComponent(created.id));
      state.pitchDeckSlide = null;
    } catch (error) {
      state.pitchDeckError = error.message;
      state.pitchDeckUploading = false;
      renderApp();
      return;
    }
    state.pitchDeckUploading = false;
    await refreshList(renderApp);
  });

  document.querySelectorAll('.pd-open').forEach(button => {
    button.addEventListener('click', async () => {
      try {
        state.pitchDeckActive = await getAnalysis(button.dataset.id);
        if (document.querySelector('#layout .pitch')) {
          history.replaceState(null, '', '#pitch/' + encodeURIComponent(button.dataset.id));
        }
        state.pitchDeckSlide = null;
      } catch (error) {
        state.pitchDeckError = error.message;
      }
      renderApp();
    });
  });

  document.querySelectorAll('.pd-delete').forEach(button => {
    button.addEventListener('click', async () => {
      try {
        if(!confirm('Удалить чат, все его документы и версии отчёта?')) return;
        await deleteAnalysis(button.dataset.id);
        if (state.pitchDeckActive?.id === button.dataset.id) {state.pitchDeckActive = null; if(location.hash.startsWith('#pitch/'))history.replaceState(null,'','#pitch');}
      } catch (error) {
        state.pitchDeckError = error.message;
      }
      await refreshList(renderApp);
    });
  });

  document.querySelectorAll('.pd-slide-link').forEach(button => {
    button.addEventListener('click', () => {
      const active = state.pitchDeckActive;
      if (!active?.result) return;
      state.pitchDeckSlide = Number(button.dataset.slide);
      const html = renderSlidePreview(active.id, active.result);
      const preview = document.getElementById('pd-preview'); if (preview) preview.innerHTML = html;
      document.getElementById('pd-source').innerHTML = html;
      document.getElementById('pd-dialog').showModal();
    });
  });
}
