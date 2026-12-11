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
    Component(domainCore, "Domain core", "Pure Python package", "Defines meters, source references, measurement channels, measurements, alerts, and source-neutral rules")
    Component(application, "Application services", "Python", "Coordinates discovery, association, ingestion, selection, and scoped measurement snapshots")
    Component(sourcePorts, "Source ports", "Python protocols", "Expose pull-source and observation-ingestion contracts")
    Component(oceaAdapter, "OCEA adapter", "Existing OCEA client and typed models", "Fetches OCEA data and maps validated responses to source observations")
    Component(registryPort, "Identity registry port", "Python protocol", "Loads and saves stable meter, channel, and source-reference identities")
    Component(storeAdapter, "Identity persistence", "Home Assistant Store", "Persists identity mappings without credentials or raw payloads")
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

The core and application components may be shipped as a separate pure-Python
library so the Home Assistant integration remains a thin wrapper. The library
must have no Home Assistant dependency. Home Assistant transport and lifecycle
adapters stay in the integration. If source-specific parsing grows beyond a
small boundary mapping, extract it into a source library rather than adding
protocol state machines to the integration. The packaging and release contract
for the core library must be decided before implementation.

## Layers and responsibilities

| Layer | Owns | Must not own |
| --- | --- | --- |
| Domain core | Task 2 entities, source scopes, measurement channels, value validation, measurement semantics, and explicit association state | Home Assistant imports, HTTP, config entries, MQTT topics, Recorder, credentials, or source payloads |
| Application services | Orchestrating discovery/ingestion, resolving source references to domain scopes, requesting identity persistence, selecting observations, and producing meter/dwelling snapshots | Network calls, Home Assistant lifecycle, OCEA field names, MQTT JSON parsing, or entity state |
| Source adapters | OCEA authentication/API calls and response mapping; any later source adapter chosen for `wmbusmeters` | Assigning an uncertain physical identity or deciding a global source priority |
| Persistence adapter | Stable meter/channel identity mappings and confirmed source associations that must survive restart | Credentials, tokens, cookies, normalized measurement history, or raw authenticated responses |
| Home Assistant runtime | Config flow, entry/subentry lifecycle, async scheduling, `DataUpdateCoordinator`, platforms, diagnostics, and unload cleanup | Source-neutral business rules or implicit meter merges |
| History/Recorder adapter | Historical OCEA backfill/corrections, dwelling aggregates, Recorder API calls, and compatible statistic series | Defining physical meter/channel identity or combining incompatible measurement series |

### Identity and association ownership

- The application registry assigns and persists stable domain `meter_id` and,
  only when required, `channel_id` values. An OCEA PDS ID or MQTT-side ID
  remains a source-scoped reference, not a cross-source domain identity.
- The source adapter reports the external identifier, its actual scope, and
  facts it can verify. The application resolves it to a dwelling, meter, or
  channel when justified; otherwise it retains an unresolved source reference.
- Association is confirmed only by an explicit trusted rule or an explicit
  user decision. Similar names, fluids, locations, and readings are not
  sufficient. Unresolved observations remain available through their source
  references without being assigned to a physical meter.
- A `MeasurementSelectionPolicy` in the application layer chooses which
  compatible observation backs a Home Assistant value. It is an interface,
  not a hard-coded rule that OCEA always wins. Task 4 defines the actual
  multi-source policy.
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
| `IdentityRegistry.load()` / `save(snapshot)` | Application → persistence adapter | Reads/writes stable meter/channel identities and source references/associations |
| `MeterQuery.snapshot(scope)` | HA coordinator → application | Returns a read-only, source-neutral current snapshot suitable for HA projection |
| `HistoricalMeasurementQuery.fetch(source_reference, window)` | History worker → application/source port | Retrieves normalized dated measurements for the reference's actual scope (meter/PDS, dwelling, or a supported account) for backfill/correction; it does not rely on the current snapshot |
| `MeasurementSelectionPolicy.select(candidates, resource, quantity_kind)` | Application service → policy | Selects only semantically compatible observations; concrete policy is specified in task 4 |

A normalized source observation must include a source reference, resource,
quantity kind, value, explicit unit, and either a measurement time or a period.
Optional source record IDs and quality facts may be included. It must not
contain a raw MQTT payload, OCEA response, or HA entity object.

`PullSource` is needed for OCEA's request/response data. The initial
architecture does not require either direct MQTT subscription or an
HA-entity-source adapter. Task 8 will inspect the actual `wmbusmeters`
configuration and select one appropriate ingestion path; do not implement
both by default. A future HA entity-source adapter would require explicit
selection and state/registry lifecycle handling. Registry lookup alone is not
a measurement source. No generic event bus is introduced.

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
  `channel_id`), source references, and explicit associations in the private
  identity registry. These are needed to preserve identity across reloads.
