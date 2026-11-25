"""跨来源事件合并:同一事件的多来源条目归入同一 event_id,展示时合并为一张卡。

相似度可替换:无 API 时用词重叠(Lexical);有 Gemini 时用嵌入向量余弦(GeminiEmbedSim)。
合并只改展示与计数,原条目始终可追溯。
"""
import math
import re

STOP = set("the a an of to in and for on with is are was were be by at as from that this it its new how why what".split())


def _tokens(text):
    t = (text or "").lower()
    words = {w for w in re.findall(r"[a-z0-9]{3,}", t) if w not in STOP}
    cjk = re.findall(r"[\u4e00-\u9fff]", t)
    words |= {a + b for a, b in zip(cjk, cjk[1:])}
    return words


class LexicalSim:
    threshold = 0.4

    def prepare(self, texts):
        pass

    def score(self, a, b):
        ta, tb = _tokens(a), _tokens(b)
        if not ta or not tb:
            return 0.0
        return len(ta & tb) / len(ta | tb)


class GeminiEmbedSim:
    threshold = 0.85

    def __init__(self, client, model="gemini-embedding-001"):
        self.client, self.model, self.vec = client, model, {}
        self.fallback = LexicalSim()

    def prepare(self, texts):
        todo = [t for t in dict.fromkeys(texts) if t not in self.vec]
        try:
            for i in range(0, len(todo), 50):
                chunk = todo[i:i + 50]
                r = self.client.models.embed_content(model=self.model, contents=chunk)
                for t, e in zip(chunk, r.embeddings):
                    self.vec[t] = e.values
        except Exception:  # 嵌入不可用时退回词重叠,不中断主流程
            self.vec = {}

    def score(self, a, b):
        va, vb = self.vec.get(a), self.vec.get(b)
        if va is None or vb is None:
            return self.fallback.score(a, b) if not self.vec else 0.0
        dot = sum(x * y for x, y in zip(va, vb))
        na, nb = math.sqrt(sum(x * x for x in va)), math.sqrt(sum(y * y for y in vb))
        return dot / (na * nb) if na and nb else 0.0

    @property
    def active_threshold(self):
        return self.threshold if self.vec else self.fallback.threshold


def _thr(sim):
    return getattr(sim, "active_threshold", sim.threshold)


def assign_events(store, new_ids, sim, days=7):
    """为新标注的条目分配 event_id:与近 days 天内已有条目足够相似则并入其事件,否则自成事件。"""
    if not new_ids:
        return
    rows = store.q(
        f"""SELECT i.id, i.event_id, i.title, c.conclusion FROM item i JOIN card c ON c.item_id=i.id
            WHERE i.is_rest=0 AND (i.event_id IS NOT NULL OR i.id IN ({','.join('?'*len(new_ids))}))
              AND i.fetched_at >= datetime('now','localtime','-{int(days)} days')""", tuple(new_ids))
    text = {r["id"]: f"{r['title']}. {r['conclusion']}" for r in rows}
    sim.prepare(list(text.values()))
    event = {r["id"]: r["event_id"] for r in rows if r["event_id"] is not None}
    thr = _thr(sim)
    for nid in sorted(new_ids):
        if nid not in text:
            continue
        best, best_s = None, 0.0
        for oid, ev in event.items():
            if oid == nid:
                continue
            s = sim.score(text[nid], text[oid])
            if s > best_s:
                best, best_s = oid, s
        ev = event[best] if best is not None and best_s >= thr else nid
        event[nid] = ev
        store.x("UPDATE item SET event_id=? WHERE id=?", (ev, nid))


def event_stats(store, event_id):
    """事件的来源数及其中研究型来源数(以独立来源计,同一来源重复不算)。"""
    r = store.q(
        """SELECT COUNT(DISTINCT i.source_id) n, COUNT(DISTINCT CASE WHEN s.purpose='research' THEN i.source_id END) nr
           FROM item i JOIN source s ON s.id=i.source_id WHERE COALESCE(i.event_id,i.id)=?""", (event_id,))[0]
    return r["n"], r["nr"]
