"""Combat play recommender for Slay the Spire 2 (cards + potions + Osty/Doom/Stars)."""
from __future__ import annotations

from dataclasses import dataclass, field

from sts_assistant.data.zh_cn import (
    END_TURN_DAMAGE_CARDS,
    META_OR_HEAL_CARDS,
    MONSTER_PRIORITY,
    UNSAFE_ENEMY_POWERS,
    UNSAFE_PLAYER_POWERS,
    get_card_info,
    get_monster_zh,
    get_potion_combat_effect,
)
from sts_assistant.engine.winrate import apply_winrate_delta, compute_baseline_winrate
from sts_assistant.models import (
    AnalysisResult,
    Card,
    CombatState,
    GameState,
    Potion,
    RecommendationOption,
    ScreenType,
)


@dataclass
class _SimMonster:
    idx: int
    name: str
    hp: int
    max_hp: int
    block: int
    base_dmg: int
    hits: int
    strength: int
    vulnerable: int
    weak: int
    doom: int
    is_gone: bool
    enrage: int = 0
    hard_to_kill: int = 0
    priority: float = 1.0
    poison: int = 0
    artifact: int = 0
    buffer: int = 0
    intangible: int = 0
    thorns: int = 0
    has_unsafe_power: bool = False


@dataclass
class _SimState:
    energy: int
    stars: int
    osty_hp: int
    forge_bonus: int
    player_block: int
    plating: int
    strength: int
    dexterity: int
    frail: int
    weak: int
    vulnerable: int
    intangible: int
    stance: str
    hand: list[int]
    potions: list[int]
    monsters: list[_SimMonster]
    shrink: int = 0
    actions: list[str] = field(default_factory=list)
    extra_draw: int = 0
    poison_applied: int = 0
    doom_applied: int = 0
    heal_gained: int = 0
    scaling_score: float = 0.0
    potion_cost_penalty: float = 0.0
    cards_remaining: int | None = None
    no_block: bool = False
    no_draw: bool = False
    no_attacks: bool = False
    smoggy: bool = False
    skills_played: int = 0
    nunchaku_count: int = -1
    pen_nib_count: int = -1
    disintegration: int = 0
    self_hp_loss: int = 0
    thorns_dmg: int = 0
    meta_bonus: float = 0.0
    has_unsafe_player_power: bool = False


def _card_display(c: Card) -> str:
    info = get_card_info(c.id, c.name, c.card_type, c.cost)
    name = f"{info.zh_name}+" if c.upgrades > 0 else info.zh_name
    return f"{name}[{c.enchantment}]" if c.enchantment else name


def _calc_damage(
    base_dmg: int,
    strength: int,
    player_weak: int,
    target_vuln: int,
    stance: str,
    has_phrog: bool,
    player_shrink: int = 0,
) -> int:
    dmg = float(base_dmg + strength)
    if stance == "Wrath":
        dmg *= 2.0
    elif stance == "Divinity":
        dmg *= 3.0
    if player_weak > 0:
        dmg *= 0.75
    if player_shrink != 0:
        dmg *= 0.70
    if target_vuln > 0:
        dmg *= 1.75 if has_phrog else 1.5
    return max(0, int(dmg))


def _calc_block(base_blk: int, dexterity: int, player_frail: int) -> int:
    blk = float(base_blk + dexterity)
    if player_frail > 0:
        blk *= 0.75
    return max(0, int(blk))


def _apply_damage_to_monster(m: _SimMonster, dmg: int) -> bool:
    """Apply a single hit of damage to monster `m`. Returns True if this hit killed `m`."""
    if m.is_gone or dmg <= 0:
        return False
    if m.buffer > 0:
        m.buffer -= 1
        return False
    absorbed = min(m.block, dmg)
    m.block -= absorbed
    rem = dmg - absorbed
    if m.intangible > 0:
        rem = min(rem, 1)
    if m.hard_to_kill > 0:
        rem = min(rem, m.hard_to_kill)
    m.hp = max(0, m.hp - rem)
    if m.hp == 0:
        m.is_gone = True
        return True
    return False


def _apply_debuff_to_monster(m: _SimMonster, attr: str, amount: int) -> bool:
    """Apply a negative debuff to `m`, respecting Artifact stacks. Returns True if debuff landed."""
    if m.is_gone or amount <= 0:
        return False
    if m.artifact > 0:
        m.artifact -= 1
        return False
    setattr(m, attr, getattr(m, attr) + amount)
    return True


def _calc_monster_hit_damage(
    base_dmg: int, m_strength: int, m_weak: int, player_vuln: int, has_krane: bool
) -> int:
    if base_dmg <= 0:
        return 0
    dmg = float(max(0, base_dmg + m_strength))
    if m_weak > 0:
        dmg *= 0.6 if has_krane else 0.75
    if player_vuln > 0:
        dmg *= 1.5
    return max(0, int(dmg))


def _format_intent(m: Monster, player_vuln: int = 0, has_krane: bool = False) -> str:
    """Format a monster's intent concisely in Chinese with adjusted attack damage."""
    m_str = m.powers.get("Strength", 0)
    m_weak = m.powers.get("Weakened", m.powers.get("Weak", 0))
    dmg = _calc_monster_hit_damage(m.move_base_damage, m_str, m_weak, player_vuln, has_krane)
    hits = max(1, m.move_hits)
    parts: list[str] = []
    if "ATTACK" in m.intent or dmg > 0:
        parts.append(f"打{dmg}×{hits}" if hits > 1 else f"打{dmg}")
    mapping = {
        "BUFF": "强化",
        "DEBUFF": "减益",
        "STATUS": "塞牌",
        "DEFEND": "格挡",
        "HEAL": "回血",
        "SUMMON": "召唤",
        "SLEEP": "沉睡",
        "STUN": "眩晕",
        "ESCAPE": "逃跑",
    }
    for tok in m.intent.split("+"):
        tok = tok.strip().upper()
        if tok in mapping and mapping[tok] not in parts:
            parts.append(mapping[tok])
    return "+".join(parts) if parts else "未知"