- Persist only the minimal history-worker progress needed to resume or correct
  external-statistic imports, using the existing private progress mechanism.
  Treat those progress keys as migration-sensitive; they are not measurement
  records.
- Keep current normalized readings as runtime snapshots in memory. Rebuild
  them from OCEA or the selected future source after setup/reload; do not add a
  general-purpose measurement database without a demonstrated requirement.
- Historical consumption remains in Home Assistant Recorder external
  statistics. Do not duplicate those measurements in a domain repository.
- Alert/`AlertEvent` persistence and restart recovery remain an explicit
  decision in [task 6](task-6-alerts-events.md); this architecture does not
  promise a permanent alert ledger.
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
Home Assistant storage, or a later-selected push source.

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
2. The registry finds the source reference or creates it as unresolved.
3. A confirmed match associates it with a stable `meter_id` and, when needed,
   a `channel_id`; ambiguous matches remain unresolved and do not combine
   readings.
4. The application groups compatible observations by meter, resource, and
   quantity kind, then asks the selection policy for the HA-facing value.
5. Task 4 defines precedence, freshness, conflict handling, and fallback
   behavior. Until then, existing OCEA-only behavior is preserved.

### Future `wmbusmeters` ingestion

Task 8 will inspect the deployed configuration and select one path: subscribe
directly through Home Assistant's native MQTT API, or consume explicitly
selected entities already created by MQTT Discovery. Neither path is a
prerequisite of the initial OCEA architecture, and both must not be implemented
by default. Whichever path is selected must validate the real source contract,
map data into source references and normalized observations, preserve unload
cleanup, and avoid ingesting the same producer twice. Task 4 records the
trade-offs; no topic, entity, or payload contract is assumed here.

### Alert and Recorder flows

- A source adapter maps only verified alert facts to `Alert` or `AlertEvent`.
  The application updates the domain snapshot; Home Assistant entity/event
  exposure follows the alert design in task 6. The current `fuiteEstimee`
  behavior remains unchanged until its meaning and migration are decided.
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
   `meter_id`, necessary `channel_id` values, source references, and confirmed
   associations. Map OCEA PDS references without assuming that a PDS is a meter.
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
6. **Choose the `wmbusmeters` path in task 8.** Inspect the actual deployment
   and select direct subscription through Home Assistant's MQTT API or
   explicitly selected upstream entities. Implement only the selected path;
   preserve unload cleanup and keep unresolved meters out of entity exposure.
7. **Remove legacy paths only after parity is demonstrated.** Keep compatibility
   bridges until tests prove equivalent setup, current readings, historical
   corrections, and unload behavior.

The source-specific multi-source policy, generalized resources, alert lifecycle,
and MQTT configuration are intentionally detailed in tasks 4–6 and 8–9 rather
than pre-empted here.

## Decisions and items to confirm

1. Adopt the Ports and Adapters boundary and the small set of ports above;
   reject a generic framework or generic event bus.
2. Keep stable `meter_id` as the physical identity and add a stable `channel_id`
   to statistic identity only where independent registers/channels require
   separate series. Preserve the current fluid-independent OCEA PDS IDs and
   dwelling/fluid aggregate IDs until an explicit, tested migration maps every
   existing series and progress key.
3. Confirm whether the domain core is released as a separately versioned
   Python library and how the integration pins it. A separate library improves
   isolation and keeps HA-specific code thin, but adds a dependency, release,
   CI, and HACS compatibility contract.
4. Task 4 must define the source-selection policy before multiple sources are
   allowed to drive the same entity.
5. Task 8 must inspect the real `wmbusmeters` configuration and choose one
   ingestion path. Verify that path's topic or entity selection, payload/state
   schema, unit semantics, and availability behavior; no values are assumed
   here.
6. Task 6 must decide alert normalization and lifecycle before alert rules or
   Home Assistant events are implemented.

## Task 3 acceptance checklist

- [x] Target layers and component responsibilities are documented.
- [x] Domain, source, persistence, and Home Assistant boundaries are explicit.
- [x] Proposed ports and normalized observation contracts are described.
- [x] OCEA, scoped measurements, association, selection, future ingestion,
  alert, and Recorder flows are covered.
- [x] Any future direct MQTT path is constrained to Home Assistant's native
  subscription boundary, not a domain broker client.
- [x] Patterns are selected or rejected with reasons.
- [x] Migration stages preserve existing behavior and flag unresolved decisions.
