# examples

- `callback_batch.json`：SQS 风格的示例回调批次（2 条记录），签名使用公开的演示密钥 `shipment-sync-demo-signing-secret` 计算，仅用于本地演示。
- `reconcile_event.json`：`reconcile` 的示例入参。

`workspace/run_demo.py` 会加载这两个文件并用内存替身服务运行。示例签名只对当前字段值有效；修改任何字段后需要重新签名。
