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
    Component(runtime, "Entry runtime", "Home Assistant", "Owns source adapters, coordinators, ingestion callbacks, and unload cleanup")
    Component(domainCore, "Domain core", "Internal Python package", "Defines meters, source references, measurements, Alert, AlertObservation, AlertEvent, and source-neutral rules")
    Component(application, "Application services", "Python", "Coordinates discovery, association, ingestion, selection, and scoped measurement snapshots")
    Component(sourcePorts, "Application ports", "Python protocols", "Expose pull-source, direct observation-ingestion, and query contracts")
    Component(oceaAdapter, "OCEA adapter", "Existing OCEA client and typed models", "Fetches OCEA data and maps validated responses to source observations")
    Component(mqttAdapter, "wmbusmeters adapter", "Home Assistant MQTT API", "Subscribes to verified producer topics and normalizes decoded observations")
    Component(registryPort, "Identity registry port", "Python protocol", "Loads and saves stable meter, channel, and source-reference identities")
    Component(storeAdapter, "Private persistence", "Home Assistant Store", "Persists identity/association mappings and minimal alert recovery state without credentials or raw payloads")
    Component(coordinator, "HA coordinator", "DataUpdateCoordinator", "Stores Home Assistant-facing snapshots and notifies entity listeners")
    Component(historyEngine, "Historical synchronization engine", "Internal Python component", "Schedules and resumes independent series through source-neutral contracts")
    Component(historySource, "Historical source adapter", "OCEA initially", "Discovers available series and periods and normalizes historical measurements")
    Component(historyProgress, "History progress adapter", "Private Store initially", "Persists versioned series progress and recovery state")
    Component(historyPublication, "History publication adapter", "Recorder external statistics initially", "Publishes compatible dated measurements and corrections")
    Component(entities, "Entity platforms", "Home Assistant entities", "Project selected meter/dwelling state and validated alert lifecycle with stable identities")
  }

  System_Ext(homeAssistant, "Home Assistant Core", "Config entries, lifecycle, entity registry, Recorder, runtime, and native MQTT API")
  System_Ext(b2c, "Azure AD B2C", "Authenticates OCEA resident accounts")
  System_Ext(oceaApi, "OCEA resident API", "Provides dwelling aggregates, PDS readings, and history")
  System_Ext(wmbusmeters, "wmbusmeters", "Decodes and publishes radio-meter messages")
  System_Ext(mqttBroker, "MQTT broker", "Transports producer messages")

  Rel(configFlow, runtime, "Creates and reconfigures")
  Rel(runtime, homeAssistant, "Uses config-entry lifecycle and HTTP session")
  Rel(runtime, oceaAdapter, "Creates and owns")
  Rel(runtime, mqttAdapter, "Creates and owns when configured")
  Rel(application, sourcePorts, "Defines pull, ingestion, and query contracts")
  Rel(oceaAdapter, sourcePorts, "Implements pull-source contracts")
  Rel(oceaAdapter, b2c, "Authenticates through", "HTTPS")
  Rel(oceaAdapter, oceaApi, "Fetches validated source data", "HTTPS/JSON")
  Rel(wmbusmeters, mqttBroker, "Publishes decoded messages")
  Rel(mqttBroker, homeAssistant, "Delivers messages to native MQTT integration")
  Rel(mqttAdapter, homeAssistant, "Subscribes through native MQTT API")
  Rel(application, domainCore, "Applies source-neutral rules")
  Rel(application, registryPort, "Loads and saves identity associations")
  Rel(storeAdapter, registryPort, "Implements")
  Rel(storeAdapter, homeAssistant, "Persists private registry state")
  Rel(mqttAdapter, runtime, "Delivers normalized observations to entry callback")
  Rel(runtime, sourcePorts, "Calls application-owned ingestion contract")
  Rel(runtime, application, "Composes and invokes application services")
  Rel(application, runtime, "Returns ingestion result and exposes snapshots")
  Rel(runtime, coordinator, "Publishes changed snapshots through native API")
  Rel(coordinator, application, "Reads current snapshot on scheduled refresh")
  Rel(runtime, historyEngine, "Starts and stops")
  Rel(historyEngine, historySource, "Discovers availability and requests normalized measurements")
  Rel(historySource, oceaAdapter, "Uses OCEA historical queries")
  Rel(historyEngine, historyProgress, "Loads and saves progress")
  Rel(historyEngine, historyPublication, "Publishes normalized measurements")
  Rel(historyProgress, homeAssistant, "Uses private Store")
  Rel(historyPublication, homeAssistant, "Uses Recorder external statistics")
  Rel(coordinator, entities, "Notifies entity listeners")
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

