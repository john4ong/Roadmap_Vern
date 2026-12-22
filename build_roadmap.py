import datetime
import html
import os
import re
from zoneinfo import ZoneInfo
import requests
from pydantic import BaseModel

# Configured target month archive URL
MONTH_URL = "https://verniman.blogspot.com/2009/12/"
PST = ZoneInfo("America/Los_Angeles")


class RoadmapData(BaseModel):
    date_iso: str
    date_display: str
    date_short: str
    contract: str
    contract_note: str
    pivot_full: str
    pivot_value: str
    yhod: str
    ylod: str
    onh: str
    onl: str
    on_range: str
    gap: str
    overnight_inventory: str
    overnight_short: str
    yesterday_summary: str
    context_value: str
    yvah: str
    ypoc: str
    yval: str
    pbt: str
    pbt_note: str
    pbt_magnet_label: str
    ivr: str
    macro_bullets: list[str]
    plan_intro: str
    scenario_a_text: str
    scenario_b_text: str
    session_note: str = ""
    scenario_a_nodes: list[str]
    scenario_b_nodes: list[str]
    sidebar_notes: list[str]


def _clean_html(raw: str) -> str:
    txt = re.sub(r"<br\s*/?>", "\n", raw, flags=re.IGNORECASE)
    txt = re.sub(r"</(p|div|li|h[1-6]|tr)>", "\n", txt, flags=re.IGNORECASE)
    txt = re.sub(r"<[^>]{1,500}>", " ", txt)
    txt = html.unescape(txt)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in txt.splitlines()]
    return "\n".join(line for line in lines if line)


def _extract_top_of_page(raw_html: str) -> str:
    # Slice from the first post-body container onward (avoiding non-greedy </div> truncation)
    m = re.search(r"<div[^>]+class=['\"][^'\"]*post-body[^'\"]*['\"][^>]*>", raw_html, re.IGNORECASE)
    snippet = raw_html[m.end():m.end() + 25000] if m else raw_html[:35000]
    return _clean_html(snippet)


def _extract_year_month_bounds(month_url: str) -> tuple[str, str] | None:
    m = re.search(r"/(20\d{2})/(1[0-2]|0?[1-9])/?$", month_url.strip())
    if not m:
        return None
    year, month = int(m.group(1)), int(m.group(2))
    start = f"{year:04d}-{month:02d}-01T00:00:00"
    end = f"{year + 1:04d}-01-01T00:00:00" if month == 12 else f"{year:04d}-{month + 1:02d}-01T00:00:00"
    return start, end


def fetch_latest_post() -> tuple[str, str]:
    headers = {
        "User-Agent": "FeedFetcher-Google; (+http://www.google.com/feedfetcher.html)",
        "Accept": "application/json,application/atom+xml,text/html;q=0.9,*/*;q=0.8",
    }
    target_slug = MONTH_URL.rstrip("/").replace("http://", "https://")
    # Strict Market Profile roadmap check (prevents matching macro-only Outlook posts)
    roadmap_re = re.compile(r"\b(?:YVAH|YPOC|YVAL|YHOD|YLOD|/ES\s*Plan)\b", re.IGNORECASE)

    # 1. Primary: Direct fetch of MONTH_URL
    try:
        print(f"Fetching configured MONTH_URL: {MONTH_URL}")
        resp = requests.get(MONTH_URL, headers=headers, timeout=15)
        print(f"MONTH_URL status: {resp.status_code}, bytes: {len(resp.text)}")
        if resp.status_code == 200:
            clean_text = _extract_top_of_page(resp.text)
            if roadmap_re.search(clean_text):
                print(f"Using MONTH_URL top post (preview: {clean_text[:220]!r})")
                return f"Vern Update ({MONTH_URL})", clean_text
    except Exception as err:
        print(f"Direct MONTH_URL fetch skipped: {err}")

    # 2. Fallback: Blogger JSON Feeds (newest published first)
    feed_urls = []
    bounds = _extract_year_month_bounds(MONTH_URL)
    if bounds:
        p_min, p_max = bounds
        feed_urls.append(
            f"https://verniman.blogspot.com/feeds/posts/default?alt=json&published-min={p_min}&published-max={p_max}&orderby=published&max-results=50"
        )
    feed_urls.extend([
        "https://verniman.blogspot.com/feeds/posts/default?alt=json&orderby=published&max-results=50",
        "https://verniman.blogspot.com/feeds/pages/default?alt=json&orderby=updated&max-results=50",
    ])

    for feed_url in feed_urls:
        try:
            print(f"Querying Blogger JSON feed: {feed_url}")
            f_resp = requests.get(feed_url, headers=headers, timeout=15)
            print(f"Feed status: {f_resp.status_code}")
            if f_resp.status_code != 200:
                continue

            data = f_resp.json()
            entries = data.get("feed", {}).get("entry", [])
            print(f"Entries returned: {len(entries)}")

            for entry in entries:
                title = entry.get("title", {}).get("$t", "").strip() or f"Vern ({target_slug})"
                raw_html = (
                    entry.get("content", {}).get("$t")
                    or entry.get("summary", {}).get("$t")
                    or ""
                )
                clean_text = _clean_html(raw_html)
                has_roadmap = bool(roadmap_re.search(clean_text))
                print(f"  Entry: title={title!r}, len={len(clean_text)}, has_roadmap={has_roadmap}")

                if has_roadmap:
                    print(f"Selected roadmap entry: {title}")
                    return title, clean_text
        except Exception as err:
            print(f"Feed query error: {err}")

    raise RuntimeError(f"No Market Profile roadmap found yet in {MONTH_URL} or Blogger feeds.")


