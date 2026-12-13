import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS source(id TEXT PRIMARY KEY, name TEXT, status TEXT, primary_domain INT, is_primary INT,
  purpose TEXT DEFAULT 'consume', kind TEXT DEFAULT 'text', is_rest INT DEFAULT 0, pinned INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS item(
  id INTEGER PRIMARY KEY AUTOINCREMENT, source_id TEXT, url TEXT UNIQUE, title TEXT,
  published_at TEXT, fetched_at TEXT, summary_text TEXT, content_hash TEXT, read_minutes INT,
  annotated INT DEFAULT 0, assigned INT DEFAULT 0,
  kind TEXT DEFAULT 'text', meta_only INT DEFAULT 0, is_rest INT DEFAULT 0, event_id INT,
  depth_level TEXT DEFAULT 'L2', depth_reason TEXT DEFAULT '', ai_status TEXT DEFAULT 'pending', ai_error TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS card(
  item_id INTEGER PRIMARY KEY, domain INT, is_action INT, is_fact INT, half_life TEXT,
  value_score REAL, value_level TEXT, conclusion TEXT, why TEXT, implication TEXT,
  numbers_json TEXT, number_warning INT DEFAULT 0, structural INT, emotional INT, offline INT DEFAULT 0,
  model_name TEXT DEFAULT '', prompt_version TEXT DEFAULT '', relevance INT DEFAULT 3, depth INT DEFAULT 3);
CREATE TABLE IF NOT EXISTS placement(
  item_id INTEGER PRIMARY KEY, run_date TEXT, window TEXT, tier TEXT, rank INT, slot_tag TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS fetch_log(id INTEGER PRIMARY KEY AUTOINCREMENT, source_id TEXT, run_at TEXT, run_date TEXT, ok INT, error TEXT, n_items INT);
CREATE TABLE IF NOT EXISTS feedback(id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INT, kind TEXT, reason TEXT, ts TEXT, revoked INT DEFAULT 0, signal_type TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS usage_log(id INTEGER PRIMARY KEY AUTOINCREMENT, event TEXT, window TEXT, item_id INT, ts TEXT);
"""

# 旧库升级:第二/2.5/2.6阶段新增列
MIGRATIONS = {
    "source": [
        ("purpose", "TEXT DEFAULT 'consume'"),
        ("kind", "TEXT DEFAULT 'text'"),
        ("is_rest", "INT DEFAULT 0"),
        ("pinned", "INT DEFAULT 0"),
    ],
    "item": [
        ("kind", "TEXT DEFAULT 'text'"),
        ("meta_only", "INT DEFAULT 0"),
        ("is_rest", "INT DEFAULT 0"),
        ("event_id", "INT"),
        ("depth_level", "TEXT DEFAULT 'L2'"),
        ("depth_reason", "TEXT DEFAULT ''"),
        ("ai_status", "TEXT DEFAULT 'pending'"),
        ("ai_error", "TEXT DEFAULT ''"),
    ],
    "card": [
        ("model_name", "TEXT DEFAULT ''"),
        ("prompt_version", "TEXT DEFAULT ''"),
        ("relevance", "INT DEFAULT 3"),
        ("depth", "INT DEFAULT 3"),
    ],
    "feedback": [
        ("revoked", "INT DEFAULT 0"),
        ("signal_type", "TEXT DEFAULT ''"),
    ],
    "placement": [
        ("slot_tag", "TEXT DEFAULT ''"),
    ],
}


def classify_signal(kind, reason=None):
    """R8: 区分正向/中性/质量/偏好/重复/通用负向信号,避免个人偏好与内容质量混为一谈。"""
    if kind in ("worth", "post_read_worth", "move_up"):
        return "positive"
    if kind in ("neutral", "post_read_neutral"):
        return "neutral"
    if reason in ("质量差", "太浅", "情绪化"):
        return "quality"
    if reason in ("与我无关", "时机不对"):
        return "preference"
    if reason == "重复":
        return "duplicate"
    return "negative"


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


class Store:
    def __init__(self, path):
        self._lock = threading.RLock()
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.c = sqlite3.connect(str(path), check_same_thread=False)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA busy_timeout=10000")
        if str(path) != ":memory:":
            self.c.execute("PRAGMA journal_mode=WAL")
        self.c.executescript(SCHEMA)
        added = set()
        for table, cols in MIGRATIONS.items():
            have = {r["name"] for r in self.c.execute(f"PRAGMA table_info({table})")}
            for name, decl in cols:
                if name not in have:
                    self.c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                    added.add(f"{table}.{name}")
        # 旧库首次升级自动回填 ai_status 与 depth_level
        if "item.ai_status" in added:
            self.c.execute("UPDATE item SET ai_status='ok' WHERE annotated=1")
            self.c.execute("UPDATE item SET ai_status='pending' WHERE annotated=0")
        if "item.depth_level" in added:
            self.c.execute("UPDATE item SET depth_level='L0', depth_reason='UP主未填简介' WHERE kind IN ('video','podcast') AND LENGTH(TRIM(COALESCE(summary_text,''))) < 20")
            self.c.execute("UPDATE item SET depth_level='L1', depth_reason='视频/播客仅标题与简介' WHERE kind IN ('video','podcast') AND LENGTH(TRIM(COALESCE(summary_text,''))) >= 20")
            self.c.execute("UPDATE item SET depth_level='L0', depth_reason='仅获取标题（无正文）' WHERE kind='text' AND LENGTH(TRIM(COALESCE(summary_text,''))) < 20")
            self.c.execute("UPDATE item SET depth_level='L1', depth_reason='仅含简短导语/可能受付费墙限制' WHERE kind='text' AND LENGTH(TRIM(COALESCE(summary_text,''))) BETWEEN 20 AND 259")
            self.c.execute("UPDATE item SET depth_level='L2', depth_reason='完整正文' WHERE kind='text' AND LENGTH(TRIM(COALESCE(summary_text,''))) >= 260")
        if "feedback.signal_type" in added:
            for r in self.c.execute("SELECT id, kind, reason FROM feedback WHERE COALESCE(signal_type,'')=''").fetchall():
                self.c.execute("UPDATE feedback SET signal_type=? WHERE id=?",
                               (classify_signal(r["kind"], r["reason"]), r["id"]))
        self.c.commit()

    def q(self, sql, args=()):
        with self._lock:
            return self.c.execute(sql, args).fetchall()

    def x(self, sql, args=()):
        with self._lock:
            cur = self.c.execute(sql, args)
            self.c.commit()
            return cur

    def sync_sources(self, sources):
        for s in sources:
            self.x(
                "INSERT OR REPLACE INTO source(id,name,status,primary_domain,is_primary,purpose,kind,is_rest,pinned) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (s["id"], s["name"], s["status"], s.get("primary_domain"), int(s["is_primary"]),
                 s.get("purpose", "consume"), s.get("kind", "text"), int(bool(s.get("rest", False))),
                 int(bool(s.get("pinned", False)))))

    def add_item(self, source_id, url, title, published_at, text, content_hash, read_minutes,
                 kind="text", meta_only=False, is_rest=False, depth_level="L2", depth_reason=""):
        """返回 item id;URL 已存在则返回 None(去重)。全文不永久入库,仅存 <=12000 字头中尾采样片段。休息区条目不参与分级。"""
        from .fetcher import sample_excerpt
        try:
            cur = self.x(
                "INSERT INTO item(source_id,url,title,published_at,fetched_at,summary_text,content_hash,read_minutes,"
                "kind,meta_only,is_rest,annotated,assigned,depth_level,depth_reason,ai_status,ai_error) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (source_id, url, title, published_at, now(), sample_excerpt(text, 12000), content_hash, read_minutes,
                 kind, int(meta_only), int(is_rest), int(is_rest), int(is_rest),
                 depth_level, depth_reason, "ok" if is_rest else "pending", ""))
            return cur.lastrowid
        except sqlite3.IntegrityError:
            return None

    def hash_exists(self, h):
        return bool(self.q("SELECT 1 FROM item WHERE content_hash=?", (h,)))

    def existing_urls(self):
        return {r["url"] for r in self.q("SELECT url FROM item")}

    def log_fetch(self, source_id, ok, error, n, run_date):
        self.x("INSERT INTO fetch_log(source_id,run_at,run_date,ok,error,n_items) VALUES(?,?,?,?,?,?)",
               (source_id, now(), run_date, int(ok), error, n))

    def log_usage(self, event, window=None, item_id=None):
        self.x("INSERT INTO usage_log(event,window,item_id,ts) VALUES(?,?,?,?)", (event, window, item_id, now()))

    def add_feedback(self, item_id, kind, reason=None, signal_type=None):
        sig = signal_type or classify_signal(kind, reason)
        cur = self.x("INSERT INTO feedback(item_id,kind,reason,ts,signal_type) VALUES(?,?,?,?,?)",
                     (item_id, kind, reason, now(), sig))
        return cur.lastrowid

    def set_feedback_reason(self, feedback_id, reason):
        """R8: 为已记录的反馈补选可选理由并重算 signal_type。"""
        r = self.q("SELECT kind FROM feedback WHERE id=? AND COALESCE(revoked,0)=0", (feedback_id,))
        if not r:
            return None
        kind = r[0]["kind"]
        sig = classify_signal(kind, reason)
        self.x("UPDATE feedback SET reason=?, signal_type=? WHERE id=?", (reason, sig, feedback_id))
        return kind, reason, sig

    def undo_feedback(self, item_id):
        """软撤销该条目最近一次有效反馈(保留历史记录),返回被撤销的行数。"""
        r = self.q("SELECT id FROM feedback WHERE item_id=? AND COALESCE(revoked,0)=0 ORDER BY id DESC LIMIT 1", (item_id,))
        if not r:
            return 0
        self.x("UPDATE feedback SET revoked=1 WHERE id=?", (r[0]["id"],))
        return 1

    def latest_feedback_map(self, item_ids):
        if not item_ids:
            return {}
        rows = self.q(
            f"SELECT id, item_id, kind, reason, COALESCE(signal_type,'') signal_type FROM feedback WHERE id IN "
            f"(SELECT MAX(id) FROM feedback WHERE COALESCE(revoked,0)=0 AND item_id IN ({','.join('?'*len(item_ids))}) GROUP BY item_id)",
            tuple(item_ids))
        return {r["item_id"]: {"id": r["id"], "kind": r["kind"], "reason": r["reason"], "signal_type": r["signal_type"]} for r in rows}

    def clear_personal(self):
        for t in ("feedback", "usage_log"):
            self.x(f"DELETE FROM {t}")

    def purge_old_logs(self, days=365):
        for t in ("feedback", "usage_log"):
            self.x(f"DELETE FROM {t} WHERE ts < datetime('now','-{int(days)} days')")
