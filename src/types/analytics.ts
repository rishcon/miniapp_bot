export type SportId = 'football' | 'hockey' | 'volleyball' | 'basketball' | 'tennis';

export type GenderCategory = 'men' | 'women';

export type MatchScheduleStatus = 'upcoming' | 'live' | 'finished' | 'postponed' | 'cancelled';

export type PredictionStatus =
  | 'pending_analysis'
  | 'preliminary'
  | 'awaiting_recheck'
  | 'confirmed'
  | 'changed'
  | 'cancelled'
  | 'insufficient_data';

/**
 * Готовность анализа. Факт изменения хранится отдельно (isChanged),
 * чтобы «изменён» не скрывал «ожидает повторной проверки».
 * Значение 'changed' в PredictionStatus оставлено только для подписи.
 */
export type ReadinessStatus = Exclude<PredictionStatus, 'changed'>;

export type CompetitionKind =
  | 'league'
  | 'cup'
  | 'international_club'
  | 'national_team'
  | 'tour';

/** Элемент каталога соревнований. Фильтрация идёт по id, а не по названию. */
export interface Competition {
  id: string;
  sport: SportId;
  name: string;
  country: string;
  countryCode?: string;
  gender: GenderCategory;
  kind: CompetitionKind;
  enabled: boolean;
}

/** Котировка с указанием происхождения: без этого коэффициент не показывается как актуальный. */
export interface OddsQuote {
  bookmaker: string;
  source: string;
  fetchedAt: string; // ISO 8601 UTC
}

export type PredictionOutcomeType =
  | 'win'
  | 'handicap'
  | 'total'
  | 'individual_total'
  | 'btts';

export type HistoryStatus =
  | 'pending'
  | 'won'
  | 'lost'
  | 'cancelled'
  | 'refund';

export type HistorySubTab = 'expresses' | 'events';

export type AppTab = 'today' | 'matches' | 'history' | 'settings';

export type ThemeMode = 'light' | 'dark' | 'system';

export type DataMode = 'demo' | 'fastapi';

export type ApiSimulationMode = 'normal' | 'loading' | 'error' | 'offline';

export type ExternalSourceCategory = 'ru_sites' | 'foreign_sites' | 'youtube';

export interface StandingRow {
  position: number;
  participant: string;
  played: number;
  wins: number;
  draws?: number;
  losses: number;
  diff: string;
  points: number;
  isHighlighted?: boolean;
  /** Поля Google Sports (SerpApi) — есть, если таблица получена оттуда */
  goalsFor?: number | null;
  goalsAgainst?: number | null;
  overtimeLosses?: number | null;
  logoUrl?: string | null;
  form?: Array<'W' | 'D' | 'L' | '?'> | null;
  note?: string | null;
  group?: string | null;
}

export interface CompetitionLeaders {
  categories: Array<{
    category: string;
    players: Array<{ rank: number | null; name: string; team: string | null; value: number | null; highlighted?: boolean }>;
  }>;
  source: string;
}

export interface RecentMatchEntry {
  date: string;
  opponent: string;
  homeOrAway: 'home' | 'away' | 'neutral';
  score: string;
  outcome: 'W' | 'D' | 'L';
  tournament: string;
  /** 'google' — матч из Google Sports (SerpApi), которого нет у основного поставщика */
  source?: string;
}

export interface HeadToHeadEntry {
  date: string;
  tournament: string;
  homeTeam: string;
  awayTeam: string;
  score: string;
  winner: 'home' | 'away' | 'draw';
}

export interface PlayerAvailability {
  name: string;
  role: string;
  status: 'starting' | 'questionable' | 'out';
  reason?: string;
}

export interface LineupBlock {
  sideAName: string;
  sideBName: string;
  formationOrFormat?: string;
  confirmed: boolean;
  confirmedAt?: string;
  source?: string;
  sideAPlayers: PlayerAvailability[];
  sideBPlayers: PlayerAvailability[];
}

export interface UpcomingScheduleItem {
  date: string;
  team: string;
  opponent: string;
  tournament: string;
  daysRest: number;
  source?: string;
}

export interface WeatherInfo {
  applicable: boolean;
  noteIfNotApplicable?: string;
  temperatureC?: number;
  condition?: string;
  windSpeedMs?: number;
  humidityPct?: number;
  precipitationPct?: number;
  surfaceCondition?: string;
  source?: string;
}

