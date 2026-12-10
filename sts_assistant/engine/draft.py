"""Card reward (抓牌选择) recommender for Slay the Spire 2."""
from __future__ import annotations

from sts_assistant.data.zh_cn import BOSS_ZH, ENCHANTMENT_BONUS, get_card_info
from sts_assistant.engine.winrate import DeckProfile, apply_winrate_delta, compute_baseline_winrate
from sts_assistant.models import AnalysisResult, Card, GameState, RecommendationOption, ScreenType


def score_card_for_deck(card: Card, state: GameState, prof: DeckProfile) -> tuple[float, list[str]]:
    """Return (utility_delta_vs_skip, reasons) accounting for deck dilution and thin-deck control."""
    info = get_card_info(card.id, card.name, card.card_type, card.cost)
    act = max(1, min(3, state.act))
    base = info.act1 if act == 1 else (info.act2 if act == 2 else info.act3)
    if card.upgrades > 0:
        base += info.upgraded_bonus + 0.35

    reasons: list[str] = []
    if card.enchantment or card.enchantment_id:
        ench_lookup = card.enchantment_id or card.enchantment
        ench_zh, ench_val = ENCHANTMENT_BONUS.get(ench_lookup, (card.enchantment or ench_lookup, 0.40))
        base += ench_val
        reasons.append(f"附魔[{card.enchantment or ench_zh}]提升单卡上限")

    # Dynamic Skip Threshold:
    # A card must beat both baseline cycle dilution AND current deck average quality.
    avg_q = (prof.total_card_quality / prof.size) if prof.size > 0 else 0.5
    is_net_neutral_cycle = (
        card.exhausts
        or "exhaust" in info.tags
        or info.card_type == "POWER"
        or (info.draw >= 2 and info.cost == 0)
    )
    skip_threshold = 1.05 + max(0.0, avg_q - 0.8) * 0.55
    if act >= 2:
        skip_threshold += 0.35
    if act >= 3:
        skip_threshold += 0.25

    score = base - skip_threshold

    # Thin-deck / cycle-control archetype protection (Act 2+ with compact deck <= 17 cards)
    is_thin_control = act >= 2 and 6 <= prof.size <= 17 and (prof.scaling >= 1.5 or prof.draw_score >= 3.0)
    if is_thin_control and not is_net_neutral_cycle:
        score -= 0.85
        reasons.append(f"当前{prof.size}张精简牌组需控牌数，拿此牌会稀释核心循环")

    # Deck bloat penalty (20+ cards)
    if prof.size >= 20 and not is_net_neutral_cycle:
        bloat_pen = min(1.35, (prof.size - 18) * 0.11)
        score -= bloat_pen
        if bloat_pen >= 0.45:
            reasons.append(f"牌组已{prof.size}张偏厚，非过牌/消耗牌会继续稀释抽牌")

    # Duplicate saturation penalty (already owning >= 2 copies of non-stackable card)
    same_count = sum(1 for c in state.deck if c.id == card.id or c.id == info.id)
    if same_count >= 2 and info.card_type != "POWER" and "soul" not in info.tags and info.cost > 0:
        score -= 0.65 * (same_count - 1)
        reasons.append(f"卡组已有{same_count}张同名牌，重复抓取收益递减")

    # Act 1 frontload vs role saturation
    if act == 1 and ("frontload" in info.tags or info.damage >= 10):
        if prof.frontload < 3.5:
            score += 0.70
            reasons.append("补充一层前期抢血伤害")
    elif act >= 2 and "frontload" in info.tags and "scaling" not in info.tags and "aoe" not in info.tags:
        if prof.frontload >= 3.5:
            score -= 0.70
            reasons.append("中后期纯抢血牌已饱和，会稀释关键防/成长牌")

    # Act 2+ AoE / mitigation / scaling needs
    if act >= 2:
        if (info.aoe or "aoe" in info.tags) and prof.aoe_count < 2:
            score += 0.65
            reasons.append("急需AOE应对多怪波次")
        if ("block" in info.tags or "summon" in info.tags or "weak" in info.tags) and prof.block_score < 4.0:
            score += 0.50
            reasons.append("弥补防御/承伤不足")
        if ("scaling" in info.tags or "doom" in info.tags or "forge" in info.tags or "focus" in info.tags) and prof.scaling < 2.5:
            score += 0.65
            reasons.append("补足中后期成长/斩杀核心")

    # STS2 Character Mechanics Synergies
    if state.character == "NECROBINDER":
        if "doom" in info.tags and prof.doom_count >= 1:
            score += 0.40
            reasons.append("加速灾厄(Doom)斩杀线")
        if "summon" in info.tags and prof.summon_count < 3:
            score += 0.40
            reasons.append("强化奥斯提(Osty)前排承伤")
        if "soul" in info.tags or info.souls_created > 0:
            score += 0.35
            reasons.append("补充灵魂(Soul)免费过牌")

    if state.character == "REGENT":
        if "star_spend" in info.tags and prof.star_gen < 2:
            score -= 0.50
            reasons.append("缺少产星手段，星辉耗费牌易卡手")
        elif "star_spend" in info.tags and prof.star_gen >= 2:
            score += 0.40
            reasons.append("产星充足，高回报消耗星辉")
        if "star_gain" in info.tags and prof.star_spend >= 1:
            score += 0.40
            reasons.append("补充星辉引擎供给")
        if "forge" in info.tags and prof.forge_count >= 1:
            score += 0.35
            reasons.append("叠加锻造(Forge)强化王权圣剑")

    # Draw & energy
    if (info.draw >= 2 or info.souls_created > 0) and info.cost == 0:
        score += 0.55
        reasons.append("0费过牌压缩循环，不稀释卡组")
    elif (info.draw > 0 or "draw" in info.tags) and prof.draw_score < 4.5:
        score += 0.35
        reasons.append("增加过牌与手牌润滑")
    if info.energy_gain > 0 or "energy" in info.tags:
        score += 0.45
        reasons.append("提供额外能量爆发")

    # Relic synergies
    relic_ids = {r.id for r in state.relics}
    if "Book Repair Knife" in relic_ids and "doom" in info.tags:
        score += 0.65
        reasons.append("配合修书小刀灾厄击杀回血")
    if "Funerary Mask" in relic_ids and ("soul" in info.tags or "ethereal" in info.tags):
        score += 0.50
        reasons.append("契合葬礼面具灵魂体系")
    if "Galactic Dust" in relic_ids and "star_spend" in info.tags:
        score += 0.60
        reasons.append("配合银河尘埃耗星叠甲")
    if "Lunar Pastry" in relic_ids and "star_spend" in info.tags:
        score += 0.55
        reasons.append("配合月光糕点稳定耗星")
    if "Snecko Eye" in relic_ids:
        if info.cost >= 2 or "high_cost" in info.tags:
            score += 1.00
            reasons.append("配合异蛇之眼高费收益极高")
        elif info.cost == 0:
            score -= 0.75
            reasons.append("异蛇之眼下0费牌收益下降")
    if "Mummified Hand" in relic_ids and info.card_type == "POWER":
        score += 0.75
        reasons.append("配合木乃伊之手减费联动")
    if "Dead Branch" in relic_ids and ("exhaust" in info.tags or card.exhausts):
        score += 0.85
        reasons.append("配合枯木树枝消耗生牌")

    deck_ids = prof.card_ids or set()
    matched_syn = [s for s in info.synergies if s in deck_ids]
    if matched_syn:
        score += 0.70 * len(matched_syn)
        syn_zh = "/".join(get_card_info(s).zh_name for s in matched_syn[:2])
        reasons.append(f"与卡组内[{syn_zh}]形成强联动")

    if not reasons:
        reasons.append("明显高于当前卡组均质" if score >= 0 else "收益低于跳过，拿入后拉低平均抽牌质量")

    return score, reasons


