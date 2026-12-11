# Task 6 — Unified alerts and events

This document designs a source-independent alert lifecycle and Home Assistant
exposure. OCEA's alert API is the intended source of truth for OCEA-reported
incidents once its response contract is validated and ingestion is implemented;
the current estimate-based binary sensor remains an estimate projection, not
the source of truth for OCEA alerts. Its existing behavior and identity are
preserved. This document does not implement API polling, local alert rules, or
new entities.

## Evidence and current behavior

The existing integration exposes two leak indicators derived from consumption
readings:

- [`OCEALeakBinarySensor`](../../custom_components/ocea_smart_building/binary_sensor.py)
  is available for supported water meters. It is on when the latest
  `estimated_leak` is greater than zero, off when it is zero, and unknown when
  the value is absent. Its unique ID is based on the dwelling, PDS, and
  `fuite_detectee`.
- [`OCEAMeterSensor`](../../custom_components/ocea_smart_building/sensor.py)
  exposes the numeric estimate when OCEA supplies one. It is a reading, not
  an alert lifecycle or an independently detected leak event.

The current binary alert is derived from `estimated_leak > 0`, rather than the
OCEA alert records designed for that purpose. It cannot represent OCEA's
reported alert category, source lifecycle, or occurrence dates, and is not the
source of truth for OCEA alerts. Preserve its existing estimate-derived
behavior; expose confirmed OCEA alerts through new entities instead. The
numeric estimate remains a separate measurement and must not be used to invent
an alert or silently act as a fallback when the alert API is unavailable.
There is no configurable threshold engine or shared alert model today. The
binary sensor's Recorder history describes its old projection, not the source
event's actual start or end time.

The portal bundle supplied for this review confirms four read calls, all
currently unimplemented in this integration: account-level current/history
threshold alerts and dwelling-level current/completed alerts. Its UI:

- Fetches current dwelling alerts, filters that list to `Fuite`, and displays
  leak level, start/end dates, fluid, meter serial/location, total loss, and
  average flow. The UI formats total loss as `m³` and average flow as `L/h`.
- Fetches completed dwelling alerts and maps them to its leak-history view
  without retaining `typeAlerte` in that UI model. Do not infer the completed
  feed's full category set from this presentation.
- Fetches current and historical threshold alerts separately. Its model
  displays period, fluid, meter serial/location, exceeded volume, and
  threshold; UI labels format the volume/threshold in `m³`. The UI fetches
  these account-level lists only for a particular portal role, so Home
  Assistant access/authorization must be verified rather than assumed.
- Declares alert codes `Fuite`, `Declipsage`, `Depassement`, `Residuel`, and
  `Autre`. Portal labels describe `Declipsage` as a detached RFC distributor
  or water-meter transmitter, and `Residuel` as a consumption difference
  against a percentage threshold. These descriptions establish useful
  candidate meanings, but do not prove that every value is returned by a
  given endpoint.

The bundle confirms portal calls and display mappings, not actual response
payloads. It does not surface a stable source alert ID in the displayed alert
models. The OpenAPI reference likewise lacks a validated complete schema;
field requirements, wire date formats, role restrictions, recurrence
semantics, and actual units/types still need authorized response evidence.
Portal labels such as `En cours`, `Acquittée`, and `Terminée` are not, by
themselves, a verified response status field. See the [API inventory](../api/inventory/endpoints.yaml),
[OpenAPI reference](../api/openapi.yaml), and [API data-format gaps](../api/data-formats.md).

Other portal timeline labels include occupant changes, meter installation or
removal, consent changes, and alert-rule/group configuration changes. They are
present in the portal's event/translation catalogue, but are not established
as alert records from these four feeds. Keep such audit or configuration
events distinct from meter alerts unless a separate source contract confirms
them.

The portal UI also describes OCEA-managed alert rules: leak monitoring can
reference a minimum flow (`Qmin`, displayed in `L/h`) and a duration; threshold
rules can be hourly, daily, weekly, or monthly and target a PDS or PDS group;
residual rules use a consumption difference with a ± percentage threshold.
Notification frequencies and acknowledgement-reason labels are also shown.
These are portal configuration semantics, not proof that the alert-read
endpoints return rule definitions or acknowledgement fields. The integration
should consume OCEA-reported alerts rather than reimplementing these server
rules.