export interface NewsItem {
  id: string;
  title: string;
  source: string;
  /** Ссылка на конкретную публикацию, а не на главную страницу сайта. */
  url?: string;
  publishedAt: string;
  summary: string;
  kind: 'news' | 'interview';
}

export interface FactorDetail {
  summary: string;
  explanation: string;
  source: string;
}

export interface OddsPoint {
  recordedAt: string;
  outcomeLabel: string;
  odds: number;
  source: string;
  bookmaker?: string;
}

export interface OddsHistoryInfo {
  available: boolean;
  openingOdds?: number;
  currentOdds?: number;
  movementSummary?: string;
  timeline: OddsPoint[];
  source?: string;
}

export interface OddsTableRow {
  side: string;
  line: number | null;
  label: string;
  /** букмекер → коэффициент */
  quotes: Record<string, number>;
  /** исход может войти в экспресс (рынок и период проверены) */
  selectable: boolean;
}

export interface OddsTableMarket {
  id: string;
  market: string;
  period: string;
  title: string;
  rows: OddsTableRow[];
}

export interface OddsTable {
  available: boolean;
  bookmakers: string[];
  markets: OddsTableMarket[];
  fetchedAt?: string;
  source?: string;
  note?: string;
}

export interface MatchOddsResponse {
  matchId: string;
  oddsHistory: OddsHistoryInfo | null;
  bettingVolume: BettingVolumeInfo | null;
  table: OddsTable;
}

export interface BettingVolumeInfo {
  available: boolean;
  totalVolumeText?: string;
  distributionNote?: string;
  source?: string;
  unavailableReason?: string;
}

export interface TournamentPrestigeInfo {
  tier: string;
  prizePool?: string;
  significanceNote: string;
  source: string;
}

export interface TennisDoublesParticipation {
  available: boolean;
  playerADoubles: string;
  playerBDoubles: string;
  extraLoadNote: string;
  source: string;
}

export interface OpinionOutcomeBucket {
  outcomeLabel: string;
  count: number;
}

export interface ExternalOpinion {
  id: string;
  category: ExternalSourceCategory;
  author: string;
  outlet: string;
  publishedAt: string;
  stance: string;
  alignment: 'aligned' | 'opposing' | 'neutral';
  url?: string;
}

export interface ExternalOpinionsBlock {
  available: boolean;
  publicationsStudied: number;
  outcomeDistribution: OpinionOutcomeBucket[];
  alignedCount: number;
  opposingCount: number;
  neutralCount: number;
  preliminaryVsFinalComparison?: string;
  sources: ExternalOpinion[];
}

export interface SourceReference {
  id: string;
  name: string;
  category: string;
  url: string;
  updatedAt: string;
  reliability: 'high' | 'medium' | 'limited';
}

export interface ReportFactor {
  title: string;
  explanation: string;
  source: string;
}

export interface ChangeHistoryEntry {
  id: string;
  changedAt: string;
  title: string;
  reason: string;
  previousValue?: string;
  newValue?: string;
}

export interface VerificationStage {
  id: string;
  title: string;
  scheduledAt?: string;
  completedAt?: string;
  status: 'completed' | 'scheduled' | 'pending';
  note: string;
}

export interface PredictionSnapshot {
  outcomeText: string;
  outcomeType: PredictionOutcomeType;
  gamePeriod: string;
  odds: number | null;
  status: ReadinessStatus;
  isChanged?: boolean;
  generatedAt: string;
  reasoning: string;
  limitations: string;
}

export interface AnalyticalReport {
  type: 'preliminary' | 'recheck';
  windowLabel: string;
  generatedAt: string;
  predictedOutcome: string;
  outcomeType: PredictionOutcomeType;
  gamePeriod: string;
  odds: number | null;
  calculatedProbabilityPct?: number | null;
  verdict: string;
  summary: string;
  factors: ReportFactor[];
  risks: string[];
  changesSincePreliminary?: string[];
  previousVersionNote?: string;
}

export interface DataLimitations {
  completenessPct: number;
  missingBlocks: string[];
  notes: string;
}

/** Довод «почему этот исход»: факт с числами и отметкой за / против / нейтрально. */
export interface RationalePoint {
  kind: string;
  text: string;
  stance: 'for' | 'against' | 'neutral';
  url?: string;
}

