import os
import unittest

import yaml

from app import create_app

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class BookstoreApiTests(unittest.TestCase):
    def setUp(self):
        self.client = create_app(seed=True).test_client()

    # --- Salud y operaciones ------------------------------------------------
    def test_health(self):
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["status"], "ok")
        self.assertIn("X-Request-ID", r.headers)

    def test_metrics_count_requests(self):
        self.client.get("/books")
        self.client.get("/books/999")
        m = self.client.get("/metrics").get_json()
        self.assertGreaterEqual(m["requests_total"], 2)
        self.assertEqual(m["requests_by_status"]["4xx"], 1)

    # --- Flujo CRUD ----------------------------------------------------------
    def test_crud_flow(self):
        r = self.client.post("/books", json={"title": "El Aleph", "author_id": 1, "price": 39.5})
        self.assertEqual(r.status_code, 201)
        book = r.get_json()
        self.assertEqual(r.headers["Location"], f"/books/{book['id']}")

        r = self.client.get(f"/books/{book['id']}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["title"], "El Aleph")

        r = self.client.put(f"/books/{book['id']}",
                            json={"title": "El Aleph (2a ed.)", "author_id": 1, "price": 45})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["price"], 45)

        r = self.client.patch(f"/books/{book['id']}", json={"price": 49.9})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["title"], "El Aleph (2a ed.)")

        self.assertEqual(self.client.delete(f"/books/{book['id']}").status_code, 204)
        self.assertEqual(self.client.get(f"/books/{book['id']}").status_code, 404)

    def test_ids_are_not_reused(self):
        first = self.client.post("/books", json={"title": "A", "author_id": 1}).get_json()["id"]
        self.client.delete(f"/books/{first}")
        second = self.client.post("/books", json={"title": "B", "author_id": 1}).get_json()["id"]
        self.assertGreater(second, first)

    # --- Validación ----------------------------------------------------------
    def test_missing_required_fields(self):
        r = self.client.post("/books", json={"year": 2000})
        self.assertEqual(r.status_code, 400)
        err = r.get_json()["error"]
        self.assertEqual(err["code"], "validation_error")
        fields = {d["field"] for d in err["details"]}
        self.assertEqual(fields, {"title", "author_id"})

    def test_invalid_values(self):
        r = self.client.post("/books", json={"title": " ", "author_id": 999, "price": -1,
                                             "year": "x", "isbn": "123", "extra": 1})
        fields = {d["field"] for d in r.get_json()["error"]["details"]}
        self.assertEqual(fields, {"title", "author_id", "price", "year", "isbn", "extra"})

    def test_invalid_json(self):
        r = self.client.post("/books", data="no es json", content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["error"]["code"], "invalid_json")

    def test_patch_requires_a_field(self):
        r = self.client.patch("/books/1", json={})
        self.assertEqual(r.status_code, 400)

    def test_put_requires_full_payload(self):
        r = self.client.put("/books/1", json={"title": "Solo título"})
        self.assertEqual(r.status_code, 400)

    # --- Errores y listados ----------------------------------------------------
    def test_not_found_and_method_not_allowed(self):
        self.assertEqual(self.client.get("/books/999").status_code, 404)
        self.assertEqual(self.client.put("/books/999", json={"title": "x", "author_id": 1}).status_code, 404)
        self.assertEqual(self.client.delete("/books/999").status_code, 404)
        r = self.client.delete("/books")
        self.assertEqual(r.status_code, 405)
        self.assertEqual(r.get_json()["error"]["code"], "method_not_allowed")
        self.assertEqual(self.client.get("/nada").status_code, 404)

    def test_list_authors_and_filter_books(self):
        authors = self.client.get("/authors").get_json()
        self.assertEqual(len(authors), 3)
        books = self.client.get("/books?author_id=1").get_json()
        self.assertTrue(all(b["author_id"] == 1 for b in books))
        self.assertEqual(self.client.get("/books?author_id=abc").status_code, 400)

    # --- La especificación documenta todo lo implementado ----------------------
    def test_openapi_covers_all_routes(self):
        with open(os.path.join(ROOT, "openapi.yaml"), encoding="utf-8") as f:
            spec = yaml.safe_load(f)
        documented = {(p, m.upper()) for p, ops in spec["paths"].items()
                      for m in ops if m in {"get", "post", "put", "patch", "delete"}}
        app = create_app()
        implemented = set()
        for rule in app.url_map.iter_rules():
            if rule.endpoint in {"static", "docs", "openapi_spec"}:
                continue
            path = rule.rule.replace("<int:book_id>", "{id}")
            for m in rule.methods - {"HEAD", "OPTIONS"}:
                implemented.add((path, m))
        self.assertEqual(implemented, documented)


if __name__ == "__main__":
    unittest.main()
