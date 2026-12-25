from __future__ import annotations

import argparse
import asyncio
import os
import random
import re
import unicodedata
from datetime import datetime
from typing import Any, Optional

import polars as pl
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright
from playwright_stealth import Stealth

from nfl_odds.scraper.incremental import (
    evaluate_match_status,
    extract_match_id,
    load_and_migrate_odds,
    normalize_url,
    save_consolidated_odds,
    upsert_match_odds,
)

BET365_FR_BASE_URL = "https://www.bet365.fr"
BET365_FR_NFL_URL = "https://www.bet365.fr/#/AC/B12/C20426855/D48/E1441/F36/"
BET365_LINKS_PATH = "data/bet365_links.txt"
BET365_ODDS_PATH = "data/bet365_parsed_odds.parquet"

_UNAVAILABLE_MARKERS = (
    "paris ne sont actuellement pas disponibles",
    "cette page n'est plus disponible",
    "paris fermés ou indisponibles",
    "access denied",
    "verify you are human",
    "datadome",
)

_PLAYER_TAB_LABELS = (
    "Stats joueurs",
    "Joueurs",
    "Performances joueurs",
    "Stats des joueurs",
    "Player Props",
)


def _fold_text(text: str) -> str:
    """Lowercase and strip French diacritics for resilient market matching."""
    norm = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in norm if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped).strip().lower()


def _parse_float(raw: str) -> Optional[float]:
    if not raw:
        return None
    m = re.search(r"(\d+(?:[.,]\d+)?)", raw.strip())
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "."))
    except ValueError:
        return None


def is_bet365_unavailable(text: str) -> bool:
    folded = _fold_text(text)
    return any(_fold_text(marker) in folded for marker in _UNAVAILABLE_MARKERS)


def classify_bet365_market(market_title: str) -> Optional[str]:
    """Maps a Bet365 France market header to our canonical market name."""
    folded = _fold_text(market_title)
    if not folded:
        return None

    # Exclude combined / alternate milestone-only or non-yards markets if clearly unrelated
    if "yard" in folded or "passe" in folded or "course" in folded or "reception" in folded:
        if ("passe" in folded or "passing" in folded) and "yard" in folded and "course" not in folded:
            return "passing_yards"
        if ("course" in folded or "au sol" in folded or "rushing" in folded) and "yard" in folded and "reception" not in folded:
            return "rushing_yards"
        if ("reception" in folded or "receiving" in folded) and "yard" in folded and "course" not in folded:
            return "receiving_yards"

    if "touchdown" in folded and ("marqueur" in folded or "anytime" in folded or "inscri" in folded):
        if "premier" not in folded and "dernier" not in folded and "2+" not in folded and "plusieurs" not in folded:
            return "anytime_td"

    return None


