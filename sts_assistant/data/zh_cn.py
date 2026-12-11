"""Simplified Chinese localization and tactical database for Slay the Spire 2."""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path


def _resolve_ratings_path() -> Path:
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        candidate = meipass / "sts_assistant" / "data" / "card_ratings_v0114.json"
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent / "card_ratings_v0114.json"


_RATINGS_PATH = _resolve_ratings_path()
_V0114_RATINGS: dict[str, int] = {}
_V0114_CURSES: frozenset[str] = frozenset()
if _RATINGS_PATH.exists():
    try:
        _raw_r = json.loads(_RATINGS_PATH.read_text(encoding="utf-8"))
        _V0114_RATINGS = {str(k).upper(): int(v) for k, v in (_raw_r.get("ratings") or {}).items()}
        _V0114_CURSES = frozenset(str(c).upper() for c in (_raw_r.get("curses") or []))
    except Exception:
        pass


def _to_upper_snake(name: str) -> str:
    s = name.strip().rstrip("+").removeprefix("CARD.")
    s = re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").upper()
    return s


def get_v0114_card_rating(card_id: str) -> int | None:
    """Return SpireNet v0.114.0 quality rating (0..5) for any STS2 card ID, or None if unknown."""
    key = _to_upper_snake(card_id)
    if key in _V0114_RATINGS:
        return _V0114_RATINGS[key]
    return None


# --- STS2 v0.114.0 Tactical Safety Sets (adapted from SpireAdvisor UXGuard v6) ---
UNSAFE_ENEMY_POWERS: frozenset[str] = frozenset({
    "Adaptable", "Reattach", "Illusion", "Infested", "Stock", "Die For You",
    "Steam Eruption", "Explosive", "Magic Bomb", "Buffer", "Intangible",
    "Slippery", "Hardened Shell", "Hard To Kill", "HardToKill", "Sandpit",
    "Heist", "Swipe", "Revive", "Unawakened",
})

UNSAFE_PLAYER_POWERS: frozenset[str] = frozenset({
    "Poison", "Constrict", "Doom", "Demise", "Disintegration", "Tainted",
    "Sandpit", "Insatiable Dominion", "Magic Bomb", "Combust", "Brutality",
    "Plague", "Blasphemy", "Strangle", "Quietus", "Underworld", "Gravity",
})

END_TURN_DAMAGE_CARDS: frozenset[str] = frozenset({
    "Bad Luck", "Beckon", "Burn", "Debt", "Decay", "Infection", "Regret", "Toxic", "Wither",
})

META_OR_HEAL_CARDS: frozenset[str] = frozenset({
    "Alchemize", "Feed", "Genetic Algorithm", "Hand Of Greed", "Not Yet",
    "Spoils Map", "Spur", "The Hunt", "Wish", "Bandage Up", "Bite", "Reaper",
    "Self Repair", "Lesson Learned", "Ritual Dagger", "The Scythe",
    "Brightest Flame", "Protector", "Sacrifice",
})

CHARACTER_ZH: dict[str, str] = {
    "IRONCLAD": "铁甲战士",
    "THE_SILENT": "静默猎手",
    "SILENT": "静默猎手",
    "DEFECT": "故障机器人",
    "NECROBINDER": "死灵契约师",
    "REGENT": "摄政王",
    "THE_FOOL": "愚者",
    "FOOL": "愚者",
}

BOSS_ZH: dict[str, str] = {
    "Slime Boss": "史莱姆老大",
    "Hexaghost": "六火亡魂",
    "The Guardian": "守护者",
    "Bronze Automaton": "青铜机械人",
    "The Champ": "第一勇士",
    "The Collector": "收藏家",
    "Vantom": "幻影魔像",
    "Waterfall Giant": "瀑布巨人",
    "Queen": "蜂后",
    "Knowledge Demon": "知识恶魔",
    "Test Subject": "实验体",
    "Doormaker": "造门者",
}

NODE_SYMBOL_ZH: dict[str, str] = {
    "M": "普通战斗",
    "E": "精英怪",
    "?": "未知事件",
    "$": "商店",
    "R": "篝火",
    "T": "宝箱",
    "A": "先古之民",
    "B": "关底Boss",
}

ENCHANTMENT_BONUS: dict[str, tuple[str, float]] = {
    "Swift": ("迅捷", 0.55),
    "Adroit": ("灵巧", 0.45),
    "Sharp": ("锋锐", 0.50),
    "Vigorous": ("活力", 0.55),
    "Nimble": ("敏捷", 0.45),
    "Momentum": ("势能", 0.45),
    "Instinct": ("本能", 0.85),
    "Corrupted": ("腐化附魔", 0.55),
    "Imbued": ("灌注", 0.80),
    "Inky": ("墨渍", 0.50),
    "Souls Power": ("魂能", 0.70),
    "SoulsPower": ("魂能", 0.70),
    "Sown": ("播种", 0.65),
    "Perfect Fit": ("天衣无缝", 0.55),
    "PerfectFit": ("天衣无缝", 0.55),
    "Royally Approved": ("御准", 0.60),
    "RoyallyApproved": ("御准", 0.60),
    "Steady": ("稳固", 0.45),
    "Goopy": ("黏液", 0.40),
    "Clone": ("克隆", 0.50),
    "Tezcatara": ("古神祝福", 0.65),
    "Tezcataras Ember": ("古神余烬", 0.70),
    "TezcatarasEmber": ("古神余烬", 0.70),
    "Slumbering": ("沉睡", 0.40),
    "Slumbering Essence": ("沉睡精华", 0.45),
    "SlumberingEssence": ("沉睡精华", 0.45),
    "Glam": ("华丽", 0.65),
    "Spiral": ("螺旋", 0.75),
    "Slither": ("蛇行", 0.25),
}


@dataclass(frozen=True)
class CardInfo:
    id: str
    zh_name: str
    card_type: str = "ATTACK"  # ATTACK, SKILL, POWER, STATUS, CURSE
    cost: int = 1
    star_cost: int = 0
    damage: int = 0
    hits: int = 1
    block: int = 0
    aoe: bool = False
    draw: int = 0
    energy_gain: int = 0
    star_gain: int = 0
    doom: int = 0
    summon_osty: int = 0
    forge: int = 0
    souls_created: int = 0
    vulnerable: int = 0
    weak: int = 0
    strength: int = 0
    dexterity: int = 0
    poison: int = 0
    focus: int = 0
    stance: str = ""
    upgraded_bonus: float = 0.25
    act1: float = 1.0
    act2: float = 1.0
    act3: float = 1.0
    tags: tuple[str, ...] = ()
    synergies: tuple[str, ...] = ()


