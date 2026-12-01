# Modelo de amenazas de seguridad

**Estado:** Borrador para revisión independiente. Describe las fronteras y controles de seguridad implementados en el repositorio; no constituye aprobación de producción, autorización institucional de BSC ni un informe de *pentesting*.

**Alcance:** el checkout local de `residue-annotation-platform`, los perfiles `vpn` y `mn5` de [`compose.yml`](../compose.yml), la API y workers del backend, PostgreSQL 16, el volumen de artefactos y la raíz del proyecto configurada en MareNostrum 5. Ver [Arquitectura](architecture.md) para el diagrama completo de componentes.

---

## Activos y fronteras de confianza

| Activo | Sensibilidad | Propietario / frontera autoritativa |
| --- | --- | --- |
| Contraseñas VPN y SSH, `known_hosts`, `AUTH_JWT_SECRET` y clave API de Resend | Crítica | Archivos secretos del host o gestor de secretos del despliegue; nunca en el repositorio ni en el navegador |
| Cuentas de usuario, hashes de contraseña, sesiones y tokens de un solo uso | Alta | PostgreSQL; nunca se persisten contraseñas ni tokens en texto plano |
| Archivos FASTA/PDB subidos y artefactos científicos publicados | Alta | Volumen privado `residue-artifacts` + verificaciones de propiedad en la API |
| Registros de corridas, etapas, leases, caché y auditoría | Alta | Transacciones PostgreSQL y autorización server-side |
| Archivos de proyecto en MN5 y jobs Slurm | Alta | Raíz GPFS configurada, frontera SSH/Slurm y política de BSC |
| Payloads del navegador y URLs públicas | Controlada | Esquemas Pydantic; sin rutas del filesystem, rutas GPFS ni credenciales |

Fronteras principales de confianza:

1. **Navegador → API:** el navegador aporta entradas de usuario y credenciales Bearer; la autorización, validación y resolución de rutas ocurren exclusivamente en el backend.
2. **API/Worker → almacenamiento local y PostgreSQL:** el código opera con entradas acotadas, claves privadas de artefactos y cambios de estado transaccionales.
3. **Contenedor `vpn` → workers SSH:** únicamente el contenedor `vpn` recibe `NET_ADMIN` (y `DAC_READ_SEARCH` para leer su secreto bind-mount); los workers comparten su namespace de red pero ejecutan como no-root con `cap_drop: ALL` y montan en modo solo lectura únicamente el material SSH requerido.
4. **Worker → MN5 (perfil `vpn`):** SSH/SFTP/Slurm operan bajo la raíz configurada. El inspector `ReadOnlyMN5Inspector` es una interfaz separada del ejecutor de jobs y no expone shell ni métodos de mutación.
5. **Worker nativo → MN5 (perfil `mn5`):** asume ejecución directa en un host autorizado de MN5 con Slurm/GPFS locales, sin VPN ni SSH.

---

## Registro de amenazas

