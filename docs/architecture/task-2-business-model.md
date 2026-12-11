# Task 2 — Source-independent business model

## Purpose and boundaries

This document proposes a domain model for physical meters, source scopes, and
the observations made about them. It is independent of OCEA response objects,
MQTT topics, and `wmbusmeters` payload fields. It is a design proposal, not an
implementation specification for storage, Home Assistant entities, or
alert-triggering rules.

The model must work with OCEA alone, with OCEA and MQTT, and with future sources.
Source-specific parsing and identifier handling belong at source boundaries;
the model retains the normalized value together with its provenance. A
measurement may describe an account, dwelling, meter, or measurement channel;
it is not necessarily owned by a physical meter.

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
   exact identifier it uses for one of its objects (`external_reference_id`).
   The external identifier is scoped by `source_id` and the source object's
   actual scope, kept as an opaque string, and never silently coerced or
   normalized.

An external reference and a physical serial are different properties. A
single raw value may populate both properties only when the source contract
demonstrates that equivalence; it must not be assumed merely because the
values happen to be equal. `external_reference_id` always preserves the exact
source value and scope. A physical serial additionally keeps a raw source value
and a canonical value used only for verified comparison.

Association is exclusively an evidence-derived automatic decision and requires
every automatic-association gate. No explicit user choice or manual
reconciliation is provided or planned. A failed match remains unestablished,
whereas only a sufficiently reliable, verified fact that contradicts an existing
confirmed binding invalidates that specific binding. Temporary source
unavailability or incomplete evidence does neither.

Associations from source objects to domain objects are explicit. A
`SourceReference` may remain unassociated while its target is unknown or
ambiguous; its observations remain attributed to that source object in the
domain model. This provenance rule does not require durable storage of every
observation; task 3 defines what survives restart. Do not merge physical
meters based only on similar serials, fluid, location, or readings. If an
association cannot be established confidently, leave it `unestablished`.
The creation or retention of a `SourceReference` is not itself an identity
proof and does not create a physical-meter association. An `unestablished`
source reference may be retained for provenance without a persisted association
candidate.
Do not create an entity or statistic for an unassociated radio meter and
do not use its measurements for an OCEA meter.

OCEA's `local_id` identifies a dwelling, not a physical meter. A PDS identifier
identifies an OCEA measurement point and is not automatically proof of a
physical meter's identity. Both remain source-scoped references in this
generic model, even though the project knows them to be unique within OCEA.
PDS identifiers, including `pdsId`, are opaque strings.

### OCEA/PDS history independent of physical association

The OCEA/PDS history is independent of whether OCEA's source reference is
associated with a physical meter. It can be discovered, fetched, and retained
from the dwelling/PDS scope without a confirmed meter binding. A PDS
association to a physical meter is therefore neither a prerequisite nor a
condition for importing OCEA statistics; it does not change the established
statistic IDs, units, or semantics for existing Recorder series.

Association eligibility affects only the use of observations for the current
physical-meter state. An observation can feed that state only when its source
reference has a `confirmed` association to the relevant meter or channel.
Source references in `unestablished`, `temporarily_unverifiable`, or
`invalidated` states must not contribute a selected current value. A later
confirmation must never reassign an earlier observation; measurements keep
their original source reference and scope. Historical attribution and
future current-state eligibility are separate decisions.

### OCEA API identity mapping

The API describes three distinct concepts:

| API concept | Meaning | Identifier and domain treatment |
| --- | --- | --- |
| Dwelling | OCEA dwelling | `local_id`; retain as a dwelling-scoped `SourceReference`. |
| MeasurementPoint | OCEA PDS measurement point | `Pds.id`, also referenced by `Device.pdsId`; retain as a measurement-point `SourceReference`, not as a physical-meter identity. |
| PhysicalMeter / Device | Physical device record returned by OCEA | `Device.id` is the opaque external reference for the OCEA record when present; `Device.pdsId` references its measurement point; `Device.numeroSerie` is the optional, nullable physical serial-number property. Keep all three values distinct and do not use `Device.id` or `Device.pdsId` as a serial or wmbusmeters key. |

