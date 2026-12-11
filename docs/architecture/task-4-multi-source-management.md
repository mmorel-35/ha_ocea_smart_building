# Task 4 — Multi-source management

## Purpose and boundaries

This proposal defines how source records may enrich one physical meter, how
unmatched records are kept out of the meter inventory, and how comparable
measurements are selected. It builds on the identity model in
[task 2](task-2-business-model.md) and the ports in
[task 3](task-3-target-architecture.md). It does not implement adapters,
automatic matching, MQTT topics, or a Home Assistant configuration UI.

The key distinction is between a source record and a physical meter. A source
record can be retained as unresolved without creating a physical meter or
exposing a Home Assistant device.

## Current implementation boundary

The code currently configures one OCEA account and independently managed
dwelling subentries. Each dwelling's OCEA PDS records remain scoped to its
`local_id`; the integration has no cross-source identity registry, MQTT
ingestion, external-entity ingestion, or automatic meter association. OCEA PDS
IDs are validated opaque strings, not radio serials. The history worker now
handles multiple occupation periods for a dwelling, but this is temporal
history handling, not multi-source meter identity or association.

## Identifiers and serial normalization

### Identifier roles

| Identifier | Scope and use | Cross-source matching |
| --- | --- | --- |
| Domain `meter_id` | Stable identity of one confirmed physical meter | The common identity after an explicit association |
| OCEA `local_id` | OCEA dwelling scope | Not a meter identifier |
| OCEA PDS ID | OCEA measurement-point reference, represented as an opaque string | Never compare directly to a wmbusmeters ID |
| OCEA `Device.id` | Opaque external reference for a returned OCEA device record, when present; stability across replacement is unknown | Retain as a source reference; do not compare with a radio ID or serial |
| OCEA `Device.pdsId` | Reference from a returned device record to an OCEA measurement point | Not a serial or radio identifier; no one-to-one PDS/device relationship is assumed |
| OCEA `Device.numeroSerie` | Optional, nullable serial number of the physical device | Compare only with a verified wmbusmeters physical serial |
| `external_reference_id` | Exact opaque source-side object identifier with its `source_id` and scope | Preserve verbatim; never normalize or derive it as a serial |
| wmbusmeters JSON `id` | Driver-published meter identifier in the decoded MQTT payload | Candidate for the physical serial only after the deployed driver and real payload prove that semantics |
| wmbusmeters `meter` | Decoding-driver name | Not a meter identity or serial |
| wmbusmeters `name` | Display name configured in wmbusmeters | Not a physical identity or serial |
| Serial number | Physical characteristic reported by a source | Primary cross-source matching fact only when the source identifies it as a serial number |
| Manufacturer/model | Corroborating physical facts | Detect contradictions; not unique identifiers by themselves |

The API lookup first retrieves a dwelling's PDS records and then requests device
metadata using PDS IDs. The returned `Device` records carry `pdsId` separately
from `numeroSerie`; do not treat the PDS ID as a device serial. The schema does
not require `Device.id`, so an absent ID cannot be inferred from the PDS ID or
serial. The API documentation also leaves open both PDS/device cardinality and
whether `Device.id` remains stable when a meter is replaced.

This is a limitation of the current OpenAPI schema and API contract. It does
not relax the target model: `Device.id` is mandatory for an OCEA device record
to be a candidate for automatic association with `wmbusmeters`. The OCEA adapter
must verify this condition and treat a device record without a present, valid
`Device.id` as incomplete and unresolved. It must not fabricate an identifier
from `Device.pdsId`, `Device.numeroSerie`, or the PDS ID.

Keep the raw source serial and canonical comparison serial distinct. The raw
source text is temporary processing evidence and remains in memory only. The
canonical text is reversible, is persisted only if needed to reverify an
already-confirmed binding after restart, and is never an external identifier.
The conservative canonicalization proposal is:

1. Accept a serial only as a non-empty string; never parse it as a number.
2. Apply Unicode NFC normalization and trim surrounding whitespace.
3. Preserve case, punctuation, internal whitespace, prefixes, and leading
   zeroes. Do not remove separators or rewrite prefixes.
