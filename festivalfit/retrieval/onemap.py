"""Route provider using Singapore's official OneMap API (owner: Member B).

Status: written from OneMap's public API documentation but NOT yet tested
against the live service (the development environment cannot reach it).
Run ``python -B -m festivalfit.retrieval.check_live`` on a machine with
internet access and a OneMap account before relying on it.

Setup
-----
OneMap needs a free account (https://www.onemap.gov.sg/apidocs/register).
Put ONE of these in your local environment (never commit them):

* ``ONEMAP_TOKEN``                        -- an access token, or
* ``ONEMAP_EMAIL`` and ``ONEMAP_PASSWORD`` -- the token is fetched and cached.

Venues need coordinates. A venue record may carry ``lat``/``lon``; otherwise
its ``postal_code`` or ``address`` is geocoded with OneMap's search endpoint.
"""
from __future__ import annotations

import json
import os
import time
import math
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Optional

from ..contracts import RetryableError

BASE = "https://www.onemap.gov.sg"
TIMEOUT_S = 8
ROUTE_TYPES = {"transit": "pt", "walk": "walk", "taxi": "drive"}


class OneMapRoutes:
    name = "onemap"

    def __init__(self, token: Optional[str] = None, email: Optional[str] = None,
                 password: Optional[str] = None, opener=None):
        self._token = token or os.getenv("ONEMAP_TOKEN")
        self._token_expiry = float("inf") if self._token else 0.0
        self._email = email or os.getenv("ONEMAP_EMAIL")
        self._password = password or os.getenv("ONEMAP_PASSWORD")
        self._open = opener or (lambda req: urllib.request.urlopen(req, timeout=TIMEOUT_S))
        self._geo_cache: dict[str, tuple[float, float]] = {}
        self._route_cache: dict[tuple, int] = {}

    @property
    def configured(self) -> bool:
        return bool(self._token or (self._email and self._password))

    # -- HTTP ----------------------------------------------------------------
    def _get_json(self, url: str, headers: Optional[dict] = None, data: Optional[bytes] = None) -> dict:
        req = urllib.request.Request(url, data=data, headers=headers or {},
                                     method="POST" if data is not None else "GET")
        try:
            with self._open(req) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504):
                raise RetryableError(f"OneMap temporary error {exc.code}") from exc
            raise RetryableError(f"OneMap request failed with HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RetryableError(f"OneMap unreachable: {exc}") from exc

    def _auth(self) -> str:
        if self._token and time.time() < self._token_expiry - 60:
            return self._token
        if not (self._email and self._password):
            raise RetryableError("OneMap is not configured (set ONEMAP_TOKEN or ONEMAP_EMAIL/ONEMAP_PASSWORD)")
        body = json.dumps({"email": self._email, "password": self._password}).encode()
        data = self._get_json(f"{BASE}/api/auth/post/getToken", {"Content-Type": "application/json"}, body)
        self._token = data.get("access_token")
        if not self._token:
            raise RetryableError("OneMap did not return an access token")
        self._token_expiry = float(data.get("expiry_timestamp") or time.time() + 3 * 24 * 3600)
        return self._token

    # -- geocoding -----------------------------------------------------------
    def _coords(self, venue_id: str, venues: dict) -> Optional[tuple[float, float]]:
        v = venues.get(venue_id) or {}
        if v.get("lat") is not None and v.get("lon") is not None:
            return float(v["lat"]), float(v["lon"])
        query = v.get("postal_code")
        if not query:
            address = v.get("address") or ""
            # Unit/floor information often makes an otherwise valid Singapore
            # address return zero results. Prefer its explicit trailing postcode.
            postal = re.search(r"\b(\d{6})\s*$", address)
            query = postal[1] if postal else address
        if not query:
            return None
        if query not in self._geo_cache:
            url = f"{BASE}/api/common/elastic/search?" + urllib.parse.urlencode(
                {"searchVal": query, "returnGeom": "Y", "getAddrDetails": "Y", "pageNum": 1})
            results = self._get_json(url, {"Authorization": self._auth()}).get("results") or []
            if not results:
                return None
            self._geo_cache[query] = (float(results[0]["LATITUDE"]), float(results[0]["LONGITUDE"]))
        return self._geo_cache[query]

    # -- route provider interface ----------------------------------------------
    def lookup(self, from_venue: str, to_venue: str, depart_at: Optional[str], mode: str,
               venues: Optional[dict] = None) -> Optional[int]:
        """Travel minutes, ``None`` if OneMap has no route or the venues cannot be located."""
        if not self.configured:
            return None
        venues = venues or {}
        start, end = self._coords(from_venue, venues), self._coords(to_venue, venues)
        if start is None or end is None:
            return None
        if mode not in ROUTE_TYPES:
            return None
        route_type = ROUTE_TYPES[mode]
        when = datetime.fromisoformat(depart_at) if depart_at else datetime.now()
        if when.tzinfo is not None:
            from datetime import timedelta, timezone
            when = when.astimezone(timezone(timedelta(hours=8)))
        cache_key = (from_venue, to_venue, route_type, start, end, when.isoformat())
        if cache_key in self._route_cache:
            minutes, saved_at = self._route_cache[cache_key]
            if time.time() - saved_at < 300:
                return minutes
        params = {"start": f"{start[0]},{start[1]}", "end": f"{end[0]},{end[1]}", "routeType": route_type}
        if route_type == "pt":
            params.update({"date": when.strftime("%m-%d-%Y"), "time": when.strftime("%H:%M:%S"),
                           "mode": "TRANSIT", "maxWalkDistance": 1000, "numItineraries": 1})
        url = f"{BASE}/api/public/routingsvc/route?" + urllib.parse.urlencode(params)
        data = self._get_json(url, {"Authorization": self._auth()})
        seconds = None
        if route_type == "pt":
            itineraries = (data.get("plan") or {}).get("itineraries") or []
            if itineraries:
                seconds = itineraries[0].get("duration")
        else:
            seconds = (data.get("route_summary") or {}).get("total_time")
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
            return None
        minutes = max(1, math.ceil(seconds / 60))
        self._route_cache[cache_key] = (minutes, time.time())
        return minutes
