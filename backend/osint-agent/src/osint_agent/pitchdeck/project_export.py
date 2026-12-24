"""Word export of exactly the approved snapshot, including citations."""

from datetime import datetime, timezone
from io import BytesIO
from urllib.parse import urlsplit

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from ..research.evidence import public_url


def citation(para, answer):
    para.add_run(" · " + answer.get("place", "")).italic = True
    url = answer.get("url")
    if url:
        ref = OxmlElement("w:hyperlink")
        ref.set(qn("r:id"), para.part.relate_to(url, RT.HYPERLINK, is_external=True))
        run = para.add_run(" " + url)
        run.font.color.rgb = RGBColor.from_string("224A83")
        run.underline = True
        ref.append(run._r)
        para._p.append(ref)
    else:
        para.add_run(" · " + answer["file"]).italic = True


def technical_item(doc, item):
    src = item["source"]
    doc.add_paragraph(" · ".join(filter(None, [
        item["relation"], item["label"], item.get("model")
    ]))).runs[0].bold = True
    citation(doc.add_paragraph(src["quote"].replace("\x02", "")), src)
    if src.get("copy"):
        doc.add_paragraph("Поисковая выдержка. Сверьте с оригиналом.")
    if src.get("ocr"):
        doc.add_paragraph("Текст со скана. Проверьте числа на изображении.")


def technical(doc, profile):
    doc.add_heading("Технический профиль продукта", 2)
    doc.add_paragraph(
        f"Документов проекта · {profile['files']}. "
        f"Открыто страниц и файлов компании · {profile['read']}. "
        f"Поисковых выдержек · {profile['copies']}."
    )
    if not profile["complete"]:
        doc.add_paragraph("Часть источников проверить не удалось.")
    if not profile["items"]:
        doc.add_paragraph("Недостаточно информации. Добавьте паспорт продукта или протокол испытаний.")
    for item in profile["items"]:
        technical_item(doc, item)
    if c := profile.get("comparison"):
        doc.add_paragraph(
            f"Сопоставлено с профилем · {c['checked']} из {c['total']} условий. "
            f"Связей с характеристиками · {c['linked']}. По категории продукта · {c['direct']}. "
            f"По смежным заказам · {c['linked']-c['direct']}. "
            f"Дополнительных связей по условиям без ответа в документах · {c['added']}."
        )
        doc.add_paragraph(f"Условия со ссылками на сведения о продукте · {c['baseline']} → "
                          f"{c['baseline'] + c['added']}. "
                          "Связь с характеристикой ещё не гарантирует выполнение условия.")
        if not c["complete"]:
            doc.add_paragraph("Сопоставление завершено частично.")


def reverse_search(doc, market, profile):
    result = market.get("reverse")
    if not result:
        return
    doc.add_heading("Обратный поиск по техническому профилю", 3)
    if result.get("error"):
        doc.add_paragraph(result["error"])
        return
    b = result["before"]
    doc.add_paragraph(
        f"Проверено дополнительно · {result['checked']} из {result['selected']}. "
        f"По категории продукта · {b['contracts']} → {market['contracts']}. "
        f"Заказчиков · {b['buyers']} → {market['buyers']}. "
        f"Смежные закупки · {b['related']} → {market['related']}. "
        f"Новых поставщиков с установленным ИНН · {len(result['new_suppliers'])}. "
        f"Прямых конкурентов с совпадением по ИНН в договорах · {len(result['direct'])}."
    )
    for item in result["catalogue"]:
        doc.add_paragraph(f"Совпало обозначение модели · {item['code']} · {item['name']}. "
                          "Это не устанавливает продавца или полную комплектацию.")
        citation(doc.add_paragraph(item["quote"]), dict(url=item["url"], place="ЕИС № " + item["reg"]))
        citation(doc.add_paragraph(item["source"]), dict(url=item["reference"], place="Описание у компании"))
    if result.get("fallback"):
        doc.add_paragraph("Модель не предложила запросов. Использовали слова из документов проекта.")
    if result.get("unlinked"):
        doc.add_paragraph(f"Исключено после проверки связи с профилем · {result['unlinked']}.")
    if result["batches"] != market["batches"]:
        doc.add_paragraph("Между проверками архив обновился.")
    if result["capped"]:
        doc.add_paragraph("Проверили часть совпадений.")
    for d in result["direct"]:
        par = doc.add_paragraph(d["name"] + " · ИНН " + d["inn"] + " · " + ", ".join(d["orders"]))
        citation(par, dict(url=d["url"], place="Реквизиты"))
        citation(par, dict(url=d["proof"], place="Продукт конкурента"))
    doc.add_paragraph("Запросы по профилю помогают найти договоры. Соответствие условиям требует отдельной проверки.")
    for n, card in enumerate((profile or {}).get("items", []), 1):
        phrases = [q["phrase"] for q in result["queries"] if q.get("anchor") == n]
        if phrases:
            citation(doc.add_paragraph(card["relation"] + " · " + ", ".join(phrases)), card["source"])


def compare_products(doc, intel):
    result = intel.get("product_comparison")
    if not result:
        return
    doc.add_heading("Сравнение с продуктом проекта", 2)
    if result.get("error"):
        doc.add_paragraph(result["error"])
        return
    doc.add_paragraph(
        f"Прямых конкурентов по рыночным данным · {result['prior']}. "
        f"Общая функция подтверждена у {len(result['direct'])}. "
        "Сходство по отдельным признакам не гарантирует взаимозаменяемости."
    )
    if not result["complete"]:
        doc.add_paragraph("Сравнение функций завершено частично.")
    for row in result["offers"]:
        fact = row["match"]
        if not fact:
            if row["category"] == "direct":
                doc.add_paragraph(row["name"] + " · нужна дополнительная техническая проверка.")
            continue
        doc.add_heading(row["name"] + " · " + fact["axis"], 3)
        doc.add_paragraph(row["title"] + ". " + row["reason"])
        if not fact["strong"]:
            doc.add_paragraph("Частичное сходство. Проверьте охват функции.")
        technical_item(doc, fact["project"])
        citation(doc.add_paragraph(fact["other"]["quote"]), fact["other"])
    for lead in result.get("candidates", []):
        doc.add_paragraph("Проверить конкурента · " + lead["name"] + " · " +
                          lead["code"] + ". " + lead["reason"])
    for spec in result["specs"]:
        doc.add_heading(" · ".join([spec["code"], *spec["names"]]), 3)
        doc.add_paragraph(spec["conclusion"] + ". " + " ".join(spec["limits"]))
        seen = set()
        for row in spec["rows"]:
            doc.add_paragraph(f"{row['field']} · {row['left']} ↔ {row['right']}. "
                              + (f"Совпало · {row['common']}" if row["same"] else "Различаются"))
            if row["project"]["source"]["quote"] not in seen:
                technical_item(doc, row["project"])
                seen.add(row["project"]["source"]["quote"])
        other = spec["rows"][0]["other"]
        citation(doc.add_paragraph(other["quote"]), other)
    if result["links"] is None:
        doc.add_paragraph("База связей временно недоступна.")
    if result["links"]:
        doc.add_heading("Связи изделий, изготовителей, заказчиков и поставщиков", 2)
        doc.add_paragraph("Упоминания могут включать ремонт и комплектующие. В оценку спроса эти числа не входят.")
    for group in result["links"] or []:
        doc.add_paragraph(f"{group['code']} · договоров {group['contracts']}, "
                          f"заказчиков {group['buyers']}, известных поставщиков {group['suppliers']}.")
        for a in group["origins"]:
            origin = "назван в договоре" if a["basis"] == "order" else "по каталогам"
            citation(doc.add_paragraph(a["name"] + " · " + origin), dict(url=a["url"], place=a["reg"]))
        for item in group["examples"]:
            seller = item["seller"] + " " + item["inn"] if item["inn"] else "нет сведений"
            doc.add_paragraph(item["buyer"] + " · поставщик по договору · " + seller)
            citation(doc.add_paragraph(item["quote"]), dict(url=item["url"], place=item["reg"]))


