"""Zero-mod Slay the Spire 2 screen classifier and GameState extractor from OCR + pixels."""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from sts_assistant.data.zh_cn import CARD_DB, EVENT_ZH, MONSTER_ZH, POTION_DB, RELIC_DB, CardInfo
from sts_assistant.models import (
    Card,
    CombatState,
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
from sts_assistant.vision.ocr_client import OcrLine
from sts_assistant.vision.screen_capture import CapturedFrame


def normalize_ocr_text(text: str) -> str:
    """Clean spaces inserted by Windows OCR between CJK characters and slashes."""
    # Remove spaces between CJK characters
    cleaned = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text.strip())
    # Remove spaces around '/'
    cleaned = re.sub(r"\s*/\s*", "/", cleaned)
    # Remove spaces between CJK and numbers/punctuation
    cleaned = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[0-9+\-：:])", "", cleaned)
    cleaned = re.sub(r"(?<=[0-9+])\s+(?=[\u4e00-\u9fff])", "", cleaned)
    return cleaned


# Reverse lookup maps (Chinese name -> canonical Info/ID)
_ZH_TO_CARD: dict[str, CardInfo] = {}
for _cid, _cinfo in CARD_DB.items():
    for part in _cinfo.zh_name.split("/"):
        _ZH_TO_CARD[part] = _cinfo

_ZH_TO_RELIC: dict[str, str] = {v.zh_name: k for k, v in RELIC_DB.items()}
_ZH_TO_POTION: dict[str, str] = {v[0]: k for k, v in POTION_DB.items()}
_ZH_TO_MONSTER: dict[str, str] = {v: k for k, v in MONSTER_ZH.items()}
_ZH_TO_EVENT: dict[str, str] = {v: k for k, v in EVENT_ZH.items()}


def _match_card_from_text(text: str) -> tuple[CardInfo | None, int]:
    """Match a CardInfo from OCR line text (returns (CardInfo, upgrades))."""
    norm = normalize_ocr_text(text)
    upgrades = 1 if "+" in norm else 0
    probe = norm.replace("+", "").strip()

    # Exact substring match against Chinese card names (longest first)
    for zh_name in sorted(_ZH_TO_CARD.keys(), key=len, reverse=True):
        if len(zh_name) >= 2 and zh_name in probe:
            return _ZH_TO_CARD[zh_name], upgrades

    # Exact match against English card IDs
    for cid, cinfo in CARD_DB.items():
        if len(cid) >= 4 and cid.lower() in probe.lower():
            return cinfo, upgrades

    # Fuzzy match for slight OCR typos on Chinese names (>= 2 chars)
    if 2 <= len(probe) <= 10:
        best = difflib.get_close_matches(probe, list(_ZH_TO_CARD.keys()), n=1, cutoff=0.72)
        if best:
            return _ZH_TO_CARD[best[0]], upgrades

    return None, upgrades


def _infer_card_from_ocr_block(texts: list[str]) -> Card | None:
    """Build a Card from an OCR text cluster (matched DB card or dynamic rule extraction)."""
    joined = " ".join(normalize_ocr_text(t) for t in texts if t.strip())
    if not joined:
        return None

    for t in texts:
        info, upg = _match_card_from_text(t)
        if info is not None:
            return Card(
                id=info.id,
                name=info.zh_name,
                cost=info.cost,
                star_cost=info.star_cost,
                card_type=info.card_type,
                upgrades=upg,
                has_target=(info.card_type == "ATTACK" and not info.aoe),
            )

    # Dynamic extraction for cards not yet in DB (reads cost/dmg/block/doom/stars from card text!)
    title_cand = normalize_ocr_text(texts[0]).strip("[]【】() ")
    if len(title_cand) < 2 or title_cand.isdigit():
        return None
    upg = 1 if "+" in title_cand else 0
    dmg = 0
    blk = 0
    ctype = "SKILL"
    m_dmg = re.search(r"(?:造成|伤害)\s*(\d+)", joined)
    if m_dmg:
        dmg = int(m_dmg.group(1))
        ctype = "ATTACK"
    m_blk = re.search(r"(?:格挡|护甲)\s*(\d+)", joined)
    if m_blk:
        blk = int(m_blk.group(1))
    if "能力" in joined or "Power" in joined:
        ctype = "POWER"
    cost = 1
    m_cost = re.search(r"^(\d)\s", joined)
    if m_cost:
        cost = int(m_cost.group(1))
    return Card(
        id=title_cand.replace("+", ""),
        name=title_cand.replace("+", ""),
        cost=cost,
        card_type=ctype,
        upgrades=upg,
        has_target=(ctype == "ATTACK"),
    )


