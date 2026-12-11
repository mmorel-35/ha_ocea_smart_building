# Task 3 — Target architecture

## Purpose and boundaries

This design proposes how to implement the source-independent model from
[task 2](task-2-business-model.md) while preserving the existing OCEA and Home
Assistant behavior. It is an architecture proposal only: no domain types,
adapters, MQTT subscriptions, or migrations are implemented by this document.

The target is a small Ports and Adapters design, not a generic integration
framework. Home Assistant remains responsible for configuration, lifecycle,
coordinators, entities, Recorder, and its MQTT subscription API. Source-neutral
business rules must not depend on Home Assistant, OCEA wire models, or MQTT
topics.

## Current implementation baseline

The current integration has an account config entry with one subentry and
runtime per configured OCEA dwelling. Each dwelling has its own coordinator
and history worker; no source-neutral domain core, identity registry,
cross-source selection policy, or MQTT/entity-source adapter exists yet.
Diagnostics are implemented with redaction. History validates multiple
non-overlapping OCEA occupation periods, tracks progress and retries per
period, skips vacancies, and publishes them into the same series for a given
dwelling/PDS. PDS statistic IDs hash `local_id` and the PDS ID without a fluid
suffix; dwelling aggregates remain fluid-scoped. The architecture below is a
target proposal and does not describe already implemented domain abstractions.

## Recommended architecture

```mermaid
C4Component
  title Target Components - OCEA Smart Building

  Container_Boundary(integration, "OCEA Smart Building custom integration") {
    Component(configFlow, "Config flow", "Home Assistant", "Validates credentials and manages account and dwelling configuration")
    Component(runtime, "Entry runtime", "Home Assistant", "Owns source adapters, coordinators, history workers, and unload cleanup")
    Component(domainCore, "Domain core", "Internal Python package", "Defines meters, source references, measurement channels, measurements, alerts, and source-neutral rules")
    Component(application, "Application services", "Python", "Coordinates discovery, association, ingestion, selection, and scoped measurement snapshots")
    Component(sourcePorts, "Source ports", "Python protocols", "Expose pull-source and observation-ingestion contracts")
    Component(oceaAdapter, "OCEA adapter", "Existing OCEA client and typed models", "Fetches OCEA data and maps validated responses to source observations")
    Component(registryPort, "Identity registry port", "Python protocol", "Loads and saves stable meter, channel, and source-reference identities")
    Component(storeAdapter, "Private persistence", "Home Assistant Store", "Persists identity/association mappings and minimal alert recovery state without credentials or raw payloads")
    Component(coordinator, "HA coordinator", "DataUpdateCoordinator", "Publishes current meter and dwelling snapshots to entity platforms")
    Component(history, "History adapter", "Recorder external statistics", "Backfills dated meter and dwelling measurements into compatible statistics")
    Component(entities, "Entity platforms", "Home Assistant entities", "Expose selected meter/dwelling measurements and alert state with stable entity identities")
  }

  System_Ext(homeAssistant, "Home Assistant Core", "Config entries, lifecycle, entity registry, Recorder, and runtime")
  System_Ext(b2c, "Azure AD B2C", "Authenticates OCEA resident accounts")
  System_Ext(oceaApi, "OCEA resident API", "Provides dwelling aggregates, PDS readings, and history")

  Rel(configFlow, runtime, "Creates and reconfigures")
  Rel(runtime, homeAssistant, "Uses config-entry lifecycle and HTTP session")
  Rel(runtime, oceaAdapter, "Creates and owns")
  Rel(application, sourcePorts, "Invokes pull and ingestion contracts")
  Rel(oceaAdapter, sourcePorts, "Implements pull-source contracts")
  Rel(oceaAdapter, b2c, "Authenticates through", "HTTPS")
  Rel(oceaAdapter, oceaApi, "Fetches validated source data", "HTTPS/JSON")
  Rel(application, domainCore, "Applies source-neutral rules")
  Rel(application, registryPort, "Loads and saves identity associations")
  Rel(storeAdapter, registryPort, "Implements")
  Rel(storeAdapter, homeAssistant, "Persists private registry state")
  Rel(runtime, application, "Configures and queries")
  Rel(coordinator, application, "Reads meter snapshots")
  Rel(history, application, "Reads normalized dated measurements")
  Rel(history, homeAssistant, "Publishes external statistics")
  Rel(entities, coordinator, "Exposes selected state")
```