def manufacturers(doc, intel):
    more = intel.get("eis_223")
    if more:
        doc.add_heading("Дополнительная проверка по 223-ФЗ", 2)
        if more.get("previous_version"):
            doc.add_paragraph(
                f"Сравнение с версией {more['previous_version']} · договоры "
                f"{more['previous']} → {more['combined']}, заказчики "
                f"{more['previous_buyers']} → {more['buyers']}. "
                "Ниже приведён результат всех дополнительных проверок по 223-ФЗ."
            )
        if more.get("error"):
            doc.add_paragraph(more["error"])
        else:
            doc.add_paragraph(
                f"Архив 223-ФЗ на {more['date']} · договоров {sum(more['years'].values())}. "
                f"Дополнительно проверено {more['checked']} из {more['selected']}. "
                f"По категории продукта · {more['prior']} → {more['combined']}. "
                f"Заказчики · {more['buyers_before']} → {more['buyers']}. "
                f"Новых смежных закупок · {more['related']}. "
                "Далее показана основная выборка до дополнительной проверки."
            )
            if not more["complete"]:
                doc.add_paragraph("Часть договоров не удалось проверить.")
            for row in more["entries"]:
                source = dict(url=row["url"], place="ЕИС № " + row["reg"])
                kind = "По категории продукта" if row["kind"] == "product" else "Смежная закупка"
                doc.add_paragraph(f"{kind} · {row['date']} · {row['buyer_name'] or row['buyer']}")
                citation(doc.add_paragraph(row["quote"]), source)
    result = intel.get("eis_makers")
    if not result:
        return
    doc.add_heading("Производители и разработчики по данным закупок", 2)
    if result.get("error"):
        doc.add_paragraph(result["error"])
        return
    if not result["total"]:
        doc.add_paragraph("В позициях и приложениях нет подходящих обозначений.")
        return
    doc.add_paragraph(
        f"Проверено обозначений · {len(result['items'])} из {result['total']}. "
        "Изготовитель может отличаться от продавца. Указание модели не доказывает поставку "
        "этой версии или прямую конкуренцию."
    )
    if not result["complete"]:
        doc.add_paragraph("Поиск выполнен частично.")
    if not result["queries"] or result["failures"] == result["queries"]:
        doc.add_paragraph("Поисковые сервисы недоступны.")
    labels = dict(corroborated="Название совпало на нескольких сайтах", single="Один источник",
                  snippet="Только поисковая выдержка", conflict="Названия различаются. Сверьте юрлицо")
    for item in result["items"]:
        kind = "Смежная закупка" if item["related"] else "По категории продукта"
        doc.add_heading(item["code"] + " · " + kind, 3)
        for ref in item["refs"]:
            p = doc.add_paragraph(ref["quote"])
            citation(p, dict(url=ref["card"], place="ЕИС № " + ref["reg"]))
            if ref["url"] != ref["card"]:
                citation(p, ref)
            if ref["equivalent"]:
                doc.add_paragraph("Допускается эквивалент.")
        for found in item.get("catalogues", []):
            doc.add_paragraph("Обозначение на сайте компании. Роль нужно проверить.")
            citation(doc.add_paragraph(found["quote"]), dict(url=found["url"], place=found["name"]))
        if not item["makers"]:
            doc.add_paragraph("Недостаточно данных об изготовителе.")
            for lead in item.get("unverified", []):
                place = "Поисковая выдержка" if lead["copy"] else "Страница для проверки"
                citation(doc.add_paragraph(lead["quote"]), dict(url=lead["url"], place=place))
        for maker in item["makers"]:
            doc.add_paragraph(f"{maker['role']} · {maker['name']}. {labels[maker['status']]}.")
            if maker.get("registration"):
                doc.add_paragraph("Заказчик прямо указал название и роль в договоре · "
                                  + ", ".join(maker["registration"]))
            for src in maker["proof"]:
                p = doc.add_paragraph(src["quote"])
                if src["role"]:
                    p = doc.add_paragraph(src["role"])
                place = "Поисковая выдержка" if src["copy"] else "Источник"
                citation(p, dict(url=src["url"], place=place + " · " + src["name"]))


