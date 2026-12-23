# Innova Reader MCP (`v1.3.0`)

Servidor MCP (`stdio`) de **solo lectura** para explorar, diagnosticar y consultar la réplica histórica de Innova (`historico_magallanes`) sin abrir el cliente de escritorio ni exponer SQL arbitrario.

## Novedades v1.3.0

- **CLI con versión y descubrimiento de parámetros (`QW1`):** `--version` global imprime la versión del paquete sin importar `mcp`; `--describe` expone por herramienta `properties` y `required` (esquema leído de `server.py` vía AST con biblioteca estándar); `call <tool> --help` muestra nombre, descripción y parámetros con los obligatorios.
- **Instrucciones MCP compactas (`QW2`):** `INSTRUCTIONS` del servidor recortadas bajo presupuesto estático de bytes conservando contrato de seguridad, variables opt-in y referencias a skills; `tests/test_instructions.py` fija el límite y las frases obligatorias.
- **Auditoría opt-in redactada (`QW3`):** `INNOVA_AUDIT_LOG=1` escribe en `stderr` una línea JSON compacta por resultado de herramienta (`event`, `tool`, `ok`) sin argumentos, SQL, rutas, valores de entorno ni texto de excepción; fail-open y nunca altera la respuesta.
- **Integridad y poda del Knowledge Graph (`QW4`):** el manifiesto `current.json` valida `schema_version` y `source_hash` contra `kg_snapshots` antes de leer (fail-closed con errores redactados); `publish_generation` poda generaciones obsoletas `innova_graph-<version>-<16hex>.sqlite` y sus sidecars conservando la vigente, las referenciadas por otros manifests del directorio y cualquier generación referenciada directamente por `INNOVA_GRAPH_DB`; las publicaciones concurrentes se serializan con un lock en el directorio.

## Novedades v1.2.0

- **Anotaciones MCP (`I1`):** las 33 herramientas declaran `ToolAnnotations` (`readOnlyHint`, `idempotentHint`, `openWorldHint`) y las fallas devuelven `isError=true` preservando el payload estructurado.
- **Obsolescencia de playbook (`I2`):** `verified_source_hash` se compara contra el `source_hash` activo del Knowledge Graph, con alternativa de solo lectura para snapshots legados.
- **Escrituras serializadas de `IncidentMemory` (`I3`):** transacciones `BEGIN IMMEDIATE`, `busy_timeout=5000` y trigger `no_replace` para evitar reemplazos silenciosos.
- **Endurecimiento de consultas y validación (`I4`–`I11`):** ventana acotada por `id` agrupado en `scale_events`, `obj_contains` con escape de `LIKE` y lookahead `scan_limit + 1`, cierre explícito de conexiones ODBC, etiquetas seguras de dispositivo/aplicación y rollups acotados, ascendencia de menú en `report_pivot_inspect`, escaneo de identificadores SQL con comillas dobles y rechazo de XML con DTD/ENTITY.
- **CLI independiente `argparse`:** punto de entrada definido en `pyproject.toml` y ejecutable con `python -B -m innova_reader.cli`. En Windows corporativo con AppLocker/WDAC que bloquea shims sin firma como `Scripts\innova.exe`, invocar `python -B -m innova_reader.cli` funciona desde cualquier directorio tras `pip install -e .`.

## Novedades v1.1.0

