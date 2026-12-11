"""Pure-Python stdlib binary OBS Frame encoder (32-table Calc6 schema) for zero-mod SpireNet inference.

Encodes a read-only ClrMD GameState snapshot directly into the exact little-endian int32 binary
format expected by SpireAdvisor's ``advisor_server.py`` (reset_flags = 134216475, 32 tables 0..31).
Zero third-party dependencies (uses only struct, json, pathlib, collections).
"""
from __future__ import annotations

import json
import os
import re
import struct
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sts_assistant.data.zh_cn import get_card_info, get_monster_zh, get_potion_zh_and_score, get_relic_info
from sts_assistant.models import GameState, ScreenType

# Protocol constants matching spire/schema.py (schema v1, Calc6)
SCHEMA_VERSION = 1
FRAME_MAGIC = 0x424F5053  # "SPOB"
HEADER_LEN = 16
GLOBAL_LEN = 64
N_BASE_TABLES = 16
DIR_STRIDE = 5
WORD = 4
DATA_OFFSET = (HEADER_LEN + GLOBAL_LEN + N_BASE_TABLES * DIR_STRIDE) * WORD  # 640

FNV_OFFSET_BASIS = 2166136261
FNV_PRIME = 16777619

# Confirmed v0.114.0/v0.115.0 SpireNet v2.2 Calc6 constants
DEFAULT_VOCAB_HASH = -2099757099
DEFAULT_CATALOG_HASH = -1799481386
CALC6_RESET_FLAGS = 134216475

# Base table column widths (tables 0..15)
BASE_N_COLS = (32, 25, 8, 16, 10, 10, 9, 7, 5, 3, 6, 2, 14, 6, 6, 7)

# Trailer table specs (tid, n_cols) in exact wire order for Calc6 (tables 16..31)
TRAILER_SPECS: tuple[tuple[int, int], ...] = (
    (16, 17),  # FORECAST
    (17, 11),  # TURN
    (18, 5),   # FOE
    (19, 12),  # ROUTE
    (20, 7),   # STRUCT_REF
    (21, 12),  # PUB_RUN
    (22, 13),  # PUB_CARD_META
    (23, 5),   # PUB_FOE_PASSIVE
    (24, 6),   # PUB_CARD_ROW_EXTRA
    (25, 7),   # PUB_MAP_NODE_ODDS
    (26, 8),   # PUB_PARENT_MENU
    (27, 17),  # POT_CALC
    (28, 8),   # CARD_X_CALC
    (29, 11),  # FOE_CALC5
    (30, 14),  # FOE_CALC6
    (31, 20),  # TURN_CALC6
)

# Tables that carry (var_off, var_cnt) columns: table_id -> var_off_col
VAR_OFF_COLS = {1: 20, 4: 7, 6: 7, 7: 5, 12: 10}

# Decision Kinds
KIND_MAP = 1
KIND_COMBAT = 2
KIND_CARD_SELECT = 3
KIND_REWARD = 4
KIND_CARD_REWARD = 5
KIND_EVENT = 6
KIND_SHOP = 7
KIND_REST = 8

# CardSelectSub
SUB_SIMPLE_GRID = 1
SUB_DECK_UPGRADE = 7
SUB_DECK_TRANSFORM = 8
SUB_DECK_ENCHANT = 9
SUB_DECK_REMOVAL = 10
SUB_DECK_GENERIC = 11
SUB_CHOOSE_A_CARD = 12

# Zones
ZONE_HAND = 1
ZONE_DRAW = 2
ZONE_DISCARD = 3
ZONE_EXHAUST = 4
ZONE_DECK = 6
ZONE_CHOICE = 7
ZONE_OFFER = 8

# Verbs
VERB_END_TURN = 1
VERB_PLAY_CARD = 3
VERB_USE_POTION = 4
VERB_TRAVEL = 6
VERB_SELECT_CARD = 7
VERB_SKIP = 10
VERB_CHOOSE_OPTION = 11
VERB_PICK_OFFER_CARD = 12
VERB_PROCEED = 13

# Potion IDs that target a single enemy in STS2
_TARGETED_POTIONS = frozenset({
    "FIRE_POTION", "FEAR_POTION", "VULNERABLE_POTION", "WEAK_POTION",
    "POISON_POTION", "DOOM_POTION", "BEETLE_JUICE", "POWDERED_DEMISE",
    "POTION_SHAPED_ROCK",
})

_NON_COMBAT_POTIONS = frozenset({
    "FAIRY_IN_A_BOTTLE", "FRUIT_JUICE", "ENTROPIC_BREW",
})

_REST_ID_ZH = {
    "HEAL": "休息回血",
    "SMITH": "锻造升级卡牌",
    "CLONE": "复制附魔牌",
    "DIG": "挖掘随机遗物",
    "LIFT": "举重（力量+1）",
    "COOK": "烹饪",
    "HATCH": "孵化",
    "MEND": "修补",
    "EVOLVE": "进化",
    "KINDLE": "点燃",
    "RESTORE": "恢复",
}

_MAP_SYM_TO_PT = {
    "?": "Unknown",
    "$": "Shop",
    "T": "Treasure",
    "R": "RestSite",
    "M": "Monster",
    "E": "Elite",
    "B": "Boss",
    "A": "Ancient",
}

_MAP_SYM_ZH = {
    "M": "普通战斗",
    "E": "精英战斗",
    "R": "篝火",
    "$": "商店",
    "?": "未知事件",
    "T": "宝箱",
    "B": "关底Boss",
    "A": "先古之民",
}


def _to_upper_snake(raw: str, prefix: str = "") -> str:
    if not raw:
        return ""
    s = raw.strip()
    if prefix and s.upper().startswith(prefix.upper()):
        s = s[len(prefix):]
    if "." in s and s.split(".", 1)[0].isupper():
        s = s.split(".", 1)[1]
    s = re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").upper()
    return s


def _fnv1a32_i32(data: bytes) -> int:
    h = FNV_OFFSET_BASIS
    for b in data:
        h = ((h ^ b) * FNV_PRIME) & 0xFFFFFFFF
    return h - 0x100000000 if h >= 0x80000000 else h


def _norm_power_key(raw: str) -> str:
    """Normalize any power ID (e.g. 'POWER.VULNERABLE_POWER', 'Vulnerable', 'SHRINK_POWER') -> 'VULNERABLE' / 'SHRINK'."""
    s = _to_upper_snake(raw, "POWER.")
    if s.endswith("_POWER"):
        s = s[:-6]
    if s == "WEAKENED":
        s = "WEAK"
    return s


def _knapsack_max(items: list[tuple[int, int, int]], energy: int, stars: int) -> int:
    """Exact 0/1 knapsack over (energy_cost, star_cost, value) with free items (cost=0) always included."""
    free_val = 0
    paid: list[tuple[int, int, int]] = []
    for ec, sc, val in items:
        if val <= 0:
            continue
        if ec <= 0 and sc <= 0:
            free_val += val
        elif ec <= energy and sc <= stars:
            paid.append((max(0, ec), max(0, sc), val))
    if not paid:
        return free_val
    max_e = min(max(0, energy), 20)
    max_s = min(max(0, stars), 12)
    dp = [[0] * (max_s + 1) for _ in range(max_e + 1)]
    for ec, sc, val in paid:
        for e in range(max_e, ec - 1, -1):
            row_cur = dp[e]
            row_prev = dp[e - ec]
            for s in range(max_s, sc - 1, -1):
                cand = row_prev[s - sc] + val
                if cand > row_cur[s]:
                    row_cur[s] = cand
    return free_val + dp[max_e][max_s]


def _pack_table_i32(rows: list[list[int]], n_cols: int) -> bytes:
    if not rows:
        return b""
    flat: list[int] = []
    for r in rows:
        if len(r) < n_cols:
            flat.extend(r)
            flat.extend([0] * (n_cols - len(r)))
        else:
            flat.extend(r[:n_cols])
    return struct.pack(f"<{len(flat)}i", *flat)


@dataclass
class ActionLabel:
    title: str
    subtitle: str
    kind: str  # "play", "potion", "end_turn", "draft", "skip", "map", "shop", "event", "rest", "select", "proceed"
    coords: tuple[int, int] | None = None


