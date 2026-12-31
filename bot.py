import os
import random
import re
import sqlite3
import sys
import threading
import time
import traceback
import telebot
from telebot import apihelper, types


def log(msg):
    print(msg, flush=True)


def handle_uncaught_exception(exc_type, exc_value, exc_tb):
    log("[FATAL] Uncaught exception:")
    traceback.print_exception(exc_type, exc_value, exc_tb, file=sys.stdout)
    sys.stdout.flush()


sys.excepthook = handle_uncaught_exception

BOT_NAME = os.getenv("BOT_NAME", "Task Bot").strip() or "Task Bot"
TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "9030922085"))
SUPPORT_URL = os.getenv("SUPPORT_URL", "https://t.me/taskbotsupportw").strip()
ADS_URL = os.getenv("ADS_URL", SUPPORT_URL).strip()
YOUTUBE_SUB_URL = os.getenv("YOUTUBE_SUB_URL", "https://www.youtube.com/@Crypto_bot22").strip()
WELCOME_PHOTO_URL = os.getenv("WELCOME_PHOTO_URL", "").strip()
PROOFS_CHANNEL = os.getenv("PROOFS_CHANNEL", "@taskbot2323").strip()
MIN_WITHDRAW = float(os.getenv("MIN_WITHDRAW", "0.30"))
REFERRAL_REWARD = float(os.getenv("REFERRAL_REWARD", "0.0005"))

REF_BURST_WINDOW_SEC = int(os.getenv("REF_BURST_WINDOW_SEC", "20"))
REF_AUTO_BAN_SUSPICIOUS = os.getenv("REF_AUTO_BAN_SUSPICIOUS", "0").strip() in ("1", "true", "yes", "on")

DEFAULT_CHANNELS = ["@work2322", "@Crypto_earn2027", "@Alpha24236"]
LEGACY_CHANNELS = ["@creyptoearn22", "@work2232", "@alpha23232", "ورك 2322", "كريبتو ايرن 2027", "الفا 24236"]
ENV_CHANNELS = [c.strip() for c in os.getenv("FORCE_CHANNELS", "").split(",") if c.strip()]

FRUITS = [
    ("apple", "🍎 تفاحة"),
    ("banana", "🍌 موز"),
    ("grapes", "🍇 عنب"),
    ("strawberry", "🍓 فراولة"),
    ("watermelon", "🍉 بطيخ"),
    ("orange", "🍊 برتقال"),
]

WITHDRAW_METHODS = [
    ("binance", "🟡 Binance"),
    ("cwallet", "👛 C Wallet"),
    ("faucetpay", "💧 FaucetPay"),
    ("tonkeeper", "💎 Tonkeeper"),
]
METHOD_LABELS = dict(WITHDRAW_METHODS)


def parse_star_prices():
    default = {15: 0.15, 25: 0.25, 50: 0.50, 100: 1.00, 250: 2.50}
    env = os.getenv("STAR_PRICES", "").strip()
    if not env:
        return default
    result = dict(default)
    for part in env.split(","):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        try:
            result[int(k.strip())] = float(v.strip())
        except ValueError:
            continue
    return result


STAR_PRICES = parse_star_prices()
STAR_PACKAGES = sorted(STAR_PRICES.items())

log(f"[boot] BOT_TOKEN present: {bool(TOKEN)}, ADMIN_ID: {ADMIN_ID}")
if not TOKEN:
    log("[FATAL] BOT_TOKEN is missing in environment variables")
    while True:
        time.sleep(60)

apihelper.CONNECT_TIMEOUT = 15
apihelper.READ_TIMEOUT = 60

bot = telebot.TeleBot(TOKEN, threaded=True, num_threads=8)
BOT_USERNAME = ""


def refresh_bot_username():
    global BOT_USERNAME
    for _ in range(3):
        try:
            me = bot.get_me()
            BOT_USERNAME = (me.username or "").strip()
            log(f"[boot] Bot connected as @{BOT_USERNAME} (id={me.id})")
            return
        except Exception as exc:
            log(f"[boot] get_me warning: {exc}")
            time.sleep(2)


def init_db():
    preferred_path = os.getenv("DB_PATH", "/data/task_bot.db").strip() or "./task_bot.db"
    candidates = [preferred_path, os.path.expanduser("~/task_bot/task_bot.db"), "./task_bot.db"]
    last_err = None
    for path in dict.fromkeys(candidates):
        try:
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            c = sqlite3.connect(path, check_same_thread=False, timeout=30)
            c.execute("PRAGMA journal_mode=WAL;")
            c.execute("SELECT 1")
            log(f"[db] Using SQLite database at: {path}")
            return c
        except Exception as exc:
            last_err = exc
            log(f"[db] Failed opening {path}: {exc}")
    raise RuntimeError(f"Could not open any SQLite DB: {last_err}")


conn = init_db()
cur = conn.cursor()
db_lock = threading.RLock()

cur.execute(
    "CREATE TABLE IF NOT EXISTS users ("
    "user_id INTEGER PRIMARY KEY, full_name TEXT DEFAULT '', username TEXT DEFAULT '', "
    "balance REAL DEFAULT 0, captcha_ok INTEGER DEFAULT 0, invited_by INTEGER DEFAULT 0, "
    "ref_rewarded INTEGER DEFAULT 0, created_at INTEGER DEFAULT 0)"
)
cur.execute("CREATE TABLE IF NOT EXISTS banned_users (user_id INTEGER PRIMARY KEY)")
cur.execute("CREATE TABLE IF NOT EXISTS moderators (user_id INTEGER PRIMARY KEY)")
cur.execute("CREATE TABLE IF NOT EXISTS force_channels (channel TEXT PRIMARY KEY)")
cur.execute("CREATE TABLE IF NOT EXISTS force_channels_meta (channel TEXT PRIMARY KEY, invite_url TEXT DEFAULT '')")
cur.execute("""
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL, description TEXT DEFAULT '', url TEXT DEFAULT '',
    verification TEXT DEFAULT '', media_type TEXT DEFAULT '', media_file_id TEXT DEFAULT '',
    reward REAL NOT NULL, active INTEGER DEFAULT 1, category TEXT DEFAULT 'bots'
)
""")
for col_sql in (
    "ALTER TABLE users ADD COLUMN full_name TEXT DEFAULT ''",
    "ALTER TABLE users ADD COLUMN username TEXT DEFAULT ''",
    "ALTER TABLE users ADD COLUMN captcha_ok INTEGER DEFAULT 0",
    "ALTER TABLE users ADD COLUMN invited_by INTEGER DEFAULT 0",
    "ALTER TABLE users ADD COLUMN ref_rewarded INTEGER DEFAULT 0",
    "ALTER TABLE users ADD COLUMN created_at INTEGER DEFAULT 0",
    "ALTER TABLE tasks ADD COLUMN description TEXT DEFAULT ''",
    "ALTER TABLE tasks ADD COLUMN url TEXT DEFAULT ''",
    "ALTER TABLE tasks ADD COLUMN verification TEXT DEFAULT ''",
    "ALTER TABLE tasks ADD COLUMN media_type TEXT DEFAULT ''",
    "ALTER TABLE tasks ADD COLUMN media_file_id TEXT DEFAULT ''",
    "ALTER TABLE tasks ADD COLUMN category TEXT DEFAULT 'bots'",
):
    try:
        cur.execute(col_sql)
    except sqlite3.OperationalError:
        pass

cur.execute("CREATE TABLE IF NOT EXISTS completions (user_id INTEGER, task_id INTEGER, PRIMARY KEY (user_id, task_id))")
cur.execute("""
CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, task_id INTEGER NOT NULL,
    proof_photo_id TEXT DEFAULT '', status TEXT DEFAULT 'pending'
)
""")
try:
    cur.execute("ALTER TABLE submissions ADD COLUMN proof_photo_id TEXT DEFAULT ''")
except sqlite3.OperationalError:
    pass

cur.execute("""
CREATE TABLE IF NOT EXISTS withdrawals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
    amount REAL NOT NULL, method TEXT NOT NULL, status TEXT DEFAULT 'pending'
)
""")
cur.execute("""
CREATE TABLE IF NOT EXISTS referrals (
    inviter_id INTEGER NOT NULL, invited_id INTEGER PRIMARY KEY,
    reward REAL NOT NULL, created_at INTEGER DEFAULT 0
)
""")
try:
    cur.execute("ALTER TABLE referrals ADD COLUMN created_at INTEGER DEFAULT 0")
except sqlite3.OperationalError:
    pass

cur.execute("""
CREATE TABLE IF NOT EXISTS fake_referrals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, inviter_id INTEGER NOT NULL, invited_id INTEGER NOT NULL,
    reason TEXT NOT NULL, created_at INTEGER NOT NULL
)
""")
cur.execute("""
CREATE TABLE IF NOT EXISTS star_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
    package INTEGER NOT NULL, price REAL NOT NULL, status TEXT DEFAULT 'pending'
)
""")
conn.commit()


def parse_channel_input(raw):
    s = (raw or "").strip()
    if not s:
        return "", ""
    m = re.match(r"^https?://t\.me/(\+|joinchat/)([A-Za-z0-9_-]+)$", s)
    if m:
        return s, s
    m_pub = re.match(r"^https?://t\.me/([A-Za-z0-9_]+)$", s)
    if m_pub:
        return "@" + m_pub.group(1), f"https://t.me/{m_pub.group(1)}"
    if s.lstrip("-").isdigit():
        return s, ""
    if not s.startswith("@"):
        s = "@" + s
    return s, f"https://t.me/{s[1:]}"


def normalize_url(raw):
    s = (raw or "").strip()
    if not s:
        return ""
    if not s.startswith(("http://", "https://")):
        s = "https://" + s
    return s


def format_tg_user(tg_user, uid):
    if tg_user is None:
        return "غير معروف", "بدون يوزر", f"`{uid}`"
    full_name = " ".join(
        [p for p in [getattr(tg_user, "first_name", ""), getattr(tg_user, "last_name", "")] if p]
    ).strip() or "بدون اسم"
    uname = f"@{tg_user.username}" if getattr(tg_user, "username", None) else "بدون يوزر"
    return full_name, uname, f"`{uid}`"


