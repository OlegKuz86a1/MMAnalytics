"""Conservative screening of source statements. Values stay attached to their own scopes."""

import re
from collections import defaultdict
from decimal import Decimal

from osint_agent.market.models import EstimateKind
from osint_agent.market.sizing import bottom_up_demand, top_down
from osint_agent.market.triangulation import compare_estimates

VALUE = re.compile(r"(?:US\$|USD\s*|\$)\s*(\d+(?:[.,]\d{1,2})?)\s+(million|billion)\b", re.I)


def period_issue(quote, publication_date, cutoff_year):
    """Conservative consistency screen, not proof of the actual publication date."""
    years = [int(year) for year in re.findall(r"\b20[0-9]{2}\b", quote)]
    if not years:
        return None
    if max(years) > cutoff_year:
        return "future_period"
    if publication_date and (
        not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", str(publication_date))
        or max(years) > int(str(publication_date)[:4])
    ):
        return "date_conflict"
    return None


def market_signals(items, year, *, archive=False):
    hints = defaultdict(list)
    for item in items:
        text = item["excerpt"]
        years = set(re.findall(r"\b20[0-9]{2}\b", text))
        amounts = VALUE.findall(text)
        if (
            item["level"] != "Текст из поиска"
            or item["label"] != "Показатель для сверки"
            or len(years) != 1
            or len(amounts) != 1
        ):
            continue
        if not re.search(r"\b(global|worldwide)\b.{0,95}\bmarket\b", text, re.I):
            continue
        period = years.pop()
        if not archive and period_issue(text, item.get("date"), year):
            continue
        if int(period) >= year:
            continue
        amount, scale = amounts[0]
        if "," in amount:
            continue
        value = Decimal(amount) * (1000 if scale.lower() == "billion" else 1)
        if value > 0:
            hints[period].append(
                dict(
                    million_usd=str(value), host=item["host"], url=item["url"], title=item["title"]
                )
            )
    return [
        {
            "period": k,
            "observations": v,
            "warning": "Сравните состав продуктов и методики. Числа отражают "
            "заявления авторов. Усреднять их нельзя.",
        }
        for k, v in sorted(hints.items(), reverse=True)
        if len({x["host"] for x in v}) > 1
    ]


def compare_demand(base, shares, segments, *, baseline, alternative):
    # Analyst-supplied values only. Never map a search excerpt directly to a calculation.
    fields = (
        "product",
        "period",
        "territory",
        "currency",
        "channel",
        "price_basis",
        "tax_basis",
        "kind",
    )
    if not all(baseline.get(f) and baseline.get(f) == alternative.get(f) for f in fields):
        raise ValueError("Несопоставимые границы")
    if (
        baseline["kind"] != "demand"
        or not baseline.get("sources")
        or not alternative.get("sources")
    ):
        raise ValueError("Нужны основания двух оценок спроса")
    kw = dict(
        period=baseline["period"], geography=baseline["territory"], currency=baseline["currency"]
    )
    a = top_down(base, shares, **kw).model_copy(update={"kind": EstimateKind.demand})
    b = bottom_up_demand(segments, **kw)
    result = compare_estimates(
        a, b, shared_evidence=bool(set(baseline["sources"]) & set(alternative["sources"]))
    )
    return dict(
        top=str(a.value),
        bottom=str(b.value),
        status=result.status,
        divergence_pct=str(round(result.divergence * 100, 2))
        if result.divergence is not None
        else None,
        steps=a.log + b.log,
    )
