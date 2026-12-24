import unittest
import os
import sys

# Ensure backend root is on sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.seo_optimizer import (
    to_title_case,
    format_headings_title_case,
    optimize_introduction,
    optimize_subheadings,
    optimize_keyphrase_density,
    inject_internal_links,
    inject_external_authority_links,
)

class TestSEOOptimizer(unittest.TestCase):
    def test_to_title_case(self):
        self.assertEqual(to_title_case("running a business from home"), "Running a Business from Home")
        self.assertEqual(to_title_case("1. establish dedicated working hours"), "1. Establish Dedicated Working Hours")

    def test_format_headings_title_case(self):
        html = "<h2>running a business from home</h2><p>text</p><h3>evaluate financial workflows</h3>"
        opt, changes = format_headings_title_case(html)
        self.assertIn("Running a Business from Home", opt)
        self.assertIn("Evaluate Financial Workflows", opt)
        self.assertEqual(len(changes), 2)

    def test_optimize_introduction(self):
        html = "<p>For Canadian SMBs, the consequences of a poor hiring decision can be particularly significant.</p>"
        opt, changed = optimize_introduction(html, "Reduce Hiring Risk")
        self.assertTrue(changed)
        self.assertIn("reduce hiring risk", opt.lower())

    def test_optimize_subheadings(self):
        html = "<h2>Identify Daily Operational Delays</h2><p>text</p><h2>Let Routine Work Take Care of Itself</h2>"
        opt, changes = optimize_subheadings(html, "Improve Office Efficiency")
        self.assertTrue(len(changes) > 0)
        self.assertIn("improve office efficiency", opt.lower())

    def test_optimize_keyphrase_density(self):
        html = "<p>Intro paragraph without keyphrase.</p><p>Second paragraph explaining important business details that will help owners succeed.</p><p>Third paragraph with more insights into operational workflows and systems.</p>"
        opt, count = optimize_keyphrase_density(html, "Remote Entrepreneur", min_required=2)
        self.assertGreaterEqual(count, 2)
        self.assertIn("remote entrepreneur", opt.lower())

    def test_inject_internal_links_normalizes_www(self):
        html = "<p>Visit our website at <a href='https://www.homebusinessmag.com/management/'>HBM link</a> for more details.</p>"
        opt, added = inject_internal_links(html, "Some Keyphrase")
        # Ensure www is stripped while preserving quote style
        self.assertIn("href='https://homebusinessmag.com/management/'", opt)
        # Should have added at least 1 more to reach 2
        total_hbm = opt.count("homebusinessmag.com")
        self.assertGreaterEqual(total_hbm, 2)

    def test_inject_external_authority_links(self):
        html = "<p>Developing a strong business strategy helps teams stay ahead of competition.</p>"
        opt, added = inject_external_authority_links(html, "Some Keyphrase")
        self.assertTrue(any(domain in opt for domain in ["entrepreneur.com", "forbes.com"]))

    def test_format_blog_headings_bold_and_title_case_all_words(self):
        from services.seo_optimizer import format_blog_headings
        html = (
            '<h1>best 24/7 ai answering services: who picks up at 2 am?</h1>\n'
            '<p>Normal paragraph text stays untouched with lowercase and no bold.</p>\n'
            '<h2 style="font-weight: normal;">how ai answering services work for teams</h2>\n'
            '<p>Another regular paragraph mentioning features &amp; pricing.</p>\n'
            '<h3><strong>step 1:</strong> comparing <a href="https://example.com">call routing &amp; support</a></h3>\n'
        )
        formatted, changes = format_blog_headings(html)
        self.assertIn(
            '<h1><strong>Best 24/7 AI Answering Services: Who Picks Up At 2 Am?</strong></h1>',
            formatted,
        )
        self.assertIn(
            '<h2><strong>How AI Answering Services Work For Teams</strong></h2>',
            formatted,
        )
        self.assertIn(
            '<h3><strong>Step 1: Comparing <a href="https://example.com">Call Routing &amp; Support</a></strong></h3>',
            formatted,
        )
        # Ensure no double <strong> nesting
        self.assertNotIn("<strong><strong>", formatted)
        # Ensure paragraphs remain completely untouched
        self.assertIn("<p>Normal paragraph text stays untouched with lowercase and no bold.</p>", formatted)
        self.assertIn("<p>Another regular paragraph mentioning features &amp; pricing.</p>", formatted)
        self.assertEqual(len(changes), 3)

    def test_lowercase_it_vs_uppercase_it_acronym_in_headings(self):
        from services.seo_optimizer import format_blog_headings
        html = (
            "<h2>does it work when it supports growing IT teams?</h2>\n"
            "<p>Paragraph keeps it lowercase and IT uppercase.</p>\n"
        )
        formatted, _ = format_blog_headings(html)
        self.assertIn("<h2><strong>Does It Work When It Supports Growing IT Teams?</strong></h2>", formatted)
        self.assertIn("<p>Paragraph keeps it lowercase and IT uppercase.</p>", formatted)


if __name__ == "__main__":
    unittest.main()
