"""Event choice (事件选择) recommender for Slay the Spire 2."""
from __future__ import annotations

import re

from sts_assistant.data.zh_cn import EVENT_ZH, RELIC_DB, get_card_info, get_relic_info
from sts_assistant.engine.draft import score_card_for_deck
from sts_assistant.engine.winrate import DeckProfile, apply_winrate_delta, compute_baseline_winrate
from sts_assistant.models import AnalysisResult, Card, EventOption, GameState, RecommendationOption, ScreenType


def _eval_special_relic_option(
    opt: EventOption, state: GameState, prof: DeckProfile
) -> tuple[float, str] | None:
    """Evaluate high-impact Ancient / Boss relics with deck-aware logic."""
    rid = opt.relic_id.replace("'", "")
    if not rid:
        return None
    relic_ids = {r.id.replace("'", "") for r in state.relics}
    deck_ids = [c.id for c in state.deck]

    # 1. Runic Pyramid (符文金字塔)
    if rid == "Runic Pyramid":
        if "Snecko Eye" in relic_ids:
            return (-1.5, "已有异蛇之眼，拿符文金字塔极易卡死手牌（严重负配合）")
        sc = 4.35
        reasons = ["保留手牌极大提升攻防节奏与组合技稳定性"]
        combo_cards = {"Offering", "Molten Fist", "Battle Trance", "Setup Strike", "Adrenaline", "Big Bang", "Bludgeon", "Bash"}
        if any(cid in combo_cards for cid in deck_ids):
            sc += 0.35
        high_cost = sum(1 for c in state.deck if c.cost >= 2)
        if high_cost >= 4 and not any(r in relic_ids for r in ("Happy Flower", "Lantern", "Coffee Dripper", "Fusion Hammer", "Cursed Key")):
            sc -= 0.35
            reasons.append("高费牌较多需注意手牌拥堵")
        if "Anger" in deck_ids:
            sc -= 0.25
        return (sc, "；".join(reasons))

    # 2. Pandora's Box (潘多拉魔盒)
    if rid == "Pandoras Box":
        starters = [
            c for c in state.deck
            if c.id.startswith("Strike") or c.id.startswith("Defend")
        ]
        n_starters = len(starters)
        non_starter_blocks = sum(
            1 for c in state.deck
            if not c.id.startswith("Defend") and get_card_info(c.id, c.name, c.card_type, c.cost).block > 0
        )
        sc = min(4.5, max(1.0, n_starters * 0.56))
        reasons = [f"变化牌组全部{n_starters}张初始打击/防御，大幅提纯单卡质量"]
        if non_starter_blocks <= 1 and any(c.id.startswith("Defend") for c in starters):
            sc -= 0.30
            reasons.append("注意防御全变后短期可能缺格挡")
        return (sc, "；".join(reasons))

    # 3. Dusty Tome (尘封魔典 - grants an upgraded Ancient/Rare card)
    if rid == "Dusty Tome":
        if opt.card_id:
            card = Card(opt.card_id, opt.card_id, upgrades=1)
            info = get_card_info(card.id)
            card.name = info.zh_name
            card.card_type = info.card_type
            card.cost = info.cost
            delta, c_reasons = score_card_for_deck(card, state, prof)
            sc = max(1.2, min(4.2, 1.3 + delta * 0.85))
            if card.id == "Corruption":
                skills = sum(1 for c in state.deck if c.card_type == "SKILL")
                if skills <= 5:
                    sc = min(sc, 2.75)
                    return (sc, f"免费获赠升级核心[{info.zh_name}+]，但当前技能牌仅{skills}张，需后续补技能与消耗联动")
                return (min(4.2, sc + 0.5), f"免费获赠升级核心[{info.zh_name}+]，当前技能牌充足收益极高")
            extra = f"（{c_reasons[0]}）" if c_reasons else ""
            return (sc, f"免费获赠升级先古牌[{info.zh_name}+]{extra}")
        return (2.4, "免费获赠1张升级稀有/先古牌")

    # 4. Snecko Eye (异蛇之眼)
    if rid == "Snecko Eye":
        if "Runic Pyramid" in relic_ids:
            return (-1.5, "已有符文金字塔，异蛇之眼高费卡手风险极大")
        high_cost = sum(1 for c in state.deck if c.cost >= 2)
        sc = 3.5 + min(1.2, high_cost * 0.35)
        return (sc, f"每回合+2摸牌，当前牌组有{high_cost}张高费牌收益显著")

    # 5. Orobas / Ancient Boss Relics (Prismatic Gem / Touch Of Orobas / Driftwood)
    if rid == "Prismatic Gem" or opt.label == "棱彩宝石":
        sc = 3.85 + (0.25 if len(state.deck) >= 16 else 0.0)
        return (sc, "每回合稳定+1能量质变；跨色卡池稀释在牌组已成型时负面影响极小")

    if rid == "Touch Of Orobas" or opt.label == "欧洛巴斯之触":
        hp_ratio = state.current_hp / max(1, state.max_hp)
        sc = 3.25 if hp_ratio < 0.55 else 2.80
        return (sc, "将初始遗物升级为先古强化版（如燃烧之血→黑暗之血每战回12血），稳定提升续航/下限")

    if rid == "Driftwood" or opt.label == "浮木":
        sc = 2.35 if state.act == 1 else 2.00
        return (sc, "每次卡牌奖励可重掷一次，提升找关键牌概率（收益略低于直接+1能量）")

    # 6. Other Boss/Ancient relics explicitly in RELIC_DB
    info = get_relic_info(opt.relic_id)
    if opt.relic_id in RELIC_DB or rid in RELIC_DB:
        if "boss" in info.tags:
            sc = info.power * 0.92
            return (sc, f"获取高价值首领/先古遗物[{info.zh_name}]，显著提升全局上限")
    return None