export interface MatchPredictionSummary {
  outcomeText: string;
  outcomeType: PredictionOutcomeType;
  gamePeriod: string;
  odds: number | null;
  calculatedProbabilityPct?: number | null;
  status: ReadinessStatus;
  isChanged?: boolean;
  generatedAt: string;
  recheckScheduledAt?: string;
  /** Контора, у которой взят коэффициент прогноза (лучший среди 1xBet, Winline, Olimpbet). */
  bookmaker?: string | null;
  reasoning: string;
  limitations: string;
  previousVersion?: PredictionSnapshot;
  changeReason?: string;
  changeHistory: ChangeHistoryEntry[];
  /** Проверка новостей, составов, отдыха и погоды перед сборкой экспресса. */
  precheck?: PickPrecheck | null;
  /** Почему выбран этот исход. */
  rationale?: RationalePoint[];
  /** Описание прогноза ИИ (то же, что на экране экспресса) — пока исход не сменился. */
  story?: { text: string; risks?: string[]; outcomeText?: string; generatedAt?: string } | null;
}

/** Собственная модель model-v1 (режим наблюдения: на выбор исхода не влияет). */
export interface ModelWinSummary {
  method: string;
  period: string;
  games?: number[];
  win: { home?: number; draw?: number; away?: number };
  updatedAt?: string;
}

export interface ModelLegCheck {
  method: string;
  modelPct: number;
  marketPct: number;
  agrees: boolean;
  mode?: string;
}

export interface MatchItem {
  id: string;
  modelV1?: ModelWinSummary;
  sport: SportId;
  country: string;
  countryCode?: string;
  competitionId: string;
  tournament: string;
  leagueLogoUrl?: string;
  round: string;
  gender: GenderCategory;
  date: string; // YYYY-MM-DD in reference calendar
  startTimeIso: string;
  lastUpdatedIso: string;
  participantA: string;
  participantB: string;
  participantALogoUrl?: string;
  participantBLogoUrl?: string;
  participantACountry?: string;
  participantBCountry?: string;
  participantACountryCode?: string;
  participantBCountryCode?: string;
  participantAPhotoUrl?: string;
  participantBPhotoUrl?: string;
  venue: string;
  city: string;
  status: MatchScheduleStatus;
  score?: string;
  /** Идущий матч: время («68′», «2-й период») — с живым счётом. */
  liveClock?: string | null;
  predictionStatus: ReadinessStatus;
  prediction: MatchPredictionSummary;
  analyticsAvailable: boolean;
  standings: StandingRow[];
  /** Прогнозы экспертов с сайтов прогнозов (на выбор исхода не влияют). */
  experts?: ExpertsSummary | null;
  /** Места команд матча, когда полной таблицы нет. */
  standingsPositions?: Array<{ participant: string; position: number; side: 'home' | 'away' }>;
  standingsSource?: string;
  recentA: RecentMatchEntry[];
  recentB: RecentMatchEntry[];
  recentSource?: string;
  headToHead: HeadToHeadEntry[];
  headToHeadSource?: string;
  lineups: LineupBlock;
  motivation?: FactorDetail;
  fatigueAndTravel?: FactorDetail;
  coachingChange?: FactorDetail;
  upcomingSchedule: UpcomingScheduleItem[];
  upcomingSource?: string;
  weather: WeatherInfo;
  oddsHistory: OddsHistoryInfo;
  bettingVolume: BettingVolumeInfo;
  tournamentPrestige?: TournamentPrestigeInfo;
  significantDates?: FactorDetail;
  teamAtmosphere?: FactorDetail;
  climateAdaptation?: FactorDetail;
  rivalryContext?: FactorDetail;
  tennisPlayerTraits?: FactorDetail;
  tennisDoublesParticipation?: TennisDoublesParticipation;
  news: NewsItem[];
  externalOpinions: ExternalOpinionsBlock;
  sources: SourceReference[];
  reports: {
    preliminary?: AnalyticalReport;
    recheck?: AnalyticalReport;
  };
  limitations: DataLimitations;
  /** Лидеры турнира (голы, передачи, карточки и т. п.) из Google Sports. */
  competitionLeaders?: CompetitionLeaders | null;
  /** Есть подробности футбольного матча в архиве (Flashscore) — загружаются отдельно. */
  footballDetails?: { available: boolean; source: string; fetchedAt: string; externalId: string } | null;
  /** Травмы и отсутствующие по данным поставщика (отдельно от состава). */
  injuries?: {
    sideA: PlayerAvailability[];
    sideB: PlayerAvailability[];
    source: string;
    fetchedAt: string;
  };
}