4. Make a case-insensitive comparison only when the source or manufacturer
   contract confirms that serials are case-insensitive. Otherwise, different
   case is not an automatic match.
5. Normalize manufacturer labels with NFC, surrounding-whitespace trimming,
   and case folding. Use an explicit, reviewed alias map for known equivalent
   names; do not use fuzzy string similarity.
6. Preserve model text as supplied, using it only as corroborating or
   contradictory evidence, not as a match key.

This avoids turning formatting guesses into identity rules. Source-specific
normalization may be added only with documented evidence and tests for
collisions. In particular, do not assume a `wmbusmeters` driver `id`, topic
segment, or display name is the physical serial number. The actual
`wmbusmeters` configuration and payload are not present in this repository;
the MQTT adapter must identify and validate the serial field for each supported
driver before matching.

External references are handled differently: `external_reference_id` retains
the exact value returned or published by the source, including case,
punctuation, and whitespace. It is never NFC-normalized or canonicalized as a
serial, and it is never derived from a topic segment, `meter`, `name`, PDS ID,
or any other field. The serial value is a separate property that may exist
alongside it only when the source contract proves that the same raw value
represents a physical serial.

## Discovery scope and association

### Source roles

Source authority is a configuration/application policy for a particular scope,
not a property the adapter can grant itself:

- **Reference source:** may establish the initial meter inventory in its
  configured scope. With the current configuration, OCEA is the reference
  source for the meters associated with the selected dwelling.
- **Enrichment source:** may add verified facts and measurements to an existing
  meter, but cannot create a physical meter from an unmatched record. MQTT
  `wmbusmeters` is enrichment-only when OCEA defines the dwelling inventory.
- **Independent reference source:** a future configured source may establish
  its own inventory when OCEA is absent. Its scope and authorization must be
  explicit; it must not cause every radio device in range to become a meter.

Do not infer a source's role from its transport or from the fact that it
publishes data. When multiple reference sources exist, each may create its own
source bindings; cross-source merging still follows the strict association
rules below.

### Automatic association rule

For the OCEA-plus-MQTT scenario, automatically associate one MQTT source
binding with one OCEA device record only when all of the following hold:

1. The returned OCEA `Device` record has a present and valid `Device.id`
   external reference.
2. The OCEA device and MQTT source both provide a validated, non-empty physical
   serial. On the OCEA side, the serial field is `Device.numeroSerie`; it is
   distinct from `Device.id`, which is retained as the external reference and
   never used as the serial or association key.
3. The MQTT serial field is verified as the JSON `id` published by the deployed
   driver. `meter` is only a driver name and `name` is only a configured display
   name; neither is inferred to be the serial. A topic segment or `$METER_ID`
   is not a substitute for a verified payload serial.
4. The canonical serial values match exactly under the approved normalization
   rules.
5. The match is unique among the available OCEA device records for the
   configured dwelling and among the source records in that MQTT producer
   scope.
6. Manufacturer or model facts are retained as evidence only. Missing data
   does not identify a meter and does not, by itself, prove or disprove an
   otherwise unique match.
7. The fluid types are compatible.
8. No other known information contradicts the association, including known
   manufacturer or model facts.
9. No existing binding or registry invariant conflicts
   with the proposed link.

If `Device.id` is absent or invalid, no automatic association is possible even
when `Device.numeroSerie` and a verified MQTT serial match exactly. An exact
serial match on other eligible records cannot compensate for an incomplete
OCEA record.

An exact serial match that is duplicated, missing on either side, or
contradicted by known manufacturer/model facts remains a candidate or
`unestablished` binding. It must not be resolved by nearest name, similar serial,
radio strength, topic proximity, fluid, location, or latest measurement.
Model agreement can support a candidate but cannot rescue a conflicting
serial. The implementation must not silently merge or reassign a confirmed
meter.

Each source reference may have at most one confirmed `meter_id`; a physical
meter may have bindings from several sources. These association rules do not
establish a cardinality between OCEA PDS records and device records. There is
no manual fallback: an unresolved or contradictory match remains
`unestablished` and must not be corrected by a user choice or heuristic.

