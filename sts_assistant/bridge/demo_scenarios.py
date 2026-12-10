"""Built-in realistic Slay the Spire 2 scenarios for testing & offline preview."""
from __future__ import annotations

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


def _starter_necrobinder_deck() -> list[Card]:
    return (
        [Card("Strike_Necrobinder", "打击", 1, card_type="ATTACK") for _ in range(4)]
        + [Card("Defend_Necrobinder", "防御", 1, card_type="SKILL") for _ in range(4)]
        + [
            Card("Bodyguard", "保镖", 1, card_type="SKILL"),
            Card("Unleash", "释放", 1, card_type="ATTACK"),
            Card("Blight Strike", "枯萎打击", 1, card_type="ATTACK"),
            Card("Dirge", "挽歌", 1, card_type="SKILL"),
        ]
    )


def _starter_regent_deck() -> list[Card]:
    return (
        [Card("Strike_Regent", "打击", 1, card_type="ATTACK") for _ in range(4)]
        + [Card("Defend_Regent", "防御", 1, card_type="SKILL") for _ in range(4)]
        + [
            Card("Falling Star", "陨星", 1, star_cost=2, card_type="ATTACK"),
            Card("Venerate", "崇敬", 1, card_type="SKILL"),
            Card("Solar Strike", "日耀打击", 1, card_type="ATTACK"),
            Card("Pillar of Creation", "创生之柱", 1, card_type="POWER"),
        ]
    )


def build_demo_combat() -> GameState:
    """Necrobinder combat showcasing Osty damage soak & Doom execution."""
    return GameState(
        character="NECROBINDER",
        ascension_level=10,
        act=1,
        floor=7,
        act_boss="Vantom",
        current_hp=48,
        max_hp=66,
        gold=145,
        screen_type=ScreenType.COMBAT,
        deck=_starter_necrobinder_deck(),
        relics=[Relic("Osty's Binding", "奥斯提之缚"), Relic("Book Repair Knife", "修书小刀")],
        potions=[Potion("Doom Potion", "灾厄药水", can_use=True, requires_target=True)],
        combat=CombatState(
            turn=2,
            energy=3,
            max_energy=3,
            osty_hp=6,
            osty_max_hp=12,
            player_block=0,
            hand=[
                Card("Reap", "收割灾厄", 2, card_type="ATTACK", has_target=True),
                Card("Blight Strike", "枯萎打击", 1, card_type="ATTACK", has_target=True),
                Card("Pull Aggro", "吸引仇恨", 1, card_type="SKILL"),
                Card("Grave Warden", "守墓人", 1, card_type="SKILL"),
                Card("Strike_Necrobinder", "打击", 1, card_type="ATTACK", has_target=True),
            ],
            monsters=[
                Monster(
                    "Byrdonis",
                    "暴鸟龙",
                    current_hp=38,
                    max_hp=72,
                    intent="ATTACK",
                    move_base_damage=16,
                    move_hits=1,
                    powers={"Doom": 18},
                ),
            ],
        ),
    )


def build_demo_draft() -> GameState:
    """Regent draft showcasing Star economy, Forge, and Enchantments."""
    return GameState(
        character="REGENT",
        ascension_level=10,
        act=2,
        floor=20,
        act_boss="Waterfall Giant",
        current_hp=58,
        max_hp=74,
        gold=165,
        screen_type=ScreenType.CARD_REWARD,
        deck=_starter_regent_deck(),
        relics=[Relic("Galactic Dust", "银河尘埃"), Relic("Kifuda", "木札")],
        card_choices=[
            Card("Big Bang", "宇宙大爆炸", 0, card_type="SKILL", rarity="RARE", enchantment="Swift"),
            Card("Sovereign Blade", "王权圣剑", 2, card_type="ATTACK", rarity="UNCOMMON"),
            Card("Astral Pulse", "星界脉冲", 1, star_cost=2, card_type="ATTACK", rarity="COMMON"),
        ],
        can_skip_card=True,
    )


