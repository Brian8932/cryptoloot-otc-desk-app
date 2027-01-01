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
DESK_NAME = os.environ.get("CLOTD_DESK_NAME", "CryptoLoot OTC Desk")
ADMIN_IDS = {int(x) for x in os.environ.get("CLOTD_ADMIN_IDS", "6077082636").split(",") if x.strip()}
USD_KES = float(os.environ.get("CLOTD_USD_KES", "130.5"))
SLC_KES_PER_USD = 105.0  # desk pays KSh105 per $1 worth of SLC (live MEXC price)
SLC_FALLBACK_USD = 0.000394  # last known SLC/USDT if MEXC unreachable
SUPPORT_HOURS = os.environ.get("CLOTD_SUPPORT_HOURS", "08:00–23:00 EAT")
ESCROW_FEE_PCT = float(os.environ.get("CLOTD_ESCROW_FEE_PCT", "5"))
ORDER_EXPIRY_MIN = int(os.environ.get("CLOTD_ORDER_EXPIRY_MIN", "30"))
REF_BONUS_USD = 0.005
REF_BONUS_EXCHANGE_USD = 0.001
SESSION_TTL = 7 * 24 * 3600
NONCE_TTL = 600
ESCROW_ACTIVE = ("awaiting_counterparty", "awaiting_admin", "awaiting_payment",
                 "proof_submitted", "funded", "completed", "disputed")
ESCROW_BSC = os.environ.get("CLOTD_ESCROW_BSC", "0x43594ab1cc1eae018c14ae3bddba2c842621d057")
ESCROW_MPESA = os.environ.get("CLOTD_ESCROW_MPESA", "0716236360")
BUY_BSC = os.environ.get("CLOTD_BUY_BSC", ESCROW_BSC)
BUY_MPESA = os.environ.get("CLOTD_BUY_MPESA", ESCROW_MPESA)
ADVERTISE_BSC = "0x43594ab1cc1eae018c14ae3bddba2c842621d057"
ADVERTISE_MIN_USERS = 250
ADVERTISE_PRICE_PER_USER = 0.04
ADVERTISE_BANNER_MAX = 500 * 1024
ADVERTISE_TASK_REWARD = 0.02
TASK_VERIFY_SECONDS = 300
IMAGE_MAX_BYTES = 500 * 1024

TERMS = """📜 CryptoLoot OTC Desk — Terms

1. Dealer desk. You can sell assets to the desk, and buy in-stock assets from the desk. The desk holds no user balances.
1b. 🛒 Buy from Desk: the sell price is shown in your quote after you enter an amount, before you order. Desk prices may differ from market prices. The quote shown before you confirm is the final price you receive or pay for that order. Only assets with stock available can be bought; out-of-stock assets show Coming soon / out of stock. Stock is reserved when your buy order is created and the price locks for 30 minutes. Pay only to the payment details shown for your order (M-Pesa, USDT BSC (BEP20) address, or another listed method), submit proof, and Admin verifies receipt in his own account before sending the asset to the wallet/UID/address you submitted — sending is manual, within 1 minute to 6 hours after verification during desk hours. Wrong receiving details you submitted are your responsibility and crypto sends cannot be reversed. If payment is not verified, the order is rejected and the stock is released; if you already paid and Admin cannot deliver, you are refunded to the rail you paid on.
1c. ⭐ Pro Mode: bulk trades in the Mini App (Sell/Buy pages, Normal | Pro toggle) on the assets Admin has included in Pro, at the Pro price shown in your quote, from the minimum amount shown for that asset. Below that minimum, or for assets not in Pro, Pro quotes are blocked — use Normal mode. The quote shown before you confirm is final; Admin may change or switch off Pro Mode anytime.
2. ⚠️ Crypto is volatile. Prices can move fast and change anytime before your order is created. Some assets (e.g. PI, WLD, SLC, ATOK, CRMS) move especially fast. Conversion: $1 = KSh __USD_KES__. Your price locks only when your order is created, valid for 30 minutes — after that, get a fresh quote.
3. Send only to the address/UID the bot/app gives you for that order, on the exact network shown, and include your order reference wherever a memo/note field exists. Crypto sends cannot be reversed. Wrong address, wrong network or wrong UID = lost funds the desk cannot recover. Double-check every character before sending.
4. Proof required (screenshot and/or tx hash / sender username). Proof alone is not payment — the desk verifies receipt in its own account before paying.
5. Payout goes only to the M-Pesa number / Binance UID / USDT wallet you submitted. Wrong details you submitted are your responsibility.
6. Exchange assets only via internal transfer on Binance, Gate.io, Bybit, OKX or MEXC to the UID shown. Wrong network/UID sends cannot be recovered.
7. Send only assets you own. The desk may decline, limit or cancel any order, and may ask for extra verification.
8. 🛡 Scam warning: never share PIN, OTP, password or seed phrase — the desk will never ask. Admins never DM first asking for money. Only use the official bot/app; fake bots and "support" accounts are scams. Example: if Mike or Joy messages you claiming to be desk support asking for a seed phrase, it is a scam — block them.
9. Payment time: 1 minute to 6 hours after your deposit is verified, during desk hours.
10. Referrals, red packets & wallet: bonus $0.005 per completed OTC/market sell by your invite, $0.001 per exchange USDT / Airtm sell. Red packet codes are shared in the group or by admin; one claim per user per code. Referral, red packet and task rewards land in your wallet balance. Withdrawals: minimum $2, fee 5% of the amount (you receive 95%), USDT BSC (BEP20) address or M-Pesa.
11. 🤝 Escrow: trade anything (item, account, USDT, gift cards) with another user; Admin holds the money. Fee 5% is deducted from the agreed price: the buyer funds the full agreed price, Admin keeps 5% and the seller receives 95% on release (e.g. price $10 → buyer funds $10, fee $0.50, seller receives $9.50). Both sides see the price, fee and seller-receives amount before agreeing/funding, so agree between yourselves who bears the fee. If the escrow is refunded to the buyer (dispute/cancel), the buyer gets the full funded price back — no fee is kept. Minimum $1. Only one escrow runs at a time. Create it in the Mini App and share the join code (e.g. CLTD01) with the other person — never share your code publicly. Both sides must agree; Admin then has 10 minutes to accept or it auto-rejects. After acceptance the buyer has 10 minutes to send the hold money (only to a payment method/address shown for that escrow — USDT BSC (BEP20), M-Pesa, or another listed method) and submit proof, or the escrow is rejected. Release is on the same rail the money was received on (anti money-laundering). Do not deliver the item/account until the hold is confirmed funded. Both sides mark complete for release; in a dispute Admin decides from evidence and the Admin decision is final.
12. 🎯 Tasks: tasks live on the Referrals page. Auto tasks: tap, complete it (e.g. follow/join the linked channel, group or account), then wait — verification takes about 5 minutes ("Updating… verifying") before the reward credits to your wallet balance. Manual-review tasks: submit the proof Admin asks for (screenshots, a link and/or the account username you registered with); your claim shows "under review" in History and the reward credits only after Admin approves it — rejected claims may be resubmitted while spots remain. One claim per user per task; tasks are first come, first served and close when all spots are taken. Do not unfollow/leave immediately after claiming, use bots/multi-accounts, or fake completion/proof — abuse means reward removal, trust-score loss and possible ban.
13. 📣 Advertise (advertiser tasks): advertising opens once the desk reaches 250 users. Price is $0.04 per user ($10 at 250 users, $20 at 500), paid to a payment method shown in the app (USDT BSC (BEP20) or another listed method). You submit your social/group link, a short description, payment screenshot and tx hash; every advert is reviewed before approval and may be rejected (scams, impersonation, illegal or misleading adverts are rejected; payment for a rejected advert is refunded to your sending wallet minus network fee). Approved adverts become a task on the Referrals page: each user who completes it earns $0.02 and the desk keeps $0.02 per user as commission (e.g. $10 buys 250 completions: $5 to users, $5 commission). Spots are first come, first served; a bot message tells users a new task is available. You are responsible for what you advertise.
14. 🛡 Trust score & levels: every user starts at 500/1000 trust. Completed sells, escrows, tasks and referrals raise your trust and XP/level; cancelled/rejected orders, lost disputes and abuse lower trust. Banned users drop to 0. Admin may adjust trust for abuse or mistakes. Trust/levels are reputation only — they are not money and cannot be withdrawn or transferred.
15. 📱 One rewards account per device: rewards — tasks, red packets and referral withdrawals — are one account per device. If a device has already claimed rewards under one account, a second account on the same device will be refused those rewards (trading is still allowed). Using multiple accounts on one device to farm rewards is abuse and may lead to reward removal, restriction or ban. Admin may whitelist genuine shared-device cases (e.g. family members sharing one phone) — contact Support if you think you were refused by mistake.
16. By creating an order, claiming a red packet or task, opening/joining an escrow or submitting an advert you accept these terms.

© 2027 CryptoLoot OTC Desk. All rights reserved.
"""

TERMS = TERMS.replace("__USD_KES__", f"{USD_KES:g}")

PRIVACY = """🔒 CryptoLoot OTC Desk — Privacy Policy

What we collect: your Telegram ID and username, your orders and escrows, payout/receiving details you submit (M-Pesa number, Binance UID, wallet address), proof screenshots / tx hashes, support messages, referral/task/red-packet records, and a device fingerprint hash from the Mini App (canvas/screen/timezone/language/hardware signals plus a random device ID stored in the app — hashed, never the raw signals).
How we use it: only to process your trades, escrows, withdrawals and rewards, verify payments, prevent fraud/abuse (including multi-account reward farming: rewards are one account per device, so a second account on a device that already claimed rewards cannot claim tasks, red packets or referral withdrawals — trading is unaffected), and answer support. We never ask for PIN, OTP, password or seed phrase.
Sharing: your data is not sold. Order details are visible only to Admin; other users never see your orders or payout details. We use Telegram, our hosting and database providers only to run the bot/app.
Retention: trade and support records are kept while the desk operates, for accounting, dispute and fraud-prevention purposes. You may ask Admin to delete your support messages; completed trade records may be kept where needed for accounting/disputes.
Contact: message Support in the app (Wallet page) or the bot — Admin replies in the bot DM.

© 2027 CryptoLoot OTC Desk. All rights reserved."""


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

    def _pipeline(self, statements):
        if not self.base:
            raise RuntimeError("TURSO_DATABASE_URL not set")
        body = {"requests": [
            {"type": "execute", "stmt": {"sql": sql,
             "args": [_arg(a) for a in args]}}
            for sql, args in statements] + [{"type": "close"}]}
        req = urllib.request.Request(
            self.base + "/v2/pipeline", data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.token}"})
        # 8s: Vercel Hobby kills the function at ~10s (HTTP 504) — fail
        # fast and let callers degrade gracefully instead.
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read())

    @staticmethod
    def _result(item):
        if item.get("type") == "error":
            raise RuntimeError((item.get("error") or {}).get("message", "turso error"))
        result = (item.get("response") or {}).get("result") or {}
        cols = [c["name"] for c in result.get("cols", [])]
        rows = [dict(zip(cols, [_value(c) for c in row]))
                for row in result.get("rows", [])]
        last = result.get("last_insert_rowid")
        return rows, result.get("affected_row_count", 0) or 0, \
            int(last) if last is not None else None

    def execute(self, sql, args=()):
        return self._result(self._pipeline([(sql, tuple(args or ()))])["results"][0])

    def execute_many(self, statements, tolerate=False):
        """Many statements in ONE pipeline HTTP round-trip.

        tolerate=True: per-statement errors come back as exceptions in the
        list instead of raising (schema DDL where 'already exists' is fine).
        """
        data = self._pipeline([(sql, tuple(args or ()))
                                for sql, args in statements])
        out = []
        for item in data["results"][:len(statements)]:
            try:
                out.append(self._result(item))
            except Exception as e:
                if not tolerate:
                    raise
                out.append(e)
        return out


db = Turso()


def q(sql, args=()):
    return db.execute(sql, args)[0]


