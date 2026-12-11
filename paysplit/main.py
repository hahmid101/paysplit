import sqlite3, secrets, hashlib
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="PaySplit")
db = sqlite3.connect("paysplit.db", check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE, pw TEXT, token TEXT, kyc TEXT DEFAULT 'pending');
CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY, user_id INT, name TEXT, kind TEXT, value INT);
CREATE TABLE IF NOT EXISTS split_runs(id INTEGER PRIMARY KEY, user_id INT, cycle_key TEXT, income INT, UNIQUE(user_id, cycle_key));
CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, run_id INT, user_id INT, account TEXT, amount INT, ref TEXT UNIQUE);
""")

# ---------- helpers ----------
def hash_pw(pw: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), b"paysplit-salt", 100_000).hex()

def current_user(authorization: str = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Missing token")
    u = db.execute("SELECT * FROM users WHERE token=?", (authorization[7:],)).fetchone()
    if not u:
        raise HTTPException(401, "Invalid token")
    return u

# ---------- the split engine (money = whole kobo/cents, never decimals) ----------
def calculate_split(income: int, rules):
    parts, total = [], 0
    for r in rules:
        amt = r["value"] if r["kind"] == "fixed" else income * r["value"] // 100
        parts.append((r["name"], r["id"], amt))
        total += amt
    if total > income:
        raise ValueError("Rules add up to more than the income")
    parts.append(("savings", 0, income - total))  # leftover/rounding goes to savings
    return parts

# ---------- auth ----------
class Creds(BaseModel):
    email: str
    password: str = Field(min_length=8)

@app.post("/auth/signup")
def signup(c: Creds):
    token = secrets.token_hex(24)
    try:
        db.execute("INSERT INTO users(email,pw,token) VALUES(?,?,?)", (c.email, hash_pw(c.password), token))
        db.commit()
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Email already registered")
    return {"token": token}

@app.post("/auth/signin")
def signin(c: Creds):
    u = db.execute("SELECT * FROM users WHERE email=? AND pw=?", (c.email, hash_pw(c.password))).fetchone()
    if not u:
        raise HTTPException(401, "Wrong email or password")
    return {"token": u["token"]}

@app.post("/kyc/verify")  # MOCK: pretend the KYC provider approved the user
def kyc_verify(authorization: str = Header(None)):
    u = current_user(authorization)
    db.execute("UPDATE users SET kyc='verified' WHERE id=?", (u["id"],))
    db.commit()
    return {"kyc": "verified"}

# ---------- rules ----------
class RuleIn(BaseModel):
    name: str
    kind: str = Field(pattern="^(fixed|percent)$")
    value: int = Field(gt=0)

@app.post("/rules")
def add_rule(r: RuleIn, authorization: str = Header(None)):
    u = current_user(authorization)
    cur = db.execute("INSERT INTO rules(user_id,name,kind,value) VALUES(?,?,?,?)", (u["id"], r.name, r.kind, r.value))
    db.commit()
    return {"id": cur.lastrowid}

@app.get("/rules")
def list_rules(authorization: str = Header(None)):
    u = current_user(authorization)
    return [dict(x) for x in db.execute("SELECT * FROM rules WHERE user_id=?", (u["id"],))]

@app.delete("/rules/{rule_id}")
def delete_rule(rule_id: int, authorization: str = Header(None)):
    u = current_user(authorization)
    db.execute("DELETE FROM rules WHERE id=? AND user_id=?", (rule_id, u["id"]))
    db.commit()
    return {"deleted": rule_id}

# ---------- pay-in triggers the split ----------
class PayIn(BaseModel):
    amount: int = Field(gt=0)
    cycle_key: str  # e.g. "2026-12"; same user + same key can only run once

@app.post("/payin")
def payin(p: PayIn, authorization: str = Header(None)):
    u = current_user(authorization)
    if u["kyc"] != "verified":
        raise HTTPException(403, "Complete KYC before money can move")
    rules = db.execute("SELECT * FROM rules WHERE user_id=?", (u["id"],)).fetchall()
    try:
        parts = calculate_split(p.amount, rules)
    except ValueError as e:
        raise HTTPException(422, str(e))
    try:
        cur = db.execute("INSERT INTO split_runs(user_id,cycle_key,income) VALUES(?,?,?)", (u["id"], p.cycle_key, p.amount))
        run_id = cur.lastrowid
        db.execute("INSERT INTO ledger(run_id,user_id,account,amount,ref) VALUES(?,?,?,?,?)",
                   (run_id, u["id"], "collection", p.amount, f"{run_id}:in"))
        for name, rid, amt in parts:
            db.execute("INSERT INTO ledger(run_id,user_id,account,amount,ref) VALUES(?,?,?,?,?)",
                       (run_id, u["id"], "collection", -amt, f"{run_id}:{rid}:out"))
            db.execute("INSERT INTO ledger(run_id,user_id,account,amount,ref) VALUES(?,?,?,?,?)",
                       (run_id, u["id"], name, amt, f"{run_id}:{rid}:in"))
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        raise HTTPException(409, "This pay cycle has already been split")
    return {"run_id": run_id, "split": [{"to": n, "amount": a} for n, _, a in parts]}

# ---------- records ----------
@app.get("/balances")
def balances(authorization: str = Header(None)):
    u = current_user(authorization)
    rows = db.execute("SELECT account, SUM(amount) AS balance FROM ledger WHERE user_id=? GROUP BY account", (u["id"],))
    return {r["account"]: r["balance"] for r in rows}

@app.get("/transactions")
def transactions(authorization: str = Header(None)):
    u = current_user(authorization)
    return [dict(x) for x in db.execute("SELECT * FROM ledger WHERE user_id=? ORDER BY id", (u["id"],))]