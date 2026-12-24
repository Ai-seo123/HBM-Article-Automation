/**
 * Yoast analysis sidecar.
 *
 * Runs Yoast's own `yoastseo` package so the plugin/backend can get a real SEO and
 * readability score, plus the list of failing assessments, before a post is
 * ever created. Yoast has no PHP/Python analyser, which is why this exists.
 *
 * Run it next to WordPress/FastAPI backend:
 *   npm install
 *   BCWP_SECRET=some-long-random-string node server.js
 *
 * Then set the URL and the same secret in the backend .env (BCWP_SECRET).
 *
 * NOTE: yoastseo's internal module paths move between major versions. The
 * package.json here pins a version known to expose these entry points. If you
 * upgrade and the require() calls throw, check the package's exports and adjust
 * the three requires below. Everything else in this file is stable.
 */

const express = require("express");
const { Paper, ContentAssessor, SeoAssessor, interpreters } = require("yoastseo");

// Researchers are per-language. English covers most agency work; add more by
// requiring the matching languageProcessing/languages/<code>/Researcher.
const EnglishResearcher = require("yoastseo/build/languageProcessing/languages/en/Researcher").default;

const app = express();
app.use(express.json({ limit: "4mb" }));

const SECRET = process.env.BCWP_SECRET || "";
const PORT = process.env.PORT || 3939;

// Health check endpoint (public for Render deployment liveness probes & backend ping)
app.get("/health", (req, res) => res.json({ ok: true, service: "yoast-sidecar" }));

// Security middleware: strictly authenticates all other endpoints
app.use((req, res, next) => {
  if (!SECRET) {
    return res.status(500).json({ error: "Server misconfiguration: BCWP_SECRET is not configured." });
  }
  if (req.get("X-BCWP-Secret") !== SECRET) {
    return res.status(403).json({ error: "forbidden" });
  }
  next();
});

function analyzePaper(input) {
  const {
    content = "",
    keyphrase = "",
    synonyms = "",
    title = "",
    description = "",
    slug = "",
    permalink = "",
    locale = "en_US",
    date = "",
  } = input || {};

  const paperOptions = {
    keyword: keyphrase,
    title: title,
    titleWidth: measureTitleWidth(title),
    description: description,
    slug: slug,
    permalink: permalink,
    locale: locale,
    date: date,
  };
  if (synonyms) {
    paperOptions.synonyms = String(synonyms);
  }

  const paper = new Paper(content, paperOptions);
  const researcher = new EnglishResearcher(paper);

  const seoAssessor = new SeoAssessor(researcher, { locale });
  seoAssessor.assess(paper);

  const contentAssessor = new ContentAssessor(researcher, { locale });
  contentAssessor.assess(paper);

  const seoScore = seoAssessor.calculateOverallScore();
  const readScore = contentAssessor.calculateOverallScore();
  const seoResults = collect(seoAssessor);
  const readResults = collect(contentAssessor);

  return {
    engine: "yoastseo_sidecar",
    premium_editor_verified: false,
    premium_features_supported: false,
    title_width_px: paperOptions.titleWidth,
    seo: {
      score: seoScore,
      rating: rate(seoScore),
      counts: summarizeRatings(seoResults),
      results: seoResults,
    },
    readability: {
      score: readScore,
      rating: rate(readScore),
      counts: summarizeRatings(readResults),
      results: readResults,
    },
  };
}

app.post("/analyze", (req, res) => {
  const { content = "", keyphrase = "" } = req.body || {};

  if (!content || !keyphrase) {
    return res.status(400).json({ error: "content and keyphrase are required" });
  }

  try {
    res.json(analyzePaper(req.body));
  } catch (err) {
    console.error("analysis failed", err);
    res.status(500).json({ error: String(err && err.message ? err.message : err) });
  }
});

/**
 * Pull the individual assessment results out of an assessor.
 * Each carries a 0-9 score; under 6 is what keeps the bullet off green.
 */
function collect(assessor) {
  return assessor
    .getValidResults()
    .map((result) => ({
      id: typeof result.getIdentifier === "function" ? result.getIdentifier() : "",
      score: result.getScore(),
      text: stripTags(result.getText()),
    }))
    .sort((a, b) => a.score - b.score);
}

function rate(score) {
  try {
    return interpreters.scoreToRating(score / 10);
  } catch (e) {
    if (score >= 71) return "good";
    if (score >= 41) return "ok";
    return "bad";
  }
}

function stripTags(html) {
  return String(html || "")
    .replace(/<[^>]*>/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function summarizeRatings(results) {
  let green = 0;
  let orange = 0;
  let red = 0;
  for (const r of results || []) {
    if (r.score >= 7) green += 1;
    else if (r.score >= 4) orange += 1;
    else red += 1;
  }
  return { green, orange, red, total: green + orange + red };
}

/**
 * Character-weighted pixel width approximation for Yoast's ~600px Arial 20px SEO title bar.
 */
function measureTitleWidth(title) {
  const s = String(title || "");
  let width = 0;
  for (const ch of s) {
    if ("ilIjrt.,:;!'| ".includes(ch)) width += 4.5;
    else if ("mwMW".includes(ch)) width += 13.5;
    else if (ch >= "A" && ch <= "Z") width += 10.5;
    else width += 8.2;
  }
  return Math.round(width);
}

if (require.main === module) {
  app.listen(PORT, () => {
    console.log(`Yoast analyzer listening on ${PORT}${SECRET ? " (secured)" : " (NO SECRET SET)"}`);
  });
}

module.exports = { app, analyzePaper, measureTitleWidth, summarizeRatings };
