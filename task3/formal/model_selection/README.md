# 实验三开发期对话规划器选型

本目录复用学生 `StudentReActAgent` 的行动派发、会话循环和终答校验。教师参考顺序为 POI → 活动 → 编码 → 预测。两个固定题源自上轮补充的 `case_selection`。全部工具继续可选，预测由冻结 SE.42 CPU 前向提供，`train_model` 查询冻结状态。

## 最短复现

在仓库根目录使用带 CPU PyTorch、NumPy 的 Python。Qwen 另需 `llama-cpp-python` 和已校验的 GGUF。实际环境为 Python 3.12.3、PyTorch 2.10.0+cpu、NumPy 2.2.6、llama-cpp-python 0.3.16。

先准备原项目受控验证输入。教师目录需有 `models.py` 及站点、活动、POI 和站点描述文件。其余目录沿用 `supplement/demo.py` 的开发期布局，含上轮验证清单。各文件先通过冻结清单和上轮归档哈希校验。验证输入的 `data/val.npz` 与验证预测的 `runs/SE/val.npz` 分属不同目录。

离线直调核验六个工具及验证期预测。此命令会执行那一个 CPU 起报，无对话请求。

```bash
python -m task3.formal.model_selection.run \
  --teacher "$DEV/teacher" --reference "$DEV/reference.json" \
  --data "$DEV/data" --text "$DEV/text" --runs "$DEV/runs" \
  --output "$PRIVATE_REVIEW/preflight" --direct
```

合成题验证学校工具接口。显式使用 `--online`，连学校固定 HTTPS 对话端点。凭据只由独立客户端进程从 `~/.config/ecnu-llm/api_key` 读取。

```bash
python -m task3.formal.model_selection.probe ecnu-plus \
  --online --output "$PRIVATE_REVIEW/traces"
```

课堂题可把第一条命令末尾改为 `--output "$PRIVATE_REVIEW/traces" --models ecnu-max --cases P --online`。同批比较可用 `--models ecnu-plus ecnu-max qwen --gguf "$DEV/qwen.gguf" --online --direct`，保留相同输出父目录下的调用账本。默认跑 P、Z，每题上限 8 次生成。与教师参考相同的 temperature 0 和 max_tokens 700，非流式，学校显式关闭思考。两端使用同语义的 JSON 对象约束，各自提供解码后端。所有对话工具定义见 [prompt.txt](prompt.txt)。仅当需要复现已记录单项补试时，使用 `python -m task3.formal.model_selection.followup --assets "$DEV" --output "$PRIVATE_REVIEW/traces" --online`。

`verify.py` 在审核包根目录运行，独立读取脱敏轨迹和账本。不依赖本地模型或平台连接。仅在主动运行带 `--online` 的命令时发送学校请求。模型返回的部署别名可随平台变化。 [ECNU 模型说明](https://developer.ecnu.edu.cn/vitepress/llm/model.html)

## 本轮公开摘要

两个开发题的共同配置下，`ecnu-max` 两例均完成教师参考顺序、六窗转录和中文解释。`ecnu-plus` 两例均完成工具链与六窗转录，首轮中文均有缺项，单次正门补试可作条件备选。现存本地 Qwen 在两例均只完成 POI 检索。学校两款均通过合成原生 Tool Calls 及续答测试。

推荐 `ecnu-max` 进入下一轮的审核决策，使用本目录首次试验配置。比较覆盖两个验证期开发题。学校累计 39 次调用，按峰价无缓存估算 10.02556 credits。私有审核包收录问句、回执与独立核对，正式实验仍待审核。
