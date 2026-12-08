"""YouTube: новые ролики каналов и их субтитры (yt-dlp, куки вошедшего аккаунта).

Проверено 08.12.2026 с сервера: список роликов канала (`/@канал/videos`, плоский) и субтитры (в т. ч.
автоматические русские) отдаются с куки; без движка JavaScript YouTube отвечает «n challenge solving failed»
и не отдаёт сведения о ролике — нужен node (в Docker-образе копируется из этапа сборки фронтенда).
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import time
from datetime import datetime, timezone
from typing import Any

log = logging.getLogger(__name__)
PREDICTION_TITLE = re.compile(
    r"прогноз|ставк|\bкф\b|\bкэф|экспресс|\bpicks?\b|predictions?|best bets?|parlay|\bodds\b|\bbets?\b", re.I)


class YouTubeError(RuntimeError):
    """Ролик или канал недоступен."""


class YouTubeAuthError(YouTubeError):
    """YouTube требует вход/подтверждение («Sign in to confirm you're not a bot») — куки устарели."""


def is_prediction_title(title: str) -> bool:
    return bool(PREDICTION_TITLE.search(title or ""))


def transcript_from_json3(data: dict[str, Any]) -> str:
    text = " ".join(seg.get("utf8", "") for ev in data.get("events") or [] for seg in ev.get("segs") or [])
    return re.sub(r"\s+", " ", text.replace(">>", " ")).strip()


def pick_track(info: dict[str, Any]) -> tuple[str, str, bool] | None:
    """(язык, адрес json3, автоматические ли). Сначала ручные ru/en, затем автоматические на языке ролика."""
    manual = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}

    def url(tracks: list[dict[str, Any]]) -> str | None:
        return next((t["url"] for t in tracks if t.get("ext") == "json3" and t.get("url")), None)

    for lang in ("ru", "en"):
        for key in [k for k in manual if k == lang or k.startswith(lang + "-")]:
            if (u := url(manual[key])):
                return key, u, False
    orig = [k for k in auto if k.endswith("-orig")]  # исходный язык ролика
    for key in orig + ["ru", "en"]:
        if key in auto and (u := url(auto[key])):
            return key, u, True
    return None


class YouTubeClient:
    def __init__(self, cookies_file: str | None = None, interval_sec: float = 3.0, max_requests: int = 40,
                 js_runtime: str | None = "node", sleep: Any = time.sleep) -> None:
        self.cookies_file, self.interval, self.max_requests = cookies_file or None, interval_sec, max_requests
        self.js_runtime, self.requests, self._sleep, self._last = js_runtime, 0, sleep, 0.0

    def _opts(self, **kw: Any) -> dict[str, Any]:
        opts: dict[str, Any] = {"quiet": True, "no_warnings": True, "skip_download": True, "noprogress": True,
                                "ignore_no_formats_error": True, "socket_timeout": 30}
        if self.cookies_file:
            opts["cookiefile"] = self.cookies_file
        if self.js_runtime and shutil.which(self.js_runtime):
            opts["js_runtimes"] = {self.js_runtime: {}}
        opts.update(kw)
        return opts

    def _pace(self) -> None:
        if self.requests >= self.max_requests:
            raise YouTubeError("лимит запросов цикла")
        wait = self.interval - (time.monotonic() - self._last)
        if wait > 0 and self._last:
            self._sleep(wait)
        self._last = time.monotonic()
        self.requests += 1

    def _extract(self, url: str, **kw: Any) -> dict[str, Any]:
        import yt_dlp

        self._pace()
        try:
            with yt_dlp.YoutubeDL(self._opts(**kw)) as ydl:
                return ydl.sanitize_info(ydl.extract_info(url, download=False))
        except yt_dlp.utils.DownloadError as exc:
            msg = str(exc)
            if re.search(r"sign in|confirm you.re not a bot|cookies", msg, re.I):
                raise YouTubeAuthError(msg[:300]) from exc
            raise YouTubeError(msg[:300]) from exc

    def channel_videos(self, handle: str, limit: int = 8) -> list[dict[str, Any]]:
        """Последние ролики канала: [{id, title, duration}]. handle — «@kapper_top» или полный адрес."""
        url = handle if handle.startswith("http") else f"https://www.youtube.com/{handle if handle.startswith('@') else '@' + handle}"
        url = re.sub(r"/(videos|shorts|streams|featured)/?$", "", url.rstrip("/")) + "/videos"
        info = self._extract(url, extract_flat="in_playlist", playlistend=limit)
        out = []
        for e in info.get("entries") or []:
            if e.get("id") and e.get("title"):
                out.append({"id": e["id"], "title": e["title"], "duration": e.get("duration"),
                            "channel": info.get("channel") or info.get("uploader") or handle})
        return out

    def video(self, video_id: str) -> dict[str, Any]:
        """Сведения о ролике и текст субтитров: {id, title, channel, published, duration, lang, auto, transcript}."""
        import yt_dlp

        info = self._extract(f"https://www.youtube.com/watch?v={video_id}")
        ts = info.get("timestamp") or info.get("release_timestamp")
        published = datetime.fromtimestamp(ts, tz=timezone.utc) if ts else None
        if published is None and info.get("upload_date"):
            published = datetime.strptime(info["upload_date"], "%Y%m%d").replace(tzinfo=timezone.utc)
        out = {"id": video_id, "title": info.get("title") or "", "channel": info.get("channel") or info.get("uploader") or "",
               "published": published, "duration": info.get("duration"), "description": (info.get("description") or "")[:3000],
               "lang": None, "auto": None, "transcript": ""}
        track = pick_track(info)
        if track is None:
            return out
        lang, url, auto = track
        self._pace()
        with yt_dlp.YoutubeDL(self._opts()) as ydl:
            raw = ydl.urlopen(url).read()
        try:
            out["transcript"] = transcript_from_json3(json.loads(raw))
        except ValueError:
            out["transcript"] = ""
        out["lang"], out["auto"] = lang, auto
        return out
