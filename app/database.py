"""SQLite 数据层：用户、成绩、课程权重、快照回滚、操作日志、设置。

设计要点：
- 密码只存 PBKDF2 哈希 + 盐（见 auth.py），并带连续失败冷却防爆破。
- 支持嵌套安全的 transaction() 上下文管理器，批量导入/重算/回滚单事务原子提交。
- 内置 snapshots 快照表，对批量导入、权重重算、删除与清空提供一键撤销（Undo）。
"""
from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path

from . import auth
from .exceptions import AuthLockoutError, UndoError, ValidationError
from .models import CourseWeight, Grade, SnapshotInfo
from .utils import weighted_total

DEFAULT_ADMIN = ("admin", "admin123")
DEFAULT_WEIGHT = 0.3
DEFAULT_SEMESTER = "2025-2026-1"


class Database:
    SCHEMA_VERSION = 3

    def __init__(
        self,
        path: str | Path = "grade_manager.db",
        clock: Callable[[], float] | None = None,
    ):
        self.path = str(path)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self._in_tx = False
        self.login_tracker = (
            auth.LoginAttemptTracker(clock=clock)
            if clock is not None
            else auth.LoginAttemptTracker()
        )
        self._init_tables()
        self._migrate()
        self._init_defaults()

    # ---------- 事务控制 ----------
    def _commit(self) -> None:
        if not self._in_tx:
            self.conn.commit()

    @contextlib.contextmanager
    def transaction(self):
        """单事务上下文：内部多次写操作合并为一次磁盘提交，异常整体回滚。"""
        if self._in_tx:
            yield
            return
        self._in_tx = True
        try:
            yield
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        finally:
            self._in_tx = False

    # ---------- 数据库版本与迁移 ----------
    def _migrate(self) -> None:
        """基于 PRAGMA user_version 的增量迁移，旧库自动平滑升级。"""
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 1:
            version = 1
        if version < 2:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS op_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL, actor TEXT NOT NULL,
                    action TEXT NOT NULL, detail TEXT
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY, value TEXT
                );
                """
            )
            version = 2
        if version < 3:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    label TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_grades_semester ON grades(semester);
                """
            )
            version = 3
        self.conn.execute(f"PRAGMA user_version = {self.SCHEMA_VERSION}")
        self.conn.commit()

    # ---------- 初始化 ----------
    def _init_tables(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                username   TEXT PRIMARY KEY,
                pw_hash    TEXT NOT NULL,
                salt       TEXT NOT NULL,
                role       TEXT NOT NULL CHECK (role IN ('admin', 'student')),
                student_id TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS grades (
                student_id    TEXT NOT NULL,
                name          TEXT NOT NULL,
                course        TEXT NOT NULL,
                semester      TEXT NOT NULL DEFAULT '2025-2026-1',
                credits       REAL NOT NULL DEFAULT 2.0,
                regular_score REAL NOT NULL,
                final_score   REAL NOT NULL,
                total_score   REAL NOT NULL,
                PRIMARY KEY (student_id, course, semester)
            );
            CREATE TABLE IF NOT EXISTS course_weights (
                course  TEXT PRIMARY KEY,
                weight  REAL NOT NULL,
                credits REAL NOT NULL DEFAULT 2.0
            );
            CREATE TABLE IF NOT EXISTS op_logs (
                id      INTEGER PRIMARY KEY AUTOINCREMENT,
                ts      TEXT NOT NULL,
                actor   TEXT NOT NULL,
                action  TEXT NOT NULL,
                detail  TEXT
            );
            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT
            );
            CREATE TABLE IF NOT EXISTS snapshots (
                id      INTEGER PRIMARY KEY AUTOINCREMENT,
                ts      TEXT NOT NULL,
                actor   TEXT NOT NULL,
                label   TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_grades_course ON grades(course);
            CREATE INDEX IF NOT EXISTS idx_grades_student ON grades(student_id);
            CREATE INDEX IF NOT EXISTS idx_grades_semester ON grades(semester);
            """
        )
        self.conn.commit()

    def _init_defaults(self) -> None:
        cur = self.conn.execute("SELECT COUNT(*) FROM users")
        if cur.fetchone()[0] == 0:
            self.create_user(*DEFAULT_ADMIN, role="admin")
        self.conn.execute(
            "INSERT OR IGNORE INTO course_weights(course, weight, credits) "
            "VALUES ('DEFAULT', ?, 2.0)",
            (DEFAULT_WEIGHT,),
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---------- 日志与设置 ----------
    def log(self, actor: str, action: str, detail: str = "") -> None:
        self.conn.execute(
            "INSERT INTO op_logs(ts, actor, action, detail) VALUES (?, ?, ?, ?)",
            (datetime.now().isoformat(timespec="seconds"), actor, action, detail),
        )
        self._commit()

    def recent_logs(self, limit: int = 200) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM op_logs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (key, value)
        )
        self._commit()

    # ---------- 快照与一键撤销（Command / Memento 回滚） ----------
    def create_snapshot(self, label: str, actor: str = "admin", max_keep: int = 15) -> int:
        """保存当前成绩表与课程权重快照，供误操作后原子回滚。"""
        grades = [
            dict(r)
            for r in self.conn.execute(
                "SELECT student_id, name, course, semester, credits, "
                "regular_score, final_score, total_score FROM grades"
            ).fetchall()
        ]
        weights = [
            dict(r)
            for r in self.conn.execute(
                "SELECT course, weight, credits FROM course_weights"
            ).fetchall()
        ]
        payload = json.dumps(
            {"grades": grades, "weights": weights}, ensure_ascii=False, separators=(",", ":")
        )
        cur = self.conn.execute(
            "INSERT INTO snapshots(ts, actor, label, payload) VALUES (?, ?, ?, ?)",
            (datetime.now().isoformat(timespec="seconds"), actor, label, payload),
        )
        snap_id = int(cur.lastrowid)
        self.conn.execute(
            "DELETE FROM snapshots WHERE id NOT IN "
            "(SELECT id FROM snapshots ORDER BY id DESC LIMIT ?)",
            (max_keep,),
        )
        self._commit()
        return snap_id

    def list_snapshots(self, limit: int = 10) -> list[SnapshotInfo]:
        rows = self.conn.execute(
            "SELECT id, ts, actor, label, payload FROM snapshots ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        result: list[SnapshotInfo] = []
        for r in rows:
            data = json.loads(r["payload"])
            result.append(
                SnapshotInfo(
                    id=r["id"],
                    ts=r["ts"],
                    actor=r["actor"],
                    label=r["label"],
                    grade_count=len(data.get("grades", [])),
                )
            )
        return result

    def undo_last_snapshot(self, actor: str = "admin") -> SnapshotInfo:
        """弹出最近一次快照并原子恢复成绩与课程权重。"""
        row = self.conn.execute(
            "SELECT id, ts, actor, label, payload FROM snapshots ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if not row:
            raise UndoError("当前没有可撤销的操作记录")
        data = json.loads(row["payload"])
        grades = data.get("grades", [])
        weights = data.get("weights", [])
        info = SnapshotInfo(
            id=row["id"],
            ts=row["ts"],
            actor=row["actor"],
            label=row["label"],
            grade_count=len(grades),
        )
        with self.transaction():
            self.conn.execute("DELETE FROM grades")
            if grades:
                self.conn.executemany(
                    "INSERT INTO grades(student_id, name, course, semester, credits, "
                    "regular_score, final_score, total_score) "
                    "VALUES (:student_id, :name, :course, :semester, :credits, "
                    ":regular_score, :final_score, :total_score)",
                    grades,
                )
            self.conn.execute("DELETE FROM course_weights")
            if weights:
                self.conn.executemany(
                    "INSERT INTO course_weights(course, weight, credits) "
                    "VALUES (:course, :weight, :credits)",
                    weights,
                )
            self.conn.execute("DELETE FROM snapshots WHERE id=?", (row["id"],))
            self.log(actor, "撤销操作", f"回滚「{info.label}」至 {info.grade_count} 条成绩")
        return info

    # ---------- 用户与认证 ----------
    def create_user(
        self,
        username: str,
        password: str,
        role: str,
        student_id: str | None = None,
    ) -> None:
        pw_hash, salt = auth.hash_password(password)
        self.conn.execute(
            "INSERT INTO users(username, pw_hash, salt, role, student_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                username,
                pw_hash,
                salt,
                role,
                student_id,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        self._commit()

    def check_login_lockout(self, username: str) -> int:
        return self.login_tracker.remaining_lockout(username)

    def authenticate(
        self, username: str, password: str, enforce_lockout: bool = False
    ) -> dict | None:
        if enforce_lockout:
            rem = self.login_tracker.remaining_lockout(username)
            if rem > 0:
                raise AuthLockoutError(username, rem)
        row = self.conn.execute(
            "SELECT * FROM users WHERE username=?", (username,)
        ).fetchone()
        if row and auth.verify_password(password, row["pw_hash"], row["salt"]):
            self.login_tracker.record_success(username)
            return {
                "username": row["username"],
                "role": row["role"],
                "student_id": row["student_id"],
            }
        if enforce_lockout:
            count, locked_for = self.login_tracker.record_failure(username)
            if locked_for > 0:
                self.log(username, "账号锁定", f"连续失败 {count} 次，冷却 {locked_for}s")
                raise AuthLockoutError(username, locked_for)
        return None

    def change_password(self, username: str, old: str, new: str) -> str | None:
        """成功返回 None，失败返回错误信息。"""
        if not self.authenticate(username, old):
            return "原密码不正确"
        err = auth.validate_password(new)
        if err:
            return err
        pw_hash, salt = auth.hash_password(new)
        self.conn.execute(
            "UPDATE users SET pw_hash=?, salt=? WHERE username=?",
            (pw_hash, salt, username),
        )
        self._commit()
        self.log(username, "修改密码")
        return None

    def list_users(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT username, role, student_id, created_at FROM users ORDER BY role, username"
        ).fetchall()
        return [dict(r) for r in rows]

    def delete_user(self, username: str) -> None:
        self.conn.execute("DELETE FROM users WHERE username=? AND role!='admin'", (username,))
        self._commit()

    def ensure_student_account(self, student_id: str, name: str = "") -> bool:
        """为单个学生自动开通账号（用户名=学号，初始密码=学号后6位）。已存在返回 False。"""
        exists = self.conn.execute(
            "SELECT 1 FROM users WHERE username=?", (student_id,)
        ).fetchone()
        if exists:
            return False
        self.create_user(
            student_id,
            student_id[-6:].rjust(6, "0"),
            role="student",
            student_id=student_id,
        )
        return True

    def ensure_student_accounts_bulk(self, student_ids: Iterable[str]) -> int:
        """批量开通学生账号：单次集合差集过滤已存在账号 + executemany 批量落库。"""
        unique_ids = sorted({sid for sid in student_ids if sid})
        if not unique_ids:
            return 0
        existing = {
            r[0] for r in self.conn.execute("SELECT username FROM users").fetchall()
        }
        missing = [sid for sid in unique_ids if sid not in existing]
        if not missing:
            return 0
        now = datetime.now().isoformat(timespec="seconds")
        rows_to_insert = []
        for sid in missing:
            pw_hash, salt = auth.hash_password(sid[-6:].rjust(6, "0"))
            rows_to_insert.append((sid, pw_hash, salt, "student", sid, now))
        self.conn.executemany(
            "INSERT OR IGNORE INTO users"
            "(username, pw_hash, salt, role, student_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows_to_insert,
        )
        self._commit()
        return len(rows_to_insert)

    # ---------- 课程权重 ----------
    def get_weight(self, course: str) -> float:
        row = self.conn.execute(
            "SELECT weight FROM course_weights WHERE course=?", (course,)
        ).fetchone()
        if row:
            return row[0]
        row = self.conn.execute(
            "SELECT weight FROM course_weights WHERE course='DEFAULT'"
        ).fetchone()
        return row[0] if row else DEFAULT_WEIGHT

    def get_credits(self, course: str) -> float:
        row = self.conn.execute(
            "SELECT credits FROM course_weights WHERE course=?", (course,)
        ).fetchone()
        return row[0] if row else 2.0

    def set_weight(
        self,
        course: str,
        weight: float,
        credits: float = 2.0,
        recalc: bool = True,
    ) -> int:
        """设置权重；recalc 时单事务批量重算该课程已有总评，返回受影响行数。"""
        if not (0 <= weight <= 1):
            raise ValidationError("权重必须在 0-1 之间")
        if credits <= 0:
            raise ValidationError("学分必须大于 0")
        affected = 0
        with self.transaction():
            self.conn.execute(
                "INSERT OR REPLACE INTO course_weights(course, weight, credits) VALUES (?, ?, ?)",
                (course, weight, credits),
            )
            if recalc and course != "DEFAULT":
                rows = self.conn.execute(
                    "SELECT student_id, semester, regular_score, final_score "
                    "FROM grades WHERE course=?",
                    (course,),
                ).fetchall()
                updates = [
                    (
                        weighted_total(r["regular_score"], r["final_score"], weight),
                        credits,
                        r["student_id"],
                        course,
                        r["semester"],
                    )
                    for r in rows
                ]
                if updates:
                    self.conn.executemany(
                        "UPDATE grades SET total_score=?, credits=? "
                        "WHERE student_id=? AND course=? AND semester=?",
                        updates,
                    )
                affected = len(updates)
        return affected

    def list_weights(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM course_weights ORDER BY course"
        ).fetchall()
        return [
            CourseWeight(r["course"], r["weight"], r["credits"]).__dict__
            for r in rows
        ]

    # ---------- 成绩 CRUD ----------
    def upsert_grade(
        self,
        student_id: str,
        name: str,
        course: str,
        regular: float,
        final: float,
        semester: str = DEFAULT_SEMESTER,
        credits: float | None = None,
    ) -> float:
        """新增或更新一条成绩，返回总评。"""
        weight = self.get_weight(course)
        total = weighted_total(regular, final, weight)
        if credits is None:
            credits = self.get_credits(course)
        grade = Grade(
            student_id=student_id,
            name=name,
            course=course,
            regular_score=regular,
            final_score=final,
            total_score=total,
            semester=semester,
            credits=credits,
        )
        self.conn.execute(
            "INSERT OR REPLACE INTO grades"
            "(student_id, name, course, semester, credits, "
            "regular_score, final_score, total_score) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                grade.student_id,
                grade.name,
                grade.course,
                grade.semester,
                grade.credits,
                grade.regular_score,
                grade.final_score,
                grade.total_score,
            ),
        )
        self._commit()
        return grade.total_score

    def delete_grade(self, student_id: str, course: str, semester: str) -> None:
        self.conn.execute(
            "DELETE FROM grades WHERE student_id=? AND course=? AND semester=?",
            (student_id, course, semester),
        )
        self._commit()

    def query_grades(
        self,
        keyword: str = "",
        course: str = "",
        semester: str = "",
        only_failed: bool = False,
        student_id: str = "",
    ) -> list[dict]:
        sql = "SELECT * FROM grades WHERE 1=1"
        params: list = []
        if keyword:
            sql += " AND (student_id LIKE ? OR name LIKE ? OR course LIKE ?)"
            params += [f"%{keyword}%"] * 3
        if course:
            sql += " AND course=?"
            params.append(course)
        if semester:
            sql += " AND semester=?"
            params.append(semester)
        if student_id:
            sql += " AND student_id=?"
            params.append(student_id)
        if only_failed:
            sql += " AND total_score < 60"
        sql += " ORDER BY student_id, course, semester"
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def all_courses(self) -> list[str]:
        rows = self.conn.execute(
            "SELECT DISTINCT course FROM grades ORDER BY course"
        ).fetchall()
        return [r[0] for r in rows]

    def all_semesters(self) -> list[str]:
        rows = self.conn.execute(
            "SELECT DISTINCT semester FROM grades ORDER BY semester"
        ).fetchall()
        return [r[0] for r in rows]

    def count_grades(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM grades").fetchone()[0]

    def clear_grades(self) -> None:
        self.conn.execute("DELETE FROM grades")
        self._commit()
