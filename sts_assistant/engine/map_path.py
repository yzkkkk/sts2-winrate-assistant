"""Map pathing (路线选择) recommender using DAG dynamic programming."""
from __future__ import annotations

from sts_assistant.data.zh_cn import NODE_SYMBOL_ZH
from sts_assistant.engine.winrate import DeckProfile, apply_winrate_delta, compute_baseline_winrate
from sts_assistant.models import AnalysisResult, GameState, MapNode, RecommendationOption, ScreenType


def _node_value(node: MapNode, state: GameState, prof: DeckProfile, sim_hp_ratio: float) -> tuple[float, float, str]:
    """Return (utility_gain, expected_hp_ratio_change, note)."""
    sym = node.symbol
    act = max(1, min(3, state.act))
    relic_ids = {r.id for r in state.relics}

    if sym == "E":
        # STS2 max Ascension is 10: A8+ has ToughEnemies, A9+ DeadlyEnemies, A10 DoubleBoss
        hp_req = 0.54 if state.ascension_level >= 8 else (0.46 if state.ascension_level >= 4 else 0.40)
        has_potion = len([p for p in state.potions if p.id]) > 0
        if has_potion:
            hp_req -= 0.08
        ready = sim_hp_ratio >= hp_req
        if act == 1 and prof.frontload < (2.5 if state.ascension_level >= 8 else 2.0):
            if not has_potion:
                ready = False
        if act >= 2 and prof.scaling < 1.5 and prof.aoe_count == 0:
            ready = False
        bonus = 0.55 if "Preserved Insect" in relic_ids else 0.0
        if node.has_emerald_key and not state.keys.get("emerald", False):
            bonus += 0.35
        if ready:
            return (1.25 + bonus, -0.18, "战力/药水充足，打精英拿遗物收益高")
        return (-0.85 + bonus, -0.30, f"A{state.ascension_level}下血量或前排输出偏低，硬打精英风险大")

    if sym == "R":
        if sim_hp_ratio < 0.55:
            return (0.95, +0.28, "篝火回血稳定续航")
        if "Fusion Hammer" in relic_ids:
            return (0.35, +0.20, "不能敲牌，可酌情回血")
        return (0.85, 0.0, "篝火敲关键牌提升质量")

    if sym == "$":
        if state.gold >= 220 or "Membership Card" in relic_ids:
            return (1.05, 0.0, f"金币充足({state.gold}G)，商店收益高")
        if state.gold >= 120:
            return (0.55, 0.0, "可进商店删基础牌/买药水")
        return (-0.15, 0.0, f"金币较少({state.gold}G)，商店性价比低")

    if sym == "?":
        if act == 2:
            return (0.68, -0.05, "二层事件池整体收益高")
        return (0.48, -0.03, "事件博取遗物/删牌机会")

    if sym == "T":
        return (0.95, 0.0, "稳定白嫖遗物")

    if sym == "A":
        return (1.25, 0.0, "先古之民节点提供强力祝福/附魔")

    if sym == "M":
        return (0.38, -0.06, "普通战斗刷钱和抓牌")

    return (0.0, 0.0, "")


def recommend_map(state: GameState) -> AnalysisResult:
    """Compute optimal downstream Act paths from each available next node."""
    base_pct, prof = compute_baseline_winrate(state)
    nodes = state.map_nodes
    next_coords = state.next_nodes

    if not nodes or not next_coords:
        return AnalysisResult(ScreenType.MAP, "路线选择", base_pct, "未检测到可选择路线节点", [])

    hp_ratio = state.current_hp / max(1, state.max_hp)
    memo: dict[tuple[int, int, int], tuple[float, list[tuple[int, int]], dict[str, int]]] = {}

    def dfs(coord: tuple[int, int], hp_bucket: int) -> tuple[float, list[tuple[int, int]], dict[str, int]]:
        key = (coord[0], coord[1], hp_bucket)
        if key in memo:
            return memo[key]
        node = nodes.get(coord)
        if node is None:
            return (0.0, [], {})

        cur_hp_r = hp_bucket / 10.0
        val, hp_delta, _ = _node_value(node, state, prof, cur_hp_r)
        next_hp_r = max(0.1, min(1.0, cur_hp_r + hp_delta))
        next_bucket = int(round(next_hp_r * 10))

        counts = {node.symbol: 1}
        valid_children = [c for c in node.children if c in nodes]
        if not valid_children:
            res = (val, [coord], counts)
            memo[key] = res
            return res

        best_child_val = -1e9
        best_child_path: list[tuple[int, int]] = []
        best_child_counts: dict[str, int] = {}
        for ch in valid_children:
            cv, cp, cc = dfs(ch, next_bucket)
            if cv > best_child_val:
                best_child_val = cv
                best_child_path = cp
                best_child_counts = cc

        merged_counts = dict(counts)
        for k, v in best_child_counts.items():
            merged_counts[k] = merged_counts.get(k, 0) + v

        res = (val + best_child_val * 0.92, [coord] + best_child_path, merged_counts)
        memo[key] = res
        return res

    start_bucket = max(1, min(10, int(round(hp_ratio * 10))))
    evaluated: list[tuple[float, tuple[int, int], list[tuple[int, int]], dict[str, int]]] = []
    for nc in next_coords:
        if nc in nodes:
            tot_val, path, counts = dfs(nc, start_bucket)
            evaluated.append((tot_val, nc, path, counts))

    if not evaluated:
        return AnalysisResult(ScreenType.MAP, "路线选择", base_pct, "路线节点匹配失败", [])

    evaluated.sort(key=lambda x: x[0], reverse=True)
    avg_val = sum(x[0] for x in evaluated) / len(evaluated)

    options: list[RecommendationOption] = []
    for idx, (val, nc, path, counts) in enumerate(evaluated, start=1):
        node = nodes[nc]
        sym_zh = NODE_SYMBOL_ZH.get(node.symbol, node.symbol)
        if node.has_emerald_key:
            sym_zh += "(绿宝石燃烧)"
        win_pct, delta_pct = apply_winrate_delta(base_pct, val - avg_val, sensitivity=0.14)

        elite_n = counts.get("E", 0)
        rest_n = counts.get("R", 0)
        shop_n = counts.get("$", 0)
        q_n = counts.get("?", 0)
        _, _, first_note = _node_value(node, state, prof, hp_ratio)

        title = f"前往 ({nc[0]+1}列, {nc[1]+1}层) {sym_zh}"
        sub = f"后续路线含: {elite_n}精英 · {rest_n}篝火 · {shop_n}商店 · {q_n}事件"
        options.append(
            RecommendationOption(
                rank=idx,
                title=title,
                subtitle=sub,
                winrate_pct=win_pct,
                delta_pct=delta_pct,
                reason=first_note,
                tag="最优路线" if idx == 1 else ("次选" if delta_pct >= 0 else "偏弱"),
                highlight_coords=path,
            )
        )

    summary = f"第{state.act}幕路线规划 | 当前血量 {state.current_hp}/{state.max_hp} | 金币 {state.gold}G"
    return AnalysisResult(ScreenType.MAP, "路线选择", base_pct, summary, options)
