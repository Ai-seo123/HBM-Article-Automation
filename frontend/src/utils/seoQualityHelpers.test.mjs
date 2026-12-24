import test from 'node:test';
import assert from 'node:assert/strict';
import {
  countWords,
  normalizeJobToProcessResult,
  extractSeoQualityViewModel,
} from './seoQualityHelpers.js';

test('Phase 4 job with partial dropped Yoast keys separates sidecar vs WP editor and populates Copy Panel', () => {
  const backendJob = {
    job_id: 'job-p4-1',
    status: 'completed',
    target_url: 'https://homebusinessmag.com',
    article_title: 'How Smart Systems Boost Revenue',
    article_filename: 'smart-systems.docx',
    stage_statuses: {
      docx_download: 'completed',
      docx_extraction: 'completed',
      duplicate_check: 'completed',
      gemini_content: 'completed',
      seo_metadata: 'completed',
      links_processing: 'completed',
      yoast_validation: 'completed',
      featured_image: 'completed',
      wp_draft: 'completed',
      qa_verification: 'not_verifiable',
    },
    seo_metadata: {
      title: 'How Smart Systems Boost Revenue',
      focus_keyphrase: 'smart systems boost',
      synonyms: 'automated business systems',
      seo_title: 'Smart Systems Boost Revenue for Growing Teams Today',
      seo_title_chars: 51,
      seo_title_width_px: 440,
      slug: 'smart-systems-boost-revenue',
      meta_description: 'Discover how smart systems boost small business revenue by automating daily operations, reducing costly manual errors, and scaling output.',
      meta_description_chars: 141,
      excerpt: 'Discover how smart systems boost small business revenue by automating daily operations, reducing costly manual errors, and scaling output.',
      internal_links_count: 2,
      external_links_count: 1,
      fake_headings_detected: 0,
      yoast_sidecar_summary: {
        seo_score: 90,
        seo_rating: 'good',
        seo_counts: { green: 12, orange: 0, red: 0, total: 12 },
        seo_issues: [],
        readability_score: 82,
        readability_rating: 'good',
        readability_counts: { green: 6, orange: 1, red: 0, total: 7 },
        readability_issues: [{ id: 'passiveVoice', rating: 'orange', text: 'Slightly high passive voice.' }],
      },
    },
    preflight: {
      slug_conflicts: [],
      title_conflicts: [],
      duplicate_check_verified: true,
    },
    requested_categories: { primary: 'Management', featured: false, all: ['Management'] },
    assigned_categories: [{ id: 18, name: 'Management', slug: 'management' }],
    author_name: 'Shelby Cara',
    expert_name: 'Dr. Jordan Hale',
    expert_credentials: 'MBA',
    tags: ['automation'],
    featured_media_id: 9001,
    featured_image_meta: {
      filename: 'hero.jpg',
      content_type: 'image/jpeg',
      alt_text: 'smart systems boost',
      title: 'How Smart Systems Boost Revenue',
      caption: '',
    },
    verification: {
      seo_metadata_saved: false,
      dropped_meta_keys: ['_yoast_wpseo_title', '_yoast_wpseo_metadesc'],
      yoast_analysis_refreshed: false,
      featured_media_verified: true,
      categories_verified: true,
      author_verified: true,
    },
    wp_post_id: 226100,
    wp_post_status: 'draft',
    draft_url: 'https://homebusinessmag.com/?p=226100',
    edit_url: 'https://homebusinessmag.com/wp-admin/post.php?post=226100&action=edit',
  };

  const prev = {
    ai_result: {
      internal_links: [{ anchor: 'smart workflows', url: 'https://homebusinessmag.com/a' }, { anchor: 'business operations', url: 'https://homebusinessmag.com/b' }],
      authority_links: [{ anchor: 'small business study', url: 'https://www.forbes.com/example' }],
    },
  };

  const normalized = normalizeJobToProcessResult(backendJob, prev);
  const vm = extractSeoQualityViewModel({ processResult: normalized, pausedSession: null });

  assert.equal(vm.focusKeyphrase.conflictStatus, 'Passed');
  assert.equal(vm.tiers.seoMetadataSaved.status, 'Warning');
  assert.deepEqual(vm.tiers.seoMetadataSaved.droppedKeys, ['_yoast_wpseo_title', '_yoast_wpseo_metadesc']);
  assert.equal(vm.tiers.yoastEditorRefreshed.status, 'Not Verifiable');
  assert.equal(vm.tiers.yoastSidecarSeo.status, 'Passed');
  assert.equal(vm.tiers.yoastSidecarReadability.status, 'Warning');
  assert.equal(vm.featuredImage.status, 'Passed');
  assert.equal(vm.featuredImage.mediaId, 9001);
  assert.equal(vm.categories.verifiedStatus, 'Passed');
  assert.equal(vm.wpAuthor.verifiedStatus, 'Passed');
  assert.equal(vm.expert.name, 'Dr. Jordan Hale');
  assert.equal(vm.internalLinks.count, 2);
  assert.equal(vm.internalLinks.status, 'Passed');
  assert.equal(vm.externalLinks.status, 'Passed');
  assert.equal(vm.headingCheck.status, 'Passed');
  assert.equal(vm.excerpt.synced, true);
  assert.ok(vm.copyFields.every((f) => f.available === true));
});

