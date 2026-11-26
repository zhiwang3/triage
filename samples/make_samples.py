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
    # 第二阶段样例：YouTube / 播客 / 休息区
    "bloomberg_yt": ("Bloomberg Television", [
        ("Semiconductor export policy and tariff supply chain shift", "Video summary: export policy changes the supply chain for accelerators and semiconductors with 25% tariff rates.")]),
    "ray_dalio_yt": ("Principles by Ray Dalio", [
        ("Understanding debt cycles and changing world order", "A brief overview of long-term debt cycles and geopolitical transitions.")]),
    "dan_koe_yt": ("Dan Koe YouTube", [
        ("How to build a focused one-person workflow", "Brief description of daily writing habits and focus routines.")]),
    "anthropic_yt": ("Anthropic YouTube", [
        ("Interpretability tooling release walkthrough", "Short video description covering the new version of interpretability tooling release.")]),
    "knowledge_project_pod": ("The Knowledge Project", [
        ("Decision frameworks for long-term thinkers", "Show notes: conversation on mental models, base rates, and decision checklists.")]),
    "sharp_tech_pod": ("Sharp Tech", [
        ("Accelerator supply chain and semiconductor export policy", "Show notes: discussion on chip export policy, tariff rates, and platform shifts.")]),
    "wen_junyan_yt": ("温竣岩Official", [
        ("宏观利率周期与美股估值框架拆解", "视频简介：从利率周期与现金流贴现角度分析当前大类资产配置逻辑。")]),
    "wushi_caijing_yt": ("巫师财经", [
        ("资本市场周期与商业案例复盘", "视频简介：回顾重大商业并购背后的资本博弈逻辑。")]),
    "fenxishi_boden_yt": ("分析师宁辉Boden", [
        ("以日为鉴：产业转型期的职业与资产选择", "视频简介：结合历史周期拆解当前产业升级与个人路径选择。")]),
    "cls_tongxue_yt": ("CLS同学", [
        ("宏观政策与重点行业财报周期拆解", "视频简介：从供需结构与财务指标视角分析产业链趋势。")]),
    "guoji_qiju_yt": ("国际棋局", [
        ("大国博弈与地缘格局最新推演", "视频简介：梳理近期国际贸易、关税与区域安全格局变动。")]),
    "doria_yt": ("无限进化的Doria", [
        ("AI 工具与个人高效工作流实战", "视频简介：分享如何用 AI 辅助日常复盘与知识产出。")]),
    "farnam_street_yt": ("Farnam Street YouTube", [
        ("How to avoid availability bias in complex decisions", "Video summary: practical mental models for decision hygiene.")]),
    "stratechery_yt": ("Stratechery YouTube", [
        ("Platform aggregation and AI distribution", "Video summary: how AI agents change consumer and enterprise aggregation.")]),
    "howard_marks_oaktree_yt": ("Oaktree YouTube", [
        ("Howard Marks on credit cycles and risk control", "Video summary: revisiting risk management during late-cycle rallies.")]),
    "gartner_yt": ("Gartner YouTube", [
        ("Enterprise AI adoption roadmap 2026", "Video summary: key strategic technology trends for enterprise CIOs.")]),
    "rest_wuliaozhai": ("无聊斋", [
        ("单口喜剧演员的日常吐槽", "轻松聊天节目，分享生活趣事。"),
        ("巡演路上的奇遇记", "巡演途中遇到的有趣故事。")]),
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