def _parse_columnar_ou_market(
    group: Any,
    market_type: str,
    url: str,
    scraped_at: str,
) -> list[dict[str, Any]]:
    """
    Parses Bet365's standard 3-column Over/Under player prop grid:
      Col 0: Player names
      Col 1: Over ('Plus de' / 'Over') cells with handicap + odds
      Col 2: Under ('Moins de' / 'Under') cells with handicap + odds
    """
    cols = group.select(".gl-Market_General")
    if len(cols) < 3:
        return []

    name_nodes = cols[0].select(
        ".srb-ParticipantLabelWithTeam_Name, .gl-Participant_Name, .srb-ParticipantLabel_Name"
    )
    if not name_nodes:
        return []

    player_names = [n.get_text(" ", strip=True) for n in name_nodes if n.get_text(strip=True)]
    if not player_names:
        return []

    def _col_side(col: Any, default_side: str) -> str:
        header = col.select_one(".gl-MarketColumnHeader")
        htxt = _fold_text(header.get_text(" ", strip=True)) if header else ""
        if "moins" in htxt or "under" in htxt or htxt == "-":
            return "under"
        if "plus" in htxt or "over" in htxt or htxt == "+":
            return "over"
        return default_side

    side1 = _col_side(cols[1], "over")
    side2 = _col_side(cols[2], "under")

    cells1 = cols[1].select(
        ".gl-ParticipantCenteredStacked, .gl-ParticipantOddsOnly, .gl-Participant"
    )
    cells2 = cols[2].select(
        ".gl-ParticipantCenteredStacked, .gl-ParticipantOddsOnly, .gl-Participant"
    )

    norm_url = normalize_url(url)
    match_id = extract_match_id(url)
    rows: list[dict[str, Any]] = []

    for idx, player in enumerate(player_names):
        for side, cells in ((side1, cells1), (side2, cells2)):
            if idx >= len(cells):
                continue
            cell = cells[idx]
            hdcp_el = cell.select_one(
                ".gl-ParticipantCenteredStacked_Handicap, .gl-Participant_Handicap"
            )
            odds_el = cell.select_one(
                ".gl-ParticipantCenteredStacked_Odds, .gl-ParticipantOddsOnly_Odds, .gl-Participant_Odds"
            )
            line_val = _parse_float(hdcp_el.get_text(" ", strip=True)) if hdcp_el else None
            odds_val = _parse_float(odds_el.get_text(" ", strip=True)) if odds_el else None
            if line_val is None or odds_val is None or odds_val <= 1.0:
                continue
            rows.append(
                {
                    "player_name": player,
                    "market": market_type,
                    "side": side,
                    "line": line_val,
                    "odds": odds_val,
                    "bookmaker": "Bet365 FR",
                    "match_url": norm_url,
                    "match_id": match_id,
                    "scraped_at": scraped_at,
                }
            )
    return rows


def _parse_inline_participants(
    group: Any,
    market_type: str,
    url: str,
    scraped_at: str,
) -> list[dict[str, Any]]:
    """Fallback parser for inline Bet365 participant rows (e.g. 'P. Mahomes Plus de 264,5' | '1,85')."""
    participants = group.select(
        ".gl-Participant, .gl-ParticipantBorderless, .gl-ParticipantCentered"
    )
    norm_url = normalize_url(url)
    match_id = extract_match_id(url)
    rows: list[dict[str, Any]] = []

    for part in participants:
        name_el = part.select_one(
            ".gl-Participant_Name, .gl-ParticipantBorderless_Name, .srb-ParticipantLabelWithTeam_Name"
        )
        odds_el = part.select_one(
            ".gl-Participant_Odds, .gl-ParticipantBorderless_Odds, .gl-ParticipantCentered_Odds"
        )
        hdcp_el = part.select_one(
            ".gl-Participant_Handicap, .gl-ParticipantCentered_Handicap"
        )

        if not name_el or not odds_el:
            continue

        raw_name = name_el.get_text(" ", strip=True)
        odds_val = _parse_float(odds_el.get_text(" ", strip=True))
        if not raw_name or odds_val is None or odds_val <= 1.0:
            continue

        if market_type == "anytime_td":
            rows.append(
                {
                    "player_name": raw_name,
                    "market": "anytime_td",
                    "side": "over",
                    "line": 0.5,
                    "odds": odds_val,
                    "bookmaker": "Bet365 FR",
                    "match_url": norm_url,
                    "match_id": match_id,
                    "scraped_at": scraped_at,
                }
            )
            continue

        # Try inline French patterns: "Player Plus de 64,5", "Player Moins de 64.5", "Player + de 64,5"
        m = re.match(
            r"^(.+?)\s+(plus\s+de|moins\s+de|over|under|[+-]\s*de|[+-])\s*(\d+(?:[.,]\d+)?)\s*$",
            raw_name,
            re.IGNORECASE,
        )
        if m:
            player = m.group(1).strip(" -–:")
            side_tok = _fold_text(m.group(2))
            side = "under" if ("moins" in side_tok or "under" in side_tok or side_tok.startswith("-")) else "over"
            line_val = float(m.group(3).replace(",", "."))
            rows.append(
                {
                    "player_name": player,
                    "market": market_type,
                    "side": side,
                    "line": line_val,
                    "odds": odds_val,
                    "bookmaker": "Bet365 FR",
                    "match_url": norm_url,
                    "match_id": match_id,
                    "scraped_at": scraped_at,
                }
            )
        elif hdcp_el:
            hdcp_txt = hdcp_el.get_text(" ", strip=True)
            line_val = _parse_float(hdcp_txt)
            if line_val is not None:
                folded_h = _fold_text(hdcp_txt)
                side = "under" if ("moins" in folded_h or "under" in folded_h or folded_h.startswith("-")) else "over"
                rows.append(
                    {
                        "player_name": raw_name,
                        "market": market_type,
                        "side": side,
                        "line": line_val,
                        "odds": odds_val,
                        "bookmaker": "Bet365 FR",
                        "match_url": norm_url,
                        "match_id": match_id,
                        "scraped_at": scraped_at,
                    }
                )

    return rows


