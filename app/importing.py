"""成绩单导入解析层：把五花八门的教务导出文件解析成统一记录。

支持的形态（见 README「导入格式支持」）：
- 长表：一行一条成绩（学号/姓名/课程/平时/期末，或只有总评）
- 宽表：一行一个学生、每列一门课程总分（支持拆解「课程名，必修，学分 2，2025-2026-2」复合表头）
- 宽表子列：每门课程带平时/期末子列（单行表头后缀或双行表头）
- 单科成绩单：课程名写在标题行或 sheet 名里
- 教务导出：标题/学校/学期行在表头上方、合并单元格、表头不在第一行、尾部签字/备注行自动过滤
- 多 sheet 工作簿逐 sheet 解析汇总

解析与入库解耦：本模块只产出记录与报告（格式类型/表头行/跳过原因），
services 负责写数据库。等级制成绩换算、缺考等标记跳过都在这里处理。
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

# ---------- 字段别名 ----------
FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "student_id": ("student_id", "学号", "学生学号", "考生号", "学籍号", "id"),
    "name": ("name", "姓名", "学生姓名"),
    "course": ("course", "课程", "课程名称", "课程名", "科目", "学科"),
    "semester": ("semester", "学期", "学年学期", "开课学期"),
    "credits": ("credits", "学分", "课程学分"),
    "regular_score": (
        "regular_score",
        "平时分",
        "平时成绩",
        "平时",
        "平时考核",
        "过程成绩",
        "过程考核",
    ),
    "final_score": (
        "final_score",
        "期末分",
        "期末成绩",
        "期末",
        "卷面",
        "卷面成绩",
        "期末考核",
        "考试成绩",
    ),
    "total_score": (
        "total_score",
        "总评",
        "总评成绩",
        "总成绩",
        "综合成绩",
        "成绩",
        "总分",
        "最终成绩",
        "考核成绩",
        "课程成绩",
    ),
    # 识别但不入库的元数据列（宽表里绝不能误当课程名）
    "class_name": ("班级", "行政班", "班级名称", "教学班", "班别"),
    "gpa": ("绩点", "gpa", "学分绩点", "平均绩点", "加权绩点"),
    "_meta": (
        "序号",
        "排名",
        "名次",
        "备注",
        "说明",
        "状态",
        "考核方式",
        "课程性质",
        "课程类别",
        "教师",
        "任课教师",
        "开课学院",
        "学院",
        "专业",
        "年级",
        "性别",
        "总学分",
        "平均分",
        "加权平均分",
        "不及格门数",
        "挂科门数",
        "获得学分",
        "应修学分",
        "课程门数",
        "选课门数",
        "修读门数",
        "修读课程数",
        "总门数",
        "考核门数",
        "通过门数",
        "及格门数",
    ),
}
_ALIAS_TO_FIELD: dict[str, str] = {}
for _field, _names in FIELD_ALIASES.items():
    for _n in _names:
        _ALIAS_TO_FIELD[_n.lower()] = _field

_COMPONENT_FIELDS = ("regular_score", "final_score", "total_score")
_COMPONENT_SUFFIXES = (
    ("平时成绩", "regular_score"),
    ("平时分", "regular_score"),
    ("平时", "regular_score"),
    ("期末成绩", "final_score"),
    ("期末分", "final_score"),
    ("卷面成绩", "final_score"),
    ("卷面", "final_score"),
    ("期末", "final_score"),
    ("总评成绩", "total_score"),
    ("综合成绩", "total_score"),
    ("总成绩", "total_score"),
    ("总评", "total_score"),
    ("总分", "total_score"),
    ("成绩", "total_score"),
)

# ---------- 成绩形态 ----------
GRADE_SCORES: dict[str, float] = {
    "优秀": 95.0,
    "良好": 85.0,
    "中等": 75.0,
    "及格": 65.0,
    "不及格": 50.0,
    "优": 95.0,
    "良": 85.0,
    "中": 75.0,
    "差": 50.0,
    "a+": 98.0,
    "a": 95.0,
    "a-": 92.0,
    "b+": 88.0,
    "b": 85.0,
    "b-": 82.0,
    "c+": 78.0,
    "c": 75.0,
    "c-": 72.0,
    "d+": 68.0,
    "d": 65.0,
    "d-": 62.0,
    "f": 50.0,
    "e": 50.0,
}
SKIP_MARKERS = (
    "缺考",
    "缓考",
    "作弊",
    "免修",
    "缺席",
    "弃考",
    "违纪",
    "取消考试资格",
    "暂无成绩",
    "未参加考试",
    "休学",
    "退学",
)
_EMPTY_TOKENS = {"", "-", "--", "—", "/", "无", "空", "nan", "none", "null"}
_SUMMARY_TOKENS = (
    "合计",
    "平均分",
    "平均成绩",
    "最高分",
    "最低分",
    "统计",
    "及格率",
    "优秀率",
    "总计",
    "小计",
    "制表人",
    "审核人",
    "打印时间",
    "打印日期",
    "教务处",
)


def parse_score_cell(value) -> tuple[float | None, str]:
    """解析一个成绩单元格 -> (分数或 None, 状态)。"""
    if value is None:
        return None, "empty"
    if isinstance(value, bool):
        return None, "invalid"
    if isinstance(value, (int, float)):
        score = float(value)
        return (score, "ok") if 0 <= score <= 100 else (None, "invalid")
    text = str(value).strip().replace("　", "")
    if text.lower() in _EMPTY_TOKENS:
        return None, "empty"
    for marker in SKIP_MARKERS:
        if marker in text:
            return None, marker
    if text in GRADE_SCORES:
        return GRADE_SCORES[text], "converted"
    if text.lower() in GRADE_SCORES:
        return GRADE_SCORES[text.lower()], "converted"
    cleaned = text.rstrip("分%").strip()
    try:
        score = float(cleaned)
    except ValueError:
        return None, "invalid"
    return (score, "ok") if 0 <= score <= 100 else (None, "invalid")


def _clean_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _clean_id(value) -> str:
    text = _clean_text(value)
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    return text


def normalize_header(value) -> str:
    """表头归一化：去空格、去括号后缀（如「平时成绩（30%）」）、小写。"""
    text = _clean_text(value).replace("　", "").replace(" ", "")
    text = re.sub(r"[（(][^）)]*[）)]$", "", text)
    return text.lower()


def canonical_field(header: str) -> str | None:
    return _ALIAS_TO_FIELD.get(normalize_header(header))


# ---------- 标题行与复合表头信息提取 ----------
_SEMESTER_RE = re.compile(
    r"(\d{4})\s*[-—~至/]\s*(\d{4})\s*学年?\s*第?\s*([12一二])\s*学期"
)
_SEMESTER_SHORT_RE = re.compile(r"(\d{4})-(\d{4})-([12])\b")
_CREDITS_INLINE_RE = re.compile(
    r"(?:学分\s*[:：]?\s*(\d+(?:\.\d+)?)|[（(]\s*(\d+(?:\.\d+)?)\s*学分\s*[）)])"
)


def extract_semester(text: str) -> str | None:
    m = _SEMESTER_RE.search(text)
    if m:
        term = {"1": "1", "2": "2", "一": "1", "二": "2"}[m.group(3)]
        return f"{m.group(1)}-{m.group(2)}-{term}"
    m = _SEMESTER_SHORT_RE.search(text)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return None


def parse_composite_course_header(label: str) -> tuple[str, float | None, str | None, bool]:
    """拆解教务宽表复合课程表头。

    例如：「智能机器人与无人系统，专业必修课程，必修，学分 2，学时 42，2025-2026-2」
    -> ('智能机器人与无人系统', 2.0, '2025-2026-2', True)
    普通表头：「高等数学」 -> ('高等数学', None, None, False)
    """
    raw = _clean_text(label)
    credits: float | None = None
    m_cr = _CREDITS_INLINE_RE.search(raw)
    if m_cr:
        credits = float(m_cr.group(1) or m_cr.group(2))
    sem = extract_semester(raw)

    parts = [p.strip() for p in re.split(r"[，,|｜;；]", raw) if p.strip()]
    if len(parts) >= 2 and (
        credits is not None
        or sem is not None
        or any(
            kw in raw
            for kw in ("必修", "选修", "学分", "学时", "限选", "任选", "通识", "课程")
        )
    ):
        clean_name = re.sub(r"[（(]\s*\d+(?:\.\d+)?\s*学分\s*[）)]$", "", parts[0]).strip()
        if clean_name:
            return clean_name, credits, sem, True

    stripped = re.sub(r"[（(]\s*\d+(?:\.\d+)?\s*学分\s*[）)]$", "", raw).strip()
    if stripped != raw and stripped:
        return stripped, credits, sem, True
    return raw, credits, sem, False


def extract_course_from_title(texts: list[str]) -> str | None:
    """从标题行提取单科课程名，如「课程名称：高等数学」「高等数学成绩单」。"""
    for text in texts:
        m = re.search(r"课程(?:名称|名)?\s*[:：]\s*([^\s，,；;、]+)", text)
        if m:
            return m.group(1).strip("《》")
        m = re.search(r"《([^》]{2,30})》", text)
        if m:
            return m.group(1)
    for text in texts:
        cleaned = _SEMESTER_RE.sub("", text)
        cleaned = re.sub(r"^\d{4}[-—~至/]\d{4}学年?", "", cleaned)
        m = re.match(
            r"^(.{2,30}?)(?:期末|期中)?(?:课程)?成绩(?:单|表|汇总表|册)?$",
            cleaned.strip(),
        )
        if m:
            course = m.group(1).strip(" ·-—")
            if course and not re.search(
                r"(学生|班级|全班|年级|学院|学校|大学|成绩|考试|汇总)", course
            ):
                return course
    return None


_GENERIC_SHEET_NAMES = {
    "sheet1",
    "sheet",
    "成绩",
    "成绩单",
    "汇总",
    "名单",
    "成绩汇总",
    "成绩清洗",
    "数据",
    "工作表1",
}


def _course_from_sheet_name(name: str) -> str | None:
    text = (name or "").strip()
    if not text or text.lower() in _GENERIC_SHEET_NAMES or len(text) > 30:
        return None
    if re.search(r"(汇总|名单|清洗|sheet)", text, re.IGNORECASE):
        return None
    return text


# ---------- 表头定位 ----------
def _row_labels(row) -> list[str]:
    return [_clean_text(c) for c in row]


def _header_score(labels: list[str]) -> int:
    fields = [canonical_field(h) for h in labels]
    if "student_id" not in fields or "name" not in fields:
        return -1
    score = 10
    if "course" in fields:
        score += 4
    score += 3 * sum(1 for f in fields if f in _COMPONENT_FIELDS)
    others = [h for h, f in zip(labels, fields, strict=False) if h and f is None]
    score += min(len(others), 6)
    if "semester" in fields or "credits" in fields or "class_name" in fields:
        score += 1
    return score


def _combine_double_header(top: list[str], sub: list[str]) -> list[str] | None:
    """双行表头合并：上行课程名（合并单元格）+ 下行平时/期末子列。"""
    sub_fields = [canonical_field(h) for h in sub]
    if sum(1 for f in sub_fields if f in _COMPONENT_FIELDS) < 2:
        return None
    width = max(len(top), len(sub))
    labels = []
    for i in range(width):
        a = top[i] if i < len(top) else ""
        b = sub[i] if i < len(sub) else ""
        fa, fb = canonical_field(a), canonical_field(b)
        if fa in (
            "student_id",
            "name",
            "class_name",
            "semester",
            "credits",
            "course",
            "gpa",
        ):
            labels.append(a)
        elif fb in _COMPONENT_FIELDS:
            if a and fa not in _COMPONENT_FIELDS and fa is None:
                labels.append(f"{a}{b}")
            else:
                labels.append(b)
        elif b and not a:
            labels.append(b)
        else:
            labels.append(a)
    return labels


@dataclass
class ParsedTable:
    records: list[dict] = field(default_factory=list)
    format: str = "未识别"
    header_row: int = 0
    skipped: int = 0
    skip_reasons: Counter = field(default_factory=Counter)
    converted: int = 0
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _find_header(rows: list) -> tuple[int, list[str], int] | None:
    """扫描前 20 行定位表头，返回 (表头行下标, 列标签, 数据起始下标)。"""
    best: tuple[int, int, list[str], int] | None = None
    limit = min(len(rows), 20)
    for i in range(limit):
        labels = _row_labels(rows[i])
        score = _header_score(labels)
        if score >= 0 and (best is None or score > best[0]):
            best = (score, i, labels, i + 1)
        if i + 1 < len(rows):
            combined = _combine_double_header(labels, _row_labels(rows[i + 1]))
            if combined:
                cscore = _header_score(combined) + 2
                cscore += sum(1 for h in combined if _split_course_component(h))
                if _header_score(combined) >= 0 and (best is None or cscore > best[0]):
                    best = (cscore, i, combined, i + 2)
    if best is None:
        return None
    return best[1], best[2], best[3]


def _split_course_component(header: str) -> tuple[str, str] | None:
    """「高等数学平时」/「平时-高等数学」/「高等数学（期末）」-> (课程, 分量)。"""
    text = _clean_text(header).replace(" ", "")
    if canonical_field(text) is not None:
        return None
    for suffix, comp in _COMPONENT_SUFFIXES:
        for sep in ("", "-", "_", "·", "：", ":"):
            if text.endswith(sep + suffix) and len(text) > len(sep + suffix):
                course = text[: -len(sep + suffix)].strip("（()）-—·")
                if course and canonical_field(course) is None:
                    return course, comp
            if (
                text.startswith(suffix + sep)
                and sep
                and len(text) > len(suffix + sep)
            ):
                course = text[len(suffix + sep) :].strip("（()）-—·")
                if course and canonical_field(course) is None:
                    return course, comp
    m = re.match(r"^(.+?)[（(]([^）)]+)[）)]$", text)
    if m:
        comp = canonical_field(m.group(2))
        if comp in _COMPONENT_FIELDS and canonical_field(m.group(1)) is None:
            return m.group(1), comp
    return None


# ---------- 单表解析 ----------
def parse_table(rows: list, sheet_name: str = "") -> ParsedTable:
    """解析一张二维表（list of rows）为统一成绩记录。"""
    result = ParsedTable()
    rows = [list(r) for r in rows]
    found = _find_header(rows)
    if found is None:
        first = next(
            (_row_labels(r) for r in rows if any(_clean_text(c) for c in r)), []
        )
        result.errors.append(
            f"表头未识别：前 {min(len(rows), 20)} 行未找到含学号+姓名的表头行"
            f"（首个非空行：{[h for h in first if h]}）"
        )
        return result
    header_idx, labels, data_start = found
    result.header_row = header_idx + 1
    if header_idx > 0:
        result.notes.append(f"表头位于第 {header_idx + 1} 行，已跳过上方标题行")

    title_texts = []
    for r in rows[:header_idx]:
        text = " ".join(_clean_text(c) for c in r if _clean_text(c))
        if text and text not in title_texts:
            title_texts.append(text)
    title_semester = next(
        (s for t in title_texts if (s := extract_semester(t))), None
    )
    title_course = extract_course_from_title(title_texts) or _course_from_sheet_name(
        sheet_name
    )

    fields = [canonical_field(h) for h in labels]
    col: dict[str, int] = {}
    for i, f in enumerate(fields):
        if f and f not in col:
            col[f] = i
    if "class_name" in col:
        result.notes.append("检测到班级列，仅识别不入库")
    if "gpa" in col:
        result.notes.append("检测到绩点列，仅识别不入库（绩点由系统按总评换算）")

    # 列分类：分量列 / 课程子列 / 宽表课程列（含复合表头拆解）
    sub_cols: dict[str, dict[str, int]] = {}
    # wide_cols: (col_idx, clean_course, col_credits, col_semester)
    wide_cols: list[tuple[int, str, float | None, str | None]] = []
    composite_count = 0
    for i, (label, f) in enumerate(zip(labels, fields, strict=False)):
        if not label or f is not None:
            continue
        split = _split_course_component(label)
        if split:
            course, comp = split
            sub_cols.setdefault(course, {})[comp] = i
        else:
            c_name, c_credits, c_sem, was_composite = parse_composite_course_header(
                label
            )
            if was_composite:
                composite_count += 1
            wide_cols.append((i, c_name, c_credits, c_sem))

    if composite_count:
        result.notes.append(
            f"已自动拆解 {composite_count} 列教务复合课程表头（提取课程名/学分/学期）"
        )

    has_course_col = "course" in col
    score_cols = {f: col[f] for f in _COMPONENT_FIELDS if f in col}
    if sub_cols and not has_course_col:
        result.format = "宽表（课程平时/期末子列）"
    elif (
        has_course_col
        and "total_score" in score_cols
        and "regular_score" not in score_cols
        and "final_score" not in score_cols
    ):
        result.format = "长表（仅总评）"
    elif has_course_col:
        result.format = "长表"
    elif wide_cols:
        result.format = "宽表（每列一门课程总分）"
    elif score_cols and title_course:
        result.format = "单科成绩单"
        result.notes.append(f"课程名取自标题/sheet：{title_course}")
    else:
        result.errors.append(
            f"表头未识别：{[h for h in labels if h]}。需要长表「学号/姓名/课程/"
            "平时/期末」、宽表「学号/姓名/各课程总分」或单科成绩单"
        )
        return result

    for r_idx in range(data_start, len(rows)):
        row = rows[r_idx]
        cells = [_clean_text(c) for c in row]
        if not any(cells):
            continue
        joined = "".join(cells)
        sid_cell = cells[col["student_id"]] if col["student_id"] < len(cells) else ""
        if any(tok in joined for tok in _SUMMARY_TOKENS) and not sid_cell.isdigit():
            result.skipped += 1
            result.skip_reasons["汇总/统计行"] += 1
            continue
        if canonical_field(sid_cell) == "student_id":
            continue
        sid = (
            _clean_id(row[col["student_id"]])
            if col["student_id"] < len(row)
            else ""
        )
        name = cells[col["name"]] if col["name"] < len(cells) else ""
        if not sid or not name:
            # 若学号与姓名同时为空且本行并无任何有效成绩（常见于表格底部签字/备注行），按页脚跳过
            if not sid and not name:
                result.skipped += 1
                result.skip_reasons["页脚/备注行"] += 1
                continue
            result.errors.append(f"第 {r_idx + 1} 行：学号或姓名为空")
            continue

        row_semester = None
        if "semester" in col and col["semester"] < len(cells):
            row_semester = (
                extract_semester(cells[col["semester"]])
                or cells[col["semester"]]
                or None
            )
        row_semester = row_semester or title_semester

        row_credits = None
        if "credits" in col and col["credits"] < len(row):
            try:
                row_credits = float(row[col["credits"]])
            except (TypeError, ValueError):
                row_credits = None

        # 组装本行的 (课程, {分量: 原始值}, 学分覆盖, 学期覆盖) 列表
        entries: list[tuple[str, dict, float | None, str | None]] = []
        if result.format.startswith("宽表（课程"):
            for course, comps in sub_cols.items():
                entries.append(
                    (
                        course,
                        {c: row[i] for c, i in comps.items() if i < len(row)},
                        row_credits,
                        row_semester,
                    )
                )
        elif has_course_col:
            course = cells[col["course"]] if col["course"] < len(cells) else ""
            if not course:
                result.errors.append(f"第 {r_idx + 1} 行：课程为空")
                continue
            entries.append(
                (
                    course,
                    {c: row[i] for c, i in score_cols.items() if i < len(row)},
                    row_credits,
                    row_semester,
                )
            )
        elif wide_cols:
            for i, course, c_cr, c_sem in wide_cols:
                entries.append(
                    (
                        course,
                        {"total_score": row[i] if i < len(row) else None},
                        c_cr if c_cr is not None else row_credits,
                        c_sem or row_semester,
                    )
                )
        else:
            entries.append(
                (
                    title_course,
                    {c: row[i] for c, i in score_cols.items() if i < len(row)},
                    row_credits,
                    row_semester,
                )
            )

        for course, comps, eff_credits, eff_sem in entries:
            record = _build_record(
                result, sid, name, course, comps, eff_sem, eff_credits, r_idx + 1
            )
            if record:
                result.records.append(record)
    return result


def _build_record(
    result: ParsedTable,
    sid: str,
    name: str,
    course: str,
    comps: dict,
    semester: str | None,
    credits: float | None,
    row_no: int,
) -> dict | None:
    """把一门课的分量原始值转成统一记录；跳过/失败记入报告。"""
    parsed: dict[str, float] = {}
    for comp, raw in comps.items():
        score, status = parse_score_cell(raw)
        if status == "ok":
            parsed[comp] = score
        elif status == "converted":
            parsed[comp] = score
            result.converted += 1
        elif status == "empty":
            continue
        elif status == "invalid":
            result.errors.append(f"第 {row_no} 行 {course}：分数无法识别 {raw!r}")
            return None
        else:
            if (
                "total_score" not in comps
                or parse_score_cell(comps.get("total_score"))[0] is None
            ):
                result.skipped += 1
                result.skip_reasons[status] += 1
                return None
    if not parsed:
        result.skipped += 1
        result.skip_reasons["空成绩"] += 1
        return None
    if "regular_score" in parsed and "final_score" in parsed:
        regular, final = parsed["regular_score"], parsed["final_score"]
    elif "total_score" in parsed:
        regular = final = parsed["total_score"]
    else:
        only = next(iter(parsed.values()))
        regular = final = only
    return {
        "student_id": sid,
        "name": name,
        "course": course,
        "semester": semester,
        "credits": credits,
        "regular_score": regular,
        "final_score": final,
    }


# ---------- 文件读取 ----------
def _decode_text(data: bytes) -> str:
    """CSV/TXT 编码识别：UTF-8-BOM / UTF-8 / GB18030（兼容 GBK）。"""
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("gb18030", errors="replace")


def _sniff_delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:20])
    try:
        return csv.Sniffer().sniff(sample, delimiters=",\t;|").delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in (",", "\t", ";", "|")}
        return max(counts, key=counts.get) if max(counts.values()) else ","


def _read_xlsx_sheets(path: Path) -> list[tuple[str, list]]:
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True)
    sheets = []
    try:
        for ws in wb.worksheets:
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            for rng in ws.merged_cells.ranges:
                value = ws.cell(row=rng.min_row, column=rng.min_col).value
                for r in range(rng.min_row, rng.max_row + 1):
                    for c in range(rng.min_col, rng.max_col + 1):
                        if (
                            r - 1 < len(rows)
                            and c - 1 < len(rows[r - 1])
                            and rows[r - 1][c - 1] is None
                        ):
                            rows[r - 1][c - 1] = value
            sheets.append((ws.title, rows))
    finally:
        wb.close()
    return sheets


def _read_xls_sheets(path: Path) -> list[tuple[str, list]]:
    import xlrd

    wb = xlrd.open_workbook(str(path))
    sheets = []
    for ws in wb.sheets():
        rows = [
            [ws.cell_value(r, c) for c in range(ws.ncols)] for r in range(ws.nrows)
        ]
        for rlo, rhi, clo, chi in ws.merged_cells:
            value = rows[rlo][clo]
            for r in range(rlo, rhi):
                for c in range(clo, chi):
                    if rows[r][c] in (None, ""):
                        rows[r][c] = value
        sheets.append((ws.name, rows))
    return sheets


@dataclass
class ParsedFile:
    records: list[dict] = field(default_factory=list)
    format: str = "未识别"
    header_row: int = 0
    skipped: int = 0
    skip_reasons: Counter = field(default_factory=Counter)
    converted: int = 0
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    sheets: list[dict] = field(default_factory=list)


def parse_file(path: str | Path) -> ParsedFile:
    """解析导入文件（不入库），供预览与正式导入共用。"""
    path = Path(path)
    suffix = path.suffix.lower()
    result = ParsedFile()
    if not path.exists():
        result.errors.append(f"文件不存在：{path}")
        return result

    sheets: list[tuple[str, list]] | None = None
    if suffix in (".xlsx", ".xlsm", ".xls"):
        magic = path.read_bytes()[:4]
        is_zip = magic[:2] == b"PK"
        if suffix == ".xls" and not is_zip:
            try:
                sheets = _read_xls_sheets(path)
            except ImportError:
                result.errors.append(
                    "未安装 xlrd，无法读取 .xls 老格式，"
                    "请 pip install xlrd 或用 Excel 另存为 .xlsx 后再导入"
                )
                return result
        else:
            try:
                sheets = _read_xlsx_sheets(path)
            except ImportError:
                result.errors.append(
                    "未安装 openpyxl，无法读取 xlsx，"
                    "请先 pip install openpyxl 或另存为 CSV"
                )
                return result
            except Exception as e:
                result.errors.append(f"Excel 文件读取失败：{e}")
                return result
    else:
        text = _decode_text(path.read_bytes())
        delimiter = _sniff_delimiter(text)
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
        sheets = [("", rows)]

    formats = []
    for sheet_name, rows in sheets:
        if not any(any(_clean_text(c) for c in r) for r in rows):
            if len(sheets) > 1:
                result.sheets.append(
                    {
                        "name": sheet_name,
                        "format": "空表",
                        "header_row": 0,
                        "ok": 0,
                        "skipped": 0,
                        "failed": 0,
                    }
                )
            continue
        parsed = parse_table(rows, sheet_name=sheet_name)
        result.records.extend(parsed.records)
        result.skipped += parsed.skipped
        result.skip_reasons.update(parsed.skip_reasons)
        result.converted += parsed.converted
        prefix = f"[{sheet_name}] " if len(sheets) > 1 and sheet_name else ""
        result.errors.extend(prefix + e for e in parsed.errors)
        result.notes.extend(prefix + n for n in parsed.notes)
        if parsed.format != "未识别":
            formats.append(parsed.format)
            if not result.header_row:
                result.header_row = parsed.header_row
        result.sheets.append(
            {
                "name": sheet_name,
                "format": parsed.format,
                "header_row": parsed.header_row,
                "ok": len(parsed.records),
                "skipped": parsed.skipped,
                "failed": len(parsed.errors),
            }
        )
    if formats:
        result.format = "、".join(dict.fromkeys(formats))
        if len(sheets) > 1:
            result.format += f"（{len(sheets)} 个 sheet）"
    elif not result.errors:
        result.errors.append("未识别到可导入的数据")
    if result.converted:
        result.notes.append(
            f"等级制成绩换算 {result.converted} 条"
            "（优秀95/良好85/中等75/及格65/不及格50，A95/B85/C75/D65/F50）"
        )
    return result
