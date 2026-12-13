#!/usr/bin/env python3
"""Build an RSS feed of new stories from Asimov's Science Fiction (asimovs.com).

Every story the magazine posts (categories Story, Cover Story and Free Stories;
poetry, reviews and editorials are skipped) becomes its own file,
docs/stories/<slug>.html, and its own item in docs/feed.xml that links to it.
Each story page has the title, author, issue, the teaser the magazine publishes
and a link to read it on asimovs.com. Stories already seen are kept in
data/stories.json, so a run only adds new ones.

Stories are read from the site's WordPress API; if that is unavailable the
category RSS feeds are used instead.

Usage:
  python build_feed.py              # add new stories (checks the latest 50 per category)
  python build_feed.py --pages 5    # look further back (5 pages of 50 per category)
  python build_feed.py --rebuild    # rewrite every page and the feed from data/stories.json only
"""
import argparse
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from html.parser import HTMLParser

# ---- settings -------------------------------------------------------------
SITE = "https://asimovs.com"
CATEGORIES = ["story", "cover-story", "free-stories"]  # WordPress category slugs
KEEP_IN_FEED = 100        # newest stories listed in feed.xml (all keep their pages)
TEASER_CHARS = 700        # longest teaser copied from the site's excerpt
FEED_TITLE = "Asimov's Science Fiction: New Stories"
FEED_DESC = "Each new story published by Asimov's Science Fiction, one item per story."
SITE_URL = os.environ.get("SITE_URL", "https://example.github.io/asimovs-rss/")
USER_AGENT = "Mozilla/5.0 (compatible; asimovs-story-rss/1.0; +https://github.com)"
# ---------------------------------------------------------------------------

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(ROOT, "data", "stories.json")
DOCS = os.path.join(ROOT, "docs")
FEED_FILE = os.path.join(DOCS, "feed.xml")
STORIES_DIR = os.path.join(DOCS, "stories")
INDEX_FILE = os.path.join(DOCS, "index.html")


# ---- fetching -------------------------------------------------------------
def fetch(url, tries=4):
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                       "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):  # past the last page, or no such thing
                raise
            err = e
        except Exception as e:  # network hiccup: back off and retry
            err = e
        if attempt == tries - 1:
            raise err
        print(f"retrying {url} after error: {err}", file=sys.stderr)
        time.sleep(2 ** attempt * 3)


def api(path, **params):
    return json.loads(fetch(f"{SITE}/wp-json/wp/v2/{path}?{urllib.parse.urlencode(params)}"))


class _Text(HTMLParser):
    """HTML to plain text, one line per block element."""
    BLOCKS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "section"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in self.BLOCKS:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCKS:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_lines(s):
    p = _Text()
    p.feed(s or "")
    text = "".join(p.out).replace("\xa0", " ")
    return [re.sub(r"\s+", " ", ln).strip() for ln in text.split("\n") if ln.strip()]


def split_byline(lines, authors=None):
    """Return (author, teaser text) from excerpt lines that start with 'by Author'."""
    author = " & ".join(authors or [])
    if not lines:
        return author, ""
    first = lines[0]
    rest = lines[1:]
    m = re.match(r"^by\s+(.+)$", first, re.I)
    if m:
        byline = m.group(1)
        # byline and opening text can share one line: cut after the known author name
        for name in sorted(authors or [], key=len, reverse=True):
            if byline.lower().startswith(name.lower()) and len(byline) > len(name) + 1:
                rest = [byline[len(name):].strip(" .,:;—-")] + rest
                byline = name
                break
        else:
            if len(byline) > 80 and not authors:  # no clean byline; keep text
                rest = lines
                byline = ""
        if not author:
            author = byline
    else:
        rest = lines
    teaser = " ".join(rest)
    teaser = re.sub(r"\s*(\[(…|\.\.\.|&hellip;)\]|Continue reading.*|Read More.*|Keep reading.*)$",
                    "", teaser, flags=re.I).strip()
    if len(teaser) > TEASER_CHARS:
        teaser = teaser[:TEASER_CHARS].rsplit(" ", 1)[0] + " …"
    return author, teaser


