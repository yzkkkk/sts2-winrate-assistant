"""Shop purchasing (商店买道具选择) recommender for Slay the Spire 2."""
from __future__ import annotations

import re

from sts_assistant.data.zh_cn import (
    get_card_info,
    get_potion_zh_and_score,
    get_relic_info,
    get_v0114_card_rating,
)
from sts_assistant.engine.draft import score_card_for_deck
from sts_assistant.engine.winrate import apply_winrate_delta, compute_baseline_winrate
from sts_assistant.models import AnalysisResult, Card, GameState, RecommendationOption, ScreenType


def _norm_id(raw: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (raw or "").lower())


def _worst_card_to_remove(deck: list[Card], act: int) -> tuple[Card | None, float]:
    """Identify the best removable card at the merchant (skipping temporary/unremovable curses)."""
    if not deck:
        return None, 0.0
    worst: Card | None = None
    worst_score = 999.0
    for c in deck:
        info = get_card_info(c.id, c.name, c.card_type, c.cost)
        # Cannot remove Eternal / unremovable curses; don't waste gold on auto-expiring curses (Guilty)
        if c.eternal or "unremovable" in info.tags or "temporary_curse" in info.tags:
            continue
        sc = info.act1 if act == 1 else (info.act2 if act == 2 else info.act3)
        vr = get_v0114_card_rating(c.id)
        if vr is not None and "starter" not in info.tags and c.card_type != "CURSE":
            sc = 0.55 * sc + 0.45 * (0.4 + vr * 0.8)
        if c.upgrades > 0:
            sc += 0.45
        if c.card_type == "CURSE":
            sc -= 3.0
        if sc < worst_score:
            worst_score = sc
            worst = c
    if worst is None:
        return None, 0.0
    info = get_card_info(worst.id, worst.name, worst.card_type, worst.cost)
    if worst.card_type == "CURSE":
        gain = 2.1
    elif "starter" in info.tags:
        gain = 1.10
    else:
        gain = max(0.25, 0.90 - worst_score)
    return worst, gain


