"""Deck card selection recommender (Enchant / Upgrade / Transform / Remove / Duplicate)."""
from __future__ import annotations

import re
from itertools import combinations

from sts_assistant.data.zh_cn import get_card_info, get_potion_zh_and_score, get_v0114_card_rating
from sts_assistant.engine.draft import score_card_for_deck
from sts_assistant.engine.rest import _score_card_upgrade
from sts_assistant.engine.winrate import apply_winrate_delta, compute_baseline_winrate
from sts_assistant.models import AnalysisResult, Card, GameState, Potion, RecommendationOption, ScreenType


def _card_hits(c: Card) -> int:
    dv = c.dynamic_vars or {}
    for k in ("HitCount", "Repeat", "CalculatedHitCount", "Hits", "Times"):
        if k in dv:
            return max(1, int(dv[k]))
    return max(1, get_card_info(c.id, c.name, c.card_type, c.cost).hits)


def _card_quality_score(card: Card, state: GameState) -> float:
    """Unified card quality in roughly [0.5, 4.5], blending CARD_DB with v0.114.0 700-card ratings."""
    info = get_card_info(card.id, card.name, card.card_type, card.cost)
    base_q = info.act2 if state.act >= 2 else info.act1
    vr = get_v0114_card_rating(card.id)
    if vr is not None:
        # Map 0..5 rating -> 0.4..4.4 and blend with local act rating
        vr_scaled = 0.4 + vr * 0.8
        return 0.55 * base_q + 0.45 * vr_scaled
    return base_q


