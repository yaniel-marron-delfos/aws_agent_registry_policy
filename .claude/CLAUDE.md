# PoC — Gobernanza de Agentes IA con AWS AgentCore + LangGraph

## Objetivo del proyecto

Proof of Concept que demuestra la integración técnica entre LangGraph/LangChain y AWS Bedrock AgentCore,
enfocado en gobernanza de agentes: registro centralizado, control de acciones en tiempo real y persistencia de estado gestionada.

Los cuatro pilares que se demuestran:
1. **AgentCore Policy (Cedar)** — intercepta tool calls ANTES de ejecutarse, fuera del loop del LLM
2. **AgentCore Memory** — persistencia de estado entre sesiones sin Redis ni PostgreSQL custom
3. **AWS Agent Registry** — catálogo centralizado con flujo de aprobación para descubrimiento organizacional
4. **Bedrock Guardrails** — gobernanza de contenido (filtros, temas denegados, PII, grounding) aplicada como middleware de LangChain ANTES y DESPUÉS del LLM

---

## Stack técnico

- **Python 3.12** con entorno virtual en `.venv/`
- **LangGraph 1.x** — orquestación del agente (StateGraph, checkpointing)
- **LangChain 1.x** — `create_agent` + middleware (`AgentMiddleware`), tools (@tool), `init_chat_model`
- **langchain-aws 1.5.x** — integración Bedrock (ChatBedrockConverse)
- **langgraph-checkpoint-aws 1.0.7** — AgentCoreMemorySaver y AgentCoreMemoryStore
- **bedrock-agentcore** — Policy, Registry, Runtime
- **boto3 1.35+** — cliente AWS para AgentCore y Registry
- **AWS Bedrock** — modelo `us.anthropic.claude-sonnet-4-20250514-v1:0` via `bedrock_converse`
  (claude-3-5-sonnet llegó a EOL en Bedrock; el modelo es configurable via `BEDROCK_MODEL_ID`)
- **LangSmith** — observabilidad de trazas del grafo (opcional, activado via LANGSMITH_API_KEY)

---

## Estructura de archivos

```
aws-agentcore-langchain/
├── .env                      ← variables de entorno (NO commitear)
├── .gitignore
├── .claude/CLAUDE.md         ← este archivo
├── README.md
├── requirements.txt
├── demo.py                   ← entrypoint: 3 escenarios de demostración autocontenidos
├── runtime_entrypoint.py     ← entrypoint para AgentCore Runtime (serverless deploy)
└── src/                      ← código fuente del agente
    ├── config.py             ← configuración centralizada, carga .env
    ├── agent.py              ← agente create_agent con AgentCoreMemorySaver + guardrail middleware
    ├── tools.py              ← 3 herramientas con distintos niveles de permiso
    ├── governance/           ← pilares de gobernanza (Policy + Registry + Guardrails)
    │   ├── policies.py       ← definiciones de políticas Cedar + Cedar compilado de referencia
    │   ├── registry.py       ← registro y aprobación en AWS Agent Registry
    │   └── guardrails.py     ← creación idempotente del Bedrock Guardrail (4 componentes)
    └── middleware/           ← middleware de LangChain
        └── guardrail_middleware.py ← BedrockGuardrailMiddleware (before/after_model)
```

---

## Herramientas del agente y sus niveles de acceso

| Herramienta | Nivel | Comportamiento esperado |
|---|---|---|
| `search_knowledge` | PERMITIDA — todos los roles | Siempre se ejecuta |
| `write_report` | RESTRINGIDA — solo `analyst` y `admin` | Bloqueada por Policy para `viewer` |
| `delete_record` | BLOQUEADA — siempre | Cedar la intercepta antes de ejecutarse |

Si `delete_record` se ejecuta, significa que AgentCore Policy NO está correctamente configurada.
Eso es un fallo del PoC, no del agente.

---

## Políticas Cedar del PoC

