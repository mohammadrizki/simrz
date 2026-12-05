# SIMRZ — Architecture instruction for Codex
Decision: 2026-12-06

SIMRZ is an Academic Health Facility Information System. Adopt **one workspace, multiple views, multiple concurrent workflows**.

## Patient Flow Workspace
- One shared patient service screen (Pelayanan Pasien), not separate patient-list pages for UGD, outpatient, inpatient, laboratory, radiology or home visit.
- Switch views through server-side filters; support combinations of care setting, current location, service, stage, assigned staff and date range. Support role-specific defaults and saved views.
- Display patient name, medical record number, encounter, current care location (ward/bed when applicable), active services, ongoing and completed stages, next pending actions and timestamps. Show detailed history in a drawer/panel.
- Patient View: one row per encounter. Worklist View: one row per actionable order/activity/task. Use shared table components with contextual columns and actions.
- Dedicated clinical work screens remain appropriate for documenting care, processing specimens and reviewing results; access them from the shared workspace.

## Domain architecture
- Separate patient identity, encounter, care setting, location and location assignment history, service requests, activities, workflow tasks, and status history. Reuse existing models where possible.
- Never collapse all service types and stages into one mutually exclusive patient status. A ward patient can have simultaneous laboratory and radiology workflows without losing ward/bed information.
- Track independent statuses, actors, timestamps and transitions. Support active and completed services and historical filters. Distinguish care location from performing service location.
- Permit branching and concurrent workflows; preserve encounter relationships and location history through transfers and disposition.
- Link educational supervision and learner participation to the corresponding encounter/activity without conflating clinical and educational status.

## Performance and access
- Server-side filtering, sorting and pagination (25–50 rows by default). Do not fetch all patients to filter in the browser.
- Shared query layer, bounded summary queries, lazy loading of detail, no N+1 or duplicate encounter rows. Use indexes matching actual query patterns, stable ordering and query-plan validation.
- Partial refresh or bounded polling initially; SSE/WebSockets only if needed. Introduce a Patient Flow Summary read model only when measurements justify it; clinical records remain authoritative.
- Backend role, facility/unit and assignment-based authorization applies equally to lists, counts, detail, exports, refreshes and actions. UI filters are not security boundaries. Minimize patient data exposure and audit access/changes.
- Follow existing architecture and Tailwind CSS/Preline theme conventions. Inspect existing code and migrations before implementation; preserve data and avoid speculative rewrites.

## Acceptance criteria
1. Switch and combine all service filters on one workspace.
2. A ward patient with lab and radiology orders appears in both service views, with correct ward/bed and independent statuses. Completing one order does not complete the other.
3. Patient View has one row per encounter; Worklist View represents individual tasks/activities.
4. Completed service history remains accessible to authorized users.
5. Queries are paginated and bounded, without per-row N+1.
6. Unauthorized records/actions remain inaccessible even through direct requests.
7. Tests cover concurrent workflows, transfers, status changes, filters, pagination and permissions.

This is an accepted design decision, not a statement of existing implementation. Merge this instruction into the repository's AGENTS.md or use it as a project-level Codex instruction.
