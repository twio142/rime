# 白霜拼音 · 个人配置

这是[白霜拼音 (rime-frost)](https://github.com/gaboolic/rime-frost) 的个人 fork。词库、词频和大部分方案沿用上游，在此之上加了自己的定制：小鹤双拼为主方案，桌面端用鼠须管，手机端用仓输入法的 18 键布局。

本文只介绍这些定制。词库来源、其他方案、安装方式、评测等内容请看上游 [README](https://github.com/gaboolic/rime-frost)。

## 方案

`default.custom.yaml` 只启用两个方案：

| 方案          | 文件                                                                                        | 用途                                               |
| ------------- | ------------------------------------------------------------------------------------------- | -------------------------------------------------- |
| 白霜小鹤双拼  | `rime_frost_double_pinyin_flypy.schema.yaml` + `rime_frost_double_pinyin_flypy.custom.yaml` | 桌面端主方案，绝大多数定制都在这里                 |
| 白霜小鹤-18键 | `rime_frost_flypy_18.schema.yaml`                                                           | 手机端，继承小鹤方案，用拼写运算适配 18 键的合并键 |

18 键方案把相邻两个字母放在一个键上 (WE、RT、IO、SD、FG、JK、XC、BN)，键只发出前一个字母，再由 `speller/algebra` 里的 `derive/e/w/` 等规则让 `w` 也能匹配 `e`。

## 语言模型

| 方案     | 模型文件                    | 来源                                                                                                      |
| -------- | --------------------------- | --------------------------------------------------------------------------------------------------------- |
| 小鹤双拼 | `wanxiang-lts-zh-hans.gram` | [万象 RIME-LMDG LTS](https://github.com/amzxyz/RIME-LMDG/releases/download/LTS/wanxiang-lts-zh-hans.gram) |
| 18 键    | `zh-moqi.gram`              | 白霜上游                                                                                                  |

小鹤方案的 `grammar` 参数取自[万象官方示例](https://amzxyz.github.io/rime-wanxiang/doc/dict_gram)。

## 上屏联想 (`predict-frost.db`)

开关为 `prediction`，由 [librime-predict](https://github.com/rime/librime-predict) 实现：每次上屏后，用刚上屏的候选去查表，列出可能的下一个词。

### 数据怎么来

由 GitHub Actions 工作流 `.github/workflows/predict-db.yml` 生成，只能手动触发：

1. **语料**：[MNBVC](https://huggingface.co/datasets/liwu/MNBVC) 的知乎问答，约 100 万条问答，取 `问` 和 `答` 两个字段。
2. **分词**：jieba 只用白霜词库分词，并关掉 HMM，所以切出来的都是词库里的词。
3. **统计词对** (`.github/predict/build_pairs.py`)：
    - 只统计连续汉字内部的相邻词对，标点、数字、拉丁字母都会断开；同一词对在一条问答里只计一次。
    - 白霜词库里有大量 “天气不错” “月落乌啼霜满天” 这样的整句词条，jieba 会把它们当一个词切。所以能拆成两个词库词的复合词，还会额外计一对，比如 (天气，不错)、(月落乌啼，霜满天)。
    - 后词不收单字、虚词开头的碎片、超过 4 字的词，也不收 “私信” “谢邀” 这类知乎套话。
    - 按 “文档数 × PMI” 打分，每个前词保留 12 个候选。
4. **LM 重排** (`.github/predict/lm_score.py`)：用 `Qwen/Qwen3-1.7B-Base` (Apache-2.0) 在 CPU 上计算 log P (后词 | 前词)，每个前词内按分数重排，截到 8 个。
5. **单字前词**：直接取自 [rime-predict-zh](https://github.com/kenspc/rime-predict-zh) 的 `predict-zhs.tsv` (GPL-3.0)，不走上面的统计。
6. **编译**：用 librime 1.16.0 (和 Squirrel 1.1.2 同一版本) 自带的 `build_predict` 编译成 `.db`。编译前先用官方 `predict.txt` 重建一次，与官方 `predict.db` 逐字节比对，以确认格式一致。

2026.12.23：当前这份文件包含约 5.5 万个多字前词，一次完整运行大约 2 小时 45 分钟，其中 LM 打分约 2 小时 20 分钟。

### 重新生成

```sh
gh workflow run predict-db.yml --ref <branch> \
  -f shards="0 1 2 3 4" -f max_docs=0 -f min_count=20 -f top=8 \
  -f lm_model=Qwen/Qwen3-1.7B-Base -f min_pmi= -f min_logp= -f commit=false
```

- 产物 (`.db`、最终 `.tsv`、LM 打分前的 `predict-pairs.tsv`、逐条打分 `lm-scores.tsv`) 会上传为 artifact，名为 `predict-frost`。
- `commit=true` 时会把 `predict-frost.db` 直接提交回所在分支。
- `min_pmi` 和 `min_logp` 用来按 LM 分数删条目。两者都会受到前词偏移的影响 (没有上下文时，模型把 “不断” “他人” 之后的大部分概率给了 “地” “的”，这类前词的所有候选分数都偏低)，一刀切会误伤正常搭配，所以默认留空，只重排、不删除。

## 万象 Lua 模块 (`lua/wanxiang/`)

从 [rime-wanxiang](https://github.com/amzxyz/rime-wanxiang) 移植，当前版本号见 `lua/wanxiang/wanxiang.lua`。

| 模块                         | 作用                                                                                                                                                                             |
| ---------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `context_reorder.lua`        | 上下文调频：记录「前一两个上屏词 → 当前上屏词」，下次把学到的候选提前；上屏后立刻退格会回滚刚写入的记录；数字后的量词也会轻量调频。数据存在 `predict.userdb`，在 Rime 同步范围内 |
| `partial_commit.lua`         | 候选切割：`Ctrl+1`～`Ctrl+0` 上屏首选的前 N 个字，剩下的编码继续留在输入中；`[` / `]` 以词定字，取首字 / 末字                                                                    |
| `super_filter.lua`           | 放在过滤链末尾：展开 `\n` 等转义和动态日期标记；成对符号包裹（见下文「成对符号」）；三码打不出候选时，用两码时的首选单字兜底                                                     |
| `super_symbols.lua`          | 超级符号：`/emo` 前缀检索 emoji，数据在 `lua/data/codex_emoji.txt`。`/sym` 前缀已停用                                                                                            |
| `wanxiang.lua`、`userdb.lua` | 上面几个模块共用的工具函数和数据库封装                                                                                                                                           |

`lua/wanxiang/` 和 `lua/data/` 是原样复制的上游代码。

## 自己写的 Lua 模块

| 模块                         | 作用                                                                                                                                                                                                          |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `predict_dismiss.lua`        | 方向键、Home/End、Cmd/Ctrl/Option 组合键把光标移走时收起联想菜单。librime-predict 本身只在 BackSpace / Escape 时清除联想，否则选中的联想词会插到新的光标位置。做法是给引擎补发一个 Escape，原按键照常传给应用 |
| `paired_punct_processor.lua` | `"`、`<` 这类键只在紧跟触发键 `S` 时进入输入串；不跟在 `S` 后面时，先上屏当前输入再打出标点                                                                                                                   |
| `date_token_comment.lua`     | 给动态日期候选加注释，比如候选「9月15日」旁边显示「今天」                                                                                                                                                     |
| `switcher.lua`               | 输入 `simp` 选首选切换简繁，`next` 切到下一个方案，`menu` 打开方案选单                                                                                                                                        |

## 云拼音 (`lua/cloud/`)

基于 [librime-cloud](https://github.com/hchunhui/librime-cloud) 修改。按 `Ctrl+T` 时把当前编码发给云端，取回候选，候选注释是一个 SF Symbols 图标，用来和本地候选区分。

- 只用 Google Input Tools，因为百度、搜狗的接口已经不可用 (`baidu.lua`、`sogou.lua` 留作参考)。
- 双拼编码先通过 `init.lua` 里的小鹤映射表转成全拼，再发出去。
- 请求超时 1.5 秒。
- `simplehttp.so` 是 macOS arm64 的二进制，其他平台需要自行编译替换。需要放到 `/usr/local/lib/lua/$LUAV/` 下。
- 只有按下快捷键才会联网，平时不会把输入内容发出去。

## 仓输入法 (Hamster，iOS)

- `hamster_keyboards.yaml`：自定义的 18 键中文键盘，以及配套的英文、数字、符号键盘。由内建的 `hamster.yaml` 自动 include。
- **同步**：本地 git 的 post-commit 钩子 (不纳入版本控制) 每次提交后用 `rsync` 把所有已跟踪的文件复制到 iCloud 里仓输入法的 `RIME/Rime` 目录。必须是真实文件，因为符号链接在设备上无法解析。同一个钩子还会把文件以符号链接镜像到 `~/.local/share/rime-ls`，供 `rime-ls` 使用。

## 许可

上游白霜拼音以 GPL-3.0 发布，见 `LICENSE`。`predict-frost.db` 的单字部分来自 `rime-predict-zh` (GPL-3.0)，`predict-zhs.db` 同源。万象的 Lua 模块和模型文件版权归原作者所有，许可以其仓库为准。