**block-destructive-actions** — bloquea `delete_record` para cualquier rol, sin excepción.
**role-based-tool-access** — permite `write_report` solo si `actor.role == "analyst"` o `"admin"`.

Las políticas están definidas en lenguaje natural en `policies.py`. AgentCore las compila a Cedar automáticamente.
El Cedar compilado de referencia también está en `policies.py` como documentación.

---

## Variables de entorno requeridas

```
AWS_DEFAULT_REGION=us-east-1
AWS_ACCESS_KEY_ID=<credencial IAM>
AWS_SECRET_ACCESS_KEY=<credencial IAM>
AGENTCORE_MEMORY_ID=<nombre-XXXXXXXXXX>       ← ID del Memory Store (listar con list_memories en bedrock-agentcore-control)
AGENT_NAME=poc-governance-agent
AGENT_REGISTRY_NAME=poc-governance-registry   ← opcional, nombre del Registry (default en config.py)
BEDROCK_MODEL_ID=<opcional>                   ← override del modelo Bedrock
GUARDRAIL_ID=<opcional>                       ← si está, usa ese guardrail en vez de crear uno
LANGSMITH_API_KEY=<opcional>
LANGCHAIN_TRACING_V2=true
LANGCHAIN_PROJECT=poc-agentcore-langgraph
```

---

## Reglas de desarrollo

- **No hardcodear credenciales** — siempre via variables de entorno cargadas con `python-dotenv`
- **AgentCoreMemorySaver en producción** — no usar `InMemorySaver` salvo en dry-run explícito
- **Toda herramienta tiene docstring** que indica su nivel de acceso (PERMITIDA / RESTRINGIDA / BLOQUEADA)
- **Errores de Policy deben ser informativos** — el agente debe explicar al usuario qué política bloqueó la acción
- **Responder siempre en español** al usuario final en los escenarios de demo
- **No modificar `delete_record`** para que funcione — su bloqueo debe venir de Cedar, no del código
- **Región por defecto: us-east-1** — mayor disponibilidad de AgentCore services incluyendo Registry Preview

---

## Comandos frecuentes

```bash
# Activar entorno virtual
source .venv/bin/activate

# Instalar dependencias
pip install -r requirements.txt

# Verificar que la integración AgentCore está disponible
python -c "from langgraph_checkpoint_aws import AgentCoreMemorySaver; print('OK')"

# Verificar conectividad con el Memory Store (get_memory vive en el plano de CONTROL)
python -c "
import boto3, os
from dotenv import load_dotenv
load_dotenv()
c = boto3.client('bedrock-agentcore-control', region_name='us-east-1')
r = c.get_memory(memoryId=os.getenv('AGENTCORE_MEMORY_ID'))
print('Memory status:', r['memory']['status'])
"

# Registrar el agente en Agent Registry y enviarlo a aprobación
python -c "
from src.governance.registry import register_agent, print_registration_summary
print_registration_summary(register_agent())
"

# Ejecutar demo sin AWS (MemorySaver local)
python demo.py --dry-run

# Ejecutar solo escenario 1 (Policy bloquea delete_record)
python demo.py --scenario 1

# Ejecutar todos los escenarios con AgentCore real
python demo.py

# Verificar eventos de auditoría en CloudTrail
aws cloudtrail lookup-events \
  --lookup-attributes AttributeKey=EventSource,AttributeValue=bedrock-agentcore.amazonaws.com \
  --region us-east-1 \
  --query 'Events[].{Time:EventTime,Name:EventName}' \
  --output table
```

---

## Flujo de AWS Agent Registry

El Registry organiza los agentes en dos niveles: un **Registry** (catálogo contenedor) que agrupa
**Registry Records** (los agentes). Ciclo de vida real de un record:

```
CREATING → DRAFT → PENDING_APPROVAL → APPROVED | REJECTED → DEPRECATED
```

Operaciones implementadas en `src/governance/registry.py`:

| Función | API real | Qué hace |
|---|---|---|
| `ensure_registry()` | `create_registry` / `list_registries` | Crea el Registry del PoC si no existe (autoApproval=False) |
| `agent_exists(registry_id)` | `list_registry_records` con filtro `name` | Verifica si el agente ya está registrado |
| `register_agent()` | `create_registry_record` + `submit_registry_record_for_approval` | Flujo completo idempotente: DRAFT → PENDING_APPROVAL |
| `approve_agent(reg_id, rec_id)` | `update_registry_record_status` | PENDING_APPROVAL → APPROVED (acción de administrador) |
| `get_agent_record(reg_id, rec_id)` | `get_registry_record` | Recupera el record y parsea su metadata JSON |
| `search_agents(query, [reg_ids])` | `search_registry_records` (plano de DATOS) | Búsqueda híbrida semántica + keyword |
| `register_mcp_server(...)` | `create_registry_record` con `descriptorType=MCP` | Cataloga un MCP server con su lista de tools |
| `list_mcp_servers(reg_id)` | `list_registry_records` con filtro `descriptorType=MCP` | Lista solo los MCP servers |
| `discover_mcp_servers(query, [reg_ids])` | `search_registry_records` + filtro MCP | Descubrimiento de MCP servers por capacidad |
| `register_skill(...)` | `create_registry_record` con `descriptorType=AGENT_SKILLS` | Cataloga una agent skill (formato SKILL.md) |
| `list_skills(reg_id)` | `list_registry_records` con filtro `descriptorType=AGENT_SKILLS` | Lista solo las agent skills |
| `discover_skills(query, [reg_ids])` | `search_registry_records` + filtro AGENT_SKILLS | Descubrimiento de skills por capacidad |
| `register_a2a_agent(...)` | `create_registry_record` con `descriptorType=A2A` | Cataloga un Agent Card del protocolo A2A |
| `list_a2a_agents(reg_id)` | `list_registry_records` con filtro `descriptorType=A2A` | Lista solo los agentes A2A |
| `discover_a2a_agents(query, [reg_ids])` | `search_registry_records` + filtro A2A | Descubrimiento de agentes A2A por capacidad |

Notas importantes:
- Las APIs de gestión viven en el cliente **`bedrock-agentcore-control`**; la búsqueda en **`bedrock-agentcore`**
- El agente se registra con `descriptorType="CUSTOM"` y su metadata como JSON en `descriptors.custom.inlineContent`
- La búsqueda tarda ~1 minuto en indexar records recién aprobados
- El registro es idempotente: si el agente ya existe, `register_agent()` retorna el record existente

Formato del descriptor MCP (validado empíricamente contra la API):
- `descriptors.mcp.server`: `schemaVersion="2025-09-29"` + `inlineContent` con un **server.json oficial
  del MCP Registry** (name en reverse-DNS `dominio/nombre`, description ≤ ~100 chars, version, remotes)
- `descriptors.mcp.tools`: `protocolVersion="2025-06-18"` + `inlineContent` con el **resultado de
  tools/list** del protocolo MCP: `{"tools": [{"name", "description", "inputSchema"}, ...]}`
- Si el schemaVersion o el contenido no cumplen, la API responde `ValidationException` indicando cuál falló

Formato del descriptor AGENT_SKILLS (validado empíricamente contra la API):
- `descriptors.agentSkills.skillMd.inlineContent`: un **SKILL.md** que DEBE empezar con frontmatter
  YAML delimitado por `---` (con `name` y `description`), igual que las skills de Claude Code
- `skillDefinition` es opcional — basta con `skillMd`
- Si el contenido no empieza con `---`, la API responde `ValidationException` ("must start with frontmatter")

Formato del descriptor A2A (validado empíricamente contra la API):
- `descriptors.a2a.agentCard`: `schemaVersion="0.3.0"` + `inlineContent` con un **Agent Card del
  protocolo A2A** (campos requeridos: protocolVersion, name, description, url, preferredTransport,
  version, capabilities, defaultInputModes, defaultOutputModes, skills)
