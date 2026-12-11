"""Unified analyzer dispatching GameState to the matching decision engine."""
from __future__ import annotations

from sts_assistant.engine.archetype import build_deck_plan
from sts_assistant.engine.combat import recommend_combat
from sts_assistant.engine.deck_select import recommend_deck_select
from sts_assistant.engine.draft import recommend_draft
from sts_assistant.engine.event import recommend_event
from sts_assistant.engine.map_path import recommend_map
from sts_assistant.engine.rest import recommend_rest
from sts_assistant.engine.shop import recommend_shop
from sts_assistant.engine.winrate import compute_baseline_winrate
from sts_assistant.models import AnalysisResult, GameState, ScreenType


def analyze_state(state: GameState) -> AnalysisResult:
    """Analyze any GameState and return ranked recommendations with win-rate impacts."""
    if state.screen_type == ScreenType.COMBAT or (state.combat is not None and state.screen_type == ScreenType.NONE):
        return recommend_combat(state)
    if state.screen_type == ScreenType.CARD_REWARD:
        return recommend_draft(state)
    if state.screen_type == ScreenType.MAP:
        return recommend_map(state)
    if state.screen_type == ScreenType.SHOP_SCREEN:
        return recommend_shop(state)
    if state.screen_type == ScreenType.EVENT:
        return recommend_event(state)
    if state.screen_type == ScreenType.REST:
        return recommend_rest(state)
    if state.screen_type == ScreenType.DECK_SELECT:
        return recommend_deck_select(state)

    base_pct, prof = compute_baseline_winrate(state)
    arch, advice = build_deck_plan(state, prof)
    return AnalysisResult(
        screen_type=state.screen_type,
        screen_title_zh="状态待机",
        baseline_winrate_pct=base_pct,
        summary=f"第{state.act}幕第{state.floor}层 | [{arch}] {advice}",
        options=[],
    )


def analyze_state_with_ai(state: GameState, neural_client=None) -> AnalysisResult:
    """Prefer zero-mod SpireNet neural inference when available; fall back cleanly to rule engine."""
    if neural_client is not None:
        try:
            ai_res = neural_client.infer_state(state)
            if ai_res is not None and ai_res.options:
                return ai_res
        except Exception:
            pass
    return analyze_state(state)