def _eval_event_option_text(text: str, label: str, state: GameState, deck_curses: int) -> tuple[float, str]:
    """Evaluate an event option based on structured event knowledge & text semantics."""
    combined = f"{label} {text}".lower()
    # Normalize common OCR typos
    combined = combined.replace("品大生命", "最大生命").replace("诅片", "诅咒").replace("涅奥物", "涅奥遗物")
    hp_ratio = state.current_hp / max(1, state.max_hp)
    relic_norm_ids = {re.sub(r"[^a-z0-9]", "", (r.id or "").lower()) for r in state.relics}
    has_sozu = "sozu" in relic_norm_ids
    has_ectoplasm = "ectoplasm" in relic_norm_ids
    score = 0.0
    reasons: list[str] = []

    if ("leave" in combined or "离开" in combined or "ignore" in combined or "无视" in combined) and len(combined) < 25:
        return 0.0, "安全离开，无额外风险与收益"

    # Heal / Max HP
    m_heal = re.search(r"(?:heal|回复|恢复)\s*(\d+)\s*点?", combined)
    if m_heal:
        amt = int(m_heal.group(1))
        need = (1.0 - hp_ratio) * 2.2 + 0.3
        gain = min(2.0, (amt / max(1, state.max_hp)) * 3.5 * need)
        score += gain
        reasons.append(f"回复{amt}生命提升续航")

    m_maxhp = re.search(
        r"(?:gain|获得|增加|提升)\s*(\d+)\s*点?\s*(?:max hp|最大生命)|(?:max hp|最大生命值?)\s*(?:提升|增加)\s*(\d+)\s*点?",
        combined,
    )
    if m_maxhp:
        amt = int(m_maxhp.group(1) or m_maxhp.group(2))
        if "休息处" in combined or "每当" in combined:
            # Triggers repeatedly across Act 1-3 campfires (~3-4 times)
            score += amt * 0.24
            reasons.append(f"每次休息永久+{amt}生命上限，滚雪球续航强")
        else:
            score += amt * 0.14
            reasons.append(f"永久增加{amt}最大生命")

    # Lose potion(s) vs Gain potion(s)
    if re.search(r"(?:lose|失去)\s*(?:所有|全部|all)?\s*(?:potion|药水)", combined):
        n_pot = len(state.potions)
        if n_pot > 0:
            score -= min(2.2, 0.95 * n_pot)
            reasons.append(f"失去{n_pot}瓶药水会削弱后续精英/Boss容错")
    else:
        m_gain_pot = re.search(r"(?:获得|gain).*?(\d+)?\s*(?:瓶|个)?\s*(?:随机)?\s*(?:potion|药水)", combined)
        if m_gain_pot:
            if has_sozu:
                reasons.append("持有添水，无法获得药水")
            else:
                n_gain = max(1, min(3, int(m_gain_pot.group(1) or 1)))
                max_slots = (2 if state.ascension_level >= 4 else 3) + (2 if "potionbelt" in relic_norm_ids else 0)
                cur_pots = len([p for p in state.potions if p.id])
                empty_slots = max(0, max_slots - cur_pots)
                fit = min(n_gain, empty_slots)
                overflow = max(0, n_gain - fit)
                empty_bonus = 0.20 if cur_pots == 0 else 0.0
                score += fit * (0.85 + empty_bonus) + overflow * 0.30
                if overflow > 0:
                    reasons.append(f"空药水栏仅{empty_slots}格，最多净增{fit}瓶（多余{overflow}瓶仅作替换挑优）")
                else:
                    reasons.append(f"获得{n_gain}瓶药水提升前期精英容错")

    # Card reward / Card bundle / Card reward reroll / Pick N of M cards to add / Specific rare or colorless card gain
    m_pick_pool = re.search(
        r"从\s*(\d+)\s*张.*?(?:选择|选)\s*(\d+)\s*张.*?加入|choose\s*(\d+)\s*of\s*(\d+).*?add.*?deck",
        combined,
    )
    if m_pick_pool:
        if m_pick_pool.group(1):
            pool_n, pick_n = int(m_pick_pool.group(1)), int(m_pick_pool.group(2))
        else:
            pick_n, pool_n = int(m_pick_pool.group(3)), int(m_pick_pool.group(4))
        pool_n = max(1, min(20, pool_n))
        pick_n = max(1, min(5, pick_n))
        per_card = 1.05 if state.act == 1 else 0.72
        score += pick_n * per_card + min(0.55, pool_n * 0.06)
        reasons.append(f"从{pool_n}张牌中自选{pick_n}张加入牌组，稳定补强战力")
    elif re.search(r"卡牌奖励.*?重掷|reroll.*?card reward", combined):
        score += 2.05
        reasons.append("每次卡牌奖励可重掷一次，提升找核心牌概率")
    elif "卡牌包" in combined or "bundle" in combined:
        sc_bundle = 1.45 if state.act == 1 else 0.95
        score += sc_bundle
        reasons.append("二选一卡牌包直接补充前期战力且无负面代价")
    elif re.search(r"(?:获得|gain).*?(?:卡牌奖励|card reward)", combined):
        m_cr = re.search(r"(\d+)\s*次\s*卡牌奖励", combined)
        n_cr = max(1, min(3, int(m_cr.group(1)))) if m_cr else 1
        score += n_cr * (1.25 if state.act == 1 else 0.95)
        reasons.append(f"获得{n_cr}次选牌机会稳定补强卡组")
    elif re.search(r"(?:获得|gain).*?(?:稀有|无色|rare|colorless)\s*(?:牌|卡牌|card)", combined):
        score += 1.55 if "稀有" in combined or "rare" in combined else 1.25
        reasons.append("免费获取高稀有度单卡提升上限")

    # Lose HP
    m_lose_hp = re.search(r"(?:lose|失去|受到)\s*(\d+)\s*点?\s*(?:hp|生命|伤害)", combined)
    if m_lose_hp:
        dmg = int(m_lose_hp.group(1))
        if dmg >= state.current_hp:
            score -= 8.0
            reasons.append("警告：会直接致死！")
        else:
            pen = (dmg / max(1, state.current_hp)) * (3.4 if hp_ratio < 0.5 else 2.1)
            score -= pen
            reasons.append(f"代价是损失{dmg}血量")

    # Gold gain / lose (blocked by Ectoplasm!)
    m_gain_gold = re.search(r"(?:gain|获得)\s*(\d+)\s*(?:gold|金币)", combined)
    if m_gain_gold:
        if has_ectoplasm:
            reasons.append("持有灵质，无法获得金币")
        else:
            g = int(m_gain_gold.group(1))
            score += g / 115.0
            reasons.append(f"获得{g}金币")

    m_lose_gold = re.search(r"(?:lose|花费|失去)\s*(\d+)\s*(?:gold|金币)", combined)
    if m_lose_gold:
        g = int(m_lose_gold.group(1))
        score -= g / 145.0
        reasons.append(f"花费{g}金币")
    elif re.search(r"(?:lose|花费|失去)\s*(?:所有|全部|all)\s*(?:gold|金币)", combined):
        g = max(0, state.gold)
        if g > 0:
            score -= g / 145.0
            reasons.append(f"失去全部{g}金币")

    # Starter relic upgrade (e.g. Touch of Orobas: 将燃烧之血替换为黑暗之血)
    if re.search(r"将.+?替换为.+?|replace.*?(?:starter\s+)?relic.*?with", combined):
        score += 2.85
        reasons.append("将初始遗物升级为先古强化版，稳定提升续航/战力")
    else:
        # Relic(s) — only when actually GAINING relic(s), not merely mentioning "遗物"
        m_relic_cnt = re.search(r"(?:获得|得到|gain|obtain)\s*(\d+)\s*(?:件|个)?.*?(?:遗物|relic)", combined)
        if m_relic_cnt:
            cnt = max(1, min(4, int(m_relic_cnt.group(1))))
            score += cnt * 1.45
            reasons.append(f"直接获得{cnt}件遗物大幅提升战力")
        elif re.search(r"(?:获得|得到|gain|obtain).*?(?:遗物|relic)", combined):
            if "boss" in combined or "首领" in combined:
                score += 2.1
                reasons.append("获取Boss遗物收益巨大")
            else:
                score += 1.45
                reasons.append("获取随机遗物增强战力")

    if "remove" in combined or "移除" in combined:
        score += 1.35 + (0.6 if deck_curses > 0 else 0.0)
        reasons.append("移除废牌/诅咒，提高牌组流畅度")

    if "upgrade" in combined or "升级" in combined:
        if re.search(
            r"(?:升级|upgrade)\s*(?:所有|全部|全体|all)|(?:所有|全部|全体|all)\s*(?:初始)?(?:打击|防御|牌|卡牌|strike|defend|card)",
            combined,
        ):
            score += 2.4
            reasons.append("全体卡牌升级收益很高")
        else:
            score += 0.95
            reasons.append("免费升级提升单卡强度")

    if "enchant" in combined or "附魔" in combined:
        score += 1.25
        reasons.append("为关键卡牌附加永久附魔词缀")

    if "osty" in combined or "奥斯提" in combined:
        score += 0.90
        reasons.append("强化伙伴奥斯提作战能力")

    if "star" in combined or "星辉" in combined or "forge" in combined or "锻造" in combined:
        score += 0.95
        reasons.append("增强星辉/锻造资源上限")

    # Passive per-turn combat relic effects (e.g. Tanx / Ancient relics)
    m_turn_blk = re.search(r"(?:回合开始|回合结束|start of (?:each )?turn).*?(?:获得|gain)\s*(\d+)\s*点?\s*(?:格挡|block)", combined)
    if m_turn_blk:
        amt = int(m_turn_blk.group(1))
        score += min(4.2, amt * 0.48)
        reasons.append(f"每回合稳定提供{amt}点免费格挡，显著提高生存下限")

    m_play_draw = re.search(r"每打出\s*(\d+)\s*张.*?抽\s*(\d+)\s*张|every\s*(\d+)\s*cards.*?draw\s*(\d+)", combined)
    if m_play_draw:
        need_play = max(1, int(m_play_draw.group(1) or m_play_draw.group(3)))
        draw_n = max(1, int(m_play_draw.group(2) or m_play_draw.group(4)))
        low_cost_or_shiv = sum(
            1 for c in state.deck
            if c.cost == 0 or c.id in ("Blade Dance", "Fan Of Knives", "Cloak And Dagger", "Infinite Blades", "Anger")
        )
        spam_bonus = 0.95 if (low_cost_or_shiv >= 2 or state.character == "THE_SILENT") else 0.20
        score += min(4.6, (draw_n / need_play) * 13.5 + spam_bonus)
        if spam_bonus >= 0.9:
            reasons.append(f"每打{need_play}张抽{draw_n}张，与当前高频出牌/刀刃构筑契合度极高")
        else:
            reasons.append(f"每打{need_play}张抽{draw_n}张，持续提供过牌引擎")

    m_turn_draw = re.search(r"(?:回合开始|start of (?:each )?turn).*?(?:额外)?(?:抽|draw)\s*(\d+)\s*张", combined)
    if m_turn_draw:
        dn = int(m_turn_draw.group(1))
        score += min(4.2, dn * 2.8)
        reasons.append(f"每回合稳定额外抽{dn}张牌，极大提升运转效率")

    if re.search(
        r"(?:每个?|你的)?(?:回合开始|start of (?:each )?turn).*?(?:获得|gain)\s*(?:\d*\s*(?:点)?(?:能量|energy)|[1-3]\s*(?:[。.,，]|$))",
        combined,
    ):
        score += 3.65
        reasons.append("每回合额外提供能量，全局节奏质变")

    # Ancient relic adding a unique non-curse card to deck (e.g. Tanx's Whistle -> Whistle)
    if not any(k in combined for k in ("curse", "诅咒", "状态", "status")):
        if re.search(r"将\s*\d+\s*张.+?加入你的牌组|add\s+\d+\s+.+?to your deck", combined) and score == 0.0:
            score += 2.55
            reasons.append("将专属先古强力单卡加入牌组，提升战斗上限")

    if "transform" in combined or "变化" in combined:
        m_tr_num = re.search(r"(?:变化|transform)\s*(\d+)", combined)
        is_tr_all = (
            m_tr_num is None
            and bool(
                re.search(
                    r"(?:变化|transform)\s*(?:所有|全部|all)|(?:所有|全部|all)\s*(?:初始)?(?:打击|防御|牌|卡牌|strike|defend|card)",
                    combined,
                )
            )
        )
        if is_tr_all:
            starters = sum(1 for c in state.deck if c.id.startswith("Strike") or c.id.startswith("Defend"))
            cnt = max(3, starters)
            score += min(4.3, 0.55 * cnt)
            reasons.append(f"变化全部{cnt}张初始打击/防御，大幅提纯牌组质量")
        else:
            cnt = int(m_tr_num.group(1)) if m_tr_num else 1
            score += 0.85 * cnt
            reasons.append(f"变化{cnt}张牌提升单卡质量")

    if "apparition" in combined or "灵体" in combined:
        if state.max_hp >= 50:
            score += 2.3
            reasons.append("灵体无实体极强，当前血量上限足以承受代价")
        else:
            score += 0.7
            reasons.append("血量上限偏低，拿灵体需谨慎控血")

    # Curse penalty
    if any(k in combined for k in ("curse", "诅咒", "随机诅", "doubt", "regret", "pain", "normality")):
        if "omamori" in {r.id.lower() for r in state.relics}:
            reasons.append("御守可抵消本次诅咒")
        else:
            score -= 1.65
            reasons.append("附带随机诅咒会污染牌库")

    if "fight" in combined or "战斗" in combined or ("boss" in combined and "act 1" in combined):
        if hp_ratio > 0.6:
            score += 0.8
            reasons.append("当前血量健康，可接战拿奖励")
        else:
            score -= 0.9
            reasons.append("血量较低，接战风险大")

    if not reasons:
        reasons.append("按当前血量与卡组状态综合评估")

    return score, "；".join(reasons[:2])


