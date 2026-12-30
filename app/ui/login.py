"""登录窗口：管理员/学生双角色，带连续失败防爆破冷却倒计时。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ..database import Database
from ..exceptions import AuthLockoutError
from ..models import User
from ..theme import FONT, Theme


class LoginWindow:
    def __init__(self, root: tk.Tk, db: Database, theme: Theme, on_success):
        self.root = root
        self.db = db
        self.theme = theme
        self.on_success = on_success
        self.failures = 0
        self._lock_timer: str | None = None
        root.title("成绩管理系统 · 登录")
        root.geometry("430x490")
        root.resizable(False, False)
        self._build()
        self._center()

    def _center(self) -> None:
        self.root.update_idletasks()
        w, h = 430, 490
        x = (self.root.winfo_screenwidth() - w) // 2
        y = (self.root.winfo_screenheight() - h) // 2
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _build(self) -> None:
        t = self.theme
        banner = tk.Frame(self.root, bg=t.accent, height=112)
        banner.pack(fill="x")
        banner.pack_propagate(False)
        tk.Label(
            banner,
            text="成绩管理系统",
            bg=t.accent,
            fg=t.on_accent,
            font=(FONT, 22, "bold"),
        ).pack(pady=(26, 2))
        tk.Label(
            banner,
            text="Grade Manager · 多学科成绩管理与学业诊断",
            bg=t.accent,
            fg=t.on_accent,
            font=(FONT, 10),
        ).pack()

        form = ttk.Frame(self.root, padding=(36, 24))
        form.pack(fill="both", expand=True)
        ttk.Label(form, text="用户名").pack(anchor="w")
        self.username = ttk.Entry(form)
        self.username.pack(fill="x", pady=(4, 14))
        ttk.Label(form, text="密码").pack(anchor="w")
        self.password = ttk.Entry(form, show="•")
        self.password.pack(fill="x", pady=(4, 6))
        self.error = ttk.Label(form, text="", foreground=t.danger, wraplength=350)
        self.error.pack(anchor="w", pady=(2, 8))
        self.login_btn = ttk.Button(
            form, text="登 录", style="Accent.TButton", command=self._login
        )
        self.login_btn.pack(fill="x", ipady=4)
        ttk.Label(
            form,
            text="管理员默认账号 admin / admin123（首次登录后请改密）\n"
            "学生账号为学号，初始密码为学号后 6 位（连续输错 5 次锁定 30 秒）",
            style="Muted.TLabel",
            justify="left",
        ).pack(anchor="w", pady=(16, 0))
        self.username.focus_set()
        self.root.bind("<Return>", lambda _e: self._login())

    def _tick_lockout(self, username: str) -> None:
        if not self.login_btn.winfo_exists():
            return
        rem = self.db.check_login_lockout(username)
        if rem > 0:
            self.login_btn.configure(state="disabled")
            self.error.configure(text=f"失败次数过多，账号冷却锁定中（剩余 {rem} 秒）")
            self._lock_timer = self.root.after(
                1000, lambda: self._tick_lockout(username)
            )
        else:
            self.login_btn.configure(state="normal")
            self.error.configure(text="锁定已解除，请重新输入密码")
            self._lock_timer = None

    def _login(self) -> None:
        username = self.username.get().strip()
        password = self.password.get()
        if not username or not password:
            self.error.configure(text="请输入用户名和密码")
            return
        try:
            result = self.db.authenticate(username, password, enforce_lockout=True)
        except AuthLockoutError as e:
            self.password.delete(0, "end")
            if self._lock_timer:
                self.root.after_cancel(self._lock_timer)
            self._tick_lockout(e.username)
            return

        if result is None:
            self.failures += 1
            self.db.log(username, "登录失败", f"第 {self.failures} 次")
            self.error.configure(text=f"用户名或密码不正确（已失败 {self.failures} 次）")
            self.password.delete(0, "end")
            return

        if self._lock_timer:
            self.root.after_cancel(self._lock_timer)
        self.db.log(username, "登录成功", result["role"])
        user = User(
            username=result["username"],
            role=result["role"],
            student_id=result["student_id"],
        )
        self.root.unbind("<Return>")
        for child in self.root.winfo_children():
            child.destroy()
        self.on_success(user)
