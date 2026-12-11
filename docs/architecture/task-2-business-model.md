# Task 2 — Source-independent business model

## Purpose and boundaries

This document proposes a domain model for physical meters and the observations
made about them. It is independent of OCEA response objects, MQTT topics, and
`wmbusmeters` payload fields. It is a design proposal, not an implementation
specification for storage, Home Assistant entities, or alert-triggering rules.

The model must work with OCEA alone, with OCEA and MQTT, and with future sources.
Source-specific parsing and identifier handling belong at source boundaries;
the model retains the normalized value together with its provenance.

## Identity and association

Three identities must remain distinct:

1. **Physical identity** — the real meter, described by optional facts such as
   serial number, manufacturer, and model. These facts can be missing,
   duplicated, or formatted differently and are not, by themselves, a safe
   internal key.
2. **Domain identity** — an opaque, stable `meter_id`, assigned once when a
   physical meter is recorded. A UUID is a suitable candidate; it must not be
   derived from an OCEA or MQTT identifier.
3. **Source identity** — a configured producer instance (`source_id`) and the
   exact identifier it uses for one of its objects (`external_meter_id`). The
   external identifier is scoped by `source_id`, kept as an opaque string, and
   never silently coerced or normalized.

A source-to-meter link is explicit. A source object may remain unlinked while
its identity is unknown or ambiguous; its observations are still retained
against that source object. Do not merge physical meters based only on similar
serials, fluid, location, or readings. If a link cannot be established
confidently, leave it unresolved for a later explicit reconciliation policy.

OCEA's `local_id` identifies a dwelling, not a physical meter. A PDS identifier
identifies an OCEA measurement point and is not automatically proof of a
physical meter's identity. Both remain source-scoped references in this
generic model, even though the project knows them to be unique within OCEA.
PDS identifiers, including `pdsId`, are opaque strings.

## Proposed objects

| Object | Responsibility | Essential attributes |
| --- | --- | --- |
| `Dwelling` | Optional location/context for meters. It is not a meter identity. | `dwelling_id` (stable internal ID); optional source references; optional display/location facts |
| `PhysicalMeter` | Represents one real meter independently of its data sources. | `meter_id`; optional `serial_number`, `manufacturer`, `model`, `resource_capabilities`; optional current `dwelling_id`; optional notes |
| `DataSource` | Represents one configured producer instance and how it delivers data. | `source_id`; `producer` (for example OCEA or `wmbusmeters`); `transport` (for example HTTPS or MQTT); optional non-secret display/configuration reference |
| `MeterSourceBinding` | Associates a source object with a physical meter when justified. Also preserves an unlinked source identity. | `binding_id`; `source_id`; `external_meter_id`; optional source-scoped context such as OCEA `local_id`; `association_status`; optional confirmed `meter_id` |
| `Measurement` | Stores one normalized observation with its meaning, units, time, and source. | `measurement_id`; `binding_id`; `resource`; `quantity_kind`; `value`; `unit`; event time or period; optional source record ID and quality |
| `Alert` | Represents an alert reported by a source, without defining how alerts are triggered. | `alert_id`; `source_id`; optional source alert ID, binding, meter, or dwelling; category; severity; state; source timestamps |
| `AlertEvent` | Records a known change in an alert's lifecycle. | `alert_event_id`; `alert_id`; event type/state; timestamp; optional source event ID |

### Object rules

- `DataSource` describes a producer instance, not a transport by itself.
  `wmbusmeters` is the producer and MQTT is its transport. OCEA is a producer
  accessed over HTTPS. Broker details and credentials do not belong in domain
  objects.
- A `MeterSourceBinding` belongs to exactly one `DataSource` and identifies one
  source-side meter or measurement point. It may have zero or one confirmed
  physical-meter association. Several bindings from different sources may
  point to the same physical meter.
- `association_status` is `unresolved`, `ambiguous`, or `confirmed`. An
  unresolved or ambiguous binding has no confirmed `meter_id`; candidate
  matches, if needed later, must remain explicitly provisional.