- **Knowledge Graph esquema `1.2.0`:** nuevos `kg_report_fields` y su índice `kg_report_fields_fts` sobre columnas de salida/select sanitizadas, campos PivotGrid, campos de layout (`layout_field`) y filtros de reporte. La tokenización FTS5 reconoce cortes CamelCase (por ejemplo, `piezas planta` encuentra `PiezasPlanta`). Lectura retrocompatible con snapshots `1.0.0` y `1.1.0`.
- **Columnas de descubrimiento:** `report_analyze` y `cosecha_definition` exponen `output_columns` y `approved_output_columns` sanitizadas solo cuando el digest SHA-256 coincide con las definiciones fijadas; nunca ante deriva y nunca con SQL crudo.
- **Hash SQL unificado:** `sql_sha256` compartido entre `report_engine`, `cosecha`, `pivot_diagnostics`, `packing` y `kg_build`; el escaneo de palabras clave de escritura respeta identificadores SQL delimitados por corchetes.
- **Playbook operativo persistente:** `playbook_search` (solo últimas revisiones confirmadas por humanos, con evaluación de obsolescencia frente a `INNOVA_GRAPH_DB`) y `playbook_record` (requiere `INNOVA_PLAYBOOK_DB` y `INNOVA_PLAYBOOK_WRITE`; `confirmed`/`rejected` exigen `decided_by=human`, un agente solo puede registrar `pending`).
- **Turnos y perfiles diarios:** nueva herramienta `shift_schedule` (requiere `INNOVA_SHIFTS=1`) con lecturas acotadas de `dbo.proc_shifts`, `dbo.proc_dayprofiles`, `dbo.proc_dayprofilel` y `dbo.proc_sections`; deriva ventanas contiguas de 24 h con cruce de medianoche y perfiles de sección por día de la semana.
- **Conteo de herramientas MCP:** 30 → 33.

## Arquitectura general

```mermaid
flowchart TD
    A["Agente LLM / Cliente MCP"] <-->|"JSON-RPC sobre stdio"| S["innova-reader (33 herramientas)"]
    S --> D["Dominio puro: validacion, hashes SHA-256, politicas y redaccion"]
    D -->|"--demo"| M["Datos sinteticos en memoria"]
    D -->|"SQL Server Read-Only"| SQL[("historico_magallanes (queries fijas + NOLOCK)")]
    D -->|"INNOVA_GRAPH_DB"| KG[("Knowledge Graph SQLite 1.2.0 (FTS5 + GAC + campos)")]
    D -->|"INNOVA_INCIDENT_MEMORY_DB"| MEM[("Incident Memory SQLite S9 (append-only)")]
```

- **Sin servidor HTTP ni automatización de interfaz:** toda comunicación ocurre por JSON-RPC sobre `stdio`.
- **Sin SQL libre:** cada consulta a SQL Server está acotada, parametrizada y sujeta a límites estrictos de filas, bytes y tiempo de espera.
- **Sin respaldo silencioso a `--demo`:** cuando falta una variable opt-in o la conexión histórica, la herramienta responde `source_unavailable` o `catalog_unavailable` sin devolver datos sintéticos.

## Inicio rápido en Windows

Desde la raíz del repositorio (Python 3.11+):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -B -m innova_reader --demo
```

Para conectarlo desde un cliente MCP, use el ejecutable `.venv\Scripts\python.exe` con los argumentos `["-B", "-m", "innova_reader"]` (o agregue `"--demo"` para pruebas sin base de datos).

### CLI independiente (`innova`)

El paquete incluye `pyproject.toml` con el punto de entrada `innova` (también ejecutable con `python -B -m innova_reader.cli`) sin dependencias adicionales (`argparse` estándar). En Windows corporativo con AppLocker/WDAC que bloquea shims sin firma como `Scripts\innova.exe`, `python -B -m innova_reader.cli` funciona desde cualquier directorio tras `pip install -e .`:

```powershell
# Diagnóstico local de variables y stores (no abre SQL ni importa MCP)
python -B -m innova_reader.cli --demo doctor

# Catálogo de herramientas y anotaciones MCP (por herramienta: properties y required)
python -B -m innova_reader.cli --describe

# Versión del paquete y parámetros de una herramienta
python -B -m innova_reader.cli --version
python -B -m innova_reader.cli call menu_search --help

