"""Поставщик Flashscore: разбор сохранённых ответов (HAR) без сетевых запросов.

Модули: text_parser (формат ÷¬~), graphql_parser, har_importer, tournaments, standings, matches,
statistics, lineups, players, h2h, odds, models. Сеть — client.py (не разрешена, см. там).
"""

from app.providers.flashscore.models import FORMAT_VERSION, PROVIDER

__all__ = ["FORMAT_VERSION", "PROVIDER"]
