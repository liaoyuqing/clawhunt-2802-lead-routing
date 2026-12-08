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

## 2. 一键复跑（默认 SQLite）

```bash
python scripts/run_all.py
```

四步全链路真实输出（`docs/checks/run-all.log` 末段）：

```text
RUN-ALL | step=离线确定性用例 | exit_code=0 | verdict=PASS
RUN-ALL | step=全量用例 | exit_code=0 | verdict=PASS
RUN-ALL | step=AC 状态表 | exit_code=0 | verdict=PASS
RUN-ALL | step=仓库卫生闸门 | exit_code=0 | verdict=PASS
SELF-SCAN | files=41 | checks=9
SELF-SCAN | hits=0 | verdict=PASS
RUN-ALL | steps=4 | failures=0
```

上表是在未设置 `PYTHONUTF8` 的中文 Windows 终端（控制台代码页 936/GBK）里跑出来的，退出码 0：`run_all.py` 先把自身 stdout/stderr 切到 UTF-8，再按「先 UTF-8、失败退 GBK」解码子进程字节流并替换非法字节，因此不会出现 `UnicodeEncodeError: 'gbk' codec ...` 提前中断。

全量用例（`docs/checks/pytest-sqlite.log`）：

```text
61 passed, 1 warning in 1.22s
```

仅有的 1 条 warning 来自 starlette TestClient 内部对 anyio 私有别名的引用（`anyio.abc.BlockingPortal` 弃用提示），
与本仓库代码无关，也不影响退出码。

## 3. 离线确定性用例（无数据库、无 HTTP）

```bash
python -m pytest -q tests/test_rules_offline.py
```

真实结果（`docs/checks/pytest-offline.log`）：`11 passed, 1 warning in 0.06s`。
这组用例只构造纯函数层的 `Catalog` / `LeadFacts` / `RuleConfig`，不建表、不连库，用于在任意机器上确定性复跑规则判定本身；
HTTP + 数据库路径的 61 条用例验证同一套判定的落地效果，两条路径结论一致。

## 4. 逐条 AC 状态表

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

## 5. 反向对照（证明断言会变红）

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

## 6. 鉴权矩阵（生产必须验签 / dev 仅联调）

```bash
python -m pytest tests/test_auth.py -v
```

真实结果（`docs/checks/auth-matrix.log`）：9 passed。覆盖：生产模式缺 `CRM_GATEWAY_SECRET` 时进程拒绝启动、
未知模式拒绝启动、缺签名 401、签名错误 401、时间戳过期（400 秒前）401、正文被篡改 401、正确签名放行（GET 200 / POST 201）、
`dev` 模式裸头放行、签名与时间戳绑定（换时间戳后旧签名失效）。生产缺密钥启动的真实输出：

```text
PRODUCTION-STARTUP | exit_code=1
RuntimeError: 启动失败：生产模式必须配置 CRM_GATEWAY_SECRET（网关共享密钥），拒绝以裸头启动
```

签名 canonical string 为 `METHOD\npath\ntimestamp\nsha256(body)` 的小写十六进制，放在 `X-Gateway-Signature` 头，
时间戳放 `X-Gateway-Timestamp`，窗口 300 秒。`dev` 模式只用于本机联调，部署环境必须显式设 `production`。

## 7. PostgreSQL 16 复跑

同一套用例，只改环境变量（连接串不写进仓库）：

```bash
pip install -r requirements-pg.txt
export TEST_DATABASE_URL="postgresql+psycopg://<user>:<password>@<host>:<port>/<database>"
export TEST_DB_SCHEMA=clawhunt2802
python -m pytest -q
```

真实结果（`docs/checks/pytest-pg16.log`）：

```text
61 passed, 1 warning in 89.73s (0:01:29)
```

PG 版本 16.16，经 SSH 隧道访问，耗时主要花在每条请求的网络往返上（SQLite 为 1.22s）。

### 7.1 PG 复跑抓到的一个真实缺陷（已修）

首轮 PG 运行 40 passed / 1 failed：`test_referral_with_unknown_member_falls_back_to_pool` 触发
`ForeignKeyViolation: leads_referral_member_id_fkey`——转介绍人不存在时，代码把请求里的未知会员 ID 直接写进了
`leads.referral_member_id`，SQLite 默认不校验外键所以没暴露，PG 立刻拒绝。

修复方式：写入前校验会员存在性，不存在则列存 NULL、把原始请求 ID 只作为判定上下文传给规则链，
归属原因仍记录「转介绍人不存在或已失效」，线索照常落公海。同时给 SQLite 连接加 `PRAGMA foreign_keys=ON`，
让两套库行为一致。修复后两套库均全绿（日志见 `docs/checks/pytest-sqlite.log` 与 `docs/checks/pytest-pg16.log`）。

## 8. 仓库卫生闸门

```bash
python scripts/self_scan.py
```

扫描仓库内全部文本文件，检查 9 类标记（回环地址两种写法、通配地址、平台令牌前缀、认证头字面量、Windows 盘符绝对路径、
40 位十六进制串、口令赋值、未完成标记）。真实输出（`docs/checks/self-scan.log`）：

```text
SELF-SCAN | files=41 | checks=9
SELF-SCAN | hits=0 | verdict=PASS
```

它是 `scripts/run_all.py` 的最后一步，退出码非零即整条链路失败。日志脱敏脚本 `scripts/sanitize_log.py` 同样只依赖正则
（盘符路径、虚拟环境路径、URL 内嵌凭据、口令赋值写法），源码不内置任何口令；需要替换的敏感值通过 `SANITIZE_SECRETS`
环境变量传入，脱敏后调用 `self_scan` 复核残留为 0。

## 9. 干净副本复跑

```bash
# 把源码目录复制到仓库外的新目录，重建虚拟环境后执行
python -m venv .venv
pip install -r requirements.txt
python -m pytest -q -p no:warnings
```

副本运行结果见 `docs/checks/clean-verify.log`：`61 passed in 2.72s`，`exit_code=0`。
副本目录不含 `.git` 与任何缓存，日志已由 `scripts/sanitize_log.py` 处理（该次残留为 0，无需替换）。

## 10. 结论

- 61 条用例在 SQLite 与 PostgreSQL 16 上均全绿；离线 11 条无数据库用例全绿；20 项 AC 状态全部 PASS；反向对照按预期变红。
- 覆盖四类来源归属、A/B 组在跟最少分配、规则 ID 回溯、无法识别方向落公海与主管通知，以及非法输入、越权、边界、幂等、
  生产验签失败的五种情形。
- 已知缺口：线索跟进/转化/再分配、公海领取、通知外发通道、AI 初判均不在本切片范围；`dev` 模式仅供联调。
