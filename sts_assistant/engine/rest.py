"""Rest site / Campfire (火堆回血 vs 敲牌优先级) recommender."""
from __future__ import annotations

from sts_assistant.data.zh_cn import get_card_info
from sts_assistant.engine.archetype import build_deck_plan
from sts_assistant.engine.winrate import apply_winrate_delta, compute_baseline_winrate
from sts_assistant.models import AnalysisResult, Card, GameState, RecommendationOption, ScreenType


def _score_card_upgrade(card: Card, state: GameState) -> tuple[float, str]:
    """Return (upgrade_utility, reason_zh) for smithing `card`."""
    info = get_card_info(card.id, card.name, card.card_type, card.cost)
    if card.upgrades > 0 or card.card_type in ("CURSE", "STATUS"):
        return -99.0, ""

    # High-impact priority upgrades
    tier_s = {
        "Apotheosis": (2.3, "全牌组战斗内自动升级，质变"),
        "Corruption": (1.8, "费用降为2费，大幅加快启动"),
        "Eruption": (1.7, "费用降为1费，核心姿态质变"),
        "Wraith Form": (1.8, "无实体多1回合，保命上限极高"),
        "Biased Cognition": (1.7, "集中+5，数值跨度极大"),
        "Seek": (1.7, "直接从牌库检索2张核心牌"),
        "Dark Embrace": (1.5, "费用降低，更快展开消耗过牌"),
        "Feel No Pain": (1.4, "格挡提升至4，消耗流核心"),
        "Bash": (1.45, "易伤延长至3回合且伤害+2"),
        "Bludgeon": (1.45, "伤害提升至42，一层抢血极强"),
        "Setup Strike": (1.40, "临时力量大幅提升，爆发翻倍"),
        "Defragment": (1.45, "永久集中+2，机器人核心"),
        "Footwork": (1.45, "永久敏捷+3，防御端质变"),
        "Battle Trance": (1.35, "抽4张牌，手牌润滑拉满"),
        "Offering": (1.35, "多抽2张，启动爆发更强"),
        "Big Bang": (1.45, "产星与锻造收益显著提升"),
        "Dread": (1.45, "灾厄层数提升，斩杀线大幅提前"),
        "Reap": (1.35, "伤害与灾厄同步提高"),
    }
    if info.id in tier_s:
        return tier_s[info.id]

    if "starter" in info.tags:
        if info.id.startswith("Strike"):
            return 0.45, "基础打击升级收益较低，尽量别敲"
        return 0.50, "基础防御升级收益较低，优先敲功能/核心牌"

    score = 0.85
    if info.card_type == "POWER":
        score += 0.35
        reason = "能力牌升级永久生效，整场收益高"
    elif "scaling" in info.tags or "aoe" in info.tags:
        score += 0.30
        reason = "提升关键AOE/成长数值"
    elif "block" in info.tags or "draw" in info.tags:
        score += 0.20
        reason = "增强防御或过牌稳定性"
    else:
        reason = "提高单卡伤害效率"

    if state.act == 1 and ("frontload" in info.tags or info.damage >= 10):
        score += 0.20
    return score, reason