def _eval_sim_state(
    s: _SimState,
    current_hp: int,
    max_hp: int,
    has_krane: bool,
    has_orichalcum: bool = False,
    has_pyramid: bool = False,
    hand_cards: list[Card] | None = None,
) -> tuple[float, int, int, int, bool]:
    """Return (utility_score, player_hp_loss, total_enemy_hp_left, doom_executes, poison_lethal)."""
    raw_incoming = 0
    total_enemy_hp = 0
    weighted_enemy_hp = 0.0
    focus_bonus = 0.0
    alive_count = 0
    killed_count = 0
    killed_priority_bonus = 0.0
    doom_executes = 0
    doom_progress = 0.0
    poison_kills = 0

    for m in s.monsters:
        if m.is_gone:
            killed_count += 1
            killed_priority_bonus += 1.65 * m.priority
            continue
        alive_count += 1
        total_enemy_hp += m.hp
        weighted_enemy_hp += m.hp * m.priority
        dmg_frac = max(0.0, min(1.0, (m.max_hp - m.hp) / max(1, m.max_hp)))
        focus_bonus += m.priority * (dmg_frac ** 1.35) * 0.30
        if m.poison >= m.hp and not m.has_unsafe_power and m.buffer == 0 and m.intangible == 0:
            poison_kills += 1
        if m.base_dmg > 0:
            if s.intangible > 0:
                inc = max(1, m.hits)
            else:
                per_hit = _calc_monster_hit_damage(m.base_dmg, m.strength, m.weak, s.vulnerable, has_krane)
                inc = per_hit * max(1, m.hits)
        else:
            inc = 0
        raw_incoming += inc
        if m.doom > 0:
            if m.doom >= m.hp:
                doom_executes += 1
            else:
                doom_progress += m.doom * 0.05 * m.priority

    # Check end-of-turn damage cards still sitting in hand (Burn, Decay, Regret, Wither, etc.)
    eot_card_blockable = 0
    eot_card_hp_loss = 0
    has_eot_dmg_card = False
    if hand_cards:
        for idx in s.hand:
            hc = hand_cards[idx]
            if hc.id in END_TURN_DAMAGE_CARDS:
                has_eot_dmg_card = True
                if hc.id == "Burn":
                    eot_card_blockable += 4 if hc.upgrades > 0 else 2
                elif hc.id == "Decay":
                    eot_card_blockable += 2
                elif hc.id == "Regret":
                    eot_card_hp_loss += len(s.hand)
                else:
                    eot_card_blockable += 2

    if s.stance == "Wrath" and s.intangible == 0:
        raw_incoming *= 2

    # Instant heal on player turn happens BEFORE enemies attack, so it is capped by missing HP!
    actual_heal = min(s.heal_gained, max(0, max_hp - current_hp))
    hp_after_heal = current_hp + actual_heal

    # Guaranteed safe Poison lethal (SpireAdvisor UXGuard rule):
    # Poison ticks at START of enemy turn BEFORE enemies attack!
    safe_poison_lethal = (
        alive_count > 0
        and poison_kills == alive_count
        and not s.has_unsafe_player_power
        and not has_eot_dmg_card
    )
    if safe_poison_lethal:
        unblocked_self = max(0, s.thorns_dmg - s.player_block)
        p_hp_loss = unblocked_self + s.self_hp_loss
        if p_hp_loss < hp_after_heal:
            return (
                1.92 + s.meta_bonus + s.scaling_score * 0.10 - s.potion_cost_penalty * 1.85 - (p_hp_loss / max(1, max_hp)) * 12.0,
                p_hp_loss,
                0,
                0,
                True,
            )

    raw_incoming += s.disintegration + s.thorns_dmg + eot_card_blockable
    eot_block = s.plating + (6 if has_orichalcum and s.player_block == 0 else 0)
    unblocked = max(0, raw_incoming - (s.player_block + eot_block))
    osty_soaked = min(s.osty_hp, unblocked)
    hp_loss = max(0, unblocked - osty_soaked) + s.self_hp_loss + eot_card_hp_loss

    if hp_loss >= hp_after_heal:
        return (-12.0 - (hp_loss - hp_after_heal) * 0.2 - s.potion_cost_penalty, hp_loss, total_enemy_hp, doom_executes, False)

    if alive_count == 0:
        unblocked_self = max(0, s.thorns_dmg - s.player_block)
        lethal_hp_loss = unblocked_self + s.self_hp_loss
        # Reward lethal (+meta-scaling kills like Feed/Hand of Greed/Alchemize), avoid wasting potions on trivial turns
        return (
            1.95 + s.meta_bonus + s.scaling_score * 0.15 - s.potion_cost_penalty * 1.85 - (lethal_hp_loss / max(1, max_hp)) * 12.0,
            lethal_hp_loss,
            0,
            doom_executes,
            False,
        )

    if alive_count == doom_executes:
        hp_pen = ((hp_loss - actual_heal) / max(1, max_hp)) * 16.0
        return (1.75 + s.meta_bonus - hp_pen + s.scaling_score * 0.15 - s.potion_cost_penalty * 1.6, hp_loss, total_enemy_hp, doom_executes, False)

    # Concave HP utility: losing HP at near-full health is much cheaper than at low health
    # (prevents burning Blood/Block potions at 81/85 HP while still strongly protecting low HP).
    hp_start_ratio = min(1.0, max(0.0, current_hp / max(1, max_hp)))
    hp_end_ratio = min(1.0, max(0.0, (hp_after_heal - hp_loss) / max(1, max_hp)))
    hp_penalty = 15.0 * (((1.0 - hp_end_ratio) ** 1.75) - ((1.0 - hp_start_ratio) ** 1.75))
    osty_penalty = (osty_soaked / max(1, max_hp)) * 2.5
    vuln_bonus = sum(min(8, m.vulnerable) * 0.12 * m.priority for m in s.monsters if not m.is_gone)
    dmg_progress = (
        -weighted_enemy_hp * 0.045
        + focus_bonus
        + s.poison_applied * 0.16
        + poison_kills * 1.35
        + doom_executes * 2.4
        + doom_progress
        + killed_priority_bonus
        + vuln_bonus
    )
    star_bonus = s.stars * 0.22
    if s.cards_remaining is not None and s.cards_remaining <= 0:
        draw_bonus = 0.0
    elif s.energy <= 0:
        # At 0 energy, extra draw has very little immediate value (and with Runic Pyramid it clogs next turn's hand!)
        projected_hand = len(s.hand) + s.extra_draw
        if has_pyramid:
            draw_bonus = -0.25 * s.extra_draw if projected_hand >= 9 else 0.03 * s.extra_draw
        else:
            draw_bonus = 0.06 * s.extra_draw
    else:
        draw_bonus = s.extra_draw * 0.35
    # Penalize playing a card that produces zero useful effect (e.g. second Battle Trance under NoDraw)
    wasted_draw_pen = 0.15 if (s.no_draw and s.energy <= 0 and has_pyramid) else 0.0
    # Scaling matters much less when the remaining enemy is almost dead
    scaling_weight = 0.45 if total_enemy_hp >= 30 else (0.18 if total_enemy_hp >= 15 else 0.05)
    score = (
        -hp_penalty
        - osty_penalty
        + dmg_progress
        + s.meta_bonus
        + s.scaling_score * scaling_weight
        + draw_bonus
        + star_bonus
        - s.potion_cost_penalty
        - wasted_draw_pen
    )
    return (score, hp_loss, total_enemy_hp, doom_executes, False)


