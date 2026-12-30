"""可复用 UI 组件：Toast 通知队列、统计卡片、分页器。

交互模式迁移自已审核前端组件库（sonner 堆叠 toast / cmdk 即时搜索），
用 Tkinter 原生实现，不引入第三方 GUI 库。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ..theme import FONT, Theme


class Toast:
    """右下角堆叠 toast，自动消失，替代频繁弹窗。"""

    def __init__(self, root: tk.Misc, theme: Theme):
        self.root = root
        self.theme = theme
        self._stack: list[tk.Toplevel] = []

    def set_theme(self, theme: Theme) -> None:
        self.theme = theme

    def show(self, message: str, kind: str = "info", duration: int = 2600) -> None:
        colors = {"info": self.theme.accent, "success": self.theme.success,
                  "warning": self.theme.warning, "error": self.theme.danger}
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        frame = tk.Frame(win, bg=colors.get(kind, self.theme.accent), padx=2, pady=2)
        frame.pack()
        label = tk.Label(frame, text=message, bg=self.theme.surface, fg=self.theme.text,
                         font=(FONT, 10), padx=14, pady=8)
        label.pack()
        win.update_idletasks()
        root = self.root.winfo_toplevel()
        x = root.winfo_rootx() + root.winfo_width() - win.winfo_width() - 24
        y = root.winfo_rooty() + root.winfo_height() - win.winfo_height() - 24
        y -= sum(w.winfo_height() + 8 for w in self._stack if w.winfo_exists())
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        self._stack.append(win)
        win.after(duration, lambda: self._dismiss(win))
        label.bind("<Button-1>", lambda _e: self._dismiss(win))

    def _dismiss(self, win: tk.Toplevel) -> None:
        if win in self._stack:
            self._stack.remove(win)
        if win.winfo_exists():
            win.destroy()


class StatCard(ttk.Frame):
    """顶部统计卡片：大数字 + 标签。"""

    def __init__(self, parent, title: str, theme: Theme):
        super().__init__(parent, style="Card.TFrame", padding=(16, 10))
        self.value = ttk.Label(self, text="—", style="Stat.TLabel")
        self.value.pack(anchor="w")
        ttk.Label(self, text=title, style="StatName.TLabel").pack(anchor="w")

    def set(self, value) -> None:
        self.value.configure(text=str(value))


class Paginator(ttk.Frame):
    """分页器：上一页/下一页 + 页码信息。数据量大时避免一次渲染全部行。"""

    def __init__(self, parent, page_size: int, on_change):
        super().__init__(parent)
        self.page_size = page_size
        self.page = 1
        self.total = 0
        self.on_change = on_change
        self.prev_btn = ttk.Button(self, text="‹ 上一页", command=self._prev)
        self.prev_btn.pack(side="left")
        self.info = ttk.Label(self, text="", style="Muted.TLabel")
        self.info.pack(side="left", padx=10)
        self.next_btn = ttk.Button(self, text="下一页 ›", command=self._next)
        self.next_btn.pack(side="left")

    @property
    def pages(self) -> int:
        return max(1, (self.total + self.page_size - 1) // self.page_size)

    def set_total(self, total: int) -> None:
        self.total = total
        self.page = min(self.page, self.pages)
        self._refresh()

    def slice(self, rows: list) -> list:
        start = (self.page - 1) * self.page_size
        return rows[start:start + self.page_size]

    def reset(self) -> None:
        self.page = 1

    def _refresh(self) -> None:
        self.info.configure(text=f"第 {self.page} / {self.pages} 页 · 共 {self.total} 条")
        self.prev_btn.configure(state="normal" if self.page > 1 else "disabled")
        self.next_btn.configure(state="normal" if self.page < self.pages else "disabled")

    def _prev(self) -> None:
        if self.page > 1:
            self.page -= 1
            self._refresh()
            self.on_change()

    def _next(self) -> None:
        if self.page < self.pages:
            self.page += 1
            self._refresh()
            self.on_change()
