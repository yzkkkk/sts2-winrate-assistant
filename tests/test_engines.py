"""Unit and integration tests for Slay the Spire 2 decision engines and STS2_MCP bridge."""
from __future__ import annotations

import json
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from sts_assistant.bridge.comm_parser import parse_comm_payload
from sts_assistant.bridge.comm_server import StateReceiverServer
from sts_assistant.bridge.demo_scenarios import (
    build_demo_combat,
    build_demo_draft,
    build_demo_event,
    build_demo_map,
    build_demo_shop,
)
from sts_assistant.bridge.save_watcher import parse_sts2_save
from sts_assistant.bridge.sts2_poller import STS2MCPPoller
from sts_assistant.engine import analyze_state
from sts_assistant.models import (
    Card,
    CombatState,
    DeckSelectState,
    EventOption,
    EventState,
    GameState,
    Monster,
    Potion,
    Relic,
    ScreenType,
    ShopState,
)


class TestSTS2DecisionEngines(unittest.TestCase):
    def test_necrobinder_combat_osty_and_doom_lethal(self) -> None:
        state = build_demo_combat()
        res = analyze_state(state)
        self.assertEqual(res.screen_type, ScreenType.COMBAT)
        self.assertGreaterEqual(len(res.options), 2)
        top = res.options[0]
        self.assertEqual(top.rank, 1)
        # Reap (14 dmg + 10 doom) + Blight Strike (8 dmg + 8 doom) -> 22 dmg + 18+18=36 doom on 38 HP Byrdonis = instant kill!
        self.assertIn("收割灾厄", top.title)
        self.assertIn("斩杀", top.tag)

    def test_regent_star_cost_enforcement(self) -> None:
        state = GameState(
            character="REGENT",
            act=1,
            floor=3,
            current_hp=65,
            max_hp=74,
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=1,
                energy=3,
                stars=1,  # Only 1 star available: cannot play 2-star Falling Star until Venerate gains +2 stars!
                hand=[
                    Card("Falling Star", "陨星", 1, star_cost=2, card_type="ATTACK", has_target=True),
                    Card("Venerate", "崇敬", 1, card_type="SKILL"),
                    Card("Strike_Regent", "打击", 1, card_type="ATTACK", has_target=True),
                ],
                monsters=[Monster("Nibbit", "啃咬怪", current_hp=30, max_hp=30, intent="ATTACK", move_base_damage=10)],
            ),
        )
        res = analyze_state(state)
        top = res.options[0]
        # Must play Venerate before Falling Star, or not play Falling Star alone
        if "陨星" in top.title:
            self.assertLess(top.title.index("崇敬"), top.title.index("陨星"))

    def test_setup_strike_first_beats_strike_first(self) -> None:
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=1,
            floor=8,
            current_hp=63,
            max_hp=80,
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=1,
                energy=3,
                hand=[
                    Card("Strike_R", "打击", 1, card_type="ATTACK", has_target=True),
                    Card("Strike_R", "打击", 1, card_type="ATTACK", has_target=True),
                    Card(
                        "Setup Strike",
                        "Setup Strike",
                        1,
                        card_type="ATTACK",
                        upgrades=1,
                        has_target=True,
                        dynamic_vars={"Damage": 9, "StrengthPower": 4},
                    ),
                ],
                monsters=[Monster("Construct", "构筑体", current_hp=65, max_hp=65, intent="BUFF", move_base_damage=0)],
            ),
        )
        res = analyze_state(state)
        self.assertGreaterEqual(len(res.options), 2)
        self.assertTrue(res.options[0].title.startswith("预备打击+"))
        self.assertGreater(res.options[0].delta_pct, res.options[1].delta_pct)
        self.assertIn("36", res.options[0].subtitle)

    def test_combat_uses_block_potion_to_prevent_lethal(self) -> None:
        from sts_assistant.models import Potion
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=1,
            floor=9,
            current_hp=15,
            max_hp=80,
            potions=[Potion("Block Potion", "格挡药水", can_use=True)],
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=2,
                energy=1,
                hand=[Card("Defend_R", "防御", 1, card_type="SKILL")],
                monsters=[Monster("Byrdonis", "暴鸟龙", current_hp=50, max_hp=70, intent="ATTACK", move_base_damage=24)],
            ),
        )
        res = analyze_state(state)
        self.assertIn("[药]格挡药水", res.options[0].title)

    def test_combat_does_not_waste_potion_on_trivial_turn(self) -> None:
        from sts_assistant.models import Potion
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=1,
            floor=4,
            current_hp=70,
            max_hp=80,
            potions=[Potion("Fire Potion", "火焰药水", can_use=True)],
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=1,
                energy=2,
                hand=[
                    Card("Defend_R", "防御", 1, card_type="SKILL"),
                    Card("Strike_R", "打击", 1, card_type="ATTACK", has_target=True),
                ],
                monsters=[Monster("Nibbit", "啃咬怪", current_hp=45, max_hp=45, intent="ATTACK", move_base_damage=4)],
            ),
        )
        res = analyze_state(state)
        self.assertNotIn("[药]", res.options[0].title)

    def test_combat_multi_wriggler_targets_individual_attacking_enemy(self) -> None:
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=1,
            floor=12,
            current_hp=47,
            max_hp=80,
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=3,
                energy=3,
                hand=[
                    Card("Setup Strike", "预备打击", 1, card_type="ATTACK", upgrades=1, has_target=True, dynamic_vars={"Damage": 9, "StrengthPower": 4}),
                    Card("Pommel Strike", "剑柄打击", 1, card_type="ATTACK", has_target=True),
                    Card("Strike_R", "打击", 1, card_type="ATTACK", has_target=True),
                    Card("Defend_R", "防御", 1, card_type="SKILL"),
                ],
                monsters=[
                    Monster("Wriggler", "蠕虫", current_hp=19, max_hp=19, intent="ATTACK", move_base_damage=6),
                    Monster("Wriggler", "蠕虫", current_hp=20, max_hp=20, intent="BUFF+STATUS", move_base_damage=0),
                    Monster("Wriggler", "蠕虫", current_hp=21, max_hp=21, intent="ATTACK", move_base_damage=6),
                    Monster("Wriggler", "蠕虫", current_hp=17, max_hp=17, intent="UNKNOWN", move_base_damage=0),
                ],
            ),
        )
        res = analyze_state(state)
        top_title = res.options[0].title
        # Should specify exact individual index (1号 or 3号) and kill one of the attacking Wrigglers!
        self.assertTrue("→1号" in top_title or "→3号" in top_title)
        self.assertNotIn("→2号", top_title)
        self.assertIn("1号(19血·打6)", res.summary)
        self.assertIn("2号(20血·强化+塞牌)", res.summary)

    def test_combat_zero_cost_enchanted_bash_plays_all_four_attacks(self) -> None:
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=1,
            floor=15,
            current_hp=39,
            max_hp=80,
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=2,
                energy=3,
                hand=[
                    Card("Defend_R", "防御", 1, card_type="SKILL"),
                    Card("Bash", "痛击", 0, card_type="ATTACK", enchantment="滑行", has_target=True, dynamic_vars={"Damage": 8, "VulnerablePower": 2}),
                    Card("Strike_R", "打击", 1, card_type="ATTACK", has_target=True, dynamic_vars={"Damage": 6}),
                    Card("Thunderclap", "闪电霹雳", 1, card_type="ATTACK", has_target=True, dynamic_vars={"Damage": 12}),
                    Card("Molten Fist", "熔融之拳", 1, card_type="ATTACK", has_target=True, dynamic_vars={"Damage": 10}),
                ],
                monsters=[Monster("Statue", "雕像", current_hp=74, max_hp=127, intent="BUFF", move_base_damage=0)],
            ),
        )
        res = analyze_state(state)
        top = res.options[0]
        # Must play 0-cost Bash FIRST, then all three 1-cost attacks (total 4 cards played!)
        self.assertTrue(top.title.startswith("痛击"))
        self.assertEqual(top.title.count("→"), 3)

    def test_draft_regent_enchanted_big_bang(self) -> None:
        state = build_demo_draft()
        res = analyze_state(state)
        self.assertEqual(res.screen_type, ScreenType.CARD_REWARD)
        self.assertEqual(len(res.options), 4)
        self.assertIn("宇宙大爆炸", res.options[0].title)
        self.assertIn("迅捷", res.options[0].title)
        self.assertGreater(res.options[0].delta_pct, 0.0)

    def test_draft_thin_deck_recommends_skip_over_dilution(self) -> None:
        # Thin 12-card Act 2 Ironclad deck with core scaling & frontload already solved
        thin_deck = [
            Card("Bash", "痛击", 2, card_type="ATTACK", upgrades=1),
            Card("Immolate", "献祭", 2, card_type="ATTACK", upgrades=1),
            Card("Inflame", "燃烧", 1, card_type="POWER", upgrades=1),
            Card("Feel No Pain", "无惧疼痛", 1, card_type="POWER"),
            Card("Battle Trance", "战斗专注", 0, card_type="SKILL"),
            Card("Shrug It Off", "耸肩无视", 1, card_type="SKILL"),
            Card("Shrug It Off", "耸肩无视", 1, card_type="SKILL"),
            Card("Pommel Strike", "剑柄打击", 1, card_type="ATTACK"),
            Card("Pommel Strike", "剑柄打击", 1, card_type="ATTACK"),
            Card("Strike_R", "打击", 1, card_type="ATTACK"),
            Card("Defend_R", "防御", 1, card_type="SKILL"),
            Card("Defend_R", "防御", 1, card_type="SKILL"),
        ]
        state = GameState(
            character="IRONCLAD",
            act=2,
            floor=25,
            current_hp=65,
            max_hp=80,
            screen_type=ScreenType.CARD_REWARD,
            deck=thin_deck,
            card_choices=[
                Card("Cleave", "顺劈斩", 1, card_type="ATTACK"),
                Card("Anger", "愤怒", 0, card_type="ATTACK"),
                Card("Pommel Strike", "剑柄打击", 1, card_type="ATTACK"),
            ],
            can_skip_card=True,
        )
        res = analyze_state(state)
        self.assertIn("跳过", res.options[0].title)
        self.assertEqual(res.options[0].tag, "最优")
        # Mediocre / duplicate cards in a thin Act 2 deck should show negative winrate delta
        for opt in res.options[1:]:
            self.assertLess(opt.delta_pct, 0.0)

    def test_map_recommendation_with_ancient_node(self) -> None:
        state = build_demo_map()
        res = analyze_state(state)
        self.assertEqual(res.screen_type, ScreenType.MAP)
        self.assertEqual(len(res.options), 3)
        titles = " ".join(o.title for o in res.options)
        self.assertIn("先古之民", titles)

    def test_shop_recommendation_sts2(self) -> None:
        state = build_demo_shop()
        res = analyze_state(state)
        self.assertEqual(res.screen_type, ScreenType.SHOP_SCREEN)
        self.assertGreaterEqual(len(res.options), 4)
        top_titles = " ".join(o.title for o in res.options[:3])
        self.assertTrue("疑虑" in top_titles or "王权宝石" in top_titles or "群星之冠" in top_titles)

    def test_shop_does_not_recommend_removing_temporary_curse_guilty(self) -> None:
        from sts_assistant.models import ShopState
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=1,
            floor=7,
            current_hp=63,
            max_hp=80,
            gold=133,
            screen_type=ScreenType.SHOP_SCREEN,
            deck=[
                Card("Guilty", "愧疚", -2, card_type="CURSE"),
                Card("Strike_R", "打击", 1, card_type="ATTACK"),
                Card("Defend_R", "防御", 1, card_type="SKILL"),
                Card("Bash", "痛击", 2, card_type="ATTACK"),
            ],
            shop=ShopState(
                cards=[
                    Card("Molten Fist", "熔融之拳", 1, card_type="ATTACK", price=51),
                    Card("True Grit", "坚毅", 1, card_type="SKILL", price=48),
                    Card("Stampede", "踩踏", 2, card_type="POWER", price=75),
                ],
                purge_available=True,
                purge_cost=100,
            ),
        )
        res = analyze_state(state)
        titles = " ".join(o.title for o in res.options)
        self.assertNotIn("愧疚", titles)
        self.assertNotIn("Guilty", titles)
        self.assertIn("熔融之拳", titles)

    def test_event_recommendation_kifuda_shrine(self) -> None:
        state = build_demo_event()
        res = analyze_state(state)
        self.assertEqual(res.screen_type, ScreenType.EVENT)
        self.assertEqual(len(res.options), 3)
        self.assertIn("附魔", res.options[0].title)

    def test_rest_site_healthy_prefers_smith_bash_over_strike(self) -> None:
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=1,
            floor=9,
            current_hp=69,
            max_hp=80,
            screen_type=ScreenType.REST,
            deck=[
                Card("Strike_R", "打击", 1, card_type="ATTACK"),
                Card("Defend_R", "防御", 1, card_type="SKILL"),
                Card("Bash", "痛击", 2, card_type="ATTACK"),
                Card("Setup Strike", "预备打击", 1, card_type="ATTACK"),
            ],
            rest_options=["Heal", "Smith"],
        )
        res = analyze_state(state)
        self.assertEqual(res.screen_title_zh, "篝火选择")
        self.assertIn("敲牌升级", res.options[0].title)
        self.assertTrue("痛击" in res.options[0].title or "预备打击" in res.options[0].title)

    def test_rest_site_low_hp_with_stone_humidifier_prefers_rest(self) -> None:
        from sts_assistant.models import Relic
        state = GameState(
            character="IRONCLAD",
            ascension_level=9,
            act=1,
            floor=11,
            current_hp=32,
            max_hp=80,
            screen_type=ScreenType.REST,
            relics=[Relic("Stone Humidifier", "石炉加湿器")],
            deck=[
                Card("Strike_R", "打击", 1, card_type="ATTACK"),
                Card("Bash", "痛击", 2, card_type="ATTACK"),
            ],
            rest_options=["Heal", "Smith"],
        )
        res = analyze_state(state)
        self.assertIn("休息回血", res.options[0].title)
        self.assertIn("石炉加湿器", res.options[0].reason)

    def test_high_ascension_elite_caution_when_low_hp_no_potions(self) -> None:
        from sts_assistant.models import MapNode
        nodes = {
            (0, 1): MapNode(0, 1, "E", children=[(0, 2)]),
            (1, 1): MapNode(1, 1, "R", children=[(0, 2)]),
            (0, 2): MapNode(0, 2, "M", children=[]),
        }
        state = GameState(
            character="IRONCLAD",
            ascension_level=10,
            act=1,
            floor=5,
            current_hp=38,
            max_hp=80,
            screen_type=ScreenType.MAP,
            deck=[Card("Strike_R", "打击", 1, card_type="ATTACK") for _ in range(5)],
            potions=[],
            map_nodes=nodes,
            next_nodes=[(0, 1), (1, 1)],
        )
        res = analyze_state(state)
        self.assertIn("篝火", res.options[0].title)