def _clone_state(s: _SimState) -> _SimState:
    return _SimState(
        energy=s.energy,
        stars=s.stars,
        osty_hp=s.osty_hp,
        forge_bonus=s.forge_bonus,
        player_block=s.player_block,
        plating=s.plating,
        strength=s.strength,
        dexterity=s.dexterity,
        frail=s.frail,
        weak=s.weak,
        shrink=s.shrink,
        vulnerable=s.vulnerable,
        intangible=s.intangible,
        stance=s.stance,
        hand=list(s.hand),
        potions=list(s.potions),
        monsters=[
            _SimMonster(
                m.idx, m.name, m.hp, m.max_hp, m.block, m.base_dmg, m.hits, m.strength,
                m.vulnerable, m.weak, m.doom, m.is_gone, m.enrage, m.hard_to_kill, m.priority,
                m.poison, m.artifact, m.buffer, m.intangible, m.thorns, m.has_unsafe_power,
            )
            for m in s.monsters
        ],
        actions=list(s.actions),
        extra_draw=s.extra_draw,
        poison_applied=s.poison_applied,
        doom_applied=s.doom_applied,
        heal_gained=s.heal_gained,
        scaling_score=s.scaling_score,
        potion_cost_penalty=s.potion_cost_penalty,
        cards_remaining=s.cards_remaining,
        no_block=s.no_block,
        no_draw=s.no_draw,
        no_attacks=s.no_attacks,
        smoggy=s.smoggy,
        skills_played=s.skills_played,
        nunchaku_count=s.nunchaku_count,
        pen_nib_count=s.pen_nib_count,
        disintegration=s.disintegration,
        self_hp_loss=s.self_hp_loss,
        thorns_dmg=s.thorns_dmg,
        meta_bonus=s.meta_bonus,
        has_unsafe_player_power=s.has_unsafe_player_power,
    )