def q1(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def q_many(statements, tolerate=False):
    """Run [(sql,args),...] in one Turso pipeline round-trip when possible.

    Returns list of row-lists. Falls back to sequential q() for test fakes.
    tolerate=True: a failing statement yields [] (and is recorded in
    q_many.errors) instead of blanking every other section.
    """
    q_many.errors = []
    fn = getattr(db, "execute_many", None)
    if fn is None:
        out = []
        for i, (sql, args) in enumerate(statements):
            try:
                out.append(q(sql, args))
            except Exception as e:
                if not tolerate:
                    raise
                q_many.errors.append((i, str(e)[:200])); out.append([])
        return out
    out = []
    for i, r in enumerate(fn(statements, tolerate=tolerate)):
        if isinstance(r, Exception):
            q_many.errors.append((i, str(r)[:200])); out.append([])
        else:
            out.append(r[0])
    return out


def queue(kind, payload):
    db.execute("INSERT INTO admin_actions(kind,payload,status,created_at) "
               "VALUES(?,?,?,?)", (kind, json.dumps(payload), "pending", int(time.time())))


_schema_done = False
_schema_db = None  # object identity: a swapped db (tests) re-runs DDL


def ensure_schema():
    global _schema_done, _schema_db
    if _schema_done and _schema_db is db:
        return
    ddls = (
        "CREATE TABLE IF NOT EXISTS advertisements("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, title TEXT,"
        "link TEXT, description TEXT, banner_b64 TEXT DEFAULT '',"
        "banner_mime TEXT DEFAULT 'image/jpeg', proof TEXT DEFAULT '',"
        "cost_usd REAL, users_at_submit INTEGER, status TEXT,"
        "created_at INTEGER, decided_at INTEGER, posted_at INTEGER)",
        "ALTER TABLE escrows ADD COLUMN join_code TEXT",
        "ALTER TABLE escrows ADD COLUMN buyer_payout_detail TEXT DEFAULT ''",
        "CREATE TABLE IF NOT EXISTS user_activity("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, kind TEXT,"
        "trust_points INTEGER DEFAULT 0, xp INTEGER DEFAULT 0, ref TEXT DEFAULT '',"
        "created_at INTEGER, UNIQUE(user_id, kind, ref))",
        "CREATE TABLE IF NOT EXISTS tasks("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, description TEXT DEFAULT '',"
        "link TEXT, reward_usd REAL DEFAULT 0.01, max_completions INTEGER DEFAULT 0,"
        "completed_count INTEGER DEFAULT 0, active INTEGER DEFAULT 1,"
        "source TEXT DEFAULT 'admin', ad_id INTEGER, created_by INTEGER, created_at INTEGER)",
        "CREATE TABLE IF NOT EXISTS task_claims("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER, user_id INTEGER,"
        "status TEXT DEFAULT 'verifying', started_at INTEGER, verify_at INTEGER,"
        "credited_at INTEGER, UNIQUE(task_id, user_id))",
        "ALTER TABLE orders ADD COLUMN proof_image_b64 TEXT DEFAULT ''",
        "ALTER TABLE orders ADD COLUMN proof_image_mime TEXT DEFAULT ''",
        "ALTER TABLE advertisements ADD COLUMN screenshot_b64 TEXT DEFAULT ''",
        "ALTER TABLE advertisements ADD COLUMN screenshot_mime TEXT DEFAULT ''",
        "ALTER TABLE advertisements ADD COLUMN task_id INTEGER",
        "ALTER TABLE advertisements ADD COLUMN max_completions INTEGER DEFAULT 0",
        "ALTER TABLE advertisements ADD COLUMN reward_per_user REAL DEFAULT 0.02",
        "ALTER TABLE orders ADD COLUMN direction TEXT DEFAULT 'sell'",
        "ALTER TABLE orders ADD COLUMN liquidity_reserved INTEGER DEFAULT 0",
        "CREATE TABLE IF NOT EXISTS buy_liquidity("
        "symbol TEXT PRIMARY KEY, cap_amount REAL DEFAULT 0,"
        "buy_price_usd REAL DEFAULT 0, updated_at INTEGER)",
        "ALTER TABLE tokens ADD COLUMN token_type TEXT DEFAULT ''",
        "ALTER TABLE tokens ADD COLUMN discount_kes REAL DEFAULT 0",
        "ALTER TABLE tokens ADD COLUMN discount_type TEXT DEFAULT ''",
        "ALTER TABLE tokens ADD COLUMN status TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN restricted INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN device_hash TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN fingerprint_hash TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN device_whitelisted INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN device_seen_at INTEGER DEFAULT 0",
        "ALTER TABLE referral_credits ADD COLUMN reason TEXT DEFAULT ''",
        "ALTER TABLE tokens ADD COLUMN kes_per_usd REAL DEFAULT 0",
        "ALTER TABLE orders ADD COLUMN pro INTEGER DEFAULT 0",
        "ALTER TABLE tokens ADD COLUMN pro_included INTEGER DEFAULT 0",
        "ALTER TABLE tokens ADD COLUMN pro_min_amount REAL DEFAULT 0",
        "ALTER TABLE tokens ADD COLUMN pro_buy_price REAL DEFAULT 0",
        "ALTER TABLE tokens ADD COLUMN pro_sell_price REAL DEFAULT 0",
        "ALTER TABLE tokens ADD COLUMN pro_currency TEXT DEFAULT ''",
        "ALTER TABLE tokens ADD COLUMN buy_spread_pct REAL",
        "CREATE TABLE IF NOT EXISTS rate_history("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, price_usd REAL,"
        "created_at INTEGER)",
        "CREATE INDEX IF NOT EXISTS idx_rate_history "
        "ON rate_history(symbol, created_at)",
        "ALTER TABLE app_nonces ADD COLUMN device_hash TEXT DEFAULT ''",
        "ALTER TABLE app_nonces ADD COLUMN fingerprint_hash TEXT DEFAULT ''",
        "CREATE TABLE IF NOT EXISTS device_reward_claims("
        "device_hash TEXT PRIMARY KEY, user_id INTEGER, "
        "kind TEXT DEFAULT '', created_at INTEGER)",
        "CREATE TABLE IF NOT EXISTS payment_methods("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT, value TEXT,"
        "note TEXT DEFAULT '', for_escrow INTEGER DEFAULT 0,"
        "for_buy INTEGER DEFAULT 0, for_advertise INTEGER DEFAULT 0,"
        "active INTEGER DEFAULT 1, created_at INTEGER, updated_at INTEGER)",
        "ALTER TABLE tasks ADD COLUMN task_type TEXT DEFAULT 'auto'",
        "ALTER TABLE tasks ADD COLUMN req_screenshots INTEGER DEFAULT 0",
        "ALTER TABLE tasks ADD COLUMN req_link INTEGER DEFAULT 0",
        "ALTER TABLE tasks ADD COLUMN req_username INTEGER DEFAULT 0",
        "ALTER TABLE task_claims ADD COLUMN proof_link TEXT DEFAULT ''",
        "ALTER TABLE task_claims ADD COLUMN proof_username TEXT DEFAULT ''",
        "ALTER TABLE task_claims ADD COLUMN screenshot1_b64 TEXT DEFAULT ''",
        "ALTER TABLE task_claims ADD COLUMN screenshot1_mime TEXT DEFAULT ''",
        "ALTER TABLE task_claims ADD COLUMN screenshot2_b64 TEXT DEFAULT ''",
        "ALTER TABLE task_claims ADD COLUMN screenshot2_mime TEXT DEFAULT ''",
        "ALTER TABLE task_claims ADD COLUMN screenshot3_b64 TEXT DEFAULT ''",
        "ALTER TABLE task_claims ADD COLUMN screenshot3_mime TEXT DEFAULT ''",
        "ALTER TABLE task_claims ADD COLUMN submitted_at INTEGER",
        "ALTER TABLE task_claims ADD COLUMN decided_at INTEGER",
        "ALTER TABLE task_claims ADD COLUMN reject_reason TEXT DEFAULT ''",
        "CREATE TABLE IF NOT EXISTS support_messages("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, username TEXT,"
        "first_name TEXT, message TEXT, source TEXT DEFAULT 'app',"
        "status TEXT DEFAULT 'open', reply_text TEXT DEFAULT '',"
        "created_at INTEGER, replied_at INTEGER)",
    )
    # ONE pipeline round-trip for all DDL (was ~24 sequential HTTP calls on
    # every cold start — a big chunk of the admin-dashboard 504).
    try:
        fn = getattr(db, "execute_many", None)
        if fn is not None:
            fn([(ddl, ()) for ddl in ddls], tolerate=True)
        else:
            for ddl in ddls:
                try:
                    db.execute(ddl)
                except Exception:
                    pass  # column already exists etc.
    except Exception:
        pass
    try:
        if not q1("SELECT id FROM tasks WHERE link='https://t.me/crypto_loot001'"):
            db.execute("INSERT INTO tasks(title,description,link,reward_usd,"
                       "max_completions,active,source,created_at) "
                       "VALUES(?,?,?,?,?,1,'admin',?)",
                       ("Follow Our TG Channel",
                        "Join the CryptoLoot Telegram channel",
                        "https://t.me/crypto_loot001", 0.01, 0, int(time.time())))
    except Exception:
        pass
    ensure_crms_token()
    _schema_done = True
    _schema_db = db
    try:
        correct_paid_out_credits()
    except Exception:
        pass  # never block the app; bot startup retries



def ensure_crms_token():
    """Seed CRMS live if absent (idempotent; never overwrites Admin
    edits). DEX-tracked like ATOK; stock starts 0. Deposit defaults
    to Admin's EVM address on Polygon, editable in Edit Token."""
    try:
        if q1("SELECT symbol FROM tokens WHERE symbol='CRMS'"):
            return
        db.execute("UPDATE tokens SET sort=sort+1 WHERE sort>=8")
        db.execute(
            "INSERT INTO tokens(symbol,name,category,price_usd,market_id,"
            "discount_pct,referral_eligible,sort,pricing,price_kes,tiers,"
            "min_amount,deposit_info,token_type,status,kes_per_usd,active) "
            "VALUES('CRMS','CRMS (Cryptomus)','otc',0,NULL,0,1,8,'kes',0,'',"
            "0,?,'unlisted','live',0,1)", (CRMS_DEPOSIT_INFO,))
        db.execute("INSERT OR IGNORE INTO buy_liquidity(symbol,cap_amount,"
                   "buy_price_usd,updated_at) VALUES('CRMS',0,0,?)",
                   (int(time.time()),))
    except Exception:
        pass  # bot startup retries; never block the app


def admin_stats():
    ensure_schema()
    now = int(time.time())
    day_start = now - ((now + 3 * 3600) % 86400)  # midnight EAT
    # ONE query with subselects (was 11 sequential Turso round-trips).
    r = q1(
        "SELECT "
        "(SELECT COUNT(*) FROM users) users,"
        "(SELECT COUNT(*) FROM orders WHERE created_at>=?) orders_today,"
        "(SELECT COUNT(*) FROM orders WHERE status='pending_review') orders_pending,"
        "(SELECT COUNT(*) FROM orders WHERE status='awaiting_deposit') orders_awaiting,"
        "(SELECT COUNT(*) FROM withdrawals WHERE status='pending') withdrawals_pending,"
        "(SELECT COUNT(*) FROM support_messages WHERE status='open') support_open,"
        "(SELECT COALESCE(SUM(fee_usd),0) FROM escrows WHERE status='released') esc_fees,"
        "(SELECT COALESCE(SUM(fee_usd),0) FROM withdrawals WHERE status='paid') wd_fees,"
        "(SELECT COALESCE(SUM(cost_usd),0)/2 FROM advertisements "
        " WHERE status='task_live') ad_comm,"
        "(SELECT COALESCE(SUM(total_usd),0) FROM orders "
        " WHERE status='paid' AND direction='buy') buy_paid,"
        "(SELECT status FROM escrows WHERE status IN "
        "('awaiting_counterparty','awaiting_admin','awaiting_payment',"
        "'proof_submitted','funded','completed','disputed') "
        "ORDER BY created_at DESC LIMIT 1) escrow_status",
        (day_start,)) or {}
    spread = buy_spread_pct()
    buy_paid = r.get("buy_paid") or 0
    spread_est = buy_paid * spread / (100 + spread) if spread else 0
    esc_fees, wd_fees, ad_comm = (r.get("esc_fees") or 0, r.get("wd_fees") or 0,
                                  r.get("ad_comm") or 0)
    return {
        "users": r.get("users") or 0,
        "orders_today": r.get("orders_today") or 0,
        "orders_pending": r.get("orders_pending") or 0,
        "orders_awaiting": r.get("orders_awaiting") or 0,
        "withdrawals_pending": r.get("withdrawals_pending") or 0,
        "support_open": r.get("support_open") or 0,
        "escrow_status": r.get("escrow_status"),
        "revenue": {"escrow_fees_usd": round(esc_fees, 4),
                    "withdrawal_fees_usd": round(wd_fees, 4),
                    "advertise_commission_usd": round(ad_comm, 4),
                    "buy_spread_est_usd": round(spread_est, 4),
                    "total_est_usd": round(esc_fees + wd_fees + ad_comm
                                           + spread_est, 4)}}

_settings_cache = {"db": None, "ts": 0, "map": {}}  # db = object identity


def settings_map():
    """All settings in ONE query, cached 3s per warm instance.

    setting() used to be one Turso HTTP round-trip per key; the admin
    overview alone read ~15 keys (desk/testers/spread/texts/payments).
    Keyed by object identity so test fakes never share a cache.
    """
    now = time.time()
    if _settings_cache["db"] is db and now - _settings_cache["ts"] < 3:
        return _settings_cache["map"]
    m = {r["key"]: r["value"] for r in q("SELECT key,value FROM settings")}
    _settings_cache.update(db=db, ts=now, map=m)
    return m


def setting(key, default=None):
    try:
        return settings_map().get(key, default)
    except Exception:
        r = q1("SELECT value FROM settings WHERE key=?", (key,))
        return r["value"] if r else default


def set_setting(key, value):
    db.execute("INSERT INTO settings(key,value) VALUES(?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
    if _settings_cache["db"] is db:
        _settings_cache["map"][key] = str(value)
        _settings_cache["ts"] = time.time()


def desk_open():
    return setting("open", "1") == "1"


def tester_ids():
    try:
        return {int(x) for x in json.loads(setting("tester_ids", "[]"))}
    except Exception:
        return set()


def can_use_closed(user_id):
    return user_id in ADMIN_IDS or user_id in tester_ids()


RESTRICTED_MSG = ("⛔ Your account is restricted by Admin — you can browse rates "
                  "and the app, but you cannot sell, buy, use escrow or withdraw "
                  "right now. Contact 🆘 Support if you think this is a mistake.")


def is_restricted(user):
    if not user or user["id"] in ADMIN_IDS:
        return False
    try:
        return bool(user["restricted"])
    except Exception:
        return False

DEVICE_REWARD_MSG = ("⛔ This device already claimed rewards with another "
                     "account. Rewards (tasks, red packets and referral "
                     "withdrawals) are one account per device — trading is "
                     "still allowed. Contact 🆘 Support if you think this "
                     "is a mistake.")

def _clean_device_hash(v):
    v = str(v or "").strip().lower()
    return v if 16 <= len(v) <= 128 and all(
        c in "0123456789abcdef" for c in v) else ""


def record_device(user_id, device_hash, fingerprint_hash="", current=None):
    """Store the Mini App device fingerprint hash(es) for this account.

    device_hash includes the localStorage device id; fingerprint_hash is
    canvas/screen/timezone/language/hardware only, so it still matches
    when Telegram isolates web storage per account on the same phone.
    """
    dh, fh = _clean_device_hash(device_hash), _clean_device_hash(fingerprint_hash)
    if not dh and not fh:
        return
    if current is not None and (not dh or current.get("device_hash") == dh) \
            and (not fh or current.get("fingerprint_hash") == fh):
        return  # unchanged — no extra Turso round-trip per request
    try:
        ensure_schema()
        db.execute(
            "UPDATE users SET "
            "device_hash=CASE WHEN ?<>'' THEN ? ELSE device_hash END, "
            "fingerprint_hash=CASE WHEN ?<>'' THEN ? ELSE fingerprint_hash END, "
            "device_seen_at=? WHERE id=?",
            (dh, dh, fh, fh, int(time.time()), user_id))
        # Backfill: accounts that already earned rewards before this
        # feature claim their device on first login after deploy, so an
        # alt on the same phone cannot beat them to it.
        if q1("SELECT id FROM referral_credits WHERE referrer_id=? LIMIT 1",
              (user_id,)):
            register_device_reward(user_id, "existing_rewards")
    except Exception:
        pass  # device recording must never break auth/trading


def _user_device(user_id):
    ensure_schema()
    return q1("SELECT id,device_hash,fingerprint_hash,device_whitelisted "
              "FROM users WHERE id=?", (user_id,))


def _device_hashes(row):
    if not row:
        return []
    return [h for h in (row.get("device_hash"), row.get("fingerprint_hash"))
            if h]


def device_reward_blocked(user_id):
    """True when this device already claimed rewards under another account."""
    if user_id in ADMIN_IDS:
        return False
    row = _user_device(user_id)
    if not row or row.get("device_whitelisted"):
        return False
    hashes = _device_hashes(row)
    if not hashes:
        return False
    marks = ",".join("?" * len(hashes))
    return bool(q1(
        f"SELECT user_id FROM device_reward_claims "
        f"WHERE device_hash IN ({marks}) AND user_id<>? LIMIT 1",
        (*hashes, user_id)))


def check_device_reward(user_id):
    if device_reward_blocked(user_id):
        raise ValueError(DEVICE_REWARD_MSG)


def register_device_reward(user_id, kind):
    """Claim this device for rewards under user_id (first claimer wins)."""
    check_device_reward(user_id)
    if user_id in ADMIN_IDS:
        return
    row = _user_device(user_id)
    if not row or row.get("device_whitelisted"):
        return  # whitelisted accounts never lock the device for others
    for h in _device_hashes(row):
        db.execute("INSERT OR IGNORE INTO device_reward_claims"
                   "(device_hash,user_id,kind,created_at) VALUES(?,?,?,?)",
                   (h, user_id, str(kind or "")[:32], int(time.time())))


def referral_same_device(seller_id, referrer_id):
    """No referral bonus when invite + referrer are on the same device."""
    if not referrer_id or referrer_id in ADMIN_IDS:
        return False
    seller = _device_hashes(_user_device(seller_id))
    if not seller:
        return False
    if set(seller) & set(_device_hashes(_user_device(referrer_id))):
        return True
    marks = ",".join("?" * len(seller))
    return bool(q1(
        f"SELECT user_id FROM device_reward_claims "
        f"WHERE device_hash IN ({marks}) AND user_id=? LIMIT 1",
        (*seller, referrer_id)))


def admin_device_action(user_id, action):
    """Dashboard: whitelist/unwhitelist a user, or reset their device."""
    ensure_schema()
    target = int(user_id or 0)
    if target <= 0 or not q1("SELECT id FROM users WHERE id=?", (target,)):
        raise ValueError("User not found — they must /start the bot first.")
    if action == "whitelist":
        db.execute("UPDATE users SET device_whitelisted=1 WHERE id=?", (target,))
    elif action == "unwhitelist":
        db.execute("UPDATE users SET device_whitelisted=0 WHERE id=?", (target,))
    elif action == "reset":
        db.execute("UPDATE users SET device_hash='',fingerprint_hash='',"
                   "device_seen_at=0 WHERE id=?", (target,))
        db.execute("DELETE FROM device_reward_claims WHERE user_id=?", (target,))
    else:
        raise ValueError("Unknown device action.")
    row = _user_device(target)
    return {"ok": True, "user_id": target, "action": action,
            "device_whitelisted": bool(row and row.get("device_whitelisted"))}

# ---------------- editable texts + payment details (admin dashboard) ----------------
# Stored in settings (text_terms/text_privacy/text_welcome/text_reminder,
# pay_*); unset = built-in default below. Reset deletes the setting.
DEFAULT_WELCOME = ("👋 <b>{desk_name}</b> — {name}\n{status} · Support {support_hours}\n"
                   "💰 We buy Rubi, Sidra, ITLG, MEC, VERY, SLC, PI, WLD, Airtm & USDT — "
                   "sell in the Mini App, paid 1 min–6 hrs (M-Pesa/Binance/USDT). 🛒 Buy in-stock assets in the app too.\n"
                   "🤝 Escrow 5% deducted from price (min $1), Admin holds it.\n"
                   "🎁 Earn from tasks, referrals & red packets in the app.\n"
                   "👇 Tap <b>Open Desk</b> to start.")
DEFAULT_REMINDER = ("☀️ <b>CryptoLoot OTC Desk</b> — 🟢 OPEN\n"
                    "💰 Buying Rubi, Sidra, ITLG, MEC, VERY, SLC, PI, WLD, Airtm & USDT. Paid 1 min–6 hrs.\n"
                    "🤝 Escrow 5% deducted from price (min $1) · 🎁 Earn from tasks, referrals & red packets.\n"
                    "👇 Tap <b>Open Desk</b> — check today's rates & tasks.")
TEXT_DEFAULTS = {"terms": TERMS, "privacy": PRIVACY,
                 "welcome": DEFAULT_WELCOME, "reminder": DEFAULT_REMINDER}
TEXT_LIMITS = {"terms": 12000, "privacy": 6000, "welcome": 2000, "reminder": 2000}


def editable_text(key):
    v = setting("text_" + key)
    return v if v else TEXT_DEFAULTS[key]


def terms_text():
    return editable_text("terms")


def privacy_text():
    return editable_text("privacy")


def welcome_text(name, status):
    return (editable_text("welcome")
            .replace("{desk_name}", DESK_NAME).replace("{name}", str(name))
            .replace("{status}", status).replace("{support_hours}", SUPPORT_HOURS))


def reminder_text():
    return editable_text("reminder").replace("{desk_name}", DESK_NAME)


def plain_text(s):
    import re
    return re.sub(r"</?[a-zA-Z][^>]*>", "", s or "")


def editable_texts_public():
    return {k: {"value": plain_text(editable_text(k)) if k in ("terms", "privacy")
                else editable_text(k),
                "is_custom": setting("text_" + k) is not None}
            for k in TEXT_DEFAULTS}


def save_editable_text(key, value=None, reset=False):
    if key not in TEXT_DEFAULTS:
        raise ValueError("Unknown text — terms, privacy, welcome or reminder.")
    if reset:
        db.execute("DELETE FROM settings WHERE key=?", ("text_" + key,))
        if _settings_cache["db"] is db:
            _settings_cache["map"].pop("text_" + key, None)
        return editable_texts_public()
    value = str(value or "").strip()
    if not value:
        raise ValueError("Text cannot be empty — use Reset to restore the default.")
    if len(value) > TEXT_LIMITS[key]:
        raise ValueError(f"Text too long (max {TEXT_LIMITS[key]} characters).")
    set_setting("text_" + key, value)
    return editable_texts_public()


PAYMENT_KEYS = ("escrow_mpesa", "escrow_bsc", "buy_mpesa", "buy_bsc",
                "advertise_bsc")


def payment_detail(key):
    v = setting("pay_" + key)
    if v:
        return v
    return {"escrow_mpesa": ESCROW_MPESA, "escrow_bsc": ESCROW_BSC,
            "buy_mpesa": BUY_MPESA, "buy_bsc": BUY_BSC,
            "advertise_bsc": ADVERTISE_BSC}[key]


def payment_details_public():
    return {k: payment_detail(k) for k in PAYMENT_KEYS}


def save_payment_details(data):
    changed = []
    for k in PAYMENT_KEYS:
        if k in (data or {}):
            v = str(data[k] or "").strip()[:200]
            if not v:
                raise ValueError(f"{k} cannot be empty.")
            set_setting("pay_" + k, v)
            changed.append(k)
    if not changed:
        raise ValueError("Nothing to save.")
    return payment_details_public()


PAYMENT_PURPOSES = ("escrow", "buy", "advertise")


def _payment_method_public(r):
    d = dict(r)
    for k in ("for_escrow", "for_buy", "for_advertise", "active"):
        d[k] = bool(d.get(k))
    d["purposes"] = [p for p in PAYMENT_PURPOSES if d.get("for_" + p)]
    return d


def payment_methods_all():
    ensure_schema()
    return [_payment_method_public(r) for r in q(
        "SELECT * FROM payment_methods ORDER BY id")]


def payment_methods_for(purpose):
    if purpose not in PAYMENT_PURPOSES:
        return []
    ensure_schema()
    return [_payment_method_public(r) for r in q(
        f"SELECT * FROM payment_methods WHERE active=1 AND for_{purpose}=1 "
        "ORDER BY id")]


def payment_methods_text(purpose, html=False):
    """Extra receiving destinations for a purpose, as instruction lines."""
    rows = payment_methods_for(purpose)
    if not rows:
        return ""
    lines = ["Also accepted:"]
    for m in rows:
        note = f" ({m['note']})" if m.get("note") else ""
        if html:
            import html as _h
            lines.append(f"• {_h.escape(m['label'])}{_h.escape(note)}: "
                         f"<code>{_h.escape(m['value'])}</code>")
        else:
            lines.append(f"• {m['label']}{note}: {m['value']}")
    return "\n".join(lines)


def save_payment_method(data):
    """Admin CRUD for extra receiving destinations (Binance UID, ETH…)."""
    ensure_schema()
    data = data or {}
    action = str(data.get("action") or "add").strip().lower()
    if action == "delete":
        mid = int(data.get("id") or 0)
        _, rowcount, _ = db.execute(
            "DELETE FROM payment_methods WHERE id=?", (mid,))
        if not rowcount:
            raise ValueError("Payment method not found.")
        return payment_methods_all()
    if action not in ("add", "edit"):
        raise ValueError("Action must be add, edit or delete.")
    label = str(data.get("label") or "").strip()[:60]
    value = str(data.get("value") or "").strip()[:200]
    note = str(data.get("note") or "").strip()[:120]
    purposes = data.get("purposes")
    if isinstance(purposes, (list, tuple)):
        flags = {p: p in purposes for p in PAYMENT_PURPOSES}
    else:
        flags = {p: bool(data.get("for_" + p)) for p in PAYMENT_PURPOSES}
    if len(label) < 2:
        raise ValueError("Enter a label, e.g. Binance UID or ETH ERC20.")
    if not value:
        raise ValueError("Enter the address / UID / number.")
    if not any(flags.values()):
        raise ValueError("Tick at least one: Escrow, Buy payment or Advertise.")
    active = 1 if data.get("active", True) else 0
    now = int(time.time())
    if action == "add":
        db.execute(
            "INSERT INTO payment_methods(label,value,note,for_escrow,for_buy,"
            "for_advertise,active,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (label, value, note, int(flags["escrow"]), int(flags["buy"]),
             int(flags["advertise"]), active, now, now))
    else:
        mid = int(data.get("id") or 0)
        _, rowcount, _ = db.execute(
            "UPDATE payment_methods SET label=?,value=?,note=?,for_escrow=?,"
            "for_buy=?,for_advertise=?,active=?,updated_at=? WHERE id=?",
            (label, value, note, int(flags["escrow"]), int(flags["buy"]),
             int(flags["advertise"]), active, now, mid))
        if not rowcount:
            raise ValueError("Payment method not found.")
    return payment_methods_all()





def wallet_balance(user_id):
    return q1("SELECT COALESCE(SUM(amount_usd),0) s FROM referral_credits "
              "WHERE referrer_id=? AND paid_out=0 AND NOT EXISTS (SELECT 1 FROM orders o WHERE o.id=referral_credits.order_id AND o.status IN ('cancelled','rejected','expired'))", (user_id,))["s"]

def correct_paid_out_credits(force=False):
    """One-time repair (mirror of bot.py): credits marked paid_out with
    no matching PAID withdrawal return to unpaid balance; paid
    withdrawals are the per-user budget, consumed oldest first, so
    genuinely withdrawn money never resurrects. Settings-flag claim is
    atomic so bot/Vercel cannot both run it."""
    ensure_schema()  # adds reason column; no-op when called from it
    if not force:
        _rows, rowcount, _lid = db.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO NOTHING",
            ("credit_paidout_correction_v1", str(int(time.time()))))
        if not rowcount:
            return 0.0
        if _settings_cache["db"] is db:
            _settings_cache["map"]["credit_paidout_correction_v1"] = "1"
    try:
        budgets = {r["user_id"]: r["s"] or 0 for r in q(
            "SELECT user_id, COALESCE(SUM(amount_usd),0) s FROM withdrawals "
            "WHERE status='paid' GROUP BY user_id")}
        rows = q("SELECT * FROM referral_credits WHERE paid_out=1 "
                 "ORDER BY referrer_id, id")
        changed, remaining, current = 0.0, 0.0, None
        for c in rows:
            if c["referrer_id"] != current:
                current = c["referrer_id"]
                remaining = budgets.get(current, 0.0)
            amt = c["amount_usd"] or 0
            if remaining >= amt - 1e-9:
                remaining -= amt
            elif remaining > 1e-9:
                db.execute("UPDATE referral_credits SET amount_usd=?, paid_out=0 "
                           "WHERE id=?", (round(amt - remaining, 6), c["id"]))
                db.execute("INSERT INTO referral_credits(referrer_id,order_id,"
                           "amount_usd,paid_out,created_at,reason) "
                           "VALUES(?,?,?,?,?,?)",
                           (current, c["order_id"], round(remaining, 6), 1,
                            c["created_at"], c.get("reason") or ""))
                changed += amt - remaining
                remaining = 0.0
            else:
                db.execute("UPDATE referral_credits SET paid_out=0 WHERE id=?",
                           (c["id"],))
                changed += amt
        return round(changed, 6)
    except Exception:
        if not force:
            db.execute("DELETE FROM settings WHERE key=?",
                       ("credit_paidout_correction_v1",))
        raise


def credit_public(c):
    """History row: friendly label + earned/in-balance vs withdrawn."""
    oid = str(c.get("order_id") or "")
    reason = str(c.get("reason") or "").strip()
    if oid.startswith("ADMIN-"):
        label = "💰 Admin credit" + (f" · {reason}" if reason else "")
    elif oid.startswith("TASK-"):
        label = "🎯 Task reward"
    elif oid.startswith("RP-"):
        label = "🧧 Red packet"
    elif oid.startswith("WD-"):
        label = "🏧 Withdrawal"
    elif oid.startswith("CL-"):
        label = "👥 Referral bonus · " + oid
    else:
        label = oid or "credit"
    return {**c, "label": label, "reason": reason,
            "status_label": "withdrawn" if c.get("paid_out") else "in balance"}



# ---------------- trust score, levels, tasks ----------------
LEVELS = [(1, "Newbie", 0), (2, "Starter", 100), (3, "Trader", 300),
          (4, "Regular", 600), (5, "Pro", 1000), (6, "Expert", 1600),
          (7, "Veteran", 2500), (8, "Elite", 4000), (9, "Master", 6000),
          (10, "Legend", 10000)]


def _eat_date(ts=None):
    return time.strftime("%Y-%m-%d", time.gmtime((ts or time.time()) + 3 * 3600))


