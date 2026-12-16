"""
Poll Watch scraper. GitHub Actions runs this every 15 minutes.

It reads public poll tables (Wikipedia, RealClearPolling, PollCheck), keeps polls
from the last MAX_AGE_DAYS days, adds any it hasn't seen to data/polls.json and
data/results.json, collects fresh poll headlines from Google News into
data/news.json (marked unverified), and writes data/status.json.

Every source is optional: if a site blocks the request or changes its layout,
that source is skipped and the error is shown on the site's Data tab.
"""
import datetime as dt
import io
import json
import math
import re
import sys
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd
import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
DATA = ROOT
MAX_AGE_DAYS = 120
UA = "PollWatchBot/1.0 (student project; https://github.com) python-requests"
TODAY = dt.date.today()

NOT_STATED = "Not stated in source"
POP = {"RV": "Registered voters", "LV": "Likely voters", "A": "Adults", "V": "Voters", "AC": "Adult citizens"}

# ---------------------------------------------------------------- sources
WIKI = "https://en.wikipedia.org/api/rest_v1/page/html/"
SOURCES = [
    {"name": "Wikipedia: Trump approval", "kind": "wiki", "page": "Opinion_polling_on_the_second_Donald_Trump_administration",
     "topic": "approval", "question": "Trump job approval", "options": {"Approve": ["approve"], "Disapprove": ["disapprove"]}},
    {"name": "RealClearPolling: Trump approval", "kind": "rcp", "url": "https://www.realclearpolling.com/polls/approval/donald-trump/approval-rating",
     "topic": "approval", "question": "Trump job approval", "options": {"Approve": ["approve"], "Disapprove": ["disapprove"]}},
    {"name": "RealClearPolling: direction of country", "kind": "rcp", "url": "https://www.realclearpolling.com/polls/state-of-the-union/direction-of-country",
     "topic": "direction", "question": "Direction of the country", "options": {"Right direction": ["right"], "Wrong track": ["wrong"]}},
    {"name": "Wikipedia: 2028 Republican primary", "kind": "wiki", "page": "Nationwide_opinion_polling_for_the_2028_Republican_Party_presidential_primaries",
     "topic": "gop2028", "question": "2028 Republican primary (named candidates)",
     "candidates": ["Vance", "Rubio", "DeSantis", "Trump Jr.", "Haley", "Cruz", "Gabbard", "Kennedy", "Ramaswamy", "Youngkin", "Hawley", "Massie", "Undecided"]},
    {"name": "Wikipedia: 2028 Democratic primary", "kind": "wiki", "page": "Nationwide_opinion_polling_for_the_2028_Democratic_Party_presidential_primaries",
     "topic": "dem2028", "question": "2028 Democratic primary (named candidates)",
     "candidates": ["Harris", "Newsom", "Ocasio-Cortez", "Buttigieg", "Ossoff", "Shapiro", "Pritzker", "Beshear", "Whitmer", "Kelly", "Booker", "Moore", "Walz", "Khanna", "Undecided"]},
    {"name": "PollCheck: 2028 generic ballot", "kind": "html", "url": "https://www.pollcheck.com/generic-ballot-2028/",
     "topic": "generic2028", "question": "2028 generic presidential ballot", "options": {"Democrat": ["dem"], "Republican": ["rep"]}},
]
NEWS_QUERIES = ["new poll Americans", "poll finds voters", "national survey finds"]

