"""Parser converting ClrMD memory / STS2_MCP / CommunicationMod JSON payloads into GameState."""
from __future__ import annotations

import re
from typing import Any

from sts_assistant.data.zh_cn import EVENT_OPTION_KEY_ZH
from sts_assistant.models import (
    Card,
    CombatState,
    DeckSelectState,
    EventOption,
    EventState,
    GameState,
    MapNode,
    Monster,
    Potion,
    Relic,
    ScreenType,
    ShopState,
)

_CHAR_ALIASES = {
    "CHARACTER.IRONCLAD": "IRONCLAD",
    "CHARACTER.SILENT": "THE_SILENT",
    "CHARACTER.THE_SILENT": "THE_SILENT",
    "CHARACTER.DEFECT": "DEFECT",
    "CHARACTER.NECROBINDER": "NECROBINDER",
    "CHARACTER.REGENT": "REGENT",
}

_CARD_SPECIAL = {
    "STRIKE_IRONCLAD": "Strike_R",
    "DEFEND_IRONCLAD": "Defend_R",
    "STRIKE_SILENT": "Strike_G",
    "DEFEND_SILENT": "Defend_G",
    "STRIKE_DEFECT": "Strike_B",
    "DEFEND_DEFECT": "Defend_B",
    "STRIKE_NECROBINDER": "Strike_Necrobinder",
    "DEFEND_NECROBINDER": "Defend_Necrobinder",
    "STRIKE_REGENT": "Strike_Regent",
    "DEFEND_REGENT": "Defend_Regent",
    "ASCENDERS_BANE": "AscendersBane",
}


def normalize_model_id(raw_id: str, prefix: str) -> str:
    if not raw_id:
        return ""
    if raw_id.startswith(prefix):
        s = raw_id[len(prefix):]
        if s in _CARD_SPECIAL:
            return _CARD_SPECIAL[s]
        return " ".join(w.capitalize() for w in s.split("_") if w)
    return raw_id


def _clean_smart_format(text: str) -> str:
    """Resolve leftover SmartFormat conditionals such as {IsMultiplayer:所有人|} or A|B fallback branches."""
    if "{" in text:
        text = re.sub(r"\{IsMultiplayer:[^|}]*\|([^}]*)\}", r"\1", text)
        text = re.sub(r"\{[A-Za-z0-9_]+:(?:cond:)?([^|}]*)\|([^}]*)\}", lambda m: m.group(2) or m.group(1), text)
    # Clean C# fallback conditional leftovers like "将燃烧之血替换为黑暗之血|你的初始遗物替换为先古版"
    if "|" in text and "初始遗物" in text:
        text = text.split("|", 1)[0]
    return text.strip()


def _translate_event_option(opt: dict[str, Any]) -> tuple[str, str]:
    text = _clean_smart_format(str(opt.get("text", opt.get("description", "")) or ""))
    label = _clean_smart_format(str(opt.get("label", opt.get("title", "")) or ""))
    text_key = str(opt.get("text_key", "") or "")
    relic_id = str(opt.get("relic_id", "") or "")

    if text:
        return (label or text), text

    # Look up known option key suffix (e.g., "NEOW.pages.INITIAL.options.STONE_HUMIDIFIER")
    key_tail = text_key.split(".")[-1].upper() if text_key else ""
    if key_tail in EVENT_OPTION_KEY_ZH:
        return EVENT_OPTION_KEY_ZH[key_tail]

    # Heuristic translation from text_key / relic_id so event.py evaluates accurately
    parts = [key_tail.replace("_", " ")]
    if relic_id:
        parts.append(f"获得遗物 {normalize_model_id(relic_id, 'RELIC.')}")
    elif "HEAL" in key_tail:
        parts.append("回复生命")
    elif "GOLD" in key_tail:
        parts.append("获得金币")
    elif "REMOVE" in key_tail or "PURGE" in key_tail:
        parts.append("移除1张牌")
    elif "UPGRADE" in key_tail:
        parts.append("升级卡牌")
    elif "TRANSFORM" in key_tail:
        parts.append("变化1张牌")
    elif "ENCHANT" in key_tail:
        parts.append("附魔卡牌")
    elif "RELIC" in key_tail:
        parts.append("获得遗物")
    elif "CURSE" in key_tail:
        parts.append("获得诅咒")
    elif "LEAVE" in key_tail or "SKIP" in key_tail or "PROCEED" in key_tail:
        parts.append("离开")

    desc = "，".join(parts)
    title = key_tail.replace("_", " ").title() if key_tail else "选项"
    return title, desc