CARD_DB: dict[str, CardInfo] = {
    # --- NECROBINDER (死灵契约师) ---
    "Strike_Necrobinder": CardInfo("Strike_Necrobinder", "打击", "ATTACK", 1, damage=6, act1=0.2, act2=-0.6, act3=-1.0, tags=("starter", "attack")),
    "Defend_Necrobinder": CardInfo("Defend_Necrobinder", "防御", "SKILL", 1, block=5, act1=0.2, act2=-0.4, act3=-0.8, tags=("starter", "block")),
    "Bodyguard": CardInfo("Bodyguard", "保镖", "SKILL", 1, summon_osty=5, act1=2.2, act2=2.0, act3=1.7, tags=("starter", "summon", "block")),
    "Unleash": CardInfo("Unleash", "释放", "ATTACK", 1, damage=6, act1=1.9, act2=1.8, act3=1.6, tags=("starter", "osty_payoff", "attack")),
    "Blight Strike": CardInfo("Blight Strike", "枯萎打击", "ATTACK", 1, damage=8, doom=8, act1=2.7, act2=2.3, act3=1.6, tags=("frontload", "doom", "attack")),
    "Death's Door": CardInfo("Death's Door", "鬼门关", "SKILL", 1, block=6, doom=6, act1=2.5, act2=2.7, act3=2.3, tags=("block", "doom")),
    "Dirge": CardInfo("Dirge", "挽歌", "SKILL", 1, summon_osty=4, souls_created=1, act1=2.7, act2=3.1, act3=3.2, tags=("summon", "soul", "x_cost")),
    "Haunt": CardInfo("Haunt", "缠绕/萦绕", "SKILL", 1, doom=12, act1=2.4, act2=3.0, act3=3.3, tags=("doom", "ethereal")),
    "Soul": CardInfo("Soul", "灵魂", "SKILL", 0, draw=2, act1=2.6, act2=3.2, act3=3.5, tags=("draw", "zero_cost", "exhaust")),
    "Grave Warden": CardInfo("Grave Warden", "守墓人", "SKILL", 1, block=8, souls_created=1, act1=2.4, act2=2.8, act3=2.6, tags=("block", "soul")),
    "Reap": CardInfo("Reap", "收割灾厄", "ATTACK", 2, damage=14, doom=10, act1=3.1, act2=2.8, act3=2.4, tags=("frontload", "doom")),
    "Dread": CardInfo("Dread", "恐惧蔓延", "POWER", 1, doom=4, act1=2.2, act2=3.4, act3=3.8, tags=("scaling", "doom")),
    "Bone Shards": CardInfo("Bone Shards", "骨片飞溅", "ATTACK", 1, damage=7, aoe=True, summon_osty=2, act1=2.6, act2=2.5, act3=1.8, tags=("aoe", "summon")),
    "No Escape": CardInfo("No Escape", "无处可逃", "SKILL", 1, doom=14, act1=2.3, act2=3.1, act3=3.5, tags=("doom", "scaling"), synergies=("Dread", "Blight Strike")),
    "Severance": CardInfo("Severance", "断绝", "ATTACK", 2, damage=18, souls_created=1, act1=3.2, act2=2.5, act3=1.7, tags=("frontload", "soul")),
    "Pull Aggro": CardInfo("Pull Aggro", "吸引仇恨", "SKILL", 1, summon_osty=7, block=4, act1=2.5, act2=2.9, act3=2.6, tags=("summon", "block")),
    "Rattle": CardInfo("Rattle", "骨响", "ATTACK", 0, damage=5, hits=2, act1=2.4, act2=2.2, act3=1.9, tags=("zero_cost", "osty_payoff")),
    "Spirit of Ash": CardInfo("Spirit of Ash", "灰烬之灵", "POWER", 1, act1=2.0, act2=3.4, act3=3.7, tags=("scaling", "ethereal", "block")),
    "The Scythe": CardInfo("The Scythe", "死神镰刀", "ATTACK", 2, damage=13, act1=3.4, act2=3.6, act3=3.5, tags=("meta_scaling", "attack")),

    # --- REGENT (摄政王) ---
    "Strike_Regent": CardInfo("Strike_Regent", "打击", "ATTACK", 1, damage=6, act1=0.2, act2=-0.6, act3=-1.0, tags=("starter", "attack")),
    "Defend_Regent": CardInfo("Defend_Regent", "防御", "SKILL", 1, block=5, act1=0.2, act2=-0.4, act3=-0.8, tags=("starter", "block")),
    "Falling Star": CardInfo("Falling Star", "陨星", "ATTACK", 1, star_cost=2, damage=7, vulnerable=1, weak=1, act1=2.4, act2=2.6, act3=2.4, tags=("starter", "star_spend", "weak", "vulnerable")),
    "Venerate": CardInfo("Venerate", "崇敬", "SKILL", 1, star_gain=2, act1=1.9, act2=2.3, act3=2.4, tags=("starter", "star_gain")),
    "Solar Strike": CardInfo("Solar Strike", "日耀打击", "ATTACK", 1, damage=8, star_gain=1, act1=2.6, act2=2.4, act3=2.0, tags=("frontload", "star_gain")),
    "Glow": CardInfo("Glow", "星辉闪耀", "SKILL", 1, star_gain=2, draw=1, act1=2.3, act2=3.0, act3=3.2, tags=("star_gain", "draw")),
    "Big Bang": CardInfo("Big Bang", "宇宙大爆炸", "SKILL", 0, star_gain=1, draw=1, energy_gain=1, forge=5, act1=3.6, act2=4.2, act3=4.4, tags=("star_gain", "energy", "draw", "forge", "exhaust")),
    "Pillar of Creation": CardInfo("Pillar of Creation", "创生之柱", "POWER", 1, forge=3, act1=2.3, act2=3.5, act3=3.9, tags=("scaling", "forge", "block")),
    "Sovereign Blade": CardInfo("Sovereign Blade", "王权圣剑", "ATTACK", 2, damage=10, act1=2.5, act2=3.1, act3=3.6, tags=("forge_payoff", "attack"), synergies=("Pillar of Creation", "Big Bang")),
    "Astral Pulse": CardInfo("Astral Pulse", "星界脉冲", "ATTACK", 1, star_cost=2, damage=12, aoe=True, act1=3.0, act2=3.2, act3=2.5, tags=("aoe", "star_spend")),
    "Celestial Guard": CardInfo("Celestial Guard", "天界守卫", "SKILL", 1, star_cost=1, block=11, act1=2.5, act2=2.9, act3=2.7, tags=("block", "star_spend")),
    "Cosmic Mantle": CardInfo("Cosmic Mantle", "星辰斗篷", "POWER", 1, act1=2.2, act2=3.3, act3=3.7, tags=("scaling", "star_gain", "block")),
    "Meteor Shower": CardInfo("Meteor Shower", "流星雨", "ATTACK", 0, star_cost=3, damage=18, aoe=True, act1=3.3, act2=3.4, act3=2.9, tags=("aoe", "zero_cost", "star_spend")),
    "Crown of Stars": CardInfo("Crown of Stars", "群星之冠", "POWER", 2, star_gain=2, act1=2.0, act2=3.5, act3=4.0, tags=("scaling", "star_gain")),
    "Royal Decree": CardInfo("Royal Decree", "皇室敕令", "SKILL", 1, forge=6, block=6, act1=2.4, act2=2.8, act3=2.9, tags=("forge", "block")),

    # --- IRONCLAD ---
    "Strike_R": CardInfo("Strike_R", "打击", "ATTACK", 1, damage=6, act1=0.2, act2=-0.6, act3=-1.0, tags=("starter", "attack")),
    "Defend_R": CardInfo("Defend_R", "防御", "SKILL", 1, block=5, act1=0.1, act2=-0.5, act3=-0.9, tags=("starter", "block")),
    "Bash": CardInfo("Bash", "痛击", "ATTACK", 2, damage=8, vulnerable=2, act1=1.4, act2=1.0, act3=0.8, tags=("starter", "vulnerable", "attack")),
    "Anger": CardInfo("Anger", "愤怒", "ATTACK", 0, damage=6, act1=2.1, act2=1.1, act3=0.5, tags=("frontload", "zero_cost")),
    "Cleave": CardInfo("Cleave", "顺劈斩", "ATTACK", 1, damage=8, aoe=True, act1=2.0, act2=1.6, act3=0.7, tags=("aoe", "frontload")),
    "Pommel Strike": CardInfo("Pommel Strike", "剑柄打击", "ATTACK", 1, damage=9, draw=1, act1=2.3, act2=2.2, act3=2.0, tags=("attack", "draw")),
    "Shrug It Off": CardInfo("Shrug It Off", "耸肩无视", "SKILL", 1, block=8, draw=1, act1=2.4, act2=2.8, act3=2.6, tags=("block", "draw")),
    "Battle Trance": CardInfo("Battle Trance", "战斗专注", "SKILL", 0, draw=3, act1=2.3, act2=3.0, act3=3.1, tags=("draw", "zero_cost")),
    "Whirlwind": CardInfo("Whirlwind", "旋风斩", "ATTACK", 1, damage=5, aoe=True, act1=2.8, act2=3.1, act3=2.4, tags=("aoe", "x_cost")),
    "Shockwave": CardInfo("Shockwave", "震荡波", "SKILL", 2, vulnerable=3, weak=3, aoe=True, act1=2.4, act2=3.3, act3=3.1, tags=("weak", "vulnerable", "exhaust")),
    "Flame Barrier": CardInfo("Flame Barrier", "火焰屏障", "SKILL", 2, block=12, act1=2.2, act2=2.9, act3=2.4, tags=("block", "thorns")),
    "Feel No Pain": CardInfo("Feel No Pain", "无惧疼痛", "POWER", 1, act1=1.8, act2=3.5, act3=3.8, tags=("scaling", "exhaust_payoff", "block"), synergies=("Corruption", "Fiend Fire")),
    "Dark Embrace": CardInfo("Dark Embrace", "黑暗之拥", "POWER", 2, act1=1.3, act2=3.2, act3=3.9, tags=("scaling", "draw", "exhaust_payoff"), synergies=("Corruption", "Feel No Pain")),
    "Inflame": CardInfo("Inflame", "燃烧", "POWER", 1, strength=2, act1=2.5, act2=2.6, act3=2.2, tags=("scaling", "strength")),
    "Corruption": CardInfo("Corruption", "腐化", "POWER", 3, act1=2.0, act2=3.9, act3=4.3, tags=("scaling", "exhaust", "energy"), synergies=("Feel No Pain", "Dark Embrace")),
    "Demon Form": CardInfo("Demon Form", "恶魔形态", "POWER", 3, act1=1.6, act2=2.7, act3=3.4, tags=("scaling", "strength")),
    "Feed": CardInfo("Feed", "狂宴", "ATTACK", 1, damage=10, act1=3.5, act2=3.2, act3=2.3, tags=("meta_scaling", "attack")),
    "Impervious": CardInfo("Impervious", "巩固/无懈可击", "SKILL", 2, block=30, act1=2.7, act2=3.4, act3=3.5, tags=("block", "exhaust")),
    "Immolate": CardInfo("Immolate", "献祭", "ATTACK", 2, damage=21, aoe=True, act1=4.0, act2=3.6, act3=2.2, tags=("aoe", "frontload")),
    "Offering": CardInfo("Offering", "祭品", "SKILL", 0, draw=3, energy_gain=2, act1=3.7, act2=4.2, act3=4.3, tags=("draw", "energy", "exhaust")),
    "Body Slam": CardInfo("Body Slam", "全身撞击", "ATTACK", 1, damage=0, act1=1.2, act2=2.0, act3=2.3, tags=("block_payoff",)),
    "Clash": CardInfo("Clash", "交锋", "ATTACK", 0, damage=14, act1=0.8, act2=-0.6, act3=-1.2, tags=("frontload", "clunky")),
    "Setup Strike": CardInfo("Setup Strike", "预备打击", "ATTACK", 1, damage=7, strength=2, act1=2.5, act2=2.2, act3=1.8, tags=("frontload", "strength", "attack")),
    "Molten Fist": CardInfo("Molten Fist", "熔融之拳", "ATTACK", 1, damage=10, act1=2.7, act2=2.5, act3=2.0, tags=("frontload", "vulnerable", "exhaust")),
    "Stampede": CardInfo("Stampede", "踩踏", "POWER", 2, act1=2.3, act2=2.5, act3=2.4, tags=("scaling", "attack")),
    "True Grit": CardInfo("True Grit", "坚毅", "SKILL", 1, block=7, act1=1.9, act2=2.3, act3=2.2, tags=("block", "exhaust")),
    "Bludgeon": CardInfo("Bludgeon", "重锤", "ATTACK", 3, damage=32, act1=3.1, act2=2.0, act3=1.0, tags=("frontload", "high_cost")),
    "Impatience": CardInfo("Impatience", "急躁", "SKILL", 0, draw=2, act1=1.7, act2=2.4, act3=2.6, tags=("draw", "zero_cost")),
    "Pact's End": CardInfo("Pact's End", "契约终结", "ATTACK", 0, damage=18, aoe=True, act1=1.4, act2=2.2, act3=2.4, tags=("aoe", "exhaust_payoff", "zero_cost")),
    "Eternal Armor": CardInfo("Eternal Armor", "永恒铠甲", "POWER", 3, act1=1.5, act2=2.5, act3=2.9, tags=("scaling", "block")),
    "Twin Strike": CardInfo("Twin Strike", "双重打击", "ATTACK", 1, damage=5, hits=2, act1=2.2, act2=1.9, act3=1.6, tags=("frontload", "multi_hit", "attack")),
    "Thunderclap": CardInfo("Thunderclap", "闪电霹雳", "ATTACK", 1, damage=4, vulnerable=1, aoe=True, act1=2.1, act2=1.8, act3=1.4, tags=("aoe", "vulnerable", "attack")),
    "Sword Boomerang": CardInfo("Sword Boomerang", "飞剑回旋镖", "ATTACK", 1, damage=3, hits=3, act1=2.1, act2=2.0, act3=1.7, tags=("multi_hit", "attack")),
    "Pummel": CardInfo("Pummel", "连续拳", "ATTACK", 1, damage=2, hits=4, act1=2.0, act2=2.2, act3=2.0, tags=("multi_hit", "exhaust", "attack")),
    "Heavy Blade": CardInfo("Heavy Blade", "重刃", "ATTACK", 2, damage=14, act1=2.1, act2=2.4, act3=2.3, tags=("strength_payoff", "attack")),
    "Uppercut": CardInfo("Uppercut", "上勾拳", "ATTACK", 2, damage=13, vulnerable=1, weak=1, act1=2.5, act2=2.5, act3=2.1, tags=("vulnerable", "weak", "attack")),
    "Stone Armor": CardInfo("Stone Armor", "岩石铠甲", "POWER", 1, act1=2.4, act2=3.0, act3=2.8, tags=("scaling", "block", "plating")),
    "Ultimate Strike": CardInfo("Ultimate Strike", "究极打击", "ATTACK", 1, damage=14, act1=2.6, act2=2.1, act3=1.4, tags=("frontload", "attack")),
    "Infernal Blade": CardInfo("Infernal Blade", "地狱之刃", "SKILL", 1, act1=1.8, act2=2.0, act3=1.7, tags=("exhaust",)),

    # --- THE SILENT ---
    "Strike_G": CardInfo("Strike_G", "打击", "ATTACK", 1, damage=6, act1=0.1, act2=-0.7, act3=-1.1, tags=("starter", "attack")),
    "Defend_G": CardInfo("Defend_G", "防御", "SKILL", 1, block=5, act1=0.2, act2=-0.4, act3=-0.8, tags=("starter", "block")),
    "Neutralize": CardInfo("Neutralize", "中和", "ATTACK", 0, damage=3, weak=1, act1=1.8, act2=1.8, act3=1.7, tags=("starter", "weak", "zero_cost")),
    "Survivor": CardInfo("Survivor", "生存者", "SKILL", 1, block=8, act1=1.6, act2=1.6, act3=1.5, tags=("starter", "block")),
    "Blade Dance": CardInfo("Blade Dance", "刀刃之舞", "SKILL", 1, damage=12, hits=3, act1=3.3, act2=3.0, act3=2.6, tags=("shiv", "frontload")),
    "Backflip": CardInfo("Backflip", "后空翻", "SKILL", 1, block=5, draw=2, act1=2.2, act2=2.9, act3=3.0, tags=("block", "draw")),
    "Acrobatics": CardInfo("Acrobatics", "杂技", "SKILL", 1, draw=3, act1=1.8, act2=3.1, act3=3.5, tags=("draw",)),
    "Leg Sweep": CardInfo("Leg Sweep", "扫腿", "SKILL", 2, block=11, weak=2, act1=2.7, act2=3.2, act3=2.7, tags=("block", "weak")),
    "Footwork": CardInfo("Footwork", "灵动步法", "POWER", 1, dexterity=2, act1=2.8, act2=3.7, act3=3.8, tags=("scaling", "block")),
    "Noxious Fumes": CardInfo("Noxious Fumes", "毒雾", "POWER", 1, poison=2, act1=2.6, act2=2.9, act3=2.5, tags=("scaling", "poison", "aoe")),
    "Adrenaline": CardInfo("Adrenaline", "肾上腺素", "SKILL", 0, draw=2, energy_gain=1, act1=3.6, act2=4.0, act3=4.1, tags=("draw", "energy", "exhaust")),
    "Wraith Form": CardInfo("Wraith Form", "幽魂形态", "POWER", 3, act1=2.6, act2=4.2, act3=4.5, tags=("scaling", "intangible")),
    "Deadly Poison": CardInfo("Deadly Poison", "致命毒药", "SKILL", 1, poison=5, act1=2.2, act2=1.9, act3=1.3, tags=("poison",)),
    "Dagger Spray": CardInfo("Dagger Spray", "匕首雨", "ATTACK", 1, damage=4, hits=2, aoe=True, act1=2.5, act2=2.1, act3=1.4, tags=("aoe", "multi_hit", "attack")),
    "Riddle With Holes": CardInfo("Riddle With Holes", "千疮百孔", "ATTACK", 2, damage=3, hits=5, act1=1.8, act2=1.9, act3=1.7, tags=("multi_hit", "attack")),

    # --- DEFECT ---
    "Strike_B": CardInfo("Strike_B", "打击", "ATTACK", 1, damage=6, act1=0.1, act2=-0.7, act3=-1.1, tags=("starter", "attack")),
    "Defend_B": CardInfo("Defend_B", "防御", "SKILL", 1, block=5, act1=0.2, act2=-0.4, act3=-0.8, tags=("starter", "block")),
    "Zap": CardInfo("Zap", "电击", "SKILL", 1, damage=3, act1=1.4, act2=1.3, act3=1.2, tags=("starter", "lightning")),
    "Dualcast": CardInfo("Dualcast", "双重释放", "SKILL", 1, damage=16, act1=1.9, act2=1.7, act3=1.5, tags=("starter", "evoke")),
    "Ball Lightning": CardInfo("Ball Lightning", "球状闪电", "ATTACK", 1, damage=7, act1=3.2, act2=2.4, act3=1.5, tags=("frontload", "lightning")),
    "Glacier": CardInfo("Glacier", "冰川", "SKILL", 2, block=11, act1=3.1, act2=3.9, act3=3.8, tags=("block", "frost")),
    "Defragment": CardInfo("Defragment", "碎片整理", "POWER", 1, focus=1, act1=3.1, act2=3.8, act3=4.0, tags=("scaling", "focus")),
    "Biased Cognition": CardInfo("Biased Cognition", "偏见认知", "POWER", 1, focus=4, act1=4.0, act2=4.3, act3=4.2, tags=("scaling", "focus")),
    "Electrodynamics": CardInfo("Electrodynamics", "电动力学", "POWER", 2, aoe=True, act1=3.6, act2=4.1, act3=3.5, tags=("aoe", "lightning")),
    "Seek": CardInfo("Seek", "搜寻", "SKILL", 0, draw=1, act1=3.3, act2=4.1, act3=4.4, tags=("tutor", "zero_cost", "exhaust")),

    # --- COLORLESS / STATUS / CURSE ---
    "Apotheosis": CardInfo("Apotheosis", "神化", "SKILL", 2, act1=3.9, act2=4.2, act3=4.1, tags=("upgrade", "exhaust")),
    "Wound": CardInfo("Wound", "伤口", "STATUS", -2, act1=-2.0, act2=-2.0, act3=-2.0, tags=("status",)),
    "Dazed": CardInfo("Dazed", "晕眩", "STATUS", -2, act1=-1.5, act2=-1.5, act3=-1.5, tags=("status",)),
    "Burn": CardInfo("Burn", "灼伤", "STATUS", -2, act1=-2.2, act2=-2.2, act3=-2.2, tags=("status",)),
    "Doubt": CardInfo("Doubt", "疑虑", "CURSE", -2, act1=-2.8, act2=-2.8, act3=-2.8, tags=("curse",)),
    "Regret": CardInfo("Regret", "悔恨", "CURSE", -2, act1=-3.2, act2=-3.2, act3=-3.2, tags=("curse",)),
    "Pain": CardInfo("Pain", "疼痛", "CURSE", -2, act1=-3.5, act2=-3.5, act3=-3.5, tags=("curse",)),
    "Guilty": CardInfo("Guilty", "愧疚", "CURSE", -2, act1=-0.6, act2=-0.6, act3=-0.6, tags=("curse", "temporary_curse")),
    "AscendersBane": CardInfo("AscendersBane", "进阶之灾", "CURSE", -2, act1=-1.8, act2=-1.8, act3=-1.8, tags=("curse", "unremovable")),
    "Folly": CardInfo("Folly", "愚行", "CURSE", -2, act1=-1.8, act2=-1.8, act3=-1.8, tags=("curse", "unremovable")),
    "Curse Of The Bell": CardInfo("Curse Of The Bell", "铃铛诅咒", "CURSE", -2, act1=-1.8, act2=-1.8, act3=-1.8, tags=("curse", "unremovable")),
    "Necronomicurse": CardInfo("Necronomicurse", "死灵诅咒", "CURSE", -2, act1=-1.8, act2=-1.8, act3=-1.8, tags=("curse", "unremovable")),
}


