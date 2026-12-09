# 顶刊句子与公式检索库

本库收录了 345 篇论文：IEEE Transactions 等顶刊 312 篇，Nature 系列 AI 论文 33 篇。每篇都已切分成句子、公式、图表标题和算法，共 13.1 万个单元。

每个单元带两样东西，写作时可以直接查到可模仿的原句和原公式，不用通读论文：

- **修辞功能标签**：比如"与前人对比""结果比较""公式引出句""奖励函数公式"；
- **语义向量**。

| 单元 | 数量 |
|---|---|
| 句子 | 118,130 |
| 公式（保留 LaTeX 原文和前后句） | 8,131 |
| 图表标题 | 4,619 |
| 算法 | 294 |

## 第一次使用（新电脑）

```bash
git clone https://github.com/zjj1224073665/reference-paper-collection.git ~/Documents/reference-paper-collection
~/Documents/reference-paper-collection/_tools/setup.sh
```

`setup.sh` 依次做三件事：

1. 拉取 Git LFS 里的索引文件；
2. 建 Python 虚拟环境；
3. 下载本地向量模型 bge-base-en-v1.5（约 440 MB）。

整个检索在本地运行，不联网，也不花钱。

## 怎么查

```bash
R=~/Documents/reference-paper-collection/_tools/refsearch

# 1. 用草稿句查同类原句：-f 限定功能，-s 限定章节
$R query "Unlike existing reward shaping methods that rely on hand-crafted potentials, our method learns ..." -f CONTRAST_WITH_PRIOR

# 2. 查公式：用文字描述公式的含义，限定只返回公式
$R query "shaped reward equals environment reward plus discounted potential difference" --kind equation -f EQ_REWARD

# 3. 只看 Nature 系列或某个期刊
$R query "our method outperforms all baselines on every dataset" --venue nature
$R query "..." --venue TNNLS

# 4. 关键词精确匹配（FTS5 语法），可以和语义查询一起用
$R query --kw '"potential-based" AND shaping' -f PRIOR_WORK_LIMITATION

# 5. 看某条结果的上下文（编号即结果里的 uid）
$R ctx 123456 -n 3

# 6. 列出所有功能标签及数量
$R labels
```

| 参数 | 含义 |
|---|---|
| `-f` | 功能标签，可写多个，用逗号隔开，定义见 `_tools/functions.md` |
| `-s` | 章节：`abstract` `intro` `related` `method` `experiment` `discussion` `appendix` |
| `--kind` | 单元类型：`sentence` `equation` `caption` `algorithm` |
| `--venue` | `ieee`、`nature`，或文件名里的期刊标签，如 `TNNLS`、`TPAMI` |
| `-k` | 返回条数，默认 10 |
| `--per-paper` | 每篇论文最多返回几条，默认 2，避免结果都来自同一篇 |

每次查询约 5 秒。每条结果包含 uid、期刊和年份、论文标题、章节、功能标签和原文；公式结果还附带前一句（引出句）和后一句（通常是 "where …" 解释句）。

## 写作时怎么用

1. 先定下这句话的**功能**，比如"指出前人不足"，选对应的 `-f`；再用自己的草稿句或中文意思的英文直译做查询。
2. 从结果里挑句型最贴近的一两句，**只换内容词、保留句子骨架**。
3. 公式也照这个办法：先查同类公式的写法、符号习惯和 "where" 解释句，再写自己的。
4. 引用前用 `ctx` 看上下文，确认这句话在原文里的用法和你的一致。期刊和年份以文件名里的标签为准。

## 标签准不准

每条标签由谁打，记录在 `labels.model` 里。下面的准确率是 2026-12-09 在 120 个连续单元上与人工标准答案对照测得的：

| 来源 | 单元数 | 准确率 |
|---|---|---|
| 本地千问 `qwen4-35b-a3b-q4km` | 130,319 | 92% |
| `agy-opus-5.5-low` | 555 | 98% |
| `agy-neon-low` | 300 | 97% |

所以大约每 12 条标签里会有一条不准。按标签过滤时，如果结果太少，可以去掉 `-f` 只按语义查。挑句子时以原文为准。

## 加新论文、维护

见 `_tools/README.md`。简单说：把 arXiv 号或 Nature DOI 加进清单，然后运行 `_tools/update.sh`。它会：

1. 下载源码；
2. 重建索引，旧标签保留；
3. 只给新单元算向量；
4. 用 5090 上的千问给新单元打标签。

打标签期间不要同时重建索引。

## 目录

| 路径 | 内容 | 是否入库 |
|---|---|---|
| `*.pdf` / `*.txt` | 论文原文 | 是 |
| `_index/corpus.db` | SQLite 数据库，包含单元、标签和全文索引 | 是（Git LFS） |
| `_index/emb*.npy` | 向量（float16）、对应的 uid 和缓存键 | 是（Git LFS） |
| `_tools/` | 脚本 | 是 |
| `_src/` | arXiv 和 Nature 源码，约 1.8 GB | 否，`update.sh` 会重新下载 |
| `_tools/.venv`、`_tools/models` | 环境和模型 | 否，`setup.sh` 会重建 |