def _parse_card(raw: dict[str, Any]) -> Card:
    raw_id = str(raw.get("id", ""))
    norm_id = normalize_model_id(raw_id, "CARD.")
    ench = raw.get("enchantment", "")
    if isinstance(ench, dict):
        ench = str(ench.get("id", ench.get("name", "")))
    ench_norm = normalize_model_id(str(ench or ""), "ENCHANTMENT.")
    raw_ench_id = str(raw.get("enchantment_id", "") or "")
    ench_id_norm = normalize_model_id(raw_ench_id, "ENCHANTMENT.") if raw_ench_id else (ench_norm if ench_norm.isascii() else "")
    raw_vars = raw.get("vars") or {}
    dyn_vars = {str(k): float(v) for k, v in raw_vars.items() if isinstance(v, (int, float))} if isinstance(raw_vars, dict) else {}
    return Card(
        id=norm_id,
        name=str(raw.get("name", "") or norm_id),
        cost=int(raw.get("cost", 1)),
        star_cost=max(0, int(raw.get("star_cost", raw.get("stars", 0)) or 0)),
        card_type=str(raw.get("type", raw.get("card_type", "ATTACK"))).upper(),
        rarity=str(raw.get("rarity", "COMMON")).upper(),
        upgrades=int(raw.get("upgrades", raw.get("upgrade_level", 0)) or 0),
        enchantment=ench_norm,
        enchantment_id=ench_id_norm,
        enchantment_amount=int(raw.get("enchantment_amount", 0) or 0),
        affliction_id=normalize_model_id(str(raw.get("affliction_id", "") or ""), "AFFLICTION."),
        is_playable=bool(raw.get("is_playable", raw.get("playable", True))),
        has_target=bool(raw.get("has_target", False)),
        aoe=bool(raw.get("aoe", False)),
        replay_count=max(0, int(raw.get("replay_count", 0) or 0)),
        costs_x=bool(raw.get("costs_x", False)),
        exhausts=bool(raw.get("exhausts", False)),
        ethereal=bool(raw.get("ethereal", False)),
        eternal=bool(raw.get("eternal", False)),
        uuid=str(raw.get("uuid", "")),
        price=int(raw.get("price", 0) or 0),
        dynamic_vars=dyn_vars,
    )


def _parse_powers(raw_powers: list[dict[str, Any]] | dict[str, int] | None) -> dict[str, int]:
    if not raw_powers:
        return {}
    if isinstance(raw_powers, dict):
        res: dict[str, int] = {}
        for k, v in raw_powers.items():
            nk = normalize_model_id(str(k), "POWER.").replace(" Power", "")
            res[nk] = int(v)
        return res
    res = {}
    for p in raw_powers:
        pid = normalize_model_id(str(p.get("id", p.get("name", ""))), "POWER.").replace(" Power", "")
        if pid:
            res[pid] = int(p.get("amount", p.get("stacks", 0)) or 0)
    return res


