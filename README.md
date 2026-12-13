# Asimov's Science Fiction: Story RSS

An RSS feed of new stories from [Asimov's Science Fiction](https://asimovs.com), one item per story.

- **Feed URL:** `https://lewrond97.github.io/Asimov-s-Feed/feed.xml`. GitHub Pages serves the `docs/` folder.
- **One file per story.** Each story gets its own page in `docs/stories/<slug>.html`, and its feed
  item links to that page. The page shows the title, the author, the issue, the teaser that
  asimovs.com publishes and a link to read the story there. Free stories are labelled.
- **Weekly.** `.github/workflows/weekly.yml` runs every Sunday at 07:23 UTC. It checks the site's
  Story, Cover Story and Free Stories categories and adds anything new. Poetry, reviews and
  editorials are skipped. Stories already seen are tracked in `data/stories.json`.
- **Manual runs.** Use the Actions tab ("Run workflow"). Set **pages** to 3 to backfill about
  the last 150 posts.
- **Fallback.** The script reads the site's WordPress API. If that is blocked, it uses the
  site's category RSS feeds instead.
- **Settings.** The categories, feed length and teaser length are at the top of `build_feed.py`.
- **Tests.** `python tests/test_build.py` runs offline against fake site responses.

## Setup

1. Push this repo to GitHub. It must be public for free GitHub Pages.
2. In **Settings → Pages**, set the source to *Deploy from a branch*, then choose `main` and the `/docs` folder.
3. In **Actions**, run "Weekly Asimov's story feed" once with **pages** = 3 to fill the feed.
4. Subscribe to the feed URL in your reader.