def record_activity(user_id, kind, trust_points=0, xp=0, ref=""):
    _, rowcount, _ = db.execute(
        "INSERT OR IGNORE INTO user_activity(user_id,kind,trust_points,xp,ref,created_at)"
        " VALUES(?,?,?,?,?,?)",
        (user_id, kind, int(trust_points), int(xp), str(ref), int(time.time())))
    return bool(rowcount)



def _count(sql, args):
    return q1(sql, args)["c"]


def _trust_from_counts(banned, paid, cancelled, rejected, esc_done,
                       esc_refunded_seller, tasks_done, refs, packets,
                       act_t, act_x):
    trust = (500 + min(paid * 10, 200) + min(esc_done * 25, 150)
             + min(tasks_done * 2, 100) + min(refs * 5, 100) + min(packets, 20)
             + (act_t or 0) - min(cancelled * 5, 100) - min(rejected * 10, 100)
             - esc_refunded_seller * 20)
    if banned:
        trust = 0
    trust = max(0, min(1000, int(trust)))
    xp = max(0, paid * 50 + esc_done * 100 + tasks_done * 10 + refs * 20
             + packets * 5 + (act_x or 0) - cancelled * 10)
    level, name, floor, nxt = LEVELS[0][0], LEVELS[0][1], 0, None
    for i, (lv, nm, need) in enumerate(LEVELS):
        if xp >= need:
            level, name, floor = lv, nm, need
            nxt = LEVELS[i + 1][2] if i + 1 < len(LEVELS) else None
    progress = 100 if nxt is None else round((xp - floor) * 100 / (nxt - floor))
    return {"trust": trust, "trust_max": 1000, "level": level, "level_name": name,
            "xp": xp, "xp_floor": floor, "xp_next": nxt, "progress_pct": progress,
            "paid_orders": paid, "escrows_done": esc_done,
            "tasks_done": tasks_done, "referrals": refs}


def trust_profiles_bulk(user_ids):
    """Trust for many users in ONE query (was 10 queries PER user — with
    200 users in the admin overview that alone was ~2,000 Turso HTTP
    round-trips and the direct cause of the dashboard HTTP 504)."""
    ids = [int(i) for i in dict.fromkeys(user_ids or [])]
    if not ids:
        return {}
    ensure_schema()
    marks = " UNION ALL ".join("SELECT ? AS id" for _ in ids)
    rows = q(
        "SELECT ids.id AS id, COALESCE(u.banned,0) AS banned,"
        "(SELECT COUNT(*) FROM orders o WHERE o.user_id=ids.id AND o.status='paid') paid,"
        "(SELECT COUNT(*) FROM orders o WHERE o.user_id=ids.id AND o.status='cancelled') cancelled,"
        "(SELECT COUNT(*) FROM orders o WHERE o.user_id=ids.id AND o.status='rejected') rejected,"
        "(SELECT COUNT(*) FROM escrows e WHERE e.status IN ('released','completed')"
        " AND (e.buyer_id=ids.id OR e.seller_id=ids.id)) esc_done,"
        "(SELECT COUNT(*) FROM escrows e WHERE e.status='refunded'"
        " AND e.seller_id=ids.id) esc_refunded,"
        "(SELECT COUNT(*) FROM task_claims tc WHERE tc.user_id=ids.id"
        " AND tc.status='credited') tasks_done,"
        "(SELECT COUNT(*) FROM users r WHERE r.referrer_id=ids.id) refs,"
        "(SELECT COUNT(*) FROM red_packet_claims c WHERE c.user_id=ids.id) packets,"
        "COALESCE((SELECT SUM(trust_points) FROM user_activity a"
        " WHERE a.user_id=ids.id AND a.kind<>'checkin'),0) act_t,"
        "COALESCE((SELECT SUM(xp) FROM user_activity a"
        " WHERE a.user_id=ids.id AND a.kind<>'checkin'),0) act_x "
        f"FROM ({marks}) ids LEFT JOIN users u ON u.id=ids.id", tuple(ids))
    out = {}
    for r in rows:
        out[r["id"]] = _trust_from_counts(
            r["banned"], r["paid"], r["cancelled"], r["rejected"], r["esc_done"],
            r["esc_refunded"], r["tasks_done"], r["refs"], r["packets"],
            r["act_t"], r["act_x"])
    for i in ids:  # unknown user: same shape, base profile
        out.setdefault(i, _trust_from_counts(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0))
    return out


def trust_profile(user_id):
    return trust_profiles_bulk([user_id])[int(user_id)]

def validate_image_b64(data_b64, label="Screenshot"):
    import base64 as _b64
    raw_b64 = str(data_b64 or "")
    if "," in raw_b64 and raw_b64.startswith("data:"):
        raw_b64 = raw_b64.split(",", 1)[1]
    if not raw_b64:
        raise ValueError(f"{label} is required — upload a JPG/PNG screenshot.")
    try:
        raw = _b64.b64decode(raw_b64, validate=True)
    except Exception:
        raise ValueError(f"{label} could not be read — upload a JPG/PNG.")
    if len(raw) > IMAGE_MAX_BYTES:
        raise ValueError(f"{label} too big — max 500KB. The app compresses it; try a smaller image.")
    if raw[:3] == b"\xff\xd8\xff":
        return raw_b64, "image/jpeg"
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return raw_b64, "image/png"
    raise ValueError(f"{label} must be a JPG or PNG image.")


def deposit_copy(deposit_info):
    import re
    text = (deposit_info or "").replace("<code>", " ").replace("</code>", " ")
    m = re.search(r"0x[0-9a-fA-F]{40}", text) or \
        re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text) or \
        re.search(r"\b\d{6,}\b", text) or \
        re.search(r"\b[A-Z0-9]{30,}\b", text) or \
        re.search(r"\bme1[0-9a-z]{20,}\b", text)
    return m.group(0) if m else ""


def task_public(t, uid):
    claim = q1("SELECT * FROM task_claims WHERE task_id=? AND user_id=?", (t["id"], uid))
    d = dict(t)
    d["task_type"] = d.get("task_type") or "auto"
    d["req_screenshots"] = int(d.get("req_screenshots") or 0)
    d["req_link"] = bool(d.get("req_link"))
    d["req_username"] = bool(d.get("req_username"))
    d["spots_left"] = (None if not t["max_completions"]
                       else max(0, t["max_completions"] - t["completed_count"]))
    d["my_status"] = claim["status"] if claim else None
    d["reject_reason"] = (claim.get("reject_reason") or "") if claim else ""
    d["verify_at"] = claim["verify_at"] if claim else None
    d["seconds_left"] = (max(0, claim["verify_at"] - int(time.time()))
                         if claim and claim["status"] == "verifying" else 0)
    return d


def list_tasks(uid):
    ensure_schema()
    settle_due_task_claims()
    return [task_public(t, uid) for t in q(
        """SELECT * FROM tasks WHERE active=1 AND NOT EXISTS
           (SELECT 1 FROM task_claims c WHERE c.task_id=tasks.id
            AND c.user_id=? AND c.status='credited') ORDER BY id""", (uid,))]


def start_task(uid, task_id):
    ensure_schema()
    settle_due_task_claims()
    t = q1("SELECT * FROM tasks WHERE id=? AND active=1", (task_id,))
    if not t:
        raise ValueError("Task not available.")
    if (t.get("task_type") or "auto") == "manual":
        raise ValueError("This is a manual-review task — submit your proof "
                         "in the app (Referrals → Tasks).")
    existing = q1("SELECT * FROM task_claims WHERE task_id=? AND user_id=?",
                  (task_id, uid))
    if existing:
        if existing["status"] == "credited":
            raise ValueError("You already completed this task — one claim per user.")
        return task_public(t, uid)
    check_device_reward(uid)  # one rewards account per device
    _, rowcount, _ = db.execute(
        "UPDATE tasks SET completed_count=completed_count+1 WHERE id=? "
        "AND active=1 AND (max_completions=0 OR completed_count<max_completions)",
        (task_id,))
    if not rowcount:
        raise ValueError("This task is fully claimed (first come, first served).")
    try:
        db.execute("INSERT INTO task_claims(task_id,user_id,status,started_at,verify_at)"
                   " VALUES(?,?,'verifying',?,?)",
                   (task_id, uid, int(time.time()),
                    int(time.time()) + TASK_VERIFY_SECONDS))
    except Exception:
        db.execute("UPDATE tasks SET completed_count=completed_count-1 WHERE id=?", (task_id,))
        raise ValueError("You already started this task — one claim per user.")
    return task_public(q1("SELECT * FROM tasks WHERE id=?", (task_id,)), uid)


def settle_due_task_claims(now=None):
    ensure_schema()
    now = int(now or time.time())
    rows = q("SELECT c.*, t.reward_usd FROM task_claims c JOIN tasks t ON t.id=c.task_id "
             "WHERE c.status='verifying' AND c.verify_at<=?", (now,))
    credited = 0
    for c in rows:
        if device_reward_blocked(c["user_id"]):
            # second account on a rewards-claimed device: no credit, free spot
            _, rowcount, _ = db.execute(
                "UPDATE task_claims SET status='blocked' "
                "WHERE id=? AND status='verifying'", (c["id"],))
            if rowcount:
                db.execute("UPDATE tasks SET completed_count="
                           "MAX(completed_count-1,0) WHERE id=?", (c["task_id"],))
            continue
        _, rowcount, _ = db.execute(
            "UPDATE task_claims SET status='credited',credited_at=? "
            "WHERE id=? AND status='verifying'", (now, c["id"]))
        if not rowcount:
            continue
        register_device_reward(c["user_id"], "task")
        db.execute("INSERT INTO referral_credits(referrer_id,order_id,amount_usd,created_at)"
                   " VALUES(?,?,?,?)",
                   (c["user_id"], f"TASK-{c['task_id']}", c["reward_usd"], now))
        credited += 1
    return credited


def create_task(title, link, reward_usd, max_completions, description="",
                source="admin", ad_id=None, created_by=None,
                task_type="auto", req_screenshots=0, req_link=False,
                req_username=False):
    ensure_schema()
    title = str(title or "").strip()[:120]
    link = str(link or "").strip()[:300]
    if not title:
        raise ValueError("Task needs a title.")
    task_type = str(task_type or "auto").strip().lower()
    if task_type not in ("auto", "manual"):
        raise ValueError("Task type must be auto or manual.")
    if source == "advertiser":
        task_type = "auto"  # advertiser tasks always auto-verify (5 min)
    try:
        req_screenshots = int(req_screenshots or 0)
    except (TypeError, ValueError):
        raise ValueError("Screenshots required must be 0, 1, 2 or 3.")
    if task_type == "auto":
        req_screenshots, req_link, req_username = 0, False, False
        if not link.startswith(("https://", "http://", "t.me/", "@")):
            raise ValueError("Task link must be a full https:// link.")
    else:
        if not (0 <= req_screenshots <= 3):
            raise ValueError("Screenshots required must be 0, 1, 2 or 3.")
        req_link, req_username = bool(req_link), bool(req_username)
        if not req_screenshots and not req_link and not req_username:
            raise ValueError("Manual task: choose at least one proof — "
                             "screenshots, a link, or account username.")
        if link and not link.startswith(("https://", "http://", "t.me/", "@")):
            raise ValueError("Task link must be a full https:// link.")
    reward = round(float(reward_usd or 0), 4)
    if reward <= 0:
        raise ValueError("Task reward must be above $0.")
    _, _, last = db.execute(
        "INSERT INTO tasks(title,description,link,reward_usd,max_completions,"
        "active,source,ad_id,created_by,created_at,task_type,req_screenshots,"
        "req_link,req_username) VALUES(?,?,?,?,?,1,?,?,?,?,?,?,?,?)",
        (title, str(description or "")[:500], link, reward,
         int(max_completions or 0), source, ad_id, created_by, int(time.time()),
         task_type, req_screenshots, 1 if req_link else 0,
         1 if req_username else 0))
    return q1("SELECT * FROM tasks WHERE id=?", (last,))


def submit_manual_task(uid, task_id, screenshots=None, proof_link="",
                       proof_username=""):
    """Manual-review claim: proof in, spot reserved, NO credit until Admin
    approves. Rejected/blocked claims may resubmit while spots remain."""
    ensure_schema()
    t = q1("SELECT * FROM tasks WHERE id=? AND active=1", (task_id,))
    if not t or (t.get("task_type") or "auto") != "manual":
        raise ValueError("Manual task not available.")
    existing = q1("SELECT * FROM task_claims WHERE task_id=? AND user_id=?",
                  (task_id, uid))
    if existing and existing["status"] == "credited":
        raise ValueError("You already completed this task — one claim per user.")
    if existing and existing["status"] == "under_review":
        raise ValueError("Your proof is already under review for this task.")
    if existing and existing["status"] == "verifying":
        raise ValueError("You already started this task — one claim per user.")
    check_device_reward(uid)  # one rewards account per device
    shots = [x for x in (screenshots or []) if str(x or "").strip()]
    need = int(t.get("req_screenshots") or 0)
    if len(shots) < need:
        raise ValueError(f"Upload {need} screenshot{'s' if need != 1 else ''} "
                         "as proof for this task.")
    if len(shots) > 3:
        raise ValueError("Max 3 screenshots.")
    clean = [validate_image_b64(x, f"Screenshot {i + 1}")
             for i, x in enumerate(shots)]
    while len(clean) < 3:
        clean.append(("", ""))
    proof_link = str(proof_link or "").strip()[:500]
    proof_username = str(proof_username or "").strip()[:120]
    if t.get("req_link"):
        if not proof_link.startswith(("https://", "http://")):
            raise ValueError("Paste the link Admin asked for (full https:// link).")
    if t.get("req_username") and not proof_username:
        raise ValueError("Enter the account username you registered with.")
    # reserve the spot atomically (FCFS), then write the claim
    _, rowcount, _ = db.execute(
        "UPDATE tasks SET completed_count=completed_count+1 WHERE id=? "
        "AND active=1 AND (max_completions=0 OR completed_count<max_completions)",
        (task_id,))
    if not rowcount:
        raise ValueError("This task is fully claimed (first come, first served).")
    now = int(time.time())
    vals = (proof_link, proof_username,
            clean[0][0], clean[0][1], clean[1][0], clean[1][1],
            clean[2][0], clean[2][1], now)
    try:
        if existing:  # resubmit after reject/blocked: reuse the claim row
            _, rc, _ = db.execute(
                "UPDATE task_claims SET status='under_review',proof_link=?,"
                "proof_username=?,screenshot1_b64=?,screenshot1_mime=?,"
                "screenshot2_b64=?,screenshot2_mime=?,screenshot3_b64=?,"
                "screenshot3_mime=?,submitted_at=?,decided_at=NULL,"
                "reject_reason='' WHERE id=? AND status IN ('rejected','blocked')",
                (*vals, existing["id"]))
            if not rc:
                raise ValueError("Your proof is already under review for this task.")
            claim_id = existing["id"]
        else:
            _, _, claim_id = db.execute(
                "INSERT INTO task_claims(task_id,user_id,status,started_at,"
                "proof_link,proof_username,screenshot1_b64,screenshot1_mime,"
                "screenshot2_b64,screenshot2_mime,screenshot3_b64,"
                "screenshot3_mime,submitted_at) "
                "VALUES(?,?,'under_review',?,?,?,?,?,?,?,?,?,?)",
                (task_id, uid, now, *vals))
    except Exception:
        db.execute("UPDATE tasks SET completed_count=MAX(completed_count-1,0) "
                   "WHERE id=?", (task_id,))
        raise
    queue("task_submitted", {"claim_id": claim_id, "task_id": task_id,
                             "user_id": uid})
    return task_public(q1("SELECT * FROM tasks WHERE id=?", (task_id,)), uid)


def pending_task_reviews():
    ensure_schema()
    rows = q(
        "SELECT c.id claim_id,c.task_id,c.user_id,c.proof_link,"
        "c.proof_username,c.submitted_at,t.title,t.reward_usd,"
        "u.username,u.first_name,"
        "(c.screenshot1_b64<>'') s1,(c.screenshot2_b64<>'') s2,"
        "(c.screenshot3_b64<>'') s3 "
        "FROM task_claims c JOIN tasks t ON t.id=c.task_id "
        "LEFT JOIN users u ON u.id=c.user_id "
        "WHERE c.status='under_review' ORDER BY c.submitted_at,c.id")
    for r in rows:
        r["screenshots"] = int(bool(r.pop("s1"))) + int(bool(r.pop("s2"))) \
            + int(bool(r.pop("s3")))
    return rows


def decide_task_claim(claim_id, approve, reason=""):
    """Admin approve (credit wallet) / reject (free spot, can resubmit).
    Atomic: only an under_review claim can be decided, exactly once."""
    ensure_schema()
    c = q1("SELECT c.*,t.title,t.reward_usd FROM task_claims c "
           "JOIN tasks t ON t.id=c.task_id WHERE c.id=?", (int(claim_id or 0),))
    if not c or c["status"] != "under_review":
        raise ValueError("That task claim is not under review.")
    now = int(time.time())
    if approve:
        check_device_reward(c["user_id"])  # guard again at credit time
        _, rc, _ = db.execute(
            "UPDATE task_claims SET status='credited',credited_at=?,"
            "decided_at=? WHERE id=? AND status='under_review'",
            (now, now, c["id"]))
        if not rc:
            raise ValueError("That task claim was already decided.")
        register_device_reward(c["user_id"], "task")
        db.execute("INSERT INTO referral_credits(referrer_id,order_id,"
                   "amount_usd,created_at) VALUES(?,?,?,?)",
                   (c["user_id"], f"TASK-{c['task_id']}", c["reward_usd"], now))
    else:
        reason = str(reason or "").strip()[:300]
        _, rc, _ = db.execute(
            "UPDATE task_claims SET status='rejected',decided_at=?,"
            "reject_reason=? WHERE id=? AND status='under_review'",
            (now, reason, c["id"]))
        if not rc:
            raise ValueError("That task claim was already decided.")
        db.execute("UPDATE tasks SET completed_count=MAX(completed_count-1,0) "
                   "WHERE id=?", (c["task_id"],))
    queue("task_decided", {"claim_id": c["id"], "task_id": c["task_id"],
                           "user_id": c["user_id"], "approve": bool(approve),
                           "reason": str(reason or "")[:300]})
    return {"claim_id": c["id"], "status": "credited" if approve else "rejected",
            "user_id": c["user_id"], "reward_usd": c["reward_usd"]}


def task_history(uid):
    """History rows for manual claims not yet credited (credited ones show
    as the wallet credit row, so they are not duplicated here)."""
    ensure_schema()
    rows = q("SELECT c.status,c.submitted_at,c.decided_at,c.reject_reason,"
             "t.title,t.reward_usd FROM task_claims c "
             "JOIN tasks t ON t.id=c.task_id WHERE c.user_id=? "
             "AND c.status IN ('under_review','rejected') "
             "ORDER BY COALESCE(c.decided_at,c.submitted_at) DESC LIMIT 30",
             (uid,))
    out = []
    for r in rows:
        label = "🎯 Task · " + (r["title"] or "task")
        if r["status"] == "under_review":
            status = "under review"
        else:
            status = "rejected" + (f" · {r['reject_reason']}"
                                   if r.get("reject_reason") else "")
        out.append({"label": label, "amount_usd": r["reward_usd"],
                    "status_label": status,
                    "created_at": r.get("decided_at") or r.get("submitted_at") or 0})
    return out


def _hash(s):
    return hashlib.sha256(s.encode()).hexdigest()


# ---------------- pricing (mirrors bot.py) ----------------
_price_cache = {}
_change_cache = {}


def market_price_usd(market_id):
    now = time.time()
    hit = _price_cache.get(market_id)
    if hit and now - hit[0] < 60:
        return hit[1]
    try:
        url = ("https://api.coingecko.com/api/v3/simple/price?ids="
               + urllib.parse.quote(market_id) + "&vs_currencies=usd&include_24hr_change=true")
        req = urllib.request.Request(url, headers={"User-Agent": "CLOTD/1.0"})
        with urllib.request.urlopen(req, timeout=3) as r:
            data = json.loads(r.read())
        price = float(data[market_id]["usd"])
        _price_cache[market_id] = (now, price)
        ch = data[market_id].get("usd_24h_change")
        if ch is not None:
            _change_cache[market_id] = (now, float(ch))
        return price
    except Exception:
        return hit[1] if hit else None


def fmt_price(p):
    if p is None:
        return "rate updating"
    if p >= 1:
        return f"${p:,.4f}".rstrip("0").rstrip(".")
    return f"${p:.6f}".rstrip("0").rstrip(".")


def slc_market_price_usd():
    """Live SLC/USDT from MEXC public API, cached 60s, fallback last known."""
    now = time.time()
    hit = _price_cache.get("SLCUSDT")
    if hit and now - hit[0] < 60:
        return hit[1]
    try:
        req = urllib.request.Request(
            "https://api.mexc.com/api/v3/ticker/24hr?symbol=SLCUSDT",
            headers={"User-Agent": "CLOTD/1.0"})
        with urllib.request.urlopen(req, timeout=3) as r:
            tick = json.loads(r.read())
            price = float(tick.get("lastPrice") or tick["price"])
            ch = tick.get("priceChangePercent")
            if ch is not None:
                # MEXC returns a fraction (0.0079 = +0.79%)
                _change_cache["SLCUSDT"] = (now, float(ch) * 100.0)
        if price > 0:
            _price_cache["SLCUSDT"] = (now, price)
            return price
    except Exception as e:
        print("SLC market price error", e)
    return hit[1] if hit else SLC_FALLBACK_USD



