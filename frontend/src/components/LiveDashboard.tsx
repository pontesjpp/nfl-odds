'use client';

import { useState, useEffect, useCallback, useRef } from 'react';

interface LiveGameSummary {
  game_id: string;
  away_team: string;
  home_team: string;
  away_score: number | null;
  home_score: number | null;
  status: 'in_progress' | 'finished' | 'scheduled';
  status_detail: string;
  period: number | null;
  clock: string | null;
  bets_count: number;
}

interface LiveTrackedBet {
  id: number;
  game_id: string;
  player_name: string;
  player_display_name: string;
  headshot_url: string | null;
  team: string;
  opponent: string | null;
  market: string;
  side: 'over' | 'under';
  line: number;
  odds: number;
  units: number;
  ev_percent: number;
  model_probability: number;
  portfolio_type: string;
  db_result: string;
  game_status: 'in_progress' | 'finished' | 'scheduled';
  home_team: string | null;
  away_team: string | null;
  home_score: number | null;
  away_score: number | null;
  period: number | null;
  clock: string | null;
  status_detail: string;
  elapsed_minutes: number;
  current_value: number | null;
  stat_detail: string;
  progress_pct: number;
  remaining_yards: number;
  projected_final: number | null;
  live_status: 'cashed' | 'won' | 'on_track' | 'at_risk' | 'busted' | 'lost' | 'push' | 'upcoming';
  live_pnl_units: number;
  win_profit_units: number;
}

interface LiveTrackerPayload {
  synced_at: string;
  season: number;
  week: number;
  portfolio_type: string;
  available_weeks: number[];
  summary: {
    total_bets: number;
    live_games_count: number;
    finished_games_count: number;
    scheduled_games_count: number;
    cashed_or_won: number;
    on_track: number;
    at_risk: number;
    busted_or_lost: number;
    pushes: number;
    upcoming: number;
    decided_count: number;
    live_win_rate_percent: number;
    locked_pnl_units: number;
    projected_pnl_units: number;
    total_staked_units: number;
  };
  games: LiveGameSummary[];
  bets: LiveTrackedBet[];
}

interface LiveDashboardProps {
  initialWeek?: number;
  isAdmin?: boolean;
  onSettleRequested?: (portfolioType: string) => Promise<void>;
  onLiveCountChange?: (liveGamesCount: number) => void;
}

type PortfolioOption = 'safe' | 'safe_flat' | 'high_risk' | 'all_props';
type StatusFilter = 'all' | 'live' | 'green' | 'risk' | 'red' | 'upcoming';

const PORTFOLIO_OPTIONS: { id: PortfolioOption; label: string }[] = [
  { id: 'safe', label: 'Safe (Dynamic)' },
  { id: 'safe_flat', label: 'Safe Flat' },
  { id: 'high_risk', label: 'High Risk' },
  { id: 'all_props', label: 'All Props' },
];

function formatMarketLabel(market: string): string {
  if (market === 'rushing_yards') return 'Rushing Yds';
  if (market === 'receiving_yards') return 'Receiving Yds';
  if (market === 'passing_yards') return 'Passing Yds';
  return market;
}

function formatClockLabel(game: {
  status?: string;
  game_status?: string;
  period: number | null;
  clock: string | null;
  status_detail: string;
}): string {
  const st = game.status ?? game.game_status;
  if (st === 'finished') return 'FINAL';
  if (st === 'scheduled') return 'AGENDADO';
  const detail = (game.status_detail || '').toLowerCase();
  if (detail.includes('halftime')) return 'INTERVALO';
  if (detail.includes('end of')) return `FIM Q${game.period ?? ''}`;
  if (game.period && game.clock) return `Q${game.period} ${game.clock}`;
  return 'AO VIVO';
}