/** Факт, найденный ИИ в интернете перед сборкой (принят только со ссылкой на открытую страницу). */
export interface PrecheckFinding {
  team: 'home' | 'away' | 'both';
  kind: 'injury' | 'suspension' | 'lineup' | 'rotation' | 'coach' | 'conflict' | 'travel' | 'other';
  player?: string | null;
  /** out — не сыграет, doubtful — под вопросом, available — вернулся. */
  status?: 'out' | 'doubtful' | 'available' | 'n/a' | null;
  statement: string;
  impact: 'against' | 'for' | 'neutral';
  impactReason?: string | null;
  severity: 'high' | 'medium' | 'low';
  certainty: 'confirmed' | 'reported' | 'speculation';
  url: string;
  sourceName: string;
  published?: string | null;
  /** Когда об этом стало известно впервые. */
  firstReported?: string | null;
  /** Известно давно — рынок, скорее всего, уже учёл; на решение не влияет. */
  stale?: boolean;
}

/** Правило по нашим данным (погода, отдых). */
export interface PrecheckFlag {
  code: string;
  impact: 'against' | 'for' | 'neutral';
  severity: 'high' | 'medium' | 'low';
  text: string;
  source: string;
}

/** Проверка события перед сборкой: может только снять событие, исход не выбирает. */
export interface PickPrecheck {
  verdict: 'keep' | 'veto';
  aiUsed: boolean;
  checkedAt: string;
  summary?: string | null;
  reasons: string[];
  notes: string[];
  findings: PrecheckFinding[];
  flags: PrecheckFlag[];
  droppedCount: number;
  sourcesOpened: number;
}

export interface RejectedCandidate {
  matchId: string;
  participantA: string;
  participantB: string;
  outcomeText: string;
  odds: number;
  reasons: string[];
  precheck: PickPrecheck;
}

export interface ExpressLeg {
  id: string;
  matchId: string;
  sport: SportId;
  country: string;
  countryCode?: string;
  competitionId: string;
  tournament: string;
  leagueLogoUrl?: string;
  participantA: string;
  participantB: string;
  participantALogoUrl?: string;
  participantBLogoUrl?: string;
  participantACountry?: string;
  participantBCountry?: string;
  participantAPhotoUrl?: string;
  participantBPhotoUrl?: string;
  startTimeIso: string;
  outcomeText: string;
  outcomeType: PredictionOutcomeType;
  gamePeriod: string;
  odds: number;
  oddsQuote?: OddsQuote;
  /** Почему выбран этот исход: доводы с числами. */
  rationale?: RationalePoint[];
  /** Коэффициент того же исхода у предпочтительных контор (1xBet, Winline, Olimpbet), по убыванию. */
  oddsCompare?: Array<{ bookmaker: string; odds: number; fetchedAt?: string }>;
  modelCheck?: ModelLegCheck;
  calculatedProbabilityPct?: number | null;
  status: ReadinessStatus;
  isChanged?: boolean;
  /** Проверка новостей, составов, отдыха и погоды перед сборкой. */
  precheck?: PickPrecheck;
  /** Мнения экспертов о нашем исходе (с учётом линий) — учитываются при отборе. */
  experts?: { stance: 'for' | 'against' | 'neutral'; support: number; against: number; total: number; ai?: string | null; aiStance?: string | null };
  /** Честная цена по Pinnacle/бирже: вероятность, честный кэф и насколько наш кэф выгоднее (+) или хуже (−). */
  sharp?: { book: string; probabilityPct: number; fairOdds: number; edgePct: number; fetchedAt?: string | null; stale?: boolean };
  /** Сводка мнений по матчу (как в карточке матча). */
  expertsCard?: ExpertsSummary | null;
  /** Оценка рынка при выборе исхода (вероятность без маржи, медиана контор). */
  market?: { bookmakers?: number; probabilityPct: number | null; at?: string };
  /** Оценка рынка после смены кэфов (если есть свежие котировки). */
  marketNow?: { bookmakers?: number; probabilityPct: number | null; at?: string };
  /** Предматчевый анализ за 30 минут до первого матча экспресса: плюсы и минусы ставки. */
  prematch?: PrematchReview;
  /** Итог события (сервер): ждёт окончания, идёт или рассчитан. */
  result?: { status: LegResultStatus; actualScore?: string | null; /** Время идущего матча: «68′», «2-й период». */ clock?: string | null };
}