def _extract_latest_session_chunk(full_text: str) -> str:
    anchors = list(
        re.finditer(
            r"(?:ES[HMUZ]\d{2}\s*\([^)]+\)|/ES\s*Plan:|(?:YVAH|VAH|YPOC|YVAL)\s*:?\s*\d{4})",
            full_text,
            re.IGNORECASE,
        )
    )
    if not anchors:
        return full_text[:8000]

    first = anchors[0]
    start = max(0, first.start() - 600)
    if len(anchors) > 1:
        second = anchors[1]
        # Only cut at the second anchor if it's genuinely a separate day's block (>400 chars away)
        if second.start() - first.start() > 400:
            next_start = max(first.end(), second.start() - 600)
            nl_end = full_text.find("\n", next_start, second.start())
            end = nl_end if nl_end != -1 else next_start
        else:
            end = min(len(full_text), start + 8000)
    else:
        end = min(len(full_text), start + 8000)
    return full_text[start:end].strip()


def _extract_targets_from_scenario(text: str) -> list[str]:
    m = re.search(r"\b(?:buy|sell)\s+towards\s+([^.]+)", text, re.IGNORECASE)
    target_clause = m.group(1) if m else text
    pairs = re.findall(
        r"\b([A-Za-z][A-Za-z0-9-]{1,10})\s+(\d{4}(?:\.\d+)?(?:\s*-\s*\d{4}(?:\.\d+)?)?)",
        target_clause,
    )
    nodes = []
    for lbl, val in pairs:
        if lbl.lower() in {"above", "below", "with", "both", "and", "towards", "if"}:
            continue
        clean_node = f"{lbl} {val.replace(' ', '')}"
        if clean_node not in nodes:
            nodes.append(clean_node)
    return nodes[:3]


