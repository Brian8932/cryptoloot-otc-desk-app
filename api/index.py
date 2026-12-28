"""CryptoLoot OTC Desk Mini App API — Vercel serverless (stdlib only).

Same /api/* contract as the bot's local AppHandler, backed by the shared
Turso DB. NO bot token here: anything needing Telegram is written to the
admin_actions queue and executed by the bot.

Env: TURSO_DATABASE_URL (libsql://... or https://...), TURSO_AUTH_TOKEN,
optional CLOTD_ADMIN_IDS (comma list), CLOTD_BOT_USERNAME, CLOTD_USD_KES,
CLOTD_SUPPORT_HOURS, CLOTD_ESCROW_FEE_PCT, CLOTD_ORDER_EXPIRY_MIN.
"""
import hashlib
import json
import os
import random
import secrets
import string
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler

BOT_USERNAME = os.environ.get("CLOTD_BOT_USERNAME", "CryptoLootOTCDeskBot")
ADMIN_IDS = {int(x) for x in os.environ.get("CLOTD_ADMIN_IDS", "6077082636").split(",") if x.strip()}
USD_KES = float(os.environ.get("CLOTD_USD_KES", "129"))
SUPPORT_HOURS = os.environ.get("CLOTD_SUPPORT_HOURS", "08:00–23:00 EAT")
ESCROW_FEE_PCT = float(os.environ.get("CLOTD_ESCROW_FEE_PCT", "5"))
ORDER_EXPIRY_MIN = int(os.environ.get("CLOTD_ORDER_EXPIRY_MIN", "30"))
REF_BONUS_USD = 0.02
REF_BONUS_EXCHANGE_USD = 0.001
SESSION_TTL = 7 * 24 * 3600
NONCE_TTL = 600
ESCROW_ACTIVE = ("awaiting_counterparty", "awaiting_admin", "awaiting_payment",
                 "proof_submitted", "funded", "completed", "disputed")

TERMS = """📜 CryptoLoot OTC Desk — Terms

1. Buy-only desk. You sell assets to the desk. The desk does not sell to users and holds no user balances.
2. Price lock: locked when your order is created, valid for 30 minutes. Market assets (PI, WLD) use live market price minus the desk discount shown before you confirm.
3. Send only after the app/bot gives you deposit details; include your order reference wherever a memo/note field exists.
4. Proof required (screenshot and/or tx hash / sender username). Proof alone is not payment — the desk verifies receipt in its own account before paying.
5. Payout goes only to the M-Pesa number / Binance UID / USDT wallet you submitted. Wrong details you submitted are your responsibility.
6. Exchange assets only via internal transfer on Binance, Gate.io, Bybit, OKX or MEXC to the UID shown. Wrong network/UID sends cannot be recovered.
7. Send only assets you own. The desk may decline, limit or cancel any order, and may ask for extra verification.
8. Never share PIN, OTP, password or seed phrase — the desk will never ask. Anyone asking is a scammer.
9. Payment time: 1 minute to 6 hours after your deposit is verified, during desk hours.
10. Only use the official bot/app. Prices can change anytime before your order is created.
11. Referral/red-packet withdrawals: minimum $2, fee $0.10, BSC USDT or M-Pesa. Referral bonus $0.02 per completed OTC/market sell, $0.001 per exchange USDT / Airtm sell.
12. Escrow: fee 5% paid by buyer on top of price; seller receives full price. Minimum $1. One escrow at a time. Maxie has 10 minutes to accept; buyer then 10 minutes to send hold money + proof. Hold USDT BSC (BEP20) or M-Pesa only, to the address/number shown after acceptance. Release on the same rail received. Do not deliver until hold is confirmed funded. In a dispute Maxie decides; his decision is final.
13. By creating an order / claiming a red packet / opening escrow you accept these terms.

❓ How it works: Sell to Desk → pick asset → amount → payout detail → agree → send asset to deposit details shown → submit proof → desk verifies and pays. Most orders paid within minutes in desk hours."""


# ---------------- Turso client ----------------
def _arg(v):
    if v is None:
        return {"type": "null"}
    if isinstance(v, bool):
        return {"type": "integer", "value": str(int(v))}
    if isinstance(v, int):
        return {"type": "integer", "value": str(v)}
    if isinstance(v, float):
        return {"type": "float", "value": v}
    return {"type": "text", "value": str(v)}


