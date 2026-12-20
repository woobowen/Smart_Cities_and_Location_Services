# 实验三 CPU 补充

本轮只使用冻结的 SE.42 和 A0c 验证期 2017-07-28 16:00 单一起报。工休分析来自公开 B_SH30 汇总。主体成绩、模型选择与原 16 次正式 Agent 会话沿用已经验收的版本，正式事实与解释通过数仍为 4/16。

## 真实开发 Agent 的证据

主例 P 为花木路 753，按活动缓存选 302 站中唯一最大门值站，门值 0.52385819。对照 Z 为南京西路 2041，门值 0。当天列项是上海新国际博览中心的 ChinaJoy 2017。站点向量及当日活动向量均为既有 BGE 512 维缓存。主例的编码回执与实际前向读取的站点及活动向量摘要相同。对照未调用编码工具，由独立核验确认实际前向的输入切片。

| 会话 | 实际模型顺序 | 核验 |
| --- | --- | --- |
| P | 过早终答 → JSON 截断 | 终答数字无回执而被拒绝。没有派发工具 |
| P2 | POI → 预测 → 活动 → 编码 → JSON 截断 → 终答被拒 | 四工具均由模型给出。预测早于活动检索和编码，规定的证据链未完成。原答把六窗预测写成“双向历史”，又把其中一窗数值写成三小时客流，并缺少结构化行 |
| Z | POI → 预测 → 活动 → 预测 → 预测 → 模型状态 → 预测 → 终答 | 六个半小时区间、南京西路站号、出站、人次和工具值 6/6 一致。未自主调用编码。原答说明了一般门控规则，未落实本站门值为零、活动分支关闭，也未引用已查周边或场馆 |

P 失败后只改一次通用提示和缺项显示，P2 和 Z 使用同一版本。模型每轮保持六工具可选。所有成功工具回执都出现在其后实际发送给模型的消息中。三会话累计 16 次生成、14 次合法 JSON、11 次工具派发、2 次 CPU 前向、3 次预测缓存命中，问答未补训。两次前向各与归档 1,812 个验证预测核对，最大绝对差 0.000403 人次，低于 0.02 人次容差。Z 的结构化数值通过工具忠实性检查。主例完整链和对照原答的中文说明仍有缺项，主演示验收为 PARTIAL。

[脱敏会话总表](agent-summary.json)含时间、动作、资源、门值、尝试次数和完整私有记录摘要。审核包保留实际调用证据链及一个结构化六窗对照，受控目录保留原答、原工具回执、实际模型消息和失败原件。

## 工休错位与交付边界

- [工休错位图、逐日表、分组及解释](calendar/README.md)
- [两本 Notebook 实际依赖、B_SH30 与 2019 原题、后续交件清单](SCOPE.md)

原图可用已发布的基础日表和小型批准日历重画。审核包另供 56 键的原值摘录，可用相同程序复算。

```bash
python -B task3/formal/supplement/weekday_gap.py --calendar /approved/b_calendar.csv --out /private/calendar-replay
```

开发入口在 CPU 构建的 PyTorch 和 llama-cpp-python 中复用本地原权重。下列命令只核资产和固定选题。正式二审应用已有记录。

```bash
CUDA_VISIBLE_DEVICES='' HIP_VISIBLE_DEVICES='' NVIDIA_VISIBLE_DEVICES=void python -B \
  -m task3.formal.supplement.demo --reference /approved/reference.json \
  --teacher /controlled/teacher-advanced --data /controlled/development-data \
  --text /controlled/text-cache --runs /controlled/frozen-runs --gguf /controlled/qwen2.5-1.5b-instruct-q4_k_m.gguf \
  --output /private/new-development-evidence
```

实际生成顺序为 P、一次有记录的 P2 和 Z。复现命令的 `--case P` 执行初次会话。仅在当前获准范围内，`--case P --strategy task3/formal/supplement/revised-prompt.txt --retry-reason "初次未调用工具"` 可调用一次修订策略，`--case Z --strategy task3/formal/supplement/revised-prompt.txt` 使用同策略的零门值对照。结果仍须按实际工具顺序和原答审核。

B 日期分析是已公开误差的事后描述，未重开封存分区。本轮无 GPU 调用、重拟合、重编码、调参、重选模型、联网模型推理、资产重下载、双报告、课程提交或环境清理。
