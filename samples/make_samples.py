"""生成样例 RSS(合成数据,仅用于开发与测试)。运行: python samples/make_samples.py"""
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).parent
SRC = {
    "anthropic_research": ("Anthropic Research", [
        ("New release: interpretability tooling update", "Today the team announced a new version of the tooling. The release reduces analysis time by 40% on 3 benchmark suites. See the changelog for details about the new release."),
        ("A framework for evaluating agent reliability", "This paper proposes a framework with 5 principles for measuring agent reliability across 120 tasks. The framework applies to coding and research agents.")]),
    "farnam_street": ("Farnam Street", [
        ("Mental models for decisions under uncertainty", "A mental model is a compact principle that explains how the world works. The history of good decisions shows the same 4 habits repeated over decades.")]),
    "stratechery": ("Stratechery", [
        ("Chip policy and the platform shift", "New export policy changes the supply chain for accelerators. Tariff rates of 25% were announced for selected categories of semiconductors.")]),
    "the_memo": ("The Memo (Oaktree)", [
        ("On cycles and risk", "Market cycles are inevitable. The principle of second-level thinking suggests investors examine what is priced in. Spreads averaged 3.5% in the period reviewed.")]),
    "dan_koe": ("Dan Koe", [
        ("You won't believe this shocking productivity hack", "Shocking! A hack that changes everything. No evidence given, only enthusiasm and urgency.")]),
    "import_ai": ("Import AI", [
        ("Import AI 400: new model release and agent benchmarks", "A new model release was announced today with scores of 78% on a coding benchmark of 500 problems. Authors propose a new evaluation for long-horizon agents."),
        ("Weekly roundup of small papers", "Several papers on training efficiency, each reporting modest gains of 2% on standard tests across 10 datasets.")]),
    "project_syndicate": ("Project Syndicate", [
        ("Sanctions and the structure of trade", "New sanctions policy alters trade routes. Officials said tariff measures of 15% would apply from next month, reshaping global supply chains.")]),
}
for sid, (name, entries) in SRC.items():
    items = "".join(
        f"<item><title>{escape(t)}</title><link>https://example.test/{sid}/{i}</link><guid>https://example.test/{sid}/{i}</guid>"
        f"<pubDate>Mon, 23 Nov 2026 0{i+1}:00:00 GMT</pubDate><description>{escape(d)}</description></item>"
        for i, (t, d) in enumerate(entries))
    (OUT / f"{sid}.xml").write_text(
        f'<?xml version="1.0"?><rss version="2.0"><channel><title>{escape(name)}</title><link>https://example.test/</link>{items}</channel></rss>',
        encoding="utf-8")
print("ok")
