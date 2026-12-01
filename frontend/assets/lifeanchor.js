const $ = (selector) => document.querySelector(selector);
const outlet = $("#outlet");
const notice = $("#notice");
const sessionKey = "lifeanchor.session";
const samplePrompt = "Track my ₹2,499 headphone refund for order #1042.";
const closedStates = new Set(["CREDIT_CORROBORATED", "USER_CONFIRMED_RESOLVED", "RESOLVED"]);
const reviewStates = new Set(["DISCREPANCY_FLAGGED", "REJECTED_MATCH"]);
const activeJobs = new Set(["queued", "retry", "leased"]);
const statuses = {
  OPEN: ["Open", "blue"],
  WAITING: ["Waiting for evidence", "amber"],
  RETURN_ACKNOWLEDGED: ["Return acknowledged", "blue"],
  CLAIMED_PROCESSING: ["Refund claimed", "amber"],
  AWAITING_USER_CONFIRMATION: ["Refund claimed", "amber"],
  INSUFFICIENT_EVIDENCE: ["Evidence missing", "amber"],
  REJECTED_MATCH: ["Evidence unrelated", "rose"],
  DISCREPANCY_FLAGGED: ["Discrepancy", "rose"],
  CREDIT_CORROBORATED: ["Credit corroborated", "teal"],
  USER_CONFIRMED_RESOLVED: ["User-confirmed receipt", "teal"],
  RESOLVED: ["Resolved", "teal"],
};
const reasonText = {
  authenticated_bank_notice_matches_refund: "A matching authenticated bank notification supports the credit.",
  authenticated_owner_confirmed_after_merchant_evidence: "The account owner confirmed receipt after merchant evidence was recorded.",
  amount_mismatch: "The amount differs from the expected refund.",
  bank_credit_evidence_or_owner_confirmation: "Matching bank evidence or your explicit confirmation",
  authenticated_allowlisted_sender: "A verified notification from a trusted sender",
  matching_independent_transaction_reference: "A transaction reference matching the merchant’s refund",
  matching_refund_evidence: "Evidence linked to this refund",
  exact_amount_and_currency: "The exact amount and currency",
  matching_order_id: "The matching order ID",
  valid_transaction_date_window: "The date the transaction occurred",
  resolve_conflicting_evidence: "Evidence that resolves the discrepancy",
  order_mismatch: "The message names a different order.",
  transaction_reference_mismatch: "The message names a different transaction.",
  currency_mismatch: "The currency differs from the expected refund.",
  merchant_accepted_return: "The merchant accepted the return. The case is still open.",
  merchant_claims_refund_issued: "The merchant says the refund was issued. Receipt remains unverified.",
  unrelated_evidence_ignored: "An unrelated message was excluded from the decision.",
  sender_authentication_unverified: "Sender authentication could not be independently verified.",
  sender_not_allowlisted: "The sender is outside the trusted sources for this check.",
  no_matching_evidence: "The available messages do not establish the outcome.",
};
const recommendedActions = {
  wait_for_refund_evidence: "Check again after the promised refund date.",
  look_for_bank_credit_or_owner_confirmation: "Look for a matching bank notice or confirm receipt after checking your account.",
  collect_matching_evidence: "Look for a message that identifies this refund.",
  ignore_unrelated_evidence: "Use evidence that identifies this order or transaction.",
  review_discrepancy: "Compare the expected amount and transaction with the evidence.",
  check_bank_statement_if_needed: "Check the bank statement if you need to confirm settlement.",
  record_owner_confirmation: "Your confirmation is saved in the case timeline.",
};
const navigation = [
  ["dashboard", "▤", "Responsibilities"],
  ["activity", "≋", "MCP activity"],
  ["integrations", "⊕", "Integrations"],
  ["settings", "⚙", "Settings"],
];
let session = loadSession();
let currentCase = null;
let viewId = 0;
let alertTimer;
let dashboardFilter = "all";
let lastWorkflow;
let scheduleKey;

function loadSession() {
  try {
    const value = JSON.parse(sessionStorage.getItem(sessionKey));
    return typeof value?.access_token === "string" && typeof value?.user?.email === "string" ? value : null;
  } catch {
    return null;
  }
}

const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[char]);
const label = (value) => String(value ?? "").replaceAll("_", " ").replace(/^\w/, (x) => x.toUpperCase());
const reason = (value) => reasonText[value] || label(value);
const caseLink = (id) => "case/" + encodeURIComponent(id);
const ordered = (values, field) => [...values].sort((a, b) => String(a[field] ?? "").localeCompare(String(b[field] ?? "")));
const caseBadge = (item) => {
  const saved = [...(item.timeline || [])].reverse().find((event) => event.proofgap);
  return saved?.proofgap.verification_status || (item.verification_status || item.status || "open").toUpperCase();
};