# Invocar cualquier herramienta en modo --demo con salida json/jsonl/table/csv
python -B -m innova_reader.cli --demo --format table call menu_search --arg query=Impresoras
```

Códigos de salida: `0` éxito, `1` ausencia de dominio/error de fuente, `2` argumentos inválidos, `3` compuerta de política bloqueada (`demo_read_only`, `catalog_unavailable`, etc.), `4` error interno redactado.

## Herramientas disponibles (33)

| Familia | Herramientas | Función principal |
| :--- | :--- | :--- |
| **Menú y reportes** | `menu_list`, `menu_search`, `form_lookup`, `report_analyze`, `report_pivot_inspect`, `cosecha_definition` | Navega el árbol de menús, detecta `guiitem` compartidos antes de editar, analiza SQL embebido (SHA-256, tablas, filtros, `output_columns` y `approved_output_columns` sin revelar SQL) e inspecciona `GridColumns` y `ScriptSetup` de PivotGrid. |
| **Ejecución controlada** | `report_run`, `cosecha_run`, `lot_cross_report` | Ejecuta únicamente variantes aprobadas por registro con cuatro compuertas de seguridad (opt-in independiente, integridad SHA-256, predicados acotados y contención `fetchmany`/timeout/bytes). |
| **Producto y maestros** | `product_360`, `material_lookup`, `order_lookup`, `lot_lookup` | Ficha 360 de producto (material, BOM, packaging, parámetros por cliente `proc_materialc`, especificaciones de contenido `proc_contentspecs` y metadatos de etiquetas `proc_layouts`), órdenes y lotes. |
| **Esquema SQL** | `sql_tables`, `sql_columns`, `sql_count` | Metadatos paginados de tablas, columnas y conteos aproximados desde `sys.partitions`. |
| **Observabilidad e incidentes** | `innova_log_errors`, `integration_errors`, `device_alarm_errors`, `sap_packing_incidents`, `scale_incident_search`, `scale_incident_context`, `device_inventory`, `device_status` | Diagnóstico acotado de errores de WinUI/scripts (`base_log`), Web Services e importaciones (`itgr_*`), alarmas y fallas de dispositivos, rechazos SAP Packing e incidentes de balanzas con búsqueda binaria por PK (`id`). |
| **Knowledge Graph (`1.2.0`)** | `innova_graph_status`, `innova_graph_search`, `innova_graph_neighbors`, `innova_graph_impact` | Índice estructural local en SQLite + FTS5 (menús, reportes, campos de reportes en `kg_report_fields`, tablas, scripts, layouts, integraciones, graders y enlaces estáticos de formularios WinForms del GAC) con análisis de impacto acotado y `traversal_degree`. |
| **Memoria de incidentes (S9)** | `incident_memory_search`, `incident_memory_record` | Registro local SQLite append-only de precedentes confirmados por humanos mediante códigos estructurados y referencias `kg:<node_id>`. |
| **Playbook operativo** | `playbook_search`, `playbook_record` | Rutas operativas locales en SQLite append-only con revisiones y decisiones humanas; son pistas locales que no prueban el estado de Innova ni autorizan ejecución SQL. `playbook_search` evalúa obsolescencia contra el snapshot del Knowledge Graph cuando está disponible. |
| **Turnos y perfiles diarios** | `shift_schedule` | Lectura histórica acotada de turnos, perfiles diarios y secciones con ventanas horarias derivadas y perfiles por día de la semana; requiere verificación en Innova en vivo. |

## Variables de entorno y controles de activación

| Variable | Propósito |
| :--- | :--- |
| `INNOVA_SERVER`, `INNOVA_DATABASE`, `INNOVA_ODBC_DRIVER` | Conexión Windows integrada de solo lectura (`ApplicationIntent=ReadOnly`). |
| `INNOVA_GRAPH_DB` | Ruta absoluta al archivo `.sqlite` o manifiesto `current.json` del Knowledge Graph (lectura `?mode=ro&immutable=1`). |
| `INNOVA_GRAPH_BUILD=1` | Habilita la construcción offline del Knowledge Graph desde CLI. |
| `INNOVA_INCIDENT_MEMORY_DB`, `INNOVA_INCIDENT_MEMORY_WRITE=1` | Ruta del archivo SQLite de memoria de incidentes y permiso explícito para anexar revisiones. |
| `INNOVA_PLAYBOOK_DB`, `INNOVA_PLAYBOOK_WRITE=1` | Ruta del archivo SQLite del playbook operativo append-only y permiso explícito para anexar revisiones; `playbook_record` exige `decided_by=human` para confirmar o rechazar rutas. |
| `INNOVA_REPORT_RUN=1` | Habilita `report_run` para variantes aprobadas en registro (independiente de `cosecha_run`). |
| `INNOVA_COSECHA_RUN=1`, `INNOVA_COSECHA_REVEAL_SQL=1` | Habilita `cosecha_run`/`lot_cross_report` y revelación explícita de SQL en `cosecha_definition`. |
| `INNOVA_REPORT_REVEAL_SOURCE=1` | Permite revelar SQL y scripts IronPython bajo solicitud explícita en `report_pivot_inspect`. |
| `INNOVA_SYSTEM_LOGS=1`, `INNOVA_INTEGRATION_LOGS=1`, `INNOVA_ALARM_LOGS=1` | Habilita `innova_log_errors`, `integration_errors` y `device_alarm_errors`. |
| `INNOVA_SAP_PACKING=1`, `INNOVA_SCALE_LOGS=1`, `INNOVA_DEVICES=1`, `INNOVA_DEVICE_ADDRESSES=1` | Habilita diagnóstico SAP Packing, logs de balanzas, inventario/estado de dispositivos y exposición validada de IPv4. |
| `INNOVA_SHIFTS=1` | Habilita la lectura histórica acotada de turnos, perfiles diarios y secciones en `shift_schedule`. |
| `INNOVA_AUDIT_LOG=1` | Opt-in: escribe en `stderr` una línea JSON compacta y redactada por resultado de herramienta (`event`, `tool`, `ok`), sin argumentos, SQL, rutas, valores de entorno ni texto de excepción. Desactivado por defecto; nunca modifica la respuesta ni falla el resultado. |

## Construcción offline del Knowledge Graph (`1.2.0`)

```powershell
$env:INNOVA_GRAPH_BUILD = "1"
.\.venv\Scripts\python.exe -B -m innova_reader.kg_build `
  --out-dir "$env:USERPROFILE\.innova-mcp\graph" `
  --pillars all `
  --winforms-gac-version 5.9.4.0
```

