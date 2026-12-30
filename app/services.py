"""业务服务层：导入/导出、统计诊断、多校 GPA 与目标模拟、脱敏排名、HTML 成绩单、备份与示例数据。

与 UI 解耦，全部可无头单测。所有批量写操作自动创建快照并走单事务原子提交。
"""
from __future__ import annotations

import csv
import hashlib
import html
import random
import shutil
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from . import charts
from .database import DEFAULT_SEMESTER, Database
from .exceptions import BackupError, ValidationError
from .models import GpaSimulationResult
from .theme import NORDIC_WINTER
from .utils import (
    GPA_SCHEMES,
    describe,
    distribution,
    gpa_to_min_score,
    mask_name,
    mask_student_id,
    score_level,
    score_to_gpa,
)

CSV_FIELDS = [
    "student_id",
    "name",
    "course",
    "semester",
    "credits",
    "regular_score",
    "final_score",
    "total_score",
]
CSV_HEADER_CN = ["学号", "姓名", "课程", "学期", "学分", "平时分", "期末分", "总评"]


def get_active_gpa_scheme(db: Database, scheme: str | None = None) -> str:
    chosen = scheme or db.get_setting("gpa_scheme") or "standard_4"
    return chosen if chosen in GPA_SCHEMES else "standard_4"


def set_active_gpa_scheme(db: Database, scheme: str, actor: str = "admin") -> None:
    if scheme not in GPA_SCHEMES:
        raise ValidationError(f"未知的 GPA 制式：{scheme}")
    db.set_setting("gpa_scheme", scheme)
    db.log(actor, "切换GPA算法", GPA_SCHEMES[scheme]["label"])


def _report_base(parsed) -> dict:
    return {
        "ok": 0,
        "failed": len(parsed.errors),
        "errors": list(parsed.errors),
        "skipped": parsed.skipped,
        "skip_reasons": dict(parsed.skip_reasons),
        "converted": parsed.converted,
        "format": parsed.format,
        "header_row": parsed.header_row,
        "notes": list(parsed.notes),
        "sheets": list(getattr(parsed, "sheets", [])),
    }


def _insert_records(db: Database, records: list[dict], actor: str, snap_label: str) -> int:
    """单事务批量写入成绩 + 集合去重批量开通学生账号，写入前自动创建可撤销快照。"""
    if not records:
        return 0
    with db.transaction():
        db.create_snapshot(snap_label, actor=actor)
        for r in records:
            db.upsert_grade(
                r["student_id"],
                r["name"],
                r["course"],
                r["regular_score"],
                r["final_score"],
                semester=r.get("semester") or DEFAULT_SEMESTER,
                credits=r.get("credits"),
            )
        db.ensure_student_accounts_bulk(r["student_id"] for r in records)
    return len(records)


def import_rows(db: Database, rows: list[dict], actor: str = "admin") -> dict:
    """批量导入（已解析为 dict 列表，中英文表头/等级制/标记均可）。"""
    from .importing import ParsedTable, _build_record, canonical_field

    parsed = ParsedTable(format="长表（dict 行）", header_row=1)
    if not rows:
        parsed.errors.append(
            "未识别到可导入的数据行：请检查表头是否为"
            "「学号/姓名/课程/平时分/期末分」长表，"
            "或「学号/姓名/各课程总分」宽表"
        )
        return _report_base(parsed)
    for i, raw in enumerate(rows, start=2):
        norm: dict = {}
        for key, value in raw.items():
            field_name = canonical_field(str(key))
            if field_name and field_name not in norm:
                norm[field_name] = value
        try:
            for required in ("student_id", "name", "course"):
                if required not in norm or str(norm[required]).strip() == "":
                    raise ValidationError(f"缺少字段 {required}")
            comps = {
                c: norm[c]
                for c in ("regular_score", "final_score", "total_score")
                if c in norm
            }
            if not comps:
                raise ValidationError("缺少成绩字段（平时/期末/总评）")
            credits = None
            if "credits" in norm:
                try:
                    credits = float(norm["credits"])
                except (TypeError, ValueError):
                    credits = None
            record = _build_record(
                parsed,
                str(norm["student_id"]).strip(),
                str(norm["name"]).strip(),
                str(norm["course"]).strip(),
                comps,
                norm.get("semester"),
                credits,
                i,
            )
            if record:
                parsed.records.append(record)
        except Exception as e:
            parsed.errors.append(f"第 {i} 行：{e}")
    result = _report_base(parsed)
    result["ok"] = _insert_records(
        db, parsed.records, actor, f"批量导入 {len(parsed.records)} 条"
    )
    db.log(
        actor,
        "导入成绩",
        f"成功 {result['ok']} 条，失败 {result['failed']} 条，跳过 {result['skipped']} 条",
    )
    return result


