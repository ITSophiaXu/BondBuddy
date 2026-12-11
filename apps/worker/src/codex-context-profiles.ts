import { createHash } from 'node:crypto';
import type { CodexTaskProfile } from './codex-task-profiles.js';

export const CONTEXT_TASK_ROLES = ['text', 'materials', 'review', 'image', 'file'] as const;
export type CodexContextProfile = {
  model_provider: string; model_id: string; task_role: CodexTaskProfile;
  context_window: number; max_context_window: number; auto_compact_token_limit: number;
};
export type CodexContextConfig = { version: string; profiles: readonly CodexContextProfile[] };
export type CodexContextSnapshot = CodexContextProfile & {
  context_config_version: string; context_config_sha256: string;
  profile_source: 'configured' | 'legacy_compatibility';
};
const profile = (model_provider: string, model_id: string, task_role: CodexTaskProfile): CodexContextProfile => ({
  model_provider, model_id, task_role, context_window: 1_000_000, max_context_window: 1_000_000,
  auto_compact_token_limit: model_provider === 'deepseek' ? 256_000 : task_role === 'file' ? 128_000 : 900_000,
});
/** Tokens use decimal K. Business instructions and supplier limits have separate owners. */
export const DEFAULT_CODEX_CONTEXT_CONFIG: CodexContextConfig = Object.freeze({
  version: 'codex-context-20261211-v1',
  profiles: Object.freeze(['copilot_enterprise', 'deepseek'].flatMap(provider => CONTEXT_TASK_ROLES.map(role =>
    Object.freeze(profile(provider, provider === 'deepseek' ? 'deepseek-flash' : 'gpt-6-sol', role))))),
});
const invalid = (): never => { throw new Error('MODEL_ADAPTER_CONFIG_INVALID'); };
const id = (v: unknown) => typeof v === 'string' && /^[A-Za-z0-9._-]{1,128}$/.test(v);
const tokens = (v: unknown): v is number => Number.isSafeInteger(v) && Number(v) > 0 && Number(v) <= 100_000_000;
export function isCodexContextProfile(v: unknown): v is CodexContextProfile {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return false;
  const p = v as CodexContextProfile;
  return typeof p.model_provider === 'string' && /^[a-z0-9_-]{1,64}$/.test(p.model_provider) && id(p.model_id) &&
    CONTEXT_TASK_ROLES.includes(p.task_role) && tokens(p.context_window) && tokens(p.max_context_window) &&
    tokens(p.auto_compact_token_limit) && p.context_window <= p.max_context_window && p.auto_compact_token_limit < p.context_window;
}
export function validateCodexContextConfig(value: unknown): CodexContextConfig {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return invalid();
  const config = value as CodexContextConfig;
  if (!id(config.version) || !Array.isArray(config.profiles) || !config.profiles.length || config.profiles.length > 200) return invalid();
  if (Object.keys(config).some(k => !['version', 'profiles'].includes(k))) return invalid();
  const keys = new Set<string>();
  for (const p of config.profiles) {
    if (!isCodexContextProfile(p) || Object.keys(p).some(k => !['model_provider','model_id','task_role','context_window','max_context_window','auto_compact_token_limit'].includes(k))) return invalid();
    const key = JSON.stringify([p.model_provider,p.model_id,p.task_role]);
    if (keys.has(key)) return invalid();
    keys.add(key);
  }
  return config;
}
export function loadCodexContextConfig(json: string | undefined): CodexContextConfig | undefined {
  if (json === undefined) return undefined;
  try { return validateCodexContextConfig(JSON.parse(json)); } catch { return invalid(); }
}
export function resolveCodexContextProfile(provider: string, model: string, role: CodexTaskProfile,
  configured?: CodexContextConfig): CodexContextSnapshot {
  const config = validateCodexContextConfig(configured ?? DEFAULT_CODEX_CONTEXT_CONFIG);
  let selected = config.profiles.find(p => p.model_provider === provider && p.model_id === model && p.task_role === role);
  // Preserve legacy custom/test model routes; never borrow a different supplier/model entry.
  // Explicit configuration is complete for the routes it enables: missing tuples fail closed.
  const source = selected ? 'configured' : 'legacy_compatibility';
  if (!selected) {
    if (configured || !CONTEXT_TASK_ROLES.includes(role)) return invalid();
    selected = {model_provider:provider,model_id:model,task_role:role,context_window:1_000_000,max_context_window:1_000_000,
      auto_compact_token_limit:role === 'file' ? 128_000 : 900_000};
    if (!isCodexContextProfile(selected)) return invalid();
  }
  const canonical = {version:config.version,profiles:[...config.profiles].map(p => ({
    model_provider:p.model_provider,model_id:p.model_id,task_role:p.task_role,context_window:p.context_window,
    max_context_window:p.max_context_window,auto_compact_token_limit:p.auto_compact_token_limit,
  })).sort((a,b) => {const x=JSON.stringify([a.model_provider,a.model_id,a.task_role]),y=JSON.stringify([b.model_provider,b.model_id,b.task_role]);return x<y?-1:x>y?1:0;})};
  return Object.freeze({...selected,context_config_version:config.version,
    context_config_sha256:createHash('sha256').update(JSON.stringify(canonical)).digest('hex'),profile_source:source});
}
export function isCodexContextSnapshot(value: unknown): value is CodexContextSnapshot {
  if (!isCodexContextProfile(value)) return false;
  const s = value as CodexContextSnapshot;
  return id(s.context_config_version) && /^[a-f0-9]{64}$/.test(s.context_config_sha256) &&
    ['configured','legacy_compatibility'].includes(s.profile_source) && Object.keys(s).length === 9;
}
