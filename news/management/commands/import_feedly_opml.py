from xml.etree import ElementTree

from django.core.management.base import BaseCommand, CommandError

from news.models import RSSSource


class Command(BaseCommand):
    help = "Import RSS sources from Feedly OPML without duplicates by feed_url."

    def add_arguments(self, parser):
        parser.add_argument("opml_path", help="Path to Feedly OPML file")

    def handle(self, *args, **options):
        opml_path = options["opml_path"]
        try:
            root = ElementTree.parse(opml_path).getroot()
        except (OSError, ElementTree.ParseError) as exc:
            raise CommandError(f"Не вдалося прочитати OPML: {exc}") from exc

        created = 0
        updated = 0
        skipped = 0
        sort_order = RSSSource.objects.count()
        seen_feed_urls = set()
        for outline in root.iter("outline"):
            feed_url = (outline.attrib.get("xmlUrl") or "").strip()
            if not feed_url:
                continue
            if feed_url in seen_feed_urls:
                skipped += 1
                continue
            seen_feed_urls.add(feed_url)
            name = (
                outline.attrib.get("title")
                or outline.attrib.get("text")
                or feed_url
            ).strip()
            site_url = (outline.attrib.get("htmlUrl") or "").strip()
            source, was_created = RSSSource.objects.get_or_create(
                feed_url=feed_url,
                defaults={
                    "name": name[:255],
                    "site_url": site_url,
                    "sort_order": sort_order,
                    "is_active": True,
                },
            )
            if was_created:
                created += 1
                sort_order += 1
                continue
            changed_fields = []
            if name and source.name != name[:255]:
                source.name = name[:255]
                changed_fields.append("name")
            if site_url and source.site_url != site_url:
                source.site_url = site_url
                changed_fields.append("site_url")
            if changed_fields:
                source.save(update_fields=changed_fields)
                updated += 1
            else:
                skipped += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"RSS-джерела імпортовано. Створено: {created}. Оновлено: {updated}. Без змін: {skipped}."
            )
        )