The documented lookup is dwelling to PDS list, then a device lookup requested
with PDS IDs; device metadata, including `numeroSerie`, is returned separately
from the PDS record. The API schema does not establish a one-to-one or other
cardinality between PDS records and devices, nor that `Device.id` remains
stable when a physical meter is replaced. Keep both as open questions; do not
infer a relationship cardinality or replacement rule. `Device.id` is not
required by the schema, so do not fabricate one when absent.

## Association lifecycle

An association is the explicit relationship between a source reference and a
domain meter or channel. It has only four states:

| State | Meaning |
| --- | --- |
| `unestablished` | No association has been confirmed. The candidate may be incomplete, unmatched, ambiguous, or conflicting. |
| `confirmed` | The complete automatic-association gates have been satisfied and the binding is currently consistent with known facts. |
| `temporarily_unverifiable` | A previously confirmed binding is retained, but current evidence is temporarily insufficient to verify it. |
| `invalidated` | Known evidence contradicts this confirmed binding or its proof invariant. The binding is permanently excluded from future state selection. |

The lifecycle is subject to these transitions:

1. `unestablished` -> `confirmed` only when a complete discovery or observation
   cycle satisfies every automatic gate, with exact uniqueness and no known
   contradiction.
2. `confirmed` -> `temporarily_unverifiable` when the source no longer reports
   the equipment, the reference disappears from a temporarily incomplete
   inventory, a required serial is absent, or a later source observation cannot
   verify the binding. These facts are absence or unavailability, not proof of
   physical replacement or deletion.
3. `confirmed` -> `invalidated` only on a verified, direct contradiction:
   for example a sufficiently reliable serial change or incompatible fluid,
   conflicting manufacturer/model evidence established from reliable facts,
   or a binding conflict that proves the existing proof invariant false.
   A temporary collection anomaly, incomplete or isolated response, missing
   serial, or merely apparent loss of uniqueness is not sufficient. If the
   information is incomplete or uncertain, retain the binding as
   `temporarily_unverifiable`; do not invalidate it and never create an
   alternative association by heuristic or intervention.
4. `temporarily_unverifiable` -> `confirmed` when the original facts become
   verifiable again and remain consistent, without silently changing the binding
   or serial.
5. `temporarily_unverifiable` -> `invalidated` when contradictory evidence is
   later established.
6. `invalidated` is terminal for that source-reference/binding pair. It is never
   revived, heuristically re-associated, or reassigned to another meter.
   A genuinely new source-reference/binding candidate may begin again at
   `unestablished`, but only after all proof gates are met.

Missing data must not be interpreted as contradiction:

| Situation | State and behavior |
| --- | --- |
| A source is temporarily unavailable or temporarily stops reporting the reference | A confirmed binding becomes `temporarily_unverifiable`; retain it, block it from current-state selection, and keep history. |
| An OCEA equipment record disappears from the selected dwelling inventory | No replacement inference; a confirmed binding becomes `temporarily_unverifiable`. |
| A required serial becomes absent | The binding becomes `temporarily_unverifiable` while the record remains otherwise known. A previously unknown candidate remains `unestablished`. |
| A serial value changes | Reliable direct evidence of a different serial for the binding; invalidate the old binding. An isolated or inconsistent reading is not sufficient. Do not infer a replacement. |
| The fluid declared for the binding changes incompatibly | Invalidate the old binding only because a sufficiently reliable and directly incompatible fluid is known. |
| Manufacturer or model becomes known and incompatible | Invalidate the binding only on sufficiently reliable contradictory evidence. Unknown or missing facts do not disprove an otherwise complete match. |
| A new source reference conflicts with an existing confirmed binding | Keep a confirmed binding until direct, sufficiently reliable contradictory evidence is known; mark the conflicting candidate `unestablished` and do not merge or replace it. If a complete verified inventory establishes a uniqueness contradiction or another proof invariant false, invalidate the existing binding. An isolated or incomplete ambiguity keeps the binding `temporarily_unverifiable` instead. |
| A source reference is replaced with a new opaque reference | Absence of the old reference is not replacement proof. Retain/temporarily withhold the old binding as applicable; establish only a new candidate when complete evidence exists. |