def _step_card(state: _SimState, hand_pos: int, card: Card, target_idx: int | None, has_phrog: bool) -> _SimState:
    ns = _clone_state(state)
    ns.hand.pop(hand_pos)
    info = get_card_info(card.id, card.name, card.card_type, card.cost)
    is_aoe = card.aoe or info.aoe
    star_cost = max(card.star_cost, info.star_cost)
    if card.costs_x:
        x_val = max(0, ns.energy)
        ns.energy = 0
    else:
        x_val = 1
        cost = max(0, card.cost) if card.cost >= 0 else 0
        ns.energy -= cost
    ns.stars -= star_cost
    if ns.cards_remaining is not None:
        ns.cards_remaining = max(0, ns.cards_remaining - 1)

    if card.card_type == "SKILL":
        ns.skills_played += 1
        for m in ns.monsters:
            if not m.is_gone and m.enrage > 0:
                m.strength += m.enrage
                ns.scaling_score -= 0.9

    pen_nib_double = False
    if card.card_type == "ATTACK":
        if ns.pen_nib_count >= 0:
            ns.pen_nib_count += 1
            if ns.pen_nib_count >= 10:
                pen_nib_double = True
                ns.pen_nib_count = 0
        if ns.nunchaku_count >= 0:
            ns.nunchaku_count += 1
            if ns.nunchaku_count >= 10:
                ns.energy += 1
                ns.nunchaku_count = 0

    if info.stance and info.stance != ns.stance:
        if ns.stance == "Calm":
            ns.energy += 2
        ns.stance = info.stance

    ench_key = (card.enchantment_id or card.enchantment or "").strip()
    ench_amt = card.enchantment_amount
    ench_dmg = 0
    ench_dmg_mult = 1.0
    ench_self_hp = 0
    ench_blk_extra = 0
    ench_blk_add = 0
    ench_draw = 0
    ench_energy = 0
    ench_weak = 0
    ench_replay = 0
    if ench_key in ("Sharp", "锋锐", "锋利"):
        ench_dmg = ench_amt if ench_amt > 0 else 3
    elif ench_key in ("Vigorous", "活力", "强劲"):
        ench_dmg = ench_amt if ench_amt > 0 else 4
    elif ench_key in ("Momentum", "势能"):
        ench_dmg = ench_amt if ench_amt > 0 else 0  # Momentum adds extraDamage accumulated from prior plays
    elif ench_key in ("Instinct", "本能"):
        ench_dmg_mult = 2.0
    elif ench_key in ("Corrupted", "腐化附魔"):
        ench_dmg_mult = 1.5
        ench_self_hp = 2
    elif ench_key in ("Tezcataras Ember", "TezcatarasEmber", "古神余烬"):
        ench_dmg = 3
    elif ench_key in ("Adroit", "灵巧"):
        ench_blk_extra = ench_amt if ench_amt > 0 else 3
    elif ench_key in ("Nimble", "敏捷"):
        ench_blk_add = ench_amt if ench_amt > 0 else 2
    elif ench_key in ("Swift", "迅捷"):
        ench_draw = ench_amt if ench_amt > 0 else 1
    elif ench_key in ("Sown", "播种"):
        ench_energy = ench_amt if ench_amt > 0 else 1
    elif ench_key in ("Inky", "墨渍"):
        ench_weak = 1
    elif ench_key in ("Glam", "Spiral", "华丽", "螺旋"):
        ench_replay = 1

    dv = card.dynamic_vars or {}
    raw_blk = int(dv["Block"]) if "Block" in dv else (info.block + (3 if card.upgrades > 0 and info.block > 0 else 0))
    raw_dmg = (
        int(dv["Damage"])
        if "Damage" in dv
        else (
            int(dv["CalculatedDamage"])
            if "CalculatedDamage" in dv
            else (info.damage + (3 if card.upgrades > 0 and info.damage > 0 else 0) if info.damage > 0 else 0)
        )
    )
    hit_key = next((k for k in ("HitCount", "Repeat", "CalculatedHitCount", "Hits", "Times") if k in dv), None)
    raw_hits = max(1, int(dv[hit_key])) if hit_key else max(1, info.hits)
    str_key = next((k for k in ("StrengthPower", "Strength", "TempStrength") if k in dv), None)
    raw_str = int(dv[str_key]) if str_key else (info.strength + (2 if card.upgrades > 0 and info.id == "Setup Strike" else 0))
    raw_dex = int(dv["DexterityPower"]) if "DexterityPower" in dv else info.dexterity
    raw_vuln = int(dv["VulnerablePower"]) if "VulnerablePower" in dv else (info.vulnerable + (1 if card.upgrades > 0 and info.id == "Bash" else 0))
    raw_weak = int(dv["WeakPower"]) if "WeakPower" in dv else info.weak
    raw_doom = int(dv["DoomPower"]) if "DoomPower" in dv else (info.doom + (3 if card.upgrades > 0 and info.doom > 0 else 0))
    raw_poison = int(dv["PoisonPower"]) if "PoisonPower" in dv else (info.poison + (2 if card.upgrades > 0 and info.poison > 0 else 0))
    raw_draw = int(dv.get("Cards", info.draw))
    raw_summon = int(dv["Summon"]) if "Summon" in dv else (info.summon_osty + (2 if card.upgrades > 0 and info.summon_osty > 0 else 0))
    raw_forge = int(dv["Forge"]) if "Forge" in dv else (info.forge + (2 if card.upgrades > 0 and info.forge > 0 else 0))
    raw_stars = int(dv["Stars"]) if "Stars" in dv else info.star_gain
    raw_energy = int(dv["Energy"]) if "Energy" in dv else info.energy_gain
    raw_hp_loss = int(dv.get("HpLoss", 0))
    raw_plating = int(dv["PlatingPower"]) if "PlatingPower" in dv else (
        int(dv["MetallicizePower"]) if "MetallicizePower" in dv else (
            (6 if card.upgrades > 0 else 4) if info.id == "Stone Armor" else 0
        )
    )

    plays = 1 + max(card.replay_count, ench_replay)
    if card.costs_x:
        plays = x_val * plays

    killed_any_this_card = False
    for _ in range(plays):
        if raw_hp_loss > 0:
            ns.self_hp_loss += raw_hp_loss
        if ench_self_hp > 0:
            ns.self_hp_loss += ench_self_hp
        if raw_blk > 0 and not ns.no_block:
            ns.player_block += _calc_block(raw_blk + ench_blk_add, ns.dexterity, ns.frail)
        if ench_blk_extra > 0 and not ns.no_block:
            ns.player_block += _calc_block(ench_blk_extra, ns.dexterity, ns.frail)

        if raw_summon > 0:
            ns.osty_hp += raw_summon

        if raw_forge > 0:
            ns.forge_bonus += raw_forge
            ns.scaling_score += 0.9

        if info.id == "Body Slam":
            base_dmg = ns.player_block
        elif info.id == "Sovereign Blade":
            base_dmg = raw_dmg + ns.forge_bonus + ench_dmg
        elif info.id == "Unleash":
            base_dmg = raw_dmg + ns.osty_hp + ench_dmg
        else:
            base_dmg = (raw_dmg + ench_dmg) if raw_dmg > 0 else 0

        eff_weak = raw_weak + ench_weak
        if base_dmg > 0 or raw_vuln > 0 or eff_weak > 0 or raw_poison > 0 or raw_doom > 0:
            targets = [m for m in ns.monsters if not m.is_gone] if is_aoe else (
                [m for m in ns.monsters if m.idx == target_idx and not m.is_gone]
            )
            for m in targets:
                eff_base_dmg = base_dmg
                if info.id == "Bully" or card.id.upper().endswith("BULLY"):
                    cb = int(dv.get("CalculationBase", base_dmg or 4))
                    ex = int(dv.get("ExtraDamage", 2))
                    eff_base_dmg = cb + ex * max(0, m.vulnerable) + ench_dmg
                if eff_base_dmg > 0:
                    for _ in range(raw_hits):
                        dmg = _calc_damage(
                            eff_base_dmg, ns.strength, ns.weak, m.vulnerable, ns.stance, has_phrog, ns.shrink
                        )
                        if ench_dmg_mult != 1.0:
                            dmg = int(dmg * ench_dmg_mult)
                        if pen_nib_double:
                            dmg *= 2
                        if m.thorns > 0 and card.card_type == "ATTACK":
                            ns.thorns_dmg += m.thorns
                        if _apply_damage_to_monster(m, dmg):
                            killed_any_this_card = True
                if raw_vuln > 0:
                    _apply_debuff_to_monster(m, "vulnerable", raw_vuln)
                if info.id == "Molten Fist" and m.vulnerable > 0:
                    if m.artifact > 0:
                        m.artifact -= 1
                    else:
                        m.vulnerable *= 2
                        ns.scaling_score += 0.6
                if eff_weak > 0:
                    _apply_debuff_to_monster(m, "weak", eff_weak)
                if raw_poison > 0:
                    if _apply_debuff_to_monster(m, "poison", raw_poison):
                        ns.poison_applied += raw_poison
                if raw_doom > 0:
                    if _apply_debuff_to_monster(m, "doom", raw_doom):
                        ns.doom_applied += raw_doom

        ns.strength += raw_str
        ns.dexterity += raw_dex
        ns.plating += raw_plating
        ns.energy += raw_energy + ench_energy
        ns.stars += raw_stars
        if not ns.no_draw:
            want_draw = raw_draw + info.souls_created + ench_draw
            if want_draw > 0:
                hand_room = max(0, 10 - (len(ns.hand) + ns.extra_draw))
                ns.extra_draw += min(want_draw, hand_room)
        if info.id == "Battle Trance":
            ns.no_draw = True

    # Meta-scaling & heal card incentives (SpireAdvisor UXGuard META_OR_HEAL_CARDS)
    if card.id in META_OR_HEAL_CARDS:
        if card.id in ("Feed", "Hand Of Greed", "Lesson Learned", "Ritual Dagger", "The Scythe"):
            if killed_any_this_card:
                ns.meta_bonus += 1.45
        else:
            ns.meta_bonus += 0.85

    if raw_plating > 0:
        ns.scaling_score += 1.2 + raw_plating * 0.45
    elif card.card_type == "POWER":
        ns.scaling_score += 2.2
    elif raw_str > 0 or raw_dex > 0 or info.focus > 0 or raw_stars > 0:
        ns.scaling_score += 1.4

    target_label = ""
    card_needs_target = (card.has_target or (card.card_type == "ATTACK" and not is_aoe) or raw_vuln > 0 or raw_weak > 0 or raw_doom > 0) and not is_aoe
    if card_needs_target and target_idx is not None:
        alive_cnt = len([m for m in state.monsters if not m.is_gone])
        if alive_cnt > 1:
            target_label = f"→{target_idx + 1}号"
    ns.actions.append(f"{_card_display(card)}{target_label}")
    return ns


