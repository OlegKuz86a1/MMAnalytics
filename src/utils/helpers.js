export function generateId() {
  return 'id-' + Math.random().toString(36).slice(2, 11);
}

export function formatDate(dateStr) {
  if (!dateStr) return '-';
  const date = new Date(dateStr);
  return date.toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' });
}

export function getStatusColor(status) {
  const colors = {
    'Заявка принята': 'bg-blue-100 text-blue-700',
    'На анализе': 'bg-yellow-100 text-yellow-700',
    'Решение ИК': 'bg-purple-100 text-purple-700',
    Результат: 'bg-green-100 text-green-700',
  };
  return colors[status] || 'bg-gray-100 text-gray-700';
}

export function getRiskColor(severity) {
  const colors = {
    high: 'bg-red-100 text-red-700 border-red-200',
    medium: 'bg-yellow-100 text-yellow-700 border-yellow-200',
    low: 'bg-green-100 text-green-700 border-green-200',
  };
  return colors[severity] || 'bg-gray-100 text-gray-700';
}

export function getRiskIcon(severity) {
  const icons = { high: '🔴', medium: '🟡', low: '🟢' };
  return icons[severity] || '⚪';
}

export function getVerificationBadge(verification) {
  const badges = {
    confirmed:
      '<span class="inline-flex items-center gap-1 px-2 py-1 bg-green-100 text-green-700 text-xs rounded-full"><i data-lucide="check-circle" class="w-3 h-3"></i>Подтверждено</span>',
    from_applicant:
      '<span class="inline-flex items-center gap-1 px-2 py-1 bg-blue-100 text-blue-700 text-xs rounded-full"><i data-lucide="info" class="w-3 h-3"></i>От заявителя</span>',
    unconfirmed:
      '<span class="inline-flex items-center gap-1 px-2 py-1 bg-red-100 text-red-700 text-xs rounded-full"><i data-lucide="alert-triangle" class="w-3 h-3"></i>Не подтверждено</span>',
  };
  return badges[verification] || '';
}

export function renderContentWithCitations(content) {
  return content.replace(
    /\[(\d+)\]/g,
    '<sup class="text-primary cursor-pointer hover:underline" data-citation="$1">[$1]</sup>'
  );
}

export function getRiskCategoryLabel(category) {
  const labels = {
    legal: 'Юридический',
    domain: 'Домен',
    financial: 'Финансовый',
    team: 'Команда',
    technology: 'Технологический',
    resource: 'Ресурсный (сырье)',
    personnel: 'Кадровый',
    regulatory: 'Регуляторный',
    infrastructure: 'Инфраструктурный',
    equipment: 'Оборудование',
  };
  return labels[category] || category;
}
