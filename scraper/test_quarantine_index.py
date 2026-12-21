"""Offline selection tests: two DA filename layouts, no price parser, model, DB or HTTP."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from scraper import quarantine_index as guard
from scraper import stage_da_pdf as stage


DAY = date(2026, 12, 21)
BASE = "https://www.da.gov.ph/wp-content/uploads/2026/12/"
NEW = BASE + "Daily-Price-Index-December-21-2026.pdf"
AFC = BASE + "December-21-2026-DPI-AFC.pdf"
OLD_20 = BASE + "December-20-2026-DPI-AFC.pdf"
LEGACY = BASE + "December-21-2026-DPI.pdf"
RANGE = BASE + "Price-Monitoring-December-21-2026.pdf"
LABEL = "December 21, 2026"
HEADER = "<h3><span>2026 Daily Price Index</span></h3>"
PDF = b"%PDF-1.4\nSYNTHETIC NOT A REAL PRICE REPORT\n"


def link(href, label=LABEL):
    return f'<a href="{href}">{label}</a>'


def section(*rows):
    return HEADER + "<table>" + "".join("<tr><td>" + row + "</td></tr>" for row in rows) + "</table>"


def selected(html, day=DAY):
    return guard.select_quarantine_index_link(html, day)


class DateFamilyTests(unittest.TestCase):
    def test_both_official_patterns_require_the_listing_and_exact_calendar_date(self):
        cases = [
            (date(2026,12,20), section(link(OLD_20, "December 20, 2026")), OLD_20),
            (DAY, section(link(NEW, "December <strong>21</strong>, 2026")), NEW),
            (DAY, section(link(AFC)), AFC),
            (DAY, section(link(NEW.replace("https://www.da.gov.ph", ""))), NEW),
            (DAY, section(link(LEGACY, "Exact report")), LEGACY),
            (DAY, section(link(NEW), link(NEW)), NEW),
            (date(2027,1,2), "<h2>2027 Daily Price Index</h2>"
              + link("https://da.gov.ph/wp-content/uploads/2027/01/Daily-Price-Index-January-02-2027.pdf",
                     "January 2, 2027"), "https://da.gov.ph/wp-content/uploads/2027/01/Daily-Price-Index-January-02-2027.pdf"),
        ]
        for day, html, expected in cases:
            with self.subTest(expected=expected): self.assertEqual(expected, selected(html, day))

    def test_competing_report_types_are_not_daily_index_observations(self):
        html = ("<h3>Noche Buena Price Guide</h3>" + link(BASE+"Noche-Buena-Price-Guide-December-21-2026.pdf")
                + section(link(NEW)) + "<h3>2026 Daily Retail Price Range</h3>" + link(RANGE)
                + "<h3>2026 Daily Cigarette Price Monitoring</h3>" + link(BASE+"Daily-Cigarette-Price-Monitoring-December-21-2026.pdf"))
        self.assertEqual(NEW, selected(html))
        for u in (RANGE, BASE+"Daily-Cigarette-Price-Monitoring-December-21-2026.pdf",
                  BASE+"Noche-Buena-Price-Guide-December-21-2026.pdf", BASE+"Daily-Price-Index-December-21-2026-v2.pdf"):
            with self.subTest(wrong_family=u), self.assertRaises(ValueError):
                selected(section(link(u)))
            with self.subTest(conflicting_family=u), self.assertRaises(ValueError):
                selected(section(link(NEW),link(u)))

    def test_conflicts_are_held_before_a_report_is_requested(self):
        wrong = [
            section(link(NEW), link(AFC)), section(link(AFC), link(NEW)),
            section(link(NEW),link(NEW.replace("www.da.gov.ph","da.gov.ph"))),
            section(link(NEW)) + section(link(NEW)),
            section(link(NEW, "December 20, 2026")), section(link(OLD_20)),
            section(link(LEGACY, "December 20, 2026")), section(link(LEGACY, "replaces report 10")),
            section(link(NEW, "")), section(link(AFC, "Exact report")),
            section(link(NEW.replace("/12/","/11/"))), section(link(NEW.replace("/2026/12/","/2025/12/"))),
            section(link(OLD_20, "December 20, 2026")),
            section(link(NEW.replace("www.da.gov.ph","example.invalid"))),
            section(link(NEW.replace("https:","http:"))),
            section(link(NEW+"?revision=1")), section(link(NEW+"#page=1")),
            "<h2>2025 Daily Price Index</h2>" + link(NEW), "<h3>2026 Daily Retail Price Range</h3>" + link(NEW),
            section(link(NEW).replace("href=", 'href="x" href=')), HEADER + '<a href="'+NEW+'">December 21, 2026',
        ]
        for i, html in enumerate(wrong):
            fetch = Mock(side_effect=[(html.encode(), stage.DA_PRICE_MONITORING_PAGE)])
            with self.subTest(case=i), self.assertRaises((RuntimeError, ValueError)):
                stage._download_exact(DAY, fetch, quarantine_only=True)
            self.assertEqual(1,fetch.call_count)

    def test_revised_rows_are_recognized_as_conflicts_but_never_as_candidates(self):
        generic=BASE+"corrected-report-2026-12-21.pdf"
        cases=(
            (generic,"December 21, 2026 (revised)"),
            (generic,"Corrected December 21, 2026"),
            (generic,"replacement"),
            (BASE+"manual-revision.pdf","Corrected <em>Dec. 21, 2026</em>"),
            (BASE+"manual-revision.pdf","Updated 21 December 2026"),
            (BASE+"manual-revision.pdf","Updated 2026-12-21"),
        )
        for href,label in cases:
            for rows in [(link(NEW),link(href,label)),(link(href,label),link(NEW))]:
                client=Mock(side_effect=[(section(*rows).encode(),stage.DA_PRICE_MONITORING_PAGE)])
                with self.subTest(href=href,label=label),self.assertRaises(ValueError):
                    stage._download_exact(DAY,client,quarantine_only=True)
                self.assertEqual(1,client.call_count)
        self.assertEqual(NEW,selected(section(link(BASE+"corrected-report-2026-12-20.pdf","December 20, 2026 (revised)"),
                                                   link(NEW))))
        with self.assertRaises(ValueError): selected(section(link(AFC,"Corrected December 21, 2026")))

    def test_hidden_label_or_section_is_not_positive_evidence(self):
        for tag_open,tag_close in [
            ("<template>","</template>"),("<span hidden>","</span>"),
            ('<div style="visibility: hidden;">',"</div>"),
            ('<span style="display: none !important;">',"</span>"),
            ('<div aria-hidden="true">',"</div>"),("<div inert>","</div>"),
            ("<noscript>","</noscript>"),("<title>","</title>"),
        ]:
            for html in [
                section(link(NEW,tag_open+LABEL+tag_close)),
                section(tag_open+link(NEW)+tag_close),
                tag_open+HEADER+tag_close+link(NEW),
                "<h3>"+tag_open+"2026 Daily Price Index"+tag_close+"</h3>"+link(NEW),
                tag_open+section(link(NEW))+tag_close,
            ]:
                with self.subTest(tag=tag_open),self.assertRaises(ValueError):
                    selected(html)
        normal='<h3><i aria-hidden="true"></i>2026 Daily Price Index</h3>'
        self.assertEqual(NEW,selected(normal+link(NEW,'<i aria-hidden="true"></i>December <b>21</b>, 2026')))
        self.assertEqual(NEW,selected(section(link(NEW),'<span hidden>'+link(OLD_20,"December 20, 2026")+'</span>')))

    def test_hidden_unrelated_heading_cannot_terminate_visible_index_section(self):
        for middle in ('<template><h4>Row display</h4></template>',
                       '<div hidden><h4>Help</h4></div>', '<h4 hidden>Help</h4>',
                       '<h4><span style="display:none">Help</span></h4>'):
            for first,last in ((NEW,AFC),(AFC,NEW)):
                html=HEADER+link(first)+middle+link(last)
                fake=Mock(side_effect=[(html.encode(),stage.DA_PRICE_MONITORING_PAGE)])
                with self.subTest(middle=middle,first=first),self.assertRaises(ValueError):
                    stage._download_exact(DAY,fake,quarantine_only=True)
                self.assertEqual(1,fake.call_count)
            self.assertEqual(NEW,selected(HEADER+middle+link(NEW)))
            self.assertEqual(NEW,selected(HEADER+link(NEW)+"<h3>Different visible section</h3>"+middle+link(AFC)))
        self.assertEqual(AFC,selected(HEADER+link(AFC)+"<h3>Daily Retail Price Range</h3>"+link(NEW)))

    def test_subordinate_revisions_remain_in_scope_but_independent_sections_end_it(self):
        for rank in (3,4,5):
            title=f"<h{rank}>2026 Daily Price Index</h{rank}>"
            sub=f"<h{rank+1}><b>Revised daily reports</b></h{rank+1}>"
            for first,second in [(AFC,NEW),(NEW,AFC)]:
                fake=Mock(side_effect=[((title+link(first)+sub+link(second)).encode(),stage.DA_PRICE_MONITORING_PAGE)])
                with self.subTest(rank=rank,first=first),self.assertRaises(ValueError):
                    stage._download_exact(DAY,fake,quarantine_only=True)
                self.assertEqual(1,fake.call_count)
            self.assertEqual(NEW,selected(title+sub+link(NEW)))
            self.assertEqual(NEW,selected(title+link(NEW)+f"<h{rank+1}>Daily Retail Price Range</h{rank+1}>"+link(RANGE)))
            self.assertEqual(NEW,selected(title+link(NEW)+f"<h{rank}>Other report section</h{rank}>"+link(AFC)))
            self.assertEqual(NEW,selected(title+link(NEW)+f"<h{rank-1}>Other report</h{rank-1}>"+link(AFC)))

    def test_strict_selector_and_review_requirements_did_not_opt_in(self):
        # Exercise the old selection path without asserting that it rejects all raw-only sources.
        html=section(link(NEW)).encode()
        fake=Mock(side_effect=[(html,stage.DA_PRICE_MONITORING_PAGE),(PDF,NEW)])
        with patch.object(guard,"select_quarantine_index_link",side_effect=AssertionError("strict opted into raw")),\
             patch.object(stage,"extract_daily_index_links",wraps=stage.extract_daily_index_links) as old:
            self.assertEqual(NEW,stage._download_exact(DAY,fake)[2])
            old.assert_called_once_with(html.decode(),DAY,DAY)

    @unittest.skipUnless(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "raw archive requires POSIX")
    def test_user_cli_writes_only_an_inert_quarantine_for_either_family(self):
        for index_day, url in [(date(2026,12,20),OLD_20),(DAY,NEW)]:
            with self.subTest(url=url), tempfile.TemporaryDirectory() as root:
                target=Path(root).resolve()/"one.quarantine.zip"
                label=f"December {index_day.day}, 2026"
                index=section(link(url,label)).encode()
                fake=Mock(side_effect=[(index,stage.DA_PRICE_MONITORING_PAGE),(PDF,url)])
                output=io.StringIO()
                with patch.object(stage,"_fetch",fake), patch.object(stage,"_read_provenance",side_effect=AssertionError("no parser")),\
                     patch.object(stage,"collect",side_effect=AssertionError("no strict promotion")),\
                     patch("sys.argv",["stage_da_pdf","--report-date",index_day.isoformat(),"--destination",str(target),
                                       "--quarantine-only","--collect"]),redirect_stdout(output):
                    self.assertEqual(0,stage.main())
                entry=json.loads(output.getvalue())
                self.assertEqual("quarantined_unverified",entry["status"])
                self.assertEqual(url,entry["listed_pdf_url"])
                self.assertIsNone(entry["printed_report_date"])
                self.assertIsNone(entry["published_at"])
                for key in ("parsed_prices","checked_cells_or_units","approved_for_ingestion"):
                    self.assertIs(entry[key],False)
                self.assertEqual(2,fake.call_count)
                with ZipFile(target) as bundle:
                    self.assertEqual({"source-index.bin","source-pdf.bin","QUARANTINE.json"},set(bundle.namelist()))
                    self.assertEqual(PDF,bundle.read("source-pdf.bin"))

    @unittest.skipUnless(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "raw archive requires POSIX")
    def test_conflicting_source_cli_writes_no_archive(self):
        with tempfile.TemporaryDirectory() as root:
            target=Path(root).resolve()/"refused.quarantine.zip"
            fake=Mock(side_effect=[(section(link(AFC),link(NEW)).encode(),stage.DA_PRICE_MONITORING_PAGE)])
            with patch.object(stage,"_fetch",fake), patch("sys.argv",["stage_da_pdf","--report-date",DAY.isoformat(),
                    "--destination",str(target),"--quarantine-only","--collect"]),\
                    redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                stage.main()
            self.assertEqual(1,result.exception.code)
            self.assertEqual(1,fake.call_count)
            self.assertFalse(target.exists())
