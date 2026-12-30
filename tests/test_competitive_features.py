"""进阶工程特性单元测试：防爆破锁定、快照回滚、复合表头解析、多校GPA模拟、试卷诊断、RBAC脱敏、HTML成绩单。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app import charts, services
from app.database import Database
from app.exceptions import AuthLockoutError, UndoError, ValidationError
from app.theme import THEMES
from app.utils import describe, gpa_to_min_score, score_to_gpa


@pytest.fixture()
def db(tmp_path):
    database = Database(tmp_path / "test_adv.db")
    yield database
    database.close()


# ---------- 1. 登录防爆破锁定 ----------
def test_login_brute_force_lockout_and_cooldown(tmp_path):
    now = [1000.0]
    database = Database(tmp_path / "lock.db", clock=lambda: now[0])
    try:
        for _ in range(4):
            assert database.authenticate("admin", "badpass", enforce_lockout=True) is None
        # 第 5 次连续失败触发 30 秒锁定
        with pytest.raises(AuthLockoutError) as exc:
            database.authenticate("admin", "badpass", enforce_lockout=True)
        assert exc.value.remaining_seconds == 30
        # 冷却期内即便输入正确密码也拒绝认证
        with pytest.raises(AuthLockoutError):
            database.authenticate("admin", "admin123", enforce_lockout=True)
        # 冷却结束后自动恢复
        now[0] += 31.0
        user = database.authenticate("admin", "admin123", enforce_lockout=True)
        assert user is not None and user["role"] == "admin"
    finally:
        database.close()


# ---------- 2. 事务原子性与一键撤销（Snapshot Undo） ----------
def test_transaction_rollback_on_error(db):
    db.upsert_grade("20240001", "林小满", "高等数学", 80, 90)
    with pytest.raises(RuntimeError):
        with db.transaction():
            db.upsert_grade("20240002", "陈一舟", "高等数学", 70, 75)
            raise RuntimeError("模拟中途异常")
    assert db.count_grades() == 1


def test_snapshot_undo_import_and_weight_change(db):
    with pytest.raises(UndoError):
        db.undo_last_snapshot()

    services.import_rows(
        db,
        [
            {"学号": "20240001", "姓名": "林小满", "课程": "高等数学", "平时分": 80, "期末分": 90},
            {"学号": "20240002", "姓名": "陈一舟", "课程": "高等数学", "平时分": 70, "期末分": 80},
        ],
    )
    assert db.count_grades() == 2

    # 修改权重前创建快照并重算
    db.create_snapshot("改权重前")
    db.set_weight("高等数学", 0.5, 4.0, recalc=True)
    assert db.query_grades(student_id="20240001")[0]["total_score"] == 85.0

    # 第一次撤销：恢复原权重与总评 87.0
    snap1 = db.undo_last_snapshot()
    assert snap1.label == "改权重前"
    assert db.query_grades(student_id="20240001")[0]["total_score"] == 87.0

    # 第二次撤销：回滚批量导入，恢复空库
    snap2 = db.undo_last_snapshot()
    assert "批量导入" in snap2.label
    assert db.count_grades() == 0


# ---------- 3. 教务复合宽表表头拆解与门数列过滤 ----------
def test_composite_academic_wide_header_and_course_count_ignored(db, tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "成绩单"
    ws.append(["某某学院班级成绩汇总"])
    ws.append([None, None, None, None, None])
    ws.append(
        [
            "学号",
            "姓名",
            "课程门数",
            "智能机器人与无人系统，专业必修课程，必修，学分 2，学时 42，2025-2026-2",
            "嵌入式系统，跨专业选修课程，选修，学分 3.5，学时 40，2025-2026-2",
        ]
    )
    ws.append(["20240001", "林小满", "2", "85", "91"])
    ws.append(["20240002", "陈一舟", "2", "72", "80"])
    ws.append([None, None, None, "备注：虚构测试数据", None])  # 页脚行应自动跳过不报错
    path = tmp_path / "academic_wide.xlsx"
    wb.save(path)

    result = services.import_file(db, path)
    assert result["ok"] == 4
    assert result["failed"] == 0
    courses = db.all_courses()
    assert courses == ["嵌入式系统", "智能机器人与无人系统"]
    row = db.query_grades(student_id="20240001", course="嵌入式系统")[0]
    assert row["credits"] == 3.5
    assert row["semester"] == "2025-2026-2"


# ---------- 4. 多校 GPA 算法与 What-If 目标模拟器 ----------
def test_multi_gpa_schemes_and_simulator(db):
    assert score_to_gpa(85, "standard_4") == 3.7
    assert score_to_gpa(85, "pku_4") == 3.58
    assert score_to_gpa(85, "five_point") == 3.5
    assert score_to_gpa(85, "wes_4") == 4.0
    assert gpa_to_min_score(3.7, "standard_4") == 85.0
    assert gpa_to_min_score(4.2, "standard_4") is None

    # 当前两门课：高等数学 4 学分 55 分（GPA 0），大学英语 4 学分 85 分（GPA 3.7）-> 当前 GPA 1.85
    db.upsert_grade("20240001", "林小满", "高等数学", 55, 55, credits=4.0)
    db.upsert_grade("20240001", "林小满", "大学英语", 85, 85, credits=4.0)

    # 不重修、仅新修 4 学分想冲 3.5 -> 即使满绩 4.0 也达不到
    impossible = services.simulate_target_gpa(
        db, "20240001", target_gpa=3.5, planned_credits=4.0
    )
    assert not impossible.achievable

    # 勾选重修「高等数学」+ 新修 4 学分冲 3.5 -> 完全可行
    possible = services.simulate_target_gpa(
        db,
        "20240001",
        target_gpa=3.5,
        planned_credits=4.0,
        retake_courses=["高等数学"],
    )
    assert possible.achievable
    assert possible.required_future_gpa == 3.4
    assert possible.estimated_score_needed is not None


# ---------- 5. 试卷质量诊断与异常分差检测 ----------
def test_exam_quality_diagnosis_and_anomalies(db):
    scores = [96, 94, 91, 88, 82, 76, 71, 65, 58, 45]
    stats = describe(scores)
    assert stats["discrimination"] > 0.3
    assert "diagnosis" in stats

    # 平时 98、期末 45 -> 分差 53 触发异常检测
    db.upsert_grade("20240001", "林小满", "高等数学", 98, 45)
    db.upsert_grade("20240002", "陈一舟", "高等数学", 82, 80)
    anomalies = services.detect_score_anomalies(db, threshold=25.0)
    assert len(anomalies) == 1
    assert anomalies[0]["student_id"] == "20240001"
    assert anomalies[0]["gap"] == 53.0

    fig = charts.regular_vs_final_figure(db.query_grades(), THEMES["nordic"])
    assert len(fig.axes) == 1


# ---------- 6. 学生角色 RBAC 排名脱敏 & HTML 成绩单导出 ----------
def test_rbac_ranking_masking_and_html_transcript(db, tmp_path):
    db.upsert_grade("20240001", "林小满", "高等数学", 92, 95, credits=4.0)
    db.upsert_grade("20240002", "陈一舟", "高等数学", 50, 55, credits=4.0)

    student_view = services.class_ranking(db, viewer_student_id="20240001")
    self_row = next(r for r in student_view if r["is_self"])
    other_row = next(r for r in student_view if not r["is_self"])
    assert self_row["student_id"] == "20240001"
    assert self_row["name"] == "林小满"
    assert "*" in other_row["student_id"]
    assert other_row["name"] == "陈**"
    assert other_row["failed"] == "—"

    out = services.export_transcript_html(db, "20240001", tmp_path / "transcript.html")
    content = out.read_text(encoding="utf-8")
    assert "<svg" in content
    assert "林小满" in content
    assert "SHA-256" in content

    with pytest.raises(ValidationError):
        services.export_transcript_html(db, "99999999", tmp_path / "none.html")
