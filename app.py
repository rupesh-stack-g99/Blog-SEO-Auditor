"""Blog SEO Auditor - Streamlit app.

Checks each blog post for:
  1. Author schema (JSON-LD)
  2. Author byline (visible)
  3. Table of contents
  4. Author page indexability
  5. Blog-to-service links
Each check returns Pass / Partial / Fail with a reason.
"""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import pandas as pd
import requests
import streamlit as st
from bs4 import BeautifulSoup

PASS, PARTIAL, FAIL = "Pass", "Partial", "Fail"
ICON = {PASS: "🟢 Pass", PARTIAL: "🟡 Partial", FAIL: "🔴 Fail"}
UA = "Mozilla/5.0 (compatible; BlogSEOAuditor/1.0)"
HEADERS = {"User-Agent": UA}
ARTICLE_TYPES = {"Article", "BlogPosting", "NewsArticle", "TechArticle"}
GENERIC_ANCHORS = {"click here", "here", "read more", "learn more", "more", "link", "this", "visit"}
CHECKS = ["Author schema", "Author byline", "Table of contents",
          "Author page indexability", "Blog-to-service links"]


# ---------------------------------------------------------------- fetching
def fetch(url, timeout=15):
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout, allow_redirects=True)
        return r
    except requests.RequestException:
        return None


@lru_cache(maxsize=256)
def robots_for(origin):
    rp = RobotFileParser()
    try:
        r = requests.get(origin + "/robots.txt", headers=HEADERS, timeout=10)
        rp.parse(r.text.splitlines() if r.status_code == 200 else [])
    except requests.RequestException:
        rp.parse([])
    return rp


def sitemap_urls(sitemap_url, limit=200, depth=0):
    r = fetch(sitemap_url)
    if not r or r.status_code != 200:
        return []
    soup = BeautifulSoup(r.content, "xml")
    locs = [l.text.strip() for l in soup.find_all("loc")]
    if soup.find("sitemapindex") and depth < 2:
        out = []
        for child in locs:
            out += sitemap_urls(child, limit, depth + 1)
            if len(out) >= limit:
                break
        return out[:limit]
    return locs[:limit]


# ---------------------------------------------------------------- helpers
def jsonld_nodes(soup):
    nodes = []

    def walk(x):
        if isinstance(x, list):
            for i in x:
                walk(i)
        elif isinstance(x, dict):
            nodes.append(x)
            if "@graph" in x:
                walk(x["@graph"])

    for s in soup.find_all("script", type="application/ld+json"):
        try:
            walk(json.loads(s.string or s.get_text()))
        except (json.JSONDecodeError, TypeError):
            continue
    return nodes


def as_list(x):
    return x if isinstance(x, list) else [x] if x else []


def has_type(node, types):
    return bool(set(as_list(node.get("@type"))) & types)


def schema_authors(nodes):
    by_id = {n["@id"]: n for n in nodes if "@id" in n}
    authors = []
    for n in nodes:
        if has_type(n, ARTICLE_TYPES):
            for a in as_list(n.get("author")):
                if isinstance(a, dict) and set(a) <= {"@id"} and a.get("@id") in by_id:
                    a = by_id[a["@id"]]
                authors.append(a)
    return authors


def main_scope(soup):
    return soup.find("article") or soup.find("main") or soup.body or soup


# ---------------------------------------------------------------- checks
def check_schema(nodes):
    if not any(has_type(n, ARTICLE_TYPES) for n in nodes):
        return FAIL, "No Article/BlogPosting JSON-LD found", None
    authors = schema_authors(nodes)
    if not authors:
        return FAIL, "Article schema has no author property", None
    a = authors[0]
    if isinstance(a, str):
        return PARTIAL, f"Author is a plain string ('{a}'), not a Person entity", None
    name, url = a.get("name"), a.get("url")
    same = a.get("sameAs")
    if not name:
        return PARTIAL, "Author entity has no name", url
    if not has_type(a, {"Person"}):
        return PARTIAL, f"Author '{name}' lacks @type Person", url
    missing = [k for k, v in (("url", url), ("sameAs", same)) if not v]
    if missing:
        return PARTIAL, f"Person '{name}' present; missing {', '.join(missing)}", url
    return PASS, f"Person '{name}' with url and sameAs", url


