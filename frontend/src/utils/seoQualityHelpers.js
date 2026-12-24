export function countWords(value) {
  const clean = String(value || '').trim();
  if (!clean) return 0;
  return clean.split(/\s+/).filter(Boolean).length;
}

function summarizeAssessmentResults(results) {
  if (!Array.isArray(results) || results.length === 0) return null;
  let green = 0;
  let orange = 0;
  let red = 0;
  const issues = [];
  for (const item of results) {
    if (!item || typeof item !== 'object') continue;
    const score = typeof item.score === 'number' ? item.score : 0;
    if (score >= 9 || score === 8) {
      green += 1;
    } else if (score >= 5) {
      orange += 1;
      issues.push({ id: item.id || 'check', rating: 'orange', text: item.text || '' });
    } else {
      red += 1;
      issues.push({ id: item.id || 'check', rating: 'red', text: item.text || '' });
    }
  }
  return { counts: { green, orange, red, total: green + orange + red }, issues };
}

function mapStageToUiBadge(raw) {
  const v = String(raw || '').trim().toLowerCase();
  if (v === 'completed' || v === 'passed' || v === 'pass') return 'Passed';
  if (v === 'warning' || v === 'warn') return 'Warning';
  if (v === 'failed' || v === 'fail' || v === 'error') return 'Failed';
  return 'Not Verifiable';
}

/**
 * Normalize a backend /api/wp-worker/jobs/* response into the Dashboard processResult shape.
 * Shared by initial mount restoration and live polling completion so both stay synchronized.
 * Never fabricates missing SEO values or verification statuses.
 */
