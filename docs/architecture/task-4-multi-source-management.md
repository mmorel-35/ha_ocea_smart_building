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

## Identifiers and serial normalization

### Identifier roles

| Identifier | Scope and use | Cross-source matching |
| --- | --- | --- |
| Domain `meter_id` | Stable identity of one confirmed physical meter | The common identity after an explicit association |
| OCEA `local_id` | OCEA dwelling scope | Not a meter identifier |
| OCEA PDS ID | OCEA measurement-point reference, represented as an opaque string | Never compare directly to a wmbusmeters ID |
| MQTT source `id` or driver identifier | Opaque reference scoped by the configured producer instance and driver | Use for source-record deduplication/lookup, not as a serial unless its documented meaning says it is one |
| Serial number | Physical characteristic reported by a source | Primary cross-source matching fact only when the source identifies it as a serial number |
| Manufacturer/model | Corroborating physical facts | Detect contradictions; not unique identifiers by themselves |

Keep both the raw source value and a canonical comparison value. The
conservative canonicalization proposal is:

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
binding with one OCEA-known physical meter only when all of the following hold:

1. Both sources provide a validated, non-empty serial field whose semantics
   are documented as a physical serial number.
2. The canonical serial values match exactly under the approved normalization
   rules.
3. The match is unique among OCEA meters in the configured dwelling and among
   the source records in that MQTT producer scope.
4. If both sources provide a manufacturer, their canonical manufacturer
   values agree. If either is missing, automatic matching additionally requires
   a documented guarantee that the serial namespace is unambiguous without
   manufacturer context. A known manufacturer or model contradiction blocks
   automatic association.
5. No existing binding, manual association, or registry invariant conflicts
   with the proposed link.

An exact serial match that is duplicated, missing on either side, or
contradicted by known manufacturer/model facts remains a candidate or
unresolved binding. It must not be resolved by nearest name, similar serial,
radio strength, topic proximity, fluid, location, or latest measurement.
Model agreement can support a candidate but cannot rescue a conflicting
serial. The implementation must not silently merge or reassign a confirmed
meter.

Each source reference may have at most one confirmed `meter_id`; a physical
meter may have bindings from several sources. A future manual association can
confirm or correct a link, but it must be explicit, persisted, and surfaced
when later source facts contradict it.

### Unmatched and non-OCEA records

- When OCEA is the reference source, an unmatched radio record does not create
  a `PhysicalMeter`, device, entity, or external-statistics series.
- The application may retain a bounded unresolved `MeterSourceBinding` and
  minimal verified candidate facts for reconciliation. It must not retain raw
  MQTT payloads just to keep unmatched data.
- Measurements from an unresolved binding remain source-attributed and
  inaccessible as a physical meter's selected Home Assistant state.
- If another source is explicitly configured as the reference source, its
  verified records may create source-bound physical meters within that
  configured scope. This does not authorize unrelated source records or
  ambiguous cross-source matches.
- When a reference source is removed or unavailable, do not delete confirmed
  meters or bindings just because discovery is temporarily incomplete.

## Measurement compatibility and source selection

### Candidate eligibility

Selection is evaluated independently for each
`(meter_id, resource, quantity_kind)` and, for period consumption, for a
comparable time interval. Freshness limits apply to current-state selection;
historical queries compare observations for the requested interval without
discarding them merely because that interval is old. A candidate is eligible
only when:

- its binding is confirmed to the same physical meter;
- resource and quantity kind are understood and equal to the requested
  measurement;
- its unit is known and either equal to the comparison unit or safely
  convertible using a defined conversion;
- its value and time fields pass domain validation; and
- it meets the freshness/period-completeness rule for that source and
  measurement kind.

An index is never substituted for period consumption, and an instantaneous
rate is never substituted for an index or interval total. Do not interpolate,
aggregate, or derive deltas as part of source selection. A separate task must
define any such transformations.