def recommend_rest(state: GameState) -> AnalysisResult:
    """Recommend Rest vs Smith (with top card upgrade targets) and extra Rest options."""
    base_pct, prof = compute_baseline_winrate(state)
    relic_ids = {r.id for r in state.relics}
    opts_raw = {o.lower() for o in (state.rest_options or ["Heal", "Smith"])}

    hp_ratio = state.current_hp / max(1, state.max_hp)
    missing_hp = max(0, state.max_hp - state.current_hp)
    heal_amt = int(state.max_hp * 0.30)
    if "Regal Pillow" in relic_ids:
        heal_amt += 15
    actual_heal = min(missing_hp, heal_amt)
    has_humidifier = "Stone Humidifier" in relic_ids
    has_dripper = "Coffee Dripper" in relic_ids

    candidates: list[tuple[float, RecommendationOption]] = []

    # 1. Rest / Heal evaluation
    if "heal" in opts_raw and not has_dripper:
        # Urgency scales with low HP, high Ascension (STS2 A8-A10), and late-Act Boss proximity
        asc_risk = 0.12 if state.ascension_level >= 8 else 0.0
        if hp_ratio < 0.38:
            heal_score = 2.15 + asc_risk * 2
            heal_reason = f"血量危险({state.current_hp}/{state.max_hp})，先回血保命最稳"
        elif hp_ratio < 0.58:
            heal_score = 1.15 + asc_risk
            heal_reason = f"血量偏低，回{actual_heal}血降低精英/Boss翻车率"
        elif hp_ratio < 0.78:
            heal_score = 0.45
            heal_reason = f"血量尚可，回血仅保稳"
        else:
            heal_score = -0.35
            heal_reason = "血量非常健康，回血浪费火堆节奏"

        if has_humidifier:
            heal_score += 0.72
            heal_reason = f"持有石炉加湿器：回{actual_heal}血并永久+5最大生命！"

        win_pct, delta_pct = apply_winrate_delta(base_pct, heal_score, sensitivity=0.22)
        sub = f"回复 {actual_heal} 生命" + (" + 5 最大生命" if has_humidifier else "")
        candidates.append(
            (
                heal_score,
                RecommendationOption(
                    rank=0,
                    title="休息回血 (Rest)",
                    subtitle=sub,
                    winrate_pct=win_pct,
                    delta_pct=delta_pct,
                    reason=heal_reason,
                ),
            )
        )

    # 2. Smith / Upgrade candidates
    if "smith" in opts_raw and "Fusion Hammer" not in relic_ids:
        seen_ids: set[str] = set()
        upgrade_cands: list[tuple[float, Card, str]] = []
        for c in state.deck:
            if c.upgrades > 0 or c.card_type in ("CURSE", "STATUS"):
                continue
            info = get_card_info(c.id, c.name, c.card_type, c.cost)
            if info.id in seen_ids:
                continue
            seen_ids.add(info.id)
            sc, reason = _score_card_upgrade(c, state)
            upgrade_cands.append((sc, c, reason))

        upgrade_cands.sort(key=lambda x: x[0], reverse=True)
        for rank_i, (sc, c, reason) in enumerate(upgrade_cands[:3]):
            info = get_card_info(c.id, c.name, c.card_type, c.cost)
            # Slight bonus if HP is healthy enough to greed smith
            adj_sc = sc + (0.25 if hp_ratio >= 0.72 else 0.0)
            win_pct, delta_pct = apply_winrate_delta(base_pct, adj_sc, sensitivity=0.22)
            candidates.append(
                (
                    adj_sc,
                    RecommendationOption(
                        rank=0,
                        title=f"敲牌升级：{info.zh_name} → {info.zh_name}+",
                        subtitle=f"永久强化关键牌 · 预计胜率 {win_pct:.1f}%",
                        winrate_pct=win_pct,
                        delta_pct=delta_pct,
                        reason=reason,
                    ),
                )
            )

    # 3. Special Rest options (Dig / Lift / Mend / etc.)
    if "lift" in opts_raw:
        sc = 1.25
        win_pct, delta_pct = apply_winrate_delta(base_pct, sc, sensitivity=0.22)
        candidates.append(
            (
                sc,
                RecommendationOption(
                    rank=0,
                    title="壶铃举重 (+1 永久力量)",
                    subtitle=f"全战斗永久+1力量 · 预计胜率 {win_pct:.1f}%",
                    winrate_pct=win_pct,
                    delta_pct=delta_pct,
                    reason="永久力量增益远超单次普通敲牌",
                ),
            )
        )
    if "dig" in opts_raw:
        sc = 1.35
        win_pct, delta_pct = apply_winrate_delta(base_pct, sc, sensitivity=0.22)
        candidates.append(
            (
                sc,
                RecommendationOption(
                    rank=0,
                    title="铲子挖掘 (随机遗物)",
                    subtitle=f"白嫖1件遗物 · 预计胜率 {win_pct:.1f}%",
                    winrate_pct=win_pct,
                    delta_pct=delta_pct,
                    reason="血量健康时挖遗物是极高上限投资",
                ),
            )
        )

    candidates.sort(key=lambda x: x[0], reverse=True)
    options: list[RecommendationOption] = []
    for idx, (_, opt) in enumerate(candidates[:4], start=1):
        opt.rank = idx
        opt.tag = "推荐" if idx == 1 else ("备选" if opt.delta_pct > 0 else "偏亏")
        options.append(opt)

    arch, advice = build_deck_plan(state, prof)
    summary = f"篝火决策 | 血量 {state.current_hp}/{state.max_hp} | [{arch}] {advice}"
    return AnalysisResult(ScreenType.REST, "篝火选择", base_pct, summary, options)
