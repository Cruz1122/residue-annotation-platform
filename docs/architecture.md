# Arquitectura — Residue Annotation Platform

**Estado:** Verificado contra el código del repositorio  
**Audiencia:** Desarrollo, revisión técnica y operación

Este documento describe la arquitectura real implementada en el repositorio: topología de procesos, organización modular de backend y frontend, flujos de ejecución y seguimiento en MareNostrum 5 (MN5), modelo de datos en PostgreSQL y fronteras de seguridad.

---

## 1. Principios de diseño

- **Monolito modular con procesos separados por responsabilidad:** `backend/` contiene un único código base con tres entry points: servidor HTTP/SSE ([`app/main.py`](../backend/app/main.py)), worker de cola/HPC ([`app/worker.py`](../backend/app/worker.py)) y CLI operativa ([`app/manage.py`](../backend/app/manage.py)). No hay microservicios ni comunicación HTTP interna entre API y workers; coordinan estado mediante PostgreSQL y transacciones con locks (`SKIP LOCKED` y leases).
- **Organización por *vertical slices* (`features/`):** tanto el backend como el frontend agrupan código por dominio funcional (`auth`, `proteins`, `runs`, `stages`, `annotations`, `artifacts`, `uploads`, `health`). `core/` e `infrastructure/` alojan únicamente capacidades transversales.
- **Única frontera pública:** el navegador solo se comunica con FastAPI (`/api/v1/*`). Nunca recibe credenciales HPC, rutas absolutas de GPFS ni comandos Slurm.
- **Sin datos sintéticos:** la plataforma no incluye fixtures científicos de producto. Todo lo que muestra la interfaz proviene de resultados persistidos en PostgreSQL y artefactos verificados en `ArtifactStore`.
- **Invariantes científicas estrictas:** todas las anotaciones por residuo se indexan por `(aa_position 1-based, aa_ref)` sobre la secuencia canónica identificada por `sequence_sha256`; `NA` representa ausencia de dato y nunca se convierte en cero; las energías FoldX (kcal/mol) y Rosetta (REU) se mantienen separadas.

---

## 2. Topología de ejecución y fronteras de red

[`compose.yml`](../compose.yml) define un stack común (`db`, `migrate`, `backend`, `frontend`) y **dos perfiles HPC mutuamente excluyentes**:

- **Perfil `vpn` (estación de trabajo):** levanta un contenedor [`vpn`](../infra/mn5-vpn/Dockerfile) aislado (`openfortivpn`, único servicio con `NET_ADMIN`) y tres workers especializados que comparten su namespace de red (`network_mode: service:vpn`) sin capacidades privilegiadas:
  - `worker-vpn-snapshots`: sincroniza estados de etapa desde `run_context.json` en lotes acotados sin esperar descargas de artefactos.
  - `worker-vpn`: publica manifiestos y artefactos verificados de campañas externas en modo solo lectura (`MN5_EXTERNAL_TRACKING_ONLY=true`).
  - `worker-vpn-executor`: procesa corridas normales creadas desde la aplicación (preflight, transferencia SCP, envío Slurm, polling y publicación).
- **Perfil `mn5` (host autorizado en MareNostrum 5):** ejecuta `worker-mn5` directamente con los binarios locales de Slurm (`sbatch`, `squeue`, `sacct`, `scancel`) y el GPFS montado, sin VPN ni SSH.

```mermaid
flowchart LR
  Browser["Navegador\nAstro + Preact + Mol*"] -->|REST / SSE :4742 -> :8742| API["FastAPI Web\nbackend/app/main.py"]
  API <--> DB[("PostgreSQL 16\n18 tablas core + 19 annotation_*")]
  API <--> Store[("Volumen compartido\nresidue-artifacts")]

  subgraph Workers["Workers del backend (backend/app/worker.py)"]
    WExec["worker-vpn-executor / worker-mn5\n(corridas de usuario: preflight, submit, poll, publish)"]
    WPub["worker-vpn\n(publica manifiestos y artefactos externos)"]
    WSnap["worker-vpn-snapshots\n(refresca run_context.json)"]
  end

  Workers <--> DB
  WExec <--> Store
  WPub <--> Store

  subgraph HPC["Frontera HPC (app/infrastructure/hpc)"]
    VPN["Contenedor vpn\nopenfortivpn (único NET_ADMIN)"]
    SSH["SSH/SCP + SFTP read-only"]
    Native["Slurm + GPFS local (perfil mn5)"]
  end

  WExec -->|perfil vpn| VPN
  WPub -->|perfil vpn| VPN
  WSnap -->|perfil vpn| VPN
  VPN --> SSH
  SSH --> MN5["MareNostrum 5\nSlurm + GPFS"]
  WExec -->|perfil mn5| Native
  Native --> MN5
```