def preview_import(path: str | Path) -> dict:
    """导入预览：只解析不入库，报告识别格式/表头行/计数与跳过原因。"""
    from .importing import parse_file

    parsed = parse_file(path)
    result = _report_base(parsed)
    result["ok"] = len(parsed.records)
    return result


def import_file(db: Database, path: str | Path, actor: str = "admin") -> dict:
    """导入成绩文件，自动适配常见教务成绩单格式（单事务写入 + 自动保存快照）。"""
    from .importing import parse_file

    parsed = parse_file(path)
    result = _report_base(parsed)
    fname = Path(path).name
    result["ok"] = _insert_records(db, parsed.records, actor, f"导入文件 {fname}")
    db.log(
        actor,
        "导入成绩",
        f"{fname} [{parsed.format}] 成功 {result['ok']} 条，"
        f"失败 {result['failed']} 条，跳过 {result['skipped']} 条",
    )
    return result


def export_csv(rows: list[dict], path: str | Path) -> Path:
    path = Path(path)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(CSV_HEADER_CN)
        for r in rows:
            writer.writerow([r[k] for k in CSV_FIELDS])
    return path


def export_xlsx(rows: list[dict], path: str | Path) -> Path:
    """导出 Excel；未装 openpyxl 时抛 ImportError，由 UI 降级提示改导 CSV。"""
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "成绩"
    ws.append(CSV_HEADER_CN)
    header_fill = PatternFill("solid", fgColor="33566E")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
    for r in rows:
        ws.append([r[k] for k in CSV_FIELDS])
    widths = [14, 10, 18, 14, 8, 10, 10, 10]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(path)
    return Path(path)


# ---------- 统计分析与试卷质量诊断 ----------
def course_stats(db: Database, semester: str = "") -> list[dict]:
    """每门课程的描述统计与教育测量学诊断（含区分度、偏度、命题诊断）。"""
    rows = db.query_grades(semester=semester)
    by_course: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        by_course[r["course"]].append(r["total_score"])
    result = []
    for course in sorted(by_course):
        stats = describe(by_course[course])
        stats["course"] = course
        stats["distribution"] = distribution(by_course[course])
        result.append(stats)
    return result


def score_distribution(db: Database, course: str = "", semester: str = "") -> dict:
    """分数段分布：course 为空统计全部课程，否则只统计该课程。"""
    rows = db.query_grades(course=course, semester=semester)
    scores = [r["total_score"] for r in rows]
    return {
        "course": course,
        "label": course or "全部课程",
        "count": len(scores),
        "mean": describe(scores)["mean"],
        "buckets": distribution(scores),
    }


def detect_score_anomalies(
    db: Database,
    course: str = "",
    semester: str = "",
    threshold: float = 25.0,
) -> list[dict]:
    """检测平时分与期末分差距过大的异常记录（辅助教务核查平时分放水或期末失常）。"""
    rows = db.query_grades(course=course, semester=semester)
    anomalies = []
    for r in rows:
        gap = round(r["regular_score"] - r["final_score"], 1)
        if abs(gap) >= threshold:
            anomalies.append(
                {
                    **r,
                    "gap": gap,
                    "abs_gap": abs(gap),
                    "kind": "平时高/期末低" if gap > 0 else "期末高/平时低",
                }
            )
    anomalies.sort(key=lambda x: (-x["abs_gap"], x["student_id"]))
    return anomalies


