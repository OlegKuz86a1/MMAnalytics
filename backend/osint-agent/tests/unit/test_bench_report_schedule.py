import sqlite3
from contextlib import closing

from scripts.bench_report_schedule import gates, intervals_seconds, journal_stats


def test_faster_run_must_preserve_supplier_checks_and_recipient():
    old = dict(
        identity=True, chapters=9, audited=True, cross=True, uncited=0, slide_errors=0,
        successful_research=True, supply_partial=False, recipient="named", reviewed_facts=9,
        fields=10, direct=0, suppliers=1, direct_peers=1, direct_rivals=1, supplies=1,
    )
    new = dict(old, seconds=1000)
    pair = dict(before=old, after=new, coverage=dict(lost=0, same_identity=True), elapsed=1001)
    assert all(gates(pair).values())
    for loss in (dict(supply_partial=True), dict(recipient="unknown"), dict(direct_peers=0)):
        assert not gates(dict(pair, after=dict(new, **loss)))["comparable"]


def test_exclude_nested_wait():
    assert intervals_seconds([(5, 6), (0, 4), (1, 2), (3, 5), (10, 11)]) == 7
    assert intervals_seconds([]) == 0


def test_only_count_repeated_success_in_current_edition(tmp_path):
    assert journal_stats(tmp_path) == {}
    with closing(sqlite3.connect(tmp_path / "research.sqlite3")) as db, db:
        db.executescript("""
            CREATE TABLE active(run, state, started);
            INSERT INTO active VALUES (2,'published',0);
            CREATE TABLE steps(run, name, inputs, state, started, ended, reason);
            INSERT INTO steps VALUES
                (1,'one','a','done',0,99,NULL),
                (2,'one','a','failed',1,2,NULL),
                (2,'one','a','done',2,5,NULL),
                (2,'one','b','done',3,6,NULL),
                (2,'two','a','done',6,7,NULL),
                (2,'one','a','done',7,8,NULL),
                (2,'one','a','done',8,8,'reused'),
                (2,'one','a','working',9,NULL,NULL);
        """)
    stats = journal_stats(tmp_path)
    assert stats["finished"] == 5
    assert stats["repeated_after_success"] == {"one": 1}
    assert stats["recorded_seconds"] == 7


def test_more_fields_cannot_offset_losing_an_answer():
    from scripts.bench_report_schedule import compare

    old = dict(fields={"buyer", "price"}, answered=set(), registry_id=None)
    new = dict(old, fields={"buyer", "support", "cost"})
    change = compare(old, new)
    assert change["lost_fields"] == 1
    assert change["gained_fields"] == 2