The source-neutral domain will initially be developed as an internal Python
package within `custom_components/ocea_smart_building/`. It must not depend on
Home Assistant or on technical adapters; those adapters depend on the domain.
No independent Python library, external distribution, or additional packaging
mechanism will be created in this phase. Reconsider extracting the domain only
if multiple independent consumers later justify it. Do not create the package
until the domain model is ready for implementation. Keep OCEA authentication,
Home Assistant lifecycle, coordinators, entity projection, MQTT subscriptions,
and Recorder calls in their adapters.

## Layers and responsibilities

| Layer | Owns | Must not own |
| --- | --- | --- |
| Domain core | Task 2 entities, source scopes, measurement channels, value validation, measurement semantics, and explicit association state | Home Assistant imports, HTTP, config entries, MQTT topics, Recorder, credentials, or source payloads |
| Application services | Orchestrating discovery/ingestion, resolving source references to domain scopes, requesting identity persistence, selecting observations, and producing meter/dwelling snapshots | Network calls, Home Assistant lifecycle, OCEA field names, MQTT JSON parsing, or entity state |
| Source adapters | OCEA authentication/API calls and response mapping; any later source adapter chosen for `wmbusmeters` | Assigning an uncertain physical identity or deciding a global source priority |
| Persistence adapter | Stable meter/channel identity mappings; the complete persisted lifecycle of associations already confirmed: `confirmed`, `temporarily_unverifiable`, and `invalidated`, including terminal invalidation after restart; and the minimal technical alert state needed for idempotent deduplication and recovery after restart | Credentials, tokens, cookies, normalized measurement history, raw authenticated responses, permanent `AlertEvent` ledgers, raw alert payloads, or persistent candidates for references that have never been confirmed |
| Home Assistant runtime | Config flow, entry/subentry lifecycle, async scheduling, `DataUpdateCoordinator`, platforms, diagnostics, and unload cleanup | Source-neutral business rules or implicit meter merges |
| History/Recorder adapter | Historical OCEA backfill/corrections, dwelling aggregates, Recorder API calls, and compatible statistic series | Defining physical meter/channel identity or combining incompatible measurement series |

### Identity and association ownership

- The application registry assigns and persists stable domain `meter_id` and,
  only when required, `channel_id` values. An OCEA PDS ID or MQTT-side ID
  remains a source-scoped reference, not a cross-source domain identity.
- OCEA `Device.id` is the external reference for the returned device record;
  `Device.pdsId` points to an OCEA measurement point; `Device.numeroSerie` is
  the physical serial declared by OCEA. wmbusmeters JSON `id` is a
  driver-published meter identifier that is eligible as the physical serial
  for association only after deployed-driver verification. wmbusmeters `meter`
  is the driver name and `name` is the configured display name; neither is a
  physical identifier.
- External references retain their exact source value and scope. They are
  opaque identities, not normalized serial numbers. A physical serial has
  separate raw and canonical values, and canonicalization is used only for
  verified physical serial comparison.
- Raw serial text is temporary processing evidence at the source boundary and
  remains in memory only. Canonical serial text is the reversible
  representation used for exact comparisons and may be persisted only when it
  is necessary to reverify a binding already confirmed after restart. It is
  never a substitute for the external reference and its scope. Neither raw nor
  canonical serial text becomes an entity identifier, statistic identifier,
  registry key, or log identifier.