def _score_enchant_target(card: Card, ench_id: str, ench_amt: int, state: GameState) -> tuple[float, str]:
    """Score candidate card for all 22 STS2 v0.114.0 enchantments."""
    info = get_card_info(card.id, card.name, card.card_type, card.cost)
    ekey = re.sub(r"[^a-z0-9]", "", (ench_id or "").lower())
    is_starter = "starter" in info.tags or card.id.startswith("Strike") or card.id.startswith("Defend")
    is_trash = is_starter or card.card_type in ("CURSE", "STATUS") or card.id == "Sadness"
    is_atk = card.card_type == "ATTACK"
    is_skl = card.card_type == "SKILL"
    is_pwr = card.card_type == "POWER"
    is_aoe = card.aoe or info.aoe
    is_exhaust = card.exhausts or ("exhaust" in info.tags)
    is_ethereal = card.ethereal or ("ethereal" in info.tags)
    is_retain = "retain" in info.tags
    is_innate = "innate" in info.tags
    is_x = card.costs_x
    one_shot = is_pwr or is_exhaust
    hits = _card_hits(card)
    dv = card.dynamic_vars or {}
    dmg = int(dv.get("Damage", info.damage))
    blk = int(dv.get("Block", info.block))
    draw = int(dv.get("Cards", info.draw))
    amt = ench_amt if ench_amt > 0 else 4
    qual = _card_quality_score(card, state)
    has_pyramid = any(r.id.replace("'", "") == "Runic Pyramid" for r in state.relics)
    retain_covered = is_retain or has_pyramid
    hp_ratio = state.current_hp / max(1, state.max_hp)
    cheap_bonus = 0.65 if (card.cost == 0 and not is_x) else (0.30 if card.cost == 1 else -0.35)

    score = 1.0
    reasons: list[str] = []

    if ekey == "instinct":
        # Attack only: 2.0x damage, zero downside -> strongly favor highest dmg*hits non-starter attacks
        if not is_atk or dmg <= 0:
            score = -2.2
            reasons.append("非伤害攻击牌无法触发本能的2倍增伤")
        else:
            total_dmg = dmg * hits * (1.5 if is_aoe else 1.0)
            score = 0.8 + min(4.2, total_dmg * 0.11) + (0.3 if card.upgrades > 0 else 0.0)
            reasons.append(f"攻击伤害直接翻倍（{dmg}×{hits}→{dmg * 2}×{hits}，零负面代价）")
            if is_aoe:
                reasons.append("群体AOE翻倍清场能力质变")
            if is_starter:
                score -= 2.2
                reasons = ["初始基础打击后续会删，远不如给高伤核心攻击牌"]

    elif ekey == "corrupted":
        # Attack only: 1.5x damage, lose 2 HP on play -> favor high base-damage single-play attacks
        if not is_atk or dmg <= 0:
            score = -2.2
            reasons.append("非伤害攻击牌无法触发腐化增伤")
        else:
            total_dmg = dmg * hits
            extra_dmg = 0.5 * total_dmg * (1.5 if is_aoe else 1.0)
            score = 0.4 + min(3.8, extra_dmg * 0.16)
            if total_dmg <= 8 or (card.cost == 0 and total_dmg <= 10):
                score -= 1.6
                reasons.append("基础伤害偏低/高频打出，每次掉2血反而是负收益")
            else:
                reasons.append(f"1.5倍高基伤爆发（单次额外+{int(round(0.5 * total_dmg))}伤），掉2血性价比高")
            if hp_ratio < 0.45:
                score -= 0.45
            if is_starter:
                score -= 2.2
                reasons = ["初始基础牌掉2血仅多3伤，严禁浪费附魔"]

    elif ekey == "momentum":
        # Attack only: 0 bonus on first play, +Amount damage AFTER each play this combat
        if not is_atk or dmg <= 0 or is_exhaust:
            score = -2.0
            reasons.append("消耗牌或非攻击牌无法反复叠加动量增伤")
        else:
            eff_gain = amt * hits * (1.45 if is_aoe else 1.0)
            score = 0.7 + eff_gain * 0.18 + cheap_bonus * 1.4
            if card.cost <= 1:
                reasons.append(f"低费可反复打出，每打一次本战永久+{amt}伤滚雪球极强")
            else:
                score -= 0.55
                reasons.append("高费牌单场打出次数有限，动量叠层较慢")
            if draw > 0:
                score += 0.30
                reasons.append("自带过牌加速循环叠层")
            if is_starter:
                score -= 2.0
                reasons = ["初始基础牌后续要删，不建议浪费动量附魔"]

    elif ekey in ("vigorous", "sharp"):
        # Additive damage enchantment: Sharp = permanent every play; Vigorous = first play each combat
        if not is_atk or dmg <= 0:
            score = -2.0
            reasons.append("非攻击牌无法吃到额外攻击伤害加成")
        else:
            eff_gain = amt * hits * (1.65 if is_aoe else 1.0)
            score = 0.6 + eff_gain * 0.22
            if hits >= 2:
                reasons.append(f"{hits}段攻击每段吃满+{amt}伤（共+{amt * hits}）")
            if is_aoe:
                reasons.append(f"群体AOE全员+{amt}伤，清场效率暴涨")
            if ekey == "sharp":
                if is_exhaust:
                    score -= 0.65
                    reasons.append("消耗牌每战只触发一次，略浪费永久锋利")
                score += cheap_bonus
                if card.cost == 0:
                    reasons.append("0费高频反复触发")
            else:  # vigorous (once per combat -> innate/frontload/exhaust all great)
                if is_innate:
                    score += 0.45
                    reasons.append("固有开局即触发高额首击爆发")
                if card.cost <= 1:
                    score += 0.25
            if draw > 0:
                score += 0.25
                reasons.append("自带过牌周转快")
            if "vulnerable" in info.tags or info.vulnerable > 0:
                score += 0.20
            if is_starter:
                score -= 2.2
                reasons = ["初始基础牌后续大概率删除，不建议浪费永久附魔"]

    elif ekey == "tezcatarasember":
        # Cost -> 0, +3 attack dmg, adds ETERNAL (unremovable!)
        if is_trash:
            score = -2.5
            reasons.append("会附加[永恒]导致无法删除！绝不能给初始基础/废牌")
        elif is_x:
            score = -1.5
            reasons.append("X费牌无法享受降为0费的收益")
        else:
            cost_save = max(0, card.cost) * 1.25
            dmg_gain = (3 * hits * (1.5 if is_aoe else 1.0)) * 0.14 if is_atk else 0.0
            score = 0.5 + cost_save + dmg_gain + qual * 0.35
            if card.cost >= 2:
                reasons.append(f"{card.cost}费直降0费质变，且核心牌附带永恒无负面影响")
            elif card.cost == 1:
                reasons.append("1费变0费免费白嫖节奏")
            else:
                score -= 0.9
                reasons.append("原本就是0费牌，浪费了核心降费效果")
            if is_atk:
                reasons.append("同时白嫖每段+3伤")

    elif ekey == "slumberingessence":
        # If still in hand at end of turn, -1 cost until played
        if is_x or card.cost == 0:
            score = -1.8
            reasons.append("0费或X费牌完全无法触发沉睡减费")
        else:
            hold_mult = 1.35 if retain_covered else 1.0
            score = (0.3 + card.cost * 1.05 + qual * 0.35) * hold_mult
            if card.cost >= 2:
                reasons.append(
                    "高费牌配合保留/金字塔稳吃每回合减1费，收益极高"
                    if retain_covered
                    else f"{card.cost}费高费牌卡手时自动降费，极大缓解费用压力"
                )
            else:
                score -= 0.4
                reasons.append("1费牌减费上限不如2~3费高费核心牌")
            if is_trash:
                score -= 2.2
                reasons = ["基础废牌不值得浪费减费附魔"]

    elif ekey == "slither":
        # Randomize cost 0..3 when drawn (E[cost]=1.5): great on 2-3 cost, bad on 0-1 cost
        if is_x:
            score = -1.5
            reasons.append("X费牌不受蛇行随机费用增益")
        elif card.cost >= 3:
            score = 3.8 + qual * 0.25
            reasons.append("3费牌蛇行平均直降1.5费，上限极高")
        elif card.cost == 2:
            score = 2.6 + qual * 0.20
            reasons.append("2费牌蛇行平均降费，高收益")
        elif card.cost == 1:
            score = 0.2
            reasons.append("1费牌蛇行反而可能变2~3费，容易卡手")
        else:
            score = -1.5
            reasons.append("0费牌附魔蛇行纯负收益！")
        if is_trash:
            score -= 1.5

    elif ekey == "imbued":
        # Skill only: auto-played FREE at start of Turn 1
        if not is_skl or is_x:
            score = -2.2
            reasons.append("仅技能牌能触发灌注的开局免费自动打出")
        else:
            score = 1.0 + max(0, card.cost) * 1.15 + qual * 0.55
            if is_innate:
                score -= 0.45
            if card.cost >= 2:
                reasons.append(f"第1回合开局0费白嫖{card.cost}费高价值技能，节奏直接起飞")
            else:
                reasons.append("第1回合开局免费自动触发核心技能，省费又滤抽")
            if is_trash:
                score -= 2.3
                reasons = ["基础防御开局自动打收益远不如核心功能技能"]

    elif ekey == "soulspower":
        # Exhaust cards only: removes Exhaust keyword
        if not is_exhaust:
            score = -2.5
            reasons.append("该牌本身不带消耗词条，附魔灵魂之力完全无效")
        elif is_trash:
            score = -1.8
            reasons.append("废牌移除消耗反而会污染牌库循环")
        else:
            score = 1.4 + qual * 0.85 + max(0.0, cheap_bonus)
            if card.id in ("Offering", "Impervious", "Adrenaline", "Seek", "Alchemize", "Molten Fist", "Vault", "Reaper"):
                score += 1.0
                reasons.append("顶级消耗核心移除消耗后可每轮反复白嫖，直接质变！")
            else:
                reasons.append("移除消耗让强力单卡可在长战中多次重复使用")

    elif ekey == "steady":
        # Adds Retain keyword -> WASTED if player already has Runic Pyramid or Retain or Ethereal!
        if has_pyramid:
            score = -1.6 + qual * 0.15
            reasons.append("已持有符文金字塔全手牌自动保留，沉稳附魔基本浪费")
        elif is_retain:
            score = -2.0
            reasons.append("该牌自带保留词条，附魔沉稳完全重复浪费")
        elif is_ethereal:
            score = -2.0
            reasons.append("虚无牌留在手牌依然会消耗，与保留严重冲突")
        else:
            score = 1.0 + qual * 0.55 + (0.65 if blk > 0 else 0.0) + (0.45 if card.cost >= 2 or is_aoe else 0.0)
            reasons.append("赋予保留可精准留到高伤/斩杀回合打出，极大提高容错")
            if is_trash:
                score -= 2.2
                reasons = ["基础牌留手反而占手牌上限，不建议附魔"]

    elif ekey == "royallyapproved":
        # Attack/Skill only: adds Innate + Retain
        if is_innate and retain_covered:
            score = -2.0
            reasons.append("已同时具备固有与保留/金字塔，附魔完全浪费")
        else:
            score = 1.2 + qual * 0.65 + (0.55 if draw > 0 or is_aoe or card.cost == 0 else 0.0)
            if has_pyramid or is_retain:
                score -= 0.55
                reasons.append("主要吃[固有]起手必抓收益（保留部分与金字塔/自带保留重叠）")
            elif is_innate:
                score -= 0.55
                reasons.append("主要吃[保留]收益（固有部分已自带）")
            else:
                reasons.append("固有+保留双词条拉满，保证起手摸到且随时择机打出")
            if is_trash:
                score -= 2.4
                reasons = ["绝不要给基础牌加固有，会严重污染第1回合起手！"]

    elif ekey == "perfectfit":
        # Whenever shuffled into draw pile, placed on top -> best on repeatable high-value staple
        if one_shot:
            score = -2.0
            reasons.append("能力牌/消耗牌不会洗回抽牌堆，完美契合完全无法触发")
        elif is_trash:
            score = -2.4
            reasons.append("绝不要让基础/废牌每次洗牌都置顶卡手！")
        else:
            score = 1.2 + qual * 0.85 + (0.45 if draw > 0 else 0.0) + (0.25 if card.upgrades > 0 else 0.0)
            reasons.append("每次洗牌必定置顶，把卡组最核心的可循环单卡稳定送回手中")

    elif ekey == "inky":
        # OnPlay: applies 1 Weak to AllEnemies (if AOE) else target -> huge on AOE / cheap targeted attacks
        if not is_aoe and not card.has_target and not is_atk:
            score = -2.0
            reasons.append("非指向敌人的牌无法触发墨染的虚弱减伤")
        else:
            score = 1.1 + (1.55 if is_aoe else 0.45) + cheap_bonus
            if is_aoe:
                reasons.append("群体AOE全员挂虚弱，攻防一体收益拉满")
            else:
                reasons.append("低费高频顺手挂虚弱，稳定减免敌人25%伤害")
            if one_shot:
                score -= 0.6
            if is_trash:
                score -= 1.8
                reasons = ["初始基础牌后续会删，优先给核心AOE或低费攻击牌"]

    elif ekey == "sown":
        # First play each combat: +Amount Energy
        score = 1.6 + qual * 0.45 + cheap_bonus + (0.45 if is_innate else 0.0)
        reasons.append(f"每战首次打出直接回+{amt}费，优先给必打的起手/低费核心牌")
        if is_trash:
            score -= 2.2
            reasons = ["基础牌后续要删，不建议浪费播种回费附魔"]

    elif ekey == "swift":
        # First play each combat: draw +Amount cards
        score = 1.6 + qual * 0.45 + cheap_bonus + (0.45 if is_innate else 0.0)
        reasons.append(f"每战首次打出额外抽{amt}张牌，优先给低费/起手必打核心牌")
        if is_trash:
            score -= 2.0
            reasons = ["基础牌后续要删，不建议浪费迅捷附魔"]

    elif ekey == "glam":
        # Replay +1 once per combat: huge on high-impact / high-cost non-starter cards
        score = 1.2 + qual * 0.72 + (card.cost * 0.48 if card.cost >= 1 and not is_x else 0.15)
        if hits >= 2 or is_aoe or draw > 0 or info.energy_gain > 0:
            score += 0.55
        reasons.append("每战首次打出免费重放一次，高费/高质核心牌收益翻倍")
        if is_trash:
            score -= 2.4
            reasons = ["初始基础牌重放收益远低于核心卡"]

    elif ekey == "spiral":
        # Basic Strike/Defend only: permanent Replay +1
        score = 1.6 + (0.95 if card.upgrades > 0 else 0.0)
        if card.id.startswith("Defend"):
            score += 0.25
            reasons.append("基础防御永久重放+1，单卡即可提供双倍稳定格挡")
        else:
            reasons.append("基础牌永久重放+1，优先给已升级的基础牌收益最高")

    elif ekey == "goopy":
        # Defend-tag only: adds Exhaust + perm +1 Block each time played
        score = 1.5 + (0.85 if card.upgrades > 0 else 0.0)
        reasons.append("黏液防御每打出一次永久+1格挡且可消耗压缩牌库，优先选已升级防御")

    elif ekey == "clone":
        # Unlocks Rest Site Clone duplicating all Clone-enchanted cards
        if is_trash:
            score = -2.4
            reasons.append("基础/废牌绝不能复制，会稀释牌库")
        else:
            score = 1.2 + qual * 0.90 + (0.75 if card.upgrades > 0 else 0.0)
            reasons.append("后续火堆可直接复制该牌，务必给全牌组最强/已升级核心牌")

    elif ekey == "adroit":
        # OnPlay: gain +Amount Block (repeatable, scales with Dex/Frail)
        score = 1.6 + qual * 0.35 + cheap_bonus * 1.2 + (0.35 if blk > 0 else 0.0)
        if one_shot:
            score -= 0.75
        reasons.append(f"每次打出附带+{amt}格挡，低费高频可循环核心牌收益最高")
        if is_trash:
            score -= 1.9
            reasons = ["初始基础牌不建议浪费永久格挡附魔"]

    elif ekey == "nimble":
        # GainsBlock only: +Amount Block permanently
        if blk <= 0 and "block" not in info.tags:
            score = -2.0
            reasons.append("非格挡牌无法触发灵巧永久增防")
        else:
            score = 1.6 + qual * 0.35 + cheap_bonus * 1.2 + (0.30 if card.upgrades > 0 else 0.0)
            if one_shot:
                score -= 0.7
            reasons.append(f"永久+{amt}格挡，优先给低费反复打出的主力防御技能")
            if is_trash:
                score -= 1.8
                reasons = ["初始防御后续会删，优先给主力非基础格挡牌"]

    else:
        score = 1.2 + qual * 0.55 + (0.4 if hits >= 2 or is_aoe else 0.0)
        reasons.append("核心主力牌附魔利用率最高")
        if is_trash:
            score -= 2.0
            reasons = ["初始基础牌不建议浪费附魔"]

    if card.enchantment:
        score -= 1.0
        reasons.append("已有附魔，优先给未附魔核心牌")

    return score, "；".join(reasons[:2]) if reasons else "当前牌组附魔收益最高目标"


