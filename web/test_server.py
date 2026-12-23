import unittest
from unittest.mock import patch

import server


class FakeResponse:
    def __init__(self, content, final_url):
        self.content = content
        self.final_url = final_url

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self, size=-1):
        return self.content[:size]

    def geturl(self):
        return self.final_url


class FeedReaderTests(unittest.TestCase):
    def test_host_allowlist_rejects_lookalike_domains(self):
        allowed = ("bbc.co.uk",)
        self.assertTrue(server._host_is_allowed("https://feeds.bbc.co.uk/news.xml", allowed))
        self.assertFalse(server._host_is_allowed("https://bbc.co.uk.attacker.test/news.xml", allowed))
        self.assertFalse(server._host_is_allowed("http://bbc.co.uk/news.xml", allowed))

    def test_read_feed_keeps_only_approved_publisher_links(self):
        feed = b"""<?xml version="1.0"?>
        <rss><channel>
          <item><title>World update</title><link>https://news.example.org/story/1</link>
            <description>Update</description><pubDate>Wed, 23 Dec 2026 10:00:00 GMT</pubDate></item>
          <item><title>Redirect bait</title><link>https://attacker.test/story/2</link>
            <description>Ignored</description><pubDate>Wed, 23 Dec 2026 09:00:00 GMT</pubDate></item>
        </channel></rss>"""
        source = {
            "id": "test",
            "name": "Example News",
            "url": "https://feeds.example.org/rss.xml",
            "hosts": ("example.org",),
        }
        response = FakeResponse(feed, source["url"])

        with patch.object(server.urllib.request, "urlopen", return_value=response):
            result = server._read_feed(source)

        self.assertEqual(result["status"], "live")
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["title"], "World update")
        self.assertEqual(result["items"][0]["url"], "https://news.example.org/story/1")

    def test_payload_returns_three_newest_matching_headlines(self):
        source = {"id": "fixture", "name": "Fixture News"}
        items = [
            {
                "title": "Ukraine update {}".format(day),
                "url": "https://bbc.co.uk/story/{}".format(day),
                "publishedAt": "2026-12-{:02d}T10:00:00+00:00".format(day),
                "searchText": "ukraine update",
                "source": "BBC News",
            }
            for day in (20, 21, 22, 23)
        ]
        feed = {
            "sourceId": "fixture",
            "name": "Fixture News",
            "status": "live",
            "checkedAt": "2026-12-23T10:00:00+00:00",
            "message": None,
            "items": items,
        }

        with patch.object(server, "FEED_SOURCES", (source,)), patch.object(
            server, "_get_feed", return_value=feed
        ):
            payload = server.build_payload()

        eastern_europe = next(
            conflict for conflict in payload["conflicts"] if conflict["id"] == "eastern-europe"
        )
        self.assertEqual(
            [headline["title"] for headline in eastern_europe["headlines"]],
            ["Ukraine update 23", "Ukraine update 22", "Ukraine update 21"],
        )


if __name__ == "__main__":
    unittest.main()
