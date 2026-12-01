# Residue Annotation Platform

Plataforma web para registrar secuencias de proteínas, orquestar o rastrear corridas del pipeline científico en MareNostrum 5 (MN5) y explorar anotaciones por residuo, estructuras 3D y artefactos verificados.

Combina un frontend **Astro 7 + Preact 10 + Mol\*** con un backend modular **FastAPI + SQLAlchemy + PostgreSQL 16** organizado por *vertical slices* y separado en servidor web, workers y CLI de administración.

> **Documentación completa:** consultá [Arquitectura](docs/architecture.md) para diagramas y detalles internos, y el [Índice de documentación](docs/README.md) para operación, seguridad e integración con MN5.

---

## Arquitectura en un vistazo

```mermaid
flowchart LR
  UI["Frontend Astro/Preact + Mol*\n(:4742)"] -->|REST / SSE| API["Backend FastAPI\n(:8742)"]
  API <--> DB[("PostgreSQL 16")]
  API <--> Store[("residue-artifacts")]
  Workers["Workers del backend\n(app.worker)"] <--> DB
  Workers <--> Store
  Workers -->|perfil vpn: VPN + SSH/SCP/SFTP\nperfil mn5: Slurm/GPFS local| MN5["MareNostrum 5\n(Slurm + GPFS)"]
```

- **Un backend modular, tres procesos:** [`app.main`](backend/app/main.py) (API HTTP/SSE), [`app.worker`](backend/app/worker.py) (orquestación DAG, caché, preflight, Slurm y tracking MN5) y [`app.manage`](backend/app/manage.py) (CLI administrativa).
- **Dos perfiles HPC excluyentes en [`compose.yml`](compose.yml):**
  - `vpn` (estación de trabajo): levanta el contenedor [`vpn`](infra/mn5-vpn/Dockerfile) (único con `NET_ADMIN`) y tres workers no-root (`worker-vpn-snapshots`, `worker-vpn`, `worker-vpn-executor`).
  - `mn5` (host autorizado dentro de MareNostrum): ejecuta `worker-mn5` directamente contra Slurm y GPFS locales sin VPN ni SSH.
- **Sin datos sintéticos:** no se versionan FASTA/PDB ficticios ni mocks de producto; la interfaz solo renderiza datos reales publicados por el backend.

---

## Estructura del repositorio

```text
residue-annotation-platform/
├── backend/
│   ├── app/
│   │   ├── main.py, worker.py, manage.py
│   │   ├── core/                     # configuración, DB, auth, seguridad y métricas
│   │   ├── features/                 # health, auth, proteins, uploads, stages, runs, annotations, artifacts
│   │   └── infrastructure/hpc/       # disabled, offline, ssh, native, transfer, archive y readonly SFTP/native
│   ├── alembic/                      # 17 migraciones versionadas de PostgreSQL
│   └── tests/                        # suite pytest (unidad, integración y concurrencia PostgreSQL)
├── frontend/
│   └── src/
│       ├── pages/                    # rutas Astro: onboarding, 11 rutas /auth/* y 12 vistas /proteins/[id]/*
│       ├── layouts/                  # BaseLayout, AppLayout y AuthLayout
│       ├── features/                 # auth, proteins, runs, stages, annotations, artifacts
│       └── shared/                   # cliente FastAPI tipado, sesión Bearer, iconos y componentes comunes
├── docs/                             # arquitectura, runbook, threat model e informes de MN5
├── infra/
│   ├── mn5-vpn/                      # cliente openfortivpn aislado + pinentry sin logs
│   └── monitoring/                   # reglas Prometheus opcionales para /api/v1/metrics
├── scripts/
│   ├── backup_restore.py             # backup/verificación/restore de PostgreSQL + artefactos
│   ├── secret_scan.py                # escaneo de secretos en archivos versionados
│   └── validate_repo.py              # validación de estructura, puertos, 19 stages y enlaces Markdown
├── compose.yml                       # stack base + perfiles vpn y mn5
└── .env.example                      # plantilla sin secretos
```

---

## Arranque rápido

### 1. Local offline con Docker (sin VPN ni MN5)

Requisitos: Docker Engine con Compose y puertos `4742` y `8742` libres.

```bash
cp .env.example .env
docker compose up --build
```

| Servicio | URL |
| --- | --- |
| Frontend | <http://localhost:4742> |
| OpenAPI (Swagger) | <http://localhost:8742/docs> |
| Health | <http://localhost:8742/api/v1/health> |
| Health de DB | <http://localhost:8742/api/v1/health/db> |
| Métricas Prometheus | <http://localhost:8742/api/v1/metrics> |