- Raw serial text and raw source payloads are processing data, not durable
  association evidence. They may exist only as long as needed in memory or at
  the validated source boundary. Candidate matching and candidate selection
  are internal application operations; they never create a setup screen,
  manual validation step, correction control, or reconciliation workflow.
- Only a binding that satisfies every automatic gate becomes persistent.
  `unestablished` candidates may exist temporarily in memory for discovery or
  ingestion, but they are not association candidates for user selection and
  they must not be saved to the private registry.
- The target association key is OCEA `Device.numeroSerie` compared with the
  verified wmbusmeters JSON `id`. `Device.id`, `Device.pdsId`, PDS IDs, MQTT
  topic segments, `meter`, and `name` must not be used as the junction key.
  `Device.id` remains mandatory for automatic-association candidate eligibility
  even though the OpenAPI schema may omit or leave it uncertain.
- A missing or invalid `Device.id` blocks association. Association has no
  manual fallback or user-confirmed override.
- Association additionally requires verified deployed-driver payload
  semantics, exact unique canonical serial matching, compatible fluid, no
  contradiction from known manufacturer/model facts, and no existing binding
  or registry conflict.
- The source adapter reports the external identifier, its actual scope, and
  facts it can verify. The application resolves it to a dwelling, meter, or
  channel when justified; otherwise it retains the source reference in
  `unestablished` association state.
- Association is confirmed only by the complete trusted automatic rule.
  Similar names, fluids, locations, and readings are not sufficient.
  Fluid validates correspondence but never identifies a meter by itself.
  Unestablished observations remain available through their source references
  without being assigned to a physical meter or exposed as dwelling entities.
- The persistence adapter also stores the smallest technical alert state
  necessary for idempotent deduplication and restart recovery, under the same
  persistence boundary and without creating a distinct alert store. This is not
  a permanent alert or event repository: it must not retain an `AlertEvent`
  ledger, raw payloads, or a duplicate of the historical event/state data owned
  by Home Assistant Recorder.
- Associations use a lifecycle state of `unestablished`, `confirmed`,
  `temporarily_unverifiable`, or `invalidated`. A `SourceReference` may exist
  and preserve provenance in `unestablished` state without creating or persisting
  an association candidate. Once a binding has been confirmed, its complete
  lifecycle persists across restarts, including `temporarily_unverifiable` and
  `invalidated`; a persisted invalidation remains terminal. Ambiguity, missing
  evidence, and conflict are reasons/counters within diagnostics, not additional
  lifecycle states.
- A `MeasurementSelectionPolicy` in the application layer chooses which
  compatible observation backs a Home Assistant value. It is an interface,
  not a hard-coded rule that OCEA always wins. Task 4 defines the actual
  multi-source policy.
- The policy may select only observations whose source reference is in
  `confirmed` association state for the target meter or channel. `unestablished`,
  `temporarily_unverifiable`, and `invalidated` observations stay attributed to
  their source scope and cannot enter a physical-meter snapshot. A confirmed
  association later in time never reattributes earlier observations.
- The source adapter maps known source semantics; the domain validates the
  normalized meaning, units, and time shape. Unknown or invalid source fields
  are rejected or retained as source-side facts, never guessed into domain
  measurements.

### Home Assistant ownership

- The parent account config entry continues to own the shared OCEA client and
  session; dwelling subentries continue to own their dwelling-level runtime,
  coordinator, and history worker unless a later task justifies changing that
  structure.
- The runtime constructs adapters and services, forwards platforms, starts
  workers/subscriptions/state listeners, and registers their cleanup with
  entry unload.
- `DataUpdateCoordinator` is the Home Assistant-facing snapshot boundary.
  Polling remains at the existing five-hour interval for current OCEA data;
  history remains an independent worker that synchronizes each validated
  occupation period and leaves vacancies unqueried. Current meter and dwelling
  values are runtime snapshots rebuilt from their sources after reload; the
  domain does not need a durable measurement database.
- Entity platforms map snapshots to Home Assistant states and device
  information. Existing entity unique IDs remain unchanged during the first
  migration step.