@dataclass(frozen=True)
class RelicInfo:
    id: str
    zh_name: str
    power: float
    tags: tuple[str, ...] = ()


RELIC_DB: dict[str, RelicInfo] = {
    # STS2 New Relics (Necrobinder / Regent / Enchantments / General)
    "Osty's Binding": RelicInfo("Osty's Binding", "奥斯提之缚", 2.1, ("summon", "osty")),
    "Book Repair Knife": RelicInfo("Book Repair Knife", "修书小刀", 3.4, ("sustain", "doom")),
    "Funerary Mask": RelicInfo("Funerary Mask", "葬礼面具", 3.1, ("soul", "draw")),
    "Big Hat": RelicInfo("Big Hat", "大帽子", 2.9, ("ethereal",)),
    "Galactic Dust": RelicInfo("Galactic Dust", "银河尘埃", 3.2, ("star_spend", "block")),
    "Lunar Pastry": RelicInfo("Lunar Pastry", "月光糕点", 3.3, ("star_gain",)),
    "Regalite": RelicInfo("Regalite", "王权宝石", 3.0, ("block", "forge")),
    "Kifuda": RelicInfo("Kifuda", "木札", 3.4, ("enchant",)),
    "Beautiful Bracelet": RelicInfo("Beautiful Bracelet", "精美手镯", 3.2, ("enchant",)),
    # Classic / Returning Relics
    "Burning Blood": RelicInfo("Burning Blood", "燃烧之血", 1.8, ("sustain",)),
    "Ring of the Snake": RelicInfo("Ring of the Snake", "蛇之戒指", 2.0, ("draw",)),
    "Cracked Core": RelicInfo("Cracked Core", "破损核心", 1.6, ("orb",)),
    "Snecko Eye": RelicInfo("Snecko Eye", "异蛇之眼", 4.5, ("energy", "draw", "high_cost_synergy")),
    "Runic Pyramid": RelicInfo("Runic Pyramid", "符文金字塔", 4.8, ("retain", "combo")),
    "Bag of Preparation": RelicInfo("Bag of Preparation", "准备背包", 3.2, ("draw",)),
    "Anchor": RelicInfo("Anchor", "锚", 2.4, ("block",)),
    "Horn Cleat": RelicInfo("Horn Cleat", "羊角扣", 2.8, ("block",)),
    "Orichalcum": RelicInfo("Orichalcum", "奥利哈刚", 2.5, ("block",)),
    "Shuriken": RelicInfo("Shuriken", "手里剑", 3.7, ("strength", "attack_spam")),
    "Kunai": RelicInfo("Kunai", "苦无", 3.9, ("dexterity", "attack_spam")),
    "Dead Branch": RelicInfo("Dead Branch", "枯木树枝", 4.4, ("exhaust_payoff", "scaling")),
    "Mummified Hand": RelicInfo("Mummified Hand", "木乃伊之手", 3.8, ("power_synergy", "energy")),
    "Membership Card": RelicInfo("Membership Card", "会员卡", 3.6, ("shop",)),
    "The Courier": RelicInfo("The Courier", "快递员", 3.2, ("shop",)),
    "Preserved Insect": RelicInfo("Preserved Insect", "保存的昆虫", 3.5, ("elite",)),
    "Tungsten Rod": RelicInfo("Tungsten Rod", "钨合金棍", 4.0, ("mitigation",)),
    "Incense Burner": RelicInfo("Incense Burner", "香炉", 4.1, ("intangible",)),
    "Paper Phrog": RelicInfo("Paper Phrog", "纸蛙", 3.4, ("vulnerable",)),
    "Paper Krane": RelicInfo("Paper Krane", "纸鹤", 3.6, ("weak",)),
    "Vajra": RelicInfo("Vajra", "金刚杵", 2.5, ("strength",)),
    "Toxic Egg": RelicInfo("Toxic Egg", "剧毒之卵", 3.7, ("upgrade", "skill")),
    "Molten Egg": RelicInfo("Molten Egg", "熔岩之卵", 3.2, ("upgrade", "attack")),
    "Frozen Egg": RelicInfo("Frozen Egg", "冰冻之卵", 3.5, ("upgrade", "power")),
    "Brimstone": RelicInfo("Brimstone", "硫磺", 3.4, ("strength", "shop")),
    "Lee's Waffle": RelicInfo("Lee's Waffle", "李家华夫饼", 3.3, ("sustain", "shop")),
    "Dolly's Mirror": RelicInfo("Dolly's Mirror", "多莉之镜", 3.1, ("copy", "shop")),
    "Chemical X": RelicInfo("Chemical X", "化学物X", 3.0, ("x_cost", "shop")),
    "Orrery": RelicInfo("Orrery", "太阳系仪", 3.2, ("card_reward", "shop")),
    "Toolbox": RelicInfo("Toolbox", "工具箱", 2.9, ("shop",)),
    "The Abacus": RelicInfo("The Abacus", "算盘", 2.6, ("block", "shop")),
    "Sling of Courage": RelicInfo("Sling of Courage", "勇气投石索", 3.2, ("elite", "strength")),
    "Cauldron": RelicInfo("Cauldron", "大锅", 2.5, ("potion", "shop")),
    "Clockwork Souvenir": RelicInfo("Clockwork Souvenir", "发条纪念品", 3.3, ("artifact",)),
    "Orange Pellets": RelicInfo("Orange Pellets", "橙色药丸", 3.9, ("cleanse",)),
    "Pen Nib": RelicInfo("Pen Nib", "钢笔尖", 2.9, ("damage",)),
    "Akabeko": RelicInfo("Akabeko", "赤牛", 2.8, ("frontload",)),
    "Oddly Smooth Stone": RelicInfo("Oddly Smooth Stone", "光滑石头", 2.6, ("dexterity",)),
    "Bag of Marbles": RelicInfo("Bag of Marbles", "弹珠袋", 2.7, ("vulnerable",)),
    "Eternal Feather": RelicInfo("Eternal Feather", "永恒羽毛", 2.6, ("sustain",)),
    "Meal Ticket": RelicInfo("Meal Ticket", "餐券", 2.3, ("sustain",)),
    "Pantograph": RelicInfo("Pantograph", "缩放仪", 2.7, ("boss", "sustain")),
    "Centennial Puzzle": RelicInfo("Centennial Puzzle", "百年积木", 2.9, ("draw",)),
    "Blood Vial": RelicInfo("Blood Vial", "小血瓶", 2.1, ("sustain",)),
    "Happy Flower": RelicInfo("Happy Flower", "开心小花", 2.6, ("energy",)),
    "Lantern": RelicInfo("Lantern", "灯笼", 2.4, ("energy",)),
    "Bronze Scales": RelicInfo("Bronze Scales", "青铜鳞片", 2.6, ("thorns",)),
    "Self-Forming Clay": RelicInfo("Self-Forming Clay", "自成型黏土", 3.0, ("block",)),
    "Charon's Ashes": RelicInfo("Charon's Ashes", "卡戎之灰", 2.9, ("exhaust_payoff",)),
    "Ice Cream": RelicInfo("Ice Cream", "冰淇淋", 3.4, ("energy",)),
    "Pocketwatch": RelicInfo("Pocketwatch", "怀表", 3.4, ("draw",)),
    "Gambling Chip": RelicInfo("Gambling Chip", "赌博筹码", 3.8, ("draw",)),
    "Gremlin Horn": RelicInfo("Gremlin Horn", "地精之角", 3.1, ("aoe", "energy")),
    "Meat on the Bone": RelicInfo("Meat on the Bone", "带骨肉", 3.3, ("sustain",)),
    "Stone Humidifier": RelicInfo("Stone Humidifier", "石炉加湿器", 2.8, ("sustain",)),
    # Boss / Ancient Relics
    "Pandora's Box": RelicInfo("Pandora's Box", "潘多拉魔盒", 4.1, ("transform", "boss")),
    "Pandoras Box": RelicInfo("Pandoras Box", "潘多拉魔盒", 4.1, ("transform", "boss")),
    "Dusty Tome": RelicInfo("Dusty Tome", "尘封魔典", 2.7, ("card_reward", "ancient")),
    "Astrolabe": RelicInfo("Astrolabe", "星盘", 3.8, ("transform", "upgrade", "boss")),
    "Philosopher's Stone": RelicInfo("Philosopher's Stone", "贤者之石", 3.9, ("energy", "boss")),
    "Philosophers Stone": RelicInfo("Philosophers Stone", "贤者之石", 3.9, ("energy", "boss")),
    "Coffee Dripper": RelicInfo("Coffee Dripper", "咖啡滴滤壶", 4.3, ("energy", "boss")),
    "Fusion Hammer": RelicInfo("Fusion Hammer", "融合之锤", 4.1, ("energy", "boss")),
    "Cursed Key": RelicInfo("Cursed Key", "诅咒钥匙", 4.2, ("energy", "boss")),
    "Black Star": RelicInfo("Black Star", "黑星", 3.6, ("elite", "boss")),
    "Calling Bell": RelicInfo("Calling Bell", "召唤之铃", 3.5, ("relic", "boss")),
    "Empty Cage": RelicInfo("Empty Cage", "空鸟笼", 3.1, ("remove", "boss")),
    "Tiny House": RelicInfo("Tiny House", "小屋", 2.4, ("boss",)),
    "Sacred Bark": RelicInfo("Sacred Bark", "神圣树皮", 3.6, ("potion", "boss")),
    "Velvet Choker": RelicInfo("Velvet Choker", "天鹅绒项圈", 3.3, ("energy", "boss")),
    "Sozu": RelicInfo("Sozu", "添水", 3.2, ("energy", "boss")),
    "Ectoplasm": RelicInfo("Ectoplasm", "灵质", 3.1, ("energy", "boss")),
    "Busted Crown": RelicInfo("Busted Crown", "破损王冠", 2.7, ("energy", "boss")),
    "Slaver's Collar": RelicInfo("Slaver's Collar", "奴隶项圈", 3.7, ("energy", "boss")),
    "Slavers Collar": RelicInfo("Slavers Collar", "奴隶项圈", 3.7, ("energy", "boss")),
    "Runic Dome": RelicInfo("Runic Dome", "符文圆顶", 3.6, ("energy", "boss")),
    # STS2 Tanx & Other Ancient / New Relics
    "Iron Club": RelicInfo("Iron Club", "铁棒", 3.9, ("draw", "attack_spam", "ancient")),
    "Sai": RelicInfo("Sai", "钗", 3.7, ("block", "ancient")),
    "Tanxs Whistle": RelicInfo("Tanxs Whistle", "坦克斯的哨子", 2.9, ("card_reward", "ancient")),
    "Ornamental Fan": RelicInfo("Ornamental Fan", "精致折扇", 3.2, ("block", "attack_spam")),
    "Paels Wing": RelicInfo("Paels Wing", "佩尔之翼", 3.1, ("ancient",)),
    "Book Of Five Rings": RelicInfo("Book Of Five Rings", "五轮书", 2.9, ("sustain",)),
    "Prismatic Gem": RelicInfo("Prismatic Gem", "棱彩宝石", 3.8, ("energy", "boss", "ancient")),
    "Touch Of Orobas": RelicInfo("Touch Of Orobas", "欧洛巴斯之触", 2.9, ("sustain", "ancient")),
    "Driftwood": RelicInfo("Driftwood", "浮木", 2.2, ("card_reward", "ancient")),
    "Alchemical Coffer": RelicInfo("Alchemical Coffer", "炼金宝箱", 3.0, ("potion", "ancient")),
    "Whispering Earring": RelicInfo("Whispering Earring", "低语耳环", 3.4, ("energy", "boss", "ancient")),
    "Chosen Cheese": RelicInfo("Chosen Cheese", "天选芝士", 2.7, ("sustain", "event")),
}