function getStatusMeta(status: LiveTrackedBet['live_status']): {
  label: string;
  icon: string;
  badgeClass: string;
  barColor: string;
} {
  switch (status) {
    case 'cashed':
      return {
        label: 'CASHED',
        icon: '✓',
        badgeClass: 'bg-[#10B981]/20 text-[#34D399] border-[#10B981]/50',
        barColor: '#10B981',
      };
    case 'won':
      return {
        label: 'GREEN',
        icon: '✓',
        badgeClass: 'bg-[#10B981]/20 text-[#34D399] border-[#10B981]/50',
        barColor: '#10B981',
      };
    case 'on_track':
      return {
        label: 'NO CAMINHO',
        icon: '●',
        badgeClass: 'bg-[#10B981]/10 text-[#10B981] border-[#10B981]/35',
        barColor: '#10B981',
      };
    case 'at_risk':
      return {
        label: 'EM RISCO',
        icon: '▲',
        badgeClass: 'bg-amber-500/15 text-amber-300 border-amber-500/45',
        barColor: '#F59E0B',
      };
    case 'busted':
      return {
        label: 'BUSTED',
        icon: '✕',
        badgeClass: 'bg-red-500/20 text-red-300 border-red-500/50',
        barColor: '#EF4444',
      };
    case 'lost':
      return {
        label: 'RED',
        icon: '✕',
        badgeClass: 'bg-red-500/20 text-red-300 border-red-500/50',
        barColor: '#EF4444',
      };
    case 'push':
      return {
        label: 'PUSH',
        icon: '＝',
        badgeClass: 'bg-zinc-700/40 text-zinc-300 border-zinc-600',
        barColor: '#71717A',
      };
    default:
      return {
        label: 'AGENDADO',
        icon: '◷',
        badgeClass: 'bg-[#181612] text-zinc-400 border-[#2B261D]',
        barColor: '#52525B',
      };
  }
}