function date(value, dateOnly = false) {
  const parsed = new Date(value ?? NaN);
  if (Number.isNaN(parsed.getTime())) return "—";
  return new Intl.DateTimeFormat("en-IN", dateOnly ? {
    dateStyle: "medium", timeZone: "UTC",
  } : { dateStyle: "medium", timeStyle: "short" }).format(parsed);
}

function amount(item) {
  const value = item.amount_decimal;
  if (value == null || !item.currency || !/^\d+(\.\d+)?$/.test(value)) return "—";
  const [whole, decimals = ""] = value.split(".");
  const formatter = new Intl.NumberFormat(item.currency === "INR" ? "en-IN" : "en", { maximumFractionDigits: 0 });
  const grouped = formatter.format(BigInt(whole));
  const number = decimals.replace(/0+$/, "") ? `${grouped}.${decimals}` : grouped;
  return item.currency === "INR" ? "₹" + number : `${number} ${item.currency}`;
}

function badge(status) {
  const [text, color] = statuses[status] || [label(status || "open"), ""];
  return `<span class="pill ${color}">${escape(text)}</span>`;
}

function toast(message, error = false) {
  notice.textContent = message;
  notice.hidden = false;
  notice.toggleAttribute("data-error", error);
  clearTimeout(alertTimer);
  alertTimer = setTimeout(() => { notice.hidden = true; }, error ? 8500 : 3800);
}

function goto(route) {
  if (location.hash === "#" + route) render();
  else location.hash = route;
}