POTION_DB: dict[str, tuple[str, float]] = {
    "Fire Potion": ("火焰药水", 1.8),
    "Explosive Potion": ("爆炸药水", 2.0),
    "Weak Potion": ("虚弱药水", 1.6),
    "Fear Potion": ("恐惧药水", 1.8),
    "Block Potion": ("格挡药水", 1.7),
    "Dexterity Potion": ("敏捷药水", 2.1),
    "Strength Potion": ("力量药水", 2.2),
    "Flex Potion": ("活动肌肉药水", 1.6),
    "Speed Potion": ("速度药水", 1.6),
    "Shackling Potion": ("镣铐药水", 2.4),
    "Energy Potion": ("能量药水", 2.1),
    "Swift Potion": ("迅捷药水", 2.0),
    "Blood Potion": ("血液药水", 2.4),
    "Ambergris": ("龙涎香", 3.8),
    "Ambrosia": ("龙涎香", 3.8),
    "FairyPotion": ("瓶中精灵", 3.5),
    "Fairy in a Bottle": ("瓶中精灵", 3.5),
    "GhostInAJar": ("瓶中幽灵", 3.3),
    "Ghost in a Jar": ("瓶中幽灵", 3.3),
    "HeartOfIron": ("铁之心", 2.6),
    "Heart of Iron": ("铁之心", 2.6),
    "CultistPotion": ("邪教徒药水", 3.2),
    "Cultist Potion": ("邪教徒药水", 3.2),
    "Regen Potion": ("再生药水", 2.4),
    "Fruit Juice": ("果汁", 2.0),
    "Star Potion": ("星辉药水", 2.3),
    "Bone Brew": ("骸骨佳酿", 2.4),
    "Doom Potion": ("灾厄药水", 2.3),
    "FocusPotion": ("集中药水", 2.5),
    "Focus Potion": ("集中药水", 2.5),
    "Fysh Oil": ("异鱼之油", 2.1),
    "Lucky Tonic": ("幸运补剂", 2.5),
    "Vulnerable Potion": ("易伤药水", 1.8),
    "Blessing Of The Forge": ("熔炉的祝福", 2.4),
    "Gamblers Brew": ("赌徒特酿", 2.3),
    "Entropic Brew": ("混沌药水", 3.2),
    "Foul Potion": ("污浊药水", 2.0),
    "Snecko Oil": ("异蛇之油", 2.0),
}


