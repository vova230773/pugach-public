import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from django.core.cache import cache
from django.test import TestCase, SimpleTestCase
from django.utils import timezone
from news.models import RSSSource, RSSNewsItem
from news.pizzint import parse_pizzint_items, PIZZINT_FEED_URL, parse_pizzint_osint_items, PIZZINT_OSINT_FEED_URL
from news.rss import fetch_source_items, validate_feed_source


def page(rows):
    payload=json.dumps({"briefs":rows})
    return "<script>self.__next_f.push("+json.dumps([1,payload])+")</script>"


def brief():
    return {"slug":"test-news","title":"Новина", "summary":"Опис", "published_at":timezone.now().isoformat(),
            "cover_image":"https://example.com/photo.jpg"}


class PizzintParserTests(SimpleTestCase):
    def test_structured_fields_and_duplicates(self):
        row=brief()
        items=parse_pizzint_items(page([row,row]),SimpleNamespace(pk=1,name="PizzINT Intel"))
        self.assertEqual(len(items),1)
        self.assertEqual(items[0].link,PIZZINT_FEED_URL+"/test-news")
        self.assertEqual(items[0].description,"Опис")
        self.assertEqual(items[0].image_url,row["cover_image"])

    def test_empty_feed_is_valid_but_changed_format_is_error(self):
        source=SimpleNamespace(pk=1,name="PizzINT Intel")
        self.assertEqual(parse_pizzint_items(page([]),source),[])
        with self.assertRaises(ValueError):
            parse_pizzint_items("<html>Changed format</html>",source)


class PizzintIntegrationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.source=RSSSource.objects.get(feed_url=PIZZINT_FEED_URL)

    @patch("news.source.fetch_article_page")
    def test_fetch_stores_photo_and_does_not_duplicate(self, fetch):
        fetch.return_value=(PIZZINT_FEED_URL,"text/html",page([brief()]))
        fetch_source_items(self.source,force_refresh=True)
        fetch_source_items(self.source,force_refresh=True)
        item=RSSNewsItem.objects.get(source=self.source)
        self.assertEqual(item.image_url,"https://example.com/photo.jpg")
        self.source.refresh_from_db()
        self.assertEqual(self.source.last_fetch_status,"ok")

    @patch("news.source.fetch_article_page")
    def test_validation_and_failed_fetch_status(self, fetch):
        fetch.return_value=(PIZZINT_FEED_URL,"text/html",page([]))
        self.assertEqual(validate_feed_source(PIZZINT_FEED_URL),("PizzINT Intel",PIZZINT_FEED_URL))
        fetch.return_value=(PIZZINT_FEED_URL,"text/html","<html>Changed</html>")
        with self.assertLogs("news.rss",level="ERROR"):
            self.assertEqual(fetch_source_items(self.source,force_refresh=True),[])
        self.source.refresh_from_db()
        self.assertEqual(self.source.last_fetch_status,"error")


def tweet():
    return {"id":"2109933974738911729","text":"Новина з OSINT\nПовний текст","timestamp":timezone.now().isoformat(),
            "handle":"conflict_radar","url":"https://x.com/conflict_radar/status/2109933974738911729",
            "media_full":["https://video.twimg.com/test.mp4"],"media":["https://pbs.twimg.com/photo.jpg"]}


class PizzintOsintTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.source=RSSSource.objects.get(feed_url=PIZZINT_OSINT_FEED_URL)

    def test_fields_author_photos_and_duplicate_ids(self):
        row=tweet()
        items=parse_pizzint_osint_items({"success":True,"tweets":[row,row]},self.source)
        self.assertEqual(len(items),1)
        self.assertEqual(items[0].title,"Новина з OSINT")
        self.assertEqual(items[0].description,row["text"])
        self.assertEqual(items[0].original_source_name,"PizzINT OSINT · @conflict_radar")
        self.assertEqual(items[0].image_url,row["media"][0])

    def test_empty_feed_and_invalid_payload(self):
        self.assertEqual(parse_pizzint_osint_items({"success":True,"tweets":[]},self.source),[])
        for payload in ({"success":False,"tweets":[]},{"tweets":[]},[],{"success":True,"tweets":None}):
            with self.assertRaises(ValueError):
                parse_pizzint_osint_items(payload,self.source)

    @patch("news.rss.fetch_feed_bytes")
    def test_fetch_and_cache_store_author_and_photo_without_duplicates(self,fetch):
        fetch.return_value=json.dumps({"success":True,"tweets":[tweet()]}).encode()
        fetch_source_items(self.source,force_refresh=True)
        fetch_source_items(self.source)
        self.assertEqual(fetch.call_count,1)
        item=RSSNewsItem.objects.get(source=self.source)
        self.assertIn("conflict_radar",item.original_source_name)
        self.assertEqual(item.image_url,"https://pbs.twimg.com/photo.jpg")
        self.assertEqual(validate_feed_source(PIZZINT_OSINT_FEED_URL),("PizzINT OSINT Feed","https://www.pizzint.watch/"))

    @patch("news.rss.fetch_feed_bytes")
    def test_24_hour_filter(self,fetch):
        row=tweet()
        row["timestamp"]=(timezone.now()-timedelta(hours=25)).isoformat()
        fetch.return_value=json.dumps({"success":True,"tweets":[row]}).encode()
        self.assertEqual(len(fetch_source_items(self.source,force_refresh=True)),1)
        self.assertFalse(RSSNewsItem.objects.filter(source=self.source).exists())