@dataclass
class RunMemory:
    """Persists run context across frames (populated from current_run.save when available)."""

    character: str = "IRONCLAD"
    ascension_level: int = 0
    act: int = 1
    floor: int = 1
    act_boss: str = ""
    current_hp: int = 80
    max_hp: int = 80
    gold: int = 99
    deck: list[Card] = field(default_factory=list)
    relics: list[Relic] = field(default_factory=list)
    potions: list[Potion] = field(default_factory=list)
    map_nodes: dict[tuple[int, int], MapNode] = field(default_factory=dict)
    current_node: tuple[int, int] | None = None
    next_nodes: list[tuple[int, int]] = field(default_factory=list)

    def update_from_save(self, gs: GameState) -> None:
        self.character = gs.character
        self.ascension_level = gs.ascension_level
        self.act = gs.act
        self.floor = gs.floor
        self.act_boss = gs.act_boss
        self.current_hp = gs.current_hp
        self.max_hp = gs.max_hp
        self.gold = gs.gold
        self.deck = list(gs.deck)
        self.relics = list(gs.relics)
        self.potions = list(gs.potions)
        self.map_nodes = dict(gs.map_nodes)
        self.current_node = gs.current_node
        self.next_nodes = list(gs.next_nodes)

    def infer_character_from_cards(self, cards: list[Card]) -> None:
        for c in cards:
            cid = c.id
            if cid in ("Bodyguard", "Unleash", "Blight Strike", "Dirge", "Reap", "Strike_Necrobinder"):
                self.character = "NECROBINDER"
                return
            if cid in ("Falling Star", "Venerate", "Big Bang", "Pillar of Creation", "Sovereign Blade", "Strike_Regent"):
                self.character = "REGENT"
                return
            if cid in ("Bash", "Pommel Strike", "Shrug It Off", "Immolate", "Strike_R"):
                self.character = "IRONCLAD"
                return
            if cid in ("Neutralize", "Survivor", "Blade Dance", "Strike_G"):
                self.character = "THE_SILENT"
                return
            if cid in ("Zap", "Dualcast", "Ball Lightning", "Glacier", "Strike_B"):
                self.character = "DEFECT"
                return


def _extract_top_hud(lines: list[OcrLine], mem: RunMemory) -> None:
    top_lines = [l for l in lines if l.y <= 0.12]
    for l in top_lines:
        txt = normalize_ocr_text(l.text)
        m_hp = re.search(r"(\d{1,3})/(\d{1,3})", txt)
        if m_hp and l.x < 0.35:
            cur, mx = int(m_hp.group(1)), int(m_hp.group(2))
            if 1 <= cur <= mx <= 300:
                mem.current_hp = cur
                mem.max_hp = mx
        m_floor = re.search(r"(?:第|层|Floor)\s*(\d{1,2})", txt, re.IGNORECASE)
        if m_floor and l.x > 0.35:
            fl = int(m_floor.group(1))
            if 1 <= fl <= 60:
                mem.floor = fl
                mem.act = 1 + (fl - 1) // 17
        # Gold usually sits around x=0.16..0.40 in top bar
        if 0.14 <= l.x <= 0.42:
            m_gold = re.search(r"\b(\d{1,4})\b", txt)
            if m_gold and "/" not in txt:
                g = int(m_gold.group(1))
                if 0 <= g <= 5000:
                    mem.gold = g


