# Lista de Tareas — Configuración en Google Cloud (GCP) + Supabase (Mínimo Costo)

Esta guía resume todo lo que necesitás configurar del lado de **Google Cloud**, **Google AI Studio** y **Supabase** para que la API de tu portfolio corra con un costo cercano a **USD 0/mes** aprovechando el **Always Free Tier** y tus créditos de **Google AI Pro (USD 10/mes)**.

---

## Resumen de costos con esta arquitectura

| Servicio | Plan / Región recomendada | Costo estimado |
| :--- | :--- | :--- |
| **Supabase (PostgreSQL)** | Free Tier en `us-east-1` / `us-east-2` (Session Pooler IPv4) | **USD 0/mes** |
| **Google Cloud Storage (bucket)** | Región `us-central1` (Always Free: 5 GB/mes, 5k ops A, 50k ops B) | **USD 0/mes** |
| **Google Cloud Run** | Región `us-central1`, `--min-instances 0`, `--max-instances 1` | **USD 0/mes** |
| **Secret Manager** | 3 secretos activos (Always Free hasta 6 versiones/mes) | **USD 0/mes** |
| **Cloud Scheduler** *(opcional)* | 1 job semanal a `/health` para evitar pausa de Supabase (Always Free: 3 jobs) | **USD 0/mes** |
| **Artifact Registry** | Always Free hasta 500 MB (borrar imágenes viejas tras cada deploy) | **USD 0 – 0.15/mes** |
| **Gemini API (`gemini-2.5-flash-lite`)** | Pago por uso descontado de tus USD 10 de créditos | **Centavos/mes** |

---

## 1. Proyecto de Google Cloud y Créditos (Google AI Pro)

- [ ] **Ingresar a Google Cloud Console**: https://console.cloud.google.com/
- [ ] **Verificar / activar tus créditos del Google Developer Program (Google AI Pro)**:
  - Tu plan **Google AI Pro** incluye USD 10/mes en créditos de Google Cloud vía https://developers.google.com/program.
  - Verificá en **Facturación (Billing) → Créditos** que el crédito mensual esté activo en tu cuenta de facturación.
- [ ] **Crear un proyecto nuevo** (ej. `portfolio-rag-api`) y vincularlo a esa cuenta de facturación.
- [ ] **Crear una alerta de presupuesto (Budget Alert)**:
  - Ir a **Billing → Budgets & alerts → Create budget**.
  - Configurar un presupuesto mensual de **USD 5** o **USD 10** con alertas por email al 50%, 80% y 100%.
- [ ] **Instalar y autenticar `gcloud CLI` en tu máquina**:
  ```bash
  gcloud auth login
  gcloud config set project TU_PROYECTO_ID
  ```

---

## 2. Habilitar las APIs necesarias en GCP

- [ ] Ejecutar en terminal:
  ```bash
  gcloud services enable \
    run.googleapis.com \
    cloudbuild.googleapis.com \
    artifactregistry.googleapis.com \
    storage.googleapis.com \
    secretmanager.googleapis.com \
    generativelanguage.googleapis.com \
    cloudscheduler.googleapis.com
  ```

---

## 3. API Key de Google Gemini (Modelo Flash más económico)

- [ ] Ir a **Google AI Studio**: https://aistudio.google.com/apikey
- [ ] Crear una **API Key** asociada al **mismo proyecto de Google Cloud** (`portfolio-rag-api`) vinculado a tu cuenta de facturación con los USD 10 de créditos.
- [ ] Guardar la clave de forma segura (la cargarás en Secret Manager en el paso 7).
- [ ] Mantener en `.env`:
  - `GEMINI_MODEL=gemini-2.5-flash-lite` (~\$0.10 / 1M tokens de entrada y ~\$0.40 / 1M de salida).
  - `GEMINI_EMBEDDING_MODEL=gemini-embedding-001`.

---

## 4. Base de Datos PostgreSQL gratuita en Supabase

- [ ] Crear una cuenta / proyecto gratuito en https://supabase.com/
- [ ] **Elegir una región en Estados Unidos** cercana a `us-central1` (recomendado: **East US / `us-east-1`** o `us-east-2`) para minimizar la latencia entre GCP y AWS.
- [ ] Guardar la contraseña de la base de datos en un lugar seguro.
- [ ] En el panel de tu proyecto, hacer clic en **Connect → Connection string (URI)** y elegir el **Pooler (IPv4)**:
  - **Opción recomendada (Session Pooler — puerto `5432`)**:
    ```text
    postgresql://postgres.<PROJECT_REF>:<TU_PASSWORD>@aws-0-us-east-1.pooler.supabase.com:5432/postgres?sslmode=require
    ```
  - **Alternativa (Transaction Pooler — puerto `6543`)**: también soportada automáticamente por el código (desactiva *prepared statements* y usa `NullPool`).
- [ ] Asegurate de incluir `?sslmode=require` al final de la URL.
- [ ] No hace falta crear tablas a mano: la API ejecuta automáticamente las migraciones de **Alembic** (`alembic upgrade head`) al arrancar cuando `RUN_MIGRATIONS_ON_STARTUP=true` (o podés correr `alembic upgrade head` manualmente desde tu terminal apuntando a `DATABASE_URL`).

---

## 5. Google Cloud Storage (Bucket en región Always Free)

> **Clave para que sea gratis (USD 0):** crear el bucket obligatoriamente en **`us-central1`** (o `us-east1` / `us-west1`). Regiones como `southamerica-east1` no tienen Always Free Tier.

