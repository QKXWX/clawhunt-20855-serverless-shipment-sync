# workspace

这是待完成的遗留工程，入口为 `shipment_sync.handler.handler(event, context=None)` 与 `shipment_sync.handler.reconcile(event, context=None)`。

## 当前状态

`shipment_sync/handler.py` 是联调未完成的遗留实现：不验签、不去重、状态映射不完整、时间未规范化、orders 错误未分类、单条坏记录会中断整批、reconcile 只读第一页。**目标契约以仓库根目录的 `task.md` 为准**，不要把当前行为当成规格。

`shipment_sync/store.py`、`orders.py`、`carrier.py` 是仅用于离线演示与本地测试的内存替身，不属于生产协议；`config.py` 中的密钥是公开的演示值，仅限 demo/test。

## 运行

在仓库根目录执行：

```powershell
python -m unittest discover -s workspace/tests -t workspace -v
python workspace/run_demo.py
```

基础测试只覆盖遗留实现已经具备、且完成联调后仍须保留的行为；完整验收在 `verifier/`。
