"""BidSpace: учебный прототип онлайн-аукционов; FastAPI + SQLite."""
import asyncio
import hashlib
import hmac
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("AUCTION_DB", str(ROOT / "auction.db")))
DEMO = os.environ.get("BIDSPACE_DEMO", "0") == "1"
CATEGORIES = ("Техника", "Одежда", "Коллекции", "Другое")
ROLES = ("buyer", "seller", "expert", "admin")
app = FastAPI(title="BidSpace — учебный аукцион", version="2.0.0")
clients = set()

def now():
    return int(datetime.now(timezone.utc).timestamp())

@contextmanager
def connect():
    db = sqlite3.connect(DB, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with db:
            yield db
    finally:
        db.close()

def password_digest(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260000).hex()
    return f"{salt}:{digest}"

def init_db():
    with connect() as db:
        db.executescript("""
          CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'seller');
          CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY, user_id INTEGER REFERENCES users(id), expires INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS lots (
            id INTEGER PRIMARY KEY, seller_id INTEGER REFERENCES users(id),
            title TEXT NOT NULL, description TEXT NOT NULL, category TEXT NOT NULL,
            image TEXT NOT NULL, start_price INTEGER NOT NULL, price INTEGER NOT NULL,
            ends INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            duration_seconds INTEGER NOT NULL DEFAULT 3600,
            review_note TEXT NOT NULL DEFAULT '', reviewed_by INTEGER REFERENCES users(id));
          CREATE TABLE IF NOT EXISTS bids (
            id INTEGER PRIMARY KEY, lot_id INTEGER REFERENCES lots(id),
            user_id INTEGER REFERENCES users(id), amount INTEGER NOT NULL, created INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY, actor_id INTEGER REFERENCES users(id),
            lot_id INTEGER REFERENCES lots(id), action TEXT NOT NULL, created INTEGER NOT NULL);
          CREATE INDEX IF NOT EXISTS idx_bids_lot ON bids(lot_id, id);
          CREATE INDEX IF NOT EXISTS idx_bids_user ON bids(user_id);
        """)
        # Additive migration: preserve old users and previously published lots.
        cols = {r["name"] for r in db.execute("PRAGMA table_info(users)")}
        if "role" not in cols:
            db.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'seller'")
        cols = {r["name"] for r in db.execute("PRAGMA table_info(lots)")}
        for name, spec in (
            ("status", "TEXT NOT NULL DEFAULT 'approved'"),
            ("duration_seconds", "INTEGER NOT NULL DEFAULT 3600"),
            ("review_note", "TEXT NOT NULL DEFAULT ''"),
            ("reviewed_by", "INTEGER REFERENCES users(id)"),
        ):
            if name not in cols:
                db.execute(f"ALTER TABLE lots ADD COLUMN {name} {spec}")
        if DEMO:
            seed_demo(db)

def seed_demo(db):
    if db.execute("SELECT id FROM users WHERE email='seller@demo.local'").fetchone():
        return
    demo_ids = {}
    for name, email, role in [
        ("Аян — продавец", "seller", "seller"), ("Дана — покупатель", "buyer", "buyer"),
        ("Эксперт BidSpace", "expert", "expert"), ("Администратор", "admin", "admin"),
    ]:
        demo_ids[role] = db.execute(
            "INSERT INTO users(name,email,password,role) VALUES(?,?,?,?)",
            (name, email+"@demo.local", password_digest("Demo12345!"), role)).lastrowid
    for title, desc, category, image, price, seconds, status in [
        ("Винтажная фотокамера", "Механическая камера для коллекции. Указанное состояние проверено в рамках демо.", "Техника", "📷", 28000, 86400, "approved"),
        ("Коллекционные часы", "Часы в оригинальном футляре. Учебный демонстрационный лот.", "Коллекции", "⌚", 42000, 172800, "approved"),
        ("Игровая приставка", "Комплект с контроллером. Описание для демонстрации торгов.", "Техника", "🎮", 35000, 10800, "approved"),
        ("Редкая виниловая пластинка", "Учебный лот ожидает подтверждения экспертом.", "Коллекции", "💿", 12000, 86400, "pending"),
    ]:
        db.execute("""INSERT INTO lots(seller_id,title,description,category,image,start_price,price,ends,status,duration_seconds)
          VALUES(?,?,?,?,?,?,?,?,?,?)""", (demo_ids["seller"], title, desc, category, image, price, price,
                now()+seconds if status=="approved" else 0, status, seconds))

init_db()
app.mount("/static", StaticFiles(directory=ROOT/"static"), name="static")

@app.get("/")
def index():
    return FileResponse(ROOT/"static"/"index.html")

@app.get("/api/config")
def config():
    return {"demo": DEMO, "version": "2.0.0", "server_time": now()}

class Credentials(BaseModel):
    email: str = Field(min_length=5, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(default="", max_length=60)
    role: str = "buyer"

def current_user(request, db):
    row = db.execute("""SELECT u.id,u.name,u.email,u.role FROM users u JOIN sessions s
       ON s.user_id=u.id WHERE s.token=? AND s.expires>?""",
       (request.cookies.get("session",""), now())).fetchone()
    return dict(row) if row else None

def identity(request, db, roles=None):
    user = current_user(request, db)
    if not user:
        raise HTTPException(401,"Сначала войдите в аккаунт")
    if roles and user["role"] not in roles:
        raise HTTPException(403,"Недостаточно прав для этого действия")
    return user

def login_cookie(db, response, user_id):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires<=?", (now(),))
    db.execute("INSERT INTO sessions(token,user_id,expires) VALUES(?,?,?)",
               (token,user_id,now()+604800))
    response.set_cookie("session",token,httponly=True,samesite="strict",max_age=604800,
                        secure=os.environ.get("BIDSPACE_HTTPS")=="1")

@app.post("/api/register")
def register(data: Credentials, response: Response):
    name, email = data.name.strip(), data.email.strip().lower()
    if not name or email.count("@") != 1 or not all(email.split("@")):
        raise HTTPException(400,"Укажите имя и корректный email")
    if data.role not in ("buyer","seller"):
        raise HTTPException(400,"При регистрации доступны только продавец и покупатель")
    with connect() as db:
        try:
            uid = db.execute("INSERT INTO users(name,email,password,role) VALUES(?,?,?,?)",
                            (name,email,password_digest(data.password),data.role)).lastrowid
        except sqlite3.IntegrityError:
            raise HTTPException(409,"Этот email уже зарегистрирован")
        login_cookie(db,response,uid)
    return {"id":uid,"name":name,"email":email,"role":data.role}

@app.post("/api/login")
def login(data: Credentials, response: Response):
    with connect() as db:
        u=db.execute("SELECT * FROM users WHERE email=?",(data.email.strip().lower(),)).fetchone()
        if not u or not hmac.compare_digest(password_digest(data.password,u["password"].split(":")[0]),u["password"]):
            raise HTTPException(401,"Неверный email или пароль")
        login_cookie(db,response,u["id"])
        return {k:u[k] for k in ("id","name","email","role")}

@app.post("/api/logout")
def logout(request: Request,response: Response):
    with connect() as db:
        db.execute("DELETE FROM sessions WHERE token=?",(request.cookies.get("session",""),))
    response.delete_cookie("session")
    return {"ok":True}

@app.get("/api/me")
def me(request: Request):
    with connect() as db:
        return identity(request,db)

def lot_data(row):
    d=dict(row)
    d["closed"]=d["status"]=="approved" and d["ends"]<=now()
    return d

LOT_SELECT="""SELECT l.*,u.name AS seller,(SELECT COUNT(*) FROM bids WHERE lot_id=l.id) AS bid_count
             FROM lots l JOIN users u ON u.id=l.seller_id"""

def load_lot(db, lot_id):
    row=db.execute(LOT_SELECT+" WHERE l.id=?",(lot_id,)).fetchone()
    if not row:
        raise HTTPException(404,"Лот не найден")
    return row

def audit(db, uid, lid, action):
    db.execute("INSERT INTO audit_log(actor_id,lot_id,action,created) VALUES(?,?,?,?)",
               (uid,lid,action,now()))

async def broadcast(lot_id):
    # Only a public invalidation signal: no confidential lot data sent to anonymous sockets.
    for ws in list(clients):
        try:
            await asyncio.wait_for(ws.send_json({"type":"lots_changed","lot_id":lot_id}),timeout=1)
        except Exception:
            clients.discard(ws)

@app.websocket("/ws/auctions")
async def websocket(ws: WebSocket):
    await ws.accept()
    clients.add(ws)
    try:
        await ws.send_json({"type":"connected"})
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        clients.discard(ws)

@app.get("/api/lots")
def list_lots():
    with connect() as db:
        return [lot_data(r) for r in db.execute(LOT_SELECT+" WHERE l.status='approved' ORDER BY l.id DESC")]

@app.get("/api/lots/{lot_id}")
def get_lot(lot_id:int,request:Request):
    with connect() as db:
        row=load_lot(db,lot_id)
        user=current_user(request,db)
        if row["status"]!="approved" and not (user and (user["id"]==row["seller_id"] or user["role"] in ("expert","admin"))):
            raise HTTPException(404,"Лот не найден")
        d=lot_data(row)
        d["bids"]=[dict(b) for b in db.execute("""SELECT b.amount,b.created,u.name,b.user_id
               FROM bids b JOIN users u ON u.id=b.user_id WHERE b.lot_id=? ORDER BY b.amount DESC,b.id DESC""",(lot_id,))]
        d["winner"]=d["bids"][0]["name"] if d["closed"] and d["bids"] else None
        return d

class NewLot(BaseModel):
    title:str=Field(min_length=3,max_length=100)
    description:str=Field(min_length=10,max_length=2000)
    category:str
    image:str=Field(default="📦",max_length=500)
    start_price:int=Field(gt=0,le=100000000)
    hours:int=Field(ge=1,le=720)
    demo_minutes:int|None=Field(default=None,ge=1,le=10)

@app.post("/api/lots")
def create_lot(data:NewLot,request:Request):
    title, desc, image=data.title.strip(),data.description.strip(),data.image.strip() or "📦"
    if len(title)<3 or len(desc)<10 or data.category not in CATEGORIES:
        raise HTTPException(400,"Проверьте название, описание и категорию")
    if image not in ("📦","📷","👟","💿","⌚","🎮") and not image.startswith("https://"):
        raise HTTPException(400,"Для фото нужна ссылка HTTPS")
    if data.demo_minutes is not None and not DEMO:
        raise HTTPException(400,"Короткие торги доступны только в демонстрационном режиме")
    duration=data.demo_minutes*60 if data.demo_minutes is not None else data.hours*3600
    with connect() as db:
        user=identity(request,db,("seller",))
        lid=db.execute("""INSERT INTO lots(seller_id,title,description,category,image,start_price,price,ends,status,duration_seconds)
                   VALUES(?,?,?,?,?,?,?,0,'pending',?)""",
               (user["id"],title,desc,data.category,image,data.start_price,data.start_price,duration)).lastrowid
        audit(db,user["id"],lid,"created")
    return {"id":lid,"status":"pending"}

class Review(BaseModel):
    approve:bool
    note:str=Field(default="",max_length=500)

@app.get("/api/moderation")
def moderation(request:Request):
    with connect() as db:
        identity(request,db,("expert","admin"))
        return [lot_data(r) for r in db.execute(LOT_SELECT+" WHERE l.status='pending' ORDER BY l.id")]

@app.post("/api/lots/{lot_id}/review")
async def review(lot_id:int,data:Review,request:Request):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        user=identity(request,db,("expert","admin"))
        lot=load_lot(db,lot_id)
        if lot["status"]!="pending":
            raise HTTPException(409,"Лот уже проверен")
        if not data.approve and not data.note.strip():
            raise HTTPException(400,"Укажите причину отклонения")
        status="approved" if data.approve else "rejected"
        db.execute("UPDATE lots SET status=?,ends=?,review_note=?,reviewed_by=? WHERE id=?",
                   (status,now()+lot["duration_seconds"] if data.approve else 0,data.note.strip(),user["id"],lot_id))
        audit(db,user["id"],lot_id,status)
    if data.approve:
        await broadcast(lot_id)
    return {"status":status}

class Bid(BaseModel):
    amount:int=Field(gt=0,le=100000000)

@app.post("/api/lots/{lot_id}/bids")
async def bid(lot_id:int,data:Bid,request:Request):
    # One transaction locks writes before reading price, preventing two same-price bids.
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        user=identity(request,db,("buyer","seller"))
        lot=load_lot(db,lot_id)
        if lot["status"]!="approved":
            raise HTTPException(400,"Лот ещё не опубликован")
        if lot["seller_id"]==user["id"]:
            raise HTTPException(400,"Нельзя делать ставки на свой лот")
        if lot["ends"]<=now():
            raise HTTPException(400,"Аукцион завершён")
        if data.amount<=lot["price"]:
            raise HTTPException(400,"Ставка должна быть выше текущей цены")
        db.execute("INSERT INTO bids(lot_id,user_id,amount,created) VALUES(?,?,?,?)",
                   (lot_id,user["id"],data.amount,now()))
        db.execute("UPDATE lots SET price=? WHERE id=?",(data.amount,lot_id))
        audit(db,user["id"],lot_id,"bid")
    await broadcast(lot_id)
    return {"ok":True,"price":data.amount}

@app.get("/api/dashboard")
def dashboard(request:Request):
    with connect() as db:
        u=identity(request,db)
        own=[lot_data(r) for r in db.execute(LOT_SELECT+" WHERE l.seller_id=? ORDER BY l.id DESC",(u["id"],))]
        bids=[dict(r) for r in db.execute("""SELECT b.amount,b.created,l.id AS lot_id,l.title,l.price,l.ends,
            CASE WHEN l.ends<=? AND b.id=(SELECT id FROM bids WHERE lot_id=l.id ORDER BY amount DESC,id DESC LIMIT 1)
              THEN 1 ELSE 0 END AS won FROM bids b JOIN lots l ON l.id=b.lot_id WHERE b.user_id=?
              ORDER BY b.id DESC""",(now(),u["id"]))]
        return {"lots":own,"bids":bids}

@app.get("/api/admin")
def admin(request:Request):
    with connect() as db:
        identity(request,db,("admin",))
        return {"users":[dict(r) for r in db.execute("SELECT id,name,email,role FROM users ORDER BY id")],
                "stats":{table:db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in ("users","lots","bids")},
                "audit":[dict(r) for r in db.execute("""SELECT a.action,a.created,a.lot_id,u.name FROM audit_log a
                    JOIN users u ON u.id=a.actor_id ORDER BY a.id DESC LIMIT 30""")]}

@app.get("/api/health")
def health():
    with connect() as db:
        db.execute("SELECT 1").fetchone()
    return {"status":"ok","version":"2.0.0"}