def _normalize_screen(raw_screen: str, room_phase: str, has_combat: bool) -> ScreenType:
    s = raw_screen.upper().replace("-", "_")
    mapping = {
        "COMBAT": ScreenType.COMBAT,
        "CARD_REWARD": ScreenType.CARD_REWARD,
        "CARDREWARD": ScreenType.CARD_REWARD,
        "REWARD": ScreenType.CARD_REWARD,
        "MAP": ScreenType.MAP,
        "SHOP_SCREEN": ScreenType.SHOP_SCREEN,
        "SHOP": ScreenType.SHOP_SCREEN,
        "MERCHANT": ScreenType.SHOP_SCREEN,
        "EVENT": ScreenType.EVENT,
        "REST": ScreenType.REST,
        "DECK_SELECT": ScreenType.DECK_SELECT,
        "CHEST": ScreenType.CHEST,
    }
    if s in mapping:
        return mapping[s]
    if s == "NONE" and (room_phase == "COMBAT" or has_combat):
        return ScreenType.COMBAT
    return ScreenType.NONE


def parse_comm_payload(payload: dict[str, Any]) -> GameState | None:
    """Parse ClrMD / STS2_MCP / bridge JSON message into a GameState (None if not in a run)."""
    if payload.get("in_game") is False and "game_state" not in payload and "player" not in payload:
        return None
    gs = payload.get("game_state", payload.get("state", payload))
    if not isinstance(gs, dict) or not gs:
        return None
    if gs.get("in_run") is False:
        return None

    cs = gs.get("combat_state") or gs.get("combat")
    raw_screen = str(gs.get("screen_type", gs.get("screen", "NONE")))
    room_phase = str(gs.get("room_phase", "")).upper()
    screen_type = _normalize_screen(raw_screen, room_phase, isinstance(cs, dict) and bool(cs))

    player_meta = gs.get("player", {}) if isinstance(gs.get("player"), dict) else {}

    deck = [_parse_card(c) for c in gs.get("deck", gs.get("master_deck", []))]
    relics = [
        Relic(
            id=normalize_model_id(str(r.get("id", "")), "RELIC."),
            name=str(r.get("name", "") or normalize_model_id(str(r.get("id", "")), "RELIC.")),
            counter=int(r.get("counter", -1) or -1),
            price=int(r.get("price", 0) or 0),
        )
        for r in gs.get("relics", [])
    ]
    potions = [
        Potion(
            id=normalize_model_id(str(p.get("id", "")), "POTION."),
            name=str(p.get("name", "") or normalize_model_id(str(p.get("id", "")), "POTION.")),
            can_use=bool(p.get("can_use", True)),
            requires_target=bool(p.get("requires_target", False)),
            price=int(p.get("price", 0) or 0),
            dynamic_vars=(
                {str(k): float(v) for k, v in (p.get("vars") or {}).items() if isinstance(v, (int, float))}
                if isinstance(p.get("vars"), dict)
                else {}
            ),
        )
        for p in gs.get("potions", [])
        if p.get("id") not in (None, "", "Potion Slot")
    ]

    combat: CombatState | None = None
    if isinstance(cs, dict) and cs:
        c_player = cs.get("player", player_meta) or {}
        osty = cs.get("osty", c_player.get("osty", {})) or {}
        monsters = [
            Monster(
                id=normalize_model_id(str(m.get("id", "")), "MONSTER."),
                name=str(m.get("name", "") or normalize_model_id(str(m.get("id", "")), "MONSTER.")),
                current_hp=int(m.get("current_hp", m.get("hp", 0)) or 0),
                max_hp=int(m.get("max_hp", 1) or 1),
                block=int(m.get("block", 0) or 0),
                intent=str(m.get("intent", "UNKNOWN")),
                move_base_damage=int(m.get("move_adjusted_damage", m.get("move_base_damage", m.get("damage", 0))) or 0),
                move_hits=int(m.get("move_hits", m.get("hits", 1)) or 1),
                is_gone=bool(m.get("is_gone", False)),
                powers=_parse_powers(m.get("powers")),
            )
            for m in cs.get("monsters", cs.get("enemies", []))
        ]
        combat = CombatState(
            turn=int(cs.get("turn", 1) or 1),
            energy=int(c_player.get("energy", cs.get("energy", 3)) or 0),
            max_energy=int(c_player.get("max_energy", gs.get("max_energy", 3)) or 3),
            stars=int(c_player.get("stars", cs.get("stars", 0)) or 0),
            osty_hp=int(osty.get("current_hp", osty.get("hp", c_player.get("osty_hp", 0))) or 0),
            osty_max_hp=int(osty.get("max_hp", c_player.get("osty_max_hp", 0)) or 0),
            forge_bonus=int(c_player.get("forge_bonus", cs.get("forge_bonus", 0)) or 0),
            player_block=int(c_player.get("block", cs.get("block", 0)) or 0),
            cards_played_this_turn=int(c_player.get("cards_played_this_turn", cs.get("cards_played_this_turn", 0)) or 0),
            player_powers=_parse_powers(c_player.get("powers")),
            stance=str(c_player.get("stance", "Neutral")),
            hand=[_parse_card(c) for c in cs.get("hand", [])],
            draw_pile=[_parse_card(c) for c in cs.get("draw_pile", [])],
            discard_pile=[_parse_card(c) for c in cs.get("discard_pile", [])],
            exhaust_pile=[_parse_card(c) for c in cs.get("exhaust_pile", [])],
            monsters=monsters,
        )

    map_nodes: dict[tuple[int, int], MapNode] = {}
    for n in gs.get("map", gs.get("map_nodes", [])):
        x, y = int(n.get("x", n.get("col", 0))), int(n.get("y", n.get("row", 0)))
        children = [
            (int(ch.get("x", ch.get("col", 0))), int(ch.get("y", ch.get("row", 0))))
            for ch in n.get("children", [])
        ]
        map_nodes[(x, y)] = MapNode(
            x=x,
            y=y,
            symbol=str(n.get("symbol", n.get("type", "M"))),
            children=children,
            has_emerald_key=bool(n.get("has_emerald_key", False)),
        )

    ss = gs.get("screen_state", {}) or {}
    card_choices = [_parse_card(c) for c in ss.get("cards", gs.get("card_choices", []))] if screen_type == ScreenType.CARD_REWARD else []
    can_skip = bool(ss.get("skip_available", True))

    cur_node_raw = ss.get("current_node") or gs.get("current_node")
    cur_node = (int(cur_node_raw["x"]), int(cur_node_raw["y"])) if isinstance(cur_node_raw, dict) and "x" in cur_node_raw else None
    raw_next = ss.get("next_nodes") or gs.get("next_nodes") or []
    next_nodes = [(int(n["x"]), int(n["y"])) for n in raw_next if isinstance(n, dict) and "x" in n]
    if screen_type == ScreenType.MAP and not next_nodes and map_nodes:
        if cur_node and cur_node in map_nodes:
            next_nodes = map_nodes[cur_node].children
        else:
            next_nodes = sorted([coord for coord in map_nodes if coord[1] == 0])

    shop: ShopState | None = None
    if screen_type == ScreenType.SHOP_SCREEN:
        shop_src = ss if ss else gs.get("shop", {})
        shop = ShopState(
            cards=[_parse_card(c) for c in shop_src.get("cards", [])],
            relics=[
                Relic(
                    id=normalize_model_id(str(r.get("id", "")), "RELIC."),
                    name=str(r.get("name", "") or normalize_model_id(str(r.get("id", "")), "RELIC.")),
                    price=int(r.get("price", 150) or 150),
                )
                for r in shop_src.get("relics", [])
            ],
            potions=[
                Potion(
                    id=normalize_model_id(str(p.get("id", "")), "POTION."),
                    name=str(p.get("name", "") or normalize_model_id(str(p.get("id", "")), "POTION.")),
                    price=int(p.get("price", 50) or 50),
                )
                for p in shop_src.get("potions", [])
            ],
            purge_available=bool(shop_src.get("purge_available", True)),
            purge_cost=int(shop_src.get("purge_cost", 75) or 75),
        )

    event: EventState | None = None
    if screen_type == ScreenType.EVENT:
        ev_src = ss if ss else gs.get("event", {})
        opts = []
        for i, o in enumerate(ev_src.get("options", [])):
            lbl, txt = _translate_event_option(o)
            opts.append(
                EventOption(
                    choice_index=int(o.get("choice_index", o.get("index", i))),
                    text=txt,
                    label=lbl,
                    relic_id=normalize_model_id(str(o.get("relic_id", "") or ""), "RELIC."),
                    card_id=normalize_model_id(str(o.get("card_id", "") or ""), "CARD."),
                    disabled=bool(o.get("disabled", False)),
                )
            )
        raw_ev_id = normalize_model_id(str(ev_src.get("event_id", ev_src.get("id", ""))), "EVENT.")
        event = EventState(
            event_id=raw_ev_id,
            event_name=str(ev_src.get("event_name", ev_src.get("name", "")) or raw_ev_id),
            body_text=str(ev_src.get("body_text", "")),
            options=opts,
        )

    deck_select: DeckSelectState | None = None
    if screen_type == ScreenType.DECK_SELECT:
        ds_src = ss if ss else gs.get("deck_select", {})
        ds_pots = [
            Potion(
                id=normalize_model_id(str(p.get("id", "")), "POTION."),
                name=str(p.get("name", "") or normalize_model_id(str(p.get("id", "")), "POTION.")),
                can_use=bool(p.get("can_use", True)),
                dynamic_vars=(
                    {str(k): float(v) for k, v in (p.get("vars") or {}).items() if isinstance(v, (int, float))}
                    if isinstance(p.get("vars"), dict)
                    else {}
                ),
            )
            for p in ds_src.get("potions", [])
            if p.get("id")
        ]
        deck_select = DeckSelectState(
            mode=str(ds_src.get("mode", "ENCHANT")).upper(),
            prompt=str(ds_src.get("prompt", "")),
            enchantment_id=normalize_model_id(str(ds_src.get("enchantment_id", "") or ""), "ENCHANTMENT."),
            enchantment_name=str(ds_src.get("enchantment_name", "")),
            enchantment_amount=int(ds_src.get("enchantment_amount", 0) or 0),
            max_potion_slots=int(ds_src.get("max_potion_slots", 2 if int(gs.get("ascension_level", 0) or 0) >= 4 else 3) or 2),
            cards=[_parse_card(c) for c in ds_src.get("cards", [])],
            potions=ds_pots,
        )

    raw_char = str(gs.get("class", gs.get("character", player_meta.get("character", "IRONCLAD")))).upper()
    character = _CHAR_ALIASES.get(raw_char, raw_char.removeprefix("CHARACTER."))

    keys_raw = gs.get("keys", {}) or {}
    return GameState(
        character=character,
        ascension_level=int(gs.get("ascension_level", gs.get("ascension", 0)) or 0),
        act=int(gs.get("act", 1) or 1),
        floor=int(gs.get("floor", 1) or 1),
        act_boss=normalize_model_id(
            str(gs.get("act_boss", gs.get("boss", gs.get("boss_encounter", "")))),
            "ENCOUNTER.",
        ).removesuffix(" Boss"),
        current_hp=int(gs.get("current_hp", player_meta.get("current_hp", 80)) or 0),
        max_hp=int(gs.get("max_hp", player_meta.get("max_hp", 80)) or 1),
        gold=int(gs.get("gold", player_meta.get("gold", 99)) or 0),
        screen_type=screen_type,
        deck=deck,
        relics=relics,
        potions=potions,
        combat=combat,
        card_choices=card_choices,
        can_skip_card=can_skip,
        map_nodes=map_nodes,
        current_node=cur_node,
        next_nodes=next_nodes,
        shop=shop,
        event=event,
        deck_select=deck_select,
        rest_options=[str(x) for x in ss.get("rest_options", [])] if screen_type == ScreenType.REST else [],
        keys={
            "ruby": bool(keys_raw.get("ruby", False)),
            "emerald": bool(keys_raw.get("emerald", False)),
            "sapphire": bool(keys_raw.get("sapphire", False)),
        },
        raw_extra=gs,
    )