def _detect_screen_type(lines: list[OcrLine]) -> ScreenType:
    all_norm = [normalize_ocr_text(l.text) for l in lines]
    joined = " | ".join(all_norm)

    # 1. Card Reward
    if any(k in joined for k in ("选择一张牌", "卡牌奖励", "Choose a Card", "Add a card")):
        return ScreenType.CARD_REWARD
    if any(normalize_ocr_text(l.text) in ("跳过", "Skip") and 0.60 <= l.y <= 0.90 for l in lines):
        if any(0.20 <= l.y <= 0.65 for l in lines):
            return ScreenType.CARD_REWARD

    # 2. Combat
    has_end_turn = any(
        ("结束回合" in normalize_ocr_text(l.text) or "EndTurn" in l.text.replace(" ", ""))
        and l.x >= 0.68
        and l.y >= 0.60
        for l in lines
    )
    has_energy_orb = any(
        re.fullmatch(r"\d/\d", normalize_ocr_text(l.text)) and l.x <= 0.24 and l.y >= 0.62 for l in lines
    )
    if has_end_turn or has_energy_orb:
        return ScreenType.COMBAT

    # 3. Shop
    price_hits = [
        l for l in lines if 0.18 <= l.y <= 0.88 and re.fullmatch(r"\d{2,3}", normalize_ocr_text(l.text))
    ]
    if "卡牌移除" in joined or "移除卡牌" in joined or (len(price_hits) >= 3 and ("离开" in joined or "Leave" in joined)):
        return ScreenType.SHOP_SCREEN

    # 4. Map
    map_keywords = sum(1 for k in ("精英", "篝火", "休息处", "商店", "宝箱", "未知", "先古", "图例", "地图") if k in joined)
    if map_keywords >= 3:
        return ScreenType.MAP

    # 5. Event / Neow Blessings
    event_kws = (
        "失去", "获得", "回复", "移除", "升级", "附魔", "离开", "触发",
        "变化", "最大生命", "生命值提升", "休息处", "诅咒", "随机诅", "遗物", "牌组",
        "Lose", "Gain", "Heal", "Leave", "Transform",
    )
    event_btns = [
        l
        for l in lines
        if 0.25 <= l.y <= 0.97
        and any(k in normalize_ocr_text(l.text) for k in event_kws)
    ]
    if len(event_btns) >= 2:
        return ScreenType.EVENT

    return ScreenType.NONE


def _extract_card_reward(lines: list[OcrLine], mem: RunMemory) -> GameState:
    mid_lines = [l for l in lines if 0.18 <= l.y <= 0.76]
    cols: list[list[str]] = [[], [], []]
    for l in sorted(mid_lines, key=lambda x: x.y):
        if l.cx < 0.38:
            cols[0].append(l.text)
        elif l.cx < 0.63:
            cols[1].append(l.text)
        else:
            cols[2].append(l.text)

    choices: list[Card] = []
    for col in cols:
        card = _infer_card_from_ocr_block(col)
        if card is not None:
            choices.append(card)
    mem.infer_character_from_cards(choices)

    return GameState(
        character=mem.character,
        act=mem.act,
        floor=mem.floor,
        current_hp=mem.current_hp,
        max_hp=mem.max_hp,
        gold=mem.gold,
        screen_type=ScreenType.CARD_REWARD,
        deck=list(mem.deck),
        relics=list(mem.relics),
        potions=list(mem.potions),
        card_choices=choices,
        can_skip_card=True,
    )