ALIASES = {
    "emerson": "Emerson College", "emersoncollege": "Emerson College", "washingtonpost": "Washington Post–Ipsos",
    "washingtonpostipsos": "Washington Post–Ipsos", "harvardharris": "Harvard CAPS/Harris", "harvardcapsharris": "Harvard CAPS/Harris",
    "nprpbsmarist": "NPR/PBS News/Marist", "nprpbsnewsmarist": "NPR/PBS News/Marist", "marist": "NPR/PBS News/Marist",
    "atlasintel": "AtlasIntel", "apnorc": "AP-NORC", "reutersipsos": "Reuters/Ipsos", "ipsos": "Reuters/Ipsos",
    "economistyougov": "Economist/YouGov", "yougoveconomist": "Economist/YouGov", "theeconomistyougov": "Economist/YouGov",
    "nytimessiena": "New York Times/Siena", "newyorktimessiena": "New York Times/Siena", "nytsiena": "New York Times/Siena",
    "quinnipiac": "Quinnipiac", "quinnipiacuniversity": "Quinnipiac", "morningconsult": "Morning Consult",
    "rasmussen": "Rasmussen Reports", "rasmussenreports": "Rasmussen Reports", "iitipp": "I&I/TIPP", "tippinsights": "I&I/TIPP",
}
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


# ---------------------------------------------------------------- helpers
def norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def canon_pollster(s):
    s = clean(s)
    return ALIASES.get(norm(s), s)


def clean(s):
    s = re.sub(r"\[[^\]]*\]", "", str(s))           # footnote marks like [12]
    s = re.sub(r"[*†‡\u200b]+", "", s)
    return re.sub(r"\s+", " ", s).strip()


def pct(v):
    v = clean(v)
    m = re.search(r"-?\d+(?:\.\d+)?", v.replace(",", ""))
    if not m or v in ("–", "-", "—", ""):
        return None
    x = float(m.group())
    return x if 0 <= x <= 100 else None


def fix_year(d):
    """A date without a year that lands in the future belongs to last year."""
    return d.replace(year=d.year - 1) if d > TODAY + dt.timedelta(days=2) else d