/** Итог события/экспресса для показа: pending и live — жёлтые, won — зелёный, lost — красный. */
export type LegResultStatus = 'pending' | 'live' | 'won' | 'lost' | 'refund' | 'cancelled';

export interface AiExplanation {
  summary: string;
  legs: Array<{ matchId: string; explanation: string; risks: string[] }>;
  model: string;
  provider: string;
  generatedAt: string;
  note: string;
}

/** Параметры «Собрать свой экспресс». */
export type CustomRisk = 'safe' | 'balance' | 'bold';
export type CustomMarket = 'win' | 'total' | 'handicap' | 'individual_total' | 'btts';
export interface CustomExpressParams {
  date: string;
  sports: SportId[];
  legs: 2 | 3 | 4;
  minTotal: number;
  markets: CustomMarket[];
  risk: CustomRisk;
  exclude?: string[];
}

/**
 * Общий кэф экспресса у одной конторы — произведение только её коэффициентов на те же исходы, рынки, периоды
 * и линии. available=false — у конторы нет хотя бы одного события (missing — их matchId).
 */
export interface BookmakerTotal {
  bookmaker: string;
  available: boolean;
  total: number | null;
  /** Кэфы событий у этой конторы — для точного сравнения (общий кэф округлён до 0.01). */
  legOdds?: number[];
  missing?: string[];
  /** Самое раннее обновление котировок среди событий. */
  fetchedAt: string | null;
  stale?: boolean;
}

export interface ExpressPrediction {
  id: string;
  /** Свой экспресс пользователя («Мой экспресс №N»): параметры сборки. */
  custom?: { params: CustomExpressParams; note?: string } | null;
  title: string; // Экспресс №1 / Экспресс №2
  date: string; // YYYY-MM-DD
  /** Общий кэф у конторы экспресса (bookmaker) — все события по её коэффициентам. */
  totalOdds: number;
  bookmaker?: string | null;
  /** Общий кэф той же комбинации у каждой из контор. */
  bookmakerTotals?: BookmakerTotal[];
  bestBookmaker?: string | null;
  calculatedProbabilityPct?: number | null;
  status: ReadinessStatus;
  isChanged: boolean;
  /** Демонстрационная запись (сервер помечает демо-набор). */
  isDemo?: boolean;
  /** Объяснение языковой модели по фактам отчёта; есть, только если прошло проверку. */
  aiExplanation?: AiExplanation;
  lastUpdatedIso: string;
  recheckScheduledIso: string;
  summaryNote: string;
  analyticalConclusion: string;
  verificationStages: VerificationStage[];
  sources: SourceReference[];
  limitations: string[];
  changeHistory: ChangeHistoryEntry[];
  legs: ExpressLeg[];
  /** События, снятые проверкой перед сборкой, с причинами и ссылками. */
  rejectedCandidates?: RejectedCandidate[];
  /** Итог экспресса (сервер). */
  result?: { status: LegResultStatus };
}

export interface ExpressHistoryLeg {
  matchId?: string;
  sport: SportId;
  countryCode?: string;
  country?: string;
  competitionId: string;
  tournament: string;
  leagueLogoUrl?: string;
  participantA: string;
  participantB: string;
  participantALogoUrl?: string;
  participantBLogoUrl?: string;
  outcomeText: string;
  previousOutcomeText?: string;
  previousOdds?: number;
  changeReason?: string;
  odds: number;
  actualScore: string;
  status: HistoryStatus;
  /** Начало матча — чтобы показать «идёт» до расчёта. */
  startTimeIso?: string | null;
}

export interface ExpressHistoryItem {
  id: string;
  /** Собран пользователем («Мой экспресс»). */
  custom?: boolean;
  title: string;
  date: string; // YYYY-MM-DD
  totalOdds: number;
  bookmaker?: string | null;
  bookmakerTotals?: BookmakerTotal[] | null;
  status: HistoryStatus;
  note?: string;
  legs: ExpressHistoryLeg[];
}

export interface EventHistoryItem {
  id: string;
  matchId?: string;
  sport: SportId;
  countryCode?: string;
  competitionId: string;
  tournament: string;
  leagueLogoUrl?: string;
  date: string; // YYYY-MM-DD
  participantA: string;
  participantB: string;
  participantALogoUrl?: string;
  participantBLogoUrl?: string;
  outcomeText: string;
  previousOutcomeText?: string;
  previousOdds?: number;
  changeReason?: string;
  outcomeType: PredictionOutcomeType;
  gamePeriod: string;
  odds: number;
  actualScore: string;
  status: HistoryStatus;
}