def _step_potion(
    state: _SimState,
    pot_pos: int,
    potion: Potion,
    target_idx: int | None,
    max_hp: int = 80,
    current_hp: int = 80,
) -> _SimState | None:
    eff = get_potion_combat_effect(potion.id, potion.name)
    if eff is None or not eff.usable_in_combat:
        return None
    dv = potion.dynamic_vars or {}
    dmg = int(dv.get("Damage", eff.damage))
    blk = int(dv.get("Block", eff.block))
    vuln = int(dv.get("VulnerablePower", eff.vulnerable))
    weak = int(dv.get("WeakPower", eff.weak))
    doom = int(dv.get("DoomPower", eff.doom))
    str_g = 0 if eff.ignore_dv_strength else int(dv.get("StrengthPower", eff.strength))
    dex_g = int(dv.get("DexterityPower", eff.dexterity))
    eng_g = int(dv.get("Energy", eff.energy))
    draw_g = int(dv.get("Cards", eff.draw))
    enemy_str_down = int(dv.get("StrengthPower", eff.enemy_str_down_aoe)) if eff.enemy_str_down_aoe > 0 else 0
    heal_pct = float(dv.get("HealPercent", 0.0))
    if "HealPercent" in dv:
        heal_g = int(max_hp * heal_pct / 100.0)
    else:
        heal_g = int(dv.get("Heal", eff.heal))

    # Do not recommend burning unmodeled potions that have zero simulated combat impact
    if not any((dmg, blk, vuln, weak, doom, str_g, dex_g, eng_g, draw_g, heal_g, enemy_str_down, eff.stars, eff.summon_osty, eff.intangible)):
        return None

    # Do not recommend pure draw potions at 0 energy with no playable 0-cost follow-up
    if draw_g > 0 and eng_g == 0 and dmg == 0 and blk == 0 and state.energy <= 0:
        return None

    ns = _clone_state(state)
    ns.potions.pop(pot_pos)
    pot_cost = eff.value_cost
    # Ultra-rare high-percent heal potions (e.g. Ambergris / 龙涎香 HealPercent=50 + Extra Turn)
    if heal_pct >= 40.0:
        pot_cost = max(pot_cost, 4.20)
    if heal_g > 0:
        eff_heal = min(heal_g, max(0, max_hp - current_hp))
        if eff_heal < heal_g * 0.70:
            pot_cost += 1.25  # Avoid wasting a big heal potion via overhealing
        if current_hp >= max_hp * 0.55:
            pot_cost += 0.85  # Preserve healing potions while comfortably healthy
    ns.potion_cost_penalty += pot_cost

    ns.player_block += blk
    ns.strength += str_g
    ns.dexterity += dex_g
    ns.energy += eng_g
    ns.stars += eff.stars
    ns.osty_hp += eff.summon_osty
    if not ns.no_draw and draw_g > 0:
        hand_room = max(0, 10 - (len(ns.hand) + ns.extra_draw))
        ns.extra_draw += min(draw_g, hand_room)
    ns.intangible += eff.intangible
    ns.heal_gained += heal_g
    if (str_g > 0 or dex_g > 0) and not eff.temporary_buff:
        ns.scaling_score += 1.2

    if enemy_str_down > 0:
        for m in ns.monsters:
            if not m.is_gone:
                if m.artifact > 0:
                    m.artifact -= 1
                else:
                    m.strength -= enemy_str_down

    if dmg > 0 or vuln > 0 or weak > 0 or doom > 0:
        targets = [m for m in ns.monsters if not m.is_gone] if eff.aoe else (
            [m for m in ns.monsters if m.idx == target_idx and not m.is_gone]
        )
        for m in targets:
            if dmg > 0:
                _apply_damage_to_monster(m, dmg)
            if vuln > 0:
                _apply_debuff_to_monster(m, "vulnerable", vuln)
            if weak > 0:
                _apply_debuff_to_monster(m, "weak", weak)
            if doom > 0:
                if _apply_debuff_to_monster(m, "doom", doom):
                    ns.doom_applied += doom

    target_label = ""
    if eff.targeted and target_idx is not None:
        if len([m for m in state.monsters if not m.is_gone]) > 1:
            target_label = f"→{target_idx + 1}号"
    ns.actions.append(f"[药]{eff.zh_name}{target_label}")
    return ns


