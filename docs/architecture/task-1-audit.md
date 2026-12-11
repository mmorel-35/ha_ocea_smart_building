# Task 1 — Existing architecture audit

This task document complements the maintained [architecture reference](../architecture.md),
which contains the C4 diagrams, runtime overview, module responsibilities and
long-lived invariants. It records the audit findings and design considerations
for the architecture roadmap.

## Audit basis

The working branch is based on `main`; the PRs remain open on GitHub and their
commits are not included in this branch. As requested, this audit considers
their proposed changes in
[PR #7](https://github.com/Triskae/ha_ocea_smart_building/pull/7),
[PR #31](https://github.com/Triskae/ha_ocea_smart_building/pull/31), and
[PR #35](https://github.com/Triskae/ha_ocea_smart_building/pull/35) as
architectural context. The PR notes below distinguish proposed behavior from
code present on this branch. Refresh this section when the PRs are resolved.

## Module and responsibility map

| Area | Responsibility |
| --- | --- |
| [`__init__.py`](../../custom_components/ocea_smart_building/__init__.py) | Account entry lifecycle, shared session/client, dwelling runtimes, platform forwarding, migrations, and cleanup. |
| [`config_flow.py`](../../custom_components/ocea_smart_building/config_flow.py) | Credential validation, account and dwelling setup, reauthentication, reconfiguration, and dwelling selection. |
| [`coordinator.py`](../../custom_components/ocea_smart_building/coordinator.py) | OCEA PDS/device discovery, five-hour current-data polling, reading normalization, and update errors. |
| [`history.py`](../../custom_components/ocea_smart_building/history.py) | Independent worker for dated dwelling/PDS readings, private progress storage, retries, corrections, and external Recorder statistics. |
| [`entity.py`](../../custom_components/ocea_smart_building/entity.py), [`sensor.py`](../../custom_components/ocea_smart_building/sensor.py), [`binary_sensor.py`](../../custom_components/ocea_smart_building/binary_sensor.py) | Stable meter/device identity and OCEA estimated-water-leak entities. |
| [`presentation.py`](../../custom_components/ocea_smart_building/presentation.py), [`system_health.py`](../../custom_components/ocea_smart_building/system_health.py) | Dwelling labels and integration reachability/runtime health reporting. |
| [`ocea/`](../../custom_components/ocea_smart_building/ocea/) | Browser-compatible B2C authentication, async API client, typed OCEA models, and errors; the caller owns the injected HTTP session. |
| [`const.py`](../../custom_components/ocea_smart_building/const.py), translations | Fluid metadata, units, entity/config-flow strings, and English/French translations. |
| [`docs/api/`](../api/), [`scripts/`](../../scripts/), [`tests/`](../../tests/) | API contract/fixtures, coverage and fixture validators, and integration behavior tests. |
| `diagnostics.py` (PR #7 proposal) | Would provide redacted config-entry diagnostics; it is not present on this branch. |

## OCEA data flow

The config flow validates credentials through Azure AD B2C before persisting
them, retrieves the resident and accessible dwellings, and stores credentials
on the parent account entry while storing each selected OCEA dwelling ID on
its subentry. Setup creates one Home Assistant-managed HTTP session and
account-scoped `OCEAApiClient`; B2C authentication state and access/refresh
tokens remain in memory. The session is shared by the dwelling coordinators
and history managers, then detached on unload.

The API client validates response shapes and converts API objects into typed
models. The principal request path is:

| Purpose | OCEA request | Consumer and transformation |
| --- | --- | --- |
| Resident identity and occupations | `GET /api/v1/resident` | Config flow and history; validates account identity and occupation dates. |
| Dwelling details and advertised fluids | `GET /api/v1/local/{local_id}` | Config flow and history; validates the requested dwelling and selects supported fluids. |
| Dwelling dashboard totals | `GET /api/v1/local/{local_id}/dashboard/consos` | Coordinator; maps supported fluid codes to finite decimal totals. |
| Points of measurement | `GET /api/v1/local/{local_id}/pds` | Coordinator; filters PDS records to configured supported fluids. |
| Device metadata | `POST /api/v1/local/appareils` | Coordinator; matches devices to PDS by the string `pdsId`. |
| Current PDS readings | `POST /api/v1/local/{local_id}/pds/{pds_id}/conso` | Coordinator; requests the current month, validates typed daily items, aggregates values, and retains latest leak metadata. |
| Historical PDS/dwelling readings | `POST /api/v1/local/{local_id}/pds/{pds_id}/conso` and `POST /api/v1/local/{local_id}/conso/{fluid}` | History manager; requests date-bounded daily series and imports corrected cumulative sums as external statistics. |

Authentication, data, temporary API, and connectivity failures are translated
at the client/coordinator/history boundaries. Authentication failures can start
reauthentication; history and discovery retry temporary failures. A failed
individual meter read does not discard other meter or dwelling readings.
Malformed or incomplete data is not treated as zero, and raw account data is
not logged.

## History change proposed by PR #31

The code on `main` currently backfills in chunks of up to 90 days. PR #31
proposes inclusive requests ending at each calendar-year boundary or the last
completed day, with a persisted per-series cap that adapts after HTTP 413 while
keeping the calendar boundary. It treats a legacy persisted 90-day default as
uncapped. This audit considers that proposed behavior as the post-merge context;
the maximum period accepted by OCEA remains empirical and must not be inferred
from the larger client-side range.

## Meters, fluids and measurements

The API boundary models a dwelling, a point of measurement (PDS), and a device
separately. `OCEAMeter` combines an OCEA `OCEAPds` with device metadata returned
for that PDS. Its identifier is the PDS identifier, not an independently
established physical-meter identity. The coordinator matches device data by
`pdsId`; if device metadata is unavailable, the PDS can still be represented.
There is no source-neutral physical-meter model or cross-source matching key.

The current supported-fluid map distinguishes cold water (`EauFroide`), hot
water (`EauChaude`), and CETC heating (`Cetc`). It centralizes API units,
dashboard keys, statistics keys and units, labels, and leak-entity support.
The map enables water-leak entities for the two water fluids, not CETC.

Dashboard values and dated readings are parsed as finite `Decimal` values.
Items can carry calendar dates or timestamps; the coordinator aggregates valid
daily values and retains unit, consent, response type, and estimated-leak
metadata. Current readings cover the current month and refresh every five
hours. History treats daily values from both PDS and dwelling endpoints as
consumption amounts, not cumulative indexes. The available evidence does not
establish that those series are disjoint, so they remain separate and must not
be added together.

## Statistics and alerts

Consumption history is imported through Home Assistant Recorder's
external-statistics API; it is not exposed as a stateful consumption sensor.
Daily amounts are published with running sums and unit classes derived from
fluid metadata (water in m³, CETC heating in kWh). Dwelling and PDS series have
separate statistic IDs. Their identity hashes the dwelling ID and, for PDS
history, the PDS ID, then appends the fluid key. The private Store is keyed by
a dwelling-ID hash and holds progress by statistic ID. Removing an entry
removes its private cache but leaves Recorder statistics intact.

Entity unique IDs include the OCEA dwelling and PDS identifiers, while
statistic IDs also depend on `fluid_key`; both are compatibility boundaries.
PR #35 changes water keys from `cold_water`/`hot_water` to `water`/`warm_water`.
If merged, this changes generated statistic IDs for existing water series. The
PR updates code and tests but does not add a Recorder statistic-ID migration.
An earlier proposal to base every meter-level statistic on `meter_id` alone is
superseded: a physical meter can have independent registers/channels that
require separate series. The stable physical `meter_id` remains distinct from
source PDS identity, while a stable `channel_id` is included when needed to
distinguish series. Dwelling aggregates remain separate at dwelling scope.
Current statistic IDs and private progress keys are not changed until an
explicit migration maps each existing series without combining incompatible
quantities. Legacy consumption-sensor Recorder history is also not migrated
into the external statistics.

The API inventory also discovers account-level threshold-alert endpoints and
dwelling current/completed-alert endpoints
([inventory](../api/inventory/endpoints.yaml)). The client-coverage map marks
all four as not implemented, and the inventory has no observed payloads.
Therefore these portal alert feeds are not part of the current integration's
runtime behavior or a verified response model.

The current alert path is OCEA-specific. `fuiteEstimee` is parsed from water
or unclassified dated items and carried as the latest meter estimate. The
estimated-volume sensor is added when OCEA first supplies an estimate. The
binary sensor is on above zero, off at zero, and unknown when the estimate is
absent. These are OCEA-derived leak indicators, not independently detected
events. There is no shared alert/event type, acknowledgement lifecycle, or
source-independent rule engine.

## MQTT and wmbusmeters

Home Assistant's native MQTT integration owns the broker connection. An
integration can wait for the MQTT client, subscribe to topics, and register
the returned unsubscribe callback for config-entry unload. The manifest uses
`dependencies` when MQTT is required and `after_dependencies` when it is
optional. This project has no MQTT dependency or subscription today. The
targeted Home Assistant version exports `async_subscribe` and
`async_wait_for_mqtt_client` through its
[MQTT component API](https://github.com/home-assistant/core/blob/2026.7.3/homeassistant/components/mqtt/__init__.py).
See the [integration manifest documentation](https://developers.home-assistant.io/docs/creating_integration_manifest/)
and [MQTT integration documentation](https://www.home-assistant.io/integrations/mqtt/).

Two approaches have different ownership:

- **Direct subscription:** this integration subscribes to configured
  wmbusmeters topics, validates and normalizes payloads, and creates/updates
  entities through its device and identity model. This allows source
  association before publishing but requires explicit parsing, availability,
  duplicate handling, and subscription lifecycle tests.
- **MQTT Discovery:** the publisher sends Home Assistant discovery
  configuration and the MQTT integration creates MQTT platform entities. This
  can suit independent meter entities, but does not associate them with OCEA
  dwellings or unify duplicate physical meters by itself.

Either approach should reuse Home Assistant's MQTT integration instead of
creating a second broker client. A direct-subscription design must wait for
MQTT availability, validate JSON and field types, and release subscriptions
on unload. Whether MQTT is required, how retained/offline messages affect
availability, and how source identities map to devices remain open decisions.

The official [wmbusmeters README](https://github.com/wmbusmeters/wmbusmeters/blob/master/README.md)
shows MQTT publication via a configured shell command using `mosquitto_pub`,
`$METER_ID`, and `$METER_JSON`; `wmbusmeters/$METER_ID` is an example topic,
not a guaranteed default. JSON fields are produced by the selected meter
driver and vary by meter; examples include media, meter/name/ID, measurements,
and timestamp. Static and calculated fields can be configured. Its
`alarmshell` example concerns receiver/dongle activity and timeout alarms, not
a standard per-meter leak event. This repository contains no actual
wmbusmeters configuration or payload, so real topics, payload schema, units,
cadence, availability policy, and identifiers must be confirmed before
implementation.

## Tests and quality gates

Tests cover config flow and entry lifecycle, coordinator/entity behavior,
authentication and API models, external-statistics history, dwelling
presentation, and system health. The API reference and fixtures also have
consistency checks.

`quality_scale.yaml` lists Bronze-through-Platinum rules as `done`, `todo`, or
`exempt` with a reason. `test_quality_scale.py` checks the inventory, valid
statuses, and selected protected invariants; this does not prove complete
compliance with every rule. CI blocks on pytest, API/OpenAPI and fixture
validation, OCEA-client coverage, Ruff, strict mypy for `ocea/`, compilation,
JSON validation, and patch formatting. `test_settings.py` checks important CI
and release workflow contracts.

The current `todo` rules on `main` are `config-flow-test-coverage`,
`log-when-unavailable`, `test-coverage`, `diagnostics`, `dynamic-devices`,
`exception-translations`, `icon-translations`, `repair-issues`, `stale-devices`,
and `strict-typing`. The YAML comments identify incomplete config-flow coverage,
missing availability-transition logging, reload-required meter discovery, and
incomplete repair coverage for account conflicts. These statuses and their
reasons should be reviewed rather than silently promoted during the refactor.
When evaluating the three open PRs as already merged, account for PR #7's
proposed transition of `diagnostics` to `done`; the other listed `todo` rules
are unchanged by the reviewed PRs.

PR #7 proposes diagnostics tests and changes the diagnostics quality-scale
rule from `todo` to `done`. Its proposed snapshot includes account/session,
coordinator, and history-worker status and redacts email, password,
dwelling/PDS IDs, serial number, and location. Until merged, diagnostics are
absent from this branch and the quality-scale status remains `todo`.

## Prioritized recommendations for task 2

1. **Preserve statistics identity until migration is defined.** Distinguish a
   stable physical `meter_id` from a per-register/channel `channel_id`; use
   both for separate series where necessary. Keep dwelling aggregates
   dwelling-scoped. Preserve existing Recorder IDs and private progress until
   a tested migration maps every series. Resolve PR #35's `fluid_key` change
   in that context rather than treating it as harmless terminology. Keep
   entity unique IDs as a separate compatibility decision.
2. **Separate source scope from physical identity.** Define source references
   for account-, dwelling-, measurement-point-, meter-, or channel-scoped
   observations. An OCEA PDS is a measurement point, not necessarily a
   physical meter; preserve dwelling aggregate measurements without attaching
   them to a meter.
3. **Specify measurement semantics.** Define fluid/energy types, units,
   consumption versus cumulative-index semantics, timestamps/timezone, missing
   data, corrections, and handling of potentially overlapping dwelling and
   per-meter totals.
4. **Define alert normalization separately from readings.** Preserve the
   distinction between an unknown estimate and no leak, and specify how
   source-specific alerts map to a shared event lifecycle.
5. **Choose one `wmbusmeters` ingestion path from the real deployment.** Inspect
   its configuration and representative non-sensitive data; then select
   direct native MQTT subscription or explicitly selected MQTT Discovery
   entities. Do not make both paths prerequisites or implement both by
   default; define validation and availability behavior and test unload/reload.
6. **Keep the OCEA adapter boundary and quality gates intact.** Keep B2C/API
   behavior isolated from the future domain model; update quality-scale status
   and guarded tests whenever compliance changes.
