# Runbook de operaciones

**Estado:** Verificado contra el stack actual  
**Audiencia:** Operación, despliegue y soporte

Este runbook cubre la operación local de la aplicación y el traspaso (*hand-off*) hacia un operador autorizado de BSC/MN5. No convierte a Docker Compose en un despliegue productivo de Slurm ni trata un adaptador offline como evidencia científica. Para la topología de servicios y componentes, ver [Arquitectura](architecture.md).

---

## Salud, correlación y métricas

Checks de *liveness*, disponibilidad de PostgreSQL y métricas Prometheus:

```bash
curl --fail-with-body http://localhost:8742/api/v1/health
curl --fail-with-body http://localhost:8742/api/v1/health/db
curl --fail-with-body http://localhost:8742/api/v1/metrics
```

El worker emite registros JSON `worker_event` con `run_id`, `stage_id` y, cuando existe una etapa remota, `job_id`. El texto de error se omite deliberadamente de esos eventos de correlación; los campos persistidos de la etapa conservan `error_code` y `error_message` sanitizados.

El endpoint `/api/v1/metrics` expone contadores de proceso y *gauges* agregados desde PostgreSQL (estado de runs, stage/estado, slots activos y disponibilidad de base de datos) usando únicamente etiquetas acotadas de estado/stage, nunca identificadores de corrida ni de job.

Una caída de VPN o SFTP es un evento de indisponibilidad remota: no se convierte en un fallo científico de Slurm ni dispara un reenvío automático. El siguiente poll del worker reconcilia el job aceptado en cuanto vuelve la conectividad. Los errores de transporte al consultar o ingerir dejan la etapa reintentable sin generar `remote_result_invalid` ni un `StageResult`; en cambio, un marcador `DONE`, manifest, provenance, hash, tamaño o tabla de anotación inválidos sí se registran como error determinista de validación.

### Integración con Prometheus y alertas

El archivo opcional [`infra/monitoring/prometheus-rules.yml`](../infra/monitoring/prometheus-rules.yml) consume los nombres estables de métricas de `/api/v1/metrics` y cubre caída del target de scrape, pérdida de visibilidad respaldada en PostgreSQL y acumulación sostenida de etapas en estado `ready`. No contiene credenciales, rutas de filesystem ni identificadores de usuario o corrida.

Ejemplo de configuración de scrape en un Prometheus aprobado:

```yaml
scrape_configs:
  - job_name: residue-annotation-backend
    metrics_path: /api/v1/metrics
    static_configs:
      - targets: ["backend:8742"]
rule_files:
  - /etc/prometheus/rules/prometheus-rules.yml
```

El repositorio no levanta Prometheus ni Alertmanager dentro de [`compose.yml`](../compose.yml): su host, retención y política de notificación requieren una decisión de despliegue aprobada.

### Artefactos de resultados remotos

El pipeline de MN5 puede publicar archivos regulares o directorios:

- **Archivo regular:** solo se transfiere cuando tamaño y SHA-256 coinciden con el manifest. El adaptador nativo lo abre de forma relativa a descriptor con `O_NOFOLLOW` y compara metadatos antes y después de leer.
- **Directorio:** se recorre mediante el adaptador confinado SFTP/native (el nativo usa `O_NOFOLLOW` relativo a descriptor; SFTP valida metadatos estables y falla cerrado si el árbol cambia durante el recorrido). Ambos rechazan symlinks y archivos especiales, crean un archivo determinista y aplican los límites configurados antes de publicar:

```text
HPC_MAX_RESULT_BYTES       bytes máximos por resultado/archivo descargado
HPC_MAX_ARTIFACT_ENTRIES   máximo de archivos y directorios por archivo empaquetado
```

El límite por defecto es `10000` entradas. Los artefactos de directorio no tienen hash de archivo en el contrato remoto `stage-result-v1`, por lo que el backend registra un hash del paquete local (`application/zip` para `variant_dir`; `application/x-tar` para el resto de directorios). Las rutas externas de anotación se rechazan mientras MN5 no provea el mismo registro de integridad vinculante; el árbol remoto debe permanecer inmutable tras `DONE`.

---

## Backup y restore

[`scripts/backup_restore.py`](../scripts/backup_restore.py) crea un dump en formato custom de PostgreSQL y un inventario de artefactos. Para generar un paquete autocontenido de respaldo/simulacro, incluí explícitamente `--copy-artifacts`:

```bash
DATABASE_URL=postgresql+psycopg://... \
  python3 scripts/backup_restore.py backup \
  --artifact-root /ruta/a/artifacts \
  --output /ruta/a/nuevo/backup-bundle \
  --copy-artifacts

python3 scripts/backup_restore.py verify --bundle /ruta/a/nuevo/backup-bundle
```

`DATABASE_URL` se lee solo del entorno y nunca se imprime ni se escribe en el manifest. El bundle guarda hashes y nombres relativos de artefactos, nunca rutas GPFS.

Al servir descargas de artefactos y uploads, la API verifica tamaño y SHA-256 antes de abrir el stream HTTP y transmite ese mismo descriptor abierto (con `O_NOFOLLOW` en Linux para el componente final), evitando sustituciones de ruta entre validación y envío.

Restaurá únicamente sobre una base PostgreSQL aislada y un directorio de artefactos vacío seleccionados por el operador:

```bash
DATABASE_URL=postgresql+psycopg://... \
  python3 scripts/backup_restore.py restore \
  --bundle /ruta/a/nuevo/backup-bundle \
  --artifact-root /ruta/a/directorio-vacio \
  --confirm RESTORE
```

