"""Local drafts only. Never copy a vote, a recipient list or signatures from evidence."""

from datetime import datetime
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from docx.shared import Pt

ACTIONS = {"call": "Созыв", "update": "Обновление материалов", "shift": "Перенос срока"}
NOTICE = {
    "call": "Уведомление о созыве",
    "update": "Уведомление об обновлении материалов",
    "shift": "Уведомление о переносе срока",
}


def due(state):
    value = state["deadline"]
    if not value:
        return "[Срок требует подтверждения]"
    return (
        datetime.fromisoformat(value).strftime("%d.%m.%Y до %H:%M")
        + " ("
        + state["profile"]["zone"]
        + ")"
    )


def issue_lines(agenda):
    return "\n".join(f"{n}. {v}" for n, v in enumerate(agenda, 1)) or "[Уточнить повестку]"


def letter(state):
    profile = state["profile"]
    data = state["input"]
    action = data["action"]
    title = f"{profile['committee']} № {data['number']}"
    subject = f"{profile['name']}. {title}. {ACTIONS[action]}. {state['deal_name']}"
    attachments = [NOTICE[action], "Именной бюллетень", "Проект протокола"]
    if data["opinion"]:
        attachments.append("Форма особого мнения")
    text = [
        profile["greeting"],
        f"{NOTICE[action]}. {title}.\n{state['deal_name']}. {data['purpose']}",
    ]
    if data["reason"]:
        text.append(data["reason"])
    elif action != "call":
        text.append("[Укажите, что изменилось]")
    text.extend(
        [
            "Повестка дня\n" + issue_lines(state["agenda"]),
            "Форма заседания — " + profile["mode"] + ".",
            "Срок приёма голосов — " + due(state) + ".\n" + profile["reply"],
            "Вложения для участника\n" + issue_lines(attachments),
        ]
    )
    linked = [f["name"] for f in state["files"] if f["link"]]
    if linked or data["url"]:
        text.append(
            "Материалы по ссылке\n"
            + (data["url"] or "[Добавьте ссылку]")
            + ("\n" + issue_lines(linked) if linked else "")
        )
    text.extend([profile["footer"], profile["signature"]])
    if manager := state.get("manager"):
        text.append(manager["role"] + " — " + manager["name"])
    return {
        "subject": subject,
        "text": "\n\n".join(x for x in text if x),
        "attachments": attachments,
        "linked": linked,
    }


def bundle(state):
    """One clearly labelled internal archive. No mail headers, original files or network."""
    data = state["input"]
    profile = state["profile"]
    output = BytesIO()

    def create(title):
        doc = Document()
        doc.styles["Normal"].font.size = Pt(11)
        doc.sections[0].header.paragraphs[0].text = "ЧЕРНОВИК ДЛЯ ПРОВЕРКИ"
        doc.sections[0].footer.paragraphs[0].text = (
            f"{profile['name']}   /   {profile['committee']} № {data['number']}"
            f"   /   Редакция {state['edition']}"
        )
        doc.add_heading(title, 0)
        if manager := state.get("manager"):
            doc.add_paragraph(manager["role"] + " — " + manager["name"])
        doc.add_paragraph(f"{profile['committee']} № {data['number']}. {state['deal_name']}")
        doc.add_paragraph(data["purpose"])
        doc.add_paragraph("Форма заседания — " + profile["mode"] + ".")
        doc.add_paragraph("Срок приёма голосов — " + due(state) + ".")
        return doc

    def put(filename, doc):
        buf = BytesIO()
        doc.save(buf)
        z.writestr(filename + ".docx", buf.getvalue())

    def questions(doc, mode):
        if not state["agenda"]:
            doc.add_paragraph("[Уточнить повестку]")
        for n, question in enumerate(state["agenda"], 1):
            doc.add_heading(f"{n}. {question}", level=2)
            decisions = data["motions"]
            motion = decisions[n - 1] if n <= len(decisions) else ""
            doc.add_paragraph("Проект решения. " + (motion or "[Согласовать формулировку]"))
            if mode == "ballot":
                doc.add_paragraph("☐ За          ☐ Против          ☐ Воздержался")
            if mode == "minutes":
                doc.add_paragraph("За ____    Против ____    Воздержались ____")
                doc.add_paragraph("Итог __________________________________________")

    with ZipFile(output, "w", compression=ZIP_DEFLATED) as z:
        z.writestr(
            "00_Черновик письма.txt", state["letter"]["subject"] + "\n\n" + state["letter"]["text"]
        )
        doc = create(NOTICE[data["action"]])
        if data["reason"]:
            doc.add_paragraph(data["reason"])
        questions(doc, "notice")
        doc.add_paragraph(profile["reply"])
        if state["letter"]["linked"] or data["url"]:
            doc.add_paragraph("Материалы. " + (data["url"] or "[Добавьте ссылку]"))
            doc.add_paragraph(issue_lines(state["letter"]["linked"]))
        put("01_Уведомление", doc)
        doc = create("Проект протокола")
        doc.add_paragraph("Состав по профилю фонда")
        doc.add_paragraph(issue_lines([v["name"] for v in profile["members"]]))
        doc.add_paragraph("Участвовали _____________________  Кворум _______________")
        questions(doc, "minutes")
        doc.add_paragraph("Особые мнения и поручения __________________________")
        doc.add_paragraph("Председатель _________________   Секретарь ______________")
        put("02_Проект протокола", doc)
        if data["opinion"]:
            doc = create("Особое мнение")
            doc.add_paragraph("Участник ______________________")
            doc.add_paragraph("Вопрос ________________________")
            doc.add_paragraph("Мнение и основания ________________________________________")
            doc.add_paragraph("Дата ______________   Подпись _________________________")
            put("03_Особое мнение", doc)
        for i, member in enumerate(profile["members"], 1):
            doc = create("Бюллетень для голосования")
            doc.add_paragraph("Участник — " + member["name"])
            doc.add_paragraph("Отметьте один вариант по каждому вопросу.")
            questions(doc, "ballot")
            doc.add_paragraph(profile["reply"])
            doc.add_paragraph("Дата ______________   Подпись _________________________")
            put(f"Бюллетени/{i:02d}_Бюллетень", doc)
    return output.getvalue()
