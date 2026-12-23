#!/usr/bin/env python3
"""Build a word-level next-word table for librime-predict from the MNBVC Zhihu corpus.

Output TSV: head<TAB>next<TAB>weight, rows for one head in rank order, readable by
librime-predict's build_predict (whitespace-separated, so no spaces in words).

Pipeline:
  1. Lexicon = every pure-CJK word in the dictionaries rime_frost.dict.yaml imports.
  2. jieba segments the corpus with that lexicon only (HMM off), so tokens are rime-frost words.
  3. Count adjacent word pairs inside CJK runs (punctuation, digits, Latin break a run),
     once per document, so one long answer repeating a phrase cannot dominate. A compound
     that splits into two lexicon words also counts as that pair (天气不错 -> 天气, 不错).
  4. Drop single characters, fragments and Zhihu boilerplate as next words, score the rest by
     document count x PMI, keep the top N next-words per multi-character head.
  5. Single-character heads come from a seed TSV (kenspc/rime-predict-zh), not the corpus.
"""

import argparse
import gzip
import json
import math
import re
import sys
import time
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

CJK_RUN = re.compile(r"[㐀-䶿一-鿿\U00020000-\U0003134f]+")
PURE_CJK = re.compile(r"^[㐀-䶿一-鿿\U00020000-\U0003134f]+$")
SKIP_TABLES = {"cn_dicts/corrections"}  # wrong-pinyin variants of real words
# Particles and function words that follow almost anything. A next word that starts with
# one is usually a mis-split fragment (的时候, 就出, 过的), so it is dropped too.
STOP_NEXT = set("的了着过是在和与及也都就吗呢吧啊呀哦嘛么地得之而或但")
STOP_LAST = set("的了着")  # 下的, 拍的: the head's phrase continues past the next word
MAX_NEXT_LEN = 4  # longer next words are mostly one-off proper nouns
# Zhihu answer boilerplate, never wanted as a prediction.
ZHIHU_NEXT = set(
    "私信 私信我 题主 答主 楼主 谢邀 有帮助 有用的话 点赞 关注 关注一下 关注我 "
    "收藏 赞同 评论区 知乎 给大家 小伙伴 宝宝 亲".split()
)


def good_next(word):
    return (
        word[0] not in STOP_NEXT
        and word[-1] not in STOP_LAST
        and len(word) <= MAX_NEXT_LEN
        and word not in ZHIHU_NEXT
    )


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def peak_rss_mb():
    """Peak RSS of this process plus its largest finished child (workers), in MB."""
    import resource

    unit = 1 if sys.platform == "darwin" else 1024  # ru_maxrss: bytes on macOS, KB on Linux
    own = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit
    kids = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * unit
    return round((own + kids) / 2**20)


def import_tables(dict_yaml: Path):
    tables, inside = [], False
    for line in dict_yaml.read_text(encoding="utf-8").splitlines():
        if line.startswith("import_tables:"):
            inside = True
            continue
        if inside:
            m = re.match(r"^\s+-\s+([^\s#]+)", line)
            if m:
                tables.append(m.group(1))
            elif line.strip() and not line.lstrip().startswith("#"):
                break
    return [t for t in tables if t not in SKIP_TABLES]


def load_lexicon(root: Path, dict_yaml: Path):
    lexicon = {}
    for table in import_tables(dict_yaml):
        path = root / f"{table}.dict.yaml"
        body = False
        with path.open(encoding="utf-8") as f:
            for line in f:
                if not body:
                    body = line.startswith("...")
                    continue
                if not line.strip() or line.startswith("#"):
                    continue
                cols = line.rstrip("\n").split("\t")
                word = cols[0]
                if not PURE_CJK.match(word):
                    continue
                weight = int(cols[2]) if len(cols) > 2 and cols[2].strip().isdigit() else 0
                lexicon[word] = max(lexicon.get(word, 0), weight)
    return lexicon


