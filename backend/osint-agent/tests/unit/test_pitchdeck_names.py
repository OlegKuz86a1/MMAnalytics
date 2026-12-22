import json

from osint_agent.pitchdeck.entities import extract_entities, registration_flags
from osint_agent.pitchdeck.models import Slide
from osint_agent.pitchdeck.red_flags import detect_red_flags
from osint_agent.pitchdeck.references import attach_references


def test_people_roles_and_aliases():
    slides = [
        Slide(number=1, text="РОБОТЕХ robotech"),
        Slide(
            number=2,
            text="ООО «Роботех»\nОснователь (Участник 1)\nПошвин Е.В.\n"
            "Компании Инвестора Фонда Основателя Здания\nООО «Роботех»",
        ),
        Slide(number=3, text="Пошвин Евгений\nОснователь\nСатдинов Денис\nЗам. директора"),
        Slide(number=4, text='ООО "РОБОТЕХ"\nФонд «Восход»'),
    ]
    entities = extract_entities(slides)
    people = {e.text: e.slides for e in entities if e.kind == "person"}
    assert people == {"Пошвин Евгений": [2, 3], "Сатдинов Денис": [3]}
    orgs = {e.text: e.slides for e in entities if e.kind == "organization"}
    assert orgs == {"ООО «Роботех»": [1, 2, 4], "Фонд «Восход»": [4]}


def test_ambiguous_names_stay_distinct():
    text = "ООО «Спектр»\nАО «Спектр»\nИванов Пётр\nИванов Павел\nИванов П.А."
    result = extract_entities([Slide(number=1, text=text)])
    assert {"ООО «Спектр»", "АО «Спектр»", "Иванов Пётр", "Иванов Павел", "Иванов П.А."} <= {
        e.text for e in result
    }


def test_conflicting_registrations_only_for_explicit_pair():
    a = Slide(number=3, text="ООО «Роботех» (ОГРН: 1195958036482) ООО «ННТЦ» (ОГРН: 1125476062029)")
    b = Slide(number=23, text='ООО\n"РОБОТЕХ" (ОГРН:\n1125476062029)')
    assert not registration_flags([a])
    flags = [f for f in detect_red_flags([], [a, b]) if f.rule == "ogrn_conflict"]
    assert len(flags) == 1 and flags[0].slides == [3, 23]
    assert "1195958036482" in flags[0].detail and "1125476062029" in flags[0].detail


def test_invalid_checksum_is_not_presented_as_registration():
    slide = Slide(number=7, text="ОГРН 1195958036483")
    assert not [e for e in extract_entities([slide]) if e.kind == "ogrn"]
    assert registration_flags([slide])[0].rule == "ogrn_invalid"


def test_references_are_optional_and_must_be_https(tmp_path):
    numbers = [{"kind": "ogrn", "text": n} for n in ("1195958036482", "1125476062029")]
    path = tmp_path / "sources.json"
    attach_references(numbers, path)
    assert all(n["checksum_valid"] and "reference" not in n for n in numbers)
    ref = dict(company="ООО «Роботех»", inn="5905062274", source="Сайт", checked_on="2026-12-17")
    path.write_text(
        json.dumps(
            {
                "1195958036482": dict(ref, url="https://robotech.digital/contacts/"),
                "1125476062029": dict(ref, url="javascript:alert(1)"),
            }
        )
    )
    attach_references(numbers, path)
    assert numbers[0]["reference"]["inn"] == "5905062274"
    assert "reference" not in numbers[1]
