# verification

本目录保存**真实运行**五项命令得到的合并 stdout+stderr、退出码与测试数摘要。输出中的仓库绝对路径已替换为 `<repo>`，Python 解释器绝对路径已替换为 `<python>`；除此之外未改动输出内容。每个 `.txt` 顶部有实际命令，底部有实际退出码。

| 文件 | 命令（cwd = 仓库根目录） | 退出码 | 测试数 | 预期 |
| --- | --- | --- | --- | --- |
| `workspace_basic.txt` | `python -m unittest discover -s workspace/tests -t workspace -v` | 0 | 7 | 初始工程基础测试通过 |
| `workspace_verifier.txt` | `python verifier/run.py --target workspace` | 1 | 26 | 遗留实现按题目目标失败（22 failures + 6 errors，无 ImportError） |
| `solution_verifier.txt` | `python verifier/run.py --target solution` | 0 | 26 | 参考实现全部通过 |
| `alt_verifier.txt` | `python verifier/run.py --target verifier/alt_solution` | 0 | 26 | 单文件替代实现全部通过 |
| `verify_all.txt` | `python scripts/verify_all.py` | 0 | — | 四项 PASS |

`exit_codes.json` 以机器可读形式记录上述命令、实际退出码、期望退出码、测试数、结果与摘要。

## 运行环境

- Windows 11 x64
- Python 3.12.14（`C:\Users\legen\.clawhunt\venv\Scripts\python.exe`）
- 仅 Python 标准库，无第三方依赖，完全离线
- 随机测试固定种子 `random.Random(20855)`

## 复现

在仓库根目录执行（PowerShell 先 `$env:PYTHONUTF8='1'`）：

```powershell
python -m unittest discover -s workspace/tests -t workspace -v
python verifier/run.py --target workspace
python verifier/run.py --target solution
python verifier/run.py --target verifier/alt_solution
python scripts/verify_all.py
```

`workspace` 的 verifier 失败是设计预期：失败来自未验签、未去重、未做时间/状态规范化、错误分类缺失、坏记录中断整批、`reconcile` 只读第一页等目标缺口，不是导入错误。详细环境、覆盖范围与结果解读见仓库根目录 `VERIFICATION.md`。