def overall_stats(db: Database, semester: str = "") -> dict:
    rows = db.query_grades(semester=semester)
    stats = describe([r["total_score"] for r in rows])
    stats["students"] = len({r["student_id"] for r in rows})
    stats["courses"] = len({r["course"] for r in rows})
    return stats


# ---------- 成绩单、多学期趋势、脱敏排名与目标 GPA 模拟 ----------
def student_report(
    db: Database,
    student_id: str,
    semester: str = "",
    scheme: str | None = None,
) -> dict:
    """个人成绩单：各科总评/绩点、加权 GPA、班级排名。"""
    active_scheme = get_active_gpa_scheme(db, scheme)
    rows = db.query_grades(student_id=student_id, semester=semester)
    total_credits = sum(r["credits"] for r in rows)
    weighted_gpa = (
        sum(score_to_gpa(r["total_score"], active_scheme) * r["credits"] for r in rows)
        / total_credits
        if total_credits
        else 0.0
    )
    avg = sum(r["total_score"] for r in rows) / len(rows) if rows else 0.0
    ranking = class_ranking(db, semester=semester, scheme=active_scheme)
    rank = next(
        (i + 1 for i, s in enumerate(ranking) if s["student_id"] == student_id), None
    )
    return {
        "student_id": student_id,
        "name": rows[0]["name"] if rows else "",
        "scheme": active_scheme,
        "scheme_label": GPA_SCHEMES[active_scheme]["label"],
        "rows": [
            {
                **r,
                "gpa": score_to_gpa(r["total_score"], active_scheme),
                "level": score_level(r["total_score"]),
            }
            for r in rows
        ],
        "avg": round(avg, 2),
        "gpa": round(weighted_gpa, 3),
        "total_credits": total_credits,
        "earned_credits": sum(r["credits"] for r in rows if r["total_score"] >= 60),
        "rank": rank,
        "class_size": len(ranking),
        "failed": [r for r in rows if r["total_score"] < 60],
    }


def semester_gpa_trend(
    db: Database, student_id: str, scheme: str | None = None
) -> list[dict]:
    """学生多学期 GPA 与均分演进趋势。"""
    active_scheme = get_active_gpa_scheme(db, scheme)
    rows = db.query_grades(student_id=student_id)
    by_sem: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_sem[r["semester"]].append(r)
    trend = []
    for sem in sorted(by_sem):
        items = by_sem[sem]
        credits = sum(r["credits"] for r in items)
        gpa = (
            sum(score_to_gpa(r["total_score"], active_scheme) * r["credits"] for r in items)
            / credits
            if credits
            else 0.0
        )
        trend.append(
            {
                "semester": sem,
                "courses": len(items),
                "credits": credits,
                "avg": round(sum(r["total_score"] for r in items) / len(items), 2),
                "gpa": round(gpa, 3),
            }
        )
    return trend


def class_ranking(
    db: Database,
    semester: str = "",
    scheme: str | None = None,
    viewer_student_id: str = "",
) -> list[dict]:
    """按加权 GPA 排名。传入 viewer_student_id 时自动对非本人行进行 RBAC 隐私脱敏。"""
    active_scheme = get_active_gpa_scheme(db, scheme)
    rows = db.query_grades(semester=semester)
    by_student: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_student[r["student_id"]].append(r)
    ranking = []
    for sid, items in by_student.items():
        credits = sum(r["credits"] for r in items)
        gpa = (
            sum(score_to_gpa(r["total_score"], active_scheme) * r["credits"] for r in items)
            / credits
            if credits
            else 0.0
        )
        is_self = bool(viewer_student_id and sid == viewer_student_id)
        masked = bool(viewer_student_id and not is_self)
        ranking.append(
            {
                "student_id": mask_student_id(sid) if masked else sid,
                "raw_student_id": sid,
                "name": mask_name(items[0]["name"]) if masked else items[0]["name"],
                "avg": round(sum(r["total_score"] for r in items) / len(items), 2),
                "gpa": round(gpa, 3),
                "courses": len(items),
                "failed": "—"
                if masked
                else sum(1 for r in items if r["total_score"] < 60),
                "is_self": is_self,
            }
        )
    ranking.sort(key=lambda s: (-s["gpa"], -s["avg"], s["raw_student_id"]))
    return ranking


