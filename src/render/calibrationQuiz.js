/** Блок «Расскажите о проекте» на дашборде стартапа. Полный UI — /kviz/index.html */

const INDUSTRY_OPTIONS = [
  ['', 'Выберите...'],
  ['hardware', 'Hardware / Производство'],
  ['biotech', 'Биотехнологии / Фарма'],
  ['chemicals', 'Химия / Нефтехимия'],
  ['it', 'IT / Софт / AI'],
  ['food', 'Пищепром'],
  ['materials', 'Новые материалы'],
  ['energy', 'Энергетика'],
  ['other', 'Другое'],
];

const STAGE_OPTIONS = [
  ['', 'Выберите...'],
  ['idea', 'Идея / Лабораторное исследование'],
  ['prototype', 'Закончен НИОКР / Прототип'],
  ['pilot', 'Пилотное внедрение'],
  ['series', 'Опытное / серийное производство'],
];

const SITE_OPTIONS = [
  ['', 'Выберите...'],
  ['none', 'Нет / в поиске'],
  ['existing', 'Есть готовая площадка'],
  ['reconstruction', 'Требует реконфигурации'],
];

function optionsHtml(opts) {
  return opts.map(([v, label]) => `<option value="${v}">${label}</option>`).join('');
}

export function renderCalibrationQuiz() {
  return `
    <div id="calibration-quiz-block" class="mb-8 slide-up" style="animation-delay: 0.02s">
      <div class="rounded-2xl p-[2px] shadow-soft" style="background: linear-gradient(135deg, #0071e3, #5856d6, #7c3aed);">
        <div class="bg-white rounded-[14px] p-6 sm:p-8">
          <div class="flex flex-col sm:flex-row items-start gap-4">
            <div class="flex-shrink-0 w-12 h-12 bg-gradient-to-br from-amber-400 to-orange-500 rounded-xl flex items-center justify-center">
              <i data-lucide="zap" class="w-6 h-6 text-white"></i>
            </div>
            <div class="flex-1 min-w-0 w-full">
              <h2 class="text-xl sm:text-2xl font-semibold text-text-main mb-2">Расскажите о проекте</h2>
              <p class="text-text-secondary mb-6">Ответьте на 3 вопроса — система адаптирует сценарий экспертизы под вашу стадию и профиль</p>
              <div class="grid grid-cols-1 md:grid-cols-3 gap-6 mb-6">
                <div>
                  <label class="block text-sm font-medium text-text-main mb-2">Отрасль / профиль</label>
                  <select id="startup-industry-select" class="input-field w-full px-4 py-3 border border-gray-200 rounded-xl bg-white text-sm text-text-main">
                    ${optionsHtml(INDUSTRY_OPTIONS)}
                  </select>
                </div>
                <div>
                  <label class="block text-sm font-medium text-text-main mb-2">Стадия проекта</label>
                  <select id="startup-stage-select" class="input-field w-full px-4 py-3 border border-gray-200 rounded-xl bg-white text-sm text-text-main">
                    ${optionsHtml(STAGE_OPTIONS)}
                  </select>
                </div>
                <div>
                  <label class="block text-sm font-medium text-text-main mb-2">Производственная площадка</label>
                  <select id="startup-site-select" class="input-field w-full px-4 py-3 border border-gray-200 rounded-xl bg-white text-sm text-text-main">
                    ${optionsHtml(SITE_OPTIONS)}
                  </select>
                </div>
              </div>
              <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                <p class="text-sm text-text-secondary flex items-center gap-2">
                  <i data-lucide="info" class="w-4 h-4 shrink-0 text-text-secondary"></i>
                  Можно пропустить — получите универсальный сценарий
                </p>
                <button type="button" id="polygon-start-btn" class="btn-primary inline-flex items-center justify-center gap-2 px-6 py-3 bg-primary hover:bg-primary-hover text-white font-medium rounded-xl shadow-soft transition-all whitespace-nowrap">
                  <span>Продолжить</span>
                  <i data-lucide="arrow-right" class="w-5 h-5"></i>
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  `;
}
