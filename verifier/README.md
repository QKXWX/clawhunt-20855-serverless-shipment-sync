# verifier

独立的验收测试套件。它只通过 `SHIPMENT_SYNC_TARGET_ROOT` 选择被测目标，并在子进程中导入目标的公开入口 `shipment_sync.handler.handler` / `reconcile`；**不导入任何目标内部模块**，也不依赖 `solution/` 的实现细节。

## 运行

在仓库根目录：

```powershell
$env:PYTHONUTF8='1'
python verifier/run.py --target workspace              # 初始工程：退出码 1
python verifier/run.py --target solution               # 参考实现：退出码 0
python verifier/run.py --target verifier/alt_solution  # 替代实现：退出码 0
```

`run.py` 的退出码：

- `0`：verifier 全部通过；
- `1`：至少一项 verifier 测试失败（或目标实现抛异常）；
- `2`：`--target` 目录下不存在 `shipment_sync/handler.py`。

`run.py` 会把目标的绝对路径写入环境变量 `SHIPMENT_SYNC_TARGET_ROOT`，设置 `PYTHONUTF8=1`，然后以当前 Python 解释器运行：

```text
python -m unittest discover -s <verifier> -t <verifier> -p test_verifier.py -v
```

子进程的 `cwd` 是 `verifier/`，因此 `test_verifier.py` 可以导入同目录的 `support.py`；`support.py` 在导入时把目标根目录放到 `sys.path[0]`，再导入 `shipment_sync.handler`。

## 文件

| 文件 | 作用 |
| --- | --- |
| `run.py` | 参数解析、目标校验、子进程运行与退出码映射 |
| `support.py` | 测试辅助：签名/记录构造器、`VerifierStore`、`FakeOrders`、`FakeCarrier`、响应常量、`HandlerOracle`（独立契约模型）、随机数据辅助 |
| `test_verifier.py` | 26 项验收测试 |
| `alt_solution/shipment_sync/` | 结构不同的单文件服务类替代实现（`ShipmentSyncApp`），用于证明验收不依赖参考实现的内部结构 |

## 测试替身与 oracle

- `VerifierStore`：用 set 实现占用，记录 `claim_calls` 与 `release_calls`，可断言“失败后释放、重复时保留、校验失败不占用”。
- `FakeOrders`：记录每次 `update_shipping` 的四个参数；支持 `scripted_orders([...])` 按调用顺序返回响应/抛异常，或 `plan_orders(plans)` 按 `provider_event_id` 返回固定计划（用于随机测试）。
- `FakeCarrier`：按 `page_token` 返回深拷贝的页；记录每次调用的 `(tracking_no, page_size, page_token)`；可在首次调用或指定页抛异常。
- `HandlerOracle`：独立重写回调契约（校验顺序、签名、状态、时间、占用、响应分类、失败列表），与 `plan_orders` 使用同一份随机计划，对两轮随机批次逐项比对输出、orders 调用序列与最终占用集合。
- 随机测试固定种子 `random.Random(20855)`，不依赖当前时间、网络或系统时区（随机时间均为显式带偏移的 ISO-8601）。

## 覆盖范围（26 项）

- **批次基础**：空批次；四种状态的合法回调、字段映射、状态大小写/空白、时区偏移、小数秒截断、大写十六进制签名、显式自定义密钥；409 视为成功。
- **签名**：缺失、错误、非字符串、被篡改、过短、非十六进制；签名优先于状态/时间错误；字段结构优先于签名。
- **坏数据隔离**：坏 JSON、非 object、缺字段、空白字段、非字符串字段、未知状态、naive/垃圾/仅日期时间；部分失败与失败列表顺序；整批不中断。
- **幂等**：同批次重复；跨调用重复；可重试失败释放后可重试；永久失败释放后可重试；失败与重复的占用调用记录。
- **orders 分类**：429、500、503；传输异常、`None`、2xx `ok=False`、2xx 缺 `entry_id`、空白 `entry_id`、非整数 `status`、302；400/404/422 永久失败；混合批次计数、失败列表、调用顺序与占用/释放。
- **默认值与上下文**：缺失/`None` 签名密钥；显式空串/整数/bytes/对象密钥；缺失/`None` orders 与 `context=None`；缺失/`None` store 的进程内默认占用表跨调用生效。
- **reconcile**：单页与状态规范化（含回调外的 `pending`）；默认 `page_size=50` 与边界 1/100；非法 event、tracking_no、page_size 与上下文；多页 token 跟随；token 循环（3 页循环与自循环）；14 种畸形页/条目；carrier 首/次页异常原样传播。
- **随机对照**：两轮随机混合批次（8 种 orders 计划、同批/跨调用重复、重试、6 类坏记录）对照 `HandlerOracle`；随机 2–6 页分页数据对照独立计算的汇总与 carrier 调用序列。

## 对初始工程的预期

`workspace/` 是联调未完成的遗留实现，verifier 预期以退出码 `1` 失败（22 failures + 6 errors），失败均来自题目目标缺口（未验签、未去重、未规范化、错误分类缺失、坏记录中断整批、只读第一页等），不存在 `ImportError` / `ModuleNotFoundError`。详见仓库根目录 `verification/workspace_verifier.txt` 与 `VERIFICATION.md`。

## 添加或修改测试

- 只通过 `shipment_sync.handler` 的公开入口测试目标；不要在 `support.py` 或 `test_verifier.py` 中导入 `shipment_sync.service`、`shipment_sync.signing` 等内部模块。
- 所有新测试必须同时通过 `solution/` 与 `verifier/alt_solution/`；若只通过其中一个，说明测试绑定了实现细节。
- 不要修改 `run.py` 的退出码语义；`scripts/verify_all.py` 依赖 `workspace → 1`、`solution → 0`、`alt_solution → 0`。