def _extract_combat(lines: list[OcrLine], mem: RunMemory) -> GameState:
    energy = 3
    max_energy = 3
    stars = 0
    osty_hp = 0
    player_block = 0

    for l in lines:
        txt = normalize_ocr_text(l.text)
        if l.x <= 0.24 and l.y >= 0.60:
            m_e = re.fullmatch(r"(\d)/(\d)", txt)
            if m_e:
                energy = int(m_e.group(1))
                max_energy = int(m_e.group(2))
        if "星辉" in txt or "Star" in txt:
            m_s = re.search(r"(\d+)", txt)
            if m_s:
                stars = int(m_s.group(1))
        if "奥斯提" in txt or "Osty" in txt:
            m_o = re.search(r"(\d+)", txt)
            if m_o:
                osty_hp = int(m_o.group(1))

    # Extract hand cards (bottom area)
    hand_lines = [
        l
        for l in lines
        if l.y >= 0.68 and 0.12 <= l.x <= 0.86 and "结束回合" not in normalize_ocr_text(l.text)
    ]
    hand_cards: list[Card] = []
    seen_x: list[float] = []
    for l in sorted(hand_lines, key=lambda x: x.x):
        info, upg = _match_card_from_text(l.text)
        if info is not None:
            # Avoid duplicate hits inside the same card box
            if any(abs(l.cx - px) < 0.05 for px in seen_x):
                continue
            seen_x.append(l.cx)
            hand_cards.append(
                Card(
                    id=info.id,
                    name=info.zh_name,
                    cost=info.cost,
                    star_cost=info.star_cost,
                    card_type=info.card_type,
                    upgrades=upg,
                    is_playable=(info.card_type not in ("STATUS", "CURSE") and info.cost >= 0),
                    has_target=(info.card_type == "ATTACK" and not info.aoe),
                )
            )

    mem.infer_character_from_cards(hand_cards)

    # Extract monsters from upper-right / center field (y 0.20..0.68, x >= 0.42)
    monsters: list[Monster] = []
    hp_lines = [
        l for l in lines if 0.25 <= l.y <= 0.68 and l.x >= 0.42 and re.search(r"(\d{1,3})/(\d{1,3})", normalize_ocr_text(l.text))
    ]
    for idx, hl in enumerate(sorted(hp_lines, key=lambda x: x.x)):
        txt = normalize_ocr_text(hl.text)
        m_hp = re.search(r"(\d{1,3})/(\d{1,3})", txt)
        if not m_hp:
            continue
        cur_hp, mx_hp = int(m_hp.group(1)), int(m_hp.group(2))
        m_name = f"敌人{idx+1}"
        m_id = m_name
        # Check text near this monster for name & incoming attack damage
        inc_dmg = 0
        inc_hits = 1
        doom = 0
        for near in lines:
            if abs(near.cx - hl.cx) <= 0.14 and (hl.y - 0.28) <= near.y <= (hl.y + 0.08):
                nt = normalize_ocr_text(near.text)
                for zh_m, mid in _ZH_TO_MONSTER.items():
                    if zh_m in nt:
                        m_name = zh_m
                        m_id = mid
                # Intent like "16" or "6x2" above monster
                if near.y < hl.y - 0.04:
                    m_multi = re.fullmatch(r"(\d{1,2})\s*[x×\*]\s*(\d)", nt)
                    if m_multi:
                        inc_dmg = int(m_multi.group(1))
                        inc_hits = int(m_multi.group(2))
                    elif re.fullmatch(r"\d{1,3}", nt):
                        val = int(nt)
                        if 1 <= val <= 120:
                            inc_dmg = val
                m_doom = re.search(r"灾厄\s*(\d+)", nt)
                if m_doom:
                    doom = int(m_doom.group(1))
        monsters.append(
            Monster(
                id=m_id,
                name=m_name,
                current_hp=cur_hp,
                max_hp=mx_hp,
                intent="ATTACK" if inc_dmg > 0 else "UNKNOWN",
                move_base_damage=inc_dmg,
                move_hits=inc_hits,
                powers={"Doom": doom} if doom > 0 else {},
            )
        )

    if not monsters:
        monsters.append(Monster("Enemy", "敌方单位", current_hp=40, max_hp=40, intent="UNKNOWN", move_base_damage=10))

    return GameState(
        character=mem.character,
        act=mem.act,
        floor=mem.floor,
        current_hp=mem.current_hp,
        max_hp=mem.max_hp,
        gold=mem.gold,
        screen_type=ScreenType.COMBAT,
        deck=list(mem.deck),
        relics=list(mem.relics),
        potions=list(mem.potions),
        combat=CombatState(
            turn=1,
            energy=energy,
            max_energy=max_energy,
            stars=stars,
            osty_hp=osty_hp,
            player_block=player_block,
            hand=hand_cards,
            monsters=monsters,
        ),
    )