def check_byline(soup):
    scope = main_scope(soup)
    for el in scope.select('[rel~=author], [itemprop=author], [class*=author], [class*=byline]'):
        text = el.get_text(" ", strip=True)
        if 2 <= len(text) <= 80:
            a = el if el.name == "a" else el.find("a", href=True)
            href = a.get("href") if a else None
            if href:
                return PASS, f"Visible byline '{text}' linked to author page", href
            return PARTIAL, f"Visible byline '{text}' but not linked to an author page", None
    m = re.search(r"\bBy\s+[A-Z][\w.'-]+(?:\s+[A-Z][\w.'-]+)?", scope.get_text(" ", strip=True)[:2000])
    if m:
        return PARTIAL, f"Text byline '{m.group(0)}' found, no markup or link", None
    if soup.find("meta", attrs={"name": "author"}):
        return PARTIAL, "Only <meta name=author>; no visible byline", None
    return FAIL, "No author byline found", None


TOC_RE = re.compile(r"(^|[-_ ])toc($|[-_ ])|table-of-contents|ez-toc|contents", re.I)


def check_toc(soup):
    scope = main_scope(soup)
    ids = {t.get("id") for t in scope.find_all(True) if t.get("id")}
    for el in soup.find_all(True):
        marks = " ".join(as_list(el.get("class", []))) + " " + (el.get("id") or "")
        if TOC_RE.search(marks) or "contents" in (el.get("aria-label") or "").lower():
            links = [a["href"][1:] for a in el.find_all("a", href=True) if a["href"].startswith("#") and len(a["href"]) > 1]
            if len(links) >= 3:
                ok = sum(1 for l in links if l in ids)
                if ok == len(links):
                    return PASS, f"TOC with {len(links)} working anchor links"
                return PARTIAL, f"TOC found but {len(links) - ok}/{len(links)} anchors have no matching heading id"
    # fallback: a list near the top made of anchor links
    for lst in scope.find_all(["ul", "ol"])[:6]:
        links = [a["href"][1:] for a in lst.find_all("a", href=True) if a["href"].startswith("#")]
        if len(links) >= 3:
            return PARTIAL, "Anchor-link list found but not labelled as a table of contents"
    heads = len(scope.find_all(["h2", "h3"]))
    return FAIL, f"No table of contents ({heads} H2/H3 headings on page)"


def check_author_page(author_url, page_url):
    if not author_url:
        return FAIL, "No author page URL discovered (schema or byline)"
    url = urljoin(page_url, author_url)
    r = fetch(url)
    if r is None:
        return FAIL, f"Could not fetch {url}"
    problems = []
    if r.status_code != 200:
        return FAIL, f"{url} returned HTTP {r.status_code}"
    soup = BeautifulSoup(r.text, "lxml")
    robots_meta = " ".join(m.get("content", "") for m in soup.find_all("meta", attrs={"name": re.compile("robots|googlebot", re.I)})).lower()
    header = r.headers.get("X-Robots-Tag", "").lower()
    if "noindex" in robots_meta or "noindex" in header:
        return FAIL, "Author page is noindex"
    p = urlparse(r.url)
    if not robots_for(f"{p.scheme}://{p.netloc}").can_fetch("Googlebot", url):
        return FAIL, "Author page blocked by robots.txt"
    canon = soup.find("link", rel="canonical")
    if canon and canon.get("href"):
        c, u = urlparse(urljoin(url, canon["href"])), urlparse(r.url)
        if (c.netloc, c.path.rstrip("/")) != (u.netloc, u.path.rstrip("/")):
            problems.append(f"canonical points elsewhere ({canon['href']})")
    if not canon:
        problems.append("no canonical tag")
    if problems:
        return PARTIAL, "Indexable, but " + "; ".join(problems)
    return PASS, "Author page 200, indexable, self-canonical"