La confirmación explícita es obligatoria porque `pg_restore --clean --if-exists` modifica la base destino. En producción exige ventana de mantenimiento aprobada, detención de escrituras y verificación posterior de salud y lectura antes de restaurar tráfico.

### Migración única de permisos del volumen `residue-artifacts` (worker no-root)

Los workers actuales corren con el UID/GID configurado (`HPC_WORKER_UID:HPC_APP_GID`) y comparten el grupo `app` (`999`) con el backend. Si un volumen nombrado fue creado por una versión anterior donde el worker corría como `root`, ejecutá esta migración una sola vez (solo ajusta dueño y permisos de grupo, no borra ni reescribe contenidos):

1. Detené envíos nuevos y tomá/verificá un backup con el comando anterior.
2. Ejecutá el contenedor temporal de mantenimiento desde la raíz del repo (`CHOWN`/`FOWNER` solo existen durante esta orden; el worker normal mantiene `cap_drop: ALL`):

```bash
docker compose --profile vpn run --rm --no-deps \
  --user 0:0 --cap-add CHOWN --cap-add FOWNER \
  --entrypoint sh worker-vpn -c '
    find /app/data/artifacts -xdev -exec chown --no-dereference 999:999 {} +
    find /app/data/artifacts -xdev -type d -exec chmod g+rwx {} +
    find /app/data/artifacts -xdev -type f -exec chmod g+rw {} +
    chmod 2770 /app/data/artifacts
  '
```

En un volumen nuevo la imagen inicializa `/app/data/artifacts` con `999:999` y modo `2770` (setgid), por lo que esta migración no es necesaria. Si los archivos de secretos en el host pertenecen a otro UID, ajustá `HPC_WORKER_UID` a ese propietario sin relajar el modo `0600`. En el perfil `mn5`, conservá `HPC_NATIVE_GID` como grupo primario del clúster y verificá que `/app/data/artifacts` mantenga el bit setgid (`stat -c '%A %G %n' /app/data/artifacts`).

---

## Despliegue controlado y rollback

Antes de cada rollout registrá la revisión de código/imagen, corré los checks locales, validá la configuración de Compose y aplicá las migraciones como paso separado. El orden de arranque es `db → migrate → backend/worker → frontend`; cualquier fallo de migración debe detener el despliegue.

### Perfil `vpn` (estación de trabajo)

```bash
docker compose config --services
docker compose -f compose.yml config --quiet
docker compose up -d db
docker compose run --rm migrate
docker compose --profile vpn up -d backend worker-vpn-snapshots worker-vpn worker-vpn-executor frontend
curl --fail-with-body http://localhost:8742/api/v1/health/db
```

Desplegá juntos `worker-vpn-snapshots` (estados de etapa en vivo) y `worker-vpn` (publicación de artefactos externos en solo lectura) junto con `worker-vpn-executor` (corridas normales de usuario) para que descargas pesadas no bloqueen el avance de snapshots.

### Perfil `mn5` (host autorizado en MareNostrum)

```bash
COMPOSE_PROFILES=mn5 docker compose up -d db
COMPOSE_PROFILES=mn5 docker compose run --rm migrate
COMPOSE_PROFILES=mn5 docker compose up -d backend worker-mn5 frontend
```

El 2026-10-14 se verificó un smoke de arranque local con el perfil `vpn` (sin crear corridas ni enviar jobs Slurm): `vpn` reportó `healthy` (`Tunnel is up and running`), el worker quedó `running`, `/api/v1/health` y `/api/v1/health/db` devolvieron `{"status":"ok"}` y el frontend respondió HTTP 200. Esto valida el arranque y transporte locales, no un envío científico autorizado.

### Política de rollback

El rollback es una decisión operativa, no un downgrade ciego de base de datos:

1. Detené nuevos envíos y preservá el estado de corridas activas.
2. Evaluá si la versión modificó esquema PostgreSQL o contratos científicos.
3. Restaurá la última imagen compatible y aplicá un plan probado de recuperación de DB/artefactos; nunca borres corridas activas ni directorios remotos de resultados en un rollback rutinario.

---

## Traspaso operativo a MareNostrum 5

- La VPN se mantiene fuera de FastAPI. El inspector de solo lectura (`ReadOnlyMN5Inspector`) queda confinado a la raíz configurada del proyecto usando SFTP con `known_hosts` verificado: solo permite listar, consultar metadatos (`stat`) y leer previews acotados, nunca ejecutar shell ni mutar archivos.
- Las lecturas de preview aceptan únicamente extensiones científicas/texto permitidas (`.pdb`, `.cif`, `.mmcif`, `.tsv`, `.csv`, `.json`, `.fasta`, `.fa`, `.faa`, `.txt`, `.log`, `.md`) y rechazan dotfiles, nombres tipo secreto, binarios, symlinks, traversal o caracteres de control antes de abrir ningún archivo remoto.
- Los listados son no recursivos (`MN5_MAX_ENTRIES`) y los previews están acotados (`MN5_MAX_PREVIEW_BYTES`). El tracker de campaña usa un tope de 2 MiB por archivo pequeño verificado (`MN5_EXTERNAL_ARTIFACT_MAX_BYTES`) y procesa lotes acotados (`16` por defecto) para no bloquear los snapshots de progreso.
- En desarrollo sobre Windows/WSL2, validá que la ruta VPN del host sea alcanzable desde Docker/WSL2 antes de activar el perfil SSH; si la ruta no está disponible, reportá bloqueo de preflight sin inferir fallo científico ni copiar contraseñas personales en imágenes o CI.
