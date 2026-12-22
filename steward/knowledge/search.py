"""Ranked search over the pack's passages (chunks.jsonl from the knowledge build).

Plain search engine methods, no AI: BM25F (a passage's title and body scored as separate fields, the title
weighted 3 to 1), Snowball stemming (rods/rod, spawns/spawn, teleporting/teleport), spelling correction from the
passages' own words (noveau -> nouveau), and a bonus when two query words sit side by side in a passage
("source jar", "dragon bones"). Measured on 48 real ATM10 questions with graded answers: a passage
that answers the question attached for 25 of 37 answerable ones (the plain keyword search before: 21), with fewer
unrelated passages attached (35 against 45), and junk on 1 of 14 questions that aren't about the pack.

    from steward.knowledge.search import Search
    s = Search()
    s.search("how do I tame a dragon")      [(source, passage)] that are really about the message, or []
    s.ranked("dragon bones", k=8)           the k best, no cutoffs

snowballstemmer is optional: without it a small suffix stripper stands in.
"""
import difflib
import json
import math
import os
import pickle
import re
from collections import Counter, defaultdict

from steward.knowledge import common
from steward import fsutil

try:
    import snowballstemmer
    _stem_word = snowballstemmer.stemmer("english").stemWord
    STEMMER = "snowball"
except ImportError:          # pragma: no cover - depends on the install
    STEMMER = "suffix"

    def _stem_word(w):
        for suf in ("ingly", "edly", "ing", "ies", "ied", "ers", "es", "ed", "er", "ly", "s"):
            if len(w) > len(suf) + 2 and w.endswith(suf) and not (suf == "s" and w.endswith("ss")):
                w = w[:-len(suf)] + ("y" if suf in ("ies", "ied") else "")
                break
        if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "lsz":
            w = w[:-1]           # running -> runn -> run
        return w

STOP = set("""a an the and or but if then so to of in on at by for with from as is are was were be been am do does
did doing have has had i you he she it we they me my mine your yours our their them this that these those what which
who whom whose where when why how can could would should will shall may might must not no yes ok okay please pls
thanks thank thx hey hi yo claude get got gets getting make made makes making need needs want wants know tell give
find use using used just like also any some all more most much many very really there here about into out up down
over under again still too only own same than its it's im i'm dont don't cant can't wont won't whats what's hows
how's wheres where's one lot lots thing things stuff way ways best good better bad u ur r pls plz bro dude man guys
first next then now right left wrong work works working anyone someone something anything everything else""".split())
# about the server or the chat, not the pack: they only pull in guide passages that happen to share a word
META = set("""server servers restart restarted restarting online offline tps mspt lag lagging crash crashed crashing
heap memory ram gb allocation allocated disconnected disconnect kicked ping laptop panel subagent subagents
chat line steward""".split())
FILLER = {"supposed", "possible", "actually", "basically", "exactly"}

MAX_PASSAGES = 4
TITLE_W, BODY_W, K1, B = 3.0, 1.0, 1.2, 0.75
_stems = {}


def stem(w):
    s = _stems.get(w)
    if s is None:
        s = _stems[w] = _stem_word(w)
    return s


def stems(text):
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text.lower())]