def notify_proofs_channel(target_uid, task_title, reward, proof_photo_id=""):
    target_ch, _ = parse_channel_input(PROOFS_CHANNEL)
    if not target_ch:
        return
    with db_lock:
        cur.execute("SELECT full_name, username FROM users WHERE user_id = ?", (target_uid,))
        urow = cur.fetchone()
    full_name = (urow[0] if urow and urow[0] else "بدون اسم").strip()
    uname_raw = (urow[1] if urow and urow[1] else "").strip()
    uname = f"@{uname_raw.lstrip('@')}" if uname_raw else "بدون يوزر"
    caption = (
        f"✅ *تنفيذ مهمة جديدة*\n"
        f"👤 اسم الحساب: {full_name}\n"
        f"🔗 اسم المستخدم: {uname}\n"
        f"🆔 الـ ID: `{target_uid}`\n"
        f"🎯 نوع المهمة: *{task_title}*\n"
        f"💵 المكافأة: *{reward:.2f}$*"
    )
    try:
        if proof_photo_id:
            bot.send_photo(target_ch, proof_photo_id, caption=caption, parse_mode="Markdown")
        else:
            bot.send_message(target_ch, caption, parse_mode="Markdown")
    except Exception as exc:
        log(f"[proofs_channel] failed sending to {target_ch}: {exc}")


def notify_new_task_users(title, reward, media_type="", media_file_id="", category="bots"):
    cat_map = {"bots": "🤖 مهام البوتات", "sites": "🌐 مهام المواقع", "apps": "🎮 مهام التطبيقات والألعاب"}
    text = (
        f"🆕 *تم إضافة مهمة جديدة*\n"
        f"📂 القسم: *{cat_map.get(category, category)}*\n"
        f"🎯 المهمة: *{title}*\n"
        f"💵 المكافأة: *{reward:.2f}$*\n"
        f"ادخل من القائمة الرئيسية ونفّذها الآن."
    )

    def _worker():
        with db_lock:
            cur.execute("SELECT user_id FROM users")
            user_ids = [int(r[0]) for r in cur.fetchall()]
            cur.execute("SELECT user_id FROM banned_users")
            banned = {int(r[0]) for r in cur.fetchall()}
        targets = [u for u in dict.fromkeys(user_ids) if u not in banned]
        for uid in targets:
            try:
                if media_type == "photo" and media_file_id:
                    bot.send_photo(uid, media_file_id, caption=text, parse_mode="Markdown")
                elif media_type == "video" and media_file_id:
                    bot.send_video(uid, media_file_id, caption=text, parse_mode="Markdown")
                else:
                    bot.send_message(uid, text, parse_mode="Markdown")
            except Exception:
                pass
            time.sleep(0.05)

    threading.Thread(target=_worker, daemon=True).start()


with db_lock:
    for old_ch in LEGACY_CHANNELS:
        cur.execute("DELETE FROM force_channels WHERE channel = ?", (old_ch,))
        cur.execute("DELETE FROM force_channels_meta WHERE channel = ?", (old_ch,))
    raw_env = [c for c in ENV_CHANNELS if "youtube.com" not in c.lower() and "youtu.be" not in c.lower()]
    seed_channels = raw_env if raw_env else DEFAULT_CHANNELS
    for raw_ch in seed_channels:
        ch, inv = parse_channel_input(raw_ch)
        if ch:
            cur.execute("INSERT OR IGNORE INTO force_channels (channel) VALUES (?)", (ch,))
            if inv:
                cur.execute(
                    "INSERT INTO force_channels_meta (channel, invite_url) VALUES (?, ?) "
                    "ON CONFLICT(channel) DO UPDATE SET invite_url = excluded.invite_url",
                    (ch, inv),
                )
    conn.commit()

user_state = {}
captcha_challenges = {}


def is_super_admin(uid):
    return int(uid) == ADMIN_ID


def is_moderator(uid):
    with db_lock:
        cur.execute("SELECT 1 FROM moderators WHERE user_id = ?", (int(uid),))
        return cur.fetchone() is not None


def is_staff(uid):
    return is_super_admin(uid) or is_moderator(uid)


def is_banned(uid):
    if is_staff(uid):
        return False
    with db_lock:
        cur.execute("SELECT 1 FROM banned_users WHERE user_id = ?", (uid,))
        return cur.fetchone() is not None


def ensure_user(uid, notify_new=False, referrer_id=0, tg_user=None):
    now = int(time.time())
    full_name = ""
    uname = ""
    if tg_user is not None:
        full_name = " ".join(
            [p for p in [getattr(tg_user, "first_name", ""), getattr(tg_user, "last_name", "")] if p]
        ).strip()
        uname = (getattr(tg_user, "username", "") or "").strip()
    with db_lock:
        cur.execute("SELECT invited_by, created_at FROM users WHERE user_id = ?", (uid,))
        row = cur.fetchone()
        existed = row is not None
        if not existed:
            inv_id = referrer_id if (referrer_id and referrer_id != uid and not is_banned(referrer_id)) else 0
            cur.execute(
                "INSERT INTO users (user_id, full_name, username, balance, captcha_ok, invited_by, ref_rewarded, created_at) "
                "VALUES (?, ?, ?, 0, 0, ?, 0, ?)",
                (uid, full_name, uname, inv_id, now),
            )
            conn.commit()
        else:
            if full_name or uname:
                cur.execute(
                    "UPDATE users SET full_name = COALESCE(NULLIF(?, ''), full_name), "
                    "username = COALESCE(NULLIF(?, ''), username) WHERE user_id = ?",
                    (full_name, uname, uid),
                )
            if (row[1] or 0) == 0:
                cur.execute("UPDATE users SET created_at = ? WHERE user_id = ?", (now, uid))
            if referrer_id and referrer_id != uid and (row[0] or 0) == 0:
                cur.execute("UPDATE users SET invited_by = ? WHERE user_id = ?", (referrer_id, uid))
            conn.commit()
    if notify_new and not existed and not is_staff(uid):
        name_txt, uname_txt, id_md = format_tg_user(tg_user, uid)
        try:
            bot.send_message(
                ADMIN_ID,
                f"🆕 *دخول مستخدم جديد للبوت*\n"
                f"👤 الاسم: {name_txt}\n"
                f"🔗 اليوزر: {uname_txt}\n"
                f"🆔 المعرّف: {id_md}",
                parse_mode="Markdown",
            )
        except Exception:
            pass


def check_fake_referral(inviter_id, invited_id, tg_user=None):
    reasons = []
    now = int(time.time())
    if inviter_id == invited_id:
        reasons.append("إحالة ذاتية")
    if is_banned(inviter_id):
        reasons.append("المُحيل محظور")
    if abs(inviter_id - invited_id) <= 100:
        reasons.append("تقارب شديد في ID الحساب")
    if tg_user is not None:
        has_username = bool(getattr(tg_user, "username", None))
        has_photo = False
        try:
            photos = bot.get_user_profile_photos(invited_id, limit=1)
            has_photo = bool(photos and photos.total_count > 0)
        except Exception:
            has_photo = False
        if not has_username and not has_photo:
            reasons.append("حساب بدون يوزر وبدون صورة")
    with db_lock:
        cur.execute(
            "SELECT COUNT(*) FROM referrals WHERE inviter_id = ? AND created_at >= ?",
            (inviter_id, now - REF_BURST_WINDOW_SEC),
        )
        burst_count = int(cur.fetchone()[0] or 0)
        if burst_count >= 3:
            reasons.append(f"تكرار سريع ({burst_count} خلال {REF_BURST_WINDOW_SEC}ث)")
    return reasons


def award_referral_if_eligible(uid, tg_user=None):
    if is_staff(uid) or REFERRAL_REWARD <= 0:
        return
    now = int(time.time())
    with db_lock:
        cur.execute("SELECT invited_by, ref_rewarded FROM users WHERE user_id = ?", (uid,))
        row = cur.fetchone()
        if not row:
            return
        inviter_id, rewarded = int(row[0] or 0), int(row[1] or 0)
        if rewarded == 1 or inviter_id <= 0:
            return
        cur.execute("SELECT 1 FROM users WHERE user_id = ?", (inviter_id,))
        if cur.fetchone() is None:
            return
    reasons = check_fake_referral(inviter_id, uid, tg_user=tg_user)
    if reasons:
        reason_text = "، ".join(reasons)
        with db_lock:
            cur.execute(
                "INSERT INTO fake_referrals (inviter_id, invited_id, reason, created_at) VALUES (?, ?, ?, ?)",
                (inviter_id, uid, reason_text, now),
            )
            cur.execute("UPDATE users SET ref_rewarded = -1 WHERE user_id = ?", (uid,))
            if REF_AUTO_BAN_SUSPICIOUS and not is_staff(uid):
                cur.execute("INSERT OR IGNORE INTO banned_users (user_id) VALUES (?)", (uid,))
            conn.commit()
        try:
            action_note = (
                "🚫 تم حظره تلقائيًا"
                if (REF_AUTO_BAN_SUSPICIOUS and not is_staff(uid))
                else "⚠️ تم رفض احتساب المكافأة"
            )
            bot.send_message(
                ADMIN_ID,
                f"🚨 *رفض إحالة وهمية*\n"
                f"👤 المحيل ID: `{inviter_id}`\n"
                f"🕵️ المحال ID: `{uid}`\n"
                f"📌 السبب: {reason_text}\n"
                f"{action_note}",
                parse_mode="Markdown",
            )
        except Exception:
            pass
        return
    with db_lock:
        cur.execute(
            "INSERT OR IGNORE INTO referrals (inviter_id, invited_id, reward, created_at) VALUES (?, ?, ?, ?)",
            (inviter_id, uid, REFERRAL_REWARD, now),
        )
        if cur.rowcount == 0:
            cur.execute("UPDATE users SET ref_rewarded = 1 WHERE user_id = ?", (uid,))
            conn.commit()
            return
        cur.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (REFERRAL_REWARD, inviter_id))
        cur.execute("UPDATE users SET ref_rewarded = 1 WHERE user_id = ?", (uid,))
        conn.commit()
    try:
        bot.send_message(
            inviter_id,
            f"🎉 انضم مستخدم جديد عبر رابط إحالتك (`{uid}`) وتمت إضافة *{REFERRAL_REWARD:.4f}$* إلى رصيدك.",
            parse_mode="Markdown",
        )
    except Exception:
        pass


def get_referral_stats(uid):
    with db_lock:
        cur.execute("SELECT COUNT(*), COALESCE(SUM(reward), 0) FROM referrals WHERE inviter_id = ?", (uid,))
        row = cur.fetchone()
        cur.execute("SELECT COUNT(*) FROM fake_referrals WHERE inviter_id = ?", (uid,))
        fake_cnt = int(cur.fetchone()[0] or 0)
    return int(row[0] or 0), float(row[1] or 0.0), fake_cnt


def is_captcha_verified(uid):
    if is_staff(uid):
        return True
    with db_lock:
        cur.execute("SELECT captcha_ok FROM users WHERE user_id = ?", (uid,))
        row = cur.fetchone()
    return bool(row and row[0] == 1)


def set_captcha_verified(uid, tg_user=None):
    ensure_user(uid, tg_user=tg_user)
    with db_lock:
        cur.execute("UPDATE users SET captcha_ok = 1 WHERE user_id = ?", (uid,))
        conn.commit()
    award_referral_if_eligible(uid, tg_user=tg_user)


