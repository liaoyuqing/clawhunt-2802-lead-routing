# 招商闭环：四类来源线索按规则自动分配（端到端用例交付）

对应工单 2802 / 【S4-E2E-028】。本仓库交付一套可执行的端到端用例集，以及为运行这些用例而搭建的最小可运行切片：
线索进入后按 `config/assignment_rules.json` 里的规则链自动判定归属组与承接人，命中不了规则就落公海并通知主管。
用例全部通过 HTTP 接口驱动（pytest + httpx），不直接调用内部函数，因此断言的是对外契约，而不是实现细节。

仓库内容全部为虚构样例数据：组织、站点、顾问、会员、渠道名均为编造；不包含任何真实客户的账号、连接串或个人信息。

## 1. 目录与交付物

| 路径 | 作用 |
| --- | --- |
| `app/` | 可运行切片：FastAPI 路由、SQLAlchemy 模型、规则引擎、种子数据 |
| `config/assignment_rules.json` | 规则样例配置：4 条规则 + 方向归组映射（版本 1.0.0） |
| `tests/` | 41 条用例：AC1–AC4 正向断言、负向与边界、规则配置校验 |
| `scripts/ac_report.py` | 逐条 AC 状态表（固定字段，便于机器比对） |
| `scripts/negative_control.py` | 反向对照：故意对调方向映射，断言必须失败 |
| `docs/checks/` | 真实运行日志（SQLite / PostgreSQL 16 / AC 状态表 / 反向对照） |
| `docs/RUN-REPORT.md` | 运行报告：环境、命令、结果、失败长相、已知边界 |
| `README.md` | 本文件 |

## 2. 环境与安装

- Python 3.11（实测 3.11.9）
- 安装依赖：

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate；POSIX: source .venv/bin/activate
pip install -r requirements.txt
```

默认数据源是内存 SQLite（`sqlite+pysqlite:///:memory:`），无需外部服务，用例之间通过清理表数据隔离。

## 3. 一键复跑

```bash
python -m pytest -v
python scripts/ac_report.py
python scripts/negative_control.py
```

期望结果：

- `pytest`：`41 passed`
- `ac_report.py`：`SUMMARY | checks=20 | failures=0 | verdict=PASS`
- `negative_control.py`：`verdict=DETECTED`，退出码 1（这是预期值，说明断言真的会变红）

本机真实输出（`docs/checks/pytest-sqlite.log` 末行）：

```text
41 passed, 1 warning in 0.93s
```

`docs/checks/ac-states.log` 片段：

```text
AC=1 | item=官网线索归属组 | expected=招商 A 组 | actual=招商 A 组 | verdict=PASS | evidence=tests/test_ac1_ownership.py
AC=1 | item=官网线索承接人 | expected=A-001 | actual=A-001 | verdict=PASS | evidence=tests/test_ac1_ownership.py
AC=2 | item=A组线索承接人 | expected=A-001 | actual=A-001 | verdict=PASS | evidence=tests/test_ac2_least_load.py
AC=2 | item=候选负载快照 | expected={'A-001': 3, 'A-002': 5} | actual={'A-001': 3, 'A-002': 5} | verdict=PASS | evidence=tests/test_ac2_least_load.py
AC=3 | item=规则优先级序列 | expected=[30, 30, 20, 10, 999] | actual=[30, 30, 20, 10, 999] | verdict=PASS | evidence=tests/test_ac3_rule_trace.py
AC=4 | item=主管通知条数 | expected=1 | actual=1 | verdict=PASS | evidence=tests/test_ac4_public_pool.py
SUMMARY | checks=20 | failures=0 | verdict=PASS
```

反向对照（`docs/checks/negative-control.log`）：把方向归组映射整体对调后，AC1 的四来源归属断言立刻失败，
证明用例不是「怎么写都绿」的空壳：

```text
NEGATIVE-CONTROL | target=tests/test_ac1_ownership.py::test_four_source_leads_route_to_expected_owner
NEGATIVE-CONTROL | exit_code=1
FAILED tests/test_ac1_ownership.py::test_four_source_leads_route_to_expected_owner
NEGATIVE-CONTROL | verdict=DETECTED（映射被对调后断言如期变红）
```

## 4. 可选：在 PostgreSQL 16 上复跑同一套用例

用例默认跑 SQLite；换库只需给环境变量，不动代码：

```bash
pip install -r requirements-pg.txt
export TEST_DATABASE_URL="postgresql+psycopg://<user>:<password>@<host>:<port>/<database>"
export TEST_DB_SCHEMA=clawhunt2802
python -m pytest -v
```