def demand(doc, market, profile=None):
    from .eis_fit import LABELS

    doc.add_heading("Спрос по данным ЕИС", 2)
    if market.get("error"):
        doc.add_paragraph(market["error"])
        return
    doc.add_paragraph(market["conclusion"])
    if market.get("incomplete"):
        doc.add_paragraph("Модель не завершила часть проверок. Результат неполный.")
    if market["contracts"] and not any(x["kind"]=="product" for x in market["suppliers"]):
        doc.add_paragraph("Сторонние поставщики продукта среди юрлиц не установлены.")
    doc.add_paragraph(
        f"Договоров по продукту — {market['contracts']}, из них новых к сверке по ИНН — "
        f"{market['new']}. Заказчиков — {market['buyers']}, с несколькими заказами — "
        f"{market['repeat']}. Смежные закупки отдельно — {market['related']}."
    )
    period = "с " + market["start"] if market.get("start") else "не старше 730 дней"
    doc.add_paragraph(
        f"Выборка на {market['as_of']} · {market['total']} договоров {period}. "
        f"Наборов — {market['batches']}. Совпадений — {market['hits']}. "
        f"Проверено моделью — {market['checked']}. Регионы · " + ", ".join(market["regions"])
    )
    reverse_search(doc, market, profile)
    if before := market.get("before"):
        doc.add_paragraph(f"Сравнение с версией {before['version']}. "
                          f"Закупки по категории продукта {before['contracts']} → {market['contracts']}. "
                          f"Смежные закупки {before['related']} → {market['related']}. "
                          f"Проверено договоров {before['checked']} → {market['checked']}. "
                          f"Впервые в подборке по продукту — {before['added']}. "
                          f"Не вошли повторно — {before['left']}. "
                          "Сравнение версий не показывает динамику рынка.")
    if before and "files_read" in before:
        doc.add_paragraph(
            f"Прочитано файлов · {before['files_read']} → {market.get('specs', {}).get('read', 0)}. "
            f"Сопоставлено условий · {before['compared']} → {market.get('fit', {}).get('checked', 0)}."
        )
    if market.get("annual"):
        doc.add_paragraph(f"Обработано наборов ЕИС — {market['batches']} из {market['expected']}. "
                          "Один набор охватывает один регион, день и закон. Данные неполные.")
        for y in market["annual"]:
            doc.add_paragraph(f"{y['year']} · в базе договоров {y['contracts']}, "
                              f"регионов с договорами {y['regions']}, дат публикаций {y['days']}.")
    if stats := market.get("specs"):
        doc.add_paragraph(f"Технические задания · отобрано договоров {stats['attempted']}, "
                          f"прочитано файлов {stats['read']}, с выдержками {stats['analyzed']}. "
                          "Условия из извещения могли измениться при подписании.")
        if not stats['complete']:
            doc.add_paragraph("Проверка технических заданий завершена частично.")
    fit = market.get("fit")
    if not fit and profile and profile.get("comparison"):
        fit = dict(checked=0, total=profile["comparison"]["total"])
    if fit:
        doc.add_heading("Требования заказчиков и продукт стартапа", 3)
        direct = sum(1 for row in market["entries"] if row["kind"] == "product"
                     for fact in row.get("spec", {}).get("facts", [])
                     if fact.get("fit") and fact["fit"]["status"] != "unchecked")
        doc.add_paragraph(f"Проверено условий · {fit['checked']} из {fit['total']}. "
                          f"По категории продукта · {direct}. По смежным закупкам · {fit['checked'] - direct}. "
                          "Смежная задача не подтверждает пригодность для всего договора.")
        for row in market["entries"]:
            spec = row.get("spec") or {}
            for fact in spec.get("facts", []):
                item = fact.get("fit")
                if not item and fact.get("profile_check"):
                    item = dict(label=LABELS["unchecked"])
                if not item:
                    continue
                section = "Закупка по категории" if row["kind"] == "product" else "Смежная задача"
                doc.add_paragraph(f"{section} · {row['buyer_name']} · ЕИС № {row['reg']}").runs[0].bold = True
                citation(doc.add_paragraph(fact["quote"]), dict(url=spec["url"],
                         place=" · ".join(filter(None,[spec["name"],spec.get("member"),fact["place"]]))))
                doc.add_paragraph(item["label"]).runs[0].bold = True
                if src := item.get("source"):
                    citation(doc.add_paragraph(src["quote"]),src)
                    if src.get("comparison"):
                        doc.add_paragraph("На странице сравниваются разные продукты. Проверьте столбец и модель изделия.")
                    if src.get("ocr"):
                        doc.add_paragraph("Сверьте распознанный текст с изображением.")
                if profile and (ref := fact.get("profile_ref")):
                    doc.add_paragraph("Проверка по профилю · " + LABELS[fact["profile_check"]])
                    technical_item(doc, profile["items"][ref - 1])
                    for note in fact.get("profile_notes", []):
                        doc.add_paragraph(note)
                if fact.get("profile_exclusion"):
                    doc.add_paragraph(fact["profile_exclusion"])
                if question := item.get("question"):
                    prefix = ("Вопрос команде" if row["kind"] == "product" else
                              "Если проект берёт на себя смежную поставку или услугу")
                    doc.add_paragraph(prefix + " · " + question)
    doc.add_paragraph("Даты публикаций · " + ", ".join(market["days"]))
    if market.get("matched_terms"):
        doc.add_paragraph("Слова в выбранных закупках · " + ", ".join(market["matched_terms"]))
    doc.add_paragraph(
        "Выборка частичная. Исполнение, роль производителя и прямую конкуренцию "
        "нужно проверить отдельно. Цена указана за договор целиком."
    )
    for hit in market.get("mentions", []):
        citation(doc.add_paragraph("В тексте договора упомянуто название из сравнения · "
                 + hit["name"]), dict(url=hit["url"], place="ЕИС № " + hit["reg"]))
    for who in market["suppliers"]:
        role = "Кандидат в конкуренты" if who["kind"] == "product" else "Смежная закупка"
        doc.add_paragraph(f"{role} · {who['name']} · ИНН {who['inn']} · договоров {who['count']}")
    for row in market["entries"]:
        kind = "По продукту" if row["kind"] == "product" else "Смежная закупка"
        if row.get("probe"):
            doc.add_paragraph(f"Из технического профиля · запрос «{row['probe']['phrase']}»")
        seller = row["supplier"] + " " + row["inn"] if row["inn"] else "Юрлицо не установлено"
        doc.add_paragraph(f"{kind} · {row['date']} · {row['law']}-ФЗ · {row['quote']}")
        if row["subject"] and row["subject"] != row["quote"]:
            doc.add_paragraph(row["subject"])
        text = f"Заказчик · {row['buyer_name']} {row['buyer']}. Поставщик · {seller}."
        if row["amount"]:
            text += " Весь договор · " + row["amount"]
        citation(doc.add_paragraph(text), dict(url=row["url"], place="ЕИС № " + row["reg"]))

        if spec := row.get("spec"):
            citation(doc.add_paragraph(f"Техническое задание · {spec['origin']} № {spec['number']}"),
                     dict(url=spec["url"], place=spec["name"]))
            if spec.get("member"):
                doc.add_paragraph("В архиве · " + spec["member"])
            for fact in spec["facts"]:
                doc.add_paragraph(f"{fact['label']} · {fact['place']} · {fact['quote']}")
                if fact.get("warning"):
                    doc.add_paragraph(fact["warning"]).runs[0].bold = True
        elif row.get("spec_unavailable"):
            doc.add_paragraph(row.get("spec_reason","Техническое задание не удалось прочитать."))


