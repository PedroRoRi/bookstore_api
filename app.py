"""Readify Bookstore API - API RESTful de libros y autores (Flask).

Los datos viven en memoria (suficiente para el ejercicio). Para producción real
se reemplazaría `Store` por una base de datos.
"""
import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone

from flask import Flask, Response, g, jsonify, request, send_file
from werkzeug.exceptions import HTTPException

VERSION = "1.0.0"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MAX_YEAR = datetime.now(timezone.utc).year + 1

logger = logging.getLogger("bookstore")


# --------------------------------------------------------------------------- #
# Almacenamiento en memoria
# --------------------------------------------------------------------------- #
class Store:
    def __init__(self, seed=True):
        self.lock = threading.Lock()
        self.authors = {}
        self.books = {}
        self._next_book_id = 1
        if seed:
            self._seed()

    def _seed(self):
        for i, (name, country) in enumerate(
            [
                ("Gabriel García Márquez", "Colombia"),
                ("Mario Vargas Llosa", "Perú"),
                ("Isabel Allende", "Chile"),
            ],
            start=1,
        ):
            self.authors[i] = {"id": i, "name": name, "country": country}
        self.add_book(
            {"title": "Cien años de soledad", "author_id": 1, "year": 1967,
             "isbn": "9780307474728", "price": 59.9}
        )
        self.add_book(
            {"title": "La ciudad y los perros", "author_id": 2, "year": 1963,
             "isbn": None, "price": 45.0}
        )

    def add_book(self, data):
        book = {
            "id": self._next_book_id,
            "title": data["title"],
            "author_id": data["author_id"],
            "year": data.get("year"),
            "isbn": data.get("isbn"),
            "price": data.get("price"),
        }
        self.books[book["id"]] = book
        self._next_book_id += 1  # los ids no se reutilizan tras un DELETE
        return book


# --------------------------------------------------------------------------- #
# Validación
# --------------------------------------------------------------------------- #
BOOK_FIELDS = {"title", "author_id", "year", "isbn", "price"}


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate_book(payload, store, partial=False):
    """Devuelve una lista de errores [{field, message}]; vacía si es válido."""
    if not isinstance(payload, dict):
        return [{"field": "body", "message": "El cuerpo debe ser un objeto JSON"}]

    errors = []
    for field in sorted(set(payload) - BOOK_FIELDS):
        errors.append({"field": field, "message": "Campo no permitido"})

    if partial and not (set(payload) & BOOK_FIELDS):
        errors.append({"field": "body", "message": "Envía al menos un campo a modificar"})

    def required(name):
        if name not in payload:
            if not partial:
                errors.append({"field": name, "message": "Campo obligatorio"})
            return False
        return True

    if required("title"):
        t = payload["title"]
        if not isinstance(t, str) or not t.strip():
            errors.append({"field": "title", "message": "Debe ser un texto no vacío"})
        elif len(t) > 200:
            errors.append({"field": "title", "message": "Máximo 200 caracteres"})

    if required("author_id"):
        a = payload["author_id"]
        if not _is_int(a):
            errors.append({"field": "author_id", "message": "Debe ser un entero"})
        elif a not in store.authors:
            errors.append({"field": "author_id", "message": "El autor no existe"})

    if "year" in payload and payload["year"] is not None:
        y = payload["year"]
        if not _is_int(y) or not (0 < y <= MAX_YEAR):
            errors.append({"field": "year", "message": f"Debe ser un año entre 1 y {MAX_YEAR}"})

    if "price" in payload and payload["price"] is not None:
        p = payload["price"]
        if not _is_number(p) or p < 0:
            errors.append({"field": "price", "message": "Debe ser un número mayor o igual a 0"})

    if "isbn" in payload and payload["isbn"] is not None:
        i = payload["isbn"]
        if not isinstance(i, str) or not (10 <= len(i) <= 17):
            errors.append({"field": "isbn", "message": "Debe ser un texto de 10 a 17 caracteres"})

    return errors


