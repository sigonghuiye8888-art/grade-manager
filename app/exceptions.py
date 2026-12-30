"""异常体系：业务异常与系统异常分离，UI 层统一捕获展示。

ValidationError 同时继承 ValueError 以兼容标准库调用方约定。
"""
from __future__ import annotations


class GradeManagerError(Exception):
    """所有业务异常的基类。"""


class ValidationError(GradeManagerError, ValueError):
    """输入校验失败（分数越界、字段缺失、参数非法等）。"""


class AuthError(GradeManagerError):
    """认证/权限失败。"""


class AuthLockoutError(AuthError):
    """连续登录失败触发防爆破冷却锁定。"""

    def __init__(self, username: str, remaining_seconds: int):
        self.username = username
        self.remaining_seconds = remaining_seconds
        super().__init__(f"账号 {username} 登录失败次数过多，请 {remaining_seconds} 秒后再试")


class ImportDataError(GradeManagerError):
    """导入文件格式或内容不合法。"""


class BackupError(GradeManagerError, ValueError):
    """备份/恢复失败。"""


class UndoError(GradeManagerError):
    """无可撤销快照或回滚失败。"""
