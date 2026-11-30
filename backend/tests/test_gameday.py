from datetime import date, datetime, timezone

from app.services.gameday import bounds, game_day


def test_night_match_belongs_to_previous_evening() -> None:
    # 00:30 по Алматы 1 декабря (19:30 UTC 30 ноября) — вечер 30 ноября
    assert game_day(datetime(2026, 11, 30, 19, 30, tzinfo=timezone.utc)) == date(2026, 11, 30)
    # 06:00 по Алматы — начало нового игрового дня
    assert game_day(datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc)) == date(2026, 12, 1)
    assert game_day(datetime(2026, 12, 1, 0, 59, tzinfo=timezone.utc)) == date(2026, 11, 30)


def test_bounds_are_06_to_06_local() -> None:
    start, end = bounds(date(2026, 12, 1))
    assert start == datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 2, 1, 0, tzinfo=timezone.utc)
