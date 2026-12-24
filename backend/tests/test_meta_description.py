import asyncio
import os
import re
import sys
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import gemini as gemini_service
from services import seo_optimizer


BANNED_PHRASES = (
    "discover",
    "explore",
    "learn more",
    "in this article",
    "dive into",
    "unlock the secrets",
    "everything you need to know",
)


class TestMetaDescriptionGeneration(unittest.TestCase):
    def _assert_valid_meta(self, meta: str, focus_kp: str):
        self.assertTrue(bool(meta and meta.strip()), "Meta description must never be empty")
        self.assertTrue(
            140 <= len(meta) <= 155,
            f"Meta description length {len(meta)} outside 140-155: {meta!r}",
        )
        self.assertIn(focus_kp.lower(), meta.lower(), f"Missing keyphrase {focus_kp!r} in {meta!r}")
        for banned in BANNED_PHRASES:
            self.assertNotRegex(
                meta,
                rf"\b{re.escape(banned)}\b",
                f"Banned filler phrase {banned!r} found in {meta!r}",
            )
        # No keyword stuffing (focus keyphrase shouldn't repeat excessively)
        occ = len(re.findall(re.escape(focus_kp), meta, re.IGNORECASE))
        self.assertLessEqual(occ, 2, f"Keyword stuffing detected ({occ}x): {meta!r}")

    def test_missing_or_empty_description_builds_factual_summary_from_article(self):
        article_html = """
        <h2>Part 1: Overnight Call Routing</h2>
        <p>Missing urgent calls at 2 AM costs service businesses high-value leads. Top 24/7 AI answering services route emergency calls directly by caller intent.</p>
        <p>Evaluating live-transfer speed, custom call scripts, and CRM integration separates reliable platforms from basic voicemail tools.</p>
        """
        kp = "AI answering services"
        title = "Best 24/7 AI Answering Services: Who Picks Up At 2 AM?"
        result = seo_optimizer.optimize_meta_description("", kp, title, article_text=article_html)

        self._assert_valid_meta(result, kp)
        self.assertTrue(
            any(w in result.lower() for w in ("2 am", "live-transfer", "routing", "crm", "urgent", "scripts")),
            f"Expected article-grounded terms in {result!r}",
        )

    def test_filler_phrases_are_removed_or_refined_even_within_140_155_chars(self):
        kp = "small business loans"
        title = "How Small Business Loans Compare Across Lenders"
        article_text = (
            "SBA 7(a) loans offer lower interest rates with longer repayment terms, while online lenders fund qualified borrowers within two days. "
            "Comparing origination fees, collateral rules, and monthly payment schedules helps owners avoid cash flow strain."
        )
        filler_inputs = [
            f"Discover everything you need to know about {kp}. In this article, dive into the best options and learn more today for your growing company.",
            f"Explore {kp} now. Unlock the secrets behind lender approval, compare interest rates, and learn more about fast funding options for your team.",
            f"In this article, discover how {kp} work, dive into lender terms, and learn more about flexible financing options available right now today.",
        ]
        for bad_desc in filler_inputs:
            out = seo_optimizer.optimize_meta_description(bad_desc, kp, title, article_text=article_text)
            self._assert_valid_meta(out, kp)

    def test_uniqueness_and_content_relevance_across_different_blogs(self):
        blog_a_text = (
            "Free YouTube video templates help creators standardize channel intros, branded outros, and vertical Shorts overlays. "
            "Choosing editable templates with commercial usage rights saves editing hours before uploading new episodes."
        )
        blog_b_text = (
            "A second business phone line separates personal family calls from client inquiries on an existing smartphone. "
            "Shared call queues, custom business hours, and local caller ID prevent missed customer callbacks during busy shifts."
        )
        meta_a = seo_optimizer.optimize_meta_description(
            "",
            "YouTube video templates",
            "Free Video Templates For YouTube Creators",
            article_text=blog_a_text,
        )
        meta_b = seo_optimizer.optimize_meta_description(
            "",
            "business phone line",
            "When a Business Phone Line Supports Small Teams",
            article_text=blog_b_text,
        )

        self._assert_valid_meta(meta_a, "YouTube video templates")
        self._assert_valid_meta(meta_b, "business phone line")
        self.assertNotEqual(meta_a, meta_b)
        self.assertTrue(any(w in meta_a.lower() for w in ("intros", "outros", "shorts", "editable", "rights")))
        self.assertTrue(any(w in meta_b.lower() for w in ("smartphone", "queues", "callbacks", "caller", "inquiries")))

    def test_gemini_refines_filler_meta_and_syncs_excerpt_verbatim(self):
        calls = []

        async def fake_call(prompt, expect_json=False):
            calls.append(prompt)
            if len(calls) == 1:
                return (
                    '{"focus_keyphrase":"cash flow forecasting",'
                    '"seo_title":"Cash Flow Forecasting Methods For Small Owners",'
                    '"meta_description":"Discover everything you need to know about cash flow forecasting in this article.",'
                    '"slug":"cash-flow-forecasting",'
                    '"synonyms":"liquidity planning",'
                    '"excerpt":"Discover everything you need to know about cash flow forecasting in this article."}'
                )
            return (
                '{"meta_description":"Cash flow forecasting tracks weekly receivables, supplier invoices, and seasonal payroll reserves so small firms avoid shortfalls."}'
            )

        with patch.object(gemini_service, "_call_gemini", new=fake_call):
            out = asyncio.run(
                gemini_service.generate_seo(
                    article_title="Cash Flow Forecasting Methods For Small Owners",
                    article_text_plain="Tracking weekly receivables, supplier invoices, and seasonal payroll reserves helps firms spot cash gaps early.",
                    client_instructions_html="",
                    parsed_seo={},
                )
            )

        self.assertEqual(len(calls), 2)
        self._assert_valid_meta(out["meta_description"], "cash flow forecasting")
        self.assertEqual(out["excerpt"], out["meta_description"])

    def test_gemini_prompt_explicitly_bans_filler_phrases(self):
        prompt = gemini_service._build_seo_prompt(
            article_title="Remote Payroll Compliance Checklist",
            client_instructions_plain="",
            parsed_seo={},
            article_summary="Multi-state payroll rules require withholding registration and workers compensation updates.",
        )
        for banned in ("Discover", "Explore", "Learn more", "In this article", "Dive into", "Unlock the secrets", "Everything you need to know"):
            self.assertIn(banned, prompt)


if __name__ == "__main__":
    unittest.main()