def get_balance(uid):
    ensure_user(uid)
    with db_lock:
        cur.execute("SELECT balance FROM users WHERE user_id = ?", (uid,))
        row = cur.fetchone()
    return float(row[0]) if row else 0.0


def get_user_info_text(target_uid):
    with db_lock:
        cur.execute(
            "SELECT full_name, username, balance, captcha_ok, invited_by, created_at FROM users WHERE user_id = ?",
            (target_uid,),
        )
        urow = cur.fetchone()
        banned = cur.execute("SELECT 1 FROM banned_users WHERE user_id = ?", (target_uid,)).fetchone() is not None
        done_cnt = int(cur.execute("SELECT COUNT(*) FROM completions WHERE user_id = ?", (target_uid,)).fetchone()[0] or 0)
        ref_cnt, ref_earned, fake_cnt = get_referral_stats(target_uid)
    if not urow:
        return None
    full_name = (urow[0] or "بدون اسم").strip()
    uname_raw = (urow[1] or "").strip()
    uname = f"@{uname_raw.lstrip('@')}" if uname_raw else "بدون يوزر"
    bal = float(urow[2] or 0.0)
    cap_txt = "✅ مفعّلة" if int(urow[3] or 0) == 1 else "❌ غير مفعّلة"
    inv_by = int(urow[4] or 0)
    created_ts = int(urow[5] or 0)
    created_txt = time.strftime("%Y-%m-%d %H:%M", time.localtime(created_ts)) if created_ts > 0 else "غير مسجل"
    ban_txt = "🚫 محظور" if banned else "✅ نشط"
    return (
        f"🔎 *معلومات المستخدم*\n"
        f"🆔 الـ ID: `{target_uid}`\n"
        f"👤 الاسم: {full_name}\n"
        f"🔗 اليوزر: {uname}\n"
        f"📌 الحالة: {ban_txt}\n"
        f"🍓 الكابتشا: {cap_txt}\n"
        f"💰 الرصيد: *{bal:.4f}$*\n"
        f"✅ المهام المكتملة: *{done_cnt}*\n"
        f"👥 الإحالات المقبولة: *{ref_cnt}* (*{ref_earned:.4f}$*)\n"
        f"🚨 إحالات وهمية: *{fake_cnt}*\n"
        f"🧲 دُعي بواسطة: `{inv_by}`\n"
        f"🗓 تاريخ الانضمام: `{created_txt}`"
    )


def get_force_channels_with_urls():
    with db_lock:
        cur.execute("SELECT channel FROM force_channels ORDER BY rowid ASC")
        chans = [
            r[0] for r in cur.fetchall()
            if "youtube.com" not in r[0].lower() and "youtu.be" not in r[0].lower()
        ]
        if not chans:
            chans = list(DEFAULT_CHANNELS)
        result = []
        for ch in chans:
            cur.execute("SELECT invite_url FROM force_channels_meta WHERE channel = ?", (ch,))
            row = cur.fetchone()
            inv = (row[0] or "").strip() if row else ""
            if not inv:
                if ch.startswith("@"):
                    inv = f"https://t.me/{ch[1:]}"
                elif ch.startswith("https://t.me/") or ch.startswith("http://t.me/"):
                    inv = ch
                else:
                    inv = SUPPORT_URL
            result.append((ch, inv))
    return result


def check_force_sub(uid):
    if is_staff(uid):
        return True, []
    missing = []
    for ch, inv in get_force_channels_with_urls():
        try:
            member = bot.get_chat_member(ch, uid)
            if member.status in ("left", "kicked"):
                missing.append((ch, inv))
        except Exception as exc:
            log(f"[force_sub] failed for {ch} user {uid}: {exc}")
            missing.append((ch, inv))
    return len(missing) == 0, missing


def telegram_channel_label(ch, idx):
    low = str(ch).lower()
    if low == "@work2322":
        return "📢 تليجرام • @work2322"
    if low == "@crypto_earn2027":
        return "📢 تليجرام • @Crypto_earn2027"
    if low == "@alpha24236":
        return "📢 تليجرام • @Alpha24236"
    if str(ch).startswith("-"):
        return f"📢 قناة تليجرام {idx}"
    return f"📢 تليجرام • {ch}"


def force_sub_markup(channels_with_urls):
    kb = types.InlineKeyboardMarkup(row_width=1)
    for idx, (ch, url) in enumerate(channels_with_urls, 1):
        kb.add(types.InlineKeyboardButton(telegram_channel_label(ch, idx), url=url))
    if YOUTUBE_SUB_URL:
        kb.add(types.InlineKeyboardButton("▶️ يوتيوب • @Crypto_bot22", url=YOUTUBE_SUB_URL))
    kb.add(types.InlineKeyboardButton("✅ تحققت من الاشتراك", callback_data="check_sub"))
    return kb


def edit_or_send(chat_id, msg_id, text, reply_markup=None, parse_mode=None):
    if msg_id:
        try:
            bot.edit_message_text(text, chat_id, msg_id, parse_mode=parse_mode, reply_markup=reply_markup)
            return
        except Exception:
            try:
                bot.delete_message(chat_id, msg_id)
            except Exception:
                pass
    bot.send_message(chat_id, text, parse_mode=parse_mode, reply_markup=reply_markup)


def send_captcha(chat_id, uid, edit_msg_id=None):
    target_key, target_label = random.choice(FRUITS)
    options = list(FRUITS)
    random.shuffle(options)
    captcha_challenges[uid] = target_key
    kb = types.InlineKeyboardMarkup(row_width=3)
    buttons = [types.InlineKeyboardButton(label, callback_data=f"cap:{key}") for key, label in options]
    kb.add(*buttons[:3])
    kb.add(*buttons[3:])
    txt = (
        "╔══════════════════╗\n"
        "       🍓 *تحقق الكابتشا* 🍓\n"
        "╚══════════════════╝\n\n"
        f"👉 اضغط على: *{target_label}*"
    )
    edit_or_send(chat_id, edit_msg_id, txt, reply_markup=kb, parse_mode="Markdown")


def guard_user(uid, chat_id, from_callback=False, call_id=None, edit_msg_id=None):
    if is_banned(uid):
        if from_callback and call_id:
            bot.answer_callback_query(call_id, "⛔ تم حظرك من استخدام البوت.", show_alert=True)
        else:
            bot.send_message(chat_id, "⛔ تم حظرك من استخدام البوت.")
        return False
    all_channels = get_force_channels_with_urls()
    ok, missing = check_force_sub(uid)
    if not ok:
        targets = missing if missing else all_channels
        if from_callback and call_id:
            bot.answer_callback_query(call_id, "اشترك في قنوات تيليجرام الإجبارية أولًا.", show_alert=True)
        bot.send_message(
            chat_id,
            "⚠️ يجب الاشتراك في قنوات تيليجرام التالية أولًا (واشترك في يوتيوب أيضًا):",
            reply_markup=force_sub_markup(targets),
        )
        return False
    if not is_captcha_verified(uid):
        if from_callback and call_id:
            bot.answer_callback_query(call_id, "أكمل كابتشا الفاكهة أولًا.")
        send_captcha(chat_id, uid, edit_msg_id=edit_msg_id)
        return False
    return True


def main_inline_menu(uid):
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("🤖 مهام البوتات", callback_data="menu:cat:bots"),
        types.InlineKeyboardButton("🌐 مهام المواقع", callback_data="menu:cat:sites"),
    )
    kb.add(
        types.InlineKeyboardButton("🎮 مهام التطبيقات والألعاب", callback_data="menu:cat:apps"),
        types.InlineKeyboardButton("💰 رصيدي", callback_data="menu:balance"),
    )
    kb.add(
        types.InlineKeyboardButton("👥 الإحالة", callback_data="menu:referral"),
        types.InlineKeyboardButton("💳 سحب الأرباح", callback_data="menu:withdraw"),
    )
    kb.add(
        types.InlineKeyboardButton("⭐ بيع نجوم", callback_data="menu:stars"),
        types.InlineKeyboardButton("📣 الإعلان", url=ADS_URL),
    )
    kb.add(types.InlineKeyboardButton("🆘 الدعم", url=SUPPORT_URL))
    if is_staff(uid):
        kb.add(types.InlineKeyboardButton("🛠 لوحة الأدمن", callback_data="menu:admin"))
    return kb


def admin_inline_menu(uid):
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("➕ إضافة رصيد", callback_data="adm:add_bal"),
        types.InlineKeyboardButton("➖ خصم رصيد", callback_data="adm:sub_bal"),
    )
    kb.add(
        types.InlineKeyboardButton("🔎 معلومات مستخدم", callback_data="adm:user_info"),
        types.InlineKeyboardButton("📣 إذاعة للكل", callback_data="adm:broadcast"),
    )
    kb.add(
        types.InlineKeyboardButton("🚫 حظر", callback_data="adm:ban_user"),
        types.InlineKeyboardButton("♻️ إلغاء حظر", callback_data="adm:unban_user"),
    )
    kb.add(
        types.InlineKeyboardButton("➕ إضافة قناة", callback_data="adm:add_ch"),
        types.InlineKeyboardButton("🗑 حذف قناة", callback_data="adm:del_ch"),
    )
    kb.add(
        types.InlineKeyboardButton("📋 القنوات", callback_data="adm:show_ch"),
        types.InlineKeyboardButton("➕ إضافة مهمة", callback_data="adm:add_task"),
    )
    kb.add(
        types.InlineKeyboardButton("❌ حذف مهمة", callback_data="adm:del_task"),
        types.InlineKeyboardButton("📊 إحصائيات", callback_data="adm:stats"),
    )
    kb.add(
        types.InlineKeyboardButton("⭐ طلبات النجوم", callback_data="adm:star_orders"),
        types.InlineKeyboardButton("💳 طلبات السحب", callback_data="adm:wd_orders"),
    )
    if is_super_admin(uid):
        kb.add(types.InlineKeyboardButton("👮 إضافة مشرف", callback_data="adm:add_mod"))
    kb.add(types.InlineKeyboardButton("⬅️ القائمة الرئيسية", callback_data="menu:home"))
    return kb


def send_home(chat_id, uid, edit_msg_id=None, send_photo=False):
    bal = get_balance(uid)
    with db_lock:
        cur.execute("SELECT full_name FROM users WHERE user_id = ?", (uid,))
        r = cur.fetchone()
    first_name = (r[0] or "صديقي").split()[0] if r and r[0] else "صديقي"
    txt = (
        f"╔════════════════════════╗\n"
        f"   ✨ *{BOT_NAME}* ✨\n"
        f"╚════════════════════════╝\n\n"
        f"🌟 *أهلاً بكم في بوت خدمات Task Bot* 🌟\n\n"
        f"👋 مرحباً *{first_name}*!\n\n"
        f"💰 رصيدك: *{bal:.4f}$*\n\n"
        f"اختر من القائمة 👇"
    )
    markup = main_inline_menu(uid)
    if send_photo and WELCOME_PHOTO_URL:
        try:
            if edit_msg_id:
                try:
                    bot.delete_message(chat_id, edit_msg_id)
                except Exception:
                    pass
            bot.send_photo(chat_id, WELCOME_PHOTO_URL, caption=txt, parse_mode="Markdown", reply_markup=markup)
            return
        except Exception as exc:
            log(f"[welcome_photo] failed: {exc}")
    edit_or_send(chat_id, edit_msg_id, txt, reply_markup=markup, parse_mode="Markdown")


