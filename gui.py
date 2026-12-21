"""Графическое приложение «Сортёр загрузок» (Tkinter, без внешних зависимостей).

Современная оболочка над CLI-ядром: сайдбар-навигация, карточки статистики,
живой лог, таблица истории с откатом, графики и редактор настроек.

Запуск: ``pythonw gui.py`` (без консоли) или ``python gui.py``.
Аргументы: ``[config.yaml] [--tab monitor|history|stats|settings]``.
"""

from __future__ import annotations

import csv
import ctypes
import logging
import os
import queue
import shutil
import sys
import threading
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk

import yaml

from config import Config, ConfigError, load_config
from history import History, MoveRecord
from watcher import DownloadsWatcher, sort_existing

APP_TITLE = "GRUSORT"
APP_VERSION = "2.0"

# В собранном exe (PyInstaller) __file__ указывает во временную папку распаковки,
# поэтому рабочие файлы ищутся рядом с самим exe, а ресурсы — в бандле.
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
else:
    BASE_DIR = Path(__file__).resolve().parent
    BUNDLE_DIR = BASE_DIR

RUNTIME_DIR = BASE_DIR / ".runtime"
HISTORY_ROWS = 1000
LOG_MAX_LINES = 3000
LOG_QUEUE_LIMIT = 5000

PAGE = "#f5f6fb"
CARD = "#ffffff"
BORDER = "#e6e9f2"
TEXT = "#111827"
MUTED = "#6b7280"
ACCENT = "#4f46e5"
ACCENT_HOVER = "#4338ca"
ACCENT_SOFT = "#eef0ff"
GREEN = "#16a34a"
GREEN_HOVER = "#15803d"
RED = "#e11d48"
RED_HOVER = "#be123c"
AMBER = "#d97706"
SIDEBAR = "#0f1524"
SIDEBAR_HOVER = "#1a2334"
SIDEBAR_ACTIVE = "#1d2740"
SIDEBAR_TEXT = "#a9b4c7"
SIDEBAR_TEXT_ACTIVE = "#ffffff"
LOG_BG = "#0b1220"

FAMILY = "Segoe UI" if sys.platform == "win32" else "Helvetica"
MONO = "Consolas" if sys.platform == "win32" else "Menlo"

LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(message)s"

#: Палитра для диаграмм.
PALETTE = ["#4f46e5", "#6366f1", "#818cf8", "#0ea5e9", "#22c55e", "#f59e0b", "#e11d48"]

#: Мягкие фоны под цвет акцента (бейджи карточек).
SOFT_COLORS = {
    ACCENT: "#eef0ff",
    "#0ea5e9": "#e6f5fd",
    GREEN: "#e8f6ee",
    RED: "#fdeef2",
    AMBER: "#fdf3e3",
}


def _short_path(path: Path) -> str:
    """Короткое представление пути для сайдбара: «…\\родитель\\папка»."""
    parts = path.parts
    if len(parts) <= 2:
        return str(path)
    return "…\\" + "\\".join(parts[-2:])


def _soft_color(color: str) -> str:
    """Мягкий фон для акцентного цвета."""
    return SOFT_COLORS.get(color, "#eef0ff")

PAGES: tuple[tuple[str, str, str], ...] = (
    ("monitor", "Монитор", "Что происходит прямо сейчас"),
    ("history", "История", "Перемещения и откат"),
    ("stats", "Статистика", "Сводка по категориям и дням"),
    ("settings", "Настройки", "Правила, папки и файлы"),
)


# --------------------------------------------------------------------------- утилиты
def _enable_dpi_awareness() -> None:
    """Чёткие шрифты на HiDPI-экранах Windows."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _pid_alive(pid: int) -> bool:
    """Жив ли процесс с таким PID (без сторонних библиотек)."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _terminate_pid(pid: int) -> bool:
    """Завершить процесс по PID."""
    if sys.platform == "win32":
        handle = ctypes.windll.kernel32.OpenProcess(0x0001, False, pid)
        if not handle:
            return False
        ctypes.windll.kernel32.TerminateProcess(handle, 0)
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 15)
    except OSError:
        return False
    return True


def _open_path(path: Path) -> None:
    """Открыть папку или файл средствами ОС."""
    target = str(path)
    if sys.platform == "win32":
        os.startfile(target)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        os.system(f'open "{target}"')
    else:
        os.system(f'xdg-open "{target}"')


def _startup_shortcut() -> Path | None:
    """Путь ярлыка автозапуска (только Windows)."""
    appdata = os.getenv("APPDATA")
    if sys.platform != "win32" or not appdata:
        return None
    return (
        Path(appdata)
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
        / "GRUSORT.vbs"
    )


def _rounded_points(x1: float, y1: float, x2: float, y2: float, radius: float) -> list[float]:
    """Точки для сглаженного прямоугольника со скруглёнными углами."""
    r = min(radius, (x2 - x1) / 2, (y2 - y1) / 2)
    return [
        x1 + r, y1, x2 - r, y1, x2, y1,
        x2, y1 + r, x2, y2 - r, x2, y2,
        x2 - r, y2, x1 + r, y2, x1, y2,
        x1, y2 - r, x1, y1 + r, x1, y1,
    ]


class _QueueHandler(logging.Handler):
    """Складывает записи лога в очередь, которую читает Tk-поток."""

    def __init__(self, sink: "queue.Queue[logging.LogRecord]") -> None:
        super().__init__()
        self._sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._sink.put_nowait(record)
        except queue.Full:
            pass


