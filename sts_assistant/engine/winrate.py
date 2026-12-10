"""Win-rate calibration and deck power profile model for Slay the Spire 2."""
from __future__ import annotations

import math
from dataclasses import dataclass

from sts_assistant.data.zh_cn import ENCHANTMENT_BONUS, get_card_info, get_potion_zh_and_score, get_relic_info
from sts_assistant.models import Card, GameState


@dataclass
class DeckProfile:
    size: int = 0
    attacks: int = 0
    skills: int = 0
    powers: int = 0
    curses: int = 0
    starters: int = 0
    frontload: float = 0.0
    block_score: float = 0.0
    scaling: float = 0.0
    draw_score: float = 0.0
    aoe_count: int = 0
    energy_gen: int = 0
    doom_count: int = 0
    summon_count: int = 0
    star_gen: int = 0
    star_spend: int = 0
    forge_count: int = 0
    enchanted_count: int = 0
    total_card_quality: float = 0.0
    card_ids: set[str] | None = None


def analyze_deck(deck: list[Card], act: int) -> DeckProfile:
    prof = DeckProfile(size=len(deck), card_ids=set())
    for c in deck:
        info = get_card_info(c.id, c.name, c.card_type, c.cost)
        prof.card_ids.add(info.id)
        if c.card_type == "ATTACK":
            prof.attacks += 1
        elif c.card_type == "SKILL":
            prof.skills += 1
        elif c.card_type == "POWER":
            prof.powers += 1
        elif c.card_type == "CURSE":
            prof.curses += 1

        if "starter" in info.tags:
            prof.starters += 1
        if "frontload" in info.tags or info.damage >= 10:
            prof.frontload += 1.0 + (0.25 if c.upgrades > 0 else 0.0)
        if info.block >= 5 or info.summon_osty >= 4 or "block" in info.tags or "mitigation" in info.tags:
            prof.block_score += 1.0 + (0.25 if c.upgrades > 0 else 0.0)
        if "scaling" in info.tags or "poison" in info.tags or "focus" in info.tags or "forge" in info.tags:
            prof.scaling += 1.0 + (0.3 if c.upgrades > 0 else 0.0)
        if info.draw > 0 or info.souls_created > 0 or "draw" in info.tags:
            prof.draw_score += max(1.0, float(info.draw + info.souls_created))
        if info.aoe or "aoe" in info.tags:
            prof.aoe_count += 1
        if info.energy_gain > 0 or "energy" in info.tags:
            prof.energy_gen += 1
        if info.doom > 0 or "doom" in info.tags:
            prof.doom_count += 1
        if info.summon_osty > 0 or "summon" in info.tags:
            prof.summon_count += 1
        if info.star_gain > 0 or "star_gain" in info.tags:
            prof.star_gen += 1
        if info.star_cost > 0 or c.star_cost > 0 or "star_spend" in info.tags:
            prof.star_spend += 1
        if info.forge > 0 or "forge" in info.tags:
            prof.forge_count += 1

        base = info.act1 if act <= 1 else (info.act2 if act == 2 else info.act3)
        if c.upgrades > 0:
            base += info.upgraded_bonus
        if c.enchantment or c.enchantment_id:
            prof.enchanted_count += 1
            base += ENCHANTMENT_BONUS.get(c.enchantment_id or c.enchantment, ("", 0.40))[1]
        prof.total_card_quality += base
    return prof


def logit(p: float) -> float:
    p = max(0.005, min(0.995, p))
    return math.log(p / (1.0 - p))


def sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def apply_winrate_delta(base_pct: float, utility_delta: float, sensitivity: float = 0.22) -> tuple[float, float]:
    """Convert a utility score delta into calibrated (new_winrate_pct, delta_pct)."""
    base_p = max(0.01, min(0.99, base_pct / 100.0))
    new_p = sigmoid(logit(base_p) + utility_delta * sensitivity)
    new_pct = round(new_p * 100.0, 1)
    delta_pct = round(new_pct - round(base_pct, 1), 1)
    return new_pct, delta_pct


def compute_baseline_winrate(state: GameState) -> tuple[float, DeckProfile]:
    """Estimate current run win probability (1.0% - 98.5%) and deck profile."""
    prof = analyze_deck(state.deck, state.act)

    asc = max(0, min(10, state.ascension_level))
    base_logit = 0.75 - asc * 0.14  # STS2 max Ascension is 10 (A0 ~ 68%, A6 ~ 48%, A10 ~ 34%)

    hp_ratio = state.current_hp / max(1, state.max_hp)
    if hp_ratio < 0.25:
        base_logit -= 1.15
    elif hp_ratio < 0.45:
        base_logit -= 0.55
    elif hp_ratio >= 0.80:
        base_logit += 0.25

    # Deck quality relative to Act expectations (neutral if deck hasn't been observed yet in OCR mode)
    if prof.size > 0:
        expected_quality = 5.0 + state.act * 5.0
        quality_diff = (prof.total_card_quality - expected_quality) * 0.055
        base_logit += max(-0.85, min(1.4, quality_diff))

        base_logit -= prof.curses * 0.30
        if prof.size > 28:
            base_logit -= (prof.size - 28) * 0.04

        if state.act >= 2 and prof.scaling < 1.5 and prof.doom_count < 2:
            base_logit -= 0.30
        if state.act >= 2 and prof.aoe_count == 0:
            base_logit -= 0.15
        if state.act >= 3 and prof.scaling < 2.5 and prof.doom_count < 3:
            base_logit -= 0.35

    if state.relics:
        relic_score = sum(get_relic_info(r.id, r.name).power for r in state.relics)
        expected_relics = max(2.0, state.act * 3.0)
        base_logit += max(-0.5, min(1.4, (relic_score - expected_relics) * 0.07))

    potion_score = sum(get_potion_zh_and_score(p.id, p.name)[1] for p in state.potions if p.id)
    base_logit += min(0.55, potion_score * 0.08)

    base_logit += min(0.25, state.gold / 1000.0)

    win_pct = round(max(1.0, min(98.5, sigmoid(base_logit) * 100.0)), 1)
    return win_pct, prof