def finalize_task_rejection(sub_id, reviewer_id, reason=""):
    with db_lock:
        cur.execute("SELECT user_id, task_id, status FROM submissions WHERE id = ?", (sub_id,))
        row = cur.fetchone()
        if not row:
            return False, "الطلب غير موجود."
        target_uid, tid, status = row
        if status != "pending":
            return False, "تمت مراجعة هذا الطلب مسبقًا."
        trow = cur.execute("SELECT title FROM tasks WHERE id = ?", (tid,)).fetchone()
        title = trow[0] if trow else f"#{tid}"
        cur.execute("UPDATE submissions SET status = 'rejected' WHERE id = ?", (sub_id,))
        conn.commit()
    clean_reason = (reason or "").strip()
    reason_line = f"\n📝 السبب: {clean_reason}" if clean_reason else "\n📝 السبب: لم يتم تحديد سبب"
    try:
        bot.send_message(
            reviewer_id,
            f"❌ تم رفض إثبات المهمة *#{sub_id}* ({title}){reason_line}",
            parse_mode="Markdown",
        )
    except Exception:
        pass
    try:
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🔄 إعادة المحاولة", callback_data="menu:home"))
        bot.send_message(
            target_uid,
            f"❌ تم رفض سكرين شوت المهمة *{title}*.{reason_line}\n\nيمكنك المحاولة مرة أخرى.",
            parse_mode="Markdown",
            reply_markup=kb,
        )
    except Exception:
        pass
    return True, "تم الرفض."


def run_broadcast(admin_uid, chat_id, payload_type, text="", photo_id=""):
    with db_lock:
        cur.execute("SELECT user_id FROM users")
        user_ids = [int(r[0]) for r in cur.fetchall()]
        cur.execute("SELECT user_id FROM banned_users")
        banned = {int(r[0]) for r in cur.fetchall()}
    targets = [u for u in dict.fromkeys(user_ids) if u not in banned]
    sent = 0
    failed = 0
    for uid in targets:
        try:
            if payload_type == "photo":
                bot.send_photo(uid, photo_id, caption=text or None)
            else:
                bot.send_message(uid, text)
            sent += 1
        except Exception:
            failed += 1
        time.sleep(0.05)
    try:
        bot.send_message(
            chat_id,
            f"📣 انتهى إرسال الرسالة للمستخدمين.\n✅ وصلت إلى: *{sent}*\n❌ فشل الإرسال إلى: *{failed}*",
            parse_mode="Markdown",
            reply_markup=admin_inline_menu(admin_uid),
        )
    except Exception:
        pass


@bot.message_handler(commands=["start"])
def start(msg):
    uid = msg.from_user.id
    if is_banned(uid):
        bot.send_message(msg.chat.id, "⛔ *أنت محظور من استخدام هذا البوت*", parse_mode="Markdown")
        return
    parts = (msg.text or "").split(maxsplit=1)
    referrer_id = 0
    if len(parts) > 1:
        raw_ref = parts[1].strip()
        if raw_ref.startswith("ref_"):
            raw_ref = raw_ref[4:]
        if raw_ref.isdigit():
            referrer_id = int(raw_ref)
    ensure_user(uid, notify_new=True, referrer_id=referrer_id, tg_user=msg.from_user)
    all_channels = get_force_channels_with_urls()
    ok, missing = check_force_sub(uid)
    if not ok:
        targets = missing if missing else all_channels
        bot.send_message(
            msg.chat.id,
            f"╔══════════════════════════╗\n     🌟 *أهلاً وسهلاً* 🌟\n╚══════════════════════════╝\n\n"
            f"🎉 وصلت إلى *{BOT_NAME}*\n\n"
            f"⚠️ اشترك في القنوات التالية أولًا:",
            parse_mode="Markdown",
            reply_markup=force_sub_markup(targets),
        )
        return
    if not is_captcha_verified(uid):
        send_captcha(msg.chat.id, uid)
        return
    award_referral_if_eligible(uid, tg_user=msg.from_user)
    send_home(msg.chat.id, uid, send_photo=True)


@bot.callback_query_handler(func=lambda c: c.data == "check_sub")
def cb_check_sub(call):
    uid = call.from_user.id
    if is_banned(uid):
        bot.answer_callback_query(call.id, "⛔ تم حظرك من استخدام البوت.", show_alert=True)
        return
    ensure_user(uid, notify_new=True, tg_user=call.from_user)
    ok, missing = check_force_sub(uid)
    if not ok:
        bot.answer_callback_query(call.id, "❌ لم تكمل الاشتراك في جميع القنوات بعد!", show_alert=True)
        return
    bot.answer_callback_query(call.id, "✅ تم التحقق من الاشتراك!")
    if not is_captcha_verified(uid):
        send_captcha(call.message.chat.id, uid, edit_msg_id=call.message.message_id)
        return
    award_referral_if_eligible(uid, tg_user=call.from_user)
    send_home(call.message.chat.id, uid, edit_msg_id=call.message.message_id, send_photo=True)


@bot.callback_query_handler(func=lambda c: c.data.startswith("cap:"))
def cb_captcha(call):
    uid = call.from_user.id
    if is_banned(uid):
        bot.answer_callback_query(call.id, "محظور.", show_alert=True)
        return
    picked = call.data.split(":", 1)[1]
    expected = captcha_challenges.get(uid)
    if expected and picked == expected:
        captcha_challenges.pop(uid, None)
        set_captcha_verified(uid, tg_user=call.from_user)
        bot.answer_callback_query(call.id, "تم اجتياز الكابتشا!")
        send_home(call.message.chat.id, uid, edit_msg_id=call.message.message_id, send_photo=True)
    else:
        bot.answer_callback_query(call.id, "اختيار خاطئ، جرّب فاكهة أخرى.", show_alert=True)
        send_captcha(call.message.chat.id, uid, edit_msg_id=call.message.message_id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("menu:"))
def cb_menu(call):
    uid = call.from_user.id
    if not guard_user(uid, call.message.chat.id, from_callback=True, call_id=call.id, edit_msg_id=call.message.message_id):
        return
    raw = call.data.split(":", 1)[1]
    parts = raw.split(":")
    section = parts[0]
    sub = parts[1] if len(parts) > 1 else None
    bot.answer_callback_query(call.id)
    if section == "home":
        user_state.pop(uid, None)
        send_home(call.message.chat.id, uid, edit_msg_id=call.message.message_id)
    elif section == "balance":
        bal = get_balance(uid)
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="menu:home"))
        edit_or_send(
            call.message.chat.id, call.message.message_id,
            f"💰 رصيدك: *{bal:.4f}$*", reply_markup=kb, parse_mode="Markdown",
        )
    elif section == "referral":
        if not BOT_USERNAME:
            refresh_bot_username()
        ref_link = f"https://t.me/{BOT_USERNAME}?start=ref_{uid}" if BOT_USERNAME else f"/start ref_{uid}"
        ref_count, ref_earned, fake_cnt = get_referral_stats(uid)
        kb = types.InlineKeyboardMarkup(row_width=1)
        if BOT_USERNAME:
            share_text = f"🎁 انضم إلى {BOT_NAME} واربح من المهام!\n{ref_link}"
            share_url = (
                "https://t.me/share/url?url="
                + ref_link.replace("?", "%3F").replace("=", "%3D").replace("&", "%26")
                + "&text=" + share_text.replace(" ", "%20").replace("\n", "%0A").replace("!", "%21")
            )
            kb.add(types.InlineKeyboardButton("📤 مشاركة رابط الإحالة", url=share_url))
        kb.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="menu:home"))
        edit_or_send(
            call.message.chat.id, call.message.message_id,
            f"👥 *نظام الإحالة*\n\n"
            f"💵 مكافأة كل إحالة: *{REFERRAL_REWARD:.4f}$*\n"
            f"👤 إحالاتك المقبولة: *{ref_count}*\n"
            f"🚫 إحالات مرفوضة: *{fake_cnt}*\n"
            f"💰 أرباح الإحالات: *{ref_earned:.4f}$*\n\n"
            f"🔗 رابطك الخاص:\n`{ref_link}`",
            reply_markup=kb, parse_mode="Markdown",
        )
    elif section == "cat" and sub in ("bots", "sites", "apps"):
        cat_map = {"bots": "🤖 مهام البوتات", "sites": "🌐 مهام المواقع", "apps": "🎮 مهام التطبيقات والألعاب"}
        with db_lock:
            cur.execute("SELECT id, title, reward FROM tasks WHERE active = 1 AND category = ? ORDER BY id DESC", (sub,))
            rows = cur.fetchall()
            done_set = {r[0] for r in cur.execute("SELECT task_id FROM completions WHERE user_id = ?", (uid,)).fetchall()}
            pending_set = {r[0] for r in cur.execute("SELECT task_id FROM submissions WHERE user_id = ? AND status = 'pending'", (uid,)).fetchall()}
        kb = types.InlineKeyboardMarkup(row_width=1)
        if not rows:
            kb.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="menu:home"))
            edit_or_send(
                call.message.chat.id, call.message.message_id,
                f"📭 *{cat_map[sub]}*\n\nلا توجد مهام متاحة في هذا القسم حاليًا.",
                reply_markup=kb, parse_mode="Markdown",
            )
            return
        for tid, title, reward in rows:
            if tid in done_set:
                label = f"✅ {title} ({reward:.2f}$)"
                cb = "noop_done"
            elif tid in pending_set:
                label = f"⏳ {title} (قيد المراجعة)"
                cb = "noop_pending"
            else:
                label = f"🎯 {title} (+{reward:.2f}$)"
                cb = f"task:{tid}"
            kb.add(types.InlineKeyboardButton(label, callback_data=cb))
        kb.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="menu:home"))
        edit_or_send(
            call.message.chat.id, call.message.message_id,
            f"📋 *{cat_map[sub]}*\n\nاختر مهمة لعرض التفاصيل وإرسال الإثبات:",
            reply_markup=kb, parse_mode="Markdown",
        )
    elif section == "withdraw":
        bal = get_balance(uid)
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton("🟡 Binance", callback_data="wdm:binance"),
            types.InlineKeyboardButton("👛 C Wallet", callback_data="wdm:cwallet"),
        )
        kb.add(
            types.InlineKeyboardButton("💧 FaucetPay", callback_data="wdm:faucetpay"),
            types.InlineKeyboardButton("💎 Tonkeeper", callback_data="wdm:tonkeeper"),
        )
        kb.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="menu:home"))
        edit_or_send(
            call.message.chat.id, call.message.message_id,
            f"💳 *اختر طريقة السحب*\n💰 رصيدك: *{bal:.4f}$*\n📌 الحد الأدنى للسحب: *{MIN_WITHDRAW:.2f}$*",
            reply_markup=kb, parse_mode="Markdown",
        )
    elif section == "stars":
        kb = types.InlineKeyboardMarkup(row_width=2)
        btns = []
        for qty, price in STAR_PACKAGES:
            btns.append(types.InlineKeyboardButton(f"⭐ {qty} نجمة — {price:.2f}$", callback_data=f"star:{qty}"))
        for i in range(0, len(btns), 2):
            kb.add(*btns[i:i+2])
        kb.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="menu:home"))
        packages_text = "\n".join([f"⭐ {q} نجمة — *{p:.2f}$*" for q, p in STAR_PACKAGES])
        edit_or_send(
            call.message.chat.id, call.message.message_id,
            f"⭐ *بيع النجوم*\n\nاختر الباقة التي تريد بيعها:\n\n{packages_text}\n\n💡 بعد اختيار الباقة سيظهر لك حساب الدعم لإكمال الطلب.",
            reply_markup=kb, parse_mode="Markdown",
        )
    elif section == "admin" and is_staff(uid):
        user_state.pop(uid, None)
        edit_or_send(
            call.message.chat.id, call.message.message_id,
            "🛠 *لوحة الأدمن*", reply_markup=admin_inline_menu(uid), parse_mode="Markdown",
        )


