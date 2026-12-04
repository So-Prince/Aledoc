"""AleDoc prototype API. Run: uvicorn main:app --reload
Set DATABASE_URL=postgresql://user:pass@localhost/aledoc for PostgreSQL (default: SQLite)."""
import math, os, secrets, hashlib, hmac, json, urllib.request, datetime as dt
from typing import Optional
from fastapi import FastAPI, Depends, HTTPException, Header, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, Text, ForeignKey
from sqlalchemy.orm import declarative_base, sessionmaker
from pathlib import Path

STAFF_KEY = os.getenv("STAFF_KEY")  # unset by default; staff provisioning must be explicitly configured
PAYSTACK_SECRET = os.getenv("PAYSTACK_SECRET", "")  # empty = simulated payments
APP_URL = os.getenv("APP_URL", "http://localhost:8000")  # Paystack redirects back here
URL = os.getenv("DATABASE_URL", "sqlite:///./aledoc.db")
engine = create_engine(URL, connect_args={"check_same_thread": False} if URL.startswith("sqlite") else {})
Session = sessionmaker(bind=engine)
Base = declarative_base()
now = lambda: dt.datetime.utcnow()

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True); uid = Column(String, unique=True)
    name = Column(String); email = Column(String, unique=True)
    salt = Column(String); pw = Column(String); token = Column(String, index=True)
    language = Column(String, default="en"); hospital_id = Column(Integer, nullable=True)
    hospital_pid = Column(String, nullable=True)  # patient ID at the chosen hospital
    staff_hospital_id = Column(Integer, nullable=True)  # set = hospital staff account
class Hospital(Base):
    __tablename__ = "hospitals"
    id = Column(Integer, primary_key=True); name = Column(String); area = Column(String); lat = Column(Float); lng = Column(Float)
class Consultant(Base):
    __tablename__ = "consultants"
    id = Column(Integer, primary_key=True); name = Column(String); specialty = Column(String); fee = Column(Float)
class Referral(Base):
    __tablename__ = "referrals"
    id = Column(Integer, primary_key=True); patient_id = Column(Integer, ForeignKey("users.id"))
    from_id = Column(Integer); to_id = Column(Integer); reason = Column(Text); by = Column(String)
    status = Column(String, default="awaiting_consent")  # awaiting_consent > pending > accepted/declined (or consent_denied); note = Column(Text, default=""); created = Column(DateTime, default=now)
class Item(Base):  # records, labs, vitals, activity, chat, payments share a simple shape
    __tablename__ = "items"
    id = Column(Integer, primary_key=True); user_id = Column(Integer, ForeignKey("users.id"), index=True)
    kind = Column(String, index=True); a = Column(String); b = Column(String); c = Column(Float)
    d = Column(Float); text = Column(Text); created = Column(DateTime, default=now)
Base.metadata.create_all(engine)

with Session() as s:
    if not s.query(Hospital).count():
        s.add_all([Hospital(name="Demo General Hospital", area="Port Harcourt", lat=4.8156, lng=7.0498),
                   Hospital(name="Demo Teaching Hospital", area="Lagos", lat=6.5244, lng=3.3792),
                   Hospital(name="Demo Community Clinic", area="Abuja", lat=9.0765, lng=7.3986)])
        s.add_all([Consultant(name="Dr. A. Demo", specialty="General Practice", fee=2000),
                   Consultant(name="Dr. B. Demo", specialty="Paediatrics", fee=3000),
                   Consultant(name="Dr. C. Demo", specialty="Cardiology", fee=5000)])
        s.commit()

app = FastAPI(title="AleDoc")
def db():
    s = Session()
    try: yield s
    finally: s.close()
def hash_pw(p, salt): return hashlib.pbkdf2_hmac("sha256", p.encode(), salt.encode(), 100_000).hex()
def me(authorization: str = Header(""), s=Depends(db)):
    scheme, separator, token = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(401, "Not logged in")
    u = s.query(User).filter(User.token == token.strip()).first()
    if not u:
        raise HTTPException(401, "Not logged in")
    return u
