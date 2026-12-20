# 实验三正式实验

基础题使用上海教师缓存做次日双向迁移（B_SH30）。进阶题使用同一教师 A0c 半小时缓存预测未来六窗出站。两题各用独立的时间切分、输入和训练产物。本文的复现入口与结果对应本轮单种子 42 的正式实验。

## 阅读与重放

- `Basic.ipynb` 按教师 Notebook 的数据、特征、训练和预测顺序重放 B_SH30。
- `Advanced.ipynb` 重放 A0c 比较、文本对照及真实学生 Agent 会话的已核验摘要。
- `results/` 含汇总和分析，`figures/` 含对应可编辑图和源，`audit/` 含输入边界和独立核验。
- 在仓库根目录打开两本 Notebook，选择含 NumPy、Matplotlib、nbclient 和 ipykernel 的私有 Python 内核后分别 Run All。默认路径只重算汇总和重放已存结果。命令行也可从 Notebook 所在目录干净执行。

```bash
cd task3/formal
jupyter-execute Basic.ipynb Advanced.ipynb --timeout=180
```

基础树和 Notebook 重放使用控制端私有 Python 3.11.14 和 xgboost-cpu 3.1.2。校机使用已验私有 Python 3.14.4、PyTorch 2.10.0+cu126，补齐 NumPy 2.3.5 与 Transformers 4.57.6。控制端离线问答使用 Python 3.12.3、同版本 PyTorch 的 CPU 构建与 llama-cpp-python 0.3.16。各环境的重点版本见 [环境摘要](audit/environment/core-lock.txt)。

## 受控重建入口

教师附件由课程发放，请把经过校验的 ZIP 放入可访问的私有目录。基础 ZIP 只有课件、`Metro.ipynb` 和版式样例。进阶 ZIP 含数值缓存、站表、POI、活动、天气和教师模型定义。研究运行使用下列附件：

| 文件 | SHA-256 |
|---|---|
| 实验3基础题.zip | `8c603cd375406a8248fb3f75cd35a349cdf632173b93b4bed52397a4c5f7d6d8` |
| 实验3-进阶题.zip | `549b238f6fdf60e1f80dcf70913a2ba9d2d6b24ea3e0c1c763ded21c9c75b0ba` |
| 进阶 ZIP 内 `data/metroflow_30min.npz` | `e1d9b42f5c3cb9560ccb9df5e909c719176e6725ff957c459964e8ca5046e7f0` |

设 `TEACHER` 为进阶 ZIP、`CACHE` 为从该 ZIP 解出的 NPZ，`PRIVATE` 为仓库外私有目录。深度配置须通过学校既有严格 SSH 校验，重核物理卡 1 完整 UUID 和分配，并串行启动。如下命令在经核环境中运行，进入 Python 之前从卡 1 UUID 建立 `LAB3_GPU1_UUID` 与 `CUDA_VISIBLE_DEVICES`，CPU 准备工作隐藏 CUDA。

```bash
CUDA_VISIBLE_DEVICES='' python -m task3.formal.a_data dev "$CACHE" "$PRIVATE/data"

CUDA_VISIBLE_DEVICES='' HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  python -m task3.formal.a_text dev --teacher "$TEACHER" --cache "$CACHE" \
  --output "$PRIVATE/text" --model "$BGE_LOCAL" --q "$PRESERVED_Q"

python -m task3.formal.a_train fit H --teacher "$TEACHER" \
  --data "$PRIVATE/data" --text "$PRIVATE/text" --runs "$PRIVATE/runs"
```

H 从学生 `train_if_needed` 进入，首次登记一次并复开检查热路径。其余 `T S E SE O C N Q I` 使用同一入口在物理卡 1 串行拟合，每配置一个目录。已完成的同版训练从回执恢复，确认环节独立执行。B 的 `basic.py --help` 和 `basic_deep.py --help` 提供各阶段入口，原题数据适配器随课件单元映射保留。

站点和活动向量使用本地 BAAI/bge-small-zh-v1.5 的 MIT 快照。冻结版本为 `7999e1d3359715c523056ef9478215996d62a620`。`PRESERVED_Q` 指向 R1.5.4-CPU 受控 `permute/out/q.csv`，文件哈希为 `1a35f3c6f26a34b856d36cd0d323a834ed458d216dc40d88a15326d5b73a3ab8`。岭预测复用一次已拟合的受控 `ridge/out/model.npz`，文件哈希为 `4d719423f246d53bd7a471681a96e93692a1bd6e342ff877eac41e67146a762c`。[BGE 固定快照](https://huggingface.co/BAAI/bge-small-zh-v1.5/tree/7999e1d3359715c523056ef9478215996d62a620)

得到开发预测后，使用 `python -m task3.formal.a_evaluate --help` 查看已存参照导入、开发复算、冻结、测试参照与确认步骤。确认前固定方法和文件摘要。随后在私有目录生成 `a_data test` 和 `a_text test`，调用 `a_confirm` 生成所冻结的预测，并由 `a_evaluate confirm` 从单独受控评分输入评分。正式学生题在这次确认之后通过 `python -m task3.formal.agent_run --help` 的入口运行。重放汇总时直接打开 Notebook。

## 数据字典与发布范围

- A 评分键为 `(day, origin, horizon, stationID)`。日期由 2017-05-01 的零基日期推导。起报槽 `12…28`、时距 `1…6`、本地运营窗 06:00 至 23:00。预测及原始真值单位为对应半小时的出站人次。
- B 评分键为 `(service_date, stationID, slot, direction)`。每天 34 槽、302 站，两方向分别评估。D1 为 2017-05-16，日号从 1 起。D29 为 2017-06-13，使用分区隔离的 D28 历史以及 D1–25。
- 日表 `n` 为键数，`sae`、`sse` 为未舍入绝对与平方误差和，`truth` 为同域总人次。A 合池，B 先按日取平均再等日聚合。WMAPE 在机器可读表中按比例存储。
- 仓库发布自有代码、参数规则、全文本重建方法、汇总和脱敏审查材料。教师原件、可逆逐键数组、权重、原始模型会话、主机身份与连接材料保管在私有工作区。测试按既定题给定的日期做冻结复核，先前教师成绩已有公开摘要。

### 基础题运行顺序

```bash
CUDA_VISIBLE_DEVICES='' python task3/formal/basic.py prepare "$PRIVATE/basic" --archive "$TEACHER"
CUDA_VISIBLE_DEVICES='' python task3/formal/basic.py fit "$PRIVATE/basic" --threads 2
python task3/formal/basic_deep.py fit "$PRIVATE/basic" --device cuda
CUDA_VISIBLE_DEVICES='' python task3/formal/basic_confirm.py freeze "$PRIVATE/basic"
CUDA_VISIBLE_DEVICES='' python task3/formal/basic_confirm.py confirm "$PRIVATE/basic" --archive "$TEACHER"
```

第二条命令拟合开发期树。第三条在经校验的卡 1 上单独运行。确认步只使用已冻结权重，逐日先存预测，再由受控步骤提供当天真值。D29 另存预测摘要并在读取同日真值前冻结。基础题审查页列出原题五项独立数据能力、上海迁移结果和课件三问。[数据缺项](audit/basic/B19.md)