@dataclass(frozen=True)
class PotionCombatEffect:
    zh_name: str
    value_cost: float  # Opportunity cost of consuming the potion in combat
    usable_in_combat: bool = True
    targeted: bool = False
    aoe: bool = False
    damage: int = 0
    block: int = 0
    vulnerable: int = 0
    weak: int = 0
    strength: int = 0
    dexterity: int = 0
    energy: int = 0
    stars: int = 0
    summon_osty: int = 0
    doom: int = 0
    draw: int = 0
    intangible: int = 0
    heal: int = 0
    temporary_buff: bool = False       # Flex / Speed: wears off at end of turn
    enemy_str_down_aoe: int = 0        # Shackling Potion: ALL enemies lose Strength this turn
    ignore_dv_strength: bool = False   # Do not treat StrengthPower var as player Strength


POTION_EFFECTS: dict[str, PotionCombatEffect] = {
    "Fire Potion": PotionCombatEffect("火焰药水", 1.25, targeted=True, damage=20),
    "Explosive Potion": PotionCombatEffect("爆炸药水", 1.35, aoe=True, damage=10),
    "Block Potion": PotionCombatEffect("格挡药水", 1.55, block=12),
    "Weak Potion": PotionCombatEffect("虚弱药水", 1.35, targeted=True, weak=3),
    "Fear Potion": PotionCombatEffect("恐惧药水", 1.35, targeted=True, vulnerable=3),
    "Vulnerable Potion": PotionCombatEffect("易伤药水", 1.35, targeted=True, vulnerable=3),
    "Strength Potion": PotionCombatEffect("力量药水", 1.65, strength=2),
    "Dexterity Potion": PotionCombatEffect("敏捷药水", 1.60, dexterity=2),
    "Flex Potion": PotionCombatEffect("活动肌肉药水", 1.45, strength=5, temporary_buff=True),
    "Speed Potion": PotionCombatEffect("速度药水", 1.45, dexterity=5, temporary_buff=True),
    "Shackling Potion": PotionCombatEffect("镣铐药水", 2.10, aoe=True, enemy_str_down_aoe=7, ignore_dv_strength=True),
    "Fysh Oil": PotionCombatEffect("异鱼之油", 1.55, strength=1, dexterity=1),
    "Lucky Tonic": PotionCombatEffect("幸运补剂", 1.95, intangible=1),
    "Energy Potion": PotionCombatEffect("能量药水", 1.55, energy=2),
    "Swift Potion": PotionCombatEffect("迅捷药水", 1.55, draw=3),
    "GhostInAJar": PotionCombatEffect("瓶中幽灵", 2.40, intangible=1),
    "Ghost in a Jar": PotionCombatEffect("瓶中幽灵", 2.40, intangible=1),
    "HeartOfIron": PotionCombatEffect("铁之心", 1.80, block=6),
    "Heart of Iron": PotionCombatEffect("铁之心", 1.80, block=6),
    "CultistPotion": PotionCombatEffect("邪教徒药水", 2.20, strength=1),
    "Cultist Potion": PotionCombatEffect("邪教徒药水", 2.20, strength=1),
    "Doom Potion": PotionCombatEffect("灾厄药水", 1.50, targeted=True, doom=20),
    "Star Potion": PotionCombatEffect("星辉药水", 1.40, stars=3),
    "Bone Brew": PotionCombatEffect("骸骨佳酿", 1.40, summon_osty=8),
    "Blood Potion": PotionCombatEffect("血液药水", 2.45, heal=15),
    "Ambergris": PotionCombatEffect("龙涎香", 4.20, heal=35),
    "Ambrosia": PotionCombatEffect("龙涎香", 4.20, heal=35),
    "Regen Potion": PotionCombatEffect("再生药水", 2.20, heal=15),
    "Entropic Brew": PotionCombatEffect("混沌药水", 99.0, usable_in_combat=False),
    "FairyPotion": PotionCombatEffect("瓶中精灵", 99.0, usable_in_combat=False),
    "Fairy in a Bottle": PotionCombatEffect("瓶中精灵", 99.0, usable_in_combat=False),
    "Fruit Juice": PotionCombatEffect("果汁", 99.0, usable_in_combat=False),
}


