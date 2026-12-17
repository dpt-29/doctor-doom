# Graph Report - hospital-ct-app  (2026-12-05)

## Corpus Check
- Corpus is ~27,145 words - fits in a single context window. You may not need a graph.

## Summary
- 344 nodes · 674 edges · 13 communities (11 shown, 2 thin omitted)
- Extraction: 91% EXTRACTED · 9% INFERRED · 0% AMBIGUOUS · INFERRED: 64 edges (avg confidence: 0.88)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- Test Suite & FakeOrthanc
- AI Worker Pipeline Orchestration
- Docker Compose Services Config
- DICOM Series & Input Validation
- Prediction & DICOM SEG/SR Output
- Technical Reports & OHIF Verification
- Phase 1 PACS Upgrade Architecture
- Dashboard & SR Viewer Frontend
- Service Dependencies & Architecture Docs
- Orthanc REST Client & Tasks
- Admin Backend FastAPI Endpoints
- Orthanc Container Configuration

## God Nodes (most connected - your core abstractions)
1. `make_study()` - 30 edges
2. `run_pipeline()` - 19 edges
3. `to_bytes()` - 18 edges
4. `select_ct_series()` - 17 edges
5. `Series` - 15 edges
6. `predict()` - 14 edges
7. `FakeOrthanc` - 13 edges
8. `Pipeline Runner (runner.py)` - 12 edges
9. `OrthancClient` - 11 edges
10. `main()` - 10 edges

## Surprising Connections (you probably didn't know these)
- `LungAssist Interactive Project Diagram Deck` --references--> `Phase 1 Docker Compose Stack (Orthanc, Redis, Gateway, AI Worker, FastAPI Backend)`  [INFERRED]
  tai-lieu/so-do-lungassist.html → Bao-cao-ky-thuat-LungAssist.pdf
- `CT Series Selection & Validation Decision Tree` --semantically_similar_to--> `CT Input Validation Gate (validate)`  [INFERRED] [semantically similar]
  tai-lieu/so-do-lungassist.pdf → Bao-cao-ky-thuat-LungAssist.pdf
- `4-Case Demo Audit Benchmark (14/11/2026)` --semantically_similar_to--> `Audit Trail (audit.jsonl), Status Branches & Celery Retry Policy`  [INFERRED] [semantically similar]
  tai-lieu/so-do-lungassist.pdf → Bao-cao-ky-thuat-LungAssist.pdf
- `_client()` --uses--> `OrthancClient`  [INFERRED]
  tests/test_pipeline_http.py → ai_worker/pipeline/pacs.py
- `test_no_findings_still_returns_sr()` --uses--> `Prediction`  [INFERRED]
  tests/test_dicom_out.py → ai_worker/pipeline/predict.py

## Import Cycles
- None detected.

## Hyperedges (group relationships)
- **Five-Service Docker Pipeline Architecture** — tai_lieu_giai_thich_tung_file_va_ham_orthanc_service, tai_lieu_giai_thich_tung_file_va_ham_gateway_service, tai_lieu_giai_thich_tung_file_va_ham_redis_service, tai_lieu_giai_thich_tung_file_va_ham_ai_worker_service, tai_lieu_giai_thich_tung_file_va_ham_backend_service [EXTRACTED 1.00]
- **Pipeline Reliability and Clinical Safety Controls** — tai_lieu_giai_thich_tung_file_va_ham_idempotent_dedup_lock, tai_lieu_giai_thich_tung_file_va_ham_kill_switch, tai_lieu_giai_thich_tung_file_va_ham_retry_reuse_branch, tai_lieu_giai_thich_tung_file_va_ham_input_validation_rules, tai_lieu_giai_thich_tung_file_va_ham_audit_and_cleanup [INFERRED 0.85]
- **End-to-End PACS Analysis Pipeline Flow** — tai_lieu_nang_cap_phase1_pacs_orthanc, tai_lieu_nang_cap_phase1_pacs_gateway, tai_lieu_nang_cap_phase1_pacs_redis, tai_lieu_nang_cap_phase1_pacs_ai_worker, tai_lieu_nang_cap_phase1_pacs_runner [EXTRACTED 1.00]
- **CT Validation, Inference, and DICOM Output Stage** — tai_lieu_nang_cap_phase1_pacs_series, tai_lieu_nang_cap_phase1_pacs_validate, tai_lieu_nang_cap_phase1_pacs_predict, tai_lieu_nang_cap_phase1_pacs_schema, tai_lieu_nang_cap_phase1_pacs_dicom_out [EXTRACTED 1.00]
- **Operational Safety, Idempotency, and Compliance Guards** — tai_lieu_nang_cap_phase1_pacs_idempotency_lock, tai_lieu_nang_cap_phase1_pacs_retry_dedup, tai_lieu_nang_cap_phase1_pacs_control, tai_lieu_nang_cap_phase1_pacs_audit, tai_lieu_nang_cap_phase1_pacs_temp_cleanup [INFERRED 0.85]
- **LungAssist End-to-End PACS-AI Processing Pipeline** — bao_cao_ky_thuat_lungassist_ingestion_queue_flow, bao_cao_ky_thuat_lungassist_dicom_series_geometry, bao_cao_ky_thuat_lungassist_validation_gate, bao_cao_ky_thuat_lungassist_dt_sq_handover_contract, bao_cao_ky_thuat_lungassist_dicom_seg_sr_output [EXTRACTED 1.00]
- **OHIF Local DICOMweb Viewer & Supplemental SR Flow** — tai_lieu_bao_cao_ohif_local_viewer_architecture, tai_lieu_bao_cao_ohif_local_ct_seg_rendering, tai_lieu_bao_cao_ohif_local_sr_measurement_page [EXTRACTED 1.00]
- **Phase 1 Demo Verification Evidence & Audit Benchmarks** — bao_cao_ky_thuat_lungassist_audit_and_retry, tai_lieu_so_do_lungassist_e2e_reference_cases, tai_lieu_so_do_lungassist_demo_audit_metrics [INFERRED 0.85]