def log(s, u, action): s.add(Item(user_id=u.id, kind="activity", text=action)); s.commit()
def row(i): return {"id": i.id, "a": i.a, "b": i.b, "c": i.c, "d": i.d, "text": i.text, "at": i.created.isoformat()}
def items(s, u, kind, limit=100):
    return [row(i) for i in s.query(Item).filter_by(user_id=u.id, kind=kind).order_by(Item.id.desc()).limit(limit)]

class Reg(BaseModel): name: str; email: str; password: str; hospital_id: Optional[int] = None; staff_key: str = ""
class Login(BaseModel): email: str; password: str
class Profile(BaseModel): language: Optional[str] = None; hospital_id: Optional[int] = None; hospital_pid: Optional[str] = None
class Record(BaseModel): title: str; note: str = ""
class Lab(BaseModel): test: str; value: float; unit: str = ""
class Vitals(BaseModel): weight_kg: float; height_cm: float
class Msg(BaseModel):
    text: str
class Pay(BaseModel): consultant_id: int

@app.post("/api/register")
def register(r: Reg, s=Depends(db)):
    if s.query(User).filter_by(email=r.email.lower()).first(): raise HTTPException(400, "Email already registered")
    salt = secrets.token_hex(8); tok = secrets.token_hex(24)
    u = User(uid="ALD-" + secrets.token_hex(3).upper(), name=r.name, email=r.email.lower(), salt=salt, pw=hash_pw(r.password, salt), token=tok)
    if r.staff_key:
        if (
            not STAFF_KEY
            or not hmac.compare_digest(r.staff_key, STAFF_KEY)
            or not s.get(Hospital, r.hospital_id or 0)
        ):
            raise HTTPException(403, "Invalid staff key or hospital")
        u.staff_hospital_id = u.hospital_id = r.hospital_id
    s.add(u); s.commit(); log(s, u, "Registered"); return {"token": tok, "uid": u.uid}
@app.post("/api/login")
def login(r: Login, s=Depends(db)):
    u = s.query(User).filter_by(email=r.email.lower()).first()
    if not u or hash_pw(r.password, u.salt) != u.pw: raise HTTPException(401, "Wrong email or password")
    u.token = secrets.token_hex(24); s.commit(); log(s, u, "Logged in"); return {"token": u.token, "uid": u.uid}
@app.get("/api/me")
def get_me(u=Depends(me)): return {"uid": u.uid, "name": u.name, "email": u.email, "language": u.language, "hospital_id": u.hospital_id, "hospital_pid": u.hospital_pid, "staff_hospital_id": u.staff_hospital_id}
@app.put("/api/me")
def put_me(p: Profile, u=Depends(me), s=Depends(db)):
    for k, v in p.dict(exclude_none=True).items(): setattr(u, k, v)
    s.commit(); log(s, u, "Updated profile / hospital"); return get_me(u)
@app.get("/api/hospitals")
def hospitals(q: str = "", lat: Optional[float] = None, lng: Optional[float] = None, s=Depends(db)):
    out = []
    for h in s.query(Hospital):
        if q and q.lower() not in (h.name + " " + h.area).lower(): continue
        km = None
        if lat is not None and lng is not None and h.lat is not None:  # haversine distance
            p1, p2, dl = math.radians(lat), math.radians(h.lat), math.radians(h.lng - lng)
            a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
            km = round(12742 * math.asin(math.sqrt(a)), 1)
        out.append({"id": h.id, "name": h.name, "area": h.area, "km": km})
    return sorted(out, key=lambda x: (x["km"] is None, x["km"] or 0))
@app.get("/api/consultants")
def consultants(s=Depends(db)): return [{"id": c.id, "name": c.name, "specialty": c.specialty, "fee": c.fee} for c in s.query(Consultant)]

@app.post("/api/records")
def add_record(r: Record, u=Depends(me), s=Depends(db)):
    s.add(Item(user_id=u.id, kind="record", a=r.title, text=r.note)); s.commit(); log(s, u, f"Added record: {r.title}"); return {"ok": True}
@app.get("/api/records")
def records(u=Depends(me), s=Depends(db)): return items(s, u, "record")

# Reference ranges for common adult tests (general guide only, not diagnosis)
RANGES = {"fasting glucose": (70, 99, "mg/dL"), "hemoglobin": (12, 17.5, "g/dL"), "wbc": (4, 11, "x10^9/L"),
          "total cholesterol": (0, 199, "mg/dL"), "creatinine": (0.6, 1.3, "mg/dL")}