class Search:
    VERSION = 2

    def __init__(self, chunks=None, index=None):
        self.chunks = chunks or common.kb("chunks.jsonl")
        self.index = index or os.path.join(os.path.dirname(self.chunks), "search_index.pickle")
        self.src = None
        self.load()

    def load(self):
        mtime = common.stamp(self.chunks)
        try:
            with open(self.index, "rb") as f:
                d = pickle.load(f)
            if d["mtime"] != mtime or d.get("version") != (self.VERSION, STEMMER):
                raise ValueError
        except (OSError, ValueError, EOFError, KeyError, pickle.PickleError, AttributeError, TypeError):
            d = self.build(mtime)
        self.__dict__.update(d)
        self.by_first = defaultdict(list)
        for w in self.vocab:
            self.by_first[w[:2]].append(w)
        self.src = mtime

    def build(self, mtime):
        stop = {stem(w) for w in STOP | FILLER} | STOP | FILLER
        docs, post, pairs, tlen, blen, surface = [], defaultdict(list), defaultdict(list), [], [], Counter()
        try:
            with open(self.chunks, encoding="utf-8") as fh:
                lines = fh.readlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                c = json.loads(line)
            except ValueError:
                continue
            i = len(docs)
            docs.append((c["src"], c["text"]))
            title = [w for w in stems(c["src"]) if w not in stop]
            body = [w for w in stems(c["text"]) if w not in stop]
            tlen.append(len(title))
            blen.append(len(body))
            tc, bc = Counter(title), Counter(body)
            for w in set(tc) | set(bc):
                post[w].append((i, tc.get(w, 0), bc.get(w, 0)))
            seen = set()
            for seq in (title, body):
                for a, z in zip(seq, seq[1:]):
                    if (a, z) not in seen:
                        seen.add((a, z))
                        pairs[a + " " + z].append(i)
            for w in re.findall(r"[a-z]{4,}", (c["src"] + " " + c["text"]).lower()):
                surface[w] += 1
        d = {"mtime": mtime, "version": (self.VERSION, STEMMER), "docs": docs, "post": dict(post),
             "pairs": dict(pairs), "tlen": tlen, "blen": blen,
             "avg_t": max(1e-9, sum(tlen) / max(1, len(tlen))), "avg_b": max(1e-9, sum(blen) / max(1, len(blen))),
             "vocab": sorted(w for w, n in surface.items() if n >= 2), "stop": stop}
        if mtime is not None:
            with open(self.index + ".tmp", "wb") as f:
                pickle.dump(d, f, protocol=pickle.HIGHEST_PROTOCOL)
            fsutil.replace(self.index + ".tmp", self.index)
        return d

    def fresh(self):
        if common.stamp(self.chunks) != self.src:
            self.load()

    def df(self, w):
        """Share of passages that use the word."""
        return len(self.post.get(stem(w), ())) / max(1, len(self.docs))

    def correct(self, w):
        """A word no passage uses, swapped for the closest word passages do use: typos and misspelled mod names."""
        if len(w) < 5 or not w.isalpha() or stem(w) in self.post:
            return w
        near = difflib.get_close_matches(w, self.by_first.get(w[:2], []), n=1, cutoff=0.8)
        return near[0] if near else w

    def idf(self, df):
        n = len(self.docs)
        return math.log(1 + (n - df + 0.5) / (df + 0.5))

    def search(self, text, k=MAX_PASSAGES):
        best, covered, total = self.scored(text)
        if not best:
            return []
        top_i, top = best[0]
        # nothing meaningfully about this message: a weak best match, or one that covers little of what was asked
        # (cutoffs tuned on the graded questions above)
        if top < 10 or covered[top_i] / total < 0.3:
            return []
        return [self.docs[i] for i, s in best[:k] if s >= top * 0.45 and covered[i] / total >= 0.45]

    def ranked(self, text, k=15, src_has=None):
        """The k best passages with no cutoffs (for modinfo when no passage has every word asked for)."""
        best, _, _ = self.scored(text)
        out = [self.docs[i] for i, _ in best if not src_has or src_has in self.docs[i][0]]
        return out[:k]

    def scored(self, text):
        """([(passage number, score)] best first, {passage: idf of the query words it has}, idf of all of them)."""
        if not self.docs:
            return [], {}, 0.0
        terms = []
        for w in re.findall(r"[a-z0-9]+", text.lower()):
            w = self.correct(w)
            s = stem(w)
            # a skipped word leaves a gap, so word pairs only count for words really side by side
            terms.append(None if s in self.stop or w in META or s in META or len(s) < 2 else s)
        q = list(dict.fromkeys(t for t in terms if t))
        if not q:
            return [], {}, 0.0
        n = len(self.docs)
        unknown = math.log(1 + (n + 0.5) / 0.5)   # a word no passage uses weighs as much as the rarest word
        scores, covered = defaultdict(float), defaultdict(float)
        total = 0.0
        for w in q:
            plist = self.post.get(w)
            if not plist:
                total += unknown
                continue
            idf = self.idf(len(plist))
            total += idf
            for i, tf_t, tf_b in plist:
                tf = (TITLE_W * tf_t / (1 - B + B * self.tlen[i] / self.avg_t) +
                      BODY_W * tf_b / (1 - B + B * self.blen[i] / self.avg_b))
                scores[i] += idf * tf * (K1 + 1) / (tf + K1)
                covered[i] += idf
        for a, z in zip(terms, terms[1:]):
            if a and z:
                hits = self.pairs.get(a + " " + z, ())
                if hits and len(hits) < n / 10:
                    bonus = self.idf(len(hits))
                    for i in hits:
                        if i in scores:
                            scores[i] += bonus
        return sorted(scores.items(), key=lambda x: -x[1]), covered, total
