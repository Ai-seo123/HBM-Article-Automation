export function getHbmBookmarkletUrl(apiBase) {
  const cleanApi = String(apiBase || '').replace(/\/+$/, '');
  const raw = `(async function(){try{
if(location.origin!=='https://homebusinessmag.com'||!location.pathname.startsWith('/wp-admin')){alert('Run this bookmarklet on https://homebusinessmag.com/wp-admin/');return;}
const nonce=window.wpApiSettings&&window.wpApiSettings.nonce;
if(!nonce){alert('WordPress REST nonce not found. Open Posts -> Add New in wp-admin and try again.');return;}
const rawCode=prompt('Paste the One-Time HBM Handoff Code from Dashboard:');
if(!rawCode||!rawCode.includes('|'))return;
const splitIdx=rawCode.indexOf('|');
const jobId=rawCode.slice(0,splitIdx).trim();
const tok=rawCode.slice(splitIdx+1).trim();
if(!jobId||!tok){alert('Invalid Handoff Code format.');return;}
const api=${JSON.stringify(cleanApi)};
const wpBase='https://homebusinessmag.com/wp-json/wp/v2';
const bHdr={'Authorization':'Bearer '+tok,'Content-Type':'application/json'};
const wpJson=(path,opts)=>fetch(wpBase+path,{credentials:'same-origin',...(opts||{}),headers:{'X-WP-Nonce':nonce,...((opts&&opts.headers)||{})}});
const norm=(s)=>String(s||'').replace(/<[^>]+>/g,' ').replace(/&amp;/g,'&').replace(/&#038;/g,'&').replace(/&#8217;|&rsquo;|&lsquo;/g,"'").replace(/&#8211;|&#8212;|&ndash;|&mdash;/g,'-').replace(/\\s+/g,' ').trim().toLowerCase();
const slugify=(s)=>String(s||'').toLowerCase().trim().replace(/[^a-z0-9]+/g,'-').replace(/^-+|-+$/g,'');
const reportFail=async(msg,extra)=>{try{await fetch(api+'/api/wp-worker/jobs/'+jobId+'/status',{method:'POST',headers:bHdr,body:JSON.stringify({status:'failed',error_message:msg,...(extra||{})})});}catch(_){}alert(msg);};
const stRes=await fetch(api+'/api/wp-worker/jobs/'+jobId+'/status',{method:'POST',headers:bHdr,body:JSON.stringify({status:'logged_in'})});
if(!stRes.ok){alert('Failed to verify handoff token (HTTP '+stRes.status+').');return;}
let payload=null;let terminalMsg='';
const pollDeadline=Date.now()+540000;
while(true){
const pr=await fetch(api+'/api/wp-worker/jobs/'+jobId+'/poll',{headers:{'Authorization':'Bearer '+tok}});
if(!pr.ok){terminalMsg=(pr.status===401||pr.status===403)?'Handoff token expired or refreshed (HTTP '+pr.status+'). Copy the fresh One-Time Code from Dashboard and rerun Continue HBM Workflow.':'Handoff session rejected (HTTP '+pr.status+').';break;}
const pd=await pr.json();
if(pd.status==='cancelled'||pd.status==='failed'||pd.status==='completed'){terminalMsg='Job ended with status: '+pd.status;break;}
if(pd.draft_payload){payload=pd.draft_payload;break;}
if(Date.now()>=pollDeadline)break;
await new Promise(r=>setTimeout(r,2500));
}
if(!payload){alert(terminalMsg||'Timed out waiting for article payload after 9 minutes. Complete Stage 8 image approval in Dashboard, copy the fresh One-Time Code, and rerun Continue HBM Workflow.');return;}
const limitations=[];let dupVerified=true;
const slugConflicts=[];const titleConflicts=[];
if(payload.slug){
const sr=await wpJson('/posts?slug='+encodeURIComponent(payload.slug)+'&status=any&context=edit&per_page=10',{method:'GET'});
if(sr.ok){const sList=await sr.json();for(const p of sList){if((p.slug||'').toLowerCase()===String(payload.slug).toLowerCase()){slugConflicts.push({id:p.id,status:p.status,slug:p.slug,link:p.link});}}}
else{dupVerified=false;limitations.push('Slug preflight HTTP '+sr.status);}
}
if(payload.title){
const tr=await wpJson('/posts?search='+encodeURIComponent(payload.title)+'&status=any&per_page=10',{method:'GET'});
if(tr.ok){const tList=await tr.json();const nTarget=norm(payload.title);for(const p of tList){const pTitle=(p.title&&(p.title.raw||p.title.rendered))||'';if(norm(pTitle)===nTarget){titleConflicts.push({id:p.id,status:p.status,title:pTitle,link:p.link});}}}
else{dupVerified=false;limitations.push('Title preflight HTTP '+tr.status);}
}
let resolvedAuthorId=null;const wpAuthors=[];
const reqAuthor=String(payload.author_name||'').trim();
if(reqAuthor){
const aNorm=norm(reqAuthor);
const gSuf={jr:1,sr:1,ii:1,iii:1,iv:1,v:1};
const baseNm=(s)=>{const c=norm(s);const ci=c.indexOf(',');if(ci>0){const l=c.slice(0,ci).trim();const r=c.slice(ci+1).trim().replace(/\\./g,'');if(l&&r&&!gSuf[r])return l;}const pm=c.match(/^(.+?)\\s*\\(([^)]+)\\)\\s*$/);return pm?pm[1].trim():c;};
const addUsers=(arr,mp)=>{if(Array.isArray(arr))for(const u of arr)if(u&&u.id!=null)mp.set(u.id,u);};
const findMatch=(list)=>{const ex=list.filter(u=>norm(u.name)===aNorm||norm(u.slug)===aNorm||norm(u.username)===aNorm);if(ex.length>0)return ex;return list.filter(u=>{const b=baseNm(u.name);return b&&b!==norm(u.name)&&b===aNorm;});};
const uMap=new Map();
let ur=await wpJson('/users?per_page=100&search='+encodeURIComponent(reqAuthor),{method:'GET'});
if(!ur.ok){await reportFail('Failed to look up requested author "'+reqAuthor+'" (HTTP '+ur.status+').');return;}
addUsers(await ur.json(),uMap);
let matches=findMatch(Array.from(uMap.values()));
if(matches.length===0){
const parts=reqAuthor.split(/\\s+/).filter(t=>t.length>=3);
if(parts.length>1){for(const t of [parts[0],parts[parts.length-1]]){const tr2=await wpJson('/users?per_page=100&search='+encodeURIComponent(t),{method:'GET'});if(tr2.ok)addUsers(await tr2.json(),uMap);}matches=findMatch(Array.from(uMap.values()));}
}
if(matches.length===0){
const urId=await wpJson('/users?per_page=100&orderby=id&order=asc',{method:'GET'});
if(urId.ok){addUsers(await urId.json(),uMap);matches=findMatch(Array.from(uMap.values()));}
}
if(matches.length===0){
const urAll=await wpJson('/users?per_page=100&page=1',{method:'GET'});
if(urAll.ok){
addUsers(await urAll.json(),uMap);
const tp=Math.min(parseInt((urAll.headers&&urAll.headers.get&&urAll.headers.get('X-WP-TotalPages'))||'1',10)||1,25);
for(let p=2;p<=tp;p+=5){
const batch=[];for(let k=p;k<p+5&&k<=tp;k++)batch.push(wpJson('/users?per_page=100&page='+k,{method:'GET'}).then(r=>r.ok?r.json():[]).catch(()=>[]));
const pages=await Promise.all(batch);for(const pg of pages)addUsers(pg,uMap);
if(findMatch(Array.from(uMap.values())).length>0)break;
}
}
matches=findMatch(Array.from(uMap.values()));
}
for(const u of [...matches,...Array.from(uMap.values()).filter(x=>!matches.includes(x))].slice(0,100)){wpAuthors.push({id:u.id,name:u.name,slug:u.slug});}
if(matches.length!==1){
const reason=matches.length===0?'Requested WordPress author not found (exact match required): '+reqAuthor:'Ambiguous WordPress author matches ('+matches.length+') for: '+reqAuthor;
try{await fetch(api+'/api/wp-worker/jobs/'+jobId+'/preflight',{method:'POST',headers:bHdr,body:JSON.stringify({slug_conflicts:slugConflicts,title_conflicts:titleConflicts,wp_authors:wpAuthors,duplicate_check_verified:dupVerified,limitations:[...limitations,reason]})});}catch(_){}
await reportFail(reason);return;
}
resolvedAuthorId=matches[0].id;
}
if(slugConflicts.length>0||titleConflicts.length>0){
const hit=slugConflicts[0]||titleConflicts[0];
try{await fetch(api+'/api/wp-worker/jobs/'+jobId+'/preflight',{method:'POST',headers:bHdr,body:JSON.stringify({slug_conflicts:slugConflicts,title_conflicts:titleConflicts,wp_authors:wpAuthors,duplicate_check_verified:dupVerified,limitations})});}catch(_){}
await reportFail('Duplicate article or slug detected on HomeBusinessMag (Post #'+hit.id+', status: '+hit.status+').');return;
}
try{await fetch(api+'/api/wp-worker/jobs/'+jobId+'/preflight',{method:'POST',headers:bHdr,body:JSON.stringify({slug_conflicts:slugConflicts,title_conflicts:titleConflicts,wp_authors:wpAuthors,duplicate_check_verified:dupVerified,limitations})});}catch(_){}
const reqCats=(Array.isArray(payload.categories_requested)&&payload.categories_requested.length)?payload.categories_requested:(payload.category_primary?[payload.category_primary]:[]);
const allowCatCreate=payload.allow_category_create===true;
const catIds=[];const assignedCats=[];
for(const rawCat of reqCats){
const cName=String(rawCat||'').trim();if(!cName)continue;
const cNorm=norm(cName);const cSlug=slugify(cName);
const cRes=await wpJson('/categories?per_page=100&search='+encodeURIComponent(cName),{method:'GET'});
let match=null;
if(cRes.ok){const cList=await cRes.json();match=cList.find(c=>norm(c.name)===cNorm||(c.slug||'').toLowerCase()===cSlug);}
if(!match&&allowCatCreate){
const mkRes=await wpJson('/categories',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:cName})});
if(mkRes.ok){const mkData=await mkRes.json();if(mkData&&mkData.id)match=mkData;}
}
if(!match||!match.id){
await reportFail('WordPress category not found'+(allowCatCreate?' (create failed)':' (creation not authorized)')+': '+cName);return;
}
if(!catIds.includes(match.id)){catIds.push(match.id);assignedCats.push({id:match.id,name:match.name||cName,slug:match.slug||cSlug});}
}
const tagIds=[];
if(Array.isArray(payload.tags)&&payload.tags.length>0){
for(const rawTag of payload.tags){
const tName=String(rawTag||'').trim();if(!tName)continue;
const tNorm=norm(tName);const tSlug=slugify(tName);
const tRes=await wpJson('/tags?per_page=100&search='+encodeURIComponent(tName),{method:'GET'});
let tMatch=null;
if(tRes.ok){const tList=await tRes.json();tMatch=tList.find(t=>norm(t.name)===tNorm||(t.slug||'').toLowerCase()===tSlug);}
if(!tMatch&&allowCatCreate){
const mkTag=await wpJson('/tags',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:tName})});
if(mkTag.ok){const md=await mkTag.json();if(md&&md.id)tMatch=md;}
}
if(!tMatch||!tMatch.id){await reportFail('Requested WordPress tag not found: '+tName);return;}
if(!tagIds.includes(tMatch.id))tagIds.push(tMatch.id);
}
}
let featuredMediaId=null;let mediaMetaUpdated=null;
const fiMeta=payload.featured_image_meta||(payload.featured_image?{filename:payload.featured_image.filename,content_type:payload.featured_image.content_type,alt_text:payload.featured_image.alt_text,title:payload.featured_image.title,caption:payload.featured_image.caption}:null);
if(fiMeta&&fiMeta.filename){
const imgRes=await fetch(api+'/api/wp-worker/jobs/'+jobId+'/image',{headers:{'Authorization':'Bearer '+tok}});
if(!imgRes.ok){await reportFail('Failed to fetch approved featured image from backend (HTTP '+imgRes.status+').');return;}
const imgBuf=await imgRes.arrayBuffer();
if(!imgBuf||!imgBuf.byteLength){await reportFail('Featured image binary is empty.');return;}
const safeFn=String(fiMeta.filename||'featured.jpg').replace(/["\\r\\n]/g,'');
const mRes=await wpJson('/media',{method:'POST',headers:{'Content-Type':fiMeta.content_type||'image/jpeg','Content-Disposition':'attachment; filename="'+safeFn+'"'},body:new Uint8Array(imgBuf)});
const mData=mRes.ok?await mRes.json():null;
if(!mRes.ok||!mData||!mData.id){await reportFail('WordPress featured image upload failed (HTTP '+mRes.status+').');return;}
featuredMediaId=mData.id;
const metaUpd=await wpJson('/media/'+featuredMediaId,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({alt_text:fiMeta.alt_text||'',title:fiMeta.title||'',caption:fiMeta.caption||''})});
mediaMetaUpdated=metaUpd.ok;
}
let postContent=String(payload.content||'');
let inlineUploaded=0;
if(Array.isArray(payload.inline_images)&&payload.inline_images.length>0){
for(const inImg of payload.inline_images){
const inRes=await fetch(api+'/api/wp-worker/jobs/'+jobId+'/inline-images/'+inImg.index,{headers:{'Authorization':'Bearer '+tok}});
if(!inRes.ok){await reportFail('Failed to fetch inline image #'+inImg.index+' (HTTP '+inRes.status+').');return;}
const inBuf=await inRes.arrayBuffer();
if(!inBuf||!inBuf.byteLength){await reportFail('Inline image #'+inImg.index+' binary is empty.');return;}
const inFn=String(inImg.filename||'inline.jpg').replace(/["\\r\\n]/g,'');
const upIn=await wpJson('/media',{method:'POST',headers:{'Content-Type':inImg.content_type||'image/jpeg','Content-Disposition':'attachment; filename="'+inFn+'"'},body:new Uint8Array(inBuf)});
const upData=upIn.ok?await upIn.json():null;
if(!upIn.ok||!upData||!upData.id||!upData.source_url){await reportFail('WordPress inline image upload failed (HTTP '+upIn.status+').');return;}
if(inImg.alt_text){await wpJson('/media/'+upData.id,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({alt_text:inImg.alt_text})});}
const escFn=inFn.replace(/[.*+?^\${}()|[\\]\\\\]/g,'\\\\$&');
const srcRe=new RegExp('(<img\\\\b[^>]*\\\\bsrc\\\\s*=\\\\s*[\\x27"])(?:[^\\x27"]*\\\\/)?'+escFn+'([\\x27"])','gi');
postContent=postContent.replace(srcRe,'$1'+upData.source_url+'$2');
inlineUploaded++;
}
}
const sentMeta=(payload.meta&&typeof payload.meta==='object')?payload.meta:{};
const postBody={title:payload.title||'',content:postContent,slug:payload.slug||'',excerpt:payload.excerpt||'',status:'draft'};
if(catIds.length>0)postBody.categories=catIds;
if(featuredMediaId)postBody.featured_media=featuredMediaId;
if(resolvedAuthorId)postBody.author=resolvedAuthorId;
if(tagIds.length>0)postBody.tags=tagIds;
if(Object.keys(sentMeta).length>0)postBody.meta=sentMeta;
const wpRes=await wpJson('/posts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(postBody)});
const wpData=await wpRes.json().catch(()=>({}));
if(!wpRes.ok||!wpData||!wpData.id){await reportFail('Draft creation failed (HTTP '+wpRes.status+'): '+(wpData&&wpData.message?wpData.message:'unknown error'));return;}
const rbRes=await wpJson('/posts/'+wpData.id+'?context=edit',{method:'GET'});
let rbData=rbRes.ok?await rbRes.json():null;
let actualStatus=(rbData&&rbData.status)||wpData.status;
let draftRecoveryAttempted=false;let draftRecoverySucceeded=null;
if(actualStatus!=='draft'){
draftRecoveryAttempted=true;
await wpJson('/posts/'+wpData.id,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({status:'draft'})});
const rb2=await wpJson('/posts/'+wpData.id+'?context=edit',{method:'GET'});
if(rb2.ok){rbData=await rb2.json();actualStatus=rbData.status;}
draftRecoverySucceeded=(actualStatus==='draft');
if(!draftRecoverySucceeded){
await reportFail('CRITICAL Security Violation: Post #'+wpData.id+' read back as "'+actualStatus+'" and safe recovery to draft failed.',{wp_post_id:wpData.id,wp_post_status:actualStatus,verification:{draft_recovery_attempted:true,draft_recovery_succeeded:false}});
return;
}
}
const rbMeta=(rbData&&rbData.meta&&typeof rbData.meta==='object')?rbData.meta:{};
const yoastMetaFields={};const droppedMetaKeys=[];
for(const [k,v] of Object.entries(sentMeta)){
const got=rbMeta[k];
const saved=got!==undefined&&got!==null&&String(got)===String(v);
yoastMetaFields[k]={sent:v,read_back:got===undefined?null:got,saved};
if(!saved)droppedMetaKeys.push(k);
}
const seoMetaSaved=Object.keys(sentMeta).length>0?(droppedMetaKeys.length===0):null;
const rbCats=Array.isArray(rbData&&rbData.categories)?rbData.categories:[];
const catsVerified=catIds.length>0?catIds.every(id=>rbCats.includes(id)):null;
const mediaVerified=featuredMediaId?((rbData&&rbData.featured_media)===featuredMediaId):null;
const authorVerified=resolvedAuthorId?((rbData&&rbData.author)===resolvedAuthorId):null;
const verification={seo_metadata_saved:seoMetaSaved,dropped_meta_keys:droppedMetaKeys,yoast_meta_fields:yoastMetaFields,yoast_analysis_refreshed:false,featured_media_verified:mediaVerified,featured_media_meta_updated:featuredMediaId?mediaMetaUpdated:null,categories_verified:catsVerified,author_verified:authorVerified,inline_images_uploaded:inlineUploaded,draft_recovery_attempted:draftRecoveryAttempted,draft_recovery_succeeded:draftRecoverySucceeded};
const doneRes=await fetch(api+'/api/wp-worker/jobs/'+jobId+'/status',{method:'POST',headers:bHdr,body:JSON.stringify({status:'completed',wp_post_id:wpData.id,wp_post_status:actualStatus,draft_url:(rbData&&rbData.link)||wpData.link||('https://homebusinessmag.com/?p='+wpData.id),edit_url:'https://homebusinessmag.com/wp-admin/post.php?post='+wpData.id+'&action=edit',featured_media_id:featuredMediaId||null,assigned_categories:assignedCats,author_id:resolvedAuthorId||(rbData&&rbData.author)||null,verification})});
if(!doneRes.ok){alert('Draft saved (Post ID: '+wpData.id+') but failed to notify Dashboard (HTTP '+doneRes.status+').');return;}
const metaWarn=droppedMetaKeys.length>0?'\\nWarning: WordPress REST stripped/rejected Yoast meta keys: '+droppedMetaKeys.join(', ')+' (use Dashboard Copy Panel in wp-admin editor).':'';
alert('Draft saved on HomeBusinessMag! Post ID: '+wpData.id+' (status: '+actualStatus+')'+metaWarn);
}catch(e){alert('HBM Bookmarklet Error: '+(e&&e.message?e.message:e));}})();`;
  const code = raw.replace(/\r?\n+/g, ' ').replace(/\s{2,}/g, ' ').trim();
  return `javascript:${code}`;
}

