import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from services import documents as doc_service
from services import gemini as gemini_service
from services import seo_optimizer


class TestPhase3SeoEngine(unittest.TestCase):
    def test_trim_seo_title_word_boundary(self):
        long_title = "Small Business Lending Gap Between SBA and Conventional Financing Explained"
        trimmed = gemini_service.trim_seo_title(long_title, focus_keyphrase="Small Business Lending", max_len=60)
        self.assertLessEqual(len(trimmed), 60)
        self.assertTrue(trimmed.startswith("Small Business Lending"))
        # Must not cut mid-word ("Financing" or "Conventional")
        self.assertNotEqual(trimmed[-1], " ")
        self.assertTrue(long_title.startswith(trimmed))

    def test_generate_seo_includes_article_summary_and_conflicts_in_prompt(self):
        captured = {}

        async def fake_call(prompt, expect_json=False):
            captured["prompt"] = prompt
            return (
                '{"focus_keyphrase":"cash flow planning",'
                '"seo_title":"Cash Flow Planning Strategies for Small Businesses",'
                '"meta_description":"Master cash flow planning with practical budgeting habits that help growing small businesses stay resilient through seasonal revenue shifts.",'
                '"slug":"cash-flow-planning-strategies",'
                '"synonyms":"liquidity management, working capital planning",'
                '"excerpt":"Master cash flow planning with practical budgeting habits that help growing small businesses stay resilient through seasonal revenue shifts."}'
            )

        with patch.object(gemini_service, "_call_gemini", new=fake_call):
            out = asyncio.run(
                gemini_service.generate_seo(
                    article_title="Cash Flow Planning Strategies for Small Businesses",
                    article_text_plain="Healthy reserves help owners navigate slow quarters without emergency debt.",
                    client_instructions_html="",
                    parsed_seo={},
                    existing_keyphrases=["business loans"],
                )
            )
        self.assertIn("Healthy reserves help owners", captured["prompt"])
        self.assertIn("business loans", captured["prompt"])
        self.assertEqual(out["synonyms"], "liquidity management, working capital planning")
        self.assertLessEqual(len(out["seo_title"]), 60)

    def test_validate_anchor_text(self):
        ok, _ = seo_optimizer.validate_anchor_text("small business operations")
        self.assertTrue(ok)
        ok_bad_generic, _ = seo_optimizer.validate_anchor_text("click here")
        self.assertFalse(ok_bad_generic)
        ok_bad_single, _ = seo_optimizer.validate_anchor_text("business")
        self.assertFalse(ok_bad_single)
        ok_bad_stop, _ = seo_optimizer.validate_anchor_text("the of business")
        self.assertFalse(ok_bad_stop)

    def test_measure_yoast_title_width(self):
        narrow = seo_optimizer.measure_yoast_title_width("illicit little title")
        wide = seo_optimizer.measure_yoast_title_width("WWWWWWWWWWWWWWWWWWWW")
        self.assertGreater(wide, narrow)

    def test_check_keyphrase_and_slug_conflicts_honest_states(self):
        # Conflict found locally -> warning
        c_warn = seo_optimizer.check_keyphrase_and_slug_conflicts(
            "lending gap",
            "lending-gap-guide",
            existing_keyphrases=["Lending Gap"],
            existing_slugs=["other-slug"],
            wp_preflight_verified=False,
        )
        self.assertEqual(c_warn["status"], "warning")
        self.assertTrue(c_warn["keyphrase_conflict"])
        self.assertFalse(c_warn["slug_conflict"])

        # No local conflict, NO live WP preflight -> not_verifiable (never lies about global uniqueness)
        c_nv = seo_optimizer.check_keyphrase_and_slug_conflicts(
            "unique phrase",
            "unique-phrase",
            existing_keyphrases=["other"],
            wp_preflight_verified=False,
        )
        self.assertEqual(c_nv["status"], "not_verifiable")
        self.assertGreaterEqual(len(c_nv["limitations"]), 1)

        # Live WP preflight verified, zero conflicts -> passed
        c_ok = seo_optimizer.check_keyphrase_and_slug_conflicts(
            "unique phrase",
            "unique-phrase",
            existing_keyphrases=[],
            wp_preflight_verified=True,
        )
        self.assertEqual(c_ok["status"], "passed")

    def test_evaluate_yoast_sidecar_summary_separates_editor_verification(self):
        mock_sidecar = {
            "status": "PASSED",
            "data": {
                "title_width_px": 460,
                "seo": {
                    "score": 82,
                    "rating": "good",
                    "results": [
                        {"id": "a", "score": 9},
                        {"id": "b", "score": 6},
                        {"id": "c", "score": 3},
                    ],
                },
                "readability": {
                    "score": 75,
                    "rating": "good",
                    "results": [
                        {"id": "r1", "score": 9},
                    ],
                },
            },
        }
        summary = seo_optimizer.evaluate_yoast_sidecar_summary(mock_sidecar)
        self.assertEqual(summary["status"], "passed")
        self.assertEqual(summary["engine"], "yoastseo_sidecar")
        self.assertFalse(summary["premium_editor_verified"])
        self.assertEqual(summary["seo_counts"], {"green": 1, "orange": 1, "red": 1, "total": 3})

        # Unavailable sidecar -> not_verifiable
        unavail = seo_optimizer.evaluate_yoast_sidecar_summary(None)
        self.assertEqual(unavail["status"], "not_verifiable")
        self.assertFalse(unavail["premium_editor_verified"])

    def test_capitalize_image_link_text(self):
        html = '<p><a href="https://example.com"><img src="a.jpg" alt="test"> source photo credit</a></p>'
        out = doc_service.capitalize_image_link_text(html)
        self.assertIn("> Source photo credit</a>", out)

        # Normal non-image link untouched
        plain = '<p>Read our <a href="https://example.com">helpful guide</a> today.</p>'
        self.assertEqual(doc_service.capitalize_image_link_text(plain), plain)

    def test_detect_bold_fake_headings(self):
        html = (
            "<p><strong>Why Planning Matters</strong></p>"
            "<p>Regular body paragraph explaining details.</p>"
            "<p><strong>This is a full sentence.</strong></p>"
        )
        suspects = doc_service.detect_bold_fake_headings(html)
        self.assertEqual(suspects, ["Why Planning Matters"])


if __name__ == "__main__":
    unittest.main()
