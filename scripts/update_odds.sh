#!/usr/bin/env bash
# ============================================================
# update_odds.sh
# Fluxo completo para quando novas apostas forem aparecendo:
# 1. Raspa as novas linhas e odds (Betclic ou Bet365 França)
# 2. Roda a pipeline de IA/XGBoost para calcular EV e valor
# 3. Faz commit e push dos novos dados para o Render/Vercel
#
# Uso:
#   ./scripts/update_odds.sh 16                                # Betclic (padrão)
#   ./scripts/update_odds.sh 16 --fast                         # Betclic modo rápido
#   ./scripts/update_odds.sh 16 --bookmaker bet365 --headed    # Bet365 França (janela visível)
#   ./scripts/update_odds.sh 16 --bookmaker bet365 --cdp-url http://localhost:9222
# ============================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"

WEEK=4
BOOKMAKER="betclic"
FAST_FLAG=""
HEADED_FLAG=""
CDP_URL=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --fast)
            FAST_FLAG="--fast"
            shift
            ;;
        --headed)
            HEADED_FLAG="--headed"
            shift
            ;;
        --bookmaker)
            BOOKMAKER="${2:-betclic}"
            shift 2
            ;;
        --cdp-url)
            CDP_URL="${2:-}"
            shift 2
            ;;
        [0-9]*)
            WEEK="$1"
            shift
            ;;
        *)
            shift
            ;;
    esac
done

echo "🏈 NFL Odds — Atualizar Novas Apostas (Semana $WEEK | Bookmaker: $BOOKMAKER)"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""

# 1. Executar o Scraper
echo "🕷️  [1/3] Raspando novas linhas ($BOOKMAKER)..."
SCRAPER_ARGS=(--bookmaker "$BOOKMAKER")
[ -n "$FAST_FLAG" ] && SCRAPER_ARGS+=("$FAST_FLAG")
[ -n "$HEADED_FLAG" ] && SCRAPER_ARGS+=("$HEADED_FLAG")
[ -n "$CDP_URL" ] && SCRAPER_ARGS+=(--cdp-url "$CDP_URL")
PYTHONPATH=src .venv/bin/python scripts/run_scraper.py "${SCRAPER_ARGS[@]}"
echo ""

# 2. Executar a Pipeline de IA
echo "🧠 [2/3] Calculando probabilidades XGBoost e apostas de valor (+EV)..."
uv run python pipeline.py --live --week "$WEEK" --bookmaker "$BOOKMAKER"
echo ""

# 2.1 Sincronizar carteiras no SQLite
echo "📊 Sincronizando apostas nas carteiras do banco..."
uv run python -c "from nfl_odds.dashboard.api import import_safe_picks, import_safe_flat, import_high_risk_picks, import_all_props; import_safe_picks(replace_pending=True); import_safe_flat(replace_pending=True); import_high_risk_picks(replace_pending=True); import_all_props(replace_pending=True)" || true
echo ""

# 3. Verificar se houve novos dados gerados
echo "💾 [3/3] Verificando dados gerados..."
if git diff --quiet data/live_value_bets.parquet data/betclic_parsed_odds.parquet data/bet365_parsed_odds.parquet data/nfl_odds.db 2>/dev/null; then
    echo "ℹ️  Nenhuma aposta nova encontrada em relação ao último envio."
    echo "   (As linhas ainda não mudaram ou já estavam sincronizadas)."
    exit 0
fi

# 4. Commit e push para atualizar Render e Vercel
TIMESTAMP=$(date '+%Y-%m-%d %H:%M')
COMMIT_MSG="chore: update live odds ($BOOKMAKER) week $WEEK ($TIMESTAMP)"

echo "📤 Subindo novas oportunidades para o GitHub..."
git add data/live_value_bets.parquet data/betclic_parsed_odds.parquet data/bet365_parsed_odds.parquet data/live_features.parquet data/nfl_odds.db data/*_cache.json 2>/dev/null || true
git commit -m "$COMMIT_MSG"
git push origin master

echo ""
echo "✅ Pronto! As novas apostas foram enviadas."
echo "   O Render atualizará o backend em ~1-2 minutos."
echo "   Depois, basta abrir a Vercel e importar na Carteira!"