def recommend_combat(state: GameState) -> AnalysisResult:
    """Analyze current STS2 combat turn (cards + potions) and recommend optimal play lines."""
    base_pct, _ = compute_baseline_winrate(state)
    combat: CombatState | None = state.combat
    if combat is None:
        return AnalysisResult(ScreenType.COMBAT, "出牌选择", base_pct, "未检测到战斗状态", [])

    relic_map = {r.id: r.counter for r in state.relics}
    relic_ids = set(relic_map.keys())
    has_phrog = "Paper Phrog" in relic_ids
    has_krane = "Paper Krane" in relic_ids
    has_orichalcum = "Orichalcum" in relic_ids
    has_pyramid = "Runic Pyramid" in relic_ids
    nunchaku_cnt = (relic_map["Nunchaku"] % 10) if "Nunchaku" in relic_map and relic_map["Nunchaku"] >= 0 else -1
    pen_nib_cnt = (relic_map["Pen Nib"] % 10) if "Pen Nib" in relic_map and relic_map["Pen Nib"] >= 0 else -1

    def _monster_priority(m: Monster) -> float:
        p = MONSTER_PRIORITY.get(m.id, 1.0)
        intent_u = m.intent.upper()
        if any(k in intent_u for k in ("DEBUFF", "STATUS", "SUMMON", "HEAL")):
            p += 0.18
        elif "BUFF" in intent_u:
            p += 0.10
        return p

    sim_monsters = [
        _SimMonster(
            idx=i,
            name=get_monster_zh(m.id, m.name),
            hp=m.current_hp,
            max_hp=max(1, m.max_hp),
            block=m.block,
            base_dmg=m.move_base_damage,
            hits=max(1, m.move_hits),
            strength=m.powers.get("Strength", 0),
            vulnerable=m.powers.get("Vulnerable", 0),
            weak=m.powers.get("Weakened", m.powers.get("Weak", 0)),
            doom=m.doom_stacks,
            is_gone=m.is_gone or m.current_hp <= 0,
            enrage=m.powers.get("Anger", m.powers.get("Enrage", 2 if m.id == "Gremlin Nob" else 0)),
            hard_to_kill=m.powers.get("Hard To Kill", m.powers.get("HardToKill", 0)),
            priority=_monster_priority(m),
            poison=m.powers.get("Poison", 0),
            artifact=m.powers.get("Artifact", 0),
            buffer=m.powers.get("Buffer", 0),
            intangible=m.powers.get("Intangible", 0),
            thorns=m.powers.get("Thorns", 0),
            has_unsafe_power=any(p in UNSAFE_ENEMY_POWERS and v > 0 for p, v in m.powers.items()),
        )
        for i, m in enumerate(combat.monsters)
    ]

    usable_potion_indices = [
        i
        for i, pt in enumerate(state.potions)
        if pt.id and (eff := get_potion_combat_effect(pt.id, pt.name)) is not None and eff.usable_in_combat
    ]

    pp = combat.player_powers
    play_limits: list[tuple[int, str]] = []
    if pp.get("Ringing", 0) > 0:
        play_limits.append((1, "昏眩(限1张)"))
    if pp.get("Sloth", 0) > 0:
        play_limits.append((pp["Sloth"], f"怠惰(限{pp['Sloth']}张)"))
    if "Velvet Choker" in relic_ids:
        play_limits.append((6, "项圈(限6张)"))
    if any(c.id == "Normality" for c in combat.hand):
        play_limits.append((3, "凡庸(限3张)"))

    limit_note = ""
    cards_remaining: int | None = None
    if play_limits:
        min_lim, limit_note = min(play_limits, key=lambda x: x[0])
        cards_remaining = max(0, min_lim - max(0, combat.cards_played_this_turn))
        if combat.cards_played_this_turn > 0:
            limit_note = f"{limit_note}·剩{cards_remaining}张"

    no_block = pp.get("No Block", 0) > 0 or pp.get("NoBlock", 0) > 0
    no_draw = pp.get("No Draw", 0) > 0 or pp.get("NoDraw", 0) > 0
    no_attacks = pp.get("Entangled", 0) > 0
    smoggy = pp.get("Smoggy", 0) > 0

    init = _SimState(
        energy=combat.energy,
        stars=combat.stars,
        osty_hp=combat.osty_hp,
        forge_bonus=combat.forge_bonus,
        player_block=combat.player_block,
        plating=pp.get("Plating", 0) + pp.get("Metallicize", 0),
        strength=pp.get("Strength", 0),
        dexterity=pp.get("Dexterity", 0),
        frail=pp.get("Frail", 0),
        weak=pp.get("Weakened", pp.get("Weak", 0)),
        shrink=pp.get("Shrink", 0),
        vulnerable=pp.get("Vulnerable", 0),
        intangible=pp.get("Intangible", 0),
        stance=combat.stance,
        hand=list(range(len(combat.hand))),
        potions=usable_potion_indices,
        monsters=sim_monsters,
        cards_remaining=cards_remaining,
        no_block=no_block,
        no_draw=no_draw,
        no_attacks=no_attacks,
        smoggy=smoggy,
        nunchaku_count=nunchaku_cnt,
        pen_nib_count=pen_nib_cnt,
        disintegration=pp.get("Disintegration", 0),
        has_unsafe_player_power=any(p in UNSAFE_PLAYER_POWERS and v > 0 for p, v in pp.items()),
    )

    beam: list[_SimState] = [init]
    completed: list[_SimState] = [init]

    for _depth in range(7):
        next_beam: list[_SimState] = []
        for s in beam:
            if all(m.is_gone for m in s.monsters):
                continue
            alive_monsters = [m for m in s.monsters if not m.is_gone]

            # 1. Try playing cards (only if turn play-limit allows)
            if s.cards_remaining is None or s.cards_remaining > 0:
                for pos, card_idx in enumerate(s.hand):
                    card = combat.hand[card_idx]
                    if not card.is_playable or card.card_type in ("STATUS", "CURSE"):
                        continue
                    if card.affliction_id == "Bound":
                        continue
                    if (s.no_attacks or card.affliction_id == "Entangled") and card.card_type == "ATTACK":
                        continue
                    if s.smoggy and s.skills_played >= 1 and card.card_type == "SKILL":
                        continue
                    info = get_card_info(card.id, card.name, card.card_type, card.cost)
                    is_aoe = card.aoe or info.aoe
                    star_cost = max(card.star_cost, info.star_cost)
                    if card.costs_x:
                        if s.energy <= 0 or star_cost > s.stars:
                            continue
                    elif card.cost < 0 or card.cost > s.energy or star_cost > s.stars:
                        continue
                    needs_target = (card.has_target or (card.card_type == "ATTACK" and not is_aoe)) and not is_aoe
                    if needs_target and alive_monsters:
                        for m in alive_monsters:
                            ns = _step_card(s, pos, card, m.idx, has_phrog)
                            next_beam.append(ns)
                            completed.append(ns)
                    else:
                        target_i = alive_monsters[0].idx if alive_monsters else None
                        ns = _step_card(s, pos, card, target_i, has_phrog)
                        next_beam.append(ns)
                        completed.append(ns)

            # 2. Try drinking a potion (potions do NOT count toward card-play limits)
            if s.potion_cost_penalty == 0.0:
                for p_pos, pot_idx in enumerate(s.potions):
                    pot = state.potions[pot_idx]
                    eff = get_potion_combat_effect(pot.id, pot.name)
                    if eff is None or not eff.usable_in_combat:
                        continue
                    if eff.targeted and alive_monsters:
                        for m in alive_monsters:
                            ns = _step_potion(s, p_pos, pot, m.idx, state.max_hp, state.current_hp)
                            if ns is not None:
                                next_beam.append(ns)
                                completed.append(ns)
                    else:
                        target_i = alive_monsters[0].idx if alive_monsters else None
                        ns = _step_potion(s, p_pos, pot, target_i, state.max_hp, state.current_hp)
                        if ns is not None:
                            next_beam.append(ns)
                            completed.append(ns)

        if not next_beam:
            break
        seen: set[tuple] = set()
        deduped: list[_SimState] = []
        for ns in sorted(next_beam, key=lambda x: _eval_sim_state(x, state.current_hp, state.max_hp, has_krane, has_orichalcum, has_pyramid, combat.hand)[0], reverse=True):
            sig = (
                ns.energy,
                ns.stars,
                ns.osty_hp,
                ns.strength,
                ns.dexterity,
                ns.intangible,
                ns.player_block,
                ns.plating,
                ns.no_draw,
                ns.cards_remaining,
                tuple((m.hp, m.vulnerable, m.weak, m.doom, m.poison, m.artifact, m.buffer) for m in ns.monsters),
                tuple(sorted(ns.hand)),
                tuple(sorted(ns.potions)),
            )
            if sig not in seen:
                seen.add(sig)
                deduped.append(ns)
            if len(deduped) >= 28:
                break
        beam = deduped

    best_by_seq: dict[tuple[str, ...], tuple[float, int, int, int, bool, _SimState]] = {}
    for s in completed:
        score, hp_loss, rem_hp, doom_exec, poison_lethal = _eval_sim_state(
            s, state.current_hp, state.max_hp, has_krane, has_orichalcum, has_pyramid, combat.hand
        )
        key = tuple(s.actions)
        if key not in best_by_seq or score > best_by_seq[key][0]:
            best_by_seq[key] = (score, hp_loss, rem_hp, doom_exec, poison_lethal, s)

    # Collapse equivalent permutations of the same card multiset that yield identical end states
    ranked_raw = sorted(best_by_seq.values(), key=lambda x: x[0], reverse=True)
    ranked: list[tuple[float, int, int, int, bool, _SimState]] = []
    seen_equiv: set[tuple] = set()
    for item in ranked_raw:
        score, hp_loss, rem_hp, doom_exec, poison_lethal, s = item
        equiv_key = (
            tuple(sorted(s.actions)),
            hp_loss,
            rem_hp,
            poison_lethal,
            s.player_block,
            s.plating,
            s.strength,
            s.dexterity,
            s.extra_draw,
            round(s.scaling_score, 2),
        )
        if equiv_key in seen_equiv:
            continue
        seen_equiv.add(equiv_key)
        ranked.append(item)
    idle_score = _eval_sim_state(init, state.current_hp, state.max_hp, has_krane, has_orichalcum, has_pyramid, combat.hand)[0]
    ref_score = idle_score if len(ranked) <= 1 else (ranked[min(len(ranked) - 1, 2)][0] * 0.5 + idle_score * 0.5)

    options: list[RecommendationOption] = []
    for idx, (score, hp_loss, rem_hp, doom_exec, poison_lethal, s) in enumerate(ranked[:4], start=1):
        seq_str = " → ".join(s.actions) if s.actions else "直接结束回合 (不出牌)"
        win_pct, delta_pct = apply_winrate_delta(base_pct, score - ref_score, sensitivity=0.20)
        if poison_lethal:
            sub = "敌方回合开始前中毒必死（无须再交格挡或药水）！"
            tag = "毒杀"
        elif rem_hp == 0:
            sub = "本回合直接击杀全部敌人！"
            tag = "斩杀"
        elif doom_exec > 0 and doom_exec >= len([m for m in s.monsters if not m.is_gone]):
            sub = f"回合末灾厄斩杀全部敌人！本体掉血 {hp_loss}"
            tag = "灾厄斩杀"
        elif hp_loss == 0:
            sub = f"本体无伤 · 敌人剩余总血量 {rem_hp}"
            tag = "最优" if idx == 1 else "稳健"
        else:
            sub = f"预计掉血 {hp_loss} · 敌人剩余总血量 {rem_hp}"
            tag = "最优" if idx == 1 else ("风险" if hp_loss >= 15 else "备选")

        reason_parts = []
        if poison_lethal:
            reason_parts.append("安全毒杀必胜")
        if s.potion_cost_penalty > 0:
            reason_parts.append("含喝药止损/斩杀")
        if s.poison_applied > 0:
            reason_parts.append(f"叠加中毒+{s.poison_applied}")
        if s.doom_applied > 0:
            reason_parts.append(f"叠加灾厄+{s.doom_applied}")
        if s.osty_hp > combat.osty_hp:
            reason_parts.append(f"奥斯提血量→{s.osty_hp}代伤")
        if s.stars != combat.stars:
            reason_parts.append(f"星辉:{s.stars}")
        if s.extra_draw > 0:
            reason_parts.append(f"过牌+{s.extra_draw}")
        if s.player_block > 0:
            reason_parts.append(f"格挡{s.player_block}")
        if s.plating > 0:
            reason_parts.append(f"镀层+{s.plating}(回合末格挡)")
        if s.scaling_score > 0:
            reason_parts.append("提升后续成长")
        reason = "，".join(reason_parts) if reason_parts else "当前能量下伤害与承伤最优平衡"

        options.append(
            RecommendationOption(
                rank=idx,
                title=seq_str,
                subtitle=sub,
                winrate_pct=win_pct,
                delta_pct=delta_pct,
                reason=reason,
                tag=tag,
            )
        )

    player_vuln = pp.get("Vulnerable", 0)
    total_inc = sum(
        _calc_monster_hit_damage(m.base_dmg, m.strength, m.weak, player_vuln, has_krane) * max(1, m.hits)
        for m in sim_monsters
        if not m.is_gone and m.base_dmg > 0
    )
    enemy_briefs = [
        f"{i + 1}号({m.current_hp}血·{_format_intent(m, player_vuln, has_krane)})"
        for i, m in enumerate(combat.monsters)
        if not m.is_gone and m.current_hp > 0
    ]
    enemy_txt = " | ".join(enemy_briefs[:4])
    extra_res = []
    if combat.osty_hp > 0 or state.character == "NECROBINDER":
        extra_res.append(f"奥斯提HP {combat.osty_hp}")
    if combat.stars > 0 or state.character == "REGENT":
        extra_res.append(f"星辉 {combat.stars}")
    if usable_potion_indices:
        extra_res.append(f"药水{len(usable_potion_indices)}")
    if limit_note:
        extra_res.append(limit_note)
    res_txt = (" · " + " · ".join(extra_res)) if extra_res else ""
    summary = f"第{combat.turn}回合 能量{combat.energy}/{combat.max_energy} 总伤{total_inc}{res_txt}\n{enemy_txt}"
    return AnalysisResult(ScreenType.COMBAT, "出牌选择", base_pct, summary, options)