连接串只从环境变量读取，仓库与日志里不出现账号口令。实测 PG 16.16 上同样 41 条全绿，日志见 `docs/checks/pytest-pg16.log`。
SQLite 侧已开启外键约束（连接时执行 `PRAGMA foreign_keys=ON`），两套库的行为一致。

## 5. AC 逐条对照：判据命令、边界值、失败长相

### AC1 四类来源线索归属断言全部通过

- 判据命令：`python -m pytest tests/test_ac1_ownership.py -v`
- 覆盖：官网/人工智能 → 招商 A 组、承接人 A-001；活动转化/智能制造 → 招商 B 组、B-001；
  会员转介绍 → 招商 B 组、B-001；渠道线索 → 承接人 C-001（渠道负责人），不挂到任何组。
- 边界值：B 组两名顾问负载分别是 2 与 4，断言的承接人是负载 2 的那名；渠道线索 `assigned_group_name` 为 `None`。
- 失败长相：映射被对调时输出 `AssertionError` 并在差异里出现 `+ public_pool` 或 `'招商 B 组' != '招商 A 组'`；
  漏建规则时 `assignment` 为公海，`assigned_owner_employee_no` 变成 `None`，直接与期望工号比较失败。

### AC2 A 组线索分给在跟 3 条的顾问

- 判据命令：`python -m pytest tests/test_ac2_least_load.py -v`
- 覆盖：前置 A-001 在跟 3 条、A-002 在跟 5 条；新建 A 组线索必须给 A-001，候选快照为 `{A-001: 3, A-002: 5}`，
  命中原因里带「在跟 3 条」。
- 边界值：连续分配后重算负载与并列处理——A-001 依次变为 4、5，第五条线索时两人都是 5，按入职更早/工号更小取 A-001；
  再下一条 A-001 变 6，此时才轮到 A-002。已关闭线索不计入在跟条数（`status=closed` 与软删除都被排除）。
- 失败长相：分给 A-002 时断言 `assigned_owner_employee_no == 'A-001'` 失败，差异显示 `A-002 != A-001`；
  负载口径算错（把 closed 也算进去）时，候选快照期望 `{A-001: 3, A-002: 5}` 与实际的 `{A-001: 5, ...}` 不一致。

### AC3 每条分配记录都带非空规则 ID

- 判据命令：`python -m pytest tests/test_ac3_rule_trace.py -v`
- 覆盖：5 条线索（4 类来源 + 1 条无法识别方向）各自产生且仅产生 1 条分配记录，`rule_id` 非空、符合
  `RULE-[A-Z0-9]+(-[A-Z0-9]+)*`、且能在 `config/assignment_rules.json` 里找到同名规则；`hit_reason` 以规则 ID 开头。
- 边界值：优先级序列必须是 `[30, 30, 20, 10, 999]`（方向规则 30 > 转介绍 20 > 渠道 10 > 公海兜底 999），
  即规则按优先级从大到小评估、公海永远是最后一条；公海记录 `candidate_snapshot` 为空列表。
- 失败长相：写死规则 ID 或漏写 `rule_id` 时，`assert record['rule_id']` 失败；规则配置里改名而代码不同步时，
  `assert record['rule_id'] in known` 失败，差异里同时出现两边的集合。

### AC4 方向无法识别时 owner 为空且主管恰好 1 条通知

- 判据命令：`python -m pytest tests/test_ac4_public_pool.py -v`
- 覆盖：方向填 `医疗健康`（不在映射表里）的线索 `owner_id` 为 `None`、`pool_status=public_pool`、
  `rule_id=RULE-PUBLIC-POOL-999`、公海列表能查到且带原因；主管 S-001 收到恰好 1 条 `public_pool_lead` 通知，
  按 `lead_id`、按 `recipient_id` 两个入口查都是 1 条（不会重复推送）。
- 边界值：没有转介绍人的推荐线索（`member_referral` 缺 `referral_member_id`）同样落公海，原因含「缺少转介绍人」；
  转介绍人不存在时线索照常入库、`referral_member_id` 不写脏值（外键不悬空），原因含「转介绍人不存在」。
- 失败长相：通知重复写入时 `len(notifications) == 1` 失败，差异显示 `2 != 1`；owner 未清空时
  `assert lead['owner_id'] is None` 失败并打印实际 UUID；公海未落库时公海列表断言得到 `[]`。

## 6. 规则配置怎么写

`config/assignment_rules.json` 是唯一的路由开关，改配置不需要改代码：

