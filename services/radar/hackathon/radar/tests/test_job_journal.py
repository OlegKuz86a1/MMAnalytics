from radar import job_journal, server


def test_full_result_survives_process_memory_clear(tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'RUNS_DIR', tmp_path)
    monkeypatch.setattr(server, 'JOBS', {})
    row = {'id': 'abc123', 'query': 'Роботы', 'status': 'completed',
           'started': '2026-10-16T07:00:00Z',
           'trends': [{'name': 'Механизм', 'sources': ['https://example.org']}],
           'cost_rub': {'total': 1}, '_request_key': ['private'], 'trace': 'internal'}
    job_journal.save(tmp_path, row)
    restored = server.status('abc123')
    assert restored['trends'] == row['trends']
    assert '_request_key' not in restored and 'trace' not in restored
    assert server.request_history()[0]['cards'] == 1
    assert job_journal.load(tmp_path, '../secret') is None


def test_errors_and_empty_results_are_saved(tmp_path):
    for identity, status in [('a', 'failed'), ('b', 'completed')]:
        job_journal.save(tmp_path, {'id': identity, 'query': 'Тема', 'status': status,
                                   'trends': [], 'error': 'Нет источников'})
    assert len(job_journal.history(tmp_path)) == 2
    assert job_journal.load(tmp_path, 'a')['error'] == 'Нет источников'


def test_interrupted_request_is_not_reported_as_still_running(tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'RUNS_DIR', tmp_path)
    monkeypatch.setattr(server, 'JOBS', {})
    job_journal.save(tmp_path, {'id': 'old', 'query': 'Тема', 'status': 'running'})
    assert server.request_history()[0]['status'] == 'failed'
    assert 'перезапущен' in server.status('old')['error']
