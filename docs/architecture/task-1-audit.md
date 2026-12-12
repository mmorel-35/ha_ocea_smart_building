# Task 1 — Existing architecture audit

This task document complements the maintained [architecture reference](../architecture.md),
which contains the C4 diagrams, runtime overview, module responsibilities and
long-lived invariants. It records the audit findings and design considerations
for the architecture roadmap.

## Audit basis

This audit follows the implementation in the current worktree, which includes
`upstream/main` and the changes from
[PR #37](https://github.com/Triskae/ha_ocea_smart_building/pull/37),
[PR #38](https://github.com/Triskae/ha_ocea_smart_building/pull/38), and
[PR #39](https://github.com/Triskae/ha_ocea_smart_building/pull/39). Those
changes are treated as code present here even if their GitHub review status
has not changed. The audit distinguishes implemented behavior from the
source-neutral architecture proposals in tasks 2–6.

## Module and responsibility map

| Area | Responsibility |
| --- | --- |
| [`__init__.py`](../../custom_components/ocea_smart_building/__init__.py) | Account entry lifecycle, shared session/client, dwelling runtimes, platform forwarding, migrations, and cleanup. |
| [`config_flow.py`](../../custom_components/ocea_smart_building/config_flow.py) | Credential validation, account and dwelling setup, reauthentication, reconfiguration, and dwelling selection. |
| [`coordinator.py`](../../custom_components/ocea_smart_building/coordinator.py) | OCEA PDS/device discovery, five-hour current-data polling, reading normalization, and update errors. |
| [`history.py`](../../custom_components/ocea_smart_building/history.py) | Independent worker for dated dwelling/PDS readings across occupation periods, per-period private progress, retries, corrections, and external Recorder statistics. |
| [`entity.py`](../../custom_components/ocea_smart_building/entity.py), [`sensor.py`](../../custom_components/ocea_smart_building/sensor.py), [`binary_sensor.py`](../../custom_components/ocea_smart_building/binary_sensor.py) | Stable meter/device identity, numeric OCEA leak estimates, and the estimate-derived binary leak indicator. |
| [`diagnostics.py`](../../custom_components/ocea_smart_building/diagnostics.py) | Account and per-dwelling diagnostics with Home Assistant redaction of credentials, dwelling/PDS IDs, serials, and location. |
| [`presentation.py`](../../custom_components/ocea_smart_building/presentation.py), [`system_health.py`](../../custom_components/ocea_smart_building/system_health.py) | Dwelling labels and integration reachability/runtime health reporting. |
| [`ocea/`](../../custom_components/ocea_smart_building/ocea/) | Browser-compatible B2C authentication, async API client, typed OCEA models, and errors; the caller owns the injected HTTP session. |
| [`const.py`](../../custom_components/ocea_smart_building/const.py), translations | Fluid metadata, units, entity/config-flow strings, and English/French translations. |
| [`docs/api/`](../api/), [`scripts/`](../../scripts/), [`tests/`](../../tests/) | API contract/fixtures, coverage and fixture validators, and integration behavior tests. |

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

The API reference is structural documentation, not a captured account response.
The current OpenAPI work clarifies known fields, descriptions, and enumerated
values and tests those contracts; unobserved server behavior remains explicitly
unknown.

## History synchronization and occupation periods

The history worker validates and sorts the OCEA occupation periods for each
dwelling. It skips unoccupied gaps, honors inclusive end dates, caps requests
at the last completed local day, and keeps each occupation period's cursor,
retry state, and adaptive request limit in the private store. Separate
occupation periods still publish into the same dwelling/PDS statistic series;
their stable opaque period keys do not depend on the date of retrieval.
Validation checks future periods for overlaps before excluding them from
requests.

Requests use inclusive calendar-year boundaries. If OCEA returns HTTP 413,
the worker reduces and persists that period's technical request range without
changing the calendar boundary. A legacy stored 90-day limit is treated as
uncapped. Open or not-yet-ended periods that have caught up are periodically
rechecked for corrections; completed closed periods are not rechecked. A
failed period or series does not block the others. The server's maximum
accepted range remains empirical and is not inferred from the client-side
calendar-year window.

## Meters, fluids and measurements

The API boundary models a dwelling, a point of measurement (PDS), and a device
separately. `OCEAMeter` combines an OCEA `OCEAPds` with device metadata returned
for that PDS. Its identifier is the PDS identifier, not an independently
established physical-meter identity. The coordinator matches device data by
`pdsId`; if device metadata is unavailable, the PDS can still be represented.
There is no source-neutral physical-meter model or cross-source matching key.

The current supported-fluid map distinguishes cold water (`EauFroide`), warm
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
separate statistic IDs. A PDS statistic ID hashes `local_id` and the PDS ID
but no longer includes a fluid suffix; a dwelling aggregate remains
dwelling- and fluid-scoped. The change from per-fluid PDS IDs is recorded in
the changelog, and the worker rebuilds the new series from OCEA history rather
than renaming prior Recorder series. The private Store is keyed by a dwelling
ID hash and holds daily values and per-period progress by statistic ID. Cache
reconciliation removes days outside current occupation and installation
bounds, but does not delete already-published Recorder rows. Removing a
dwelling removes its private cache but leaves Recorder statistics intact.

Entity unique IDs include the OCEA dwelling and PDS identifiers and remain a
separate compatibility boundary. Water dashboard/fluid keys are `water` and
`warm_water`; PDS statistics no longer append those keys. The target model
still distinguishes a future physical `meter_id` and optional `channel_id`
from the OCEA PDS reference. Dwelling aggregates remain separate at dwelling
scope. The prior Recorder series are not renamed by the current change, and
legacy consumption-sensor Recorder history is not migrated into external
statistics.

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

The target design selects direct subscription through Home Assistant's MQTT
integration instead of creating a second broker client or consuming discovery
entities. MQTT remains optional so OCEA-only installations continue to work;
the eventual manifest should use `after_dependencies`. A direct-subscription
adapter must wait for MQTT availability, validate JSON and field types, and
release subscriptions on unload. The deployed topic, payload schema, unit and
identifier semantics, cadence, and availability rules are evidence gates for
task 8; they are not reasons to keep the ingestion-path decision open.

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

The decoded wmbusmeters JSON fields must not be conflated: `meter` is the
decoding-driver name, `name` is the configured display name, and `id` is the
meter identifier published by the selected driver. `id` may be the physical
serial number, but this is not guaranteed across drivers or deployments. The
driver contract and real payload must therefore verify that `id` is physically
compatible with OCEA `Device.numeroSerie`; neither `Device.id` nor
`Device.pdsId` participates in this comparison. `$METER_ID`, topic segments,
`meter`, and `name` are also not substitute serial values until explicitly
verified.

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

The current `todo` rules are `config-flow-test-coverage`,
`log-when-unavailable`, `test-coverage`, `dynamic-devices`,
`exception-translations`, `icon-translations`, `repair-issues`, `stale-devices`,
and `strict-typing`. The YAML comments identify incomplete config-flow coverage,
missing availability-transition logging, reload-required meter discovery, and
incomplete repair coverage for account conflicts. Diagnostics are implemented
and tested; `quality_scale.yaml` marks that rule `done`, and
`test_quality_scale.py` protects the status. Review the remaining statuses and
their reasons rather than silently promoting them during the refactor.

## Decisions carried into task 2

1. Keep the current OCEA Recorder contract: PDS statistic identity uses
   `local_id` plus PDS and excludes fluid; dwelling aggregates remain
   dwelling- and fluid-scoped. Do not merge either with a future physical
   meter/channel identity without a tested migration.
2. Keep source identity separate from physical identity. `local_id` identifies
   an OCEA dwelling and the opaque string PDS ID identifies an OCEA measurement
   point; neither is automatically a cross-source meter ID. Dwelling totals
   remain separate measurements.
3. Treat OCEA dated PDS and dwelling values as period consumption, keep the
   two scopes separate, and do not add them because the API contract does not
   prove they are disjoint. Normalize only verified fluid/unit mappings.
4. Keep `fuiteEstimee` as an OCEA estimate, not an alert or local detection
   rule. The alert endpoints remain unusable until representative authorized
   responses establish their schema and permissions.
5. If MQTT is implemented, use Home Assistant's native MQTT API for direct
   ingestion as the initial design; do not add a second broker client or an
   entity-source adapter in parallel. Verify the deployed `wmbusmeters`
   contract before enabling subscriptions or matching.
6. Preserve the existing B2C/API adapter, five-hour current-data polling,
   diagnostics redaction, and quality-scale gates. New source-neutral behavior
   must not weaken these boundaries.
