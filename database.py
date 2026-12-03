import aiosqlite
from config import DB_PATH

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

CREATE_SETTINGS_TABLE = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
"""

CREATE_ORDERS_TABLE = """
CREATE TABLE IF NOT EXISTS orders (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id            INTEGER NOT NULL,
    username           TEXT,
    full_name          TEXT,
    num_emails         INTEGER NOT NULL DEFAULT 1,
    price              INTEGER NOT NULL,
    emails             TEXT NOT NULL DEFAULT '',
    payment_method     TEXT,
    screenshot_file_id TEXT,
    status             TEXT NOT NULL DEFAULT 'pending',
    service_link       TEXT,
    prompt             TEXT,
    created_at         DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at         DATETIME DEFAULT CURRENT_TIMESTAMP
)
"""

# Tracks every user: whether they used their one free generation,
# and their current subscription status.
CREATE_USERS_TABLE = """
CREATE TABLE IF NOT EXISTS users (
    user_id       INTEGER PRIMARY KEY,
    username      TEXT,
    full_name     TEXT,
    free_used     INTEGER NOT NULL DEFAULT 0,   -- 0 = not used, 1 = used
    sub_status    TEXT    NOT NULL DEFAULT 'none',
                                                -- none | pending | active
    created_at    DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME DEFAULT CURRENT_TIMESTAMP
)
"""

# Stores the 3 preset prompt slots with their demo video URLs.
# slot: 1, 2, or 3
CREATE_TRIAL_VIDEOS_TABLE = """
CREATE TABLE IF NOT EXISTS trial_videos (
    slot         INTEGER PRIMARY KEY,   -- 1 | 2 | 3
    prompt_label TEXT    NOT NULL,      -- short display title
    prompt_text  TEXT    NOT NULL,      -- the full prompt shown to users
    video_url    TEXT    NOT NULL DEFAULT ''  -- demo video link
)
"""

# Default preset prompts inserted once on first run
DEFAULT_PRESETS = [
    (1, "🌅 የፀሐይ መጥለቅ", "A stunning golden sunset over the African savanna with silhouettes of acacia trees, cinematic 4K drone shot, warm orange and purple tones"),
    (2, "🏙️ የወደፊቱ ከተማ", "A futuristic city skyline at night with neon lights reflecting on rain-soaked streets, cyberpunk aesthetic, ultra-detailed 4K"),
    (3, "🌊 የባህር ማዕበል", "Powerful ocean waves crashing against rocky cliffs at sunrise, slow-motion cinematic footage, crystal clear water, 4K resolution"),
]

# ---------------------------------------------------------------------------
# Initialise
# ---------------------------------------------------------------------------

async def init_db() -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(CREATE_SETTINGS_TABLE)
        await db.execute(CREATE_ORDERS_TABLE)
        await db.execute(CREATE_USERS_TABLE)
        await db.execute(CREATE_TRIAL_VIDEOS_TABLE)
        # Non-destructive migrations: add columns if they don't exist yet
        for col, definition in [
            ("prompt",     "TEXT"),
            ("num_emails", "INTEGER NOT NULL DEFAULT 1"),
        ]:
            try:
                await db.execute(f"ALTER TABLE orders ADD COLUMN {col} {definition}")
            except Exception:
                pass   # column already exists
        # Insert default presets if the table is empty
        async with db.execute("SELECT COUNT(*) FROM trial_videos") as cursor:
            count = (await cursor.fetchone())[0]
        if count == 0:
            await db.executemany(
                "INSERT INTO trial_videos (slot, prompt_label, prompt_text) VALUES (?, ?, ?)",
                DEFAULT_PRESETS,
            )
        await db.commit()


# ---------------------------------------------------------------------------
# Settings (key-value)
# ---------------------------------------------------------------------------

async def set_setting(key: str, value: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await db.commit()


async def get_setting(key: str) -> str | None:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else None


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------

async def get_or_create_user(
    user_id: int,
    username: str | None,
    full_name: str,
) -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM users WHERE user_id = ?", (user_id,)
        ) as cursor:
            row = await cursor.fetchone()

        if row:
            return dict(row)

        await db.execute(
            "INSERT INTO users (user_id, username, full_name) VALUES (?, ?, ?)",
            (user_id, username, full_name),
        )
        await db.commit()

        async with db.execute(
            "SELECT * FROM users WHERE user_id = ?", (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row)


async def get_user(user_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM users WHERE user_id = ?", (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None


async def mark_free_used(user_id: int) -> None:
    """Record that the user has consumed their one free generation."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET free_used = 1, updated_at = CURRENT_TIMESTAMP "
            "WHERE user_id = ?",
            (user_id,),
        )
        await db.commit()


async def set_user_sub_status(user_id: int, status: str) -> None:
    """Set subscription status: none | pending | active."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET sub_status = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE user_id = ?",
            (status, user_id),
        )
        await db.commit()


async def get_user_status(user_id: int) -> str:
    """
    Returns the status string the Mini App front-end understands:
      free     — has not used free try yet
      pending  — payment submitted, awaiting admin approval
      paid     — active subscription
    """
    user = await get_user(user_id)
    if not user:
        return "free"
    if user["sub_status"] == "active":
        return "paid"
    if user["sub_status"] == "pending":
        return "pending"
    if user["free_used"] == 0:
        return "free"
    return "payment_required"


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------

async def create_order(
    user_id: int,
    username: str | None,
    full_name: str,
    num_emails: int = 1,
    price: int = 0,
    emails: list[str] | None = None,
    prompt: str | None = None,
) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            INSERT INTO orders
                (user_id, username, full_name, num_emails, price, emails, prompt)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                username,
                full_name,
                num_emails,
                price,
                ",".join(emails) if emails else "",
                prompt or "",
            ),
        )
        await db.commit()
        return cursor.lastrowid  # type: ignore[return-value]


async def update_payment(
    order_id: int,
    payment_method: str,
    screenshot_file_id: str,
) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            UPDATE orders
            SET payment_method = ?, screenshot_file_id = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (payment_method, screenshot_file_id, order_id),
        )
        await db.commit()


async def get_order(order_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM orders WHERE id = ?", (order_id,)
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None


async def get_pending_orders() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM orders WHERE status = 'pending' ORDER BY created_at"
        ) as cursor:
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]


async def verify_order(order_id: int, service_link: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            UPDATE orders
            SET status = 'verified', service_link = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (service_link, order_id),
        )
        await db.commit()


async def reject_order(order_id: int) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            UPDATE orders
            SET status = 'rejected', updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (order_id,),
        )
        await db.commit()


async def get_user_orders(user_id: int) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM orders WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ) as cursor:
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Trial Videos (preset prompts)
# ---------------------------------------------------------------------------

async def get_all_presets() -> list[dict]:
    """Return all 3 preset prompt cards ordered by slot."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT slot, prompt_label, prompt_text, video_url FROM trial_videos ORDER BY slot"
        ) as cursor:
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]


async def get_preset_by_slot(slot: int) -> dict | None:
    """Retrieve a single preset by slot number (1-3)."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM trial_videos WHERE slot = ?", (slot,)
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None


async def set_preset_video_url(slot: int, video_url: str) -> None:
    """Update the video_url for a preset slot."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE trial_videos SET video_url = ? WHERE slot = ?",
            (video_url, slot),
        )
        await db.commit()


async def set_preset_prompt(slot: int, label: str, text: str) -> None:
    """Update the prompt label and text for a preset slot."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE trial_videos SET prompt_label = ?, prompt_text = ? WHERE slot = ?",
            (label, text, slot),
        )
        await db.commit()