export function LiveDashboard({
  initialWeek,
  isAdmin = false,
  onSettleRequested,
  onLiveCountChange,
}: LiveDashboardProps) {
  const [portfolioType, setPortfolioType] = useState<PortfolioOption>('safe');
  const [selectedWeek, setSelectedWeek] = useState<number | null>(null);
  const [selectedGameId, setSelectedGameId] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [autoSync, setAutoSync] = useState<boolean>(false);

  const [data, setData] = useState<LiveTrackerPayload | null>(null);
  const [isSyncing, setIsSyncing] = useState<boolean>(false);
  const [isSettling, setIsSettling] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusAnnouncement, setStatusAnnouncement] = useState<string>('');
  const [lastSyncTime, setLastSyncTime] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);

  const syncLiveData = useCallback(
    async (force: boolean = false, overridePortfolio?: PortfolioOption, overrideWeek?: number | null) => {
      if (abortRef.current) {
        abortRef.current.abort();
      }
      const controller = new AbortController();
      abortRef.current = controller;

      const pType = overridePortfolio ?? portfolioType;
      const wParam = overrideWeek !== undefined ? overrideWeek : selectedWeek;

      setIsSyncing(true);
      setErrorMsg(null);

      try {
        const params = new URLSearchParams({
          portfolio_type: pType,
          force: force ? 'true' : 'false',
          _t: String(Date.now()),
        });
        if (wParam !== null) {
          params.set('week', String(wParam));
        }

        const res = await fetch(`/api/live-tracker?${params.toString()}`, {
          cache: 'no-store',
          signal: controller.signal,
        });

        if (!res.ok) {
          throw new Error(`Falha ao sincronizar (HTTP ${res.status})`);
        }

        const payload: LiveTrackerPayload = await res.json();
        setData(payload);
        if (selectedWeek === null && payload.week) {
          setSelectedWeek(payload.week);
        }
        const nowStr = new Date().toLocaleTimeString('pt-BR', {
          hour: '2-digit',
          minute: '2-digit',
          second: '2-digit',
        });
        setLastSyncTime(nowStr);
        setStatusAnnouncement(
          `Sincronizado às ${nowStr}: ${payload.summary.live_games_count} jogos ao vivo, ${payload.summary.total_bets} apostas monitoradas.`
        );
        if (onLiveCountChange) {
          onLiveCountChange(payload.summary.live_games_count);
        }
      } catch (err: unknown) {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        const msg = err instanceof Error ? err.message : 'Erro de rede ao sincronizar placares ao vivo.';
        setErrorMsg(msg);
        setStatusAnnouncement(`Erro na sincronização: ${msg}`);
      } finally {
        setIsSyncing(false);
      }
    },
    [portfolioType, selectedWeek, onLiveCountChange]
  );

  // Initial load & when portfolio/week changes
  useEffect(() => {
    syncLiveData(false);
    return () => {
      abortRef.current?.abort();
    };
  }, [portfolioType, selectedWeek]); // eslint-disable-line react-hooks/exhaustive-deps

  // Optional 30s auto-sync interval
  useEffect(() => {
    if (!autoSync) return;
    const id = window.setInterval(() => {
      syncLiveData(true);
    }, 30000);
    return () => window.clearInterval(id);
  }, [autoSync, syncLiveData]);

  const handleSettleClick = async () => {
    if (!onSettleRequested) return;
    setIsSettling(true);
    try {
      await onSettleRequested(portfolioType);
      await syncLiveData(true);
    } finally {
      setIsSettling(false);
    }
  };

  const filteredBets = (data?.bets ?? []).filter((bet) => {
    if (selectedGameId !== 'all' && bet.game_id !== selectedGameId) return false;
    if (statusFilter === 'live' && bet.game_status !== 'in_progress') return false;
    if (statusFilter === 'green' && !['cashed', 'won', 'on_track'].includes(bet.live_status)) return false;
    if (statusFilter === 'risk' && bet.live_status !== 'at_risk') return false;
    if (statusFilter === 'red' && !['busted', 'lost'].includes(bet.live_status)) return false;
    if (statusFilter === 'upcoming' && bet.live_status !== 'upcoming') return false;
    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase().trim();
      const hay = `${bet.player_name} ${bet.player_display_name} ${bet.team} ${bet.opponent ?? ''} ${bet.market}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const summary = data?.summary;
  const gamesWithBetsFirst = (data?.games ?? []).filter(
    (g) => g.bets_count > 0 || g.status === 'in_progress'
  );

  return (
    <section className="space-y-6" aria-label="Dashboard de Análise em Tempo Real">
      {/* Control Bar */}
      <div className="rounded-2xl border border-[#2B261D] bg-[#0C0C0E] p-4 sm:p-5 flex flex-col gap-4">
        <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
          {/* Left: Portfolio pills + Week selector */}
          <div className="flex flex-wrap items-center gap-2">
            {PORTFOLIO_OPTIONS.map((opt) => {
              const active = portfolioType === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => {
                    setSelectedGameId('all');
                    setPortfolioType(opt.id);
                  }}
                  className={`px-3.5 py-2 rounded-xl font-mono text-[11px] uppercase tracking-wider transition-all border ${
                    active
                      ? 'bg-[#D4AF37]/15 text-[#D4AF37] border-[#D4AF37]/60 font-bold'
                      : 'bg-[#000000] text-zinc-400 border-[#2B261D] hover:text-white hover:border-[#C5A880]/50'
                  }`}
                >
                  {opt.label}
                </button>
              );
            })}

            {data && data.available_weeks.length > 0 && (
              <label className="inline-flex items-center gap-2 ml-1">
                <span className="sr-only">Selecionar semana</span>
                <select
                  id="live-week-select"
                  name="liveWeek"
                  value={selectedWeek ?? data.week}
                  onChange={(e) => {
                    setSelectedGameId('all');
                    setSelectedWeek(Number(e.target.value));
                  }}
                  className="bg-[#000000] border border-[#2B261D] rounded-xl px-3 py-2 font-mono text-[11px] uppercase tracking-wider text-[#C5A880] focus:outline-none focus:border-[#D4AF37]"
                >
                  {data.available_weeks.map((w) => (
                    <option key={w} value={w}>
                      Semana {w}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>

          {/* Right: Auto-sync toggle + Prominent Sincronizar Button */}
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={() => setAutoSync((v) => !v)}
              aria-pressed={autoSync}
              className={`px-3.5 py-2 rounded-xl font-mono text-[11px] uppercase tracking-wider border transition-all flex items-center gap-2 ${
                autoSync
                  ? 'bg-[#10B981]/15 text-[#34D399] border-[#10B981]/50 font-bold'
                  : 'bg-[#000000] text-zinc-400 border-[#2B261D] hover:text-zinc-200'
              }`}
              title="Atualizar automaticamente a cada 30 segundos"
            >
              <span
                className={`w-2 h-2 rounded-full ${
                  autoSync ? 'bg-[#10B981] animate-pulse' : 'bg-zinc-600'
                }`}
              />
              Auto 30s
            </button>

            {isAdmin && onSettleRequested && (summary?.finished_games_count ?? 0) > 0 && (
              <button
                type="button"
                onClick={handleSettleClick}
                disabled={isSettling || isSyncing}
                className="px-4 py-2 rounded-xl font-mono text-[11px] uppercase tracking-wider border border-[#10B981]/50 bg-[#10B981]/10 hover:bg-[#10B981]/20 text-[#34D399] font-bold transition-all disabled:opacity-50"
              >
                {isSettling ? 'Liquidando...' : 'Liquidar Finais'}
              </button>
            )}

            <button
              type="button"
              onClick={() => syncLiveData(true)}
              disabled={isSyncing}
              className="px-5 py-2.5 rounded-xl font-mono text-xs uppercase tracking-widest font-extrabold bg-[#D4AF37] hover:bg-[#E5C158] active:scale-[0.98] text-[#000000] shadow-[0_0_20px_rgba(212,175,55,0.28)] transition-all flex items-center gap-2.5 disabled:opacity-70 cursor-pointer"
            >
              {isSyncing ? (
                <progress
                  aria-label="Sincronizando placares e estatísticas ao vivo"
                  className="live-spinner text-[#000000]"
                />
              ) : (
                <svg
                  className="w-4 h-4"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.4"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" />
                  <path d="M3 3v5h5" />
                  <path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16" />
                  <path d="M16 16h5v5" />
                </svg>
              )}
              <span>{isSyncing ? 'Sincronizando...' : 'Sincronizar'}</span>
            </button>
          </div>
        </div>

        {/* Live Status Announcement Bar */}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-3 border-t border-[#1E1A14] text-xs font-mono">
          <div role="status" aria-live="polite" className="flex items-center gap-2 text-zinc-400">
            <span
              className={`w-2 h-2 rounded-full ${
                errorMsg
                  ? 'bg-red-500'
                  : (summary?.live_games_count ?? 0) > 0
                  ? 'bg-[#10B981] animate-pulse'
                  : 'bg-[#D4AF37]'
              }`}
            />
            <span>
              {errorMsg
                ? `Erro: ${errorMsg}`
                : lastSyncTime
                ? `ESPN Live · Última sincronização às ${lastSyncTime}`
                : 'Conectando ao feed ao vivo da ESPN...'}
            </span>
            <span className="sr-only">{statusAnnouncement}</span>
          </div>
          {summary && (
            <span className="text-[11px] text-[#C5A880]">
              Semana {data?.week} · {summary.total_bets} apostas · {summary.total_staked_units.toFixed(2)}u alocadas
            </span>
          )}
        </div>
      </div>

      {/* KPI Overview Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {/* Card 1: Green / No Caminho */}
        <div className="rounded-2xl border border-[#2B261D] bg-[#0C0C0E] p-5">
          <p className="font-mono text-[10px] uppercase tracking-[0.2em] text-zinc-400">
            Favoráveis (Ao Vivo / Final)
          </p>
          <div className="mt-2 flex items-baseline gap-2.5 tabular-nums">
            <span className="text-3xl font-extrabold text-[#10B981]">
              {summary ? summary.cashed_or_won + summary.on_track : '—'}
            </span>
            <span className="font-mono text-xs text-zinc-500">
              / {summary ? summary.total_bets - summary.upcoming : 0} ativas
            </span>
          </div>
          <p className="mt-2 font-mono text-[11px] text-zinc-400">
            {summary ? `${summary.cashed_or_won} garantidas · ${summary.on_track} no caminho` : 'Carregando...'}
          </p>
        </div>

        {/* Card 2: Em Risco / Red */}
        <div className="rounded-2xl border border-[#2B261D] bg-[#0C0C0E] p-5">
          <p className="font-mono text-[10px] uppercase tracking-[0.2em] text-zinc-400">
            Atenção &amp; Perdidas
          </p>
          <div className="mt-2 flex items-baseline gap-3 tabular-nums">
            <span className="text-3xl font-extrabold text-amber-400">
              {summary ? summary.at_risk : '—'}
            </span>
            <span className="font-mono text-xs text-amber-300/80">em risco</span>
            <span className="text-zinc-700">|</span>
            <span className="text-2xl font-extrabold text-red-400">
              {summary ? summary.busted_or_lost : '—'}
            </span>
            <span className="font-mono text-xs text-red-400/80">red</span>
          </div>
          <p className="mt-2 font-mono text-[11px] text-zinc-400">
            {summary ? `${summary.upcoming} aguardando kickoff` : 'Carregando...'}
          </p>
        </div>

        {/* Card 3: Projeção P&L Ao Vivo */}
        <div className="rounded-2xl border border-[#2B261D] bg-[#0C0C0E] p-5">
          <p className="font-mono text-[10px] uppercase tracking-[0.2em] text-zinc-400">
            Projeção Ao Vivo (Mark-to-Market)
          </p>
          <div className="mt-2 flex items-baseline gap-2 tabular-nums">
            <span
              className={`text-3xl font-extrabold ${
                !summary
                  ? 'text-zinc-300'
                  : summary.projected_pnl_units >= 0
                  ? 'text-[#10B981]'
                  : 'text-red-400'
              }`}
            >
              {summary
                ? `${summary.projected_pnl_units >= 0 ? '+' : ''}${summary.projected_pnl_units.toFixed(2)}u`
                : '—'}
            </span>
          </div>
          <p className="mt-2 font-mono text-[11px] text-zinc-400 tabular-nums">
            Decididas:{' '}
            <span
              className={
                (summary?.locked_pnl_units ?? 0) >= 0 ? 'text-[#34D399]' : 'text-red-400'
              }
            >
              {summary
                ? `${summary.locked_pnl_units >= 0 ? '+' : ''}${summary.locked_pnl_units.toFixed(2)}u`
                : '0.00u'}
            </span>
          </p>
        </div>

        {/* Card 4: Jogos na Rodada */}
        <div className="rounded-2xl border border-[#2B261D] bg-[#0C0C0E] p-5">
          <p className="font-mono text-[10px] uppercase tracking-[0.2em] text-zinc-400">
            Jogos da Rodada
          </p>
          <div className="mt-2 flex items-baseline gap-2 tabular-nums">
            <span className="text-3xl font-extrabold text-[#D4AF37]">
              {summary ? summary.live_games_count : '—'}
            </span>
            <span className="font-mono text-xs text-[#10B981] uppercase font-bold">
              ao vivo
            </span>
          </div>
          <p className="mt-2 font-mono text-[11px] text-zinc-400">
            {summary
              ? `${summary.finished_games_count} finalizados · ${summary.scheduled_games_count} agendados`
              : 'Carregando...'}
          </p>
        </div>
      </div>

      {/* Live Scoreboard Strip (Clickable Game Filters) */}
      {gamesWithBetsFirst.length > 0 && (
        <div className="space-y-2.5">
          <div className="flex items-center justify-between">
            <h2 className="font-mono text-xs uppercase tracking-[0.2em] text-[#C5A880]">
              Placar Ao Vivo &amp; Filtro por Jogo
            </h2>
            {selectedGameId !== 'all' && (
              <button
                type="button"
                onClick={() => setSelectedGameId('all')}
                className="font-mono text-[11px] text-[#D4AF37] hover:underline uppercase tracking-wider"
              >
                Mostrar todos os jogos
              </button>
            )}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2.5">
            {gamesWithBetsFirst.map((g) => {
              const active = selectedGameId === g.game_id;
              const isLive = g.status === 'in_progress';
              const isFinal = g.status === 'finished';
              return (
                <button
                  key={g.game_id}
                  type="button"
                  onClick={() => setSelectedGameId(active ? 'all' : g.game_id)}
                  className={`text-left rounded-xl p-3 border transition-all ${
                    active
                      ? 'bg-[#18140C] border-[#D4AF37] shadow-[0_0_16px_rgba(212,175,55,0.2)]'
                      : 'bg-[#0C0C0E] border-[#2B261D] hover:border-[#C5A880]/60'
                  }`}
                >
                  <div className="flex items-center justify-between gap-1 mb-2">
                    <span
                      className={`inline-flex items-center gap-1.5 font-mono text-[10px] font-bold uppercase tracking-wider ${
                        isLive
                          ? 'text-[#10B981]'
                          : isFinal
                          ? 'text-zinc-400'
                          : 'text-zinc-500'
                      }`}
                    >
                      {isLive && <span className="w-1.5 h-1.5 rounded-full bg-[#10B981] animate-pulse" />}
                      {formatClockLabel(g)}
                    </span>
                    {g.bets_count > 0 && (
                      <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-[#D4AF37]/15 text-[#D4AF37] font-bold">
                        {g.bets_count} {g.bets_count === 1 ? 'pick' : 'picks'}
                      </span>
                    )}
                  </div>

                  <div className="space-y-1 font-mono text-xs tabular-nums">
                    <div className="flex items-center justify-between">
                      <span className="flex items-center gap-1.5 text-zinc-200 font-semibold">
                        <img
                          src={`/logos/${g.away_team}.png`}
                          alt=""
                          className="w-4 h-4 object-contain"
                          onError={(e) => {
                            (e.currentTarget as HTMLImageElement).style.display = 'none';
                          }}
                        />
                        {g.away_team}
                      </span>
                      <span className="font-bold text-white">
                        {g.away_score !== null ? g.away_score : '—'}
                      </span>
                    </div>
                    <div className="flex items-center justify-between">
                      <span className="flex items-center gap-1.5 text-zinc-200 font-semibold">
                        <img
                          src={`/logos/${g.home_team}.png`}
                          alt=""
                          className="w-4 h-4 object-contain"
                          onError={(e) => {
                            (e.currentTarget as HTMLImageElement).style.display = 'none';
                          }}
                        />
                        {g.home_team}
                      </span>
                      <span className="font-bold text-white">
                        {g.home_score !== null ? g.home_score : '—'}
                      </span>
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Table Filters & Search */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          {(
            [
              { id: 'all', label: `Todas (${data?.bets.length ?? 0})` },
              {
                id: 'live',
                label: `Ao Vivo (${(data?.bets ?? []).filter((b) => b.game_status === 'in_progress').length})`,
              },
              {
                id: 'green',
                label: `Favoráveis (${(summary?.cashed_or_won ?? 0) + (summary?.on_track ?? 0)})`,
              },
              { id: 'risk', label: `Em Risco (${summary?.at_risk ?? 0})` },
              { id: 'red', label: `Red (${summary?.busted_or_lost ?? 0})` },
              { id: 'upcoming', label: `Agendadas (${summary?.upcoming ?? 0})` },
            ] as { id: StatusFilter; label: string }[]
          ).map((f) => {
            const active = statusFilter === f.id;
            return (
              <button
                key={f.id}
                type="button"
                onClick={() => setStatusFilter(f.id)}
                className={`px-3 py-1.5 rounded-full font-mono text-[11px] uppercase tracking-wider border transition-all ${
                  active
                    ? 'bg-white text-black border-white font-bold'
                    : 'bg-[#0C0C0E] text-zinc-400 border-[#2B261D] hover:text-white'
                }`}
              >
                {f.label}
              </button>
            );
          })}
        </div>

        <label className="relative w-full sm:w-64">
          <span className="sr-only">Buscar jogador ou time</span>
          <input
            id="live-player-search"
            name="livePlayerSearch"
            type="search"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Filtrar jogador ou time..."
            className="w-full bg-[#0C0C0E] border border-[#2B261D] rounded-xl px-3.5 py-2 text-xs font-mono text-white placeholder:text-zinc-500 focus:outline-none focus:border-[#D4AF37]"
          />
        </label>
      </div>

      {/* Responsive Accessible Live Table */}
      <div
        tabIndex={0}
        role="region"
        aria-labelledby="live-tracker-table-caption"
        className="live-table-wrapper"
      >
        <table className="live-table">
          <caption id="live-tracker-table-caption" className="sr-only">
            Acompanhamento em tempo real das apostas da Semana {data?.week ?? ''}
          </caption>
          <thead>
            <tr className="border-b border-[#2B261D] font-mono text-[10px] uppercase tracking-[0.16em] text-[#C5A880]">
              <th scope="col" className="py-3.5 px-4 text-left border-b border-[#2B261D]">
                Jogador &amp; Jogo
              </th>
              <th scope="col" className="py-3.5 px-3 text-left border-b border-[#2B261D]">
                Mercado &amp; Linha
              </th>
              <th scope="col" className="py-3.5 px-3 text-right border-b border-[#2B261D]">
                Atual
              </th>
              <th scope="col" className="py-3.5 px-3 text-left border-b border-[#2B261D] min-w-[165px]">
                Progresso
              </th>
              <th scope="col" className="py-3.5 px-3 text-right border-b border-[#2B261D]">
                Margem / Ritmo
              </th>
              <th scope="col" className="py-3.5 px-3 text-right border-b border-[#2B261D]">
                Stake / EV
              </th>
              <th scope="col" className="py-3.5 px-4 text-right border-b border-[#2B261D]">
                Status
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#1A1712] text-sm">
            {filteredBets.length === 0 ? (
              <tr>
                <td colSpan={7} className="py-12 px-4 text-center font-mono text-xs text-zinc-500">
                  {isSyncing
                    ? 'Sincronizando estatísticas ao vivo da ESPN...'
                    : 'Nenhuma aposta encontrada para os filtros selecionados.'}
                </td>
              </tr>
            ) : (
              filteredBets.map((bet) => {
                const meta = getStatusMeta(bet.live_status);
                const barVal = Math.min(100, Math.max(0, bet.progress_pct));
                const isUnder = bet.side === 'under';

                let marginText = 'Aguardando kickoff';
                if (bet.game_status !== 'scheduled' && bet.current_value !== null) {
                  if (isUnder) {
                    marginText =
                      bet.remaining_yards >= 0
                        ? `Margem: +${bet.remaining_yards.toFixed(1)} yds`
                        : `Estourou em ${Math.abs(bet.remaining_yards).toFixed(1)} yds`;
                  } else {
                    marginText =
                      bet.remaining_yards <= 0
                        ? `Bateu (+${Math.abs(bet.remaining_yards).toFixed(1)} yds)`
                        : `Faltam ${bet.remaining_yards.toFixed(1)} yds`;
                  }
                }

                return (
                  <tr key={bet.id} className="transition-colors">
                    {/* Sticky Row Header: Player & Match */}
                    <th scope="row" className="py-3.5 px-4 border-b border-[#1A1712]">
                      <div className="flex items-center gap-3 min-w-[200px]">
                        <div className="w-9 h-9 rounded-full overflow-hidden border border-[#2B261D] bg-[#14120E] shrink-0 flex items-center justify-center">
                          {bet.headshot_url ? (
                            <img
                              src={bet.headshot_url}
                              alt=""
                              className="w-full h-full object-cover"
                            />
                          ) : (
                            <img
                              src={`/logos/${bet.team}.png`}
                              alt=""
                              className="w-6 h-6 object-contain"
                              onError={(e) => {
                                (e.currentTarget as HTMLImageElement).style.display = 'none';
                              }}
                            />
                          )}
                        </div>
                        <div className="min-w-0">
                          <div className="font-bold text-white truncate">
                            {bet.player_display_name || bet.player_name}
                          </div>
                          <div className="flex items-center gap-1.5 font-mono text-[11px] text-zinc-400">
                            <span className="text-[#C5A880] font-semibold">{bet.team}</span>
                            {bet.away_team && bet.home_team && (
                              <>
                                <span>·</span>
                                <span className="tabular-nums">
                                  {bet.away_team}{' '}
                                  {bet.away_score !== null ? bet.away_score : ''} @ {bet.home_team}{' '}
                                  {bet.home_score !== null ? bet.home_score : ''}
                                </span>
                              </>
                            )}
                            <span
                              className={`ml-1 text-[10px] font-bold ${
                                bet.game_status === 'in_progress'
                                  ? 'text-[#10B981]'
                                  : 'text-zinc-500'
                              }`}
                            >
                              {formatClockLabel(bet)}
                            </span>
                          </div>
                        </div>
                      </div>
                    </th>

                    {/* Market & Line */}
                    <td data-label="Mercado & Linha" className="py-3.5 px-3 border-b border-[#1A1712]">
                      <div className="font-mono text-xs text-zinc-300">
                        {formatMarketLabel(bet.market)}
                      </div>
                      <div className="mt-0.5 flex items-center gap-1.5 font-mono text-xs">
                        <span
                          className={`px-1.5 py-0.5 rounded text-[10px] font-bold uppercase ${
                            isUnder
                              ? 'bg-sky-500/15 text-sky-300 border border-sky-500/30'
                              : 'bg-purple-500/15 text-purple-300 border border-purple-500/30'
                          }`}
                        >
                          {bet.side}
                        </span>
                        <span className="font-bold text-white tabular-nums">{bet.line}</span>
                      </div>
                    </td>

                    {/* Current Live Yards */}
                    <td data-label="Atual" className="py-3.5 px-3 text-right border-b border-[#1A1712] tabular-nums">
                      <div className="text-base font-extrabold text-white">
                        {bet.current_value !== null ? `${bet.current_value.toFixed(1)}` : '—'}
                        {bet.current_value !== null && (
                          <span className="text-[11px] font-normal text-zinc-500 ml-1">yds</span>
                        )}
                      </div>
                      {bet.stat_detail && (
                        <div className="font-mono text-[10px] text-zinc-500">{bet.stat_detail}</div>
                      )}
                    </td>

                    {/* Semantic Progress Bar */}
                    <td data-label="Progresso" className="py-3.5 px-3 border-b border-[#1A1712]">
                      <div className="w-full min-w-[140px] space-y-1">
                        <div className="flex justify-between font-mono text-[10px] text-zinc-400 tabular-nums">
                          <span>{bet.current_value !== null ? `${bet.progress_pct.toFixed(0)}% da linha` : '—'}</span>
                          <span>{bet.line} yds</span>
                        </div>
                        <progress
                          value={barVal}
                          max={100}
                          aria-label={`Progresso de ${bet.player_name}: ${bet.current_value ?? 0} de ${bet.line} jardas`}
                          className="live-progress"
                          style={{ ['--progress-bar-fill' as string]: meta.barColor }}
                        />
                      </div>
                    </td>

                    {/* Margin & Pace Projection */}
                    <td data-label="Margem / Ritmo" className="py-3.5 px-3 text-right border-b border-[#1A1712] font-mono tabular-nums">
                      <div className="text-xs text-zinc-200">{marginText}</div>
                      {bet.projected_final !== null && bet.game_status === 'in_progress' && (
                        <div className="text-[10px] text-zinc-500 mt-0.5">
                          Ritmo: {bet.projected_final.toFixed(1)} yds
                        </div>
                      )}
                    </td>

                    {/* Stake & EV */}
                    <td data-label="Stake / EV" className="py-3.5 px-3 text-right border-b border-[#1A1712] font-mono tabular-nums">
                      <div className="text-xs font-bold text-white">
                        {bet.units.toFixed(2)}u <span className="text-zinc-500">@ {bet.odds.toFixed(2)}</span>
                      </div>
                      <div className="text-[10px] text-[#D4AF37] mt-0.5">
                        EV +{bet.ev_percent.toFixed(2)}%
                      </div>
                    </td>

                    {/* Status Badge */}
                    <td data-label="Status" className="py-3.5 px-4 text-right border-b border-[#1A1712]">
                      <span
                        className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border font-mono text-[10px] font-bold tracking-wider uppercase ${meta.badgeClass}`}
                      >
                        <span aria-hidden="true">{meta.icon}</span>
                        <span>{meta.label}</span>
                      </span>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