Comprobación rápida:

```bash
curl --fail-with-body http://localhost:8742/api/v1/health
# {"status":"ok"}
docker compose config --services
# db, migrate, backend, frontend
```

Usa `APP_ENV=development` y `HPC_EXECUTION_MODE=disabled` por defecto (`POSTGRES_PASSWORD=residue-dev` si no se define). Detené con `docker compose down` (evitá `-v` si querés conservar PostgreSQL y artefactos).

### 2. Perfil `vpn` (workstation hacia MareNostrum 5)

Configurá en `.env` únicamente las rutas en host de los secretos (permisos `0600`) y del `known_hosts` verificado. Nunca pongas contraseñas en `.env`, argumentos ni en Git:

```bash
COMPOSE_PROFILES=vpn \
HPC_EXECUTION_MODE=ssh \
HPC_VPN_HOST=gw.bsc.es \
HPC_VPN_PORT=443 \
HPC_VPN_USERNAME=<vpn-user> \
HPC_VPN_CONFIG_FILE=/ruta/local/openfortivpn.conf \
HPC_VPN_PASSWORD_FILE=/ruta/local/hpc_vpn_password \
HPC_SSH_HOST=glogin4.bsc.es \
HPC_SSH_USERNAME=<mn5-user> \
HPC_SSH_PASSWORD_FILE=/ruta/local/hpc_ssh_password \
HPC_KNOWN_HOSTS_FILE=/ruta/local/known_hosts \
docker compose up --build -d
```

- `vpn` es el único contenedor con `NET_ADMIN` (y `DAC_READ_SEARCH` para leer el secreto bind-mount).
- `worker-vpn-snapshots`, `worker-vpn` y `worker-vpn-executor` corren como usuario no-root (`HPC_WORKER_UID:HPC_APP_GID`) compartiendo solo el namespace de red de `vpn`.
- Si venís de una versión anterior donde el worker corría como `root`, ejecutá primero la migración única de permisos del volumen `residue-artifacts` documentada en [docs/operations-runbook.md](docs/operations-runbook.md).

### 3. Perfil `mn5` (ejecución directa en MareNostrum 5)

Para despliegue dentro de un host autorizado de MareNostrum con GPFS y Slurm locales (requiere una imagen previamente preparada con `sbatch`, `squeue`, `sacct` y `scancel`):

```bash
COMPOSE_PROFILES=mn5 \
HPC_NATIVE_WORKER_IMAGE=residue-annotation-platform-worker-native \
HPC_NATIVE_UID=<uid-cuenta-mn5> \
HPC_NATIVE_GID=<gid-cuenta-mn5> \
docker compose up --build -d
```

No activar `vpn` y `mn5` simultáneamente. Antes de cualquier `sbatch`, el worker ejecuta un preflight persistido; los requisitos externos solo se preparan mediante el comando de operador `HPC_PIPELINE_PREFETCH_COMMAND` (nunca desde el payload del usuario).

### 4. Desarrollo local sin Docker

Backend (Python 3.12 + `uv`):

```bash
cd backend
uv sync --extra dev
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8742
```

Frontend (Node `>=22.12.0` + `pnpm` vía Corepack):

```bash
cd frontend
corepack pnpm install
PUBLIC_API_BASE_URL=http://localhost:8742/api/v1 corepack pnpm dev --host 0.0.0.0 --port 4742
```

> `PUBLIC_API_BASE_URL` se consume en el navegador del host (`http://localhost:8742/api/v1`); no usar `http://backend:8742/...`.

---

## Superficie funcional y API

### Vistas principales del frontend

- `/` — Onboarding: registro de secuencia FASTA, carga de inputs (`fasta`/`structure`) y lanzamiento de corrida.
- `/proteins/` — Catálogo privado de proteínas con previsualización estructural.
- `/proteins/{id}/progress/?run={run_id}` — Seguimiento del DAG de 19 etapas (SSE autenticado con fallback a polling).
- `/proteins/{id}/{vista}/?run={run_id}` — Vistas de análisis sobre resultados publicados: `info`, `viewer` (Mol*), `topology`, `conservation`, `frustration`, `contacts`, `arpeggio`, `bioemu`, `variant-ddg`, `comparison` y `scientific-evidence`.
- `/auth/*` — Login, registro, verificación de correo, recuperación/cambio de contraseña, sesión y gestión de roles (`/auth/users/` para `admin`).

### Endpoints REST/SSE (`/api/v1`)