@app.post("/api/labs")
def add_lab(l: Lab, u=Depends(me), s=Depends(db)):
    rng = RANGES.get(l.test.lower().strip()); flag = "no reference range"
    if rng: flag = "low" if l.value < rng[0] else "high" if l.value > rng[1] else "within typical range"
    s.add(Item(user_id=u.id, kind="lab", a=l.test, b=f"{flag}|{l.unit}", c=l.value)); s.commit(); log(s, u, f"Lab uploaded: {l.test}")
    return {"flag": flag, "note": "General guide only. Discuss results with a doctor."}
@app.get("/api/labs")
def labs(u=Depends(me), s=Depends(db)): return items(s, u, "lab")

@app.post("/api/vitals")
def add_vitals(v: Vitals, u=Depends(me), s=Depends(db)):
    bmi = round(v.weight_kg / (v.height_cm / 100) ** 2, 1)
    cat = "underweight" if bmi < 18.5 else "normal" if bmi < 25 else "overweight" if bmi < 30 else "obese"
    s.add(Item(user_id=u.id, kind="vitals", a=cat, c=bmi, d=v.weight_kg)); s.commit(); log(s, u, f"BMI check: {bmi}")
    return {"bmi": bmi, "category": cat}
@app.get("/api/vitals")
def vitals(u=Depends(me), s=Depends(db)): return items(s, u, "vitals")

@app.get("/api/activity")
def activity(u=Depends(me), s=Depends(db)): return items(s, u, "activity")
@app.get("/api/dashboard")
def dashboard(u=Depends(me), s=Depends(db)):
    q = lambda k: s.query(Item).filter_by(user_id=u.id, kind=k).count()
    v = items(s, u, "vitals", 1)
    return {"uid": u.uid, "records": q("record"), "labs": q("lab"), "logins": s.query(Item).filter_by(user_id=u.id, kind="activity", text="Logged in").count(), "latest_bmi": v[0]["c"] if v else None}

@app.get("/api/chat/{room}")
def chat(room: str, u=Depends(me), s=Depends(db)):
    # Hospital members can only read messages from users in the same hospital.
    # Accounts without a hospital association are restricted to their own messages.
    query = s.query(Item, User).join(User, User.id == Item.user_id).filter(
        Item.kind == "chat",
        Item.a == room,
    )
    hospital_id = u.staff_hospital_id or u.hospital_id
    if hospital_id is not None:
        query = query.filter(User.hospital_id == hospital_id)
    else:
        query = query.filter(Item.user_id == u.id)

    messages = query.order_by(Item.id.desc()).limit(50).all()
    return [
        {"who": author.name, "text": item.text, "at": item.created.isoformat()}
        for item, author in reversed(messages)
    ]


@app.post("/api/chat/{room}")
def post_chat(room: str, m: Msg, u=Depends(me), s=Depends(db)):
    room = room.strip()
    message = m.text.strip()
    if not room or len(room) > 80:
        raise HTTPException(400, "Invalid chat room")
    if not message:
        raise HTTPException(400, "Message cannot be empty")
    if len(message) > 500:
        raise HTTPException(400, "Message cannot exceed 500 characters")

    s.add(Item(user_id=u.id, kind="chat", a=room, text=message))
    s.commit()
    return {"ok": True}

class Consent(BaseModel): grant: bool
@app.post("/api/my-referrals/{rid}/consent")
def consent(rid: int, b: Consent, u=Depends(me), s=Depends(db)):
    r = s.get(Referral, rid)
    if not r or r.patient_id != u.id or r.status != "awaiting_consent": raise HTTPException(404, "Nothing to approve")
    r.status = "pending" if b.grant else "consent_denied"; s.commit()
    log(s, u, f"Referral to {hname(s, r.to_id)} {'approved' if b.grant else 'refused'} by patient"); return {"status": r.status}