def claim_block(doc, data):
    if not data or not data.get("items"):
        return
    doc.add_heading("Сверка заявлений", level=1)
    for item in data.get("items", []):
        doc.add_heading(item["label"], level=2)
        doc.add_paragraph(item["claim"].replace("\x02", "")).runs[0].bold = True
        doc.add_paragraph(item["reason"])
        if item.get("question"):
            doc.add_paragraph(item["question"])
        for src in item["refs"]:
            citation(doc.add_paragraph(src["quote"]), src)
        if item["refs"][0].get("ocr"):
            doc.add_paragraph("Текст со скана. Сверьте с оригиналом.")


def buyer_block(doc, data):
    if not data:
        return
    doc.add_heading("Проверка со стороны покупателя", 2)
    if data.get("error"):
        doc.add_paragraph(data["error"])
        return
    doc.add_paragraph(f"Проверено страниц и документов · {data['pages']} · {data['date']}")
    if not data["complete"] or data["responses"] < data["requests"] or not data["requests"]:
        doc.add_paragraph("Проверка частичная. Отсутствие сведений не доказывает отсутствие спроса.")
    for section in data["sections"]:
        doc.add_heading(section["title"], 3)
        doc.add_paragraph(section["summary"])
        for item in section["items"]:
            p = doc.add_paragraph()
            p.add_run(item["title"]).bold = True
            if item.get("role"):
                p.add_run(" · " + item["role"]).italic = True
            for src in item["refs"]:
                citation(doc.add_paragraph(src["quote"]), src)
                if src.get("ocr") or src.get("copy"):
                    doc.add_paragraph("Сверьте с оригиналом.")
            doc.add_paragraph(item["text"])
        doc.add_paragraph(section["check"]).runs[0].bold = True


def matrix_conclusion(doc, result):
    doc.add_heading("Заключение по конкурентам", 2)
    if result.get("error"):
        doc.add_paragraph(result["error"])
        return
    if lead := result.get("lead"):
        doc.add_paragraph(lead["meaning"])
        doc.add_paragraph(lead["test"])
        doc.add_paragraph("Основание — пункты " + ", ".join(str(i+1) for i in lead["items"]))
    if not result["complete"]:
        doc.add_paragraph("Проверка завершена частично. Непроверенные выводы пропущены.")
    if not result["compared"]:
        doc.add_paragraph("Недостаточно проверенных данных для вывода о различиях.")
    elif not result["directional"]:
        doc.add_paragraph("По приведённым данным нельзя установить, кто предлагает лучшие условия.")
    for i, item in enumerate(result["items"], 1):
        doc.add_heading(f"{i}. {item['label']} · {item['title']}", 3)
        doc.add_paragraph(item["finding"])
        if item["question"]:
            doc.add_paragraph(item["question"])
        for ref in item["refs"]:
            src = ref["source"]
            p = doc.add_paragraph()
            p.add_run(ref["name"] + " · " + ref["role"] + " · ").bold = True
            p.add_run(src["quote"])
            citation(p, src)
            if src.get("copy") or src.get("ocr"):
                p.add_run(" Сверьте с оригиналом.").italic = True


def matrix(doc, data):
    if not data:
        return
    if result := data.get("conclusion"):
        matrix_conclusion(doc, result)
    doc.add_heading("Сравнительная матрица конкурентов", 2)
    if data.get("error"):
        doc.add_paragraph(data["error"])
        return
    if data.get("search_error"):
        doc.add_paragraph(data["search_error"])
    if x := data.get("search"):
        doc.add_paragraph(
            f"Дополнительный поиск · новых значений {x['added']}. "
            f"Строк с данными обеих сторон {x['before']['comparable']} → {x['after']['comparable']}. "
            f"Прочитано страниц и документов · {x['pages']} · {x['date']}. "
            "Сведения поставщиков требуют проверки."
        )
    if not data["complete"] or (x and not x["complete"]):
        doc.add_paragraph("Проверка завершена частично.")
    if data["count"]:
        doc.add_paragraph(
            f"Данные по обеим сторонам есть в {data['comparable']} из {data['count']} строк. "
            "Пробел означает нехватку сведений. Условия и территории могут различаться."
        )
    else:
        doc.add_paragraph("Недостаточно данных для общей таблицы.")
    if data["project_gaps"]:
        doc.add_paragraph("Что уточнить у проекта — " + ", ".join(data["project_gaps"]))
    refs = []

    def value(cell):
        if not cell:
            return "Нет сведений"
        source = cell["source"]
        if source not in refs:
            refs.append(source)
        label = "Найдено дополнительно · " if cell.get("found") else ""
        return f"{label}{cell['value']} [{refs.index(source) + 1}]"

    for panel in data["tables"]:
        if panel["kind"] == "offers":
            doc.add_heading("Предложения компаний", 3)
        else:
            doc.add_heading("Характеристики отдельных изделий", 3)
            doc.add_paragraph(
                "Условия закупки отражают требования заказчика. Совпадение отдельных параметров "
                "не доказывает взаимозаменяемость."
            )
        cols = panel["columns"]
        for start in range(1, len(cols), 2):
            subset = [0, *range(start, min(start + 2, len(cols)))]
            table = doc.add_table(rows=1, cols=len(subset) + 1)
            table.style = "Table Grid"
            table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
            headers = [
                "Критерий",
                *(cols[j]["title"] + " · " + cols[j]["role"] for j in subset),
            ]
            for cell, label in zip(table.rows[0].cells, headers):
                cell.paragraphs[0].add_run(label).bold = True
            for row in panel["rows"]:
                if not any(row["cells"][j] for j in subset[1:]):
                    continue
                cells = table.add_row().cells
                cells[0].text = row["title"]
                for cell, j in zip(cells[1:], subset):
                    cell.text = value(row["cells"][j])
            doc.add_paragraph()
        if panel.get("alternatives"):
            doc.add_heading("Другие условия по тем же обозначениям", 3)
            doc.add_paragraph("Условия другой закупки или исполнения могут отличаться.")
            for a in panel["alternatives"]:
                doc.add_paragraph(a["code"] + " · " + a["title"] + " · " + value(a))
    if data["gaps"]:
        doc.add_heading("Другие факты проекта без пары для сравнения", 3)
        for g in data["gaps"]:
            doc.add_paragraph(g["title"] + " — " + value(g["cell"]))
    if data["left_out"]:
        doc.add_paragraph(
            "Не хватило сопоставимых данных у следующих компаний — "
            + ", ".join(data["left_out"])
        )
    if refs:
        doc.add_heading("Источники матрицы", 3)
    for i, src in enumerate(refs, 1):
        p = doc.add_paragraph(f"[{i}] ")
        if src.get("page"):
            p.add_run(src["page"] + " · ").italic = True
        if src.get("model"):
            p.add_run(src["model"] + " · ").bold = True
        if src.get("copy") or src.get("ocr"):
            p.add_run("Сверьте с оригиналом. ").italic = True
        p.add_run(src["quote"])
        citation(p, src)


