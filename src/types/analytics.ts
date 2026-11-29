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
  | 'individual_total';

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
  reasoning: string;
  limitations: string;
  previousVersion?: PredictionSnapshot;
  changeReason?: string;
  changeHistory: ChangeHistoryEntry[];
}

export interface MatchItem {
  id: string;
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
  predictionStatus: ReadinessStatus;
  prediction: MatchPredictionSummary;
  analyticsAvailable: boolean;
  standings: StandingRow[];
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
  /** Травмы и отсутствующие по данным поставщика (отдельно от состава). */
  injuries?: {
    sideA: PlayerAvailability[];
    sideB: PlayerAvailability[];
    source: string;
    fetchedAt: string;
  };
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
  calculatedProbabilityPct?: number | null;
  status: ReadinessStatus;
  isChanged?: boolean;
}

export interface AiExplanation {
  summary: string;
  legs: Array<{ matchId: string; explanation: string; risks: string[] }>;
  model: string;
  provider: string;
  generatedAt: string;
  note: string;
}

export interface ExpressPrediction {
  id: string;
  title: string; // Экспресс №1 / Экспресс №2
  date: string; // YYYY-MM-DD
  totalOdds: number;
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
}

export interface ExpressHistoryLeg {
  matchId?: string;
  sport: SportId;
  countryCode?: string;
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
}

export interface ExpressHistoryItem {
  id: string;
  title: string;
  date: string; // YYYY-MM-DD
  totalOdds: number;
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
}

export type HistoryStatusFilter = 'all' | HistoryStatus;

export interface HistoryFilters {
  sport: SportId | 'all';
  dateFrom: string;
  dateTo: string;
  status: HistoryStatusFilter;
}