| 规则 ID | 优先级 | 触发条件 | 动作 |
| --- | --- | --- | --- |
| `RULE-CHANNEL-OWNER-010` | 10 | `source=channel` | 交给渠道负责人（`fixed_owner`） |
| `RULE-REFERRAL-TEAM-020` | 20 | `source=member_referral` | 交给转介绍人所在组的在跟最少者 |
| `RULE-DIRECTION-GROUP-030` | 30 | `source∈{official_site,event}` 且方向已映射 | 按方向归组，组内取在跟最少者 |
| `RULE-PUBLIC-POOL-999` | 999 | 兜底 | 落公海并通知主管 |

`direction_group_map` 决定方向到组的映射（样例：人工智能/企业服务 → A 组，智能制造/新消费 → B 组）。
`hit_reason_template` 只能用白名单字段（规则 ID、优先级、来源、方向、渠道名、转介绍人、组名、承接人、工号、在跟条数、原因、主管名），
渲染时自动加 `规则ID | ` 前缀，保证 AC3 的可回溯性。配置在启动时校验：规则 ID 唯一且符合命名、优先级唯一、
公海规则有且仅有一条且优先级最大、模板字段在名单内，任一条不满足直接拒绝启动（`tests/test_rule_config.py` 覆盖 7 种非法配置，逐条断言报错文案）。

## 7. 用例怎么组织

| 文件 | 条数 | 关注点 |
| --- | --- | --- |
| `tests/test_ac1_ownership.py` | 5 | 四类来源归属、渠道不挂组、同组内取在跟最少者 |
| `tests/test_ac2_least_load.py` | 3 | 在跟条数口径、逐条重算、并列与 B 组对称验证 |
| `tests/test_ac3_rule_trace.py` | 3 | 规则 ID 格式/来源/优先级序列、候选快照 |
| `tests/test_ac4_public_pool.py` | 4 | 公海落库、owner 清空、通知去重、公海列表 |
| `tests/test_negative_and_edges.py` | 17 | 非法来源 422、缺/错租户头 401/403、跨租户 404、跨站点 422、并列、closed 不计、软删顾问、无渠道负责人、无主管、幂等键、未知转介绍人 |
| `tests/test_rule_config.py` | 9 | 规则配置校验：2 条正向加载 + 7 种非法配置（重复规则 ID、不支持的动作、两条兜底、兜底非最大优先级、未知模板字段、空规则列表、缺方向映射） |

## 8. 与其它切片的关系

- 线索来源判定（S3-SALES 的招商工作台接口）在本用例集里用 `app/seed.py` 的固定前置数据代替：A/B 两组各 2 名顾问、
  1 名渠道负责人、1 名主管、1 名归属 B 组的会员。前置数据通过 HTTP 读接口断言，不依赖内部状态。
- 通知通道（短信/站内信/企微）不在本切片内：本切片只保证「恰好一条通知落库、接收人正确」，外发通道由后续工单接入。
- AI 初判（S4 的模型侧）不在本阶段：方向由请求显式传入，无法识别的方向走公海兜底，正好对应用例里的 `医疗健康`。

## 9. 证据文件

| 文件 | 内容 |
| --- | --- |
| `docs/checks/pytest-sqlite.log` | 默认 SQLite 全量用例 `-v` 输出（41 passed） |
| `docs/checks/pytest-pg16.log` | PostgreSQL 16 上同一套用例输出（41 passed） |
| `docs/checks/ac-states.log` | 20 项 AC 状态表，`failures=0` |
| `docs/checks/negative-control.log` | 反向对照：对调映射后 AC1 断言变红 |
| `docs/checks/clean-verify.log` | 仓库外干净副本 + 新建虚拟环境 + `pip install -r requirements.txt` 后复跑（41 passed，退出码 0） |

日志里 pytest 会打印解释器与 rootdir 的本机绝对路径；入库前统一用 `python scripts/sanitize_log.py docs/checks/*.log` 替换为 `<venv>` / `<abs-path>` 占位符，
该脚本只做路径脱敏（不改任何测试输出行），并会在日志里仍残留主机地址、账号口令等标记时返回非零。

## 10. 已知边界

- 只覆盖「线索进入 → 规则判定 → 落库/公海 → 通知落库」这一段；线索跟进、转化、再分配不在本单。
- 公海再分配、线索领取、超时回收没有实现，公海只是一个带原因的待分派列表。
- 规则配置是 JSON 文件，改动需要重启进程；多租户差异化规则（不同组织不同规则集）留待后续。
- 并发下的唯一性依赖数据库唯一索引（`leads(org_id, idempotency_key)`）与单事务写入，未做压测。

