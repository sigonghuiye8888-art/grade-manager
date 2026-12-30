# 架构与工程设计说明

## 1. 分层职责

| 层级 | 模块 | 核心职责 |
|---|---|---|
| UI 表现层 | `app/ui/` | Tkinter/ttk 窗口、自定义堆叠 Toast/分页器/统计卡、Windows HiDPI 适配，仅编排事件与渲染 |
| 业务服务层 | `app/services.py` | 导入导出编排、多校 GPA 换算、What-If 目标模拟、试卷诊断、RBAC 脱敏排名、HTML 成绩单导出 |
| 格式解析层 | `app/importing.py` | 纯函数式教务表格解析（多行合并表头扫描、复合表头拆解、别名归一化、等级制换算、编码嗅探） |
| 数据仓储层 | `app/database.py` | SQLite 访问、`PRAGMA user_version` 增量迁移（v1→v3）、嵌套安全事务、`snapshots` 回滚快照、审计日志 |
| 领域与横切层 | `models.py` / `exceptions.py` / `auth.py` / `theme.py` / `charts.py` / `utils.py` | 强类型 `dataclass` 领域对象、业务异常体系、PBKDF2 哈希与防爆破追踪器、胶片主题系统、无头图表工厂 |

## 2. 关键工程决策

### 单事务批量写入与集合去重建号
- 单条编辑默认即时提交，而批量导入、权重重算、快照恢复与示例数据生成统一包裹在 `with db.transaction():` 中，将数百至上千次磁盘 I/O 合并为 **1 次原子提交**（中途异常自动 `rollback`）。
- `ensure_student_accounts_bulk()` 先通过一次查询做学号集合差集，仅对新学号执行 PBKDF2 哈希并通过 `executemany` 批量写入，二次导入同批学生新学期成绩时实现 **零重复哈希开销**。

### 可回滚审计快照（Snapshot / Memento 模式）
- 数据库 v3 迁移新增 `snapshots` 表，在批量导入、课程权重重算、删除与清空前自动保存紧凑 JSON 状态快照（自动保留最近 15 步）。
- `undo_last_snapshot()` 在单事务内弹出最近快照并恢复 `grades` 与 `course_weights`，同时写入审计日志。

### 安全与最小权限（RBAC 脱敏 + 防爆破）
- **存储安全**：PBKDF2-HMAC-SHA256（200,000 轮迭代）+ 16 字节密码学随机盐 + `hmac.compare_digest` 恒定时间比较；全量 SQL 参数化查询。
- **认证防爆破**：`LoginAttemptTracker`（支持注入虚拟时钟单测）在连续失败 5 次后触发 30 秒冷却锁定，UI 实时倒计时。
- **数据脱敏**：学生角色调用 `class_ranking(..., viewer_student_id=...)` 时，服务端对非本人记录强制执行学号掩码（`2024**02`）、姓名掩码（`陈**`）及挂科数隐藏（`—`）。

### 可测试性设计
- `charts.py` 仅产出 `matplotlib.figure.Figure` 与内联 SVG，不依赖任何 Tkinter 实例，可在无显示器的 Linux/Windows CI 中无头断言图表元素属性与矢量输出。
