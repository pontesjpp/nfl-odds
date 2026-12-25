import asyncio
import argparse
from nfl_odds.odds.betclic_scraper import run_betclic_scraping
from nfl_odds.odds.bet365_scraper import (
    BET365_LINKS_PATH,
    run_bet365_scraping,
)

def main():
    parser = argparse.ArgumentParser(description="NFL Odds Scraper (Betclic / Bet365 França)")
    parser.add_argument(
        "--bookmaker",
        choices=["betclic", "bet365"],
        default="betclic",
        help="Casa de apostas alvo: betclic (padrão) ou bet365 (Bet365 França)."
    )
    parser.add_argument(
        "--fast",
        action="store_true",
        help="Executa em modo rápido (delay de 4-8s entre jogos). Cuidado com rate limits."
    )
    parser.add_argument(
        "--slow",
        action="store_true",
        default=False,
        help="Força modo slow scraper (delay de 20-40s entre jogos). Padrão se --fast não for passado."
    )
    parser.add_argument(
        "--links",
        default=None,
        help="Caminho do arquivo com as URLs (padrão: data/links.txt para Betclic, data/bet365_links.txt para Bet365)."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Força re-raspagem mesmo de jogos consolidados como completos."
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="[Bet365 FR] Abre o navegador visível para evitar bloqueio headless."
    )
    parser.add_argument(
        "--cdp-url",
        default=None,
        help="[Bet365 FR] Conecta a uma instância do Chrome já aberta via CDP (ex: http://localhost:9222)."
    )
    args = parser.parse_args()

    # O padrão é slow_mode a menos que o usuário passe explicitamente --fast
    slow_mode = not args.fast

    if args.bookmaker == "bet365":
        links_file = args.links or BET365_LINKS_PATH
        asyncio.run(
            run_bet365_scraping(
                slow_mode=slow_mode,
                links_file=links_file,
                force_rescrape=args.force,
                headed=args.headed,
                cdp_url=args.cdp_url,
            )
        )
    else:
        links_file = args.links or "data/links.txt"
        asyncio.run(
            run_betclic_scraping(
                slow_mode=slow_mode,
                links_file=links_file,
                force_rescrape=args.force,
            )
        )

if __name__ == "__main__":
    main()