The state is about current eligibility of an association. It does not rewrite
the provenance or validity of observations already collected. Measurements
remain attributed to their source reference. Historical observations keep their
original attribution and may remain in Recorder history even after
`invalidated`; they must not feed the current snapshot of a physical meter.
Unassociated or invalidated observations must never be used for a physical
OCEA meter. Existing Home Assistant entity IDs and statistic IDs are never
deleted or reassigned by an association lifecycle change.

## Proposed objects

| Object | Responsibility | Essential attributes |
| --- | --- | --- |
| `Dwelling` | Optional location/context for meters. It is not a meter identity. | `dwelling_id` (stable internal ID); optional source references; optional display/location facts |
| `MeasurementPoint` (OCEA PDS) | Represents an OCEA measurement point, not a physical meter. | Opaque PDS ID as a measurement-point `SourceReference`; optional `dwelling_id`; optional evidence-based association to a `meter_id` or `channel_id` |
| `PhysicalMeter` | Represents one real meter independently of its data sources. | `meter_id`; optional source reference to OCEA `Device.id`; optional `serial_number` from `Device.numeroSerie`; optional `manufacturer`, `model`, `resource_capabilities`; optional current `dwelling_id`; optional notes |
| `MeasurementChannel` | Represents an independently identified register/channel on a physical meter when one meter has multiple statistical series. | `channel_id` (stable, scoped to `meter_id`); `meter_id`; optional resource and quantity kind |
| `DataSource` | Represents one configured producer instance and how it delivers data. | `source_id`; `producer` (for example OCEA or `wmbusmeters`); `transport` (for example HTTPS or MQTT); optional non-secret display/configuration reference |
| `SourceReference` (source binding) | Identifies a source-side object at its actual scope and optionally associates it with a domain object. | `source_reference_id`; `source_id`; opaque `external_reference_id`; `scope` (`account`, `dwelling`, `measurement_point`, `meter`, or `channel`); optional `dwelling_id`, `meter_id`, or `channel_id`; optional association lifecycle state |
| `Measurement` | Represents one normalized observation with its meaning, units, time, and provenance; this is a logical model, not a persistence promise. | `measurement_id`; `source_reference_id`; `resource`; `quantity_kind`; `value`; `unit`; event time or period; optional source record ID and quality |
| `Alert` | Represents one canonical business incident, potentially supported by observations from one or more sources. It does not own a source identity. | `alert_id`; optional `meter_id`, `dwelling_id`; normalized `category`; optional `severity`; lifecycle `status`; `first_seen_at`; optional `occurred_at`, `resolved_at`; acknowledgement metadata; safe description/details |
| `AlertObservation` | Represents one report or snapshot made by a configured source about an alert. | `observation_id`; `alert_id`; `source_id`; optional `source_alert_id`, `source_event_id`, and `source_reference_id`; `source_scope`; optional `meter_id`, `dwelling_id`; source category/level/status; optional source acknowledgement status; source start/end times; `first_seen_at`, `last_seen_at`; sanitized source facts |
| `AlertEvent` | Records a meaningful change in the canonical alert's lifecycle. | `alert_event_id`; `alert_id`; event type; `occurred_at`; `observed_at`; optional originating observation or local actor type |

### Object rules

- `DataSource` describes a producer instance, not a transport by itself.
  `wmbusmeters` is the producer and MQTT is its transport. OCEA is a producer
  accessed over HTTPS. Broker details and credentials do not belong in domain
  objects.