@bot.callback_query_handler(func=lambda c: c.data in ("noop_done", "noop_pending"))
def cb_noop(call):
    if call.data == "noop_done":
        bot.answer_callback_query(call.id, "تم احتساب هذه المهمة لك من قبل.", show_alert=True)
    else:
        bot.answer_callback_query(call.id, "الطلب قيد مراجعة الأدمن.", show_alert=True)


@bot.callback_query_handler(func=lambda c: c.data.startswith("task:"))
def cb_open_task(call):
    uid = call.from_user.id
    if not guard_user(uid, call.message.chat.id, from_callback=True, call_id=call.id, edit_msg_id=call.message.message_id):
        return
    tid = int(call.data.split(":", 1)[1])
    with db_lock:
        cur.execute(
            "SELECT title, description, url, verification, reward, media_type, media_file_id "
            "FROM tasks WHERE id = ? AND active = 1", (tid,),
        )
        row = cur.fetchone()
        done = cur.execute("SELECT 1 FROM completions WHERE user_id = ? AND task_id = ?", (uid, tid)).fetchone() is not None
    if not row:
        bot.answer_callback_query(call.id, "المهمة غير متاحة.", show_alert=True)
        return
    if done:
        bot.answer_callback_query(call.id, "تم احتساب هذه المهمة من قبل.", show_alert=True)
        return
    title, desc, url, verif, reward, media_type, media_file_id = row
    user_state[uid] = {"step": "await_proof", "task_id": tid}
    bot.answer_callback_query(call.id)
    kb = types.InlineKeyboardMarkup(row_width=1)
    if url:
        kb.add(types.InlineKeyboardButton("🔗 فتح الرابط / تحميل البرنامج", url=url))
    kb.add(types.InlineKeyboardButton("⬅️ رجوع للمهام", callback_data="menu:home"))
    txt = (
        f"🎯 *{title}*\n"
        f"💵 المكافأة: *{reward:.2f}$*\n"
        + (f"📝 الوصف: {desc}\n" if desc else "")
        + (f"✅ المطلوب للتحقق: {verif}\n" if verif else "")
        + "\n📸 نفّذ المهمة ثم أرسل *سكرين شوت* هنا لإرساله للأدمن للمراجعة."
    )
    if media_type and media_file_id:
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        try:
            if media_type == "photo":
                bot.send_photo(call.message.chat.id, media_file_id, caption=txt, parse_mode="Markdown", reply_markup=kb)
                return
            if media_type == "video":
                bot.send_video(call.message.chat.id, media_file_id, caption=txt, parse_mode="Markdown", reply_markup=kb)
                return
        except Exception as exc:
            log(f"[task_media] failed: {exc}")
    edit_or_send(call.message.chat.id, call.message.message_id, txt, reply_markup=kb, parse_mode="Markdown")


@bot.callback_query_handler(func=lambda c: c.data.startswith("rej_skip:") and is_staff(c.from_user.id))
def cb_reject_skip(call):
    sub_id = int(call.data.split(":", 1)[1])
    user_state.pop(call.from_user.id, None)
    ok, msg_txt = finalize_task_rejection(sub_id, call.from_user.id, reason="")
    bot.answer_callback_query(call.id, msg_txt, show_alert=not ok)
    try:
        bot.edit_message_caption(f"❌ تم رفض الطلب #{sub_id} (بدون سبب)", call.message.chat.id, call.message.message_id)
    except Exception:
        pass


@bot.callback_query_handler(func=lambda c: c.data.startswith("rev:") and is_staff(c.from_user.id))
def cb_review_submission(call):
    parts = call.data.split(":")
    action = parts[1]
    sub_id = int(parts[2])
    with db_lock:
        cur.execute("SELECT user_id, task_id, proof_photo_id, status FROM submissions WHERE id = ?", (sub_id,))
        row = cur.fetchone()
        if not row:
            bot.answer_callback_query(call.id, "الطلب غير موجود.", show_alert=True)
            return
        target_uid, tid, proof_photo_id, status = row
        if status != "pending":
            bot.answer_callback_query(call.id, "تمت مراجعة هذا الطلب مسبقًا.", show_alert=True)
            return
        trow = cur.execute("SELECT title, reward FROM tasks WHERE id = ?", (tid,)).fetchone()
        title = trow[0] if trow else f"#{tid}"
        reward = float(trow[1]) if trow else 0.0
        if action == "approve":
            cur.execute("UPDATE submissions SET status = 'approved' WHERE id = ?", (sub_id,))
            cur.execute("INSERT OR IGNORE INTO completions (user_id, task_id) VALUES (?, ?)", (target_uid, tid))
            cur.execute("INSERT OR IGNORE INTO users (user_id, balance, captcha_ok) VALUES (?, 0, 0)", (target_uid,))
            cur.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (reward, target_uid))
            conn.commit()
    if action == "approve":
        new_bal = get_balance(target_uid)
        bot.answer_callback_query(call.id, "تمت الموافقة وإضافة الرصيد.")
        notify_proofs_channel(target_uid, title, reward, proof_photo_id=proof_photo_id or "")
        try:
            bot.edit_message_caption(
                f"✅ تمت الموافقة على المهمة: *{title}* (+{reward:.2f}$)\n👤 المستخدم: `{target_uid}`",
                call.message.chat.id, call.message.message_id, parse_mode="Markdown",
            )
        except Exception:
            pass
        try:
            bot.send_message(
                target_uid,
                f"🎉 *مبروك! تم قبول مهمتك*\n\n"
                f"🎯 المهمة: *{title}*\n"
                f"💵 المكافأة: *+{reward:.2f}$*\n"
                f"💰 رصيدك الجديد: *{new_bal:.4f}$*\n\n"
                f"استمر في التنفيذ واربح أكثر 🚀",
                parse_mode="Markdown",
            )
        except Exception:
            pass
    else:
        user_state[call.from_user.id] = {
            "step": "adm_reject_reason", "sub_id": sub_id,
            "review_chat_id": call.message.chat.id, "review_msg_id": call.message.message_id,
        }
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("⏭ تخطي بدون سبب", callback_data=f"rej_skip:{sub_id}"))
        bot.answer_callback_query(call.id, "اكتب سبب الرفض أو اضغط تخطي.")
        bot.send_message(
            call.message.chat.id,
            f"✍️ اكتب سبب رفض الطلب *#{sub_id}* الآن، أو اضغط *تخطي*:",
            parse_mode="Markdown", reply_markup=kb,
        )


@bot.callback_query_handler(func=lambda c: c.data.startswith("wdm:"))
def cb_withdraw_method(call):
    uid = call.from_user.id
    if not guard_user(uid, call.message.chat.id, from_callback=True, call_id=call.id, edit_msg_id=call.message.message_id):
        return
    method = call.data.split(":", 1)[1]
    if method not in METHOD_LABELS:
        bot.answer_callback_query(call.id, "طريقة غير مدعومة.", show_alert=True)
        return
    bal = get_balance(uid)
    if bal < MIN_WITHDRAW:
        bot.answer_callback_query(call.id, f"الحد الأدنى للسحب {MIN_WITHDRAW:.2f}$", show_alert=True)
        return
    user_state[uid] = {"step": "wd_wallet", "method": method}
    bot.answer_callback_query(call.id)
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("⬅️ إلغاء", callback_data="menu:withdraw"))
    edit_or_send(
        call.message.chat.id, call.message.message_id,
        f"💳 طريقة السحب: *{METHOD_LABELS[method]}*\n💰 رصيدك: *{bal:.4f}$*\n\nأرسل عنوان المحفظة أو البريد/ID الخاص بك:",
        reply_markup=kb, parse_mode="Markdown",
    )


@bot.callback_query_handler(func=lambda c: c.data.startswith("wdview:") and is_staff(c.from_user.id))
def cb_wd_view(call):
    wid = int(call.data.split(":", 1)[1])
    with db_lock:
        cur.execute("SELECT user_id, amount, method, status FROM withdrawals WHERE id = ?", (wid,))
        row = cur.fetchone()
    if not row:
        bot.answer_callback_query(call.id, "الطلب غير موجود.", show_alert=True)
        return
    target_uid, amount, method_info, status = row
    amount = float(amount)
    status_map = {"pending": "⏳ قيد المراجعة", "approved": "✅ موافق عليه", "rejected": "❌ مرفوض"}
    kb = types.InlineKeyboardMarkup(row_width=1)
    if status == "pending":
        kb.add(
            types.InlineKeyboardButton("✅ موافقة", callback_data=f"wdrev:approve:{wid}"),
            types.InlineKeyboardButton("❌ رفض", callback_data=f"wdrev:reject:{wid}"),
        )
    kb.add(types.InlineKeyboardButton("⬅️ رجوع للطلبات", callback_data="adm:wd_orders"))
    bot.answer_callback_query(call.id)
    edit_or_send(
        call.message.chat.id, call.message.message_id,
        f"💳 *تفاصيل طلب السحب #{wid}*\n\n"
        f"👤 المستخدم: `{target_uid}`\n"
        f"💵 المبلغ: *{amount:.4f}$*\n"
        f"📌 الطريقة: {method_info}\n"
        f"📊 الحالة: {status_map.get(status, status)}",
        reply_markup=kb, parse_mode="Markdown",
    )


