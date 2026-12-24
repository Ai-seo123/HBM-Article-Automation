import { useState } from 'react'
import { extractSeoQualityViewModel } from '../utils/seoQualityHelpers'

function VerificationBadge({ status, title }) {
  const base = 'text-[10px] font-bold px-2 py-0.5 rounded-full border shrink-0'
  if (status === 'Passed') {
    return <span title={title} className={`${base} bg-emerald-100 text-emerald-700 border-emerald-200`}>Passed</span>
  }
  if (status === 'Warning') {
    return <span title={title} className={`${base} bg-amber-100 text-amber-800 border-amber-300`}>Warning</span>
  }
  if (status === 'Failed') {
    return <span title={title} className={`${base} bg-red-100 text-red-700 border-red-200`}>Failed</span>
  }
  return <span title={title} className={`${base} bg-slate-100 text-slate-600 border-slate-300`}>Not Verifiable</span>
}

export default function SeoQualityPanel({ processResult, pausedSession, compact = false }) {
  const [copiedKey, setCopiedKey] = useState(null)
  const [showCopyPanel, setShowCopyPanel] = useState(false)
  const [showSidecarDetails, setShowSidecarDetails] = useState(false)

  const vm = extractSeoQualityViewModel({ processResult, pausedSession })
  if (!vm.hasSeoData) return null

  const droppedKeys = vm.tiers.seoMetadataSaved.droppedKeys || []
  const shouldAutoExpandCopy =
    vm.tiers.seoMetadataSaved.status === 'Warning' || droppedKeys.length > 0
  const isCopyVisible = showCopyPanel || shouldAutoExpandCopy

  function handleCopy(key, val) {
    if (!val || !navigator?.clipboard?.writeText) return
    navigator.clipboard.writeText(String(val))
    setCopiedKey(key)
    setTimeout(() => setCopiedKey((cur) => (cur === key ? null : cur)), 1800)
  }

  return (
    <div className="space-y-2.5 text-xs">
      {/* 1. Focus Keyphrase & Conflict */}
      <div className="bg-indigo-50/80 border border-indigo-200 rounded-lg p-2.5 space-y-1">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[10px] font-bold text-indigo-900 uppercase">Focus Keyphrase</span>
          <div className="flex items-center gap-1.5">
            {vm.focusKeyphrase.value && (
              <span className={`text-[9px] font-semibold px-1.5 py-0.5 rounded border ${
                vm.focusKeyphrase.withinLimit
                  ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                  : 'bg-amber-50 text-amber-700 border-amber-200'
              }`}>
                {vm.focusKeyphrase.wordCount} {vm.focusKeyphrase.wordCount === 1 ? 'word' : 'words'} {vm.focusKeyphrase.withinLimit ? '✓ <=5' : '(>5)'}
              </span>
            )}
            <VerificationBadge status={vm.focusKeyphrase.conflictStatus} title={vm.focusKeyphrase.conflictDetail} />
          </div>
        </div>
        <p className="font-mono font-bold text-indigo-800 break-words">
          {vm.focusKeyphrase.value || '—'}
        </p>
        {vm.focusKeyphrase.conflictDetail && (
          <p className="text-[10px] text-indigo-700/80">{vm.focusKeyphrase.conflictDetail}</p>
        )}
      </div>

      {/* 2. Synonyms */}
      <div className="bg-slate-50 border border-slate-200 rounded-lg p-2">
        <p className="text-[10px] font-bold text-slate-400 uppercase">Keyphrase Synonyms</p>
        <p className="text-slate-700 font-medium mt-0.5 break-words">{vm.synonyms.value || '—'}</p>
      </div>

      {/* 3. SEO Title */}
      <div>
        <div className="flex items-center justify-between gap-2">
          <p className="text-[10px] font-bold text-slate-400 uppercase">SEO Title</p>
          <div className="flex items-center gap-1">
            <span className={`text-[9px] font-bold px-1.5 py-0.5 rounded border ${
              vm.seoTitle.charsOk ? 'bg-emerald-100 text-emerald-700 border-emerald-200' : 'bg-amber-100 text-amber-700 border-amber-200'
            }`}>
              {vm.seoTitle.chars} chars
            </span>
            {vm.seoTitle.widthPx != null && (
              <span className={`text-[9px] font-bold px-1.5 py-0.5 rounded border ${
                vm.seoTitle.widthOk ? 'bg-emerald-100 text-emerald-700 border-emerald-200' : 'bg-red-100 text-red-700 border-red-200'
              }`}>
                {vm.seoTitle.widthPx}px / 600px
              </span>
            )}
          </div>
        </div>
        <p className="text-slate-800 font-medium mt-0.5">{vm.seoTitle.value || '—'}</p>
      </div>

      {/* 4. URL Slug */}
      <div>
        <div className="flex items-center justify-between gap-2">
          <p className="text-[10px] font-bold text-slate-400 uppercase">URL Slug</p>
          <VerificationBadge status={vm.slug.conflictStatus} title={vm.focusKeyphrase.conflictDetail} />
        </div>
        <p className="text-slate-700 font-mono text-[11px] mt-0.5 break-all">{vm.slug.value || '—'}</p>
      </div>

      {/* 5. Meta Description */}
      <div>
        <div className="flex items-center justify-between gap-2">
          <p className="text-[10px] font-bold text-slate-400 uppercase">Meta Description</p>
          <span className={`text-[9px] font-bold px-1.5 py-0.5 rounded border ${
            vm.metaDescription.charsOk ? 'bg-emerald-100 text-emerald-700 border-emerald-200' : 'bg-red-100 text-red-600 border-red-200'
          }`}>
            {vm.metaDescription.chars} chars {vm.metaDescription.charsOk ? '✓ 140–155' : '✗ target 140–155'}
          </span>
        </div>
        <p className="text-slate-600 mt-0.5 leading-relaxed">{vm.metaDescription.value || '—'}</p>
      </div>

      {/* 6. Excerpt */}
      <div>
        <div className="flex items-center justify-between gap-2">
          <p className="text-[10px] font-bold text-slate-400 uppercase">Article Excerpt</p>
          <span className={`text-[9px] font-bold px-1.5 py-0.5 rounded border ${
            vm.excerpt.synced ? 'bg-emerald-100 text-emerald-700 border-emerald-200' : 'bg-slate-100 text-slate-600 border-slate-200'
          }`}>
            {vm.excerpt.synced ? '✓ Synced' : (vm.excerpt.value ? 'Custom' : 'Missing')}
          </span>
        </div>
        <p className="text-slate-600 mt-0.5 leading-relaxed">{vm.excerpt.value || '—'}</p>
      </div>

      {/* 7 & 8. Categories & Author / Expert */}
      <div className="grid grid-cols-2 gap-2 pt-1.5 border-t border-slate-100">
        <div>
          <div className="flex items-center justify-between gap-1">
            <p className="text-[10px] font-bold text-slate-400 uppercase">Categories</p>
            <VerificationBadge status={vm.categories.verifiedStatus} />
          </div>
          <p className="text-slate-800 font-semibold mt-0.5">
            {vm.categories.all.length > 0 ? vm.categories.all.join(', ') : (vm.categories.primary || '—')}
          </p>
          {vm.categories.assigned.length > 0 && (
            <p className="text-[10px] text-slate-500">
              WP IDs: {vm.categories.assigned.map((c) => `#${c.id}`).join(', ')}
            </p>
          )}
        </div>
        <div>
          <div className="flex items-center justify-between gap-1">
            <p className="text-[10px] font-bold text-slate-400 uppercase">WP Author</p>
            <VerificationBadge status={vm.wpAuthor.verifiedStatus} />
          </div>
          <p className="text-slate-800 font-semibold mt-0.5">{vm.wpAuthor.name || 'Missing in Basecamp'}</p>
          {vm.wpAuthor.designation && (
            <p className="text-[10px] text-slate-500">Designation: {vm.wpAuthor.designation}</p>
          )}
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2 pt-1 border-t border-slate-100">
        <div>
          <p className="text-[10px] font-bold text-slate-400 uppercase">Article Expert</p>
          <p className="text-slate-700 font-medium mt-0.5">
            {vm.expert.name ? `${vm.expert.name}${vm.expert.credentials ? ` (${vm.expert.credentials})` : ''}` : 'None in instructions'}
          </p>
        </div>
        <div>
          <p className="text-[10px] font-bold text-slate-400 uppercase">Explicit Tags</p>
          <p className="text-slate-700 mt-0.5">
            {vm.tags.length > 0 ? vm.tags.join(', ') : 'None requested'}
          </p>
        </div>
      </div>

      {/* 10 & 11. Featured Image & Alt Text */}
      <div className="bg-slate-50 border border-slate-200 rounded-lg p-2.5 space-y-1">
        <div className="flex items-center justify-between gap-2">
          <p className="text-[10px] font-bold text-slate-500 uppercase">Featured Image</p>
          <VerificationBadge status={vm.featuredImage.status} />
        </div>
        <div className="grid grid-cols-2 gap-2 text-[11px]">
          <div>
            <span className="text-slate-400 block text-[10px]">Media ID / File</span>
            <span className="font-mono text-slate-800 font-semibold">
              {vm.featuredImage.mediaId ? `#${vm.featuredImage.mediaId}` : '—'}
              {vm.featuredImage.filename ? ` (${vm.featuredImage.filename})` : ''}
            </span>
          </div>
          <div>
            <span className="text-slate-400 block text-[10px]">Alt Text</span>
            <span className="text-slate-700 break-words">{vm.featuredImage.altText || '—'}</span>
          </div>
        </div>
        {vm.featuredImage.sourceUrl && (
          <a
            href={vm.featuredImage.sourceUrl}
            target="_blank"
            rel="noreferrer"
            className="text-[10px] text-indigo-600 hover:underline block truncate"
          >
            Source: {vm.featuredImage.sourceUrl} ↗
          </a>
        )}
      </div>

      {/* 12, 13 & 14. Links & Heading Integrity */}
      <div className="grid grid-cols-3 gap-1.5 pt-1 border-t border-slate-100">
        <div className="bg-slate-50 border border-slate-200 rounded p-2 text-center">
          <span className="text-[9px] font-bold text-slate-400 uppercase block">Internal Links</span>
          <span className="font-bold text-slate-800 block my-0.5">{vm.internalLinks.count ?? '—'}</span>
          <VerificationBadge status={vm.internalLinks.status} />
        </div>
        <div className="bg-slate-50 border border-slate-200 rounded p-2 text-center">
          <span className="text-[9px] font-bold text-slate-400 uppercase block">Authority Links</span>
          <span className="font-bold text-slate-800 block my-0.5">{vm.externalLinks.count ?? '—'}</span>
          <VerificationBadge status={vm.externalLinks.status} />
        </div>
        <div className="bg-slate-50 border border-slate-200 rounded p-2 text-center">
          <span className="text-[9px] font-bold text-slate-400 uppercase block">Headings</span>
          <span className="font-bold text-slate-800 block my-0.5 text-[10px]">
            {vm.headingCheck.fakeHeadingsCount != null ? `${vm.headingCheck.fakeHeadingsCount} bold-fake` : 'H2–H4'}
          </span>
          <VerificationBadge status={vm.headingCheck.status} />
        </div>
      </div>

      {/* 4-Tier Honest Verification Matrix (Sidecar strictly separated from WP Editor) */}
      <div className="bg-white border border-slate-200 rounded-lg p-2.5 space-y-1.5">
        <div className="flex items-center justify-between">
          <p className="text-[10px] font-bold text-slate-700 uppercase tracking-wide">
            SEO & Yoast Verification (4-Tier)
          </p>
          {(vm.tiers.yoastSidecarSeo.issues.length > 0 || vm.tiers.yoastSidecarReadability.issues.length > 0) && (
            <button
              type="button"
              onClick={() => setShowSidecarDetails((s) => !s)}
              className="text-[10px] text-indigo-600 hover:underline font-semibold"
            >
              {showSidecarDetails ? 'Hide Sidecar Notes' : 'Sidecar Notes'}
            </button>
          )}
        </div>

        <div className="space-y-1 text-[11px]">
          <div className="flex items-center justify-between gap-2 py-0.5 border-b border-slate-50">
            <span className="text-slate-600">1. WP REST Meta Read-Back</span>
            <VerificationBadge status={vm.tiers.seoMetadataSaved.status} title={vm.tiers.seoMetadataSaved.detail} />
          </div>
          {vm.tiers.seoMetadataSaved.status !== 'Not Verifiable' && (
            <p className="text-[10px] text-slate-500 pb-0.5">{vm.tiers.seoMetadataSaved.detail}</p>
          )}

          <div className="flex items-center justify-between gap-2 py-0.5 border-b border-slate-50">
            <span className="text-slate-600">2. Yoast WP Editor Refreshed</span>
            <VerificationBadge status={vm.tiers.yoastEditorRefreshed.status} title={vm.tiers.yoastEditorRefreshed.detail} />
          </div>

          <div className="flex items-center justify-between gap-2 py-0.5 border-b border-slate-50">
            <span className="text-slate-600">
              3. Yoast Sidecar SEO Preview
              {vm.tiers.yoastSidecarSeo.score != null && ` (${vm.tiers.yoastSidecarSeo.score})`}
            </span>
            <VerificationBadge status={vm.tiers.yoastSidecarSeo.status} />
          </div>
          {vm.tiers.yoastSidecarSeo.counts && (
            <p className="text-[10px] text-slate-500">
              Green: {vm.tiers.yoastSidecarSeo.counts.green} · Orange: {vm.tiers.yoastSidecarSeo.counts.orange} · Red: {vm.tiers.yoastSidecarSeo.counts.red}
            </p>
          )}

          <div className="flex items-center justify-between gap-2 py-0.5">
            <span className="text-slate-600">
              4. Yoast Sidecar Readability
              {vm.tiers.yoastSidecarReadability.score != null && ` (${vm.tiers.yoastSidecarReadability.score})`}
            </span>
            <VerificationBadge status={vm.tiers.yoastSidecarReadability.status} />
          </div>
          {vm.tiers.yoastSidecarReadability.counts && (
            <p className="text-[10px] text-slate-500">
              Green: {vm.tiers.yoastSidecarReadability.counts.green} · Orange: {vm.tiers.yoastSidecarReadability.counts.orange} · Red: {vm.tiers.yoastSidecarReadability.counts.red}
            </p>
          )}
        </div>

        {showSidecarDetails && (
          <div className="mt-1.5 pt-1.5 border-t border-slate-200 space-y-1 max-h-36 overflow-y-auto text-[10px]">
            {[...vm.tiers.yoastSidecarSeo.issues, ...vm.tiers.yoastSidecarReadability.issues].map((iss, idx) => (
              <div key={idx} className="text-slate-600">
                <span className={`font-bold uppercase mr-1 ${iss.rating === 'red' ? 'text-red-600' : 'text-amber-700'}`}>
                  [{iss.rating}]
                </span>
                <span>{iss.text.replace(/<[^>]+>/g, '')}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* One-Click Yoast Copy Panel Fallback */}
      <div className={`border rounded-lg p-2.5 ${shouldAutoExpandCopy ? 'bg-amber-50 border-amber-300' : 'bg-slate-50 border-slate-200'}`}>
        <div className="flex items-center justify-between gap-2">
          <span className={`text-[10px] font-bold uppercase ${shouldAutoExpandCopy ? 'text-amber-900' : 'text-slate-600'}`}>
            {shouldAutoExpandCopy ? '⚠ Yoast Manual Copy Panel (REST Unexposed)' : 'Yoast Copy Panel'}
          </span>
          {!shouldAutoExpandCopy && (
            <button
              type="button"
              onClick={() => setShowCopyPanel((s) => !s)}
              className="text-[10px] text-indigo-600 hover:underline font-semibold"
            >
              {isCopyVisible ? 'Hide' : 'Show Copy Buttons'}
            </button>
          )}
        </div>

        {isCopyVisible && (
          <div className="mt-2 space-y-1.5">
            {vm.copyFields.map((field) => (
              <div key={field.key} className="flex items-center justify-between gap-2 bg-white border border-slate-200 rounded px-2 py-1">
                <div className="min-w-0 flex-1">
                  <span className="text-[9px] font-bold text-slate-400 uppercase block">{field.label}</span>
                  <span className="text-[11px] text-slate-700 truncate block">{field.available ? field.value : '—'}</span>
                </div>
                {field.available ? (
                  <button
                    type="button"
                    onClick={() => handleCopy(field.key, field.value)}
                    className="px-2 py-0.5 rounded bg-indigo-50 hover:bg-indigo-100 border border-indigo-200 text-[10px] font-semibold text-indigo-700 shrink-0"
                  >
                    {copiedKey === field.key ? '✓ Copied' : 'Copy'}
                  </button>
                ) : (
                  <span className="text-[9px] text-slate-400 italic shrink-0">Unavailable</span>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* WordPress Post Link */}
      {!compact && vm.postId && (
        <div className="bg-emerald-50 border border-emerald-200 rounded-lg p-2.5 flex items-center justify-between">
          <div>
            <p className="text-[10px] font-bold text-emerald-800 uppercase">WordPress Draft #{vm.postId}</p>
            <p className="text-[11px] text-emerald-700 font-medium capitalize">Status: {vm.postStatus}</p>
          </div>
          {vm.editUrl && (
            <a href={vm.editUrl} target="_blank" rel="noopener noreferrer" className="text-[11px] font-bold text-emerald-700 hover:underline">
              Open Editor ↗
            </a>
          )}
        </div>
      )}
    </div>
  )
}