- A `SourceReference` belongs to exactly one `DataSource` and identifies one
  source-side object. Its scope is the scope the source actually reports; a
  dwelling aggregate must not be forced into a meter-scoped reference.
- A `SourceReference` stores `external_reference_id` exactly as published or
  returned by the source, together with `source_id` and scope. It does not
  normalize this opaque identifier, derive it from another field, or infer
  that it is a physical serial.
- A verified physical serial has a raw source text and a canonical comparison
  text. The raw text is temporary source-boundary processing evidence and
  remains in memory only. The canonical text is the reversible representation
  used for exact comparisons under the rules below. Normalization rules are not
  applied to external references, PDS IDs, MQTT topics, `meter`, `name`, or
  other opaque identifiers.
- A source-provided serial number has three representations for design
  purposes: its exact raw text is temporary evidence used at the source
  boundary; its canonical text is the approved representation for exact
  comparisons; and only the smallest persisted representation needed to
  reverify and invalidate a confirmed binding is association proof.
  Raw serial text is not required after automatic verification. A canonical
  text may be persisted only when it is needed for the subsequent verification
  cycle and is not a replacement for the source reference and its scope.
  Cryptographic digests are not selected by this model unless an implementation
  proves that the digest is collision-controlled and supports exact equality
  checks and later contradiction detection. A digest without that proof must not
  be treated as sufficient evidence.
- A source reference may be associated with a `Dwelling`, `PhysicalMeter`, or
  `MeasurementChannel` only when the mapping is justified. Association state
  is one of `unestablished`, `confirmed`, `temporarily_unverifiable`, or
  `invalidated`; detailed reasons are diagnostic metadata, not additional
  states. Account- or dwelling-scoped observations need no physical-meter
  association.
- A PDS is an OCEA measurement-point reference, not proof of a physical meter
  or a register. It can be linked to a meter or channel only when evidence
  supports that relationship.
- For OCEA, retain `Device.id` as the external reference for a returned device
  record and `Device.pdsId` as its PDS reference. `Device.numeroSerie` belongs
  to the device, not the PDS. Compare a radio serial only with this device
  serial when both source fields are verified; never use the PDS ID as a serial
  or radio identifier. `Device.id` remains a required OCEA record reference
  for target automatic-association eligibility, but it is never a junction key
  with wmbusmeters.
  An OCEA `Device.id` is mandatory for that device record to be an automatic
  association candidate in the target model. This is a model requirement even
  though the current API schema does not guarantee it. A record with a missing
  or invalid `Device.id` remains source-attributed and `unestablished`; the adapter
  must not derive a replacement from `Device.pdsId` or `Device.numeroSerie`.
- Every `Measurement` belongs to a source reference, which preserves
  provenance even when the source reports an account or dwelling aggregate.
  The reference's scope and optional domain association identify what the
  observation describes; `meter_id` is not mandatory.
- Create a stable `MeasurementChannel` identity only when a physical meter has
  independently identified registers/channels that need separate measurement
  series. A source-side channel identifier remains distinct from this
  source-independent `channel_id`.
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
- A dwelling may also have source-reported aggregate measurements that do not
  belong to any of its individual meters. Preserve those at dwelling scope.
- A canonical `Alert` is source-neutral and does not directly carry `source_id`
  or `source_alert_id`. Its source identity and external identifiers belong to
  `AlertObservation`. A canonical alert may be supported by several observations
  from several sources.
- An `AlertObservation` belongs to one `DataSource`, conserves the source scope
  and `SourceReference` when available, and may optionally concern a `PhysicalMeter`
  or `Dwelling`. `source_alert_id` and `source_event_id` are external identifiers
  scoped to that observation's source.
- Every `AlertObservation` belongs to exactly one `DataSource`, identified by
  `source_id`. If `source_reference_id` is populated, the referenced
  `SourceReference` must belong to the same `DataSource`: its `source_id` must
  equal the observation's `source_id`. A source reference cannot be used to
  attribute an observation to a different source.