# ---------------------------------------------------------------------- виджеты
class Card(tk.Canvas):
    """Белая карточка со скруглёнными углами; содержимое кладётся в ``body``."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        padding: int = 18,
        radius: int = 16,
        fill: str = CARD,
        border: str = BORDER,
        canvas_bg: str = PAGE,
        fit_height: bool = False,
        **kwargs,
    ) -> None:
        super().__init__(master, bg=canvas_bg, highlightthickness=0, bd=0, **kwargs)
        self._radius = radius
        self._padding = padding
        self._fill = fill
        self._border = border
        self._fit_height = fit_height
        self.body = tk.Frame(self, bg=fill)
        self._window = self.create_window(padding, padding, anchor="nw", window=self.body)
        self.bind("<Configure>", self._on_configure)
        if fit_height:
            # Карточка без вертикального растяжения подгоняет высоту под содержимое.
            self.body.bind("<Configure>", self._sync_height)

    def _sync_height(self, _event: "tk.Event") -> None:
        if not self._fit_height:
            return
        needed = self.body.winfo_reqheight() + 2 * self._padding
        if abs(int(self.cget("height")) - needed) > 1:
            self.configure(height=needed)

    def _on_configure(self, event: "tk.Event") -> None:
        width, height = event.width, event.height
        self.delete("card")
        self.delete("shadow")
        self.create_polygon(
            _rounded_points(3, 5, width - 3, height - 1, self._radius),
            smooth=True, splinesteps=24, fill="#e7eaf4", outline="", tags="shadow",
        )
        self.create_polygon(
            _rounded_points(1, 1, width - 2, height - 4, self._radius),
            smooth=True, splinesteps=24, fill=self._fill,
            outline=self._border, width=1, tags="card",
        )
        self.itemconfigure(
            self._window,
            width=max(width - 2 * self._padding, 20),
            height=max(height - 2 * self._padding - 4, 18),
        )
        self.tag_raise(self._window)


class PillButton(tk.Canvas):
    """Кнопка-«таблетка» на Canvas: скругление, hover, disabled."""

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        command=None,
        *,
        bg: str = ACCENT,
        fg: str = "#ffffff",
        hover: str | None = None,
        disabled_bg: str = "#e5e7eb",
        disabled_fg: str = "#9ca3af",
        outline: str = "",
        font_size: int = 10,
        bold: bool = True,
        padx: int = 16,
        pady: int = 7,
        radius: int = 10,
        parent_bg: str = PAGE,
        width: int | None = None,
        height: int | None = None,
    ) -> None:
        self._font = tkfont.Font(family=FAMILY, size=font_size, weight="bold" if bold else "normal")
        own_width = width or self._font.measure(text) + padx * 2
        own_height = height or self._font.metrics("linespace") + pady * 2
        super().__init__(
            master, width=own_width, height=own_height, bg=parent_bg,
            highlightthickness=0, bd=0, cursor="hand2",
        )
        self._text = text
        self._command = command
        self._bg = bg
        self._fg = fg
        self._hover = hover or bg
        self._disabled_bg = disabled_bg
        self._disabled_fg = disabled_fg
        self._enabled = True
        self._width = own_width
        self._height = own_height
        self._shape = self.create_polygon(
            _rounded_points(0.5, 0.5, own_width - 0.5, own_height - 0.5, radius),
            smooth=True, splinesteps=20, fill=bg, outline=outline, width=1,
        )
        self._label = self.create_text(
            own_width / 2, own_height / 2 + 1, text=text, fill=fg, font=self._font,
        )
        self._radius = radius
        self.bind("<Button-1>", self._on_click)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Configure>", self._on_resize)

    def _on_resize(self, event: "tk.Event") -> None:
        """Кнопка может растягиваться (fill='x') — перерисовываем скругление."""
        if event.width == self._width and event.height == self._height:
            return
        self._width, self._height = event.width, event.height
        self.coords(
            self._shape,
            *_rounded_points(0.5, 0.5, event.width - 0.5, event.height - 0.5, self._radius),
        )
        self.coords(self._label, event.width / 2, event.height / 2 + 1)

    # ------------------------------------------------------------------ состояние
    def _on_click(self, _event: "tk.Event") -> None:
        if self._enabled and self._command is not None:
            self._command()

    def _on_enter(self, _event: "tk.Event") -> None:
        if self._enabled:
            self.itemconfigure(self._shape, fill=self._hover)

    def _on_leave(self, _event: "tk.Event") -> None:
        if self._enabled:
            self.itemconfigure(self._shape, fill=self._bg)

    def set_enabled(self, enabled: bool) -> None:
        """Включить/выключить кнопку."""
        self._enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        self.itemconfigure(self._shape, fill=self._bg if enabled else self._disabled_bg)
        self.itemconfigure(self._label, fill=self._fg if enabled else self._disabled_fg)

    def set_text(self, text: str) -> None:
        """Поменять надпись (ширина кнопки сохраняется)."""
        self._text = text
        self.itemconfigure(self._label, text=text)

    def set_palette(self, bg: str, hover: str) -> None:
        """Сменить цвет кнопки (например, Старт → Стоп)."""
        self._bg = bg
        self._hover = hover
        if self._enabled:
            self.itemconfigure(self._shape, fill=bg)


class Switch(tk.Canvas):
    """Переключатель-тумблер, связанный с BooleanVar."""

    def __init__(
        self,
        master: tk.Misc,
        variable: tk.BooleanVar,
        *,
        command=None,
        on_color: str = ACCENT,
        off_color: str = "#cbd5e1",
        parent_bg: str = PAGE,
        width: int = 46,
        height: int = 26,
    ) -> None:
        super().__init__(master, width=width, height=height, bg=parent_bg, highlightthickness=0, bd=0, cursor="hand2")
        self._var = variable
        self._command = command
        self._on = on_color
        self._off = off_color
        self._sw = width
        self._sh = height
        self._track = self.create_polygon(
            _rounded_points(0.5, 0.5, width - 0.5, height - 0.5, height / 2),
            smooth=True, splinesteps=20, fill=off_color, outline="",
        )
        self._knob = self.create_oval(3, 3, height - 3, height - 3, fill="#ffffff", outline="")
        self.bind("<Button-1>", self._toggle)
        self._var.trace_add("write", lambda *_: self._paint())
        self._paint()

    def _paint(self) -> None:
        on = bool(self._var.get())
        self.itemconfigure(self._track, fill=self._on if on else self._off)
        if on:
            self.coords(self._knob, self._sw - self._sh + 3, 3, self._sw - 3, self._sh - 3)
        else:
            self.coords(self._knob, 3, 3, self._sh - 3, self._sh - 3)

    def _toggle(self, _event: "tk.Event") -> None:
        self._var.set(not self._var.get())
        if self._command is not None:
            self._command()


class Segmented(tk.Canvas):
    """Сегментированный переключатель (как в macOS/вебе) для фильтров."""

    def __init__(
        self,
        master: tk.Misc,
        options: list[str],
        variable: tk.StringVar,
        *,
        command=None,
        parent_bg: str = PAGE,
        segment_width: int = 96,
        height: int = 32,
    ) -> None:
        self._labels = options
        self._var = variable
        self._command = command
        self._seg = segment_width
        self._h = height
        super().__init__(
            master, width=segment_width * len(options) + 8, height=height,
            bg=parent_bg, highlightthickness=0, bd=0, cursor="hand2",
        )
        self._font = tkfont.Font(family=FAMILY, size=9, weight="bold")
        self.create_polygon(
            _rounded_points(0.5, 0.5, segment_width * len(options) + 7.5, height - 0.5, height / 2),
            smooth=True, splinesteps=20, fill="#eceef7", outline="",
        )
        self.bind("<Button-1>", self._on_click)
        self._var.trace_add("write", lambda *_: self._paint())
        self._paint()

    def _paint(self) -> None:
        self.delete("seg")
        active = self._var.get()
        for index, option in enumerate(self._labels):
            x0 = 4 + index * self._seg
            x1 = x0 + self._seg
            if option == active:
                self.create_polygon(
                    _rounded_points(x0, 4, x1, self._h - 4, (self._h - 8) / 2),
                    smooth=True, splinesteps=18, fill="#ffffff", outline=BORDER,
                    width=1, tags="seg",
                )
            self.create_text(
                (x0 + x1) / 2, self._h / 2 + 1, text=option, tags="seg",
                fill=TEXT if option == active else MUTED, font=self._font,
            )

    def _on_click(self, event: "tk.Event") -> None:
        index = int(max(0, min(len(self._labels) - 1, (event.x - 4) // self._seg)))
        self._var.set(self._options[index])
        if self._command is not None:
            self._command()


class NavItem(tk.Canvas):
    """Пункт бокового меню: скруглённая подсветка, иконка и подпись."""

    GLYPH_COLOR = "#8b97ad"

    def __init__(self, master: tk.Misc, text: str, kind: str, command) -> None:
        super().__init__(
            master, width=208, height=42, bg=SIDEBAR, highlightthickness=0, bd=0, cursor="hand2",
        )
        self._command = command
        self._active = False
        self._hover = False
        self._shape = self.create_polygon(
            _rounded_points(1, 1, 207, 41, 11), smooth=True, splinesteps=18,
            fill=SIDEBAR, outline="",
        )
        self._glyph = self._draw_glyph(kind)
        self._label = self.create_text(
            46, 22, text=text, anchor="w", fill=SIDEBAR_TEXT, font=(FAMILY, 10),
        )
        self._canvas_width = 208
        self.bind("<Button-1>", lambda _event: self._command())
        self.bind("<Enter>", lambda _event: self._set_hover(True))
        self.bind("<Leave>", lambda _event: self._set_hover(False))
        self.bind("<Configure>", self._on_resize)

    def _on_resize(self, event: "tk.Event") -> None:
        if event.width == self._canvas_width:
            return
        self._canvas_width = event.width
        self.coords(self._shape, *_rounded_points(1, 1, event.width - 1, 41, 11))

    def _draw_glyph(self, kind: str) -> list[int]:
        color = self.GLYPH_COLOR
        items: list[int] = []
        if kind == "monitor":
            items.append(self.create_oval(15, 12, 31, 28, outline=color, width=2))
            items.append(self.create_oval(20.5, 17.5, 25.5, 22.5, fill=color, outline=""))
        elif kind == "history":
            for y in (14, 21, 28):
                items.append(self.create_line(15, y, 31, y, fill=color, width=2))
        elif kind == "stats":
            items.append(self.create_line(16, 30, 16, 21, fill=color, width=4))
            items.append(self.create_line(23, 30, 23, 12, fill=color, width=4))
            items.append(self.create_line(30, 30, 30, 25, fill=color, width=4))
        else:
            for y, knob in ((16, 25), (25, 18)):
                items.append(self.create_line(14, y, 32, y, fill=color, width=2))
                items.append(self.create_oval(knob - 3, y - 3, knob + 3, y + 3, fill=color, outline=""))
        return items

    def set_active(self, active: bool) -> None:
        self._active = active
        self._paint()

    def _set_hover(self, hover: bool) -> None:
        self._hover = hover
        self._paint()

    def _paint(self) -> None:
        if self._active:
            self.itemconfigure(self._shape, fill=SIDEBAR_ACTIVE)
            color, text_color, weight = "#ffffff", SIDEBAR_TEXT_ACTIVE, "bold"
        elif self._hover:
            self.itemconfigure(self._shape, fill=SIDEBAR_HOVER)
            color, text_color, weight = "#c7d2e5", "#e5e9f2", "normal"
        else:
            self.itemconfigure(self._shape, fill=SIDEBAR)
            color, text_color, weight = self.GLYPH_COLOR, SIDEBAR_TEXT, "normal"
        for item in self._glyph:
            self.itemconfigure(item, fill=color)
            try:
                self.itemconfigure(item, outline=color)
            except tk.TclError:
                pass
        self.itemconfigure(self._label, fill=text_color, font=(FAMILY, 10, weight))


class StatusPill(tk.Canvas):
    """Индикатор состояния с цветной точкой."""

    def __init__(self, master: tk.Misc, *, parent_bg: str = PAGE) -> None:
        super().__init__(master, width=150, height=30, bg=parent_bg, highlightthickness=0, bd=0)
        self._font = tkfont.Font(family=FAMILY, size=9, weight="bold")
        self._shape = self.create_polygon(
            _rounded_points(0.5, 0.5, 149.5, 29.5, 15), smooth=True, splinesteps=20,
            fill="#eef0f7", outline="",
        )
        self._dot = self.create_oval(14, 11, 22, 19, fill=MUTED, outline="")
        self._label = self.create_text(30, 15, anchor="w", text="Остановлен", fill=MUTED, font=self._font)

    def set_state(self, text: str, color: str, soft: str) -> None:
        """Показать состояние: текст, цвет точки и фон плашки."""
        self.itemconfigure(self._shape, fill=soft)
        self.itemconfigure(self._dot, fill=color)
        self.itemconfigure(self._label, text=text, fill=color)


# ---------------------------------------------------------------------- приложение
class SorterApp(tk.Tk):
    """Главное окно."""

    #: Имена страниц для --tab
    TAB_INDEX = {"monitor": 0, "history": 1, "stats": 2, "settings": 3}

    def __init__(self, config_path: Path) -> None:
        super().__init__()
        self._config_path = config_path
        self.settings: Config = load_config(config_path)
        self.history = History(self.settings.history_db)
        self.watcher: DownloadsWatcher | None = None
        self._session_start = self.history.count_moves()
        self._busy = False
        self._page = "monitor"
        self._categories: dict[str, list[str]] = {
            name: list(exts) for name, exts in self.settings.categories.items()
        }
        self._history_rows: dict[str, MoveRecord] = {}
        self._cat_data: list[tuple[str, int]] = []
        self._day_data: list[tuple[str, int]] = []

        self._log_queue: "queue.Queue[logging.LogRecord]" = queue.Queue(LOG_QUEUE_LIMIT)
        self._sort_results: "queue.Queue[tuple[str, bool]]" = queue.Queue()
        self._log_formatter = logging.Formatter(LOG_FORMAT, "%H:%M:%S")

        self.title(f"{APP_TITLE} — сортёр загрузок")
        self.minsize(1000, 660)
        self.configure(bg=PAGE)

        self._setup_logging()
        self._build_style()
        self._build_shell()
        self._build_monitor_page()
        self._build_history_page()
        self._build_stats_page()
        self._build_settings_page()
        self._load_settings_form()
        self._refresh_history()
        self._refresh_stats()
        self._update_cards()
        self._show_page("monitor")
        self._place_window()

        self.bind_all("<Control-Tab>", lambda _event: self._cycle_page(1))
        self.bind_all("<Control-Shift-Tab>", lambda _event: self._cycle_page(-1))
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.after(200, self._drain_log_queue)
        self.after(1000, self._tick)
        logging.getLogger("sorter.gui").info("Приложение запущено. Папка: %s", self.settings.watch_dir)
        self.after(600, self._check_external_daemon)
        self.after(900, self._autostart_watcher)

    # ------------------------------------------------------------------ логирование
    def _setup_logging(self) -> None:
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        for handler in list(root.handlers):
            root.removeHandler(handler)
            handler.close()
        root.addHandler(_QueueHandler(self._log_queue))
        if self.settings.log_file is not None:
            try:
                self.settings.log_file.parent.mkdir(parents=True, exist_ok=True)
                file_handler = logging.FileHandler(self.settings.log_file, encoding="utf-8")
            except OSError:
                logging.getLogger("sorter.gui").warning(
                    "Не удалось открыть лог-файл %s", self.settings.log_file
                )
            else:
                file_handler.setFormatter(logging.Formatter(LOG_FORMAT))
                root.addHandler(file_handler)

    def _drain_log_queue(self) -> None:
        try:
            self.log_text.configure(state="normal")
            while True:
                record = self._log_queue.get_nowait()
                self.log_text.insert("end", self._log_formatter.format(record) + "\n", record.levelname)
                if self._autoscroll.get():
                    self.log_text.see("end")
        except queue.Empty:
            pass
        finally:
            total = int(self.log_text.index("end-1c").split(".")[0])
            if total > LOG_MAX_LINES:
                self.log_text.delete("1.0", f"{total - LOG_MAX_LINES + 1}.0")
            self.log_text.configure(state="disabled")
        self.after(200, self._drain_log_queue)

    # --------------------------------------------------------------------- оформление
    def _build_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", background=PAGE, foreground=TEXT, font=(FAMILY, 10))
        style.configure("TFrame", background=PAGE)
        style.configure("TLabel", background=PAGE, foreground=TEXT)
        style.configure("Muted.TLabel", background=PAGE, foreground=MUTED, font=(FAMILY, 9))
        style.configure("Field.TLabel", background=CARD, foreground=MUTED, font=(FAMILY, 9))
        style.configure("Card.TLabel", background=CARD, foreground=TEXT)
        style.configure("TEntry", padding=6, fieldbackground="#fbfbfe", bordercolor=BORDER,
                        lightcolor=BORDER, darkcolor=BORDER, relief="flat")
        style.configure("TSpinbox", padding=5, fieldbackground="#fbfbfe", bordercolor=BORDER,
                        arrowsize=12, relief="flat")
        style.configure("Treeview", background=CARD, fieldbackground=CARD, rowheight=31,
                        borderwidth=0, font=(FAMILY, 9))
        style.configure("Treeview.Heading", background="#f8f9fd", foreground=MUTED,
                        relief="flat", padding=(10, 9), font=(FAMILY, 9, "bold"))
        style.map("Treeview.Heading", background=[("active", "#f2f4fa")])
        style.map("Treeview", background=[("selected", ACCENT_SOFT)], foreground=[("selected", TEXT)])
        style.configure("Vertical.TScrollbar", background="#dfe3ee", troughcolor=CARD,
                        bordercolor=CARD, arrowcolor=MUTED, relief="flat", arrowsize=12)
        style.configure("TCheckbutton", background=CARD, foreground=TEXT, font=(FAMILY, 9))
        style.configure("TLabelframe", background=CARD, borderwidth=0)
        style.configure("TLabelframe.Label", background=CARD, foreground=MUTED, font=(FAMILY, 9, "bold"))

    # ------------------------------------------------------------------------- каркас
    def _build_shell(self) -> None:
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)

        self.sidebar = tk.Frame(self, bg=SIDEBAR, width=232)
        self.sidebar.grid(row=0, column=0, sticky="ns")
        self.sidebar.grid_propagate(False)
        self._build_sidebar()

        self.content = tk.Frame(self, bg=PAGE)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_rowconfigure(1, weight=1)
        self.content.grid_columnconfigure(0, weight=1)

        self._build_header()

        self.page_host = tk.Frame(self.content, bg=PAGE)
        self.page_host.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 20))
        self.page_host.grid_rowconfigure(0, weight=1)
        self.page_host.grid_columnconfigure(0, weight=1)

        self.pages: dict[str, tk.Frame] = {}
        for name, _title, _subtitle in PAGES:
            frame = tk.Frame(self.page_host, bg=PAGE)
            frame.grid(row=0, column=0, sticky="nsew")
            self.pages[name] = frame

    def _build_sidebar(self) -> None:
        brand = tk.Frame(self.sidebar, bg=SIDEBAR)
        brand.pack(fill="x", padx=18, pady=(22, 26))
        mark = tk.Canvas(brand, width=38, height=38, bg=SIDEBAR, highlightthickness=0)
        mark.pack(side="left")
        mark.create_polygon(_rounded_points(0, 0, 38, 38, 12), smooth=True, splinesteps=20, fill=ACCENT, outline="")
        mark.create_text(19, 20, text="G", fill="#ffffff", font=(FAMILY, 15, "bold"))
        titles = tk.Frame(brand, bg=SIDEBAR)
        titles.pack(side="left", padx=10)
        tk.Label(titles, text="GRUSORT", bg=SIDEBAR, fg="#ffffff", font=(FAMILY, 13, "bold")).pack(anchor="w")
        tk.Label(titles, text="сортёр загрузок", bg=SIDEBAR, fg="#5f6b80", font=(FAMILY, 8)).pack(anchor="w")

        self._nav: dict[str, NavItem] = {}
        for name, title, _subtitle in PAGES:
            item = NavItem(self.sidebar, title, name, lambda n=name: self._show_page(n))
            item.pack(fill="x", padx=10, pady=2)
            self._nav[name] = item

        self._build_sidebar_status()

    def _build_sidebar_status(self) -> None:
        holder = tk.Frame(self.sidebar, bg=SIDEBAR)
        holder.pack(side="bottom", fill="x", padx=16, pady=18)
        box = tk.Frame(holder, bg=SIDEBAR_ACTIVE, padx=14, pady=14)
        box.pack(fill="x")

        head = tk.Frame(box, bg=SIDEBAR_ACTIVE)
        head.pack(fill="x")
        self._side_dot = tk.Canvas(head, width=12, height=12, bg=SIDEBAR_ACTIVE, highlightthickness=0)
        self._side_dot.pack(side="left", pady=2)
        self._side_dot_id = self._side_dot.create_oval(1, 1, 11, 11, fill="#5f6b80", outline="")
        self._side_state = tk.Label(
            head, text="Остановлен", bg=SIDEBAR_ACTIVE, fg="#ffffff", font=(FAMILY, 9, "bold"),
        )
        self._side_state.pack(side="left", padx=8)

        tk.Label(
            box, text="Папка наблюдения", bg=SIDEBAR_ACTIVE, fg="#67748c", font=(FAMILY, 8),
        ).pack(anchor="w", pady=(10, 0))
        self._side_path = tk.Label(
            box, text=_short_path(self.settings.watch_dir), bg=SIDEBAR_ACTIVE, fg="#c7d2e5",
            font=(FAMILY, 8), wraplength=170, justify="left",
        )
        self._side_path.pack(anchor="w")

        self.btn_toggle = PillButton(
            box, "Запустить", self._toggle_watcher,
            bg=GREEN, hover=GREEN_HOVER, parent_bg=SIDEBAR_ACTIVE, height=34, radius=9,
        )
        self.btn_toggle.pack(fill="x", pady=(12, 0))

    def _build_header(self) -> None:
        header = tk.Frame(self.content, bg=PAGE, height=96)
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(22, 10))
        header.grid_propagate(False)
        header.grid_columnconfigure(0, weight=1)

        titles = tk.Frame(header, bg=PAGE)
        titles.grid(row=0, column=0, sticky="w")
        self.header_title = tk.Label(titles, text="", bg=PAGE, fg=TEXT, font=(FAMILY, 20, "bold"))
        self.header_title.pack(anchor="w")
        self.header_subtitle = tk.Label(titles, text="", bg=PAGE, fg=MUTED, font=(FAMILY, 9))
        self.header_subtitle.pack(anchor="w", pady=(2, 0))

        right = tk.Frame(header, bg=PAGE)
        right.grid(row=0, column=1, sticky="e")
        self.status_pill = StatusPill(right, parent_bg=PAGE)
        self.status_pill.pack(side="left", padx=(0, 14))
        self.header_actions = tk.Frame(right, bg=PAGE)
        self.header_actions.pack(side="left")

    def _place_window(self) -> None:
        self.update_idletasks()
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        width = min(1200, max(screen_w - 140, 960))
        height = min(800, max(screen_h - 150, 640))
        x = max((screen_w - width) // 2, 0)
        y = max((screen_h - height) // 3, 0)
        self.geometry(f"{width}x{height}+{x}+{y}")

    # ------------------------------------------------------------------ навигация
    def _show_page(self, name: str) -> None:
        if name not in self.pages:
            return
        self._page = name
        self.pages[name].tkraise()
        for key, item in self._nav.items():
            item.set_active(key == name)
        for index, (key, title, subtitle) in enumerate(PAGES):
            if key == name:
                self.header_title.configure(text=title)
                self.header_subtitle.configure(text=subtitle)
        self._build_header_actions(name)

    def _cycle_page(self, step: int) -> str:
        names = [name for name, _title, _sub in PAGES]
        current = names.index(self._page)
        self._show_page(names[(current + step) % len(names)])
        return "break"

    def select_tab(self, name: str) -> None:
        """Открыть страницу по имени (используется в --tab)."""
        self._show_page(name if name in self.pages else "monitor")

    def _build_header_actions(self, page: str) -> None:
        for child in self.header_actions.winfo_children():
            child.destroy()

        if page == "monitor":
            PillButton(
                self.header_actions, "Предпросмотр", self._on_dry_run,
                bg="#eceef7", fg=TEXT, hover="#e2e5f2", parent_bg=PAGE, radius=10,
            ).pack(side="left", padx=(0, 8))
            self.btn_sort = PillButton(
                self.header_actions, "Разобрать сейчас", self._on_sort_now,
                bg=ACCENT, hover=ACCENT_HOVER, parent_bg=PAGE, radius=10,
            )
            self.btn_sort.pack(side="left")
        elif page == "history":
            PillButton(
                self.header_actions, "Обновить", self._refresh_history,
                bg="#eceef7", fg=TEXT, hover="#e2e5f2", parent_bg=PAGE, radius=10,
            ).pack(side="left", padx=(0, 8))
            PillButton(
                self.header_actions, "Экспорт в CSV", self._export_history,
                bg=ACCENT, hover=ACCENT_HOVER, parent_bg=PAGE, radius=10,
            ).pack(side="left")
        elif page == "stats":
            PillButton(
                self.header_actions, "Обновить", self._refresh_stats,
                bg=ACCENT, hover=ACCENT_HOVER, parent_bg=PAGE, radius=10,
            ).pack(side="left")
        else:
            PillButton(
                self.header_actions, "Проверить", self._check_settings,
                bg="#eceef7", fg=TEXT, hover="#e2e5f2", parent_bg=PAGE, radius=10,
            ).pack(side="left", padx=(0, 8))
            PillButton(
                self.header_actions, "Сохранить", self._save_settings,
                bg=ACCENT, hover=ACCENT_HOVER, parent_bg=PAGE, radius=10,
            ).pack(side="left")
    # ------------------------------------------------------------------- монитор
    def _stat_card(
        self, parent: tk.Misc, column: int, title: str, accent: str, hint: str,
    ) -> tk.Label:
        card = Card(parent, padding=18, fit_height=True)
        card.grid(row=0, column=column, sticky="ew", padx=(0 if column == 0 else 12, 0))

        head = tk.Frame(card.body, bg=CARD)
        head.pack(fill="x")
        badge = tk.Canvas(head, width=30, height=30, bg=CARD, highlightthickness=0)
        badge.pack(side="left")
        badge.create_polygon(
            _rounded_points(0, 0, 30, 30, 9), smooth=True, splinesteps=16,
            fill=_soft_color(accent), outline="",
        )
        badge.create_oval(11, 11, 19, 19, fill=accent, outline="")
        titles = tk.Frame(head, bg=CARD)
        titles.pack(side="left", padx=10)
        tk.Label(
            titles, text=title.upper(), bg=CARD, fg=MUTED, font=(FAMILY, 8, "bold"),
        ).pack(anchor="w")
        tk.Label(titles, text=hint, bg=CARD, fg="#9aa3b2", font=(FAMILY, 8)).pack(anchor="w")

        value = tk.Label(card.body, text="0", bg=CARD, fg=TEXT, font=(FAMILY, 28, "bold"))
        value.pack(anchor="w", pady=(6, 0))
        return value

    def _build_monitor_page(self) -> None:
        page = self.pages["monitor"]
        page.grid_rowconfigure(1, weight=1)
        page.grid_columnconfigure(0, weight=1)

        cards = tk.Frame(page, bg=PAGE)
        cards.grid(row=0, column=0, sticky="ew")
        for index in range(3):
            cards.grid_columnconfigure(index, weight=1, uniform="cards")
        self.card_session = self._stat_card(
            cards, 0, "За сессию", ACCENT, "с момента открытия окна",
        )
        self.card_total = self._stat_card(
            cards, 1, "Всего в истории", "#0ea5e9", "все перемещения",
        )
        self.card_pending = self._stat_card(
            cards, 2, "Можно отменить", GREEN, "доступно для undo",
        )

        holder = Card(page, padding=18)
        holder.grid(row=1, column=0, sticky="nsew", pady=(14, 0))
        body = holder.body
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(1, weight=1)

        bar = tk.Frame(body, bg=CARD)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        for dot_color in ("#f87171", "#fbbf24", "#34d399"):
            dot = tk.Canvas(bar, width=9, height=9, bg=CARD, highlightthickness=0)
            dot.pack(side="left", padx=(0, 4))
            dot.create_oval(0, 0, 9, 9, fill=dot_color, outline="")
        tk.Label(bar, text="  Живой лог", bg=CARD, fg=TEXT, font=(FAMILY, 11, "bold")).pack(side="left")
        self._autoscroll = tk.BooleanVar(value=True)
        Switch(bar, self._autoscroll, parent_bg=CARD, width=40, height=22).pack(side="left", padx=(12, 6))
        tk.Label(bar, text="автопрокрутка", bg=CARD, fg=MUTED, font=(FAMILY, 9)).pack(side="left")
        PillButton(
            bar, "Очистить", self._clear_log, bg="#eceef7", fg=TEXT, hover="#e2e5f2",
            parent_bg=CARD, height=28, radius=8, font_size=9, padx=12,
        ).pack(side="right")
        PillButton(
            bar, "Файл лога", self._open_log_file, bg="#eceef7", fg=TEXT, hover="#e2e5f2",
            parent_bg=CARD, height=28, radius=8, font_size=9, padx=12,
        ).pack(side="right", padx=6)

        console = tk.Frame(body, bg=LOG_BG)
        console.grid(row=1, column=0, sticky="nsew")
        console.grid_rowconfigure(0, weight=1)
        console.grid_columnconfigure(0, weight=1)
        self.log_text = tk.Text(
            console, bg=LOG_BG, fg="#dbe4f3", insertbackground="#dbe4f3", relief="flat",
            bd=0, font=(MONO, 9), wrap="none", padx=14, pady=12, state="disabled",
            selectbackground="#1e293b",
        )
        scroll = ttk.Scrollbar(console, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.log_text.tag_config("INFO", foreground="#cbd5e1")
        self.log_text.tag_config("WARNING", foreground="#fbbf24")
        self.log_text.tag_config("ERROR", foreground="#f87171")
        self.log_text.tag_config("DEBUG", foreground="#64748b")

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    # ------------------------------------------------------------------- история
    def _build_history_page(self) -> None:
        page = self.pages["history"]
        page.grid_rowconfigure(2, weight=1)
        page.grid_columnconfigure(0, weight=1)

        # строка фильтров
        filters = tk.Frame(page, bg=PAGE)
        filters.grid(row=0, column=0, sticky="ew")
        filters.grid_columnconfigure(1, weight=1)

        tk.Label(filters, text="Поиск", bg=PAGE, fg=MUTED, font=(FAMILY, 9)).grid(row=0, column=0, sticky="w")
        self.search_var = tk.StringVar()
        search = ttk.Entry(filters, textvariable=self.search_var)
        search.grid(row=0, column=1, sticky="ew", padx=10, ipady=1)
        search.bind("<KeyRelease>", lambda _event: self._refresh_history())

        self.filter_var = tk.StringVar(value="Все")
        Segmented(
            filters, ["Все", "Активные", "Отменённые"], self.filter_var,
            command=self._refresh_history, parent_bg=PAGE, segment_width=104,
        ).grid(row=0, column=2, sticky="e")

        # строка действий
        actions = tk.Frame(page, bg=PAGE)
        actions.grid(row=1, column=0, sticky="ew", pady=(10, 0))

        PillButton(
            actions, "Выбрать все", self._select_all,
            bg="#eceef7", fg=TEXT, hover="#e2e5f2", parent_bg=PAGE, height=32, radius=9, font_size=9,
        ).pack(side="left")
        PillButton(
            actions, "Снять выбор", self._clear_selection,
            bg="#eceef7", fg=TEXT, hover="#e2e5f2", parent_bg=PAGE, height=32, radius=9, font_size=9,
        ).pack(side="left", padx=8)

        PillButton(
            actions, "Отменить выбранные", self._undo_selected,
            bg=RED, hover=RED_HOVER, parent_bg=PAGE, height=32, radius=9, font_size=9,
        ).pack(side="right")
        self.undo_n_var = tk.StringVar(value="1")
        ttk.Spinbox(actions, from_=1, to=100, width=4, textvariable=self.undo_n_var).pack(side="right", padx=6)
        PillButton(
            actions, "Отменить последние", self._undo_last,
            bg="#eceef7", fg=TEXT, hover="#e2e5f2", parent_bg=PAGE, height=32, radius=9, font_size=9,
        ).pack(side="right")

        card = Card(page, padding=10)
        card.grid(row=2, column=0, sticky="nsew", pady=(12, 0))
        body = card.body
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)

        columns = ("id", "ts", "name", "dst", "status")
        self.tree = ttk.Treeview(body, columns=columns, show="headings", selectmode="extended")
        layout = (
            ("id", "#", 52, False),
            ("ts", "Время", 142, False),
            ("name", "Файл", 300, True),
            ("dst", "Куда", 170, False),
            ("status", "Статус", 100, False),
        )
        for key, text_value, width, stretch in layout:
            self.tree.heading(key, text=text_value)
            self.tree.column(key, width=width, minwidth=45, anchor="w", stretch=stretch)
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.tag_configure("undone", foreground="#9aa3b2", background="#f8f9fd")
        self.tree.tag_configure("active", foreground=TEXT)
        self.tree.tag_configure("stripe", background="#fafbff")
        self.tree.bind("<Double-1>", lambda _event: self._reveal_selected())

        self.history_hint = tk.Label(body, text="", bg=CARD, fg=MUTED, font=(FAMILY, 9))
        self.history_hint.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))

    def _refresh_history(self) -> None:
        if not hasattr(self, "tree"):
            return
        query = self.search_var.get().strip().lower()
        status = self.filter_var.get()

        try:
            records = self.history.recent_moves(HISTORY_ROWS)
        except Exception as exc:
            self.history_hint.configure(text=f"Не удалось прочитать историю: {exc}")
            return

        self.tree.delete(*self.tree.get_children())
        self._history_rows.clear()
        shown = 0
        for record in records:
            if status == "Активные" and record.undone:
                continue
            if status == "Отменённые" and not record.undone:
                continue
            if query and query not in record.src.lower() and query not in record.dst.lower():
                continue
            self._history_rows[str(record.id)] = record
            self.tree.insert(
                "", "end", iid=str(record.id),
                values=(
                    record.id,
                    record.ts.replace("T", " "),
                    Path(record.src).name,
                    Path(record.dst).parent.name,
                    "отменено" if record.undone else "активно",
                ),
                tags=("undone",) if record.undone else (
                    ("active", "stripe") if shown % 2 else ("active",)
                ),
            )
            shown += 1

        self.history_hint.configure(
            text=f"Показано {shown} из {len(records)} последних записей   ·   двойной клик открывает папку файла"
        )

    # ----------------------------------------------------------------- статистика
    def _build_stats_page(self) -> None:
        page = self.pages["stats"]
        page.grid_rowconfigure(0, weight=3)
        page.grid_rowconfigure(1, weight=2)
        page.grid_columnconfigure(0, weight=1)

        top = Card(page, padding=16)
        top.grid(row=0, column=0, sticky="nsew")
        head = tk.Frame(top.body, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text="По категориям", bg=CARD, fg=TEXT, font=(FAMILY, 11, "bold")).pack(side="left")
        self.stats_summary = tk.Label(head, text="", bg=CARD, fg=MUTED, font=(FAMILY, 9))
        self.stats_summary.pack(side="right")
        self.cat_canvas = tk.Canvas(top.body, bg=CARD, highlightthickness=0, height=160)
        self.cat_canvas.pack(fill="both", expand=True, pady=(10, 0))

        bottom = Card(page, padding=16)
        bottom.grid(row=1, column=0, sticky="nsew", pady=(12, 0))
        head2 = tk.Frame(bottom.body, bg=CARD)
        head2.pack(fill="x")
        tk.Label(head2, text="Последние 7 дней", bg=CARD, fg=TEXT, font=(FAMILY, 11, "bold")).pack(side="left")
        self.day_canvas = tk.Canvas(bottom.body, bg=CARD, highlightthickness=0, height=140)
        self.day_canvas.pack(fill="both", expand=True, pady=(10, 0))

        self.cat_canvas.bind("<Configure>", lambda _event: self._draw_stats())
        self.day_canvas.bind("<Configure>", lambda _event: self._draw_stats())

    def _refresh_stats(self) -> None:
        if not hasattr(self, "cat_canvas"):
            return
        try:
            self._cat_data = self.history.stats_by_category()
            self._day_data = self.history.stats_by_day(7)
            total = self.history.count_moves()
            pending = self.history.pending_count()
        except Exception as exc:
            self.stats_summary.configure(text=f"Не удалось собрать статистику: {exc}")
            return

        self.stats_summary.configure(
            text=f"всего {total}   ·   отменено {total - pending}   ·   активно {pending}"
        )
        self._draw_stats()

    def _draw_stats(self) -> None:
        self._draw_categories(self.cat_canvas, self._cat_data)
        self._draw_days(self.day_canvas, self._day_data)

    def _draw_categories(self, canvas: tk.Canvas, data: list[tuple[str, int]]) -> None:
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 80 or height < 40:
            return
        if not data:
            canvas.create_text(width / 2, height / 2, text="Пока нет перемещений",
                               fill=MUTED, font=(FAMILY, 10))
            return

        rows = data[:7]
        total = sum(value for _name, value in rows) or 1
        radius = max(min(height / 2 - 14, 88), 40)
        cx = radius + 18
        cy = height / 2
        start = 90.0

        for index, (_name, value) in enumerate(rows):
            extent = -360.0 * value / total
            canvas.create_arc(
                cx - radius, cy - radius, cx + radius, cy + radius,
                start=start, extent=extent, fill=PALETTE[index % len(PALETTE)],
                outline=CARD, width=3, style="pieslice",
            )
            start += extent

        inner = radius * 0.62
        canvas.create_oval(cx - inner, cy - inner, cx + inner, cy + inner, fill=CARD, outline="")
        canvas.create_text(cx, cy - 7, text=str(total), fill=TEXT, font=(FAMILY, 18, "bold"))
        canvas.create_text(cx, cy + 11, text="файлов", fill=MUTED, font=(FAMILY, 8))

        legend_x = cx + radius + 24
        available = max(height - 16, 20)
        row_height = min(24, available / max(len(rows), 1))
        for index, (name, value) in enumerate(rows):
            y = 8 + index * row_height
            canvas.create_rectangle(
                legend_x, y + 2, legend_x + 10, y + 12,
                fill=PALETTE[index % len(PALETTE)], outline="",
            )
            canvas.create_text(
                legend_x + 18, y + 7, text=name, anchor="w", fill=TEXT, font=(FAMILY, 9),
            )
            canvas.create_text(
                width - 10, y + 7, text=str(value), anchor="e", fill=MUTED, font=(FAMILY, 9),
            )

    def _draw_days(self, canvas: tk.Canvas, data: list[tuple[str, int]]) -> None:
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 80 or height < 40:
            return
        if not data:
            canvas.create_text(width / 2, height / 2, text="Пока нет данных",
                               fill=MUTED, font=(FAMILY, 10))
            return

        maximum = max(value for _day, value in data) or 1
        bottom = height - 26
        plot = max(bottom - 18, 20)
        slot = (width - 20) / len(data)
        bar_width = min(slot * 0.5, 56)

        canvas.create_line(0, bottom, width, bottom, fill=BORDER)

        for index, (day, value) in enumerate(data):
            center = 10 + slot * index + slot / 2
            bar_height = plot * value / maximum if value else 0
            x0, x1 = center - bar_width / 2, center + bar_width / 2
            y0 = bottom - bar_height
            if value:
                canvas.create_polygon(
                    _rounded_points(x0, y0, x1, bottom, 7), smooth=True, splinesteps=14,
                    fill=ACCENT, outline="",
                )
                canvas.create_text(center, y0 - 10, text=str(value), fill=TEXT, font=(FAMILY, 9))
            canvas.create_text(center, bottom + 13, text=f"{day[8:10]}.{day[5:7]}",
                               fill=MUTED, font=(FAMILY, 8))
    # ------------------------------------------------------------------- настройки
    def _build_settings_page(self) -> None:
        page = self.pages["settings"]
        page.grid_rowconfigure(1, weight=1)
        page.grid_columnconfigure(0, weight=1)

        self.var_watch = tk.StringVar()
        self.var_debounce = tk.StringVar()
        self.var_dry = tk.BooleanVar()
        self.var_rename = tk.BooleanVar()
        self.var_template = tk.StringVar()
        self.var_log = tk.StringVar()
        self.var_db = tk.StringVar()
        self.var_sort_on_start = tk.BooleanVar()
        self.autostart_var = tk.BooleanVar(value=self._autostart_enabled())

        form_card = Card(page, padding=18, fit_height=True)
        form_card.grid(row=0, column=0, sticky="ew")
        form = form_card.body
        form.grid_columnconfigure(0, weight=1)

        watch_line = tk.Frame(form, bg=CARD)
        watch_line.grid(row=0, column=0, sticky="ew")
        watch_line.grid_columnconfigure(1, weight=1)
        tk.Label(
            watch_line, text="Папка наблюдения", bg=CARD, fg=MUTED, font=(FAMILY, 9),
        ).grid(row=0, column=0, sticky="w", padx=(0, 14))
        ttk.Entry(watch_line, textvariable=self.var_watch).grid(row=0, column=1, sticky="ew")
        PillButton(
            watch_line, "Выбрать", self._choose_watch_dir, bg="#eceef7", fg=TEXT,
            hover="#e2e5f2", parent_bg=CARD, height=32, radius=9, font_size=9, padx=12,
        ).grid(row=0, column=2, padx=(8, 0))

        columns = tk.Frame(form, bg=CARD)
        columns.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        columns.grid_columnconfigure(0, weight=1, uniform="column")
        columns.grid_columnconfigure(1, weight=1, uniform="column")

        left = tk.Frame(columns, bg=CARD)
        left.grid(row=0, column=0, sticky="new", padx=(0, 22))
        left.grid_columnconfigure(1, weight=1)
        right = tk.Frame(columns, bg=CARD)
        right.grid(row=0, column=1, sticky="new")
        right.grid_columnconfigure(1, weight=1)

        def add_field(parent: tk.Misc, index: int, title: str, build) -> None:
            tk.Label(
                parent, text=title, bg=CARD, fg=MUTED, font=(FAMILY, 9), anchor="w", width=14,
            ).grid(row=index, column=0, sticky="nw", pady=7)
            build(index)

        def build_debounce(index: int) -> None:
            box = tk.Frame(left, bg=CARD)
            box.grid(row=index, column=1, sticky="w", pady=7)
            ttk.Spinbox(box, from_=0, to=600, width=7, textvariable=self.var_debounce).pack(side="left")
            tk.Label(
                box, text="сек. стабильности", bg=CARD, fg=MUTED, font=(FAMILY, 9),
            ).pack(side="left", padx=8)

        add_field(left, 0, "Debounce", build_debounce)

        def build_dry(index: int) -> None:
            box = tk.Frame(left, bg=CARD)
            box.grid(row=index, column=1, sticky="w", pady=7)
            Switch(box, self.var_dry, parent_bg=CARD).pack(side="left")
            tk.Label(box, text="dry_run", bg=CARD, fg=TEXT, font=(FAMILY, 9)).pack(side="left", padx=8)

        add_field(left, 1, "Режим", build_dry)

        def build_rename(index: int) -> None:
            box = tk.Frame(left, bg=CARD)
            box.grid(row=index, column=1, sticky="w", pady=7)
            Switch(box, self.var_rename, parent_bg=CARD).pack(side="left")
            tk.Label(box, text="включено", bg=CARD, fg=TEXT, font=(FAMILY, 9)).pack(side="left", padx=8)

        add_field(left, 2, "Переименование", build_rename)

        def build_template(index: int) -> None:
            box = tk.Frame(right, bg=CARD)
            box.grid(row=index, column=1, sticky="ew", pady=7)
            box.grid_columnconfigure(0, weight=1)
            ttk.Entry(box, textvariable=self.var_template).grid(row=0, column=0, sticky="ew")
            tk.Label(
                box, text="{date}  {name}  {ext}  {category}", bg=CARD, fg=MUTED, font=(FAMILY, 8),
            ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        add_field(right, 0, "Шаблон имени", build_template)

        def build_log(index: int) -> None:
            box = tk.Frame(right, bg=CARD)
            box.grid(row=index, column=1, sticky="ew", pady=7)
            box.grid_columnconfigure(0, weight=1)
            ttk.Entry(box, textvariable=self.var_log).grid(row=0, column=0, sticky="ew")
            PillButton(
                box, "Выбрать", self._choose_log_file, bg="#eceef7", fg=TEXT, hover="#e2e5f2",
                parent_bg=CARD, height=30, radius=8, font_size=8, padx=10,
            ).grid(row=0, column=1, padx=(6, 0))

        add_field(right, 1, "Файл лога", build_log)

        def build_db(index: int) -> None:
            box = tk.Frame(right, bg=CARD)
            box.grid(row=index, column=1, sticky="ew", pady=7)
            box.grid_columnconfigure(0, weight=1)
            ttk.Entry(box, textvariable=self.var_db).grid(row=0, column=0, sticky="ew")
            tk.Label(box, text="для undo", bg=CARD, fg=MUTED, font=(FAMILY, 8)).grid(
                row=1, column=0, sticky="w", pady=(2, 0)
            )

        add_field(right, 2, "База истории", build_db)

        def build_autostart(index: int) -> None:
            box = tk.Frame(right, bg=CARD)
            box.grid(row=index, column=1, sticky="w", pady=7)
            self.autostart_switch = Switch(
                box, self.autostart_var, command=self._toggle_autostart, parent_bg=CARD,
            )
            self.autostart_switch.pack(side="left")
            self.autostart_hint = tk.Label(
                box, text="при входе в Windows", bg=CARD, fg=TEXT, font=(FAMILY, 9),
            )
            self.autostart_hint.pack(side="left", padx=8)
            if _startup_shortcut() is None:
                self.autostart_switch.configure(cursor="arrow")
                self.autostart_hint.configure(text="только Windows", fg=MUTED)

        add_field(left, 3, "Автозапуск", build_autostart)

        def build_sort_on_start(index: int) -> None:
            box = tk.Frame(left, bg=CARD)
            box.grid(row=index, column=1, sticky="w", pady=7)
            Switch(box, self.var_sort_on_start, parent_bg=CARD).pack(side="left")
            tk.Label(
                box, text="разбирать папку при старте", bg=CARD, fg=TEXT, font=(FAMILY, 9),
            ).pack(side="left", padx=8)

        add_field(left, 4, "Автосортировка", build_sort_on_start)

        cat_card = Card(page, padding=16)
        cat_card.grid(row=1, column=0, sticky="nsew", pady=(12, 0))
        body = cat_card.body
        body.grid_rowconfigure(1, weight=1)
        body.grid_columnconfigure(0, weight=1)

        head = tk.Frame(body, bg=CARD)
        head.grid(row=0, column=0, sticky="ew")
        tk.Label(head, text="Категории и расширения", bg=CARD, fg=TEXT, font=(FAMILY, 11, "bold")).pack(side="left")
        tk.Label(
            head, text="имя категории = имя подпапки", bg=CARD, fg=MUTED, font=(FAMILY, 9),
        ).pack(side="left", padx=10)

        wrap = tk.Frame(body, bg=CARD)
        wrap.grid(row=1, column=0, sticky="nsew", pady=(8, 8))
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        self.cat_tree = ttk.Treeview(wrap, columns=("name", "exts"), show="headings", height=6, selectmode="browse")
        self.cat_tree.heading("name", text="Категория")
        self.cat_tree.heading("exts", text="Расширения")
        self.cat_tree.column("name", width=180, anchor="w", stretch=False)
        self.cat_tree.column("exts", width=560, anchor="w", stretch=True)
        cat_scroll = ttk.Scrollbar(wrap, orient="vertical", command=self.cat_tree.yview)
        self.cat_tree.configure(yscrollcommand=cat_scroll.set)
        self.cat_tree.grid(row=0, column=0, sticky="nsew")
        cat_scroll.grid(row=0, column=1, sticky="ns")
        self.cat_tree.bind("<Double-1>", lambda _event: self._edit_category())

        buttons = tk.Frame(body, bg=CARD)
        buttons.grid(row=2, column=0, sticky="w")
        PillButton(
            buttons, "Добавить", self._add_category, bg=ACCENT, hover=ACCENT_HOVER,
            parent_bg=CARD, height=30, radius=8, font_size=9, padx=14,
        ).pack(side="left")
        PillButton(
            buttons, "Изменить", self._edit_category, bg="#eceef7", fg=TEXT, hover="#e2e5f2",
            parent_bg=CARD, height=30, radius=8, font_size=9, padx=14,
        ).pack(side="left", padx=8)
        PillButton(
            buttons, "Удалить", self._delete_category, bg="#fdeef2", fg=RED, hover="#fbdde6",
            parent_bg=CARD, height=30, radius=8, font_size=9, padx=14,
        ).pack(side="left")

        PillButton(
            body, "Открыть папку загрузок", lambda: _open_path(self.settings.watch_dir),
            bg="#eceef7", fg=TEXT, hover="#e2e5f2", parent_bg=CARD,
            height=30, radius=8, font_size=9, padx=14,
        ).grid(row=2, column=0, sticky="e")

    def _load_settings_form(self) -> None:
        self.var_watch.set(str(self.settings.watch_dir))
        self.var_debounce.set(str(self.settings.debounce_seconds))
        self.var_dry.set(bool(self.settings.dry_run))
        self.var_rename.set(bool(self.settings.rename.enabled))
        self.var_template.set(self.settings.rename.template)
        self.var_log.set(str(self.settings.log_file) if self.settings.log_file else "")
        self.var_db.set(str(self.settings.history_db))
        self.var_sort_on_start.set(bool(self.settings.sort_on_start))
        self._refresh_category_tree()

    def _refresh_category_tree(self) -> None:
        if not hasattr(self, "cat_tree"):
            return
        self.cat_tree.delete(*self.cat_tree.get_children())
        for name, extensions in self._categories.items():
            self.cat_tree.insert("", "end", iid=name, values=(name, ", ".join(extensions)))

    def _collect_settings(self) -> dict:
        try:
            debounce = int(self.var_debounce.get())
        except ValueError as exc:
            raise ConfigError("debounce_seconds должен быть целым числом") from exc

        template = self.var_template.get().strip()
        if not template:
            raise ConfigError("Шаблон имени не может быть пустым")

        return {
            "watch_dir": self.var_watch.get().strip(),
            "categories": {name: list(exts) for name, exts in self._categories.items()},
            "rename": {"enabled": bool(self.var_rename.get()), "template": template},
            "debounce_seconds": debounce,
            "dry_run": bool(self.var_dry.get()),
            "sort_on_start": bool(self.var_sort_on_start.get()),
            "log_file": self.var_log.get().strip() or None,
            "history_db": self.var_db.get().strip(),
        }

    def _check_settings(self) -> None:
        try:
            data = self._collect_settings()
        except ConfigError as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return

        probe = self._config_path.with_suffix(".probe.yaml")
        try:
            probe.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
            checked = load_config(probe)
        except ConfigError as exc:
            messagebox.showerror(APP_TITLE, f"Конфиг некорректен:\n\n{exc}")
            return
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"Не удалось проверить конфиг:\n{exc}")
            return
        finally:
            probe.unlink(missing_ok=True)

        messagebox.showinfo(
            APP_TITLE,
            "Конфиг корректен.\n\n"
            f"папка: {checked.watch_dir}\n"
            f"категорий: {len(checked.categories)}\n"
            f"debounce: {checked.debounce_seconds} с\n"
            f"переименование: {'включено' if checked.rename.enabled else 'выключено'}\n"
            f"dry_run: {checked.dry_run}",
        )

    def _save_settings(self) -> None:
        try:
            data = self._collect_settings()
        except ConfigError as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return

        probe = self._config_path.with_suffix(".tmp.yaml")
        try:
            probe.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
            load_config(probe)  # валидация тем же кодом, что и в CLI
            probe.replace(self._config_path)
        except ConfigError as exc:
            messagebox.showerror(APP_TITLE, f"Конфиг не сохранён:\n\n{exc}")
            return
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"Не удалось записать конфиг:\n{exc}")
            return
        finally:
            probe.unlink(missing_ok=True)

        self._apply_config()
        messagebox.showinfo(APP_TITLE, "Настройки сохранены и применены.")

    def _apply_config(self) -> None:
        was_running = self.watcher is not None
        if was_running:
            self._on_stop()
        try:
            new_settings = load_config(self._config_path)
        except ConfigError as exc:
            messagebox.showerror(APP_TITLE, f"Конфиг сохранён, но не применяется:\n{exc}")
            return

        old_db = self.settings.history_db
        self.settings = new_settings
        self._categories = {name: list(exts) for name, exts in new_settings.categories.items()}
        self._setup_logging()

        if Path(old_db) != Path(new_settings.history_db):
            self.history.close()
            self.history = History(new_settings.history_db)
            self._session_start = self.history.count_moves()

        self._load_settings_form()
        self._side_path.configure(text=_short_path(new_settings.watch_dir))
        self._refresh_history()
        self._refresh_stats()
        self._update_cards()
        self._update_running_ui()
        logging.getLogger("sorter.gui").info("Настройки применены")
        if was_running:
            self._on_start()

    # --------------------------------------------------------------- категории UI
    def _category_dialog(self, title: str, name: str = "", extensions: str = ""):
        dialog = tk.Toplevel(self)
        dialog.title(title)
        dialog.configure(bg=PAGE)
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()

        box = tk.Frame(dialog, bg=PAGE, padx=20, pady=18)
        box.pack(fill="both", expand=True)
        tk.Label(box, text=title, bg=PAGE, fg=TEXT, font=(FAMILY, 13, "bold")).pack(anchor="w", pady=(0, 12))

        tk.Label(box, text="Категория (станет именем подпапки)", bg=PAGE, fg=MUTED, font=(FAMILY, 9)).pack(anchor="w")
        name_var = tk.StringVar(value=name)
        name_entry = ttk.Entry(box, textvariable=name_var, width=44)
        name_entry.pack(fill="x", pady=(4, 12))

        tk.Label(box, text="Расширения через запятую, без точек", bg=PAGE, fg=MUTED, font=(FAMILY, 9)).pack(anchor="w")
        extensions_var = tk.StringVar(value=extensions)
        ttk.Entry(box, textvariable=extensions_var, width=44).pack(fill="x", pady=(4, 16))

        result: dict[str, tuple[str, list[str]]] = {}

        def on_ok() -> None:
            category = name_var.get().strip()
            if not category:
                messagebox.showerror(APP_TITLE, "Имя категории не может быть пустым.", parent=dialog)
                return
            raw = extensions_var.get().replace(";", ",")
            items = [part.strip().lstrip(".").lower() for part in raw.split(",") if part.strip()]
            if not items:
                messagebox.showerror(APP_TITLE, "Укажите хотя бы одно расширение.", parent=dialog)
                return
            result["value"] = (category, items)
            dialog.destroy()

        buttons = tk.Frame(box, bg=PAGE)
        buttons.pack(fill="x")
        PillButton(
            buttons, "Сохранить", on_ok, bg=ACCENT, hover=ACCENT_HOVER, parent_bg=PAGE, height=34, radius=9,
        ).pack(side="right")
        PillButton(
            buttons, "Отмена", dialog.destroy, bg="#eceef7", fg=TEXT, hover="#e2e5f2",
            parent_bg=PAGE, height=34, radius=9,
        ).pack(side="right", padx=8)

        name_entry.focus_set()
        dialog.bind("<Return>", lambda _event: on_ok())
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        self.wait_window(dialog)
        return result.get("value")

    def _add_category(self) -> None:
        value = self._category_dialog("Новая категория")
        if not value:
            return
        name, extensions = value
        if name in self._categories:
            messagebox.showerror(APP_TITLE, f"Категория «{name}» уже есть.")
            return
        self._categories[name] = extensions
        self._refresh_category_tree()

    def _edit_category(self) -> None:
        selection = self.cat_tree.selection()
        if not selection:
            messagebox.showinfo(APP_TITLE, "Выберите категорию в списке.")
            return
        name = selection[0]
        value = self._category_dialog("Изменить категорию", name, ", ".join(self._categories.get(name, [])))
        if not value:
            return
        new_name, extensions = value
        if new_name != name:
            self._categories.pop(name, None)
        self._categories[new_name] = extensions
        self._refresh_category_tree()

    def _delete_category(self) -> None:
        selection = self.cat_tree.selection()
        if not selection:
            return
        name = selection[0]
        if not messagebox.askyesno(
            APP_TITLE, f"Удалить категорию «{name}»?\nУже разложенные файлы останутся на месте."
        ):
            return
        self._categories.pop(name, None)
        self._refresh_category_tree()

    # -------------------------------------------------------------- выбор файлов
    def _choose_watch_dir(self) -> None:
        current = self.var_watch.get().strip()
        start = current if current and Path(current).expanduser().is_dir() else str(BASE_DIR)
        chosen = filedialog.askdirectory(title="Папка наблюдения", initialdir=str(Path(start).expanduser()))
        if chosen:
            self.var_watch.set(chosen)

    def _choose_log_file(self) -> None:
        chosen = filedialog.asksaveasfilename(
            title="Файл лога", defaultextension=".log", filetypes=[("Лог", "*.log"), ("Все файлы", "*.*")],
        )
        if chosen:
            self.var_log.set(chosen)

    # ------------------------------------------------------- управление демоном
    def _toggle_watcher(self) -> None:
        if self.watcher is None:
            self._on_start()
        else:
            self._on_stop()

    def _on_start(self) -> None:
        if self.watcher is not None:
            return
        try:
            watcher = DownloadsWatcher(self.settings)
            watcher.start()
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"Не удалось запустить наблюдение:\n{exc}")
            return
        self.watcher = watcher
        self._update_running_ui()

    def _on_stop(self) -> None:
        if self.watcher is None:
            return
        self.watcher.stop()
        self.watcher = None
        self._update_running_ui()

    def _autostart_watcher(self) -> None:
        if self.watcher is None:
            self._on_start()
        if self.settings.sort_on_start:
            self.after(700, self._auto_sort_startup)

    def _auto_sort_startup(self) -> None:
        """Сразу разложить накопленное в папке — без подтверждения и модальных окон."""
        if self._busy:
            return
        try:
            pending = sum(1 for item in self.settings.watch_dir.iterdir() if item.is_file())
        except OSError:
            return
        if pending == 0:
            return
        logging.getLogger("sorter.gui").info(
            "Автосортировка при запуске: файлов %s", pending
        )
        self._run_sort(dry_run=self.settings.dry_run, notify=False)

    def _update_running_ui(self) -> None:
        running = self.watcher is not None
        if running:
            self.status_pill.set_state("● Работает", GREEN, "#e8f6ee")
            self._side_dot.itemconfigure(self._side_dot_id, fill="#34d399")
            self._side_state.configure(text="Наблюдение включено")
            self.btn_toggle.set_text("Остановить")
            self.btn_toggle.set_palette("#3b4559", "#4a5568")
        else:
            self.status_pill.set_state("■ Остановлен", MUTED, "#eef0f7")
            self._side_dot.itemconfigure(self._side_dot_id, fill="#5f6b80")
            self._side_state.configure(text="Остановлен")
            self.btn_toggle.set_text("Запустить")
            self.btn_toggle.set_palette(GREEN, GREEN_HOVER)

    # ------------------------------------------------------------------ разбор
    def _on_sort_now(self) -> None:
        if self._busy:
            return
        try:
            files = sum(1 for item in self.settings.watch_dir.iterdir() if item.is_file())
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"Папка недоступна:\n{exc}")
            return
        if files == 0:
            messagebox.showinfo(APP_TITLE, "В корне папки нет файлов — разбирать нечего.")
            return
        if not messagebox.askyesno(
            APP_TITLE, f"Разложить {files} файл(ов) из корня папки?\n\n{self.settings.watch_dir}"
        ):
            return
        self._run_sort(dry_run=False)

    def _on_dry_run(self) -> None:
        if not self._busy:
            self._run_sort(dry_run=True)

    def _run_sort(self, *, dry_run: bool, notify: bool = True) -> None:
        self._set_busy(True)
        threading.Thread(
            target=self._sort_worker, args=(dry_run, notify), daemon=True
        ).start()

    def _sort_worker(self, dry_run: bool, notify: bool) -> None:
        try:
            report = sort_existing(self.settings, dry_run=dry_run)
            verb = "перемещено бы" if dry_run else "перемещено"
            text = (
                f"файлов {report.considered}, {verb} {report.moved}, "
                f"ошибок {report.failed}, пропущено {report.skipped}"
            )
        except Exception as exc:
            text = f"ошибка: {exc}"
        # Tk нельзя трогать из рабочего потока: результат забирает _tick в главном потоке.
        self._sort_results.put((text, notify))

    def _after_sort(self, text: str, notify: bool = True) -> None:
        self._set_busy(False)
        self._refresh_history()
        self._refresh_stats()
        self._update_cards()
        if notify:
            messagebox.showinfo(APP_TITLE, f"Разовый разбор завершён:\n\n{text}")
        else:
            logging.getLogger("sorter.gui").info("Автосортировка: %s", text)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            self.status_pill.set_state("● Разбор...", AMBER, "#fdf3e3")
        else:
            self._update_running_ui()
        button = getattr(self, "btn_sort", None)
        if button is not None:
            button.set_enabled(not busy)

    def _update_cards(self) -> None:
        try:
            total = self.history.count_moves()
            pending = self.history.pending_count()
        except Exception:
            return
        self.card_session.configure(text=str(max(total - self._session_start, 0)))
        self.card_total.configure(text=str(total))
        self.card_pending.configure(text=str(pending))

    def _tick(self) -> None:
        self._update_cards()
        try:
            while True:
                text, notify = self._sort_results.get_nowait()
                self._after_sort(text, notify)
        except queue.Empty:
            pass
        self.after(1000, self._tick)

    # -------------------------------------------------------------------- прочее
    def _open_log_file(self) -> None:
        if self.settings.log_file is None:
            messagebox.showinfo(APP_TITLE, "В конфиге не задан log_file — лог доступен только в окне.")
            return
        if not self.settings.log_file.exists():
            messagebox.showinfo(APP_TITLE, f"Файл ещё не создан:\n{self.settings.log_file}")
            return
        _open_path(self.settings.log_file)

    def _check_external_daemon(self) -> None:
        pid_file = RUNTIME_DIR / "daemon.pid"
        if not pid_file.exists():
            return
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return
        if not _pid_alive(pid):
            return
        answer = messagebox.askyesno(
            APP_TITLE,
            f"Обнаружен фоновый демон из командной строки (PID {pid}).\n\n"
            "Он следит за той же папкой. Остановить его и управлять только из окна?",
        )
        if not answer:
            return
        if _terminate_pid(pid):
            logging.getLogger("sorter.gui").info("Фоновый демон PID %s остановлен", pid)
            pid_file.unlink(missing_ok=True)

    # -------------------------------------------------------------------- undo
    def _clear_selection(self) -> None:
        """Снять выделение со всех строк."""
        self.tree.selection_remove(*self.tree.selection())

    def _select_all(self) -> None:
        """Выделить все строки, видимые с текущим фильтром."""
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children)

    def _undo_selected(self) -> None:
        ids = [int(iid) for iid in self.tree.selection()]
        if not ids:
            messagebox.showinfo(APP_TITLE, "Сначала выберите строки в таблице.")
            return
        if not messagebox.askyesno(APP_TITLE, f"Вернуть файлы обратно в папку загрузок? Записей: {len(ids)}"):
            return

        restored = missing = failed = 0
        for move_id in ids:
            try:
                result = self.history.undo_move(move_id)
            except Exception as exc:
                logging.getLogger("sorter.gui").error("undo #%s: %s", move_id, exc)
                failed += 1
                continue
            if result is None:
                continue
            if result.status == "restored":
                restored += 1
            elif result.status == "missing":
                missing += 1
            else:
                failed += 1

        self._refresh_history()
        self._refresh_stats()
        self._update_cards()
        messagebox.showinfo(
            APP_TITLE,
            f"Откат завершён\n\nвосстановлено: {restored}\nфайл не найден: {missing}\nошибок: {failed}",
        )

    def _undo_last(self) -> None:
        try:
            count = int(self.undo_n_var.get())
        except ValueError:
            messagebox.showerror(APP_TITLE, "N должно быть целым числом.")
            return
        if count < 1:
            messagebox.showerror(APP_TITLE, "N должно быть >= 1.")
            return
        if not messagebox.askyesno(APP_TITLE, f"Отменить последние {count} перемещений?"):
            return

        results = self.history.undo_last(count)
        self._refresh_history()
        self._refresh_stats()
        self._update_cards()
        if not results:
            messagebox.showinfo(APP_TITLE, "Нечего отменять: активных перемещений нет.")
            return
        restored = sum(1 for item in results if item.status == "restored")
        missing = sum(1 for item in results if item.status == "missing")
        failed = sum(1 for item in results if item.status == "failed")
        messagebox.showinfo(
            APP_TITLE,
            f"Откат завершён\n\nвосстановлено: {restored}\nфайл не найден: {missing}\nошибок: {failed}",
        )

    def _reveal_selected(self) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        record = self._history_rows.get(selection[0])
        if record is None:
            return
        target = Path(record.dst)
        folder = target.parent if target.parent.exists() else Path(record.src).parent
        if folder.exists():
            _open_path(folder)

    def _export_history(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Экспорт истории",
            defaultextension=".csv",
            initialfile=f"moves_{datetime.now():%Y-%m-%d}.csv",
            filetypes=[("CSV", "*.csv")],
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle, delimiter=";")
                writer.writerow(["id", "ts", "src", "dst", "undone"])
                for record in self.history.recent_moves(HISTORY_ROWS):
                    writer.writerow([record.id, record.ts, record.src, record.dst, record.undone])
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"Не удалось сохранить файл:\n{exc}")
            return
        messagebox.showinfo(APP_TITLE, f"История выгружена:\n{path}")

    # -------------------------------------------------------------- автозапуск
    def _autostart_enabled(self) -> bool:
        shortcut = _startup_shortcut()
        return bool(shortcut and shortcut.exists())

    def _toggle_autostart(self) -> None:
        shortcut = _startup_shortcut()
        if shortcut is None:
            self.autostart_var.set(False)
            return
        if self.autostart_var.get():
            if getattr(sys, "frozen", False):
                content = (
                    'Set sh = CreateObject("WScript.Shell")\n'
                    f'sh.CurrentDirectory = "{BASE_DIR}"\n'
                    f'sh.Run """{sys.executable}""", 0, False\n'
                )
            else:
                pythonw = Path(sys.executable)
                candidate = pythonw.with_name("pythonw.exe")
                if candidate.exists():
                    pythonw = candidate
                script = BASE_DIR / "gui.py"
                content = (
                    'Set sh = CreateObject("WScript.Shell")\n'
                    f'sh.CurrentDirectory = "{BASE_DIR}"\n'
                    f'sh.Run """{pythonw}"" """{script}""", 0, False\n'
                )
            try:
                shortcut.parent.mkdir(parents=True, exist_ok=True)
                shortcut.write_text(content, encoding="utf-8")
            except OSError as exc:
                self.autostart_var.set(False)
                messagebox.showerror(APP_TITLE, f"Не удалось создать автозапуск:\n{exc}")
                return
            logging.getLogger("sorter.gui").info("Автозапуск включён")
        else:
            try:
                shortcut.unlink(missing_ok=True)
            except OSError as exc:
                self.autostart_var.set(True)
                messagebox.showerror(APP_TITLE, f"Не удалось отключить автозапуск:\n{exc}")
                return
            logging.getLogger("sorter.gui").info("Автозапуск отключён")

    # ---------------------------------------------------------------------- выход
    def _on_close(self) -> None:
        if self.watcher is not None:
            if not messagebox.askyesno(APP_TITLE, "Остановить наблюдение и закрыть приложение?"):
                return
            self.watcher.stop()
            self.watcher = None
        try:
            self.history.close()
        finally:
            self.destroy()


def main(argv: list[str] | None = None) -> int:
    """Запуск GUI: ``[config.yaml] [--tab monitor|history|stats|settings]``."""
    _enable_dpi_awareness()
    args = list(sys.argv[1:] if argv is None else argv)

    tab = "monitor"
    positional: list[str] = []
    index = 0
    while index < len(args):
        if args[index] == "--tab" and index + 1 < len(args):
            tab = args[index + 1]
            index += 2
            continue
        positional.append(args[index])
        index += 1

    config_path = Path(positional[0]).expanduser() if positional else BASE_DIR / "config.yaml"
    if not config_path.exists():
        bundled = BUNDLE_DIR / "config.yaml"
        if bundled.exists() and bundled != config_path:
            shutil.copyfile(bundled, config_path)
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)

    try:
        app = SorterApp(config_path)
    except ConfigError as exc:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(APP_TITLE, f"Ошибка конфигурации:\n\n{exc}")
        root.destroy()
        return 2
    except Exception as exc:
        print(f"Не удалось запустить приложение: {exc}", file=sys.stderr)
        return 1

    app.select_tab(tab)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
