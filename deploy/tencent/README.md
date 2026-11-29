# T2 Tencent deployment layout

This is a development configuration for the proposed two-server deployment. It does not deploy production. Build both hosts from the same reviewed commit and use an immutable `BB_IMAGE_TAG` equal to that commit SHA.

| Host | Capacity in proposal | Services | Public ports |
| --- | --- | --- | --- |
| A, existing Tencent server | User reports upgraded to 4 vCPU, 4 GiB RAM, 60 GiB SSD, 500 GiB/month transfer; verify live instance before deployment | HTTPS Nginx and static web, API, parse-worker, ops-scheduler, self-hosted PostgreSQL 16, daily database backup | 80, 443; private-IP 5432 for B only |
| B, new Tencent server | 4 vCPU in proposal; verify RAM and disk | `update_direct` worker (5 slots), general worker for ordinary update/generation/QA (1 slot), review worker (1 slot) | None |

The root `Dockerfile` belongs to the old Cowork service. `build.sh` uses the existing `deploy/m1/Dockerfile` targets as the pinned dependency build and wraps them with the new T2 Dockerfiles. The worker target supplies Node 22, Python 3.11, LibreOffice, Simplified Chinese Tesseract, and integrity-pinned Codex CLI 0.167.0. The web target builds the current frontend and the T2 wrapper installs HTTPS Nginx configuration. Never substitute a mutable image tag in a release.

## T1 inputs and private files

Copy each host's `.env.example` to `.env` and merge all existing private business, payment, auth, model, and parsing values from the approved environment. The examples are deliberately incomplete. T1 must provide the server private IPs, COS bucket and restricted credentials, certificate files, verified domain, and model concurrency setting. A hosts the sole PostgreSQL 16 business database; B reaches it through A's private IP. Both hosts must reach the same COS bucket. Do not commit populated `.env`, keys, certificates, or customer data. Restrict PostgreSQL 5432 on A to B's private IP; restrict SSH 22 to operator IPs. The Compose binding for 5432 uses A's private IP, never `0.0.0.0`.

PR #1770 adds `update_direct` as an internal job kind while the public task kind remains `update`. The five-slot worker claims only `update_direct`; a one-slot general worker keeps ordinary `update`, `generation`, and `qa` claimable, and a separate one-slot worker handles `review`. Parsing remains on A. The API and scheduler require heartbeats from all four groups. The direct pilot remains disabled (`BB_DIRECT_DOCX_ENABLED=0`) until its allowlist, migration `0173_direct_docx_worker_capability.sql`, COS integration, and end-to-end gates are completed; `BB_DIRECT_DOCX_WORKER_GROUP=authoring` matches the B worker heartbeat. PR #1770 must be integrated before these Compose files can start a direct worker.

Keep the ordinary `update` path for inputs outside PR #1770's direct eligibility, including a different issuer, a non-editable source, or already locked historical jobs. The direct path requires an explicitly selected editable DOCX from the same issuer and an enabled allowlist. Do not route an ineligible source into direct editing merely to fill the dedicated slots.

B can run up to seven concurrent jobs with these settings. PR #1770's local test used two direct slots on 4 CPU/8 GiB; five direct slots on the actual B host have not been capacity-tested. T7 must measure memory, CPU, queue latency, and model concurrency under mixed load before accepting the five-slot target. If capacity is insufficient, change the target or host size through the integrated release plan rather than asserting five-way readiness from Compose syntax alone.

Set A's `DATABASE_URL` host to `postgres` and B's to A's private IP. The backup service uses `pg_dump` against A's database, uploads to `database/daily/` in COS, and deletes backups older than 14 days. The COS identity needs only the target bucket's object operations; T1 must verify the official CAM action mapping and a real API call before granting it. Configure the `logs/` COS lifecycle separately: low-frequency storage after 30 days, deletion after 180 days.

## Build and start in an isolated test environment

On a clean checkout of the fixed commit, run `BB_IMAGE_TAG=<commit> sh deploy/tencent/build.sh` and transfer/load the built images on both hosts. On A, run `docker compose --env-file deploy/tencent/a/.env -f deploy/tencent/a/compose.yml up -d postgres` first. Run `node db/migrate.mjs` in the API image against A's database once, with the fixed release's migration set and a tested backup. Then use `docker compose --env-file deploy/tencent/a/.env -f deploy/tencent/a/compose.yml up -d` on A and the matching `b/compose.yml` on B. Verify `/healthz` over HTTPS, API health, worker registration, COS read/write, and backup object creation. Restore a backup into a separate test PostgreSQL 16 instance and verify it before production use.

The planned T3 COS adapter, T4 queue simplification and lease changes, T5 log cleanup, and T7 local end-to-end tests are required before this configuration can meet the proposal's acceptance criteria. The current source still uses Azure Blob directly in places; these files alone cannot make COS storage functional. Do not use this PR to switch production traffic. The dedicated release chat handles any deployment after integrated testing and user acceptance.
