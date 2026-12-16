import datetime
import html
import os
import re
import time
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
import requests
from google import genai
from pydantic import BaseModel

ATOM_FEED_URL = "https://verniman.blogspot.com/feeds/posts/default?orderby=published&max-results=5"
SITEMAP_URL = "https://verniman.blogspot.com/sitemap.xml"
MOBILE_BLOG_URL = "https://verniman.blogspot.com/?m=1"
PST = ZoneInfo("America/Los_Angeles")


class RoadmapData(BaseModel):
    date_iso: str                 # e.g. "2026-12-15"
    date_display: str             # e.g. "Tue Dec 15, 2026"
    date_short: str               # e.g. "DEC 15, 2026"
    contract: str                 # e.g. "ESH27"
    contract_note: str            # e.g. "Mar 2027 volume > ESZ26 Dec 2026"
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
    scenario_a_nodes: list[str]   # Exactly 3 short target labels, e.g. ["ONH 7126", "YVAH 7157", "YHOD 7200"]
    scenario_b_nodes: list[str]   # Exactly 3 short target labels, e.g. ["ONL 7059", "YLOD 7040", "PBT 6964"]
    sidebar_notes: list[str]      # 3 short lines for bottom-right card


def _clean_html(raw: str) -> str:
    txt = re.sub(r"<[^>]{1,500}>", " ", raw)
    return html.unescape(re.sub(r"\s+", " ", txt)).strip()


def fetch_latest_post() -> tuple[str, str]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
    }
    ns = {"atom": "http://www.w3.org/2005/Atom"}

    # 1. Try Atom feed ordered by publish date
    try:
        resp = requests.get(ATOM_FEED_URL, headers=headers, timeout=10)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        for entry in root.findall("atom:entry", ns):
            t_el = entry.find("atom:title", ns)
            c_el = entry.find("atom:content", ns) or entry.find("atom:summary", ns)
            title = (t_el.text or "").strip() if t_el is not None else "Vern Morning Roadmap"
            clean_text = _clean_html((c_el.text or "") if c_el is not None else "")
            if "YVAH" in clean_text or "/ES Plan" in clean_text:
                print(f"Matched Atom post -> Title: {title} ({len(clean_text)} chars)")
                print(f"Preview: {clean_text[:300]}")
                return title, clean_text[:8000]
    except Exception as err:
        print(f"Atom feed skipped: {err}")

    # 2. Fetch latest individual post URL from sitemap.xml (individual post pages are static HTML)
    try:
        sm_resp = requests.get(SITEMAP_URL, headers=headers, timeout=10)
        sm_resp.raise_for_status()
        post_urls = re.findall(r"<loc>(https?://verniman\.blogspot\.com/\d{4}/\d{2}/[^<]+\.html)</loc>", sm_resp.text)
        print(f"Sitemap found {len(post_urls)} post URLs; latest: {post_urls[:2]}")
        for post_url in post_urls[:3]:
            p_resp = requests.get(post_url, headers=headers, timeout=10)
            p_resp.raise_for_status()
            page_html = p_resp.text
            idx = page_html.find("YVAH")
            if idx == -1:
                idx = page_html.find("/ES Plan")
            if idx != -1:
                title_m = re.search(r"<title>(.*?)</title>", page_html, re.IGNORECASE | re.DOTALL)
                title = _clean_html(title_m.group(1)) if title_m else post_url
                clean_text = _clean_html(page_html[max(0, idx - 1500) : idx + 8000])
                print(f"Matched Sitemap post -> {post_url} ({len(clean_text)} chars)")
                print(f"Preview: {clean_text[:300]}")
                return title, clean_text[:8000]
    except Exception as err:
        print(f"Sitemap fetch skipped: {err}")

    # 3. Fallback: Mobile blog HTML (?m=1)
    m_resp = requests.get(MOBILE_BLOG_URL, headers=headers, timeout=10)
    m_resp.raise_for_status()
    m_html = m_resp.text
    idx = m_html.find("YVAH")
    if idx == -1:
        idx = m_html.find("/ES Plan")
    if idx != -1:
        clean_text = _clean_html(m_html[max(0, idx - 1500) : idx + 8000])
        print(f"Matched Mobile HTML ({len(clean_text)} chars): {clean_text[:300]}")
        return "Vern Morning Roadmap", clean_text[:8000]

    raise RuntimeError("Could not find YVAH or /ES Plan in Atom feed, Sitemap, or Mobile HTML.")