def _value(cell):
    t = cell.get("type")
    if t == "null":
        return None
    if t == "integer":
        return int(cell["value"])
    if t == "float":
        return float(cell["value"])
    return cell.get("value")


class Turso:
    """execute(sql, args) -> (rows-as-dicts, rowcount, lastrowid)."""

    def __init__(self, url=None, token=None):
        url = url or os.environ.get("TURSO_DATABASE_URL", "")
        self.base = url.replace("libsql://", "https://").rstrip("/")
        self.token = token if token is not None else os.environ.get("TURSO_AUTH_TOKEN", "")

    def execute(self, sql, args=()):
        if not self.base:
            raise RuntimeError("TURSO_DATABASE_URL not set")
        body = {"requests": [
            {"type": "execute", "stmt": {"sql": sql, "args": [_arg(a) for a in args]}},
            {"type": "close"}]}
        req = urllib.request.Request(
            self.base + "/v2/pipeline", data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.token}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())
        item = data["results"][0]
        if item.get("type") == "error":
            raise RuntimeError((item.get("error") or {}).get("message", "turso error"))
        result = (item.get("response") or {}).get("result") or {}
        cols = [c["name"] for c in result.get("cols", [])]
        rows = [dict(zip(cols, [_value(c) for c in row]))
                for row in result.get("rows", [])]
        last = result.get("last_insert_rowid")
        return rows, result.get("affected_row_count", 0) or 0, \
            int(last) if last is not None else None


db = Turso()


def q(sql, args=()):
    return db.execute(sql, args)[0]


