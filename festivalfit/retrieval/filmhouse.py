"""Read-only Filmhouse source. Never selects/holds seats or submits bookings.

Listings provide dates/runtime; each booking page must independently match the
title, date and time before its Standard price and ordinary-seat status are used.
No fixture fallback and no guessed prices/availability.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

from ..contracts import RetryableError

LIST_URL = "https://filmhouse.sg/films/"
FAQ_URL = "https://filmhouse.sg/faq/"
VENUE_ID = "filmhouse-golden-mile"
MONTHS = "January February March April May June July August September October November December".split()
WEEKDAYS = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
SGT = timezone(timedelta(hours=8))
GENRES = {"Drama": "剧情", "Comedy": "喜剧", "Thriller": "悬疑", "Mystery": "悬疑",
          "Horror": "恐怖", "Action": "动作", "Adventure": "冒险", "Animation": "动画",
          "Documentary": "纪录片", "Musical": "音乐", "Sci-Fi": "科幻", "Science Fiction": "科幻"}


def fetch_html(url):
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in {"filmhouse.sg", "booking.filmhouse.sg"}:
        raise ValueError("Unexpected source URL")
    request = Request(url, headers={"User-Agent": "FestivalFit/1.0 educational read-only planner"})
    with urlopen(request, timeout=12) as response:
        if urlparse(response.url).hostname not in {"filmhouse.sg", "booking.filmhouse.sg"}:
            raise ValueError("Unexpected source redirect")
        content = response.read(4_000_001)
        if len(content) > 4_000_000:
            raise ValueError("Source response too large")
        return content.decode("utf-8")


def parse_listing(html, days, queried_at):
    """Match advertised month/day/weekday to requested dates near query time.

    The list omits the year. Restrict it to the upcoming 60 days and confirm
    bookable entries against the full booking date later; no distant-year reuse.
    """
    soup = BeautifulSoup(html, "html.parser")
    blocks = soup.select(".jacro-event")
    if not blocks or not soup.select("a.liveeventtitle"):
        raise ValueError("Filmhouse listing structure not recognized")
    today = datetime.fromisoformat(queried_at).astimezone(SGT).date()
    requested = [date.fromisoformat(day) for day in days]
    requested = [day for day in requested if today <= day <= today + timedelta(days=60)]
    records = {}
    for block in blocks:
        title_node = block.select_one("a.liveeventtitle")
        runtime_node = block.select_one(".running-time")
        if title_node is None or runtime_node is None:
            continue
        title = title_node.get_text(" ", strip=True)
        source_url = title_node.get("href", "")
        if not source_url.startswith("https://filmhouse.sg/film/"):
            continue
        spans = [s.get_text(" ", strip=True) for s in runtime_node.select("span")]
        runtime = re.search(r"\b(\d+)\s*mins?\b", runtime_node.get_text(" ", strip=True))
        if not runtime or not 0 < int(runtime[1]) <= 600:
            continue
        duration = int(runtime[1])
        raw_genre = spans[-1] if spans else ""
        genres = list(dict.fromkeys(GENRES.get(g.strip(), g.strip())
                                   for g in raw_genre.split("/") if g.strip()))
        image = block.select_one(".film_img img")
        poster = image.get("src") if image else None
        for listing in block.select(".performance-list-items"):
            day = None
            for node in listing.children:
                if not getattr(node, "get", None):
                    continue
                if "heading" in node.get("class", []):
                    heading = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", node.get_text(" ", strip=True))
                    day = next((d for d in requested if heading ==
                        f"{WEEKDAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"), None)
                if node.name != "li" or day is None:
                    continue
                anchor = node.select_one("a.film_book_button, a.soldfilm_book_button")
                clock = node.select_one(".time")
                if not anchor or not clock:
                    continue
                try:
                    time = datetime.strptime(clock.get_text(strip=True).upper(), "%I:%M %p").time()
                except ValueError:
                    continue
                start = datetime.combine(day, time, SGT)
                end = start + timedelta(minutes=duration)
                book_url = anchor.get("href", "")
                performance = re.fullmatch(r"https://filmhouse\.sg/filmhouse-singapore/booknow/(\d+)/?", book_url)
                sold = "soldfilm_book_button" in anchor.get("class", [])
                identity = f"{source_url}|{day.isoformat()}|{time.isoformat()}"
                sid = "FH-" + (performance[1] if performance else hashlib.sha256(identity.encode()).hexdigest()[:16])
                records[sid] = {
                    "title": title, "movie_id": source_url.rstrip("/"),
                    "genre": genres[0] if genres else None, "genres": genres,
                    "date": day.isoformat(), "start": start.strftime("%H:%M"),
                    "end": end.strftime("%H:%M"), "ends_next_day": end.date() > day,
                    "film_duration_minutes": duration,
                    "venue": "Filmhouse · Golden Mile Tower", "venue_id": VENUE_ID,
                    "address": None, "poster_url": poster, "source_url": source_url,
                    "booking_url": book_url if performance else None,
                    "performance_id": performance[1] if performance else None,
                    "price_cents": None, "availability_code": "sold_out" if sold else "unknown",
                    "availability": "官网标注售罄" if sold else "库存未确认",
                    "source": "filmhouse-live", "queried_at": queried_at,
                    "verification_notes": [],
                }
    return records


def parse_booking(html, record):
    """Use only matching structured Standard prices and ordinary available seats."""
    soup = BeautifulSoup(html, "html.parser")
    node = soup.select_one('script#gtm_data[type="application/json"]')
    if node is None:
        return {"verification_notes": ["订票页未提供可核对的场次价格数据。"]}
    try:
        events = json.loads(node.string or node.get_text())
        items = [item for event in events if isinstance(event, list) and len(event) == 3
                 and event[:2] == ["event", "view_item"] and isinstance(event[2], dict)
                 for item in event[2].get("items", []) if isinstance(item, dict)]
    except (ValueError, TypeError):
        return {"verification_notes": ["订票页结构化数据无法解析。"]}
    matching = [item for item in items if item.get("item_name") == record["title"]
                and item.get("performance_date") == record["date"]
                and item.get("performance_time") == record["start"]
                and item.get("item_category") == "TicketProduct"
                and item.get("item_category2") == "Standard"]
    if not matching:
        return {"verification_notes": ["订票页片名、日期、时间或标准票种未匹配。"]}
    prices = set()
    try:
        for item in matching:
            if isinstance(item.get("price"), bool):
                raise ValueError
            value = Decimal(str(item["price"])) * 100
            if not value.is_finite() or value < 0 or value != value.to_integral_value():
                raise ValueError
            prices.add(int(value))
    except (KeyError, InvalidOperation, ValueError):
        prices.clear()
    result = {"verification_notes": [], "price_basis": "该场次订票页 Standard 票种；不含另收的在线交易费"}
    if len(prices) == 1:
        result["price_cents"] = prices.pop()
    else:
        result["verification_notes"].append("标准票价缺失或不唯一，未推测价格。")
    # A 'Book' link alone does not establish inventory; require ordinary seats.
    seats = soup.select('.seat-type-ST.seat-is-wheelchair-N .seat-available')
    if seats:
        result.update(availability_code="available", availability="查询时有普通座位；未锁座，购票前需复查",
                      available_standard_seats_observed=len(seats))
    else:
        result["verification_notes"].append("未确认可用普通座位；未将其推断为售罄。")
    return result


class FilmhouseSource:
    name = "filmhouse-live"

    def __init__(self, *, fetch=fetch_html, clock=None, max_bookings=24):
        self.fetch = fetch
        self.clock = clock or (lambda: datetime.now(timezone.utc).isoformat())
        self.max_bookings = max_bookings

    def query(self, days):
        queried_at = self.clock()
        try:
            records = parse_listing(self.fetch(LIST_URL), days, queried_at)
        except Exception as exc:
            raise RetryableError("Filmhouse 官网请求失败或页面结构已变化。") from exc
        failures = []
        try:
            faq = BeautifulSoup(self.fetch(FAQ_URL), "html.parser").get_text(" ", strip=True)
            pre_show = bool(re.search(r"around\s+10\s+minutes\s+of\s+trailers", faq, re.I))
            address = "6001 Beach Road, #05-00 Golden Mile Tower, Singapore 199589" if (
                "6001 Beach Road" in faq and "199589" in faq) else None
        except Exception:
            pre_show, address = False, None
            failures.append({"error": "影院资料页暂不可读取，未确认预告片时长。"})
        for record in records.values():
            record["address"] = address
            if pre_show:
                duration = record["film_duration_minutes"] + 10
                start = datetime.fromisoformat(record["date"] + "T" + record["start"])
                end = start + timedelta(minutes=duration)
                record.update(duration_min=duration, end=end.strftime("%H:%M"),
                              ends_next_day=end.date().isoformat() != record["date"],
                              end_time_basis="开场 + 官网片长 + FAQ约10分钟预告片（估计）",
                              timing_source_url=FAQ_URL)
            else:
                record["verification_notes"].append("未确认预告片时长，暂不作为已验证候选。")
        bookable = [r for r in records.values() if r["performance_id"]
                    and r["availability_code"] != "sold_out"]

        def enrich(record):
            url = ("https://booking.filmhouse.sg/websales/sales/FILSIN/actual_book?perfcode="
                   + record["performance_id"] + "&nodecorators=1")
            try:
                details = parse_booking(self.fetch(url), record)
                notes = record["verification_notes"] + details.pop("verification_notes", [])
                record.update(details, verification_notes=notes, price_source_url=url)
            except Exception:
                record["verification_notes"].append("该场次订票页查询失败，价格或库存仍未知。")
            if not pre_show:
                record["price_cents"] = None

        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(enrich, bookable[:self.max_bookings]))
        for record in bookable[self.max_bookings:]:
            record["verification_notes"].append("达到本轮订票页查询上限，未查询价格或库存。")
        unknown = sum(r["price_cents"] is None or r["availability_code"] == "unknown"
                      for r in records.values() if r["availability_code"] != "sold_out")
        if unknown:
            failures.append({"error": f"{unknown} 个场次缺少已确认价格、库存或时间信息。"})
        today = datetime.fromisoformat(queried_at).astimezone(SGT).date()
        if any(not today <= date.fromisoformat(day) <= today + timedelta(days=60) for day in days):
            failures.append({"error": "只查询当前至未来60天的已公布排片，不复用无年份列表到远期日期。"})
        return {"screenings": records,
                "venues": {VENUE_ID: {"name": "Filmhouse · Golden Mile Tower", "address": address}},
                "scope": "Filmhouse官网实时读取；仅Golden Mile Tower；普通Standard票；时间含约10分钟预告片；票价不含另收在线交易费；无锁座保证",
                "failures": failures}