```text
# Salud y observabilidad
GET   /api/v1/health
GET   /api/v1/health/db
GET   /api/v1/metrics

# Autenticación y cuentas
POST  /api/v1/auth/register
POST  /api/v1/auth/login
POST  /api/v1/auth/refresh
POST  /api/v1/auth/logout
GET   /api/v1/auth/me
POST  /api/v1/auth/verify-email/request
POST  /api/v1/auth/verify-email
POST  /api/v1/auth/reset-password
POST  /api/v1/auth/reset-password/confirm
POST  /api/v1/auth/change-password
GET   /api/v1/auth/users                     # admin
PATCH /api/v1/auth/users/{user_id}/role      # admin

# Proteínas, uploads y catálogo de stages
POST  /api/v1/proteins
GET   /api/v1/proteins
GET   /api/v1/proteins/{protein_id}
POST  /api/v1/uploads
GET   /api/v1/uploads/{upload_id}
GET   /api/v1/uploads/{upload_id}/content
GET   /api/v1/stages

# Corridas, eventos SSE, anotaciones y artefactos
POST  /api/v1/runs
GET   /api/v1/runs
GET   /api/v1/runs/active
GET   /api/v1/runs/{run_id}
GET   /api/v1/runs/{run_id}/stages
GET   /api/v1/runs/{run_id}/events           # SSE
GET   /api/v1/runs/{run_id}/annotations
POST  /api/v1/runs/{run_id}/cancel
GET   /api/v1/artifacts/{artifact_id}
GET   /api/v1/artifacts/{artifact_id}/content
```

### CLI administrativa (`backend/app/manage.py`)

```bash
cd backend

# Promover la primera cuenta verificada a administrador (el registro siempre crea rol user)
uv run python -m app.manage bootstrap-admin --email admin@example.com

# Importar una corrida histórica verificada de MN5
uv run python -m app.manage import-mn5 --source-root /ruta/origen --direct-root /ruta/directa --email usuario@example.com

# Previsualizar o importar una campaña verificada de variantes de MN5 (añadir --apply para persistir)
uv run python -m app.manage import-mn5-campaign --email usuario@example.com --since 20261025
```

---

## Verificación y calidad

Todos estos checks corren offline (sin VPN, GPU, secretos ni acceso a MN5) y coinciden con [`.github/workflows/ci.yml`](.github/workflows/ci.yml):

| Área | Comandos |
| --- | --- |
| Backend | `cd backend && uv run ruff check app alembic tests && uv run ruff format --check app alembic tests && uv run pytest -q` |
| Concurrencia PostgreSQL (opcional) | `cd backend && POSTGRES_TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/db uv run pytest -q` |
| Frontend | `cd frontend && corepack pnpm test && corepack pnpm check && corepack pnpm build` |
| Seguridad e higiene del repo | `python3 scripts/secret_scan.py && python3 scripts/validate_repo.py` |
| Compose | `docker compose --env-file .env.example config --quiet` (y con `--profile vpn` / `--profile mn5`) |

Para comparar tablas de anotación TSV manteniendo `NA ≠ 0` y tolerancia numérica explícita:

```bash
cd backend
uv run python -m app.features.runs.science_diff \
  /ruta/baseline/annotations.tsv \
  /ruta/candidate/annotations.tsv \
  --absolute-tolerance 0.001
```

---

## Seguridad y límites vigentes

- **Auth y secretos:** Bearer JWT + refresh rotation con tokens hasheados en PostgreSQL y passwords con `scrypt`. En `APP_ENV=production` se exige `AUTH_JWT_SECRET` de al menos 32 caracteres, `CORS_ORIGINS` únicamente HTTPS y se deshabilita el fallback de headers de desarrollo. El correo transaccional usa Resend cuando `EMAIL_PROVIDER=resend`.
- **Frontera HPC:** `ReadOnlyMN5Inspector` (solo lectura, sin shell ni mutaciones) está separado de `HPCClient` (submit/status/cancel). Los uploads se aíslan bajo `uploads/platform-run-<run_id>` con `known_hosts` verificado.
- **Límites actuales:**
  - Los checks técnicos offline no sustituyen pruebas E2E autorizadas sobre Slurm/GPFS ni la validación científica completa de cada stage.
  - El visor molecular no infiere `aa_position` canónica desde numeración PDB; requiere el mapping publicado por el pipeline.
  - Las aprobaciones operacionales pendientes antes de producción (revisión independiente de IDOR/threat model, smoke autorizado en MN5, SSO/email en producción y drills de backup/restore) están detalladas en [docs/security-threat-model.md](docs/security-threat-model.md) y [docs/operations-runbook.md](docs/operations-runbook.md).
