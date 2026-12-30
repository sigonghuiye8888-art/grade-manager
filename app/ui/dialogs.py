"""对话框：课程权重设置、修改密码、目标 GPA 模拟器、导入结果报告。"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from .. import services
from ..database import Database
from ..exceptions import GradeManagerError
from ..theme import Theme
from ..utils import GPA_SCHEMES


def _modal(parent, title: str, size: str) -> tk.Toplevel:
    win = tk.Toplevel(parent)
    win.title(title)
    win.geometry(size)
    win.transient(parent)
    win.grab_set()
    win.resizable(False, False)
    return win


class WeightDialog:
    """分科权重设置：平时分占比 + 学分，保存前自动记录可撤销快照。"""

    def __init__(self, parent, db: Database, theme: Theme, on_saved, actor: str = "admin"):
        self.db, self.on_saved, self.actor = db, on_saved, actor
        win = _modal(parent, "课程权重设置", "440x390")
        self.win = win
        frame = ttk.Frame(win, padding=20)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text="总评 = 平时分 × 权重 + 期末分 × (1 − 权重)",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(0, 12))

        courses = ["DEFAULT"] + [c for c in db.all_courses() if c != "DEFAULT"]
        ttk.Label(frame, text="课程（DEFAULT 为未单独设置课程的默认权重）").pack(anchor="w")
        self.course = ttk.Combobox(frame, values=courses, state="readonly")
        self.course.current(0)
        self.course.pack(fill="x", pady=(4, 12))
        self.course.bind("<<ComboboxSelected>>", lambda _e: self._load())

        ttk.Label(frame, text="平时分权重（0 ~ 1，如 0.3 表示平时占 30%）").pack(anchor="w")
        self.weight = tk.DoubleVar(value=db.get_weight("DEFAULT"))
        scale_row = ttk.Frame(frame)
        scale_row.pack(fill="x", pady=(4, 12))
        ttk.Scale(
            scale_row,
            from_=0,
            to=1,
            variable=self.weight,
            command=lambda _v: self._sync_label(),
        ).pack(side="left", fill="x", expand=True)
        self.weight_label = ttk.Label(scale_row, text="30%", width=6)
        self.weight_label.pack(side="left", padx=(8, 0))

        ttk.Label(frame, text="学分").pack(anchor="w")
        self.credits = ttk.Spinbox(frame, from_=0.5, to=10, increment=0.5)
        self.credits.set(2.0)
        self.credits.pack(fill="x", pady=(4, 12))

        self.recalc = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            frame, text="保存后按新权重重算该课程已有总评（支持一键撤销）", variable=self.recalc
        ).pack(anchor="w", pady=(0, 16))
        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(
            btns, text="保存", style="Accent.TButton", command=self._save
        ).pack(side="right")
        ttk.Button(btns, text="取消", command=win.destroy).pack(
            side="right", padx=(0, 8)
        )
        self._sync_label()

    def _sync_label(self) -> None:
        self.weight_label.configure(text=f"{self.weight.get() * 100:.0f}%")

    def _load(self) -> None:
        course = self.course.get()
        self.weight.set(self.db.get_weight(course))
        self.credits.set(self.db.get_credits(course))
        self._sync_label()

    def _save(self) -> None:
        course = self.course.get()
        try:
            with self.db.transaction():
                self.db.create_snapshot(f"调整权重 {course}", actor=self.actor)
                affected = self.db.set_weight(
                    course,
                    round(self.weight.get(), 2),
                    float(self.credits.get()),
                    recalc=self.recalc.get(),
                )
                self.db.log(
                    self.actor,
                    "设置课程权重",
                    f"{course}={self.weight.get():.2f}，重算 {affected} 条",
                )
        except ValueError as e:
            messagebox.showerror("保存失败", str(e), parent=self.win)
            return
        self.on_saved(f"权重已保存，{course} 重算 {affected} 条成绩")
        self.win.destroy()


class ChangePasswordDialog:
    def __init__(self, parent, db: Database, username: str, on_done):
        self.db, self.username, self.on_done = db, username, on_done
        win = _modal(parent, "修改密码", "380x320")
        self.win = win
        frame = ttk.Frame(win, padding=20)
        frame.pack(fill="both", expand=True)
        self.entries = {}
        for key, label in (
            ("old", "原密码"),
            ("new", "新密码（至少 6 位，含字母）"),
            ("confirm", "确认新密码"),
        ):
            ttk.Label(frame, text=label).pack(anchor="w")
            entry = ttk.Entry(frame, show="•")
            entry.pack(fill="x", pady=(4, 12))
            self.entries[key] = entry
        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(
            btns, text="确认修改", style="Accent.TButton", command=self._save
        ).pack(side="right")
        ttk.Button(btns, text="取消", command=win.destroy).pack(
            side="right", padx=(0, 8)
        )

    def _save(self) -> None:
        old = self.entries["old"].get()
        new = self.entries["new"].get()
        if new != self.entries["confirm"].get():
            messagebox.showerror("修改失败", "两次输入的新密码不一致", parent=self.win)
            return
        err = self.db.change_password(self.username, old, new)
        if err:
            messagebox.showerror("修改失败", err, parent=self.win)
            return
        self.on_done("密码修改成功")
        self.win.destroy()


class GpaSimulatorDialog:
    """What-If 目标 GPA 模拟器：支持规划新增学分与勾选重修低分课程，反推所需均分。"""

    def __init__(self, parent, db: Database, student_id: str, theme: Theme):
        self.db, self.student_id, self.theme = db, student_id, theme
        scheme = services.get_active_gpa_scheme(db)
        meta = GPA_SCHEMES[scheme]
        report = services.student_report(db, student_id, scheme=scheme)

        win = _modal(parent, f"目标 GPA 模拟器 · {report['name']}（{student_id}）", "520x520")
        self.win = win
        frame = ttk.Frame(win, padding=20)
        frame.pack(fill="both", expand=True)

        ttk.Label(
            frame,
            text=f"当前 GPA：{report['gpa']:.3f} / {meta['max_gpa']:.1f}  ·  "
            f"已修 {report['total_credits']} 学分  ·  标准：{meta['label']}",
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(0, 12))

        inputs = ttk.Frame(frame)
        inputs.pack(fill="x", pady=(0, 12))
        left = ttk.Frame(inputs)
        left.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Label(left, text=f"目标总 GPA（上限 {meta['max_gpa']:.1f}）").pack(anchor="w")
        default_target = min(meta["max_gpa"], round(max(report["gpa"] + 0.2, 3.5), 2))
        self.target_spin = ttk.Spinbox(
            left, from_=1.0, to=meta["max_gpa"], increment=0.05
        )
        self.target_spin.set(f"{default_target:.2f}")
        self.target_spin.pack(fill="x", pady=(4, 0))

        right = ttk.Frame(inputs)
        right.pack(side="left", fill="x", expand=True)
        ttk.Label(right, text="未来计划新修学分").pack(anchor="w")
        self.credits_spin = ttk.Spinbox(right, from_=0.0, to=120.0, increment=2.0)
        self.credits_spin.set("16.0")
        self.credits_spin.pack(fill="x", pady=(4, 0))

        ttk.Label(
            frame, text="可选：勾选拟重修的低分/挂科课程（按新成绩替换原绩点）"
        ).pack(anchor="w", pady=(4, 4))
        list_box = ttk.Frame(frame)
        list_box.pack(fill="both", expand=True, pady=(0, 10))
        self.course_tree = ttk.Treeview(
            list_box,
            show="headings",
            height=6,
            selectmode="extended",
            columns=["course", "credits", "total", "gpa"],
        )
        for k, t, w in (
            ("course", "课程（按住 Ctrl 可多选重修）", 210),
            ("credits", "学分", 70),
            ("total", "当前总评", 90),
            ("gpa", "当前绩点", 80),
        ):
            self.course_tree.heading(k, text=t)
            self.course_tree.column(k, width=w, anchor="center")
        ordered_rows = sorted(report["rows"], key=lambda r: r["total_score"])
        for r in ordered_rows:
            self.course_tree.insert(
                "",
                "end",
                iid=r["course"],
                values=[r["course"], r["credits"], r["total_score"], r["gpa"]],
            )
        self.course_tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(list_box, orient="vertical", command=self.course_tree.yview)
        self.course_tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")

        self.result_lbl = ttk.Label(
            frame,
            text="点击「开始测算」查看达成目标所需的未来绩点与百分制均分。",
            wraplength=470,
            justify="left",
        )
        self.result_lbl.pack(anchor="w", pady=(4, 12))

        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        ttk.Button(
            btns, text="开始测算", style="Accent.TButton", command=self._simulate
        ).pack(side="right")
        ttk.Button(btns, text="关闭", command=win.destroy).pack(
            side="right", padx=(0, 8)
        )
        self._simulate()

    def _simulate(self) -> None:
        try:
            target = float(self.target_spin.get())
            planned = float(self.credits_spin.get())
            retakes = list(self.course_tree.selection())
            sim = services.simulate_target_gpa(
                self.db,
                self.student_id,
                target_gpa=target,
                planned_credits=planned,
                retake_courses=retakes,
            )
        except (ValueError, GradeManagerError) as e:
            self.result_lbl.configure(text=f"测算提示：{e}", foreground=self.theme.danger)
            return

        color = self.theme.success if sim.achievable else self.theme.danger
        self.result_lbl.configure(text=sim.advice, foreground=color)


def format_import_report(result: dict, preview: bool = False) -> str:
    """导入报告文本：格式类型/表头行/成功跳过失败与原因分类。"""
    verb = "可导入" if preview else "导入成功"
    lines = [
        f"{verb} {result['ok']} 条，失败 {result['failed']} 条，"
        f"跳过 {result.get('skipped', 0)} 条。"
    ]
    if result.get("format"):
        lines.append(
            f"识别格式：{result['format']}"
            + (f"，表头在第 {result['header_row']} 行" if result.get("header_row") else "")
        )
    reasons = result.get("skip_reasons") or {}
    if reasons:
        lines.append(
            "跳过原因：" + "、".join(f"{k} {v} 条" for k, v in reasons.items())
        )
    for sheet in result.get("sheets") or []:
        if sheet.get("name"):
            lines.append(
                f"· {sheet['name']}：{sheet['format']}，"
                f"成功 {sheet['ok']} / 跳过 {sheet['skipped']} / "
                f"失败 {sheet['failed']}"
            )
    for note in result.get("notes") or []:
        lines.append(f"注：{note}")
    if result["errors"]:
        lines.append("\n失败明细（前 20 条）：")
        lines += result["errors"][:20]
    return "\n".join(lines)


def show_import_report(parent, result: dict) -> None:
    messagebox.showinfo("导入报告", format_import_report(result), parent=parent)