def recommend_draft(state: GameState) -> AnalysisResult:
    """Evaluate STS2 card reward options plus Skipping."""
    base_pct, prof = compute_baseline_winrate(state)
    if not state.card_choices:
        return AnalysisResult(ScreenType.CARD_REWARD, "抓牌选择", base_pct, "当前无可选奖励卡牌", [])

    candidates: list[tuple[float, RecommendationOption]] = []
    for card in state.card_choices:
        info = get_card_info(card.id, card.name, card.card_type, card.cost)
        score, reasons = score_card_for_deck(card, state, prof)
        win_pct, delta_pct = apply_winrate_delta(base_pct, score, sensitivity=0.25)
        cost_txt = f"{card.cost}费" if card.cost >= 0 else "不可打出"
        if card.star_cost > 0 or info.star_cost > 0:
            cost_txt += f"+{max(card.star_cost, info.star_cost)}星"
        type_zh = {"ATTACK": "攻击", "SKILL": "技能", "POWER": "能力"}.get(card.card_type, card.card_type)
        ench_txt = f"[{ENCHANTMENT_BONUS.get(card.enchantment, (card.enchantment, 0))[0]}]" if card.enchantment else ""
        title = f"抓取：{info.zh_name}{'+' if card.upgrades > 0 else ''}{ench_txt}"
        sub = f"{type_zh} · {cost_txt} · 预计总胜率 {win_pct:.1f}%"
        candidates.append(
            (
                score,
                RecommendationOption(
                    rank=0,
                    title=title,
                    subtitle=sub,
                    winrate_pct=win_pct,
                    delta_pct=delta_pct,
                    reason="；".join(reasons[:2]),
                ),
            )
        )

    if state.can_skip_card:
        all_negative = all(sc < 0 for sc, _ in candidates)
        if all_negative:
            skip_reason = f"三张牌均低于跳过收益，保持{prof.size}张卡组避免稀释抽牌"
        elif prof.size <= 17 and state.act >= 2:
            skip_reason = f"当前{prof.size}张精简牌组，跳过可稳固核心循环"
        else:
            skip_reason = "保持卡组精简，避免无意义膨胀"
        candidates.append(
            (
                0.0,
                RecommendationOption(
                    rank=0,
                    title="跳过本次抓牌 (Skip)",
                    subtitle=f"维持 {prof.size} 张牌组厚度 · 胜率 {base_pct:.1f}%",
                    winrate_pct=base_pct,
                    delta_pct=0.0,
                    reason=skip_reason,
                ),
            )
        )

    candidates.sort(key=lambda x: x[0], reverse=True)
    options: list[RecommendationOption] = []
    for idx, (_, opt) in enumerate(candidates, start=1):
        opt.rank = idx
        if idx == 1:
            opt.tag = "最优"
        elif opt.delta_pct > 0:
            opt.tag = "可选"
        elif opt.delta_pct == 0:
            opt.tag = "稳健"
        else:
            opt.tag = "不推荐"
        options.append(opt)

    boss_zh = BOSS_ZH.get(state.act_boss, state.act_boss or "未知Boss")
    summary = f"第{state.act}幕第{state.floor}层 | 卡组 {prof.size} 张 | 关底Boss：{boss_zh}"
    return AnalysisResult(ScreenType.CARD_REWARD, "抓牌选择", base_pct, summary, options)