def comparison_block(doc, data):
    if not data:
        return

    def sources(row):
        for ref in row["sources"]:
            citation(doc.add_paragraph(), ref)

    def table(rows):
        grid = doc.add_table(rows=0, cols=len(rows[0]))
        grid.style = "Table Grid"
        for index, row in enumerate(rows):
            for cell, value in zip(grid.add_row().cells, row, strict=True):
                run = cell.paragraphs[0].add_run(str(value))
                run.bold = index == 0
                run.font.size = Pt(9)

    doc.add_heading("Заключение · " + data["label"], 1)
    doc.add_paragraph(data["method"])
    table([["Модель", "Ответы по документу", "Разбор", "Сверка", "Заявления"], *data["metrics"]])
    doc.add_paragraph(data["note"])
    for row in data["audit"] + data["memo"]:
        doc.add_heading(row["topic"], 2)
        doc.add_paragraph(row["text"])
        if row.get("review"):
            doc.add_paragraph("Проверка. " + row["review"])
        sources(row)
    doc.add_heading("Конкуренты и альтернативы", 1)
    for row in data["rivals"]:
        doc.add_heading(row["company"] + " · " + row["product"], 2)
        doc.add_paragraph(row["category"] + ". " + row["reason"])
        if row.get("review"):
            doc.add_paragraph("Проверка. " + row["review"])
        sources(row)
    doc.add_heading("Графики и таблицы презентации", 1)
    for page in data["visuals"]:
        doc.add_heading("Слайд " + str(page["part"]), 2)
        for panel in page["panels"]:
            doc.add_paragraph(" ".join(panel[k] for k in ("position", "observation", "axes", "limit")))
        for grid in page["tables"]:
            doc.add_paragraph("По данным авторов презентации. Цены и характеристики требуют проверки.")
            table(grid)


def _investment_sources(para, refs):
    """Keep short, clickable references next to the statement in print and Word."""
    seen = set()
    for ref in refs:
        url = public_url(ref.get("url") or "")
        place = ref.get("place") or (f"стр. {ref['part']}" if ref.get("part") else "")
        origin = urlsplit(url).hostname if url else ref.get("file")
        if not origin or (url, origin, place) in seen:
            continue
        prefix = "   ·   " if seen else "\n"
        seen.add((url, origin, place))
        para.add_run(prefix)
        run = para.add_run(" · ".join(filter(None, [origin, place])))
        run.font.size = Pt(8.5)
        run.font.color.rgb = RGBColor.from_string("47617A" if url else "576574")
        if url:
            run.underline = True
            link = OxmlElement("w:hyperlink")
            link.set(qn("r:id"), para.part.relate_to(url, RT.HYPERLINK, is_external=True))
            link.append(run._r)
            para._p.append(link)


def _investment_finance(finance, heading, item, *, lead=""):
    """Keep the supplied units and distinguish estimates from figures in documents."""
    heading("Финансы и сценарии", 1)
    blocks = [
        row
        for row in finance.get("blocks", [])
        if row.get("conclusion") or row.get("question") or row.get("items")
    ]
    scenarios = [
        row
        for row in finance.get("scenarios", [])
        if row.get("condition") or row.get("result") or row.get("check")
    ]
    if finance.get("summary") and finance["summary"] != lead:
        item("Вывод", finance["summary"], [], fill="EAF0F5")
    if finance.get("method"):
        item("Методика", finance["method"], [])
    if not (finance.get("summary") or blocks or scenarios):
        item("Недостаточно данных для финансового анализа.", "", [], fill="FAF5EB")

    states = {
        "reported": ("По документу", "294459", ""),
        "forecast": ("Прогноз", "534768", ""),
        "assumption": ("Допущение", "765326", ""),
        "calculated": ("Расчёт", "294459", "EAF0F5"),
        "missing": ("Нет данных", "765326", "FAF5EB"),
        "conflict": ("Расхождение", "87493D", "F8EEEA"),
    }
    for block in blocks:
        heading(block["title"])
        if block.get("conclusion") or block.get("sources"):
            item("", block["conclusion"], block.get("sources", []))
        for row in block.get("items", []):
            status, color, fill = states.get(row["status"], ("Нужна проверка", "765326", ""))
            value = "" if row["status"] == "missing" else row["value"]
            item(
                " · ".join(filter(None, (row["label"], value, status))),
                row.get("detail"),
                row.get("sources", []),
                color=color,
                fill=fill,
            )
        if block.get("question"):
            item("Вопрос команде", block["question"], [])

    if scenarios:
        heading("Сценарии инвестирования")
        for row in scenarios:
            item(
                row["title"],
                "",
                row.get("sources", []),
                lines=[
                    ("Условие", row.get("condition")),
                    ("Возможный результат", row.get("result")),
                    ("Что проверить", row.get("check")),
                ],
            )


def _investment_analysis(analysis, heading, item):
    """Render the stored conclusions, not a second assessment at export time."""
    sections = analysis.get("sections", [])
    names = {row["id"]: row["title"] for row in sections}
    states = {
        "ready": "Разбор выполнен",
        "limited": "Данные неполные",
        "missing": "В материалах нет данных",
        "unavailable": "Не удалось выполнить анализ",
        "review": "Нужна проверка аналитика",
    }
    heading("Разбор проекта", 1)
    if analysis.get("model") or analysis.get("method"):
        model = "Модель " + analysis["model"] if analysis.get("model") else ""
        item(model, analysis.get("method"), [])
    heading("Проверка противоречий между разделами")
    cross = analysis.get("cross") or {}
    checked = cross.get("checked", 0)
    findings = cross.get("items", [])
    complete = cross.get("status") == "complete" and checked > 0
    partial = cross.get("status") == "partial"
    if complete:
        message = "Сверка завершена."
        if not findings:
            message += " В проверенных материалах расхождений не выявлено."
    elif partial:
        message = "Сверка выполнена частично."
    else:
        message = "Не удалось выполнить проверку противоречий."
        findings = []
    item(
        f"Проверено пар разделов — {checked}." if complete or partial else "",
        message,
        [],
        fill="EAF0F5" if complete else "FAF5EB",
    )
    kinds = {
        "conflict": ("Противоречие", "87493D", "F8EEEA"),
        "boundary": ("Риск подмены показателя", "765326", "FAF5EB"),
        "gap": ("Пробел в данных", "294459", "EAF0F5"),
    }
    for row in findings:
        kind, color, fill = kinds.get(row["status"], ("Нужна проверка", "765326", "FAF5EB"))
        pair = [names[k] for k in (row["left"], row["right"]) if k in names]
        item(
            " · ".join([kind, *pair]),
            row["text"],
            row.get("sources", []),
            color=color,
            fill=fill,
            action=row.get("action"),
        )

    for number, row in enumerate(sections, 1):
        heading(f"{number}. {row['title']}")
        state = row["status"]
        item(
            states.get(state, states["review"]),
            "",
            row.get("sources", []),
            color="294459" if state == "ready" else "765326",
            lines=[
                (
                    "Пробел в материалах" if state == "missing" else "По документам",
                    row.get("evidence"),
                ),
                ("Что это значит для решения", row.get("conclusion")),
                ("Вопрос команде", row.get("question")),
            ],
        )


