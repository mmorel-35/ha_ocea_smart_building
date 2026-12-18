# Incomplete data formats

The [OpenAPI document](openapi.yaml) records fields and values supported by
the portal's browser-delivered code, the integration and the supplied
observations. It is not a complete server contract. Examples are not closed
enumerations: a portal declaration does not prove that a value is accepted by
every operation, returned to every account, or exhaustive. A replacement value
in a fixture is not an observation of the original value.

## Types supported by the integration

The schemas describe partial client-side expectations, not an exhaustive
guarantee about server responses. unrequired properties remain optional; accepting `null`
in a schema records a supported or tolerated form, not proof it is always sent.
The integration requires nonempty string PDS identifiers and device
`pdsId` values. PDS `emplacement` is optional and accepts a string or null.
For supported PDS and matched devices, other metadata may
accept strings or null, and coefficients accept numbers or null. The consumption-item
`consentement` is boolean or null; resident and dwelling `consentement` are
separate objects in portal use.

The resident endpoint supplies dwelling references via occupations, not
complete dwelling records. The separate dwelling response must contain its
matching identifier and a non-null address object; address components may
be absent, but must be strings when present.

The integration merges both responses into an `OCEADwelling` model whose `id`
is the OCEA `local_id`, holding the address, occupations and optional building,
floor and door designations. These designations may be absent and must be
strings when present; the observation contains strings. Names include the available designations with
localized labels and a translated fallback when the address yields no text.

## Identifiers

| API location | Meaning | Evidence and integration use |
| --- | --- | --- |
| `resident.id` | Resident account | UUID v4 observed, but any nonempty string is accepted for the account ConfigEntry unique ID. Stability across email changes is an operational assumption, not proven by a capture. |
| `occupations[].residentId` | Resident associated with an occupation | UUID v4 convention reported; not used by the integration. |
| `occupations[].logementId`, `local.id`, `{localId}` | Dwelling | Nonempty strings required; `local.id` must match the request and its address must be present. `logementId` is used for subentries, API calls and private-cache keys. |
| PDS `id`, device `pdsId`, request `pdsIds[]`, `{pdsId}` | Measurement point | Required nonempty strings, distinct from the PDS code. Used to match devices and fetch readings. A PDS is not a physical device. |
| PDS `emplacement` | Suggested physical-device area | Optional string or null. One distinct known location is suggested; missing locations are ignored when another is known. No known location or multiple distinct known locations use `autre`. |
| PDS `code` | Measurement-point code | UUID v4 confirmed in the observation; a universal v4 contract is not established. Optional, but a nonempty string when present. Retained as metadata, not used in place of PDS `id`. |
| Device `id` | Physical equipment | Required nonempty opaque string. UUID v4 is observed in captures but no independent API contract establishing global uniqueness or long-term stability was found; used as the physical Home Assistant device identity and in device-scoped alert IDs, with PDS identity kept separate. |
| Device `numeroSerie` | Equipment serial number | Required nonempty string for a physical device; used for display and exact alert matching, never as identity. |
| `{codeSite}` | Site code | String; format and relationship to other IDs are not established. Not used by the integration. |
| Resident response `codeClient` | Client code | Type and semantics not established; not used by the integration. |

Observed examples and the reported convention do not establish an exhaustive
server contract. Resident and PDS identifiers accept opaque strings and UUIDs
of other versions after trimming surrounding whitespace, without changing their
case. Device IDs are required and preserved as supplied; the integration rejects
an item with a missing, empty or non-string device ID and marks the inventory
incomplete. A device without a nonempty string `numeroSerie` is rejected as
invalid device data. Home Assistant device identifiers use the global `device.id`
directly. The integration does not migrate historical entity unique IDs when
removing the domain prefix, so Recorder history and customizations remain on
their original registry entries.
If the same `device.id` is associated with multiple PDS in one dwelling, the
integration consolidates it as one physical device only when serial, fluid and
installation metadata agree; conflicting records make the inventory incomplete.
The resident identifier is required.
Home Assistant `entry_id`,
`subentry_id`, entity IDs and device IDs are separate internal identifiers.
Private history storage keys are hashes of dwelling IDs, not OCEA resource IDs.
Fixture UUIDs are synthetic placeholders, not captured identifiers.

The supplied resident and dwelling observations contain consent objects with
a boolean validity flag and string source and update date. They also show
address components as strings, notification settings as booleans, and PDS
locations as strings. These are forms in an anonymized account-specific
capture, not proof of exhaustive types, presence or nullability. Address
components must be strings when present; PDS locations may be absent or null.
Dates may
have been replaced or altered during anonymization; no specific server date
format is inferred from them.

The integration parses consumption numbers and decimal strings, including a
comma decimal separator. It parses reading dates as ISO dates or timestamps,
but a `date-time` constraint would exclude date-only values. Invalid or
unsupported values may be treated as unavailable by the integration; this is
not proof that the server sends them. The portal also converts some values to
dates and performs JavaScript arithmetic, but those conversions alone do not
establish the raw JSON types. `isEstimated` is boolean or null and the
allocator reading's `emplacement` is a string or null, as specified by the
project maintainer. The integration's unclassified fallback is more permissive:
it can preserve unexpected values for these fields and `valeurCoefficientee`.
The latter's schema reflects the types recognized for allocator readings, not
a verified exhaustive server contract.