Puertos de desarrollo fijos:
- Frontend Astro: `4742`
- Backend FastAPI: `8742`

---

## 3. Arquitectura del backend (`backend/`)

```text
backend/
├── app/
│   ├── main.py                  # App FastAPI, CORS, manejo de errores 422 y registro de routers /api/v1
│   ├── worker.py                # Loop de worker: ejecuta process_one(session) en bucle con polling
│   ├── manage.py                # CLI administrativa: bootstrap-admin, import-mn5, import-mn5-campaign
│   ├── core/
│   │   ├── config.py            # Settings tipados por entorno (dev/test/prod, auth, HPC, MN5)
│   │   ├── db.py                # Engine SQLAlchemy, SessionLocal y Base declarativa
│   │   ├── auth.py              # Dependencias FastAPI de identidad/rol y modo fail-closed en prod
│   │   ├── security.py          # Derivación scrypt, JWT access tokens y hashing de tokens opacos
│   │   └── observability.py     # Métricas Prometheus (/api/v1/metrics) y correlación worker_event
│   ├── features/
│   │   ├── health/              # GET /health, /health/db, /metrics
│   │   ├── auth/                # Registro, login, refresh rotation, verificación email (Resend), roles admin
│   │   ├── proteins/            # Registro FASTA, deduplicación por sequence_sha256, aliases y catálogo por proyecto
│   │   ├── uploads/             # Carga y descarga autenticada de inputs pequeños (FASTA/PDB/mmCIF)
│   │   ├── stages/              # Registro declarativo de los 19 stages (DAG, columnas, artefactos, recursos)
│   │   ├── runs/                # Dominio principal de corridas, DAG, caché, preflight, Slurm y tracking MN5
│   │   ├── annotations/         # 19 tablas físicas annotation_<stage_id> y servicio de consulta paginada
│   │   └── artifacts/           # Almacenamiento privado con verificación SHA-256/O_NOFOLLOW y export spreadsheet
│   └── infrastructure/
│       └── hpc/                 # Frontera HPC desacoplada del dominio HTTP
│           ├── base.py          # Contratos HPCClient y tipos de estado/resultado remoto
│           ├── factory.py       # Selección explícita de driver sin fallback implícito
│           ├── disabled.py      # Driver por defecto (falla auditable si no hay ejecutor habilitado)
│           ├── offline.py       # Driver controlado para pruebas locales sin red
│           ├── ssh.py           # Ejecución Slurm por SSH + verificación strict known_hosts
│           ├── native.py        # Ejecución Slurm/GPFS local en MareNostrum con O_NOFOLLOW
│           ├── transfer.py      # Entrega atómica/aislada de inputs (uploads/platform-run-<run_id>)
│           ├── archive.py       # Empaquetado determinista TAR/ZIP acotado en bytes y entradas
│           └── readonly.py      # ReadOnlyMN5Inspector (SFTP/native/mock, sin shell ni escritura)
├── alembic/                     # 17 migraciones versionadas (0001_initial .. 0017_contacts_long_gzip_media_type)
└── tests/                       # Suite pytest (unidad, integración, concurrencia PostgreSQL y reinicio de worker)
```

### Subsistema `features/runs/`

Al ser el núcleo de orquestación, sus responsabilidades están divididas por módulo:

| Módulo | Responsabilidad |
| --- | --- |
| `models.py`, `schemas.py`, `router.py` | Entidades SQLAlchemy, contratos Pydantic y endpoints REST + stream SSE (`/runs/{id}/events`). |
| `service.py`, `state.py` | Creación idempotente de corridas, control de slot único activo por usuario, transiciones de estado y cancelación. |
| `configuration.py`, `selection.py` | Validación de configuración científica (variantes, fuente estructural) y selección topológica de etapas. |
| `cache.py`, `manifest.py` | Cálculo de `cache_key` por etapa, reutilización de `StageResult` y validación de `result_manifest.json` + provenance. |
| `preflight.py` | Comprobación persistida de requisitos técnicos, accesiones y cachés antes de enviar un job Slurm. |
| `remote_executor.py` | Orquestación de corridas normales como un job Slurm unificado, polling, descarga e ingesta atómica. |
| `worker_service.py` | Bucle de reclamación transaccional (`SKIP LOCKED`), leases, heartbeats, recuperación tras reinicio y despacho al ejecutor o tracker. |
| `mn5_tracking.py` | Sincronización continua de corridas externas en MN5 (snapshots de `run_context.json` y publicación de resultados). |
| `mn5_import.py`, `mn5_campaign_import.py` | Importación idempotente y reconciliación de corridas históricas y campañas de variantes desde MN5. |
| `science_diff.py` | CLI de comparación exacta/tolerada entre tablas TSV de anotación preservando `NA ≠ 0`. |

---

## 4. Registro científico (DAG de 19 stages)

[`backend/app/features/stages/registry.py`](../backend/app/features/stages/registry.py) valida al importar el módulo que existen **19 etapas únicas** sin ciclos (algoritmo de Kahn): **18 etapas base** más **`clinvar` (`P21`, opcional)**, siendo también **`variant_ddg` (`P07`) opcional** cuando se evalúan sustituciones concretas.

```mermaid
flowchart TD
  P01["protein_identity (P01)"]

  P01 --> P21["clinvar (P21, opcional)"]
  P01 --> P16["variant_predictors (P16)"]
  P01 --> P14["pharmacogenomics (P14)"]
  P01 --> P18["sequence_frustration (P18, GPU)"]
  P01 --> P02["uniprot_features (P02)"]

  P02 --> P19["evolutionary_conservation (P19)"]
  P02 --> P15["functional_region_evidence (P15)"]
  P02 --> P13["experimental_variant_evidence (P13)"]
  P02 --> P03["membrane_topology (P03, GPU)"]

  P03 --> P04["structure_modeling (P04, GPU)"]
  P01 --> P17["conformational_ensemble (P17, GPU)"]
  P04 --> P17
  P17 --> P20["ensemble_frustration (P20)"]

  P04 --> P05["structural_regime (P05)"]
  P05 --> P06["protein_relaxation_energy (P06, Slurm)"]

  P06 --> P10["physicochemical_context (P10)"]
  P06 --> P08["structural_frustration (P08)"]
  P06 --> P12["structural_contacts (P12, Slurm)"]
  P01 --> P07["variant_ddg (P07, opcional, Slurm)"]
  P03 --> P07
  P06 --> P07
```

---

## 5. Flujos de ejecución y seguimiento

### 5.1 Corrida iniciada por usuario

```mermaid
sequenceDiagram
  actor U as Usuario (Browser)
  participant API as FastAPI (app.main)
  participant DB as PostgreSQL
  participant W as worker-vpn-executor / worker-mn5
  participant MN5 as MareNostrum 5 (Slurm/GPFS)

  U->>API: POST /api/v1/proteins (FASTA)
  API->>DB: Deduplica por sequence_sha256 y vincula proyecto
  U->>API: POST /api/v1/uploads (opcional: FASTA/PDB/mmCIF)
  U->>API: POST /api/v1/runs (configuración + upload_ids)
  API->>DB: Reserva active_run_slot (máx. 1 run activa/usuario) y crea Run + RunStage[]
  API-->>U: 201 Created (run_id)

  U->>API: GET /api/v1/runs/{id}/events (SSE con fallback a GET polling)

  loop Ciclo del worker (process_one)
    W->>DB: Reclama corrida/etapa con SKIP LOCKED + lease
    W->>W: Revisa caché (cache_key) -> reutiliza StageResult si válido
    W->>MN5: Preflight + transferencia de inputs a uploads/platform-run-<id>
    W->>MN5: sbatch --wrap (job Slurm único, sin .sbatch local)
    W->>DB: Persiste remote_job_id y estado queued/running
    W->>MN5: Polling squeue/sacct (errores de red/VPN son reintentables)
    MN5-->>W: DONE + result_manifest.json + provenance.json + outputs
    W->>W: Valida schema, tamaños, SHA-256, aa_position/aa_ref y límites
    W->>DB: Publicación transaccional: StageResult + Artifact + annotation_*
  end

  API-->>U: Eventos SSE con progreso parcial y resultados disponibles
  U->>API: GET /api/v1/runs/{id}/annotations & GET /api/v1/artifacts/{id}/content
```