def parse_bet365_html(html: str, url: str) -> pl.DataFrame:
    """Extracts NFL player props from a Bet365 France match page HTML."""
    soup = BeautifulSoup(html, "html.parser")
    groups = soup.select(".gl-MarketGroup, [class*='MarketGroupPod']")
    scraped_at = datetime.now().isoformat()

    data: list[dict[str, Any]] = []
    for group in groups:
        title_el = group.select_one(
            ".gl-MarketGroupButton_Text, .cm-MarketGroupWithIconsButton_Text, .gl-MarketGroup_Title"
        )
        if not title_el:
            continue
        market_title = title_el.get_text(" ", strip=True)
        market_type = classify_bet365_market(market_title)
        if not market_type:
            continue

        parsed = []
        if market_type != "anytime_td":
            parsed = _parse_columnar_ou_market(group, market_type, url, scraped_at)
        if not parsed:
            parsed = _parse_inline_participants(group, market_type, url, scraped_at)
        data.extend(parsed)

    if not data:
        return pl.DataFrame()

    df = pl.DataFrame(data)
    dedup_cols = [c for c in ["player_name", "market", "side", "line"] if c in df.columns]
    return df.unique(subset=dedup_cols)


async def _dismiss_bet365_cookies(page: Any) -> None:
    for txt in ("Tout accepter", "Accepter", "Continuer sans accepter"):
        try:
            btn = page.get_by_text(txt, exact=False).first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click(timeout=2000)
                await page.wait_for_timeout(600)
                return
        except Exception:
            pass


async def _extract_bet365_match_props(page: Any, url: str) -> Optional[pl.DataFrame]:
    try:
        response = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        if response and response.status in (403, 429):
            print(f"🚨 Bet365 FR retornou status {response.status}. Abortando para proteger seu IP.")
            return None
    except Exception as e:
        print(f"Erro ao navegar para {url}: {e}")
        return None

    await page.wait_for_timeout(3500)
    await _dismiss_bet365_cookies(page)

    try:
        body_text = await page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText.slice(0, 3000) : ''")
    except Exception:
        body_text = ""

    if is_bet365_unavailable(body_text):
        print(
            "🚨 Bet365 FR bloqueou a visualização das odds nesta sessão (página indisponível / detecção headless).\n"
            "   Dica: rode com --headed (janela visível) ou abra seu Chrome com --remote-debugging-port=9222 "
            "e passe --cdp-url http://localhost:9222."
        )
        return None

    # Navigate to Player Props tab if available
    clicked_tab = False
    for label in _PLAYER_TAB_LABELS:
        try:
            tab = page.get_by_text(label, exact=True).first
            if await tab.count() > 0 and await tab.is_visible():
                print(f"Navegando para aba '{label}' na Bet365 FR...")
                await tab.click(timeout=3000)
                await page.wait_for_timeout(2000)
                clicked_tab = True
                break
        except Exception:
            continue

    if not clicked_tab:
        print("ℹ️ Aba específica de jogadores não localizada; tentando extrair mercados já visíveis na página.")

    # Expand 'Afficher plus' / 'Show more' buttons if present
    for more_txt in ("Afficher plus", "Voir plus", "Show more"):
        try:
            btns = page.get_by_text(more_txt, exact=False)
            cnt = await btns.count()
            for i in range(min(cnt, 20)):
                try:
                    if await btns.nth(i).is_visible():
                        await btns.nth(i).click(timeout=1500)
                        await page.wait_for_timeout(250)
                except Exception:
                    pass
        except Exception:
            pass

    await page.wait_for_timeout(1200)
    html = await page.content()
    df = parse_bet365_html(html, url)

    if len(df) > 0:
        print(f"Loaded {len(df)} Bet365 FR player props.")
    else:
        print("Warning: Nenhum player prop encontrado na página da Bet365 FR.")
    return df


