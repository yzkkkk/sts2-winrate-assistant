"""Real-time parser and watcher for Slay the Spire 2's current_run.save JSON file."""
from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sts_assistant.models import Card, GameState, MapNode, Potion, Relic, ScreenType

SAVE_MAP_TYPE_TO_SYMBOL: dict[str, str] = {
    "monster": "M",
    "elite": "E",
    "unknown": "?",
    "shop": "$",
    "rest_site": "R",
    "treasure": "T",
    "ancient": "A",
    "boss": "B",
}

SAVE_CHAR_MAP: dict[str, str] = {
    "CHARACTER.IRONCLAD": "IRONCLAD",
    "CHARACTER.SILENT": "THE_SILENT",
    "CHARACTER.THE_SILENT": "THE_SILENT",
    "CHARACTER.DEFECT": "DEFECT",
    "CHARACTER.NECROBINDER": "NECROBINDER",
    "CHARACTER.REGENT": "REGENT",
}


def _normalize_save_id(raw_id: str, prefix: str) -> str:
    """Convert 'RELIC.BURNING_BLOOD' or 'CARD.STRIKE_IRONCLAD' to canonical DB keys."""
    s = raw_id.removeprefix(prefix)
    special = {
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
    if s in special:
        return special[s]
    # Convert SNAKE_CASE to Title Case ('BURNING_BLOOD' -> 'Burning Blood')
    return " ".join(w.capitalize() for w in s.split("_") if w)


def find_latest_sts2_save() -> Path | None:
    """Locate the most recently modified current_run.save under %APPDATA%\\SlayTheSpire2."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    root = Path(appdata) / "SlayTheSpire2"
    if not root.exists():
        return None
    saves = [p for p in root.rglob("current_run*.save") if p.is_file() and "modded" not in str(p).lower()]
    if not saves:
        saves = [p for p in root.rglob("current_run*.save") if p.is_file()]
    if not saves:
        return None
    return max(saves, key=lambda p: p.stat().st_mtime)


def parse_sts2_save(data: dict[str, Any]) -> GameState | None:
    """Parse Slay the Spire 2 current_run.save JSON into GameState (map, deck, relics, HP, boss)."""
    players = data.get("players", [])
    if not players:
        return None
    p = players[0]

    raw_char = str(p.get("character_id", "CHARACTER.IRONCLAD"))
    character = SAVE_CHAR_MAP.get(raw_char, raw_char.removeprefix("CHARACTER."))

    act_idx = int(data.get("current_act_index", 0) or 0)
    acts = data.get("acts", [])
    act_obj = acts[act_idx] if 0 <= act_idx < len(acts) else {}

    visited = data.get("visited_map_coords", [])
    floor = max(1, len(visited))
    cur_coord: tuple[int, int] | None = None
    if visited:
        last = visited[-1]
        cur_coord = (int(last.get("col", 0)), int(last.get("row", 0)))

    deck: list[Card] = []
    for c in p.get("deck", []):
        cid = _normalize_save_id(str(c.get("id", "")), "CARD.")
        ench = str(c.get("enchantment", "")).removeprefix("ENCHANTMENT.")
        deck.append(
            Card(
                id=cid,
                name=cid,
                upgrades=int(c.get("current_upgrade_level", c.get("upgrades", 0)) or 0),
                enchantment=" ".join(w.capitalize() for w in ench.split("_")) if ench else "",
            )
        )

    relics = [
        Relic(id=_normalize_save_id(str(r.get("id", "")), "RELIC."), name=str(r.get("id", "")))
        for r in p.get("relics", [])
    ]
    potions = [
        Potion(id=_normalize_save_id(str(pt.get("id", "")), "POTION."), name=str(pt.get("id", "")))
        for pt in p.get("potions", [])
        if pt and pt.get("id")
    ]

    # Parse exact Act map DAG
    saved_map = act_obj.get("saved_map", {}) or {}
    nodes: dict[tuple[int, int], MapNode] = {}
    for pt in saved_map.get("points", []):
        coord = pt.get("coord", {})
        x, y = int(coord.get("col", 0)), int(coord.get("row", 0))
        sym = SAVE_MAP_TYPE_TO_SYMBOL.get(str(pt.get("type", "monster")).lower(), "M")
        children = [(int(ch.get("col", 0)), int(ch.get("row", 0))) for ch in pt.get("children", [])]
        nodes[(x, y)] = MapNode(x=x, y=y, symbol=sym, children=children)

    boss_pt = saved_map.get("boss")
    if isinstance(boss_pt, dict) and "coord" in boss_pt:
        bc = boss_pt["coord"]
        nodes[(int(bc.get("col", 3)), int(bc.get("row", 16)))] = MapNode(
            x=int(bc.get("col", 3)), y=int(bc.get("row", 16)), symbol="B", children=[]
        )

    next_nodes: list[tuple[int, int]] = []
    if cur_coord is not None and cur_coord in nodes:
        next_nodes = list(nodes[cur_coord].children)
    elif nodes:
        min_row = min(y for _, y in nodes)
        next_nodes = sorted([(x, y) for (x, y) in nodes if y == min_row])

    raw_boss = str(act_obj.get("rooms", {}).get("boss_id", ""))
    boss_name = _normalize_save_id(raw_boss, "ENCOUNTER.").removesuffix(" Boss")

    return GameState(
        character=character,
        ascension_level=int(data.get("ascension", 0) or 0),
        act=act_idx + 1,
        floor=floor,
        act_boss=boss_name,
        current_hp=int(p.get("current_hp", 80) or 0),
        max_hp=int(p.get("max_hp", 80) or 1),
        gold=int(p.get("gold", 99) or 0),
        screen_type=ScreenType.MAP if nodes else ScreenType.NONE,
        deck=deck,
        relics=relics,
        potions=potions,
        map_nodes=nodes,
        current_node=cur_coord,
        next_nodes=next_nodes,
    )


class SaveFileWatcher:
    """Monitors Slay the Spire 2's current_run.save for exact deck/relic/HP/map telemetry."""

    def __init__(self, on_save_state: Callable[[GameState], None], interval: float = 0.6) -> None:
        self.on_save_state = on_save_state
        self.interval = interval
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_mtime: float = 0.0
        self.latest_state: GameState | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _run(self) -> None:
        while not self._stop_event.is_set():
            save_path = find_latest_sts2_save()
            if save_path is not None:
                try:
                    mtime = save_path.stat().st_mtime
                    if mtime != self._last_mtime:
                        raw = save_path.read_text(encoding="utf-8")
                        data = json.loads(raw)
                        gs = parse_sts2_save(data)
                        if gs is not None:
                            self._last_mtime = mtime
                            self.latest_state = gs
                            self.on_save_state(gs)
                except Exception:
                    pass
            time.sleep(self.interval)
