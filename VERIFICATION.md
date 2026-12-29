# 验证记录（VERIFICATION）

本文件记录基准题 20855「shipment_sync」在制作环境中的真实运行结果。五项命令的完整合并 stdout+stderr 保存在 [`verification/`](verification/) 中，机器可读摘要见 [`verification/exit_codes.json`](verification/exit_codes.json)。输出中的仓库根路径替换为 `<repo>`，Python 解释器/安装路径替换为 `<python>`，其余内容未改动。

## 环境

| 项目 | 值 |
| --- | --- |
| 操作系统 | Windows 11 x64 |
| Python | 3.12.14 |
| 使用的解释器 | `C:\Users\legen\.clawhunt\venv\Scripts\python.exe` |
| 依赖 | 无第三方依赖，仅 Python 3.12 标准库 |
| 网络 | 完全离线；未访问网络、未调用 ClawHunt API、未发布 GitHub |
| 工作目录 | 仓库根目录 `<repo>` |
| 编码 | UTF-8；运行前设置 `$env:PYTHONUTF8='1'` |
| 随机性 | 随机测试固定 `random.Random(20855)`；实现不依赖当前时间或本地时区 |
| 验证日期 | 2026-12-29 |

## 结果总表

| # | 命令（cwd = `<repo>`） | 实际退出码 | 期望 | 测试数 | 结果 | 原始输出 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `<python> -m unittest discover -s workspace/tests -t workspace -v` | 0 | 0 | 7 | `OK` | [`verification/workspace_basic.txt`](verification/workspace_basic.txt) |
| 2 | `<python> verifier/run.py --target workspace` | 1 | 1 | 26 | `FAILED (failures=22, errors=6)`，仅 `test_empty_batch` 通过；均为目标缺口，无导入错误 | [`verification/workspace_verifier.txt`](verification/workspace_verifier.txt) |
| 3 | `<python> verifier/run.py --target solution` | 0 | 0 | 26 | `OK` | [`verification/solution_verifier.txt`](verification/solution_verifier.txt) |
| 4 | `<python> verifier/run.py --target verifier/alt_solution` | 0 | 0 | 26 | `OK` | [`verification/alt_verifier.txt`](verification/alt_verifier.txt) |
| 5 | `<python> scripts/verify_all.py` | 0 | 0 | —（内嵌 7/26/26/26） | `overall: PASS (4/4)` | [`verification/verify_all.txt`](verification/verify_all.txt) |

汇总：`exit_codes.json` 的 `overall.all_expectations_met = true`（5/5 项检查符合预期，其中第 2 项是“预期失败”）。

## 逐项说明

### 1. 初始工程基础测试（退出码 0）

```powershell
python -m unittest discover -s workspace/tests -t workspace -v
```

实际输出：`Ran 7 tests in 0.000s`、`OK`、退出码 0。7 项测试为：

- `test_empty_batch_returns_zero_counters`
- `test_delivered_callback_updates_orders`
- `test_callback_response_structure`
- `test_multiple_callbacks_preserve_order`
- `test_default_signing_secret_when_context_omits_it`
- `test_reconcile_single_page_summary`
- `test_empty_batch_without_context`

这些测试只覆盖遗留实现已经具备、完成联调后仍须保留的行为（使用已规范化的 UTC 时间与遗留已支持的状态），因此不验签、不去重的遗留实现也能通过；它们不是完整验收。

### 2. 初始工程跑 verifier（退出码 1，预期失败）

```powershell
python verifier/run.py --target workspace
```

实际输出：`Ran 26 tests in 0.017s`、`FAILED (failures=22, errors=6)`、退出码 1。26 项测试中仅 `test_empty_batch` 通过；`failures + errors = 28` 大于 26 是因为部分测试使用 `subTest`，每个失败的子测试单独计数。输出中**没有** `ImportError` 或 `ModuleNotFoundError`；`scripts/verify_all.py` 对初始工程的失败输出额外做了这一检查。

6 个 error（均为遗留实现按目标预期抛出的异常，不是测试或导入问题）：