def parse_post_to_roadmap(title: str, post_text: str) -> RoadmapData:
    chunk = _extract_latest_session_chunk(post_text)
    now_pst = datetime.datetime.now(PST)
    dt = now_pst.date()

    m1 = re.search(r"\b(1[0-2]|0?[1-9])/(3[01]|[12]\d|0?[1-9])(?:/(20\d{2}))?\b", chunk[:450])
    if m1:
        month, day = int(m1.group(1)), int(m1.group(2))
        year = int(m1.group(3)) if m1.group(3) and int(m1.group(3)) >= 2024 else dt.year
        try:
            dt = datetime.date(year, month, day)
        except ValueError:
            pass

    def grab(pattern: str, default: str = "N/A") -> str:
        m = re.search(pattern, chunk, re.IGNORECASE)
        return m.group(1).strip() if m else default

    contract = grab(r"\b(ES[HMUZ]\d{2})\b", "ESH27")
    yvah = grab(r"\b(?:YVAH|VAH|YVHA|YAVH)\s*:?\s*([0-9]+(?:\.[0-9]+)?)")
    ypoc = grab(r"\b(?:YPOC|POC)\s*:?\s*([0-9]+(?:\.[0-9]+)?)")
    yval = grab(r"\b(?:YVAL|VAL)\s*:?\s*([0-9]+(?:\.[0-9]+)?)")
    gap = grab(r"\bGAP\s*:?\s*([0-9]+(?:\.[0-9]+)?)")
    ivr = grab(r"\bIVR\s*:?\s*([0-9]+(?:\.[0-9]+)?)")
    yhod = grab(r"\bYHOD\s*:?\s*([0-9]+(?:\.[0-9]+)?)")
    ylod = grab(r"\bYLOD\s*:?\s*([0-9]+(?:\.[0-9]+)?)")
    onh = grab(r"\bONH\s*:?\s*([0-9]+(?:\.[0-9]+)?)")
    onl = grab(r"\bONL\s*:?\s*([0-9]+(?:\.[0-9]+)?)")
    pbt = grab(r"\bPBT\s*:?\s*([0-9]+(?:\.[0-9]+)?)")

    on_range = "N/A"
    try:
        if onh != "N/A" and onl != "N/A":
            diff = round(float(onh) - float(onl), 2)
            on_range = f"{int(diff) if diff.is_integer() else diff} pts"
    except ValueError:
        pass

    # Extract ONLY the /ES Plan: paragraph up to "A) If market"
    m_plan = re.search(
        r"(/ES\s*Plan\s*:.*?)(?=\s*A\)\s*If\s+market)",
        chunk,
        re.IGNORECASE | re.DOTALL,
    )
    if m_plan:
        plan_intro = " ".join(m_plan.group(1).split())
    else:
        # Fallback: search the full post_text in case chunk started after /ES Plan:
        m_plan_full = re.search(
            r"(/ES\s*Plan\s*:.*?)(?=\s*A\)\s*If\s+market)",
            post_text,
            re.IGNORECASE | re.DOTALL,
        )
        plan_intro = " ".join(m_plan_full.group(1).split()) if m_plan_full else ""

    scen_a_m = re.search(r"(A\)\s*If.*?)(?=\bB\)\s*If)", chunk, re.IGNORECASE | re.DOTALL)
    scenario_a_text = (
        re.sub(r"\s+", " ", scen_a_m.group(1)).strip()
        if scen_a_m
        else f"A) Acceptance above YPOC {ypoc} targets {yvah} and {yhod}."
    )

    scen_b_m = re.search(
        r"(B\)\s*If.*?)(?=\b(?:Notes?\s*:|Market Movers|Outlook\s+\d{1,2}/\d{1,2}|ES[HMUZ]\d{2}\s*\(|$))",
        chunk,
        re.IGNORECASE | re.DOTALL,
    )
    scenario_b_text = (
        re.sub(r"\s+", " ", scen_b_m.group(1)).strip()
        if scen_b_m
        else f"B) Rejection below YPOC {ypoc} targets {yval} and {ylod}."
    )

    note_m = re.search(
        r"\b(Notes?\s*:.*?)(?=\b(?:Market Movers|Outlook\s+\d{1,2}/\d{1,2}|ES[HMUZ]\d{2}\s*\(|$))",
        chunk,
        re.IGNORECASE | re.DOTALL,
    )
    session_note = re.sub(r"\s+", " ", note_m.group(1)).strip() if note_m else ""

    piv_m = re.search(
        r"\b(?:above|below)\s+([A-Za-z][A-Za-z0-9-]{1,10})\s+(\d{4}(?:\.\d+)?)",
        scenario_a_text + " " + scenario_b_text,
        re.IGNORECASE,
    )
    if piv_m:
        pivot_full = f"{piv_m.group(1)} {piv_m.group(2)}"
        pivot_value = piv_m.group(2)
    else:
        pivot_value = ypoc if ypoc != "N/A" else gap
        pivot_full = f"YPOC {pivot_value}"

    a_nodes = _extract_targets_from_scenario(scenario_a_text)
    if not a_nodes:
        a_nodes = [f"{lbl} {val}" for lbl, val in [("ONH", onh), ("YVAH", yvah), ("YHOD", yhod)] if val != "N/A"]

    b_nodes = _extract_targets_from_scenario(scenario_b_text)
    if not b_nodes:
        b_nodes = [f"{lbl} {val}" for lbl, val in [("ONL", onl), ("YVAL", yval), ("YLOD", ylod)] if val != "N/A"]

    combined_notes = (plan_intro + " " + scenario_b_text + " " + session_note).lower()
    if "100% bearish" in combined_notes or "overnight looks bearish" in combined_notes:
        on_short = "BEARISH"
    elif "100% bullish" in combined_notes or "overnight looks bullish" in combined_notes:
        on_short = "BULLISH"
    elif "balanced" in combined_notes:
        on_short = "BALANCED"
    else:
        on_short = "ACTIVE"

    return RoadmapData(
        date_iso=dt.isoformat(),
        date_display=dt.strftime("%a %b %d, %Y"),
        date_short=dt.strftime("%b %d, %Y").upper(),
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
            f"Source: {title}",
        ],
        plan_intro=plan_intro,
        scenario_a_text=scenario_a_text,
        scenario_b_text=scenario_b_text,
        session_note=session_note,
        scenario_a_nodes=(a_nodes + ["", "", ""])[:3],
        scenario_b_nodes=(b_nodes + ["", "", ""])[:3],
        sidebar_notes=[f"Pivot: {pivot_full}", f"GAP: {gap} | IVR: {ivr}", "Automated 6:25 AM PST"],
    )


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