## Communities (13 total, 2 thin omitted)

### Community 0 - "Test Suite & FakeOrthanc"
Cohesion: 0.10
Nodes (19): run_pipeline(), FakeOrthanc, do_GET(), do_POST(), _json(), to_bytes(), test_celery_task_runs_end_to_end(), FakeCelery (+11 more)

### Community 1 - "AI Worker Pipeline Orchestration"
Cohesion: 0.08
Nodes (10): log(), now_iso(), dispatch(), main(), poll_once(), shared_dir(), main(), modalities() (+2 more)

### Community 2 - "Docker Compose Services Config"
Cohesion: 0.05
Nodes (42): build, depends_on, environment, restart, volumes, build, depends_on, environment (+34 more)

### Community 3 - "DICOM Series & Input Validation"
Cohesion: 0.10
Nodes (16): read_dicom_dir(), select_ct_series(), validate(), ValidationResult, make_study(), test_no_findings_still_returns_sr(), test_seg_and_sr_are_new_series_same_study(), test_seg_and_sr_round_trip() (+8 more)

### Community 4 - "Prediction & DICOM SEG/SR Output"
Cohesion: 0.10
Nodes (10): build_seg(), build_sr(), _label(), write_outputs(), _draw_sphere(), predict(), Prediction, AnalysisResult (+2 more)

### Community 5 - "Technical Reports & OHIF Verification"
Cohesion: 0.10
Nodes (26): Audit Trail (audit.jsonl), Status Branches & Celery Retry Policy, DICOM SEG & TID 1500 SR Output Packaging, CT DICOM Series Geometry, HU Conversion & LPS Coordinates, D,T and S,Q Model Handover Contract (predict(series) -> Prediction), Phase 1 Docker Compose Stack (Orthanc, Redis, Gateway, AI Worker, FastAPI Backend), Orthanc StableStudy Ingestion, Gateway Polling & 7-Day Redis Lock, LungAssist Phase 1 Technical Report (5f6c15a), CT Input Validation Gate (validate) (+18 more)

### Community 6 - "Phase 1 PACS Upgrade Architecture"
Cohesion: 0.18
Nodes (21): Celery AI Worker (tasks.py), Audit Logger (audit.py), Admin Backend API (backend/main.py), Kill Switch Control (control.py), DICOM Output Builder (dicom_out.py), DICOM SEG, DICOM SR (TID 1500), Phase 1 PACS Upgrade Guide (+13 more)

### Community 7 - "Dashboard & SR Viewer Frontend"
Cohesion: 0.16
Nodes (21): isMock, studiesEndpoint, element(), get(), labels, load(), renderOverview(), renderRows() (+13 more)

### Community 8 - "Service Dependencies & Architecture Docs"
Cohesion: 0.14
Nodes (11): AI Worker Python Dependencies, Backend Python Dependencies, Gateway Python Dependencies, OHIF DICOM SR Measurements Viewer Page, report.js Module Reference, AI Worker Service, Backend Admin API Service, Gateway Service (+3 more)

### Community 10 - "Admin Backend FastAPI Endpoints"
Cohesion: 0.18
Nodes (3): health(), task_status(), trigger_analysis()

### Community 11 - "Orthanc Container Configuration"
Cohesion: 0.18
Nodes (11): DICOM_WEB_PLUGIN_ENABLED, ORTHANC__NAME, ORTHANC__REGISTERED_USERS, ORTHANC__STABLE_AGE, STONE_WEB_VIEWER_PLUGIN_ENABLED, environment, image, ports (+3 more)

## Knowledge Gaps
- **4 isolated node(s):** `dashboard.js Module Reference`, `dashboard.css Stylesheet Reference`, `report.js Module Reference`, `CT Study End-to-End Flow Slide`
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 119 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **2 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `make_study()` connect `DICOM Series & Input Validation` to `Test Suite & FakeOrthanc`, `AI Worker Pipeline Orchestration`?**
  _High betweenness centrality (0.044) - this node is a cross-community bridge._
- **Are the 9 inferred relationships involving `to_bytes()` (e.g. with `test_celery_task_runs_end_to_end()` and `test_gateway_dispatches_each_study_once()`) actually correct?**
  _`to_bytes()` has 9 INFERRED edges - model-reasoned connections that need verification._
- **What connects `dashboard.js Module Reference`, `dashboard.css Stylesheet Reference`, `report.js Module Reference` to the rest of the system?**
  _4 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `Test Suite & FakeOrthanc` be split into smaller, more focused modules?**
  _Cohesion score 0.09855072463768116 - nodes in this community are weakly interconnected._
- **Why does `OrthancClient` connect `Orthanc REST Client & Tasks` to `Test Suite & FakeOrthanc`, `AI Worker Pipeline Orchestration`?**
  _High betweenness centrality (0.032) - this node is a cross-community bridge._
- **Are the 5 inferred relationships involving `Series` (e.g. with `build_seg()` and `build_sr()`) actually correct?**
  _`Series` has 5 INFERRED edges - model-reasoned connections that need verification._
- **Should `AI Worker Pipeline Orchestration` be split into smaller, more focused modules?**
  _Cohesion score 0.08350951374207188 - nodes in this community are weakly interconnected._