def _db_rows(sql, args=()):
    return q(sql, args)


def _db_exec(sql, args=()):
    db.execute(sql, args)


# ---------------- tracked tokens (SLC MEXC + ATOK/CRMS DEX) ----------------
# Payout = amount x live USD price x kes_per_usd (KSh paid per $1 worth).
# SLC default KSh105, ATOK/CRMS default KSh100; Admin can change per token
# (tokens.kes_per_usd, 0 = default). ATOK = Atok on BSC
# 0x900650c66c8d317df5cacc2ea0d2f39549ba8632, price via DexScreener
# public API (highest-liquidity BSC pair; liquidity is thin ~$300, so
# sanity bounds + last-known fallback guard the quote).
ATOK_CONTRACT = "0x900650c66c8d317df5cacc2ea0d2f39549ba8632"
ATOK_FALLBACK_USD = 0.00032  # last known DEX price if DexScreener down
# CRMS = Cryptomus token on Polygon; DEX liquidity is very thin, so
# sanity bounds + last-known fallback guard the quote like ATOK.
CRMS_CONTRACT = "0x4d47b90fb03b5c35960ebcdccfe30b1e48e36589"
CRMS_FALLBACK_USD = 0.0117  # last known DEX price if DexScreener down
CRMS_DEPOSIT_INFO = ("Send CRMS (Polygon network only) to:\n"
                     "<code>0x43594ab1cc1eae018c14ae3bddba2c842621d057</code>\n"
                     "⚠️ Polygon network only — wrong network = lost funds.")
DEX_TRACKED = {
    "ATOK": {"contract": ATOK_CONTRACT, "chain": "bsc",
             "fallback": ATOK_FALLBACK_USD, "max_price": 0.01,
             "cache": "ATOKUSD"},
    # DexScreener returns pairs:null for CRMS, so GeckoTerminal
    # (polygon_pos) is the fallback feed that actually has its pool.
    "CRMS": {"contract": CRMS_CONTRACT, "chain": "polygon",
             "fallback": CRMS_FALLBACK_USD, "max_price": 2.0,
             "cache": "CRMSUSD", "gecko_network": "polygon_pos"},
}
TRACKED_KES_PER_USD_DEFAULTS = {"SLC": 105.0, "ATOK": 100.0, "CRMS": 100.0}


def dex_market_price_usd(sym):
    """Live DEX USD price from DexScreener (highest-liquidity pair on
    the token's chain), cached 60s, sanity-bounded, fallback last
    known. Also fills the 24h change cache for the Market bracket."""
    cfg = DEX_TRACKED[sym]
    now = time.time()
    hit = _price_cache.get(cfg["cache"])
    if hit and now - hit[0] < 60:
        return hit[1]
    try:
        req = urllib.request.Request(
            "https://api.dexscreener.com/latest/dex/tokens/" + cfg["contract"],
            headers={"User-Agent": "CLOTD/1.0"})
        with urllib.request.urlopen(req, timeout=3) as r:
            data = json.loads(r.read())
        pairs = [p for p in (data.get("pairs") or [])
                 if p.get("chainId") == cfg["chain"] and p.get("priceUsd")]
        if pairs:
            best = max(pairs, key=lambda p: float(
                (p.get("liquidity") or {}).get("usd") or 0))
            price = float(best["priceUsd"])
            if 0 < price < cfg["max_price"]:  # sanity bound per token
                _price_cache[cfg["cache"]] = (now, price)
                ch = (best.get("priceChange") or {}).get("h24")
                if ch is not None:
                    _change_cache[cfg["cache"]] = (now, float(ch))
                return price
    except Exception as e:
        print(sym, "market price error", e)
    # DexScreener has no pair for some listed tokens (CRMS: pairs null);
    # fall back to GeckoTerminal pools for the same contract.
    if cfg.get("gecko_network"):
        price = _geckoterminal_price_usd(sym, cfg, now)
        if price is not None:
            return price
    return hit[1] if hit else cfg["fallback"]


