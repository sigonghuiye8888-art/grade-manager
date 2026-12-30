"""主窗口：成绩管理 / 数据分析 / 挂科预警 / 成绩单与排名 / 系统。

管理员可见全部页签；学生仅见「我的成绩单」（同班同学排名自动 RBAC 脱敏）与系统页。
支持多学期筛选联动、一键撤销回滚、试卷质量统计诊断、目标 GPA 模拟器与 HTML 成绩单导出。
"""
from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

from .. import charts, services
from ..config import Config
from ..database import DEFAULT_SEMESTER, Database
from ..exceptions import GradeManagerError, UndoError
from ..models import User
from ..theme import THEMES, Theme, apply_theme
from ..utils import GPA_SCHEMES, score_level
from .dialogs import (
    ChangePasswordDialog,
    GpaSimulatorDialog,
    WeightDialog,
    format_import_report,
    show_import_report,
)
from .widgets import Paginator, StatCard, Toast

COLUMNS = [
    ("student_id", "学号", 110),
    ("name", "姓名", 90),
    ("course", "课程", 150),
    ("semester", "学期", 110),
    ("credits", "学分", 60),
    ("regular_score", "平时分", 80),
    ("final_score", "期末分", 80),
    ("total_score", "总评", 80),
    ("level", "等级", 70),
]


