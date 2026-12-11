"""Core data models for Slay the Spire 2 Assistant."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ScreenType(str, Enum):
    COMBAT = "COMBAT"
    CARD_REWARD = "CARD_REWARD"
    MAP = "MAP"
    SHOP_SCREEN = "SHOP_SCREEN"
    EVENT = "EVENT"
    REST = "REST"
    DECK_SELECT = "DECK_SELECT"
    CHEST = "CHEST"
    NONE = "NONE"


@dataclass
class Card:
    id: str
    name: str
    cost: int = 1
    star_cost: int = 0  # STS2 Regent Star cost
    card_type: str = "ATTACK"  # ATTACK, SKILL, POWER, STATUS, CURSE
    rarity: str = "COMMON"
    upgrades: int = 0
    enchantment: str = ""  # Display name (e.g. 蛇行 / Sharp)
    enchantment_id: str = ""  # Canonical English ID (e.g. Slither, Sharp, Adroit)
    enchantment_amount: int = 0
    affliction_id: str = ""  # STS2 Affliction ID (e.g. Entangled, Ringing, Bound)
    is_playable: bool = True
    has_target: bool = False
    aoe: bool = False
    replay_count: int = 0
    costs_x: bool = False
    exhausts: bool = False
    ethereal: bool = False
    eternal: bool = False
    uuid: str = ""
    price: int = 0
    dynamic_vars: dict[str, float] = field(default_factory=dict)

    @property
    def display_name(self) -> str:
        base = f"{self.name}+" if self.upgrades > 0 else self.name
        return f"{base}[{self.enchantment}]" if self.enchantment else base


@dataclass
class Relic:
    id: str
    name: str
    counter: int = -1
    price: int = 0


@dataclass
class Potion:
    id: str
    name: str
    can_use: bool = False
    requires_target: bool = False
    price: int = 0
    dynamic_vars: dict[str, float] = field(default_factory=dict)


@dataclass
class Monster:
    id: str
    name: str
    current_hp: int
    max_hp: int
    block: int = 0
    intent: str = "UNKNOWN"
    move_base_damage: int = 0
    move_hits: int = 1
    is_gone: bool = False
    powers: dict[str, int] = field(default_factory=dict)

    @property
    def incoming_damage(self) -> int:
        if self.is_gone or self.move_base_damage <= 0:
            return 0
        return self.move_base_damage * max(1, self.move_hits)

    @property
    def doom_stacks(self) -> int:
        return int(self.powers.get("Doom", 0))


@dataclass
class MapNode:
    x: int
    y: int
    symbol: str  # M, E, ?, $, R, T, B, A (Ancient)
    children: list[tuple[int, int]] = field(default_factory=list)
    has_emerald_key: bool = False


@dataclass
class ShopState:
    cards: list[Card] = field(default_factory=list)
    relics: list[Relic] = field(default_factory=list)
    potions: list[Potion] = field(default_factory=list)
    purge_available: bool = True
    purge_cost: int = 75


@dataclass
class EventOption:
    choice_index: int
    text: str
    label: str = ""
    relic_id: str = ""
    card_id: str = ""
    disabled: bool = False


@dataclass
class EventState:
    event_id: str
    event_name: str
    body_text: str = ""
    options: list[EventOption] = field(default_factory=list)


@dataclass
class DeckSelectState:
    mode: str = "ENCHANT"  # ENCHANT, UPGRADE, TRANSFORM, REMOVE, DUPLICATE, CHOOSE_DEBUFF, CHOOSE_CARD, POTION_REWARD
    prompt: str = ""
    enchantment_id: str = ""
    enchantment_name: str = ""
    enchantment_amount: int = 0
    max_potion_slots: int = 2
    cards: list[Card] = field(default_factory=list)
    potions: list[Potion] = field(default_factory=list)


@dataclass
class CombatState:
    turn: int = 1
    energy: int = 3
    max_energy: int = 3
    stars: int = 0  # STS2 Regent Star pool
    osty_hp: int = 0  # STS2 Necrobinder Osty companion HP
    osty_max_hp: int = 0
    forge_bonus: int = 0  # STS2 Regent Forge bonus
    player_block: int = 0
    cards_played_this_turn: int = 0
    player_powers: dict[str, int] = field(default_factory=dict)
    stance: str = "Neutral"
    hand: list[Card] = field(default_factory=list)
    draw_pile: list[Card] = field(default_factory=list)
    discard_pile: list[Card] = field(default_factory=list)
    exhaust_pile: list[Card] = field(default_factory=list)
    monsters: list[Monster] = field(default_factory=list)


@dataclass
class GameState:
    character: str = "NECROBINDER"  # IRONCLAD, THE_SILENT, DEFECT, NECROBINDER, REGENT
    ascension_level: int = 0
    act: int = 1
    floor: int = 1
    act_boss: str = ""
    current_hp: int = 66
    max_hp: int = 66
    gold: int = 99
    screen_type: ScreenType = ScreenType.NONE
    deck: list[Card] = field(default_factory=list)
    relics: list[Relic] = field(default_factory=list)
    potions: list[Potion] = field(default_factory=list)
    combat: CombatState | None = None
    card_choices: list[Card] = field(default_factory=list)
    can_skip_card: bool = True
    map_nodes: dict[tuple[int, int], MapNode] = field(default_factory=dict)
    current_node: tuple[int, int] | None = None
    next_nodes: list[tuple[int, int]] = field(default_factory=list)
    shop: ShopState | None = None
    event: EventState | None = None
    deck_select: DeckSelectState | None = None
    rest_options: list[str] = field(default_factory=list)
    keys: dict[str, bool] = field(default_factory=lambda: {"ruby": False, "emerald": False, "sapphire": False})
    raw_extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class RecommendationOption:
    rank: int
    title: str
    subtitle: str
    winrate_pct: float
    delta_pct: float
    reason: str
    tag: str = ""
    highlight_coords: list[tuple[int, int]] = field(default_factory=list)
    metric_top: str = ""
    metric_bottom: str = ""


@dataclass
class AnalysisResult:
    screen_type: ScreenType
    screen_title_zh: str
    baseline_winrate_pct: float
    summary: str
    options: list[RecommendationOption] = field(default_factory=list)
    engine_tag: str = ""