- The history adapter supports both PDS-scoped meter history and dwelling
  aggregates. Current PDS statistic IDs hash `local_id` and PDS ID without
  fluid; dwelling aggregate IDs remain dwelling- and fluid-scoped. The target
  domain may later use `meter_id` and, where needed, `channel_id`, but that
  requires a tested mapping from current Recorder IDs and private progress.
- Diagnostics may report adapter availability and sanitized lifecycle status;
  they must not expose credentials, tokens, resident/dwelling identifiers, or
  raw payloads.

## Proposed interfaces

These are contracts, not concrete code signatures. They use source-neutral
objects from task 2 and keep transport-specific shapes inside adapters.

| Contract | Direction | Responsibility |
| --- | --- | --- |
| `PullSource.discover()` | Application → OCEA adapter | Returns source references at their actual scopes and verified domain facts |
| `PullSource.fetch_observations(reference, window)` | Application → OCEA adapter | Returns normalized observations with source provenance and explicit quantity/time semantics |
| `ObservationIngestor.ingest(source_reference, observations)` | A selected push-source adapter → application | Resolves source scope, applies domain validation, persists identity changes, and emits an updated snapshot |
| `IdentityRegistry.load()` / `save(snapshot)` | Application → persistence adapter | Loads/saves one private snapshot containing stable meter/channel identities, source references/associations, and the minimal validated technical alert-recovery state |
| `MeterQuery.snapshot(scope)` | HA coordinator → application | Returns a read-only, source-neutral current snapshot suitable for HA projection |
| `HistoricalMeasurementQuery.fetch(source_reference, window)` | History worker → application/source port | Retrieves normalized dated measurements for the reference's actual scope (meter/PDS, dwelling, or a supported account) for backfill/correction; it does not rely on the current snapshot |
| `MeasurementSelectionPolicy.select(candidates, resource, quantity_kind)` | Application service → policy | Selects only semantically compatible observations; concrete policy is specified in task 4 |

A normalized source observation must include a source reference, resource,
quantity kind, value, explicit unit, and either a measurement time or a period.
Optional source record IDs and quality facts may be included. It must not
contain a raw MQTT payload, OCEA response, or HA entity object.

`PullSource` is needed for OCEA's request/response data. The selected future
`wmbusmeters` path is a direct subscription through Home Assistant's native
MQTT API; do not build a parallel HA-entity-source adapter. Task 8 must still
verify the deployed topic and payload contract before implementation. Registry
lookup alone is not a measurement source. No generic event bus is introduced.

The Recorder adapter consumes normalized dated measurements and creates
Home Assistant metadata/records. Its statistic ID formatter must distinguish
meter series from dwelling aggregate series and use a `channel_id` when
independent meter registers/channels require it. The current PDS series are
identified by the OCEA dwelling/PDS pair and exclude fluid from the statistic
ID; dwelling aggregates remain dwelling/fluid-scoped. The precise mapping
from those current IDs and private history progress to any future domain
identity is a migration contract, not part of a source adapter.

## Persistence and restart guarantees

- Persist stable domain identities (`meter_id`, `dwelling_id`, and any required
  `channel_id`) and the lifecycle of explicit associations in the private
  identity registry. Source references may be persisted independently to preserve
  scope and provenance for observations, including when they remain
  `unestablished`. Do not persist a candidate association or candidate proof for
  a reference that has never been confirmed. For bindings that have been
  confirmed, persist `confirmed`, `temporarily_unverifiable`, and `invalidated`
  states; an invalidated binding remains invalidated after restart and is not
  recreated or reactivated silently.
- For each persisted confirmed, temporary, or invalidated binding, retain the
  source reference IDs and scopes, the target `meter_id`/`channel_id`, lifecycle
  state, evidence state, last verification time, and a sanitized reason category
  for the current state. Store proof sufficient to justify the binding, such as
  source-verified serial presence and compatibility, fluid compatibility,
  manufacturer/model agreement or contradiction, uniqueness scope, and
  `Device.id`/PDS/MQTT reference scope where appropriate.
