"""Конфигурация из переменных окружения. Секреты только здесь, никогда в коде и не в frontend."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from typing_extensions import Annotated


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    env: Literal["dev", "demo", "prod"] = "dev"

    database_url: str = "sqlite:///./sportiq.db"

    # Telegram
    bot_token: str = ""
    webapp_url: str = "https://rishcon.github.io/miniapp_bot/"
    # Разрешённые Telegram ID через запятую: ALLOWED_TELEGRAM_IDS=123,456
    allowed_telegram_ids: Annotated[list[int], NoDecode] = Field(default_factory=list)
    # Кому слать оповещения о недоступности источников (ТЗ, раздел 12); пусто — первому из ALLOWED_TELEGRAM_IDS
    alert_telegram_ids: Annotated[list[int], NoDecode] = Field(default_factory=list)
    # Срок действия initData (auth_date), секунды
    initdata_max_age_sec: int = 24 * 3600

    # Сессия, выдаваемая после проверки initData
    session_secret: str = ""
    session_ttl_sec: int = 12 * 3600

    # Вход без Telegram — только при ENV=dev и явно заданном ID
    dev_auth_user_id: int | None = None

    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "https://rishcon.github.io",
        ]
    )

    timezone_default: str = "Asia/Almaty"

    # Поставщики данных. Ключи только на сервере.
    api_sports_key: str = ""
    # Дневной лимит запросов на каждый API (бесплатный тариф API-Sports — 100)
    api_sports_daily_limit: int = 100
    # Сколько запросов оставлять в резерве, не расходуя на синхронизацию
    api_sports_reserve: int = 10

    # Поставщик теннисных данных (docs.tennis-api.com / RapidAPI, FREE: 50 запросов/сутки)
    tennis_api_key: str = ""
    tennis_api_host: str = "tennis-api-atp-wta-itf.p.rapidapi.com"
    tennis_api_daily_limit: int = 50
    tennis_api_reserve: int = 5
    tennis_sync_interval_min: int = 360
    tennis_rankings_ttl_hours: int = 24
    tennis_profile_ttl_hours: int = 72

    # Экспрессы (правила заказчика, раздел 5 ТЗ) и отбор market-v1
    # Букмекеры, чьи коэффициенты показываются и идут в экспресс (по приоритету).
    # Olimpbet и Winline у API-Sports отсутствуют.
    odds_bookmakers: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["1xBet", "Winline", "Olimpbet"])
    # Какие конторы используются вообще (оценка вероятности и показ); «*» — все (тесты)
    odds_allowed_bookmakers: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["1xBet", "Winline", "Olimpbet"])
    # Точные названия, которые не используются никогда: Winline.ru из Flashscore заморожен (04.12.2026)
    odds_excluded_bookmakers: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["Winline.ru"])
    # С 10.12.2026 (решение пользователя): 2 события, кэф события 1.30–2.10, общий кэф от 3.00, иначе от 2.50;
    # с 11.12.2026 у экспресса №1 — от 2.20 (express_slot_min_totals).
    # История 01.08.2025–09.12.2026: 2 события от 3.00 проходят ~29%, от 2.50 ~33%, 3 события от 3.00 ~25%.
    # Было: 08.12 вечер — 2–3 от 3.00; 08.12 утро — 2 от 2.20; 07.12 — 2 от 2.50/2.60; до 07.12 — 2–3 от 3.00.
    # Проверка перед матчем предупреждает, если общий кэф опустился ниже express_min_total_odds (запас на просадку).
    express_min_total_odds: float = 2.9
    express_build_min_total_odds: float = 3.0
    # С 10.12.2026 (решение пользователя): если от 3.00 комбинации нет — экспресс от этого порога (0 — не снижать).
    # Предупреждение перед матчем у такого экспресса — ниже порога минус тот же запас (2.5 → 2.4).
    # С 16.12.2026 (решение заказчика: оба экспресса от 3.00) — запасного порога нет.
    express_fallback_min_total_odds: float = 0.0
    # Порог общего кэфа по номеру экспресса дня. 11.12.2026 утро: №1 от 2.20; вечер (заказчик: минимум 2.50) —
    # №1 от 2.50, №2 от 3.00 (с запасным 2.50). 16.12.2026 (заказчик): оба от 3.00, всегда два. Пусто — у всех build_min/fallback.
    # Запасной порог применяется, только если он ниже порога номера (у №1 запасного нет).
    # 21.12.2026 (заказчик): один экспресс в день от 2.50.
    express_slot_min_totals: Annotated[list[float], NoDecode] = Field(default_factory=lambda: [2.5])
    # Виды спорта «в последнюю очередь» (21.12.2026, заказчик: футбол проходит хуже ожидания — 19 из 49 событий
    # при ~29, остальные виды — по ожиданию рынка): из пар сначала берутся те, где таких событий меньше всего;
    # пара с футболом — только если без него ничего не набирается. Пусто — без приоритета.
    express_deprioritized_sports: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["football"])
    # С какого игрового дня действуют нынешние правила отбора: раздел «Учёт» считает «до» и «после» отдельно
    express_rules_since: str = "2026-12-21"
    # Сначала вероятность прохода пары; мнения экспертов решают только среди пар, чья совместная вероятность
    # ниже лучшей не больше чем на express_support_tolerance (11.12.2026, исследование Codex: поддержка раньше
    # вероятности дала пару 31% вместо 41%). С вечера 11.12 — у всех номеров (было только у №1).
    express_probability_first: bool = True
    express_support_tolerance: float = 0.02
    # Пара не берётся, если цена у конторы экспресса старше часа (ODDS_STALE_AFTER); перед этим кэфы 2–3 лучших
    # пар запрашиваются заново (сборка в два прохода). 11.12.2026, исследование Codex.
    express_block_stale_quotes: bool = True
    # Перед сборкой — дозапрос недостающей конторы (обычно Olimpbet) для матчей, где исход есть у двух контор,
    # а правилу числа контор не хватает третьей; не больше стольких матчей за сборку. 13.12.2026, отчёт Codex.
    express_prefetch_max: int = 60
    # Поправка вероятности рынка в футболе (наклон к логарифму шансов; 0 — без поправки), когда нет цены Pinnacle.
    # 11.12.2026: история 1xBet 10.2025–12.2026 — наклон 1,12–1,13 на трёх отсечениях, logloss лучше на ~0,003.
    express_football_recal_slope: float = 1.13
    # Сколько событий в экспрессе бота (через запятую: «2» или «2,3»). С 10.12.2026 — только 2: при том же общем
    # кэфе 3 события проходят реже (маржа с каждого события; история 01.08.2025–09.12.2026: 25% против 29%)
    express_leg_counts: Annotated[list[int], NoDecode] = Field(default_factory=lambda: [2])
    # Не брать исходы, которые на истории проходят устойчиво хуже оценки рынка (обе половины периода):
    # «обе забьют — нет», баскетбол — тотал меньше, волейбол — тотал больше и фора с минусом (express.weak_segment)
    express_skip_weak_segments: bool = True
    # Не брать исход, если статистика команд явно против (довод «против» по цифрам и ни одного «за»):
    # например, «Байер забьёт меньше 2.5» при 3 голах за игру в 5 матчах (11.12.2026). rationale.stats_against
    express_stats_filter: bool = True
    express_max_per_day: int = 1  # с 21.12.2026 (заказчик) — один экспресс в день
    express_leg_min_odds: float = 1.30
    express_leg_max_odds: float = 2.10
    # Минимум букмекеров, котирующих исход, для рыночной оценки
    express_min_bookmakers: int = 3
    # Свой минимум контор: «вид спорта или ID турнира:число» через запятую
    # (у Winline во Flashscore нет волейбола и НХЛ — проверено 02.12.2026)
    express_min_bookmakers_by_sport: str = "volleyball:2,hk-nhl:2,individual_total:2"
    # Предварительный отчёт — не позднее чем за столько часов до начала события
    express_min_lead_hours: float = 8.0
    # Сколько запросов odds на вид спорта тратить на поиск кандидатов за один запуск
    odds_budget_per_sport: int = 15
    # Повторная проверка за N минут до начала
    recheck_minutes: int = 30
    recheck_news: bool = True  # свежий поиск новостей ИИ при повторной проверке (предупреждает, не снимает)
    # Изменение коэффициента, после которого событие считается изменённым
    odds_change_threshold: float = 0.15
    # Время запуска сборки (местное время пользователя по умолчанию)
    build_local_times: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["07:00", "12:00"])
    # Интервал синхронизации расписания и счёта, минуты
    games_sync_interval_min: int = 240

    # ИИ (описания, проверка новостей, города команд). Модель пишет текст только по переданным фактам;
    # коэффициенты, составы и вероятности она не определяет (раздел 9 ТЗ).
    # Поставщик: openai (напрямую) или openrouter (тот же Responses API, любые модели; с 08.12.2026).
    ai_provider: str = "openai"
    openai_api_key: str = ""
    openai_model: str = "gpt-5-mini"
    openrouter_api_key: str = ""
    # DeepSeek V4.1 Flash — 08.12.2026 у самого дешёвого провайдера $0.05 / $0.48 за 1 млн токенов (вход / выход)
    openrouter_model: str = "deepseek/deepseek-v4.1-flash"
    # поиск в интернете (сервер-инструмент openrouter:web_search): exa — $0.007 за поиск (08.12.2026)
    openrouter_search_engine: str = "exa"
    openrouter_search_max_results: int = 5
    openrouter_search_max_uses: int = 2
    # Описание экспресса переписывается при смене фактов (погода, новости) не чаще раза в N часов; новая версия
    # отчёта (смена кэфов, событий) получает описание сразу. Было 3 ч — до 30 описаний в день.
    ai_explain_refresh_hours: int = 12
    # Пусто — параметр reasoning не отправляется (для моделей без рассуждений)
    openai_reasoning_effort: str = "low"
    ai_max_output_tokens: int = 4000
    # описание прогноза пишется с большим рассуждением (тон и связность важнее скорости; 2–3 вызова в день)
    ai_explain_reasoning_effort: str = "medium"
    # Защита бюджета: не больше стольких вызовов модели в сутки (UTC)
    ai_daily_call_limit: int = 80
    # Проверка кандидатов экспресса: ИИ ищет в интернете травмы, дисквалификации, ротацию (только снимает события)
    ai_precheck_enabled: bool = True
    # Снимать ли событие при серьёзных доводах ИИ «против». С 10.12.2026 — нет, только предупреждение (решение
    # пользователя): снятые ИИ события прошли 68% при ожидаемых 64% (19 шт.), их кэфы к матчу чаще падали —
    # новости к моменту поиска уже в цене. Проверка продолжает искать и показывать новости.
    ai_precheck_veto: bool = False
    ai_precheck_max_per_build: int = 8
    ai_precheck_ttl_hours: int = 6
    ai_precheck_search_context: str = "low"  # low | medium | high — объём страниц для поиска (влияет на цену)

    # The Odds API: цены Pinnacle и бирж — честная вероятность (ключ в .env: The_Odds_API). Бесплатно 500 кредитов/мес.
    the_odds_api: str = ""
    oddsapi_enabled: bool = True
    oddsapi_daily_credits: int = 16
    oddsapi_monthly_credits: int = 500
    oddsapi_reserve: int = 20
    oddsapi_ttl_hours: int = 6
    sharp_max_loss: float = 0.03  # исход с кэфом ниже честного (по Pinnacle) больше чем на 3% не берётся

    # SerpApi (Google Sports API + Google Search API). Бесплатный тариф — 250 поисков в месяц.
    serpapi_key: str = ""
    serpapi_enabled: bool = False
    serpapi_monthly_limit: int = 250
    serpapi_monthly_reserve: int = 30
    serpapi_daily_limit: int = 7
    serpapi_hl: str = "en"
    serpapi_gl: str = "us"
    serpapi_sync_interval_min: int = 60
    # Сроки актуальности кеша (часы)
    serpapi_ttl_ids_hours: int = 30 * 24
    serpapi_ttl_standings_hours: int = 48
    serpapi_ttl_games_hours: int = 7 * 24
    serpapi_ttl_schedule_hours: int = 24
    serpapi_ttl_players_hours: int = 72
    serpapi_ttl_news_hours: int = 12

    # Открыть приложение в обычном браузере без Telegram (любой, у кого есть ссылка). По ТЗ — false.
    public_access: bool = False

    # --- Источники футбольных данных ---
    # Футбол: единственный источник статистики — Flashscore. Старые поставщики сохранены для отката
    # (FOOTBALL_PROVIDER=api-sports и FOOTBALL_API_SPORTS_ENABLED=true / FOOTBALL_SERPAPI_ENABLED=true).
    football_provider: Literal["flashscore", "api-sports"] = "flashscore"
    football_api_sports_enabled: bool = False
    football_serpapi_enabled: bool = False
    # Виды спорта, которые берутся из Flashscore (сетевой сбор). Для них API-Sports выключен, если сетевой сбор
    # разрешён; без права на сетевой сбор хоккей возвращается к API-Sports. Откат хоккея: HOCKEY_API_SPORTS_ENABLED=true.
    # Теннис: расписание, категории, рейтинги и H2H — Tennis API; коэффициенты, сеты, статистика и русские имена —
    # Flashscore (матчи связываются по игрокам).
    flashscore_sports: str = "football,hockey,tennis,basketball,volleyball"
    hockey_api_sports_enabled: bool = False
    basketball_api_sports_enabled: bool = False  # откат баскетбола на API-Sports
    volleyball_api_sports_enabled: bool = False  # откат волейбола на API-Sports

    # --- Flashscore: сетевой сбор только при наличии прав на автоматизированное использование данных ---
    flashscore_provider_enabled: bool = True
    flashscore_network_enabled: bool = False
    # Ссылка/номер договора или письменного разрешения Livesport; без неё сетевой сбор не запускается
    flashscore_usage_permission: str = ""
    flashscore_site_url: str = "https://www.flashscorekz.com"
    flashscore_graphql_url: str = "https://46.ds.lsapp.eu/pq_graphql"
    flashscore_project_id: str = "46"
    flashscore_request_interval_sec: float = 3.0
    flashscore_daily_request_limit: int = 600
    flashscore_cycle_request_limit: int = 150  # 5 видов спорта: ~100 турниров + коэффициенты; ≤3600/сутки
    flashscore_sync_interval_min: int = 60
    flashscore_history_seasons: int = 5
    flashscore_details_days_back: int = 3
    flashscore_details_days_ahead: int = 2
    flashscore_geo_code: str = "KZ"
    flashscore_geo_subdivision: str = "KZ71"
    # Дополнительные регионы для коэффициентов: «страна:регион» через запятую (RU — Winline.ru).
    # С 04.12.2026 пусто: котировки Winline.ru во Flashscore заморожены (active=false), Winline берётся с winline.kz
    flashscore_extra_odds_geos: str = ""
    # Olimpbet.kz — дополнительный поставщик котировок (публичный JSON-API сайта)
    # История коэффициентов для проверки модели model-v1: догрузка на остаток суточного лимита Flashscore
    model_history_since: str = "2025-08-01"  # пусто — не догружать
    model_history_requests_per_cycle: int = 400
    model_history_reserve: int = 1500
    olimpbet_enabled: bool = True
    olimpbet_request_interval_sec: float = 3.0
    olimpbet_daily_request_limit: int = 3000  # с живым счётом (раз в 3 мин на вид спорта с идущими матчами)
    olimpbet_odds_window_hours: int = 48  # коэффициенты матча (~1 МБ) — только для ближайших матчей (= окно привязки)
    olimpbet_link_interval_min: int = 60
    # Winline.kz — дополнительный поставщик котировок (публичный JSON-API сайта) вместо Winline.ru из Flashscore
    winline_enabled: bool = True
    winline_request_interval_sec: float = 2.0
    winline_daily_request_limit: int = 2000
    winline_odds_window_hours: int = 72
    winline_link_interval_min: int = 60
    winline_odds_interval_min: int = 10
    # Прогнозы экспертов с открытых сайтов (этап 2 ТЗ): сбор раз в час, на отбор не влияют
    experts_enabled: bool = True
    experts_interval_min: int = 60
    experts_request_interval_sec: float = 2.0
    experts_daily_request_limit: int = 600
    experts_sites: str = "bookmaker-ratings,stavka,legalbet,prognozist,vprognoze,betmatchpoint"
    experts_pages: str = "bookmaker-ratings:3,stavka:2,legalbet:2,prognozist:4,vprognoze:5,betmatchpoint:1"

    # ИИ по мнениям экспертов: извлечение ставок из субтитров и вывод по матчу — свой суточный лимит,
    # чтобы не расходовать AI_DAILY_CALL_LIMIT (описания экспрессов, проверка новостей)
    experts_ai_daily_limit: int = 150
    experts_verdict_hours_ahead: int = 30
    experts_verdict_min_opinions: int = 3
    experts_verdict_refresh_hours: int = 3
    # YouTube-каналы с прогнозами: новые ролики, субтитры (yt-dlp + куки вошедшего аккаунта)
    # мнения экспертов при отборе событий бота: «против» — событие снимается, «за» — пара с поддержкой предпочтительнее
    express_experts_enabled: bool = True
    express_experts_min_opinions: int = 3
    # второй экспресс за день — только если каждое его событие поддерживают эксперты (решение заказчика 08.12);
    # с 16.12.2026 выключено: заказчик хочет два экспресса каждый день
    express_second_requires_support: bool = False
    youtube_enabled: bool = True
    youtube_cookies_file: str = ""
    youtube_channels: str = ("@kapper_top,@Overbetting-TV,@BookmakersratingRu,@tennis_bolshoi,@senvik1,@hockey24,"
                             "@gotballplus,@GuyBostonSports,@powervolleyballofficial")
    youtube_videos_per_channel: int = 8
    youtube_max_age_hours: int = 72
    youtube_request_interval_sec: float = 3.0
    youtube_max_requests: int = 80  # за цикл: список канала — 1, ролик — 2 (страница и субтитры)
    # Telegram-каналы прогнозистов (с 12.12.2026): читаются через аккаунт Telegram (Telethon, MTProto) — так видны
    # и закрытые каналы, на которые аккаунт подписан. api_id/api_hash — с my.telegram.org; вход один раз:
    # `python -m app.cli telegram-login` (код из Telegram вводится в терминале, файл сессии — TELEGRAM_SESSION_FILE).
    telegram_enabled: bool = True
    telegram_api_id: int = 0
    telegram_api_hash: str = ""
    telegram_session_file: str = "telegram.session"
    # каналы через запятую: имя (game_begins7), ссылка t.me/<имя> или приглашение t.me/+<код>
    telegram_channels: str = ("https://t.me/game_begins7,https://t.me/+QjfGfRlFsfIyZDUy,"
                              "https://t.me/+R6d7-YptI4FjODE6,https://t.me/+C_FguwV4Kt5jNjYy")
    telegram_posts_per_channel: int = 30
    telegram_max_age_hours: int = 48
    telegram_max_images_per_cycle: int = 40  # картинок (купонов) в ИИ за цикл
    # модель для постов с картинкой; пусто — основная модель ИИ (DeepSeek V4.1 Flash принимает картинки)
    telegram_vision_model: str = ""
    # сайты экспертов, которые только показываются и считаются (experts-stats), но не влияют на отбор экспрессов
    # и вывод ИИ по мнениям — заморозка правил до конца декабря 2026 (решение пользователя 11.12)
    experts_observe_sites: str = "telegram"

    @property
    def observe_sites(self) -> frozenset[str]:
        return frozenset(s.strip() for s in self.experts_observe_sites.split(",") if s.strip())

    @property
    def experts_site_pages(self) -> dict[str, int]:
        pages = {}
        for part in self.experts_pages.split(","):
            name, _, n = part.strip().partition(":")
            if name and n.isdigit():
                pages[name] = int(n)
        return {s.strip(): pages.get(s.strip(), 1) for s in self.experts_sites.split(",") if s.strip()}

    flashscore_media_per_cycle: int = 60
    # Локальное хранилище медиа (эмблемы клубов), раздаётся backend по /media/
    media_dir: str = "media"
    # Собранный фронтенд (Docker: /app/frontend) — отдаётся с корня того же адреса, что и API. Пусто — не отдаётся.
    frontend_dir: str = ""

    # --- Flashscore: импорт сохранённых HAR (исследование форматов) ---
    flashscore_enabled: bool = True
    # Папка, куда пользователь кладёт HAR; worker импортирует новые файлы (без сети)
    flashscore_har_dir: str = "../research/flashscore"
    flashscore_import_interval_min: int = 30

    @field_validator("allowed_telegram_ids", "alert_telegram_ids", mode="before")
    @classmethod
    def _split_ids(cls, value: object) -> object:
        if isinstance(value, str):
            return [int(v) for v in value.replace(" ", "").split(",") if v]
        if isinstance(value, int):
            return [value]
        return value

    @field_validator("express_deprioritized_sports", mode="before")
    @classmethod
    def _split_sports(cls, value: object) -> object:
        if isinstance(value, str):
            return [v.strip().lower() for v in value.split(",") if v.strip()]
        return value

    @field_validator("express_slot_min_totals", mode="before")
    @classmethod
    def _split_slot_totals(cls, value: object) -> object:
        if isinstance(value, str):
            return [float(v) for v in value.replace(" ", "").split(",") if v]
        if isinstance(value, (int, float)):
            return [float(value)]
        return value

    @field_validator("express_leg_counts", mode="before")
    @classmethod
    def _split_counts(cls, value: object) -> object:
        if isinstance(value, str):
            return [int(v) for v in value.replace(" ", "").split(",") if v]
        if isinstance(value, int):
            return [value]
        return value

    @field_validator("dev_auth_user_id", mode="before")
    @classmethod
    def _empty_is_none(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("telegram_api_id", mode="before")
    @classmethod
    def _empty_is_zero(cls, value: object) -> object:
        return 0 if isinstance(value, str) and not value.strip() else value

    def min_bookmakers_for(self, sport: str | None, competition_id: str | None = None, market: str | None = None) -> int:
        """Свой минимум контор: для турнира (ID каталога) важнее, чем для вида спорта; правило рынка
        (individual_total — его во Flashscore нет, котируют только Winline и Olimpbet) снижает минимум."""
        rules: dict[str, int] = {}
        for part in self.express_min_bookmakers_by_sport.split(","):
            if ":" in part:
                name, n = part.strip().split(":", 1)
                if n.strip().isdigit():
                    rules[name.strip()] = int(n)
        if competition_id and competition_id in rules:
            base = rules[competition_id]
        else:
            base = rules.get(sport or "", self.express_min_bookmakers)
        return min(base, rules[market]) if market and market in rules else base

    def bookmaker_allowed(self, name: str) -> bool:
        if name in self.odds_excluded_bookmakers:
            return False
        allowed = self.odds_allowed_bookmakers
        if "*" in allowed:
            return True
        return name in allowed or name.split(".")[0] in allowed

    @property
    def flashscore_extra_odds_geo_list(self) -> tuple[tuple[str, str], ...]:
        out = []
        for part in self.flashscore_extra_odds_geos.split(","):
            if ":" in part:
                geo, sub = part.strip().split(":", 1)
                out.append((geo.strip(), sub.strip()))
        return tuple(out)

    @property
    def ai_key(self) -> str:
        return self.openrouter_api_key if self.ai_provider == "openrouter" else self.openai_api_key

    @property
    def ai_model(self) -> str:
        return self.openrouter_model if self.ai_provider == "openrouter" else self.openai_model

    @property
    def ai_name(self) -> str:
        return "OpenRouter" if self.ai_provider == "openrouter" else "OpenAI"

    @field_validator("odds_bookmakers", "odds_allowed_bookmakers", "odds_excluded_bookmakers", "build_local_times",
                     mode="before")
    @classmethod
    def _split_list(cls, value: object) -> object:
        if isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()]
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()]
        return value

    @property
    def public_access_user_id(self) -> int | None:
        """Публичный доступ без Telegram (PUBLIC_ACCESS=true): вход от имени первого разрешённого аккаунта."""
        return self.allowed_telegram_ids[0] if self.public_access and self.allowed_telegram_ids else None

    @property
    def flashscore_network_allowed(self) -> bool:
        """Сетевой сбор Flashscore разрешён только при явном включении и указанном разрешении на использование данных."""
        return (self.flashscore_provider_enabled and self.flashscore_network_enabled
                and bool(self.flashscore_usage_permission.strip()))

    @property
    def flashscore_sport_list(self) -> tuple[str, ...]:
        return tuple(s.strip() for s in self.flashscore_sports.split(",") if s.strip())

    def flashscore_for(self, sport: str) -> bool:
        """Вид спорта собирается из Flashscore по сети (право есть, вид спорта включён, API-Sports для него выключен)."""
        return (self.flashscore_network_allowed and sport in self.flashscore_sport_list
                and not self.api_sports_enabled_for(sport))

    def api_sports_enabled_for(self, sport: str) -> bool:
        if sport == "football":
            return self.football_provider == "api-sports" or self.football_api_sports_enabled
        if sport in ("hockey", "basketball", "volleyball"):
            flag = {"hockey": self.hockey_api_sports_enabled, "basketball": self.basketball_api_sports_enabled,
                    "volleyball": self.volleyball_api_sports_enabled}[sport]
            return flag or sport not in self.flashscore_sport_list or not self.flashscore_network_allowed
        if sport == "tennis":
            return False  # у API-Sports тенниса нет
        return True

    def serpapi_enabled_for(self, sport: str) -> bool:
        if sport == "football":
            return self.football_serpapi_enabled
        return True

    @property
    def dev_auth_enabled(self) -> bool:
        return self.env == "dev" and self.dev_auth_user_id is not None

    def validate_for_runtime(self) -> None:
        """Отказ запуска с небезопасной конфигурацией вне dev."""
        if self.env != "dev":
            missing = [
                name
                for name, value in (
                    ("BOT_TOKEN", self.bot_token),
                    ("SESSION_SECRET", self.session_secret),
                )
                if not value
            ]
            if missing:
                raise RuntimeError(f"Не заданы переменные окружения: {', '.join(missing)}")
            if len(self.session_secret) < 32:
                raise RuntimeError("SESSION_SECRET должен быть не короче 32 символов")
            if not self.allowed_telegram_ids:
                raise RuntimeError("ALLOWED_TELEGRAM_IDS пуст: доступ никому не открыт")
            if not self.webapp_url.startswith("https://"):
                raise RuntimeError("WEBAPP_URL должен использовать HTTPS")


@lru_cache
def get_settings() -> Settings:
    return Settings()