### 5.2 Seguimiento de campañas externas MN5 e importación histórica

Además de corridas lanzadas desde la UI, la plataforma permite proyectar corridas ejecutadas directamente en MN5 hacia el mismo modelo durable:

- **Importación puntual / reconciliación (`app.manage`):**
  - `import-mn5`: importa una publicación histórica verificada desde snapshots locales hacia una cuenta propietaria.
  - `import-mn5-campaign`: inventaría y sincroniza campañas completas de variantes (`--apply`, `--base-lineages-only`, `--remote-run-id`).
- **Seguimiento vivo en segundo plano (perfil `vpn`):**
  - Las corridas importadas con registro en `external_run_tracking` son observadas exclusivamente por `worker-vpn-snapshots` (refresca estados desde `run_context.json`) y `worker-vpn` (ingesta y publica artefactos verificados), sin que `worker-vpn-executor` reenvíe jobs Slurm duplicados.

---

## 6. Modelo de datos (PostgreSQL + Alembic)

El esquema evolucionó a través de 17 migraciones (`0001_initial.py` a `0017_contacts_long_gzip_media_type.py`) y se organiza en cuatro bloques:

```mermaid
erDiagram
  users ||--o{ refresh_tokens : "emite"
  users ||--o{ auth_tokens : "verificación/reset"
  users ||--o{ audit_events : "audita"
  users ||--o| active_run_slots : "máx. 1 run activa"
  users ||--o{ runs : "lanza"

  proteins ||--o{ protein_project_access : "alcance por proyecto"
  proteins ||--o{ protein_identifiers : "aliases UniProt/FASTA"
  proteins ||--o{ runs : "analiza"

  runs ||--|| run_configurations : "parámetros y selección"
  runs ||--o| run_preparations : "preflight"
  runs ||--o| external_run_tracking : "seguimiento MN5"
  runs ||--o{ run_stages : "19 etapas del DAG"
  runs ||--o{ artifacts : "exportaciones de corrida"

  stage_results ||--o{ run_stages : "satisface (reusable por cache_key)"
  stage_results ||--o{ artifacts : "artefactos del stage"
  stage_results ||--o{ annotation_stage_tables : "filas 1..N (19 tablas físicas)"
```

Invariantes garantizadas en base de datos:
- **Identidad compartida sin fugas:** `proteins` se deduplica por `sequence_sha256`, mientras la visibilidad privada por proyecto se controla mediante `protein_project_access` y la propiedad de cada corrida/upload/artefacto.
- **Concurrencia controlada:** `active_run_slots` impone como máximo una corrida no terminal por usuario; `run_idempotency_keys` evita duplicados en reintentos HTTP; `uq_runs_owner_project_remote_job` garantiza idempotencia en importaciones MN5.
- **Integridad de artefactos:** cada fila en `artifacts` pertenece exactamente a un `run_id` o a un `stage_result_id` (migración `0013`), registra tamaño, MIME y `sha256`, y al descargarse se verifica y transmite el mismo descriptor de archivo (con `O_NOFOLLOW` en Linux).
- **Tablas de anotación por etapa:** [`annotations/models.py`](../backend/app/features/annotations/models.py) define una tabla física `annotation_<stage_id>` por cada una de las 19 etapas en lugar de un modelo EAV genérico, permitiendo validación independiente por contrato.

---

## 7. Arquitectura del frontend (`frontend/`)

El frontend usa **Astro 7** en modo servidor (`@astrojs/node`) con islas interactivas de **Preact 10** (`@astrojs/preact`) y visor molecular **Mol* 5.12** (`molstar`), compilado y tipado con TypeScript (`astro check`).

