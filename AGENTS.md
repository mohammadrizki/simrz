# SIMRZ — Architecture instruction for Codex
Decision: 2026-12-06

SIMRZ is an Academic Health Facility Information System. Adopt **one workspace, multiple views, multiple concurrent workflows**.

## Patient Flow Workspace
- One shared patient service screen (Pelayanan Pasien), not separate patient-list pages for UGD, outpatient, inpatient, laboratory, radiology or home visit.
- Switch views through server-side filters; support combinations of care setting, current location, service, stage, assigned staff and date range. Support role-specific defaults and saved views.
- Display patient name, medical record number, encounter, current care location (ward/bed when applicable), active services, ongoing and completed stages, next pending actions and timestamps. Show detailed history in a drawer/panel.
- Patient View: one row per encounter. Worklist View: one row per actionable order/activity/task. Use shared table components with contextual columns and actions.
- Dedicated clinical work screens remain appropriate for documenting care, processing specimens and reviewing results; access them from the shared workspace.

## Modularity means configurable service capabilities, not separate pages

- The product owner's definition of modularity is the ability to enable/disable service features (e.g. IGD/UGD, outpatient, inpatient, laboratory, radiology and home visit) according to facility configuration. Modularity does not mean a separate patient-list page or navigation module for each service.
- Keep one Patient Flow Workspace and shared patient/encounter records regardless of which service capabilities are enabled. Enabled capabilities register contextual filters, workflows, actions and columns within that workspace; disabled capabilities do not appear as available operational choices.
- Distinguish service capability configuration from user permissions: enabling a service does not grant a user access. Enforce both capability availability and access authorization on the backend, including direct API requests.
- Disabling a service must not delete or hide its existing clinical history from authorized users. Do not silently cancel active care or outstanding orders; require a safe transition or block deactivation until outstanding work can be completed. Prevent new workflows for disabled services.
- Use a shared configuration mechanism and explicit dependencies between capabilities. Avoid duplicating patient lists, schemas or workflow infrastructure merely to achieve modularity. Dedicated task-specific clinical forms remain permissible, but are not substitutes for the unified patient list.
- When refactoring existing separate IGD, outpatient and inpatient patient-list pages, consolidate them into filtered views of the shared workspace while preserving existing functional capabilities, data and permissions. Test on/off behavior, combined capabilities, historical access, active-work safeguards and backend enforcement.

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
1. Switch and combine all enabled service filters on one workspace.
2. A ward patient with lab and radiology orders appears in both service views, with correct ward/bed and independent statuses. Completing one order does not complete the other.
3. Patient View has one row per encounter; Worklist View represents individual tasks/activities.
4. Completed service history remains accessible to authorized users.
5. Queries are paginated and bounded, without per-row N+1.
6. Unauthorized records/actions remain inaccessible even through direct requests.
7. Tests cover concurrent workflows, transfers, status changes, filters, pagination and permissions.

These are accepted design decisions, not statements of existing implementation. Follow them when developing or refactoring SIMRZ.