- Define the evidence representations separately. The exact raw serial text is
  source-boundary processing data and should remain in memory only. The
  canonical serial text is the approved reversible comparison representation
  used to apply the already-defined normalization and exact-match rules. Persist
  that canonical text only if it is required to reverify the binding after
  restart; do not persist it merely because a candidate exists. The external
  opaque reference and its `source_id`/scope remain proof fields, not serial
  substitutes. Temporary decoded MQTT facts, unmatched names, payload details,
  and failed-match diagnostics remain memory-only unless they belong to a
  persisted binding's sanitized lifecycle evidence.
- This minimal proof allows restart verification by comparing new verified
  source facts with the persisted source refs, canonical serial evidence,
  compatible fluid and corroborating facts. An exact change in canonical serial
  or incompatible verified evidence can therefore establish contradiction;
  loss, ambiguity, or unavailability alone does not. A cryptographic hash is not
  currently selected as proof: it does not by itself establish the required
  exact source semantics and must not be used as an arbitrary replacement for
  canonical evidence unless a future implementation verifies collision bounds
  and exact equality/change behavior.
- Do not persist raw MQTT payloads, raw OCEA responses, credentials, tokens,
  dwelling identifiers as diagnostic text, or unnecessary serial values.
  If no canonical comparison representation is required to preserve the
  association invariant, persist none. Neither raw nor canonical serial evidence
  becomes an external entity identifier or log identifier.
- Persisted invalidation is binding-specific and terminal. It must record enough
  provenance to prevent automatic revival or reassignment, but must not rewrite
  historical measurements or existing Recorder statistics.
- Persist only the minimal history-worker progress needed to resume or correct
  external-statistic imports, using the existing private progress mechanism.
  Treat those progress keys as migration-sensitive; they are not measurement
  records.
- Keep current normalized readings as runtime snapshots in memory. Rebuild
  them from OCEA or the selected future source after setup/reload; do not add a
  general-purpose measurement database without a demonstrated requirement.
- Historical consumption remains in Home Assistant Recorder external
  statistics. Do not duplicate those measurements in a domain repository.
- The private persistence adapter exposed by `IdentityRegistry` owns the minimal
  technical alert-recovery state. `load()`/`save(snapshot)` are complementary
  logical operations of this existing private boundary, not a new alert
  repository or adapter. The application loads the snapshot at startup and saves
  validated changes through the same private snapshot mechanism used for stable
  identities and associations.
- The alert portion of that snapshot contains only validated facts required to
  recognize a source report and replay deduplicated lifecycle state after
  restart: `source_id`, source scope, verified source alert/event identity,
  normalized status, and, when needed, the last validated timestamp or
  fingerprint fields defined in [task 6](task-6-alerts-events.md). It must not
  become a permanent collection of `AlertObservation` objects or a ledger of
  `AlertEvent` objects, and it must not retain complete `Alert` objects, raw
  payloads, credentials, resident details used only for presentation, or
  source-specific descriptions.
- Home Assistant Recorder remains responsible for user-facing entity/event
  history. The private snapshot prevents repeated lifecycle transitions after
  restart; it does not duplicate or replace Recorder history.
- Never persist credentials, tokens, cookies, or raw authenticated payloads
  in the domain registry or history progress.

## Patterns considered

| Pattern | Decision | Rationale |
| --- | --- | --- |
| Ports and Adapters | Use, narrowly | Keeps domain/application contracts independent from OCEA, MQTT, and Home Assistant while allowing existing adapters to be migrated incrementally |
| Repository | Use only for durable identity and association state | Stable IDs and source associations must survive restart; do not add repositories for transient snapshots or normalized measurement history |
| Strategy | Define one selection-policy seam; defer implementations to task 4 | Source preference can vary by resource and observation kind; a single global priority is not justified |
| Factory | Do not introduce a framework | Entry setup already owns a small, explicit composition root; constructors or focused helpers are sufficient |
| Observer/event bus | Do not introduce a generic bus | The HA coordinator handles snapshot notifications and any selected push-source callback submits directly to the ingestion port; alert event semantics belong to task 6 |

