import os
import polars as pl
import pytest

from nfl_odds.odds.bet365_scraper import (
    classify_bet365_market,
    is_bet365_unavailable,
    parse_bet365_html,
)
from nfl_odds.pipeline import load_live_odds
from nfl_odds.scraper.incremental import extract_match_id


SAMPLE_BET365_FR_HTML = """
<html>
<body>
  <div class="gl-MarketGroup">
    <div class="gl-MarketGroupButton_Text">Yards à la passe</div>
    <div class="gl-Market_General">
      <div class="srb-ParticipantLabelWithTeam_Name">P. Mahomes</div>
      <div class="srb-ParticipantLabelWithTeam_Name">B. Purdy</div>
    </div>
    <div class="gl-Market_General">
      <div class="gl-MarketColumnHeader">Plus de</div>
      <div class="gl-ParticipantCenteredStacked">
        <span class="gl-ParticipantCenteredStacked_Handicap">264,5</span>
        <span class="gl-ParticipantCenteredStacked_Odds">1,86</span>
      </div>
      <div class="gl-ParticipantCenteredStacked">
        <span class="gl-ParticipantCenteredStacked_Handicap">241,5</span>
        <span class="gl-ParticipantCenteredStacked_Odds">1,90</span>
      </div>
    </div>
    <div class="gl-Market_General">
      <div class="gl-MarketColumnHeader">Moins de</div>
      <div class="gl-ParticipantCenteredStacked">
        <span class="gl-ParticipantCenteredStacked_Handicap">264,5</span>
        <span class="gl-ParticipantCenteredStacked_Odds">1,86</span>
      </div>
      <div class="gl-ParticipantCenteredStacked">
        <span class="gl-ParticipantCenteredStacked_Handicap">241,5</span>
        <span class="gl-ParticipantCenteredStacked_Odds">1,83</span>
      </div>
    </div>
  </div>

  <div class="gl-MarketGroup">
    <div class="gl-MarketGroupButton_Text">Yards à la course</div>
    <div class="gl-Participant">
      <span class="gl-Participant_Name">K. Williams Plus de 20,5</span>
      <span class="gl-Participant_Odds">1,85</span>
    </div>
    <div class="gl-Participant">
      <span class="gl-Participant_Name">K. Williams Moins de 20,5</span>
      <span class="gl-Participant_Odds">1,85</span>
    </div>
  </div>

  <div class="gl-MarketGroup">
    <div class="gl-MarketGroupButton_Text">Yards à la réception</div>
    <div class="gl-Participant">
      <span class="gl-Participant_Name">A. Iosivas</span>
      <span class="gl-Participant_Handicap">Plus de 10,5</span>
      <span class="gl-Participant_Odds">1,82</span>
    </div>
  </div>

  <div class="gl-MarketGroup">
    <div class="gl-MarketGroupButton_Text">Marqueur de touchdown</div>
    <div class="gl-Participant">
      <span class="gl-Participant_Name">C. McCaffrey</span>
      <span class="gl-Participant_Odds">1,65</span>
    </div>
  </div>
</body>
</html>
"""


def test_extract_match_id_betclic_and_bet365():
    assert (
        extract_match_id(
            "https://www.betclic.fr/football-americain-samerican_football/nfl-c84/kc-sf-m1308903080988672"
        )
        == "m1308903080988672"
    )
    assert (
        extract_match_id(
            "https://www.bet365.fr/#/AC/B12/C20426855/D19/E123456789/F19/"
        )
        == "b365_E123456789"
    )


def test_classify_bet365_market_french_labels():
    assert classify_bet365_market("Yards à la passe") == "passing_yards"
    assert classify_bet365_market("Yards gagnés à la course") == "rushing_yards"
    assert classify_bet365_market("Yards à la réception") == "receiving_yards"
    assert classify_bet365_market("Marqueur de touchdown") == "anytime_td"
    assert classify_bet365_market("Premier marqueur de touchdown") is None
    assert classify_bet365_market("Vainqueur du match") is None


def test_parse_bet365_html_columnar_and_inline():
    url = "https://www.bet365.fr/#/AC/B12/C20426855/D19/E987654321/F19/"
    df = parse_bet365_html(SAMPLE_BET365_FR_HTML, url)
    assert len(df) == 8
    assert set(df["bookmaker"].to_list()) == {"Bet365 FR"}
    assert set(df["match_id"].to_list()) == {"b365_E987654321"}

    mahomes_over = df.filter(
        (pl.col("player_name") == "P. Mahomes")
        & (pl.col("market") == "passing_yards")
        & (pl.col("side") == "over")
    )
    assert len(mahomes_over) == 1
    assert mahomes_over["line"][0] == pytest.approx(264.5)
    assert mahomes_over["odds"][0] == pytest.approx(1.86)

    kw_over = df.filter(
        (pl.col("player_name") == "K. Williams")
        & (pl.col("market") == "rushing_yards")
        & (pl.col("side") == "over")
    )
    assert len(kw_over) == 1
    assert kw_over["line"][0] == pytest.approx(20.5)

    iosivas = df.filter(
        (pl.col("player_name") == "A. Iosivas")
        & (pl.col("market") == "receiving_yards")
    )
    assert len(iosivas) == 1
    assert iosivas["line"][0] == pytest.approx(10.5)
    assert iosivas["odds"][0] == pytest.approx(1.82)

    cmc_td = df.filter(pl.col("market") == "anytime_td")
    assert len(cmc_td) == 1
    assert cmc_td["player_name"][0] == "C. McCaffrey"
    assert cmc_td["line"][0] == pytest.approx(0.5)


def test_is_bet365_unavailable():
    assert is_bet365_unavailable("Désolé, les paris ne sont actuellement pas disponibles dans cette catégorie.")
    assert is_bet365_unavailable("Désolé, cette page n'est plus disponible.")
    assert not is_bet365_unavailable("Yards à la passe P. Mahomes Plus de 264,5 1,86")


def test_load_live_odds_bet365_and_all(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    os.makedirs("data", exist_ok=True)

    df_bc = pl.DataFrame(
        {
            "player_name": ["K. Williams"],
            "market": ["rushing_yards"],
            "side": ["over"],
            "line": [20.5],
            "odds": [1.82],
            "bookmaker": ["Betclic"],
            "match_url": ["https://www.betclic.fr/match-m111"],
        }
    )
    df_b365 = pl.DataFrame(
        {
            "player_name": ["K. Williams", "A. Iosivas"],
            "market": ["rushing_yards", "receiving_yards"],
            "side": ["over", "over"],
            "line": [20.5, 10.5],
            "odds": [1.90, 1.85],
            "bookmaker": ["Bet365 FR", "Bet365 FR"],
            "match_url": [
                "https://www.bet365.fr/#/AC/B12/E1111111/",
                "https://www.bet365.fr/#/AC/B12/E1111111/",
            ],
        }
    )
    df_bc.write_parquet("data/betclic_parsed_odds.parquet")
    df_b365.write_parquet("data/bet365_parsed_odds.parquet")

    only_b365 = load_live_odds("bet365")
    assert len(only_b365) == 2
    assert set(only_b365["bookmaker"].to_list()) == {"Bet365 FR"}

    merged = load_live_odds("all")
    assert len(merged) == 2
    kw = merged.filter(pl.col("player_name") == "K. Williams")
    assert kw["odds"][0] == pytest.approx(1.90)
    assert kw["bookmaker"][0] == "Bet365 FR"