def get_potion_combat_effect(potion_id: str, fallback_name: str = "") -> PotionCombatEffect | None:
    if potion_id in POTION_EFFECTS:
        return POTION_EFFECTS[potion_id]
    low = potion_id.lower()
    for k, v in POTION_EFFECTS.items():
        if k.lower() == low:
            return v
    # Also match by localized Chinese name if STS2 potion ID differs slightly
    if fallback_name:
        for v in POTION_EFFECTS.values():
            if v.zh_name == fallback_name:
                return v
    zh, sc = get_potion_zh_and_score(potion_id, fallback_name)
    return PotionCombatEffect(zh, value_cost=sc * 0.72, usable_in_combat=True)


MONSTER_ZH: dict[str, str] = {
    "Vantom": "幻影魔像",
    "Waterfall Giant": "瀑布巨人",
    "Queen": "蜂后",
    "Knowledge Demon": "知识恶魔",
    "Test Subject": "实验体",
    "Doormaker": "造门者",
    "Nibbit": "啃咬怪",
    "Twig Slime": "树枝史莱姆",
    "Byrdonis": "暴鸟龙",
    "Wriggler": "蠕虫",
    "Shrinker Beetle": "缩身甲虫",
    "Fuzzy Wurm Crawler": "毛绒爬虫",
    "Cubex Construct": "立方构筑体",
    "Mawler": "撕咬兽",
    "Flyconid": "飞菌怪",
    "Slithering Strangler": "绞杀藤",
    "Bowlbug": "碗虫",
    "Corpse Slug": "食尸蛞蝓",
    "Toadpole": "蟾蜍蝌蚪",
    "Chomper": "啮咬花",
    "Cultist": "邪教徒",
    "Gremlin Nob": "地精大块头",
    "Lagavulin": "乐加维林",
    "Sentry": "哨卫",
    "Slime Boss": "史莱姆老大",
    "Hexaghost": "六火亡魂",
    "The Guardian": "守护者",
    "Ceremonial Beast": "仪式巨兽",
    "Exoskeleton": "外骨骼虫",
    "Mecha Knight": "机械骑士",
    "Flail Knight": "连枷骑士",
    "Spectral Knight": "幽灵骑士",
    "Magi Knight": "魔导骑士",
}