| ID | Amenaza / caso de abuso | Controles actuales | Evidencia / estado | Riesgo residual o acción requerida |
| --- | --- | --- | --- | --- |
| `T-01` | Exposición de un secreto en Git, argumentos de proceso, logs, HTML o respuestas HTTP. | Archivos de secretos externos; verificación de permisos/symlinks; pinentry sin logs en `infra/mn5-vpn/`; sin montaje de `.env` en contenedores; errores sanitizados; [`scripts/secret_scan.py`](../scripts/secret_scan.py). | `secret_scan.py` y tests de argv de VPN pasan. **Verificado localmente.** | Revisar el gestor de secretos del entorno de despliegue final y confirmar la ejecución de CI en el repositorio remoto. |
| `T-02` | *Path traversal* o symlink escapa de la raíz local de artefactos o de la raíz MN5. | Validación estricta de claves de almacenamiento; confinamiento léxico; recorrido relativo a descriptor con `O_NOFOLLOW` en nativo; verificaciones SFTP `lstat` y estabilidad de metadatos por componente; inspector read-only acotado. | Tests locales adversariales pasan (raíces inválidas, symlinks, listados acotados y segmentos `..`). **Verificado localmente.** | SFTP no ofrece `openat` atómico; el árbol remoto debe permanecer inmutable tras `DONE` y cualquier cambio de metadatos falla cerrado. Confirmar esa garantía en el despliegue autorizado. |
| `T-03` | Usuario B lee, descarga, cancela o altera corridas, uploads o artefactos privados de usuario A, o accede a una proteína no vinculada. | Deduplicación de `proteins` por `sequence_sha256` con visibilidad controlada vía `protein_project_access`; acceso a corridas, uploads y artefactos bajo Bearer auth, checks de propietario/proyecto, modo fail-closed en producción y `audit_events`. | Tests HTTP y suite PostgreSQL 16 cubren proteínas compartidas, alcance por proyecto y propiedad. **Verificado localmente; pendiente revisión independiente.** | Repetir la matriz IDOR en staging aprobado y obtener firma de revisión. |
| `T-04` | Valores no confiables se inyectan como argumentos shell, opciones Slurm o rutas remotas. | `shlex.quote`, forma fija de comandos, validación de job IDs, raíz fija configurada, validación de componentes seguros y `sbatch --wrap` sin archivo `.sbatch` local. | Tests de clientes HPC e integración de ejecución remota pasan. **Verificado en código/tests; job real pendiente de aprobación.** | Ejecutar smoke mínimo autorizado en Slurm y revisar la configuración del despliegue. |
| `T-05` | Un worker obsoleto o job replayed revive una corrida cancelada, publica dos veces o libera el lease de otro worker. | Reclamación transaccional, `SKIP LOCKED`, lease/heartbeat, tokens de poll claim, bloqueos de estado terminal, namespaces de caché y limpieza en rollback. | Suites SQLite y PostgreSQL 16 de concurrencia pasan. **Verificado localmente.** | Validar con un job real en staging e inyección de fallos. |
| `T-06` | Una caída de VPN/SSH se reporta como fallo científico o provoca un reenvío inseguro. | El polling remoto trata indisponibilidad de transporte como reintentable; job IDs y marcadores permanecen persistidos; el healthcheck de `vpn` condiciona a los workers; el perfil `mn5` elimina VPN. | Smoke local de perfil `vpn` y tests de recuperación pasan. **Parcial.** | Probar caída controlada de VPN durante un job real autorizado. |
| `T-07` | Un resultado truncado, alterado o obsoleto se publica como éxito. | Marcador `DONE`, validación de schema del manifest, tamaño/SHA-256, provenance, validación canónica `(aa_position, aa_ref)`, descargas acotadas, escritura atómica y publicación transaccional; las descargas verifican y transmiten el mismo descriptor con `O_NOFOLLOW`. | Tests adversariales de manifest, provenance y caché pasan. **Verificado en frontera de publicación.** | Completar comparación contra baseline científico para todas las etapas publicadas. |
| `T-08` | Una dependencia o flujo de CI comprometido introduce un cambio inseguro. | Lockfiles fijados (`uv.lock`, `pnpm-lock.yaml`), Ruff, pytest, `pnpm test/check/build`, [`scripts/secret_scan.py`](../scripts/secret_scan.py) y [`scripts/validate_repo.py`](../scripts/validate_repo.py) conectados en [`.github/workflows/ci.yml`](../.github/workflows/ci.yml). | Checks locales pasan. **Parcial hasta confirmar CI en proveedor.** | Revisar ejecución de CI en proveedor y política de actualización de dependencias. |
| `T-09` | Uploads, anotaciones, corridas concurrentes o jobs remotos agotan recursos. | Límites de tamaño de secuencia/upload/resultado, rate limiting persistido, máximo una corrida activa por cuenta (`active_run_slots`), presupuestos CPU/GPU, límite de stages en vuelo y previews acotados. | Tests unitarios y de concurrencia PostgreSQL cubren los límites. **Parcial.** | Definir cuotas operativas aprobadas y ejecutar pruebas de carga/abuso en staging. |
| `T-10` | La ruta de inspección técnica se usa para mutar archivos o compartir credenciales. | `ReadOnlyMN5Inspector` solo expone `list`/`stat`/`read_preview`; `build_read_only_inspector` exige habilitación explícita sin fallback implícito; sin shell ni jobs; raíz autorizada exacta y rechazo de host keys desconocidas. | Inspección SFTP read-only verificada sin mutaciones. **Verificado para inspección.** | Confirmar permisos institucionales de BSC para automatización y completar la matriz independiente de inspección. |

---

## Decisiones de seguridad y fuera de alcance

- La VPN es un transporte operativo aislado, nunca una funcionalidad dentro de FastAPI. Ni la API ni los workers invocan `sudo`, crean interfaces PPP ni leen contraseñas de `sudo`.
- Los perfiles `vpn` y `mn5` son modos de despliegue separados y nunca deben activarse al mismo tiempo.
- Las credenciales de inspección read-only y las de ejecución de jobs son preocupaciones de configuración independientes: contar con acceso de inspección no autoriza enviar jobs ni transferir uploads.
- Este documento no certifica ejecución científica productiva en Slurm, SSO/email en producción, conectividad Windows/WSL2 ni pentesting externo.

---

## Aprobaciones requeridas antes de producción

1. Revisión independiente de seguridad sobre `T-01..T-10` y la matriz IDOR HTTP/Bearer.
2. Confirmación institucional de BSC/MN5 sobre cuenta, raíz GPFS, `known_hosts`, transferencia de uploads y automatización de Slurm.
3. Evidencia de ejecución en CI del proveedor para calidad, `secret_scan.py` y `validate_repo.py`.
4. Simulacros aprobados en staging para pérdida de VPN, reinicio de workers, rollback, backup/restore y agotamiento de recursos.
5. Evidencia científica de baseline y aceptación E2E para cada etapa publicada.