def parse_dates(text):
    """Returns (start, end) as dates from strings like 'Dec 11–14, 2026', 'Nov 30 – Dec 1, 2026', '12/11 - 12/14'."""
    t = clean(text).replace("–", "-").replace("—", "-").replace("Sept", "Sep")
    m = re.findall(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", t)
    if m:
        def mk(mm, dd, yy):
            y = int(yy) + (2000 if yy and len(yy) == 2 else 0) if yy else TODAY.year
            return fix_year(dt.date(y, int(mm), int(dd))) if not yy else dt.date(y, int(mm), int(dd))
        s = mk(*m[0]); e = mk(*m[-1])
        return s, e
    yr = re.search(r"(20\d\d)", t)
    year = int(yr.group(1)) if yr else None
    toks = re.findall(r"([A-Za-z]{3,})\.?\s*(\d{1,2})|(?<![\d/])(\d{1,2})(?![\d/])", t)
    parts, cur_month = [], None
    for mon, day, lone in toks:
        if mon and mon[:3].lower() in MONTHS:
            cur_month = MONTHS[mon[:3].lower()]
            parts.append((cur_month, int(day)))
        elif lone and cur_month and not (year and lone == str(year)[2:]):
            parts.append((cur_month, int(lone)))
    if not parts:
        return None, None
    y = year or TODAY.year
    (sm, sd), (em, ed) = parts[0], parts[-1]
    try:
        end = dt.date(y, em, ed)
        start = dt.date(y if sm <= em else y - 1, sm, sd)
    except ValueError:
        return None, None
    if not year:
        end = fix_year(end); start = fix_year(start)
    return start, end


def parse_sample(text):
    t = clean(text)
    n = re.search(r"\d[\d,]*", t)
    pop = None
    for k in ["LV", "RV", "AC", "A", "V"]:
        if re.search(r"(\(|\b)" + k + r"(\)|\b)", t):
            pop = POP[k]; break
    return (int(n.group().replace(",", "")) if n else None), pop


def fetch(url):
    r = requests.get(url, headers={"User-Agent": UA, "Accept": "text/html,application/json"}, timeout=30)
    r.raise_for_status()
    return r.text


def flat_cols(df):
    cols = []
    for c in df.columns:
        parts = c if isinstance(c, tuple) else (c,)
        txt = " ".join(dict.fromkeys(clean(p[0] if isinstance(p, tuple) else p) for p in parts if "Unnamed" not in str(p)))
        cols.append(txt)
    df.columns = cols
    return df


def cell(v):
    """read_html(extract_links='body') gives (text, link) tuples."""
    if isinstance(v, tuple):
        return clean(v[0]), v[1]
    return clean(v), None


def find_col(cols, *keys, exclude=()):
    for i, c in enumerate(cols):
        lc = c.lower()
        if any(k in lc for k in keys) and not any(x in lc for x in exclude):
            return i
    return None


def cite_map(html, base):
    soup = BeautifulSoup(html, "lxml")
    out = {}
    for li in soup.select("li[id^=cite_note]"):
        a = li.select_one('a.external, a[rel~="mw:ExtLink"]')
        if a and a.get("href", "").startswith("http"):
            out["#" + li["id"]] = a["href"]
    return out


# ---------------------------------------------------------------- table parsing
def promote_cites(html):
    """Wikipedia puts each poll's link in a footnote. Put that external link first in its cell so it is kept."""
    cites = cite_map(html, None)
    soup = BeautifulSoup(html, "lxml")
    for td in soup.find_all(["td", "th"]):
        for a in td.select('a[href^="#cite_note"]'):
            url = cites.get(a["href"])
            if url:
                new = soup.new_tag("a", href=url)
                new.string = "\u200b"
                td.insert(0, new)
                break
    return str(soup)


def rows_from_tables(html, src, base_url):
    html = promote_cites(html)
    tables = pd.read_html(io.StringIO(html), extract_links="body")
    found = []
    for df in tables:
        df = flat_cols(df)
        cols = list(df.columns)
        ip = find_col(cols, "poll", "source", "firm")
        idt = find_col(cols, "date", "administered", "fieldwork")
        if ip is None or idt is None or find_col(cols, "issue", "topic", "subject") is not None:
            continue
        isz = find_col(cols, "sample", "size")
        imoe = find_col(cols, "margin", "moe", "error")
        opt_cols = {}
        if "candidates" in src:
            for i, c in enumerate(cols):
                for cand in src["candidates"]:
                    if cand.lower() in c.lower():
                        opt_cols["Donald Trump Jr." if cand == "Trump Jr." else cand] = i
                        break
        else:
            for opt, keys in src["options"].items():
                i = find_col(cols, *keys, exclude=("net", "spread", "lead", "margin", "strongly", "somewhat"))
                if i is not None:
                    opt_cols[opt] = i
        if len(opt_cols) < 2:
            continue
        for _, row in df.iterrows():
            vals = list(row)
            pollster, plink = cell(vals[ip])
            dtext, _ = cell(vals[idt])
            if not pollster or "average" in pollster.lower() or pollster.lower() in ("poll", "pollster"):
                continue
            start, end = parse_dates(dtext)
            if not end or (TODAY - end).days > MAX_AGE_DAYS or end > TODAY + dt.timedelta(days=2):
                continue
            n, pop = (None, None)
            if isz is not None:
                n, pop = parse_sample(cell(vals[isz])[0])
            if pop is None:
                n2, pop = parse_sample(pollster)
            moe = cell(vals[imoe])[0] if imoe is not None else NOT_STATED
            link = None
            for v in vals:
                _, l = cell(v)
                if l and l.startswith("http") and "wikipedia.org" not in l:
                    link = l; break
            res = {}
            for opt, i in opt_cols.items():
                v = pct(cell(vals[i])[0])
                if v is not None:
                    res[opt] = v
            if len(res) < 2:
                continue
            found.append(dict(pollster=canon_pollster(re.sub(r"\(.*?\)", "", pollster)), start=start, end=end, n=n,
                              population=pop or NOT_STATED, moe=moe or NOT_STATED, url=link or base_url, results=res))
        if found:
            break  # only the first matching table on a page: later tables are often issues or subgroups
    return found


def scrape_source(src):
    if src["kind"] == "wiki":
        url = WIKI + src["page"]
        html = fetch(url)
        return rows_from_tables(html, src, "https://en.wikipedia.org/wiki/" + src["page"]), "Wikipedia"
    html = fetch(src["url"])
    name = "RealClearPolling" if src["kind"] == "rcp" else "PollCheck"
    return rows_from_tables(html, src, src["url"]), name


# ---------------------------------------------------------------- news
def scrape_news():
    items, seen = [], set()
    for q in NEWS_QUERIES:
        url = "https://news.google.com/rss/search?q=" + requests.utils.quote(q + " when:2d") + "&hl=en-US&gl=US&ceid=US:en"
        try:
            root = ET.fromstring(fetch(url))
        except Exception:
            continue
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            link = (it.findtext("link") or "").strip()
            if not title or title in seen or "poll" not in title.lower():
                continue
            seen.add(title)
            src = it.find("source")
            items.append({"title": title, "link": link, "source": src.text if src is not None else "",
                          "published": it.findtext("pubDate") or ""})
    return items[:60]


# ---------------------------------------------------------------- merge
def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:24]