def _score_remove_or_transform(card: Card, mode: str, state: GameState) -> tuple[float, str]:
    info = get_card_info(card.id, card.name, card.card_type, card.cost)
    if card.eternal or "unremovable" in info.tags:
        return (-99.0, "永恒卡牌无法从牌组移除")
    if card.card_type == "CURSE" or "curse" in info.tags:
        if "temporary_curse" in info.tags:
            return (-2.0, "该诅咒会自动消失，无需浪费移除机会")
        return (4.2, "优先清理永久诅咒，消除手牌污染")
    if card.id.startswith("Strike"):
        strikes = sum(1 for c in state.deck if c.id.startswith("Strike"))
        attacks = sum(1 for c in state.deck if c.card_type == "ATTACK")
        sc = 2.9 if attacks > strikes + 1 else 2.1
        verb = "移除" if mode == "REMOVE" else "变化"
        return (sc, f"优先{verb}初始打击，稳定提升抽到核心牌的概率")
    if card.id.startswith("Defend"):
        verb = "移除" if mode == "REMOVE" else "变化"
        return (2.4, f"{verb}初始防御，精简卡组厚度")
    base_q = _card_quality_score(card, state)
    sc = max(-1.5, 1.45 - base_q * 0.7)
    if card.upgrades > 0:
        sc -= 0.7
    return (sc, "单卡质量偏低，适合替换" if sc > 0.5 else "核心/高质单卡，不建议删变")