def _render_target_node(cx: int, cy: int, label: str, fill: str, stroke: str) -> str:
    if not label or not label.strip():
        return ""
    e_lbl = html.escape(label.strip())
    return (
        f'<circle cx="{cx}" cy="{cy}" r="5.5" fill="{fill}" stroke="{stroke}" stroke-width="2"/>'
        f'<text x="{cx + 12}" y="{cy + 4}" fill="{stroke}" font-size="12.5" font-weight="700">{e_lbl}</text>'
    )


def render_roadmap_html(d: RoadmapData, archive_files: list[str]) -> str:
    a_nodes = (d.scenario_a_nodes + ["", "", ""])[:3]
    b_nodes = (d.scenario_b_nodes + ["", "", ""])[:3]
    s_notes = (d.sidebar_notes + ["", "", ""])[:3]
    macro_block = "\n".join(f"  - {line}" for line in d.macro_bullets[:4])
    note_block = f"\n\n{wrap_line(d.session_note)}" if d.session_note.strip() else ""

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
{e(wrap_line(d.plan_intro))}

{e(wrap_line(d.scenario_a_text))}

{e(wrap_line(d.scenario_b_text))}{e(note_block)}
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
  <text x="38" y="180" fill="#cbd5e1" font-size="11.5">CONFIRMATION: Bullish CVD rising, VIX declining,</text>
  <text x="38" y="196" fill="#cbd5e1" font-size="11.5">holding above {e(d.pivot_full)}</text>

  <text x="38" y="452" fill="#f87171" font-size="15" font-weight="800">SCENARIO B:</text>
  <text x="38" y="472" fill="#fca5a5" font-size="14" font-weight="700">REJECTION BELOW PIVOT [&lt; {e(d.pivot_value)}]</text>
  <text x="38" y="490" fill="#cbd5e1" font-size="11.5">CONFIRMATION: Bearish CVD selling, VIX spiking,</text>
  <text x="38" y="506" fill="#cbd5e1" font-size="11.5">failure below {e(d.pivot_full)}</text>

  <text x="155" y="276" text-anchor="middle" fill="#facc15" font-size="11" font-weight="700" letter-spacing="0.5">CRITICAL DECISION ZONE</text>
  <rect x="78" y="284" width="154" height="72" rx="6" fill="#1c2127" stroke="#eab308" stroke-width="1.8"/>
  <text x="155" y="303" text-anchor="middle" fill="#fde047" font-size="11" font-weight="700">CRITICAL PIVOT:</text>
  <text x="155" y="320" text-anchor="middle" fill="#ffffff" font-size="12.5" font-weight="800">{e(d.pivot_full)}</text>
  <text x="155" y="343" text-anchor="middle" fill="#cbd5e1" font-size="11">GAP: {e(d.gap)} | IVR: {e(d.ivr)}</text>

  <path d="M 232 312 C 260 312, 268 268, 308 262 C 348 256, 368 214, 405 194"
        fill="none" stroke="#4ade80" stroke-width="3.2" marker-end="url(#arrowGreen)"/>
  {_render_target_node(275, 292, a_nodes[0], "#162825", "#4ade80")}
  {_render_target_node(340, 240, a_nodes[1], "#162825", "#4ade80")}
  {_render_target_node(410, 191, a_nodes[2], "#162825", "#4ade80")}
  <rect x="462" y="218" width="132" height="36" rx="4" fill="#132a22" stroke="#22c55e"/>
  <text x="470" y="233" fill="#86efac" font-size="10.5" font-weight="700">BUY toward magnets</text>
  <text x="470" y="247" fill="#cbd5e1" font-size="10">&amp; value expansion</text>

  <path d="M 232 328 C 260 328, 268 376, 308 384 C 348 392, 368 430, 405 448"
        fill="none" stroke="#f87171" stroke-width="3.2" marker-end="url(#arrowRed)"/>
  {_render_target_node(275, 362, b_nodes[0], "#2a161b", "#f87171")}
  {_render_target_node(340, 406, b_nodes[1], "#2a161b", "#f87171")}
  {_render_target_node(410, 450, b_nodes[2], "#2a161b", "#f87171")}
  <rect x="462" y="392" width="132" height="36" rx="4" fill="#2b1418" stroke="#ef4444"/>
  <text x="470" y="407" fill="#fca5a5" font-size="10.5" font-weight="700">SELL toward magnets</text>
  <text x="470" y="421" fill="#cbd5e1" font-size="10">&amp; downside extension</text>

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