export interface DataSourceHealth {
  id: string;
  name: string;
  scope: string;
  status: 'online' | 'degraded' | 'offline';
  lastSync: string;
}

export interface UserSettings {
  selectedSports: SportId[];
  /** Идентификаторы соревнований из каталога (Competition.id). */
  selectedCompetitionIds: string[];
  notifications: {
    preliminaryReady: boolean;
    recheckReady: boolean;
    lineupsConfirmed: boolean;
    matchStarted: boolean;
    matchFinished: boolean;
    expressFinished: boolean;
  };
  timezone: string;
  theme: ThemeMode;
  useTelegramTheme: boolean;
  dataMode: DataMode;
  apiBaseUrl: string;
}

export interface MatchFilters {
  sport: SportId | 'all';
  competitionId: string | 'all';
  date: string | 'all';
  /** Пол соревнования (раздел 8 ТЗ); не задан — все. */
  gender?: GenderCategory | 'all';
}

/** «Учёт» (GET /api/v1/history/track-record). */
export interface TrackSummary {
  decided: number;
  won: number;
  /** Сколько должно было пройти по вероятностям рынка на момент выбора. */
  expected: number;
  /** Итог при ставке 1 на каждый (у событий не считается). */
  profit: number;
  verdict: 'few' | 'normal' | 'better' | 'worse';
  pending: number;
}

export interface TrackReplacedLeg {
  participantA: string;
  participantB: string;
  outcomeText: string;
  odds: number;
  status: HistoryStatus;
}

export interface TrackPeriod {
  id: 'current' | 'before' | 'all';
  expresses: TrackSummary;
  events: TrackSummary;
  replacements: {
    bot: TrackSummary;
    final: TrackSummary;
    items: Array<{
      date: string;
      title: string;
      removed: TrackReplacedLeg[];
      added: TrackReplacedLeg[];
      botStatus: HistoryStatus;
      botOdds: number;
      finalStatus: HistoryStatus;
      finalOdds: number;
    }>;
  };
  /** Только администраторам, остальным — null. */
  variants: Array<{ id: string; label: string; different: number; skipped: number; variant: TrackSummary; bot: TrackSummary }> | null;
}

export interface TrackRecordData {
  rulesSince: string;
  periods: TrackPeriod[];
}

export type HistoryStatusFilter = 'all' | HistoryStatus;

export interface HistoryFilters {
  sport: SportId | 'all';
  dateFrom: string;
  dateTo: string;
  status: HistoryStatusFilter;
}

/** Подробности футбольного матча из архива (GET /api/v1/matches/{id}/football). */
export interface FootballStatRow {
  key: string;
  label: string;
  group: string | null;
  unit: 'count' | 'percent' | 'xg' | string;
  home: number | null;
  away: number | null;
  homeText: string | null;
  awayText: string | null;
}

export interface FootballLineupPlayer {
  id: string;
  name: string | null;
  list_name: string | null;
  number: number | null;
  group: 'starter' | 'substitute' | 'coach' | string;
  is_captain: boolean;
  is_goalkeeper: boolean;
  formation_line: number | null;
  formation_order: number | null;
  rating: number | null;
  average_rating?: number | null;
  age?: number | null;
  height?: number | null;
  /** Рыночная стоимость, евро. */
  market_value?: number | null;
  sub_in_minute: string | null;
  sub_out_minute: string | null;
}

export interface FootballTeamMetrics {
  asOf: string;
  matchesAvailable: number;
  form: Record<'last3' | 'last5' | 'last10', { matches: number; results: string; points: number; goalsFor: number; goalsAgainst: number; avgGoalsFor: number; avgGoalsAgainst: number } | null>;
  xg: { avg: number; matches: number } | null;
  xga: { avg: number; matches: number } | null;
  restDays: number | null;
  matchesPlayed: { last7d: number; last14d: number; last30d: number };
}

/** Результат кнопки «Обновить» в карточке матча (POST /matches/{id}/refresh). */
export interface MatchRefreshInfo {
  refreshed: boolean;
  /** Понятное пользователю пояснение: что сделано или почему нет. */
  reason: string;
  source?: string;
  parts?: string[];
  requests?: number;
  updatedAt?: string;
  retryAfterSec?: number;
}