- When an observation includes `meter_id` or `dwelling_id`, these fields must
  remain compatible with the context of its `SourceReference`, if one exists.
  A contradiction in meter or dwelling context must be detectable. It must not
  be corrected by replacing the reference or merging observations heuristically.
  The observation is invalid or inconsistent and is excluded from normalized
  alert state until reliable source data resolves the contradiction.
- `source_reference_id` is optional. In particular, a source may report an alert
  at a scope for which no distinct source-side business reference exists; this
  must not force the observation to invent or reuse a reference.
- An uncertain correlation must not merge two canonical alerts or discard an
  observation. `AlertEvent` objects remain attached to the canonical alert and
  record lifecycle changes or meaningful normalized-fact changes, not each poll.
  They do not encode deduplication or correlation rules.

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
  class MeasurementChannel {
    +channel_id
    +meter_id
    +resource?
    +quantity_kind?
  }
  class SourceReference {
    +source_reference_id
    +source_id
    +external_reference_id
    +scope
    +association_state?
    +dwelling_id?
    +meter_id?
    +channel_id?
  }
  class Measurement {
    +source_reference_id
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

  Dwelling "0..1" -- "0..*" PhysicalMeter : current location
  PhysicalMeter "1" -- "0..*" MeasurementChannel : has independent series
  DataSource "1" -- "0..*" SourceReference : identifies source objects
  SourceReference "0..*" -- "0..1" Dwelling : may describe
  SourceReference "0..*" -- "0..1" PhysicalMeter : may identify
  SourceReference "0..*" -- "0..1" MeasurementChannel : may identify
  SourceReference "1" -- "0..*" Measurement : provides
  DataSource "1" -- "0..*" AlertObservation : reports
  SourceReference "0..1" -- "0..*" AlertObservation : may identify
  PhysicalMeter "0..1" -- "0..*" AlertObservation : may concern
  Dwelling "0..1" -- "0..*" AlertObservation : may concern
  Alert "1" -- "1..*" AlertObservation : supported by
  Alert "1" -- "0..*" AlertEvent : lifecycle
  AlertObservation "0..1" -- "0..*" AlertEvent : may originate
```

In the diagram, a source reference may describe a dwelling aggregate without
any physical-meter link. A PDS source reference can remain unlinked until its
relationship to a physical meter or channel is established. Multiple source
references can contribute independently to the same meter or channel.

## Resources, quantities, units, and time

`resource` answers **what is being measured**; `quantity_kind` answers **what
kind of observation this is**. Keep the resource vocabulary extensible rather
than branching domain logic for every fluid:

| Resource code (examples) | Family / variant |
| --- | --- |
| `water.cold` | water / cold |
| `water.warm` | water / warm |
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
- Represent the OCEA dwelling as a dwelling-scoped `SourceReference`; keep its
  exact `local_id` as a source identifier, not a physical-meter ID.
- Represent each PDS as a measurement-point `SourceReference` with the exact
  string PDS ID as `external_reference_id`. Link it to a `PhysicalMeter` or
  `MeasurementChannel` only when evidence supports that association.
- Represent each returned device record separately from its PDS. Retain
  `Device.id` as its opaque source reference when present, use `Device.pdsId`
  only to refer to the measurement point, and map `Device.numeroSerie` to the
  physical device's optional serial number. Do not assume one device per PDS,
  one PDS per device, or that a device ID survives replacement.
- OCEA's dwelling aggregate endpoint (`/api/v1/local/{local_id}/conso/{fluid}`)
  produces measurements attached to the dwelling-scoped reference. It must not
  be assigned to an arbitrary or synthetic physical meter.
- A dated per-PDS consumption belongs to its measurement-point reference.
  Map it to `period_consumption` only when its API semantics establish an
  interval; retain its date, value, explicit unit, resource, and provenance.
- The discovered OCEA alert endpoints are not implemented and their response
  shapes are unobserved. They establish no alert schema; any future adapter
  must validate observed responses before mapping them to `Alert` and
  `AlertEvent`.

### MQTT from `wmbusmeters`

- Model the configured `wmbusmeters` producer instance as `DataSource` with
  MQTT transport. MQTT is not the producer or meter identity.
- In the decoded JSON, distinguish `id`, `meter`, and `name`: `meter` is the
  decoding-driver name, `name` is the configured display name, and `id` is
  the driver-published meter identifier. `id` is a candidate physical serial
  only after the deployed driver and payload prove that semantics.
- Store the exact source-side JSON `id` as `external_reference_id`, scoped by
  the source instance and source-object scope. It is never normalized as a
  serial or inferred to be a manufacturer serial number.
- Only after the deployed driver and payload confirm that JSON `id` represents
  the physical serial, may the adapter also expose a raw physical serial and
  a canonical comparison value for that source fact.
- The target OCEA/wmbusmeters junction is
  `Device.numeroSerie` ↔ `wmbusmeters JSON.id`, only after both values are
  present, valid, and driver/payload verified. Do not compare `Device.id`,
  `Device.pdsId`, `meter`, `name`, MQTT topic segments, or `$METER_ID` unless
  they are independently demonstrated to be verified physical serial fields.
- Map fields to resource, quantity kind, time, and unit only after validating
  the corresponding driver semantics. A cumulative register reported as a
  volume remains an index, not period consumption.
- Topic, payload structure, broker configuration, and filtering are adapter
  concerns; no deployment-specific topic or payload is assumed here.

### Normalized observation examples

OCEA measurements at different source scopes can be represented as:

```text
source:   {source_id: "ocea-instance", producer: "OCEA", transport: "HTTPS"}
dwelling_ref: {source_reference_id: "<DWELLING_REF_ID>",
               source_id: "ocea-instance", external_reference_id: "<LOCAL_ID>",
               scope: "dwelling", dwelling_id: "<INTERNAL_DWELLING_ID>"}
aggregate: {source_reference_id: "<DWELLING_REF_ID>", resource: "water.cold",
            quantity_kind: "period_consumption", value: 12.4, unit: "m3",
            period_start: "<PERIOD_START>", period_end: "<PERIOD_END>"}

pds_ref:  {source_reference_id: "<PDS_REF_ID>", source_id: "ocea-instance",
           external_reference_id: "<PDS_ID>", scope: "measurement_point",
           meter_id: "<INTERNAL_METER_ID>", channel_id: "<CHANNEL_ID>"}
measure:  {source_reference_id: "<PDS_REF_ID>", resource: "water.cold",
           quantity_kind: "period_consumption", value: 0.63, unit: "m3",
           period_start: "<PERIOD_START>", period_end: "<PERIOD_END>"}
```

If the same physical meter is independently matched to a `wmbusmeters` source,
its source reference may point to the same internal meter/channel identity.
Its observations remain separate and source-provenanced; this model does not
choose a winning source or deduplicate them.

## Main scenarios

1. **OCEA only:** OCEA dwelling aggregate and PDS measurements work without
   an MQTT source or a physical-meter match. Each source reference preserves
   its actual scope and provenance.
2. **OCEA and MQTT, confidently matched:** two source references point to one
   `PhysicalMeter` or channel. Both contribute measurements and alerts without either
   source becoming globally authoritative.
3. **Ambiguous or impossible match:** keep each source reference and its
   measurements. Mark the association `unestablished`, with ambiguity or
   missing/conflicting proof as diagnostic reasons; do not merge meters or
   discard source-level data.
4. **Partial source information:** missing serial, manufacturer, or optional
   timestamps remain absent. A value with unknown unit or measurement meaning
   remains source-specific and unnormalized until validated; do not fabricate
   physical identity or measurement meaning from another source.
5. **Source unavailable:** previously known identities remain attributable to
   their source. Availability is source/runtime state, not a reason to erase
   the source reference or reassign observations.

## Relationship to current OCEA models

This mapping is a conceptual boundary, not a request to replace current client
models in this task:

| Current concept | Proposed domain interpretation |
| --- | --- |
| `OCEAResident` / `OCEADwellingReference` / `OCEAOccupation` | Validated occupation periods grouped by dwelling; the history worker synchronizes each non-overlapping period separately and leaves vacancies unqueried |
| `OCEADwelling` / `local_id` | Dwelling facts plus an OCEA dwelling-scoped source reference |
| `OCEAPds` | Measurement-point source reference identified by the opaque string PDS ID |
| `OCEADeviceData` | Separate OCEA device record; retain `Device.id` as its external reference when present, `Device.pdsId` as the measurement-point reference, and `Device.numeroSerie` as the optional device serial |
| `OCEAMeter` | Current integration-level combination of a PDS and its returned device metadata; keep the PDS identity distinct from the device reference and physical-meter identity in the domain model |
| Dated PDS or dwelling consumption item | A source-provenanced `Measurement` attached to the matching measurement-point or dwelling reference |
| `fuiteEstimee` | OCEA-specific estimate that remains source-specific until its unit and time semantics are verified; do not conflate it with an `Alert` or the unimplemented OCEA alert endpoints |

The existing OCEA API models should continue to reflect the wire contract.
Task 3 places source normalization in adapters and introduces domain types
incrementally, without changing established behavior.

The `Alert`, `AlertObservation`, and `AlertEvent` entries form the harmonized
source-neutral alert model. Task 6 remains the detailed reference for lifecycle
policy, correlation, and deduplication; it does not change these object
boundaries.

## Home Assistant external statistic identity

The current OCEA history code builds per-PDS statistic IDs from a hash of
`local_id` plus the PDS identifier, without the fluid key. Dwelling aggregate
IDs remain scoped by `local_id` and fluid. These identities preserve the OCEA
dwelling and measurement-point context: the per-PDS key is the hash of
`local_id` plus PDS ID, without a fluid suffix; the dwelling aggregate key is
the hash of `local_id` with a fluid-specific suffix. The existing per-fluid
Recorder IDs are not renamed or deleted; the history worker rebuilds dated
readings under the current fluid-independent per-PDS IDs.

The physical `meter_id`, OCEA `Device.id`, and optional `channel_id` do not
replace the PDS identity in existing OCEA historical statistics. Keep
independent series distinct where required, but preserve the current OCEA
statistic IDs and their `local_id`/PDS or `local_id`/fluid basis. Any future
identity migration would require a separately justified, tested mapping for
Recorder history and private progress; it is not part of this model change.

## Decisions and evidence gates

1. **Internal identity:** assign opaque UUIDs to confirmed domain dwellings,
   meters, and independent channels, and persist the registry across reloads.
   Generate a source-reference lookup key from the source-instance ID, scope,
   and exact external identifier. Retain the exact external identifier and scope
   in the reference record; if an implementation uses an internal key or digest
   for storage indexing, it must preserve these values and avoid collisions.
   Never derive a physical `meter_id` from a serial number or expose internal
   IDs as OCEA identifiers.
2. **Serial matching:** preserve the source value; comparison may apply Unicode
   NFC and trim only outer whitespace for the canonical comparison value.
   Preserve the raw source value separately in memory only for source-boundary
   processing. Preserve case, punctuation, internal whitespace, prefixes, and
   leading zeroes unless that source documents another equivalence. Persist
   canonical text only if needed to reverify an already-confirmed binding after
   restart. Make comparisons case-insensitive only when a source or manufacturer
   contract confirms that rule. Automatic matching
   requires a present and valid OCEA `Device.id`, verified OCEA and
   `wmbusmeters` physical serial fields, a unique exact match, no conflicting
   manufacturer/model evidence, and no incompatible existing association.
   **Evidence gate:** the deployed `wmbusmeters` driver and its serial-field
   semantics are not in this repo, so automatic OCEA/MQTT matching stays
   disabled until verified. The current OpenAPI omission of `Device.id` is
   likewise handled as incomplete target data, not as an inferred identifier.
   External reference IDs are not subject to serial normalization. Keep them
   exact and separate from raw/canonical physical serial properties.
   Association also requires an exact unique serial match, compatible fluid,
   absence of conflicting manufacturer/model evidence, and absence of a
   conflicting existing binding or registry invariant. A missing or invalid
   OCEA `Device.id` blocks association. None of these conditions may be
   replaced by a manual choice.
3. **Source instances:** one OCEA source instance belongs to the account
   config entry and serves all dwelling subentries. One MQTT source instance
   represents one configured producer deployment/topic namespace; separate
   deployments get separate source IDs. Credentials and broker details remain
   adapter configuration, not domain objects.
4. **Channels:** create `channel_id` only when a source exposes a stable,
   independently measured register/channel that needs its own series. Until
   evidence says otherwise, each OCEA PDS remains a distinct measurement-point
   reference; do not infer that a PDS is a physical meter or channel.
5. **Meter movement:** an OCEA occupation period is not evidence that a
   physical meter moved. Keep occupation bounds in history; introduce dated
   source-to-meter associations only when source data confirms meter movement.
   No meter-movement history is needed for the current OCEA-only behavior.
6. **Resources and units:** use `water.cold`, `water.warm`, and
   `energy.thermal` for current OCEA mappings. Current quantities are dated
   period consumption in `m³` or `kWh`; no gas/electricity mapping or implicit
   conversion is supported. Preserve source values and units until a
   dimensionally valid conversion is explicitly tested.
7. **Alerts:** the source-neutral `Alert`/`AlertObservation` model is the
   target, but no OCEA alert fields are mapped yet. **Evidence gate:** add a
   source mapping only after authorized response samples establish field
   types, scope, dates, and permissions; task 6 defines the lifecycle policy.
8. **`fuiteEstimee`:** retain it as an OCEA-specific estimated volume reading.
   It does not create an alert or a locally detected leak. No source-neutral
   alert or trigger meaning is assigned without further API evidence.
9. **Conflicting observations:** retain source provenance and keep comparable
   candidates distinct. Current values remain runtime snapshots; do not add a
   general measurement database. Task 4's selection policy chooses only
   compatible resource/quantity/unit/time candidates; unresolved equal-rank
   conflicts produce no selected value.
10. **Domain package:** implement substantial source-neutral association and
   selection logic in an internal Python package within
   `custom_components/ocea_smart_building/`, independent of Home Assistant
   and technical adapters. Do not create an independent Python library at this
   stage; consider later extraction only if multiple real consumers justify
   it. Do not create the internal package until the model is ready for
   implementation.
11. **Recorder migration:** keep current PDS IDs based on `local_id` + PDS
   without fluid and dwelling aggregate IDs based on `local_id` with a
   fluid-specific suffix. The prior
   per-fluid PDS Recorder series are not renamed; current history is rebuilt
   from OCEA. Device identity does not replace PDS identity for OCEA history.
   Any later identity migration requires an explicit, tested mapping for
   Recorder IDs and private progress, with no merging of incompatible
   quantities.

## Task 2 acceptance checklist

- [x] Source-independent physical meter, source, measurement, association,
  canonical alert, alert observation, and lifecycle-event concepts are
  documented.
- [x] Canonical alerts carry no direct source identity or source-alert ID;
  observations preserve source, scope, provenance, and optional links.
- [x] Object responsibilities, essential attributes, and relationships are
  explicit.
- [x] OCEA dwellings, measurement points, and device records have distinct
  identifiers and unresolved cardinality/stability limits.
- [x] Indexes, period consumption, and instantaneous measurements are
  distinguished.
- [x] Units, timestamps, and source provenance are represented.
- [x] Unmatched, ambiguous, and source-only information is retained.
- [x] OCEA and `wmbusmeters` examples avoid treating wire payloads as the domain
  model.
- [x] Decisions and external evidence gates are separated from implementation
  work.