def main():
    polls = json.loads((DATA / "polls.json").read_text())
    results = json.loads((DATA / "results.json").read_text())
    by_key = {(norm(p["pollster"]), p["end"]): p for p in polls}
    have = {r["key"] for r in results}
    topics_of = {}
    for r in results:
        topics_of.setdefault(r["poll_id"], set()).add(r["topic"])
    status, new_count = [], 0
    for src in SOURCES:
        entry = {"name": src["name"], "ok": False, "rows": 0, "new_polls": 0, "new_results": 0, "error": ""}
        try:
            rows, src_name = scrape_source(src)
            entry["rows"] = len(rows); entry["ok"] = True
            for r in rows:
                end = r["end"].isoformat(); start = r["start"].isoformat() if r["start"] else None
                key = (norm(r["pollster"]), end)
                p = by_key.get(key)
                if p is None:
                    pid = slug(r["pollster"]) + "-" + (start or end)
                    while any(x["id"] == pid for x in polls):
                        pid += "x"
                    p = dict(id=pid, pollster=r["pollster"], sponsor=NOT_STATED, start=start, end=end, n=r["n"], population=r["population"],
                             mode=NOT_STATED, weighting=NOT_STATED, moe=r["moe"] if r["moe"] else NOT_STATED,
                             notes=f"Added automatically from the {src_name} table; see the pollster's release for full methods.",
                             source=src_name, url=r["url"], tier="table", added=dt.datetime.utcnow().isoformat(timespec="seconds") + "Z")
                    polls.append(p); by_key[key] = p
                    entry["new_polls"] += 1; new_count += 1
                if src["topic"] in topics_of.get(p["id"], set()):
                    continue
                for opt, v in r["results"].items():
                    k = f'{p["id"]}|{src["topic"]}|{src["question"]}|{opt}|All'
                    if k not in have:
                        have.add(k)
                        results.append(dict(key=k, poll_id=p["id"], topic=src["topic"], question=src["question"], option=opt, group="All", pct=v))
                        entry["new_results"] += 1
                topics_of.setdefault(p["id"], set()).add(src["topic"])
        except Exception as e:
            entry["error"] = (type(e).__name__ + ": " + str(e))[:300]
            traceback.print_exc()
        status.append(entry)
        print(entry)
    news_ok = True
    try:
        news = scrape_news()
    except Exception as e:
        news, news_ok = [], False
    if news or news_ok:
        (DATA / "news.json").write_text(json.dumps(news, indent=1))
    status.append({"name": "Google News headlines", "ok": news_ok, "rows": len(news), "new_polls": 0, "new_results": 0, "error": ""})
    now = dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"
    old = {}
    try:
        old = json.loads((DATA / "status.json").read_text())
    except Exception:
        pass
    (DATA / "polls.json").write_text(json.dumps(polls, indent=1))
    (DATA / "results.json").write_text(json.dumps(results, indent=1))
    (DATA / "status.json").write_text(json.dumps({"checked_at": now, "last_new_at": now if new_count else old.get("last_new_at"),
                                                   "total_polls": len(polls), "sources": status}, indent=1))
    print(f"done: {new_count} new polls, {len(polls)} total")


if __name__ == "__main__":
    main()
