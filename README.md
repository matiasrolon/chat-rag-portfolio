# Portfolio RAG API (FastAPI + LangChain + Chroma + Google Cloud + Supabase)

API construida con **FastAPI** y arquitectura **RAG (Retrieval-Augmented Generation)** pensada para potenciar el chatbot de un portfolio personal en **React**. Está optimizada para correr a **costo mínimo (casi USD 0/mes)** combinando el ecosistema de **Google Cloud** (**Cloud Run**, **Google Cloud Storage**, **Secret Manager** y **Google Gemini Flash**) con **PostgreSQL en Supabase (plan gratuito)**.

---

## Arquitectura

```text
Portfolio (React)
      │  POST /chat (público)
      ▼
Google Cloud Run (FastAPI + Uvicorn — us-central1)
  ├──► Supabase PostgreSQL     → Control de requests y tokens por IP (Pooler IPv4 + SSL)
  ├──► ChromaDB (/tmp/chroma)  → Base vectorial local rápida (sincronizada vía snapshot con GCS)
  ├──► Google Cloud Storage    → Archivos originales (PDF/TXT/CSV/HTML) + snapshot de Chroma
  └──► Google Gemini Flash     → Generación (gemini-2.5-flash-lite) + Embeddings (gemini-embedding-001)
```

### Consideraciones clave para Google Cloud Run y mínimo costo

1. **Contenedores efímeros y ChromaDB**: Cloud Run escala a cero instancias cuando no hay tráfico y borra su disco local al reiniciarse. Para resolverlo sin pagar un servidor vectorial dedicado:
   - Los archivos originales se guardan en **Google Cloud Storage (GCS)** bajo `resources/`.
   - Cada vez que se ejecuta `/index` o `/add-resource`, la API empaqueta la carpeta de Chroma (`chroma_snapshot.tar.gz`) y la sincroniza en GCS (`chroma_index/chroma_snapshot.tar.gz`).
   - En cada *cold start*, Cloud Run descarga y restaura ese snapshot en `/tmp/chroma_db` en menos de un segundo.
   - Se recomienda desplegar con `--min-instances=0` y `--max-instances=1` (más `--workers 1` en el `Dockerfile`) para aprovechar el Always Free Tier y evitar bloqueos concurrentes en SQLite/Chroma.
2. **PostgreSQL en Supabase (Pooler IPv4 + SSL)**:
   - Podés pegar directamente la URL del **Session Pooler (`5432`)** o del **Transaction Pooler (`6543`)** de Supabase en `DATABASE_URL` con `?sslmode=require`.
   - La app normaliza automáticamente `postgresql://` / `postgres://` al driver `postgresql+psycopg://` (`psycopg` v3).
   - Si usás el **Transaction Pooler (`6543`)**, la app detecta el puerto automáticamente, desactiva *prepared statements* (`prepare_threshold=None`) y usa `NullPool` para delegar el pooling a Supavisor.
   - Si usás el **Session Pooler (`5432`)**, utiliza un pool chico (`pool_size=3, max_overflow=2`, `pool_pre_ping=True`, `pool_recycle=300`) compatible con el plan gratuito y con Cloud Run.
3. **IP real detrás de Cloud Run**: Extrae la IP real desde `X-Forwarded-For` leyendo desde la derecha según `TRUSTED_PROXY_COUNT=1`, evitando que un bot falsifique la cabecera para evadir el rate limit.
4. **Imagen Docker multi-stage**: El `Dockerfile` compila dependencias en una etapa intermedia y copia solo el entorno virtual a la imagen final, reduciendo el tamaño para aprovechar mejor los 500 MB gratuitos de Artifact Registry.

---

## Endpoints

| Método | Ruta | Acceso | Descripción |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Admin (`Bearer` token) | Verifica estado de la API, conexión a PostgreSQL y cantidad de chunks indexados. |
| `POST` | `/chat` | Público (con rate limit por IP) | Consulta al RAG sobre tu experiencia laboral, proyectos y skills. |
| `POST` | `/add-resource` | Admin (`Bearer` token) | Sube un archivo (`pdf`, `txt`, `csv` o `html`) a GCS, lo chunka e indexa en Chroma. |
| `POST` | `/index` | Admin (`Bearer` token) | Descarga todos los archivos de GCS y reindexa Chroma desde cero. |
| `GET` | `/resources` | Admin (`Bearer` token) | Lista los recursos originales almacenados actualmente en GCS/storage local (con `updated_at` y `description`). |
| `DELETE` | `/resources/{filename}` | Admin (`Bearer` token) | Elimina un archivo del bucket (GCS/local), borra sus chunks de Chroma y sincroniza el snapshot. |

---

## Estructura del Proyecto

