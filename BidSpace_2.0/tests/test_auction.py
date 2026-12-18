"""Acceptance and regression tests. Run: python -m unittest discover -s tests -v"""
import os
import tempfile
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
os.environ["AUCTION_DB"] = str(Path(tmp.name)/"test.db")
os.environ["BIDSPACE_DEMO"] = "1"
import main

class BidSpaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client=TestClient(main.app)
        cls.client.__enter__()
    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None,None,None)
        tmp.cleanup()
    def setUp(self):
        self.client.cookies.clear()
    def login(self, role):
        self.client.cookies.clear()
        r=self.client.post("/api/login",json={"email":role+"@demo.local","password":"Demo12345!"})
        self.assertEqual(r.status_code,200,r.text)
        return r.json()
    def new_lot(self):
        self.login("seller")
        r=self.client.post("/api/lots",json={"title":"Тестовый лот", "description":"Достаточно длинное описание",
                "category":"Техника","start_price":10000,"hours":1,"demo_minutes":1})
        self.assertEqual(r.status_code,200,r.text)
        return r.json()["id"]
    def approve(self,lid):
        self.login("expert")
        r=self.client.post(f"/api/lots/{lid}/review",json={"approve":True})
        self.assertEqual(r.status_code,200,r.text)
    def test_01_health_and_catalog(self):
        self.assertEqual(self.client.get("/api/health").json()["status"],"ok")
        self.assertTrue(len(self.client.get("/api/lots").json())>=3)
    def test_02_registration_and_duplicate(self):
        payload={"name":"Tester","email":"test@local.test","password":"TestPass123!","role":"buyer"}
        self.assertEqual(self.client.post("/api/register",json=payload).status_code,200)
        self.assertEqual(self.client.get("/api/me").json()["role"],"buyer")
        self.assertEqual(self.client.post("/api/register",json=payload).status_code,409)
    def test_03_wrong_password_and_logout(self):
        self.assertEqual(self.client.post("/api/login",json={"email":"buyer@demo.local","password":"wrongwrong"}).status_code,401)
        self.login("buyer")
        self.assertEqual(self.client.post("/api/logout").status_code,200)
        self.assertEqual(self.client.get("/api/me").status_code,401)
    def test_04_privilege_escalation_denied(self):
        self.assertEqual(self.client.post("/api/register",json={"name":"X","email":"x@local.test","password":"TestPass123!","role":"admin"}).status_code,400)
        self.login("buyer")
        self.assertEqual(self.client.get("/api/moderation").status_code,403)
        self.assertEqual(self.client.get("/api/admin").status_code,403)
    def test_05_pending_visibility_and_creation_permissions(self):
        lid=self.new_lot()
        self.assertEqual(self.client.get(f"/api/lots/{lid}").json()["status"],"pending")
        self.assertNotIn(lid,[x["id"] for x in self.client.get("/api/lots").json()])
        self.login("buyer")
        self.assertEqual(self.client.get(f"/api/lots/{lid}").status_code,404)
        self.assertEqual(self.client.post("/api/lots",json={"title":"Новый лот","description":"Описание товара","category":"Техника","start_price":1000,"hours":1}).status_code,403)
    def test_06_review_and_open(self):
        lid=self.new_lot()
        self.approve(lid)
        self.assertIn(lid,[x["id"] for x in self.client.get("/api/lots").json()])
        self.assertEqual(self.client.post(f"/api/lots/{lid}/review",json={"approve":True}).status_code,409)
    def test_07_rejection_reason(self):
        lid=self.new_lot()
        self.login("expert")
        self.assertEqual(self.client.post(f"/api/lots/{lid}/review",json={"approve":False}).status_code,400)
        self.assertEqual(self.client.post(f"/api/lots/{lid}/review",json={"approve":False,"note":"Нет подтверждения состояния"}).status_code,200)
        self.login("seller")
        self.assertEqual(self.client.get(f"/api/lots/{lid}").json()["status"],"rejected")
    def test_08_unauthorized_bid(self):
        lid=self.new_lot()
        self.approve(lid)
        self.client.cookies.clear()
        self.assertEqual(self.client.post(f"/api/lots/{lid}/bids",json={"amount":11000}).status_code,401)
    def test_09_own_and_low_bid_rejected(self):
        lid=self.new_lot()
        self.approve(lid)
        self.login("seller")
        self.assertEqual(self.client.post(f"/api/lots/{lid}/bids",json={"amount":11000}).status_code,400)
        self.login("buyer")
        self.assertEqual(self.client.post(f"/api/lots/{lid}/bids",json={"amount":10000}).status_code,400)
    def test_10_bid_history_and_websocket(self):
        lid=self.new_lot()
        self.approve(lid)
        self.login("buyer")
        with self.client.websocket_connect("/ws/auctions") as ws:
            self.assertEqual(ws.receive_json()["type"],"connected")
            self.assertEqual(self.client.post(f"/api/lots/{lid}/bids",json={"amount":12000}).status_code,200)
            self.assertEqual(ws.receive_json(),{"type":"lots_changed","lot_id":lid})
        data=self.client.get(f"/api/lots/{lid}").json()
        self.assertEqual(data["price"],12000)
        self.assertEqual(data["bids"][0]["amount"],12000)
    def test_11_same_price_concurrent(self):
        lid=self.new_lot()
        self.approve(lid)
        self.login("buyer")
        token=self.client.cookies.get("session")
        def send():
            with TestClient(main.app) as c:
                return c.post(f"/api/lots/{lid}/bids",json={"amount":14000},headers={"Cookie":"session="+token}).status_code
        with ThreadPoolExecutor(max_workers=2) as executor:
            result=list(executor.map(lambda _:send(),range(2)))
        self.assertEqual(sorted(result),[200,400])
        self.assertEqual(len(self.client.get(f"/api/lots/{lid}").json()["bids"]),1)
    def test_12_winner_and_end(self):
        lid=self.new_lot()
        self.approve(lid)
        buyer=self.login("buyer")
        self.assertEqual(self.client.post(f"/api/lots/{lid}/bids",json={"amount":15000}).status_code,200)
        with main.connect() as db:
            db.execute("UPDATE lots SET ends=? WHERE id=?",(main.now()-1,lid))
        data=self.client.get(f"/api/lots/{lid}").json()
        self.assertTrue(data["closed"])
        self.assertEqual(data["winner"],buyer["name"])
        self.assertEqual(self.client.post(f"/api/lots/{lid}/bids",json={"amount":16000}).status_code,400)
        self.assertTrue(any(x["lot_id"]==lid and x["won"] for x in self.client.get("/api/dashboard").json()["bids"]))
    def test_13_admin_audit_and_dashboard(self):
        lid=self.new_lot()
        self.approve(lid)
        self.login("admin")
        data=self.client.get("/api/admin").json()
        self.assertTrue(any(x["lot_id"]==lid and x["action"]=="approved" for x in data["audit"]))
        self.assertNotIn("password",data["users"][0])
    def test_14_persistence(self):
        lid=self.new_lot()
        main.init_db()
        self.assertEqual(self.client.get(f"/api/lots/{lid}").json()["id"],lid)
    def test_15_hash_and_cookie(self):
        self.login("buyer")
        with main.connect() as db:
            password=db.execute("SELECT password FROM users WHERE email='buyer@demo.local'").fetchone()[0]
        self.assertNotEqual(password,"Demo12345!")
        self.assertIn(":",password)
    def test_16_validation(self):
        self.login("seller")
        r=self.client.post("/api/lots",json={"title":"Новый лот","description":"Описание товара","category":"Техника","start_price":0,"hours":1})
        self.assertEqual(r.status_code,422)
        r=self.client.post("/api/lots",json={"title":"Новый лот","description":"Описание товара","category":"Техника","start_price":1000,"hours":1,"image":"javascript:alert(1)"})
        self.assertEqual(r.status_code,400)

if __name__=="__main__":
    unittest.main(verbosity=2)
