# 顶刊句子检索库

把这个文件夹里的论文切成句子、公式和图表标题，每个单元打上修辞功能标签并算好向量。写作时按"功能 + 语义"查原句，不用整篇读论文。

## 安装

新电脑上 clone 后运行 `./setup.sh`（拉取 LFS 索引、建 venv、下载向量模型）。

## 日常使用

```bash
R=~/Documents/reference-paper-collection/_tools/refsearch
$R query "We compare the proposed method with five baselines in Table III." -f FIGURE_TABLE_POINTER,RESULT_COMPARISON -s experiment
$R query "the shaped reward adds a potential difference to the environment reward" --kind equation -f EQ_REWARD
$R query --kw '"reward shaping"' -f PRIOR_WORK_LIMITATION --venue ieee
$R ctx 123456          # 看某句前后文
$R labels              # 各标签的数量

# 一次查多句：每句各出一份 top-k，过滤条件共用
$R query "草稿句一" "草稿句二" "草稿句三" -f RESULT_COMPARISON -k 5
printf '%s\n' "草稿句一" "草稿句二" | $R query - -k 5     # 从标准输入读，一行一句
```

### 后台服务

`query`、`ctx`、`labels` 都经过一个后台服务。它把向量模型和向量常驻内存，只用 CPU。第一次调用时自动启动，约 4–10 秒；之后每次约 0.1 秒（原来每次 6–7 秒）。

- 内存：活动监视器里约 350–450 MB，一次最多查 200 句。`ps` 显示的 RSS 约 1.2 GB，多出来的是映射进内存的模型权重和向量文件，内存紧张时系统可以直接丢掉。
- 改了 `refsearch.py` 之后，旧服务会在下一次查询时自动换成新代码。
- 空闲 30 分钟自动退出，改用 `REFSEARCH_IDLE=<秒>` 调整。
- `update.sh` 重建向量后，服务在下一次查询时自动重新读取，不用重启。
- `$R status` 查看服务状态，`$R stop` 停掉它。日志在 `~/.cache/refsearch/`。
- 连不上服务时（比如在沙箱里），命令直接在当前进程里运行，结果相同，只是慢。设 `REFSEARCH_DIRECT=1` 可强制这样运行。

功能标签见 `functions.md`。`-s` 可选 abstract / intro / related / method / experiment / discussion / appendix；`--venue` 可选 ieee / nature，或文件名里的期刊标签（如 TNNLS）。

## 加新论文

- arXiv 论文：把 arXiv 号加进 `all_ids.txt`，在上一级目录新建 `<arXiv号>_<期刊><年份>_<短标题>.txt`，内容写一行 `STUB:`（构建时会换成正文）。
- Nature 系列开放获取论文：把 DOI 里 `10.1038/` 后面的部分加进 `nature_dois.txt`。
- 然后运行 `./update.sh`：下载源码、重建索引（旧标签保留）、只给新句子算向量，再用 sydney-5090 上的本地 Qwen4 给新句子打标签（`label_local.py`，不花钱；打标签期间终端里的 `q4` 会排队）。想改用 Claude 批处理：`./update.sh --claude claude-haiku-5-5`，完成后运行 `.venv/bin/python label_corpus.py collect`。

## 文件

| 文件 | 作用 |
|---|---|
| `fetch_src.py` | 下载 arXiv LaTeX 源码到 `../_src/<id>/` |
| `fetch_nature.py` | 抓 Nature 官网开放获取正文，转成 LaTeX 形式（公式取自 MathJax） |
| `build_corpus.py` | 解析源码（展开 `\input`），切句，保留行内公式和行间公式，写 `../_index/corpus.db` |
| `refsearch.py` / `refsearch` | 算向量（bge-base-en-v1.5，本地运行）、检索，以及常驻的后台检索服务 |
| `label_local.py` | 用本地 Qwen4（llama.cpp，OpenAI 兼容接口）给每个单元打功能标签，可中断续跑 |
| `label_agy.py` | 用 Antigravity 的额度（Opus 5.5 low、Gemini 4 Neon low）给最重要的单元打标签，按优先级队列取活，自动避开额度上限，覆盖千问的标签 |
| `label_cli.py` | 备用：用 `claude -p` 调 Sonnet 打标签 |
| `label_corpus.py` | 备用：用 Claude Message Batches 打标签 |
| `functions.md` | 功能标签定义 |
| `setup.sh` | 新电脑一次性安装 |

没有 LaTeX 源码的论文（arXiv 只给 PDF），退回用原来的 txt，分节信息会缺失。

## 标签来源和准确率

`labels.model` 记录每条标签由谁打。2026-12-09 在 120 个连续单元（一篇 IEEE TPWRS、一篇 Nature FunSearch）上对照人工标准答案测过：

| 来源 | 准确率 |
|---|---|
| `agy-opus-5.5-low` | 98% |
| `agy-neon-low` | 97% |
| `qwen4-35b-a3b-q4km` | 92% |
| Sonnet（`claude -p`） | 89% |

2026-12-09 的全量标注：AGY 只标了 855 个单元（Nature 论文的摘要、引言等），其余全部由千问标。以后要用 AGY 额度提高准确率，可运行 `python3 -I label_agy.py --opus-floor <剩余%> --neon-floor <剩余%>`，它会覆盖千问的标签。查询时看到的标签有一成左右可能不准，挑句子时以原文为准。