class MainWindow:
    def __init__(
        self,
        root: tk.Tk,
        db: Database,
        user: User,
        theme: Theme,
        config: Config,
    ):
        self.root, self.db, self.user = root, db, user
        self.theme, self.config = theme, config
        self.toast = Toast(root, theme)
        self.rows: list[dict] = []
        self._iid_map: dict[str, tuple[str, str, str]] = {}
        self._trees: list[ttk.Treeview] = []
        self.sort_key, self.sort_reverse = "student_id", False
        root.title(
            f"成绩管理系统 · {user.username}（{'管理员' if user.is_admin else '学生'}）"
        )
        root.geometry("1360x840")
        root.minsize(1120, 680)
        self._build_header()
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        if user.is_admin:
            self._build_manage_tab()
            self._build_analysis_tab()
            self._build_failed_tab()
        self._build_report_tab()
        self._build_system_tab()
        if user.is_admin:
            self.refresh_all()
        else:
            self._sync_student_semesters()

    # ---------- 头部 ----------
    def _build_header(self) -> None:
        header = ttk.Frame(self.root, padding=(16, 12, 16, 4))
        header.pack(fill="x")
        ttk.Label(header, text="成绩管理系统", style="Title.TLabel").pack(side="left")
        scheme_key = services.get_active_gpa_scheme(self.db)
        self.role_badge = ttk.Label(
            header,
            text=f"  {self.user.username} · {'管理员' if self.user.is_admin else '学生'}  |  "
            f"GPA：{GPA_SCHEMES[scheme_key]['label']}",
            style="Subtitle.TLabel",
        )
        self.role_badge.pack(side="left", pady=(8, 0))
        ttk.Label(header, text="主题").pack(side="right", padx=(8, 4))
        self.theme_combo = ttk.Combobox(
            header,
            state="readonly",
            width=24,
            values=[t.label for t in THEMES.values()],
        )
        self.theme_combo.set(self.theme.label)
        self.theme_combo.pack(side="right")
        self.theme_combo.bind("<<ComboboxSelected>>", self._switch_theme)

    def _update_header_badge(self) -> None:
        scheme_key = services.get_active_gpa_scheme(self.db)
        self.role_badge.configure(
            text=f"  {self.user.username} · {'管理员' if self.user.is_admin else '学生'}  |  "
            f"GPA：{GPA_SCHEMES[scheme_key]['label']}"
        )

    def _switch_theme(self, _event=None) -> None:
        label = self.theme_combo.get()
        theme = next(t for t in THEMES.values() if t.label == label)
        self.theme = theme
        apply_theme(self.root, theme)
        self.toast.set_theme(theme)
        self.db.set_setting("theme", theme.name)
        self._restyle_tree()
        if self.user.is_admin:
            self.refresh_charts()
        if self._current_report_sid():
            self._show_report(self._current_report_sid(), quiet=True)
        self.toast.show(f"已切换主题：{theme.label}", "success")

    def _restyle_tree(self) -> None:
        for tree in self._trees:
            tree.tag_configure(
                "failed", background=self.theme.danger_bg, foreground=self.theme.danger
            )
            tree.tag_configure("alt", background=self.theme.surface_alt)
            tree.tag_configure(
                "self_row",
                background=self.theme.selected_bg,
                foreground=self.theme.selected_fg,
            )

    # ---------- 成绩管理 ----------
    def _build_manage_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(tab, text="成绩管理")

        cards = ttk.Frame(tab)
        cards.pack(fill="x", pady=(0, 10))
        self.cards = {}
        for key, title in (
            ("students", "学生人数"),
            ("records", "成绩记录"),
            ("mean", "平均分"),
            ("pass_rate", "及格率 %"),
            ("fail", "挂科人次"),
        ):
            card = StatCard(cards, title, self.theme)
            card.pack(side="left", fill="x", expand=True, padx=(0, 8))
            self.cards[key] = card

        toolbar = ttk.Frame(tab)
        toolbar.pack(fill="x", pady=(0, 8))
        ttk.Label(toolbar, text="搜索").pack(side="left")
        self.search_var = tk.StringVar()
        search = ttk.Entry(toolbar, textvariable=self.search_var, width=16)
        search.pack(side="left", padx=(4, 8))
        search.bind("<KeyRelease>", lambda _e: self._on_filter())
        ttk.Label(toolbar, text="课程").pack(side="left")
        self.course_filter = ttk.Combobox(toolbar, state="readonly", width=13)
        self.course_filter.pack(side="left", padx=(4, 8))
        self.course_filter.bind("<<ComboboxSelected>>", lambda _e: self._on_filter())
        ttk.Label(toolbar, text="学期").pack(side="left")
        self.semester_filter = ttk.Combobox(toolbar, state="readonly", width=12)
        self.semester_filter.pack(side="left", padx=(4, 8))
        self.semester_filter.bind("<<ComboboxSelected>>", lambda _e: self._on_filter())
        for text, cmd in (
            ("导入", self._import),
            ("导出 CSV", lambda: self._export("csv")),
            ("导出 Excel", lambda: self._export("xlsx")),
            ("示例数据", self._sample),
            ("权重设置", self._weights),
            ("撤销", self._undo),
        ):
            ttk.Button(toolbar, text=text, command=cmd).pack(side="right", padx=(4, 0))

        body = ttk.Frame(tab)
        body.pack(fill="both", expand=True)
        self.tree = self._make_tree(body)
        self._trees.append(self.tree)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        form = ttk.Labelframe(body, text="录入 / 编辑", padding=(12, 8))
        form.pack(side="right", fill="y", padx=(12, 0))
        self.form_vars = {}
        fields = [
            ("student_id", "学号"),
            ("name", "姓名"),
            ("course", "课程"),
            ("semester", "学期"),
            ("regular_score", "平时分"),
            ("final_score", "期末分"),
        ]
        for key, label in fields:
            ttk.Label(form, text=label).pack(anchor="w")
            var = tk.StringVar(value=DEFAULT_SEMESTER if key == "semester" else "")
            ttk.Entry(form, textvariable=var, width=21).pack(fill="x", pady=(1, 5))
            self.form_vars[key] = var
        ttk.Button(
            form, text="保存成绩", style="Accent.TButton", command=self._save_grade
        ).pack(fill="x", pady=(4, 4))
        ttk.Button(
            form, text="删除选中", style="Danger.TButton", command=self._delete_grade
        ).pack(fill="x", pady=(0, 4))
        ttk.Button(form, text="清空表单", command=self._clear_form).pack(fill="x")

        self.paginator = Paginator(tab, self.config.page_size, self._render_rows)
        self.paginator.pack(anchor="w", pady=(8, 0))

    def _make_tree(self, parent) -> ttk.Treeview:
        frame = ttk.Frame(parent)
        frame.pack(side="left", fill="both", expand=True)
        tree = ttk.Treeview(
            frame,
            columns=[c[0] for c in COLUMNS],
            show="headings",
            selectmode="browse",
        )
        for key, title, width in COLUMNS:
            tree.heading(key, text=title, command=lambda k=key: self._sort(k))
            tree.column(key, width=width, anchor="center")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        tree.tag_configure(
            "failed", background=self.theme.danger_bg, foreground=self.theme.danger
        )
        tree.tag_configure("alt", background=self.theme.surface_alt)
        return tree

    def _sort_key_fn(self, r: dict):
        if self.sort_key == "level":
            val = r.get("total_score")
        else:
            val = r.get(self.sort_key)
        return (val is None, val)

    def _sort(self, key: str) -> None:
        if self.sort_key == key:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_key, self.sort_reverse = key, False
        self.rows.sort(key=self._sort_key_fn, reverse=self.sort_reverse)
        self._render_rows()

    def _on_filter(self) -> None:
        self.paginator.reset()
        self.refresh_rows()

    def refresh_rows(self) -> None:
        course = self.course_filter.get()
        semester = self.semester_filter.get()
        self.rows = self.db.query_grades(
            keyword=self.search_var.get().strip(),
            course="" if course == "全部课程" else course,
            semester="" if semester == "全部学期" else semester,
        )
        self.rows.sort(key=self._sort_key_fn, reverse=self.sort_reverse)
        self.paginator.set_total(len(self.rows))
        self._render_rows()

    def _render_rows(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self._iid_map.clear()
        for i, r in enumerate(self.paginator.slice(self.rows)):
            tags = []
            if r["total_score"] < 60:
                tags.append("failed")
            elif i % 2:
                tags.append("alt")
            iid = f"g_{i}"
            self._iid_map[iid] = (r["student_id"], r["course"], r["semester"])
            self.tree.insert(
                "",
                "end",
                iid=iid,
                values=[
                    r["student_id"],
                    r["name"],
                    r["course"],
                    r["semester"],
                    r["credits"],
                    r["regular_score"],
                    r["final_score"],
                    r["total_score"],
                    score_level(r["total_score"]),
                ],
                tags=tags,
            )

    def _on_select(self, _event=None) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        values = self.tree.item(selected[0], "values")
        for key, value in zip([c[0] for c in COLUMNS], values, strict=False):
            if key in self.form_vars:
                self.form_vars[key].set(str(value))

    def _clear_form(self) -> None:
        for key, var in self.form_vars.items():
            var.set(DEFAULT_SEMESTER if key == "semester" else "")

    def _save_grade(self) -> None:
        v = {k: var.get().strip() for k, var in self.form_vars.items()}
        if not all(v[k] for k in ("student_id", "name", "course")):
            self.toast.show("学号、姓名、课程不能为空", "warning")
            return
        try:
            regular, final = float(v["regular_score"]), float(v["final_score"])
            if not (0 <= regular <= 100 and 0 <= final <= 100):
                raise ValueError
        except ValueError:
            self.toast.show("平时分与期末分必须是 0-100 的数字", "error")
            return
        with self.db.transaction():
            self.db.create_snapshot(
                f"编辑成绩 {v['student_id']} {v['course']}", actor=self.user.username
            )
            total = self.db.upsert_grade(
                v["student_id"],
                v["name"],
                v["course"],
                regular,
                final,
                semester=v["semester"] or DEFAULT_SEMESTER,
            )
            self.db.ensure_student_account(v["student_id"], v["name"])
            self.db.log(
                self.user.username,
                "保存成绩",
                f"{v['student_id']} {v['course']} 总评 {total}",
            )
        self.toast.show(f"已保存：{v['name']} {v['course']} 总评 {total}", "success")
        self.refresh_all()

    def _delete_grade(self) -> None:
        selected = self.tree.selection()
        if not selected or selected[0] not in self._iid_map:
            self.toast.show("请先选中一行成绩", "warning")
            return
        sid, course, semester = self._iid_map[selected[0]]
        if not messagebox.askyesno("确认删除", f"删除 {sid} 的 {course}（{semester}）成绩？"):
            return
        with self.db.transaction():
            self.db.create_snapshot(
                f"删除成绩 {sid} {course}", actor=self.user.username
            )
            self.db.delete_grade(sid, course, semester)
            self.db.log(self.user.username, "删除成绩", f"{sid} {course} {semester}")
        self.toast.show("已删除（可点「撤销」恢复）", "success")
        self.refresh_all()

    def _undo(self) -> None:
        try:
            snap = self.db.undo_last_snapshot(actor=self.user.username)
        except UndoError as e:
            self.toast.show(str(e), "warning")
            return
        self.toast.show(
            f"已撤销「{snap.label}」，恢复至 {snap.grade_count} 条成绩", "success"
        )
        self.refresh_all()

    def _import(self) -> None:
        path = filedialog.askopenfilename(
            title="选择导入文件",
            filetypes=[("成绩文件", "*.csv *.txt *.xlsx *.xls"), ("所有文件", "*.*")],
        )
        if not path:
            return
        preview = services.preview_import(path)
        if preview["ok"] == 0:
            show_import_report(self.root, preview)
            return
        if not messagebox.askyesno(
            "导入预览", format_import_report(preview, preview=True) + "\n\n确认导入？"
        ):
            return
        result = services.import_file(self.db, path, actor=self.user.username)
        show_import_report(self.root, result)
        self.refresh_all()

    def _export(self, kind: str) -> None:
        if not self.rows:
            self.toast.show("当前没有可导出的成绩", "warning")
            return
        ext = ".csv" if kind == "csv" else ".xlsx"
        path = filedialog.asksaveasfilename(
            title="导出成绩",
            defaultextension=ext,
            filetypes=[("CSV 文件", "*.csv")]
            if kind == "csv"
            else [("Excel 文件", "*.xlsx")],
        )
        if not path:
            return
        try:
            if kind == "csv":
                services.export_csv(self.rows, path)
            else:
                services.export_xlsx(self.rows, path)
        except ImportError:
            self.toast.show("未安装 openpyxl，请改用导出 CSV", "error")
            return
        self.db.log(self.user.username, f"导出{kind.upper()}", f"{len(self.rows)} 条")
        self.toast.show(f"已导出 {len(self.rows)} 条到 {path}", "success")

    def _sample(self) -> None:
        if self.db.count_grades() and not messagebox.askyesno(
            "生成示例数据", "将写入 24 名虚构学生的示例成绩（支持一键撤销），继续？"
        ):
            return
        count = services.generate_sample_data(self.db)
        self.toast.show(f"已生成 {count} 条示例成绩", "success")
        self.refresh_all()

    def _weights(self) -> None:
        WeightDialog(
            self.root,
            self.db,
            self.theme,
            actor=self.user.username,
            on_saved=lambda msg: (self.toast.show(msg, "success"), self.refresh_all()),
        )

    # ---------- 数据分析与试卷质量诊断 ----------
    def _build_analysis_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(tab, text="数据分析")

        top_bar = ttk.Frame(tab)
        top_bar.pack(fill="x", pady=(0, 8))
        ttk.Label(top_bar, text="学期范围").pack(side="left")
        self.analysis_semester = ttk.Combobox(
            top_bar, state="readonly", width=15, values=["全部学期"]
        )
        self.analysis_semester.set("全部学期")
        self.analysis_semester.pack(side="left", padx=(6, 14))
        self.analysis_semester.bind(
            "<<ComboboxSelected>>", lambda _e: self.refresh_charts()
        )
        ttk.Label(top_bar, text="分析课程").pack(side="left")
        self.analysis_course = ttk.Combobox(
            top_bar, state="readonly", width=18, values=["全部课程"]
        )
        self.analysis_course.set("全部课程")
        self.analysis_course.pack(side="left", padx=(6, 14))
        self.analysis_course.bind(
            "<<ComboboxSelected>>", lambda _e: self.refresh_charts()
        )
        self.anomaly_label = ttk.Label(top_bar, text="", style="Muted.TLabel")
        self.anomaly_label.pack(side="right")

        self.stats_tree = ttk.Treeview(
            tab,
            show="headings",
            height=7,
            columns=[
                "course",
                "count",
                "mean",
                "median",
                "stdev",
                "max",
                "min",
                "pass_rate",
                "excellent_rate",
                "fail",
                "discrimination",
                "diagnosis",
            ],
        )
        for key, title, width in [
            ("course", "课程（点击联动下图）", 150),
            ("count", "人数", 55),
            ("mean", "平均分", 72),
            ("median", "中位数", 72),
            ("stdev", "标准差", 72),
            ("max", "最高", 60),
            ("min", "最低", 60),
            ("pass_rate", "及格率%", 76),
            ("excellent_rate", "优秀率%", 76),
            ("fail", "挂科", 55),
            ("discrimination", "区分度D", 76),
            ("diagnosis", "命题质量诊断", 125),
        ]:
            self.stats_tree.heading(key, text=title)
            self.stats_tree.column(key, width=width, anchor="center")
        self.stats_tree.pack(fill="x", pady=(0, 10))
        self.stats_tree.bind("<<TreeviewSelect>>", self._on_stats_select)
        self._trees.append(self.stats_tree)

        self._analysis_syncing = False
        self.chart_frame = ttk.Frame(tab)
        self.chart_frame.pack(fill="both", expand=True)

    def _on_stats_select(self, _event=None) -> None:
        if self._analysis_syncing:
            return
        selection = self.stats_tree.selection()
        if not selection:
            return
        course = self.stats_tree.item(selection[0], "values")[0]
        if course and course != self.analysis_course.get():
            self.analysis_course.set(course)
            self.refresh_charts()

    def refresh_charts(self) -> None:
        if not self.user.is_admin:
            return
        sem_val = self.analysis_semester.get()
        semester = "" if sem_val in ("", "全部学期") else sem_val
        stats = services.course_stats(self.db, semester=semester)
        courses = ["全部课程"] + [s["course"] for s in stats]
        selected = self.analysis_course.get()
        if selected not in courses:
            selected = "全部课程"
        self.analysis_course.configure(values=courses)
        self.analysis_course.set(selected)
        course = "" if selected == "全部课程" else selected

        self._analysis_syncing = True
        try:
            self.stats_tree.delete(*self.stats_tree.get_children())
            for i, s in enumerate(stats):
                tags = ("failed",) if s["pass_rate"] < 65 else (("alt",) if i % 2 else ())
                self.stats_tree.insert(
                    "",
                    "end",
                    iid=s["course"],
                    tags=tags,
                    values=[
                        s["course"],
                        s["count"],
                        s["mean"],
                        s["median"],
                        s["stdev"],
                        s["max"],
                        s["min"],
                        s["pass_rate"],
                        s["excellent_rate"],
                        s["fail_count"],
                        f"{s['discrimination']:.2f}",
                        s["diagnosis"],
                    ],
                )
            if course and self.stats_tree.exists(course):
                self.stats_tree.selection_set(course)
                self.stats_tree.see(course)
        finally:
            self._analysis_syncing = False

        anomalies = services.detect_score_anomalies(
            self.db, course=course, semester=semester
        )
        self.anomaly_label.configure(
            text=f"平时—期末分差≥25分异常记录：{len(anomalies)} 条"
        )

        for child in self.chart_frame.winfo_children():
            child.destroy()
        dist = services.score_distribution(self.db, course=course, semester=semester)
        rows = self.db.query_grades(course=course, semester=semester)
        figures = [
            charts.score_distribution_figure(
                [r["total_score"] for r in rows],
                self.theme,
                title=f"分数段分布 · {dist['label']}（{dist['count']} 人）",
            ),
            charts.course_average_figure(
                stats, self.theme, highlight_course=course
            ),
            charts.regular_vs_final_figure(rows, self.theme),
        ]
        for fig in figures:
            canvas = FigureCanvasTkAgg(fig, master=self.chart_frame)
            canvas.draw()
            canvas.get_tk_widget().pack(
                side="left", fill="both", expand=True, padx=4
            )

    # ---------- 挂科预警 ----------
    def _build_failed_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(tab, text="挂科预警")
        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Label(bar, text="学期").pack(side="left")
        self.failed_semester = ttk.Combobox(
            bar, state="readonly", width=15, values=["全部学期"]
        )
        self.failed_semester.set("全部学期")
        self.failed_semester.pack(side="left", padx=(6, 12))
        self.failed_semester.bind(
            "<<ComboboxSelected>>", lambda _e: self.refresh_failed()
        )
        ttk.Label(bar, text="课程").pack(side="left")
        self.failed_course = ttk.Combobox(bar, state="readonly", width=18)
        self.failed_course.pack(side="left", padx=(6, 12))
        self.failed_course.bind(
            "<<ComboboxSelected>>", lambda _e: self.refresh_failed()
        )
        self.failed_summary = ttk.Label(bar, text="", style="Muted.TLabel")
        self.failed_summary.pack(side="left")
        self.failed_tree = self._make_tree(tab)
        self._trees.append(self.failed_tree)

    def refresh_failed(self) -> None:
        course = self.failed_course.get()
        semester = self.failed_semester.get()
        rows = services.failed_students(
            self.db,
            course="" if course in ("", "全部课程") else course,
            semester="" if semester in ("", "全部学期") else semester,
        )
        self.failed_summary.configure(text=f"共 {len(rows)} 人次挂科（总评 < 60）")
        self.failed_tree.delete(*self.failed_tree.get_children())
        for r in rows:
            self.failed_tree.insert(
                "",
                "end",
                tags=("failed",),
                values=[
                    r["student_id"],
                    r["name"],
                    r["course"],
                    r["semester"],
                    r["credits"],
                    r["regular_score"],
                    r["final_score"],
                    r["total_score"],
                    score_level(r["total_score"]),
                ],
            )

    # ---------- 成绩单与排名 ----------
    def _build_report_tab(self) -> None:
        title = "成绩单与排名" if self.user.is_admin else "我的成绩单"
        tab = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(tab, text=title)
        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=(0, 8))
        if self.user.is_admin:
            ttk.Label(bar, text="学号").pack(side="left")
            self.report_sid = ttk.Entry(bar, width=15)
            self.report_sid.pack(side="left", padx=(6, 8))
            self.report_sid.bind("<Return>", lambda _e: self._show_report())
            ttk.Button(
                bar, text="查询成绩单", style="Accent.TButton", command=self._show_report
            ).pack(side="left", padx=(0, 10))
        ttk.Label(bar, text="学期").pack(side="left")
        self.report_semester = ttk.Combobox(
            bar, state="readonly", width=14, values=["全部学期"]
        )
        self.report_semester.set("全部学期")
        self.report_semester.pack(side="left", padx=(6, 10))
        self.report_semester.bind(
            "<<ComboboxSelected>>", lambda _e: self._on_report_semester_change()
        )

        ttk.Button(
            bar, text="导出 HTML 成绩单", command=self._export_transcript
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            bar, text="目标 GPA 模拟器", command=self._open_gpa_simulator
        ).pack(side="right")

        self.report_summary = ttk.Label(bar, text="", style="Subtitle.TLabel")
        self.report_summary.pack(side="left", padx=(8, 0))

        body = ttk.Frame(tab)
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body)
        left.pack(side="left", fill="both", expand=True)
        ttk.Label(left, text="个人成绩单", style="Subtitle.TLabel").pack(anchor="w")
        self.report_tree = ttk.Treeview(
            left,
            show="headings",
            height=10,
            columns=[
                "semester",
                "course",
                "credits",
                "regular",
                "final",
                "total",
                "gpa",
                "level",
            ],
        )
        for key, text, width in [
            ("semester", "学期", 105),
            ("course", "课程", 145),
            ("credits", "学分", 55),
            ("regular", "平时", 65),
            ("final", "期末", 65),
            ("total", "总评", 65),
            ("gpa", "绩点", 65),
            ("level", "等级", 65),
        ]:
            self.report_tree.heading(key, text=text)
            self.report_tree.column(key, width=width, anchor="center")
        self.report_tree.tag_configure(
            "failed", background=self.theme.danger_bg, foreground=self.theme.danger
        )
        self.report_tree.pack(fill="both", expand=True, pady=(4, 10))
        self._trees.append(self.report_tree)

        rank_caption = (
            "班级排名（按加权 GPA，双击任意学生查看成绩单）"
            if self.user.is_admin
            else "班级排名（按加权 GPA · 其他同学信息已脱敏保护）"
        )
        ttk.Label(left, text=rank_caption, style="Subtitle.TLabel").pack(anchor="w")
        self.rank_tree = ttk.Treeview(
            left,
            show="headings",
            height=10,
            columns=["rank", "student_id", "name", "avg", "gpa", "failed"],
        )
        for key, text, width in [
            ("rank", "名次", 65),
            ("student_id", "学号", 115),
            ("name", "姓名", 95),
            ("avg", "平均分", 85),
            ("gpa", "GPA", 80),
            ("failed", "挂科", 60),
        ]:
            self.rank_tree.heading(key, text=text)
            self.rank_tree.column(key, width=width, anchor="center")
        self.rank_tree.tag_configure(
            "self_row",
            background=self.theme.selected_bg,
            foreground=self.theme.selected_fg,
        )
        if self.user.is_admin:
            self.rank_tree.bind("<Double-1>", self._on_rank_double_click)
        self.rank_tree.pack(fill="both", expand=True, pady=(4, 0))
        self._trees.append(self.rank_tree)

        self.radar_frame = ttk.Frame(body)
        self.radar_frame.pack(side="right", fill="both", expand=True, padx=(12, 0))
        if not self.user.is_admin:
            self._show_report(self.user.student_id or self.user.username, quiet=True)
        else:
            self._refresh_ranking()

    def _current_report_sid(self) -> str:
        if not self.user.is_admin:
            return self.user.student_id or self.user.username
        return self.report_sid.get().strip()

    def _active_report_semester(self) -> str:
        val = self.report_semester.get()
        return "" if val in ("", "全部学期") else val

    def _on_report_semester_change(self) -> None:
        self._refresh_ranking()
        sid = self._current_report_sid()
        if sid:
            self._show_report(sid, quiet=True)

    def _on_rank_double_click(self, _event=None) -> None:
        sel = self.rank_tree.selection()
        if not sel:
            return
        sid = self.rank_tree.item(sel[0], "values")[1]
        self.report_sid.delete(0, "end")
        self.report_sid.insert(0, str(sid))
        self._show_report(str(sid))

    def _refresh_ranking(self) -> None:
        self.rank_tree.delete(*self.rank_tree.get_children())
        viewer = (
            "" if self.user.is_admin else (self.user.student_id or self.user.username)
        )
        sem = self._active_report_semester()
        for i, s in enumerate(
            services.class_ranking(self.db, semester=sem, viewer_student_id=viewer),
            start=1,
        ):
            rank_label = f"★ {i}" if s["is_self"] else str(i)
            tags = ("self_row",) if s["is_self"] else ()
            self.rank_tree.insert(
                "",
                "end",
                tags=tags,
                values=[
                    rank_label,
                    s["student_id"],
                    s["name"],
                    s["avg"],
                    s["gpa"],
                    s["failed"],
                ],
            )

    def _show_report(self, student_id: str | None = None, quiet: bool = False) -> None:
        sid = student_id or self._current_report_sid()
        if not sid:
            if not quiet:
                self.toast.show("请输入学号（或双击下方排名表任意学生）", "warning")
            return
        sem = self._active_report_semester()
        report = services.student_report(self.db, sid, semester=sem)
        if not report["rows"]:
            if not quiet:
                self.toast.show(f"未找到学号 {sid} 在该学期的成绩", "warning")
            return
        self.report_summary.configure(
            text=f"{report['name']}（{sid}）· 均分 {report['avg']} · "
            f"GPA {report['gpa']} · 排名 {report['rank']}/{report['class_size']} · "
            f"学分 {report['earned_credits']}/{report['total_credits']}"
        )
        self.report_tree.delete(*self.report_tree.get_children())
        for r in report["rows"]:
            self.report_tree.insert(
                "",
                "end",
                tags=("failed",) if r["total_score"] < 60 else (),
                values=[
                    r["semester"],
                    r["course"],
                    r["credits"],
                    r["regular_score"],
                    r["final_score"],
                    r["total_score"],
                    r["gpa"],
                    r["level"],
                ],
            )
        self._refresh_ranking()
        stats = {
            s["course"]: s["mean"]
            for s in services.course_stats(self.db, semester=sem)
        }
        labels = [r["course"] for r in report["rows"]]
        fig = charts.radar_figure(
            labels,
            [r["total_score"] for r in report["rows"]],
            self.theme,
            compare=[stats.get(c, 0) for c in labels],
        )
        for child in self.radar_frame.winfo_children():
            child.destroy()
        canvas = FigureCanvasTkAgg(fig, master=self.radar_frame)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True)

    def _open_gpa_simulator(self) -> None:
        sid = self._current_report_sid()
        if not sid:
            self.toast.show("请先输入或查询要模拟的学号", "warning")
            return
        if not self.db.query_grades(student_id=sid):
            self.toast.show(f"未找到学号 {sid} 的成绩记录", "warning")
            return
        GpaSimulatorDialog(self.root, self.db, sid, self.theme)

    def _export_transcript(self) -> None:
        sid = self._current_report_sid()
        if not sid:
            self.toast.show("请先输入并查询要导出的学号", "warning")
            return
        path = filedialog.asksaveasfilename(
            title="导出可打印 HTML 成绩单",
            initialfile=f"transcript_{sid}.html",
            defaultextension=".html",
            filetypes=[("HTML 成绩单", "*.html")],
        )
        if not path:
            return
        try:
            out = services.export_transcript_html(
                self.db, sid, path, semester=self._active_report_semester()
            )
        except GradeManagerError as e:
            self.toast.show(str(e), "error")
            return
        self.db.log(self.user.username, "导出成绩单", f"{sid} -> {out.name}")
        self.toast.show(f"成绩单已导出：{out}", "success")
        if messagebox.askyesno(
            "导出成功", "已在本地生成可打印 HTML 成绩单，是否立即用浏览器打开预览？"
        ):
            webbrowser.open(out.resolve().as_uri())

    # ---------- 系统 ----------
    def _build_system_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(tab, text="系统")
        actions = ttk.Labelframe(tab, text="账号、GPA 标准与数据维护", padding=12)
        actions.pack(fill="x", pady=(0, 12))
        ttk.Button(
            actions,
            text="修改密码",
            command=lambda: ChangePasswordDialog(
                self.root,
                self.db,
                self.user.username,
                lambda msg: self.toast.show(msg, "success"),
            ),
        ).pack(side="left", padx=(0, 8))

        if self.user.is_admin:
            ttk.Button(actions, text="备份数据库", command=self._backup).pack(
                side="left", padx=(0, 8)
            )
            ttk.Button(actions, text="恢复数据库", command=self._restore).pack(
                side="left", padx=(0, 8)
            )
            ttk.Button(actions, text="撤销最近操作", command=self._undo).pack(
                side="left", padx=(0, 8)
            )
            ttk.Button(
                actions,
                text="清空全部成绩",
                style="Danger.TButton",
                command=self._clear_all,
            ).pack(side="left", padx=(0, 16))

        ttk.Label(actions, text="GPA 算法标准").pack(side="left", padx=(8, 4))
        self._gpa_label_to_key = {v["label"]: k for k, v in GPA_SCHEMES.items()}
        self.gpa_combo = ttk.Combobox(
            actions,
            state="readonly",
            width=24,
            values=list(self._gpa_label_to_key.keys()),
        )
        cur_scheme = services.get_active_gpa_scheme(self.db)
        self.gpa_combo.set(GPA_SCHEMES[cur_scheme]["label"])
        if not self.user.is_admin:
            self.gpa_combo.configure(state="disabled")
        self.gpa_combo.pack(side="left")
        self.gpa_combo.bind("<<ComboboxSelected>>", self._switch_gpa_scheme)

        if self.user.is_admin:
            ttk.Label(tab, text="操作审计日志", style="Subtitle.TLabel").pack(anchor="w")
            self.log_tree = ttk.Treeview(
                tab, show="headings", columns=["ts", "actor", "action", "detail"]
            )
            for key, text, width in [
                ("ts", "时间", 170),
                ("actor", "操作人", 110),
                ("action", "操作", 140),
                ("detail", "详情", 540),
            ]:
                self.log_tree.heading(key, text=text)
                self.log_tree.column(key, width=width, anchor="w")
            self.log_tree.pack(fill="both", expand=True, pady=(4, 8))
            ttk.Button(tab, text="刷新日志", command=self.refresh_logs).pack(anchor="w")
            self.refresh_logs()

    def _switch_gpa_scheme(self, _event=None) -> None:
        key = self._gpa_label_to_key.get(self.gpa_combo.get(), "standard_4")
        services.set_active_gpa_scheme(self.db, key, actor=self.user.username)
        self._update_header_badge()
        self._refresh_ranking()
        if self._current_report_sid():
            self._show_report(self._current_report_sid(), quiet=True)
        if hasattr(self, "log_tree"):
            self.refresh_logs()
        self.toast.show(f"已切换为：{GPA_SCHEMES[key]['label']}", "success")

    def refresh_logs(self) -> None:
        self.log_tree.delete(*self.log_tree.get_children())
        for log in self.db.recent_logs():
            self.log_tree.insert(
                "",
                "end",
                values=[log["ts"], log["actor"], log["action"], log["detail"] or ""],
            )

    def _backup(self) -> None:
        path = filedialog.asksaveasfilename(
            title="备份数据库",
            defaultextension=".db",
            filetypes=[("SQLite 数据库", "*.db")],
        )
        if path:
            services.backup_db(self.db, path)
            self.toast.show(f"已备份到 {path}", "success")
            self.refresh_logs()

    def _restore(self) -> None:
        path = filedialog.askopenfilename(
            title="选择备份文件", filetypes=[("SQLite 数据库", "*.db")]
        )
        if not path:
            return
        if not messagebox.askyesno("确认恢复", "恢复将覆盖当前全部数据，继续？"):
            return
        try:
            services.restore_db(self.db, path)
        except Exception as e:
            self.toast.show(f"恢复失败：{e}", "error")
            return
        self.toast.show("数据库已恢复", "success")
        self.refresh_all()

    def _clear_all(self) -> None:
        if messagebox.askyesno("确认清空", "将删除全部成绩记录（支持一键撤销），继续？"):
            with self.db.transaction():
                self.db.create_snapshot("清空全部成绩", actor=self.user.username)
                self.db.clear_grades()
                self.db.log(self.user.username, "清空全部成绩")
            self.toast.show("已清空（可点「撤销」恢复）", "success")
            self.refresh_all()

    def _sync_student_semesters(self) -> None:
        semesters = ["全部学期"] + self.db.all_semesters()
        cur = self.report_semester.get()
        self.report_semester.configure(values=semesters)
        self.report_semester.set(cur if cur in semesters else "全部学期")

    # ---------- 刷新 ----------
    def refresh_all(self) -> None:
        courses = ["全部课程"] + self.db.all_courses()
        semesters = ["全部学期"] + self.db.all_semesters()
        for combo, values in (
            (self.course_filter, courses),
            (self.failed_course, courses),
            (self.semester_filter, semesters),
            (self.analysis_semester, semesters),
            (self.failed_semester, semesters),
            (self.report_semester, semesters),
        ):
            current = combo.get()
            combo.configure(values=values)
            combo.set(current if current in values else values[0])
        stats = services.overall_stats(self.db)
        self.cards["students"].set(stats["students"])
        self.cards["records"].set(stats["count"])
        self.cards["mean"].set(stats["mean"])
        self.cards["pass_rate"].set(stats["pass_rate"])
        self.cards["fail"].set(stats["fail_count"])
        self.refresh_rows()
        self.refresh_charts()
        self.refresh_failed()
        self._refresh_ranking()
        if self._current_report_sid():
            self._show_report(self._current_report_sid(), quiet=True)
        if hasattr(self, "log_tree"):
            self.refresh_logs()