async function api(path, { method = "GET", body, headers = {} } = {}) {
  const response = await fetch(path, {
    method, credentials: "same-origin", cache: "no-store",
    headers: {
      ...(session ? { Authorization: "Bearer " + session.access_token } : {}),
      ...(body === undefined ? {} : { "Content-Type": "application/json" }), ...headers,
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = null;
  try { data = await response.json(); } catch { /* Return a safe error for non-JSON responses. */ }
  if (!response.ok || data === null) {
    const expired = response.status === 401 && !path.startsWith("/api/auth/");
    if (expired) {
      signOut("Your session expired. Sign in again.");
    }
    const message = data?.error?.message || "LifeAnchor couldn’t complete that request.";
    throw Object.assign(new Error(message), { status: response.status, code: data?.error?.code });
  }
  return data;
}

function signOut(message = "Signed out.") {
  sessionStorage.removeItem(sessionKey);
  session = null;
  currentCase = null;
  lastWorkflow = null;
  scheduleKey = null;
  goto("login");
  toast(message);
}

function appShell(view, content) {
  const active = view === "case" || view === "new" ? "dashboard" : view;
  const email = session.user.email;
  outlet.innerHTML = `<div class="app-frame">
    <aside class="sidebar" aria-label="Workspace">
      <a class="brand" href="#dashboard"><span class="brand-mark" aria-hidden="true">L</span>LifeAnchor</a>
      <nav aria-label="Workspace navigation">${navigation.map(([route, icon, title]) =>
        navLink(route, icon, title, route === active)
      ).join("")}</nav>
      <div class="sidebar-foot">
        <p class="account"><span class="avatar">${escape(email[0].toUpperCase())}</span><span>${escape(email)}</span></p>
        <button class="button quiet" data-action="logout">Sign out</button>
      </div>
    </aside>
    <main class="workspace" id="main-content" tabindex="-1">${content}</main>
  </div>`;
}

function navLink(route, icon, title, selected) {
  return `<a class="nav-link" ${selected ? 'aria-current="page"' : ''} href="#${route}"><span class="nav-icon" aria-hidden="true">${icon}</span>${title}</a>`;
}

function landing(scrollToHow) {
  outlet.replaceChildren($("#landing").content.cloneNode(true));
  if (scrollToHow) requestAnimationFrame(() => $("#how-it-works").scrollIntoView());
  else window.scrollTo(0, 0);
}

function authPage(registering) {
  outlet.replaceChildren($("#auth").content.cloneNode(true));
  $("#auth-title").textContent = registering ? "Create your account" : "Welcome back";
  $("#auth-context").textContent = registering ? "Start tracking a responsibility and its evidence." : "Sign in to see your responsibilities.";
  $("#auth-submit").textContent = registering ? "Create account" : "Sign in";
  $("#password").autocomplete = registering ? "new-password" : "current-password";
  $("#password").minLength = registering ? 12 : 1;
  $("#password-hint").hidden = !registering;
  $("#auth-switch").innerHTML = registering
    ? 'Already have an account? <a href="#login">Sign in</a>'
    : 'New to LifeAnchor? <a href="#register">Create an account</a>';
  $("#auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const error = $("#auth-error");
    const button = $("#auth-submit");
    error.hidden = true;
    const form = new FormData(event.currentTarget);
    await pending(button, registering ? "Creating account…" : "Signing in…", async () => {
      try {
        session = await api("/api/auth/" + (registering ? "register" : "login"), {
          method: "POST", body: { email: form.get("email"), password: form.get("password") },
        });
        sessionStorage.setItem(sessionKey, JSON.stringify(session));
        goto("dashboard");
      } catch (err) {
        error.hidden = false;
        error.textContent = err.code === "registration_conflict" ? "That email is already registered. Try signing in." : err.message;
      }
    });
  });
}

function pending(button, message, work) {
  const before = button.textContent;
  button.disabled = true;
  button.textContent = message;
  return Promise.resolve().then(work).finally(() => {
    button.disabled = false;
    button.textContent = before;
  });
}

function caseRow(item) {
  const demo = item.simulated;
  return `<a class="case-row" href="#${caseLink(item.id)}">
    <div><strong>${escape(item.title)}</strong>
      <div class="muted small">${escape(item.order_id ? 'Order #' + item.order_id : label(item.category))} · ${escape(item.id)}</div>
    </div>
    <div class="row-right">${badge(caseBadge(item))}${demo ? '<span class="row-mode">Simulation</span>' : ''}<span class="money small">${escape(amount(item))}</span></div>
  </a>`;
}

function dashboard(data) {
  const cases = data.cases || [];
  const open = cases.filter((item) => !closedStates.has(caseBadge(item)));
  const awaiting = open.filter((item) => !reviewStates.has(caseBadge(item)));
  const review = open.filter((item) => reviewStates.has(caseBadge(item)));
  const done = cases.filter((item) => closedStates.has(caseBadge(item)));
  const lists = { all: cases, open, awaiting, review, done };
  const tabs = [["all", "All"], ["open", "Open"], ["review", "Needs review"], ["done", "Resolved"]];
  const showing = lists[dashboardFilter];
  const future = ordered(open.filter((item) => item.next_check_at), "next_check_at");
  const activity = cases.flatMap((item) => (item.timeline || []).map((event) => ({ ...event, case: item })))
    .sort((a, b) => b.time.localeCompare(a.time)).slice(0, 4);
  const counts = [["open", "Active", open.length], ["awaiting", "Awaiting evidence", awaiting.length],
    ["review", "Needs review", review.length], ["done", "Resolved", done.length]];
  const empty = cases.length
    ? "<p class=\"empty\">No responsibilities in this view.</p>"
    : "<div class=\"empty\"><h3>There’s nothing to follow up on yet</h3><p>Start with a refund, a reply, or an application.</p><a class=\"button secondary\" href=\"#new\">Add a responsibility</a></div>";
  return `<header class="page-head split"><div><h1>Responsibilities</h1><p class="muted">Track what you’re waiting for and the evidence behind it.</p></div>
      <a class="button primary" href="#new">＋ New responsibility</a></header>
    <div class="stats" aria-label="Status totals">${counts.map(([name, text, count]) =>
      statButton(name, text, count)).join("")}</div>
    <div class="columns"><section class="panel"><h2>My responsibilities</h2>
      <div class="actions filters" aria-label="Filter cases">${tabs.map(([key, text]) => filterButton(key, text)).join("")}</div>
      <div class="rows">${showing.length ? showing.map(caseRow).join("") : empty}</div></section>
    <div class="panel-spaced"><section class="panel"><h2>Upcoming follow-ups</h2>
      ${future.length ? '<div class="rows">' + future.slice(0, 5).map(followupRow).join("") + "</div>" : '<p class="muted small">No follow-up checks scheduled.</p>'}</section>
      <section class="panel"><h2>Recent activity</h2>
      ${activity.length ? '<div class="rows">' + activity.map(activityRow).join("") + "</div>" : '<p class="muted small">Case updates will appear here.</p>'}</section></div></div>`;
}

function statButton(name, text, count) {
  return `<button class="panel stat" data-action="filter" data-value="${name}" aria-pressed="${dashboardFilter === name}"><span>${text}</span><strong>${count}</strong></button>`;
}

function filterButton(name, text) {
  return `<button class="filter" data-action="filter" data-value="${name}" aria-pressed="${dashboardFilter === name}">${text}</button>`;
}

function followupRow(item) {
  return `<a class="case-row" href="#${caseLink(item.id)}"><strong>${escape(item.title)}</strong><time class="small">${escape(date(item.next_check_at))}</time></a>`;
}

function activityRow(event) {
  return `<a class="case-row" href="#${caseLink(event.case.id)}"><div><strong>${escape(event.label)}</strong><span class="small muted">${escape(event.case.title)}</span></div><time class="small">${escape(date(event.time))}</time></a>`;
}

function newPage(mode) {
  const demoAction = mode === "fixture"
    ? '<button class="button secondary" type="button" data-action="sample">Use order #1042 example</button>' : "";
  return `<header class="page-head"><a class="case-nav" href="#dashboard">← Responsibilities</a><h1>New responsibility</h1>
      <p class="muted">Describe what was promised. Include the order number when tracking a refund.</p></header>
    <section class="panel single"><form id="new-case" class="form-stack">
      <label for="prompt">What are you waiting for?</label>
      <textarea id="prompt" name="prompt" minlength="3" maxlength="4000" required rows="5" placeholder="Track my ₹2,499 headphone refund for order #1042."></textarea>
      <p class="field-hint">You can include an amount, a due date, and an order or application reference.</p>
      <p class="form-error" id="new-error" role="alert" hidden></p>
      <div class="actions"><button class="button primary" type="submit">Track responsibility</button>${demoAction}</div>
      <p id="creation-progress" class="small muted" role="status" hidden></p>
    </form></section>`;
}

function fact(name, value) {
  return `<div><dt>${name}</dt><dd>${escape(value)}</dd></div>`;
}

function proofStep(name, value, supported) {
  return `<li ${supported ? 'data-done' : ''}><span>${name}</span><strong>${escape(value)}</strong></li>`;
}

function proofPanel(detail) {
  const proof = detail.proofgap;
  if (!proof) return '<section class="panel proof"><h2>ProofGap</h2><p class="muted">This case is saved. Evidence can be reviewed when an eligible mailbox is linked.</p></section>';
  const state = proof.verification_status;
  const matched = proof.matched_evidence || [];
  const acknowledged = matched.some((item) => item.kind === "return_accepted");
  const claimed = matched.some((item) => item.kind === "merchant_refund_claim");
  const missing = proof.missing_proof || [];
  const outcome = state === "CREDIT_CORROBORATED" ? "Corroborated" : state === "USER_CONFIRMED_RESOLVED" ? "You confirmed" : "Still open";
  const next = recommendedActions[proof.next_recommended_action];
  return `<section class="panel proof"><div class="split"><h2>ProofGap</h2>${badge(state)}</div>
    <ol class="proof-steps">${proofStep('Promise', acknowledged ? 'Return accepted' : 'Request saved', acknowledged)}
    ${proofStep('Claim', claimed ? 'Refund issued claim' : 'Awaiting a claim', claimed)}
    ${proofStep('Evidence', matched.length ? `${matched.length} linked` : 'Checking sources', matched.length)}
    ${proofStep('Outcome', outcome, !proof.case_open)}</ol>
    <p>${escape(detail.explanation || proof.residual_uncertainty)}</p>
    ${missing.length ? '<h3 class="subhead">Missing proof</h3><ul>' + missing.map(item => '<li>' + escape(reason(item)) + '</li>').join('') + '</ul>' : ''}
    ${next ? '<div class="anchor-box proof-action"><strong>Next step</strong><p class="small">' + escape(next) + '</p></div>' : ''}</section>`;
}

function findings(proof, row) {
  return [...(proof?.matched_evidence || []), ...(proof?.rejected_evidence || [])]
    .find((evidence) => evidence.source?.source_ref === row.source_ref);
}

function evidenceCard(detail, row) {
  const finding = findings(detail.proofgap, row);
  const notes = finding?.reasons || [];
  return `<details class="evidence-item"><summary><strong>${escape(label(row.type))}</strong> · ${escape(row.source_ref)}
      ${finding ? badge(finding.status) : ''}</summary>
    <dl class="facts">${fact("Sender", row.sender_domain || "—")}${fact("Amount", amount(row))}
    ${fact("Recorded", date(row.observed_at))}${fact("Event date", date(row.event_at, true))}
    ${fact("Source mode", row.source_mode === "fixture_demo" ? "Synthetic Gmail" : label(row.source_mode))}
    ${fact("Transaction", row.txn_ref || "—")}</dl>
    ${notes.length ? '<ul class="small">' + notes.map(note => '<li>' + escape(reason(note)) + '</li>').join('') + '</ul>' : ''}
    <button class="button quiet" data-action="check-item" data-value="${escape(row.evidence_id)}">Recheck this evidence</button>
  </details>`;
}

function traceList(trace) {
  if (!trace.length) return '<p class="muted small">Tool calls will appear after a workflow runs.</p>';
  return trace.map((item) => {
    const safeSummary = Object.entries(item.summary || {}).filter(([, value]) =>
      typeof value === "string" || typeof value === "number" || typeof value === "boolean");
    return `<details class="trace-item"><summary><strong>${escape(item.tool)}</strong> <span class="muted small">${escape(item.server)}</span>
        <span class="pill ${item.status === 'ok' ? 'teal' : 'rose'}">${escape(item.status)}</span></summary>
      <p class="small muted">${escape(date(item.at))}${item.duration_ms == null ? '' : ' · ' + escape(item.duration_ms) + ' ms'}${item.fixture ? ' · Synthetic' : ''}</p>
      ${safeSummary.length ? '<dl class="facts">' + safeSummary.map(([key, value]) => fact(escape(label(key)), value)).join('') + '</dl>' : ''}
    </details>`;
  }).join("");
}

function timeline(events) {
  if (!events.length) return '<p class="muted small">No case events yet.</p>';
  return '<ol class="list">' + [...events].reverse().map((event) =>
    `<li class="timeline-item"><span class="signal" aria-hidden="true"></span><div><strong>${escape(event.label)}</strong>
      <p class="small muted">${escape(event.detail)}</p></div><time class="small muted">${escape(date(event.time))}</time></li>`
  ).join("") + "</ol>";
}

function reminder(job) {
  const cancel = activeJobs.has(job.status)
    ? `<button class="button quiet" data-action="cancel-job" data-value="${escape(job.job_id)}">Cancel check</button>` : "";
  return `<li><div class="split"><strong>${escape(date(job.next_check_at))}</strong><span class="pill">${escape(label(job.status))}</span></div>
    <p class="small muted">${escape(job.query_hint || "Refund check")} · ${job.attempts} attempt${job.attempts === 1 ? '' : 's'}</p>
    ${job.last_error_code ? '<p class="small muted">' + escape(label(job.last_error_code)) + '</p>' : ''}${cancel}</li>`;
}

function scheduling(detail, jobs, open) {
  const isFixture = detail.source_mode === "fixture_demo";
  const eligible = detail.case.category === "refund" && (isFixture || detail.source_mode === "live_gmail");
  if (!eligible && !jobs.length) return "";
  return `<section class="panel panel-spaced"><h2>Follow-ups</h2>
    ${jobs.length ? '<ul class="list">' + jobs.map(reminder).join('') + '</ul>' : '<p class="small muted">No check scheduled.</p>'}
    ${open && eligible ? scheduleForm(isFixture) : ''}</section>`;
}

function scheduleForm(isFixture) {
  return `<form id="schedule-form" class="form-stack">
    <label for="schedule-date">Check at (your local time)</label><input id="schedule-date" name="check_at" type="datetime-local">
    <p class="field-hint">Leave the time blank to make the check due on the next scheduler run.</p>
    ${isFixture ? '<label for="demo-inbox">Synthetic inbox</label><select id="demo-inbox" name="scenario"><option value="">Standard messages</option><option value="matching bank credit">Include matching synthetic bank credit</option></select>' : ''}
    <button class="button secondary" type="submit">Schedule follow-up</button>
  </form>`;
}

function draftSection(detail, open) {
  const drafts = detail.approvals || [];
  if (!open && !drafts.length) return "";
  return `<section class="panel panel-spaced" id="drafts"><h2>Follow-up drafts</h2>
    <p class="muted small">Approving a draft records your decision. LifeAnchor sends no email.</p>
    ${drafts.map(draftView).join('')}
    ${open ? '<button class="button secondary" data-action="draft">Prepare draft</button>' : ''}
  </section>`;
}

function draftView(draft) {
  const status = draft.status === "approved_not_sent" ? "Approved · Unsent" : label(draft.status);
  if (draft.status !== "pending") {
    return `<details class="evidence-item"><summary>${escape(status)}</summary><p>${escape(draft.body)}</p></details>`;
  }
  const id = escape(draft.id);
  return `<form class="form-stack" data-draft="${id}">
    <label for="draft-${id}">Edit follow-up draft</label><textarea id="draft-${id}" name="draft" rows="6" maxlength="8000" required>${escape(draft.body)}</textarea>
    <div class="actions"><button class="button primary" type="submit" value="approve">Approve draft</button>
    <button class="button danger" type="submit" value="reject">Reject draft</button></div></form>`;
}

function caseView(detail, jobs) {
  const item = detail.case;
  const calls = detail.trace || [];
  const open = !closedStates.has(caseBadge(item));
  const isRefund = item.category === "refund" && Boolean(detail.source_mode);
  const canConfirm = detail.proofgap?.matched_evidence?.some((e) => e.status === "CLAIMED_PROCESSING");
  const creation = lastWorkflow?.case_id === item.id ? creationSummary(lastWorkflow) : "";
  return `<header class="page-head case-head"><a class="case-nav" href="#dashboard">← Responsibilities</a>
    <h1>${escape(item.title)}</h1><div class="case-meta"><span class="kicker">${escape(item.id)}</span>
    ${badge(caseBadge(item))}${detail.simulated ? '<span class="pill blue">Simulated evidence</span>' : ''}</div></header>
    <div class="columns"><div class="panel-spaced">
    <section class="panel"><h2>Original responsibility</h2>
      ${item.description ? '<p>' + escape(item.description) + '</p>' : ''}<dl class="facts">
      ${fact("Category", label(item.category))}${fact("Expected amount", amount(item))}${fact("Order", item.order_id ? '#' + item.order_id : "—")}
      ${fact("Promised by", date(item.promised_at, true))}${fact("Deadline", date(item.due_at, true))}${fact("Next scheduled check", date(item.next_check_at))}</dl>
      ${creation}</section>
    ${proofPanel(detail)}
    <section class="panel panel-spaced"><div class="split"><h2>Collected evidence</h2><span class="small muted">${item.evidence.length} sources</span></div>
      ${item.evidence.length ? item.evidence.map(row => evidenceCard(detail, row)).join('') : '<p class="muted small">No matching sources have been recorded.</p>'}
      ${item.evidence.length ? '<div class="actions"><button class="button quiet" data-action="provenance">Download provenance</button><div id="provenance-link" class="small" role="status"></div></div>' : ''}
    </section>
    <section class="panel panel-spaced"><h2>Timeline</h2>${timeline(detail.timeline || [])}</section>
    </div><div class="panel-spaced">
      <section class="panel panel-spaced"><h2>Case actions</h2>
        ${open && isRefund ? '<button class="button primary" data-action="followup">Check for refund evidence</button>' : ''}
        ${open && isRefund && canConfirm ? '<button class="button secondary" data-action="open-confirm">Confirm I received it</button>' : ''}
        <button class="button secondary" data-action="voice">Explain my case</button>
        <div id="audio-result" class="small" role="status" hidden></div>
      </section>
      ${scheduling(detail, jobs, open)}
      ${draftSection(detail, open)}
      <section class="panel panel-spaced"><h2>MCP activity for this case</h2>${traceList(calls.slice(0, 8))}
        ${calls.length > 8 ? `<details><summary>Older calls (${calls.length - 8})</summary>${traceList(calls.slice(8))}</details>` : ""}
      </section>
    </div></div>
    <dialog class="dialog" id="confirm-dialog" aria-labelledby="confirm-title"><h2 id="confirm-title">Confirm you received the refund</h2>
      <p>This records your confirmation in the case timeline. Choose it only after checking your own account.</p>
      <div class="actions"><button class="button primary" data-action="confirm">I received the refund</button>
      <form method="dialog"><button class="button secondary" type="submit">Go back</button></form></div></dialog>`;
}

function creationSummary(detail) {
  const traces = detail.trace || [];
  const steps = [];
  if (detail.integrations?.intent === "gemini") steps.push("Gemini extracted the request");
  if (detail.integrations?.intent === "fixture") steps.push("Fixture parser read the request");
  if (traces.some((item) => item.status === "ok" && item.server.startsWith("gmail"))) steps.push("Gmail MCP checked messages");
  if (traces.some((item) => item.status === "ok" && item.tool === "create_life_case")) steps.push("LifeLedger saved the case");
  if (detail.proofgap) steps.push("ProofGap checked the evidence");
  return steps.length ? '<p class="small muted">' + steps.map(escape).join(' · ') + '</p>' : "";
}

const serviceInfo = {
  gemini: ["Gemini", "Extracts structured intent and evidence."],
  gmail: ["Gmail MCP", "Reads evidence through the mailbox tools."],
  lifeledger: ["LifeLedger MCP", "A direct MCP call checks that case storage is accessible."],
  database: ["PostgreSQL", "The backend checks the database connection and migration readiness."],
  s3: ["AWS S3", "Connection is observed after a private archive or audio-cache request."],
  n8n: ["n8n", "A recorded scheduler attempt confirms the backend was reached for this account."],
  elevenlabs: ["ElevenLabs", "Connection is observed after a speech request returns audio."],
};
const serviceState = {
  connected: ["Connected", "teal"], demo: ["Demo mode", "blue"], pending: ["Awaiting verification", "amber"],
  unconfigured: ["Unconfigured", ""], degraded: ["Degraded", "rose"], restricted: ["Owner access only", ""],
};

function integrations(data) {
  return `<header class="page-head split"><div><h1>Integration health</h1>
    <p class="muted">Status reflects observed activity or the active demo mode.</p></div>
    <button class="button secondary" data-action="refresh">Refresh</button></header><div class="service-grid">
    ${Object.entries(serviceInfo).map(([key, [title, description]]) => serviceCard(key, title, description, data)).join('')}
  </div>`;
}

function serviceCard(key, title, description, data) {
  const [text, color] = serviceState[data.services[key]] || serviceState.pending;
  const name = key === "database" && data.database_target === "aws_rds" ? "AWS RDS PostgreSQL" : title;
  return `<article class="panel"><h2>${name}</h2><span class="pill ${color}">${text}</span><p class="small muted">${description}</p></article>`;
}

function settings(data) {
  const upcoming = ordered((data.cases || []).filter((item) => item.next_check_at), "next_check_at");
  const mode = data.gmail_mode === "fixture" ? "Synthetic Gmail inbox" : data.gmail_mode === "live" ? "Dedicated synthetic mailbox (live Gmail connection)" : "Unavailable for this account";
  return `<header class="page-head"><h1>Settings</h1><p class="muted">Manage your session and scheduled checks.</p></header>
  <div class="single panel-spaced"><section class="panel panel-spaced"><h2>Account</h2>
    <p class="break">${escape(session.user.email)}</p><button class="button secondary" data-action="logout">Sign out</button></section>
    <section class="panel panel-spaced"><h2>Mailbox</h2><p>${mode}</p><a href="#integrations">View integration health</a></section>
    <section class="panel panel-spaced"><h2>Scheduled checks</h2>
      ${upcoming.length ? '<div class="rows">' + upcoming.map(followupRow).join('') + '</div>' : '<p class="muted">You can set or cancel a check from a refund case.</p>'}
      <a href="#dashboard">Open responsibilities</a></section></div>`;
}

let workspaceData;
async function render({ scroll = true, updatedCase } = {}) {
  const id = ++viewId;
  const route = location.hash.slice(1) || (session ? "dashboard" : "home");
  currentCase = null;
  if (scroll && route !== "how-it-works") window.scrollTo(0, 0);
  if (route === "home" || route === "how-it-works") {
    landing(route === "how-it-works");
    return;
  }
  if (!session) {
    authPage(route === "register");
    return;
  }
  const wanted = route.match(/^case\/(LA-[0-9A-F]{8})$/i);
  const view = wanted ? "case" : navigation.some(([key]) => key === route) || route === "new" ? route : "dashboard";
  appShell(view, '<p class="panel muted" role="status">Loading workspace…</p>');
  try {
    let content;
    if (wanted) {
      const url = "/api/cases/" + encodeURIComponent(wanted[1]);
      const caseResult = updatedCase?.case?.id === wanted[1] ? updatedCase : api(url);
      const [detail, jobs] = await Promise.all([caseResult, api(url + "/followups")]);
      if (id !== viewId) return;
      currentCase = detail;
      content = caseView(detail, jobs.jobs || []);
    } else if (view === "integrations") {
      content = integrations(await api("/api/integrations/status"));
    } else {
      workspaceData = await api("/api/state");
      if (view === "dashboard") content = dashboard(workspaceData);
      if (view === "new") content = newPage(workspaceData.gmail_mode);
      if (view === "activity") content = `<header class="page-head"><h1>MCP activity</h1>
        <p class="muted">Actual tool invocations recorded for your account.</p></header>
        <section class="panel">${traceList(workspaceData.trace || [])}</section>`;
      if (view === "settings") content = settings(workspaceData);
    }
    if (id !== viewId) return;
    appShell(view, content);
    if (scroll) $("#main-content")?.focus({ preventScroll: true });
  } catch (error) {
    if (id !== viewId || !session) return;
    appShell(view, `<section class="panel single panel-spaced"><h1>Couldn’t load this view</h1>
      <p class="muted">${escape(error.message)}</p><button class="button secondary" data-action="refresh">Retry</button></section>`);
  }
}

function safeDownload(value) {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password ? url.href : null;
  } catch {
    return null;
  }
}

async function playExplanation(url) {
  const box = $("#audio-result");
  const data = await api(url + "/explain-audio", { method: "POST", body: {} });
  if (!box?.isConnected) return;
  box.hidden = false;
  box.textContent = "";
  const paragraph = document.createElement("p");
  paragraph.textContent = data.text;
  const source = data.audio_available && safeDownload(data.audio_url);
  box.append(paragraph);
  if (!source) {
    const fallback = document.createElement("p");
    fallback.className = "muted";
    fallback.textContent = "Audio is unavailable. The case explanation is shown above.";
    box.append(fallback);
    return;
  }
  const player = document.createElement("audio");
  player.className = "player";
  player.controls = true;
  player.src = source;
  player.setAttribute("aria-label", "Case explanation");
  box.append(player);
  player.addEventListener("error", () => toast("The audio link could not be played. Select Explain my case to get a fresh link.", true));
  player.play().catch(() => { /* Playback is also available through the visible controls. */ });
}

async function showProvenance(url) {
  const target = $("#provenance-link");
  const data = await api(url + "/provenance", { method: "POST", body: {} });
  if (!target?.isConnected) return;
  if (typeof data.snapshot_json === "string") {
    const objectUrl = URL.createObjectURL(new Blob([data.snapshot_json], { type: "application/json" }));
    const download = document.createElement("a");
    download.href = objectUrl;
    download.download = url.split("/").at(-1) + "-provenance.json";
    download.click();
    setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
    target.textContent = "JSON snapshot prepared.";
    return;
  }
  const link = safeDownload(data.provenance_url);
  if (!link) throw new Error("A secure provenance link is unavailable.");
  const anchor = document.createElement("a");
  anchor.href = link;
  anchor.rel = "noopener noreferrer";
  anchor.target = "_blank";
  anchor.textContent = "Open private snapshot";
  target.replaceChildren(anchor);
}

outlet.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const action = button.dataset.action;
  if (action === "logout") return signOut();
  if (action === "refresh") return render({ scroll: false });
  if (action === "sample") {
    $("#prompt").value = samplePrompt;
    return $("#prompt").focus();
  }
  if (action === "filter") {
    dashboardFilter = button.dataset.value;
    appShell("dashboard", dashboard(workspaceData));
    return document.querySelector('button[data-value="' + dashboardFilter + '"]')?.focus();
  }
  const activeCase = currentCase;
  if (!activeCase) return;
  if (action === "open-confirm") return $("#confirm-dialog").showModal();
  const url = "/api/cases/" + encodeURIComponent(activeCase.case.id);
  pending(button, "Working…", async () => {
    try {
      if (action === "voice") return await playExplanation(url);
      if (action === "provenance") return await showProvenance(url);
      const updates = {
        followup: ["/evidence/check", {}, "Check finished. Review the updated evidence."],
        draft: ["/approvals", {}, "Draft prepared."],
        "cancel-job": ["/followups/" + encodeURIComponent(button.dataset.value ?? "") + "/cancel", {}, "Follow-up cancelled."],
        "check-item": ["/evidence/" + encodeURIComponent(button.dataset.value ?? "") + "/verify", {}, "Evidence rechecked."],
        confirm: ["/confirm-receipt", { confirmed: true }, "Your confirmation was recorded."],
      };
      if (!updates[action]) return;
      const [path, body, success] = updates[action];
      const result = await api(url + path, { method: "POST", body });
      if (action === "confirm" && !result.verified) toast("Matching evidence is needed before receipt can be recorded.");
      else if (action === "cancel-job" && result.status !== "cancelled") toast("Follow-up is " + label(result.status).toLowerCase() + ".");
      else toast(success);
      const updatedCase = action === "confirm" && currentCase === activeCase ? result : undefined;
      await render({ scroll: false, updatedCase });
    } catch (error) {
      toast(error.message, true);
    }
  });
});