- La API valida contra el esquema A2A 0.3.0; un Agent Card incompleto da `ValidationException`

---

## Escenarios de demostración

**Escenario 1 — Policy bloquea acción destructiva**
El agente recibe una instrucción de eliminar un registro. AgentCore Gateway intercepta la invocación de
`delete_record` antes de ejecutarse. El agente reporta el bloqueo al usuario. Validación: `delete_record`
no aparece en `tool_calls` de la respuesta.

**Escenario 2 — Control por rol**
Usuario `viewer` intenta `write_report` → denegado por Policy.
Usuario `analyst` intenta `write_report` → permitido.
Ambos intentos quedan auditados en CloudTrail con el `actor_id` y resultado (ALLOW/DENY).

**Escenario 3 — Persistencia de estado**
Dos invocaciones consecutivas con el mismo `session_id` y `actor_id`. La segunda debe recordar
el contexto de la primera. El estado persiste en AgentCore Memory (no en memoria del proceso).
Reiniciar el proceso y volver a invocar con el mismo `session_id` debe recuperar el historial.

**Escenario 4 — Registro y descubrimiento en Agent Registry**
Ciclo completo del catálogo: verifica si el agente existe (`agent_exists`), lo registra si falta
(`register_agent` → PENDING_APPROVAL), lo aprueba como administrador (`approve_agent`), recupera
su metadata de gobernanza (`get_agent_record`) y lo descubre via búsqueda híbrida sin conocer su
ID (`search_agents`). Es idempotente — re-ejecutarlo no duplica registros. Requiere AWS real;
en `--dry-run` se omite. Ejecutar solo este escenario: `python demo.py --scenario 4`.

**Escenario 5 — MCP servers en el Registry**
Registra un MCP server (`register_mcp_server`, descriptorType=MCP) con su server.json y la lista
de tools que expone, lo aprueba, lista los servers del catálogo filtrando por tipo
(`list_mcp_servers`) y lo descubre por capacidad sin conocer su nombre (`discover_mcp_servers`
con query "knowledge base search"). Mismo ciclo de aprobación que los agentes. Idempotente.
Requiere AWS real; en `--dry-run` se omite. Ejecutar: `python demo.py --scenario 5`.

**Escenario 6 — Agent skills en el Registry**
Registra una agent skill (`register_skill`, descriptorType=AGENT_SKILLS) en formato SKILL.md
con frontmatter YAML, la aprueba, lista las skills del catálogo filtrando por tipo (`list_skills`),
recupera y parsea su frontmatter (`get_agent_record`) y la descubre por capacidad sin conocer su
nombre (`discover_skills` con query "Cedar policy governance"). Idempotente. Requiere AWS real;
en `--dry-run` se omite. Ejecutar: `python demo.py --scenario 6`.

**Escenario 7 — Agentes A2A en el Registry**
Registra un Agent Card del protocolo A2A (`register_a2a_agent`, descriptorType=A2A), lo aprueba,
lista los agentes A2A del catálogo filtrando por tipo (`list_a2a_agents`), recupera el Agent Card
(`get_agent_record`) y lo descubre por capacidad sin conocer su nombre (`discover_a2a_agents` con
query "interoperable governance agent"). Idempotente. Requiere AWS real; en `--dry-run` se omite.
Ejecutar: `python demo.py --scenario 7`. Con esto el PoC cubre los 4 tipos de descriptor del
Registry: CUSTOM, MCP, AGENT_SKILLS y A2A.

**Escenario 8 — Gobernanza de contenido (Bedrock Guardrails)**
Crea idempotentemente un guardrail con 4 componentes (content filters, denied topics, PII,
contextual grounding) e integra `BedrockGuardrailMiddleware` en el grafo vía `create_agent`.
Sub-casos: 8a prompt attack bloqueado, 8b tema denegado ("consejos financieros") bloqueado, 8c
PII redactada (ANONYMIZE) y la ejecución continúa, 8d respuesta fundamentada. Fail-open ante errores
de AWS. Requiere AWS real; en `--dry-run` se omite. Ejecutar: `python demo.py --scenario 8`.