def _geckoterminal_price_usd(sym, cfg, now):
    """GeckoTerminal pools fallback: highest-reserve pool's
    base_token_price_usd + price_change_percentage.h24, same cache
    keys and sanity bounds as DexScreener. None if unusable."""
    try:
        req = urllib.request.Request(
            "https://api.geckoterminal.com/api/v2/networks/"
            + cfg["gecko_network"] + "/tokens/" + cfg["contract"] + "/pools",
            headers={"User-Agent": "CLOTD/1.0",
                     "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as r:
            data = json.loads(r.read())
        pools = []
        for p in (data.get("data") or []):
            a = p.get("attributes") or {}
            try:
                if 0 < float(a.get("base_token_price_usd") or 0) < cfg["max_price"]:
                    pools.append(a)
            except Exception:
                pass
        if not pools:
            return None
        def _reserve(a):
            try:
                return float(a.get("reserve_in_usd") or 0)
            except Exception:
                return 0.0
        best = max(pools, key=_reserve)
        price = float(best["base_token_price_usd"])
        if not (0 < price < cfg["max_price"]):
            return None
        _price_cache[cfg["cache"]] = (now, price)
        ch = (best.get("price_change_percentage") or {}).get("h24")
        if ch is not None:
            _change_cache[cfg["cache"]] = (now, float(ch))
        return price
    except Exception as e:
        print(sym, "geckoterminal price error", e)
        return None


def atok_market_price_usd():
    """Live ATOK/USD from DexScreener, cached 60s, fallback last known."""
    return dex_market_price_usd("ATOK")


def crms_market_price_usd():
    """Live CRMS/USD (Polygon): DexScreener, GeckoTerminal
    fallback (DexScreener pairs:null), cached 60s, last-known fallback."""
    return dex_market_price_usd("CRMS")

def tracked_symbol(tok):
    sym = str(_tok(tok, "symbol", "") or "").upper()
    return sym if sym in TRACKED_KES_PER_USD_DEFAULTS else None


def kes_per_usd(tok):
    """KSh the desk pays per $1 worth of a tracked token (admin-set)."""
    try:
        v = float(_tok(tok, "kes_per_usd", 0) or 0)
    except Exception:
        v = 0
    if v > 0:
        return v
    return TRACKED_KES_PER_USD_DEFAULTS.get(tracked_symbol(tok) or "", 0)


def tracked_market_usd(tok):
    sym = tracked_symbol(tok)
    if sym == "SLC":
        return slc_market_price_usd()
    if sym == "ATOK":
        return atok_market_price_usd()
    if sym == "CRMS":
        return crms_market_price_usd()
    return None


def tracked_display(tok, market_usd=None):
    m = market_usd if market_usd is not None else tracked_market_usd(tok)
    if not m:
        return "rate updating"
    kes = m * kes_per_usd(tok)
    return f"KSh {kes:.4f} (\u2248{fmt_usd_equiv(kes)}) each"


def usd_rate_display(p):
    """USD-priced rate with KSh equivalent in brackets (reverse of KSh->$)."""
    return f"{fmt_price(p)} (\u2248KSh {_trim_num(p * USD_KES, 4)}) each"


# ---------------- Pro Mode (bulk, Admin-set per-token prices) ----------------
# Toggle on Sell/Buy pages. Admin picks which tokens are in Pro and sets,
# per token: minimum amount (token units, not $), the Pro price we BUY at
# (user sells to desk) and the Pro price we SELL at (user buys from desk),
# in KSh or USD. Only included tokens appear in Pro mode; the user sees
# only the final price in the quote.
def pro_currency(tok):
    cur = str(_tok(tok, "pro_currency") or "").lower()
    if cur in ("kes", "usd"):
        return cur
    return "kes" if (_tok(tok, "pricing") or "usd") in ("kes", "tiered_kes", "market") else "usd"


def pro_token_config(tok):
    def _f(key):
        try:
            return float(_tok(tok, key) or 0)
        except Exception:
            return 0.0
    return {"symbol": tok["symbol"], "name": _tok(tok, "name") or tok["symbol"],
            "included": bool(_tok(tok, "pro_included")),
            "min_amount": _f("pro_min_amount"),
            "buy_price": _f("pro_buy_price"),
            "sell_price": _f("pro_sell_price"),
            "currency": pro_currency(tok)}


def pro_settings(tokens=None):
    if tokens is None:
        try:
            tokens = all_tokens()
        except Exception:
            tokens = []
    return {"enabled": setting("pro_enabled", "1") == "1",
            "usd_kes": USD_KES,
            "tokens": [pro_token_config(t) for t in tokens]}


def pro_public():
    s = pro_settings()
    inc = [t for t in s["tokens"] if t["included"]]
    # Buy-side Pro needs enough stock for at least one minimum trade:
    # stock below the token's Pro minimum hides it from the Buy Pro
    # list (Sell Pro is unaffected -- Admin is buying, not selling).
    try:
        liq = buy_liquidity_map()
    except Exception:
        liq = {}
    buy_inc = [t for t in inc
               if liq.get(t["symbol"], 0) > 0
               and liq.get(t["symbol"], 0) >= t["min_amount"]]
    return {"enabled": bool(s["enabled"] and inc),
            "symbols": [t["symbol"] for t in inc],
            "buy_symbols": [t["symbol"] for t in buy_inc],
            "mins": {t["symbol"]: t["min_amount"] for t in inc}}


def pro_buy_stock_error(tok, stock):
    """Clear out-of-stock message when Buy Pro cannot fill even one
    minimum trade (stock < pro_min_amount); None when it can."""
    cfg = pro_token_config(tok)
    if cfg["included"] and stock < cfg["min_amount"]:
        return (f"⭐ {tok['symbol']} is Low liquidity — out of stock for Pro Mode right "
                f"now — Pro starts from {cfg['min_amount']:g} "
                f"{tok['symbol']} and stock is below that. Try Normal "
                "mode or check back later.")
    return None


def pro_quote(tok, amount, direction):
    """direction 'sell' = user sells to desk (we buy at pro_buy_price),
    'buy' = user buys from desk (we sell at pro_sell_price).
    Raises ValueError if token not in Pro / below its minimum amount."""
    if setting("pro_enabled", "1") != "1":
        raise ValueError("Pro Mode is off right now — use Normal mode.")
    cfg = pro_token_config(tok)
    if not cfg["included"]:
        raise ValueError(f"⭐ {tok['symbol']} is not in Pro Mode — "
                         "pick a Pro asset or switch to Normal mode.")
    amount = float(amount)
    if amount < cfg["min_amount"]:
        raise ValueError(
            f"⭐ Pro Mode for {tok['symbol']} starts from "
            f"{cfg['min_amount']:g} {tok['symbol']} — this trade is "
            f"{amount:g}. Increase the amount or switch to Normal mode.")
    price = cfg["buy_price"] if direction == "sell" else cfg["sell_price"]
    if price <= 0:
        raise ValueError("Pro price is updating — try Normal mode.")
    if cfg["currency"] == "kes":
        total_kes = amount * price
        qq = {"price_usd": price / USD_KES, "total_usd": total_kes / USD_KES,
              "total_kes": total_kes, "display": kes_rate_display(price)}
    else:
        total_usd = amount * price
        qq = {"price_usd": price, "total_usd": total_usd,
              "total_kes": total_usd * USD_KES,
              "display": usd_rate_display(price)}
    qq["pro"] = True
    return qq


# ---------------- 24h % from buy-rate history ----------------
# Desk %: % change of the desk buy rate vs ~24h ago, from rate_history
# snapshots (on rate change + throttled rates-board reads), for every
# non-exchange token. Listed/market tokens (PI/WLD/SLC/ATOK/CRMS/any market
# type) show a SECOND real-market % in brackets; exchange assets show
# none; zero stock desk % is 0% but the market bracket stays real
# (Admin rules 2027-01-01).
def _hist_rows():
    try:
        return _db_rows("SELECT symbol,price_usd,created_at FROM rate_history "
                        "WHERE created_at>=? ORDER BY created_at",
                        (int(time.time()) - 30 * 86400,))
    except Exception:
        return []


def _hist_map(rows=None):
    m = {}
    for r in (rows if rows is not None else _hist_rows()):
        m.setdefault(r["symbol"], []).append(
            (int(r["created_at"]), float(r["price_usd"] or 0)))
    return m


def record_rate_snapshot(symbol, price_usd, force=False, throttle_change=False):
    if not symbol or not price_usd or price_usd <= 0:
        return
    try:
        now = int(time.time())
        rows = _db_rows("SELECT price_usd,created_at FROM rate_history "
                        "WHERE symbol=? ORDER BY created_at DESC LIMIT 1",
                        (symbol,))
        if rows and not force:
            last_t, last_p = int(rows[0]["created_at"]), float(rows[0]["price_usd"] or 0)
            changed = last_p > 0 and abs(price_usd - last_p) / last_p > 0.001
            if now - last_t < 6 * 3600 and (throttle_change or not changed):
                return
            if changed and now - last_t < 60:
                return
        _db_exec("INSERT INTO rate_history(symbol,price_usd,created_at) "
                 "VALUES(?,?,?)", (symbol, float(price_usd), now))
    except Exception:
        pass  # history must never break rates/quotes


def is_listed_market(tok):
    """Listed/trackable token with a real external market %: market type
    (PI/WLD/any Admin market token) or DEX/exchange-tracked (SLC/ATOK/CRMS)."""
    try:
        if token_is_soon(tok) or token_type(tok) == "exchange":
            return False
        return bool(tracked_symbol(tok) or token_type(tok) == "market"
                    or ((_tok(tok, "pricing") or "") == "market"
                        and _tok(tok, "market_id")))
    except Exception:
        return False


def snapshot_rates(toks):
    for t in toks:
        try:
            if token_is_soon(t) or token_type(t) == "exchange":
                continue
            # Listed tokens: desk buy price moves with the market, so
            # snapshot at most every 6h (history still gives ~24h base).
            record_rate_snapshot(t["symbol"], token_price(t),
                                 throttle_change=is_listed_market(t))
        except Exception:
            pass


def change_24h(tok, stock=None, hist=None):
    """Desk 24h % for Rates: buy-rate history for every non-exchange
    token (listed included), None for exchange/coming-soon, 0.0 when
    out of stock. Listed tokens ALSO carry market_change_24h_pct --
    the real market % shown in brackets after this desk %."""
    try:
        if token_is_soon(tok) or token_type(tok) == "exchange":
            return None
        if stock is not None and stock <= 0:
            return 0.0
        sym = str(_tok(tok, "symbol", "") or "").upper()
        cur = token_price(tok)
        if not cur:
            return 0.0
        pts = (hist if hist is not None else _hist_map()).get(sym) or []
        if not pts:
            return 0.0
        cutoff = time.time() - 86400
        base = None
        for ts, p in pts:
            if ts <= cutoff:
                base = p
        if base is None:
            base = pts[0][1]  # history younger than 24h: since first snap
        if not base or base <= 0:
            return 0.0
        return round((cur - base) / base * 100.0, 2)
    except Exception:
        return 0.0


def fmt_usd_equiv(kes):
    """USD equivalent of a KSh rate at USD_KES, tidy decimals."""
    usd = kes / USD_KES
    if usd >= 0.1:
        return f"${usd:,.2f}"
    if usd >= 0.001:
        return f"${usd:.4f}".rstrip("0").rstrip(".")
    return f"${usd:.6f}".rstrip("0").rstrip(".")


def kes_rate_display(kes):
    return f"KSh {kes:g} (\u2248{fmt_usd_equiv(kes)}) each"

def slc_display(market_usd=None):
    return tracked_display({"symbol": "SLC"}, market_usd)


# Market-token discount: % of market OR flat KSh off the market KSh price
# (market USD x USD_KES). PI = flat KSh 2, WLD = flat KSh 5 (2026-12-31,
# replacing the old flat 5%); other market tokens default 5%. Stored per
# token in discount_type ('pct'|'kes') + discount_pct / discount_kes.
# Legacy rows with no discount_type: PI/WLD read as their flat defaults,
# others as discount_pct (or 5) -- so the live DB needs no data migration,
# and an explicit Admin choice always wins over the defaults.
MARKET_FLAT_KES_DEFAULTS = {"PI": 2.0, "WLD": 5.0}


def _discount_spec(tok):
    """(type, value): 'kes' flat KSh or 'pct' percent, effective for tok."""
    dtype = str(_tok(tok, "discount_type", "") or "").strip().lower()
    if dtype in ("kes", "flat", "flat_kes"):
        return "kes", float(_tok(tok, "discount_kes", 0) or 0)
    if dtype in ("pct", "percent", "%"):
        return "pct", float(_tok(tok, "discount_pct", 0) or 0)
    sym = str(_tok(tok, "symbol", "") or "").upper()
    if sym in MARKET_FLAT_KES_DEFAULTS:
        return "kes", MARKET_FLAT_KES_DEFAULTS[sym]
    return "pct", float(_tok(tok, "discount_pct", 0) or 5)


def _discount_kes_amount(tok, market_usd):
    """Discount/premium in KSh per unit at the given market USD price."""
    dtype, val = _discount_spec(tok)
    return val if dtype == "kes" else market_usd * USD_KES * val / 100.0


def _effective_discount_pct(tok, market_usd=None):
    """Discount as % of market (for Admin info); None if flat + no price."""
    dtype, val = _discount_spec(tok)
    if dtype == "pct":
        return val
    if market_usd:
        return val / (market_usd * USD_KES) * 100.0
    return None


def _discount_label(tok, sign="\u2212", market_usd=None):
    dtype, val = _discount_spec(tok)
    if dtype == "pct":
        return f"market {sign}{val:g}%"
    eff = _effective_discount_pct(tok, market_usd)
    return (f"market {sign}KSh {val:g}"
            + (f" (\u2248{eff:.2f}%)" if eff is not None else ""))


def _market_buy_usd(tok, market_usd):
    """USD/unit the desk PAYS: market KSh minus discount, back to USD.
    None when a flat discount would wipe out the price (rate updating)."""
    kes = market_usd * USD_KES - _discount_kes_amount(tok, market_usd)
    return kes / USD_KES if kes > 0 else None


def _market_sell_usd(tok, market_usd):
    """USD/unit the desk SELLS at: market KSh plus the same discount."""
    kes = market_usd * USD_KES + _discount_kes_amount(tok, market_usd)
    return kes / USD_KES


def _cached_market_usd(tok):
    """Last fetched market USD (no network) or None; for effective %."""
    sym = str(_tok(tok, "symbol", "") or "").upper()
    key = {"SLC": "SLCUSDT", "ATOK": "ATOKUSD", "CRMS": "CRMSUSD"}.get(sym) or _tok(tok, "market_id")
    hit = _price_cache.get(key) if key else None
    return hit[1] if hit and time.time() - hit[0] < 300 else None


def token_price(tok):
    if tracked_symbol(tok):
        m = tracked_market_usd(tok)
        return m * kes_per_usd(tok) / USD_KES if m else None
    pricing = tok.get("pricing") or "usd"
    if pricing == "market" and tok.get("market_id"):
        m = market_price_usd(tok["market_id"])
        return None if m is None else _market_buy_usd(tok, m)
    if pricing == "kes":
        return (tok["price_kes"] / USD_KES) if tok.get("price_kes") else None
    if pricing == "tiered_kes":
        return None
    return tok.get("price_usd") or None


def _quote_impl(tok, amount, pro=False):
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
    if tracked_symbol(tok):
        m = tracked_market_usd(tok)
        if not m:
            return None
        total_kes = amount * m * kes_per_usd(tok)
        qq = {"price_usd": m * kes_per_usd(tok) / USD_KES,
              "total_usd": total_kes / USD_KES, "total_kes": total_kes,
              "display": tracked_display(tok, m)}
        return qq
    if pricing == "kes":
        if not tok.get("price_kes"):
            return None
        total_kes = amount * tok["price_kes"]
        return {"price_usd": tok["price_kes"] / USD_KES,
                "total_usd": total_kes / USD_KES, "total_kes": total_kes,
                "display": kes_rate_display(tok["price_kes"])}
    if pricing == "market" and _tok(tok, "market_id"):
        p = token_price(tok)
        if p is None:
            return None
        total_usd = amount * p
        return {"price_usd": p, "total_usd": total_usd,
                "total_kes": total_usd * USD_KES,
                "display": f"KSh {p * USD_KES:,.2f} (\u2248{fmt_price(p)}) each"}
    p = token_price(tok)
    if p is None:
        return None
    total_usd = amount * p
    return {"price_usd": p, "total_usd": total_usd,
            "total_kes": total_usd * USD_KES, "display": usd_rate_display(p)}



def quote(tok, amount, pro=False):
    if pro:
        return pro_quote(tok, amount, "sell")
    return _quote_impl(tok, amount)


def price_display(tok):
    if token_is_soon(tok):
        return "🔜 Coming soon"
    pricing = tok.get("pricing") or "usd"
    if pricing == "tiered_kes":
        try:
            tiers = json.loads(tok.get("tiers") or "[]")
        except Exception:
            tiers = []
        return " / ".join(f"KSh {rate:g}" + (f" (under ${limit:g})" if limit else "")
                          for limit, rate in tiers) + " per $1"
    if tracked_symbol(tok):
        return tracked_display(tok)
    if pricing == "kes":
        return kes_rate_display(tok["price_kes"]) if tok.get("price_kes") else "rate updating"
    p = token_price(tok)
    if p and pricing == "market":
        return f"KSh {p * USD_KES:,.2f} (\u2248{fmt_price(p)}) each"
    return usd_rate_display(p) if p else "rate updating"


# ---------------- buy-from-desk (sell side, mirrors bot.py) ----------------
def buy_spread_pct(tok=None):
    """Sell spread % for an unlisted token: Admin's per-token spread
    (tokens.buy_spread_pct, set via the synced Spread/KSh/$ editor)
    when set, else the global default spread setting."""
    if tok is not None:
        try:
            v = _tok(tok, "buy_spread_pct")
            if v is not None and str(v) != "":
                return float(v)
        except Exception:
            pass
    try:
        return float(setting("buy_spread_pct", "25"))
    except Exception:
        return 25.0


def _desk_buy_unit_usd(tok):
    """Desk BUY price (USD/unit) for an unlisted token, no network:
    stored KSh/USD price, or tracked tokens from the cached/fallback
    DEX price x kes_per_usd. None when no base price is set."""
    sym = tracked_symbol(tok)
    if sym in DEX_TRACKED:
        m = _cached_market_usd(tok) or DEX_TRACKED[sym]["fallback"]
        return m * kes_per_usd(tok) / USD_KES if m else None
    pricing = _tok(tok, "pricing") or "usd"
    if pricing == "kes":
        v = float(_tok(tok, "price_kes", 0) or 0)
        return v / USD_KES if v > 0 else None
    if pricing == "usd":
        v = float(_tok(tok, "price_usd", 0) or 0)
        return v if v > 0 else None
    return None


def buy_pricing_row(tok, stock=None):
    """Admin editor row for ANY token (selector lists all tokens, incl.
    future-added): base buy price + the three synced sell values
    (spread %, sell KSh, sell $) + stock. Unlisted sell price is
    Admin-editable (per-token spread); market/FX sell prices follow
    their market/FX rule and are shown read-only (cached prices only,
    never a network fetch in the admin overview). $1 = USD_KES."""
    kind = sell_pricing_kind(tok)
    base_usd = sell_usd = spread = None
    if kind == "unlisted":
        base_usd = _desk_buy_unit_usd(tok)
        spread = buy_spread_pct(tok)
        sell_usd = base_usd * (1 + spread / 100.0) if base_usd else None
    elif kind == "market":
        m = _cached_market_usd(tok)
        if m:
            base_usd = _market_buy_usd(tok, m)
            sell_usd = _market_sell_usd(tok, m)
            if base_usd and sell_usd:
                spread = (sell_usd / base_usd - 1) * 100.0
    else:  # fx: desk sells 1 USDT/USDC at live FX (cached, else desk rate)
        sell_usd = 1.0
    sell_kes = None
    if sell_usd is not None:
        if kind == "fx":
            hit = _fx_cache.get("USD_KES")
            sell_kes = hit[1] if hit else USD_KES
        else:
            sell_kes = sell_usd * USD_KES
    return {"symbol": tok["symbol"], "name": _tok(tok, "name") or tok["symbol"],
            "kind": kind, "editable": kind == "unlisted",
            "stock": float(stock or 0),
            "buy_price_usd": base_usd,
            "buy_price_kes": base_usd * USD_KES if base_usd else None,
            "spread_pct": spread,
            "custom_spread": _tok(tok, "buy_spread_pct") is not None,
            "sell_price_usd": sell_usd,
            "sell_price_kes": sell_kes,
            "tracked": tracked_symbol(tok) in DEX_TRACKED}


def buy_pricing_admin(tokens=None):
    """ALL tokens for the Buy-from-Desk selector (dynamic: tokens Admin
    adds later appear automatically), each with stock for the one-Save
    editor. One liquidity query; no market/FX network fetches."""
    if tokens is None:
        try:
            tokens = all_tokens()
        except Exception:
            tokens = []
    try:
        liq = buy_liquidity_map()
    except Exception:
        liq = {}
    return {"usd_kes": USD_KES, "global_spread_pct": buy_spread_pct(),
            "tokens": [buy_pricing_row(t, liq.get(t["symbol"], 0))
                       for t in tokens]}


def spread_from_sell_price(tok, sell_kes=None, sell_usd=None):
    """Spread % implied by an Admin-typed sell price (KSh or $)."""
    base_usd = _desk_buy_unit_usd(tok)
    if not base_usd:
        raise ValueError(f"Set {_tok(tok, 'symbol', 'the token')} buy price "
                         "first, then its sell price.")
    if sell_usd is None:
        sell_usd = float(sell_kes) / USD_KES
    if float(sell_usd) <= 0:
        raise ValueError("Sell price must be above 0.")
    return (float(sell_usd) / base_usd - 1) * 100.0


def _trim_num(v, dp=4):
    return f"{v:,.{dp}f}".rstrip("0").rstrip(".") or "0"


def price_short(tok):
    pricing = tok.get("pricing") or "usd"
    if pricing == "tiered_kes":
        try:
            rates = [float(r) for _, r in json.loads(tok.get("tiers") or "[]")]
        except Exception:
            rates = []
        if rates:
            lo, hi = min(rates), max(rates)
            return (f"KSh {lo:g} per $1" if lo == hi
                    else f"KSh {lo:g}–{hi:g} per $1")
        return "rate updating"
    if tracked_symbol(tok):
        m = _cached_market_usd(tok)
        return tracked_display(tok, m) if m else tracked_display(tok)
    if pricing == "market":
        # final price only, from cache (rates price_display warms it;
        # admin overview must never fetch)
        m = _cached_market_usd(tok)
        if not m:
            return "rate updating"
        p = _market_buy_usd(tok, m)
        return (f"KSh {p * USD_KES:,.2f} (\u2248{fmt_price(p)}) each"
                if p else "rate updating")
    return price_display(tok)


# Sell-side pricing classes (2026-12-30 correction):
# - unlisted (SDA/RUBI/VERY/ITLG/MEC/ATOK/CRMS): desk buy price + spread (25%)
# - market (PI/WLD/SLC + listed): desk buys market minus the token's
#   discount and sells market plus it -- PI flat KSh 2, WLD flat KSh 5,
#   other market tokens 5% unless Admin sets %/flat per token;
#   SLC buy side keeps KSh105 per $1 worth as set by Admin (sell +5%)
# - fx (exchange USDT, Airtm/Silencio USDC): desk sells at the live
#   USD->KES market rate, never above market; buy tiers unchanged.
UNLISTED_SYMBOLS = {"SDA", "RUBI", "VERY", "ITLG", "MEC", "ATOK", "CRMS"}
MARKET_SYMBOLS = {"PI", "WLD", "SLC"}
FX_SYMBOLS = {"AIRTM-USDC", "SLC-USDC"}
_fx_cache = {}


def _tok(tok, key, default=None):
    try:
        v = tok[key]
    except Exception:
        v = None
    return default if v is None else v



# ---------------- admin-added tokens (type + status) ----------------
# token_type: unlisted | market | exchange | stable
# status:     live | soon        (active=0 is Hide, separate from status)
# category stays for compatibility: soon tokens keep category='soon' while
# token_type remembers what they become when opened live.
TOKEN_TYPES = ("unlisted", "market", "exchange", "stable")
_TYPE_ALIASES = {"unlisted": "unlisted", "otc": "unlisted", "token": "unlisted",
                 "market": "market", "exchange": "exchange",
                 "exchange-usdt": "exchange", "exchange_usdt": "exchange",
                 "stable": "stable", "stable-usdc": "stable",
                 "stable_usdc": "stable", "usdc": "stable", "fx": "stable"}
_TYPE_CATEGORY = {"unlisted": "otc", "market": "market",
                  "exchange": "exchange", "stable": "otc"}


def token_type(tok):
    explicit = _TYPE_ALIASES.get(str(_tok(tok, "token_type", "") or "").strip().lower())
    if explicit:
        return explicit
    sym = str(_tok(tok, "symbol", "") or "").upper()
    if sym in MARKET_SYMBOLS or _tok(tok, "category") == "market" \
            or _tok(tok, "pricing") == "market":
        return "market"
    if sym in FX_SYMBOLS:
        return "stable"
    if _tok(tok, "category") == "exchange" or _tok(tok, "pricing") == "tiered_kes":
        return "exchange"
    return "unlisted"


def token_status(tok):
    st = str(_tok(tok, "status", "") or "").strip().lower()
    if st in ("live", "soon"):
        return st
    return "soon" if _tok(tok, "category") == "soon" else "live"


def token_is_soon(tok):
    return token_status(tok) == "soon" or _tok(tok, "category") == "soon"


def token_is_live(tok):
    return bool(_tok(tok, "active", 1)) and not token_is_soon(tok)


def referral_bonus_usd(tok):
    """Exchange-USDT / stable-USDC sells earn the small bonus; rest full."""
    return REF_BONUS_EXCHANGE_USD if token_type(tok) in ("exchange", "stable") \
        else REF_BONUS_USD


def _token_price_is_set(row):
    if token_type(row) == "market" and _tok(row, "market_id"):
        return True
    pricing = _tok(row, "pricing") or "usd"
    if pricing == "tiered_kes":
        try:
            return any(float(r) > 0 for _, r in json.loads(_tok(row, "tiers") or "[]"))
        except Exception:
            return False
    if pricing == "kes":
        return bool(float(_tok(row, "price_kes", 0) or 0) > 0)
    if pricing == "market":
        return bool(_tok(row, "market_id"))
    return bool(float(_tok(row, "price_usd", 0) or 0) > 0)


def validate_token_live(row):
    if not str(_tok(row, "deposit_info", "") or "").strip():
        raise ValueError("Add the deposit address/UID before opening "
                         f"{_tok(row, 'symbol', 'this token')} live.")
    if not _token_price_is_set(row):
        raise ValueError("Set a buy price above 0 (or a market ID for a "
                         "market token) before opening "
                         f"{_tok(row, 'symbol', 'this token')} live.")


def build_token_row(data):
    """Validate admin Add-Token input -> tokens row dict (no DB access)."""
    import html as _h
    import re as _re
    data = data or {}
    symbol = str(data.get("symbol", "") or "").strip().upper()
    if not _re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,19}", symbol):
        raise ValueError("Symbol must be 1-20 letters/numbers/dashes, "
                         "e.g. NEW1 or USDT-KRAKEN.")
    name = str(data.get("name", "") or "").strip()[:80]
    if not name:
        raise ValueError("Give the token a name.")
    ttype = _TYPE_ALIASES.get(str(data.get("token_type") or data.get("type")
                                  or "unlisted").strip().lower())
    if not ttype:
        raise ValueError("Type must be unlisted, market, exchange or stable.")
    status = str(data.get("status") or "soon").strip().lower()
    if status in ("coming_soon", "coming-soon", "coming soon"):
        status = "soon"
    if status not in ("live", "soon"):
        raise ValueError("Status must be Live now or Coming soon.")
    # Market discount: % of market or flat KSh off market KSh price.
    dtype = str(data.get("discount_type") or "").strip().lower()
    dtype = {"kes": "kes", "flat": "kes", "flat_kes": "kes",
             "pct": "pct", "percent": "pct", "%": "pct"}.get(dtype, dtype)
    if dtype not in ("", "pct", "kes"):
        raise ValueError("Discount type must be % (pct) or flat KSh (kes).")
    def _pick(*keys):
        for k in keys:
            if data.get(k) not in (None, ""):
                return data[k]
        return None
    try:
        min_amount = float(data.get("min_amount") or data.get("min") or 0)
        raw_disc = _pick("discount_value", "discount_kes", "discount_pct")
        if raw_disc is not None:
            discount = float(raw_disc)
            if not dtype:
                dtype = "kes" if _pick("discount_kes") is not None else "pct"
        elif symbol in MARKET_FLAT_KES_DEFAULTS and ttype == "market" \
                and dtype != "pct":
            dtype, discount = "kes", MARKET_FLAT_KES_DEFAULTS[symbol]
        else:
            dtype = dtype or "pct"
            discount = 5.0 if dtype == "pct" else 0.0
    except Exception:
        raise ValueError("Minimum amount / discount must be numbers.")
    if min_amount < 0:
        raise ValueError("Minimum sell amount cannot be negative.")
    if discount < 0:
        raise ValueError("Market discount cannot be negative.")
    market_id = str(data.get("market_id") or data.get("market_symbol")
                    or "").strip().lower()[:80]
    if market_id and not _re.fullmatch(r"[a-z0-9][a-z0-9-]*", market_id):
        raise ValueError("Market ID must be a CoinGecko id slug, e.g. pi-network.")
    if ttype != "market":
        market_id = ""
    # buy price: explicit price_kes/price_usd, or price + currency
    price, currency = None, str(data.get("currency") or "kes").strip().lower()
    if data.get("price_kes") not in (None, ""):
        price, currency = data.get("price_kes"), "kes"
    elif data.get("price_usd") not in (None, ""):
        price, currency = data.get("price_usd"), "usd"
    elif data.get("price") not in (None, ""):
        price = data.get("price")
    if currency not in ("kes", "usd"):
        raise ValueError("Price currency must be KSh (kes) or USD (usd).")
    try:
        price = float(price) if price not in (None, "") else 0.0
    except Exception:
        raise ValueError("Buy price must be a number.")
    if price < 0:
        raise ValueError("Buy price cannot be negative.")
    if ttype == "exchange" and price and currency != "kes":
        raise ValueError("Exchange USDT buy price is KSh per $1 — "
                         "enter it in KSh, e.g. 124.")
    try:
        kes_per = float(data.get("kes_per_usd") or 0)
    except Exception:
        raise ValueError("KSh per $1 worth must be a number.")
    if kes_per < 0:
        raise ValueError("KSh per $1 worth cannot be negative (0 = default).")
    deposit = str(data.get("deposit_info") or data.get("deposit")
                  or "").strip()[:500]
    if deposit and "<code>" not in deposit:
        if len(deposit.split()) == 1:
            deposit = f"Send {symbol} to:\n<code>{_h.escape(deposit)}</code>"
        else:
            deposit = _h.escape(deposit)
    pricing, price_kes, price_usd, tiers = "kes", 0.0, 0.0, ""
    if ttype == "exchange":
        pricing, price_kes = "tiered_kes", price
        tiers = json.dumps([[None, price]]) if price else ""
    elif ttype == "market" and market_id:
        pricing = "market"
    elif currency == "kes":
        pricing, price_kes = "kes", price
    else:
        pricing, price_usd = "usd", price
    row = {"symbol": symbol, "name": name, "token_type": ttype,
           "status": status,
           "category": "soon" if status == "soon" else _TYPE_CATEGORY[ttype],
           "pricing": pricing, "price_kes": price_kes, "price_usd": price_usd,
           "tiers": tiers, "market_id": market_id or None,
           "discount_pct": discount if ttype == "market" and dtype == "pct" else 0,
           "discount_kes": discount if ttype == "market" and dtype == "kes" else 0,
           "discount_type": dtype if ttype == "market" else "",
           "min_amount": min_amount, "max_amount": 0, "kes_per_usd": kes_per,
           "deposit_info": deposit,
           "referral_eligible": 0 if ttype in ("exchange", "stable") else 1,
           "active": 1}
    if status == "live":
        validate_token_live(row)
    return row


def fx_usd_kes():
    """Live USD->KES market rate (open.er-api.com), cached 1h.

    Falls back to the last cached rate, then the desk conversion USD_KES.
    """
    now = time.time()
    hit = _fx_cache.get("USD_KES")
    if hit and now - hit[0] < 3600:
        return hit[1]
    try:
        req = urllib.request.Request(
            "https://open.er-api.com/v6/latest/USD",
            headers={"User-Agent": "CLOTD/1.0"})
        with urllib.request.urlopen(req, timeout=3) as r:
            data = json.loads(r.read())
        fx = float((data.get("rates") or {})["KES"])
        if 50 < fx < 300:
            _fx_cache["USD_KES"] = (now, fx)
            return fx
    except Exception as e:
        print("FX rate error", e)
    return hit[1] if hit else USD_KES


def sell_pricing_kind(tok):
    return {"market": "market", "exchange": "fx", "stable": "fx"}.get(
        token_type(tok), "unlisted")


def _market_usd(tok):
    if str(_tok(tok, "symbol", "")).upper() == "SLC":
        return slc_market_price_usd()
    mid = _tok(tok, "market_id")
    return market_price_usd(mid) if mid else None


def _market_pct(tok, market_usd=None):
    """Effective discount % (flat KSh converted at current market)."""
    try:
        eff = _effective_discount_pct(tok, market_usd)
        return float(eff) if eff is not None else 0.0
    except Exception:
        return 5.0


def buy_unit_price_usd(tok):
    """USD price the desk SELLS one unit at (Buy-from-Desk quote only)."""
    kind = sell_pricing_kind(tok)
    if kind == "fx":
        return 1.0  # 1 USDT/USDC = $1; KSh total uses live FX rate
    if kind == "market":
        m = _market_usd(tok)
        if m is not None:
            return _market_sell_usd(tok, m)
        # Market token with no market ID: admin-entered price is the
        # desk buy price (market minus discount), so sell at market
        # plus the same discount: pct -> x(1+p)/(1-p); flat KSh ->
        # buy price + 2 x flat (buy = market-flat, sell = market+flat).
        q = quote(tok, max(float(_tok(tok, "min_amount", 0) or 0), 1))
        if q is None:
            return None
        dtype, dval = _discount_spec(tok)
        if dtype == "kes":
            return q["price_usd"] + 2 * dval / USD_KES
        pct = dval / 100.0
        return q["price_usd"] * (1 + pct) / (1 - pct) if pct < 1 else None
    q = quote(tok, max(float(_tok(tok, "min_amount", 0) or 0), 1))
    if q is None:
        return None
    return q["price_usd"] * (1 + buy_spread_pct(tok) / 100.0)


def buy_price_display(tok):
    kind = sell_pricing_kind(tok)
    if kind == "fx":
        return f"KSh {_trim_num(fx_usd_kes(), 2)} per $1"
    unit = buy_unit_price_usd(tok)
    if unit is None:
        return "rate updating"
    return f"KSh {_trim_num(unit * USD_KES)} (\u2248{fmt_usd_equiv(unit * USD_KES)}) each"


def buy_quote(tok, amount, pro=False):
    if pro:
        qq = pro_quote(tok, amount, "buy")
        qq["pricing_kind"] = "pro"
        return qq
    kind = sell_pricing_kind(tok)
    if kind == "fx":
        fx = fx_usd_kes()
        qq = {"price_usd": 1.0, "total_usd": float(amount),
              "total_kes": float(amount) * fx,
              "display": buy_price_display(tok),
              "pricing_kind": kind, "fx_usd_kes": fx}
        return qq
    unit = buy_unit_price_usd(tok)
    if unit is None:
        return None
    total_usd = float(amount) * unit
    qq = {"price_usd": unit, "total_usd": total_usd,
          "total_kes": total_usd * USD_KES,
          "display": buy_price_display(tok),
          "pricing_kind": kind}
    return qq


def buy_liquidity_map():
    ensure_schema()
    try:
        return {r["symbol"]: float(r["cap_amount"] or 0)
                for r in q("SELECT * FROM buy_liquidity")}
    except Exception:
        return {}


def buy_asset_public(t, liq=None):
    stock = (liq if liq is not None else buy_liquidity_map()).get(t["symbol"], 0)
    in_stock = stock > 0 and token_is_live(t)
    return {"symbol": t["symbol"], "name": t["name"], "category": t["category"],
            "token_type": token_type(t), "status": token_status(t),
            "active": bool(_tok(t, "active", 1)),
            "liquidity": stock, "in_stock": in_stock,
            "stock_status": "in_stock" if in_stock else "out_of_stock",
            "buy_price_display": None if in_stock else "🔜 Coming soon / out of stock",
            "buy_price_usd": None,  # sell price shown in buy quote only
            "min_amount": t["min_amount"], "max_amount": t["max_amount"]}


def buy_assets_public():
    liq = buy_liquidity_map()
    return [buy_asset_public(t, liq) for t in live_tokens()]


def market_change_24h(tok):
    """Real-market 24h % for listed tokens only (PI/WLD via CoinGecko,
    SLC via MEXC, ATOK via DexScreener, CRMS via GeckoTerminal
    (DexScreener has no CRMS pair), any market-type token via its
    market_id); None for unlisted/exchange/coming-soon. Shown in
    brackets after the desk %; real even when stock is zero."""
    if not is_listed_market(tok):
        return None
    sym = str(_tok(tok, "symbol", "") or "").upper()
    mid = _tok(tok, "market_id")
    key = {"SLC": "SLCUSDT", "ATOK": "ATOKUSD", "CRMS": "CRMSUSD"}.get(sym) or mid
    if not key:
        return None
    hit = _change_cache.get(key)
    if hit and time.time() - hit[0] < 300:
        return round(hit[1], 2)
    # trigger a price fetch (which also fills the change cache)
    if sym == "SLC":
        slc_market_price_usd()
    elif sym == "ATOK":
        atok_market_price_usd()
    elif sym == "CRMS":
        crms_market_price_usd()
    elif mid:
        market_price_usd(mid)
    hit = _change_cache.get(key)
    return round(hit[1], 2) if hit else None


def completed_order_counts():
    try:
        return {r["symbol"]: int(r["c"]) for r in q(
            "SELECT symbol, COUNT(*) c FROM orders WHERE status='paid' "
            "GROUP BY symbol")}
    except Exception:
        return {}


def rates_tokens_sorted():
    """Most-traded first (completed orders desc); default order breaks ties."""
    counts = completed_order_counts()
    toks = live_tokens()
    if not any(counts.get(t["symbol"]) for t in toks):
        return toks, counts
    return sorted(toks, key=lambda t: -counts.get(t["symbol"], 0)), counts


def restore_buy_liquidity(order):
    if not order or (order.get("direction") or "sell") != "buy" \
            or not order.get("liquidity_reserved"):
        return False
    _, rowcount, _ = db.execute(
        "UPDATE orders SET liquidity_reserved=0 WHERE id=? AND liquidity_reserved=1",
        (order["id"],))
    if rowcount:
        db.execute("INSERT INTO buy_liquidity(symbol,cap_amount,buy_price_usd,updated_at)"
                   " VALUES(?,?,0,?) ON CONFLICT(symbol) DO UPDATE SET"
                   " cap_amount=cap_amount+excluded.cap_amount,"
                   " updated_at=excluded.updated_at",
                   (order["symbol"], order["amount"], int(time.time())))
    return bool(rowcount)


def get_token(symbol):
    return q1("SELECT * FROM tokens WHERE symbol=?", (symbol,))


def live_tokens():
    return q("SELECT * FROM tokens WHERE active=1 ORDER BY sort, symbol")


def all_tokens():
    """Every token incl. hidden/coming-soon (admin dashboard)."""
    ensure_schema()
    return q("SELECT * FROM tokens ORDER BY sort, symbol")


def create_token(data):
    ensure_schema()
    row = build_token_row(data)
    if get_token(row["symbol"]):
        raise ValueError(f"{row['symbol']} already exists — edit its rate "
                         "or use Coming soon / Live / Hide on it instead.")
    sort = q1("SELECT COALESCE(MAX(sort),-1)+1 s FROM tokens")["s"]
    db.execute("INSERT INTO tokens(symbol,name,category,price_usd,market_id,"
               "discount_pct,discount_kes,discount_type,min_amount,"
               "max_amount,deposit_info,"
               "referral_eligible,active,sort,pricing,price_kes,tiers,"
               "token_type,status,kes_per_usd) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (row["symbol"], row["name"], row["category"], row["price_usd"],
                row["market_id"], row["discount_pct"], row["discount_kes"],
                row["discount_type"], row["min_amount"],
                row["max_amount"], row["deposit_info"],
                row["referral_eligible"], row["active"], sort, row["pricing"],
                row["price_kes"], row["tiers"], row["token_type"], row["status"],
                row.get("kes_per_usd", 0)))
    db.execute("INSERT OR IGNORE INTO buy_liquidity(symbol,cap_amount,"
               "buy_price_usd,updated_at) VALUES(?,0,0,?)",
               (row["symbol"], int(time.time())))
    return get_token(row["symbol"])