def render_archive_index(archive_files: list[str], latest_date_iso: str) -> str:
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

        is_latest = fn == f"Vern_{latest_date_iso}.html"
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
      <a class="btn" href="Vern_{e(latest_date_iso)}.html">Open Latest ({e(latest_date_iso)}) &rarr;</a>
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
    output_dir = "Vern"
    os.makedirs(output_dir, exist_ok=True)

    title, post_text = fetch_latest_post()
    data = parse_post_to_roadmap(title, post_text)

    # Fallback: if the chunk slice missed the levels, parse the top 8,000 chars of the post directly
    if data.yvah == "N/A" and data.ypoc == "N/A" and data.yval == "N/A" and data.yhod == "N/A":
        print("First slice had no Market Profile levels; retrying on top 8,000 chars of post...")
        data = parse_post_to_roadmap(title, post_text[:8000])

    # Guard: Never write an empty N/A roadmap if Vern only posted a macro Outlook without levels
    if data.yvah == "N/A" and data.ypoc == "N/A" and data.yval == "N/A" and data.yhod == "N/A":
        print(f"Skipping {data.date_iso}: top post ('{title}') has no Market Profile levels yet.")
        print(f"Debug preview:\n{post_text[:600]}")
        return

    all_files = {
        f for f in os.listdir(output_dir) if f.startswith("Vern_") and f.endswith(".html")
    }
    target_filename = f"Vern_{data.date_iso}.html"
    all_files.add(target_filename)
    sorted_files = sorted(all_files, reverse=True)

    out_path = os.path.join(output_dir, target_filename)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(render_roadmap_html(data, sorted_files))
    print(f"Wrote {out_path} (Pivot={data.pivot_full} | A={data.scenario_a_nodes} | B={data.scenario_b_nodes})")

    latest_date = sorted_files[0].replace("Vern_", "").replace(".html", "")
    index_path = os.path.join(output_dir, "index.html")
    with open(index_path, "w", encoding="utf-8") as f:
        f.write(render_archive_index(sorted_files, latest_date))
    print(f"Updated {index_path} with {len(sorted_files)} file(s).")


if __name__ == "__main__":
    main()
