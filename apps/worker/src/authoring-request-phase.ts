import type { ModelRequestPhase, ModelRequestPhaseBasis } from './model-gateway.js';

export type AuthoringRequestPhase = { phase: ModelRequestPhase; basis: ModelRequestPhaseBasis };

/** A bounded observation of the last declared authoring stage, not a claim about request contents. */
export function createAuthoringRequestPhaseTracker() {
  let current: AuthoringRequestPhase = { phase: 'unknown', basis: 'unknown' };
  const progress: Record<string, ModelRequestPhase> = {
    read_materials: 'read_file', read_knowledge: 'read_file',
    analyze: 'unknown', write_document: 'edit', check_document: 'verify',
    prepare_download: 'verify',
  };
  return {
    observe(event: Record<string, unknown>) {
      if (event.type !== 'item.completed') return;
      const item = event.item;
      if (!item || typeof item !== 'object' || Array.isArray(item)) return;
      const record = item as Record<string, unknown>;
      if (record.type === 'agent_message' && typeof record.text === 'string') {
        const match = /^BB_PROGRESS:([a-z_]+)(?:\s*\|[^\r\n]*)?$/.exec(record.text.trim());
        if (match && Object.hasOwn(progress, match[1]))
          current = { phase: progress[match[1]], basis: 'explicit_progress' };
      }
    },
    snapshot(): AuthoringRequestPhase { return { ...current }; },
  };
}