class SpireNetVocab:
    """Lightweight pure-stdlib loader for SpireAdvisor vocab.json + catalog.json."""

    def __init__(self, vocab_dir: Path) -> None:
        self.vocab_dir = vocab_dir
        self.vocab_hash = DEFAULT_VOCAB_HASH
        self.catalog_hash = DEFAULT_CATALOG_HASH
        self.index: dict[str, dict[str, int]] = {}
        self.card_catalog: dict[str, dict[str, Any]] = {}
        self.potion_catalog: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        vp = self.vocab_dir / "vocab.json"
        if not vp.exists():
            return
        vdata = json.loads(vp.read_text(encoding="utf-8"))
        cats = vdata.get("categories", {})
        for cat, body in cats.items():
            entries = body["entries"] if isinstance(body, dict) else body
            self.index[cat] = {str(e): i for i, e in enumerate(entries)}
        cp = self.vocab_dir / "catalog.json"
        if cp.exists():
            cdata = json.loads(cp.read_text(encoding="utf-8"))
            ccats = cdata.get("categories", {})
            # Build name -> catalog entry map for cards and potions
            card_entries = cats.get("card", {}).get("entries", []) if isinstance(cats.get("card"), dict) else cats.get("card", [])
            for idx_s, levels in ccats.get("card", {}).items():
                idx = int(idx_s)
                if 0 < idx < len(card_entries) and isinstance(levels, list) and levels:
                    self.card_catalog[card_entries[idx]] = levels[0]
            pot_entries = cats.get("potion", {}).get("entries", []) if isinstance(cats.get("potion"), dict) else cats.get("potion", [])
            for idx_s, rec in ccats.get("potion", {}).items():
                idx = int(idx_s)
                if 0 < idx < len(pot_entries) and isinstance(rec, dict):
                    self.potion_catalog[pot_entries[idx]] = rec

    def vid(self, category: str, name: str, *, fallback_unk: bool = True) -> int:
        if not name:
            return 0
        tbl = self.index.get(category)
        if not tbl:
            return 0
        val = tbl.get(name)
        if val is not None:
            return val
        up = name.upper()
        val = tbl.get(up)
        if val is not None:
            return val
        return 1 if fallback_unk else 0

    def power_id(self, raw_id: str) -> int:
        s = _to_upper_snake(raw_id, "POWER.")
        if not s:
            return 0
        tbl = self.index.get("power", {})
        if s in tbl:
            return tbl[s]
        if not s.endswith("_POWER") and (s + "_POWER") in tbl:
            return tbl[s + "_POWER"]
        # Common STS1/STS2 aliases
        aliases = {
            "WEAKENED": "WEAK_POWER",
            "WEAK": "WEAK_POWER",
            "STRENGTH": "STRENGTH_POWER",
            "DEXTERITY": "DEXTERITY_POWER",
            "VULNERABLE": "VULNERABLE_POWER",
            "FRAIL": "FRAIL_POWER",
            "POISON": "POISON_POWER",
            "ARTIFACT": "ARTIFACT_POWER",
            "BUFFER": "BUFFER_POWER",
            "INTANGIBLE": "INTANGIBLE_POWER",
            "PLATING": "PLATING_POWER",
            "THORNS": "THORNS_POWER",
            "FOCUS": "FOCUS_POWER",
            "DOOM": "DOOM_POWER",
            "NO_DRAW": "NO_DRAW_POWER",
            "NO_BLOCK": "NO_BLOCK_POWER",
            "ENTANGLED": "ENTANGLED_POWER",
            "HARD_TO_KILL": "HARD_TO_KILL_POWER",
            "DISINTEGRATION": "DISINTEGRATION_POWER",
        }
        if s in aliases and aliases[s] in tbl:
            return tbl[aliases[s]]
        return 1

    def card_id(self, raw_id: str, char_key: str = "") -> int:
        s = _to_upper_snake(raw_id, "CARD.")
        if not s:
            return 0
        tbl = self.index.get("card", {})
        if s in tbl:
            return tbl[s]
        # Map Strike_R -> STRIKE_IRONCLAD etc.
        strike_map = {
            "STRIKE_R": "STRIKE_IRONCLAD", "DEFEND_R": "DEFEND_IRONCLAD",
            "STRIKE_G": "STRIKE_SILENT", "DEFEND_G": "DEFEND_SILENT",
            "STRIKE_B": "STRIKE_DEFECT", "DEFEND_B": "DEFEND_DEFECT",
            "ASCENDERSBANE": "ASCENDERS_BANE",
        }
        if s in strike_map and strike_map[s] in tbl:
            return tbl[strike_map[s]]
        if s in ("STRIKE", "DEFEND") and char_key:
            cand = f"{s}_{char_key}"
            if cand in tbl:
                return tbl[cand]
        return 1

    def orb_id(self, raw_id: str) -> int:
        s = _to_upper_snake(raw_id, "ORB.")
        if not s:
            return 0
        tbl = self.index.get("orb", {})
        if s in tbl:
            return tbl[s]
        if not s.endswith("_ORB") and (s + "_ORB") in tbl:
            return tbl[s + "_ORB"]
        return 1


def find_spirenet_runtime_dir() -> Path | None:
    """Locate SpireNetRuntime directory (env override or D:\\SpireNetRuntime)."""
    env = os.environ.get("SPIRENET_RUNTIME_DIR", "").strip()
    if env:
        p = Path(env)
        if (p / "spire-advisor" / "vocab" / "vocab.json").exists():
            return p
    for cand in (Path(r"D:\SpireNetRuntime"), Path.home() / "SpireNetRuntime"):
        if (cand / "spire-advisor" / "vocab" / "vocab.json").exists():
            return cand
    return None


