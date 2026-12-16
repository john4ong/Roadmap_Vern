import datetime
import html
import os
import re
import time
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
import requests
from google import genai
from google.genai import types
from pydantic import BaseModel

# Update this URL manually whenever Vern starts a new monthly page
MONTH_URL = "https://verniman.blogspot.com/2009/12/"

ATOM_FEED_URL = "https://verniman.blogspot.com/feeds/posts/default?orderby=updated&max-results=50"
PST = ZoneInfo("America/Los_Angeles")


class RoadmapData(BaseModel):
    date_iso: str                 # e.g. "2026-12-15"
    date_display: str             # e.g. "Tue Dec 15, 2026"
    date_short: str               # e.g. "DEC 15, 2026"
    contract: str                 # e.g. "ESH27"
    contract_note: str            # e.g. "Mar 2027 volume > ESZ26 Dec 2026"
    pivot_full: str               # e.g. "YHOD 7130" or "HVE 7076" or "YPOC 7080"
    pivot_value: str              # e.g. "7130" or "7076" or "7080"
    yhod: str                     # e.g. "7200"
    ylod: str                     # e.g. "7040"
    onh: str                      # e.g. "7126"
    onl: str                      # e.g. "7059"
    on_range: str                 # e.g. "67 pts"
    gap: str                      # e.g. "7067"
    overnight_inventory: str      # e.g. "BALANCED (Moving within previous value)"
    overnight_short: str          # e.g. "BALANCED"
    yesterday_summary: str        # e.g. "BEARISH (PBT 6964)"
    context_value: str            # e.g. "MOVING WITHIN PREVIOUS VALUE (YVAL - YVAH)"
    yvah: str                     # e.g. "7157"
    ypoc: str                     # e.g. "7080"
    yval: str                     # e.g. "7050"
    pbt: str                      # e.g. "6964"
    pbt_note: str                 # e.g. "(Bearish close yesterday)"
    pbt_magnet_label: str         # e.g. "(No upper magnets)"
    ivr: str                      # e.g. "1224"
    macro_bullets: list[str]      # 3 concise macro/catalyst lines
    plan_intro: str               # Opening context paragraph before A) and B)
    scenario_a_text: str          # Full Scenario A sentence
    scenario_b_text: str          # Full Scenario B sentence
    scenario_a_nodes: list[str]   # Up to 3 short target labels from Scenario A, e.g. ["ONH 7197", "HVEs 7230-7280"]
    scenario_b_nodes: list[str]   # Up to 3 short target labels from Scenario B, e.g. ["Roll-GAP 7084", "YVAL 7057"]
    sidebar_notes: list[str]      # 3 short lines for bottom-right card


def _clean_html(raw: str) -> str:
    txt = re.sub(r"<[^>]{1,500}>", " ", raw)
    return html.unescape(re.sub(r"\s+", " ", txt)).strip()


def _extract_top_of_page(page_html: str) -> str:
    m = re.search(r"<div[^>]+class=['\"][^'\"]*post-body[^'\"]*['\"][^>]*>", page_html, re.IGNORECASE)
    if m:
        top_html = page_html[m.end() : m.end() + 12000]
    else:
        idx = page_html.find("YVAH")
        if idx == -1:
            idx = page_html.find("/ES Plan")
        if idx != -1:
            top_html = page_html[max(0, idx - 1200) : idx + 8000]
        else:
            body_idx = page_html.lower().find("<body")
            top_html = page_html[body_idx : body_idx + 15000] if body_idx != -1 else page_html[:15000]
    return _clean_html(top_html)


