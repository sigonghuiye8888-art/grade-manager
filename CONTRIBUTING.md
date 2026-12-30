# 贡献指南

## 开发环境
```bash
python -m venv .venv
pip install -r requirements.txt pytest ruff
python main.py
```

## 提交前自检
```bash
ruff check app tests main.py
python -m compileall -q app main.py
pytest -q
```

## 约定
- 分层边界：UI 不直接写 SQL，业务逻辑放 `app/services.py`，数据访问放 `app/database.py`
- 新增业务逻辑必须带单元测试；示例数据只能用虚构姓名/学号
- 提交信息用祈使句，说明改了什么与为什么