def simulate_target_gpa(
    db: Database,
    student_id: str,
    target_gpa: float,
    planned_credits: float,
    retake_courses: list[str] | None = None,
    scheme: str | None = None,
) -> GpaSimulationResult:
    """What-If 目标 GPA 模拟器：支持勾选重修低分课程 + 新增修读学分，反推所需平均绩点与分数。"""
    active_scheme = get_active_gpa_scheme(db, scheme)
    max_scale = GPA_SCHEMES[active_scheme]["max_gpa"]
    if not (0 < target_gpa <= max_scale):
        raise ValidationError(f"目标 GPA 必须在 0 ~ {max_scale} 之间")
    if planned_credits < 0:
        raise ValidationError("计划新增学分不能为负数")

    rows = db.query_grades(student_id=student_id)
    retake_set = set(retake_courses or [])
    cur_credits = sum(r["credits"] for r in rows)
    cur_points = sum(
        score_to_gpa(r["total_score"], active_scheme) * r["credits"] for r in rows
    )
    current_gpa = round(cur_points / cur_credits, 3) if cur_credits else 0.0

    keep_rows = [r for r in rows if r["course"] not in retake_set]
    retake_rows = [r for r in rows if r["course"] in retake_set]
    keep_credits = sum(r["credits"] for r in keep_rows)
    keep_points = sum(
        score_to_gpa(r["total_score"], active_scheme) * r["credits"] for r in keep_rows
    )
    retake_credits = sum(r["credits"] for r in retake_rows)
    future_pool_credits = retake_credits + planned_credits

    if future_pool_credits <= 0:
        raise ValidationError("请至少输入大于 0 的新增学分，或勾选需要重修的课程")

    projected_base_gpa = round(keep_points / keep_credits, 3) if keep_credits else 0.0
    total_final_credits = keep_credits + future_pool_credits
    required_points = target_gpa * total_final_credits - keep_points
    req_gpa = round(max(0.0, required_points / future_pool_credits), 3)
    achievable = req_gpa <= max_scale + 1e-6
    min_score = gpa_to_min_score(req_gpa, active_scheme) if achievable else None

    if req_gpa <= 0:
        advice = f"当前保留学分已稳超目标 {target_gpa}，后续课程保持及格即可达标。"
    elif achievable:
        score_tip = f"（约合百分制 {min_score} 分以上）" if min_score is not None else ""
        advice = (
            f"可行！未来 {future_pool_credits:.1f} 学分（含重修 {retake_credits:.1f} 学分）"
            f"平均绩点需达到 {req_gpa:.2f}/{max_scale:.1f}{score_tip}。"
        )
    else:
        max_possible = round(
            (keep_points + max_scale * future_pool_credits) / total_final_credits, 3
        )
        advice = (
            f"超出满分上限：即便未来 {future_pool_credits:.1f} 学分全部满绩（{max_scale:.1f}），"
            f"最高总 GPA 为 {max_possible:.3f}。建议增加修读学分或勾选低分高学分课程重修。"
        )

    return GpaSimulationResult(
        current_gpa=current_gpa,
        current_credits=cur_credits,
        target_gpa=target_gpa,
        planned_credits=planned_credits,
        retake_courses=sorted(retake_set),
        projected_base_gpa=projected_base_gpa,
        required_future_gpa=req_gpa,
        estimated_score_needed=min_score,
        achievable=achievable,
        max_gpa_scale=max_scale,
        advice=advice,
    )