# ---------- Payments (Paystack; simulated when PAYSTACK_SECRET is empty) ----------
def paystack(method, path, body=None):
    req = urllib.request.Request("https://api.paystack.co" + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Authorization": "Bearer " + PAYSTACK_SECRET, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r: return json.loads(r.read())
def settle(s, ref, status):
    it = s.query(Item).filter_by(kind="payment", text=ref).first()
    if it and it.b == "pending":
        it.b = status; s.commit(); log(s, s.get(User, it.user_id), f"Payment {status}: {it.a}")
    return it
@app.post("/api/payments")
def pay(p: Pay, u=Depends(me), s=Depends(db)):
    c = s.get(Consultant, p.consultant_id)
    if not c: raise HTTPException(404, "Consultant not found")
    ref = "ALD-" + secrets.token_hex(8)
    s.add(Item(user_id=u.id, kind="payment", a=c.name, b="pending", c=c.fee, text=ref)); s.commit()
    if not PAYSTACK_SECRET:
        settle(s, ref, "paid-simulated"); return {"status": "paid-simulated", "consultant": c.name}
    try:
        r = paystack("POST", "/transaction/initialize", {"email": u.email, "amount": int(c.fee * 100), "currency": "NGN", "reference": ref, "callback_url": APP_URL})
    except Exception: raise HTTPException(502, "Payment provider unavailable")
    return {"status": "pending", "authorization_url": r["data"]["authorization_url"], "reference": ref}
@app.get("/api/payments/verify/{ref}")
def verify(ref: str, u=Depends(me), s=Depends(db)):
    it = s.query(Item).filter_by(kind="payment", text=ref, user_id=u.id).first()
    if not it: raise HTTPException(404, "Unknown payment")
    if it.b == "pending" and PAYSTACK_SECRET:
        d = paystack("GET", "/transaction/verify/" + ref)["data"]
        if d["status"] == "success" and d["amount"] == int(it.c * 100): settle(s, ref, "paid")
        elif d["status"] in ("failed", "abandoned"): settle(s, ref, "failed")
        s.refresh(it)
    return {"status": it.b, "consultant": it.a}
@app.post("/api/paystack/webhook")  # set this URL in your Paystack dashboard
async def webhook(req: Request, x_paystack_signature: str = Header(""), s=Depends(db)):
    raw = await req.body()
    good = hmac.new(PAYSTACK_SECRET.encode(), raw, hashlib.sha512).hexdigest()
    if not PAYSTACK_SECRET or not hmac.compare_digest(good, x_paystack_signature): raise HTTPException(401, "Bad signature")
    ev = json.loads(raw)
    if ev.get("event") == "charge.success":
        d = ev["data"]; it = s.query(Item).filter_by(kind="payment", text=d["reference"]).first()
        if it and d["amount"] == int(it.c * 100): settle(s, d["reference"], "paid")
    return {"ok": True}

@app.get("/api/bls")
def bls(): return {"title": "Basic Life Support (adult), summary", "steps": [
    "Check the scene is safe, then check responsiveness.", "Shout for help and call emergency services.",
    "Check breathing for no more than 10 seconds.", "If not breathing normally, start chest compressions: centre of chest, 5-6 cm deep, 100-120 per minute.",
    "Give 30 compressions then 2 rescue breaths if trained; otherwise compressions only.", "Use an AED as soon as available and follow its prompts."],
    "note": "Reference only. Take a certified BLS course."}
@app.get("/api/wellness")
def wellness(): return [{"type": "Exercise", "name": "Brisk walk", "minutes": 30}, {"type": "Meditation", "name": "Breathing 4-7-8", "minutes": 5},
    {"type": "Yoga", "name": "Sun salutation x5", "minutes": 10}]

# ---------- Referrals ----------
class Ref(BaseModel): patient_uid: str; to_hospital_id: int; reason: str
class Resp(BaseModel): action: str; note: str = ""
def staff(u=Depends(me)):
    if not u.staff_hospital_id: raise HTTPException(403, "Hospital staff only")
    return u
def hname(s, i): h = s.get(Hospital, i); return h.name if h else "?"
@app.get("/api/patients")  # patients registered at the staff member's hospital
def patients(u=Depends(staff), s=Depends(db)):
    return [{"uid": p.uid, "name": p.name, "hospital_pid": p.hospital_pid}
            for p in s.query(User).filter(User.hospital_id == u.staff_hospital_id, User.staff_hospital_id.is_(None))]
@app.post("/api/referrals")
def refer(r: Ref, u=Depends(staff), s=Depends(db)):
    p = s.query(User).filter_by(uid=r.patient_uid).first()
    if not p or p.hospital_id != u.staff_hospital_id: raise HTTPException(404, "Patient not registered at your hospital")
    if r.to_hospital_id == u.staff_hospital_id or not s.get(Hospital, r.to_hospital_id): raise HTTPException(400, "Choose a different, valid hospital")
    s.add(Referral(patient_id=p.id, from_id=u.staff_hospital_id, to_id=r.to_hospital_id, reason=r.reason, by=u.name)); s.commit()
    log(s, p, f"Referred by {hname(s, u.staff_hospital_id)} to {hname(s, r.to_hospital_id)}"); return {"ok": True}
@app.get("/api/referrals")
def referrals(box: str = "in", u=Depends(staff), s=Depends(db)):
    col = Referral.to_id if box == "in" else Referral.from_id
    out = []
    qry = s.query(Referral).filter(col == u.staff_hospital_id)
    if box == "in": qry = qry.filter(Referral.status.notin_(["awaiting_consent", "consent_denied"]))  # hidden until patient consents
    for r in qry.order_by(Referral.id.desc()):
        p = s.get(User, r.patient_id)  # before acceptance: only name, ID and reason are visible
        out.append({"id": r.id, "patient_uid": p.uid, "patient_name": p.name, "from": hname(s, r.from_id), "to": hname(s, r.to_id),
                    "reason": r.reason, "status": r.status, "note": r.note, "at": r.created.isoformat()})
    return out
@app.post("/api/referrals/{rid}/respond")
def respond(rid: int, b: Resp, u=Depends(staff), s=Depends(db)):
    r = s.get(Referral, rid)
    if not r or r.to_id != u.staff_hospital_id: raise HTTPException(404, "Referral not found")
    if r.status != "pending" or b.action not in ("accept", "decline"): raise HTTPException(400, "Cannot respond")
    r.status = "accepted" if b.action == "accept" else "declined"; r.note = b.note
    p = s.get(User, r.patient_id)
    if r.status == "accepted": p.hospital_id = r.to_id; p.hospital_pid = None  # patient now belongs to the new hospital
    s.commit(); log(s, p, f"Referral {r.status} by {hname(s, r.to_id)}"); return {"status": r.status}
@app.get("/api/referrals/{rid}/record")  # full records released only after acceptance
def referral_record(rid: int, u=Depends(staff), s=Depends(db)):
    r = s.get(Referral, rid)
    if not r or u.staff_hospital_id not in (r.to_id, r.from_id) or r.status != "accepted": raise HTTPException(403, "Not available")
    p = s.get(User, r.patient_id)
    log(s, p, f"Records viewed by {u.name} ({hname(s, u.staff_hospital_id)})")  # audit trail the patient can see
    q = lambda k: [row(i) for i in s.query(Item).filter_by(user_id=p.id, kind=k).order_by(Item.id.desc())]
    return {"uid": p.uid, "name": p.name, "reason": r.reason, "records": q("record"), "labs": q("lab"), "vitals": q("vitals")}
@app.get("/api/my-referrals")
def my_referrals(u=Depends(me), s=Depends(db)):
    return [{"id": r.id, "from": hname(s, r.from_id), "to": hname(s, r.to_id), "status": r.status, "at": r.created.isoformat()}
            for r in s.query(Referral).filter_by(patient_id=u.id).order_by(Referral.id.desc())]


# Get the directory containing main.py
BASE_DIR = Path(__file__).resolve().parent

# Define the static directory
STATIC_DIR = BASE_DIR / "static"

# Define the homepage file
INDEX_FILE = STATIC_DIR / "index.html"

# Ensure the required frontend files exist
if not INDEX_FILE.is_file():
    raise FileNotFoundError(
        f"Frontend homepage not found: {INDEX_FILE}"
    )

# Mount static files (CSS, JavaScript, images)
app.mount(
    "/static",
    StaticFiles(directory=str(STATIC_DIR)),
    name="static"
)

# Homepage route
@app.get("/")
def index():
    return FileResponse(INDEX_FILE)



