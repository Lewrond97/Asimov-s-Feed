"""Offline test: fake the site's API and RSS responses and check the outputs."""
import json, os, shutil, sys, tempfile, urllib.error, xml.etree.ElementTree as ET
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import build_feed as bf

CATS = [{"id": 42, "name": "Story", "slug": "story"},
        {"id": 211, "name": "Cover Story", "slug": "cover-story"},
        {"id": 189, "name": "Free Stories", "slug": "free-stories"}]

def post(pid, slug, title, author, excerpt_html, cats, date):
    return {"id": pid, "slug": slug, "link": f"https://asimovs.com/{slug}/",
            "title": {"rendered": title}, "date_gmt": date, "categories": cats,
            "excerpt": {"rendered": excerpt_html}, "content": {"rendered": ""},
            "_embedded": {"wp:term": [
                [{"taxonomy": "category", "name": "Story"}],
                [{"taxonomy": "post_tag", "name": a} for a in author],
                [{"taxonomy": "mr_issue", "name": "Jan/Feb 2027"}]]}}

POSTS = [
    post(70139, "the-girl-from-eden", "The Girl from Eden", ["Chris Beckett"],
         "<p>by Chris Beckett The sun rose over the valley &amp; nobody saw it. [&hellip;]</p>", [42], "2026-12-04T19:59:49"),
    post(70140, "who-follow-the-gleam", "Who Follow the Gleam", ["Eric Del Carlo"],
         "<p>by Eric Del Carlo</p><p>It was the last ship out.</p>", [42, 189], "2026-12-04T19:58:00"),
    post(70141, "visiting-skins", "Visiting Skins &#8220;Part&#8221;", ["Christopher Ruz", "Rich Larson"],
         "<p>by Christopher Ruz &amp; Rich Larson</p><p>Skins.</p>", [42, 211], "2026-12-04T19:57:00"),
]

def fake_fetch(url, tries=4):
    if "categories?" in url: return json.dumps(CATS)
    if "/posts?" in url:
        if "page=1" in url: return json.dumps(POSTS)
        raise urllib.error.HTTPError(url, 400, "", {}, None)
    raise AssertionError(url)

def run(fetch, args):
    bf.fetch = fetch
    sys.argv = ["build_feed.py"] + args
    bf.main()

tmp = tempfile.mkdtemp()
for name in ("DATA_FILE", "FEED_FILE", "STORIES_DIR", "INDEX_FILE"):
    setattr(bf, name, getattr(bf, name).replace(bf.ROOT, tmp))
bf.SITE_URL = "https://lewrond.github.io/Asimovs-Story-RSS/"

run(fake_fetch, [])
data = json.load(open(bf.DATA_FILE))
assert set(data) == {"70139", "70140", "70141"}, data.keys()
eden = data["70139"]
assert eden["author"] == "Chris Beckett", eden
assert eden["teaser"] == "The sun rose over the valley & nobody saw it.", eden["teaser"]
assert eden["issue"] == "Jan/Feb 2027"
assert data["70140"]["teaser"] == "It was the last ship out."
assert data["70141"]["author"] == "Christopher Ruz & Rich Larson", data["70141"]
assert data["70141"]["title"] == "Visiting Skins “Part”"
files = sorted(os.listdir(bf.STORIES_DIR))
assert files == ["the-girl-from-eden.html", "visiting-skins.html", "who-follow-the-gleam.html"], files
root = ET.parse(bf.FEED_FILE).getroot()          # feed must be valid XML
items = root.findall("./channel/item")
assert len(items) == 3
assert items[0].findtext("link").endswith("/stories/the-girl-from-eden.html")
assert "free to read" in items[1].findtext("description")

# fallback: API blocked, RSS used; a 4th new story appears, no duplicates
RSS = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>The Girl from Eden</title><link>https://asimovs.com/the-girl-from-eden/</link>
<guid isPermaLink="false">https://asimovs.com/?p=70139</guid><pubDate>Fri, 04 Dec 2026 19:59:49 +0000</pubDate>
<category>Story</category><category>Chris Beckett</category><description><![CDATA[<p>by Chris Beckett The sun rose.</p>]]></description></item>
<item><title>Star Train</title><link>https://asimovs.com/star-train/</link>
<guid isPermaLink="false">https://asimovs.com/?p=70200</guid><pubDate>Sat, 12 Dec 2026 10:00:00 +0000</pubDate>
<category>Story</category><category>Jane Doe</category><description><![CDATA[<p>by Jane Doe</p><p>All aboard.</p>]]></description></item>
</channel></rss>"""
def blocked(url, tries=4):
    if "wp-json" in url: raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
    if "/category/story/feed/" in url and "paged" not in url: return RSS
    raise urllib.error.HTTPError(url, 404, "", {}, None)
run(blocked, [])
data = json.load(open(bf.DATA_FILE))
assert set(data) == {"70139", "70140", "70141", "70200"}, data.keys()
assert data["70200"]["author"] == "Jane Doe" and data["70200"]["teaser"] == "All aboard."
assert data["70139"]["issue"] == "Jan/Feb 2027"     # kept from the API run
items = ET.parse(bf.FEED_FILE).getroot().findall("./channel/item")
assert items[0].findtext("title") == "Star Train — Jane Doe"
shutil.rmtree(tmp)
print("ALL TESTS PASSED")