def fetch_latest_post() -> tuple[str, str]:
    headers = {
        "User-Agent": "FeedFetcher-Google; (+http://www.google.com/feedfetcher.html)",
        "Accept": "text/html,application/xhtml+xml,application/atom+xml;q=0.9,*/*;q=0.8",
    }
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    target_slug = MONTH_URL.rstrip("/").replace("http://", "https://")

    # 1. Primary: Direct fetch of MONTH_URL
    try:
        print(f"Fetching configured MONTH_URL: {MONTH_URL}")
        resp = requests.get(MONTH_URL, headers=headers, timeout=15)
        print(f"MONTH_URL status: {resp.status_code}, bytes: {len(resp.text)}")
        if resp.status_code == 200:
            clean_text = _extract_top_of_page(resp.text)
            if len(clean_text) > 100:
                print(f"Top preview: {clean_text[:350]}")
                return f"Vern Update ({MONTH_URL})", clean_text[:6000]
    except Exception as err:
        print(f"Direct MONTH_URL fetch skipped: {err}")

    # 2. Fallback: Blogger Atom feed
    print(f"Querying Blogger Atom feed for {target_slug}...")
    feed_resp = requests.get(ATOM_FEED_URL, headers=headers, timeout=15)
    print(f"Atom feed status: {feed_resp.status_code}")
    feed_resp.raise_for_status()

    root = ET.fromstring(feed_resp.text)
    for entry in root.findall("atom:entry", ns):
        links = [
            el.attrib.get("href", "").replace("http://", "https://")
            for el in entry.findall("atom:link", ns)
        ]
        if any(href.startswith(target_slug) for href in links):
            t_el = entry.find("atom:title", ns)
            c_el = entry.find("atom:content", ns) or entry.find("atom:summary", ns)
            title = (t_el.text or "").strip() if t_el is not None else f"Vern ({target_slug})"
            raw_html = (c_el.text or "") if c_el is not None else ""
            clean_text = _clean_html(raw_html)
            if len(clean_text) > 100:
                return title, clean_text[:6000]

    raise RuntimeError(f"Could not extract latest update from {MONTH_URL} or Atom feed.")


def _extract_targets_from_scenario(text: str) -> list[str]:
    """Extracts level+price pairs like 'ONH 7197', 'HVEs 7230-7280', 'GAP 7208', 'PBT 6925'."""
    m = re.search(r"\b(?:buy|sell)\s+towards\s+([^.]+)", text, re.IGNORECASE)
    target_clause = m.group(1) if m else text
    pairs = re.findall(r"\b([A-Za-z][A-Za-z0-9-]{1,10})\s+(\d{4}(?:\.\d+)?(?:\s*-\s*\d{4}(?:\.\d+)?)?)", target_clause)
    nodes = []
    for lbl, val in pairs:
        if lbl.lower() in {"above", "below", "with", "both", "and", "towards", "if"}:
            continue
        clean_node = f"{lbl} {val.replace(' ', '')}"
        if clean_node not in nodes:
            nodes.append(clean_node)
    return nodes[:3]