@bot.callback_query_handler(func=lambda c: c.data.startswith("wdrev:") and is_staff(c.from_user.id))
def cb_review_withdrawal(call):
    parts = call.data.split(":")
    action = parts[1]
    wid = int(parts[2])
    with db_lock:
        cur.execute("SELECT user_id, amount, method, status FROM withdrawals WHERE id = ?", (wid,))
        row = cur.fetchone()
        if not row:
            bot.answer_callback_query(call.id, "طلب السحب غير موجود.", show_alert=True)
            return
        target_uid, amount, method_info, status = row
        amount = float(amount)
        if status != "pending":
            bot.answer_callback_query(call.id, "تمت مراجعة هذا الطلب مسبقًا.", show_alert=True)
            return
        if action == "approve":
            cur.execute("UPDATE withdrawals SET status = 'approved' WHERE id = ?", (wid,))
            conn.commit()
        else:
            cur.execute("UPDATE withdrawals SET status = 'rejected' WHERE id = ?", (wid,))
            cur.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, target_uid))
            conn.commit()
    if action == "approve":
        bot.answer_callback_query(call.id, "تم تأكيد السحب.")
        try:
            bot.edit_message_text(
                f"✅ تمت الموافقة على طلب السحب #{wid}\n👤 `{target_uid}`\n💵 *{amount:.4f}$*",
                call.message.chat.id, call.message.message_id, parse_mode="Markdown",
            )
        except Exception:
            pass
        try:
            bot.send_message(
                target_uid,
                f"✅ *تمت الموافقة على سحبك*\n\n🧾 الطلب: *#{wid}*\n💵 المبلغ: *{amount:.4f}$*\n📌 الطريقة: {method_info}\n\nسيصلك المبلغ قريبًا 🚀",
                parse_mode="Markdown",
            )
        except Exception:
            pass
    else:
        bot.answer_callback_query(call.id, "تم رفض السحب وإرجاع الرصيد.")
        try:
            bot.edit_message_text(
                f"❌ تم رفض طلب السحب #{wid} وإرجاع الرصيد\n👤 `{target_uid}`\n💵 *{amount:.4f}$*",
                call.message.chat.id, call.message.message_id, parse_mode="Markdown",
            )
        except Exception:
            pass
        try:
            bot.send_message(
                target_uid,
                f"❌ تم رفض طلب سحبك *#{wid}* وتم إرجاع *{amount:.4f}$* إلى رصيدك.",
                parse_mode="Markdown",
            )
        except Exception:
            pass


@bot.callback_query_handler(func=lambda c: c.data.startswith("adm:") and is_staff(c.from_user.id))
def cb_admin(call):
    uid = call.from_user.id
    action = call.data.split(":", 1)[1]
    bot.answer_callback_query(call.id)
    kb_back = types.InlineKeyboardMarkup()
    kb_back.add(types.InlineKeyboardButton("⬅️ رجوع للأدمن", callback_data="menu:admin"))
    if action == "add_bal":
        user_state[uid] = {"step": "adm_add_bal"}
        edit_or_send(call.message.chat.id, call.message.message_id, "أرسل: `USER_ID AMOUNT`", reply_markup=kb_back, parse_mode="Markdown")
    elif action == "sub_bal":
        user_state[uid] = {"step": "adm_sub_bal"}
        edit_or_send(call.message.chat.id, call.message.message_id, "أرسل: `USER_ID AMOUNT`", reply_markup=kb_back, parse_mode="Markdown")
    elif action == "user_info":
        user_state[uid] = {"step": "adm_user_info"}
        edit_or_send(call.message.chat.id, call.message.message_id, "أرسل `USER_ID` أو `@username` لعرض معلومات المستخدم:", reply_markup=kb_back, parse_mode="Markdown")
    elif action == "broadcast":
        user_state[uid] = {"step": "adm_broadcast"}
        edit_or_send(call.message.chat.id, call.message.message_id, "أرسل نص الإذاعة أو صورة مع كابتشن:", reply_markup=kb_back)
    elif action == "ban_user":
        user_state[uid] = {"step": "adm_ban"}
        edit_or_send(call.message.chat.id, call.message.message_id, "أرسل `USER_ID` لحظر المستخدم:", reply_markup=kb_back, parse_mode="Markdown")
    elif action == "unban_user":
        user_state[uid] = {"step": "adm_unban"}
        edit_or_send(call.message.chat.id, call.message.message_id, "أرسل `USER_ID` لإلغاء حظر المستخدم:", reply_markup=kb_back, parse_mode="Markdown")
    elif action == "add_ch":
        user_state[uid] = {"step": "adm_add_ch"}
        edit_or_send(call.message.chat.id, call.message.message_id, "أرسل `@channel` أو رابط قناة تيليجرام:", reply_markup=kb_back, parse_mode="Markdown")
    elif action == "del_ch":
        user_state[uid] = {"step": "adm_del_ch"}
        edit_or_send(call.message.chat.id, call.message.message_id, "أرسل `@channel` لحذفه:", reply_markup=kb_back, parse_mode="Markdown")
    elif action == "show_ch":
        chans = get_force_channels_with_urls()
        lines = "\n".join([f"• `{ch}` — {inv}" for ch, inv in chans]) or "لا توجد قنوات."
        edit_or_send(call.message.chat.id, call.message.message_id, f"📋 *قنوات الاشتراك الإجباري:*\n{lines}", reply_markup=kb_back, parse_mode="Markdown")
    elif action == "add_task":
        user_state[uid] = {"step": "adm_task_title"}
        edit_or_send(call.message.chat.id, call.message.message_id, "أرسل عنوان المهمة الجديدة:", reply_markup=kb_back)
    elif action == "del_task":
        with db_lock:
            cur.execute("SELECT id, title, reward FROM tasks WHERE active = 1 ORDER BY id DESC")
            rows = cur.fetchall()
        if not rows:
            edit_or_send(call.message.chat.id, call.message.message_id, "لا توجد مهام نشطة.", reply_markup=kb_back)
            return
        kb = types.InlineKeyboardMarkup(row_width=1)
        for tid, title, reward in rows:
            kb.add(types.InlineKeyboardButton(f"❌ #{tid} {title} ({reward:.2f}$)", callback_data=f"deltask:{tid}"))
        kb.add(types.InlineKeyboardButton("⬅️ رجوع للأدمن", callback_data="menu:admin"))
        edit_or_send(call.message.chat.id, call.message.message_id, "اختر المهمة لحذفها:", reply_markup=kb)
    elif action == "add_mod" and is_super_admin(uid):
        user_state[uid] = {"step": "adm_add_mod"}
        edit_or_send(call.message.chat.id, call.message.message_id, "أرسل `USER_ID` لإضافته كمشرف:", reply_markup=kb_back, parse_mode="Markdown")
    elif action == "stats":
        with db_lock:
            total_users = int(cur.execute("SELECT COUNT(*) FROM users").fetchone()[0] or 0)
            captcha_users = int(cur.execute("SELECT COUNT(*) FROM users WHERE captcha_ok = 1").fetchone()[0] or 0)
            banned_users = int(cur.execute("SELECT COUNT(*) FROM banned_users").fetchone()[0] or 0)
            total_balance = float(cur.execute("SELECT COALESCE(SUM(balance), 0) FROM users").fetchone()[0] or 0.0)
            total_tasks = int(cur.execute("SELECT COUNT(*) FROM tasks WHERE active = 1").fetchone()[0] or 0)
            total_completions = int(cur.execute("SELECT COUNT(*) FROM completions").fetchone()[0] or 0)
            pending_subs = int(cur.execute("SELECT COUNT(*) FROM submissions WHERE status = 'pending'").fetchone()[0] or 0)
            pending_wds = int(cur.execute("SELECT COUNT(*) FROM withdrawals WHERE status = 'pending'").fetchone()[0] or 0)
            total_refs = int(cur.execute("SELECT COUNT(*) FROM referrals").fetchone()[0] or 0)
            fake_refs = int(cur.execute("SELECT COUNT(*) FROM fake_referrals").fetchone()[0] or 0)
            now = int(time.time())
            new_today = int(cur.execute("SELECT COUNT(*) FROM users WHERE created_at >= ?", (now - 86400,)).fetchone()[0] or 0)
        txt = (
            f"📊 *إحصائيات البوت*\n"
            f"━━━━━━━━━━━━━━━━━━\n\n"
            f"👥 *المستخدمون:*\n"
            f"• الإجمالي: *{total_users}*\n"
            f"• اجتازوا الكابتشا: *{captcha_users}*\n"
            f"• المحظورون: *{banned_users}*\n"
            f"• انضموا اليوم: *{new_today}*\n\n"
            f"💰 *الأرصدة:*\n• إجمالي أرصدة المستخدمين: *{total_balance:.4f}$*\n\n"
            f"🎯 *المهام:*\n"
            f"• المهام النشطة: *{total_tasks}*\n"
            f"• إجمالي الإنجازات: *{total_completions}*\n"
            f"• إثباتات قيد المراجعة: *{pending_subs}*\n\n"
            f"💳 *السحب:*\n• طلبات قيد المراجعة: *{pending_wds}*\n\n"
            f"👥 *الإحالات:*\n"
            f"• إحالات مقبولة: *{total_refs}*\n"
            f"• إحالات وهمية مرفوضة: *{fake_refs}*\n"
        )
        edit_or_send(call.message.chat.id, call.message.message_id, txt, reply_markup=kb_back, parse_mode="Markdown")
    elif action == "star_orders":
        with db_lock:
            cur.execute("SELECT id, user_id, package, price, status FROM star_orders ORDER BY id DESC LIMIT 30")
            rows = cur.fetchall()
        if not rows:
            edit_or_send(call.message.chat.id, call.message.message_id, "📭 لا توجد طلبات نجوم.", reply_markup=kb_back, parse_mode="Markdown")
            return
        status_map = {"pending": "⏳ قيد المراجعة", "approved": "✅ تم التأكيد", "rejected": "❌ مرفوض"}
        lines = []
        for oid, tuid, pkg, price, st in rows:
            lines.append(f"#{oid} — `{tuid}` — {pkg}⭐ — {price:.2f}$ — {status_map.get(st, st)}")
        edit_or_send(
            call.message.chat.id, call.message.message_id,
            "⭐ *آخر 30 طلب نجوم:*\n\n" + "\n".join(lines),
            reply_markup=kb_back, parse_mode="Markdown",
        )
    elif action == "wd_orders":
        with db_lock:
            cur.execute(
                "SELECT id, user_id, amount, method, status FROM withdrawals "
                "WHERE status = 'pending' ORDER BY id DESC LIMIT 30"
            )
            rows = cur.fetchall()
        if not rows:
            edit_or_send(
                call.message.chat.id, call.message.message_id,
                "📭 لا توجد طلبات سحب قيد المراجعة.",
                reply_markup=kb_back, parse_mode="Markdown",
            )
            return
        kb = types.InlineKeyboardMarkup(row_width=1)
        for wid, tuid, amount, method_info, st in rows:
            kb.add(types.InlineKeyboardButton(
                f"💳 #{wid} — {amount:.4f}$ — {tuid}",
                callback_data=f"wdview:{wid}"
            ))
        kb.add(types.InlineKeyboardButton("⬅️ رجوع للأدمن", callback_data="menu:admin"))
        edit_or_send(
            call.message.chat.id, call.message.message_id,
            f"💳 *طلبات السحب قيد المراجعة ({len(rows)})*\n\nاختر طلبًا لعرض تفاصيله:",
            reply_markup=kb, parse_mode="Markdown",
        )