```text
RAG-Portfolio/
├── app/
│   ├── main.py                  # Factory FastAPI, lifespan (DB + snapshot Chroma), CORS
│   ├── config.py                # Configuración tipada desde .env (pydantic-settings)
│   ├── dependencies.py          # Auth Bearer admin, extracción de IP real, sesión DB
│   ├── schemas.py               # Modelos Pydantic de request/response
│   ├── db/
│   │   ├── database.py          # Engine SQLAlchemy (Supabase Session/Transaction Pooler y local)
│   │   ├── migrations.py        # Helper para ejecutar migraciones Alembic al iniciar
│   │   └── models.py            # Tablas PostgreSQL: ip_rate_limits y chat_audit_logs
│   ├── routers/
│   │   ├── chat.py              # POST /chat
│   │   ├── admin.py             # POST /index, POST /add-resource, GET /resources
│   │   └── health.py            # GET /health
│   └── services/
│       ├── rate_limiter.py      # Control atómico de requests y tokens por IP en PostgreSQL
│       ├── storage.py           # Backends GCS (producción) y Local (dev/tests)
│       ├── document_loader.py   # Loaders de LangChain (PDF, TXT, CSV, HTML) + chunking
│       └── rag_service.py       # Pipeline LangChain + Gemini + Chroma + sync con GCS
├── alembic/                     # Scripts y versiones de migraciones de base de datos
│   ├── env.py                   # Configuración dinámica de Alembic leyendo .env
│   └── versions/
│       └── 0001_initial_rate_limit_tables.py
├── alembic.ini                  # Configuración principal de Alembic
├── tests/                       # Tests automatizados con pytest
├── Dockerfile                   # Imagen multi-stage optimizada para Cloud Run (puerto $PORT)
├── docker-compose.yml           # Stack local (FastAPI + PostgreSQL 16 Alpine)
├── .env.example                 # Plantilla documentada de variables de entorno
├── requirements.txt             # Dependencias de producción
├── requirements-dev.txt         # Dependencias de desarrollo y testing
├── README.md
└── GCP_SETUP_CHECKLIST.md       # Lista de tareas paso a paso para GCP + Supabase
```

---

## Variables de Entorno (`.env`)

Copiá `.env.example` a `.env` y completá tus valores:

```bash
cp .env.example .env
```

Principales variables:

| Variable | Descripción | Valor recomendado |
| :--- | :--- | :--- |
| `GOOGLE_API_KEY` | API Key de Google AI Studio vinculada a tus créditos | *(tu key)* |
| `GEMINI_MODEL` | Modelo Flash más económico de Google | `gemini-2.5-flash-lite` |
| `GEMINI_EMBEDDING_MODEL` | Modelo de embeddings de Google | `gemini-embedding-001` |
| `ADMIN_API_TOKEN` | Token secreto para `/index`, `/add-resource` y `/resources` | Token aleatorio de 32+ bytes |
| `PORTFOLIO_OWNER_NAME` | Tu nombre (usado en el prompt del asistente) | `Your Name` |
| `CORS_ORIGINS` | Orígenes permitidos para React (separados por coma) | `http://localhost:5173,https://tuportfolio.com` |
| `DATABASE_URL` | URL de conexión de Supabase Pooler (con `?sslmode=require`) | `postgresql://postgres.<ref>:<pass>@aws-0-us-east-1.pooler.supabase.com:5432/postgres?sslmode=require` |
| `POSTGRES_HOST` / `PORT` / `USER` / `PASSWORD` / `DB` / `SSLMODE` | Alternativa por parámetros separados (usada si `DATABASE_URL` está vacía) | Para Postgres local |
| `RUN_MIGRATIONS_ON_STARTUP` | Ejecuta `alembic upgrade head` automáticamente al arrancar | `true` (o `false` si migrás manual/CI) |
| `MAX_REQUESTS_PER_IP` | Máximo de consultas `/chat` por IP por ventana | `20` |
| `MAX_TOKENS_PER_IP` | Máximo de tokens (input + output) por IP por ventana | `25000` |
| `RATE_LIMIT_WINDOW_HOURS` | Ventana en horas antes de reiniciar los contadores | `24` |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | Parámetros de chunking de LangChain | `1000` / `200` |
| `RETRIEVER_K` | Cantidad de chunks recuperados por pregunta | `4` |
| `STORAGE_BACKEND` | `gcs` (Google Cloud Storage) o `local` (carpeta local) | `gcs` en prod / `local` para pruebas offline |
| `GCS_BUCKET_NAME` | Nombre de tu bucket en Google Cloud Storage | `tu-bucket-rag` |

Generar un `ADMIN_API_TOKEN` seguro:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

---

## Cómo Correrlo Localmente

### Opción 1: Docker Compose (Recomendado — incluye PostgreSQL 16)

1. Creá tu archivo `.env` desde `.env.example`.
   - Para probar sin bucket de GCP todavía, poné `STORAGE_BACKEND=local`.
2. Levantá los servicios:

```bash
docker compose up --build
```

3. La API quedará disponible en `http://localhost:8080` y Swagger UI en `http://localhost:8080/docs`.

### Opción 2: Entorno virtual Python (`venv`)

1. Creá el entorno e instalá dependencias:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements-dev.txt
```

2. Podés conectarte directamente a tu base de **Supabase** pegando `DATABASE_URL` en `.env`, o levantar PostgreSQL local con `docker compose up -d postgres`.
3. Si usás `STORAGE_BACKEND=gcs` localmente, autenticate con Google Cloud:

```bash
gcloud auth application-default login
```

4. Ejecutá el servidor:

```bash
uvicorn app.main:app --reload --port 8080
```

---

## Ejemplos de Uso

### 1. Verificar salud del servicio (Admin)

```bash
curl http://localhost:8080/health \
  -H "Authorization: Bearer TU_ADMIN_API_TOKEN"
