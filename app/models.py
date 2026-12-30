"""领域模型（dataclass）：Service / Repository / UI 之间传递的强类型对象。"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class User:
    username: str
    role: str  # 'admin' | 'student'
    student_id: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


@dataclass
class Grade:
    student_id: str
    name: str
    course: str
    regular_score: float
    final_score: float
    total_score: float
    semester: str = "2025-2026-1"
    credits: float = 2.0

    @property
    def passed(self) -> bool:
        return self.total_score >= 60

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_row(cls, row: dict) -> Grade:
        return cls(**{k: row[k] for k in cls.__dataclass_fields__ if k in row})


@dataclass
class CourseWeight:
    course: str
    weight: float
    credits: float = 2.0


@dataclass
class ImportResult:
    ok: int
    failed: int
    errors: list[str] = field(default_factory=list)
    skipped: int = 0
    converted: int = 0
    format: str = ""
    header_row: int = 0


@dataclass(frozen=True)
class SnapshotInfo:
    id: int
    ts: str
    actor: str
    label: str
    grade_count: int


@dataclass(frozen=True)
class GpaSimulationResult:
    current_gpa: float
    current_credits: float
    target_gpa: float
    planned_credits: float
    retake_courses: list[str]
    projected_base_gpa: float
    required_future_gpa: float
    estimated_score_needed: float | None
    achievable: bool
    max_gpa_scale: float
    advice: str
