"""通用工具：多校 GPA 引擎、教育统计指标（区分度/偏度）、脱敏与校验。纯函数，便于单测。"""
from __future__ import annotations

import math
import statistics

from .exceptions import ValidationError

# ---------- 多校 GPA 换算引擎 ----------
GPA_SCHEMES: dict[str, dict] = {
    "standard_4": {
        "label": "标准 4.0 分段制（默认）",
        "max_gpa": 4.0,
        "desc": "90→4.0 / 85→3.7 / 82→3.3 / 78→3.0 / 75→2.7 / 72→2.3 / 68→2.0 / 64→1.5 / 60→1.0",
    },
    "pku_4": {
        "label": "北大 4.0 连续算法",
        "max_gpa": 4.0,
        "desc": "GPA = 4 - 3×(100-分数)²/1600（分数≥60），连续平滑不卡档",
    },
    "five_point": {
        "label": "高校 5.0 绩点制",
        "max_gpa": 5.0,
        "desc": "GPA = 分数/10 - 5（分数≥60，如 95→4.5、85→3.5、60→1.0）",
    },
    "wes_4": {
        "label": "WES 留学 4.0 算法",
        "max_gpa": 4.0,
        "desc": "85-100→4.0 / 75-84→3.0 / 60-74→2.0 / <60→0",
    },
}

_STANDARD_4_TABLE = [
    (90, 4.0),
    (85, 3.7),
    (82, 3.3),
    (78, 3.0),
    (75, 2.7),
    (72, 2.3),
    (68, 2.0),
    (64, 1.5),
    (60, 1.0),
]


def score_to_gpa(score: float, scheme: str = "standard_4") -> float:
    """百分制 -> 绩点（支持 standard_4 / pku_4 / five_point / wes_4 四种主流高校标准）。"""
    if score < 60:
        return 0.0
    capped = min(float(score), 100.0)
    if scheme == "pku_4":
        return round(4.0 - 3.0 * ((100.0 - capped) ** 2) / 1600.0, 2)
    if scheme == "five_point":
        return round(capped / 10.0 - 5.0, 2)
    if scheme == "wes_4":
        if capped >= 85:
            return 4.0
        if capped >= 75:
            return 3.0
        return 2.0
    # 默认 standard_4
    for threshold, point in _STANDARD_4_TABLE:
        if capped >= threshold:
            return point
    return 0.0


def gpa_to_min_score(target_gpa: float, scheme: str = "standard_4") -> float | None:
    """反查达到目标绩点所需的最低百分制分数；超出该制式满分绩点时返回 None。"""
    meta = GPA_SCHEMES.get(scheme, GPA_SCHEMES["standard_4"])
    if target_gpa <= 0:
        return 0.0
    if target_gpa > meta["max_gpa"] + 1e-6:
        return None
    # 以 0.5 分为步长扫描 [60, 100]，确保对离散分段与连续公式均准确
    for half_step in range(120, 201):
        candidate = half_step / 2.0
        if score_to_gpa(candidate, scheme) + 1e-6 >= target_gpa:
            return round(candidate, 1)
    return None


def score_level(score: float) -> str:
    if score >= 90:
        return "优秀"
    if score >= 80:
        return "良好"
    if score >= 70:
        return "中等"
    if score >= 60:
        return "及格"
    return "不及格"


def weighted_total(regular: float, final: float, weight: float) -> float:
    """总评 = 平时分 * weight + 期末分 * (1 - weight)，保留 1 位小数。"""
    return round(regular * weight + final * (1 - weight), 1)


# ---------- 教育测量与描述统计 ----------
def _calc_skewness(scores: list[float], mean: float, stdev: float) -> float:
    if len(scores) < 3 or stdev <= 1e-9:
        return 0.0
    n = len(scores)
    m3 = sum(((s - mean) / stdev) ** 3 for s in scores) / n
    return round(m3, 2)


def _calc_discrimination(scores: list[float]) -> float:
    """教育测量学区分度 D = (前27%高分组均值 - 后27%低分组均值) / 100。"""
    n = len(scores)
    if n < 4:
        return 0.0
    k = max(1, round(n * 0.27))
    ordered = sorted(scores)
    low_mean = statistics.fmean(ordered[:k])
    high_mean = statistics.fmean(ordered[-k:])
    return round((high_mean - low_mean) / 100.0, 2)