### Deterministic selection policy

Use a policy per resource and quantity kind rather than a global source
priority:

1. **Validate compatibility.** Reject invalid values, unknown semantics,
   incompatible units, and observations for unresolved bindings.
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
| Serial maps to multiple meters or source records | Keep the association unresolved; no automatic merge |
| Manual association later contradicts source facts | Preserve the explicit link, surface the contradiction, and require an explicit correction |

Logs and diagnostics must identify the failure category without including
credentials, tokens, raw payloads, resident/dwelling identifiers, or serial
numbers. A conflict is a data-quality condition, not an exception that should
disable unrelated meters or sources.

## Scenarios

1. **OCEA only:** OCEA defines the configured dwelling inventory. Its PDS
   bindings produce the existing readings and history. No MQTT source is
   required.
2. **OCEA plus a unique serial match:** OCEA creates the physical meter.
   `wmbusmeters` provides a validated serial that matches exactly and uniquely
   with no known contradiction; its source binding enriches that same meter.
3. **Radio meter not in OCEA dwelling:** Retain only the minimal unresolved
   source binding if useful for later reconciliation. Do not create a physical
   meter or Home Assistant entity.
4. **Two OCEA meters or radio records share a serial:** Both remain separate
   and the association is ambiguous, even if model, fluid, or readings appear
   similar.
5. **No serial or unverified MQTT `id`:** Keep the record source-scoped and
   unresolved. Do not reinterpret a driver ID as a physical serial.
6. **Two sources provide comparable values:** Apply the specific resource/kind
   policy. Preserve both measurements, select by configured trust/quality and
   recency, or report a conflict if no rule yields one winner.
7. **Sources report different time resolutions:** Keep the series distinct
   until an explicit aggregation/resampling policy is designed and tested.
8. **OCEA is absent:** A separately configured reference source may establish
   its own scoped inventory. An enrichment-only MQTT source cannot do so.
9. **One source fails while another works:** Continue with the healthy source
   only when it has a fresh, compatible value; otherwise report unavailable.

## Recommendations and decisions still needed

1. Keep serial normalization conservative and retain only the minimum
   association evidence needed in private storage. Never log, expose in
   diagnostics, or commit raw serial values or payloads.
2. Treat the OCEA dwelling's PDS inventory as authoritative when OCEA is
   configured. Treat `wmbusmeters` as enrichment-only by default and do not
   expose unmatched radio devices.
3. Auto-associate only exact, unique serial matches with no known physical
   contradiction. Preserve ambiguous candidates and add explicit manual
   association only in a later configuration task.
4. Keep source observations independently stored with provenance. Build
   per-resource/per-kind selection profiles; do not globally prefer OCEA or
   MQTT and do not merge unlike quantity kinds.
5. Before implementing MQTT matching, verify which driver fields are true
   serials, how their case and separators are defined, which units/quality
   facts exist, and what update cadence/availability semantics apply.
6. Before supporting multiple sources for one entity, select freshness
   windows, source reliability ranks, quality mapping, and conflict tolerances
   from verified source contracts.

Open implementation decisions are the confirmed `wmbusmeters` serial field
and its uniqueness/case guarantees, normalization exceptions, source-specific
reliability/freshness values, the behavior for equally ranked conflicting
observations, and how users may review or correct an association. These do not
justify weakening the default no-uncertain-match rule.

## Task 4 acceptance checklist

- [x] Source identifiers and physical serials are distinguished and
  normalization is conservative.
- [x] Automatic association rules and ambiguous/unmatched behavior are
  explicit.
- [x] OCEA-reference and independent-reference scenarios are covered.
- [x] Selection is defined per resource and quantity kind with availability,
  freshness, quality, and reliability considered.
- [x] Invalid, missing, stale, conflicting, and differently granular data have
  explicit behaviors.
- [x] OCEA-only, OCEA-plus-MQTT, and future-source cases are documented.
