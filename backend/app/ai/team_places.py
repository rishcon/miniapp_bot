"""Домашние города команд — для расчёта перелётов (ИИ с поиском в интернете, один запрос на пачку команд).

Ответ ИИ не принимается на веру: город затем ищется геокодингом (Open-Meteo) — не найден на карте, значит
не принят. Результат хранится навсегда (`team_places`), повторно не запрашивается.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, Field

from app.config import Settings

logger = logging.getLogger(__name__)

INSTRUCTIONS = """Для каждой спортивной команды из списка найди в интернете её домашний город — город, где находится её домашняя арена или стадион в текущем сезоне.
Правила:
1. city — название города по-английски, как на карте ("London", "Nizhny Novgorod", "Milan"); city_ru — то же по-русски ("Лондон", "Нижний Новгород", "Милан"); country_code — двухбуквенный код страны ISO 3166-1 (GB, RU, IT; для Англии — GB).
2. Сборные и команды без постоянного домашнего города пропусти (не включай в ответ).
3. Если не уверен, пропусти команду. Ничего не выдумывай.
4. index — номер команды из списка; team — название без пояснений в скобках."""


class TeamCity(BaseModel):
    index: int = Field(description="номер команды в списке запроса")
    team: str
    city: str = Field(description="домашний город команды по-английски")
    city_ru: str = Field(default="", description="домашний город команды по-русски")
    country_code: str = Field(description="ISO 3166-1 alpha-2")


class TeamCities(BaseModel):
    items: list[TeamCity]


def find_home_cities(settings: Settings, teams: list[dict[str, Any]], client: Any = None) -> list[TeamCity] | None:
    """teams: [{name, sport, country?}]. None — запрос не удался."""
    import openai

    from app.ai.explainer import make_client

    client = client or make_client(settings)
    lines = [f"{i}. {t['name']} — {t['sport']}" + (f", страна турнира: {t['country']}" if t.get("country") else "")
             for i, t in enumerate(teams, start=1)]
    kwargs: dict[str, Any] = {
        "model": settings.ai_model, "instructions": INSTRUCTIONS, "input": "Команды:\n" + "\n".join(lines),
        "text_format": TeamCities, "tools": [{"type": "web_search", "search_context_size": "low"}],
        "max_output_tokens": max(settings.ai_max_output_tokens, 4000), "store": False,
    }
    if settings.openai_reasoning_effort:
        kwargs["reasoning"] = {"effort": settings.openai_reasoning_effort}
    try:
        response = client.responses.parse(**kwargs)
    except (openai.APIError, ValueError) as exc:  # ValueError — обрезанный или не по схеме ответ
        logger.warning("ИИ (города команд): %s", str(exc)[:300])
        return None
    parsed = getattr(response, "output_parsed", None)
    return list(parsed.items) if parsed is not None else None