class TestSTS2BridgeAndPoller(unittest.TestCase):
    def test_parse_sts2_mcp_payload(self) -> None:
        raw = {
            "in_game": True,
            "game_state": {
                "class": "NECROBINDER",
                "ascension_level": 10,
                "act": 2,
                "floor": 18,
                "act_boss": "Waterfall Giant",
                "current_hp": 46,
                "max_hp": 66,
                "gold": 120,
                "screen_type": "Combat",
                "combat_state": {
                    "turn": 1,
                    "player": {"block": 0, "energy": 3, "max_energy": 3, "osty_hp": 8, "powers": []},
                    "hand": [
                        {
                            "id": "Blight Strike",
                            "name": "Blight Strike",
                            "cost": 1,
                            "type": "ATTACK",
                            "enchantment": "Sharp",
                            "is_playable": True,
                            "has_target": True,
                        },
                        {"id": "Bodyguard", "name": "Bodyguard", "cost": 1, "type": "SKILL", "is_playable": True},
                    ],
                    "monsters": [
                        {
                            "id": "Byrdonis",
                            "name": "Byrdonis",
                            "current_hp": 45,
                            "max_hp": 45,
                            "block": 0,
                            "intent": "ATTACK",
                            "move_adjusted_damage": 14,
                            "move_hits": 1,
                            "powers": {"Doom": 10},
                        }
                    ],
                },
            },
        }
        gs = parse_comm_payload(raw)
        self.assertIsNotNone(gs)
        assert gs is not None
        self.assertEqual(gs.character, "NECROBINDER")
        self.assertIsNotNone(gs.combat)
        assert gs.combat is not None
        self.assertEqual(gs.combat.osty_hp, 8)
        self.assertEqual(gs.combat.hand[0].enchantment, "Sharp")
        res = analyze_state(gs)
        self.assertEqual(res.screen_title_zh, "出牌选择")
        self.assertGreaterEqual(len(res.options), 1)

    def test_sts2_mcp_http_poller(self) -> None:
        sample = {
            "in_game": True,
            "game_state": {
                "class": "REGENT",
                "act": 1,
                "floor": 5,
                "current_hp": 70,
                "max_hp": 74,
                "gold": 110,
                "screen_type": "CARD_REWARD",
                "screen_state": {
                    "cards": [{"id": "Big Bang", "name": "Big Bang", "cost": 0, "type": "SKILL"}],
                    "skip_available": True,
                },
            },
        }

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/state":
                    body = json.dumps(sample).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *_args) -> None:
                pass

        httpd = HTTPServer(("127.0.0.1", 0), Handler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()

        received: list[tuple[GameState | None, str]] = []
        poller = STS2MCPPoller(
            on_state=lambda s, src: received.append((s, src)),
            base_url=f"http://127.0.0.1:{port}",
            poll_interval=0.05,
        )
        poller.start()
        try:
            for _ in range(30):
                if received:
                    break
                time.sleep(0.05)
            self.assertGreaterEqual(len(received), 1)
            st, src = received[0]
            self.assertIn("STS2_MCP", src)
            assert st is not None
            self.assertEqual(st.character, "REGENT")
            self.assertEqual(st.screen_type, ScreenType.CARD_REWARD)
        finally:
            poller.stop()
            httpd.shutdown()
            httpd.server_close()

    def test_tcp_server_receives_state(self) -> None:
        received: list[GameState | None] = []
        srv = StateReceiverServer(on_state=lambda s, _src: received.append(s), port=17429)
        srv.start()
        try:
            time.sleep(0.1)
            payload = {
                "in_game": True,
                "game_state": {
                    "class": "NECROBINDER",
                    "act": 1,
                    "floor": 2,
                    "current_hp": 60,
                    "max_hp": 66,
                    "gold": 100,
                    "screen_type": "CARD_REWARD",
                    "screen_state": {
                        "cards": [{"id": "Dirge", "name": "Dirge", "cost": 1, "type": "SKILL"}],
                        "skip_available": True,
                    },
                },
            }
            with socket.create_connection(("127.0.0.1", 17429), timeout=2.0) as cli:
                cli.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            for _ in range(20):
                if received:
                    break
                time.sleep(0.05)
            self.assertEqual(len(received), 1)
            assert received[0] is not None
            self.assertEqual(received[0].character, "NECROBINDER")
        finally:
            srv.stop()

    def test_parse_sts2_save_file(self) -> None:
        sample_save = {
            "ascension": 6,
            "current_act_index": 0,
            "visited_map_coords": [{"col": 3, "row": 0}],
            "acts": [
                {
                    "rooms": {"boss_id": "ENCOUNTER.CEREMONIAL_BEAST_BOSS"},
                    "saved_map": {
                        "boss": {"coord": {"col": 3, "row": 16}, "type": "boss"},
                        "points": [
                            {"coord": {"col": 0, "row": 1}, "type": "monster", "children": [{"col": 0, "row": 2}]},
                            {"coord": {"col": 0, "row": 2}, "type": "elite", "children": []},
                            {"coord": {"col": 5, "row": 1}, "type": "unknown", "children": []},
                        ],
                    },
                }
            ],
            "players": [
                {
                    "character_id": "CHARACTER.IRONCLAD",
                    "current_hp": 80,
                    "max_hp": 80,
                    "gold": 99,
                    "deck": [{"id": "CARD.STRIKE_IRONCLAD"}, {"id": "CARD.BASH"}],
                    "relics": [{"id": "RELIC.BURNING_BLOOD"}],
                    "potions": [],
                }
            ],
        }
        gs = parse_sts2_save(sample_save)
        self.assertIsNotNone(gs)
        assert gs is not None
        self.assertEqual(gs.character, "IRONCLAD")
        self.assertEqual(gs.ascension_level, 6)
        self.assertEqual(gs.act_boss, "Ceremonial Beast")
        self.assertEqual(len(gs.deck), 2)
        self.assertEqual(gs.next_nodes and len(gs.next_nodes), 2)
        res = analyze_state(gs)
        self.assertEqual(res.screen_title_zh, "路线选择")

    def test_parse_clrmd_neow_payload(self) -> None:
        raw = {
            "in_game": True,
            "source": "ClrMD",
            "game_state": {
                "class": "CHARACTER.IRONCLAD",
                "ascension_level": 6,
                "act": 1,
                "floor": 1,
                "current_hp": 64,
                "max_hp": 80,
                "gold": 99,
                "screen_type": "EVENT",
                "deck": [
                    {"id": "CARD.STRIKE_IRONCLAD", "type": "ATTACK", "cost": 1, "upgrades": 0},
                    {"id": "CARD.BASH", "type": "ATTACK", "cost": 2, "upgrades": 0},
                ],
                "relics": [{"id": "RELIC.BURNING_BLOOD", "counter": 1}],
                "screen_state": {
                    "event_id": "EVENT.NEOW",
                    "options": [
                        {"choice_index": 0, "text_key": "NEOW.pages.INITIAL.options.STONE_HUMIDIFIER", "relic_id": "RELIC.STONE_HUMIDIFIER", "disabled": False},
                        {"choice_index": 1, "text_key": "NEOW.pages.INITIAL.options.NEW_LEAF", "relic_id": "RELIC.NEW_LEAF", "disabled": False},
                        {"choice_index": 2, "text_key": "NEOW.pages.INITIAL.options.NEOWS_BONES", "relic_id": "RELIC.NEOWS_BONES", "disabled": False},
                    ],
                },
            },
        }
        gs = parse_comm_payload(raw)
        self.assertIsNotNone(gs)
        assert gs is not None
        self.assertEqual(gs.character, "IRONCLAD")
        res = analyze_state(gs)
        self.assertEqual(res.screen_title_zh, "事件选择")
        self.assertEqual(len(res.options), 3)
        self.assertIn("涅奥骨骰", res.options[0].title)

    def test_combat_twin_strike_multi_hit_beats_strike(self) -> None:
        """Reproduce screenshot: 1 energy vs Vulnerable Boss (165 HP), Twin Strike (5x2=14) must beat Strike (9)."""
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=1,
            floor=17,
            current_hp=45,
            max_hp=80,
            gold=289,
            screen_type=ScreenType.COMBAT,
            potions=[Potion("Fysh Oil", "异鱼之油", can_use=True, dynamic_vars={"StrengthPower": 1, "DexterityPower": 1})],
            combat=CombatState(
                turn=2,
                energy=1,
                max_energy=3,
                player_block=6,
                hand=[
                    Card("Bash", "痛击", cost=3, upgrades=1, enchantment="蛇行", enchantment_id="Slither", dynamic_vars={"Damage": 10, "VulnerablePower": 3}),
                    Card("Strike_R", "打击", cost=1, dynamic_vars={"Damage": 6}),
                    Card("Twin Strike", "双重打击", cost=1, dynamic_vars={"Damage": 5, "HitCount": 2}),
                ],
                monsters=[
                    Monster("Ceremonial Beast", "仪式巨兽", 165, 252, intent="ATTACK+BUFF", move_base_damage=18, move_hits=1, powers={"Vulnerable": 4}),
                ],
            ),
        )
        res = analyze_state(state)
        self.assertEqual(res.options[0].title, "双重打击")
        self.assertIn("敌人剩余总血量 151", res.options[0].subtitle)
        strike_opt = next(o for o in res.options if o.title == "打击")
        self.assertIn("敌人剩余总血量 156", strike_opt.subtitle)
        self.assertGreater(res.options[0].winrate_pct, strike_opt.winrate_pct)

    def test_combat_unknown_card_dynamic_hitcount_aoe_and_enchantment(self) -> None:
        """Cards not in CARD_DB should still read HitCount, aoe, and Sharp/Glam enchantments dynamically."""
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=2,
            floor=20,
            current_hp=60,
            max_hp=80,
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=1,
                energy=1,
                max_energy=3,
                hand=[
                    Card("Strike_R", "打击", cost=1, dynamic_vars={"Damage": 6}),
                    Card(
                        "Mystery Flurry",
                        "神秘连击",
                        cost=1,
                        aoe=True,
                        enchantment="锋锐",
                        enchantment_id="Sharp",
                        enchantment_amount=2,
                        dynamic_vars={"Damage": 4, "HitCount": 3},
                    ),
                ],
                monsters=[
                    Monster("Nibbit", "啃咬怪", 20, 20, intent="ATTACK", move_base_damage=8),
                    Monster("Nibbit", "啃咬怪", 20, 20, intent="ATTACK", move_base_damage=8),
                ],
            ),
        )
        res = analyze_state(state)
        # (4 + 2 Sharp) * 3 hits = 18 damage to BOTH enemies -> 2 + 2 = 4 HP left total!
        self.assertIn("神秘连击", res.options[0].title)
        self.assertIn("敌人剩余总血量 4", res.options[0].subtitle)

    def test_combat_ringing_debuff_limits_to_one_card_and_dedupes_orders(self) -> None:
        """Reproduce Ceremonial Beast Ringing (昏眩) screenshot: at most 1 card per turn."""
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=1,
            floor=17,
            current_hp=33,
            max_hp=80,
            gold=289,
            screen_type=ScreenType.COMBAT,
            potions=[Potion("Fysh Oil", "异鱼之油", can_use=True, dynamic_vars={"StrengthPower": 1, "DexterityPower": 1})],
            combat=CombatState(
                turn=5,
                energy=3,
                max_energy=3,
                player_block=0,
                cards_played_this_turn=0,
                player_powers={"Dexterity": 1, "Ringing": 1},
                hand=[
                    Card("Defend_R", "防御", cost=1, card_type="SKILL", dynamic_vars={"Block": 5}),
                    Card("Pommel Strike", "剑柄打击", cost=1, card_type="ATTACK", dynamic_vars={"Damage": 9, "Cards": 1}),
                    Card("Anger", "愤怒", cost=0, card_type="ATTACK", dynamic_vars={"Damage": 6}),
                    Card("Defend_R", "防御", cost=1, card_type="SKILL", dynamic_vars={"Block": 5}),
                    Card("Strike_R", "打击", cost=1, card_type="ATTACK", dynamic_vars={"Damage": 6}),
                ],
                monsters=[
                    Monster("Ceremonial Beast", "仪式巨兽", 47, 252, intent="ATTACK", move_base_damage=15, move_hits=1, powers={"Vulnerable": 1}),
                ],
            ),
        )
        res = analyze_state(state)
        self.assertIn("昏眩(限1张)", res.summary)
        for opt in res.options:
            parts = [p.strip() for p in opt.title.split("→")] if "直接结束回合" not in opt.title else []
            non_potion_cards = [p for p in parts if not p.startswith("[药]")]
            self.assertLessEqual(len(non_potion_cards), 1, f"Violated Ringing 1-card limit: {opt.title}")

        # Once 1 card has already been played this turn, 0 more cards may be played
        state.combat.cards_played_this_turn = 1
        res2 = analyze_state(state)
        for opt in res2.options:
            parts = [p.strip() for p in opt.title.split("→")] if "直接结束回合" not in opt.title else []
            non_potion_cards = [p for p in parts if not p.startswith("[药]")]
            self.assertEqual(len(non_potion_cards), 0, f"Should play 0 more cards after Ringing used: {opt.title}")

    def test_event_darv_ancient_relics_and_dusty_tome_card(self) -> None:
        """Darv offering Pandora's Box, Runic Pyramid, Dusty Tome (Corruption+) must score all 3 relics accurately."""
        raw = {
            "in_game": True,
            "source": "ClrMD",
            "game_state": {
                "class": "CHARACTER.IRONCLAD",
                "ascension_level": 6,
                "act": 2,
                "floor": 18,
                "current_hp": 68,
                "max_hp": 80,
                "gold": 364,
                "screen_type": "EVENT",
                "deck": [
                    {"id": "CARD.STRIKE_IRONCLAD", "type": "ATTACK", "cost": 1},
                    {"id": "CARD.STRIKE_IRONCLAD", "type": "ATTACK", "cost": 1},
                    {"id": "CARD.STRIKE_IRONCLAD", "type": "ATTACK", "cost": 1},
                    {"id": "CARD.STRIKE_IRONCLAD", "type": "ATTACK", "cost": 1},
                    {"id": "CARD.DEFEND_IRONCLAD", "type": "SKILL", "cost": 1},
                    {"id": "CARD.DEFEND_IRONCLAD", "type": "SKILL", "cost": 1},
                    {"id": "CARD.DEFEND_IRONCLAD", "type": "SKILL", "cost": 1},
                    {"id": "CARD.OFFERING", "type": "SKILL", "cost": 0},
                    {"id": "CARD.SHRUG_IT_OFF", "type": "SKILL", "cost": 1},
                    {"id": "CARD.BLUDGEON", "type": "ATTACK", "cost": 3, "upgrades": 1},
                ],
                "relics": [{"id": "RELIC.BURNING_BLOOD"}, {"id": "RELIC.HAPPY_FLOWER"}],
                "screen_state": {
                    "event_id": "EVENT.DARV",
                    "event_name": "达弗",
                    "options": [
                        {"choice_index": 0, "label": "潘多拉魔盒", "text": "变化所有“打击”和“防御”。", "relic_id": "RELIC.PANDORAS_BOX", "card_id": ""},
                        {"choice_index": 1, "label": "符文金字塔", "text": "你在回合结束时不再自动丢弃所有手牌。", "relic_id": "RELIC.RUNIC_PYRAMID", "card_id": ""},
                        {"choice_index": 2, "label": "尘封魔典", "text": "获得腐化+。", "relic_id": "RELIC.DUSTY_TOME", "card_id": "CARD.CORRUPTION"},
                    ],
                },
            },
        }
        gs = parse_comm_payload(raw)
        self.assertIsNotNone(gs)
        assert gs is not None
        res = analyze_state(gs)
        self.assertEqual(len(res.options), 3)
        # All 3 must have substantial positive winrate gain (none stuck at 0.0%)
        for opt in res.options:
            self.assertGreater(opt.delta_pct, 5.0, f"Ancient relic option scored too low: {opt}")
        self.assertIn("符文金字塔", res.options[0].title)
        pandora = next(o for o in res.options if "潘多拉魔盒" in o.title)
        self.assertIn("7张", pandora.reason)
        tome = next(o for o in res.options if "尘封魔典" in o.title)
        self.assertIn("腐化+", tome.reason)

    def test_deck_select_enchant_vigorous_prefers_multi_hit_and_aoe(self) -> None:
        """Vigorous +8 enchant selection screen must prioritize Twin Strike (2 hits) and Thunderclap (AOE)."""
        raw = {
            "in_game": True,
            "source": "ClrMD",
            "game_state": {
                "class": "CHARACTER.IRONCLAD",
                "ascension_level": 6,
                "act": 2,
                "floor": 20,
                "current_hp": 62,
                "max_hp": 80,
                "gold": 375,
                "screen_type": "DECK_SELECT",
                "screen_state": {
                    "mode": "ENCHANT",
                    "prompt": "选择1张牌来附魔。",
                    "enchantment_id": "ENCHANTMENT.VIGOROUS",
                    "enchantment_name": "活力",
                    "enchantment_amount": 8,
                    "cards": [
                        {"id": "CARD.STRIKE_IRONCLAD", "name": "打击", "type": "ATTACK", "cost": 1, "vars": {"Damage": 6}},
                        {"id": "CARD.BLUDGEON", "name": "重锤", "type": "ATTACK", "cost": 3, "upgrades": 1, "vars": {"Damage": 42}},
                        {"id": "CARD.THUNDERCLAP", "name": "闪电霹雳", "type": "ATTACK", "cost": 1, "aoe": True, "vars": {"Damage": 4, "VulnerablePower": 1}},
                        {"id": "CARD.ANGER", "name": "愤怒", "type": "ATTACK", "cost": 0, "vars": {"Damage": 6}},
                        {"id": "CARD.TWIN_STRIKE", "name": "双重打击", "type": "ATTACK", "cost": 1, "vars": {"Damage": 5, "HitCount": 2}},
                    ],
                },
            },
        }
        gs = parse_comm_payload(raw)
        self.assertIsNotNone(gs)
        assert gs is not None
        res = analyze_state(gs)
        self.assertEqual(res.screen_type, ScreenType.DECK_SELECT)
        self.assertEqual(res.options[0].title, "双重打击")
        self.assertEqual(res.options[1].title, "闪电霹雳")

    def test_combat_stone_armor_plating_and_hard_to_kill(self) -> None:
        """Stone Armor PlatingPower must count as end-of-turn block and scale by stacks; HardToKill caps per-hit dmg."""
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=2,
            floor=30,
            current_hp=18,
            max_hp=80,
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=1,
                energy=2,
                max_energy=3,
                player_powers={"Dexterity": 1, "Strength": 4},
                hand=[
                    Card("Defend_R", "防御", cost=1, card_type="SKILL", dynamic_vars={"Block": 5}),
                    Card("Defend_R", "防御", cost=1, card_type="SKILL", dynamic_vars={"Block": 5}),
                    Card("Stone Armor", "岩石铠甲", cost=1, card_type="POWER", dynamic_vars={"PlatingPower": 4}),
                    Card("Stone Armor", "岩石铠甲", cost=1, card_type="POWER", upgrades=1, dynamic_vars={"PlatingPower": 6}),
                ],
                monsters=[
                    Monster("Exoskeleton", "外骨骼", 7, 25, intent="ATTACK", move_base_damage=8, move_hits=1, powers={"Hard To Kill": 9}),
                    Monster("Exoskeleton", "外骨骼", 27, 27, intent="BUFF", move_base_damage=0, move_hits=1, powers={"Hard To Kill": 9}),
                    Monster("Exoskeleton", "外骨骼", 24, 24, intent="ATTACK", move_base_damage=1, move_hits=3, powers={"Hard To Kill": 9}),
                ],
            ),
        )
        res = analyze_state(state)
        # Double Defend must NOT be #1 when Stone Armor+ + Defend also blocks 12 (0 dmg) AND gives +6 Plating
        self.assertNotEqual(res.options[0].title, "防御 → 防御")
        titles = [o.title for o in res.options]
        self.assertTrue(any("岩石铠甲+" in t and "防御" in t for t in titles))
        sa_def = next(o for o in res.options if "岩石铠甲+" in o.title and "防御" in o.title)
        self.assertIn("本体无伤", sa_def.subtitle)
        sa_both = next(o for o in res.options if "岩石铠甲+" in o.title and o.title.count("岩石铠甲") == 2)
        self.assertIn("预计掉血 1", sa_both.subtitle)

        # HardToKill 9: Twin Strike (2 hits -> 9+9=18 dmg) must outdamage Bludgeon+ (42 -> capped to 9 dmg)
        state_htk = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=2,
            floor=30,
            current_hp=50,
            max_hp=80,
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=1,
                energy=3,
                max_energy=3,
                player_powers={"Strength": 4},
                hand=[
                    Card("Bludgeon", "重锤", cost=3, upgrades=1, dynamic_vars={"Damage": 42}),
                    Card("Twin Strike", "双重打击", cost=1, dynamic_vars={"Damage": 5, "HitCount": 2}),
                ],
                monsters=[
                    Monster("Exoskeleton", "外骨骼", 27, 27, intent="BUFF", move_base_damage=0, powers={"Hard To Kill": 9}),
                ],
            ),
        )
        res_htk = analyze_state(state_htk)
        self.assertEqual(res_htk.options[0].title, "双重打击")
        self.assertIn("敌人剩余总血量 9", res_htk.options[0].subtitle)

    def test_combat_nunchaku_enemy_strength_and_no_fake_skill_block(self) -> None:
        """Enemy Strength adjusts intent (8+2=10), Nunchaku=9 grants +1 energy, unknown skills give 0 block, no wasted potion."""
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=2,
            floor=30,
            current_hp=18,
            max_hp=80,
            screen_type=ScreenType.COMBAT,
            relics=[Relic("Nunchaku", "双截棍", counter=9)],
            potions=[Potion("Vulnerable Potion", "易伤药水", can_use=True, dynamic_vars={"VulnerablePower": 3})],
            combat=CombatState(
                turn=3,
                energy=1,
                max_energy=3,
                player_powers={"Dexterity": 1, "Plating": 4},
                hand=[
                    Card("Defend_R", "防御", cost=1, card_type="SKILL", dynamic_vars={"Block": 5}),
                    Card("Stone Armor", "岩石铠甲", cost=1, card_type="POWER", dynamic_vars={"PlatingPower": 4}),
                    Card("Infernal Blade", "地狱之刃", cost=1, card_type="SKILL", dynamic_vars={}),
                    Card("Mystery Utility", "神秘技能", cost=1, card_type="SKILL", dynamic_vars={}),
                    Card("Strike_R", "打击", cost=1, card_type="ATTACK", dynamic_vars={"Damage": 6}),
                    Card("Shrug It Off", "耸肩无视", cost=1, card_type="SKILL", dynamic_vars={"Block": 8, "Cards": 1}),
                    Card("Ultimate Strike", "究极打击", cost=1, card_type="ATTACK", dynamic_vars={"Damage": 14}),
                ],
                monsters=[
                    Monster("Exoskeleton", "外骨骼", 17, 27, intent="ATTACK", move_base_damage=8, move_hits=1, powers={"Hard To Kill": 9, "Strength": 2}),
                ],
            ),
        )
        res = analyze_state(state)
        self.assertIn("总伤10", res.summary)
        self.assertIn("打10", res.summary)
        self.assertEqual(res.options[0].title, "究极打击 → 耸肩无视")
        self.assertIn("本体无伤", res.options[0].subtitle)
        self.assertIn("敌人剩余总血量 8", res.options[0].subtitle)
        for o in res.options:
            self.assertNotIn("神秘技能", o.title)

    def test_deck_select_knowledge_demon_debuff_choice_and_nunchaku_mod10(self) -> None:
        """Knowledge Demon Disintegration vs Mind Rot prefers Disintegration with Plating/Stone Armor; Nunchaku=30 is 0 mod 10."""
        raw = {
            "in_game": True,
            "source": "ClrMD",
            "game_state": {
                "class": "CHARACTER.IRONCLAD",
                "ascension_level": 6,
                "act": 2,
                "floor": 33,
                "current_hp": 58,
                "max_hp": 85,
                "gold": 533,
                "screen_type": "DECK_SELECT",
                "deck": [
                    {"id": "CARD.STONE_ARMOR", "name": "岩石铠甲", "type": "POWER", "cost": 1, "upgrades": 1},
                ],
                "relics": [{"id": "RELIC.RUNIC_PYRAMID", "counter": 1}, {"id": "RELIC.NUNCHAKU", "counter": 30}],
                "screen_state": {
                    "mode": "CHOOSE_DEBUFF",
                    "prompt": "选择一张牌",
                    "cards": [
                        {"id": "CARD.DISINTEGRATION", "name": "瓦解", "type": "STATUS", "cost": -1},
                        {"id": "CARD.MIND_ROT", "name": "心灵腐化", "type": "STATUS", "cost": -1},
                    ],
                },
            },
        }
        gs = parse_comm_payload(raw)
        self.assertIsNotNone(gs)
        assert gs is not None
        res = analyze_state(gs)
        self.assertEqual(res.screen_type, ScreenType.DECK_SELECT)
        self.assertEqual(res.options[0].title, "瓦解")
        self.assertEqual(res.options[0].tag, "推荐承受")

    def test_shop_skips_eternal_cards_for_removal(self) -> None:
        """Any card with eternal=True (e.g. Folly / AscendersBane / unknown Eternal curse) must never be recommended for removal."""
        raw = {
            "in_game": True,
            "source": "ClrMD",
            "game_state": {
                "class": "CHARACTER.IRONCLAD",
                "ascension_level": 6,
                "act": 3,
                "floor": 36,
                "current_hp": 77,
                "max_hp": 85,
                "gold": 617,
                "screen_type": "SHOP_SCREEN",
                "deck": [
                    {"id": "CARD.FOLLY", "name": "愚行", "type": "CURSE", "cost": -1, "eternal": True},
                    {"id": "CARD.UNKNOWN_ETERNAL", "name": "未知永恒诅咒", "type": "CURSE", "cost": -1, "eternal": True},
                    {"id": "CARD.STRIKE_IRONCLAD", "name": "打击", "type": "ATTACK", "cost": 1, "eternal": False},
                    {"id": "CARD.DEFEND_IRONCLAD", "name": "防御", "type": "SKILL", "cost": 1, "eternal": False},
                ],
                "screen_state": {
                    "cards": [],
                    "relics": [{"id": "RELIC.BRIMSTONE", "name": "硫磺", "price": 193}],
                    "potions": [],
                    "purge_available": True,
                    "purge_cost": 100,
                },
            },
        }
        gs = parse_comm_payload(raw)
        self.assertIsNotNone(gs)
        assert gs is not None
        res = analyze_state(gs)
        for opt in res.options:
            self.assertNotIn("愚行", opt.title)
            self.assertNotIn("未知永恒诅咒", opt.title)
        rem_opt = next(o for o in res.options if "移除卡牌" in o.title)
        self.assertIn("打击", rem_opt.title)

    def test_combat_does_not_drink_blood_or_block_potion_at_near_full_hp(self) -> None:
        """At 81/85 HP taking 26 damage, never waste Blood Potion (only heals 4) or Block Potion as #1."""
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=3,
            floor=40,
            current_hp=81,
            max_hp=85,
            screen_type=ScreenType.COMBAT,
            potions=[
                Potion("Blood Potion", "鲜血药水", can_use=True, dynamic_vars={"HealPercent": 20}),
                Potion("Block Potion", "格挡药水", can_use=True, dynamic_vars={"Block": 12}),
                Potion("Strength Potion", "力量药水", can_use=True, dynamic_vars={"StrengthPower": 2}),
            ],
            combat=CombatState(
                turn=1,
                energy=4,
                max_energy=3,
                player_powers={"Dexterity": 1, "Strength": 2},
                hand=[
                    Card("Folly", "愚行", cost=-1, card_type="CURSE", is_playable=False, ethereal=True, eternal=True),
                    Card("AscendersBane", "进阶之灾", cost=-1, card_type="CURSE", is_playable=False, ethereal=True, eternal=True),
                    Card("Pommel Strike", "剑柄打击", cost=1, card_type="ATTACK", dynamic_vars={"Damage": 9, "Cards": 1}),
                    Card("Dark Embrace", "黑暗之拥", cost=1, card_type="POWER", upgrades=1, dynamic_vars={}),
                    Card("Ultimate Strike", "究极打击", cost=1, card_type="ATTACK", dynamic_vars={"Damage": 14}),
                ],
                monsters=[
                    Monster("Mecha Knight", "机械骑士", 300, 300, intent="ATTACK", move_base_damage=25, move_hits=1, powers={"Strength": 1}),
                ],
            ),
        )
        res = analyze_state(state)
        self.assertNotIn("[药]", res.options[0].title, f"Should not waste potion at 81/85 HP: {res.options[0].title}")
        self.assertIn("黑暗之拥+", res.options[0].title)
        self.assertIn("剑柄打击", res.options[0].title)
        self.assertIn("究极打击", res.options[0].title)

    def test_combat_knights_elite_focuses_spectral_knight_second(self) -> None:
        """Act 3 Knights elite must prioritize focusing #2 Spectral Knight (Hex debuffer) over #3 Magi and #1 Flail."""
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=3,
            floor=43,
            current_hp=68,
            max_hp=85,
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=1,
                energy=2,
                max_energy=3,
                player_block=9,
                player_powers={"Dexterity": 1, "Strength": 2},
                hand=[
                    Card("Taunt", "挑衅", cost=1, card_type="SKILL", has_target=True, dynamic_vars={"Block": 6, "VulnerablePower": 1}),
                    Card("Molten Fist", "熔融之拳", cost=1, card_type="ATTACK", has_target=True, dynamic_vars={"Damage": 10}),
                ],
                monsters=[
                    Monster("Flail Knight", "连枷骑士", 101, 101, intent="ATTACK", move_base_damage=15, move_hits=1, powers={"Weak": 1, "Strength": 1}),
                    Monster("Spectral Knight", "幽灵骑士", 93, 93, intent="DEBUFF", move_base_damage=0, move_hits=1, powers={"Weak": 1, "Strength": 1}),
                    Monster("Magi Knight", "魔导骑士", 82, 82, intent="ATTACK+DEFEND", move_base_damage=6, move_hits=1, powers={"Weak": 1, "Strength": 1}),
                ],
            ),
        )
        res = analyze_state(state)
        self.assertEqual(res.options[0].title, "挑衅→2号 → 熔融之拳→2号")
        opt2 = next(o for o in res.options if o.title == "挑衅→2号 → 熔融之拳→2号")
        opt3 = next(o for o in res.options if o.title == "挑衅→3号 → 熔融之拳→3号")
        opt1 = next(o for o in res.options if o.title == "挑衅→1号 → 熔融之拳→1号")
        self.assertGreater(opt2.winrate_pct, opt3.winrate_pct)
        self.assertGreater(opt3.winrate_pct, opt1.winrate_pct)

    def test_combat_battle_trance_no_draw_and_9_card_pyramid_hand_ends_turn(self) -> None:
        """With 9 cards in hand, Runic Pyramid, 0 energy, and 2x Battle Trance+, must end turn instead of drawing."""
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=3,
            floor=48,
            current_hp=30,
            max_hp=85,
            screen_type=ScreenType.COMBAT,
            relics=[Relic("Runic Pyramid", "符文金字塔", counter=1)],
            potions=[
                Potion("Swift Potion", "迅捷药水", can_use=True, dynamic_vars={"Cards": 3}),
                Potion("Strength Potion", "力量药水", can_use=True, dynamic_vars={"StrengthPower": 2}),
            ],
            combat=CombatState(
                turn=3,
                energy=0,
                max_energy=3,
                player_powers={"Dexterity": 1, "Strength": 7, "Plating": 10},
                hand=[
                    Card("Battle Trance", "战斗专注", cost=0, card_type="SKILL", upgrades=1, dynamic_vars={"Cards": 4}),
                    Card("Howl From Beyond", "彼岸咆哮", cost=3, card_type="ATTACK", aoe=True, dynamic_vars={"Damage": 18}),
                    Card("Bludgeon", "重锤", cost=3, card_type="ATTACK", upgrades=1, dynamic_vars={"Damage": 42}),
                    Card("Infernal Blade", "地狱之刃", cost=1, card_type="SKILL", dynamic_vars={}),
                    Card("Battle Trance", "战斗专注", cost=0, card_type="SKILL", upgrades=1, dynamic_vars={"Cards": 4}),
                    Card("Bash", "痛击", cost=3, card_type="ATTACK", upgrades=1, enchantment="蛇行", enchantment_id="Slither", dynamic_vars={"Damage": 10, "VulnerablePower": 3}),
                    Card("Strike_R", "灰烬打击", cost=1, card_type="ATTACK", dynamic_vars={"Damage": 6}),
                    Card("Wither", "凋萎", cost=-1, card_type="CURSE", is_playable=False),
                    Card("Shrug It Off", "耸肩无视", cost=1, card_type="SKILL", dynamic_vars={"Block": 8, "Cards": 1}),
                ],
                monsters=[
                    Monster("Boss", "沙漏首领", 357, 512, intent="STATUS+BUFF", move_base_damage=0, powers={"Vulnerable": 4}),
                ],
            ),
        )
        res = analyze_state(state)
        self.assertIn("直接结束回合", res.options[0].title)
        # Verify second Battle Trance never claims 过牌+8 (first caps at 2 due to 10-card limit, second draws 0 due to NoDraw)
        for o in res.options:
            self.assertNotIn("过牌+8", o.reason)
            self.assertNotIn("过牌+11", o.reason)

    def test_event_neow_lost_coffer_scroll_boxes_and_neows_bones(self) -> None:
        """Neow Lost Coffer, Scroll Boxes, and Neow's Bones must all receive non-zero meaningful scores."""
        raw = {
            "in_game": True,
            "source": "ClrMD",
            "game_state": {
                "class": "CHARACTER.IRONCLAD",
                "ascension_level": 6,
                "act": 1,
                "floor": 1,
                "current_hp": 64,
                "max_hp": 80,
                "gold": 99,
                "screen_type": "EVENT",
                "deck": [{"id": "CARD.STRIKE_IRONCLAD", "type": "ATTACK", "cost": 1}],
                "relics": [{"id": "RELIC.BURNING_BLOOD"}],
                "potions": [],
                "screen_state": {
                    "event_id": "EVENT.NEOW",
                    "event_name": "涅奥",
                    "options": [
                        {"choice_index": 0, "label": "失物盒", "text": "获得1次卡牌奖励和1瓶随机药水。", "relic_id": "RELIC.LOST_COFFER"},
                        {"choice_index": 1, "label": "卷轴箱", "text": "从2个卡牌包中选择1包加入你的牌组。", "relic_id": "RELIC.SCROLL_BOXES"},
                        {"choice_index": 2, "label": "涅奥骨骰", "text": "获得2件随机涅奥遗物。将1张随机诅咒加入你的牌组。", "relic_id": "RELIC.NEOWS_BONES"},
                    ],
                },
            },
        }
        gs = parse_comm_payload(raw)
        self.assertIsNotNone(gs)
        assert gs is not None
        res = analyze_state(gs)
        self.assertEqual(len(res.options), 3)
        for opt in res.options:
            self.assertGreater(opt.delta_pct, 2.0, f"Neow option should not be 0.0%: {opt}")
        self.assertIn("失物盒", res.options[0].title)

    def test_event_tanx_ancient_passive_relics_on_silent_shiv(self) -> None:
        """Tanx offering Sai (+7 block/turn), Tanx's Whistle, Iron Club (every 4 cards draw 1) must all score accurately."""
        raw = {
            "in_game": True,
            "source": "ClrMD",
            "game_state": {
                "class": "CHARACTER.SILENT",
                "ascension_level": 10,
                "act": 3,
                "floor": 32,
                "current_hp": 56,
                "max_hp": 70,
                "gold": 282,
                "screen_type": "EVENT",
                "deck": [
                    {"id": "CARD.BLADE_DANCE", "name": "刀刃之舞", "type": "SKILL", "cost": 1},
                    {"id": "CARD.FAN_OF_KNIVES", "name": "刀扇", "type": "POWER", "cost": 2, "upgrades": 1},
                    {"id": "CARD.NEUTRALIZE", "name": "中和", "type": "ATTACK", "cost": 0},
                ],
                "relics": [{"id": "RELIC.ORNAMENTAL_FAN"}],
                "screen_state": {
                    "event_id": "EVENT.TANX",
                    "event_name": "坦克斯",
                    "options": [
                        {"choice_index": 0, "label": "钗", "text": "在你的回合开始时，获得7点格挡。", "relic_id": "RELIC.SAI"},
                        {"choice_index": 1, "label": "坦克斯的哨子", "text": "将1张吹哨加入你的牌组", "relic_id": "RELIC.TANXS_WHISTLE"},
                        {"choice_index": 2, "label": "铁棒", "text": "你每打出4张牌，就抽1张牌。", "relic_id": "RELIC.IRON_CLUB"},
                    ],
                },
            },
        }
        gs = parse_comm_payload(raw)
        self.assertIsNotNone(gs)
        assert gs is not None
        res = analyze_state(gs)
        self.assertEqual(len(res.options), 3)
        for opt in res.options:
            self.assertGreater(opt.delta_pct, 5.0, f"Tanx Ancient relic should not be 0.0%: {opt}")
        # On a Silent Shiv deck, Iron Club (draw every 4 cards) should rank #1, followed by Sai (+7 block/turn)
        self.assertIn("铁棒", res.options[0].title)
        self.assertIn("钗", res.options[1].title)

    def test_potion_reward_swap_advisor_when_slots_limited(self) -> None:
        """With 1/2 potion slots (Energy Potion) and 2 drops (Fire Potion + Heart of Iron) in Act 1, advise exact pick/swap."""
        raw = {
            "in_game": True,
            "source": "ClrMD",
            "game_state": {
                "class": "CHARACTER.DEFECT",
                "ascension_level": 10,
                "act": 1,
                "floor": 4,
                "current_hp": 52,
                "max_hp": 75,
                "gold": 92,
                "screen_type": "DECK_SELECT",
                "potions": [{"id": "POTION.ENERGY_POTION", "name": "能量药水", "can_use": True}],
                "screen_state": {
                    "mode": "POTION_REWARD",
                    "prompt": "药水栏位不足，选择拿取或替换药水",
                    "max_potion_slots": 2,
                    "potions": [
                        {"id": "POTION.FIRE_POTION", "name": "火焰药水", "can_use": True},
                        {"id": "POTION.HEART_OF_IRON", "name": "铁心药水", "can_use": True},
                    ],
                    "cards": [],
                },
            },
        }
        gs = parse_comm_payload(raw)
        self.assertIsNotNone(gs)
        assert gs is not None
        res = analyze_state(gs)
        self.assertEqual(res.screen_title_zh, "药水拿取选择")
        self.assertGreaterEqual(len(res.options), 3)
        # Heart of Iron (2.6) + Fire Potion (2.35 in Act 1) beats keeping Energy Potion (2.1)
        self.assertIn("铁心药水", res.options[0].subtitle)
        self.assertIn("火焰药水", res.options[0].subtitle)
        self.assertTrue(any("拿取：铁心药水" in o.title for o in res.options))

    def test_v0114_700_card_ratings_lookup(self) -> None:
        """All 700 STS2 v0.114.0 cards resolve via card_ratings_v0114.json even if not hand-coded in CARD_DB."""
        from sts_assistant.data.zh_cn import get_card_info, get_v0114_card_rating

        self.assertEqual(get_v0114_card_rating("Afterimage"), 5)
        self.assertEqual(get_v0114_card_rating("Adrenaline"), 5)
        info_s = get_card_info("Afterimage", "余像", "POWER", 1)
        info_low = get_card_info("Clash", "交锋", "ATTACK", 0)
        self.assertGreater(info_s.act2, info_low.act2 + 1.5)

    def test_combat_safe_poison_lethal_and_unsafe_guard(self) -> None:
        """Safe Poison lethal (poison >= HP, no Buffer/unsafe power/Burn) immediately wins with 0 dmg taken; unsafe guards disable it."""
        # Case 1: Safe poison lethal -> enemy attacks for 40, has 12 HP & 15 Poison -> dies before attacking!
        state_safe = GameState(
            character="THE_SILENT",
            ascension_level=10,
            act=2,
            floor=25,
            current_hp=30,
            max_hp=70,
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=3,
                energy=1,
                max_energy=3,
                hand=[Card("Defend_G", "防御", cost=1, card_type="SKILL", dynamic_vars={"Block": 5})],
                monsters=[
                    Monster("Champ", "冠军", 12, 100, intent="ATTACK", move_base_damage=40, move_hits=1, powers={"Poison": 15}),
                ],
            ),
        )
        res_safe = analyze_state(state_safe)
        self.assertIn("中毒必死", res_safe.options[0].subtitle)
        self.assertIn("毒杀", res_safe.options[0].reason)
        self.assertIn("直接结束回合", res_safe.options[0].title)

        # Case 2: Enemy has Buffer 1 -> poison tick is absorbed, NOT safe lethal!
        state_buf = GameState(
            character="THE_SILENT",
            ascension_level=10,
            act=2,
            floor=25,
            current_hp=30,
            max_hp=70,
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=3,
                energy=1,
                max_energy=3,
                hand=[Card("Defend_G", "防御", cost=1, card_type="SKILL", dynamic_vars={"Block": 5})],
                monsters=[
                    Monster("Champ", "冠军", 12, 100, intent="ATTACK", move_base_damage=40, move_hits=1, powers={"Poison": 15, "Buffer": 1}),
                ],
            ),
        )
        res_buf = analyze_state(state_buf)
        self.assertNotIn("毒杀", res_buf.options[0].reason)
        self.assertIn("防御", res_buf.options[0].title)

        # Case 3: Player holds Burn in hand -> end-of-turn Burn damage still applies, NOT zero-damage safe poison lethal!
        state_burn = GameState(
            character="THE_SILENT",
            ascension_level=10,
            act=2,
            floor=25,
            current_hp=30,
            max_hp=70,
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=3,
                energy=1,
                max_energy=3,
                hand=[
                    Card("Defend_G", "防御", cost=1, card_type="SKILL", dynamic_vars={"Block": 5}),
                    Card("Burn", "灼伤", cost=-2, card_type="STATUS", is_playable=False),
                ],
                monsters=[
                    Monster("Champ", "冠军", 12, 100, intent="ATTACK", move_base_damage=40, move_hits=1, powers={"Poison": 15}),
                ],
            ),
        )
        res_burn = analyze_state(state_burn)
        self.assertNotIn("毒杀", res_burn.options[0].reason)

    def test_combat_enemy_artifact_buffer_and_thorns(self) -> None:
        """Artifact blocks the first debuff (so Thunderclap before Bash+ sticks Vulnerable); Buffer negates first hit."""
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=2,
            floor=22,
            current_hp=60,
            max_hp=80,
            screen_type=ScreenType.COMBAT,
            combat=CombatState(
                turn=1,
                energy=3,
                max_energy=3,
                hand=[
                    Card("Bash", "痛击", cost=2, upgrades=1, card_type="ATTACK", dynamic_vars={"Damage": 10, "VulnerablePower": 3}),
                    Card("Thunderclap", "雷鸣拍击", cost=1, card_type="ATTACK", aoe=True, dynamic_vars={"Damage": 4, "VulnerablePower": 1}),
                ],
                monsters=[
                    Monster("Spheric Guardian", "球形守护者", 40, 40, intent="ATTACK", move_base_damage=10, powers={"Artifact": 1, "Buffer": 1}),
                ],
            ),
        )
        res = analyze_state(state)
        # Thunderclap FIRST strips Artifact + Buffer, then Bash+ deals full 10 dmg AND applies 3 Vulnerable!
        self.assertEqual(res.options[0].title, "闪电霹雳 → 痛击+")
        self.assertIn("敌人剩余总血量 30", res.options[0].subtitle)

    def test_deck_select_22_enchantments_instinct_souls_power_steady_pyramid(self) -> None:
        """22-enchantment advisor handles Instinct, Souls Power, Steady+Runic Pyramid conflict, and Tezcatara's Ember vs Strike."""
        # 1. Instinct (2x damage) -> picks Bludgeon+ (42->84) over Strike (6->12)
        st_instinct = GameState(
            character="IRONCLAD",
            act=2,
            floor=20,
            current_hp=65,
            max_hp=80,
            screen_type=ScreenType.DECK_SELECT,
            deck_select=DeckSelectState(
                mode="ENCHANT",
                enchantment_id="Instinct",
                enchantment_name="本能",
                cards=[
                    Card("Strike_R", "打击", cost=1, card_type="ATTACK", dynamic_vars={"Damage": 6}),
                    Card("Bludgeon", "重锤", cost=3, upgrades=1, card_type="ATTACK", dynamic_vars={"Damage": 42}),
                ],
            ),
        )
        res_in = analyze_state(st_instinct)
        self.assertEqual(res_in.options[0].title, "重锤+")

        # 2. Souls Power (removes Exhaust) -> picks Offering (exhausts=True) over Pommel Strike (non-exhaust)
        st_sp = GameState(
            character="IRONCLAD",
            act=2,
            floor=20,
            current_hp=65,
            max_hp=80,
            screen_type=ScreenType.DECK_SELECT,
            deck_select=DeckSelectState(
                mode="ENCHANT",
                enchantment_id="SoulsPower",
                enchantment_name="灵魂之力",
                cards=[
                    Card("Pommel Strike", "剑柄打击", cost=1, card_type="ATTACK", exhausts=False, dynamic_vars={"Damage": 9, "Cards": 1}),
                    Card("Offering", "祭品", cost=0, card_type="SKILL", exhausts=True, dynamic_vars={"Cards": 3}),
                ],
            ),
        )
        res_sp = analyze_state(st_sp)
        self.assertEqual(res_sp.options[0].title, "祭品")

        # 3. Steady (adds Retain) when Runic Pyramid is owned -> warns it's wasted!
        st_steady = GameState(
            character="IRONCLAD",
            act=2,
            floor=20,
            current_hp=65,
            max_hp=80,
            relics=[Relic("Runic Pyramid", "符文金字塔")],
            screen_type=ScreenType.DECK_SELECT,
            deck_select=DeckSelectState(
                mode="ENCHANT",
                enchantment_id="Steady",
                enchantment_name="沉稳",
                cards=[
                    Card("Shrug It Off", "耸肩无视", cost=1, card_type="SKILL", dynamic_vars={"Block": 8}),
                ],
            ),
        )
        res_st = analyze_state(st_steady)
        self.assertIn("金字塔", res_st.options[0].reason)

        # 4. Tezcatara's Ember (0-cost +3 dmg + Eternal) -> picks high-cost Bludgeon over starter Strike
        st_tez = GameState(
            character="IRONCLAD",
            act=2,
            floor=20,
            current_hp=65,
            max_hp=80,
            screen_type=ScreenType.DECK_SELECT,
            deck_select=DeckSelectState(
                mode="ENCHANT",
                enchantment_id="TezcatarasEmber",
                enchantment_name="特斯卡塔拉余烬",
                cards=[
                    Card("Strike_R", "打击", cost=1, card_type="ATTACK", dynamic_vars={"Damage": 6}),
                    Card("Bludgeon", "重锤", cost=3, card_type="ATTACK", dynamic_vars={"Damage": 32}),
                ],
            ),
        )
        res_tez = analyze_state(st_tez)
        self.assertEqual(res_tez.options[0].title, "重锤")
        strike_opt = next(o for o in res_tez.options if "打击" in o.title)
        self.assertIn("永恒", strike_opt.reason)

    def test_shop_membership_card_discount_first_and_sozu_ectoplasm_guards(self) -> None:
        """Membership Card must rank #1 before other purchases; Sozu blocks shop/event potions; Ectoplasm blocks event gold."""
        # 1. Shop with Membership Card + strong relic + potion + Sozu held
        st_shop = GameState(
            character="IRONCLAD",
            act=2,
            floor=22,
            current_hp=70,
            max_hp=80,
            gold=320,
            relics=[Relic("Sozu", "添水")],
            deck=[Card("Strike_R", "打击", cost=1)],
            screen_type=ScreenType.SHOP_SCREEN,
            shop=ShopState(
                purge_available=True,
                purge_cost=75,
                relics=[
                    Relic("Kunai", "苦无", price=250),
                    Relic("Membership Card", "会员卡", price=150),
                ],
                cards=[Card("Offering", "祭品", cost=0, card_type="SKILL", price=150)],
                potions=[Potion("Fairy in a Bottle", "瓶中精灵", price=80)],
            ),
        )
        res_shop = analyze_state(st_shop)
        self.assertIn("会员卡", res_shop.options[0].title)
        self.assertIn("5折", res_shop.options[0].reason)
        # Sozu must suppress all potion purchase recommendations
        for opt in res_shop.options:
            self.assertNotIn("购买药水", opt.title)

        # 2. Event with Sozu + Ectoplasm: gold gain and potion gain options must yield 0 delta with explicit guard reasons
        st_ev = GameState(
            character="IRONCLAD",
            act=2,
            floor=23,
            current_hp=60,
            max_hp=80,
            gold=100,
            relics=[Relic("Sozu", "添水"), Relic("Ectoplasm", "灵质")],
            screen_type=ScreenType.EVENT,
            event=EventState(
                event_id="TEST_EVENT",
                event_name="测试事件",
                options=[
                    EventOption(choice_index=0, label="拿金币", text="获得 150 金币。"),
                    EventOption(choice_index=1, label="拿药水", text="获得 2 瓶随机药水。"),
                    EventOption(choice_index=2, label="免费升级", text="升级 1 张牌。"),
                ],
            ),
        )
        res_ev = analyze_state(st_ev)
        self.assertIn("免费升级", res_ev.options[0].title)
        gold_opt = next(o for o in res_ev.options if "拿金币" in o.title)
        pot_opt = next(o for o in res_ev.options if "拿药水" in o.title)
        self.assertIn("灵质", gold_opt.reason)
        self.assertIn("添水", pot_opt.reason)
        self.assertAlmostEqual(gold_opt.delta_pct, 0.0, places=1)
        self.assertAlmostEqual(pot_opt.delta_pct, 0.0, places=1)

    def test_event_lose_all_gold_transform_2_not_misread_as_transform_all(self) -> None:
        """'{IsMultiplayer:所有人|}失去所有金币。变化2张牌。' must deduct all gold & transform 2 cards (not all 9 starters)."""
        raw = {
            "in_game": True,
            "source": "ClrMD",
            "game_state": {
                "class": "CHARACTER.IRONCLAD",
                "ascension_level": 6,
                "act": 1,
                "floor": 5,
                "current_hp": 70,
                "max_hp": 80,
                "gold": 127,
                "screen_type": "EVENT",
                "deck": [{"id": "CARD.STRIKE_IRONCLAD", "type": "ATTACK", "cost": 1}] * 5
                + [{"id": "CARD.DEFEND_IRONCLAD", "type": "SKILL", "cost": 1}] * 4,
                "screen_state": {
                    "event_id": "EVENT.MORPHIC_GROVE",
                    "event_name": "变形灵林谷",
                    "options": [
                        {"choice_index": 0, "label": "大群变形灵", "text": "{IsMultiplayer:所有人|}失去所有金币。变化2张牌。"},
                        {"choice_index": 1, "label": "落单变形灵", "text": "获得5点最大生命。"},
                    ],
                },
            },
        }
        gs = parse_comm_payload(raw)
        self.assertIsNotNone(gs)
        assert gs is not None
        res = analyze_state(gs)
        opt_group = next(o for o in res.options if "大群变形灵" in o.title)
        self.assertNotIn("IsMultiplayer", opt_group.subtitle)
        self.assertNotIn("全部9张", opt_group.reason)
        self.assertIn("变化2张", opt_group.reason)
        self.assertIn("127金币", opt_group.reason)
        # Net score ~ +1.70 (2 transforms) - 0.88 (127G) = +0.82 -> ~+4%, definitely NOT +21%!
        self.assertLess(opt_group.delta_pct, 8.0)

    def test_combat_does_not_waste_ambergris_or_temp_buff_potion_at_0_energy(self) -> None:
        """At 58/80 HP, 0/3 energy, taking 8 dmg, never burn Ambergris (龙涎香 50% heal) or Flex/Shackling Potion."""
        state = GameState(
            character="IRONCLAD",
            ascension_level=6,
            act=1,
            floor=7,
            current_hp=58,
            max_hp=80,
            screen_type=ScreenType.COMBAT,
            potions=[
                Potion("Ambergris", "龙涎香", can_use=True, dynamic_vars={"HealPercent": 50}),
                Potion("Flex Potion", "活动肌肉药水", can_use=True, dynamic_vars={"StrengthPower": 5}),
                Potion("Shackling Potion", "镣铐药水", can_use=True, dynamic_vars={"StrengthPower": 7}),
            ],
            combat=CombatState(
                turn=4,
                energy=0,
                max_energy=3,
                player_powers={"Vulnerable": 3},
                hand=[
                    Card("Strike_R", "打击", cost=1, card_type="ATTACK", dynamic_vars={"Damage": 6}),
                    Card("Guilty", "愧疚", cost=-1, card_type="CURSE", is_playable=False),
                ],
                monsters=[
                    Monster("Wriggler", "蠕虫", 18, 18, intent="BUFF+STATUS", move_base_damage=0),
                    Monster("Wriggler", "蠕虫", 20, 20, intent="ATTACK", move_base_damage=6, move_hits=1),
                    Monster("Wriggler", "蠕虫", 19, 19, intent="BUFF+STATUS", move_base_damage=0),
                ],
            ),
        )
        res = analyze_state(state)
        self.assertIn("直接结束回合", res.options[0].title, f"Should not waste potion at 58/80 HP: {res.options[0].title}")

    def test_event_orobas_prismatic_gem_touch_of_orobas_and_driftwood(self) -> None:
        """Orobas event: Prismatic Gem (+1 energy/turn) > Touch Of Orobas (starter upgrade, NOT random relic) > Driftwood."""
        raw = {
            "in_game": True,
            "source": "ClrMD",
            "game_state": {
                "class": "CHARACTER.IRONCLAD",
                "ascension_level": 6,
                "act": 2,
                "floor": 18,
                "current_hp": 66,
                "max_hp": 80,
                "gold": 228,
                "screen_type": "EVENT",
                "deck": [{"id": "CARD.STRIKE_IRONCLAD", "type": "ATTACK", "cost": 1}] * 19,
                "relics": [{"id": "RELIC.BURNING_BLOOD"}],
                "screen_state": {
                    "event_id": "EVENT.OROBAS",
                    "event_name": "欧洛巴斯",
                    "options": [
                        {
                            "choice_index": 0,
                            "label": "棱彩宝石",
                            "text": "在每个回合开始时获得1。卡牌奖励现在会包含其他颜色的牌。",
                            "relic_id": "RELIC.PRISMATIC_GEM",
                        },
                        {
                            "choice_index": 1,
                            "label": "浮木",
                            "text": "你可以在每一个卡牌奖励中重掷一次。",
                            "relic_id": "RELIC.DRIFTWOOD",
                        },
                        {
                            "choice_index": 2,
                            "label": "欧洛巴斯之触",
                            "text": "将燃烧之血替换为黑暗之血|你的初始遗物替换为先古版。",
                            "relic_id": "RELIC.TOUCH_OF_OROBAS",
                        },
                    ],
                },
            },
        }
        gs = parse_comm_payload(raw)
        self.assertIsNotNone(gs)
        assert gs is not None
        res = analyze_state(gs)
        self.assertIn("棱彩宝石", res.options[0].title)
        self.assertIn("能量", res.options[0].reason)
        touch_opt = next(o for o in res.options if "欧洛巴斯之触" in o.title)
        self.assertNotIn("随机遗物", touch_opt.reason)
        self.assertNotIn("初始遗物", touch_opt.subtitle)
        drift_opt = next(o for o in res.options if "浮木" in o.title)
        self.assertIn("重掷", drift_opt.reason)

    def test_room_full_of_cheese_event_and_simple_card_select_add_card(self) -> None:
        """Room Full of Cheese event scores both 2-of-8 draft and HP-for-relic; NSimpleCardSelectScreen ranks 8 candidates."""
        raw_ev = {
            "in_game": True,
            "source": "ClrMD",
            "game_state": {
                "class": "CHARACTER.DEFECT",
                "ascension_level": 10,
                "act": 1,
                "floor": 5,
                "current_hp": 42,
                "max_hp": 75,
                "gold": 211,
                "screen_type": "EVENT",
                "deck": [{"id": "CARD.STRIKE_DEFECT", "type": "ATTACK", "cost": 1}] * 4
                + [{"id": "CARD.DEFEND_DEFECT", "type": "SKILL", "cost": 1}] * 4,
                "screen_state": {
                    "event_id": "EVENT.ROOM_FULL_OF_CHEESE",
                    "event_name": "满屋芝士",
                    "options": [
                        {"choice_index": 0, "label": "大快朵颐", "text": "从8张随机普通牌中选择2张加入你的牌组。"},
                        {"choice_index": 1, "label": "仔细翻找", "text": "失去14点生命。获得天选芝士。", "relic_id": "RELIC.CHOSEN_CHEESE"},
                    ],
                },
            },
        }
        gs_ev = parse_comm_payload(raw_ev)
        assert gs_ev is not None
        res_ev = analyze_state(gs_ev)
        opt1 = next(o for o in res_ev.options if "大快朵颐" in o.title)
        opt2 = next(o for o in res_ev.options if "仔细翻找" in o.title)
        self.assertGreater(opt1.delta_pct, 5.0)
        self.assertIn("从8张牌中自选2张", opt1.reason)
        self.assertIn("天选芝士", opt2.reason)
        self.assertGreater(opt2.delta_pct, 0.0)

        raw_sel = {
            "in_game": True,
            "source": "ClrMD",
            "game_state": {
                "class": "CHARACTER.DEFECT",
                "ascension_level": 10,
                "act": 1,
                "floor": 5,
                "current_hp": 42,
                "max_hp": 75,
                "gold": 211,
                "screen_type": "DECK_SELECT",
                "deck": [{"id": "CARD.STRIKE_DEFECT", "type": "ATTACK", "cost": 1}] * 4,
                "screen_state": {
                    "mode": "ADD_CARD",
                    "prompt": "选择2张普通牌加入你的牌组。",
                    "cards": [
                        {"id": "CARD.COLD_SNAP", "name": "寒流", "type": "ATTACK", "cost": 1},
                        {"id": "CARD.CHARGE_BATTERY", "name": "充电", "type": "SKILL", "cost": 1},
                        {"id": "CARD.SWEEPING_BEAM", "name": "扫荡射线", "type": "ATTACK", "cost": 1, "aoe": True},
                        {"id": "CARD.COOLHEADED", "name": "冷静头脑", "type": "SKILL", "cost": 1},
                        {"id": "CARD.LEAP", "name": "飞跃", "type": "SKILL", "cost": 1},
                        {"id": "CARD.BARRAGE", "name": "弹幕齐射", "type": "ATTACK", "cost": 1},
                    ],
                },
            },
        }
        gs_sel = parse_comm_payload(raw_sel)
        assert gs_sel is not None
        res_sel = analyze_state(gs_sel)
        self.assertEqual(res_sel.screen_type, ScreenType.DECK_SELECT)
        self.assertEqual(res_sel.screen_title_zh, "自选卡牌加入牌组")
        self.assertEqual(len(res_sel.options), 4)
        self.assertIn("候选 6 张牌", res_sel.summary)

    def test_analyze_state_with_ai_uses_neural_and_falls_back(self) -> None:
        """analyze_state_with_ai prefers neural client result and falls back cleanly on None or error."""
        from sts_assistant.engine import analyze_state_with_ai
        from sts_assistant.models import AnalysisResult, RecommendationOption

        state = GameState(
            character="IRONCLAD",
            ascension_level=10,
            act=1,
            floor=3,
            current_hp=65,
            max_hp=80,
            screen_type=ScreenType.REST,
            rest_options=["REST", "SMITH"],
            deck=[Card("Bash", "痛击", cost=2, card_type="ATTACK")],
        )

        class _HitClient:
            def infer_state(self, s: GameState) -> AnalysisResult:
                return AnalysisResult(
                    screen_type=s.screen_type,
                    screen_title_zh="营火决策",
                    baseline_winrate_pct=64.2,
                    summary="第1幕 3层",
                    options=[
                        RecommendationOption(
                            rank=1,
                            title="篝火：升级卡牌",
                            subtitle="SpireNet",
                            winrate_pct=64.2,
                            delta_pct=91.5,
                            reason="SpireNet 首推",
                            tag="AI首选",
                            metric_top="91.5%",
                            metric_bottom="最佳",
                        )
                    ],
                    engine_tag="SpireNet AI · 35ms",
                )

        class _NoneClient:
            def infer_state(self, s: GameState) -> None:
                return None

        class _BrokenClient:
            def infer_state(self, s: GameState) -> None:
                raise RuntimeError("sidecar disconnected")

        hit = analyze_state_with_ai(state, _HitClient())
        self.assertTrue(hit.engine_tag.startswith("SpireNet AI"))
        self.assertEqual(hit.baseline_winrate_pct, 64.2)

        fb1 = analyze_state_with_ai(state, _NoneClient())
        self.assertEqual(fb1.engine_tag, "")
        self.assertEqual(fb1.screen_type, ScreenType.REST)

        fb2 = analyze_state_with_ai(state, _BrokenClient())
        self.assertEqual(fb2.engine_tag, "")
        self.assertEqual(fb2.screen_type, ScreenType.REST)

    def test_spirenet_frame_builder_binary_protocol(self) -> None:
        """SpireNetFrameBuilder emits valid 32-table Calc6 frames across all supported screens."""
        import struct
        from sts_assistant.spirenet_bridge.frame_builder import (
            FRAME_MAGIC,
            HEADER_LEN,
            SCHEMA_VERSION,
            SpireNetFrameBuilder,
            SpireNetVocab,
            find_spirenet_runtime_dir,
        )

        rt = find_spirenet_runtime_dir()
        if rt is None:
            self.skipTest("SpireNetRuntime vocab not installed on this machine")
        vocab = SpireNetVocab(rt / "spire-advisor" / "vocab")
        builder = SpireNetFrameBuilder(vocab)

        raw_combat = {
            "in_game": True,
            "game_state": {
                "class": "IRONCLAD",
                "ascension_level": 10,
                "act": 1,
                "floor": 4,
                "current_hp": 62,
                "max_hp": 80,
                "gold": 110,
                "screen_type": "COMBAT",
                "deck": [{"id": "BASH", "cost": 2, "upgrades": 1}, {"id": "STRIKE_IRONCLAD", "cost": 1}],
                "combat_state": {
                    "turn": 1,
                    "player": {"current_hp": 62, "max_hp": 80, "block": 0, "energy": 3, "max_energy": 3},
                    "hand": [
                        {"id": "BASH", "name": "痛击", "cost": 2, "upgrades": 1, "is_playable": True, "has_target": True, "type": "ATTACK", "target_type": "AnyEnemy"},
                        {"id": "DEFEND_IRONCLAD", "name": "防御", "cost": 1, "is_playable": True, "type": "SKILL", "target_type": "Self"},
                    ],
                    "monsters": [{"id": "JAW_WORM", "name": "大颚虫", "current_hp": 42, "max_hp": 42, "intent": "ATTACK", "move_adjusted_damage": 11, "move_hits": 1}],
                },
            },
        }
        gs = parse_comm_payload(raw_combat)
        assert gs is not None
        built = builder.build(gs)
        self.assertIsNotNone(built)
        assert built is not None
        frame_bytes, metas, _kind = built
        hdr = struct.unpack_from(f"<{HEADER_LEN}i", frame_bytes, 0)
        self.assertEqual(hdr[0], FRAME_MAGIC)
        self.assertEqual(hdr[1], SCHEMA_VERSION)
        self.assertEqual(hdr[7], len(frame_bytes))
        self.assertEqual(hdr[8], 32)
        self.assertEqual(hdr[12], len(metas))
        self.assertGreaterEqual(len(metas), 3)  # Bash+, Defend, End Turn

    def test_shrink_power_bully_exact_three_card_lethal_and_foe_kill_flag(self) -> None:
        """Reproduce Shrinker Beetle screenshot: Shrink (-30%) + Vulnerable (1.5x) -> Strike(6)+Strike(6)+Bully(6)=18 exact 3-card lethal."""
        from sts_assistant.engine.combat import find_guaranteed_board_lethal
        from sts_assistant.data.zh_cn import get_monster_zh
        from sts_assistant.spirenet_bridge.frame_builder import (
            SpireNetFrameBuilder,
            SpireNetVocab,
            find_spirenet_runtime_dir,
        )

        self.assertEqual(get_monster_zh("MONSTER.SHRINKER_BEETLE"), "缩身甲虫")

        raw = {
            "in_game": True,
            "source": "ClrMD",
            "game_state": {
                "class": "CHARACTER.IRONCLAD",
                "ascension_level": 6,
                "act": 1,
                "floor": 7,
                "current_hp": 56,
                "max_hp": 80,
                "gold": 44,
                "screen_type": "COMBAT",
                "relics": [{"id": "RELIC.BURNING_BLOOD", "name": "燃烧之血", "counter": 1}],
                "deck": [{"id": "CARD.STRIKE_IRONCLAD", "cost": 1}] * 5,
                "combat_state": {
                    "turn": 2,
                    "player": {
                        "energy": 3, "max_energy": 3, "block": 0,
                        "powers": {"POWER.SHRINK_POWER": -1},
                    },
                    "hand": [
                        {"id": "CARD.SHRUG_IT_OFF", "name": "耸肩无视", "type": "SKILL", "cost": 1, "target_type": 1, "vars": {"Block": 8, "Cards": 1}},
                        {"id": "CARD.STRIKE_IRONCLAD", "name": "打击", "type": "ATTACK", "cost": 1, "target_type": 2, "has_target": True, "vars": {"Damage": 6}},
                        {"id": "CARD.STRIKE_IRONCLAD", "name": "打击", "type": "ATTACK", "cost": 1, "target_type": 2, "has_target": True, "vars": {"Damage": 6}},
                        {"id": "CARD.DEFEND_IRONCLAD", "name": "防御", "type": "SKILL", "cost": 1, "target_type": 1, "vars": {"Block": 5}},
                        {"id": "CARD.BULLY", "name": "欺凌", "type": "ATTACK", "cost": 0, "target_type": 2, "has_target": True, "vars": {"CalculationBase": 4, "ExtraDamage": 2, "CalculatedDamage": 4}},
                    ],
                    "monsters": [
                        {
                            "id": "MONSTER.SHRINKER_BEETLE", "name": "", "current_hp": 18, "max_hp": 39, "block": 0,
                            "intent": "ATTACK", "intents": [{"type": "SingleAttack", "damage": 7, "hits": 1}],
                            "move_base_damage": 7, "move_hits": 1, "powers": {"POWER.VULNERABLE_POWER": 1},
                        }
                    ],
                },
            },
        }
        gs = parse_comm_payload(raw)
        assert gs is not None
        lethal = find_guaranteed_board_lethal(gs)
        self.assertIsNotNone(lethal)
        assert lethal is not None
        seq, n_cards, total_ehp = lethal
        self.assertEqual(n_cards, 3)
        self.assertEqual(total_ehp, 18)
        self.assertIn("欺凌", seq)
        self.assertEqual(seq.count("打击"), 2)

        rt = find_spirenet_runtime_dir()
        if rt is not None:
            builder = SpireNetFrameBuilder(SpireNetVocab(rt / "spire-advisor" / "vocab"))
            built = builder.build(gs)
            self.assertIsNotNone(built)
            assert built is not None
            _fb, metas, _k = built
            # Verify localized monster name in action subtitles
            self.assertTrue(any("缩身甲虫" in m.subtitle for m in metas))
            self.assertFalse(any("MONSTER.SHRINKER_BEETLE" in m.subtitle for m in metas))


if __name__ == "__main__":
    unittest.main()
