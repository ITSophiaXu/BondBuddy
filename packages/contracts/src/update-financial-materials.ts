export const UPDATE_FINANCIAL_MATERIALS_REQUIRED_MESSAGE = '请先上传并保存审计报告或财务报表（含附注），再开始更新。';
export const UPDATE_FINANCIAL_MATERIALS_REQUIRED_FIELD_ERROR = {
  field: 'materials', code: 'UPDATE_FINANCIAL_MATERIALS_REQUIRED', message: UPDATE_FINANCIAL_MATERIALS_REQUIRED_MESSAGE,
} as const;

/** Upload presence only: period coverage and document content still require their existing checks. */
export function hasUpdateFinancialMaterials(materials: readonly { role: string; state?: string; deleted_at?: unknown; internal_template?: boolean }[]): boolean {
  return materials.some(material => ['audit', 'financial', 'interimFinancial'].includes(material.role)
    && (material.state === undefined || material.state === 'persisted') && !material.deleted_at && !material.internal_template);
}

export function isUpdateFinancialMaterialsRequiredFieldError(value: unknown): boolean {
  return !!value && typeof value === 'object'
    && (value as Record<string, unknown>).field === UPDATE_FINANCIAL_MATERIALS_REQUIRED_FIELD_ERROR.field
    && (value as Record<string, unknown>).code === UPDATE_FINANCIAL_MATERIALS_REQUIRED_FIELD_ERROR.code;
}