### Association lifecycle

Persisted source-to-meter bindings use the shared domain states:
`unestablished`, `confirmed`, `temporarily_unverifiable`, and `invalidated`.
An unresolved or ambiguous first match is `unestablished` and is not retained
as a persistent candidate. Only a binding that was previously confirmed enters
`temporarily_unverifiable` or `invalidated`.

The application changes lifecycle state only from verified evidence:

- `unestablished` -> `confirmed` when discovery or ingestion next supplies every
  association gate: valid OCEA `Device.id`, verified unique serials, compatible
  fluid, no contradiction, and no registry conflict.
- `confirmed` -> `temporarily_unverifiable` when a source becomes unavailable,
  temporarily omits the reference or equipment, or omits a required serial.
  This is absence, not replacement or deletion evidence. The meter identity,
  source reference, and historical attribution remain unchanged.
- `confirmed` -> `invalidated` when a direct contradiction is known, including
  serial change established by sufficiently reliable evidence, incompatible
  fluid, conflicting manufacturer/model evidence, or a competing binding that
  proves the existing proof invariant false. A verified loss of uniqueness may
  establish such a contradiction, but an isolated, incomplete, or temporary
  appearance of ambiguity does not.
- `temporarily_unverifiable` -> `confirmed` when the original evidence becomes
  available and remains consistent.
- `temporarily_unverifiable` -> `invalidated` when a direct contradiction is
  established.

An invalidated binding is terminal for that exact source-reference/binding pair.
It cannot be revived or reassigned to a different meter from a partial or
heuristic match. A separate source reference may only become a new confirmed
association after satisfying every gate again.

The following source changes have distinct outcomes:

| Change | Association outcome | Current/future observations |
| --- | --- | --- |
| Source temporarily unavailable | Retain confirmed binding as `temporarily_unverifiable` | No observed value is eligible from the unavailable source; other fresh eligible sources may continue to select |
| OCEA record disappears from inventory | No replacement inference; retain as `temporarily_unverifiable` | Exclude observations that belong to the unverifiable binding from current meter state |
| Serial is absent | Retain as `temporarily_unverifiable`; unknown candidate remains `unestablished` | Historical source provenance remains intact; no current association from missing serial |
| Serial changes reliably | Invalidate the old binding | Existing observations keep source provenance; new observations are not associated until complete proof exists |
| Serial is inconsistently or incompletely reported | Keep or move the binding to `temporarily_unverifiable` | Exclude observations until the binding is verifiable; do not invalidate or replace the association |
| Fluid changes incompatibly | Invalidate the old binding only on reliable direct evidence | Stop future use of observations for the incompatible binding |
| Manufacturer/model becomes directly incompatible | Invalidate the old binding only on reliable direct evidence | Missing facts alone do not disprove a match |
| A new reference conflicts with a confirmed binding | Keep the candidate `unestablished`; keep the confirmed binding until verified contradiction. If evidence is incomplete or ambiguous, move the binding to `temporarily_unverifiable` instead of invalidating it | Do not merge, replace, or use the conflicting candidate for current state |
| An old opaque reference is replaced | Do not infer replacement from the reference change alone | Preserve old history; create a new candidate only from complete evidence |

Future eligibility and historical attribution are separate. An association in
`unestablished`, `temporarily_unverifiable`, or `invalidated` state does not feed
current meter state and does not allow an unassociated source observation to be
assigned to an OCEA meter. It does not delete, rewrite, or reattribute
historical observations or existing Home Assistant statistics. Any later
historical query continues to preserve source provenance and is not a mechanism
to repair or change a binding.

### Unmatched and non-OCEA records

- When OCEA is the reference source, an unmatched radio record does not create
  a `PhysicalMeter`, device, entity, or external-statistics series.