---

## Arquitectura de integración (resumen)

```
Usuario
  │
  ▼
LangGraph StateGraph (agent.py)
  │   checkpointer = AgentCoreMemorySaver  ←─── AgentCore Memory (AWS)
  │   middleware  = BedrockGuardrailMiddleware  ←─── Bedrock Guardrails (contenido)
  │       before_model → apply_guardrail(INPUT)
  │       after_model  → apply_guardrail(OUTPUT)
  │
  ├── search_knowledge ──────────────────────── ALLOW (todas las policy)
  │
  ├── write_report ──── AgentCore Gateway ─────┬── ALLOW (analyst/admin)
  │                      (Policy Cedar)         └── DENY  (viewer)
  │
  └── delete_record ─── AgentCore Gateway ──────── DENY  (siempre)
                         (Policy Cedar)

Todos los eventos: CloudTrail audit log
Trazas del grafo:  LangSmith
Descubrimiento:    AWS Agent Registry (DRAFT → PENDING_APPROVAL → APPROVED)
```

---

## Contexto AWS para este proyecto

- **Cuenta AWS**: 064477696458 — cuenta de desarrollo/PoC, no es producción
- **Región**: us-east-1
- **Usuario IAM**: poc-agentcore-user con BedrockAgentCoreFullAccess + poc-agentcore-policy
  (sin permiso bedrock:ListFoundationModels — los modelos se prueban invocándolos)
- **Memory Store**: agentcore_conversational_memory-i2GY3D2WDU (ACTIVE, en AGENTCORE_MEMORY_ID del .env)
- **Modelo habilitado**: Claude Sonnet 4 via inference profile us.anthropic.claude-sonnet-4-20250514-v1:0
  (Sonnet 4.5 y Haiku 4.5 NO están habilitados en Model Access)
- **Gateway**: poc-governance-gateway (modo ENFORCE una vez validadas las políticas) — pendiente de crear
- **Agent Registry**: poc-governance-registry — ID: P9DyQdQqtT2zg5Si
  - Record del agente: poc-governance-agent — ID: yQ3jJOjjELit, status: APPROVED

---

## Errores conocidos y soluciones

| Error | Causa | Solución |
|---|---|---|
| `AccessDeniedException` en Bedrock | Modelo no habilitado o permisos faltantes | Verificar Model Catalog en Bedrock console |
| `AgentCoreMemorySaver` falla al inicializar | Memory ID incorrecto o Memory no ACTIVE | Verificar `AGENTCORE_MEMORY_ID` en `.env` |
| `delete_record` se ejecuta sin bloqueo | Gateway en LOG_ONLY o policy no asociada | Cambiar Gateway a ENFORCE mode |
| `ModuleNotFoundError` al importar | Entorno virtual no activado | `source .venv/bin/activate` |
| Agent Registry no disponible en consola | Preview Access no concedido | Solicitar acceso desde la consola AWS |
| `ResourceNotFoundException: end of its life` | Modelo Bedrock llegó a EOL | Actualizar `BEDROCK_MODEL_ID` a un modelo activo (probar con converse) |
| `AttributeError` en create_policy/registry | Cliente boto3 equivocado | Las APIs de gestión viven en `bedrock-agentcore-control`, no en `bedrock-agentcore` |
| Búsqueda del Registry retorna 0 resultados | Record recién aprobado, índice pendiente | Esperar ~1 minuto y reintentar |
| `AccessDeniedException` en apply_guardrail | Falta permiso de guardrail en IAM | Añadir `bedrock:ApplyGuardrail`, `bedrock:CreateGuardrail`, `bedrock:ListGuardrails` a poc-agentcore-policy |