def export_transcript_html(
    db: Database,
    student_id: str,
    path: str | Path,
    semester: str = "",
    scheme: str | None = None,
) -> Path:
    """导出自包含 A4 可打印 HTML 官方成绩单（内嵌矢量雷达图与 SHA-256 校验摘要，零第三方依赖）。"""
    active_scheme = get_active_gpa_scheme(db, scheme)
    report = student_report(db, student_id, semester=semester, scheme=active_scheme)
    if not report["rows"]:
        raise ValidationError(f"未找到学号 {student_id} 的成绩记录")

    stats_map = {
        s["course"]: s["mean"] for s in course_stats(db, semester=semester)
    }
    labels = [r["course"] for r in report["rows"]]
    fig = charts.radar_figure(
        labels,
        [r["total_score"] for r in report["rows"]],
        NORDIC_WINTER,
        compare=[stats_map.get(c, 0) for c in labels],
    )
    svg_chart = charts.figure_to_svg(fig)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    digest_payload = "|".join(
        f"{r['course']}:{r['semester']}:{r['total_score']}" for r in report["rows"]
    )
    verify_code = hashlib.sha256(
        f"{student_id}|{report['gpa']}|{digest_payload}".encode()
    ).hexdigest()[:16].upper()

    rows_html = "\n".join(
        f"<tr class='{'fail' if r['total_score'] < 60 else ''}'>"
        f"<td>{html.escape(r['semester'])}</td>"
        f"<td>{html.escape(r['course'])}</td>"
        f"<td>{r['credits']}</td>"
        f"<td>{r['regular_score']}</td>"
        f"<td>{r['final_score']}</td>"
        f"<td><strong>{r['total_score']}</strong></td>"
        f"<td>{r['gpa']:.2f}</td>"
        f"<td>{html.escape(r['level'])}</td></tr>"
        for r in report["rows"]
    )
    scope_label = html.escape(semester or "全部学期")
    doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>个人学业成绩单 - {html.escape(report['name'])} ({html.escape(student_id)})</title>