OCEA is the reference source for the configured dwelling boundary and its PDS
inventory. `wmbusmeters` is an optional enrichment source for decoded radio
observations; it does not create or own OCEA dwelling inventory. Other sources
may be added through source adapters and scoped `DataSource` /
`SourceReference` objects. Any future independent reference source needs an
explicitly configured inventory scope and authorization; an enrichment source
cannot create physical meters from unmatched records. The domain must not
contain OCEA-, MQTT-, or `wmbusmeters`-specific identifiers or payload fields.

## Layers and responsibilities

| Layer | Owns | Must not own |
| --- | --- | --- |
| Domain core | Task 2 entities, source scopes, measurement channels, value validation, measurement semantics, and explicit association state | Home Assistant imports, HTTP, config entries, MQTT topics, Recorder, credentials, or source payloads |
| Application services | Orchestrating discovery/ingestion, resolving source references to domain scopes, requesting identity persistence, selecting observations, and producing meter/dwelling snapshots | Network calls, Home Assistant lifecycle, OCEA field names, MQTT JSON parsing, or entity state |
| Source adapters | OCEA authentication/API calls, historical scope and availability discovery, capability declaration and response mapping; future source-specific normalization | Assigning an uncertain physical identity, deciding a global source priority, or generic synchronization progress |
| Persistence adapter | Stable meter/channel identities; source references according to the source-specific policy below; the complete persisted lifecycle of confirmed bindings; and minimal technical alert state for idempotent recovery | Credentials, tokens, cookies, normalized measurement history, raw authenticated responses, permanent `AlertObservation` / `AlertEvent` ledgers, raw alert payloads, or persistent unconfirmed radio candidates |
| Home Assistant runtime | Config flow, entry/subentry lifecycle, async scheduling, `DataUpdateCoordinator`, platforms, diagnostics, and unload cleanup | Source-neutral business rules or implicit meter merges |
| Historical synchronization engine | Source-independent windows, progress, chunking, pagination orchestration, retries, corrections, idempotence, restart recovery, failure isolation, and worker scheduling/lifecycle | OCEA models, endpoints, occupation rules or identifiers; transport, Home Assistant entities/coordinators, or Recorder APIs |
| History progress persistence | Versioned series/period progress, cursor and retry/recheck state, isolated by actual scope, through an independent persistence boundary | Source wire models, raw payloads, universal OCEA keys, or a redundant full measurement database |
| Historical publication adapter | Map normalized dated measurements and corrections to the destination's compatible historical series; initially Recorder metadata, values and sums | Source retrieval, generic synchronization policy, physical identity assignment, or combining incompatible series |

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
- For the initial OCEA-reference design, unmatched `wmbusmeters` records,
  unestablished radio references, and their candidate association facts are
  transient only; they are not saved as durable records or exposed as dwelling
  devices. A source reference may be persisted for OCEA provenance or for an
  already-confirmed binding when required by the identity contract, never as a
  way to retain an unconfirmed radio candidate.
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
  information. Existing entity unique IDs and device identities remain
  unchanged during the first migration step. The estimate sensor and
  estimate-derived binary leak sensor keep their existing meanings and
  behavior; neither is repurposed as an API alert or used as an alert fallback.
- The OCEA historical source supports both PDS-scoped meter history and
  dwelling aggregates. The separate Recorder publication adapter preserves
  PDS IDs based on `local_id` and PDS ID without fluid, and dwelling/fluid
  aggregate IDs. Any later `meter_id` or `channel_id` mapping requires a
  tested mapping from current Recorder IDs and private progress.
- Current statistic identity and calculation are compatibility contracts, not
  design choices to revise here: preserve the existing PDS and dwelling
  statistic IDs, units, period values, running sums, corrections, occupation
  bounds, and private progress keys. A future mapping to `meter_id` or
  `channel_id` requires a separately designed and tested Recorder migration.