def recommend_shop(state: GameState) -> AnalysisResult:
    """Rank shop items (cards, relics, potions, card removal) by win-rate impact."""
    base_pct, prof = compute_baseline_winrate(state)
    shop = state.shop
    if shop is None:
        return AnalysisResult(ScreenType.SHOP_SCREEN, "商店选择", base_pct, "未检测到商店界面数据", [])

    gold = state.gold
    relic_norm_ids = {_norm_id(r.id) for r in state.relics}
    has_sozu = "sozu" in relic_norm_ids
    candidates: list[tuple[float, RecommendationOption]] = []

    # Check if a Shop Discount Relic (Membership Card 50% / The Courier 20%) is stocked & affordable.
    # Buying the discount relic FIRST strictly dominates purchasing other items or purging before it!
    affordable_discount_relics: dict[str, tuple[float, int]] = {}
    for r in shop.relics:
        rn = _norm_id(r.id)
        if r.price <= gold and rn in ("membershipcard", "thecourier"):
            disc_rate = 0.50 if rn == "membershipcard" else 0.20
            affordable_discount_relics[rn] = (disc_rate, r.price)
    # Apply a mild ordering preference penalty to non-discount items when an affordable discount relic
    # leaves enough gold for further purchases/removals in this shop.
    has_dominant_discount = any((gold - price) >= 35 for _, price in affordable_discount_relics.values())
    order_pen = 0.35 if has_dominant_discount else 0.0

    # 1. Card removal service (opportunity cost scaled realistically for 100G+ purge)
    if shop.purge_available and gold >= shop.purge_cost:
        worst_c, rem_gain = _worst_card_to_remove(state.deck, state.act)
        if worst_c is not None:
            info = get_card_info(worst_c.id, worst_c.name, worst_c.card_type, worst_c.cost)
            gold_cost_pen = shop.purge_cost / 115.0
            net = rem_gain - gold_cost_pen - order_pen
            win_pct, delta_pct = apply_winrate_delta(base_pct, net, sensitivity=0.22)
            has_temp_curse = any(
                "temporary_curse" in get_card_info(c.id, c.name, c.card_type, c.cost).tags
                for c in state.deck
            )
            note = (
                "愧疚会在战斗后自动消失，无需删它；若要删牌应优先删打击/防御"
                if has_temp_curse and worst_c.card_type != "CURSE"
                else "移除永久诅咒/基础废牌，提升关键牌上手率"
            )
            if has_dominant_discount:
                note = "建议先买折扣遗物再删牌，可直接省钱；" + note
            candidates.append(
                (
                    net,
                    RecommendationOption(
                        rank=0,
                        title=f"移除卡牌：{info.zh_name}",
                        subtitle=f"花费 {shop.purge_cost}G · 预计胜率 {win_pct:.1f}%",
                        winrate_pct=win_pct,
                        delta_pct=delta_pct,
                        reason=note,
                    ),
                )
            )

    # 2. Relics
    for r in shop.relics:
        if r.price > gold:
            continue
        rinfo = get_relic_info(r.id, r.name)
        rn = _norm_id(r.id)
        gold_pen = r.price / 115.0
        net = rinfo.power * 0.65 - gold_pen
        reason = f"遗物综合强度评分 {rinfo.power:.1f}，性价比{'极高' if net > 0.8 else '尚可'}"
        if rn == "membershipcard":
            rem = max(0, gold - r.price)
            future_spend = 260.0 if state.act == 1 else (160.0 if state.act == 2 else 60.0)
            est_saved = rem * 0.50 + future_spend * 0.50
            net = max(net + 2.4, est_saved / 95.0 + 1.8)
            reason = f"必须最先买会员卡！后续全商店与删牌立享5折（预计立省约 {int(round(est_saved))}G）"
        elif rn == "thecourier":
            rem = max(0, gold - r.price)
            future_spend = 240.0 if state.act == 1 else (150.0 if state.act == 2 else 60.0)
            est_saved = rem * 0.20 + future_spend * 0.20
            net = max(net + 1.4, est_saved / 95.0 + 1.1)
            reason = f"优先先买快递员！后续全商店与删牌立享8折并自动补货（预计省约 {int(round(est_saved))}G）"
        else:
            net -= order_pen
        win_pct, delta_pct = apply_winrate_delta(base_pct, net, sensitivity=0.22)
        candidates.append(
            (
                net,
                RecommendationOption(
                    rank=0,
                    title=f"购买遗物：{rinfo.zh_name}",
                    subtitle=f"花费 {r.price}G · 永久被动增益",
                    winrate_pct=win_pct,
                    delta_pct=delta_pct,
                    reason=reason,
                ),
            )
        )

    # 3. Cards
    for c in shop.cards:
        if c.price > gold:
            continue
        cinfo = get_card_info(c.id, c.name, c.card_type, c.cost)
        card_sc, reasons = score_card_for_deck(c, state, prof)
        gold_pen = c.price / 115.0
        net = card_sc - gold_pen - order_pen
        win_pct, delta_pct = apply_winrate_delta(base_pct, net, sensitivity=0.22)
        candidates.append(
            (
                net,
                RecommendationOption(
                    rank=0,
                    title=f"购买卡牌：{cinfo.zh_name}{'+' if c.upgrades > 0 else ''}",
                    subtitle=f"花费 {c.price}G · 预计胜率 {win_pct:.1f}%",
                    winrate_pct=win_pct,
                    delta_pct=delta_pct,
                    reason="；".join(reasons[:2]),
                ),
            )
        )

    # 4. Potions (blocked by Sozu!)
    max_slots = 2 if state.ascension_level >= 4 else 3
    if any(_norm_id(r.id) == "potionbelt" for r in state.relics):
        max_slots += 2
    active_potions = [p for p in state.potions if p.id]
    has_empty_slot = (len(active_potions) < max_slots) and (not has_sozu)
    empty_belt_bonus = 0.35 if len(active_potions) == 0 else 0.0
    for p in shop.potions:
        if p.price > gold or not has_empty_slot:
            continue
        p_zh, p_score = get_potion_zh_and_score(p.id, p.name)
        gold_pen = p.price / 110.0
        net = p_score * 0.45 + empty_belt_bonus - gold_pen - order_pen
        win_pct, delta_pct = apply_winrate_delta(base_pct, net, sensitivity=0.22)
        candidates.append(
            (
                net,
                RecommendationOption(
                    rank=0,
                    title=f"购买药水：{p_zh}",
                    subtitle=f"花费 {p.price}G · 应对精英/Boss救场",
                    winrate_pct=win_pct,
                    delta_pct=delta_pct,
                    reason="当前药水栏为空，补一瓶优质药水可大幅提高精英容错" if empty_belt_bonus > 0 else "高危战斗前备一瓶优质药水可大幅降低暴毙率",
                ),
            )
        )

    # 5. Save gold baseline
    candidates.append(
        (
            0.0,
            RecommendationOption(
                rank=0,
                title="保留金币 / 离开商店",
                subtitle=f"留存 {gold}G 给后续商店或事件",
                winrate_pct=base_pct,
                delta_pct=0.0,
                reason="当前商品性价比一般，攒钱等后续更强遗物/删牌更划算",
            ),
        )
    )

    candidates.sort(key=lambda x: x[0], reverse=True)
    options: list[RecommendationOption] = []
    for idx, (_, opt) in enumerate(candidates[:6], start=1):
        opt.rank = idx
        opt.tag = "最值得买" if idx == 1 and opt.delta_pct > 0 else ("稳健" if opt.delta_pct >= 0 else "偏亏")
        options.append(opt)

    sozu_txt = " | 持有添水(禁买药水)" if has_sozu else ""
    summary = f"商店决策 | 当前金币 {gold}G | 可删牌: {'是' if shop.purge_available else '否'}{sozu_txt}"
    return AnalysisResult(ScreenType.SHOP_SCREEN, "商店买道具选择", base_pct, summary, options)
