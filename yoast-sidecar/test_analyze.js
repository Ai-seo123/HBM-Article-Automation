const assert = require("assert");
const { analyzePaper, measureTitleWidth, summarizeRatings } = require("./server");

// 1. Character-weighted title width
const narrow = measureTitleWidth("illicit little title");
const wide = measureTitleWidth("WWWWWWWWWWWWWWWWWWWW");
assert(wide > narrow, `Expected wide (${wide}) > narrow (${narrow})`);

// 2. Rating summary counts
const counts = summarizeRatings([
  { id: "a", score: 9 },
  { id: "b", score: 6 },
  { id: "c", score: 3 },
  { id: "d", score: 0 },
]);
assert.deepStrictEqual(counts, { green: 1, orange: 1, red: 2, total: 4 });

// 3. Full Paper analysis separates sidecar from Yoast Premium editor verification
const res = analyzePaper({
  content:
    "<h2>Small Business Lending Guide</h2>" +
    "<p>Small business lending helps owners manage cash flow and plan sustainable growth. " +
    'Read more about <a href="https://homebusinessmag.com/management/">business operations</a> ' +
    'and <a href="https://www.entrepreneur.com/growing-a-business/how-to-choose-the-right-pricing-strategy-for-your-small/471188">pricing strategies</a>.</p>',
  keyphrase: "small business lending",
  synonyms: "commercial financing, startup loans",
  title: "Small Business Lending Guide for Growing Companies",
  description: "Explore small business lending options with practical guidance that helps growing companies compare funding terms and strengthen cash flow.",
  slug: "small-business-lending-guide",
  permalink: "https://homebusinessmag.com/small-business-lending-guide/",
});

assert.strictEqual(res.engine, "yoastseo_sidecar");
assert.strictEqual(res.premium_editor_verified, false);
assert.strictEqual(res.premium_features_supported, false);
assert(typeof res.title_width_px === "number" && res.title_width_px > 0);
assert(res.seo && typeof res.seo.score === "number" && res.seo.counts.total > 0);
assert(res.readability && typeof res.readability.score === "number" && res.readability.counts.total > 0);

console.log("yoast-sidecar test_analyze.js PASSED:", {
  seo_score: res.seo.score,
  seo_rating: res.seo.rating,
  seo_counts: res.seo.counts,
  readability_score: res.readability.score,
  readability_rating: res.readability.rating,
  title_width_px: res.title_width_px,
});
