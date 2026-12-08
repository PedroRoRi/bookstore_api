# Readify Bookstore API

API RESTful para gestionar libros y autores de **Readify Ltd.**, con documentación OpenAPI,
pruebas automatizadas (pytest + Postman/Newman), pipeline CI/CD en GitHub Actions y
monitorización básica. Hecha con Python + Flask; los datos viven en memoria.

## Endpoints

| Método | URI | Descripción | Éxito | Errores |
|---|---|---|---|---|
| GET | `/books` | Listar libros (filtro opcional `?author_id=`) | 200 | 400 |
| POST | `/books` | Añadir un libro | 201 + `Location` | 400 |
| GET | `/books/{id}` | Recuperar un libro | 200 | 404 |
| PUT | `/books/{id}` | Reemplazar un libro (completo) | 200 | 400, 404 |
| PATCH | `/books/{id}` | Modificar campos concretos | 200 | 400, 404 |
| DELETE | `/books/{id}` | Eliminar un libro | 204 | 404 |
| GET | `/authors` | Listar autores | 200 | - |
| GET | `/health` | Estado de la API | 200 | - |
| GET | `/metrics` | Contadores de peticiones | 200 | - |
| GET | `/docs` · `/openapi.yaml` | Swagger UI y especificación | 200 | - |

Libro: `{ "id", "title" (obligatorio), "author_id" (obligatorio, debe existir), "year", "isbn", "price" }`.

## Decisiones de diseño

- **Recursos como sustantivos en plural** (`/books`, `/authors`) y el id en la URI (`/books/{id}`); la acción la da el verbo HTTP.
- **Códigos de estado coherentes**: `201` + cabecera `Location` al crear, `204` sin cuerpo al borrar, `400` datos inválidos, `404` recurso inexistente, `405` método no permitido.
- **Formato de error único** en todos los casos, incluidos 404/405/500:
  `{"error": {"code": "validation_error", "message": "...", "details": [{"field": "title", "message": "Campo obligatorio"}]}}`
- **PUT vs PATCH**: PUT reemplaza el recurso (exige `title` y `author_id`); PATCH cambia solo lo enviado.
- **Validación estricta**: se rechazan campos desconocidos, tipos incorrectos y autores inexistentes.
- **Los ids no se reutilizan** tras un DELETE, para que un id viejo nunca apunte a otro libro.
- **Sin estado compartido entre procesos**: al ser memoria, se ejecuta con 1 worker de gunicorn (varios hilos). Los datos se reinician al reiniciar el servicio. Para producción real se sustituye la clase `Store` por una base de datos.

## Ejecutar en local

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py            # http://localhost:10000
```

Documentación interactiva: http://localhost:10000/docs

## Pruebas

**Unitarias** (flujo CRUD, validación, errores, y que OpenAPI documente todas las rutas):

```bash
python -m pytest -q
```

**Postman / Newman** (con el servidor corriendo en otra terminal):

```bash
npm install -g newman
newman run postman/bookstore.postman_collection.json -e postman/local.postman_environment.json
```

La colección cubre: health, listar autores y libros, el flujo **crear → recuperar → actualizar (PUT y PATCH) → eliminar → comprobar 404**, y dos errores de validación (campos obligatorios ausentes y autor inexistente). Para usarla en la app de Postman, impórtala junto con el entorno `Local`.

Para probar un despliegue: `newman run ... --env-var "baseUrl=https://tu-servicio.onrender.com"`.

## CI/CD (GitHub Actions)

Archivo: `.github/workflows/ci.yml`

| Evento | Qué ocurre |
|---|---|
| `pull_request` | Job **test**: instalar dependencias → pytest → arrancar la API → Newman |
| `push` a `master`/`main` (merge) | **test** y, si pasa, job **deploy**: dispara el deploy hook de Render y hace un smoke test a `/health` |

Configuración del despliegue en Render:

1. Crea un *Web Service* en render.com desde este repositorio (`render.yaml` ya define build, start y health check; `autoDeploy: false`).
2. En Render, copia el **Deploy Hook** del servicio y guárdalo en GitHub: *Settings > Secrets and variables > Actions > Secrets* con el nombre `RENDER_DEPLOY_HOOK`.
3. Guarda la URL pública en *Variables* con el nombre `API_URL` (por ejemplo `https://readify-bookstore-api.onrender.com`).

Si faltan el secreto o la variable, esos pasos se omiten con un aviso y no rompen el pipeline.
Recomendado: en *Settings > Branches* exige que el job **test** pase antes de fusionar.

## Monitorización y registro

- **Logs JSON por petición** (stdout, listos para Render): `ts`, `request_id`, `method`, `path`, `status`, `duration_ms`.
- **`X-Request-ID`**: se acepta del cliente o se genera, y se devuelve en cada respuesta para rastrear una petición en los logs.
- **`GET /health`**: estado, versión y uptime. Sirve de health check de Render y para monitores de uptime (UptimeRobot, etc.).
- **`GET /metrics`**: total de peticiones, por clase de estado (2xx/4xx/5xx), por ruta y duración media desde el arranque.
- Nivel de log configurable: variable de entorno `LOG_LEVEL` (por defecto `INFO`).
- Los errores inesperados se registran con traza y responden `500` en el formato estándar.

## Estructura

```
app.py                 API, validación, logging y métricas
openapi.yaml           especificación OpenAPI 3.0
tests/test_api.py      pruebas unitarias (pytest)
postman/               colección y entorno para Postman/Newman
.github/workflows/     pipeline CI/CD
Procfile, render.yaml  arranque y despliegue en Render
```