def _score_debuff_choice(card: Card, state: GameState) -> tuple[float, str]:
    """Score forced negative status/debuff choices (e.g. Knowledge Demon): higher = less harmful."""
    cid = card.id
    relic_ids = {r.id for r in state.relics}
    deck_ids = [c.id for c in state.deck]
    hp_ratio = state.current_hp / max(1, state.max_hp)
    active_plating = state.combat.player_powers.get("Plating", 0) if state.combat else 0
    has_stone_armor = "Stone Armor" in deck_ids
    has_pyramid = "Runic Pyramid" in relic_ids
    strong_draw = sum(1 for c in state.deck if c.id in ("Offering", "Battle Trance", "Acrobatics", "Adrenaline"))

    if cid == "Disintegration":
        sc = -2.2
        if active_plating >= 4 or has_stone_armor:
            sc += 1.45
            return (sc, "回合末6伤可被镀层/格挡抵消，不影响过牌与爆发节奏（两害取其轻）")
        if hp_ratio < 0.35:
            sc -= 1.2
            return (sc, "当前血量偏低且缺镀层，每回合末6伤续航压力极大")
        return (sc, "每回合末承受6点可格挡伤害，换取正常抽牌节奏")

    if cid == "Mind Rot":
        sc = -2.4
        if has_pyramid or strong_draw >= 2:
            sc += 0.75
            return (sc, "每回合少抽1张牌（虽有金字塔/大过牌缓冲，但仍会拖慢找核心爆发的速度）")
        return (sc, "每回合少抽1张牌，会明显卡手并拉长Boss战回合数")

    if cid == "Sloth":
        low_cost = sum(1 for c in state.deck if 0 <= c.cost <= 1)
        if low_cost >= len(state.deck) * 0.65:
            return (-3.1, "卡组低费/连招多，每回合限出3张牌会严重锁死展开")
        return (-1.5, "卡组高费为主，每回合限3张牌的负面影响较小")

    return (-2.3, "负面状态，按当前构筑两害取其轻")