def parse_roadmap_locally(post_text: str) -> RoadmapData:
    """Zero-API fallback parser using Vern's exact Market Profile syntax."""
    today_pst = datetime.datetime.now(PST)

    def grab(pattern: str, default: str = "N/A") -> str:
        m = re.search(pattern, post_text, re.IGNORECASE)
        return m.group(1).strip() if m else default

    contract = grab(r"\b(ES[HMUZ]\d{2})\b", "ESH27")
    yvah = grab(r"\bYVAH\s+([0-9.]+)")
    ypoc = grab(r"\bYPOC\s+([0-9.]+)")
    yval = grab(r"\bYVAL\s+([0-9.]+)")
    gap = grab(r"\bGAP\s+([0-9.]+)")
    ivr = grab(r"\bIVR\s+([0-9.]+)")
    yhod = grab(r"\bYHOD\s+([0-9.]+)")
    ylod = grab(r"\bYLOD\s+([0-9.]+)")
    onh = grab(r"\bONH\s+([0-9.]+)")
    onl = grab(r"\bONL\s+([0-9.]+)")
    pbt = grab(r"\bPBT\s+([0-9.]+)")

    on_range = "N/A"
    try:
        if onh != "N/A" and onl != "N/A":
            diff = round(float(onh) - float(onl), 2)
            on_range = f"{int(diff) if diff.is_integer() else diff} pts"
    except ValueError:
        pass

    plan_m = re.search(r"(/ES\s*Plan:.*?)(?=\bA\)\s*If)", post_text, re.IGNORECASE)
    plan_intro = plan_m.group(1).strip() if plan_m else post_text[:280]

    scen_a_m = re.search(r"(A\)\s*If.*?)(?=\bB\)\s*If)", post_text, re.IGNORECASE)
    scenario_a_text = scen_a_m.group(1).strip() if scen_a_m else f"A) Acceptance above YPOC {ypoc} targets {yvah} and {yhod}."

    scen_b_m = re.search(r"(B\)\s*If.*?)(?=\b(?:Market Movers|Outlook\s+\d{1,2}/\d{1,2}|ES[HMUZ]\d{2}\s*\(|$))", post_text, re.IGNORECASE)
    scenario_b_text = scen_b_m.group(1).strip() if scen_b_m else f"B) Rejection below YPOC {ypoc} targets {yval} and {ylod}."

    # Extract actual Critical Pivot from Scenario A/B trigger ("above <LABEL> <PRICE>" / "below <LABEL> <PRICE>")
    piv_m = re.search(
        r"\b(?:above|below)\s+([A-Za-z][A-Za-z0-9-]{1,10})\s+(\d{4}(?:\.\d+)?)",
        scenario_a_text + " " + scenario_b_text,
        re.IGNORECASE,
    )
    if piv_m:
        pivot_value = piv_m.group(2)
        pivot_full = f"{piv_m.group(1)} {pivot_value}"
    else:
        pivot_value = ypoc if ypoc != "N/A" else gap
        pivot_full = f"YPOC {pivot_value}"

    a_nodes = _extract_targets_from_scenario(scenario_a_text)
    if not a_nodes:
        a_nodes = [f"{lbl} {val}" for lbl, val in [("ONH", onh), ("YVAH", yvah), ("YHOD", yhod)] if val != "N/A"]

    b_nodes = _extract_targets_from_scenario(scenario_b_text)
    if not b_nodes:
        b_nodes = [f"{lbl} {val}" for lbl, val in [("ONL", onl), ("YVAL", yval), ("YLOD", ylod)] if val != "N/A"]

    combined_notes = (plan_intro + " " + scenario_b_text).lower()
    if "100% bearish" in combined_notes or "overnight looks bearish" in combined_notes:
        on_short = "BEARISH"
    elif "100% bullish" in combined_notes or "overnight looks bullish" in combined_notes:
        on_short = "BULLISH"
    elif "balanced" in combined_notes:
        on_short = "BALANCED"
    else:
        on_short = "ACTIVE"

    return RoadmapData(
        date_iso=today_pst.strftime("%Y-%m-%d"),
        date_display=today_pst.strftime("%a %b %d, %Y"),
        date_short=today_pst.strftime("%b %d, %Y").upper(),
        contract=contract,
        contract_note="Active front-month E-mini S&P 500",
        pivot_full=pivot_full,
        pivot_value=pivot_value,
        yhod=yhod,
        ylod=ylod,
        onh=onh,
        onl=onl,
        on_range=on_range,
        gap=gap,
        overnight_inventory="SEE PLAYBOOK",
        overnight_short=on_short,
        yesterday_summary=f"YVAH {yvah} / YVAL {yval}",
        context_value=f"VALUE AREA {yval} - {yvah}",
        yvah=yvah,
        ypoc=ypoc,
        yval=yval,
        pbt=pbt,
        pbt_note="",
        pbt_magnet_label="",
        ivr=ivr,
        macro_bullets=[
            f"Reference Value: YVAH {yvah} | YPOC {ypoc} | YVAL {yval}",
            f"Critical Pivot : {pivot_full} | GAP {gap} | IVR {ivr}",
            "Parsed via local fallback parser",
        ],
        plan_intro=plan_intro,
        scenario_a_text=scenario_a_text,
        scenario_b_text=scenario_b_text,
        scenario_a_nodes=(a_nodes + ["", "", ""])[:3],
        scenario_b_nodes=(b_nodes + ["", "", ""])[:3],
        sidebar_notes=[f"Pivot: {pivot_full}", f"GAP: {gap} | IVR: {ivr}", "Auto-parsed levels"],
    )


