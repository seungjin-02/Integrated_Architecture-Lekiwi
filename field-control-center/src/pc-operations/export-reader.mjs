import { validateEvent } from './raw-contract.js';

export const MAX_EXPORT_BYTES = 2 * 1024 * 1024;
const count = value => Number.isSafeInteger(value) && value >= 0 ? value : null;
const response = (data, status = 200) => ({ ok: status === 200, status, json: async () => data });

function navigationEvidence(events) {
  const run_id = events.at(-1)?.run_id ?? null;
  const nav = { run_id, request: null, goal: null, other_goal: null, process: null };
  const facts = event => ({
    event_id: event.event_id, occurred_at: event.occurred_at, outcome: event.outcome,
    operation_id: event.operation_id ?? null, reason_code: event.reason_code ?? null,
  });
  const traces = new Map();
  let latest = null;
  const observations = [];
  for (const event of events) {
    if (event.run_id !== run_id) continue;
    const httpGoal = event.payload.route === '/api/nav/goal';
    if (event.stage === 'navigation.request' || httpGoal && event.stage === 'command.request') {
      latest = {explicit: true, request: facts(event)};
      if (event.trace_id) traces.set(event.trace_id, latest);
    } else if (httpGoal && event.stage === 'command.result') {
      const attempt = traces.get(event.trace_id);
      if (attempt) attempt.request = facts(event);
      // An unmatched late response cannot supersede an explicitly observed request.
      else if (!latest?.explicit) latest = {explicit: false, request: facts(event)};
    } else if (event.stage === 'navigation.result' || event.stage === 'navigation.state' && event.outcome !== 'idle') {
      observations.push(event);
    } else if (event.stage === 'process.navigation') nav.process = facts(event);
  }
  nav.request = latest?.request ?? null;
  for (const event of observations) {
    if (!nav.request || (event.operation_id && event.operation_id === nav.request.operation_id)) nav.goal = facts(event);
    else nav.other_goal = facts(event);
  }
  return nav;
}

// A read-only adapter for the existing raw-event dashboard. All queries resolve
// inside the selected file, including when PC and robot use different networks.
export function createExportReader(data) {
  if (data?.schema_version !== 1 || !Array.isArray(data.events) || data.events.length > 10000)
    throw Error('지원되는 버전의 운영 기록 JSON 파일을 선택하세요.');
  const events = data.events.map((item, i) => ({ ...validateEvent(item), record_id: i + 1 }));
  const byId = new Map(events.map(event => [event.event_id, event]));
  if (byId.size !== events.length) throw Error('중복된 이벤트 식별자가 있습니다.');
  const starts = new Map(), durations = [];
  for (const event of events) {
    if (!event.trace_id) continue;
    const key = event.run_id + '/' + event.trace_id;
    const time = Date.parse(event.occurred_at);
    if (event.stage === 'command.request') starts.set(key, time);
    if (event.stage === 'command.result' && starts.has(key)) {
      const elapsed = time - starts.get(key);
      if (elapsed >= 0) durations.push(elapsed);
      starts.delete(key);
    }
  }
  durations.sort((a, b) => a - b);
  const percentile = p => durations[Math.ceil(durations.length * p) - 1] ?? null;
  const timing = { samples: durations.length, p50: percentile(0.5), p95: percentile(0.95) };
  const stats = {};
  for (const key of ['submitted', 'written', 'pending', 'dropped', 'write_failures', 'rotations', 'invalid_records'])
    stats[key] = count(data.health?.[key]);
  const navigation = navigationEvidence(events);
  const imported = data.import_summary;
  const importSummary = imported ? {
    rows: count(imported.rows), invalid_rows: count(imported.invalid_rows),
    rows_without_event: count(imported.rows_without_event),
    clock: ['explicit_start_plus_elapsed', 'kst_filename_plus_elapsed'].includes(imported.clock) ? imported.clock : null,
  } : null;

  return async (path, options = {}) => {
    const url = new URL(path, 'https://export.invalid');
    const params = url.searchParams;
    if (url.origin !== 'https://export.invalid' || (options.method ?? 'GET') !== 'GET')
      return response({}, 405);
    if (url.pathname === '/api/health')
      return response({ core_connected: false, store: { events: events.length }, collector: stats,
        import_summary: importSummary, timing, navigation });
    if (url.pathname === '/api/events') {
      const limit = Number(params.get('limit') ?? 50), cursor = Number(params.get('after') ?? 0);
      const since = params.has('since') ? Date.parse(params.get('since')) : -Infinity;
      const until = params.has('until') ? Date.parse(params.get('until')) : Infinity;
      if (!Number.isInteger(limit) || limit < 1 || limit > 100 || !Number.isSafeInteger(cursor)
          || cursor < 0 || Number.isNaN(since) || Number.isNaN(until) || until <= since)
        return response({}, 400);
      const found = events.filter(event => event.record_id > cursor
        && ['source', 'trace_id', 'command_id'].every(key => !params.has(key) || event[key] === params.get(key))
        && (!params.has('operation_id') || (event.operation_id ?? event.command_id) === params.get('operation_id'))
        && Date.parse(event.occurred_at) >= since && Date.parse(event.occurred_at) < until);
      return response({ events: found.slice(0, limit), next_cursor: found.length > limit ? found[limit-1].record_id : null });
    }
    const detailPrefix = '/api/events/';
    if (url.pathname.startsWith(detailPrefix)) {
      const event = byId.get(decodeURIComponent(url.pathname.slice(detailPrefix.length)));
      if (!event) return response({}, 404);
      const inRun = events.filter(row => row.run_id === event.run_id);
      const i = inRun.findIndex(row => row.event_id === event.event_id);
      return response({ ...event, context: inRun.slice(Math.max(0, i-2), i+3).map(row => ({
        occurred_at: row.occurred_at, stage: row.stage, outcome: row.outcome, reason_code: row.reason_code,
      })) });
    }
    return response({}, 404);
  };
}
