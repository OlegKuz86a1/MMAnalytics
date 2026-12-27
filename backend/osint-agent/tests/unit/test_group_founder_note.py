from osint_agent.pitchdeck.identity_review import group_founder_note


def test_founder_without_recipient_attribution():
    deck = dict(slides=[dict(number=5, text='Структура группы. ООО «Бета» и АО «Гамма»')])
    cards = {}
    candidates = []
    for i, name in enumerate(('АО «ГК «Альфа»', 'ООО «Бета»', 'АО «Гамма»')):
        card = dict(company=name, inn=str(i), ogrn="reg" + str(i),
                    url="https://checko.ru/company/" + str(i),
                    links=[dict(parent="0")] if i else [])
        cards[str(i)] = card
        if i:
            candidates.append(dict(card, slides=[5]))
    review = dict(group=True, brand="Альфа", candidates=candidates,
                  group_finance={"companies": cards})
    result = group_founder_note(deck, review, "sample.pdf")
    assert result["company"] == cards["0"]["company"]
    assert result["sources"][0]["part"] == 5
    assert {s["url"] for s in result["sources"] if "url" in s} == {
        c["url"] for c in cards.values()
    }
    assert set(result) == {"company", "text", "sources"}
    assert not group_founder_note(deck, dict(review, brand="Другие"), "sample.pdf")
    assert not group_founder_note(deck, dict(review, group=False), "sample.pdf")
    assert not group_founder_note(deck, dict(review, candidates=candidates[:1]*2), "sample.pdf")
    candidates[0]["later"] = True
    assert not group_founder_note(deck, review, "sample.pdf")
    candidates[0]["later"] = False
    candidates[0]["ogrn"] = "mismatch"
    assert not group_founder_note(deck, review, "sample.pdf")
    candidates[0]["ogrn"] = cards["1"]["ogrn"]
    deck["slides"][0]["text"] = 'Структура группы. ООО «Бета» и АО «Гамма плюс»'
    assert not group_founder_note(deck, review, "sample.pdf")