```text
frontend/src/
├── pages/                       # Rutas Astro finas (montan layout + AuthGate + isla Preact)
│   ├── index.astro              # Onboarding: registro de secuencia, uploads y lanzamiento de corrida
│   ├── auth/                    # 11 rutas de cuenta y administración de roles
│   └── proteins/
│       ├── index.astro          # Catálogo privado de proteínas con preview 3D
│       └── [id]/                # 12 vistas de seguimiento y análisis científico
├── layouts/                     # BaseLayout, AppLayout (sidebar + sesión), AuthLayout
├── features/
│   ├── auth/                    # Vistas de login, registro, verificación, reset y admin de usuarios
│   ├── proteins/                # Catálogo, previews estructurales en caché y presentación
│   ├── runs/                    # OnboardingFlow, PipelineProgress (SSE + fallback), capacidades y layout DAG
│   ├── stages/                  # InformationView (tabla consolidada de anotaciones y artefactos)
│   ├── annotations/             # Vistas científicas + módulos puros *-presentation.js + tests unitarios
│   └── artifacts/               # Descarga autenticada con Bearer token (AuthenticatedArtifactLink)
└── shared/
    ├── api/client.ts            # Cliente tipado único hacia FastAPI + caché de promesas en vuelo
    ├── auth/session.ts          # Gestión de sesión Bearer en sessionStorage y refresh automático
    ├── components/              # AuthGate, Sidebar, SessionNavigation, StatePanel, PackIcon/StageIcon
    ├── lib/                     # Presentación de errores sanitizados y transiciones
    └── types/domain.d.ts        # Tipos de dominio compartidos
```

### Separación lógica / UI y pruebas

La lógica de transformación científica, colores, layout del DAG, mapeo de coordenadas, reproducción de trayectorias BioEmu y estados de cámara vive en módulos JS/TS puros (`*-presentation.js`, `camera-snapshot.js`, `pipeline-layout.js`, etc.) cubiertos por **38 suites unitarias** ejecutadas directamente con `node --experimental-strip-types --test` (`corepack pnpm test`), sin necesidad de levantar navegador ni backend.

### Vistas de análisis por proteína (`/proteins/[id]/*`)

| Ruta | Propósito |
| --- | --- |
| `progress` | Seguimiento del DAG de etapas vía SSE autenticado con fallback automático a polling y cancelación. |
| `info` | Tabla consolidada de anotaciones por residuo y descargas autenticadas de artefactos publicados. |
| `viewer` | Visor molecular 3D Mol* sincronizado con la secuencia canónica (solo usa estructuras reales publicadas o subidas). |
| `topology` | Análisis de topología de membrana (UniProt + TMbed) sincronizado con estructura 3D. |
| `conservation` | Conservación evolutiva (`rate4site` / ConSurf) por residuo y sobre estructura. |
| `frustration` | Frustración estructural, por secuencia y del ensamble (WT y comparación con variantes). |
| `contacts` / `arpeggio` | Contactos estructurales e interacciones atómicas de Arpeggio con overlays 3D. |
| `bioemu` | Exploración del ensamble conformacional BioEmu (conformeros, metadatos y reproducción cuando existe XTC válido). |
| `variant-ddg` | Evaluación de variantes ΔΔG (Rosetta en REU, réplicas y comparación estructural). |
| `comparison` | Comparación estructural WT vs. variante con alineación, mallas y cámara sincronizada. |
| `scientific-evidence` | Evidencia clínica, funcional y experimental integrada (ClinVar, predictores missense, farmacogenómica, MaveDB, UniProt). |

---

## 8. Seguridad, operación y documentos relacionados

- **Operación, healthchecks, permisos de volúmenes y backup/restore:** [Runbook de operaciones](operations-runbook.md)
- **Activos, fronteras de confianza y registro de amenazas T-01..T-10:** [Modelo de amenazas de seguridad](security-threat-model.md)
- **Conectividad y estado observado en MareNostrum 5:** [Estado actual de MN5](mn5-current-state.md)
- **Inventario de los stages en el repositorio remoto de MN5:** [Inventario de stages en MN5](mn5-stage-code-inventory.md)
- **Registro de importación histórica y contratos proyectados:** [Importación histórica MN5](mn5-historical-import.md)
