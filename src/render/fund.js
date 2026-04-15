import { mockProjects } from '../data/mockData.js';
import { formatDate, getStatusColor } from '../utils/helpers.js';
import { renderHeader } from './header.js';
import { renderNotificationsHTML } from '../notifications.js';

export function renderFundDashboard() {
  return `
    <div class="min-h-screen bg-surface">
      ${renderHeader()}
      <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
        <div class="flex items-center justify-between mb-8 slide-up">
          <div>
            <h1 class="text-2xl font-semibold text-text-main mb-2">Панель аналитика</h1>
            <p class="text-text-secondary">Управление проектами и Due Diligence</p>
          </div>
          <div class="flex flex-wrap items-center justify-end gap-3">
            <button
              type="button"
              id="invite-link-btn"
              class="inline-flex items-center gap-2 px-4 py-2 bg-white border border-gray-200 rounded-xl text-sm font-medium text-text-main hover:bg-surface transition-all shadow-soft"
            >
              <i data-lucide="link-2" class="w-4 h-4 shrink-0 text-text-secondary"></i>
              Пригласительная ссылка
            </button>
            <button type="button" class="inline-flex items-center gap-2 px-4 py-2 bg-white border border-gray-200 rounded-xl text-sm font-medium text-text-main hover:bg-surface transition-all shadow-soft">
              <i data-lucide="filter" class="w-4 h-4 shrink-0 text-text-secondary"></i>
              Фильтры
            </button>
          </div>
        </div>
        <div class="grid grid-cols-4 gap-4 mb-8 slide-up" style="animation-delay: 0.1s">
          <div class="bg-white rounded-2xl shadow-soft p-6">
            <div class="flex items-center gap-3 mb-3">
              <div class="w-10 h-10 rounded-full bg-blue-100 flex items-center justify-center">
                <i data-lucide="inbox" class="w-5 h-5 text-blue-600"></i>
              </div>
              <span class="text-text-secondary text-sm">Всего проектов</span>
            </div>
            <div class="text-3xl font-bold text-text-main">${mockProjects.length}</div>
          </div>
          <div class="bg-white rounded-2xl shadow-soft p-6">
            <div class="flex items-center gap-3 mb-3">
              <div class="w-10 h-10 rounded-full bg-yellow-100 flex items-center justify-center">
                <i data-lucide="search" class="w-5 h-5 text-yellow-600"></i>
              </div>
              <span class="text-text-secondary text-sm">На анализе</span>
            </div>
            <div class="text-3xl font-bold text-text-main">${mockProjects.filter((p) => p.status === 'На анализе').length}</div>
          </div>
          <div class="bg-white rounded-2xl shadow-soft p-6">
            <div class="flex items-center gap-3 mb-3">
              <div class="w-10 h-10 rounded-full bg-purple-100 flex items-center justify-center">
                <i data-lucide="users" class="w-5 h-5 text-purple-600"></i>
              </div>
              <span class="text-text-secondary text-sm">Решение ИК</span>
            </div>
            <div class="text-3xl font-bold text-text-main">${mockProjects.filter((p) => p.status === 'Решение ИК').length}</div>
          </div>
          <div class="bg-white rounded-2xl shadow-soft p-6">
            <div class="flex items-center gap-3 mb-3">
              <div class="w-10 h-10 rounded-full bg-green-100 flex items-center justify-center">
                <i data-lucide="check-circle" class="w-5 h-5 text-green-600"></i>
              </div>
              <span class="text-text-secondary text-sm">Завершено</span>
            </div>
            <div class="text-3xl font-bold text-text-main">${mockProjects.filter((p) => p.status === 'Результат').length}</div>
          </div>
        </div>
        <div class="bg-white rounded-2xl shadow-soft slide-up" style="animation-delay: 0.2s">
          <div class="p-6 border-b border-gray-100">
            <h2 class="text-xl font-semibold text-text-main">Все проекты</h2>
          </div>
          <div class="overflow-x-auto">
            <table class="w-full">
              <thead>
                <tr class="bg-surface">
                  <th class="text-left text-sm font-medium text-text-secondary px-6 py-4">Проект</th>
                  <th class="text-left text-sm font-medium text-text-secondary px-6 py-4">ИНН</th>
                  <th class="text-left text-sm font-medium text-text-secondary px-6 py-4">Статус</th>
                  <th class="text-left text-sm font-medium text-text-secondary px-6 py-4">Документы</th>
                  <th class="text-left text-sm font-medium text-text-secondary px-6 py-4">Аналитик</th>
                  <th class="text-left text-sm font-medium text-text-secondary px-6 py-4">Дата подачи</th>
                  <th class="text-left text-sm font-medium text-text-secondary px-6 py-4">Действия</th>
                </tr>
              </thead>
              <tbody>
                ${mockProjects
                  .map(
                    (project, index) => `
                  <tr class="border-t border-gray-50 hover:bg-surface transition-colors cursor-pointer project-row" data-project-id="${project.id}" style="animation-delay: ${index * 0.05}s">
                    <td class="px-6 py-4">
                      <div class="font-medium text-text-main">${project.name}</div>
                      <div class="text-sm text-text-secondary">${project.industry} • ${project.stage_funding}</div>
                    </td>
                    <td class="px-6 py-4 text-text-secondary">${project.inn}</td>
                    <td class="px-6 py-4">
                      <span class="px-3 py-1 ${getStatusColor(project.status)} rounded-full text-sm font-medium">${project.status}</span>
                    </td>
                    <td class="px-6 py-4">
                      <div class="flex items-center gap-2">
                        <div class="w-24 h-2 bg-surface rounded-full overflow-hidden">
                          <div class="h-full bg-primary rounded-full" style="width: ${project.progress}%"></div>
                        </div>
                        <span class="text-sm text-text-secondary">${project.documentsUploaded}/${project.documentsRequired}</span>
                      </div>
                    </td>
                    <td class="px-6 py-4 text-text-secondary">${project.assignedAnalyst}</td>
                    <td class="px-6 py-4 text-text-secondary">${formatDate(project.submittedAt)}</td>
                    <td class="px-6 py-4">
                      <button type="button" class="view-project-btn px-4 py-2 bg-primary hover:bg-primary-hover text-white text-sm rounded-lg font-medium transition-all">
                        Просмотр
                      </button>
                    </td>
                  </tr>
                `
                  )
                  .join('')}
              </tbody>
            </table>
          </div>
        </div>
      </div>
      ${renderNotificationsHTML()}
    </div>
  `;
}