- For the first implementation, do not persist unmatched radio records or
  candidate associations. Radio facts not associated with an automatic match
  may be retained temporarily in memory only for discovery and automatic
  reconciliation. They are never presented to the user. There is no setup
  screen, configuration flow, or other mechanism for selecting, confirming,
  correcting, or reconciling an association, and no confirmed association
  candidate is persisted. Unassociated radio data creates no physical meter,
  Home Assistant entity, or statistic.
- Measurements from an `unestablished` binding remain source-attributed and
  inaccessible as a physical meter's selected Home Assistant state.
- If another source is explicitly configured as the reference source, its
  verified records may create source-bound physical meters only in a later,
  explicitly designed source discovery flow. That does not authorize candidate
  selection or manual reconciliation. The initial implementation remains
  OCEA-reference-only and does not create an inventory from radio traffic.
- When a reference source is removed or unavailable, do not delete confirmed
  meters or bindings just because discovery is temporarily incomplete. Move
  a previously confirmed binding to `temporarily_unverifiable`, not
  `invalidated`, until direct contradiction is observed.

### OCEA/PDS history and current-state observations

OCEA PDS and dwelling history does not depend on a confirmed physical-meter
association. The history worker continues to import validated PDS and dwelling
statistics independently of the meter-identity registry. Existing statistic
IDs, units, and series semantics remain unchanged.

Only a source observation attached to a `confirmed` source-reference/meter or
channel binding may be considered for the physical meter's current state.
Observations attached to `unestablished`, `temporarily_unverifiable`, or
`invalidated` bindings are excluded. If a binding is confirmed later, the
integration must not retroactively reassign or reinterpret observations that
were already collected. Every observation keeps its source reference and
source scope as provenance.

## Alternative assessed: existing Home Assistant entities as a source

This is a researched alternative, not the selected ingestion path. The target
design consumes `wmbusmeters` data through a direct subscription to Home
Assistant's MQTT API. Task 8 must verify the deployed topic and payload
contract before implementation; it does not choose between ingestion paths.
Do not also ingest the producer's MQTT Discovery entities.

The Home Assistant registries and state machine provide a second possible
ingestion path; they must not be conflated:

- The [**entity registry**](https://contributors.home-assistant.io/core/integrations/entity-registry/)
  records entity metadata and user choices, including
  the platform, unique ID, current entity ID, config entry/device association,
  and whether the entity is disabled. The entity ID is user-changeable.
- The [**device registry**](https://contributors.home-assistant.io/core/integrations/device-registry/)
  records source-provided device identifiers,
  connections, manufacturer, model, and optional serial number. Device
  identifiers are scoped to a config entry, and `serial_number` is not
  guaranteed to be unique.
- The [**state machine**](https://contributors.home-assistant.io/core/internals/states/)
  holds current values and state attributes. Read and
  observe selected entity states through Home Assistant's state helpers; the
  registries alone do not provide live meter readings.

Home Assistant documents state-change and registry-update listeners in its
[integration event helpers](https://contributors.home-assistant.io/core/integrations/events/).

The project already uses the entity and device registries to reconcile its own
legacy entities/devices during config-entry migration in
[`__init__.py`](../../custom_components/ocea_smart_building/__init__.py).
That code does not currently ingest states from entities owned by other
integrations.

Automatic entity creation is not unique to `wmbusmeters`:

| Producer/integration | Documented Home Assistant behavior | Relevance and caveat |
| --- | --- | --- |
| [Home Assistant MQTT Discovery](https://www.home-assistant.io/integrations/mqtt/#mqtt-discovery) | An MQTT producer can publish discovery configuration and state topics; Home Assistant creates MQTT entities/devices and records unique IDs in its registries. | Generic path for MQTT publishers; the entity metadata is still not proof of a physical meter match. |
| [`wmbusmeters` Home Assistant add-on](https://github.com/wmbusmeters/wmbusmeters-ha-addon/blob/main/wmbusmeters-ha-addon-edge/DOCS.md) | Its add-on discovery modes are internal to that producer and do not constitute association with OCEA or entitlement to Home Assistant entities in this integration. | Directly relevant only as producer evidence; inspect the deployed version and payload before relying on its identifiers or serial fields. |
| [OpenMQTTGateway](https://docs.openmqttgateway.com/integrate/home_assistant.html) and [Theengs Gateway](https://gateway.theengs.io/use/use.html) | Publish MQTT discovery for supported decoded devices, including BLE and/or RTL_433 sources. | Shows other MQTT-to-Home-Assistant entity producers; device classes, fields, and meter suitability depend on the source. |
| [Zigbee2MQTT](https://www.zigbee2mqtt.io/guide/usage/integrations/home_assistant.html) | Uses MQTT discovery to add devices and entities to Home Assistant. | Another integration-owned MQTT discovery path; its device identifiers are Zigbee2MQTT source identifiers. |
| [rtl_433 Home Assistant integration](https://github.com/rtl-433-hass/rtl_433/blob/main/docs/device-discovery.md) | Lists heard devices, then asks the user to add or ignore them; discovery does not automatically add every heard device. | Illustrates a curated discovery workflow rather than automatic entity creation. |

These are verified examples, not an exhaustive catalog. Whether any discovered
entity represents a useful water/energy meter must be evaluated from its
device/entity metadata and live state, not inferred from the integration name.

### Optional Home Assistant entity-source adapter

An adapter over existing Home Assistant entities could allow this integration
to consume compatible data from `wmbusmeters` MQTT Discovery and other
integrations without subscribing to each producer's MQTT topics. It would:

1. Use only a narrow configured scope; never import every sensor or every radio
   device in range and never expose a radio source as a dwelling meter merely
   because an entity exists.
2. Use registry metadata to locate the selected entity and its provider.
   Persist a source-scoped registry reference such as `(platform, unique_id)`,
   not the user-editable `entity_id` as physical identity.
3. Use device registry serial/manufacturer/model only when the producer
   actually supplies them. A device ID, identifier tuple, friendly name, or
   entity unique ID is not a cross-integration meter ID.
4. Read the current value and unit/device/state classes from the state machine,
   subscribe to state changes with Home Assistant helpers, and clean up those
   listeners on entry unload. Handle removed, disabled, unavailable, unknown,
   stale, and unit-incompatible entities explicitly.
5. Normalize the resulting state into the same source observation contract as
   direct OCEA/MQTT adapters; do not expose the external entity's state as if
   this integration owned it.

This route is broader than direct MQTT but inherits the semantics chosen by
the upstream integration: it may publish rounded, converted, aggregated, or
incomplete state, and may not expose a serial number. Registry metadata is a
discovery aid, not a guarantee of value quality or physical identity.

### Ingestion paths considered

| Path | Strength | Main risk |
| --- | --- | --- |
| Direct MQTT adapter through Home Assistant's MQTT API | Preserves source-level fields, identity, units, timestamps, and quality where the producer publishes them. | Requires verified topics, payload contract, availability handling, and MQTT-specific maintenance. |
| Home Assistant entity-source adapter | Can reuse entities from MQTT Discovery or non-MQTT integrations through one Home Assistant-facing contract. | Depends on upstream entity semantics, user selection, state/registry lifecycle, and optional device identity metadata. |
| Producer MQTT Discovery only | Lets the producer create standalone Home Assistant entities with little integration code. | Does not itself associate those entities with OCEA meters, apply the multi-source policy, or maintain this integration's meter identity. |

Do not treat direct MQTT and its discovered HA entities as two independent
measurements from two physical sources. If both paths are enabled for the same
producer, they must be linked to one source identity and deduplicated by a
verified source record identity, or only one path should be selected.

The direct MQTT adapter is the selected path because it retains producer-level
measurements and provenance for this integration's association and selection
policy. Task 8 verifies whether the deployed producer meets the required
contract and implements this path only after verification. Keep the entity
source adapter as a possible future alternative, not a parallel fallback. Do
not auto-associate entities merely because Home Assistant registered them.

## Measurement compatibility and source selection

### Candidate eligibility

Candidate eligibility is scoped explicitly to avoid applying
physical-association rules to historical import.

**Historical import.** OCEA/PDS history and dwelling aggregates are discovered,
fetched, and published under their own PDS or dwelling scope independently of
any confirmed physical-meter association. The historical period requested by
the importer takes precedence over the observation's age: an observation is
not excluded merely because it is old. Each measurement retains its source
provenance and scope. A later confirmed association does not retroactively
reassign or reattribute historical observations.

**Physical-meter current-state selection.** Selection is evaluated
independently for each `(meter_id, resource, quantity_kind)` and, for period
consumption, for a comparable time interval. A candidate observation is
eligible for current-state selection only when:

- its binding is exactly `confirmed` for the same physical meter;
- bindings in `unestablished`, `temporarily_unverifiable`, or `invalidated`
  state are explicitly excluded, regardless of whether they have observations;
- resource and quantity kind are understood and equal to the requested
  measurement;
- its unit is known and either equal to the comparison unit or safely
  convertible using a defined conversion;
- its value and time fields pass domain validation; and
- it meets the freshness/period-completeness rule for that source and
  measurement kind.

The full compatibility, freshness, unit, quantity, period, source preference,
and conflict rules in this section apply only to this current-state selection.
Historical queries follow their requested-period rules instead. If no valid
candidate remains, the physical meter's state is unknown/unavailable, never
zero.

An index is never substituted for period consumption, and an instantaneous
rate is never substituted for an index or interval total. Do not interpolate,
aggregate, or derive deltas as part of source selection. A separate task must
define any such transformations.

### Deterministic selection policy

Use a policy per resource and quantity kind rather than a global source
priority:

1. **Validate compatibility.** Reject invalid values, unknown semantics,
   incompatible units, and all observations whose association state is
   `unestablished`, `temporarily_unverifiable`, or `invalidated`. Only
   `confirmed` observations are eligible for current-state selection.
2. **Apply freshness.** For current state, use source- and kind-specific limits
   based on the documented update cadence. Instantaneous observations need a
   current timestamp; an interval consumption must cover a complete,
   comparable period. A stale record is not a current value. Historical
   queries use the requested period and completeness rules, not the current
   state TTL.
3. **Apply per-kind source reliability/preference.** The policy may order
   sources for a specific resource and quantity kind using verified
   reliability. A source's success for one measurement type does not make it
   preferred for every type.
4. **Compare quality.** Within the configured source rank, prefer an explicitly
   verified/valid quality over an estimated or lower-quality record. Unknown
   quality is not evidence that a source is more reliable. A record marked
   invalid or suspect is ineligible for automatic selection.
5. **Use recency only for comparable observations.** If the eligible candidates
   have the same policy/quality rank and represent the same kind and period,
   prefer the newest observation timestamp. Do not compare timestamps across
   different interval granularities as if they were the same period.
6. **Expose unresolved ties as conflicts.** If equally ranked candidates for
   the same comparable interval disagree beyond a tolerance established for
   that resource/unit/source pair, retain both observations and report a
   conflict. Do not average them or choose by iteration order. If no explicit
   policy resolves the tie, expose no selected value for that interval.

Availability gates current selection but does not erase data. If a preferred
source stops reporting, another fresh eligible source may be selected. A cached
value from an unavailable source remains eligible only until its freshness
limit expires. If no eligible value remains, the current entity is unavailable
or unknown, never zero; historical observations remain intact.

### Initial source policy

The exact preference for future MQTT measurements depends on verified driver
semantics, which are not yet available. The initial profile should therefore be
conservative:

| Measurement | Initial rule |
| --- | --- |
| OCEA period consumption | Use the latest valid, complete OCEA period. An MQTT value is a candidate only if its resource, quantity kind, unit, and exact period are verified and comparable. |
| Cumulative index | Use a source only when its index semantics and unit are verified. If several sources provide the same index, apply an explicit per-resource reliability order; never turn it into consumption here. |
| Flow rate, power, temperature, or other instantaneous values | Use only a verified, fresh candidate. If multiple sources report the same quantity, apply the per-kind policy and conflict rules above. Do not assume OCEA or MQTT is universally preferred. |
| Dwelling totals | Keep source and resource-specific aggregates separate unless a later, validated rule proves they are disjoint and additive. |

The policy interface may accept an ordered list of trusted sources per
`(resource, quantity_kind)`, freshness limits, quality mapping, and
source-specific comparison tolerance. Defaults must come from verified source
contracts and tests, not guessed constants. When only one source supports a
quantity, that source is selected if its candidate is eligible.

## Failure and conflict behavior

| Condition | Behavior |
| --- | --- |
| One source is temporarily unavailable | Continue using another eligible, fresh source; retain the unavailable source's last observation only within its freshness limit |
| All sources are unavailable or stale | Mark current state unavailable/unknown; retain historical data and do not synthesize zero |
| Source returns an invalid value, unit, timestamp, or payload | Reject that observation, log a sanitized warning, and continue processing other sources |
| A value is absent | Treat it as missing, not zero; do not clear a valid value from another eligible source |
| Two sources differ for the same comparable period | Keep both observations; use configured per-kind rank if it resolves the choice, otherwise mark a conflict and select no value |
| Sources use different period granularities | Keep their observations separate; do not sum, interpolate, or claim a conflict without a comparable interval |
| A source becomes stale after previously winning | Fall back to the next eligible source; if none exists, expose unavailable rather than stale-as-current |
| Duplicate source message/record | Deduplicate only by a stable source-scoped record ID or verified source/time identity; never deduplicate across sources on value equality alone |
| Serial maps to multiple meters or source records | Keep the association `unestablished`; no automatic merge |
| Association facts later become contradictory | Invalidate the exact confirmed binding only for a direct contradiction; keep it terminal and never replace it from a manual choice or heuristic |

Logs and diagnostics must identify the failure category without including
credentials, tokens, raw payloads, resident/dwelling identifiers, or serial
numbers. A conflict is a data-quality condition, not an exception that should
disable unrelated meters or sources.

Association diagnostics expose only sanitized lifecycle categories:

| Category | Meaning |
| --- | --- |
| `association_unestablished` | Waiting for one or more proof gates: missing/invalid OCEA `Device.id`, missing or unverified serial, no exact unique match, incompatible fluid, or conflict. |
| `association_temporarily_unverifiable` | A previously confirmed binding is not currently verifiable because source/discovery data is unavailable or incomplete. |
| `association_contradictory` | Known facts directly conflict with the candidate or confirmed binding. |
| `association_invalidated` | The exact binding is terminally invalid and excluded from future current-state selection. |

Diagnostic payloads must use opaque internal IDs or boolean evidence flags
where needed, not dwelling identifiers or serial values. They must not include
raw MQTT payloads or OCEA responses.

## Scenarios

1. **OCEA only:** OCEA defines the configured dwelling inventory. Its PDS
   bindings produce the existing readings and history. No MQTT source is
   required.
2. **OCEA plus a unique serial match:** OCEA defines the current meter
   inventory. A future MQTT binding may enrich a meter only after the actual
   driver exposes a documented, exact, unique serial with no contradiction.
   Automatic matching is disabled until that evidence is verified.
3. **Radio meter not in OCEA dwelling:** Do not persist the unmatched report
   or create a physical meter, entity, or statistic.
4. **Two OCEA meters or radio records share a serial:** Both remain separate
   and the association is `unestablished`, even if model, fluid, or readings appear
   similar.
5. **No serial or unverified MQTT `id`:** Keep the record source-scoped and
   `unestablished`. Do not reinterpret a driver ID as a physical serial.
6. **No OCEA `Device.id`:** Keep the device record and PDS source references
   `unestablished` even if `Device.numeroSerie` matches a verified radio serial.
   Never create or infer a substitute device identifier.
7. **Two sources provide comparable values:** Apply the specific resource/kind
   policy. Preserve both measurements, select by configured trust/quality and
   recency, or report a conflict if no rule yields one winner.
8. **Sources report different time resolutions:** Keep the series distinct
   until an explicit aggregation/resampling policy is designed and tested.
9. **OCEA is absent:** The initial design does not enable MQTT as a
   replacement reference source. A later source-setup design must explicitly
   define inventory scope and authorization before allowing that behavior.
10. **One source fails while another works:** Continue with the healthy source
   only when it has a fresh, compatible value; otherwise report unavailable.

## Decisions and evidence gates

1. Use one OCEA source instance per account config entry; its dwelling
   subentries define independent scopes. Treat the PDS inventory returned for
   each selected dwelling as authoritative. Keep `local_id` and the opaque
   string PDS ID as separate source identifiers. Retain returned `Device.id`
   as the OCEA device source reference when present, `Device.pdsId` as the PDS
   reference, and `Device.numeroSerie` as the optional device serial. For the
   target association model, `Device.id` is mandatory on a candidate OCEA
   device record; the adapter must mark missing or invalid IDs explicitly as
   incomplete rather than manufacturing a substitute.
2. Treat `wmbusmeters` as enrichment-only when OCEA supplies the inventory.
   Do not create entities, statistics, or an alternate inventory from unmatched
   radio reports. Facts from an unmatched radio report may remain temporarily
   in memory only for discovery and automatic matching; they are never presented
   to the user and no candidate association or unconfirmed serial is persisted.
3. Do not compare a PDS ID, OCEA `Device.id`, or MQTT driver ID directly with a
   serial number. Matching may be enabled only by exact comparison of verified
   `Device.numeroSerie` and the verified wmbusmeters JSON `id`, with a unique
   match, compatible fluid, no known manufacturer/model contradiction, and no
   existing conflict. Until the deployed driver contract and real payload are
   checked, JSON `id` must not be treated as a verified physical serial.
   A serial match never creates an association without all other gates.
4. Evaluate source selection independently for each meter, resource, quantity
   kind, and comparable time interval. Require valid values, known compatible
   units, freshness, and verified quality. Prefer the configured per-kind
   source rank, then quality and recency; if equally ranked observations
   conflict, retain provenance and select no value rather than averaging.
5. On source failure, fall back only to another fresh compatible observation.
   Once none remains, expose unknown/unavailable, never zero; keep historical
   observations intact.
6. If an MQTT adapter is implemented, use one direct subscription path through
   Home Assistant's native MQTT API. Do not also ingest the same producer's
   Discovery entities. Register unsubscribe callbacks on entry unload. A
   future independent reference source requires its own source discovery setup
   and explicit scope policy. It must not add a screen for selecting or
   confirming a meter association.

The only implementation evidence gate is the actual non-sensitive deployment
contract for `wmbusmeters`: configured topics, payload fields, serial
semantics, units, cadence, and availability/offline behavior. Source ranks,
freshness windows, and comparison tolerances must be configured from that
contract rather than guessed. Until then, the current OCEA-only behavior
remains unchanged.

## Task 4 acceptance checklist

- [x] Source identifiers and physical serials are distinguished and
  normalization is conservative.
- [x] Association lifecycle states, transitions, absence-versus-contradiction
  behavior, invalidation rules, provenance, persistence, and sanitized
  diagnostics are explicit.
- [x] OCEA `Device.id`, `Device.pdsId`, and `Device.numeroSerie` have distinct
  roles; radio matching uses only the verified device and radio serials.
- [x] `Device.id` is mandatory for an OCEA record to be an automatic
  association candidate; missing or invalid IDs stay `unestablished` and no
  substitute identifier is fabricated.
- [x] Automatic association rules and `unestablished`/unmatched behavior are
  explicit.
- [x] OCEA/PDS and dwelling history import is independent of physical
  association, while confirmed associations alone govern current physical-meter
  state.
- [x] No manual association or manual reconciliation is planned; only complete
  automatic evidence can establish a persistent association.
- [x] OCEA-reference and independent-reference scenarios are covered.
- [x] Selection is defined per resource and quantity kind with availability,
  freshness, quality, and reliability considered.
- [x] Invalid, missing, stale, conflicting, and differently granular data have
  explicit behaviors.
- [x] OCEA-only, OCEA-plus-MQTT, and future-source cases are documented.