test('Legacy Post ID 225176 retains Not Verifiable for unverified checks and does not invent missing Copy Panel fields', () => {
  const legacy225176 = {
    job_id: 'be286874-389e-429f-9219-fe08b7c4f852',
    status: 'completed',
    wp_post_id: 225176,
    wp_post_status: 'draft',
    article_title: '7 Best Email Marketing Agencies In London',
    article_filename: '7 Best Email Marketing Agencies In London.docx',
    author_name: 'Shelby Cara',
    requested_categories: { primary: 'London', featured: true, all: ['London', 'Featured'] },
    seo_metadata: {
      focus_keyphrase: 'Email Marketing Agencies',
      seo_title: '', // simulate missing optional field
      slug: 'email-marketing-agencies-7-best-london',
      synonyms: '',
      meta_description: '',
      excerpt: '',
    },
    yoast_analysis: {
      status: 'PASSED',
      data: {
        data: {
          seo: {
            score: 86,
            rating: 'good',
            results: [
              { id: 'images', score: 3, text: 'No images' },
              { id: 'textLength', score: 9, text: 'Good length' },
            ],
          },
          readability: {
            score: 90,
            rating: 'good',
            results: [
              { id: 'passiveVoice', score: 9, text: 'Great!' },
            ],
          },
        },
      },
    },
    featured_media_id: null,
    featured_image_meta: { filename: 'us.jpg', content_type: 'image/jpeg', alt_text: 'Email Marketing Agencies' },
    stage_statuses: {
      docx_download: 'completed',
      docx_extraction: 'completed',
      duplicate_check: 'not_verifiable',
      gemini_content: 'completed',
      seo_metadata: 'completed',
      links_processing: 'completed',
      yoast_validation: 'completed',
      featured_image: 'not_verifiable',
      wp_draft: 'completed',
      qa_verification: 'not_verifiable',
    },
  };

  const normalized = normalizeJobToProcessResult(legacy225176);
  const vm = extractSeoQualityViewModel({ processResult: normalized, pausedSession: null });

  assert.equal(vm.focusKeyphrase.conflictStatus, 'Not Verifiable');
  assert.equal(vm.tiers.seoMetadataSaved.status, 'Not Verifiable');
  assert.equal(vm.tiers.yoastEditorRefreshed.status, 'Not Verifiable');
  assert.equal(vm.featuredImage.status, 'Not Verifiable');
  assert.equal(vm.wpAuthor.verifiedStatus, 'Not Verifiable');
  assert.equal(vm.categories.verifiedStatus, 'Not Verifiable');
  assert.equal(vm.tiers.yoastSidecarSeo.status, 'Warning'); // has 1 red item -> never blindly Passed
  assert.equal(vm.tiers.yoastSidecarReadability.status, 'Passed');

  const synField = vm.copyFields.find((f) => f.key === 'synonyms');
  assert.equal(synField.value, '');
  assert.equal(synField.available, false);
});

test('EspialSolutions REST processResult renders cleanly without inventing verification flags', () => {
  const espialResult = {
    status: 'completed',
    stage_statuses: { duplicate_check: 'completed', featured_image: 'completed', wp_draft: 'completed' },
    ai_result: {
      title: 'Espial Test Article',
      focus_keyphrase: 'Espial Test',
      synonyms: 'Espial Trial',
      seo_title: 'Espial Test Article Guide for Small Businesses Today',
      slug: 'espial-test-article',
      meta_description: 'A'.repeat(145),
      excerpt: 'A'.repeat(145),
      internal_links: [{ url: 'https://espialsolutions.com/1' }, { url: 'https://espialsolutions.com/2' }],
      authority_links: [{ url: 'https://www.forbes.com/a' }],
    },
    destination: {
      site_name: 'EspialSolutions',
      post_id: 26790,
      status: 'draft',
      primary_category: 'Internet Technology',
      all_categories: ['Internet Technology'],
      author: 'Shayla Hirsch',
      featured_media_id: 4411,
      alt_text: 'Espial Test',
    },
  };

  const vm = extractSeoQualityViewModel({ processResult: espialResult, pausedSession: null });
  assert.equal(vm.postId, 26790);
  assert.equal(vm.featuredImage.status, 'Passed');
  assert.equal(vm.internalLinks.status, 'Passed');
  assert.equal(vm.externalLinks.status, 'Passed');
  assert.equal(vm.tiers.seoMetadataSaved.status, 'Not Verifiable');
  assert.equal(vm.tiers.yoastEditorRefreshed.status, 'Not Verifiable');
  assert.equal(countWords(vm.focusKeyphrase.value), 2);
});

test('Author designation is preserved separately while missing AUTHOR reports Not Verifiable', () => {
  const jobWithDesignation = {
    job_id: 'job-desig-1',
    status: 'completed',
    wp_post_id: 226200,
    wp_post_status: 'draft',
    author_name: 'Richard Henderson',
    seo_metadata: {
      focus_keyphrase: 'gold trading',
      author_designation: 'Publisher, HBM',
    },
    verification: { author_verified: true },
  };
  const norm1 = normalizeJobToProcessResult(jobWithDesignation);
  const vm1 = extractSeoQualityViewModel({ processResult: norm1, pausedSession: null });
  assert.equal(vm1.wpAuthor.name, 'Richard Henderson');
  assert.equal(vm1.wpAuthor.designation, 'Publisher, HBM');
  assert.equal(vm1.wpAuthor.verifiedStatus, 'Passed');

  const jobMissingAuthor = {
    job_id: 'job-no-auth-1',
    status: 'completed',
    wp_post_id: 226201,
    wp_post_status: 'draft',
    author_name: null,
    seo_metadata: { focus_keyphrase: 'ai answering' },
    verification: {},
  };
  const norm2 = normalizeJobToProcessResult(jobMissingAuthor);
  const vm2 = extractSeoQualityViewModel({ processResult: norm2, pausedSession: null });
  assert.equal(vm2.wpAuthor.name, '');
  assert.equal(vm2.wpAuthor.verifiedStatus, 'Not Verifiable');
});