def recommend_event(state: GameState) -> AnalysisResult:
    """Evaluate all available choices in the current event."""
    base_pct, prof = compute_baseline_winrate(state)
    ev = state.event
    if ev is None or not ev.options:
        return AnalysisResult(ScreenType.EVENT, "事件选择", base_pct, "未检测到事件选项", [])

    ev_zh = EVENT_ZH.get(ev.event_id, ev.event_name or ev.event_id)
    candidates: list[tuple[float, RecommendationOption]] = []

    for opt in ev.options:
        if opt.disabled:
            continue
        special = _eval_special_relic_option(opt, state, prof)
        if special is not None:
            sc, reason = special
        else:
            sc, reason = _eval_event_option_text(opt.text, opt.label, state, prof.curses)
            # If the option grants a named event/ancient relic whose positive effect wasn't scored
            # by text heuristics (e.g. "失去14点生命。获得天选芝士。", where only the HP loss matched so sc <= 0),
            # add its RELIC_DB / baseline relic value without double-counting already-scored relics.
            if opt.relic_id and sc <= 0.0 and "遗物" not in reason:
                rinfo = get_relic_info(opt.relic_id, opt.label)
                sc += rinfo.power * 0.85
                relic_note = f"获得遗物[{rinfo.zh_name}]提升战力"
                reason = f"{relic_note}；{reason}" if reason and reason != "按当前血量与卡组状态综合评估" else relic_note
        win_pct, delta_pct = apply_winrate_delta(base_pct, sc, sensitivity=0.20)
        title = opt.label or opt.text
        if len(title) > 36:
            title = title[:35] + "…"
        candidates.append(
            (
                sc,
                RecommendationOption(
                    rank=0,
                    title=f"选项 {opt.choice_index + 1}: {title}",
                    subtitle=opt.text if opt.text != opt.label else f"预计胜率 {win_pct:.1f}%",
                    winrate_pct=win_pct,
                    delta_pct=delta_pct,
                    reason=reason,
                ),
            )
        )

    candidates.sort(key=lambda x: x[0], reverse=True)
    options: list[RecommendationOption] = []
    for idx, (_, rec) in enumerate(candidates, start=1):
        rec.rank = idx
        rec.tag = "推荐" if idx == 1 else ("稳妥" if rec.delta_pct >= 0 else "慎选")
        options.append(rec)

    summary = f"事件：{ev_zh} | 血量 {state.current_hp}/{state.max_hp} | 金币 {state.gold}G"
    return AnalysisResult(ScreenType.EVENT, "事件选择", base_pct, summary, options)
