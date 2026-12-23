# WarStatus

WarStatus is a standalone web atlas; it does not replace or modify the multiplayer game.

## Run locally

From the repository root:

```powershell
python web\server.py
```

Then open `http://127.0.0.1:8000`. The globe and country boundaries are loaded from external CDNs, so the browser needs internet access. The page refreshes live data every 15 minutes while visible; the API fetches configured RSS feeds at most once per 15 minutes.

## Deploy to Render

The repository-root `render.yaml` defines a free Render web service. Once this repository is pushed to GitHub and connected to a Render account, create a **New Blueprint Instance** for the repository and deploy the `warstatus` service. Render provides the public `onrender.com` URL after the first build. The service binds to Render's `PORT` and exposes `/health` for deployment health checks.

## Source and data policy

- The starter conflict entries in `data\conflicts.json` are **not a verified current conflict registry**. Their `needs_review` state is shown in the UI. Replace each placeholder with reviewed parties, backers, background, status, review date, and source links before presenting it as current.
- Live headline metadata is fetched from the BBC World RSS feed, UN OCHA, and International Crisis Group. Only headlines that match a conflict's search terms and have HTTPS links on that publisher's approved domains are returned.
- Reuters and Associated Press are approved publishers but their feeds are not configured by default. Set `WARSTATUS_REUTERS_RSS_URL` and/or `WARSTATUS_AP_RSS_URL` only to publisher-authorized feeds. The server restricts each URL and article link to the corresponding publisher domains; it does not scrape article pages.
- Unavailable and unconfigured feeds are reported in the UI. A missing headline does not mean a conflict is inactive or verified.
- The initial bloc membership lists are implementation seeds, not an audited snapshot. Review them against each organization's current official membership before publishing the overlay as authoritative.

## Tests

```powershell
python -m unittest discover -s web -p test_*.py
```