@bot.callback_query_handler(func=lambda c: c.data.startswith("deltask:") and is_staff(c.from_user.id))
def cb_del_task(call):
    tid = int(call.data.split(":", 1)[1])
    with db_lock:
        cur.execute("SELECT title FROM tasks WHERE id = ?", (tid,))
        row = cur.fetchone()
        if not row:
            bot.answer_callback_query(call.id, "المهمة غير موجودة.", show_alert=True)
            return
        title = row[0]
        cur.execute("UPDATE tasks SET active = 0 WHERE id = ?", (tid,))
        conn.commit()
    bot.answer_callback_query(call.id, "تم حذف المهمة.")
    try:
        bot.edit_message_text(
            f"🗑 تم حذف المهمة *#{tid}* ({title}).",
            call.message.chat.id, call.message.message_id,
            parse_mode="Markdown",
            reply_markup=admin_inline_menu(call.from_user.id),
        )
    except Exception:
        pass


@bot.callback_query_handler(func=lambda c: c.data.startswith("star:"))
def cb_star_package(call):
    uid = call.from_user.id
    if not guard_user(uid, call.message.chat.id, from_callback=True, call_id=call.id, edit_msg_id=call.message.message_id):
        return
    try:
        pkg = int(call.data.split(":", 1)[1])
    except ValueError:
        bot.answer_callback_query(call.id, "باقة غير صحيحة.", show_alert=True)
        return
    if pkg not in STAR_PRICES:
        bot.answer_callback_query(call.id, "باقة غير مدعومة.", show_alert=True)
        return
    price = STAR_PRICES[pkg]
    ensure_user(uid, tg_user=call.from_user)
    with db_lock:
        cur.execute(
            "INSERT INTO star_orders (user_id, package, price, status) VALUES (?, ?, ?, 'pending')",
            (uid, pkg, price),
        )
        order_id = cur.lastrowid
        conn.commit()
    bot.answer_callback_query(call.id, "تم تسجيل الطلب.")
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(types.InlineKeyboardButton("🆘 تواصل مع الدعم", url=SUPPORT_URL))
    kb.add(types.InlineKeyboardButton("⬅️ رجوع", callback_data="menu:home"))
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass
    bot.send_message(
        call.message.chat.id,
        f"✅ *تم تسجيل طلبك بنجاح!*\n\n"
        f"🧾 رقم الطلب: *#{order_id}*\n"
        f"⭐ الباقة: *{pkg} نجمة*\n"
        f"💵 السعر: *{price:.2f}$*\n\n"
        f"📌 *الخطوة التالية:*\n"
        f"تواصل مع الدعم لإكمال إرسال النجوم:\n"
        f"🆘 {SUPPORT_URL}\n\n"
        f"سيتم إشعارك هنا عند تأكيد الطلب ✅",
        parse_mode="Markdown",
        reply_markup=kb,
    )
    kb_adm = types.InlineKeyboardMarkup(row_width=1)
    kb_adm.add(types.InlineKeyboardButton("✅ تأكيد الطلب", callback_data=f"starok:{order_id}"))
    kb_adm.add(types.InlineKeyboardButton("❌ رفض الطلب", callback_data=f"starno:{order_id}"))
    with db_lock:
        cur.execute("SELECT full_name, username FROM users WHERE user_id = ?", (uid,))
        urow = cur.fetchone()
    full_name = (urow[0] if urow and urow[0] else "بدون اسم").strip()
    uname_raw = (urow[1] if urow and urow[1] else "").strip()
    uname = f"@{uname_raw.lstrip('@')}" if uname_raw else "بدون يوزر"
    try:
        bot.send_message(
            ADMIN_ID,
            f"⭐ *طلب بيع نجوم جديد*\n\n"
            f"🧾 رقم الطلب: *#{order_id}*\n"
            f"👤 الاسم: {full_name}\n"
            f"🔗 اليوزر: {uname}\n"
            f"🆔 المعرّف: `{uid}`\n"
            f"⭐ الباقة: *{pkg} نجمة*\n"
            f"💵 السعر: *{price:.2f}$*",
            parse_mode="Markdown",
            reply_markup=kb_adm,
        )
    except Exception as exc:
        log(f"[star] admin notify failed: {exc}")


@bot.callback_query_handler(func=lambda c: c.data.startswith("starok:") or c.data.startswith("starno:"))
def cb_star_review(call):
    if not is_staff(call.from_user.id):
        bot.answer_callback_query(call.id, "غير مصرح لك.", show_alert=True)
        return
    action, order_id_raw = call.data.split(":", 1)
    try:
        order_id = int(order_id_raw)
    except ValueError:
        bot.answer_callback_query(call.id, "رقم طلب غير صالح.", show_alert=True)
        return
    with db_lock:
        cur.execute("SELECT user_id, package, status FROM star_orders WHERE id = ?", (order_id,))
        row = cur.fetchone()
        if not row:
            bot.answer_callback_query(call.id, "الطلب غير موجود.", show_alert=True)
            return
        target_uid, pkg, status = row
        if status != "pending":
            bot.answer_callback_query(call.id, "تمت مراجعة هذا الطلب مسبقًا.", show_alert=True)
            return
        new_status = "approved" if action == "starok" else "rejected"
        cur.execute("UPDATE star_orders SET status = ? WHERE id = ?", (new_status, order_id))
        conn.commit()
    if action == "starok":
        bot.answer_callback_query(call.id, "تم تأكيد الطلب.")
        try:
            bot.edit_message_text(
                f"✅ *تم تأكيد الطلب #{order_id}*\n👤 المستخدم: `{target_uid}`\n⭐ الباقة: *{pkg} نجمة*",
                call.message.chat.id, call.message.message_id, parse_mode="Markdown",
            )
        except Exception:
            pass
        try:
            bot.send_message(
                target_uid,
                f"🎉 *تم تأكيد طلب بيع النجوم!*\n\n"
                f"🧾 رقم الطلب: *#{order_id}*\n"
                f"⭐ الباقة: *{pkg} نجمة*\n\n"
                f"شكرًا لثقتك بنا 💛",
                parse_mode="Markdown",
            )
        except Exception:
            pass
    else:
        bot.answer_callback_query(call.id, "تم رفض الطلب.")
        try:
            bot.edit_message_text(
                f"❌ *تم رفض الطلب #{order_id}*\n👤 المستخدم: `{target_uid}`\n⭐ الباقة: *{pkg} نجمة*",
                call.message.chat.id, call.message.message_id, parse_mode="Markdown",
            )
        except Exception:
            pass
        try:
            bot.send_message(
                target_uid,
                f"❌ *تم رفض طلب بيع النجوم*\n\n🧾 رقم الطلب: *#{order_id}*\n⭐ الباقة: *{pkg} نجمة*\n\n🆘 {SUPPORT_URL}",
                parse_mode="Markdown",
            )
        except Exception:
            pass


@bot.message_handler(content_types=["photo"])
def handle_proof_photo(msg):
    uid = msg.from_user.id
    state = user_state.get(uid, {})
    if state.get("step") != "await_proof":
        return
    tid = state.get("task_id")
    if not tid:
        return
    photo_id = msg.photo[-1].file_id
    with db_lock:
        cur.execute(
            "INSERT INTO submissions (user_id, task_id, proof_photo_id, status) VALUES (?, ?, ?, 'pending')",
            (uid, tid, photo_id),
        )
        sub_id = cur.lastrowid
        conn.commit()
    user_state.pop(uid, None)
    bot.send_message(msg.chat.id, f"✅ تم إرسال إثبات المهمة *#{sub_id}* للأدمن للمراجعة.", parse_mode="Markdown")
    kb = types.InlineKeyboardMarkup()
    kb.add(
        types.InlineKeyboardButton("✅ موافقة", callback_data=f"rev:approve:{sub_id}"),
        types.InlineKeyboardButton("❌ رفض", callback_data=f"rev:reject:{sub_id}"),
    )
    try:
        bot.send_photo(ADMIN_ID, photo_id, caption=f"📸 إثبات مهمة جديدة #{sub_id}\n👤 المستخدم: `{uid}`\n🎯 المهمة: `{tid}`", parse_mode="Markdown", reply_markup=kb)
    except Exception:
        pass