def investment_block(doc, data, *, finance_only=False):
    """A first reading of the same snapshot. Preserve the fund's numbered form tables."""
    navy = "294459"
    ochre = "765326"
    clay = "87493D"

    def heading(text, level=2):
        p = doc.add_heading(text, level)
        p.paragraph_format.space_before = Pt(10)
        p.paragraph_format.space_after = Pt(5)
        p.paragraph_format.keep_with_next = True
        run = p.runs[0]
        run.font.size = Pt(16 if level == 1 else 12)
        run.font.color.rgb = RGBColor.from_string(navy)

    def item(title, body, refs, *, color=navy, fill="", action="", lines=()):
        p = doc.add_paragraph()
        p.paragraph_format.keep_together = True
        p.paragraph_format.space_after = Pt(6)
        if fill:
            shade = OxmlElement("w:shd")
            shade.set(qn("w:fill"), fill)
            p._p.get_or_add_pPr().append(shade)
        if title:
            run = p.add_run(title)
            run.bold = True
            run.font.color.rgb = RGBColor.from_string(color)
        if body:
            p.add_run(("  " if title else "") + body)
        for label, value in lines:
            if value:
                p.add_run("\n" + label + "  ").bold = True
                p.add_run(value)
        if action:
            p.add_run("\nЧто проверить  ").bold = True
            p.add_run(action)
        _investment_sources(p, refs)

    if finance_only:
        if data.get("decision"):
            item("Следующий шаг", data["decision"], [], fill="EAF0F5")
        _investment_finance(data.get("finance") or {}, heading, item)
        return
    heading(data.get("title") or "Инвестиционное заключение", 1)
    if data.get("decision"):
        item("Рекомендация", data["decision"], [], fill="EAF0F5")
    if data.get("thesis"):
        item("Инвестиционный тезис", data["thesis"], data.get("sources", []))
    if data.get("metrics"):
        heading("Основные показатели")
        for row in data["metrics"]:
            item(
                " · ".join(filter(None, (row["label"], row["value"]))),
                row["context"],
                row.get("sources", []),
            )
    levels = {"high": "Высокий", "medium": "Средний", "low": "Низкий"}
    for key, title in (
        ("strengths", "Сильные стороны"),
        ("weaknesses", "Слабые стороны"),
        ("risks", "Риски и рекомендации"),
        ("questions", "Вопросы команде"),
    ):
        if not data.get(key):
            continue
        heading(title)
        for row in data[key]:
            label = row["title"]
            color = ochre if key == "weaknesses" else navy
            fill = ""
            if key == "risks":
                level = row.get("level", "")
                if level:
                    label = levels.get(level, level) + " · " + label
                color, fill = (clay, "F8EEEA") if level == "high" else (ochre, "FAF5EB")
            item(
                label,
                row["text"],
                row.get("sources", []),
                color=color,
                fill=fill,
                action=row.get("action"),
            )
    if data.get("finance"):
        _investment_finance(data["finance"], heading, item, lead=data.get("thesis"))
    if data.get("analysis") is not None:
        _investment_analysis(data["analysis"], heading, item)
    elif data.get("topics"):
        heading("Разбор проекта")
        for topic in data["topics"]:
            item(topic["title"], topic["text"], topic.get("sources", []))
    if data.get("method") and data["method"] not in (
        (data.get("analysis") or {}).get("method"),
        (data.get("finance") or {}).get("method"),
    ):
        run = doc.add_paragraph().add_run(data["method"])
        run.italic = True
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor.from_string("576574")


def _docx_bytes(doc):
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def procurement_totals(doc, groups):
    if not groups:
        return
    doc.add_heading("Закупки по данным ЕИС", 1)
    doc.add_paragraph("Выборка подписанных договоров. Дата относится к подписанию. "
                      "Цена всего договора не подтверждает оплату или выручку проекта.")
    for group in groups:
        doc.add_heading(f"{group['title']} ({group['count']})", 2)
        if group["own"]:
            doc.add_paragraph(f"Поставщик по ИНН проекта в {group['own']} договорах.")
        for line in group["annual"]:
            total = line["total"]
            if 0 < line["priced"] < line["count"]:
                total += f" (цена известна для {line['priced']} из {line['count']})"
            para = doc.add_paragraph(f"{line['year']} г. Договоров {line['count']}. {total}. "
                                     f"Последний заказчик — {line['buyer']}.")
            citation(para, dict(place=line["last"], url=line["url"]))


def commercial_block(doc, intel):
    if commercial := (intel or {}).get("commercial"):
        doc.add_heading("Проверка прямой конкуренции", 2)
        doc.add_paragraph(commercial["summary"])
        for item in commercial["items"]:
            doc.add_heading(item["name"] + " — " + item["title"], 3)
            doc.add_paragraph(item["reason"])
            if not item["evidence"]:
                citation(doc.add_paragraph(item["source"]["quote"]), item["source"])
            for pair in item["evidence"]:
                doc.add_paragraph(pair["label"] + (" — различие" if pair["state"] == "different" else ""))
                if source := pair["project"]:
                    citation(doc.add_paragraph("Проект. " + source["quote"]), source)
                source = pair["supplier"]
                citation(doc.add_paragraph("Поставщик. " + source["quote"]), source)