def story_from_api(post, cat_names):
    """Turn a WordPress post (fetched with _embed=wp:term) into a story record."""
    tags, issues = [], []
    for group in post.get("_embedded", {}).get("wp:term", []) or []:
        for term in group or []:
            tax, name = term.get("taxonomy"), html.unescape(term.get("name", ""))
            if tax == "post_tag":
                tags.append(name)
            elif tax and tax not in ("category",) and re.search(r"issue", tax, re.I):
                issues.append(name)
    lines = html_to_lines(post.get("excerpt", {}).get("rendered", ""))
    if not lines:
        lines = html_to_lines(post.get("content", {}).get("rendered", ""))
    author, teaser = split_byline(lines, tags)
    return {
        "id": post["id"],
        "slug": post["slug"],
        "title": html.unescape(re.sub(r"<[^>]+>", "", post["title"]["rendered"])).strip(),
        "author": author,
        "issue": ", ".join(issues),
        "categories": sorted({cat_names[c] for c in post.get("categories", []) if c in cat_names}),
        "link": post["link"],
        "published": post.get("date_gmt", post.get("date")) + "+00:00",
        "teaser": teaser,
    }


def fetch_via_api(pages):
    cats = api("categories", slug=",".join(CATEGORIES), per_page=100)
    cat_names = {c["id"]: html.unescape(c["name"]) for c in cats}
    if not cat_names:
        raise RuntimeError("story categories not found on the site")
    found = {}
    for page in range(1, pages + 1):
        try:
            posts = api("posts", categories=",".join(map(str, cat_names)), per_page=50,
                        page=page, orderby="date", order="desc", _embed="wp:term")
        except urllib.error.HTTPError as e:
            if e.code == 400:  # no more pages
                break
            raise
        for p in posts:
            found[p["id"]] = story_from_api(p, cat_names)
        if len(posts) < 50:
            break
    return found


def fetch_via_rss(pages):
    """Fallback: the category RSS feeds WordPress publishes."""
    known = {"story", "cover story", "free stories", "featured", "uncategorized"}
    found = {}
    for slug in CATEGORIES:
        for page in range(1, pages + 1):
            url = f"{SITE}/category/{slug}/feed/" + (f"?paged={page}" if page > 1 else "")
            try:
                root = ET.fromstring(fetch(url))
            except urllib.error.HTTPError:
                break
            items = root.findall("./channel/item")
            for it in items:
                link = it.findtext("link", "").strip()
                guid = it.findtext("guid", "")
                m = re.search(r"[?&]p=(\d+)", guid)
                pid = int(m.group(1)) if m else zlib.crc32(link.encode())
                cats = [c.text or "" for c in it.findall("category")]
                story_cats = [c for c in cats if c.lower() in known - {"featured", "uncategorized"}]
                tags = [c for c in cats if c.lower() not in known and "issue" not in c.lower()]
                author, teaser = split_byline(html_to_lines(it.findtext("description", "")), tags)
                pub = parsedate_to_datetime(it.findtext("pubDate"))
                prev = found.get(pid, {})
                found[pid] = {
                    "id": pid,
                    "slug": link.rstrip("/").rsplit("/", 1)[-1],
                    "title": html.unescape(it.findtext("title", "")).strip(),
                    "author": author,
                    "issue": "",
                    "categories": sorted(set(story_cats) | set(prev.get("categories", []))),
                    "link": link,
                    "published": pub.astimezone(timezone.utc).isoformat(),
                    "teaser": teaser,
                }
            if len(items) < 10:
                break
    return found


# ---- output ---------------------------------------------------------------
def x(s):
    return html.escape(s or "", quote=True)


def page_url(s):
    return SITE_URL.rstrip("/") + f"/stories/{s['slug']}.html"


def is_free(s):
    return "Free Stories" in s.get("categories", [])


def story_body(s):
    meta = [f"by {x(s['author'])}" if s["author"] else ""]
    if s.get("issue"):
        meta.append(f"{x(s['issue'])} issue")
    if "Cover Story" in s.get("categories", []):
        meta.append("cover story")
    if is_free(s):
        meta.append("free to read online")
    meta = " · ".join(m for m in meta if m)
    read = "Read the full story" if is_free(s) else "Read on asimovs.com"
    parts = [f"<p><em>{meta}</em></p>"] if meta else []
    if s["teaser"]:
        parts.append(f"<blockquote><p>{x(s['teaser'])}</p></blockquote>")
    parts.append(f'<p><a href="{x(s["link"])}">{read} →</a></p>')
    return "\n".join(parts)