async def scrape_bet365_match(
    url: str,
    page: Optional[Any] = None,
    headed: bool = False,
    cdp_url: Optional[str] = None,
) -> Optional[pl.DataFrame]:
    print(f"Scraping Bet365 FR: {url}...")
    if page is not None:
        return await _extract_bet365_match_props(page, url)

    async with async_playwright() as p:
        if cdp_url:
            browser = await p.chromium.connect_over_cdp(cdp_url)
            context = browser.contexts[0] if browser.contexts else await browser.new_context(locale="fr-FR", timezone_id="Europe/Paris")
            local_page = await context.new_page()
            try:
                return await _extract_bet365_match_props(local_page, url)
            finally:
                await local_page.close()

        browser = await p.chromium.launch(
            headless=not headed,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-setuid-sandbox",
            ],
        )
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            viewport={"width": 1920, "height": 1080},
            locale="fr-FR",
            timezone_id="Europe/Paris",
        )
        local_page = await context.new_page()
        await Stealth().apply_stealth_async(local_page)
        try:
            return await _extract_bet365_match_props(local_page, url)
        finally:
            await browser.close()


async def run_bet365_scraping(
    slow_mode: bool = True,
    links_file: str = BET365_LINKS_PATH,
    force_rescrape: bool = False,
    headed: bool = False,
    cdp_url: Optional[str] = None,
    out_path: str = BET365_ODDS_PATH,
) -> pl.DataFrame:
    if not os.path.exists(links_file):
        print(
            f"Error: {links_file} não encontrado.\n"
            f"Crie o arquivo '{links_file}' com uma URL de partida da Bet365 França por linha "
            f"(ex: https://www.bet365.fr/#/AC/B12/C20426855/D19/E123456789/F19/)."
        )
        return pl.DataFrame()

    with open(links_file, "r") as f:
        links = [
            normalize_url(line)
            for line in f
            if line.strip() and not line.strip().startswith("#")
        ]

    links = list(dict.fromkeys(links))
    if not links:
        print(f"Nenhum link encontrado em {links_file}.")
        return pl.DataFrame()

    consolidated_df = load_and_migrate_odds(out_path, links_file)

    mode_text = "🐢 Slow Scrape (20-40s)" if slow_mode else "⚡ Fast Scrape (4-8s)"
    conn_text = f"CDP ({cdp_url})" if cdp_url else ("Headed (janela visível)" if headed else "Headless")
    print(f"Bet365 FR — {len(links)} jogos únicos para avaliar. Modo: {mode_text} | Navegador: {conn_text}")
    print(f"Base inicial contém {len(consolidated_df)} props consolidadas em '{out_path}'.")

    matches_to_scrape = []
    for i, url in enumerate(links, 1):
        status = evaluate_match_status(consolidated_df, url)
        if status.should_scrape or force_rescrape:
            matches_to_scrape.append((i, url, status))
        else:
            print(f"⏩ [SKIP] [{i}/{len(links)}] {status.reason}")

    skipped_count = len(links) - len(matches_to_scrape)
    scraped_count = 0

    if not matches_to_scrape:
        print("Todas as partidas da Bet365 FR já estão completas e consolidadas!")
        return consolidated_df

    async with async_playwright() as p:
        close_browser = True
        if cdp_url:
            browser = await p.chromium.connect_over_cdp(cdp_url)
            context = browser.contexts[0] if browser.contexts else await browser.new_context(locale="fr-FR", timezone_id="Europe/Paris")
            page = await context.new_page()
            close_browser = False
        else:
            browser = await p.chromium.launch(
                headless=not headed,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                ],
            )
            context = await browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                viewport={"width": 1920, "height": 1080},
                locale="fr-FR",
                timezone_id="Europe/Paris",
            )
            page = await context.new_page()
            await Stealth().apply_stealth_async(page)

        try:
            print("🏈 Inicializando sessão na Bet365 França...")
            try:
                await page.goto(BET365_FR_BASE_URL, wait_until="domcontentloaded", timeout=25000)
                await page.wait_for_timeout(2500)
                await _dismiss_bet365_cookies(page)
            except Exception as e:
                print(f"Warning na inicialização da sessão Bet365 FR: {e}")

            for idx, (i, url, status) in enumerate(matches_to_scrape, 1):
                print(f"\n--- [{i}/{len(links)}] Processando Bet365 FR: {status.reason} ---")
                scraped_count += 1
                try:
                    df = await scrape_bet365_match(url, page=page)
                    if df is None:
                        print("🚨 Abortando jogos restantes da Bet365 FR devido a bloqueio/indisponibilidade.")
                        break
                    if not df.is_empty():
                        consolidated_df = upsert_match_odds(consolidated_df, df, url)
                        save_consolidated_odds(consolidated_df, out_path)
                        print(f"💾 Consolidado jogo Bet365 FR ({len(df)} props). Total: {len(consolidated_df)} props.")
                    else:
                        print("ℹ️ Nenhum prop retornado para este jogo no momento.")
                except Exception as e:
                    print(f"Erro ao processar jogo Bet365 FR: {e}")

                if idx < len(matches_to_scrape):
                    wait_time = random.uniform(20.0, 40.0) if slow_mode else random.uniform(4.0, 8.0)
                    print(f"⏳ Aguardando {wait_time:.1f}s antes do próximo jogo...")
                    await asyncio.sleep(wait_time)
        finally:
            if close_browser:
                await browser.close()
            else:
                await page.close()

    print(f"\n📊 Resumo Bet365 FR:")
    print(f"   Partidas avaliadas: {len(links)}")
    print(f"   Partidas puladas (completas): {skipped_count}")
    print(f"   Partidas raspadas: {scraped_count}")
    print(f"   Total de props consolidadas: {len(consolidated_df)}")
    if len(consolidated_df) > 0:
        print(f"Arquivo salvo em '{out_path}'.")
        print("Agora você pode rodar: uv run python pipeline.py --live --bookmaker bet365")
    return consolidated_df


def main() -> None:
    parser = argparse.ArgumentParser(description="NFL Odds Scraper - Bet365 França")
    parser.add_argument("--fast", action="store_true", help="Delay rápido (4-8s entre jogos)")
    parser.add_argument("--slow", action="store_true", default=False, help="Delay lento anti-bot (20-40s, padrão)")
    parser.add_argument("--links", default=BET365_LINKS_PATH, help=f"Arquivo com URLs da Bet365 FR (padrão: {BET365_LINKS_PATH})")
    parser.add_argument("--force", action="store_true", help="Força re-raspagem mesmo de jogos completos")
    parser.add_argument("--headed", action="store_true", help="Abre navegador visível (recomendado para Bet365 FR)")
    parser.add_argument("--cdp-url", default=None, help="Conecta a um Chrome já aberto via CDP (ex: http://localhost:9222)")
    args = parser.parse_args()

    asyncio.run(
        run_bet365_scraping(
            slow_mode=not args.fast,
            links_file=args.links,
            force_rescrape=args.force,
            headed=args.headed,
            cdp_url=args.cdp_url,
        )
    )


if __name__ == "__main__":
    main()
