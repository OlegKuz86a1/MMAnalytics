import { state } from '../state.js';

export function renderLoginPage() {
  return `
    <div class="min-h-screen flex items-center justify-center bg-gradient-to-br from-white via-surface to-primary-light">
      <div class="w-full max-w-md p-8">
        <div class="text-center mb-8 slide-up">
          <h1 class="text-3xl font-semibold text-text-main mb-2">MacroMindAnalytics</h1>
          <p class="text-text-secondary">Платформа автоматизации Due Diligence</p>
        </div>
        <div class="bg-white rounded-2xl shadow-soft p-8 slide-up" style="animation-delay: 0.1s">
          <div class="flex gap-2 mb-6 p-1 bg-surface rounded-xl">
            <button type="button" id="role-startup" class="flex-1 py-2 px-4 rounded-lg text-sm font-medium transition-all ${state.currentRole === 'startup' ? 'bg-white shadow text-primary' : 'text-text-secondary hover:text-text-main'}">
              <i data-lucide="rocket" class="w-4 h-4 inline mr-2"></i>Стартап
            </button>
            <button type="button" id="role-fund" class="flex-1 py-2 px-4 rounded-lg text-sm font-medium transition-all ${state.currentRole === 'fund' ? 'bg-white shadow text-secondary' : 'text-text-secondary hover:text-text-main'}">
              <i data-lucide="briefcase" class="w-4 h-4 inline mr-2"></i>Фонд
            </button>
          </div>
          <div class="space-y-4">
            <div>
              <label class="block text-sm font-medium text-text-main mb-2">Email</label>
              <input type="email" id="login-email" value="demo@macromind.ai" class="input-field w-full px-4 py-3 border border-gray-200 rounded-xl focus:outline-none focus:ring-2 focus:ring-primary focus:border-transparent transition-all" placeholder="name@company.com">
            </div>
            <div>
              <label class="block text-sm font-medium text-text-main mb-2">Пароль</label>
              <input type="password" id="login-password" value="demo123" class="input-field w-full px-4 py-3 border border-gray-200 rounded-xl focus:outline-none focus:ring-2 focus:ring-primary focus:border-transparent transition-all" placeholder="••••••••">
            </div>
            ${
              state.currentRole === 'startup'
                ? `
            <div class="flex items-start gap-3 pt-1">
              <input type="checkbox" id="ai-registry-consent" class="mt-1 h-4 w-4 shrink-0 rounded border-gray-300 text-primary focus:ring-primary focus:ring-offset-0 cursor-pointer" />
              <div class="text-sm text-text-secondary leading-relaxed">
                <label for="ai-registry-consent" class="cursor-pointer">
                  Разрешаю ИИ-обработку данных реестров для авто-оценки рисков. Понимаю, что вывод влияет на решение о партнёрстве. Доступна ручная проверка.
                </label>
                <button type="button" id="ai-consent-info-btn" class="inline-flex items-center justify-center min-w-[1.5rem] text-primary font-semibold hover:underline ml-0.5 align-baseline" aria-label="Подробнее об ИИ-обработке">[?]</button>
              </div>
            </div>
            `
                : ''
            }
            <button type="button" id="login-btn" class="login-btn w-full py-3 px-4 bg-primary hover:bg-primary-hover disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:bg-primary text-white font-medium rounded-xl transition-all shadow-soft" ${state.currentRole === 'startup' ? 'disabled' : ''}>
              Войти
            </button>
          </div>
          <div class="mt-6 p-4 bg-surface rounded-xl">
            <p class="text-xs text-text-secondary text-center mb-2">Демо доступ</p>
            <div class="flex justify-center gap-4 text-xs">
              <span class="text-text-main"><strong>Email:</strong> demo@macromind.ai</span>
              <span class="text-text-main"><strong>Пароль:</strong> demo123</span>
            </div>
          </div>
          <div class="mt-6 text-center">
            <a href="#" class="text-sm text-primary hover:underline">Забыли пароль?</a>
          </div>
        </div>
        <div class="mt-8 text-center text-xs text-text-light">
          <p>© 2026 MacroMindAnalytics. Все права защищены.</p>
        </div>
      </div>
      ${
        state.showAiConsentModal
          ? `
      <div class="fixed inset-0 z-[100] flex items-center justify-center p-4 bg-black/40 backdrop-blur-sm" id="ai-consent-modal-overlay" role="dialog" aria-modal="true" aria-labelledby="ai-consent-modal-title">
        <div id="ai-consent-modal-panel" class="bg-white rounded-2xl shadow-soft max-w-md w-full p-6 relative slide-up border border-gray-100">
          <h3 id="ai-consent-modal-title" class="text-lg font-semibold text-text-main mb-3 pr-8">ИИ-обработка данных</h3>
          <button type="button" id="ai-consent-modal-close-x" class="absolute top-4 right-4 p-2 rounded-lg text-text-secondary hover:bg-surface hover:text-text-main transition-colors" aria-label="Закрыть">
            <i data-lucide="x" class="w-5 h-5"></i>
          </button>
          <p class="text-sm text-text-secondary leading-relaxed">
            Платформа использует ИИ для анализа данных из ЕГРЮЛ, судебных баз и иных открытых источников.
            Алгоритм формирует скоринговую оценку и рекомендации.
          </p>
          <button type="button" id="ai-consent-modal-ok" class="mt-6 w-full py-3 px-4 bg-primary hover:bg-primary-hover text-white font-medium rounded-xl transition-all shadow-soft">
            Понятно
          </button>
        </div>
      </div>
      `
          : ''
      }
    </div>
  `;
}