def q1(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def queue(kind, payload):
    db.execute("INSERT INTO admin_actions(kind,payload,status,created_at) "
               "VALUES(?,?,?,?)", (kind, json.dumps(payload), "pending", int(time.time())))


def setting(key, default=None):
    r = q1("SELECT value FROM settings WHERE key=?", (key,))
    return r["value"] if r else default


def set_setting(key, value):
    db.execute("INSERT INTO settings(key,value) VALUES(?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def desk_open():
    return setting("open", "1") == "1"


def tester_ids():
    try:
        return {int(x) for x in json.loads(setting("tester_ids", "[]"))}
    except Exception:
        return set()


def can_use_closed(user_id):
    return user_id in ADMIN_IDS or user_id in tester_ids()


def wallet_balance(user_id):
    return q1("SELECT COALESCE(SUM(amount_usd),0) s FROM referral_credits "
              "WHERE referrer_id=? AND paid_out=0", (user_id,))["s"]


def _hash(s):
    return hashlib.sha256(s.encode()).hexdigest()


# ---------------- pricing (mirrors bot.py) ----------------
_price_cache = {}


def market_price_usd(market_id):
    now = time.time()
    hit = _price_cache.get(market_id)
    if hit and now - hit[0] < 60:
        return hit[1]
    try:
        url = ("https://api.coingecko.com/api/v3/simple/price?ids="
               + urllib.parse.quote(market_id) + "&vs_currencies=usd")
        req = urllib.request.Request(url, headers={"User-Agent": "CLOTD/1.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read())
        price = float(data[market_id]["usd"])
        _price_cache[market_id] = (now, price)
        return price
    except Exception:
        return hit[1] if hit else None


def fmt_price(p):
    if p is None:
        return "rate updating"
    if p >= 1:
        return f"${p:,.4f}".rstrip("0").rstrip(".")
    return f"${p:.6f}".rstrip("0").rstrip(".")


def token_price(tok):
    pricing = tok.get("pricing") or "usd"
    if pricing == "market" and tok.get("market_id"):
        m = market_price_usd(tok["market_id"])
        return None if m is None else m * (1 - (tok.get("discount_pct") or 0) / 100.0)
    if pricing == "kes":
        return (tok["price_kes"] / USD_KES) if tok.get("price_kes") else None
    if pricing == "tiered_kes":
        return None
    return tok.get("price_usd") or None


def quote(tok, amount):
    pricing = tok.get("pricing") or "usd"
    if pricing == "tiered_kes":
        try:
            tiers = json.loads(tok.get("tiers") or "[]")
        except Exception:
            tiers = []
        rate = None
        for limit, r in tiers:
            if limit is None or amount < limit:
                rate = float(r); break
        if not rate:
            return None
        total_kes = amount * rate
        return {"price_usd": rate / USD_KES, "total_usd": total_kes / USD_KES,
                "total_kes": total_kes, "display": f"KSh {rate:g} per $1"}
    if pricing == "kes":
        if not tok.get("price_kes"):
            return None
        total_kes = amount * tok["price_kes"]
        return {"price_usd": tok["price_kes"] / USD_KES,
                "total_usd": total_kes / USD_KES, "total_kes": total_kes,
                "display": f"KSh {tok['price_kes']:g} each"}
    p = token_price(tok)
    if p is None:
        return None
    total_usd = amount * p
    return {"price_usd": p, "total_usd": total_usd,
            "total_kes": total_usd * USD_KES, "display": fmt_price(p) + " each"}


def price_display(tok):
    pricing = tok.get("pricing") or "usd"
    if pricing == "tiered_kes":
        try:
            tiers = json.loads(tok.get("tiers") or "[]")
        except Exception:
            tiers = []
        return " / ".join(f"KSh {rate:g}" + (f" (under ${limit:g})" if limit else "")
                          for limit, rate in tiers) + " per $1"
    if pricing == "kes":
        return f"KSh {tok['price_kes']:g} each" if tok.get("price_kes") else "rate updating"
    p = token_price(tok)
    return fmt_price(p) + " each" if p else "rate updating"


def get_token(symbol):
    return q1("SELECT * FROM tokens WHERE symbol=?", (symbol,))


def live_tokens():
    return q("SELECT * FROM tokens WHERE active=1 ORDER BY sort, symbol")


def token_public(t):
    return {"symbol": t["symbol"], "name": t["name"], "category": t["category"],
            "price_display": price_display(t), "min_amount": t["min_amount"],
            "max_amount": t["max_amount"],
            "deposit_info": (t.get("deposit_info") or "").replace("<code>", "").replace("</code>", "")}


def active_escrow():
    marks = ",".join("?" * len(ESCROW_ACTIVE))
    return q1(f"SELECT * FROM escrows WHERE status IN ({marks}) "
              "ORDER BY created_at DESC LIMIT 1", ESCROW_ACTIVE)


# ---------------- red packets ----------------
def create_red_packet(pool, max_users, mode, code, expiry_hours=None):
    pool = round(float(pool), 2); max_users = int(max_users)
    mode = (mode or "equal").lower(); code = (code or "").strip().upper()
    if pool <= 0:
        raise ValueError("Pool must be above $0.")
    if not (1 <= max_users <= 10):
        raise ValueError("Max users must be 1–10.")
    if mode not in ("equal", "random"):
        raise ValueError("Mode must be equal or random.")
    if not code or len(code) > 32 or not all(c.isalnum() or c in "-_" for c in code):
        raise ValueError("Code must be letters/numbers, max 32 chars.")
    if q1("SELECT id FROM red_packets WHERE code=?", (code,)):
        raise ValueError(f"Code {code} already exists.")
    cents = int(round(pool * 100))
    if mode == "equal" or max_users == 1:
        base, rem = divmod(cents, max_users)
        shares = [base + (rem if i == max_users - 1 else 0) for i in range(max_users)]
    elif cents >= max_users:
        cuts = sorted(random.sample(range(1, cents), max_users - 1)) \
            if cents > max_users else list(range(1, max_users))
        shares, prev = [], 0
        for c in cuts + [cents]:
            shares.append(c - prev); prev = c
        random.shuffle(shares)
    else:
        shares = [1] * cents + [0] * (max_users - cents)
        random.shuffle(shares)
    expires = int(time.time()) + int(float(expiry_hours) * 3600) if expiry_hours else None
    _, _, last = db.execute(
        "INSERT INTO red_packets(code,pool_usd,max_users,mode,shares,expires_at,created_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (code, pool, max_users, mode, json.dumps([s / 100 for s in shares]),
         expires, int(time.time())))
    return q1("SELECT * FROM red_packets WHERE id=?", (last,))


def claim_red_packet(user_id, code):
    code = (code or "").strip().upper()
    p = q1("SELECT * FROM red_packets WHERE code=?", (code,))
    if not p or not p["active"]:
        raise ValueError("Invalid red packet code.")
    if p.get("expires_at") and time.time() > p["expires_at"]:
        raise ValueError("This red packet has expired.")
    if q1("SELECT id FROM red_packet_claims WHERE packet_id=? AND user_id=?",
          (p["id"], user_id)):
        raise ValueError("You already claimed this red packet.")
    shares = json.loads(p["shares"] or "[]")
    # atomic claim slot: only succeeds while claimed_count is unchanged/full check
    _, rowcount, _ = db.execute(
        "UPDATE red_packets SET claimed_count=claimed_count+1 WHERE id=? "
        "AND claimed_count<? AND claimed_count=?",
        (p["id"], p["max_users"], p["claimed_count"]))
    if not rowcount:
        raise ValueError("This red packet is fully claimed — try again.")
    amount = shares[p["claimed_count"]] if p["claimed_count"] < len(shares) else 0
    try:
        db.execute("INSERT INTO red_packet_claims(packet_id,user_id,amount_usd,created_at)"
                   " VALUES(?,?,?,?)", (p["id"], user_id, amount, int(time.time())))
    except Exception:
        db.execute("UPDATE red_packets SET claimed_count=claimed_count-1 WHERE id=?", (p["id"],))
        raise ValueError("You already claimed this red packet.")
    db.execute("UPDATE red_packets SET claimed_total=claimed_total+? WHERE id=?",
               (amount, p["id"]))
    db.execute("INSERT INTO referral_credits(referrer_id,order_id,amount_usd,created_at)"
               " VALUES(?,?,?,?)", (user_id, f"RP-{code}", amount, int(time.time())))
    return {"code": code, "amount_usd": amount, "balance_usd": wallet_balance(user_id),
            "claimed": p["claimed_count"] + 1, "max_users": p["max_users"]}


# ---------------- HTTP handler ----------------
class handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}") if n else {}
        except Exception:
            return {}

    def _user(self):
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return None
        s = q1("SELECT * FROM app_sessions WHERE token_hash=?", (_hash(auth[7:]),))
        if not s or time.time() > s["expires_at"]:
            return None
        return q1("SELECT * FROM users WHERE id=?", (s["user_id"],))

    def do_OPTIONS(self):
        self._json({})

    def do_GET(self):
        try:
            self._get()
        except Exception as e:
            print("GET error:", e); self._json({"error": str(e)}, 500)

    def do_POST(self):
        try:
            self._post()
        except ValueError as e:
            self._json({"error": str(e)}, 400)
        except Exception as e:
            print("POST error:", e); self._json({"error": str(e)}, 500)

    def _get(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/health":
            return self._json({"ok": True, "desk_open": desk_open()})
        user = self._user()
        if not user:
            return self._json({"error": "unauthorised"}, 401)
        uid = user["id"]
        if path == "/api/me":
            return self._json({
                "id": uid, "username": user["username"], "first_name": user["first_name"],
                "is_admin": uid in ADMIN_IDS, "is_tester": uid in tester_ids(),
                "desk_open": desk_open(), "support_hours": SUPPORT_HOURS,
                "balance_usd": wallet_balance(uid), "bot_username": BOT_USERNAME})
        if path == "/api/rates":
            return self._json({"desk_open": desk_open(), "usd_kes": USD_KES,
                               "tokens": [token_public(t) for t in live_tokens()]})
        if path == "/api/orders":
            return self._json({"orders": q(
                "SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC LIMIT 30",
                (uid,))})
        if path == "/api/referrals":
            n = q1("SELECT COUNT(*) c FROM users WHERE referrer_id=?", (uid,))["c"]
            earned = q1("SELECT COALESCE(SUM(amount_usd),0) s FROM referral_credits "
                        "WHERE referrer_id=?", (uid,))["s"]
            return self._json({"count": n, "earned_usd": earned,
                               "balance_usd": wallet_balance(uid),
                               "link": f"https://t.me/{BOT_USERNAME}?start=ref_{user['ref_code']}",
                               "bonus_usd": REF_BONUS_USD,
                               "bonus_exchange_usd": REF_BONUS_EXCHANGE_USD})
        if path == "/api/wallet":
            return self._json({
                "balance_usd": wallet_balance(uid), "min_withdraw_usd": 2, "fee_usd": 0.10,
                "history": q("SELECT * FROM referral_credits WHERE referrer_id=? "
                             "ORDER BY created_at DESC LIMIT 30", (uid,)),
                "withdrawals": q("SELECT * FROM withdrawals WHERE user_id=? "
                                 "ORDER BY created_at DESC LIMIT 20", (uid,))})
        if path == "/api/escrow":
            e = active_escrow()
            mine = bool(e and uid in (e["buyer_id"], e["seller_id"], e["opener_id"]))
            return self._json({"fee_pct": ESCROW_FEE_PCT, "min_usd": 1,
                               "busy": bool(e and not mine),
                               "mine": e if mine else None,
                               "bot_link": f"https://t.me/{BOT_USERNAME}"})
        if path == "/api/terms":
            return self._json({"terms": TERMS})
        if path == "/api/admin/overview":
            if uid not in ADMIN_IDS:
                return self._json({"error": "admin only"}, 403)
            return self._json(self._admin_overview())
        return self._json({"error": "not found"}, 404)

    def _admin_overview(self):
        paid = q1("SELECT COUNT(*) c, COALESCE(SUM(total_usd),0) usd,"
                  "COALESCE(SUM(total_kes),0) kes FROM orders WHERE status='paid'")
        packets = []
        for p in q("SELECT * FROM red_packets ORDER BY created_at DESC LIMIT 30"):
            p = dict(p)
            p["claims"] = q("SELECT c.*, u.username FROM red_packet_claims c "
                            "LEFT JOIN users u ON u.id=c.user_id "
                            "WHERE c.packet_id=? ORDER BY c.created_at", (p["id"],))
            packets.append(p)
        return {"desk_open": desk_open(), "testers": sorted(tester_ids()),
                "pending_orders": q("SELECT * FROM orders WHERE status='pending_review' "
                                    "ORDER BY created_at"),
                "awaiting_orders": q("SELECT * FROM orders WHERE status='awaiting_deposit' "
                                     "ORDER BY created_at"),
                "ledger": {"paid_count": paid["c"], "paid_usd": paid["usd"],
                           "paid_kes": paid["kes"],
                           "users": q1("SELECT COUNT(*) c FROM users")["c"]},
                "tokens": [token_public(t) for t in live_tokens()],
                "red_packets": packets,
                "escrow": active_escrow(),
                "buy_liquidity": q("SELECT * FROM buy_liquidity ORDER BY symbol"),
                "queued_actions": q1("SELECT COUNT(*) c FROM admin_actions "
                                     "WHERE status='pending'")["c"]}

    def _gate(self, user):
        if not desk_open() and not can_use_closed(user["id"]):
            raise ValueError(f"Desk is CLOSED right now. Support hours: {SUPPORT_HOURS}.")

    def _post(self):
        path = urllib.parse.urlparse(self.path).path
        data = self._body()
        if path == "/api/auth/nonce":
            nonce = secrets.token_urlsafe(24)
            db.execute("INSERT INTO app_nonces(nonce_hash,created_at,expires_at) VALUES(?,?,?)",
                       (_hash(nonce), int(time.time()), int(time.time()) + NONCE_TTL))
            return self._json({"nonce": nonce,
                               "link": f"https://t.me/{BOT_USERNAME}?start=app_{nonce}"})
        if path == "/api/auth/poll":
            row = q1("SELECT * FROM app_nonces WHERE nonce_hash=?",
                     (_hash(str(data.get("nonce", ""))),))
            if not row or row["used"] or time.time() > row["expires_at"]:
                return self._json({"error": "nonce expired — request a new one"}, 400)
            if not row["user_id"]:
                return self._json({"pending": True})
            token = secrets.token_urlsafe(32)
            _, rowcount, _ = db.execute(
                "UPDATE app_nonces SET used=1 WHERE nonce_hash=? AND used=0",
                (row["nonce_hash"],))
            if not rowcount:
                return self._json({"error": "nonce expired — request a new one"}, 400)
            db.execute("INSERT INTO app_sessions(token_hash,user_id,created_at,expires_at)"
                       " VALUES(?,?,?,?)",
                       (_hash(token), row["user_id"], int(time.time()),
                        int(time.time()) + SESSION_TTL))
            return self._json({"token": token})
        user = self._user()
        if not user:
            return self._json({"error": "unauthorised"}, 401)
        if user["banned"] and user["id"] not in ADMIN_IDS:
            return self._json({"error": "banned"}, 403)
        uid = user["id"]
        if path.startswith("/api/admin/"):
            if uid not in ADMIN_IDS:
                return self._json({"error": "admin only"}, 403)
            return self._admin_post(path, data, user)
        self._gate(user)
        if path == "/api/quote":
            t, amount, qq = self._validated_quote(data)
            return self._json({"symbol": t["symbol"], "amount": amount, **qq,
                               "deposit_info": token_public(t)["deposit_info"]})
        if path == "/api/orders":
            method = str(data.get("payout_method", ""))
            detail = str(data.get("payout_detail", "")).strip()
            if method not in ("mpesa", "binance", "usdt"):
                raise ValueError("Choose M-Pesa, Binance UID or USDT wallet.")
            if not detail:
                raise ValueError("Enter your payout detail.")
            t, amount, qq = self._validated_quote(data)
            oid = "CL-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
            db.execute("INSERT INTO orders(id,user_id,symbol,amount,price_usd,total_usd,total_kes,"
                       "payout_method,payout_detail,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (oid, uid, t["symbol"], amount, qq["price_usd"], qq["total_usd"],
                        qq["total_kes"], method, detail, "awaiting_deposit", int(time.time())))
            queue("order_notify", {"order_id": oid, "amount": amount, "symbol": t["symbol"],
                                   "total_kes": qq["total_kes"], "total_usd": qq["total_usd"],
                                   "user_id": uid, "username": user["username"],
                                   "payout_method": method, "payout_detail": detail})
            return self._json({"order_id": oid, "total_usd": qq["total_usd"],
                               "total_kes": qq["total_kes"], "display": qq["display"],
                               "deposit_info": token_public(t)["deposit_info"],
                               "expiry_minutes": ORDER_EXPIRY_MIN})
        if path == "/api/orders/proof":
            oid = str(data.get("order_id", ""))
            proof = str(data.get("proof", "")).strip()
            if not proof:
                raise ValueError("Enter tx hash / sender username as proof.")
            order = q1("SELECT * FROM orders WHERE id=? AND user_id=?", (oid, uid))
            if not order or order["status"] not in ("awaiting_deposit", "pending_review"):
                raise ValueError("No open order with that reference.")
            new_proof = ((order.get("proof") or "") + "\n" + proof).strip()
            db.execute("UPDATE orders SET proof=?, status='pending_review' WHERE id=?",
                       (new_proof, oid))
            queue("proof_notify", {"order_id": oid})
            return self._json({"ok": True, "status": "pending_review"})
        if path == "/api/orders/cancel":
            oid = str(data.get("order_id", ""))
            _, rowcount, _ = db.execute(
                "UPDATE orders SET status='cancelled' WHERE id=? AND user_id=? "
                "AND status='awaiting_deposit'", (oid, uid))
            if not rowcount:
                raise ValueError("Order cannot be cancelled now.")
            return self._json({"ok": True})
        if path == "/api/redpacket/claim":
            return self._json(claim_red_packet(uid, data.get("code", "")))
        if path == "/api/withdraw":
            amount = round(float(data.get("amount") or 0), 2)
            method = str(data.get("method", ""))
            detail = str(data.get("detail", "")).strip()
            if amount < 2:
                raise ValueError("Minimum withdraw is $2.")
            if amount > wallet_balance(uid) + 1e-9:
                raise ValueError("Amount above your balance.")
            if method not in ("bsc", "mpesa") or not detail:
                raise ValueError("Choose BSC USDT or M-Pesa and enter the detail.")
            wid = "WD-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
            db.execute("INSERT INTO withdrawals(id,user_id,amount_usd,fee_usd,method,detail,"
                       "status,created_at) VALUES(?,?,?,?,?,?,?,?)",
                       (wid, uid, amount, 0.10, method, detail, "pending", int(time.time())))
            queue("withdraw_notify", {"withdrawal_id": wid, "user_id": uid,
                                      "username": user["username"], "amount_usd": amount,
                                      "method": method, "detail": detail})
            return self._json({"withdrawal_id": wid, "receive_usd": round(amount - 0.10, 2)})
        if path == "/api/support":
            text = str(data.get("message", "")).strip()
            if not text:
                raise ValueError("Type a message first.")
            queue("support_notify", {"user_id": uid, "username": user["username"],
                                     "first_name": user["first_name"], "message": text[:1000]})
            return self._json({"ok": True, "queued": True})
        return self._json({"error": "not found"}, 404)

    def _validated_quote(self, data):
        t = get_token(str(data.get("symbol", "")).upper())
        if not t or not t["active"] or t["category"] == "soon":
            raise ValueError("Asset not available.")
        amount = float(data.get("amount") or 0)
        if amount <= 0:
            raise ValueError("Enter an amount above 0.")
        if t["min_amount"] and amount < t["min_amount"]:
            raise ValueError(f"Minimum is {t['min_amount']:g} {t['symbol']}.")
        if t["max_amount"] and amount > t["max_amount"]:
            raise ValueError(f"Maximum right now is {t['max_amount']:g} {t['symbol']}.")
        qq = quote(t, amount)
        if qq is None:
            raise ValueError("Rate updating — try again shortly.")
        return t, amount, qq

    def _admin_post(self, path, data, user):
        uid = user["id"]
        # Pure-DB edits execute directly here.
        if path == "/api/admin/desk":
            set_setting("open", "1" if data.get("open") else "0")
            return self._json({"desk_open": desk_open()})
        if path == "/api/admin/rates":
            sym = str(data.get("symbol", "")).upper()
            if not get_token(sym):
                raise ValueError("Unknown asset.")
            if data.get("price_kes") is not None:
                db.execute("UPDATE tokens SET price_kes=?, pricing='kes' WHERE symbol=?",
                           (float(data["price_kes"]), sym))
            if data.get("price_usd") is not None:
                db.execute("UPDATE tokens SET price_usd=?, pricing='usd' WHERE symbol=?",
                           (float(data["price_usd"]), sym))
            if data.get("discount_pct") is not None:
                db.execute("UPDATE tokens SET discount_pct=? WHERE symbol=?",
                           (float(data["discount_pct"]), sym))
            if data.get("tiers"):
                db.execute("UPDATE tokens SET tiers=?, pricing='tiered_kes' WHERE symbol=?",
                           (json.dumps(data["tiers"]), sym))
            return self._json({"ok": True, "rates": [token_public(t) for t in live_tokens()]})
        if path == "/api/admin/redpackets":
            p = create_red_packet(data.get("pool_usd"), data.get("max_users"),
                                  data.get("mode"), data.get("code"),
                                  data.get("expiry_hours"))
            return self._json({"ok": True, "packet": p})
        if path == "/api/admin/buy-liquidity":
            sym = str(data.get("symbol", "")).upper()
            if not get_token(sym):
                raise ValueError("Unknown asset.")
            db.execute("INSERT INTO buy_liquidity(symbol,cap_amount,buy_price_usd,updated_at)"
                       " VALUES(?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET"
                       " cap_amount=excluded.cap_amount,"
                       " buy_price_usd=excluded.buy_price_usd, updated_at=excluded.updated_at",
                       (sym, float(data.get("cap_amount") or 0),
                        float(data.get("buy_price_usd") or 0), int(time.time())))
            return self._json({"ok": True})
        # Telegram-needing actions queue for the bot (no bot token in Vercel).
        if path == "/api/admin/orders/decide":
            queue("order_decide", {"admin_id": uid, "order_id": str(data.get("order_id", "")),
                                   "decision": "paid" if data.get("decision") == "paid" else "rejected"})
            return self._json({"ok": True, "queued": True})
        if path == "/api/admin/withdrawals/decide":
            queue("withdrawal_decide",
                  {"admin_id": uid, "withdrawal_id": str(data.get("withdrawal_id", "")),
                   "decision": "paid" if data.get("decision") == "paid" else "rejected"})
            return self._json({"ok": True, "queued": True})
        if path == "/api/admin/escrow/decide":
            action = str(data.get("action", ""))
            if action not in ("accept", "reject", "funded", "release", "refund"):
                raise ValueError("Unknown escrow action.")
            queue("escrow_decide", {"admin_id": uid,
                                    "escrow_id": str(data.get("escrow_id", "")),
                                    "action": action})
            return self._json({"ok": True, "queued": True})
        if path == "/api/admin/broadcast":
            text = str(data.get("message", "")).strip()
            if not text:
                raise ValueError("Type the announcement first.")
            queue("broadcast", {"admin_id": uid, "message": text})
            return self._json({"ok": True, "queued": True})
        if path == "/api/admin/ban":
            queue("ban", {"admin_id": uid, "user_id": int(data.get("user_id") or 0),
                          "ban": bool(data.get("ban"))})
            return self._json({"ok": True, "queued": True})
        if path == "/api/admin/testers":
            queue("tester", {"admin_id": uid, "user_id": int(data.get("user_id") or 0),
                             "add": bool(data.get("add"))})
            return self._json({"ok": True, "queued": True})
        return self._json({"error": "not found"}, 404)
