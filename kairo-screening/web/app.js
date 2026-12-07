"use strict";

const $ = (id) => document.getElementById(id);
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[char]));
const pct = (value) => Math.round(value * 100) + "%";
function candidateLabel(name) {
  const initials = name.trim().split(/\s+/).slice(0, 2).map((part) => part[0]).join("");
  return `<span class="person"><span class="avatar" aria-hidden="true">${escapeHtml(initials)}</span><strong>${escapeHtml(name)}</strong></span>`;
}
function matchDetails(row) {
  const components = row.match_components;
  const evidence = Object.entries(row.resume_matches).map(([criterion, quotes]) =>
    `<li><strong>${escapeHtml(criterion)}</strong><span>${escapeHtml(quotes.join(" ") || "Evidence not found in résumé")}</span></li>`).join("");
  const breakdown = components ? `<p class="muted">Gemini ${pct(components.llm_score)} · Coverage ${pct(components.criterion_coverage)} · BM25 ${pct(components.bm25_score)}</p>
    <p class="muted">Résumé score = 70% Gemini + 20% coverage + 10% BM25.</p>` : "";
  return `<details class="match-details"><summary>Match evidence</summary>${breakdown}<ul>${evidence}</ul></details>`;
}
const scoreMeter = (value, label) => `<div class="score"><meter min="0" max="1" value="${value}" aria-label="${label}"></meter><strong>${pct(value)}</strong></div>`;
const state = {
  stage: 0, maxStage: 0, candidates: [], ranked: [], statuses: {}, reviews: {},
  results: [], scores: {}, assessments: {}, run: null, evidenceRuns: new Map(), active: false, busy: false, demo: false,
};
const sampleInterviews = {
  "demo-a": "assistant: Can you walk me through a Python API you worked on?\nuser: I helped build an inventory API for a retail platform.\nassistant: What did you own on the database side?\nuser: I maintained the PostgreSQL queries that powered the reporting tables.",
  "demo-b": "assistant: Tell me about an API you built and what you personally owned.\nuser: I built the order API in FastAPI and monitored latency after launch.\nassistant: How did you diagnose slow database queries?\nuser: I used the PostgreSQL execution plan to identify an expensive scan and added an index.",
  "demo-c": "assistant: Is now a good time for your screening interview?\nuser: I need to go. Can we do this another time?",
};