# Multi-enemy kill-order threat multiplier (>1.0 = higher priority focus-fire target)
MONSTER_PRIORITY: dict[str, float] = {
    "Spectral Knight": 1.60,     # Hexes hand / top kill target in Knights elite
    "Magi Knight": 1.18,         # Lowest HP / support knight
    "Flail Knight": 1.02,        # High-HP tank knight (kill last)
    "Cultist": 1.45,             # Rapid Ritual scaling
    "Mystic": 1.50,              # Healer / buffer
    "Centurion": 0.95,
    "Red Slaver": 1.35,          # Entangle / Vulnerable debuffer
    "Taskmaster": 1.25,
    "Blue Slaver": 1.10,
    "Gremlin Leader": 1.30,
    "Slithering Strangler": 1.35,
    "Flyconid": 1.25,
    "Queen": 1.25,
    "Wriggler": 1.10,
}


EVENT_ZH: dict[str, str] = {
    "Neow": "涅奥的祝福",
    "The Ancient": "先古之民的馈赠",
    "Kifuda Shrine": "木札附魔祭坛",
    "Sunken Library": "沉没图书馆",
    "Bone Collector": "收骨者",
    "Starlight Altar": "星辉祭坛",
    "Byrdonis Nest": "暴鸟龙巢穴",
    "Big Fish": "大鱼",
    "Golden Idol": "黄金神像",
    "Ghosts": "幽灵议会",
    "Vampires": "吸血鬼",
    "Mind Bloom": "心灵绽放",
}

