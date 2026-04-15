import { state } from '../state.js';

export function renderHeader() {
  return `
    <header class="bg-white/80 backdrop-blur-md border-b border-gray-100 sticky top-0 z-40">
      <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div class="flex items-center justify-between h-16">
          <div class="flex items-center gap-2.5 min-w-0">
            <img
              src="/logo-macromind.png"
              alt=""
              width="36"
              height="36"
              class="h-8 w-8 sm:h-9 sm:w-9 shrink-0 rounded-lg object-contain shadow-sm ring-1 ring-black/[0.06]"
              decoding="async"
            />
            <span class="text-lg font-semibold text-text-main truncate">MacroMindAnalytics</span>
          </div>
          <div class="flex items-center gap-4">
            <button id="switch-role" type="button" class="px-4 py-2 text-sm text-text-secondary hover:text-text-main transition-colors">
              <i data-lucide="repeat" class="w-4 h-4 inline mr-1"></i>
              ${state.currentRole === 'startup' ? 'Переключиться на Фонд' : 'Переключиться на Стартап'}
            </button>
            <div class="flex items-center gap-3 pl-4 border-l border-gray-100">
              <div class="w-8 h-8 rounded-full bg-gradient-to-br from-primary to-secondary flex items-center justify-center text-white text-sm font-medium">
                ${state.currentRole === 'startup' ? 'С' : 'Ф'}
              </div>
              <button id="logout" type="button" class="text-sm text-text-secondary hover:text-text-main transition-colors">
                <i data-lucide="log-out" class="w-4 h-4"></i>
              </button>
            </div>
          </div>
        </div>
      </div>
    </header>
  `;
}
