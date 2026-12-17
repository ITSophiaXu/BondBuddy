# Legacy DOC upload conversion

Issue #2059. New DOC uploads in update and QA projects are converted. QA question lists, adopted prospectuses and supplements all use the conversion lane; core saved inputs still require validated DOCX. QA uploads set immutable `conversion_target=docx` for DOC, including QA attached to another project kind; unrelated upload clients retain their prior behavior. XLS conversion is outside this change.

## Runtime and release order

1. Apply additive migrations `0188_legacy_doc_conversion.sql` and `0189_upload_doc_conversion_target.sql` before replacing application processes. It adds provenance and conversion-cache columns and extends reuse/tombstone guards. Existing materials are not rewritten.
2. Build API and worker from the same commit using `deploy/m1/Dockerfile`. Both need LibreOffice Writer and `olefile==0.47`. API uses Python from `/opt/template-preview/bin`; worker uses its existing Python environment. `BB_LEGACY_DOC_PYTHON` can explicitly select Python; otherwise the converter uses `BONDBUDDY_WORD_PYTHON` or `python3` from PATH.
3. Run the existing confirmation consumer with `BB_UPLOAD_CONFIRMATION_ENABLED=1`. The split main deployment already supplies a disk-backed `BB_UPLOAD_SPOOL_DIR` and spool budget. Keep this directory off RAM-backed `/tmp`. No model job or model credentials are needed to convert a file.
4. Update web after the API and confirmation consumer are ready. Verify a DOC becomes a usable DOCX and is only then adopted as a historical source. Download both identities, refresh during confirmation, and exercise an invalid DOC. Preserve #2022's financial format restrictions and section-level format help when integrating its unmerged commits.

This changes API, contracts, confirmation consumer, web and a migration; a web-only release is insufficient. No release/deployment is performed by this development PR.

## Processing and limits

The original upload remains a private, immutable DOC object. DOC completion always returns through the durable confirmation outbox, including clients that omit `Prefer: respond-async`. A successful material describes the validated DOCX, with a separate public `source_document` containing original filename/type/size/SHA and converter version. Storage keys stay private. Client receipts match the uploaded original through this provenance rather than treating the DOC's SHA as the DOCX's SHA.

The converter verifies a real Word compound file, rejects encryption and active/embedded OLE content, and uses a separate LibreOffice profile with macros and link/field updates disabled. It receives a minimal environment, fixed filenames and argument-array execution. A child process is bounded to 90 seconds, 60 CPU seconds, 2 GiB virtual address space and 100 MiB per file; existing container limits still apply. The subprocess runs inside the existing container, not a separate VM or desktop Word session. Conversion success does not establish exact layout preservation or business-data verification.

Only one conversion per application database holds the advisory lock. Busy slots return to the existing leased retry queue. DOC transient errors allow 36 attempts per batch; ordinary uploads retain 12. The lease is checked again before material/adoption commits. Crash leftovers under the dedicated spool prefix are removed by the next lock holder; originals and confirmed conversion outputs remain in private object storage for recovery.

Converted OOXML passes strict DOCX inspection and an object-store readback/hash check. Conversion metadata is stored before writing the derivative. Cached objects are rehashed and are never silently overwritten on identity mismatch. Tombstoned/deleted outputs are not reused. A renamed identical DOC in the same project/role resolves to the same material; another role remains a separate material.

## Retention and rollback

Original and derivative objects follow the existing configured retention policy. The last live/pinned material copy protects a shared original. Abandoned/failed upload derivatives join orphan cleanup after the configured grace period. No new retention default is introduced.

Keep the migration and new API/consumer while any DOC confirmations, source-bound receipts or source tombstones exist. Do not roll the whole backend back to a version that assumes uploaded and canonical bytes share one identity. If the feature must be withdrawn, disable new DOC selections in web, let accepted confirmations drain on the compatible API/consumer, and retain provenance/original download and lifecycle handling. Do not drop the new columns or delete raw files to roll back UI.

For conversion failure, users should see: “旧版 Word 自动转换未完成。请用 Word 或 WPS 打开文件，另存为 .docx 后重新上传；请勿仅修改后缀。” Encrypted files require an unencrypted copy. Temporary capacity/storage errors preserve the same upload for retry. XLS still requires Excel/WPS “另存为 .xlsx”.
