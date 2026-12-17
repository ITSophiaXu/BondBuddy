import { isWordOnlyProspectusUpload, M1_UPLOAD_MIME_TYPES, UPDATE_PROSPECTUS_WORD_MESSAGE } from '@bondbuddy/contracts';
import { Problem } from './data.js';
import { legacyOfficeUploadFormat, legacyOfficeUploadMessage } from '@bondbuddy/contracts';

export function assertQaOfficeUploadFormat(kind: string, filename: string, mediaType: string): void {
  const format = legacyOfficeUploadFormat(filename, mediaType);
  if (kind === 'qa' && format && !((format === 'doc' && /\.doc$/i.test(filename) && mediaType === 'application/msword') || (format==='xls' && /\.xls$/i.test(filename) && mediaType==='application/vnd.ms-excel'))) throw Object.assign(new Problem(422, 'MATERIAL_FORMAT_UNSUPPORTED', legacyOfficeUploadMessage(format)), { legacyOfficeUpload: format });
}

export function assertProjectUploadFormat(kind: string, role: string, filename: string, mediaType: string): void {
  assertQaOfficeUploadFormat(kind, filename, mediaType);
  assertProspectusUploadFormat(kind, role, filename, mediaType);
}

/** Enforce the project policy before reserving, transferring or completing a new upload. */
export function assertProspectusUploadFormat(kind: string, role: string, filename: string, mediaType: string): void {
  if (isWordOnlyProspectusUpload(kind, role) &&
      !((mediaType === M1_UPLOAD_MIME_TYPES[0] && /\.docx$/i.test(filename)) || (mediaType === 'application/msword' && /\.doc$/i.test(filename)))) {
    throw Object.assign(new Problem(422, 'MATERIAL_FORMAT_UNSUPPORTED', UPDATE_PROSPECTUS_WORD_MESSAGE),
      { updateProspectusWord: true });
  }
}