- [ ] Crear el bucket privado en `us-central1`:
  ```bash
  gcloud storage buckets create gs://TU_BUCKET_UNICO_PORTFOLIO \
    --location=us-central1 \
    --uniform-bucket-level-access \
    --public-access-prevention
  ```
- [ ] Anotar el nombre exacto del bucket para `GCS_BUCKET_NAME`.
  - La API organizará automáticamente los archivos en `resources/` (originales PDF/TXT/CSV/HTML) y `chroma_index/` (snapshot de Chroma para *cold starts*).

---

## 6. Service Account dedicada para Cloud Run (sin archivos JSON de claves)

- [ ] Crear la Service Account:
  ```bash
  gcloud iam service-accounts create rag-portfolio-sa \
    --display-name="Portfolio RAG API Service Account"
  ```
- [ ] Otorgarle acceso solo al bucket de Cloud Storage:
  ```bash
  gcloud storage buckets add-iam-policy-binding gs://TU_BUCKET_UNICO_PORTFOLIO \
    --member="serviceAccount:rag-portfolio-sa@TU_PROYECTO_ID.iam.gserviceaccount.com" \
    --role="roles/storage.objectAdmin"
  ```
- [ ] Otorgarle acceso de lectura a Secret Manager:
  ```bash
  gcloud projects add-iam-policy-binding TU_PROYECTO_ID \
    --member="serviceAccount:rag-portfolio-sa@TU_PROYECTO_ID.iam.gserviceaccount.com" \
    --role="roles/secretmanager.secretAccessor"
  ```

---

## 7. Secret Manager (3 secretos — dentro del Always Free Tier)

- [ ] Generar un `ADMIN_API_TOKEN` aleatorio:
  ```bash
  python3 -c "import secrets; print(secrets.token_urlsafe(32))"
  ```
- [ ] Crear los 3 secretos en **Google Secret Manager**:
  ```bash
  printf '%s' "TU_GOOGLE_API_KEY" | gcloud secrets create GOOGLE_API_KEY --data-file=-
  printf '%s' "TU_ADMIN_API_TOKEN" | gcloud secrets create ADMIN_API_TOKEN --data-file=-
  printf '%s' "TU_SUPABASE_POOLER_DATABASE_URL" | gcloud secrets create DATABASE_URL --data-file=-
  ```

---

## 8. Despliegue en Google Cloud Run (`us-central1`)

- [ ] Ejecutar el deploy en **`us-central1`** (región elegible para Always Free Tier):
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
    --set-env-vars "PORTFOLIO_OWNER_NAME=Tu Nombre,GEMINI_MODEL=gemini-2.5-flash-lite,GEMINI_EMBEDDING_MODEL=gemini-embedding-001,STORAGE_BACKEND=gcs,GCS_BUCKET_NAME=TU_BUCKET_UNICO_PORTFOLIO,CORS_ORIGINS=https://tuportfolio.com,MAX_REQUESTS_PER_IP=20,MAX_TOKENS_PER_IP=25000,RATE_LIMIT_WINDOW_HOURS=24,CHUNK_SIZE=1000,CHUNK_OVERLAP=200" \
    --set-secrets "GOOGLE_API_KEY=GOOGLE_API_KEY:latest,ADMIN_API_TOKEN=ADMIN_API_TOKEN:latest,DATABASE_URL=DATABASE_URL:latest"
  ```

---

## 9. Optimizaciones extra recomendadas (Ahorro + Evitar pausa de Supabase)

- [ ] **Evitar que Supabase Free se pause tras 7 días sin actividad**:
  - Crear un job gratuito en **Cloud Scheduler** (Always Free incluye 3 jobs) que haga `GET /health` cada 3 días:
    ```bash
    gcloud scheduler jobs create http keep-supabase-awake \
      --location=us-central1 \
      --schedule="0 12 * * 1,4" \
      --uri="https://TU_URL_CLOUD_RUN/health" \
      --http-method=GET \
      --headers="Authorization=Bearer TU_ADMIN_API_TOKEN" \
      --attempt-deadline=60s
    ```
- [ ] **Limpiar imágenes viejas en Artifact Registry (para no pasar el límite gratis de 500 MB)**:
  - Cada vez que hacés `--source .`, Cloud Build sube una imagen al repositorio `cloud-run-source-deploy` en Artifact Registry.
  - En **Artifact Registry → `cloud-run-source-deploy` → Edit repository → Cleanup policies**, agregar una política para **conservar solo la última versión (o las últimas 2)** y borrar automáticamente las anteriores.

---

## 10. Verificación Post-Despliegue e Indexación Inicial

- [ ] Verificar `/health` (debe responder `"status": "ok"` y `"database": "connected"`):
  ```bash
  curl https://TU_URL_CLOUD_RUN/health \
    -H "Authorization: Bearer TU_ADMIN_API_TOKEN"
  ```
- [ ] Subir tus documentos (CV en PDF, proyectos en CSV/TXT/HTML) con `/add-resource`:
  ```bash
  curl -X POST "https://TU_URL_CLOUD_RUN/add-resource" \
    -H "Authorization: Bearer TU_ADMIN_API_TOKEN" \
    -F "resource_type=pdf" \
    -F "file=@./mi_cv.pdf"
  ```
- [ ] Probar una consulta pública en `/chat`:
  ```bash
  curl -X POST "https://TU_URL_CLOUD_RUN/chat" \
    -H "Content-Type: application/json" \
    -d '{"question": "¿Cuál es tu experiencia laboral más reciente?"}'
  ```
- [ ] Configurar la URL de Cloud Run en tu frontend en **React** (`VITE_RAG_API_URL`) y confirmar que `CORS_ORIGINS` incluya el dominio exacto de tu portfolio.