export function normalizeJobToProcessResult(job, prev = null) {
  if (!job || typeof job !== 'object') return prev || null;
  const payload = job.draft_payload || {};
  const seo = job.seo_metadata || {};
  const reqCats = job.requested_categories || {};
  const assignedCats = Array.isArray(job.assigned_categories) ? job.assigned_categories : [];
  const primaryCategory =
    (assignedCats[0] && assignedCats[0].name) ||
    reqCats.primary ||
    payload.category_primary ||
    prev?.destination?.primary_category ||
    '';

  const allCategories =
    assignedCats.length > 0
      ? assignedCats.map((c) => c.name).filter(Boolean)
      : (Array.isArray(reqCats.all) && reqCats.all.length > 0
          ? reqCats.all
          : (primaryCategory ? [primaryCategory] : []));

  const persistedStages = {
    ...(prev?.stage_statuses || {}),
    ...(job.stage_statuses || {}),
  };

  const hasVerifiedMedia = Boolean(job.featured_media_id);
  const realQaStatus = job.qa_status ? String(job.qa_status).toUpperCase() : null;
  const qaObj = realQaStatus ? { status: realQaStatus } : (prev?.qa_result || null);
  const fiMeta = {
    ...(prev?.envato_result?.data || {}),
    ...(job.featured_image_meta || {}),
  };
  const fiObj = hasVerifiedMedia
    ? { status: 'PASSED', data: { media_id: job.featured_media_id, ...fiMeta } }
    : (persistedStages.featured_image === 'not_verifiable' || Object.keys(fiMeta).length > 0
        ? { status: 'NOT_VERIFIABLE', data: fiMeta }
        : (prev?.envato_result || null));

  const prevAi = prev?.ai_result || {};
  const isDraftSuccess = Boolean(
    job.wp_post_id &&
      ((job.wp_post_status || '').toLowerCase() === 'draft' || persistedStages.wp_draft === 'completed')
  );

  return {
    ...(prev || {}),
    status: job.status || 'completed',
    stage_statuses: persistedStages,
    stages: Array.isArray(job.stages) && job.stages.length > 0 ? job.stages : (prev?.stages || []),
    ai_result: {
      ...prevAi,
      title: seo.title || job.article_title || payload.title || prevAi.title || '',
      slug: seo.slug || payload.slug || prevAi.slug || '',
      focus_keyphrase: seo.focus_keyphrase || payload.focus_keyphrase || prevAi.focus_keyphrase || '',
      synonyms: seo.synonyms !== undefined ? seo.synonyms : (payload.synonyms !== undefined ? payload.synonyms : (prevAi.synonyms || '')),
      seo_title: seo.seo_title || payload.seo_title || prevAi.seo_title || '',
      meta_description: seo.meta_description || payload.excerpt || prevAi.meta_description || '',
      excerpt: seo.excerpt || payload.excerpt || prevAi.excerpt || '',
      seo_title_chars: seo.seo_title_chars ?? prevAi.seo_title_chars ?? null,
      seo_title_width_px: seo.seo_title_width_px ?? prevAi.seo_title_width_px ?? null,
      meta_description_chars: seo.meta_description_chars ?? prevAi.meta_description_chars ?? null,
      conflict_check: seo.conflict_check || prevAi.conflict_check || null,
      yoast_sidecar_summary: seo.yoast_sidecar_summary || prevAi.yoast_sidecar_summary || null,
      fake_headings_detected: seo.fake_headings_detected ?? prevAi.fake_headings_detected ?? null,
      internal_links_count: seo.internal_links_count ?? (Array.isArray(prevAi.internal_links) ? prevAi.internal_links.length : null),
      external_links_count: seo.external_links_count ?? (Array.isArray(prevAi.authority_links) ? prevAi.authority_links.length : null),
      author_designation: seo.author_designation || prevAi.author_designation || '',
    },
    yoast_result: job.yoast_analysis || prev?.yoast_result || null,
    envato_result: fiObj,
    qa_result: qaObj,
    qa_checklist: job.qa_checklist || prev?.qa_checklist || null,
    preflight: job.preflight || prev?.preflight || null,
    draft_result: {
      status: isDraftSuccess ? 'success' : 'error',
      data: {
        id: job.wp_post_id,
        post_id: job.wp_post_id,
        post_status: job.wp_post_status || 'draft',
        featured_media: job.featured_media_id || null,
        link: job.draft_url,
        edit_url: job.edit_url,
      },
    },
    article: {
      ...(prev?.article || {}),
      filename: job.article_filename || job.article_title || payload.title || prev?.article?.filename || '',
    },
    destination: {
      ...(prev?.destination || {}),
      site_name: 'HomeBusinessMag',
      site_url: job.target_url || 'https://homebusinessmag.com',
      title: seo.title || job.article_title || payload.title || prev?.destination?.title || '',
      post_id: job.wp_post_id,
      post_status: job.wp_post_status || 'draft',
      status: job.wp_post_status || 'draft',
      primary_category: primaryCategory,
      category_primary: primaryCategory,
      all_categories: allCategories,
      assigned_categories: assignedCats,
      tags: Array.isArray(job.tags) ? job.tags : (Array.isArray(payload.tags) ? payload.tags : (prev?.destination?.tags || [])),
      author: job.author_name || payload.author_name || prev?.destination?.author || '',
      author_designation: seo.author_designation || prev?.destination?.author_designation || '',
      expert_name: job.expert_name || prev?.destination?.expert_name || '',
      expert_credentials: job.expert_credentials || prev?.destination?.expert_credentials || '',
      featured_media_id: job.featured_media_id || null,
      image_source: fiMeta.source || prev?.destination?.image_source || '',
      image_source_url: fiMeta.source_url || prev?.destination?.image_source_url || '',
      alt_text: fiMeta.alt_text || prev?.destination?.alt_text || '',
      image_title: fiMeta.title || prev?.destination?.image_title || '',
      caption: fiMeta.caption || prev?.destination?.caption || '',
      verification: job.verification || {},
      draft_url: job.draft_url,
      edit_url: job.edit_url,
    },
  };
}

/**
 * Extract unified view model for SeoQualityPanel from pausedSession or processResult
 * across both HomeBusinessMag and EspialSolutions workflows.
 */