The repository's [read-only policy](../api/READ_ONLY_POLICY.md) excludes
server-side alert acknowledgement, closure, or deletion. A future local
acknowledgement must not be presented as an OCEA acknowledgement.

Config-entry diagnostics are implemented separately from alert ingestion. They
report account, per-dwelling coordinator, and history status; Home Assistant
redacts credentials, dwelling/PDS IDs, serial numbers, and location. The
diagnostics payload does not include an alert lifecycle because alert records
are not currently ingested.

## Domain model

Refine Task 2's source-to-alert relationship to preserve source provenance
while permitting safe deduplication:

| Object | Responsibility | Important fields |
| --- | --- | --- |
| `Alert` | One canonical business incident, possibly supported by one or more source observations. | `alert_id`; optional `meter_id`, `dwelling_id`; normalized `category`; optional `severity`; lifecycle `status`; `first_seen_at`; optional `occurred_at`, `resolved_at`; acknowledgement metadata; safe description/details |
| `AlertObservation` | One source's report or snapshot about an alert. | `observation_id`; `alert_id`; `source_id`; optional `source_alert_id`, `source_event_id`, and `source_reference_id`; `source_scope`; optional `meter_id`, `dwelling_id`; source category/level/status; optional source acknowledgement status; source start/end times; `first_seen_at`, `last_seen_at`; sanitized source facts |
| `AlertEvent` | One meaningful lifecycle change to the canonical alert. | `alert_event_id`; `alert_id`; event type; `occurred_at`; `observed_at`; optional originating observation or local actor type |

`AlertObservation` is a refinement of the earlier `Alert.source_id` field:
the source belongs to each observation, while the canonical alert can have
several observations. If no cross-source match is justified, create separate
alerts, each with its own observation. Do not discard a source report when
correlation is uncertain.

These are logical domain records, not a promise to persist every observation.
Persist only the validated source identity/status needed for idempotent
recovery across restarts. Do not retain a separate permanent `AlertEvent`
ledger; Home Assistant Recorder provides user-facing entity/event history.

### Persistence responsibility

The existing private identity persistence adapter is also the responsible
component for the small technical recovery state of alerts; no new storage
mechanism or permanent alert repository is introduced. The application loads
and saves this state through the same `IdentityRegistry.load()` /
`save(snapshot)` logical contract used for stable identities and confirmed
associations. This is a complementary section of the private snapshot, not a
separate store. This ownership keeps alert recovery consistent with the other
private architectural persistence.

The persisted alert recovery state is limited to validated information needed
to recognize and deduplicate a known source report across restart, such as the
`source_id`, source-scoped alert or event identity when verified, source scope,
normalized status useful for replay, and the last validated observation
timestamp or fingerprint fields already defined by this document. It must not
contain raw authenticated payloads, credential data, resident/dwelling details
used only for presentation, or a permanent copy of `AlertEvent`.

Home Assistant Recorder remains responsible for user-visible entity and event
history. The private store prevents repeated lifecycle transitions after a
restart; it does not duplicate or replace Recorder history. Alert payload
details, descriptions, measurements, and event ledgers remain outside this
technical persistence unless later evidence and a documented need justify a
separate minimum field.

The model must distinguish:

- **Occurrence time** supplied by a source from **observation time** when the
  integration retrieved it.
- A source's unmodified category/level from the normalized category/severity.
- An ongoing condition from an event that happened once.
- A source-reported fact from a locally derived interpretation.
- An alert from any associated measurement, such as a leak-volume estimate.

Keep source-specific fields optional. Unknown values stay unknown. Never copy
credentials or raw authenticated payloads into the alert model. Retain external
identifiers only in source-scoped reference fields required for correlation;
do not expose them, resident/dwelling details, or serial numbers in alert
descriptions, logs, or diagnostics.

