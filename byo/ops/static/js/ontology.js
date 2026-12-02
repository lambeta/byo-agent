// The Ontology view — each Q&A's reasoning pipeline, drawn from the record.
// Mechanism: /api/ontology projects the trajectory's ontology_step events into
// runs; this file only renders them. Each run is one question with its steps on
// a line in the order they ran; clicking a step expands its name, duration,
// thought and submitted SQL. The view is a projection: nothing here is a second
// source of truth and a run that never finished says so.

function ontoStateChip(run) {
  if (run.state === 'complete') return '<span class="chip ok">complete</span>';
  if (run.state === 'failed') return '<span class="chip bad">failed</span>';
  return '<span class="chip">unfinished</span>';
}

function ontoStepDetail(step) {
  const lines = [];
  lines.push('step: ' + esc(step.label || step.node));
  lines.push('node: ' + esc(step.node));
  lines.push('duration: ' + (step.duration_ms == null ? 'not timed' : esc(step.duration_ms) + ' ms'));
  if (step.thought) lines.push('thought: ' + esc(step.thought));
  if (step.sql) lines.push('sql: ' + esc(step.sql));
  return lines.join('\n');
}

function ontoStepLine(run, runIndex) {
  const steps = run.steps || [];
  if (!steps.length) return '<p class="empty">No pipeline steps were recorded for this run.</p>';
  const items = steps.map(function (step, index) {
    const meta = step.duration_ms == null ? '' : formatMs(step.duration_ms);
    return (index ? '<span class="onto-link" aria-hidden="true"></span>' : '') +
      '<button type="button" class="onto-step' + (step.sql ? ' has-sql' : '') + '"' +
      ' aria-expanded="false" onclick="ontoToggleStep(this)"' +
      ' data-detail="' + esc(ontoStepDetail(step)) + '">' +
      '<span class="onto-step-label">' + esc(step.label || step.node) + '</span>' +
      (meta ? '<span class="onto-step-meta">' + esc(meta) + '</span>' : '') +
      '</button>';
  }).join('');
  return '<div class="onto-line" role="list" aria-label="Reasoning pipeline for run ' +
    (runIndex + 1) + '">' + items + '</div>' +
    '<pre class="onto-detail mono" hidden></pre>';
}

function ontoToggleStep(button) {
  const host = button.closest('.onto-card');
  const detail = host && host.querySelector('.onto-detail');
  if (!detail) return;
  const wasOpen = button.getAttribute('aria-expanded') === 'true';
  host.querySelectorAll('.onto-step').forEach(function (item) {
    item.setAttribute('aria-expanded', 'false');
  });
  if (wasOpen) {
    detail.hidden = true;
    detail.textContent = '';
    return;
  }
  button.setAttribute('aria-expanded', 'true');
  detail.textContent = button.getAttribute('data-detail') || '';
  detail.hidden = false;
}

function ontoRunCard(run, index) {
  const when = stamp(run.started_at);
  const duration = run.duration_ms == null ? '' : ' · ' + formatMs(run.duration_ms);
  return '<section class="card onto-card">' +
    '<div class="onto-run-head"><div><div class="onto-question">' +
    esc(run.question || '(question not recorded)') + '</div>' +
    '<div class="meta">' + esc(when) + duration + ' · turn ' + esc(run.turn_id || '?') +
    '</div></div>' + ontoStateChip(run) + '</div>' +
    ontoStepLine(run, index) +
    (run.output ? '<details class="onto-output"><summary class="meta">tool output</summary>' +
      '<pre class="mono">' + esc(run.output) + '</pre></details>' : '') +
    '</section>';
}

function ontologyView(data) {
  const runs = (data && data.runs) || [];
  const window = (data && data.window) || '7d';
  const head = '<div class="section-head"><h2>Questions</h2><span class="meta">' +
    esc(window === 'today' ? 'today' : window === 'all' ? 'all recorded' : '7 days') +
    '</span></div>';
  if (!runs.length) {
    return '<section class="card">' + head +
      '<p class="empty">No ontology questions recorded yet — ask the agent something ' +
      'that needs ontology_ask, and each reasoning step will appear here.</p></section>';
  }
  return head + runs.map(ontoRunCard).join('');
}