def _diagnose_exam(
    count: int,
    mean: float,
    stdev: float,
    pass_rate: float,
    excellent_rate: float,
    skewness: float,
    discrimination: float,
) -> str:
    if count < 5:
        return "样本较少"
    if stdev >= 18 and pass_rate < 80 and excellent_rate >= 20:
        return "两极分化"
    if mean >= 86 or (excellent_rate >= 45 and pass_rate >= 95):
        return "偏易·高分集中"
    if mean < 65 or pass_rate < 65:
        return "偏难·挂科预警"
    if discrimination < 0.18 and stdev < 8:
        return "区分度偏低"
    if discrimination >= 0.28 and -0.8 <= skewness <= 0.8:
        return "正态·区分良好"
    return "分布均衡"


def describe(scores: list[float]) -> dict:
    """一组分数的描述统计与教育测量学诊断指标。空列表返回全零。"""
    if not scores:
        return {
            "count": 0,
            "mean": 0.0,
            "median": 0.0,
            "stdev": 0.0,
            "max": 0.0,
            "min": 0.0,
            "pass_rate": 0.0,
            "excellent_rate": 0.0,
            "fail_count": 0,
            "skewness": 0.0,
            "discrimination": 0.0,
            "diagnosis": "无数据",
        }
    n = len(scores)
    mean_raw = statistics.fmean(scores)
    stdev_raw = statistics.pstdev(scores) if n > 1 else 0.0
    pass_rate = round(sum(1 for s in scores if s >= 60) / n * 100, 1)
    excellent_rate = round(sum(1 for s in scores if s >= 90) / n * 100, 1)
    skewness = _calc_skewness(scores, mean_raw, stdev_raw)
    discrimination = _calc_discrimination(scores)
    diagnosis = _diagnose_exam(
        n, mean_raw, stdev_raw, pass_rate, excellent_rate, skewness, discrimination
    )
    return {
        "count": n,
        "mean": round(mean_raw, 2),
        "median": round(statistics.median(scores), 2),
        "stdev": round(stdev_raw, 2),
        "max": max(scores),
        "min": min(scores),
        "pass_rate": pass_rate,
        "excellent_rate": excellent_rate,
        "fail_count": sum(1 for s in scores if s < 60),
        "skewness": skewness,
        "discrimination": discrimination,
        "diagnosis": diagnosis,
    }


def distribution(scores: list[float]) -> list[tuple[str, int]]:
    """分数段分布：<60 / 60-69 / 70-79 / 80-89 / 90-100。"""
    buckets = [("<60", 0), ("60-69", 0), ("70-79", 0), ("80-89", 0), ("90-100", 0)]
    counts = [0] * 5
    for s in scores:
        if s < 60:
            counts[0] += 1
        elif s < 70:
            counts[1] += 1
        elif s < 80:
            counts[2] += 1
        elif s < 90:
            counts[3] += 1
        else:
            counts[4] += 1
    return [(label, counts[i]) for i, (label, _) in enumerate(buckets)]


def parse_score(value) -> float:
    """把导入的原始值解析为 0-100 分数，非法抛 ValidationError（兼容 ValueError）。"""
    try:
        score = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"分数不是数字：{value!r}") from None
    if math.isnan(score) or not (0 <= score <= 100):
        raise ValidationError(f"分数超出 0-100 范围：{value!r}")
    return score


# ---------- 学生视角脱敏 ----------
def mask_student_id(sid: str) -> str:
    """脱敏学号：保留首尾，中间掩码（如 20240002 -> 2024**02）。"""
    s = str(sid).strip()
    if len(s) <= 4:
        return s[:1] + "***"
    if len(s) <= 6:
        return s[:2] + "**" + s[-1:]
    return s[:4] + "*" * max(2, len(s) - 6) + s[-2:]


def mask_name(name: str) -> str:
    """脱敏姓名：保留姓氏（如 林小满 -> 林**，苏晴 -> 苏*）。"""
    s = str(name).strip()
    if not s:
        return "***"
    return s[0] + "*" * max(1, len(s) - 1)
