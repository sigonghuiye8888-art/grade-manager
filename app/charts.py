"""图表层：matplotlib Figure 工厂，配色与当前主题一致。

只负责生成 Figure 或导出 SVG，不碰 Tkinter 控件，便于无头测试与嵌入 HTML 成绩单。
"""
from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

from .theme import Theme  # noqa: E402
from .utils import distribution  # noqa: E402

plt.rcParams["font.sans-serif"] = [
    "Microsoft YaHei",
    "PingFang SC",
    "Noto Sans CJK SC",
    "SimHei",
    "DejaVu Sans",
]
plt.rcParams["axes.unicode_minus"] = False


def _style_ax(fig: Figure, ax, theme: Theme, title: str) -> None:
    fig.patch.set_facecolor(theme.surface)
    ax.set_facecolor(theme.surface)
    ax.set_title(title, color=theme.text, fontsize=11.5, fontweight="bold")
    ax.tick_params(colors=theme.muted, labelsize=9)
    for spine in ax.spines.values():
        spine.set_color(theme.border)
    ax.grid(axis="y", color=theme.border, linewidth=0.6, alpha=0.7)
    ax.set_axisbelow(True)


def score_distribution_figure(
    scores: list[float], theme: Theme, title: str = "分数段分布"
) -> Figure:
    fig = Figure(figsize=(3.8, 2.85), dpi=96)
    ax = fig.add_subplot(111)
    buckets = distribution(scores)
    labels = [b[0] for b in buckets]
    counts = [b[1] for b in buckets]
    colors = [theme.danger] + [
        theme.chart_colors[i % len(theme.chart_colors)] for i in range(4)
    ]
    bars = ax.bar(labels, counts, color=colors, width=0.62, edgecolor=theme.surface)
    for bar, c in zip(bars, counts, strict=False):
        if c:
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                c + 0.15,
                str(c),
                ha="center",
                color=theme.text,
                fontsize=9,
            )
    ax.set_ylabel("人数", color=theme.muted)
    _style_ax(fig, ax, theme, title)
    fig.tight_layout()
    return fig


def course_average_figure(
    stats: list[dict],
    theme: Theme,
    title: str = "各课程平均分",
    highlight_course: str = "",
) -> Figure:
    """各课程平均分横向柱状图（支持单课程联动高亮）。"""
    fig = Figure(figsize=(4.1, 2.85), dpi=96)
    ax = fig.add_subplot(111)
    courses = [s["course"] for s in stats]
    means = [s["mean"] for s in stats]
    colors = [
        theme.chart_colors[i % len(theme.chart_colors)] for i in range(len(courses))
    ]
    bars = ax.barh(courses[::-1], means[::-1], color=colors[::-1], height=0.58)
    highlight = highlight_course if highlight_course in courses else ""
    for bar, course in zip(bars, courses[::-1], strict=False):
        if highlight and course != highlight:
            bar.set_alpha(0.28)
        elif highlight:
            bar.set_edgecolor(theme.text)
            bar.set_linewidth(1.4)
    ax.axvline(60, color=theme.danger, linestyle="--", linewidth=1.2, label="及格线 60")
    for bar, course, m in zip(bars, courses[::-1], means[::-1], strict=False):
        ax.text(
            m + 1,
            bar.get_y() + bar.get_height() / 2,
            f"{m:.1f}",
            va="center",
            color=theme.text,
            fontsize=9,
            fontweight="bold" if course == highlight else "normal",
        )
    ax.set_xlim(0, 116)
    ax.legend(frameon=False, labelcolor=theme.muted, fontsize=8, loc="upper right")
    _style_ax(fig, ax, theme, title)
    fig.tight_layout()
    return fig