def extract_roadmap(title: str, post_text: str) -> RoadmapData:
    today_pst = datetime.datetime.now(PST)
    client = genai.Client(http_options={"timeout": 30000})

    prompt = f"""
    Extract the Market Profile levels, macro context, and Scenarios A & B from this futures blog post.
    If a specific numeric field is missing in the post, use "N/A".
    Default date if not explicit in post: {today_pst.strftime('%Y-%m-%d')} ({today_pst.strftime('%a %b %d, %Y')}).
    Ensure scenario_a_nodes and scenario_b_nodes each contain up to 3 concise target labels (pad with "" if fewer than 3).

    POST TITLE: {title}
    POST CONTENT:
    {post_text}
    """

    models_to_try = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite", "gemini-3-flash-preview"]
    last_err = None

    for model_name in models_to_try:
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config={
                        "response_mime_type": "application/json",
                        "response_schema": RoadmapData,
                    },
                )
                print(f"Parsed successfully using {model_name}")
                return RoadmapData.model_validate_json(response.text)
            except Exception as err:
                last_err = err
                print(f"{model_name} attempt {attempt + 1} failed: {err}")
                time.sleep(3)

    raise RuntimeError(f"All Gemini models failed: {last_err}")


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


def render_html(d: RoadmapData, archive_files: list[str], link_prefix: str = "Vern/") -> str:
    a_nodes = (d.scenario_a_nodes + ["", "", ""])[:3]
    b_nodes = (d.scenario_b_nodes + ["", "", ""])[:3]
    s_notes = (d.sidebar_notes + ["", "", ""])[:3]
    macro_block = "\n".join(f"  - {line}" for line in d.macro_bullets[:4])

    archive_links = " | ".join(
        f'<a href="{link_prefix}{fn}" style="color:#58a6ff;text-decoration:none;">{fn.replace(".html","")}</a>'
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
  h2 {{ margin-top: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #58a6ff; }}
  pre {{ white-space: pre-wrap; line-height: 1.5; font-size: 14px; margin: 0; }}
  .archive {{ margin-top: 16px; padding-top: 12px; border-top: 1px solid #30363d; font-size: 12px; color: #8b949e; }}
</style>
</head>
<body>
  <div class="box">
    <h2>Vern Morning Roadmap &mdash; {e(d.date_iso)}</h2>
    <pre>================================================================
  /{e(d.contract)} MORNING ROADMAP ({e(d.date_display)})
================================================================
  Contract Focus       : {e(d.contract)} ({e(d.contract_note)})
  Prior RTH High (YHOD): {e(d.yhod)}
  Prior RTH Low  (YLOD): {e(d.ylod)}
----------------------------------------------------------------
  Overnight High (ONH) : {e(d.onh)}
  Overnight Low  (ONL) : {e(d.onl)}  (ON Range : {e(d.on_range)})
  GAP Reference        : {e(d.gap)}
  Overnight Inventory  : {e(d.overnight_inventory)}
----------------------------------------------------------------
  Prior RTH VAH (YVAH) : {e(d.yvah)}
  Prior RTH POC (YPOC) : {e(d.ypoc)}  (Critical Pivot)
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
  <text x="38" y="162" fill="#86efac" font-size="14" font-weight="700">ACCEPTANCE ABOVE PIVOT [&gt; {e(d.ypoc)}]</text>
  <text x="38" y="180" fill="#cbd5e1" font-size="11.5">CONFIRMATION: Bullish CVD rising, VIX declining, holding above YPOC {e(d.ypoc)}</text>

  <text x="38" y="458" fill="#f87171" font-size="15" font-weight="800">SCENARIO B:</text>
  <text x="38" y="478" fill="#fca5a5" font-size="14" font-weight="700">REJECTION BELOW PIVOT [&lt; {e(d.ypoc)}]</text>
  <text x="38" y="496" fill="#cbd5e1" font-size="11.5">CONFIRMATION: Bearish CVD selling, VIX spiking, failure below YPOC {e(d.ypoc)}</text>

  <text x="155" y="276" text-anchor="middle" fill="#facc15" font-size="11" font-weight="700" letter-spacing="0.5">CRITICAL DECISION ZONE</text>
  <rect x="78" y="284" width="154" height="72" rx="6" fill="#1c2127" stroke="#eab308" stroke-width="1.8"/>
  <text x="155" y="303" text-anchor="middle" fill="#fde047" font-size="11" font-weight="700">CRITICAL PIVOT:</text>
  <text x="155" y="320" text-anchor="middle" fill="#ffffff" font-size="12.5" font-weight="800">YPOC {e(d.ypoc)}</text>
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

    <div class="archive">Recent Archive: {archive_links}</div>
  </div>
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
        f.write(render_html(roadmap, existing_archives, link_prefix=""))

    with open("index.html", "w", encoding="utf-8") as f:
        f.write(render_html(roadmap, existing_archives, link_prefix="Vern/"))

    print(f"Generated {dated_path} and updated index.html")


if __name__ == "__main__":
    main()
