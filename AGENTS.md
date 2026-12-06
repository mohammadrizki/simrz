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

## FastAPI-first implementation and performance

- Exploit FastAPI as an ASGI, typed, API-first backend. Prefer a modular monolith with APIRouter modules organized by domain/capability, not by separate UI pages; keep the shared patient-flow query API and service layer independent of presentation.
- Inspect existing stack, pinned versions and database driver first. Use async def with genuinely asynchronous I/O (database and external HTTP) where supported; keep synchronous blocking routes/dependencies synchronous or explicitly offload blocking work. Never block the event loop or blindly convert all code to async.
- Use reusable typed dependencies (Depends/Annotated) for authentication, facility/assignment scope, capability guards, request-scoped database sessions and common validated filters. Enforce these consistently across API and server-rendered routes.
- Use typed Pydantic request/query/response schemas and explicit response models to bound payloads and prevent accidental clinical-data exposure. Maintain OpenAPI contracts, consistent errors and backward compatibility. Preserve existing Tailwind/Preline frontend; API-first does not require a SPA.
- Reuse pooled database connections and external HTTP clients with appropriate application lifespan management. Bound concurrency, timeouts, page size and pool capacity across ASGI workers. Avoid sharing mutable database sessions between concurrent tasks. Keep transactions short and atomic; enforce idempotency/concurrency safeguards for clinical state changes.
- Provide a shared bounded patient-flow list endpoint with composable filters, stable pagination and optional lightweight counts; load detailed records separately. Use database-side filtering and aggregation instead of Python-side full-table scanning. Consider cursor pagination for large active lists only when warranted.
- Keep slow reports, external integrations and CPU-heavy or durable jobs out of the request path using existing job infrastructure or a suitable worker when needed. In-process background tasks are not a durable clinical job queue. Use SSE/WebSocket only if operational demand justifies it and enforce authorization and reconnection semantics.
- Test API contracts, capability toggles, cross-unit access boundaries, simultaneous status changes and transaction integrity. Use appropriate ASGI integration tests with lifespan and dependency overrides; measure p50/p95 latency, throughput, query counts, connection-pool pressure and errors against representative synthetic data before and after optimization. Tune worker count/pool sizes from measurement, not assumptions.
- Consult official FastAPI documentation for the installed version (https://fastapi.tiangolo.com/), particularly concurrency, dependencies, response models and lifespan. Do not introduce microservices, a new frontend framework, a cache or new infrastructure merely to use FastAPI features.

## Simplicity-first infrastructure and caching

- Keep SIMRZ simple and efficient: prefer the existing modular monolith, FastAPI and PostgreSQL. PostgreSQL is authoritative for clinical and operational state. Optimize queries, indexes, connection pools, bounded responses and static assets before adding infrastructure.
- Redis/Valkey is optional, not a deployment prerequisite. Introduce shared caching, message brokers or distributed coordination only for a demonstrated operational need and measured benefit; prefer Valkey if a compatible shared cache is later needed. Do not build speculative abstractions or add dependencies prematurely.
- If caching becomes necessary, prioritize stable reference data and configuration, with explicit invalidation, bounded TTLs and facility/access scoping. Do not rely on cached patient flow, bed occupancy, results, clinical status or authorization as authoritative state. Account for per-worker cache isolation; permission and capability changes must remain correctly enforced.
- For optional pure caching, fail safely back to the database on cache unavailability. Do not treat a cache as durable clinical job storage. Document any dependency introduced, its operational cost, failure behavior and measured benefit.
- Prefer the simplest implementation that meets correctness, security and measured performance requirements. Avoid premature distributed systems, read models, asynchronous jobs or real-time infrastructure.

## Acceptance criteria
1. Switch and combine all enabled service filters on one workspace.
2. A ward patient with lab and radiology orders appears in both service views, with correct ward/bed and independent statuses. Completing one order does not complete the other.
3. Patient View has one row per encounter; Worklist View represents individual tasks/activities.
4. Completed service history remains accessible to authorized users.
5. Queries are paginated and bounded, without per-row N+1.
6. Unauthorized records/actions remain inaccessible even through direct requests.
7. Tests cover concurrent workflows, transfers, status changes, filters, pagination and permissions.

These are accepted design decisions, not statements of existing implementation. Follow them when developing or refactoring SIMRZ.