def _potion_act_value(p: Potion, state: GameState) -> tuple[str, float]:
    zh, base = get_potion_zh_and_score(p.id, p.name)
    # Act 1 frontload damage potions (Fire/Explosive) are huge for Act 1 Elites
    if state.act == 1 and p.id in ("Fire Potion", "Explosive Potion"):
        base += 0.55
    if state.character == "DEFECT" and "Focus" in p.id:
        base += 0.45
    return (p.name or zh, base)


def _recommend_potion_reward(state: GameState, base_pct: float) -> AnalysisResult:
    ds = state.deck_select
    assert ds is not None
    max_slots = max(1, ds.max_potion_slots)
    held = [p for p in state.potions if p.id]
    offered = list(ds.potions)
    if not offered:
        return AnalysisResult(ScreenType.DECK_SELECT, "药水拿取选择", base_pct, "未检测到待选药水", [])

    held_scored = [("held", i, *_potion_act_value(p, state)) for i, p in enumerate(held)]
    off_scored = [("offer", i, *_potion_act_value(p, state)) for i, p in enumerate(offered)]
    pool = held_scored + off_scored
    cur_total = sum(x[3] for x in held_scored)

    # Enumerate all combinations of size == min(max_slots, len(pool))
    target_k = min(max_slots, len(pool))
    seen_layouts: dict[tuple[str, ...], tuple[float, list, list]] = {}
    for comb in combinations(pool, target_k):
        kept_held = [x for x in comb if x[0] == "held"]
        taken_off = [x for x in comb if x[0] == "offer"]
        discarded = [x for x in held_scored if x not in kept_held]
        tot = sum(x[3] for x in comb)
        layout_key = tuple(sorted(x[2] for x in comb))
        if layout_key not in seen_layouts or tot > seen_layouts[layout_key][0]:
            seen_layouts[layout_key] = (tot, taken_off, discarded)

    ranked = sorted(seen_layouts.values(), key=lambda x: x[0], reverse=True)
    options: list[RecommendationOption] = []
    for idx, (tot, taken_off, discarded) in enumerate(ranked[:4], start=1):
        delta_val = tot - cur_total
        win_pct, delta_pct = apply_winrate_delta(base_pct, delta_val * 0.55, sensitivity=0.22)
        if not taken_off:
            title = "跳过（保留现有药水）"
            reason = "现有药水组合已优于掉落药水，直接跳过"
        elif not discarded:
            names = " + ".join(x[2] for x in taken_off)
            title = f"拿取：{names}"
            reason = f"直接填入空位，组合总强度 {tot:.1f}（无需丢弃旧药水）"
        else:
            disc_names = "、".join(x[2] for x in discarded)
            take_names = " + ".join(x[2] for x in taken_off)
            title = f"丢弃[{disc_names}] → 拿取[{take_names}]"
            reason = f"替换后药水组合总强度 {tot:.1f}（比保留旧药水提升 +{delta_val:.1f}）"
        sub = "最终药水栏：" + " + ".join(
            [x[2] for x in held_scored if x not in discarded] + [x[2] for x in taken_off]
        )
        tag = "最优" if idx == 1 else ("次选" if idx == 2 else "备选")
        options.append(
            RecommendationOption(
                rank=idx,
                title=title,
                subtitle=sub,
                winrate_pct=win_pct,
                delta_pct=delta_pct,
                reason=reason,
                tag=tag,
            )
        )

    held_txt = "、".join(x[2] for x in held_scored) if held_scored else "空"
    summary = f"药水栏 {len(held)}/{max_slots}（现有：{held_txt}）· 待选 {len(offered)} 瓶"
    return AnalysisResult(ScreenType.DECK_SELECT, "药水拿取选择", base_pct, summary, options)