export function extractSeoQualityViewModel({ processResult, pausedSession }) {
  const ai = pausedSession?.ai_result || processResult?.ai_result || null;
  const dest = processResult?.destination || {};
  const verification = dest.verification || {};
  const preflight = processResult?.preflight || null;
  const yoast = pausedSession?.yoast_result || processResult?.yoast_result || null;
  const envato = processResult?.envato_result || {};
  const stageStatuses = pausedSession?.stage_statuses || processResult?.stage_statuses || {};

  const kp = (ai?.focus_keyphrase || '').trim();
  const kpWords = countWords(kp);
  const seoTitle = (ai?.seo_title || '').trim();
  const metaDesc = (ai?.meta_description || '').trim();
  const excerpt = (ai?.excerpt || '').trim();
  const slug = (ai?.slug || '').trim();
  const synonyms = (ai?.synonyms || '').trim();

  // Conflict status combines preflight WP checks with local conflict_check
  let conflictStatus = 'Not Verifiable';
  let conflictDetail = 'Live WordPress conflict check not yet run.';
  if (preflight && Array.isArray(preflight.slug_conflicts) && Array.isArray(preflight.title_conflicts)) {
    if (preflight.slug_conflicts.length > 0 || preflight.title_conflicts.length > 0) {
      conflictStatus = 'Failed';
      conflictDetail = 'Matching post or slug found on destination WordPress.';
    } else if (preflight.duplicate_check_verified === true) {
      conflictStatus = 'Passed';
      conflictDetail = 'No slug or title conflicts found on HomeBusinessMag.';
    } else {
      conflictStatus = 'Not Verifiable';
      conflictDetail = (preflight.limitations && preflight.limitations.join('; ')) || 'Partial preflight limitation.';
    }
  } else if (stageStatuses.duplicate_check === 'completed') {
    conflictStatus = 'Passed';
    conflictDetail = 'Duplicate check passed on destination WordPress.';
  } else if (stageStatuses.duplicate_check === 'failed') {
    conflictStatus = 'Failed';
    conflictDetail = 'Duplicate conflict detected.';
  } else if (ai?.conflict_check?.status) {
    conflictStatus = mapStageToUiBadge(ai.conflict_check.status);
    conflictDetail = ai.conflict_check.reason || conflictDetail;
  }

  // Tier 1: WP REST metadata read-back verification (strictly separate from sidecar)
  let seoMetadataSavedTier = { status: 'Not Verifiable', detail: 'WordPress REST meta read-back not performed.', droppedKeys: [] };
  if (verification.seo_metadata_saved === true) {
    seoMetadataSavedTier = {
      status: 'Passed',
      detail: 'All Yoast metadata keys confirmed via WP REST (?context=edit) read-back.',
      droppedKeys: [],
    };
  } else if (verification.seo_metadata_saved === false) {
    const dropped = Array.isArray(verification.dropped_meta_keys) ? verification.dropped_meta_keys : [];
    seoMetadataSavedTier = {
      status: 'Warning',
      detail: dropped.length > 0
        ? `WP REST stripped/rejected ${dropped.length} key(s): ${dropped.join(', ')}. Use Copy Panel below.`
        : 'WP REST could not confirm Yoast meta persistence. Use Copy Panel below.',
      droppedKeys: dropped,
    };
  }

  // Tier 2: Live WordPress Yoast Premium Editor analysis refresh (never inferred from sidecar)
  const yoastEditorRefreshedTier = verification.yoast_analysis_refreshed === true
    ? { status: 'Passed', detail: 'Yoast Editor analysis confirmed refreshed in wp-admin.' }
    : { status: 'Not Verifiable', detail: 'Yoast Premium Editor scoring runs only inside wp-admin Editor JS (open draft once to refresh).' };

  // Tier 3 & 4: Local yoastseo sidecar SEO & Readability summaries
  const sidecarSummary = ai?.yoast_sidecar_summary || null;
  const rawYoastData = yoast?.data?.data || yoast?.data || null;
  const rawSeoObj = rawYoastData?.seo || null;
  const rawReadObj = rawYoastData?.readability || null;

  const seoScore = sidecarSummary?.seo_score ?? rawSeoObj?.score ?? null;
  const seoRating = sidecarSummary?.seo_rating ?? rawSeoObj?.rating ?? null;
  const seoCounts = sidecarSummary?.seo_counts || summarizeAssessmentResults(rawSeoObj?.results)?.counts || null;
  const seoIssues = sidecarSummary?.seo_issues || summarizeAssessmentResults(rawSeoObj?.results)?.issues || [];

  let sidecarSeoStatus = 'Not Verifiable';
  if (seoScore !== null || seoRating) {
    const redCount = seoCounts?.red ?? 0;
    const orangeCount = seoCounts?.orange ?? 0;
    if (String(seoRating).toLowerCase() === 'bad' || redCount > 0) {
      sidecarSeoStatus = redCount >= 4 || String(seoRating).toLowerCase() === 'bad' ? 'Failed' : 'Warning';
    } else if (String(seoRating).toLowerCase() === 'ok' || orangeCount > 0) {
      sidecarSeoStatus = 'Warning';
    } else if (String(seoRating).toLowerCase() === 'good' && redCount === 0) {
      sidecarSeoStatus = 'Passed';
    } else {
      sidecarSeoStatus = 'Warning';
    }
  }

  const readScore = sidecarSummary?.readability_score ?? rawReadObj?.score ?? null;
  const readRating = sidecarSummary?.readability_rating ?? rawReadObj?.rating ?? null;
  const readCounts = sidecarSummary?.readability_counts || summarizeAssessmentResults(rawReadObj?.results)?.counts || null;
  const readIssues = sidecarSummary?.readability_issues || summarizeAssessmentResults(rawReadObj?.results)?.issues || [];

  let sidecarReadStatus = 'Not Verifiable';
  if (readScore !== null || readRating) {
    const redCount = readCounts?.red ?? 0;
    const orangeCount = readCounts?.orange ?? 0;
    if (String(readRating).toLowerCase() === 'bad' || redCount > 0) {
      sidecarReadStatus = redCount >= 3 || String(readRating).toLowerCase() === 'bad' ? 'Failed' : 'Warning';
    } else if (String(readRating).toLowerCase() === 'ok' || orangeCount > 0) {
      sidecarReadStatus = 'Warning';
    } else if (String(readRating).toLowerCase() === 'good' && redCount === 0) {
      sidecarReadStatus = 'Passed';
    } else {
      sidecarReadStatus = 'Warning';
    }
  }

  const featuredMediaId = dest.featured_media_id || processResult?.draft_result?.data?.featured_media || null;
  let featuredImageStatus = 'Not Verifiable';
  if (verification.featured_media_verified === false || stageStatuses.featured_image === 'failed') {
    featuredImageStatus = 'Failed';
  } else if (featuredMediaId && verification.featured_media_verified !== false) {
    featuredImageStatus = 'Passed';
  } else if (stageStatuses.featured_image === 'completed' && featuredMediaId) {
    featuredImageStatus = 'Passed';
  }

  let authorVerifiedStatus = 'Not Verifiable';
  if (verification.author_verified === true) authorVerifiedStatus = 'Passed';
  else if (verification.author_verified === false) authorVerifiedStatus = 'Failed';

  let categoriesVerifiedStatus = 'Not Verifiable';
  if (verification.categories_verified === true) categoriesVerifiedStatus = 'Passed';
  else if (verification.categories_verified === false) categoriesVerifiedStatus = 'Failed';

  const internalItems = Array.isArray(ai?.internal_links) ? ai.internal_links : [];
  const externalItems = Array.isArray(ai?.authority_links) ? ai.authority_links : [];
  const internalCount = ai?.internal_links_count ?? (internalItems.length || null);
  const externalCount = ai?.external_links_count ?? (externalItems.length || null);

  const internalStatus = internalCount === null ? 'Not Verifiable' : (internalCount >= 2 ? 'Passed' : (internalCount === 1 ? 'Warning' : 'Failed'));
  const externalStatus = externalCount === null ? 'Not Verifiable' : (externalCount >= 1 ? 'Passed' : 'Failed');

  const fakeHeadings = ai?.fake_headings_detected ?? null;
  let headingStatus = 'Not Verifiable';
  if (fakeHeadings !== null) {
    headingStatus = fakeHeadings === 0 ? 'Passed' : 'Warning';
  } else if (processResult?.qa_checklist?.content_integrity?.heading_hierarchy?.status) {
    headingStatus = processResult.qa_checklist.content_integrity.heading_hierarchy.status === 'PASS' ? 'Passed' : 'Failed';
  }

  const copyFields = [
    { key: 'focus_keyphrase', label: 'Focus Keyphrase', value: kp },
    { key: 'synonyms', label: 'Keyphrase Synonyms', value: synonyms },
    { key: 'seo_title', label: 'SEO Title', value: seoTitle },
    { key: 'meta_description', label: 'Meta Description', value: metaDesc },
    { key: 'slug', label: 'URL Slug', value: slug },
    { key: 'excerpt', label: 'Excerpt', value: excerpt },
  ].map((f) => ({ ...f, available: Boolean(f.value) }));

  return {
    hasSeoData: Boolean(ai),
    isCompleted: processResult?.status === 'completed',
    postId: dest.post_id || processResult?.draft_result?.data?.post_id || null,
    postStatus: dest.post_status || dest.status || processResult?.draft_result?.data?.post_status || 'draft',
    editUrl: dest.edit_url || dest.url || processResult?.draft_result?.data?.edit_url || null,
    draftUrl: dest.draft_url || processResult?.draft_result?.data?.link || null,
    focusKeyphrase: {
      value: kp,
      wordCount: kpWords,
      withinLimit: kpWords >= 1 && kpWords <= 5,
      conflictStatus,
      conflictDetail,
    },
    synonyms: { value: synonyms },
    seoTitle: {
      value: seoTitle,
      chars: seoTitle.length,
      charsOk: seoTitle.length >= 50 && seoTitle.length <= 60,
      widthPx: ai?.seo_title_width_px ?? null,
      widthOk: ai?.seo_title_width_px != null ? ai.seo_title_width_px <= 600 : null,
    },
    slug: { value: slug, conflictStatus },
    metaDescription: {
      value: metaDesc,
      chars: metaDesc.length,
      charsOk: metaDesc.length >= 140 && metaDesc.length <= 155,
    },
    excerpt: {
      value: excerpt,
      synced: Boolean(excerpt && metaDesc && excerpt.trim() === metaDesc.trim()),
    },
    expert: {
      name: dest.expert_name || pausedSession?.expert_info?.expert_name || '',
      credentials: dest.expert_credentials || pausedSession?.expert_info?.expert_credentials || '',
    },
    wpAuthor: {
      name: dest.author || pausedSession?.author_name || '',
      designation: dest.author_designation || ai?.author_designation || pausedSession?.author_designation || '',
      verifiedStatus: authorVerifiedStatus,
    },
    categories: {
      primary: dest.primary_category || pausedSession?.category_info?.primary || '',
      all: Array.isArray(dest.all_categories) ? dest.all_categories : (pausedSession?.category_info?.all || []),
      assigned: Array.isArray(dest.assigned_categories) ? dest.assigned_categories : [],
      verifiedStatus: categoriesVerifiedStatus,
    },
    featuredImage: {
      filename: dest.filename || envato?.data?.filename || '',
      mediaId: featuredMediaId,
      altText: dest.alt_text || envato?.data?.alt_text || '',
      imageTitle: dest.image_title || envato?.data?.title || envato?.data?.image_title || '',
      caption: dest.caption || envato?.data?.caption || '',
      source: dest.image_source || envato?.data?.source || '',
      sourceUrl: dest.image_source_url || envato?.data?.source_url || '',
      status: featuredImageStatus,
    },
    internalLinks: { count: internalCount, items: internalItems, status: internalStatus },
    externalLinks: { count: externalCount, items: externalItems, status: externalStatus },
    headingCheck: { fakeHeadingsCount: fakeHeadings, status: headingStatus },
    tags: Array.isArray(dest.tags) ? dest.tags : (pausedSession?.explicit_tags || []),
    tiers: {
      seoMetadataSaved: seoMetadataSavedTier,
      yoastEditorRefreshed: yoastEditorRefreshedTier,
      yoastSidecarSeo: {
        status: sidecarSeoStatus,
        score: seoScore,
        rating: seoRating,
        counts: seoCounts,
        issues: seoIssues,
      },
      yoastSidecarReadability: {
        status: sidecarReadStatus,
        score: readScore,
        rating: readRating,
        counts: readCounts,
        issues: readIssues,
      },
    },
    copyFields,
  };
}
