"""Разбор текстового формата фидов Flashscore (`46.flashscore.ninja/46/x/feed/...` и `cjs.initialFeeds`).

Формат проверен по сохранённым HAR (30.11.2026):
- записи разделены `~`;
- поля записи разделены `¬`;
- ключ и значение — `÷` (первое вхождение);
- ключи внутри записи могут повторяться (например, участники одного инцидента: IE/IF/IU/IK/IM),
  поэтому запись хранится как упорядоченный список пар, а не словарь.

Модуль ничего не знает о значении ключей — это делают нормализаторы конкретных фидов.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

RECORD_SEP = "~"
FIELD_SEP = "¬"
KV_SEP = "÷"


@dataclass
class Record:
    pairs: list[tuple[str, str]] = field(default_factory=list)

    @property
    def head(self) -> str | None:
        """Ключ первого поля определяет тип записи (AA — событие, TR — строка таблицы и т. п.)."""
        return self.pairs[0][0] if self.pairs else None

    def get(self, key: str, default: str | None = None) -> str | None:
        for k, v in self.pairs:
            if k == key:
                return v
        return default

    def all(self, key: str) -> list[str]:
        return [v for k, v in self.pairs if k == key]

    def first_dict(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for k, v in self.pairs:
            out.setdefault(k, v)
        return out

    def keys(self) -> list[str]:
        return [k for k, _ in self.pairs]

    def groups(self, start_key: str) -> list[dict[str, str]]:
        """Делит запись на группы, каждая начинается с start_key (для повторяющихся блоков)."""
        out: list[dict[str, str]] = []
        cur: dict[str, str] | None = None
        for k, v in self.pairs:
            if k == start_key:
                cur = {}
                out.append(cur)
            if cur is not None:
                cur.setdefault(k, v)
        return out


def parse_record(raw: str) -> Record:
    pairs: list[tuple[str, str]] = []
    for part in raw.split(FIELD_SEP):
        if not part or KV_SEP not in part:
            continue
        k, v = part.split(KV_SEP, 1)
        pairs.append((k.strip(), v))
    return Record(pairs)


def parse_feed(text: str) -> list[Record]:
    """Пустые записи отбрасываются; неизвестные ключи сохраняются как есть."""
    return [r for r in (parse_record(x) for x in text.split(RECORD_SEP)) if r.pairs]


def iter_by_head(records: Iterable[Record], head: str) -> Iterator[Record]:
    return (r for r in records if r.head == head)


def looks_like_feed(text: str) -> bool:
    return KV_SEP in text and FIELD_SEP in text


# --- значения -----------------------------------------------------------------------------

_NUM = re.compile(r"^-?\d+(?:[.,]\d+)?$")


def to_int(v: str | None) -> int | None:
    if v is None or v.strip() in ("", "-", "?"):
        return None
    try:
        return int(v.strip())
    except ValueError:
        return None


def to_float(v: str | None) -> float | None:
    if v is None:
        return None
    s = v.strip().replace(",", ".").replace(" ", "").replace(" ", "")
    if not s or not _NUM.match(s):
        return None
    return float(s)


def to_ts(v: str | None) -> int | None:
    """Unix-время в секундах (поля AD, DC, KC, LMC, ...)."""
    n = to_int(v)
    return n if n and n > 0 else None


def embedded_feeds(html: str) -> dict[str, str]:
    """Фиды, встроенные в HTML страницы турнира: cjs.initialFeeds['results'] = { data: `...` }."""
    out: dict[str, str] = {}
    pattern = re.compile(r"cjs\.initialFeeds\[['\"]([A-Za-z0-9_-]+)['\"]\]\s*=\s*\{\s*data:\s*`(.*?)`", re.S)
    for m in pattern.finditer(html):
        out[m.group(1)] = m.group(2)
    return out
