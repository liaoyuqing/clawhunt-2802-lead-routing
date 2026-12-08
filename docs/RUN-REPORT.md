# 运行报告（工单 2802 / E2E-028）

本文件记录真实执行环境、命令、输出与结论；对应日志在 `docs/checks/`。所有时间与数值均来自本机实际运行。

## 1. 环境

| 项 | 值 |
| --- | --- |
| 操作系统 | Windows 11（本地） |
| Python | 3.11.9 |
| pytest | 8.3.4 |
| FastAPI | 0.115.6 |
| SQLAlchemy | 2.0.36 |
| httpx | 0.28.1 |
| 默认数据库 | 内存 SQLite（`sqlite+pysqlite:///:memory:`，连接开启外键约束） |
| 可选数据库 | PostgreSQL 16.16（psycopg 3.2.3，独立 schema 隔离） |

## 2. 默认一键复跑（SQLite）

```bash
python -m pytest -v
```

真实结果（`docs/checks/pytest-sqlite.log`）：

```text
41 passed, 1 warning in 0.93s
```

仅有的 1 条 warning 来自 starlette TestClient 内部对 anyio 私有别名的引用（`anyio.abc.BlockingPortal` 弃用提示），
与本仓库代码无关，也不影响退出码。

## 3. 逐条 AC 状态表

```bash
python scripts/ac_report.py
```

真实结果（`docs/checks/ac-states.log`）：

```text
AC=1 | item=官网线索归属组 | expected=招商 A 组 | actual=招商 A 组 | verdict=PASS | evidence=tests/test_ac1_ownership.py
AC=1 | item=官网线索承接人 | expected=A-001 | actual=A-001 | verdict=PASS | evidence=tests/test_ac1_ownership.py
AC=4 | item=主管通知条数 | expected=1 | actual=1 | verdict=PASS | evidence=tests/test_ac4_public_pool.py
SUMMARY | checks=20 | failures=0 | verdict=PASS
```

20 项检查覆盖：AC1 的 4 类来源 ×（归属组 + 承接人）共 10 项、AC2 的承接人/负载快照/命中原因 3 项、
AC3 的分配记录数/规则 ID 非空/规则 ID 来自配置/优先级序列 4 项、AC4 的 owner/公海状态/通知条数/通知接收人/公海列表 5 项。
脚本退出码 0；任一项不一致即 `failures` 累加并返回 1。

## 4. 反向对照（证明断言会变红）

```bash
python scripts/negative_control.py
```

脚本在临时目录内把 `direction_group_map` 整体对调（人工智能/企业服务 → B 组，智能制造/新消费 → A 组），
用 `TEST_RULES_PATH` 指向这份临时配置跑 AC1 的归属用例，要求 pytest 必须失败。真实输出（`docs/checks/negative-control.log`）：

```text
NEGATIVE-CONTROL | target=tests/test_ac1_ownership.py::test_four_source_leads_route_to_expected_owner
NEGATIVE-CONTROL | exit_code=1
E             + public_pool
FAILED tests/test_ac1_ownership.py::test_four_source_leads_route_to_expected_owner
NEGATIVE-CONTROL | verdict=DETECTED（映射被对调后断言如期变红）
```

若断言写成「永远为真」，脚本会输出 `verdict=NOT-DETECTED` 并返回 1，从而反向证明用例的有效性。

## 5. PostgreSQL 16 复跑

同一套用例，只改环境变量（连接串不写进仓库）：

```bash
pip install -r requirements-pg.txt
export TEST_DATABASE_URL="postgresql+psycopg://<user>:<password>@<host>:<port>/<database>"
export TEST_DB_SCHEMA=clawhunt2802
python -m pytest -v
```

真实结果（`docs/checks/pytest-pg16.log`）：

```text
41 passed, 1 warning in 147.09s (0:02:27)
```

PG 版本 16.16，远程实例经 SSH 隧道访问，耗时主要花在每次请求的网络往返上（SQLite 为 0.93s）。

### 5.1 PG 复跑抓到的一个真实缺陷（已修）

首轮 PG 运行 40 passed / 1 failed：`test_referral_with_unknown_member_falls_back_to_pool` 触发
`ForeignKeyViolation: leads_referral_member_id_fkey`——转介绍人不存在时，代码把请求里的未知会员 ID 直接写进了
`leads.referral_member_id`，SQLite 默认不校验外键所以没暴露，PG 立刻拒绝。

修复方式：写入前校验会员存在性，不存在则列存 NULL、把原始请求 ID 只作为判定上下文传给规则链，
归属原因仍记录「转介绍人不存在或已失效」，线索照常落公海。同时给 SQLite 连接加 `PRAGMA foreign_keys=ON`，
让两套库行为一致。修复后两套库均 41 passed（日志见 `docs/checks/pytest-sqlite.log` 与 `docs/checks/pytest-pg16.log`）。

## 6. 干净副本复跑

```bash
# 把源码目录复制到仓库外的新目录，重建虚拟环境后执行
python -m venv .venv
pip install -r requirements.txt
python -m pytest -v
```

副本运行结果见 `docs/checks/clean-verify.log`：`41 passed in 1.47s`，`exit_code=0`。副本日志同样经过 `scripts/sanitize_log.py` 处理，本机绝对路径替换为占位符。

## 7. 结论

- 41 条用例在 SQLite 与 PostgreSQL 16 上均全绿；20 项 AC 状态全部 PASS；反向对照按预期变红。
- 覆盖四类来源归属、A/B 组在跟最少分配、规则 ID 回溯、无法识别方向落公海与主管通知，以及非法输入、越权、边界、幂等。
- 已知缺口：线索跟进/转化/再分配、公海领取、通知外发通道、AI 初判均不在本切片范围。

