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

## Recommended architecture

```mermaid
C4Component
  title Target Components - OCEA Smart Building

  Container_Boundary(integration, "OCEA Smart Building custom integration") {
    Component(configFlow, "Config flow", "Home Assistant", "Validates credentials and manages account and dwelling configuration")
    Component(runtime, "Entry runtime", "Home Assistant", "Owns source adapters, coordinators, history workers, and unload cleanup")
    Component(domainCore, "Domain core", "Pure Python package", "Defines meters, source bindings, measurements, alerts, and source-neutral rules")
    Component(application, "Application services", "Python", "Coordinates discovery, association, ingestion, selection, and meter snapshots")
    Component(sourcePorts, "Source ports", "Python protocols", "Expose pull-source and observation-ingestion contracts")
    Component(oceaAdapter, "OCEA adapter", "Existing OCEA client and typed models", "Fetches OCEA data and maps validated responses to source observations")
    Component(mqttAdapter, "MQTT adapter", "Home Assistant MQTT API", "Subscribes, validates messages, and submits normalized observations")
    Component(haEntityAdapter, "HA entity source adapter", "Entity/device registries and state helpers", "Consumes explicitly selected entities owned by other integrations")
    Component(registryPort, "Registry port", "Python protocol", "Loads and saves stable meter identities and source bindings")
    Component(storeAdapter, "Registry persistence", "Home Assistant Store", "Persists the domain registry without credentials or raw MQTT payloads")
    Component(coordinator, "HA coordinator", "DataUpdateCoordinator", "Publishes domain snapshots and refresh notifications to entity platforms")
    Component(history, "History adapter", "Recorder external statistics", "Backfills dated consumption and publishes compatible meter and dwelling statistics")
    Component(entities, "Entity platforms", "Home Assistant entities", "Expose selected meter and alert state using stable device and entity identities")
  }

  System_Ext(homeAssistant, "Home Assistant Core", "Config entries, lifecycle, entity registry, Recorder, and runtime")
  Container_Ext(haMqtt, "Home Assistant MQTT integration", "Home Assistant", "Provides native MQTT subscriptions")
  System_Ext(b2c, "Azure AD B2C", "Authenticates OCEA resident accounts")
  System_Ext(oceaApi, "OCEA resident API", "Provides dwelling, PDS, and consumption data")

  Rel(configFlow, runtime, "Creates and reconfigures")
  Rel(runtime, homeAssistant, "Uses config-entry lifecycle and HTTP session")
  Rel(runtime, oceaAdapter, "Creates and owns")
  Rel(runtime, mqttAdapter, "Starts and unloads subscriptions")
  Rel(runtime, haEntityAdapter, "Resolves selected entities and unloads listeners")
  Rel(application, sourcePorts, "Invokes pull and ingestion contracts")
  Rel(oceaAdapter, sourcePorts, "Implements pull-source contracts")
  Rel(mqttAdapter, sourcePorts, "Submits observations through")
  Rel(haEntityAdapter, sourcePorts, "Submits normalized state observations")
  Rel(oceaAdapter, b2c, "Authenticates through", "HTTPS")
  Rel(oceaAdapter, oceaApi, "Fetches validated source data", "HTTPS/JSON")
  Rel(mqttAdapter, haMqtt, "Subscribes through", "Home Assistant MQTT API")
  Rel(haEntityAdapter, homeAssistant, "Reads registry metadata and selected states")
  Rel(application, domainCore, "Applies source-neutral rules")
  Rel(application, registryPort, "Loads and saves meter associations")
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
| Domain core | Task 2 entities, value validation, source references, measurement semantics, and explicit association state | Home Assistant imports, HTTP, config entries, MQTT topics, Recorder, credentials, or source payloads |
| Application services | Orchestrating discovery/ingestion, resolving source references to bindings, requesting persistence, selecting observations, and producing meter snapshots | Network calls, Home Assistant lifecycle, OCEA field names, MQTT JSON parsing, or entity state |
| Source adapters | OCEA authentication/API calls and response mapping; MQTT subscription and payload validation; optional mapping of explicitly selected HA entity states | Assigning an uncertain physical identity or deciding a global source priority |
| Persistence adapter | Stable `meter_id` allocation/mapping, source bindings, and any association state that must survive restart | Credentials, tokens, cookies, or raw authenticated responses |
| Home Assistant runtime | Config flow, entry/subentry lifecycle, async scheduling, `DataUpdateCoordinator`, platforms, diagnostics, and unload cleanup | Source-neutral business rules or implicit meter merges |
| History/Recorder adapter | Historical OCEA backfill, corrections, Recorder API calls, and stable external statistic IDs | Defining physical meter identity or combining incompatible measurement channels |

### Identity and association ownership

- The application registry assigns and persists the stable domain `meter_id`.
  An OCEA PDS ID or MQTT-side ID remains a source-scoped reference, not a
  cross-source domain identity.
- The source adapter reports the external identifier and facts it can verify.
  The application looks up an existing binding and creates an unresolved
  binding when none exists.
- Association is confirmed only by an explicit trusted rule or an explicit
  user decision. Similar names, fluids, locations, and readings are not
  sufficient. Unresolved observations remain available through their source
  bindings.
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
  history remains an independent worker. A future MQTT update submits a
  normalized observation and refreshes the affected snapshot without making
  the domain aware of HA callbacks.
- Entity platforms map snapshots to Home Assistant states and device
  information. Existing entity unique IDs remain unchanged during the first
  migration step.
- The history adapter keeps dwelling aggregate series separate by fluid. The
  target meter-level Recorder statistic identity uses only the stable meter
  identifier, not `local_id` or fluid, and must migrate existing Recorder and
  private progress keys deliberately. A single statistic series must never
  combine incompatible resources or units.
- Diagnostics may report adapter availability and sanitized lifecycle status;
  they must not expose credentials, tokens, resident/dwelling identifiers, or
  raw payloads.

## Proposed interfaces

These are contracts, not concrete code signatures. They use source-neutral
objects from task 2 and keep transport-specific shapes inside adapters.

| Contract | Direction | Responsibility |
| --- | --- | --- |
| `PullSource.discover()` | Application → OCEA adapter | Returns source references and verified meter facts |
| `PullSource.fetch_observations(reference, window)` | Application → OCEA adapter | Returns normalized observations with source provenance and explicit quantity/time semantics |
| `ObservationIngestor.ingest(source_id, observations)` | MQTT or HA entity adapter → application | Resolves source bindings, applies domain validation, persists identity changes, and emits an updated snapshot |
| `HAEntitySource.observe(selection)` | HA entity source adapter → application | Resolves an explicitly selected registry entry, reads its state, and submits future state changes as source observations |
| `MeterRegistry.load()` / `save(snapshot)` | Application → persistence adapter | Reads/writes stable meter identities and source bindings |
| `MeterQuery.snapshot(scope)` | HA coordinator → application | Returns a read-only, source-neutral current snapshot suitable for HA projection |
| `HistoricalMeasurementQuery.fetch(binding, window)` | History worker → application/source port | Retrieves normalized dated measurements for backfill or correction; it does not rely on the current snapshot |
| `MeasurementSelectionPolicy.select(candidates, resource, quantity_kind)` | Application service → policy | Selects only semantically compatible observations; concrete policy is specified in task 4 |

A normalized source observation must include a source reference, resource,
quantity kind, value, explicit unit, and either a measurement time or a period.
Optional source record IDs and quality facts may be included. It must not
contain a raw MQTT payload, OCEA response, or HA entity object.

`PullSource` is needed for OCEA's request/response data. MQTT is push-based and
does not need to implement that pull protocol: its HA adapter uses the native
MQTT subscription API and calls `ObservationIngestor`. Subscription setup
returns an unsubscribe handle owned by the entry runtime. No generic event bus
is introduced.

A possible `HAEntitySource` uses the entity/device registry for metadata and
the state machine for current values. Selection must be explicit, must not
rely on user-editable entity IDs as meter identity, and must handle upstream
entity removal/unavailability. Registry lookup alone is not a measurement
source. This adapter can reuse MQTT-discovered entities or entities from other
integrations without adding their protocols to the domain.

The Recorder adapter consumes normalized dated measurements and creates
Home Assistant metadata/records. Its statistic ID formatter must use the
stable meter identifier for per-meter statistics and keep fluid in metadata.
The precise mapping from the current hashed `local_id`/PDS/fluid IDs and the
private history cache is a migration contract, not part of a source adapter.

## Patterns considered

| Pattern | Decision | Rationale |
| --- | --- | --- |
| Ports and Adapters | Use, narrowly | Keeps domain/application contracts independent from OCEA, MQTT, and Home Assistant while allowing existing adapters to be migrated incrementally |
| Repository | Use only for the durable meter registry | Stable IDs and source associations must survive restart; do not add repositories for transient snapshots or every entity |
| Strategy | Define one selection-policy seam; defer implementations to task 4 | Source preference can vary by resource and observation kind; a single global priority is not justified |
| Factory | Do not introduce a framework | Entry setup already owns a small, explicit composition root; constructors or focused helpers are sufficient |
| Observer/event bus | Do not introduce a generic bus | The HA coordinator handles snapshot notifications and the MQTT callback submits directly to the ingestion port; alert event semantics belong to task 6 |

The domain core should remain synchronous and deterministic where possible.
Async behavior belongs in the application ports and adapters that call OCEA,
Home Assistant storage, or MQTT.

## Main data flows

### OCEA discovery and current measurements

1. The existing config flow validates credentials and identifies accessible
   dwellings. The domain core receives no credentials.
2. The runtime starts the OCEA adapter with its current authenticated client
   and loads the persisted registry.
3. The adapter fetches and validates OCEA PDS/device data using the existing
   API models, then maps each result to a source reference and verified facts.
4. The application resolves or creates a source binding. It does not merge an
   unconfirmed binding into a physical meter.
5. The adapter maps readings to normalized observations. The application
   validates them, persists any registry changes, and builds a read-only
   snapshot.
6. The coordinator publishes that snapshot; entity platforms expose the
   selected state. Existing polling and error behavior remain intact.

### Meter association and source selection

1. A source observation identifies its `source_id` and
   `external_meter_id`.
2. The registry finds the binding or creates it as unresolved.
3. A confirmed match associates the binding with one stable `meter_id`;
   ambiguous matches remain unresolved and do not combine readings.
4. The application groups compatible observations by meter, resource, and
   quantity kind, then asks the selection policy for the HA-facing value.
5. Task 4 defines precedence, freshness, conflict handling, and fallback
   behavior. Until then, existing OCEA-only behavior is preserved.

### MQTT message

1. The integration runtime subscribes with Home Assistant's MQTT integration;
   it does not open a second broker connection.
2. The MQTT adapter validates the topic and payload against the confirmed
   producer contract, extracts source identity, and maps known values to
   normalized observations.
3. The adapter submits those observations through `ObservationIngestor`.
   Domain services receive neither topic strings nor JSON payloads.
4. The application resolves the binding, saves durable identity changes, and
   updates its snapshot. The coordinator notifies entities.
5. On entry unload, the runtime cancels the subscription and any adapter-owned
   tasks. Invalid payloads are rejected with sanitized diagnostics/logging.

Topics, payload fields, units, availability, and source configuration remain
unverified until the actual `wmbusmeters` deployment is inspected. Task 8 must
validate those details before enabling a production subscription. MQTT
Discovery creates entities owned by the MQTT integration; it does not by
itself unify them with OCEA meters. A selected HA entity-source adapter could
consume those entities, or entities from other integrations. Direct MQTT and
HA entity ingestion remain alternative paths for the same source and must not
duplicate one observation; task 4 compares the trade-offs.

### Alert and Recorder flows

- A source adapter maps only verified alert facts to `Alert` or `AlertEvent`.
  The application updates the domain snapshot; Home Assistant entity/event
  exposure follows the alert design in task 6. The current `fuiteEstimee`
  behavior remains unchanged until its meaning and migration are decided.
- The history worker requests dated measurements for a specific binding and
  period through `HistoricalMeasurementQuery`, which invokes the appropriate
  pull-source contract. It asks the Recorder adapter to publish the normalized
  results. Corrections and resume cursors remain supported. Existing external
  statistic series are migrated explicitly; the core never calls Recorder
  directly.

## Migration from the current architecture

1. **Protect observable behavior.** Add/retain tests for current OCEA polling,
   authentication, entity IDs, device identifiers, Recorder values, five-hour
   polling, history corrections, reload/unload, and safe diagnostics.
2. **Introduce the core boundary.** Add pure domain/application types without
   changing config entries or entity output. Keep HA imports outside the core.
3. **Persist identity explicitly.** Add a private registry adapter for stable
   `meter_id` and source bindings. Design the data migration from OCEA PDS
   references and handle missing/ambiguous associations without guessing.
4. **Adapt OCEA incrementally.** Wrap the current client and validated models
   behind the source adapter. Preserve B2C request, cookie, PKCE, redirect, and
   User-Agent behavior; do not replace the authentication flow as part of this
   refactor.
5. **Bridge Home Assistant projections.** Feed the coordinator and history
   worker from domain snapshots. Preserve existing entity unique IDs and
   five-hour polling. Migrate Recorder statistic IDs and private progress
   before switching meter-level IDs to the stable meter identity.
6. **Add MQTT only after its contract is verified.** Implement the adapter and
   subscription lifecycle behind the same ingestion port, or use the
   explicitly selected HA entity-source adapter when an upstream integration
   already exposes suitable values. Do not ingest the same source through both
   paths. Keep unresolved meters out of entity exposure. Topic configuration
   and payload validation are later-task work.
7. **Remove legacy paths only after parity is demonstrated.** Keep compatibility
   bridges until tests prove equivalent setup, current readings, historical
   corrections, and unload behavior.

The source-specific multi-source policy, generalized resources, alert lifecycle,
and MQTT configuration are intentionally detailed in tasks 4–6 and 8–9 rather
than pre-empted here.

## Decisions and items to confirm

1. Adopt the Ports and Adapters boundary and the small set of ports above;
   reject a generic framework or generic event bus.
2. Treat the stable source-independent `meter_id` as the target identity for
   meter-level external statistic IDs. Decide how to seed/migrate it from
   current OCEA PDS-based history and how to handle independent channels.
3. Confirm whether the domain core is released as a separately versioned
   Python library and how the integration pins it. A separate library improves
   isolation and keeps HA-specific code thin, but adds a dependency, release,
   CI, and HACS compatibility contract.
4. Task 4 must define the source-selection policy before multiple sources are
   allowed to drive the same entity.
5. Task 8 must verify the real MQTT producer, topic, payload schema, unit
   semantics, and availability behavior; no values are assumed here.
6. Task 6 must decide alert normalization and lifecycle before alert rules or
   Home Assistant events are implemented.

## Task 3 acceptance checklist

- [x] Target layers and component responsibilities are documented.
- [x] Domain, source, persistence, and Home Assistant boundaries are explicit.
- [x] Proposed ports and normalized observation contracts are described.
- [x] OCEA, association, selection, MQTT, alert, and Recorder flows are covered.
- [x] MQTT uses the native Home Assistant subscription boundary, not a domain
  broker client.
- [x] Patterns are selected or rejected with reasons.
- [x] Migration stages preserve existing behavior and flag unresolved decisions.
