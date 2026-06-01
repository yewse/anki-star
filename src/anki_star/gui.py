from __future__ import annotations

import asyncio
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .config import AppConfig
from .export import export_apkg
from .llm import DeepSeekGateway, OfflineGateway
from .pipeline import GenerationPipeline
from .recheck import recheck_run
from .review import ReviewStore


COLORS = {
    "bg": "#f5f7fb",
    "panel": "#ffffff",
    "panel_alt": "#f0f4fa",
    "header": "#142640",
    "header_muted": "#afc1da",
    "text": "#132238",
    "muted": "#64748b",
    "border": "#dde5ef",
    "accent": "#2563eb",
    "accent_hover": "#1d4ed8",
    "green": "#047857",
    "green_bg": "#e7f7ef",
    "yellow": "#a16207",
    "yellow_bg": "#fff7dc",
    "red": "#b42318",
    "red_bg": "#feeceb",
    "blue_bg": "#eaf2ff",
}


def review_status(card: dict[str, object]) -> str:
    review = card.get("review") or {}
    if not isinstance(review, dict):
        return "pending"
    decision = str(review.get("decision", ""))
    return decision if decision in {"accepted", "rejected", "edited"} else "pending"


def validation_tier(card: dict[str, object]) -> str:
    validation = card.get("validation") or {}
    return str(validation.get("overall", "")) if isinstance(validation, dict) else ""


def is_exportable(card: dict[str, object]) -> bool:
    status = review_status(card)
    return status == "accepted" or (status != "rejected" and validation_tier(card) == "tier_a")


def summarize_cards(cards: list[dict[str, object]]) -> dict[str, int]:
    return {
        "total": len(cards),
        "accepted": sum(review_status(card) == "accepted" for card in cards),
        "rejected": sum(review_status(card) == "rejected" for card in cards),
        "pending": sum(review_status(card) == "pending" for card in cards),
        "exportable": sum(is_exportable(card) for card in cards),
    }


class DesktopController:
    """Coordinate pipeline, review, and export operations for the desktop UI."""

    def __init__(self, runs_dir: Path | None = None) -> None:
        self.use_runs_dir(runs_dir or Path("./runs"))

    def use_runs_dir(self, runs_dir: Path) -> None:
        self.runs_dir = runs_dir.resolve()
        self.store = ReviewStore(self.runs_dir)

    def generate(
        self,
        source: Path,
        provider: str,
        config_path: Path | None = None,
        progress=None,
    ) -> tuple[str, Path]:
        config = AppConfig.from_yaml(config_path)
        gateway = DeepSeekGateway(config) if provider == "deepseek" else OfflineGateway()
        result = asyncio.run(GenerationPipeline(config, gateway, progress=progress).run(source))
        self.use_runs_dir(config.output.runs_dir)
        return result.audit.run_id, result.run_dir or self.runs_dir / result.audit.run_id

    def runs(self) -> list[dict[str, object]]:
        return self.store.list_runs()

    def cards(self, run_id: str) -> list[dict[str, object]]:
        return self.store.cards(run_id)

    def decide(self, run_id: str, card_id: str, decision: str, note: str) -> dict[str, str]:
        return self.store.decide(run_id, card_id, decision, note)

    def export(self, run_id: str, output: Path, deck_name: str) -> int:
        return export_apkg(self.runs_dir / run_id, output, deck_name)

    def recheck(self, run_id: str, config_path: Path | None = None) -> str:
        config = AppConfig.from_yaml(config_path)
        result = recheck_run(self.runs_dir / run_id, config)
        self.use_runs_dir(config.output.runs_dir)
        return result.audit.run_id


