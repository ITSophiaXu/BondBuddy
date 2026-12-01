import assert from 'node:assert/strict';
import test from 'node:test';
import { createAuthoringRequestPhaseTracker } from './authoring-request-phase.js';

test('authoring request phase uses only explicit completed progress and keeps unclassified work unknown', () => {
  const tracker = createAuthoringRequestPhaseTracker();
  assert.deepEqual(tracker.snapshot(), { phase: 'unknown', basis: 'unknown' });
  tracker.observe({ type: 'item.started', item: { type: 'agent_message', text: 'BB_PROGRESS:write_document' } });
  assert.equal(tracker.snapshot().phase, 'unknown');
  tracker.observe({ type: 'item.completed', item: { type: 'agent_message', text: 'BB_PROGRESS:read_materials | 阅读材料' } });
  assert.deepEqual(tracker.snapshot(), { phase: 'read_file', basis: 'explicit_progress' });
  tracker.observe({ type: 'item.completed', item: { type: 'reasoning', text: 'BB_PROGRESS:write_document' } });
  assert.equal(tracker.snapshot().phase, 'read_file');
  tracker.observe({ type: 'item.completed', item: { type: 'agent_message', text: 'BB_PROGRESS:analyze' } });
  assert.deepEqual(tracker.snapshot(), { phase: 'unknown', basis: 'explicit_progress' });
  tracker.observe({ type: 'item.completed', item: { type: 'agent_message', text: 'BB_PROGRESS:write_document' } });
  assert.equal(tracker.snapshot().phase, 'edit');
  tracker.observe({ type: 'item.completed', item: { type: 'agent_message', text: 'BB_PROGRESS:check_document' } });
  assert.equal(tracker.snapshot().phase, 'verify');
  tracker.observe({ type: 'item.completed', item: { type: 'agent_message', text: 'BB_PROGRESS:retry' } });
  assert.equal(tracker.snapshot().phase, 'verify');
});