```mermaid
classDiagram
  class DataSource {
    +source_id
  }
  class SourceReference {
    +source_reference_id
    +source_id
    +external_reference_id
    +scope
  }
  class PhysicalMeter {
    +meter_id
  }
  class Dwelling {
    +dwelling_id
  }
  class Alert {
    +alert_id
    +meter_id?
    +dwelling_id?
    +category
    +severity?
    +status
    +first_seen_at
    +occurred_at?
    +resolved_at?
    +acknowledged_at?
  }
  class AlertObservation {
    +observation_id
    +alert_id
    +source_id
    +source_alert_id?
    +source_event_id?
    +source_scope
    +source_reference_id?
    +meter_id?
    +dwelling_id?
    +source_category?
    +source_level?
    +source_status?
    +source_acknowledgement_status?
    +source_started_at?
    +source_ended_at?
    +first_seen_at
    +last_seen_at
  }
  class AlertEvent {
    +alert_event_id
    +alert_id
    +event_type
    +occurred_at
    +observed_at
    +originating_observation_id?
  }

  DataSource "1" -- "0..*" SourceReference : identifies source objects
  DataSource "1" -- "0..*" AlertObservation : reports
  SourceReference "0..1" -- "0..*" AlertObservation : may identify
  PhysicalMeter "0..1" -- "0..*" AlertObservation : may concern
  Dwelling "0..1" -- "0..*" AlertObservation : may concern
  Alert "1" -- "1..*" AlertObservation : supported by
  Alert "1" -- "0..*" AlertEvent : lifecycle
  AlertObservation "0..1" -- "0..*" AlertEvent : may originate
```

### Observation integrity

- An `AlertObservation` belongs to exactly one `DataSource`, identified by
  `source_id`.
- A populated `source_reference_id` must resolve to a `SourceReference` whose
  `source_id` is identical to the observation's `source_id`. This prevents a
  reference from being used to attribute a report to a source that does not own
  it.
- If the observation has `meter_id` or `dwelling_id`, its context must be
  compatible with the context of the referenced `SourceReference`, when present.
  For example, a dwelling or meter identity that contradicts the reference is
  invalid and must not be silently reassociated or normalized into agreement.
- Contradictory context is source-data inconsistency, not an opportunity for
  heuristic reassociation or observation merging. Reject it from normalized
  alert state until reliable source data resolves the conflict.
- A source reference is optional. A source may report an alert for a scope that
  has no distinct `SourceReference`; the absence of a reference does not make
  the observation invalid.

### Category and severity mapping

Normalize only source meanings that have been verified. Preserve the original
source code alongside the normalized value.

| OCEA declaration | Candidate normalized category | Current decision |
| --- | --- | --- |
| `Fuite` | `water_leak` | The portal uses this as the current dwelling leak-alert filter and displays leak-specific details. Verify actual payload values and scope. |
| `Depassement` | `consumption_threshold` | The portal has separate current/history feeds and displays exceeded volume and threshold in `m³`; verify payload semantics and units. |
| `Declipsage` | `device_detachment` (candidate) | Portal text distinguishes an unclipped RFC distributor from a water-meter transmitter; validate source records before normalizing. |
| `Residuel` | `consumption_deviation` (candidate) | Portal labels describe a consumption difference against a ± percentage threshold; verify the alert payload and calculation semantics. |
| `Autre` or an unrecognized value | `other` / `unknown` | Preserve the raw category; never reject the entire alert. |

For leak alerts, the portal displays `Zero`, `Un`, `Deux`, `Trois`, and
`NonDetermine` as leak-specific levels; its UI text compares levels to a
micro-leak, dripping tap, stream, or open tap. Preserve these source values as
`source_level`; do not map them directly to a generic cross-category severity.
The UI formats `perteTotale` as `m³` and `debitMoyen` as `L/h`, and
`volumeDepassement`/`seuil` as `m³`. Treat these as display-level evidence:
verify wire values and whether they are cumulative, interval, or threshold
values before creating `Measurement` records or normalized severity.

## Lifecycle

Use an alert `status` of `new`, `active`, `resolved`, or `archived`, and keep
acknowledgement as an independent property:

| Status / property | Meaning |
| --- | --- |
| `new` | First accepted observation, before the alert is projected as an active or completed incident. Usually a short-lived ingestion state. |
| `active` | A verified source reports the condition as ongoing. |
| `resolved` | A source explicitly reports completion or an independently defined local rule establishes that the condition ended. |
| `archived` | A resolved record is hidden from the active view but retained in history; archiving does not delete it. |
| Acknowledgement | A local user has noticed the alert. Store local `acknowledged_at` separately from any source-reported acknowledgement; neither changes `status`. |

A new current alert will normally transition from `new` to `active`; a record
imported from a verified completed-history endpoint may enter as `resolved`.
`AlertEvent` records meaningful transitions such as `opened`, `updated`,
`resolved`, `acknowledged`, and `archived`. Repeated polling of unchanged data
must not create lifecycle events.

Resolution and acknowledgement are independent. An alert can remain active
after acknowledgement, or be resolved without having been acknowledged.
If an OCEA response supplies an acknowledgement status, preserve it on the
`AlertObservation`; do not treat portal labels alone as evidence that the field
exists. Archiving is a retention/presentation action, not resolution. Do not
use notification dismissal as acknowledgement, resolution, or deletion.

Only verified positive source facts may change lifecycle state. A failed
request, missing optional field, or absent item in an endpoint whose complete
snapshot semantics are not verified must not resolve an alert. Preserve source
and observation timestamps separately; do not substitute poll time for an
unknown occurrence time.

## Source normalization

Each adapter maps verified source observations into the common model:

1. Assign a stable `source_id` for the configured source instance and preserve
   source scope (account, dwelling, or meter binding).
2. Retain an external alert/event identifier when the source provides one.
   Scope that identifier to `source_id`; do not assume it is globally unique.
3. Map only verified source categories, status, severity, times, and
   measurements. Preserve unmapped source codes and unknown optional facts.
4. Upsert an `AlertObservation`; create or update a canonical `Alert` only
   when its identity/correlation is sufficiently certain.
5. Append an `AlertEvent` only for a meaningful lifecycle or normalized-fact
   change, not for each poll.

For OCEA, use the dwelling current/completed alert feeds for source-reported
dwelling incidents, and keep the account-level threshold feeds separate.
Preserve their scopes and verify authorization for each. The portal filters
current dwelling alerts to `Fuite`; the separate threshold feed supplies
`Depassement` alerts in the portal UI. Do not infer that other declared codes
are present in a particular feed. Map `dateDebut`/`dateFin`, source level,
meter association, and displayed units only after validating representative
responses. The portal client model maps details but does not expose a stable
alert ID, so keep `source_alert_id` optional until the wire contract confirms
one. `fuiteEstimee` remains a separate reading; it does not create a canonical
alert.

When a successful, complete current-alert response establishes that a
previously active alert is no longer active, update the API-backed projection.
Do not mark alerts resolved from a failed request, partial response, or
unverified snapshot semantics. Handle a successful no-content response
explicitly according to the verified endpoint contract.

For a future MQTT source, map only explicit, driver-verified alarm fields.
Do not infer a leak event merely from a flow/volume measurement or introduce
an arbitrary threshold. A future local rule may create an observation with an
explicit `local_rule` origin and rule identity, but no such rule engine exists
today.

Malformed or incomplete source items should be reported as source-data errors
and kept out of the normalized alert state. Do not silently coerce unknown
status, date, unit, or severity values into success-shaped defaults.

## Deduplication and correlation

Deduplication must be idempotent and conservative:

1. **Stable source alert ID:** upsert by `(source_id, source_alert_id)`. A
   changed status or end time updates that observation and may add one
   `AlertEvent`; another poll does not create another alert.
2. **Stable source event ID:** use `(source_id, source_event_id)` when a source
   supplies an event identity distinct from the alert identity.
3. **Fallback fingerprint:** only when source semantics establish a stable
   occurrence time, use a fingerprint of `(source_id, source scope, normalized
   category, occurred_at, meter reference)`. End time, severity, and
   description are mutable facts, not identity fields. For OCEA, the portal
   model exposes date, fluid, and sometimes serial/location, but no stable alert
   ID; use a meter reference only when it resolves unambiguously. The current
   and completed feeds for one occurrence must converge on the same identity
   when their validated source fields allow it.