| 测试 | 异常 | 对应遗留缺口 |
| --- | --- | --- |
| `test_malformed_json_and_invalid_fields_partial_failure` | `json.decoder.JSONDecodeError` | 坏 JSON 直接中断整批 |
| `test_missing_orders_configuration_and_none_context` | `AttributeError: 'NoneType' object has no attribute 'update_shipping'` | 未校验 orders 缺失/`None` |
| `test_mixed_batch_counters_and_failure_lists` | `json.decoder.JSONDecodeError` | 坏 body 中断整批 |
| `test_orders_transport_and_malformed_are_retryable` | `TimeoutError: orders timed out` | orders 异常未按记录隔离与分类 |
| `test_random_mixed_batches_match_oracle` | `AttributeError: 'list' object has no attribute 'get'` | 未校验 body 解析结果必须为 object |
| `test_retryable_failure_releases_claim_for_retry` | `RuntimeError: orders down` | orders 异常未转为可重试失败 |

22 个 failure 覆盖的目标缺口：

- **不验签**：缺失/错误/非字符串/篡改签名被放行；非法签名配置未拒绝。
- **状态映射缺失**：`out_for_delivery`、`exception` 被当作未知状态；未知状态被放入 `batchItemFailures` 而不是 `permanentItemFailures`。
- **时间未规范化**：原始带偏移时间直接传给 orders；naive、垃圾、仅日期时间未被拒绝。
- **不去重**：同批次与跨调用重复都被再次写入；默认 store 未生效。
- **orders 分类缺失**：409 未视为 `already_exists`；429/5xx/其他 4xx/畸形响应/缺 `entry_id` 未分类；未释放占用。
- **reconcile 只读第一页**：多页汇总、随机分页对照失败；token 循环未检测；畸形页未按 `ValueError` 校验；单页状态未规范化；默认 `page_size` 与非法输入/上下文未校验；第二页 carrier 异常因未翻页而未触发。
- **混合批次**：计数、失败列表顺序与占用/释放调用与契约不符。

完整失败列表、断言差异与 traceback 见 [`verification/workspace_verifier.txt`](verification/workspace_verifier.txt)。初始工程失败是本题的设计目标；`scripts/verify_all.py` 明确期望该命令退出码为 1。

### 3. 参考实现跑 verifier（退出码 0）

```powershell
python verifier/run.py --target solution
```

实际输出：`Ran 26 tests in 0.005s`、`OK`、退出码 0。参考实现位于 [`solution/shipment_sync/`](solution/shipment_sync/)，按 `handler.py`、`service.py`、`signing.py`、`timeutil.py`、`config.py` 拆分，覆盖完整契约。

### 4. 单文件替代实现跑 verifier（退出码 0）

```powershell
python verifier/run.py --target verifier/alt_solution
```

实际输出：`Ran 26 tests in 0.006s`、`OK`、退出码 0。替代实现位于 [`verifier/alt_solution/shipment_sync/handler.py`](verifier/alt_solution/shipment_sync/handler.py)，是单文件、以 `ShipmentSyncApp` 服务类组织的不同结构，与 `solution/` 不共享代码。两者都通过，说明 verifier 检查的是公开契约而非参考实现的内部结构。

### 5. 一键复核（退出码 0）

```powershell
python scripts/verify_all.py
```

实际输出末尾：`overall: PASS (4/4)`、退出码 0。脚本逐项重跑上述四条命令并核对退出码：

- `PASS | tests=7 | exit=0 (expected 0) | workspace basic tests`
- `PASS | tests=26 | exit=1 (expected 1) | workspace verifier (legacy expected to fail)`
- `PASS | tests=26 | exit=0 (expected 0) | solution verifier`
- `PASS | tests=26 | exit=0 (expected 0) | alt_solution verifier`

脚本同时检查初始工程 verifier 的失败输出不含 `ImportError`/`ModuleNotFoundError`。`verify_all.txt` 内嵌了四条命令的完整输出（因此包含多段 `Ran N tests` 与两段失败/通过输出，这是脚本的真实输出内容）。

## 覆盖范围（verifier 26 项）

