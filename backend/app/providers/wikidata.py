"""Wikidata: поиск Google Knowledge Graph ID (kgmid) турниров без расхода квоты SerpApi.

Документация SerpApi указывает Wikidata («Freebase ID», свойство P646) как источник kgmid.
Проверено 29.11.2026: «La Liga» → Q324867, P646 = /m/09gqx, P17 = Q29 (Испания), P641 = Q2736 (футбол).
Политика Wikimedia требует User-Agent с контактом — указан адрес репозитория проекта.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from app.providers.base import ProviderError

API_URL = "https://www.wikidata.org/w/api.php"
USER_AGENT = "SPORTIQ/0.1 (https://github.com/rishcon/miniapp_bot) python-httpx"

SPORT_QIDS = {"football": "Q2736", "hockey": "Q41466", "basketball": "Q5372", "volleyball": "Q1734", "tennis": "Q847"}
# Коды стран каталога → Q-идентификаторы Wikidata (несколько — допустимые варианты)
COUNTRY_QIDS: dict[str, set[str]] = {
    "es": {"Q29"}, "gb-eng": {"Q21", "Q145"}, "gb": {"Q145"}, "de": {"Q183"}, "it": {"Q38"}, "fr": {"Q142"},
    "nl": {"Q55"}, "pt": {"Q45"}, "tr": {"Q43"}, "sa": {"Q851"}, "ru": {"Q159"}, "ch": {"Q39"},
    "us": {"Q30", "Q16"}, "pl": {"Q36"}, "br": {"Q155"}, "ar": {"Q414"}, "jp": {"Q17"}, "kr": {"Q884"}, "au": {"Q408"},
}


@dataclass(frozen=True)
class Candidate:
    qid: str
    label: str
    freebase_id: str | None
    countries: tuple[str, ...]
    sports: tuple[str, ...]


class WikidataClient:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._http = httpx.Client(timeout=20.0, transport=transport, follow_redirects=True, headers={"User-Agent": USER_AGENT})

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> WikidataClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            r = self._http.get(API_URL, params={**params, "format": "json"})
        except httpx.HTTPError as exc:
            raise ProviderError(f"Wikidata: сетевая ошибка {type(exc).__name__}", retryable=True) from exc
        if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
            raise ProviderError(f"Wikidata: HTTP {r.status_code}")
        return r.json()

    def search(self, text: str, limit: int = 7) -> list[Candidate]:
        found = self._get({"action": "wbsearchentities", "search": text, "language": "en", "limit": limit, "type": "item"})
        ids = [x["id"] for x in found.get("search") or []]
        if not ids:
            return []
        entities = self._get({"action": "wbgetentities", "ids": "|".join(ids), "props": "claims|labels", "languages": "en"})["entities"]
        out = []
        for qid in ids:
            e = entities.get(qid) or {}
            claims = e.get("claims") or {}

            def values(prop: str) -> list[Any]:
                return [c.get("mainsnak", {}).get("datavalue", {}).get("value") for c in claims.get(prop, [])]

            def items(prop: str) -> tuple[str, ...]:
                return tuple(v["id"] for v in values(prop) if isinstance(v, dict) and "id" in v)

            fb = [v for v in values("P646") if isinstance(v, str)]
            out.append(Candidate(qid=qid, label=(e.get("labels", {}).get("en") or {}).get("value", ""),
                                 freebase_id=fb[0] if fb else None, countries=items("P17"), sports=items("P641")))
        return out