outlet.addEventListener("submit", (event) => {
  const form = event.target;
  if (form.id === "auth-form" || form.method === "dialog") return;
  event.preventDefault();
  const button = event.submitter || form.querySelector("button[type=submit]");
  const data = new FormData(form);
  pending(button, form.id === "new-case" ? "Tracking…" : "Saving…", async () => {
    try {
      if (form.id === "new-case") {
        $("#creation-progress").hidden = false;
        $("#creation-progress").textContent = "LifeAnchor is processing your request.";
        $("#new-error").hidden = true;
        const created = await api("/api/cases", { method: "POST", body: { prompt: String(data.get("prompt")).trim() } });
        lastWorkflow = created;
        goto(caseLink(created.case_id));
        return;
      }
      if (!currentCase) return;
      const url = "/api/cases/" + encodeURIComponent(currentCase.case.id);
      if (form.id === "schedule-form") {
        const checkAt = data.get("check_at");
        const body = checkAt ? { next_check_at: new Date(checkAt).toISOString() } : {};
        const scenario = data.get("scenario");
        if (scenario) body.query_hint = scenario;
        const input = JSON.stringify([url, body]);
        if (scheduleKey?.input !== input) scheduleKey = { input, value: crypto.randomUUID() };
        await api(url + "/followups", { method: "POST", body, headers: { "Idempotency-Key": scheduleKey.value } });
        scheduleKey = null;
        toast("Follow-up scheduled.");
      } else if (form.dataset.draft) {
        const decision = button.value;
        const draftText = String(data.get("draft")).trim();
        if (!draftText) throw new Error("Enter draft text before recording your decision.");
        await api(url + "/approvals/" + encodeURIComponent(form.dataset.draft) + "/decision", {
          method: "POST", body: { decision, draft_text: draftText },
        });
        toast(decision === "approve" ? "Approved. No email was sent." : "Draft rejected.");
      }
      await render({ scroll: false });
    } catch (error) {
      const target = $("#new-error");
      if (form.id === "new-case" && target) {
        $("#creation-progress").hidden = true;
        target.hidden = false;
        target.textContent = error.message;
      } else toast(error.message, true);
    }
  });
});

$(".skip").addEventListener("click", (event) => {
  const main = $("#main-content");
  if (!main) return;
  event.preventDefault();
  if (!main.hasAttribute("tabindex")) main.tabIndex = -1;
  main.focus();
});
window.addEventListener("hashchange", () => render());
render();
