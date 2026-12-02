"""Shaw PLQ read-only public website adapter (ordinary digital 2D only).

Uses the same anonymous GET endpoints/headers as shaw.sg's public web client.
No member authentication, booking orders, seat selection or checkout requests.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ..contracts import RetryableError

BASE = "https://shaw.sg/internal"
LOCATION_ID = 9
VENUE_ID = "shaw-plq"
TRAILER_ALLOWANCE = 20
STATUS = {"AV": "available", "SF": "selling_fast", "SO": "sold_out"}


def fetch_json(path, params=None):
    """Only read the allowlisted public data endpoints; never send a POST."""
    if path not in {"/get_simple_locations", "/get_show_times"}:
        parts = path.strip("/").split("/")
        if not (len(parts) in (4, 5) and parts[:3] == ["api", "v2", "performances"]
                and parts[3].isdigit() and (len(parts) == 4 or parts[4] == "ticket_types")):
            raise ValueError("Unsupported Shaw endpoint")
    url = BASE + path + ("?" + urlencode(params) if params else "")
    request = Request(url, headers={"x-api-forward-to": "internal", "x-app": "PWSM",
        "Referer": "https://shaw.sg/showtimes", "User-Agent": "FestivalFit/1.0 educational read-only planner"})
    with urlopen(request, timeout=12) as response:
        if not response.url.startswith(BASE + "/"):
            raise ValueError("Unexpected source redirect")
        body = response.read(4_000_001)
        if len(body) > 4_000_000:
            raise ValueError("Source response too large")
        return json.loads(body.decode("utf-8"))


def parse_showtimes(movies, day, location, queried_at):
    if not isinstance(movies, list) or not isinstance(location, dict) or location.get("id") != LOCATION_ID:
        raise ValueError("Unexpected Shaw source structure")
    records = {}
    for movie in movies:
        if not isinstance(movie, dict) or not isinstance(movie.get("showTimes"), list):
            raise ValueError("Unexpected movie structure")
        for show in movie["showTimes"]:
            if not isinstance(show, dict) or show.get("locationId") != LOCATION_ID:
                continue
            # Exclude IMAX, Dreamers, Lumiere and premium tickets from this first adapter.
            if show.get("locationVenueBrandCode") != "DGTL" or show.get("formatCode") != "DGSD":
                continue
            pid, duration = show.get("performanceId"), show.get("duration")
            if (show.get("displayDate") != day or type(pid) is not int or pid <= 0
                    or type(duration) is not int or not 0 < duration <= 600):
                continue
            title = show.get("primaryTitle")
            if not isinstance(title, str) or not title.strip():
                continue
            try:
                clock = datetime.strptime(show["displayTime"].upper(), "%I:%M %p").time()
                start = datetime.combine(datetime.fromisoformat(day).date(), clock)
            except (ValueError, TypeError, KeyError):
                continue
            end = start + timedelta(minutes=duration + TRAILER_ALLOWANCE)
            code = STATUS.get(show.get("seatingStatus"), "unknown")
            records[f"SHAW-{pid}"] = {
                "title": title, "movie_id": "shaw-movie-" + str(movie["movieId"]),
                "genre": None, "genres": [], "date": day, "start": start.strftime("%H:%M"),
                "end": end.strftime("%H:%M"), "ends_next_day": end.date() != start.date(),
                "duration_min": duration + TRAILER_ALLOWANCE, "film_duration_minutes": duration,
                "end_time_basis": "开场 + 官网片长 + 系统预留20分钟（预告片/出厅估计，非官网散场承诺）",
                "venue": location["name"], "venue_id": VENUE_ID,
                "address": location.get("address"), "hall": show.get("locationVenueName"),
                "poster_url": show.get("posterUrl"), "price_cents": None,
                "availability_code": code,
                "availability": {"available": "官网查询时可售；未锁座，购票前需复查",
                    "selling_fast": "官网查询时快满；未锁座，购票前需复查",
                    "sold_out": "官网标注售罄", "unknown": "库存未确认"}[code],
                "performance_id": pid, "source": "shaw-plq-live", "queried_at": queried_at,
                "source_url": "https://shaw.sg/showtimes?" + urlencode({"date": day, "locationId": LOCATION_ID}),
                "verification_notes": ["来源未提供影片类型；硬性类型筛选时无法确认。"],
            }
    return records


def verified_adult_price(detail, tickets, record):
    """Reject mismatched performances and concession/special/premium prices."""
    if not isinstance(detail, dict) or not isinstance(tickets, list):
        return None
    if (detail.get("id") != record["performance_id"] or detail.get("locationId") != LOCATION_ID
            or detail.get("primaryTitle") != record["title"]
            or detail.get("movieFormat") != "DigitalStandard"
            or detail.get("locationVenueBrand") != "Digital"
            or detail.get("type") != "GeneralScreening"
            or detail.get("duration") != record["film_duration_minutes"]):
        return None
    try:
        actual = datetime.fromisoformat(detail["actualDateTime"])
        if actual.tzinfo is not None:
            actual = actual.astimezone(timezone(timedelta(hours=8)))
        if actual.date().isoformat() != record["date"] or actual.strftime("%H:%M") != record["start"]:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    amounts = set()
    for ticket in tickets:
        if (not isinstance(ticket, dict) or ticket.get("performanceId") != record["performance_id"]
                or ticket.get("ticketType") != "Adult" or ticket.get("pricingTier") != "Standard"):
            continue
        try:
            raw = ticket["salesAmount"]
            if isinstance(raw, bool):
                raise ValueError
            amount = Decimal(str(raw)) * 100
            if not amount.is_finite() or amount <= 0 or amount != amount.to_integral_value():
                raise ValueError
            amounts.add(int(amount))
        except (KeyError, ValueError, InvalidOperation):
            return None
    return amounts.pop() if len(amounts) == 1 else None


class ShawPLQSource:
    name = "shaw-plq-live"

    def __init__(self, *, fetch=fetch_json, clock=None, max_performances=12):
        self.fetch = fetch
        self.clock = clock or (lambda: datetime.now(timezone.utc).isoformat())
        self.max_performances = max_performances

    def query(self, days):
        queried_at, records, failures = self.clock(), {}, []
        try:
            locations = self.fetch("/get_simple_locations")
            location = next(v for v in locations if isinstance(v, dict) and v.get("id") == LOCATION_ID)
            if not location.get("name") or not location.get("address"):
                raise ValueError("Incomplete branch information")
        except Exception as exc:
            raise RetryableError("Shaw PLQ 分店资料暂不可读取。") from exc
        for day in days[:3]:
            try:
                movies = self.fetch("/get_show_times", {"date": day, "movieId": 0,
                    "locationId": LOCATION_ID, "promotionId": 0})
                records.update(parse_showtimes(movies, day, location, queried_at))
            except Exception:
                failures.append({"date": day, "error": "Shaw 当日排片请求失败或结构变化。"})
        if len(days) > 3:
            failures.append({"error": "Shaw 单轮最多查询3天，其余日期未覆盖。"})
        candidates = [r for r in records.values() if r["availability_code"] != "sold_out"]

        def enrich(record):
            path = f"/api/v2/performances/{record['performance_id']}"
            try:
                detail = self.fetch(path)
                tickets = self.fetch(path + "/ticket_types")
                record["price_cents"] = verified_adult_price(detail, tickets, record)
                record["price_source_url"] = BASE + path + "/ticket_types"
                record["price_basis"] = "该场次 Adult/Standard；不含另收在线交易费"
            except Exception:
                pass
            if record["price_cents"] is None:
                record["verification_notes"].append("未确认该场次普通成人票价，不使用优惠票或其他场次价格替代。")

        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(enrich, candidates[:self.max_performances]))
        missing = sum(r["price_cents"] is None or r["availability_code"] == "unknown" for r in candidates)
        if missing:
            failures.append({"error": f"Shaw 有{missing}个场次票价/库存未确认或超出查询上限。"})
        return {"screenings": records,
            "venues": {VENUE_ID: {"name": location["name"], "address": location["address"], "postal_code": "409057"}},
            "scope": "Shaw Paya Lebar Quarter 普通数字2D厅；Adult/Standard票；票价不含在线交易费；散场另加系统预留20分钟估计；类型未知；不含IMAX/精品厅/儿童厅",
            "failures": failures}
