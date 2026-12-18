# OCEA Smart Building - Home Assistant Integration

[![marketplace][marketplace-badge]][marketplace-url]
[![release][release-badge]][release-url]
[![installations][installations-badge]][installations-url]

Home Assistant integration to monitor water and heating consumption from the [OCEA Smart Building](https://espace-resident.ocea-sb.com) resident portal.

Contributors can consult the independent [read-only API reference](docs/api/README.md).

## Features

- Dated cold- and warm-water consumption statistics in m³ for each PDS
  (point of measurement)
- Separate dated cold- and warm-water consumption statistics in m³ per dwelling
- Dated **CETC heating** statistics in kWh per PDS and dwelling (`Cetc` in
  the OCEA API), based on the resident portal's fluid and unit mapping
- Leak detection for each individual water meter
- Water statistics are compatible with the **Energy dashboard**
- Automatic Azure AD B2C authentication (no headless browser needed)
- Automatic token refresh
- UI-based configuration
- Native Home Assistant reconfiguration for the email and password

## Installation

### Marketplace (Home Assistant 2026.11 and above, recommended)

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Triskae&repository=ha_ocea_smart_building&category=integration)

Since Home Assistant 2026.11, HACS is built into Home Assistant as the
[Marketplace](https://www.home-assistant.io/integrations/marketplace/), found
under **Settings** → **Marketplace**. This integration is available in its
catalog.

1. Open the integration with the button above, or search for **OCEA Smart Building** under **Settings** → **Marketplace**
2. If this is your first time using the Marketplace, read the notice and accept it
3. Select **Install**, which takes you straight into the [configuration](#configuration)

If you previously installed the integration with HACS, Home Assistant migrates
it to the Marketplace automatically when you upgrade to 2026.11. You do not
need to reinstall it.

### HACS (Home Assistant 2026.10 and below)

On earlier versions, install the integration with HACS, where it is available
in the default repository:

1. [Open the repository in HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=Triskae&repository=ha_ocea_smart_building&category=integration)
2. Select **Download**
3. Restart Home Assistant

### Manual

Copy `custom_components/ocea_smart_building/` into `config/custom_components/` and restart Home Assistant.

## Configuration

[![Open your Home Assistant instance and add the integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ocea_smart_building)

Settings → Devices & Services → Add Integration → "OCEA Smart Building"

- **Email**: your OCEA resident portal email
- **Password**: your OCEA password

The integration creates one Home Assistant entry for the OCEA account and a
dwelling subentry for the selected dwelling. If your account has one accessible
dwelling, it is selected automatically. If several are accessible, choose which
one to monitor. To monitor another dwelling on the same account, open the
integration entry and select **Add dwelling**; you do not need to enter the
credentials again. OCEA dwelling and PDS identifiers are globally unique; a
dwelling can only be added once, even if several accounts can access it. The displayed occupation
status is indicative, based on the dates supplied by OCEA, and does not
determine access.

The integration's System Health page reports update status per configured
dwelling and aggregates per-meter reading availability across loaded account
entries. After a failed update, cached readings for that dwelling are counted as
unavailable until its next successful update.

### Experimental OCEA alerts

In the integration's options, **Enable OCEA alerts (beta)** is off by default.
Enable it to read the current alert feed for each dwelling. Disable it to stop
requesting these feeds and remove their entities from the running integration.
Home Assistant may retain their entity-registry entries as unavailable so they
can be restored if the option is enabled again. Credentials are unchanged.

The dwelling alert binary sensor reports any current alert, including categories
the integration does not recognize.
For each validated physical device, category-specific alert sensors are created
for the portal-declared categories `Fuite`, `Declipsage`, `Depassement`,
`Residuel`, and `Autre`, plus an `unknown` fallback. These map to stable English
keys (`leak`, `unclipping`, `threshold_exceeded`, `residual`, and `other`);
unknown labels share the fallback sensor. Alerts are matched by exact serial number against devices
in the same dwelling, with checks against known fluid values and installation
dates; a missing or `Inconnu` fluid does not block an exact serial match.
The portal code does not establish a category-to-fluid compatibility matrix,
so no category is suppressed based on fluid.
Unmatched alerts remain visible on the dwelling sensor.
Device-level states are `unknown` when an alert of that category cannot be
assigned confidently or the inventory is incomplete. An empty, successfully
fetched feed reports `off`; a failed feed is `unavailable`.
The dwelling binary sensor exposes active alerts in an `alerts` attribute only
when useful OCEA metadata is available. It includes OCEA start and end dates,
level, total loss and average flow. Category, serial number and location are
already represented by the entity or associated device and are not duplicated.
Device binary sensors expose only alerts matched reliably to that device.

An OCEA date with an explicit timezone is preserved with that offset. A date
without a timezone follows the confirmed OCEA convention of Europe/Paris;
ambiguous or nonexistent daylight-saving times are not guessed. A date-only
value is a calendar date interpreted at midnight in Europe/Paris. Invalid or
missing dates are not replaced.

A PDS with multiple physical devices is not represented as one physical meter.
Consumption entities remain scoped to their dwelling and PDS, while device
alert entities and device registry entries use OCEA's `device.id`. The
integration requires a nonempty `device.id`; it is never inferred from `pdsId`.
If one device ID is returned for multiple PDS in a dwelling, those records are
treated as one physical device only when their matching metadata agrees.
`device.id` is currently the Home Assistant physical-device identifier. Captures
show UUID v4 values, but no independent API contract establishing global
uniqueness or long-term stability has been verified. An opaque string is
therefore accepted and the identity should be treated as a prudent integration
assumption rather than a proven global contract. A change or reuse of this ID
could leave old devices orphaned or merge devices incorrectly in the Device
Registry; no automatic migration is claimed by the integration.
The historical leak entity unique IDs are retained as
`{DOMAIN}_{local_id}_{meter.identifier}_fuite_detectee` and
`{DOMAIN}_{local_id}_{meter.identifier}_fuite`. New alert entities use separate,
category-specific IDs and never reuse these leak IDs.
Malformed or ambiguous device inventory remains incomplete rather than creating
a fallback physical device. Device discovery refreshes every five hours; failed
or incomplete refreshes retain the last valid inventory.

As a beta assumption, an HTTP 200 response with an empty list means no current
alerts in that feed. An HTTP 204, invalid response or request failure instead
makes that feed unavailable; consumption updates and other alert feeds remain
independent. Alert feeds poll every 15 minutes, while consumption and device
inventory poll every five hours, so alerts are not real-time. OCEA alerts are
distinct from the existing estimated leak sensors. No alert history,
occurrence events or notifications are created.
When all configured dwellings are resolved, a temporary initial consumption
failure does not prevent the beta alert feeds from loading; consumption remains
unavailable until its coordinator refresh succeeds.

To notify yourself, create a Home Assistant automation with the desired alert
binary sensor changing from `off` to `on` and your chosen notification action.
This only notifies on that transition, not when an alert is already active
at startup or when a sensor recovers from an unknown or unavailable state.
Do not include account details, meter serial numbers or captured API responses
when reporting feedback.

### Water meters

The integration imports an external statistic for each cold- or warm-water PDS.
Water consumption is not exposed as a sensor. Leak entities remain available
per water meter.

When the detailed OCEA response includes `fuiteEstimee`, an additional
`Fuite estimée` sensor is created for that meter. It uses m³ and represents the
latest leak estimate reported by OCEA; it is not created when OCEA provides no
leak estimate. If OCEA starts reporting a leak after setup, the entity is added
automatically during the next coordinator update; no integration reload is
needed.

The integration also creates a `Fuite détectée` binary sensor for every
individual water meter. It is `off` when OCEA reports an estimated leak of
`0`, and `on` when the estimate is greater than `0`. If OCEA responds without
an estimate, the binary sensor is unknown rather than being treated as `off`.
If the meter cannot be reached, its leak entities are unavailable.

Use this binary sensor in automations, for example:

```yaml
alias: Alerte fuite d'eau OCEA
trigger:
  - platform: state
    entity_id: binary_sensor.ocea_smart_building_compteur_cuisine_fuite_detectee
    from: "off"
    to: "on"
action:
  - service: notify.mobile_app_telephone
    data:
      title: Fuite d'eau détectée
      message: Le compteur OCEA signale une fuite estimée.
```

The integration polls OCEA for consumption every five hours. Leak detection
therefore follows that refresh interval and is not real-time.

If OCEA returns an invalid or incomplete dated reading, the coordinator skips
it and logs a warning; its meter total can therefore be incomplete. The history
synchronizer does not advance over a response containing invalid readings and
retries that period later.

The integration discovers the available PDS and meter serial numbers during
setup, then refreshes the inventory and each meter's consumption for the
current calendar month every five hours. New meters are added automatically;
removed PDS readings disappear and their entities become unavailable. A failed
or incomplete inventory refresh keeps the last valid inventory.
If one meter is temporarily unavailable, its leak entities remain present but
unavailable until a later refresh succeeds; other meters continue to update.
When OCEA provides a PDS location, Home Assistant is offered that location as
the physical device's initial area. If it is absent, the suggested area is
`autre`; if one physical device is associated with PDS records in multiple
distinct areas, the suggested area falls back to `autre`. An absent location
does not override a single known location. If a physical device already has an
area in Home Assistant, its current area name is used as the suggestion instead
of a potentially conflicting OCEA location. Home Assistant preserves areas and
names users have customized.

### Developer structure

See [docs/architecture.md](docs/architecture.md) for module responsibilities,
data flow, and contributor-facing design invariants.

### Manual consumption explorer

The standalone CLI uses Python and `requests`, without Home Assistant:

Run the following commands in Bash. If your terminal uses another shell, such
as zsh, run `bash` first; the password prompt below uses Bash-specific options.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install requests
read -r -s -p "OCEA password: " OCEA_PASSWORD; echo
.venv/bin/python ocea_cli.py --email "YOUR_EMAIL" --password "$OCEA_PASSWORD" --verbose
unset OCEA_PASSWORD
```

Replace `YOUR_EMAIL` with your OCEA login. The password is not typed into shell
history, but it can be visible to other users through the process arguments
while the command runs. Use a trusted machine.

The CLI displays dashboard totals, requests dwelling-level consumption for
each supported fluid advertised by the first dwelling, and queries every
measurement point (PDS), including heating and other fluids. It reports the
unit, presence of known fields, and actual readings for each dwelling fluid;
unexpected fields are counted without displaying their names or values. By
default it requests daily granularity from the start of the current month
through today.
To choose an inclusive interval, add both `--start-date YYYY-MM-DD` and
`--end-date YYYY-MM-DD`. The default dates use the machine's local calendar;
the API request expresses each bound at the start or end of the day in UTC.
`--verbose` adds sanitized request traces.

The API may return no readings or readings spaced by months even when `Day` is
requested; the CLI displays only what OCEA actually returns. Daily readings
are available the following day, so today and future dates are excluded when
checking for missing readings. A failed PDS is reported without stopping the
others, and causes a nonzero exit status. Failure to discover dwelling fluids
or fetch one dwelling series is also reported without stopping PDS exploration.
This tool does not import historical data into Home Assistant.

Dates and consumption values are private even when dwelling and PDS identifiers
are omitted. Review and anonymize output before sharing it; do not commit it to
the repository. Do not share token output:
`--dump-tokens` deliberately displays parts of the authentication tokens.

### Reconfiguration

Open Settings → Devices & Services → OCEA Smart Building, then select the native **Reconfigure** action.

- The current email address is prefilled. A changed email can be saved only
  when OCEA confirms the same resident identifier; another resident requires
  a separate integration entry.
- The stored password is never displayed. Leave the password field unchanged to keep it, or enter a new password to replace it.
- Credentials are validated with OCEA before changes are saved.
- Home Assistant reloads the integration only when the validated configuration has actually changed.

If Home Assistant requests reauthentication, sign in with the same OCEA account
used for the entry. A successful reauthentication also
refreshes the account entry name. Reauthentication and reconfiguration retain
all configured dwellings even if a dwelling is no longer accessible.

Removing a dwelling subentry removes its devices and entities and its private
history cache; imported Recorder statistics are not deleted. Review automations,
dashboards and other references before removal. Removing the account entry
removes all of its dwelling subentries and their caches, but also leaves
Recorder statistics intact.

### Upgrading an existing installation

Back up Home Assistant before upgrading. Single-dwelling entries using schema
versions 1 or 2 are migrated to an account and a dwelling subentry without
requiring network access. The resident identity is established after successful
authentication. Existing leak entities and meter devices retain their identities
and customizations. An older private history cache, when present, is copied to
the dwelling cache. Until the resident identity is established, reauthentication
requires the existing email and a dwelling listed on the account.

Consumption from OCEA is historical data, not a real-time measurement. The
former consumption sensors are intentionally not recreated; their registry
entries may remain unavailable. Review dashboards, automations and Energy
sources that referenced them. The integration does not explicitly delete their
Recorder history, but retention is governed by Home Assistant and old sensor
statistics are not merged into the new external statistics.

Entries belonging to the same resident are not automatically merged. If more
than one old entry resolves to the same account, the additional entry cannot
finish setup; its configuration and history are retained for review. Do not
remove it before backing up and reviewing its customizations and references.
Unfinished development transitions remain unsupported.

## Energy dashboard

In Settings → Dashboards → Energy → Water consumption, select the OCEA
external statistics for either the dwelling or its meters. Do not select both
for the same water consumption: the dwelling series can include those meters
and would be counted twice. Replace the old OCEA
sensor sources instead of adding both: otherwise water may be counted twice.
Home Assistant does not change existing Energy dashboard settings automatically.
The previous water consumption entities are no longer provided; check dashboards
and automations that referenced them. Their existing Recorder history is not
deleted or migrated into the new statistics.
After an update that changes a PDS statistic ID, reselect the new OCEA meter
series in the Energy dashboard if that meter was previously selected.

The integration progressively fetches daily dwelling water and CETC readings,
starting at the later of the occupation start and the earliest valid installation
date among the selected meters for that fluid. If some installation dates are
missing or invalid, only valid dates are considered; if none is valid or no
meter is found, the occupation start is used. Both cases produce a warning.
The actual earliest installation may be unknown, and the API's historical
availability before the selected installation date is not established.
Only one device per PDS is selected. The history manager refreshes its meter
discovery daily, separately from the five-hour current inventory. PDS history
starts at the later of the occupation start
and that PDS's selected meter installation date. A unique current occupation is
required; missing or ambiguous start dates prevent backfill.

The history manager runs separately from the five-hour current-data coordinator.
It backfills completed days in inclusive periods ending at the end of each
calendar year, bounded by the last completed day. If the server responds with
HTTP 413, it reduces the requested range and persists that technical limit for
the series; subsequent requests continue from the day after the last successful
period. Once caught up, it checks the last three completed days daily and
revisits older periods weekly using the same annual boundaries. A correction is
applied when its period is rechecked; the time for a full pass depends on the
amount of history. Missing readings are not estimated, and an omitted date is
not treated as zero or as a deletion. Earlier readings from a replaced meter
may not be requested from OCEA, but already imported readings are retained.

The integration uses `Europe/Paris` as its calendar convention; OCEA's actual
aggregation timezone is not established. Daily values are assigned to the last
full hour of that day; they are not hourly measurements. The Home Assistant
timezone does not affect the statistic ID or the day assigned to a reading. A
PDS statistic series is identified by the dwelling, PDS and exact OCEA fluid. A
replacement device using the same PDS therefore continues that PDS series; a
different PDS creates a different series. Dwelling series have separate stable
identifiers derived from the dwelling and fluid. Statistic display names include
the dwelling identifier, which is visible in Home Assistant and stored in
Recorder metadata.

Backfill progress and readings are cached privately in Home Assistant. If the
cache is missing or invalid, the integration can rebuild history under the same
statistic ID using Recorder and available OCEA data; existing Recorder
statistics are neither reset nor deleted. Removing an entry deletes its cache
but leaves Recorder statistics intact. Changing the occupation or meter
installation date can change which dates OCEA is asked for, but does not change
the PDS statistic ID.

Home Assistant does not support a fixed or entity price for an external water
statistic; this integration does not provide a separate cost statistic.

The resident portal identifies the thermal fluid as `Cetc`, maps it to kWh and
adds consumption values for its equivalence calculations. A daily PDS response
has been observed with dated `consommations` values in kWh; dwelling responses
use the same expected format. These indications do not establish the server's
complete semantics for both endpoints. The integration assumes daily
consumption values and requires kWh for both, rejecting a different or missing unit.
Unavailable or invalid data is not imported. An unavailable installation date
also prevents importing that PDS. Daily values must represent consumption
rather than cumulative meter indexes. Dwelling and PDS heating statistics may
overlap and should not be counted together. An energy statistic does not
establish that the heat is electricity or that a specific Energy dashboard
section is appropriate for it.

The former dwelling-level CETC sensor is no longer provided, even when no CETC
PDS history is available. External statistics are not sensor entities: update
any dashboards and automations that referenced the old sensor. Its existing
Recorder history is not deleted or migrated into the new statistics.

## Troubleshooting

### The integration cannot connect or asks for authentication

Check that you can sign in to the OCEA resident portal and that Home Assistant
can access the internet. If your credentials have changed, use the integration's
**Reconfigure** action to update them. After a meter replacement, wait up to
five hours for the current inventory to refresh and the new entities to appear.
Historical statistics refresh their meter discovery daily. The System Health
page can help identify connection or meter-reading failures.

If history synchronization encounters an unexpected error, it logs the error
and retries automatically; historical statistics may be delayed.

You can download diagnostics from the integration menu in Settings → Devices &
Services. They omit credentials and dwelling or meter identifiers, but include
consumption data; review the file before sharing it.

Debug logging can also be enabled:

```yaml
logger:
  logs:
    custom_components.ocea_smart_building: debug
```

The integration's debug messages summarize API response shapes, types and
selected formats without logging account data or measurement values. Unknown
field names are replaced by temporary per-client fingerprints, so they cannot
be recovered from the logs. Other Home Assistant components may log different
information; review logs before sharing them.

## Removing the integration

In Settings → Devices & Services, open OCEA Smart Building and select
**Delete** from the integration menu. This removes its configuration and
entities from Home Assistant; it does not delete your OCEA account.
Then uninstall it from **Settings** → **Marketplace** (or from HACS on Home
Assistant 2026.10 and below) and restart Home Assistant to remove the
integration files.

<!-- Badge references -->
[marketplace-badge]: https://img.shields.io/badge/Home%20Assistant-Marketplace-41BDF5.svg?logo=home-assistant&logoColor=white
[marketplace-url]: https://my.home-assistant.io/redirect/marketplace_repository/?owner=Triskae&repository=ha_ocea_smart_building&category=integration
[release-badge]: https://img.shields.io/github/v/release/Triskae/ha_ocea_smart_building
[release-url]: https://github.com/Triskae/ha_ocea_smart_building/releases
[installations-badge]: https://img.shields.io/badge/dynamic/json?color=41BDF5&logo=home-assistant&label=integration%20usage&suffix=%20installs&cacheSeconds=15600&url=https://analytics.home-assistant.io/custom_integrations.json&query=$.ocea_smart_building.total
[installations-url]: https://analytics.home-assistant.io/custom_integrations.json