def supply_block(doc, intel):
    if supply := (intel or {}).get("supply"):
        doc.add_heading("Поставки и запросы заказчиков", 2)
        doc.add_paragraph(supply["summary"])
        for row in supply["items"]:
            doc.add_heading(row["label"], 3)
            doc.add_paragraph(row["note"])
            doc.add_paragraph(row["subject"])
            if row["detail"]:
                doc.add_paragraph(row["detail"])
            if req := row.get("requirement"):
                doc.add_paragraph("Требование заказчика. " + req["quote"])
            if proof := row.get("proof"):
                doc.add_paragraph("Публикация. " + proof["article"]["quote"])
                if proof["compared"]:
                    doc.add_paragraph("Поставщик. " + proof["product"]["quote"])
                    doc.add_paragraph("Проект. " + proof["project"]["quote"].replace("\x02", ""))
            for ref in row["sources"]:
                citation(doc.add_paragraph("Источник"), ref)


def export(report):
    finance_only = report.get("finance_only") is True
    doc = Document()
    page = doc.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)
    page.left_margin = page.right_margin = Cm(2)
    doc.styles["Normal"].font.name = "Arial"
    doc.styles["Normal"].font.size = Pt(10)
    doc.add_heading("Финансовый отчёт" if finance_only else "Резюме проекта", 0)
    doc.add_paragraph(report["name"], "Subtitle")
    timestamp = datetime.fromisoformat(report["date"].replace("Z", "+00:00"))
    if timestamp.tzinfo:
        timestamp = timestamp.astimezone(timezone.utc)
    doc.add_paragraph(
        f"Версия {report['version']} · "
        + timestamp.strftime("%d.%m.%Y %H:%M UTC")
        + (" · Методология " + report["methodology"][:8] if report.get("methodology") else "")
    )
    doc.add_paragraph(
        "Сведения из документов отражают заявления авторов. Внешние сведения требуют проверки."
    )
    if visual := report.get("visual"):
        from .slide_vision import KINDS

        doc.add_heading("Данные со слайдов", 2)
        doc.add_paragraph(
            f"Обработано {visual['scanned']} из {visual['total']} слайдов. "
            "Это сведения из презентации. Логотип сам по себе не подтверждает работу или поставку."
        )
        for row in sorted(visual["rows"], key=lambda x: x["page"]):
            line = doc.add_paragraph()
            line.add_run(KINDS[row["kind"]] + ". " + row["label"] + " — ").bold = True
            line.add_run(row["value"])
            _investment_sources(line, row["sources"])
    if finance_only:
        investment_block(doc, report.get("investment") or {}, finance_only=True)
        return _docx_bytes(doc)
    if (report.get("investment") or {}).get("memo"):
        from .memo_export import write

        write(doc, report)
        return _docx_bytes(doc)
    if report.get("comparison"):
        comparison_block(doc, report["comparison"])
    elif report.get("investment"):
        investment_block(doc, report["investment"])
    review = report.get("identity_review") or {}
    for note in [review.get("foreign"), *review.get("notes", [])]:
        if note:
            doc.add_heading(note["company"], 2)
            _investment_sources(doc.add_paragraph(note["text"]), note["sources"])
    if company := report.get("company_check"):
        detail = company.get("registry_record") or {}
        profile = company.get("profile") or {}
        doc.add_heading("Юрлицо по данным Чеко", 2)
        citation(doc.add_paragraph(f"{company['company']} · ИНН {profile.get('inn')}"),
                 dict(url=company["registry"], place="Карточка компании"))
        if detail.get("status"):
            doc.add_paragraph(detail["status"])
        if company.get("binding"):
            doc.add_paragraph(company["binding"] + " Слайды " +
                              ", ".join(map(str, company.get("slides") or [])))
        for related in company.get("related_entities") or []:
            citation(doc.add_paragraph(f"Другое юрлицо · {related['company']} · ИНН {related['inn']}"),
                     dict(url=related["url"], place="Чеко"))
    if role := report.get("recipient"):
        doc.add_heading("Получатель инвестиций", 2)
        doc.add_paragraph(role["text"])
        for src in role.get("sources", []):
            citation(doc.add_paragraph("Основание"), src)
        if candidate := role.get("candidate"):
            doc.add_paragraph(f"Кандидат для проверки — {candidate['company']}, ИНН {candidate['inn']}. "
                              + candidate["text"])
            for src in candidate["sources"]:
                citation(doc.add_paragraph("Источник"), src)
        if role.get("state") != "named":
            doc.add_paragraph("Запросите условия сделки с названием и ИНН получателя.")
    if report.get("deck_rivals"):
        doc.add_heading("Кого сравнивает команда", 2)
        doc.add_paragraph("Список из документов проекта. Прямая конкуренция требует независимого подтверждения.")
        for candidate in report["deck_rivals"]:
            citation(doc.add_paragraph(candidate["name"]), candidate)
    if not (report.get("investment") or report.get("comparison")):
        for section in report.get("sections", []):
            for field in section["fields"]:
                if field.get("answers"):
                    answer = field["answers"][0]
                    line = doc.add_paragraph(answer.get("text") or answer.get("quote", ""))
                    if answer.get("file") or answer.get("url"):
                        citation(line, answer)
    procurement_totals(doc, report.get("eis_summary"))
    if report.get("source_notes") and (report.get("intelligence") or {}).get("diligence"):
        doc.add_heading("Ограничения первичного поиска", 2)
        doc.add_paragraph("Результаты повторной проверки поставщиков приведены ниже.")
    for note in report.get("source_notes", []):
        doc.add_paragraph(note, style="List Bullet")
    intel = report.get("intelligence")
    commercial = (intel or {}).get("commercial")
    commercial_block(doc, intel)
    supply_block(doc, intel)
    if intel and intel.get("technical_profile"):
        technical(doc, intel["technical_profile"])
    if intel and intel.get("issue"):
        doc.add_paragraph(intel["issue"])
    if intel and intel.get("topic"):
        doc.add_heading("Рынок и прямые конкуренты", 1)
        doc.add_paragraph(intel["topic"])
        if intel.get("study_error"):
            doc.add_paragraph(intel["study_error"])
        if intel.get("outside_error"):
            doc.add_paragraph(intel["outside_error"])
        if extra := intel.get("outside"):
            doc.add_heading("Поиск по сторонним источникам", 2)
            doc.add_paragraph(
                f"Прочитано страниц — {extra['pages']}. Поставщиков до поиска — {extra['before']}, "
                f"после — {extra['after']}. Упоминание в обзоре не доказывает поставку."
            )
        if study := intel.get("diligence"):
            doc.add_paragraph(
                f"Проверка поставщиков за {study['checked']}. "
                f"Сайтов — {study['total']}, страниц — {study['pages']}. "
                "Сведения поставщиков требуют независимой проверки."
            )
        if intel.get("anchor"):
            citation(doc.add_paragraph(intel["anchor"]["quote"]), intel["anchor"])
        if info := intel.get("collection"):
            doc.add_paragraph(
                f"Проверка за {info['checked']}. Прочитано страниц с данными — "
                f"{info['read']}. Источников из архива — {info['archived']}."
            )
        if intel["checked"]:
            doc.add_paragraph("Сверка отраслевых источников · " + intel["checked"])
        for item in intel["metrics"] + intel["additional"]:
            doc.add_heading(item["title"] + " · " + item["label"], 2)
            doc.add_paragraph(item["context"] + ". " + item["note"])
            if item.get("forecast"):
                doc.add_paragraph(item["forecast"])
            if item.get("breakdown"):
                doc.add_paragraph(", ".join(item["breakdown"]))
            for ref in item["sources"]:
                citation(doc.add_paragraph("Источник"), ref)
        compare_products(doc, intel)
        manufacturers(doc, intel)
        if market := intel.get("market_contracts"):
            demand(doc, market, intel.get("technical_profile"))
        rivals = intel["rivals"]
        if split := intel.get("classification"):
            doc.add_heading("Сравнение предложений", 2)
            doc.add_paragraph(
                f"Кандидатов — {split['total']}. По прежним правилам вероятных прямых — "
                f"{split['previous']}. Недостаточно данных — {split['unresolved']}."
            )
            for group in split["groups"]:
                doc.add_paragraph(f"{group['title']} · {group['count']}. {group['rule']}")
            order = {g["key"]: i for i, g in enumerate(split["groups"])}
            rivals = sorted(rivals, key=lambda x: order.get(x.get("category"), len(order)))
        if procurement := intel.get("procurement"):
            doc.add_heading("Госзакупки · сверка с ЕИС", 2)
            doc.add_paragraph(procurement["message"] + " " + procurement["note"])
            for person in procurement["people"]:
                if person.get("url"):
                    citation(doc.add_paragraph(person["company"]), dict(
                        url=person["url"], place="ИНН " + person["inn"]))
            for record in procurement["items"]:
                confirmed = record["status"] == "verified"
                label = "Сверено с ЕИС" if confirmed else "Чеко · не подтверждено в ЕИС"
                text = (
                    f"{record['name']} · {record['law']}-ФЗ · {record['date']} · {label}. "
                    f"{record['product']}. Заказчик · ИНН {record['buyer']}. "
                )
                if record.get("amount"):
                    text += "Цена контракта · " + record["amount"] + ". "
                if record.get("revisions"):
                    text += f"Редакция № {record['version']}. "
                if record.get("recent") is False:
                    text += "Контракт старше двух лет. "
                if not record["related"]:
                    text += "Связь с продуктом проекта не установлена."
                citation(doc.add_paragraph(text), dict(
                    url=record["url"], place="Карточка ЕИС № " + record["reg"]))
        for item in rivals:
            if commercial and any(x["domain"] == item.get("domain") for x in commercial["items"]):
                continue
            status = item.get("category_label") or (
                "Вероятный прямой конкурент"
                if item["probable"]
                else ("Первичный отбор" if item.get("secondary") else "Кандидат")
            )
            doc.add_heading(status + " · " + item["name"], 2)
            labels = dict(
                product="Продукт",
                buyers="Покупатели",
                region="География",
                business="Условия продажи",
            )
            doc.add_paragraph(" · ".join(labels[k] + " — " + v for k, v in item["values"].items()))
            reason = item.get("reason") or item["gap"]
            doc.add_paragraph(item["detail"] + " " + reason + " " + item["basis"])
            for ref in item.get("external", []):
                citation(doc.add_paragraph(ref["place"] + " — " + ref["quote"]), ref)
            for key, proof in item.get("proof", {}).items():
                doc.add_paragraph(f"{labels[key]} · стр. {proof['part']}. {proof['quote']}")
            if study := item.get("study"):
                from .diligence import LABELS

                for key, title in LABELS.items():
                    fact = study["findings"].get(key)
                    if fact:
                        citation(
                            doc.add_paragraph(title + " — " + fact["quote"]),
                            dict(url=fact["url"], place="Сайт поставщика"),
                        )
                    else:
                        doc.add_paragraph(title + " — отдельную цитату не нашли.")
            for ref in item["sources"]:
                if ref.get("url") and any(
                    v["url"] == ref["url"] for v in item.get("external", [])
                ):
                    continue
                citation(doc.add_paragraph("Источник"), ref)
        doc.add_paragraph(intel["check"])
    for section in report.get("sections", []):
        for field in section["fields"]:
            if field.get("note"):
                doc.add_paragraph(f"Уточнение аналитика · {field['question']}. {field['note']}")
    claim_block(doc, report.get("claim_check"))
    buyer_block(doc, (report.get("intelligence") or {}).get("buyer_review"))
    matrix(doc, (report.get("intelligence") or {}).get("competitor_matrix"))
    if report.get("highlights"):
        doc.add_heading("Технология и риски. Основания для проверки", 2)
        for item in report["highlights"]:
            label = "Нужно сверить" if item["kind"] == "comparison" else "По материалам проекта"
            doc.add_paragraph(item["title"]).runs[0].bold = True
            doc.add_paragraph(f"{label} · {item['text']}")
            if item["note"]:
                doc.add_paragraph(item["note"]).runs[0].italic = True
            for source in item["sources"]:
                para = doc.add_paragraph(source.get("label") or "Документ")
                citation(para, source)
    if report.get("sales"):
        doc.add_heading("Сверка таблиц продаж", 2)
        doc.add_paragraph("Суммы по колонкам документа. Они не подтверждают поступление денег.")
        for row in report["sales"]:
            qualifier = "около " if row["approx"] else ""
            doc.add_paragraph(
                f"{row['title']} · стр. {row['slide']}. "
                f"В документе {qualifier}{row['stated']} {row['unit']}. "
                f"Сумма строк {row['calculated']} {row['unit']}."
            )
    for f in report["files"]:
        doc.add_paragraph(f["name"] + " · блоков " + str(f["parts"]), "List Bullet")
        if f["empty"] or f["ocr"]:
            doc.add_paragraph(f"Без текста {f['empty']}. Распознано с изображений {f['ocr']}.")
    if report["appendix"]:
        doc.add_heading("Показатели и замечания для сверки", 2)
        for row in report["appendix"]:
            doc.add_paragraph(row["place"]).runs[0].italic = True
            doc.add_paragraph(row["text"])
    return _docx_bytes(doc)