4. **No stable ID or occurrence time:** deduplicate an active snapshot only if
   the source contract guarantees that the source scope/category identifies at
   most one active occurrence. Otherwise retain separate observations and
   mark the match unresolved/ambiguous; do not invent a fixed time window.

For cross-source correlation, require a confirmed shared `meter_id`, compatible
normalized categories, and occurrence intervals consistent within a
source-specific tolerance derived from verified timestamp precision and clock
behavior. Until those facts and tolerances are known, keep separate canonical
alerts and preserve their provenance. If a future correlation groups them,
attach both observations to the same alert; do not erase either source's
record. Do not correlate by category and approximate timestamp alone when the
meter association is ambiguous.

Do not use source severity, display text, current state, or a recurring
category by itself as a deduplication key. A later recurrence after resolution
is a new alert, even when it has the same meter and category.

## Home Assistant exposure

Home Assistant has distinct mechanisms for a lasting condition, a momentary
event, a user notification, and diagnostics. They should not be conflated.

| Mechanism | Proposed role | Limits / safeguards |
| --- | --- | --- |
| Existing binary sensor | Preserve its existing estimate-derived per-meter behavior and stable identity; do not reuse it for OCEA alerts. | Its `estimated_leak > 0` meaning and Recorder series remain unchanged. It does not represent confirmed OCEA alert state. |
| OCEA alert entities | Expose confirmed OCEA alert state through new stable entities, only after the API contract is validated. | Use distinct unique IDs; do not use estimates as a fallback. Retain unknown/unavailable semantics when alert data is missing or failed. |
| Event entity | Expose alert lifecycle occurrences such as opened/resolved through dedicated stable entities per scope or meter, not one entity per alert. Use custom event types and safe attributes. | Core has no general alert event device class. `EventEntity` represents momentary occurrences and restores its last event; it is not a permanent alert store. Use standard event types only when their semantics match. |
| Persistent notification | Optional user-facing message for a verified, actionable alert, preferably controlled by a user-facing policy. | Use a stable `notification_id` to update rather than duplicate. Dismissal is not alert acknowledgement or resolution; do not emit one notification on every poll. |
| Recorder history | Preserve state changes from existing entities and record new stable entity/event-entity states. | Recorder history follows its retention policy; it is not a guaranteed permanent domain event log. Do not infer exact alert start/end times from old binary sensor states. |
| Config-entry diagnostics | Existing handler reports sanitized account, per-dwelling coordinator, and history status. Future alert ingestion may add safe normalized counts or error categories. | Home Assistant redacts credentials, OCEA identifiers, serials, and location; do not include raw payloads. Diagnostics are not the alert history. |