- Once the OCEA alert contract is validated, project active alert state through
  distinct stable entities and lifecycle occurrences through stable event
  entities scoped to a dwelling or meter, not one entity per alert. Preserve
  the current estimate entities and Recorder series. Recorder is user-facing
  history, not a guaranteed permanent alert ledger; notifications are not
  enabled by this architecture and dismissal is not acknowledgement.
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
| `ObservationIngestor.ingest(source_id, observations)` | Entry-runtime callback for a selected push source → application | Validates each observation's source scope and optional reference, persists justified identity changes, applies association and alert lifecycle rules, and returns the ingestion outcome |
| `IdentityRegistry.load()` / `save(snapshot)` | Application → persistence adapter | Loads/saves one private snapshot containing stable meter/channel identities, source references/associations, and the minimal validated technical alert-recovery state |
| `MeterQuery.snapshot(scope)` | HA coordinator → application | Returns a read-only, source-neutral current snapshot suitable for HA projection |
| `HistoricalMeasurementQuery.discover()` / `fetch(series, window, page)` | History engine → source adapter | Discovers supported scopes, series, bounds and capabilities; returns normalized measurements and explicit page/completeness or failure outcomes for the requested window |
| `HistoryProgress.load(series)` / `save(series, state)` | History engine → progress persistence | Loads and saves versioned, isolated synchronization and recovery state without depending on the source or publication backend |
| `HistoricalPublisher.publish(series, measurements, changes)` | History engine → publication adapter | Publishes normalized measurements and corrections idempotently under the destination's compatibility contract and reports an explicit outcome |
| `MeasurementSelectionPolicy.select(candidates, resource, quantity_kind)` | Application service → policy | Selects only semantically compatible observations; concrete policy is specified in task 4 |

A normalized measurement observation must include a source reference, resource,
quantity kind, value, explicit unit, and either a measurement time or a period.
Optional source record IDs and quality facts may be included. An alert report
is normalized separately as an `AlertObservation` with its owning `source_id`,
actual source scope, optional source reference and business context. Neither
contract contains a raw MQTT payload, OCEA response, or HA entity object.

### Ingestion authority and result

`source_id` is the configured `DataSource` on whose behalf this ingestion is
executed. It is the authoritative context for the call, not a value inferred
from an external reference or a physical-meter identity. The application
verifies that it identifies a configured `DataSource` and is the source
associated with the invoking entry callback. Every observation must be
attributable to that source. If an observation carries its own `source_id`, it
must match the call's `source_id`; a `SourceReference`, when supplied, must
resolve to the configured `DataSource` identified by that argument, whether or
not the observation also carries a `source_id`. An observation with neither a
matching `source_id` nor a resolvable reference, or with unknown,
contradictory, or cross-source provenance, is rejected. The application never
silently rewrites provenance or moves an observation to another source.

The application, not the transport adapter, owns validation and business
decisions after normalization. It verifies source/reference/context
consistency, applies automatic-association gates and lifecycle transitions,
checks association eligibility for current state, validates measurement
resource/quantity/unit/period semantics, selects compatible measurements, and
deduplicates or cautiously correlates alert observations. It stages accepted
changes, persists only justified identity, association, or minimal
alert-recovery changes, and commits them to the in-memory domain snapshot only
after required persistence succeeds. If persistence fails, it discards the
staged changes, retains the last accepted snapshot, and returns a processing
error. An opaque
`external_reference_id` and its scope remain source identity; neither is proof
of a physical meter or a replacement for `meter_id`.

The adapter validates the external transport contract, rejects malformed
payloads, and normalizes only fields whose meaning is verified. It may report
the source facts needed for automatic association, but it does not confirm
that association or choose the final measurement source.

The logical ingestion result distinguishes:

| Result | Meaning | Coordinator action |
| --- | --- | --- |
| Accepted, published snapshot changed | At least one valid observation changes the Home Assistant-facing snapshot | Publish the refreshed snapshot |
| Accepted, no published change | Valid input changes no projected state, even if technical bookkeeping was refreshed | Do not notify listeners |
| One or more observations rejected | The result identifies rejected observations and sanitized reasons; valid observations in the same batch may still be accepted | Notify only if accepted observations changed the published snapshot |
| Processing error | The application could not complete ingestion; the error is surfaced to the caller, not converted to a successful no-op | Do not publish a success-shaped snapshot |

