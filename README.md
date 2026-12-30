# Grade Manager · 多学科成绩管理与学业诊断系统

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Architecture](https://img.shields.io/badge/Architecture-Layered%20%2B%20DI-3e6e8e)
![Tests](https://img.shields.io/badge/Tests-40%20Passed-2e7d5b)
![License](https://img.shields.io/badge/License-MIT-green)

![CI](https://github.com/sigonghuiye8888-art/grade-manager/actions/workflows/ci.yml/badge.svg)
![Release](https://github.com/sigonghuiye8888-art/grade-manager/actions/workflows/release.yml/badge.svg)

面向高校教师与学生的桌面端成绩管理、教务脏数据导入、试卷质量诊断与学业规划系统。基于 **Tkinter/ttk + SQLite + matplotlib** 构建，**零第三方 GUI 框架依赖**，支持 Windows HiDPI 高清渲染与单文件 `.exe` 免安装分发。

---

## 界面预览

| 成绩管理（Nordic Winter 主题） | 试卷质量诊断与三图联动 |
| :---: | :---: |
| ![成绩管理](docs/screenshots/manage.png) | ![数据分析](docs/screenshots/analysis.png) |

| 个人成绩单、GPA 排名与能力雷达图 | Tokyo Midnight 深色主题 |
| :---: | :---: |
| ![成绩单](docs/screenshots/report.png) | ![深色主题](docs/screenshots/dark.png) |

---

## 核心竞争力与工程亮点

相比常见的 CRUD 成绩管理项目，本仓库针对真实教务痛点与生产级工程标准做了深度打磨：

- **复杂教务成绩单自适应解析引擎（`app/importing.py`）**
  - 自动适配 **长表 / 宽表 / 平时-期末子列 / 双行合并单元格表头 / 单科成绩单 / 多 Sheet 工作簿**；
  - 自动拆解 `课程名，专业必修，学分 2，学时 42，2025-2026-2` 等教务复合表头（提取课程名、学分与学期），自动识别并跳过「课程门数」统计列、页脚备注行、缺考/缓考标记，支持五级/字母等级制换算与 `UTF-8-BOM / GB18030` 编码及分隔符嗅探；导入前生成完整预览报告。
- **多校 GPA 算法引擎 + What-If 目标绩点模拟器**
  - 内置 **标准 4.0 分段制 / 北大 4.0 连续算法 / 高校 5.0 绩点制 / WES 留学 4.0 算法** 一键切换；
  - 支持学生输入目标总 GPA、未来计划修读学分并勾选拟重修的低分/挂科课程，实时反推达成目标所需的未来绩点与百分制均分。
- **教育测量学试卷质量诊断**
  - 除平均分、中位数、标准差、及格率/优秀率外，引入 **区分度指数 $D$**（前 27% 高分组与后 27% 低分组均值差）与 **分布偏度**，自动给出命题质量诊断（`正态·区分良好` / `偏易·高分集中` / `偏难·挂科预警` / `两极分化`）；
  - 内置 **平时分 vs 期末分异常分差散点检测**（高亮 $|\text{平时} - \text{期末}| \ge 25$ 的异常记录）。
- **单事务批量写入加速 + 快照一键撤销（Command / Snapshot Undo）**
  - 嵌套安全 `with db.transaction():` 将数百条导入/重算合并为 **1 次原子磁盘提交**，配合学号集合差集去重批量建号，500 条成绩导入耗时压至毫秒级；
  - SQLite v3 增量迁移内置 `snapshots` 快照表，对批量导入、课程权重重算、删除与清空支持 **一键原子回滚**。
- **安全加固与 RBAC 隐私脱敏**
  - 密码采用 `PBKDF2-HMAC-SHA256`（20 万轮迭代 + 16 字节随机盐 + 恒定时间比较），连续输错 5 次触发 **30 秒防爆破冷却锁定**；
  - 学生端查看班级排名时，服务端自动对非本人记录执行 **学号与姓名掩码脱敏** 并隐藏他人挂科数。
- **免外部依赖的可打印 A4 官方 HTML 成绩单**
  - 一键导出内嵌矢量 SVG 学科雷达图、学分汇总卡片与 `SHA-256` 防伪校验摘要的独立 HTML 成绩单，任意浏览器可直接打印为 A4 PDF。

---

## 快速开始

```bash
git clone https://github.com/sigonghuiye8888-art/grade-manager.git
cd grade-manager
pip install -r requirements.txt
python main.py
```

### 默认账号

| 角色 | 用户名 | 默认密码 | 权限范围 |
|---|---|---|---|
| 管理员 | `admin` | `admin123` | 成绩 CRUD、智能导入导出、分科权重重算、试卷统计诊断、挂科预警、全班成绩单、备份/恢复/撤销/GPA 标准切换 |
| 学生 | `学号`（如 `20240001`） | 学号后 6 位（`240001`） | 查看个人多学期成绩单、学科雷达图、脱敏班级排名、目标 GPA 模拟器、导出 HTML 成绩单、改密与主题切换 |

> **零数据秒级体验**：管理员登录后在「成绩管理」页点击 **示例数据**，即可单事务生成 24 名虚构学生 × 6 门课的演示数据；也可直接导入仓库自带的虚构样本 [`sample_data.csv`](sample_data.csv) 或 [`data/grade-manager-demo-data.csv`](data/grade-manager-demo-data.csv)。

---

## 系统架构

```mermaid
flowchart TD
    UI["UI 表现层 app/ui<br/>登录防爆破 · 主窗口 · GPA模拟器 · Toast/分页"] --> SVC["业务服务层 app/services.py<br/>导入编排 · 多校GPA/模拟 · 试卷诊断 · RBAC脱敏 · HTML成绩单"]
    SVC --> IMP["格式解析层 app/importing.py<br/>多行/合并/复合表头 · 别名归一化 · 等级换算 · 编码嗅探"]
    UI --> REPO["数据仓储层 app/database.py<br/>SQLite · v1-v3增量迁移 · 嵌套事务 · 快照回滚 · 审计日志"]
    SVC --> REPO
    SVC --> MODEL["领域与异常层 models.py / exceptions.py"]
    UI --> THEME["theme.py 三套电影胶片主题"]
    UI --> CHARTS["charts.py 无头图表与矢量SVG工厂"]
    SVC --> CHARTS
    REPO --> AUTH["auth.py PBKDF2哈希 + 冷却追踪器"]
```

详细架构与设计取舍见 [`docs/architecture.md`](docs/architecture.md)。

---

## 目录结构

```text
grade-manager/
├── main.py                              # 启动入口：CLI参数、配置/日志/DB组装、Windows HiDPI适配
├── app/
│   ├── ui/                              # Tkinter 界面层（login / main_window / dialogs / widgets）
│   ├── services.py                      # 核心业务服务：导入导出、GPA模拟、统计诊断、HTML成绩单
│   ├── importing.py                     # 教务成绩单自适应解析引擎
│   ├── database.py                      # SQLite 仓储：增量迁移、单事务上下文、快照回滚、日志
│   ├── auth.py                          # PBKDF2-HMAC-SHA256 密码哈希与防爆破锁定追踪
│   ├── utils.py                         # 多校 GPA 换算、区分度/偏度统计、隐私脱敏纯函数
│   ├── charts.py                        # matplotlib 图表与内联 SVG 工厂（无头可测）
│   ├── theme.py                         # Nordic Winter / Seoul Afterglow / Tokyo Midnight 主题
│   ├── models.py                        # dataclass 强类型领域模型
│   ├── exceptions.py                    # 业务异常层级体系
│   ├── config.py                        # 配置加载（环境变量 > config.ini > 默认值）
│   └── logging_setup.py                 # 分级滚动文件日志
├── tests/                               # 40 个单元测试（核心逻辑 + 教务格式 + 进阶工程特性）
├── docs/                                # 架构文档与真实高清截图
├── .github/workflows/
│   ├── ci.yml                           # Ubuntu + Windows × Python 3.10/3.11/3.12 矩阵 CI
│   └── release.yml                      # PyInstaller 自动打包单文件 Windows .exe 发版工作流
├── sample_data.csv                      # 虚构示例成绩数据
└── pyproject.toml                       # 打包元数据与 ruff / black 规范配置
```

---

## 开发与测试

```bash
pip install -r requirements.txt pytest ruff
ruff check app tests main.py
python -m compileall -q app tests main.py
pytest -q
```

### 打包单文件 Windows 可执行程序

推送 `v*` 标签（如 `git tag v1.1.0 && git push --tags`）将自动触发 [`.github/workflows/release.yml`](.github/workflows/release.yml) 构建并发布 `GradeManager-Windows-x64.exe`，也可在本地打包：

```bash
pip install pyinstaller
pyinstaller --noconfirm --clean --onefile --windowed --name GradeManager main.py
```

---

## 许可证

基于 [MIT License](LICENSE) 开源。仓库内所有演示数据均为随机生成的虚构数据。
