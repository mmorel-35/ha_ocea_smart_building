# Architecture roadmap

## Completed architecture design

Tasks 1 to 6 are complete. Together, their documents record the architectural
decisions and constraints that guide implementation:

1. [Task 1 — Existing architecture audit](task-1-audit.md) — **Completed**
2. [Task 2 — Source-independent business model](task-2-business-model.md) — **Completed**
3. [Task 3 — Target architecture](task-3-target-architecture.md) — **Completed**
4. [Task 4 — Multi-source management](task-4-multi-source-management.md) — **Completed**
5. [Task 5 — Generalizing resources and measurements](task-5-fluids-measurements.md) — **Completed**
6. [Task 6 — Unified alerts and events](task-6-alerts-events.md) — **Completed**

## Next implementation phase

**Task 7 — Progressive core refactoring** introduces the target architecture
incrementally while preserving existing OCEA behavior and Home Assistant
compatibility. Its scope is:

- Source-independent domain model, application services, and ports.
- Data-source boundaries and the OCEA adapter.
- Identity registry, source-reference management, and persistence boundaries.
- Measurement handling and progressive extraction of the current history
  worker into a source-independent synchronization engine, OCEA historical
  source adapter, progress persistence boundary, and Recorder publisher.
- Alert and event model.
- Home Assistant runtime and entity integration.

OCEA remains the only implemented and active data source throughout this work.
It must remain fully operational; each increment must be independently
testable and must not require another data source to be configured.

## Future data sources

The architecture can accommodate multiple data sources, but that capability
does not commit the project to implementing a specific external source.
`wmbusmeters`, MQTT, radio-meter association, and AES-related implementation
are not planned in this phase. Reconsider external-source integration only
when its technical contract and required evidence are available, under a
separately defined scope and implementation task.

## Documentation lifecycle

As implementation progresses, move durable architectural decisions into the
maintained [architecture reference](../architecture.md) or relevant project
documentation. Keep these task documents as records of decisions and evidence
gates, not as a permanent duplicate of the maintained reference; revise or
remove notes that are no longer useful.
