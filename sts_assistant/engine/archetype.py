"""Deck archetype detection and forward build guidance."""
from __future__ import annotations

from sts_assistant.data.zh_cn import get_card_info
from sts_assistant.engine.winrate import DeckProfile
from sts_assistant.models import GameState


def build_deck_plan(state: GameState, prof: DeckProfile) -> tuple[str, str]:
    """Return (archetype_label, forward_build_advice) based on current deck and relics."""
    if prof.size == 0:
        return "待观察", "等待读取完整牌组以生成构筑建议"

    ids = prof.card_ids or set()
    relic_ids = {r.id for r in state.relics}

    vuln_cnt = 0
    str_cnt = 0
    exhaust_cnt = 0
    poison_cnt = 0
    shiv_cnt = 0
    for c in state.deck:
        info = get_card_info(c.id, c.name, c.card_type, c.cost)
        if "vulnerable" in info.tags or info.vulnerable > 0:
            vuln_cnt += 1
        if "strength" in info.tags or "strength_payoff" in info.tags or info.strength > 0:
            str_cnt += 1
        if "exhaust" in info.tags or "exhaust_payoff" in info.tags or c.exhausts:
            exhaust_cnt += 1
        if "poison" in info.tags or info.poison > 0:
            poison_cnt += 1
        if "shiv" in info.tags:
            shiv_cnt += 1

    # 1. Detect primary archetype
    arch = "均衡过渡"
    if state.character == "NECROBINDER":
        if prof.doom_count >= 2:
            arch = "灾厄斩杀流"
        elif prof.summon_count >= 2:
            arch = "奥斯提召唤流"
        elif prof.draw_score >= 4:
            arch = "灵魂过牌流"
    elif state.character == "REGENT":
        if prof.forge_count >= 2 or "Sovereign Blade" in ids:
            arch = "锻造圣剑流"
        elif prof.star_gen >= 2 or prof.star_spend >= 2:
            arch = "星辉循环流"
    elif state.character == "THE_SILENT":
        if poison_cnt >= 2:
            arch = "毒雾续航流"
        elif shiv_cnt >= 2:
            arch = "刀刃连击流"
    elif state.character == "DEFECT":
        if prof.scaling >= 2:
            arch = "集中充能流"
    else:
        if exhaust_cnt >= 3 or "Corruption" in ids or "Feel No Pain" in ids or "Dead Branch" in relic_ids:
            arch = "消耗联动流"
        elif str_cnt >= 2 or "Setup Strike" in ids:
            arch = "力量爆发流"
        elif vuln_cnt >= 2 and ("Bludgeon" in ids or "Molten Fist" in ids):
            arch = "易伤重击流"
        elif "Barricade" in ids or "Body Slam" in ids:
            arch = "格挡反击流"

    # 2. Identify concrete gaps and forward priorities
    gaps: list[str] = []
    if state.act == 1 and prof.frontload < 2.5:
        gaps.append("补高伤抢血牌")
    if prof.aoe_count == 0 and state.floor >= 5:
        gaps.append("缺AOE群攻")
    if prof.block_score < 3.5 and state.act >= 1 and prof.size >= 11:
        gaps.append("补优质格挡/减伤")
    if prof.scaling < 1.5 and prof.doom_count < 2 and state.floor >= 6:
        gaps.append("找后期成长核心")
    if prof.draw_score < 2.5 and prof.size >= 12:
        gaps.append("缺过牌润滑")
    if prof.starters >= 7 and state.floor >= 7:
        gaps.append("优先删打击/防御")

    if not gaps:
        advice = "构筑已趋成型，严控卡组厚度，只拿核心/0费过牌"
    else:
        advice = "后续建议：" + " · ".join(gaps[:3])
    return arch, advice