_LETHAL_HAZARD_POWERS = frozenset({
    "Explosive", "Reattach", "Adaptable", "Die For You", "DieForYou", "Illusion",
    "Curl Up", "CurlUp", "Slippery", "Hardened Shell", "HardenedShell",
    "Thorns", "Reflect", "Spore Cloud", "SporeCloud", "Invincible",
    "Shift", "Split", "Steam Eruption", "SteamEruption", "Revive",
    "Tender", "Flutter", "Sandpit",
})


def find_guaranteed_board_lethal(state: GameState) -> tuple[str, int, int] | None:
    """Return (seq_title, energy_spent, total_enemy_ehp) if a 100% safe, 0-potion, 0-HP-loss lethal exists in hand."""
    combat = state.combat
    if combat is None or not combat.hand or not combat.monsters:
        return None
    alive = [m for m in combat.monsters if not m.is_gone and m.current_hp > 0]
    if not alive:
        return None
    # Skip if any living enemy has complex/hazard passives where exact lethal depends on special hooks
    for m in alive:
        for pk, pv in m.powers.items():
            if pv != 0 and pk in _LETHAL_HAZARD_POWERS:
                return None
    # Skip if any hand card has unknown/meta scaling reason (e.g. Feed/Hand of Greed/Ritual Dagger/Alchemize)
    # where SpireNet may intentionally delay lethal for meta reward!
    meta_ids = {"Feed", "Hand of Greed", "Ritual Dagger", "Alchemize", "Lesson Learned", "Wish"}
    if any(get_card_info(c.id, c.name, c.card_type, c.cost).id in meta_ids for c in combat.hand):
        return None

    # Run our exact combat solver with potions temporarily stripped so ONLY zero-potion board kills qualify
    no_pot_state = GameState(
        character=state.character,
        ascension_level=state.ascension_level,
        act=state.act,
        floor=state.floor,
        current_hp=state.current_hp,
        max_hp=state.max_hp,
        gold=state.gold,
        screen_type=state.screen_type,
        deck=state.deck,
        relics=state.relics,
        potions=[],
        combat=combat,
    )
    res = recommend_combat(no_pot_state)
    # Pick the shortest zero-draw, zero-HP-loss lethal line from res.options
    best: tuple[int, str] | None = None
    for opt in res.options:
        if opt.tag == "斩杀" and "本回合直接击杀全部敌人" in opt.subtitle and "过牌+" not in opt.reason and "[药]" not in opt.title:
            n_cards = opt.title.count("→") + 1
            if best is None or n_cards < best[0]:
                best = (n_cards, opt.title)
    if best is None:
        return None
    total_ehp = sum(m.current_hp + m.block for m in alive)
    return (best[1], best[0], total_ehp)