<style>
  body {{ font-family: "Microsoft YaHei", "PingFang SC", sans-serif; background: #eef3f6;
      color: #22333f; margin: 0; padding: 28px; }}
  .sheet {{ max-width: 920px; margin: 0 auto; background: #fff; border-radius: 10px;
      padding: 36px 42px; box-shadow: 0 6px 24px rgba(34,51,63,.08); }}
  .head {{ display: flex; justify-content: space-between; align-items: flex-end;
      border-bottom: 2px solid #33566e; padding-bottom: 14px; }}
  .head h1 {{ margin: 0; font-size: 24px; color: #33566e; }}
  .meta {{ color: #6b7f8d; font-size: 13px; }}
  .cards {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin: 20px 0; }}
  .card {{ background: #f4f8fa; border: 1px solid #d3dee6; border-radius: 8px; padding: 12px 16px;
      }}
  .card .val {{ font-size: 22px; font-weight: 700; color: #3e6e8e; }}
  .card .lbl {{ font-size: 12px; color: #6b7f8d; margin-top: 2px; }}
  .grid {{ display: grid; grid-template-columns: 1.35fr 1fr; gap: 20px; align-items: start; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th {{ background: #33566e; color: #fff; padding: 8px 6px; text-align: center; }}
  td {{ padding: 7px 6px; border-bottom: 1px solid #e3ebf0; text-align: center; }}
  tr:nth-child(even) {{ background: #f9fbfc; }}
  tr.fail {{ background: #fdecea; color: #c0392b; }}
  .chart-box {{ text-align: center; border: 1px solid #e3ebf0; border-radius: 8px; padding: 10px; }}
  .chart-box svg {{ max-width: 100%; height: auto; }}
  .foot {{ margin-top: 24px; padding-top: 12px; border-top: 1px dashed #d3dee6; display: flex;
      justify-content: space-between; font-size: 12px; color: #6b7f8d; }}
  @media print {{ body {{ background: #fff; padding: 0; }} .sheet {{ box-shadow: none;
      padding: 16px; }} }}
</style>
</head>
<body>
<div class="sheet">
  <div class="head">
    <div>
      <h1>学生个人学业成绩单 · Official Transcript</h1>
      <div class="meta">姓名：<strong>{html.escape(report['name'])}</strong>
        &nbsp;|&nbsp; 学号：<strong>{html.escape(student_id)}</strong>
        &nbsp;|&nbsp; 统计范围：{scope_label}</div>
    </div>
    <div class="meta">GPA 标准：{html.escape(report['scheme_label'])}</div>
  </div>
  <div class="cards">
    <div class="card"><div class="val">{report['gpa']:.3f}</div>
      <div class="lbl">加权平均绩点 (GPA)</div></div>
    <div class="card"><div class="val">{report['avg']:.2f}</div>
      <div class="lbl">算术平均分</div></div>
    <div class="card"><div class="val">{report['earned_credits']} / {report['total_credits']}</div>
      <div class="lbl">已获学分 / 修读总学分</div></div>
    <div class="card"><div class="val">{report['rank']} / {report['class_size']}</div>
      <div class="lbl">同范围班级排名</div></div>
  </div>
  <div class="grid">
    <table>
      <thead><tr><th>学期</th><th>课程</th><th>学分</th><th>平时</th><th>期末</th><th>总评</th><th>绩点</th><th>等级</th></tr></thead>
      <tbody>{rows_html}</tbody>
    </table>
    <div class="chart-box">{svg_chart}</div>
  </div>
  <div class="foot">
    <span>生成时间：{now_str} · 由 Grade Manager 导出（支持浏览器 Ctrl+P 打印 A4 PDF）</span>
    <span>校验摘要 SHA-256：{verify_code}</span>
  </div>
</div>
</body>
</html>
"""
    out = Path(path)
    out.write_text(doc, encoding="utf-8")
    return out


def failed_students(db: Database, course: str = "", semester: str = "") -> list[dict]:
    return db.query_grades(course=course, semester=semester, only_failed=True)


# ---------- 备份 / 恢复 ----------
def backup_db(db: Database, dest: str | Path) -> Path:
    db.conn.commit()
    shutil.copyfile(db.path, dest)
    db.log("system", "备份数据库", str(dest))
    return Path(dest)


def restore_db(db: Database, src: str | Path) -> None:
    """恢复前先校验是合法 SQLite 且含 grades/users 表。"""
    import sqlite3

    probe = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        tables = {
            r[0]
            for r in probe.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    finally:
        probe.close()
    if "grades" not in tables or "users" not in tables:
        raise BackupError("备份文件不合法：缺少 grades/users 表")
    db.conn.close()
    shutil.copyfile(src, db.path)
    db.conn = sqlite3.connect(db.path)
    db.conn.row_factory = sqlite3.Row
    db._migrate()
    db.log("system", "恢复数据库", str(src))


# ---------- 示例数据（虚构，覆盖双学期便于演示多学期筛选与趋势） ----------
_SAMPLE_NAMES = [
    "林小满", "陈一舟", "苏晴", "顾言", "沈星河", "陆遥", "江晚", "程野",
    "白露", "韩冬", "唐梨", "宋词", "许诺", "温言", "季风", "夏禾",
    "秋实", "冬青", "春晓", "南栀", "北辰", "西洲", "东篱", "中庭",
]
_SAMPLE_COURSES = [
    ("高等数学", 0.3, 4.0),
    ("大学英语", 0.4, 3.0),
    ("Python 程序设计", 0.4, 3.0),
    ("数据结构", 0.3, 3.5),
    ("大学物理", 0.3, 3.0),
    ("思想政治", 0.5, 2.0),
]


def generate_sample_data(db: Database, seed: int = 42) -> int:
    """一键生成虚构示例数据（24 名学生 × 6 门课，单事务高速落库），返回条数。"""
    rng = random.Random(seed)
    count = 0
    sids: list[str] = []
    with db.transaction():
        if db.count_grades() > 0:
            db.create_snapshot("生成示例数据前", actor="system")
        for course, weight, credits in _SAMPLE_COURSES:
            db.set_weight(course, weight, credits, recalc=False)
        for i, name in enumerate(_SAMPLE_NAMES, start=1):
            sid = f"2024{i:04d}"
            sids.append(sid)
            ability = rng.gauss(78, 10)
            for course, _, credits in _SAMPLE_COURSES:
                regular = min(100, max(0, round(rng.gauss(ability + 4, 7))))
                final = min(100, max(0, round(rng.gauss(ability, 11))))
                db.upsert_grade(sid, name, course, regular, final, credits=credits)
                count += 1
        db.ensure_student_accounts_bulk(sids)
        db.log("system", "生成示例数据", f"{count} 条")
    return count
