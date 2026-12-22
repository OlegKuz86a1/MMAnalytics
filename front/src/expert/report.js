export const documents = {
  1: {title: 'Заявка команды', date: '12 декабря 2026', short: 'Заявка'},
  2: {title: 'Акт приёмки', date: '1 декабря 2026', short: 'Акт А-17'},
  3: {title: 'Счёт на оплату', date: '2 декабря 2026', short: 'Счёт С-17'},
  4: {title: 'Выписка по счёту', date: '14 декабря 2026', short: 'Выписка'}
};

export const topics = {delivery: 'Приёмка', payment: 'Оплата', plan: 'План на 2027 год'};
export const verdicts = {
  confirmed: {label: 'Подтверждено', icon: 'check-circle'},
  unconfirmed: {label: 'Нет подтверждения', icon: 'warning-circle'},
  planned: {label: 'Запланировано', icon: 'calendar-blank'},
  conflict: {label: 'Противоречие', icon: 'warning-circle'}
};

export const versionNames = ['До выписки', 'С выпиской'];
export const sourceIds = version => version === 1 ? [1, 2, 3] : [1, 2, 3, 4];

export function reportVersion(report, version) {
  const part = report?.versions?.[version - 1];
  if (part?.version !== version || !Array.isArray(part.items) || part.items.length !== 3) {
    throw new Error('В отчёте отсутствует версия или вывод.');
  }
  const items = Object.keys(topics).map(key => part.items.find(item => item.key === key));
  const sources = sourceIds(version);
  if (!items.every(item => item && Object.hasOwn(verdicts, item.status) &&
    typeof item.text === 'string' && item.text.trim() &&
    Array.isArray(item.sources) && item.sources.length && item.sources.every(id => sources.includes(id)))) {
    throw new Error('В отчёте не хватает данных или указаны неверные источники.');
  }
  return {version, items, request: typeof part.request === 'string' ? part.request : ''};
}

export function validReport(data) {
  return {
    model: typeof data?.model === 'string' ? data.model : '',
    versions: [reportVersion(data, 1), reportVersion(data, 2)]
  };
}

export function escape(text) {
  return String(text ?? '').replace(/[&<>"']/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[char]);
}