The Core 2026.7.3 [`EventEntity`](https://github.com/home-assistant/core/blob/2026.7.3/homeassistant/components/event/__init__.py)
is a `RestoreEntity` that exposes the last event type and attributes. The
[event entity documentation](https://developers.home-assistant.io/docs/core/entity/event/)
describes it as a momentary signal, not a lasting on/off condition. The
[Persistent Notification integration](https://www.home-assistant.io/integrations/persistent_notification/)
supports a `notification_id` that updates an existing notification. Follow
Home Assistant's [diagnostics guidance](https://developers.home-assistant.io/docs/core/integration/diagnostics/)
when exposing troubleshooting data.

Do not add an entity for every alert occurrence. Keep active-condition entities
stable, and use event entities for occurrences. Do not add a generic internal
event bus; the application/domain flow can publish normalized lifecycle
changes through the existing architecture, then use Home Assistant's event
entity boundary for user-facing event exposure.

## Migration and compatibility

1. Keep the existing binary sensor's unique ID, estimate-derived meaning, and
   behavior. Do not repurpose its Recorder series as an API alert state. If
   validated API alerts are implemented, expose them through new, distinct
   stable entities and emit lifecycle events through dedicated stable
   per-dwelling event entities, not one entity per alert.
2. Keep the numeric estimated-leak sensor's identity, behavior, and reading
   separate from the alert lifecycle. Do not generate historical alerts from
   its numeric values without verified units, threshold meaning, and start/end
   semantics. Its existing
   `WATER`/`MEASUREMENT` class mismatch is documented in
   [Task 5](task-5-fluids-measurements.md) and needs a separate tested
   correction that preserves its entity identity.
3. Add OCEA alert ingestion only after representative, minimized responses
   establish payload types, timestamps, identifiers, units, scope, and
   authorization. Import completed-alert history only with an explicit range,
   deduplication, and correction policy.
4. Treat local acknowledgement as local state. Do not call or emulate a
   remote OCEA acknowledgement endpoint; no such write is supported by the
   repository's read-only policy.
5. Persist only the validated source identity/status needed to prevent
   duplicate lifecycle events across restarts. Use HA Recorder for
   user-facing event history; do not build a permanent canonical alert ledger.
6. Do not change existing unique IDs, statistic IDs, or other persistent
   identifiers as part of this evolution. If new entities, actions, or services
   are eventually added, give new entities stable unique IDs and preserve
   translations, entry unload cleanup, and tests for idempotency, recovery,
   privacy, and lifecycle transitions.

## Decisions and evidence gates

1. **Source of truth:** OCEA alert records are authoritative only after a
   read-only adapter has validated their response contract. Until then,
   `fuiteEstimee` remains a separate estimate and the current binary sensor
   keeps its existing estimate-derived behavior.
2. **Field mapping:** map a category, severity, amount, or timestamp only when
   its wire field and units have been observed and validated. Portal labels
   alone do not define API fields. Unknown categories remain source-specific;
   never synthesize lifecycle dates or units.
3. **Authorization:** enable only endpoints the configured resident account is
   authorized to read. Do not infer access from the portal's role-specific UI.
4. **Deduplication:** use a stable source alert ID scoped to the source instance
   when one is verified. Without one, deduplicate only with a tested
   source-local fingerprint over verified fields; do not correlate alerts
   across OCEA and MQTT by matching text, value, or approximate time.
5. **Acknowledgement:** no acknowledgement control is included in the initial
   design. If later added, it is explicitly local-only and never calls or
   implies an OCEA write.
6. **Persistence:** do not promise a permanent alert ledger. On implementation,
   persist only the minimal validated source IDs/status needed to avoid
   duplicate lifecycle events across restarts; use Recorder for user-facing
   entity/event history and respect its retention policy. Never store raw
   authenticated responses.
7. **Notifications:** disabled by default. If later offered, require explicit
   user configuration and update a stable notification ID instead of notifying
   on every poll.
8. **Entity compatibility:** preserve the existing estimate sensor and binary
   sensor IDs, meanings, and behavior. Do not change existing statistic IDs or
   other persistent identifiers. Any API-backed alert state uses new entities
   with new unique IDs; event entities are stable per dwelling and carry only
   safe normalized attributes.

The implementation evidence gate is a representative, authorized,
non-sensitive set of alert responses that establishes available identity
fields or a safe fallback fingerprint, field meanings, date formats, units,
snapshot completeness, and account/dwelling permissions. Until that evidence
exists, alert polling, category mapping, and event publication remain
unimplemented.

## Task 6 acceptance checklist

- [x] Existing leak indicators, OCEA alert feeds, and the absence of a local
  rule engine are audited.
- [x] OCEA's API alerts are the intended source of truth; the estimate-based
  binary sensor is explicitly transitional and not a silent fallback.
- [x] A source-independent alert, source-observation, and lifecycle-event model
  is defined.
- [x] The private identity snapshot contract owns the minimal technical
  alert-recovery state; a permanent alert or event ledger is excluded.
- [x] New/active/resolved/acknowledged/archived behavior is documented, with
  acknowledgement separate from resolution.
- [x] OCEA and future MQTT/local-rule normalization boundaries are explicit.
- [x] Source-level idempotency, conservative fallback deduplication, and
  cross-source correlation rules are documented.
- [x] Home Assistant summary, event, notification, Recorder-history, and
  diagnostics exposure is evaluated without creating per-event entities.
- [x] Compatibility and migration requirements for current binary/numeric
  entities and historical data are recorded.
- [x] Portal-displayed leak, threshold, unclipped-device, and residual-alert
  details are recorded with wire-contract limits made explicit.