def error_response(status, code, message, details=None):
    body = {"error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    return jsonify(body), status


# --------------------------------------------------------------------------- #
# Métricas y logging
# --------------------------------------------------------------------------- #
class Metrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.started_at = time.time()
        self.total = 0
        self.by_status = {}
        self.by_route = {}
        self.total_duration_ms = 0.0

    def record(self, route, status, duration_ms):
        with self.lock:
            self.total += 1
            self.total_duration_ms += duration_ms
            key = f"{status // 100}xx"
            self.by_status[key] = self.by_status.get(key, 0) + 1
            self.by_route[route] = self.by_route.get(route, 0) + 1

    def snapshot(self):
        with self.lock:
            avg = self.total_duration_ms / self.total if self.total else 0.0
            return {
                "uptime_seconds": round(time.time() - self.started_at, 1),
                "requests_total": self.total,
                "requests_by_status": dict(self.by_status),
                "requests_by_route": dict(self.by_route),
                "avg_duration_ms": round(avg, 2),
            }


def configure_logging():
    if logger.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    logger.setLevel(os.environ.get("LOG_LEVEL", "INFO").upper())
    logger.propagate = False


# --------------------------------------------------------------------------- #
# Aplicación
# --------------------------------------------------------------------------- #
def create_app(seed=True):
    configure_logging()
    app = Flask(__name__)
    app.json.ensure_ascii = False
    app.json.sort_keys = False
    store = Store(seed=seed)
    metrics = Metrics()

    # ---- Hooks de supervisión: un log JSON por petición + métricas ---------- #
    @app.before_request
    def _start_timer():
        g.start = time.perf_counter()
        g.request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]

    @app.after_request
    def _log_request(response):
        duration_ms = (time.perf_counter() - g.start) * 1000
        route = f"{request.method} {request.url_rule.rule if request.url_rule else 'unmatched'}"
        metrics.record(route, response.status_code, duration_ms)
        response.headers["X-Request-ID"] = g.request_id
        logger.info(json.dumps({
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "request_id": g.request_id,
            "method": request.method,
            "path": request.path,
            "status": response.status_code,
            "duration_ms": round(duration_ms, 2),
        }, ensure_ascii=False))
        return response

    # ---- Errores en formato JSON uniforme ---------------------------------- #
    @app.errorhandler(HTTPException)
    def _http_error(e):
        codes = {400: "bad_request", 404: "not_found", 405: "method_not_allowed",
                 415: "unsupported_media_type"}
        return error_response(e.code, codes.get(e.code, "http_error"), e.description)

    @app.errorhandler(Exception)
    def _unexpected(e):
        logger.exception("Error no controlado")
        return error_response(500, "internal_error", "Error interno del servidor")

    def json_body():
        data = request.get_json(silent=True)
        if data is None:
            return None, error_response(
                400, "invalid_json", "El cuerpo debe ser JSON válido (Content-Type: application/json)")
        return data, None

    def get_book_or_404(book_id):
        book = store.books.get(book_id)
        if book is None:
            return None, error_response(404, "not_found", f"No existe el libro con id {book_id}")
        return book, None

    # ---- Salud, métricas y documentación ----------------------------------- #
    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "version": VERSION,
                        "uptime_seconds": metrics.snapshot()["uptime_seconds"]})

    @app.get("/metrics")
    def metrics_view():
        return jsonify(metrics.snapshot())

    @app.get("/openapi.yaml")
    def openapi_spec():
        return send_file(os.path.join(BASE_DIR, "openapi.yaml"), mimetype="application/yaml")

    @app.get("/docs")
    def docs():
        html = """<!doctype html><html><head><meta charset="utf-8"><title>Readify API docs</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.17.14/swagger-ui.css"></head>
<body><div id="ui"></div>
<script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.17.14/swagger-ui-bundle.js"></script>
<script>SwaggerUIBundle({url: "/openapi.yaml", dom_id: "#ui"});</script></body></html>"""
        return Response(html, mimetype="text/html")

    # ---- Autores ------------------------------------------------------------ #
    @app.get("/authors")
    def list_authors():
        return jsonify(list(store.authors.values()))

    # ---- Libros ------------------------------------------------------------- #
    @app.get("/books")
    def list_books():
        books = list(store.books.values())
        author_id = request.args.get("author_id")
        if author_id is not None:
            if not author_id.isdigit():
                return error_response(400, "validation_error", "Parámetro inválido",
                                      [{"field": "author_id", "message": "Debe ser un entero"}])
            books = [b for b in books if b["author_id"] == int(author_id)]
        return jsonify(books)

    @app.post("/books")
    def create_book():
        data, err = json_body()
        if err:
            return err
        with store.lock:
            errors = validate_book(data, store)
            if errors:
                return error_response(400, "validation_error", "Los datos enviados no son válidos", errors)
            book = store.add_book(data)
        resp = jsonify(book)
        resp.status_code = 201
        resp.headers["Location"] = f"/books/{book['id']}"
        return resp

    @app.get("/books/<int:book_id>")
    def get_book(book_id):
        book, err = get_book_or_404(book_id)
        return err if err else jsonify(book)

    @app.put("/books/<int:book_id>")
    def replace_book(book_id):
        data, err = json_body()
        if err:
            return err
        with store.lock:
            book, err = get_book_or_404(book_id)
            if err:
                return err
            errors = validate_book(data, store)
            if errors:
                return error_response(400, "validation_error", "Los datos enviados no son válidos", errors)
            updated = {"id": book_id, "title": data["title"], "author_id": data["author_id"],
                       "year": data.get("year"), "isbn": data.get("isbn"), "price": data.get("price")}
            store.books[book_id] = updated
        return jsonify(updated)

    @app.patch("/books/<int:book_id>")
    def patch_book(book_id):
        data, err = json_body()
        if err:
            return err
        with store.lock:
            book, err = get_book_or_404(book_id)
            if err:
                return err
            errors = validate_book(data, store, partial=True)
            if errors:
                return error_response(400, "validation_error", "Los datos enviados no son válidos", errors)
            book.update(data)
        return jsonify(book)

    @app.delete("/books/<int:book_id>")
    def delete_book(book_id):
        with store.lock:
            book, err = get_book_or_404(book_id)
            if err:
                return err
            del store.books[book_id]
        return "", 204

    return app


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    create_app().run(host="0.0.0.0", port=port)