class AnkiStarWindow:
    FILTERS = ("全部卡片", "待审核", "已接受", "已拒绝", "可导出", "Tier A", "Tier B", "Tier C", "Tier D")

    def __init__(self, root: tk.Tk, config_path: Path | None = None) -> None:
        self.root = root
        self.root.title("Anki Star | 学习卡片工作台")
        self.root.geometry("1360x860")
        self.root.minsize(1100, 700)
        self.root.configure(bg=COLORS["bg"])
        self.controller = DesktopController()
        self.run_ids: list[str] = []
        self.run_audits: dict[str, dict[str, object]] = {}
        self.card_rows: dict[str, dict[str, object]] = {}
        self.filtered_ids: list[str] = []
        self.running = False

        self.source_var = tk.StringVar()
        self.source_hint_var = tk.StringVar(value="支持 PDF、EPUB、Markdown、TXT 与 HTML")
        self.config_var = tk.StringVar(value=str(config_path) if config_path else "")
        self.config_hint_var = tk.StringVar()
        self.provider_var = tk.StringVar(value="offline")
        self.deck_name_var = tk.StringVar(value="Knowledge Atoms")
        self.run_var = tk.StringVar()
        self.filter_var = tk.StringVar(value=self.FILTERS[0])
        self.search_var = tk.StringVar()
        self.note_var = tk.StringVar()
        self.status_var = tk.StringVar(value="准备就绪。选择一份材料开始生成卡片。")
        self.run_title_var = tk.StringVar(value="尚未选择运行结果")
        self.run_meta_var = tk.StringVar(value="生成卡片后可在这里审核与导出")
        self.total_var = tk.StringVar(value="0")
        self.accepted_var = tk.StringVar(value="0")
        self.pending_var = tk.StringVar(value="0")
        self.coverage_var = tk.StringVar(value="-")
        self.progress_var = tk.StringVar(value="暂无候选卡片")
        self.selected_meta_var = tk.StringVar(value="请选择一张卡片")

        self._configure_styles()
        self._build()
        self._bind_shortcuts()
        self.search_var.trace_add("write", lambda *_args: self.apply_filter())
        if config_path:
            self._apply_config()
        self.refresh_runs()

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=("Microsoft YaHei UI", 10), foreground=COLORS["text"])
        style.configure("App.TFrame", background=COLORS["bg"])
        style.configure("Panel.TFrame", background=COLORS["panel"])
        style.configure("PanelAlt.TFrame", background=COLORS["panel_alt"])
        style.configure("Header.TFrame", background=COLORS["header"])
        style.configure(
            "HeaderTitle.TLabel",
            background=COLORS["header"],
            foreground="#ffffff",
            font=("Microsoft YaHei UI", 20, "bold"),
        )
        style.configure(
            "HeaderSub.TLabel",
            background=COLORS["header"],
            foreground=COLORS["header_muted"],
            font=("Microsoft YaHei UI", 10),
        )
        style.configure(
            "Title.TLabel",
            background=COLORS["panel"],
            foreground=COLORS["text"],
            font=("Microsoft YaHei UI", 12, "bold"),
        )
        style.configure("Body.TLabel", background=COLORS["panel"], foreground=COLORS["text"])
        style.configure("Muted.TLabel", background=COLORS["panel"], foreground=COLORS["muted"])
        style.configure("AltMuted.TLabel", background=COLORS["panel_alt"], foreground=COLORS["muted"])
        style.configure(
            "Metric.TLabel",
            background=COLORS["panel"],
            foreground=COLORS["text"],
            font=("Microsoft YaHei UI", 18, "bold"),
        )
        style.configure(
            "MetricCaption.TLabel",
            background=COLORS["panel"],
            foreground=COLORS["muted"],
            font=("Microsoft YaHei UI", 9),
        )
        style.configure(
            "Primary.TButton",
            background=COLORS["accent"],
            foreground="#ffffff",
            padding=(16, 10),
            font=("Microsoft YaHei UI", 10, "bold"),
            borderwidth=0,
        )
        style.map(
            "Primary.TButton",
            background=[("active", COLORS["accent_hover"]), ("disabled", "#94a3b8")],
            foreground=[("disabled", "#f8fafc")],
        )
        style.configure(
            "Accept.TButton",
            background=COLORS["green"],
            foreground="#ffffff",
            padding=(15, 9),
            font=("Microsoft YaHei UI", 10, "bold"),
            borderwidth=0,
        )
        style.map("Accept.TButton", background=[("active", "#065f46"), ("disabled", "#94a3b8")])
        style.configure(
            "Reject.TButton",
            background="#ffffff",
            foreground=COLORS["red"],
            padding=(15, 9),
            bordercolor="#efc4c0",
        )
        style.map("Reject.TButton", background=[("active", COLORS["red_bg"])])
        style.configure("Secondary.TButton", background="#ffffff", padding=(10, 7))
        style.configure("Mode.TRadiobutton", background=COLORS["panel"], padding=(0, 4))
        style.configure(
            "Card.Treeview",
            background="#ffffff",
            fieldbackground="#ffffff",
            rowheight=42,
            borderwidth=0,
            font=("Microsoft YaHei UI", 10),
        )
        style.configure(
            "Card.Treeview.Heading",
            background=COLORS["panel_alt"],
            foreground=COLORS["muted"],
            font=("Microsoft YaHei UI", 9, "bold"),
            relief="flat",
            padding=(6, 8),
        )
        style.map("Card.Treeview", background=[("selected", COLORS["blue_bg"])], foreground=[("selected", COLORS["text"])])
        style.configure("TEntry", padding=(8, 7), fieldbackground="#ffffff")
        style.configure("TCombobox", padding=(8, 6), fieldbackground="#ffffff")
        style.configure("Horizontal.TProgressbar", troughcolor=COLORS["panel_alt"], background=COLORS["accent"])

    def _build(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)

        header = ttk.Frame(self.root, style="Header.TFrame", padding=(28, 18))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="Anki Star", style="HeaderTitle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(
            header,
            text="把材料转换为可追溯、可审核的记忆卡片",
            style="HeaderSub.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))
        ttk.Label(
            header,
            text="生成  >  审核  >  导出 Anki",
            style="HeaderSub.TLabel",
        ).grid(row=0, column=1, rowspan=2, sticky="e")

        body = ttk.Frame(self.root, style="App.TFrame", padding=16)
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, minsize=340)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        sidebar = ttk.Frame(body, style="App.TFrame")
        sidebar.grid(row=0, column=0, sticky="ns", padx=(0, 14))
        self._build_sidebar(sidebar)

        workspace = ttk.Frame(body, style="Panel.TFrame", padding=18)
        workspace.grid(row=0, column=1, sticky="nsew")
        workspace.columnconfigure(0, weight=1)
        workspace.rowconfigure(3, weight=1)
        self._build_workspace(workspace)

        footer = ttk.Frame(self.root, style="PanelAlt.TFrame", padding=(20, 9))
        footer.grid(row=2, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        ttk.Label(footer, textvariable=self.status_var, style="AltMuted.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(
            footer,
            text="快捷键：Ctrl+Enter 生成  |  Alt+A 接受  |  Alt+R 拒绝  |  Ctrl+E 导出",
            style="AltMuted.TLabel",
        ).grid(row=0, column=1, sticky="e")

    def _build_sidebar(self, parent: ttk.Frame) -> None:
        source = ttk.Frame(parent, style="Panel.TFrame", padding=18, width=340)
        source.grid(row=0, column=0, sticky="ew")
        source.columnconfigure(0, weight=1)
        ttk.Label(source, text="创建新卡片集", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(
            source, text="选择材料与模型，生成后进入审核。", style="Muted.TLabel"
        ).grid(row=1, column=0, sticky="w", pady=(3, 16))

        ttk.Label(source, text="学习材料", style="Body.TLabel").grid(row=2, column=0, sticky="w")
        file_row = ttk.Frame(source, style="Panel.TFrame")
        file_row.grid(row=3, column=0, sticky="ew", pady=(6, 2))
        file_row.columnconfigure(0, weight=1)
        ttk.Entry(file_row, textvariable=self.source_var).grid(row=0, column=0, sticky="ew")
        ttk.Button(file_row, text="浏览", style="Secondary.TButton", command=self.choose_source).grid(
            row=0, column=1, padx=(6, 0)
        )
        ttk.Label(source, textvariable=self.source_hint_var, style="Muted.TLabel", wraplength=295).grid(
            row=4, column=0, sticky="w", pady=(0, 15)
        )

        ttk.Label(source, text="模型模式", style="Body.TLabel").grid(row=5, column=0, sticky="w")
        modes = ttk.Frame(source, style="Panel.TFrame")
        modes.grid(row=6, column=0, sticky="ew", pady=(5, 3))
        ttk.Radiobutton(
            modes, text="DeepSeek 真实生成", value="deepseek", variable=self.provider_var, style="Mode.TRadiobutton"
        ).grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(
            modes, text="离线预览", value="offline", variable=self.provider_var, style="Mode.TRadiobutton"
        ).grid(row=1, column=0, sticky="w")
        ttk.Label(source, text="DeepSeek 使用已配置的 API Key", style="Muted.TLabel").grid(
            row=7, column=0, sticky="w", pady=(0, 15)
        )

        ttk.Label(source, text="配置文件", style="Body.TLabel").grid(row=8, column=0, sticky="w")
        config_row = ttk.Frame(source, style="Panel.TFrame")
        config_row.grid(row=9, column=0, sticky="ew", pady=(6, 2))
        config_row.columnconfigure(0, weight=1)
        ttk.Entry(config_row, textvariable=self.config_var).grid(row=0, column=0, sticky="ew")
        ttk.Button(config_row, text="选择", style="Secondary.TButton", command=self.choose_config).grid(
            row=0, column=1, padx=(6, 0)
        )
        ttk.Label(source, textvariable=self.config_hint_var, style="Muted.TLabel", wraplength=295).grid(
            row=10, column=0, sticky="w", pady=(0, 16)
        )

        self.generate_button = ttk.Button(
            source, text="生成并进入审核", style="Primary.TButton", command=self.generate
        )
        self.generate_button.grid(row=11, column=0, sticky="ew")
        self.progress = ttk.Progressbar(source, mode="indeterminate")
        self.progress.grid(row=12, column=0, sticky="ew", pady=(12, 0))

        history = ttk.Frame(parent, style="Panel.TFrame", padding=18, width=340)
        history.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        history.columnconfigure(0, weight=1)
        ttk.Label(history, text="历史运行", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(history, text="切换已有生成记录继续审核。", style="Muted.TLabel").grid(
            row=1, column=0, sticky="w", pady=(3, 12)
        )
        self.run_box = ttk.Combobox(history, textvariable=self.run_var, state="readonly")
        self.run_box.grid(row=2, column=0, sticky="ew")
        self.run_box.bind("<<ComboboxSelected>>", lambda _event: self.load_cards())
        ttk.Button(history, text="刷新运行列表", style="Secondary.TButton", command=self.refresh_runs).grid(
            row=3, column=0, sticky="ew", pady=(10, 0)
        )
        ttk.Button(
            history,
            text="按当前规则重新校验",
            style="Secondary.TButton",
            command=self.recheck_selected_run,
        ).grid(row=4, column=0, sticky="ew", pady=(8, 0))

        deliver = ttk.Frame(parent, style="Panel.TFrame", padding=18, width=340)
        deliver.grid(row=2, column=0, sticky="ew", pady=(14, 0))
        deliver.columnconfigure(0, weight=1)
        ttk.Label(deliver, text="导出牌组", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(deliver, text="仅导出 Tier A 或你已接受的卡片。", style="Muted.TLabel").grid(
            row=1, column=0, sticky="w", pady=(3, 12)
        )
        ttk.Label(deliver, text="牌组名称", style="Body.TLabel").grid(row=2, column=0, sticky="w")
        ttk.Entry(deliver, textvariable=self.deck_name_var).grid(row=3, column=0, sticky="ew", pady=(6, 12))
        self.export_button = ttk.Button(
            deliver, text="导出为 .apkg", style="Primary.TButton", command=self.export, state="disabled"
        )
        self.export_button.grid(row=4, column=0, sticky="ew")

    def _build_workspace(self, parent: ttk.Frame) -> None:
        heading = ttk.Frame(parent, style="Panel.TFrame")
        heading.grid(row=0, column=0, sticky="ew")
        heading.columnconfigure(0, weight=1)
        ttk.Label(heading, textvariable=self.run_title_var, style="Title.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(heading, textvariable=self.run_meta_var, style="Muted.TLabel").grid(
            row=1, column=0, sticky="w", pady=(3, 0)
        )

        metrics = ttk.Frame(parent, style="Panel.TFrame")
        metrics.grid(row=1, column=0, sticky="ew", pady=(18, 18))
        for column in range(4):
            metrics.columnconfigure(column, weight=1)
        self._metric(metrics, 0, "候选卡片", self.total_var)
        self._metric(metrics, 1, "已接受", self.accepted_var)
        self._metric(metrics, 2, "待审核", self.pending_var)
        self._metric(metrics, 3, "概念覆盖率", self.coverage_var)

        toolbar = ttk.Frame(parent, style="Panel.TFrame")
        toolbar.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        toolbar.columnconfigure(1, weight=1)
        ttk.Label(toolbar, text="卡片审核", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Entry(toolbar, textvariable=self.search_var, width=25).grid(row=0, column=1, sticky="e", padx=(10, 8))
        self.filter_box = ttk.Combobox(
            toolbar, values=self.FILTERS, textvariable=self.filter_var, state="readonly", width=12
        )
        self.filter_box.grid(row=0, column=2, sticky="e")
        self.filter_box.bind("<<ComboboxSelected>>", lambda _event: self.apply_filter())

        panes = ttk.Panedwindow(parent, orient=tk.HORIZONTAL)
        panes.grid(row=3, column=0, sticky="nsew")
        left = ttk.Frame(panes, style="Panel.TFrame", padding=(0, 0, 12, 0))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)
        self.card_tree = ttk.Treeview(
            left, columns=("state", "tier", "front"), show="headings", selectmode="browse", style="Card.Treeview"
        )
        self.card_tree.heading("state", text="状态")
        self.card_tree.heading("tier", text="等级")
        self.card_tree.heading("front", text="问题")
        self.card_tree.column("state", width=64, anchor="center", stretch=False)
        self.card_tree.column("tier", width=56, anchor="center", stretch=False)
        self.card_tree.column("front", width=300)
        self.card_tree.grid(row=0, column=0, sticky="nsew")
        list_scroll = ttk.Scrollbar(left, orient="vertical", command=self.card_tree.yview)
        list_scroll.grid(row=0, column=1, sticky="ns")
        self.card_tree.configure(yscrollcommand=list_scroll.set)
        self.card_tree.tag_configure("accepted", foreground=COLORS["green"], background=COLORS["green_bg"])
        self.card_tree.tag_configure("rejected", foreground=COLORS["red"], background=COLORS["red_bg"])
        self.card_tree.tag_configure("pending", foreground=COLORS["text"])
        self.card_tree.bind("<<TreeviewSelect>>", lambda _event: self.show_card())
        panes.add(left, weight=2)

        detail = ttk.Frame(panes, style="PanelAlt.TFrame", padding=18)
        detail.columnconfigure(0, weight=1)
        detail.rowconfigure(2, weight=1)
        ttk.Label(detail, textvariable=self.selected_meta_var, style="AltMuted.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Separator(detail).grid(row=1, column=0, sticky="ew", pady=(12, 12))
        self.detail = tk.Text(
            detail,
            wrap="word",
            padx=14,
            pady=12,
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            background="#ffffff",
            foreground=COLORS["text"],
            font=("Microsoft YaHei UI", 10),
            state="disabled",
            spacing1=2,
            spacing3=4,
        )
        self.detail.grid(row=2, column=0, sticky="nsew")
        self.detail.tag_configure("question", font=("Microsoft YaHei UI", 15, "bold"), foreground=COLORS["text"])
        self.detail.tag_configure("section", font=("Microsoft YaHei UI", 9, "bold"), foreground=COLORS["muted"])
        self.detail.tag_configure("answer", font=("Microsoft YaHei UI", 11), foreground=COLORS["text"])
        self.detail.tag_configure("evidence", foreground=COLORS["muted"])
        self.detail.tag_configure("good", foreground=COLORS["green"])
        self.detail.tag_configure("warning", foreground=COLORS["yellow"])
        self.detail.tag_configure("bad", foreground=COLORS["red"])

        controls = ttk.Frame(detail, style="PanelAlt.TFrame")
        controls.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        controls.columnconfigure(0, weight=1)
        ttk.Label(controls, textvariable=self.progress_var, style="AltMuted.TLabel").grid(
            row=0, column=0, columnspan=5, sticky="w", pady=(0, 8)
        )
        ttk.Label(controls, text="审核备注（可选）", style="AltMuted.TLabel").grid(
            row=1, column=0, columnspan=5, sticky="w", pady=(0, 5)
        )
        ttk.Entry(controls, textvariable=self.note_var).grid(row=2, column=0, sticky="ew", padx=(0, 8))
        self.previous_button = ttk.Button(controls, text="上一张", command=lambda: self.move_selection(-1))
        self.previous_button.grid(row=2, column=1, padx=(0, 6))
        self.reject_button = ttk.Button(
            controls, text="拒绝", style="Reject.TButton", command=lambda: self.decide("rejected")
        )
        self.reject_button.grid(row=2, column=2, padx=(0, 6))
        self.accept_button = ttk.Button(
            controls, text="接受", style="Accept.TButton", command=lambda: self.decide("accepted")
        )
        self.accept_button.grid(row=2, column=3, padx=(0, 6))
        self.next_button = ttk.Button(controls, text="下一张", command=lambda: self.move_selection(1))
        self.next_button.grid(row=2, column=4)
        panes.add(detail, weight=3)

    def _metric(self, parent: ttk.Frame, column: int, caption: str, value: tk.StringVar) -> None:
        panel = ttk.Frame(parent, style="Panel.TFrame", padding=(14, 8))
        panel.grid(row=0, column=column, sticky="ew", padx=(0 if column == 0 else 6, 0))
        ttk.Label(panel, textvariable=value, style="Metric.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(panel, text=caption, style="MetricCaption.TLabel").grid(row=1, column=0, sticky="w")

    def _bind_shortcuts(self) -> None:
        self.root.bind("<Control-Return>", lambda _event: self.generate())
        self.root.bind("<Control-e>", lambda _event: self.export())
        self.root.bind("<Alt-a>", lambda _event: self.decide("accepted"))
        self.root.bind("<Alt-r>", lambda _event: self.decide("rejected"))

    def choose_source(self) -> None:
        selected = filedialog.askopenfilename(
            title="选择学习材料",
            filetypes=[
                ("支持的文档", "*.pdf *.md *.markdown *.txt *.html *.htm *.epub"),
                ("所有文件", "*.*"),
            ],
        )
        if selected:
            path = Path(selected)
            self.source_var.set(selected)
            self.source_hint_var.set(f"已选择：{path.name}")
            self.status_var.set("材料已选择。请选择模型并开始生成。")

    def choose_config(self) -> None:
        selected = filedialog.askopenfilename(
            title="选择配置文件", filetypes=[("YAML 配置", "*.yaml *.yml"), ("所有文件", "*.*")]
        )
        if selected:
            self.config_var.set(selected)
            if self._apply_config():
                self.refresh_runs()

    def _config_path(self) -> Path | None:
        raw = self.config_var.get().strip()
        return Path(raw) if raw else None

    def _apply_config(self) -> bool:
        try:
            config = AppConfig.from_yaml(self._config_path())
        except Exception as error:
            messagebox.showerror("配置错误", str(error))
            return False
        self.controller.use_runs_dir(config.output.runs_dir)
        self.deck_name_var.set(config.output.deck_name)
        path = self._config_path()
        self.config_hint_var.set(
            f"输出目录：{config.output.runs_dir.name}" if path else "使用默认设置；输出到 runs 目录"
        )
        return True

    def refresh_runs(self, select_id: str | None = None) -> None:
        if not self._apply_config():
            return
        runs = self.controller.runs()
        self.run_ids = [str(item["run_id"]) for item in runs]
        self.run_audits = {str(item["run_id"]): item for item in runs}
        labels = [f'{item["run_id"]}  |  {item["source_file"]}' for item in runs]
        self.run_box["values"] = labels
        if not runs:
            self.run_var.set("")
            self._clear_cards("尚无运行记录。选择一份学习材料开始生成。")
            self._update_metrics([], None)
            return
        chosen = select_id if select_id in self.run_ids else self.run_ids[0]
        self.run_box.current(self.run_ids.index(chosen))
        self.load_cards()

    def selected_run_id(self) -> str | None:
        index = self.run_box.current()
        return self.run_ids[index] if 0 <= index < len(self.run_ids) else None

    def load_cards(self, select_card: str | None = None) -> None:
        run_id = self.selected_run_id()
        if not run_id:
            return
        cards = self.controller.cards(run_id)
        audit = self.run_audits.get(run_id, {})
        self.card_rows = {str(card["card_id"]): card for card in cards}
        self.run_title_var.set(str(audit.get("source_file", "当前运行")))
        analysis_mode = "全文处理" if audit.get("analysis_mode") == "full_document" else "分块分析"
        volumes = audit.get("analysis_volumes", 1)
        refined = audit.get("refined_volumes", 0)
        saturated = audit.get("saturated_volumes", 0)
        skipped = len(audit.get("response_issues", [])) if isinstance(audit.get("response_issues", []), list) else 0
        cache_hits = audit.get("model_cache_hits", 0)
        grounded = audit.get("atoms_grounded", 0)
        extracted = audit.get("atoms_extracted", 0)
        refinement = f"  |  细化 {refined} 块" if refined else ""
        saturation = f"  |  仍饱和 {saturated} 块" if saturated else ""
        response_warning = f"  |  跳过异常项 {skipped}" if skipped else ""
        cached = f"  |  复用缓存 {cache_hits}" if cache_hits else ""
        self.run_meta_var.set(
            f"{run_id}  |  {analysis_mode} {volumes} 块  |  {audit.get('total_spans', 0)} 个文本块  |  "
            f"溯源原子 {grounded}/{extracted}{refinement}{saturation}{response_warning}{cached}"
        )
        self._update_metrics(cards, audit)
        self.apply_filter(select_card=select_card)

    def _update_metrics(self, cards: list[dict[str, object]], audit: dict[str, object] | None) -> None:
        stats = summarize_cards(cards)
        self.total_var.set(str(stats["total"]))
        self.accepted_var.set(str(stats["accepted"]))
        self.pending_var.set(str(stats["pending"]))
        coverage = (audit or {}).get("coverage") if audit else None
        rate = coverage.get("coverage_rate") if isinstance(coverage, dict) else None
        self.coverage_var.set(f"{float(rate):.0%}" if isinstance(rate, (float, int)) else "-")
        self.progress_var.set(
            f"审核进度：{stats['accepted'] + stats['rejected']} / {stats['total']}  |  "
            f"可导出 {stats['exportable']} 张"
            if cards
            else "暂无候选卡片"
        )
        state = "normal" if stats["exportable"] > 0 and not self.running else "disabled"
        self.export_button.configure(state=state)

    def apply_filter(self, select_card: str | None = None) -> None:
        for item in self.card_tree.get_children():
            self.card_tree.delete(item)
        keyword = self.search_var.get().strip().casefold()
        selected_filter = self.filter_var.get()
        self.filtered_ids = []
        for card_id, card in self.card_rows.items():
            state = review_status(card)
            tier = validation_tier(card)
            front = str(card.get("front", ""))
            if keyword and keyword not in front.casefold():
                continue
            if selected_filter == "待审核" and state != "pending":
                continue
            if selected_filter == "已接受" and state != "accepted":
                continue
            if selected_filter == "已拒绝" and state != "rejected":
                continue
            if selected_filter == "可导出" and not is_exportable(card):
                continue
            if selected_filter.startswith("Tier ") and tier != f"tier_{selected_filter[-1].lower()}":
                continue
            label = {"accepted": "接受", "rejected": "拒绝", "edited": "编辑", "pending": "待审"}[state]
            tier_label = tier.replace("tier_", "").upper() or "-"
            self.card_tree.insert("", "end", iid=card_id, values=(label, tier_label, front), tags=(state,))
            self.filtered_ids.append(card_id)
        if not self.filtered_ids:
            self.selected_meta_var.set("当前筛选下没有卡片")
            self._write_empty_detail("尝试切换筛选条件或清除搜索内容。")
            self._set_review_actions(False)
            return
        chosen = select_card if select_card in self.filtered_ids else self.filtered_ids[0]
        self.card_tree.selection_set(chosen)
        self.card_tree.focus(chosen)
        self.show_card()

    def _clear_cards(self, empty_message: str) -> None:
        self.card_rows = {}
        self.filtered_ids = []
        self.run_title_var.set("尚未选择运行结果")
        self.run_meta_var.set("生成卡片后可在这里审核与导出")
        for item in self.card_tree.get_children():
            self.card_tree.delete(item)
        self._write_empty_detail(empty_message)
        self._set_review_actions(False)

    def show_card(self) -> None:
        selection = self.card_tree.selection()
        if not selection:
            return
        card_id = selection[0]
        card = self.card_rows[card_id]
        validation = card.get("validation") or {}
        review = card.get("review") or {}
        state = review_status(card)
        tier = validation_tier(card).replace("tier_", "").upper() or "-"
        quality = validation.get("quality_score", "-") if isinstance(validation, dict) else "-"
        groundedness = validation.get("groundedness", "-") if isinstance(validation, dict) else "-"
        position = self.filtered_ids.index(card_id) + 1 if card_id in self.filtered_ids else 0
        self.selected_meta_var.set(
            f"第 {position} / {len(self.filtered_ids)} 张  |  Tier {tier}  |  "
            f"状态：{ {'accepted': '已接受', 'rejected': '已拒绝', 'pending': '待审核', 'edited': '已编辑'}[state] }"
        )
        self.note_var.set(str(review.get("note", "")) if isinstance(review, dict) else "")
        self.detail.configure(state="normal")
        self.detail.delete("1.0", tk.END)
        self.detail.insert(tk.END, f'{card["front"]}\n\n', "question")
        self._insert_section("核心答案", str(card["back"]["core_answer"]), "answer")
        analogy = str(card["back"].get("analogy", ""))
        if analogy:
            self._insert_section("教学辅助", analogy, "answer")
        boundary = str(card["back"].get("boundary", ""))
        if boundary:
            self._insert_section("边界说明", boundary, "answer")
        tier_tag = "good" if tier == "A" else ("warning" if tier in {"B", "C"} else "bad")
        self.detail.insert(tk.END, "质量检查\n", "section")
        self.detail.insert(tk.END, f"Tier {tier}   质量分 {quality}   溯源 {groundedness}\n\n", tier_tag)
        issues = validation.get("issues", []) if isinstance(validation, dict) else []
        if issues:
            self.detail.insert(tk.END, "需要留意\n", "section")
            for issue in issues:
                self.detail.insert(tk.END, f"- {issue}\n", "bad")
            self.detail.insert(tk.END, "\n")
        quotes = card.get("source_quotes", [])
        if quotes:
            self.detail.insert(tk.END, "来源证据\n", "section")
            for quote in quotes:
                self.detail.insert(tk.END, f'{quote["span_id"]}\n{quote["text"]}\n\n', "evidence")
        self.detail.configure(state="disabled")
        self._set_review_actions(True)

    def _insert_section(self, title: str, value: str, content_tag: str) -> None:
        self.detail.insert(tk.END, f"{title}\n", "section")
        self.detail.insert(tk.END, f"{value}\n\n", content_tag)

    def _write_empty_detail(self, message: str) -> None:
        self.detail.configure(state="normal")
        self.detail.delete("1.0", tk.END)
        self.detail.insert(tk.END, "卡片预览\n\n", "question")
        self.detail.insert(tk.END, message, "evidence")
        self.detail.configure(state="disabled")

    def _set_review_actions(self, available: bool) -> None:
        state = "normal" if available and not self.running else "disabled"
        self.accept_button.configure(state=state)
        self.reject_button.configure(state=state)
        self.previous_button.configure(state=state)
        self.next_button.configure(state=state)

    def move_selection(self, offset: int) -> None:
        selection = self.card_tree.selection()
        if not selection or not self.filtered_ids:
            return
        current = self.filtered_ids.index(selection[0])
        target = max(0, min(current + offset, len(self.filtered_ids) - 1))
        card_id = self.filtered_ids[target]
        self.card_tree.selection_set(card_id)
        self.card_tree.focus(card_id)
        self.card_tree.see(card_id)
        self.show_card()

    def generate(self) -> None:
        if self.running:
            return
        source = Path(self.source_var.get().strip())
        if not source.is_file():
            messagebox.showwarning("缺少材料", "请先选择一份可读取的学习材料。")
            return
        if not self._apply_config():
            return
        self._busy(True, f"正在分析 {source.name} 并生成卡片，请稍候...")
        thread = threading.Thread(
            target=self._generate_worker,
            args=(source, self.provider_var.get(), self._config_path()),
            daemon=True,
        )
        thread.start()

    def _generate_worker(self, source: Path, provider: str, config_path: Path | None) -> None:
        try:
            run_id, run_dir = self.controller.generate(
                source, provider, config_path, progress=self._post_progress
            )
        except Exception as error:
            message = str(error)
            self.root.after(0, lambda: self._generation_failed(message))
            return
        self.root.after(0, lambda: self._generation_finished(run_id, run_dir))

    def _post_progress(self, message: str) -> None:
        self.root.after(0, lambda: self.status_var.set(message))

    def _generation_failed(self, error: str) -> None:
        self._busy(False, "生成失败。请查看提示并调整材料或配置。")
        messagebox.showerror("生成失败", error[:1200])

    def _generation_finished(self, run_id: str, run_dir: Path) -> None:
        self._busy(False, f"生成完成，结果已保存至 {run_dir.name}。")
        self.filter_var.set(self.FILTERS[0])
        self.search_var.set("")
        self.refresh_runs(select_id=run_id)

    def _busy(self, running: bool, status: str) -> None:
        self.running = running
        self.generate_button.configure(state="disabled" if running else "normal")
        if running:
            self.progress.start(12)
            self._set_review_actions(False)
            self.export_button.configure(state="disabled")
        else:
            self.progress.stop()
            self._set_review_actions(bool(self.card_tree.selection()))
            audit = self.run_audits.get(self.selected_run_id() or "")
            self._update_metrics(list(self.card_rows.values()), audit)
        self.status_var.set(status)

    def decide(self, decision: str) -> None:
        if self.running:
            return
        run_id = self.selected_run_id()
        selection = self.card_tree.selection()
        if not run_id or not selection:
            messagebox.showinfo("选择卡片", "请先选择一张卡片。")
            return
        card_id = selection[0]
        self.controller.decide(run_id, card_id, decision, self.note_var.get().strip())
        action = "接受" if decision == "accepted" else "拒绝"
        self.status_var.set(f"已{action}当前卡片，审核记录已保存。")
        self.load_cards(select_card=card_id)
        if self.filter_var.get() in {"待审核", "已接受", "已拒绝"}:
            self.apply_filter()

    def recheck_selected_run(self) -> None:
        run_id = self.selected_run_id()
        if not run_id:
            messagebox.showinfo("没有运行结果", "请先选择一个运行记录。")
            return
        new_run_id = self.controller.recheck(run_id, self._config_path())
        self.status_var.set("已按当前质量规则重新校验，不产生模型调用。")
        self.refresh_runs(select_id=new_run_id)

    def export(self) -> None:
        if self.running:
            return
        run_id = self.selected_run_id()
        if not run_id:
            messagebox.showinfo("没有运行结果", "请先生成或选择一个运行记录。")
            return
        if summarize_cards(list(self.card_rows.values()))["exportable"] == 0:
            messagebox.showinfo("尚不可导出", "请先接受至少一张候选卡片。")
            return
        target = filedialog.asksaveasfilename(
            title="导出 Anki 牌组",
            defaultextension=".apkg",
            initialfile=f"{self.deck_name_var.get().strip() or run_id}.apkg",
            filetypes=[("Anki Package", "*.apkg")],
        )
        if not target:
            return
        count = self.controller.export(run_id, Path(target), self.deck_name_var.get().strip())
        self.status_var.set(f"导出完成：{count} 张卡片已写入 {Path(target).name}。")
        messagebox.showinfo("导出完成", f"已导出 {count} 张卡片。\n{target}")


def launch(config_path: Path | None = None) -> None:
    root = tk.Tk()
    AnkiStarWindow(root, config_path=config_path)
    root.mainloop()
