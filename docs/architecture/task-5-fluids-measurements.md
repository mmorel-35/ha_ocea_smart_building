# Task 5 — Generalizing resources and measurements

This document defines how the domain model distinguishes water, energy, gas,
and environmental resources from the quantities and units reported by their
sources. It is a design document; it does not add unsupported OCEA mappings or
new Home Assistant entities.

## Evidence and scope

The Home Assistant compatibility checks below use the Core `2026.7.3` source
version pinned by this repository's CI:

- [`sensor/const.py`](https://github.com/home-assistant/core/blob/2026.7.3/homeassistant/components/sensor/const.py)
  defines supported sensor device classes, units, and allowed state classes.
- [`energy/validate.py`](https://github.com/home-assistant/core/blob/2026.7.3/homeassistant/components/energy/validate.py)
  defines the Energy dashboard's accepted statistic classes and units.
- [`energy/data.py`](https://github.com/home-assistant/core/blob/2026.7.3/homeassistant/components/energy/data.py)
  defines the source categories, including electricity, gas, water, and
  individual-device consumption.

The upstream [sensor](https://www.home-assistant.io/integrations/sensor/),
[long-term statistics](https://www.home-assistant.io/docs/configuration/long-term-statistics/),
[Energy dashboard](https://www.home-assistant.io/docs/energy/), and
[water usage](https://www.home-assistant.io/docs/energy/water/) documentation
is useful for user-facing behavior. Recheck these details against the pinned
Core source whenever the project's supported Home Assistant version changes.

The current OCEA mapping in
[`const.py`](../../custom_components/ocea_smart_building/const.py) covers
`EauFroide`, `EauChaude`, and `Cetc`. It records water in `m³` and CETC heating
energy in `kWh`. These observed mappings do not establish that OCEA currently
provides gas or electricity measurements. The API reference also records
unobserved electricity-profile response details in
[`docs/api/data-formats.md`](../api/data-formats.md).

## Domain vocabulary

Keep three independent concepts on each normalized observation:

1. **Resource**: what is measured, including a variant where relevant.
2. **Quantity kind**: what mathematical/physical quantity the value represents.
3. **Unit**: the explicit unit used for that value.

The resource identifies a utility or substance; it must not determine a
quantity kind or unit by itself.

| Resource code | Family / variant | Current OCEA evidence |
| --- | --- | --- |
| `water.cold` | water / cold | `EauFroide`, daily consumption in `m³` |
| `water.warm` | water / warm | `EauChaude`, displayed as Warm water, daily consumption in `m³` |
| `energy.thermal` | energy / thermal (heating) | `Cetc`, daily consumption in `kWh` |
| `gas` | gas | Not established by current OCEA mappings |
| `energy.electricity` | energy / electricity | Not established by current OCEA mappings |
| `environment.indoor` | environment / indoor | A future source may report temperature or other measurements |

Keep OCEA's wire-level fluid codes in its adapter. Normalize them to resource
codes only when the source's meaning and units are known. In particular,
`Cetc` means heating energy in the current integration; it does not prove that
the heat is electricity or make it a grid-electricity meter.

| Quantity kind | Meaning | Time semantics |
| --- | --- | --- |
| `cumulative_index` | Register/index accumulated by a meter; it is not consumption at that instant. | `measured_at` |
| `period_consumption` | Amount explicitly attributed to an interval; it is not an index. | `period_start`, `period_end` |
| `flow_rate` | Instantaneous or sampled volume per unit time. | `measured_at` |
| `power` | Instantaneous or sampled energy per unit time. | `measured_at` |
| `temperature` | Instantaneous or sampled temperature. | `measured_at` |
| `other` | A known quantity not yet in the common vocabulary. | Defined by that quantity's semantics |

Do not infer `period_consumption` from a field named `total`, nor infer an
index from a difference between two readings. A derived difference is a new
measurement with its own derivation and time policy. Preserve the source's
date-versus-instant precision and timezone; do not fabricate timestamps.

## Unit and conversion policy

Every measurement carries a unit. The source adapter validates its raw unit and
quantity semantics before normalization. The domain model may convert between
units only when all of the following hold:

- the source unit is known and valid for the quantity;
- source and target units have the same physical dimension;
- the conversion is explicit and deterministic; and
- the normalized value and provenance retain enough information to explain
  the conversion.

Recommended units for normalized Home Assistant output are:

| Quantity | Recommended output unit | Notes |
| --- | --- | --- |
| Water volume | `m³` | Matches current OCEA units; `L` is also supported by Home Assistant. |
| Gas volume | `m³` | Use a volume unit and gas semantics; do not convert volume to energy without a verified calorific basis. |
| Electrical or thermal energy | `kWh` | Does not imply that all energy belongs in the grid-electricity category. |
| Power | `W` | Power is not energy. |
| Volume flow rate | `m³/h` | Keep the rate distinct from a volume total. |
| Temperature | `°C` | Convert from another temperature unit only with its correct affine conversion. |

These are output preferences, not assumptions about future source payloads.
Keep the source-reported value/unit available at the adapter boundary. If a
normalized series changes to another compatible unit, use Home Assistant's
unit conversion support rather than relabelling an unchanged number. Do not
round the stored value to display precision.

Never:

- convert gas volume to kWh without a verified source-specific conversion
  factor and conditions;
- convert power into energy without integrating over a defined time interval;
- treat two values as comparable merely because both have the same unit text
  (water and gas volumes are different resources); or
- mix an index, period quantity, flow rate, or power series under one statistic
  identity.

For daily source data, preserve the source's calendar date and timezone policy.
The current history importer assigns each daily value to the end of its local
day and publishes it as a period `state` plus a running `sum`; retain that
behavior unless a separately tested migration changes it.

## Home Assistant representation

Home Assistant `device_class` expresses the physical quantity/resource
supported by the platform; `state_class` describes the temporal behavior of
the sensor value. The following mappings are available in the repository's
pinned Core version:

| Observation | Device class | State class for a sensor entity | Supported unit examples |
| --- | --- | --- | --- |
| Cumulative water index | `WATER` | `TOTAL_INCREASING` | `m³`, `L` |
| Cumulative gas-volume index | `GAS` | `TOTAL_INCREASING` | `m³`, `L` |
| Cumulative energy index | `ENERGY` | `TOTAL_INCREASING` | `kWh`, `Wh`, `MJ` |
| Reversible/net energy total | `ENERGY` | `TOTAL` when its reset/cycle semantics are implemented | `kWh`, `Wh`, `MJ` |
| Instantaneous power | `POWER` | `MEASUREMENT` | `W`, `kW` |
| Instantaneous volume flow | `VOLUME_FLOW_RATE` | `MEASUREMENT` | `m³/h`, `L/min` |
| Instantaneous temperature | `TEMPERATURE` | `MEASUREMENT` | `°C`, `°F`, `K` |
| Gas energy (rather than gas volume) | `ENERGY` | As an energy total, not `GAS` | `kWh`, `Wh`, `MJ` |

The Core source additionally permits `TOTAL` for water and gas totals. Use it
only when the value really can rise and fall and its cycle/reset semantics are
implemented; a normal monotonic meter index should use `TOTAL_INCREASING`.
Always verify that the specific device class allows the chosen state class and
unit before creating an entity.

`period_consumption` is not a sensor `state_class`. The current OCEA daily
readings are imported as Recorder external statistics, not stateful
consumption entities. Their metadata declares `has_sum=True`; the row's
`state` is the period amount and `sum` is its cumulative history. Do not expose
the latest interval amount as `TOTAL_INCREASING` unless it is actually a
cumulative value.

### Long-term statistics and dashboards

- Native sensor long-term statistics require a recorded numeric sensor with a
  supported `state_class`. Measurement sensors produce mean/min/max statistics;
  total sensors produce state and running-sum statistics.
- External statistics can also be consumed by statistic cards and the Energy
  dashboard. Keep their `statistic_id`, unit class, unit, period timestamp,
  state, and sum internally consistent.
- Core 2026.7.3 accepts `ENERGY` with energy units for electricity consumption;
  `GAS` with volume units or `ENERGY` with energy units for gas; and `WATER`
  with volume units for water. Cumulative usage should be represented by
  `TOTAL` or `TOTAL_INCREASING` statistics. A power input uses `POWER` with a
  power unit and `MEASUREMENT`; gas/water flow inputs use
  `VOLUME_FLOW_RATE` with a supported flow unit.
- Home Assistant has electricity, gas, and water source categories, but no
  dedicated district-heating source category. A thermal-energy statistic may
  be usable as an individual energy device if its meaning fits that category;
  do not label it as grid electricity or claim dashboard compatibility without
  testing the actual statistic.
- An entity category is a presentation choice, not a resource or measurement
  type. Primary meter readings should not be marked diagnostic; reserve
  `DIAGNOSTIC` for supplementary technical measurements such as signal quality
  or battery state, if those are added.

The current water-leak estimate entity in
[`sensor.py`](../../custom_components/ocea_smart_building/sensor.py) is
separate from meter consumption. It declares `WATER`, `MEASUREMENT`, and `m³`,
but Core 2026.7.3 permits only `TOTAL` and `TOTAL_INCREASING` for the `WATER`
device class. This existing combination is incompatible with the pinned Core
contract; review the estimate's actual semantics and choose a valid
representation in a separately tested implementation change. Preserve its
entity identity during that review. It is not the meter's cumulative index or
the daily consumption series, and must not be added as water usage to the
Energy dashboard.

## Compatibility and statistic identity

Current per-meter external statistic IDs are built from a hash of the dwelling
`local_id` and PDS identifier, without a fluid suffix. Dwelling aggregate IDs
remain fluid-scoped. The PR #38 change removed the per-meter fluid suffix;
history is rebuilt from the OCEA API under the new IDs, without renaming the
previous per-fluid Recorder series. Private history progress is keyed by the
current statistic ID. The existing leak sensor unique ID includes `local_id`,
PDS identifier, and entity key; the device identifier includes `local_id` and
PDS identifier.

Preserve these IDs unless a migration is deliberately designed and tested.
In particular:

- do not change a statistic ID just to rename a resource/fluid label or change
  a presentation key;
- do not reuse an existing series ID for an incompatible resource, unit class,
  or quantity kind;
- do not merge dwelling and meter statistics, or water and gas statistics,
  just because their units are both volumes; and
- account for both Recorder history and the private progress key when migrating
  any statistic ID.

The existing dwelling aggregate series are required behavior and must continue
to be published from dwelling-scoped OCEA measurements. Do not remove them,
attach them to a physical meter, or change their statistic IDs as a side effect
of introducing the generalized source-reference model.

Task 2 now distinguishes stable physical-meter identity from statistical-series
identity. Use the stable `meter_id` when a meter has one compatible series; if
it has independent registers/channels, include the stable `channel_id` with
the meter identity so each series remains distinct. A PDS ID is a source
measurement-point reference, not a physical-meter identity. Dwelling
aggregates remain dwelling-scoped and separate from meter series, with
resource-specific identities.

This is a target model, not an instruction to rewrite current IDs. The current
`local_id`/PDS per-meter IDs and `local_id`/fluid dwelling IDs, along with their
private progress keys, remain the compatibility baseline. Any future migration
to meter/channel or dwelling/resource identities must map every current series
without merging incomparable quantities. Do not change statistic IDs merely
to obtain a more uniform architecture.

Home Assistant can continue statistics across compatible unit changes, but
incompatible units or a changed measurement meaning can stop or corrupt a
series. Treat a resource/quantity/unit-class change as a data migration, not a
metadata-only edit. Entity unique IDs are a separate compatibility surface and
must not be changed as a side effect of the external-statistic migration.

## Extensibility examples

These are model examples, not claims about current OCEA or MQTT payloads:

1. **Add a gas meter that reports a cumulative volume:** add a validated
   `gas` source mapping with quantity `cumulative_index` and unit `m³`; map it
   to `GAS` / `TOTAL_INCREASING`. Existing generic index handling and dashboard
   publication are reused.
2. **Add a sampled water flow sensor:** map `water.cold` plus `flow_rate` and
   `m³/h`; use `VOLUME_FLOW_RATE` / `MEASUREMENT`. It remains distinct from
   meter volume and interval consumption.
3. **Add an electricity power reading:** map `energy.electricity` plus `power`
   and `W`; use `POWER` / `MEASUREMENT`. Create an energy total only if a
   separately defined integration over time is required and tested.
4. **Add another heating source:** map its source-specific resource code to
   `energy.thermal`, preserving its verified energy unit and interval/index
   semantics. The source adapter and metadata mapping change; generic
   measurement and history mechanisms do not branch on each fluid.

The extension boundary is a verified source-to-resource mapping plus reusable
quantity/unit and Home Assistant metadata. Unknown source units or semantics
remain unnormalized until evidence is available.

## Decisions and evidence gates

1. Keep the current statistic identities: per-meter IDs hash `local_id` and
   PDS without a fluid suffix; dwelling aggregate IDs remain dwelling/fluid
   scoped. The fluid-suffix change is already implemented. Do not rewrite
   either identity for a future `meter_id`/`channel_id` until a tested mapping
   covers Recorder history and private progress.
2. Keep the normalized resource vocabulary `water.cold`, `water.warm`, and
   `energy.thermal` for current OCEA fluids. Treat OCEA daily values as
   `period_consumption` in `m³` or `kWh`; never infer an index or derive a
   consumption delta. Keep dwelling totals separate from PDS totals because
   their overlap is unverified.
3. Do not add gas, electricity, flow, power, or temperature to OCEA mappings
   without verified source payloads, units, and time semantics. Preserve
   unknown values as source-side facts rather than guessing conversions.
4. Keep CETC heating as thermal energy in `kWh`, not grid electricity. Do not
   claim Energy-dashboard support for it in this change; assess the individual
   device UX and run a Recorder/dashboard validation before adding a supported
   category.
5. The current leak estimate's `WATER`/`MEASUREMENT` combination is not a
   valid Core 2026.7.3 pairing. When correcting it, preserve the entity's
   unique ID and `m³` value but remove the unsupported device/state classes
   until the API's temporal semantics justify a valid class. Do not create
   statistics from the estimate in the meantime.

The remaining evidence gate is the exact OCEA meaning, time basis, and update
semantics of `fuiteEstimee`; its present source-specific estimate behavior is
not enough to normalize it as an alert, index, or period total.

## Task 5 acceptance checklist

- [x] Water, heating energy, gas, and electricity resource families are
  distinguished, with current OCEA evidence separated from future possibilities.
- [x] Cumulative indexes, period consumption, flow, power, temperature, and
  other measurements have distinct semantics.
- [x] Unit preservation, explicit conversion, and time semantics are documented.
- [x] Sensor classes, state classes, entity categories, long-term statistics,
  and Energy/Water dashboard constraints were checked against Core 2026.7.3.
- [x] Existing external-statistic, private-progress, and entity identities and
  migration requirements are recorded.
- [x] Extension examples reuse generic quantity/unit behavior without claiming
  unverified source support.