def check_service_links(soup, page_url, patterns, min_links):
    host = urlparse(page_url).netloc.replace("www.", "")
    scope = main_scope(soup)
    for junk in scope.select("nav, header, footer, aside"):
        junk.decompose()
    hits = []
    for a in scope.find_all("a", href=True):
        u = urlparse(urljoin(page_url, a["href"]))
        if u.netloc.replace("www.", "") == host and any(p in u.path.lower() for p in patterns):
            hits.append((a.get_text(" ", strip=True), u.path))
    good = [h for h in hits if h[0].lower() not in GENERIC_ANCHORS and len(h[0]) > 2]
    if len(good) >= min_links:
        return PASS, f"{len(good)} service link(s): " + ", ".join(sorted({h[1] for h in good})[:3])
    if hits:
        return PARTIAL, f"{len(hits)} service link(s) but only {len(good)} with descriptive anchor text (need {min_links})"
    return FAIL, "No in-body links to service pages"


# ---------------------------------------------------------------- audit
def audit(url, patterns, min_links):
    row = {"URL": url}
    r = fetch(url)
    if r is None or r.status_code != 200:
        for c in CHECKS:
            row[c] = FAIL
            row[c + " note"] = f"Page unreachable (HTTP {r.status_code if r else 'error'})"
        return row
    soup = BeautifulSoup(r.text, "lxml")
    nodes = jsonld_nodes(soup)
    s, sn, schema_url = check_schema(nodes)
    b, bn, byline_url = check_byline(soup)
    t, tn = check_toc(soup)
    ap, apn = check_author_page(schema_url or byline_url, r.url)
    sv, svn = check_service_links(BeautifulSoup(r.text, "lxml"), r.url, patterns, min_links)
    for name, (st_, note) in zip(CHECKS, [(s, sn), (b, bn), (t, tn), (ap, apn), (sv, svn)]):
        row[name], row[name + " note"] = st_, note
    return row


# ---------------------------------------------------------------- UI
st.set_page_config(page_title="Blog SEO Auditor", page_icon="🔎", layout="wide")
st.title("🔎 Blog SEO Auditor")
st.caption("Author schema · byline · table of contents · author page indexability · blog-to-service links")

with st.sidebar:
    sm = st.text_input("Blog post sitemap URL", placeholder="https://example.com/post-sitemap.xml",
                       help="Sitemap (or sitemap index) that lists your blog post URLs.")
    blog_filter = st.text_input("Only URLs containing (optional)", value="",
                                help="e.g. /blog/ to skip non-blog pages in a mixed sitemap.")
    limit = st.slider("Max posts to audit", 5, 200, 30)
    pat_raw = st.text_input("Service URL patterns", value="/services/, /service/, /solutions/, /pricing, /contact")
    patterns = [p.strip().lower() for p in pat_raw.split(",") if p.strip()]
    min_links = st.slider("Min service links per post", 1, 5, 1)
    run = st.button("Fetch sitemap & run audit", type="primary", disabled=not sm.strip())

urls = []
if run:
    with st.spinner("Reading sitemap..."):
        found = sitemap_urls(sm.strip(), 2000)
        urls = [u for u in found if blog_filter.strip() in u][:limit]
    if not urls:
        st.error("No URLs found. Check the sitemap URL (and the filter, if set).")
        st.stop()
    st.success(f"Auditing {len(urls)} posts from the sitemap")

if run:
    prog, rows = st.progress(0.0), []
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(audit, u, patterns, min_links) for u in urls]
        for i, f in enumerate(futs, 1):
            rows.append(f.result())
            prog.progress(i / len(futs))
    st.session_state["df"] = pd.DataFrame(rows)

df = st.session_state.get("df")
if df is not None:
    cols = st.columns(len(CHECKS))
    for col, c in zip(cols, CHECKS):
        counts = df[c].value_counts()
        col.metric(c, f"{counts.get(PASS, 0)}/{len(df)} pass", f"{counts.get(PARTIAL, 0)} partial", delta_color="off")

    view = df[["URL"] + CHECKS].copy()
    for c in CHECKS:
        view[c] = view[c].map(ICON)
    st.dataframe(view, use_container_width=True, hide_index=True)

    st.subheader("Details")
    for _, r in df.iterrows():
        with st.expander(r["URL"]):
            for c in CHECKS:
                st.markdown(f"**{c}** — {ICON[r[c]]}: {r[c + ' note']}")

    st.download_button("Download CSV", df.to_csv(index=False), "blog_seo_audit.csv", "text/csv")
else:
    st.info("Enter your blog post sitemap URL in the sidebar, then click **Fetch sitemap & run audit**.")