| 分组 | 测试 | 覆盖点 |
| --- | --- | --- |
| 批次基础 | `test_empty_batch`、`test_valid_callbacks_all_statuses_and_field_mapping`、`test_already_exists_409_counts_success` | 空批次；四状态合法回调；状态大小写/首尾空白；时区偏移与小数秒截断；大写十六进制签名；显式自定义密钥；409 计入 `already_exists`/`processed`/`delivered` 并保留占用 |
| 签名 | `test_signature_rejections`、`test_signature_precedence_over_status_and_time` | 缺失、错误、非字符串、篡改、过短、非十六进制；字段结构 > 签名 > 状态 > 时间的优先级 |
| 坏数据隔离 | `test_malformed_json_and_invalid_fields_partial_failure`、`test_unknown_status_and_invalid_time_partial_failure` | 坏 JSON、非 object、缺字段、空白字段、非字符串字段、未知状态、naive/垃圾/仅日期时间；部分失败与失败列表顺序；整批不中断 |
| 幂等 | `test_duplicate_within_same_batch`、`test_duplicate_across_calls`、`test_retryable_failure_releases_claim_for_retry`、`test_permanent_failure_releases_claim_for_retry` | 同批次/跨调用重复；可重试与永久失败释放占用；第二次调用可重试成功；`claim_calls`/`release_calls` 记录 |
| orders 分类 | `test_orders_429_and_5xx_are_retryable`、`test_orders_transport_and_malformed_are_retryable`、`test_orders_other_4xx_are_permanent`、`test_mixed_batch_counters_and_failure_lists` | 429、500/503、传输异常、`None`、2xx `ok=False`、2xx 缺/空白 `entry_id`、非整数 `status`、302、400/404/422；混合批次计数、顺序、失败列表与占用/释放 |
| 默认值与上下文 | `test_default_signing_secret_missing_or_none`、`test_invalid_signing_secret_configuration`、`test_missing_orders_configuration_and_none_context`、`test_default_store_when_missing_or_none` | 缺失/`None` 密钥；空串/整数/bytes/对象密钥；缺失/`None` orders；`context=None`；缺失/`None` store 的进程内默认占用表跨调用生效 |
| reconcile | `test_reconcile_single_page_and_normalization`、`test_reconcile_default_page_size_and_context_validation`、`test_reconcile_multi_page_follows_tokens`、`test_reconcile_token_cycle_and_malformed_pages`、`test_reconcile_carrier_exception_propagates` | 单页与状态规范化（含 `pending`）；默认 `page_size=50` 与边界 1/100；非法 event/tracking_no/page_size/上下文；多页 token 跟随；3 页循环与自循环；14 种畸形页/条目；carrier 首/次页异常原样传播 |
| 随机对照 | `test_random_mixed_batches_match_oracle`、`test_random_reconcile_pagination_matches_oracle` | 固定种子 `20855`；两轮混合批次（8 种 orders 计划、同批/跨调用重复、重试、6 类坏记录）逐项对照 `HandlerOracle`；随机 2–6 页分页数据对照独立汇总与 carrier 调用序列 |

verifier 的独立 oracle（`verifier/support.py::HandlerOracle`）与测试替身（`VerifierStore`、`FakeOrders`、`FakeCarrier`）不导入 `solution/` 或 `workspace/` 的内部模块；`verifier/run.py` 仅通过 `SHIPMENT_SYNC_TARGET_ROOT` 选择目标并在独立子进程运行 `unittest`。

## 附加检查

- `python -m compileall -q workspace solution verifier scripts`：退出码 0，全部 Python 源文件可编译。
- `python workspace/run_demo.py`：退出码 0，可离线运行（使用公开演示密钥与内存替身）。
- 初始工程与参考实现/替代实现的代码均未使用第三方包；verifier 未导入目标内部模块。
- 输出文件头部的命令、`[cwd: <repo>]` 与尾部的 `[exit code: N]` 为记录格式；中间是命令的真实合并 stdout+stderr。

## 复现方式

在仓库根目录（PowerShell）：

```powershell
$env:PYTHONUTF8='1'
$py = 'C:\Users\legen\.clawhunt\venv\Scripts\python.exe'

& $py -m unittest discover -s workspace/tests -t workspace -v
& $py verifier/run.py --target workspace
& $py verifier/run.py --target solution
& $py verifier/run.py --target verifier/alt_solution
& $py scripts/verify_all.py
```

预期退出码依次为 `0、1、0、0、0`。实际运行时间可能略有差异，但测试数（7/26/26/26）与结果应一致；随机测试使用固定种子。

## 已知边界与说明

- `workspace` 的失败是预期行为，不应“修复” verifier 来让它通过；候选人的目标目录是 `workspace/`。
- 本仓库未执行 `git commit`/`git push`，未发布 GitHub，未调用 ClawHunt API，未修改 `C:\Users\legen\.clawhunt\` 或其他任务目录；所有写入均在本题 `repo/` 内（模板仅作结构参考，未复制其内容）。
- 题目中没有“金额”字段；坏数据覆盖的是本领域实际存在的 body/字段/状态/时间/签名问题。原任务要求中的“非法金额”不适用于 `shipment_sync` 的字段集合。
- 演示密钥是公开的测试值，不是真实凭据；仓库不含个人信息或真实物流数据。
