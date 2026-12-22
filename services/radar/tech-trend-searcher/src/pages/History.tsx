import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { fetchHistory, pollSearch, type HistoryRow } from '../api';
import { useApp } from '../state';
import { Button } from '../ui';

const titles = {running: 'В работе', completed: 'Готово', failed: 'Ошибка', needs_query_fix: 'Нужно уточнение'};

export function History() {
  const [rows, setRows] = useState<HistoryRow[]>([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const {setJob, setQuery} = useApp();
  const navigate = useNavigate();
  useEffect(() => { void fetchHistory().then(setRows).catch(e => setError(String(e)))
    .finally(() => setLoading(false)); }, []);
  async function open(row: HistoryRow) {
    try {
      const job = await pollSearch(row.id);
      setJob(job);
      setQuery(job.query);
      navigate(job.status === 'completed' ? '/trends' : '/progress');
    } catch (e) { setError(String(e)); }
  }
  return <>
    <h1>Журнал запросов</h1>
    <p className="tiny">Сохранённые выдачи, источники и результаты проверок. Открытие не запускает новый поиск.</p>
    {error && <p className="err">{error}</p>}
    {loading && <p>Загружаю журнал…</p>}
    {!loading && !rows.length && !error && <p>Сохранённых запросов пока нет.</p>}
    {!!rows.length && <div style={{overflowX: 'auto', marginTop: 24}}><table className="history-table">
      <thead><tr><th>Запрос</th><th>Дата</th><th>Статус</th><th>Карточки</th><th>Время</th><th>Расход</th><th></th></tr></thead>
      <tbody>{rows.map(row => <tr key={row.id}>
        <td>{row.query}</td><td>{row.started ? new Date(row.started).toLocaleString('ru-RU') : '—'}</td>
        <td>{titles[row.status]}</td><td>{row.cards}</td>
        <td>{row.elapsed_seconds === undefined ? '—' : `${row.elapsed_seconds > 0 && row.elapsed_seconds < 1
          ? row.elapsed_seconds.toFixed(2) : Math.round(row.elapsed_seconds)} с`}</td>
        <td>{row.cost_rub ? `${row.cost_rub.total.toFixed(2)} ₽` : '—'}</td>
        <td><Button kind="quiet" onClick={() => void open(row)}>Открыть</Button></td>
      </tr>)}</tbody>
    </table></div>}
  </>;
}