def extract_roadmap(title: str, post_text: str) -> RoadmapData:
    today_pst = datetime.datetime.now(PST)
    date_str = today_pst.strftime("%Y-%m-%d")
    display_str = today_pst.strftime("%a %b %d, %Y")
    client = genai.Client(http_options={"timeout": 60000})

    prompt = f"""
    Extract ONLY the LATEST (top/most recent) daily morning update from this monthly trading log.
    Ignore older days listed further down in the text.
    Extract the Market Profile levels, macro context, and Scenarios A & B.
    CRITICAL PIVOT RULE: Look closely at Scenarios A and B ("A) If market moves above <LEVEL> <PRICE>..." and "B) If market moves below <LEVEL> <PRICE>...").
    Set pivot_full to that exact decision level and price (e.g., "YHOD 7130", "HVE 7076", or "YPOC 7080") and pivot_value to just its numeric price (e.g., "7130", "7076", or "7080"). Do NOT assume YPOC unless Scenarios A & B actually pivot on YPOC.
    Set scenario_a_nodes to the actual upside target magnets mentioned in Scenario A (up to 3 labels, pad with "" if fewer than 3).
    Set scenario_b_nodes to the actual downside target magnets mentioned in Scenario B (up to 3 labels, pad with "" if fewer than 3).
    If a specific numeric field is missing in the latest update, use "N/A".
    Use {date_str} ({display_str}) for date_iso / date_display if the year in the archive URL/header is obfuscated (e.g. 2009/2010), while preserving the actual current month/day of the latest update.

    SOURCE: {title}
    TOP OF PAGE CONTENT:
    {post_text}
    """

    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=RoadmapData,
        thinking_config=types.ThinkingConfig(thinking_budget=0),
    )

    models_to_try = ["gemini-3.5-flash-lite", "gemini-3.5-flash"]

    for model_name in models_to_try:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=config,
            )
            print(f"Parsed successfully using {model_name}")
            return RoadmapData.model_validate_json(response.text)
        except Exception as err:
            print(f"{model_name} failed: {err}")
            time.sleep(2)

    print("Falling back to built-in regex parser...")
    return parse_roadmap_locally(post_text)


