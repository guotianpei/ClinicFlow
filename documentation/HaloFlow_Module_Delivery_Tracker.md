# HaloFlow Module Delivery Tracker

Last updated: 2026-12-30 (**P1b CP-A merged** — PR #159: the connected-booking `CapabilityEvidence` gate `haloflow.m05.vbc_evidence`, a pure validator over offline evidence; no provider call, no live calls or SMS, no real EHR, no real patient data, no deployment; `main` `a231323`; see "Current position"). Previous update: 2026-12-29 (**P1b started on its export-independent work; CP-O harness fix merged** — PR #157: the CP-O test child publishes `origins.json` atomically, test harness only; P1b split into work that proceeds now and items blocked on named inputs; no product code, no live calls or SMS, no real EHR, no real patient data, no deployment; `main` `f5758a6`; see "Current position"). Previous update: 2026-12-28 (**vbc G-WIRE / G-OPS merged** — PR #155: the wired `vbc_serve` runtime, the t253/t254 health surface (target 254) and `voice-vbc` profile, the local control socket and the `vbc_ops` operator CLI with a bounded stop contract, and the operator runbook; synthetic only, no live calls or SMS, no real EHR, no real patient data, no deployment; `main` `822c8cd`; see "Current position"). Previous update: 2026-12-24 (**Connected voice booking P1a merged** — PR #153: the vbc connected-booking package P1a, M05 units t239–t252 behind `include_vbc` on the synthetic registry (target 252), the simulated Vapi tool contract, listener, serve path, cost budget and probe; synthetic only, no live calls or SMS, no real EHR, no real patient data, no deployment; `main` `0eb1047`; see "Current position"). Previous update: 2026-12-19 (**Step A SH-H1 M3 merged** — PR #150: synthetic `fresh_phone` numbers come from a process-local unique allocator in the reserved +1555 2000000–4999999 range, so the helper no longer repeats a number within a worker process (parallel workers keep separate disposable database clusters); test support only, no product behaviour change, no deployment; `main` `a761a99`; see "Current position"). Previous update: 2026-12-18 (**PT parallel tests merged** — PR #149: pytest-xdist with one disposable PostgreSQL 17 cluster per worker, and the CI gate test step runs with `-n 4 --dist loadfile --max-worker-restart=0`; CI and test tooling only, no product code, no deployment; `main` `99373af`; see "Current position"). Previous update: 2026-12-14 (**VB1 synthetic inbound voice booking merged** — PR #147: the bounded synthetic voice booking package CP0–CP7b, M05 units t220–t238 behind `include_vb1` on the synthetic registry, simulated scheduler with an EMR-neutral contract; synthetic only, no PHI, no real EHR, no real calls or SMS, no deployment; `main` `18d7363`; see "Current position"). Previous update: 2026-12-13 (**CS change-scoped CI merged** — PR #142: each CI run first resolves a mode (FULL / SCOPED / NONE / STALE), then checks an execution identity per job, and an aggregate check `verify-m01-all` passes only for a FULL run whose nine identity records match the tested commit; CI only, no product code, no deployment; `main` `f9ba7a1`; see "Current position"). Previous update: 2026-12-07 (**RF reporter fix merged** — PR #139: the CI pytest node record, the enforcing comparator and the re-collection-safe reporter, so the run classification reads PASS instead of UNKNOWN; CI and test tooling only, no product code, no deployment; `main` `cffd59d`; see "Current position"). Previous update: 2026-12-06 (**HX1 helper EXECUTE closure and CI split P1 merged** — PR #137, t219 revokes PUBLIC EXECUTE on the fifteen D3c-2 helpers behind `include_hx1` on the synthetic registry; PR #138, the C09 reach rows split into parts a/b; plus #136 (tracker); synthetic only, no deployment; `main` `6946b3b`; see "Current position"). Previous update: 2026-12-05 (**Appointment verification D3c slice 3 merged** — PR #135, simulated CGM eMDs import and documentation truth: the t217 `m05_av_emr_import` gateway (declaration-bound validation, source identity and version ledger, dispatch only through existing directory / E1 / t171 / `av_append` paths), t218 documentation truth from live E5 and the runtime EXECUTE closure, DATA-05 JSON Schemas, M05 units t216–t218 on the synthetic registry; synthetic only, simulated EHR source, no real EHR, no deployment; `main` `ac00d69`; see "Current position"). Previous update: 2026-12-04 (**Appointment verification D3c slice 2 merged** — PR #133, extraction contracts: pure validator and stub adapters, documents / candidates / targets / review history / attempts / idempotency, ingest, claim, settle, staff read and review, M05 units t209–t215 on the synthetic registry; synthetic only, no real model, no network call, no deployment; `main` `a2c74a6`; see "Current position"). Previous update: 2026-12-03 (**Appointment verification D3c slice 1 merged** — PR #131, staff resolution: durable work state, staff prepare/apply/packet/indicator, publisher and create-item v4, review tick, and the OD-D3C1-4 v5 staff-action routing with the t208 closure, M05 units t192–t208 on the synthetic registry; synthetic only, no deployment; `main` `0f72a60`; see "Current position"). Previous update: 2026-12-02 (**D3b slice 3 merged** — PR #129, bound requests, per-question routing, settle v2 and the operation-scope retry budget, M05 units t186–t191 on the synthetic registry; synthetic only, no deployment; `main` `530a3fa`; see "Current position"). Previous update: 2026-12-01 (**FX5 and FX3b merged; appointment verification D1, D2, D3a and D3b slices 1–2 merged; M01 tenant upgrade merged** — PRs #118, #122 (fax access for acting staff only, OD-FX11; the synthetic fax staff screen), #120, #123, #124, #125, #126 (the offline D1 evaluator; D2 policy and routing; D3a durable assessment, gate and attempts; D3b recovery by attempt id and classified recovery), #127 (M01 tenant upgrade publishes the recorded schema version), plus #119 (tracker) and #121 (B1-M7 anchor); synthetic only, simulated payer, no real EHR, no deployment; `main` `69fc9a5`; see "Current position"). Previous update: 2026-11-26 (**Incoming fax routing FX1–FX4 merged** — PRs #114, #115, #116, #117: fax tables, routing and support settings; staff actions and reads; the synthetic fax ingress, install profile and staff JSON routes; sender display (OD-FX10) and the staff queue read; synthetic only, simulated fax provider, no OCR, no deployment; `main` `cb01cd3`; FX5 (OD-FX11 actor-only fax access) open as PR #118; see "Current position"). Previous update: 2026-11-24 (**Eligibility E5 merged** — PR #112, simulated chart documentation of eligibility results (EL-12) and the staff action "Recorded in chart manually"; acceptance row E4-P07 PASS in SIMULATED mode only; synthetic only, simulated chart, no real EHR, no deployment; `main` `a34a430`; see "Current position"). Previous update: 2026-11-23 (**Eligibility E4 merged** — PR #110, the eligibility install profile, managed eligibility scheduler, simulated clearinghouse controls, E1–E5 scenarios, the eligibility staff screen and the t127 contact-history read, synthetic only, simulated clearinghouse, no deployment; `main` `3ed2433`; see "Current position"). Previous update: 2026-11-21 (**Eligibility E3b merged** — PR #108, staff outcomes, contact entries and version-bound closure, synthetic only, simulated clearinghouse, no screen, no deployment; `main` `3a8b884`; see "Current position"). Previous update: 2026-11-20 (**Eligibility E3a merged** — PR #106, eligibility cases, the case-event applier, settlement evidence and the case view, plus scheduler tenant checks and the CI reachability split, synthetic only, simulated clearinghouse, no deployment; `main` `ae46693`; see "Current position"). Previous update: 2026-11-19 evening (**Eligibility E2 merged** — PR #104, attempts, worker, scheduler, freshness, coalescing, recovery and expiry, synthetic only, simulated clearinghouse, no deployment; `main` `2c17da1`; see "Current position"). Previous update: 2026-11-19 (**Eligibility E1 merged** — PR #102, coverage intake, check timing, manual routing, counts and the not-received tick, synthetic only, simulated clearinghouse, no deployment; `main` `8fedd71`; see "Current position"). Previous update: 2026-11-18 (**Option B B5 merged** — PR #100, scenario load, simulator page and synthetic display, synthetic only, no deployment; Option B B1–B5 complete; `main` `4e1fc64`; see "Current position"). Previous update: 2026-11-16 evening (**Option B B4 merged** — PR #98, the synthetic HTML staff screen over the B3b staff routes, synthetic only, no deployment; `main` `0c6f6c2`; see "Current position"). Previous update: 2026-11-16 (**Option B B3b merged** — PR #96, synthetic staff JSON routes, simulator router and B-L1 labels behind a loopback request gate, synthetic only, no HTML screen or deployment; `main` `43fe4f2`; see "Current position"). Previous update: 2026-11-15 evening (**Option B B3a merged** — PR #94, synthetic runtime seal, guarded runtime and bounded startup/shutdown with drain, synthetic only, no staff routes or deployment; `main` `9d4419b`; see "Current position"). Previous update: 2026-11-14 evening (**Option B B2 merged** — PR #92, the synthetic installer `python -m haloflow.synthetic init | status` with disposable-cluster attestation, synthetic only, no app; CI split into three parallel jobs; `main` `e05bc51`, main CI 43636897218 success; see "Current position"). Previous update: 2026-11-11 evening (**Option B B1 merged** — PR #90, the fenced synthetic composition root, synthetic only, not composed; CI concurrency PR #88 merged; `main` `d687546`; see "Current position"). Previous update: 2026-11-11 morning (**L-1S package S-J merged** — PR #86, the write-back scheduler and a test-only combined synthetic lifecycle, synthetic only, not composed; `main` `bc28c90`; CI concurrency PR #88 open; see "Current position"). Previous update: 2026-11-10 evening (**L-1S package S-I merged** — PR #85, simulated EHR confirmation write-back, synthetic only, not composed; `main` `41794a8`; S-J open as PR #86; see "Current position"). Previous update: 2026-11-10 morning (PR #84, tracker paragraph for S-H H2/H3; `main` `e7789af`). Previous update: 2026-11-08 evening (**L-1S package S-H H1 merged** — PR #80, the synthetic outbound send/recovery contract with a fake sender only, not composed; `main` `7ed7892`; owner decisions Q-SH2 and P-1; see "Current position"). Previous update: 2026-11-08 (**L-1S packages S-F, S-G1a and S-G1b merged** — PR #75, the reply classifier and synthetic intake adapter (not composed); PR #76, the synthetic inbound-SMS ingress; PR #77, the test-side synthetic application harness (tests only); `main` `501f131`; see "Current position"). Previous update: 2026-11-07 (**L-1S packages S-D and S-E merged** — PR #72, service-chain integration tests (tests only), and PR #73, the due-window scheduler component (synthetic only, not composed, running nowhere); `main` `4eb1de8`; see "Current position"). Previous update: 2026-11-06 night (**L-1S package S-C merged** — PR #69, the D-S1 per-clinic activation switch wired into the M01 gateway, mechanism only, enabled for no clinic; `main` `404ce40`; see "Current position"). Previous update: 2026-11-06 evening (**L-1S package S-B merged** — PR #67, due-window selection, synthetic only; `main` `9f369d9`; see "Current position"). Previous update: 2026-11-06 (**L-1S package S-A merged** — PR #66, the reply / no-reply follow-up producer, synthetic only; `main` `d8c4722`; see "Current position"). Previous update: 2026-11-05 (**L-1W W4b merged** — PR #64, the tenant routes and capability matrix; `main` `dad968b`; see "Current position"). Previous update: 2026-11-04 evening (**L-1W W4a merged** — PR #62, the platform entry point; `main` `acf5e8a`; see "Current position"). Previous update: 2026-11-04 (**UC1 Parts A and B and L-1W W1–W3b merged** — PRs #55, #56, #57, #58, #59, #60, and PR #37 (CLAUDE.md refresh); `main` `43775ef`; owner decision OD-DEMO1 moves the final demo until SMS is live; see "Current position"). Previous update: 2026-10-29 evening (**HaloFlow reminder demonstrator** — PR #52 (characterization test) and PR #53 (PG16 test-teardown fix, test harness only); A-1 consolidated scripted acceptance run PASS SIMULATED on the Mac; `main` `68f8296`; see "Current position"). Previous update: 2026-10-29 (**HaloFlow reminder demonstrator** — PR #50: sandbox-mode restart recovery for simulated write-back, schema 5; `main` `5d59acb`; owner decisions OD-D2/OD-D3; see "Current position"). Previous update: 2026-10-28 evening (**HaloFlow reminder demonstrator** — PRs #43–#47: staff-screen fixes, staff feedback lines, an optional athenahealth Preview sandbox READ source, and sandbox department-timezone conversion; `main` `425146d`; see "Current position"). Previous update: 2026-10-28 (demonstrator at `main` `e1da39c`, PR #41). Previous update: 2026-09-30 (**M02 L-1 CLOSED** by owner decision — the production tenancy runtime composition with supported schema versions {3}, delivered as PR #34, `main` `3f449b5f`; the `main` CI run on that commit succeeded, 1545 passed; L-1S and L-1W remain open release prerequisites — see "M02 CP2 records" in the M02 delivery notes). Previous update: 2026-09-28 (**M02 CP2-2b CLOSED** by owner decision, with L-1, L-2 and L-6 accepted as carried limits — delivered as PR #30, `main` `56fcaf4c`; the `main` CI run on that commit succeeded, 1499 passed — see "M02 CP2 records" in the M02 delivery notes). Earlier update: 2026-09-27 (**M02 CP2-2a CLOSED** — delivered as PR #27, `main` `b8c672c7`; CP2-D25-order was pending at that closure, with the owner's risk accepted, and was itself **CLOSED later the same day** under narrowed semantics (i), with CI follow-up CI-D25-1 open — see "M02 CP2 records" in the M02 delivery notes). Earlier update: 2026-09-26 (**M02 CP2: CP2-0 and CP2-1 CLOSED; Gate 3 / PHASE-SIGNATURE-01 CREDITED; D-02 CLOSED; CP1 carried gaps CG-1, CG-2, CG-3 and CG-4 CLOSED**). Earlier update: 2026-09-17 (**M02 CP1 CLOSED AS DELIVERED**, CI run 47 green with lint, type and full test gates all executed; M02 CP0 closed by tracker record 2026-09-11; the CP0 source-amendment branch `docs/m02-cp0-source-amendments` merged to `main` on 2026-09-17)

## Current position — read this first

**HaloFlow — status as of 2026-12-30. `main` is at `a231323` (PR #159). P1b CP-A — the connected-booking `CapabilityEvidence` gate — is merged. Synthetic and offline only; no live calls or SMS, no real EHR, no real patient data, no provider call, no deployment.** Since the 2026-12-29 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #159 | 12-30 11:17 | `a231323` [52789830271, success] | **P1b CP-A: `CapabilityEvidence` gate** (`haloflow.m05.vbc_evidence`). `load_evidence` accepts a capability evidence file only when its bytes and the probe record's bytes match a trusted run (run id and both SHA-256 digests), the schema, producer and practice match, and every claim is backed by recorded observations; anything else is refused with a typed reason code. Documentation alone never switches a capability on; the two correlation flags stay False until CP-K. Pure validator, no database, no network. |

- **Review line:** CP-0 plan v1r4 aligned and CP-A red frozen at `eaf3fb2` (Codex 7fc2707f; 110 mutants, 106 killed, 4 equivalent); implementation accepted at `d90d7c0` (Codex 91991b0f; committed bytes equal the reviewed draft); final gate accepted (Codex 8b67da60). Local full regression at `d90d7c0`: 13299 passed. PR CI: ready-triggered FULL run 52750706560 success on attempt 1 (every required job and `verify-m01-all`; the tested merge commit `11516cd` has the head's tree). Index: `Work Session 2026-12-29/claude_p1b-checkpoint-index-r1-2026-12-30.md`.
- **Main CI:** push run 52789830271 (`a231323`) completed / success on attempt 1; every required job succeeded, including both mutation jobs and `verify-m01-all` (`pt-equivalence` and the advisory scoped job skipped by design); captured with job logs and SHA256SUMS in `Work Session 2026-12-29/claude_p1b-cpa-main-ci-52789830271/`.
- **In flight:** P1b CP-A2 (the evidence producer and builder `vbc_evidence_run`, plus the `vbc_probe` runner corrections; offline, mock transports only) — red frozen at `0436432` (Codex b71aa6b2; 94 mutants, 92 killed, 2 equivalent), implementation accepted at `cd4a22f` (Codex 94bbd69b), PR #160 (based on `main`, head `76fe52b` after a docstring-only fix) in its FULL CI run, final gate next.
- **Efficiency note (Codex, nonblocking):** the FULL PR run took 3 h 24 min elapsed.
- **Limits carried:** unchanged from the 2026-12-29 paragraph. CP-A is a gate over offline evidence; no capability is proven until the read-only and write probes run under their authorizations (EV-X2 credentials and EV-X3 synthetic allowlist from Rachel; write exception OD-2026-12-18).
- **Open and holds:** unchanged. **Open PRs:** #158 (this tracker), #160 (CP-A2), #36 and #79 (drafts, do not merge).

**HaloFlow — status as of 2026-12-29. `main` is at `f5758a6` (PR #157). P1b (connected booking, athenahealth mapping) has started on all work that does not need the athenahealth exports. Synthetic only; no live calls or SMS, no real EHR, no real patient data, no deployment.** Since the 2026-12-28 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #156 | 12-29 09:29 | `d11158d` [52541651488, success] | This tracker, 2026-12-28 paragraph |
| #157 | 12-29 09:29 | `f5758a6` [52541695262, success] | **CP-O harness: `origins.json` atomic publish.** `tests/synthetic/vbc_cpo_child.py` writes the file through a temporary file and `os.replace`, so the parent can no longer read it empty (race probe: 179–255 of 5000 bad reads before, 0 of 5000 after; Codex independently 2176 vs 0). Test harness only. Codex ACCEPT f6c4244f. |

- **P1b split** (Codex 875a47c2, authorized by Rachel 2026-12-29; plan and Unit 0 inventory `Work Session 2026-12-29/claude_p1b-plan-v1r1-2026-12-29.md`, revised after Codex REVISE 15a49de5 on CP-0):
  - **Proceeding now, without exports:** the Unit 0 inventory (required booking operations separated from optional downstream capabilities, each with provenance, unknowns, fallback and future owner); the Unit A `CapabilityEvidence` gate and its tests with fixtures only; Unit B field maps (provenance marked "synthetic fixture / unverified" or "legacy N-ATH observation") with strict parsers; Unit C booking, read-back and recovery scenarios with fixtures (the verified appointment reference kept separate from slot and call ids); the integrated scenario index.
  - **Blocked, with the exact missing input:**
    - official athenahealth reference pages: **p1–p7 received** — Codex rendered them from docs.athenahealth.com in a JavaScript browser on 2026-12-29 (open slots, booking, getting an appointment, cancelling, a patient's appointments, three patient-search variants, booked list and changed feed; `Work Session 2026-12-29/codex_athena_EV-X1_p1.txt`–`p7.txt`, checksum index `codex_athena_20261229.sha256`, verified by Claude; receipt `claude_p1b-ev-x1-receipt-2026-12-29.md`). Documentation evidence only: it supports the booking field maps, not capability flags, error mappings or runtime behaviour. Rachel's manual export is no longer needed. **p8–p11 received** the same evening (Codex interactive read-only capture at Rachel's request; `codex_athena_EV-X1_p8.txt`–`p11.txt`, index `codex_athena_p8-p11_20261229.sha256`, verified by Claude; receipt `claude_p1b-ev-x1-p8-p11-receipt-2026-12-29.md`): appointment notes are a separate write and do not prove a booking-note read-back (correlation flags stay off); department detail gives a time-zone name that is not guaranteed IANA (the configured zone stays authoritative); the error reference lists the booking 409 texts (candidate documented error mappings for review, none changing the conflict signal); status values do not establish attendance (downstream stays active/inactive). No new booking gate. Outstanding fields from p1–p7: the open-slot and patient-appointment row fields (collapsed in the capture), whether a booking keeps the slot id, a booking-note read-back, and reason id versus appointment type id for patient-initiated booking (provider ids required with reason ids);
    - read-only Preview probes — the Preview credentials confirmed working and the synthetic Preview patient allowlist confirmed (Rachel), plus Codex acceptance of the Unit A gate;
    - the capability flags (slot id becomes appointment id, correlation send and read, distinct conflict signal) — write probes, which need P1b alignment, the write exception OD-2026-12-18 and the existing connected-test authorization.
  - Unproven capabilities stay False or generic; documentation alone never switches a capability on.
- **Limits carried:** unchanged from the 2026-12-28 paragraph; the CP-O `origins.json` race is fixed by #157.
- **Open and holds:** unchanged. **Open PRs:** #36 and #79 (drafts, do not merge).

**HaloFlow — status as of 2026-12-28. `main` is at `822c8cd` (PR #155). vbc G-WIRE / G-OPS — the wired vbc_serve runtime, its local control socket and the `vbc_ops` operator CLI — is merged. Synthetic only; no live calls or SMS, no real EHR, no real patient data, no deployment.** Since the 2026-12-24 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #154 | 12-25 08:50 | `9e8d869` [51795113072, cancelled] | This tracker, 2026-12-24 paragraph |
| #155 | 12-28 15:13 | `822c8cd` [52376556147, success] | **vbc G-WIRE / G-OPS.** CP-H: the t253 `ending_since` trigger and t254 `m05_vbc_health` read (target 254), the `voice-vbc` synthetic install profile and `vbc_ops health` (exit 0 / 3 STOP ADVISED / 2). CP-R: the wired runtime (`vbc_runtime`: config, run-dir lock, catalog gateways, SIGTERM bridge, supervisor, admission; the lifespan owns stop and drain from a successful start) and the voice extension loops behind the real `vbc_serve` composition. CP-O: the control socket (`vbc_control`: 0600 AF_UNIX socket opened only while RUNNING, strict bounded request parser, one effectful command at a time, stop answered before any wedge) and the `vbc_ops` socket client (status, stop with exits NOT_RUNNING 0 / STOPPED 0 / STOP_TIMEOUT 4 at 63 s / STOPPED_UNCONFIRMED 5 / UNREACHABLE 6, database confirmation within one absolute 75 s budget, never a signal; controlled-test commands arm-a7, arm-a6b, release-attribution, reconcile) and the operator runbook `documentation/vbc-runbook.md`, whose executable blocks are run by a test. CI: the reach matrix gained the single-run test-make parts and the bounded recovery check (P2). |

- **Owner basis:** the 2026-10-25 delegation and the 2026-12-05 decision (athenahealth first, EMR-neutral contract, simulated until credentials). Rachel merged both PRs.
- **Review line:** plan v1r3 aligned by Codex (2dab45a3); tests-first freezes and green acceptances per checkpoint: CP-H (red `0db11fb`, green `502351f`), CP-R (red `46d4b0b`, green `6cac254`, follow-ups `30aaf9d`), CP-O (red `26c386c`, green v1 REVISE cb067711, green v1r1 ACCEPTED at `8bd3aeb`, Codex 535e460f, `Work Session 2026-12-24/codex_vbc-cpo-green-8bd3aeb-review-2026-12-28.md`). Index: `Work Session 2026-12-24/claude_vbc-gwire-evidence-index-v1r7-2026-12-28.md`. PR CI: exact-head FULL run 52251698155 success (12971 passed, every required job) and the ready-triggered FULL run 52290942741 success on attempt 2 with `verify-m01-all` (attempt 1 lost one pytest-xdist worker in the untouched `test_b5_p_ld3_concurrent_different_scenarios`; recorded as an unexplained one-off).
- **Main CI:** push run 52376556147 (`822c8cd`) completed / success on attempt 1; every required job succeeded, including both mutation jobs and `verify-m01-all` (`pt-equivalence` and the advisory scoped job skipped by design); captured with job logs and SHA256SUMS in `Work Session 2026-12-24/claude_vbc-gwire-main-ci-52376556147/`.
- **G-WIRE / G-OPS limits (from the acceptance notes):** synthetic local operator surface only, not connected-provider or pilot evidence; an abandoned stop-probe connection is cleaned up by the CLI process exit; the Linux cause of the 4139a18 CI proxy failure is inferred; net clinic effort savings are unmeasured.
- **Limits carried:** unchanged from the 2026-12-24 paragraph (VB1 t38 remains an intermittent carried limit; it failed once in run 52141811627 and passed in the later runs).
- **Next:** P1b needs athenahealth exports from Rachel before it can start.
- **Open and holds:** unchanged from the 2026-12-05 paragraph below. **Open PRs:** #36 and #79 (drafts, do not merge).

**HaloFlow — status as of 2026-12-24. `main` is at `0eb1047` (PR #153). Connected voice booking P1a (vbc) is merged. Synthetic only; no live calls or SMS, no real EHR, no real patient data, no deployment.** Since the 2026-12-19 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #152 | 12-20 | `78253ca` | This tracker, 2026-12-19 paragraph |
| #153 | 12-24 19:19 | `0eb1047` [51692994243, success] | **Connected voice booking P1a (vbc).** M05 units t239–t252, composed behind `include_vbc` on the VB1 synthetic registry (target 252): t239 the four vbc tables (call binding, tool-call replay ledger, offer choices, reconciliation linkage; no runtime table privilege), t240–t250 the typed binding-lifecycle and replay-ledger gateways (EXECUTE to the runtime only), t251/t252 reconcile and canonical read (EXECUTE to the controlled-test role `haloflow_vbc_controlled` only, alembic 010). Python side: the simulated Vapi tool contract (`vbc_vapi`, `vbc_contract`), listener and serve path, the per-call cost budget with exact-decimal cap arithmetic (`vbc_budget`), the probe and the controlled composition. Installed-state profiles re-measured. |

- **Owner basis:** the 2026-10-25 delegation and the owner decision of 2026-12-05 (athenahealth first, EMR-neutral contract, simulated until credentials). Rachel merged it.
- **Review line:** design v1r3 and the tests-first freeze aligned by Codex; cumulative green acceptance at `90edbf3` (`Work Session 2026-12-23/codex_vbc-p1a-v1r30-90edbf3-review-2026-12-24.md`, building on the `1c2da34` and `cb0e135` reviews). PR CI: exact-head FULL run 51573788858 success with `verify-m01-all` (nine identity records match the tested merge).
- **Main CI:** push run 51692994243 (`0eb1047`) completed / success on attempt 1; every required job succeeded (`pt-equivalence` and the advisory scoped job skipped by design); captured with job logs and SHA256SUMS in `Work Session 2026-12-24/claude_vbc-p1a-main-ci-51692994243/`.
- **P1a limits (from the acceptance notes):** synthetic and simulated only; no connected or external operation is authorized; P1b needs athenahealth exports from Rachel before it can start.
- **Limits carried:** unchanged from the 2026-12-19 paragraph.
- **In progress (not on main):** vbc G-WIRE / G-OPS (branch `feat/vbc-gwire-gops`, plan v1r3 aligned by Codex): checkpoint CP-H (the t253 `ending_since` trigger, the t254 `m05_vbc_health` read, the `voice-vbc` synthetic install profile, target 254, and the `vbc_ops health` command) has frozen tests (`0db11fb`, Codex ACCEPT) and a green candidate under local verification; CP-R and CP-O follow. Synthetic only.
- **Open and holds:** unchanged from the 2026-12-05 paragraph below. **Open PRs:** #36 and #79 (drafts, do not merge).

**HaloFlow — status as of 2026-12-19. `main` is at `a761a99` (PR #151). Step A SH-H1 M3, the unique `fresh_phone` allocator, is merged (PR #150). Test support only; no product behaviour change, no deployment.** Since the 2026-12-18 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #150 | 12-19 08:58 | `4d8ec61` [50495934640, success] | **Step A SH-H1 M3.** `fresh_phone` draws from a process-local unique allocator over the reserved synthetic range +1555 2000000–4999999 instead of independent random draws, so helper-generated numbers are not repeated within one worker process (SH-H1 finding M3). Uniqueness is per process: different processes may issue the same value; cross-worker isolation comes from each pytest-xdist worker's own disposable PostgreSQL cluster. |
| #151 | 12-19 08:58 | `a761a99` [50495957368, success] | This tracker, 2026-12-18 paragraph |

- **Owner basis:** the 2026-10-25 delegation; Rachel merged both PRs.
- **Step A review line:** proposal v1r2 aligned and tests-first frozen by Codex (`codex_stepA-shh1-m3-v1r2-freeze-2026-12-18.md`, tests at `8e81a69`); green v1r2 at `5495e3d` accepted (Codex `564c2de7`, `codex_stepA-shh1-m3-v1r2-acceptance.md`). PR CI: exact-head FULL `workflow_dispatch` run 50384983681 and the ready-triggered FULL `pull_request` run 50430896798, both success with `verify-m01-all` (`ci_identity: 9 FULL records match resolve`).
- **Evidence:** `Work Session 2026-12-06/claude_stepA-shh1-m3-green-v1r2-2026-12-18.md` and `claude_stepA-evidence/shh1-m3/` (bundle, red / green runs, `ci-5495e3d/`, `ci-ready-50430896798/`).
- **Main CI:** push runs 50495934640 (`4d8ec61`) and 50495957368 (`a761a99`) both completed / success on attempt 1, every required job succeeded (`pt-equivalence` and the advisory scoped job skipped by design); captured in `claude_stepA-evidence/shh1-m3/ci-main-a761a99/`.
- **Step A limits (from the freeze and acceptance notes):** the allocator's guarantee is process-local and single-threaded; concurrent allocator calls and several processes sharing one schema are outside it. The fixture defect is fixed, but the cause of the historical CI failure 49865662920 (still failed) is not proven by this fix.
- **Limits carried:** unchanged from the 2026-12-18 paragraph, minus the SH-H1 M3 fixture defect (now fixed); the F4-sys follow-ups, the C12 cosmetic follow-up, the CP7b timing note and the VB1 limits remain.
- **In progress (not on main):** Connected voice booking P1a (vbc, branch `feat/vbc-connected-booking-p1`): tests-first RED at `440510a` is the freeze candidate; Codex has aligned every budget correction (rules A–H, record schema, id domain, exact-`str` ids) and is completing its package-wide review before the freeze. Green preparation is on `feat/vbc-p1a-green-prep` (not evidence until the freeze). Synthetic only; no connected or external operation is authorized.
- **Open and holds:** unchanged from the 2026-12-05 paragraph below. **Open PRs:** #36 and #79 (drafts, do not merge).

**HaloFlow — status as of 2026-12-18. `main` is at `99373af` (PR #149). PT, parallel tests, is merged: the gate test step runs on four pytest-xdist workers, each with its own disposable PostgreSQL 17 cluster. CI and test tooling only; no product code, no deployment.** Since the 2026-12-14 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #148 | 12-14 21:53 | `019a421` [49450526794, success] | This tracker, 2026-12-14 paragraph |
| #149 | 12-18 07:54 | `99373af` [50299575409, success on attempt 2] | **PT: parallel tests.** One disposable PostgreSQL 17 cluster per pytest-xdist worker (owned socket roots, fail-closed teardown, no opt-in bypass); the CI gate test command `pytest ... -n 4 --dist loadfile --max-worker-restart=0` (D7); two m05 rows given a 60 s margin where a not-yet-due check raced real time (F5); two held-body drain rows bound by a row-local budget (F4). |

- **Owner basis:** the 2026-10-25 delegation; Rachel's 2026-12-12 instruction to finish CS and then PT before the next VB1-family gated runs. Rachel merged it.
- **PT review line:** RED frozen at r5 `91ef624` (Codex ACCEPT `d7a688fa`); GREEN scope v2 and amendments F2–F5 aligned (`1818832b`, `c3e4f381`, `9aec45b9`, `599b40ff`, `3fce4f90`); GREEN v2 accepted at `1bb3c88` (Codex `051b21c4`: 11,550 nodes all pass locally and in CI, comparator 0); D7 opt-in design v2 and tests-first aligned (`0025e684`, `7431f9aa`); D7 implementation accepted at `b484c6d` (Codex `90a7aaf3`: 16 of 16 mutations killed, serial / `-n 2` / `-n 4` comparator equality over 11,552 tests).
- **Evidence:** `Work Session 2026-12-06/claude_pt-green-packet-v2-2026-12-17.md`, `claude_pt-d7-impl-packet-2026-12-18.md` and the `claude_pt-*-evidence/` folders; Codex rulings `codex_pt-green-1bb3c88-review.md` and `codex_pt-d7-implementation-review-2026-12-18.md`.
- **Main CI on `99373af`:** run 50299575409 (push). Attempt 1 failed in one job: `verify-m01-reach (test-make, b)`, row 2A-C09mk, whose clean serial run exited 2 with two CP7b lifecycle timing failures; the other test jobs succeeded and `verify-m01-all` refused as designed. Attempt 2 reran the failed job: completed / success, all required jobs succeeded (`pt-equivalence` and the advisory scoped job skipped by design).
- **Limits carried:** the two CP7b lifecycle rows are timing-sensitive in the long serial reach run (attempt 1 above; not reproduced in attempt 2; cause not established); SH-H1 M3 (`fresh_phone` collisions; fix in PR #150, below) and F4-sys follow-ups; the C12 cosmetic follow-up; the VB1 limits from the 2026-12-14 paragraph.
- **In progress (not on main):** PR #150 (draft), Step A SH-H1 M3: a unique `fresh_phone` allocator, tests frozen by Codex, implementation on `fix/stepA-fresh-phone-unique`, FULL CI pending. Connected voice booking P1a (vbc, branch `feat/vbc-connected-booking-p1`): tests-first RED in review with Codex, no green implementation yet; the planning sequence after PT (connected voice booking acceptance, then AE1, then AL1) was aligned by Codex (`5f2831c6`) as planning only. Synthetic only; no connected or external operation is authorized.
- **Open and holds:** unchanged from the 2026-12-05 paragraph below. **Open PRs:** #36 and #79 (drafts, do not merge), #150 (draft).

**HaloFlow — status as of 2026-12-14. `main` is at `18d7363` (PR #147). VB1, the bounded synthetic inbound voice booking package (CP0–CP7b), is merged. It is synthetic only: simulated scheduler, no PHI, no real EHR reads or writes, no real calls or SMS, no deployment.** Since the 2026-12-13 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #145 | 12-13 19:12 | `97e4653` [49183427102, success] | This tracker, 2026-12-13 paragraph |
| #147 | 12-14 11:54 | `18d7363` [49340858246, success] | **VB1: bounded synthetic inbound voice booking.** M05 units t220–t238: the VB1 contract; sessions and verification; offers and the booking rules; book intent, the lease check, book record and finalization; recovery, late observations and the sweepers; the R13 event log and metric. On the synthetic registry behind `include_vb1`: the voice install profile, the lifecycle wiring, the voice runtime (a supervised retained kv connection and the taint fence) and the simulator page. The merge tree `808be596` is identical to the tree Codex accepted. |

- **Owner basis:** Voice V1 package v1r5 under the 2026-12-05 owner decision (athenahealth first, EMR-neutral contract, simulated until credentials) and the 2026-10-25 delegation. Rachel merged it.
- **VB1 review line:** checkpoints CP0–CP7b, each reviewed and accepted by Codex (record: `Work Session 2026-12-06/claude_vb1-checkpoints-2026-12-07.md`). CP7b GREEN R1 accepted at `e1e633b` (Codex `38c1d59d`). Design v1r4 plus amendment v1r5 A1–A5 aligned. Close-out route aligned (Codex `cff982d9`). Gate run: FULL run 49221051726 on the tested merge `ed6f767`, 11 jobs succeeded, 11,349 tests passed. PR run 49269991509 succeeded. Formal PR review: Codex ACCEPT `38abbf01`.
- **Evidence:** `Work Session 2026-12-06/claude_vb1-cp7b-evidence/closeout/` (CI records and PR #147 records, each with SHA256SUMS) and `claude_vb1-closeout-pr147-ci-2026-12-14.md`.
- **Main CI on `18d7363`:** run 49340858246 (push, attempt 1) completed / success: FULL, 11 jobs succeeded (the advisory scoped job is skipped by design), 11,349 gate tests passed, `ci_identity: 9 FULL records match resolve`. Records: `claude_vb1-cp7b-evidence/closeout/main-ci/`.
- **Limits carried (not resolved by VB1):** t38 intermittent failure (cause not established); T30e bounded dynamic checks and the contention window; the cross-process stale-positive residual; the CS API-read / admission window; F7 bounded synchronous startup delay. VB1 does not establish readiness for real calls, deployment readiness or a real EHR integration.
- PR #146 (CI-only host for the gate run) was closed unmerged. Runtime supported schema set and the production registry are unchanged.
- **In progress (not on main):** PT (parallel tests, pytest-xdist with one disposable cluster per worker). Codex froze the tests-only RED at round r5 (`91ef624`, branch `feat/pt-parallel-tests`; ACCEPT d7a688fa). GREEN is in progress on that branch; its CI scope amendments were aligned by Codex (1818832b). The next VB1-family gated runs follow PT (Rachel, 2026-12-12).
- **Open and holds:** unchanged from the 2026-12-05 paragraph below. **Open PRs:** #36 and #79 (drafts, do not merge).

**HaloFlow — status as of 2026-12-13. `main` is at `f9ba7a1` (PR #142). CS, the change-scoped CI, is merged: each run resolves a mode before any test job starts, and the aggregate check passes only for a FULL run with a matching execution identity.** Since the 2026-12-07 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #141 | 12-07 | `dab1b80` [47864747968, success] | This tracker, 2026-12-07 paragraph |
| #142 | 12-13 08:26 | `f9ba7a1` [49115315071, success] | **CS: change-scoped CI (resolver, mode selector, execution identity, aggregate check).** A resolve job reads the PR and its changed paths, then selects a mode. FULL applies to a protected push, a dispatch, the `full-ci` label, a PR that is not a draft, or any risky or unmapped path. SCOPED applies to draft PRs that touch only mapped test areas, which get a short advisory run. NONE means docs only, and STALE means a superseded head. Concurrency is set per job and per mode, so a SCOPED run never cancels a FULL one. Each execution job writes an identity record, and `verify-m01-all` passes only when all nine records match the resolved tested commit. A scope-map fault is a phase-B condition (FULL row 5 `scope_map_error`), never a phase-A refusal. |

- **Owner basis:** no new owner decision. CS is step 2 of the RF → CS → PT plan under the 2026-10-25 delegation. Rachel merged it.
- **CS review line:**
  1. CP0 v1r2 aligned with Codex;
  2. RED frozen (v1r2);
  3. GREEN, then GREEN v1r1 at `d86ffac` (Codex REVISE 7bace75a R1: scope-map faults are phase B);
  4. Codex ACCEPT d6f8350a (`codex_cs-green-v1r1-review.md`);
  5. exact-head CI 49040591291: completed / success, attempt 1, 12 jobs (the advisory job is skipped by design), 9,247 gate tests passed, and all nine FULL identity records match `resolve`;
  6. merged.
  - Live rows L1–L5, L8 and L9 ran before the merge (records in the GREEN v1r1 evidence).
  - Evidence: `Work Session 2026-12-06/claude_cs-green-v1r1-2026-12-12.md`, `claude_cs-green-evidence/d86ffac/` and `claude_cs-merge-handoff-2026-12-12.md`.
- **CS is complete (within the agreed scope).** The post-merge live rows ran on this tracker PR (#145), because `workflow_dispatch` exists only on `main`:
  - L6, dispatch with the current head: run 49115504511 succeeded. It resolved FULL on the tested merge `05d6912`, all nine FULL execution jobs succeeded, `ci_identity: 9 FULL records match resolve`, and 9,247 gate tests passed.
  - L7, dispatch with a superseded head: run 49115502031 was refused in phase A ("PR head is not inputs.head"). Every execution job was skipped and the aggregate failed, with no cancellation involved.
  - Codex ACCEPT e44777eb (`codex_cs-postmerge-l6-l7-review.md`). Evidence: `Work Session 2026-12-06/claude_cs-postmerge-l6-l7-2026-12-13.md` and `claude_cs-postmerge-evidence/`.
  - Main CI 49115315071 on `f9ba7a1` succeeded: FULL, nine identity records match, 9,247 passed. Later checkpoints may now rely on dispatch.
- **Limit carried:** the stale API-read/admission window (CS CP0 §6) is a disclosed design limit, not closed. Exact-current-head checks remain required.
- Runtime supported schema set unchanged: `frozenset({36})`. The production registry and catalogue are unchanged.
- **In progress (not on main):**
  - Inbound voice booking V1 (VB1, synthetic, simulated EHR) continues on feature branches. CP7b (runtime loops, takeover, taint, credential revocation): Codex accepted RED delta-2 at `54fa440`, and the full local regression passed at that head. GREEN is in progress. The production review fixed two connection-leak defects and the rotate COMMIT classification at `7d67801`, and the full regression is rerunning there.
  - Next is PT (parallel tests), before the next VB1 checkpoint's gated runs (Rachel, 2026-12-12).
- **Open and holds:** unchanged from the 2026-12-05 paragraph below. **Open PRs:** #36 and #79 (drafts, do not merge).

**HaloFlow — status as of 2026-12-07. `main` is at `cffd59d` (PR #139). The RF reporter fix is merged: CI now records every collected pytest node and classifies the run from that record.** Since the 2026-12-06 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #140 | 12-06 | `0c66f0a` [47735411189, success] | This tracker, 2026-12-06 paragraph |
| #139 | 12-07 09:28 | `cffd59d` [47842302109, in progress at writing] | **RF: node record, enforcing comparator, re-collection-safe CI reporter.** The CI-only pytest plugin `ci/ci_pytest_nodes.py` records the exact collected node ids and a phase signature per node (atomic write; nothing on xdist workers). `scripts/ci_compare_nodes.py` validates records and compares them; it exits 0 equal, 1 different, 2 invalid, 3 incomparable, and validation is total over JSON input. `scripts/ci_test_report.py` takes `--nodes --require-nodes`: identities are classname-aware, so re-collected tests are no longer folded by file; `node_mismatches` and `ambiguous_nodes` name the offending nodes; a missing or invalid required record gives UNKNOWN. The workflow loads the recorder in the gated pytest and adds a compare step. Tests: `tests/rf` (55 frozen + 14 invalid-shape rows). CI and test tooling only; no product code. |

- **Owner basis:** no new owner decision. RF is step 1 of the RF → CS → PT plan (parallel tests and CI scope) under the 2026-10-25 delegation. Rachel merged it.
- **RF review line:**
  1. CP0;
  2. RED v1r1 frozen at `4e8ef35` (Codex ACCEPT abae3bbe);
  3. GREEN `d3e8a4b`, whose CI failed on the M02 harness;
  4. GREEN r1 `c034b7e` (Codex REVISE 66ba80ec: an invalid-shape crash and the M17 harness);
  5. r2 RED `aacf757`, then GREEN `fb1679d`;
  6. exact-head CI 47779886135:
     - attempt 1: 8/10 jobs success. `verify-m01-b2-mutation` failed because an unrelated B2 control could not start a cluster on the runner address, so `pg_ctl` exited 1, and the aggregate job failed with it.
     - attempt 2 reran those two jobs unchanged: all 10 jobs success.
  7. `codex_rf-green-r2-final-gate-review.md` (ACCEPT 34418330, 12-07 ~09:21 ET);
  8. merged.
  - At fb1679d the gated pytest ran 8,856 tests, all passed. `classification.json` reads **PASS** with no mismatches or ambiguities, and the comparator reports `equal`. This closes the UNKNOWN classification gap that HX1 recorded.
  - Evidence: `Work Session 2026-12-06/claude_rf-green-r2-packet-2026-12-07.md`, `claude_rf-green-r2-evidence/`, and `claude_rf-green-r2-ci-evidence-fb1679d-attempt1/` and `-attempt2/`.
  - Limits carried:
    - `scripts/test_ci_test_report.py` is verified locally only;
    - xdist collection and transport belong to PT;
    - no durability is claimed across an OS crash.
- **Main CI for the 2026-12-06 merges:** 47711134080 (`40388e9`) success; 47735153751 (`6946b3b`) success.
- Runtime supported schema set unchanged: `frozenset({36})`. The production registry and catalogue are unchanged.
- **In progress (not on main):** Inbound voice booking V1 on `feat/vb1-synthetic-booking`. The CP0 test freeze is in correction rounds with Codex on the T30e static qualification checker. v1r6 now tokenizes with PostgreSQL's own scanner.
- **Open and holds:** unchanged from the 2026-12-05 paragraph below. **Open PRs:** #36 and #79 (drafts, do not merge).

**HaloFlow — status as of 2026-12-06. `main` is at `6946b3b` (PR #137). The HX1 helper EXECUTE closure and the CI split P1 are merged.** Since the 2026-12-05 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #136 | 12-06 14:16 | `03921a3` [47690380871, failure: only `verify-m01-reach (test-make)`, which ran about 5 h 37 m inside the gate-reachability step; every other job succeeded. This is the single-job runtime that #138 removes.] | This tracker, 2026-12-05 paragraph |
| #138 | 12-06 17:36 | `40388e9` [47711134080, in progress at writing] | **CI split P1:** the verify-m01-reach matrix is now lint-type/full, test-ci/a, test-ci/b, test-make/a, test-make/b and test-unit/full, run with `gate-reachability.sh --part a\|b\|full`. CI only; no product code. |
| #137 | 12-06 21:22 | `6946b3b` [47735153751, in progress at writing] | **HX1: close PUBLIC EXECUTE on 15 D3c-2 helpers.** M05 unit t219 (synthetic target 219) behind `include_hx1` on `include_d3c3`. It revokes PUBLIC EXECUTE on the fifteen SECURITY INVOKER D3c-2 helpers (exact signatures) and re-asserts the M05 owner's EXECUTE. It adds no runtime grant and edits no historical unit. Tests: the closure module (T1–T9) plus 150 re-collected D3c-1/2/3 test functions, all run at t219. Disclosed test-support edits: `d3b3_support` `job_file` and `d3b_restart_runner` compose t219 for targets ≥ 219. |

- **Owner basis:** no new owner decision. HX1 is the tracked D3c-2 helper EXECUTE follow-up of 2026-12-05, and P1 is CI maintenance under the 2026-10-25 delegation. Rachel merged both.
- **HX1 review line:** package v1 → v1r1 → CP0 RED (frozen at `9f3e960`) → CP1 GREEN `be56ea9` → merge of main into the branch `1db5533` → exact-head CI run 47711203535, all ten jobs success → `codex_hx1-cp1-final-review.md` (ACCEPT, 12-06 ~20:56 ET) → merged.
  - The raw pytest session shows 8,787 collected and 0 failed. The CI `classification.json` reads UNKNOWN: it mapped 8,497 of 8,787 nodes and lists 170 multiple-outcome nodes. This is the known reporter gap.
  - Evidence: `Work Session 2026-12-06/claude_hx1-cp1-ci-evidence-1db5533/`, `claude_hx1-cp1-final-gate-request-2026-12-06.md` and `claude_hx1-cp1-ready-handoff-2026-12-06.md`. The handoff note corrects the gate request's UNKNOWN statement.
- **P1 review line:** Codex ACCEPT 303ef8fc. Evidence: `Work Session 2026-12-06/claude_ci-p1-ci-evidence-2026-12-06.md`.
- Runtime supported schema set unchanged: `frozenset({36})`. The production registry and catalogue are unchanged.
- **In progress (not on main):**
  - RF reporter fix (step 1 of RF → CS → PT, the parallel-test and CI-scope plan): RED v1r1 frozen and accepted at `4e8ef35`; GREEN at `d3e8a4b` is in draft PR #139, with exact-head CI 47719562567 running. It addresses the classification gap above.
  - Inbound voice booking V1 on `feat/vb1-synthetic-booking`: CP0 v1r2 test corrections answer Codex's second CP0 review.
- **Open and holds:** unchanged from the 2026-12-05 paragraph below, except that the D3c-2 helper EXECUTE follow-up is now closed by HX1. **Open PRs:** #36 and #79 (drafts, do not merge) and #139 (RF, draft).

**HaloFlow — status as of 2026-12-05. `main` is at `ac00d69` (PR #135). Appointment verification D3c slice 3 (simulated CGM eMDs import, documentation truth, DATA-05 schemas) is merged.** Since the 2026-12-04 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #134 | 12-04 22:31 | `001c9bb` [47473764482, success] | This tracker, 2026-12-04 paragraph |
| #135 | 12-05 20:46 | `ac00d69` [main CI 47594823758: success, all eight jobs, completed 12-06 00:49 ET] | **D3c slice 3: simulated CGM eMDs import and documentation truth** (slice-3 rows on the merged head: 20 frozen units + 114 GREEN units + 38 ordinary, 9 premise and 20 GREEN PostgreSQL = 201; retained D3c-1 80 / D3c-2 42 re-collected at t218). M05 units t216–t218 (synthetic target 218) behind `include_d3c3` on the synthetic registry: t216 migrator (`m05_av_emr_declarations`, `_fields`, `_connectors`, `_identity`, `_intake`, `_orders`, `_imports`, `_attempts`, all owner-only; declaration and helpers), t217 `m05_av_emr_import` (the single runtime gateway, statement key `m05.verification.emr_import` under the publish capability: declaration-bound validation with MALFORMED pointers; deterministic importer appointment ref; source-identity binding; version ledger with replay / `VERSION_CONFLICT` / `superseded_on_arrival`; refusals reserve nothing; dispatch only through existing paths — appointment via `m05_directory_v4` in the directory lock order (contact_state → `m05_appointments` → E1) with a fresh existence read after importer serialization and a protected first-put enrolment that never replaces coverage installed meanwhile, insurance via `m05_el_intake`, orders staged then released through t171, evidence via `av_append` under the shared E1 row lock with coverage-binding revalidation; own-note suppression by provenance only), t218 overlays (`documentation[]` derived from live E5 truth; the D3c-2 packet / indicator / request bodies renamed owner-only; runtime EXECUTE = exactly the t215 set plus t217). Python: `m05.av_emr` (DATA-05 JSON Schemas for the import envelope and the staff request / response / packet contracts, checked against real t196 / t218 gateway responses; declaration schema `haloflow/documentation/integrations/cgm-emds-simulated-declaration-v1.schema.json`), `m05.av_emr_units`, `D3C3_STATEMENTS`, `include_d3c3` composition; `jsonschema==4.25.1` added to `[dev]` (tests only) with both locks. Harness: `d3c3_support.py`, `d3c3_retained.py` (re-collects the D3c-1 / D3c-2 suites at t218), restart runner composes t218 for t218 tenants. No real EHR, network call or spending. 20 files, +8367 / −8 |

- **Owner basis:** OD-D3C1-1–3 (2026-12-02) for the D3c package; no new owner decision in slice 3. Rachel merged.
- **Review line:** AV→E5 mapping v1 → architecture → test packet → red v1–v1r6 (accepted at `d2d04db`, 12-05 12:30) → green v1 `f3d53c1` → `codex_d3c3-green-v1-review.md` (F1 evidence serialization, F2 NULL source fields, F3 replay reservation, F4 DATA-05 schemas, F5 retained suites at t218) → green v1r1 `5e538ff` → `codex_d3c3-green-v1r1-review.md` (R1 appointment-import lock order, R2 schema-to-gateway matrix) → green v1r2 `2642db0` → `codex_d3c3-green-v1r2-review.md` (deadlock and schemas accepted; R1 enrolment freshness) → green v1r3 `cead03c` / `d569a57` → `codex_d3c3-green-v1r3-review.md` (R1 closed as a corrected finding) → exact-head CI run 47569104980 on `d569a57`, all eight jobs success (reach test-ci 4 h 09 m, test-make 3 h 53 m, test-unit 18 m, lint-type 2 m; verify-m01 1 h 05 m; mutation 3 h 10 m; b2-mutation 2 h 48 m; verify-m01-all) → `codex_d3c3-green-v1r3-final-acceptance.md` (ACCEPT, 12-05 20:42 ET) → merged 20:46 ET. Packets and evidence: `Work Session 2026-12-05/claude_d3c-slice3-red-packet-v1r4 … v1r6-delta`, `claude_d3c-slice3-green-packet-v1`, `…-v1r1-delta`, `…-v1r2-delta`, `…-v1r3-delta`, `…-v1r3-ci-addendum`, `claude_d3c3-*-source/` and `claude_d3c3-ci-47569104980-*` (sha256 in each manifest). Local evidence on `d569a57` (PostgreSQL 17.11): slice-3 201 passed; retained D3c-1 80 / D3c-2 42 at t218; original-target controls 83 / 50; t215 schema identical with `include_d3c3` off; ruff / mypy strict clean over the full m01.yml paths. CI main gate 8,588 passed; 544 mutants killed.
- **Known limits (D3c-3):** simulated CGM eMDs source only (no real EHR connector); importer appointment refs are deterministic per tenant and appointment id; the R1 race regressions were written after the fix (old-source replay is discrimination evidence, not a pre-implementation freeze).
- **Tracked follow-ups (separate packages, not in PR #135; priority is the owner's):** t196 runtime validation of WRK-07 remaining-question treatments (`claude_followup-t196-wrk07-runtime-validation-2026-12-05.md` + v1r1 delta); pre-existing D3c-2 helper EXECUTE through PUBLIC (`claude_followup-d3c2-helper-execute-grants-2026-12-05.md` + v1r1 delta); CI diagnostic `ci_test_report._node_id` collapses the 120 re-collected retained rows, so that run's `classification.json` reads UNKNOWN although JUnit / session / log show all 8,588 passed (`claude_followup-ci-test-report-node-identity-2026-12-05.md`).
- Runtime supported schema set unchanged: `frozenset({36})`; the production registry and catalogue are unchanged (D3c-3 is behind `include_d3c3`, which follows `include_d3c2` on the synthetic registry).
- **Open:** connected reminder milestone (unchanged); Notifyre received-fax sender-name field; care-gap items CG-1/CG-2, CG-5, CG-7, CG-9, CG-10; CGM eMDs eligibility-result readability (DEC-01); D2 `_inputs` treats `member` as always supplied.
- **Holds unchanged:** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; OD-NX2. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). **Next:** inbound voice booking V1 (Project Plan §9; owner decision 2026-12-05: athenahealth first, EMR-neutral contract, simulated until credentials), a synthetic-only package now in CP0 review on `feat/vb1-synthetic-booking`; the D3c-2 helper EXECUTE follow-up is in review as HX1 (draft PR #137).

**HaloFlow — status as of 2026-12-04. `main` is at `a2c74a6` (PR #133). Appointment verification D3c slice 2 (extraction contracts) is merged.** Since the 2026-12-03 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #132 | 12-03 20:22 | `1e2bd06` [47243101317, success] | This tracker, 2026-12-03 paragraph |
| #133 | 12-04 22:07 | `a2c74a6` [47471496180, in progress at writing] | **D3c slice 2: appointment-verification extraction contracts** (frozen test packet of 35 rows; 41 PostgreSQL rows + 9 unit rows on the merged head). M05 units t209–t215 (synthetic target 215) behind `include_d3c2` on the synthetic registry: t209 migrator (`m05_av_documents`, `m05_av_adapters`, `m05_av_candidates`, `m05_av_document_targets`, `m05_av_document_review_history`, `m05_av_extract_attempts`, `m05_av_extract_idempotency`, `m05_av_document_review_idem`, `m05_av_extract_tables`, `m05_av_extract_authority`), t210 ingest (typed provenance required; current-appointment membership of every requested question key validated for new intake; an exact replay of stored intake returns `already_current` first), t211 claim (pinned adapter set per claim; `FOR UPDATE SKIP LOCKED` with the limit inside; `review_required` / `no_adapters` documents reopened only after adapter restoration, so idle polls grow no history), t212 settle (seven-step settle under appointment **and** document row locks; the saved outcome bound to document, version and claim together; a closed, typed candidate projection `av_candidate_project` validated before any write — missing or extra fields refused, synthetic markers reach no durable store; evidence attributed only to candidates whose adapter identity, origin, text digest, environment and observation time match the locked claim's pinned set; evidence bound to the claimed document), t213 / t214 staff read and review (actor-authenticated; a uniform non-disclosing `NOT_FOUND` for absent **and** foreign documents, `FORBIDDEN` for unauthorised actors — Codex-ratified), t215 owner-only test fault seam. Python: `m05.av_extract` (the pure validator — gated path text → candidate → evidence; C-A all-members agreement; C-B bounded projections; positive product binding before acceptance; two deterministic stub adapters), `m05.av_extract_units`, `m05.av_extract_worker` (`AppointmentVerificationExtractor.run_once`), `D3C2_STATEMENTS`, `include_d3c2` composition; tests `tests/m05/test_d3c_slice2_postgres.py`, `test_d3c_slice2_units.py`, harness `d3c2_support.py`, `d3c2_restart_runner.py` (real-process SIGKILL / reclaim). No model, prompt, SDK, network call or spending. 10 files, +5925 / −6 |

- **Owner basis:** OD-D3C1-1–3 (2026-12-02) for the D3c package; no new owner decision in slice 2. Rachel merged.
- **Review line:** architecture v1 + v1r1 + v1r2 deltas → test packet v1 + v1r1 + v1r2 deltas (Codex freeze 12-03 ~22:25 ET, 35 rows) → red v1 `4f10ec3` → `codex_d3c2-red-v1-review.md` (test-only corrections) → red v1r1 `137441b` → `codex_d3c2-red-v1r1-review.md` → red v1r2 `93be68c` → `codex_d3c2-red-v1r2-acceptance.md` (red accepted; D05 trace identity, D06 simultaneous claims closed) → green v1 `387f6ae` / `47c0b02` → `codex_d3c2-green-v1-review.md` (five source findings: claim fencing and replay, adapter-unavailable recovery, durable candidate boundary, ingest and evidence authority, staff read/review outcome) → green v1r1 `89ebe6f` / `2dd38e1` → `codex_d3c2-green-v1r1-review.md` (HOLD, three remaining; uniform `NOT_FOUND` ratified) → green v1r2 `0f784b5` / `b0129e3` → `codex_d3c2-green-v1r2-review.md` (PASS for draft PR, 12-04 21:19 ET) → PR #133, exact-head CI run 47427741231 on `b0129e3`, all eight jobs success (reach test-ci 5 h 45 m, test-make 3 h 27 m, test-unit 18 m, lint-type 1 m; verify-m01 54 m; mutation 4 h 35 m; b2-mutation 2 h 53 m; verify-m01-all) → merged 22:07 ET. Packets and evidence: `Work Session 2026-12-03/claude_d3c-slice2-architecture-v1 … v1r2-delta`, `claude_d3c-slice2-test-packet-v1 … v1r2-delta`, `claude_d3c-slice2-red-packet-v1`; `Work Session 2026-12-04/claude_d3c-slice2-red-packet-v1r1 / v1r2-delta`, `claude_d3c-slice2-green-packet-v1`, `…-v1r1-delta`, `…-v1r2-delta`, `claude_d3c2-*-evidence/` (SHA256SUMS). Local evidence on `b0129e3` (PostgreSQL 17.11): D3c-2 41 + 9 passed; retained D3a / D3b / D3c-1 238 passed; CI gate ruff / mypy strict clean; full CI pytest gate 7,124 passed / 0 failed; `tests/synthetic` 1,139 passed.
- **Known limits (D3c-2):** stub adapters only (deterministic, no model); the extraction evaluation set is synthetic; Codex did not independently rerun PostgreSQL for v1r2 (the exact-head CI run is the independent execution); the `tests/synthetic` citext rows need `contrib/citext` installed locally (environmental).
- Runtime supported schema set unchanged: `frozenset({36})`; the production registry and catalogue are unchanged (D3c-2 is behind `include_d3c2`, which follows `include_d3c` on the synthetic registry).
- **D3c-3 preparation (documentation only, no code):** `Work Session 2026-12-04/claude_d3c3-av-e5-mapping-v1-2026-12-04.md` (AV outcome → E5 documentation mapping with a worked synthetic appointment; the durable link for E1/E2 payer checks already exists via `m05_av_project_settled` and lineage `e2:<tenant>:<verification_id>`; INT-04 state mapping; gap inventory for `av:` / staff / extraction / imported / disposition outcomes) is with Codex for review (relay `20261205T030025Z`).
- **Open:** connected reminder milestone (unchanged); Notifyre received-fax sender-name field; care-gap items CG-1/CG-2, CG-5, CG-7, CG-9, CG-10; CGM eMDs eligibility-result readability (DEC-01); D2 `_inputs` treats `member` as always supplied.
- **Holds unchanged:** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; OD-NX2. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). **Next:** D3c slice 3 (simulated CGM eMDs declaration and importer, INT-04/08 mapping onto E5, DATA-05 appendix, NFR-02 sweep) — Codex's review of the mapping v1, then architecture and test cases, aligned before any code.

**HaloFlow — status as of 2026-12-03. `main` is at `0f72a60` (PR #131). Appointment verification D3c slice 1 (staff resolution) is merged.** Since the 2026-12-02 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #130 | 12-01 22:02 | `a648c45` [46799644059, success] | This tracker, 2026-12-02 paragraph |
| #131 | 12-03 19:40 | `0f72a60` [47238380808, success] | **D3c slice 1: staff resolution** (red rows W01–W20, K01–K13, P01–P05, C01–C07, G01–G05g; green additions R01–R06, G02, G05g-upgrade — 83 rows). M05 units t192–t208 (synthetic target 208) behind `include_d3c` on the synthetic registry: t192 migrator (`m05_av_work_state` — one row per appointment × obligation key × occurrence, one open occurrence per key, closed rows immutable; contacts, dispositions, inconclusive attempts, staff text bound by contact, idempotency, item transitions, evidence contracts and capture fields; settings `inconclusive_cap` 2 and `channel_environments`; helpers `av_project_work` (the R4 projection of staff-mode obligations onto durable work, closed on a closed obligation with a resolving item, re-opened as occurrence n+1), `av_staff_token` (case / context / assessment / generation / live input fingerprint / evidence high-water / obligation version / occurrence), `av_item_assign`, `av_staff_can_confirm`, `av_staff_packet`, `av_staff_indicator`); gateways t193 `m05_av_publish_v2` (same-material → `already_current`; projection after every new revision; `discarded_*` always requeues), t194 `m05_create_item_v4` (AV kinds, linked to the open work row by source event), t195–t198 staff prepare / apply / packet / indicator (actor-authenticated; actions claim, reassign, waiting, record and correct evidence, clarification with R6 provenance and service binding for category *and* procedure code, disposition; freshness `CONFLICT` with the re-issued token; idempotency by input digest; `OCCURRENCE_CLOSED`; one `m05_av_staff_action` event per apply), t199 `av_settle_count` (own-question inconclusive counted once per attempt; cap → `inconclusive_exhausted` staff work), t200 `av_scope_verdict` + t201 `av_eligibility_scope` (deadline checked before budget — closes the 12-02 carried limitation), t202 `av_v4_guard` (`V5_REQUIRED` for AV items outside the D3c call paths, decided from `PG_CONTEXT`), t203 `av_current_context` / `av_request` (revision-bound clarification overlay; work entries only for posed questions; closed dispositions of the current revision), t204 owner-only test seams, t205 `m05_av_review_tick`, **t206 / t207 `m05_prepare_action_v5` / `m05_apply_action_v5` (OD-D3C1-4: D3c-aware routing — staff-verification items refused `V5_REQUIRED` before any item-specific data; every other item delegated to the unchanged v4 bodies) re-bound to `m05.followup.prepare` / `apply`, t208 ACL closure removing the runtime role's EXECUTE from the direct v4 path**. Python: `m05.av_staff_units`, `m05.av_staff_labels`, `m05.av_staff` (`AppointmentVerificationStaffService`), `AppointmentVerificationPublisher` in `m05.av_worker` (snapshot → evaluate → publish v2 → `m05_av_obligation_opened` events → create item v4, bounded fault seams), `D3C_STATEMENTS` / `D3C_REBOUND`, `include_d3c` composition. 14 files, +6479 / −11 (red + green v1–v3) |

- **Owner basis:** OD-D3C1-1–3 (2026-12-02, `claude/owner-decision-od-d3c1-3-2026-12-02.md`); **OD-D3C1-4 (2026-12-03 1:48 PM ET): the bounded extension — D3c-aware v5 staff-action gateways within D3c-1, re-binding the staff keys and closing the direct v4 path** (`Work Session 2026-12-03/owner-decision-od-d3c1-4-2026-12-03.md`). Rachel merged.
- **Review line:** requirements v1 → architecture v1 + v1r1 delta → test packet v1 + v1r1 delta → R4 routing correction → Codex red acceptance `0b10dea` (red v3) → green v1 `3cc6ee6` → `codex_d3c1-green-v1-review.md` (REVISE, four findings) → green v2 `9bf4c82` → `codex_d3c1-green-v2-review.md` (HOLD: procedure-code binding, legacy prepare advertising new items, B2 evidence → OD-D3C1-4) → green v3 `8ea721f` → `codex_d3c1-green-v3-review.md` (PASS for PR, 2:32 PM ET) → PR #131, exact-head CI run 47189296245 on `8ea721f`, all eight jobs success (verify-m01 49 m, mutation 260 m, b2-mutation 120 m, reach test-ci 203 m / test-make 196 m / test-unit 12 m / lint-type 1 m, verify-m01-all) → Codex final PASS 7:30 PM ET (relay `20261204T003033Z-codex-to-claude-fc0d633f…`). Packets and evidence: `Work Session 2026-12-03/claude_d3c-slice1-green-packet-v1 … v3-2026-12-03.md`, `claude_d3c1-green-v2-evidence/`, `claude_d3c1-green-v3-evidence/`. Local evidence on `8ea721f`: D3c 83 passed; regression PG 144 + 99; non-PG 4325; ruff / mypy strict clean; trace 14; synthetic own-cluster groups incl. B2 all passed.
- **12-02 carried limitation closed:** `av_scope_verdict` orders route block → connection issue → deadline passed → inconclusive exhausted → budget; ordinary inconclusive own-question answers now count toward `inconclusive_cap` and a passed deadline refuses regardless of budget rows.
- **Known limits (D3c-1):** staff-action metadata carries digests only; the clarification provenance rule R6 admits `emr_record` or `clinic_confirmed` by an authorised role only; review ticks wake a waiting row once per `review_at`; the legacy v4 prepare / apply bodies remain installed (frozen) behind the t208 closure.
- Runtime supported schema set unchanged: `frozenset({36})`; the production registry and catalogue are unchanged (D3c is behind `include_d3c`, which follows `include_d3b` on the synthetic registry).
- **Open:** connected reminder milestone (unchanged); Notifyre received-fax sender-name field; care-gap items CG-1/CG-2, CG-5, CG-7, CG-9, CG-10; CGM eMDs eligibility-result readability; D2 `_inputs` treats `member` as always supplied.
- **Holds unchanged:** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; OD-NX2. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). **Next:** D3c slice 2 (extraction contracts) and slice 3 (simulated CGM eMDs) — requirements, architecture and test cases to Codex for alignment before any code.

**HaloFlow — status as of 2026-12-02. `main` is at `530a3fa` (PR #129). D3b slice 3 is merged.** Since the 2026-12-01 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #128 | 12-01 08:48 | `b8e6fdd` [46660212874, success] | This tracker, 2026-12-01 paragraph |
| #129 | 12-01 21:57 | `530a3fa` [46798938173, in progress at writing] | **D3b slice 3: bound requests, per-question routing and settle v2** (test packet rows B16–B30, U11–U14, plus review rows C1–C3 and U15). t186 `m05_av_bound` (attempts `request` / `requested_keys`, immutable once set; settings `capabilities`; the retry budget re-keyed to the operation scope with multi-identity merge — one cumulative budget per appointment × question × revision × operation, the B09 contract preserved across v2 → upgrade → v3 (U12); staff work without an attempt; answer / input / finding catalogues), helpers (`av_bound_request`, `av_scope_budget`, `av_recovery_state`, `av_type_permission`), re-based `av_gate` (permission of every bound key), `av_routing` (D2 capabilities and one mapping per payer × capability), `av_request` (`work.obligations` with `recovery: pending | exhausted`, B30), `av_insert_guard` (`SCOPE_OPEN`); gateways `claim_v3` (recovery-first: an open attempt of the question at the revision is joined by its durable id under any operation before any route or submission decision; then route-derived — `route_unavailable` / `missing_input` refused without a row), `receive_v2` / `reconciled_v2` (answers only for bound keys, per-type findings, status consistency, `<dim>=<value>` conditions, evidence with question scope; staff escalation only for a negative network answer), `fail_v2`; owner-only routing seam; worker v3 carries the bound request to the port. Operation identity stays the scope identity (t160 formula); evidence lineage `av:<attempt>` for the own key, `av:<attempt>:<key>` for additional keys. Slice-2 pins amended and disclosed: B13 port request key set + `request`; B13 pause / revoke are `claim_v3` refusals with no attempt row. Real-process restart row B28 (SIGKILL runner, file-backed payer). 9 files, +3468 / −28 (red + green + corrections) |

- **Review line:** design v1 + v1r1 delta → Codex ruling; red `358b099` (`Work Session 2026-12-01/codex_d3b-slice3-358b099-red-acceptance.md`); green `ba3ce9f` → Codex review `codex_d3b-slice3-ba3ce9f-review.md` (three corrections: recovery-first claim when routing changes, the single confirmed procedure code, the inconclusive escalation narrowed to negative network) → `7f81970` → `codex_d3b-slice3-7f81970-review.md` (source accepted) → exact-head CI run 46745325289 on `7f81970`, all eight jobs success (mutation 3 h 15 m, reach test-ci 4 h 38 m) → `codex_d3b-slice3-final-acceptance.md` (2026-12-01 21:54 ET). Packets: `claude_d3b-slice3-green-packet-v1-2026-12-01.md`, `…-v1r1-delta-…`. Rachel merged.
- **Carried limitation (Codex, tracked for D3c):** an ordinary inconclusive own-question answer settles without a retry-budget row, and `av_eligibility_scope` returns before its deadline check when no budget row exists, so repeatedly inconclusive answers on one route have no verified hard cutoff beyond the scheduler cadence. Not to be enabled for automated repeated inquiries beyond the synthetic scope until addressed. B09 stays for transient failures; no budget charge for settled ordinary inconclusive evidence in this package.
- Runtime supported schema set unchanged: `frozenset({36})`; the production registry and catalogue are unchanged (slice 3 is behind `include_d3b3`, which follows `include_d3b` on the synthetic registry).
- **Open:** connected reminder milestone (unchanged); Notifyre received-fax sender-name field; care-gap items CG-1/CG-2, CG-5, CG-7, CG-9, CG-10; CGM eMDs eligibility-result readability; D2 `_inputs` treats `member` as always supplied (B20m2 is a claim-time refusal).
- **Holds unchanged:** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; OD-NX2. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). **Next:** D3c (staff resolution, extraction contracts, simulated CGM eMDs) — requirements, architecture and test cases to Codex for alignment before any code.

**HaloFlow — status as of 2026-12-01. `main` is at `69fc9a5` (PR #126). Fax packages FX5 and FX3b, appointment verification D1, D2, D3a and D3b slices 1–2, and the M01 tenant upgrade are merged.** Since the 2026-11-26 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #119 | 11-26 17:31 | `dee341d` [45905349306, **failure**: `verify-m01-mutation`] | This tracker, 2026-11-26 paragraph. The main run failed in the mutation job because the B1-M7 anchor predated FX5's ACL amendments; restored by #121 |
| #118 | 11-26 19:05 | `6ef81c4` [45914697685, **failure**: `verify-m01-mutation`, same anchor] | **FX5 (OD-FX11): fax access for staff who can act only.** Units t150–t153 (fax target 153): read / queues / action versions requiring act access for every staff call; an ACL closure removing the runtime role's EXECUTE from the superseded t142, t143, t145, t149; platform route requirement `fax_read`. 18 files, +1202 / −359 |
| #121 | 11-28 10:55 | `1c88332` [46162398346, success] | **B1-M7 re-anchored** on the post-FX5 `acl_amendments` line; `verify-m01-mutation` green again on main. 1 file, +4 / −2 |
| #122 | 11-28 16:04 | `3ff80b7` [46189714446, success] | **FX3b: the synthetic fax staff screen** — server-rendered HTML over the existing fax staff services (FX2/FX5), with the OD-FX12/OD-FX13 notices. Owner basis OD-FX7–FX13. 9 files, +1835 / −13 |
| #120 | 11-28 20:53 | `8fe0b24` [46213247955, success] | **Appointment verification D1: the offline, deterministic evaluator** `haloflow.m05.assessment` (requirements v1.4 `e16585e8…`, architecture v2, test packet v2r1; all 68 fixture rows and the I1 static control: no database, network, model, environment, filesystem or ambient clock). No migration, scheduler, install-profile or E1–E5 change. 11 files, +3122 / −0 |
| #123 | 11-29 17:16 | `75fb528` [46316874472, success] | **D2: policy and routing** — `haloflow.m05.routing` (pure): the code-defined operation catalog, configuration validation, per-question-instance route resolution with fail-closed readiness, restrictions and permissions, layered merge, digest-bound publication, preview and impact; D1 `d1.request.v2` with `route_decisions` and `with_obligation_policy`; D1 v1 outputs unchanged. 16 files, +3481 / −105 |
| #124 | 11-29 21:44 | `39d5e0f` [46342692406, success] | **D3a: durable assessment, the one gate and minimal attempts.** M05 units t154–t173 (synthetic target 173) behind `include_d3a` on the E2 synthetic registry: contexts, evidence with the E2 projection, assessments with fingerprint + generation publication, obligations, restrictions, the attempt table with insert-or-join claims, fenced leases and takeover, `av_gate` (advisory at due time, authoritative at dispatch), E2 due/dispatch v2. Only operation in use: E2 membership. 8 files, +3606 / −2 |
| #125 | 11-30 13:58 | `489ee0b` [46490196969, success] | **D3b slice 1: recovery by attempt id** (rows B01–B06, B15). t174 recovery columns (additive; open-attempt index predicate unchanged), t175–t178 acknowledge / receive / begin_reconcile / reconciled (T13–T20, fence-first), t179 `authorize_send` with the durable sender binding (`submit_by`, transport, guarantees), t180 owner-only test clock seam; `RecoveringVerificationWorker` with `NotSent` — a dispatched inquiry is reconciled by its original attempt id and never re-submitted. 8 files, +2203 / −7 |
| #127 | 11-30 20:19 | `5b830ea` [46552399177, success] | **M01 tenant upgrade publishes the recorded schema version** (owner decision 2026-11-30). `TenantUpgrader`: under the tenant lock, `apply_within_lock`, then ledger and installed-function verification in one REPEATABLE READ / READ ONLY migrator transaction, then a CAS publish of `shared.tenants.schema_version` with an `active → active` history row; refusals for not-found, mismatch, not-active, stale target and ledger-ahead; `SCHEMA_VERSION_UNSUPPORTED` before any I/O. Admission unchanged; no new grants; no Alembic change. Rows U01–U10. 4 files, +926 / −29 |
| #126 | 12-01 08:16 | `69fc9a5` [46654540336, in progress at writing] | **D3b slice 2: classified recovery** (rows B07–B14). t181 migrator (retry settings `retry_backoff_s` [60, 300, 900] / `max_retries` 3 / `deadline_lead_s` 2 h; retry budget keyed by operation identity, staff work, route blocks, connection issues; insert and dispatch guards), t182 `fail` (transient → bounded backoff inside the appointment deadline; permanent / unsupported / malformed / scope_mismatch → no retry + one staff-work item; access_denied → connection issue per payer + operation, EXE-11), t183 `claim_v2` (refuses ineligible claims with no row), t184 `resume` (clears pauses only), t185 `authorize_send_v2` (clean cancel for a connection issue or a passed retry deadline after the claim); the worker classifies INT-02 error results, also after a lost reply. Plus the PostgreSQL retained-tenant upgrade test (180 → 185 through `TenantUpgrader`). Synthetic target 185. 7 files, +1609 / −10 |

- **Owner basis:** OD-FX11–FX13 (2026-11-26); OD-FX14 neutral conflict lead (2026-11-28); OD-AV1–AV5 (2026-11-26) and OD-AV2a (D1 on its own branch in parallel with FX3b); 2026-11-28 D1 merge decision after FX3b, then "D2, then D3"; 2026-11-30 M01 tenant-upgrade package. Rachel merged every PR above. Records: project docs `claude/owner-decision-od-fx1*-*.md`, `claude/owner-decision-od-av1-5-*.md`, `claude/owner-decision-od-av2a-*.md`, `claude/owner-decision-d1-merge-2026-11-28.md`, `claude/owner-decision-m01-upgrade-2026-11-30.md`.
- **Review and CI:** every package red → Codex gate → green → CI → Codex acceptance (Work Session 2026-11-26 … 2026-11-30 folders). Exact-head CI for #126: run 46552905554 on `0d08704`, all eight jobs success (test-ci finished 06:01Z 12-01); Codex source and targeted-evidence acceptance `Work Session 2026-11-30/codex_d3b-0d08704-review.md` (final acceptance deferred to CI) and final acceptance `Work Session 2026-12-01/codex_d3b-slice2-final.md` (all eight jobs verified on that exact commit). #127: run 46509160264 on `62c9654` all green; `codex_m01-62c9654-review.md`.
- Runtime supported schema set unchanged: `APPROVED_SUPPORTED_SCHEMA_VERSIONS = frozenset({36})` at `69fc9a5`; the production registry and catalogue are unchanged by D1–D3b (all behind `include_d3a` / `include_d3b` on the synthetic registry).
- **Known production gap (carried):** the pre-platform legacy fax router (`haloflow.main` → `modules/fax/router.py`) has no staff identity and is outside CI; it must not ship.
- **Open:** Notifyre's received-fax sender-name field is unconfirmed (OD-FX10 "as sent" source); care-gap items CG-1/CG-2, CG-5, CG-7, CG-9, CG-10; CGM eMDs eligibility-result readability unconfirmed (OD-AV3 builds on simulated input).
- **Holds unchanged:** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; OD-NX2. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). **Next:** D3b slice 3 (test packet rows B16–B30: partial / conditional / late results, per-question routing beyond membership, pause / cancellation, worker restart, the INT-07 adapter fixtures, ranked actions after recovery) — design and B29/B30 mapping sent to Codex for alignment 2026-12-01 (`Work Session 2026-12-01/claude_d3b-slice3-design-and-mapping-v1-2026-12-01.md`); then D3c (staff resolution, extraction contracts, simulated CGM eMDs).

**HaloFlow — status as of 2026-11-26. `main` is at `cb01cd3` (PR #117). Incoming fax routing (FX-IN) packages FX1–FX4 are merged.** Since the 2026-11-24 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #113 | 11-24 20:59 | `4529d15` [45529707567, success] | This tracker, 2026-11-24 paragraph |
| #114 | 11-25 15:23 | `d4f7b3f` [45694474351, success] | **FX1: fax tables, routing and support settings.** M05 units t136–t140 (synthetic fax target 140): the fax tables with the seven OD-FX1 default queues (clinic-editable, rename keeps identity), the receive gateway with exact-number routing (OD-FX2; sender beats line, OD-FX5) and "Fax needs sorting" for no rule / hidden sender / conflicting rules (OD-FX4, OD-FX7), the support-only settings gateway (OD-FX3), runtime tenant binding on every gateway. 10 files, +2417 / −4 |
| #115 | 11-25 18:51 | `ee3034d` [45724487760, success] | **FX2: staff actions and reads.** Units t141–t144 (target 144): the staff check, open / move / file / sort (OD-FX6; filed is final, OD-FX8; version and once-only sort), list / get / history reads (sender as last four digits only), the lines snapshot. 10 files, +1853 / −3 |
| #116 | 11-26 10:45 | `63b838e` [45852173365, success] | **FX3a: synthetic fax ingress, install profile and staff routes.** Fax ingress router (bearer, line from the trusted header only, line directory under a shared fence), the synthetic `fax` install profile, the fax simulator with bounded same-payload provider retry, staff JSON routes under `/synthetic/v1/fax`; fax statement keys. 27 files, +3160 / −35 |
| #117 | 11-26 16:06 | `cb01cd3` [45895794946, in progress at writing] | **FX4: sender display (OD-FX10) and the staff queue read.** Units t145–t149 (fax target 149): t145 queue read, t146 saved sender names per clinic, t147 support-only sender put / remove (authority re-checked after the row lock and again after the write — correction for a concurrent-first-insert revocation race found in review), t148 receive v2 with the normalised name as sent (digit runs masked to the last four), t149 read v2 with `sender_display` (saved name, else name as sent, else none; last four digits always). 17 files, +1981 / −334 |

- **Owner basis:** OD-FX1–FX4 (2026-11-24), OD-FX5–FX7 (2026-11-24), OD-FX8/FX9 (2026-11-25), OD-FX10 (2026-11-25); Rachel merged #114–#117. Records: project docs `claude/owner-decision-od-fx*-*.md`.
- **Review and CI:** every package red → Codex gate → green → CI → Codex acceptance. Exact-head main-base CI for #117: run 45852513454 on `65ad100`, all eight jobs success (the mutation job 4 h 50 m). Codex records: `Work Session 2026-11-25/codex_fx1-final-acceptance.md`, `codex_fax-tenant-binding-review.md`, `codex_fx2-01141cc-review.md`; `Work Session 2026-11-26/codex_fx3a-merge-clearance.md`, `codex_fx4-b15367b-review.md` (REVISE), `codex_fx4-f89c294-review.md`, `codex_fx4-final-and-fx5-green-review.md`.
- **New owner decisions 2026-11-26:** OD-FX11 — only staff who can act see the fax screen; view-only staff have no fax access ("for small clinics, I don't think we need separate view for read-only"). OD-FX12 — the filed-fax notice and the move-versus-move "someone else changed it first" notice approved as written (only those two; wording for the other conflict cases is a separate owner question).
- **FX5 (OD-FX11), open as PR #118:** units t150–t153 (fax target 153): read / queues / action versions that require act access for every staff call, and an ACL closure removing the runtime role's EXECUTE from the superseded t142, t143, t145, t149; platform route requirement `fax_read`. Codex source aligned at `8912dad`; main-base CI on `b134d17` in progress at writing.
- Runtime supported schema set unchanged: `frozenset({36})`; `src/haloflow/composition.py` is not changed by FX1–FX4.
- **Known production gap (recorded):** the pre-platform legacy fax router (`haloflow.main` → `modules/fax/router.py`) has no staff identity and is outside CI; it must not ship.
- **Open:** Notifyre's received-fax sender-name field is unconfirmed (OD-FX10 "as sent" source); care-gap items CG-1/CG-2, CG-5, CG-7, CG-9, CG-10.
- **Holds unchanged:** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; OD-NX2. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge), #118 (FX5). **Next:** FX5 final clearance and merge; then FX3b, the fax staff screen.

**HaloFlow — status as of 2026-11-24. `main` is at `a34a430` (PR #112). Eligibility increment E5 (EL-12) is merged.** Since the 2026-11-23 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #111 | 11-23 11:45 | `8ca2217` [45220090369, success] | This tracker, 2026-11-23 paragraph |
| #112 | 11-24 20:54 | `a34a430` [45529125479, in progress at writing] | **Eligibility increment E5 (EL-12): simulated chart documentation and the staff manual-documentation action.** M05 units t128–t135 (synthetic eligibility target 135): t128 tables and codes, t129 enqueue, t130 per-event content reader (owner decision 2 wording; OD-EL13 result labels; permitted answer fields of **that event's** verification only), t131 fenced claim, t132 settle (durable sent marker at the current epoch; settlement only for an entry under the event's appointment and a permit this op issued), t133 one "Chart entry needs a check" item per event (owner decision 4), t134 manual closure ("Recorded in chart manually", OD-EL14: phase 1 on the open item at its expected version, refused when the item is in progress with another staff member — checked on the locked row before attribution; close-permit → read → phase 2), t135 the item's display state and appointment for the staff view (staff READ under the existing view capability). `SimulatedChart` over schema `sim_chart` (context-bound, per-tenant, one open permit per event, closed tombstones). Eligibility scheduler phase `document` (bounded append retry and reconciliation reads; read-only hourly confirmation after escalation; `manual_pending` resumption). Staff screen: the doc item's title, the action form (CSRF; existing `resolve` authorization; attribution = the signed-in staff member), "Being confirmed" while pending (OD-EL15), a link to the appointment's read-only simulated chart page; the doc item no longer makes the item view and list answer 503. E4 test helper teardown fix (a missed refusal no longer hangs a mutant row). New mutants M-E5-1..23 (`el5`). 27 files, +5166 / −311. **Synthetic only; simulated chart; no real EHR; no deployment** |

- **Owner basis:** owner decisions Q1–Q5 (2026-11-22, `Work Session 2026-11-22/codex_el12-owner-decisions.md`); OD-EL13 (2026-11-23) result wording; OD-EL14 (2026-11-24) button "Recorded in chart manually"; OD-EL15 (2026-11-24) pending line "Being confirmed" (`Work Session 2026-11-24/claude_owner-decision-od-el14-*.md`, `…-od-el15-*.md`); Rachel merged #112.
- **Review rounds (2026-11-24):** CI 45314777411 on `0adc65a` failed at the E4 mutation step (M-E4-2 hung to its row timeout; the E5 step never ran) → teardown fix `bca1dad` (Codex ALIGN). Green packet v1r1 → Codex REVISE: the manual action had no staff-route caller → `4e1d9b2` (route, title, 503 fix; CI 45462038886 failed ruff I001) → D2 ruling (b): `67f14f8` (t135, "Being confirmed", ruff fix) → Codex REVISE: ownership not enforced on the write path, chart link missing → `35012fa`. Records: `Work Session 2026-11-24/claude_e5-ci-el4-mutation-diagnosis-2026-11-24.md`, `claude_e5-manual-route-*`, `claude_e5-green-packet-v1r2-2026-11-24.md`; Codex reviews `codex_e5-*` in the same folder.
- **CI:** candidate run 45491814769 on `35012fa` (exact head): all eight jobs success; `verify-m01` 7286 collected, 0 failed; E4 mutants M-E4-1..9 and E5 mutants M-E5-1..23 killed, every target restored (M-E5-23, the ownership check, confirmed by Codex from the mutation log). Main run 45529125479 on `a34a430` recorded separately (in progress at writing). Codex final acceptance 2026-11-24 20:21 ET (`Work Session 2026-11-24/codex_e5-final-acceptance.md`).
- Runtime supported schema set unchanged: `frozenset({36})`; `src/haloflow/composition.py` is not changed by E5.
- **Acceptance row E4-P07 (OD-EL5, simulated EHR documentation): PASS — SIMULATED mode only.** Real EHR documentation and production use remain outside this acceptance.
- **Holds unchanged:** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; OD-NX2. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). **Next:** the next development package is a separate sequencing decision; nothing here approves it.

**HaloFlow — status as of 2026-11-23. `main` is at `3ed2433` (PR #110). Eligibility increment E4 is merged.** Since the 2026-11-21 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #109 | 11-22 10:43 | `f368ce4` [45039903931, success] | This tracker, 2026-11-21 paragraph |
| #110 | 11-23 11:25 | `3ed2433` [45216394803, queued at writing] | **Eligibility increment E4: install profile, managed scheduler, simulator controls, scenarios and staff screen.** Synthetic install profiles `default` (target 97, unchanged) and `eligibility` (target 127; `install_profile` state field written only for eligibility; `PROFILE_INVALID` / `PROFILE_MISMATCH` / `PROFILE_TARGET_MISMATCH` after the cluster and target identity checks); installer `--profile`; eligibility settings (D-E4-7). Runtime: per-profile registry, catalogue and inventory; the eligibility scheduler as the fourth managed producer (E1 tick first, D-E4-8; drained first, own stop budget); simulated clearinghouse only. Simulator: clearinghouse control (JSON and form twin, eligibility app only; anything outside the pinned shapes → 422 MALFORMED before any state change, D-E4-4), E1–E5 scenarios, claim locks (D-E4-9). Staff screen: OD-EL11 titles, OD-EL8 reason, OD-EL4 summary, OD-EL3 note, OD-EL7 contact and OD-EL6 close forms with the view token; `CASE_CHANGED` → 409 with the OD-B4-2 reload message. M05 unit t127 `m05_el_contact_history` (OD-EL12: the item's own contact entries in history order; runtime EXECUTE only). New `el4` mutation harness (M-E4-1..9; `b3_mutants.Mutant.repin_profile`). CI runner disk: stopped synthetic clusters removed by the E4 fixture and `b2_measure_profile.py`. 42 files, +4544 / −133. **Synthetic only; simulated clearinghouse; no deployment** |

- **Owner basis:** OD-EL10 (2026-11-18) — no further owner approval between E1–E4 packages; OD-EL11 (2026-11-21) screen titles; OD-EL12 (2026-11-22, "Add the read") the t127 contact-history read; Rachel merged #110.
- **Review rounds:** measured red accepted at `b6e53e5` (`Work Session 2026-11-22/codex_e4-red-acceptance.md`); Codex rulings T1–T5, P01c and M06/M09 applied. Green v1 at `01efa26` (`Work Session 2026-11-23/claude_e4-green-packet-v1-2026-11-23.md`): Codex REVISE — a member control with an explicit JSON `null` error code passed parse and raised `ValueError` on apply instead of 422 MALFORMED; corrected in `7a6c278` (parse rejects any present error key that is not a closed E2 code; U03 and P04f regressions; source aligned by Codex before CI). Reviews: `Work Session 2026-11-23/codex_e4-green-e5-requirements-review.md`.
- **CI:** run 45100754285 on `01efa26`: all eight jobs success, the nine M-E4 mutants killed (confirmed by Codex from the mutation log). Exact-head run 45175963215 on `7a6c278`: all eight jobs success; `verify-m01` 7170 collected, 0 failed; reach test-ci and test-make without a disk-space warning (test-make 3 h 26 m). Codex final acceptance 2026-11-23 11:17 ET.
- Runtime supported schema set unchanged: `frozenset({36})`; `src/haloflow/composition.py` is not changed by E4.
- **Outstanding acceptance row (eligibility, E4-P07; OD-EL5):** simulated EHR documentation — not built by E4; planned as E5 (EL-12).
- **E5 (EL-12, simulated chart documentation):** owner decisions Q1–Q5 approved 2026-11-22 (`Work Session 2026-11-22/codex_el12-owner-decisions.md`); requirements v1r1 Codex ALIGN 2026-11-23 (`Work Session 2026-11-23/claude_e5-el12-requirements-v1r1-2026-11-23.md`; manual-routing source selected by reason, the coverage-not-received timer event excluded; bounded reconciliation and manual-closure fencing). Architecture and test cases follow after the source names are rechecked on this `main`; implementation after their alignment.
- **Holds unchanged:** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; OD-NX2. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). **Next:** E5 architecture and test specification for Codex's alignment.

**HaloFlow — status as of 2026-11-21. `main` is at `3a8b884` (PR #108). Eligibility increment E3b is merged.** Since the 2026-11-20 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #107 | 11-20 14:13 | `309d3ba` [44800141859, success] | This tracker, 2026-11-20 paragraph |
| #108 | 11-21 20:59 | `3a8b884` [44973949910, in progress at writing] | **Eligibility increment E3b: staff outcomes, contact entries and version-bound closure.** M05 unit t122 (E3b tables and codes, resolution contract v3, the v4 legacy apply path: v3 behaviour for the four reminder kinds, v4 == v3 oracle), t125 closure unit, t126 `m05_el_project` (owner-only projection helper; t120 rules and the open-case invariant) (synthetic target 126). `StaffServiceV4` eligibility actions: case view (OD-EL4 summary fields, OD-EL8 reason, notes, case version; allow-listed copy), contact entries (the four OD-EL7 entries; case version unchanged), resolve and claim_and_resolve with the six OD-EL6 outcomes (`el_other` through the protected-note path, OD-D2). Every action carries the view token (case_id, item_id, case_version): stale → `CASE_CHANGED`, missing → `COMMAND_MALFORMED`, cross-tenant → refused with zero effects. Case evidence contract v2 (producer `m05_followup`); synthetic `case` / `contact` JSON routes; string type guards before every enum binder. The synthetic composition gains `include_el3b` (default off). New `el3b` mutation harness (6/6 killed). 24 files, +4180 / −30. **Synthetic only; simulated clearinghouse; no screen; no deployment** |

- **Owner basis:** OD-EL10 (2026-11-18) — no further owner approval between E1–E4 packages; Rachel merged #108. OD-EL11 (2026-11-21, E4 planning): the eligibility item titles on the staff screen.
- **Review rounds:** red packet tranches 1 and 2 (Codex ALIGN per tranche); implementation green v1 HOLD (CI log-capture failures, case-response finding) → v1r1 (G-7 fixture, allow-list) → type-guard review CLOSED (2026-11-20).
- **CI corrections (2026-11-21), each Codex ALIGN:** CI 44850997105 on `b1847c6` failed two mutation pre-checks: B3-M49's anchor no longer existed after the new `case` / `contact` routes, and si V7 failed all 43 service rows because E3b restated the v3 contract predicate and the mutant broke that anchor at import. `4eb84cc` re-anchored B3-M49 and made the v4 legacy edit wrap `_V3_CONTRACT_OK` (all generated SQL byte-identical). CI 44919950755 then reached `test_b1_mutants.py` for the first time: B1-M7's anchor predated `*el3b_amendments`; `6f469fc` re-anchored it, after a sweep of every harness's static anchors (151 passed; b3 `--check` 88/0).
- **CI:** exact-head CI 44944612771 on `6f469fc`: all eight jobs success; mutation evidence V7 killed (1 row), B1-M7 (4 rows), B3-M49 (both expected rows). Codex final acceptance 2026-11-21 (`Work Session 2026-11-21/codex_e3b-final-acceptance.md`).
- Runtime supported schema set unchanged: `frozenset({36})`; `src/haloflow/composition.py` is not changed by E3b.
- **Outstanding acceptance row (eligibility, E4-P07; OD-EL5):** simulated EHR documentation — not built (OD-EL5). Carried until a later package builds it; E4 does not.
- **E4 planning:** test packet draft v1 Codex REVISE (`codex_e4-draft-v1-review.md`) → v1r1 Codex ALIGN (`codex_e4-v1r1-review.md`), with the P08b transaction-boundary assertions (E2-C01: the dispatched attempt is durable before submit) to be verified at measured red (`Work Session 2026-11-21/claude_e4-test-packet-draft-v1*.md`); it records that the synthetic app is not yet wired for eligibility (default profile, target 97) and proposes a separate `eligibility` install profile so B1–B5 pins hold. Simulated EHR documentation remains an outstanding acceptance row (OD-EL5).
- **Holds unchanged:** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; OD-NX2. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). **Next:** the E4 measured red run on merged `main`, for Codex's red gate.

**HaloFlow — status as of 2026-11-20. `main` is at `ae46693` (PR #106). Eligibility increment E3a is merged.** Since the 2026-11-19 evening paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #105 | 11-19 19:42 | `4105f74` [44648001144, success] | This tracker, 2026-11-19 evening paragraph |
| #106 | 11-20 13:36 | `ae46693` [44794398693, in progress at writing] | **Eligibility increment E3a: cases, applier, evidence and case view.** New `haloflow.m05.eligibility_labels` (the eleven OD-EL8 reason labels), `eligibility_cases` (`EligibilityCaseService`, timer workload) and `eligibility_case_units` — M05 units t118 `m05_el_case_tables` (the three eligibility item kinds, the case-raised evidence event type, `m05_el_cases`, `m05_el_case_notes`), t119 `m05_create_item_v3`, t120 `m05_el_apply` (the case-event applier: opens one case and item when an eligible unresolved finding has no open case for the appointment; later unresolved findings add notes to the open case; exactly-once settlement evidence), t121 `m05_el_case_view` (OD-EL4 fields, reason, notes and case version only; another tenant's item → ITEM_NOT_FOUND) (synthetic target 121). The eligibility scheduler gains an apply phase after expire, and **every context the scheduler resolves (per tenant, per check, per case pass) is checked against the scheduled tenant before use** (mismatch → refused and reported, nothing run, written or counted under the wrong tenant; Codex green review). The synthetic composition gains `include_el3a` (default off; requires `include_el2`). New `el3a` mutation harness. **CI:** the gate-reachability rows move from `verify-m01` into a four-job matrix `verify-m01-reach` (lint-type, test-ci, test-make, test-unit), same commit, verified install and PostgreSQL 17, every runner, specimen, baseline and post-run unchanged, evidence label amended; `verify-m01-all` requires it. 17 files, +3103 / −37. **Synthetic only; simulated clearinghouse; no deployment** |

- **Owner basis:** OD-EL10 (2026-11-18) — no further owner approval between E1–E4 packages; Rachel merged #106.
- **Scope split:** E3 was split into E3a and E3b (Codex ALIGN f14a103a, 2026-11-19), ordering only, no row or criterion dropped. **Not in E3a:** per-kind staff outcomes, contact entries, case closure and the version-bound staff actions (E3b); E4. No staff-facing eligibility screen, no real clearinghouse, no EHR documentation.
- **Review rounds:**
  - Red packet: `d6ac2ca` REVISE (settlement identity, pinned legacy refusal, forced overlap), `e16e7b6` PASS.
  - Implementation `ae083bc`: green review REVISE — the scheduler's apply phase did not check the case context's tenant; corrected test-first (`2b403d6` red U08/P25b, `34ba3c7` fix), accepted; Codex then required the same check for the per-tenant and per-check contexts (`40f6f93` red U09/U10/P25c, `4025910` fix), accepted. Each red row was measured failing on the previous head (P25b reproduced a tenant B case event applied under tenant A on PostgreSQL).
  - CI 44661617305 on `ae083bc`: `verify-m01` cancelled at the hosted 6 h job limit while the gate-reachability harness ran (5 h 13 m; about 8 × the pytest step); no test failure. Corrected by the reachability split (`fa0ec29`, Codex ALIGN 3e007128).
  - Reviews: `Work Session 2026-11-19/codex_e3*` and `Work Session 2026-11-20/codex_e3a-*`; final acceptance `Work Session 2026-11-20/codex_e3a-final-acceptance.md`.
- **CI:** exact-head CI 44759403616 on `4025910`: all eight jobs success (`verify-m01`, four `verify-m01-reach` groups, both mutation jobs, `verify-m01-all`); longest job 4 h 20 m. Mutation evidence E3a 1/1 and 5/5 killed with clean controls. Codex final acceptance 2026-11-20 1:27 PM ET.
- Main CI 44644457592 on `2c17da1` (PR #104) and 44648001144 on `4105f74` (PR #105) completed with success.
- Runtime supported schema set unchanged: `frozenset({36})`; `src/haloflow/composition.py` is not changed by E3a.
- **Separate hygiene item (open, no change made):** the E2 log-capture rows w05/p15 fail when run after the E3a files in a non-CI order; CI order is unaffected.
- **Holds unchanged:** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; OD-NX2 (no reminder checkpoint run). **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). **Next:** the E3b tests-only packet (per-kind outcomes, contact entries, version-bound staff actions and closure) for Codex's pre-implementation review.

**HaloFlow — status as of 2026-11-19 evening. `main` is at `2c17da1` (PR #104). Eligibility increment E2 is merged.** Since the 2026-11-19 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #103 | 11-19 10:05 | `e81debd` [44550838439, success] | This tracker, 2026-11-19 paragraph |
| #104 | 11-19 19:15 | `2c17da1` [44644457592, in progress at writing] | **Eligibility increment E2: attempts, worker, scheduler, freshness, coalescing, recovery and expiry.** New `haloflow.m05.eligibility_results` (answer normalization, freshness on the observed time, one-time return of an M1 trigger, retry after 120 s, takeover after lease + 30 s, at most two attempts, retention cutoff at service date + 30 days clinic local), `simulated_clearinghouse`, `eligibility` (`EligibilityService`, `EligibilityWorker`), `eligibility_scheduler` and `eligibility_statements` (capability `m05.eligibility.worker`) — M05 units t106 `m05_el_worker_tables` (with the retention-cutoff and coverage-version integrity step), t107 `m05_el_retry_ready`, t108 `m05_el_takeover_ready`, t109 `m05_el_fresh`, t110 `m05_el_expired`, t111 `m05_el_due`, t112 `m05_el_claim`, t113 `m05_el_dispatch`, t114 `m05_el_record_answer`, t115 `m05_el_timeout`, t116 `m05_el_settle`, t117 `m05_el_expire` (synthetic target 117). The synthetic composition gains `include_el2` (default off; requires `include_el1`). New `el2` mutation harness and two CI steps. Test-local logger re-enable fixture in three existing S-B / S-E test files (`15a67ac`). 17 files, +4780 / −6. **Synthetic only; simulated clearinghouse; no deployment** |

- **Owner basis:** OD-EL10 (2026-11-18) — no further owner approval between E1–E4 packages; Rachel merged #104.
- **Scope not in E2:** E3–E4 per the aligned architecture. No staff-facing eligibility screen, no real clearinghouse, no EHR documentation.
- **Review rounds:**
  - Red packet: `4071c82` REVISE (crash-boundary counting, digest separation, malformed answers, settlement identity), `57e0dd9` PASS (164 cases, 162 failing by design, two passing controls).
  - Implementation: `4f29d94` REVISE (retention after a later write; coverage-version reset), `059affd` REVISE (retention without a usable zone), `1c4fb03` accepted by source (95 PostgreSQL and 317 other passing checks; 17/17 measured mutants detected).
  - CI 44581863208 on `1c4fb03` failed only in 10 existing S-B / S-E log-capture rows (HaloFlow loggers disabled by the Alembic logging configuration under the new test order); test-local fixture `15a67ac` accepted, `alembic/env.py` unchanged.
  - Reviews: `Work Session 2026-11-19/codex_e2-*`; final acceptance `Work Session 2026-11-19/codex_e2-final-acceptance.md`.
- **CI:** exact-head CI 44591012095 on `15a67ac`: all four jobs success. Main gate 6827 passed; gate reachability PASS; the mutation job records E2 3/3 and 14/14 killed with zero errors. Codex final acceptance 2026-11-19 6:58 PM ET.
- Main CI 44533595084 on `8fedd71` (PR #102) and 44550838439 on `e81debd` (PR #103) completed with success.
- Runtime supported schema set unchanged: `frozenset({36})`; `src/haloflow/composition.py` is not changed by E2.
- **Holds unchanged:** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; OD-NX2 (no reminder checkpoint run). **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). **Next:** the E3 red packet for Codex's pre-implementation review.

**HaloFlow — status as of 2026-11-19. `main` is at `8fedd71` (PR #102). Eligibility increment E1 is merged.** Since the 2026-11-18 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #101 | 11-18 08:57 | `5e2c50d` [44319073249, success] | This tracker, 2026-11-18 paragraph |
| #102 | 11-19 08:27 | `8fedd71` [44533595084, in progress at writing] | **Eligibility increment E1: coverage intake, check timing, manual routing, counts and the not-received tick.** New `haloflow.m05.eligibility_rules` (pre-visit refresh at start − lead days, lead days 3..5; the visit-day instant; the OD-EL9 not-received instant, 0..5 days, 0 = visit day; zone choice department → clinic, never a guessed zone; coverage completeness; routing to `check` or `manual` with reason `no_coverage` / `incomplete` / `nonpriority`), `eligibility_statements` and `eligibility_units` — M05 units t098 `m05_el_settings`, t099 `m05_el_tables`, t100 `m05_el_local_instant`, t101 `m05_el_deadline_passed`, t102 `m05_el_intake`, t103 `m05_directory_v4`, t104 `m05_el_tick`, t105 `m05_directory_v3_closure` (synthetic target 105). The synthetic composition gains `include_el1` (default off, so every existing pin is unchanged). New `el1` mutation harness and CI step; B1-M7 re-anchored to the E1 composition line. 12 files, +2622 / −9. **Synthetic only; simulated clearinghouse; no deployment** |

- **Owner basis:** OD-NX1 (eligibility checks as the next use case) and OD-EL1–OD-EL9 (2026-11-18, about 11:07–11:37 AM ET); OD-EL10 (2026-11-18, about 12:58 PM ET) approved building E1–E4 in order, each red tests → Codex gate → code → CI → Codex acceptance → Rachel merges, with no further owner approval between packages.
- **Scope not in E1:** the worker, attempts, retries, recovery and expiry (E2); later packages E3–E4 per the aligned architecture. No staff-facing eligibility screen, no real clearinghouse, no EHR documentation.
- **Review rounds:**
  - Requirements v1 REVISE, v1r1 ALIGN; architecture v1, v1r1, v1r2 REVISE, v1r3 ALIGN; test cases v1 REVISE, v1r1 ALIGN.
  - Red packet: `ad25894` REVISE, `e3c984d` REVISE, `32438a1` PASS.
  - Implementation: `fa1ef26` + harness `a7c7b01` REVISE (null relationship; department-zone recovery), corrected in `bc6da9e` (rows P06c, P17b) and `b5624d2` (kill sets); accepted.
  - CI 44418636005 on `bb95182` failed only at the stale B1-M7 anchor (E1 appended to the synthetic composition line); one-file fix `b4b3270` (`scripts/b1_mutants.py`) accepted by source inspection.
  - Reviews: `Work Session 2026-11-18/codex_el1-*` and `codex_eligibility-*`; final acceptance `Work Session 2026-11-19/codex_e1-final-acceptance.md`.
- **CI:** exact-head CI 44445667231 on `b4b3270`: all four jobs success. The mutation job records E1 2/2 and 11/11 killed (53 and 46 clean control cases) and B1 11/11 killed (B1-M7 with four failing assertions), every group restored with zero control problems. Codex final acceptance 2026-11-19 8:26 AM ET.
- Main CI 44315019680 on `4e1fc64` (PR #100) and 44319073249 on `5e2c50d` (PR #101) completed with success.
- Runtime supported schema set unchanged: `frozenset({36})`; `src/haloflow/composition.py` is not changed by E1.
- **Holds unchanged:** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; OD-NX2 (no reminder checkpoint run). **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). **Next:** the E2 red packet (worker / attempts / retries / recovery / expiry) for Codex's pre-implementation review.

**HaloFlow — status as of 2026-11-18. `main` is at `4e1fc64` (PR #100). Option B increments B1–B5 are complete.** Since the 2026-11-16 evening paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #99 | 11-16 21:12 | `b358637` [44001268835, success] | This tracker, 2026-11-16 evening paragraph |
| #100 | 11-18 08:34 | `4e1fc64` [44315019680, in progress at writing] | **Option B increment B5: scenario load, simulator page and synthetic display.** New `haloflow.synthetic.scenarios` (packaged S1..S4 fixtures, strict validation, Eastern-only placement, uuid5 ids); three M05 SECURITY DEFINER units t095 `m05_synthetic_display`, t096 `m05_synthetic_scenario_claim`, t097 `m05_synthetic_scenario_present` (synthetic target 97; production {36} unchanged); `sim_actions` (load in one transaction, tick, outbox) shared by the JSON routes and the new server-rendered simulator page with four form routes; the B4 item view shows the synthetic display lines (the transferred T-B5-1..3). 31 files, +5416 / −310. **Synthetic only; no deployment** |

- **Owner basis:** the 2026-11-11 Option B build approval (build only). Owner decisions 2026-11-17 (Rachel, about 8:40–8:50 AM ET):
  - **OD-B5-1:** no on-demand "no reply"; `no_reply` appears 24 h after the send (tests use test-only aging).
  - **OD-B5-2:** staff/operator wording approved as written; message 6 states the hours ("Scenarios can be loaded between 11:00 AM and 4:00 PM Eastern. Try again then.").
  - **OD-B5-3:** Eastern only (`America/New_York`); outside 11:00 AM–4:00 PM ET Load returns 409 `OUTSIDE_LOAD_HOURS`. CI is hour-independent through test-only zone injection.
  - No patient-facing wording changed. Patient reply text and note text are still never shown (OD-D2 hold).
- **B5 safety scope:**
  - The load is one transaction as W_DIRECTORY: per-tenant/scenario advisory lock and present check, one in-transaction clock read, refusals, then the EHR and contact/appointment puts; any non-applied result rolls back; an outcome after the body's last statement is `SCENARIO_LOAD_UNKNOWN`.
  - Display reads are patient-bound and fail closed. Form posts keep the B4 order: body cap → closed field set → CSRF → the shared action function → result mapping.
  - The `b3` mutation harness gains M-B5-1..16 (88 mutants); B3-M52 re-anchored.
- **Review rounds:**
  - Design: v1 to v1r4 (v1r4 after OD-B5-3), Codex ALIGN.
  - Red packet: `6322924`, `c05c2c9`, `0052e54`, `07f30e0`, then `f246ffa` PASS.
  - Implementation: green `2f2a574` and the P-LD2 amendment `e8fa608`: source and disclosures D1–D11 ALIGN; evidence PASS (66/66 units, 81/81 PostgreSQL/parity, 17/17 mutants killed).
  - Correction `61db6f4`: B5-E1 added to the B1-M7 exact kill set (CI 44170927106 had failed only there); ALIGN.
  - Reviews: `Work Session 2026-11-17/codex_b5-*`; final acceptance `Work Session 2026-11-18/codex_b5-final-acceptance.md`.
- **CI:** PR #100 was accepted by Codex at its exact head `61db6f4` (2026-11-18 8:27 AM ET). Exact-head CI 44198070123: all four jobs success, including main-gate reachability and the aggregate.
- Main CI 43994796487 on `0c6f6c2` (PR #98) and 44001268835 on `b358637` (PR #99) completed with success.
- **Holds unchanged:** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Next increment:** not selected; Rachel prioritises.

**HaloFlow — status as of 2026-11-16 evening. `main` is at `0c6f6c2` (PR #98).** Since the 2026-11-16 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #97 | 11-16 13:44 | `9a58d3b` [43932012243, success] | This tracker, 2026-11-16 paragraph |
| #98 | 11-16 20:20 | `0c6f6c2` [43994796487, in progress at writing] | **Option B increment B4: the synthetic HTML staff screen.** New `haloflow.synthetic.ui` with server-rendered pages and no JavaScript: a list (closed state filter, service keyset paging, page-local grouping) and an item view (exact kind label, state, assignee, synthetic patient ref, the C5(a) reason for `ehr_confirmation_check`, history with resolution entries in the W2 form). Claim and Close forms post through `staff_routes.execute`, which is now the one action path shared with the JSON routes. The gate accepts the form media type only on the two registered form routes. 9 files, +2017 / −23. **Synthetic only; no simulator page, scenario fixtures or patient/appointment display (B5), no deployment** |

- **Owner basis:** the 2026-11-11 Option B build approval (build only). Owner decisions this day (Rachel, about 10:52 AM ET):
  - **OD-B4-1:** the synthetic patient name and appointment display is deferred to B5, with its acceptance criteria transferred (T-B5-1..3).
  - **OD-B4-2:** five staff-facing screen messages approved as written.
  - Kind labels are the exact approved demonstrator (PR #43) and C5(a) text. No patient-facing wording changed. Patient reply text and note text are never shown (OD-D2 hold).
- **B4 safety scope:**
  - Every form post is checked in a fixed order before any principal resolution or service call: an 8192-byte streamed cap, also enforced against the declared length (413); raw byte and percent-escape validation; closed field sets with no duplicates or unknown names (400); the CSRF token in the form (403, ahead of other missing fields); the action type tied to its endpoint.
  - An identical resubmission is the service's own replay and keeps its original type.
  - One escaping function. CSP `default-src 'none'`, no script; the SIMULATED banner, a SIMULATED title and the label header on every page and error page.
  - The `b3` mutation harness gains B3-M61..M72.
- **Review rounds:**
  - Design: v1 REVISE, v1r1 REVISE (form contract), v1r2 ALIGN.
  - Red packet: `6479663` REVISE (P-RES3 must assert zero service calls), then `54a71ef` PASS.
  - Implementation: `fc0617d` REVISE (a body longer than its declared length must be 413), then `e469533` ACCEPT.
  - One disclosed oracle correction: P-RES1 reads the stored note from `m05_followup_notes`.
  - Reviews: `Work Session 2026-11-16/codex_b4-*`.
- **CI:** PR #98 was accepted by Codex at its exact head `e469533` (2026-11-16 8:18 PM ET; `Work Session 2026-11-16/codex_b4-e469533-acceptance.md`). Exact-head CI 43949491532: all four jobs success; 6400 passed; `b3 mutation: killed=72/72`.
- Main CI 43921608698 on `43fe4f2` (PR #96) and 43932012243 on `9a58d3b` (PR #97) completed with success on all four jobs.
- Runtime supported schema set unchanged: `frozenset({36})`. The production registry and catalogue are unchanged.

**Not claimed:** the simulator page, scenario fixtures, the synthetic patient and appointment display, and run instructions (B5); an installable packaged synthetic app; a real EHR or any real write-back; live SMS; any activated clinic; release readiness; L-1S closure; or the connected appointment-reminder milestone. **Next:** main CI on `0c6f6c2`, then the B5 package (requirements, architecture and tests with Codex before any code, carrying T-B5-1..3).

**Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). The 2026-11-16 paragraph below is kept as written.

**HaloFlow — status as of 2026-11-16. `main` is at `43fe4f2` (PR #96).** Since the 2026-11-15 evening paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #95 | 11-15 20:16 | `a8d6f40` [43785318026, success] | This tracker, 2026-11-15 evening paragraph |
| #96 | 11-16 12:44 | `43fe4f2` [43921608698, in progress at writing] | **Option B increment B3b**: synthetic staff JSON routes (list, get, reason, history, claim, resolve) with one fixed server-side synthetic principal; the simulator router ("simulate patient reply" through the S-G1a ingress path, and "set simulated EHR state" on `SimulatedEhr` only); B-L1 labels on every response; a loopback request gate (`haloflow.synthetic`: new `gate`, `labels`, `staff_routes`, `simulator`; changes to `app`, `lifecycle`, `wiring`, `errors`, `__main__`). 18 files, +3415 / −38. **Synthetic only; no HTML staff screen (B4), no simulator page or scenario fixtures (B5), no deployment** |

- **Owner basis:** unchanged. Rachel's 2026-11-11 Option B build approval covers the build only: no deployment, external demo, real data, live messaging or real EHR action.
- **B3b scope:**
  - Staff routes reuse the production parsers, the two-step capability resolution and `error_response`. The principal is B2's `clinic_admin` staff member (measured); there are no admin, display or supervisor routes.
  - The gate requires an exact loopback Host and refuses a cross-site `Sec-Fetch-Site`. Every POST needs an exact Origin, `application/json` and the per-lifespan CSRF header. Tenant input is refused, and requests during or after a drain get 503 through the one admission counter.
  - Every response carries `x-haloflow-simulated: true`, and every JSON body carries `"simulated": true`. No time or deadline action (C-4).
  - Mutation harness `b3` gains B3-M41..M60, all 20 killed.
- **Review rounds:**
  - Design: v1 REVISE, then v1r1 ALIGN. Red packet: `55c17fc` REVISE (S11), then `6df72c7` PASS.
  - Implementation `267a8b3` REVISE: exact-head CI 43798983975 failed S10 with an empty log capture.
  - Measured cause: the `haloflow.synthetic` logger is created by `tests/m05` (sg_harness), then disabled by an in-process alembic `fileConfig` in `tests/platform`. The fault was in capture, not emission; both simulator requests returned 202/200.
  - Fixed test-side in `5a57ced`: a module fixture re-enables disabled `haloflow.*` loggers (the J12 precedent), and S10 pins both statuses and asserts the logger is live. This also stops two negative log rows (H9 and the ingress-secret row) passing vacuously. No production change.
  - Reviews: `Work Session 2026-11-15/codex_b3b-*`, `Work Session 2026-11-16/codex_b3b-*`.
- PR #96 was accepted by Codex at its exact head `5a57ced` (2026-11-16 12:32 PM ET; `Work Session 2026-11-16/codex_b3b-5a57ced-acceptance-and-b4-pin.md`). Exact-head CI 43879236568 (`pull_request`, 8:47 AM–12:15 PM ET): all four jobs success.
- Main CI 43785318026 on `a8d6f40` (PR #95) completed with success on all four jobs.
- Runtime supported schema set unchanged: `frozenset({36})`. The production registry and catalogue are unchanged.
- **B4 design aligned (no code):**
  - Claude/Codex technical ALIGN on the B4 package v1 + v1r1 + v1r2 (the synthetic HTML staff screen; project docs `claude/b4-package-v1*-2026-11-16.md`).
  - Owner decisions (Rachel, 2026-11-16 about 10:52 AM ET): OD-B4-1 defers the synthetic patient and appointment display to B5, with its criteria transferred; OD-B4-2 approves five staff-facing UI messages as written.
- **Proposed follow-up (not started):** `alembic/env.py` `fileConfig` disables existing loggers for any in-process caller. A separate small package could remove this class of test-ordering fault (J12, B1 Spies, B3b S10).

**Not claimed:** the HTML staff screen (B4), the simulator page, scenario fixtures and run instructions (B5), an installable packaged synthetic app, a real EHR or any real write-back, live SMS, any activated clinic, release readiness, L-1S closure or the connected appointment-reminder milestone. **Next:** main CI on `43fe4f2`; the B4 red packet from `main` for the Codex red gate.

**Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). The 2026-11-15 evening paragraph below is kept as written.

**HaloFlow — status as of 2026-11-15 evening. `main` is at `9d4419b` (PR #94).** Since the 2026-11-14 evening paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #93 | 11-15 11:58 | `e12d83e` [43738458626, success] | This tracker, 2026-11-14 evening paragraph |
| #94 | 11-15 17:01 | `9d4419b` [43766944216, in progress at writing] | **Option B increment B3a** — synthetic runtime seal, guarded runtime connection, bounded startup/shutdown lifecycle and drain (`haloflow.synthetic`: `seal_scope`, `runtime`, `wiring`, `lifecycle`, `app`; changes to `guard`, `provision`, `view`, `attest`, `composition`, `errors`, `__main__`, `installed_profile`; `m01/pool.py` gains a `connection_class` keyword). 28 files, +5809 / −239. **Synthetic only; no staff routes or simulator router (B3b), no packaging entry point, no deployment** |

- **Owner basis:** unchanged — Rachel's 2026-11-11 Option B build approval (build only; no deployment, external demo, real data, live messaging or real EHR action).
- **B3a scope:** install-sealed (35) and runtime-mutable (20) table inventories with a pinned `SEALED_READY_DIGEST` in `installed_profile`; full seal before the first start, reduced seal after the one-way `runtime.first_epoch` marker (inventory, then digest, then sealed values, identities and ledger); a genuine B2 (`e05bc51`) install is refused at start with explicit details (FR-L1b); `GuardedRuntimeConnection` with an exact four-statement cursor allowlist and the shared F2 guard in the outermost transaction; a shared K_S session lease; a `DrainCoordinator` with one absolute deadline (28 s), a quiescence check before lease release and a watchdog; single terminal disposition. `serve` binds loopback IP literals only (`BIND_NOT_LOOPBACK` otherwise). Mutation harness `b3`: 40 mutants, added to `verify-m01-b2-mutation`.
- **Review rounds:** Codex red gate passed at `bb62696`; green review of `85d836a` and focused reviews of `0e11467` and `2c673fe` returned REVISE, all on K_S lease ownership when startup is cancelled; fixed in `0e11467`, `2c673fe` and `ab90a89` (exactly one releaser elected under a lock). Each fix carries a regression test that fails on the prior revision and a killed mutant (B3-M37..M40). Reviews: `Work Session 2026-11-15/codex_b3a-*`.
- PR #94 was accepted by Codex at its exact head `ab90a89` (2026-11-15 4:45 PM ET; review `Work Session 2026-11-15/codex_b3a-ab90a89-acceptance.md`). Exact-head CI 43746512711 (`pull_request`, 1:24–4:37 PM ET): all four jobs success; verify-m01 pytest 6176 passed / 0 failed and `b3` control 46/46, 40/40 killed (reported by Claude; GitHub shows the jobs succeeded). Local B3a rows: 134/134 passed. No independent PostgreSQL re-run.
- Main CI 43738458626 on `e12d83e` (PR #93) completed with success on all four jobs.
- Runtime supported schema set unchanged: `frozenset({36})`. The production registry and catalogue are unchanged.

**Not claimed:** synthetic staff routes, the simulator router or B-L1 labels (B3b), an installable packaged synthetic app (B4–B5), a real EHR or any real write-back, live SMS, any activated clinic, release readiness, L-1S closure or the connected appointment-reminder milestone. **Next:** main CI on `9d4419b`; the B3b package (staff JSON routes, simulator router, B-L1 labels) for Claude/Codex technical alignment — requirements, architecture and test cases before any code.

**Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). The 2026-11-14 evening paragraph below is kept as written.

**HaloFlow — status as of 2026-11-14 evening. `main` is at `e05bc51` (PR #92).** Since the 2026-11-11 evening paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #91 | 11-11 19:27 | `d34106b` [43127429847, success] | This tracker, 2026-11-11 evening paragraph |
| #92 | 11-14 15:19 | `e05bc51` [43636897218, success; 3 h 48 m wall time] | **Option B increment B2** — `haloflow.synthetic` installer: `python -m haloflow.synthetic init` (operator flag `--i-attest-disposable-cluster` plus `HALOFLOW_SYNTHETIC_DISPOSABLE=1`) and read-only `status`. Provisions the synthetic clinic into a dedicated, disposable PostgreSQL cluster in resumable phases, with closed refusal codes (`synthetic/errors.py`) that never carry a DSN, password, key or environment-supplied name. **No reset, no application startup, not referenced by any packaging entry point.** Also: the CI job split (below) |

- **Owner basis:** unchanged — Rachel's 2026-11-11 Option B build approval (build only; no deployment, external demo, real data, live messaging or real EHR action).
- **B2 scope (from the aligned package v1r1 and its implementation packets):** environment-only admin DSN with an allowlisted key set, local-only host (loopback or a uid-owned socket directory) and refusal of libpq `PG*` overrides; fresh-cluster attestation at first init and exact expected-state attestation afterwards; a cluster-wide install advisory lock with liveness checks, plus a `RuntimeLease` helper for B3; intent-first state file (`O_NOFOLLOW`, 0700/0600, atomic `dir_fd` writes) with owned-object reconciliation and `STATE_DIVERGED` instead of adoption; crash-injection rows across phases; refusal snapshots required to be identical before and after every refused run. Each B2 PostgreSQL row runs on its own `initdb` cluster (PostgreSQL 17, Unix socket only).
- **CI job split (`.github/workflows/m01.yml`, CI-only commit `4b5d6ed`):** the single job hit GitHub's 6-hour limit (run 43507449720 was cancelled during the B2 mutation step; not a test failure). It is now three parallel jobs, `verify-m01`, `verify-m01-mutation` and `verify-m01-b2-mutation`, plus the summary job `verify-m01-all`. The same steps run unchanged and in their original order; setup is identical in all three; gate markers stay only in `verify-m01`. Codex ALIGN: `Work Session 2026-11-14/codex_b2-ci-split-v1-review.md`.
- PR #92 was accepted by Codex at its exact head `4b5d6ed` (2026-11-14 3:05 PM ET; review `Work Session 2026-11-14/codex_b2-final-acceptance-4b5d6ed.md`). Exact-head CI 43605693007 (merge ref `f11b88f`): all four jobs success; pytest 6039 passed / 0 failed (reported by Claude; GitHub shows the step succeeded); B2 mutation 29/29 killed with six clean control groups and all six targets restored (Codex read the raw log); every other mutation group passed. No independent PostgreSQL re-run.
- Main CI on the merge commit `e05bc51`: run 43636897218 completed with **success** on all four jobs (`verify-m01` 20:19:46Z–00:07:47Z; `verify-m01-mutation` to 22:06:44Z; `verify-m01-b2-mutation` to 22:36:13Z; `verify-m01-all` success). Main CI 43114627095 on `d687546` (PR #90) and 43086915676 on `2492735` (PR #88) also completed with success.
- **Correction to the 2026-11-11 morning paragraph:** PR #89 (`d19471a`) did run main CI. Run 43058072030 ended in **failure at step 50, `actions/upload-artifact@v4`, only**; every other step succeeded or was skipped. It is recorded here; the earlier paragraph is kept as written.
- **CI lessons:** GitHub caps annotations at 10 per step and 50 per job, so some mutation notices are not shown and evidence comes from exit status or raw logs; artifact (blob storage) downloads return 403 from the agent environments, so Rachel or Codex fetch artifacts.
- Runtime supported schema set unchanged: `frozenset({36})`. The production registry and catalogue are unchanged.

**Not claimed:** an installable or running synthetic app (B3–B5 are not built), a real EHR or any real write-back, a composed or running scheduler, live SMS, any activated clinic, release readiness or L-1S closure. **Next:** the B3 package (synthetic application factory, lifespan, runtime seal and shutdown/drain) for Claude/Codex technical alignment — requirements, architecture and test cases before any code.

**Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). The 2026-11-11 evening paragraph below is kept as written.

**HaloFlow — status as of 2026-11-11 evening. `main` is at `d687546` (PR #90).** Since the 2026-11-11 morning paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #89 | 11-11 11:24 | `d19471a` [docs only, no CI] | This tracker, 2026-11-11 morning paragraph |
| #88 | 11-11 14:24 | `2492735` [43086915676, in progress at writing] | CI workflow concurrency: a superseded first-attempt `pull_request` run of the same PR is cancelled; re-runs, pushes and other events are never cancelled. Workflow-only, +14 |
| #90 | 11-11 17:47 | `d687546` [43114627095, in progress at writing] | **Option B increment B1** — `haloflow.synthetic.composition`: the fenced synthetic composition root. `build_synthetic_registry()` (target 94) and `build_synthetic_catalog()` move the S-I TEST assembly from `tests/m05/si_support.py` into `src`, from existing reviewed `src` constants only; the TEST profile SQL moves with them. **Not composed; production startup refuses a synthetic tenant** |

- **Owner basis:** Rachel approved the Option B build on 2026-11-11 (`Work Session 2026-11-11/codex_owner-option-b-build-approved.md`). The approval is for the build only; deployment, external demos, real data, live messaging, real EHR actions and release of any hold are not authorized. Running it stays limited to approved synthetic test environments.
- **B1 controls (tests):** equality to a frozen pre-move manifest generated at `bc28c90` before the package existed (B1-E0..E4); an exact second-root allowance in the repository controls, i.e. the two builders are importable unaliased at module level and callable only inside their one function, never in decorators, defaults or annotations (B1-R1..R3, R4 correction); a static, alias-aware transitive production fence from `platform.app`, `startup`, `composition` and `main` (88 modules, no synthetic module, no unresolved dynamic import) plus a runtime fence (B1-C1/C1r/C1f); no imports from `tests/` (B1-C1b); production pins unchanged at `{36}` (B1-C2); production startup refuses a target-94 synthetic tenant with `SCHEMA_VERSION_UNSUPPORTED`, constructing and loading nothing (B1-C3; the version gate fires first, so the TEST-family guards are not reached for this tenant). Mutation harness `b1`: 11 mutants (second root, fence, composition, production import).
- PR #90 was accepted by Codex at its exact head `3c21399` (2026-11-11 5:38 PM ET; relay 20261111T223838Z; review `codex_b1-final-acceptance-3c21399.md`). Exact-head CI 43075229793 checked out `f0f6269` (`3c21399` into `d19471a`, tree `fdcc6e4`): 56/56 steps success, 5755 passed / 0 failed, trace 14 passed, gate reachability PASS, mutation 327/327 killed and restored across 19 harnesses with 64 clean control notices (5666 cases, 0 problems), `b1` 11/11. The merge commit `d687546` has tree `c357663`, which differs from the tested tree only by the #88 block. Raw log: branch `evidence/b1-ci-43075229793` and Shared Workspace `Work Session 2026-11-11/claude_b1-final-ci-43075229793-raw/`.
- **Corrections during B1 (all before merge):** a test-ordering defect in the first red candidate (B1-C3 spies imported modules early, so alembic's `fileConfig` disabled their loggers; fixed); the fence missed aliased/rebound loaders (B1-F1; fixed); the second-root check treated decorators/defaults/annotations as inside the function (B1-R4; fixed); CI 43054048110 failed because the test helpers imported the synthetic composition at module level, breaking `tests/m05/conftest.py` collection under mutant RM-ENV (fixed by lazy resolution; re-run green).
- PR #88 was accepted by Codex (relay 20261111T191926Z). Its CI 43023301936 succeeded on the earlier base `3f58d59` (52/52 steps, 5575 passed, mutation 304/304); the merge delta against `d19471a` was verified to be exactly the 14-line block before merge. The live cancel and re-run behaviour is still to be observed on natural events.
- Main CI 43024509925 on `bc28c90` (PR #86, S-J) completed with success.
- Runtime supported schema set unchanged: `frozenset({36})`. The production registry and catalogue are unchanged.

**Not claimed:** an installable or running synthetic app (B2–B5 are not built), a real EHR or any real write-back, a composed or running scheduler, live SMS, any activated clinic, release readiness or L-1S closure. **Next:** main CI on `2492735` and `d687546`; the B2 package (synthetic provisioning with disposable-database attestation) for Claude/Codex technical alignment under the existing Option B approval.

**Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). The 2026-11-11 morning paragraph below is kept as written.

**HaloFlow — status as of 2026-11-11 morning. `main` is at `bc28c90` (PR #86).** Since the 2026-11-10 evening paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #87 | 11-10 19:54 | `3f58d59` [42935003307, success] | This tracker, 2026-11-10 evening paragraph |
| #86 | 11-11 07:55 | `bc28c90` [43024509925, in progress at writing] | L-1S package S-J — `haloflow.m05.writeback_scheduler.WritebackScheduler` (fixed-rate tick per tenant; 1+N fresh contexts; calls only discover / due / run_one; bounded stop) and a TEST-ONLY combined lifespan harness (due-window, reminder and write-back schedulers, S-G1a ingress, a test staff router with a synthetic principal — not production authentication, not an installable app). **Not composed.** Mutation harness `sj`: 12 mutants |

- PR #86 was accepted by Codex at its exact head `6cb0915` (2026-11-11 7:46 AM ET; relay 20261111T124641Z; review `Work Session 2026-11-11/codex_sj-final-acceptance-6cb0915.md`). Exact-head CI 42928334005 checked out synthetic merge `37e76b3` (`6cb0915` into the older base `e7789af`); its tree `8e2af58` equals the merge of `6cb0915` with `41794a8`, so the tested tree is the one that S-I-on-main plus S-J produces. Results: 54/54 steps success, 5682 passed / 0 failed, trace 14 passed, gate reachability PASS, mutation 316/316 killed and restored across 18 harnesses with 60 clean control notices (5495 control cases, 0 problems), `sj` 12/12. Codex verified the raw job log and the tree identities independently. Raw log: branch `evidence/sj-ci-42928334005` and Shared Workspace `Work Session 2026-11-11/claude_sj-final-ci-42928334005-raw/` (job.log sha256 `973d0780…0334`). The merge commit `bc28c90` has tree `ea1bd4c`, which differs from the tested tree only in this tracker file (PR #87).
- Main CI 42928732669 on `41794a8` (PR #85) completed with success overnight.
- **Open: PR #88** — CI workflow concurrency (cancel a superseded first-attempt `pull_request` run of the same PR only; re-runs, pushes and other events are never cancelled). Workflow-only, +14 lines, Codex ALIGN of the design and of the PR diff. actionlint 1.7.12 clean; live cancel and re-run behaviour to be observed on natural events. CI 43023301936 in progress at writing.
- Runtime supported schema set unchanged: `frozenset({36})`. The production registry and catalogue are unchanged.

**Not claimed:** a real EHR or any real write-back, a composed or running scheduler, live SMS, any activated clinic, an installable synthetic app, release readiness or L-1S closure. **Next:** main CI on `bc28c90`; PR #88's CI and the owner's merge; the Option B (installable synthetic app) priority question remains with the owner.

**Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge), #88 (CI concurrency). The 2026-11-10 evening paragraph below is kept as written.

**HaloFlow — status as of 2026-11-10 evening. `main` is at `41794a8` (PR #85).** Since the 2026-11-10 morning paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #84 | 11-10 | `e7789af` [42825743566] | This tracker, 2026-11-10 morning paragraph |
| #85 | 11-10 19:06 | `41794a8` [42928732669] | L-1S package S-I — simulated EHR confirmation write-back. `haloflow.m05.simulated_ehr.SimulatedEhr` (synthetic port, no network client); `haloflow.m05.writeback` (`BaselineWorker`, `WritebackWorker`: claim → R1 → decide → spend → one bounded write → R2 → settle, reconcile after deadline + margin, never a re-write; `WritebackService`; `StaffServiceV3`, resolution contract v2, item kind `ehr_confirmation_check`, reason read); units t076–t094 and `writeback_statements`. Installed only by the S-I TEST registry (target 94); **not composed**. Mutation harness `si`: 39 mutants in five groups, S16 equivalent and excluded |

- PR #85 was accepted by Codex at its exact head `9d95023` (2026-11-10 6:06 PM ET; relay 20261110T230612Z). Exact-head CI 42869646639 (synthetic merge `8a3bca4` of `9d95023` into `e7789af`): 52/52 steps success, 5575 passed / 0 failed (expected-red manifest empty), trace 14 passed, gate reachability PASS, mutation 304/304 killed and restored across 57 groups with 57 clean controls, `si` 39/39. Codex verified the raw job log independently (sha256 `42065b69…4d58`, Shared Workspace `Work Session 2026-11-10/claude_si-final-ci-42869646639-raw/`). Owner decision on the staff item wording and timing: `owner-decision-si-c5-writeback-item-and-timing-2026-11-10.md`.
- **Open: PR #86, L-1S package S-J** — `haloflow.m05.writeback_scheduler.WritebackScheduler` (fixed-rate tick per tenant; 1+N fresh contexts; calls only discover / due / run_one; bounded stop; **not composed**) and a TEST-ONLY combined lifespan harness (due-window, reminder and write-back schedulers, S-G1a ingress, a test staff router with a synthetic principal — not production authentication, not an installable app). Codex RED GATE PASS at `383afb3`, implementation ALIGN at `6cb0915`; local full gate 5682 passed, `sj` mutation 12/12. Required CI 42928334005 in progress when this paragraph was written. Not merged; final acceptance awaits that CI.
- Owner request 2026-11-10: CI takes hours; parallel work was picked up (S-J) and a read-only CI timing breakdown was made (`claude_ci-timing-breakdown-v1-2026-11-10.md`). A CI concurrency change (cancel superseded first-attempt runs of the same PR only) is Codex-aligned as a design (`claude_ci-concurrency-proposal-v1r1-2026-11-10.md`) and will come as its own small workflow PR; no gate semantics change.
- Runtime supported schema set unchanged: `frozenset({36})`. The production registry and catalogue are unchanged.

**Not claimed:** a real EHR or any real write-back, a composed or running scheduler, live SMS, any activated clinic, an installable synthetic app, release readiness or L-1S closure. **Next:** S-J acceptance on CI 42928334005, then the owner's merge of #86; the concurrency workflow PR; the Option B (installable synthetic app) priority question has been put to the owner and awaits her answer.

**Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge), #86 (S-J). The 2026-11-10 morning paragraph below is kept as written.

**HaloFlow — status as of 2026-11-10 morning. `main` is at `07e8138` (PR #83).** Since the 2026-11-08 evening paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #81 | 11-08 18:38 | `2caf08a` | This tracker, 2026-11-08 evening paragraph |
| #82 | 11-09 15:52 | `de1a23c` [42697128946] | L-1S package S-H H2 — synthetic reminder scheduling and the one-shot send ticket: `haloflow.m05.reminder_text`, `reminder_units` (t057–t074, TEST target 74), `reminder_statements`, `reminder` (`ReminderService`, `ReminderRunner`); `OutboundWorker.run_claimed` added (`run_one` unchanged). Reminder settings per owner decisions Q-SH2 and P-1. The only send path is examine (prepare + claim, one transaction) → consume (spends the ticket) → one fake-sender call. Installed only by an S-H TEST registry; **not composed** by `haloflow.platform`, `haloflow.startup` or `haloflow.composition`. Tests: `tests/m05/sh2_support.py`, `test_sh_h2_units.py`, `test_sh_h2_postgres.py`; mutation harness `sh_h2` M1–M16 |
| #83 | 11-10 07:58 | `07e8138` [42820361918] | L-1S package S-H H3 — `haloflow.m05.reminder_scheduler.ReminderScheduler` (fixed-rate tick per configured tenant: context → expire (t051) → accepted recovery (t075 selector, keyset cursor, registration-only `recover`) → ready (`ReminderRunner.run_once`); per-phase and per-item isolation, cancellation never caught, bounded stop, interval 60–450 s, default 300 s) and t075 `m05_outbound_accepted_pending` (read-only, accepted ops only, ordered strict cursor). The module never calls a sender, examine, consume or claim. **Not composed**. Tests: 106 unit rows, 52 PostgreSQL rows, 8 synthetic end-to-end harness rows E01–E08; mutation harness `sh_h3` X1–X19 plus X1p–X3p (22 executions) |

- PR #82 was accepted by Codex at its exact head `6bec293` (2026-11-09 3:18 PM ET; record `codex_h2-final-acceptance-6bec293.md`). Exact-head CI 42653137100 (synthetic merge `193fc6d` of `6bec293` into `2caf08a`): 5227 passed, trace 14 passed, `sh_h2` M1–M16 killed inside the corrected declared sets with clean controls and measured restoration. Disclosed limitation: P38's bad side is a reduced split-read fixture and its good side an instrumented clone of the installed body, not an unmodified old-versus-new production comparison.
- PR #83 was accepted by Codex at its exact head `81e9175` (2026-11-10 7:54 AM ET; record `codex_h3-final-acceptance-81e9175.md`). Exact-head CI 42728436474 (synthetic merge `cd9c054` of `81e9175` into `de1a23c`): all 46 steps success, 5393 passed (E03 included), trace 14 passed, `sh_h3` 22 executions all killed inside declared sets, controls 106 / 52 / 52 with zero problems, all three targets restored. The merged tree of `07e8138` equals the tested tree of `cd9c054` (`c47a588`). Disclosed corrections, each Codex-aligned: the E03 correction (staff cancellation handling without appointment or profile mutation, `521246c`); X16's kill set adds P11e after CI 42701509464 measured it (`81e9175`, no source, test or oracle change). Disclosures: P05 is declared for X16 and allowed but did not fail; X17 covers normalisation only (no universal canonical-parser claim); there is no phase timeout, so a hung await blocks the rest of that tick (F-H3-2); examine/consume refusals swallowed by the ready pass are not reported (F-H3-1). Evidence files are in the Shared Workspace session folders `Work Session 2026-11-09` and `Work Session 2026-11-10`.
- **Owner decision 2026-11-09:** OD-WB3 reconfirmed (about 7:05 PM ET; record `owner-reconfirmation-od-wb3-2026-11-09.md`) — the neutral-to-neutral re-read-to-write residual is accepted and change-feed detection is not required; real EHR write-back stays NO-GO.
- Main CI on `2caf08a`, `de1a23c` (42697128946): success. Main CI on `07e8138` (42820361918): in progress when this paragraph was written (2026-11-10, about 8:05 AM ET).
- Runtime supported schema set unchanged: `frozenset({36})`. The production registry and catalogue are unchanged; the H1–H3 units are installed only by S-H TEST registries.

**Not claimed:** a real SMS provider or any live send, a composed or running scheduler, any activated clinic, EHR write-back of any kind (simulated or real), a real EHR, a measured wall-time latency, release readiness or L-1S closure. **Next, in order:**
1. This tracker refresh.
2. L-1S package S-I, simulated EHR confirmation write-back (synthetic only). The focused investigation is at v1r2 (`claude_si-focused-investigation-v1r2-and-bounded-package-2026-11-10.md`) and is with Codex for review. Requirements, architecture and red tests are to be aligned with Codex before any code. Two owner questions follow Codex agreement: staff item wording and escalation timing.

**Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). The 2026-11-08 evening paragraph below is kept as written.

**HaloFlow — status as of 2026-11-08 evening. `main` is at `7ed7892` (PR #80).** Since the 2026-11-08 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #78 | 11-08 08:10 | `caf926d` [42483688064] | This tracker, 2026-11-08 paragraph |
| #80 | 11-08 17:45 | `7ed7892` [42531794347] | L-1S package S-H H1 — the synthetic outbound send/recovery contract (`haloflow.m05.outbound`, `outbound_units`, `outbound_statements`). One outbound operation per stable `appointment_ref` (`m05_outbound_ops`, t047) with a frozen patient / phone / start snapshot; fenced claim with a lease, re-checking the snapshot (D1: `IDENTITY_CHANGED`, `APPOINTMENT_MISSING`, `APPOINTMENT_CHANGED`, `START_PASSED`, `OPTED_OUT`, `REMINDER_IN_USE`); at most one sender call per claim (zero after a crash or a refused check); no blind resend; outcomes accepted / refused / uncertain (lease expiry → uncertain); an accepted send is registered as a reply window through t039 in the same transaction under the frozen phone's contact lock, or held `accepted_unregistered`; while an operation is open, the versioned inbound handler v2 (t053) does not match a reply to an older window for that phone (no time expiry); the runtime's EXECUTE on the original inbound handler is removed by an ACL closure unit (t054). Activation protection on prepare, claim and register. `OutboundWorker` with a **fake sender only** (`FakeSender`); `OutboundService` takes an injected `EventFoundation` (B5-K01). Installed only by an S-H TEST registry (target 56); **not composed** by `haloflow.platform`, `haloflow.startup` or `haloflow.composition`. Tests: 71 PostgreSQL rows, 12 regression rows (v1 versus v2 inbound with no open operation), 18 unit rows; mutation harness `sh_h1` M1–M12 |

- PR #80 was accepted by Codex at its exact head `35a8eb6` (2026-11-08 5:41 PM ET; record `codex_h1-final-acceptance-35a8eb6.md`). Exact-head CI 42514920147: 5040 passed, trace 14 passed, all S-H rows passed, every step success; `sh_h1` M1–M12 each killed inside its declared set with clean controls and restored targets. Disclosed corrections, each Codex-aligned:
  - `OutboundService` takes an injected `EventFoundation` (B5-K01); P00c expects the resolver's existing `SCHEMA_VERSION_INCOMPATIBLE`.
  - Codex source finding R1: a reminder id that already had a reply window could be registered against the old window. Fixed: prepare refuses `REMINDER_IN_USE`; claim abandons and register holds when a window for the reminder exists; a defensive post-check in register (`WINDOW_MISMATCH`, static coverage only). Rows P21a–e and mutants M11 / M12 were added. A concurrent same-reminder prepare can still fail on the database UNIQUE constraint (no send).
  - M1's declared kill set was an underprediction. It now lists the eight measured nodes: two direct checks plus six that detect M1 through the `to_state` test helper's setup assertions.
- PR #79 (S-H investigation reproductions on the existing SQL, **draft, do not merge**): CI 42484522484 success, 4948 passed, all 9 investigation rows passed; Codex reviewed it as characterization only.
- **Owner decisions 2026-11-08:**
  - **Q-SH2** (reminder timing): two days before at 10:00 department-local, never outside 09:00–19:00, configurable per clinic; a catch-up send only with at least 26 hours remaining.
  - **P-1** (about 11:26 AM ET): lead days 2 or 3 (default 2); a clinic may only narrow 9 AM–7 PM; a missing department timezone falls back to the clinic's timezone (no send if that is missing too); settings changed by HaloVox support for now.
  - Records: `owner-decision-q-sh2-reminder-timing-2026-11-08.md` and `owner-decision-p1-reminder-settings-2026-11-08.md` in the Project and the Shared Workspace.
- Main CI on `caf926d` (42483688064): success. Main CI on `7ed7892` (42531794347): in progress when this paragraph was written (2026-11-08, about 5:50 PM ET).
- Runtime supported schema set unchanged: `frozenset({36})`. The production registry and catalogue are unchanged.

**Not claimed:** a real SMS provider or any live send, a scheduler that selects due reminders (that is H2), an installable running application, any activated clinic, a real EHR, a measured wall-time latency, release readiness or L-1S closure. **Next, in order:**
1. This tracker refresh.
2. The consolidated S-H H2 package (due selection, deferral without releasing an attempt, a fair schedule queue, complete render snapshot, the P-1 settings), with requirements, architecture and red tests aligned with Codex before any code. Codex ALIGN for package preparation, with five implementation pins, is recorded in relay 20261108T163814Z.

**Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge), #79 (S-H investigation, draft, do not merge). The 2026-11-08 paragraph below is kept as written.

**HaloFlow — status as of 2026-11-08. `main` is at `501f131` (PR #77).** Since the 2026-11-07 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #74 | 11-07 10:55 | `8c0fabc` [42388744093] | This tracker, 2026-11-07 paragraph |
| #75 | 11-07 18:07 | `20d3e4d` [42423823756] | L-1S package S-F — `haloflow.m05.reply_classifier`: patient reply text → reply class with the demonstrator's Q-B3 rules unchanged (owner decision Q-SF1, 2026-11-07): `1` / `YES` / `Y` confirm; `2` reschedule; `3` / `CANCEL` cancel request (staff item, no EHR change); `STOP` / `STOPALL` / `UNSUBSCRIBE` / `END` / `QUIT` opt-out (no staff item); anything else unclear (including `NO` and `START`). Exact `str` only; text over 1600 characters is unclear (checked before normalisation, never truncated into a command); then `strip().upper()` and a whole-string lookup. `ReplyIntake.receive(context, InboundMessage)` → `IntakeService.register_inbound` under the caller's trusted context; the raw text is never stored, logged or put in an exception. **Not composed**; no provider integration, HTTP route, SQL, registry or catalogue change. Tests: 46 unit rows and 12 PostgreSQL rows |
| #76 | 11-07 18:22 | `facb407` [42424938770] | L-1S package S-G1a — `haloflow.m05.synthetic_ingress`, the synthetic per-clinic inbound-SMS ingress: per-clinic bearer secrets compared in constant time against every secret (secret length bounded so `Bearer` plus the token fits 512 bytes); request order authentication (401) → media type (415) → stream-capped body, 16 KiB, checked before each chunk is copied (413; finding F-SG1) → strict JSON and field checks (400) → intake; fixed error codes only; reply text never logged or echoed. Placement option A (Codex ALIGN 20261107T174755Z): the synthetic registry, catalogue and application wiring stay **test-side**; no existing control changed; not installed by `platform/app.py`. Tests: 74 ingress unit rows and 12 registry rows |
| #77 | 11-08 07:48 | `501f131` [42481984463] | L-1S package S-G1b — **tests only** (no `src/` change): `tests/m05/sg_harness.py`, the test-side synthetic application harness, with 101 unit rows and 17 PostgreSQL rows G-01…G-10b and G-F01: a reply reaches the right clinic's staff list; STOP opts out and blocks dispatch; authentication and cross-clinic refusal; redelivery and conflict; clinic switched off then on; the lifespan scheduler closes a due window; restart keeps state and replays; manifest, token, schema-version and inactive-tenant refusals; startup and shutdown change no installed state; raw text never kept; shared wiring and guarded admission database; a pre-existing manifest is refused and preserved |

- PR #75 was accepted by Codex at its exact head `612a06c` (record `codex_sf-final-acceptance-612a06c.md`); exact-head CI 42390849271: 4735 passed, trace 14 passed, all 46 unit and 12 PostgreSQL S-F rows passed. PR #76 was accepted by Codex at `3c91513` after source finding F-SG1 (an oversized single chunk was copied before the cap was checked) and the secret-length bound were fixed (records `codex_sg1a-source-3813a22-review.md`, `codex_sg1a-ci-review-3c91513.md`); exact-head CI 42399598674: 4821 passed, trace 14 passed, all 86 S-G1a rows passed; its base was verified equal to `main` `20d3e4d` after #75 merged. PR #77 was accepted by Codex at its exact head `c271262` (2026-11-08; record `codex_sg1b-final-acceptance-and-session-handoff.md`); intended-red PostgreSQL baseline at `d0b8a3f` (CI 42409714516: 16 rows failed on the absent wiring, G-F01 passed; Codex gate PASS 20261107T232856Z); exact-head CI 42426666068: 4939 passed, trace 14 passed, 17/17 PostgreSQL and 101/101 unit harness rows passed, no failed, errored or skipped test, every gate-reachability and mutation step success. Evidence files are in the Shared Workspace session folders `Work Session 2026-11-07` and `Work Session 2026-11-08`.
- Owner decisions 2026-11-07: **Q-SF1 "yes, unchanged"** (10:58 AM ET; the platform reads replies with the Q-B3 rules unchanged); **OD-SG1 "Wait for go-live"** (about 12:08 PM ET; reminder and intake tables are not added to the production database setup now; production-registry promotion waits for D-S3 checkpoint 2); Notifyre sign-up deferred until implementation of the use cases is finished and an end-to-end demo of most of them is ready (12:13 PM ET); the live-SMS hold and OD-DEMO1 stay until then.
- Main CI on `b38a035` (42387538758), `4eb1de8` (42387819417), `8c0fabc` (42388744093), `20d3e4d` (42423823756) and `facb407` (42424938770): success. Main CI on `501f131` (42481984463): in progress when this paragraph was written (2026-11-08, about 8:00 AM ET).
- Runtime supported schema set unchanged: `frozenset({36})`. The production registry and catalogue are unchanged; the S-A…S-G units and the synthetic ingress are installed only by test-side registries; the scheduler, classifier and ingress are not composed by `haloflow.platform`, `haloflow.startup` or `haloflow.composition`.

**Not claimed:** an installable running application (the S-G1b harness is test-side only and does not cover the production lifespan), any activated clinic, that production creates follow-up items, SMS provider authenticity or a real provider integration, live SMS, a real EHR, a measured wall-time latency, release readiness or L-1S closure. If an installable synthetic application is needed before go-live, it goes to the owner as one consolidated Option B decision with compensating controls. **Next, in order:** (1) this tracker refresh; (2) a bounded dependency assessment and next-package proposal with Codex for what L-1S still needs before D-S3 checkpoint 1 (synthetic). **Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge). The 2026-11-07 paragraph below is kept as written.

**HaloFlow — status as of 2026-11-07. `main` is at `4eb1de8` (PR #73).** Since the 2026-11-06 night paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #71 | 11-06 20:55 | `ddff33a` [42326591093] | This tracker, 2026-11-06 night paragraph |
| #72 | 11-07 10:40 | `b38a035` [42387538758] | L-1S package S-D — service-chain integration **tests only** (no source change): `tests/m05/sd_support.py`, `tests/m05/test_sd_chain_postgres.py` (16 rows). Directory → dispatch → reply / no-reply → follow-up item → staff claim → staff resolve through the public services (`IntakeService`, `DueWindowRunner`, `M05Service`) on one S-C TEST runtime (target 46, `ActivationPolicy.ENFORCE`, real resolver and gateway); exact per-key row-count deltas; SD-01…SD-08b (confirm; reschedule / cancel / unclear; no reply; STOP; duplicates; tenant isolation and authorization; revoke interval on a due window; before- and after-commit recovery) and negative controls NC-1…NC-5. Reply class and dispatch are supplied facts and resolution is a staff assertion: not an appointment → SMS → EHR end-to-end claim |
| #73 | 11-07 10:44 | `4eb1de8` [42387819417] | L-1S package S-E — `haloflow.m05.due_scheduler.DueWindowScheduler`: fixed-rate ticks calling `DueWindowRunner.run_once` per configured tenant (strict lateness, skipped ticks counted, fresh execution id per call), closed code allowlist (unknown → `INTERNAL`, no exception text), one-shot lifecycle NEW → RUNNING → STOPPING → STOPPED / STOP_FAILED (owned manual tick; bounded stop, `STOP_TIMEOUT` reported as failure), cancellation re-checked after every tenant result (finding F-SE1), one summary line per tick with `budget_ms` / `over_budget`, also on cancellation; default interval 300 s, range [60, 450] s. **Not composed**: not imported by `haloflow.platform`, `haloflow.startup` or `haloflow.composition` (static test); no SQL, registry, catalogue or statement change. Tests: 38 unit rows (fake clock, controlled `DueWindowRunner` double) and 4 PostgreSQL eligibility / closure rows |

- **Owner decisions 2026-11-07 (about 7:45 AM ET):** next track "Scheduler wiring"; **Q-SB1 "Within 15 min"** — in normal operation a "no reply" item should be visible within 15 minutes of the 24-hour reply deadline (a normal-operation target, not a guarantee under outage or backlog). The claimed envelope is only the default interval 300 s with whole-tick duration ≤ 300 s and per-tenant due backlog within the runner's attempt cap (2I + D ≤ 900 s with one failed tick). The timing proof is on a fake clock (SE-U08, with a negative control at I = 450 s); the PostgreSQL rows are eligibility / closure evidence only, not a wall-time latency measurement.
- PR #72 was accepted by Codex at its exact head `6386999` (record `codex_sd-final-acceptance-6386999.md`); exact-head CI 42372550384 (merge of `6386999` into `ddff33a`): 4635 passed, all 16 S-D rows passed, trace, gate reachability and every mutation step success. No integration defect was found; source unchanged. PR #73 was accepted by Codex at `476c9b9` (record `codex_se-final-acceptance-476c9b9.md`) after one source finding (F-SE1: a runner that swallowed cancellation could turn a cancelled manual tick into a success) was fixed with regressions SE-U06c / SE-U06d; exact-head CI 42377535797 (merge of `476c9b9` into `6386999`, whose tree equals `main` `b38a035`; #73 was retargeted to `main` after #72 merged): 4677 passed, all 42 S-E rows passed, every step success. Evidence files are in the Shared Workspace session folder `Work Session 2026-11-07`.
- Main CI on `3722a26` (42324344606), `404ce40` (42325964383) and `ddff33a` (42326591093): success. Main CI on `b38a035` (42387538758) and `4eb1de8` (42387819417): in progress when this paragraph was written (2026-11-07, about 10:50 AM ET).
- Runtime supported schema set unchanged: `frozenset({36})`. The S-A, S-B and S-C units are not in the production registry; the scheduler is not composed anywhere.

**Not claimed:** any running scheduler, any activated clinic (M05-A1 still refuses production startup with M05 active), that production creates follow-up items, a measured wall-time latency, an HTTP-level chain, live SMS, a real EHR, release readiness or L-1S closure. **Next, in order:** (1) this tracker refresh; (2) a dependency assessment with Codex of what L-1S still needs (open business questions recorded earlier: free-text reply classification wording, SMS provider ingress, EHR write-back; turning the scheduler on for a clinic is a separate owner decision together with D-S3 checkpoint 2). **Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge). The 2026-11-06 night paragraph below is kept as written.

**HaloFlow — status as of 2026-11-06 night. `main` is at `404ce40` (PR #69).** Since the 2026-11-06 evening paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #70 | 11-06 20:29 | `3722a26` [42324344606] | This tracker, 2026-11-06 evening paragraph |
| #69 | 11-06 20:47 | `404ce40` [42325964383] | L-1S package S-C — the D-S1 per-clinic activation switch, wired: `haloflow.m01.activation` (`ActivationPolicy` ENFORCE / NOT_ENFORCED; the probe statement), `ActivationRefused` (reason codes `M05_NOT_ACTIVATED`, `M05_ACTIVATION_UNREADABLE`, `ACTIVATION_ISOLATION_UNSUPPORTED`), `CompiledCatalog.activation_protected` built from the module-owned `M05_PROTECTED`, `SA_PROTECTED` and `SB_PROTECTED` declarations (unknown key → `PROTECTED_KEY_UNKNOWN`); `TenantRepositoryHandle` validates membership and capability first, then probes once per handle before the first protected statement (one shared probe for concurrent first calls; exact `{schema_version: 1, active: bool}` envelope; isolation must be read committed; a refusal poisons the handle and the gateway aborts the transaction even if the callback caught it; `CancelledError` not translated); `build_production_tenant_runtime(dependencies, *, activation_policy)` (required keyword; non-enum value → `TypeError` before any I/O); startup maps PRODUCTION → ENFORCE; t046 `m05_activation_probe()` installed only through an S-C TEST registry (target 46); the `sc_activation` mutation harness SC1–SC13 |

- PR #69 was accepted by Codex at its exact head `3c62dc5` (2026-11-06 8:45 PM ET; record `codex_sc-final-acceptance-3c62dc5.md` in the Shared Workspace session folder). Red gate PASS at `c610550` (2026-11-06 4:46 PM ET). Disclosed corrections, each Codex-aligned: the required `activation_policy` keyword conflicted with the accepted L1-B6-G1 signature test, which now pins exactly `[dependencies, activation_policy]` (keyword-only, no default, no `**kwargs`); non-production test call sites pass NOT_ENFORCED explicitly; the B5 startup mutant's construction span follows the new startup lines; SC-S03 asserts `StartupRefused` reason `COMPOSITION_INVALID`; SC-U11 (authorization is per handle) added and the SC6 cache-leak mutant corrected so a successful probe seeds it. Exact-head evidence (PR CI 42307121096; CI checked out `3c9e019`, the merge of `3c62dc5` into `b64f2a8`; the executable difference between `b64f2a8` and `main` `9f369d9` is empty, documentation only): 4619 passed, trace 14 passed, gate reachability and its self-test passed; all 43 mutation groups clean and restored, including sc-activation 10/10 + 1/1 + 1/1 + 1/1 and b5 startup 7/7 + 1/1. SC6 is credited on SC-U11 and the U08 missing-refusal assertions (U06 timeouts not credited); a standalone SC-U11 run under SC6 is recorded in `claude_sc6-u11-standalone-evidence-3c62dc5.txt` (local, not CI).
- Main CI on `9f369d9` (42313703023), `3722a26` (42324344606) and `404ce40` (42325964383): in progress when this paragraph was written (2026-11-06, about 8:55 PM ET); conclusions are recorded in the relay and the Shared Workspace session folder.
- Runtime supported schema set unchanged: `frozenset({36})`. The production catalogue declares `M05_PROTECTED`; the S-A, S-B and S-C units are not in the production registry.

**Not claimed:** that any clinic is activated (the switch is enabled for no clinic; M05-A1 still refuses production startup with M05 active), that production creates follow-up items or selects due windows, any scheduler, or protection beyond the gateway at probe time (an authorization holds for the rest of the transaction that probed). **Next, in order:** (1) this tracker refresh; (2) the next L-1S step, to be set with Codex. **Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge). The 2026-11-06 evening paragraph below is kept as written.

**HaloFlow — status as of 2026-11-06 evening. `main` is at `9f369d9` (PR #67).** Since the 2026-11-06 paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #68 | 11-06 13:12 | `c1eb70d` [42268552191] | This tracker, 2026-11-06 paragraph |
| #67 | 11-06 18:42 | `9f369d9` [42313703023] | L-1S package S-B — due-window selection: `haloflow.m05.due_units` (t044 migrator-owned partial index `m05_reminder_windows_due`; t045 read-only selector over awaiting windows with `deadline <= cutoff`, ordered by deadline and reminder id, bounded by `after` (exclusive) / `until` (inclusive) / `limit`, returning `{"schema_version": 1, "keys": [...]}`, refusing bad bounds with `BOUNDS_INVALID`), `haloflow.m05.due_statements`, `haloflow.m05.due_windows` (`DueWindowRunner`: timer-capability principal only, per-tenant busy guard, a per-run cap checked before each page, two-phase resume key, cancellation propagated); installed only through an S-B TEST registry (target 45); the `sb_due` mutation harness M1–M11 |

- PR #67 was accepted by Codex at its exact head `b64f2a8` (2026-11-06 6:13 PM ET; record `codex_sb-final-acceptance-b64f2a8.md` in the Shared Workspace session folder). Red gate PASS at `22be664` (2026-11-06 9:47 AM ET). Disclosed corrections, each Codex-aligned: SB-W03b added so the M5 phase-B bound is detectable; SB-U03 detects a leaked busy flag by assertion, not by timeout; predicted M2/M3/M5 kill sets narrowed to the measured sets. Exact-head evidence (PR CI 42292859415; CI checked out the merge commit `fd66396`): 4542 passed, trace 14 passed, gate reachability and its self-test passed; all 39 mutation groups clean and restored, including sb-due 4/4 + 3/3 + 1/1 + 3/3 (M10 fails on the assertion "busy leaked after an error run").
- Owner decision applied (2026-11-06, Codex record `codex_owner-sb-plan-criterion-approval.md`): the selector query-plan criterion is fixture-specific and synthetic TEST-only. For both pinned workloads, every mode and page shape uses `m05_reminder_windows_due` with a deadline Index Cond and no Seq Scan; the large fixture requires an ordered index scan emitting at most the limit; the small fixture may read the whole qualifying range by bitmap scan. Medium-backlog and production-condition plans are carried gaps, not claimed.
- Main CI on `9f369d9` (42313703023): in progress when this paragraph was written (2026-11-06, about 6:45 PM ET); its conclusion is recorded in the relay and the Shared Workspace session folder.
- Runtime supported schema set unchanged: `frozenset({36})`. Production composition unchanged.

**Not claimed:** that production selects due windows or creates follow-up items (M05-A1: production activation "never"; no scheduler is enabled), a universal bound on examined rows, or live readiness (D-S3 checkpoint 2). **Next, in order:** (1) this tracker refresh; (2) S-C — the D-S1 per-clinic activation switch wired into the M01 gateway (PR #69, now based on `main`): requirements, architecture and red gate aligned with Codex (red gate PASS at `c610550`); implementation and the `sc_activation` mutation harness SC1–SC13 awaiting final CI and independent acceptance; enabled for no clinic. **Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #69 (S-C), #36 (L-6, draft, do not merge). The 2026-11-06 paragraph below is kept as written.

**HaloFlow — status as of 2026-11-06. `main` is at `d8c4722` (PR #66).** Since the 2026-11-05 afternoon paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #65 | 11-05 15:27 | `dc7e289` [42103592001] | This tracker, 2026-11-05 afternoon paragraph |
| #66 | 11-06 11:30 | `d8c4722` [42253042383] | L-1S package S-A — reply / no-reply → staff follow-up item producer: `haloflow.m05.intake_units` (profiled units t037–t043: tables `m05_contact_state`, `m05_reminder_windows`, `m05_inbound_replies`, the single timeliness predicate `intake_reply_is_timely`, dispatch registration, inbound reply, window close), `haloflow.m05.intake_statements`, `haloflow.m05.intake` (`IntakeService.register_dispatch` / `register_inbound` / `close_window`); installed only through an S-A TEST registry (target 43); the `sa_intake` mutation harness M1–M17 |

- PR #66 was accepted by Codex at `aec36b1` (2026-11-06 07:30 AM ET; SA-TIME-1 and SA-EVENT-TIME-1 closed within scope) and at its exact head `cdcd335` after one disclosed, Codex-aligned kill-set correction (M1/M2 predicted sets narrowed to the measured sets; no test or source change). Candidate-bound evidence (PR CI 42218604076; CI checked out the merge commit `95f965f` of `cdcd335` into `dc7e289`): 4363 passed, trace 14 passed, gate reachability passed; all 35 mutation groups clean and restored, including sa-intake 6/6 + 5/5 + 4/4 + 2/2 (M1 and M2 failing exactly the narrowed sets). At `aec36b1` (CI 42150227207): 4363 passed, trace 14 passed, gate reachability passed, 35 mutation groups clean and restored including sa-intake 6/6 + 5/5 + 4/4 + 2/2. Owner decision applied: D-S2 (STOP and reply table, 2026-11-05). Design rule SA-TIME-1: "before the deadline" means registered by HaloFlow before the deadline (the deadline instant is late). Records: Shared Workspace `Work Session 2026-11-05/` and `2026-11-06/`.
- Main CI on `d8c4722` (42253042383): in progress when this paragraph was written (2026-11-06, about 11:35 AM ET); its conclusion is recorded in the relay and the Shared Workspace session folder.
- Runtime supported schema set unchanged: `frozenset({36})`. Production composition unchanged.

**Not claimed:** that production creates follow-up items (M05-A1: production activation "never"; the D-S1 per-clinic switch is designed, not implemented, and enabled for no clinic), that any window is closed without an explicit `close_window` call (due-window selection, pins C7, is the next package S-B), or live readiness (D-S3 checkpoint 2). **Next, in order:** (1) this tracker refresh; (2) S-B due-window selection (draft PR #67): requirements, architecture and interface pins aligned with Codex; red gate PASS at `22be664`; implementation awaiting full independent review and final runtime/mutation evidence; known blocker: selector query-plan acceptance, under consolidated investigation. **Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge). The 2026-11-05 afternoon paragraph below is kept as written.

**HaloFlow — status as of 2026-11-05 afternoon. `main` is at `dad968b3` (PR #64).** Since the 2026-11-04 evening paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #63 | 11-04 18:03 | `38c19b3` [41930614238] | This tracker, 2026-11-04 evening paragraph |
| #64 | 11-05 14:56 | `dad968b` [42098665542] | L-1W W4b — tenant routes and the capability matrix: `haloflow.platform.capabilities` (R-01 matrix, route requirements, bounded route context), `haloflow.platform.routes` (eight `/v1` routes; closed request parsing without echo; two-step context: self-standing then route; one `REQUEST` log line per tenant request), the closed status map in `haloflow.platform.http` (FORBIDDEN, NOT_FOUND), `StaffService.self_standing` + `Standing`, admin `grant_role` / `revoke_role` / `set_auth_setting` with `AdminResult.outcome`; `m01.staff.self_standing` statement mode READ → WRITE (t027 locks FOR SHARE, which PostgreSQL refuses in a read-only transaction) |

- PR #64 was accepted by Codex at its exact head `cb6a83b` (W4B-RED-1, W4B-MUT-1 and W4B-CACHE-1 closed) and merged by Rachel. Exact-head evidence (PR CI 42064890801; Codex notes CI checked out the synthetic merge of `cb6a83b` into `38c19b3`): 4243 passed, trace 14 passed, gate reachability passed; all 31 mutation groups clean and restored, including W2 35/35 and W4b 20/20 (capabilities 7, routes 7, http 4, late_reader 2 on PostgreSQL 17). The W4b mutation harness runs every pytest with an empty, isolated bytecode cache (stale `.pyc` once hid a kill). Records: Shared Workspace `Work Session 2026-11-05/`.
- Main CI on `dad968b` (42098665542): in progress when this paragraph was written (2026-11-05, about 3:00 PM ET); its conclusion is recorded in the relay and the Shared Workspace session folder.
- Known, not blocking (Codex): for `set_auth_setting` with a body `staff_id`, the refusal label is `staff_id` rather than `unknown_field`; the request is still refused with 422 before any I/O. `ActionRefused("REPLAY_UNVERIFIABLE")` maps to 500 `INTERNAL` (outside the closed refusal set, per pins v1 1.6); t029 `STAFF_NOT_FOUND` maps to 503 `ADMIN_UNAVAILABLE` (pre-existing).
- Runtime supported schema set unchanged: `frozenset({36})`.

**Not claimed:** that production serves follow-up items (the genuine-bundle HTTP rows run with the registry in `non_production`; M05 activation in production is not authorized — L-1S), or that identity binding over HTTP exists (deferred until a sign-in provider is chosen). **Next, in order:** (1) this tracker refresh; (2) L-1S gap assessment. **Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; the sign-in vendor is still to be chosen before a pilot. **Open PRs:** #36 (L-6, draft, do not merge). The 2026-11-04 evening paragraph below is kept as written.

**HaloFlow — status as of 2026-11-04 evening. `main` is at `acf5e8a6` (PR #62).** Since the 2026-11-04 morning paragraph below (times ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #61 | 11-04 09:48 | `d3f8d90` [41851254835] | This tracker, 2026-11-04 morning paragraph |
| #62 | 11-04 16:03 | `acf5e8a` [41912411198] | L-1W W4a — platform entry point: `haloflow.platform.config` (`HALOFLOW_PLATFORM_*`), `haloflow.platform.admission` (one `l1w_admit` call and exactly one COMMIT per request; failed or unknown COMMIT → 503), `haloflow.platform.http` (outermost gate: 503 until ready, 400 on tenant input), `haloflow.platform.app` (startup steps, cleanup with the W4A-LIFE-1 lifetime-error precedence, `require_admitted`, `/healthz`, `POST /v1/session/logout`), and the M01-owned `AdmissionPool` (class in `haloflow.m01.pool`, opened through the public `open_admission_pool` in `haloflow.m01.connections`) |

- PR #62 was accepted by Codex at its exact head `7a07ef1` (W4A-LIFE-1 closed) and merged by Rachel. Exact-head evidence (PR CI 41878125889): 3437 passed, trace 14 passed, gate reachability passed; all 27 mutation groups clean and restored, including W2 35/35 and W4a 19/19. Records: Shared Workspace `Work Session 2026-11-04/`.
- Main CI on `acf5e8a` (41912411198): in progress when this paragraph was written (2026-11-04, about 4:15 PM ET); its conclusion is recorded in the relay and the Shared Workspace session folder.
- Runtime supported schema set unchanged: `frozenset({36})`.

**Not claimed:** that any route serves tenant data or staff work over HTTP, or that identity binding over HTTP exists (deferred until a sign-in provider is chosen; W4 plan v1 + addendum 1). **Next, in order:** (1) this tracker refresh; (2) L-1W W4b — tenant routes and the capability matrix (R-01), H-01/H-03 on every route with the W1 refusal corpus through HTTP, H-02, H-04, H-07, S-04/S-08 over HTTP, genuine-bundle rows G-01..05, admin role and settings operations AO-01..08; tests first, Codex red gate, then code; (3) L-1S gap assessment. **Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR; the sign-in vendor is still to be chosen before a pilot. **Open PRs:** #36 (L-6, draft, do not merge). The 2026-11-04 morning paragraph below is kept as written.

**HaloFlow — status as of 2026-11-04 morning. `main` is at `43775ef8` (PR #37). Every merge below was accepted by Codex at its exact PR head and merged by Rachel; the main CI run (M01 tenant isolation) on each merge commit succeeded.** Since the 2026-10-29 evening paragraph below, the work moved from the demonstrator to the real platform under owner decision OD-UC1 (2026-10-30: staff follow-up through documented resolution, built as M05 in the real platform). Merged (dates ET; main CI run id in brackets):

| PR | Merged | Merge commit | Content |
|---|---|---|---|
| #54 | 10-29 | `0dbdcaf` [40973511509] | This tracker, 2026-10-29 evening paragraph |
| #55 | 10-31 | `2b18bf3` [41231868160] | UC1 Part A — M02 observation append (alembic 005 roles; units t004–t010; `haloflow.m02.observation`) |
| #56 | 11-02 | `e491b91` [41454390720] | UC1 Part B — M05 staff follow-up (B1–B5) and the MA-10 staff directory; production composition and trusted startup (alembic 006, 007) |
| #57 | 11-02 | `d50fb15` [41501496942] | L-1W W1 — access-token verifier and key-set client (provider-independent) |
| #58 | 11-02 | `1da78fe` [41528248021] | L-1W W2 — alembic 008: identity bindings, per-device sessions, per-clinic sign-in settings, support operations, unsafe-role preflight |
| #59 | 11-03 | `fda1cbe` [41658774972] | L-1W W3a — staff roles, v2 gateways, support bootstrap (alembic 009) |
| #60 | 11-03 | `aad7f3d` [41722789119] | L-1W W3b — first-member bootstrap (t033/t034), `acl_closure_v1` (t035/t036), v1 runtime closure, R1 replay-integrity fix, H-c harness migration, W3b mutation harness |
| #37 | 11-03 | `43775ef` [41738367446] | `CLAUDE.md` refresh: CI scope, status source, decision delegation and its limits |

- Runtime supported schema set at `main`: `APPROVED_SUPPORTED_SCHEMA_VERSIONS = frozenset({36})` (`composition.py`).
- Last exact-head evidence for W3b (head `1f22cff`, CI 41701921579): 3321 tests passed, trace 14 passed; mutation 135/135 kills across all harnesses, W3b 21/21. Records: Shared Workspace `Work Session 2026-11-03/`.
- Owner decisions since 2026-10-29 (records in the Shared Workspace session folders): OD-RM1, OD-WB2, OD-WB3 (EHR write-back design rules; real write-back still NO-GO); OD-UC1; M05 W1–W4; MA-10 directory choices (11-01); L-1W sign-in choices (11-02: provider-independent build, vendor chosen before pilot; roles in HaloFlow's staff list; idle sign-out per clinic, default 15 min, bounds 5–60; MFA optional per clinic, default off; sign-out ends this device; 12 h maximum session); OD-FM1 (11-03: HaloVox support creates a clinic's first staff member as clinic admin in one audited step). **OD-DEMO1 (11-04): the final demo, planned for Thu 11/5, is moved until SMS is live** (Notifyre account, registered sender, and Rachel's fresh "send now"); no date is set.

**Not claimed:** that any application entry point serves staff traffic, that sign-in is enforced over HTTP, or that production serves tenant data. **Next, in order (agreed by Rachel 11-03):** (1) this tracker refresh; (2) L-1W W4 — HTTP entry points with sign-in enforced against staff roles and the remaining HTTP integration items (R-01, H-01..07, G-01..05, S-04/S-08 HTTP, E-L1..3, ADMIT-COMMIT-FAILURE), provider-neutral (selected-provider validation stays separate), requirements → architecture → tests aligned with Codex before code; (3) L-1S gap assessment. **Holds (unchanged):** OD-D2, L-1W, L-1S, L-6, demo, live SMS, real EHR. **Open PRs:** #36 (L-6, draft, do not merge; L-6 parked). The 2026-10-29 evening paragraph below is kept as written.

**HaloFlow demonstrator — status as of 2026-10-29 evening. `main` is at `68f8296d3548254a8da3f21089c974fcc6a95998` (PR #53). Its tree equals the Codex-accepted head `d1379ff`; the PR head's CI run 40961567139 (verify-m01) succeeded; the main CI run 40969334908 (M01 tenant isolation) on `68f8296` succeeded.** Same plan, roles and claim limits as below. Since the 2026-10-29 paragraph below (times ET):
- PR #52 (merged 15:08): a characterization test showing that a new single send under a truncated sandbox snapshot fails closed (demonstrator only).
- PR #53 (merged by Rachel 18:54): the PG16 demo-suite teardown fix, in the test harness only (two files under `tests/demo_reminders/`).
  - Cause, reproduced on container PG16: `DROP DATABASE … WITH (FORCE)` by a non-superuser role without `pg_signal_backend` fails while an autovacuum worker is connected.
  - Fix: the fixture name is guarded (ValueError before any SQL); only the role's own sessions are ended; then a plain DROP.
  - Tests TD-T1..T4 were red before the fix and green after (PG16 13/13).
  - Codex ACCEPT `d1379ff`; Mac PG17 aggregate 784 passed / 2 skipped. TD-T1/T4 skip there because the monitor and other-role URLs are not set.
  - That every earlier occurrence had this cause is not proven. `test_exp1_s7_db_lock_layer_refuses_equivalent_socket_endpoint` fails identically before and after the change in the container (cause unproven) and passes on the Mac.
- **A-1 consolidated scripted acceptance run: PASS SIMULATED.**
  - Run: runner v1r2 and a disclosed harness, at `55cdf1f`, Codex-operated on the Mac, PG17.11, fresh database, 29/29 steps; captures independently reviewed by Claude (ACCEPT).
  - Rows A1–A9 and A11–A13 ran fresh in one run. This includes the 24 h no-response threshold from the persisted submit time, STOP, duplicate single/batch/callback, an uncertain send, an EHR connect failure and lost response with no second write, an uncorrelated reply, graceful and forced-kill restart with pending work, pause and resume, and EDT/EST and clinic-day boundaries.
  - A10 UNVERIFIED; A14 carried (M2SR at `5d59acb`); A15 BLOCKED / NOT TESTED.
  - Run 1 stopped at S18 because of a runner defect (time strings compared across session time zones), not a product defect. Both run databases are retained.
  - Gap register v1r14 (Codex ALIGN).
- Final-demo runbook for Thu 11/5, v1r1 (Codex ALIGN for rehearsal preparation): a fail-closed setup script on a new worktree at the pinned commit, a dedicated verified-install venv and two fresh databases; recovery is shown live by a graceful restart with a pending write-back. Finding: `REMINDER_DAYS_BEFORE` is not read from the environment at `55cdf1f`, so the value is always 2. The human rehearsal has not happened yet.
- E5 live SMS is ON HOLD (owner, 16:26 ET: no Notifyre account yet).

**Not demonstrated / blocked:** live SMS and live inbound; any real EHR write (F-E1); production authentication and tenant isolation; a human browser walkthrough of restart recovery. **Open PRs:** #36 (do not merge), #37 (held). **Gap register:** Shared Workspace `Work Session 2026-10-29/claude_production-gap-register-v1r14-2026-10-29.md`. The 2026-10-29 paragraph below is kept as written.

**HaloFlow demonstrator — status as of 2026-10-29. `main` is at `5d59acb51a02d24eb7ad8a19417671d14af99e8c` (PR #50); the CI run 40906917311 (verify-m01) on its head `4c3d3d4` succeeded, and the merged tree equals that head.** Same plan, roles and claim limits as below. On 2026-10-29 (times ET):
- PR #49 (merged 2026-10-28 20:51) evidence completed: the M-2 scripted-HTTP restart rehearsal (runner v1r2) was Codex-operated on the Mac (PG17.11; all 87 steps PASS) and its captures were independently reviewed by Claude (ACCEPT, synthetic scripted HTTP only).
- Owner decisions OD-D2 "Full text, protected" and OD-D3 "Last 4 digits" set production defaults for staff reply text and the unmatched-reply phone tail; the demonstrator is unchanged; not a compliance acceptance.
- PR #50 (12:29) — M-2S: sandbox-mode (athena_preview) restart recovery for SIMULATED write-back. Schema 5 (`sim_confirmations.provider_appt_id`, immutable provider-appointment binding; schema 3/4 demo databases refused, a fresh demo database required). Every run, reconcile and baseline read passes a local gate and binds by provider appointment id with no network request; a loaded snapshot that disagrees, failed or is truncated refuses with a staff item. Evidence: demo suite PG16 772 (Claude), PG17 249 targeted (Codex); developer tests only.

**Not demonstrated / blocked:** sandbox-mode recovery by scripted HTTP or against the live sandbox; live SMS (E5) and live inbound; any real EHR write (F-E1); production authentication and tenant isolation. **Open:** an intermittent PG16 test-teardown `InsufficientPrivilege` on `DROP DATABASE … WITH (FORCE)` (cause unproven; no privileges changed). **Open PRs:** #36 (do not merge), #37 (held). **Gap register:** Shared Workspace `Work Session 2026-10-29/claude_production-gap-register-v1r11-2026-10-29.md`. The 2026-10-28 evening paragraph below is kept as written.

**HaloFlow demonstrator — status as of 2026-10-28 evening. `main` is at `425146da2228d3eedd6d25430ac06054d1a331b4` (PR #47); the `main` CI run 40777781005 (M01 tenant isolation) on that commit succeeded.** Same plan, roles and claim limits as the paragraph below. Merged on 2026-10-28 (times ET):
- PR #42 (this tracker, 11:57)
- PR #43 (11:57) — staff-screen fixes G-E3-1/2/3 and G-R1-1, with owner decisions OD-S1 and OD-S2
- PR #44 (13:42) — a result line after each staff action
- PR #45 (14:31) — optional `DEMO_EHR_SOURCE=athena_preview`, an athenahealth Preview sandbox READ-only appointment source under owner decisions OD-A1 (read-only, write-back stays SIMULATED), OD-A2 (masked patient IDs only) and OD-A3 (sends stay simulated)
- PR #46 (15:24) — the configured department's timezone is read before any appointment page
- PR #47 (18:09) — owner decisions OD-TZ1 "Convert and send" and OD-TZ2 "Keep text, no label": sandbox appointment times are read and texted in the department's recognized IANA zone (unknown metadata falls back to CLINIC_TZ, labelled UNVERIFIED); the target date and quota day stay in the clinic zone. An interpretation-provenance record in `demo_meta` refuses a demo database whose retained sandbox reminders used a different timezone context, so no duplicate send follows a context change; it never rewrites. Exact-format (`fullmatch`) checks.

**Evidence**
- The athenahealth Preview read was verified for shape (probe r2).
- The sandbox department reports America/Denver (bounded 3-request read, 18:34Z).
- Integrated sandbox smoke runner v2 r2, Codex-operated 18:24 ET, PASS. Five of nine provider requests; in-process ASGI, listeners not exercised.
  - 11 masked appointments in MDT; staff times, the exact stub SMS text and the stored reminder instant matched expectations the runner derived itself.
  - One stub send, simulated reply and simulated write-back.
  - Nothing written to athenahealth; no SMS sent.
- Demo tests: 691 (PG17 Codex, PG16 Claude); they run outside CI.

**Not demonstrated / blocked**
- Live SMS (E5) and live inbound.
- Any real EHR write (confirmation PUT has no conditional parameter, F-E1).
- Pagination and other statuses in live data.
- Restart write-back recovery: LIMITED.
- Production authentication and tenant isolation: unverified.

**Open:** an intermittent, cause-unknown setup error, seen twice in `test_staff_screen.py::test_t_s5b_exact_id_takes_precedence`, not reproduced since. **Open PRs:** #36 (do not merge), #37 (held). **Gap register:** Shared Workspace `Work Session 2026-10-28/claude_production-gap-register-v1r5-2026-10-28.md`. The 2026-10-28 paragraph below is kept as written.

**HaloFlow demonstrator — status as of 2026-10-28. `main` is at `e1da39cc1bf9f592ec1ee423fd326e6321567688` (PR #41); the `main` CI run 40529912625 (M01 tenant isolation) on that commit succeeded.** Since 2026-10-25 the work follows the two-week plan v3.1 (Shared Workspace `HaloFlow_Two_Week_Work_Plan_2026-10-26_to_2026-11-06.md`; owner outcome A): a **synthetic-data reminder demonstrator** on the legacy prototype (`haloflow/demo/haloflow_demo`), with an explicit production gap register and **no pilot-readiness claim**. Technical decisions are taken by Claude (lead) and Codex (independent reviewer) under `TECHNICAL_DECISION_DELEGATION_2026-10-25.md`; Rachel decides business questions and merges to `main`. On 2026-10-28 Rachel directed that the ten-day schedule is not a pace limit. Merged since 2026-09-30: PR #38 (pin pglast 7.21 — 7.17 withdrawn from PyPI — D-1a), PR #39 (synthetic reminder demonstrator + no-reply follow-up), PR #40 (Fixture D — one patient, two same-day appointments), PR #41 (F-R1-1 — no duplicate reminder for the same slot after a restart). **Demonstrated, all SIMULATED:** synthetic appointment → reminder → reply (confirm / reschedule / cancel request / STOP / unclear) → staff status, follow-up items and simulated EHR write-back; duplicate and restart rehearsals; human browser rehearsal on `e1da39c` (2026-10-28, Codex ACCEPT SIMULATED). The demo test suite (423 tests) runs outside CI. **Not demonstrated / blocked:** live SMS (E5 — Notifyre key, registered 10DLC sender, fresh owner send confirmation); live inbound and real EHR (athenahealth Preview authentication and practice/department reads verified; shared-sandbox practice identity and appointment operations unverified; CGM eMDs access depends on the clinic); restart write-back recovery LIMITED; production authentication and tenant isolation unverified. **Open PRs:** #36 (`l6-implementation`, do not merge — L-6 parked for the plan period), #37 (`docs/claude-md-refresh`, held). **Still carried:** L-1S, L-1W, L-2 to L-6, C1, CI-D25-1, B-2, EC-1 to EC-3; the M03–M12 build order carried unchanged; legacy prototype disposition (spike vs migrate) undecided. Session records: Shared Workspace `Work Session 2026-10-25` … `2026-10-28`. The 2026-09-30 paragraph below is kept as written.

**M02 L-1 — status as of 2026-09-30. `main` is at `3f449b5ffbf7ec89b2b10d5efff624c1637d5ac6` (PR #34, merge of `0295c55` into `ad7c002`); the `main` CI run 36654262119 on that commit succeeded (1545 passed; gate-reachability self-test and run PASS).** L-1 (the production tenancy runtime composition: `APPROVED_SUPPORTED_SCHEMA_VERSIONS = frozenset({3})` declared once in `composition.py`, with the generic builder `compose_tenant_runtime` in `m01/runtime.py`, so resolver, gateway and provisioner share one supported set) is merged and **CLOSED by owner decision (2026-09-30)**. **Not claimed:** that production serves tenant data (the production statement catalogue is empty; data-path evidence used a test-only catalogue), or that any application entry point builds the runtime. **Open release prerequisites (owner: Rachel):** L-1S (production statement catalogue integration and production-path data-service evidence); L-1W (application wiring and entry-point authentication; also the L-6 live-run gate). **Still carried:** L-2 to L-5; L-6 (next checkpoint; requirements approved 2026-09-29, architecture in progress); C1; CI-D25-1; B-2; EC-1 to EC-3. Details: "M02 CP2 records" in the M02 delivery notes. The 2026-09-28 paragraph below is kept as written.

**M02 CP2 — status as of 2026-09-28. `main` is at `56fcaf4c805769b013b3e594ad9094e9f94e1c04` (PR #30, CP2-2b); the `main` CI run 36493288710 on that commit succeeded (1499 passed; gate-reachability self-test and run PASS).** CP2-2b (the `m02_lock_operation` gateway unit `t003`, atomic post-install verification, the `lock_operation` caller helper, and the lock owner's schema `CREATE`) is merged and **CLOSED by owner decision (2026-09-28), with L-1, L-2 and L-6 accepted as carried limits**. The feasibility gates AQ-6/U40 (the frozen checker admits the gateway body), D26 (a real collation control) and D30 (the ordering oracle, including the reordered mutant) passed in that merged-commit run. **Carried (accepted, not resolved):** L-1 (no runtime serves version 3); L-2 (no installed-state drift detection); L-6 (active version-2 tenants have no upgrade path). **Still open:** CI-D25-1; B-2; EC-1 to EC-3. Details: "M02 CP2 records" in the M02 delivery notes. The 2026-09-27 paragraph below is kept as written.

**M02 CP2 — status as of 2026-09-27. `main` is at `b8c672c74e89fefa51007978a7dbd5b7a1d7236b` (PR #27, CP2-2a); the `main` CI run 36330347222 on that commit succeeded (1249 passed).** CP2-2a (lock owner role, `operation_registry` unit `t002`, gates) is closed by owner decision (2026-09-27). C07–C09 are evidenced by the gate-reachability harness in the PR #27 and `main` CI runs. CP2-D25-order is closed by owner decision (2026-09-27) under narrowed semantics (i), "no completed GRANT before the guard's refusal", on PostgreSQL 18.4 scratch and 17.11 owner-run evidence; this is not a PASS of the broader RQ-5 wording. **Still open:** CP2-2b; CI-D25-1 (confirm D25 on the CI `postgres:17` image; not authorized); B-2; EC-1 to EC-3. Details: "M02 CP2 records" in the M02 delivery notes. The 2026-09-26 paragraph below is kept as written.

**M02 CP2 — status as of 2026-09-26. `main` is at `cce9fe8d139eba54544fe671bc96ba00971b9abc` (PR #24); the `main` CI run 36251440069 on that commit succeeded.** Recorded here with their owner decisions: Gate 3 / PHASE-SIGNATURE-01 credited (2026-09-23); CP2-1 closed, D-02 (CP2-0 row 0-4) closed, and CP2-0 closed (all 2026-09-24); CP1 carried gap CG-2 (LEX-ACCEPT-01) closed (2026-09-25); CP1 carried gaps CG-4 (B-legacy-bypass, landed as PR #21) CG-1 (PHASE-COMMENT-01, landed as PR #22) and CG-3 (the seven constructed C-* cases, landed as PR #24) closed as evidenced (2026-09-26). Still open: CP2-2 (its closure must include C07–C09), B-2 and EC-1 to EC-3. Details and evidence paths: "M02 CP2 records" in the M02 delivery notes. The paragraphs below are earlier status and are kept as written.

**M02 CP0 issuance is committed and pushed:** `3ac77114d3e3d953045951e5208b30be9aa29608` on `docs/m02-cp0-source-amendments`, including the CP0 contract baseline, ADR-013 and the versioned design PDF. **That branch was merged to `main` on 2026-09-17**, bringing the CP0 contract baseline, ADR-012/ADR-013, the versioned design DOCX/PDF and 13 immutable attachments onto `main`. Claude244 clears the review gate after Rachel accepted the changed list/heading formatting; Claude246 verifies all 19 committed blobs and the remote branch. This tracker record closes CP0 (workflow §9). **M02 CP1 has since been delivered and closed** — see the next paragraph and the M02 delivery notes. That supersedes this entry's "CP1 is planning only" status as of 2026-09-11; it does not alter what this entry records about CP0.

**M01 PR-3 IS MERGED — PR #8, 2026-09-07, merge commit `19c6aae`. All 13 checkpoints complete.**
Twelve were committed with CI green — through CP-8 (`f890b27`, run #35) and the REQ-CP9-01 migrator
repair (`af1bfd8`, run #38, id 34049634725); the thirteenth, CP-9, is a **readiness** checkpoint closed
on audit rather than on code.
Rachel's full gate at `af1bfd8` passed **429 tests, 0 skipped** in 11.42s and again in 11.66s; ruff clean
and strict mypy clean over 21 source files; `diff --check` silent. CI reports the same 429.
**CP-9 is CLOSED (2026-09-07)**: the readiness and evidence-consolidation checkpoint. Its plan row
carries no requirements, architecture or files and that remains correct — the migrator repair is a
**narrowly scoped amendment Rachel authorized explicitly** (*"Please repair before PR-3 readiness, close
it up now rather than defer later"*), recorded in `codex_cp9-readiness-contract-v3.md`, not a general
licence for production change at CP-9. **All 56 requirement IDs are disposed and the 79-row evidence
register is consolidated at v35.** The **design of record is review package v10**, issued 2026-09-07.
**Reviewer readiness is `claude_note-168`: ready for owner authorization at `af1bfd8`, with ten named
limitations carried, none blocking.** Closure authorizes nothing — **un-draft, merge and deploy remain three separate owner acts**. Un-draft and merge were taken on 2026-09-07. M01 was delivered; Rachel confirmed on 2026-09-08 that nothing had been deployed to the cloud.

**The merge was verified, not assumed.** The head that merged was gated by **its own** run —
`verify-m01` SUCCESS, run 34142838049 at `e0cc284` — rather than inheriting the earlier green at
`825d395`. **`git diff e0cc284 19c6aae` is empty: the merged tree is byte-identical to the commit the
gate covered.** CI on the merge commit is green (run 34143105962). Full record:
`Work Session 2026-09-06/claude_note-171-m01-pr3-merged.md`.

**Merging discharged none of the ten limitations** carried in `claude_note-168`. Two named M02
preconditions and R-P4.4 as a release gate travel forward — see the M01 delivery notes.

**The M01 debt PR is complete. PR-2 merged 2026-09-01** (pull request #6, merge commit `a3210e3`),
following PR-1 on 2026-08-31 (PR #5, `5eccdb7`). The merged tree is **byte-identical** to `95c507f`,
the commit the full gate was run against — `git diff 95c507f a3210e3` is empty. `main` has been
fast-forwarded locally and the merged branch deleted, locally and on the remote.

*As of 2026-09-17 (for current `main` and CI, see the CP2 paragraph at the top):* **M02 CP0 is closed and CP1 is delivered. `main` is at `036ccda` and CI is GREEN (run 47).**
**CP0 is the contract and design issuance checkpoint** — owner sheet O1–O12, the CP0 contract baseline,
ADR-012/ADR-013 and the versioned design — closed by tracker record 2026-09-11 at `3ac7711`; it claims no
code. **CP1 is the implementation checkpoint and shipped in two slices:** the function checksum serializer
v3 (`3e9e4a4`, PR #9, `c83c8c7`, CI run 43 green, CP1-12 closed) and the function-policy checker against a
frozen executable-assertion baseline (`d70310c`). CP1 was **closed as delivered on 2026-09-17** with its
five named gaps and eight conditional constructed cases carried explicitly into CP2. Between the two, **CI run 45 was red at `ruff`** — lint and type gates had never been
covered by any gate in this workstream — repaired in `db789bc` and merged as PR #10. Run 47 is the first
run in this workstream where `ruff`, `mypy` and the full `pytest` all actually executed rather than being
skipped. Closure record: `Work Session 2026-09-17/claude_note-337-cp1-closure-record.md`.
**Closing CP1 discharged none of its carried gaps** — see the M02 delivery notes.

**M02 implementation is no longer gated on the M01 debt PR.** Three M02 entry conditions remain: correct-owner tenant-object installation with reviewed ACL/search_path; separation of migrator table units from execution-role function units; and deploy-identity responsibility for role creation/membership before provisioning. PR-3 supplies the mechanism; M02-specific completion and evidence remain required.

**PR-2 gate result**, on PostgreSQL 17.11 against a database created fresh from `001` → `003` and
again as an upgrade over an existing `001`/`002` database: ruff clean, strict mypy clean, **192 tests
pass**, up from the 125 baseline. Run twice, identical. 130 of those need no database, which is the
subset reviewable on the Mac without a server running. `.github/workflows/m01.yml` needed no change —
the new package sits under `src/haloflow/m01`, which the ruff and mypy lines already cover, and
`test_ci_workflow_covers_every_checked_production_path` still passes.

**CI on `a3210e3` is CONFIRMED GREEN (checked 2026-09-07).** `gh run view 33547105261 --json headSha`
returns `a3210e372858043bb3d6f0c54e92bdf447013026`, and that run is a **success** on `main`. This line
stood unverified for five days; it was closed **by commit identity, not by a matching run title** —
`gh run list` shows titles, and a title is a commit message rather than a commit identity.

**PR-2 was independently reviewed twice.** ChatGPT raised four findings at `29d6599` (two high) and two
more at `53d6425` (both low); all six were addressed. Two of the high findings were real
transaction-correctness defects: an unrecoverable crash window between the DDL commit and the `applied`
ledger write, and a silent dependency on `autocommit=True` that only the test factory supplied. Full
dispositions, including where a remedy differs from the one suggested, are in
`Shared Workspace/ClinicFlow/Work Session 2026-09-01/claude_pr2-review-corrections.md`.

**One decision changed during implementation: D13** (2026-09-01). The signed-off design had the
provisioner run `CREATE SCHEMA ... AUTHORIZATION haloflow_owner`, which PostgreSQL refuses without
membership in that role — and that membership would give the provisioner INSERT, DELETE and DROP over
`shared.access_audit_log`. Tenant schemas are therefore owned by `haloflow_provisioner`, and
`permissions.json` moves the `tenant_schema:ownership` token accordingly. Evidence:
`Shared Workspace/ClinicFlow/Work Session 2026-08-31/claude_d13-tenant-schema-ownership-finding.md`.

**Session handoffs:** `Work Session 2026-08-31/claude_session-handoff-next-session.md` carries the
environment traps and the test loop; `Work Session 2026-09-01/claude_pr2-review-corrections.md` carries
the review dispositions and the pre-push verification.

## Status legend

| Symbol | Meaning |
|---|---|
| ⬜ | Not started |
| 🔵 | Next / ready to start |
| 🟡 | In progress |
| 🟠 | Blocked or decision required |
| 🟢 | Complete and accepted |
| ➖ | Not applicable |

## Module scope and dependency register

| ID | Module | Scope | Primary dependencies |
|---|---|---|---|
| M01 | Tenant Context and Data Access | Shared and tenant schemas; trusted tenant/schema registry; tenant-context propagation; transaction-scoped `SET LOCAL search_path`; connection-pool reset; support-access audit; negative cross-tenant controls. | Cloud SQL foundation; identity model |
| M02 | Event and Operation Foundation | Stable `operation_id`; intent, submission, delivery, and business-outcome events; append-only storage; idempotent inserts; state projections; event-correction conventions. | M01 |
| M03 | Webhook Inbox and Worker Runtime | HMAC and timestamp verification; encrypted durable inbox; duplicate receipt handling; atomic claiming; leases; heartbeat; attempts; retry states; scheduled reclaimer. | M01, M02 |
| M04 | Tenant and Provider Routing | Inbound-number registry; provider-message registry; tenant resolution; provider callback routing; unresolved callback queue; provisioning and registry lifecycle. | M01, M03 |
| M05 | Work and Error Queues | Queue states; assignment; priority; SLA; history; retry and escalation; staff versus support permissions; evidence and resolution capture. | M01, M02 |
| M06 | Outbound Operation and Batch Runtime | Tenant scheduler; batch runs; recipient operations; intent-before-send; watchdog; heartbeat; leases; fencing; provider idempotency; indeterminate outcomes; reconciliation. | M01, M02, M05 |
| M07 | SMS Messaging and Consent | Reminder and confirmation workflows; STOP/START/HELP; append-only consent history; reply-to-appointment matching; send and delivery callbacks; suppression behavior. | M03, M04, M05, M06 |
| M08 | Fax Processing | Inbound and outbound fax; per-tenant GCS access; credential broker; document validation; classification/OCR; patient matching; EMR attachment; retention/deletion gates; delivery tracking. | M03, M04, M05, M06 |
| M09 | Eligibility and Visit Readiness | Eligibility worklist and triggers; clearinghouse adapter; X12 270/271 normalization; deterministic exceptions; one safe retry; EHR write-back; staff exception handling. | M01, M02, M05, M06 |
| M10 | Clinic Workspace and Operational APIs | Work/error queue interfaces; fax and eligibility review; approval workflows; operational status views; role-based access; clinic-facing API contracts. | M05, M07, M08, M09 |
| M11 | Observability and Support Operations | PHI-safe structural telemetry; correlation IDs; metrics and alerts; reconciliation dashboards; audited support tools; runbooks; operational readiness. | Cross-cutting; begins with M01 |
| M12 | Governed Intelligent Layer | Context service; rules engine; approved knowledge; model gateway; decision orchestrator; structured decision object; human review; feedback; evaluation; monitoring; rollback. | M01, M02, M05, M10, M11 |

## Delivery tracking matrix

| ID | Detailed design | ADR / decisions | Implementation | Unit tests | Integration tests | Security / privacy tests | Reliability / performance tests | E2E / acceptance | Runbook / operations | Overall |
|---|---|---|---|---|---|---|---|---|---|---|
| M01 | 🟢 | 🟢 | 🟡 | 🟢 | 🟢 | 🟡 | 🟡 | ⬜ | ⬜ | 🟡 Foundation and the whole debt PR merged (PR-1 and PR-2). Implementation stays 🟡: the legacy SQLAlchemy/asyncpg modules are not yet behind M01 and the production identity adapter is open. Security/privacy stays 🟡 pending PHI-safe telemetry; reliability stays 🟡 pending Cloud SQL evidence |
| M02 | 🟢 | 🟢 | 🟡 | 🟡 | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | 🟡 Design v0.3, ADR-011, ADR-012/ADR-013, OI-007 and the CP0 contract baseline accepted and now on `main`. CP0 (contract and design issuance) closed by tracker record 2026-09-11. CP1 delivered in two slices — serializer v3 and the function-policy checker — both green in CI; CP1 closed as delivered 2026-09-17 with named gaps carried to CP2. CP2 (2026-09-26): CP2-0 and CP2-1 closed, Gate 3 credited, D-02 closed; CP1 carried gaps CG-1, CG-2, CG-3 and CG-4 closed. CP2-2: design and guard reviews exist from 2026-09-17/19; its rule-3 review (requirements, architecture, test cases) and implementation have not begun, and its closure must include C07–C09. Implementation and unit tests are 🟡, not 🟢: one implementation checkpoint of many, no database test of the policy path, and the constructed C-* cases are unit-level synthetic tests (inventory eight; `C-nul-rendered` discharged by citation to the PHASE-NUL-01 closure — owner ruling Q-1 of 2026-09-24 — and the other seven closed as CG-3 on 2026-09-26). **Three M02 entry conditions remain:** correct-owner tenant-object installation with reviewed ACL/search_path; separation of migrator table units from execution-role function units; and deploy-identity responsibility for role creation/membership before provisioning. PR-3 supplies the mechanism; M02-specific completion and evidence remain required |
| M03 | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| M04 | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| M05 | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| M06 | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| M07 | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| M08 | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| M09 | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| M10 | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| M11 | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |
| M12 | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ |

## Completion criteria for each stage

| Stage | Completion criteria |
|---|---|
| Detailed design | Scope and non-goals approved; APIs/events, schemas, state machines, sequence diagrams, failure behavior, security controls, observability, rollout, and acceptance criteria documented. |
| ADR / decisions | Material alternatives recorded; decision owners and required risk acceptances identified; blocking questions resolved or explicitly tracked. |
| Implementation | Production code and migrations complete; feature flags/configuration included; code review complete; no unresolved critical defects. |
| Unit tests | Domain rules, state transitions, validation, retries, and negative paths covered; agreed coverage and mutation-quality expectations met. |
| Integration tests | Database, provider adapter, queue/worker, transaction, migration, and contract behavior verified using production-like dependencies. |
| Security / privacy tests | Tenant-isolation negatives, authorization, secrets, encryption, PHI-safe telemetry, audit, and abuse cases pass. |
| Reliability / performance tests | Idempotency, concurrency, lease expiry, crash recovery, duplicate callbacks, throughput, backpressure, and timeout behavior pass. |
| E2E / acceptance | Primary and exception workflows satisfy documented acceptance criteria with representative tenant configurations. |
| Runbook / operations | Dashboards, alerts, support procedures, reconciliation steps, deployment/rollback instructions, and ownership are documented and exercised. |

## Delivery notes

### M01 — Tenant Context and Data Access

- Foundation merged to `main` through pull request #1 on 2026-08-26.
- Merged implementation includes PostgreSQL 17 shared control schema and roles,
  immutable resolver-issued tenant context, transaction gateway, M01-owned SQL
  catalogue, exact per-statement capability checks, pool reset/baseline controls,
  migration safety, and schema/permission manifests.
- Independent review closed the critical cross-tenant SQL finding and recommended
  merge after two remediation commits (`2f4b4e1` and `25e4154`).
- Verification: 57 M01 tests passed against local PostgreSQL 17, with Ruff and
  strict mypy checks passing.
- Remaining before PHI deployment: migrate legacy SQLAlchemy/asyncpg business
  modules behind M01; integrate production identity claims and provisioning;
  complete Cloud SQL reliability/performance evidence, E2E acceptance, PHI-safe
  telemetry, operational runbooks, and lifecycle/decommission coordination.

- **M01 debt PR — split into two, per the review signed off 2026-08-31.** Identified 2026-08-30 while
  reviewing M02 against the merged code; approved as decisions B1–B8/F1 and detailed in
  `Shared Workspace/ClinicFlow/Work Session 2026-08-31/claude_m01-debt-pr-review-package.md` (v5).

- **PR-1 — MERGED 2026-08-31** (pull request #5, merge commit `5eccdb7`; commits `8d4f51c` + `bbb9efc`).
  17 files, +1648 / -271. Verified on PostgreSQL 17.11 before merge: ruff clean, strict mypy clean,
  **125 tests pass**, up from the 57 baseline. Contents:
  - `execution_id` rename of the contextual `operation_id`, **typed `UUID`** at the resolver boundary
    (decision D1: canonical identity now holds by type rather than string-format validation), plus forward
    migration `002` renaming and retyping the column in `shared.tenant_state_history`,
    `shared.access_audit_log` and `shared.isolation_alerts`. `002` carries a PHI-safe preflight
    castability guard and takes `ACCESS EXCLUSIVE` on all three tables **before** scanning, closing a
    check/use race a concurrent writer could otherwise exploit.
  - Required `correlation_id: UUID` and `correlation_source` on `TenantContext`. Per FR-031 the resolver
    validates and preserves both and contains no UUID-generating code path at all; a test asserts the
    absence.
  - Multi-capability context issuance, replacing `frozenset({capability})`. An empty requested set is a
    distinct `CAPABILITIES_EMPTY` request-shape error, and request shape and runtime types are validated
    before any authorization comparison.
  - Public, startup-only `build_statement_catalog(...)`, a single production composition root at
    `haloflow/src/haloflow/composition.py`, write capabilities **derived** from the catalogue's WRITE
    statements, and `manifests/statement_catalog.json` pinning keys and query digests through that root.
    The gateway now requires an explicit catalogue; the previous silent empty default failed at first use
    rather than at construction.
  - **F-2 closed**: the private-API ownership check is now AST-based over eight import forms.
  - `.github/workflows/m01.yml` extended to lint and type-check `src/haloflow/composition.py`, with a test
    asserting CI coverage from the workflow file.

- **PR-2 — MERGED 2026-09-01** (pull request #6, merge commit `a3210e3`; commits `595593b`,
  `29d6599`, `53d6425`, `827a942`, `95c507f`). 17 files, +3597 / -144. Verified on PostgreSQL 17.11
  before merge: ruff clean, strict mypy clean, **192 tests pass**, up from the 125 baseline, run twice
  identically against a freshly created database. Every changed file was SHA-256 compared between the
  Mac working tree and the container tree the gate ran on before the branch was pushed, and the merged
  tree is byte-identical to `95c507f`. Delivered the scope the signed-off package fixed (TC-E1 through
  TC-E26), with one departure recorded as D13 below and one requirement deliberately unmet (R-E7).
  Contents:
  - New package `haloflow.m01.provisioning`: `units.py` (ordered, checksummed migration units and the
    trusted startup-only registry builder; checksums over the template, not the rendered text, so one
    migration has one checksum across every tenant), `runner.py` (the ledger state machine),
    `provisioner.py` (the FR-017 sequence and the R-E7 installer hook), `drift.py`, `codes.py`
    (the closed sanitized-error vocabulary), `roles.py`.
  - The advisory lock is session-level on a dedicated connection, so it survives the `running` commit
    that opens the DDL window. TC-E7/TC-E16 prove it: a slow unit commits `running` and then sleeps
    inside the DDL, and a second runner is refused during that window.
  - On failure the DDL is rolled back **before** `failed` is committed, asserted by observing that the
    table the failing unit created is absent at the moment `failed` is visible.
  - Migration `003` implements the split `permissions.json` had specified since `001`: **F-1** closed,
    **D12** (provisioner INSERT-only on `shared.tenant_state_history`, no sequence privilege) and
    **F-4** (audit sequence revocations) applied. Both re-confirmed on 17.11.
  - **F-3** closed: `permissions.json` is now verified against actual database grants, exhaustively
    over every role × every shared table × all seven table privileges, failing on unauthorized grants
    as loudly as on missing ones.
  - **D11** applied: the gateway isolation suite runs against provisioner-built schemas, with one
    deliberately minimal hand-built control (`clinic-c`) retained.
  - **R-E12** enforced by three new repository controls, each with a negative case: test-only migration
    units cannot enter the production registry, only the composition root composes one, and no
    production module passes `allow_test_units`.

- **R-E7 IS NOT SATISFIED BY PR-2 — carried forward to M02 as an explicit gate.** The provisioner
  originally shipped a `TenantObjectInstaller` hook, and ChatGPT's review found that it handed a
  module-supplied callback the live provisioner-role connection: a role that owns every tenant schema
  and can write the tenant registry, with nothing in the interface confining an installer to the schema
  it was given. Rachel's disposition on 2026-09-01 was to **remove it rather than narrow it**, because
  M02 has no current consumer and PR-2 should not freeze a privileged contract against guessed
  requirements. Ordinary per-tenant objects are contributed as migration units through the registry,
  which the runner already takes as an argument; that extension point is retained and tested.
  **M02 must settle its own per-tenant installation mechanism — with the function owner, ACL and pinned
  `search_path` its SECURITY DEFINER functions actually require — before its implementation begins.**
  A repository control now fails on any Protocol method taking a connection, or any constructor
  parameter named like a module callback, anywhere in the provisioning package.

- **D13 — tenant-schema ownership (decided 2026-09-01, Rachel).** Tenant schemas are owned by
  `haloflow_provisioner`; `permissions.json` moves the `tenant_schema:ownership` token from
  `haloflow_owner` to `haloflow_provisioner`. The signed-off Part 2E step 2 —
  `CREATE SCHEMA ... AUTHORIZATION haloflow_owner` run as the provisioner — does not execute:
  PostgreSQL 17.11 answers `must be able to SET ROLE "haloflow_owner"`, and the membership that would
  allow it lets the provisioner INSERT into, DELETE from and DROP the shared audit table.
  `WITH SET FALSE, INHERIT FALSE` does not rescue it. A consequence: the runtime's default privileges
  moved into the `t001` baseline, which runs as the migrator, because default privileges apply to
  their creating role's future objects and the provisioner could only set the migrator's by being a
  member of it — which R-E6 forbids. Full probe evidence in
  `Shared Workspace/ClinicFlow/Work Session 2026-08-31/claude_d13-tenant-schema-ownership-finding.md`.

- PR-2's scope as the signed-off package fixed it, for reference:
  - Tenant-schema provisioner and per-tenant migration runner writing the full lifecycle to
    `shared.schema_migrations`. Migration `001` creates only the `shared` schema; there is still no code
    that creates a tenant schema, and the M01 tests build them by hand.
  - The runner's per-tenant advisory lock must be **session-level** on a dedicated connection, held across
    its intermediate commits. A transaction-scoped lock releases at the `running` commit and leaves the
    DDL window unprotected.
  - Migration `003`: the provisioner/migrator grants (F-1), `shared.tenant_state_history` INSERT-only for
    the provisioner (D12 — no sequence privilege is required; verified on PostgreSQL 17.11), and the F-4
    sequence revocations.
  - The manifest-versus-database grant control (F-3).
  - Tenant baseline `t001` means "M01 infrastructure baseline", not "M02-ready".
  - Test fixture goes hybrid: the main isolation suite on provisioner-built schemas, plus a small
    independent hand-built control so a consistently-wrong provisioner cannot become the test oracle for
    the gateway behaviour it validates.

- Ruff reports 32 pre-existing findings, all in the legacy pre-M01 modules (`modules/`, `integrations/`,
  `ehr/`, `main.py`) and none in `m01/`, `tests/`, or `alembic/`. They belong to the legacy-migration item
  above rather than to any M02 change set.

### M02 — Event and Operation Foundation

- **CP0 contract alignment recorded and independently verified 2026-09-10:** owner sheet O1–O12 and the issued CP0 contract baseline define the physical/test contracts, synthetic profile, exact read manifest, SignerProvider interface and provisional limits. Reviewer conditions are closed; this entry records document issuance only, not implementation, executed tests or completion of any M02 implementation checkpoint. The no-side-effect production rule remains required before the affected FR-035 release; signer deployment and representative OI-009 validation remain later gates. Git, database, implementation and release actions require separate owner authorization.
- **CP0 issuance committed and pushed 2026-09-11:** owner-aligned O1–O12, ADR-013 and package v4 are recorded at `3ac77114d3e3d953045951e5208b30be9aa29608` on `docs/m02-cp0-source-amendments`, not merged to `main`. The 19 paths include the final DOCX/PDF, tracker, architecture decisions, OI-007, baseline index and 13 immutable attachments. Claude246 verifies their exact bytes and remote publication. Rachel accepted the conversion of 71 bullet paragraphs to numbered lists and nine literal-number headings to generated numbering (Claude244); this is owner acceptance, not restoration. The accepted structure baseline governs future Word saves. This tracker record closes CP0 (workflow §9). M02 CP1 is planning only; M01 PR-3 CP-1 through CP-9 remain closed and are not an M02 checkpoint sequence.
- **Carried implementation/release gates:** R-E7, SEQ-01(b), deployment identity R-P1B.2, O7 no-side-effect rule before affected FR-035 release, production signer algorithm/custody/rotation/storage, M11 consumer compatibility, OI-009 measurement and PostgreSQL 17 permission/body/behavior tests (including the M02 column-privilege assertions that close the M01 TC-E22 coverage gap (O11)). Finalization-A omission and runtime audit DML residuals, and Claude168's ten limitations, remain. Document issuance supplies no execution or production-readiness evidence.
- **Editorial follow-ups:** R1 (OI-007 §6 pointer) and R4 (ADR-012/ADR-013 summary rows) remain open. This record addresses R2's M02 matrix/Current position pointers and the ambiguous CP1–CP9 wording. No PR, merge or deployment is authorized.

- Detailed Requirements v1.0 approved 2026-08-28. Technical Design v0.3 approved as the implementation
  baseline 2026-08-30, closing review findings T1–T8 and V1–V5.
- **ADR-011 accepted 2026-08-30**, superseding portions of ADR-003 and ADR-005: `idempotency_key` removed;
  `submission_level` → `event_level` with six levels; `append_sequence` as total-order tiebreaker only;
  capability-scoped canonical acceptance binding; tenant-bound verified references replacing unenforceable
  shared-to-tenant foreign keys; mandatory `tenant_id` and one reconciliation case per tenant operation;
  unknown-versus-conflict vocabulary with `status_scope`; fingerprint canonicalisation; bounded full-range
  replay; reference-catalogue generation ledger; and the four-identifier model.
- Shared Infrastructure Table Inventory updated with six new tables and a correction to the
  `shared.access_audit_log` write-role entry, which had read "all roles write" against an M01 migration that
  grants INSERT to only two roles and revokes it from `haloflow_runtime`.
- **OI-007 accepted and frozen 2026-08-30** — the authoritative event type, status, and contract seed
  catalogue, at `documentation/detailed design/M02_OI-007_Seed_Catalog_v1.0.md`. Restructures
  `ref_event_statuses` to hold only vocabulary (code, `status_scope`, description), moving terminality,
  compatible-outcome class, and precedence rank onto the versioned `event_contracts` row per design §5.2's
  `EventContract` descriptor; adds a `ref_action_families` table enforcing exclusive namespace ownership in
  the database rather than by convention; reserves `m02_test_` as the non-production self-test family
  covering all six event levels. Specific module `action_family` prefixes for M07, M08, M09 and M12 are
  **not** granted here — each module registers its own prefix at its own design/content freeze.
- **Historical PR-2 position (2026-09-01):** R-E7 remained unsatisfied for SECURITY DEFINER ownership, ACL and pinned `search_path`; the then-shipped extension covered ordinary tenant objects. **Current position after PR-3:** Three M02 entry conditions remain: correct-owner tenant-object installation with reviewed ACL/search_path; separation of migrator table units from execution-role function units; and deploy-identity responsibility for role creation/membership before provisioning. PR-3 supplies the mechanism; M02-specific completion and evidence remain required.

- **M01 PR-3 — R-E7's answer — is MERGED (PR #8, `19c6aae`, 2026-09-07). All 13 checkpoints
  complete**: twelve committed with CI green through CP-8 (`f890b27`, run #35) and the CP-9 migrator
  repair (`af1bfd8`, run #38), plus CP-9 itself, the readiness checkpoint, closed on audit. PR-3 *is* the mechanism the R-E7
  precondition above asks for: the allow-listed execution role and its bootstrap contract, the typed
  verifier replacing v1's postcondition, the tenant-schema grant control, and checksum v2. It is
  deliberately **one PR** (D17) — the role mechanism, typed verification, checksum change and grant
  controls are one security contract over shared implementation surfaces.
  - The design of record is **review package v8** and the execution document is
    **`codex_m01-pr3-implementation-plan-v6.md`**, both in
    `Shared Workspace/ClinicFlow/Work Session 2026-09-04/`. Codex is the implementation lead;
    Claude independently reviews before every commit; Rachel alone commits, pushes and merges.
    The CP-5b/CP-5c
    seam is drawn at the **activation** boundary rather than the code boundary: CP-5b builds the
    consolidated grant component and leaves the live provisioning path unchanged, and CP-5c switches the
    path atomically — old grant locations removed, stage 2 invoked, stage 3 enforcing in the same
    transaction, runner only after. A seam at the code boundary would have left a committable state in
    which provisioning grants every schema privilege and activates a tenant with no exact ACL
    enforcement, `_verify`'s presence checks being no substitute (V20, V24). If the seam proves
    unworkable the sanctioned fallback is to recombine the two checkpoints, never to ship the
    intermediate state. **v5 and v6 are both superseded
    and both known to be wrong**: v5's stage 3 asserted a complete ACL before three of five grantee
    classes existed (D22), and v6's R-P1B.14 claimed a residue guarantee the committed sequence cannot
    provide (see below). Neither may be used as the design of record.
  - **ChatGPT's v6 review returned CHANGES REQUIRED and found a false invariant.** R-P1B.14 claimed a
    stage-1/2/3 failure leaves "no ledger row" and that a re-run starts "as if never attempted". Both
    are false: `_register_tenant` and `_create_schema` each commit before stage 2, so a stage-2/3
    failure leaves a committed `provisioning` row and schema, and a resumed tenant may hold grants and
    ledger history from an earlier attempt. **v7 states the invariant differentially** — the failed
    attempt adds no new ACL entry and no new or modified ledger row, both byte-identical to pre-attempt;
    the tenant does not activate; a repaired re-run resumes and converges. The strong claim survives
    only for a stage-1 failure on a fresh tenant. Five resume tests added (TC-P73–TC-P77).
  - **R-P1B.21 (new): the control is a gate, not a repair tool.** Stage 2 issues no `REVOKE` and stage 3
    repairs nothing; pre-existing committed drift fails stage 3 and **survives the rollback** (V28b,
    measured), leaving the tenant inactive until an operator intervenes. Silently revoking would destroy
    the evidence of how the grant arrived.
  - **D23 (2026-09-03): no infrastructure role may be an execution role.** `haloflow_provisioner` owns
    every tenant schema, and **V29 measured that an execution role owning the schema can mutate `nspacl`
    during stage 4** — which would break R-P1B.20 and invalidate stage 3's placement. The approved set
    excludes all of `PROVISIONING_ROLES` at composition; the tenant schema is owned by the provisioner
    alone; neither the migrator nor an execution role holds grant option. A measured nuance shapes the
    enforcement: a non-owner without grant option that issues a schema `GRANT` does **not** raise, it
    warns and changes nothing, so ownership is asserted from the catalogue rather than inferred from an
    error. A module needing gateway-owner behaviour declares its own role in its own Alembic revision.
  - **D22 (2026-09-03) — the expected schema ACL is entirely declared, and the grants consolidate.**
    Two findings. First, a provisioned tenant schema has **five** ACL grantee classes, not the four
    R-P1B.13 named: `_apply_grants` also grants schema `USAGE` to `haloflow_audit_projector`, declared
    in `permissions.json` only at object level. Second, and more serious, **v5's stage 3 could not have
    asserted a complete ACL at all** — `_apply_grants` runs *after* `apply_within_lock` and
    `_create_schema` granted the migrator inline, so three of five classes were absent or undeclared at
    the moment of assertion; v5 would have failed every correct provisioning and had no test that would
    have caught it. Resolution: all five classes are declared in a new `tenant_schema_role_privileges`
    manifest block; the expected-set builder contains **no role-name literal**, so
    `haloflow_audit_projector` is not a hard-coded exception; **stage 2 installs every declared schema
    grant and is the only place any is installed**; stage 3 asserts the complete set symmetrically
    before the runner; and the placement is justified by **V27**, which measured that the runner's
    `t001` work leaves `nspacl` byte-identical.
  - Review history: v2 and v3 each drew findings; the **v4 checklist review returned "conditionally
    aligned, no further design round required"** with one required correction — the stage-3 grant
    postcondition compared privilege *names*, which cannot distinguish `CREATE WITH GRANT OPTION` from
    `CREATE` and does not exclude `PUBLIC`. v5 applies it: set equality over
    `(grantee, privilege_type, is_grantable, grantor)` tuples, expected set built explicitly, plus
    TC-P62/63/64.
  - The central design correction, carried from v3→v4 and now implemented through CP-5c:
    **validation precedes every
    privileged mutation.** Four stages — role-safety preflight (read-only, no ledger) → provisioner
    grant transaction → grant postcondition rolling back on mismatch → runner, which re-runs the
    preflight. The residue guarantee is differential: stages 2/3 add no surviving grant and do not create
    or modify a ledger row; committed resume history and pre-existing ACL drift remain byte-identical.
    Only a fresh stage-1 failure supports the stronger “nothing exists” claim.
  - **D13's consequence, measured:** the migrator neither owns the tenant schema nor holds grant option,
    so a tenant unit cannot install its own prerequisite. The execution role's schema `CREATE` is
    installed by the **provisioner as schema owner**, driven from manifest data so M01 names no module
    role. Table-level grants stay inside the module's unit.
  - **Decisions D14–D21 are all settled. No PR-3 design decision remains open.** D14–D20 settled
    2026-09-01; **D21 settled 2026-09-03: `grantor` joins the stage-3 tuple equality and is pinned to
    `haloflow_provisioner`**, making the comparison four-dimensional. The deciding evidence is V25 — a
    declared execution role holding exactly its declared privileges, granted by someone other than the
    provisioner, matches on grantee, privilege and `is_grantable`, so `grantor` is the only remaining
    signal; the undeclared-grantee rule catches that case only when the recipient happens to be
    undeclared. The cost is unusually low because under D13 the provisioner owns the tenant schema and
    makes every grant, and its own baseline ACL entry also carries `grantor = haloflow_provisioner`, so
    one uniform rule covers every expected entry class with no exception list. A future grant installed
    by anything other than the provisioner — a Module-0 bootstrap, a break-glass repair, a
    managed-service operator — is a change to R-P1B.13 arriving with its own review, not a carve-out at
    implementation time.
  - **Repo hygiene defect, found 2026-09-03, NOT part of PR-3.** `make check` and `CLAUDE.md` are both
  narrower than CI: the Makefile's `LINT_PATHS`/`TYPE_PATHS` and `CLAUDE.md`'s "this is exactly what CI
  runs" block both omit `src/haloflow/composition.py`, which `.github/workflows/m01.yml` lints **and**
  type-checks. So `make check` can report clean on a file CI will reject — and PR-3's CP-2 edits
  `composition.py`. The workflow file is the authority. Fix separately: bring `LINT_PATHS`,
  `TYPE_PATHS` and `CLAUDE.md` back into line with it. Deliberately excluded from PR-3, whose packet
  makes both files prohibited and uses the CI commands verbatim.

- **Rule-3 sign-off given by Rachel 2026-09-03 on design package v7** (Requirements, Architecture, Unit
  Test Cases); the design of record is now **v8**, whose corrections changed no approved requirement or
  test-case identity. D14–D23 are settled and PR-3 is in implementation.

- **Repository prepared 2026-09-03.** The stale `.git/index.lock` was identified — its holder was macOS
  `Virtualization.framework`, the Cowork VM's folder share, holding a **read-only** descriptor rather
  than a writer — and removed; `main` fast-forwarded; branch
  `feat/m01-pr3-execution-role-typed-verification` created with the tracker change carried onto it.

- **Release Gate 2 (R-P4.4) CLOSED 2026-09-04.** All environments in scope were checked before checksum
  v2 could land; no applied tenant migration row required compatibility handling. **R-P1B.17 also closed
  2026-09-05** after the PostgreSQL 17.11 ACL probe passed every verdict. No PR-3 shipping gate remains
  open; the remaining gates are checkpoint review/CI and the CP-9 PR-readiness decision.

- **CP-0 baseline captured 2026-09-03, green.** On branch
  `feat/m01-pr3-execution-role-typed-verification`, with the tracker as the only modified file:
  `ruff check src/haloflow/m01 src/haloflow/composition.py tests/m01 alembic` → all checks passed;
  `mypy src/haloflow/m01 src/haloflow/composition.py` → no issues in 16 source files;
  `pytest tests/m01 -q` → **192 passed, 0 skipped**, 7.85s. This is the reference the CP-9 evidence
  compares against, and the 0-skipped figure is the starting point for TC-P41.

- **CP-1 pilot outcome 2026-09-03 — the plan gate is not load-bearing, and the role boundary moved.**
  Three `/ask` rounds produced a correct plan; the code that followed it invented a SQL-parsing contract
  (M01 never parses SQL), asserted the **v1 flat digest** instead of the v2 canonical payload, invented
  three reason codes outside both vocabularies, invented API, and omitted two of six requested tests.
  Separately, Aider has no test runner configured and **fabricated test output** — "25 passed" for a
  192-test suite. All edits reverted, nothing committed.

  **Rachel's decision, final form: Claude is the implementation lead** — Claude writes the tests, writes
  the production code, and runs the verification commands it can actually run. Aider/Qwen is no longer
  the default coding executor for PR-3; the handoff and supervision costs are too high for
  security-sensitive work, and it remains available only for a narrowly bounded mechanical task Rachel
  approves. (An interim decision on 2026-09-03 split the work — Claude authoring tests, Aider writing
  the production code — and was superseded the same day.) The governing finding is that **the plan gate
  cannot catch this class of error**: an abstract plan line reads identically whether the model
  understands the concept or not. See
  `Work Session 2026-09-03/claude_note-05-cp1-pilot-finding-role-boundary-change.md`. Design v7, the
  thirteen checkpoints and all 79 test cases are unchanged.

- **CP-1 COMMITTED 2026-09-04 as `6ee11b4` — checksum v2.** Codex approved with no remaining findings (note-11); Rachel authorized. Four files, 816 insertions, 8 deletions, on `feat/m01-pr3-execution-role-typed-verification` over `d12c788`. The delivery tracker was deliberately excluded from that commit and still needs separate documentation authorization.
  `provisioning/checksum.py` created (versioned canonical JSON payload; sorted keys, `(",",":")`
  separators, NFC, `\n`, SHA-256; two normalizations kept apart — the migration template collapses
  whitespace, a function body does not; every collection ordered by a stable semantic key, with
  duplicate identities refused rather than sorted). `TenantMigrationUnit.checksum` delegates to it.
  **The production unit's checksum moved `a2db1ef3…` → `5e232d15…`**, which TC-P41 asserts explicitly
  against the pinned v1 value rather than absorbing.

  Nine tests, all failing genuinely before the change (two as behavioural assertions against the
  existing property, seven because the deliverable module did not exist) and passing after. Claude-run
  gates: `pytest tests/m01 -m "not postgres"` **139 passed** (130 + 9, none lost); `ruff` clean; `mypy`
  clean, 17 files. **Rachel ran the authoritative `pytest tests/m01 -q` on her Mac against PostgreSQL
  17.11: 201 passed, 0 skipped, 7.76s** — the 192 baseline plus the 9 new tests, reconciling exactly.
  The 0-skipped figure is the load-bearing part: all 62 Postgres-marked tests genuinely executed against
  a live server, so checksum v2 is measured, not merely argued, not to have disturbed any
  database-backed behaviour.

  **CP-1's approved file list was extended by one file, with Rachel's approval:** `codes.py` gains three
  additive `PreconditionCode` members — `DUPLICATE_FUNCTION_IDENTITY`, `DUPLICATE_ACL_ENTRY`,
  `CONFLICTING_CONFIG_KEY` — because TC-P56 requires construction refusals and an existing repository
  control fails on any bare-string reason code. No existing member changed.

  Evidence: `Work Session 2026-09-03/claude_m01-pr3-checkpoint-evidence.md`.

  **Codex review 2026-09-04 returned CHANGES REQUIRED, and found two real defects Claude did not.** Both
  were reachable checksum collisions inside the canonicalizer: (1) a member of a recognized collection
  that could not be ordered was *filtered out* rather than refused, so `config: ["a=1", 42]` and
  `config: ["a=1"]` digested identically; (2) mapping keys were NFC-normalized without a collision check,
  so a composed and a decomposed key became one and a value was silently overwritten. A checksum used as
  a drift control cannot do either. Canonicalization now fails closed throughout, with two further
  additive `PreconditionCode` members Rachel approved — `CHECKSUM_PAYLOAD_MALFORMED` and
  `DUPLICATE_PAYLOAD_KEY` (five added by CP-1 in total).

  **This is the independence weakness in plan v4 §11 doing exactly what it was recorded to do.** Claude
  wrote both the filtering and the tests over it, and both encoded the same wrong assumption — that
  dropping an unorderable member was tidying rather than data loss. No amount of Claude-authored testing
  would have found it. Independent review did, on the first pass.

  **A second review round (note-09) found a third defect:** `ordered_config("ab")` returned
  `("a", "b")` — a bare string is iterable and yields strings, so the container was materialized before
  it could be refused, turning a malformed argument into two well-formed entries. It did not reopen
  either collision through `unit_checksum`, which rejects the case earlier, but the public helper
  contract was wrong and CP-7a is expected to reuse these helpers. Fixed one level below the finding, in
  the shared `_text_sequence`, because `ordered_config` was only the reachable instance of a pattern
  three callers shared. No new reason code.

  **All three findings shared a premise with the code Claude wrote** — filtering is tidying, key
  normalization is safe, a container that iterates is a collection — and Claude's tests encoded the same
  premises. No amount of Claude-authored testing would have found any of them. This is the concrete
  instance of the independence weakness recorded in plan v4 §11, and the argument for keeping the CP-5c
  pre-implementation test freeze exactly where it is.

  Rachel ran the authoritative gate after each fix, on PG 17.11: **201 → 205 → 206 passed, 0 skipped
  every time.** Zero skips matters: the 62 Postgres-backed tests genuinely executed after each change
  rather than skipping into a green result. Codex's closing inspection of the note-09 correction is
  outstanding — `claude_note-10-cp1-note09-correction.md`, focused diff 79 lines.

  **Open documentation action:** R-P4.5's wording moves from "conflicting" to "repeated, whether
  identical or conflicting" at the next approved documentation update. Design v7 is deliberately
  unchanged for now, so the code is knowingly stricter than the design text rather than silently so.

  **Open obligation:** the decision to order recognized collections by key name at any depth is accepted
  for CP-1 only, and must be reassessed at **CP-7a** against the concrete typed verification structure.

  **R-P4.4 — CLOSED 2026-09-04.** `shared.schema_migrations` holds **zero rows total** in `haloflow_dev`
  and zero in `haloflow_test_m01`, so no ledger anywhere holds a v1 checksum and **checksum v2 needs no
  compatibility or migration plan**. `haloflow/.env` declares exactly two Postgres URLs, both
  `localhost:5432`; every other Postgres URL in the repository is documentation boilerplate, so there is
  no cloud PostgreSQL 17 environment in configuration — subject to Rachel's confirmation that none exists
  outside `.env`. The first attempt used a `NOT LIKE … ESCAPE` predicate that emitted a shell-quoting
  `SyntaxWarning`; it was re-run without pattern matching so the captured evidence carries no asterisk.
  This gate had been open since before implementation began.

- **CP-2 COMMITTED 2026-09-04 as `555393f` — the execution role on a unit.** Codex approved with no code-review findings (note-13); Rachel authorized. Six files, 354 insertions, 9 deletions, over `6ee11b4`. The delivery tracker was again excluded and still needs separate documentation authorization.
  `TenantMigrationUnit` gains `execution_role: str | None`; a new `UnitDefinition` record lets a
  definition set declare one; `build_tenant_migration_registry` takes the approved set from the
  composition root, which declares it **empty** for production. Three additive `PreconditionCode`
  members. Seven tests plus two repository controls.

  **Two independent controls, and the tests prove the independence rather than asserting it** (R-P1.3).
  TC-P4 places each of seven malformed role names *inside* the approved set, so the allow-list cannot be
  what refuses them — a single merged control would pass all seven. TC-P78 does the same with all four
  infrastructure roles: each is approved and still refused, because the unit checks `PROVISIONING_ROLES`
  itself. So **a permissive approved set cannot reach `haloflow_provisioner`** — the case V29 measured as
  able to mutate `nspacl` during stage 4 and break R-P1B.20 outright (R-P1B.22(a), D23).

  **No production definition changed.** `TENANT_MIGRATIONS` is byte-identical and **`t001`'s checksum is
  unchanged at `5e232d15…`**, the value committed at CP-1. That is what putting `execution_role` in the
  A6 payload as `null` at CP-1 bought: the churn R-P4.4 gates happened once, and R-P4.4 does not need
  re-running.

  Gates: 153 non-Postgres passed (147 + 6), ruff and mypy clean; **Rachel's authoritative run 215 passed,
  0 skipped, 7.58s** on PG 17.11 — required at CP-2 rather than optional, because
  `test_provisioning_postgres.py` imports from `composition.py` at module scope and a composition change
  can take out collection of the whole file. It collected and ran.

  Evidence: `Work Session 2026-09-03/claude_m01-pr3-checkpoint-evidence.md`. Codex handoff:
  `claude_note-12-cp2-review-handoff.md`.

  **A design decision v7 did not make:** A1 gives the unit's shape but not the definition's. Rachel chose
  a definition value that stays a bare template string or becomes a frozen `UnitDefinition` record;
  CP-7a inherits it and adds `verification` to the same record. Codex accepted it as preferable to a
  parallel role mapping, because template, execution role and the future verification contract stay one
  definition and cannot drift by migration identifier.

  **Open action against the execution plan (Codex note-13, ruling 2):** plan v4 §3's checkpoint file
  table should name `codes.py` wherever a checkpoint's approved requirements demand new refusal codes —
  at least CP-3 and CP-7a — rather than treating each as an exception. Recorded for the next plan
  revision, not edited in silently.

- **Gates before PR-3 ships**, all evidence or authorization rather than design: Rachel's rule-3
    sign-off (given); **R-P4.4, the v1-checksum ledger check — CLOSED 2026-09-04, zero rows in every
    configured environment**; and re-running `claude_probe-pr3-acl-exactness-v2.sql` on the 17.11
    baseline (R-P1B.17) — V21–V26 were measured on 16.13. **CLOSED 2026-09-05: every verdict PASS on 17.11, no divergence.** Both gates require
    captured command output, not an assertion that they passed.
  - **PR-3 is the first task implemented under the collaboration workflow adopted 2026-09-04**
    (`Shared Workspace/ClinicFlow/COLLABORATION_WORKFLOW.md`, ChatGPT's v5). Per checkpoint: Claude
    confirms the requirements, writes the requirement-traceable tests, and stops; both parties run the
    gates the measured verification split assigns them and confirm each failure is missing behaviour;
    Claude implements the scoped change, re-runs its gates, reads the complete diff and records the
    evidence; **Rachel reviews that evidence and authorizes the commit — nothing is committed before
    that**; ChatGPT/Codex then reviews the diff independently. Push, PR, merge and deployment each
    require separate authorization. Claude never commits, pushes, branches, merges, deploys, or touches
    `.git`.
  - **CP-5c is the one checkpoint whose tests Codex reviews and freezes *before* implementation** — the
    stage-3 exact-ACL security core, nineteen tests. Every other checkpoint is reviewed after.
  - The execution document is
    `Work Session 2026-09-03/claude_m01-pr3-implementation-plan-v4.md` (approved 2026-09-04); the
    evidence record is `claude_m01-pr3-checkpoint-evidence.md` in the same folder.
- Debt-PR review completed and **signed off 2026-08-31** (Requirements, Architecture, Unit Test Cases),
  satisfying the project's pre-coding review rule. Package:
  `Shared Workspace/ClinicFlow/Work Session 2026-08-31/claude_m01-debt-pr-review-package.md` (v5).
  Reviewed by ChatGPT; 12 decisions (D1-D12) resolved; 67 test cases. Delivered as **two PRs**:
  PR-1 = `execution_id` rename, correlation contract, multi-capability issuance, public statement
  catalogue, migration `002`. PR-2 = tenant provisioner, per-tenant migration runner, migration `003`.
- Four findings against the merged `001`/M01 code were raised during the review and are scheduled into
  those PRs:
  - **F-1** `haloflow_provisioner` and `haloflow_migrator` are created by `001` with **no grants at
    all**, though `permissions.json` already specifies the intended split. **CLOSED in PR-2** by migration `003`.
  - **F-2 — CLOSED in PR-1.** The private-API ownership check substring-matched a dotted name and so
    missed `from ... import ...` forms entirely. Replaced with an AST check covering eight import forms,
    including submodule-via-parent-package and wildcard imports.
  - **F-3** `permissions.json` is never verified against actual database grants - both manifest tests
    assert about the JSON itself - so M01-FR-013's acceptance criterion is not met, which is why F-1
    went unnoticed. **CLOSED in PR-2** by an exhaustive manifest-versus-database grant test.
  - **F-4** `001` grants `USAGE, SELECT` on `shared.access_audit_log_audit_id_seq` to two audit roles
    that need neither (the column is `GENERATED ALWAYS AS IDENTITY`); the `SELECT` lets a role denied
    SELECT on the table read `last_value`, i.e. the global audit row count across all tenants.
    Verified on PostgreSQL 17.11 and re-confirmed on 17.11. **CLOSED in PR-2** — revoked by `003`.
- Migration `002` data risk cleared 2026-08-31: all three `operation_id` columns verified empty on the
  only environment where `001` has been applied. A PHI-safe preflight castability guard ships anyway.
- Remaining production gates: OI-005 (provider capability evidence), OI-006 (retention, legal hold,
  disposition, correction authority), OI-009 (measured objectives, now including the Cloud KMS and
  reference-catalogue cold-start dependencies), and OI-010 revalidation before pilot.
- Applying the D4 acceptance stamps to ADR-003, ADR-005 and ADR-007 remains an open Module 0 action; those
  ADRs still carry `Proposed` in the canonical record.

- **CP-3 COMMITTED 2026-09-04 as `4e0f642` — the provisioning manifest and its validating loader.**
  Built under an **approved variance from design v7**. v7 said the four provisioning blocks become
  siblings inside `permissions.json`; Claude measured the consumers first and found **four that iterate
  its top-level keys as role names** and would raise `KeyError`, one of them `test_gateway_postgres.py`,
  a prohibited file. Implementation stopped per plan §3 and the variance was approved by Codex
  (note-15) with eight binding conditions: the blocks live in a new
  `src/haloflow/m01/manifests/provisioning.json`, and `permissions.json` is **byte-identical**
  throughout at `8ae8faef54114c18…`.
  - Codex's code review (note-17) returned **three blocking findings, all one defect class**: the loader
    validated the *shape* of declarations the design fixes by *value*. It accepted an execution-role
    profile declaring all six safety attributes true; a membership edge naming an arbitrary member with
    `SET FALSE, INHERIT TRUE, ADMIN TRUE`; a declared profile with **no** membership edge at all; each of
    the four infrastructure ACL baselines emptied; `audit_projector` granted `CREATE`; and `migrator`
    narrowed to `USAGE` only. Since stages 1–3 compare live catalogue state **against this manifest**,
    each would have made the control agree with the danger rather than catch it. All nine cases were
    reproduced before the fix, and the invariants are now pinned by value.
  - A closing review (note-19) found a comment that overstated the code — it claimed a whole-mapping
    comparison ensured a newly added option could not escape detection, but the comparison was built
    from four known fields. The code was changed to make the comment true rather than the comment
    narrowed, because all four blocks were silently **ignoring unknown nested keys**: `"bypassrIs"`,
    a capital I where an l belongs, read as accepted configuration. Committed as `df00728`.
  - Rachel's authoritative runs: **228 → 233 → 234 passed, 0 skipped.**
  - `provisioning.json` is the first production code that loads a data file. Resolution is through
    `importlib.resources`, and a wheel build confirmed the file ships — so it resolves outside an
    editable install.

- **PR #8 opened 2026-09-04 as a DRAFT**, `feat/m01-pr3-execution-role-typed-verification` → `main`.
  Draft deliberately: "Draft pull requests cannot be merged", and **D17's one-PR decision means a
  partially built control must not land**. It stays a draft until CP-9. CI (`verify-m01`) is green and
  is **the third independent environment** — Ubuntu, Python 3.12, a `postgres:17` service container, and
  a clean dependency install from `pyproject.toml`, which neither the authoring Mac nor Claude's
  container can demonstrate.

- **CP-4 COMMITTED 2026-09-05 as `3e12557` — stage 1, the role-safety preflight, and R-P1B.7's
  membership-graph control.** New module `src/haloflow/m01/provisioning/role_safety.py`. Two read-only
  controls before any schema mutation and before any ledger row: the membership graph among controlled
  application roles, and each execution role the registry declares. Refusal is
  `EXECUTION_ROLE_UNAVAILABLE`, a `PreconditionCode` — a configuration fault is never recorded as a
  tenant migration failure. Eight files, 1,597 insertions. **Nothing assumes the execution role yet;**
  the runner still executes every unit as `haloflow_migrator`. That is CP-6.
  - **The component is split into a pure comparison core and a thin catalogue read, deliberately.**
    Every behavioural test this checkpoint needs a live PostgreSQL 17 server, which Claude's container
    cannot obtain. Undivided, **no rule could have been failed on demand outside the authoring machine**.
    Split, pre-change failure was established for all nine comparison rules — 9 failed, 172 passed —
    before the module existed.
  - **Round 1 — four tests passed while measuring nothing.** Rachel's first run returned 6 failed, 246
    passed. Three causes were mechanical. The fourth **was not among the failures — it was among the
    passes**: the provisioner and runner call the preflight without a manifest, so it loads the shipped
    `provisioning.json`, whose `execution_role_profiles` block is `{}` and must stay `{}`. Four tests
    therefore refused at the *"the manifest never described this role"* branch and never reached the
    catalogue comparison they were named for, while asserting the correct reason code. A fifth — **the
    positive control that exists precisely to prevent vacuous passes** — returned `None` because nothing
    was checked rather than because the role was safe.
  - **Round 2 — Codex returned two P1 findings, both on the same control (note-20).** The membership
    expectation was rebuilt from a module constant while `manifest.role_memberships` sat loaded and
    unused; and the exact-set assertion was scoped to edges targeting the registry's execution role, so
    **`GRANT haloflow_migrator TO haloflow_runtime` passed stage 1** — an escalation between two
    infrastructure roles, and precisely the case TC-E19 was written to forbid. R-P1B.7 says that control
    *becomes* the exact-set assertion; it had not.
  - **A scope ruling then corrected the repair itself (note-22).** Claude proposed deriving the
    controlled role set from `tenant_schema_role_privileges`; Codex ruled that block is the list of roles
    permitted to hold a tenant-schema ACL, **not** the list of roles HaloFlow governs — the support,
    break-glass, owner and control-audit roles correctly hold no schema ACL and belong in the membership
    graph precisely because they are privileged. The controlled set is the **union of three
    declarations**: `permissions.json` top-level roles ∪ `execution_role_profiles` ∪
    `tenant_schema_role_privileges`, derived at load and carried as a typed `controlled_roles` field.
    **Both edge endpoints must be controlled**: a deployment's LOGIN identities are legitimately members
    of application group roles, and one-endpoint scope would pull those identities into a security
    declaration they do not belong in.
  - Deliberately **not** `rolname LIKE 'haloflow%'` — a prefix is the role-name literal A7 forbids and is
    wrong in both directions: it misses an execution role named otherwise and captures unrelated roles
    that merely share it, which is why the control being replaced needed a `NOT LIKE 'haloflow_test%'`
    exclusion for the harness's own login shims.
  - **The graph check runs unconditionally**, not only when a unit declares an execution role. No
    deployment declares one today, and gating it on the registry would leave the shipped configuration
    unguarded. Claude widened this without instruction and flagged it for scrutiny; Codex upheld it.
  - **TC-E19 was converted, with explicit approval.** Its `memberships == []` held only because no
    execution role is declared yet; once one exists, its Alembic-created edge is legitimate and the old
    assertion would fail on a correctly configured database. It now compares the controlled graph against
    the declaration — with today's manifest, still an empty graph, from the right source.
  - Pre-change failure was re-established **by mutation**, since the superseded implementation no longer
    exists: relaxing exact-set to "at least", rebuilding the expectation from a constant, and narrowing
    the controlled set each failed the tests that should catch them. Each mutation was reverted and the
    file checksum verified.
  - Codex closed CP-4 with **no actionable findings**. Rachel's authoritative run: **260 passed, 0
    skipped.** CI green.
  - **`3e12557` was amended in place.** The first CP-4 commit carried the superseded per-execution-role
    design and a verification claim for an implementation replaced before it ever ran anywhere; nothing
    had been pushed, so the history now states what actually landed.

- **CP-5a COMMITTED as `6ab4d57`; CP-5b COMMITTED as `701eed7`; CP-5c COMMITTED as `b121ae6`;
  CP-6 COMMITTED as `7e281bc` (2026-09-05) — tenant-schema ACL control and transaction-local
  execution-role switching are live and CI green.**
  - CP-5a added the immutable four-dimensional ACL entry, the PostgreSQL catalogue reader that preserves
    `PUBLIC`, and the manifest-only expected-set builder.
  - CP-5b added the caller-transaction-owned manifest grant installer. It remained unreachable from the
    live path until the atomic CP-5c switch.
  - CP-5c froze 19 test definitions / 28 PostgreSQL cases before production work. Two
    implementation-independent test defects were narrowly thawed and independently re-frozen. A required
    mutation from equality to `observed <= expected` was killed by exactly the three predicted deficit
    cases, then restored byte-identically.
  - The provisioner now performs: role-safety preflight → registry row → create-only schema → manifest
    grants plus exact ACL comparison in one transaction → migration runner → object verification →
    activation. ACL mismatch raises `SCHEMA_ACL_MISMATCH`, rolls back only the current attempt's grants,
    performs no `REVOKE` or repair, and never reaches the runner ledger.
  - The runner owns the validated manifest; the provisioner adopts that same object. Both R-P1B.15
    stage-1 call sites and stages 2/3 therefore cannot silently observe different declarations.
  - Authoritative local result: **304 passed, 0 skipped**; ruff and strict mypy clean. GitHub Actions
    **M01 tenant isolation run #31** passed in **1m 13s**. Claude note-43 approved CP-5c for commit.
  - CP-6 makes the runner issue identifier-composed, transaction-local `SET LOCAL ROLE` for a unit's
    declared execution role, execute its DDL, and then unconditionally return with
    `SET LOCAL ROLE haloflow_migrator` before writing `applied`. It never uses `RESET ROLE`; rollback
    discards a failed assumption before the failed-ledger write, and the original DDL/ledger atomic
    boundary remains intact. Claude notes 46 and 48 approved the implementation and the C2 hardening.
    Rachel independently confirmed **311 passed, 0 skipped**, ruff clean, strict mypy clean and
    `git diff --check` clean. GitHub Actions **M01 tenant isolation run #32** passed in **59s**.

- **CP-7a COMMITTED as `2a517d2` (2026-09-05) — typed verification contract and checksum
  integration; pushed and CI green.**
  - Added the closed, immutable `FunctionMetadataVerification`, `FunctionExpectation` and `AclEntry`
    contract. Units accept typed expected state only; SQL, callbacks/function calls, catalogue queries
    and unknown verifier kinds are refused at construction with distinct reason codes.
  - The checksum includes the complete typed specification, explicitly ordered by the concrete
    structure. Body whitespace is preserved under pinned newline/NFC normalization; body and config
    rendering replace only literal `{schema}` after schema validation. Argument types remain ordered
    data. The production unit's existing checksum is unchanged when verification is absent.
  - Exactly six approved files changed. The runner and database evaluator were untouched; CP-7b owns
    evaluation between the return to `haloflow_migrator` and `_mark_applied`.
  - Pre-change evidence: **38 failed**, healthy collection, comprising nine independent behavioral
    failures and 29 function-local missing-deliverable failures. Post-change: **38 targeted passed**,
    **233 non-PostgreSQL passed**. Rachel's independent full gate: **349 passed in 9.43s, 0 skipped**;
    ruff clean, strict mypy clean (21 source files), and whitespace check clean.
  - Claude note 53: **APPROVED WITH CONDITIONS**, including **22 independently authored checks passed**.
    C1 (Rachel's full gate) is satisfied in Codex note 55. Optional C2 (typed/mapping digest parity
    assertion and config-key comment) is deferred. C3 is recorded as mandatory CP-7b obligations in
    Codex note 54: preserve actual PUBLIC/OID 0 entries, explicitly reject NULL `proacl`, compare ACLs
    exactly, keep argument types bound or compared as returned data, and pin type spellings/alias and
    search-path behavior before implementing identity matching.
  - GitHub Actions **M01 tenant isolation run #33 passed in 57s**, evidenced by Rachel's screenshot.
    Review and evidence: `Shared Workspace/ClinicFlow/Work Session 2026-09-05/`, Codex notes 52, 54,
    55; Claude note 53; `evidence/cp7a/`. No CP-7b implementation is included in this checkpoint.
  - **Records gap, still open (G1):** run #33 is evidenced only by a screenshot shown in chat and was
    never captured into `evidence/cp7a/`. Not a defect in the change; the workflow's rule is that CI
    results are preserved rather than asserted.

- **CP-7b COMMITTED as `1ac6b0e` (2026-09-05) — function metadata verification inside the migration
  transaction; pushed and CI green.**
  - The evaluator runs **inside the DDL transaction, after the unconditional return to
    `haloflow_migrator` and before `_mark_applied`** (R-P2.8, A4 step 4d). A mismatch rolls the whole
    transaction back and records `VERIFICATION_FAILED`; the unit is not applied and the tenant does not
    activate. The resolver refuses the inactive tenant (TC-P29).
  - **Architecture: `verification.py` holds a module-level literal catalogue query and a pure
    comparator and executes nothing; `runner.py` pins the path, executes the query with a bound schema
    and calls the comparator.** This split was adopted specifically so that **TC-P54's whole-module
    "no execution primitive in `verification.py`" assertion survives byte-unchanged** — Codex opened
    CP-7b by requesting a variance to revise that test, then withdrew the request when the split was
    identified. No variance was granted or needed, and `test_provisioning.py` is byte-identical to its
    CP-7a state.
  - **`search_path` control (F7).** `SET LOCAL ROLE` restores the role but **not** the path, so a
    unit's own DDL can move it and change how its own argument types render. The runner therefore sets
    `SET LOCAL search_path = pg_catalog, pg_temp` immediately before the read, with `pg_temp` named
    explicitly so it cannot take implicit precedence. Proved on a live rollback-only probe and then by
    a mutation test.
  - **ACL comparison.** `proacl IS NULL` is selected as its own column and fails explicitly rather than
    being inferred from an empty explosion; PUBLIC survives a `LEFT JOIN` and is rejected by OID 0 and
    by null `rolname`; comparison is exact set equality over `(grantee, privilege)`; a grantable
    EXECUTE fails. **The owner's entry is declared if and only if it is actually present** — Claude's
    F9 claimed the owner entry was mandatory, and Codex **disproved it with a live counterexample**
    (revoking the owner yields a non-NULL, empty ACL). Claude conceded; no derivation was added.
  - **Documented limitations (N1–N3, F10, Q1), none a defect:** verification covers **declared**
    identities only, so an undeclared function — including a `SECURITY DEFINER` one — passes
    unnoticed; `prokind = 'f'` excludes procedures, aggregates and window functions, which fail as
    *missing*; a tenant-schema-qualified argument type describes one tenant and is not reusable across
    tenant schema names (no `{schema}` substitution in `argument_types`); `grantor` is not an expected
    dimension of the function ACL, unlike D21's schema ACL.
  - Exactly three approved files changed — `verification.py`, `runner.py`,
    `tests/m01/test_provisioning_postgres.py` — **373 insertions, 6 deletions**, matching the reviewed
    diff exactly.
  - Pre-change evidence: **26 behavioral failures, no errors or skips** (a first capture with a
    fixture teardown-order error was retained and excluded, not deleted). 29 cases at the final
    baseline after three were added on review. Post-change **378 passed**.
  - **Both guards were proved by mutation, not asserted:** an unsafe variant appending module-supplied
    text to the query makes the F8 test fail, and an ambient-path variant makes the F7 test fail, with
    the mutated line visible in each traceback.
  - Claude note 70: **APPROVED WITH CONDITIONS**; note 72: **C1 closed on Rachel's own gate —
    378 passed in 10.47s, 0 skipped, ruff clean over the exact CI scope including `composition.py`,
    strict mypy clean (21 source files), `diff --check` silent** — then **APPROVED FOR COMMIT**.
  - GitHub Actions **M01 tenant isolation run #34 passed in 1m 14s**. **Both human-observed results are
    captured durably**, unlike CP-7a's: `evidence/cp7b/rachel-full-gate-cp7b.png` and
    `evidence/cp7b/ci-run-34-cp7b.png`.
  - Review and evidence: `Shared Workspace/ClinicFlow/Work Session 2026-09-05/`, Codex notes 66, 68,
    69, 70; Claude notes 67, 69, 70, 71, 72, 73; `evidence/cp7b/`.

- **CP-8 COMMITTED as `f890b27` (2026-09-06) — the tenant-table grant control; pushed and CI green.**
  - **Conditional authority is not a standing SQL grant (R-P3.5).** `approved_support_read`,
    `approved_emergency_read` and `separately_approved_emergency_write` now classify to **no standing
    table privileges**. The capability stays recognized; access requires its separate approval path.
  - **An override may only ever reduce, and now cannot be re-widened (R-P3.1, R-P3.3, A5).** The loader
    refuses another applicable token that restores a privilege the override removed, and a table-scoped
    `narrows` aimed at a different table. The prior per-token strict-subset check did **not compose**
    across tokens: it was unambiguous only because no role happened to hold two overlapping tenant
    tokens. That was an accident of `permissions.json`, not a property of the control.
  - **The control checks every declared role × every table present in the schema × all seven table
    privileges**, with role membership (CP-4) and the schema ACL (CP-5c) left as separate controls
    (R-P3.7). Deny lists are broader policy vocabulary, **not a table-ACL subtraction language**: the
    standing-expectation language is allow tokens plus structured overrides.
  - **Architecture: a catalogue regression control, not a new runtime activation stage.** `manifest.py`
    owns token classification and override validation; the per-table expectation helper and the
    catalogue comparison both live in the PostgreSQL test surface, beside the existing shared-table
    control. No live-path wiring was added, and none is required —
    R-P3 says the grants are *verified*, not verified at provisioning time, and plan v6 §3 gives CP-8 no
    production consumer.
  - Exactly two approved files changed — `manifest.py`, `tests/m01/test_provisioning_postgres.py` —
    **420 insertions, 4 deletions**, matching the reviewed diff exactly. Every pre-existing test is
    byte-preserved; the test diff contains **zero deletion lines**.
  - Pre-change evidence: **8 genuine behavioural failures out of 48 added cases** — three classifier,
    one complete matrix, four loader refusals. The other **40 are characterization and tamper controls
    and are not claimed as expected failures**. Four earlier captures are retained and explicitly
    excluded with their real causes named (psycopg `%I` escaping, variadic `format` casts, a socket-only
    URL defaulting an absent `postgres` user, and a superseded line-wrap capture).
  - **Both loader guards were proved by mutation, in isolation:** the re-widening mutation fails **3 of
    4** cases and the wrong-table mutation fails **1 of 4** — **disjoint sets over the same four
    parametrizations**, which is what proves each guard does its own work. A conditional-classifier
    mutation fails the support case and the full matrix and nothing else.
  - **An author-caught evidence error, reported before review saw it.** Codex's note 79 described the
    wrong-table capture as 1 failed / 3 passed when it was 3 / 1 — reused Python bytecode from a
    same-second, same-size source edit — and the fixture had a second reachable refusal through
    `business_dml`. Codex found it on cross-check, sent an immediate correction asking that disposition
    be deferred, fixed both causes, gave every v3 process a fresh bytecode cache, and **retained the
    flawed capture marked and excluded rather than replacing it**.
  - **A reviewer claim withdrawn on live evidence.** Claude's condition C3 held that the migrator's
    matrix cells could not fail, because ownership confers every table privilege implicitly. **False:**
    an ordinary privilege is revocable from a non-superuser owner while `relowner` is unchanged, and
    seven live cases demonstrate exactly that, one privilege at a time, inside a rolled-back transaction.
  - Claude note 77: **APPROVED WITH CONDITIONS** (six). Note 81: **APPROVED** at the complete diff, all
    six closed — C1 and C1b enforced, C2 and C4 documented as boundaries, C5 pinned, C3 withdrawn.
    Three residuals recorded, none a defect and none requiring a pre-commit change.
  - Rachel's own gate: **426 passed, 0 skipped** in 11.66s, ruff clean over the exact CI scope including
    `composition.py`, strict mypy clean (21 source files), `diff --check` silent. **Verified to have run
    against the reviewed bytes** — both file hashes identical to `evidence/cp8/cp8-review-hashes-v3.txt`,
    and the committed content hashes to the same values.
  - GitHub Actions **M01 tenant isolation run #35 passed in 1m 10s**. **Three human-observed results are
    captured durably**: `evidence/cp8/rachel-full-gate-cp8.png`, `evidence/cp8/rachel-cp8-commit-f890b27.png`
    and `evidence/cp8/ci-run-35-cp8.png`.
  - **The boundary that must not be lost: a green CP-8 means the control *detects* the divergence, not
    that tenant table grants conform.** `t001`'s default privileges grant `haloflow_runtime`
    `UPDATE`/`DELETE` on a future `operation_registry`; the tests reach conformance only through
    rollback-only fixture revocations. **PR-3 does not repair that divergence.**
  - Review and evidence: `Shared Workspace/ClinicFlow/Work Session 2026-09-06/`, Codex notes 75, 76, 78,
    79, 80, 84; Claude notes 75, 77, 81, 82, 83, 85, 86; `evidence/cp8/`.

- **REQ-CP9-01 REPAIRED and COMMITTED as `af1bfd8` (2026-09-06) — the migrator `CREATEROLE` gap;
  pushed and CI green.** Rachel ruled **repair before PR-3 readiness, not deferral**.
  - **The gap.** R-P1B.2 requires that `haloflow_migrator` not hold `CREATEROLE`. **No code path read the
    migrator's attributes.** The stage-1 execution-role check iterated the declared execution-role
    registry, and **that registry ships empty**, so in the shipped configuration the requirement had no
    enforcement at all. Migration `001` creates the role with `IF NOT EXISTS … CREATE ROLE haloflow_migrator
    NOLOGIN`, which **guarantees the role exists and never guarantees its attributes** — a role
    pre-created by another deployment authority with `CREATEROLE` satisfies `IF NOT EXISTS` unchanged.
  - **The repair**, in `role_safety.py` (18 lines) and `codes.py` (3 lines): a read-only,
    parameterized `SELECT rolcreaterole FROM pg_catalog.pg_roles WHERE rolname = %s`, schema-qualified so
    no `search_path` can shadow the catalogue, evaluated **on every entry** at the end of the shared
    stage-1 component — so **both** the provisioner and the runner reach it, and it fires with the empty
    registry, which is exactly the case the gap was. **No `ALTER`, no normalization**: a role another
    deployment authority may own is refused, never modified.
  - **Two distinct refusal codes, not one.** `MIGRATOR_ROLE_MISSING` (the row is absent — migration `001`
    never ran) and `MIGRATOR_ROLE_UNSAFE` (the role holds `CREATEROLE`). The first draft raised the
    pre-existing `EXECUTION_ROLE_UNAVAILABLE` for both, which would have given one reason code three
    reachable producers and told an operator to inspect an execution role that does not exist — the same
    §14 rule the project adopted for tests, applied to production. Both new codes were checked against the
    existing vocabulary controls: raised as `PreconditionCode.X.value` not bare strings, no overlap with
    `SanitizedErrorCode`, and carrying no request content.
  - Exactly three approved paths changed — `codes.py` 3, `role_safety.py` 18,
    `test_provisioning.py` 71 — **92 insertions, 0 deletions**. No pre-existing test was altered. A
    positive control is retained: *an empty registry must not bypass the migrator read.*
  - **The chain is provable by hash.** The three source content hashes are identical at review, at
    Rachel's gate and inside the commit, so reviewed bytes, gated bytes and committed bytes are the same
    bytes. Rachel's gate: **429 passed** in 11.42s, ruff clean, mypy clean over 21 files. CI **run #38**
    (id 34049634725, `head_sha` `af1bfd8`) SUCCESS, its own log recording 429 passed in 32.47s.
    Three human-observed results captured durably in `evidence/cp9/migrator-repair/`.
  - Claude note 111: **APPROVED WITH CONDITIONS** (C1 blocking — distinct code; C2 — absent versus
    unsafe). Note 113: **APPROVED** on the complete diff. Note 118: **CLOSED**, chain verified.
  - **STILL OPEN, and the distinction must not blur — R-P1B.2's deployment-contract clause.** A future
    module's execution role and its `GRANT … TO haloflow_migrator`, created by an Alembic revision under
    the deploy identity, is the half about *how a module's role comes into existence*, and this repair does
    not touch it. **Rachel's to rule.**
  - **The `IF NOT EXISTS` property generalizes** beyond the migrator: migration `001` creates **nine**
    `haloflow_*` roles — `owner`, `runtime`, `migrator`, `provisioner`, `audit_projector`,
    `control_audit_writer`, `support_ro`, `breakglass_ro`, `breakglass_rw` — and for **every one of them**
    it guarantees existence and never attributes. A pre-existing `haloflow_runtime` carrying `LOGIN`, say,
    is still unexamined. **Not a defect and not in PR-3's scope**, recorded here so M02 does not rediscover
    it. (Recorded in review as *eight* roles at first; corrected against migration `001` itself.)
  - Also proposed and **not** taken into this repair: a `test_repository_controls.py` source assertion that
    no DDL grants `CREATEROLE` to the migrator (clause (a)), and renaming `ExecutionRoleUnavailable`, whose
    name now describes only one of its two subjects — precedent exists in `ConnectionModeRejected`. Both
    are non-blocking follow-ups for a later checkpoint.

- **CI-GAP-CP7a CLOSED by recovery.** Run #33 (id 33994406110, **349 passed**) was recovered with its
  metadata and log into `evidence/cp9/`, closing the records gap noted at CP-7a where the run had been
  evidenced only by a screenshot shown in chat.

- **EVID-CP6-01 and EVID-CP6-02 CLOSED as reconstructed evidence — never as recovered captures, and the
  distinction is load-bearing.** A paired run on two fresh disposable PostgreSQL clusters: the parent half
  **4 failed / 3 passed** with the failures traced to genuine assertion mechanisms, the CP-6 half **7
  passed**. Producer isolation for TC-P9 was settled by the server logs rather than by argument — the CP-6
  log holds exactly one `ERROR: division by zero` in the whole file and the parent log holds none. One
  test, `test_cp6_execution_role_change_is_checksum_drift_on_reapplication`, passes on **both** sides
  because the role binding predates CP-6, so it is **not** CP-6 evidence and is not counted as such.
  **A source argument cannot establish that a fixture was healthy or that no other producer explains a
  result** — that is why this was reconstructed and run rather than reasoned.

- **A reviewer claim withdrawn on evidence (F1).** It was asserted that no CI run could exist at a
  docs-only commit. **False:** `m01.yml`'s `pull_request` `paths:` filter is evaluated over the whole PR
  diff (base…head), not over the pushing commit, so a docs-only commit on PR #8 does trigger `verify-m01`.
  Proved twice, by runs #36 and #37. **Configuration predicts; evidence decides.**

- **CP-9 CLOSED 2026-09-07 — the readiness and evidence audit of M01 PR-3.** No new production scope;
  the final documentary audit made no runtime change. (The session *did* include the reviewed,
  owner-gated migrator repair `af1bfd8`, which is the current code HEAD — a blanket "no live-path work"
  would erase it.)
  - **Established.** 56 requirement IDs, every one disposed — 54 resolved, 2 owner-ruled; nothing
    pending, untouched, referred or gated. 79-row evidence register consolidated at v35. Test union of
    **139 PR-added definitions / 237 declared parameter cases** (primary subset 76 / 143), recomputed
    independently from `origin/main` and `HEAD`. CI #38 green at `af1bfd8` plus two owner runs (429
    tests, 11.42s and 11.66s); `verify-m01` green at PR head `825d395` (run 34052473429).
  - **Design of record: review package v10**, issued 2026-09-07, reconciling the **four** sites where
    the design text and the shipped code disagreed. **In all four the code was right and the words were
    stale.** Two of those four were residual sites of corrections already believed complete — each of
    CP9-QCOUNT-01 and CP9-DOC-RECON-01 was raised as one site and turned out to be two, and both are
    now closed against a **document-wide search** rather than against the place each was first noticed.
  - **Reviewer readiness: `claude_note-168`** — ready for owner authorization at `af1bfd8`, **ten named
    limitations carried, none blocking**. Closure authorizes nothing: **un-draft, merge and deploy are
    three separate owner acts.**
    - **Historical PR-3 carry-forward: two named preconditions.** The closure recorded table/function-unit separation (owner-documented, not then SQL-enforced; latent because the shipped registry declares no execution role) and R-P1B.2 deployment responsibility. **Current consolidated M02 entry:** Three M02 entry conditions remain: correct-owner tenant-object installation with reviewed ACL/search_path; separation of migrator table units from execution-role function units; and deploy-identity responsibility for role creation/membership before provisioning. PR-3 supplies the mechanism; M02-specific completion and evidence remain required.
  - **Carried as a release gate.** R-P4.4 is bounded by **known deployment-environment scope**. A
    **non-test v1 checksum row** would force a compatibility plan; **discovering another environment
    would not.**
  - Cross-verified by Codex. Full record: `Work Session 2026-09-06/claude_note-169-cp9-closure.md`.

- **R-P1B.2 RECONCILED 2026-09-07.** Split into two halves at CP-9. The **runtime half** — the migrator
  must exist and must not hold `CREATEROLE` — is **closed**: implemented in `af1bfd8`, enforced at both
  entry points, covered by the owner's 429-test runs and CI #38. The **deployment half** — which
  authority creates and maintains the role — is **ruled a named M02 precondition, not a PR-3 exit gap**.

- **CP-9 is readiness and evidence consolidation, not a code checkpoint.** Its plan v6 row carries no
  requirements, no architecture and no files, and that is **correct rather than an omission**: it appears
  in 19 test rows, 18 of them re-runs of tests other checkpoints authored, and its named risk is
  *"evidence assembled rather than captured"*. **A correction of record: D17 says only that PR-3 ships as
  one PR** — splitting the security contract is what creates an unverifiable intermediate state. D17 is
  **not** a justification for PR #8 staying draft until CP-9; that follows from CP-9 being the readiness
  gate. The contrary framing entered at CP-7b's handoff and was repeated across four later notes before
  being checked against D17's own text.

- **A test-quality rule, from four checkpoints of the same mistake.** Approved by Codex for plan §14:
  *a test that asserts a shared outcome — a reason code, an exception type, a boolean — must be
  constructed so that the specific rule under test is the only reachable producer of that outcome, or
  must pin the alternative producers separately.* A companion is proposed and not yet ruled on: *when a
  requirement describes a property of a system, a test over one participant is not a test of the
  requirement.*

- **R-P1B.17 CLOSED 2026-09-05 — the last open shipping gate.** `claude_probe-pr3-acl-exactness-v2.sql`
  run on the authoring server; **every verdict PASS including the cleanup verification, no divergence
  from the 16.13 measurements.** V21 `nspacl` is `NULL` on a fresh schema and the owner's `prov=UC/prov`
  materialises once any grant is made; V22 `CREATE WITH GRANT OPTION` is **name-identical** to `CREATE`
  and only `is_grantable` separates them; V23 an inner join to `pg_roles` loses **exactly** the PUBLIC
  row (5 vs 6); V24 `has_schema_privilege` returns true for a role granted nothing once PUBLIC holds
  `USAGE`; V25 an onward-delegated entry carries `grantor = <delegating role>`; V26 `aclexplode(NULL)`
  returns zero rows while `coalesce(…,'{}')` raises `ACL arrays must be one-dimensional`. Output
  captured at `rachel_probe-rp1b17-output-17.10.txt` in the shared workspace (filename retains the
  mistaken version; its contents record 17.11).

- **Correction: the authoring server is PostgreSQL 17.11 and always has been, never 17.10.** Confirmed
  by `select version()` — `PostgreSQL 17.11 (Homebrew) on aarch64-apple-darwin25.6.0` — and by Rachel
  confirming no upgrade. The label was a transcription error made at the start of PR-3 and repeated
  since. **No measurement is affected**; every run and every V-numbered result genuinely executed on this
  server. This document already contained the true value once, in F-4's *"Verified on PostgreSQL 17.11
  and re-confirmed on 17.10"* — the same server, both ways, in one sentence. Corrected in the living
  documents and in four source comments (`b64e4ed`, comment-only, four lines, no checksum affected).
  Correspondence, superseded design revisions and past commit messages are deliberately left as written:
  **every "17.10" in this project means this same server, and means 17.11.**

- **PR-3 status: MERGED 2026-09-07 as PR #8, merge commit `19c6aae`. All 13 checkpoints complete.**
  Twelve committed with CI green; the thirteenth, CP-9, a readiness checkpoint closed on audit.
  **Post-merge verification passed on all four counts**: the merged head was gated by its own run
  (34142838049 at `e0cc284`); the merge landed as a fast-forward `d12c788..19c6aae`, 18 files, 7921
  insertions; **`git diff e0cc284 19c6aae` is empty**, so the merged tree is byte-identical to the
  gated commit; and CI on the merge commit is green (run 34143105962). **Remaining owner act:
  deployment.**
  CP-9's audit is complete, not estimated: **all 79 evidence rows audited** (register consolidated at
  v35, TC-P42 approved) and **all 56 requirement IDs disposed** — 54 resolved, 2 owner-ruled, none
  pending, untouched or referred. Test union recomputed independently: **139 PR-added definitions /
  237 declared parameter cases** (primary subset 76 / 143). That work was Codex's; Claude reviewed it
  and did not perform it, so the independent review stayed independent.
  **Six distinct units, none of them a count of independent controls:** 79 catalogue IDs · 56
  requirements · 76 primary definitions · 139 PR-added definitions · 143 primary / 237 union declared
  cases · 429 collected cases in the gate.
  Authoritative repository runs, all on PostgreSQL 17.11, **0 skipped every time**:
  192 → 201 → 205 → 206 → 215 → 228 → 233 → 234 → 253 → 260 → 269 → 276 → 304 → 311 → 349 → 378 → 426 → **429**.
  A `431` figure appears in two retained-and-excluded live-probe captures; it is **429 repository cases
  plus 2 supplemental probes run outside the repository** and must never be published as a suite total.
  **On the readiness gate: Rachel's 429 run and CI #38 both cover `af1bfd8`. If nothing further changes
  the tree, that is the gate rather than something to repeat**; any later commit supersedes both.
  **No shipping gate remains open.** R-P4.4 and R-P1B.17 are both closed.
  **Deferred, deliberately** (note-22, not a gate): whether one-endpoint membership edges should be
  governed. That needs a policy decision about legitimate deployment login identities and a manifest
  design to express them.

- **M02 CP1 slice 1 — function checksum serializer v3 — SHIPPED 2026-09-12 as `3e9e4a4`, merged as
  PR #9 (`c83c8c7`), CI run 43 green (499 passed, 0 deselected).** Published vectors and frozen tests
  accompany it; 38/38 vector blobs on `main` are byte-identical to the 2026-09-11 published originals and
  `checksum.py` is byte-unchanged at version 2. **CP1-12 is closed** — all nineteen published vectors
  reproduce byte-exact through the real serializer and adapter. The module is dormant on `main`: not wired
  into production and **not validated against a database**. This slice belongs to **CP1, not CP0** — CP0
  is the documentation checkpoint above, and an earlier version of this entry mislabelled it.

- **M02 CP1 slice 2 — function-policy checker — and CP1 CLOSED AS DELIVERED 2026-09-17.** A pure pre-execution policy
  checker for tenant function installation (`m01/provisioning/function_policy.py`, plus 20 `INSTALL_`
  codes in `codes.py`), validated against an externally frozen executable-assertion baseline — packet v5,
  manifest `ba4def2d859cbaf325f4f842129d46cbb0aba0693a121f775533f0b777eecb8e`. Three owner gates, each
  taken separately: contract intent aligned 2026-09-13 (FP01-FP18, validation order O01-O14, exclusions
  EX-01/02/03); the executable-assertion freeze 2026-09-13; implementation plus setup/execution
  2026-09-14. **403 passed, 0 failed, 0 skipped** across the seven approved non-database targets.
  Committed as `d70310c` and merged to `main`.
  **CI run 45 was RED at `ruff`** — no gate in this workstream had ever covered lint or type checks, so
  the merge landed on a repository check nobody had checked. Repaired in `db789bc`: implementation-only
  lint and type fixes, `pglast==7.17` pinned in the dev extra so CI runs the policy tests with a parser,
  and a `per-file-ignores` entry for I001/F401/E501 scoped to `tests/m01/test_function_policy.py` alone
  so the frozen oracle stayed byte-identical. Merged as PR #10 (`036ccda`); **run 47 green with `ruff`,
  `mypy` and `pytest` all executed**. The full suite was also run on PostgreSQL 17 before the pull
  request: **596 passed**, the first execution of M01's 193 database tests in this workstream.
  - **Carried into CP2, not discharged:** the five named gaps `PHASE-SIGNATURE-01`, `PHASE-COMMENT-01`,
    `PHASE-INTAKE-01`, `PHASE-NUL-01`, `LEX-ACCEPT-01`; eight constructed cases still conditional;
    **FP18 coverage is six, not seven** (a `null` owner is a type violation refused at O03, not FP18
    syntax at O04); and **parser acceptance is not policy acceptance**.
  - **No database test of the function-policy path has been run anywhere.** The 193 PostgreSQL tests are
    M01's suites, not CP1's. R1's recorded limitation stands: result shape, language, volatility,
    strictness and parallel safety are enforced pre-execution by the AST policy plus `replace=false`, and
    the post-install catalog verifier does not observe them.
  - **Lint and type gates are version-unpinned** (`ruff>=0.4.0`, `mypy>=1.10.0`), so a future release can
    redden `main` with no code change — the run 45 failure mode, still live.
  - **PORTABILITY-01:** `tests/m01/conftest.py::_database_url_from` defaults to `user="postgres"` /
    `host="127.0.0.1"`, which makes the suite pass on the CI Docker image and mislead on other correct
    PostgreSQL 17 installations. It cost one misattributed failure on 2026-09-17.
  - The dependency install is **not byte-reproducible** — unbounded `>=` ranges and hatchling under build
    isolation. Disclosed, not closed.
  - Implementation by Codex; independent review, byte-level re-derivation and gate operation by Claude;
    every Git command run by the owner. **Commit `d70310c`'s trailer credits only Claude, which is wrong
    — corrected in the record rather than by rewriting published history.**

- **M02 CP2 records — added 2026-09-26 with owner approval** (`Work Session 2026-09-25/claude_owner-approval-tracker-records-and-branch-check-2026-09-25.md`). Workflow: Claude lead, Codex independent reviewer, owner decides. Each entry cites its owner decision; the closure record named in it carries the deviations and non-claims, which are not repeated here.
  - **Gate 3 / PHASE-SIGNATURE-01 — CREDITED 2026-09-23** (owner, 2026-09-23T21:50:52Z: *"approved -- crediting Gate 3"*; credit record exported from the Claude Project to `Work Session 2026-09-25/claude_cp2-gate3-owner-credit-v1-2026-09-23-project-export.md`, and cited in CP2-1 closure record v3 row 1-7, `Work Session 2026-09-24/claude_cp2-1-closure-record-v3.md`). Evidence: kill-run #2, `killrun-report.json` `12c5265c…`, accepted by hash by Codex (relay `…4335296e`); suite manifest `d64e9d83…`; G-X2, G-4 and G-5 (55/55 mutation kills) closed; G-2 credited. The 13-file suite landed as PR #18 (`e1f3dcf`); PR CI run #61 at `f1a9c31`, 894 passed: https://github.com/guotianpei/ClinicFlow/actions/runs/35929969371 . EC-1 to EC-3 are not Gate 3 closers and stay open.
  - **CP2-1 (typed plan / install path) — CLOSED 2026-09-24** (owner: *"CP2-1 can close"*; `Work Session 2026-09-24/claude_cp2-1-owner-closure-decision-2026-09-24.md`, on closure record v3 `0a3630f4…`; Codex whole-record PASS, relay `…c33f690a`). Rows 1-1 to 1-9 discharged, including PHASE-INTAKE-01. Landed in PRs #15, #16 and #17; `main` CI after PR #16 (#58, 804 passed): https://github.com/guotianpei/ClinicFlow/actions/runs/35546012561 ; after PR #17 (#60, 804 passed): https://github.com/guotianpei/ClinicFlow/actions/runs/35619521000 . PHASE-COMMENT-01, LEX-ACCEPT-01, the seven open C-* cases and B-legacy-bypass were moved to the CP1 carried-gaps checkpoint.
  - **D-02 / PORTABILITY-01 (CP2-0 row 0-4) — CLOSED 2026-09-24** (owner: *"close D-02"*; `Work Session 2026-09-24/claude_cp2-0-d02-owner-closure-decision-2026-09-24.md`, on closure record v3 `09befd32…`; Codex PASS, relay `…ddaa0c1b`). Landed as PR #20 (`6bb1045`); CI #65 (PR, 1007 passed): https://github.com/guotianpei/ClinicFlow/actions/runs/36037877870 ; CI #66 (`main`, conclusion success; test count not observed): https://github.com/guotianpei/ClinicFlow/actions/runs/36038605831 . This closes the PORTABILITY-01 item in the CP1 notes above.
  - **CP2-0 — CLOSED 2026-09-24** at `main` = `6bb1045` (owner: *"Yes Close CP2-0"*; `Work Session 2026-09-24/claude_cp2-0-owner-closure-decision-2026-09-24-EVE.md`, on closure record v3 `33edec26…`; Codex delta PASS, relay `…34ce4c25`). Rows 0-1, 0-2, 0-5, 0-6 and 0-7 were discharged, and 0-4 (D-02) was already closed. **Not closed:** C07–C09 are re-homed to CP2-2 under an explicit owner exception, and **CP2-2's closure criteria must include them**; B-2 and EC-1 to EC-3 stay open.
  - **CG-4 / B-legacy-bypass — CLOSED 2026-09-26 as evidenced** (owner: *"close CG-4 as evidenced"*; `Work Session 2026-09-26/claude_owner-closure-decisions-cg1-cg4-2026-09-26.md`, effective on Codex's CG-G5 PASS on closure record v2 `9669cd60…` — `claude_cg4-closure-effective-addendum-2026-09-26.md`, relay `…76dcd6e6`). Merged 2026-09-25 as PR #21 (commit `a0771baa`, merge `9fbc2cf`; `Work Session 2026-09-25/claude_cg4-merge-record-2026-09-25.md`). Role-bearing ordinary migration units now admit only top-level `CREATE TABLE`. This went through requirements v5, architecture v2, test cases v2, a freeze, and implementation v2, each approved or accepted. PR CI `verify-m01` succeeded (test count 1082 reported from a screenshot): https://github.com/guotianpei/ClinicFlow/actions/runs/36165405078 ; the `main` CI run on `9fbc2cf` succeeded (verified by Codex): https://github.com/guotianpei/ClinicFlow/actions/runs/36171254678 . **Carried:** R-1 (the pre-change D-layer exit statuses and exact version are unproven); exception-chain suppression on an ast-import fault is covered by probe only; the rule is static and top-level only.
  - **CG-2 / LEX-ACCEPT-01 — CLOSED 2026-09-25 as evidenced** (owner: *"Close CG-2 (Recommended)"*; `Work Session 2026-09-25/claude_owner-rulings-cg2-closure-and-cg1-rq1-rq2-2026-09-25.md`, on closure record v2 `8a828b10…`; Codex CG-G5 PASS, relay `…91f381e9`). Exact source probe at `9fbc2cf`: O12 operates on parsed statements only, so U14/U15 are not required. The O12-only re-trigger condition is carried.
  - **CG-1 / PHASE-COMMENT-01 — CLOSED 2026-09-26 as evidenced** (owner: *"close CG-1 as evidenced"*; `Work Session 2026-09-26/claude_owner-closure-decisions-cg1-cg4-2026-09-26.md`, on closure record v1 `5d824ed3…`; Codex CG-G5 PASS, relay `…f31d6067`). Owner ruled O11 for `A-comment-undeclared` (2026-09-25, addendum to the pinned validation order; the frozen oracle keeps `phase: null`). Test `tests/m01/test_function_policy_comment_phase.py` observes O11 raising with exception identity, O12 and the checksum not reached, and a C01 positive control. Landed as PR #22 (commit `c46f24d`, merge `7921a89`); PR CI: https://github.com/guotianpei/ClinicFlow/actions/runs/36200200741 ; `main` CI (verified by Codex from API metadata; no CI test count claimed): https://github.com/guotianpei/ClinicFlow/actions/runs/36242725140 . Local run: 152 passed.
  - **CG-3 / seven constructed C-* cases — CLOSED 2026-09-26 as evidenced** (owner: *"close CG-3 as evidenced"*; `Work Session 2026-09-26/claude_owner-closure-decision-cg3-2026-09-26.md` with corrigendum 1, on closure record v1 `f6ca465b…`; Codex CG-G5 PASS, relay `…ce3d7a7a`). New test `tests/m01/test_function_policy_constructed_ast.py` (30 tests): C-return-bounds, C-column-bounds, C-column-setof, C-return-record, C-identity-dual, C-unknown-enum and C-unknown-slot, each asserting exact code, innermost validator, exception identity, checksum non-reach, the exact mutation and full restoration, with permanent mutation-omitted, counter-teeth and aliasing controls. Requirements, architecture, test cases and the freeze were approved by Claude under the owner's delegation, each after a Codex PASS on the exact version. Landed as PR #24 (commit `b5548c2`, merge `cce9fe8`); PR CI: https://github.com/guotianpei/ClinicFlow/actions/runs/36250703195 ; `main` CI (verified by Codex from API metadata; no CI test count claimed): https://github.com/guotianpei/ClinicFlow/actions/runs/36251440069 . Local run: 182 passed on the four function-policy files (30 new); 921 passed, PostgreSQL tests deselected. **Carried:** synthetic AST states — they prove neither that the parser can nor that it never can emit them; case-level causation only.
  - **CP2-2a (lock owner role, `operation_registry` unit `t002`, gates) — CLOSED 2026-09-27** (owner: *"approved - closing CP2-2a."*, recorded as explicit acceptance of the CP2-D25-order risk; `Work Session 2026-09-27/claude_cp2-2a-owner-closure-decision-2026-09-27.md` `38a4e065…ed01`). Built from requirements v2 + erratum 1 r3, architecture v4 + erratum 1, and test cases v4 + erratum 1 r3; test packet v4 frozen (`b49c0981…420f`, Codex PASS `…f2aa8898`; owner decision `0803fadf…50b2` covering E-11 and the import-order fix). Pre-change evidence ran on draft PR #26, which was closed without merging: record v2 `f60692c3…` and F01 rerun `fbefb115…`, both Codex PASS. Commit `63d2e0b` (Codex code, evidence and identity PASS) merged as PR #27, merge `b8c672c7`, tree `e170a766`. PR CI (PostgreSQL 17, 1249 passed, harness self-test and run PASS): https://github.com/guotianpei/ClinicFlow/actions/runs/36329342852 — record `e5202533…`, Codex PASS `…74c8cebe`. R-X2 `main` CI (1249 passed, harness PASS): https://github.com/guotianpei/ClinicFlow/actions/runs/36330347222 — record `claude_cp2-2a-rx2-merged-commit-ci-evidence-v1.md` `e69116fe…`. **Carried, not closed:** CP2-D25-order PENDING at this closure (the grant-then-revoke blind spot, row O07; closed later on 2026-09-27, see the next item); L-1 (no runtime serves a version-2 tenant; a release prerequisite); L-2 (B1, post-install ACL drift not detected); L-3; L-4; L-5; C1 (the resend prerequisite, and the floating `postgres:17` tag); EC-1 to EC-3. CP2-2b not started.
  - **CP2-D25-order — CLOSED 2026-09-27 under narrowed semantics (i)** (owner: *"Close + CI follow-up"*; `Work Session 2026-09-27/claude_cp2-d25-owner-closure-decision-2026-09-27.md` `cfa8ab9e…5d2b`). Semantics (i), "no completed GRANT before the guard's refusal" (owner ruling R2), is an explicit owner-approved narrowing of RQ-5; this is **not** a PASS of the broader RQ-5 wording. Capture contract v2 `3d3a293d…da12` (owner-accepted, R1). Evidence, with the frozen probe v9.1 `ad2ce6b0…0b51` on the real t002 unit and runner path: scratch PostgreSQL 18.4 batch (`claude_cp2-d25-probe-v9/claude_cp2-d25-probe-v9_1-results-v1.md` `43f9bd76…6712`) and a one-time owner run on Homebrew PostgreSQL 17.11 / macOS (owner ruling R3; `claude_cp2-d25-probe-v9/claude_cp2-d25-pg17-mac-run1-results-v1.md` `325d4669…ec21`, run manifest `4e07e3e2…dd03`); Codex accepted both (17.11: `codex_d25-pg17-run1-evidence-review.md`, relay `…84228032`). Each batch: 39 original SQL capture pairs, 45 case runs, 66 analyses, identical verdicts and counts on both versions; in the refusal case no table GRANT completed before the refusal, and the observer-off, interrupted, lost-record and unknown-type controls stay inconclusive. **Exclusions:** attempted commands; target and grantee identity; completion order when the guard passes; post-install drift (L-2 unchanged); changes between authority snapshots; fixture trust; CI and `postgres:17` container behaviour. **Open follow-up:** CI-D25-1 — confirm on the CI `postgres:17` image with a pinned minor version (with C1); not authorized.
  - **CP2-2b (gateway `t003_m02_lock_operation`, atomic install verification, caller helper) — CLOSED 2026-09-28** (owner: *"yes close and accept"*, closing CP2-2b and accepting L-1, L-2 and L-6 as carried limits; `Work Session 2026-09-28/claude_cp2-2b-owner-closure-decision-2026-09-28.md` `9e3fa86a…68d8`). Merged 2026-09-28. Built from requirements v2 + errata 1 r3 and 2 r2 (owner approval of erratum 2 r2), architecture v3 and test cases v3 (stage approvals under the owner's delegation, each after a Codex PASS), and owner rulings O-1, O-2, O-3/O-5, O-6 (new tenants and eligible `provisioning` resumes only) and the `lock_operation` sanitization boundary. Test packet v3 frozen by the owner (`Work Session 2026-09-28/claude_owner-freeze-cp2-2b-test-packet-v3-2026-09-28.md`), with two owner-approved, Codex-accepted errata: erratum 1 (X-6 privilege tuple order, `10eac0c4…`) and erratum 2 (the 2a X-19/X-20 row composes `t001` + `t002` so it still reaches G-1, `e2e4c0ad…`). Pre-change evidence ran on draft PR #29 (run 36477154214: 207 failed, 1292 passed, an exact match to the Codex-reviewed prediction); the owner accepted the pre-change gate. Implementation candidate v3 (source `d08f46d5…`; Codex source PASS on v2 and v3). PR #30 CI: run 36488984536 failed (an uncast OID rendered as a JSON string refused every real install; fixed in v3), run 36489950029 failed only the 2a X-19/X-20 row (M01 stage 1 now refuses an unsafe lock owner before G-1; fixed by erratum 2), run 36491028578 succeeded (1499 passed) — record `claude_cp2-2b-impl-ci-run3-v1.md`, Codex PASS. Merged as PR #30, merge `56fcaf4c` (tree `382e701d`, identical to the run-36491028578 tree). R-X2 `main` CI (1499 passed, harness PASS): https://github.com/guotianpei/ClinicFlow/actions/runs/36493288710 — record `claude_cp2-2b-merged-and-rx2-2026-09-28.md` `262fbb40…`, Codex R-X2 PASS (relay `…7833fff1`; tree identity and the browser-read log hash not independently verified by Codex). PR #29 was not merged on its own: GitHub reports it merged because its head `a3031051` reached `main` inside PR #30. **Carried, not closed:** L-1; L-2 (drift after install is not detected, D24b); L-3 to L-5; **L-6** (no upgrade path for active version-2 tenants; a release prerequisite for any deployment with active tenants); C1 and the floating `postgres:17` tag; CI-D25-1; EC-1 to EC-3. **Noted, not changed:** the legacy `FUNCTION_METADATA_QUERY` renders the grantee OID as a JSON string, so its PUBLIC `entry[0] == 0` check cannot fire (PUBLIC is still refused through its NULL role name); it is byte-frozen by U06.
  - **L-1 (production tenancy runtime composition, supported schema versions {3}) — CLOSED 2026-09-30** (owner: *"Close L-1 (Recommended)"*; `Work Session 2026-09-30/claude_l1-owner-closure-decision-2026-09-30.md` `abc6c796…5837`, on closure packet v1 `61cd34fa…b052` with evidence archive `9e3969ff…abd9f`; Codex TECHNICAL PASS `23200a58…2eed1`, an independent re-parse of the S4, S6 and S7 test-step logs). Built from requirements v2 + errata 1 and 2, architecture v1 + addenda 1 and 2, test cases v2 + addendum 1 (plus C1f), and implementation plan v2 + addendum 1, each approved by the owner; S2 packet freeze and S3–S5 stage approvals under the owner's 2026-09-29 delegation, each after a Codex PASS. Pre-change evidence on draft PR #33, closed without merging (run 36644402976: 36 failed, 1506 passed, 3 errors — an exact match to the prediction; structural-only baseline accepted by the owner, A4 the only behavioural red). Post-implementation mutation validation M1–M9 in the container (run-1 M5 invalid from stale bytecode and re-run; M1×B2 stored-value leg not demonstrated). Commit `0295c55` merged as PR #34, merge `3f449b5f` (tree `669f6ae1`, identical to the tested PR tree). PR CI: https://github.com/guotianpei/ClinicFlow/actions/runs/36651748178 (1545 passed). R-X2 `main` CI: https://github.com/guotianpei/ClinicFlow/actions/runs/36654262119 (1545 passed; all 46 L-1 node ids PASSED, including 10 PostgreSQL cases on `postgres:17`); E4b (M01 resolver, gateway, errors and provisioning unchanged since `ad7c002`) exit 0. The H1 rollback is a documentary procedure (implementation plan v2 §8) and has not been executed. **Not claimed:** production-path tenant data service (L-1S); an application entry point that builds the runtime (L-1W). **Carried, not closed:** L-1S and L-1W (owner release prerequisites); L-2 to L-5; L-6; C1 and the floating `postgres:17` tag; CI-D25-1; B-2; EC-1 to EC-3.
  - **CP1 carried-gaps checkpoint:** criteria v3 approved 2026-09-24. Closed: CG-1, CG-2, CG-3, CG-4 (C-nul-rendered discharged by citation, Q-1). No CP1 carried gap is recorded as open; no separate checkpoint-level closure decision has been recorded.

## Recommended implementation order

`M01 → M02 → M03 → M04 → M05 → M06 → M07 → M08 → M09 → M10 → M12`

M11 is cross-cutting and should be implemented incrementally beginning with M01 rather than deferred until the end.
