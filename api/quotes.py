"""Deterministic mock rating service used until the production quote API exists."""

from decimal import Decimal, ROUND_HALF_UP
from html import escape


MOCK_RATE_PERCENT = Decimal("3.5")


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def create_mock_quote(payload: dict) -> dict:
    items = payload["items"]
    total = _money(sum((item["sum_insured"] for item in items), Decimal("0")))
    premium = _money(total * MOCK_RATE_PERCENT / 100)
    reference = escape(payload["quote_reference"])
    insured_name = escape(payload["insured_name"])
    rows = "".join(
        "<tr>"
        f"<td>{escape(str(item.get('item_number') or index))}</td>"
        f"<td>{escape(item['description'])}</td>"
        f"<td>{escape(item.get('registration_or_identifier') or '')}</td>"
        f"<td>{escape(str(item.get('year') or ''))}</td>"
        f"<td>ZAR {item['sum_insured']:.2f}</td>"
        "</tr>"
        for index, item in enumerate(items, 1)
    )
    draft_response = (
        "<p>Good day,</p>"
        f"<p>Thank you for your quote request for <strong>{insured_name}</strong>. "
        f"Our reference is <strong>{reference}</strong>.</p>"
        "<p>We captured these scheduled items:</p>"
        '<table border="1" cellpadding="4" style="border-collapse:collapse">'
        "<thead><tr><th>#</th><th>Description</th><th>Registration</th><th>Year</th>"
        "<th>Sum insured</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
        f"<p>Total sum insured: <strong>ZAR {total:.2f}</strong><br>"
        f"Indicative annual premium: <strong>ZAR {premium:.2f}</strong></p>"
        "<p><em>Indicative only and subject to underwriting acceptance. "
        "Mock rating API; not a production binding quote.</em></p>"
        "<p>Kind regards,<br>Quote Intake Team</p>"
    )
    return {
        "quote_reference": payload["quote_reference"],
        "insured_name": payload["insured_name"],
        "currency": "ZAR",
        "item_count": len(items),
        "total_sum_insured": float(total),
        "rate_percent": float(MOCK_RATE_PERCENT),
        "indicative_premium": float(premium),
        "draft_response": draft_response,
        "engine": "mock",
    }