- Genera un archivo `.sqlite` inmutable (`journal_mode=DELETE`) y actualiza `current.json` de forma atómica tras validar `PRAGMA quick_check`.
- El parámetro `--winforms-gac-version` extrae metadatos PE/CLI e IL en Python puro desde las rutas confiables del GAC de Windows sin cargar el CLR ni ejecutar binarios de Innova.
- Mantiene compatibilidad de lectura con snapshots `1.0.0`, `1.1.0` y `1.2.0`, indexa campos sanitizados de reportes (`sql_select`, `pivot_grid`, `layout_field`, `report_filter`) y suprime antes de publicar tablas sensibles como `dbo.base_employees` y `dbo.base_groupmembers`.

## Límites de seguridad y privacidad

- **Redacción estricta:** nunca se exponen credenciales, `xmldata`/`layoutdata` crudos, payloads SOAP, stack traces sin filtrar, usuarios ni direcciones de contacto/PII de empresas o empleados.
- **Contención de consultas:** lecturas acotadas con `fetchmany(max_rows + 1)` (sin `fetchall()`), timeouts explícitos por consulta, validación cruda de `cursor.description` incluso con 0 filas y presupuesto máximo de bytes UTF-8 por respuesta MCP.
- **Descubrimiento ≠ ejecución:** el Knowledge Graph y `report_analyze` solo describen estructura e impacto; nunca autorizan ejecución SQL automática.

## Verificación offline

```powershell
python -B -m pytest -q -p no:cacheprovider
git diff --check
```