def build_demo_map() -> GameState:
    nodes = {
        (1, 3): MapNode(1, 3, "E", children=[(1, 4), (2, 4)], has_emerald_key=False),
        (3, 3): MapNode(3, 3, "A", children=[(2, 4), (4, 4)]),
        (5, 3): MapNode(5, 3, "$", children=[(4, 4)]),
        (1, 4): MapNode(1, 4, "R", children=[(2, 5)]),
        (2, 4): MapNode(2, 4, "M", children=[(2, 5)]),
        (4, 4): MapNode(4, 4, "E", children=[(4, 5)], has_emerald_key=True),
        (2, 5): MapNode(2, 5, "T", children=[(2, 6)]),
        (4, 5): MapNode(4, 5, "R", children=[(2, 6)]),
        (2, 6): MapNode(2, 6, "R", children=[]),
    }
    return GameState(
        character="NECROBINDER",
        ascension_level=10,
        act=1,
        floor=4,
        act_boss="Vantom",
        current_hp=56,
        max_hp=66,
        gold=240,
        screen_type=ScreenType.MAP,
        deck=_starter_necrobinder_deck() + [Card("Reap", "收割灾厄", 2, card_type="ATTACK"), Card("Haunt", "缠绕", 1, card_type="SKILL")],
        relics=[Relic("Osty's Binding", "奥斯提之缚"), Relic("Bag of Preparation", "准备背包")],
        map_nodes=nodes,
        next_nodes=[(1, 3), (3, 3), (5, 3)],
    )


def build_demo_shop() -> GameState:
    return GameState(
        character="REGENT",
        ascension_level=10,
        act=2,
        floor=22,
        act_boss="Queen",
        current_hp=52,
        max_hp=74,
        gold=290,
        screen_type=ScreenType.SHOP_SCREEN,
        deck=_starter_regent_deck() + [Card("Doubt", "疑虑", -2, card_type="CURSE")],
        relics=[Relic("Galactic Dust", "银河尘埃"), Relic("Lunar Pastry", "月光糕点")],
        potions=[Potion("Star Potion", "星辉药水")],
        shop=ShopState(
            cards=[
                Card("Crown of Stars", "群星之冠", 2, card_type="POWER", price=125),
                Card("Glow", "星辉闪耀", 1, card_type="SKILL", enchantment="Adroit", price=72),
                Card("Celestial Guard", "天界守卫", 1, star_cost=1, card_type="SKILL", price=55),
            ],
            relics=[
                Relic("Regalite", "王权宝石", price=220),
                Relic("Orichalcum", "奥利哈刚", price=155),
            ],
            potions=[Potion("Fairy in a Bottle", "瓶中精灵", price=95)],
            purge_available=True,
            purge_cost=75,
        ),
    )


def build_demo_event() -> GameState:
    return GameState(
        character="NECROBINDER",
        ascension_level=10,
        act=2,
        floor=24,
        act_boss="Knowledge Demon",
        current_hp=44,
        max_hp=66,
        gold=130,
        screen_type=ScreenType.EVENT,
        deck=_starter_necrobinder_deck(),
        relics=[Relic("Osty's Binding", "奥斯提之缚"), Relic("Funerary Mask", "葬礼面具")],
        event=EventState(
            event_id="Kifuda Shrine",
            event_name="木札附魔祭坛",
            options=[
                EventOption(0, "失去 12 生命，为一张核心牌附魔 Swift (迅捷) 并获得遗物"),
                EventOption(1, "花费 60 金币，强化伙伴奥斯提上限 +6"),
                EventOption(2, "离开 (Leave)"),
            ],
        ),
    )


DEMO_SCENARIOS: dict[str, tuple[str, callable]] = {
    "combat": ("出牌选择", build_demo_combat),
    "draft": ("抓牌选择", build_demo_draft),
    "map": ("路线选择", build_demo_map),
    "shop": ("商店选择", build_demo_shop),
    "event": ("事件选择", build_demo_event),
}