def set_token_status(symbol, action):
    """action: live | soon | hide | show. Type is preserved throughout."""
    ensure_schema()
    symbol = str(symbol or "").strip().upper()
    t = get_token(symbol)
    if not t:
        raise ValueError(f"Unknown asset {symbol}.")
    action = str(action or "").strip().lower()
    if action in ("coming_soon", "coming-soon"):
        action = "soon"
    if action not in ("live", "soon", "hide", "show"):
        raise ValueError("Action must be live, soon, hide or show.")
    ttype = token_type(t)
    if action == "live":
        validate_token_live(t)
        db.execute("UPDATE tokens SET status='live', active=1, category=?, "
                   "token_type=? WHERE symbol=?",
                   (_TYPE_CATEGORY[ttype], ttype, symbol))
    elif action == "soon":
        db.execute("UPDATE tokens SET status='soon', category='soon', "
                   "token_type=? WHERE symbol=?", (ttype, symbol))
    elif action == "hide":
        db.execute("UPDATE tokens SET active=0, token_type=?, status=? "
                   "WHERE symbol=?", (ttype, token_status(t), symbol))
    else:  # show
        db.execute("UPDATE tokens SET active=1, token_type=?, status=? "
                   "WHERE symbol=?", (ttype, token_status(t), symbol))
    return get_token(symbol)


def update_token(data):
    """Admin full token edit: name/type/price/min/deposit/status/active."""
    ensure_schema()
    data = data or {}
    symbol = str(data.get("symbol", "") or "").strip().upper()
    cur = get_token(symbol)
    if not cur:
        raise ValueError(f"Unknown asset {symbol}.")
    pricing = _tok(cur, "pricing") or "usd"
    if pricing == "tiered_kes":
        price, currency = (_tok(cur, "price_kes", 0) or 0), "kes"
        if not price:
            try:
                price = json.loads(_tok(cur, "tiers") or "[]")[-1][1]
            except Exception:
                price = 0
    elif pricing == "kes":
        price, currency = (_tok(cur, "price_kes", 0) or 0), "kes"
    else:
        price, currency = (_tok(cur, "price_usd", 0) or 0), "usd"
    merged = {"symbol": symbol, "name": cur["name"],
              "token_type": token_type(cur), "status": token_status(cur),
              "price": price, "currency": currency,
              "min_amount": cur["min_amount"],
              "deposit": cur["deposit_info"] or "",
              "market_id": _tok(cur, "market_id") or "",
              "discount_type": _discount_spec(cur)[0],
              "discount_value": _discount_spec(cur)[1],
              "kes_per_usd": _tok(cur, "kes_per_usd", 0) or 0}
    for k in ("name", "token_type", "type", "status", "price", "price_kes",
              "price_usd", "currency", "min_amount", "min", "deposit",
              "deposit_info", "market_id", "discount_pct",
              "discount_type", "discount_value", "discount_kes", "kes_per_usd"):
        if data.get(k) is not None:
            merged[k] = data[k]
    # Editing a tiered exchange rate via flat price replaces tiers (same as
    # Edit-rate); untouched tiers are preserved below.
    price_changed = any(data.get(k) is not None
                        for k in ("price", "price_kes", "price_usd", "currency"))
    row = build_token_row(merged)
    if pricing == "tiered_kes" and not price_changed and             token_type(cur) == row["token_type"]:
        row["tiers"] = _tok(cur, "tiers") or row["tiers"]
        row["pricing"] = "tiered_kes"
    if pricing == "market" and _tok(cur, "market_id") and             row["token_type"] == "market" and not price_changed:
        row["pricing"] = "market"
    active = cur["active"]
    if data.get("active") is not None:
        active = 1 if data["active"] else 0
    db.execute("UPDATE tokens SET name=?,category=?,price_usd=?,market_id=?,"
               "discount_pct=?,discount_kes=?,discount_type=?,"
               "min_amount=?,deposit_info=?,"
               "referral_eligible=?,active=?,pricing=?,price_kes=?,tiers=?,"
               "token_type=?,status=?,kes_per_usd=? WHERE symbol=?",
               (row["name"], row["category"], row["price_usd"],
                row["market_id"], row["discount_pct"], row["discount_kes"],
                row["discount_type"], row["min_amount"],
                row["deposit_info"], row["referral_eligible"], active,
                row["pricing"], row["price_kes"], row["tiers"],
                row["token_type"], row["status"], row.get("kes_per_usd", 0),
                symbol))
    _snap = get_token(symbol)
    if _snap:
        record_rate_snapshot(symbol, token_price(_snap), force=True)
    db.execute("INSERT OR IGNORE INTO buy_liquidity(symbol,cap_amount,"
               "buy_price_usd,updated_at) VALUES(?,0,0,?)",
               (symbol, int(time.time())))
    return get_token(symbol)



def _price_display_light(t):
    """price_display without any network fetch (admin overview)."""
    if token_is_soon(t):
        return "🔜 Coming soon"
    if tracked_symbol(t):
        return f"KSh {kes_per_usd(t):g} per $1 worth (live market)"
    if (t.get("pricing") or "usd") == "market":
        return f"{_discount_label(t)} (live)"
    return price_display(t)  # kes/tiered/usd: stored values only, no fetch


def token_public(t, liq=None, counts=None, light=False, admin=False, hist=None):
    stock = (liq if liq is not None else buy_liquidity_map()).get(t["symbol"], 0)
    return {"symbol": t["symbol"], "name": t["name"], "category": t["category"],
            "token_type": token_type(t), "status": token_status(t),
            "active": bool(_tok(t, "active", 1)),
            "referral_bonus_usd": referral_bonus_usd(t),
            "pricing": _tok(t, "pricing"), "price_kes": _tok(t, "price_kes", 0),
            "price_usd": _tok(t, "price_usd", 0), "market_id": _tok(t, "market_id"),
            "price_display": _price_display_light(t) if light else price_display(t),
            "price_short": price_short(t),
            **({"kes_per_usd": kes_per_usd(t),
                "discount_type": _discount_spec(t)[0],
                "discount_value": _discount_spec(t)[1],
                "discount_pct": _discount_spec(t)[1]
                    if _discount_spec(t)[0] == "pct" else None,
                "discount_kes": _discount_spec(t)[1]
                    if _discount_spec(t)[0] == "kes" else None,
                "effective_discount_pct": (
                    round(_effective_discount_pct(t, _cached_market_usd(t)), 4)
                    if _effective_discount_pct(t, _cached_market_usd(t))
                    is not None else None)} if (admin or light) else {}),
            "liquidity": stock, "in_stock": stock > 0 and token_is_live(t),
            "change_24h_pct": None if light else change_24h(t, stock, hist),
            "market_change_24h_pct": (None if light
                                      else market_change_24h(t)),
            "completed_orders": (counts or {}).get(t["symbol"], 0),
            "min_amount": t["min_amount"],
            "max_amount": t["max_amount"],
            "deposit_info": (t.get("deposit_info") or "").replace("<code>", "").replace("</code>", ""),
            "deposit_copy": deposit_copy(t.get("deposit_info"))}


def active_escrow():
    marks = ",".join("?" * len(ESCROW_ACTIVE))
    return q1(f"SELECT * FROM escrows WHERE status IN ({marks}) "
              "ORDER BY created_at DESC LIMIT 1", ESCROW_ACTIVE)


def expire_escrow_lazy(e):
    """Mirror bot expiry so the app never shows a dead escrow as active."""
    if not e:
        return None
    now = int(time.time())
    reason = None
    if e["status"] == "awaiting_counterparty" and now - e["created_at"] > 1800:
        reason = "join code expired (30 minutes)"
    elif e["status"] == "awaiting_admin" and e.get("admin_deadline") and now > e["admin_deadline"]:
        reason = "admin did not accept within 10 minutes"
    elif e["status"] == "awaiting_payment" and e.get("pay_deadline") and now > e["pay_deadline"]:
        reason = "buyer sent nothing / no proof within 10 minutes"
    if reason:
        db.execute("UPDATE escrows SET status='expired' WHERE id=? AND status=?",
                   (e["id"], e["status"]))
        queue("escrow_cancelled", {"escrow_id": e["id"], "user_id": 0, "reason": reason})
        return None
    return e


def esc_amounts(amount):
    """Fee deducted from price: buyer funds full price, seller receives 95%."""
    amount = round(float(amount), 2)
    fee = round(amount * ESCROW_FEE_PCT / 100, 2)
    return fee, round(amount - fee, 2)


def escrow_public(e, uid):
    if not e:
        return None
    e = dict(e)
    e["you_are"] = ("buyer" if uid == e.get("buyer_id") else
                    "seller" if uid == e.get("seller_id") else
                    "opener" if uid == e.get("opener_id") else None)
    e["fee_pct"] = ESCROW_FEE_PCT
    e["funding_usd"] = round(float(e["amount_usd"]), 2)
    e["total_usd"] = e["funding_usd"]
    e["seller_receives_usd"] = round(float(e["amount_usd"]) - float(e["fee_usd"]), 2)
    e["refund_usd"] = e["funding_usd"]
    if e["status"] in ("awaiting_payment", "proof_submitted"):
        if e["method"] == "bsc":
            e["hold_instruction"] = (f"Send exactly ${e['amount_usd']:,.2f} USDT "
                                     f"(BSC / BEP20) to {payment_detail("escrow_bsc")}")
        else:
            e["hold_instruction"] = (f"Send exactly KSh {e['amount_usd'] * USD_KES:,.0f} "
                                     f"via M-Pesa to {payment_detail("escrow_mpesa")}")
        if e["you_are"] == "buyer":
            e["payment_methods"] = payment_methods_for("escrow")
            _alt = payment_methods_text("escrow")
            if _alt:
                e["hold_instruction"] += "\n" + _alt
    return e


def user_count():
    return q1("SELECT COUNT(*) c FROM users WHERE banned=0")["c"]


def advertise_state(users=None):
    if users is None:
        users = user_count()
    override = setting("advertise_override", "auto")
    if override == "open":
        is_open = True
    elif override == "closed":
        is_open = False
    else:
        is_open = users >= ADVERTISE_MIN_USERS
    slots = max(users, ADVERTISE_MIN_USERS)
    cost = round(slots * ADVERTISE_PRICE_PER_USER, 2)
    return {"open": is_open, "users": users, "min_users": ADVERTISE_MIN_USERS,
            "price_per_user_usd": ADVERTISE_PRICE_PER_USER, "cost_usd": cost,
            "slots": slots, "reward_per_user_usd": ADVERTISE_TASK_REWARD,
            "commission_per_user_usd": round(ADVERTISE_PRICE_PER_USER - ADVERTISE_TASK_REWARD, 2),
            "pay_address": payment_detail("advertise_bsc"),
            "pay_network": ("USDT BSC (BEP20) or another listed method"
                            if payment_methods_for("advertise")
                            else "USDT BSC (BEP20) only"),
            "payment_methods": payment_methods_for("advertise"),
            "override": override}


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
    check_device_reward(user_id)  # one rewards account per device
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
    register_device_reward(user_id, "red_packet")
    db.execute("INSERT INTO referral_credits(referrer_id,order_id,amount_usd,created_at)"
               " VALUES(?,?,?,?)", (user_id, f"RP-{code}", amount, int(time.time())))
    return {"code": code, "amount_usd": amount, "balance_usd": wallet_balance(user_id),
            "claimed": p["claimed_count"] + 1, "max_users": p["max_users"]}


ADMIN_ORDER_COLS = ("id,user_id,symbol,amount,price_usd,total_usd,total_kes,"
                    "payout_method,payout_detail,proof,status,created_at,"
                    "decided_at,direction,pro,"
                    "(proof_image_b64<>'') AS has_proof_image")