The integration's current alert reader accepts a string or null for
`numeroSerieAppareil`; the portal displays it as a serial number but does
not validate its raw type. `ocea-exporter` decodes
`local.referenceClient` into a Go string. These client expectations do not
establish that the server always sends those types or that the fields are
present. Neither `ocea-exporter` nor `gladys-ocea` supplies an alert
response contract.

The portal's start-date conversion for alerts substitutes the current time
when date conversion fails. That fallback is presentation behavior, not an
observed alert occurrence time. The alert start date is a string or null as
specified by the project maintainer; the alert end date and device location
are also nullable strings. Date formats and timezones remain unknown.

Obfuscated consumption-series data contains JSON numbers, while the separate
dashboard fixtures in `gladys-ocea` contain decimal strings. Neither source
contains the alert threshold/volume or comfort min/average/max fields. Their
OpenAPI `number` types are inferred from their meaning and portal use, not
confirmed by observations of those fields. They accept integers as well as
fractional JSON numbers; the schemas currently exclude null, although
nullability remains unverified.

For the remaining goals, dashboard and insight values, dwelling surfaces and
leak quantities, numeric types are working hypotheses based on their meaning
and portal usage, not observed field-specific JSON types. Dates, units, labels
and the root dwelling client reference are likewise modeled as strings by
inference. Null is allowed for these inferred fields except the leak quantities;
this is a provisional compatibility choice, not a server guarantee.

The supplied obfuscated resident response contains a null nested
`externalIdentity`; the portal checks whether it is non-null to detect
single sign-on. Its non-null type is unknown, and the same-named root field
is also unconfirmed, so both schemas remain unconstrained.

## Known values and presentation

The portal declares the fluid identifiers listed in the OpenAPI `Fluid`
schema. It uses `Temperature` and `Hygrometrie` for comfort and defines the
fluid groups `Eau`, `Chauffage`, `Thermique`, `Electricite`, `Gaz`,
`Temperature` and `Hygrometrie`. The water PDS and dashboard observations
contain `EauFroide` and `m3`. The integration recognizes `m3` for cold and
warm water and `kWh` for `Cetc`; this does not establish all server units.
The portal uses display labels `m3` for volume, `kWh` for energy and `U` for
heating allocators. Its comfort graph labels use °C and % for temperature and
humidity, respectively. Display labels do not establish the raw units returned
by the comfort API or all fluid-to-unit mappings.

The portal declares `Hour`, `Day` and `Month` granularities; supplied PDS
requests show `Day` and `Month`. Comfort uses `Hour` for the day view, `Day`
for week and month views, and `Month` for the year view. These client choices
do not establish the server's allowed combinations or boundaries.

## Remaining gaps

| Data | Known structure and outstanding questions |
| --- | --- |
| Electricity profile, resident links, dwelling devices | The portal declares five electricity profile codes and consumes the response as a scalar, but no exchange was supplied. Resident-link and dwelling-device responses remain unobserved. |
| Resident, dwelling and site | The portal maps consent objects and lists of occupations and advertised fluids; observations also show some address and notification fields. Complete nested structures, server nullability and required fields still need evidence. |
| PDS and devices | The portal's shared mapper reads device `id`, `pdsId`, `numeroSerie`, `fc` and `datePose`; the supplied response confirms these fields for the PDS lookup, but not the dwelling lookup. The integration requires a nonempty device `id` and `numeroSerie`; requiredness of `fc` and `datePose` and date formats remain uncertain. Portal reading types do not prove availability or server restrictions. |
| Dashboard consumption | An excerpt has a decimal-comma string and `m3`; the client also parses numbers. Server representations, nulls, other fluids and units, rounding and aggregation remain incomplete. The excerpt's measurement is a replacement, not an actual reading. |
| Consumption requests and series | Date strings and `Day`/`Month` requests are shown in fixtures, but accepted server date formats, time zones, boundary inclusivity, retention and aggregation rules are unknown. The integration parses ISO dates or timestamps and numeric values or strings. Complete item variants, requiredness, nullability and leak-estimate units remain unknown. |
| Comfort series and dashboard | Interior min/average/max are modeled as numbers based on their meaning and portal use, but no supplied comfort capture confirms their types or establishes the full response shape, raw units, date formats, missing/null behavior, exterior data or aggregation. See [comfort notes](domains/comfort.md). |
| Consumption insights | The portal maps a breakdown list and converts the start value to a date; field types are inferred. Complete nested structure, units, period definitions and availability are not established. The breakdown is theoretical, not measured per-device usage. |
| Dwelling and threshold alerts | The integration accepts a string or null for the dwelling alert serial; the documented threshold alert serial has the same inferred type, and its volume and value are modeled as numbers by inference. Complete response types, date formats, units, optionality, meanings and account or dwelling scope restrictions need verification. |
| Goals | `eauFroide` and `eauChaude` are modeled as nullable numbers by inference; their raw types, units, requiredness and complete response structure remain unverified. |

Future observations should be obtained only for resources the account is
authorized to access, then minimized and anonymized before being recorded.
Do not fabricate fixtures to resolve gaps. See the [fixture policy](README.md#fixtures-and-privacy).
