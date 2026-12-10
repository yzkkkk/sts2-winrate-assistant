"""Tests for zero-mod Windows OCR screen classification and state extraction."""
from __future__ import annotations

import unittest

from sts_assistant.engine import analyze_state
from sts_assistant.models import ScreenType
from sts_assistant.vision.ocr_client import OcrLine
from sts_assistant.vision.screen_parser import RunMemory, extract_game_state_from_ocr, normalize_ocr_text


class TestZeroModScreenParser(unittest.TestCase):
    def test_normalize_cjk_spaces(self) -> None:
        self.assertEqual(normalize_ocr_text("选 择 一 张 牌"), "选择一张牌")
        self.assertEqual(normalize_ocr_text("66 / 66"), "66/66")

    def test_extract_card_reward_from_ocr(self) -> None:
        mem = RunMemory()
        lines = [
            OcrLine("48 / 66", 0.08, 0.03, 0.06, 0.03),
            OcrLine("150", 0.20, 0.03, 0.04, 0.03),
            OcrLine("第 7 层", 0.45, 0.03, 0.06, 0.03),
            OcrLine("选 择 一 张 牌", 0.42, 0.14, 0.16, 0.04),
            OcrLine("宇 宙 大 爆 炸", 0.20, 0.35, 0.12, 0.04),
            OcrLine("王 权 圣 剑", 0.45, 0.35, 0.12, 0.04),
            OcrLine("交 锋", 0.72, 0.35, 0.08, 0.04),
            OcrLine("跳 过", 0.46, 0.80, 0.08, 0.04),
        ]
        gs = extract_game_state_from_ocr(lines, None, mem)
        self.assertEqual(gs.screen_type, ScreenType.CARD_REWARD)
        self.assertEqual(gs.current_hp, 48)
        self.assertEqual(gs.max_hp, 66)
        self.assertEqual(gs.floor, 7)
        self.assertEqual(len(gs.card_choices), 3)
        res = analyze_state(gs)
        self.assertIn("宇宙大爆炸", res.options[0].title)
        self.assertGreater(res.options[0].delta_pct, 0.0)

    def test_extract_combat_from_ocr(self) -> None:
        mem = RunMemory()
        lines = [
            OcrLine("52 / 66", 0.08, 0.03, 0.06, 0.03),
            OcrLine("3 / 3", 0.08, 0.78, 0.04, 0.04),
            OcrLine("奥 斯 提 6", 0.14, 0.50, 0.07, 0.03),
            OcrLine("结 束 回 合", 0.84, 0.76, 0.09, 0.04),
            OcrLine("暴 鸟 龙", 0.65, 0.36, 0.08, 0.03),
            OcrLine("16", 0.67, 0.30, 0.03, 0.03),
            OcrLine("25 / 72", 0.65, 0.52, 0.07, 0.03),
            OcrLine("灾 厄 10", 0.65, 0.56, 0.06, 0.03),
            OcrLine("收 割 灾 厄", 0.25, 0.82, 0.09, 0.04),
            OcrLine("枯 萎 打 击", 0.42, 0.82, 0.09, 0.04),
            OcrLine("吸 引 仇 恨", 0.60, 0.82, 0.09, 0.04),
        ]
        gs = extract_game_state_from_ocr(lines, None, mem)
        self.assertEqual(gs.screen_type, ScreenType.COMBAT)
        assert gs.combat is not None
        self.assertEqual(gs.combat.energy, 3)
        self.assertEqual(gs.combat.osty_hp, 6)
        self.assertEqual(len(gs.combat.hand), 3)
        self.assertEqual(gs.combat.monsters[0].current_hp, 25)
        self.assertEqual(gs.combat.monsters[0].move_base_damage, 16)
        res = analyze_state(gs)
        self.assertEqual(res.screen_title_zh, "出牌选择")
        self.assertGreaterEqual(len(res.options), 1)

    def test_extract_shop_from_ocr(self) -> None:
        mem = RunMemory()
        lines = [
            OcrLine("60 / 74", 0.08, 0.03, 0.06, 0.03),
            OcrLine("260", 0.20, 0.03, 0.04, 0.03),
            OcrLine("群 星 之 冠", 0.22, 0.30, 0.08, 0.03),
            OcrLine("125", 0.23, 0.42, 0.04, 0.03),
            OcrLine("王 权 宝 石", 0.52, 0.55, 0.08, 0.03),
            OcrLine("220", 0.53, 0.64, 0.04, 0.03),
            OcrLine("卡 牌 移 除", 0.72, 0.55, 0.08, 0.03),
            OcrLine("75", 0.74, 0.64, 0.03, 0.03),
            OcrLine("离 开", 0.12, 0.78, 0.06, 0.04),
        ]
        gs = extract_game_state_from_ocr(lines, None, mem)
        self.assertEqual(gs.screen_type, ScreenType.SHOP_SCREEN)
        assert gs.shop is not None
        self.assertEqual(len(gs.shop.cards), 1)
        self.assertEqual(len(gs.shop.relics), 1)
        res = analyze_state(gs)
        self.assertEqual(res.screen_title_zh, "商店买道具选择")

    def test_extract_event_from_ocr(self) -> None:
        mem = RunMemory()
        lines = [
            OcrLine("木 札 附 魔 祭 坛", 0.25, 0.16, 0.18, 0.04),
            OcrLine("失 去 10 生 命 ， 获 得 遗 物", 0.45, 0.55, 0.25, 0.04),
            OcrLine("离 开", 0.45, 0.68, 0.10, 0.04),
        ]
        gs = extract_game_state_from_ocr(lines, None, mem)
        self.assertEqual(gs.screen_type, ScreenType.EVENT)
        assert gs.event is not None
        self.assertEqual(len(gs.event.options), 2)
        res = analyze_state(gs)
        self.assertEqual(res.screen_title_zh, "事件选择")
        self.assertGreater(res.options[0].delta_pct, 0.0)

    def test_extract_map_from_ocr(self) -> None:
        mem = RunMemory()
        lines = [
            OcrLine("地 图", 0.48, 0.08, 0.06, 0.03),
            OcrLine("精 英", 0.80, 0.30, 0.06, 0.03),
            OcrLine("商 店", 0.80, 0.38, 0.06, 0.03),
            OcrLine("休 息 处", 0.80, 0.46, 0.06, 0.03),
            OcrLine("宝 箱", 0.80, 0.54, 0.06, 0.03),
        ]
        gs = extract_game_state_from_ocr(lines, None, mem)
        self.assertEqual(gs.screen_type, ScreenType.MAP)
        res = analyze_state(gs)
        self.assertEqual(res.screen_title_zh, "路线选择")
        self.assertGreaterEqual(len(res.options), 2)


if __name__ == "__main__":
    unittest.main()