def admin_section(name):
    """Heavy dashboard lists, fetched only when Admin opens that section."""
    ensure_schema()
    if name == "users":
        rows = q(
            "SELECT id,username,first_name,banned,restricted,joined_at,"
            "device_hash,fingerprint_hash,device_whitelisted,"
            "((device_hash<>'' OR fingerprint_hash<>'') AND EXISTS("
            " SELECT 1 FROM users u2 WHERE u2.id<>users.id AND ("
            "  (users.device_hash<>'' AND u2.device_hash=users.device_hash) OR"
            "  (users.fingerprint_hash<>'' AND "
            "   u2.fingerprint_hash=users.fingerprint_hash)))) AS device_shared,"
            "EXISTS(SELECT 1 FROM device_reward_claims c WHERE c.user_id<>users.id"
            " AND (c.device_hash=users.device_hash"
            "      OR c.device_hash=users.fingerprint_hash)) AS device_reward_blocked "
            "FROM users ORDER BY joined_at DESC LIMIT 200")
        trust = trust_profiles_bulk([r["id"] for r in rows])
        testers = tester_ids()
        users = [{"id": r["id"], "username": r["username"],
                  "first_name": r["first_name"], "banned": r["banned"],
                  "restricted": bool(r.get("restricted")),
                  "joined_at": r["joined_at"],
                  "is_tester": r["id"] in testers,
                  "has_device": bool(r.get("device_hash") or
                                     r.get("fingerprint_hash")),
                  "device_hash_short": (r.get("device_hash") or
                                        r.get("fingerprint_hash") or "")[:8],
                  "device_shared": bool(r.get("device_shared")),
                  "device_reward_blocked": bool(r.get("device_reward_blocked")),
                  "device_whitelisted": bool(r.get("device_whitelisted")),
                  **trust.get(r["id"], {})} for r in rows]
        return {"section": "users", "users": users,
                "users_trust": users[:50]}
    if name == "orders":
        return {"section": "orders", "orders_all": [
            dict(o, has_proof_image=bool(o["has_proof_image"]))
            for o in q(f"SELECT {ADMIN_ORDER_COLS} FROM orders "
                       "ORDER BY created_at DESC LIMIT 100")]}
    if name == "support":
        return {"section": "support", "support_messages": q(
            "SELECT * FROM support_messages "
            "ORDER BY (status='open') DESC, created_at DESC LIMIT 50")}
    if name == "escrows":
        return {"section": "escrows", "escrows_recent": q(
            "SELECT id,buyer_id,seller_id,item,amount_usd,fee_usd,method,"
            "status,created_at FROM escrows "
            "ORDER BY created_at DESC LIMIT 20")}
    if name == "packets":
        packets = q("SELECT * FROM red_packets "
                    "ORDER BY created_at DESC LIMIT 30")
        claims = {}
        if packets:
            marks = ",".join("?" * len(packets))
            for c in q("SELECT c.*, u.username FROM red_packet_claims c "
                       "LEFT JOIN users u ON u.id=c.user_id "
                       f"WHERE c.packet_id IN ({marks}) ORDER BY c.created_at",
                       tuple(p["id"] for p in packets)):
                claims.setdefault(c["packet_id"], []).append(c)
        return {"section": "packets", "red_packets": [
            dict(p, claims=claims.get(p["id"], [])) for p in packets]}
    raise ValueError("Unknown admin section.")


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
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, Authorization, X-Device-Hash, X-Fingerprint-Hash")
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
        record_device(uid, self.headers.get("X-Device-Hash", ""),
                      self.headers.get("X-Fingerprint-Hash", ""), current=user)
        if path == "/api/me":
            settle_due_task_claims()
            return self._json({
                "id": uid, "username": user["username"], "first_name": user["first_name"],
                "is_admin": uid in ADMIN_IDS, "is_tester": uid in tester_ids(),
                "restricted": is_restricted(user),
                "desk_open": desk_open(), "support_hours": SUPPORT_HOURS,
                "balance_usd": wallet_balance(uid), "bot_username": BOT_USERNAME,
                "trust": trust_profile(uid)})
        if path == "/api/rates":
            ensure_schema()
            _toks, _c = rates_tokens_sorted()
            snapshot_rates(_toks)
            _hist = _hist_map()
            _liq = buy_liquidity_map()
            return self._json({"desk_open": desk_open(), "usd_kes": USD_KES,
                               "pro": pro_public(),
                               "tokens": [token_public(t, _liq, _c, hist=_hist)
                                          for t in _toks]})
        if path == "/api/buy":
            return self._json({"desk_open": desk_open(), "usd_kes": USD_KES,
                               "pro": pro_public(),
                               "assets": buy_assets_public()})
        if path == "/api/orders":
            return self._json({"orders": q(
                "SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC LIMIT 30",
                (uid,))})
        if path == "/api/tasks":
            return self._json({"tasks": list_tasks(uid),
                               "verify_seconds": TASK_VERIFY_SECONDS})
        if path == "/api/referrals":
            settle_due_task_claims()
            n = q1("SELECT COUNT(*) c FROM users WHERE referrer_id=?", (uid,))["c"]
            earned = q1("SELECT COALESCE(SUM(amount_usd),0) s FROM referral_credits "
                        "WHERE referrer_id=? AND NOT EXISTS (SELECT 1 FROM orders o WHERE o.id=referral_credits.order_id AND o.status IN ('cancelled','rejected','expired'))", (uid,))["s"]
            return self._json({"count": n, "earned_usd": earned,
                               "unpaid_usd": wallet_balance(uid),
                               "balance_usd": wallet_balance(uid),
                               "link": f"https://t.me/{BOT_USERNAME}?start=ref_{user['ref_code']}",
                               "bonus_usd": REF_BONUS_USD,
                               "bonus_exchange_usd": REF_BONUS_EXCHANGE_USD})
        if path == "/api/wallet":
            settle_due_task_claims()
            return self._json({
                "balance_usd": wallet_balance(uid), "min_withdraw_usd": 2, "fee_pct": 5,
                "history": sorted(
                    [credit_public(c) for c in q(
                        "SELECT * FROM referral_credits WHERE referrer_id=? "
                        "ORDER BY created_at DESC LIMIT 30", (uid,))]
                    + task_history(uid),
                    key=lambda r: r.get("created_at") or 0, reverse=True),
                "withdrawals": q("SELECT * FROM withdrawals WHERE user_id=? "
                                 "ORDER BY created_at DESC LIMIT 20", (uid,))})
        if path == "/api/escrow":
            ensure_schema()
            e = expire_escrow_lazy(active_escrow())
            mine = bool(e and uid in (e["buyer_id"], e["seller_id"], e["opener_id"]))
            return self._json({"fee_pct": ESCROW_FEE_PCT, "min_usd": 1,
                               "busy": bool(e and not mine),
                               "mine": escrow_public(e, uid) if mine else None})
        if path == "/api/advertise":
            ensure_schema()
            st = advertise_state()
            st["my_ads"] = q("SELECT id,title,link,description,cost_usd,"
                             "users_at_submit,status,created_at,posted_at,task_id,"
                             "max_completions FROM advertisements WHERE user_id=? "
                             "ORDER BY created_at DESC LIMIT 10", (uid,))
            return self._json(st)
        if path == "/api/terms":
            return self._json({"terms": plain_text(editable_text("terms")),
                               "privacy": plain_text(editable_text("privacy"))})
        if path == "/api/admin/overview":
            if uid not in ADMIN_IDS:
                return self._json({"error": "admin only"}, 403)
            return self._json(self._admin_overview())
        if path == "/api/admin/section":
            if uid not in ADMIN_IDS:
                return self._json({"error": "admin only"}, 403)
            name = (urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query).get("name") or [""])[0]
            try:
                return self._json(admin_section(name))
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
        return self._json({"error": "not found"}, 404)

    def _admin_overview(self):
        """Light core only — heavy lists load lazily via /api/admin/section.

        The old overview did ~2,500 Turso HTTP round-trips (trust per user,
        packet claims N+1, settings per key, market fetches) and Vercel
        killed it at ~10s => HTTP 504, dashboard blank. Core is now one
        batched pipeline + stats + settings, no network price fetches, and
        each section degrades independently (section_errors) instead of
        taking the whole dashboard down.
        """
        ensure_schema()
        errors = {}

        def safe(name, fn, default):
            try:
                return fn()
            except Exception as e:
                errors[name] = str(e)[:200]
                return default

        ocols = ("id,user_id,symbol,amount,price_usd,total_usd,total_kes,"
                 "payout_method,payout_detail,proof,status,created_at,"
                 "decided_at,direction,pro,(proof_image_b64<>'') AS has_proof_image")
        batch = safe("core", lambda: q_many([
            (f"SELECT {ocols} FROM orders WHERE status='pending_review' "
             "ORDER BY created_at", ()),
            (f"SELECT {ocols} FROM orders WHERE status='awaiting_deposit' "
             "ORDER BY created_at", ()),
            ("SELECT COUNT(*) c, COALESCE(SUM(total_usd),0) usd,"
             "COALESCE(SUM(total_kes),0) kes FROM orders WHERE status='paid'", ()),
            ("SELECT * FROM withdrawals WHERE status='pending' "
             "ORDER BY created_at", ()),
            ("SELECT * FROM buy_liquidity ORDER BY symbol", ()),
            ("SELECT id,user_id,title,link,description,proof,cost_usd,"
             "users_at_submit,status,created_at,max_completions,"
             "(screenshot_b64<>'') AS has_screenshot FROM advertisements "
             "WHERE status='pending_review' ORDER BY created_at", ()),
            ("SELECT * FROM tasks ORDER BY id DESC LIMIT 30", ()),
            ("SELECT COUNT(*) c FROM admin_actions WHERE status='pending'", ()),
            ("SELECT * FROM tokens ORDER BY sort, symbol", ()),
            ("SELECT * FROM red_packets ORDER BY created_at DESC LIMIT 30", ()),
            ("SELECT * FROM escrows WHERE status IN "
             "('awaiting_counterparty','awaiting_admin','awaiting_payment',"
             "'proof_submitted','funded','completed','disputed') "
             "ORDER BY created_at DESC LIMIT 1", ()),
        ], tolerate=True), [[]] * 11)
        for _i, _e in getattr(q_many, "errors", []):
            errors[f"core[{_i}]"] = _e
        (pend, awaiting, paid_rows, withdrawals, liquidity, pending_ads,
         tasks, queued_rows, token_rows, packets, escrow_rows) = batch
        paid = paid_rows[0] if paid_rows else {"c": 0, "usd": 0, "kes": 0}
        liq_map = {r["symbol"]: float(r["cap_amount"] or 0) for r in liquidity}
        stats = safe("stats", admin_stats, None)
        return {"desk_open": safe("desk_open", desk_open, False),
                "testers": sorted(safe("testers", tester_ids, set())),
                "pending_orders": [dict(o, has_proof_image=bool(o["has_proof_image"]))
                                   for o in pend],
                "awaiting_orders": [dict(o, has_proof_image=bool(o["has_proof_image"]))
                                    for o in awaiting],
                "editable_texts": safe("editable_texts", editable_texts_public, {}),
                "payment_details": safe("payment_details",
                                        payment_details_public, {}),
                "payment_methods": safe("payment_methods",
                                        payment_methods_all, []),
                "pending_withdrawals": withdrawals,
                "ledger": {"paid_count": paid["c"], "paid_usd": paid["usd"],
                           "paid_kes": paid["kes"],
                           "users": (stats or {}).get("users", 0)},
                "tokens": safe("tokens", lambda: [
                    token_public(t, liq_map, {}, light=True, admin=True)
                    for t in token_rows], []),
                "red_packets": [dict(p, claims=[], claims_lazy=True)
                                for p in packets],
                "escrow": escrow_public(escrow_rows[0] if escrow_rows else None,
                                        next(iter(ADMIN_IDS), 0)),
                "buy_liquidity": liquidity,
                "buy_spread_pct": safe("buy_spread_pct", buy_spread_pct, 25),
                "buy_pricing": safe("buy_pricing", lambda: buy_pricing_admin(token_rows), {}),
                "pro_settings": safe("pro_settings", lambda: pro_settings(token_rows), {}),
                "advertise": safe("advertise", lambda: advertise_state(
                    (stats or {}).get("users")), {}),
                "pending_ads": pending_ads,
                "tasks": tasks,
                "task_reviews": safe("task_reviews", pending_task_reviews, []),
                "queued_actions": queued_rows[0]["c"] if queued_rows else 0,
                "stats": stats,
                # heavy sections: loaded on demand by the dashboard
                "lazy_sections": ["users", "orders", "support", "escrows",
                                  "packets"],
                "orders_all": [], "users": [], "users_trust": [],
                "support_messages": [], "escrows_recent": [],
                "section_errors": errors}
    def _gate(self, user):
        if not desk_open() and not can_use_closed(user["id"]):
            raise ValueError(f"Desk is CLOSED right now. Support hours: {SUPPORT_HOURS}.")

    def _post(self):
        path = urllib.parse.urlparse(self.path).path
        data = self._body()
        if path == "/api/auth/nonce":
            ensure_schema()
            nonce = secrets.token_urlsafe(24)
            db.execute("INSERT INTO app_nonces(nonce_hash,created_at,expires_at,"
                       "device_hash,fingerprint_hash) VALUES(?,?,?,?,?)",
                       (_hash(nonce), int(time.time()), int(time.time()) + NONCE_TTL,
                        _clean_device_hash(data.get("device_hash") or
                                           self.headers.get("X-Device-Hash", "")),
                        _clean_device_hash(data.get("fingerprint_hash") or
                                           self.headers.get("X-Fingerprint-Hash", ""))))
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
            record_device(row["user_id"],
                          data.get("device_hash") or row.get("device_hash") or
                          self.headers.get("X-Device-Hash", ""),
                          data.get("fingerprint_hash") or
                          row.get("fingerprint_hash") or
                          self.headers.get("X-Fingerprint-Hash", ""))
            return self._json({"token": token})
        user = self._user()
        if not user:
            return self._json({"error": "unauthorised"}, 401)
        record_device(user["id"],
                      data.get("device_hash") or
                      self.headers.get("X-Device-Hash", ""),
                      data.get("fingerprint_hash") or
                      self.headers.get("X-Fingerprint-Hash", ""), current=user)
        if user["banned"] and user["id"] not in ADMIN_IDS:
            return self._json({"error": "banned"}, 403)
        uid = user["id"]
        if path.startswith("/api/admin/"):
            if uid not in ADMIN_IDS:
                return self._json({"error": "admin only"}, 403)
            return self._admin_post(path, data, user)
        if is_restricted(user) and (path in ("/api/quote", "/api/orders",
                "/api/withdraw") or path.startswith("/api/buy/")
                or path.startswith("/api/escrow/")):
            return self._json({"error": RESTRICTED_MSG, "restricted": True}, 403)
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
                       "payout_method,payout_detail,status,created_at,pro) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (oid, uid, t["symbol"], amount, qq["price_usd"], qq["total_usd"],
                        qq["total_kes"], method, detail, "awaiting_deposit", int(time.time()),
                        1 if qq.get("pro") else 0))
            queue("order_notify", {"order_id": oid, "amount": amount, "symbol": t["symbol"],
                                   "total_kes": qq["total_kes"], "total_usd": qq["total_usd"],
                                   "user_id": uid, "username": user["username"],
                                   "payout_method": method, "payout_detail": detail,
                                   "pro": bool(qq.get("pro"))})
            return self._json({"order_id": oid, "total_usd": qq["total_usd"],
                               "pro": bool(qq.get("pro")),
                               "total_kes": qq["total_kes"], "display": qq["display"],
                               "amount": amount, "symbol": t["symbol"],
                               "deposit_info": token_public(t)["deposit_info"],
                               "deposit_copy": token_public(t)["deposit_copy"],
                               "expiry_minutes": ORDER_EXPIRY_MIN})
        if path in ("/api/buy/quote", "/api/buy/orders"):
            ensure_schema()
            t = get_token(str(data.get("symbol", "")).upper())
            amount = float(data.get("amount") or 0)
            if not t or not token_is_live(t):
                raise ValueError("Asset not available to buy.")
            if amount <= 0:
                raise ValueError("Enter an amount above 0.")
            stock = buy_liquidity_map().get(t["symbol"], 0)
            if data.get("pro"):
                _perr = pro_buy_stock_error(t, stock)
                if _perr:
                    raise ValueError(_perr)
            elif t["min_amount"] and 0 < stock < t["min_amount"]:
                raise ValueError(
                    f"{t['symbol']} is Low liquidity right now — minimum "
                    f"buy is {t['min_amount']:g} {t['symbol']} and stock "
                    "is below that. Check back later.")
            if t["min_amount"] and amount < t["min_amount"]:
                raise ValueError(f"Minimum is {t['min_amount']:g} {t['symbol']}.")
            if stock <= 0:
                raise ValueError(f"{t['symbol']} is out of stock right now.")
            if amount > stock:
                raise ValueError(f"Only {stock:g} {t['symbol']} in stock right now.")
            qq = buy_quote(t, amount, pro=bool(data.get("pro")))
            if qq is None:
                raise ValueError("Rate updating — try again shortly.")
            if path == "/api/buy/quote":
                return self._json({"symbol": t["symbol"], "amount": amount,
                                   "stock": stock, **qq})
            method = str(data.get("pay_method", ""))
            detail = str(data.get("receive_detail", "")).strip()
            if method not in ("mpesa", "usdt"):
                raise ValueError("Choose M-Pesa or USDT (BSC) to pay.")
            if not detail:
                raise ValueError("Enter the wallet / UID / address to receive the asset.")
            _, rowcount, _ = db.execute(
                "UPDATE buy_liquidity SET cap_amount=cap_amount-?,updated_at=? "
                "WHERE symbol=? AND cap_amount>=?",
                (amount, int(time.time()), t["symbol"], amount))
            if not rowcount:
                raise ValueError(f"{t['symbol']} just went out of stock — try a smaller amount.")
            oid = "CL-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
            try:
                db.execute("INSERT INTO orders(id,user_id,symbol,amount,price_usd,total_usd,total_kes,"
                           "payout_method,payout_detail,status,created_at,direction,liquidity_reserved,pro)"
                           " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1,?)",
                           (oid, uid, t["symbol"], amount, qq["price_usd"], qq["total_usd"],
                            qq["total_kes"], method, detail, "awaiting_deposit",
                            int(time.time()), "buy", 1 if qq.get("pro") else 0))
            except Exception:
                db.execute("UPDATE buy_liquidity SET cap_amount=cap_amount+? WHERE symbol=?",
                           (amount, t["symbol"]))
                raise
            pay_info = (f"Pay KSh {qq['total_kes']:,.2f} via M-Pesa to {payment_detail('buy_mpesa')}"
                        if method == "mpesa" else
                        f"Pay ${qq['total_usd']:,.2f} USDT (BSC / BEP20) to {payment_detail('buy_bsc')}")
            _alt = payment_methods_text("buy")
            if _alt:
                pay_info += "\n" + _alt
            queue("buy_order_notify", {"order_id": oid, "amount": amount,
                                       "symbol": t["symbol"],
                                       "total_kes": qq["total_kes"],
                                       "total_usd": qq["total_usd"],
                                       "user_id": uid, "username": user["username"],
                                       "pay_method": method, "receive_detail": detail,
                                       "pro": bool(qq.get("pro"))})
            return self._json({"order_id": oid, "direction": "buy",
                               "pro": bool(qq.get("pro")),
                               "total_usd": qq["total_usd"], "total_kes": qq["total_kes"],
                               "display": qq["display"], "amount": amount,
                               "symbol": t["symbol"], "pay_method": method,
                               "pay_info": pay_info,
                               "payment_methods": payment_methods_for("buy"),
                               "pay_copy": payment_detail("buy_mpesa") if method == "mpesa" else payment_detail("buy_bsc"),
                               "receive_detail": detail,
                               "expiry_minutes": ORDER_EXPIRY_MIN})
        if path == "/api/orders/proof":
            ensure_schema()
            oid = str(data.get("order_id", ""))
            proof = str(data.get("proof", "")).strip()
            image_b64 = str(data.get("image_b64", "") or "")
            if not proof and not image_b64:
                raise ValueError("Enter tx hash / sender username, or upload a screenshot.")
            order = q1("SELECT * FROM orders WHERE id=? AND user_id=?", (oid, uid))
            if not order or order["status"] not in ("awaiting_deposit", "pending_review"):
                raise ValueError("No open order with that reference.")
            if image_b64:
                clean, mime = validate_image_b64(image_b64, "Proof screenshot")
                db.execute("UPDATE orders SET proof_image_b64=?,proof_image_mime=? WHERE id=?",
                           (clean, mime, oid))
                proof = (proof + " [screenshot attached]").strip()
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
            # auto-clear any unpaid credit tied to the cancelled order
            _ord = q1("SELECT * FROM orders WHERE id=?", (oid,))
            restore_buy_liquidity(_ord)
            db.execute("DELETE FROM referral_credits WHERE order_id=? AND paid_out=0", (oid,))
            db.execute("UPDATE orders SET referral_paid=0 WHERE id=?", (oid,))
            queue("order_cancelled", {"order_id": oid, "user_id": uid,
                                      "username": user["username"]})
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
                raise ValueError("Choose USDT BSC (BEP20) address or M-Pesa and enter the detail.")
            check_device_reward(uid)  # one rewards account per device
            wid = "WD-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
            fee = round(amount * 0.05, 4)
            db.execute("INSERT INTO withdrawals(id,user_id,amount_usd,fee_usd,method,detail,"
                       "status,created_at) VALUES(?,?,?,?,?,?,?,?)",
                       (wid, uid, amount, fee, method, detail, "pending", int(time.time())))
            register_device_reward(uid, "withdraw")
            queue("withdraw_notify", {"withdrawal_id": wid, "user_id": uid,
                                      "username": user["username"], "amount_usd": amount,
                                      "fee_usd": fee,
                                      "method": method, "detail": detail})
            return self._json({"withdrawal_id": wid, "fee_usd": fee,
                               "receive_usd": round(amount - fee, 2)})
        if path == "/api/tasks/submit":
            return self._json({"ok": True, "task": submit_manual_task(
                uid, int(data.get("task_id") or 0),
                screenshots=data.get("screenshots") or [],
                proof_link=data.get("proof_link", ""),
                proof_username=data.get("proof_username", ""))})
        if path == "/api/tasks/start":
            return self._json({"ok": True,
                               "task": start_task(uid, int(data.get("task_id") or 0)),
                               "verify_seconds": TASK_VERIFY_SECONDS})
        if path.startswith("/api/escrow/"):
            ensure_schema()
            return self._escrow_post(path, data, user)
        if path == "/api/advertise":
            ensure_schema()
            return self._advertise_post(data, user)
        if path == "/api/support":
            text = str(data.get("message", "")).strip()
            if not text:
                raise ValueError("Type a message first.")
            ensure_schema()
            db.execute("INSERT INTO support_messages(user_id,username,first_name,"
                       "message,source,status,created_at) "
                       "VALUES(?,?,?,?,?,'open',?)",
                       (uid, user["username"] or "", user["first_name"] or "",
                        text[:2000], "app", int(time.time())))
            queue("support_notify", {"user_id": uid, "username": user["username"],
                                     "first_name": user["first_name"], "message": text[:1000]})
            return self._json({"ok": True, "queued": True})
        return self._json({"error": "not found"}, 404)

    def _my_escrow(self, uid):
        e = expire_escrow_lazy(active_escrow())
        if e and uid in (e["buyer_id"], e["seller_id"], e["opener_id"]):
            return e
        return None

    def _escrow_post(self, path, data, user):
        uid = user["id"]
        if path == "/api/escrow/create":
            if expire_escrow_lazy(active_escrow()):
                raise ValueError("An escrow is already pending/ongoing. Only one at a time — try again when it finishes.")
            role = str(data.get("role", ""))
            item = str(data.get("item", "")).strip()[:200]
            method = str(data.get("method", ""))
            amount = round(float(data.get("amount") or 0), 2)
            if role not in ("buyer", "seller"):
                raise ValueError("Choose: are you the buyer or the seller?")
            if not item:
                raise ValueError("Describe the item / account / USDT / gift card.")
            if method not in ("bsc", "mpesa"):
                raise ValueError("Hold method must be USDT BSC or M-Pesa.")
            if amount < 1:
                raise ValueError("Escrow minimum is $1 — below that it is rejected.")
            fee, _seller_gets = esc_amounts(amount)
            total = amount  # buyer funds full agreed price; fee deducted from it
            eid = "ESC-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
            for _ in range(20):
                code = "CLTD" + "".join(random.choices(string.digits, k=2))
                if not q1("SELECT id FROM escrows WHERE join_code=? AND status IN "
                          "('awaiting_counterparty','awaiting_admin','awaiting_payment',"
                          "'proof_submitted','funded','completed','disputed')", (code,)):
                    break
            buyer = uid if role == "buyer" else None
            seller = uid if role == "seller" else None
            db.execute("INSERT INTO escrows(id,opener_id,opener_role,counterparty_username,"
                       "counterparty_id,buyer_id,seller_id,item,amount_usd,fee_usd,total_usd,"
                       "method,status,created_at,join_code) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (eid, uid, role, "", None, buyer, seller, item, amount, fee, total,
                        method, "awaiting_counterparty", int(time.time()), code))
            queue("escrow_created", {"escrow_id": eid})
            e = q1("SELECT * FROM escrows WHERE id=?", (eid,))
            return self._json({"ok": True, "escrow": escrow_public(e, uid),
                               "join_code": code})
        if path == "/api/escrow/lookup":
            code = str(data.get("code", "")).strip().upper()
            e = expire_escrow_lazy(active_escrow())
            if not e or (e.get("join_code") or "") != code:
                raise ValueError("Invalid or expired escrow code.")
            if e["status"] != "awaiting_counterparty":
                raise ValueError("This escrow already has both sides.")
            if uid == e["opener_id"]:
                raise ValueError("You created this escrow — give the code to the other person.")
            d = escrow_public(e, uid)
            for k in ("proof", "seller_payout_detail", "buyer_payout_detail"):
                d.pop(k, None)
            d["you_are"] = "seller" if e["opener_role"] == "buyer" else "buyer"
            return self._json({"ok": True, "escrow": d})
        if path == "/api/escrow/join":
            code = str(data.get("code", "")).strip().upper()
            e = expire_escrow_lazy(active_escrow())
            if not e or (e.get("join_code") or "") != code:
                raise ValueError("Invalid or expired escrow code.")
            if e["status"] != "awaiting_counterparty":
                raise ValueError("This escrow already has both sides.")
            if uid == e["opener_id"]:
                raise ValueError("You created this escrow — give the code to the other person.")
            buyer = e["buyer_id"] or uid
            seller = e["seller_id"] or uid
            _, rowcount, _ = db.execute(
                "UPDATE escrows SET counterparty_id=?,buyer_id=?,seller_id=?,"
                "status='awaiting_admin',admin_deadline=? WHERE id=? "
                "AND status='awaiting_counterparty'",
                (uid, buyer, seller, int(time.time()) + 600, e["id"]))
            if not rowcount:
                raise ValueError("This escrow already has both sides.")
            queue("escrow_joined", {"escrow_id": e["id"]})
            e = q1("SELECT * FROM escrows WHERE id=?", (e["id"],))
            return self._json({"ok": True, "escrow": escrow_public(e, uid)})
        e = self._my_escrow(uid)
        if not e:
            raise ValueError("You have no active escrow.")
        if path == "/api/escrow/proof":
            if uid != e["buyer_id"]:
                raise ValueError("Only the buyer submits hold proof.")
            if e["status"] not in ("awaiting_payment", "proof_submitted"):
                raise ValueError("Escrow is not waiting for hold proof yet. Do not send money before admin accepts.")
            proof = str(data.get("proof", "")).strip()
            if not proof:
                raise ValueError("Enter tx hash / M-Pesa code as proof.")
            db.execute("UPDATE escrows SET status='proof_submitted',proof=? WHERE id=?",
                       (proof[:500], e["id"]))
            queue("escrow_proof_notify", {"escrow_id": e["id"]})
            return self._json({"ok": True, "escrow": escrow_public(
                q1("SELECT * FROM escrows WHERE id=?", (e["id"],)), uid)})
        if path == "/api/escrow/payout":
            detail = str(data.get("detail", "")).strip()
            if not detail:
                raise ValueError("Enter your payout detail.")
            if uid == e["seller_id"]:
                db.execute("UPDATE escrows SET seller_payout_detail=? WHERE id=?",
                           (detail[:200], e["id"]))
            elif uid == e["buyer_id"]:
                db.execute("UPDATE escrows SET buyer_payout_detail=? WHERE id=?",
                           (detail[:200], e["id"]))
            else:
                raise ValueError("You are not part of this escrow.")
            return self._json({"ok": True})
        if path == "/api/escrow/complete":
            if e["status"] != "funded":
                raise ValueError("Escrow is not in the trading stage yet.")
            col = "buyer_done" if uid == e["buyer_id"] else "seller_done"
            db.execute(f"UPDATE escrows SET {col}=1 WHERE id=?", (e["id"],))
            e = q1("SELECT * FROM escrows WHERE id=?", (e["id"],))
            if e["buyer_done"] and e["seller_done"]:
                db.execute("UPDATE escrows SET status='completed' WHERE id=?", (e["id"],))
                queue("escrow_complete_notify", {"escrow_id": e["id"]})
                e = q1("SELECT * FROM escrows WHERE id=?", (e["id"],))
            return self._json({"ok": True, "escrow": escrow_public(e, uid)})
        if path == "/api/escrow/dispute":
            if e["status"] not in ("funded", "completed"):
                raise ValueError("This escrow cannot be disputed now.")
            db.execute("UPDATE escrows SET status='disputed' WHERE id=?", (e["id"],))
            queue("escrow_dispute_notify", {"escrow_id": e["id"], "user_id": uid})
            return self._json({"ok": True, "escrow": escrow_public(
                q1("SELECT * FROM escrows WHERE id=?", (e["id"],)), uid)})
        if path == "/api/escrow/cancel":
            if e["status"] not in ("awaiting_counterparty", "awaiting_admin"):
                raise ValueError("This escrow cannot be cancelled now — contact support.")
            db.execute("UPDATE escrows SET status='cancelled' WHERE id=?", (e["id"],))
            queue("escrow_cancelled", {"escrow_id": e["id"], "user_id": uid})
            return self._json({"ok": True})
        return self._json({"error": "not found"}, 404)

    def _advertise_post(self, data, user):
        st = advertise_state()
        if not st["open"]:
            raise ValueError(f"Advertising opens at {ADVERTISE_MIN_USERS} users "
                             f"(currently {st['users']}).")
        title = str(data.get("title", "")).strip()[:80]
        link = str(data.get("link", "")).strip()[:300]
        desc = str(data.get("description", "")).strip()[:500]
        proof = str(data.get("proof", "")).strip()[:300]
        if not desc:
            raise ValueError("Add a short description of your task.")
        if not title:
            title = desc[:60]
        if not (link.startswith("https://") or link.startswith("http://")
                or link.startswith("t.me/") or link.startswith("@")):
            raise ValueError("Link must be a full https:// link (group, X, Instagram, Facebook…).")
        if not proof:
            _alt = payment_methods_text("advertise")
            raise ValueError(f"Pay ${st['cost_usd']:,.2f} USDT BSC (BEP20) to "
                             f"{payment_detail('advertise_bsc')}"
                             + (f"\n{_alt}" if _alt else "")
                             + " and enter the tx hash / proof.")
        shot, mime = validate_image_b64(data.get("screenshot_b64", ""),
                                        "Payment screenshot")
        _, _, last = db.execute(
            "INSERT INTO advertisements(user_id,title,link,description,banner_b64,"
            "screenshot_b64,screenshot_mime,proof,cost_usd,users_at_submit,"
            "max_completions,reward_per_user,status,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (user["id"], title, link, desc, "", shot, mime, proof, st["cost_usd"],
             st["users"], st["slots"], ADVERTISE_TASK_REWARD,
             "pending_review", int(time.time())))
        queue("advertise_submitted", {"ad_id": last})
        return self._json({"ok": True, "ad_id": last, "cost_usd": st["cost_usd"],
                           "slots": st["slots"],
                           "reward_per_user_usd": ADVERTISE_TASK_REWARD,
                           "status": "pending_review"})

    def _validated_quote(self, data):
        t = get_token(str(data.get("symbol", "")).upper())
        if not t or not token_is_live(t):
            raise ValueError("Asset not available.")
        amount = float(data.get("amount") or 0)
        if amount <= 0:
            raise ValueError("Enter an amount above 0.")
        if t["min_amount"] and amount < t["min_amount"]:
            raise ValueError(f"Minimum is {t['min_amount']:g} {t['symbol']}.")
        if t["max_amount"] and amount > t["max_amount"]:
            raise ValueError(f"Maximum right now is {t['max_amount']:g} {t['symbol']}.")
        qq = quote(t, amount, pro=bool(data.get("pro")))
        if qq is None:
            raise ValueError("Rate updating — try again shortly.")
        return t, amount, qq

    def _admin_post(self, path, data, user):
        uid = user["id"]
        # Pure-DB edits execute directly here.
        if path == "/api/admin/desk":
            set_setting("open", "1" if data.get("open") else "0")
            return self._json({"desk_open": desk_open()})
        if path == "/api/admin/tokens":
            t = create_token(data)
            return self._json({"ok": True, "token": token_public(t, admin=True),
                               "tokens": [token_public(x, admin=True) for x in all_tokens()]})
        if path == "/api/admin/tokens/status":
            action = data.get("action") or data.get("status") or (
                "show" if data.get("active") else "hide")
            t = set_token_status(data.get("symbol", ""), action)
            return self._json({"ok": True, "token": token_public(t, admin=True),
                               "tokens": [token_public(x, admin=True) for x in all_tokens()]})
        if path == "/api/admin/tokens/edit":
            t = update_token(data)
            return self._json({"ok": True, "token": token_public(t, admin=True),
                               "tokens": [token_public(x, admin=True) for x in all_tokens()]})
        if path == "/api/admin/texts":
            texts = save_editable_text(str(data.get("key", "")),
                                       data.get("value"),
                                       reset=bool(data.get("reset")))
            return self._json({"ok": True, "editable_texts": texts})
        if path == "/api/admin/payment-details":
            return self._json({"ok": True,
                               "payment_details": save_payment_details(data)})
        if path == "/api/admin/payment-methods":
            return self._json({"ok": True,
                               "payment_methods": save_payment_method(data)})
        if path == "/api/admin/device":
            return self._json(admin_device_action(
                data.get("user_id"), str(data.get("action", ""))))
        if path == "/api/admin/restrict":
            ensure_schema()
            target = int(data.get("user_id") or 0)
            if target <= 0:
                raise ValueError("Enter the Telegram user ID first.")
            if target in ADMIN_IDS:
                raise ValueError("Admin cannot be restricted.")
            if not q1("SELECT id FROM users WHERE id=?", (target,)):
                raise ValueError("User not found — they must /start the bot first.")
            queue("restrict", {"admin_id": uid, "user_id": target,
                               "restrict": bool(data.get("restrict"))})
            return self._json({"ok": True, "queued": True, "user_id": target,
                               "restricted": bool(data.get("restrict"))})
        if path == "/api/admin/add-balance":
            ensure_schema()
            target = int(data.get("user_id") or 0)
            try:
                amount = round(float(data.get("amount_usd")), 2)
            except (TypeError, ValueError):
                raise ValueError("Enter the amount in USD.")
            reason = str(data.get("reason") or "").strip()[:120]
            if not target or not q1("SELECT id FROM users WHERE id=?", (target,)):
                raise ValueError("User not found — they must /start the bot first.")
            if not (0 < amount <= 1000):
                raise ValueError("Amount must be above $0 and at most $1,000.")
            if len(reason) < 3:
                raise ValueError("Enter a reason (shown in their history).")
            source = f"ADMIN-{int(time.time())}"
            db.execute("INSERT INTO referral_credits(referrer_id,order_id,"
                       "amount_usd,paid_out,created_at,reason) VALUES(?,?,?,?,?,?)",
                       (target, source, amount, 0, int(time.time()), reason))
            queue("balance_credit", {"admin_id": uid, "user_id": target,
                                     "amount_usd": amount, "reason": reason})
            return self._json({"ok": True, "user_id": target, "amount_usd": amount,
                               "reason": reason, "source": source,
                               "balance_usd": wallet_balance(target)})
        if path == "/api/admin/rates":
            sym = str(data.get("symbol", "")).upper()
            _t = get_token(sym)
            if not _t:
                raise ValueError("Unknown asset.")
            for _k in ("price_kes", "price_usd"):
                if data.get(_k) is not None and not float(data[_k]) > 0:
                    raise ValueError("Rate must be above 0.")
            if data.get("price_kes") is not None and data.get("price_usd") is not None:
                raise ValueError("Send ONE rate only (KSh or USD).")
            if data.get("price_kes") is not None:
                if token_type(_t) == "exchange":
                    db.execute("UPDATE tokens SET price_kes=?, tiers=?, "
                               "pricing='tiered_kes' WHERE symbol=?",
                               (float(data["price_kes"]),
                                json.dumps([[None, float(data["price_kes"])]]), sym))
                else:
                    db.execute("UPDATE tokens SET price_kes=?, pricing='kes' WHERE symbol=?",
                               (float(data["price_kes"]), sym))
            if data.get("price_usd") is not None:
                db.execute("UPDATE tokens SET price_usd=?, pricing='usd' WHERE symbol=?",
                           (float(data["price_usd"]), sym))
            if any(data.get(k) is not None for k in
                   ("discount_type", "discount_value", "discount_kes",
                    "discount_pct")):
                _dt = str(data.get("discount_type") or "").strip().lower()
                _dt = {"kes": "kes", "flat": "kes", "pct": "pct",
                       "percent": "pct"}.get(
                           _dt, "kes" if data.get("discount_kes") is not None
                           else "pct")
                _dv = float(next(data[k] for k in
                                 ("discount_value", "discount_kes",
                                  "discount_pct") if data.get(k) is not None))
                if _dv < 0:
                    raise ValueError("Discount cannot be negative.")
                db.execute("UPDATE tokens SET discount_type=?, discount_kes=?,"
                           " discount_pct=? WHERE symbol=?",
                           (_dt, _dv if _dt == "kes" else 0,
                            _dv if _dt == "pct" else 0, sym))
            if data.get("kes_per_usd") is not None:
                _kpu = float(data["kes_per_usd"])
                if _kpu < 0:
                    raise ValueError("KSh per $1 worth cannot be negative.")
                db.execute("UPDATE tokens SET kes_per_usd=? WHERE symbol=?",
                           (_kpu, sym))
            if data.get("tiers"):
                db.execute("UPDATE tokens SET tiers=?, pricing='tiered_kes' WHERE symbol=?",
                           (json.dumps(data["tiers"]), sym))
            _snap = get_token(sym)
            if _snap:
                record_rate_snapshot(sym, token_price(_snap), force=True)
            return self._json({"ok": True, "rates": [token_public(t) for t in live_tokens()]})
        if path == "/api/admin/redpackets":
            p = create_red_packet(data.get("pool_usd"), data.get("max_users"),
                                  data.get("mode"), data.get("code"),
                                  data.get("expiry_hours"))
            return self._json({"ok": True, "packet": p})
        if path == "/api/admin/tasks":
            t = create_task(data.get("title"), data.get("link"),
                            data.get("reward_usd"), data.get("max_completions"),
                            description=data.get("description", ""),
                            created_by=uid,
                            task_type=data.get("task_type", "auto"),
                            req_screenshots=data.get("req_screenshots", 0),
                            req_link=bool(data.get("req_link")),
                            req_username=bool(data.get("req_username")))
            return self._json({"ok": True, "task": t})
        if path == "/api/admin/tasks/decide":
            return self._json({"ok": True, **decide_task_claim(
                data.get("claim_id"), bool(data.get("approve")),
                reason=data.get("reason", ""))})
        if path == "/api/admin/tasks/proof":
            ensure_schema()
            c = q1("SELECT screenshot1_b64,screenshot1_mime,screenshot2_b64,"
                   "screenshot2_mime,screenshot3_b64,screenshot3_mime,"
                   "proof_link,proof_username FROM task_claims WHERE id=?",
                   (int(data.get("claim_id") or 0),))
            if not c:
                raise ValueError("Task claim not found.")
            shots = [{"image_b64": c[f"screenshot{i}_b64"] or "",
                      "image_mime": c[f"screenshot{i}_mime"] or "image/jpeg"}
                     for i in (1, 2, 3) if c[f"screenshot{i}_b64"]]
            return self._json({"ok": True, "screenshots": shots,
                               "proof_link": c["proof_link"] or "",
                               "proof_username": c["proof_username"] or ""})
        if path == "/api/admin/tasks/toggle":
            ensure_schema()
            db.execute("UPDATE tasks SET active=? WHERE id=?",
                       (1 if data.get("active") else 0, int(data.get("task_id") or 0)))
            return self._json({"ok": True})
        if path == "/api/admin/trust":
            ensure_schema()
            target = int(data.get("user_id") or 0)
            if not target:
                raise ValueError("Enter a user ID.")
            if not int(float(data.get("delta") or 0)):
                raise ValueError("Enter trust points (+/-), not 0.")
            record_activity(target, "admin_adjust",
                            int(float(data.get("delta") or 0)), 0,
                            f"{int(time.time())}-{uid}")
            return self._json({"ok": True, "user_id": target,
                               "trust": trust_profile(target)})
        if path == "/api/admin/pro-settings":
            rows = data.get("tokens")
            if not isinstance(rows, list):
                raise ValueError("Send the Pro token list.")
            ensure_schema()
            known = {t["symbol"] for t in all_tokens()}
            cleaned = []
            for r in rows:
                sym = str((r or {}).get("symbol") or "").upper()
                if sym not in known:
                    raise ValueError(f"Unknown token {sym or '(blank)'}.")
                try:
                    min_amt = float(r.get("min_amount") or 0)
                    buy_p = float(r.get("buy_price") or 0)
                    sell_p = float(r.get("sell_price") or 0)
                except (TypeError, ValueError):
                    raise ValueError(f"{sym}: enter numbers for minimum and prices.")
                cur = str(r.get("currency") or "").lower()
                if cur not in ("kes", "usd"):
                    raise ValueError(f"{sym}: choose KSh or USD.")
                if min_amt < 0 or buy_p < 0 or sell_p < 0:
                    raise ValueError(f"{sym}: minimum and prices cannot be negative.")
                if r.get("included") and (min_amt <= 0 or buy_p <= 0 or sell_p <= 0):
                    raise ValueError(f"{sym}: to include in Pro, set a minimum amount "
                                     "and both Pro prices (we buy at / we sell at).")
                cleaned.append((1 if r.get("included") else 0, min_amt, buy_p,
                                sell_p, cur, sym))
            for vals in cleaned:
                db.execute("UPDATE tokens SET pro_included=?,pro_min_amount=?,"
                           "pro_buy_price=?,pro_sell_price=?,pro_currency=? "
                           "WHERE symbol=?", vals)
            set_setting("pro_enabled", "1" if data.get("enabled") else "0")
            return self._json({"ok": True, "pro_settings": pro_settings()})
        if path == "/api/admin/buy-spread":
            sym = str(data.get("symbol") or "").strip().upper()
            if sym:
                # One Save from the Buy-from-Desk editor: sell price
                # (unlisted tokens; Admin typed ONE of spread % / sell
                # KSh / sell $, stored as implied per-token spread)
                # AND/OR stock, saved together. Market/FX tokens save
                # stock only — their sell price follows market/FX.
                ensure_schema()
                tok = get_token(sym)
                if not tok:
                    raise ValueError(f"Unknown token {sym}.")
                has_price = any(data.get(k) not in (None, "")
                                for k in ("sell_price_kes", "sell_price_usd",
                                          "spread_pct"))
                has_stock = data.get("cap_amount") not in (None, "")
                if data.get("reset"):
                    db.execute("UPDATE tokens SET buy_spread_pct=NULL "
                               "WHERE symbol=?", (sym,))
                    return self._json({"ok": True,
                                       "row": buy_pricing_row(get_token(sym))})
                if not has_price and not has_stock:
                    raise ValueError("Type a sell price and/or stock first.")
                pct = cap = None
                if has_price:
                    if sell_pricing_kind(tok) != "unlisted":
                        raise ValueError(
                            f"{sym} sell price follows its market/FX rule "
                            "— only stock can be set here.")
                    try:
                        if data.get("sell_price_kes") not in (None, ""):
                            pct = spread_from_sell_price(
                                tok, sell_kes=float(data["sell_price_kes"]))
                        elif data.get("sell_price_usd") not in (None, ""):
                            pct = spread_from_sell_price(
                                tok, sell_usd=float(data["sell_price_usd"]))
                        else:
                            pct = float(data.get("spread_pct"))
                    except (TypeError, ValueError) as e:
                        raise ValueError(
                            str(e) if "buy price" in str(e)
                            or "Sell price" in str(e) else
                            "Enter a number: spread %, sell price "
                            "KSh, or sell price $.")
                    if pct <= -100:
                        raise ValueError("Sell price must be above 0.")
                if has_stock:
                    try:
                        cap = float(data["cap_amount"])
                    except (TypeError, ValueError):
                        raise ValueError("Enter the stock amount "
                                         "(0 = out of stock).")
                    if cap < 0:
                        raise ValueError("Stock cannot be negative.")
                if pct is not None:
                    db.execute("UPDATE tokens SET buy_spread_pct=? "
                               "WHERE symbol=?", (round(pct, 6), sym))
                if cap is not None:
                    db.execute(
                        "INSERT INTO buy_liquidity(symbol,cap_amount,"
                        "buy_price_usd,updated_at) VALUES(?,?,?,?) "
                        "ON CONFLICT(symbol) DO UPDATE SET "
                        "cap_amount=excluded.cap_amount,"
                        "updated_at=excluded.updated_at",
                        (sym, cap, 0, int(time.time())))
                row = buy_pricing_row(get_token(sym),
                                      buy_liquidity_map().get(sym, 0))
                return self._json({"ok": True, "row": row,
                                   "stock": row["stock"]})
            try:
                pct = float(data.get("spread_pct"))
            except (TypeError, ValueError):
                raise ValueError("Enter the spread % first.")
            if pct <= -100:
                raise ValueError("Spread must be above -100% (sell price above 0).")
            set_setting("buy_spread_pct", pct)
            return self._json({"ok": True, "buy_spread_pct": buy_spread_pct(),
                               "buy_pricing": buy_pricing_admin()})
        if path == "/api/admin/buy-liquidity":
            sym = str(data.get("symbol", "")).upper()
            if not get_token(sym):
                raise ValueError("Unknown asset.")
            try:
                cap = float(data.get("cap_amount"))
            except (TypeError, ValueError):
                raise ValueError("Enter the stock amount (0 = out of stock).")
            if cap < 0:
                raise ValueError("Stock cannot be negative.")
            db.execute("INSERT INTO buy_liquidity(symbol,cap_amount,buy_price_usd,updated_at)"
                       " VALUES(?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET"
                       " cap_amount=excluded.cap_amount,"
                       " buy_price_usd=excluded.buy_price_usd, updated_at=excluded.updated_at",
                       (sym, cap,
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
        if path == "/api/admin/advertise/decide":
            ensure_schema()
            queue("advertise_decide", {"admin_id": uid,
                                       "ad_id": int(data.get("ad_id") or 0),
                                       "approve": bool(data.get("approve"))})
            return self._json({"ok": True, "queued": True})
        if path == "/api/admin/advertise/toggle":
            ensure_schema()
            override = str(data.get("override", "auto"))
            if override not in ("auto", "open", "closed"):
                raise ValueError("Override must be auto, open or closed.")
            set_setting("advertise_override", override)
            return self._json({"ok": True, "advertise": advertise_state()})
        if path == "/api/admin/broadcast":
            text = str(data.get("message", "")).strip()
            if not text:
                raise ValueError("Type the announcement first.")
            queue("broadcast", {"admin_id": uid, "message": text})
            return self._json({"ok": True, "queued": True})
        if path == "/api/admin/ban":
            if int(data.get("user_id") or 0) <= 0:
                raise ValueError("Enter the Telegram user ID first.")
            queue("ban", {"admin_id": uid, "user_id": int(data.get("user_id") or 0),
                          "ban": bool(data.get("ban"))})
            return self._json({"ok": True, "queued": True})
        if path == "/api/admin/testers":
            if int(data.get("user_id") or 0) <= 0:
                raise ValueError("Enter the Telegram user ID first.")
            queue("tester", {"admin_id": uid, "user_id": int(data.get("user_id") or 0),
                             "add": bool(data.get("add"))})
            return self._json({"ok": True, "queued": True})
        if path == "/api/admin/orders/proof":
            ensure_schema()
            o = q1("SELECT proof,proof_image_b64,proof_image_mime FROM orders "
                   "WHERE id=?", (str(data.get("order_id", "")),))
            if not o:
                raise ValueError("Order not found.")
            return self._json({"ok": True, "proof": o["proof"],
                               "image_b64": o["proof_image_b64"] or "",
                               "image_mime": o["proof_image_mime"] or "image/jpeg"})
        if path == "/api/admin/ads/proof":
            ensure_schema()
            a = q1("SELECT proof,screenshot_b64,screenshot_mime "
                   "FROM advertisements WHERE id=?",
                   (int(data.get("ad_id") or 0),))
            if not a:
                raise ValueError("Advert not found.")
            return self._json({"ok": True, "proof": a["proof"],
                               "image_b64": a["screenshot_b64"] or "",
                               "image_mime": a["screenshot_mime"] or "image/jpeg"})
        if path == "/api/admin/support/reply":
            ensure_schema()
            text = str(data.get("message", "")).strip()
            if not text:
                raise ValueError("Type the reply first.")
            msg_id = int(data.get("message_id") or 0)
            target = int(data.get("user_id") or 0)
            if msg_id:
                m = q1("SELECT * FROM support_messages WHERE id=?", (msg_id,))
                if not m:
                    raise ValueError("Support message not found.")
                target = m["user_id"]
            if target <= 0:
                raise ValueError("No user to reply to.")
            if msg_id:
                db.execute("UPDATE support_messages SET status='replied',"
                           "reply_text=?,replied_at=? WHERE id=?",
                           (text[:2000], int(time.time()), msg_id))
            queue("support_reply", {"admin_id": uid, "user_id": target,
                                    "message": text[:2000]})
            return self._json({"ok": True, "queued": True, "user_id": target})
        return self._json({"error": "not found"}, 404)