def recommend_deck_select(state: GameState) -> AnalysisResult:
    """Recommend best card(s) or potion swap on selection screens."""
    base_pct, prof = compute_baseline_winrate(state)
    ds = state.deck_select
    if ds is None:
        return AnalysisResult(ScreenType.DECK_SELECT, "牌组选牌", base_pct, "未检测到待选项目", [])

    mode = ds.mode.upper()
    if mode == "POTION_REWARD":
        return _recommend_potion_reward(state, base_pct)
    if not ds.cards:
        return AnalysisResult(ScreenType.DECK_SELECT, "牌组选牌", base_pct, "未检测到待选卡牌", [])
    mode_titles = {
        "ENCHANT": f"附魔选牌·{ds.enchantment_name or ds.enchantment_id}{ds.enchantment_amount or ''}".rstrip(),
        "UPGRADE": "升级选牌",
        "TRANSFORM": "变化选牌",
        "REMOVE": "删牌选择",
        "DUPLICATE": "复制选牌",
        "CHOOSE_DEBUFF": "负面二选一 (两害取其轻)",
        "CHOOSE_CARD": "战斗选牌",
        "ADD_CARD": "自选卡牌加入牌组",
    }
    title_zh = mode_titles.get(mode, "牌组选牌")

    # Deduplicate identical cards (same id, upgrades, enchantment) so we show 4 distinct choices
    best_by_card: dict[tuple[str, int, str], tuple[float, Card, str]] = {}
    for c in ds.cards:
        key = (c.id, c.upgrades, c.enchantment)
        if mode == "ENCHANT":
            sc, reason = _score_enchant_target(c, ds.enchantment_id, ds.enchantment_amount, state)
        elif mode == "UPGRADE":
            sc, reason = _score_card_upgrade(c, state)
        elif mode in ("REMOVE", "TRANSFORM"):
            sc, reason = _score_remove_or_transform(c, mode, state)
        elif mode == "CHOOSE_DEBUFF":
            sc, reason = _score_debuff_choice(c, state)
        elif mode == "ADD_CARD":
            sc, rlist = score_card_for_deck(c, state, prof)
            reason = "；".join(rlist[:2]) if rlist else "契合当前牌组构筑，优先拿取"
        elif mode == "CHOOSE_CARD":
            info = get_card_info(c.id, c.name, c.card_type, c.cost)
            base_q = info.act2 if state.act >= 2 else info.act1
            sc = base_q + (0.5 if c.cost == 0 else 0.0) + (0.4 if c.upgrades > 0 else 0.0)
            reason = "本场战斗即时收益最高的候选牌"
        else:  # DUPLICATE
            info = get_card_info(c.id, c.name, c.card_type, c.cost)
            base_q = info.act2 if state.act >= 2 else info.act1
            sc = base_q + (0.65 if c.upgrades > 0 else 0.0) + (0.5 if c.enchantment else 0.0)
            reason = "卡组核心高质单卡，复制收益最大" if sc >= 2.2 else "收益一般"
        if key not in best_by_card or sc > best_by_card[key][0]:
            best_by_card[key] = (sc, c, reason)

    ranked = sorted(best_by_card.values(), key=lambda x: x[0], reverse=True)
    ref_sc = ranked[min(len(ranked) - 1, 2)][0] if len(ranked) > 1 else 0.0

    options: list[RecommendationOption] = []
    for idx, (sc, card, reason) in enumerate(ranked[:4], start=1):
        info = get_card_info(card.id, card.name, card.card_type, card.cost)
        cname = f"{info.zh_name}+" if card.upgrades > 0 else info.zh_name
        if card.enchantment:
            cname = f"{cname}[{card.enchantment}]"
        if mode == "CHOOSE_DEBUFF":
            win_pct, delta_pct = apply_winrate_delta(base_pct, sc, sensitivity=0.18)
            sub = "状态牌 · 两害取其轻"
            tag = "推荐承受" if idx == 1 else "尽量避开"
        else:
            win_pct, delta_pct = apply_winrate_delta(base_pct, sc - ref_sc * 0.45, sensitivity=0.18)
            sub_parts = [f"{card.cost}费"]
            dv = card.dynamic_vars or {}
            if "Damage" in dv or info.damage > 0:
                d = int(dv.get("Damage", info.damage))
                h = _card_hits(card)
                sub_parts.append(f"{d}×{h}伤" if h > 1 else f"{d}伤")
            if card.aoe or info.aoe:
                sub_parts.append("群体AOE")
            if "Block" in dv or info.block > 0:
                sub_parts.append(f"{int(dv.get('Block', info.block))}格挡")
            sub = " · ".join(sub_parts)
            tag = "首选" if idx == 1 else ("次选" if idx == 2 else "备选")
        options.append(
            RecommendationOption(
                rank=idx,
                title=cname,
                subtitle=sub,
                winrate_pct=win_pct,
                delta_pct=delta_pct,
                reason=reason,
                tag=tag,
            )
        )

    summary_head = ds.prompt or title_zh
    if mode == "ENCHANT" and (ds.enchantment_name or ds.enchantment_id):
        amt_txt = f" {ds.enchantment_amount}" if ds.enchantment_amount > 0 else ""
        summary = f"附魔：{ds.enchantment_name or ds.enchantment_id}{amt_txt} | 候选 {len(ds.cards)} 张牌"
    else:
        summary = f"{summary_head} | 候选 {len(ds.cards)} 张牌"
    return AnalysisResult(ScreenType.DECK_SELECT, title_zh, base_pct, summary, options)
