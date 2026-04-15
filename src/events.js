import { mockProjects } from './data/mockData.js';
import { showNotification } from './notifications.js';
import { state } from './state.js';

export function setupEventListeners(renderApp) {
  const roleStartupBtn = document.getElementById('role-startup');
  const roleFundBtn = document.getElementById('role-fund');
  const loginBtn = document.getElementById('login-btn');

  if (roleStartupBtn && roleFundBtn) {
    roleStartupBtn.addEventListener('click', () => {
      state.currentRole = 'startup';
      state.showAiConsentModal = false;
      renderApp();
    });
    roleFundBtn.addEventListener('click', () => {
      state.currentRole = 'fund';
      state.showAiConsentModal = false;
      renderApp();
    });
  }

  const aiConsentInfoBtn = document.getElementById('ai-consent-info-btn');
  if (aiConsentInfoBtn) {
    aiConsentInfoBtn.addEventListener('click', () => {
      state.showAiConsentModal = true;
      renderApp();
    });
  }

  const closeAiConsentModal = () => {
    state.showAiConsentModal = false;
    renderApp();
  };

  document.getElementById('ai-consent-modal-close-x')?.addEventListener('click', closeAiConsentModal);
  document.getElementById('ai-consent-modal-ok')?.addEventListener('click', closeAiConsentModal);

  const aiConsentOverlay = document.getElementById('ai-consent-modal-overlay');
  if (aiConsentOverlay) {
    aiConsentOverlay.addEventListener('click', (e) => {
      if (e.target === aiConsentOverlay) closeAiConsentModal();
    });
  }

  const consentCheckbox = document.getElementById('ai-registry-consent');
  const syncLoginButtonState = () => {
    const btn = document.getElementById('login-btn');
    if (!btn) return;
    if (state.currentRole !== 'startup') {
      btn.disabled = false;
      return;
    }
    const cb = document.getElementById('ai-registry-consent');
    btn.disabled = !cb?.checked;
  };
  syncLoginButtonState();
  if (consentCheckbox) {
    consentCheckbox.addEventListener('change', syncLoginButtonState);
  }

  if (loginBtn) {
    loginBtn.addEventListener('click', () => {
      const email = document.getElementById('login-email')?.value;
      const password = document.getElementById('login-password')?.value;
      if (email && password) {
        state.currentUser = { email };
        state.currentPage = state.currentRole;
        showNotification('Добро пожаловать в MacroMindAnalytics!', 'success');
        renderApp();
      } else {
        showNotification('Введите email и пароль', 'error');
      }
    });
  }

  const passwordField = document.getElementById('login-password');
  if (passwordField && loginBtn) {
    passwordField.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') loginBtn.click();
    });
  }

  document.querySelectorAll('.upload-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const docId = btn.getAttribute('data-doc-id');
      if (docId && !state.uploadedDocuments.includes(docId)) {
        state.uploadedDocuments.push(docId);
        showNotification('Документ успешно загружен', 'success');
        renderApp();
      }
    });
  });

  const legalNo = document.getElementById('legal-entity-no');
  const legalYes = document.getElementById('legal-entity-yes');
  if (legalNo) {
    legalNo.addEventListener('click', () => {
      if (state.hasLegalEntity) {
        state.hasLegalEntity = false;
        state.uploadedDocuments = [];
        renderApp();
      }
    });
  }
  if (legalYes) {
    legalYes.addEventListener('click', () => {
      if (!state.hasLegalEntity) {
        state.hasLegalEntity = true;
        state.uploadedDocuments = [];
        renderApp();
      }
    });
  }

  const polygonStart = document.getElementById('polygon-start-btn');
  if (polygonStart) {
    polygonStart.addEventListener('click', () => {
      const industry = document.getElementById('startup-industry-select')?.value ?? '';
      const stage = document.getElementById('startup-stage-select')?.value ?? '';
      const site = document.getElementById('startup-site-select')?.value ?? '';
      const q = new URLSearchParams();
      if (industry) q.set('industry', industry);
      if (stage) q.set('stage', stage);
      if (site) q.set('site', site);
      q.set('autoStart', '1');
      window.location.href = `${window.location.origin}/kviz/index.html?${q.toString()}`;
    });
  }

  const pitchDeckUpload = document.getElementById('pitch-deck-upload');
  if (pitchDeckUpload) {
    pitchDeckUpload.addEventListener('click', () => {
      showNotification('Файл загружен и отправлен на анализ', 'success');
    });
  }

  const inviteLinkBtn = document.getElementById('invite-link-btn');
  if (inviteLinkBtn) {
    inviteLinkBtn.addEventListener('click', async () => {
      const u = new URL(window.location.href);
      u.search = '';
      u.hash = '';
      u.searchParams.set('startup', '1');
      try {
        await navigator.clipboard.writeText(u.toString());
        showNotification('Ссылка скопирована', 'success');
      } catch {
        showNotification('Не удалось скопировать ссылку', 'error');
      }
    });
  }

  document.querySelectorAll('.view-project-btn, .project-row').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      if (btn.classList.contains('project-row') && e.target.closest('button')) {
        return;
      }
      if (btn.classList.contains('project-row') && e.target.tagName !== 'BUTTON') {
        const projectId = btn.getAttribute('data-project-id');
        state.selectedProject = mockProjects.find((p) => p.id === projectId);
        state.activeTab = 'documents';
        state.currentPage = 'project';
        renderApp();
      } else if (btn.classList.contains('view-project-btn')) {
        const row = btn.closest('tr');
        const projectId = row?.getAttribute('data-project-id');
        state.selectedProject = mockProjects.find((p) => p.id === projectId);
        state.activeTab = 'documents';
        state.currentPage = 'project';
        renderApp();
      }
    });
  });

  const backToFund = document.getElementById('back-to-fund');
  if (backToFund) {
    backToFund.addEventListener('click', () => {
      state.currentPage = 'fund';
      state.selectedProject = null;
      renderApp();
    });
  }

  document.querySelectorAll('.tab-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.activeTab = btn.getAttribute('data-tab');
      document.querySelectorAll('.tab-btn').forEach((b) => {
        b.classList.remove('tab-active');
        b.classList.add('text-text-secondary');
      });
      btn.classList.add('tab-active');
      btn.classList.remove('text-text-secondary');
      renderApp();
    });
  });

  const exportSummary = document.getElementById('export-summary');
  if (exportSummary) {
    exportSummary.addEventListener('click', () => {
      showNotification('Полный отчёт выгружен', 'success');
    });
  }

  const sendFeedbackBtn = document.getElementById('send-feedback');
  if (sendFeedbackBtn) {
    sendFeedbackBtn.addEventListener('click', () => {
      state.showFeedbackModal = true;
      renderApp();
    });
  }

  const cancelFeedback = document.getElementById('cancel-feedback');
  if (cancelFeedback) {
    cancelFeedback.addEventListener('click', () => {
      state.showFeedbackModal = false;
      renderApp();
    });
  }

  const sendFeedbackSubmit = document.getElementById('send-feedback-btn');
  if (sendFeedbackSubmit) {
    sendFeedbackSubmit.addEventListener('click', () => {
      const text = document.getElementById('feedback-text')?.value;
      if (text?.trim()) {
        state.showFeedbackModal = false;
        showNotification('Ответ отправлен стартапу', 'success');
        renderApp();
      } else {
        showNotification('Введите текст комментария', 'error');
      }
    });
  }

  const aiGenerate = document.getElementById('ai-generate');
  if (aiGenerate) {
    aiGenerate.addEventListener('click', () => {
      const textarea = document.getElementById('feedback-text');
      if (textarea) {
        textarea.value =
          'Благодарим за интерес к нашему фонду. Ваш проект показывает хороший потенциал, однако рекомендуем доработать финансовую модель и переоформить товарный знак на юридическое лицо. Будем рады рассмотреть обновлённые материалы.';
      }
    });
  }

  const switchRole = document.getElementById('switch-role');
  if (switchRole) {
    switchRole.addEventListener('click', () => {
      state.currentRole = state.currentRole === 'startup' ? 'fund' : 'startup';
      state.currentPage = state.currentRole;
      showNotification(`Переключено на роль: ${state.currentRole === 'startup' ? 'Стартап' : 'Фонд'}`, 'info');
      renderApp();
    });
  }

  const logout = document.getElementById('logout');
  if (logout) {
    logout.addEventListener('click', () => {
      state.currentPage = 'login';
      state.currentUser = null;
      renderApp();
    });
  }
}