```

### 2. Agregar un recurso (Admin)

Tipos soportados en `resource_type`: `pdf`, `txt`, `csv`, `html`.

```bash
curl -X POST "http://localhost:8080/add-resource" \
  -H "Authorization: Bearer TU_ADMIN_API_TOKEN" \
  -F "resource_type=pdf" \
  -F "file=@./mi_cv.pdf"
```

### 3. Reindexar todos los documentos desde GCS (Admin)

Útil si subiste o modificaste archivos manualmente en Google Cloud Storage o cambiaste `CHUNK_SIZE` / `CHUNK_OVERLAP`:

```bash
curl -X POST "http://localhost:8080/index" \
  -H "Authorization: Bearer TU_ADMIN_API_TOKEN"
```

### 4. Consultar al chatbot RAG (Público)

```bash
curl -X POST "http://localhost:8080/chat" \
  -H "Content-Type: application/json" \
  -d '{
    "question": "¿Qué experiencia tiene trabajando con React y Python?",
    "history": []
  }'
```

### Ejemplo de consumo desde React

```ts
export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

export async function askPortfolioBot(
  question: string,
  history: ChatMessage[] = []
) {
  const response = await fetch(`${import.meta.env.VITE_RAG_API_URL}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, history }),
  });

  if (response.status === 429) {
    const err = await response.json();
    throw new Error(
      err?.detail?.message ??
        "Alcanzaste el límite de consultas por hoy. Intentá más tarde."
    );
  }

  if (!response.ok) {
    throw new Error("No se pudo obtener respuesta del asistente.");
  }

  return response.json() as Promise<{
    answer: string;
    sources: Array<{ source: string; resource_type: string; snippet: string }>;
    quota: {
      requests_used: number;
      requests_limit: number;
      tokens_used: number;
      tokens_limit: number;
      window_hours: number;
    };
  }>;
}
```

---

## Despliegue en Google Cloud Run (con Supabase PostgreSQL)

Antes de desplegar, seguí la lista paso a paso en [GCP_SETUP_CHECKLIST.md](./GCP_SETUP_CHECKLIST.md).

```bash
gcloud run deploy portfolio-rag-api \
  --source . \
  --region us-central1 \
  --platform managed \
  --allow-unauthenticated \
  --service-account rag-portfolio-sa@TU_PROYECTO_ID.iam.gserviceaccount.com \
  --memory 1Gi \
  --cpu 1 \
  --min-instances 0 \
  --max-instances 1 \
  --timeout 120 \
  --set-env-vars "PORTFOLIO_OWNER_NAME=Tu Nombre,GEMINI_MODEL=gemini-2.5-flash-lite,GEMINI_EMBEDDING_MODEL=gemini-embedding-001,STORAGE_BACKEND=gcs,GCS_BUCKET_NAME=TU_BUCKET,CORS_ORIGINS=https://tuportfolio.com,MAX_REQUESTS_PER_IP=20,MAX_TOKENS_PER_IP=25000,RATE_LIMIT_WINDOW_HOURS=24,CHUNK_SIZE=1000,CHUNK_OVERLAP=200" \
  --set-secrets "GOOGLE_API_KEY=GOOGLE_API_KEY:latest,ADMIN_API_TOKEN=ADMIN_API_TOKEN:latest,DATABASE_URL=DATABASE_URL:latest"
```

---

## Migraciones de Base de Datos (Alembic)

El proyecto utiliza **Alembic** para versionar cambios de esquema sobre PostgreSQL (Supabase o local). La configuración toma automáticamente la conexión desde tu `.env`.

### Comandos principales

```bash
source .venv/bin/activate

# Aplicar todas las migraciones pendientes
alembic upgrade head

# Ver la revisión actual aplicada en la base de datos
alembic current

# Generar automáticamente una nueva migración tras editar app/db/models.py
alembic revision --autogenerate -m "descripcion del cambio"

# Revertir la última migración aplicada
alembic downgrade -1

# Ver el historial de migraciones
alembic history
```

> **Si ya tenías las tablas creadas antes de agregar Alembic** (sin la tabla `alembic_version`), marcá tu base como actualizada sin recrear tablas con:
> ```bash
> alembic stamp head
> ```

Por defecto, `RUN_MIGRATIONS_ON_STARTUP=true` aplica `alembic upgrade head` al iniciar el contenedor (muy práctico con `--max-instances=1` en Cloud Run). Si preferís correr las migraciones de forma manual o desde un pipeline de CI/CD antes de desplegar, configurá `RUN_MIGRATIONS_ON_STARTUP=false`.

---

## Tests Automatizados

Los tests usan SQLite temporal, almacenamiento local y modelos simulados (no consumen créditos de Gemini ni requieren PostgreSQL corriendo):

```bash
source .venv/bin/activate
pytest -v
```