These outcomes are not mutually exclusive for a batch: accepted observations,
rejections, and a published-state change can coexist. The result therefore
reports rejected items separately from whether the published snapshot changed.
No concrete Python result type or method signature beyond the existing
`ingest(source_id, observations)` contract is prescribed here.

`PullSource` is needed for OCEA's request/response data. The selected future
`wmbusmeters` path is a direct subscription through Home Assistant's native
MQTT API; do not build a parallel HA-entity-source adapter. Task 8 must still
verify the deployed topic and payload contract before implementation. Registry
lookup alone is not a measurement source. No generic event bus is introduced.

### Asynchronous ingestion and coordinator notification

The Home Assistant entry runtime composes the source callback, application,
and existing `DataUpdateCoordinator`. For a pushed source, the transport
adapter validates and normalizes a message, then passes its observations and
configured `source_id` to the entry-runtime ingestion callback. That callback
invokes the application contract. The application validates provenance and
business rules, stages accepted changes, persists only justified technical
state, and commits the in-memory changes only after required persistence
succeeds. It returns the ingestion result; the runtime-owned callback obtains
a fresh application snapshot and publishes it only when the result says the
Home Assistant-facing state changed.

For the target Core version, the runtime uses the native
`DataUpdateCoordinator.async_set_updated_data(data)` API to set coordinator
data and notify its registered entity listeners; it does not call
`async_request_refresh()` merely to expose a snapshot already produced by
ingestion. The method is present in
[Home Assistant Core 2026.7.3](https://github.com/home-assistant/core/blob/2026.7.3/homeassistant/helpers/update_coordinator.py).
It also resets the coordinator's next refresh countdown according to its
configured `update_interval`; the existing five-hour interval value is not
changed, and no competing timer is introduced. In practice, the next scheduled
coordinator refresh is five hours after the latest coordinator update, including
a pushed update; this is the native method's scheduling behavior, not a second
polling policy. Coordinator notification is a Home Assistant projection
concern only. It does not perform association, measurement validation, or
source selection, and coordinator-wide update success does not replace
per-source freshness and availability checks in the application snapshot.

The adapter isolates failures per incoming message. An invalid payload or
rejected observation is reported with a sanitized reason and does not cancel
the MQTT subscription or prevent later messages from being processed. A
processing error is surfaced and logged without raw payloads or account data;
the last accepted snapshot remains in place and no coordinator notification is
sent unless another accepted observation changed it. The entry runtime
registers the subscription and callback cleanup with config-entry unload.

```mermaid
sequenceDiagram
  participant Source as MQTT source
  participant Adapter as wmbusmeters adapter
  participant Runtime as Entry runtime callback
  participant App as Application
  participant Registry as IdentityRegistry
  participant Coordinator as DataUpdateCoordinator
  participant Entities as HA entity listeners

  Source-->>Adapter: Message
  Adapter->>Adapter: Validate contract and normalize verified fields
  Adapter->>Runtime: Observations + configured source_id
  Runtime->>App: ingest(source_id, observations)
  App->>App: Validate provenance, business rules, and projected state
  App->>App: Stage accepted changes
  opt Justified identity or alert-recovery change
    App->>Registry: Save private snapshot
    Registry-->>App: Persistence result
  end
  App->>App: Commit accepted in-memory changes
  App-->>Runtime: Ingestion result
  alt Published snapshot changed
    Runtime->>App: Read current snapshot
    App-->>Runtime: Updated snapshot
    Runtime->>Coordinator: async_set_updated_data(snapshot)
    Coordinator-->>Entities: Notify listeners
  else Accepted unchanged or observations rejected
    Note over Runtime,Coordinator: Do not notify coordinator listeners
  else Processing error
    App-->>Runtime: Surface processing error
    Runtime->>Runtime: Report sanitized error and keep subscription active
  end
```

### Measurement validation and selection

Source adapters keep wire fields and source-specific identifiers at their
boundary. They normalize a measurement only when its resource, quantity kind,
unit, and time semantics are supported by evidence; the domain validates that
normalized shape, and the application evaluates it for the requested scope.
Current-state selection is per `(meter_id, resource, quantity_kind)` and, for
period consumption, per comparable interval. It admits only valid,
fresh observations with compatible known units and a `confirmed` association.
The configured per-kind source reliability, verified quality, and recency
resolve candidates only when the values and periods are comparable. An
unresolved equal-rank conflict yields no selected value and retains both
provenances.

An index is not period consumption; an instantaneous rate or power value is
not a total. This architecture introduces no aggregation, interpolation,
derived delta, or implicit zero. A missing, invalid, stale, unavailable, or
incompatible observation cannot clear a valid value from another eligible
source, and the absence of an eligible value is unknown/unavailable, never
zero. The detailed compatibility, freshness, source-rank, quality, and
conflict policy remains in [task 4](task-4-multi-source-management.md); the
resource, unit, quantity, and time vocabulary remains in
[task 5](task-5-fluids-measurements.md).

Historical retrieval is a separate query path: OCEA dwelling aggregates and
PDS history remain attributable to their actual OCEA source scopes and may be
imported without any confirmed physical-meter association. Association changes
affect only future current-state eligibility; they never reattribute past
observations or rewrite Recorder history.

The Recorder adapter consumes normalized dated measurements and creates
Home Assistant metadata/records. Its statistic ID formatter must distinguish
meter series from dwelling aggregate series and use a `channel_id` when
independent meter registers/channels require it. The current PDS series are
identified by the OCEA dwelling/PDS pair and exclude fluid from the statistic
ID; dwelling aggregates remain dwelling/fluid-scoped. The precise mapping
from those current IDs and private history progress to any future domain
identity is a migration contract, not part of a source adapter.

### Alert normalization and lifecycle

`Alert` is the canonical, source-independent business incident. It owns
normalized category, optional severity and meter/dwelling context, canonical
status, occurrence/lifecycle times, and local acknowledgement state; it has no
source identifier or source-specific reference. `AlertObservation` is one
source's report about that incident and owns `source_id`, optional
`source_alert_id` / `source_event_id`, source scope, optional
`source_reference_id`, source status/category/level/acknowledgement, and
validated source times. Several observations may support one `Alert`.
`AlertEvent` records a meaningful change in the canonical lifecycle and may
refer to the observation that caused it; it is not a poll record.

The source adapter is responsible for validating and normalizing externally
reported fields while preserving source values and scope. The application
validates reference ownership and context: each observation belongs to exactly
one `DataSource` through `source_id`; if it has a `SourceReference`, that
reference must belong to the same source, and any meter/dwelling context must
agree with it. Contradictions are excluded from normalized alert state, not
repaired by reassociation. A missing source reference is valid when the source
does not identify a separate business object.

Correlate reports conservatively: use verified source-scoped alert/event
identities where available, or a documented source-local fingerprint only
when its fields and semantics are stable. Cross-source correlation additionally
requires a confirmed shared meter and compatible category/occurrence intervals.
Otherwise retain separate alerts and observations. A repeated unchanged poll
does not create another lifecycle event; a recurrence after resolution is a
new alert. Keep canonical status (`new`, `active`, `resolved`, `archived`)
separate from local acknowledgement and source-reported acknowledgement.
Absence from a failed, partial, or semantically unverified snapshot does not
resolve an alert.

No OCEA alert mapping or local alert rule is enabled by this target alone.
Once its contract is validated, OCEA is authoritative for OCEA-reported alert
incidents; `fuiteEstimee` remains a separate OCEA estimate and is never an
alert fallback. A future MQTT adapter may normalize only explicit,
driver-verified alarm fields; measurements do not imply alerts and no local
threshold rule is introduced here. The detailed lifecycle, correlation,
deduplication, and exposure rules are in
[task 6](task-6-alerts-events.md); no remote acknowledgement, closure, or
deletion is introduced.

## Persistence and restart guarantees

- Persist stable domain identities (`meter_id`, `dwelling_id`, and any required
  `channel_id`) and confirmed associations in the private identity registry.
  Source-reference persistence follows the source-specific policy below. Never
  persist an association candidate or candidate proof for a reference that has
  never been confirmed.
- For a confirmed binding, persist its complete lifecycle: `confirmed`,
  `temporarily_unverifiable`, or `invalidated`. An invalidated binding remains
  terminal after restart and is not recreated, revived, or reassigned silently.

### SourceReference persistence policy

Persisting `unestablished` OCEA references is specific to OCEA's role as the
reference source for the dwelling inventory. The following policy applies to
that first OCEA-reference / optional `wmbusmeters` enrichment design only:

| Source reference | Association state | Persistence |
| --- | --- | --- |
| OCEA | `unestablished` | May persist the OCEA reference to preserve inventory provenance and scope; this does not persist an association candidate or candidate proof. |
| OCEA | `confirmed` | Persist the reference with its binding and only the minimum evidence required to reverify it. |
| OCEA | `temporarily_unverifiable` | Persist the reference and binding state with the minimum restart evidence. |
| OCEA | `invalidated` | Persist the reference and terminal invalidation with the minimum evidence needed to prevent revival. |
| `wmbusmeters` | No confirmed association | Do not persist the reference or radio record; keep it in memory only for discovery and automatic matching. |
| `wmbusmeters` | Unconfirmed candidate or ambiguous match | Do not persist the reference, candidate, or candidate proof. |
| `wmbusmeters` | `confirmed` | Persist the reference with its binding and only the minimum evidence required to reverify it. |
| `wmbusmeters` | `temporarily_unverifiable` or `invalidated` after confirmation | Persist the confirmed binding's lifecycle state and minimum restart evidence; invalidation remains terminal. |

This is not a universal policy for future `DataSource` types; define their
reference-retention rules explicitly before enabling them. An opaque external
reference and its source scope preserve provenance but never prove physical
identity. A candidate does not become durable merely because a
`SourceReference` exists in memory. Apply Task 4's automatic-only association
gates and lifecycle: temporary source absence makes a confirmed binding
`temporarily_unverifiable`, not `invalidated`, and no user choice or manual
reconciliation is introduced.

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
- Keep history progress behind its own port, independent of source, publication
  and the identity registry. Initially preserve the current private Store
  including its cached daily values as described in
  [Historical measurements by source scope](#historical-measurements-by-source-scope).
  Its progress keys are migration-sensitive, not universal domain identities.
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
| Repository | Use narrowly for durable identity/association state and the separate history-progress port | Recovery state must survive restart; do not add a repository for transient snapshots or a redundant measurement database |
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

OCEA remains authoritative for the configured dwelling/PDS inventory. An
OCEA `local_id`, PDS ID, `Device.id`, and `Device.pdsId` are source references
with different scopes and meanings; none is silently promoted to a physical
meter ID. The API's current statistic identities continue to use the OCEA
dwelling/PDS or dwelling/fluid basis, not the domain meter identity.

### Historical measurements by source scope

The history engine is initially an internal component of this integration,
usable with OCEA alone. It depends only on normalized measurements and the
contracts below, not OCEA identifiers, occupations, endpoints or response
models, a transport protocol, Recorder, HA entities or coordinators. The HA
runtime composes and starts/stops it; the engine owns its synchronization
schedule and lifecycle. This is a focused extraction, not a generic framework.
An independent shared Python package is deferred until another real integration
needs the same behavior, stable contracts and ownership are agreed, and a
separately justified migration and maintenance plan exists.

The four responsibilities cooperate as follows:

1. **Historical source adapter.** Discover actual scopes and series, expose
   validated availability bounds and capabilities, fetch a requested window
   and optional page, and normalize dated measurements with units, quantity,
   time semantics, scope and provenance. Distinguish complete empty results
   from partial or unavailable discovery and incomplete pages; translate
   source errors into explicit outcomes, including retryable failures and
   request-size limits. Bounds, pagination and correction support may differ
   or be absent; the engine must not assume a capability that was not declared.
   The OCEA adapter or an OCEA-specific policy validates all occupations,
   including future overlaps, and derives non-overlapping available periods,
   vacancies and installation bounds. The engine receives those validated
   periods, not `OCEAOccupation`. A failed or partial discovery must not be
   mistaken for an authoritative empty set or delete valid history.
2. **Synchronization engine.** For each stable, source-qualified series and
   independent availability interval, schedule bounded windows, backfill and
   resume cursors, adapt chunks or paginate only where supported, retry with
   backoff, recheck supported overlap/correction windows and isolate failures
   between series. Process normalized results idempotently; do not treat a
   missing measurement as zero or deletion without an explicit source
   contract. Interval and boundary conventions are explicit, not assumed from
   a particular API. Changed availability requires reconciliation against the
   validated intervals, not merely removal of obsolete progress entries.
3. **Progress persistence.** A separate port and adapter load/save versioned
   state keyed by a stable opaque series identity with explicit source and
   scope; period progress, cursors, chunk limits, retry count/next eligibility
   and recheck position are isolated for dwellings, meters, channels or other
   supported scopes. No OCEA identifier is a universal key. Validate state and
   recover safely after interruption. Preserve the existing OCEA private Store,
   its hashed dwelling key, statistic-ID series keys, period keys and persisted
   values during initial extraction. Any format or key migration must specify
   versioning, mapping, recovery on failure and backward compatibility where
   possible, and be tested before activation. Do not retain raw source payloads
   or create a redundant complete history database. The current Store also
   caches daily values needed for corrections; keep or explicitly migrate
   that data until an equivalent, tested recovery strategy exists.
4. **Historical publication adapter.** Map normalized dated measurements to
   the destination independently of the source and engine. The initial HA
   adapter owns Recorder metadata, daily states and cumulative sums, updates
   and corrections. Preserve existing PDS (`local_id` plus PDS, no fluid)
   and dwelling (`local_id` plus fluid) statistic IDs, units, metadata,
   existing historical series and Recorder ownership. Never merge PDS and
   dwelling series or incompatible channels. Another backend is possible
   later but is not implemented or required now.

The publication contract must specify its durable acknowledgement and replay
semantics; enqueuing a Recorder write is not by itself proof of durability.
Do not advance durable progress past unacknowledged results unless persisted
replay state ensures recovery. If publication and progress cannot be committed
atomically, a crash between them must result in safe idempotent replay, not
missing data or duplicated sums. Preserve current OCEA semantics for partial
responses, adaptive HTTP 413 chunking, period-local retries, inclusive calendar
boundaries, the last completed day, recent overlap, historical correction
checks and independently failing series. Do not invent capabilities for other
sources.

OCEA PDS and dwelling references retain their actual source scope; neither
requires a confirmed physical-meter association. Available periods limit
requests and valid cached days, while a changed or removed period must not
erase days still covered by another valid period. Current Recorder imports can
update matching timestamps but do not delete previously published rows that
later fall outside corrected periods or installation bounds. Therefore cache
reconciliation alone cannot guarantee that Recorder contains no stale vacancy
rows; a separate, explicitly designed and tested publication/cleanup task is
required before claiming that guarantee. The extraction must not silently
discard existing statistics or weaken correction behavior.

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
task 8. Keep the decoded JSON `id` distinct from `meter` (driver name), `name`
(configured name), MQTT topic segments, and `$METER_ID`; `id` is a physical
serial only when the deployed driver contract proves that meaning. Until then,
no OCEA/radio association is confirmed and radio-only devices stay unexposed.

### Alert and Recorder flows

- A source adapter maps verified report facts to `AlertObservation`; the
 application validates context, performs only justified correlation, updates
 the canonical `Alert`, and emits `AlertEvent` only for meaningful lifecycle
 changes. The current `fuiteEstimee` behavior remains an estimate and is not
 promoted to an alert.
- The history engine queries the historical source for normalized dated
 measurements and validated availability, records independent progress via
 the progress port, and sends results to the publication adapter. Separate
 OCEA occupation periods contribute to the same dwelling/PDS series.
 Corrections, resume cursors and existing statistic IDs remain compatible;
 the engine never calls Recorder directly.

The private identity snapshot stores only the validated source identity/status
needed for idempotence and restart recovery. It is not a durable collection of
`AlertObservation` or `AlertEvent` records. Home Assistant Recorder stores
user-facing entity and event history under its normal retention policy; no
permanent alert ledger is added.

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
5. **Bridge Home Assistant projections and extract history progressively.**
   Feed the coordinator from domain snapshots. Separate history source
   discovery/fetching, synchronization mechanics, private progress and
   Recorder publication from `history.py` behind the contracts above; do not
   replace historical queries with current snapshots. Preserve existing entity unique IDs,
   current PDS IDs (`local_id` plus PDS, without fluid), dwelling aggregate
   IDs (dwelling plus fluid), private progress, and five-hour polling. Do not
   migrate these IDs to domain identities until the meter/channel/dwelling
   mapping is defined and tested. Retain the current Store format and cached
   daily values initially; establish parity and restart/correction tests at
   each extraction step. Any state migration and Recorder cleanup require
   explicit, separately tested designs.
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
7. For asynchronous ingestion, let the entry runtime forward normalized
   observations to the application and publish only changed snapshots through
   Core's existing `DataUpdateCoordinator.async_set_updated_data`. Do not add a
   generic event bus or let the coordinator make domain decisions.
8. Apply the source-specific `SourceReference` persistence table above only to
   the initial OCEA-reference / optional `wmbusmeters` design. Define retention
   explicitly for each future source before enabling it.

### External validation gates

These gates condition source adapters and mappings; they do not weaken the
source-neutral business rules above.

| Area | Established | Not established | Required before behavior is fixed |
| --- | --- | --- | --- |
| OCEA device records | The PDS lookup uses `Device.pdsId`; `Device.numeroSerie` is the optional physical serial field. The current [API reference](../api/openapi.yaml) requires a nonempty string PDS ID. | `Device.id` is optional in the documented schema, the direct dwelling-device response is unobserved, and PDS/device cardinality and `Device.id` stability are unknown. | Validate authorized responses and identifiers. Until a present, valid `Device.id` exists, that device cannot be an automatic-association candidate; never synthesize one from PDS or serial values. |
| `wmbusmeters` MQTT | The producer publishes decoded JSON; its `meter` and `name` fields are respectively driver and configured display names in the described producer model. | Deployed topic, payload schema, per-driver `id` semantics, units, timestamps, quality, cadence, availability, and offline behavior are unverified. | Inspect the deployed configuration and non-sensitive representative payloads; verify the exact serial field and measurement semantics before subscribing or matching. |
| Serial comparison | Physical serial is the only selected cross-source match key; `Device.id`, `Device.pdsId`, PDS, topic, driver, configured name, and transport IDs are not substitutes. | Manufacturer/source-specific case or formatting equivalence is not generally established. | Preserve source text; use only the approved conservative canonicalization. Add source-specific equivalence only with documented contract evidence and collision tests. |
| OCEA measurements | Current supported OCEA mappings are cold water, warm water, and CETC thermal energy, with known integration units and period-history behavior. | Other fluids/units, exact server aggregation boundaries, and overlap between dwelling and PDS totals remain unverified. | Add mappings or transforms only after validating representative responses. Do not add dwelling and PDS series, interpolate, or derive consumption implicitly. |
| OCEA alerts | Four read endpoints are discovered in the [API inventory](../api/inventory/endpoints.yaml): dwelling current/completed alerts and account-level threshold current/history. | No representative response payloads, complete field types, stable source alert IDs, role permissions, snapshot completeness, or wire date/unit semantics are confirmed; see [API data-format gaps](../api/data-formats.md). | Obtain authorized, minimized responses and verify scope, identity/fingerprint, status, timestamps, units, and complete-snapshot semantics before polling, correlation, or resolution behavior. |

## Task 3 acceptance checklist

- [x] Target layers and component responsibilities are documented.
- [x] Domain, source, persistence, and Home Assistant boundaries are explicit.
- [x] Proposed ports and normalized observation contracts are described.
- [x] OCEA, scoped measurements, association, selection, future ingestion,
  alert, and Recorder flows are covered.
- [x] OCEA inventory ownership, wmbusmeters enrichment, and source-qualified
  identifiers remain separate from physical domain identity.
- [x] Alert, observation, and lifecycle-event responsibilities, integrity,
  correlation, acknowledgement, and persistence boundaries are explicit.
- [x] Measurement compatibility, selection, unknown/unavailable behavior, and
  non-retroactive history attribution are explicit without adding calculations.
- [x] The private identity snapshot contract explicitly includes only the
  minimal technical alert-recovery state, with Recorder retaining visible
  user history.
- [x] Any future direct MQTT path is constrained to Home Assistant's native
  subscription boundary, not a domain broker client.
- [x] Patterns are selected or rejected with reasons.
- [x] Migration stages preserve existing behavior and identify external
  evidence gates.
- [x] External API and deployed-source uncertainties are separated from
  validated architecture decisions.
- [x] Asynchronous ingestion, result handling, coordinator notification, and
  callback/subscription cleanup are explicit and use the verified Core API.
- [x] `source_id` authority, observation provenance validation, rejected
  observations, and processing errors have distinct outcomes.
- [x] `SourceReference` persistence is explicit per source and association
  state, without generalizing the initial policy to future sources.