The domain core should remain synchronous and deterministic where possible.
Async behavior belongs in the application ports and adapters that call OCEA,
Home Assistant storage, or the future MQTT subscription.

## Main data flows

### OCEA discovery and current measurements

1. The existing config flow validates credentials and identifies accessible
   dwellings. The domain core receives no credentials.
2. The runtime starts the OCEA adapter with its current authenticated client
   and loads the persisted registry.
3. The adapter fetches and validates OCEA dwelling/PDS data using the existing
   API models, then maps each result to a correctly scoped source reference and
   verified facts.
4. The application resolves or creates a source reference at the scope OCEA
   reports. It does not merge an unconfirmed reference into a physical meter
   or channel.
5. The adapter maps readings to normalized observations. The application
   validates them, persists identity changes only, and builds a read-only
   snapshot that can include dwelling aggregates as well as meter readings.
6. The coordinator publishes that snapshot; entity platforms expose the
   selected state. Existing polling and error behavior remain intact.

### Historical measurements by source scope

`HistoricalMeasurementQuery.fetch(source_reference, window)` dispatches using
the reference's verified scope. A PDS reference fetches per-PDS history; a
dwelling reference fetches the OCEA dwelling aggregate history for its fluid.
Neither path fabricates a physical meter association. Other scopes, such as an
account aggregate, are supported only if a source contract actually provides
them. The resulting dated observations are published to the matching
Recorder statistic series, not stored in a second measurement database.

### Meter association and source selection

1. A source observation identifies its source reference and source scope.
2. The registry finds or creates the source reference independently of any
   association, because the reference preserves source scope and observation
   provenance. It remains `unestablished` when no complete match has established
   a physical-meter association, and no association candidate or candidate proof
   is persisted in that case. Only an association that was previously confirmed
   participates in the persisted lifecycle states `confirmed`,
   `temporarily_unverifiable`, or `invalidated`.
3. A confirmed match associates it with a stable `meter_id` and, when needed,
   a `channel_id`; ambiguous matches remain `unestablished` and do not combine
   readings.
4. The application groups compatible observations by meter, resource, and
   quantity kind, then asks the selection policy for the HA-facing value.
5. Task 4 defines precedence, freshness, conflict handling, and fallback
   behavior. Until then, existing OCEA-only behavior is preserved.

### Future `wmbusmeters` ingestion

Use one direct subscription through Home Assistant's native MQTT API. Validate
the actual producer topic and payload, map only verified fields into source
references and normalized observations, and release subscriptions on entry
unload. Do not also ingest the producer's MQTT Discovery entities. This
transport choice is settled; the deployment-specific topic, payload schema,
unit/serial meanings, cadence, and availability remain evidence gates for
task 8.

### Alert and Recorder flows

- A source adapter maps only verified alert facts to `Alert` or `AlertEvent`.
  The application updates the domain snapshot; Home Assistant entity/event
  exposure follows the alert design in task 6. The current `fuiteEstimee`
  behavior remains an estimate and is not promoted to an alert.
- The history worker requests dated measurements for a source reference and
 period through `HistoricalMeasurementQuery`, which invokes the appropriate
 pull-source contract for its scope. It asks the Recorder adapter to publish
 the normalized results. Corrections and resume cursors remain supported;
 separate OCEA occupation periods still contribute to the same current
 dwelling/PDS series. Existing external statistic IDs are preserved unless a
 separately defined migration explicitly maps them; the core never calls
 Recorder directly.

## Migration from the current architecture

1. **Protect observable behavior.** Add/retain tests for current OCEA polling,
   authentication, entity IDs, device identifiers, Recorder values, five-hour
   polling, history corrections, reload/unload, and safe diagnostics.