async function request(path, data) {
  const options = data === undefined ? {} : {
    method: "POST",
    headers: {"X-Kairo-Request": "1", "Content-Type": data instanceof File ? "application/pdf" : "application/json"},
    body: data instanceof File ? data : JSON.stringify(data),
  };
  const response = await fetch("/api/" + path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

function message(text = "") {
  $("notice").textContent = text;
  $("notice").hidden = !text;
}

function showStage(stage) {
  if (stage > state.maxStage || (state.active && stage < 2)) return;
  const changed = state.stage !== stage;
  state.stage = stage;
  $("stage-title").textContent = ["Role setup", "Candidates", "Voice screening", "Shortlist"][stage];
  for (let index = 0; index < 4; index++) $("stage" + index).hidden = stage !== index;
  document.querySelectorAll("nav [data-stage]").forEach((link) => {
    const target = Number(link.dataset.stage);
    link.disabled = target > state.maxStage || (state.active && target < 2);
    if (target === stage) link.setAttribute("aria-current", "step");
    else link.removeAttribute("aria-current");
  });
  $("demo").disabled = state.active || state.busy;
  if (stage === 3) {
    renderResults();
    autoScoreCompleted();
  }
  if (changed) window.scrollTo(0, 0);
}

function table(headers, rows) {
  return `<div class="table-wrap"><table><thead><tr>${headers.map((item) =>
    `<th scope="col">${item}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}

function badge(label, tone = "") {
  return `<span class="badge ${tone}">${escapeHtml(label)}</span>`;
}

function metrics(items) {
  return items.map(([label, value]) => `<div class="metric"><strong>${value}</strong>${label}</div>`).join("");
}

function setConnection() {
  $("connection").textContent = state.connected ? "Bolna key loaded" : "Live calling unavailable";
  $("connection").parentElement.dataset.connected = Boolean(state.connected);
  $("demo").hidden = state.demo;
  $("live-round").hidden = !state.demo;
  $("demo-notice").hidden = !state.demo;
}

function clearRound() {
  state.ranked = [];
  state.statuses = {};
  state.reviews = {};
  state.results = [];
  state.scores = {};
  state.assessments = {};
  state.run = null;
  state.rankingId = null;
  state.evidenceRuns.clear();
  state.maxStage = 1;
}

function selected() {
  return state.ranked.slice(0, state.config.interview_count);
}

function candidate(id) {
  return state.candidates.find((row) => row.reference_id === id);
}

function renderCandidates() {
  $("candidates").innerHTML = state.candidates.length ?
    table(["Candidate", "Phone with country code", "Résumé", ""], state.candidates.map((row) => {
      const {reference_id: id} = row;
      return `<tr><td><input aria-label="Candidate name" data-id="${id}" data-field="candidate_name" value="${escapeHtml(row.candidate_name)}"></td>
        <td><input aria-label="Phone with country code" type="tel" data-id="${id}" data-field="mobile_number" value="${escapeHtml(row.mobile_number)}"></td>
        <td>${escapeHtml(row.filename)}</td><td><button class="secondary" data-remove="${id}">Remove</button></td></tr>`;
    })) : '<p class="empty">No résumés uploaded yet.</p>';
}

function callDisplay(id, queued = true) {
  const status = state.statuses[id]?.split(" · ")[0];
  if (status === "completed") return badge("Call ended");
  if (status && status !== "Requesting call") return badge(status.replaceAll("-", " "), "warn");
  return badge(status || (queued ? "Ready to call" : "Outside interview cutoff"), "neutral");
}

function renderQueue() {
  const count = state.config.interview_count;
  $("call-metrics").innerHTML = metrics([
    ["Résumés ranked", state.ranked.length], ["Interviews selected", count], ["Shortlist target", state.config.shortlist_count],
  ]);
  $("queue").innerHTML = table(["Rank", "Candidate", "Résumé match", "Call status", "Interview score", "Combined score", "Interview Q&A"], state.ranked.map((row, index) => {
    const id = row.reference_id;
    const person = escapeHtml(candidate(id).candidate_name);
    const scores = state.scores[id];
    const interviewScore = scores ? pct(scores.interview_score) :
      index < count && state.reviews[id]?.status !== "incomplete" ? badge(
        state.assessments[id]?.status === "scoring" ? "AI scoring…" : "Awaiting assessment", "neutral") : "—";
    const combinedScore = scores ? scoreMeter(scores.combined_score, "Combined score") : "—";
    const transcript = state.evidenceRuns.has(id) || (state.demo && sampleInterviews[id]);
    const waiting = state.statuses[id]?.includes(" · ") ? "Call status available" : "Available after the call";
    const interview = transcript
      ? `<button type="button" class="secondary" data-interview="${escapeHtml(id)}" aria-label="Interview Q&amp;A for ${person}">Interview Q&amp;A</button>`
      : index < count ? `<small>${waiting}</small>` : "";
    return `<tr><td><span class="rank-position">${index + 1}</span></td><td>${candidateLabel(candidate(id).candidate_name)}</td>
      <td>${scoreMeter(row.resume_score, "Résumé match")}${matchDetails(row)}</td>
      <td>${callDisplay(id, index < count)}</td><td>${interviewScore}</td><td>${combinedScore}</td><td>${interview}</td></tr>`;
  }));
  $("start").hidden = state.demo;
  $("start").disabled = state.active || !state.connected;
  $("start").textContent = state.active ? "Call queue running" : state.run ? "Resume or check calls" : "Start outbound calls";
}

function interviewTranscript(transcript) {
  const text = typeof transcript === "string" ? transcript.trim() : transcript ? JSON.stringify(transcript, null, 2) : "";
  if (!text) return '<p class="empty">Bolna has no transcript for this call yet. Reopen Q&amp;A to check again.</p>';
  const source = text.split(/\r?\n/);
  const turns = [];
  for (const line of source) {
    const match = line.match(/^\s*(assistant|agent|bot|user|human|candidate|customer)\s*:\s*(.*)$/i);
    if (match) {
      const agent = /^(assistant|agent|bot)$/i.test(match[1]);
      turns.push({role: agent ? "kairo" : "candidate", label: agent ? "Kairo" : "Candidate", text: match[2]});
    } else if (turns.length) {
      turns.at(-1).text += "\n" + line;
    } else if (line.trim()) {
      turns.push({role: "note", label: "Transcript", text: line});
    }
  }
  if (!turns.some((turn) => turn.role !== "note")) {
    return `<pre class="transcript">${escapeHtml(text)}</pre>`;
  }
  return `<ol class="dialogue">${turns.filter((turn) => turn.text.trim()).map((turn) =>
    `<li class="utterance ${turn.role}"><strong>${turn.label}</strong><p>${escapeHtml(turn.text.trim())}</p></li>`).join("")}</ol>`;
}

async function openInterview(id) {
  const dialog = $("interview");
  const heading = $("interview-status");
  const turns = $("interview-turns");
  const scores = state.scores[id];
  $("interview-candidate").textContent = candidate(id).candidate_name;
  $("interview-scores").innerHTML = scores
    ? metrics([["Interview score", pct(scores.interview_score)], ["Combined score", pct(scores.combined_score)]])
    : "";
  $("interview-scores").hidden = !scores;
  heading.textContent = state.demo ? "Sample transcript" : "Loading the Bolna transcript…";
  turns.replaceChildren();
  dialog.showModal();
  if (state.demo) {
    turns.innerHTML = interviewTranscript(sampleInterviews[id]);
    return;
  }
  const requestId = Symbol();
  state.interviewRequest = requestId;
  try {
    const evidence = await request("evidence", {id: state.evidenceRuns.get(id), candidate: id});
    if (!dialog.open || state.interviewRequest !== requestId) return;
    const duration = evidence.duration == null ? "" : ` · ${Math.round(evidence.duration)}s`;
    const reason = evidence.termination ? ` · ${String(evidence.termination).replaceAll("_", " ")}` : "";
    heading.textContent = "Bolna transcript" + duration + reason;
    if (["max_duration_reached", "user_hung_up"].includes(evidence.termination)) {
      heading.textContent += " · Check that the interview finished before rating.";
    }
    turns.innerHTML = interviewTranscript(evidence.transcript);
  } catch (error) {
    if (dialog.open && state.interviewRequest === requestId) heading.textContent = error.message;
  }
}

function renderResults() {
  const queue = selected();
  const reviews = Object.values(state.reviews);
  const reviewed = reviews.filter((row) => row.status === "reviewed").length;
  const completed = queue.filter((row) => state.statuses[row.reference_id]?.startsWith("completed")).length;
  const waiting = queue.filter((row) => !state.reviews[row.reference_id]).length;
  const scoring = queue.some((row) => state.assessments[row.reference_id]?.status === "scoring");
  $("result-metrics").innerHTML = metrics([
    ["Calls ended", completed], ["Interviews scored", reviewed], ["Shortlist target", state.config.shortlist_count],
  ]);
  $("shortlist-state").textContent = scoring ? "AI scoring…" : state.active || waiting ? "Provisional" : "Ready for recruiter";
  $("shortlist-state").className = "badge" + (state.active || waiting || scoring ? " warn" : "");
  $("assess").hidden = state.demo || !queue.some((row) =>
    state.statuses[row.reference_id]?.startsWith("completed") && !state.reviews[row.reference_id]);
  $("assess").disabled = scoring;
  $("assess").textContent = scoring ? "Scoring interview evidence…" : "Retry AI scoring";
  $("results").innerHTML = state.results.length ?
    table(["Rank", "Candidate", "Interview", "Résumé match", "Combined", ""], state.results.map((row, index) =>
      `<tr><td><span class="rank-position">${index + 1}</span></td><td>${candidateLabel(candidate(row.reference_id).candidate_name)}</td>
        <td>${pct(row.interview_score)}</td><td>${pct(row.resume_score)}</td>
        <td>${scoreMeter(row.combined_score, "Combined score")}</td><td><button class="secondary" data-review="${escapeHtml(row.reference_id)}">Adjust scores</button></td></tr>`)) :
    `<p class="empty">${scoring ? "Kairo is assessing interview answers. Your recommended shortlist will appear automatically." :
      completed ? "No scored interviews yet. Check the assessment status below or retry AI scoring. You can also score the evidence manually." :
      "Complete a screening call to generate the recommended shortlist."}</p>`;
  $("review-list").innerHTML = table(["Candidate", "Call status", "Review status", ""], queue.map((row) => {
    const id = row.reference_id;
    const review = state.reviews[id];
    const completedCall = state.statuses[id]?.startsWith("completed");
    const finishedCall = state.statuses[id]?.includes(" · ");
    const callButton = state.demo || completedCall || finishedCall ? "" :
      `<button class="primary" data-call="${escapeHtml(id)}" ${state.active || !state.connected ? "disabled" : ""}>Call candidate</button>`;
    const assessment = state.assessments[id];
    const label = review?.status === "reviewed" ? badge(review.source === "ai" ? "AI scored · editable" : "Recruiter adjusted") :
      review?.status === "incomplete" ? badge("Incomplete · needs review", "warn") :
      assessment?.status === "scoring" ? badge("AI scoring…", "neutral") :
      assessment?.status === "error" ? badge("Scoring needs attention", "warn") : badge("Awaiting call", "neutral");
    const detail = assessment?.status === "error" ? assessment.error : review?.summary;
    return `<tr><td>${candidateLabel(candidate(id).candidate_name)}</td><td>${callDisplay(id)}</td>
      <td>${label}${detail ? `<p class="muted assessment-detail">${escapeHtml(detail)}</p>` : ""}</td><td><div class="row-actions">${callButton}<button class="secondary" data-review="${escapeHtml(id)}">${review ? "Adjust scores" : completedCall ? "Review evidence" : "Record outcome"}</button></div></td></tr>`;
  }));
}

function mergeAssessment(run) {
  Object.assign(state.assessments, run.assessments || {});
  let changed = false;
  for (const [id, review] of Object.entries(run.reviews || {})) {
    // Recruiter edits, including an explicit incomplete outcome, always win.
    if (state.reviews[id] && state.reviews[id].source !== "ai") continue;
    if (JSON.stringify(state.reviews[id]) !== JSON.stringify(review)) {
      state.reviews[id] = review;
      changed = true;
    }
  }
  return changed;
}

async function autoScoreCompleted(retry = false) {
  if (state.demo || state.requestingAssessment || !state.rankingId) return;
  const runs = Object.fromEntries([...state.evidenceRuns].filter(([id]) =>
    !state.reviews[id] && (retry || !state.assessments[id])));
  if (!Object.keys(runs).length) return;
  const rankingId = state.rankingId;
  state.requestingAssessment = true;
  try {
    await request("assess", {config: state.config, ranking_id: state.rankingId, runs});
    if (state.rankingId !== rankingId) return;
    for (const id of Object.keys(runs)) state.assessments[id] = {status: "scoring"};
    monitorAssessments();
  } catch (error) {
    if (state.rankingId !== rankingId) return;
    for (const id of Object.keys(runs)) state.assessments[id] = {status: "error", error: error.message};
  } finally {
    state.requestingAssessment = false;
    if (state.stage === 3) renderResults();
  }
}

async function monitorAssessments() {
  if (!state.rankingId || state.monitoringAssessment === state.rankingId || state.demo) return;
  const rankingId = state.rankingId;
  state.monitoringAssessment = rankingId;
  try {
    let changed = false;
    for (const runId of new Set(state.evidenceRuns.values())) {
      const run = await request("status", {id: runId});
      if (state.rankingId !== rankingId) return;
      changed = mergeAssessment(run) || changed;
    }
    if (changed) await recalculate();
    renderQueue();
    if (state.stage === 3) renderResults();
  } catch (error) {
    if (state.rankingId !== rankingId) return;
    message(error.message);
    // Leave a visible retry path rather than polling an expired session forever.
    for (const assessment of Object.values(state.assessments)) {
      if (assessment.status === "scoring") Object.assign(assessment, {status: "error", error: error.message});
    }
    if (state.stage === 3) renderResults();
  } finally {
    if (state.monitoringAssessment === rankingId) state.monitoringAssessment = null;
    if (state.rankingId === rankingId && Object.values(state.assessments).some((item) => item.status === "scoring")) {
      setTimeout(monitorAssessments, 2000);
    }
  }
}

async function recalculate() {
  const {shortlist, scores} = await request("shortlist", {
    config: state.config, reviews: Object.values(state.reviews), demo: state.demo, ranking_id: state.rankingId,
  });
  state.results = shortlist;
  state.scores = scores;
  renderQueue();
  if (state.stage === 3) renderResults();
}

async function openReview(id) {
  const existing = state.reviews[id];
  const completed = state.statuses[id]?.startsWith("completed");
  state.reviewId = id;
  $("review-title").textContent = candidate(id).candidate_name;
  const band = state.config.screening_requirements?.compensation;
  $("review-budget").hidden = !band;
  if (band) {
    const basis = band.basis === "base" ? "Base salary" : "Total compensation / CTC";
    $("review-budget").textContent = `Employer budget · ${band.currency} ${band.minimum.toLocaleString()}` +
      `–${band.maximum.toLocaleString()} per ${band.period} · ${basis}`;
  }
  $("review-body").textContent = !completed ? "The interview has no completed call to score." :
    state.demo ? "Sample interview evidence is shown below." : "Loading the Bolna transcript…";
  $("review-fields").innerHTML = completed ? state.config.criteria.map((criterion, index) => {
    const item = existing?.ratings?.[criterion.id];
    const choices = ["0 · Not demonstrated", "1 · Partial evidence", "2 · Strong evidence"];
    return `<div class="rating"><strong>${escapeHtml(criterion.terms[0])}</strong>
      <label>Interview rating<select name="score${index}" required><option value="">Choose rating</option>${choices.map((label, score) =>
        `<option value="${score}" ${item?.score === score ? "selected" : ""}>${label}</option>`).join("")}</select></label>
      <label>Evidence from the call<textarea name="evidence${index}" rows="2" required>${escapeHtml(item?.evidence)}</textarea></label></div>`;
  }).join("") + `<div class="rating"><label>Résumé score override (%) · optional<input name="resume_override" type="number" min="0" max="100" step="0.1" placeholder="Keep original résumé score" value="${existing?.resume_score_override == null ? "" : existing.resume_score_override * 100}"></label><p class="muted">Adjust only after checking résumé evidence. Saving recalculates the combined score and recommendation.</p></div>` : "";
  if (existing?.summary) $("review-body").textContent = "AI assessment: " + existing.summary;
  const save = $("review-form").querySelector('[type="submit"], button.primary');
  save.hidden = !completed;
  save.disabled = !state.demo;
  $("incomplete").disabled = state.active && !completed;
  $("review").showModal();
  if (completed && !state.demo) {
    try {
      const evidence = await request("evidence", {id: state.evidenceRuns.get(id), candidate: id});
      if (state.reviewId !== id) return;
      const duration = evidence.duration == null ? "" : ` · ${Math.round(evidence.duration)}s`;
      const reason = evidence.termination ? ` · ${evidence.termination}` : "";
      const transcript = typeof evidence.transcript === "string" ? evidence.transcript : JSON.stringify(evidence.transcript, null, 2);
      $("review-body").innerHTML = `<p class="muted">Bolna call record${escapeHtml(duration + reason)}</p>
        ${existing?.summary ? `<p class="muted">AI assessment: ${escapeHtml(existing.summary)}</p>` : ""}
        <pre class="transcript">${escapeHtml(transcript || "No transcript returned yet.")}</pre>`;
      save.disabled = !transcript;
    } catch (error) {
      if (state.reviewId === id) $("review-body").textContent = error.message;
    }
  }
}

$("job").addEventListener("submit", (event) => {
  event.preventDefault();
  if (state.active) return;
  const fields = new FormData(event.target);
  const criteria = fields.get("criteria").split(",").map((group) => group.split("|").map((term) => term.trim()));
  const interview_count = Number(fields.get("interviews"));
  const shortlist_count = Number(fields.get("shortlist"));
  if (!fields.get("title").trim() || !fields.get("description").trim() || criteria.some((group) => group.some((term) => !term))) {
    message("Enter the job title, description, and each screening term.");
    return;
  }
  if (new Set(criteria.map((group) => group[0].toLowerCase())).size !== criteria.length || shortlist_count > interview_count) {
    message("Use distinct screening criteria and a shortlist size no larger than the interview count.");
    return;
  }
  const screening_requirements = {buyout_policy: fields.get("buyout")};
  const jobCity = fields.get("job_city").trim();
  if (jobCity) screening_requirements.job_city = jobCity;
  if (fields.get("onboarding")) screening_requirements.onboarding_days = Number(fields.get("onboarding"));
  if (fields.get("notice")) screening_requirements.notice_days = Number(fields.get("notice"));
  const minimum = fields.get("salary_min");
  const maximum = fields.get("salary_max");
  if (minimum || maximum) {
    const currency = fields.get("salary_currency").trim().toUpperCase();
    if (!minimum || !maximum || Number(minimum) > Number(maximum) || !/^[A-Z]{3}$/.test(currency)) {
      message("Enter both compensation amounts in minimum-to-maximum order and a three-letter currency code.");
      return;
    }
    screening_requirements.compensation = {
      minimum: Number(minimum), maximum: Number(maximum), currency,
      period: fields.get("salary_period"), basis: fields.get("salary_basis"),
      share_on_request: fields.has("salary_share"),
    };
  }
  const next = {
    job_title: fields.get("title").trim(), job_description: fields.get("description").trim(),
    criteria: criteria.map((terms) => ({id: terms[0], terms})),
    interview_count, shortlist_count, screening_requirements,
  };
  const previous = {...state.config};
  delete previous.candidates;
  if (JSON.stringify(next) !== JSON.stringify(previous)) clearRound();
  state.config = {...next, candidates: state.candidates};
  message();
  renderCandidates();
  showStage(1);
});

$("files").addEventListener("change", async (event) => {
  const files = [...event.target.files];
  if (!files.length) return;
  if (state.demo) {
    state.candidates = [];
    state.demo = false;
    setConnection();
  }
  clearRound();
  state.busy = true;
  $("demo").disabled = $("rank").disabled = event.target.disabled = true;
  const errors = [];
  message("Reading résumé PDFs…");
  for (const file of files) {
    try {
      const record = await request("pdf", file);
      state.candidates.push({...record, filename: file.name, reference_id: crypto.randomUUID()});
    } catch (error) {
      errors.push(file.name + " · " + error.message);
    }
  }
  state.busy = false;
  $("demo").disabled = $("rank").disabled = event.target.disabled = false;
  event.target.value = "";
  message(errors.join(" | "));
  renderCandidates();
});

$("candidates").addEventListener("input", (event) => {
  const {id, field} = event.target.dataset;
  if (id) {
    candidate(id)[field] = event.target.value.trim();
    clearRound();
    document.querySelectorAll("nav [data-stage='2'], nav [data-stage='3']")
      .forEach((button) => { button.disabled = true; });
  }
});
$("candidates").addEventListener("click", (event) => {
  const {remove} = event.target.dataset;
  if (!remove) return;
  state.candidates = state.candidates.filter((row) => row.reference_id !== remove);
  clearRound();
  renderCandidates();
  showStage(1);
});

async function rankCandidates(keywordMatching = false) {
  if (state.busy) return;
  state.busy = true;
  $("rank").disabled = $("rank-keywords").disabled = true;
  $("files").disabled = $("demo").disabled = true;
  if (state.matchModel && !state.demo && !keywordMatching) message("Matching résumé evidence with Gemini…");
  try {
    if (state.candidates.some((row) => !row.candidate_name)) throw new Error("Enter a name for each candidate.");
    state.config.candidates = state.candidates;
    const result = await request("rank", {config: state.config, demo: state.demo, keyword_matching: keywordMatching});
    state.ranked = result.ranked;
    state.rankingId = result.ranking_id;
    state.rankingModel = result.model;
    state.maxStage = 3;
    $("rank-keywords").hidden = true;
    message(keywordMatching ? "Résumés ranked by keyword matches." : "");
    renderQueue();
    showStage(2);
  } catch (error) {
    message(error.message);
    if (error.message.includes("Gemini")) $("rank-keywords").hidden = false;
  } finally {
    state.busy = false;
    $("rank").disabled = $("rank-keywords").disabled = false;
    $("files").disabled = false;
    $("demo").disabled = state.active;
  }
}

$("rank").addEventListener("click", () => rankCandidates());
$("rank-keywords").addEventListener("click", () => rankCandidates(true));

$("start").addEventListener("click", () => startCalls());

async function startCalls(candidateId) {
  if (state.active || state.demo || !state.connected) return;
  const person = candidateId ? candidate(candidateId) : null;
  const prompt = person
    ? `Call ${person.candidate_name} at ${person.mobile_number}? Kairo will send this candidate's résumé, phone number, and the job description to Bolna.`
    : `Send the job description, résumé text, and phone numbers for ${selected().length} candidates to Bolna and start calls?`;
  if (!window.confirm(prompt)) return;
  state.active = true;
  message();
  if (person) state.statuses[candidateId] = "Requesting call";
  renderQueue();
  showStage(state.stage);
  try {
    const {id} = await request("call", {config: state.config, candidate: candidateId, ranking_id: state.rankingId});
    state.run = id;
    await poll(candidateId);
  } catch (error) {
    if (person) delete state.statuses[candidateId];
    state.active = false;
    renderQueue();
    showStage(state.stage);
    message(error.message);
  }
}

async function poll(candidateId) {
  try {
    const run = await request("status", {id: state.run});
    Object.assign(state.statuses, run.statuses);
    for (const [id, status] of Object.entries(run.statuses)) {
      if (status.startsWith("completed · ")) state.evidenceRuns.set(id, state.run);
    }
    if (mergeAssessment(run)) await recalculate();
    renderQueue();
    if (run.finished) {
      state.active = false;
      if (candidateId && state.statuses[candidateId] === "Requesting call") delete state.statuses[candidateId];
      if (run.error) message(run.error);
      renderQueue();
      showStage($("interview").open ? state.stage : 3);
      monitorAssessments();
    } else {
      if (state.stage === 3) renderResults();
      setTimeout(() => poll(candidateId), 1500);
    }
  } catch (error) {
    if (error.message.includes("session expired")) {
      state.active = false;
      state.run = null;
      renderQueue();
      showStage(state.stage);
      message(error.message);
    } else {
      message("Could not refresh the queue. Retrying…");
      setTimeout(() => poll(candidateId), 3500);
    }
  }
}

document.querySelectorAll("[data-stage]").forEach((button) => {
  button.addEventListener("click", () => showStage(Number(button.dataset.stage)));
});
$("queue").addEventListener("click", (event) => {
  const button = event.target.closest("[data-interview]");
  if (button) openInterview(button.dataset.interview);
});
$("review-list").addEventListener("click", (event) => {
  if (event.target.dataset.call) startCalls(event.target.dataset.call);
  if (event.target.dataset.review) openReview(event.target.dataset.review);
});
$("results").addEventListener("click", (event) => {
  if (event.target.dataset.review) openReview(event.target.dataset.review);
});
$("assess").addEventListener("click", () => autoScoreCompleted(true));
$("close-review").addEventListener("click", () => $("review").close());
$("review").addEventListener("close", () => { state.reviewId = null; });
$("review-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const fields = new FormData(event.target);
  const ratings = Object.fromEntries(state.config.criteria.map((criterion, index) => [criterion.id, {
    score: Number(fields.get("score" + index)), evidence: fields.get("evidence" + index).trim(),
  }]));
  if (Object.values(ratings).some((item) => !item.evidence)) return;
  const override = fields.get("resume_override");
  await saveReview({status: "reviewed", ratings,
    ...(override !== "" && override != null ? {resume_score_override: Number(override) / 100} : {})});
});
$("incomplete").addEventListener("click", () => saveReview({status: "incomplete"}));

async function saveReview(review) {
  const reference_id = state.reviewId;
  const previous = state.reviews[reference_id];
  state.reviews[reference_id] = {reference_id, source: "human", summary: previous?.summary,
    ai_assessment: previous?.source === "ai" ? previous : previous?.ai_assessment, ...review};
  try {
    await recalculate();
    $("review").close();
    message();
  } catch (error) {
    if (previous) state.reviews[reference_id] = previous;
    else delete state.reviews[reference_id];
    $("review").close();
    message(error.message);
  }
}

$("live-round").addEventListener("click", () => {
  if (!state.demo || state.active || state.busy) return;
  clearRound();
  state.demo = false;
  state.candidates = [];
  state.config = null;
  state.maxStage = 0;
  $("job").reset();
  $("files").value = "";
  $("rank-keywords").hidden = true;
  renderCandidates();
  setConnection();
  message();
  showStage(0);
  $("job").elements.title.focus();
});

$("demo").addEventListener("click", async () => {
  if (state.active || state.busy) return;
  if (!state.demo && (state.candidates.length || $("job").elements.title.value) &&
    !window.confirm("Replace the current draft with the sample workflow?")) return;
  try {
    const {config, reviews, ranked} = await request("demo", {});
    clearRound();
    state.demo = true;
    state.candidates = config.candidates.map((row) => ({...row, filename: "Sample résumé"}));
    state.config = {...config, candidates: state.candidates, interview_count: state.candidates.length, shortlist_count: 2};
    const form = $("job").elements;
    form.title.value = config.job_title;
    form.description.value = config.job_description;
    form.job_city.value = config.screening_requirements?.job_city || "";
    const compensation = config.screening_requirements?.compensation;
    form.salary_min.value = compensation?.minimum ?? "";
    form.salary_max.value = compensation?.maximum ?? "";
    form.salary_currency.value = compensation?.currency ?? "INR";
    form.salary_period.value = compensation?.period ?? "year";
    form.salary_basis.value = compensation?.basis ?? "total";
    form.salary_share.checked = compensation?.share_on_request ?? false;
    form.criteria.value = config.criteria.map((criterion) => criterion.terms.join(" | ")).join(", ");
    form.interviews.value = state.config.interview_count;
    form.shortlist.value = state.config.shortlist_count;
    state.ranked = ranked;
    state.rankingModel = null;
    state.reviews = Object.fromEntries(reviews.map((row) => [row.reference_id, row]));
    state.statuses = Object.fromEntries(reviews.map((row) => [row.reference_id, "completed"]));
    for (const row of selected()) {
      const id = row.reference_id;
      if (!state.reviews[id]) {
        state.statuses[id] = "completed";
        state.reviews[id] = {reference_id: id, status: "incomplete"};
      }
    }
    state.maxStage = 3;
    await recalculate();
    setConnection();
    renderCandidates();
    renderQueue();
    message();
    showStage(3);
  } catch (error) {
    message(error.message);
  }
});

showStage(0);
request("config").then(({connected, match_model}) => {
  state.connected = connected;
  state.matchModel = match_model;
  $("match-method").textContent = match_model
    ? "Hybrid matching uses Gemini evidence assessment, criterion coverage, and BM25 relevance. Résumé text and the job description are sent to Gemini."
    : "Ranking uses the screening terms you provided.";
  setConnection();
  if (state.ranked.length) renderQueue();
  if (state.stage === 3) renderResults();
}).catch(() => { $("connection").textContent = "Local service unavailable"; });
