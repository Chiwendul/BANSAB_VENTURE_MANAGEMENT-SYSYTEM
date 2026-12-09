# AI Acknowledgement:
# ChatGPT was used to assist
# review indentaions errors, explanation of python concepts
# testing guidance, learning Git commands.

"""Pure calendar-boundary and stock/report calculations over sale snapshots."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
import re

from .errors import ValidationError
from .models import business_timezone, timestamp


def period_bounds(period: str, value: str, offset: str):
    zone = business_timezone(offset)
    try:
        if period == "daily" and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            first = date.fromisoformat(value)
            last = first + timedelta(days=1)
        elif period == "monthly" and re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
            year, month = map(int, value.split("-"))
            first = date(year, month, 1)
            last = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
        elif period == "yearly" and re.fullmatch(r"[0-9]{4}", value):
            year = int(value)
            first, last = date(year, 1, 1), date(year + 1, 1, 1)
        else:
            raise ValueError
        return datetime.combine(first, time.min, zone), datetime.combine(last, time.min, zone)
    except (TypeError, ValueError, OverflowError):
        raise ValidationError("Use a valid daily YYYY-MM-DD, monthly YYYY-MM or yearly YYYY period.") from None


def sales_report(state: dict, period: str, value: str, *, seller_id=None, admin=False, scope: str):
    offset = state["settings"]["business_timezone"]
    start, end = period_bounds(period, value, offset)
    selected = [s for s in state["sales"]
                if (seller_id is None or s["seller_id"] == seller_id)
                and start <= timestamp(s["sold_at"]) < end]
    revenue = sum((Decimal(s["selling_price"]) for s in selected), Decimal("0.00"))
    result = {"period": period, "value": value, "start": start.isoformat(), "end": end.isoformat(),
              "timezone": "UTC" + offset, "scope": scope, "phones_sold": len(selected),
              "sales_revenue": revenue,
              "available_stock": sum(p["status"] == "Available" for p in state["phones"]),
              "message": "No sales in this period." if not selected else f"{len(selected)} completed sale(s)."}
    if admin:
        cost = sum((Decimal(s["purchase_price"]) for s in selected), Decimal("0.00"))
        result.update(cost_of_phones_sold=cost, gross_profit=revenue - cost)
    return result


def grouped_stock(state: dict):
    groups = {}
    threshold = state["settings"]["low_stock_threshold"]
    for phone in state["phones"]:
        key = tuple(phone[field].casefold() for field in ("brand", "model", "storage"))
        if key not in groups:
            groups[key] = {field: phone[field] for field in ("brand", "model", "storage")}
            groups[key].update(available=0, sold=0, threshold=threshold, low_stock=False)
        groups[key]["available" if phone["status"] == "Available" else "sold"] += 1
    for group in groups.values():
        group["low_stock"] = group["available"] <= threshold
    return [groups[key] for key in sorted(groups)]
