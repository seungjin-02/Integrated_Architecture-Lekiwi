import assert from 'node:assert/strict';
import test from 'node:test';
import { createExportReader } from '../pc-operations/export-reader.mjs';

const when = '2026-12-05T00:00:00.000Z';
const event = (id, trace, seq) => ({
  event_id: id, sequence: seq, run_id: 'test-run', source: 'native_engine',
  schema_version: 1, occurred_at: when, observed_at: when, trace_id: trace,
  command_id: trace, stage: 'command.result', outcome: 'rejected',
  reason_code: 'not_operator', payload: { severity: 'warn', route: '/api/nav/goal' },
});

test('existing dashboard list, filters, details and loss evidence use the same export', async () => {
  const events = [event('a', 'request-1', 1), event('b', null, 2)];
  const fetcher = createExportReader({ schema_version: 1, events, health: { dropped: 2 } });
  const json = async (path) => (await fetcher(path)).json();
  const first = await json('/api/events?limit=1');
  assert.deepEqual(first.events.map(row => row.event_id), ['a']);
  const next = await json('/api/events?limit=1&after=' + first.next_cursor);
  assert.deepEqual(next.events.map(row => row.event_id), ['b']);
  assert.equal(next.next_cursor, null);
  assert.deepEqual((await json('/api/events?limit=10&trace_id=request-1')).events.map(row => row.event_id), ['a']);
  assert.equal((await json('/api/events/b')).trace_id, null);
  const health = await json('/api/health');
  assert.equal(health.collector.dropped, 2);
  assert.equal(health.core_connected, false);
  assert.equal((await fetcher('/api/nav/goal', { method: 'POST' })).ok, false);
});

test('invalid, oversized and duplicated exports are rejected', () => {
  const row = event('a', 'op-a', 1);
  for (const value of [
    null, { schema_version: 7, events: [] },
    { schema_version: 1, events: [row, row] },
    { schema_version: 1, events: [{ ...row, occurred_at: 'yesterday' }] },
    { schema_version: 1, events: new Array(10001).fill(row) },
  ]) assert.throws(() => createExportReader(value));
});

test('11/18 rack field sequence keeps the reached map goal, later process failure and physical measurement distinct', async () => {
  // Anonymized observations from the charged-rack field trial. Clearance was
  // measured separately. A shutdown process state followed a reached map goal.
  const rows = [
    {...event('old', null, 1), run_id: 'prior', stage: 'navigation.result', outcome: 'aborted'},
    {...event('accepted', 'trace', 1), stage: 'command.result', outcome: 'accepted', reason_code: 'ok', operation_id: 'goal-2'},
    {...event('reached', null, 2), stage: 'navigation.state', outcome: 'succeeded', operation_id: 'goal-2', reason_code: null},
    {...event('stop', null, 3), stage: 'process.navigation', outcome: 'failed', reason_code: null},
  ];
  const overview = async events => (await (await createExportReader({schema_version: 1, events})('/api/health')).json()).navigation;
  const evidence = await overview(rows);
  assert.equal(evidence.run_id, 'test-run');
  assert.equal(evidence.request.event_id, 'accepted');
  assert.equal(evidence.goal.event_id, 'reached');
  assert.equal(evidence.process.event_id, 'stop');
  assert.equal(evidence.goal.operation_id, 'goal-2');
  const next = await overview([...rows, {...event('next', 'trace-2', 1), run_id: 'new', stage: 'command.result', outcome: 'accepted'}]);
  assert.equal(next.goal, null);
  assert.equal(next.process, null);
  assert.equal(next.request.event_id, 'next');
  assert.equal((await overview([])).run_id, null);
});

test('11/11 outbound success cannot satisfy the later return request, including late or unlinked terminal events', async () => {
  const field = (id, stage, outcome, operation_id) => ({
    ...event(id, null, 1), operation_id, stage, outcome, payload: {},
  });
  const rows = [field('sent-A', 'navigation.request', 'requested', 'outbound'),
    field('done-A', 'navigation.state', 'succeeded', 'outbound'),
    field('sent-B', 'navigation.request', 'requested', 'return'),
    field('stop', 'process.navigation', 'stopped')];
  const summary = async events => (await (await createExportReader({schema_version: 1, events})('/api/health')).json()).navigation;
  const base = await summary(rows);
  assert.equal(base.request.event_id, 'sent-B');
  assert.equal(base.goal, null);
  assert.equal(base.other_goal.event_id, 'done-A');
  const late = await summary([...rows, field('late-A', 'navigation.result', 'succeeded', 'outbound')]);
  assert.equal(late.goal, null);
  const unknown = await summary([...rows, field('unknown', 'navigation.result', 'succeeded', null)]);
  assert.equal(unknown.goal, null);
  assert.equal(unknown.other_goal.event_id, 'unknown');
  const done = await summary([...rows, field('done-B', 'navigation.state', 'succeeded', 'return'),
    field('late-A', 'navigation.result', 'aborted', 'outbound')]);
  assert.equal(done.goal.event_id, 'done-B');
});

test('an out-of-order HTTP response updates its own attempt', async () => {
  const row = (id, trace_id, stage, operation_id) => ({
    ...event(id, trace_id, 1), stage, operation_id, outcome: stage === 'command.request' ? 'requested' : 'accepted',
  });
  const events = [row('request-A', 'a', 'command.request', null), row('request-B', 'b', 'command.request', null),
    row('response-B', 'b', 'command.result', 'B'), row('response-A', 'a', 'command.result', 'A')];
  const health = await (await createExportReader({schema_version: 1, events})('/api/health')).json();
  assert.equal(health.navigation.request.event_id, 'response-B');
});

test('separate operation IDs and only complete nonnegative same-run duration pairs are reported', async () => {
  const records = [
    { ...event('a', 'corr', 1), stage: 'command.request', operation_id: 'operation-new' },
    { ...event('b', 'corr', 2), occurred_at: '2026-12-05T00:00:00.120Z', operation_id: 'operation-new' },
    { ...event('c', 'corr', 1), run_id: 'unrelated-run' },
    { ...event('d', 'negative', 5), stage: 'command.request', occurred_at: '2026-12-05T00:00:01.000Z' },
    event('e', 'negative', 6),
  ];
  const read = createExportReader({ schema_version: 1, events: records });
  const health = await (await read('/api/health')).json();
  assert.deepEqual(health.timing, { samples: 1, p50: 120, p95: 120 });
  const explicit = await (await read('/api/events?limit=10&operation_id=operation-new')).json();
  assert.deepEqual(explicit.events.map(r => r.event_id), ['a', 'b']);
  const legacy = await (await read('/api/events?limit=10&operation_id=negative')).json();
  assert.deepEqual(legacy.events.map(r => r.event_id), ['d', 'e']);
});
