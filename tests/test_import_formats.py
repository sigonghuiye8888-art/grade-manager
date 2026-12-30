"""导入格式适配测试：全部虚构数据，覆盖教务导出常见成绩单形态。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app import services
from app.database import Database
from app.importing import parse_score_cell


@pytest.fixture()
def db(tmp_path):
    database = Database(tmp_path / "test.db")
    yield database
    database.close()


def _write_xlsx(path, sheets):
    """sheets: {sheet名: [[行...], ...]}，支持 (值, 合并范围) 元组行。"""
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        merges = []
        for row in rows:
            if isinstance(row, tuple) and row and row[0] == "__merge__":
                merges.append(row[1])
            else:
                ws.append(row)
        for rng in merges:
            ws.merge_cells(rng)
    wb.save(path)
    return path


# ---------- 成绩形态 ----------
def test_parse_score_cell_forms():
    assert parse_score_cell(88.5) == (88.5, "ok")
    assert parse_score_cell("92分") == (92.0, "ok")
    assert parse_score_cell("优秀") == (95.0, "converted")
    assert parse_score_cell("良") == (85.0, "converted")
    assert parse_score_cell("B+") == (88.0, "converted")
    assert parse_score_cell("F") == (50.0, "converted")
    assert parse_score_cell("缺考") == (None, "缺考")
    assert parse_score_cell("缓考") == (None, "缓考")
    assert parse_score_cell("") == (None, "empty")
    assert parse_score_cell(None) == (None, "empty")
    assert parse_score_cell("abc")[1] == "invalid"
    assert parse_score_cell(120)[1] == "invalid"


def test_import_grade_levels_and_markers(db, tmp_path):
    path = tmp_path / "levels.csv"
    path.write_text(
        "学号,姓名,课程,平时成绩,期末成绩\n"
        "20240001,林小满,体育,优秀,良好\n"
        "20240002,陈一舟,体育,A,B\n"
        "20240003,苏晴,体育,80,缺考\n"
        "20240004,顾言,体育,缓考,缓考\n"
        "20240005,沈星河,体育,,\n",
        encoding="utf-8")
    result = services.import_file(db, path)
    assert result["ok"] == 2
    assert result["converted"] == 4
    assert result["skipped"] == 3
    assert result["skip_reasons"]["缺考"] == 1
    assert result["skip_reasons"]["缓考"] == 1
    rows = {r["student_id"]: r for r in db.query_grades()}
    assert rows["20240001"]["regular_score"] == 95.0
    assert rows["20240002"]["final_score"] == 85.0


# ---------- 教务导出：多行表头 / 合并单元格 / 别名 ----------
def test_import_academic_export_multiline_header(db, tmp_path):
    path = _write_xlsx(tmp_path / "jw.xlsx", {"成绩单": [
        ["某某大学学生成绩单"],
        ["2025-2026学年第一学期  行政班：计科1班"],
        ["学生学号", "学生姓名", "行政班", "课程名称", "学分",
         "平时成绩（30%）", "卷面成绩", "综合成绩", "绩点"],
        ["20240001", "林小满", "计科1班", "高等数学", 4, 88, 92, 90.8, 4.0],
        ["20240002", "陈一舟", "计科1班", "高等数学", 4, 70, 60, 63, 1.0],
        ["平均分", "", "", "", "", "", "", 76.9, ""],
    ]})
    result = services.import_file(db, path)
    assert result["ok"] == 2
    assert result["header_row"] == 3
    assert result["format"] == "长表"
    assert result["skipped"] == 1  # 平均分汇总行
    row = db.query_grades(student_id="20240001")[0]
    assert row["semester"] == "2025-2026-1"  # 学期取自标题行
    assert row["credits"] == 4.0             # 绩点列没有误当学分


def test_import_merged_title_and_header(db, tmp_path):
    path = _write_xlsx(tmp_path / "merged.xlsx", {"成绩": [
        ["某某学院 2025-2026学年第二学期成绩汇总表"],
        ("__merge__", "A1:F1"),
        ["考生号", "姓名", "科目", "平时", "期末", "总评"],
        ["20240001", "林小满", "数据结构", 90, 80, 83],
    ]})
    result = services.import_file(db, path)
    assert result["ok"] == 1
    assert result["header_row"] == 2
    assert db.query_grades()[0]["semester"] == "2025-2026-2"


# ---------- 结构变体 ----------
def test_import_long_total_only(db, tmp_path):
    path = tmp_path / "total.csv"
    path.write_text("学号;姓名;课程名称;学年学期;总成绩\n"
                    "20240001;林小满;操作系统;2025-2026-1;86.5\n",
                    encoding="utf-8")
    result = services.import_file(db, path)
    assert result["ok"] == 1
    assert result["format"] == "长表（仅总评）"
    row = db.query_grades()[0]
    assert row["total_score"] == 86.5


def test_import_wide_subcolumns_single_header(db, tmp_path):
    path = _write_xlsx(tmp_path / "sub.xlsx", {"成绩": [
        ["学号", "姓名", "班级", "高等数学平时", "高等数学期末",
         "大学英语（平时）", "大学英语（期末）", "平均分"],
        ["20240001", "林小满", "计科1班", 90, 80, 85, 95, 87.5],
        ["20240002", "陈一舟", "计科1班", 60, 50, None, None, 55],
    ]})
    result = services.import_file(db, path)
    assert result["ok"] == 3  # 陈一舟英语空成绩跳过
    assert "子列" in result["format"]
    math = db.query_grades(student_id="20240001", course="高等数学")[0]
    assert (math["regular_score"], math["final_score"]) == (90.0, 80.0)


def test_import_wide_double_header(db, tmp_path):
    path = _write_xlsx(tmp_path / "double.xlsx", {"成绩": [
        ["学号", "姓名", "高等数学", None, "大学英语", None],
        ("__merge__", "C1:D1"),
        ("__merge__", "E1:F1"),
        [None, None, "平时", "期末", "平时", "期末"],
        ["20240001", "林小满", 90, 80, 85, 95],
    ]})
    result = services.import_file(db, path)
    assert result["ok"] == 2
    assert result["header_row"] == 1
    assert "子列" in result["format"]
    eng = db.query_grades(course="大学英语")[0]
    assert (eng["regular_score"], eng["final_score"]) == (85.0, 95.0)


def test_import_single_course_from_title(db, tmp_path):
    path = _write_xlsx(tmp_path / "single.xlsx", {"成绩单": [
        ["2025-2026学年第一学期"],
        ["高等数学成绩单"],
        ["学号", "姓名", "平时成绩", "期末成绩"],
        ["20240001", "林小满", 88, 92],
        ["20240002", "陈一舟", 70, "缺考"],
    ]})
    result = services.import_file(db, path)
    assert result["ok"] == 1
    assert result["format"] == "单科成绩单"
    assert db.query_grades()[0]["course"] == "高等数学"
    assert result["skip_reasons"]["缺考"] == 1


def test_import_single_course_from_sheet_name(db, tmp_path):
    path = _write_xlsx(tmp_path / "sheet_course.xlsx", {"数据结构": [
        ["学号", "姓名", "成绩"],
        ["20240001", "林小满", 91],
    ]})
    result = services.import_file(db, path)
    assert result["ok"] == 1
    assert db.query_grades()[0]["course"] == "数据结构"


def test_import_multi_sheet(db, tmp_path):
    path = _write_xlsx(tmp_path / "multi.xlsx", {
        "计科1班": [["学号", "姓名", "高等数学", "大学英语"],
                    ["20240001", "林小满", 88, 92]],
        "计科2班": [["学号", "姓名", "课程", "平时分", "期末分"],
                    ["20240002", "陈一舟", "数据结构", 80, 90]],
        "说明": [["本表为虚构演示数据"]],
    })
    result = services.import_file(db, path)
    assert result["ok"] == 3
    assert len(result["sheets"]) == 3
    assert "3 个 sheet" in result["format"]
    by_name = {s["name"]: s for s in result["sheets"]}
    assert by_name["计科1班"]["ok"] == 2
    assert by_name["说明"]["ok"] == 0


# ---------- 编码 / 分隔符 / 老格式 ----------
def test_import_gbk_semicolon_csv(db, tmp_path):
    path = tmp_path / "gbk.csv"
    path.write_bytes("学号;姓名;课程;平时分;期末分\n"
                     "20240001;林小满;高等数学;88;92\n".encode("gbk"))
    result = services.import_file(db, path)
    assert result["ok"] == 1
    assert db.query_grades()[0]["name"] == "林小满"


def test_import_utf8_bom_tab_txt(db, tmp_path):
    path = tmp_path / "tab.txt"
    path.write_bytes("学号\t姓名\t课程\t平时分\t期末分\n"
                     "20240001\t林小满\t高等数学\t88\t92\n"
                     .encode("utf-8-sig"))
    result = services.import_file(db, path)
    assert result["ok"] == 1


def test_import_xls_without_xlrd_prompts(db, tmp_path, monkeypatch):
    import builtins
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "xlrd":
            raise ImportError("no xlrd")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    path = tmp_path / "old.xls"
    path.write_bytes(b"\xd0\xcf\x11\xe0" + b"\x00" * 100)  # OLE 魔数
    result = services.import_file(db, path)
    assert result["ok"] == 0
    assert "xlrd" in result["errors"][0]
    assert "另存为" in result["errors"][0]


# ---------- 预览与报告 ----------
def test_preview_import_does_not_write(db, tmp_path):
    path = tmp_path / "preview.csv"
    path.write_text("标题行\n学号,姓名,高等数学,大学英语\n"
                    "20240001,林小满,88,缺考\n", encoding="utf-8")
    preview = services.preview_import(path)
    assert preview["ok"] == 1
    assert preview["header_row"] == 2
    assert preview["format"].startswith("宽表")
    assert preview["skip_reasons"]["缺考"] == 1
    assert db.count_grades() == 0  # 预览不入库
    result = services.import_file(db, path)
    assert result["ok"] == 1
    assert db.count_grades() == 1