export interface MatchRefreshResponse {
  match: MatchItem;
  refresh: MatchRefreshInfo;
}

export interface FootballDetails {
  available: boolean;
  reason?: string;
  matchId: string;
  source?: string;
  fetchedAt?: string;
  status?: string;
  score?: { home: number | null; away: number | null; htHome: number | null; htAway: number | null; penHome: number | null; penAway: number | null };
  info?: { venue: string | null; city: string | null; referee: string | null; attendance: number | null; round: string | null; tournament: string | null };
  teams?: { home: string; away: string };
  teamStats?: { periods: Array<{ id: string; label: string }>; rows: Record<string, FootballStatRow[]> };
  lineups?: Partial<Record<'home' | 'away', {
    formation: string | null;
    status: string;
    knownBeforeKickoff: boolean | null;
    fetchedAt: string;
    players: FootballLineupPlayer[];
    missing: Array<{ name: string; group: string; reason?: string | null }>;
  }>>;
  playerStats?: {
    columns: Array<{ key: string; label: string; unit: string }>;
    players: Array<{ id: number; name: string; side: 'home' | 'away' | null; position: string | null; played: boolean; values: Record<string, number | null> }>;
  };
  incidents?: Array<{ minute: string | null; side: 'home' | 'away' | null; kind: string; period: string | null; players: Array<{ role: string; name: string | null }>; score: string | null; reason: string | null }>;
  odds?: Array<{ bookmaker: string | null; market: string; scope: string; selection: string; line: number | null; opening: number | null; latest: number | null; result: string | null; fetchedAt: string }>;
  metrics?: { home: FootballTeamMetrics | null; away: FootballTeamMetrics | null };
  /** Официальное место в таблице (Flashscore). */
  positions?: Partial<Record<'home' | 'away', number | null>>;
  topScorers?: Partial<Record<'home' | 'away', {
    season: Record<string, { label: string | null; value: number | null; text: string | null }>;
    recent: Record<string, { label: string | null; value: number | null; text: string | null }>;
    topScorers: Array<{ playerId: string; name: string | null; goals: number | null }>;
    recentMatches: number;
  }>>;
  limitations?: string[];
}

/** Мнения экспертов по матчу: сколько за какую сторону и сами прогнозы. */
export interface ExpertTipItem {
  author: string;
  role?: string;
  stats?: string;
  pick: string;
  odds?: number | null;
  direction?: 'home' | 'away' | 'draw' | 'over' | 'under' | null;
  text?: string;
  url?: string;
  result?: 'pending' | 'won' | 'lost' | 'refund' | 'void';
  publishedAt?: string | null;
}

export interface ExpertsSummary {
  count: number;
  sites: number;
  groups: Array<{ key: string; label: string; count: number }>;
  tips: ExpertTipItem[];
  /** Вывод ИИ по всем мнениям: вариант с наибольшей поддержкой и почему. На выбор исхода не влияет. */
  ai?: {
    pick: string;
    direction?: 'home' | 'away' | 'draw' | 'over' | 'under' | null;
    summary?: string;
    confidence?: 'low' | 'medium' | 'high';
    for?: string[];
    against?: string[];
    votes?: number;
    result?: 'pending' | 'won' | 'lost' | 'refund' | 'void';
    updatedAt?: string;
  } | null;
  updatedAt?: string;
}

export interface PrematchItem {
  text: string;
  url?: string;
}

export interface PrematchReview {
  checkedAt: string;
  /** Свежий поиск новостей выполнен (иначе показаны утренние новости). */
  newsChecked: boolean;
  pros: PrematchItem[];
  cons: PrematchItem[];
  info: string[];
  /** Серьёзные сомнения (новости или эксперты против) — предлагаем замену. */
  doubt?: boolean;
}

/** Вариант замены события экспресса («⋯» → список). */
export interface LegAlternative {
  key: string;
  matchId: string;
  sport: SportId;
  country?: string | null;
  tournament?: string | null;
  participantA: string;
  participantB: string;
  startTimeIso: string;
  outcomeText: string;
  odds: number;
  bookmaker: string;
  probabilityPct: number;
  /** Общий кэф экспресса с этим вариантом у конторы bookmaker. */
  total: number;
}

export interface LegAlternatives {
  minTotal: number;
  options: LegAlternative[];
}
