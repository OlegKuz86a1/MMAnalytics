from osint_agent.pitchdeck import room_draft


async def test_ballot_only_uses_allowed_source_lines():
    class Reader:
        async def chat_json(self, prompt, *, schema, max_tokens):
            allowed = schema["properties"]["items"]["items"]["properties"]["field"]["enum"]
            assert allowed == ["agenda"]
            return {
                "items": [
                    {"field": "Вопросы для голосования", "line": 1},
                    {"field": "agenda", "line": 1},
                    {"field": "Член комитета", "line": 2},
                    {"field": "person", "line": 2},
                    {"field": "agenda", "line": 78},
                    {"field": "Вопросы", "line": 2},
                ]
            }

    docs = [dict(name="Test.docx", pages=[dict(number=1, text="План закупок.\nЛишняя строка.")])]
    draft = await room_draft.prepare(Reader(), "ballot", docs)
    assert list(draft["fields"]) == ["agenda"]
    value = draft["fields"]["agenda"]
    assert (
        value.startswith("План закупок.")
        and value.count("Test.docx") == 1
        and "Лишняя" not in value
    )
    assert "enum" not in room_draft.SCHEMA["properties"]["items"]["items"]["properties"]["field"]