export function getHbmQaReadOnlyBookmarkletUrl(apiBase) {
  const cleanApi = String(apiBase || '').replace(/\/+$/, '');
  const raw = `(async function(){try{
if(location.origin!=='https://homebusinessmag.com'||!location.pathname.startsWith('/wp-admin')){alert('Run this Read-Only QA bookmarklet on https://homebusinessmag.com/wp-admin/');return;}
const nonce=window.wpApiSettings&&window.wpApiSettings.nonce;
if(!nonce){alert('WordPress REST nonce not found. Open Posts in wp-admin and try again.');return;}
const rawCode=prompt('Paste the One-Time HBM QA Code from Dashboard:');
if(rawCode===null)return;
const trimmed=rawCode.trim();
if(!trimmed){alert('No One-Time QA Code was entered.');return;}
if(trimmed.startsWith('javascript:')){alert('You pasted the Read-Only QA Bookmarklet URL instead of the One-Time QA Code. Save that URL as a Chrome bookmark, then click "Copy One-Time QA Code" in Dashboard and paste the code here.');return;}
if(!trimmed.includes('|')){alert('Invalid QA Code format. Expected session_id|hbmqa_token (copied from "Copy One-Time QA Code" in Dashboard).');return;}
const segs=trimmed.split('|').map(s=>s.trim());
if(segs.length<2||segs.length>3){alert('Invalid QA Code format. Expected session_id|hbmqa_token or session_id|hbmqa_token|post_id.');return;}
const sid=segs[0];const tok=segs[1];
if(!sid||!tok){alert('Invalid QA Code format. Session ID or token is missing.');return;}
if(!tok.startsWith('hbmqa_')){alert('Invalid QA Code token prefix. Make sure you clicked "Copy One-Time QA Code" in QA Only mode (not Create Draft).');return;}
let reqPostId=null;
if(segs.length===3){
if(!/^\\d+$/.test(segs[2])){alert('Invalid Post ID in QA Code. Expected a positive numeric Post ID.');return;}
reqPostId=parseInt(segs[2],10);
if(!reqPostId||reqPostId<=0){alert('Invalid Post ID in QA Code. Expected a positive numeric Post ID.');return;}
}
const api=${JSON.stringify(cleanApi)};
const wpBase='https://homebusinessmag.com/wp-json/wp/v2';
const wpGet=(p)=>fetch(wpBase+p,{method:'GET',credentials:'same-origin',headers:{'X-WP-Nonce':nonce}});
const bHdr={'Authorization':'Bearer '+tok,'Content-Type':'application/json'};
const norm=(s)=>String(s||'').replace(/<[^>]+>/g,' ').replace(/&amp;/g,'&').replace(/&#038;/g,'&').replace(/&#8217;|&rsquo;|&lsquo;/g,"'").replace(/&#8211;|&#8212;|&ndash;|&mdash;/g,'-').replace(/\\s+/g,' ').trim().toLowerCase();
const drRes=await wpGet('/posts?status=draft&per_page=30&context=edit&_fields=id,title,slug,date,modified,link,status,author,featured_media');
if(!drRes.ok){alert('Failed to read HBM drafts from WordPress (HTTP '+drRes.status+').');return;}
const rawDrafts=await drRes.json();
const drafts=(Array.isArray(rawDrafts)?rawDrafts:[]).map(d=>({
id:d.id,
title:typeof d.title==='object'&&d.title?(d.title.raw||d.title.rendered||''):String(d.title||''),
slug:d.slug||'',
date:d.date||'',
modified:d.modified||'',
link:d.link||'',
status:d.status||'draft',
author:typeof d.author==='number'?d.author:null,
featured_media:typeof d.featured_media==='number'?d.featured_media:0
}));
const postDraftsRes=await fetch(api+'/api/qa/hbm-session/'+sid+'/drafts',{method:'POST',headers:bHdr,body:JSON.stringify({drafts})});
if(!postDraftsRes.ok){alert('Backend rejected QA draft list (HTTP '+postDraftsRes.status+').');return;}
const targetId=(reqPostId&&reqPostId>0)?reqPostId:(drafts[0]&&drafts[0].id);
if(!targetId){alert('Loaded 0 drafts from HomeBusinessMag (0 WordPress writes).');return;}
const pRes=await wpGet('/posts/'+targetId+'?context=edit');
if(!pRes.ok){alert('Failed to read Post #'+targetId+' (HTTP '+pRes.status+').');return;}
const p=await pRes.json();
const rawTitle=typeof p.title==='object'&&p.title?(p.title.raw||p.title.rendered||''):String(p.title||'');
const rawContent=typeof p.content==='object'&&p.content?(p.content.raw||p.content.rendered||''):String(p.content||'');
const rawExcerpt=typeof p.excerpt==='object'&&p.excerpt?(p.excerpt.raw||p.excerpt.rendered||''):String(p.excerpt||'');
let authorData={};
if(p.author){const ur=await wpGet('/users/'+p.author);if(ur.ok){const u=await ur.json();authorData={id:u.id,name:u.name||'',slug:u.slug||''};}}
let mediaData={};
if(p.featured_media){const mr=await wpGet('/media/'+p.featured_media+'?context=edit');if(mr.ok){const m=await mr.json();mediaData={id:m.id,source_url:m.source_url||'',alt_text:m.alt_text||'',title:m.title&&typeof m.title==='object'?{rendered:m.title.rendered||m.title.raw||''}:{rendered:''},caption:m.caption&&typeof m.caption==='object'?{rendered:m.caption.rendered||m.caption.raw||''}:{rendered:''},media_details:m.media_details?{width:m.media_details.width||null,height:m.media_details.height||null,filesize:m.media_details.filesize||null}:{}};}}
let categories=[];
const cr=await wpGet('/categories?per_page=100');
if(cr.ok){const cArr=await cr.json();if(Array.isArray(cArr))categories=cArr.map(c=>({id:c.id,name:c.name||'',slug:c.slug||''}));}
const conflicts=[];let dupVerified=true;let dupReason='';
const nTitle=norm(rawTitle);
if(nTitle){
const tr=await wpGet('/posts?search='+encodeURIComponent(rawTitle)+'&status=any&per_page=10');
if(tr.ok){const tArr=await tr.json();for(const x of (Array.isArray(tArr)?tArr:[])){const xt=typeof x.title==='object'&&x.title?(x.title.raw||x.title.rendered||''):String(x.title||'');if(x.id!==targetId&&norm(xt)===nTitle){conflicts.push({id:x.id,status:x.status||'',title:xt,slug:x.slug||'',link:x.link||''});}}}else{dupVerified=false;dupReason='Title duplicate check returned HTTP '+tr.status;}
}
if(p.slug){
const sr=await wpGet('/posts?slug='+encodeURIComponent(p.slug)+'&status=any&context=edit&per_page=10');
if(sr.ok){const sArr=await sr.json();for(const x of (Array.isArray(sArr)?sArr:[])){if(x.id!==targetId&&String(x.slug||'').toLowerCase()===String(p.slug).toLowerCase()&&!conflicts.some(c=>c.id===x.id)){const xt=typeof x.title==='object'&&x.title?(x.title.raw||x.title.rendered||''):String(x.title||'');conflicts.push({id:x.id,status:x.status||'',title:xt,slug:x.slug||'',link:x.link||''});}}}else{dupVerified=false;dupReason=(dupReason?dupReason+'; ':'')+'Slug duplicate check returned HTTP '+sr.status;}
}
const snapshot={
post_id:targetId,
post:{
id:p.id,
title:{raw:typeof p.title==='object'&&p.title?(p.title.raw||''):rawTitle,rendered:typeof p.title==='object'&&p.title?(p.title.rendered||''):rawTitle},
content:{raw:typeof p.content==='object'&&p.content?(p.content.raw||''):rawContent,rendered:typeof p.content==='object'&&p.content?(p.content.rendered||''):rawContent},
excerpt:{raw:typeof p.excerpt==='object'&&p.excerpt?(p.excerpt.raw||''):rawExcerpt,rendered:typeof p.excerpt==='object'&&p.excerpt?(p.excerpt.rendered||''):rawExcerpt},
status:p.status||'draft',
slug:p.slug||'',
link:p.link||'',
author:typeof p.author==='number'?p.author:null,
featured_media:typeof p.featured_media==='number'?p.featured_media:0,
categories:Array.isArray(p.categories)?p.categories:[],
tags:Array.isArray(p.tags)?p.tags:[],
meta:p.meta&&typeof p.meta==='object'?p.meta:{}
},
author_data:authorData,
media_data:mediaData,
categories,
duplicate_preflight:{verified:dupVerified,conflicting_posts:conflicts,reason:dupReason}
};
const snapRes=await fetch(api+'/api/qa/hbm-session/'+sid+'/snapshot',{method:'POST',headers:bHdr,body:JSON.stringify(snapshot)});
if(!snapRes.ok){alert('Backend rejected QA snapshot (HTTP '+snapRes.status+').');return;}
alert('Loaded '+drafts.length+' HBM draft(s) and captured read-only snapshot for Post #'+targetId+' (0 WordPress writes). Return to Dashboard and click Run 10-Category QA Audit.');
}catch(e){alert('HBM Read-Only QA Bookmarklet Error: '+(e&&e.message?e.message:e));}})();`;
  const code = raw.replace(/\r?\n+/g, ' ').replace(/\s{2,}/g, ' ').trim();
  return `javascript:${code}`;
}