def wrap_line(text: str, width: int = 72) -> str:
    words = text.split()
    lines, cur = [], []
    for w in words:
        if sum(len(x) + 1 for x in cur) + len(w) > width:
            lines.append("  " + " ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append("  " + " ".join(cur))
    return "\n".join(lines)


def render_roadmap_html(d: RoadmapData, archive_files: list[str]) -> str:
    a_nodes = (d.scenario_a_nodes + ["", "", ""])[:3]
    b_nodes = (d.scenario_b_nodes + ["", "", ""])[:3]
    s_notes = (d.sidebar_notes + ["", "", ""])[:3]
    macro_block = "\n".join(f"  - {line}" for line in d.macro_bullets[:4])

    archive_links = " | ".join(
        f'<a href="{fn}" style="color:#58a6ff;text-decoration:none;">{fn.replace(".html","")}</a>'
        for fn in sorted(archive_files, reverse=True)[:10]
    )

    e = html.escape
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Vern Morning Roadmap - {e(d.date_iso)}</title>
<style>
  body {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; background: #0d1117; color: #e6edf3; margin: 0; padding: 24px; }}
  .box {{ max-width: 820px; margin: 0 auto; background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 20px; }}
  .topbar {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
  .topbar a {{ color: #58a6ff; text-decoration: none; font-size: 13px; font-weight: 600; }}
  .topbar a:hover {{ text-decoration: underline; }}
  h2 {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #58a6ff; }}
  pre {{ white-space: pre-wrap; line-height: 1.5; font-size: 14px; margin: 0; }}
  .archive {{ margin-top: 16px; padding-top: 12px; border-top: 1px solid #30363d; font-size: 12px; color: #8b949e; }}
</style>
</head>
<body>
  <div class="box">
    <div class="topbar">
      <h2>Vern Morning Roadmap &mdash; {e(d.date_iso)}</h2>
      <a href="index.html">&larr; All Roadmaps</a>
    </div>
    <pre>================================================================
  /{e(d.contract)} MORNING ROADMAP ({e(d.date_display)})
================================================================
  Contract Focus       : {e(d.contract)} ({e(d.contract_note)})
  Critical Pivot       : {e(d.pivot_full)}
  Prior RTH High (YHOD): {e(d.yhod)}
  Prior RTH Low  (YLOD): {e(d.ylod)}
----------------------------------------------------------------
  Overnight High (ONH) : {e(d.onh)}
  Overnight Low  (ONL) : {e(d.onl)}  (ON Range : {e(d.on_range)})
  GAP Reference        : {e(d.gap)}
  Overnight Inventory  : {e(d.overnight_inventory)}
----------------------------------------------------------------
  Prior RTH VAH (YVAH) : {e(d.yvah)}
  Prior RTH POC (YPOC) : {e(d.ypoc)}
  Prior RTH VAL (YVAL) : {e(d.yval)}
  Prior 24H PBT        : {e(d.pbt)}  {e(d.pbt_note)}
  IVR                  : {e(d.ivr)}
----------------------------------------------------------------
  MACRO &amp; CATALYST CONTEXT
{e(macro_block)}
----------------------------------------------------------------
  SESSION PLAYBOOK &amp; AUCTION SCENARIOS
{e(wrap_line(d.plan_intro))}

{e(wrap_line(d.scenario_a_text))}

{e(wrap_line(d.scenario_b_text))}
================================================================</pre>

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 860 540" width="100%" style="max-width:820px;display:block;margin:18px auto 0 auto;border-radius:8px;border:1px solid #30363d;background:#0d131a;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
  <defs>
    <linearGradient id="bgGrad" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#111923"/>
      <stop offset="100%" stop-color="#0b1017"/>
    </linearGradient>
    <linearGradient id="bullZone" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#14532d" stop-opacity="0.34"/>
      <stop offset="100%" stop-color="#14532d" stop-opacity="0.06"/>
    </linearGradient>
    <linearGradient id="bearZone" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#7f1d1d" stop-opacity="0.08"/>
      <stop offset="100%" stop-color="#7f1d1d" stop-opacity="0.34"/>
    </linearGradient>
    <marker id="arrowGreen" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#4ade80"/>
    </marker>
    <marker id="arrowRed" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#f87171"/>
    </marker>
  </defs>

  <rect width="860" height="540" fill="url(#bgGrad)"/>

  <rect x="20" y="14" width="820" height="24" rx="4" fill="#17212e" stroke="#2d3b4e"/>
  <text x="32" y="30" fill="#cbd5e1" font-size="11" font-weight="600" letter-spacing="0.4">CONTEXT: {e(d.context_value)}  |  YESTERDAY: {e(d.yesterday_summary)}  |  OVERNIGHT: {e(d.overnight_short)}</text>

  <rect x="20" y="44" width="820" height="58" rx="6" fill="#182230" stroke="#2c3a4d"/>
  <text x="34" y="83" fill="#ffffff" font-size="34" font-weight="800">/ES</text>
  <text x="108" y="69" fill="#ffffff" font-size="19" font-weight="800" letter-spacing="0.5">E-MINI S&amp;P 500 ({e(d.contract)})</text>
  <text x="108" y="88" fill="#94a3b8" font-size="12" font-weight="500">VERN MORNING AUCTION SCENARIOS &amp; PLAYBOOK &bull; {e(d.date_short)}</text>

  <rect x="20" y="114" width="585" height="408" rx="6" fill="#0f1720" stroke="#263345"/>
  <rect x="21" y="115" width="583" height="205" fill="url(#bullZone)"/>
  <rect x="21" y="320" width="583" height="201" fill="url(#bearZone)"/>
  <rect x="20" y="115" width="4" height="205" fill="#22c55e"/>
  <rect x="20" y="320" width="4" height="201" fill="#ef4444"/>

  <line x1="24" y1="320" x2="604" y2="320" stroke="#334155" stroke-width="1.2" stroke-dasharray="4,4"/>

  <text x="38" y="142" fill="#4ade80" font-size="15" font-weight="800">SCENARIO A:</text>
  <text x="38" y="162" fill="#86efac" font-size="14" font-weight="700">ACCEPTANCE ABOVE PIVOT [&gt; {e(d.pivot_value)}]</text>
  <text x="38" y="180" fill="#cbd5e1" font-size="11.5">CONFIRMATION: Bullish CVD rising, VIX declining, holding above {e(d.pivot_full)}</text>

  <text x="38" y="458" fill="#f87171" font-size="15" font-weight="800">SCENARIO B:</text>
  <text x="38" y="478" fill="#fca5a5" font-size="14" font-weight="700">REJECTION BELOW PIVOT [&lt; {e(d.pivot_value)}]</text>
  <text x="38" y="496" fill="#cbd5e1" font-size="11.5">CONFIRMATION: Bearish CVD selling, VIX spiking, failure below {e(d.pivot_full)}</text>

  <text x="155" y="276" text-anchor="middle" fill="#facc15" font-size="11" font-weight="700" letter-spacing="0.5">CRITICAL DECISION ZONE</text>
  <rect x="78" y="284" width="154" height="72" rx="6" fill="#1c2127" stroke="#eab308" stroke-width="1.8"/>
  <text x="155" y="303" text-anchor="middle" fill="#fde047" font-size="11" font-weight="700">CRITICAL PIVOT:</text>
  <text x="155" y="320" text-anchor="middle" fill="#ffffff" font-size="12.5" font-weight="800">{e(d.pivot_full)}</text>
  <text x="155" y="343" text-anchor="middle" fill="#cbd5e1" font-size="11">GAP: {e(d.gap)} | IVR: {e(d.ivr)}</text>

  <path d="M 232 312 C 258 312, 265 262, 305 256 C 345 250, 365 202, 405 178"
        fill="none" stroke="#4ade80" stroke-width="3.2" marker-end="url(#arrowGreen)"/>
  <circle cx="275" cy="290" r="5.5" fill="#162825" stroke="#4ade80" stroke-width="2"/><text x="287" y="294" fill="#4ade80" font-size="12.5" font-weight="700">{e(a_nodes[0])}</text>
  <circle cx="340" cy="232" r="5.5" fill="#162825" stroke="#4ade80" stroke-width="2"/><text x="352" y="236" fill="#4ade80" font-size="12.5" font-weight="700">{e(a_nodes[1])}</text>
  <circle cx="410" cy="175" r="5.5" fill="#162825" stroke="#4ade80" stroke-width="2"/><text x="422" y="179" fill="#4ade80" font-size="12.5" font-weight="700">{e(a_nodes[2])}</text>
  <rect x="462" y="205" width="132" height="36" rx="4" fill="#132a22" stroke="#22c55e"/>
  <text x="470" y="220" fill="#86efac" font-size="10.5" font-weight="700">BUY toward magnets</text>
  <text x="470" y="234" fill="#cbd5e1" font-size="10">&amp; value expansion</text>

  <path d="M 232 328 C 258 328, 265 382, 305 392 C 345 402, 365 445, 405 466"
        fill="none" stroke="#f87171" stroke-width="3.2" marker-end="url(#arrowRed)"/>
  <circle cx="275" cy="365" r="5.5" fill="#2a161b" stroke="#f87171" stroke-width="2"/><text x="287" y="369" fill="#f87171" font-size="12.5" font-weight="700">{e(b_nodes[0])}</text>
  <circle cx="340" cy="415" r="5.5" fill="#2a161b" stroke="#f87171" stroke-width="2"/><text x="352" y="419" fill="#f87171" font-size="12.5" font-weight="700">{e(b_nodes[1])}</text>
  <circle cx="410" cy="468" r="5.5" fill="#2a161b" stroke="#f87171" stroke-width="2"/><text x="422" y="472" fill="#f87171" font-size="12.5" font-weight="700">{e(b_nodes[2])}</text>
  <rect x="462" y="405" width="132" height="36" rx="4" fill="#2b1418" stroke="#ef4444"/>
  <text x="470" y="420" fill="#fca5a5" font-size="10.5" font-weight="700">SELL toward magnets</text>
  <text x="470" y="434" fill="#cbd5e1" font-size="10">&amp; downside extension</text>

  <rect x="622" y="114" width="218" height="408" rx="6" fill="#141d29" stroke="#2b394d"/>
  <text x="640" y="142" fill="#f8fafc" font-size="14" font-weight="800">MARKET PROFILE</text>
  <text x="640" y="160" fill="#f8fafc" font-size="14" font-weight="800">REFERENCE LEVELS</text>
  <line x1="640" y1="172" x2="822" y2="172" stroke="#2d3b4e"/>

  <text x="640" y="192" fill="#94a3b8" font-size="10.5">YHOD:</text>
  <text x="706" y="192" fill="#94a3b8" font-size="10.5">YLOD:</text>
  <text x="772" y="192" fill="#94a3b8" font-size="10.5">GAP:</text>
  <text x="640" y="213" fill="#ffffff" font-size="17" font-weight="700">{e(d.yhod)}</text>
  <text x="706" y="213" fill="#ffffff" font-size="17" font-weight="700">{e(d.ylod)}</text>
  <text x="772" y="213" fill="#ffffff" font-size="17" font-weight="700">{e(d.gap)}</text>
  <line x1="640" y1="226" x2="822" y2="226" stroke="#263345"/>

  <text x="640" y="246" fill="#94a3b8" font-size="10.5">YPOC:</text>
  <text x="706" y="246" fill="#94a3b8" font-size="10.5">YVAH:</text>
  <text x="772" y="246" fill="#94a3b8" font-size="10.5">YVAL:</text>
  <text x="640" y="267" fill="#facc15" font-size="17" font-weight="700">{e(d.ypoc)}</text>
  <text x="706" y="267" fill="#ffffff" font-size="17" font-weight="700">{e(d.yvah)}</text>
  <text x="772" y="267" fill="#ffffff" font-size="17" font-weight="700">{e(d.yval)}</text>
  <line x1="640" y1="280" x2="822" y2="280" stroke="#263345"/>

  <text x="640" y="300" fill="#94a3b8" font-size="10.5">ONH:</text>
  <text x="706" y="300" fill="#94a3b8" font-size="10.5">ONL:</text>
  <text x="772" y="300" fill="#94a3b8" font-size="10.5">IVR:</text>
  <text x="640" y="321" fill="#ffffff" font-size="17" font-weight="700">{e(d.onh)}</text>
  <text x="706" y="321" fill="#ffffff" font-size="17" font-weight="700">{e(d.onl)}</text>
  <text x="772" y="321" fill="#ffffff" font-size="17" font-weight="700">{e(d.ivr)}</text>
  <line x1="640" y1="334" x2="822" y2="334" stroke="#263345"/>

  <text x="640" y="356" fill="#94a3b8" font-size="10.5">PBT (Magnet):</text>
  <text x="640" y="382" fill="#f87171" font-size="21" font-weight="800">{e(d.pbt)}</text>
  <text x="712" y="378" fill="#94a3b8" font-size="11">{e(d.pbt_magnet_label)}</text>
  <line x1="640" y1="406" x2="822" y2="406" stroke="#263345"/>

  <text x="640" y="428" fill="#facc15" font-size="11" font-weight="700">CONTRACT &amp; SESSION NOTES:</text>
  <text x="640" y="448" fill="#f8fafc" font-size="12" font-weight="700">Active: /{e(d.contract)}</text>
  <text x="640" y="466" fill="#94a3b8" font-size="10.5">{e(s_notes[0])}</text>
  <text x="640" y="484" fill="#94a3b8" font-size="10.5">{e(s_notes[1])}</text>
  <text x="640" y="502" fill="#94a3b8" font-size="10.5">{e(s_notes[2])}</text>
</svg>

    <div class="archive">Recent: {archive_links} &bull; <a href="index.html" style="color:#58a6ff;text-decoration:none;">Full Archive</a></div>
  </div>
</body>
</html>
"""


def render_archive_index(archive_files: list[str], latest_roadmap: RoadmapData) -> str:
    sorted_files = sorted(archive_files, reverse=True)
    e = html.escape

    rows = []
    for fn in sorted_files:
        date_label = fn.replace("Vern_", "").replace(".html", "")
        try:
            dt = datetime.date.fromisoformat(date_label)
            nice_date = dt.strftime("%a, %b %d, %Y")
        except ValueError:
            nice_date = date_label

        is_latest = fn == f"Vern_{latest_roadmap.date_iso}.html"
        badge = '<span class="badge">LATEST</span>' if is_latest else ""
        rows.append(
            f'<a class="row" href="{e(fn)}">'
            f'<span class="date">{e(nice_date)}</span>'
            f'<span class="file">{e(fn)} {badge}</span>'
            f'<span class="arrow">&rarr;</span>'
            f"</a>"
        )

    rows_html = "\n      ".join(rows) if rows else '<p style="color:#8b949e;">No roadmaps archived yet.</p>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vern Morning Roadmaps &mdash; Archive</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0d1117; color: #e6edf3; margin: 0; padding: 24px; }}
  .wrap {{ max-width: 760px; margin: 0 auto; }}
  .header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 18px; flex-wrap: wrap; gap: 12px; }}
  h1 {{ margin: 0; font-size: 22px; color: #f0f6fc; }}
  .sub {{ color: #8b949e; font-size: 13px; margin-top: 4px; }}
  .btn {{ background: #238636; color: #ffffff; text-decoration: none; padding: 9px 14px; border-radius: 6px; font-size: 13px; font-weight: 600; }}
  .btn:hover {{ background: #2ea043; }}
  .card {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; overflow: hidden; }}
  .search-bar {{ padding: 12px 16px; border-bottom: 1px solid #30363d; background: #0d1117; }}
  .search-bar input {{ width: 100%; box-sizing: border-box; background: #161b22; border: 1px solid #30363d; border-radius: 6px; padding: 8px 12px; color: #e6edf3; font-size: 14px; }}
  .search-bar input:focus {{ outline: none; border-color: #58a6ff; }}
  .row {{ display: flex; justify-content: space-between; align-items: center; padding: 13px 16px; border-bottom: 1px solid #21262d; text-decoration: none; color: #e6edf3; }}
  .row:last-child {{ border-bottom: none; }}
  .row:hover {{ background: #1f242c; }}
  .date {{ font-weight: 600; font-size: 14px; color: #58a6ff; }}
  .file {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12.5px; color: #8b949e; }}
  .badge {{ background: #1f6feb; color: #ffffff; font-size: 10px; font-weight: 700; padding: 2px 6px; border-radius: 4px; margin-left: 6px; vertical-align: middle; }}
  .arrow {{ color: #8b949e; font-size: 14px; }}
  .footer {{ margin-top: 14px; font-size: 12px; color: #8b949e; display: flex; justify-content: space-between; }}
  .footer a {{ color: #58a6ff; text-decoration: none; }}
</style>
</head>
<body>
  <div class="wrap">
    <div class="header">
      <div>
        <h1>Vern Morning Roadmaps</h1>
        <div class="sub">{len(sorted_files)} archived session(s) &bull; Updated automatically weekdays at 6:25 AM PST</div>
      </div>
      <a class="btn" href="Vern_{e(latest_roadmap.date_iso)}.html">Open Latest ({e(latest_roadmap.date_iso)}) &rarr;</a>
    </div>

    <div class="card">
      <div class="search-bar">
        <input type="text" id="filter" placeholder="Filter by date (e.g. 2026-12, Dec, Tue)..." onkeyup="filterRows()">
      </div>
      <div id="list">
        {rows_html}
      </div>
    </div>

    <div class="footer">
      <a href="../">&larr; Back to Home</a>
      <span>digitaltrading.com/Vern/</span>
    </div>
  </div>

<script>
function filterRows() {{
  const q = document.getElementById('filter').value.toLowerCase();
  for (const row of document.querySelectorAll('#list .row')) {{
    row.style.display = row.textContent.toLowerCase().includes(q) ? 'flex' : 'none';
  }}
}}
</script>
</body>
</html>
"""


def main():
    title, post_text = fetch_latest_post()
    roadmap = extract_roadmap(title, post_text)

    output_dir = "Vern"
    os.makedirs(output_dir, exist_ok=True)

    dated_filename = f"Vern_{roadmap.date_iso}.html"
    dated_path = os.path.join(output_dir, dated_filename)

    existing_archives = [
        f for f in os.listdir(output_dir) if f.startswith("Vern_") and f.endswith(".html")
    ]
    if dated_filename not in existing_archives:
        existing_archives.append(dated_filename)

    with open(dated_path, "w", encoding="utf-8") as f:
        f.write(render_roadmap_html(roadmap, existing_archives))

    archive_index_path = os.path.join(output_dir, "index.html")
    with open(archive_index_path, "w", encoding="utf-8") as f:
        f.write(render_archive_index(existing_archives, roadmap))

    print(f"Generated {dated_path} (Pivot={roadmap.pivot_full}) and updated {archive_index_path}")


if __name__ == "__main__":
    main()