- Measurements always belong to a binding, so provenance is retained even
  before a physical-meter association is known. A measurement has no direct
  meter association separate from its binding.
- A normalized `Measurement` requires established quantity semantics, an
  explicit unit, and the time fields appropriate to its kind. If the source
  does not establish these, keep the information source-specific and
  unnormalized rather than inventing a unit or interpretation. Raw-payload
  retention is outside this model.
- `resource_capabilities` on a `PhysicalMeter` are optional descriptive facts;
  each observation still states its own `resource`. A multi-channel device
  must not cause unrelated measurement channels to be conflated.
- A `Dwelling` may have many physical meters. A meter may have no known
  dwelling. This proposal stores only the current dwelling association; if
  installation/movement history is required, a dated placement relationship
  can be designed separately.
- An `Alert` must retain its reporting `DataSource`. Meter, binding, and
  dwelling associations are optional because a source may report an alert
  without identifying a specific meter. `AlertEvent` records only observed
  lifecycle facts; it does not encode trigger or deduplication rules.

## Relationships

```mermaid
classDiagram
  class Dwelling {
    +dwelling_id
    +source_references
  }
  class PhysicalMeter {
    +meter_id
    +serial_number?
    +manufacturer?
    +model?
    +resource_capabilities?
    +dwelling_id?
  }
  class DataSource {
    +source_id
    +producer
    +transport
  }
  class MeterSourceBinding {
    +binding_id
    +external_meter_id
    +association_status
    +meter_id?
  }
  class Measurement {
    +measurement_id
    +resource
    +quantity_kind
    +value
    +unit
    +measured_at?
    +period_start?
    +period_end?
  }
  class Alert {
    +alert_id
    +source_alert_id?
    +category
    +severity
    +state
  }
  class AlertEvent {
    +alert_event_id
    +event_type
    +occurred_at
  }

  Dwelling "0..1" -- "0..*" PhysicalMeter : current location
  PhysicalMeter "0..1" -- "0..*" MeterSourceBinding : confirmed association
  DataSource "1" -- "0..*" MeterSourceBinding : identifies source objects
  MeterSourceBinding "1" -- "0..*" Measurement : provides
  DataSource "1" -- "0..*" Alert : reports
  MeterSourceBinding "0..1" -- "0..*" Alert : may identify
  PhysicalMeter "0..1" -- "0..*" Alert : may concern
  Dwelling "0..1" -- "0..*" Alert : may concern
  Alert "1" -- "0..*" AlertEvent : lifecycle
```

In the diagram, an unlinked binding has no `PhysicalMeter`; a measurement can
still be stored through that binding. A confirmed physical meter can have
multiple bindings, allowing OCEA and MQTT to contribute independently.

## Resources, quantities, units, and time

`resource` answers **what is being measured**; `quantity_kind` answers **what
kind of observation this is**. Keep the resource vocabulary extensible rather
than branching domain logic for every fluid:

| Resource code (examples) | Family / variant |
| --- | --- |
| `water.cold` | water / cold |
| `water.hot` | water / hot |
| `energy.thermal` | energy / thermal (heating) |
| `gas` | gas |
| `energy.electricity` | energy / electricity |
| `environment.indoor` | environment / indoor |

Each measurement has an explicit unit. Resource classification must not imply
an unverified unit or a conversion. Unit conversion is appropriate only when
the source semantics and dimensions are known.

`quantity_kind` distinguishes at least:

| Kind | Meaning | Time representation |
| --- | --- | --- |
| `cumulative_index` | Register value accumulated by a meter; it is not consumption for that timestamp. | `measured_at` |
| `period_consumption` | Amount attributed to an explicit interval. | `period_start` and `period_end` |
| `flow_rate` | Instantaneous or sampled volume rate. | `measured_at` |
| `power` | Instantaneous or sampled power. | `measured_at` |
| `temperature` | Instantaneous or sampled temperature. | `measured_at` |
| `other` | A source value whose measurement semantics are understood but not in the list. | As appropriate to its semantics |

