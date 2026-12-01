# Índice de documentación

Punto de entrada a la documentación técnica de **Residue Annotation Platform**. Todos los enlaces locales se validan automáticamente mediante [`scripts/validate_repo.py`](../scripts/validate_repo.py).

| Documento | Estado | Audiencia | Qué cubre |
| --- | --- | --- | --- |
| [README principal](../README.md) | Verificado | Todo el equipo | Qué hace la plataforma, arranque local/VPN/MN5, endpoints, CLI y comandos de verificación. |
| [Arquitectura](architecture.md) | Verificado | Desarrollo y revisión técnica | Topología de contenedores y workers, organización de backend y frontend, DAG de 19 stages, flujos de ejecución/tracking y esquema PostgreSQL. |
| [Runbook de operaciones](operations-runbook.md) | Verificado | Operación y despliegue | Healthchecks, métricas Prometheus, límites de artefactos remotos, backup/restore, migración de permisos no-root y rollout/rollback. |
| [Modelo de amenazas](security-threat-model.md) | Borrador para revisión | Seguridad y operación | Activos, fronteras de confianza, registro de amenazas `T-01..T-10` y aprobaciones requeridas antes de producción. |
| [Estado actual de MN5](mn5-current-state.md) | Evidencia read-only (2026-10-14) | Desarrollo, operación y ciencia | Perfil de conectividad VPN/SFTP, perímetro GPFS, snapshots de benchmarks verificados y evidencia aún pendiente. |
| [Inventario de stages en MN5](mn5-stage-code-inventory.md) | Evidencia read-only (2026-10-10) | Desarrollo y ciencia | Inventario técnico del pipeline remoto en GPFS, contratos de stages, recursos y dependencias observadas. |
| [Importación histórica MN5](mn5-historical-import.md) | Evidencia histórica (2026-10-18/24) | Desarrollo y ciencia | Proyección de corridas reales de `APOE/P02649` al modelo durable, límites de ingesta y contratos de BioEmu/DDG. |

## Convenciones de estado

- **Verificado:** contrastado directamente contra el código, configuración o tests del checkout actual.
- **Borrador para revisión:** describe controles implementados localmente pero requiere revisión/aprobación externa antes de producción.
- **Evidencia read-only / histórica:** captura observaciones fechadas sobre MareNostrum 5 sin sustituir pruebas E2E futuras.