def regular_vs_final_figure(
    rows: list[dict],
    theme: Theme,
    threshold: float = 25.0,
    title: str = "平时 vs 期末分差检测",
) -> Figure:
    """平时分—期末分相关性与异常分差散点图（|平时-期末| >= threshold 高亮告警）。"""
    fig = Figure(figsize=(3.7, 2.85), dpi=96)
    ax = fig.add_subplot(111)
    normal_x, normal_y, anom_x, anom_y = [], [], [], []
    for r in rows:
        reg, fin = r["regular_score"], r["final_score"]
        if abs(reg - fin) >= threshold:
            anom_x.append(reg)
            anom_y.append(fin)
        else:
            normal_x.append(reg)
            normal_y.append(fin)
    ax.plot([0, 100], [0, 100], color=theme.border, linestyle="--", linewidth=1.0)
    if normal_x:
        ax.scatter(
            normal_x,
            normal_y,
            color=theme.accent,
            alpha=0.65,
            s=28,
            label=f"正常 ({len(normal_x)})",
        )
    if anom_x:
        ax.scatter(
            anom_x,
            anom_y,
            color=theme.danger,
            alpha=0.9,
            s=42,
            marker="D",
            label=f"分差≥{int(threshold)} ({len(anom_x)})",
        )
    ax.set_xlim(0, 105)
    ax.set_ylim(0, 105)
    ax.set_xlabel("平时分", color=theme.muted, fontsize=9)
    ax.set_ylabel("期末分", color=theme.muted, fontsize=9)
    if normal_x or anom_x:
        ax.legend(frameon=False, labelcolor=theme.muted, fontsize=8, loc="lower right")
    _style_ax(fig, ax, theme, title)
    ax.grid(axis="both", color=theme.border, linewidth=0.6, alpha=0.6)
    fig.tight_layout()
    return fig


def radar_figure(
    labels: list[str],
    values: list[float],
    theme: Theme,
    title: str = "学科能力雷达图",
    compare: list[float] | None = None,
) -> Figure:
    """个人各科成绩雷达图，可选叠加班级平均对比。"""
    fig = Figure(figsize=(4.6, 3.8), dpi=105)
    ax = fig.add_subplot(111, polar=True)
    n = max(len(labels), 3)
    angles = np.linspace(0, 2 * np.pi, n, endpoint=False).tolist()
    vals = (values + [0] * n)[:n]
    closed_v = vals + vals[:1]
    closed_a = angles + angles[:1]
    ax.plot(closed_a, closed_v, color=theme.accent, linewidth=2, label="我的成绩")
    ax.fill(closed_a, closed_v, color=theme.accent, alpha=0.25)
    if compare:
        comp = (compare + [0] * n)[:n]
        ax.plot(
            closed_a,
            comp + comp[:1],
            color=theme.secondary,
            linewidth=1.6,
            linestyle="--",
            label="班级平均",
        )
    ax.set_xticks(angles)
    ax.set_xticklabels((labels + [""] * n)[:n], color=theme.text, fontsize=9)
    ax.set_ylim(0, 100)
    ax.set_yticks([20, 40, 60, 80, 100])
    ax.tick_params(colors=theme.muted, labelsize=8)
    ax.grid(color=theme.border)
    fig.patch.set_facecolor(theme.surface)
    ax.set_facecolor(theme.surface)
    ax.set_title(title, color=theme.text, fontsize=11.5, fontweight="bold", pad=18)
    ax.legend(
        frameon=False,
        labelcolor=theme.muted,
        fontsize=8,
        loc="upper right",
        bbox_to_anchor=(1.18, 1.12),
    )
    fig.tight_layout()
    return fig


def figure_to_svg(fig: Figure) -> str:
    """把 matplotlib Figure 渲染为内联 SVG 字符串（用于免外部依赖的 HTML 成绩单）。"""
    buf = io.StringIO()
    fig.savefig(buf, format="svg", bbox_inches="tight")
    svg = buf.getvalue()
    idx = svg.find("<svg")
    return svg[idx:] if idx >= 0 else svg
