"""Open-Meteo: геокодинг и почасовой прогноз погоды. Без ключа.

Формат сверен с реальными ответами 29.11.2026:
  geocoding-api.open-meteo.com/v1/search?name=&count=&language=ru&countryCode=
  api.open-meteo.com/v1/forecast?latitude&longitude&hourly=...&wind_speed_unit=ms&timezone=UTC
Прогноз доступен примерно на 16 дней вперёд.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.providers.base import ProviderError

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HOURLY = "temperature_2m,precipitation_probability,precipitation,wind_speed_10m,relative_humidity_2m,weather_code"

# Коды погоды WMO → описание
WMO_RU = {
    0: "ясно", 1: "преимущественно ясно", 2: "переменная облачность", 3: "пасмурно",
    45: "туман", 48: "изморозь, туман", 51: "слабая морось", 53: "морось", 55: "сильная морось",
    56: "ледяная морось", 57: "сильная ледяная морось", 61: "небольшой дождь", 63: "дождь", 65: "сильный дождь",
    66: "ледяной дождь", 67: "сильный ледяной дождь", 71: "небольшой снег", 73: "снег", 75: "сильный снег",
    77: "снежные зёрна", 80: "небольшой ливень", 81: "ливень", 82: "сильный ливень",
    85: "снегопад", 86: "сильный снегопад", 95: "гроза", 96: "гроза с градом", 99: "сильная гроза с градом",
}


@dataclass(frozen=True)
class Location:
    name: str
    latitude: float
    longitude: float
    country_code: str | None


@dataclass(frozen=True)
class HourForecast:
    time: datetime
    temperature_c: float | None
    precipitation_probability: int | None
    precipitation_mm: float | None
    wind_ms: float | None
    humidity_pct: int | None
    weather_code: int | None

    @property
    def condition(self) -> str | None:
        return WMO_RU.get(self.weather_code) if self.weather_code is not None else None


class OpenMeteoClient:
    def __init__(self, transport: httpx.BaseTransport | None = None, timeout: float = 20.0) -> None:
        self._http = httpx.Client(timeout=timeout, transport=transport, headers={"User-Agent": "SPORTIQ/0.1"})

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> OpenMeteoClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._http.get(url, params=params)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Open-Meteo: сетевая ошибка {type(exc).__name__}", retryable=True) from exc
        if response.status_code != 200:
            raise ProviderError(f"Open-Meteo: HTTP {response.status_code}", retryable=response.status_code >= 500)
        body = response.json()
        if body.get("error"):
            raise ProviderError(f"Open-Meteo: {body.get('reason')}")
        return body

    def geocode(self, city: str, country_code: str | None) -> Location | None:
        params: dict[str, Any] = {"name": city, "count": 5, "language": "ru", "format": "json"}
        if country_code:
            params["countryCode"] = country_code
        results = self._get(GEOCODE_URL, params).get("results") or []
        if not results:
            return None
        # только населённый пункт (PPL*): аэропорт или район с тем же названием не принимается
        r = next((x for x in results if str(x.get("feature_code") or "PPL").startswith("PPL")), None)
        if r is None:
            return None
        return Location(name=r.get("name") or city, latitude=float(r["latitude"]), longitude=float(r["longitude"]),
                        country_code=r.get("country_code"))

    def forecast_at(self, latitude: float, longitude: float, at: datetime) -> HourForecast | None:
        """Прогноз на ближайший час к моменту начала матча (UTC)."""
        at = at.astimezone(timezone.utc)
        hour = (at + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)
        body = self._get(FORECAST_URL, {
            "latitude": latitude, "longitude": longitude, "hourly": HOURLY, "wind_speed_unit": "ms",
            "timezone": "UTC", "start_date": hour.date().isoformat(), "end_date": hour.date().isoformat(),
        })
        hourly = body.get("hourly") or {}
        times = hourly.get("time") or []
        key = hour.strftime("%Y-%m-%dT%H:00")
        if key not in times:
            return None
        i = times.index(key)

        def val(name: str) -> Any:
            values = hourly.get(name) or []
            return values[i] if i < len(values) else None

        return HourForecast(
            time=hour, temperature_c=val("temperature_2m"), precipitation_probability=val("precipitation_probability"),
            precipitation_mm=val("precipitation"), wind_ms=val("wind_speed_10m"),
            humidity_pct=val("relative_humidity_2m"), weather_code=val("weather_code"),
        )
