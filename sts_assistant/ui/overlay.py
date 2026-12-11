"""Minimalist Slay the Spire 2-styled floating HUD (deep slate-teal + antique gold, real-time data only)."""
from __future__ import annotations

import queue
import tkinter as tk
from dataclasses import replace
from tkinter import font as tkfont
from tkinter import messagebox

from sts_assistant.bridge.comm_server import DEFAULT_PORT, StateReceiverServer
from sts_assistant.bridge.mem_watcher import MemoryWatcher
from sts_assistant.bridge.sts2_poller import STS2_MCP_BASE, STS2MCPPoller
from sts_assistant.data.zh_cn import CHARACTER_ZH
from sts_assistant.engine import analyze_state, analyze_state_with_ai
from sts_assistant.engine.archetype import build_deck_plan
from sts_assistant.engine.winrate import analyze_deck
from sts_assistant.models import AnalysisResult, GameState, RecommendationOption, ScreenType
from sts_assistant.spirenet_bridge import get_default_neural_client
from sts_assistant.ui.win32_overlay import (
    VK_F8,
    VK_F9,
    apply_apple_window_style,
    find_sts_window_rect,
    is_key_newly_pressed,
    set_click_through,
)

# Slay the Spire 2 Minimalist Palette — Midnight Slate-Teal & Antique Gold
STS_BG = "#121c22"
STS_SURFACE = "#192630"
STS_SURFACE_ALT = "#233542"
STS_SURFACE_HOVER = "#2b4151"
STS_TOP_CARD = "#1a3335"
STS_TOP_BORDER = "#b9964e"
STS_TOP_RIBBON = "#e4c272"
STS_BORDER = "#2a3e4b"
STS_OUTER_FRAME = "#6d5b3b"
STS_DIVIDER = "#243642"
STS_TEXT = "#f2ead9"
STS_TEXT_SEC = "#9db4c0"
STS_TEXT_TER = "#6c8492"
STS_GOLD = "#e6c373"
STS_GOLD_SOFT = "#cbb074"
STS_GREEN = "#64d69c"
STS_RED = "#e06c65"
STS_CYAN = "#6abbd1"

FONT_UI = "Microsoft YaHei UI"

TAB_LABELS = [
    ("自动", "auto"),
    ("出牌", "COMBAT"),
    ("抓牌", "CARD_REWARD"),
    ("路线", "MAP"),
    ("火堆", "REST"),
    ("商店", "SHOP_SCREEN"),
    ("事件", "EVENT"),
]

TAB_NAME_ZH = {
    "COMBAT": "出牌选择",
    "CARD_REWARD": "抓牌选择",
    "MAP": "路线选择",
    "REST": "篝火选择",
    "SHOP_SCREEN": "商店选择",
    "EVENT": "事件选择",
}


def _draw_round_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    r: float,
    fill: str,
    outline: str = "",
    width: int = 1,
) -> int:
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, fill=fill, outline=outline, width=width)


def _fit_text_px(text: str, fnt: tkfont.Font, max_px: int) -> str:
    """Truncate text cleanly by actual pixel width so it never overlaps right-side metrics."""
    if not text or max_px <= 16:
        return ""
    if fnt.measure(text) <= max_px:
        return text
    ell = "…"
    ell_w = fnt.measure(ell)
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if fnt.measure(text[:mid]) + ell_w <= max_px:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ell