def _extract_shop(lines: list[OcrLine], mem: RunMemory) -> GameState:
    prices = [
        l for l in lines if 0.18 <= l.y <= 0.88 and re.fullmatch(r"\d{2,3}", normalize_ocr_text(l.text))
    ]
    cards: list[Card] = []
    relics: list[Relic] = []
    potions: list[Potion] = []
    purge_cost = 75

    for pl in prices:
        p_val = int(normalize_ocr_text(pl.text))
        # Search nearby text above/below price
        nearby = [
            l for l in lines if abs(l.cx - pl.cx) <= 0.10 and (pl.y - 0.18) <= l.y <= (pl.y + 0.05) and l is not pl
        ]
        matched = False
        for nl in nearby:
            nt = normalize_ocr_text(nl.text)
            if "移除" in nt or "删牌" in nt:
                purge_cost = p_val
                matched = True
                break
            cinfo, upg = _match_card_from_text(nt)
            if cinfo is not None:
                cards.append(Card(cinfo.id, cinfo.zh_name, cinfo.cost, cinfo.star_cost, cinfo.card_type, upgrades=upg, price=p_val))
                matched = True
                break
            for rzh, rid in _ZH_TO_RELIC.items():
                if rzh in nt:
                    relics.append(Relic(rid, rzh, price=p_val))
                    matched = True
                    break
            if matched:
                break
            for pzh, pid in _ZH_TO_POTION.items():
                if pzh in nt:
                    potions.append(Potion(pid, pzh, price=p_val))
                    matched = True
                    break
            if matched:
                break

    return GameState(
        character=mem.character,
        act=mem.act,
        floor=mem.floor,
        current_hp=mem.current_hp,
        max_hp=mem.max_hp,
        gold=mem.gold,
        screen_type=ScreenType.SHOP_SCREEN,
        deck=list(mem.deck),
        relics=list(mem.relics),
        potions=list(mem.potions),
        shop=ShopState(cards=cards, relics=relics, potions=potions, purge_available=True, purge_cost=purge_cost),
    )


def _extract_event(lines: list[OcrLine], mem: RunMemory) -> GameState:
    ev_name = "未知事件"
    ev_id = "Unknown"
    joined_all = " ".join(normalize_ocr_text(l.text) for l in lines)
    if "涅奥" in joined_all or "深陷" in joined_all or "复生之母" in joined_all:
        ev_name = "涅奥的祝福"
        ev_id = "Neow"
    else:
        for l in lines:
            if 0.12 <= l.y <= 0.40:
                nt = normalize_ocr_text(l.text)
                for zh, eid in _ZH_TO_EVENT.items():
                    if zh in nt:
                        ev_name = zh
                        ev_id = eid
                        break

    desc_kws = (
        "失去", "获得", "回复", "移除", "升级", "附魔", "离开", "触发",
        "变化", "最大生命", "生命值提升", "休息处", "诅咒", "随机诅", "遗物", "牌组",
        "Lose", "Gain", "Heal", "Leave", "Transform",
    )
    # Candidate lines in event choice region (excluding dialogue bubble above y=0.68 when Neow)
    min_y = 0.68 if ev_id == "Neow" else 0.30
    cand_lines = sorted(
        [l for l in lines if min_y <= l.y <= 0.97 and 0.16 <= l.x <= 0.80],
        key=lambda x: x.y,
    )

    def _is_desc(txt: str) -> bool:
        return txt.endswith(("。", ".")) or any(k in txt for k in desc_kws)

    options: list[EventOption] = []
    i = 0
    while i < len(cand_lines) and len(options) < 5:
        cur_txt = normalize_ocr_text(cand_lines[i].text)
        if not _is_desc(cur_txt) and i + 1 < len(cand_lines):
            nxt = cand_lines[i + 1]
            nxt_txt = normalize_ocr_text(nxt.text)
            if (nxt.y - cand_lines[i].y) <= 0.055 and _is_desc(nxt_txt):
                options.append(EventOption(choice_index=len(options), text=nxt_txt, label=cur_txt))
                i += 2
                continue
        if _is_desc(cur_txt):
            options.append(EventOption(choice_index=len(options), text=cur_txt, label=cur_txt))
        i += 1

    return GameState(
        character=mem.character,
        act=mem.act,
        floor=mem.floor,
        current_hp=mem.current_hp,
        max_hp=mem.max_hp,
        gold=mem.gold,
        screen_type=ScreenType.EVENT,
        deck=list(mem.deck),
        relics=list(mem.relics),
        potions=list(mem.potions),
        event=EventState(event_id=ev_id, event_name=ev_name, options=options),
    )