2. **Introduce the core boundary.** Add pure domain/application types without
   changing config entries or entity output. Keep HA imports outside the core.
3. **Persist identity explicitly.** Add a private registry adapter for stable
   `meter_id`, necessary `channel_id` values, source references, and
   automatically established associations with their lifecycle state. Do not
   persist unresolved candidates or add a manual reconciliation path. Persist
   only the minimal technical alert recovery state allowed by task 6 in this
   same private adapter; do not add an alert ledger or raw-payload store. Map
   OCEA PDS references without assuming that a PDS is a meter.
4. **Adapt OCEA incrementally.** Wrap the current client and validated models
   behind the source adapter. Preserve B2C request, cookie, PKCE, redirect, and
   User-Agent behavior; do not replace the authentication flow as part of this
   refactor.
5. **Bridge Home Assistant projections.** Feed the coordinator and history
   worker from domain snapshots. Preserve existing entity unique IDs,
   current PDS IDs (`local_id` plus PDS, without fluid), dwelling aggregate
   IDs (dwelling plus fluid), private progress, and five-hour polling. Do not
   migrate these IDs to domain identities until the meter/channel/dwelling
   mapping is defined and tested.
6. **Implement the `wmbusmeters` path in task 8 only after verification.**
   Use direct subscription through Home Assistant's MQTT API. Verify the
   deployment contract first; preserve unload cleanup and keep unresolved
   meters out of entity exposure. Do not ingest its Discovery entities in
   parallel.
7. **Remove legacy paths only after parity is demonstrated.** Keep compatibility
   bridges until tests prove equivalent setup, current readings, historical
   corrections, and unload behavior.

The source-specific multi-source policy, generalized resources, alert lifecycle,
and MQTT configuration are intentionally detailed in tasks 4–6 and 8–9 rather
than pre-empted here.

## Architecture decisions and evidence gates

1. Use Ports and Adapters with explicit domain, application, source,
   persistence, and Home Assistant boundaries. Do not add a generic framework
   or internal event bus.
2. The internal domain package defines opaque `meter_id`/`dwelling_id` values;
   the integration's private registry adapter persists their associations.
   Add `channel_id` only for independent registers. Source adapters retain
   scoped references. Current entity and Recorder IDs remain compatibility
   boundaries and require an explicit mapping before migration.
3. Keep the domain core as an internal Python package with no Home Assistant or
   adapter dependencies. Create it only when the domain types and behaviors
   are ready to implement. Do not create an independent library, external
   distribution, or additional packaging mechanism in this phase; reconsider
   extraction only if multiple independent consumers justify it.
4. Apply the per-resource/per-quantity selection policy from task 4; keep
   observations with their source provenance and expose no value for an
   unresolved conflict.
5. Use direct subscriptions through Home Assistant's native MQTT API for the
   future `wmbusmeters` adapter; do not ingest the same producer's Discovery
   entities. **Evidence gate:** task 8 must verify topics, payload, identifier
   semantics, units, cadence, and availability before implementation.
6. Do not implement alert polling or local rules until task 6's read-only,
   source-mapped alert contract and compatibility decisions are satisfied.

## Task 3 acceptance checklist

- [x] Target layers and component responsibilities are documented.
- [x] Domain, source, persistence, and Home Assistant boundaries are explicit.
- [x] Proposed ports and normalized observation contracts are described.
- [x] OCEA, scoped measurements, association, selection, future ingestion,
  alert, and Recorder flows are covered.
- [x] The private identity snapshot contract explicitly includes only the
  minimal technical alert-recovery state, with Recorder retaining visible
  user history.
- [x] Any future direct MQTT path is constrained to Home Assistant's native
  subscription boundary, not a domain broker client.
- [x] Patterns are selected or rejected with reasons.
- [x] Migration stages preserve existing behavior and identify external
  evidence gates.