class SpireNetFrameBuilder:
    """Builds exact 32-table Calc6 binary OBS frames from live GameState snapshots."""

    def __init__(self, vocab: SpireNetVocab) -> None:
        self.v = vocab
        self._episode_id = 1
        self._step_id = 0

    def _char_key(self, raw_char: str) -> str:
        s = _to_upper_snake(raw_char, "CHARACTER.")
        if s == "THE_SILENT":
            return "SILENT"
        if s == "THE_IRONCLAD":
            return "IRONCLAD"
        if s == "THE_DEFECT":
            return "DEFECT"
        if s == "THE_NECROBINDER":
            return "NECROBINDER"
        if s == "THE_REGENT":
            return "REGENT"
        if s == "THE_FOOL":
            return "FOOL"
        return s or "IRONCLAD"

    def build(self, state: GameState) -> tuple[bytes, list[ActionLabel], int] | None:
        """Build (frame_bytes, action_labels, decision_kind) for supported screens, or None."""
        screen = state.screen_type
        if screen not in (
            ScreenType.COMBAT,
            ScreenType.CARD_REWARD,
            ScreenType.MAP,
            ScreenType.SHOP_SCREEN,
            ScreenType.EVENT,
            ScreenType.REST,
            ScreenType.DECK_SELECT,
        ):
            return None
        if screen == ScreenType.DECK_SELECT and state.deck_select and state.deck_select.mode.upper() == "POTION_REWARD":
            # SpireNet handles potion rewards via REWARD screen, not DECK_SELECT; keep our exact swap solver
            return None

        self._step_id += 1
        raw = state.raw_extra or {}
        char_key = self._char_key(raw.get("class") or state.character)
        in_combat = screen == ScreenType.COMBAT and state.combat is not None
        cs_raw = raw.get("combat_state") or {}
        cs_player = cs_raw.get("player") or {}
        ss_raw = raw.get("screen_state") or {}

        # 16 base tables
        tables: list[list[list[int]]] = [[] for _ in range(N_BASE_TABLES)]
        # Staged VARS: list of [owner_table, owner_row, target_row, var_id, shown, base, enchanted, flags]
        vars_staged: list[list[int]] = []
        # 16 trailer tables (indexed 0..15 corresponding to table IDs 16..31)
        trailers: list[list[list[int]]] = [[] for _ in range(len(TRAILER_SPECS))]
        glob = [0] * GLOBAL_LEN

        # Helper to add var row
        def add_var(ot: int, orow: int, trow: int, vname: str, shown: int, base: int, ench: int = 0, flags: int = 0) -> None:
            vid = self.v.vid("var_name", vname, fallback_unk=False)
            if vid > 0:
                vars_staged.append([ot, orow, trow, vid, int(shown), int(base), int(ench), int(flags)])

        # --- Determine Decision Kind & SubKind ---
        kind = KIND_COMBAT
        kind_sub = 0
        if screen == ScreenType.COMBAT:
            kind = KIND_COMBAT
        elif screen == ScreenType.CARD_REWARD:
            kind = KIND_CARD_REWARD
        elif screen == ScreenType.MAP:
            kind = KIND_MAP
        elif screen == ScreenType.SHOP_SCREEN:
            kind = KIND_SHOP
        elif screen == ScreenType.EVENT:
            kind = KIND_EVENT
        elif screen == ScreenType.REST:
            kind = KIND_REST
        elif screen == ScreenType.DECK_SELECT:
            kind = KIND_CARD_SELECT
            mode = (state.deck_select.mode if state.deck_select else "").upper()
            sub_map = {
                "ENCHANT": SUB_DECK_ENCHANT,
                "UPGRADE": SUB_DECK_UPGRADE,
                "TRANSFORM": SUB_DECK_TRANSFORM,
                "REMOVE": SUB_DECK_REMOVAL,
                "DUPLICATE": SUB_DECK_GENERIC,
                "ADD_CARD": SUB_SIMPLE_GRID,
                "CHOOSE_CARD": SUB_CHOOSE_A_CARD,
                "CHOOSE_DEBUFF": SUB_CHOOSE_A_CARD,
            }
            kind_sub = sub_map.get(mode, SUB_DECK_GENERIC)

        # --- GLOBAL vector ---
        glob[0] = kind
        glob[1] = kind_sub
        glob[2] = 1  # N_SEATS (always encode acting local seat as 0 for single-player RL policy!)
        glob[3] = 0  # VIEW_MODE = TEAM
        glob[4] = 0  # VIEW_SEAT
        glob[5] = 0  # ACTING_SEAT
        glob[6] = max(0, int(state.ascension_level))
        gm_int = int(raw.get("game_mode", 1) or 1)
        gm_name = {0: "None", 1: "Standard", 2: "Daily", 3: "Dread", 4: "Blitz"}.get(gm_int, "Standard")
        glob[7] = self.v.vid("enum:GameMode", gm_name)
        glob[8] = max(0, int(state.act) - 1)  # ACT_INDEX (0-based)
        act_raw = _to_upper_snake(str(raw.get("act_id", "")), "ACT.")
        if not act_raw:
            act_raw = {1: "OVERGROWTH", 2: "HIVE", 3: "GLORY"}.get(state.act, "OVERGROWTH")
        glob[9] = self.v.vid("act", act_raw)
        glob[10] = max(1, int(state.floor))
        glob[11] = max(1, int(state.floor) + max(0, state.act - 1) * 16)
        glob[13] = state.current_node[1] if state.current_node else -1
        glob[14] = state.current_node[0] if state.current_node else -1
        room_str = str(raw.get("room_type", ""))
        room_enum = "Monster"
        if "Boss" in room_str:
            room_enum = "Boss"
        elif "Elite" in room_str:
            room_enum = "Elite"
        elif "Shop" in room_str or "Merchant" in room_str or screen == ScreenType.SHOP_SCREEN:
            room_enum = "Shop"
        elif "Rest" in room_str or screen == ScreenType.REST:
            room_enum = "RestSite"
        elif "Event" in room_str or screen == ScreenType.EVENT:
            room_enum = "Event"
        elif "Treasure" in room_str:
            room_enum = "Treasure"
        elif screen == ScreenType.MAP:
            room_enum = "Map"
        glob[15] = self.v.vid("enum:RoomType", room_enum)
        boss_raw = _to_upper_snake(str(raw.get("boss_encounter", "")), "ENCOUNTER.")
        boss2_raw = _to_upper_snake(str(raw.get("second_boss_encounter", "")), "ENCOUNTER.")
        anc_raw = _to_upper_snake(str(raw.get("ancient_event", "")), "EVENT.")
        glob[16] = self.v.vid("encounter", boss_raw, fallback_unk=False) if boss_raw else 0
        glob[17] = self.v.vid("encounter", boss2_raw, fallback_unk=False) if boss2_raw else 0
        glob[18] = self.v.vid("event", anc_raw, fallback_unk=False) if anc_raw else 0
        glob[19] = 1 if in_combat else 0
        if in_combat and state.combat is not None:
            glob[20] = max(1, int(cs_raw.get("round_number", state.combat.turn) or 1))
            glob[21] = self.v.vid("enum:CombatSide", "Player")
            glob[22] = self.v.vid("enum:PlayerTurnPhase", "Play")
        glob[43] = 1  # PLAYERS_ALIVE
        norm_v = int(raw.get("normal_visited", 0) or 0)
        elit_v = int(raw.get("elite_visited", 0) or 0)
        boss_v = int(raw.get("boss_visited", 0) or 0)
        glob[44] = norm_v + elit_v + boss_v
        glob[45] = elit_v
        glob[46] = boss_v
        glob[48] = -1

        # --- Table 0: SEATS (1 row for local seat 0) ---
        max_pot_slots = int(raw.get("max_potion_slots", 2 if state.ascension_level >= 4 else 3) or 2)
        if any(_to_upper_snake(r.id, "RELIC.") == "POTION_BELT" for r in state.relics):
            max_pot_slots = max(max_pot_slots, 4)
        seat_row = [0] * 32
        seat_row[0] = 0
        seat_row[1] = self.v.vid("character", char_key)
        seat_row[2] = 0 if in_combat else -1  # CREATURE_ROW
        seat_row[3] = 1  # PRIVATE_VISIBLE
        seat_row[4] = 1 if state.current_hp > 0 else 0
        seat_row[5] = max(0, int(state.current_hp))
        seat_row[6] = max(1, int(state.max_hp))
        seat_row[8] = max(0, int(state.gold))
        seat_row[9] = max_pot_slots
        seat_row[11] = int(raw.get("max_energy", state.combat.max_energy if state.combat else 3) or 3)
        seat_row[18] = len(state.deck)

        raw_hand = cs_raw.get("hand") or []
        raw_draw = cs_raw.get("draw_pile") or []
        raw_discard = cs_raw.get("discard_pile") or []
        raw_exhaust = cs_raw.get("exhaust_pile") or []
        raw_orbs = cs_player.get("orbs") or []
        raw_arrows = cs_player.get("arrows") or []

        if in_combat and state.combat is not None:
            seat_row[7] = max(0, int(state.combat.player_block))
            seat_row[10] = max(0, int(state.combat.energy))
            seat_row[11] = max(1, int(state.combat.max_energy))
            seat_row[12] = max(0, int(state.combat.stars))
            seat_row[13] = int(cs_player.get("orb_capacity", 3 if char_key == "DEFECT" else 0) or 0)
            seat_row[14] = len(raw_hand) if raw_hand else len(state.combat.hand)
            seat_row[15] = len(raw_draw) if raw_draw else len(state.combat.draw_pile)
            seat_row[16] = len(raw_discard) if raw_discard else len(state.combat.discard_pile)
            seat_row[17] = len(raw_exhaust) if raw_exhaust else len(state.combat.exhaust_pile)
            seat_row[20] = max(1, int(state.combat.turn))
            seat_row[21] = len(raw_arrows)
            seat_row[22] = sum(1 for a in raw_arrows if int(a) == 0)
            seat_row[24] = int(cs_player.get("cards_played_this_turn", state.combat.cards_played_this_turn) or 0)
            seat_row[25] = int(cs_player.get("attacks_played_this_turn", 0) or 0)
            seat_row[26] = int(cs_player.get("skills_played_this_turn", 0) or 0)
            seat_row[27] = int(cs_player.get("powers_played_this_turn", 0) or 0)
            seat_row[28] = int(cs_player.get("cards_drawn_this_turn", 0) or 0)
            seat_row[29] = int(cs_player.get("energy_spent_this_turn", 0) or 0)
            seat_row[31] = int(cs_player.get("hp_loss_events_combat", 0) or 0)
        else:
            seat_row[10] = -1
        tables[0].append(seat_row)

        # --- Tables 3, 4, 5: CREATURES, POWERS, INTENTS (combat only) ---
        enemy_rows: list[tuple[int, dict[str, Any], int]] = []  # (creature_row, raw_mon, total_inc_dmg)
        enemy_powers_norm: dict[int, dict[str, int]] = {}  # creature_row -> normalized power map
        p_powers_map: dict[str, int] = {}
        player_vuln = 0
        player_weak = 0
        player_shrink = 0
        player_vigor = 0
        player_str = 0
        player_dex = 0
        player_frail = 0
        player_plating = 0
        player_intangible = 0
        has_krane = any(_to_upper_snake(r.id, "RELIC.") == "PAPER_KRANE" for r in state.relics)
        has_phrog = any(_to_upper_snake(r.id, "RELIC.") == "PAPER_PHROG" for r in state.relics)

        if in_combat and state.combat is not None:
            raw_p_powers = cs_player.get("powers") or {}
            if isinstance(raw_p_powers, dict):
                for pk, pv in raw_p_powers.items():
                    nk = _norm_power_key(pk)
                    if nk:
                        p_powers_map[nk] = int(pv)
            for pk, pv in state.combat.player_powers.items():
                nk = _norm_power_key(pk)
                if nk and nk not in p_powers_map:
                    p_powers_map[nk] = int(pv)
            player_str = p_powers_map.get("STRENGTH", 0)
            player_dex = p_powers_map.get("DEXTERITY", 0)
            player_vuln = p_powers_map.get("VULNERABLE", 0)
            player_weak = p_powers_map.get("WEAK", 0)
            player_shrink = p_powers_map.get("SHRINK", 0)
            player_vigor = p_powers_map.get("VIGOR", 0)
            player_frail = p_powers_map.get("FRAIL", 0)
            player_plating = p_powers_map.get("PLATING", 0) + p_powers_map.get("METALLICIZE", 0)
            player_intangible = p_powers_map.get("INTANGIBLE", 0)

            # Row 0: Player creature
            p_cr = [0] * 16
            p_cr[0] = 1  # CreatureKind.PLAYER
            p_cr[1] = 0  # seat
            p_cr[2] = 0  # pos
            p_cr[3] = self.v.vid("character", char_key)
            p_cr[4] = max(0, int(state.current_hp))
            p_cr[5] = max(1, int(state.max_hp))
            p_cr[6] = self.v.vid("enum:HpDisplay", "Normal")
            p_cr[7] = max(0, int(state.combat.player_block))
            p_cr[8] = 1 if state.current_hp > 0 else 0
            p_cr[9] = 1
            p_cr[11] = -1
            p_cr[13] = -1
            tables[3].append(p_cr)

            # Optional Osty Pet row (Necrobinder)
            if state.combat.osty_hp > 0:
                pet_cr = [0] * 16
                pet_cr[0] = 2  # CreatureKind.PET
                pet_cr[1] = 0
                pet_cr[2] = 1
                pet_cr[3] = self.v.vid("monster", "OSTY")
                pet_cr[4] = int(state.combat.osty_hp)
                pet_cr[5] = max(int(state.combat.osty_hp), int(state.combat.osty_max_hp or state.combat.osty_hp))
                pet_cr[6] = self.v.vid("enum:HpDisplay", "Normal")
                pet_cr[8] = 1
                pet_cr[9] = 1
                pet_cr[11] = -1
                pet_cr[13] = -1
                tables[3].append(pet_cr)

            # Enemies
            raw_monsters = cs_raw.get("monsters") or []
            if not raw_monsters:
                raw_monsters = [
                    {
                        "id": m.id,
                        "name": m.name,
                        "current_hp": m.current_hp,
                        "max_hp": m.max_hp,
                        "block": m.block,
                        "intent": m.intent,
                        "move_base_damage": m.move_base_damage,
                        "move_hits": m.move_hits,
                        "is_gone": m.is_gone,
                        "powers": m.powers,
                    }
                    for m in state.combat.monsters
                ]

            for e_idx, rm in enumerate(raw_monsters):
                c_row_idx = len(tables[3])
                hp = max(0, int(rm.get("current_hp", rm.get("hp", 0)) or 0))
                mhp = max(1, int(rm.get("max_hp", 1) or 1))
                alive = 1 if (hp > 0 and not rm.get("is_gone", False)) else 0
                mid_raw = _to_upper_snake(str(rm.get("id", "")), "MONSTER.")
                mp_raw = rm.get("powers") or {}
                mp_norm = {_norm_power_key(k): int(v) for k, v in mp_raw.items() if _norm_power_key(k)} if isinstance(mp_raw, dict) else {}
                enemy_powers_norm[c_row_idx] = mp_norm
                ecr = [0] * 16
                ecr[0] = 3  # CreatureKind.ENEMY
                ecr[1] = -1
                ecr[2] = e_idx
                ecr[3] = self.v.vid("monster", mid_raw)
                ecr[4] = hp
                ecr[5] = mhp
                ecr[6] = self.v.vid("enum:HpDisplay", "Normal")
                ecr[7] = max(0, int(rm.get("block", 0) or 0))
                ecr[8] = alive
                ecr[9] = alive
                slot_s = str(rm.get("slot", "") or "")
                ecr[10] = self.v.vid("slot_name", slot_s, fallback_unk=False) if slot_s else 0
                ecr[11] = -1
                ecr[13] = -1
                ecr[15] = mp_norm.get("POISON", 0)
                tables[3].append(ecr)
                enemy_rows.append((c_row_idx, rm, 0))

            # Encode Powers for player (row 0) and enemies
            _DEBUFF_POWERS = frozenset({
                "VULNERABLE", "WEAK", "FRAIL", "POISON", "DOOM", "CONSTRICT",
                "DISINTEGRATION", "HEX", "ENTANGLED", "NO_DRAW", "NO_BLOCK",
                "SHRINK", "TENDER", "SLOTH", "RINGING", "SMOGGY", "CHOKED",
            })

            def encode_creature_powers(owner_row: int, pmap: dict[str, int]) -> None:
                if not pmap:
                    return
                first = len(tables[4])
                order = 0
                for pk, amt in pmap.items():
                    if amt == 0:
                        continue
                    pid = self.v.power_id(pk)
                    prow = [0] * 10
                    prow[0] = owner_row
                    prow[1] = pid
                    prow[2] = int(amt)
                    stack_name = "Single" if amt < 0 else "Counter"
                    prow[3] = self.v.vid("enum:PowerStackType", stack_name)
                    is_debuff = pk in _DEBUFF_POWERS
                    prow[4] = self.v.vid("enum:PowerType", "Debuff" if is_debuff else "Buff")
                    prow[5] = -1
                    prow[6] = 1  # visible to seat 0
                    prow[7] = -1
                    prow[8] = 0
                    prow[9] = order
                    order += 1
                    tables[4].append(prow)
                cnt = len(tables[4]) - first
                if cnt > 0:
                    tables[3][owner_row][11] = first
                    tables[3][owner_row][12] = cnt

            encode_creature_powers(0, p_powers_map)

            # Encode enemy powers & intents
            updated_enemy_rows: list[tuple[int, dict[str, Any], int]] = []
            for c_row_idx, rm, _ in enemy_rows:
                mp_norm = enemy_powers_norm.get(c_row_idx, {})
                encode_creature_powers(c_row_idx, mp_norm)

                e_str = mp_norm.get("STRENGTH", 0)
                e_weak = mp_norm.get("WEAK", 0)
                e_shrink = mp_norm.get("SHRINK", 0)
                total_inc_from_enemy = 0

                if tables[3][c_row_idx][8] == 1:
                    first_it = len(tables[5])
                    raw_its = rm.get("intents") or []
                    if not raw_its:
                        # Synthesize from intent string + move_base_damage
                        istr = str(rm.get("intent", "UNKNOWN")).upper()
                        bd = int(rm.get("move_base_damage", 0) or 0)
                        bh = max(1, int(rm.get("move_hits", 1) or 1))
                        if "ATTACK" in istr or bd > 0:
                            raw_its.append({"type": "MultiAttack" if bh > 1 else "SingleAttack", "damage": bd, "hits": bh, "card_count": 0})
                        if "DEFEND" in istr:
                            raw_its.append({"type": "Defend", "damage": 0, "hits": 0, "card_count": 0})
                        if "BUFF" in istr:
                            raw_its.append({"type": "Buff", "damage": 0, "hits": 0, "card_count": 0})
                        if "DEBUFF" in istr:
                            raw_its.append({"type": "Debuff", "damage": 0, "hits": 0, "card_count": 0})
                        if "STATUS" in istr:
                            raw_its.append({"type": "Status", "damage": 0, "hits": 0, "card_count": 1})
                        if not raw_its:
                            raw_its.append({"type": "Unknown", "damage": 0, "hits": 0, "card_count": 0})

                    for it_i, it in enumerate(raw_its):
                        it_t = str(it.get("type", "Unknown"))
                        # Map to vocab enum:IntentType
                        vtype_map = {
                            "SingleAttack": "Attack",
                            "MultiAttack": "Attack",
                            "Attack": "Attack",
                            "DeathBlow": "DeathBlow",
                            "Defend": "Defend",
                            "Buff": "Buff",
                            "Debuff": "Debuff",
                            "DebuffStrong": "DebuffStrong",
                            "Status": "StatusCard",
                            "StatusCard": "StatusCard",
                            "CardDebuff": "CardDebuff",
                            "Heal": "Heal",
                            "Summon": "Summon",
                            "Sleep": "Sleep",
                            "Stun": "Stun",
                            "Escape": "Escape",
                            "Unknown": "Unknown",
                        }
                        v_it = self.v.vid("enum:IntentType", vtype_map.get(it_t, "Unknown"))
                        irow = [0] * 10
                        irow[0] = c_row_idx
                        irow[1] = it_i
                        irow[2] = v_it
                        irow[5] = -1
                        irow[6] = -1
                        irow[7] = -1
                        irow[8] = -1
                        irow[9] = 1
                        if vtype_map.get(it_t) in ("Attack", "DeathBlow"):
                            bd = int(it.get("damage", 0) or 0)
                            hits = max(1, int(it.get("hits", 1) or 1))
                            # Compute exact adjusted single-hit damage against player
                            adj = max(0, bd + e_str)
                            if e_weak > 0:
                                adj = int(adj * (0.60 if has_krane else 0.75))
                            if e_shrink != 0:
                                adj = int(adj * 0.70)
                            if player_vuln > 0:
                                adj = int(adj * 1.50)
                            if player_intangible > 0 and adj > 1:
                                adj = 1
                            irow[3] = hits
                            irow[5] = adj
                            total_inc_from_enemy += adj * hits
                        elif vtype_map.get(it_t) in ("StatusCard", "CardDebuff"):
                            irow[4] = max(1, int(it.get("card_count", 1) or 1))
                        tables[5].append(irow)
                    cnt_it = len(tables[5]) - first_it
                    if cnt_it > 0:
                        tables[3][c_row_idx][13] = first_it
                        tables[3][c_row_idx][14] = cnt_it
                updated_enemy_rows.append((c_row_idx, rm, total_inc_from_enemy))
            enemy_rows = updated_enemy_rows

        # --- Helper to encode a card dict/object into Table 1 (CARDS) + VARS ---
        def add_card_row(
            cdict: dict[str, Any],
            zone: int,
            pos: int,
            count: int = 1,
            *,
            can_play: bool = False,
            unplay_reason: str = "None",
            link_row: int = -1,
            aux: int = -1,
            sel_count: int = 0,
            add_target_previews: bool = False,
        ) -> int:
            r_idx = len(tables[1])
            raw_cid = str(cdict.get("id", ""))
            cid = self.v.card_id(raw_cid, char_key)
            upg = max(0, int(cdict.get("upgrades", 0) or 0))
            cost = int(cdict.get("cost", 1))
            costs_x = bool(cdict.get("costs_x", False))
            star_cost = max(0, int(cdict.get("star_cost", 0) or 0))
            cflags = (1 if costs_x else 0) | (16 if star_cost > 0 else 0)
            kw_bits = int(cdict.get("keyword_bits", 0) or 0)
            if kw_bits == 0:
                if cdict.get("exhausts"):
                    kw_bits |= 1
                if cdict.get("ethereal"):
                    kw_bits |= 2
                if cdict.get("is_playable") is False:
                    kw_bits |= 8
                if cdict.get("eternal"):
                    kw_bits |= 64
            ench_raw = _to_upper_snake(str(cdict.get("enchantment_id", "") or ""), "ENCHANTMENT.")
            ench_id = self.v.vid("enchantment", ench_raw, fallback_unk=False) if ench_raw else 0
            ench_amt = int(cdict.get("enchantment_amount", 0) or 0)
            aff_raw = _to_upper_snake(str(cdict.get("affliction_id", "") or ""), "AFFLICTION.")
            aff_id = self.v.vid("affliction", aff_raw, fallback_unk=False) if aff_raw else 0
            replay = max(0, int(cdict.get("replay_count", 0) or 0))
            hflags = (1 if can_play else 0) if zone == ZONE_HAND else 0

            crow = [0] * 25
            crow[0] = zone
            crow[1] = 0  # seat
            crow[2] = pos
            crow[3] = count
            crow[4] = cid
            crow[5] = upg
            crow[6] = cost if not costs_x else -1
            crow[7] = cflags
            crow[8] = self.v.vid("enum:CardCostColor", "Unmodified")
            crow[9] = star_cost
            crow[10] = self.v.vid("enum:CardCostColor", "Unmodified")
            crow[11] = kw_bits
            crow[12] = ench_id
            crow[13] = ench_amt
            crow[14] = self.v.vid("enum:EnchantmentStatus", "Normal") if ench_id > 0 else 0
            crow[15] = aff_id
            crow[17] = replay
            crow[18] = hflags
            crow[19] = self.v.vid("enum:UnplayableReason", unplay_reason) if zone == ZONE_HAND else 0
            crow[20] = -1
            crow[21] = 0
            crow[22] = link_row
            crow[23] = aux
            crow[24] = sel_count
            tables[1].append(crow)

            # Exact single-hit damage calculation for a card in hand against an optional enemy creature row
            def calc_card_hit_dmg(cdict: dict[str, Any], var_key: str, e_cr: int | None, *, include_vigor: bool = True) -> int:
                dv_loc = cdict.get("vars") or {}
                if not isinstance(dv_loc, dict) or var_key not in dv_loc:
                    return 0
                raw_cid_u = _to_upper_snake(str(cdict.get("id", "")), "CARD.")
                base_d = int(round(dv_loc[var_key]))
                ep = enemy_powers_norm.get(e_cr, {}) if e_cr is not None else {}
                e_vuln = ep.get("VULNERABLE", 0)
                # Handle STS2 dynamically calculated damage cards
                if var_key == "CalculatedDamage":
                    if raw_cid_u == "BULLY":
                        cb = int(round(dv_loc.get("CalculationBase", base_d)))
                        ex = int(round(dv_loc.get("ExtraDamage", 2)))
                        base_d = cb + ex * max(0, e_vuln)
                    elif raw_cid_u == "BODY_SLAM":
                        base_d = max(0, int(state.combat.player_block if state.combat else 0))
                    elif raw_cid_u == "PERFECTED_STRIKE":
                        cb = int(round(dv_loc.get("CalculationBase", 6)))
                        ex = int(round(dv_loc.get("ExtraDamage", 2)))
                        strikes = sum(1 for dc in state.deck if "STRIKE" in _to_upper_snake(dc.id, "CARD."))
                        base_d = cb + ex * strikes
                str_mult = int(round(dv_loc.get("ExtraDamage", 1))) if raw_cid_u == "HEAVY_BLADE" else 1
                d = max(0, base_d + player_str * str_mult + (player_vigor if include_vigor else 0))
                if player_weak > 0:
                    d = int(d * 0.75)
                if player_shrink != 0:
                    d = int(d * 0.70)
                if e_cr is not None:
                    if e_vuln > 0:
                        d = int(d * (1.75 if has_phrog else 1.50))
                    if ep.get("INTANGIBLE", 0) > 0 and d > 1:
                        d = 1
                    htk = ep.get("HARD_TO_KILL", 0)
                    if htk > 0 and d > htk:
                        d = htk
                return max(0, d)

            dv = cdict.get("vars") or {}
            if isinstance(dv, dict):
                for vk, vv in dv.items():
                    if not isinstance(vv, (int, float)):
                        continue
                    base_v = int(round(vv))
                    shown_v = base_v
                    if zone == ZONE_HAND and in_combat:
                        if vk in ("Damage", "CalculatedDamage"):
                            shown_v = calc_card_hit_dmg(cdict, vk, None)
                        elif vk in ("Block", "CalculatedBlock"):
                            b = max(0, base_v + player_dex)
                            if player_frail > 0:
                                b = int(b * 0.75)
                            shown_v = b
                    add_var(1, r_idx, -1, vk, shown_v, base_v, base_v, 0)
                    # Add per-enemy target damage preview rows for attacks in hand (both Damage and CalculatedDamage)!
                    if add_target_previews and vk in ("Damage", "CalculatedDamage"):
                        for e_cr, _rm, _ in enemy_rows:
                            if tables[3][e_cr][8] != 1:
                                continue
                            td = calc_card_hit_dmg(cdict, vk, e_cr)
                            add_var(1, r_idx, e_cr, vk, td, base_v, base_v, 0)
            return r_idx

        def add_multiset_pile(card_dicts: list[dict[str, Any]], zone: int) -> None:
            if not card_dicts:
                return
            grouped: dict[tuple, tuple[dict[str, Any], int]] = {}
            for cd in card_dicts:
                key = (
                    self.v.card_id(str(cd.get("id", "")), char_key),
                    int(cd.get("upgrades", 0) or 0),
                    int(cd.get("cost", 1)),
                    str(cd.get("enchantment_id", "")),
                    int(cd.get("enchantment_amount", 0) or 0),
                )
                if key in grouped:
                    grouped[key] = (grouped[key][0], grouped[key][1] + 1)
                else:
                    grouped[key] = (cd, 1)
            for key in sorted(grouped.keys()):
                cd, cnt = grouped[key]
                add_card_row(cd, zone, -1, cnt)

        # --- Table 1: CARDS (HAND, DRAW, DISCARD, EXHAUST, DECK) ---
        hand_card_rows: list[tuple[int, dict[str, Any], bool, int]] = []  # (card_row, dict, playable, target_type)
        has_target_preview = False

        if in_combat and state.combat is not None:
            hand_src = raw_hand if raw_hand else [
                {
                    "id": c.id, "name": c.name, "type": c.card_type, "cost": c.cost,
                    "costs_x": c.costs_x, "star_cost": c.star_cost, "upgrades": c.upgrades,
                    "enchantment": c.enchantment, "enchantment_id": c.enchantment_id,
                    "enchantment_amount": c.enchantment_amount, "aoe": c.aoe,
                    "has_target": c.has_target, "is_playable": c.is_playable,
                    "exhausts": c.exhausts, "ethereal": c.ethereal, "eternal": c.eternal,
                    "vars": c.dynamic_vars,
                }
                for c in state.combat.hand
            ]
            no_attacks = p_powers_map.get("ENTANGLED", 0) > 0
            smoggy = p_powers_map.get("SMOGGY", 0) > 0
            skills_played = int(cs_player.get("skills_played_this_turn", 0) or 0)
            for hi, hc in enumerate(hand_src):
                ctype = str(hc.get("type", "ATTACK")).upper()
                cost = int(hc.get("cost", 1))
                costs_x = bool(hc.get("costs_x", False))
                scost = int(hc.get("star_cost", 0) or 0)
                is_unplay = (hc.get("is_playable") is False) or (cost < 0 and not costs_x)
                raw_tt = hc.get("target_type", 0)
                if isinstance(raw_tt, int):
                    tt = raw_tt
                elif isinstance(raw_tt, str) and raw_tt.isdigit():
                    tt = int(raw_tt)
                else:
                    tt_str = str(raw_tt or "").strip().lower()
                    tt = {
                        "self": 1, "none": 1, "randomenemy": 1, "allallies": 1,
                        "anyenemy": 2, "singleenemy": 2, "enemy": 2,
                        "allenemies": 3, "aoe": 3,
                    }.get(tt_str, 0)
                if tt == 0:
                    if hc.get("aoe"):
                        tt = 3
                    elif hc.get("has_target") or ctype == "ATTACK":
                        tt = 2
                    else:
                        tt = 1
                playable = True
                reason = "None"
                if is_unplay:
                    playable, reason = False, "HasUnplayableKeyword"
                elif no_attacks and ctype == "ATTACK":
                    playable, reason = False, "BlockedByHook"
                elif smoggy and ctype == "SKILL" and skills_played >= 1:
                    playable, reason = False, "BlockedByHook"
                elif not costs_x and cost > state.combat.energy:
                    playable, reason = False, "EnergyCostTooHigh"
                elif scost > state.combat.stars:
                    playable, reason = False, "StarCostTooHigh"
                want_tgt_prev = (tt == 2 and ctype == "ATTACK")
                if want_tgt_prev:
                    has_target_preview = True
                crow_i = add_card_row(
                    hc, ZONE_HAND, hi, 1,
                    can_play=playable, unplay_reason=reason, add_target_previews=want_tgt_prev,
                )
                hand_card_rows.append((crow_i, hc, playable, tt))

            add_multiset_pile(raw_draw, ZONE_DRAW)
            add_multiset_pile(raw_discard, ZONE_DISCARD)
            add_multiset_pile(raw_exhaust, ZONE_EXHAUST)
        else:
            raw_deck = raw.get("deck") or [
                {
                    "id": c.id, "name": c.name, "type": c.card_type, "cost": c.cost,
                    "upgrades": c.upgrades, "enchantment_id": c.enchantment_id,
                    "enchantment_amount": c.enchantment_amount, "vars": c.dynamic_vars,
                }
                for c in state.deck
            ]
            add_multiset_pile(raw_deck, ZONE_DECK)

        # --- Table 6: RELICS (owned) ---
        raw_relics = raw.get("relics") or [{"id": r.id, "name": r.name, "counter": r.counter} for r in state.relics]
        for ri, rr in enumerate(raw_relics):
            rid_s = _to_upper_snake(str(rr.get("id", "")), "RELIC.")
            rrow = [0] * 9
            rrow[0] = 0  # seat
            rrow[1] = 1  # ItemZone.OWNED
            rrow[2] = ri
            rrow[3] = self.v.vid("relic", rid_s)
            rrow[4] = int(rr.get("counter", -1) if rr.get("counter") is not None else -1)
            rrow[5] = self.v.vid("enum:RelicStatus", "Normal")
            rflags = (1 if rr.get("is_used") else 0) | (2 if rr.get("is_wax") else 0) | (4 if rr.get("is_melted") else 0)
            rrow[6] = rflags
            rrow[7] = -1
            rrow[8] = 0
            r_idx = len(tables[6])
            tables[6].append(rrow)
            rv = rr.get("vars") or {}
            if isinstance(rv, dict):
                for vk, vv in rv.items():
                    if isinstance(vv, (int, float)):
                        iv = int(round(vv))
                        add_var(6, r_idx, -1, vk, iv, iv, iv, 0)

        # --- Table 7: POTIONS (owned) ---
        raw_pots = raw.get("potions") or [
            {"id": p.id, "name": p.name, "slot": i, "can_use": p.can_use, "vars": p.dynamic_vars}
            for i, p in enumerate(state.potions)
        ]
        owned_potion_rows: list[tuple[int, dict[str, Any], bool, bool]] = []  # (pot_row, raw, usable, targeted)
        for pi, rp in enumerate(raw_pots):
            pid_s = _to_upper_snake(str(rp.get("id", "")), "POTION.")
            if not pid_s:
                continue
            slot = int(rp.get("slot", pi) if rp.get("slot") is not None else pi)
            usable = in_combat and bool(rp.get("can_use", True)) and (pid_s not in _NON_COMBAT_POTIONS)
            targeted = pid_s in _TARGETED_POTIONS
            prow = [0] * 7
            prow[0] = 0  # seat
            prow[1] = 1  # ItemZone.OWNED
            prow[2] = slot
            prow[3] = self.v.vid("potion", pid_s)
            prow[4] = (1 if usable else 0) | 2  # USABLE | DISCARDABLE
            prow[5] = -1
            prow[6] = 0
            p_idx = len(tables[7])
            tables[7].append(prow)
            pv = rp.get("vars") or {}
            if isinstance(pv, dict):
                for vk, vv in pv.items():
                    if isinstance(vv, (int, float)):
                        iv = int(round(vv))
                        add_var(7, p_idx, -1, vk, iv, iv, iv, 0)
            owned_potion_rows.append((p_idx, rp, usable, targeted))

        # --- Tables 8 & 9: ORBS & ARROWS (combat) ---
        if in_combat:
            for oi, orb in enumerate(raw_orbs):
                oid = self.v.orb_id(str(orb.get("id", "")))
                tables[8].append([0, oi, oid, int(orb.get("passive", 0) or 0), int(orb.get("evoke", 0) or 0)])
            for ai, ast in enumerate(raw_arrows):
                st_name = {0: "Retrieved", 1: "Away", 2: "Destroyed"}.get(int(ast), "Retrieved")
                tables[9].append([0, ai, self.v.vid("enum:ArrowStatus", st_name)])

        # --- Tables 10 & 11: MAP_NODES & MAP_EDGES (required by tokenizer.route_summary even in combat!) ---
        coord_to_map_row: dict[tuple[int, int], int] = {}
        if not state.map_nodes:
            # Minimal valid 2-node fallback map (current node -> Boss) when map DAG is absent
            cur_y = max(0, min(14, int(state.floor) - 1))
            glob[12] = 16
            glob[13] = cur_y
            glob[14] = 3
            tables[10].append([cur_y, 3, self.v.vid("enum:MapPointType", "Monster"), 3, 0, 0])
            tables[10].append([15, 3, self.v.vid("enum:MapPointType", "Boss"), 0, 0, 2])
            tables[11].append([0, 1])
            trailers[3].append([0, max(1, 15 - cur_y), 3, 4, 1, 2, 2, max(1, 15 - cur_y), 2, 1, 2, 3])
            trailers[3].append([1, 0, -1, -1, 0, 0, 0, 0, 0, 0, 0, 0])
        if state.map_nodes:
            visited_set = {
                (int(v["x"]), int(v["y"]))
                for v in (raw.get("visited_nodes") or [])
                if isinstance(v, dict) and "x" in v and "y" in v
            }
            next_set = set(state.next_nodes)
            all_nodes = list(state.map_nodes.values())
            boss_nodes = [n for n in all_nodes if n.symbol == "B"]
            reg_nodes = sorted([n for n in all_nodes if n.symbol != "B"], key=lambda n: (n.y, n.x))
            ordered_nodes = reg_nodes + boss_nodes
            max_row = max((n.y for n in ordered_nodes), default=0)
            glob[12] = max_row + 1
            for n in ordered_nodes:
                r_idx = len(tables[10])
                coord_to_map_row[(n.x, n.y)] = r_idx
                pt_enum = self.v.vid("enum:MapPointType", _MAP_SYM_TO_PT.get(n.symbol, "Monster"))
                if state.current_node == (n.x, n.y):
                    nst = 3  # CURRENT
                elif (n.x, n.y) in visited_set:
                    nst = 2  # VISITED
                elif (n.x, n.y) in next_set:
                    nst = 1  # REACHABLE
                else:
                    nst = 0  # NORMAL
                mflags = (2 if n.symbol == "B" else 0) | (8 if n.symbol == "A" else 0)
                tables[10].append([n.y, n.x, pt_enum, nst, 0, mflags])

            edges_seen: set[tuple[int, int]] = set()
            edges_list: list[tuple[int, int]] = []
            for n in ordered_nodes:
                fr = coord_to_map_row[(n.x, n.y)]
                for ch in n.children:
                    if ch in coord_to_map_row:
                        to = coord_to_map_row[ch]
                        if (fr, to) not in edges_seen:
                            edges_seen.add((fr, to))
                            edges_list.append((fr, to))
            edges_list.sort()
            for fr, to in edges_list:
                tables[11].append([fr, to])

            # Compute Trailer Table 19 (ROUTE: 12 cols) via BFS from every node!
            adj: dict[int, list[int]] = {i: [] for i in range(len(ordered_nodes))}
            for fr, to in edges_list:
                adj[fr].append(to)
            for idx_n, n in enumerate(ordered_nodes):
                dist: dict[int, int] = {idx_n: 0}
                q: deque[int] = deque([idx_n])
                while q:
                    u = q.popleft()
                    for w in adj[u]:
                        if w not in dist:
                            dist[w] = dist[u] + 1
                            q.append(w)
                rest_d = min((d for u, d in dist.items() if u != idx_n and ordered_nodes[u].symbol == "R"), default=-1)
                shop_d = min((d for u, d in dist.items() if u != idx_n and ordered_nodes[u].symbol == "$"), default=-1)
                boss_d = min((d for u, d in dist.items() if ordered_nodes[u].symbol == "B"), default=max(0, max_row - n.y))
                n_rest = sum(1 for u in dist if u != idx_n and ordered_nodes[u].symbol == "R")
                n_shop = sum(1 for u in dist if u != idx_n and ordered_nodes[u].symbol == "$")
                n_elite = sum(1 for u in dist if u != idx_n and ordered_nodes[u].symbol == "E")
                n_unk = sum(1 for u in dist if u != idx_n and ordered_nodes[u].symbol == "?")
                # Trailer index 3 = Table 19 (ROUTE)
                trailers[3].append([
                    idx_n, boss_d, rest_d, shop_d,
                    min(n_elite, 3), min(max(0, rest_d), 5) if rest_d >= 0 else 0,
                    n_elite, max(0, boss_d), n_rest, n_shop, n_elite, n_unk,
                ])

        # --- Kind-specific OPTIONS / OFFER / CHOICE + ACTIONS ---
        staged_actions: list[tuple[list[int], ActionLabel]] = []

        def add_action(verb: int, src_table: int, src_row: int, tgt_row: int, label: ActionLabel, aux: int = 0) -> None:
            staged_actions.append(([verb, 0, src_table, src_row, tgt_row, aux, 0], label))

        if kind == KIND_COMBAT and state.combat is not None:
            # END_TURN
            add_action(VERB_END_TURN, -1, -1, -1, ActionLabel("结束回合", "保留手牌/结束当前回合", "end_turn"))
            alive_enemies = [(cr, rm) for cr, rm, _ in enemy_rows if tables[3][cr][8] == 1]
            # PLAY_CARD
            for crow_i, hc, playable, tt in hand_card_rows:
                if not playable:
                    continue
                cinfo = get_card_info(str(hc.get("id", "")), str(hc.get("name", "")), str(hc.get("type", "ATTACK")), int(hc.get("cost", 1)))
                cname = (str(hc.get("name", "")) or cinfo.zh_name) + ("+" if int(hc.get("upgrades", 0) or 0) > 0 else "")
                if hc.get("enchantment"):
                    cname = f"{cname}[{hc['enchantment']}]"
                cost_txt = "X费" if hc.get("costs_x") else f"{int(hc.get('cost', 1))}费"
                if tt == 2 and alive_enemies:
                    for e_idx_disp, (e_cr, rm) in enumerate(alive_enemies, start=1):
                        mname = str(rm.get("name", "")) or get_monster_zh(str(rm.get("id", "")))
                        tgt_suffix = f" → {e_idx_disp}号({mname})" if len(alive_enemies) > 1 else ""
                        add_action(
                            VERB_PLAY_CARD, 1, crow_i, e_cr,
                            ActionLabel(f"{cname}{tgt_suffix}", f"{cost_txt} · 出牌目标 {mname}", "play"),
                        )
                else:
                    add_action(
                        VERB_PLAY_CARD, 1, crow_i, -1,
                        ActionLabel(cname, f"{cost_txt} · 立即打出", "play"),
                    )
            # USE_POTION
            for prow_i, rp, usable, targeted in owned_potion_rows:
                if not usable:
                    continue
                pzh = str(rp.get("name", "")) or get_potion_zh_and_score(str(rp.get("id", "")))[0]
                if targeted and alive_enemies:
                    for e_idx_disp, (e_cr, rm) in enumerate(alive_enemies, start=1):
                        mname = str(rm.get("name", "")) or get_monster_zh(str(rm.get("id", "")))
                        tgt_suffix = f" → {e_idx_disp}号({mname})" if len(alive_enemies) > 1 else ""
                        add_action(
                            VERB_USE_POTION, 7, prow_i, e_cr,
                            ActionLabel(f"[药]{pzh}{tgt_suffix}", f"使用药水作用于 {mname}", "potion"),
                        )
                else:
                    add_action(
                        VERB_USE_POTION, 7, prow_i, -1,
                        ActionLabel(f"[药]{pzh}", "使用药水", "potion"),
                    )

            # Populate Combat Calc Trailer Tables: TURN (17), FOE (18), PUB_FOE_PASSIVE (23), POT_CALC (27), FOE_CALC5 (29), FOE_CALC6 (30), TURN_CALC6 (31)
            total_inc = sum(inc for _, _, inc in enemy_rows)
            cur_blk = max(0, int(state.combat.player_block))
            frost_end_blk = sum(int(o.get("passive", 0) or 0) for o in raw_orbs if "FROST" in str(o.get("id", "")).upper())
            end_blk = player_plating + frost_end_blk
            hp_loss_now = max(0, total_inc - cur_blk - end_blk)
            cur_energy = max(0, int(state.combat.energy))
            cur_stars = max(0, int(state.combat.stars))

            def _card_total_dmg_vs_enemy(hc: dict[str, Any], e_cr: int, *, include_vigor: bool = False) -> tuple[int, int]:
                """Return (total_dmg, total_hits) of one hand card against enemy e_cr."""
                dv_loc = hc.get("vars") or {}
                if not isinstance(dv_loc, dict):
                    return 0, 0
                vkey = "CalculatedDamage" if "CalculatedDamage" in dv_loc else ("Damage" if "Damage" in dv_loc else "")
                if not vkey:
                    return 0, 0
                raw_cid_u = _to_upper_snake(str(hc.get("id", "")), "CARD.")
                base_d = int(round(dv_loc[vkey]))
                ep = enemy_powers_norm.get(e_cr, {})
                e_vuln = ep.get("VULNERABLE", 0)
                if vkey == "CalculatedDamage":
                    if raw_cid_u == "BULLY":
                        cb = int(round(dv_loc.get("CalculationBase", base_d)))
                        ex = int(round(dv_loc.get("ExtraDamage", 2)))
                        base_d = cb + ex * max(0, e_vuln)
                    elif raw_cid_u == "BODY_SLAM":
                        base_d = cur_blk
                    elif raw_cid_u == "PERFECTED_STRIKE":
                        cb = int(round(dv_loc.get("CalculationBase", 6)))
                        ex = int(round(dv_loc.get("ExtraDamage", 2)))
                        strikes = sum(1 for dc in state.deck if "STRIKE" in _to_upper_snake(dc.id, "CARD."))
                        base_d = cb + ex * strikes
                str_mult = int(round(dv_loc.get("ExtraDamage", 1))) if raw_cid_u == "HEAVY_BLADE" else 1
                per_hit = max(0, base_d + player_str * str_mult + (player_vigor if include_vigor else 0))
                if player_weak > 0:
                    per_hit = int(per_hit * 0.75)
                if player_shrink != 0:
                    per_hit = int(per_hit * 0.70)
                if e_vuln > 0:
                    per_hit = int(per_hit * (1.75 if has_phrog else 1.50))
                if ep.get("INTANGIBLE", 0) > 0 and per_hit > 1:
                    per_hit = 1
                htk = ep.get("HARD_TO_KILL", 0)
                if htk > 0 and per_hit > htk:
                    per_hit = htk
                hits = 1
                if raw_cid_u == "BARRAGE":
                    hits = max(0, len(raw_orbs))
                elif raw_cid_u == "FLECHETTES":
                    hits = sum(1 for _, ohc, _, _ in hand_card_rows if str(ohc.get("type", "")).upper() == "SKILL")
                elif raw_cid_u == "FINISHER":
                    hits = int(cs_player.get("attacks_played_this_turn", 0) or 0)
                elif "CalculatedHits" in dv_loc:
                    hits = max(1, int(round(dv_loc["CalculatedHits"])))
                elif "HitCount" in dv_loc:
                    hits = max(1, int(round(dv_loc["HitCount"])))
                if hc.get("costs_x"):
                    hits = max(0, cur_energy)
                replay = max(0, int(hc.get("replay_count", 0) or 0))
                total_hits = hits * (1 + replay)
                return max(0, per_hit * total_hits), total_hits

            # Exact 0/1 knapsack for reachable block from hand within (energy, stars)
            blk_items: list[tuple[int, int, int]] = []
            for _, hc, pl, _ in hand_card_rows:
                if not pl:
                    continue
                dv_loc = hc.get("vars") or {}
                if not isinstance(dv_loc, dict):
                    continue
                bv = dv_loc.get("CalculatedBlock", dv_loc.get("Block", 0))
                if isinstance(bv, (int, float)) and bv > 0:
                    b = max(0, int(round(bv)) + player_dex)
                    if player_frail > 0:
                        b = int(b * 0.75)
                    ec = cur_energy if hc.get("costs_x") else max(0, int(hc.get("cost", 1)))
                    sc = max(0, int(hc.get("star_cost", 0) or 0))
                    if hc.get("costs_x"):
                        b *= cur_energy
                    blk_items.append((ec, sc, b))
            hand_blk = _knapsack_max(blk_items, cur_energy, cur_stars)
            hp_loss_min = max(0, total_inc - cur_blk - end_blk - hand_blk)

            # Per-enemy exact 0/1 knapsack for reachable damage & killability
            can_kill_all_attackers = True
            has_attackers = False
            attacking_foes_count = 0
            for e_cr, rm, inc in enemy_rows:
                if tables[3][e_cr][8] != 1:
                    continue
                ep = enemy_powers_norm.get(e_cr, {})
                to_kill = tables[3][e_cr][4] + tables[3][e_cr][7]
                dmg_items: list[tuple[int, int, int]] = []
                max_hits_e = 0
                for _, hc, pl, _ in hand_card_rows:
                    if not pl:
                        continue
                    td, th = _card_total_dmg_vs_enemy(hc, e_cr, include_vigor=False)
                    if td > 0:
                        ec = cur_energy if hc.get("costs_x") else max(0, int(hc.get("cost", 1)))
                        sc = max(0, int(hc.get("star_cost", 0) or 0))
                        dmg_items.append((ec, sc, td))
                        max_hits_e += th
                dmg_reach = _knapsack_max(dmg_items, cur_energy, cur_stars)
                if player_vigor > 0 and dmg_reach > 0:
                    # Vigor boosts first attack
                    v_add = player_vigor
                    if player_weak > 0:
                        v_add = int(v_add * 0.75)
                    if player_shrink != 0:
                        v_add = int(v_add * 0.70)
                    if ep.get("VULNERABLE", 0) > 0:
                        v_add = int(v_add * (1.75 if has_phrog else 1.50))
                    dmg_reach += max(0, v_add)
                can_kill_e = dmg_reach >= to_kill
                if inc > 0:
                    has_attackers = True
                    attacking_foes_count += 1
                    if not can_kill_e:
                        can_kill_all_attackers = False
                f_flags = 1 if can_kill_e else 0
                # Table 16 (FORECAST: 17 cols) -> trailer idx 0 (AHEAD=1 and AHEAD=2, ForecastClass.UNKNOWN=3)
                trailers[0].append([e_cr, 0, 0, 0, 0, -1, -1, -1, -1, 2, 1, 0, 0, 3, 0, -1, -1])
                trailers[0].append([e_cr, 0, 0, 0, 0, -1, -1, -1, -1, 2, 2, 0, 0, 3, 0, -1, -1])
                # Table 18 (FOE: 5 cols) -> trailer idx 2
                trailers[2].append([e_cr, to_kill, dmg_reach, inc, f_flags])
                # Table 23 (PUB_FOE_PASSIVE: 5 cols) -> trailer idx 7
                poison_amt = tables[3][e_cr][15]
                pf_flags = (8 if poison_amt >= tables[3][e_cr][4] and poison_amt > 0 else 0) | (32 if can_kill_e else 0)
                trailers[7].append([e_cr, 0, poison_amt, 0, pf_flags])
                # Table 29 (FOE_CALC5: 11 cols) -> trailer idx 13
                hp_dmg_reach = max(0, dmg_reach - tables[3][e_cr][7])
                trailers[13].append([e_cr, ep.get("SLIPPERY", 0), max_hits_e, hp_dmg_reach, poison_amt, ep.get("EXPLOSIVE", 0), 0, 0, 0, 0, 0])
                # Table 30 (FOE_CALC6: 14 cols) -> trailer idx 14
                art = ep.get("ARTIFACT", 0)
                trailers[14].append([e_cr, 0, 0, 0, 0, 0, 0, 0, art, 0, 0, 0, 0, 0])

            # If the single attacking enemy can be killed outright this turn, min HP loss is 0!
            if has_attackers and attacking_foes_count == 1 and can_kill_all_attackers:
                hp_loss_min = 0

            t_flags = (1 if hp_loss_now >= state.current_hp else 0) | (2 if hp_loss_min >= state.current_hp else 0)
            # Table 17 (TURN: 11 cols) -> trailer idx 1
            trailers[1].append([0, state.current_hp, cur_blk, total_inc, end_blk, 0, 0, hp_loss_now, hand_blk, hp_loss_min, t_flags])

            # Table 31 (TURN_CALC6: 20 cols) -> trailer idx 15
            front_kind = 0
            front_evoke = 0
            if raw_orbs:
                f_oid = str(raw_orbs[0].get("id", "")).upper()
                front_kind = 1 if "LIGHTNING" in f_oid else (2 if "FROST" in f_oid else (3 if "DARK" in f_oid else (4 if "PLASMA" in f_oid else (5 if "GLASS" in f_oid else 0))))
                front_evoke = int(raw_orbs[0].get("evoke", 0) or 0)
            tc6_flags = (16 if (seat_row[13] > 0 and len(raw_orbs) >= seat_row[13]) else 0)
            trailers[15].append([
                0, 0, 0, 0, 0, 0, front_kind, front_evoke, 0, 0, 0, hp_loss_min,
                int(state.combat.osty_hp), hp_loss_min, 0, 0, 0, hp_loss_now, hp_loss_min, tc6_flags,
            ])

        elif kind == KIND_CARD_REWARD:
            can_skip = bool(state.can_skip_card)
            glob[38] = 1 if can_skip else 0
            raw_choices = ss_raw.get("cards") or [
                {"id": c.id, "name": c.name, "type": c.card_type, "cost": c.cost, "upgrades": c.upgrades, "enchantment_id": c.enchantment_id, "vars": c.dynamic_vars}
                for c in state.card_choices
            ]
            for ci, cd in enumerate(raw_choices):
                crow_i = add_card_row(cd, ZONE_OFFER, ci, 1)
                cinfo = get_card_info(str(cd.get("id", "")), str(cd.get("name", "")), str(cd.get("type", "ATTACK")), int(cd.get("cost", 1)))
                cname = (str(cd.get("name", "")) or cinfo.zh_name) + ("+" if int(cd.get("upgrades", 0) or 0) > 0 else "")
                if cd.get("enchantment"):
                    cname = f"{cname}[{cd['enchantment']}]"
                add_action(
                    VERB_PICK_OFFER_CARD, 1, crow_i, -1,
                    ActionLabel(f"拿取：{cname}", f"{int(cd.get('cost', 1))}费 · 加入牌组", "draft"),
                )
            if can_skip:
                add_action(VERB_SKIP, -1, -1, -1, ActionLabel("跳过抓牌", "不拿任何牌，保持牌组精简", "skip"))

        elif kind == KIND_MAP:
            for nx, ny in state.next_nodes:
                if (nx, ny) not in coord_to_map_row:
                    continue
                mrow = coord_to_map_row[(nx, ny)]
                node = state.map_nodes[(nx, ny)]
                sym_zh = _MAP_SYM_ZH.get(node.symbol, node.symbol)
                add_action(
                    VERB_TRAVEL, 10, mrow, -1,
                    ActionLabel(f"前往 ({nx + 1}列, {ny + 1}层) {sym_zh}", f"节点坐标 ({nx}, {ny}) · {sym_zh}", "map", coords=(nx, ny)),
                )

        elif kind == KIND_SHOP and state.shop is not None:
            opt_pos = 0
            raw_sc = ss_raw.get("cards") or [
                {"id": c.id, "name": c.name, "type": c.card_type, "cost": c.cost, "upgrades": c.upgrades, "price": c.price, "vars": c.dynamic_vars}
                for c in state.shop.cards
            ]
            for sc in raw_sc:
                price = int(sc.get("price", 75) or 75)
                crow_i = add_card_row(sc, ZONE_OFFER, opt_pos, 1)
                sec = str(sc.get("section", "CHARACTER_CARD"))
                aff = price <= state.gold
                oflags = 8 | (16 if aff else 0) | (4 if sc.get("on_sale") else 0)
                orow = [4, 0, opt_pos, self.v.vid("shop_section", sec), oflags, price, -1, 1, crow_i, -1, -1, 0, -1, 0]
                orow_i = len(tables[12])
                tables[12].append(orow)
                if aff:
                    cinfo = get_card_info(str(sc.get("id", "")), str(sc.get("name", "")))
                    cname = (str(sc.get("name", "")) or cinfo.zh_name) + ("+" if int(sc.get("upgrades", 0) or 0) > 0 else "")
                    add_action(VERB_CHOOSE_OPTION, 12, orow_i, -1, ActionLabel(f"购买卡牌：{cname}", f"花费 {price}G", "shop"))
                opt_pos += 1

            raw_sr = ss_raw.get("relics") or [{"id": r.id, "name": r.name, "price": r.price} for r in state.shop.relics]
            for sr in raw_sr:
                price = int(sr.get("price", 150) or 150)
                rid_s = _to_upper_snake(str(sr.get("id", "")), "RELIC.")
                r_idx = len(tables[6])
                tables[6].append([0, 2, opt_pos, self.v.vid("relic", rid_s), -1, 0, 0, -1, 0])
                aff = price <= state.gold
                orow = [4, 0, opt_pos, self.v.vid("shop_section", "RELIC"), 8 | (16 if aff else 0), price, -1, 6, r_idx, -1, -1, 0, -1, 0]
                orow_i = len(tables[12])
                tables[12].append(orow)
                if aff:
                    rinfo = get_relic_info(str(sr.get("id", "")), str(sr.get("name", "")))
                    add_action(VERB_CHOOSE_OPTION, 12, orow_i, -1, ActionLabel(f"购买遗物：{str(sr.get('name', '')) or rinfo.zh_name}", f"花费 {price}G", "shop"))
                opt_pos += 1

            raw_sp = ss_raw.get("potions") or [{"id": p.id, "name": p.name, "price": p.price} for p in state.shop.potions]
            has_sozu = any(_to_upper_snake(r.id, "RELIC.") == "SOZU" for r in state.relics)
            has_pot_slot = len(owned_potion_rows) < max_pot_slots and not has_sozu
            for sp in raw_sp:
                price = int(sp.get("price", 50) or 50)
                pid_s = _to_upper_snake(str(sp.get("id", "")), "POTION.")
                p_idx = len(tables[7])
                tables[7].append([0, 2, opt_pos, self.v.vid("potion", pid_s), 0, -1, 0])
                aff = price <= state.gold and has_pot_slot
                oflags = 8 | (16 if aff else 0) | (1 if not has_pot_slot else 0)
                orow = [4, 0, opt_pos, self.v.vid("shop_section", "POTION"), oflags, price, -1, 7, p_idx, -1, -1, 0, -1, 0]
                orow_i = len(tables[12])
                tables[12].append(orow)
                if aff:
                    pzh = str(sp.get("name", "")) or get_potion_zh_and_score(str(sp.get("id", "")))[0]
                    add_action(VERB_CHOOSE_OPTION, 12, orow_i, -1, ActionLabel(f"购买药水：{pzh}", f"花费 {price}G", "shop"))
                opt_pos += 1

            if state.shop.purge_available:
                price = int(state.shop.purge_cost)
                aff = price <= state.gold
                orow = [4, 0, opt_pos, self.v.vid("shop_section", "CARD_REMOVAL"), 8 | (16 if aff else 0), price, -1, -1, -1, -1, -1, 0, -1, 0]
                orow_i = len(tables[12])
                tables[12].append(orow)
                if aff:
                    add_action(VERB_CHOOSE_OPTION, 12, orow_i, -1, ActionLabel("商店移除卡牌", f"花费 {price}G 精简牌组", "shop"))

            add_action(VERB_PROCEED, -1, -1, -1, ActionLabel("保留金币 / 离开商店", f"留存 {state.gold}G", "proceed"))

        elif kind == KIND_EVENT and state.event is not None:
            ev_raw = _to_upper_snake(str(ss_raw.get("event_id", state.event.event_id)), "EVENT.")
            glob[31] = self.v.vid("event", ev_raw)
            raw_opts = ss_raw.get("options") or [
                {"choice_index": o.choice_index, "label": o.label, "text": o.text, "relic_id": o.relic_id, "card_id": o.card_id, "disabled": o.disabled}
                for o in state.event.options
            ]
            for oi, ro in enumerate(raw_opts):
                tk = str(ro.get("text_key", "") or "")
                relic_raw = _to_upper_snake(str(ro.get("relic_id", "") or ""), "RELIC.")
                key_id = self.v.vid("event_option_key", tk, fallback_unk=False) if tk else 0
                if key_id == 0 and relic_raw:
                    key_id = self.v.vid("event_option_key", "RELIC_OPTION")
                if key_id == 0:
                    key_id = 1
                locked = bool(ro.get("disabled", False))
                orow = [1, 0, oi, key_id, (1 if locked else 0), -1, -1, -1, -1, -1, -1, 0, -1, 0]
                orow_i = len(tables[12])
                tables[12].append(orow)
                first_ref = len(tables[13])
                if relic_raw:
                    r_idx = len(tables[6])
                    rid_v = self.v.vid("relic", relic_raw)
                    tables[6].append([0, 2, oi, rid_v, -1, 0, 0, -1, 0])
                    orow[7] = 6
                    orow[8] = r_idx
                    tables[13].append([12, orow_i, 2, rid_v, 6, r_idx])
                card_raw = str(ro.get("card_id", "") or "")
                if card_raw:
                    c_idx = add_card_row({"id": card_raw}, ZONE_OFFER, oi, 1)
                    cid_v = self.v.card_id(card_raw, char_key)
                    tables[13].append([12, orow_i, 1, cid_v, 1, c_idx])
                n_refs = len(tables[13]) - first_ref
                if n_refs > 0:
                    orow[12] = first_ref
                    orow[13] = n_refs
                if not locked:
                    lbl = str(ro.get("label", "") or ro.get("text", "") or f"选项 {oi + 1}")
                    sub = str(ro.get("text", "") or lbl)
                    add_action(VERB_CHOOSE_OPTION, 12, orow_i, -1, ActionLabel(f"选项 {oi + 1}: {lbl}", sub, "event"))

        elif kind == KIND_REST:
            rest_opts = state.rest_options or ["Heal", "Smith"]
            glob[34] = 1
            for ri, ro in enumerate(rest_opts):
                rkey = _to_upper_snake(ro)
                if rkey == "REST":
                    rkey = "HEAL"
                elif rkey == "UPGRADE":
                    rkey = "SMITH"
                orow_i = len(tables[12])
                tables[12].append([2, 0, ri, self.v.vid("rest_option", rkey), 0, -1, -1, -1, -1, -1, -1, 0, -1, 0])
                if rkey == "HEAL":
                    heal_amt = int(state.max_hp * 0.30)
                    add_var(12, orow_i, -1, "Heal", heal_amt, heal_amt, heal_amt, 2)
                zh = _REST_ID_ZH.get(rkey, ro)
                sub = f"回复约 {int(state.max_hp * 0.30)} HP" if rkey == "HEAL" else "篝火强化"
                add_action(VERB_CHOOSE_OPTION, 12, orow_i, -1, ActionLabel(f"篝火：{zh}", sub, "rest"))

        elif kind == KIND_CARD_SELECT and state.deck_select is not None:
            ds = state.deck_select
            pk = str(ss_raw.get("prompt_key", "") or "")
            glob[24] = self.v.vid("prompt_key", pk, fallback_unk=False) if pk else 0
            glob[27] = max(1, int(ss_raw.get("min_select", 1) or 1))
            glob[28] = max(1, int(ss_raw.get("max_select", 1) or 1))
            glob[29] = 0
            can_skip_sel = bool(ss_raw.get("can_skip", False))
            glob[30] = 1 if can_skip_sel else 0
            if kind_sub == SUB_DECK_ENCHANT:
                eraw = _to_upper_snake(str(ss_raw.get("enchantment_id", ds.enchantment_id)), "ENCHANTMENT.")
                glob[60] = self.v.vid("enchantment", eraw, fallback_unk=False) if eraw else 0
                glob[61] = int(ds.enchantment_amount or 0)
            raw_sel = ss_raw.get("cards") or [
                {"id": c.id, "name": c.name, "type": c.card_type, "cost": c.cost, "upgrades": c.upgrades, "enchantment_id": c.enchantment_id, "vars": c.dynamic_vars}
                for c in ds.cards
            ]
            seen_sel: set[tuple] = set()
            for si, sc in enumerate(raw_sel):
                dedup_k = (str(sc.get("id", "")), int(sc.get("upgrades", 0) or 0), str(sc.get("enchantment_id", "")))
                if dedup_k in seen_sel:
                    continue
                seen_sel.add(dedup_k)
                crow_i = add_card_row(sc, ZONE_CHOICE, si, 1)
                cinfo = get_card_info(str(sc.get("id", "")), str(sc.get("name", "")), str(sc.get("type", "ATTACK")), int(sc.get("cost", 1)))
                cname = (str(sc.get("name", "")) or cinfo.zh_name) + ("+" if int(sc.get("upgrades", 0) or 0) > 0 else "")
                if sc.get("enchantment"):
                    cname = f"{cname}[{sc['enchantment']}]"
                add_action(VERB_SELECT_CARD, 1, crow_i, -1, ActionLabel(cname, f"{int(sc.get('cost', 1))}费 · 选择目标牌", "select"))
            if can_skip_sel:
                add_action(VERB_SKIP, -1, -1, -1, ActionLabel("跳过选择", "取消本次选择", "skip"))

        if not staged_actions:
            return None

        # --- Sort ACTIONS strictly ascending by (verb, seat, src_table, src_row, tgt_row, aux) ---
        staged_actions.sort(key=lambda item: tuple(item[0][:6]))
        # Deduplicate identical action keys
        action_labels: list[ActionLabel] = []
        last_key: tuple[int, ...] | None = None
        for arow, albl in staged_actions:
            akey = tuple(arow[:6])
            if akey == last_key:
                continue
            last_key = akey
            tables[15].append(arow)
            action_labels.append(albl)

        # --- Sort VARS by (owner_table, owner_row, target_row, var_id) & populate owner var_off/var_cnt ---
        vars_staged.sort(key=lambda r: (r[0], r[1], r[2], r[3]))
        tables[2] = vars_staged
        idx_v = 0
        nv = len(vars_staged)
        while idx_v < nv:
            ot = vars_staged[idx_v][0]
            orow = vars_staged[idx_v][1]
            start = idx_v
            while idx_v < nv and vars_staged[idx_v][0] == ot and vars_staged[idx_v][1] == orow:
                idx_v += 1
            if ot in VAR_OFF_COLS and 0 <= orow < len(tables[ot]):
                vo = VAR_OFF_COLS[ot]
                tables[ot][orow][vo] = start
                tables[ot][orow][vo + 1] = idx_v - start

        # --- PUB_RUN (Table 21, trailer idx 5, 1 row of 12 cols) ---
        trailers[5].append([0, 75, norm_v, elit_v, 3, 0, 0, 1000, 0, 200, 300, 8500])

        # --- Pack base tables 0..15 + directory ---
        base_blobs: list[bytes] = []
        dir_words: list[int] = []
        cur_off = DATA_OFFSET
        for tid in range(N_BASE_TABLES):
            blob = _pack_table_i32(tables[tid], BASE_N_COLS[tid])
            base_blobs.append(blob)
            dir_words.extend([tid, len(tables[tid]), BASE_N_COLS[tid], cur_off, _fnv1a32_i32(blob)])
            cur_off += len(blob)

        # --- Pack trailer chain (tables 16..31) ---
        trailer_chunks: list[bytes] = []
        for idx_t, (tid, ncols) in enumerate(TRAILER_SPECS):
            blob = _pack_table_i32(trailers[idx_t], ncols)
            data_off = cur_off + DIR_STRIDE * WORD
            t_dir = struct.pack("<5i", tid, len(trailers[idx_t]), ncols, data_off, _fnv1a32_i32(blob))
            trailer_chunks.append(t_dir)
            trailer_chunks.append(blob)
            cur_off = data_off + len(blob)

        total_bytes = cur_off
        flags = (1 << 5)  # TEAM_VIEW
        if tables[10]:
            flags |= (1 << 3)  # HAS_MAP
        if has_target_preview:
            flags |= (1 << 7)  # TARGET_PREVIEW

        header_words = [
            FRAME_MAGIC,
            SCHEMA_VERSION,
            1,  # MsgType.OBS
            self.v.vocab_hash,
            self.v.catalog_hash,
            self._episode_id,
            self._step_id,
            total_bytes,
            N_BASE_TABLES + len(TRAILER_SPECS),  # 32
            GLOBAL_LEN,
            flags,
            0,  # Result.IN_PROGRESS
            len(tables[15]),  # N_ACTIONS
            0,  # AUTO_STEPS
            150,  # HOST_US
            0,  # RESERVED
        ]

        out = bytearray(total_bytes)
        pos = 0
        hdr_b = struct.pack(f"<{HEADER_LEN}i", *header_words)
        out[pos : pos + len(hdr_b)] = hdr_b
        pos += len(hdr_b)
        glb_b = struct.pack(f"<{GLOBAL_LEN}i", *glob)
        out[pos : pos + len(glb_b)] = glb_b
        pos += len(glb_b)
        dir_b = struct.pack(f"<{len(dir_words)}i", *dir_words)
        out[pos : pos + len(dir_b)] = dir_b
        pos += len(dir_b)
        for b in base_blobs:
            out[pos : pos + len(b)] = b
            pos += len(b)
        for ch in trailer_chunks:
            out[pos : pos + len(ch)] = ch
            pos += len(ch)
        assert pos == total_bytes
        return bytes(out), action_labels, kind