def iter_texts(files, max_docs):
    n = 0
    for fp in files:
        with gzip.open(fp, "rt", encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                text = f"{rec.get('问', '')}\n{rec.get('答', '')}"
                yield text
                n += 1
                if max_docs and n >= max_docs:
                    return


def batched(it, size):
    batch = []
    for x in it:
        batch.append(x)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


_tok = None


def init_worker(jieba_dict):
    global _tok
    import jieba

    jieba.setLogLevel(60)
    _tok = jieba.Tokenizer(dictionary=jieba_dict)
    _tok.initialize()


def in_lexicon(word):
    return _tok.FREQ.get(word, 0) > 0  # jieba also stores every prefix, with frequency 0


def inner_pairs(word):
    """Splits of a compound into two lexicon words: 天气不错 -> (天气, 不错).

    jieba keeps a lexicon compound whole, so without this the best next words of a head
    (天气 -> 不错 / 变化 / 预报, 月落乌啼 -> 霜满天) are never seen as pairs.
    """
    for k in range(2, len(word) - 1):
        a, b = word[:k], word[k:]
        if in_lexicon(a) and in_lexicon(b):
            yield a, b


def count_batch(texts):
    uni, pairs = Counter(), Counter()
    for text in texts:
        seen = set()
        for run in CJK_RUN.findall(text):
            words = _tok.lcut(run, HMM=False)
            uni.update(words)
            cands = list(zip(words, words[1:]))
            for w in words:
                if len(w) >= 4:
                    for a, b in inner_pairs(w):
                        uni.update((a, b))
                        cands.append((a, b))
            for a, b in cands:
                # Single-character heads come from the seed table. Single-character next words
                # (天气 -> 里 / 下 / 等) are grammar glue, never a useful prediction.
                if len(a) >= 2 and len(b) >= 2 and good_next(b):
                    seen.add(a + "\t" + b)
        pairs.update(seen)  # document frequency: each pair counts once per Q&A record
    return len(texts), uni, pairs


def prune(pairs, limit):
    """Lossy counting: drop the rarest pairs until the table fits in memory."""
    floor = 1
    while len(pairs) > limit // 2:
        for k in [k for k, v in pairs.items() if v <= floor]:
            del pairs[k]
        floor += 1
    return floor - 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=Path("."), help="repo root holding the dictionaries")
    ap.add_argument("--dict", type=Path, default=Path("rime_frost.dict.yaml"))
    ap.add_argument("--corpus", type=Path, nargs="+", required=True, help="MNBVC zhihu *.jsonl.gz")
    ap.add_argument("--seed", type=Path, help="TSV whose single-character heads are kept as-is")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--max-docs", type=int, default=0, help="0 = whole corpus")
    ap.add_argument("--min-count", type=int, default=20, help="minimum number of documents a pair occurs in")
    ap.add_argument("--top", type=int, default=8)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--batch", type=int, default=2000)
    ap.add_argument("--max-pairs", type=int, default=12_000_000, help="prune threshold for the pair table")
    args = ap.parse_args()

    lexicon = load_lexicon(args.root, args.root / args.dict)
    log(f"lexicon: {len(lexicon)} words")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    jieba_dict = args.out.with_suffix(".jieba.txt")
    with jieba_dict.open("w", encoding="utf-8") as f:
        for word, weight in lexicon.items():
            f.write(f"{word} {max(weight, 1)}\n")

    uni, pairs = Counter(), Counter()
    docs, max_floor = 0, 0
    with Pool(args.workers, initializer=init_worker, initargs=(str(jieba_dict),)) as pool:
        for i, (n, u, p) in enumerate(
            pool.imap_unordered(count_batch, batched(iter_texts(args.corpus, args.max_docs), args.batch))
        ):
            uni.update(u)
            pairs.update(p)
            docs += n
            if len(pairs) > args.max_pairs:
                max_floor = max(max_floor, prune(pairs, args.max_pairs))
            if i % 50 == 0:
                log(f"{docs} docs, {len(pairs)} pairs, prune floor {max_floor}, {peak_rss_mb()} MB peak")

    total = sum(uni.values())
    log(f"done counting: {total} tokens, {len(pairs)} pairs, prune floor {max_floor}")

    by_head = {}
    for key, c in pairs.items():
        if c < args.min_count:
            continue
        a, b = key.split("\t")
        if a not in lexicon:
            continue
        pmi = math.log2(c * total / (uni[a] * uni[b]))
        if pmi <= 0:
            continue
        by_head.setdefault(a, []).append((c * pmi, b))

    rows = 0
    with args.out.open("w", encoding="utf-8") as out:
        if args.seed:
            with args.seed.open(encoding="utf-8") as f:
                for line in f:
                    cols = line.rstrip("\n").split("\t")
                    if len(cols) == 3 and len(cols[0]) == 1:
                        out.write(line if line.endswith("\n") else line + "\n")
                        rows += 1
        for a in sorted(by_head):
            for score, b in sorted(by_head[a], reverse=True)[: args.top]:
                out.write(f"{a}\t{b}\t{int(score)}\n")
                rows += 1

    stats = {
        "docs": docs,
        "peak_rss_mb": peak_rss_mb(),
        "tokens": total,
        "lexicon": len(lexicon),
        "prune_floor": max_floor,
        "word_heads": len(by_head),
        "rows": rows,
    }
    log(json.dumps(stats, ensure_ascii=False))
    args.out.with_suffix(".stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