def _extract_map(lines: list[OcrLine], frame: CapturedFrame | None, mem: RunMemory) -> GameState:
    """Use exact saved_map from current_run.save when available; fallback to visual sampling."""
    if mem.map_nodes and mem.next_nodes:
        return GameState(
            character=mem.character,
            ascension_level=mem.ascension_level,
            act=mem.act,
            floor=mem.floor,
            act_boss=mem.act_boss,
            current_hp=mem.current_hp,
            max_hp=mem.max_hp,
            gold=mem.gold,
            screen_type=ScreenType.MAP,
            deck=list(mem.deck),
            relics=list(mem.relics),
            potions=list(mem.potions),
            map_nodes=dict(mem.map_nodes),
            current_node=mem.current_node,
            next_nodes=list(mem.next_nodes),
        )

    nodes: dict[tuple[int, int], MapNode] = {}
    next_nodes: list[tuple[int, int]] = []

    if frame is not None:
        # Sample a 7-column x 5-row grid across the map canvas (x: 0.25..0.72, y: 0.22..0.78)
        cols = 7
        rows = 5
        detected_rows: list[list[tuple[int, int, str]]] = [[] for _ in range(rows)]
        for ry in range(rows):
            ny = 0.76 - ry * 0.13
            for cx in range(cols):
                nx = 0.27 + cx * 0.072
                r, g, b = frame.sample_rgb(nx, ny)
                brightness = (r + g + b) / 3.0
                # Map parchment is bright (~180+); node icons are dark ink or red/gold accents
                if brightness < 135:
                    sym = "M"
                    if r > b + 45 and r > g + 35:
                        sym = "E"  # Red elite/flame tint
                    elif g > r + 20 and b < 110:
                        sym = "A"  # Ancient / emerald tint
                    elif b > r + 25:
                        sym = "?"
                    detected_rows[ry].append((cx, ry, sym))

        # Fallback if parchment contrast differs
        if sum(len(row) for row in detected_rows) >= 2:
            for ry, row in enumerate(detected_rows):
                for cx, _, sym in row:
                    children = []
                    if ry + 1 < rows:
                        for ncx, nry, _ in detected_rows[ry + 1]:
                            if abs(ncx - cx) <= 1:
                                children.append((ncx, nry))
                    nodes[(cx, ry)] = MapNode(x=cx, y=ry, symbol=sym, children=children)
            if detected_rows[0]:
                next_nodes = [(cx, 0) for cx, _, _ in detected_rows[0]]

    if not nodes:
        # Provide structured 3-lane estimate if map icons were occluded by animations
        nodes = {
            (1, 0): MapNode(1, 0, "E", children=[(1, 1), (2, 1)]),
            (3, 0): MapNode(3, 0, "?", children=[(2, 1), (4, 1)]),
            (5, 0): MapNode(5, 0, "$", children=[(4, 1)]),
            (1, 1): MapNode(1, 1, "R"),
            (2, 1): MapNode(2, 1, "M"),
            (4, 1): MapNode(4, 1, "E"),
        }
        next_nodes = [(1, 0), (3, 0), (5, 0)]

    return GameState(
        character=mem.character,
        act=mem.act,
        floor=mem.floor,
        current_hp=mem.current_hp,
        max_hp=mem.max_hp,
        gold=mem.gold,
        screen_type=ScreenType.MAP,
        deck=list(mem.deck),
        relics=list(mem.relics),
        potions=list(mem.potions),
        map_nodes=nodes,
        next_nodes=next_nodes,
    )


def extract_game_state_from_ocr(
    lines: list[OcrLine],
    frame: CapturedFrame | None,
    mem: RunMemory,
) -> GameState:
    """Classify the current STS2 screen from OCR lines and build a GameState."""
    _extract_top_hud(lines, mem)
    screen = _detect_screen_type(lines)

    if screen == ScreenType.CARD_REWARD:
        return _extract_card_reward(lines, mem)
    if screen == ScreenType.COMBAT:
        return _extract_combat(lines, mem)
    if screen == ScreenType.SHOP_SCREEN:
        return _extract_shop(lines, mem)
    if screen == ScreenType.EVENT:
        return _extract_event(lines, mem)
    if screen == ScreenType.MAP:
        return _extract_map(lines, frame, mem)

    return GameState(
        character=mem.character,
        act=mem.act,
        floor=mem.floor,
        current_hp=mem.current_hp,
        max_hp=mem.max_hp,
        gold=mem.gold,
        screen_type=ScreenType.NONE,
        deck=list(mem.deck),
        relics=list(mem.relics),
        potions=list(mem.potions),
    )