class OverlayApp:
    """Clean Slay the Spire 2-styled floating HUD showing ONLY real game state."""

    def __init__(self, initial_demo: str = "auto") -> None:
        self.root = tk.Tk()
        self.root.title("杀戮尖塔2 实时胜率助手")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.94)
        self.root.configure(bg=STS_OUTER_FRAME)

        self.width = 436
        self.collapsed = False
        self.click_through = False
        self.manual_drag_offset: tuple[int, int] | None = None
        self.user_positioned = False
        self.source_label = "正在读取游戏内存"
        self.live_state: GameState | None = None
        self.view_mode = "auto"  # "auto" or ScreenType value
        self.state_queue: queue.Queue[tuple[GameState | None, str]] = queue.Queue()
        self.status_queue: queue.Queue[str] = queue.Queue()
        self.has_mod_live = False
        self.use_neural = True
        self._neural_was_ready = False
        self.neural_client = get_default_neural_client()
        if self.neural_client.available:
            self.neural_client.start_background()
        self._seg_buttons: dict[str, tk.Label] = {}
        self._btn_styles: dict[tk.Label, tuple[str, str]] = {}

        # Reusable font objects for accurate pixel-width text fitting
        self._font_tag = tkfont.Font(family=FONT_UI, size=8, weight="bold")
        self._font_title_lg = tkfont.Font(family=FONT_UI, size=10, weight="bold")
        self._font_title_sm = tkfont.Font(family=FONT_UI, size=9, weight="bold")
        self._font_body = tkfont.Font(family=FONT_UI, size=8)

        self._build_ui()
        self._place_default()

        self.mem_watcher = MemoryWatcher(on_state=self._enqueue_state, on_status=self._enqueue_status)
        self.mem_watcher.start()
        self.poller = STS2MCPPoller(on_state=self._enqueue_state, base_url=STS2_MCP_BASE)
        self.poller.start()
        self.server = StateReceiverServer(on_state=self._enqueue_state, port=DEFAULT_PORT)
        self.server.start()

        self._refresh_segmented_control("auto")
        self.render_state(None)

        is_key_newly_pressed(VK_F8)
        is_key_newly_pressed(VK_F9)
        self.root.after(120, self._tick)

    def _enqueue_state(self, state: GameState | None, source: str) -> None:
        if "STS2_MCP" in source:
            self.has_mod_live = True
        elif self.has_mod_live and ("存档" in source or "内存" in source):
            return
        self.state_queue.put((state, source))

    def _enqueue_status(self, msg: str) -> None:
        self.status_queue.put(msg)

    def _make_pill_btn(
        self, parent: tk.Widget, text: str, command, fg: str = STS_TEXT_SEC, bg: str = STS_SURFACE
    ) -> tk.Label:
        lbl = tk.Label(
            parent,
            text=text,
            font=(FONT_UI, 8, "bold"),
            fg=fg,
            bg=bg,
            padx=8,
            pady=2,
            cursor="hand2",
            highlightbackground=STS_BORDER,
            highlightthickness=1,
        )
        self._btn_styles[lbl] = (bg, fg)
        lbl.bind("<Button-1>", lambda _e: command())
        lbl.bind("<Enter>", lambda _e, w=lbl: w.configure(bg=STS_SURFACE_HOVER, fg=STS_GOLD))
        lbl.bind(
            "<Leave>",
            lambda _e, w=lbl: w.configure(bg=self._btn_styles[w][0], fg=self._btn_styles[w][1]),
        )
        return lbl

    def _build_ui(self) -> None:
        # 1px antique-gold outer frame around deep slate-teal HUD body
        self.frame_outer = tk.Frame(self.root, bg=STS_OUTER_FRAME, padx=1, pady=1)
        self.frame_outer.pack(fill="both", expand=True)

        self.container = tk.Frame(self.frame_outer, bg=STS_BG, padx=12, pady=10)
        self.container.pack(fill="both", expand=True)

        self.header = tk.Frame(self.container, bg=STS_BG)
        self.header.pack(fill="x")
        self.header.bind("<ButtonPress-1>", self._on_drag_start)
        self.header.bind("<B1-Motion>", self._on_drag_motion)

        title_wrap = tk.Frame(self.header, bg=STS_BG)
        title_wrap.pack(side="left", fill="x", expand=True)
        title_wrap.bind("<ButtonPress-1>", self._on_drag_start)
        title_wrap.bind("<B1-Motion>", self._on_drag_motion)

        self.title_lbl = tk.Label(
            title_wrap,
            text="◆ 尖塔2 助手",
            font=(FONT_UI, 10, "bold"),
            fg=STS_GOLD,
            bg=STS_BG,
        )
        self.title_lbl.pack(side="left")
        self.title_lbl.bind("<ButtonPress-1>", self._on_drag_start)
        self.title_lbl.bind("<B1-Motion>", self._on_drag_motion)

        self.status_lbl = tk.Label(
            title_wrap,
            text="● 正在连接",
            font=(FONT_UI, 8),
            fg=STS_CYAN,
            bg=STS_BG,
            padx=8,
        )
        self.status_lbl.pack(side="left")
        self.status_lbl.bind("<ButtonPress-1>", self._on_drag_start)
        self.status_lbl.bind("<B1-Motion>", self._on_drag_motion)

        ctrl_wrap = tk.Frame(self.header, bg=STS_BG)
        ctrl_wrap.pack(side="right")

        self.pin_btn = self._make_pill_btn(ctrl_wrap, "穿透 F8", self.toggle_click_through)
        self.pin_btn.pack(side="left", padx=(0, 4))

        self.collapse_btn = self._make_pill_btn(ctrl_wrap, "收起", self.toggle_collapse)
        self.collapse_btn.pack(side="left", padx=(0, 4))

        self.close_btn = self._make_pill_btn(ctrl_wrap, "✕", self.close, fg=STS_TEXT_SEC)
        self.close_btn.pack(side="left")

        self.body = tk.Frame(self.container, bg=STS_BG)
        self.body.pack(fill="both", expand=True, pady=(8, 0))

        # Subtle slate-gold hairline separating header from content
        tk.Frame(self.body, bg=STS_DIVIDER, height=1).pack(fill="x", pady=(0, 8))

        # Hero summary panel — clean STS2 slate card with subtle border
        hero = tk.Frame(
            self.body,
            bg=STS_SURFACE,
            padx=11,
            pady=8,
            highlightbackground=STS_BORDER,
            highlightthickness=1,
        )
        hero.pack(fill="x", pady=(0, 8))

        hero_left = tk.Frame(hero, bg=STS_SURFACE)
        hero_left.pack(side="left", fill="x", expand=True)

        self.screen_lbl = tk.Label(
            hero_left,
            text="等待游戏对局",
            font=(FONT_UI, 10, "bold"),
            fg=STS_TEXT,
            bg=STS_SURFACE,
            anchor="w",
        )
        self.screen_lbl.pack(fill="x")

        self.summary_lbl = tk.Label(
            hero_left,
            text="正在读取《杀戮尖塔2》实时状态…",
            font=(FONT_UI, 8),
            fg=STS_TEXT_SEC,
            bg=STS_SURFACE,
            anchor="w",
            wraplength=296,
            justify="left",
        )
        self.summary_lbl.pack(fill="x", pady=(2, 0))

        self.plan_lbl = tk.Label(
            hero_left,
            text="",
            font=(FONT_UI, 8),
            fg=STS_GOLD_SOFT,
            bg=STS_SURFACE,
            anchor="w",
            wraplength=296,
            justify="left",
        )
        self.plan_lbl.pack(fill="x", pady=(2, 0))

        hero_right = tk.Frame(hero, bg=STS_SURFACE)
        hero_right.pack(side="right", padx=(8, 0))

        self.base_wr_lbl = tk.Label(
            hero_right,
            text="--%",
            font=(FONT_UI, 15, "bold"),
            fg=STS_GOLD,
            bg=STS_SURFACE,
        )
        self.base_wr_lbl.pack(anchor="e")

        self.base_wr_caption_lbl = tk.Label(
            hero_right,
            text="基准胜率",
            font=(FONT_UI, 8),
            fg=STS_TEXT_TER,
            bg=STS_SURFACE,
        )
        self.base_wr_caption_lbl.pack(anchor="e")

        self.options_frame = tk.Frame(self.body, bg=STS_BG)
        self.options_frame.pack(fill="both", expand=True)

        # Clean hairline above footer
        tk.Frame(self.body, bg=STS_DIVIDER, height=1).pack(fill="x", pady=(4, 7))

        footer_row = tk.Frame(self.body, bg=STS_BG)
        footer_row.pack(fill="x")

        seg_box = tk.Frame(
            footer_row,
            bg=STS_SURFACE,
            padx=2,
            pady=2,
            highlightbackground=STS_BORDER,
            highlightthickness=1,
        )
        seg_box.pack(side="left")

        for label, key in TAB_LABELS:
            seg = tk.Label(
                seg_box,
                text=label,
                font=(FONT_UI, 8),
                fg=STS_TEXT_SEC,
                bg=STS_SURFACE,
                padx=7,
                pady=2,
                cursor="hand2",
            )
            seg.pack(side="left", padx=1)
            seg.bind("<Button-1>", lambda _e, k=key: self.set_view_mode(k))
            self._seg_buttons[key] = seg

        help_btn = self._make_pill_btn(footer_row, "说明", self.show_setup_guide, fg=STS_TEXT_SEC, bg=STS_SURFACE)
        help_btn.pack(side="right")

        self.ai_btn = self._make_pill_btn(
            footer_row,
            "AI开" if self.neural_client.available else "规则",
            self.toggle_neural_mode,
            fg=STS_GOLD if self.neural_client.available else STS_TEXT_SEC,
            bg=STS_SURFACE,
        )
        self.ai_btn.pack(side="right", padx=(0, 4))

    def _refresh_segmented_control(self, active_key: str) -> None:
        for k, lbl in self._seg_buttons.items():
            if k == active_key:
                lbl.configure(bg=STS_SURFACE_ALT, fg=STS_GOLD, font=(FONT_UI, 8, "bold"))
            else:
                lbl.configure(bg=STS_SURFACE, fg=STS_TEXT_SEC, font=(FONT_UI, 8))

    def set_view_mode(self, key: str) -> None:
        self.view_mode = key
        self._refresh_segmented_control(key)
        self.render_state(self.live_state)

    def _update_status_badge(self, text: str, color: str) -> None:
        self.status_lbl.configure(text=text, fg=color)

    def _place_default(self) -> None:
        sw = self.root.winfo_screenwidth()
        x = max(12, sw - self.width - 20)
        y = 32
        self.root.geometry(f"{self.width}x360+{x}+{y}")

    def _on_drag_start(self, event: tk.Event) -> None:
        self.manual_drag_offset = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _on_drag_motion(self, event: tk.Event) -> None:
        if self.manual_drag_offset:
            nx = event.x_root - self.manual_drag_offset[0]
            ny = event.y_root - self.manual_drag_offset[1]
            self.user_positioned = True
            self.root.geometry(f"+{nx}+{ny}")

    def _get_hwnd(self) -> int:
        try:
            hwnd = self.root.winfo_id()
            parent = int(self.root.wm_frame(), 16) if self.root.wm_frame() else hwnd
            return parent or hwnd
        except Exception:
            return self.root.winfo_id()

    def toggle_click_through(self) -> None:
        self.click_through = not self.click_through
        set_click_through(self._get_hwnd(), self.click_through)
        if self.click_through:
            self._btn_styles[self.pin_btn] = ("#1c3832", STS_GREEN)
            self.pin_btn.configure(text="穿透中 F8", fg=STS_GREEN, bg="#1c3832")
        else:
            self._btn_styles[self.pin_btn] = (STS_SURFACE, STS_TEXT_SEC)
            self.pin_btn.configure(text="穿透 F8", fg=STS_TEXT_SEC, bg=STS_SURFACE)

    def toggle_neural_mode(self) -> None:
        self.use_neural = not self.use_neural
        if self.use_neural and self.neural_client.available:
            self._btn_styles[self.ai_btn] = (STS_SURFACE, STS_GOLD)
            self.ai_btn.configure(text="AI开", fg=STS_GOLD, bg=STS_SURFACE)
            self.neural_client.start_background()
        else:
            self._btn_styles[self.ai_btn] = (STS_SURFACE, STS_TEXT_SEC)
            self.ai_btn.configure(text="规则", fg=STS_TEXT_SEC, bg=STS_SURFACE)
        if self.live_state is not None:
            self.render_state(self.live_state)

    def toggle_collapse(self) -> None:
        self.collapsed = not self.collapsed
        if self.collapsed:
            self.body.pack_forget()
            self.collapse_btn.configure(text="展开")
        else:
            self.body.pack(fill="both", expand=True, pady=(8, 0))
            self.collapse_btn.configure(text="收起")
        self._resize_to_fit()

    def _resize_to_fit(self) -> None:
        self.root.update_idletasks()
        req_h = max(48, self.frame_outer.winfo_reqheight())
        self.root.geometry(f"{self.width}x{req_h}")
        self.root.update_idletasks()
        apply_apple_window_style(self._get_hwnd(), self.width, req_h, radius=12)

    def _render_empty_card(self, message: str) -> None:
        for w in self.options_frame.winfo_children():
            w.destroy()
        empty = tk.Frame(
            self.options_frame,
            bg=STS_SURFACE,
            padx=14,
            pady=16,
            highlightbackground=STS_BORDER,
            highlightthickness=1,
        )
        empty.pack(fill="x", pady=(0, 4))
        tk.Label(
            empty,
            text=message,
            font=(FONT_UI, 9),
            fg=STS_TEXT_SEC,
            bg=STS_SURFACE,
        ).pack()

    def render_state(self, state: GameState | None) -> None:
        self.live_state = state
        if state is None:
            self._update_status_badge(f"● {self.source_label}", STS_CYAN)
            self.screen_lbl.configure(text="等待进入《杀戮尖塔2》对局")
            self.summary_lbl.configure(text="开局后自动同步真实路线、出牌、抓牌、火堆、商店与事件胜率。")
            self.plan_lbl.configure(text="")
            self.base_wr_lbl.configure(text="--%")
            self._render_empty_card("当前未处于游戏对局中")
            self._resize_to_fit()
            return

        # Determine which screen to display (automatic or user-selected real tab)
        effective_state = state
        if self.view_mode != "auto":
            if self.view_mode == "MAP" and state.map_nodes and state.next_nodes:
                effective_state = replace(state, screen_type=ScreenType.MAP)
            elif self.view_mode == "REST" and state.deck:
                effective_state = replace(state, screen_type=ScreenType.REST)
            elif self.view_mode != state.screen_type.value:
                char_zh = CHARACTER_ZH.get(state.character, state.character)
                self._update_status_badge(f"● {self.source_label}", STS_GREEN)
                self.screen_lbl.configure(text=f"{TAB_NAME_ZH.get(self.view_mode, '')} · {char_zh} A{state.ascension_level}")
                self.summary_lbl.configure(
                    text=f"当前游戏处于【{TAB_NAME_ZH.get(state.screen_type.value, '对局中')}】，切回「自动」即可同步。"
                )
                prof = analyze_deck(state.deck, state.act)
                arch, advice = build_deck_plan(state, prof)
                self.plan_lbl.configure(text=f"构筑[{arch}] · {advice}" if state.deck else "")
                self._render_empty_card(f"当前不在【{TAB_NAME_ZH.get(self.view_mode, '')}】界面，无对应数据")
                self._resize_to_fit()
                return

        result: AnalysisResult = (
            analyze_state_with_ai(effective_state, self.neural_client)
            if (self.use_neural and self.neural_client.available)
            else analyze_state(effective_state)
        )
        char_zh = CHARACTER_ZH.get(effective_state.character, effective_state.character)
        if result.engine_tag:
            self._update_status_badge(f"● {result.engine_tag}", STS_GOLD)
            self.base_wr_caption_lbl.configure(text="SpireNet 胜率")
            self._neural_was_ready = True
        else:
            self._update_status_badge(f"● {self.source_label}", STS_GREEN)
            self.base_wr_caption_lbl.configure(text="基准胜率")
        self.base_wr_lbl.configure(text=f"{result.baseline_winrate_pct:.1f}%")
        self.screen_lbl.configure(text=f"{result.screen_title_zh} · {char_zh} A{effective_state.ascension_level}")
        self.summary_lbl.configure(text=result.summary)
        if effective_state.deck:
            prof = analyze_deck(effective_state.deck, effective_state.act)
            arch, advice = build_deck_plan(effective_state, prof)
            self.plan_lbl.configure(text=f"构筑[{arch}] · {advice}")
        else:
            self.plan_lbl.configure(text="")

        for w in self.options_frame.winfo_children():
            w.destroy()

        if not result.options:
            self._render_empty_card("等待进入战斗、抓牌、地图、商店或事件界面")
        else:
            for opt in result.options[:4]:
                self._render_option_card(opt)

        self._resize_to_fit()

    def _tag_palette(self, tag: str, is_top: bool) -> tuple[str, str]:
        """Return (badge_bg, badge_fg) matching STS2's restrained gold/teal/crimson aesthetic."""
        if is_top or tag in ("AI首选", "最优", "斩杀", "毒杀", "灾厄斩杀", "首选", "最值得买", "推荐", "最优路线"):
            return ("#332c1d", STS_GOLD)
        if tag in ("风险", "偏亏", "偏弱", "慎选", "尽量避开", "禁选"):
            return ("#342024", STS_RED)
        return ("#213340", STS_TEXT_SEC)

    def _render_option_card(self, opt: RecommendationOption) -> None:
        is_top = opt.rank == 1 and (opt.delta_pct > 0 or opt.tag in ("AI首选", "斩杀", "毒杀", "灾厄斩杀", "最优", "首选", "推荐"))
        card_bg = STS_TOP_CARD if is_top else STS_SURFACE
        border_col = STS_TOP_BORDER if is_top else STS_BORDER

        card_w = self.width - 26
        right_reserve = 84
        left_x = 14 if is_top else 12
        pill_w = (self._font_tag.measure(opt.tag) + 10) if opt.tag else 0
        title_x = (left_x + pill_w + 6) if opt.tag else left_x
        avail_title_w = max(80, card_w - right_reserve - title_x)
        avail_body_w = max(100, card_w - right_reserve - left_x)

        # Keep full combo readable: try 10pt -> 9pt -> compact arrows -> 2-line wrap if still long
        raw_title = opt.title
        title_lines: list[str]
        if self._font_title_lg.measure(raw_title) <= avail_title_w:
            title_font = self._font_title_lg
            title_lines = [raw_title]
        elif self._font_title_sm.measure(raw_title) <= avail_title_w:
            title_font = self._font_title_sm
            title_lines = [raw_title]
        else:
            title_font = self._font_title_sm
            compact = raw_title.replace(" → ", "→")
            if title_font.measure(compact) <= avail_title_w:
                title_lines = [compact]
            else:
                # Split cleanly on arrows (or characters) into at most 2 lines so nothing important is hidden
                line1 = ""
                rest = ""
                if "→" in compact:
                    parts = compact.split("→")
                    cur = parts[0]
                    split_idx = 1
                    while split_idx < len(parts):
                        cand = cur + "→" + parts[split_idx]
                        if title_font.measure(cand) <= avail_title_w:
                            cur = cand
                            split_idx += 1
                        else:
                            break
                    line1 = _fit_text_px(cur, title_font, avail_title_w)
                    rest = ("→" + "→".join(parts[split_idx:])) if split_idx < len(parts) else ""
                if not rest:
                    # Fallback char split
                    cut = len(compact)
                    while cut > 1 and title_font.measure(compact[:cut]) > avail_title_w:
                        cut -= 1
                    line1 = compact[:cut]
                    rest = compact[cut:]
                line2 = _fit_text_px(rest, title_font, avail_body_w)
                title_lines = [line1, line2] if line2 else [line1]

        extra_h = 18 if len(title_lines) > 1 else 0
        card_h = 74 + extra_h
        cv = tk.Canvas(
            self.options_frame,
            width=card_w,
            height=card_h,
            bg=STS_BG,
            highlightthickness=0,
            bd=0,
        )
        cv.pack(fill="x", pady=(0, 5))
        _draw_round_rect(cv, 1, 1, card_w - 1, card_h - 1, 8, fill=card_bg, outline=border_col, width=1)

        # Left antique-gold accent bar on the top recommendation
        if is_top:
            cv.create_rectangle(2, 10, 5, card_h - 10, fill=STS_TOP_RIBBON, outline="")

        # Compact inline tag pill
        if opt.tag:
            badge_bg, badge_fg = self._tag_palette(opt.tag, is_top)
            _draw_round_rect(cv, left_x, 9, left_x + pill_w, 26, 4, fill=badge_bg, outline="")
            cv.create_text(
                left_x + pill_w / 2,
                17.5,
                text=opt.tag,
                anchor="center",
                fill=badge_fg,
                font=self._font_tag,
            )

        cv.create_text(
            title_x,
            18,
            text=title_lines[0],
            anchor="w",
            fill=STS_GOLD if is_top else STS_TEXT,
            font=title_font,
        )
        if len(title_lines) > 1:
            cv.create_text(
                left_x,
                36,
                text=title_lines[1],
                anchor="w",
                fill=STS_GOLD if is_top else STS_TEXT,
                font=title_font,
            )

        note = _fit_text_px(opt.reason or opt.subtitle, self._font_body, avail_body_w)
        cv.create_text(
            left_x,
            40 + extra_h,
            text=note,
            anchor="w",
            fill=STS_TEXT_SEC,
            font=self._font_body,
        )

        sub_line = _fit_text_px(opt.subtitle, self._font_body, avail_body_w)
        cv.create_text(
            left_x,
            58 + extra_h,
            text=sub_line,
            anchor="w",
            fill=STS_TEXT_TER,
            font=self._font_body,
        )

        # Right-aligned win-rate delta or SpireNet neural policy confidence
        cy = card_h / 2
        if opt.metric_top:
            top_txt = opt.metric_top
            bot_txt = opt.metric_bottom or f"总 {opt.winrate_pct:.1f}%"
            delta_col = STS_GOLD if is_top else (STS_GREEN if opt.rank == 2 and opt.delta_pct > -1.0 else STS_TEXT_SEC)
        else:
            delta_sign = "+" if opt.delta_pct > 0 else ""
            top_txt = f"{delta_sign}{opt.delta_pct:.1f}%"
            bot_txt = f"总 {opt.winrate_pct:.1f}%"
            delta_col = STS_GREEN if opt.delta_pct > 0 else (STS_RED if opt.delta_pct < 0 else STS_GOLD_SOFT)
        cv.create_text(
            card_w - 12,
            cy - 10,
            text=top_txt,
            anchor="e",
            fill=delta_col,
            font=(FONT_UI, 13, "bold"),
        )
        cv.create_text(
            card_w - 12,
            cy + 12,
            text=bot_txt,
            anchor="e",
            fill=STS_TEXT_TER,
            font=self._font_body,
        )

    def show_setup_guide(self) -> None:
        msg = (
            "本助手已启用【纯实机内存直读 + 官方存档直读】（零假数据、免 Mod）：\n\n"
            "• 默认「自动」模式会实时跟随你当前所在的真实游戏画面\n"
            "• 点「路线」可在任意时刻提前查看当前幕的真实地图规划\n"
            "• 未处于战斗/抓牌/商店/事件界面时，对应标签只会提示当前无数据\n\n"
            "常用快捷键：\n"
            "• F8：开启 / 关闭鼠标穿透（不挡游戏点牌）\n"
            "• F9：收起 / 展开面板\n"
            "• 拖动顶部标题栏可自由移动位置"
        )
        messagebox.showinfo("尖塔2 胜率助手说明", msg, parent=self.root)

    def _tick(self) -> None:
        if is_key_newly_pressed(VK_F8):
            self.toggle_click_through()
        if is_key_newly_pressed(VK_F9):
            self.toggle_collapse()

        latest_status: str | None = None
        while not self.status_queue.empty():
            latest_status = self.status_queue.get_nowait()

        latest: tuple[GameState | None, str] | None = None
        while not self.state_queue.empty():
            latest = self.state_queue.get_nowait()
        if latest is not None:
            st, src = latest
            self.source_label = src
            self.render_state(st)
        elif latest_status is not None and not self.has_mod_live and self.live_state is None:
            self.source_label = latest_status
            self._update_status_badge(f"● {latest_status}", STS_CYAN)

        # Once SpireNet sidecar finishes warming up, refresh current live screen automatically
        if (
            self.use_neural
            and self.neural_client.available
            and not self._neural_was_ready
            and self.live_state is not None
            and self.neural_client._probe_port()
        ):
            self.render_state(self.live_state)

        if not self.user_positioned:
            rect = find_sts_window_rect()
            if rect is not None:
                _left, top, right, _bottom = rect
                sw = self.root.winfo_screenwidth()
                sh = self.root.winfo_screenheight()
                target_x = max(0, min(sw - self.width - 8, right - self.width - 14))
                target_y = max(0, min(sh - 120, top + 54))
                if abs(self.root.winfo_x() - target_x) > 4 or abs(self.root.winfo_y() - target_y) > 4:
                    self.root.geometry(f"+{target_x}+{target_y}")

        self.root.after(150, self._tick)

    def close(self) -> None:
        self.neural_client.stop()
        self.mem_watcher.stop()
        self.poller.stop()
        self.server.stop()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()
