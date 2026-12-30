"""核心逻辑单元测试：哈希、权重、GPA、统计、导入导出、排名、备份。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app import auth, services
from app.database import Database
from app.utils import describe, distribution, parse_score, score_to_gpa, weighted_total


@pytest.fixture()
def db(tmp_path):
    database = Database(tmp_path / "test.db")
    yield database
    database.close()


# ---------- auth ----------
def test_password_hash_and_verify():
    digest, salt = auth.hash_password("secret123")
    assert digest != "secret123"
    assert auth.verify_password("secret123", digest, salt)
    assert not auth.verify_password("wrong", digest, salt)


def test_password_salt_is_random():
    assert auth.hash_password("same123")[0] != auth.hash_password("same123")[0]


def test_validate_password():
    assert auth.validate_password("123") is not None
    assert auth.validate_password("123456") is not None
    assert auth.validate_password("abc123") is None


def test_default_admin_login(db):
    assert db.authenticate("admin", "admin123")["role"] == "admin"
    assert db.authenticate("admin", "wrong") is None


def test_change_password(db):
    assert db.change_password("admin", "admin123", "newpass1") is None
    assert db.authenticate("admin", "newpass1") is not None
    assert db.change_password("admin", "bad-old", "whatever1") is not None


# ---------- utils ----------
def test_weighted_total():
    assert weighted_total(80, 90, 0.3) == 87.0
    assert weighted_total(100, 60, 0.5) == 80.0
    assert weighted_total(50, 50, 0.0) == 50.0


def test_score_to_gpa():
    assert score_to_gpa(95) == 4.0
    assert score_to_gpa(85) == 3.7
    assert score_to_gpa(60) == 1.0
    assert score_to_gpa(59) == 0.0


def test_describe_and_distribution():
    stats = describe([90, 80, 70, 50])
    assert stats["count"] == 4
    assert stats["mean"] == 72.5
    assert stats["pass_rate"] == 75.0
    assert stats["fail_count"] == 1
    assert distribution([95, 85, 75, 65, 55]) == [
        ("<60", 1), ("60-69", 1), ("70-79", 1), ("80-89", 1), ("90-100", 1)]


def test_parse_score_validation():
    assert parse_score("88.5") == 88.5
    with pytest.raises(ValueError):
        parse_score("abc")
    with pytest.raises(ValueError):
        parse_score(101)


# ---------- database / services ----------
def test_grade_crud_and_weight_recalc(db):
    db.set_weight("高等数学", 0.3, 4.0, recalc=False)
    total = db.upsert_grade("20240001", "林小满", "高等数学", 80, 90)
    assert total == 87.0
    db.set_weight("高等数学", 0.5, 4.0, recalc=True)
    row = db.query_grades(student_id="20240001")[0]
    assert row["total_score"] == 85.0
    db.delete_grade("20240001", "高等数学", row["semester"])
    assert db.count_grades() == 0


def test_import_with_error_report(db):
    rows = [
        {"学号": "20240001", "姓名": "林小满", "课程": "高等数学",
         "平时分": "80", "期末分": "90"},
        {"学号": "20240002", "姓名": "陈一舟", "课程": "高等数学",
         "平时分": "abc", "期末分": "90"},
        {"学号": "", "姓名": "无名", "课程": "高等数学",
         "平时分": "80", "期末分": "90"},
    ]
    result = services.import_rows(db, rows)
    assert result["ok"] == 1
    assert result["failed"] == 2
    assert len(result["errors"]) == 2
    # 导入自动开通学生账号
    assert db.authenticate("20240001", "240001") is not None


def test_export_import_roundtrip(db, tmp_path):
    services.generate_sample_data(db)
    rows = db.query_grades()
    csv_path = services.export_csv(rows, tmp_path / "out.csv")
    db2 = Database(tmp_path / "test2.db")
    result = services.import_file(db2, csv_path)
    assert result["ok"] == len(rows)
    assert db2.count_grades() == len(rows)
    db2.close()


def test_import_wide_table_xlsx(db, tmp_path):
    """宽表：学号+姓名+每列一门课程总分，自动展开为长表。"""
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "成绩"
    ws.append(["学号", "姓名", "高等数学", "大学英语", "数据结构"])
    ws.append(["20240001", "林小满", 88, 92, 85])
    ws.append(["20240002", "陈一舟", 55, 78, None])  # 缺考一门应跳过
    path = tmp_path / "wide.xlsx"
    wb.save(path)
    result = services.import_file(db, path)
    assert result["ok"] == 5
    assert result["failed"] == 0
    rows = db.query_grades(student_id="20240001")
    assert len(rows) == 3
    # 宽表只有总分：平时=期末=总分，权重重算不改变总评
    assert all(r["regular_score"] == r["final_score"] == r["total_score"]
               for r in rows)


def test_import_unrecognized_header_reports_reason(db, tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("甲,乙,丙\n1,2,3\n", encoding="utf-8")
    result = services.import_file(db, path)
    assert result["ok"] == 0
    assert result["errors"] and "表头未识别" in result["errors"][0]


def test_sample_data_and_ranking(db):
    count = services.generate_sample_data(db)
    assert count == 24 * 6
    ranking = services.class_ranking(db)
    assert len(ranking) == 24
    assert ranking[0]["gpa"] >= ranking[-1]["gpa"]
    report = services.student_report(db, ranking[0]["student_id"])
    assert report["rank"] == 1
    assert report["total_credits"] > 0


def test_backup_and_restore(db, tmp_path):
    services.generate_sample_data(db)
    backup = services.backup_db(db, tmp_path / "backup.db")
    db.clear_grades()
    assert db.count_grades() == 0
    services.restore_db(db, backup)
    assert db.count_grades() == 24 * 6


def test_score_distribution_by_course(db):
    # 高等数学：95/85/55 -> 90-100、80-89、<60 各 1 人
    for sid, score in (("20240001", 95), ("20240002", 85), ("20240003", 55)):
        db.upsert_grade(sid, "学生", "高等数学", score, score)
    # 大学英语：75/65 -> 70-79、60-69 各 1 人
    for sid, score in (("20240001", 75), ("20240002", 65)):
        db.upsert_grade(sid, "学生", "大学英语", score, score)

    math = services.score_distribution(db, course="高等数学")
    assert math["label"] == "高等数学"
    assert math["count"] == 3
    assert math["buckets"] == [("<60", 1), ("60-69", 0), ("70-79", 0),
                               ("80-89", 1), ("90-100", 1)]

    english = services.score_distribution(db, course="大学英语")
    assert english["count"] == 2
    assert english["buckets"] == [("<60", 0), ("60-69", 1), ("70-79", 1),
                                  ("80-89", 0), ("90-100", 0)]

    # 全部课程 = 两门课之和
    overall = services.score_distribution(db)
    assert overall["label"] == "全部课程"
    assert overall["count"] == 5
    assert [c for _, c in overall["buckets"]] == [1, 1, 1, 1, 1]
    assert overall["mean"] == 75.0

    # 不存在的课程返回全零，不抛错
    empty = services.score_distribution(db, course="不存在的课程")
    assert empty["count"] == 0
    assert all(c == 0 for _, c in empty["buckets"])


def test_course_average_highlight():
    from app import charts
    from app.theme import THEMES

    stats = [{"course": "高等数学", "mean": 80.0},
             {"course": "大学英语", "mean": 70.0}]
    theme = THEMES["nordic"]
    fig = charts.course_average_figure(stats, theme, highlight_course="高等数学")
    bars = fig.axes[0].patches
    # barh 逆序绘制：patches[0]=大学英语（淡出），patches[1]=高等数学（高亮）
    assert bars[0].get_alpha() == 0.28
    assert bars[1].get_alpha() in (None, 1.0)
    assert bars[1].get_linewidth() == 1.4
    # 不指定/指定不存在的课程时全部正常显示
    for highlight in ("", "不存在的课程"):
        fig = charts.course_average_figure(stats, theme,
                                           highlight_course=highlight)
        assert all(b.get_alpha() in (None, 1.0) for b in fig.axes[0].patches)


def test_failed_query(db):
    db.upsert_grade("20240001", "林小满", "高等数学", 40, 50)
    db.upsert_grade("20240002", "陈一舟", "高等数学", 90, 95)
    failed = services.failed_students(db, course="高等数学")
    assert len(failed) == 1
    assert failed[0]["student_id"] == "20240001"