EVENT_OPTION_KEY_ZH: dict[str, tuple[str, str]] = {
    "STONE_HUMIDIFIER": ("石炉加湿器", "每当你在休息处休息时，将你的最大生命值提升5点。"),
    "NEW_LEAF": ("新叶", "变化1张牌。"),
    "NEOWS_BONES": ("涅奥骨骰", "获得2件随机涅奥遗物。将1张随机诅咒加入你的牌组。"),
    "ARCANE_SCROLL": ("奥术卷轴", "获得1张随机稀有牌。"),
    "PRECISE_SCISSORS": ("精密剪刀", "从牌组移除1张牌。"),
    "SCROLL_BOXES": ("卷轴盒", "花费金币，从两组卡牌中选择加入牌组。"),
    "SMALL_CAPSULE": ("小胶囊", "获得1件随机遗物和1瓶随机药水。"),
    "SILVER_CRUCIBLE": ("银坩埚", "接下来的3场普通战斗敌人只有1点生命值。"),
    "CURSED_PEARL": ("诅咒珍珠", "获得300金币，加入1张随机诅咒。"),
    "LARGESSE": ("慷慨馈赠", "获得大量金币。"),
    "SOOT": ("煤灰", "升级牌组中的随机卡牌。"),
    "BOUNTY": ("赏金", "获得金币与随机药水。"),
}


def get_card_info(card_id: str, fallback_name: str = "", card_type: str = "ATTACK", cost: int = 1) -> CardInfo:
    if card_id in CARD_DB:
        return CARD_DB[card_id]
    base_id = card_id.rstrip("+")
    if base_id in CARD_DB:
        return CARD_DB[base_id]
    zh = fallback_name or base_id
    upper_key = _to_upper_snake(base_id)
    if card_type == "CURSE" or upper_key in _V0114_CURSES:
        return CardInfo(base_id, zh, "CURSE", -2, act1=-2.8, act2=-2.8, act3=-2.8, tags=("curse",))
    if card_type == "STATUS":
        return CardInfo(base_id, zh, "STATUS", -2, act1=-1.8, act2=-1.8, act3=-1.8, tags=("status",))

    # Data-driven STS2 v0.114.0 SpireNet card quality rating (1..5) for all 700 cards!
    rating = _V0114_RATINGS.get(upper_key)
    tier_map: dict[int, tuple[float, float, float]] = {
        5: (3.2, 3.7, 3.9),
        4: (2.4, 2.7, 2.6),
        3: (1.7, 1.7, 1.5),
        2: (0.9, 0.5, 0.1),
        1: (0.2, -0.4, -0.8),
        0: (-1.5, -1.8, -2.0),
    }
    if rating is not None and rating in tier_map:
        a1, a2, a3 = tier_map[rating]
    elif card_type == "POWER":
        a1, a2, a3 = (1.8, 2.3, 2.3)
    elif card_type == "SKILL":
        a1, a2, a3 = (1.5, 1.6, 1.5)
    else:
        a1, a2, a3 = (1.6, 1.4, 1.1)

    if card_type == "POWER":
        return CardInfo(base_id, zh, "POWER", max(0, cost), act1=a1, act2=a2, act3=a3, tags=("scaling",))
    if card_type == "SKILL":
        return CardInfo(base_id, zh, "SKILL", max(0, cost), block=0, act1=a1, act2=a2, act3=a3, tags=("skill",))
    return CardInfo(base_id, zh, "ATTACK", max(0, cost), damage=7 * max(1, cost), act1=a1, act2=a2, act3=a3, tags=("attack",))


def get_relic_info(relic_id: str, fallback_name: str = "") -> RelicInfo:
    if relic_id in RELIC_DB:
        return RELIC_DB[relic_id]
    no_apos = relic_id.replace("'", "")
    if no_apos in RELIC_DB:
        return RELIC_DB[no_apos]
    return RelicInfo(relic_id, fallback_name or relic_id, power=2.1)


def get_potion_zh_and_score(potion_id: str, fallback_name: str = "") -> tuple[str, float]:
    if potion_id in POTION_DB:
        return POTION_DB[potion_id]
    low = potion_id.lower()
    for k, v in POTION_DB.items():
        if k.lower() == low:
            return v
    return (fallback_name or potion_id, 1.8)


def get_monster_zh(monster_id: str, fallback_name: str = "") -> str:
    if monster_id in MONSTER_ZH:
        return MONSTER_ZH[monster_id]
    cleaned = monster_id
    if cleaned.upper().startswith("MONSTER."):
        cleaned = cleaned[8:]
    titled = " ".join(w.capitalize() for w in cleaned.replace("_", " ").split())
    if titled in MONSTER_ZH:
        return MONSTER_ZH[titled]
    return fallback_name or titled or monster_id
