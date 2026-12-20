# 学生 Agent 的复现与复核

`react_agent_student.py` 保留教师的五个入口和六工具命名。`train_if_needed` 是 H.42 首次拟合入口，注册成功后再次打开时校验权重和验证预测的 SHA-256。冻结问答仅提供状态检查、缓存复用及推理。模型输出只能派发六个有固定参数的工具，所有请求均校验站号、日期、起报时刻和权重身份。

规划器采用 [Qwen2.5-1.5B-Instruct 官方 GGUF](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/tree/91cad51170dc346986eccefdc2dd33a9da36ead9)，Apache-2.0。Q4_K_M 权重 SHA-256 为 `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`。在本地 CPU 加载 `llama-cpp-python==0.3.16`，使用 ChatML、4096 token 上下文，固定贪心解码和 JSON 格式。语法约束工具名、参数结构及回答字段，动作选择、顺序和回答内容由本地模型生成。课程材料与问题仅进入本地进程。

从仓库根目录运行。重建 WSL 端复现环境时在 Python 3.12 私有虚拟环境安装 NumPy、CPU PyTorch 与 llama-cpp-python。以下命令使用 Ubuntu 的 C/C++ 构建工具，环境变量只在对应命令中生效。

```sh
python -m venv ./student-venv
./student-venv/bin/python -m pip install numpy==2.2.6
./student-venv/bin/python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.10.0+cpu
CMAKE_ARGS='-DGGML_CUDA=OFF -DGGML_NATIVE=OFF' CMAKE_BUILD_PARALLEL_LEVEL=3 \
  ./student-venv/bin/python -m pip install llama-cpp-python==0.3.16
```

开发段使用验证输入和对应训练产物。

```sh
CUDA_VISIBLE_DEVICES='' python -m task3.formal.agent_run dev \
  --data /protected/a/views --runs /protected/a/runs \
  --text /protected/a/text --teacher /protected/teacher/advanced \
  --gguf /protected/models/qwen2.5-1.5b-instruct-q4_k_m.gguf \
  --output /protected/student/dev
```

正式问答须等 A0c 的统一确认写出冻结、评分与预测回执。使用 `test` 入口及 `--freeze`、`--confirmed`、`--cases` 指定现有确认产物与批准的八题 CSV。每题分两次独立会话，每次最多 8 次生成。显式注入的天气超时只发生在规定题次，原始回执标明其测试身份。相同预测器、日期与起报的重复查询可以复用同一 CPU 计算结果。每次查询仍生成单独的绑定回执。

```sh
python -m task3.formal.agent_audit /protected/student/test ./agent-summary.json
```

审查脚本只读核对原始 JSON、各动作关联的回执及逐窗十进制结果。CPU 再推理和冻结全站预测在截负后比较，容差预定为 0.02 人次，模型答复逐窗须和工具显示的一位小数一致。公开汇总只含题次、状态、动作、精度、编码门状态和核对差异。受保护目录保存原答、完整回执、会话输入、权重、向量和逐键输出。教师材料与权重由授权持有人按原路径提供。

## 独立的开发核验

使用真实 H.42 检查点重新计算一个验证起报的 1812 个值，和同键 GPU 验证预测比对。最大绝对差为 0.0004027235 人次，0 个超出 0.02 人次。真实登记中的拟合次数为 1，重新打开登记返回 HOT。直接从教师材料重建 302 条站区记录和验证期 7 个列项日，分别与编码语料、门值阈值和事件输入 SHA-256 对账。

合成回归单独检查同站与相似站名拒绝串用、20:00 起第六窗在 23:00 结束、损坏权重拒绝、一次故障模拟和冷热路径。合成模型仅用于回归。

私有运行环境为 Python 3.12.3、NumPy 2.2.6、PyTorch 2.10.0+cpu 与 llama-cpp-python 0.3.16。llama-cpp-python 从发行源码构建时关闭 CUDA。权重首次 HTTP/2 传输中断，以 HTTP/1.1 续传并核对发布者的完整文件摘要。模型文件为 1,117,320,736 字节，许可证文本与权重保存在私有模型目录。

H 开发问答在 18.983 秒内实际选择两步，先预测再答复，六窗数值全对。原答省略了历史、日历和 HA 的具体说明。正式前补充了通用提示里的依据与资料范围说明，保持模型、语法和解码不变。H 开发记录见 `development_H.json`。

SE 的独立权重复验在一个验证期多会场起报中替换了活动向量。零门的 1698 个值完全不变，正门的 114 个值发生变化。恢复原向量后预测完全恢复。该检查使用既有检查点，验证门控实现。

SE 首次开发问答检查了模型登记后直接生成了没有预测回执的数字。保留了该失败轨迹。修复后校验终答与本次预测回执相符，遇到格式或证据问题允许一次公开修复，原输出继续保留。合成反例验证了缺回执时拒绝终答和一次修复。真实开发复验产生了六个正确数字，仍遗漏部分请求的工具，且原答说明误称核心输入和站点信息未使用。数值准确与说明忠实分别验收。

`planner-freeze.json` 锁定了本地模型、解码、输入精度、代码和步数。冻结发生在访问正式确认和启动正式问答前。
