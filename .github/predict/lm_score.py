#!/usr/bin/env python3
"""Score predict rows with an open causal LM, drop the unnatural ones and rerank the rest.

Input and output: head<TAB>next<TAB>weight, as written by build_pairs.py.

Every sequence starts at the model's end-of-text token. For every multi-character head:
  cond = log P(next | head): summed log-probability of next's tokens right after head's
  marg = log P(next): the same with no head
  pmi  = cond - marg: how much head raises next

cond alone cannot be compared across heads: with no context the model gives most of the
mass after 不断 or 他人 to 地 / 的, so every next word of such a head scores low. pmi has no
such offset, and it is low for next words that follow anything (天气 -> 一样 / 还是).

Rows with pmi below --min-pmi or cond below --min-logp are dropped; of the rest, each head
keeps its --top best by cond. Single-character heads (the seed table) pass through untouched.
--scores writes every multi-character row with its scores, to choose the thresholds from.
"""

import argparse
import math
import os
import sys
import time


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def read_rows(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            cols = line.rstrip("\n").split("\t")
            if len(cols) == 3:
                rows.append((cols[0], cols[1], cols[2]))
    return rows


class Scorer:
    def __init__(self, model_id, batch_size):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        torch.set_num_threads(os.cpu_count() or 1)
        self.tok = AutoTokenizer.from_pretrained(model_id)
        model = AutoModelForCausalLM.from_pretrained(model_id, torch_dtype=torch.float32)
        model.eval()
        self.decoder, self.lm_head = model.get_decoder(), model.get_output_embeddings()
        self.start = self.tok.eos_token_id
        self.pad = self.tok.pad_token_id if self.tok.pad_token_id is not None else self.start
        self.batch_size = batch_size
        self.cache = {}
        log(f"model {model_id}, {sum(p.numel() for p in model.parameters()) / 1e9:.2f}B params")

    def ids(self, text):
        if text not in self.cache:
            self.cache[text] = self.tok(text, add_special_tokens=False)["input_ids"]
        return self.cache[text]

    def logp(self, pairs, label):
        """Summed log P(target | context) for (context, target) text pairs; context may be ''.

        Context and target are tokenized apart, so no token straddles the boundary.
        """
        torch = self.torch
        seqs = [([self.start] + self.ids(c), self.ids(t)) for c, t in pairs]
        order = sorted(range(len(seqs)), key=lambda i: len(seqs[i][0]) + len(seqs[i][1]))
        out = [0.0] * len(seqs)
        t0 = time.time()
        with torch.inference_mode():
            for bi, lo in enumerate(range(0, len(order), self.batch_size)):
                idx = order[lo : lo + self.batch_size]
                width = max(len(seqs[i][0]) + len(seqs[i][1]) for i in idx)
                input_ids = torch.full((len(idx), width), self.pad, dtype=torch.long)
                mask = torch.zeros((len(idx), width), dtype=torch.long)
                rows_at, pos_at, targets = [], [], []
                for r, i in enumerate(idx):
                    ctx, tgt = seqs[i]
                    full = ctx + tgt
                    input_ids[r, : len(full)] = torch.tensor(full)
                    mask[r, : len(full)] = 1
                    for k, t in enumerate(tgt):
                        rows_at.append(r)
                        pos_at.append(len(ctx) + k - 1)  # the position whose output predicts t
                        targets.append(t)
                hidden = self.decoder(input_ids=input_ids, attention_mask=mask).last_hidden_state
                # Project only the positions that predict target tokens: the vocabulary is large.
                logits = self.lm_head(hidden[torch.tensor(rows_at), torch.tensor(pos_at)]).float()
                lp = torch.log_softmax(logits, dim=-1)[torch.arange(len(targets)), torch.tensor(targets)]
                sums = torch.zeros(len(idx)).index_add_(0, torch.tensor(rows_at), lp)
                for r, i in enumerate(idx):
                    out[i] = sums[r].item()
                if bi % 50 == 0:
                    done = lo + len(idx)
                    rate = done / (time.time() - t0)
                    log(f"{label}: {done}/{len(order)}, {rate:.0f}/s, ETA {(len(order) - done) / rate / 60:.0f} min")
        return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inp", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--scores", help="write head, next, corpus weight, cond, marg, pmi for every scored row")
    ap.add_argument("--model", default="Qwen/Qwen3-1.7B-Base")
    ap.add_argument("--min-pmi", type=float, default=-math.inf, help="drop rows whose pmi is below this")
    ap.add_argument("--min-logp", type=float, default=-math.inf, help="drop rows whose cond is below this")
    ap.add_argument("--top", type=int, default=8, help="next words kept per head after reranking")
    ap.add_argument("--batch", type=int, default=256)
    args = ap.parse_args()

    rows = read_rows(args.inp)
    seed = [r for r in rows if len(r[0]) == 1]
    words = [r for r in rows if len(r[0]) > 1]
    nexts = sorted({n for _, n, _ in words})
    log(f"{len(seed)} seed rows passed through, {len(words)} rows and {len(nexts)} next words to score")

    scorer = Scorer(args.model, args.batch)
    marg = dict(zip(nexts, scorer.logp([("", n) for n in nexts], "marg")))
    cond = scorer.logp([(h, n) for h, n, _ in words], "cond")

    if args.scores:
        with open(args.scores, "w", encoding="utf-8") as f:
            for (h, n, w), c in zip(words, cond):
                f.write(f"{h}\t{n}\t{w}\t{c:.3f}\t{marg[n]:.3f}\t{c - marg[n]:.3f}\n")

    by_head, kept = {}, 0
    for (h, n, w), c in zip(words, cond):
        if c - marg[n] >= args.min_pmi and c >= args.min_logp:
            by_head.setdefault(h, []).append((c, n, w))
            kept += 1
    rows_out = 0
    with open(args.out, "w", encoding="utf-8") as out:
        for h, n, w in seed:
            out.write(f"{h}\t{n}\t{w}\n")
        for h in sorted(by_head):
            for c, n, w in sorted(by_head[h], reverse=True)[: args.top]:
                out.write(f"{h}\t{n}\t{w}\n")
                rows_out += 1
    log(f"{kept}/{len(words)} rows pass (min pmi {args.min_pmi}, min logp {args.min_logp}); "
        f"wrote {rows_out} under {len(by_head)} heads")


if __name__ == "__main__":
    main()