An interval consumption must not be inferred merely from a field name such as
`total`; it is a cumulative index unless source semantics establish otherwise.
Likewise, a difference between two indexes is a derived value, not a source
measurement, and its derivation policy is outside this task. Preserve whether
the source supplied a calendar date or an instant and its timezone semantics;
do not invent precision that was not supplied.

## Source mappings and examples

These are illustrative mappings, not claims about unobserved payloads.

### OCEA

- Create an OCEA `DataSource` for the configured OCEA producer instance; its
  transport is HTTPS. Credentials and tokens remain in the integration's
  configuration/runtime and are not copied into the domain model.
- Represent a PDS as a `MeterSourceBinding` with the exact string PDS ID as
  `external_meter_id`. Keep its OCEA `local_id` as dwelling context, not as a
  meter ID.
- Link that binding to a `PhysicalMeter` only when available evidence supports
  the association. OCEA device metadata may contribute serial/manufacturer/model
  facts, but unknown or absent fields remain absent.
- A dated OCEA consumption belongs to the PDS binding. Map it to
  `period_consumption` only when its API semantics establish an interval;
  retain its date, value, explicit unit, resource, and source provenance.
- The discovered OCEA alert endpoints are not implemented and their response
  shapes are unobserved. They establish no alert schema; any future adapter
  must validate observed responses before mapping them to `Alert` and
  `AlertEvent`.

### MQTT from `wmbusmeters`

- Model the configured `wmbusmeters` producer instance as `DataSource` with
  MQTT transport. MQTT is not the producer or meter identity.
- Store the exact source-side identifier as `external_meter_id`, scoped by the
  source instance. Do not assume it is a manufacturer serial number.
- Map fields to resource, quantity kind, time, and unit only after validating
  the corresponding driver semantics. A cumulative register reported as a
  volume remains an index, not period consumption.
- Topic, payload structure, broker configuration, and filtering are adapter
  concerns; no deployment-specific topic or payload is assumed here.

### Normalized observation examples

An OCEA interval observation can be represented as:

```text
source:   {source_id: "ocea-instance", producer: "OCEA", transport: "HTTPS"}
binding:  {source_id: "ocea-instance", external_meter_id: "<PDS_ID>",
           context: {local_id: "<LOCAL_ID>"}, association_status: "confirmed",
           meter_id: "<INTERNAL_METER_ID>"}
measure:  {binding_id: "<BINDING_ID>", resource: "water.cold",
           quantity_kind: "period_consumption", value: 0.63, unit: "m3",
           period_start: "<PERIOD_START>", period_end: "<PERIOD_END>"}
```

If the same physical meter is independently matched to a `wmbusmeters` source,
its binding points to the same internal meter ID. Its observations remain
separate measurements with their own timestamps, units, and provenance; this
model does not choose a winning source or deduplicate them.

## Main scenarios

1. **OCEA only:** OCEA source bindings and measurements work without an MQTT
   source or a physical-meter match. Dwelling and PDS references remain
   usable, and each reading keeps its provenance.
2. **OCEA and MQTT, confidently matched:** two source bindings point to one
   `PhysicalMeter`. Both contribute measurements and alerts without either
   source becoming globally authoritative.
3. **Ambiguous or impossible match:** keep each source binding and its
   measurements. Mark the association `ambiguous` or `unresolved`; do not
   merge meters or discard source-level data.
4. **Partial source information:** missing serial, manufacturer, or optional
   timestamps remain absent. A value with unknown unit or measurement meaning
   remains source-specific and unnormalized until validated; do not fabricate
   physical identity or measurement meaning from another source.
5. **Source unavailable:** previously known data remains attributable to its
   source. Availability is source/runtime state, not a reason to erase the
   binding or reassign its observations.

## Relationship to current OCEA models

This mapping is a conceptual boundary, not a request to replace current client
models in this task:

| Current concept | Proposed domain interpretation |
| --- | --- |
| `OCEADwelling` / `local_id` | Dwelling facts plus an OCEA-scoped dwelling reference |
| `OCEAPds` / `OCEAMeter` | OCEA source binding and optional physical-meter facts; a PDS is not itself the internal meter ID |
| `OCEADeviceData` | Optional physical characteristics and evidence for a binding |
| Dated consumption item | A source-provenanced `Measurement` after quantity semantics are established |
| `fuiteEstimee` | OCEA-specific estimate whose normalized meaning remains to be decided; do not conflate it with an `Alert` or the unimplemented OCEA alert endpoints |

The existing OCEA API models should continue to reflect the wire contract. A
future architecture task can decide where normalization belongs and how to
introduce the domain types without changing established behavior.

## Home Assistant external statistic identity

The current OCEA history code builds meter statistic IDs from a hash of
`local_id` plus the PDS identifier, then appends the fluid key. The intended
target is one meter-level statistic identity based only on the stable meter
identifier: omit both `local_id` and the fluid key. Fluid remains measurement
metadata (including unit class and unit of measurement), not part of the
meter's identity. This is a semantic identity requirement; the generated ID
may remain an opaque or hashed string rather than exposing the identifier.

This target applies to per-meter statistics, not dwelling aggregates, which
remain separate per fluid. The existing Recorder series and the private
history progress keyed by statistic ID need an explicit migration plan; simply
changing the generated ID would leave the old series behind and may detach
stored progress. The migration must preserve historical readings and avoid
merging incomparable quantities.

The proposed domain model distinguishes its source-independent `meter_id`
from an OCEA PDS ID. Current OCEA code uses the PDS identifier, so implementation
must decide which stable meter identifier seeds the target statistic ID and how
existing hashed IDs map to it. Do not silently treat a PDS ID as a future
cross-source physical identity.

## Open decisions

1. Should internal IDs be UUIDs persisted by the integration, or come from a
   future shared registry? What migration strategy preserves IDs across
   configuration changes?
2. Which serial-number normalization is safe (case, whitespace, leading zeros),
   and what evidence is sufficient for automatic matching? Until decided,
   matching remains explicit and conservative.
3. Does a source instance correspond to one OCEA account/config entry and one
   `wmbusmeters` producer deployment, or are finer-grained instances needed?
4. Can one physical device expose multiple independently identified
   measurement channels? If so, should a channel be a separate domain object,
   or can source bindings and measurement resource codes represent it without
   ambiguity?
5. Is current dwelling association sufficient, or must meter movement and
   installation dates be historized?
6. Which canonical unit vocabulary and conversion rules should future
   adapters use, especially when source units or resource semantics are
   incomplete?
7. Which source alert fields and lifecycle events can actually be observed?
   How should future alert deduplication and Home Assistant exposure work?
   Trigger rules are explicitly deferred to task 6.
8. Does `fuiteEstimee` represent a measurement, an alert, or another source
   concept, and what evidence is needed before normalizing it?
9. Should the model retain conflicting observations from multiple sources as
   first-class data, and what future policy (if any) selects values for
   Home Assistant entities?
10. Should the domain types live in the integration or in a separately
   maintained library? Resolve this in the architecture task before adding
   domain logic, keeping the Home Assistant integration a thin wrapper.
11. Which stable meter identifier will seed the per-meter external statistic
    ID, and how will Recorder history and private synchronization progress be
    migrated from the current dwelling/PDS/fluid-based identity? If one
    physical meter can have independent channels or resources, should a
    channel identifier be part of the statistic identity to prevent combining
    incompatible series?

## Task 2 acceptance checklist

- [x] Source-independent physical meter, source, measurement, alert, and
  association concepts are documented.
- [x] Object responsibilities, essential attributes, and relationships are
  explicit.
- [x] Indexes, period consumption, and instantaneous measurements are
  distinguished.
- [x] Units, timestamps, and source provenance are represented.
- [x] Unmatched, ambiguous, and source-only information is retained.
- [x] OCEA and `wmbusmeters` examples avoid treating wire payloads as the domain
  model.
- [x] Open decisions and the boundary with implementation work are listed.
