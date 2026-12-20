# 实验三 · 冻结预测 Agent

用学校对话模型选择工具，用冻结的 H.42 或 SE.42 预测档案提供六个半小时的出站数值。地点、日期及起报键在本地核定。起报时间和区间均为上海时间。

## 直接查看课堂演示

从仓库根目录执行以下命令。Python 3.11 或以上即可运行，标准库读取随附 JSON。也可打开同目录的 `Demo.ipynb` 执行 Run All。两者默认显示一条真实学校会话的离线回放。公开版展示中文原答节选，教师 POI 归档原计数保留于私有审核材料。

```bash
python task3/formal/agent_final/demo.py
```

## 显式在线复现

使用 Python 3.12 + NumPy 2.2.6。另备本人学校令牌文件、原课程工具资料目录、实验三正式运行的模型目录、冻结数据及缓存、确认回执目录。参数下方的环境变量应指向对应本地目录。

```bash
python -m task3.formal.agent_final.run \
  --teacher "$TEACHER" --data "$DATA" --text "$TEXT_CACHE" --runs "$RUNS" \
  --confirmed "$CONFIRMATION" --output "$PRIVATE_OUTPUT" \
  --batch classroom --cases Q5 --online
```

- `TEACHER` 下需要 `data/poi_features.csv`、`event_list.json`、`stationInfo.csv`、`station_texts.json`。独立前向另外使用同版 `models.py`。
- `DATA` 使用已有输入视图及天气归档。正式题需要 `a-test-data.json`、`test.npz` 与 `test-oracle.npz`。验证题 V1–V3 使用对应的验证视图。前向另外用历史训练期输入文件核对已冻结的标准化身份。
- `TEXT_CACHE` 需要站点缓存、站点工具映射及所选分区的活动缓存与回执。权重和数据沿用冻结资产，在线入口只做查询。
- `RUNS` 提供 H、SE 两个原冻结目录。已确认预测位于模型目录的 `test.npz`，独立前向使用同目录的可信 checkpoint。
- `CONFIRMATION` 需要原 `start.json`、`independent.json`、`decision.json`。在线入口检查其字节与仓库中的公开回执相符。
- 令牌只由单独客户端读取本人私有文件（权限 0600）。同一父任务在用户状态目录共享一个可恢复账本，切换批次、工作树或输出目录仍使用同一账本。只有带 `--online` 的运行会请求学校服务。
- 主模型为 `ecnu-max`，备用可显式选 `--model ecnu-plus`。用不同 `--batch` 保存新尝试。原题 Q5、Q8 可加 `--inject-weather`，模型首次主动查询天气时会收到一次本地模拟超时。

去掉 `--online` 可核验全部资产及主键。用同样五个资产目录参数运行 `python -m task3.formal.agent_final.regression` 检查四种活动状态及工程故障。运行 `python -m task3.formal.agent_final.forward_check` 可在 CPU 上分别进行一次独立前向和一次热命中检查，依赖 CPU PyTorch 2.10.0。真实在线问答、归档读取、独立前向及离线回放的证据分别记录。

实现沿用学生的 `run`、`act`、`train_if_needed`。本轮提示与观察投影在 `run.py`，学校传输与预算在 `ecnu.py`。每道题的下一动作和实参由模型生成。天气和活动为回顾性资料，站点 POI 的 2017 历史同版尚未证实。门值检验文本输入是否启用，模型未识别单一活动的因果效应。

[本轮验收结果](RESULTS.md)记录逐题结论、故障恢复、数值冻结与成本。
