import { safeId } from './paths.mjs';

export function planRuns({arm, profile, environment, cases, repeats, slots, estimatedMinutes, budgetRuns}) {
  [arm, profile, environment].forEach(safeId);
  if (!Array.isArray(cases) || !cases.length || new Set(cases).size !== cases.length ||
      ![repeats, slots].every(n => Number.isSafeInteger(n) && n > 0) ||
      !Number.isSafeInteger(budgetRuns) || budgetRuns < 0 ||
      (estimatedMinutes != null && (!Number.isFinite(estimatedMinutes) || estimatedMinutes < 0))) {
    throw new Error('RUN_PLAN_INVALID');
  }
  cases.forEach(safeId);
  const attempts = cases.length * repeats;
  if (!Number.isSafeInteger(attempts) || attempts > budgetRuns) throw new Error('RUN_BUDGET_EXCEEDED');
  return {arm, profile, environment, cases: [...cases], repeats, slots, attempts, budgetRuns, estimatedMinutes: estimatedMinutes ?? null};
}

export function printPlan(inputs, output = process.stdout) {
  const plan = planRuns(inputs);
  output.write(JSON.stringify(plan) + '\n');
  return plan;
}
