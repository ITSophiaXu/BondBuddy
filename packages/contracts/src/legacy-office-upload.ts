/** New uploads must use modern Office formats; old persisted receipts remain readable. */
export type LegacyOfficeUploadFormat = 'doc' | 'xls';
export function legacyOfficeUploadFormat(filename: string, mediaType = ''): LegacyOfficeUploadFormat | undefined {
  const ext = filename.trim().split('.').at(-1)?.toLowerCase();
  if (ext === 'doc' || mediaType === 'application/msword') return 'doc';
  if (ext === 'xls' || mediaType === 'application/vnd.ms-excel') return 'xls';
}
export function legacyOfficeUploadMessage(format: LegacyOfficeUploadFormat): string {
  return format === 'doc'
    ? '暂不支持旧版 Word（.doc）格式。请用 Word 或 WPS 打开文件，选择“另存为”保存为 .docx 后重新上传。请勿仅修改文件名后缀。'
    : '暂不支持旧版 Excel（.xls）格式。请用 Excel 或 WPS 打开文件，选择“另存为”保存为 .xlsx 后重新上传。请勿仅修改文件名后缀。';
}
export const legacyOfficeUploadFieldError = (format: LegacyOfficeUploadFormat) => ({
  field: 'material_upload', code: format === 'doc' ? 'LEGACY_OFFICE_DOC' : 'LEGACY_OFFICE_XLS', message: legacyOfficeUploadMessage(format),
});
export function legacyOfficeUploadFieldFormat(value: unknown): LegacyOfficeUploadFormat | undefined {
  if (!value || typeof value !== 'object') return;
  const field = value as Record<string, unknown>;
  if (field.field !== 'material_upload') return;
  if (field.code === 'LEGACY_OFFICE_DOC') return 'doc';
  if (field.code === 'LEGACY_OFFICE_XLS') return 'xls';
}