def render_story_page(s):
    title = x(s["title"])
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}{" by " + x(s["author"]) if s["author"] else ""}</title>
<meta property="og:title" content="{title}">
<meta property="og:type" content="article">
<meta property="article:published_time" content="{x(s["published"][:10])}">
<meta name="author" content="{x(s["author"])}">
<link rel="canonical" href="{x(page_url(s))}">
<link rel="alternate" type="application/rss+xml" title="{x(FEED_TITLE)}" href="../feed.xml">
<style>body{{font:16px/1.6 Georgia,serif;max-width:40rem;margin:3rem auto;padding:0 1rem}}blockquote{{margin:1.5em 0;padding-left:1em;border-left:3px solid #ccc;color:#333}}</style>
</head>
<body>
<article>
<h1>{title}</h1>
{story_body(s)}
<p><small>Published on asimovs.com {datetime.fromisoformat(s["published"]):%d %B %Y}.
Text © its author; teaser shown as posted by Asimov's Science Fiction.</small></p>
</article>
<p><a href="../index.html">All stories</a></p>
</body>
</html>
"""


def render_index(stories):
    rows = "\n".join(
        f'<li><a href="stories/{x(s["slug"])}.html">{x(s["title"])}</a>'
        f'{" — " + x(s["author"]) if s["author"] else ""}'
        f' <small>({datetime.fromisoformat(s["published"]):%d %b %Y})</small></li>'
        for s in stories)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{x(FEED_TITLE)}</title>
<link rel="alternate" type="application/rss+xml" title="{x(FEED_TITLE)}" href="feed.xml">
<style>body{{font:16px/1.6 Georgia,serif;max-width:40rem;margin:3rem auto;padding:0 1rem}}li{{margin:.4em 0}}</style>
</head>
<body>
<h1>{x(FEED_TITLE)}</h1>
<p>{x(FEED_DESC)} Subscribe: <a href="feed.xml">feed.xml</a></p>
<ul>
{rows}
</ul>
</body>
</html>
"""


def render_feed(stories):
    now = format_datetime(datetime.now(timezone.utc))
    items = []
    for s in stories[:KEEP_IN_FEED]:
        title = s["title"] + (f" — {s['author']}" if s["author"] else "")
        cats = "".join(f"\n    <category>{x(c)}</category>" for c in s.get("categories", []))
        items.append(f"""  <item>
    <title>{x(title)}</title>
    <link>{x(page_url(s))}</link>
    <guid isPermaLink="false">asimovs-{s["id"]}</guid>
    <pubDate>{format_datetime(datetime.fromisoformat(s["published"]))}</pubDate>
    <dc:creator>{x(s["author"])}</dc:creator>{cats}
    <description>{x(story_body(s))}</description>
  </item>""")
    feed_url = SITE_URL.rstrip("/") + "/feed.xml"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel>
  <title>{x(FEED_TITLE)}</title>
  <link>{x(SITE_URL)}</link>
  <description>{x(FEED_DESC)}</description>
  <language>en</language>
  <lastBuildDate>{now}</lastBuildDate>
  <atom:link href="{x(feed_url)}" rel="self" type="application/rss+xml"/>
{chr(10).join(items)}
</channel>
</rss>
"""


def write_outputs(data):
    stories = sorted(data.values(), key=lambda s: (s["published"], s["id"]), reverse=True)
    os.makedirs(STORIES_DIR, exist_ok=True)
    for s in stories:
        with open(os.path.join(STORIES_DIR, f"{s['slug']}.html"), "w", encoding="utf-8") as f:
            f.write(render_story_page(s))
    with open(INDEX_FILE, "w", encoding="utf-8") as f:
        f.write(render_index(stories))
    with open(FEED_FILE, "w", encoding="utf-8") as f:
        f.write(render_feed(stories))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=1,
                    help="pages of 50 posts to check per run (raise to backfill)")
    ap.add_argument("--rebuild", action="store_true",
                    help="don't fetch; rewrite outputs from data/stories.json")
    args = ap.parse_args()

    data = {}
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, encoding="utf-8") as f:
            data = {str(k): v for k, v in json.load(f).items()}

    if not args.rebuild:
        fallback = False
        try:
            found = fetch_via_api(args.pages)
            print(f"WordPress API: {len(found)} stories checked")
        except Exception as e:
            print(f"WordPress API failed ({e}); using category RSS feeds", file=sys.stderr)
            found = fetch_via_rss(args.pages)
            fallback = True
            print(f"category feeds: {len(found)} stories checked")
        if not found and not data:
            sys.exit("no stories found; the site layout may have changed")
        new = [s for k, s in found.items() if str(k) not in data]
        for k, s in found.items():
            # the API refreshes known stories; the leaner RSS fallback only adds new ones
            if not fallback or str(k) not in data:
                data[str(k)] = s
        for s in sorted(new, key=lambda s: s["published"]):
            print(f"NEW: {s['title']} — {s['author']}")
        print(f"{len(new)} new stories")

    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False, sort_keys=True)
    write_outputs(data)
    print(f"wrote {FEED_FILE} and {len(data)} story pages")


if __name__ == "__main__":
    main()