@bot.message_handler(func=lambda m: m.from_user.id in user_state)
def handle_states(msg):
    uid = msg.from_user.id
    state = user_state.get(uid, {})
    step = state.get("step")
    if not step:
        return
    if step == "wd_wallet":
        wallet = (msg.text or "").strip()
        if not wallet:
            bot.send_message(msg.chat.id, "أرسل عنوان المحفظة أو البريد/ID الخاص بك:")
            return
        method = state.get("method", "binance")
        bal = get_balance(uid)
        if bal < MIN_WITHDRAW:
            bot.send_message(msg.chat.id, f"رصيدك أقل من الحد الأدنى ({MIN_WITHDRAW:.2f}$).")
            user_state.pop(uid, None)
            return
        with db_lock:
            cur.execute("UPDATE users SET balance = balance - ? WHERE user_id = ?", (bal, uid))
            cur.execute(
                "INSERT INTO withdrawals (user_id, amount, method, status) VALUES (?, ?, ?, 'pending')",
                (uid, bal, f"{METHOD_LABELS.get(method, method)} | {wallet}"),
            )
            wid = cur.lastrowid
            conn.commit()
        user_state.pop(uid, None)
        bot.send_message(msg.chat.id, f"✅ تم إرسال طلب السحب #{wid} بقيمة *{bal:.4f}$* للمراجعة.", parse_mode="Markdown")
        kb = types.InlineKeyboardMarkup()
        kb.add(
            types.InlineKeyboardButton("✅ موافقة", callback_data=f"wdrev:approve:{wid}"),
            types.InlineKeyboardButton("❌ رفض", callback_data=f"wdrev:reject:{wid}"),
        )
        try:
            bot.send_message(ADMIN_ID, f"💳 طلب سحب جديد #{wid}\n👤 `{uid}`\n💵 *{bal:.4f}$*\n📌 {METHOD_LABELS.get(method, method)} | {wallet}", parse_mode="Markdown", reply_markup=kb)
        except Exception:
            pass
    elif step == "adm_add_bal":
        parts = (msg.text or "").split()
        if len(parts) != 2:
            bot.send_message(msg.chat.id, "أرسل: `USER_ID AMOUNT`", parse_mode="Markdown")
            return
        try:
            target, amt = int(parts[0]), float(parts[1])
            with db_lock:
                cur.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amt, target))
                conn.commit()
            bot.send_message(msg.chat.id, f"✅ تم إضافة {amt:.4f}$ إلى `{target}`.", parse_mode="Markdown")
        except Exception:
            bot.send_message(msg.chat.id, "⚠️ صيغة غير صحيحة.")
        user_state.pop(uid, None)
    elif step == "adm_sub_bal":
        parts = (msg.text or "").split()
        if len(parts) != 2:
            bot.send_message(msg.chat.id, "أرسل: `USER_ID AMOUNT`", parse_mode="Markdown")
            return
        try:
            target, amt = int(parts[0]), float(parts[1])
            with db_lock:
                cur.execute("UPDATE users SET balance = MAX(balance - ?, 0) WHERE user_id = ?", (amt, target))
                conn.commit()
            bot.send_message(msg.chat.id, f"✅ تم خصم {amt:.4f}$ من `{target}`.", parse_mode="Markdown")
        except Exception:
            bot.send_message(msg.chat.id, "⚠️ صيغة غير صحيحة.")
        user_state.pop(uid, None)
    elif step == "adm_user_info":
        raw = (msg.text or "").strip()
        target = None
        if raw.isdigit():
            target = int(raw)
        else:
            with db_lock:
                cur.execute("SELECT user_id FROM users WHERE username = ?", (raw.lstrip("@"),))
                r = cur.fetchone()
                target = int(r[0]) if r else None
        if not target:
            bot.send_message(msg.chat.id, "لم أجد المستخدم.")
            user_state.pop(uid, None)
            return
        txt = get_user_info_text(target)
        bot.send_message(msg.chat.id, txt or "لا توجد بيانات.", parse_mode="Markdown")
        user_state.pop(uid, None)
    elif step == "adm_ban":
        raw = (msg.text or "").strip()
        if raw.isdigit():
            with db_lock:
                cur.execute("INSERT OR IGNORE INTO banned_users (user_id) VALUES (?)", (int(raw),))
                conn.commit()
            bot.send_message(msg.chat.id, f"🚫 تم حظر `{raw}`.", parse_mode="Markdown")
            try:
                bot.send_message(int(raw), "⛔ تم حظرك من استخدام البوت.", parse_mode="Markdown")
            except Exception:
                pass
        user_state.pop(uid, None)
    elif step == "adm_unban":
        raw = (msg.text or "").strip()
        if raw.isdigit():
            with db_lock:
                cur.execute("DELETE FROM banned_users WHERE user_id = ?", (int(raw),))
                conn.commit()
            bot.send_message(msg.chat.id, f"✅ تم إلغاء حظر `{raw}`.", parse_mode="Markdown")
        user_state.pop(uid, None)
    elif step == "adm_add_ch":
        raw = (msg.text or "").strip()
        ch, inv = parse_channel_input(raw)
        if not ch:
            bot.send_message(msg.chat.id, "أرسل @channel أو رابط قناة.")
            return
        try:
            bot.get_chat(ch)
        except Exception as exc:
            bot.send_message(msg.chat.id, f"⚠️ لا أستطيع الوصول للقناة `{ch}`.\nتأكد أن البوت Admin فيها.\n{exc}", parse_mode="Markdown")
            return
        with db_lock:
            cur.execute("INSERT OR IGNORE INTO force_channels (channel) VALUES (?)", (ch,))
            if inv:
                cur.execute("INSERT INTO force_channels_meta (channel, invite_url) VALUES (?, ?) ON CONFLICT(channel) DO UPDATE SET invite_url = excluded.invite_url", (ch, inv))
            conn.commit()
        bot.send_message(msg.chat.id, f"✅ تم إضافة `{ch}`.", parse_mode="Markdown")
        user_state.pop(uid, None)
    elif step == "adm_del_ch":
        raw = (msg.text or "").strip()
        ch, _ = parse_channel_input(raw)
        with db_lock:
            cur.execute("DELETE FROM force_channels WHERE channel = ?", (ch,))
            cur.execute("DELETE FROM force_channels_meta WHERE channel = ?", (ch,))
            conn.commit()
        bot.send_message(msg.chat.id, f"🗑 تم حذف `{ch}`.", parse_mode="Markdown")
        user_state.pop(uid, None)
    elif step == "adm_reject_reason":
        reason = (msg.text or "").strip()
        sub_id = state.get("sub_id")
        ok, txt = finalize_task_rejection(sub_id, uid, reason=reason)
        bot.send_message(msg.chat.id, txt)
        user_state.pop(uid, None)
    elif step == "adm_add_mod" and is_super_admin(uid):
        raw = (msg.text or "").strip()
        if raw.isdigit():
            with db_lock:
                cur.execute("INSERT OR IGNORE INTO moderators (user_id) VALUES (?)", (int(raw),))
                conn.commit()
            bot.send_message(msg.chat.id, f"👮 تم إضافة `{raw}` كمشرف.", parse_mode="Markdown")
        user_state.pop(uid, None)
    elif step == "adm_broadcast":
        if msg.photo:
            pid = msg.photo[-1].file_id
            cap = (msg.caption or "").strip()
            run_broadcast(uid, msg.chat.id, "photo", text=cap, photo_id=pid)
        elif (msg.text or "").strip():
            run_broadcast(uid, msg.chat.id, "text", text=(msg.text or "").strip())
        user_state.pop(uid, None)
    elif step == "adm_task_title":
        user_state[uid]["task_title"] = (msg.text or "").strip()
        user_state[uid]["step"] = "adm_task_desc"
        bot.send_message(msg.chat.id, "أرسل وصف المهمة (أو اكتب `-` لتجاهله):")
    elif step == "adm_task_desc":
        desc = (msg.text or "").strip()
        user_state[uid]["task_desc"] = "" if desc == "-" else desc
        user_state[uid]["step"] = "adm_task_url"
        bot.send_message(msg.chat.id, "أرسل رابط المهمة (أو اكتب `-` لتجاهله):")
    elif step == "adm_task_url":
        url_raw = (msg.text or "").strip()
        url = "" if url_raw == "-" else normalize_url(url_raw)
        user_state[uid]["task_url"] = url
        user_state[uid]["step"] = "adm_task_verif"
        bot.send_message(msg.chat.id, "أرسل المطلوب للتحقق (أو اكتب `-` لتجاهله):")
    elif step == "adm_task_verif":
        verif_raw = (msg.text or "").strip()
        verif = "" if verif_raw == "-" else verif_raw
        user_state[uid]["task_verif"] = verif
        user_state[uid]["step"] = "adm_task_media"
        bot.send_message(msg.chat.id, "أرسل صورة/فيديو للمهمة (أو اكتب `-` لتجاهل الوسائط):")
    elif step == "adm_task_media":
        if msg.photo:
            user_state[uid]["media_type"] = "photo"
            user_state[uid]["media_file_id"] = msg.photo[-1].file_id
        elif msg.video:
            user_state[uid]["media_type"] = "video"
            user_state[uid]["media_file_id"] = msg.video.file_id
        else:
            user_state[uid]["media_type"] = ""
            user_state[uid]["media_file_id"] = ""
        user_state[uid]["step"] = "adm_task_reward"
        bot.send_message(msg.chat.id, "أرسل مكافأة المهمة بالأرقام (مثال: 0.01):")
    elif step == "adm_task_reward":
        raw = (msg.text or "").strip()
        try:
            reward = float(raw)
        except ValueError:
            bot.send_message(msg.chat.id, "⚠️ أرسل رقماً صحيحاً للمكافأة.")
            return
        user_state[uid]["task_reward"] = reward
        user_state[uid]["step"] = "adm_task_category"
        kb = types.InlineKeyboardMarkup(row_width=1)
        kb.add(types.InlineKeyboardButton("🤖 مهام البوتات", callback_data="newtask_cat:bots"))
        kb.add(types.InlineKeyboardButton("🌐 مهام المواقع", callback_data="newtask_cat:sites"))
        kb.add(types.InlineKeyboardButton("🎮 مهام التطبيقات والألعاب", callback_data="newtask_cat:apps"))
        bot.send_message(
            msg.chat.id,
            f"✅ المكافأة: *{reward:.2f}$*\n\n📂 اختر تصنيف المهمة:",
            parse_mode="Markdown",
            reply_markup=kb,
        )


@bot.callback_query_handler(func=lambda c: c.data.startswith("newtask_cat:") and is_staff(c.from_user.id))
def cb_newtask_cat(call):
    cat = call.data.split(":", 1)[1]
    if cat not in ("bots", "sites", "apps"):
        bot.answer_callback_query(call.id, "تصنيف غير صحيح.", show_alert=True)
        return
    uid = call.from_user.id
    state = user_state.get(uid, {})
    if state.get("step") != "adm_task_category":
        bot.answer_callback_query(call.id, "انتهت العملية.", show_alert=True)
        return
    title = state.get("task_title", "")
    desc = state.get("task_desc", "")
    url = state.get("task_url", "")
    verif = state.get("task_verif", "")
    media_type = state.get("media_type", "")
    media_file_id = state.get("media_file_id", "")
    reward = state.get("task_reward", 0.0)
    with db_lock:
        cur.execute(
            "INSERT INTO tasks (title, description, url, verification, media_type, media_file_id, reward, active, category) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)",
            (title, desc, url, verif, media_type, media_file_id, reward, cat),
        )
        conn.commit()
    user_state.pop(uid, None)
    cat_map = {"bots": "🤖 مهام البوتات", "sites": "🌐 مهام المواقع", "apps": "🎮 مهام التطبيقات والألعاب"}
    bot.answer_callback_query(call.id, "تم حفظ المهمة.")
    try:
        bot.edit_message_text(
            f"✅ تم إضافة المهمة *{title}*\n"
            f"📂 التصنيف: *{cat_map[cat]}*\n"
            f"💵 المكافأة: *{reward:.2f}$*\n\n"
            f"تم نشرها للمستخدمين.",
            call.message.chat.id, call.message.message_id,
            parse_mode="Markdown",
            reply_markup=admin_inline_menu(uid),
        )
    except Exception:
        pass
    notify_new_task_users(title, reward, media_type=media_type, media_file_id=media_file_id, category=cat)


if __name__ == "__main__":
    refresh_bot_username()
    bot.infinity_polling(timeout=30, long_polling_timeout=30)
