from flask import Flask, request, jsonify
from flask_cors import CORS
import sqlite3
import os
import json
from datetime import datetime, timedelta

app = Flask(__name__)


# ---- Excel downloads: a value Excel cannot hold (a list, a control character copied from
# another program into an item / party name...) is written as plain text instead of
# making the whole download fail ----
try:
    import datetime as _dt_x
    from openpyxl.worksheet.worksheet import Worksheet as _XlWorksheet
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE as _XL_BAD
    _xl_orig_append = _XlWorksheet.append

    def _xl_clean(v):
        if v is None or isinstance(v, (bool, int, float, _dt_x.date, _dt_x.datetime, _dt_x.time)):
            if isinstance(v, float) and v != v:  # NaN
                return None
            return v
        if isinstance(v, (list, tuple, set)):
            v = ', '.join(str(x) for x in v)
        elif isinstance(v, dict):
            v = ', '.join(f'{k}: {x}' for k, x in v.items())
        v = _XL_BAD.sub('', str(v))
        return v[:32000]

    def _xl_safe_append(self, iterable):
        if isinstance(iterable, dict):
            return _xl_orig_append(self, {k: _xl_clean(v) for k, v in iterable.items()})
        return _xl_orig_append(self, [_xl_clean(v) for v in iterable])

    _XlWorksheet.append = _xl_safe_append
except Exception:  # openpyxl not installed: the downloads say so themselves
    pass


@app.errorhandler(Exception)
def _json_server_error(e):
    """Any unexpected error comes back as a readable message (the app shows it) instead of
    an HTML error page; normal HTTP errors (404, 405...) are left as they are."""
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    import traceback
    traceback.print_exc()
    msg = f'Server error: {type(e).__name__}: {e}'
    return jsonify({'success': False, 'error': msg, 'message': msg}), 500
CORS(app)

db_path = 'mydata.db'

def init_db():
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    def _ensure_integer_id(table_name: str, schema_sql: str):
        """Fix `id` type to INTEGER by recreating table and rewriting ids into unique integer sequence."""
        print(f"🛠️ [id-fix] Checking table: {table_name}")
        try:
            cursor.execute(f"PRAGMA table_info({table_name})")

            cols = cursor.fetchall()
            id_cols = [c for c in cols if c[1] == 'id']
            if not id_cols:
                return

            id_decl = (id_cols[0][2] or '').upper()

            # 1) Rename old table -> tmp
            tmp = f"{table_name}__old_varchar_id"
            cursor.execute(f"SELECT COUNT(*) FROM {table_name}")
            before_rows = cursor.fetchone()[0]
            print(f"🛠️ [id-fix] {table_name}: before_rows={before_rows}")

            cursor.execute(f"ALTER TABLE {table_name} RENAME TO {tmp}")
            cursor.execute(schema_sql)


            # 2) Copy all columns except id, then insert with fresh sequential ids.
            cursor.execute(f"PRAGMA table_info({table_name})")
            new_cols = [r[1] for r in cursor.fetchall()]
            cursor.execute(f"PRAGMA table_info({tmp})")
            old_cols = [r[1] for r in cursor.fetchall()]
            if not old_cols:
                return

            common_cols = [c for c in new_cols if c in old_cols]
            if 'id' not in common_cols:
                return

            insert_cols = [c for c in common_cols if c != 'id']
            col_list = ','.join(insert_cols)

            # ROW_NUMBER() gives 1..N unique ids.
            # SQLite supports window functions on modern versions.
            # We preserve order by old rowid.
            if col_list:
                select_cols = ','.join([c for c in insert_cols])
                cursor.execute(
                    f"""
                    INSERT INTO {table_name} (id, {col_list})
                    SELECT
                        ROW_NUMBER() OVER (ORDER BY {tmp}.rowid) AS id,
                        {select_cols}
                    FROM {tmp}
                    """
                )
            else:
                cursor.execute(
                    f"""
                    INSERT INTO {table_name} (id)
                    SELECT ROW_NUMBER() OVER (ORDER BY {tmp}.rowid) AS id
                    FROM {tmp}
                    """
                )

            cursor.execute(f"DROP TABLE {tmp}")
        except sqlite3.OperationalError:
            # If anything goes wrong, skip (safer for production).
            pass


    # SO Dispatch Migration - Safe if columns exist

    _ensure_integer_id(
        'purchase_vendors',
        """CREATE TABLE IF NOT EXISTS purchase_vendors (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)""",
    )
    _ensure_integer_id(
        'b_grade_clients',
        """CREATE TABLE IF NOT EXISTS b_grade_clients (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)""",
    )
    _ensure_integer_id(
        'product_managers',
        """CREATE TABLE IF NOT EXISTS product_managers (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)""",
    )
    _ensure_integer_id(
        'items',
        """CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)""",
    )
    _ensure_integer_id(
        'vendors',
        """CREATE TABLE IF NOT EXISTS vendors (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, location TEXT, km REAL)""",
    )
    _ensure_integer_id(
        'packaging_vendors',
        """CREATE TABLE IF NOT EXISTS packaging_vendors (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)""",
    )

    # Create all tables as per _createAllTables

    cursor.execute('''CREATE TABLE IF NOT EXISTS product_managers (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)''')

    cursor.execute('''CREATE TABLE IF NOT EXISTS generated_sos (id INTEGER PRIMARY KEY AUTOINCREMENT, client_name TEXT, so_number TEXT, date_of_dispatch TEXT)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS so_items (id INTEGER PRIMARY KEY AUTOINCREMENT, so_id INTEGER, item_name TEXT, quantity_kg REAL, quantity_pcs REAL, dispatched_qty_kg REAL DEFAULT 0, dispatched_qty_pcs REAL DEFAULT 0, dispatch_status TEXT DEFAULT 'pending', FOREIGN KEY (so_id) REFERENCES generated_sos (id) ON DELETE CASCADE)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS generated_pos (id INTEGER PRIMARY KEY AUTOINCREMENT, product_manager TEXT, item_name TEXT, po_number TEXT, qty_ordered REAL, rate REAL, unit TEXT, vendor_name TEXT, vendor_id TEXT, advanced_payment TEXT, advanced_payment_date TEXT, expected_date TEXT, quality_specifications TEXT, note TEXT)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS lmd_data (id INTEGER PRIMARY KEY AUTOINCREMENT, client_name TEXT, po_number TEXT, vehicle_number TEXT, driver_name TEXT, client_location TEXT, vehicle_type TEXT, booking_person TEXT, km REAL, price_per_km REAL, extra_expenses REAL, reason TEXT, total_amount REAL, payment_status TEXT, mode_of_payment TEXT, amount_paid REAL, amount_due REAL, date TEXT, time TEXT, ctrl_date TEXT)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS fmd_data (id INTEGER PRIMARY KEY AUTOINCREMENT, vendor_name TEXT, vendor_location TEXT, vehicle_number TEXT, driver_name TEXT, po_number TEXT, items TEXT, vehicle_type TEXT, booking_person TEXT, gate_number TEXT, km REAL, price_per_km REAL, extra_expenses REAL, reason TEXT, total_amount REAL, payment_status TEXT, mode_of_payment TEXT, amount_paid REAL, amount_due REAL, date TEXT, time TEXT, ctrl_date TEXT)''')
    

    cursor.execute("""CREATE TABLE IF NOT EXISTS admin_report (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, item TEXT, stock_today REAL DEFAULT 0, stock_next_day REAL DEFAULT 0, purchase_received REAL DEFAULT 0, rejection_received REAL DEFAULT 0, vendor_rejection REAL DEFAULT 0, sales REAL DEFAULT 0, dump_sale REAL DEFAULT 0, mandi_resale REAL DEFAULT 0, b_grade_sales REAL DEFAULT 0, total_quantity REAL DEFAULT 0, total_sales REAL DEFAULT 0,check_stock REAL DEFAULT 0)""")
    # Migration: Add ctrl_date column to existing tables if not present
    try:
        cursor.execute("SELECT ctrl_date FROM lmd_data LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE lmd_data ADD COLUMN ctrl_date TEXT")
    
    try:
        cursor.execute("SELECT ctrl_date FROM fmd_data LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE fmd_data ADD COLUMN ctrl_date TEXT")

    # Migration: add gate_number column to fmd_data if missing
    try:
        cursor.execute("SELECT gate_number FROM fmd_data LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE fmd_data ADD COLUMN gate_number TEXT")

    try:
        cursor.execute("SELECT gate_number FROM lmd_data LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE lmd_data ADD COLUMN gate_number TEXT")

    try:
        cursor.execute("ALTER TABLE so_items ADD COLUMN dispatched_qty_kg REAL DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute("ALTER TABLE so_items ADD COLUMN dispatched_qty_pcs REAL DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute("ALTER TABLE so_items ADD COLUMN dispatch_status TEXT DEFAULT 'pending'")
    except sqlite3.OperationalError:
        pass


    try:
        cursor.execute("ALTER TABLE generated_pos ADD COLUMN date TEXT")
    except sqlite3.OperationalError:
        pass

    try:
        cursor.execute("ALTER TABLE generated_pos ADD COLUMN time TEXT")
    except sqlite3.OperationalError:
        pass

    # NEW: migration - ensure generated_pos has payment/vendor columns
    try:
        cursor.execute("SELECT vendor_id FROM generated_pos LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE generated_pos ADD COLUMN vendor_id TEXT")

    try:
        cursor.execute("SELECT advanced_payment FROM generated_pos LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE generated_pos ADD COLUMN advanced_payment TEXT")

    try:
        cursor.execute("SELECT advanced_payment_date FROM generated_pos LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE generated_pos ADD COLUMN advanced_payment_date TEXT")


    
    # cursor.execute("UPDATE so_items SET dispatch_status = 'pending' WHERE dispatch_status IS NULL")
    try:
        cursor.execute("UPDATE so_items SET dispatch_status = 'pending' WHERE dispatch_status IS NULL")
    except sqlite3.OperationalError:
        pass
    
# Add UNIQUE constraint for concurrent PO fix (safe if exists)
    try:
        cursor.execute('''CREATE TABLE IF NOT EXISTS generated_pos (id INTEGER PRIMARY KEY AUTOINCREMENT, product_manager TEXT, item_name TEXT, po_number TEXT UNIQUE, qty_ordered REAL, rate REAL, unit TEXT, vendor_name TEXT, expected_date TEXT, quality_specifications TEXT, note TEXT)''')
    except sqlite3.OperationalError:
        pass

        
    
    # NEW: Section Groups Table for Password Management
    cursor.execute('''CREATE TABLE IF NOT EXISTS section_groups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        group_name TEXT UNIQUE NOT NULL, 
        password_hash TEXT NOT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )''')
    
    # NEW: Insert initial 4 groups with '1008' password (hashed simply for demo)
    initial_groups = [
        ('po_so', '1008'), 
        ('inventory', '1008'),
        ('lmd_fmd', '1008'),
        ('admin', '1008')
    ]
    for group_name, pwd in initial_groups:
        # Simple hash (use bcrypt in production)
        pwd_hash = pwd  # TODO: hash(pwd)
        cursor.execute(
            "INSERT OR IGNORE INTO section_groups (group_name, password_hash) VALUES (?, ?)",
            (group_name, pwd_hash)
        )
    
    print("✅ Password groups initialized: po_so, inventory, lmd_fmd, admin")
    
    cursor.execute('''CREATE TABLE IF NOT EXISTS payment_history (id INTEGER PRIMARY KEY AUTOINCREMENT, parent_table_name TEXT NOT NULL, parent_id INTEGER NOT NULL, amount_paid REAL NOT NULL, mode_of_payment TEXT NOT NULL, payment_date TEXT NOT NULL, payment_time TEXT NOT NULL)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS purchases (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item TEXT,
        vendor TEXT,
        po_number TEXT,
        qty_receive REAL,
        unit_receive TEXT,
        pcs_receive REAL,
        qty_accept REAL,
        unit_accept TEXT,
        pcs_accept REAL,
        qty_reject REAL,
        unit_reject TEXT,
        pcs_reject REAL,
        reason_for_rejection TEXT,
        date TEXT,
        time TEXT,
        ctrl_date TEXT,
        item_tag TEXT,
        payment_status TEXT,
        mode_of_payment TEXT,
        amount_paid REAL,
        amount_due REAL,
        rate REAL,
        amount_of_accepted REAL,
        low_grade_qty REAL,
        low_grade_rate REAL,
        total_low_grade_amount REAL,
        total_amount REAL
    )''')



    try:
        cursor.execute("SELECT low_grade_qty FROM purchases LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute(
            "ALTER TABLE purchases ADD COLUMN low_grade_qty REAL DEFAULT 0"
        )

    try:
        cursor.execute("SELECT low_grade_rate FROM purchases LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute(
            "ALTER TABLE purchases ADD COLUMN low_grade_rate REAL DEFAULT 0"
        )

    try:
        cursor.execute("SELECT total_low_grade_amount FROM purchases LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute(
            "ALTER TABLE purchases ADD COLUMN total_low_grade_amount REAL DEFAULT 0"
        )



    try:
        cursor.execute("SELECT amount_of_accepted FROM purchases LIMIT 1")
    except sqlite3.OperationalError:
        try:
            cursor.execute("""
                ALTER TABLE purchases
                RENAME COLUMN total_value TO amount_of_accepted
            """)
        except sqlite3.OperationalError:
            pass





    try:
        cursor.execute("SELECT total_amount FROM purchases LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute(
            "ALTER TABLE purchases ADD COLUMN total_amount REAL DEFAULT 0"
        )




    cursor.execute('''CREATE TABLE IF NOT EXISTS stock_updates (id INTEGER PRIMARY KEY AUTOINCREMENT, item TEXT NOT NULL, a_grade_qty REAL, a_grade_unit TEXT, pcs_a_grade REAL, b_grade_qty REAL, b_grade_unit TEXT, pcs_b_grade REAL, c_grade_qty REAL, c_grade_unit TEXT, pcs_c_grade REAL, ungraded_qty REAL, ungraded_unit TEXT, pcs_ungraded REAL, dump_qty REAL, dump_unit TEXT, pcs_dump REAL, total_qty REAL, date TEXT, time TEXT, po_number TEXT, a_grade_tags TEXT, b_grade_tags TEXT, c_grade_tags TEXT, ungraded_tags TEXT, dump_tags TEXT)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS b_grade_sales (id INTEGER PRIMARY KEY AUTOINCREMENT, item TEXT, clint TEXT, quantity REAL, rate REAL, unit TEXT, total_value REAL, date TEXT, time TEXT, po_number TEXT, pcs REAL, item_tag TEXT, payment_status TEXT, mode_of_payment TEXT, amount_paid REAL, amount_due REAL)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS sales (id INTEGER PRIMARY KEY AUTOINCREMENT, item TEXT, clint TEXT, quantity REAL, unit TEXT, pcs REAL, date TEXT, time TEXT, po_number TEXT, item_tag TEXT, payment_status TEXT, mode_of_payment TEXT, amount_paid REAL, amount_due REAL, rate REAL, total_value REAL)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS sales_waitlist(id INTEGER PRIMARY KEY AUTOINCREMENT, item TEXT, clint TEXT, po_number TEXT, quantity REAL, unit TEXT, pcs REAL, item_tag TEXT)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS rejection_received (id INTEGER PRIMARY KEY AUTOINCREMENT, client_name TEXT, item TEXT, quantity REAL, unit TEXT, pcs REAL, sample_quantity REAL, reason TEXT, date TEXT, time TEXT, ctrl_date TEXT, po_number TEXT, item_tag TEXT)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS vendor_rejections (id INTEGER PRIMARY KEY AUTOINCREMENT, item TEXT, vendor TEXT, po_number TEXT, quantity_sent REAL, unit TEXT, pcs REAL, date TEXT, time TEXT, ctrl_date TEXT)''')

    # Migration: add ctrl_date if table already exists without it
    try:
        cursor.execute("SELECT ctrl_date FROM vendor_rejections LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE vendor_rejections ADD COLUMN ctrl_date TEXT")
    cursor.execute('''CREATE TABLE IF NOT EXISTS dump_sales (id INTEGER PRIMARY KEY AUTOINCREMENT, item TEXT, quantity REAL, unit TEXT, pcs REAL, date TEXT, time TEXT, po_number TEXT, item_tag TEXT)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS mandi_resales (id INTEGER PRIMARY KEY AUTOINCREMENT, item TEXT, quantity REAL, unit TEXT, pcs REAL, date TEXT, time TEXT, item_tag TEXT)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS vendors (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, location TEXT, km REAL)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS purchase_vendors (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS b_grade_clients (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)''')   
    cursor.execute('''CREATE TABLE IF NOT EXISTS packaging_materials (id INTEGER PRIMARY KEY AUTOINCREMENT, item TEXT, vendor TEXT, po_number TEXT, qty_receive REAL, unit_receive TEXT, pcs_receive REAL, qty_accept REAL, unit_accept TEXT, pcs_accept REAL, qty_reject REAL, unit_reject TEXT, pcs_reject REAL, reason_for_rejection TEXT, date TEXT, time TEXT, ctrl_date TEXT, item_tag TEXT, payment_status TEXT, mode_of_payment TEXT, amount_paid REAL, amount_due REAL, rate REAL, total_value REAL)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS packaging_vendors (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS gate_tracker (
        id INTEGER PRIMARY KEY AUTOINCREMENT, 
        gate_number INTEGER UNIQUE NOT NULL,
        record_date TEXT,
        purchase_total REAL DEFAULT 0,
        sales_total REAL DEFAULT 0, 
        bgrade_total REAL DEFAULT 0,
        rejection_total REAL DEFAULT 0,
        dump_total REAL DEFAULT 0,
        mandi_total REAL DEFAULT 0,
        vehicle_number TEXT,
        driver_name TEXT,
        party_name TEXT, 
        remarks TEXT,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS gate_entries (id INTEGER PRIMARY KEY AUTOINCREMENT, vehicle_number TEXT, driver_name TEXT, entry_type TEXT, purpose TEXT, party_name TEXT, remarks TEXT, date TEXT, time TEXT)''')

    # Insert initial data
    initial_items = ["Papaya", "Lemon", "Pineapple", "Sweetlime", "Garlic", "Kiwi", "Dragon Fruit", "Pomegranate", "Guava", "Beetroot", "Cucumber", "Ginger", "Capsicum", "Orange", "Apple", "Persimmon", "ghee"]
    for item in initial_items:
        cursor.execute('INSERT OR IGNORE INTO items (name) VALUES (?)', (item,))

    initial_product_managers = ["Kuldeep", "MUKESH", "Sahil", "Shivam", "Armaan"]
    for manager in initial_product_managers:
        cursor.execute('INSERT OR IGNORE INTO product_managers (name) VALUES (?)', (manager,))

    initial_purchase_vendors = ["Siya ram", "Dhaniram", "Amit kumar ahuja", "Mohit", "Chandu", "Rehan papaya DM", "Vinay batra", "Swarn vayu", "Sanskruti agro", "Sudhir chabara", "Triple D", "Fidus Global", "Nutrigo Natura", "Rizwan okhla papaya", "Sambha agro", "Kripya shankar", "Vishal sticker", "Alam papaya", "Rizwan pom AM", "Nasir papaya", "Anil Mahajan", "Goutam traders", "Manjesh SK", "Jashram", "Mahipal jhunjhunu", "Umesh mukhiya okhla", "MD Ashan DM", "Vishal sharma"]
    for vendor in initial_purchase_vendors:
        cursor.execute('INSERT OR IGNORE INTO purchase_vendors (name) VALUES (?)', (vendor,))
        # packaging_vendors remains empty - users will add via app

    initial_clients = ["Zomato- (CPC-LDH1)", "Zomato- (Rajpura)", "Zomato- (CPC-GGN2)", "Zomato- (CPC-DEL3)", "Zomato- (CPC-NOIDA2)", "Zomato- (CPC NOIDA)", "B2B", "KD Enterprises", "Sarasvi Foods Pvt. LTD.", "Safe and Healthy Food", "Red Otter Farms Pvt Ltd", "Sara Vaninetti", "Gurprakash Singh", "Madan's Back2Basics", "Utsav Mandir Foundation", "KSKT Agromart Private Limited", "PJTJ Technologies Private Limited", "PJTJ Rajpura", "Kiranakart Wholesale (DEL FRESH MH-2)", "Kiranakart Wholesale (DEL FRESH MH-5)", "Eliot India Food Services LLP"]
    for client in initial_clients:
        cursor.execute('INSERT OR IGNORE INTO vendors (name) VALUES (?)', (client,))
        cursor.execute('INSERT OR IGNORE INTO b_grade_clients (name) VALUES (?)', (client,))

    # Add new clients with location and km
    new_clients = [
        ("ZOMATO - DELHI", "Block B, Tyagi Vihar, Ghevra, Delhi, 110041", 140),
        ("ZOMATO - NOIDA -1", "24, Ecotech III, Greater Noida, Khera Chonganpur, Uttar Pradesh", 71),
        ("ZOMATO - NOIDA -2", "HG8P+G5J Zomato CPC-NOIDA2, Unnamed Road, Deri Skaner, Greater Noida, Uttar Pradesh 203207", 88),
        ("ZOMATO - GGN", "CV4Q+C7 Zomato Hyperpure Warehouse, Sector 96, Gurugram, Haryana 122505", 165),
        ("Zorba The Buddha", "7, Tropical Dr, Ghitorni, New Delhi, Delhi 110030", 29),
        ("SWIGGY", "Near Sector 42, Sonipat, Haryana 131103", 80),
        ("ZEPTO MH2", "Ghaziabad, Asalatpur Farakh Nagar, Uttar Pradesh 201003", 46),
        ("ZOMATO LUDHIANA", "VWM4+4H9 Zomato CPC, Phase IV, Focal Point, Ludhiana, Punjab 141003", 347),
        ("ZOMATO RAJPURA", "Near Hashampur, Punjab 140417", 256),
    ]
    for client_name, location, km in new_clients:
        cursor.execute('INSERT OR REPLACE INTO vendors (name, location, km) VALUES (?, ?, ?)', (client_name, location, km))
        cursor.execute('INSERT OR IGNORE INTO b_grade_clients (name) VALUES (?)', (client_name,))

    conn.commit()
    conn.close()

# Helper function to get db connection
def get_db():
    return sqlite3.connect(db_path)

# Tables the admin dashboard is allowed to browse / export. Also used as a
# whitelist so dynamic SQL below never interpolates an untrusted table name.
ADMIN_TABLE_WHITELIST = {
    'purchases', 'packaging_materials', 'sales', 'stock_updates',
    'lmd_data', 'fmd_data', 'generated_pos', 'generated_sos',
    'rejection_received', 'vendor_rejections', 'dump_sales',
    'mandi_resales', 'b_grade_sales', 'items', 'vendors',
    'purchase_vendors', 'b_grade_clients', 'product_managers',
    'admin_report', 'gate_entries',
}

# Order matters: the first column found on the table is used for date filters.
DATE_FIELD_CANDIDATES = [
    'date', 'ctrl_date', 'expected_date', 'date_of_dispatch',
    'record_date', 'payment_date',
]


def _table_columns(cursor, table_name):
    """Return the column names of `table_name` using a single PRAGMA call."""
    cursor.execute(f"PRAGMA table_info({table_name})")
    return [row[1] for row in cursor.fetchall()]


def _find_date_field(columns):
    """Pick the column used for date-range filtering (None when table has none)."""
    for field in DATE_FIELD_CANDIDATES:
        if field in columns:
            return field
    return None


def _control_date_sql(columns):
    """SQL giving each row's CONTROL date as yyyy-MM-dd. Date filters in the
    Inventory dashboard and the Admin section use it: the control date when
    the table has one (purchase, packaging, rejections, LMD, FMD), otherwise the
    table's date (sales, stock update, dump, mandi, B grade - entered on the
    control date). Needs iso_date() registered on the connection."""
    if 'ctrl_date' in columns and 'date' in columns:
        return "COALESCE(NULLIF(iso_date(ctrl_date), ''), iso_date(date))"
    if 'ctrl_date' in columns:
        return 'iso_date(ctrl_date)'
    field = _find_date_field(columns)
    return f'iso_date({field})' if field else None


def _register_iso_date(conn):
    conn.create_function('iso_date', 1, lambda v: _to_iso_date(v) or '')


def _build_search_clause(cursor, table_name, search, search_fields=None):
    """Build a `(sql, args)` pair that searches `search` across text columns.

    When `search_fields` is given only those columns are searched (they must
    exist on the table). Otherwise every text column of the table is searched,
    mirroring the client side "contains" search the admin dashboard used to do.
    """
    if not search or not str(search).strip():
        return '', []

    columns = _table_columns(cursor, table_name)
    if search_fields:
        fields = [f for f in search_fields if f in columns]
    else:
        fields = []
        cursor.execute(f"PRAGMA table_info({table_name})")
        for row in cursor.fetchall():
            col_type = (row[2] or '').upper()
            if 'TEXT' in col_type or 'CHAR' in col_type or 'CLOB' in col_type:
                fields.append(row[1])

    if not fields:
        return '', []

    conditions = [f"LOWER(CAST({field} AS TEXT)) LIKE ?" for field in fields]
    args = [f"%{str(search).strip().lower()}%"] * len(fields)
    return '(' + ' OR '.join(conditions) + ')', args


def _get_paginated_data(table_name, page=1, per_page=20, start_date=None, end_date=None,
                        search=None, search_fields=None, extra_conditions=None,
                        extra_args=None, order_by=None):
    """Generic pagination helper for dashboard tables.

    Returns a `{data, total, page, per_page, has_more, date_field}` envelope.
    """
    page = max(1, int(page or 1))
    per_page = max(1, min(int(per_page or 20), 100000))

    if table_name not in ADMIN_TABLE_WHITELIST:
        return {
            'data': [], 'total': 0, 'page': page, 'per_page': per_page,
            'has_more': False, 'date_field': None, 'error': 'unknown table',
        }

    offset = (page - 1) * per_page
    conn = get_db()
    _register_iso_date(conn)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    columns = _table_columns(cursor, table_name)
    date_field = _find_date_field(columns)
    # selected dates are treated as CONTROL dates
    ctrl_sql = _control_date_sql(columns)
    start_date = _to_iso_date(start_date) if start_date else None
    end_date = _to_iso_date(end_date) if end_date else None

    where_conditions = []
    where_args = []

    # Custom (exact match / LIKE) conditions passed by callers.
    if extra_conditions:
        where_conditions.extend(extra_conditions)
        where_args.extend(extra_args or [])

    if start_date and ctrl_sql:
        where_conditions.append(f"{ctrl_sql} >= ?")
        where_args.append(start_date)

    if end_date and ctrl_sql:
        where_conditions.append(f"{ctrl_sql} <= ?")
        where_args.append(end_date)

    search_clause, search_args = _build_search_clause(
        cursor, table_name, search, search_fields
    )
    if search_clause:
        where_conditions.append(search_clause)
        where_args.extend(search_args)

    where_clause = "WHERE " + " AND ".join(where_conditions) if where_conditions else ""
    order_clause = order_by or ('id DESC' if 'id' in columns else 'rowid DESC')

    # Count total
    count_query = f"SELECT COUNT(*) as total FROM {table_name} {where_clause}"
    cursor.execute(count_query, where_args)
    total = cursor.fetchone()['total']

    # Data query
    data_query = (f"SELECT * FROM {table_name} {where_clause} "
                  f"ORDER BY {order_clause} LIMIT ? OFFSET ?")
    cursor.execute(data_query, where_args + [per_page, offset])
    rows = cursor.fetchall()

    conn.close()
    data = [dict(row) for row in rows]
    has_more = (offset + len(data)) < total

    return {
        'data': data,
        'total': total,
        'page': page,
        'per_page': per_page,
        'has_more': has_more,
        'date_field': date_field,
        'date_filter': 'control_date',
    }


@app.route('/insert_generated_so', methods=['POST'])
def insert_generated_so():
    data = request.json
    so_data = data['so_data']
    items_data = data['items_data']
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT INTO generated_sos (client_name, so_number, date_of_dispatch) VALUES (?, ?, ?)', (so_data['client_name'], so_data['so_number'], so_data['date_of_dispatch']))
    so_id = cursor.lastrowid
    for item in items_data:
        cursor.execute('INSERT INTO so_items (so_id, item_name, quantity_kg, quantity_pcs) VALUES (?, ?, ?, ?)', (so_id, item['item_name'], item['quantity_kg'], item['quantity_pcs']))
    conn.commit()
    conn.close()
    return jsonify({'so_id': so_id})

@app.route('/get_latest_generated_sos_with_items', methods=['GET'])
def get_latest_generated_sos_with_items():
    limit = request.args.get('limit', 10, type=int)
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    query = '''SELECT so.id as so_id, so.client_name, so.so_number, so.date_of_dispatch, item.id as item_id, item.item_name, item.quantity_kg, item.quantity_pcs, v.location, v.km FROM generated_sos so JOIN so_items item ON so.id = item.so_id LEFT JOIN vendors v ON so.client_name = v.name WHERE so.id IN (SELECT id FROM generated_sos ORDER BY id DESC LIMIT ?) ORDER BY so.id DESC, item.id ASC'''
    cursor.execute(query, (limit,))
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)



@app.route('/insert_b_grade_sale', methods=['POST'])
def insert_b_grade_sale():
    row = _fix_sale_amounts(dict(request.json or {}))  # grams -> kg for the amount
    conn = get_db()
    cursor = conn.cursor()
    query = '''INSERT INTO b_grade_sales
               (item, clint, quantity, rate, unit, total_value, date, time, po_number, pcs, item_tag, payment_status, mode_of_payment, amount_paid, amount_due)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'''
    params = (
        row.get('item'),
        row.get('clint'),
        row.get('quantity'),
        row.get('rate'),
        row.get('unit'),
        row.get('total_value'),
        row.get('ctrl_date') or row.get('date'),  # ctrl_date
        # row.get('date'),  # date column
        row.get('time'),  # time column
        row.get('po_number'),
        row.get('pcs'),
        row.get('item_tag'),
        row.get('payment_status'),
        row.get('mode_of_payment'),
        row.get('amount_paid'),
        row.get('amount_due'),
    )
    cursor.execute(query, params)
    conn.commit()
    last_id = cursor.lastrowid
    conn.close()
    return jsonify({'id': last_id})

@app.route('/get_latest_b_grade_sales', methods=['GET'])
def get_latest_b_grade_sales():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM b_grade_sales ORDER BY id DESC LIMIT 5')
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)


@app.route('/get_all_generated_pos', methods=['GET'])
def get_all_generated_pos():
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    po_number = request.args.get('po_number')
    item_name = request.args.get('item_name')
    vendor_name = request.args.get('vendor_name')
    page = request.args.get('page', type=int)

    if page is not None:
        # Admin dashboard: paginated envelope (date + text search supported).
        extra_conditions = []
        extra_args = []
        if po_number:
            extra_conditions.append('po_number LIKE ?')
            extra_args.append(f'%{po_number}%')
        if item_name:
            extra_conditions.append('item_name = ?')
            extra_args.append(item_name)
        if vendor_name:
            extra_conditions.append('vendor_name = ?')
            extra_args.append(vendor_name)
        result = _get_paginated_data(
            'generated_pos',
            page,
            request.args.get('limit', 50, type=int),
            start_date=start_date,
            end_date=end_date,
            search=request.args.get('search'),
            search_fields=['po_number', 'item_name', 'vendor_name', 'product_manager'],
            extra_conditions=extra_conditions,
            extra_args=extra_args,
        )
        return jsonify(result)

    where_clause = ''
    where_args = []
    if po_number:
        where_clause += 'po_number LIKE ?'
        where_args.append(f'%{po_number}%')
    if item_name:
        if where_clause: where_clause += ' AND '
        where_clause += 'item_name = ?'
        where_args.append(item_name)
    if vendor_name:
        if where_clause: where_clause += ' AND '
        where_clause += 'vendor_name = ?'
        where_args.append(vendor_name)
    if start_date:
        if where_clause: where_clause += ' AND '
        where_clause += 'expected_date >= ?'
        where_args.append(start_date)
    if end_date:
        if where_clause: where_clause += ' AND '
        where_clause += 'expected_date <= ?'
        where_args.append(end_date)
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    query = f'SELECT * FROM generated_pos {f"WHERE {where_clause}" if where_clause else ""} ORDER BY id DESC'
    cursor.execute(query, where_args)
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/get_all_generated_sos_with_items', methods=['GET'])
def get_all_generated_sos_with_items():
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    so_number = request.args.get('so_number')
    item_name = request.args.get('item_name')
    client_name = request.args.get('client_name')
    page = request.args.get('page', type=int)

    if page is not None:
        # Admin dashboard: paginated envelope. Rows are SO *items*, so the page
        # size counts item rows and the page window is selected by item id.
        per_page = max(1, min(request.args.get('limit', 50, type=int), 100000))
        page = max(1, page)
        offset = (page - 1) * per_page

        conditions = []
        args = []
        if so_number:
            conditions.append('so2.so_number LIKE ?')
            args.append(f'%{so_number}%')
        if item_name:
            conditions.append('item2.item_name = ?')
            args.append(item_name)
        if client_name:
            conditions.append('so2.client_name = ?')
            args.append(client_name)
        if start_date:
            conditions.append('so2.date_of_dispatch >= ?')
            args.append(start_date)
        if end_date:
            conditions.append('so2.date_of_dispatch <= ?')
            args.append(end_date)
        search = request.args.get('search')
        if search and search.strip():
            like = f"%{search.strip().lower()}%"
            conditions.append(
                '(LOWER(CAST(so2.so_number AS TEXT)) LIKE ? '
                'OR LOWER(CAST(so2.client_name AS TEXT)) LIKE ? '
                'OR LOWER(CAST(item2.item_name AS TEXT)) LIKE ?)'
            )
            args.extend([like, like, like])
        where_sql = 'WHERE ' + ' AND '.join(conditions) if conditions else ''

        conn = get_db()
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            f'''SELECT COUNT(*) AS total
                FROM generated_sos so2
                JOIN so_items item2 ON so2.id = item2.so_id
                LEFT JOIN vendors v2 ON so2.client_name = v2.name
                {where_sql}''',
            args,
        )
        total = cursor.fetchone()['total']

        query = f'''SELECT so.id as so_id, so.client_name, so.so_number, so.date_of_dispatch,
                           item.id as item_id, item.item_name, item.quantity_kg, item.quantity_pcs,
                           item.dispatched_qty_kg, item.dispatched_qty_pcs, item.dispatch_status,
                           v.location, v.km
                    FROM generated_sos so
                    JOIN so_items item ON so.id = item.so_id
                    LEFT JOIN vendors v ON so.client_name = v.name
                    WHERE item.id IN (
                        SELECT item2.id FROM generated_sos so2
                        JOIN so_items item2 ON so2.id = item2.so_id
                        LEFT JOIN vendors v2 ON so2.client_name = v2.name
                        {where_sql}
                        ORDER BY so2.id DESC, item2.id ASC
                        LIMIT ? OFFSET ?
                    )
                    ORDER BY so.id DESC, item.id ASC'''
        cursor.execute(query, args + [per_page, offset])
        rows = cursor.fetchall()
        conn.close()
        data = [dict(row) for row in rows]
        return jsonify({
            'data': data,
            'total': total,
            'page': page,
            'per_page': per_page,
            'has_more': (offset + len(data)) < total,
            'date_field': 'date_of_dispatch',
        })

    where_clause = ''
    where_args = []
    if so_number:
        where_clause += 'so.so_number LIKE ?'
        where_args.append(f'%{so_number}%')
    if item_name:
        if where_clause: where_clause += ' AND '
        where_clause += 'item.item_name = ?'
        where_args.append(item_name)
    if client_name:
        if where_clause: where_clause += ' AND '
        where_clause += 'so.client_name = ?'
        where_args.append(client_name)
    if start_date:
        if where_clause: where_clause += ' AND '
        where_clause += 'so.date_of_dispatch >= ?'
        where_args.append(start_date)
    if end_date:
        if where_clause: where_clause += ' AND '
        where_clause += 'so.date_of_dispatch <= ?'
        where_args.append(end_date)
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    query = f'''SELECT so.id as so_id, so.client_name, so.so_number, so.date_of_dispatch, 
                       item.id as item_id, item.item_name, item.quantity_kg, item.quantity_pcs,
                       item.dispatched_qty_kg, item.dispatched_qty_pcs, item.dispatch_status,
                       v.location, v.km 
                FROM generated_sos so 
                JOIN so_items item ON so.id = item.so_id 
                LEFT JOIN vendors v ON so.client_name = v.name 
                {f"WHERE {where_clause}" if where_clause else ""} 
                ORDER BY so.id DESC, item.id ASC'''
    cursor.execute(query, where_args)
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/get_pending_so_items', methods=['GET'])
def get_pending_so_items():
    """New endpoint: Only undisptached SO items"""
    client_name = request.args.get('client_name')
    so_number = request.args.get('so_number')
    where_clause = []
    
    if client_name:
        where_clause.append("so.client_name = ?")
    if so_number:
        where_clause.append("so.so_number = ?")
    
    where_sql = " AND ".join(where_clause) if where_clause else ""
    where_args = [client_name, so_number] if where_clause else []
    
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    query = f'''SELECT so.id as so_id, so.client_name, so.so_number, so.date_of_dispatch,
                       item.id as item_id, item.item_name, 
                       item.quantity_kg, item.quantity_pcs,
                       item.dispatched_qty_kg, item.dispatched_qty_pcs, item.dispatch_status,
                       v.location, v.km,
                       (item.quantity_kg - COALESCE(item.dispatched_qty_kg, 0)) as remaining_kg,
                       (item.quantity_pcs - COALESCE(item.dispatched_qty_pcs, 0)) as remaining_pcs
                FROM generated_sos so 
                JOIN so_items item ON so.id = item.so_id 
                LEFT JOIN vendors v ON so.client_name = v.name
                WHERE item.dispatch_status = 'pending' 
                   OR (item.quantity_kg > COALESCE(item.dispatched_qty_kg, 0))
                   OR (item.quantity_pcs > COALESCE(item.dispatched_qty_pcs, 0))
                {f"AND {where_sql}" if where_sql else ""}
                ORDER BY so.id DESC, item.id ASC'''
    
    cursor.execute(query, where_args)
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/get_available_sos_for_sale', methods=['GET'])
def get_available_sos_for_sale():
    conn = get_db()
    cursor = conn.cursor()
    all_sos = cursor.execute('SELECT * FROM generated_sos').fetchall()
    used_sos = cursor.execute('SELECT po_number FROM sales').fetchall()
    used_so_numbers = set(row[0] for row in used_sos)
    available_sos = [so for so in all_sos if so[2] not in used_so_numbers]
    if not available_sos:
        conn.close()
        return jsonify([])
    so_ids = [so[0] for so in available_sos]
    placeholders = ','.join('?' * len(so_ids))
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    query = f'SELECT so.id as so_id, so.client_name, so.so_number, so.date_of_dispatch, item.id as item_id, item.item_name, item.quantity_kg, item.quantity_pcs FROM generated_sos so JOIN so_items item ON so.id = item.so_id WHERE so.id IN ({placeholders}) ORDER BY so.id DESC, item.id ASC'
    cursor.execute(query, so_ids)
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/insert_product_manager', methods=['POST'])
def insert_product_manager():
    name = request.json['name']
    if not name.strip():
        return jsonify({'error': 'Name cannot be empty'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT OR IGNORE INTO product_managers (name) VALUES (?)', (name.strip(),))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/get_product_managers', methods=['GET'])
def get_product_managers():
    page = request.args.get('page', type=int)
    if page is None:
        # Legacy behaviour: plain full list for the other screens.
        conn = get_db()
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute('SELECT id, name FROM product_managers ORDER BY name COLLATE NOCASE')
        rows = cursor.fetchall()
        conn.close()
        return jsonify([{'id': r['id'], 'name': r['name']} for r in rows])

    result = _get_paginated_data(
        'product_managers',
        page,
        request.args.get('limit', 50, type=int),
        search=request.args.get('search'),
        search_fields=['name'],
    )
    return jsonify(result)


@app.route('/add_payment_history_record', methods=['POST'])
def add_payment_history_record():
    row = request.json
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT INTO payment_history (parent_table_name, parent_id, amount_paid, mode_of_payment, payment_date, payment_time) VALUES (?, ?, ?, ?, ?, ?)', (row['parent_table_name'], row['parent_id'], row['amount_paid'], row['mode_of_payment'], row['payment_date'], row['payment_time']))
    conn.commit()
    conn.close()
    return jsonify({'id': cursor.lastrowid})

@app.route('/get_payment_history', methods=['GET'])
def get_payment_history():
    table_name = request.args.get('table_name')
    parent_id = request.args.get('parent_id', type=int)
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM payment_history WHERE parent_table_name = ? AND parent_id = ? ORDER BY payment_date DESC, payment_time DESC', (table_name, parent_id))
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/update_payment_status', methods=['PUT'])
def update_payment_status():
    data_in = request.json
    table_name = data_in['table_name']
    id = data_in['id']
    status = data_in['status']
    amount_paid = data_in.get('amount_paid')
    amount_due = data_in.get('amount_due')
    mode_of_payment = data_in.get('mode_of_payment')

    update_fields = {
        'payment_status': status,
        'amount_paid': amount_paid,
        'amount_due': amount_due if status != 'Unpaid' else 0.0,
        'mode_of_payment': mode_of_payment if status != 'Unpaid' else None
    }

    conn = get_db()
    cursor = conn.cursor()
    keys = list(update_fields.keys())
    set_clause = ', '.join([f"{k} = ?" for k in keys])
    values = [update_fields[k] for k in keys]
    values.append(id)

    cursor.execute(f'UPDATE {table_name} SET {set_clause} WHERE id = ?', values)
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/delete_lmd_data', methods=['DELETE'])
def delete_lmd_data():
    id = request.json['id']
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM lmd_data WHERE id = ?', (id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/delete_fmd_data', methods=['DELETE'])
def delete_fmd_data():
    id = request.json['id']
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM fmd_data WHERE id = ?', (id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/delete_vendor', methods=['DELETE', 'POST'])
def delete_vendor():
    data = request.json or request.form.to_dict()
    name = data.get('name')
    password = data.get('password')
    
    if not name or not password:
        return jsonify({'error': 'name and password required'}), 400
    
    # Verify LMD group password (for clients in LMD)
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT password_hash FROM section_groups WHERE group_name = ?', ('lmd_fmd',))
    result = cursor.fetchone()
    conn.close()
    
    if not result or result[0] != password:
        return jsonify({'error': 'Invalid LMD password (1008)'}), 403
    
    # Delete vendor/client
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM vendors WHERE name = ?', (name,))
    cursor.execute('DELETE FROM b_grade_clients WHERE name = ?', (name,))
    deleted_vendors = cursor.rowcount
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'deleted': deleted_vendors, 'message': f'Client "{name}" deleted'})



@app.route('/delete_driver', methods=['POST'])
def delete_driver():
    data = request.json
    name = data.get('name')
    password = data.get('password')
    
    if not name or not password:
        return jsonify({'error': 'name and password required'}), 400
    
    # Verify LMD group password
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT password_hash FROM section_groups WHERE group_name = ?', ('lmd_fmd',))
    result = cursor.fetchone()
    conn.close()
    
    if not result or result[0] != password:
        return jsonify({'error': 'Invalid LMD password (1008)'}), 403
    
    # Remove the driver from the lists only; past LMD / FMD entries keep the name.
    conn = get_db()
    cursor = conn.cursor()
    _hide_driver(cursor, name.strip())
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'message': f'Driver "{name}" removed from the list (past entries unchanged)'})

@app.route('/insert_driver', methods=['POST'])
def insert_driver():
    body = request.json or {}
    name = body.get('name')
    if not name or not name.strip():
        return jsonify({'error': 'Driver name required'}), 400
    conn = get_db()
    try:
        _save_driver(conn.cursor(), name, body.get('vehicle_number'), body.get('vehicle_type'), body.get('phone'))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'message': f'Driver \"{name.strip()}\" saved for LMD/FMD'})

@app.route('/delete_so_item', methods=['DELETE'])
def delete_so_item():
    id = request.json.get('id')
    if not id:
        return jsonify({'error': 'Item ID is required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM so_items WHERE id = ?', (id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/delete_so', methods=['DELETE'])
def delete_so():
    id = request.json.get('so_id')
    if not id:
        return jsonify({'error': 'SO ID is required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    # Delete so_items first (child records)
    cursor.execute('DELETE FROM so_items WHERE so_id = ?', (id,))
    # Delete the so record
    cursor.execute('DELETE FROM generated_sos WHERE id = ?', (id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})



# ---------- delete old POs / SOs in one go ----------
@app.route('/po_so/delete_old', methods=['POST'])
def delete_old_po_so():
    """JSON: {kind: "po" | "so", up_to: "YYYY-MM-DD", include_used: false,
              password: "<PO/SO password>", preview: true}
    POs: expected date on or before up_to. POs that have purchase / packaging
    entries are kept unless include_used (GPM and stock values use their rates).
    SOs: dispatch date on or before up_to (with their items)."""
    d = request.get_json(silent=True) or {}
    kind = d.get('kind')
    up_to = _to_iso_date(d.get('up_to'))
    preview = d.get('preview') in (True, 'true', 1, '1')
    include_used = d.get('include_used') in (True, 'true', 1, '1')
    if kind not in ('po', 'so') or not up_to:
        return jsonify({'success': False, 'message': 'kind (po/so) and up_to date are required'}), 400
    conn = get_db()
    _register_iso_date(conn)
    try:
        cur = conn.cursor()
        if not preview:
            cur.execute("SELECT password_hash FROM section_groups WHERE group_name IN ('po_so', 'admin')")
            if (d.get('password') or '') not in {r[0] for r in cur.fetchall()}:
                return jsonify({'success': False, 'message': 'Incorrect password'}), 403
        if kind == 'po':
            cur.execute("SELECT DISTINCT po_number FROM generated_pos WHERE iso_date(COALESCE(NULLIF(expected_date, ''), date)) != '' "
                        "AND iso_date(COALESCE(NULLIF(expected_date, ''), date)) <= ?", (up_to,))
            pos = [r[0] for r in cur.fetchall() if r[0]]
            used = set()
            for table in ('purchases', 'packaging_materials'):
                cur.execute(f"SELECT DISTINCT TRIM(po_number) FROM {table} WHERE po_number IS NOT NULL AND TRIM(po_number) != ''")
                used |= {r[0] for r in cur.fetchall()}
            targets = [p for p in pos if include_used or str(p).strip() not in used]
            kept = len(pos) - len(targets)
            if preview:
                return jsonify({'success': True, 'preview': True, 'count': len(targets), 'kept_used': kept})
            for p in targets:
                cur.execute('DELETE FROM generated_pos WHERE po_number = ?', (p,))
            conn.commit()
            return jsonify({'success': True, 'deleted': len(targets), 'kept_used': kept,
                            'message': f'{len(targets)} PO(s) deleted' + (f', {kept} kept (have purchase entries)' if kept else '')})
        cur.execute("SELECT id FROM generated_sos WHERE iso_date(date_of_dispatch) != '' AND iso_date(date_of_dispatch) <= ?", (up_to,))
        ids = [r[0] for r in cur.fetchall()]
        if preview:
            return jsonify({'success': True, 'preview': True, 'count': len(ids), 'kept_used': 0})
        for i in ids:
            cur.execute('DELETE FROM so_items WHERE so_id = ?', (i,))
            cur.execute('DELETE FROM generated_sos WHERE id = ?', (i,))
        # SO lines left behind by SOs deleted earlier (not shown anywhere)
        cur.execute('DELETE FROM so_items WHERE so_id IS NULL OR so_id NOT IN (SELECT id FROM generated_sos)')
        orphans = cur.rowcount
        conn.commit()
        return jsonify({'success': True, 'deleted': len(ids), 'orphan_lines_removed': orphans,
                        'message': f'{len(ids)} SO(s) deleted' + (f' ({orphans} leftover SO lines of earlier deleted SOs also removed)' if orphans else '')})
    finally:
        conn.close()


@app.route('/delete_po', methods=['DELETE'])
def delete_po():
    po_number = request.args.get('po_number')

    if not po_number:
        return jsonify({'error': 'PO Number is required'}), 400

    conn = get_db()
    try:
        cursor = conn.cursor()

        # First delete child records
        # cursor.execute(
        #     'DELETE FROM purchase_order_items WHERE po_number = ?',
        #     (po_number,)
        # )

        # Then delete main record
        cursor.execute(
            'DELETE FROM generated_pos WHERE po_number = ?',
            (po_number,)
        )

        conn.commit()

        return jsonify({
            'success': True,
            'message': 'PO Deleted Successfully'
        }), 200

    except Exception as e:
        conn.rollback()
        print("DELETE ERROR:", e)
        return jsonify({'error': str(e)}), 500

    finally:
        conn.close()

@app.route('/delete_item', methods=['DELETE'])
def delete_item():
    password = request.json.get('password')
    if not password:
        return jsonify({'error': 'Password required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT password_hash FROM section_groups WHERE group_name = ?', ('inventory',))
    result = cursor.fetchone()
    conn.close()
    if not result or result[0] != password:
        return jsonify({'error': 'Invalid inventory password'}), 403
    name = request.json['name']
    if not name:
        return jsonify({'error': 'Item name is required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM items WHERE name = ?', (name,))
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'deleted': deleted})


@app.route('/delete_purchase_vendor', methods=['DELETE'])
def delete_purchase_vendor():
    password = request.json.get('password')
    if not password:
        return jsonify({'error': 'Password required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT password_hash FROM section_groups WHERE group_name = ?', ('inventory',))
    result = cursor.fetchone()
    conn.close()
    if not result or result[0] != password:
        return jsonify({'error': 'Invalid inventory password'}), 403
    name = request.json['name']
    if not name:
        return jsonify({'error': 'Vendor name is required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM purchase_vendors WHERE name = ?', (name,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

# @app.route('/delete_product_manager', methods=['DELETE'])
# def delete_product_manager():
#     data = request.json
#     name = data.get('name')
#     password = data.get('password')
    
#     if not name:
#         return jsonify({'error': 'Manager name required'}), 400
    
#     # Verify inventory group password (since affects PO)
#     conn = get_db()
#     cursor = conn.cursor()
#     cursor.execute('SELECT password_hash FROM section_groups WHERE group_name = ?', ('inventory',))
#     result = cursor.fetchone()
#     conn.close()
#     if not result or result[0] != password:
#         return jsonify({'error': 'Invalid inventory password'}), 403
    
#     conn = get_db()
#     cursor = conn.cursor()
#     cursor.execute('DELETE FROM product_managers WHERE name = ?', (name,))
#     conn.commit()
#     conn.close()
#     return jsonify({'success': True})

# ---------- editing entries ----------
def _edit_row(table, alt_id=None):
    """Entry being edited = the stored row with the sent fields applied.
    Accepts {...} or {"data": {...}} (the Inventory dashboard sends the latter).
    Fields that are not sent keep their stored value, so editing one field
    never blanks the others. Returns None when the id is missing or unknown."""
    payload = request.get_json(silent=True) or {}
    if isinstance(payload, dict) and isinstance(payload.get('data'), dict):
        payload = payload['data']
    if not isinstance(payload, dict):
        return None
    rid = payload.get('id')
    if rid in (None, '') and alt_id:
        rid = payload.get(alt_id)
    if rid in (None, ''):
        return None
    conn = get_db()
    conn.row_factory = sqlite3.Row
    try:
        r = conn.execute(f'SELECT * FROM {table} WHERE id = ?', (rid,)).fetchone()
    finally:
        conn.close()
    if r is None:
        return None
    merged = dict(r)
    for k, v in payload.items():
        if k != 'id':
            merged[k] = v
    return merged


def _rate_qty(qty, unit):
    """Quantity in the unit the rate is per: rates are per kg / litre, so
    grams and ml are divided by 1000; kg, L and pcs stay as they are."""
    q = _num(qty)
    u = _norm_unit(unit)
    if u in ('g', 'gm', 'gms', 'gram', 'grams', 'ml'):
        return q / 1000.0
    if u in ('ton', 'tons', 'tonne', 'tonnes'):
        return q * 1000.0
    return q


def _fix_sale_amounts(row):
    """Sales / B-grade sales: total = quantity (g -> kg) x rate; due = total - paid."""
    rate = _num(row.get('rate'))
    if rate <= 0:
        return row
    total = round(_rate_qty(row.get('quantity'), row.get('unit')) * rate, 2)
    paid = _num(row.get('amount_paid'))
    if str(row.get('payment_status') or '').strip().lower() == 'paid':
        paid = total
    elif paid > total:
        paid = total
    row['total_value'] = total
    row['amount_paid'] = round(paid, 2)
    row['amount_due'] = round(max(total - paid, 0.0), 2)
    return row


@app.route('/update_lmd_data', methods=['PUT'])
def update_lmd_data():
    row = _edit_row('lmd_data')
    if row is None:
        return jsonify({'success': False, 'message': 'Entry not found (id missing or wrong)'}), 400
    id = row['id']
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        'UPDATE lmd_data SET client_name=?, po_number=?, vehicle_number=?, driver_name=?, client_location=?, vehicle_type=?, booking_person=?, km=?, price_per_km=?, extra_expenses=?, reason=?, total_amount=?, payment_status=?, mode_of_payment=?, amount_paid=?, amount_due=?, date=?, time=?, gate_number=? WHERE id=?',
        (
            row['client_name'],
            row['po_number'],
            row['vehicle_number'],
            row['driver_name'],
            row['client_location'],
            row['vehicle_type'],
            row['booking_person'],
            row['km'],
            row['price_per_km'],
            row['extra_expenses'],
            row['reason'],
            row['total_amount'],
            row['payment_status'],
            row['mode_of_payment'],
            row['amount_paid'],
            row['amount_due'],
            row['date'],
            row['time'],
            row.get('gate_number'),
            id,
        )
    )
    cursor.execute('UPDATE lmd_data SET ctrl_date = ? WHERE id = ?', (row.get('ctrl_date'), id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/update_fmd_data', methods=['PUT'])
def update_fmd_data():
    row = _edit_row('fmd_data')
    if row is None:
        return jsonify({'success': False, 'message': 'Entry not found (id missing or wrong)'}), 400
    id = row['id']
    conn = get_db()
    cursor = conn.cursor()

    gate_number = row.get('gate_number')
    gate_number_int = None
    if gate_number is not None and str(gate_number).strip() != '':
        try:
            gate_number_int = int(gate_number)
        except (TypeError, ValueError):
            gate_number_int = None

    cursor.execute(
        'UPDATE fmd_data SET vendor_name=?, vendor_location=?, vehicle_number=?, driver_name=?, po_number=?, items=?, vehicle_type=?, booking_person=?, km=?, price_per_km=?, extra_expenses=?, reason=?, total_amount=?, payment_status=?, mode_of_payment=?, amount_paid=?, amount_due=?, gate_number=?, date=?, time=? WHERE id=?',
        (
            row['vendor_name'],
            row['vendor_location'],
            row['vehicle_number'],
            row['driver_name'],
            row['po_number'],
            row['items'],
            row['vehicle_type'],
            row['booking_person'],
            row['km'],
            row['price_per_km'],
            row['extra_expenses'],
            row['reason'],
            row['total_amount'],
            row['payment_status'],
            row['mode_of_payment'],
            row['amount_paid'],
            row['amount_due'],
            gate_number_int,
            row['date'],
            row['time'],
            id,
        ),
    )
    cursor.execute('UPDATE fmd_data SET ctrl_date = ? WHERE id = ?', (row.get('ctrl_date'), id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/get_filtered_lmd_data', methods=['GET'])
def get_filtered_lmd_data():
    driver_name = request.args.get('driver_name')
    vehicle_number = request.args.get('vehicle_number')
    location = request.args.get('location')
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    payment_status = request.args.get('payment_status')
    where_clause = ''
    where_args = []
    if driver_name:
        where_clause += 'driver_name LIKE ?'
        where_args.append(f'%{driver_name}%')
    if vehicle_number:
        if where_clause: where_clause += ' AND '
        where_clause += 'vehicle_number LIKE ?'
        where_args.append(f'%{vehicle_number}%')
    if location:
        if where_clause: where_clause += ' AND '
        where_clause += 'client_location LIKE ?'
        where_args.append(f'%{location}%')
    if start_date:
        if where_clause: where_clause += ' AND '
        where_clause += 'date >= ?'
        where_args.append(start_date)
    if end_date:
        if where_clause: where_clause += ' AND '
        where_clause += 'date <= ?'
        where_args.append(end_date)
    if payment_status:
        if where_clause: where_clause += ' AND '
        where_clause += 'payment_status = ?'
        where_args.append(payment_status)
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    query = f'SELECT * FROM lmd_data {f"WHERE {where_clause}" if where_clause else ""} ORDER BY id DESC'
    cursor.execute(query, where_args)
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/get_filtered_fmd_data', methods=['GET'])
def get_filtered_fmd_data():
    driver_name = request.args.get('driver_name')
    vehicle_number = request.args.get('vehicle_number')
    location = request.args.get('location')
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    payment_status = request.args.get('payment_status')
    where_clause = ''
    where_args = []
    if driver_name:
        where_clause += 'driver_name LIKE ?'
        where_args.append(f'%{driver_name}%')
    if vehicle_number:
        if where_clause: where_clause += ' AND '
        where_clause += 'vehicle_number LIKE ?'
        where_args.append(f'%{vehicle_number}%')
    if location:
        if where_clause: where_clause += ' AND '
        where_clause += 'vendor_location LIKE ?'
        where_args.append(f'%{location}%')
    if start_date:
        if where_clause: where_clause += ' AND '
        where_clause += 'date >= ?'
        where_args.append(start_date)
    if end_date:
        if where_clause: where_clause += ' AND '
        where_clause += 'date <= ?'
        where_args.append(end_date)
    if payment_status:
        if where_clause: where_clause += ' AND '
        where_clause += 'payment_status = ?'
        where_args.append(payment_status)
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    query = f'SELECT * FROM fmd_data {f"WHERE {where_clause}" if where_clause else ""} ORDER BY id DESC'
    cursor.execute(query, where_args)
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/insert_item', methods=['POST'])
def insert_item():
    name = request.json['name']
    if not name.strip():
        return jsonify({'error': 'Name cannot be empty'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT OR IGNORE INTO items (name) VALUES (?)', (name.strip(),))
    new_item = cursor.rowcount > 0
    conn.commit()
    conn.close()
    _record_new_item_unit(name.strip(), request.json, new_item)
    return jsonify({'success': True})

@app.route('/insert_vendor', methods=['POST'])
def insert_vendor():
    name = request.json['name']
    location = request.json.get('location')
    km = request.json.get('km')
    if not name.strip():
        return jsonify({'error': 'Name cannot be empty'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT OR REPLACE INTO vendors (name, location, km) VALUES (?, ?, ?)', (name.strip(), location, km))
    cursor.execute('INSERT OR IGNORE INTO b_grade_clients (name) VALUES (?)', (name.strip(),))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/insert_purchase_vendor', methods=['POST'])
def insert_purchase_vendor():
    name = request.json['name']
    if not name.strip():
        return jsonify({'error': 'Name cannot be empty'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT OR IGNORE INTO purchase_vendors (name) VALUES (?)', (name.strip(),))
    conn.commit()
    conn.close()
    return jsonify({'success': True})


@app.route('/insert_b_grade_client', methods=['POST'])
def insert_b_grade_client():
    name = request.json['name']
    if not name.strip():
        return jsonify({'error': 'Name cannot be empty'}), 400

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT OR IGNORE INTO b_grade_clients (name) VALUES (?)', (name.strip(),))
    conn.commit()
    conn.close()
    return jsonify({'success': True})


    
@app.route('/insert_packaging_vendor', methods=['POST'])
def insert_packaging_vendor():
    name = request.json['name']
    if not name.strip():
        return jsonify({'error': 'Name cannot be empty'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT OR IGNORE INTO packaging_vendors (name) VALUES (?)', (name.strip(),))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

# @app.route('/insert_generated_po', methods=['POST'])
# def insert_generated_po():
#     row = request.json

#     conn = get_db()
#     cursor = conn.cursor()

#     cursor.execute('''
#         INSERT INTO generated_pos (
#             product_manager,
#             item_name,
#             po_number,
#             qty_ordered,
#             rate,
#             unit,
#             vendor_name,
#             vendor_id,
#             advanced_payment,
#             advanced_payment_date,
#             expected_date,
#             quality_specifications,
#             note,
#             date,
#             time
#         )
#         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
#     ''', (
#         row['product_manager'],
#         row['item_name'],
#         row['po_number'],
#         row['qty_ordered'],
#         row['rate'],
#         row['unit'],
#         row['vendor_name'],
#         row.get('vendor_id'),
#         row.get('advanced_payment'),
#         row.get('advanced_payment_date'),
#         row['expected_date'],
#         row['quality_specifications'],
#         row['note'],
#         row['date'],
#         row['time']
#     ))

#     conn.commit()

#     inserted_id = cursor.lastrowid

#     conn.close()

#     return jsonify({'id': inserted_id})




@app.route('/insert_generated_po', methods=['POST'])
def insert_generated_po():
    row = request.json

    # Agar date/time nahi mila to current date/time use karo
    now = datetime.now()

    date = row.get('date') or now.strftime('%Y-%m-%d')
    time = row.get('time') or now.strftime('%H:%M:%S')

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute('''
        INSERT INTO generated_pos (
            product_manager,
            item_name,
            po_number,
            qty_ordered,
            rate,
            unit,
            vendor_name,
            vendor_id,
            advanced_payment,
            advanced_payment_date,
            expected_date,
            quality_specifications,
            note,
            date,
            time
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        row['product_manager'],
        row['item_name'],
        row['po_number'],
        row['qty_ordered'],
        row['rate'],
        row['unit'],
        row['vendor_name'],
        row.get('vendor_id'),
        row.get('advanced_payment'),
        row.get('advanced_payment_date'),
        row['expected_date'],
        row['quality_specifications'],
        row['note'],
        date,
        time
    ))

    conn.commit()

    inserted_id = cursor.lastrowid

    conn.close()

    return jsonify({'id': inserted_id})



@app.route('/get_latest_generated_pos', methods=['GET'])
def get_latest_generated_pos():
    limit = request.args.get('limit', 10, type=int)
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM generated_pos ORDER BY id DESC LIMIT ?', (limit,))
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/get_last_po_number', methods=['GET'])
def get_last_po_number():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT po_number FROM generated_pos ORDER BY id DESC LIMIT 1')
    result = cursor.fetchone()
    conn.close()
    return jsonify({'po_number': result[0] if result else None})

def _increment_po_number(last_po):
    """Atomic PO number increment: PO-001 -> PO-002"""
    if not last_po:
        return "PO-001"
    match = re.match(r'^(.*?)(\d+)$', last_po)
    if match:
        prefix = match.group(1)
        num = int(match.group(2))
        return f"{prefix}{num+1:03d}"
    return f"{last_po}1"

import re  # Add at top with other imports

@app.route('/generate_next_po', methods=['GET'])
def generate_next_po():
    """Atomic next PO generation - returns next number without reserving"""
    conn = get_db()
    try:
        conn.execute('BEGIN IMMEDIATE')  # Table lock
        cursor = conn.cursor()
        cursor.execute('SELECT po_number FROM generated_pos ORDER BY id DESC LIMIT 1')
        result = cursor.fetchone()
        next_po = _increment_po_number(result[0] if result else None)
        conn.commit()
        return jsonify({'po_number': next_po})
    except Exception as e:
        conn.rollback()
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/get_all_po_numbers', methods=['GET'])
def get_all_po_numbers():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT DISTINCT po_number FROM generated_pos ORDER BY id DESC')
    results = [row[0] for row in cursor.fetchall() if row[0]]
    conn.close()
    return jsonify(results)

@app.route('/get_last_so_number', methods=['GET'])
def get_last_so_number():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT so_number FROM generated_sos ORDER BY id DESC LIMIT 1')
    result = cursor.fetchone()
    conn.close()
    return jsonify({'so_number': result[0] if result else None})

@app.route('/get_available_pos_for_purchase', methods=['GET'])
def get_available_pos_for_purchase():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    all_pos = cursor.execute('SELECT * FROM generated_pos').fetchall()
    used_pos = cursor.execute('SELECT po_number, item FROM purchases').fetchall()
    used_po_item_set = set(f"{row[0]}|{row[1]}" for row in used_pos)
    available_pos = [dict(po) for po in all_pos if f"{po['po_number']}|{po['item_name']}" not in used_po_item_set]
    conn.close()
    return jsonify(available_pos)

@app.route('/get_available_pos_for_packaging', methods=['GET'])
def get_available_pos_for_packaging():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    all_pos = cursor.execute('SELECT * FROM generated_pos').fetchall()
    used_pos = cursor.execute('SELECT po_number, item FROM packaging_materials').fetchall()
    used_po_item_set = set(f"{row[0]}|{row[1]}" for row in used_pos)
    available_pos = [dict(po) for po in all_pos if f"{po['po_number']}|{po['item_name']}" not in used_po_item_set]
    conn.close()
    return jsonify(available_pos)
    

@app.route('/get_items', methods=['GET'])
def get_items():
    page = request.args.get('page', type=int)
    search = request.args.get('search')
    # `distinct=1` collapses duplicate names (keeps the smallest id) so the
    # admin dashboard can still page through a de-duplicated list.
    distinct = str(request.args.get('distinct', '')).lower() in ('1', 'true', 'yes')

    if page is None:
        # Legacy behaviour: the other screens expect the full plain list.
        conn = get_db()
        cursor = conn.cursor()
        # AdminDashboard items table expects `id` for delete/update.
        if distinct:
            cursor.execute(
                'SELECT MIN(id) AS id, name FROM items GROUP BY name '
                'ORDER BY name COLLATE NOCASE'
            )
        else:
            cursor.execute(
                'SELECT id, name FROM items ORDER BY name COLLATE NOCASE'
            )
        rows = cursor.fetchall()
        conn.close()
        # Return list of {id, name} objects.
        return jsonify([{'id': row[0], 'name': row[1]} for row in rows])

    per_page = max(1, min(request.args.get('limit', 50, type=int), 100000))
    page = max(1, page)
    offset = (page - 1) * per_page

    where_sql = ''
    args = []
    if search and search.strip():
        where_sql = 'WHERE name LIKE ?'
        args.append(f'%{search.strip()}%')

    conn = get_db()
    cursor = conn.cursor()
    if distinct:
        cursor.execute(
            f'SELECT COUNT(*) FROM (SELECT name FROM items {where_sql} GROUP BY name)',
            args,
        )
        total = cursor.fetchone()[0]
        cursor.execute(
            f'SELECT MIN(id) AS id, name FROM items {where_sql} GROUP BY name '
            'ORDER BY name COLLATE NOCASE LIMIT ? OFFSET ?',
            args + [per_page, offset],
        )
    else:
        cursor.execute(f'SELECT COUNT(*) FROM items {where_sql}', args)
        total = cursor.fetchone()[0]
        cursor.execute(
            f'SELECT id, name FROM items {where_sql} '
            'ORDER BY name COLLATE NOCASE LIMIT ? OFFSET ?',
            args + [per_page, offset],
        )
    rows = cursor.fetchall()
    conn.close()
    data = [{'id': row[0], 'name': row[1]} for row in rows]
    return jsonify({
        'data': data,
        'total': total,
        'page': page,
        'per_page': per_page,
        'has_more': (offset + len(data)) < total,
        'date_field': None,
    })


@app.route('/get_purchased_items', methods=['GET'])
def get_purchased_items():
    conn = get_db()
    cursor = conn.cursor()
    # cursor.execute('SELECT DISTINCT item FROM purchases ORDER BY item COLLATE NOCASE')
    # Stock update / dump / mandi pick from the Admin item list (same names as Admin),
    # not from the names typed in purchase entries (old spellings, duplicates).
    cursor.execute("""SELECT name FROM items WHERE name IS NOT NULL AND TRIM(name) <> '' ORDER BY id""")
    try:
        pack = {k for (k,) in conn.execute('SELECT item_key FROM item_settings WHERE is_packaging = 1')}
    except sqlite3.OperationalError:
        pack = set()
    seen, results = set(), []
    for (name,) in cursor.fetchall():
        k = _norm_item(name)
        if k in pack:
            continue  # packaging items: Packaging Stock
        if k not in seen:
            seen.add(k)
            results.append(name.strip())
    conn.close()
    results.sort(key=str.lower)
    return jsonify(results)


@app.route('/get_vendors', methods=['GET'])
def get_vendors():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT name FROM vendors ORDER BY name COLLATE NOCASE')
    results = [row[0] for row in cursor.fetchall()]
    conn.close()
    return jsonify(results)

@app.route('/get_vendors_with_details', methods=['GET'])
def get_vendors_with_details():
    page = request.args.get('page', type=int)
    if page is None:
        # Legacy behaviour: plain full list for the other screens.
        conn = get_db()
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM vendors ORDER BY name COLLATE NOCASE')
        rows = cursor.fetchall()
        conn.close()
        results = [dict(row) for row in rows]
        return jsonify(results)

    result = _get_paginated_data(
        'vendors',
        page,
        request.args.get('limit', 50, type=int),
        search=request.args.get('search'),
        search_fields=['name', 'location'],
    )
    return jsonify(result)

@app.route('/get_purchase_vendors', methods=['GET'])
def get_purchase_vendors():
    page = request.args.get('page', type=int)
    if page is None:
        # Legacy behaviour: plain full list for the other screens.
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute('SELECT id, name FROM purchase_vendors ORDER BY name COLLATE NOCASE')
        rows = cursor.fetchall()
        conn.close()
        return jsonify([{'id': r[0], 'name': r[1]} for r in rows])

    result = _get_paginated_data(
        'purchase_vendors',
        page,
        request.args.get('limit', 50, type=int),
        search=request.args.get('search'),
        search_fields=['name'],
    )
    return jsonify(result)


@app.route('/get_packaging_vendors', methods=['GET'])
def get_packaging_vendors():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT name FROM packaging_vendors ORDER BY name COLLATE NOCASE')
    results = [row[0] for row in cursor.fetchall()]
    conn.close()
    return jsonify(results)

@app.route('/get_packaging_items', methods=['GET'])
def get_packaging_items():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT DISTINCT item FROM packaging_materials ORDER BY item COLLATE NOCASE')
    results = [row[0] for row in cursor.fetchall()]
    conn.close()
    return jsonify(results)

@app.route('/get_latest_packaging_materials', methods=['GET'])
def get_latest_packaging_materials():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    cursor.execute('''
        UPDATE packaging_materials 
        SET total_value = (rate * qty_accept)
        WHERE total_value IS NULL AND rate IS NOT NULL AND qty_accept IS NOT NULL
    ''')
    
    cursor.execute('''
        UPDATE packaging_materials 
        SET amount_due = (total_value - amount_paid)
        WHERE amount_due IS NULL AND total_value IS NOT NULL AND amount_paid IS NOT NULL
    ''')
    
    conn.commit()
    
    cursor.execute('SELECT * FROM packaging_materials ORDER BY id DESC LIMIT 5')
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/get_next_packaging_tag_sequence', methods=['GET'])
def get_next_packaging_tag_sequence():
    vendor_prefix = request.args.get('vendor_prefix')
    day_part = request.args.get('day_part')
    if not vendor_prefix or not day_part:
        return jsonify({'error': 'vendor_prefix and day_part are required'}), 400
    if '-' in vendor_prefix:
        formatted_prefix = vendor_prefix.strip()
    else:
        vp = vendor_prefix.strip()
        if len(vp) == 6:
            formatted_prefix = f'{vp[:3]}-{vp[3:]}'
        else:
            formatted_prefix = vp
    conn = get_db()
    cursor = conn.cursor()
    pattern = f'{formatted_prefix}-{day_part}-%'
    cursor.execute('SELECT item_tag FROM packaging_materials WHERE item_tag LIKE ? ORDER BY id DESC', (pattern,))
    results = cursor.fetchall()
    conn.close()
    if not results:
        return jsonify({'sequence': 1})
    for row in results:
        tag = row[0]
        if not tag: continue
        parts = tag.split('-')
        try:
            last_num = int(parts[-1])
            return jsonify({'sequence': last_num + 1})
        except (ValueError, TypeError):
            continue
    return jsonify({'sequence': 1})

@app.route('/delete_packaging_vendor', methods=['DELETE'])
def delete_packaging_vendor():
    password = request.json.get('password')
    if not password:
        return jsonify({'error': 'Password required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT password_hash FROM section_groups WHERE group_name = ?', ('inventory',))
    result = cursor.fetchone()
    conn.close()
    if not result or result[0] != password:
        return jsonify({'error': 'Invalid inventory password'}), 403
    name = request.json['name']
    if not name:
        return jsonify({'error': 'Vendor name is required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM packaging_vendors WHERE name = ?', (name,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})


@app.route('/get_b_grade_clients', methods=['GET'])
def get_b_grade_clients():
    page = request.args.get('page', type=int)
    if page is None:
        # Legacy behaviour: plain full list for the other screens.
        conn = get_db()
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute('SELECT id, name FROM b_grade_clients ORDER BY name COLLATE NOCASE')
        rows = cursor.fetchall()
        conn.close()
        return jsonify([{'id': r['id'], 'name': r['name']} for r in rows])

    result = _get_paginated_data(
        'b_grade_clients',
        page,
        request.args.get('limit', 50, type=int),
        search=request.args.get('search'),
        search_fields=['name'],
    )
    return jsonify(result)


@app.route('/delete_multiple_entries', methods=['DELETE'])
def delete_multiple_entries():
    table_name = request.json['table_name']
    ids = request.json['ids']
    if not ids:
        return jsonify({'deleted': 0})
    conn = get_db()
    cursor = conn.cursor()
    placeholders = ','.join('?' * len(ids))
    cursor.execute(f'DELETE FROM {table_name} WHERE id IN ({placeholders})', ids)
    conn.commit()
    conn.close()
    return jsonify({'deleted': cursor.rowcount})


@app.route('/count_by_date_range', methods=['GET'])
def count_by_date_range():
    """Preview how many rows a date-range delete would remove (admin dashboard)."""
    table_name = request.args.get('table_name')
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')

    if table_name not in ADMIN_TABLE_WHITELIST:
        return jsonify({'error': 'unknown table_name'}), 400
    if not start_date or not end_date:
        return jsonify({'error': 'start_date and end_date are required (yyyy-MM-dd)'}), 400

    conn = get_db()
    _register_iso_date(conn)
    cursor = conn.cursor()
    date_field = _control_date_sql(_table_columns(cursor, table_name))
    if not date_field:
        conn.close()
        return jsonify({'count': 0, 'date_field': None, 'note': 'table has no date column'})

    cursor.execute(
        f'SELECT COUNT(*) FROM {table_name} WHERE {date_field} >= ? AND {date_field} <= ?',
        (_to_iso_date(start_date), _to_iso_date(end_date)),
    )
    count = cursor.fetchone()[0]
    conn.close()
    return jsonify({'count': count, 'date_field': 'control_date'})


@app.route('/delete_by_date_range', methods=['POST', 'DELETE'])
def delete_by_date_range():
    """Delete every row of a dashboard table inside [start_date, end_date]."""
    payload = request.json or {}
    table_name = payload.get('table_name')
    start_date = payload.get('start_date')
    end_date = payload.get('end_date')

    if table_name not in ADMIN_TABLE_WHITELIST:
        return jsonify({'error': 'unknown table_name'}), 400
    if not start_date or not end_date:
        return jsonify({'error': 'start_date and end_date are required (yyyy-MM-dd)'}), 400

    conn = get_db()
    _register_iso_date(conn)
    cursor = conn.cursor()
    date_field = _control_date_sql(_table_columns(cursor, table_name))
    if not date_field:
        conn.close()
        return jsonify({'deleted': 0, 'date_field': None, 'note': 'table has no date column'})

    cursor.execute(
        f'DELETE FROM {table_name} WHERE {date_field} >= ? AND {date_field} <= ?',
        (_to_iso_date(start_date), _to_iso_date(end_date)),
    )
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    return jsonify({'deleted': deleted, 'date_field': 'control_date'})

@app.route('/insert_lmd_data', methods=['POST'])
def insert_lmd_data():
    row = request.json

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        INSERT INTO lmd_data (
            client_name,
            po_number,
            vehicle_number,
            driver_name,
            client_location,
            vehicle_type,
            booking_person,
            km,
            price_per_km,
            extra_expenses,
            reason,
            total_amount,
            payment_status,
            mode_of_payment,
            amount_paid,
            amount_due,
            date,
            time,
            ctrl_date,
            gate_number
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        row.get('client_name'),
        row.get('po_number'),
        row.get('vehicle_number'),
        row.get('driver_name'),
        row.get('client_location'),
        row.get('vehicle_type'),
        row.get('booking_person'),
        row.get('km'),
        row.get('price_per_km'),
        row.get('extra_expenses'),
        row.get('reason'),
        row.get('total_amount'),
        row.get('payment_status'),
        row.get('mode_of_payment'),
        row.get('amount_paid'),
        row.get('amount_due'),
        row.get('date'),
        row.get('time'),
        row.get('ctrl_date'),
        row.get('gate_number')
    ))

    conn.commit()
    last_id = cursor.lastrowid
    conn.close()

    return jsonify({'id': last_id})


@app.route('/insert_fmd_data', methods=['POST'])
def insert_fmd_data():
    row = request.json
    conn = get_db()
    cursor = conn.cursor()

    # gate_number is OPTIONAL (frontend blank => null)
    gate_number = row.get('gate_number')
    gate_number_int = None
    if gate_number is not None and str(gate_number).strip() != '':
        try:
            gate_number_int = int(gate_number)
        except (TypeError, ValueError):
            gate_number_int = None

    cursor.execute(
        'INSERT INTO fmd_data (vendor_name, vendor_location, vehicle_number, driver_name, po_number, items, vehicle_type, booking_person, km, price_per_km, extra_expenses, reason, total_amount, payment_status, mode_of_payment, amount_paid, amount_due, gate_number, date, time, ctrl_date) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
            row['vendor_name'],
            row['vendor_location'],
            row['vehicle_number'],
            row['driver_name'],
            row['po_number'],
            row['items'],
            row['vehicle_type'],
            row['booking_person'],
            row['km'],
            row['price_per_km'],
            row['extra_expenses'],
            row['reason'],
            row['total_amount'],
            row['payment_status'],
            row['mode_of_payment'],
            row['amount_paid'],
            row['amount_due'],
            gate_number_int,
            row['date'],
            row['time'],
            row.get('ctrl_date'),
        )
    )


    # DEBUG: ensure placeholders count equals provided params
    # (helps catch "X values for Y columns" quickly)
    conn.commit()
    conn.close()
    return jsonify({'id': cursor.lastrowid})

# @app.route('/get_all_lmd_data', methods=['GET'])
# def get_all_lmd_data():
#     page = request.args.get('page', 1, type=int)
#     per_page = request.args.get('limit', 20, type=int)
#     start_date = request.args.get('start_date')
#     end_date = request.args.get('end_date')
#     search = request.args.get('search')
    
#     result = _get_paginated_data('lmd_data', page, per_page, start_date, end_date, search)
#     return jsonify(result)

@app.route('/get_all_lmd_data', methods=['GET'])
def get_all_lmd_data():
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    search = request.args.get('search')
    page = request.args.get('page', type=int)

    if page is not None:
        # Admin dashboard: paginated envelope with date + text search.
        result = _get_paginated_data(
            'lmd_data',
            page,
            request.args.get('limit', 50, type=int),
            start_date=start_date,
            end_date=end_date,
            search=search,
            search_fields=[
                'client_name', 'po_number', 'vehicle_number', 'driver_name',
                'client_location', 'booking_person', 'gate_number',
                'payment_status', 'mode_of_payment',
            ],
        )
        return jsonify(result)

    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    query = "SELECT * FROM lmd_data WHERE 1=1"
    params = []

    if start_date:
        query += " AND date >= ?"
        params.append(start_date)

    if end_date:
        query += " AND date <= ?"
        params.append(end_date)

    if search:
        query += " AND (client_name LIKE ? OR po_number LIKE ?)"
        params.extend([f"%{search}%", f"%{search}%"])

    query += " ORDER BY id DESC"

    cursor.execute(query, params)
    data = [dict(row) for row in cursor.fetchall()]
    conn.close()

    return jsonify(data)

    
@app.route('/get_latest_lmd_data', methods=['GET'])
def get_latest_lmd_data():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM lmd_data ORDER BY id DESC LIMIT 10')
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/get_all_fmd_data', methods=['GET'])
def get_all_fmd_data():
    page = request.args.get('page', type=int)

    if page is not None:
        # Admin dashboard: paginated envelope with date + text search.
        result = _get_paginated_data(
            'fmd_data',
            page,
            request.args.get('limit', 50, type=int),
            start_date=request.args.get('start_date'),
            end_date=request.args.get('end_date'),
            search=request.args.get('search'),
            search_fields=[
                'vendor_name', 'vendor_location', 'vehicle_number', 'driver_name',
                'po_number', 'items', 'booking_person', 'gate_number',
                'payment_status', 'mode_of_payment',
            ],
        )
        return jsonify(result)

    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    # Ensure gate_number exists even for old rows that were inserted before migration
    cursor.execute(
        'SELECT * FROM fmd_data ORDER BY id DESC'
    )
    rows = cursor.fetchall()
    conn.close()

    results = [dict(row) for row in rows]

    # Safety: if gate_number column is missing in older db, add it as null in response
    if results and 'gate_number' not in results[0]:
        for r in results:
            r['gate_number'] = None
    return jsonify(results)

@app.route('/get_latest_fmd_data', methods=['GET'])
def get_latest_fmd_data():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM fmd_data ORDER BY id DESC LIMIT 10')
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/get_all_purchases', methods=['GET'])
def get_all_purchases():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('limit', 20, type=int)
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    search = request.args.get('search')
    result = _get_paginated_data('purchases', page, per_page, start_date, end_date, search)
    _add_po_advance(result.get('data') if isinstance(result, dict) else None)
    return jsonify(result)


def _add_po_advance(rows):
    """Purchase rows get the PO's advance payment (it is saved on the PO, not on the
    purchase entry) - amount due = total - amount paid - advance (PO)."""
    if not rows:
        return
    pos = sorted({str(r.get('po_number')).strip() for r in rows if isinstance(r, dict) and r.get('po_number') not in (None, '')})
    adv = {}
    if pos:
        conn = get_db()
        try:
            for i in range(0, len(pos), 500):
                part = pos[i:i + 500]
                for po, a in conn.execute(
                        f"SELECT TRIM(po_number), MAX(COALESCE(advanced_payment, 0)) FROM generated_pos "
                        f"WHERE TRIM(po_number) IN ({','.join('?' * len(part))}) GROUP BY TRIM(po_number)", part):
                    adv[po] = _num(a)
        except sqlite3.OperationalError:
            pass
        finally:
            conn.close()
    for r in rows:
        if isinstance(r, dict):
            r['advance_payment_po'] = adv.get(str(r.get('po_number') or '').strip(), 0.0)

@app.route('/get_all_packaging_materials', methods=['GET'])
def get_all_packaging_materials():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('limit', 20, type=int)
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    search = request.args.get('search')
    result = _get_paginated_data('packaging_materials', page, per_page, start_date, end_date, search)
    return jsonify(result)


@app.route('/get_latest_purchases', methods=['GET'])
def get_latest_purchases():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    cursor.execute('''
        UPDATE purchases
        SET amount_due = (amount_of_accepted - amount_paid)
        WHERE amount_due IS NULL
          AND amount_of_accepted IS NOT NULL
          AND amount_paid IS NOT NULL
    ''')

    conn.commit()

    cursor.execute(
        'SELECT * FROM purchases ORDER BY id DESC LIMIT 5'
    )

    rows = cursor.fetchall()
    conn.close()

    results = [dict(row) for row in rows]

    return jsonify(results)





@app.route('/get_all_stock_updates', methods=['GET'])
def get_all_stock_updates():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('limit', 20, type=int)
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    search = request.args.get('search')
    
    result = _get_paginated_data('stock_updates', page, per_page, start_date, end_date, search)
    return jsonify(result)



@app.route('/get_all_b_grade_sales', methods=['GET'])
def get_all_b_grade_sales():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('limit', 20, type=int)
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    search = request.args.get('search')
    
    result = _get_paginated_data('b_grade_sales', page, per_page, start_date, end_date, search
    )
    
    return jsonify(result)


@app.route('/get_all_sales', methods=['GET'])
def get_all_sales():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('limit', 20, type=int)
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    search = request.args.get('search')
    
    result = _get_paginated_data('sales', page, per_page, start_date, end_date, search)
    return jsonify(result)


@app.route('/get_sales_for_date', methods=['GET'])
def get_sales_for_date():
    date = request.args.get('date')
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('limit', 1000, type=int)  # Increased default
    search = request.args.get('search')
    if not date:
        return jsonify({'error': 'date parameter required (yyyy-MM-dd)'}), 400
    result = _get_paginated_data(
        'sales',
        page=page,
        per_page=per_page,
        start_date=date,
        end_date=date,
        search=search
    )
    return jsonify(result)

@app.route('/get_sales_for_date_all', methods=['GET'])
def get_sales_for_date_all():
    date = request.args.get('date')
    if not date:
        return jsonify({'error': 'date parameter required (yyyy-MM-dd)'}), 400
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM sales WHERE date = ? ORDER BY id DESC', (date,))
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify({'data': results, 'total': len(results), 'has_more': False})


@app.route('/get_waitlisted_sales', methods=['GET'])
def get_waitlisted_sales():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM sales_waitlist ORDER BY id DESC LIMIT 10')
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/get_latest_sales', methods=['GET'])
def get_latest_sales():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM sales ORDER BY id DESC LIMIT 10')
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

def safe_float(val):
    if val is None:
        return 0.0
    try:
        return float(val)
    except (ValueError, TypeError):
        return 0.0

@app.route('/insert_sale', methods=['POST'])
def insert_sale():
    row = _fix_sale_amounts(dict(request.json or {}))  # grams -> kg for the amount
    so_number = row.get('po_number')  # SO number used as po_number
    item_name = row.get('item')
    sale_qty = safe_float(row.get('quantity', 0))
    
    conn = get_db()
    cursor = conn.cursor()
    
    try:
        # Calculate numeric fields safely
        amount_paid = safe_float(row.get('amount_paid'))
        amount_due = safe_float(row.get('amount_due'))
        rate = safe_float(row.get('rate'))
        total_value = safe_float(row.get('total_value'))
        quantity = safe_float(row.get('quantity'))
        pcs = safe_float(row.get('pcs'))
        
        # 1. Insert sale record
        query = '''INSERT INTO sales
                   (item, clint, po_number, quantity, unit, pcs, date, time, item_tag, payment_status, mode_of_payment, amount_paid, amount_due, rate, total_value)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'''
        params = (
            row.get('item'),
            row.get('clint'),
            row.get('po_number'),
            quantity,
            row.get('unit'),
            pcs,
            row.get('date'),
            row.get('time'),
            row.get('item_tag'),
            row.get('payment_status', 'Unpaid'),
            row.get('mode_of_payment'),
            amount_paid,
            amount_due,
            rate,
            total_value
        )
        cursor.execute(query, params)
        sale_id = cursor.lastrowid
        _set_sale_class(cursor, sale_id, row)
        
        so_updated = False
        # 2. Update SO item dispatched quantities (optional - only if SO data present)
        if so_number and item_name and sale_qty > 0:
            try:
                # Find matching SO item
                cursor.execute('''
                    SELECT item.id FROM so_items item 
                    JOIN generated_sos so ON item.so_id = so.id 
                    WHERE so.so_number = ? AND item.item_name = ? AND item.dispatch_status = 'pending'
                    LIMIT 1
                ''', (so_number, item_name))
                so_item_row = cursor.fetchone()
                
                if so_item_row:
                    so_item_id = so_item_row[0]
                    cursor.execute('''
                        UPDATE so_items 
                        SET dispatched_qty_kg = dispatched_qty_kg + ?,
                            dispatched_qty_pcs = COALESCE(dispatched_qty_pcs, 0) + ?,
                            dispatch_status = CASE 
                                WHEN quantity_kg <= dispatched_qty_kg + ? AND quantity_pcs <= COALESCE(dispatched_qty_pcs, 0) + ?
                                THEN 'completed' ELSE 'pending' END
                        WHERE id = ?
                    ''', (sale_qty, pcs, sale_qty, pcs, so_item_id))
                    so_updated = True
            except Exception as so_error:
                print(f"SO update failed (non-critical): {so_error}")
        
        conn.commit()
        return jsonify({'id': sale_id, 'so_updated': so_updated})
        
    except Exception as e:
        conn.rollback()
        print(f"Insert sale error: {e}")
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/update_so_item_dispatch', methods=['POST'])
def update_so_item_dispatch():
    """Manual dispatch update for edge cases"""
    data = request.json
    so_item_id = data['so_item_id']
    qty_kg = data.get('qty_kg', 0)
    qty_pcs = data.get('qty_pcs', 0)
    
    conn = get_db()
    cursor = conn.cursor()
    
    try:
        cursor.execute('''
            UPDATE so_items 
            SET dispatched_qty_kg = dispatched_qty_kg + ?,
                dispatched_qty_pcs = COALESCE(dispatched_qty_pcs, 0) + ?,
                dispatch_status = CASE 
                    WHEN quantity_kg <= dispatched_qty_kg + ? AND quantity_pcs <= COALESCE(dispatched_qty_pcs, 0) + ?
                    THEN 'completed' ELSE 'pending' END
            WHERE id = ? AND dispatch_status = 'pending'
        ''', (qty_kg, qty_pcs, qty_kg, qty_pcs, so_item_id))
        
        updated = cursor.rowcount
        conn.commit()
        return jsonify({'updated': updated > 0})
        
    except Exception as e:
        conn.rollback()
        return jsonify({'error': str(e)}), 500
    finally:
        conn.close()

@app.route('/insert_sale_to_waitlist', methods=['POST'])
def insert_sale_to_waitlist():
    row = request.json
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT INTO sales_waitlist (item, clint, po_number, quantity, unit, pcs, item_tag) VALUES (?, ?, ?, ?, ?, ?, ?)', (row.get('item'), row.get('clint'), row.get('po_number'), row.get('quantity'), row.get('unit'), row.get('pcs'), row.get('item_tag')))
    conn.commit()
    conn.close()
    return jsonify({'id': cursor.lastrowid})

@app.route('/get_purchased_tags_for_item', methods=['GET'])
def get_purchased_tags_for_item():
    """Item tags of an item that can still be in stock, for new entries.
    ?item_name&date=yyyy-MM-dd (default today)&for_stock=1 (Stock Update)&all=1 (every tag).
    A tag stops being offered once a stock update of the item is made without it:
    tags offered = tags in the item's last stock update before the date (on or before
    it, for other screens) + tags of purchases with CTRL date on or after that stock
    date (arrived after the count). Entries made earlier keep their tags."""
    item_name = request.args.get('item_name')
    conn = _report_conn()
    cursor = conn.cursor()
    try:
        _canon, _aliases = _load_item_catalog(cursor)
        keys = sorted(_keys_for_item(_resolve_item(item_name, _canon, _aliases) or item_name, _aliases))  # every spelling of the item
        ph = ','.join('?' * len(keys))
        cursor.execute(f"SELECT item_tag, MAX(COALESCE(NULLIF(ctrl_date, ''), date)) FROM purchases WHERE norm_item(item) IN ({ph}) "
                       "AND item_tag IS NOT NULL AND TRIM(item_tag) <> '' GROUP BY item_tag ORDER BY item_tag", keys)
        tags = [(str(t).strip(), str(d or '')[:10]) for t, d in cursor.fetchall()]
        if str(request.args.get('all', '')).lower() in ('1', 'true', 'yes'):
            return jsonify(sorted({t for t, _ in tags}, key=str.lower))
        day = _to_iso_date(request.args.get('date')) or _ist_now().strftime('%Y-%m-%d')
        strict = str(request.args.get('for_stock', '')).lower() in ('1', 'true', 'yes')
        cursor.execute(f"SELECT MAX(date) FROM stock_updates WHERE norm_item(item) IN ({ph}) AND date {'<' if strict else '<='} ?",
                       (*keys, day))
        last = (cursor.fetchone() or [None])[0]
        if not last:
            return jsonify(sorted({t for t, _ in tags}, key=str.lower))  # no stock update yet: all tags
        cursor.execute(f"SELECT a_grade_tags, b_grade_tags, c_grade_tags, ungraded_tags, dump_tags FROM stock_updates "
                       f"WHERE norm_item(item) IN ({ph}) AND date = ?", (*keys, last))
        in_stock = set()
        for row in cursor.fetchall():
            for raw in row:
                try:
                    lst = json.loads(raw) if isinstance(raw, str) and raw.strip() else []
                except ValueError:
                    lst = []
                for e in lst if isinstance(lst, list) else []:
                    if isinstance(e, dict) and str(e.get('tag') or '').strip():
                        in_stock.add(str(e['tag']).strip().lower())
        out = sorted({t for t, d in tags if t.lower() in in_stock or (d and d >= last)}, key=str.lower)
        return jsonify(out)
    finally:
        conn.close()

@app.route('/delete_waitlisted_sale', methods=['DELETE'])
def delete_waitlisted_sale():
    id = request.json['id']
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM sales_waitlist WHERE id = ?', (id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})


@app.route('/get_all_rejection_received', methods=['GET'])
def get_all_rejection_received():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('limit', 20, type=int)
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    search = request.args.get('search')

    result = _get_paginated_data(
        'rejection_received',
        page,
        per_page,
        start_date,
        end_date,
        search
    )

    return jsonify(result)


@app.route('/get_latest_rejection_received', methods=['GET'])
def get_latest_rejection_received():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM rejection_received ORDER BY id DESC LIMIT 10')
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/insert_rejection_received', methods=['POST'])
def insert_rejection_received():
    row = request.json
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT INTO rejection_received (client_name, item, po_number, item_tag, quantity, unit, pcs, sample_quantity, reason, date, time, ctrl_date) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (row.get('client_name'), row.get('item'), row.get('po_number'), row.get('item_tag'), row.get('quantity'), row.get('unit'), row.get('pcs'), row.get('sample_quantity'), row.get('reason'), row.get('date'), row.get('time'), row.get('ctrl_date')))
    conn.commit()
    conn.close()
    return jsonify({'id': cursor.lastrowid})


@app.route('/get_all_vendor_rejections', methods=['GET'])
def get_all_vendor_rejections():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('limit', 20, type=int)
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    search = request.args.get('search')

    result = _get_paginated_data(
        'vendor_rejections',
        page,
        per_page,
        start_date,
        end_date,
        search
    )

    return jsonify(result)


@app.route('/get_latest_vendor_rejections', methods=['GET'])
def get_latest_vendor_rejections():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM vendor_rejections ORDER BY id DESC LIMIT 10')
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/insert_vendor_rejection', methods=['POST'])
def insert_vendor_rejection():
    row = request.json
    conn = get_db()
    cursor = conn.cursor()

    # ctrl_date is coming from frontend (vendor_rejection.dart)
    cursor.execute(
        'INSERT INTO vendor_rejections (item, vendor, po_number, quantity_sent, unit, pcs, date, time, ctrl_date, item_tag) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
            row.get('item'),
            row.get('vendor'),
            row.get('po_number'),
            row.get('quantity_sent'),
            row.get('unit'),
            row.get('pcs'),
            row.get('date') or datetime.now().strftime('%Y-%m-%d'),  # submission date
            row.get('time'),
            row.get('ctrl_date'),
            (str(row.get('item_tag') or '').strip() or None),
        ),
    )

    conn.commit()
    conn.close()
    return jsonify({'id': cursor.lastrowid})


@app.route('/get_all_dump_sales', methods=['GET'])
def get_all_dump_sales():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('limit', 20, type=int)
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    search = request.args.get('search')

    result = _get_paginated_data(
        'dump_sales',
        page,
        per_page,
        start_date,
        end_date,
        search
    )

    return jsonify(result)

@app.route('/get_latest_dump_sales', methods=['GET'])
def get_latest_dump_sales():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM dump_sales ORDER BY id DESC LIMIT 10')
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/insert_dump_sale', methods=['POST'])
def insert_dump_sale():
    row = request.json
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT INTO dump_sales (item, quantity, unit, pcs, item_tag, date, time) VALUES (?, ?, ?, ?, ?, ?, ?)', (row.get('item'), row.get('quantity'), row.get('unit'), row.get('pcs'), row.get('item_tag'), row.get('date'), row.get('time')))
    conn.commit()
    conn.close()
    return jsonify({'id': cursor.lastrowid})


@app.route('/get_all_mandi_resales', methods=['GET'])
def get_all_mandi_resales():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('limit', 20, type=int)
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    search = request.args.get('search')

    result = _get_paginated_data(
        'mandi_resales',
        page,
        per_page,
        start_date,
        end_date,
        search
    )

    return jsonify(result)


@app.route('/insert_mandi_resale', methods=['POST'])
def insert_mandi_resale():
    row = request.json or {}
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT INTO mandi_resales (item, quantity, unit, pcs, item_tag, date, time) VALUES (?, ?, ?, ?, ?, ?, ?)', (row.get('item'), row.get('quantity'), row.get('unit'), row.get('pcs'), row.get('item_tag'), row.get('date'), row.get('time')))
    new_id = cursor.lastrowid
    _set_mandi_rate(cursor, new_id, row)
    conn.commit()
    conn.close()
    return jsonify({'id': new_id})


def _setup_mandi_rate_columns():
    conn = get_db()
    try:
        for col in ('rate', 'total_value'):
            try:
                conn.execute(f'ALTER TABLE mandi_resales ADD COLUMN {col} REAL')
            except sqlite3.OperationalError:
                pass  # already there
        conn.commit()
    finally:
        conn.close()


def _mandi_amount(qty, unit, rate):
    """Rate per kg (per piece when the quantity is in pieces); grams / 1000."""
    r = _num(rate)
    if r <= 0:
        return None
    return round(_rate_qty(qty, unit) * r, 2)


def _set_mandi_rate(cursor, rid, row):
    """Mandi resale rate is optional - it can be filled in later (edit)."""
    rate = row.get('rate')
    rate = None if rate in (None, '') or _num(rate) <= 0 else _num(rate)
    cursor.execute('UPDATE mandi_resales SET rate = ?, total_value = ? WHERE id = ?',
                   (rate, _mandi_amount(row.get('quantity'), row.get('unit'), rate) if rate else None, rid))

@app.route('/get_latest_mandi_resales', methods=['GET'])
def get_latest_mandi_resales():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM mandi_resales ORDER BY id DESC LIMIT 5')
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/get_latest_stock_updates', methods=['GET'])
def get_latest_stock_updates():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM stock_updates ORDER BY id DESC LIMIT 5')
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/get_po_number_by_tag', methods=['GET'])
def get_po_number_by_tag():
    item_name = request.args.get('item_name')
    tag = request.args.get('tag')
    if not item_name or not tag:
        return jsonify({'error': 'item_name and tag are required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT po_number FROM purchases WHERE item = ? AND item_tag = ? ORDER BY id DESC LIMIT 1', (item_name, tag))
    result = cursor.fetchone()
    conn.close()
    if result:
        return jsonify({'po_number': result[0]})
    else:
        return jsonify({'po_number': None})

# @app.route('/insert_stock_update', methods=['POST'])
# def insert_stock_update():
#     row = request.json
#     conn = get_db()
#     cursor = conn.cursor()
#     cursor.execute('INSERT INTO stock_updates (item, a_grade_qty, a_grade_unit, pcs_a_grade, b_grade_qty, b_grade_unit, pcs_b_grade, c_grade_qty, c_grade_unit, pcs_c_grade, ungraded_qty, ungraded_unit, pcs_ungraded, dump_qty, dump_unit, pcs_dump, total_qty, date, time, po_number, a_grade_tags, b_grade_tags, c_grade_tags, ungraded_tags, dump_tags) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (row.get('item'), row.get('a_grade_qty'), row.get('a_grade_unit'), row.get('pcs_a_grade'), row.get('b_grade_qty'), row.get('b_grade_unit'), row.get('pcs_b_grade'), row.get('c_grade_qty'), row.get('c_grade_unit'), row.get('pcs_c_grade'), row.get('ungraded_qty'), row.get('ungraded_unit'), row.get('pcs_ungraded'), row.get('dump_qty'), row.get('dump_unit'), row.get('pcs_dump'), row.get('total_qty'), row.get('date'), row.get('time'), row.get('po_number'), row.get('a_grade_tags'), row.get('b_grade_tags'), row.get('c_grade_tags'), row.get('ungraded_tags'), row.get('dump_tags')))
#     conn.commit()
#     conn.close()
#     return jsonify({'id': cursor.lastrowid})

@app.route('/insert_stock_update', methods=['POST'])
def insert_stock_update():

    row = request.json

    item = row.get("item")

    # Receive JSON strings from frontend
    a_tags_json = row.get("a_grade_tags", "[]")
    b_tags_json = row.get("b_grade_tags", "[]")
    c_tags_json = row.get("c_grade_tags", "[]")
    ungraded_tags_json = row.get("ungraded_tags", "[]")
    dump_tags_json = row.get("dump_tags", "[]")

    # Convert JSON strings to lists for calculation
    a_tags = json.loads(a_tags_json)
    b_tags = json.loads(b_tags_json)
    c_tags = json.loads(c_tags_json)
    ungraded_tags = json.loads(ungraded_tags_json)
    dump_tags = json.loads(dump_tags_json)

    def calculate(tags):
        qty = 0.0
        pcs = 0.0
        po_numbers = set()

        for tag in tags:
            try:
                qty += float(tag.get("qty", 0) or 0)
            except:
                pass

            try:
                pcs += float(tag.get("pcs", 0) or 0)
            except:
                pass

            po = str(tag.get("po", "")).strip()
            if po:
                po_numbers.add(po)

        return qty, pcs, po_numbers

    qtyA, pcsA, poA = calculate(a_tags)
    qtyB, pcsB, poB = calculate(b_tags)
    qtyC, pcsC, poC = calculate(c_tags)
    qtyU, pcsU, poU = calculate(ungraded_tags)
    qtyD, pcsD, poD = calculate(dump_tags)

    total_qty = qtyA + qtyB + qtyC + qtyU + qtyD

    po_number = ", ".join(sorted(poA | poB | poC | poU | poD))

    now = datetime.now()
    date = now.strftime("%Y-%m-%d")
    time = now.strftime("%I:%M %p")
    # The screen may send an earlier date to add stock missed on that day
    # (never a future date).
    picked = _to_iso_date(row.get("date"))
    if picked and picked <= date:
        date = picked

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        INSERT INTO stock_updates (
            item,
            a_grade_qty,
            a_grade_unit,
            pcs_a_grade,
            b_grade_qty,
            b_grade_unit,
            pcs_b_grade,
            c_grade_qty,
            c_grade_unit,
            pcs_c_grade,
            ungraded_qty,
            ungraded_unit,
            pcs_ungraded,
            dump_qty,
            dump_unit,
            pcs_dump,
            total_qty,
            date,
            time,
            po_number,
            a_grade_tags,
            b_grade_tags,
            c_grade_tags,
            ungraded_tags,
            dump_tags
        )
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        item,

        qtyA, "Kg", pcsA,
        qtyB, "Kg", pcsB,
        qtyC, "Kg", pcsC,
        qtyU, "Kg", pcsU,
        qtyD, "Kg", pcsD,

        total_qty,
        date,
        time,
        po_number,

        # Original JSON strings
        a_tags_json,
        b_tags_json,
        c_tags_json,
        ungraded_tags_json,
        dump_tags_json
    ))

    conn.commit()
    stock_id = cursor.lastrowid
    conn.close()

    return jsonify({
        "success": True,
        "id": stock_id
    })




@app.route('/get_single_value', methods=['GET'])
def get_single_value():
    table = request.args.get('table')
    column = request.args.get('column')
    where = request.args.get('where')
    # Parse where_args from where_args[0], where_args[1], etc.
    where_args = []
    i = 0
    while f'where_args[{i}]' in request.args:
        where_args.append(request.args.get(f'where_args[{i}]'))
        i += 1
    conn = get_db()
    cursor = conn.cursor()
    query = f'SELECT SUM({column}) as total FROM {table}'
    if where:
        query += f' WHERE {where}'
    cursor.execute(query, where_args)
    result = cursor.fetchone()
    conn.close()
    return jsonify({'total': result[0] if result and result[0] else 0.0})

@app.route('/get_stock_update_total_for_date', methods=['GET'])
def get_stock_update_total_for_date():
    item = request.args.get('item')
    chosen_date = request.args.get('chosen_date')
    if not item or not chosen_date:
        return jsonify({'error': 'item and chosen_date are required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT SUM(a_grade_qty + b_grade_qty + c_grade_qty + ungraded_qty + dump_qty) as total FROM stock_updates WHERE item = ? AND date = ?', (item, chosen_date))
    result = cursor.fetchone()
    conn.close()
    return jsonify({'total': result[0] if result and result[0] else 0.0})


# @app.route('/get_admin_report_rows', methods=['GET'])
# def get_admin_report_rows():
#     """Single backend route that returns the AdminReport DataTable row for (item, chosen_date).

#     Query params:
#       - item: item name
#       - chosen_date: yyyy-MM-dd
#     """
#     item = request.args.get('item')
#     chosen_date = request.args.get('chosen_date')

#     if not item or not chosen_date:
#         return jsonify({'error': 'item and chosen_date are required'}), 400

#     # previousDate for stock_today (chosen_date - 1 day)
#     # SQLite query will just use previousDate string.
#     import datetime as _dt
#     try:
#         chosen_dt = _dt.datetime.strptime(chosen_date, '%Y-%m-%d').date()
#         previous_date = (chosen_dt - _dt.timedelta(days=1)).strftime('%Y-%m-%d')
#     except Exception:
#         return jsonify({'error': 'chosen_date must be yyyy-MM-dd'}), 400

#     conn = get_db()
#     cursor = conn.cursor()

#     def _sum(query, args):
#         cursor.execute(query, args)
#         row = cursor.fetchone()
#         if not row or row[0] is None:
#             return 0.0
#         try:
#             return float(row[0])
#         except Exception:
#             return 0.0

#     purchase_received = _sum(
#         'SELECT SUM(qty_receive) FROM purchases WHERE item = ? AND ctrl_date = ?',
#         (item, chosen_date),
#     )

#     rejection_received = _sum(
#         'SELECT SUM(quantity) FROM rejection_received WHERE item = ? AND ctrl_date = ?',
#         (item, chosen_date),
#     )

#     vendor_rejection = _sum(
#         'SELECT SUM(quantity_sent) FROM vendor_rejections WHERE item = ? AND date = ?',
#         (item, chosen_date),
#     )

#     sales_qty = _sum(
#         'SELECT SUM(quantity) FROM sales WHERE item = ? AND date = ?',
#         (item, chosen_date),
#     )

#     dump_sale_qty = _sum(
#         'SELECT SUM(quantity) FROM dump_sales WHERE item = ? AND date = ?',
#         (item, chosen_date),
#     )

#     mandi_resale_qty = _sum(
#         'SELECT SUM(quantity) FROM mandi_resales WHERE item = ? AND date = ?',
#         (item, chosen_date),
#     )

#     b_grade_sales_qty = _sum(
#         'SELECT SUM(quantity) FROM b_grade_sales WHERE item = ? AND date = ?',
#         (item, chosen_date),
#     )

#     stock_next_day = _sum(
#         'SELECT SUM(a_grade_qty + b_grade_qty + c_grade_qty + ungraded_qty + dump_qty) FROM stock_updates WHERE item = ? AND date = ?',
#         (item, chosen_date),
#     )

#     stock_today = _sum(
#         'SELECT SUM(a_grade_qty + b_grade_qty + c_grade_qty + ungraded_qty + dump_qty) FROM stock_updates WHERE item = ? AND date = ?',
#         (item, previous_date),
#     )

#     total_quantity = stock_today + purchase_received + rejection_received - vendor_rejection
#     total_sales = sales_qty + dump_sale_qty + mandi_resale_qty + b_grade_sales_qty
#     check_stock = total_quantity - total_sales - stock_next_day

#     rows = [
#         {
#             'date': chosen_date,
#             'iteam': item,  # NOTE: frontend uses this key (typo retained)
#             'stock_today': stock_today,
#             'stock_next_day': stock_next_day,
#             'purchase_received': purchase_received,
#             'rejection_received': rejection_received,
#             'vendor_rejection': vendor_rejection,
#             'sales': sales_qty,
#             'dump_sale': dump_sale_qty,
#             'mandi_resale': mandi_resale_qty,
#             'b_grade_sales': b_grade_sales_qty,
#             'total_quantity': total_quantity,
#             'total_sales': total_sales,
#             'check_stock': check_stock,
#         }
#     ]

#     conn.close()
#     return jsonify({'data': rows})



# =====================================================================
# ADMIN REPORT ENGINE
# ---------------------------------------------------------------------
# Everything the Admin Report needs lives in this block:
#   * unit conversion (g -> kg, pcs handling)               [fix 1]
#   * item spelling matching + "convert spelling" endpoints [fix 2]
#   * clear date names: report_date / next_date             [fix 3]
#   * automatic generation + auto-update of saved reports   [fix 4]
#   * papaya / pineapple reported and saved in pcs          [fix 5]
# =====================================================================
import re as _re
import threading as _threading
import difflib as _difflib

_REPORT_LOCK = _threading.RLock()

# ---------- units -----------------------------------------------------
_GRAM_UNITS = {'g', 'gm', 'gms', 'gr', 'grm', 'grms', 'gram', 'grams', 'gramme', 'grammes'}
_KG_UNITS = {'', 'kg', 'kgs', 'kilo', 'kilos', 'kilogram', 'kilograms'}
_PCS_UNITS = {'pc', 'pcs', 'piece', 'pieces', 'nos', 'no', 'number', 'numbers'}


def _norm_unit(unit):
    return _re.sub(r'\s+', '', str(unit or '')).lower().rstrip('.')


def _num(value):
    try:
        f = float(value)
        return f if f == f else 0.0  # NaN guard
    except (TypeError, ValueError):
        return 0.0


def _is_pcs_unit(unit):
    return _norm_unit(unit) in _PCS_UNITS


def _qty_to_kg(qty, unit):
    """Quantity converted to kg.
    g/gm/grams -> /1000, kg or blank -> as is, pcs -> 0 (a piece count has no
    weight). Any other unknown unit is treated as kg (same as before)."""
    u = _norm_unit(unit)
    q = _num(qty)
    if u in _GRAM_UNITS:
        return q / 1000.0
    if u in _PCS_UNITS:
        return 0.0
    return q


def _entry_pcs(qty, unit, pcs, kg_fallback):
    """Piece count of one entry.
    1. quantity entered with unit 'pcs'  -> that quantity
    2. otherwise the pcs column, if filled
    3. otherwise (only for pcs items: papaya/pineapple) the kg value."""
    if _is_pcs_unit(unit):
        return _num(qty)
    p = _num(pcs)
    if p > 0:
        return p
    if kg_fallback:
        return _qty_to_kg(qty, unit)
    return 0.0


# ---------- items -----------------------------------------------------
PCS_ITEM_KEYWORDS = ('papaya', 'pineapple')


def _norm_item(name):
    """'  Sweet  Potato ' -> 'sweet potato' (case and extra spaces ignored)."""
    return _re.sub(r'\s+', ' ', str(name or '').strip()).lower()


_PCS_CACHE = {'at': 0.0, 'map': {}}


def _pcs_setting_map():
    """{item_key: True/False} from Item Settings ("stock counted in pieces"), cached 30 s."""
    import time as _time
    if _time.time() - _PCS_CACHE['at'] > 30:
        m = {}
        try:
            conn = sqlite3.connect(db_path, timeout=10)
            try:
                for k, v in conn.execute('SELECT item_key, stock_in_pcs FROM item_settings WHERE stock_in_pcs IS NOT NULL'):
                    m[k] = bool(v)
            finally:
                conn.close()
        except sqlite3.Error:
            pass
        _PCS_CACHE['map'], _PCS_CACHE['at'] = m, _time.time()
    return _PCS_CACHE['map']


def _is_pcs_item(name):
    """Stock of this item is counted in pieces. Set per item in Item Settings
    (asked when an item is added); items not set yet use the old rule:
    papaya / pineapple in pieces, everything else in kg."""
    n = _norm_item(name)
    m = _pcs_setting_map()
    if n in m:
        return m[n]
    return any(k in n for k in PCS_ITEM_KEYWORDS)


# Tables the report reads from. date_col = the date the report filters on.
_REPORT_SOURCES = {
    'purchases':          {'date_col': 'ctrl_date', 'qty': 'qty_receive',   'unit': 'unit_receive', 'pcs': 'pcs_receive'},
    'rejection_received': {'date_col': 'ctrl_date', 'qty': 'quantity',      'unit': 'unit',         'pcs': 'pcs'},
    'vendor_rejections':  {'date_col': 'ctrl_date', 'qty': 'quantity_sent', 'unit': 'unit',         'pcs': 'pcs'},
    'sales':              {'date_col': 'date',      'qty': 'quantity',      'unit': 'unit',         'pcs': 'pcs'},
    'dump_sales':         {'date_col': 'date',      'qty': 'quantity',      'unit': 'unit',         'pcs': 'pcs'},
    'mandi_resales':      {'date_col': 'date',      'qty': 'quantity',      'unit': 'unit',         'pcs': 'pcs'},
    'b_grade_sales':      {'date_col': 'date',      'qty': 'quantity',      'unit': 'unit',         'pcs': 'pcs'},
}
_STOCK_GRADES = [
    ('a_grade_qty', 'a_grade_unit', 'pcs_a_grade'),
    ('b_grade_qty', 'b_grade_unit', 'pcs_b_grade'),
    ('c_grade_qty', 'c_grade_unit', 'pcs_c_grade'),
    ('ungraded_qty', 'ungraded_unit', 'pcs_ungraded'),
    ('dump_qty', 'dump_unit', 'pcs_dump'),
]
_ITEM_TABLES = list(_REPORT_SOURCES.keys()) + ['stock_updates']


def _src_date_sql(table, prefix=''):
    """Date a report source is counted on. Tables with a control date
    (purchase, rejection received, vendor return) use it, falling back to the
    entry date when it is empty; the others use their date."""
    col = _REPORT_SOURCES[table]['date_col'] if table in _REPORT_SOURCES else 'date'
    if col == 'ctrl_date':
        return f"COALESCE(NULLIF({prefix}ctrl_date, ''), {prefix}date)"
    return f'{prefix}{col}'

_REPORT_FIELDS = [
    'stock_today', 'stock_next_day', 'purchase_received', 'rejection_received',
    'vendor_rejection', 'sales', 'dump_sale', 'mandi_resale', 'b_grade_sales',
    'total_quantity', 'total_sales', 'check_stock',
]


def _report_conn(timeout=30):
    conn = sqlite3.connect(db_path, timeout=timeout)
    conn.create_function('norm_item', 1, _norm_item)
    return conn


def _load_item_catalog(cursor):
    """canon: {normalized name -> name in Admin item list (first/lowest id wins)}
    aliases: {normalized wrong spelling -> item name it belongs to}"""
    canon = {}
    cursor.execute('SELECT name FROM items WHERE name IS NOT NULL ORDER BY id')
    for (name,) in cursor.fetchall():
        k = _norm_item(name)
        if k and k not in canon:
            canon[k] = name
    aliases = {}
    try:
        cursor.execute('SELECT alias_key, item_name FROM item_aliases')
        aliases = {a: t for a, t in cursor.fetchall()}
    except sqlite3.OperationalError:
        pass
    return canon, aliases


def _resolve_item(name, canon, aliases):
    """Name as written in an entry -> item name from the Admin item list (or None)."""
    k = _norm_item(name)
    if not k:
        return None
    if k in canon:
        return canon[k]
    if k in aliases:
        return canon.get(_norm_item(aliases[k]))
    return None


def _keys_for_item(item_name, aliases):
    ck = _norm_item(item_name)
    keys = {ck}
    keys.update(a for a, t in aliases.items() if _norm_item(t) == ck)
    return keys


def _to_iso_date(value):
    """Accepts 'YYYY-MM-DD' (optionally with time), 'Tue, 29 Sep 2026 00:00:00 GMT',
    'DD-MM-YYYY' or 'DD/MM/YYYY'. Returns 'YYYY-MM-DD' or None."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    for fmt, part in (('%Y-%m-%d', s[:10]), ('%a, %d %b %Y %H:%M:%S GMT', s),
                      ('%d-%m-%Y', s[:10]), ('%d/%m/%Y', s[:10])):
        try:
            return datetime.strptime(part, fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return None


def _shift_date(iso_date, days):
    return (datetime.strptime(iso_date, '%Y-%m-%d') + timedelta(days=days)).strftime('%Y-%m-%d')


# ---------- report calculation ---------------------------------------
def _compute_admin_report(conn, item, report_date, keep_kg=False):
    """Report for one item on one day.
    report_date = the day picked on the Admin Report screen (YYYY-MM-DD).
    next_date   = report_date + 1 day; its stock update is the CLOSING stock.
    Flows (purchase, sales, rejections...) are taken on report_date."""
    cur = conn.cursor()
    canon, aliases = _load_item_catalog(cur)
    item_name = _resolve_item(item, canon, aliases) or item
    keys = sorted(_keys_for_item(item_name, aliases))
    placeholders = ','.join('?' * len(keys))
    next_date = _shift_date(report_date, 1)
    is_pcs_item = _is_pcs_item(item_name)
    settings = _item_settings_map(cur)
    # average weight of one piece: flows and opening use the report day,
    # the closing stock uses the next day
    w_day = _weight_on(cur, item_name, report_date, settings)
    w_next = _weight_on(cur, item_name, next_date, settings)
    entries = {}          # field -> list of (kg or None, pcs or None, weight)

    def measure(qty, unit, pcs_val):
        """(kg or None, pcs or None) as entered - None = not given in that unit."""
        q, p = _num(qty), _num(pcs_val)
        if _is_pcs_unit(unit):
            return None, (q if q > 0 else p)
        kg = _qty_to_kg(qty, unit) if q > 0 else None
        pcs = p if p > 0 else None
        if kg is None and pcs is None:
            return 0.0, 0.0      # empty line
        return kg, pcs

    def flow(table, field):
        cfg = _REPORT_SOURCES[table]
        cur.execute(
            f"SELECT {cfg['qty']}, {cfg['unit']}, {cfg['pcs']} FROM {table} "
            f"WHERE norm_item(item) IN ({placeholders}) AND {_src_date_sql(table)} = ?",
            (*keys, report_date),
        )
        entries[field] = [(*measure(q, u, p), w_day) for q, u, p in cur.fetchall()]

    def stock(day, field, w):
        cols = ', '.join(f'{q}, {u}, {p}' for q, u, p in _STOCK_GRADES)
        cur.execute(
            f"SELECT {cols} FROM stock_updates "
            f"WHERE norm_item(item) IN ({placeholders}) AND date = ?",
            (*keys, day),
        )
        rows = cur.fetchall()
        lst = []
        for row_ in rows:
            for i in range(0, len(_STOCK_GRADES) * 3, 3):
                qty, unit, pcs_val = row_[i:i + 3]
                kg, pcs = measure(qty, unit, pcs_val)
                if kg == 0.0 and pcs == 0.0:
                    continue
                lst.append((kg, pcs, w))
        entries[field] = lst
        return len(rows) > 0

    stock(report_date, 'stock_today', w_day)
    has_closing_stock = stock(next_date, 'stock_next_day', w_next)
    flow('purchases', 'purchase_received')
    flow('rejection_received', 'rejection_received')
    flow('vendor_rejections', 'vendor_rejection')
    flow('sales', 'sales')
    flow('dump_sales', 'dump_sale')
    # Dump marked in a purchase entry is NOT added here: that dump is already
    # in the dump of the stock update, so it would be counted twice.
    flow('mandi_resales', 'mandi_resale')
    flow('b_grade_sales', 'b_grade_sales')

    # Entries in pieces and entries in kg are only added together after
    # converting with the average weight per piece. When every entry of the day
    # is in the same unit, that unit is used and no weight is needed.
    all_e = [e for lst in entries.values() for e in lst]
    kg_ok = all(kg is not None or (pcs is not None and w) for kg, pcs, w in all_e)
    pcs_ok = all(pcs is not None or (kg is not None and w) for kg, pcs, w in all_e)
    preferred = 'pcs' if is_pcs_item else 'kg'
    if (preferred == 'kg' and kg_ok) or (preferred == 'pcs' and pcs_ok):
        unit_used = preferred
    elif preferred == 'kg' and pcs_ok:
        unit_used = 'pcs'
    elif preferred == 'pcs' and kg_ok:
        unit_used = 'kg'
    else:
        unit_used = preferred
    has_pcs_only = any(kg is None for kg, _p, _w in all_e)
    has_kg_only = any(pcs is None for _k, pcs, _w in all_e)
    mixed = has_pcs_only and has_kg_only
    weight_needed = []    # dates whose average weight is missing
    if not (kg_ok if unit_used == 'kg' else pcs_ok):
        for field, lst in entries.items():
            for kg, pcs, w in lst:
                if not w and ((unit_used == 'kg' and kg is None) or (unit_used == 'pcs' and pcs is None)):
                    d = next_date if field == 'stock_next_day' else report_date
                    if d not in weight_needed:
                        weight_needed.append(d)

    def total(field, want):
        s = 0.0
        for kg, pcs, w in entries[field]:
            if want == 'kg':
                s += kg if kg is not None else ((pcs or 0.0) * w if w else 0.0)
            else:
                s += pcs if pcs is not None else ((kg or 0.0) / w if w else 0.0)
        return s

    vals = {}
    for want, sfx in (('kg', ''), ('pcs', '_pcs')):
        v = {f: total(f, want) for f in entries}
        v['total_quantity'] = v['stock_today'] + v['purchase_received'] + v['rejection_received'] - v['vendor_rejection']
        v['total_sales'] = v['sales'] + v['dump_sale'] + v['mandi_resale'] + v['b_grade_sales']
        v['check_stock'] = v['total_quantity'] - v['total_sales'] - v['stock_next_day']
        vals.update({k + sfx: round(x, 3) for k, x in v.items()})
    kg_values = {k: vals[k] for k in _REPORT_FIELDS}
    pcs_values = {k + '_pcs': vals[k + '_pcs'] for k in _REPORT_FIELDS}

    # Reported in pieces: kg columns are blanked so the screen shows the pcs columns.
    if unit_used == 'pcs' and not keep_kg:
        kg_values = {k: 0 for k in kg_values}

    row = {
        'date': report_date,      # the picked date, always 'YYYY-MM-DD'
        'iteam': item_name,       # key name kept: the app reads 'iteam'
        'item': item_name,
        'is_pcs_item': unit_used == 'pcs',   # unit of this report
        'item_counted_in_pcs': is_pcs_item,  # Item Settings
        'unit': unit_used,
        'mixed_units': mixed,
        'needs_weight': bool(weight_needed),
        'weight_needed_dates': weight_needed,
        'has_closing_stock': has_closing_stock,
    }
    row.update(kg_values)
    row.update(pcs_values)
    return row


def _report_values_to_save(row):
    """Values stored in admin_report, in the unit of the report (row['unit'])."""
    suffix = '_pcs' if row['is_pcs_item'] else ''
    return {f: row[f + suffix] for f in _REPORT_FIELDS}


def _upsert_admin_report(conn, row):
    """Insert or update the saved report for (item, date). Returns (id, created)."""
    cur = conn.cursor()
    _, aliases = _load_item_catalog(cur)
    keys = sorted(_keys_for_item(row['item'], aliases))
    placeholders = ','.join('?' * len(keys))
    cur.execute(
        f'SELECT id FROM admin_report WHERE date = ? AND norm_item(item) IN ({placeholders}) ORDER BY id',
        (row['date'], *keys),
    )
    ids = [r[0] for r in cur.fetchall()]
    values = _report_values_to_save(row)
    cols = ', '.join(f'{f} = ?' for f in _REPORT_FIELDS)
    if ids:
        cur.execute(
            f'UPDATE admin_report SET item = ?, {cols} WHERE id = ?',
            (row['item'], *[values[f] for f in _REPORT_FIELDS], ids[0]),
        )
        if len(ids) > 1:  # remove duplicates of the same item + date
            cur.execute(
                f"DELETE FROM admin_report WHERE id IN ({','.join('?' * (len(ids) - 1))})",
                ids[1:],
            )
        _set_report_unit(cur, ids[0], row)
        return ids[0], False
    cur.execute(
        f"INSERT INTO admin_report (date, item, {', '.join(_REPORT_FIELDS)}) "
        f"VALUES (?, ?, {', '.join('?' * len(_REPORT_FIELDS))})",
        (row['date'], row['item'], *[values[f] for f in _REPORT_FIELDS]),
    )
    new_id = cur.lastrowid
    _set_report_unit(cur, new_id, row)
    return new_id, True


def _queue_item_reports(cur, item, from_date=None):
    """A piece weight changed: recalculate the item's reports from the day
    before from_date (the weight is used until the next one is entered)."""
    k = _norm_item(item)
    d = _shift_date(from_date, -1) if from_date else '0000-00-00'
    cur.execute("INSERT INTO report_refresh_queue (source, item, day) SELECT 'admin_report', item, date FROM admin_report "
                "WHERE norm_item(item) = ? AND date >= ?", (k, d))
    cur.execute("INSERT INTO report_refresh_queue (source, item, day) SELECT 'stock_updates', item, date FROM stock_updates "
                "WHERE norm_item(item) = ? AND date >= ? GROUP BY date", (k, d))


def _set_report_unit(cur, rid, row):
    """Saved reports remember their unit (kg / pcs) and whether a piece weight
    was missing to add pieces and kg together."""
    try:
        cur.execute('UPDATE admin_report SET unit = ?, needs_weight = ? WHERE id = ?',
                    (row.get('unit'), 1 if row.get('needs_weight') else 0, rid))
    except sqlite3.OperationalError:
        pass


def _refresh_report(conn, item_name, report_date):
    """Recalculate a saved report. A missing report is created only when the
    closing stock (stock update of the next day) has been entered."""
    row = _compute_admin_report(conn, item_name, report_date)
    cur = conn.cursor()
    _, aliases = _load_item_catalog(cur)
    keys = sorted(_keys_for_item(row['item'], aliases))
    cur.execute(
        f"SELECT 1 FROM admin_report WHERE date = ? AND norm_item(item) IN ({','.join('?' * len(keys))}) LIMIT 1",
        (report_date, *keys),
    )
    if cur.fetchone() or row['has_closing_stock']:
        _upsert_admin_report(conn, row)


# ---------- automatic refresh ----------------------------------------
# SQLite triggers write every change of a report source table into
# report_refresh_queue (whatever route made the change). After each
# write request the queue is processed and the affected reports are
# regenerated / updated.
def _process_report_queue(timeout=30):
    with _REPORT_LOCK:
        conn = _report_conn(timeout=timeout)
        try:
            cur = conn.cursor()
            processed = 0
            while True:
                # lock the database for this batch so two server workers
                # never update the same report at the same time
                cur.execute('BEGIN IMMEDIATE')
                cur.execute('SELECT id, source, item, day FROM report_refresh_queue ORDER BY id LIMIT 2000')
                rows = cur.fetchall()
                if not rows:
                    conn.rollback()
                    break
                canon, aliases = _load_item_catalog(cur)
                targets = set()
                for _id, source, item, day in rows:
                    d = _to_iso_date(day)
                    item_name = _resolve_item(item, canon, aliases)
                    if not d or not item_name:
                        continue  # not an item from the Admin item list
                    targets.add((item_name, d))
                    if source == 'stock_updates':
                        # this stock is also the closing stock of the previous day
                        targets.add((item_name, _shift_date(d, -1)))
                for item_name, d in sorted(targets):
                    _refresh_report(conn, item_name, d)
                cur.execute('DELETE FROM report_refresh_queue WHERE id <= ?', (rows[-1][0],))
                conn.commit()
                processed += len(targets)
            return processed
        finally:
            conn.close()


def _process_report_queue_safe(timeout=10):
    try:
        _process_report_queue(timeout=timeout)
    except Exception as e:  # never break the main request
        print(f'⚠️ [admin_report] auto refresh failed: {e}')


def _create_report_triggers(cursor):
    sources = {t: (c['date_col'], [c['qty'], c['unit'], c['pcs']]) for t, c in _REPORT_SOURCES.items()}
    sources['stock_updates'] = ('date', [c for g in _STOCK_GRADES for c in g])
    for table, (date_col, value_cols) in sources.items():
        date_cols = ['ctrl_date', 'date'] if date_col == 'ctrl_date' else [date_col]
        watched = ', '.join(['item'] + date_cols + value_cols)
        new_day, old_day = _src_date_sql(table, 'NEW.'), _src_date_sql(table, 'OLD.')
        try:
            for suffix in ('ins', 'upd', 'del'):
                cursor.execute(f'DROP TRIGGER IF EXISTS trg_report_{table}_{suffix}')
            cursor.execute(f"""
                CREATE TRIGGER trg_report_{table}_ins AFTER INSERT ON {table}
                BEGIN
                    INSERT INTO report_refresh_queue (source, item, day) VALUES ('{table}', NEW.item, {new_day});
                END""")
            cursor.execute(f"""
                CREATE TRIGGER trg_report_{table}_upd AFTER UPDATE OF {watched} ON {table}
                BEGIN
                    INSERT INTO report_refresh_queue (source, item, day) VALUES ('{table}', OLD.item, {old_day});
                    INSERT INTO report_refresh_queue (source, item, day) VALUES ('{table}', NEW.item, {new_day});
                END""")
            cursor.execute(f"""
                CREATE TRIGGER trg_report_{table}_del AFTER DELETE ON {table}
                BEGIN
                    INSERT INTO report_refresh_queue (source, item, day) VALUES ('{table}', OLD.item, {old_day});
                END""")
        except sqlite3.OperationalError as e:
            print(f'⚠️ [admin_report] could not create triggers on {table}: {e}')


def _setup_report_automation():
    """Creates the helper tables + triggers, repairs old saved reports and,
    once, generates reports for all past days that have a closing stock."""
    with _REPORT_LOCK:
        conn = _report_conn()
        try:
            cur = conn.cursor()
            cur.execute('''CREATE TABLE IF NOT EXISTS item_aliases (
                alias_key TEXT PRIMARY KEY,
                alias_name TEXT,
                item_name TEXT NOT NULL,
                created_at TEXT)''')
            cur.execute('''CREATE TABLE IF NOT EXISTS report_refresh_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT, item TEXT, day TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP)''')
            cur.execute('CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT)')
            for col, typ in (('unit', 'TEXT'), ('needs_weight', 'INTEGER DEFAULT 0')):
                try:
                    cur.execute(f'ALTER TABLE admin_report ADD COLUMN {col} {typ}')
                except sqlite3.OperationalError:
                    pass  # already there
            _create_report_triggers(cur)

            # Repair dates saved as 'Tue, 29 Sep 2026 00:00:00 GMT' by the old code.
            cur.execute('SELECT id, date FROM admin_report')
            for rid, d in cur.fetchall():
                iso = _to_iso_date(d)
                if iso and iso != d:
                    cur.execute('UPDATE admin_report SET date = ? WHERE id = ?', (iso, rid))

            cur.execute("SELECT value FROM app_meta WHERE key = 'admin_report_backfill_v1'")
            if not cur.fetchone():
                # Recalculate every saved report and create the missing ones.
                cur.execute("INSERT INTO report_refresh_queue (source, item, day) SELECT 'admin_report', item, date FROM admin_report")
                cur.execute("INSERT INTO report_refresh_queue (source, item, day) SELECT 'stock_updates', item, date FROM stock_updates")
                cur.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('admin_report_backfill_v1', ?)",
                            (datetime.now().isoformat(timespec='seconds'),))
            cur.execute("SELECT value FROM app_meta WHERE key = 'mixed_units_v1'")
            if not cur.fetchone():
                # reports now add pieces and kg only through the average weight:
                # recalculate every saved report once
                cur.execute("INSERT INTO report_refresh_queue (source, item, day) SELECT 'admin_report', item, date FROM admin_report")
                cur.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('mixed_units_v1', ?)",
                            (datetime.now().isoformat(timespec='seconds'),))
            cur.execute("SELECT value FROM app_meta WHERE key = 'gram_amount_fix_v1'")
            if not cur.fetchone():
                # Sales / B-grade sales entered in grams were priced as if kg
                # (500 g x Rs 40 = Rs 20000). Recalculate those amounts once.
                for t in ('b_grade_sales', 'sales'):
                    cur.execute(f"SELECT id, quantity, unit, rate, amount_paid, payment_status FROM {t} "
                                f"WHERE LOWER(TRIM(unit)) IN ('g', 'gm', 'gms', 'gram', 'grams', 'ml') AND rate > 0")
                    for rid, q, u, rate, paid, status in cur.fetchall():
                        fixed = _fix_sale_amounts({'quantity': q, 'unit': u, 'rate': rate,
                                                   'amount_paid': paid, 'payment_status': status})
                        cur.execute(f'UPDATE {t} SET total_value = ?, amount_paid = ?, amount_due = ? WHERE id = ?',
                                    (fixed['total_value'], fixed['amount_paid'], fixed['amount_due'], rid))
                cur.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('gram_amount_fix_v1', ?)",
                            (datetime.now().isoformat(timespec='seconds'),))
            cur.execute("SELECT value FROM app_meta WHERE key = 'vendor_return_ctrl_date_v1'")
            if not cur.fetchone():
                # Vendor returns used to be counted on their (empty) entry date, so they
                # were missing from the report: recalculate the days they belong to.
                cur.execute(f"INSERT INTO report_refresh_queue (source, item, day) "
                            f"SELECT 'vendor_rejections', item, {_src_date_sql('vendor_rejections')} FROM vendor_rejections")
                cur.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('vendor_return_ctrl_date_v1', ?)",
                            (datetime.now().isoformat(timespec='seconds'),))
            conn.commit()
        finally:
            conn.close()
    _process_report_queue()


@app.after_request
def _refresh_reports_after_write(response):
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        _process_report_queue_safe()
    return response


# ---------- routes ----------------------------------------------------
@app.route('/get_admin_report_rows', methods=['GET'])
def get_admin_report_rows():
    """AdminReport row for selected item and date.
    Returns both KG and PCS calculations.
    The app sends the picked date as `chosen_date` (query parameter name kept
    unchanged). Inside, that date is `report_date`; the closing-stock day is
    `next_date` = report_date + 1."""
    item = request.args.get('item')
    picked = request.args.get('chosen_date')

    if not item or not picked:
        return jsonify({'error': 'item and chosen_date are required'}), 400

    try:
        report_date = datetime.strptime(picked.strip(), '%Y-%m-%d').strftime('%Y-%m-%d')
    except ValueError:
        return jsonify({'error': 'chosen_date must be yyyy-MM-dd'}), 400

    _process_report_queue_safe()
    conn = _report_conn()
    try:
        row = _compute_admin_report(conn, item, report_date)
    finally:
        conn.close()
    return jsonify({'data': [row]})


def _check_admin_key(key):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute('SELECT password_hash FROM section_groups WHERE group_name = ?', ('admin',))
        result = cur.fetchone()
    finally:
        conn.close()
    return bool(result) and result[0] == (key or '')


@app.route('/get_item_spelling_issues', methods=['GET'])
def get_item_spelling_issues():
    """Item names used in entries (stock update, purchase, sales ...) that are
    not written exactly as in the Admin item list.
    status: 'auto_matched' -> differs only in capitals/spaces, already counted in the report
            'converted'    -> mapped earlier with /convert_item_spelling
            'unmatched'    -> NOT counted in any report until converted
    ?only_unmatched=1 returns just the 'unmatched' ones."""
    only_unmatched = str(request.args.get('only_unmatched', '')).lower() in ('1', 'true', 'yes')
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        exact_names = set(canon.values())
        cur.execute('SELECT name FROM items')
        exact_names.update(r[0] for r in cur.fetchall())
        found = {}
        for table in _ITEM_TABLES:
            cur.execute(f"SELECT item, COUNT(*) FROM {table} WHERE item IS NOT NULL AND TRIM(item) != '' GROUP BY item")
            for name, cnt in cur.fetchall():
                if name in exact_names:
                    continue
                entry = found.setdefault(name, {'name': name, 'tables': {}, 'total_rows': 0})
                entry['tables'][table] = cnt
                entry['total_rows'] += cnt
        issues = []
        for name, entry in found.items():
            k = _norm_item(name)
            if k in canon:
                entry['status'], entry['matched_item'] = 'auto_matched', canon[k]
            elif k in aliases and _norm_item(aliases[k]) in canon:
                entry['status'], entry['matched_item'] = 'converted', canon[_norm_item(aliases[k])]
            else:
                entry['status'], entry['matched_item'] = 'unmatched', None
            entry['suggestions'] = [canon[s] for s in _difflib.get_close_matches(k, list(canon.keys()), n=3, cutoff=0.6)]
            if not only_unmatched or entry['status'] == 'unmatched':
                issues.append(entry)
        issues.sort(key=lambda e: ({'unmatched': 0, 'converted': 1, 'auto_matched': 2}[e['status']], -e['total_rows']))
        return jsonify({'success': True, 'count': len(issues), 'data': issues})
    finally:
        conn.close()


@app.route('/get_item_aliases', methods=['GET'])
def get_item_aliases():
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute('SELECT alias_name, item_name, created_at FROM item_aliases ORDER BY item_name, alias_name')
        data = [{'alias': a, 'item': i, 'created_at': c} for a, i, c in cur.fetchall()]
        return jsonify({'success': True, 'data': data})
    finally:
        conn.close()


@app.route('/convert_item_spelling', methods=['POST'])
def convert_item_spelling():
    """Convert a different spelling to the item name in the Admin item list.
    JSON: {"from_name": "tori", "to_item": "Torai", "admin_key": "<admin password>",
           "rename_existing": true}
    * remembers the spelling, so future entries written this way are counted
      under the correct item in the report;
    * rename_existing (default true) also rewrites existing entries in stock
      update, purchase, sales, B-grade sales, dump sale, mandi resale,
      rejection received and vendor rejection to the correct name.
    Affected reports are regenerated automatically."""
    data = request.get_json(silent=True) or {}
    from_name = (data.get('from_name') or '').strip()
    to_item = (data.get('to_item') or '').strip()
    rename_existing = data.get('rename_existing', True) not in (False, 'false', 0, '0')

    if not _check_admin_key(data.get('admin_key') or request.args.get('admin_key')):
        return jsonify({'success': False, 'message': 'Invalid admin password'}), 403
    if not from_name or not to_item:
        return jsonify({'success': False, 'message': 'from_name and to_item are required'}), 400

    with _REPORT_LOCK:
        conn = _report_conn()
        try:
            cur = conn.cursor()
            canon, _ = _load_item_catalog(cur)
            target = canon.get(_norm_item(to_item))
            if not target:
                return jsonify({'success': False, 'message': f"'{to_item}' is not in the Admin item list"}), 400
            from_key = _norm_item(from_name)
            if from_key in canon and from_key != _norm_item(target):
                return jsonify({'success': False,
                                'message': f"'{from_name}' is itself an item in the Admin item list; remove it from the list first"}), 400

            if from_key != _norm_item(target):
                cur.execute(
                    'INSERT OR REPLACE INTO item_aliases (alias_key, alias_name, item_name, created_at) VALUES (?, ?, ?, ?)',
                    (from_key, from_name, target, datetime.now().isoformat(timespec='seconds')),
                )

            renamed = {}
            if rename_existing:
                for table in _ITEM_TABLES:
                    cur.execute(
                        f'UPDATE {table} SET item = ? WHERE norm_item(item) = ? AND item != ?',
                        (target, from_key, target),
                    )
                    if cur.rowcount:
                        renamed[table] = cur.rowcount
                # saved reports written with the old spelling
                cur.execute('SELECT id, date FROM admin_report WHERE norm_item(item) = ? AND item != ?', (from_key, target))
                for rid, d in cur.fetchall():
                    cur.execute("INSERT INTO report_refresh_queue (source, item, day) VALUES ('admin_report', ?, ?)", (target, d))
                    cur.execute('UPDATE admin_report SET item = ? WHERE id = ?', (target, rid))

            # spelling only remembered (no rename): refresh reports of the entries using it
            for table in _ITEM_TABLES:
                date_col = _src_date_sql(table)
                cur.execute(
                    f"INSERT INTO report_refresh_queue (source, item, day) "
                    f"SELECT '{table}', ?, {date_col} FROM {table} WHERE norm_item(item) = ? GROUP BY {date_col}",
                    (target, from_key),
                )
            conn.commit()
        finally:
            conn.close()

    _process_report_queue_safe()
    return jsonify({
        'success': True,
        'message': f"'{from_name}' is now counted as '{target}'",
        'item': target,
        'renamed_rows': renamed,
    })


@app.route('/delete_item_alias', methods=['DELETE', 'POST'])
def delete_item_alias():
    """Forget a remembered spelling. JSON: {"alias": "tori", "admin_key": "..."}"""
    data = request.get_json(silent=True) or {}
    if not _check_admin_key(data.get('admin_key') or request.args.get('admin_key')):
        return jsonify({'success': False, 'message': 'Invalid admin password'}), 403
    alias = data.get('alias') or request.args.get('alias')
    if not alias:
        return jsonify({'success': False, 'message': 'alias is required'}), 400
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('SELECT item_name FROM item_aliases WHERE alias_key = ?', (_norm_item(alias),))
        r = cur.fetchone()
        if not r:
            return jsonify({'success': False, 'message': 'Spelling not found'}), 404
        cur.execute('DELETE FROM item_aliases WHERE alias_key = ?', (_norm_item(alias),))
        # refresh the reports of the item it pointed to
        cur.execute("INSERT INTO report_refresh_queue (source, item, day) SELECT 'admin_report', item, date FROM admin_report WHERE norm_item(item) = ?",
                    (_norm_item(r[0]),))
        conn.commit()
    finally:
        conn.close()
    _process_report_queue_safe()
    return jsonify({'success': True, 'message': 'Spelling removed'})

# ---------------- Merge two items of the Admin item list ----------------
# (table, item column, date column used to refresh reports or None)
_MERGE_ITEM_COLUMNS = [
    ('purchases', 'item', "COALESCE(NULLIF(ctrl_date, ''), date)"),
    ('rejection_received', 'item', "COALESCE(NULLIF(ctrl_date, ''), date)"),
    ('vendor_rejections', 'item', "COALESCE(NULLIF(ctrl_date, ''), date)"),
    ('sales', 'item', 'date'),
    ('dump_sales', 'item', 'date'),
    ('mandi_resales', 'item', 'date'),
    ('b_grade_sales', 'item', 'date'),
    ('stock_updates', 'item', 'date'),
    ('packaging_materials', 'item', None),
    ('sales_waitlist', 'item', None),
    ('generated_pos', 'item_name', None),
    ('so_items', 'item_name', None),
    ('gpm_product_map', 'item_name', None),
]
# settings tables keyed by item_key: the kept item's own values win
_MERGE_KEYED_TABLES = ['item_settings', 'item_daily_weights', 'forecast_items', 'bgrade_rates']

_MERGE_LABELS = {
    'purchases': 'Purchase', 'rejection_received': 'Rejection received',
    'vendor_rejections': 'Vendor rejection', 'sales': 'Sales', 'dump_sales': 'Dump sale',
    'mandi_resales': 'Mandi resale', 'b_grade_sales': 'B-grade sales', 'stock_updates': 'Stock update',
    'packaging_materials': 'Packaging material', 'sales_waitlist': 'Sales waitlist',
    'generated_pos': 'PO lines', 'so_items': 'SO lines', 'gpm_product_map': 'GPM product ID matches',
    'fmd_data': 'FMD entries', 'admin_report': 'Saved Admin Reports',
    'item_daily_weights': 'Daily piece weights',
}


def _table_exists(cur, name):
    cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,))
    return cur.fetchone() is not None


def _fmd_items_with(cur, key):
    """fmd_data.items holds one or more item names separated by commas."""
    out = []
    cur.execute('SELECT id, items FROM fmd_data WHERE items IS NOT NULL')
    for rid, text in cur.fetchall():
        parts = [p.strip() for p in str(text).split(',')]
        if any(_norm_item(p) == key for p in parts):
            out.append((rid, parts))
    return out


def _merge_counts(cur, from_key):
    counts = {}
    for table, col, _d in _MERGE_ITEM_COLUMNS:
        if not _table_exists(cur, table):
            continue
        cur.execute(f'SELECT COUNT(*) FROM {table} WHERE norm_item({col}) = ?', (from_key,))
        n = cur.fetchone()[0]
        if n:
            counts[table] = n
    n = len(_fmd_items_with(cur, from_key))
    if n:
        counts['fmd_data'] = n
    cur.execute('SELECT COUNT(*) FROM admin_report WHERE norm_item(item) = ?', (from_key,))
    n = cur.fetchone()[0]
    if n:
        counts['admin_report'] = n
    if _table_exists(cur, 'item_daily_weights'):
        cur.execute('SELECT COUNT(*) FROM item_daily_weights WHERE item_key = ?', (from_key,))
        n = cur.fetchone()[0]
        if n:
            counts['item_daily_weights'] = n
    return counts


@app.route('/merge_items', methods=['POST'])
def merge_items():
    """Merge one item of the Admin item list into another.
    JSON: {"from_item": "Shimla", "to_item": "Capsicum", "admin_key": "...", "preview": false}
    * every entry written as from_item (stock update, purchase, sales, B-grade,
      dump, mandi, rejections, packaging, POs, SOs, FMD, GPM matches) is renamed
      to to_item - nothing is deleted;
    * Item Settings, daily piece weights, forecast and B grade rates move over
      where to_item has none of its own;
    * from_item is removed from the item list and remembered as a spelling of
      to_item, so anything still typed that way is counted correctly;
    * saved Admin Reports of to_item are recalculated for every affected date.
    preview=true only returns what would change."""
    data = request.get_json(silent=True) or {}
    from_item = (data.get('from_item') or '').strip()
    to_item = (data.get('to_item') or '').strip()
    preview = data.get('preview') in (True, 'true', 1, '1')
    if not preview and not _check_admin_key(data.get('admin_key')):
        return jsonify({'success': False, 'message': 'Invalid admin password'}), 403
    if not from_item or not to_item:
        return jsonify({'success': False, 'message': 'Choose both items'}), 400

    with _REPORT_LOCK:
        conn = _report_conn()
        try:
            cur = conn.cursor()
            canon, _aliases = _load_item_catalog(cur)
            from_key, to_key = _norm_item(from_item), _norm_item(to_item)
            target = canon.get(to_key)
            if not target:
                return jsonify({'success': False, 'message': f"'{to_item}' is not in the Admin item list"}), 400
            if from_key not in canon:
                return jsonify({'success': False, 'message': f"'{from_item}' is not in the Admin item list"}), 400
            if from_key == to_key:
                return jsonify({'success': False, 'message': 'These are the same item'}), 400
            source = canon[from_key]

            counts = _merge_counts(cur, from_key)
            details = [{'table': t, 'label': _MERGE_LABELS.get(t, t), 'rows': n} for t, n in counts.items()]
            warnings = []
            settings = _item_settings_map(cur) if _table_exists(cur, 'item_settings') else {}
            fs, ts = settings.get(from_key) or {}, settings.get(to_key) or {}
            f_pcs = fs.get('stock_in_pcs') if fs.get('stock_in_pcs') is not None else _is_pcs_item(source)
            t_pcs = ts.get('stock_in_pcs') if ts.get('stock_in_pcs') is not None else _is_pcs_item(target)
            if bool(f_pcs) != bool(t_pcs):
                warnings.append(
                    f"'{source}' is counted in {'pieces' if f_pcs else 'kg'} but '{target}' in "
                    f"{'pieces' if t_pcs else 'kg'}. After merging, all stock is counted the way '{target}' is; "
                    f"check old entries that only have the other unit.")
            if bool(fs.get('is_packaging')) != bool(ts.get('is_packaging')):
                warnings.append(f"Only one of the two is marked as packaging. '{target}' keeps its own setting.")

            if preview:
                return jsonify({'success': True, 'preview': True, 'from_item': source, 'to_item': target,
                                'total_rows': sum(counts.values()), 'details': details, 'warnings': warnings})

            now = datetime.now().isoformat(timespec='seconds')
            refresh_days = set()
            renamed = {}
            for table, col, date_col in _MERGE_ITEM_COLUMNS:
                if not _table_exists(cur, table):
                    continue
                if date_col:
                    cur.execute(f'SELECT DISTINCT {date_col} FROM {table} WHERE norm_item({col}) = ?', (from_key,))
                    refresh_days.update(r[0] for r in cur.fetchall() if r[0])
                cur.execute(f'UPDATE {table} SET {col} = ? WHERE norm_item({col}) = ?', (target, from_key))
                if cur.rowcount:
                    renamed[table] = cur.rowcount
            fmd = _fmd_items_with(cur, from_key)
            for rid, parts in fmd:
                new_parts = []
                for p in parts:
                    p2 = target if _norm_item(p) == from_key else p
                    if p2 and p2 not in new_parts:
                        new_parts.append(p2)
                cur.execute('UPDATE fmd_data SET items = ? WHERE id = ?', (', '.join(new_parts), rid))
            if fmd:
                renamed['fmd_data'] = len(fmd)

            # settings tables: copy over what the kept item does not have, then drop the old rows
            for table in _MERGE_KEYED_TABLES:
                if not _table_exists(cur, table):
                    continue
                cols = [r[1] for r in cur.execute(f'PRAGMA table_info({table})').fetchall()]
                pk = [r[1] for r in cur.execute(f'PRAGMA table_info({table})').fetchall() if r[5]]
                cur.execute(f'SELECT * FROM {table} WHERE item_key = ?', (from_key,))
                for row in cur.fetchall():
                    rec = dict(zip(cols, row))
                    rec['item_key'] = to_key
                    if 'item_name' in rec:
                        rec['item_name'] = target
                    where = ' AND '.join(f'{c} = ?' for c in pk)
                    cur.execute(f'SELECT * FROM {table} WHERE {where}', [rec[c] for c in pk])
                    existing = cur.fetchone()
                    if existing is None:
                        cur.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                    [rec[c] for c in cols])
                    else:
                        have = dict(zip(cols, existing))
                        fill = {c: rec[c] for c in cols if c not in pk and have.get(c) is None and rec.get(c) is not None}
                        if fill:
                            cur.execute(f"UPDATE {table} SET {', '.join(f'{c} = ?' for c in fill)} WHERE {where}",
                                        [*fill.values(), *[rec[c] for c in pk]])
                cur.execute(f'DELETE FROM {table} WHERE item_key = ?', (from_key,))
                if table == 'item_settings':
                    # the kept item has a unit now if the old one had one
                    cur.execute('UPDATE item_settings SET needs_unit = 0 WHERE item_key = ? AND stock_in_pcs IS NOT NULL', (to_key,))

            # spellings: old name and anything pointing to it now belong to the kept item
            cur.execute('UPDATE item_aliases SET item_name = ? WHERE norm_item(item_name) = ?', (target, from_key))
            cur.execute('INSERT OR REPLACE INTO item_aliases (alias_key, alias_name, item_name, created_at) VALUES (?, ?, ?, ?)',
                        (from_key, source, target, now))

            # saved reports: rename, then recalculate every affected day
            cur.execute('SELECT DISTINCT date FROM admin_report WHERE norm_item(item) IN (?, ?)', (from_key, to_key))
            report_days = {r[0] for r in cur.fetchall() if r[0]}
            cur.execute('UPDATE admin_report SET item = ? WHERE norm_item(item) = ?', (target, from_key))
            if cur.rowcount:
                renamed['admin_report'] = cur.rowcount
            cur.execute('DELETE FROM items WHERE norm_item(name) = ?', (from_key,))
            removed = cur.rowcount
            days = set()
            for d in refresh_days | report_days:
                iso = _to_iso_date(d)
                if iso:
                    days.add(iso)
                    days.add(_shift_date(iso, -1))  # stock is also the previous day's closing
            cur.executemany("INSERT INTO report_refresh_queue (source, item, day) VALUES ('merge_items', ?, ?)",
                            [(target, d) for d in sorted(days)])
            # the rename itself fires the refresh triggers with the old name; drop those
            cur.execute('DELETE FROM report_refresh_queue WHERE norm_item(item) = ?', (from_key,))
            conn.commit()
        finally:
            conn.close()

    _PCS_CACHE['at'] = 0.0
    _process_report_queue_safe(timeout=60)
    return jsonify({'success': True, 'from_item': source, 'to_item': target,
                    'renamed_rows': {(_MERGE_LABELS.get(t, t)): n for t, n in renamed.items()},
                    'removed_from_item_list': removed, 'reports_refreshed_days': len(days),
                    'message': f"'{source}' merged into '{target}'"})







# ---------------- Merge two names of a list (clients, vendors, drivers ...) ----------------
# kind -> list table, list column, label, [(table, column, label)] of entries that hold the name
_MERGE_NAME_KINDS = {
    'client': ('vendors', 'name', 'Client list', [
        ('sales', 'clint', 'Sales'), ('sales_waitlist', 'clint', 'Sales waitlist'),
        ('generated_sos', 'client_name', 'SOs'), ('lmd_data', 'client_name', 'LMD entries'),
        ('rejection_received', 'client_name', 'Rejection received'),
        ('gate_entries', 'party_name', 'Gate entries'), ('gate_tracker', 'party_name', 'Gate tracker'),
        ('rcv_party_map', 'client_name', 'Receivables party matches'),
        ('rcv_payer_map', 'client_name', 'Receivables bank matches'),
        ('rcv_stmt_lines', 'client_name', 'Receivables statement lines'),
        ('rcv_stmt_uploads', 'client_name', 'Receivables statement files'),
    ]),
    'bgrade_client': ('b_grade_clients', 'name', 'B grade client list', [
        ('b_grade_sales', 'clint', 'B grade sales'),
    ]),
    'vendor': ('purchase_vendors', 'name', 'Purchase vendor list', [
        ('purchases', 'vendor', 'Purchase entries'), ('generated_pos', 'vendor_name', 'PO lines'),
        ('fmd_data', 'vendor_name', 'FMD entries'), ('vendor_rejections', 'vendor', 'Vendor rejections'),
        ('rate_change_log', 'vendor', 'Rate change log'),
        ('gate_entries', 'party_name', 'Gate entries'), ('gate_tracker', 'party_name', 'Gate tracker'),
    ]),
    'packaging_vendor': ('packaging_vendors', 'name', 'Packaging vendor list', [
        ('packaging_materials', 'vendor', 'Packaging stock entries'), ('generated_pos', 'vendor_name', 'PO lines'),
    ]),
    'driver': ('drivers_registry', 'name', 'Driver list', [
        ('lmd_data', 'driver_name', 'LMD entries'), ('fmd_data', 'driver_name', 'FMD entries'),
        ('gate_entries', 'driver_name', 'Gate entries'), ('gate_tracker', 'driver_name', 'Gate tracker'),
    ]),
    'product_manager': ('product_managers', 'name', 'Product manager list', [
        ('generated_pos', 'product_manager', 'PO lines'),
    ]),
}


def _merge_name_where(col, from_name, to_name):
    """Rows written as from_name, ignoring capitals and spaces at the ends. When the two names differ only in
    capitals ('RAMESH' / 'Ramesh'), every such spelling other than the kept one exactly."""
    f, t = from_name.strip(), to_name.strip()
    if f.lower() == t.lower():
        return f'LOWER(TRIM({col})) = ? AND {col} <> ?', (f.lower(), t)
    return f'LOWER(TRIM({col})) = ?', (f.lower(),)


def _merge_name_list(cur, kind):
    table, col = _MERGE_NAME_KINDS[kind][0], _MERGE_NAME_KINDS[kind][1]
    names = set()
    if _table_exists(cur, table):
        q = f"SELECT {col} FROM {table} WHERE {col} IS NOT NULL AND TRIM({col}) <> ''"
        if kind == 'driver':
            q += ' AND COALESCE(active, 1) = 1'
        cur.execute(q)
        names |= {str(r[0]).strip() for r in cur.fetchall()}
    if kind == 'driver':  # drivers that only appear in past LMD / FMD entries
        for t in ('lmd_data', 'fmd_data'):
            if _table_exists(cur, t):
                cur.execute(f"SELECT DISTINCT TRIM(driver_name) FROM {t} WHERE driver_name IS NOT NULL AND TRIM(driver_name) <> ''")
                names |= {str(r[0]).strip() for r in cur.fetchall()}
    return sorted(names, key=str.lower)


@app.route('/merge_names/list', methods=['GET'])
def merge_names_list():
    kind = request.args.get('kind') or ''
    if kind not in _MERGE_NAME_KINDS:
        return jsonify({'success': False, 'message': 'Unknown list'}), 400
    conn = get_db()
    try:
        return jsonify({'success': True, 'kind': kind, 'label': _MERGE_NAME_KINDS[kind][2],
                        'names': _merge_name_list(conn.cursor(), kind),
                        'kinds': [{'kind': k, 'label': v[2]} for k, v in _MERGE_NAME_KINDS.items()]})
    finally:
        conn.close()


@app.route('/merge_names', methods=['POST'])
def merge_names():
    """Merge a duplicate name of a list into the name to keep.
    JSON: {"kind": "client"|"bgrade_client"|"vendor"|"packaging_vendor"|"driver"|"product_manager",
           "from_name": "...", "to_name": "...", "admin_key": "...", "preview": false}
    Every entry written with from_name is renamed to to_name (nothing is deleted); details of the list row
    (location, km, vehicle, phone) move over where to_name has none; from_name is removed from the list."""
    d = request.get_json(silent=True) or {}
    kind = d.get('kind') or ''
    f, t = str(d.get('from_name') or '').strip(), str(d.get('to_name') or '').strip()
    preview = d.get('preview') in (True, 'true', 1, '1')
    if kind not in _MERGE_NAME_KINDS:
        return jsonify({'success': False, 'message': 'Unknown list'}), 400
    if not preview and not _check_admin_key(d.get('admin_key')):
        return jsonify({'success': False, 'message': 'Invalid admin password'}), 403
    if not f or not t:
        return jsonify({'success': False, 'message': 'Choose both names'}), 400
    if f == t:
        return jsonify({'success': False, 'message': 'These are the same name'}), 400
    list_table, list_col, list_label, cols = _MERGE_NAME_KINDS[kind]
    conn = get_db()
    try:
        cur = conn.cursor()
        known = _merge_name_list(cur, kind)
        for n, what in ((f, 'remove'), (t, 'keep')):
            if n not in known:
                return jsonify({'success': False, 'message': f"'{n}' is not in the {list_label.lower()}"}), 400
        counts, details = {}, []
        for table, col, label in cols:
            if not _table_exists(cur, table):
                continue
            w, v = _merge_name_where(col, f, t)
            cur.execute(f'SELECT COUNT(*) FROM {table} WHERE {w}', v)
            n = cur.fetchone()[0]
            if n:
                counts[(table, col)] = n
                details.append({'table': table, 'label': label, 'rows': n})
        warnings = []
        if kind == 'client' and _table_exists(cur, 'rcv_balances'):
            cur.execute('SELECT client_name, COUNT(*) FROM rcv_balances WHERE client_name IN (?, ?) GROUP BY client_name', (f, t))
            has = dict(cur.fetchall())
            if has.get(f):
                details.append({'table': 'rcv_balances', 'label': 'Receivables saved outstanding', 'rows': has[f]})
            if has.get(f) and has.get(t):
                warnings.append(f"Both names have saved outstanding in Receivables. On the same date the amounts are added; "
                                f"check Receivables › History afterwards and recalculate from the starting outstanding if needed.")
        if kind == 'driver':
            warnings.append('Past entries keep their vehicle numbers.')
        if preview:
            return jsonify({'success': True, 'preview': True, 'kind': kind, 'from_name': f, 'to_name': t,
                            'total_rows': sum(x['rows'] for x in details), 'details': details, 'warnings': warnings})

        renamed = {}
        for (table, col), _n in counts.items():
            w, v = _merge_name_where(col, f, t)
            cur.execute(f'UPDATE {table} SET {col} = ? WHERE {w}', (t, *v))
            label = next(l for tb, c, l in cols if tb == table and c == col)
            renamed[label] = renamed.get(label, 0) + cur.rowcount
        if kind == 'client':
            # Receivables tables keyed by client: keep the kept name's own rows, add the rest
            if _table_exists(cur, 'rcv_clients'):
                cur.execute('SELECT active FROM rcv_clients WHERE name = ?', (f,))
                r = cur.fetchone()
                if r:
                    cur.execute('INSERT INTO rcv_clients (name, added_at, active) VALUES (?,?,?) '
                                'ON CONFLICT(name) DO UPDATE SET active = MAX(active, excluded.active)',
                                (t, _ist_now().isoformat(timespec='seconds'), r[0]))
                    cur.execute('DELETE FROM rcv_clients WHERE name = ?', (f,))
            for table in ('rcv_stmt_links', 'rcv_stmt_mappings'):
                if _table_exists(cur, table):
                    cur.execute(f'UPDATE OR IGNORE {table} SET client_name = ? WHERE client_name = ?', (t, f))
                    cur.execute(f'DELETE FROM {table} WHERE client_name = ?', (f,))
            if _table_exists(cur, 'rcv_balances'):
                cur.execute('SELECT as_of, outstanding, billed, paid, deducted FROM rcv_balances WHERE client_name = ?', (f,))
                n = 0
                for as_of, out, billed, paid, ded in cur.fetchall():
                    cur.execute('SELECT 1 FROM rcv_balances WHERE client_name = ? AND as_of = ?', (t, as_of))
                    if cur.fetchone():
                        cur.execute('UPDATE rcv_balances SET outstanding = COALESCE(outstanding, 0) + ?, billed = COALESCE(billed, 0) + ?, '
                                    'paid = COALESCE(paid, 0) + ?, deducted = COALESCE(deducted, 0) + ? WHERE client_name = ? AND as_of = ?',
                                    (out or 0, billed or 0, paid or 0, ded or 0, t, as_of))
                    else:
                        cur.execute('UPDATE rcv_balances SET client_name = ? WHERE client_name = ? AND as_of = ?', (t, f, as_of))
                    n += 1
                cur.execute('DELETE FROM rcv_balances WHERE client_name = ?', (f,))
                if n:
                    renamed['Receivables saved outstanding'] = n
        # the list row: copy details the kept name does not have, then remove the duplicate
        removed = 0
        if _table_exists(cur, list_table):
            info = cur.execute(f'PRAGMA table_info({list_table})').fetchall()
            extra = [r[1] for r in info if r[1] not in ('id', list_col, 'active', 'updated_at')]
            w, v = _merge_name_where(list_col, f, t)
            src = cur.execute(f'SELECT {", ".join(extra) if extra else "1"} FROM {list_table} WHERE {w}', v).fetchone()
            cur.execute(f'SELECT 1 FROM {list_table} WHERE {list_col} = ?', (t,))
            if not cur.fetchone():  # e.g. a driver known only from entries: give it a list row
                cur.execute(f'INSERT OR IGNORE INTO {list_table} ({list_col}) VALUES (?)', (t,))
                if kind == 'driver':
                    cur.execute('UPDATE drivers_registry SET active = 1, updated_at = ? WHERE name = ?',
                                (_ist_now().isoformat(timespec='seconds'), t))
            if src and extra:
                for c, val in zip(extra, src):
                    if val not in (None, ''):
                        cur.execute(f"UPDATE {list_table} SET {c} = ? WHERE {list_col} = ? AND ({c} IS NULL OR {c} = '')", (val, t))
            cur.execute(f'DELETE FROM {list_table} WHERE {w} AND {list_col} <> ?', (*v, t))
            removed = cur.rowcount
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'kind': kind, 'from_name': f, 'to_name': t, 'renamed_rows': renamed,
                    'removed_from_list': removed, 'message': f"'{f}' merged into '{t}'"})


@app.route('/insert_purchase', methods=['POST'])
def insert_purchase():
    row = request.json
    pcs_err = _purchase_pcs_error(row or {})
    if pcs_err:
        return jsonify({'success': False, 'error': pcs_err, 'message': pcs_err}), 400
    conn = get_db()
    cursor = conn.cursor()

    def safe_float(val):
        if val is None:
            return 0.0
        try:
            return float(val)
        except (ValueError, TypeError):
            return 0.0


    amount_paid = safe_float(row.get('amount_paid'))

    rate = safe_float(row.get('rate'))
    qty_accept = safe_float(row.get('qty_accept'))

    amount_of_accepted = _accept_amount(row, rate)  # accepted qty converted into the PO unit

    low_grade_qty = safe_float(row.get('low_grade_qty'))
    low_grade_rate = safe_float(row.get('low_grade_rate'))

    total_low_grade_amount = low_grade_qty * low_grade_rate

    total_amount = amount_of_accepted + total_low_grade_amount

    # Get Advanced Payment from generated_pos table
    po_number = row.get('po_number')

    cursor.execute("""
        SELECT advanced_payment
        FROM generated_pos
        WHERE po_number = ?
        LIMIT 1
    """, (po_number,))

    result = cursor.fetchone()

    advanced_payment = 0.0
    if result and result[0]:
        advanced_payment = safe_float(result[0])

    # Amount Due Formula
    amount_due = total_amount - amount_paid - advanced_payment

    cursor.execute('''
        INSERT INTO purchases (
            item,
            vendor,
            po_number,
            qty_receive,
            unit_receive,
            pcs_receive,
            qty_accept,
            unit_accept,
            pcs_accept,
            qty_reject,
            unit_reject,
            pcs_reject,
            reason_for_rejection,
            date,
            time,
            ctrl_date,
            item_tag,
            payment_status,
            mode_of_payment,
            amount_paid,
            amount_due,
            rate,
            amount_of_accepted,
            low_grade_qty,
            low_grade_rate,
            total_low_grade_amount,
            total_amount
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
    ''', (
        row.get('item'),
        row.get('vendor'),
        row.get('po_number'),
        row.get('qty_receive'),
        row.get('unit_receive'),
        row.get('pcs_receive'),
        row.get('qty_accept'),
        row.get('unit_accept'),
        row.get('pcs_accept'),
        row.get('qty_reject'),
        row.get('unit_reject'),
        row.get('pcs_reject'),
        row.get('reason_for_rejection'),
        row.get('date'),
        row.get('time'),
        row.get('ctrl_date'),
        row.get('item_tag'),
        row.get('payment_status', 'Unpaid'),
        row.get('mode_of_payment'),
        amount_paid,
        amount_due,
        # row.get('rate', 0.0),
        rate,
        amount_of_accepted,
        low_grade_qty,
        low_grade_rate,
        total_low_grade_amount,
        total_amount,
    ))

    purchase_id = cursor.lastrowid
    total_amount, amount_due = _apply_purchase_extras(cursor, purchase_id, row)

    conn.commit()
    conn.close()

    return jsonify({
        'id': purchase_id,
        'total_amount': total_amount,
        'advanced_payment': advanced_payment,
        'amount_due': amount_due
    })






    
@app.route('/insert_packaging_material', methods=['POST'])
def insert_packaging_material():
    row = request.json
    conn = get_db()
    cursor = conn.cursor()
    def safe_float(val):
        if val is None:
            return 0.0
        try:
            return float(val)
        except (ValueError, TypeError):
            return 0.0
    
    total_value = safe_float(row.get('total_value'))
    amount_paid = safe_float(row.get('amount_paid'))
    amount_due = total_value - amount_paid
    cursor.execute('INSERT INTO packaging_materials (item, vendor, po_number, qty_receive, unit_receive, pcs_receive, qty_accept, unit_accept, pcs_accept, qty_reject, unit_reject, pcs_reject, reason_for_rejection, date, time, ctrl_date, item_tag, payment_status, mode_of_payment, amount_paid, amount_due, rate, total_value) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (row.get('item'), row.get('vendor'), row.get('po_number'), row.get('qty_receive'), row.get('unit_receive'), row.get('pcs_receive'), row.get('qty_accept'), row.get('unit_accept'), row.get('pcs_accept'), row.get('qty_reject'), row.get('unit_reject'), row.get('pcs_reject'), row.get('reason_for_rejection'), row.get('date'), row.get('time'), row.get('ctrl_date'), row.get('item_tag'), row.get('payment_status', 'Unpaid'), row.get('mode_of_payment'), amount_paid, amount_due, row.get('rate', 0.0), total_value))
    conn.commit()
    conn.close()
    return jsonify({'id': cursor.lastrowid})


@app.route('/update_purchase', methods=['PUT'])
def update_purchase():
    # {"data": {...}} or {...}; fields not sent keep their stored value
    data = _edit_row('purchases')

    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': 'Purchase entry not found (id missing or wrong)'}), 400

    record_id = data.get('id')
    if record_id is None:
        return jsonify({'success': False, 'error': 'id is required'}), 400
    pcs_err = _purchase_pcs_error(data)
    if pcs_err:
        return jsonify({'success': False, 'error': pcs_err, 'message': pcs_err}), 400

    def safe_float(val):
        if val is None or val == '':
            return 0.0
        try:
            return float(val)
        except (ValueError, TypeError):
            return 0.0

    # ==========================
    # Calculations
    # ==========================

    rate = safe_float(data.get('rate'))
    qty_accept = safe_float(data.get('qty_accept'))

    amount_of_accepted = _accept_amount(data, rate)  # accepted qty converted into the PO unit

    amount_paid = safe_float(data.get('amount_paid'))

    low_grade_qty = safe_float(data.get('low_grade_qty'))
    low_grade_rate = safe_float(data.get('low_grade_rate'))

    total_low_grade_amount = low_grade_qty * low_grade_rate

    total_amount = amount_of_accepted + total_low_grade_amount

    conn = get_db()
    cursor = conn.cursor()

    # ==========================
    # Get Advanced Payment
    # ==========================

    po_number = data.get('po_number')

    cursor.execute("""
        SELECT advanced_payment
        FROM generated_pos
        WHERE po_number = ?
        LIMIT 1
    """, (po_number,))

    result = cursor.fetchone()

    advanced_payment = 0.0
    if result and result[0]:
        advanced_payment = safe_float(result[0])

    # ==========================
    # Due Amount
    # ==========================

    amount_due = total_amount - amount_paid - advanced_payment

    print("Updated Data:", data)
    print("PO Number:", po_number)
    print("Rate:", rate)
    print("Accepted Qty:", qty_accept)
    print("Amount of Accepted:", amount_of_accepted)
    print("Low Grade Amount:", total_low_grade_amount)
    print("Total Amount:", total_amount)
    print("Advanced Payment:", advanced_payment)
    print("Amount Paid:", amount_paid)
    print("Amount Due:", amount_due)

    cursor.execute("""
        UPDATE purchases SET
            item=?,
            vendor=?,
            po_number=?,

            qty_receive=?,
            unit_receive=?,
            pcs_receive=?,

            qty_accept=?,
            unit_accept=?,
            pcs_accept=?,

            qty_reject=?,
            unit_reject=?,
            pcs_reject=?,

            reason_for_rejection=?,

            date=?,
            time=?,
            ctrl_date=?,

            item_tag=?,

            payment_status=?,
            mode_of_payment=?,

            amount_paid=?,
            amount_due=?,

            rate=?,
            amount_of_accepted=?,

            low_grade_qty=?,
            low_grade_rate=?,
            total_low_grade_amount=?,
            total_amount=?

        WHERE id=?
    """, (
        data.get('item'),
        data.get('vendor'),
        po_number,

        data.get('qty_receive'),
        data.get('unit_receive'),
        data.get('pcs_receive'),

        data.get('qty_accept'),
        data.get('unit_accept'),
        data.get('pcs_accept'),

        data.get('qty_reject'),
        data.get('unit_reject'),
        data.get('pcs_reject'),

        data.get('reason_for_rejection'),

        data.get('date'),
        data.get('time'),
        data.get('ctrl_date'),

        data.get('item_tag'),

        data.get('payment_status'),
        data.get('mode_of_payment'),

        amount_paid,
        amount_due,

        rate,
        amount_of_accepted,

        low_grade_qty,
        low_grade_rate,
        total_low_grade_amount,
        total_amount,

        record_id
    ))

    affected = cursor.rowcount
    if affected:
        _apply_purchase_extras(cursor, record_id, data)

    conn.commit()
    conn.close()

    return jsonify({
        'success': True,
        'affected_rows': affected,
        'amount_of_accepted': amount_of_accepted,
        'total_low_grade_amount': total_low_grade_amount,
        'total_amount': total_amount,
        'advanced_payment': advanced_payment,
        'amount_due': amount_due
    })





@app.route('/update_packaging_material', methods=['PUT'])
def update_packaging_material():
    row = _edit_row('packaging_materials')
    if row is None:
        return jsonify({'success': False, 'message': 'Entry not found (id missing or wrong)'}), 400
    id = row['id']
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('UPDATE packaging_materials SET item=?, vendor=?, po_number=?, qty_receive=?, unit_receive=?, pcs_receive=?, qty_accept=?, unit_accept=?, pcs_accept=?, qty_reject=?, unit_reject=?, pcs_reject=?, reason_for_rejection=?, date=?, time=?, ctrl_date=?, item_tag=?, payment_status=?, mode_of_payment=?, amount_paid=?, amount_due=?, rate=?, total_value=? WHERE id=?', (row.get('item'), row.get('vendor'), row.get('po_number'), row.get('qty_receive'), row.get('unit_receive'), row.get('pcs_receive'), row.get('qty_accept'), row.get('unit_accept'), row.get('pcs_accept'), row.get('qty_reject'), row.get('unit_reject'), row.get('pcs_reject'), row.get('reason_for_rejection'), row.get('date'), row.get('time'), row.get('ctrl_date'), row.get('item_tag'), row.get('payment_status', 'Unpaid'), row.get('mode_of_payment'), row.get('amount_paid', 0.0), row.get('amount_due', 0.0), row.get('rate', 0.0), row.get('total_value', 0.0), id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

# ... other update endpoints remain similar but use proper table mappings ...

@app.route('/get_next_item_tag_sequence', methods=['GET'])
def get_next_item_tag_sequence():
    vendor_prefix = request.args.get('vendor_prefix')
    day_part = request.args.get('day_part')

    if not vendor_prefix or not day_part:
        return jsonify({'error': 'vendor_prefix and day_part are required'}), 400

    # Support both old and new tag formats:
    # - Old: VVV-DDMMyy-0001
    # - New: VVV-III-DDMMyy-0001

    if '-' in vendor_prefix:
        formatted_prefix = vendor_prefix.strip()
    else:
        vp = vendor_prefix.strip()
        if len(vp) == 6:  # combined vendor(3)+item(3)
            formatted_prefix = f'{vp[:3]}-{vp[3:]}'
        else:
            formatted_prefix = vp

    conn = get_db()
    cursor = conn.cursor()

    pattern = f'{formatted_prefix}-{day_part}-%'
    cursor.execute(
        'SELECT item_tag FROM purchases WHERE item_tag LIKE ? ORDER BY id DESC',
        (pattern,)
    )

    results = cursor.fetchall()
    conn.close()

    if not results:
        return jsonify({'sequence': 1})

    for row in results:
        tag = row[0]
        if not tag:
            continue

        parts = tag.split('-')

        # Sequence is always last segment
        try:
            last_num = int(parts[-1])
            return jsonify({'sequence': last_num + 1})
        except (ValueError, TypeError):
            continue

    return jsonify({'sequence': 1})

    
@app.route('/update_stock_update', methods=['PUT'])
def update_stock_update():
    row = _edit_row('stock_updates')
    if row is None:
        return jsonify({'success': False, 'message': 'Entry not found (id missing or wrong)'}), 400
    id = row['id']
    # total = all grades in kg (grams converted)
    row['total_qty'] = round(sum(_qty_to_kg(row.get(q), row.get(u)) for q, u, _p in _STOCK_GRADES), 3)
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE stock_updates SET 
            item=?, a_grade_qty=?, a_grade_unit=?, pcs_a_grade=?, 
            b_grade_qty=?, b_grade_unit=?, pcs_b_grade=?, 
            c_grade_qty=?, c_grade_unit=?, pcs_c_grade=?, 
            ungraded_qty=?, ungraded_unit=?, pcs_ungraded=?, 
            dump_qty=?, dump_unit=?, pcs_dump=?, 
            total_qty=?, date=?, time=?, po_number=?, 
            a_grade_tags=?, b_grade_tags=?, c_grade_tags=?, ungraded_tags=?, dump_tags=? 
        WHERE id=?
    ''', (
        row.get('item'), row.get('a_grade_qty'), row.get('a_grade_unit'), row.get('pcs_a_grade'),
        row.get('b_grade_qty'), row.get('b_grade_unit'), row.get('pcs_b_grade'),
        row.get('c_grade_qty'), row.get('c_grade_unit'), row.get('pcs_c_grade'),
        row.get('ungraded_qty'), row.get('ungraded_unit'), row.get('pcs_ungraded'),
        row.get('dump_qty'), row.get('dump_unit'), row.get('pcs_dump'),
        row.get('total_qty'), row.get('date'), row.get('time'), row.get('po_number'),
        row.get('a_grade_tags'), row.get('b_grade_tags'), row.get('c_grade_tags'), row.get('ungraded_tags'), row.get('dump_tags'),
        id
    ))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/update_b_grade_sale', methods=['PUT'])
def update_b_grade_sale():
    row = _edit_row('b_grade_sales')
    if row is None:
        return jsonify({'success': False, 'message': 'Entry not found (id missing or wrong)'}), 400
    id = row['id']
    _fix_sale_amounts(row)
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE b_grade_sales SET 
            item=?, clint=?, quantity=?, rate=?, unit=?, total_value=?, 
            date=?, time=?, po_number=?, pcs=?, item_tag=?, 
            payment_status=?, mode_of_payment=?, amount_paid=?, amount_due=? 
        WHERE id=?
    ''', (
        row.get('item'), row.get('clint'), row.get('quantity'), row.get('rate'), row.get('unit'), row.get('total_value'),
        row.get('date'), row.get('time'), row.get('po_number'), row.get('pcs'), row.get('item_tag'),
        row.get('payment_status'), row.get('mode_of_payment'), row.get('amount_paid'), row.get('amount_due'),
        id
    ))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

# @app.route('/update_sale', methods=['PUT'])
# def update_sale():
#     data = request.json['data']
#     # id = data['id']
#     affected = 0
#     id = data['id']
#     conn = get_db()
#     cursor = conn.cursor()
#     cursor.execute('''
#         UPDATE sales SET 
#             item=?, clint=?, po_number=?, quantity=?, unit=?, pcs=?, 
#             date=?, time=?, item_tag=?, payment_status=?, mode_of_payment=?, 
#             amount_paid=?, amount_due=?, rate=?, total_value=? 
#         WHERE id=?
#     ''', (
#         data.get('item'), data.get('clint'), data.get('po_number'), data.get('quantity'), data.get('unit'), data.get('pcs'),
#         data.get('date'), data.get('time'), data.get('item_tag'), data.get('payment_status'), data.get('mode_of_payment'),
#         data.get('amount_paid'), data.get('amount_due'), data.get('rate'), data.get('total_value'),
#         id
#     ))
#     affected = cursor.rowcount
#     print(f"Updated {affected} rows in sales id={id}")
#     conn.commit()
#     conn.close()
#     return jsonify({'success': True})


@app.route('/update_sale', methods=['PUT'])
def update_sale():
    data = _edit_row('sales')

    if not data:
        return jsonify({
            'success': False,
            'message': 'Entry not found (id missing or wrong)'
        }), 400
    _fix_sale_amounts(data)

    id = data.get('id')

    if id is None:
        return jsonify({
            'success': False,
            'message': 'Missing id'
        }), 400

    conn = get_db()
    cursor = conn.cursor()

    try:
        cursor.execute('''
            UPDATE sales SET 
                item=?,
                clint=?,
                po_number=?,
                quantity=?,
                unit=?,
                pcs=?, 
                date=?,
                time=?,
                item_tag=?,
                payment_status=?,
                mode_of_payment=?, 
                amount_paid=?,
                amount_due=?,
                rate=?,
                total_value=? 
            WHERE id=?
        ''', (
            data.get('item'),
            data.get('clint'),
            data.get('po_number'),
            data.get('quantity'),
            data.get('unit'),
            data.get('pcs'),
            data.get('date'),
            data.get('time'),
            data.get('item_tag'),
            data.get('payment_status'),
            data.get('mode_of_payment'),
            data.get('amount_paid'),
            data.get('amount_due'),
            data.get('rate'),
            data.get('total_value'),
            id
        ))

        affected = cursor.rowcount
        if affected:
            _set_sale_class(cursor, id, data)

        print(f"Updated {affected} rows in sales id={id}")

        conn.commit()

        return jsonify({
            'success': True,
            'affected': affected
        })

    except Exception as e:
        conn.rollback()
        print(f"Error updating sales id={id}: {e}")

        return jsonify({
            'success': False,
            'message': str(e)
        }), 500

    finally:
        conn.close()





@app.route('/update_rejection_received', methods=['PUT'])
def update_rejection_received():
    row = _edit_row('rejection_received')
    if row is None:
        return jsonify({'success': False, 'message': 'Entry not found (id missing or wrong)'}), 400
    id = row['id']
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE rejection_received SET 
            client_name=?, item=?, po_number=?, item_tag=?, quantity=?, unit=?, pcs=?, 
            sample_quantity=?, reason=?, date=?, time=?, ctrl_date=? 
        WHERE id=?
    ''', (
        row.get('client_name'), row.get('item'), row.get('po_number'), row.get('item_tag'), row.get('quantity'), row.get('unit'), row.get('pcs'),
        row.get('sample_quantity'), row.get('reason'), row.get('date'), row.get('time'), row.get('ctrl_date'),
        id
    ))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/update_vendor_rejection', methods=['PUT'])
def update_vendor_rejection():
    row = _edit_row('vendor_rejections')
    if row is None:
        return jsonify({'success': False, 'message': 'Entry not found (id missing or wrong)'}), 400
    id = row['id']
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE vendor_rejections SET 
            item=?, vendor=?, po_number=?, quantity_sent=?, unit=?, pcs=?,
            date=COALESCE(?, date), time=COALESCE(?, time), ctrl_date=COALESCE(NULLIF(?, ''), ctrl_date)
        WHERE id=?
    ''', (
        row.get('item'), row.get('vendor'), row.get('po_number'), row.get('quantity_sent'), row.get('unit'), row.get('pcs'),
        row.get('date'), row.get('time'), row.get('ctrl_date'),
        id
    ))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/update_dump_sale', methods=['PUT'])
def update_dump_sale():
    row = _edit_row('dump_sales')
    if row is None:
        return jsonify({'success': False, 'message': 'Entry not found (id missing or wrong)'}), 400
    id = row['id']
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE dump_sales SET 
            item=?, quantity=?, unit=?, pcs=?, item_tag=?, date=?, time=?, po_number=? 
        WHERE id=?
    ''', (
        row.get('item'), row.get('quantity'), row.get('unit'), row.get('pcs'), row.get('item_tag'),
        row.get('date'), row.get('time'), row.get('po_number'),
        id
    ))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/update_mandi_resale', methods=['PUT'])
def update_mandi_resale():
    row = _edit_row('mandi_resales')
    if row is None:
        return jsonify({'success': False, 'message': 'Entry not found (id missing or wrong)'}), 400
    id = row['id']
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE mandi_resales SET 
            item=?, quantity=?, unit=?, pcs=?, item_tag=?, date=?, time=? 
        WHERE id=?
    ''', (
        row.get('item'), row.get('quantity'), row.get('unit'), row.get('pcs'), row.get('item_tag'),
        row.get('date'), row.get('time'),
        id
    ))
    _set_mandi_rate(cursor, id, row)
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/update_so_item', methods=['PUT'])
def update_so_item():
    row = _edit_row('so_items')
    if row is None:
        return jsonify({'error': 'SO item not found (id missing or wrong)'}), 400
    id = row.get('id')
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE so_items SET 
            item_name=?, quantity_kg=?, quantity_pcs=? 
        WHERE id=?
    ''', (
        row.get('item_name'),
        row.get('quantity_kg'),
        row.get('quantity_pcs'),
        id
    ))
    conn.commit()
    conn.close()
    return jsonify({'success': True})


@app.route('/update_po_item', methods=['PUT'])
def update_po_item():
    row = _edit_row('generated_pos')
    if row is None:
        return jsonify({'error': 'PO line not found (id missing or wrong)'}), 400

    id = row.get('id')

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute('''
        UPDATE generated_pos SET
            product_manager=?,
            po_number=?,
            item_name=?,
            qty_ordered=?,
            unit=?,
            rate=?,
            vendor_id=?,
            vendor_name=?,
            advanced_payment=?,
            advanced_payment_date=?,
            expected_date=?,
            quality_specifications=?,
            note=?
        WHERE id=?
    ''', (
        row.get('product_manager'),
        row.get('po_number'),
        row.get('item_name'),
        row.get('qty_ordered'),
        row.get('unit'),
        row.get('rate'),

        # NEW FIELDS
        row.get('vendor_id'),
        row.get('vendor_name'),
        row.get('advanced_payment'),
        row.get('advanced_payment_date'),

        row.get('expected_date'),
        row.get('quality_specifications'),
        row.get('note'),

        id
    ))

    conn.commit()
    conn.close()

    return jsonify({'success': True})











@app.route('/update_so', methods=['PUT'])
def update_so():
    row = _edit_row('generated_sos', alt_id='so_id')
    if row is None:
        return jsonify({'error': 'SO not found (id or so_id missing or wrong)'}), 400
    id = row.get('id')
    conn = get_db()
    cursor = conn.cursor()
    # Update the generated_so record
    cursor.execute('''
        UPDATE generated_sos SET 
            client_name=?, so_number=?, date_of_dispatch=? 
        WHERE id=?
    ''', (
        row.get('client_name'), 
        row.get('so_number'), 
        row.get('date_of_dispatch'),
        id
    ))
    
    # Admin dashboard edits one SO line at a time (row has item_id + item fields)
    item_id = row.get('item_id')
    if item_id not in (None, '') and not row.get('items'):
        cursor.execute('SELECT item_name, quantity_kg, quantity_pcs FROM so_items WHERE id = ? AND so_id = ?', (item_id, id))
        cur_item = cursor.fetchone()
        if cur_item:
            cursor.execute('UPDATE so_items SET item_name = ?, quantity_kg = ?, quantity_pcs = ? WHERE id = ?',
                           (row.get('item_name', cur_item[0]), row.get('quantity_kg', cur_item[1]),
                            row.get('quantity_pcs', cur_item[2]), item_id))

    # Update the items if provided
    if 'items' in row and row['items']:
        # Delete existing items for this SO
        cursor.execute('DELETE FROM so_items WHERE so_id = ?', (id,))
        # Insert new items
        for item in row['items']:
            cursor.execute('''
                INSERT INTO so_items (so_id, item_name, quantity_kg, quantity_pcs) 
                VALUES (?, ?, ?, ?)
            ''', (id, item.get('item_name'), item.get('quantity_kg'), item.get('quantity_pcs')))
    
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/add_so_items', methods=['POST'])
def add_so_items():
    data = request.json
    so_id = data['so_id']
    items_data = data['items_data']
    conn = get_db()
    cursor = conn.cursor()
    # Verify SO exists
    cursor.execute('SELECT id FROM generated_sos WHERE id = ?', (so_id,))
    if not cursor.fetchone():
        conn.close()
        return jsonify({'error': 'SO not found'}), 404
    
    for item in items_data:
        cursor.execute('INSERT INTO so_items (so_id, item_name, quantity_kg, quantity_pcs) VALUES (?, ?, ?, ?)', 
                      (so_id, item['item_name'], item['quantity_kg'], item['quantity_pcs']))
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'so_id': so_id})

@app.route('/update_item', methods=['PUT'])
def update_item():
    row = request.json
    id = row.get('id')
    name = row.get('name')
    if not id or not name:
        return jsonify({'error': 'id and name are required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('UPDATE items SET name = ? WHERE id = ?', (name, id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/update_vendor', methods=['PUT'])
def update_vendor():
    row = request.json
    id = row.get('id')
    if not id:
        return jsonify({'error': 'id is required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('UPDATE vendors SET name = ?, location = ?, km = ? WHERE id = ?', 
        (row.get('name'), row.get('location'), row.get('km'), id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/update_purchase_vendor', methods=['PUT'])
def update_purchase_vendor():
    row = request.json
    id = row.get('id')
    name = row.get('name')
    if not id or not name:
        return jsonify({'error': 'id and name are required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('UPDATE purchase_vendors SET name = ? WHERE id = ?', (name, id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/update_b_grade_client', methods=['PUT'])
def update_b_grade_client():
    row = request.json
    id = row.get('id')
    name = row.get('name')
    if not id or not name:
        return jsonify({'error': 'id and name are required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('UPDATE b_grade_clients SET name = ? WHERE id = ?', (name, id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/update_product_manager', methods=['PUT'])
def update_product_manager():
    row = request.json
    id = row.get('id')
    name = row.get('name')
    if not id or not name:
        return jsonify({'error': 'id and name are required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('UPDATE product_managers SET name = ? WHERE id = ?', (name, id))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

init_db()
# _setup_report_automation() runs at the end of this file, once every helper
# it uses (piece weights, item settings) is defined.

# NEW: Password Verification Endpoint
@app.route('/verify_group_password', methods=['POST'])
def verify_group_password():
    data = request.json
    group_name = data.get('group_name')
    password = data.get('password')
    
    if not group_name or not password:
        return jsonify({'valid': False, 'error': 'group_name and password required'}), 400
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT password_hash FROM section_groups WHERE group_name = ?', (group_name,))
    result = cursor.fetchone()
    conn.close()
    
    if result and result[0] == password:  # Simple match (hash in prod)
        return jsonify({'valid': True})
    return jsonify({'valid': False})

# NEW: Update Group Password (Admin Only)
@app.route('/update_group_password', methods=['PUT'])
def update_group_password():
    data = request.json
    group_name = data.get('group_name')
    old_password = data.get('old_password') 
    new_password = data.get('new_password')
    
    if not all([group_name, old_password, new_password]):
        return jsonify({'success': False, 'error': 'All fields required'}), 400
    
    # Verify old password first
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT password_hash FROM section_groups WHERE group_name = ?', (group_name,))
    result = cursor.fetchone()
    
    if not result or result[0] != old_password:
        conn.close()
        return jsonify({'success': False, 'error': 'Old password incorrect'}), 403
    # Update with new password
    cursor.execute(
        'UPDATE section_groups SET password_hash = ?, updated_at = CURRENT_TIMESTAMP WHERE group_name = ?',
        (new_password, group_name)  # Hash in production
    )
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/reset_group_password', methods=['POST'])
def reset_group_password():
    """Forgotten section password: set a new one with the Admin password (old one not needed).
    JSON {"group_name", "new_password", "admin_key"}. A forgotten Admin password itself is reset on the
    server computer with reset_admin_password.py."""
    data = request.get_json(silent=True) or {}
    group = str(data.get('group_name') or '').strip()
    new = str(data.get('new_password') or '').strip()
    if not group or not new:
        return jsonify({'success': False, 'error': 'Choose the group and enter the new password'}), 400
    if not _check_admin_key(data.get('admin_key')):
        return jsonify({'success': False, 'error': 'Admin password is not correct'}), 403
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute('UPDATE section_groups SET password_hash = ?, updated_at = CURRENT_TIMESTAMP WHERE group_name = ?', (new, group))
        if cur.rowcount == 0:
            return jsonify({'success': False, 'error': f"No password group '{group}'"}), 404
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'message': f"Password of '{group}' reset"})


# NEW: Get All Groups (Admin Dashboard)
@app.route('/get_all_groups', methods=['GET'])
def get_all_groups():
    # TODO: Proper admin auth later
    admin_key = request.args.get('admin_key', '')
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT password_hash FROM section_groups WHERE group_name = ?', ('admin',))
    result = cursor.fetchone()
    conn.close()
    if not result or result[0] != admin_key:
        return jsonify({'error': 'Invalid admin password'}), 403
    
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT group_name, created_at, updated_at FROM section_groups ORDER BY group_name')
    rows = cursor.fetchall()
    conn.close()
    results = [{'group_name': row['group_name'], 'created_at': row['created_at'], 'updated_at': row['updated_at']} for row in rows]
    return jsonify(results)

# Apply similar pattern to other DELETE endpoints...
@app.route('/delete_product_manager', methods=['DELETE'])
def delete_product_manager():
    data = request.json
    name = data.get('name')
    password = data.get('password')
    
    if not name:
        return jsonify({'error': 'Manager name required'}), 400
    
    # Verify PO_SO group password  
    verify_data = {'group_name': 'po_so', 'password': password}
    if not verify_group_password().get_json()['valid']:
        return jsonify({'error': 'Invalid password for PO/SO operations'}), 403
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM product_managers WHERE name = ?', (name,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/delete_vehicle', methods=['POST'])
def delete_vehicle():
    data = request.json or request.form.to_dict()
    name = data.get('name') or data.get('number')  # Frontend sends 'name' for all
    password = data.get('password')
    
    if not name or not password:
        return jsonify({'error': 'name/number and password required'}), 400
    
    # Verify LMD group password
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT password_hash FROM section_groups WHERE group_name = ?', ('lmd_fmd',))
    result = cursor.fetchone()
    conn.close()
    
    if not result or result[0] != password:
        return jsonify({'error': 'Invalid LMD password (1008)'}), 403
    
    # Remove the vehicle from the lists only; past LMD / FMD entries keep it.
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('INSERT OR REPLACE INTO hidden_vehicles (number, hidden_at) VALUES (?, ?)',
                   (name.strip(), datetime.now().isoformat(timespec='seconds')))
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'message': f'Vehicle "{name}" removed from the list (past entries unchanged)'})


@app.route('/insert_vehicle', methods=['POST'])
def insert_vehicle():
    number = request.json.get('number')
    if not number or not number.strip():
        return jsonify({'error': 'Vehicle number required'}), 400
    conn = get_db()
    try:
        conn.execute('DELETE FROM hidden_vehicles WHERE number = ?', (number.strip(),))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'message': f'Vehicle \"{number.strip()}\" registered for LMD/FMD'})

# @app.route('/get_drivers', methods=['GET'])
# def get_drivers():
#     conn = get_db()
#     cursor = conn.cursor()
#     cursor.execute("""
#         SELECT DISTINCT driver_name FROM lmd_data WHERE driver_name IS NOT NULL AND TRIM(driver_name) != ''
#         UNION 
#         SELECT DISTINCT driver_name FROM fmd_data WHERE driver_name IS NOT NULL AND TRIM(driver_name) != ''
#         ORDER BY driver_name COLLATE NOCASE
#     """)
#     results = [row[0] for row in cursor.fetchall()]
#     conn.close()
#     return jsonify(results)

# @app.route('/get_vehicles', methods=['GET'])
# def get_vehicles():
#     conn = get_db()
#     cursor = conn.cursor()
#     cursor.execute("""
#         SELECT DISTINCT vehicle_number FROM lmd_data WHERE vehicle_number IS NOT NULL AND TRIM(vehicle_number) != ''
#         UNION 
#         SELECT DISTINCT vehicle_number FROM fmd_data WHERE vehicle_number IS NOT NULL AND TRIM(vehicle_number) != ''
#         ORDER BY vehicle_number COLLATE NOCASE
#     """)
#     results = [row[0] for row in cursor.fetchall()]
#     conn.close()
#     return jsonify(results)


# ---------------- Drivers (saved list for LMD / FMD) ----------------
def _setup_driver_tables():
    conn = get_db()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS drivers_registry (
            name TEXT PRIMARY KEY COLLATE NOCASE, vehicle_number TEXT, vehicle_type TEXT,
            phone TEXT, active INTEGER DEFAULT 1, updated_at TEXT)''')
        conn.execute('CREATE TABLE IF NOT EXISTS hidden_vehicles (number TEXT PRIMARY KEY COLLATE NOCASE, hidden_at TEXT)')
        conn.commit()
    finally:
        conn.close()


def _lmd_password_ok(cursor, password):
    cursor.execute('SELECT password_hash FROM section_groups WHERE group_name = ?', ('lmd_fmd',))
    r = cursor.fetchone()
    return bool(r) and r[0] == (password or '')


def _hide_driver(cursor, name):
    now = datetime.now().isoformat(timespec='seconds')
    cursor.execute('UPDATE drivers_registry SET active = 0, updated_at = ? WHERE name = ?', (now, name))
    if cursor.rowcount == 0:
        cursor.execute('INSERT INTO drivers_registry (name, active, updated_at) VALUES (?, 0, ?)', (name, now))


def _save_driver(cursor, name, vehicle=None, vehicle_type=None, phone=None, old_name=None):
    name = (name or '').strip()
    if not name:
        return False
    now = datetime.now().isoformat(timespec='seconds')
    if old_name and old_name.strip().lower() != name.lower():
        cursor.execute('DELETE FROM drivers_registry WHERE name = ?', (old_name.strip(),))
    cursor.execute('SELECT vehicle_number, vehicle_type, phone FROM drivers_registry WHERE name = ?', (name,))
    cur_row = cursor.fetchone()
    if cur_row:
        cursor.execute('UPDATE drivers_registry SET vehicle_number = ?, vehicle_type = ?, phone = ?, active = 1, '
                       'updated_at = ? WHERE name = ?',
                       ((vehicle or '').strip() or cur_row[0], (vehicle_type or '').strip() or cur_row[1],
                        (phone or '').strip() or cur_row[2], now, name))
    else:
        cursor.execute('INSERT INTO drivers_registry (name, vehicle_number, vehicle_type, phone, active, updated_at) '
                       'VALUES (?, ?, ?, ?, 1, ?)',
                       (name, (vehicle or '').strip() or None, (vehicle_type or '').strip() or None,
                        (phone or '').strip() or None, now))
    if vehicle and vehicle.strip():
        cursor.execute('DELETE FROM hidden_vehicles WHERE number = ?', (vehicle.strip(),))
    return True


@app.route('/drivers', methods=['GET'])
def list_drivers():
    """Saved drivers (name, vehicle number, type, phone) plus drivers that only
    appear in past LMD / FMD entries (with the vehicles used)."""
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute('SELECT name, vehicle_number, vehicle_type, phone, active, updated_at FROM drivers_registry '
                    'ORDER BY name COLLATE NOCASE')
        saved = [{'name': r[0], 'vehicle_number': r[1], 'vehicle_type': r[2], 'phone': r[3],
                  'active': bool(r[4]), 'updated_at': r[5]} for r in cur.fetchall()]
        known = {s['name'].strip().lower() for s in saved}
        cur.execute("""SELECT driver_name, GROUP_CONCAT(DISTINCT vehicle_number), COUNT(*) FROM (
                           SELECT driver_name, vehicle_number FROM lmd_data
                           UNION ALL SELECT driver_name, vehicle_number FROM fmd_data)
                       WHERE driver_name IS NOT NULL AND TRIM(driver_name) != ''
                       GROUP BY LOWER(TRIM(driver_name)) ORDER BY driver_name COLLATE NOCASE""")
        past = [{'name': r[0].strip(), 'vehicles': [v for v in (r[1] or '').split(',') if v.strip()], 'entries': r[2]}
                for r in cur.fetchall() if r[0].strip().lower() not in known]
        return jsonify({'success': True, 'saved': [s for s in saved if s['active']], 'from_entries': past})
    finally:
        conn.close()


@app.route('/drivers/save', methods=['POST'])
def save_driver():
    """JSON: {name, vehicle_number, vehicle_type?, phone?, old_name? (when renaming)}"""
    d = request.get_json(silent=True) or {}
    if not (d.get('name') or '').strip():
        return jsonify({'success': False, 'message': 'Driver name is required'}), 400
    if not (d.get('vehicle_number') or '').strip():
        return jsonify({'success': False, 'message': 'Vehicle number is required'}), 400
    conn = get_db()
    try:
        cur = conn.cursor()
        _save_driver(cur, d.get('name'), d.get('vehicle_number'), d.get('vehicle_type'), d.get('phone'), d.get('old_name'))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'message': f"Driver '{d['name'].strip()}' saved"})


@app.route('/drivers/delete', methods=['POST'])
def remove_driver():
    """Removes a driver from the lists (LMD/FMD password). Past entries keep the name."""
    d = request.get_json(silent=True) or {}
    name = (d.get('name') or '').strip()
    if not name:
        return jsonify({'success': False, 'message': 'name is required'}), 400
    conn = get_db()
    try:
        cur = conn.cursor()
        if not _lmd_password_ok(cur, d.get('password')):
            return jsonify({'success': False, 'message': 'Invalid LMD/FMD password'}), 403
        _hide_driver(cur, name)
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'message': f"Driver '{name}' removed from the list"})


@app.route('/get_drivers_vehicles', methods=['GET'])
def get_drivers_vehicles():
    conn = get_db()
    cursor = conn.cursor()

    # Saved drivers first (their vehicle is the first one listed for them, so
    # the screens fill it in when the driver is picked), then the pairs used
    # in past entries. Drivers / vehicles removed from the list are left out.
    try:
        cursor.execute("SELECT name FROM drivers_registry WHERE active = 0")
        removed_drivers = {r[0].strip().lower() for r in cursor.fetchall()}
        cursor.execute("SELECT number FROM hidden_vehicles")
        hidden = {r[0].strip().lower() for r in cursor.fetchall()}
        cursor.execute("SELECT name, vehicle_number FROM drivers_registry WHERE active = 1 "
                       "AND vehicle_number IS NOT NULL AND TRIM(vehicle_number) != '' ORDER BY name COLLATE NOCASE")
        saved = cursor.fetchall()
    except sqlite3.OperationalError:
        removed_drivers, hidden, saved = set(), set(), []

    cursor.execute("""
        SELECT DISTINCT driver_name, vehicle_number
        FROM (
            SELECT driver_name, vehicle_number
            FROM lmd_data

            UNION

            SELECT driver_name, vehicle_number
            FROM fmd_data
        )
        WHERE driver_name IS NOT NULL
          AND TRIM(driver_name) != ''
          AND vehicle_number IS NOT NULL
          AND TRIM(vehicle_number) != ''
        ORDER BY driver_name COLLATE NOCASE,
                 vehicle_number COLLATE NOCASE
    """)
    past = cursor.fetchall()
    conn.close()

    results, seen = [], set()
    for registered, rows in ((True, saved), (False, past)):
        for d, v in rows:
            d, v = d.strip(), v.strip()
            key = (d.lower(), v.lower())
            if key in seen or d.lower() in removed_drivers or v.lower() in hidden:
                continue
            seen.add(key)
            results.append({"driver_name": d, "vehicle_number": v, "registered": registered})
    return jsonify(results)



@app.route('/get_last_rate_for_item', methods=['GET'])
def get_last_rate_for_item():
    item_name = request.args.get('item_name')
    table = request.args.get('table', 'sales')  # sales, b_grade_sales, purchases
    if not item_name:
        return jsonify({'error': 'item_name is required'}), 400
    
    conn = get_db()
    cursor = conn.cursor()
    
    # Query based on table
    if table == 'purchases':
        cursor.execute('SELECT rate FROM purchases WHERE item = ? ORDER BY id DESC LIMIT 1', (item_name,))
    elif table == 'b_grade_sales':
        cursor.execute('SELECT rate FROM b_grade_sales WHERE item = ? ORDER BY id DESC LIMIT 1', (item_name,))
    else:  # sales
        cursor.execute('SELECT rate FROM sales WHERE item = ? ORDER BY id DESC LIMIT 1', (item_name,))
    
    result = cursor.fetchone()
    conn.close()
    
    if result and result[0]:
        return jsonify({'rate': result[0]})
    return jsonify({'rate': None})

@app.route('/get_related_data_for_item', methods=['GET'])
def get_related_data_for_item():
    """Get all related data for an item: tags, PO numbers, last rate, etc."""
    item_name = request.args.get('item_name')
    if not item_name:
        return jsonify({'error': 'item_name is required'}), 400
    
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    # Get all tags for this item from purchases
    cursor.execute('SELECT DISTINCT item_tag, po_number FROM purchases WHERE item = ? AND item_tag IS NOT NULL ORDER BY id DESC', (item_name,))
    tags_data = cursor.fetchall()
    
    # Get last rate from sales
    cursor.execute('SELECT rate FROM sales WHERE item = ? ORDER BY id DESC LIMIT 1', (item_name,))
    last_rate = cursor.fetchone()
    
    # Get last rate from purchases
    cursor.execute('SELECT rate FROM purchases WHERE item = ? ORDER BY id DESC LIMIT 1', (item_name,))
    last_purchase_rate = cursor.fetchone()
    
    conn.close()
    
    # Build tags list
    tags = []
    po_numbers = set()
    for row in tags_data:
        if row['item_tag']:
            tags.append(row['item_tag'])
        if row['po_number']:
            po_numbers.add(row['po_number'])
    
    return jsonify({
        'tags': tags,
        'po_numbers': list(po_numbers),
        'last_sales_rate': last_rate[0] if last_rate else None,
        'last_purchase_rate': last_purchase_rate[0] if last_purchase_rate else None,
    })

@app.route('/get_section_groups', methods=['GET'])
def get_section_groups():
    """Get all section groups for passwords tab.

    NOTE: Never expose password_hash to clients. We only return metadata so the
    admin Passwords tab can render a proper status without leaking secrets.
    """
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute(
        'SELECT group_name, created_at, updated_at FROM section_groups ORDER BY group_name'
    )
    rows = cursor.fetchall()
    conn.close()
    results = []
    for row in rows:
        item = dict(row)
        item['status'] = 'Active' if item.get('updated_at') or item.get('created_at') else 'Unknown'
        results.append(item)
    return jsonify(results)


@app.route('/get_admin_stats', methods=['GET'])
def get_admin_stats():
    """Aggregate row counts + basic health info for the Admin dashboard overview."""
    tables = [
        'purchases', 'packaging_materials', 'sales', 'stock_updates',
        'lmd_data', 'fmd_data', 'generated_pos', 'generated_sos',
        'rejection_received', 'vendor_rejections', 'dump_sales',
        'mandi_resales', 'b_grade_sales', 'items', 'vendors',
        'purchase_vendors', 'b_grade_clients', 'product_managers',
        'admin_report', 'gate_entries',
    ]
    conn = get_db()
    cursor = conn.cursor()
    stats = {}
    total = 0
    for table in tables:
        try:
            cursor.execute(f'SELECT COUNT(*) FROM {table}')
            count = cursor.fetchone()[0]
        except sqlite3.OperationalError:
            count = 0
        stats[table] = count
        total += count
    conn.close()
    return jsonify({
        'success': True,
        'generated_at': datetime.now().isoformat(),
        'total_records': total,
        'tables': stats,
    })

# --- Gate Tracker Endpoints ---

@app.route('/insert_gate_entry', methods=['POST'])
def insert_gate_entry():
    row = request.json
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        'INSERT INTO gate_entries (vehicle_number, driver_name, entry_type, purpose, party_name, remarks, date, time) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (row.get('vehicle_number'), row.get('driver_name'), row.get('entry_type'), row.get('purpose'), row.get('party_name'), row.get('remarks'), row.get('date'), row.get('time'))
    )
    conn.commit()
    last_id = cursor.lastrowid
    conn.close()
    return jsonify({'id': last_id})

@app.route('/get_all_gate_entries', methods=['GET'])
def get_all_gate_entries():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('limit', 20, type=int)
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    search = request.args.get('search')
    result = _get_paginated_data('gate_entries', page, per_page, start_date, end_date, search)
    return jsonify(result)

@app.route('/get_latest_gate_entries', methods=['GET'])
def get_latest_gate_entries():
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM gate_entries ORDER BY id DESC LIMIT 10')
    rows = cursor.fetchall()
    conn.close()
    results = [dict(row) for row in rows]
    return jsonify(results)

@app.route('/update_gate_entry', methods=['PUT'])
def update_gate_entry():
    row = request.json
    id = row.get('id')
    if not id:
        return jsonify({'error': 'id is required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        'UPDATE gate_entries SET vehicle_number=?, driver_name=?, entry_type=?, purpose=?, party_name=?, remarks=?, date=?, time=? WHERE id=?',
        (row.get('vehicle_number'), row.get('driver_name'), row.get('entry_type'), row.get('purpose'), row.get('party_name'), row.get('remarks'), row.get('date'), row.get('time'), id)
    )
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/delete_gate_entry', methods=['DELETE'])
def delete_gate_entry():
    id = request.json.get('id')
    if not id:
        return jsonify({'error': 'id is required'}), 400
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM gate_entries WHERE id = ?', (id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/get_vehicle_data', methods=['GET'])
def get_vehicle_data():
    """Get IN/OUT vehicle-related data for gate tracker by date"""
    date = request.args.get('date')
    data_type = request.args.get('type', 'both').lower()  # 'in', 'out', 'both'
    
    if not date:
        return jsonify({'error': 'date parameter required (YYYY-MM-DD)'}), 400
    
    conn = get_db()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    all_data = []
    
    # IN Data: Goods coming in
    if data_type in ['in', 'both']:
        # Purchases
        cursor.execute("""
            SELECT 'purchases' as table_name, item, vendor as party, qty_accept as qty, 
                   po_number, ctrl_date as record_date, id 
            FROM purchases WHERE (date = ? OR ctrl_date = ?) AND qty_accept > 0
        """, (date, date))
        all_data.extend([dict(row) for row in cursor.fetchall()])
        
        # FMD (vendor inbound)
        cursor.execute("""
            SELECT 'fmd_data' as table_name, items as item, vendor_name as party, 
                   NULL as qty, po_number, ctrl_date as record_date, id 
            FROM fmd_data WHERE (date = ? OR ctrl_date = ?)
        """, (date, date))
        all_data.extend([dict(row) for row in cursor.fetchall()])
        
        # Rejection received  
        cursor.execute("""
            SELECT 'rejection_received' as table_name, item, client_name as party, 
                   quantity as qty, po_number, ctrl_date as record_date, id 
            FROM rejection_received WHERE (date = ? OR ctrl_date = ?)
        """, (date, date))
        all_data.extend([dict(row) for row in cursor.fetchall()])
    
    # OUT Data: Goods going out  
    if data_type in ['out', 'both']:
        # Sales
        cursor.execute("""
            SELECT 'sales' as table_name, item, clint as party, quantity as qty, 
                   po_number, date as record_date, id 
            FROM sales WHERE date = ?
        """, (date,))
        all_data.extend([dict(row) for row in cursor.fetchall()])
        
        # LMD (client outbound)
        cursor.execute("""
            SELECT 'lmd_data' as table_name, NULL as item, client_name as party, 
                   NULL as qty, po_number, ctrl_date as record_date, id 
            FROM lmd_data WHERE (date = ? OR ctrl_date = ?)
        """, (date, date))
        all_data.extend([dict(row) for row in cursor.fetchall()])
        
        # Dump sales, B-grade, Mandi resales
        cursor.execute("""
            SELECT 'dump_sales' as table_name, item, NULL as party, quantity as qty, 
                   po_number, date as record_date, id 
            FROM dump_sales WHERE date = ?
            UNION ALL
            SELECT 'b_grade_sales' as table_name, item, clint as party, quantity as qty, 
                   po_number, date as record_date, id 
            FROM b_grade_sales WHERE date = ?
            UNION ALL  
            SELECT 'mandi_resales' as table_name, item, NULL as party, quantity as qty, 
                   NULL as po_number, date as record_date, id 
            FROM mandi_resales WHERE date = ?
        """, (date, date, date))
        all_data.extend([dict(row) for row in cursor.fetchall()])
    
    # Sort by ID DESC (newest first)
    all_data.sort(key=lambda x: x['id'], reverse=True)
    
    conn.close()
    return jsonify({
        'data': all_data[:50],  # Limit results
        'date': date,
        'type': data_type,
        'total': len(all_data)
    })


# 🚀 NEW GATE TRACKER ENDPOINTS
@app.route('/get_date_totals', methods=['GET'])
def get_date_totals():
    """Get 6 category totals for a specific date"""
    date = request.args.get('date')
    if not date:
        return jsonify({'error': 'date parameter required (YYYY-MM-DD)'}), 400
    
    conn = get_db()
    cursor = conn.cursor()
    
    totals = {
        'purchase_total': 0.0,
        'sales_total': 0.0,
        'bgrade_total': 0.0,
        'rejection_total': 0.0,
        'dump_total': 0.0, 
        'mandi_total': 0.0
    }
    
    # Purchase: SUM(qty_receive) WHERE ctrl_date = date
    cursor.execute("SELECT SUM(qty_receive) as total FROM purchases WHERE ctrl_date = ?", (date,))
    totals['purchase_total'] = cursor.fetchone()[0] or 0.0
    
    # Sales
    cursor.execute("SELECT SUM(quantity) as total FROM sales WHERE date = ?", (date,))
    totals['sales_total'] = cursor.fetchone()[0] or 0.0
    
    # B-Grade Sales  
    cursor.execute("SELECT SUM(quantity) as total FROM b_grade_sales WHERE date = ?", (date,))
    totals['bgrade_total'] = cursor.fetchone()[0] or 0.0
    
    # Rejection Received
    cursor.execute("SELECT SUM(quantity) as total FROM rejection_received WHERE ctrl_date = ?", (date,))
    totals['rejection_total'] = cursor.fetchone()[0] or 0.0
    
    # Dump Sales
    cursor.execute("SELECT SUM(quantity) as total FROM dump_sales WHERE date = ?", (date,))
    totals['dump_total'] = cursor.fetchone()[0] or 0.0
    
    # Mandi Resales
    cursor.execute("SELECT SUM(quantity) as total FROM mandi_resales WHERE date = ?", (date,))
    totals['mandi_total'] = cursor.fetchone()[0] or 0.0
    
    conn.close()
    return jsonify(totals)


@app.route('/get_max_gate_number', methods=['GET'])
def get_max_gate_number():
    """Get next available gate number"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT COALESCE(MAX(CAST(gate_number AS INTEGER)), 0) + 1 as next_gate FROM gate_tracker")
    result = cursor.fetchone()[0]
    conn.close()
    return jsonify({'next_gate': int(result)})


@app.route('/insert_gate_record', methods=['POST'])
def insert_gate_record():
    """Insert gate record with totals snapshot.

    If frontend sends `gate_number`, use it.
    Otherwise fallback to auto next (MAX+1).
    """
    data = request.json
    conn = get_db()
    cursor = conn.cursor()

    # If user manually provided gate_number, use it.
    requested_gate = data.get('gate_number')
    try:
        requested_gate_int = int(requested_gate) if requested_gate is not None else None
    except (TypeError, ValueError):
        requested_gate_int = None

    if requested_gate_int is not None:
        gate_to_use = requested_gate_int
    else:
        # Get next gate number atomically
        cursor.execute(
            "SELECT COALESCE(MAX(CAST(gate_number AS INTEGER)), 0) + 1 as next_gate FROM gate_tracker"
        )
        gate_to_use = cursor.fetchone()[0]

    cursor.execute('''
        INSERT INTO gate_tracker (
            gate_number, record_date, purchase_total, sales_total, bgrade_total, 
            rejection_total, dump_total, mandi_total, vehicle_number, driver_name, 
            party_name, remarks
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        gate_to_use,
        data.get('record_date'),
        data.get('purchase_total', 0),
        data.get('sales_total', 0),
        data.get('bgrade_total', 0),
        data.get('rejection_total', 0),
        data.get('dump_total', 0),
        data.get('mandi_total', 0),
        data.get('vehicle_number'),
        data.get('driver_name'),
        data.get('party_name'),
        data.get('remarks')
    ))

    gate_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return jsonify({'gate_id': gate_id, 'gate_number': gate_to_use})


@app.route('/get_gate_records', methods=['GET'])
def get_gate_records():
    """Get recent gate records"""
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('limit', 20, type=int)
    result = _get_paginated_data('gate_tracker', page, per_page)
    return jsonify(result)


@app.route('/insert_admin_report', methods=['POST'])
def insert_admin_report():
    """Save the report for (item, date). Values are recalculated on the server
    from the entries (so they always match the data; pcs for papaya/pineapple).
    If the report already exists (e.g. it was generated automatically), it is
    updated instead of rejected."""
    row = request.get_json(silent=True) or {}
    item = row.get('item') or row.get('iteam')
    report_date = _to_iso_date(row.get('date'))
    if not item or not report_date:
        return jsonify({'success': False, 'message': 'item and date are required'}), 400

    with _REPORT_LOCK:
        conn = _report_conn()
        try:
            conn.execute('BEGIN IMMEDIATE')
            computed = _compute_admin_report(conn, item, report_date)
            inserted_id, created = _upsert_admin_report(conn, computed)
            conn.commit()
        finally:
            conn.close()
    return jsonify({
        'success': True,
        'id': inserted_id,
        'message': 'Report saved' if created else 'Report updated with latest data',
    })


@app.route('/update_admin_report', methods=['PUT'])
def update_admin_report():
    row = request.get_json(silent=True) or {}
    report_id = row.get('id')

    if not report_id:
        return jsonify({
            'success': False,
            'message': 'Report ID is required'
        }), 400

    conn = get_db()
    cursor = conn.cursor()

    try:
        # Prevent duplicate item + date, except this same report.
        cursor.execute("""
            SELECT id
            FROM admin_report
            WHERE date = ? AND item = ? AND id != ?
        """, (row.get('date'), row.get('item'), report_id))

        if cursor.fetchone():
            return jsonify({
                'success': False,
                'message': 'A report for this item and date already exists'
            }), 409

        cursor.execute("""
            UPDATE admin_report
            SET date = ?,
                item = ?,
                stock_today = ?,
                stock_next_day = ?,
                purchase_received = ?,
                rejection_received = ?,
                vendor_rejection = ?,
                sales = ?,
                dump_sale = ?,
                mandi_resale = ?,
                b_grade_sales = ?,
                total_quantity = ?,
                total_sales = ?,
                check_stock = ?
            WHERE id = ?
        """, (
            row.get('date'),
            row.get('item'),
            row.get('stock_today'),
            row.get('stock_next_day'),
            row.get('purchase_received'),
            row.get('rejection_received'),
            row.get('vendor_rejection'),
            row.get('sales'),
            row.get('dump_sale'),
            row.get('mandi_resale'),
            row.get('b_grade_sales'),
            row.get('total_quantity'),
            row.get('total_sales'),
            row.get('check_stock'),
            report_id
        ))

        if cursor.rowcount == 0:
            return jsonify({
                'success': False,
                'message': 'Report not found'
            }), 404

        conn.commit()

        return jsonify({
            'success': True,
            'message': 'Report updated successfully'
        })

    except Exception as e:
        conn.rollback()
        return jsonify({
            'success': False,
            'message': str(e)
        }), 500

    finally:
        conn.close()


@app.route('/delete_admin_report/<int:report_id>', methods=['DELETE'])
def delete_admin_report(report_id):
    conn = get_db()
    cursor = conn.cursor()

    try:
        cursor.execute(
            "DELETE FROM admin_report WHERE id = ?",
            (report_id,)
        )

        if cursor.rowcount == 0:
            return jsonify({
                'success': False,
                'message': 'Report not found'
            }), 404

        conn.commit()

        return jsonify({
            'success': True,
            'message': 'Report deleted successfully'
        })

    except Exception as e:
        conn.rollback()
        return jsonify({
            'success': False,
            'message': str(e)
        }), 500

    finally:
        conn.close()






# ---------------- Admin Report: all items for a range of control dates ----------------
_REPORT_EXPORT_COLUMNS = [
    ('stock_today', 'Opening stock'), ('purchase_received', 'Purchase received'),
    ('rejection_received', 'Rejection received'), ('vendor_rejection', 'Vendor return'),
    ('total_quantity', 'Total quantity'), ('sales', 'Sales'), ('dump_sale', 'Dump'),
    ('mandi_resale', 'Mandi'), ('b_grade_sales', 'B grade sales'), ('total_sales', 'Total sales'),
    ('stock_next_day', 'Closing stock (next day stock update)'), ('check_stock', 'Difference (check stock)'),
]


def _report_rows_for_range(start, end):
    """Every automatically generated report (all items) between the control
    dates, recalculated, sorted by date then item."""
    _process_report_queue_safe(timeout=60)
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('SELECT DISTINCT date, item FROM admin_report WHERE date BETWEEN ? AND ?', (start, end))
        pairs = sorted(cur.fetchall(), key=lambda p: (p[0], str(p[1]).lower()))
        rows, seen = [], set()
        for d, item in pairs:
            r = _compute_admin_report(conn, item, d, keep_kg=True)
            key = (d, _norm_item(r['item']))
            if key in seen:
                continue
            seen.add(key)
            suffix = '_pcs' if r['is_pcs_item'] else ''
            out = {'date': d, 'item': r['item'], 'unit': r['unit']}
            for f, _label in _REPORT_EXPORT_COLUMNS:
                out[f] = r[f + suffix]
            rows.append(out)
        return rows
    finally:
        conn.close()


@app.route('/admin_report/range', methods=['GET'])
def admin_report_range():
    """Reports of all items for a range of control dates, datewise.
    ?start=YYYY-MM-DD&end=YYYY-MM-DD   (JSON)"""
    start = _to_iso_date(request.args.get('start'))
    end = _to_iso_date(request.args.get('end'))
    if not start or not end:
        return jsonify({'success': False, 'message': 'start and end dates are required'}), 400
    if start > end:
        start, end = end, start
    rows = _report_rows_for_range(start, end)
    return jsonify({'success': True, 'start': start, 'end': end, 'count': len(rows),
                    'columns': [{'key': k, 'label': l} for k, l in _REPORT_EXPORT_COLUMNS], 'data': rows})


def _report_range_xlsx(start, end):
    """Excel bytes and file name (also used by the daily e-mail)."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
    except ImportError:
        raise RuntimeError('The server needs the openpyxl package: pip install openpyxl')
    import io as _io

    rows = _report_rows_for_range(start, end)
    headers = ['Date', 'Item', 'Unit'] + [l for _k, l in _REPORT_EXPORT_COLUMNS]
    bold = Font(bold=True)
    head_fill = PatternFill('solid', fgColor='DDE3F0')
    day_fill = PatternFill('solid', fgColor='F2F2F2')

    def as_row(r):
        return [datetime.strptime(r['date'], '%Y-%m-%d').strftime('%d-%m-%Y'), r['item'], r['unit']] + \
               [round(r[k], 3) if isinstance(r[k], (int, float)) else r[k] for k, _l in _REPORT_EXPORT_COLUMNS]

    def fill_sheet(ws, data, shade_days):
        ws.append(headers)
        for c in ws[1]:
            c.font, c.fill = bold, head_fill
        prev, shade = None, False
        for r in data:
            if r['date'] != prev:
                shade, prev = not shade, r['date']
            ws.append(as_row(r))
            if shade_days and shade:
                for c in ws[ws.max_row]:
                    c.fill = day_fill
        for col in ws.columns:
            width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(9, width + 2), 40)
        ws.freeze_panes = 'D2'
        ws.auto_filter.ref = ws.dimensions

    wb = Workbook()
    ws = wb.active
    ws.title = 'All dates'
    fill_sheet(ws, rows, shade_days=True)
    days = sorted({r['date'] for r in rows})
    if len(days) <= 31:
        for d in days:
            fill_sheet(wb.create_sheet(datetime.strptime(d, '%Y-%m-%d').strftime('%d-%m-%Y')),
                       [r for r in rows if r['date'] == d], shade_days=False)
    if not rows:
        ws.append([f'No reports for {start} to {end}. Reports are made automatically once the next day\'s stock update is entered.'])
    try:  # packaging material: opening / received / closing / consumption by control date
        conn_p = _report_conn()
        try:
            _packaging_inventory_sheets(wb, _packaging_inventory(conn_p.cursor(), start, end))
        finally:
            conn_p.close()
    except Exception as e:
        print('packaging sheets in admin report:', e)
    buf = _io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = f'Admin_Report_{start}' + ('' if start == end else f'_to_{end}') + '.xlsx'
    return buf.getvalue(), name


@app.route('/admin_report/export_range', methods=['GET'])
def admin_report_export_range():
    """Excel of the reports of all items for a range of control dates.
    Sheet 'All dates': every report, date by date (items A-Z within a date);
    plus one sheet per date when the range is 31 days or less."""
    start = _to_iso_date(request.args.get('start'))
    end = _to_iso_date(request.args.get('end'))
    if not start or not end:
        return jsonify({'success': False, 'message': 'start and end dates are required'}), 400
    if start > end:
        start, end = end, start
    try:
        data, name = _report_range_xlsx(start, end)
    except RuntimeError as e:
        return jsonify({'success': False, 'message': str(e)}), 500
    import io as _io
    from flask import send_file
    return send_file(_io.BytesIO(data), as_attachment=True, download_name=name,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@app.route('/get_admin_report', methods=['GET'])
def get_admin_report():
    _process_report_queue_safe()
    page = request.args.get('page', type=int)

    if page is not None:
        # Admin dashboard / report screen: paginated envelope (date + search).
        result = _get_paginated_data(
            'admin_report',
            page,
            request.args.get('limit', 50, type=int),
            start_date=request.args.get('start_date'),
            end_date=request.args.get('end_date'),
            search=request.args.get('search'),
            search_fields=['item', 'date'],
            # ?order=datewise: oldest date first, items A-Z within a date
            order_by='date ASC, item COLLATE NOCASE ASC' if request.args.get('order') == 'datewise' else None,
        )
        return jsonify(result)

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT *
        FROM admin_report
        ORDER BY id DESC
    """)

    columns = [c[0] for c in cursor.description]

    rows = [
        dict(zip(columns, row))
        for row in cursor.fetchall()
    ]

    conn.close()

    return jsonify({'data': rows})

@app.route('/get_stock_items', methods=['GET'])
def get_stock_items():
    conn = None

    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        today = datetime.now().strftime('%Y-%m-%d')

        cursor.execute("""
            SELECT MAX(date) AS latest_date
            FROM stock_updates
            WHERE date < ?
        """, (today,))

        result = cursor.fetchone()

        if not result or not result["latest_date"]:
            return jsonify({
                "success": True,
                "count": 0,
                "items": []
            })

        latest_date = result["latest_date"]

        # print("Latest Date:", latest_date)

        cursor.execute("""
            SELECT DISTINCT TRIM(item) AS item
            FROM stock_updates
            WHERE date = ?
              AND item IS NOT NULL
              AND TRIM(item) <> ''
            ORDER BY item ASC
        """, (latest_date,))

        rows = cursor.fetchall()
        items = [row["item"] for row in rows]
        # print(items)

        return jsonify({
            "success": True,
            "date": latest_date,
            "count": len(items),
            "items": items
        })

    except Exception as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500

    finally:
        if conn:
            conn.close()



@app.route('/get_recent_purchase_tags', methods=['GET'])
def get_recent_purchase_tags():
    conn = sqlite3.connect('mydata.db')
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.execute("""
        SELECT item, item_tag, po_number
        FROM purchases
        WHERE ctrl_date >= date('now', '-15 day')
    """)

    rows = [dict(r) for r in cur.fetchall()]
    conn.close()

    return jsonify(rows)




@app.route('/get_so_by_client_and_date', methods=['GET'])
def get_so_by_client_and_date():
    client_name = request.args.get('client_name', '').strip().lower()
    ctrl_date = request.args.get('ctrl_date', '').strip()

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.execute("""
        SELECT so_number, client_name, date_of_dispatch
        FROM generated_sos
        WHERE date_of_dispatch = ?
    """, (ctrl_date,))

    rows = cur.fetchall()
    conn.close()

    for row in rows:
        db_clients = (row['client_name'] or '').lower()

        # split multiple clients
        clients = [c.strip() for c in db_clients.split(',')]

        for c in clients:
            if c == client_name:
                return {
                    "success": True,
                    "so_number": row['so_number']
                }

    return {
        "success": False,
        "so_number": ""
    }




# =====================================================================
# PURCHASE RULES  (PO / purchase entry / packaging entry)
# ---------------------------------------------------------------------
# * Every PO line needs a unit (kg, g, ton, pcs, box, bag) and a rate > 0.
# * A purchase entry (GRN) needs a CTRL date and a PO number that exists,
#   and its item must be on that PO. Its rate is always the PO rate.
# * Packaging items (marked in Admin > Item Settings) can only be entered in
#   Packaging Material Entry; fruit/vegetable items only in Purchase Entry.
# The checks run in a before_request hook, so every screen that writes
# these tables (purchase entry, packaging entry, inventory edit dialog,
# PO screens) gets the same rules.
# =====================================================================
_PO_UNITS = {'kg', 'g', 'ton', 'pcs', 'box', 'bag'}
_WEIGHT_TO_KG = {'g': 0.001, 'kg': 1.0, 'ton': 1000.0}
_COUNT_UNITS = {'pcs': 'pcs', 'pc': 'pcs', 'piece': 'pcs', 'pieces': 'pcs', 'nos': 'pcs', 'no': 'pcs',
                'box': 'box', 'boxes': 'box', 'bag': 'bag', 'bags': 'bag'}


def _unit_family(unit):
    """('weight', factor_to_kg) | ('count', 'pcs'|'box'|'bag') | (None, None)"""
    u = _norm_unit(unit)
    if u in _GRAM_UNITS:
        return 'weight', 0.001
    if u in ('kg', 'kgs', 'kilo', 'kilos', 'kilogram', 'kilograms'):
        return 'weight', 1.0
    if u in ('ton', 'tons', 'tonne', 'tonnes', 't'):
        return 'weight', 1000.0
    if u in _COUNT_UNITS:
        return 'count', _COUNT_UNITS[u]
    if u and not u.replace('.', '').isdigit():
        # any other unit a PO can be made in (crate, dozen, bunch, packet...):
        # counted as units of its own - number of units x rate per unit
        if len(u) > 3 and u.endswith('s') and not u.endswith('ss'):
            u = u[:-1]
        return 'count', u
    return None, None


def _qty_in_po_unit(qty, unit, po_unit):
    """Quantity converted into the PO's unit, or None when the units don't
    match (e.g. PO in box, entry in kg). A blank entry unit is taken as the
    PO unit."""
    q = _num(qty)
    if not str(unit or '').strip():
        return q
    fam, f = _unit_family(unit)
    pfam, pf = _unit_family(po_unit)
    if fam is None or pfam is None or fam != pfam:
        return None
    if fam == 'weight':
        return q * f / pf
    return q if f == pf else None


def _item_settings_map(cursor):
    """{normalized item: {'is_packaging': bool, 'avg_piece_weight_kg': float|None}}"""
    try:
        cursor.execute('SELECT item_key, is_packaging, avg_piece_weight_kg, stock_in_pcs, needs_unit FROM item_settings')
    except sqlite3.OperationalError:
        try:
            cursor.execute('SELECT item_key, is_packaging, avg_piece_weight_kg, NULL, 0 FROM item_settings')
        except sqlite3.OperationalError:
            return {}
    return {k: {'is_packaging': bool(p), 'avg_piece_weight_kg': w,
                'stock_in_pcs': None if sp is None else bool(sp), 'needs_unit': bool(nu)}
            for k, p, w, sp, nu in cursor.fetchall()}


# ---------- daily average weight per piece (papaya / pineapple) ----------
def _daily_weights_upto(cur, date):
    """{item_key: weight} - latest daily weight entered on or before `date`."""
    try:
        cur.execute('SELECT item_key, avg_piece_weight_kg FROM item_daily_weights WHERE date <= ? ORDER BY date', (date,))
    except sqlite3.OperationalError:
        return {}
    out = {}
    for k, w in cur.fetchall():
        if w:
            out[k] = w
    return out


def _settings_on(cur, date, base=None):
    """Item settings where the piece weight is the one valid on `date`
    (daily weight entered that day or the latest before it; else the default in Item Settings)."""
    base = base if base is not None else _item_settings_map(cur)
    out = {k: dict(v) for k, v in base.items()}
    for k, w in _daily_weights_upto(cur, date).items():
        out.setdefault(k, {'is_packaging': False, 'avg_piece_weight_kg': None})['avg_piece_weight_kg'] = w
    return out


def _weight_on(cur, item, date, settings=None):
    k = _norm_item(item)
    if date:
        try:
            cur.execute('SELECT avg_piece_weight_kg FROM item_daily_weights WHERE item_key = ? AND date <= ? '
                        'AND avg_piece_weight_kg > 0 ORDER BY date DESC LIMIT 1', (k, str(date)[:10]))
            r = cur.fetchone()
            if r:
                return r[0]
        except sqlite3.OperationalError:
            pass
    base = settings if settings is not None else _item_settings_map(cur)
    return base.get(k, {}).get('avg_piece_weight_kg')


def _is_packaging_item(cursor, item):
    s = _item_settings_map(cursor).get(_norm_item(item))
    return bool(s and s['is_packaging'])


def _find_po_line(cursor, po_number, item):
    """PO line (dict) for po_number + item (spelling-insensitive), or None."""
    cursor.execute(
        'SELECT id, po_number, item_name, vendor_name, rate, unit, qty_ordered, expected_date '
        'FROM generated_pos WHERE TRIM(po_number) = TRIM(?)',
        (str(po_number or ''),),
    )
    rows = cursor.fetchall()
    canon, aliases = _load_item_catalog(cursor)
    key = _norm_item(item)
    target = _resolve_item(item, canon, aliases)
    for r in rows:
        if _norm_item(r[2]) == key or (target and _resolve_item(r[2], canon, aliases) == target):
            return {'id': r[0], 'po_number': r[1], 'item_name': r[2], 'vendor_name': r[3],
                    'rate': _num(r[4]), 'unit': r[5], 'qty_ordered': r[6], 'expected_date': r[7]}
    return {'po_exists': bool(rows)}


def _validate_po_payload(row):
    unit = _norm_unit(row.get('unit'))
    if unit not in _PO_UNITS:
        return f"Unit is required for every PO item (kg, g, ton, pcs, box or bag). Got '{row.get('unit') or ''}'."
    if _num(row.get('rate')) <= 0:
        return 'Rate is required for every PO item and must be more than 0.'
    if 'expected_date' in row and not _to_iso_date(row.get('expected_date')):
        return 'Expected date is required for every PO item.'
    for f in ('item_name', 'po_number', 'vendor_name'):
        if f in row and not str(row.get(f) or '').strip():
            return f"{f.replace('_', ' ').capitalize()} is required."
    row['unit'] = unit
    return None


def _validate_receipt_payload(cursor, row, kind, is_update=False, stored=None):
    """kind = 'produce' (purchases) or 'packaging' (packaging_materials).
    Checks the entry and sets row['rate'] to the PO rate. Returns error text or None.
    Editing an existing entry (is_update, stored = the saved row): a rate changed by
    the user is kept (row['_rate_change'] is set so it can be logged and alerted);
    old entries without CTRL date / no longer marked packaging can still be edited."""
    ctrl = _to_iso_date(row.get('ctrl_date'))
    if not ctrl and is_update:
        ctrl = _to_iso_date(row.get('date'))
    if not ctrl:
        return 'CTRL date is required.'
    row['ctrl_date'] = ctrl
    item = str(row.get('item') or '').strip()
    po_number = str(row.get('po_number') or '').strip()
    if not item:
        return 'Item is required.'
    if not po_number:
        return 'PO number is required. Select the PO this material was received against.'
    po = _find_po_line(cursor, po_number, item)
    if 'rate' not in po:
        if not po.get('po_exists'):
            return f"PO number '{po_number}' does not exist."
        return f"'{item}' is not on PO {po_number}."
    is_pack = _is_packaging_item(cursor, po['item_name'])
    if is_update:
        is_pack = kind == 'packaging'  # an existing entry stays where it is
    if kind == 'produce' and is_pack:
        return f"'{po['item_name']}' is a packaging item. Enter it in Packaging Material Entry."
    if kind == 'packaging' and not is_pack:
        return (f"'{po['item_name']}' is not marked as a packaging item. "
                'Mark it in Admin > Item Settings, or enter it in Purchase Entry.')
    no_po_rate = po['rate'] <= 0
    if no_po_rate and not is_update:
        return f"PO {po_number} has no rate for '{po['item_name']}'. Correct the PO first."
    if not _norm_unit(po['unit']) and not is_update:
        return f"PO {po_number} has no unit for '{po['item_name']}'. Correct the PO first."
    for qty_f, unit_f, label in (('qty_receive', 'unit_receive', 'received'),
                                 ('qty_accept', 'unit_accept', 'accepted'),
                                 ('qty_reject', 'unit_reject', 'rejected')):
        if row.get(qty_f) not in (None, '') and _num(row.get(qty_f)) != 0:
            if (kind == 'produce' and _count_po_unit(po['unit'])
                    and _unit_family(row.get(unit_f))[0] == 'weight'):
                continue  # PO per box / bag / piece: kg + number of boxes (checked on save)
            if _norm_unit(po['unit']) and _qty_in_po_unit(row.get(qty_f), row.get(unit_f), po['unit']) is None:
                return (f"PO {po_number} is in '{po['unit']}', but the {label} quantity is in "
                        f"'{row.get(unit_f)}'. Enter it in {po['unit']}"
                        f"{' (or g)' if _unit_family(po['unit'])[0] == 'weight' else ''}.")
    if _num(row.get('qty_receive')) <= 0:
        return 'Quantity received is required.'
    row['item'] = po['item_name']
    entry_rate = _num(row.get('rate'))
    old_rate = _num((stored or {}).get('rate'))
    if is_update and entry_rate > 0 and (abs(entry_rate - old_rate) > 1e-9 or (stored or {}).get('rate_overridden')):
        # rate changed by the user (or changed earlier): kept, logged, shown in the alerts
        if abs(entry_rate - old_rate) > 1e-9:
            row['_rate_change'] = (old_rate, entry_rate, po['rate'])
    elif not no_po_rate:
        row['rate'] = po['rate']  # otherwise the rate comes from the PO
    elif is_update and old_rate > 0:
        row['rate'] = old_rate
    if kind == 'packaging':
        accepted = row.get('qty_accept')
        use_qty, use_unit = (accepted, row.get('unit_accept')) if _num(accepted) > 0 else (row.get('qty_receive'), row.get('unit_receive'))
        row['total_value'] = round((_qty_in_po_unit(use_qty, use_unit, po['unit']) or 0) * _num(row.get('rate')), 2)
        row['amount_due'] = round(row['total_value'] - _num(row.get('amount_paid')), 2)
    return None


@app.before_request
def _enforce_purchase_rules():
    ep = request.path.rstrip('/')
    if request.method not in ('POST', 'PUT'):
        return None
    if ep not in ('/insert_generated_po', '/update_po_item', '/insert_purchase', '/update_purchase',
                  '/insert_packaging_material', '/update_packaging_material'):
        return None
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return None
    row = payload.get('data') if ep.startswith('/update') and isinstance(payload.get('data'), dict) else payload
    from flask import g as _g
    _g.orig_receipt_payload = dict(row)  # as sent, before the PO rate / names are filled in
    if ep in ('/insert_generated_po', '/update_po_item'):
        err = _validate_po_payload(row)
    else:
        conn = _report_conn()
        try:
            cur = conn.cursor()
            kind = 'packaging' if 'packaging' in ep else 'produce'
            table = 'packaging_materials' if kind == 'packaging' else 'purchases'
            is_update = ep.startswith('/update')
            stored = None
            if is_update and row.get('id') not in (None, ''):
                found = _stored_rows(cur, table, [row.get('id')])
                stored = found[0] if found else None
            # an edit may send only some fields: check the entry as it will be saved
            check = {**(stored or {}), **{k: v for k, v in row.items() if not (is_update and v in (None, '') and k in (
                'ctrl_date', 'date', 'item', 'po_number', 'vendor'))}}
            err = _validate_receipt_payload(cur, check, kind, is_update=is_update, stored=stored)
            if not err:
                for k in ('rate', 'item', 'ctrl_date', 'total_value', 'amount_due'):
                    if k in check and (k in row or k in ('rate', 'item')):
                        row[k] = check[k]
                if is_update and not row.get('ctrl_date') and check.get('ctrl_date'):
                    row['ctrl_date'] = check['ctrl_date']
                locked = (request.headers.get('X-Edit-Context') == 'dashboard' and stored
                          and _entry_locked(cur, table, stored))  # refused next by the edit permission check
                if check.get('_rate_change') and stored and not locked:
                    old, new, po_rate = check['_rate_change']
                    cur.execute(f'UPDATE {table} SET rate_overridden = 1 WHERE id = ?', (stored['id'],))
                    cur.execute('INSERT INTO rate_change_log (table_name, entry_id, ctrl_date, po_number, item, vendor, '
                                'old_rate, new_rate, po_rate, changed_at, changed_from) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                                (table, stored['id'], check.get('ctrl_date'), check.get('po_number'), check.get('item'),
                                 check.get('vendor'), old, new, po_rate, _ist_now().strftime('%Y-%m-%d %H:%M'),
                                 'outside Admin' if request.headers.get('X-Edit-Context') == 'dashboard' else 'Admin'))
                    conn.commit()
        finally:
            conn.close()
    if err:
        return jsonify({'success': False, 'error': err, 'message': err}), 400
    return None


def _count_po_unit(po_unit):
    """'box' / 'bag' / 'pcs' / 'crate'... when the PO is priced per unit (not by weight), else None."""
    fam, u = _unit_family(po_unit)
    return u if fam == 'count' else None


def _purchase_count_qty(row, which, po_unit):
    """PO priced per box / bag / piece, entry quantity in kg: the number of
    boxes (pcs column) is the quantity in the PO unit. which = 'accept' | 'receive'.
    Returns None when this does not apply (or no count was entered)."""
    if not _count_po_unit(po_unit):
        return None
    unit = row.get(f'unit_{which}')
    if _unit_family(unit)[0] != 'weight':
        return None
    p = _num(row.get(f'pcs_{which}'))
    if p > 0:
        return p
    if which == 'accept':
        # accepted kg without accepted boxes: boxes received in proportion
        pr = _num(row.get('pcs_receive'))
        kr = _qty_to_kg(row.get('qty_receive'), row.get('unit_receive'))
        ka = _qty_to_kg(row.get('qty_accept'), unit)
        if pr > 0 and kr > 0 and ka > 0:
            return pr * min(ka / kr, 1.0)
    return None


def _purchase_pcs_error(row):
    """Purchase against a PO in boxes / bags / pieces: the count is mandatory
    together with the kg. Returns an error message or None."""
    if not row.get('po_number'):
        return None
    conn = _report_conn()
    try:
        po = _find_po_line(conn.cursor(), row.get('po_number'), row.get('item'))
    finally:
        conn.close()
    cu = _count_po_unit(po.get('unit')) if 'unit' in po else None
    if not cu or _unit_family(row.get('unit_receive'))[0] == 'count':
        return None  # PO by weight, or quantity entered directly in the PO unit
    name = 'pieces' if cu == 'pcs' else cu + ('es' if cu.endswith(('x', 's')) else 's')
    if _num(row.get('pcs_receive')) <= 0:
        return f"PO {row.get('po_number')} is in {cu}: enter the number of {name} received along with the kg"
    if _num(row.get('qty_accept')) > 0 and _num(row.get('pcs_accept')) <= 0:
        return f"PO {row.get('po_number')} is in {cu}: enter the number of {name} accepted along with the accepted kg"
    return None


def _accept_amount(row, rate):
    """rate x accepted quantity (converted into the PO unit)."""
    conn = _report_conn()
    try:
        po = _find_po_line(conn.cursor(), row.get('po_number'), row.get('item'))
    finally:
        conn.close()
    qty = row.get('qty_accept')
    if 'unit' in po:
        c = _purchase_count_qty(row, 'accept', po['unit'])
        if c is not None:
            return rate * c  # boxes accepted x rate per box
        q = _qty_in_po_unit(qty, row.get('unit_accept'), po['unit'])
        if q is not None:
            return rate * q
    return rate * _num(qty)


# ---------- PO status: cancel a PO whose material did not come ----------
def _setup_po_status():
    conn = _report_conn()
    try:
        for col, typ in (('po_status', "TEXT DEFAULT 'open'"), ('status_changed_at', 'TEXT'), ('status_reason', 'TEXT'),
                         ('status_changes', 'INTEGER DEFAULT 0')):
            try:
                conn.execute(f'ALTER TABLE generated_pos ADD COLUMN {col} {typ}')
            except sqlite3.OperationalError:
                pass
        conn.execute('''CREATE TABLE IF NOT EXISTS po_status_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, po_number TEXT, old_status TEXT, new_status TEXT,
            reason TEXT, with_admin INTEGER, changed_at TEXT)''')
        conn.commit()
    finally:
        conn.close()


@app.route('/po/status', methods=['POST'])
def po_status():
    """{"po_number", "status": "cancelled"|"open", "reason"}
    A PO can be cancelled ONCE from the dashboard (material did not come). Any later
    change of its status (re-open, cancel again) needs the Admin password (X-Admin-Key).
    Cancelled POs are not offered in Purchase / Packaging Entry."""
    b = request.get_json(silent=True) or {}
    po = str(b.get('po_number') or '').strip()
    status = str(b.get('status') or '').strip().lower()
    if not po or status not in ('cancelled', 'open'):
        return jsonify({'success': False, 'message': "po_number and status ('cancelled' or 'open') are needed"}), 400
    is_admin = _check_admin_key(request.headers.get('X-Admin-Key') or '')
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT COALESCE(po_status, 'open'), COALESCE(status_changes, 0) FROM generated_pos WHERE TRIM(po_number) = ?", (po,))
        rows = cur.fetchall()
        if not rows:
            return jsonify({'success': False, 'message': f'PO {po} not found'}), 404
        old = 'cancelled' if any(r[0] == 'cancelled' for r in rows) else 'open'
        changes = max(r[1] for r in rows)
        if old == status:
            return jsonify({'success': True, 'status': status, 'message': f'PO {po} is already {status}'})
        if not is_admin and (status != 'cancelled' or changes > 0):
            return jsonify({'success': False, 'needs_admin': True,
                            'message': 'This PO status was changed before - changing it again needs the Admin password'}), 403
        if status == 'cancelled':
            cur.execute("SELECT COUNT(*) FROM purchases WHERE TRIM(po_number) = ?", (po,))
            n = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM packaging_materials WHERE TRIM(po_number) = ?", (po,))
            n += cur.fetchone()[0]
            if n and not is_admin:
                return jsonify({'success': False, 'needs_admin': True,
                                'message': f'PO {po} already has {n} purchase / packaging entr{"y" if n == 1 else "ies"} - '
                                           'cancelling it needs the Admin password'}), 403
        at = _ist_now().strftime('%Y-%m-%d %H:%M')
        cur.execute('UPDATE generated_pos SET po_status = ?, status_changed_at = ?, status_reason = ?, '
                    'status_changes = COALESCE(status_changes, 0) + 1 WHERE TRIM(po_number) = ?',
                    (status, at, (b.get('reason') or '').strip() or None, po))
        cur.execute('INSERT INTO po_status_log (po_number, old_status, new_status, reason, with_admin, changed_at) VALUES (?,?,?,?,?,?)',
                    (po, old, status, b.get('reason'), 1 if is_admin else 0, at))
        conn.commit()
        return jsonify({'success': True, 'status': status, 'message': f'PO {po} {"cancelled" if status == "cancelled" else "opened again"}'})
    finally:
        conn.close()


# ---------- PO lines for the purchase / packaging entry screens ----------
@app.route('/get_pos_for_entry', methods=['GET'])
def get_pos_for_entry():
    """PO lines a purchase (kind=produce) or packaging (kind=packaging) entry
    can be made against, for a CTRL date.
    Lines whose expected date = CTRL date have date_match = true.
    include_other_dates=1 also returns lines expected 15 days before to
    7 days after the CTRL date (date_match = false) for late/early deliveries."""
    ctrl = _to_iso_date(request.args.get('ctrl_date'))
    if not ctrl:
        return jsonify({'error': 'ctrl_date (yyyy-MM-dd) is required'}), 400
    kind = request.args.get('kind', 'produce')
    other = str(request.args.get('include_other_dates', '')).lower() in ('1', 'true', 'yes')
    lo, hi = (_shift_date(ctrl, -15), _shift_date(ctrl, 7)) if other else (ctrl, ctrl)
    conn = _report_conn()
    try:
        cur = conn.cursor()
        settings = _item_settings_map(cur)
        cur.execute(
            'SELECT po_number, item_name, vendor_name, rate, unit, qty_ordered, expected_date '
            "FROM generated_pos WHERE expected_date BETWEEN ? AND ? AND COALESCE(po_status, 'open') <> 'cancelled' "
            'ORDER BY expected_date, po_number',
            (lo, hi),
        )
        lines = []
        for po_number, item, vendor, rate, unit, qty, exp in cur.fetchall():
            is_pack = bool(settings.get(_norm_item(item), {}).get('is_packaging'))
            if (kind == 'packaging') != is_pack:
                continue
            table = 'packaging_materials' if kind == 'packaging' else 'purchases'
            cur.execute(
                f'SELECT qty_receive, unit_receive FROM {table} WHERE TRIM(po_number) = TRIM(?) AND norm_item(item) = ?',
                (po_number, _norm_item(item)),
            )
            received = sum((_qty_in_po_unit(q, u, unit) or 0) for q, u in cur.fetchall())
            problem = None
            if _num(rate) <= 0:
                problem = 'PO has no rate - correct the PO first'
            elif not _norm_unit(unit):
                problem = 'PO has no unit - correct the PO first'
            lines.append({
                'po_number': po_number, 'item_name': item, 'vendor_name': vendor,
                'rate': _num(rate), 'unit': unit, 'qty_ordered': _num(qty),
                'received_so_far': round(received, 3), 'expected_date': exp,
                'date_match': exp == ctrl, 'problem': problem,
            })
        return jsonify({'ctrl_date': ctrl, 'kind': kind, 'data': lines})
    finally:
        conn.close()


# ---------- item settings: packaging flag + average piece weight ----------
@app.route('/get_item_settings', methods=['GET'])
def get_item_settings():
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, _ = _load_item_catalog(cur)
        settings = _item_settings_map(cur)
        data = []
        for key, name in sorted(canon.items(), key=lambda kv: kv[1].lower()):
            s = settings.get(key, {})
            data.append({
                'item': name,
                'is_packaging': bool(s.get('is_packaging')),
                'avg_piece_weight_kg': s.get('avg_piece_weight_kg'),
                'is_pcs_item': _is_pcs_item(name),
                'stock_in_pcs': s.get('stock_in_pcs'),
                'needs_unit': bool(s.get('needs_unit')) and s.get('stock_in_pcs') is None,
            })
        return jsonify({'success': True, 'data': data})
    finally:
        conn.close()


@app.route('/update_item_settings', methods=['POST'])
def update_item_settings():
    """JSON: {"item": "Papaya Box", "is_packaging": true, "avg_piece_weight_kg": 1.2, "admin_key": "..."}"""
    data = request.get_json(silent=True) or {}
    if not _check_admin_key(data.get('admin_key')):
        return jsonify({'success': False, 'message': 'Invalid admin password'}), 403
    item = str(data.get('item') or '').strip()
    if not item:
        return jsonify({'success': False, 'message': 'item is required'}), 400
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        name = _resolve_item(item, canon, aliases)
        if not name:
            return jsonify({'success': False, 'message': f"'{item}' is not in the Admin item list"}), 400
        cur.execute('SELECT is_packaging, avg_piece_weight_kg, stock_in_pcs, needs_unit FROM item_settings WHERE item_key = ?', (_norm_item(name),))
        old = cur.fetchone() or (0, None, None, 0)
        stock_in_pcs, needs_unit = old[2], old[3]
        if 'stock_in_pcs' in data:
            stock_in_pcs = 1 if data.get('stock_in_pcs') in (True, 1, '1', 'true') else 0
            needs_unit = 0
        is_pack = old[0] if 'is_packaging' not in data else (1 if data.get('is_packaging') in (True, 1, '1', 'true') else 0)
        weight = old[1]
        if 'avg_piece_weight_kg' in data:
            w = data.get('avg_piece_weight_kg')
            weight = None if w in (None, '') else _num(w)
            if weight is not None and weight <= 0:
                return jsonify({'success': False, 'message': 'Average weight must be more than 0'}), 400
        cur.execute(
            'INSERT OR REPLACE INTO item_settings (item_key, item_name, is_packaging, avg_piece_weight_kg, stock_in_pcs, needs_unit, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            (_norm_item(name), name, is_pack, weight, stock_in_pcs, needs_unit, datetime.now().isoformat(timespec='seconds')),
        )
        if ('stock_in_pcs' in data and old[2] != stock_in_pcs) or ('avg_piece_weight_kg' in data and old[1] != weight):
            # kg <-> pieces or default piece weight changed: recalculate this item's reports
            _queue_item_reports(cur, name)
        conn.commit()
        _PCS_CACHE['at'] = 0.0
        _process_report_queue_safe()
        return jsonify({'success': True, 'item': name, 'is_packaging': bool(is_pack), 'avg_piece_weight_kg': weight,
                        'stock_in_pcs': None if stock_in_pcs is None else bool(stock_in_pcs), 'is_pcs_item': _is_pcs_item(name)})
    finally:
        conn.close()


# =====================================================================
# GPM ANALYSIS
# ---------------------------------------------------------------------
# Item-wise GP  = Closing value + Sales - Purchases - Opening value
# Overall GP    = Closing + Sales - Purchases - Opening
#                 - Packaging (optional) - LMD/FMD (optional)
# * Dates are CTRL dates (purchase entries, packaging, LMD/FMD, uploaded
#   sales/purchase reports).
# * Purchases come from the app: accepted x PO rate + low grade x low-grade
#   rate; when accepted/low grade is not entered, WORST CASE = received x
#   PO rate.
# * Sales come from the uploaded Sales Report; product IDs are matched to
#   app items once and remembered.
# * Opening / closing stock = Admin Report (stock today on the start date,
#   stock next day on the end date), valued at the rate of the latest PO
#   received for the item. Vendor returns in the period are taken off the
#   opening stock.
# =====================================================================
def _setup_gpm_tables():
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('''CREATE TABLE IF NOT EXISTS item_settings (
            item_key TEXT PRIMARY KEY, item_name TEXT, is_packaging INTEGER DEFAULT 0,
            avg_piece_weight_kg REAL, updated_at TEXT)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS gpm_report_uploads (
            id INTEGER PRIMARY KEY AUTOINCREMENT, report_type TEXT, filename TEXT,
            uploaded_at TEXT, min_date TEXT, max_date TEXT, invoice_rows INTEGER,
            line_rows INTEGER, info_json TEXT)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS gpm_report_invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT, upload_id INTEGER, report_type TEXT,
            control_date TEXT, date_source TEXT, invoice_no TEXT, party TEXT, amount REAL)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS gpm_report_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT, upload_id INTEGER, report_type TEXT,
            control_date TEXT, date_source TEXT, invoice_no TEXT, product_key TEXT,
            product_id TEXT, product_name TEXT, qty REAL, amount REAL)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS gpm_product_map (
            product_key TEXT PRIMARY KEY, product_id TEXT, product_name TEXT,
            item_name TEXT, updated_at TEXT)''')
        try:
            cur.execute('ALTER TABLE gpm_report_invoices ADD COLUMN po_number TEXT')
        except sqlite3.OperationalError:
            pass  # column already there
        for col in ('party', 'unit', 'po_number', 'so_number', 'lot_no'):  # item rows: client, unit, PO, our SO, Lot No. (= app item tag)
            try:
                cur.execute(f'ALTER TABLE gpm_report_lines ADD COLUMN {col} TEXT')
            except sqlite3.OperationalError:
                pass
        try:
            cur.execute('ALTER TABLE gpm_report_invoices ADD COLUMN so_number TEXT')
        except sqlite3.OperationalError:
            pass
        cur.execute('CREATE INDEX IF NOT EXISTS idx_gpm_lines_date ON gpm_report_lines (report_type, control_date)')
        cur.execute('CREATE INDEX IF NOT EXISTS idx_gpm_inv_date ON gpm_report_invoices (report_type, control_date)')
        conn.commit()
    finally:
        conn.close()


# ---------- reading the uploaded Excel reports ----------
_HDR_HINTS = ('date', 'invoice', 'bill', 'party', 'amount', 'total', 'item', 'product', 'qty',
              'quantity', 'control', 'order', 'customer', 'vendor', 'supplier', 'rate', 'value')


def _hnorm(s):
    return _re.sub(r'\s+', ' ', str(s or '').replace('\n', ' ').strip().lower())


def _pick_col(headers, *groups, exclude=()):
    """First header containing all tokens of a group (groups tried in order)."""
    for tokens in groups:
        tokens = tokens if isinstance(tokens, (list, tuple)) else (tokens,)
        for i, h in enumerate(headers):
            if h and all(t in h for t in tokens) and not any(x in h for x in exclude):
                return i
    return None


def _cell_date(v):
    if v is None or v == '':
        return None
    if isinstance(v, datetime):
        return v.strftime('%Y-%m-%d')
    if hasattr(v, 'strftime'):
        return v.strftime('%Y-%m-%d')
    if isinstance(v, (int, float)) and 20000 < v < 80000:  # Excel serial date
        return (datetime(1899, 12, 30) + timedelta(days=float(v))).strftime('%Y-%m-%d')
    s = str(v).strip()
    for fmt in ('%Y-%m-%d', '%Y/%m/%d', '%d-%m-%Y', '%d/%m/%Y', '%d-%m-%y', '%d/%m/%y', '%d.%m.%Y',
                '%d %b %Y', '%d-%b-%Y', '%d-%b-%y', '%d %B %Y', '%b %d, %Y'):
        for cand in (s, s[:10]):
            try:
                return datetime.strptime(cand, fmt).strftime('%Y-%m-%d')
            except ValueError:
                continue
    return _to_iso_date(s)


def _cell_amount(v):
    if v is None or v == '':
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    neg = s.startswith('(') and s.endswith(')')
    s = _re.sub(r'[^0-9.\-]', '', s)
    try:
        f = float(s)
    except ValueError:
        return None
    return -abs(f) if neg else f


def _read_sheet_rows(ws):
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    best, best_score = None, 0
    for i, r in enumerate(rows[:15]):
        hs = [_hnorm(c) for c in r]
        score = sum(1 for h in hs if h and len(h) < 60 and any(k in h for k in _HDR_HINTS))
        if score > best_score:
            best, best_score = i, score
    if best is None or best_score < 2:
        return None, []
    headers = [_hnorm(c) for c in rows[best]]
    body = [r for r in rows[best + 1:] if any(c not in (None, '') for c in r)]
    return headers, body


def _po_key(value):
    """'PO-11395' / 'po no 11395' / 11395.0 -> '11395' (for matching PO numbers)."""
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    s = str(value).strip().upper()
    s = _re.sub(r'^(P\.?\s*O\.?|PURCHASE\s*ORDER)(?![A-Z])\s*(NO\.?|NUMBER|#)?[\s#:\-]*', '', s)
    return s.strip()


def _pick_po_col(headers):
    for i, h in enumerate(headers):
        if not h:
            continue
        if _re.search(r'(^|[^a-z])p\.?\s?o\.?([^a-z]|$)', h) or 'purchase order' in h:
            if 'date' not in h:
                return i
    for i, h in enumerate(headers):
        if h and 'order' in h and ('no' in h or 'number' in h or '#' in h) and 'date' not in h:
            return i
    return None


def _is_credit_note(v):
    t = str(v or '').lower()
    return 'credit' in t or 'return' in t


def _parse_report_workbook(data, report_type):
    """Reads a Sales/Purchase Report workbook.
    * invoice-level sheet: date (control date preferred), invoice no, party, total amount
    * item-level sheet: product ID / item, amount (+ invoice no to pick up the
      invoice's control date when the item sheet has no date)"""
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise RuntimeError('The server needs the openpyxl package: pip install openpyxl')
    import io as _io
    wb = load_workbook(_io.BytesIO(data), data_only=True, read_only=True)
    invoices, lines, info = [], [], {'sheets': {}}
    item_sheets = []
    for ws in wb.worksheets:
        headers, body = _read_sheet_rows(ws)
        if not headers:
            continue
        c_ctrl = _pick_col(headers, ('control', 'date'), ('ctrl', 'date'), 'control date')
        c_date = _pick_col(headers, ('invoice', 'date'), ('bill', 'date'), ('order', 'date'), 'date', exclude=('due', 'control', 'ctrl'))
        c_inv = _pick_col(headers, ('invoice', 'no'), ('invoice', 'number'), ('bill', 'no'), ('voucher', 'no'), ('order', 'no'), 'invoice', exclude=('date',))
        c_party = _pick_col(headers, ('party', 'name'), 'party', 'customer', 'supplier', 'vendor')
        c_pid = _pick_col(headers, ('product', 'id'), ('product', 'code'), ('item', 'code'), ('item', 'id'), 'sku')
        c_pname = _pick_col(headers, ('item', 'name'), ('product', 'name'), 'item', 'product', 'description', 'particular',
                            exclude=('code', ' id', 'qty', 'quantity', 'amount', 'rate', 'unit', 'hsn'))
        c_qty = _pick_col(headers, 'quantity', 'qty')
        c_unit = _pick_col(headers, 'unit', 'uom', exclude=('price', 'rate', 'amount', 'value', 'cost'))
        c_po = _pick_po_col(headers)
        # our order number = SO (Sales Report "Order No"; not the party's PO number / challan)
        c_order = _pick_col(headers, ('order', 'no'), ('order', 'number'),
                            exclude=('party', 'date', 'p.o', 'po.', 'challan', 'purchase'))
        c_type = _pick_col(headers, ('transaction', 'type'), ('txn', 'type'), ('voucher', 'type'), ('invoice', 'type'))
        c_lot = _pick_col(headers, ('lot',), ('batch',), ('item', 'tag'))  # Lot No. = the app's item tag of that lot
        # a "Description" / "Particulars" column alone (no quantity, no item code) is an
        # invoice-level remark, not an item - e.g. the "Sale Report" sheet of the billing software
        weak_name = c_pname is not None and any(w in headers[c_pname] for w in ('description', 'particular', 'narration', 'remark'))
        is_item_sheet = c_pid is not None or (c_pname is not None and (c_qty is not None or not weak_name))
        if is_item_sheet:
            c_amt = _pick_col(headers, ('net', 'amount'), ('total', 'amount'), 'amount', ('total',), 'value',
                              exclude=('tax', 'gst', 'discount', 'rate', 'paid', 'balance', 'due'))
        else:
            c_amt = _pick_col(headers, ('total', 'amount'), ('grand', 'total'), ('net', 'amount'), ('invoice', 'amount'),
                              'amount', 'total', exclude=('tax', 'gst', 'discount', 'paid', 'balance', 'due', 'received'))
        info['sheets'][ws.title] = {
            'type': 'items' if is_item_sheet else 'invoices',
            'columns': {k: headers[v] for k, v in (('control_date', c_ctrl), ('date', c_date), ('invoice', c_inv),
                        ('party', c_party), ('product_id', c_pid), ('product_name', c_pname), ('qty', c_qty),
                        ('po_number', c_po), ('order_no', c_order), ('type', c_type), ('unit', c_unit), ('lot_no', c_lot),
                        ('amount', c_amt)) if v is not None},
            'rows': len(body),
        }
        if c_amt is None:
            info['sheets'][ws.title]['skipped'] = 'no amount column'
            continue
        get = lambda r, c: r[c] if c is not None and c < len(r) else None
        if is_item_sheet:
            item_sheets.append((ws.title, body, c_ctrl, c_date, c_inv, c_pid, c_pname, c_qty, c_amt, c_party, c_unit, c_po,
                                c_order, c_type, c_lot))
            continue
        for r in body:
            amt = _cell_amount(get(r, c_amt))
            inv = get(r, c_inv)
            if amt is None or (inv in (None, '') and get(r, c_date) in (None, '') and get(r, c_ctrl) in (None, '')):
                continue  # totals / blank rows
            if inv is None and str(get(r, c_party) or '').strip().lower() in ('total', 'grand total'):
                continue
            ctrl = _cell_date(get(r, c_ctrl))
            src = 'control_date'
            if not ctrl:
                ctrl, src = _cell_date(get(r, c_date)), 'date'
            if _is_credit_note(get(r, c_type)):
                amt = -abs(amt)  # credit note: reduces sales / purchases
            invoices.append({'so_number': _so_key(get(r, c_order)) if get(r, c_order) not in (None, '') else None,
                             'control_date': ctrl, 'date_source': src if ctrl else 'missing',
                             'invoice_no': None if inv is None else str(inv).strip(),
                             'party': None if get(r, c_party) is None else str(get(r, c_party)).strip(),
                             'po_number': _po_key(get(r, c_po)) if c_po is not None and get(r, c_po) not in (None, '') else None,
                             'amount': amt})
    inv_dates, inv_party = {}, {}
    for i in invoices:
        if i['invoice_no']:
            inv_dates.setdefault(i['invoice_no'], (i['control_date'], i['date_source']))
            inv_party.setdefault(i['invoice_no'], (i['party'], i.get('po_number'), i.get('so_number')))
    for (title, body, c_ctrl, c_date, c_inv, c_pid, c_pname, c_qty, c_amt, c_party, c_unit, c_po,
         c_order, c_type, c_lot) in item_sheets:
        get = lambda r, c: r[c] if c is not None and c < len(r) else None
        for r in body:
            amt = _cell_amount(get(r, c_amt))
            pid = get(r, c_pid)
            pname = get(r, c_pname)
            if amt is None or (pid in (None, '') and pname in (None, '')):
                continue
            if str(pname or '').strip().lower() in ('total', 'grand total') and pid in (None, ''):
                continue
            inv = None if get(r, c_inv) is None else str(get(r, c_inv)).strip()
            ctrl, src = _cell_date(get(r, c_ctrl)), 'control_date'
            if not ctrl and inv in inv_dates:
                ctrl, src = inv_dates[inv]
            if not ctrl:
                ctrl, src = _cell_date(get(r, c_date)), 'date'
            pid_s = None if pid in (None, '') else (str(int(pid)) if isinstance(pid, float) and pid.is_integer() else str(pid).strip())
            pname_s = None if pname in (None, '') else str(pname).strip()
            party = get(r, c_party)
            party = str(party).strip() if party not in (None, '') else (inv_party.get(inv, (None, None, None))[0])
            po = get(r, c_po) if c_po is not None else None
            po = _po_key(po) if po not in (None, '') else inv_party.get(inv, (None, None, None))[1]
            so = get(r, c_order) if c_order is not None else None
            so = _so_key(so) if so not in (None, '') else inv_party.get(inv, (None, None, None))[2]
            unit = get(r, c_unit)
            qty = _cell_amount(get(r, c_qty))
            if _is_credit_note(get(r, c_type)):
                amt, qty = -abs(amt), None  # credit note: reduces sales, not an item dispatch
            lines.append({'so_number': so,'control_date': ctrl, 'date_source': src if ctrl else 'missing', 'invoice_no': inv,
                          'product_key': pid_s if pid_s else 'name:' + _norm_item(pname_s),
                          'product_id': pid_s, 'product_name': pname_s,
                          'qty': qty, 'amount': amt, 'party': party,
                          'unit': None if unit in (None, '') else str(unit).strip(), 'po_number': po,
                          'lot_no': (lambda v: None if v in (None, '') else (str(int(v)) if isinstance(v, float) and v.is_integer()
                                                                              else str(v).strip()))(get(r, c_lot))})
    if not invoices and not lines:
        raise ValueError('Could not find any rows with an amount in this file. Check that it is the '
                         f'{report_type} report exported from the billing software.')
    return invoices, lines, info



@app.route('/gpm/upload_chunk', methods=['POST'])
def gpm_upload_chunk():
    """Large reports in small pieces (a proxy / network in front of the server may
    refuse one big request): {"upload_key", "index", "total", "report_type",
    "filename", "data": <part of the base64 text>}. When the last piece arrives the
    file is read like /gpm/upload_report and its answer is returned."""
    import time as _t, tempfile as _tf, shutil as _sh
    b = request.get_json(silent=True) or {}
    key = _re.sub(r'[^A-Za-z0-9_-]', '', str(b.get('upload_key') or ''))[:80]
    try:
        idx, total = int(b.get('index')), int(b.get('total'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'message': 'index and total are needed'}), 400
    if not key or total < 1 or total > 400 or not (0 <= idx < total):
        return jsonify({'success': False, 'message': 'bad upload piece'}), 400
    # pieces are kept on disk (works with several server processes too)
    root = os.path.join(_tf.gettempdir(), 'wh_upload_chunks')
    os.makedirs(root, exist_ok=True)
    now = _t.time()
    for k in os.listdir(root):  # unfinished uploads are dropped after 30 minutes
        p = os.path.join(root, k)
        try:
            if now - os.path.getmtime(p) > 1800:
                _sh.rmtree(p, ignore_errors=True)
        except OSError:
            pass
    folder = os.path.join(root, key)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, f'{idx:04d}.part'), 'w', encoding='ascii') as fh:
        fh.write(_re.sub(r'[^A-Za-z0-9+/=]', '', str(b.get('data') or '')))
    have = [f for f in os.listdir(folder) if f.endswith('.part')]
    if len(have) < total:
        return jsonify({'success': True, 'received': len(have), 'total': total, 'done': False})
    try:
        text = ''.join(open(os.path.join(folder, f'{i:04d}.part'), encoding='ascii').read() for i in range(total))
    except OSError:
        return jsonify({'success': False, 'message': 'A piece of the file is missing - upload it again'}), 400
    finally:
        _sh.rmtree(folder, ignore_errors=True)
    try:
        return _gpm_upload_report_inner({'report_type': b.get('report_type'), 'filename': b.get('filename'), 'file_b64': text})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': f'Upload failed on the server: {type(e).__name__}: {e}'}), 500


@app.route('/gpm/upload_report', methods=['POST'])
def gpm_upload_report():
    """Upload wrapper: any problem comes back as a readable message (not an HTML error page)."""
    try:
        return _gpm_upload_report_inner()
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': f'Upload failed on the server: {type(e).__name__}: {e}'}), 500


def _gpm_upload_report_inner(data=None):
    """JSON: {"report_type": "sales"|"purchase", "filename": "...", "file_b64": "<base64 xlsx>"}
    Rows of the new file replace earlier uploaded rows of the same report type
    for the same dates."""
    import base64
    if data is None:
        data = request.get_json(silent=True) or {}
    rtype = data.get('report_type')
    if rtype not in ('sales', 'purchase', 'expense', 'bank'):
        return jsonify({'success': False, 'message': "report_type must be 'sales', 'purchase', 'expense' or 'bank'"}), 400
    if rtype == 'bank':  # bank statement for Receivables
        try:
            r = _rcv_bank_upload(base64.b64decode(data.get('file_b64') or ''), data.get('filename'))
            return jsonify(r), (200 if r.get('success') else 400)
        except Exception as e:
            return jsonify({'success': False, 'message': f'Could not read the bank statement: {e}'}), 400
    if rtype == 'expense':
        try:
            return jsonify(_save_expense_upload(base64.b64decode(data.get('file_b64') or ''), data.get('filename')))
        except Exception as e:
            return jsonify({'success': False, 'message': f'Could not read the file: {e}'}), 400
    try:
        raw = base64.b64decode(data.get('file_b64') or '')
        invoices, lines, info = _parse_report_workbook(raw, rtype)
    except Exception as e:
        return jsonify({'success': False, 'message': f'Could not read the file: {e}'}), 400
    dates = sorted({r['control_date'] for r in invoices + lines if r['control_date']})
    min_d, max_d = (dates[0], dates[-1]) if dates else (None, None)
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('BEGIN IMMEDIATE')
        if min_d:
            for t in ('gpm_report_invoices', 'gpm_report_lines'):
                cur.execute(f'DELETE FROM {t} WHERE report_type = ? AND control_date BETWEEN ? AND ?', (rtype, min_d, max_d))
        cur.execute(
            'INSERT INTO gpm_report_uploads (report_type, filename, uploaded_at, min_date, max_date, invoice_rows, line_rows, info_json) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (rtype, data.get('filename'), datetime.now().isoformat(timespec='seconds'), min_d, max_d,
             len(invoices), len(lines), json.dumps(info)),
        )
        uid = cur.lastrowid
        cur.executemany(
            'INSERT INTO gpm_report_invoices (upload_id, report_type, control_date, date_source, invoice_no, party, amount, po_number, so_number) VALUES (?,?,?,?,?,?,?,?,?)',
            [(uid, rtype, i['control_date'], i['date_source'], i['invoice_no'], i['party'], i['amount'], i.get('po_number'),
              i.get('so_number')) for i in invoices])
        cur.executemany(
            'INSERT INTO gpm_report_lines (upload_id, report_type, control_date, date_source, invoice_no, product_key, product_id, product_name, qty, amount, party, unit, po_number, so_number, lot_no) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            [(uid, rtype, l['control_date'], l['date_source'], l['invoice_no'], l['product_key'], l['product_id'],
              l['product_name'], l['qty'], l['amount'], l.get('party'), l.get('unit'), l.get('po_number'),
              l.get('so_number'), l.get('lot_no')) for l in lines])
        conn.commit()
    finally:
        conn.close()
    no_ctrl = sum(1 for r in invoices + lines if r['date_source'] != 'control_date')
    return jsonify({
        'success': True, 'upload_id': uid, 'report_type': rtype,
        'from_date': min_d, 'to_date': max_d, 'invoice_rows': len(invoices), 'item_rows': len(lines),
        'rows_without_control_date': no_ctrl, 'detected': info,
        'message': f"{rtype.capitalize()} report saved: {len(invoices)} invoices, {len(lines)} item rows"
                   + (f", {min_d} to {max_d}" if min_d else ''),
    })


@app.route('/gpm/uploads', methods=['GET'])
def gpm_uploads():
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('SELECT id, report_type, filename, uploaded_at, min_date, max_date, invoice_rows, line_rows '
                    'FROM gpm_report_uploads ORDER BY id DESC LIMIT 30')
        keys = ['id', 'report_type', 'filename', 'uploaded_at', 'from_date', 'to_date', 'invoice_rows', 'item_rows']
        data = [dict(zip(keys, r)) for r in cur.fetchall()]
        coverage = {}
        for t in ('sales', 'purchase'):
            cur.execute('SELECT MIN(control_date), MAX(control_date) FROM (SELECT control_date FROM gpm_report_invoices WHERE report_type = ? '
                        'UNION ALL SELECT control_date FROM gpm_report_lines WHERE report_type = ?)', (t, t))
            coverage[t] = dict(zip(('from_date', 'to_date'), cur.fetchone()))
        try:
            cur.execute('SELECT MIN(control_date), MAX(control_date) FROM gpm_expense_rows')
            coverage['expense'] = dict(zip(('from_date', 'to_date'), cur.fetchone()))
        except sqlite3.OperationalError:
            coverage['expense'] = {'from_date': None, 'to_date': None}
        return jsonify({'success': True, 'data': data, 'coverage': coverage})
    finally:
        conn.close()


# ---------- product ID <-> item matching ----------
@app.route('/gpm/products', methods=['GET'])
def gpm_products():
    """Products seen in uploaded Sales Reports with their matched item.
    Optional start/end limit it to products sold in that period."""
    start, end = _to_iso_date(request.args.get('start')), _to_iso_date(request.args.get('end'))
    rtype = 'purchase' if request.args.get('type') == 'purchase' else 'sales'
    conn = _report_conn()
    try:
        cur = conn.cursor()
        where, args = "WHERE report_type = ?", [rtype]
        if start and end:
            where += ' AND control_date BETWEEN ? AND ?'
            args += [start, end]
        cur.execute(f'SELECT product_key, MAX(product_id), MAX(product_name), SUM(amount), COUNT(*) '
                    f'FROM gpm_report_lines {where} GROUP BY product_key ORDER BY SUM(amount) DESC', args)
        rows = cur.fetchall()
        cur.execute('SELECT product_key, item_name, updated_at FROM gpm_product_map')
        mapping = {k: (i, u) for k, i, u in cur.fetchall()}
        canon, aliases = _load_item_catalog(cur)
        data = []
        for key, pid, pname, amt, cnt in rows:
            m = mapping.get(key)
            sugg = None
            if not m and pname:
                n = _norm_item(pname)
                sugg = _si_product_item(pname, canon, aliases)  # same matching as GPM / Fill Rate / Item Profit
                if not sugg:
                    for ck, cname in canon.items():
                        if ck and (ck in n or n in ck):
                            sugg = cname
                            break
            data.append({'product_key': key, 'product_id': pid, 'product_name': pname,
                         'amount': round(amt or 0, 2), 'rows': cnt,
                         'item': m[0] if m else None, 'updated_at': m[1] if m else None,
                         'mapped': bool(m), 'suggested_item': sugg})
        return jsonify({'success': True, 'data': data})
    finally:
        conn.close()


@app.route('/gpm/map_product', methods=['POST'])
def gpm_map_product():
    """JSON: {"product_key": "...", "item": "Papaya"}  (item "" / null = not a tracked item)
    or {"mappings": [{...}, ...]} to save several at once."""
    data = request.get_json(silent=True) or {}
    maps = data.get('mappings') or [data]
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        saved = 0
        for m in maps:
            key = str(m.get('product_key') or '').strip()
            if not key:
                continue
            item = str(m.get('item') or '').strip()
            name = None
            if item:
                name = _resolve_item(item, canon, aliases)
                if not name:
                    return jsonify({'success': False, 'message': f"'{item}' is not in the Admin item list"}), 400
            cur.execute('SELECT MAX(product_id), MAX(product_name) FROM gpm_report_lines WHERE product_key = ?', (key,))
            pid, pname = cur.fetchone() or (None, None)
            cur.execute('INSERT OR REPLACE INTO gpm_product_map (product_key, product_id, product_name, item_name, updated_at) '
                        'VALUES (?, ?, ?, ?, ?)', (key, pid, pname, name or '', datetime.now().isoformat(timespec='seconds')))
            saved += 1
        conn.commit()
        return jsonify({'success': True, 'saved': saved})
    finally:
        conn.close()


# ---------- calculation ----------
def _date_range(start, end):
    d, out = start, []
    while d <= end:
        out.append(d)
        d = _shift_date(d, 1)
    return out


def _receipt_cost(cur, row, settings, flags, kind):
    """Cost of one purchase / packaging entry.
    row: dict with item, po_number, qty/unit receive & accept, low grade, rate, ctrl_date, date."""
    po = _find_po_line(cur, row['po_number'], row['item']) if row.get('po_number') else {'po_exists': False}
    ref = f"{row.get('item')} | PO {row.get('po_number') or '-'} | {row.get('ctrl_date') or row.get('date')}"
    res = {'basis': None, 'rate': None, 'po_unit': None, 'qty': None, 'amount': 0.0, 'issues': []}
    if row.get('rate_overridden') and _num(row.get('rate')) > 0:
        # rate changed on the entry (logged + alerted): it replaces the PO rate
        rate, unit = _num(row.get('rate')), po.get('unit') or row.get('unit_receive')
        res['issues'].append('rate_changed_on_entry')
    elif 'rate' in po and po['rate'] > 0:
        rate, unit = po['rate'], po['unit']
        if not _norm_unit(unit):
            res['issues'].append('po_no_unit')
    else:
        rate, unit = _num(row.get('rate')), po.get('unit') or row.get('unit_receive')
        if 'rate' in po:
            res['issues'].append('po_no_rate')
        elif po.get('po_exists'):
            res['issues'].append('item_not_on_po')
        elif row.get('po_number'):
            res['issues'].append('po_not_found')
        else:
            res['issues'].append('no_po_number')
    res['rate'], res['po_unit'] = rate, unit

    def conv(which):
        q, u = row.get(f'qty_{which}'), row.get(f'unit_{which}')
        cq = _purchase_count_qty(row, which, unit)
        if cq is not None:
            return cq  # PO per box / bag / piece: number of boxes entered with the kg
        c = _qty_in_po_unit(q, u, unit)
        if c is None:
            # pieces entered against a kg PO: use the average piece weight if set
            fam_u, _ = _unit_family(u)
            fam_p, pf = _unit_family(unit)
            w = _weight_on(cur, row['item'], row.get('ctrl_date') or row.get('date'), settings)
            if fam_u == 'count' and fam_p == 'weight' and w:
                res['issues'].append('pcs_converted_with_avg_weight')
                return _num(q) * w / pf
            res['issues'].append('unit_mismatch')
            res['mismatch'] = True
            return _num(q)
        return c

    accepted = _num(row.get('qty_accept'))
    low = _num(row.get('low_grade_qty'))
    under = _num(row.get('underweight_qty'))
    over = _num(row.get('overweight_qty'))
    # underweight / overweight are paid at their own rates; extra expense is
    # added in both actual and worst case (empty fields count as 0)
    weight_adj = under * _num(row.get('underweight_rate')) + over * _num(row.get('overweight_rate'))
    extra = _num(row.get('extra_expense'))
    if accepted > 0 or low > 0 or under > 0 or over > 0:
        q = conv('accept') if accepted > 0 else 0.0
        res['basis'] = 'actual'
        res['qty'] = q
        res['amount'] = q * rate + low * _num(row.get('low_grade_rate')) + weight_adj
    else:
        q = conv('receive')
        res['basis'] = 'worst_case'
        res['qty'] = q
        res['amount'] = q * rate
    if res.get('mismatch'):
        # PO unit and entry unit can't be converted (e.g. PO per box, entry in kg):
        # cost the entry with its own rate instead of the PO rate
        entry_rate = _num(row.get('rate'))
        res['rate'], res['po_unit'] = entry_rate, row.get('unit_accept') if res['basis'] == 'actual' else row.get('unit_receive')
        res['amount'] = res['qty'] * entry_rate + (low * _num(row.get('low_grade_rate')) + weight_adj if res['basis'] == 'actual' else 0)
    res['amount'] += extra
    res['extra_expense'] = extra
    if not row.get('ctrl_date'):
        res['issues'].append('no_ctrl_date')
    if 'expected_date' in po and po['expected_date'] and row.get('ctrl_date') and po['expected_date'] != row['ctrl_date']:
        res['issues'].append('ctrl_date_differs_from_po_date')
    if kind == 'produce' and settings.get(_norm_item(row['item']), {}).get('is_packaging'):
        res['issues'].append('packaging_in_purchase_entry')
    res['amount'] = round(res['amount'], 2)
    res['ref'] = ref
    return res


def _latest_po_price(cur, item_name, keys, on_date):
    """Rate of the latest PO received for the item up to on_date:
    the latest purchase entry (CTRL date <= on_date) joined to its PO line.
    Falls back to the latest PO line expected on/before on_date."""
    ph = ','.join('?' * len(keys))
    cur.execute(
        f"SELECT po_number, item, COALESCE(NULLIF(ctrl_date, ''), date) d FROM purchases "
        f"WHERE norm_item(item) IN ({ph}) AND COALESCE(NULLIF(ctrl_date, ''), date) <= ? ORDER BY d DESC, id DESC LIMIT 20",
        (*keys, on_date),
    )
    for po_number, item, d in cur.fetchall():
        po = _find_po_line(cur, po_number, item)
        if po.get('rate', 0) > 0 and _norm_unit(po.get('unit')):
            return {'rate': po['rate'], 'unit': _norm_unit(po['unit']), 'po_number': po['po_number'], 'date': d, 'source': 'received'}
    cur.execute(
        f'SELECT po_number, rate, unit, expected_date FROM generated_pos WHERE norm_item(item_name) IN ({ph}) '
        f'AND expected_date <= ? AND rate > 0 ORDER BY expected_date DESC, id DESC LIMIT 1',
        (*keys, on_date),
    )
    r = cur.fetchone()
    if r and _norm_unit(r[2]):
        return {'rate': _num(r[1]), 'unit': _norm_unit(r[2]), 'po_number': r[0], 'date': r[3], 'source': 'po_not_received'}
    # Nothing on or before the date (stock older than the first purchase entry in
    # the app): use the first purchase entry after the date, then the first PO after it.
    cur.execute(
        f"SELECT po_number, item, COALESCE(NULLIF(ctrl_date, ''), date) d FROM purchases "
        f"WHERE norm_item(item) IN ({ph}) AND COALESCE(NULLIF(ctrl_date, ''), date) > ? ORDER BY d ASC, id ASC LIMIT 20",
        (*keys, on_date),
    )
    for po_number, item, d in cur.fetchall():
        po = _find_po_line(cur, po_number, item)
        if po.get('rate', 0) > 0 and _norm_unit(po.get('unit')):
            return {'rate': po['rate'], 'unit': _norm_unit(po['unit']), 'po_number': po['po_number'], 'date': d, 'source': 'next_received'}
    cur.execute(
        f'SELECT po_number, rate, unit, expected_date FROM generated_pos WHERE norm_item(item_name) IN ({ph}) '
        f'AND rate > 0 ORDER BY expected_date ASC, id ASC LIMIT 1',
        keys,
    )
    r = cur.fetchone()
    if r and _norm_unit(r[2]):
        return {'rate': _num(r[1]), 'unit': _norm_unit(r[2]), 'po_number': r[0], 'date': r[3], 'source': 'next_po'}
    return None


def _stock_value(qty_kg, qty_pcs, is_pcs, avg_w, price, kg_per_unit=None):
    """(value, qty_used, unit_used, problem)
    kg_per_unit: weight of one PO unit (box / bag / crate...) entered by the user."""
    if not price:
        return 0.0, None, None, 'no_price'
    fam, f = _unit_family(price['unit'])
    if fam == 'weight':
        if is_pcs:
            if not avg_w:
                return 0.0, None, None, 'no_avg_weight'
            kg = qty_pcs * avg_w
        else:
            kg = qty_kg
        return kg / f * price['rate'], kg, 'kg', None
    unit = _norm_unit(price['unit'])
    if is_pcs and (fam, f) == ('count', 'pcs'):
        return qty_pcs * price['rate'], qty_pcs, price['unit'], None
    # PO priced per box / bag / crate (or per piece for a kg item): needs the kg in one unit
    if is_pcs:
        if not avg_w:
            return 0.0, None, None, 'no_avg_weight'
        kg = qty_pcs * avg_w
    else:
        kg = qty_kg
    if kg_per_unit and kg_per_unit > 0:
        return kg / kg_per_unit * price['rate'], kg, 'kg', None
    return 0.0, None, None, 'price_unit_mismatch'


# ---------- GPM: answers given before the report ----------
def _setup_gpm_answer_tables():
    conn = _report_conn()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS item_unit_weights (
            item_key TEXT, item_name TEXT, unit TEXT, kg_per_unit REAL, updated_at TEXT,
            PRIMARY KEY (item_key, unit))''')
        conn.execute('''CREATE TABLE IF NOT EXISTS gpm_price_choices (
            item_key TEXT, item_name TEXT, date TEXT, mode TEXT, rate REAL, unit TEXT, updated_at TEXT,
            PRIMARY KEY (item_key, date))''')
        conn.commit()
    finally:
        conn.close()


def _kg_per_unit(cur, item, unit):
    try:
        cur.execute('SELECT kg_per_unit FROM item_unit_weights WHERE item_key = ? AND unit = ?',
                    (_norm_item(item), _norm_unit(unit)))
        r = cur.fetchone()
        return r[0] if r and r[0] and r[0] > 0 else None
    except sqlite3.OperationalError:
        return None


def _stock_price(cur, item, keys, on_date):
    """Price used to value stock on a date: a rate entered for that date wins;
    otherwise the PO rate of the last purchase entry (see _latest_po_price)."""
    choice = None
    try:
        cur.execute('SELECT mode, rate, unit FROM gpm_price_choices WHERE item_key = ? AND date = ?',
                    (_norm_item(item), on_date))
        choice = cur.fetchone()
    except sqlite3.OperationalError:
        pass
    if choice and choice[0] == 'manual' and _num(choice[1]) > 0:
        return {'rate': _num(choice[1]), 'unit': _norm_unit(choice[2] or 'kg'), 'po_number': None,
                'date': on_date, 'source': 'manual'}
    p = _latest_po_price(cur, item, keys, on_date)
    if p and choice and choice[0] == 'next':
        p = dict(p, confirmed=True)
    return p


def _po_payment_check(cur, receipts, start, end, flag):
    """Compares what the app says is owed per PO (purchase + packaging entries
    in the period) with what the uploaded Purchase Report shows as paid.
    Only paid POs appear in the Purchase Report, so:
      * PO missing from the report         -> unpaid
      * report amount < app amount          -> balance due
      * report amount > app amount          -> extra payment (flag)
    Payments are matched on PO number across all uploaded Purchase Report
    dates (a PO may be paid on a later date than it was received)."""
    cur.execute("SELECT COUNT(*), SUM(CASE WHEN po_number IS NOT NULL AND po_number != '' THEN 1 ELSE 0 END) "
                "FROM gpm_report_invoices WHERE report_type = 'purchase'")
    total_rows, po_rows = cur.fetchone()
    if not total_rows:
        flag('purchase_report_missing', 'info', 'No Purchase Report uploaded - PO payments not checked')
        return []
    if not po_rows:
        flag('purchase_report_no_po', 'warning',
             'Purchase Report has no PO number column - PO payments cannot be matched. Include the PO / order number in the export.')
        return []
    paid = {}
    cur.execute("SELECT po_number, SUM(amount), COUNT(*), GROUP_CONCAT(DISTINCT control_date), MAX(party) "
                "FROM gpm_report_invoices WHERE report_type = 'purchase' AND po_number IS NOT NULL AND po_number != '' GROUP BY po_number")
    for po, amt, cnt, dates, party in cur.fetchall():
        k = _po_key(po)
        p = paid.setdefault(k, {'amount': 0.0, 'rows': 0, 'dates': set(), 'party': party})
        p['amount'] += amt or 0.0
        p['rows'] += cnt
        p['dates'].update((dates or '').split(','))
    owed = {}
    for e in receipts:
        k = _po_key(e.get('po_number'))
        if not k:
            continue
        o = owed.setdefault(k, {'po_number': e['po_number'], 'vendor': e.get('vendor'), 'amount': 0.0,
                                'entries': 0, 'worst_case': False, 'items': set()})
        o['amount'] += e['amount']
        o['entries'] += 1
        o['worst_case'] = o['worst_case'] or e['basis'] == 'worst_case'
        o['items'].add(e['item_as_entered'])
    out = []
    for k, o in owed.items():
        p = paid.get(k)
        paid_amt = round(p['amount'], 2) if p else 0.0
        app_amt = round(o['amount'], 2)
        diff = round(paid_amt - app_amt, 2)
        tol = max(1.0, 0.005 * app_amt)
        if not p:
            status = 'unpaid'
        elif diff < -tol:
            status = 'balance_due'
        elif diff > tol:
            status = 'extra_paid'
        else:
            status = 'paid'
        ref = f"PO {o['po_number']} | {o['vendor'] or ''} | app {app_amt:,.2f} | paid {paid_amt:,.2f}"
        if status == 'unpaid':
            flag('po_unpaid', 'warning', 'PO not in Purchase Report - unpaid', app_amt, ref)
        elif status == 'balance_due':
            flag('po_balance_due', 'warning', 'Paid less than the app amount - balance due', -diff, ref)
        elif status == 'extra_paid':
            flag('po_extra_paid', 'error', 'EXTRA PAYMENT - paid more than the app amount', diff, ref)
        out.append({'po_number': o['po_number'], 'vendor': o['vendor'], 'items': sorted(o['items']),
                    'entries': o['entries'], 'app_amount': app_amt, 'app_basis': 'worst case' if o['worst_case'] else 'actual',
                    'paid_amount': paid_amt, 'difference': diff, 'status': status,
                    'paid_on': sorted(d for d in (p['dates'] if p else []) if d)})
    # paid in the report for this period, but no purchase entry in the app for that PO
    cur.execute("SELECT po_number, SUM(amount) FROM gpm_report_invoices WHERE report_type = 'purchase' "
                "AND control_date BETWEEN ? AND ? AND po_number IS NOT NULL AND po_number != '' GROUP BY po_number", (start, end))
    for po, amt in cur.fetchall():
        k = _po_key(po)
        if k in owed:
            continue
        cur.execute("SELECT COUNT(*) FROM (SELECT po_number FROM purchases UNION ALL SELECT po_number FROM packaging_materials) "
                    "WHERE TRIM(po_number) = ?", (k,))
        anywhere = cur.fetchone()[0]
        if anywhere:
            flag('po_paid_entries_other_dates', 'info', 'Paid in this period; the purchase entries are on other dates', amt, f'PO {po}')
        else:
            flag('po_paid_no_entry', 'error', 'Paid in Purchase Report but no purchase entry in the app for this PO', amt, f'PO {po}')
        out.append({'po_number': po, 'vendor': paid.get(k, {}).get('party'), 'items': [], 'entries': 0,
                    'app_amount': 0.0, 'app_basis': '-', 'paid_amount': round(amt or 0, 2),
                    'difference': round(amt or 0, 2), 'status': 'paid_entries_other_dates' if anywhere else 'paid_no_entry',
                    'paid_on': []})
    order = {'extra_paid': 0, 'paid_no_entry': 1, 'balance_due': 2, 'unpaid': 3, 'paid_entries_other_dates': 4, 'paid': 5}
    return sorted(out, key=lambda r: (order[r['status']], -abs(r['difference'])))


# ---------- Packaging material stock (entered like the fruit stock, valued at PO rates) ----------
def _setup_packaging_stock():
    conn = _report_conn()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS packaging_stock (
            id INTEGER PRIMARY KEY AUTOINCREMENT, item TEXT, qty REAL, unit TEXT, pcs REAL,
            date TEXT, time TEXT, note TEXT, created_at TEXT)''')
        conn.execute('CREATE INDEX IF NOT EXISTS ix_packaging_stock_date ON packaging_stock (date)')
        conn.commit()
    finally:
        conn.close()


def _packaging_item_names(cur):
    """Packaging items: marked 'packaging' in Admin > Item Settings, plus items entered in
    Packaging Material Entry; names as in the Admin item list."""
    canon, aliases = _load_item_catalog(cur)
    names = set()
    try:
        cur.execute('SELECT item_key FROM item_settings WHERE is_packaging = 1')
        for (k,) in cur.fetchall():
            n = _resolve_item(k, canon, aliases) or canon.get(k)
            if n:
                names.add(n)
    except sqlite3.OperationalError:
        pass
    cur.execute("SELECT DISTINCT item FROM packaging_materials WHERE item IS NOT NULL AND TRIM(item) <> ''")
    for (raw,) in cur.fetchall():
        names.add(_resolve_item(raw, canon, aliases) or raw.strip())
    return sorted(names, key=str.lower)


def _packaging_rate(cur, item, keys, day, unit):
    """Rate of a packaging item on a day, per the unit the stock is entered in:
    latest PO of the item on or before the day (else the next PO), else the last
    Packaging Material Entry rate. -> (rate, source) or (None, None)."""
    ph = ','.join('?' * len(keys))
    cur.execute(f"SELECT rate, unit, COALESCE(NULLIF(expected_date, ''), date), po_number FROM generated_pos "
                f"WHERE norm_item(item_name) IN ({ph}) AND COALESCE(rate, 0) > 0 "
                f"ORDER BY (COALESCE(NULLIF(expected_date, ''), date) > ?), "
                f"CASE WHEN COALESCE(NULLIF(expected_date, ''), date) <= ? THEN COALESCE(NULLIF(expected_date, ''), date) END DESC, "
                f"COALESCE(NULLIF(expected_date, ''), date) ASC, id DESC LIMIT 1", (*keys, day, day))
    r = cur.fetchone()
    src = None
    if r:
        rate, pu, d, po = r
        src = f'PO {po} ({d})'
    else:
        cur.execute(f"SELECT rate, unit_accept, COALESCE(NULLIF(ctrl_date, ''), date) FROM packaging_materials "
                    f"WHERE norm_item(item) IN ({ph}) AND COALESCE(rate, 0) > 0 "
                    f"ORDER BY COALESCE(NULLIF(ctrl_date, ''), date) DESC, id DESC LIMIT 1", keys)
        r = cur.fetchone()
        if not r:
            return None, None
        rate, pu, d = r
        src = f'packaging entry ({d})'
    rate = _num(rate)
    # convert the rate to the stock unit when both are weights (kg / g) - else same unit taken
    fs, f1 = _unit_family(unit)
    fp, f2 = _unit_family(pu)
    if fs == 'weight' and fp == 'weight' and f1 and f2:
        rate = rate * f1 / f2
    return rate, src


def _packaging_stock_value(cur, day):
    """Packaging stock entered for a day x PO rate -> {'value', 'rows', 'entered', 'missing'}."""
    canon, aliases = _load_item_catalog(cur)
    try:
        cur.execute('SELECT item, qty, unit FROM packaging_stock WHERE date = ?', (day,))
        rows = cur.fetchall()
    except sqlite3.OperationalError:
        rows = []
    agg = {}
    for item, q, u in rows:
        n = _resolve_item(item, canon, aliases) or str(item or '').strip()
        a = agg.setdefault((n, _norm_unit(u) or (u or '')), {'item': n, 'unit': u or '', 'qty': 0.0})
        a['qty'] += _num(q)
    out, total, missing = [], 0.0, []
    for (n, _u), a in sorted(agg.items()):
        keys = sorted(_keys_for_item(n, aliases))
        rate, src = _packaging_rate(cur, n, keys, day, a['unit'])
        v = a['qty'] * rate if rate is not None else 0.0
        if rate is None and a['qty']:
            missing.append(n)
        total += v
        out.append({'item': n, 'qty': round(a['qty'], 3), 'unit': a['unit'], 'rate': rate, 'rate_from': src, 'value': round(v, 2)})
    return {'value': round(total, 2), 'rows': out, 'entered': bool(rows), 'missing': missing}


@app.route('/packaging_stock/items', methods=['GET'])
def packaging_stock_items():
    conn = _report_conn()
    try:
        return jsonify(_packaging_item_names(conn.cursor()))
    finally:
        conn.close()


@app.route('/packaging_stock', methods=['GET', 'POST'])
def packaging_stock():
    """GET ?date=yyyy-MM-dd (default today) -> entries of that day with their value.
    POST {"item", "qty", "unit", "date"} (or {"rows": [...]}) -> saved."""
    conn = _report_conn()
    try:
        cur = conn.cursor()
        if request.method == 'POST':
            b = request.get_json(silent=True) or {}
            rows = b.get('rows') if isinstance(b.get('rows'), list) else [b]
            canon, aliases = _load_item_catalog(cur)
            listed = {_norm_item(n) for n in _packaging_item_names(cur)}
            now = _ist_now()
            saved = 0
            for r in rows:
                n = _resolve_item(r.get('item'), canon, aliases)
                if not n or _norm_item(n) not in listed:
                    return jsonify({'success': False, 'message': f"'{r.get('item')}' is not a packaging item "
                                    "(mark it as packaging in Admin > Item Settings)"}), 400
                if r.get('qty') in (None, '') or _num(r.get('qty')) < 0:
                    return jsonify({'success': False, 'message': f'Enter the quantity of {n}'}), 400
                day = _to_iso_date(r.get('date')) or now.strftime('%Y-%m-%d')
                cur.execute('INSERT INTO packaging_stock (item, qty, unit, pcs, date, time, note, created_at) VALUES (?,?,?,?,?,?,?,?)',
                            (n, _num(r.get('qty')), (r.get('unit') or 'Pcs'), _num(r.get('pcs')) or None, day,
                             now.strftime('%H:%M'), r.get('note'), now.isoformat(timespec='seconds')))
                saved += 1
            conn.commit()
            return jsonify({'success': True, 'saved': saved, 'message': f'{saved} packaging stock entr{"y" if saved == 1 else "ies"} saved'})
        day = _to_iso_date(request.args.get('date')) or _ist_now().strftime('%Y-%m-%d')
        cur.execute('SELECT id, item, qty, unit, date, time FROM packaging_stock WHERE date = ? ORDER BY id DESC', (day,))
        entries = [dict(zip(('id', 'item', 'qty', 'unit', 'date', 'time'), r)) for r in cur.fetchall()]
        return jsonify({'success': True, 'date': day, 'entries': entries, 'valuation': _packaging_stock_value(cur, day)})
    finally:
        conn.close()


@app.route('/packaging_stock/<int:eid>', methods=['DELETE'])
def packaging_stock_delete(eid):
    """Delete a packaging stock entry: the same day without a password, later only with
    the Admin password (X-Admin-Key)."""
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('SELECT date FROM packaging_stock WHERE id = ?', (eid,))
        r = cur.fetchone()
        if not r:
            return jsonify({'success': False, 'message': 'Entry not found'}), 404
        if r[0] != _ist_now().strftime('%Y-%m-%d') and not _check_admin_key(request.headers.get('X-Admin-Key') or ''):
            return jsonify({'success': False, 'needs_admin': True,
                            'message': 'Entries of an earlier day can be deleted only with the Admin password'}), 403
        cur.execute('DELETE FROM packaging_stock WHERE id = ?', (eid,))
        conn.commit()
        return jsonify({'success': True})
    finally:
        conn.close()


# ---------- Packaging material inventory (Admin): opening / received / closing / consumption by control date ----------
def _pk_conv(qty, from_unit, to_unit):
    """Quantity in another unit: kg <-> g, same count unit; a blank unit is taken as the stock unit. None if not convertible."""
    if not str(from_unit or '').strip() or _norm_unit(from_unit) == _norm_unit(to_unit):
        return qty
    f1, k1 = _unit_family(from_unit)
    f2, k2 = _unit_family(to_unit)
    if f1 == f2 == 'weight':
        return qty * k1 / k2
    if f1 == f2 == 'count' and k1 == k2:
        return qty
    return None


def _packaging_inventory(cur, start, end, item_filter=None):
    """Rows per control date and packaging item. Stock entered on a date is that date's opening
    (= closing of the day before), as for the fruit stock in GPM:
      opening     = Packaging Stock entered on the date
      received    = Packaging Material Entry (accepted qty) with that control date
      closing     = Packaging Stock entered on the next date
      consumption = opening + received - closing
    Values at the PO rate of the item (as in GPM)."""
    canon, aliases = _load_item_catalog(cur)
    nxt = _shift_date(end, 1)
    stock = {}  # (item, date) -> {'qty': {unit: q}, 'entries': [...]}
    cur.execute('SELECT id, item, qty, unit, date, time FROM packaging_stock WHERE date >= ? AND date <= ? ORDER BY date, id',
                (start, nxt))
    for eid, item, q, u, d, tm in cur.fetchall():
        n = _resolve_item(item, canon, aliases) or str(item or '').strip()
        s = stock.setdefault((n, d), {'units': {}, 'entries': []})
        u = u or 'Pcs'
        s['units'][u] = s['units'].get(u, 0.0) + _num(q)
        s['entries'].append({'id': eid, 'qty': _num(q), 'unit': u, 'time': tm})
    recv = {}
    cur.execute("SELECT item, qty_accept, qty_receive, unit_accept, unit_receive, COALESCE(NULLIF(ctrl_date, ''), date), vendor, po_number "
                "FROM packaging_materials WHERE COALESCE(NULLIF(ctrl_date, ''), date) >= ? AND COALESCE(NULLIF(ctrl_date, ''), date) <= ?",
                (start, end))
    for item, qa, qr, ua, ur, d, v, po in cur.fetchall():
        d = _to_iso_date(d) or d
        n = _resolve_item(item, canon, aliases) or str(item or '').strip()
        q = _num(qa) if qa not in (None, '') else _num(qr)
        recv.setdefault((n, d), []).append({'qty': q, 'unit': (ua or ur or ''), 'vendor': v, 'po': po})
    items = sorted({k[0] for k in stock} | {k[0] for k in recv}, key=str.lower)
    if item_filter:
        items = [i for i in items if _norm_item(i) == _norm_item(item_filter)]
    rate_cache = {}

    def rate_of(n, day, unit):
        k = (n, day, unit)
        if k not in rate_cache:
            rate_cache[k] = _packaging_rate(cur, n, sorted(_keys_for_item(n, aliases)), day, unit)
        return rate_cache[k]

    rows, summary = [], []
    for n in items:
        # the unit the item's stock is counted in: the one used most in its stock entries
        cnt = {}
        for (i, _d), s in stock.items():
            if i == n:
                for u, q in s['units'].items():
                    cnt[u] = cnt.get(u, 0) + 1
        unit = max(cnt, key=cnt.get) if cnt else next((r['unit'] for (i, _d), rs in recv.items() if i == n for r in rs if r['unit']), 'Pcs')

        def qty_on(day):
            s = stock.get((n, day))
            if not s:
                return None, [], []
            total, bad, ok = 0.0, [], False
            for u, q in s['units'].items():
                c = _pk_conv(q, u, unit)
                if c is None:
                    bad.append(f'{q:g} {u}')
                else:
                    total += c
                    ok = True
            return (total if ok else None), s['entries'], bad
        item_rows = []
        for day in _date_range(start, end):
            op, op_entries, op_bad = qty_on(day)
            cl, cl_entries, cl_bad = qty_on(_shift_date(day, 1))
            rec, rec_bad, rec_list = 0.0, [], recv.get((n, day), [])
            for r in rec_list:
                c = _pk_conv(r['qty'], r['unit'], unit)
                if c is None:
                    rec_bad.append(f"{r['qty']:g} {r['unit']}")
                else:
                    rec += c
            if op is None and cl is None and not rec_list:
                continue
            cons = round(op + rec - cl, 3) if (op is not None and cl is not None) else None
            rate, rate_from = rate_of(n, day, unit)
            notes = []
            if op is None:
                notes.append('no stock entered on this date (opening)')
            if cl is None:
                notes.append('no stock entered on the next date (closing)')
            if op_bad or cl_bad or rec_bad:
                notes.append(f'not in {unit}, left out: ' + ', '.join(op_bad + cl_bad + rec_bad))
            if cons is not None and cons < 0:
                notes.append('closing is more than opening + received - check the stock or a missing entry')
            if rate is None:
                notes.append('no PO / entry rate - value 0')

            def val(q):
                return round(q * rate, 2) if (q is not None and rate is not None) else None
            row = {'date': day, 'item': n, 'unit': unit,
                   'opening': None if op is None else round(op, 3), 'received': round(rec, 3),
                   'closing': None if cl is None else round(cl, 3), 'consumption': cons,
                   'rate': rate, 'rate_from': rate_from,
                   'opening_value': val(op), 'received_value': val(rec), 'closing_value': val(cl), 'consumption_value': val(cons),
                   'opening_entries': op_entries, 'closing_entries': cl_entries, 'closing_date': _shift_date(day, 1),
                   'receipts': rec_list, 'note': '; '.join(notes)}
            item_rows.append(row)
        rows += item_rows
        if item_rows:
            first = next((r for r in item_rows if r['opening'] is not None), None)
            last = next((r for r in reversed(item_rows) if r['closing'] is not None), None)
            summary.append({
                'item': n, 'unit': unit,
                'opening': first['opening'] if first else None, 'opening_date': first['date'] if first else None,
                'received': round(sum(r['received'] for r in item_rows), 3),
                'closing': last['closing'] if last else None, 'closing_date': last['closing_date'] if last else None,
                'consumption': round(sum(r['consumption'] for r in item_rows if r['consumption'] is not None), 3),
                'consumption_value': round(sum(r['consumption_value'] or 0 for r in item_rows), 2),
                'days_missing': sum(1 for r in item_rows if r['consumption'] is None)})
    rows.sort(key=lambda r: (r['date'], r['item'].lower()))
    totals = {k: round(sum(r[k] or 0 for r in rows), 2) for k in ('received_value', 'consumption_value')}
    return {'start': start, 'end': end, 'rows': rows, 'summary': summary, 'totals': totals}


@app.route('/packaging_inventory', methods=['GET'])
def packaging_inventory():
    """?start=&end=&item= -> packaging stock by control date: opening, received, closing, consumption."""
    end = _to_iso_date(request.args.get('end')) or _ist_now().strftime('%Y-%m-%d')
    start = _to_iso_date(request.args.get('start')) or _shift_date(end, -6)
    if start > end:
        start, end = end, start
    conn = _report_conn()
    try:
        return jsonify({'success': True, **_packaging_inventory(conn.cursor(), start, end, request.args.get('item'))})
    finally:
        conn.close()


@app.route('/packaging_stock/update', methods=['POST'])
def packaging_stock_update():
    """{"id", "qty", "unit"?, "admin_key"} - correct a packaging stock entry (Admin)."""
    b = request.get_json(silent=True) or {}
    if not _check_admin_key(b.get('admin_key')):
        return jsonify({'success': False, 'message': 'Invalid admin password'}), 403
    if b.get('qty') in (None, '') or _num(b.get('qty')) < 0:
        return jsonify({'success': False, 'message': 'Enter the quantity'}), 400
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('SELECT unit FROM packaging_stock WHERE id = ?', (b.get('id'),))
        r = cur.fetchone()
        if not r:
            return jsonify({'success': False, 'message': 'Entry not found'}), 404
        cur.execute("UPDATE packaging_stock SET qty = ?, unit = ?, note = COALESCE(note, '') || ? WHERE id = ?",
                    (_num(b['qty']), (b.get('unit') or r[0] or 'Pcs'),
                     f" [edited in Admin {_ist_now().strftime('%d-%m-%Y %H:%M')}]", b.get('id')))
        conn.commit()
        return jsonify({'success': True, 'message': 'Stock entry updated'})
    finally:
        conn.close()


def _packaging_inventory_sheets(wb, inv, first=False):
    """Adds 'Packaging inventory' (date-wise) and 'Packaging summary' sheets to a workbook."""
    from openpyxl.styles import Font, PatternFill
    ws = wb.active if first else wb.create_sheet('Packaging inventory')
    ws.title = 'Packaging inventory'
    hdr = ['Control date', 'Item', 'Unit', 'Opening', 'Received', 'Closing', 'Consumption (opening + received - closing)',
           'Rate', 'Opening value', 'Received value', 'Closing value', 'Consumption value', 'Rate from', 'Note']
    ws.append(hdr)
    for r in inv['rows']:
        ws.append([datetime.strptime(r['date'], '%Y-%m-%d').strftime('%d-%m-%Y'), r['item'], r['unit'], r['opening'], r['received'],
                   r['closing'], r['consumption'], r['rate'], r['opening_value'], r['received_value'], r['closing_value'],
                   r['consumption_value'], r['rate_from'], r['note']])
    if not inv['rows']:
        ws.append([f"No packaging stock or packaging entries for {inv['start']} to {inv['end']}"])
    ws2 = wb.create_sheet('Packaging summary')
    ws2.append(['Item', 'Unit', 'Opening', 'Opening date', 'Received', 'Closing', 'Closing date', 'Consumption',
                'Consumption value', 'Days without opening / closing'])
    for s in inv['summary']:
        ws2.append([s['item'], s['unit'], s['opening'], s['opening_date'], s['received'], s['closing'], s['closing_date'],
                    s['consumption'], s['consumption_value'], s['days_missing']])
    ws2.append([])
    ws2.append(['Total', '', '', '', '', '', '', '', inv['totals']['consumption_value']])
    for sh in (ws, ws2):
        for c in sh[1]:
            c.font = Font(bold=True, color='FFFFFF')
            c.fill = PatternFill('solid', fgColor='6D4C41')
        for col in sh.columns:
            width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
            sh.column_dimensions[col[0].column_letter].width = min(max(9, width + 2), 45)
        sh.freeze_panes = 'C2'


@app.route('/packaging_inventory/export', methods=['GET'])
def packaging_inventory_export():
    import io as _io
    from openpyxl import Workbook
    from flask import send_file
    end = _to_iso_date(request.args.get('end')) or _ist_now().strftime('%Y-%m-%d')
    start = _to_iso_date(request.args.get('start')) or _shift_date(end, -6)
    if start > end:
        start, end = end, start
    conn = _report_conn()
    try:
        inv = _packaging_inventory(conn.cursor(), start, end, request.args.get('item'))
    finally:
        conn.close()
    wb = Workbook()
    _packaging_inventory_sheets(wb, inv, first=True)
    buf = _io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f'Packaging_Inventory_{start}_to_{end}.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


# ---------- GPM: opening / closing stock value by grade ----------
# A grade + ungraded  x weighted average purchase rate
# B grade (and C)     x last B grade rate (B grade sale; rate entered in GPM / B grade analysis)
# dump                x 0
_GRADE_COLS = {'a_grade': ('a_grade_qty', 'a_grade_unit', 'pcs_a_grade'), 'b_grade': ('b_grade_qty', 'b_grade_unit', 'pcs_b_grade'),
               'c_grade': ('c_grade_qty', 'c_grade_unit', 'pcs_c_grade'), 'ungraded': ('ungraded_qty', 'ungraded_unit', 'pcs_ungraded'),
               'dump': ('dump_qty', 'dump_unit', 'pcs_dump')}


def _setup_gpm_b_rate_choices():
    conn = _report_conn()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS gpm_b_rate_choices (
            item_key TEXT, item_name TEXT, date TEXT, rate REAL, updated_at TEXT, PRIMARY KEY (item_key, date))''')
        conn.commit()
    finally:
        conn.close()


def _grade_stock(cur, keys, day, is_pcs, w):
    """{grade: qty in the stock unit (kg, or pcs for items counted in pieces)} of the
    stock update(s) of a day + 'missing_weight' (pieces only, no weight per piece)."""
    ph = ','.join('?' * len(keys))
    cols = ', '.join(', '.join(c) for c in _GRADE_COLS.values())
    cur.execute(f'SELECT {cols} FROM stock_updates WHERE norm_item(item) IN ({ph}) AND date = ?', (*keys, day))
    out = {g: 0.0 for g in _GRADE_COLS}
    missing = False
    for row in cur.fetchall():
        for i, g in enumerate(_GRADE_COLS):
            q, u, p = row[i * 3:i * 3 + 3]
            q, p = _num(q), _num(p)
            if _is_pcs_unit(u):
                p, q = (q if q > 0 else p), 0.0
            kg = _qty_to_kg(q, u) if q > 0 else 0.0
            if is_pcs:
                if p > 0:
                    out[g] += p
                elif kg > 0:
                    if w:
                        out[g] += kg / w
                    else:
                        missing = True
            else:
                if kg > 0:
                    out[g] += kg
                elif p > 0:
                    if w:
                        out[g] += p * w
                    else:
                        missing = True
    out['missing_weight'] = missing
    return out


def _wap_rows(cur, keys, lo, hi, is_pcs, w):
    """[(ctrl date, amount, qty in the stock unit)] of the purchase entries of an item.
    Amount = accepted (or received, when accepted is not entered yet) x PO rate in the
    PO unit, or the entry's rate when it was changed on the entry - like GPM purchases.
    PO lines are read once per call (no per-row lookups)."""
    ph = ','.join('?' * len(keys))
    cur.execute(f"SELECT COALESCE(NULLIF(ctrl_date, ''), date), qty_accept, unit_accept, pcs_accept, rate, qty_receive, "
                f"unit_receive, pcs_receive, TRIM(COALESCE(po_number, '')), rate_overridden FROM purchases "
                f"WHERE norm_item(item) IN ({ph}) AND COALESCE(NULLIF(ctrl_date, ''), date) BETWEEN ? AND ?",
                (*keys, lo, hi))
    rows = cur.fetchall()
    pos = sorted({r[8] for r in rows if r[8]})
    po_lines = {}
    for i in range(0, len(pos), 400):
        part = pos[i:i + 400]
        cur.execute(f"SELECT TRIM(po_number), rate, unit FROM generated_pos WHERE TRIM(po_number) IN ({','.join('?' * len(part))}) "
                    f"AND norm_item(item_name) IN ({ph})", (*part, *keys))
        for po, rate, unit in cur.fetchall():
            po_lines.setdefault(po, {'rate': _num(rate), 'unit': unit})
    out = []
    for d, qa, ua, pa, rate, qr, ur, pr, po, overridden in rows:
        qa, pa = _num(qa), _num(pa)
        if qa <= 0 and pa <= 0:
            qa, ua, pa = _num(qr), ur, _num(pr)  # accepted not entered yet: received (GPM worst case)
            if qa <= 0 and pa <= 0:
                continue
        line = po_lines.get(po) or {}
        r_ = _num(rate) if (overridden or not line.get('rate')) else line['rate']
        row = {'qty_accept': qa, 'unit_accept': ua, 'pcs_accept': pa, 'qty_receive': qr, 'unit_receive': ur, 'pcs_receive': pr}
        a = None
        if line.get('unit'):
            c = _purchase_count_qty(row, 'accept', line['unit'])
            if c is not None:
                a = r_ * c
            else:
                q_ = _qty_in_po_unit(qa, ua, line['unit'])
                if q_ is not None:
                    a = r_ * q_
        if a is None:
            a = r_ * qa
        if a <= 0:
            continue
        fam, f = _unit_family(ua)
        kg = qa * f if fam == 'weight' else (qa if fam is None and qa > 0 else 0.0)  # blank unit = kg
        pcs = pa if pa > 0 else (qa if fam == 'count' and f == 'pcs' else 0.0)
        if is_pcs:
            q = pcs if pcs > 0 else (kg / w if w and kg > 0 else 0.0)
        else:
            q = kg if kg > 0 else (pcs * w if w and pcs > 0 else 0.0)
        if q > 0:
            out.append((d, a, q))
    return out


def _gpm_wap(cur, keys, start, end, is_pcs, w, rows=None):
    """Weighted average purchase rate per kg (per piece for items counted in pieces):
    amount / quantity of the purchase entries with CTRL date in the period; none in
    the period -> the 30 days before the end date.
    rows: _wap_rows() already read for a range covering both (faster for many calls)."""
    lo30 = _shift_date(end, -30)
    if rows is None:
        rows = _wap_rows(cur, keys, min(start, lo30), end, is_pcs, w)
    for lo, hi, basis in ((start, end, 'period'), (lo30, end, 'last 30 days')):
        sel = [(a, q) for d, a, q in rows if d and lo <= d <= hi]
        qty = sum(q for _a, q in sel)
        if qty > 0:
            amt = sum(a for a, _q in sel)
            return {'rate': round(amt / qty, 4), 'unit': 'pcs' if is_pcs else 'kg', 'basis': basis,
                    'from': lo, 'to': hi, 'entries': len(sel), 'qty': round(qty, 3), 'amount': round(amt, 2)}
    return None


def _gpm_b_rate(cur, item, keys, on_date, w):
    """B grade rate per kg used to value B / C grade stock:
    1. rate confirmed in GPM for this date, 2. the last B grade sale on or before
    the date, 3. the B grade rate entered in GPM / B grade analysis. None = ask."""
    k = _norm_item(item)
    try:
        cur.execute('SELECT rate FROM gpm_b_rate_choices WHERE item_key = ? AND date = ?', (k, on_date))
        r = cur.fetchone()
        if r and r[0] is not None and _num(r[0]) >= 0:
            return {'rate': _num(r[0]), 'source': 'confirmed in GPM', 'date': on_date}
    except sqlite3.OperationalError:
        pass
    ph = ','.join('?' * len(keys))
    cur.execute(f"SELECT quantity, unit, pcs, rate, total_value, date FROM b_grade_sales WHERE norm_item(item) IN ({ph}) "
                f"AND date <= ? AND COALESCE(rate, 0) > 0 ORDER BY date DESC, id DESC LIMIT 5", (*keys, on_date))
    for q, u, p, rate, tv, d in cur.fetchall():
        fam, f = _unit_family(u)
        if fam == 'weight' or not str(u or '').strip():
            per_kg = _num(rate) / (f if fam == 'weight' else 1.0)
        elif w:
            per_kg = _num(rate) / w  # rate per piece -> per kg
        else:
            continue
        return {'rate': round(per_kg, 4), 'source': 'last B grade sale', 'date': d}
    try:
        cur.execute('SELECT main_b_rate FROM bgrade_rates WHERE item_key = ?', (k,))
        r = cur.fetchone()
        if r and r[0] is not None:
            return {'rate': _num(r[0]), 'source': 'B grade rate entered (GPM / B grade analysis)', 'date': None}
    except sqlite3.OperationalError:
        pass
    return None


def _gpm_stock_valuation(cur, item, keys, start, end, is_pcs, w_start, w_end, vr, settings):
    """Opening (stock update of the start date, less vendor returns) and closing
    (stock update of end + 1) values by grade. vr = vendor returns in the stock unit."""
    wap = _gpm_wap(cur, keys, start, end, is_pcs, w_end or w_start)
    b_date = _shift_date(end, 1)
    b = _gpm_b_rate(cur, item, keys, b_date, w_end or w_start)
    res = {'wap': wap, 'b_rate': b, 'problems': []}
    for side, day, w in (('opening', start, w_start), ('closing', b_date, w_end)):
        g = _grade_stock(cur, keys, day, is_pcs, w)
        au = g['a_grade'] + g['ungraded']
        bc = g['b_grade'] + g['c_grade']
        au_val = 0.0
        au_basis = None
        if au > 0:
            if wap:
                au_val, au_basis = au * wap['rate'], 'weighted average purchase rate'
            else:
                p = _stock_price(cur, item, keys, day)  # no purchase in 30 days: last PO rate
                v, _q, _u, prob = _stock_value(0 if is_pcs else au, au if is_pcs else 0, is_pcs, w, p,
                                               _kg_per_unit(cur, item, p['unit']) if p else None)
                au_val, au_basis = v, ('last PO rate (no purchase in 30 days)' if not prob else None)
                if prob:
                    res['problems'].append(('no_price', side))
        bc_kg = bc * w if is_pcs and w else (bc if not is_pcs else 0.0)
        if is_pcs and bc > 0 and not w:
            res['problems'].append(('no_avg_weight', side))
        bc_val = 0.0
        if bc > 0:
            if b:
                bc_val = bc_kg * b['rate']
            else:
                res['problems'].append(('no_b_rate', side))
        if g['missing_weight']:
            res['problems'].append(('no_avg_weight', side))
        # vendor return (sent back at the buying price, not sold, not dumped): the opening value
        # goes down by return qty x weighted average purchase rate - not limited to the opening stock,
        # so goods bought and returned within the period are also taken off
        vr_val = 0.0
        vr_rate = None
        if side == 'opening' and vr:
            if wap:
                vr_rate = wap['rate']
            elif au > 0 and au_val:
                vr_rate = au_val / au
            else:
                p = _stock_price(cur, item, keys, day)
                v1, _q, _u, prob = _stock_value(0 if is_pcs else 1.0, 1.0 if is_pcs else 0, is_pcs, w, p,
                                                _kg_per_unit(cur, item, p['unit']) if p else None)
                vr_rate = v1 if not prob else None
            if vr_rate:
                vr_val = vr * vr_rate
            else:
                res['problems'].append(('no_price', side))
        res[side] = {'a_ungraded': round(au, 3), 'b_c': round(bc, 3), 'b_c_kg': round(bc_kg, 3), 'dump': round(g['dump'], 3),
                     'a_ungraded_value': round(au_val, 2), 'b_c_value': round(bc_val, 2), 'a_basis': au_basis,
                     'vendor_return': round(vr or 0.0, 3) if side == 'opening' else 0.0,
                     'vendor_return_rate': round(vr_rate, 4) if vr_rate else None,
                     'vendor_return_value': round(vr_val, 2),
                     'value': round(au_val + bc_val - vr_val, 2), 'qty': round(au + bc + g['dump'], 3)}
    return res


def _gpm_stock_items(cur, start, end, mode='standard'):
    canon, aliases = _load_item_catalog(cur)
    cur.execute('SELECT DISTINCT item FROM stock_updates WHERE date BETWEEN ? AND ?',
                (start, _shift_date(end, 1) if mode == 'overall' else end))
    return sorted({n for (raw,) in cur.fetchall() for n in [_resolve_item(raw, canon, aliases)] if n}, key=str.lower), aliases


@app.route('/gpm/stock_rates', methods=['GET', 'POST'])
def gpm_stock_rates():
    """GET ?start&end -> rates GPM will use to value opening / closing stock, per item
    (shown to the user before the GPM is worked out).
    POST {"start", "end", "rates": [{"item", "b_rate"}]} - B grade rates per kg typed
    in: saved for this GPM (closing date) and, when the item had no B grade rate,
    also as its B grade rate (B grade analysis uses it too)."""
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        end = _to_iso_date(data.get('end'))
        if not end:
            return jsonify({'success': False, 'message': 'end date needed'}), 400
        day = _shift_date(end, 1)
        conn = _report_conn()
        saved = 0
        try:
            cur = conn.cursor()
            canon, aliases = _load_item_catalog(cur)
            now = _ist_now().isoformat(timespec='seconds')
            for r in data.get('rates') or []:
                n = _resolve_item(r.get('item'), canon, aliases)
                if not n or r.get('b_rate') in (None, ''):
                    continue
                rate = _num(r.get('b_rate'))
                cur.execute('INSERT OR REPLACE INTO gpm_b_rate_choices (item_key, item_name, date, rate, updated_at) VALUES (?,?,?,?,?)',
                            (_norm_item(n), n, day, rate, now))
                cur.execute('SELECT main_b_rate, mandi_rate FROM bgrade_rates WHERE item_key = ?', (_norm_item(n),))
                old = cur.fetchone()
                if not old or old[0] is None:
                    cur.execute('INSERT OR REPLACE INTO bgrade_rates (item_key, item_name, main_b_rate, mandi_rate, updated_at) VALUES (?,?,?,?,?)',
                                (_norm_item(n), n, rate, old[1] if old else None, now))
                saved += 1
            conn.commit()
        finally:
            conn.close()
        return jsonify({'success': True, 'saved': saved})
    start, end, err = _gpm_dates_from_request()
    if err:
        return err
    mode = request.args.get('mode') or 'standard'
    conn = _report_conn()
    try:
        cur = conn.cursor()
        settings = _item_settings_map(cur)
        items, aliases = _gpm_stock_items(cur, start, end, mode)
        out = []
        for item in items:
            keys = sorted(_keys_for_item(item, aliases))
            is_pcs = _is_pcs_item(item)
            v = _gpm_stock_valuation(cur, item, keys, start, end, is_pcs, _weight_on(cur, item, start, settings),
                                     _weight_on(cur, item, end, settings), 0.0, settings)
            o, c = v['opening'], v['closing']
            if o['qty'] + c['qty'] <= 0:
                continue
            needs_b = (o['b_c'] + c['b_c']) > 0
            out.append({'item': item, 'stock_unit': 'pcs' if is_pcs else 'kg',
                        'wap': v['wap']['rate'] if v['wap'] else None,
                        'wap_basis': (f"{v['wap']['basis']}: {v['wap']['entries']} purchase(s), {v['wap']['qty']:g} "
                                      f"{v['wap']['unit']} for {v['wap']['amount']:,.2f}") if v['wap'] else
                                     'no purchase in the period or the 30 days before - last PO rate used',
                        'b_rate': v['b_rate']['rate'] if v['b_rate'] else None,
                        'b_source': v['b_rate']['source'] if v['b_rate'] else None,
                        'b_date': v['b_rate']['date'] if v['b_rate'] else None,
                        'b_rate_needed': needs_b and not v['b_rate'],
                        'uses_b_rate': needs_b,
                        'opening': o, 'closing': c})
    finally:
        conn.close()
    return jsonify({'success': True, 'start': start, 'end': end, 'items': out,
                    'missing_b_rates': [i['item'] for i in out if i['b_rate_needed']]})


def _gpm_compute(start, end, purchase_source='app', mode='standard'):
    """mode:
      'standard' - item-wise (items in stock) + overall; LMD/FMD from the app entries
      'overall'  - overall GPM of ALL sales and purchases in the period from the
                   Sales Report and Purchase Report (no app purchase / packaging
                   entries when the Purchase Report is there), LMD/FMD from the
                   uploaded expense sheet; only opening / closing stock values
                   come from the app (items without stock in the app = 0).
    purchase_source:
      'app'    - purchases = purchase + packaging entries x PO rate (inventory data)
      'report' - purchases = uploaded Purchase Report: overall uses every purchase
                 in the period, item-wise uses the report lines matched to items
                 (product ID matching, like the Sales Report). Falls back to the
                 app data when no Purchase Report covers the period."""
    mode = 'overall' if mode == 'overall' else 'standard'
    if mode == 'overall':
        purchase_source = 'report'  # falls back to the app data when no Purchase Report covers the period
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        settings = _item_settings_map(cur)
        flags = {}

        def flag(code, severity, message, amount=None, detail=None):
            f = flags.setdefault(code, {'code': code, 'severity': severity, 'message': message,
                                        'count': 0, 'amount': 0.0, 'details': []})
            f['count'] += 1
            if amount:
                f['amount'] = round(f['amount'] + amount, 2)
            if detail and len(f['details']) < 200:
                f['details'].append(detail)

        issue_text = {
            'po_no_rate': ('error', 'PO has no rate - entry rate used instead'),
            'po_no_unit': ('warning', 'PO has no unit'),
            'item_not_on_po': ('error', 'Item is not on the PO - entry rate used'),
            'po_not_found': ('error', 'PO number not found - entry rate used'),
            'no_po_number': ('error', 'No PO number - entry rate used'),
            'unit_mismatch': ('error', 'Entry unit does not match PO unit (e.g. PO per box, entry in kg) - entry rate used'),
            'pcs_converted_with_avg_weight': ('info', 'Pieces converted to kg with the average piece weight'),
            'no_ctrl_date': ('warning', 'No CTRL date - entry date used'),
            'ctrl_date_differs_from_po_date': ('info', 'CTRL date differs from PO expected date'),
            'packaging_in_purchase_entry': ('warning', 'Packaging item entered in Purchase Entry - counted as packaging'),
            'rate_changed_on_entry': ('info', 'Rate changed on the entry - used instead of the PO rate'),
        }

        # ----- purchases (produce + packaging entered in purchase entry) -----
        cur.execute(
            "SELECT id, item, vendor, po_number, qty_receive, unit_receive, qty_accept, unit_accept, "
            "low_grade_qty, low_grade_rate, rate, ctrl_date, date, underweight_qty, underweight_rate, "
            "overweight_qty, overweight_rate, extra_expense, pcs_receive, pcs_accept, rate_overridden, item_tag FROM purchases "
            "WHERE COALESCE(NULLIF(ctrl_date, ''), date) BETWEEN ? AND ?", (start, end))
        cols = ['id', 'item', 'vendor', 'po_number', 'qty_receive', 'unit_receive', 'qty_accept', 'unit_accept',
                'low_grade_qty', 'low_grade_rate', 'rate', 'ctrl_date', 'date', 'underweight_qty', 'underweight_rate',
                'overweight_qty', 'overweight_rate', 'extra_expense', 'pcs_receive', 'pcs_accept', 'rate_overridden', 'item_tag']
        purchases, packaging = [], []
        for r in cur.fetchall():
            row = dict(zip(cols, r))
            row['ctrl_date'] = _to_iso_date(row['ctrl_date'])
            c = _receipt_cost(cur, row, settings, flags, 'produce')
            entry = {'source': 'purchase_entry', 'id': row['id'], 'ctrl_date': row['ctrl_date'] or row['date'],
                     'item': _resolve_item(row['item'], canon, aliases) or row['item'], 'item_as_entered': row['item'],
                     'vendor': row['vendor'], 'po_number': row['po_number'],
                     'qty_received': _num(row['qty_receive']), 'unit_received': row['unit_receive'],
                     'qty_accepted': _num(row['qty_accept']), 'low_grade_qty': _num(row['low_grade_qty']),
                     'rate': c['rate'], 'po_unit': c['po_unit'], 'qty_costed': round(c['qty'] or 0, 3),
                     'basis': c['basis'], 'amount': c['amount'], 'issues': c['issues'],
                     'item_tag': row.get('item_tag'), '_raw': row}
            (packaging if 'packaging_in_purchase_entry' in c['issues'] else purchases).append(entry)
        cur.execute(
            "SELECT id, item, vendor, po_number, qty_receive, unit_receive, qty_accept, unit_accept, rate, ctrl_date, date, "
            "rate_overridden FROM packaging_materials WHERE COALESCE(NULLIF(ctrl_date, ''), date) BETWEEN ? AND ?", (start, end))
        pcols = ['id', 'item', 'vendor', 'po_number', 'qty_receive', 'unit_receive', 'qty_accept', 'unit_accept', 'rate', 'ctrl_date', 'date',
                 'rate_overridden']
        for r in cur.fetchall():
            row = dict(zip(pcols, r))
            row['ctrl_date'] = _to_iso_date(row['ctrl_date'])
            c = _receipt_cost(cur, row, settings, flags, 'packaging')
            packaging.append({'source': 'packaging_entry', 'id': row['id'], 'ctrl_date': row['ctrl_date'] or row['date'],
                              'item': row['item'], 'item_as_entered': row['item'], 'vendor': row['vendor'],
                              'po_number': row['po_number'], 'qty_received': _num(row['qty_receive']),
                              'unit_received': row['unit_receive'], 'qty_accepted': _num(row['qty_accept']),
                              'low_grade_qty': 0.0, 'rate': c['rate'], 'po_unit': c['po_unit'],
                              'qty_costed': round(c['qty'] or 0, 3), 'basis': c['basis'], 'amount': c['amount'],
                              'issues': c['issues']})
        for e in purchases + packaging:
            ref = f"{e['ctrl_date']} | {e['item_as_entered']} | PO {e['po_number'] or '-'} | {e['vendor'] or ''}"
            for code in e['issues']:
                sev, msg = issue_text[code]
                flag(code, sev, msg, e['amount'], ref)
            if e['basis'] == 'worst_case':
                flag('worst_case', 'warning',
                     'Accepted / low-grade quantity not entered - WORST CASE used (received x PO rate)', e['amount'], ref)

        # ----- items with stock update in the period -----
        cur.execute('SELECT DISTINCT item FROM stock_updates WHERE date BETWEEN ? AND ?',
                    (start, _shift_date(end, 1) if mode == 'overall' else end))
        stock_items = sorted({n for (raw,) in cur.fetchall() for n in [_resolve_item(raw, canon, aliases)] if n}, key=str.lower)

        # ----- sales (uploaded report) -----
        cur.execute("SELECT product_key, item_name FROM gpm_product_map")
        pmap = {k: i for k, i in cur.fetchall()}
        cur.execute("SELECT product_key, MAX(product_id), MAX(product_name), SUM(amount), "
                    "SUM(CASE WHEN date_source != 'control_date' THEN 1 ELSE 0 END) "
                    "FROM gpm_report_lines WHERE report_type = 'sales' AND control_date BETWEEN ? AND ? GROUP BY product_key", (start, end))
        sales_products, sales_by_item, sales_lines_total = [], {}, 0.0
        for key, pid, pname, amt, no_ctrl in cur.fetchall():
            amt = amt or 0.0
            sales_lines_total += amt
            item = pmap.get(key)
            item_name = _resolve_item(item, canon, aliases) if item else None
            auto = False
            if not item_name and key not in pmap and pname:
                # not matched by hand yet: matched by name (same as Fill Rate / Item Profit) - check in Product Matching
                item_name = _si_product_item(pname, canon, aliases)
                auto = bool(item_name)
            sales_products.append({'product_key': key, 'product_id': pid, 'product_name': pname,
                                   'amount': round(amt, 2), 'item': item_name, 'mapped': key in pmap, 'auto_matched': auto})
            if auto:
                flag('product_auto_matched', 'info', 'Sales Report product matched to an item by its name - check it in '
                     'Product Matching (save the match, or correct it)', amt, f"{pname} -> {item_name}")
            if item_name:
                sales_by_item[item_name] = sales_by_item.get(item_name, 0.0) + amt
            elif key not in pmap:
                flag('product_not_matched', 'error', 'Sales Report product not matched to an app item - left out of item-wise GPM',
                     amt, f"{pid or ''} {pname or ''}".strip())
            if no_ctrl:
                flag('sales_no_control_date', 'warning', 'Sales Report rows without control date - invoice date used', None,
                     f"{pid or pname}: {no_ctrl} rows")
        cur.execute("SELECT SUM(amount), COUNT(*), SUM(CASE WHEN date_source != 'control_date' THEN 1 ELSE 0 END) "
                    "FROM gpm_report_invoices WHERE report_type = 'sales' AND control_date BETWEEN ? AND ?", (start, end))
        inv_total, inv_count, inv_no_ctrl = cur.fetchone()
        if inv_count:
            sales_total, sales_source = inv_total or 0.0, 'invoice totals'
            if sales_lines_total and abs((inv_total or 0) - sales_lines_total) > max(1.0, 0.005 * abs(inv_total or 0)):
                flag('sales_invoice_vs_items', 'info',
                     f'Invoice totals ({inv_total:,.2f}) differ from item rows ({sales_lines_total:,.2f}) - '
                     'taxes, discounts or round-off; overall GPM uses invoice totals')
            if inv_no_ctrl:
                flag('sales_no_control_date', 'warning', 'Sales Report rows without control date - invoice date used',
                     None, f'{inv_no_ctrl} invoices')
        else:
            sales_total, sales_source = sales_lines_total, 'item rows'
        cur.execute("SELECT DISTINCT control_date FROM gpm_report_invoices WHERE report_type='sales' AND control_date BETWEEN ? AND ? "
                    "UNION SELECT DISTINCT control_date FROM gpm_report_lines WHERE report_type='sales' AND control_date BETWEEN ? AND ?",
                    (start, end, start, end))
        sales_days = {r[0] for r in cur.fetchall()}
        missing_days = [d for d in _date_range(start, end) if d not in sales_days]
        if missing_days:
            flag('sales_days_missing', 'error' if len(missing_days) == len(_date_range(start, end)) else 'warning',
                 'No Sales Report data for these dates - upload the Sales Report covering them', None, ', '.join(missing_days))

        # ----- uploaded purchase report (cross-check only) -----
        cur.execute("SELECT SUM(amount), COUNT(*) FROM gpm_report_invoices WHERE report_type = 'purchase' AND control_date BETWEEN ? AND ?", (start, end))
        pr_total, pr_count = cur.fetchone()
        if not pr_count:
            cur.execute("SELECT SUM(amount), COUNT(*) FROM gpm_report_lines WHERE report_type = 'purchase' AND control_date BETWEEN ? AND ?", (start, end))
            pr_total, pr_count = cur.fetchone()

        # ----- Purchase Report lines matched to items (same product matching as sales) -----
        cur.execute("SELECT product_key, MAX(product_id), MAX(product_name), SUM(amount) FROM gpm_report_lines "
                    "WHERE report_type = 'purchase' AND control_date BETWEEN ? AND ? GROUP BY product_key", (start, end))
        pr_products, pr_by_item, pr_packaging, pr_lines_total, pr_unmatched = [], {}, 0.0, 0.0, 0.0
        for key, pid, pname, amt in cur.fetchall():
            amt = amt or 0.0
            pr_lines_total += amt
            item = pmap.get(key)
            item_name = _resolve_item(item, canon, aliases) if item else None
            pr_products.append({'product_key': key, 'product_id': pid, 'product_name': pname,
                                'amount': round(amt, 2), 'item': item_name, 'mapped': key in pmap})
            if item_name and settings.get(_norm_item(item_name), {}).get('is_packaging'):
                pr_packaging += amt
            elif item_name:
                pr_by_item[item_name] = pr_by_item.get(item_name, 0.0) + amt
            elif key not in pmap:
                pr_unmatched += amt
        use_report = purchase_source in ('report', 'auto') and bool(pr_count)
        if purchase_source == 'report' and not pr_count:
            flag('purchase_report_missing_for_period', 'warning',
                 'No Purchase Report uploaded for these dates - app purchase and packaging entries used')
        if use_report:
            for p in pr_products:
                if not p['mapped']:
                    flag('purchase_product_not_matched', 'error',
                         'Purchase Report product not matched to an app item - left out of item-wise GPM '
                         '(match it in Product Matching > Purchase)', p['amount'],
                         f"{p['product_id'] or ''} {p['product_name'] or ''}".strip())

        # ----- FMD per kg of each PO (item tag -> PO -> FMD entries) and packaging cost per kg / piece -----
        fmd_po = _fmd_per_kg(cur, [e['po_number'] for e in purchases], settings) if mode == 'standard' else {}
        pk_costs = _gpm_packaging_costs(cur) if mode == 'standard' else {}

        # ----- item-wise -----
        items_out = []
        for item in stock_items:
            keys = sorted(_keys_for_item(item, aliases))
            ph = ','.join('?' * len(keys))
            is_pcs = _is_pcs_item(item)
            avg_w_start = _weight_on(cur, item, start, settings)   # weight valid on the start date
            avg_w = _weight_on(cur, item, end, settings)            # weight valid on the end date
            first = _compute_admin_report(conn, item, start, keep_kg=True)
            last = _compute_admin_report(conn, item, end, keep_kg=True)
            cur.execute(f"SELECT quantity_sent, unit, pcs FROM vendor_rejections WHERE norm_item(item) IN ({ph}) AND COALESCE(NULLIF(ctrl_date, ''), date) BETWEEN ? AND ?",
                        (*keys, start, end))
            vr_kg = vr_pcs = 0.0
            for q, u, p in cur.fetchall():
                vr_kg += _qty_to_kg(q, u)
                vr_pcs += _entry_pcs(q, u, p, is_pcs)
            open_kg = max(first['stock_today'] - vr_kg, 0.0)
            open_pcs = max(first['stock_today_pcs'] - vr_pcs, 0.0)
            close_kg, close_pcs = last['stock_next_day'], last['stock_next_day_pcs']
            p_open = _stock_price(cur, item, keys, start)
            p_close = _stock_price(cur, item, keys, end)
            # stock value by grade: A + ungraded x weighted avg purchase rate, B / C x B grade rate, dump x 0
            sv = _gpm_stock_valuation(cur, item, keys, start, end, is_pcs, avg_w_start, avg_w,
                                      vr_pcs if is_pcs else vr_kg, settings)
            o_val, c_val = sv['opening']['value'], sv['closing']['value']
            for prob, side in sorted(set(sv['problems'])):
                msg = {'no_price': 'No purchase in the period / 30 days before and no PO rate for the item (check the item '
                                   'name - merge duplicate names) - A grade + ungraded stock valued at 0',
                       'no_avg_weight': 'Average weight per piece not entered (daily weights / Item Settings) - '
                                        'stock in pieces only valued at 0',
                       'no_b_rate': 'No B grade rate for the item (no B grade sale, none entered) - B grade stock valued at 0'}[prob]
                flag('stock_' + prob, 'error', msg, None, f'{item} ({side})')
            if sv['wap']:
                p_open = p_close = None  # weighted average used, not the last PO rate
            used = [p for p, q in ((p_open, open_kg + open_pcs), (p_close, close_kg + close_pcs)) if q > 0]
            for p in ([used[0]] if len(used) == 2 and used[0] == used[1] else used):
                if p and p['source'] == 'po_not_received':
                    flag('price_from_unreceived_po', 'info', 'No received PO before the date - latest PO rate used for stock value', None, item)
                elif p and p['source'] == 'manual':
                    flag('price_entered', 'info', 'Rate entered by you used for stock value', None,
                         f"{item}: {p['rate']:g} per {p['unit']} on {p['date']}")
                elif p and p['source'] in ('next_received', 'next_po') and not p.get('confirmed'):
                    flag('price_from_later_po', 'warning',
                         'No purchase entry on or before the date (stock is older than the first purchase in the app) - '
                         'rate of the next PO used for stock value', None, f"{item}: PO {p['po_number']} ({p['date']})")
            if not last['has_closing_stock']:
                flag('no_closing_stock', 'error', f'No stock update on {_shift_date(end, 1)} (closing stock) - closing taken as 0', None, item)
            cur.execute(f'SELECT 1 FROM stock_updates WHERE norm_item(item) IN ({ph}) AND date = ? LIMIT 1', (*keys, start))
            if not cur.fetchone():
                flag('no_opening_stock', 'info', f'No stock update on {start} (opening stock) - opening taken as 0', None, item)
            if vr_kg or vr_pcs:
                flag('vendor_return_adjusted', 'info', 'Vendor returns in the period taken off the opening stock value '
                     '(return qty x weighted average purchase rate)', sv['opening'].get('vendor_return_value'),
                     f"{item}: {round(vr_pcs if is_pcs else vr_kg, 3)} {'pcs' if is_pcs else 'kg'}"
                     f" x {sv['opening'].get('vendor_return_rate') or 0:g} = {sv['opening'].get('vendor_return_value') or 0:,.2f}")
            item_purch = [e for e in purchases if _norm_item(e['item']) == _norm_item(item)]
            p_amt_app = sum(e['amount'] for e in item_purch)
            p_amt_report = pr_by_item.get(item, 0.0)
            p_amt = p_amt_report if use_report else p_amt_app
            worst = [] if use_report else [e for e in item_purch if e['basis'] == 'worst_case']
            s_amt = sales_by_item.get(item, 0.0)
            if s_amt == 0:
                flag('no_sales_for_item', 'warning', 'Item has stock but no matched sales in the period', None, item)
            gp = c_val + s_amt - p_amt - o_val
            # FMD: kg out (sales, B grade, mandi, dump, vendor return) x FMD per kg of each tag's PO,
            # check stock loss and entries without a known tag x weighted average FMD per kg of those tags
            if mode == 'standard':
                fo = _gpm_fmd_out(cur, item, keys, start, end, is_pcs, settings)
            else:
                fo = {'cost': 0.0, 'kg': 0.0, 'avg_per_kg': None, 'lines': [], 'out_by_source': {}, 'no_rate_kg': 0.0,
                      'check_stock_loss_kg': 0.0}
            fmd_cost, fmd_kg, fmd_lines = fo['cost'], fo['kg'], fo['lines']
            if mode == 'standard':
                for l in fmd_lines:
                    if l['kind'] == 'tag' and not l['fmd_per_kg']:
                        flag('fmd_not_found_for_po', 'info', 'No FMD entry for the PO of a tag that went out - FMD 0 for it '
                             '(vendor delivered, or FMD not entered)', None, f"{item} | tag {l['tag']} | PO {l['po_number']}")
                if fo['no_rate_kg'] > 0:
                    flag('fmd_entries_without_tag', 'info', 'Entries going out without a tag (or a tag not found in purchase entries) - '
                         'weighted average FMD per kg used', None, f"{item}: {fo['no_rate_kg']} kg")
                if fmd_kg > 0 and fo['avg_per_kg'] is None:
                    flag('fmd_no_rate', 'warning', 'No tagged entry with an FMD rate - check stock loss / untagged kg have no FMD cost',
                         None, item)
            gp_fmd = gp - fmd_cost
            # packaging cost: saved cost per kg / piece x quantity dispatched in Sales entries of the period
            pkc = pk_costs.get(_norm_item(item))
            sold_qty = _sales_qty_item_unit(cur, item, keys, start, end, is_pcs, settings) if mode == 'standard' else 0.0
            pk_cost = round((pkc['cost'] or 0) * sold_qty, 2) if pkc else 0.0
            if mode == 'standard' and not pkc:
                flag('packaging_cost_not_entered', 'warning', 'Packaging cost per kg / piece not entered for the item - taken as 0',
                     None, item)
            gp_fmd_pk = gp_fmd - pk_cost
            items_out.append({
                'item': item, 'stock_unit': 'pcs' if is_pcs else 'kg',
                'opening_stock': round(first['stock_today_pcs'] if is_pcs else first['stock_today'], 3),
                'vendor_returns': round(vr_pcs if is_pcs else vr_kg, 3),
                'opening_stock_adjusted': round(open_pcs if is_pcs else open_kg, 3),
                'opening_rate': p_open['rate'] if p_open else None, 'opening_rate_unit': p_open['unit'] if p_open else None,
                'opening_rate_po': p_open['po_number'] if p_open else None,
                'opening_value': round(o_val, 2),
                'vendor_return_value': sv['opening'].get('vendor_return_value'),
                'wap_rate': sv['wap']['rate'] if sv['wap'] else None, 'wap_unit': sv['wap']['unit'] if sv['wap'] else None,
                'wap_basis': sv['wap']['basis'] if sv['wap'] else None,
                'b_rate_per_kg': sv['b_rate']['rate'] if sv['b_rate'] else None,
                'b_rate_source': sv['b_rate']['source'] if sv['b_rate'] else None,
                'opening_by_grade': sv['opening'], 'closing_by_grade': sv['closing'],
                'closing_stock': round(close_pcs if is_pcs else close_kg, 3),
                'closing_rate': p_close['rate'] if p_close else None, 'closing_rate_unit': p_close['unit'] if p_close else None,
                'closing_rate_po': p_close['po_number'] if p_close else None,
                'closing_value': round(c_val, 2),
                'purchase_amount': round(p_amt, 2), 'purchase_entries': len(item_purch),
                'purchase_amount_app': round(p_amt_app, 2),
                'purchase_amount_report': round(p_amt_report, 2) if pr_count else None,
                'worst_case_entries': len(worst), 'worst_case_amount': round(sum(e['amount'] for e in worst), 2),
                'sales_amount': round(s_amt, 2),
                'gross_profit': round(gp, 2),
                'gp_percent': round(gp / s_amt * 100, 2) if s_amt else None,
                'avg_piece_weight_kg': avg_w if is_pcs else None,
                'fmd_cost': round(fmd_cost, 2), 'fmd_kg': round(fmd_kg, 3),
                'fmd_per_kg': round(fmd_cost / fmd_kg, 4) if fmd_kg > 0 else None, 'fmd_lines': fmd_lines,
                'fmd_out_by_source': fo['out_by_source'], 'fmd_avg_tag_rate': fo['avg_per_kg'],
                'gp_after_fmd': round(gp_fmd, 2),
                'gp_after_fmd_percent': round(gp_fmd / s_amt * 100, 2) if s_amt else None,
                'packaging_cost_per_unit': pkc['cost'] if pkc else None, 'packaging_cost_unit': 'pcs' if is_pcs else 'kg',
                'sold_qty': sold_qty, 'packaging_cost': pk_cost,
                'gp_after_fmd_packaging': round(gp_fmd_pk, 2),
                'gp_after_fmd_packaging_percent': round(gp_fmd_pk / s_amt * 100, 2) if s_amt else None,
            })

        # ----- LMD / FMD -----
        logistics = {}
        for t in ('lmd_data', 'fmd_data'):
            held = _pending_entry_ids(cur, t)  # 2nd entries waiting for head approval are left out
            held_sql = f" AND id NOT IN ({','.join(str(int(x)) for x in held)})" if held else ''
            cur.execute(f"SELECT SUM(total_amount), COUNT(*), SUM(CASE WHEN ctrl_date IS NULL OR ctrl_date = '' THEN 1 ELSE 0 END), "
                        f"SUM(amount_paid) "
                        f"FROM {t} WHERE COALESCE(NULLIF(ctrl_date, ''), date) BETWEEN ? AND ?{held_sql}", (start, end))
            if held:
                flag('logistics_held', 'warning', 'LMD/FMD entries waiting for head approval - left out of the total', None,
                     f"{t.split('_')[0].upper()}: {len(held)}")
            amt, cnt, no_ctrl, paid = cur.fetchone()
            logistics[t] = {'amount': round(amt or 0, 2), 'entries': cnt, 'paid': round(paid or 0, 2)}
            if no_ctrl:
                flag('logistics_no_ctrl_date', 'warning', 'LMD/FMD entries without CTRL date - entry date used', None,
                     f"{t.split('_')[0].upper()}: {no_ctrl}")

        purchase_total_app = round(sum(e['amount'] for e in purchases), 2)
        packaging_total_app = round(sum(e['amount'] for e in packaging), 2)
        if use_report:
            # every purchase of the period from the Purchase Report; packaging is
            # split out only through lines matched to packaging items
            purchase_total = round((pr_total or 0.0) - pr_packaging, 2)
            packaging_total = round(pr_packaging, 2)
            if not pr_lines_total:
                flag('purchase_report_no_items', 'info',
                     'Purchase Report has no item rows - packaging cannot be split out, the whole report total '
                     'is used as purchases')
        else:
            purchase_total, packaging_total = purchase_total_app, packaging_total_app
        lmd, fmd = logistics['lmd_data']['amount'], logistics['fmd_data']['amount']
        unsplit = 0.0
        # ----- expense sheet: LMD / FMD paid, matched against the app's LMD + FMD -----
        exp = _expense_summary(cur, start, end)
        expense_check = None
        if exp['rows']:
            app_total = round(lmd + fmd, 2)
            app_paid = round(logistics['lmd_data']['paid'] + logistics['fmd_data']['paid'], 2)
            diff = round(exp['lmd_fmd_total'] - app_total, 2)
            expense_check = {
                'sheet_lmd': exp['lmd'], 'sheet_fmd': exp['fmd'], 'sheet_not_split': exp['logistics_unsplit'],
                'sheet_lmd_fmd_total': exp['lmd_fmd_total'], 'sheet_other': exp['other'],
                'sheet_paid': exp['lmd_fmd_paid'],
                'app_lmd': lmd, 'app_fmd': fmd, 'app_total': app_total, 'app_paid': app_paid,
                'difference': diff, 'difference_vs_app_paid': round(exp['lmd_fmd_paid'] - app_paid, 2),
                'lmd_difference': round(exp['lmd'] - lmd, 2) if not exp['logistics_unsplit'] else None,
                'fmd_difference': round(exp['fmd'] - fmd, 2) if not exp['logistics_unsplit'] else None,
                'days': exp['days'], 'rows': exp['rows'], 'categories': exp['categories'],
            }
            if abs(diff) > 1:
                flag('expense_vs_lmd_fmd', 'warning',
                     f"Expense sheet LMD/FMD total ({exp['lmd_fmd_total']:,.2f}) differs from the app's LMD + FMD "
                     f"({app_total:,.2f}) by {diff:,.2f}", abs(diff),
                     f"LMD: sheet {exp['lmd']:,.2f} / app {lmd:,.2f} · FMD: sheet {exp['fmd']:,.2f} / app {fmd:,.2f}"
                     + (f" · not split in sheet {exp['logistics_unsplit']:,.2f}" if exp['logistics_unsplit'] else ''))
            if exp['rows_without_control_date']:
                flag('expense_no_control_date', 'info', 'Expense sheet rows without control date - their date was used',
                     None, f"{exp['rows_without_control_date']} rows")
        logistics_source = 'app'
        if mode == 'overall':
            if exp['rows']:
                lmd, fmd, unsplit = exp['lmd'], exp['fmd'], exp['logistics_unsplit']
                logistics_source = 'expense_sheet'
                missing = len(_date_range(start, end)) - exp['days']
                if missing > 0:
                    flag('expense_days_missing', 'warning',
                         f'Expense sheet has no rows for {missing} of the {len(_date_range(start, end))} day(s)')
            else:
                flag('expense_sheet_missing', 'warning',
                     'No expense sheet uploaded for these dates - LMD / FMD taken from the app entries')
        opening_total = round(sum(i['opening_value'] for i in items_out), 2)
        closing_total = round(sum(i['closing_value'] for i in items_out), 2)
        base = closing_total + sales_total - purchase_total - opening_total
        # packaging material stock (Packaging Stock): used = opening + packaging purchases - closing
        pk_open = _packaging_stock_value(cur, start)
        pk_close = _packaging_stock_value(cur, _shift_date(end, 1))
        packaging_purchases = packaging_total
        if pk_open['entered'] or pk_close['entered']:
            packaging_total = round(packaging_purchases + pk_open['value'] - pk_close['value'], 2)
            if not pk_open['entered']:
                flag('packaging_stock_no_opening', 'warning', f'No packaging stock entered on {start} (opening) - taken as 0')
            if not pk_close['entered']:
                flag('packaging_stock_no_closing', 'warning', f'No packaging stock entered on {_shift_date(end, 1)} (closing) - taken as 0')
            for n in sorted(set(pk_open['missing'] + pk_close['missing'])):
                flag('packaging_stock_no_rate', 'error', 'Packaging item has no PO / entry rate - its stock valued at 0', None, n)
        variants = {
            'excluding_packaging_and_lmd_fmd': round(base, 2),
            'including_packaging': round(base - packaging_total, 2),
            'including_lmd_fmd': round(base - lmd - fmd - unsplit, 2),
            'including_packaging_and_lmd_fmd': round(base - packaging_total - lmd - fmd - unsplit, 2),
        }
        app_total = purchase_total_app + packaging_total_app
        if pr_count and abs((pr_total or 0) - app_total) > max(1.0, 0.02 * abs(pr_total or 0)):
            flag('purchase_report_differs', 'warning',
                 f'Uploaded Purchase Report total ({(pr_total or 0):,.2f}) differs from app purchases + packaging ({app_total:,.2f})')
        po_payments = _po_payment_check(cur, purchases + packaging, start, end, flag)
        for e in purchases + packaging:
            e.pop('_raw', None)
        worst_entries = [] if use_report else [e for e in purchases + packaging if e['basis'] == 'worst_case']
        sev_order = {'error': 0, 'warning': 1, 'info': 2}
        return {
            'start': start, 'end': end, 'mode': mode,
            'is_worst_case': bool(worst_entries),
            'worst_case_entries': len(worst_entries),
            'worst_case_amount': round(sum(e['amount'] for e in worst_entries), 2),
            'overall': {
                'sales_total': round(sales_total, 2), 'sales_source': sales_source,
                'purchase_total': purchase_total, 'packaging_total': packaging_total,
                'packaging_purchases': round(packaging_purchases, 2),
                'packaging_opening_value': pk_open['value'], 'packaging_closing_value': pk_close['value'],
                'packaging_stock_entered': pk_open['entered'] or pk_close['entered'],
                'packaging_opening_stock': pk_open['rows'], 'packaging_closing_stock': pk_close['rows'],
                'lmd_total': round(lmd, 2), 'fmd_total': round(fmd, 2), 'lmd_fmd_not_split': round(unsplit, 2),
                'logistics_source': logistics_source, 'expense_check': expense_check,
                'lmd_total_app': logistics['lmd_data']['amount'], 'fmd_total_app': logistics['fmd_data']['amount'],
                'opening_stock_value': opening_total, 'closing_stock_value': closing_total,
                'purchase_report_total': round(pr_total, 2) if pr_count else None,
                'purchase_source': 'report' if use_report else 'app',
                'purchase_total_app': purchase_total_app, 'packaging_total_app': packaging_total_app,
                'purchase_report_unmatched': round(pr_unmatched, 2) if use_report else None,
                'gross_profit': variants,
                'gp_percent': {k: (round(v / sales_total * 100, 2) if sales_total else None) for k, v in variants.items()},
                'items_fmd_cost': round(sum(i['fmd_cost'] for i in items_out), 2),
                'items_packaging_cost': round(sum(i['packaging_cost'] for i in items_out), 2),
            },
            'items': sorted(items_out, key=lambda i: -i['gross_profit']),
            'purchases': purchases, 'packaging': packaging,
            'logistics': logistics,
            'sales_products': sorted(sales_products, key=lambda p: -p['amount']),
            'purchase_products': sorted(pr_products, key=lambda p: -p['amount']),
            'purchase_report_available': bool(pr_count),
            'po_payments': po_payments,
            'flags': sorted(flags.values(), key=lambda f: (sev_order[f['severity']], -f['count'])),
        }
    finally:
        conn.close()


def _gpm_dates_from_request():
    start = _to_iso_date(request.args.get('start'))
    end = _to_iso_date(request.args.get('end')) or start
    if not start:
        return None, None, (jsonify({'success': False, 'message': 'start date (yyyy-MM-dd) is required'}), 400)
    if end < start:
        start, end = end, start
    return start, end, None


def _gpm_questions(start, end):
    """What GPM needs from the user before the report can value the stock:
      avg_weight     - pieces item, no average weight per piece for that date
      kg_per_unit    - PO priced per box / bag / crate / piece but stock in kg
      price_choice   - stock older than the first purchase: use the next PO rate or enter a rate
      price_missing  - no purchase / PO rate at all: enter a rate"""
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        settings = _item_settings_map(cur)
        cur.execute('SELECT DISTINCT item FROM stock_updates WHERE date BETWEEN ? AND ?', (start, end))
        items = sorted({n for (raw,) in cur.fetchall() for n in [_resolve_item(raw, canon, aliases)] if n}, key=str.lower)
        out, seen = [], set()

        def ask(q, key):
            if key not in seen:
                seen.add(key)
                out.append(q)

        for item in items:
            if settings.get(_norm_item(item), {}).get('is_packaging'):
                continue
            keys = sorted(_keys_for_item(item, aliases))
            is_pcs = _is_pcs_item(item)
            first = _compute_admin_report(conn, item, start, keep_kg=True)
            last = _compute_admin_report(conn, item, end, keep_kg=True)
            for which, d, kg, pcs in (('opening', start, first['stock_today'], first['stock_today_pcs']),
                                      ('closing', end, last['stock_next_day'], last['stock_next_day_pcs'])):
                if kg <= 0 and pcs <= 0:
                    continue
                qty, qty_unit = (round(pcs, 2), 'pcs') if is_pcs else (round(kg, 2), 'kg')
                p = _stock_price(cur, item, keys, d)
                base = {'item': item, 'date': d, 'which': which, 'qty': qty, 'qty_unit': qty_unit, 'is_pcs': is_pcs}
                if not p:
                    ask(dict(base, type='price_missing'), ('price', item, d))
                elif p['source'] in ('next_received', 'next_po') and not p.get('confirmed'):
                    ask(dict(base, type='price_choice', next_rate=p['rate'], next_unit=p['unit'],
                             next_po=p['po_number'], next_date=p['date']), ('price', item, d))
                fam, f = _unit_family(p['unit']) if p else (None, None)
                needs_weight = is_pcs and (not p or fam == 'weight' or (fam, f) != ('count', 'pcs')
                                           or p['source'] in ('next_received', 'next_po'))
                # entries in pieces and kg on that day can't be added without a weight
                rep_row = first if which == 'opening' else last
                if d in (rep_row.get('weight_needed_dates') or []) or \
                        (which == 'opening' and start in (first.get('weight_needed_dates') or [])):
                    needs_weight = True
                if needs_weight and not _weight_on(cur, item, d, settings):
                    cur.execute('SELECT avg_piece_weight_kg, date FROM item_daily_weights WHERE item_key = ? '
                                'AND avg_piece_weight_kg > 0 ORDER BY date DESC LIMIT 1', (_norm_item(item),))
                    last_w = cur.fetchone()
                    ask(dict(base, type='avg_weight', last_weight=last_w[0] if last_w else None,
                             last_weight_date=last_w[1] if last_w else None), ('w', item, d))
                if p and fam != 'weight' and not (is_pcs and (fam, f) == ('count', 'pcs')) \
                        and not _kg_per_unit(cur, item, p['unit']):
                    ask({'type': 'kg_per_unit', 'item': item, 'unit': p['unit'], 'rate': p['rate'],
                         'po_number': p['po_number'], 'is_pcs': is_pcs}, ('u', item, p['unit']))
        order = {'price_missing': 0, 'price_choice': 1, 'kg_per_unit': 2, 'avg_weight': 3}
        out.sort(key=lambda q: (order[q['type']], q['item'].lower(), q.get('date') or ''))
        return out
    finally:
        conn.close()


# ---------- GPM: FMD cost per kg (by item tag -> PO -> FMD entries) and packaging cost per kg / piece ----------
def _setup_gpm_extra_costs():
    conn = _report_conn()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS gpm_packaging_costs (
            item_key TEXT PRIMARY KEY, item_name TEXT, cost REAL, unit TEXT, updated_at TEXT)''')
        conn.commit()
    finally:
        conn.close()


def _po_tokens(po):
    """'11477' -> ['11477']; '11477, 11478' / '11477/11478' -> both."""
    s = str(po or '').strip()
    if not s:
        return []
    parts = [p.strip() for p in _re.split(r'[,;/&|]+', s) if p.strip()]
    return parts or [s]


def _entry_kg(cur, item, qa, ua, qr, ur, pa, pr, day, settings):
    """Kg of a purchase entry: accepted when entered, else received (pieces x weight per piece)."""
    use_acc = _num(qa) > 0 or _num(pa) > 0
    q, u, p = (qa, ua, pa) if use_acc else (qr, ur, pr)
    fam, f = _unit_family(u)
    if _num(q) > 0 and fam == 'weight':
        return _num(q) * f, ('accepted' if use_acc else 'received')
    pcs = _num(q) if (_num(q) > 0 and (fam == 'count' or _is_pcs_unit(u))) else _num(p)
    if pcs > 0:
        w = _weight_on(cur, item, day, settings)
        if w:
            return pcs * w, ('accepted' if use_acc else 'received') + ' pcs x weight'
        kpu = _kg_per_unit(cur, item, u) if u else None
        if kpu:
            return pcs * kpu, ('accepted' if use_acc else 'received') + f' {u} x kg per {u}'
    return 0.0, 'no kg'


def _fmd_per_kg(cur, po_numbers, settings):
    """{po: {'fmd': amount, 'kg': kg of all purchase entries of the PO, 'per_kg', 'fmd_entries': n}}.
    All FMD entries of the PO count (one PO can have several FMDs). An FMD written for more than one PO
    is shared between them by their kg."""
    want = {str(p).strip() for p in po_numbers if str(p or '').strip()}
    if not want:
        return {}
    held = _pending_entry_ids(cur, 'fmd_data')
    cur.execute('SELECT id, po_number, total_amount FROM fmd_data WHERE po_number IS NOT NULL AND TRIM(po_number) <> \'\'')
    fmds = []
    all_pos = set()
    for fid, po, amt in cur.fetchall():
        if fid in held:
            continue
        toks = _po_tokens(po)
        if any(t in want for t in toks):
            fmds.append((fid, toks, _num(amt)))
            all_pos |= set(toks)
    if not fmds:
        return {}
    kg = {p: 0.0 for p in all_pos}
    ph = ','.join('?' * len(all_pos))
    canon, aliases = _load_item_catalog(cur)
    cur.execute(f"SELECT TRIM(po_number), item, qty_accept, unit_accept, qty_receive, unit_receive, pcs_accept, pcs_receive, "
                f"COALESCE(NULLIF(ctrl_date, ''), date) FROM purchases WHERE TRIM(po_number) IN ({ph})", tuple(all_pos))
    for po, item, qa, ua, qr, ur, pa, pr, d in cur.fetchall():
        it = _resolve_item(item, canon, aliases) or item
        k, _how = _entry_kg(cur, it, qa, ua, qr, ur, pa, pr, _to_iso_date(d) or d, settings)
        kg[po] = kg.get(po, 0.0) + k
    out = {}
    for fid, toks, amt in fmds:
        tot = sum(kg.get(t, 0.0) for t in toks)
        for t in toks:
            share = amt * (kg.get(t, 0.0) / tot) if tot > 0 else amt / len(toks)
            o = out.setdefault(t, {'fmd': 0.0, 'kg': round(kg.get(t, 0.0), 3), 'fmd_entries': 0})
            o['fmd'] += share
            o['fmd_entries'] += 1
    for t, o in out.items():
        o['fmd'] = round(o['fmd'], 2)
        o['per_kg'] = round(o['fmd'] / o['kg'], 4) if o['kg'] > 0 else None
    return out


_FMD_OUT_SOURCES = (
    ('sales', 'Sales', 'quantity', 'unit', 'pcs', 'date'),
    ('b_grade_sales', 'B grade', 'quantity', 'unit', 'pcs', 'date'),
    ('mandi_resales', 'Mandi', 'quantity', 'unit', 'pcs', 'date'),
    ('dump_sales', 'Dump', 'quantity', 'unit', 'pcs', 'date'),
    ('vendor_rejections', 'Vendor return', 'quantity_sent', 'unit', 'pcs', "COALESCE(NULLIF(ctrl_date, ''), date)"),
)


def _gpm_fmd_out(cur, item, keys, start, end, is_pcs, settings):
    """FMD cost of the kg that went out of the warehouse in the period:
    Sales + B grade + Mandi + Dump + Vendor return, each entry x FMD per kg of its tag's PO,
    + check stock loss (positive check stock, no tag) x weighted average FMD per kg of those tags."""
    ph = ','.join('?' * len(keys))
    outs = []  # (source, tag, kg, date)
    wcache = {}
    for table, label, qc, uc, pc, dc in _FMD_OUT_SOURCES:
        if not _table_exists(cur, table):
            continue
        cols = {r[1] for r in cur.execute(f'PRAGMA table_info({table})').fetchall()}
        tagc = 'item_tag' if 'item_tag' in cols else 'NULL'
        cur.execute(f'SELECT {qc}, {uc}, {pc}, {tagc}, {dc} FROM {table} WHERE norm_item(item) IN ({ph}) AND {dc} BETWEEN ? AND ?',
                    (*keys, start, end))
        for q, u, p, tag, d in cur.fetchall():
            kg, _how = _entry_kg(cur, item, q, u, None, None, p, None, _to_iso_date(d) or d, settings)
            if kg > 0:
                outs.append((label, str(tag or '').strip(), kg, d))
    # tag -> PO of its purchase entry
    tags = sorted({t for _l, t, _k, _d in outs if t})
    tag_po = {}
    if tags:
        tph = ','.join('?' * len(tags))
        cur.execute(f'SELECT LOWER(TRIM(item_tag)), TRIM(po_number) FROM purchases WHERE LOWER(TRIM(item_tag)) IN ({tph})',
                    [t.lower() for t in tags])
        for t, po in cur.fetchall():
            if po:
                tag_po.setdefault(t, po)
    fmd_po = _fmd_per_kg(cur, set(tag_po.values()), settings)

    def rate_of(tag):
        po = tag_po.get(tag.lower()) if tag else None
        if not po:
            return None, None, None  # no tag / tag not found in purchase entries
        infos = [fmd_po[t] for t in _po_tokens(po) if t in fmd_po and fmd_po[t].get('per_kg') is not None]
        return po, (sum(i['per_kg'] for i in infos) if infos else 0.0), infos
    by_tag = {}
    untagged = {}
    for label, tag, kg, d in outs:
        po, rate, infos = rate_of(tag)
        if rate is None:
            untagged[label] = untagged.get(label, 0.0) + kg
            continue
        b = by_tag.setdefault(tag, {'tag': tag, 'po_number': po, 'fmd_per_kg': rate, 'kg': 0.0, 'by_source': {},
                                    'po_fmd_total': round(sum(i['fmd'] for i in infos), 2) if infos else 0.0,
                                    'po_kg': round(sum(i['kg'] for i in infos), 3) if infos else None})
        b['kg'] += kg
        b['by_source'][label] = round(b['by_source'].get(label, 0.0) + kg, 3)
    tagged_kg = sum(b['kg'] for b in by_tag.values())
    tagged_cost = sum(b['kg'] * b['fmd_per_kg'] for b in by_tag.values())
    avg = (tagged_cost / tagged_kg) if tagged_kg > 0 else None
    # check stock loss: positive check stock of each day (kg)
    loss = 0.0
    for day in _date_range(start, end):
        cur.execute(f'SELECT check_stock FROM admin_report WHERE norm_item(item) IN ({ph}) AND date = ? LIMIT 1', (*keys, day))
        r = cur.fetchone()
        if r is None:
            continue
        g = _num(r[0])
        if g > 0:
            if is_pcs:
                if day not in wcache:
                    wcache[day] = _weight_on(cur, item, day, settings)
                g = g * wcache[day] if wcache[day] else 0.0
            loss += g
    lines = []
    for b in sorted(by_tag.values(), key=lambda x: -x['kg']):
        b['kg'] = round(b['kg'], 3)
        b['fmd_cost'] = round(b['kg'] * b['fmd_per_kg'], 2)
        b['kind'] = 'tag'
        lines.append(b)
    no_rate_kg = sum(untagged.values())
    extra_kg = loss + no_rate_kg
    extra_cost = round(extra_kg * avg, 2) if avg is not None else 0.0
    if loss > 0:
        lines.append({'kind': 'check_stock', 'tag': None, 'po_number': None, 'kg': round(loss, 3), 'by_source': {'Check stock loss': round(loss, 3)},
                      'fmd_per_kg': round(avg, 4) if avg is not None else None,
                      'fmd_cost': round(loss * avg, 2) if avg is not None else 0.0})
    if no_rate_kg > 0:
        lines.append({'kind': 'no_tag', 'tag': None, 'po_number': None, 'kg': round(no_rate_kg, 3),
                      'by_source': {k: round(v, 3) for k, v in untagged.items()},
                      'fmd_per_kg': round(avg, 4) if avg is not None else None,
                      'fmd_cost': round(no_rate_kg * avg, 2) if avg is not None else 0.0})
    total_kg = tagged_kg + extra_kg
    total = round(tagged_cost + extra_cost, 2)
    out_by_source = {}
    for label, _t, kg, _d in outs:
        out_by_source[label] = round(out_by_source.get(label, 0.0) + kg, 3)
    if loss > 0:
        out_by_source['Check stock loss'] = round(loss, 3)
    return {'cost': total, 'kg': round(total_kg, 3), 'avg_per_kg': round(avg, 4) if avg is not None else None,
            'lines': lines, 'out_by_source': out_by_source, 'no_rate_kg': round(no_rate_kg, 3), 'check_stock_loss_kg': round(loss, 3)}


def _gpm_packaging_costs(cur):
    cur.execute('SELECT item_key, item_name, cost, unit, updated_at FROM gpm_packaging_costs')
    return {k: {'item': n, 'cost': c, 'unit': u, 'updated_at': t} for k, n, c, u, t in cur.fetchall()}


def _sales_qty_item_unit(cur, item, keys, start, end, is_pcs, settings):
    """Quantity dispatched in Sales entries of the period, in the item's unit (kg, or pcs)."""
    ph = ','.join('?' * len(keys))
    cur.execute(f'SELECT quantity, unit, pcs, date FROM sales WHERE norm_item(item) IN ({ph}) AND date BETWEEN ? AND ?',
                (*keys, start, end))
    total = 0.0
    wcache = {}
    for q, u, p, d in cur.fetchall():
        if d not in wcache:
            wcache[d] = _weight_on(cur, item, d, settings)
        total += _to_item_unit(q, u, p, is_pcs, wcache[d])
    return round(total, 3)


def _gpm_stock_items(cur, start, end):
    canon, aliases = _load_item_catalog(cur)
    settings = _item_settings_map(cur)
    cur.execute('SELECT DISTINCT item FROM stock_updates WHERE date BETWEEN ? AND ?', (start, end))
    items = sorted({n for (raw,) in cur.fetchall() for n in [_resolve_item(raw, canon, aliases)] if n}, key=str.lower)
    return [i for i in items if not settings.get(_norm_item(i), {}).get('is_packaging')]


@app.route('/gpm/packaging_costs', methods=['GET', 'POST'])
def gpm_packaging_costs():
    """GET ?start=&end= -> items of the GPM with the packaging cost per kg / piece saved for each (blank = not yet).
    POST {"rows": [{"item", "cost"}]} -> saved for the item and used again until changed."""
    conn = _report_conn()
    try:
        cur = conn.cursor()
        if request.method == 'POST':
            rows = (request.get_json(silent=True) or {}).get('rows') or []
            now = _ist_now().isoformat(timespec='seconds')
            canon, aliases = _load_item_catalog(cur)
            n = 0
            for r in rows:
                item = _resolve_item(r.get('item'), canon, aliases) or str(r.get('item') or '').strip()
                if not item or r.get('cost') in (None, ''):
                    continue
                c = _num(r.get('cost'))
                if c < 0:
                    continue
                unit = 'pcs' if _is_pcs_item(item) else 'kg'
                cur.execute('INSERT OR REPLACE INTO gpm_packaging_costs (item_key, item_name, cost, unit, updated_at) '
                            'VALUES (?,?,?,?,?)', (_norm_item(item), item, c, unit, now))
                n += 1
            conn.commit()
            return jsonify({'success': True, 'saved': n})
        start, end, err = _gpm_dates_from_request()
        if err:
            return err
        saved = _gpm_packaging_costs(cur)
        out = []
        for item in _gpm_stock_items(cur, start, end):
            s = saved.get(_norm_item(item))
            out.append({'item': item, 'unit': 'pcs' if _is_pcs_item(item) else 'kg',
                        'cost': s['cost'] if s else None, 'updated_at': s['updated_at'] if s else None})
        return jsonify({'success': True, 'items': out})
    finally:
        conn.close()


@app.route('/gpm/precheck', methods=['GET'])
def gpm_precheck():
    """Questions to answer before the GPM report (?start=&end=). Empty list = ready."""
    start, end, err = _gpm_dates_from_request()
    if err:
        return err
    _process_report_queue_safe()
    qs = _gpm_questions(start, end)
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(DISTINCT control_date) FROM (SELECT control_date FROM gpm_report_invoices WHERE report_type = 'purchase' "
                    "AND control_date BETWEEN ? AND ? UNION SELECT control_date FROM gpm_report_lines WHERE report_type = 'purchase' "
                    "AND control_date BETWEEN ? AND ?)", (start, end, start, end))
        pr_days = cur.fetchone()[0] or 0
        cur.execute("SELECT COUNT(DISTINCT control_date) FROM (SELECT control_date FROM gpm_report_invoices WHERE report_type = 'sales' "
                    "AND control_date BETWEEN ? AND ? UNION SELECT control_date FROM gpm_report_lines WHERE report_type = 'sales' "
                    "AND control_date BETWEEN ? AND ?)", (start, end, start, end))
        sr_days = cur.fetchone()[0] or 0
        exp_days = _expense_summary(cur, start, end)['days']
    finally:
        conn.close()
    return jsonify({'success': True, 'start': start, 'end': end, 'count': len(qs), 'questions': qs,
                    'purchase_report_days': pr_days, 'sales_report_days': sr_days, 'expense_days': exp_days,
                    'days': len(_date_range(start, end))})


@app.route('/gpm/precheck/answers', methods=['POST'])
def gpm_precheck_answers():
    """JSON: {"answers": [
         {"type": "avg_weight", "item": "Papaya", "date": "2026-10-10", "value": 1.2},
         {"type": "kg_per_unit", "item": "Royal delicious", "unit": "box", "value": 18},
         {"type": "price_choice", "item": "Garlic", "date": "2026-09-29", "mode": "next"},
         {"type": "price_choice" | "price_missing", "item": "...", "date": "...", "mode": "manual",
          "value": 150, "unit": "kg"} ]}
    Weights are saved as that day's average weight per piece; kg per unit and rates
    are saved for the item and reused."""
    answers = (request.get_json(silent=True) or {}).get('answers') or []
    now = datetime.now().isoformat(timespec='seconds')
    saved = 0
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        for a in answers:
            item = _resolve_item(a.get('item'), canon, aliases) or (a.get('item') or '').strip()
            if not item:
                continue
            k = _norm_item(item)
            t = a.get('type')
            v = _num(a.get('value'))
            d = _to_iso_date(a.get('date'))
            if t == 'avg_weight' and d and 0 < v <= 50:
                cur.execute('INSERT OR REPLACE INTO item_daily_weights (item_key, item_name, date, avg_piece_weight_kg, entered_at) '
                            'VALUES (?, ?, ?, ?, ?)', (k, item, d, v, now))
                _queue_item_reports(cur, item, d)
                saved += 1
            elif t == 'kg_per_unit' and v > 0 and a.get('unit'):
                cur.execute('INSERT OR REPLACE INTO item_unit_weights (item_key, item_name, unit, kg_per_unit, updated_at) '
                            'VALUES (?, ?, ?, ?, ?)', (k, item, _norm_unit(a['unit']), v, now))
                saved += 1
            elif t in ('price_choice', 'price_missing') and d:
                mode = a.get('mode') or ('manual' if v > 0 else None)
                if mode == 'next':
                    cur.execute('INSERT OR REPLACE INTO gpm_price_choices (item_key, item_name, date, mode, rate, unit, updated_at) '
                                'VALUES (?, ?, ?, ?, NULL, NULL, ?)', (k, item, d, 'next', now))
                    saved += 1
                elif mode == 'manual' and v > 0:
                    cur.execute('INSERT OR REPLACE INTO gpm_price_choices (item_key, item_name, date, mode, rate, unit, updated_at) '
                                'VALUES (?, ?, ?, ?, ?, ?, ?)', (k, item, d, 'manual', v, _norm_unit(a.get('unit') or 'kg'), now))
                    saved += 1
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'saved': saved})


@app.route('/gpm/analyze', methods=['GET'])
def gpm_analyze():
    """?start=yyyy-MM-dd&end=yyyy-MM-dd (CTRL dates, same date allowed)"""
    start, end, err = _gpm_dates_from_request()
    if err:
        return err
    _process_report_queue_safe()
    src = request.args.get('purchase_source') or 'app'
    return jsonify({'success': True, **_gpm_compute(start, end, src if src in ('app', 'report', 'auto') else 'app',
                                                     request.args.get('mode') or 'standard')})


def _gpm_xlsx(start, end, purchase_source='app', mode='standard'):
    """Excel bytes and file name (also used by the daily e-mail)."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
    except ImportError:
        raise RuntimeError('The server needs the openpyxl package: pip install openpyxl')
    import io as _io
    _process_report_queue_safe()
    r = _gpm_compute(start, end, purchase_source, mode)
    o = r['overall']
    wb = Workbook()
    bold = Font(bold=True)
    head_fill = PatternFill('solid', fgColor='DDE3F0')

    def sheet(title, headers, rows, first=False):
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        ws.append(headers)
        for c in ws[1]:
            c.font, c.fill = bold, head_fill
        for row in rows:
            ws.append(row)
        for col in ws.columns:
            width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 60)
        ws.freeze_panes = 'A2'
        return ws

    title = f"GPM {start}" + ('' if start == end else f" to {end}")
    summary = [
        ['Period (CTRL dates)', f'{start} to {end}'],
        ['Calculation', 'OVERALL - all sales & purchases of the period (reports), stock values from the app'
                        if r.get('mode') == 'overall' else 'Item-wise (items in stock) + overall'],
        ['LMD / FMD from', 'Uploaded expense sheet' if o.get('logistics_source') == 'expense_sheet' else 'App LMD / FMD entries'],
        ['Purchases from', 'Uploaded Purchase Report' if o.get('purchase_source') == 'report' else 'App purchase + packaging entries (inventory)'],
        ['Pricing', 'WORST CASE - some purchase entries have no accepted quantity' if r['is_worst_case'] else 'Actual'],
        ['Worst-case entries', r['worst_case_entries']],
        ['Worst-case amount', r['worst_case_amount']],
        [],
        ['Sales (Sales Report, ' + o['sales_source'] + ')', o['sales_total']],
        ['Purchases' + (' (Purchase Report)' if o.get('purchase_source') == 'report' else ' (app, fruits & vegetables)'), o['purchase_total']],
        ['Opening stock value', o['opening_stock_value']],
        ['Closing stock value', o['closing_stock_value']],
        ['Packaging', o['packaging_total']],
        ['LMD', o['lmd_total']],
        ['FMD', o['fmd_total']],
        ['LMD + FMD not split (expense sheet)', o.get('lmd_fmd_not_split') or None],
        ['Purchase Report total (uploaded)', o['purchase_report_total']],
        ['App purchases (inventory)', o.get('purchase_total_app')],
        ['App packaging (inventory)', o.get('packaging_total_app')],
        [],
        ['Gross profit', 'Amount', 'GP % of sales'],
    ]
    labels = {'excluding_packaging_and_lmd_fmd': 'Excluding packaging and LMD/FMD',
              'including_packaging': 'Including packaging',
              'including_lmd_fmd': 'Including LMD/FMD',
              'including_packaging_and_lmd_fmd': 'Including packaging and LMD/FMD'}
    for k, lbl in labels.items():
        summary.append([lbl, o['gross_profit'][k], o['gp_percent'][k]])
    ec = o.get('expense_check')
    if ec:
        summary += [[], ['Expense sheet vs app LMD / FMD', 'Expense sheet (total amount)', 'App'],
                    ['LMD', ec['sheet_lmd'], ec['app_lmd']], ['FMD', ec['sheet_fmd'], ec['app_fmd']],
                    ['LMD + FMD not split', ec['sheet_not_split'], None],
                    ['Total', ec['sheet_lmd_fmd_total'], ec['app_total']],
                    ['Difference (sheet - app)', ec['difference'], None],
                    ['Paid', ec.get('sheet_paid'), ec['app_paid']],
                    ['Difference in paid (sheet - app)', ec['difference_vs_app_paid'], None],
                    ['Other expenses in sheet (not LMD/FMD)', ec['sheet_other'], None]]
    ws = sheet('Summary', [title, ''], summary, first=True)
    ws['A1'].font = Font(bold=True, size=13)
    sheet('Item-wise GPM',
          ['Item', 'Unit', 'Opening stock', 'Vendor returns', 'Opening (adjusted)',
           'Weighted avg purchase rate', 'Rate per', 'Rate basis', 'B grade rate / kg', 'B rate from',
           'Opening A+ungraded', 'Opening B+C', 'Opening dump (0)', 'Opening value',
           'Closing stock', 'Closing A+ungraded', 'Closing B+C', 'Closing dump (0)', 'Closing value',
           'Purchases (used)', 'Purchases - app', 'Purchases - Purchase Report',
           'Worst-case purchases', 'Sales', 'Gross profit', 'GP %',
           'Kg out (FMD)', 'FMD per kg (avg)', 'FMD cost', 'GP after FMD', 'GP % after FMD',
           'Packaging cost per kg / pc', 'Qty in Sales entries', 'Packaging cost', 'GP after FMD + packaging', 'GP % after FMD + packaging'],
          [[i['item'], i['stock_unit'], i['opening_stock'], i['vendor_returns'], i['opening_stock_adjusted'],
            i.get('wap_rate') if i.get('wap_rate') is not None else i['opening_rate'],
            i.get('wap_unit') or i['opening_rate_unit'], i.get('wap_basis') or 'last PO rate',
            i.get('b_rate_per_kg'), i.get('b_rate_source'),
            (i.get('opening_by_grade') or {}).get('a_ungraded'), (i.get('opening_by_grade') or {}).get('b_c'),
            (i.get('opening_by_grade') or {}).get('dump'), i['opening_value'],
            i['closing_stock'], (i.get('closing_by_grade') or {}).get('a_ungraded'), (i.get('closing_by_grade') or {}).get('b_c'),
            (i.get('closing_by_grade') or {}).get('dump'), i['closing_value'],
            i['purchase_amount'], i.get('purchase_amount_app'), i.get('purchase_amount_report'),
            i['worst_case_amount'], i['sales_amount'], i['gross_profit'], i['gp_percent'],
            i.get('fmd_kg'), i.get('fmd_per_kg'), i.get('fmd_cost'), i.get('gp_after_fmd'), i.get('gp_after_fmd_percent'),
            i.get('packaging_cost_per_unit'), i.get('sold_qty'), i.get('packaging_cost'), i.get('gp_after_fmd_packaging'),
            i.get('gp_after_fmd_packaging_percent')] for i in r['items']])
    kind_name = {'tag': 'Tag', 'check_stock': 'Check stock loss (avg rate)', 'no_tag': 'Without tag (avg rate)'}
    fmd_rows = [[i['item'], kind_name.get(l.get('kind'), ''), l.get('tag'), l.get('po_number'), l['kg'],
                 ', '.join(f'{k} {v:g}' for k, v in (l.get('by_source') or {}).items()), l.get('po_fmd_total'), l.get('po_kg'),
                 l.get('fmd_per_kg'), l.get('fmd_cost')] for i in r['items'] for l in (i.get('fmd_lines') or [])]
    if fmd_rows:
        sheet('FMD per kg', ['Item', 'Line', 'Item tag', 'PO', 'Kg out', 'Kg out by entry', 'FMD of the PO', 'Kg of the PO',
                             'FMD per kg', 'FMD cost'], fmd_rows)
    if r.get('purchase_products'):
        sheet('Purchases by product', ['Product ID', 'Product name', 'Matched item', 'Amount'],
              [[p['product_id'], p['product_name'], p['item'] or ('(not tracked)' if p['mapped'] else 'NOT MATCHED'), p['amount']]
               for p in r['purchase_products']])
    rec_head = ['CTRL date', 'Item', 'Vendor', 'PO', 'Received', 'Unit', 'Accepted', 'Low grade', 'PO rate', 'PO unit',
                'Qty costed', 'Basis', 'Amount', 'Issues']
    rec_row = lambda e: [e['ctrl_date'], e['item_as_entered'], e['vendor'], e['po_number'], e['qty_received'], e['unit_received'],
                         e['qty_accepted'], e['low_grade_qty'], e['rate'], e['po_unit'], e['qty_costed'],
                         'WORST CASE' if e['basis'] == 'worst_case' else 'actual', e['amount'], ', '.join(e['issues'])]
    sheet('Purchases', rec_head, [rec_row(e) for e in r['purchases']])
    sheet('Packaging', rec_head, [rec_row(e) for e in r['packaging']])
    sheet('Sales by product', ['Product ID', 'Product name', 'Matched item', 'Amount'],
          [[p['product_id'], p['product_name'], p['item'] or ('(not tracked)' if p['mapped'] else 'NOT MATCHED'), p['amount']]
           for p in r['sales_products']])
    status_txt = {'unpaid': 'UNPAID', 'balance_due': 'BALANCE DUE', 'extra_paid': 'EXTRA PAID', 'paid': 'Paid',
                  'paid_no_entry': 'PAID - NO ENTRY IN APP', 'paid_entries_other_dates': 'Paid - entries on other dates'}
    sheet('PO payments', ['PO', 'Vendor', 'Items', 'App amount', 'App basis', 'Paid (Purchase Report)', 'Difference', 'Status', 'Paid on'],
          [[p['po_number'], p['vendor'], ', '.join(p['items']), p['app_amount'], p['app_basis'], p['paid_amount'],
            p['difference'], status_txt.get(p['status'], p['status']), ', '.join(p['paid_on'])] for p in r['po_payments']])
    sheet('LMD-FMD', ['Type', 'Entries', 'Amount'],
          [['LMD', r['logistics']['lmd_data']['entries'], r['logistics']['lmd_data']['amount']],
           ['FMD', r['logistics']['fmd_data']['entries'], r['logistics']['fmd_data']['amount']]])
    if ec:
        kind_txt = {'lmd': 'LMD', 'fmd': 'FMD', 'logistics': 'LMD + FMD (not split)', 'other': 'Not LMD / FMD'}
        sheet('Expense sheet', ['Category', 'Counted as', 'Rows', 'Total amount', 'Paid', 'LMD by party name', 'FMD by party name'],
              [[c['category'], kind_txt.get(c['kind'], c['kind']), c['rows'], c.get('amount'), c['paid'],
                c.get('lmd_by_party') or None, c.get('fmd_by_party') or None] for c in ec['categories']])
    fl = sheet('Flags', ['Severity', 'Issue', 'Count', 'Amount', 'Details'],
               [[f['severity'].upper(), f['message'], f['count'], f['amount'] or None, '; '.join(f['details'][:50])] for f in r['flags']])
    for row in fl.iter_rows(min_row=2):
        row[4].alignment = Alignment(wrap_text=True, vertical='top')
    buf = _io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = (f"GPM_{start}" + ('' if start == end else f"_to_{end}")
            + ('_OVERALL' if r.get('mode') == 'overall' else '')
            + ('_PURCHASE_REPORT' if o.get('purchase_source') == 'report' else '')
            + ('_WORST_CASE' if r['is_worst_case'] else '') + '.xlsx')
    return buf.getvalue(), name


@app.route('/gpm/export', methods=['GET'])
def gpm_export():
    """Same as /gpm/analyze but returns an Excel workbook."""
    start, end, err = _gpm_dates_from_request()
    if err:
        return err
    src = request.args.get('purchase_source') or 'app'
    try:
        data, name = _gpm_xlsx(start, end, src if src in ('app', 'report', 'auto') else 'app',
                               request.args.get('mode') or 'standard')
    except RuntimeError as e:
        return jsonify({'success': False, 'message': str(e)}), 500
    import io as _io
    from flask import send_file
    return send_file(_io.BytesIO(data), as_attachment=True, download_name=name,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


_setup_gpm_tables()




# =====================================================================
# DAILY CHECKS (ALERTS) AND STOCK FORECAST
# ---------------------------------------------------------------------
# Times are India time (IST). "Control date" = a past day; the checks
# look at the last 10 control dates (yesterday and the 9 days before).
#   Stock     - today's stock entered before 12 noon; days without stock
#   Purchase  - POs expected on a control date with no purchase entry;
#               purchase entries without accepted quantity
#   Logistics - SOs dispatched without an LMD entry / with 2+ LMD entries;
#               POs received without an FMD entry / with 2+ FMD entries
#   Sales     - SO items missing in sales or with no weight
#   Quality   - after 9 AM: mandi resale, dump sale or rejection received
#               above 20 kg for an item on the previous control date;
#               after 12 noon: B grade in today's stock (closing stock of the
#               previous control date) above 30 kg
#   Forecast  - items that need ordering to keep 3 days of stock (sales kg)
# =====================================================================
ALERT_DAYS = 10
QUALITY_LIMIT_KG = 20.0
B_GRADE_LIMIT_KG = 30.0
FORECAST_WINDOW_DAYS = 7
FORECAST_COVER_DAYS = 3
FORECAST_STOCK_LOOKBACK_DAYS = 10


def _ist_now():
    """Current India time (naive datetime). ?now=YYYY-MM-DDTHH:MM can override it for testing."""
    from flask import has_request_context
    override = request.args.get('now') if has_request_context() else None
    if override:
        try:
            return datetime.strptime(override[:16], '%Y-%m-%dT%H:%M')
        except ValueError:
            pass
    return datetime.utcnow() + timedelta(hours=5, minutes=30)


def _so_key(value):
    """'so-10083' / 'SO 10083' / 10083.0 -> '10083'"""
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    s = str(value).strip().upper()
    s = _re.sub(r'^S\.?\s*O\.?(?![A-Z])\s*(NO\.?|NUMBER|#)?[\s#:\-]*', '', s)
    return s.strip()


def _split_refs(value):
    """FMD po_number may hold several POs: '11394, 11394' -> {'11394'}"""
    return {k for k in (_po_key(p) for p in _re.split(r'[,;/&\s]+', str(value or ''))) if k}


def _kg_with_pcs(qty, unit, settings, item):
    """kg of an entry; piece entries use the item's average piece weight when set."""
    if _is_pcs_unit(unit):
        w = settings.get(_norm_item(item), {}).get('avg_piece_weight_kg')
        return _num(qty) * w if w else 0.0
    return _qty_to_kg(qty, unit)


ALERT_SECTIONS = ['Stock', 'Purchase', 'Sales', 'B grade', 'Mandi', 'Dump', 'Rejection received',
                  'LMD/FMD', 'Verification', 'Forecast']


def _value_of_kg(cur, item, aliases, settings, kg, on_date):
    """Rupee value of `kg` of an item at the rate of the latest PO received
    up to on_date. Returns (value or None, rate text)."""
    if kg <= 0:
        return 0.0, ''
    keys = sorted(_keys_for_item(item, aliases))
    price = _latest_po_price(cur, item, keys, on_date)
    if not price:
        return None, 'no PO rate'
    fam, f = _unit_family(price['unit'])
    if fam == 'weight':
        return kg / f * price['rate'], f"@ ₹{price['rate']:g}/{price['unit']} (PO {price['po_number']})"
    kpu = _kg_per_unit(cur, item, price['unit'])
    if kpu:
        return kg / kpu * price['rate'], f"@ ₹{price['rate']:g}/{price['unit']} (PO {price['po_number']}, {kpu:g} kg/{price['unit']})"
    w = _weight_on(cur, item, on_date, settings)
    if (fam, f) == ('count', 'pcs') and w:
        return kg / w * price['rate'], f"@ ₹{price['rate']:g}/{price['unit']} (PO {price['po_number']}, {w:g} kg/pc)"
    return None, f"PO priced per {price['unit']}"


def _split_so_refs(value):
    """LMD po_number may hold several SOs: '9775, 9776' -> {'9775', '9776'}"""
    return {k for k in (_so_key(p) for p in _re.split(r'[,;/&]+', str(value or ''))) if k}


def _pending_or_approved_refs(cur, table):
    """refs (SO / PO keys) whose duplicate entries were approved or are waiting for the head"""
    try:
        cur.execute('SELECT ref, status FROM entry_verifications WHERE table_name = ? AND status IN (?, ?)',
                    (table, 'pending', 'approved'))
    except sqlite3.OperationalError:
        return set()
    return {r for r, _ in cur.fetchall()}


def _compute_alerts(now, days=ALERT_DAYS, start=None, end=None):
    """Default: the last `days` control dates before today plus today's checks.
    With start/end (control dates, YYYY-MM-DD): every check for that range;
    today's checks only when the range reaches today."""
    real_today = now.strftime('%Y-%m-%d')
    custom = bool(start and end)
    if custom:
        end = min(end, real_today)
        start = min(start, end)
        ctrl_dates, d = [], start
        while d <= end:
            ctrl_dates.append(d)
            d = _shift_date(d, 1)
        # "today" = the last day looked at; "yesterday" = last complete control date
        today = end
        yesterday = _shift_date(end, -1) if end == real_today else end
    else:
        today = real_today
        yesterday = _shift_date(today, -1)
        ctrl_dates = [_shift_date(today, -i) for i in range(days, 0, -1)]
    includes_today = today == real_today
    first = ctrl_dates[0]
    # days checked for mandi / dump / rejection / B grade (complete control dates)
    quality_days = [d for d in ctrl_dates if d <= yesterday] if custom else [yesterday]
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        settings = _item_settings_map(cur)
        resolve = lambda n: _resolve_item(n, canon, aliases) or (str(n).strip() if n else '')
        alerts = {}

        def add(code, severity, category, title, control_date=None, detail=None, amount=None):
            key = (code, control_date)
            a = alerts.setdefault(key, {'code': code, 'severity': severity, 'category': category, 'title': title,
                                        'control_date': control_date, 'count': 0, 'amount': 0.0, 'details': [],
                                        '_amounts': []})
            a['count'] += 1
            if amount:
                a['amount'] = round(a['amount'] + amount, 2)
            if detail and len(a['details']) < 300:
                a['details'].append(detail)
                a['_amounts'].append(amount or 0.0)

        # ---------------- Stock ----------------
        cur.execute('SELECT item, date FROM stock_updates WHERE date BETWEEN ? AND ?', (_shift_date(first, -1), today))
        stock_by_day = {}
        for item, d in cur.fetchall():
            stock_by_day.setdefault(d, set()).add(resolve(item))
        if includes_today:
            if today not in stock_by_day:
                if now.hour >= 12:
                    add('stock_not_entered', 'error', 'Stock', "Today's stock not entered (due before 12 noon)", today)
                else:
                    add('stock_due', 'info', 'Stock', "Today's stock is due before 12 noon", today)
            elif now.hour >= 12:
                missing = sorted(stock_by_day.get(yesterday, set()) - stock_by_day[today], key=str.lower)
                for m in missing:
                    add('stock_items_missing', 'warning', 'Stock', "Items in yesterday's stock but not in today's stock", today, m)
        for d in ctrl_dates:
            if d not in stock_by_day and d != real_today:
                add('stock_missing_day', 'warning', 'Stock', 'No stock update entered', d)
        if custom:
            # items in one day's stock but missing the next day, for every day of the range
            for d in ctrl_dates:
                prev = _shift_date(d, -1)
                if d == real_today or d not in stock_by_day or prev not in stock_by_day:
                    continue
                for m in sorted(stock_by_day[prev] - stock_by_day[d], key=str.lower):
                    add('stock_items_missing', 'warning', 'Stock', "Items in the previous day's stock but not in this day's stock", d, m)

        # daily average weight per piece (papaya / pineapple)
        # the daily question is for items counted in pieces; items with mixed
        # entries get the date-wise 'report_needs_weight' alert below
        need = _piece_weight_items(cur, canon, settings, today, include_mixed=False) if includes_today else []
        done = set()
        try:
            cur.execute('SELECT item_key FROM item_daily_weights WHERE date = ? AND avg_piece_weight_kg > 0', (today,))
            done = {r[0] for r in cur.fetchall()}
        except sqlite3.OperationalError:
            pass
        for name in need:
            if _norm_item(name) not in done:
                add('piece_weight_missing', 'warning', 'Stock', "Enter today's average weight per piece", today, name)
        # reports of items with entries in pieces AND kg that had no weight to add them up
        try:
            cur.execute('SELECT item, date FROM admin_report WHERE needs_weight = 1 AND date BETWEEN ? AND ? ORDER BY date',
                        (first, today))
            for raw, d in cur.fetchall():
                add('report_needs_weight', 'warning', 'Stock',
                    'Entries in pieces and in kg - enter the average weight per piece for this date', d, resolve(raw))
        except sqlite3.OperationalError:
            pass
        for k, sset in settings.items():
            if sset.get('needs_unit') and sset.get('stock_in_pcs') is None and k in canon:
                add('item_unit_missing', 'warning', 'Stock', 'New item: choose whether its stock is counted in kg or pieces (Item Settings)',
                    real_today, canon[k])

        # ---------------- Purchase ----------------
        received = set()
        for table in ('purchases', 'packaging_materials'):
            cur.execute(f'SELECT po_number, item FROM {table}')
            for po, item in cur.fetchall():
                received.add((_po_key(po), _norm_item(resolve(item))))
        cur.execute('SELECT po_number, item_name, vendor_name, expected_date, qty_ordered, unit FROM generated_pos '
                    'WHERE expected_date BETWEEN ? AND ?', (first, yesterday))
        for po, item, vendor, exp, qty, unit in cur.fetchall():
            if (_po_key(po), _norm_item(resolve(item))) not in received:
                add('po_not_received', 'warning', 'Purchase', 'PO expected but no purchase entry made', exp,
                    f'PO {po} · {item} · {vendor or ""} · {_num(qty):g} {unit or ""}')
        for table, label in (('purchases', 'Purchase entry'), ('packaging_materials', 'Packaging entry')):
            low = ", low_grade_qty" if table == 'purchases' else ", 0"
            cur.execute(f"SELECT po_number, item, vendor, COALESCE(NULLIF(ctrl_date, ''), date), qty_accept{low} FROM {table} "
                        f"WHERE COALESCE(NULLIF(ctrl_date, ''), date) BETWEEN ? AND ?", (first, today))
            for po, item, vendor, d, acc, lowq in cur.fetchall():
                if _num(acc) <= 0 and _num(lowq) <= 0:
                    add('accepted_pending', 'warning', 'Purchase', f'{label}: accepted quantity not entered', d,
                        f'PO {po} · {item} · {vendor or ""}')
        try:
            cur.execute('SELECT table_name, ctrl_date, po_number, item, vendor, old_rate, new_rate, po_rate, changed_at, '
                        'changed_from FROM rate_change_log WHERE ctrl_date BETWEEN ? AND ? ORDER BY id', (first, today))
            for tname, d, po, item, vendor, old, new, po_rate, at, src in cur.fetchall():
                add('purchase_rate_changed', 'info', 'Purchase', 'Rate changed on a purchase / packaging entry', d,
                    f"{'Packaging' if tname == 'packaging_materials' else 'Purchase'} · PO {po} · {item} · {vendor or ''}: "
                    f"rate {_num(old):g} -> {_num(new):g} (PO rate {_num(po_rate):g}) · changed {at} from {src}")
        except sqlite3.OperationalError:
            pass

        # ---------------- LMD (one entry may carry several SOs: "9775, 9776") ----------------
        lmd_ok_refs = _pending_or_approved_refs(cur, 'lmd_data')
        cur.execute("SELECT po_number, client_name, COALESCE(NULLIF(ctrl_date, ''), date) FROM lmd_data "
                    "WHERE COALESCE(NULLIF(ctrl_date, ''), date) BETWEEN ? AND ?", (_shift_date(first, -3), today))
        lmd_by_so, lmd_client_day = {}, set()
        for so, clients, d in cur.fetchall():
            for k in _split_so_refs(so):
                lmd_by_so[k] = lmd_by_so.get(k, 0) + 1
            for client in _re.split(r',', str(clients or '')):
                lmd_client_day.add((_norm_item(client), d))
        cur.execute('SELECT id, client_name, so_number, date_of_dispatch FROM generated_sos WHERE date_of_dispatch BETWEEN ? AND ?',
                    (first, yesterday))
        sos = cur.fetchall()
        for so_id, client, so_no, d in sos:
            k = _so_key(so_no)
            n = lmd_by_so.get(k, 0)
            if n == 0:
                if (_norm_item(client), d) in lmd_client_day:
                    add('lmd_without_so', 'info', 'LMD/FMD', 'LMD entered for the client but without the SO number', d,
                        f'SO {so_no} · {client}')
                else:
                    add('lmd_missing', 'error', 'LMD/FMD', 'SO dispatched but no LMD entry', d, f'SO {so_no} · {client}')
            elif n > 1 and k not in lmd_ok_refs:
                add('lmd_duplicate', 'warning', 'LMD/FMD', 'More than one LMD entry for the same SO', d,
                    f'SO {so_no} · {client} · {n} entries')

        # ---------------- FMD ----------------
        fmd_ok_refs = _pending_or_approved_refs(cur, 'fmd_data')
        cur.execute('SELECT po_number FROM fmd_data')
        fmd_count = {}
        for (refs,) in cur.fetchall():
            for k in _split_refs(refs):
                fmd_count[k] = fmd_count.get(k, 0) + 1
        po_days = {}
        for table in ('purchases', 'packaging_materials'):
            cur.execute(f"SELECT po_number, vendor, COALESCE(NULLIF(ctrl_date, ''), date) FROM {table} "
                        f"WHERE COALESCE(NULLIF(ctrl_date, ''), date) BETWEEN ? AND ?", (first, yesterday))
            for po, vendor, d in cur.fetchall():
                k = _po_key(po)
                if k:
                    po_days.setdefault(k, (po, vendor, d))
        for k, (po, vendor, d) in po_days.items():
            n = fmd_count.get(k, 0)
            if n == 0:
                add('fmd_missing', 'warning', 'LMD/FMD', 'Purchase received but no FMD entry for the PO', d, f'PO {po} · {vendor or ""}')
            elif n > 1 and k not in fmd_ok_refs:
                add('fmd_duplicate', 'warning', 'LMD/FMD', 'PO appears in more than one FMD entry', d, f'PO {po} · {n} entries')

        # ---------------- Verification (2nd LMD/FMD entry waiting for the head) ----------------
        try:
            cur.execute("SELECT table_name, ref, entry_id, created_at FROM entry_verifications WHERE status = 'pending' ORDER BY id")
            for table, ref, eid, created in cur.fetchall():
                label = 'LMD' if table == 'lmd_data' else 'FMD'
                add('verification_pending', 'error', 'Verification', 'Second LMD/FMD entry waiting for head approval',
                    (created or today)[:10], f"{label} entry #{eid} · {'SO' if label == 'LMD' else 'PO'} {ref}")
        except sqlite3.OperationalError:
            pass

        # ---------------- Sales vs SO ----------------
        if sos:
            so_ids = [s[0] for s in sos]
            cur.execute(f"SELECT so_id, item_name, quantity_kg, quantity_pcs FROM so_items WHERE so_id IN ({','.join('?' * len(so_ids))})", so_ids)
            so_items = {}
            for so_id, item, kg, pcs in cur.fetchall():
                if _num(kg) > 0 or _num(pcs) > 0:
                    so_items.setdefault(so_id, []).append((item, kg, pcs))
            cur.execute('SELECT po_number, item, quantity, pcs FROM sales WHERE date BETWEEN ? AND ?',
                        (_shift_date(first, -3), today))
            sold = {}  # (SO, item) -> total weight entered in sales
            for so, item, q, pcs in cur.fetchall():
                key = (_so_key(so), _norm_item(resolve(item)))
                sold[key] = sold.get(key, 0.0) + _num(q)
            for so_id, client, so_no, d in sos:
                for item, kg, pcs in so_items.get(so_id, []):
                    key = (_so_key(so_no), _norm_item(resolve(item)))
                    if key not in sold:
                        add('so_item_not_in_sales', 'error', 'Sales', 'SO item not entered in sales', d,
                            f'SO {so_no} · {client} · {item} ({_num(kg):g} kg{f", {_num(pcs):g} pcs" if _num(pcs) else ""})')
                    elif sold[key] <= 0:
                        add('sales_weight_missing', 'error', 'Sales', 'Sales entry without weight / quantity', d,
                            f'SO {so_no} · {client} · {item}')

        # ---------------- Mandi / Dump / Rejection (each complete control date; the latest one after 9 AM) ----------------
        for qd in quality_days:
            if qd == _shift_date(real_today, -1) and now.hour < 9:
                continue
            settings_q = _settings_on(cur, qd, settings)
            for table, date_col, section in (('mandi_resales', 'date', 'Mandi'), ('dump_sales', 'date', 'Dump'),
                                             ('rejection_received', 'ctrl_date', 'Rejection received')):
                cur.execute(f'SELECT item, quantity, unit FROM {table} WHERE {date_col} = ?', (qd,))
                found = cur.fetchall()
                per_item = {}
                for item, q, u in found:
                    name = resolve(item)
                    per_item[name] = per_item.get(name, 0.0) + _kg_with_pcs(q, u, settings_q, name)
                for name, kg in sorted(per_item.items()):
                    if kg > QUALITY_LIMIT_KG:
                        value, how = _value_of_kg(cur, name, aliases, settings, kg, qd)
                        txt = f'{name}: {round(kg, 2)} kg' + (f' ≈ ₹{value:,.0f} {how}' if value is not None else f' ({how})')
                        add('quality_' + table, 'warning', section, f'{section} above {QUALITY_LIMIT_KG:g} kg - cost of this material',
                            qd, txt, value)

        # ---------------- Rejection received vs Sales Report (control dates with the Sales Report uploaded) ----------------
        _rejection_vs_sales_report(cur, quality_days, resolve, add)

        # ---------------- B grade (stock entered the next day = closing of the control date; today's after 12 noon) ----------------
        for qd in quality_days:
            stock_day = _shift_date(qd, 1)
            if stock_day > real_today or (stock_day == real_today and now.hour < 12):
                continue
            cur.execute('SELECT item, b_grade_qty, b_grade_unit, pcs_b_grade FROM stock_updates WHERE date = ?', (stock_day,))
            per_item = {}
            for item, q, u, p in cur.fetchall():
                name = resolve(item)
                kg = _qty_to_kg(q, u)
                if kg <= 0 and _num(p) > 0:
                    w = _weight_on(cur, name, stock_day, settings)
                    kg = _num(p) * w if w else 0.0
                per_item[name] = per_item.get(name, 0.0) + kg
            for name, kg in sorted(per_item.items()):
                if kg > B_GRADE_LIMIT_KG:
                    value, how = _value_of_kg(cur, name, aliases, settings, kg, qd)
                    txt = f'{name}: {round(kg, 2)} kg' + (f' ≈ ₹{value:,.0f} {how}' if value is not None else f' ({how})')
                    add('b_grade_high', 'warning', 'B grade',
                        f'B grade above {B_GRADE_LIMIT_KG:g} kg - will cost this much if not addressed', qd, txt, value)

        # ---------------- Forecast (only when looking at today) ----------------
        fc = _compute_forecast(conn, today, FORECAST_WINDOW_DAYS) if includes_today else {'items': []}
        for f in fc['items']:
            if f['status'] == 'order_now':
                add('forecast_order_now', 'warning', 'Forecast', f'Order now to keep {FORECAST_COVER_DAYS} days of stock', today,
                    f"{f['item']}: order {f['suggested_order_qty']} {f['unit']} (stock {f['stock']} {f['unit']}, "
                    f"{f['days_of_cover'] if f['days_of_cover'] is not None else '-'} days)")
            elif f['status'] == 'needs_expected_qty':
                add('forecast_needs_qty', 'info', 'Forecast', 'New item in forecast - enter expected daily order quantity', today, f['item'])

        # alerts (or single entries of an alert) marked "action taken" are hidden
        done_alerts = _apply_alert_actions(cur, alerts)

        sev_order = {'error': 0, 'warning': 1, 'info': 2}
        out = sorted(alerts.values(), key=lambda a: (ALERT_SECTIONS.index(a['category']) if a['category'] in ALERT_SECTIONS else 99,
                                                     sev_order[a['severity']], -(int((a['control_date'] or '0').replace('-', '')))))
        summary = {s: sum(1 for a in out if a['severity'] == s) for s in ('error', 'warning', 'info')}
        sections = []
        for name in ALERT_SECTIONS:
            items = [a for a in out if a['category'] == name]
            if items:
                sections.append({'section': name, 'count': len(items),
                                 'errors': sum(1 for a in items if a['severity'] == 'error'),
                                 'warnings': sum(1 for a in items if a['severity'] == 'warning'),
                                 'amount': round(sum(a['amount'] for a in items), 2)})
        return {'generated_at': now.strftime('%Y-%m-%d %H:%M'), 'today': real_today, 'control_dates': ctrl_dates,
                'custom_range': custom, 'range_start': ctrl_dates[0], 'range_end': ctrl_dates[-1],
                'summary': summary, 'sections': sections, 'alerts': out,
                'done_count': sum(len(d['details']) or 1 for d in done_alerts), 'done_alerts': done_alerts}
    finally:
        conn.close()


@app.route('/alerts', methods=['GET'])
def get_alerts():
    """Daily checks for the last 10 control dates (?days=10), or for any range
    of control dates: ?start=YYYY-MM-DD&end=YYYY-MM-DD (optional)."""
    days = max(1, min(request.args.get('days', ALERT_DAYS, type=int), 60))
    start = _to_iso_date(request.args.get('start'))
    end = _to_iso_date(request.args.get('end'))
    if (start and not end) or (end and not start):
        return jsonify({'success': False, 'message': 'Give both start and end dates'}), 400
    if start and end:
        if start > end:
            start, end = end, start
        if (datetime.strptime(end, '%Y-%m-%d') - datetime.strptime(start, '%Y-%m-%d')).days > 366:
            return jsonify({'success': False, 'message': 'Choose a range of at most one year'}), 400
    _process_report_queue_safe()
    return jsonify({'success': True, **_compute_alerts(_ist_now(), days, start, end)})


# ---------------- Alerts: "action taken" ----------------
def _alert_action_key(code, control_date, detail=None):
    return f"{code}|{control_date or ''}|{detail or ''}"


def _setup_alert_actions():
    conn = _report_conn()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS alert_actions (
            alert_key TEXT PRIMARY KEY, code TEXT, control_date TEXT, detail TEXT,
            note TEXT, done_at TEXT)''')
        conn.commit()
    finally:
        conn.close()


def _apply_alert_actions(cur, alerts):
    """Removes what was marked "action taken" from `alerts` (dict, changed in
    place). An alert with several entries keeps the entries still open; it is
    hidden once all of them are done. Returns the hidden part, so the screen can
    show it and undo it. New entries of the same alert appear again."""
    try:
        cur.execute('SELECT alert_key, note, done_at FROM alert_actions')
        done = {k: (n, t) for k, n, t in cur.fetchall()}
    except sqlite3.OperationalError:
        return []
    hidden = []
    if not done:
        for a in alerts.values():
            a.pop('_amounts', None)
        return hidden
    for key in list(alerts.keys()):
        a = alerts[key]
        amounts = a.pop('_amounts', [])
        whole = done.get(_alert_action_key(a['code'], a['control_date']))
        if whole:
            h = dict(a)
            h.update({'whole': True, 'note': whole[0], 'done_at': whole[1]})
            hidden.append(h)
            del alerts[key]
            continue
        if not a['details']:
            continue
        keep, keep_amt, gone = [], [], []
        for d, amt in zip(a['details'], amounts):
            m = done.get(_alert_action_key(a['code'], a['control_date'], d))
            if m:
                gone.append({'detail': d, 'note': m[0], 'done_at': m[1], 'amount': amt})
            else:
                keep.append(d)
                keep_amt.append(amt)
        if not gone:
            continue
        h = {k: v for k, v in a.items()}
        h.update({'whole': False, 'details': [g['detail'] for g in gone], 'done': gone,
                  'count': len(gone), 'amount': round(sum(g['amount'] or 0 for g in gone), 2)})
        hidden.append(h)
        if keep:
            a['details'] = keep
            a['count'] = max(a['count'] - len(gone), len(keep))
            a['amount'] = round(sum(x or 0 for x in keep_amt), 2) if any(amounts) else a['amount']
        else:
            del alerts[key]
    hidden.sort(key=lambda h: (h.get('done_at') or (h.get('done') or [{}])[0].get('done_at') or ''), reverse=True)
    return hidden


@app.route('/alerts/action', methods=['POST'])
def alerts_action():
    """Mark an alert as "action taken" (or undo it).
    JSON: {"code": "...", "control_date": "YYYY-MM-DD", "detail": "<one entry>" (optional:
           without it the whole alert is marked), "note": "what was done" (optional),
           "undo": false}
    Several entries at once: "details": ["...", "..."]."""
    data = request.get_json(silent=True) or {}
    code = (data.get('code') or '').strip()
    if not code:
        return jsonify({'success': False, 'message': 'code is required'}), 400
    control_date = data.get('control_date') or ''
    details = data.get('details')
    if details is None:
        details = [data.get('detail')]
    undo = data.get('undo') in (True, 'true', 1, '1')
    note = (data.get('note') or '').strip() or None
    now = datetime.now().isoformat(timespec='seconds')
    conn = _report_conn()
    try:
        cur = conn.cursor()
        for d in details:
            key = _alert_action_key(code, control_date, d)
            if undo:
                cur.execute('DELETE FROM alert_actions WHERE alert_key = ?', (key,))
                if not d:
                    # undoing a whole alert also re-opens its single entries
                    cur.execute('DELETE FROM alert_actions WHERE code = ? AND control_date = ?', (code, control_date))
            else:
                cur.execute('INSERT OR REPLACE INTO alert_actions (alert_key, code, control_date, detail, note, done_at) '
                            'VALUES (?, ?, ?, ?, ?, ?)', (key, code, control_date, d, note, now))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'undo': undo, 'marked': len(details)})


@app.route('/alerts/count', methods=['GET'])
def get_alerts_count():
    r = _compute_alerts(_ist_now(), ALERT_DAYS)
    return jsonify({'success': True, **r['summary'], 'generated_at': r['generated_at']})


# ---------------- Forecast ----------------
def _setup_forecast_tables():
    conn = _report_conn()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS forecast_items (
            item_key TEXT PRIMARY KEY, item_name TEXT, expected_daily_qty REAL,
            added_manually INTEGER DEFAULT 0, updated_at TEXT)''')
        conn.commit()
    finally:
        conn.close()


def _compute_forecast(conn, today, window=FORECAST_WINDOW_DAYS, cover_days=FORECAST_COVER_DAYS):
    """Everything in kg.
    Items: in stock update during the last 10 days (+ items added to the forecast).
    Demand: average daily SALES (app sales entries, kg) over the last `window` days
            = forecast for tomorrow.
    Stock:  A grade + ungraded (kg) in the latest stock update.
    Plus open POs, days of cover and what to order to keep cover_days days."""
    cur = conn.cursor()
    canon, aliases = _load_item_catalog(cur)
    settings = _item_settings_map(cur)
    resolve = lambda n: _resolve_item(n, canon, aliases)
    cur.execute('SELECT DISTINCT item FROM stock_updates WHERE date BETWEEN ? AND ?',
                (_shift_date(today, -FORECAST_STOCK_LOOKBACK_DAYS), today))
    items = {r for (raw,) in cur.fetchall() for r in [resolve(raw)] if r}
    cur.execute('SELECT item_name, expected_daily_qty, added_manually FROM forecast_items')
    overrides = {}
    for name, qty, manual in cur.fetchall():
        n = resolve(name)
        if n:
            overrides[n] = {'qty': qty, 'manual': bool(manual)}
            if manual:
                items.add(n)

    def weight_of(item):
        return _weight_on(cur, item, today, settings)

    # sales (kg) in the window
    w_start, w_end = _shift_date(today, -window), _shift_date(today, -1)
    cur.execute('SELECT item, quantity, unit, date FROM sales WHERE date BETWEEN ? AND ?', (w_start, w_end))
    demand = {}
    for name, q, u, d in cur.fetchall():
        n = resolve(name)
        if not n:
            continue
        dm = demand.setdefault(n, {'kg': 0.0, 'days': set(), 'pcs_without_weight': 0})
        if _is_pcs_unit(u):
            w = weight_of(n)
            if w:
                dm['kg'] += _num(q) * w
            else:
                dm['pcs_without_weight'] += 1
        else:
            dm['kg'] += _qty_to_kg(q, u)
        dm['days'].add(d)
    cur.execute('SELECT DISTINCT item FROM sales')
    ever_sold = {r for (raw,) in cur.fetchall() for r in [resolve(raw)] if r}

    out = []
    for item in sorted(items, key=str.lower):
        keys = sorted(_keys_for_item(item, aliases))
        ph = ','.join('?' * len(keys))
        avg_w = weight_of(item)
        notes = []

        dm = demand.get(item)
        total = dm['kg'] if dm else 0.0
        if dm and dm['pcs_without_weight']:
            notes.append(f"{dm['pcs_without_weight']} sales entries are in pieces - set the weight per piece in Item Settings")
        sales_avg = total / window if window else 0.0
        avg = sales_avg
        basis = 'sales (last %d days)' % window
        ov = overrides.get(item)
        if ov and ov['qty'] is not None:
            # quantity entered by the user replaces the sales average
            avg, basis = _num(ov['qty']), 'expected (entered)'
        elif total <= 0:
            if item in ever_sold:
                avg = 0.0
            else:
                basis = None  # never sold: ask for the expected quantity

        # latest stock: A grade + ungraded, kg
        cur.execute(f'SELECT MAX(date) FROM stock_updates WHERE norm_item(item) IN ({ph}) AND date <= ?', (*keys, today))
        sdate = cur.fetchone()[0]
        stock = 0.0
        pcs_only = 0.0
        if sdate:
            cur.execute(f'SELECT a_grade_qty, a_grade_unit, pcs_a_grade, ungraded_qty, ungraded_unit, pcs_ungraded '
                        f'FROM stock_updates WHERE norm_item(item) IN ({ph}) AND date = ?', (*keys, sdate))
            for aq, au, ap, uq, uu, up in cur.fetchall():
                for q, u, p in ((aq, au, ap), (uq, uu, up)):
                    kg = _qty_to_kg(q, u)
                    if kg > 0:
                        stock += kg
                    elif _num(p) > 0:
                        # only pieces entered for this grade
                        if avg_w:
                            stock += _num(p) * avg_w
                        else:
                            pcs_only += _num(p)
            if pcs_only:
                notes.append(f'{pcs_only:g} pcs of stock entered only in pieces - set the weight per piece in Item Settings to count them')
            if sdate < _shift_date(today, -1):
                notes.append(f'Latest stock entry is from {sdate}')

        # open POs (expected today or later), quantity not yet received, kg
        incoming = 0.0
        cur.execute(f'SELECT po_number, item_name, qty_ordered, unit FROM generated_pos '
                    f'WHERE norm_item(item_name) IN ({ph}) AND expected_date >= ?', (*keys, today))
        for po, iname, qty, punit in cur.fetchall():
            cur.execute('SELECT qty_receive, unit_receive FROM purchases WHERE TRIM(po_number) = TRIM(?) AND norm_item(item) = ?',
                        (po, _norm_item(iname)))
            got = sum((_qty_in_po_unit(q, u, punit) or 0) for q, u in cur.fetchall())
            left = max(_num(qty) - got, 0.0)
            fam, f = _unit_family(punit)
            if fam == 'weight':
                incoming += left * f
            elif fam == 'count' and avg_w and _unit_family(punit)[1] == 'pcs':
                incoming += left * avg_w

        if basis is None:
            status, cover, order_qty, order_by, stock_out = 'needs_expected_qty', None, None, None, None
        elif avg <= 0:
            status, cover, order_qty, order_by, stock_out = 'no_demand', None, 0.0, None, None
        else:
            cover = stock / avg
            need = cover_days * avg
            order_qty = max(need - stock - incoming, 0.0)
            order_by_days = max(int(cover - cover_days), 0)
            order_by = _shift_date(today, order_by_days)
            stock_out = _shift_date(today, int(cover))
            if order_qty > 0:
                status, order_by = 'order_now', today
            elif (stock + incoming) / avg < cover_days + 1 or order_by_days <= 1:
                status = 'order_soon'
            else:
                status = 'ok'
        r2 = lambda v: None if v is None else round(v, 2)
        out.append({
            'item': item, 'unit': 'kg', 'basis': basis,
            'sales_days': len(dm['days']) if dm else 0,
            'avg_daily_demand': r2(avg) if basis else None,
            'forecast_next_day': r2(avg) if basis else None,
            'stock': r2(stock), 'stock_date': sdate, 'incoming_open_po': r2(incoming),
            'days_of_cover': r2(cover), 'stock_out_date': stock_out,
            'need_for_cover_days': r2(cover_days * avg) if basis else None,
            'suggested_order_qty': r2(order_qty), 'order_by': order_by, 'status': status,
            'sales_avg': r2(sales_avg), 'has_sales_history': item in ever_sold,
            'expected_daily_qty': ov['qty'] if ov else None, 'added_manually': bool(ov and ov['manual']),
            'notes': notes,
        })
    order = {'order_now': 0, 'needs_expected_qty': 1, 'order_soon': 2, 'ok': 3, 'no_demand': 4}
    out.sort(key=lambda f: (order[f['status']], f['days_of_cover'] if f['days_of_cover'] is not None else 1e9))
    return {'today': today, 'window_days': window, 'window': [w_start, w_end],
            'cover_days': cover_days, 'unit': 'kg', 'items': out}


@app.route('/forecast', methods=['GET'])
def get_forecast():
    """?window=7 (days of sales orders to average)"""
    window = max(1, min(request.args.get('window', FORECAST_WINDOW_DAYS, type=int), 60))
    cover = max(1, min(request.args.get('cover_days', FORECAST_COVER_DAYS, type=int), 60))
    now = _ist_now()
    conn = _report_conn()
    try:
        return jsonify({'success': True, **_compute_forecast(conn, now.strftime('%Y-%m-%d'), window, cover)})
    finally:
        conn.close()


@app.route('/forecast/expected_qty', methods=['POST'])
def set_forecast_expected_qty():
    """JSON: {"item": "Avocado", "expected_daily_qty": 25, "add": true}
    add=true also puts the item on the forecast list even without stock."""
    data = request.get_json(silent=True) or {}
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        name = _resolve_item(data.get('item'), canon, aliases)
        if not name:
            return jsonify({'success': False, 'message': f"'{data.get('item')}' is not in the Admin item list"}), 400
        q = data.get('expected_daily_qty')
        q = None if q in (None, '') else _num(q)
        if q is not None and q < 0:
            return jsonify({'success': False, 'message': 'Quantity cannot be negative'}), 400
        cur.execute('SELECT added_manually FROM forecast_items WHERE item_key = ?', (_norm_item(name),))
        old = cur.fetchone()
        manual = 1 if data.get('add') in (True, 1, '1', 'true') else (old[0] if old else 0)
        cur.execute('INSERT OR REPLACE INTO forecast_items (item_key, item_name, expected_daily_qty, added_manually, updated_at) '
                    'VALUES (?, ?, ?, ?, ?)', (_norm_item(name), name, q, manual, datetime.now().isoformat(timespec='seconds')))
        conn.commit()
        return jsonify({'success': True, 'item': name, 'expected_daily_qty': q})
    finally:
        conn.close()


@app.route('/forecast/remove_item', methods=['POST', 'DELETE'])
def remove_forecast_item():
    data = request.get_json(silent=True) or {}
    item = data.get('item') or request.args.get('item')
    conn = _report_conn()
    try:
        conn.execute('DELETE FROM forecast_items WHERE item_key = ?', (_norm_item(item),))
        conn.commit()
        return jsonify({'success': True})
    finally:
        conn.close()


_setup_forecast_tables()




# =====================================================================
# PURCHASE EXTRAS, SALES CLASS, HEAD VERIFICATION, B GRADE ANALYSIS
# =====================================================================
import hashlib as _hashlib
import secrets as _secrets

_PURCHASE_EXTRA_COLS = [('underweight_qty', 'REAL'), ('underweight_rate', 'REAL'), ('overweight_qty', 'REAL'),
                        ('overweight_rate', 'REAL'), ('extra_expense', 'REAL'), ('extra_expense_reason', 'TEXT'),
                        # dump at arrival: always at 0 rate (not paid); shown with the entry only
                        # (the report takes dump from the stock update)
                        ('dump_qty', 'REAL'), ('dump_unit', 'TEXT'), ('dump_pcs', 'REAL')]


def _setup_v6_tables():
    conn = _report_conn()
    try:
        cur = conn.cursor()
        for col, typ in _PURCHASE_EXTRA_COLS:
            try:
                cur.execute(f'ALTER TABLE purchases ADD COLUMN {col} {typ}')
            except sqlite3.OperationalError:
                pass
        try:
            cur.execute("ALTER TABLE sales ADD COLUMN material_class TEXT DEFAULT 'A'")
        except sqlite3.OperationalError:
            pass
        cur.execute('''CREATE TABLE IF NOT EXISTS head_verification (
            id INTEGER PRIMARY KEY CHECK (id = 1), salt TEXT, password_hash TEXT, set_at TEXT)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS entry_verifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT, table_name TEXT, entry_id INTEGER, ref_type TEXT, ref TEXT,
            other_entry_ids TEXT, status TEXT DEFAULT 'pending', entry_snapshot TEXT,
            created_at TEXT, decided_at TEXT, note TEXT)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS verify_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT, table_name TEXT, entry_id INTEGER)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS bgrade_rates (
            item_key TEXT PRIMARY KEY, item_name TEXT, main_b_rate REAL, mandi_rate REAL, updated_at TEXT)''')
        for t in ('lmd_data', 'fmd_data'):
            cur.execute(f'DROP TRIGGER IF EXISTS trg_verify_{t}_ins')
            cur.execute(f'DROP TRIGGER IF EXISTS trg_verify_{t}_upd')
            cur.execute(f"CREATE TRIGGER trg_verify_{t}_ins AFTER INSERT ON {t} BEGIN "
                        f"INSERT INTO verify_queue (table_name, entry_id) VALUES ('{t}', NEW.id); END")
            cur.execute(f"CREATE TRIGGER trg_verify_{t}_upd AFTER UPDATE OF po_number ON {t} BEGIN "
                        f"INSERT INTO verify_queue (table_name, entry_id) VALUES ('{t}', NEW.id); END")
        conn.commit()
    finally:
        conn.close()


# ---------- purchase: underweight / overweight / extra expense ----------
def _apply_purchase_extras(cursor, purchase_id, row):
    """Stores underweight / overweight / extra expense and recalculates the totals:
    total = accepted x rate + low grade + underweight x UW rate + overweight x OW rate + extra expense
    (empty fields = 0; dump is at rate 0). Returns (total_amount, amount_due)."""
    extra_cols = [c for c, _ in _PURCHASE_EXTRA_COLS]
    cursor.execute('SELECT amount_of_accepted, total_low_grade_amount, amount_paid, po_number, item, '
                   "COALESCE(NULLIF(ctrl_date, ''), date), unit_accept, unit_receive, "
                   + ', '.join(extra_cols) + ' FROM purchases WHERE id = ?', (purchase_id,))
    r = cursor.fetchone()
    if not r:
        return None, None
    aoa, low_amt, paid, po = _num(r[0]), _num(r[1]), _num(r[2]), r[3]
    p_item, p_day, unit_acc, unit_rec = r[4], r[5], r[6], r[7]
    current = dict(zip(extra_cols, r[8:]))
    vals = {}
    for col, typ in _PURCHASE_EXTRA_COLS:
        if col in row:  # keep the stored value when the screen did not send the field
            v = row.get(col)
            vals[col] = (str(v).strip() if v is not None else None) if typ == 'TEXT' else _num(v)
        else:
            vals[col] = current[col] if typ == 'TEXT' else _num(current[col])
    if vals['dump_qty'] > 0 and not vals['dump_unit']:
        vals['dump_unit'] = unit_acc or unit_rec or 'Kg'
    if not vals['dump_pcs']:
        vals['dump_pcs'] = None
    total = (aoa + low_amt + vals['underweight_qty'] * vals['underweight_rate']
             + vals['overweight_qty'] * vals['overweight_rate'] + vals['extra_expense'])
    cursor.execute('SELECT advanced_payment FROM generated_pos WHERE po_number = ? LIMIT 1', (po,))
    adv = cursor.fetchone()
    due = total - paid - (_num(adv[0]) if adv else 0.0)
    cursor.execute(
        'UPDATE purchases SET ' + ', '.join(f'{c}=?' for c in extra_cols) + ', total_amount=?, amount_due=? WHERE id=?',
        ([vals[c] for c in extra_cols] + [round(total, 2), round(due, 2), purchase_id]))
    return round(total, 2), round(due, 2)


# ---------- sales: class of material (A / B) ----------
def _set_sale_class(cursor, sale_id, row):
    if 'material_class' not in row:
        return
    cls = str(row.get('material_class') or 'A').strip().upper()
    cls = 'B' if cls.startswith('B') else 'A'
    cursor.execute('UPDATE sales SET material_class = ? WHERE id = ?', (cls, sale_id))


# ---------- head verification of a 2nd LMD / FMD entry ----------
def _hash_pw(salt, pw):
    return _hashlib.sha256((salt + (pw or '')).encode('utf-8')).hexdigest()


def _check_head_password(cur, pw):
    cur.execute('SELECT salt, password_hash FROM head_verification WHERE id = 1')
    r = cur.fetchone()
    return bool(r and r[1] and _hash_pw(r[0], pw) == r[1])


def _entry_refs(table, value):
    return _split_so_refs(value) if table == 'lmd_data' else _split_refs(value)


def _process_verify_queue():
    """New / changed LMD and FMD entries: if an SO (LMD) or PO (FMD) is already in
    another entry, hold the new entry for head approval."""
    conn = _report_conn(timeout=10)
    try:
        cur = conn.cursor()
        cur.execute('BEGIN IMMEDIATE')
        cur.execute('SELECT id, table_name, entry_id FROM verify_queue ORDER BY id')
        rows = cur.fetchall()
        if not rows:
            conn.rollback()
            return
        for _qid, table, eid in rows:
            cur.execute(f'SELECT * FROM {table} WHERE id = ?', (eid,))
            entry = cur.fetchone()
            if not entry:
                continue
            cols = [d[0] for d in cur.description]
            entry = dict(zip(cols, entry))
            refs = _entry_refs(table, entry.get('po_number'))
            if not refs:
                continue
            cur.execute(f'SELECT id, po_number FROM {table} WHERE id != ?', (eid,))
            others = {}
            for oid, oref in cur.fetchall():
                for k in _entry_refs(table, oref) & refs:
                    others.setdefault(k, []).append(oid)
            for k, ids in others.items():
                cur.execute("SELECT 1 FROM entry_verifications WHERE table_name = ? AND entry_id = ? AND ref = ? "
                            "AND status IN ('pending', 'approved')", (table, eid, k))
                if cur.fetchone():
                    continue
                cur.execute('INSERT INTO entry_verifications (table_name, entry_id, ref_type, ref, other_entry_ids, status, '
                            'entry_snapshot, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                            (table, eid, 'SO' if table == 'lmd_data' else 'PO', k, ','.join(map(str, sorted(ids))),
                             'pending', json.dumps(entry, default=str), _ist_now().strftime('%Y-%m-%d %H:%M')))
        cur.execute('DELETE FROM verify_queue WHERE id <= ?', (rows[-1][0],))
        conn.commit()
    except Exception as e:
        conn.rollback()
        print(f'⚠️ [verification] queue failed: {e}')
    finally:
        conn.close()


def _pending_entry_ids(cur, table):
    try:
        cur.execute("SELECT DISTINCT entry_id FROM entry_verifications WHERE table_name = ? AND status = 'pending'", (table,))
        return {r[0] for r in cur.fetchall()}
    except sqlite3.OperationalError:
        return set()


@app.after_request
def _verify_after_write(response):
    path = request.path.rstrip('/')
    if request.method in ('POST', 'PUT') and path in ('/insert_lmd_data', '/insert_fmd_data', '/update_lmd_data', '/update_fmd_data'):
        _process_verify_queue()
        if path.startswith('/insert') and response.status_code in (200, 201) and response.is_json:
            try:
                body = response.get_json()
                table = 'lmd_data' if 'lmd' in path else 'fmd_data'
                if isinstance(body, dict) and body.get('id') is not None:
                    conn = _report_conn()
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT ref, ref_type FROM entry_verifications WHERE table_name = ? AND entry_id = ? AND status = 'pending'",
                                    (table, body['id']))
                        refs = cur.fetchall()
                    finally:
                        conn.close()
                    if refs:
                        body['verification_pending'] = True
                        body['verification_message'] = (
                            f"Saved, but {', '.join(f'{t} {r}' for r, t in refs)} already has an "
                            f"{'LMD' if table == 'lmd_data' else 'FMD'} entry. This entry is on hold until the head approves it.")
                        response.set_data(json.dumps(body))
            except Exception as e:
                print(f'⚠️ [verification] response note failed: {e}')
    return response


@app.route('/verification/password_status', methods=['GET'])
def verification_password_status():
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('SELECT set_at FROM head_verification WHERE id = 1 AND password_hash IS NOT NULL')
        r = cur.fetchone()
        return jsonify({'success': True, 'is_set': bool(r), 'set_at': r[0] if r else None})
    finally:
        conn.close()


@app.route('/verification/set_password', methods=['POST'])
def verification_set_password():
    """First time: {"new_password", "admin_key"}.  Change: {"new_password", "old_password"}.
    This password is separate from all section passwords and is never listed anywhere."""
    data = request.get_json(silent=True) or {}
    new = str(data.get('new_password') or '')
    if len(new) < 4:
        return jsonify({'success': False, 'message': 'Use at least 4 characters'}), 400
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('SELECT password_hash FROM head_verification WHERE id = 1')
        r = cur.fetchone()
        if r and r[0]:
            if not _check_head_password(cur, data.get('old_password')):
                return jsonify({'success': False, 'message': 'Old verification password is wrong'}), 403
        elif not _check_admin_key(data.get('admin_key')):
            return jsonify({'success': False, 'message': 'Admin password needed to set the verification password the first time'}), 403
        if new == str(data.get('admin_key') or ''):
            return jsonify({'success': False, 'message': 'Choose a password different from the admin password'}), 400
        cur.execute('SELECT password_hash FROM section_groups')
        if new in {p for (p,) in cur.fetchall()}:
            return jsonify({'success': False, 'message': 'Choose a password different from all section passwords'}), 400
        salt = _secrets.token_hex(8)
        cur.execute('INSERT OR REPLACE INTO head_verification (id, salt, password_hash, set_at) VALUES (1, ?, ?, ?)',
                    (salt, _hash_pw(salt, new), _ist_now().strftime('%Y-%m-%d %H:%M')))
        conn.commit()
        return jsonify({'success': True, 'message': 'Verification password saved'})
    finally:
        conn.close()


@app.route('/verifications', methods=['GET'])
def list_verifications():
    """?status=pending (default) | all"""
    status = request.args.get('status', 'pending')
    _process_verify_queue()
    conn = _report_conn()
    try:
        cur = conn.cursor()
        where = '' if status == 'all' else "WHERE status = 'pending'"
        cur.execute(f'SELECT id, table_name, entry_id, ref_type, ref, other_entry_ids, status, entry_snapshot, created_at, decided_at, note '
                    f'FROM entry_verifications {where} ORDER BY id DESC LIMIT 200')
        out = []
        for vid, table, eid, rtype, ref, others, st, snap, created, decided, note in cur.fetchall():
            cur.execute(f'SELECT * FROM {table} WHERE id = ?', (eid,))
            row = cur.fetchone()
            entry = dict(zip([d[0] for d in cur.description], row)) if row else (json.loads(snap) if snap else {})
            other_rows = []
            for oid in [int(x) for x in (others or '').split(',') if x.strip().isdigit()]:
                cur.execute(f'SELECT * FROM {table} WHERE id = ?', (oid,))
                o = cur.fetchone()
                if o:
                    other_rows.append(dict(zip([d[0] for d in cur.description], o)))
            out.append({'id': vid, 'type': 'LMD' if table == 'lmd_data' else 'FMD', 'entry_id': eid, 'ref_type': rtype,
                        'ref': ref, 'status': st, 'created_at': created, 'decided_at': decided, 'note': note,
                        'entry': entry, 'existing_entries': other_rows})
        return jsonify({'success': True, 'data': out})
    finally:
        conn.close()


@app.route('/verifications/decide', methods=['POST'])
def decide_verification():
    """JSON: {"id": 5, "decision": "approve"|"reject", "password": "<head verification password>", "note": ""}
    Reject removes the held entry."""
    data = request.get_json(silent=True) or {}
    decision = data.get('decision')
    if decision not in ('approve', 'reject'):
        return jsonify({'success': False, 'message': "decision must be 'approve' or 'reject'"}), 400
    conn = _report_conn()
    try:
        cur = conn.cursor()
        if not _check_head_password(cur, data.get('password')):
            return jsonify({'success': False, 'message': 'Wrong verification password'}), 403
        cur.execute("SELECT table_name, entry_id, status FROM entry_verifications WHERE id = ?", (data.get('id'),))
        r = cur.fetchone()
        if not r:
            return jsonify({'success': False, 'message': 'Not found'}), 404
        table, eid, st = r
        if st != 'pending':
            return jsonify({'success': False, 'message': f'Already {st}'}), 400
        now = _ist_now().strftime('%Y-%m-%d %H:%M')
        new_status = 'approved' if decision == 'approve' else 'rejected'
        # one entry may be held for several SOs/POs: decide all of them together
        cur.execute("UPDATE entry_verifications SET status = ?, decided_at = ?, note = ? WHERE table_name = ? AND entry_id = ? AND status = 'pending'",
                    (new_status, now, data.get('note'), table, eid))
        if decision == 'reject':
            cur.execute(f'DELETE FROM {table} WHERE id = ?', (eid,))
        conn.commit()
        return jsonify({'success': True, 'status': new_status,
                        'message': 'Approved' if decision == 'approve' else 'Rejected - the entry was removed'})
    finally:
        conn.close()


# ---------- B grade value analysis ----------
def _bgrade_kg(q, u, p, avg_w):
    kg = _qty_to_kg(q, u)
    if kg <= 0 and _num(p) > 0 and avg_w:
        kg = _num(p) * avg_w
    return kg


def _bgrade_analysis(start, end, rates_in):
    """Day by day, per item:
      opening    = B grade in that day's stock update (the TOTAL B grade counted,
                   which already includes the previous day's leftover).
                   If there is no stock update that day, the previous leftover is used.
      outflow    = main sales marked class B + B-grade sales + mandi resale + dump
      leftover   = opening - outflow
      added next day = next day's counted B grade - today's leftover
                   (new B grade that came in; negative = B grade unaccounted)
      value      = B-grade sales amount + main-sales-B qty x your rate + mandi qty x your rate (dump = 0)
      compared with the purchase value of the same quantity (latest PO rate)."""
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        settings = _item_settings_map(cur)
        resolve = lambda n: _resolve_item(n, canon, aliases) or (str(n).strip() if n else '')
        days = _date_range(start, end)

        stock = {}   # (item, day) -> kg B grade in stock update
        pcs_without_weight = {}
        cur.execute('SELECT item, date, b_grade_qty, b_grade_unit, pcs_b_grade FROM stock_updates WHERE date BETWEEN ? AND ?', (start, end))
        for item, d, q, u, p in cur.fetchall():
            n = resolve(item)
            w = _weight_on(cur, n, d, settings)
            stock[(n, d)] = stock.get((n, d), 0.0) + _bgrade_kg(q, u, p, w)
            if _qty_to_kg(q, u) <= 0 and _num(p) > 0 and not w:
                pcs_without_weight[n] = pcs_without_weight.get(n, 0.0) + _num(p)

        cur.execute('SELECT DISTINCT date FROM stock_updates WHERE date BETWEEN ? AND ?', (start, _shift_date(end, 1)))
        stock_dates_after = {r[0] for r in cur.fetchall()}
        # next-day counts (the day after `end` is needed for "added next day")
        cur.execute('SELECT item, b_grade_qty, b_grade_unit, pcs_b_grade FROM stock_updates WHERE date = ?', (_shift_date(end, 1),))
        for item, q, u, p in cur.fetchall():
            n = resolve(item)
            nd = _shift_date(end, 1)
            stock[(n, nd)] = stock.get((n, nd), 0.0) + _bgrade_kg(q, u, p, _weight_on(cur, n, nd, settings))

        day_settings = {}
        def st(d):
            if d not in day_settings:
                day_settings[d] = _settings_on(cur, d, settings)
            return day_settings[d]

        flows = {}   # (item, day) -> dict
        def flow(n, d):
            return flows.setdefault((n, d), {'main_b': 0.0, 'bsales': 0.0, 'bsales_amount': 0.0, 'mandi': 0.0, 'dump': 0.0})
        cur.execute("SELECT item, quantity, unit, pcs, date FROM sales WHERE material_class = 'B' AND date BETWEEN ? AND ?", (start, end))
        for item, q, u, p, d in cur.fetchall():
            n = resolve(item)
            flow(n, d)['main_b'] += _kg_with_pcs(q, u, st(d), n)
        cur.execute('SELECT item, quantity, unit, rate, total_value, date FROM b_grade_sales WHERE date BETWEEN ? AND ?', (start, end))
        for item, q, u, rate, tv, d in cur.fetchall():
            n = resolve(item)
            f = flow(n, d)
            f['bsales'] += _kg_with_pcs(q, u, st(d), n)
            f['bsales_amount'] += _num(tv) if _num(tv) > 0 else _rate_qty(q, u) * _num(rate)
        # mandi: the rate entered with the resale is used; resales without a rate
        # use the per-kg mandi rate given for the analysis
        try:
            cur.execute('SELECT item, quantity, unit, date, rate, total_value FROM mandi_resales WHERE date BETWEEN ? AND ?', (start, end))
            mandi_rows = cur.fetchall()
        except sqlite3.OperationalError:
            cur.execute('SELECT item, quantity, unit, date, NULL, NULL FROM mandi_resales WHERE date BETWEEN ? AND ?', (start, end))
            mandi_rows = cur.fetchall()
        for item, q, u, d, rate, tv in mandi_rows:
            n = resolve(item)
            f = flow(n, d)
            kg = _kg_with_pcs(q, u, st(d), n)
            f['mandi'] += kg
            if _num(rate) > 0:
                f['mandi_amount'] = f.get('mandi_amount', 0.0) + (_num(tv) if _num(tv) > 0 else (_mandi_amount(q, u, rate) or 0.0))
            else:
                f['mandi_no_rate'] = f.get('mandi_no_rate', 0.0) + kg
        cur.execute('SELECT item, quantity, unit, date FROM dump_sales WHERE date BETWEEN ? AND ?', (start, end))
        for item, q, u, d in cur.fetchall():
            n = resolve(item)
            flow(n, d)['dump'] += _kg_with_pcs(q, u, st(d), n)

        items = sorted({n for n, d in stock if d <= end} | {n for n, _ in flows if any(flows[(n, _)].values())}, key=str.lower)
        rates = {}
        for item in items:
            r = (rates_in or {}).get(item) or {}
            rates[item] = {'main_b_rate': r.get('main_b_rate'), 'mandi_rate': r.get('mandi_rate')}
        # remember the rates entered for next time
        cur.execute('SELECT item_name, main_b_rate, mandi_rate FROM bgrade_rates')
        saved = {n: (a, b) for n, a, b in cur.fetchall()}
        for item in items:
            for k, idx in (('main_b_rate', 0), ('mandi_rate', 1)):
                if rates[item][k] in (None, '') and item in saved and saved[item][idx] is not None:
                    rates[item][k] = saved[item][idx]
        for item, r in (rates_in or {}).items():
            n = resolve(item)
            if n:
                cur.execute('INSERT OR REPLACE INTO bgrade_rates (item_key, item_name, main_b_rate, mandi_rate, updated_at) VALUES (?, ?, ?, ?, ?)',
                            (_norm_item(n), n, None if r.get('main_b_rate') in (None, '') else _num(r.get('main_b_rate')),
                             None if r.get('mandi_rate') in (None, '') else _num(r.get('mandi_rate')), _ist_now().isoformat(timespec='seconds')))
        conn.commit()

        out_items, missing_rates, missing_detail = [], [], {}
        tot = {k: 0.0 for k in ('opening', 'main_b', 'bsales', 'mandi', 'dump', 'outflow', 'value', 'purchase_value', 'leftover', 'leftover_value', 'added')}
        for item in items:
            keys = sorted(_keys_for_item(item, aliases))
            rb = _num(rates[item]['main_b_rate']) if rates[item]['main_b_rate'] not in (None, '') else None
            rm = _num(rates[item]['mandi_rate']) if rates[item]['mandi_rate'] not in (None, '') else None
            carry = None
            rows = []
            it = {k: 0.0 for k in tot}
            it['added'] = 0.0
            no_count_days = []
            for i, d in enumerate(days):
                f = flows.get((item, d), {'main_b': 0.0, 'bsales': 0.0, 'bsales_amount': 0.0, 'mandi': 0.0, 'dump': 0.0})
                has_count = (item, d) in stock
                counted = stock.get((item, d), 0.0)
                if has_count or carry is None:
                    opening = counted
                    source = 'stock update' if has_count else 'none'
                else:
                    opening = carry
                    source = 'previous leftover'
                    no_count_days.append(d)
                outflow = f['main_b'] + f['bsales'] + f['mandi'] + f['dump']
                leftover = opening - outflow
                value = (f['bsales_amount'] + f['main_b'] * (rb or 0.0)
                         + f.get('mandi_amount', 0.0) + f.get('mandi_no_rate', 0.0) * (rm or 0.0))
                it['mandi_no_rate'] = it.get('mandi_no_rate', 0.0) + f.get('mandi_no_rate', 0.0)
                it['mandi_amount'] = it.get('mandi_amount', 0.0) + f.get('mandi_amount', 0.0)
                pv, _how = _value_of_kg(cur, item, aliases, settings, outflow, d)
                pv = pv or 0.0
                nd = _shift_date(d, 1)
                if (item, nd) in stock or nd in stock_dates_after:
                    added_next = stock.get((item, nd), 0.0) - leftover
                else:
                    added_next = None
                rows.append({'date': d, 'stock_update_b': round(counted, 2) if has_count else None,
                             'opening': round(opening, 2), 'opening_from': source,
                             'main_sales_b': round(f['main_b'], 2), 'b_grade_sales': round(f['bsales'], 2),
                             'mandi': round(f['mandi'], 2), 'dump': round(f['dump'], 2), 'outflow': round(outflow, 2),
                             'leftover': round(leftover, 2),
                             'added_next_day': None if added_next is None else round(added_next, 2),
                             'value_generated': round(value, 2), 'purchase_value': round(pv, 2)})
                if i == 0:
                    it['opening'] = opening
                for k, v in (('main_b', f['main_b']), ('bsales', f['bsales']), ('mandi', f['mandi']), ('dump', f['dump']),
                             ('outflow', outflow), ('value', value), ('purchase_value', pv)):
                    it[k] += v
                if added_next is not None:
                    it['added'] += added_next
                carry = leftover
            it['leftover'] = carry
            lv, _ = _value_of_kg(cur, item, aliases, settings, max(carry, 0.0), end)
            it['leftover_value'] = lv or 0.0
            mandi_no_rate = it.pop('mandi_no_rate', 0.0)
            mandi_amount = it.pop('mandi_amount', 0.0)
            if (it['main_b'] > 0 and rb is None) or (mandi_no_rate > 0 and rm is None):
                missing_rates.append(item)
                missing_detail[item] = {'main_b_kg': round(it['main_b'], 2) if (it['main_b'] > 0 and rb is None) else 0,
                                        'mandi_kg_without_rate': round(mandi_no_rate, 2) if rm is None else 0}
            warnings = []
            if item in pcs_without_weight:
                warnings.append(f"B grade entered only in pieces ({pcs_without_weight[item]:g} pcs) on days with no weight per piece - "
                                f"enter the daily average weight (or a default in Item Settings), otherwise it counts as 0 kg")
            if no_count_days:
                warnings.append('No B grade in the stock update on ' + ', '.join(no_count_days) + ' - previous leftover used as opening')
            if any(r['leftover'] < 0 for r in rows):
                warnings.append('More B material went out than was in B-grade stock on some days - check the stock update '
                                'B grade or whether A-grade material was sent as B')
            if it['mandi'] > 0:
                warnings.append('All mandi resale of this item is counted as B grade')
            for k in tot:
                tot[k] += it[k]
            out_items.append({
                'item': item, 'main_b_rate': rb, 'mandi_rate': rm,
                'mandi_with_rate_value': round(mandi_amount, 2), 'mandi_without_rate_kg': round(mandi_no_rate, 2),
                'opening': round(it['opening'], 2), 'main_sales_b': round(it['main_b'], 2), 'b_grade_sales': round(it['bsales'], 2),
                'mandi': round(it['mandi'], 2), 'dump': round(it['dump'], 2), 'outflow': round(it['outflow'], 2),
                'leftover': round(it['leftover'], 2), 'leftover_purchase_value': round(it['leftover_value'], 2),
                'added_b_grade': round(it['added'], 2),
                'value_generated': round(it['value'], 2), 'purchase_value': round(it['purchase_value'], 2),
                'recovery_percent': round(it['value'] / it['purchase_value'] * 100, 1) if it['purchase_value'] else None,
                'warnings': warnings,
                'days': rows,
            })
        out_items.sort(key=lambda x: -x['purchase_value'])
        return {
            'start': start, 'end': end, 'items': out_items, 'missing_rates': missing_rates,
            'missing_rates_detail': missing_detail,
            'totals': {k: round(v, 2) for k, v in tot.items()} | {
                'recovery_percent': round(tot['value'] / tot['purchase_value'] * 100, 1) if tot['purchase_value'] else None},
            'notes': ['Opening each day = total B grade counted in that day\'s stock update (it already includes the previous leftover).',
                      'Added next day = next day\'s counted B grade minus today\'s leftover (new B grade; negative = unaccounted).',
                      'Dump is valued at 0.',
                      'Value = B-grade sales amount + main sales marked "B" x your rate + mandi at the rate entered with '
                      'each resale (resales without a rate x your mandi rate).',
                      'Purchase value = the same quantity at the rate of the latest PO received for the item.'],
        }
    finally:
        conn.close()


@app.route('/bgrade/analysis', methods=['POST'])
def bgrade_analysis():
    """JSON: {"start": "2026-10-10", "end": "2026-10-12",
              "rates": {"Papaya": {"main_b_rate": 20, "mandi_rate": 12}, ...}}
    end may equal start (one day). Rates are remembered for next time."""
    data = request.get_json(silent=True) or {}
    start = _to_iso_date(data.get('start'))
    end = _to_iso_date(data.get('end')) or start
    if not start:
        return jsonify({'success': False, 'message': 'start date is required'}), 400
    if end < start:
        start, end = end, start
    _process_report_queue_safe()
    return jsonify({'success': True, **_bgrade_analysis(start, end, data.get('rates') or {})})


_setup_v6_tables()




# =====================================================================
# DAILY AVERAGE WEIGHT PER PIECE (papaya / pineapple)
# The app asks for it every day (alert in the Stock section); each day's
# weight is stored and used for that day in GPM, B grade analysis,
# alerts and forecast. Days without an entry use the latest earlier
# weight, else the default in Item Settings.
# =====================================================================
def _setup_daily_weights():
    conn = _report_conn()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS item_daily_weights (
            item_key TEXT, item_name TEXT, date TEXT, avg_piece_weight_kg REAL, entered_at TEXT,
            PRIMARY KEY (item_key, date))''')
        conn.commit()
    finally:
        conn.close()


def _setup_item_unit_columns():
    conn = _report_conn()
    try:
        for col in ('stock_in_pcs INTEGER', 'needs_unit INTEGER DEFAULT 0'):
            try:
                conn.execute(f'ALTER TABLE item_settings ADD COLUMN {col}')
            except sqlite3.OperationalError:
                pass
        conn.commit()
    finally:
        conn.close()


def _record_new_item_unit(name, payload, new_item):
    """insert_item: store "stock in pieces" (+ average weight) when the screen sent it;
    a brand-new item without the answer is flagged so Alerts / Item Settings ask for it."""
    payload = payload or {}
    conn = _report_conn()
    try:
        cur = conn.cursor()
        k = _norm_item(name)
        cur.execute('SELECT is_packaging, avg_piece_weight_kg, stock_in_pcs FROM item_settings WHERE item_key = ?', (k,))
        old = cur.fetchone()
        if 'stock_in_pcs' in payload:
            sp = 1 if payload.get('stock_in_pcs') in (True, 1, '1', 'true') else 0
            w = payload.get('avg_piece_weight_kg')
            w = (None if w in (None, '') else _num(w)) if sp else None
            cur.execute('INSERT OR REPLACE INTO item_settings (item_key, item_name, is_packaging, avg_piece_weight_kg, stock_in_pcs, needs_unit, updated_at) '
                        'VALUES (?, ?, ?, ?, ?, 0, ?)', (k, name, old[0] if old else 0, w if w else (old[1] if old else None), sp,
                                                        datetime.now().isoformat(timespec='seconds')))
            _PCS_CACHE['at'] = 0.0
        elif new_item and not old:
            cur.execute('INSERT INTO item_settings (item_key, item_name, is_packaging, needs_unit, updated_at) VALUES (?, ?, 0, 1, ?)',
                        (k, name, datetime.now().isoformat(timespec='seconds')))
        conn.commit()
    except sqlite3.Error as e:
        print(f'⚠️ [items] could not save stock unit for {name}: {e}')
    finally:
        conn.close()


def _piece_weight_items(cur, canon, settings, today, include_mixed=True):
    """Piece-counted items (papaya / pineapple) that are in stock in the last
    10 days and are not packaging - these need a daily weight."""
    _, aliases = _load_item_catalog(cur)
    cur.execute('SELECT DISTINCT item FROM stock_updates WHERE date BETWEEN ? AND ?', (_shift_date(today, -10), today))
    names = set()
    for (raw,) in cur.fetchall():
        n = _resolve_item(raw, canon, aliases)
        if n and _is_pcs_item(n) and not settings.get(_norm_item(n), {}).get('is_packaging'):
            names.add(n)
    # any item whose entries were partly in pieces and partly in kg (sales,
    # B grade, dispatch...) and whose report could not add them without a weight
    if not include_mixed:
        return sorted(names, key=str.lower)
    try:
        cur.execute('SELECT DISTINCT item FROM admin_report WHERE needs_weight = 1 AND date BETWEEN ? AND ?',
                    (_shift_date(today, -10), _shift_date(today, 1)))
        for (raw,) in cur.fetchall():
            n = _resolve_item(raw, canon, aliases)
            if n and not settings.get(_norm_item(n), {}).get('is_packaging'):
                names.add(n)
    except sqlite3.OperationalError:
        pass
    return sorted(names, key=str.lower)


@app.route('/piece_weights', methods=['GET'])
def get_piece_weights():
    """?date=yyyy-MM-dd (default today). Items needing a weight, with the value
    for that date (if entered) and the last weight entered before it."""
    date = _to_iso_date(request.args.get('date')) or _ist_now().strftime('%Y-%m-%d')
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, _ = _load_item_catalog(cur)
        settings = _item_settings_map(cur)
        items = _piece_weight_items(cur, canon, settings, date)
        out = []
        for name in items:
            k = _norm_item(name)
            cur.execute('SELECT avg_piece_weight_kg FROM item_daily_weights WHERE item_key = ? AND date = ?', (k, date))
            r = cur.fetchone()
            cur.execute('SELECT date, avg_piece_weight_kg FROM item_daily_weights WHERE item_key = ? AND date < ? '
                        'ORDER BY date DESC LIMIT 1', (k, date))
            last = cur.fetchone()
            out.append({'item': name, 'weight': r[0] if r else None,
                        'last_weight': last[1] if last else None, 'last_date': last[0] if last else None,
                        'default_weight': settings.get(k, {}).get('avg_piece_weight_kg')})
        cur.execute('SELECT date, item_name, avg_piece_weight_kg FROM item_daily_weights ORDER BY date DESC, item_name LIMIT 60')
        history = [{'date': d, 'item': n, 'weight': w} for d, n, w in cur.fetchall()]
        return jsonify({'success': True, 'date': date, 'items': out, 'history': history})
    finally:
        conn.close()


@app.route('/piece_weights', methods=['POST'])
def save_piece_weights():
    """JSON: {"date": "2026-10-15", "weights": {"Papaya": 1.15, "Pineapple": 1.4}}"""
    data = request.get_json(silent=True) or {}
    date = _to_iso_date(data.get('date')) or _ist_now().strftime('%Y-%m-%d')
    weights = data.get('weights') or {}
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        saved = 0
        for item, w in weights.items():
            name = _resolve_item(item, canon, aliases)
            if not name:
                return jsonify({'success': False, 'message': f"'{item}' is not in the Admin item list"}), 400
            if w in (None, ''):
                cur.execute('DELETE FROM item_daily_weights WHERE item_key = ? AND date = ?', (_norm_item(name), date))
                _queue_item_reports(cur, name, date)
                continue
            w = _num(w)
            if w <= 0 or w > 50:
                return jsonify({'success': False, 'message': f'Weight for {name} must be between 0 and 50 kg'}), 400
            cur.execute('INSERT OR REPLACE INTO item_daily_weights (item_key, item_name, date, avg_piece_weight_kg, entered_at) '
                        'VALUES (?, ?, ?, ?, ?)', (_norm_item(name), name, date, w, _ist_now().strftime('%Y-%m-%d %H:%M')))
            _queue_item_reports(cur, name, date)
            saved += 1
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'saved': saved, 'date': date})


_setup_daily_weights()
_setup_item_unit_columns()
_setup_alert_actions()
_setup_driver_tables()
_setup_gpm_answer_tables()
_setup_gpm_b_rate_choices()
# =====================================================================
# Fill rate: SO (what the client ordered) vs sales entries (what was sent)
# =====================================================================
# Matching: sales.po_number = SO number, item spelling-insensitive (Item
# Spellings / merged names respected), unit by unit:
#   * SO kg   vs kg dispatched   (g -> kg)
#   * SO pcs  vs pcs dispatched  (pcs column, or quantity entered in pcs)
# When an order is in pcs but the sale only has kg (or the reverse), the
# average weight per piece on the SO date is used to convert, and the line is
# marked "converted". Without a weight the line is flagged.
# Fill % of a line = min(sent, ordered) / ordered (extra sent is shown
# separately as excess, it does not push fill above 100 %).
def _fill_so_key(v):
    s = _re.sub(r'\s+', ' ', str(v or '').strip().lower())
    return _re.sub(r'^so[\s\-_#:./]*', '', s)


def _fill_client_key(v):
    return _re.sub(r'\s+', ' ', str(v or '').strip().lower())


# ---------- next day's stock: check stock gap of the previous control date ----------
_STOCK_GAP_LIMIT_KG = 30.0
_STOCK_GAP_LOCK_ON = False  # off: every stock entry is saved, like before (gap still shown in the Admin Report)


def _stock_tags_totals(row):
    """Per grade (qty kg, pcs) of a stock update payload (same sums as /insert_stock_update)."""
    out = {}
    for grade in ('a_grade', 'b_grade', 'c_grade', 'ungraded', 'dump'):
        raw = row.get(f'{grade}_tags', '[]')
        try:
            tags = json.loads(raw) if isinstance(raw, str) else (raw or [])
        except ValueError:
            tags = []
        q = p = 0.0
        for t in tags if isinstance(tags, list) else []:
            if isinstance(t, dict):
                q += _num(t.get('qty'))
                p += _num(t.get('pcs'))
        out[grade] = (q, p)
    return out


def _stock_gap_check(row):
    """The stock entered on day D is the closing stock of control date D-1.
    Returns {'gap_kg', 'report_date', 'item', ...} for the report of D-1 with this
    entry included, or None when it cannot be worked out (no opening stock that
    day, weight per piece missing...)."""
    item = (row.get('item') or '').strip()
    if not item:
        return None
    today = datetime.now().strftime('%Y-%m-%d')
    day = _to_iso_date(row.get('date'))
    day = day if day and day <= today else today
    rdate = _shift_date(day, -1)
    t = _stock_tags_totals(row)
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('BEGIN')
        cur.execute('INSERT INTO stock_updates (item, a_grade_qty, a_grade_unit, pcs_a_grade, b_grade_qty, b_grade_unit, '
                    'pcs_b_grade, c_grade_qty, c_grade_unit, pcs_c_grade, ungraded_qty, ungraded_unit, pcs_ungraded, '
                    "dump_qty, dump_unit, pcs_dump, date) VALUES (?, ?, 'Kg', ?, ?, 'Kg', ?, ?, 'Kg', ?, ?, 'Kg', ?, ?, 'Kg', ?, ?)",
                    (item, *t['a_grade'], *t['b_grade'], *t['c_grade'], *t['ungraded'], *t['dump'], day))
        rep = _compute_admin_report(conn, item, rdate, keep_kg=True)
        conn.rollback()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return None
    finally:
        conn.close()
    if not rep or rep.get('needs_weight') or not rep.get('stock_today') and not rep.get('stock_today_pcs'):
        return None  # no opening stock that day / weight missing: gap not known
    gap = _num(rep.get('check_stock'))
    return {'item': rep.get('item') or item, 'report_date': rdate, 'stock_date': day, 'gap_kg': round(gap, 2),
            'opening_kg': rep.get('stock_today'), 'total_quantity_kg': rep.get('total_quantity'),
            'total_sales_kg': rep.get('total_sales'), 'closing_kg': rep.get('stock_next_day'),
            'limit_kg': _STOCK_GAP_LIMIT_KG}


@app.before_request
def _enforce_stock_gap():
    """Next day's stock of an item whose check stock for the previous control date
    would be more than +-30 kg out: only with the Admin password (X-Admin-Key)."""
    if not _STOCK_GAP_LOCK_ON or request.method != 'POST' or request.path.rstrip('/') != '/insert_stock_update':
        return None
    row = request.get_json(silent=True)
    if not isinstance(row, dict):
        return None
    key = request.headers.get('X-Admin-Key') or row.get('admin_password')
    if key and _check_admin_key(key):
        return None
    g_ = _stock_gap_check(row)
    if not g_ or abs(g_['gap_kg']) <= _STOCK_GAP_LIMIT_KG:
        return None
    side = 'more' if g_['gap_kg'] > 0 else 'less'
    msg = (f"{g_['item']}: with this stock, check stock for control date {g_['report_date']} is "
           f"{g_['gap_kg']:+.2f} kg (limit +-{_STOCK_GAP_LIMIT_KG:.0f} kg) - stock is {abs(g_['gap_kg']):.2f} kg {('less' if side == 'more' else 'more')} "
           f"than opening + purchase - sales. Check the entries of {g_['report_date']} and this stock count. "
           "Saving it needs the Admin password.")
    return jsonify({'success': False, 'stock_gap_locked': True, 'message': msg, 'error': msg, **g_}), 403


@app.route('/stock_gap/check', methods=['POST'])
def stock_gap_check():
    """Same payload as /insert_stock_update -> the check stock gap it would give (nothing is saved)."""
    g_ = _stock_gap_check(request.get_json(silent=True) or {})
    if not g_:
        return jsonify({'success': True, 'known': False, 'locked': False})
    return jsonify({'success': True, 'known': True, 'locked': abs(g_['gap_kg']) > _STOCK_GAP_LIMIT_KG, **g_})


# ---------- SO / PO: item names only from the item list ----------
_ITEM_LIST_ENDPOINTS = {
    '/insert_generated_po': None, '/update_po_item': 'generated_pos',
    '/insert_generated_so': None, '/add_so_items': None, '/update_so_item': 'so_items',
    '/insert_stock_update': None,
}
_ITEM_FIELD = {'/insert_stock_update': 'item'}  # others: item_name


@app.before_request
def _enforce_listed_items():
    """SO and PO lines must use an item from the Admin item list. Spelling / case /
    known wrong spellings are changed to the listed name; a name that is not in
    the list is refused (new items are added by Admin). An old line whose
    item name is sent back unchanged can still be edited."""
    if request.method not in ('POST', 'PUT'):
        return None
    ep = request.path.rstrip('/')
    if ep not in _ITEM_LIST_ENDPOINTS:
        return None
    payload = request.get_json(silent=True)
    if not isinstance(payload, (dict, list)):
        return None
    rows = []
    field = _ITEM_FIELD.get(ep, 'item_name')

    def walk(o, depth=0):
        if depth > 3:
            return
        if isinstance(o, dict):
            if field in o:
                rows.append(o)
            for v in o.values():
                if isinstance(v, (dict, list)):
                    walk(v, depth + 1)
        elif isinstance(o, list):
            for v in o:
                walk(v, depth + 1)
    walk(payload)
    if not rows:
        return None
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        table = _ITEM_LIST_ENDPOINTS[ep]
        bad = []
        for r in rows:
            name = r.get(field)
            listed = _resolve_item(name, canon, aliases)
            if listed:
                r[field] = listed
                continue
            if table and r.get('id') not in (None, ''):
                cur.execute(f'SELECT item_name FROM {table} WHERE id = ?', (r.get('id'),))
                old = cur.fetchone()
                if old and _norm_item(old[0]) == _norm_item(name):
                    continue  # old line, item not changed
            bad.append(str(name or '').strip() or '(empty)')
    finally:
        conn.close()
    if bad:
        msg = (f"Item {', '.join(sorted(set(bad)))} is not in the item list. Pick the item from the list - "
               "new items are added by Admin (Admin > items).")
        return jsonify({'success': False, 'error': msg, 'message': msg, 'item_not_listed': True}), 400
    return None


def _si_product_item(name, canon, aliases):
    """Sales Report product name -> app item, e.g. 'Papaya - 1pc (0.8kg - 1.4kg) | Organically Grown' -> Papaya."""
    s = str(name or '').strip()
    if not s:
        return None
    r = _resolve_item(s, canon, aliases)
    if r:
        return r
    cands = []
    for part in _re.split(r'\s*\|\s*|\s+-\s*|\s*,\s*|\(', s):
        p = part.strip()
        if p:
            cands.append(p)
    for p in list(cands):
        cut = _re.sub(r'(?i)\b(organically grown|organic|chemical free|mini|fresh|premium)\b', ' ', p)
        cut = _re.sub(r'(?i)\b\d+(\.\d+)?\s*(kg|g|gm|gms|pc|pcs|ml|l)\b', ' ', cut)
        cut = _re.sub(r'\s+', ' ', cut).strip(' -')
        if cut:
            cands.append(cut)
    for p in cands:
        r = _resolve_item(p, canon, aliases)
        if r:
            return r
    # item names (and their other spellings) found as whole words in the product name
    words = ' ' + _re.sub(r'[^a-z0-9]+', ' ', s.lower()) + ' '
    names = list(canon.items())
    if isinstance(aliases, dict):
        names += [(k, v) for k, v in aliases.items() if isinstance(v, str)]
    found = []
    for k, nm in names:
        kk = _re.sub(r'[^a-z0-9]+', ' ', str(k).lower()).strip()
        if len(kk) >= 3 and f' {kk} ' in words:
            found.append((kk, nm))
    if not found:
        return None
    found.sort(key=lambda x: -len(x[0]))
    best = found[0]
    # the fruit is the last word of the name ('Shimla Apple' is an apple, not Shimla mirch):
    # a one-word match that is only a place / variety word loses to the head word's item
    head_part = _re.split(r'\s*\|\s*|\s+-\s*|\s*,\s*|\(', s)[0]
    head_part = _re.sub(r'(?i)\b(organically grown|organic|chemical free|residue free|mini|fresh|premium|b grade|grade)\b', ' ', head_part)
    hw = _re.sub(r'[^a-z0-9]+', ' ', head_part.lower()).split()
    head = hw[-1] if hw else ''
    if head and head not in ('mirch', 'mirchi', 'chilli', 'chili') and head not in best[0].split() and ' ' not in best[0]:
        for kk, nm in found:
            if head in kk.split():
                return nm
    return best[1]


def _si_pack_kg(name):
    """Pack weight written in a product name ('Sweet Potato - 500gm' -> 0.5, 'Sweet Lime -1kg' -> 1.0)."""
    s = str(name or '')
    if _re.search(r'(?i)\d\s*(kg|g|gm|gms)?\s*-\s*\d+(\.\d+)?\s*(kg|g|gm|gms)\b', s):
        return None  # a weight range of one piece ('1pc (0.8kg - 1.4kg)'), not a pack weight
    m = _re.search(r'(?i)(\d+(?:\.\d+)?)\s*(kg|kgs|g|gm|gms|gram|grams)\b', s)
    if not m:
        return None
    v = float(m.group(1))
    return v if m.group(2).lower().startswith('k') else v / 1000.0


# ---------- Item profit from the Sales Report ----------
def _setup_client_unit_weights():
    conn = _report_conn()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS client_unit_weights (
            client_key TEXT, client_name TEXT, product_key TEXT, product_name TEXT, item_name TEXT,
            unit TEXT, kg_per_unit REAL, updated_at TEXT, PRIMARY KEY (client_key, product_key, unit))''')
        conn.commit()
    finally:
        conn.close()


def _ip_lines(cur, start, end, with_lot=False):
    """Sales Report lines of the period matched to items:
    (item, is_pcs, client, client_key, product_key, product_name, qty, unit, amount, control_date, needs_weight)
    needs_weight: the line is in pieces / units for an item counted in kg (or in kg for an
    item counted in pieces) - a weight per piece / unit is needed to convert it."""
    canon, aliases = _load_item_catalog(cur)
    cur.execute('SELECT product_key, item_name FROM gpm_product_map')
    pmap = {k: i for k, i in cur.fetchall()}
    cur.execute("SELECT l.product_key, l.product_name, l.qty, l.unit, l.amount, l.control_date, COALESCE(l.party, i.party), "
                f"{'l.lot_no' if with_lot else 'NULL'} "
                "FROM gpm_report_lines l LEFT JOIN gpm_report_invoices i ON i.report_type = 'sales' "
                "AND i.invoice_no = l.invoice_no AND i.control_date = l.control_date "
                "WHERE l.report_type = 'sales' AND l.control_date BETWEEN ? AND ?", (start, end))
    by_name, pcs_cache, out, unmatched = {}, {}, [], {}
    for key, pname, q, unit, amt, d, party, lot in cur.fetchall():
        item = pmap.get(key)
        item = _resolve_item(item, canon, aliases) if item else None
        if not item:
            if pname not in by_name:
                by_name[pname] = _si_product_item(pname, canon, aliases)
            item = by_name[pname]
        if not item:
            u = unmatched.setdefault(str(pname or key), [0, 0.0])
            u[0] += 1
            u[1] += _num(amt)
            continue
        if item not in pcs_cache:
            pcs_cache[item] = _is_pcs_item(item)
        is_pcs = pcs_cache[item]
        fam, _f = _unit_family(unit)
        needs = q is not None and ((fam == 'weight') == is_pcs)
        client = str(party or '').strip()
        row = (item, is_pcs, client, _client_norm(client), key, pname, q, unit, amt, d, needs)
        out.append(row + (lot,) if with_lot else row)
    return out, unmatched, aliases


# ---------- Tag profitability: each purchase lot (item tag) from arrival until it is finished ----------
def _setup_tag_profit():
    conn = _report_conn()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS tag_sell_rates (
            item_key TEXT, item_name TEXT, date TEXT, rate REAL, updated_at TEXT, PRIMARY KEY (item_key, date))''')
        conn.commit()
    finally:
        conn.close()


def _tag_norm(t):
    return str(t or '').strip().lower()


def _to_item_unit(q, u, p, is_pcs, w):
    """(qty, unit, pcs) of an entry -> quantity in the item's unit (kg, or pcs for items counted in pieces)."""
    q, p = _num(q), _num(p)
    fam, f = _unit_family(u)
    if fam == 'count' or _is_pcs_unit(u):
        p, q = (q if q > 0 else p), 0.0
        kg = 0.0
    else:
        kg = q * (f if fam == 'weight' else 1.0) if q > 0 else 0.0
    if is_pcs:
        return p if p > 0 else (kg / w if w and kg > 0 else 0.0)
    return kg if kg > 0 else (p * w if w and p > 0 else 0.0)


def _tp_sales_rates(cur, start, end, settings):
    """From the Sales Report: {(item, day): [value, qty]} (qty in the item's unit) and the
    exact lines of a lot {(item, tag_norm, day): [value, qty]} (Lot No. = item tag)."""
    lines, _unm, _al = _ip_lines(cur, start, end, with_lot=True)
    saved = _ip_saved_weights(cur)
    daily, lots, w_cache = {}, {}, {}
    for line in lines:
        item, is_pcs, client, ck, key, pname, q, unit, amt, d, needs, lot = line
        if q is None:
            continue  # credit note
        fam, f = _unit_family(unit)
        if not needs:
            qty = _num(q) * f if fam == 'weight' else _num(q)
        else:
            w, _src = _ip_weight(saved, settings, cur, line[:11], w_cache)
            if not w:
                continue
            qty = (_num(q) * f / w) if is_pcs else (_num(q) * w)
        if qty <= 0:
            continue
        x = daily.setdefault((item, d), [0.0, 0.0])
        x[0] += _num(amt)
        x[1] += qty
        if lot not in (None, ''):
            y = lots.setdefault((item, _tag_norm(lot), d), [0.0, 0.0])
            y[0] += _num(amt)
            y[1] += qty
    return daily, lots


def _tag_profit_compute(start, end, item_filter=None, rates_only=False):
    """Lots (purchase entries with an item tag) arriving with CTRL date start..end, followed
    through the stock updates until they are finished (or the last stock update):
      out between two stock counts = tag stock before + arrivals - tag stock after
      dumped  = dump entries with the tag, else the dump grade of the tag that went
      B grade = B grade / mandi entries with the tag, else the B + C grade of the tag that went
      sold    = the rest
    Sold value: Sales Report lines whose Lot No. is the tag (exact), the rest at the selling
    rate of the item for those days - rate typed in (Tag Profitability rates) > the day's
    average from the Sales Report. B grade at its entry value, else the B grade rate.
    Profit kept = sold + B grade + stock left (at cost) - cost of the lot."""
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        settings = _item_settings_map(cur)
        today = _ist_now().strftime('%Y-%m-%d')
        cur.execute("SELECT item, item_tag, vendor, po_number, COALESCE(NULLIF(ctrl_date, ''), date), qty_accept, unit_accept, "
                    "pcs_accept, qty_receive, unit_receive, pcs_receive, rate, total_amount, amount_of_accepted FROM purchases "
                    "WHERE item_tag IS NOT NULL AND TRIM(item_tag) <> '' AND COALESCE(NULLIF(ctrl_date, ''), date) BETWEEN ? AND ?",
                    (start, end))
        lots = {}
        for (item, tag, vendor, po, d, qa, ua, pa, qr, ur, pr, rate, tot, aoa) in cur.fetchall():
            n = _resolve_item(item, canon, aliases) or str(item or '').strip()
            if item_filter and _norm_item(n) != _norm_item(item_filter):
                continue
            L = lots.setdefault((n, _tag_norm(tag)), {'item': n, 'tag': str(tag).strip(), 'vendors': set(), 'pos': set(),
                                                      'arrivals': [], 'cost': 0.0, 'qty_in': 0.0})
            d = str(d or '')[:10]
            is_pcs = _is_pcs_item(n)
            w = _weight_on(cur, n, d, settings)
            if _num(qa) > 0 or _num(pa) > 0:
                q = _to_item_unit(qa, ua, pa, is_pcs, w)
            else:
                q = _to_item_unit(qr, ur, pr, is_pcs, w)  # accepted not entered yet
            cost = _num(tot) if _num(tot) > 0 else (_num(aoa) if _num(aoa) > 0 else _num(rate) * _num(qa or qr))
            L['arrivals'].append((d, q))
            L['qty_in'] += q
            L['cost'] += cost
            if vendor:
                L['vendors'].add(str(vendor).strip())
            if po:
                L['pos'].add(str(po).strip())
        if not lots:
            return {'start': start, 'end': end, 'lots': [], 'rates_needed': [], 'vendors': [], 'totals': {}, 'flags': [
                {'code': 'no_lots', 'message': 'No purchase entries with an item tag in these dates'}]}
        items = sorted({k[0] for k in lots})
        first = min(a[0] for L in lots.values() for a in L['arrivals'])
        sr_daily, sr_lots = _tp_sales_rates(cur, first, today, settings)
        cur.execute('SELECT item_key, date, rate FROM tag_sell_rates')
        typed = {(k, d): r for k, d, r in cur.fetchall() if r is not None}
        # stock of each tag per stock date
        stock = {}   # item -> {date: {tag_norm: [au, bc, dump]}}
        for n in items:
            keys = sorted(_keys_for_item(n, aliases))
            is_pcs = _is_pcs_item(n)
            ph = ','.join('?' * len(keys))
            cur.execute(f"SELECT date, a_grade_tags, b_grade_tags, c_grade_tags, ungraded_tags, dump_tags FROM stock_updates "
                        f"WHERE norm_item(item) IN ({ph}) AND date >= ?", (*keys, first))
            per = stock.setdefault(n, {})
            for d, *raws in cur.fetchall():
                d = str(d)[:10]
                day = per.setdefault(d, {})
                w = _weight_on(cur, n, d, settings)
                for gi, raw in enumerate(raws):
                    try:
                        lst = json.loads(raw) if isinstance(raw, str) and raw.strip() else []
                    except ValueError:
                        lst = []
                    for e in lst if isinstance(lst, list) else []:
                        if not isinstance(e, dict) or not str(e.get('tag') or '').strip():
                            continue
                        q = _to_item_unit(e.get('qty'), 'Kg', e.get('pcs'), is_pcs, w)
                        cls = 0 if gi in (0, 3) else (1 if gi in (1, 2) else 2)  # A/ungraded, B/C, dump
                        day.setdefault(_tag_norm(e['tag']), [0.0, 0.0, 0.0])[cls] += q
        # entries made with a tag
        tagged = {}  # (item, tag_norm, kind) -> [(date, qty, value)]
        for table, kind, cols in (('sales', 'sold', 'item, item_tag, quantity, unit, pcs, date, total_value'),
                                  ('b_grade_sales', 'b', 'item, item_tag, quantity, unit, pcs, date, total_value'),
                                  ('mandi_resales', 'mandi', 'item, item_tag, quantity, unit, pcs, date, NULL'),
                                  ('dump_sales', 'dump', 'item, item_tag, quantity, unit, pcs, date, NULL')):
            try:
                cur.execute(f"SELECT {cols} FROM {table} WHERE item_tag IS NOT NULL AND TRIM(item_tag) <> '' AND date >= ?", (first,))
            except sqlite3.OperationalError:
                continue
            for item, tag, q, u, p, d, v in cur.fetchall():
                n = _resolve_item(item, canon, aliases)
                if (n, _tag_norm(tag)) not in lots:
                    continue
                d = str(d or '')[:10]
                qq = _to_item_unit(q, u, p, _is_pcs_item(n), _weight_on(cur, n, d, settings))
                tagged.setdefault((n, _tag_norm(tag), kind), []).append((d, qq, _num(v)))
        try:
            cur.execute('SELECT item_key, mandi_rate FROM bgrade_rates')
            mandi_rates = {k: r for k, r in cur.fetchall() if r}
        except sqlite3.OperationalError:
            mandi_rates = {}

        def in_range(entries, lo, hi):
            q = v = 0.0
            for d, qq, vv in entries:
                if lo <= d <= hi:
                    q += qq
                    v += vv
            return q, v

        needed, out_lots = {}, []
        for (n, tg), L in sorted(lots.items(), key=lambda kv: (min(a[0] for a in kv[1]['arrivals']), kv[0])):
            is_pcs = _is_pcs_item(n)
            unit = 'pcs' if is_pcs else 'kg'
            c0 = min(a[0] for a in L['arrivals'])
            dates = sorted(d for d in stock.get(n, {}) if d > c0)
            prev_date, prev = c0, [0.0, 0.0, 0.0]
            tot = {'sold': 0.0, 'b': 0.0, 'dump': 0.0, 'sold_value': 0.0, 'b_value': 0.0, 'exact_qty': 0.0,
                   'typed_qty': 0.0, 'avg_qty': 0.0, 'unpriced_qty': 0.0, 'gain': 0.0}
            days, finished = [], None
            unit_cost = L['cost'] / L['qty_in'] if L['qty_in'] else 0.0
            for x in dates:
                lo, hi = prev_date, _shift_date(x, -1)
                arr = sum(q for d, q in L['arrivals'] if lo <= d <= hi)
                now = stock[n][x].get(tg, [0.0, 0.0, 0.0])
                out = sum(prev) + arr - sum(now)
                if out < 0:
                    tot['gain'] += -out
                    out = 0.0
                td_q, _ = in_range(tagged.get((n, tg, 'dump'), []), lo, hi)
                dumped = td_q if td_q > 0 else max(0.0, prev[2] - now[2])
                tb_q, tb_v = in_range(tagged.get((n, tg, 'b'), []), lo, hi)
                tm_q, _ = in_range(tagged.get((n, tg, 'mandi'), []), lo, hi)
                b_q = tb_q + tm_q if (tb_q + tm_q) > 0 else max(0.0, prev[1] - now[1])
                dumped = min(dumped, out)
                b_q = min(b_q, out - dumped)
                sold = out - dumped - b_q
                # sold value: exact Lot No. lines, then the item's rate for those days
                ex_q = ex_v = 0.0
                d_ = lo
                while d_ <= hi:
                    e = sr_lots.get((n, tg, d_))
                    if e:
                        ex_v += e[0]
                        ex_q += e[1]
                    d_ = _shift_date(d_, 1)
                if ex_q > sold + 1e-6:
                    # Lot No. lines bill more than the tag's stock went down: stock counts decide the quantity,
                    # the billed rate of the lot is kept
                    tot['lot_more'] = tot.get('lot_more', 0.0) + (ex_q - sold)
                    ex_v = ex_v * (sold / ex_q) if ex_q else 0.0
                    ex_q = sold
                rest = max(0.0, sold - ex_q)
                rate, how = None, None
                k = _norm_item(n)
                t_days = [d for d in _date_range(lo, hi) if (k, d) in typed]
                if t_days:
                    rate, how = sum(typed[(k, d)] for d in t_days) / len(t_days), 'typed'
                else:
                    vq = [sr_daily[(n, d)] for d in _date_range(lo, hi) if (n, d) in sr_daily]
                    if vq and sum(q for _v, q in vq) > 0:
                        rate, how = sum(v for v, _q in vq) / sum(q for _v, q in vq), 'Sales Report average'
                if rest > 0:
                    for d in _date_range(lo, hi):
                        r = needed.setdefault((n, d), {'item': n, 'date': d, 'unit': unit, 'qty': 0.0,
                                                       'typed': typed.get((k, d)),
                                                       'average': (round(sr_daily[(n, d)][0] / sr_daily[(n, d)][1], 2)
                                                                   if (n, d) in sr_daily and sr_daily[(n, d)][1] else None)})
                        r['qty'] += rest / max(1, len(_date_range(lo, hi)))
                sold_value = ex_v + (rest * rate if rate is not None else 0.0)
                if rest > 0:
                    if rate is None:
                        tot['unpriced_qty'] += rest
                    elif how == 'typed':
                        tot['typed_qty'] += rest
                    else:
                        tot['avg_qty'] += rest
                # B grade / mandi value: entry value, else the B grade rate per kg
                b_value = tb_v
                left_b = b_q - (tb_q if tb_v > 0 else 0.0)
                if left_b > 0:
                    w = _weight_on(cur, n, hi, settings)
                    br = _gpm_b_rate(cur, n, sorted(_keys_for_item(n, aliases)), x, w)
                    mr = mandi_rates.get(k)
                    per_kg = (br['rate'] if br else None) if not (tm_q > 0 and mr) else mr
                    if per_kg:
                        b_value += left_b * (per_kg * w if is_pcs and w else (per_kg if not is_pcs else 0.0))
                tot['sold'] += sold
                tot['b'] += b_q
                tot['dump'] += dumped
                tot['sold_value'] += sold_value
                tot['b_value'] += b_value
                tot['exact_qty'] += min(ex_q, sold)
                days.append({'from': lo, 'to': hi, 'stock_before': round(sum(prev), 3), 'arrived': round(arr, 3),
                             'stock_after': round(sum(now), 3), 'sold': round(sold, 3), 'b_grade': round(b_q, 3),
                             'dumped': round(dumped, 3), 'rate': round(rate, 2) if rate is not None else None,
                             'rate_from': how, 'exact_qty': round(ex_q, 3), 'sold_value': round(sold_value, 2),
                             'b_value': round(b_value, 2)})
                prev, prev_date = now, x
                if sum(now) <= 1e-6 and not any(d >= x for d, _q in L['arrivals']):
                    finished = hi
                    break
            if rates_only:
                continue
            left = sum(prev) if finished is None else 0.0
            left_value = left * unit_cost
            revenue = tot['sold_value'] + tot['b_value']
            profit = revenue + left_value - L['cost']
            accounted = tot['sold'] + tot['b'] + tot['dump'] + left
            out_lots.append({
                'item': n, 'tag': L['tag'], 'unit': unit, 'vendor': ', '.join(sorted(L['vendors'])), 'po': ', '.join(sorted(L['pos'])),
                'arrived': c0, 'qty_in': round(L['qty_in'], 3), 'cost': round(L['cost'], 2), 'cost_per_unit': round(unit_cost, 2),
                'sold': round(tot['sold'], 3), 'sold_value': round(tot['sold_value'], 2),
                'avg_sale_rate': round(tot['sold_value'] / tot['sold'], 2) if tot['sold'] else None,
                'b_grade': round(tot['b'], 3), 'b_value': round(tot['b_value'], 2), 'dumped': round(tot['dump'], 3),
                'left': round(left, 3), 'left_value': round(left_value, 2),
                'unaccounted': round(L['qty_in'] - accounted, 3), 'gain': round(tot['gain'], 3),
                'revenue': round(revenue, 2), 'profit': round(profit, 2),
                'margin_percent': round(profit / L['cost'] * 100, 2) if L['cost'] else None,
                'status': 'finished' if finished else ('in stock' if dates else 'no stock update yet'),
                'finished_on': finished, 'days_to_clear': (len(_date_range(c0, finished)) if finished else None),
                'lot_no_more_than_stock': round(tot.get('lot_more', 0.0), 3),
                'exact_qty': round(tot['exact_qty'], 3), 'typed_qty': round(tot['typed_qty'], 3),
                'average_qty': round(tot['avg_qty'], 3), 'unpriced_qty': round(tot['unpriced_qty'], 3),
                'periods': days})
        rates_needed = sorted(needed.values(), key=lambda r: (r['item'].lower(), r['date']))
        for r in rates_needed:
            r['qty'] = round(r['qty'], 3)
        if rates_only:
            return {'start': start, 'end': end, 'rates_needed': rates_needed}
        vend = {}
        for l in out_lots:
            v = vend.setdefault(l['vendor'] or '(no vendor)', {'vendor': l['vendor'] or '(no vendor)', 'lots': 0, 'cost': 0.0,
                                                              'profit': 0.0, 'dumped_cost': 0.0})
            v['lots'] += 1
            v['cost'] += l['cost']
            v['profit'] += l['profit']
            v['dumped_cost'] += l['dumped'] * l['cost_per_unit']
        vendors = sorted(({**v, 'cost': round(v['cost'], 2), 'profit': round(v['profit'], 2),
                           'dumped_cost': round(v['dumped_cost'], 2),
                           'margin_percent': round(v['profit'] / v['cost'] * 100, 2) if v['cost'] else None}
                          for v in vend.values()), key=lambda v: -v['profit'])
        cost = sum(l['cost'] for l in out_lots)
        profit = sum(l['profit'] for l in out_lots)
        flags = []
        unpriced = [r for r in rates_needed if r['typed'] is None and r['average'] is None]
        if unpriced:
            flags.append({'code': 'rate_missing', 'message': f'{len(unpriced)} item-day(s) have no selling rate (no Sales Report, '
                          'none typed) - their sold quantity is valued at 0. Enter them in the rates screen.'})
        more = [l for l in out_lots if l['lot_no_more_than_stock'] > 0]
        if more:
            flags.append({'code': 'lot_no_more', 'message': f'{len(more)} lot(s): Sales Report Lot No. lines bill more than the '
                          'tag stock went down (e.g. ' + ', '.join(f"{l['item']} {l['tag']}" for l in more[:3]) +
                          ') - check the tag in the stock counts / Lot No.'})
        if any(l['status'] == 'no stock update yet' for l in out_lots):
            flags.append({'code': 'no_stock_yet', 'message': 'Some lots have no stock update after arrival yet'})
        if sr_lots:
            flags.append({'code': 'lot_no_used', 'message': f'Sales Report lines with a Lot No. used as exact sales of {len({(k[0], k[1]) for k in sr_lots})} lot(s)'})
        return {'start': start, 'end': end, 'lots': out_lots, 'vendors': vendors, 'rates_needed': rates_needed,
                'totals': {'lots': len(out_lots), 'cost': round(cost, 2), 'profit': round(profit, 2),
                           'margin_percent': round(profit / cost * 100, 2) if cost else None,
                           'finished': sum(1 for l in out_lots if l['status'] == 'finished')},
                'flags': flags}
    finally:
        conn.close()


def _tag_profit_args():
    start = _to_iso_date(request.args.get('start') or '')
    end = _to_iso_date(request.args.get('end') or request.args.get('start') or '')
    if not start or not end:
        return None, None
    return (start, end) if start <= end else (end, start)


@app.route('/tag_profit', methods=['GET'])
def tag_profit():
    """?start&end (lot arrival CTRL dates)&item=<optional>"""
    start, end = _tag_profit_args()
    if not start:
        return jsonify({'success': False, 'message': 'start and end dates are needed (yyyy-MM-dd)'}), 400
    return jsonify({'success': True, **_tag_profit_compute(start, end, request.args.get('item') or None)})


@app.route('/tag_profit/rates', methods=['GET', 'POST'])
def tag_profit_rates():
    """GET ?start&end -> item + day selling rates the report will use (typed / Sales Report
    average / missing), shown before the report. POST {"rows": [{"item", "date", "rate"}]} saves
    typed rates (blank = removed, the Sales Report average is used again)."""
    if request.method == 'POST':
        conn = _report_conn()
        try:
            cur = conn.cursor()
            canon, aliases = _load_item_catalog(cur)
            now = _ist_now().isoformat(timespec='seconds')
            n_ = 0
            for r in (request.get_json(silent=True) or {}).get('rows') or []:
                n = _resolve_item(r.get('item'), canon, aliases)
                d = _to_iso_date(r.get('date'))
                if not n or not d:
                    continue
                if r.get('rate') in (None, '') or _num(r.get('rate')) <= 0:
                    cur.execute('DELETE FROM tag_sell_rates WHERE item_key = ? AND date = ?', (_norm_item(n), d))
                    continue
                cur.execute('INSERT OR REPLACE INTO tag_sell_rates (item_key, item_name, date, rate, updated_at) VALUES (?,?,?,?,?)',
                            (_norm_item(n), n, d, _num(r.get('rate')), now))
                n_ += 1
            conn.commit()
            return jsonify({'success': True, 'saved': n_})
        finally:
            conn.close()
    start, end = _tag_profit_args()
    if not start:
        return jsonify({'success': False, 'message': 'start and end dates are needed (yyyy-MM-dd)'}), 400
    r = _tag_profit_compute(start, end, request.args.get('item') or None, rates_only=True)
    return jsonify({'success': True, 'rows': r['rates_needed'],
                    'missing': sum(1 for x in r['rates_needed'] if x['typed'] is None and x['average'] is None)})


@app.route('/tag_profit/export', methods=['GET'])
def tag_profit_export():
    start, end = _tag_profit_args()
    if not start:
        return jsonify({'success': False, 'message': 'start and end dates are needed (yyyy-MM-dd)'}), 400
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
    except ImportError:
        return jsonify({'success': False, 'message': 'The server needs the openpyxl package: pip install openpyxl'}), 500
    import io as _io
    from flask import send_file
    r = _tag_profit_compute(start, end, request.args.get('item') or None)
    wb = Workbook()
    bold, fill = Font(bold=True), PatternFill('solid', fgColor='DDE3F0')

    def sheet(title, headers, rows, first=False):
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        ws.append(headers)
        for c in ws[1]:
            c.font, c.fill = bold, fill
        for row in rows:
            ws.append(row)
        for col in ws.columns:
            width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 45)
        ws.freeze_panes = 'A2'
    sheet('Lots', ['Item', 'Tag', 'Vendor', 'PO', 'Arrived', 'Unit', 'Qty in', 'Cost', 'Cost / unit', 'Sold', 'Sold value',
                   'Avg sale rate', 'B grade', 'B grade value', 'Dumped', 'Left', 'Left value (cost)', 'Unaccounted',
                   'Profit kept', 'Margin %', 'Status', 'Finished on', 'Days to clear', 'Exact (Lot No.) qty',
                   'Typed-rate qty', 'Average-rate qty', 'No-rate qty'],
          [[l['item'], l['tag'], l['vendor'], l['po'], l['arrived'], l['unit'], l['qty_in'], l['cost'], l['cost_per_unit'],
            l['sold'], l['sold_value'], l['avg_sale_rate'], l['b_grade'], l['b_value'], l['dumped'], l['left'], l['left_value'],
            l['unaccounted'], l['profit'], l['margin_percent'], l['status'], l['finished_on'], l['days_to_clear'],
            l['exact_qty'], l['typed_qty'], l['average_qty'], l['unpriced_qty']] for l in r['lots']], first=True)
    sheet('Vendors', ['Vendor', 'Lots', 'Cost', 'Profit kept', 'Margin %', 'Cost of dumped qty'],
          [[v['vendor'], v['lots'], v['cost'], v['profit'], v['margin_percent'], v['dumped_cost']] for v in r.get('vendors', [])])
    sheet('Lot days', ['Item', 'Tag', 'From', 'To', 'Stock before', 'Arrived', 'Stock after', 'Sold', 'B grade', 'Dumped',
                       'Rate', 'Rate from', 'Exact qty', 'Sold value', 'B grade value'],
          [[l['item'], l['tag'], p['from'], p['to'], p['stock_before'], p['arrived'], p['stock_after'], p['sold'], p['b_grade'],
            p['dumped'], p['rate'], p['rate_from'], p['exact_qty'], p['sold_value'], p['b_value']]
           for l in r['lots'] for p in l['periods']])
    buf = _io.BytesIO()
    wb.save(buf)
    return send_file(_io.BytesIO(buf.getvalue()), as_attachment=True, download_name=f'TAG_PROFIT_{start}_to_{end}.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


# ---------- Receivables: billed (Sales Report) - paid (bank statement), client-wise ----------
def _setup_receivables():
    conn = _report_conn()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS rcv_clients (
            name TEXT PRIMARY KEY, added_at TEXT, active INTEGER DEFAULT 1)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS rcv_party_map (
            party_key TEXT PRIMARY KEY, party_name TEXT, client_name TEXT, updated_at TEXT)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS rcv_payer_map (
            pattern TEXT PRIMARY KEY, client_name TEXT, updated_at TEXT)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS rcv_bank_uploads (
            id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT, account_no TEXT, period_from TEXT,
            period_to TEXT, uploaded_at TEXT, rows INTEGER, deposits INTEGER)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS rcv_bank_txns (
            txn_key TEXT PRIMARY KEY, txn_id TEXT, txn_date TEXT, remarks TEXT, deposit REAL,
            withdrawal REAL, balance TEXT, account_no TEXT, upload_id INTEGER)''')
        conn.execute('CREATE INDEX IF NOT EXISTS ix_rcv_bank_date ON rcv_bank_txns (txn_date)')
        conn.execute('''CREATE TABLE IF NOT EXISTS rcv_balances (
            client_name TEXT, as_of TEXT, outstanding REAL, kind TEXT, base_date TEXT, base_amount REAL,
            billed REAL, paid REAL, saved_at TEXT, PRIMARY KEY (client_name, as_of))''')
        conn.commit()
    finally:
        conn.close()


def _rcv_key(s):
    return ' '.join(_re.sub(r'[^a-z0-9]+', ' ', str(s or '').lower()).split())


def _rcv_payer(remarks):
    """Payer of a bank deposit from its remarks -> (suggested pattern, label).
    NEFT/RTGS: the sender name; IMPS: the name part; UPI: the UPI id; else the text without numbers."""
    r = str(remarks or '').strip()
    up = r.upper()
    parts = [p.strip() for p in _re.split(r'[-/]', r)]
    if up.startswith(('NEFT', 'RTGS')) and len(parts) >= 3:
        name = parts[2]
        return name.upper(), f'{parts[0].upper()} from {name}'
    if up.startswith(('MMT/IMPS', 'IMPS')):
        segs = [p for p in r.split('/') if p.strip()]
        name = next((s for s in segs[2:] if _re.search(r'[A-Za-z]{3,}', s) and not s.upper().startswith('IMPS')), None)
        if name:
            return name.strip().upper(), f'IMPS from {name.strip()}'
    if up.startswith('UPI/'):
        segs = r.split('/')
        vpa = segs[3].strip() if len(segs) > 3 else ''
        note = segs[2].strip() if len(segs) > 2 else ''
        bank = segs[4].strip() if len(segs) > 4 else ''
        if vpa:
            return vpa.upper(), f'UPI {vpa} {note} {bank}'.strip()
    txt = _re.sub(r'\d+', ' ', up)
    txt = ' '.join(_re.sub(r'[^A-Z ]+', ' ', txt).split())
    return (txt[:40] or up[:40]), r[:80]


def _rcv_amount(v):
    if v is None:
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(',', '')
    neg = s.endswith(('Dr', 'DR')) or s.startswith('-')
    s = _re.sub(r'[^0-9.]', '', s)
    try:
        x = float(s) if s else 0.0
    except ValueError:
        x = 0.0
    return -x if neg else x


def _rcv_date(v):
    if v is None or v == '':
        return None
    if hasattr(v, 'strftime'):
        return v.strftime('%Y-%m-%d')
    s = str(v).strip()[:11]
    for fmt in ('%d/%b/%Y', '%d-%b-%Y', '%d/%m/%Y', '%d-%m-%Y', '%Y-%m-%d', '%d %b %Y', '%d/%m/%y', '%d-%m-%y'):
        try:
            return datetime.strptime(s.strip(), fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return _to_iso_date(s)


def _rcv_bank_upload(raw, filename):
    """Bank statement (Excel): deposits saved (the same transaction uploaded again is kept once)."""
    import io as _io
    import hashlib
    from openpyxl import load_workbook
    wb = load_workbook(_io.BytesIO(raw), data_only=True)
    account, p_from, p_to = None, None, None
    txns = []
    for ws in wb.worksheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        hdr_i = None
        for i, r in enumerate(rows[:60]):
            cells = [str(v or '').strip().lower() for v in r]
            joined = ' | '.join(cells)
            for j, c in enumerate(cells):
                if c.startswith('a/c no') or c.startswith('account no') or c.startswith('account number'):
                    nxt = next((str(x).strip() for x in r[j + 1:] if x not in (None, '')), None)
                    account = account or nxt
            m = _re.search(r'from\s+(\d{1,2}[/-]\w{2,3}[/-]\d{2,4})\s+to\s+(\d{1,2}[/-]\w{2,3}[/-]\d{2,4})', joined)
            if m:
                p_from, p_to = _rcv_date(m.group(1)), _rcv_date(m.group(2))
            if hdr_i is None and any(('deposit' in c or 'credit' in c) for c in cells) and \
                    any(('remark' in c or 'narration' in c or 'description' in c or 'particular' in c) for c in cells):
                hdr_i = i
        if hdr_i is None:
            continue
        h = [str(v or '').strip().lower() for v in rows[hdr_i]]

        def col(*names, avoid=()):
            for n in names:
                for j, c in enumerate(h):
                    if n in c and not any(a in c for a in avoid):
                        return j
            return None
        c_rem = col('remark', 'narration', 'description', 'particular')
        c_dep = col('deposit', 'credit', avoid=('debit',))
        c_wd = col('withdrawal', 'debit')
        c_date = col('transaction date', 'txn date', 'tran date', 'value date', 'date', avoid=('posted',))
        c_id = col('tran. id', 'tran id', 'transaction id', 'txn id', 'ref. no', 'reference')
        c_bal = col('balance')
        for r in rows[hdr_i + 1:]:
            if not r or all(v in (None, '') for v in r):
                continue
            d = _rcv_date(r[c_date]) if c_date is not None and c_date < len(r) else None
            rem = str(r[c_rem]).strip() if c_rem is not None and c_rem < len(r) and r[c_rem] is not None else ''
            if not d or not rem:
                continue
            dep = _rcv_amount(r[c_dep]) if c_dep is not None and c_dep < len(r) else 0.0
            wd = _rcv_amount(r[c_wd]) if c_wd is not None and c_wd < len(r) else 0.0
            tid = str(r[c_id]).strip() if c_id is not None and c_id < len(r) and r[c_id] not in (None, '') else ''
            bal = str(r[c_bal]).strip() if c_bal is not None and c_bal < len(r) and r[c_bal] is not None else ''
            key = (str(account or '') + '|' + tid) if tid else hashlib.sha1(f'{account}|{d}|{rem}|{dep}|{wd}|{bal}'.encode()).hexdigest()
            txns.append((key, tid, d, rem, dep, wd, bal))
    if not txns:
        return {'success': False, 'message': 'No transactions found - the sheet needs columns like Date, Transaction Remarks / '
                                             'Narration and Deposit / Credit amount'}
    dates = sorted(t[2] for t in txns)
    p_from, p_to = p_from or dates[0], p_to or dates[-1]
    conn = _report_conn()
    try:
        cur = conn.cursor()
        now = _ist_now().isoformat(timespec='seconds')
        deps = sum(1 for t in txns if t[4] > 0)
        cur.execute('INSERT INTO rcv_bank_uploads (filename, account_no, period_from, period_to, uploaded_at, rows, deposits) '
                    'VALUES (?,?,?,?,?,?,?)', (filename, account, p_from, p_to, now, len(txns), deps))
        uid = cur.lastrowid
        new = 0
        for key, tid, d, rem, dep, wd, bal in txns:
            cur.execute('INSERT OR IGNORE INTO rcv_bank_txns (txn_key, txn_id, txn_date, remarks, deposit, withdrawal, balance, '
                        'account_no, upload_id) VALUES (?,?,?,?,?,?,?,?,?)', (key, tid, d, rem, dep, wd, bal, account, uid))
            new += cur.rowcount
        conn.commit()
    finally:
        conn.close()
    return {'success': True, 'message': f'Bank statement saved: {len(txns)} transactions ({deps} deposits), {new} new, '
                                        f'{p_from} to {p_to}', 'period_from': p_from, 'period_to': p_to,
            'transactions': len(txns), 'new': new, 'account_no': account}


def _rcv_maps(cur):
    cur.execute('SELECT party_key, client_name FROM rcv_party_map WHERE client_name IS NOT NULL')
    party = {k: c for k, c in cur.fetchall()}
    cur.execute('SELECT pattern, client_name FROM rcv_payer_map WHERE client_name IS NOT NULL')
    payer = sorted(((p, c) for p, c in cur.fetchall() if p), key=lambda x: -len(x[0]))
    return party, payer


def _rcv_payer_client(remarks, payer_map):
    up = ' '.join(str(remarks or '').upper().split())
    for p, c in payer_map:
        if ' '.join(p.upper().split()) in up:
            return c, p
    return None, None


def _rcv_coverage(cur):
    cur.execute('SELECT period_from, period_to FROM rcv_bank_uploads')
    bank = [(a, b) for a, b in cur.fetchall() if a and b]
    cur.execute("SELECT DISTINCT control_date FROM gpm_report_invoices WHERE report_type = 'sales'")
    sales_days = {r[0] for r in cur.fetchall() if r[0]}
    return bank, sales_days


@app.route('/receivables/setup', methods=['GET'])
def receivables_setup():
    """Everything the Receivables setup needs: app clients, selected clients, Sales Report party
    names (with their client), bank payers (with their client), coverage, last saved outstanding."""
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT name FROM vendors WHERE name IS NOT NULL AND TRIM(name) <> ''")
        clients_all = sorted({str(n).strip() for (n,) in cur.fetchall()}, key=str.lower)
        cur.execute('SELECT name FROM rcv_clients WHERE active = 1 ORDER BY name COLLATE NOCASE')
        selected = [r[0] for r in cur.fetchall()]
        party_map, payer_map = _rcv_maps(cur)
        cur.execute("SELECT party, COUNT(*), SUM(amount), MIN(control_date), MAX(control_date) FROM gpm_report_invoices "
                    "WHERE report_type = 'sales' AND party IS NOT NULL AND TRIM(party) <> '' GROUP BY party")
        parties = {}
        for p, n, amt, d1, d2 in cur.fetchall():
            k = _rcv_key(p)
            x = parties.setdefault(k, {'party_key': k, 'party_name': str(p).strip(), 'invoices': 0, 'amount': 0.0,
                                       'from': d1, 'to': d2, 'client': party_map.get(k)})
            x['invoices'] += n
            x['amount'] += amt or 0.0
            x['from'], x['to'] = min(x['from'], d1), max(x['to'], d2)
        # suggestion: an app client whose name words are in the party name
        sel_keys = [(c, _rcv_key(c)) for c in (selected or clients_all)]
        for x in parties.values():
            if not x['client']:
                best = None
                pw = set(x['party_key'].split())
                for c, ck in sel_keys:
                    w = [t_ for t_ in ck.split() if len(t_) > 2 or t_.isdigit()]
                    if not w:
                        continue
                    score = sum(1 for t_ in w if t_ in pw) / len(w)  # share of the client's words found in the party name
                    if score >= 0.6 and (best is None or (score, len(w)) > (best[0], best[1])):
                        best = (score, len(w), c)
                x['suggested'] = best[2] if best else None
            x['amount'] = round(x['amount'], 2)
        cur.execute('SELECT remarks, deposit, txn_date FROM rcv_bank_txns WHERE deposit > 0')
        payers = {}
        for rem, dep, d in cur.fetchall():
            pat, label = _rcv_payer(rem)
            client, matched = _rcv_payer_client(rem, payer_map)
            k = matched or pat
            x = payers.setdefault(k, {'pattern': k, 'label': label, 'count': 0, 'amount': 0.0, 'client': client,
                                      'last': d, 'example': rem})
            x['count'] += 1
            x['amount'] += dep
            x['last'] = max(x['last'], d)
        for x in payers.values():
            x['amount'] = round(x['amount'], 2)
        bank, sales_days = _rcv_coverage(cur)
        cur.execute('SELECT client_name, as_of, outstanding, kind FROM rcv_balances ORDER BY as_of')
        last = {}
        for c, d, amt, kind in cur.fetchall():
            last[c] = {'as_of': d, 'outstanding': amt, 'kind': kind}
        cur.execute('SELECT pattern, client_name FROM rcv_payer_map ORDER BY client_name, pattern')
        rules = [{'pattern': p, 'client': c} for p, c in cur.fetchall()]
        cur.execute('SELECT id, client_name, src, filename, uploaded_at, rows, new_rows, date_from, date_to FROM rcv_stmt_uploads '
                    'ORDER BY id DESC LIMIT 40')
        stmts = [dict(zip(('id', 'client', 'src', 'filename', 'uploaded_at', 'rows', 'new', 'from', 'to'), r)) for r in cur.fetchall()]
        return jsonify({'success': True, 'clients_all': clients_all, 'selected': selected, 'statements': stmts,
                        'parties': sorted(parties.values(), key=lambda x: -x['amount']),
                        'payers': sorted(payers.values(), key=lambda x: (x['client'] is not None, -x['amount'])),
                        'payer_rules': rules, 'bank_periods': [{'from': a, 'to': b} for a, b in sorted(bank)],
                        'sales_from': min(sales_days) if sales_days else None, 'sales_to': max(sales_days) if sales_days else None,
                        'last_outstanding': last})
    finally:
        conn.close()


@app.route('/receivables/clients', methods=['POST'])
def receivables_clients():
    """{"add": [names], "remove": [names]} - clients whose receivables are worked out."""
    b = request.get_json(silent=True) or {}
    conn = _report_conn()
    try:
        now = _ist_now().isoformat(timespec='seconds')
        for n in b.get('add') or []:
            n = str(n or '').strip()
            if n:
                conn.execute('INSERT INTO rcv_clients (name, added_at, active) VALUES (?,?,1) '
                             'ON CONFLICT(name) DO UPDATE SET active = 1', (n, now))
        for n in b.get('remove') or []:
            conn.execute('UPDATE rcv_clients SET active = 0 WHERE name = ?', (str(n or '').strip(),))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True})


@app.route('/receivables/party_map', methods=['POST'])
def receivables_party_map():
    """{"rows": [{"party": <Sales Report party name>, "client": <client or null to remove>}]}"""
    conn = _report_conn()
    try:
        now = _ist_now().isoformat(timespec='seconds')
        n = 0
        for r in (request.get_json(silent=True) or {}).get('rows') or []:
            k = _rcv_key(r.get('party'))
            if not k:
                continue
            if r.get('client'):
                conn.execute('INSERT OR REPLACE INTO rcv_party_map (party_key, party_name, client_name, updated_at) VALUES (?,?,?,?)',
                             (k, str(r.get('party')).strip(), str(r['client']).strip(), now))
            else:
                conn.execute('DELETE FROM rcv_party_map WHERE party_key = ?', (k,))
            n += 1
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'saved': n})


@app.route('/receivables/payer_map', methods=['POST'])
def receivables_payer_map():
    """{"rows": [{"pattern": <text in the bank remarks, e.g. ZOMATO HYPERPURE>, "client": <client or null to remove>,
    "old_pattern": <optional, when the text is edited>}]}"""
    conn = _report_conn()
    try:
        now = _ist_now().isoformat(timespec='seconds')
        n = 0
        for r in (request.get_json(silent=True) or {}).get('rows') or []:
            p = ' '.join(str(r.get('pattern') or '').upper().split())
            old = ' '.join(str(r.get('old_pattern') or '').upper().split())
            if old and old != p:
                conn.execute('DELETE FROM rcv_payer_map WHERE pattern = ?', (old,))
            if not p:
                continue
            if r.get('client'):
                if len(p) < 3:
                    return jsonify({'success': False, 'message': 'The bank text must be at least 3 letters'}), 400
                conn.execute('INSERT OR REPLACE INTO rcv_payer_map (pattern, client_name, updated_at) VALUES (?,?,?)',
                             (p, str(r['client']).strip(), now))
            else:
                conn.execute('DELETE FROM rcv_payer_map WHERE pattern = ?', (p,))
            n += 1
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'saved': n})


@app.route('/receivables/opening', methods=['POST'])
def receivables_opening():
    """{"rows": [{"client", "as_of": yyyy-MM-dd, "outstanding"}]} - outstanding entered by hand for a reference date."""
    conn = _report_conn()
    try:
        now = _ist_now().isoformat(timespec='seconds')
        n = 0
        for r in (request.get_json(silent=True) or {}).get('rows') or []:
            d = _to_iso_date(r.get('as_of'))
            c = str(r.get('client') or '').strip()
            if not d or not c or r.get('outstanding') in (None, ''):
                continue
            conn.execute('INSERT OR REPLACE INTO rcv_balances (client_name, as_of, outstanding, kind, saved_at) VALUES (?,?,?,?,?)',
                         (c, d, _num(r.get('outstanding')), 'entered', now))
            n += 1
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'saved': n})


def _rcv_compute(end, start=None, save=False, clients=None):
    """Receivable of each selected client on the end date:
      base     = last saved outstanding (entered, or saved by an earlier calculation) before the period
      billed   = Sales Report invoices of the client's party names, control date after the base date up to the end
      paid     = bank deposits matching the client's bank texts, after the base date up to the end
      outstanding on the end date = base + billed - paid  (saved: it is the base next time)"""
    conn = _report_conn()
    try:
        cur = conn.cursor()
        if clients is None:
            cur.execute('SELECT name FROM rcv_clients WHERE active = 1 ORDER BY name COLLATE NOCASE')
            clients = [r[0] for r in cur.fetchall()]
        party_map, payer_map = _rcv_maps(cur)
        bank, sales_days = _rcv_coverage(cur)
        cur.execute("SELECT party, control_date, invoice_no, amount FROM gpm_report_invoices WHERE report_type = 'sales' "
                    "AND control_date <= ?", (end,))
        inv = {}
        for p, d, no, amt in cur.fetchall():
            c = party_map.get(_rcv_key(p))
            if c:
                inv.setdefault(c, []).append((d, no, str(p or '').strip(), _num(amt)))
        cur.execute('SELECT txn_date, remarks, deposit, txn_id FROM rcv_bank_txns WHERE deposit > 0 AND txn_date <= ?', (end,))
        pay, unmatched = {}, {}
        all_deps = cur.fetchall()
        for d, rem, dep, tid in all_deps:
            c, pat = _rcv_payer_client(rem, payer_map)
            if c:
                pay.setdefault(c, []).append((d, rem, dep, tid))
        now = _ist_now().isoformat(timespec='seconds')
        out, needs_opening = [], []
        for c in clients:
            if start:
                cur.execute('SELECT as_of, outstanding, kind FROM rcv_balances WHERE client_name = ? AND as_of < ? '
                            'ORDER BY as_of DESC LIMIT 1', (c, start))
            else:
                cur.execute('SELECT as_of, outstanding, kind FROM rcv_balances WHERE client_name = ? AND as_of < ? '
                            'ORDER BY as_of DESC LIMIT 1', (c, end))
            b = cur.fetchone()
            row = {'client': c, 'end': end}
            lo = start if start else None
            if b:
                base_date, base_amt, kind = b
                lo = _shift_date(base_date, 1)
                row.update({'base_date': base_date, 'base_amount': round(base_amt, 2), 'base_kind': kind})
            else:
                needs_opening.append(c)
                row.update({'base_date': None, 'base_amount': None, 'base_kind': None})
                lo = lo or end
            row['from'] = lo
            bills = sorted(x for x in inv.get(c, []) if lo <= x[0] <= end)
            pays = sorted(x for x in pay.get(c, []) if lo <= x[0] <= end)
            billed = sum(x[3] for x in bills)
            paid = sum(x[2] for x in pays)
            row.update({'billed': round(billed, 2), 'paid': round(paid, 2), 'invoices': len(bills), 'payments': len(pays),
                        'bills': [{'date': d, 'invoice': no, 'party': p, 'amount': round(a, 2)} for d, no, p, a in bills],
                        'paid_list': [{'date': d, 'remarks': r, 'amount': round(a, 2)} for d, r, a, _t in pays],
                        'parties_mapped': sum(1 for v in party_map.values() if v == c),
                        'bank_texts_mapped': sum(1 for _p, v in payer_map if v == c)})
            # data gaps in the period
            days = _date_range(lo, end) if lo <= end else []
            row['sales_days_missing'] = [d for d in days if d not in sales_days]
            row['bank_days_missing'] = [d for d in days if not any(a <= d <= z for a, z in bank)]
            # invoice-wise status; with client statements, what the client kept back (TDS, debit notes) on paid invoices
            st = _rcv_invoice_status(cur, c, end, party_map, payer_map)
            ded = _rcv_deductions(st, lo, end)
            deducted = round(sum(ded.values()), 2)
            # a payment in the client statement on a day with no bank statement uploaded: counted from the statement
            extra = [g for g in st['payments_check'] if not g['in_bank'] and g['date'] and lo <= g['date'] <= end
                     and not any(a <= g['date'] <= z for a, z in bank)]
            if extra:
                paid += sum(g['amount'] for g in extra)
                row['paid'] = round(paid, 2)
                row['payments'] += len(extra)
                row['paid_list'] += [{'date': g['date'], 'remarks': f"From client statement (no bank statement for this day), UTR {g['utr']}",
                                      'amount': g['amount']} for g in extra]
            row.update({'deducted': deducted, 'deductions': ded, 'invoice_mode': st['mode'], 'invoice_summary': st['summary'],
                        'statement_upto': st.get('statement_upto'),
                        'payments_not_in_bank': sum(1 for g in st['payments_check'] if not g['in_bank'])})
            if b:
                row['outstanding'] = round(base_amt + billed - paid - deducted, 2)
                if save:
                    cur.execute('INSERT OR REPLACE INTO rcv_balances (client_name, as_of, outstanding, kind, base_date, base_amount, '
                                'billed, paid, saved_at, deducted) VALUES (?,?,?,?,?,?,?,?,?,?)',
                                (c, end, row['outstanding'], 'calculated', base_date, base_amt, billed, paid, now, deducted))
                    row['saved'] = True
            else:
                row['outstanding'] = None
            out.append(row)
        if save:
            conn.commit()
        for d, rem, dep, tid in all_deps:
            if (not start or d >= start) and d <= end and not _rcv_payer_client(rem, payer_map)[0]:
                pat, label = _rcv_payer(rem)
                u = unmatched.setdefault(pat, {'pattern': pat, 'label': label, 'count': 0, 'amount': 0.0, 'example': rem})
                u['count'] += 1
                u['amount'] += dep
        tot = {'billed': round(sum(r['billed'] for r in out), 2), 'paid': round(sum(r['paid'] for r in out), 2),
               'deducted': round(sum(r.get('deducted') or 0 for r in out), 2),
               'pending_invoices': round(sum((r.get('invoice_summary') or {}).get('pending_amount', 0) for r in out), 2),
               'outstanding': round(sum(r['outstanding'] or 0 for r in out), 2), 'clients': len(out)}
        return {'end': end, 'start': start, 'rows': out, 'needs_opening': needs_opening, 'totals': tot,
                'unmatched_deposits': sorted(({**u, 'amount': round(u['amount'], 2)} for u in unmatched.values()),
                                             key=lambda u: -u['amount'])[:100]}
    finally:
        conn.close()


@app.route('/receivables/calculate', methods=['GET', 'POST'])
def receivables_calculate():
    """GET ?end=yyyy-MM-dd&start=<optional> -> preview (nothing saved).
    POST {"end", "start"} -> worked out and the outstanding of each client saved for the end date."""
    b = request.get_json(silent=True) or {} if request.method == 'POST' else {}
    end = _to_iso_date(b.get('end') or request.args.get('end')) or _ist_now().strftime('%Y-%m-%d')
    start = _to_iso_date(b.get('start') or request.args.get('start') or '') or None
    if start and start > end:
        return jsonify({'success': False, 'message': 'Start date is after the end date'}), 400
    return jsonify({'success': True, **_rcv_compute(end, start, save=request.method == 'POST')})


@app.route('/receivables/history', methods=['GET'])
def receivables_history():
    """?client=<optional> -> saved outstanding (entered and calculated), newest first."""
    c = request.args.get('client')
    conn = _report_conn()
    try:
        cur = conn.cursor()
        q = 'SELECT client_name, as_of, outstanding, kind, base_date, base_amount, billed, paid, saved_at, deducted FROM rcv_balances'
        cur.execute(q + (' WHERE client_name = ?' if c else '') + ' ORDER BY as_of DESC, client_name', ((c,) if c else ()))
        rows = [dict(zip(('client', 'as_of', 'outstanding', 'kind', 'base_date', 'base_amount', 'billed', 'paid', 'saved_at',
                          'deducted'), r))
                for r in cur.fetchall()]
        return jsonify({'success': True, 'rows': rows})
    finally:
        conn.close()


@app.route('/receivables/history/delete', methods=['POST'])
def receivables_history_delete():
    """{"client", "as_of"} - remove a saved outstanding (e.g. worked out with missing data)."""
    b = request.get_json(silent=True) or {}
    conn = _report_conn()
    try:
        conn.execute('DELETE FROM rcv_balances WHERE client_name = ? AND as_of = ?', (b.get('client'), _to_iso_date(b.get('as_of'))))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True})


@app.route('/receivables/export', methods=['GET'])
def receivables_export():
    end = _to_iso_date(request.args.get('end')) or _ist_now().strftime('%Y-%m-%d')
    start = _to_iso_date(request.args.get('start') or '') or None
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    import io as _io
    from flask import send_file
    r = _rcv_compute(end, start, save=False)
    wb = Workbook()
    bold, fill = Font(bold=True), PatternFill('solid', fgColor='DDE3F0')

    def sheet(title, headers, rows, first=False):
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        ws.append(headers)
        for cc in ws[1]:
            cc.font, cc.fill = bold, fill
        for row in rows:
            ws.append(row)
        for col in ws.columns:
            width = max(len(str(x.value)) if x.value is not None else 0 for x in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 60)
        ws.freeze_panes = 'A2'
    sheet('Receivables', ['Client', 'Base date', 'Base outstanding', 'From', 'To', 'Billed', 'Paid', 'TDS', 'Debit notes',
                          'Other difference', 'Outstanding', 'Pending invoices (amount)', 'Invoices', 'Payments',
                          'Sales Report days missing', 'Bank days missing'],
          [[x['client'], x['base_date'], x['base_amount'], x['from'], x['end'], x['billed'], x['paid'],
            (x.get('deductions') or {}).get('tds'), (x.get('deductions') or {}).get('debit_notes'),
            (x.get('deductions') or {}).get('other_diff'), x['outstanding'],
            (x.get('invoice_summary') or {}).get('pending_amount'), x['invoices'], x['payments'],
            ', '.join(x['sales_days_missing']), ', '.join(x['bank_days_missing'])] for x in r['rows']],
          first=True)
    conn_x = _report_conn()
    try:
        cur_x = conn_x.cursor()
        pm, py = _rcv_maps(cur_x)
        sts = [_rcv_invoice_status(cur_x, x['client'], end, pm, py) for x in r['rows']]
    finally:
        conn_x.close()
    status_name = {'paid': 'Paid', 'booked': 'Booked by client, not paid', 'pending': 'Not paid / not in statement',
                   'part paid': 'Part paid'}
    sheet('Invoice status', ['Client', 'Control date', 'Invoice', 'Party', 'Party PO', 'Billed', 'Status', 'Client booked',
                             'Received', 'TDS', 'Debit notes', 'Other difference', 'Balance', 'Paid on', 'UTR', 'Matched by'],
          [[st['client'], i['date'], i['invoice'], i['party'], i['party_po'], i['billed'], status_name.get(i['status'], i['status']),
            i.get('client_amount'), i['received'], i['tds'], i['debit_notes'], i['other_diff'], i['balance'], i.get('paid_on'),
            i.get('utr'), i.get('matched_by') or ('oldest first' if st['mode'] != 'statement' else '')]
           for st in sts for i in st['invoices']])
    sheet('Statement not matched', ['Client', 'Statement ref', 'Date', 'Types', 'Client amount', 'Debit notes', 'TDS',
                                    'Received', 'Paid', 'Paid on'],
          [[st['client'], u['doc_ref'], u['date'], u['types'], u['client_amount'], u['debit_notes'], u['tds'], u['received'],
            'Yes' if u['paid'] else 'No', u['paid_on']] for st in sts for u in st['unmatched_lines']])
    sheet('Payment check', ['Client', 'UTR', 'Statement date', 'Statement amount', 'Bank date', 'Bank amount', 'In bank'],
          [[st['client'], g['utr'], g['date'], g['amount'], g['bank_date'], g['bank_amount'], 'Yes' if g['in_bank'] else 'No']
           for st in sts for g in st['payments_check']])
    sheet('Invoices', ['Client', 'Control date', 'Invoice', 'Party (Sales Report)', 'Amount'],
          [[x['client'], b_['date'], b_['invoice'], b_['party'], b_['amount']] for x in r['rows'] for b_ in x['bills']])
    sheet('Payments', ['Client', 'Date', 'Bank remarks', 'Amount'],
          [[x['client'], p['date'], p['remarks'], p['amount']] for x in r['rows'] for p in x['paid_list']])
    sheet('Unmatched deposits', ['Bank text', 'Deposits', 'Amount', 'Example'],
          [[u['pattern'], u['count'], u['amount'], u['example']] for u in r['unmatched_deposits']])
    buf = _io.BytesIO()
    wb.save(buf)
    return send_file(_io.BytesIO(buf.getvalue()), as_attachment=True, download_name=f'RECEIVABLES_{end}.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


# ---------- Receivables: client statements (Zomato payment advice, Zepto ledger) -> invoice-wise status ----------
def _setup_rcv_statements():
    conn = _report_conn()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS rcv_stmt_uploads (
            id INTEGER PRIMARY KEY AUTOINCREMENT, client_name TEXT, src TEXT, filename TEXT, uploaded_at TEXT,
            rows INTEGER, new_rows INTEGER, date_from TEXT, date_to TEXT)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS rcv_stmt_lines (
            line_key TEXT PRIMARY KEY, client_name TEXT, src TEXT, kind TEXT, sub_type TEXT, ref TEXT, doc_ref TEXT,
            doc_date TEXT, amount REAL, tds REAL, net REAL, utr TEXT, settle_date TEXT, cleared INTEGER,
            clearing_doc TEXT, held INTEGER DEFAULT 0, upload_id INTEGER)''')
        conn.execute('CREATE INDEX IF NOT EXISTS ix_rcv_stmt_client ON rcv_stmt_lines (client_name, doc_ref)')
        conn.execute('''CREATE TABLE IF NOT EXISTS rcv_stmt_mappings (
            client_name TEXT PRIMARY KEY, mapping TEXT, updated_at TEXT)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS rcv_stmt_links (
            client_name TEXT, doc_ref TEXT, invoice_no TEXT, updated_at TEXT, PRIMARY KEY (client_name, doc_ref))''')
        cols = {r[1] for r in conn.execute('PRAGMA table_info(rcv_balances)').fetchall()}
        if 'deducted' not in cols:
            conn.execute('ALTER TABLE rcv_balances ADD COLUMN deducted REAL')
        conn.commit()
    finally:
        conn.close()


def _rcv_ref_base(s):
    """'CPCHR27-GRN-4687939-1' -> 'CPCHR27-GRN-4687939'; '161851_QD' -> '161851'; '10382' -> '10382'."""
    if s is None:
        return ''
    if isinstance(s, float) and s.is_integer():
        s = int(s)
    t = str(s).strip().upper()
    t = _re.sub(r'^(.*-(?:GRN|PO)-\d+)-\d{1,3}$', r'\1', t)
    t = _re.sub(r'_(QD|PD|DN|CN|[A-Z]{1,3}D)$', '', t)
    return t


def _rcv_date2(v):
    """Dates in client statements: '20-11-2026', '5:30 am, 25 Oct 2026', '25 Oct 2026', Excel dates."""
    if v is None or v == '':
        return None
    if hasattr(v, 'strftime'):
        return v.strftime('%Y-%m-%d')
    s = str(v).strip()
    if ',' in s:
        s = s.split(',')[-1].strip()
    for fmt in ('%d %b %Y', '%d-%m-%Y', '%d/%m/%Y', '%Y-%m-%d', '%d-%b-%Y', '%d/%b/%Y', '%d %B %Y', '%d-%m-%y', '%d/%m/%y'):
        try:
            return datetime.strptime(s[:20].strip(), fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return _rcv_date(s)


def _rcv_read_table(raw, filename):
    """CSV or Excel -> list of rows (lists of cell values)."""
    import io as _io
    name = str(filename or '').lower()
    if name.endswith('.csv') or not raw[:4] == b'PK\x03\x04':
        import csv as _csv
        text = None
        for enc in ('utf-8-sig', 'cp1252', 'latin-1'):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        return [r for r in _csv.reader(_io.StringIO(text or ''))]
    from openpyxl import load_workbook
    wb = load_workbook(_io.BytesIO(raw), data_only=True, read_only=True)
    rows = []
    for ws in wb.worksheets:
        rows.extend([list(r) for r in ws.iter_rows(values_only=True)])
    return rows


def _rcv_hkey(v):
    return _re.sub(r'[^a-z0-9]', '', str(v or '').lower())


def _rcv_parse_statement(raw, filename, mapping=None):
    """-> (src, lines). src 'zomato' (payment advice), 'zepto' (vendor ledger) or 'generic' (any other client's
    ledger / payment advice, columns found by name or chosen by hand)."""
    rows = _rcv_read_table(raw, filename)
    if not mapping:
        for i, r in enumerate(rows[:40]):
            keys = [_rcv_hkey(v) for v in r]
            if 'transactionnumber' in keys and 'netpayout' in keys:
                return 'zomato', _rcv_parse_zomato(rows[i + 1:], keys)
            if 'typedescription' in keys and 'clearingdoc' in keys:
                return 'zepto', _rcv_parse_zepto(rows[i + 1:], keys)
    return 'generic', _rcv_parse_generic(rows, mapping)


def _rcv_parse_zomato(rows, keys):
    def g(r, k):
        j = keys.index(k) if k in keys else None
        return r[j] if j is not None and j < len(r) else None
    out = []
    for r in rows:
        tn = str(g(r, 'transactionnumber') or '').strip()
        if not tn:
            continue
        typ = str(g(r, 'transactiontype') or '').strip().upper()
        rtype = str(g(r, 'transactionreferencetype') or '').strip().upper()
        ref = str(g(r, 'transactionreferencenumber') or '').strip()
        amt, tds, net = _rcv_amount(g(r, 'transactionamount')), _rcv_amount(g(r, 'tdsamount')), _rcv_amount(g(r, 'netpayout'))
        hold = str(g(r, 'holdreverse') or '').strip()
        held = 1 if hold not in ('', '-') else 0
        utr = str(g(r, 'utrnumber') or '').strip()
        utr = '' if utr in ('-',) else utr
        settle = _rcv_date2(g(r, 'actualpayoutdate')) or _rcv_date2(g(r, 'payoutdate'))
        doc_date = _rcv_date2(g(r, 'transactiondate'))
        if rtype == 'INVOICE' or (typ.startswith('GRN') and not rtype.startswith('GRN')):
            kind, doc_ref, amount = 'invoice', _rcv_ref_base(tn), amt
        elif typ in ('DN', 'CN') or 'NOTE' in typ or rtype.startswith('GRN'):
            kind, doc_ref, amount = 'dn', _rcv_ref_base(ref), -amt
        else:
            kind, doc_ref, amount = 'other', _rcv_ref_base(ref or tn), -amt
        out.append({'key': f'zomato|{tn}|{typ}', 'kind': kind, 'sub_type': typ, 'ref': tn, 'doc_ref': doc_ref,
                    'doc_date': doc_date, 'amount': round(amount, 2), 'tds': round(-tds, 2), 'net': round(net, 2), 'utr': utr,
                    'settle_date': settle, 'cleared': 1 if (utr and settle and not held) else 0, 'clearing_doc': utr,
                    'held': held})
    return out


def _rcv_parse_zepto(rows, keys):
    def g(r, k):
        j = keys.index(k) if k in keys else None
        return r[j] if j is not None and j < len(r) else None
    out, seen = [], {}
    for r in rows:
        typ = str(g(r, 'typedescription') or '').strip().upper()
        if not typ or typ.startswith('OPENING') or typ.startswith('CLOSING'):
            continue
        docno = str(g(r, 'documentno') or '').strip()
        ref = str(g(r, 'referenceno') or '').strip()
        acct = str(g(r, 'account') or '').strip()
        amt = _rcv_amount(g(r, 'amount'))
        clr = str(g(r, 'clearingdoc') or '').strip()
        settle = _rcv_date2(g(r, 'clearingdate')) if clr else None
        doc_date = _rcv_date2(g(r, 'documentdate')) or _rcv_date2(g(r, 'postingdate'))
        utr = str(g(r, 'utrno') or '').strip()
        if typ == 'INVOICE':
            kind, doc_ref, amount = 'invoice', _rcv_ref_base(ref), -amt
            key = f'zepto|{acct}|{docno}|{ref}'
        elif typ.startswith('PAYMENT'):
            kind, doc_ref, amount = 'payment', None, amt
            n = seen.get((docno, amt), 0)
            seen[(docno, amt)] = n + 1
            key = f'zepto|{acct}|PAY|{docno}|{amt:.2f}|{n}'
            settle = settle or _rcv_date2(g(r, 'postingdate'))
        else:  # debit notes (quantity / price), credit notes, others: what they cut from the invoice
            kind, doc_ref, amount = 'dn', _rcv_ref_base(ref), amt
            key = f'zepto|{acct}|{docno}|{ref}'
        out.append({'key': key, 'kind': kind, 'sub_type': typ, 'ref': ref or docno, 'doc_ref': doc_ref, 'doc_date': doc_date,
                    'amount': round(amount, 2), 'tds': 0.0, 'net': None, 'utr': utr, 'settle_date': settle,
                    'cleared': 1 if clr else 0, 'clearing_doc': clr, 'held': 0})
    return out


_RCV_GEN_COLS = {
    'ref': ('invoice no', 'invoice number', 'bill no', 'bill number', 'reference no', 'reference number', 'ref no', 'ref',
            'reference', 'vendor invoice', 'supplier invoice', 'invoice', 'voucher no', 'vch no', 'document no', 'doc no', 'grn no', 'po no'),
    'date': ('invoice date', 'document date', 'bill date', 'voucher date', 'transaction date', 'posting date', 'txn date', 'date'),
    'type': ('type/description', 'transaction type', 'voucher type', 'vch type', 'document type', 'doc type', 'type', 'description',
             'particulars', 'particular', 'narration', 'remarks'),
    'debit': ('debit', 'dr amount', 'dr'),
    'credit': ('credit', 'cr amount', 'cr'),
    'amount': ('net amount', 'invoice amount', 'amount', 'value', 'total'),
    'utr': ('utr no', 'utr number', 'utr', 'cheque no', 'chq no', 'payment reference'),
    'tds': ('tds amount', 'tds'),
    'cleared': ('clearing doc', 'clearing date', 'payment date', 'paid on', 'settled on', 'settlement date', 'status'),
}


def _rcv_gen_detect(header):
    h = [str(v or '').strip().lower() for v in header]
    found = {}
    for k, names in _RCV_GEN_COLS.items():
        for n in names:
            j = next((j for j, c in enumerate(h) if c and j not in found.values() and (c == n or (len(n) > 3 and n in c))), None)
            if j is not None:
                found[k] = j
                break
    return found


def _rcv_parse_generic(rows, mapping=None):
    """Any client ledger / payment advice (CSV or Excel). Columns are found by their names; `mapping`
    ({"ref": "<header>", "date":..., "type":..., "debit":..., "credit":..., "amount":..., "utr":..., "tds":...}) overrides."""
    hdr_i, cols = None, None
    for i, r in enumerate(rows[:40]):
        if mapping:
            h = [str(v or '').strip().lower() for v in r]
            m = {k: h.index(str(v).strip().lower()) for k, v in mapping.items() if v and str(v).strip().lower() in h}
            if 'ref' in m and ({'amount', 'debit', 'credit'} & set(m)):
                hdr_i, cols = i, m
                break
            continue
        f = _rcv_gen_detect(r)
        if 'ref' in f and ({'amount', 'debit', 'credit'} & set(f)) and len(f) >= 3:
            hdr_i, cols = i, f
            break
    if hdr_i is None:
        best = max(rows[:40], key=lambda r: sum(1 for v in r if str(v or '').strip()), default=[])
        e = ValueError('Could not find the columns in this file - choose which column is the invoice / reference number '
                       'and which is the amount.')
        e.headers = [str(v).strip() for v in best if str(v or '').strip()]
        raise e

    def g(r, k):
        j = cols.get(k)
        return r[j] if j is not None and j < len(r) else None
    out, seen = [], {}
    pay_words = ('PAYMENT', 'RECEIPT', 'NEFT', 'RTGS', 'IMPS', 'UPI', 'BANK', 'CHEQUE', 'CHQ', 'REMITTANCE', 'PAYOUT')
    note_words = ('DEBIT NOTE', 'CREDIT NOTE', 'DEBIT_NOTE', 'CREDIT_NOTE', 'DEDUCTION', 'SHORT', 'RETURN', 'PENALTY',
                  'DISCOUNT', 'TDS')
    for r in rows[hdr_i + 1:]:
        if not r or all(v in (None, '') for v in r):
            continue
        typ = ' '.join(str(g(r, 'type') or '').upper().split())
        if any(w in typ for w in ('OPENING', 'CLOSING', 'GRAND TOTAL')) or typ == 'TOTAL':
            continue
        ref = str(g(r, 'ref') or '').strip()
        if isinstance(g(r, 'ref'), float) and float(g(r, 'ref')).is_integer():
            ref = str(int(g(r, 'ref')))
        dr, cr, am = _rcv_amount(g(r, 'debit')), _rcv_amount(g(r, 'credit')), _rcv_amount(g(r, 'amount'))
        amt = abs(am) if am else abs(cr or dr)
        if not amt:
            continue
        utr = str(g(r, 'utr') or '').strip()
        d = _rcv_date2(g(r, 'date'))
        words = re_words = ' ' + _re.sub(r'[^A-Z ]', ' ', typ) + ' '
        if any(w in typ for w in note_words) or ' DN ' in re_words or ' CN ' in re_words or _re.search(r'_(QD|PD|DN|CN)$', ref.upper()):
            kind = 'dn'
            # a credit note in our favour (they owe more) is negative
            amount = -amt if ('CREDIT NOTE' in typ or 'CREDIT_NOTE' in typ) else amt
        elif any(w in typ for w in pay_words) or (not ref and utr):
            kind, amount = 'payment', amt
        elif ref:
            kind, amount = 'invoice', amt
        else:
            continue
        clr_raw = g(r, 'cleared')
        clr = str(clr_raw or '').strip()
        if 'cleared' in cols:
            st = clr.upper()
            cleared = 1 if clr and not any(w in st for w in ('OPEN', 'PENDING', 'UNPAID', 'DUE', 'NOT')) else 0
            settle = (_rcv_date2(clr_raw) if cleared else None) or (d if cleared else None)
        else:
            cleared, settle = -1, None  # not in the file: worked out later (payments on the oldest invoices)
        if kind == 'payment':
            cleared, settle = 1, d
        n = seen.get((kind, ref, amt, d), 0)
        seen[(kind, ref, amt, d)] = n + 1
        tds = _rcv_amount(g(r, 'tds'))
        out.append({'key': f'generic|{kind}|{ref}|{d}|{amt:.2f}|{utr}|{n}', 'kind': kind, 'sub_type': typ[:40] or kind.upper(),
                    'ref': ref, 'doc_ref': _rcv_ref_base(ref) if kind != 'payment' else None, 'doc_date': d,
                    'amount': round(amount, 2), 'tds': round(abs(tds), 2) if tds else 0.0, 'net': None, 'utr': utr,
                    'settle_date': settle, 'cleared': cleared, 'clearing_doc': clr if 'cleared' in cols else '', 'held': 0})
    return out


def _rcv_fifo_generic(lines, end):
    """Generic ledger with no paid / cleared column: its payments clear its invoices oldest first."""
    gen = [l for l in lines if l['src'] == 'generic']
    if not any(l['kind'] == 'invoice' and l['cleared'] == -1 for l in gen):
        return
    pays = sorted((l for l in gen if l['kind'] == 'payment' and (l['doc_date'] or '') <= end), key=lambda l: l['doc_date'] or '')
    dn = {}
    for l in gen:
        if l['kind'] == 'dn' and l['doc_ref']:
            dn[l['doc_ref']] = dn.get(l['doc_ref'], 0.0) + l['amount'] + (l['tds'] or 0)
    invs = sorted((l for l in gen if l['kind'] == 'invoice' and l['cleared'] == -1), key=lambda l: (l['doc_date'] or '', l['ref']))
    pi, left = 0, 0.0
    for inv in invs:
        due = inv['amount'] - dn.get(inv['doc_ref'], 0.0) - (inv['tds'] or 0)
        inv['cleared'], inv['settle_date'] = 0, None
        while due > 0.5:
            if left <= 0.005:
                if pi >= len(pays):
                    break
                left = pays[pi]['amount']
                pi += 1
            take = min(left, due)
            left -= take
            due -= take
        if due <= 0.5:
            inv['cleared'] = 1
            inv['settle_date'] = pays[pi - 1]['doc_date'] if pi else inv['doc_date']
    for l in gen:  # notes follow their invoice
        if l['cleared'] == -1:
            l['cleared'] = 0


@app.route('/receivables/statement', methods=['POST'])
def receivables_statement_upload():
    """{"client", "filename", "file_b64"} - a client's payment advice / ledger. The same line uploaded again is kept once
    (a later file updates it, e.g. an invoice that is now cleared)."""
    import base64
    b = request.get_json(silent=True) or {}
    client = str(b.get('client') or '').strip()
    if not client:
        return jsonify({'success': False, 'message': 'Choose the client this statement belongs to'}), 400
    raw = base64.b64decode(b.get('file_b64') or '')
    mapping = b.get('mapping') if isinstance(b.get('mapping'), dict) else None
    try:
        try:
            src, lines = _rcv_parse_statement(raw, b.get('filename'), mapping)
        except ValueError:
            saved = None
            if not mapping:  # columns chosen earlier for this client's ledger
                conn0 = _report_conn()
                try:
                    r0 = conn0.execute('SELECT mapping FROM rcv_stmt_mappings WHERE client_name = ?', (client,)).fetchone()
                    saved = json.loads(r0[0]) if r0 and r0[0] else None
                finally:
                    conn0.close()
            if not saved:
                raise
            src, lines = _rcv_parse_statement(raw, b.get('filename'), saved)
        if mapping and lines:
            conn0 = _report_conn()
            try:
                conn0.execute('INSERT OR REPLACE INTO rcv_stmt_mappings (client_name, mapping, updated_at) VALUES (?,?,?)',
                              (client, json.dumps(mapping), _ist_now().isoformat(timespec='seconds')))
                conn0.commit()
            finally:
                conn0.close()
    except Exception as e:
        hdrs = getattr(e, 'headers', None)
        return jsonify({'success': False, 'message': f'Could not read the statement: {e}',
                        **({'needs_mapping': True, 'headers': hdrs} if hdrs else {})}), 400
    if not lines:
        return jsonify({'success': False, 'message': 'No lines found in the statement'}), 400
    dates = sorted(d for d in (l['doc_date'] or l['settle_date'] for l in lines) if d)
    conn = _report_conn()
    try:
        cur = conn.cursor()
        now = _ist_now().isoformat(timespec='seconds')
        cur.execute('INSERT INTO rcv_stmt_uploads (client_name, src, filename, uploaded_at, rows, new_rows, date_from, date_to) '
                    'VALUES (?,?,?,?,?,?,?,?)', (client, src, b.get('filename'), now, len(lines), 0,
                                                 dates[0] if dates else None, dates[-1] if dates else None))
        uid = cur.lastrowid
        new = 0
        for l in lines:
            cur.execute('SELECT 1 FROM rcv_stmt_lines WHERE line_key = ?', (l['key'],))
            new += 0 if cur.fetchone() else 1
            cur.execute('INSERT OR REPLACE INTO rcv_stmt_lines (line_key, client_name, src, kind, sub_type, ref, doc_ref, doc_date, '
                        'amount, tds, net, utr, settle_date, cleared, clearing_doc, held, upload_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (l['key'], client, src, l['kind'], l['sub_type'], l['ref'], l['doc_ref'], l['doc_date'], l['amount'],
                         l['tds'], l['net'], l['utr'], l['settle_date'], l['cleared'], l['clearing_doc'], l['held'], uid))
        cur.execute('UPDATE rcv_stmt_uploads SET new_rows = ? WHERE id = ?', (new, uid))
        conn.commit()
    finally:
        conn.close()
    kinds = {}
    for l in lines:
        kinds[l['kind']] = kinds.get(l['kind'], 0) + 1
    label = {'zomato': 'Zomato payment advice', 'zepto': 'Zepto ledger', 'generic': 'Client ledger'}[src]
    return jsonify({'success': True, 'src': src, 'rows': len(lines), 'new': new, 'kinds': kinds,
                    'message': f'{label} saved for {client}: {len(lines)} lines ({new} new)'
                               + (f', {dates[0]} to {dates[-1]}' if dates else '')})


@app.route('/receivables/statement/delete', methods=['POST'])
def receivables_statement_delete():
    """{"upload_id"} - remove the lines last saved from that file."""
    uid = (request.get_json(silent=True) or {}).get('upload_id')
    conn = _report_conn()
    try:
        conn.execute('DELETE FROM rcv_stmt_lines WHERE upload_id = ?', (uid,))
        conn.execute('DELETE FROM rcv_stmt_uploads WHERE id = ?', (uid,))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True})


@app.route('/receivables/link', methods=['POST'])
def receivables_link():
    """{"client", "doc_ref", "invoice_no" (null = remove)} - match a statement line to our invoice by hand."""
    b = request.get_json(silent=True) or {}
    c, ref = str(b.get('client') or '').strip(), _rcv_ref_base(b.get('doc_ref'))
    if not c or not ref:
        return jsonify({'success': False, 'message': 'client and doc_ref are needed'}), 400
    conn = _report_conn()
    try:
        if b.get('invoice_no'):
            conn.execute('INSERT OR REPLACE INTO rcv_stmt_links (client_name, doc_ref, invoice_no, updated_at) VALUES (?,?,?,?)',
                         (c, ref, str(b['invoice_no']).strip(), _ist_now().isoformat(timespec='seconds')))
        else:
            conn.execute('DELETE FROM rcv_stmt_links WHERE client_name = ? AND doc_ref = ?', (c, ref))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True})


def _rcv_client_invoices(cur, client, party_map, end):
    cur.execute("SELECT party, control_date, invoice_no, amount, po_number, so_number FROM gpm_report_invoices "
                "WHERE report_type = 'sales' AND control_date <= ?", (end,))
    out = {}
    for p, d, no, amt, po, so in cur.fetchall():
        if party_map.get(_rcv_key(p)) != client or no in (None, ''):
            continue
        k = str(no).strip().upper()
        if k in out:  # same invoice twice - add up
            out[k]['billed'] = round(out[k]['billed'] + _num(amt), 2)
            continue
        out[k] = {'invoice': str(no).strip(), 'date': d, 'party': str(p or '').strip(), 'billed': round(_num(amt), 2),
                  'party_po': (str(po).strip() if po else ''), 'order_no': (str(so).strip() if so else '')}
    return out


def _rcv_resolve(cur, client, invs, lines):
    """Statement reference -> our invoice key. Manual link > Party PO (GRN / PO no.) > invoice no. > order no. >
    same amount + same branch + near date (Zomato GRN lines only)."""
    cur.execute('SELECT doc_ref, invoice_no FROM rcv_stmt_links WHERE client_name = ?', (client,))
    links = {r: str(i).strip().upper() for r, i in cur.fetchall()}
    by_po, by_ord = {}, {}
    for k, i in invs.items():
        if i['party_po']:
            by_po.setdefault(_rcv_ref_base(i['party_po']), k)
        if i['order_no']:
            by_ord.setdefault(str(i['order_no']).strip().upper(), k)
    refs = {}
    for l in lines:
        if l['doc_ref']:
            refs.setdefault(l['doc_ref'], []).append(l)
    res = {}
    for r in refs:
        if r in links:
            res[r] = (links[r], 'by hand') if links[r] in invs else (None, 'by hand: invoice not in Sales Report')
        elif r in by_po:
            res[r] = (by_po[r], 'Party PO')
        elif r in invs:
            res[r] = (r, 'invoice no.')
        elif r in by_ord:
            res[r] = (by_ord[r], 'order no.')
    taken = {v[0] for v in res.values() if v[0]}
    for r, ls in refs.items():
        if r in res:
            continue
        il = [l for l in ls if l['kind'] == 'invoice' and l['src'] == 'zomato']
        if not il:
            continue
        amt, dd = il[0]['amount'], il[0]['doc_date']
        branch = r.split('-')[0] if '-' in r else None
        best = None
        for k, i in invs.items():
            if k in taken or abs(i['billed'] - amt) > 1.0:
                continue
            if branch and i['party_po'] and '-' in i['party_po'] and i['party_po'].upper().split('-')[0] != branch:
                continue
            try:
                gap = abs((datetime.strptime(i['date'], '%Y-%m-%d') - datetime.strptime(dd, '%Y-%m-%d')).days) if dd and i['date'] else 0
            except ValueError:
                gap = 0
            if gap > 10:
                continue
            if best is None or gap < best[0]:
                best = (gap, k)
        if best:
            res[r] = (best[1], 'same amount (check)')
            taken.add(best[1])
    return res


def _rcv_track_from(cur, client):
    cur.execute("SELECT as_of, outstanding FROM rcv_balances WHERE client_name = ? AND kind = 'entered' ORDER BY as_of LIMIT 1", (client,))
    r = cur.fetchone()
    return (r[0], r[1]) if r else (None, None)


def _rcv_bank_for_utr(deps, utr):
    """Bank deposit for a statement UTR: the full UTR in the remarks, else its last 8 digits."""
    if not utr:
        return None
    u = utr.upper()
    tail = _re.sub(r'\D', '', u)[-8:]
    for d in deps:
        rem = str(d[1] or '').upper()
        if u in rem:
            return d
    if len(tail) == 8:
        for d in deps:
            if tail in _re.sub(r'\D', ' ', str(d[1] or '')).split() or tail in str(d[1] or ''):
                return d
    return None


def _rcv_invoice_status(cur, client, end, party_map, payer_map):
    """Invoice-wise status of a client on the end date.
    With client statements: Paid / Booked by client, not paid / Not in client statement, with TDS, debit notes and
    any other difference. Without: bank payments are put against the oldest invoices first."""
    invs = _rcv_client_invoices(cur, client, party_map, end)
    track_from, opening = _rcv_track_from(cur, client)
    cur.execute('SELECT line_key, src, kind, sub_type, ref, doc_ref, doc_date, amount, tds, net, utr, settle_date, cleared, '
                'clearing_doc, held FROM rcv_stmt_lines WHERE client_name = ?', (client,))
    cols = ('key', 'src', 'kind', 'sub_type', 'ref', 'doc_ref', 'doc_date', 'amount', 'tds', 'net', 'utr', 'settle_date',
            'cleared', 'clearing_doc', 'held')
    lines = [dict(zip(cols, r)) for r in cur.fetchall()]
    lines = [l for l in lines if (l['doc_date'] or l['settle_date'] or '') <= end]
    _rcv_fifo_generic(lines, end)
    for l in lines:  # cleared after the end date = not cleared yet on that date
        if l['cleared'] and (not l['settle_date'] or l['settle_date'] > end):
            l['cleared'] = 0
    cur.execute('SELECT txn_date, remarks, deposit, txn_id FROM rcv_bank_txns WHERE deposit > 0 AND txn_date <= ?', (end,))
    deps = cur.fetchall()
    out = {'client': client, 'end': end, 'track_from': track_from, 'opening': opening,
           'mode': 'statement' if lines else 'oldest first', 'invoices': [], 'unmatched_lines': [], 'payments_check': []}
    inv_rows = []
    if lines:
        res = _rcv_resolve(cur, client, invs, lines)
        per = {}
        unm = {}
        for l in lines:
            if l['kind'] == 'payment':
                continue
            k = res.get(l['doc_ref'], (None, None))[0] if l['doc_ref'] else None
            if k:
                per.setdefault(k, []).append(l)
            else:
                unm.setdefault(l['doc_ref'] or l['ref'], []).append(l)
        how = {v[0]: v[1] for v in res.values() if v[0]}
        ref_of = {v[0]: r for r, v in res.items() if v[0]}
        latest_stmt = max((l['doc_date'] or '' for l in lines), default=None)
        for k, i in invs.items():
            ls = per.get(k, [])
            if not ls and abs(i['billed']) < 0.5:
                continue  # zero-value invoice
            if not ls and track_from and i['date'] <= track_from:
                continue  # before the starting outstanding and not in any statement: part of the opening
            inv_l = [l for l in ls if l['kind'] == 'invoice']
            src = ls[0]['src'] if ls else None
            dn = round(sum(l['amount'] for l in ls if l['kind'] != 'invoice'), 2)
            tds = round(sum(l['tds'] or 0 for l in ls), 2)
            paid = any(l['cleared'] and not l['held'] for l in inv_l)
            booked_amt = round(sum(l['amount'] for l in inv_l), 2) if inv_l else None
            if src == 'zomato':
                received = round(sum(l['net'] or 0 for l in ls if l['cleared'] and not l['held']), 2)
            else:
                received = round((booked_amt or 0) - dn, 2) if paid else 0.0
            settle = max((l['settle_date'] or '' for l in inv_l if l['cleared']), default='') or None
            row = {**i, 'statement_ref': ref_of.get(k), 'matched_by': how.get(k), 'client_amount': booked_amt,
                   'debit_notes': dn, 'tds': tds, 'received': received if paid else 0.0, 'paid_on': settle if paid else None,
                   'utr': next((l['utr'] for l in inv_l if l['utr']), None) if paid else None}
            if paid:
                row['status'] = 'paid'
                row['other_diff'] = round(i['billed'] - received - tds - dn, 2)
                row['deducted'] = round(i['billed'] - received, 2)
                row['balance'] = 0.0
            elif inv_l:
                row['status'] = 'booked'
                row['other_diff'] = 0.0
                row['deducted'] = 0.0
                row['due_from_client'] = round((booked_amt or 0) - dn - tds, 2)
                row['balance'] = i['billed']
            else:
                row['status'] = 'pending'
                row['other_diff'] = row['deducted'] = 0.0
                row['balance'] = i['billed']
            inv_rows.append(row)
        for r, ls in unm.items():
            inv_l = [l for l in ls if l['kind'] == 'invoice']
            paid = any(l['cleared'] and not l['held'] for l in inv_l)
            src = ls[0]['src']
            out['unmatched_lines'].append({
                'doc_ref': r, 'date': min((l['doc_date'] or '' for l in ls), default=None),
                'types': ', '.join(sorted({l['sub_type'] for l in ls})),
                'client_amount': round(sum(l['amount'] for l in inv_l), 2) if inv_l else None,
                'debit_notes': round(sum(l['amount'] for l in ls if l['kind'] != 'invoice'), 2),
                'tds': round(sum(l['tds'] or 0 for l in ls), 2),
                'received': (round(sum(l['net'] or 0 for l in ls if l['cleared']), 2) if src == 'zomato'
                             else (round(sum(l['amount'] for l in inv_l) - sum(l['amount'] for l in ls if l['kind'] != 'invoice'), 2)
                                   if paid else 0.0)),
                'paid': paid, 'paid_on': max((l['settle_date'] or '' for l in inv_l if l['cleared']), default='') or None,
                'note': res.get(r, (None, None))[1]})
        # payments in the statements against the bank statement
        groups = {}
        for l in lines:
            if not l['cleared'] or not l['utr']:
                continue
            if l['src'] == 'zomato' and l['kind'] != 'payment':
                g = groups.setdefault(l['utr'], {'utr': l['utr'], 'date': l['settle_date'], 'amount': 0.0})
                g['amount'] += l['net'] or 0
            elif l['src'] != 'zomato' and l['kind'] == 'payment':
                g = groups.setdefault(l['utr'], {'utr': l['utr'], 'date': l['settle_date'], 'amount': 0.0})
                g['amount'] += l['amount'] or 0
        for g in sorted(groups.values(), key=lambda g: g['date'] or ''):
            d = _rcv_bank_for_utr(deps, g['utr'])
            g['amount'] = round(g['amount'], 2)
            g['bank_date'], g['bank_amount'] = (d[0], round(d[2], 2)) if d else (None, None)
            g['in_bank'] = bool(d) and abs(d[2] - g['amount']) <= 1.0
            out['payments_check'].append(g)
        out['statement_upto'] = latest_stmt
    else:
        # oldest first: payments after the starting outstanding pay it first, then invoices by control date
        cur.execute('SELECT txn_date, remarks, deposit FROM rcv_bank_txns WHERE deposit > 0 AND txn_date <= ?' +
                    (' AND txn_date > ?' if track_from else ''), (end, track_from) if track_from else (end,))
        pool = sum(dep for d, rem, dep in cur.fetchall() if _rcv_payer_client(rem, payer_map)[0] == client)
        out['paid_after_opening'] = round(pool, 2)
        pool -= (opening or 0)
        out['opening_left'] = round(max(0.0, -pool), 2)  # starting outstanding not yet paid off
        pool = max(0.0, pool)
        for k, i in sorted(invs.items(), key=lambda kv: (kv[1]['date'] or '', kv[0])):
            if (track_from and i['date'] <= track_from) or abs(i['billed']) < 0.5:
                continue
            take = max(0.0, min(pool, i['billed']))
            pool -= take
            row = {**i, 'received': round(take, 2), 'balance': round(i['billed'] - take, 2), 'debit_notes': 0.0, 'tds': 0.0,
                   'other_diff': 0.0, 'deducted': 0.0, 'matched_by': None, 'statement_ref': None, 'paid_on': None,
                   'status': 'paid' if i['billed'] - take <= 0.5 else ('part paid' if take > 0 else 'pending')}
            inv_rows.append(row)
        out['unapplied'] = round(pool, 2)  # paid more than all these invoices (advance)
    inv_rows.sort(key=lambda r: (r['date'] or '', r['invoice']))
    out['invoices'] = inv_rows
    s = {'paid': 0, 'booked': 0, 'pending': 0, 'part paid': 0}
    for r in inv_rows:
        s[r['status']] = s.get(r['status'], 0) + 1
    out['summary'] = {
        'invoices': len(inv_rows), **{k.replace(' ', '_'): v for k, v in s.items()},
        'pending_amount': round(sum(r['balance'] for r in inv_rows if r['status'] != 'paid'), 2),
        'booked_amount': round(sum(r['balance'] for r in inv_rows if r['status'] == 'booked'), 2),
        'not_in_statement_amount': round(sum(r['balance'] for r in inv_rows if r['status'] in ('pending', 'part paid')), 2),
        'tds': round(sum(r['tds'] for r in inv_rows if r['status'] == 'paid'), 2),
        'debit_notes': round(sum(r['debit_notes'] for r in inv_rows if r['status'] == 'paid'), 2),
        'other_diff': round(sum(r['other_diff'] for r in inv_rows if r['status'] == 'paid'), 2),
        'unmatched_lines': len(out['unmatched_lines']),
    }
    return out


def _rcv_deductions(st, lo, end):
    """Amount the client kept back (TDS, debit notes, other differences) on invoices paid between lo and end:
    it lowers the running outstanding together with the payment."""
    t = {'tds': 0.0, 'debit_notes': 0.0, 'other_diff': 0.0}
    if st.get('mode') != 'statement':
        return t
    for r in st['invoices']:
        if r['status'] == 'paid' and r.get('paid_on') and lo <= r['paid_on'] <= end:
            t['tds'] += r['tds']
            t['debit_notes'] += r['debit_notes']
            t['other_diff'] += r['other_diff']
    for u in st['unmatched_lines']:  # paid lines of invoices not in the Sales Report (older): TDS and debit notes are known
        if u['paid'] and u.get('paid_on') and lo <= u['paid_on'] <= end:
            t['tds'] += u['tds']
            t['debit_notes'] += u['debit_notes']
    return {k: round(v, 2) for k, v in t.items()}


@app.route('/receivables/invoices', methods=['GET'])
def receivables_invoices():
    """?client=&end= -> invoice-wise status of one client."""
    c = str(request.args.get('client') or '').strip()
    end = _to_iso_date(request.args.get('end')) or _ist_now().strftime('%Y-%m-%d')
    conn = _report_conn()
    try:
        cur = conn.cursor()
        party_map, payer_map = _rcv_maps(cur)
        return jsonify({'success': True, **_rcv_invoice_status(cur, c, end, party_map, payer_map)})
    finally:
        conn.close()


# ---------- Item tags: required on sales / B grade / mandi / dump entries; every purchase entry gets one ----------
_TAG_REQUIRED_ENDPOINTS = {'/insert_sale': 'Sales', '/insert_b_grade_sale': 'B grade sales',
                           '/insert_mandi_resale': 'Mandi resale', '/insert_dump_sale': 'Dump sale'}


def _setup_entry_tags():
    conn = get_db()
    try:
        cols = {r[1] for r in conn.execute('PRAGMA table_info(vendor_rejections)').fetchall()}
        if 'item_tag' not in cols:
            conn.execute('ALTER TABLE vendor_rejections ADD COLUMN item_tag TEXT')
        conn.commit()
    finally:
        conn.close()


def _item_tag_keys(cur, item):
    canon, aliases = _load_item_catalog(cur)
    return sorted(_keys_for_item(_resolve_item(item, canon, aliases) or item, aliases))


def _item_has_tags(cur, item):
    keys = _item_tag_keys(cur, item)
    if not keys:
        return False
    ph = ','.join('?' * len(keys))
    cur.execute(f"SELECT 1 FROM purchases WHERE norm_item(item) IN ({ph}) AND item_tag IS NOT NULL AND TRIM(item_tag) <> '' LIMIT 1",
                keys)
    return cur.fetchone() is not None


def _next_purchase_tag(cur, vendor, item, day_iso, taken=()):
    """Same format as the Generate button of Purchase Entry: VENDOR(3)-ITEM(3)-ddMMyy-serial."""
    v = str(vendor or '').strip().ljust(3, 'X')[:3].upper()
    i = str(item or '').strip().ljust(3, 'X')[:3].upper()
    try:
        day = datetime.strptime(day_iso, '%Y-%m-%d').strftime('%d%m%y')
    except (TypeError, ValueError):
        day = _ist_now().strftime('%d%m%y')
    prefix = f'{v}-{i}-{day}'
    cur.execute('SELECT item_tag FROM purchases WHERE item_tag LIKE ?', (prefix + '-%',))
    mx = 0
    for (t,) in cur.fetchall():
        try:
            mx = max(mx, int(str(t).split('-')[-1]))
        except (TypeError, ValueError):
            continue
    n = mx + 1
    while f'{prefix}-{n:04d}' in taken:
        n += 1
    return f'{prefix}-{n:04d}'


@app.before_request
def _enforce_entry_tags():
    """Purchase entry without a tag: one is made (every purchase entry has a tag).
    Sales / B grade / mandi / dump entry without a tag is refused when the item has tagged purchases."""
    if request.method != 'POST':
        return None
    ep = request.path.rstrip('/')
    if ep != '/insert_purchase' and ep not in _TAG_REQUIRED_ENDPOINTS:
        return None
    row = request.get_json(silent=True)
    if not isinstance(row, dict) or not str(row.get('item') or '').strip():
        return None
    if str(row.get('item_tag') or '').strip():
        row['item_tag'] = str(row['item_tag']).strip()
        return None
    conn = _report_conn()
    try:
        cur = conn.cursor()
        if ep == '/insert_purchase':
            day = _to_iso_date(row.get('ctrl_date')) or _to_iso_date(row.get('date')) or _ist_now().strftime('%Y-%m-%d')
            row['item_tag'] = _next_purchase_tag(cur, row.get('vendor'), row.get('item'), day)
            return None
        if not _item_has_tags(cur, row.get('item')):
            return None  # item never bought with a tag (e.g. a new / other item)
    finally:
        conn.close()
    msg = (f"{_TAG_REQUIRED_ENDPOINTS[ep]}: choose the item tag for {row.get('item')} - "
           "the tag (lot) the material was taken from is required.")
    return jsonify({'success': False, 'error': msg, 'message': msg, 'tag_required': True}), 400


@app.route('/purchase_tags', methods=['GET'])
def purchase_tags():
    """?item_name=&vendor=&po_number= -> purchase entries' tags of the item (newest first):
    [{tag, po_number, vendor, ctrl_date, qty_accept, unit}] - for Vendor Rejection."""
    item = request.args.get('item_name') or ''
    vendor = str(request.args.get('vendor') or '').strip().lower()
    po = str(request.args.get('po_number') or '').strip()
    conn = _report_conn()
    try:
        cur = conn.cursor()
        keys = _item_tag_keys(cur, item)
        if not keys:
            return jsonify([])
        ph = ','.join('?' * len(keys))
        cur.execute(f"SELECT item_tag, po_number, vendor, COALESCE(NULLIF(ctrl_date, ''), date), qty_accept, unit_accept, qty_receive "
                    f"FROM purchases WHERE norm_item(item) IN ({ph}) AND item_tag IS NOT NULL AND TRIM(item_tag) <> '' "
                    f"ORDER BY COALESCE(NULLIF(ctrl_date, ''), date) DESC, id DESC LIMIT 300", keys)
        out, seen = [], set()
        for t, p, v, d, qa, ua, qr in cur.fetchall():
            t = str(t).strip()
            if t.lower() in seen:
                continue
            if vendor and str(v or '').strip().lower() != vendor:
                continue
            if po and str(p or '').strip() != po:
                continue
            seen.add(t.lower())
            out.append({'tag': t, 'po_number': p, 'vendor': v, 'ctrl_date': str(d or '')[:10],
                        'qty_accept': qa if qa not in (None, '') else qr, 'unit': ua})
            if len(out) >= 60:
                break
        return jsonify(out)
    finally:
        conn.close()


def _ip_unit_key(unit):
    return _norm_unit(unit) or 'unit'


def _ip_saved_weights(cur):
    try:
        cur.execute('SELECT client_key, product_key, unit, kg_per_unit FROM client_unit_weights')
        return {(c, p, u): w for c, p, u, w in cur.fetchall() if w and w > 0}
    except sqlite3.OperationalError:
        return {}


def _ip_weight(saved, settings, cur, line, w_cache):
    """kg per piece / unit for a line: saved for this client > pack weight in the
    product name > the item's average weight per piece. (kg, source) or (None, None)."""
    item, is_pcs, client, ck, key, pname, q, unit, amt, d, needs = line
    w = saved.get((ck, key, _ip_unit_key(unit)))
    if w:
        return w, 'saved for this client'
    pk = None if is_pcs else _si_pack_kg(pname)
    if pk:
        return pk, 'weight in the product name'
    k = (item, d)
    if k not in w_cache:
        w_cache[k] = _weight_on(cur, item, d, settings)
    if w_cache[k]:
        return w_cache[k], 'item average weight per piece'
    return None, None


@app.route('/item_profit/weights', methods=['GET', 'POST'])
def item_profit_weights():
    """GET ?start&end -> client + product + unit sold in pieces / units (for items
    counted in kg) or in kg (items counted in pieces), with the weight per piece /
    unit that will be used (saved client-wise, or suggested). Shown before the report.
    POST {"rows": [{"client", "product_key", "product_name", "item", "unit", "kg_per_unit"}]}
    saves the weights client-wise (blank = removed)."""
    conn = _report_conn()
    try:
        cur = conn.cursor()
        if request.method == 'POST':
            now = _ist_now().isoformat(timespec='seconds')
            n = 0
            for r in (request.get_json(silent=True) or {}).get('rows') or []:
                ck, pk_, u = _client_norm(r.get('client')), r.get('product_key'), _ip_unit_key(r.get('unit'))
                if not pk_:
                    continue
                w = r.get('kg_per_unit')
                if w in (None, '') or _num(w) <= 0:
                    cur.execute('DELETE FROM client_unit_weights WHERE client_key = ? AND product_key = ? AND unit = ?', (ck, pk_, u))
                    continue
                cur.execute('INSERT OR REPLACE INTO client_unit_weights (client_key, client_name, product_key, product_name, '
                            'item_name, unit, kg_per_unit, updated_at) VALUES (?,?,?,?,?,?,?,?)',
                            (ck, (r.get('client') or '').strip(), pk_, r.get('product_name'), r.get('item'), u, _num(w), now))
                n += 1
            conn.commit()
            return jsonify({'success': True, 'saved': n})
        start = _to_iso_date(request.args.get('start') or '')
        end = _to_iso_date(request.args.get('end') or request.args.get('start') or '')
        if not start or not end:
            return jsonify({'success': False, 'message': 'start and end dates are needed (yyyy-MM-dd)'}), 400
        if end < start:
            start, end = end, start
        settings = _item_settings_map(cur)
        lines, _unm, _al = _ip_lines(cur, start, end)
        saved = _ip_saved_weights(cur)
        w_cache, groups = {}, {}
        for line in lines:
            if not line[10]:
                continue
            item, is_pcs, client, ck, key, pname, q, unit, amt, d, _n = line
            g = groups.setdefault((ck, key, _ip_unit_key(unit)), {
                'client': client or '(no client name)', 'product_key': key, 'product_name': pname, 'item': item,
                'item_unit': 'pcs' if is_pcs else 'kg', 'unit': unit or '', 'qty': 0.0, 'value': 0.0, 'lines': 0})
            g['qty'] += _num(q)
            g['value'] += _num(amt)
            g['lines'] += 1
            if 'kg_per_unit' not in g:
                w, src = _ip_weight(saved, settings, cur, line, w_cache)
                g['kg_per_unit'], g['source'] = (round(w, 4) if w else None), src
                g['saved'] = src == 'saved for this client'
        rows = sorted(groups.values(), key=lambda g: (g['saved'], g['kg_per_unit'] is not None, g['client'].lower(), g['item'].lower()))
        for g in rows:
            g['qty'] = round(g['qty'], 3)
            g['value'] = round(g['value'], 2)
        return jsonify({'success': True, 'start': start, 'end': end, 'rows': rows,
                        'missing': sum(1 for g in rows if g['kg_per_unit'] is None)})
    finally:
        conn.close()


def _item_profit_compute(start, end, rate_basis='day'):
    """Per item (and per control date): quantity sold and sales value from the
    uploaded Sales Report, cost = quantity sold x weighted average purchase rate,
    profit kept = sales value - cost.
    rate_basis 'day': purchases of that control date (none that day -> the period's
    average); 'period': the period's average for every day. A period without
    purchases uses the 30 days before the end date.
    Pieces / units of an item counted in kg (and kg of an item counted in pieces) are
    converted with the weight per piece / unit saved for that client (Admin confirms
    them before the report), else the weight in the product name or the item's
    average weight per piece; without one they are not costed."""
    conn = _report_conn()
    try:
        cur = conn.cursor()
        settings = _item_settings_map(cur)
        lines, unmatched, aliases = _ip_lines(cur, start, end)
        saved = _ip_saved_weights(cur)
        cur.execute("SELECT DISTINCT control_date FROM gpm_report_lines WHERE report_type = 'sales' AND control_date BETWEEN ? AND ?",
                    (start, end))
        covered = {r[0] for r in cur.fetchall()}
        items, w_cache = {}, {}
        credit = 0.0
        for line in lines:
            item, is_pcs, client, ck, key, pname, q, unit, amt, d, needs = line
            it = items.setdefault(item, {'days': {}, 'left_units': {}})
            dd = it['days'].setdefault(d, {'qty': 0.0, 'value': 0.0, 'left_value': 0.0, 'lines': 0})
            dd['value'] += _num(amt)
            dd['lines'] += 1
            if q is None:
                credit += _num(amt)  # credit note: value only
                continue
            fam, f = _unit_family(unit)
            if not needs:
                dd['qty'] += _num(q) * f if fam == 'weight' else _num(q)
                continue
            w, _src = _ip_weight(saved, settings, cur, line, w_cache)
            if w:
                dd['qty'] += (_num(q) * f / w) if is_pcs else (_num(q) * w)
            else:
                dd['left_value'] += _num(amt)
                lu = f"{(unit or 'unit')}"
                it['left_units'][lu] = it['left_units'].get(lu, 0.0) + _num(q)
        out, flags = [], []
        tot = {'qty_kg': 0.0, 'sales_value': 0.0, 'cost': 0.0, 'profit': 0.0, 'uncosted_value': 0.0}
        for item in sorted(items, key=str.lower):
            keys = sorted(_keys_for_item(item, aliases))
            is_pcs = _is_pcs_item(item)
            unit = 'pcs' if is_pcs else 'kg'
            w = _weight_on(cur, item, end, settings)
            wrows = _wap_rows(cur, keys, min(start, _shift_date(end, -30)), end, is_pcs, w)  # read once per item
            wap_period = _gpm_wap(cur, keys, start, end, is_pcs, w, rows=wrows)
            days, it_tot = [], {'qty': 0.0, 'value': 0.0, 'cost': 0.0, 'uncosted_value': 0.0, 'uncosted_qty': 0.0, 'qty_value': 0.0}
            notes = set()
            for d in sorted(items[item]['days']):
                x = items[item]['days'][d]
                wd = _weight_on(cur, item, d, settings) or w
                qty, left_value = x['qty'], x['left_value']
                wap = None
                if rate_basis == 'day':
                    wday = _gpm_wap(cur, keys, d, d, is_pcs, wd, rows=wrows)
                    if wday and wday['basis'] == 'period':
                        wap = dict(wday, basis='that day')
                if not wap and wap_period:
                    wap = dict(wap_period, basis='period average' if wap_period['basis'] == 'period' else 'last 30 days')
                cost = qty * wap['rate'] if wap else 0.0
                # sales in a unit that could not be converted are left out of the profit
                value_costed = (x['value'] - left_value) if wap else 0.0
                profit = value_costed - cost if wap else None
                if not wap:
                    notes.add('no purchase in the period or the 30 days before - not costed')
                    it_tot['uncosted_value'] += x['value']
                else:
                    it_tot['uncosted_value'] += x['value'] - value_costed
                it_tot['qty'] += qty
                it_tot['value'] += x['value']
                it_tot['qty_value'] += x['value'] - left_value
                it_tot['cost'] += cost
                days.append({'date': d, 'qty': round(qty, 3), 'sales_value': round(x['value'], 2),
                             'rate_per_unit_sold': round((x['value'] - left_value) / qty, 2) if qty else None,
                             'wap': wap['rate'] if wap else None, 'wap_basis': wap['basis'] if wap else None,
                             'cost': round(cost, 2), 'profit': None if profit is None else round(profit, 2),
                             'margin_percent': round(profit / value_costed * 100, 2) if profit is not None and value_costed else None})
            costed_value = it_tot['value'] - it_tot['uncosted_value']
            profit = costed_value - it_tot['cost']
            for lu, lq in items[item]['left_units'].items():
                notes.add(f"{lq:g} {lu} sold with no weight per {lu} - left out (enter the weight when the report asks)")
            out.append({'item': item, 'unit': unit, 'qty_sold': round(it_tot['qty'], 3), 'sales_value': round(it_tot['value'], 2),
                        'avg_sale_rate': round(it_tot['qty_value'] / it_tot['qty'], 2) if it_tot['qty'] else None,
                        'avg_purchase_rate': round(it_tot['cost'] / it_tot['qty'], 2) if it_tot['qty'] and it_tot['cost'] else None,
                        'cost': round(it_tot['cost'], 2), 'profit': round(profit, 2) if it_tot['cost'] else None,
                        'margin_percent': round(profit / costed_value * 100, 2) if it_tot['cost'] and costed_value else None,
                        'uncosted_value': round(it_tot['uncosted_value'], 2), 'notes': sorted(notes), 'days': days})
            tot['sales_value'] += it_tot['value']
            tot['cost'] += it_tot['cost']
            tot['uncosted_value'] += it_tot['uncosted_value']
        tot['profit'] = tot['sales_value'] - tot['uncosted_value'] - tot['cost']
        costed = tot['sales_value'] - tot['uncosted_value']
        missing = [d for d in _date_range(start, end) if d not in covered]
        if missing:
            flags.append({'code': 'sales_days_missing', 'message': f"No Sales Report for {len(missing)} control date(s): "
                          + ', '.join(missing[:10]) + (' ...' if len(missing) > 10 else ''), 'days': missing})
        if unmatched:
            names = sorted(unmatched, key=lambda n: -unmatched[n][1])
            flags.append({'code': 'unmatched_products', 'products': names[:50],
                          'message': f"{len(names)} Sales Report product(s) not matched to an item "
                                     f"({sum(v[1] for v in unmatched.values()):,.2f} of sales) - match them in Admin > GPM (product matching)"})
        if credit:
            flags.append({'code': 'credit_notes', 'message': f'Credit notes {credit:,.2f} taken off the sales value (no quantity)'})
        out.sort(key=lambda i: (i['profit'] is None, -(i['profit'] or 0)))
        return {'start': start, 'end': end, 'rate_basis': rate_basis, 'items': out, 'flags': flags,
                'totals': {'sales_value': round(tot['sales_value'], 2), 'cost': round(tot['cost'], 2),
                           'profit': round(tot['profit'], 2), 'uncosted_sales_value': round(tot['uncosted_value'], 2),
                           'margin_percent': round(tot['profit'] / costed * 100, 2) if costed and tot['cost'] else None,
                           'items': len(out)}}
    finally:
        conn.close()


def _item_profit_args():
    start = _to_iso_date(request.args.get('start') or '')
    end = _to_iso_date(request.args.get('end') or request.args.get('start') or '')
    if not start or not end:
        return None, None, None
    if end < start:
        start, end = end, start
    rb = 'period' if (request.args.get('rate_basis') or '') == 'period' else 'day'
    return start, end, rb


@app.route('/item_profit', methods=['GET'])
def item_profit():
    """?start&end (control dates)&rate_basis=day|period"""
    start, end, rb = _item_profit_args()
    if not start:
        return jsonify({'success': False, 'message': 'start and end dates are needed (yyyy-MM-dd)'}), 400
    return jsonify({'success': True, **_item_profit_compute(start, end, rb)})


@app.route('/item_profit/export', methods=['GET'])
def item_profit_export():
    start, end, rb = _item_profit_args()
    if not start:
        return jsonify({'success': False, 'message': 'start and end dates are needed (yyyy-MM-dd)'}), 400
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
    except ImportError:
        return jsonify({'success': False, 'message': 'The server needs the openpyxl package: pip install openpyxl'}), 500
    import io as _io
    from flask import send_file
    r = _item_profit_compute(start, end, rb)
    wb = Workbook()
    bold, fill = Font(bold=True), PatternFill('solid', fgColor='DDE3F0')

    def sheet(title, headers, data, first=False):
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        ws.append(headers)
        for c in ws[1]:
            c.font, c.fill = bold, fill
        for row in data:
            ws.append(row)
        for col in ws.columns:
            width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 50)
        ws.freeze_panes = 'A2'
    t = r['totals']
    sheet('Summary', ['', 'Value'], [
        ['Control dates', f'{start} to {end}'],
        ['Purchase rate', "that day's purchases (else period average)" if rb == 'day' else 'period average'],
        ['Sales value (Sales Report)', t['sales_value']], ['Cost (qty sold x weighted avg purchase rate)', t['cost']],
        ['Profit kept', t['profit']], ['Margin %', t['margin_percent']],
        ['Sales value not costed', t['uncosted_sales_value']]] + [['Note', f['message']] for f in r['flags']], first=True)
    sheet('Itemwise', ['Item', 'Unit', 'Qty sold', 'Sales value', 'Avg sale rate', 'Avg purchase rate', 'Cost', 'Profit kept',
                       'Margin %', 'Sales value not costed', 'Notes'],
          [[i['item'], i['unit'], i['qty_sold'], i['sales_value'], i['avg_sale_rate'], i['avg_purchase_rate'], i['cost'],
            i['profit'], i['margin_percent'], i['uncosted_value'], '; '.join(i['notes'])] for i in r['items']])
    sheet('Item by date', ['Control date', 'Item', 'Unit', 'Qty sold', 'Sales value', 'Sale rate', 'Purchase rate',
                           'Purchase rate from', 'Cost', 'Profit kept', 'Margin %'],
          [[d['date'], i['item'], i['unit'], d['qty'], d['sales_value'], d['rate_per_unit_sold'], d['wap'], d['wap_basis'],
            d['cost'], d['profit'], d['margin_percent']] for i in r['items'] for d in i['days']])
    buf = _io.BytesIO()
    wb.save(buf)
    return send_file(_io.BytesIO(buf.getvalue()), as_attachment=True, download_name=f'ITEM_PROFIT_{start}_to_{end}.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


# ---------- Rejection check: sent (sales entries) - billed (Sales Report) vs rejection received ----------
def _rejection_check_compute(start, end):
    """Per SO (Sales Report Order No) and item, Sales Report control dates start..end:
      sent     = sales entries of that SO (app)
      billed   = quantity invoiced in the Sales Report = accepted by the client
      expected = sent - billed  -> should be in Rejection Received against that SO
      entered  = rejection received entries of that SO
    Compared in the unit of the sales entry (pieces with pieces, kg with kg). Billed
    pieces / units are converted to kg (or kg to pieces) with the client-wise weight
    per piece / unit (Item Profit) when the units differ."""
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        settings = _item_settings_map(cur)

        def resolve(n):
            return _resolve_item(n, canon, aliases) or (str(n or '').strip() or None)
        cur.execute('SELECT product_key, item_name FROM gpm_product_map')
        pmap = {k: i for k, i in cur.fetchall()}
        saved_w = _ip_saved_weights(cur)
        cur.execute("SELECT l.product_key, l.product_name, l.qty, l.unit, COALESCE(l.so_number, i.so_number), "
                    "COALESCE(l.party, i.party), l.control_date, l.invoice_no "
                    "FROM gpm_report_lines l LEFT JOIN gpm_report_invoices i ON i.report_type = 'sales' "
                    "AND i.invoice_no = l.invoice_no AND i.control_date = l.control_date "
                    "WHERE l.report_type = 'sales' AND l.control_date BETWEEN ? AND ?", (start, end))
        lines = cur.fetchall()
        cur.execute("SELECT DISTINCT control_date FROM gpm_report_lines WHERE report_type = 'sales' AND control_date BETWEEN ? AND ?",
                    (start, end))
        covered = {r[0] for r in cur.fetchall()}
        billed, by_name, unmatched, no_so, so_party, so_date = {}, {}, {}, set(), {}, {}
        for key, pname, q, unit, so, party, d, inv in lines:
            if q is None:
                continue  # credit note
            k = _so_key(so) if so else ''
            if not k:
                if inv:
                    no_so.add(str(inv))
                continue
            item = pmap.get(key)
            item = _resolve_item(item, canon, aliases) if item else None
            if not item:
                if pname not in by_name:
                    by_name[pname] = _si_product_item(pname, canon, aliases)
                item = by_name[pname]
            if not item:
                unmatched[str(pname or key)] = 1
                continue
            so_party.setdefault(k, str(party or '').strip())
            so_date[k] = min(so_date.get(k, d), d)
            b = billed.setdefault((k, item), {'kg': 0.0, 'pcs': 0.0, 'units': [], 'products': set()})
            fam, f = _unit_family(unit)
            if fam == 'weight':
                b['kg'] += _num(q) * f
            else:
                b['pcs'] += _num(q)
                b['units'].append((key, pname, unit, _num(q), _client_norm(party)))
            b['products'].add(pname)
        if not billed:
            return {'start': start, 'end': end, 'rows': [], 'orders': [], 'totals': {}, 'flags': _rej_flags(
                start, end, covered, unmatched, no_so, set())}
        sos = {k for k, _ in billed}
        # sales entries of these SOs (any date)
        cur.execute('SELECT item, clint, quantity, unit, pcs, po_number, date FROM sales')
        sent, so_client = {}, {}
        for item, client, q, u, p, so, sd in cur.fetchall():
            for part in _re.split(r'[,;/&]+', str(so or '')):
                k = _so_key(part)
                if k in sos:
                    it = resolve(item)
                    s = sent.setdefault((k, it), {'kg': 0.0, 'pcs': 0.0, 'entries': 0})
                    s['kg'] += _qty_to_kg(q, u)
                    s['pcs'] += _entry_pcs(q, u, p, False)
                    s['entries'] += 1
                    so_client.setdefault(k, (client or '').strip())
                    break
        cur.execute("SELECT item, client_name, quantity, unit, pcs, po_number, COALESCE(NULLIF(ctrl_date, ''), date) FROM rejection_received")
        rej = {}
        for item, client, q, u, p, so, rd in cur.fetchall():
            for part in _re.split(r'[,;/&]+', str(so or '')):
                k = _so_key(part)
                if k in sos:
                    it = resolve(item)
                    r = rej.setdefault((k, it), {'kg': 0.0, 'pcs': 0.0, 'entries': 0, 'dates': set()})
                    r['kg'] += _qty_to_kg(q, u)
                    r['pcs'] += _entry_pcs(q, u, p, False)
                    r['entries'] += 1
                    if rd:
                        r['dates'].add(str(rd)[:10])
                    break
        rows, so_not_in_app = [], set()
        for (k, item) in sorted(set(billed) | {x for x in sent if x[0] in sos} | {x for x in rej if x[0] in sos}):
            b = billed.get((k, item), {'kg': 0.0, 'pcs': 0.0, 'units': [], 'products': set()})
            s = sent.get((k, item), {'kg': 0.0, 'pcs': 0.0, 'entries': 0})
            r = rej.get((k, item), {'kg': 0.0, 'pcs': 0.0, 'entries': 0, 'dates': set()})
            if not any(x[0] == k for x in sent):
                so_not_in_app.add(k)
                continue
            # unit of the sales entry: pieces when the entry has pieces and the bill is in pieces, else kg
            if s['pcs'] > 0 and (b['pcs'] > 0 or b['kg'] <= 0):
                unit = 'pcs'
            elif s['kg'] > 0:
                unit = 'kg'
            else:
                unit = 'pcs' if b['pcs'] > 0 else 'kg'
            note = ''
            bill = b[unit]
            other = 'kg' if unit == 'pcs' else 'pcs'
            if b[other] > 0:
                # part of the bill is in the other unit: convert with the client-wise weight
                conv, missing = 0.0, 0.0
                if other == 'pcs':
                    for key_, pn, u_, q_, ck in b['units']:
                        w = saved_w.get((ck, key_, _ip_unit_key(u_))) or _si_pack_kg(pn) or _weight_on(cur, item, so_date.get(k), settings)
                        if w:
                            conv += q_ * w
                        else:
                            missing += q_
                    bill += conv
                    note = f"billed {b['pcs']:g} pcs/units converted to {conv:g} kg" + (
                        f" ({missing:g} without a weight - enter it in Item Profit)" if missing else '')
                else:
                    w = _weight_on(cur, item, so_date.get(k), settings)
                    if w:
                        bill += b['kg'] / w
                        note = f"billed {b['kg']:g} kg converted to pcs at {w:g} kg per piece"
                    else:
                        note = f"billed {b['kg']:g} kg - no weight per piece to compare with pieces"
            sent_q, rej_q = s[unit], r[unit]
            if unit == 'pcs' and sent_q <= 0 and s['kg'] > 0:
                note = (note + '; ' if note else '') + 'sales entry only in kg'
            expected = round(sent_q - bill, 3)
            tol = 0.5 if unit == 'pcs' else 0.05
            diff = round(expected - rej_q, 3)
            if s['entries'] == 0:
                status = 'not in sales entries'
            elif expected < -tol:
                status = 'billed more than sent'
            elif abs(diff) <= tol:
                status = 'ok'
            elif rej_q <= 0:
                status = 'rejection not entered'
            elif diff > 0:
                status = 'rejection short'
            else:
                status = 'rejection more'
            rows.append({'so_number': k, 'client': so_client.get(k) or so_party.get(k, ''), 'date': so_date.get(k),
                         'item': item, 'unit': unit, 'sent': round(sent_q, 3), 'billed': round(bill, 3),
                         'expected_rejection': max(expected, 0.0) if status != 'billed more than sent' else expected,
                         'rejection_entered': round(rej_q, 3), 'difference': diff, 'status': status, 'note': note,
                         'rejection_dates': sorted(r['dates']), 'products': sorted(p for p in b['products'] if p)[:3]})
        rows.sort(key=lambda x: (x['date'] or '', x['client'].lower(), x['so_number'], x['item'].lower()))
        orders = {}
        for x in rows:
            o = orders.setdefault(x['so_number'], {'so_number': x['so_number'], 'client': x['client'], 'date': x['date'],
                                                   'lines': 0, 'mismatches': 0})
            o['lines'] += 1
            o['mismatches'] += x['status'] != 'ok'
        tot = {'lines': len(rows), 'ok': sum(1 for x in rows if x['status'] == 'ok'),
               'mismatches': sum(1 for x in rows if x['status'] != 'ok'),
               'rejection_not_entered': sum(1 for x in rows if x['status'] == 'rejection not entered'),
               'orders': len(orders), 'orders_with_mismatch': sum(1 for o in orders.values() if o['mismatches'])}
        for u in ('kg', 'pcs'):
            ur = [x for x in rows if x['unit'] == u and x['status'] not in ('not in sales entries',)]
            tot[u] = {'expected': round(sum(max(x['expected_rejection'], 0) for x in ur), 3),
                      'entered': round(sum(x['rejection_entered'] for x in ur), 3),
                      'missing': round(sum(max(x['difference'], 0) for x in ur), 3)}
        return {'start': start, 'end': end, 'rows': rows, 'orders': sorted(orders.values(), key=lambda o: (o['date'] or '', o['so_number'])),
                'totals': tot, 'flags': _rej_flags(start, end, covered, unmatched, no_so, so_not_in_app)}
    finally:
        conn.close()


def _rej_flags(start, end, covered, unmatched, no_so, so_not_in_app):
    flags = []
    missing = [d for d in _date_range(start, end) if d not in covered]
    if missing:
        flags.append({'code': 'sales_days_missing', 'message': f"No Sales Report uploaded for {len(missing)} control date(s): "
                      + ', '.join(missing[:10]) + (' ...' if len(missing) > 10 else '')})
    if unmatched:
        flags.append({'code': 'unmatched_products', 'products': sorted(unmatched)[:50],
                      'message': f"{len(unmatched)} Sales Report product(s) not matched to an item - match them in Admin > GPM (product matching)"})
    if no_so:
        flags.append({'code': 'invoice_no_so', 'message': f"{len(no_so)} invoice(s) have no Order No (SO) - not checked"})
    if so_not_in_app:
        flags.append({'code': 'so_not_in_app', 'message': f"{len(so_not_in_app)} SO(s) of the Sales Report have no sales entry in the app: "
                      + ', '.join(sorted(so_not_in_app)[:10])})
    return flags


def _rejection_check_args():
    start = _to_iso_date(request.args.get('start') or '')
    end = _to_iso_date(request.args.get('end') or request.args.get('start') or '')
    if not start or not end:
        return None, None
    return (start, end) if start <= end else (end, start)


@app.route('/rejection_check', methods=['GET'])
def rejection_check():
    """?start&end (Sales Report control dates)"""
    start, end = _rejection_check_args()
    if not start:
        return jsonify({'success': False, 'message': 'start and end dates are needed (yyyy-MM-dd)'}), 400
    return jsonify({'success': True, **_rejection_check_compute(start, end)})


@app.route('/rejection_check/export', methods=['GET'])
def rejection_check_export():
    start, end = _rejection_check_args()
    if not start:
        return jsonify({'success': False, 'message': 'start and end dates are needed (yyyy-MM-dd)'}), 400
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
    except ImportError:
        return jsonify({'success': False, 'message': 'The server needs the openpyxl package: pip install openpyxl'}), 500
    import io as _io
    from flask import send_file
    r = _rejection_check_compute(start, end)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Rejection check'
    ws.append(['Control date', 'SO', 'Client', 'Item', 'Unit', 'Sent (sales entries)', 'Billed (Sales Report)',
               'Rejection expected (sent - billed)', 'Rejection entered', 'Difference', 'Status', 'Note', 'Rejection entry dates'])
    for c in ws[1]:
        c.font, c.fill = Font(bold=True), PatternFill('solid', fgColor='DDE3F0')
    red = PatternFill('solid', fgColor='FBE3E3')
    for x in r['rows']:
        ws.append([x['date'], x['so_number'], x['client'], x['item'], x['unit'], x['sent'], x['billed'], x['expected_rejection'],
                   x['rejection_entered'], x['difference'], x['status'], x['note'], ', '.join(x['rejection_dates'])])
        if x['status'] != 'ok':
            ws.cell(row=ws.max_row, column=11).fill = red
    for col in ws.columns:
        width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
        ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 50)
    ws.freeze_panes = 'A2'
    ws2 = wb.create_sheet('Notes')
    for f in r['flags']:
        ws2.append([f['message']])
    buf = _io.BytesIO()
    wb.save(buf)
    return send_file(_io.BytesIO(buf.getvalue()), as_attachment=True, download_name=f'REJECTION_CHECK_{start}_to_{end}.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


def _si_fill_from_report(cur, sos, item_key, canon, aliases, flags):
    """SI fill rate: quantities invoiced in the uploaded Sales Report against each
    SO (invoice Order No). Kg lines count as kg, Pcs / unit / Pac / Btl / Box as pieces.
    Products are matched to items with the GPM product matches, else by name.
    Returns the control dates the Sales Report covers."""
    try:
        cur.execute('SELECT product_key, item_name FROM gpm_product_map')
        pmap = {k: i for k, i in cur.fetchall()}
        cur.execute("SELECT l.product_key, l.product_name, l.qty, l.unit, COALESCE(l.so_number, i.so_number), "
                    "COALESCE(l.party, i.party), l.invoice_no, l.control_date "
                    "FROM gpm_report_lines l LEFT JOIN gpm_report_invoices i ON i.report_type = 'sales' "
                    "AND i.invoice_no = l.invoice_no AND i.control_date = l.control_date WHERE l.report_type = 'sales'")
        rows = cur.fetchall()
        cur.execute("SELECT DISTINCT control_date FROM gpm_report_lines WHERE report_type = 'sales' AND control_date IS NOT NULL")
        covered = {r[0] for r in cur.fetchall()}
    except sqlite3.OperationalError:
        return set()
    unmatched, no_so, by_name = {}, set(), {}
    for key, pname, q, unit, so, party, inv, cd in rows:
        if q is None:
            continue  # credit note / no quantity
        k = _fill_so_key(so) if so else ''
        if not k:
            if inv:
                no_so.add(str(inv))
            continue
        if k not in sos:
            continue
        item = pmap.get(key)
        if not item:
            if pname not in by_name:
                by_name[pname] = _si_product_item(pname, canon, aliases)
            item = by_name[pname]
        if not item:
            u = unmatched.setdefault(str(pname or key), 0)
            unmatched[str(pname or key)] = u + 1
            continue
        ik, iname = item_key(item)
        if not ik:
            continue
        so = sos[k]
        fam, f = _unit_family(unit)
        kg = _num(q) * f if fam == 'weight' else 0.0
        pc = _num(q) if fam != 'weight' else 0.0
        if fam != 'weight':
            pk = _si_pack_kg(pname)  # packs of a fixed weight also count as kg (SO in kg)
            if pk:
                kg = pc * pk
        bucket = so['sent'] if ik in so['items'] else so['extra']
        s_ = bucket.setdefault(ik, {'item': iname, 'kg': 0.0, 'pcs': 0.0, 'entries': 0})
        s_['kg'] += kg
        s_['pcs'] += pc
        s_['entries'] += 1
    if unmatched:
        names = sorted(unmatched, key=lambda n: -unmatched[n])
        flags.append({'code': 'unmatched_products', 'products': names[:50], 'message': (
            f"{len(names)} Sales Report product(s) could not be matched to an item (e.g. {', '.join(names[:3])}) - "
            "match them in Admin > GPM (product matching) and calculate again")})
    if no_so:
        flags.append({'code': 'invoice_no_so', 'message': (
            f"{len(no_so)} invoice(s) in the Sales Report have no Order No, so they cannot be matched to an SO "
            f"(e.g. {', '.join(sorted(no_so)[:5])})")})
    return covered


def _fill_compute(start, end, client=None, tolerance=0.0, include_future=False, exclude_unsent=False, source='dispatch'):
    conn = sqlite3.connect(db_path, timeout=30)
    _register_iso_date(conn)
    cur = conn.cursor()
    try:
        canon, aliases = _load_item_catalog(cur)
        settings = _item_settings_map(cur)

        def item_key(name):
            r = _resolve_item(name, canon, aliases)
            return _norm_item(r or name), (r or str(name or '').strip())

        today = datetime.now().strftime('%Y-%m-%d')
        cur.execute("SELECT id, client_name, so_number, iso_date(date_of_dispatch) FROM generated_sos "
                    "WHERE iso_date(date_of_dispatch) BETWEEN ? AND ?", (start, end))
        sos = {}
        future = 0
        for sid, cname, sno, d in cur.fetchall():
            if client and _fill_client_key(cname) != _fill_client_key(client):
                continue
            if d > today and not include_future:
                future += 1
                continue
            k = _fill_so_key(sno)
            if not k:
                continue
            so = sos.setdefault(k, {'so_number': str(sno).strip(), 'client': (cname or '').strip(), 'date': d,
                                    'ids': [], 'items': {}, 'sent': {}, 'extra': {}})
            so['ids'].append(sid)
        if not sos:
            return _fill_empty(start, end, future)
        id_to_so = {i: k for k, s in sos.items() for i in s['ids']}
        ids = list(id_to_so)
        for chunk in range(0, len(ids), 500):
            part = ids[chunk:chunk + 500]
            cur.execute(f"SELECT so_id, item_name, quantity_kg, quantity_pcs FROM so_items "
                        f"WHERE so_id IN ({','.join('?' * len(part))})", part)
            for sid, item, qkg, qpcs in cur.fetchall():
                ik, iname = item_key(item)
                if not ik:
                    continue
                line = sos[id_to_so[sid]]['items'].setdefault(ik, {'item': iname, 'kg': 0.0, 'pcs': 0.0})
                line['kg'] += _num(qkg)
                line['pcs'] += _num(qpcs)

        pre_flags = []
        if source == 'invoice':
            # Sales Report (invoices) -> SO, by the invoice's Order No
            covered = _si_fill_from_report(cur, sos, item_key, canon, aliases, pre_flags)
            # SOs whose control date has no Sales Report uploaded: not invoiced yet / report missing
            missing_days = sorted({s['date'] for s in sos.values() if s['date'] not in covered and not s['sent'] and not s['extra']})
            if missing_days:
                sos = {k: s for k, s in sos.items() if s['date'] in covered or s['sent'] or s['extra']}
                pre_flags.append({'code': 'report_missing', 'days': missing_days, 'message': (
                    f"No Sales Report uploaded for {len(missing_days)} control date(s): "
                    + ', '.join(missing_days[:10]) + (' ...' if len(missing_days) > 10 else '')
                    + ' - their SOs were left out. Upload the Sales Report for these dates.')})
                if not sos:
                    e = _fill_empty(start, end, future)
                    e['flags'] = pre_flags + e['flags']
                    e['source'] = source
                    return e
        else:
            # sales -> SO
            cur.execute('SELECT item, clint, quantity, unit, pcs, po_number FROM sales WHERE po_number IS NOT NULL')
            for item, clint, qty, unit, pcs, pon in cur.fetchall():
                cands = [_fill_so_key(p) for p in _re.split(r'[,;/&]+', str(pon or ''))]
                cands = [c for c in cands if c in sos]
                if not cands:
                    continue
                ik, iname = item_key(item)
                if not ik:
                    continue
                target = None
                for c in cands:  # SO of this client that has the item
                    if ik in sos[c]['items'] and (not clint or _fill_client_key(clint) == _fill_client_key(sos[c]['client'])):
                        target = c
                        break
                if target is None:
                    target = next((c for c in cands if ik in sos[c]['items']), cands[0])
                so = sos[target]
                u = _norm_unit(unit)
                kg = _qty_to_kg(qty, unit) if u not in _COUNT_UNITS or u in _PCS_UNITS else 0.0
                pc = _entry_pcs(qty, unit, pcs, False)
                bucket = so['sent'] if ik in so['items'] else so['extra']
                s = bucket.setdefault(ik, {'item': iname, 'kg': 0.0, 'pcs': 0.0, 'entries': 0})
                s['kg'] += kg
                s['pcs'] += pc
                s['entries'] += 1

        tol = max(0.0, float(tolerance or 0)) / 100.0
        lines, extra, flags = [], [], []
        # SOs with no sales entry at all: cancelled, or the sales were not entered
        unsent = [{'so_number': s['so_number'], 'client': s['client'], 'date': s['date'], 'lines': len(s['items'])}
                  for s in sos.values() if not s['sent'] and not s['extra'] and s['items']]
        if exclude_unsent:
            sos = {k: s for k, s in sos.items() if s['sent'] or s['extra']}
        for so in sos.values():
            for ik, o in so['items'].items():
                sent = so['sent'].get(ik, {'kg': 0.0, 'pcs': 0.0, 'entries': 0})
                for unit in ('kg', 'pcs'):
                    ordered = round(o[unit], 3)
                    if ordered <= 0:
                        continue
                    other = 'pcs' if unit == 'kg' else 'kg'
                    disp = sent[unit]
                    note = ''
                    if disp <= 0 and sent[other] > 0 and o[other] <= 0:
                        w = _weight_on(cur, o['item'], so['date'], settings)
                        if w:
                            disp = sent[other] / w if unit == 'pcs' else sent[other] * w
                            note = (f"converted: {round(sent[other], 3)} {other} sent, "
                                    f"{w} kg per piece")
                        else:
                            note = f"sent {round(sent[other], 3)} {other} only - enter the avg weight per piece to compare"
                            flags.append({'code': 'unit_mismatch', 'so_number': so['so_number'], 'client': so['client'],
                                          'item': o['item'], 'message': f"SO {so['so_number']} {o['item']}: ordered in {unit}, {note}"})
                    disp = round(disp, 3)
                    filled = min(disp, ordered)
                    full = disp >= ordered * (1 - tol) - 1e-9
                    if full:
                        filled = ordered
                    pct = round(filled / ordered * 100, 1)
                    status = 'full' if full else ('not sent' if disp <= 0 else 'short')
                    lines.append({
                        'so_number': so['so_number'], 'date': so['date'], 'client': so['client'],
                        'item': o['item'], 'item_key': ik, 'unit': unit, 'ordered': ordered, 'dispatched': disp,
                        'filled': round(filled, 3), 'short': round(max(0.0, ordered - disp), 3),
                        'excess': round(max(0.0, disp - ordered), 3), 'fill_percent': pct,
                        'status': status, 'note': note, 'entries': sent['entries'],
                    })
            for ik, s in so['extra'].items():
                extra.append({'so_number': so['so_number'], 'date': so['date'], 'client': so['client'],
                              'item': s['item'], 'kg': round(s['kg'], 3), 'pcs': round(s['pcs'], 3), 'entries': s['entries']})

        def agg(rows):
            out = {'lines': len(rows), 'full_lines': sum(1 for r in rows if r['status'] == 'full'),
                   'short_lines': sum(1 for r in rows if r['status'] == 'short'),
                   'not_sent_lines': sum(1 for r in rows if r['status'] == 'not sent')}
            for unit in ('kg', 'pcs'):
                ur = [r for r in rows if r['unit'] == unit]
                o = sum(r['ordered'] for r in ur)
                f = sum(r['filled'] for r in ur)
                out[unit] = {'lines': len(ur), 'ordered': round(o, 3), 'dispatched': round(sum(r['dispatched'] for r in ur), 3),
                             'filled': round(f, 3), 'short': round(sum(r['short'] for r in ur), 3),
                             'excess': round(sum(r['excess'] for r in ur), 3),
                             'fill_percent': round(f / o * 100, 1) if o > 0 else None}
            out['line_fill_percent'] = round(out['full_lines'] / len(rows) * 100, 1) if rows else None
            out['avg_fill_percent'] = round(sum(r['fill_percent'] for r in rows) / len(rows), 1) if rows else None
            return out

        def group(keyf, labelf):
            g = {}
            for r in lines:
                g.setdefault(keyf(r), []).append(r)
            res = []
            for k, rows in g.items():
                a = agg(rows)
                a.update(labelf(rows[0]))
                a['orders'] = len({r['so_number'] for r in rows})
                a['full_orders'] = sum(1 for s in {r['so_number'] for r in rows}
                                       if all(x['status'] == 'full' for x in rows if x['so_number'] == s))
                res.append(a)
            res.sort(key=lambda a: (a['avg_fill_percent'] if a['avg_fill_percent'] is not None else 999))
            return res

        clients = group(lambda r: _fill_client_key(r['client']), lambda r: {'client': r['client']})
        items = group(lambda r: r['item_key'], lambda r: {'item': r['item']})
        client_items = group(lambda r: (_fill_client_key(r['client']), r['item_key']),
                             lambda r: {'client': r['client'], 'item': r['item']})
        orders = group(lambda r: r['so_number'], lambda r: {'so_number': r['so_number'], 'client': r['client'], 'date': r['date']})
        overall = agg(lines)
        overall['orders'] = len(sos)
        overall['full_orders'] = sum(1 for o in orders if o['full_lines'] == o['lines'])
        if future:
            flags.append({'code': 'future_sos', 'message': f'{future} SO(s) with a later dispatch date were left out'})
        if unsent:
            flags.append({'code': 'unsent_sos', 'message': (
                f"{len(unsent)} SO(s) have no sales entry at all - cancelled, or the sales were not entered? "
                + ('Left out of the fill rate.' if exclude_unsent else 'Counted as 0 % (turn on "leave out SOs with no sales" to skip them).'))})
        if extra:
            flags.append({'code': 'not_in_so', 'message': f'{len(extra)} item(s) were sent on an SO that did not order them (see "Not in SO")'})
        lines.sort(key=lambda r: (r['date'], r['client'].lower(), r['so_number'], r['item'].lower(), r['unit']))
        flags = pre_flags + flags
        if source == 'invoice':
            for f in flags:  # same checks, invoice words
                f['message'] = (f['message'].replace('have no sales entry at all - cancelled, or the sales were not entered?',
                                                     'have no invoice in the Sales Report - cancelled, or not billed?')
                                .replace('"leave out SOs with no sales"', '"leave out SOs with no invoice"')
                                .replace('were sent on an SO that did not order them', 'were invoiced on an SO that did not order them')
                                .replace(', sent ', ', invoiced ').replace(' sent ', ' invoiced '))
        dates = group(lambda r: r['date'], lambda r: {'date': r['date']})
        dates.sort(key=lambda a: a['date'])
        return {'source': source, 'dates': dates,
                'start': start, 'end': end, 'tolerance_percent': round(tol * 100, 2), 'overall': overall,
                'clients': clients, 'items': items, 'client_items': client_items, 'orders': orders,
                'lines': lines, 'not_in_so': extra, 'unsent_orders': unsent, 'excluded_unsent': bool(exclude_unsent),
                'flags': flags}
    finally:
        conn.close()


def _fill_empty(start, end, future=0):
    z = {'lines': 0, 'full_lines': 0, 'short_lines': 0, 'not_sent_lines': 0, 'orders': 0, 'full_orders': 0,
         'line_fill_percent': None, 'avg_fill_percent': None,
         'kg': {'lines': 0, 'ordered': 0, 'dispatched': 0, 'filled': 0, 'short': 0, 'excess': 0, 'fill_percent': None},
         'pcs': {'lines': 0, 'ordered': 0, 'dispatched': 0, 'filled': 0, 'short': 0, 'excess': 0, 'fill_percent': None}}
    flags = [{'code': 'future_sos', 'message': f'{future} SO(s) with a later dispatch date were left out'}] if future else []
    return {'source': 'dispatch', 'dates': [], 'start': start, 'end': end, 'tolerance_percent': 0, 'overall': z, 'clients': [], 'items': [],
            'client_items': [], 'orders': [], 'lines': [], 'not_in_so': [], 'unsent_orders': [], 'excluded_unsent': False,
            'flags': flags}


def _fill_args():
    start = _to_iso_date(request.args.get('start') or '')
    end = _to_iso_date(request.args.get('end') or request.args.get('start') or '')
    if not start or not end:
        return None, jsonify({'success': False, 'message': 'start and end dates are needed (yyyy-MM-dd)'}), 400
    if end < start:
        start, end = end, start
    try:
        tol = float(request.args.get('tolerance') or 0)
    except ValueError:
        tol = 0.0
    return {'start': start, 'end': end, 'client': (request.args.get('client') or '').strip() or None,
            'tolerance': tol, 'include_future': request.args.get('include_future') in ('1', 'true', 'yes'),
            'exclude_unsent': request.args.get('exclude_unsent') in ('1', 'true', 'yes'),
            'source': 'invoice' if (request.args.get('source') or '').lower() in ('invoice', 'si', 'sales_report') else 'dispatch'}, None, None


@app.route('/fill_rate', methods=['GET'])
def fill_rate():
    """Fill rate of SOs dispatched between start and end (SO dispatch date)."""
    a, err, code = _fill_args()
    if err:
        return err, code
    return jsonify({'success': True, **_fill_compute(**a)})


@app.route('/fill_rate/clients', methods=['GET'])
def fill_rate_clients():
    conn = get_db()
    try:
        rows = conn.execute("SELECT DISTINCT TRIM(client_name) FROM generated_sos WHERE TRIM(COALESCE(client_name,'')) != '' "
                            "ORDER BY 1 COLLATE NOCASE").fetchall()
    finally:
        conn.close()
    seen, out = set(), []
    for (c,) in rows:
        k = _fill_client_key(c)
        if k not in seen:
            seen.add(k)
            out.append(c)
    return jsonify({'success': True, 'clients': out})


def _fill_xlsx(a):
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
    except ImportError:
        raise RuntimeError('The server needs the openpyxl package: pip install openpyxl')
    import io as _io
    r = _fill_compute(**a)
    wb = Workbook()
    bold = Font(bold=True)
    head_fill = PatternFill('solid', fgColor='DDE3F0')
    red = PatternFill('solid', fgColor='FBE3E3')

    def sheet(title, headers, rows, first=False, pct_col=None):
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        ws.append(headers)
        for c in ws[1]:
            c.font, c.fill = bold, head_fill
        for row in rows:
            ws.append(row)
            if pct_col is not None and isinstance(row[pct_col], (int, float)) and row[pct_col] < 100:
                ws.cell(row=ws.max_row, column=pct_col + 1).fill = red
        for col in ws.columns:
            width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 50)
        ws.freeze_panes = 'A2'
        return ws

    o = r['overall']
    si = r.get('source') == 'invoice'
    sheet('Summary', ['', 'Value'], [
        ['Fill rate', 'SI fill rate - SO vs Sales Report invoices' if si else 'Dispatch fill rate - SO vs sales entries'],
        ['Period (SO dispatch / control date)', f"{r['start']} to {r['end']}"],
        ['Client', a.get('client') or 'All clients'],
        ['Tolerance %', r['tolerance_percent']],
        ['SOs with no sales entry', f"{len(r['unsent_orders'])} ({'left out' if r['excluded_unsent'] else 'counted as 0 %'})"],
        ['SOs', o['orders']], ['SOs fully filled', o['full_orders']],
        ['Order lines', o['lines']], ['Lines fully filled', o['full_lines']],
        ['Lines short', o['short_lines']], ['Lines not sent', o['not_sent_lines']],
        ['Line fill % (lines fully filled)', o['line_fill_percent']],
        ['Overall fill % (average of lines)', o['avg_fill_percent']],
        ['Kg ordered', o['kg']['ordered']], ['Kg sent', o['kg']['dispatched']], ['Kg short', o['kg']['short']],
        ['Kg extra', o['kg']['excess']], ['Kg fill %', o['kg']['fill_percent']],
        ['Pcs ordered', o['pcs']['ordered']], ['Pcs sent', o['pcs']['dispatched']], ['Pcs short', o['pcs']['short']],
        ['Pcs extra', o['pcs']['excess']], ['Pcs fill %', o['pcs']['fill_percent']],
    ] + [['Note', f['message']] for f in r['flags'] if f['code'] != 'unit_mismatch'], first=True)

    def grow(g, label):
        return label + [g['orders'], g['full_orders'], g['lines'], g['full_lines'], g['avg_fill_percent'], g['line_fill_percent'],
                        g['kg']['ordered'], g['kg']['dispatched'], g['kg']['short'], g['kg']['excess'], g['kg']['fill_percent'],
                        g['pcs']['ordered'], g['pcs']['dispatched'], g['pcs']['short'], g['pcs']['excess'], g['pcs']['fill_percent']]
    gh = ['SOs', 'SOs full', 'Lines', 'Lines full', 'Fill % (avg of lines)', 'Line fill %',
          'Kg ordered', 'Kg sent', 'Kg short', 'Kg extra', 'Kg fill %',
          'Pcs ordered', 'Pcs sent', 'Pcs short', 'Pcs extra', 'Pcs fill %']
    if si:
        gh = [h.replace('sent', 'invoiced') for h in gh]
    sheet('Datewise', ['Control date'] + gh, [grow(g, [g['date']]) for g in r.get('dates', [])], pct_col=5)
    sheet('Clientwise', ['Client'] + gh, [grow(g, [g['client']]) for g in r['clients']], pct_col=5)
    sheet('Itemwise', ['Item'] + gh, [grow(g, [g['item']]) for g in r['items']], pct_col=5)
    sheet('Client-Item', ['Client', 'Item'] + gh,
          [grow(g, [g['client'], g['item']]) for g in sorted(r['client_items'], key=lambda g: (g['client'].lower(), g['item'].lower()))],
          pct_col=6)
    sheet('SO lines', ['SO date', 'SO number', 'Client', 'Item', 'Unit', 'Ordered', 'Invoiced' if si else 'Sent', 'Short', 'Extra', 'Fill %', 'Status', 'Note'],
          [[l['date'], l['so_number'], l['client'], l['item'], l['unit'], l['ordered'], l['dispatched'], l['short'],
            l['excess'], l['fill_percent'], l['status'], l['note']] for l in r['lines']], pct_col=9)
    sheet('Not in SO', ['SO date', 'SO number', 'Client', 'Item', 'Kg sent', 'Pcs sent', 'Entries'],
          [[x['date'], x['so_number'], x['client'], x['item'], x['kg'], x['pcs'], x['entries']] for x in r['not_in_so']])
    sheet('SOs with no sales', ['SO date', 'SO number', 'Client', 'Lines'],
          [[x['date'], x['so_number'], x['client'], x['lines']] for x in r['unsent_orders']])
    buf = _io.BytesIO()
    wb.save(buf)
    who = _re.sub(r'[^A-Za-z0-9]+', '_', a.get('client') or 'ALL').strip('_')
    return buf.getvalue(), f"{'SI' if si else 'DISPATCH'}_FILL_RATE_{who}_{r['start']}_to_{r['end']}.xlsx"


@app.route('/fill_rate/export', methods=['GET'])
def fill_rate_export():
    a, err, code = _fill_args()
    if err:
        return err, code
    try:
        data, name = _fill_xlsx(a)
    except RuntimeError as e:
        return jsonify({'success': False, 'message': str(e)}), 500
    import io as _io
    from flask import send_file
    return send_file(_io.BytesIO(data), as_attachment=True, download_name=name,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


# ---------- FMD: POs of a vendor around the CTRL date (back-dated entries too) ----------
@app.route('/fmd/po_options', methods=['GET'])
def fmd_po_options():
    """?vendor=<name>&date=yyyy-MM-dd[&days=7]
    PO numbers of the vendor (spelling / case / spaces ignored) with all their
    items, nearest expected date first. POs expected within +-days of the date
    are marked date_match; older / later POs of the vendor follow, so a
    back-dated FMD entry always finds its PO."""
    vendor = (request.args.get('vendor') or '').strip()
    ref = _to_iso_date(request.args.get('date')) or datetime.now().strftime('%Y-%m-%d')
    try:
        days = max(0, min(60, int(request.args.get('days') or 7)))
    except ValueError:
        days = 7
    if not vendor:
        return jsonify({'success': False, 'message': 'vendor is required'}), 400
    key = _re.sub(r'\s+', ' ', vendor.lower())
    conn = get_db()
    _register_iso_date(conn)
    try:
        rows = conn.execute(
            "SELECT po_number, item_name, qty_ordered, unit, iso_date(expected_date), vendor_name FROM generated_pos "
            "WHERE TRIM(COALESCE(po_number, '')) != ''").fetchall()
    finally:
        conn.close()
    pos = {}
    for pno, item, qty, unit, exp, vname in rows:
        if _re.sub(r'\s+', ' ', str(vname or '').strip().lower()) != key:
            continue
        p = pos.setdefault(str(pno).strip(), {'po_number': str(pno).strip(), 'vendor_name': vname,
                                              'expected_date': exp or '', 'items': []})
        if item and item not in p['items']:
            p['items'].append(item)
        if exp and (not p['expected_date'] or exp < p['expected_date']):
            p['expected_date'] = exp

    def gap(d):
        try:
            return abs((datetime.strptime(d, '%Y-%m-%d') - datetime.strptime(ref, '%Y-%m-%d')).days)
        except ValueError:
            return 10 ** 6
    out = []
    for p in pos.values():
        g = gap(p['expected_date'])
        p['days_from_date'] = None if g == 10 ** 6 else g
        p['date_match'] = g <= days
        p['same_date'] = g == 0
        p['item_name'] = ', '.join(p['items'])
        out.append(p)
    out.sort(key=lambda p: (not p['date_match'], gap(p['expected_date']), p['po_number']))
    return jsonify({'success': True, 'vendor': vendor, 'date': ref, 'data': out[:200]})


# =====================================================================
# Expense sheet (LMD / FMD paid) for GPM
# =====================================================================
# Upload: Admin > GPM Analysis > Upload Reports > Expense Sheet (.xlsx).
# Each row: date (control date preferred), expense head / category, description,
# paid to, amount / amount paid. Every category is marked LMD, FMD, LMD+FMD
# (not split) or "not LMD/FMD" - guessed from its name, changeable in the app.
_EXPENSE_KINDS = ('lmd', 'fmd', 'logistics', 'other')
_EXP_HDR_HINTS = ('date', 'paid', 'amount', 'expense', 'category', 'head', 'type', 'particular', 'description',
                  'vehicle', 'vendor', 'party', 'remark', 'narration', 'mode', 'payment', 'total', 'driver',
                  'lmd', 'fmd', 'purpose', 'details', 'name')


def _setup_expense_tables():
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('''CREATE TABLE IF NOT EXISTS gpm_expense_rows (
            id INTEGER PRIMARY KEY AUTOINCREMENT, upload_id INTEGER, control_date TEXT, date_source TEXT,
            category TEXT, category_key TEXT, description TEXT, party TEXT, amount REAL, paid REAL)''')
        cur.execute('CREATE INDEX IF NOT EXISTS idx_gpm_exp_date ON gpm_expense_rows (control_date)')
        cur.execute('''CREATE TABLE IF NOT EXISTS gpm_expense_category_map (
            category_key TEXT PRIMARY KEY, category TEXT, kind TEXT, updated_at TEXT)''')
        conn.commit()
    finally:
        conn.close()


def _expense_kind_guess(text):
    t = ' ' + _re.sub(r'[^a-z0-9]+', ' ', str(text or '').lower()) + ' '
    if _re.search(r' lmd | last ?mile| deliver| dispatch| client| customer', t):
        return 'lmd'
    if _re.search(r' fmd | first ?mile| pick ?up| vendor| mandi| procure| farm| collection', t):
        return 'fmd'
    if _re.search(r'transport|freight|vehicle|tempo|truck|cartage|logistic|diesel|petrol|fuel| toll|driver|'
                  r'courier|porter| cab | auto | bike|rickshaw|loading|unloading|km ', t):
        return 'logistics'
    return 'other'


def _parse_expense_workbook(data):
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise RuntimeError('The server needs the openpyxl package: pip install openpyxl')
    import io as _io
    wb = load_workbook(_io.BytesIO(data), data_only=True, read_only=True)
    out, info = [], {'sheets': {}}
    for ws in wb.worksheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        best, best_score = None, 0
        for i, r in enumerate(rows[:20]):
            hs = [_hnorm(c) for c in r]
            score = sum(1 for h in hs if h and len(h) < 60 and any(k in h for k in _EXP_HDR_HINTS))
            if score > best_score:
                best, best_score = i, score
        if best is None or best_score < 2:
            continue
        headers = [_hnorm(c) for c in rows[best]]
        body = [r for r in rows[best + 1:] if any(c not in (None, '') for c in r)]
        c_ctrl = _pick_col(headers, ('control', 'date'), ('ctrl', 'date'))
        c_date = _pick_col(headers, ('expense', 'date'), ('payment', 'date'), ('paid', 'date'), 'date',
                           exclude=('due', 'control', 'ctrl'))
        c_paid = _pick_col(headers, ('amount', 'paid'), ('paid', 'amount'), 'paid',
                           exclude=(' to', 'by', 'status', 'mode', 'date', 'due', 'balance', 'unpaid'))
        c_amt = _pick_col(headers, ('total', 'amount'), ('expense', 'amount'), 'amount', 'total', 'expense',
                          exclude=('paid', 'due', 'balance', 'tax', 'gst', 'date', 'head', 'type', 'category'))
        c_cat = _pick_col(headers, ('expense', 'head'), ('expense', 'type'), ('expense', 'category'), 'category', 'head',
                          'type', 'nature', 'account', 'ledger', exclude=('date', 'amount', 'paid', 'vehicle'))
        c_desc = _pick_col(headers, 'description', 'particular', 'narration', 'remark', 'details', 'purpose', 'reason',
                           exclude=('amount', 'date'))
        c_party = _pick_col(headers, ('paid', 'to'), 'party', 'vendor', 'transporter', 'driver', 'payee', 'name',
                            exclude=('item', 'product', 'amount', 'date'))
        info['sheets'][ws.title] = {
            'columns': {k: headers[v] for k, v in (('control_date', c_ctrl), ('date', c_date), ('category', c_cat),
                        ('description', c_desc), ('paid_to', c_party), ('amount', c_amt), ('paid', c_paid)) if v is not None},
            'rows': len(body)}
        if c_paid is None and c_amt is None:
            info['sheets'][ws.title]['skipped'] = 'no amount / paid column'
            continue
        get = lambda r, c: r[c] if c is not None and c < len(r) else None
        for r in body:
            amt = _cell_amount(get(r, c_amt))
            paid = _cell_amount(get(r, c_paid)) if c_paid is not None else amt
            if amt is None and paid is None:
                continue
            cat = str(get(r, c_cat) or '').strip()
            desc = str(get(r, c_desc) or '').strip()
            ctrl = _cell_date(get(r, c_ctrl))
            src = 'control_date'
            if not ctrl:
                ctrl, src = _cell_date(get(r, c_date)), 'date'
            label = (cat or desc).strip()
            if not ctrl and label.lower() in ('', 'total', 'grand total', 'sub total', 'subtotal'):
                continue  # totals / blank rows
            out.append({'control_date': ctrl, 'date_source': src if ctrl else 'missing',
                        'category': cat or (desc if c_cat is None else '') or '(no category)',
                        'description': desc or None, 'party': str(get(r, c_party) or '').strip() or None,
                        'amount': amt, 'paid': paid if paid is not None else 0.0})
    if not out:
        raise ValueError('Could not find expense rows with an amount in this file. The sheet needs a date column '
                         'and an amount (or amount paid) column.')
    for o in out:
        o['category_key'] = _re.sub(r'\s+', ' ', o['category'].strip().lower())
    return out, info


def _expense_kind_map(cur):
    try:
        cur.execute('SELECT category_key, kind FROM gpm_expense_category_map')
        return {k: v for k, v in cur.fetchall() if v in _EXPENSE_KINDS}
    except sqlite3.OperationalError:
        return {}


def _expense_summary(cur, start, end):
    """Expense sheet between the dates, by LMD / FMD / LMD+FMD (not split) / other.
    The expense is the TOTAL AMOUNT of each row (what was incurred - part of it may
    still be balance due); the paid amount is kept alongside. Rows of an LMD+FMD
    category whose party name says LMD or FMD (e.g. 'Ajay Sharma LMD TRN001') are
    counted as LMD / FMD."""
    kinds = _expense_kind_map(cur)
    try:
        cur.execute("SELECT category_key, MAX(category), party, SUM(COALESCE(amount, paid, 0)), SUM(COALESCE(paid, 0)), "
                    "COUNT(*), SUM(CASE WHEN date_source != 'control_date' THEN 1 ELSE 0 END), MAX(description) "
                    "FROM gpm_expense_rows WHERE control_date BETWEEN ? AND ? GROUP BY category_key, party",
                    (start, end))
        rows = cur.fetchall()
        cur.execute("SELECT COUNT(DISTINCT control_date) FROM gpm_expense_rows WHERE control_date BETWEEN ? AND ?", (start, end))
        days = cur.fetchone()[0] or 0
    except sqlite3.OperationalError:
        rows, days = [], 0
    s = {k: 0.0 for k in _EXPENSE_KINDS}
    sp = {k: 0.0 for k in _EXPENSE_KINDS}
    cats, n, no_ctrl = {}, 0, 0
    for key, cat, party, amt, paid, cnt, nc, desc in rows:
        kind = kinds.get(key) or _expense_kind_guess(f'{cat} {desc or ""}')
        c = cats.setdefault(key, {'category_key': key, 'category': cat, 'kind': kind, 'saved': key in kinds,
                                  'amount': 0.0, 'paid': 0.0, 'rows': 0, 'lmd_by_party': 0.0, 'fmd_by_party': 0.0})
        k = kind
        if kind == 'logistics':
            pt = ' ' + _re.sub(r'[^a-z0-9]+', ' ', str(party or '').lower()) + ' '
            if ' lmd ' in pt:
                k = 'lmd'
                c['lmd_by_party'] += amt or 0.0
            elif ' fmd ' in pt:
                k = 'fmd'
                c['fmd_by_party'] += amt or 0.0
        s[k] += amt or 0.0
        sp[k] += paid or 0.0
        c['amount'] += amt or 0.0
        c['paid'] += paid or 0.0
        c['rows'] += cnt
        n += cnt
        no_ctrl += nc or 0
    out = sorted(cats.values(), key=lambda c: -c['amount'])
    for c in out:
        for f in ('amount', 'paid', 'lmd_by_party', 'fmd_by_party'):
            c[f] = round(c[f], 2)
    return {'rows': n, 'days': days, 'rows_without_control_date': no_ctrl,
            'lmd': round(s['lmd'], 2), 'fmd': round(s['fmd'], 2), 'logistics_unsplit': round(s['logistics'], 2),
            'other': round(s['other'], 2), 'lmd_fmd_total': round(s['lmd'] + s['fmd'] + s['logistics'], 2),
            'lmd_fmd_paid': round(sp['lmd'] + sp['fmd'] + sp['logistics'], 2),
            'categories': out}


@app.route('/gpm/expense_categories', methods=['GET'])
def gpm_expense_categories():
    """Every category in the uploaded expense sheets with its kind (lmd / fmd /
    logistics = LMD+FMD not split / other = not counted) and paid total."""
    conn = _report_conn()
    try:
        cur = conn.cursor()
        s = _expense_summary(cur, '0000-00-00', '9999-12-31')
        cur.execute("SELECT MIN(control_date), MAX(control_date) FROM gpm_expense_rows")
        lo, hi = cur.fetchone()
    finally:
        conn.close()
    return jsonify({'success': True, 'categories': s['categories'], 'from_date': lo, 'to_date': hi,
                    'kinds': {'lmd': 'LMD', 'fmd': 'FMD', 'logistics': 'LMD + FMD (not split)', 'other': 'Not LMD / FMD'}})


@app.route('/gpm/expense_categories', methods=['POST'])
def gpm_set_expense_categories():
    """JSON {"category_key": "...", "kind": "lmd|fmd|logistics|other"} or {"items": [ ... ]}"""
    body = request.get_json(silent=True) or {}
    items = body.get('items') if isinstance(body.get('items'), list) else [body]
    now = datetime.now().isoformat(timespec='seconds')
    saved = 0
    conn = _report_conn()
    try:
        cur = conn.cursor()
        for it in items:
            key = _re.sub(r'\s+', ' ', str(it.get('category_key') or it.get('category') or '').strip().lower())
            kind = it.get('kind')
            if not key or kind not in _EXPENSE_KINDS:
                continue
            cur.execute('INSERT OR REPLACE INTO gpm_expense_category_map (category_key, category, kind, updated_at) '
                        'VALUES (?, ?, ?, ?)', (key, it.get('category') or key, kind, now))
            saved += 1
        conn.commit()
    finally:
        conn.close()
    if not saved:
        return jsonify({'success': False, 'message': 'category_key and kind (lmd / fmd / logistics / other) are needed'}), 400
    return jsonify({'success': True, 'saved': saved})


def _save_expense_upload(raw, filename):
    rows, info = _parse_expense_workbook(raw)
    dates = sorted({r['control_date'] for r in rows if r['control_date']})
    min_d, max_d = (dates[0], dates[-1]) if dates else (None, None)
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('BEGIN IMMEDIATE')
        if min_d:
            cur.execute('DELETE FROM gpm_expense_rows WHERE control_date BETWEEN ? AND ?', (min_d, max_d))
        cur.execute('INSERT INTO gpm_report_uploads (report_type, filename, uploaded_at, min_date, max_date, invoice_rows, '
                    'line_rows, info_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                    ('expense', filename, datetime.now().isoformat(timespec='seconds'), min_d, max_d, len(rows), 0,
                     json.dumps(info)))
        uid = cur.lastrowid
        cur.executemany('INSERT INTO gpm_expense_rows (upload_id, control_date, date_source, category, category_key, '
                        'description, party, amount, paid) VALUES (?,?,?,?,?,?,?,?,?)',
                        [(uid, r['control_date'], r['date_source'], r['category'], r['category_key'], r['description'],
                          r['party'], r['amount'], r['paid']) for r in rows])
        conn.commit()
        s = _expense_summary(cur, min_d or '0000-00-00', max_d or '9999-12-31')
    finally:
        conn.close()
    no_date = sum(1 for r in rows if not r['control_date'])
    return {
        'success': True, 'upload_id': uid, 'report_type': 'expense', 'from_date': min_d, 'to_date': max_d,
        'invoice_rows': len(rows), 'item_rows': 0,
        'rows_without_control_date': sum(1 for r in rows if r['date_source'] != 'control_date'),
        'rows_without_date': no_date, 'detected': info, 'summary': s,
        'message': f"Expense sheet saved: {len(rows)} rows" + (f", {min_d} to {max_d}" if min_d else '')
                   + f" - LMD/FMD expense {s['lmd_fmd_total']:,.2f} (paid {s['lmd_fmd_paid']:,.2f}), other {s['other']:,.2f}",
    }


_setup_expense_tables()
# =====================================================================
# Edit permissions: which existing entries can be changed outside Admin
# =====================================================================
# Admin > Edit Permissions: pick a control date, tick the POs / SOs / dates.
# Outside Admin (dashboard, LMD-FMD list) an existing entry can be edited or
# deleted - and items added to its group - only when it is unlocked here:
#   po     purchase + packaging entries of the PO
#   so     sales entries of the SO
#   lmd    LMD entries of the SO        fmd    FMD entries of the PO
#   bgrade / mandi / dump   every entry of that control date
_UNLOCK_TABLES = {'purchases': 'po', 'packaging_materials': 'po', 'sales': 'so', 'lmd_data': 'lmd',
                  'fmd_data': 'fmd', 'b_grade_sales': 'bgrade', 'mandi_resales': 'mandi', 'dump_sales': 'dump'}
_UNLOCK_KINDS = {'po': 'Purchases (PO)', 'so': 'Sales (SO)', 'lmd': 'LMD (SO)', 'fmd': 'FMD (PO)',
                 'bgrade': 'B grade sales', 'mandi': 'Mandi resale', 'dump': 'Dump sale'}
_UNLOCK_ENDPOINTS = {
    '/update_purchase': 'purchases', '/update_packaging_material': 'packaging_materials', '/update_sale': 'sales',
    '/update_b_grade_sale': 'b_grade_sales', '/update_dump_sale': 'dump_sales', '/update_mandi_resale': 'mandi_resales',
    '/update_lmd_data': 'lmd_data', '/update_fmd_data': 'fmd_data',
    '/delete_lmd_data': 'lmd_data', '/delete_fmd_data': 'fmd_data',
    '/insert_purchase': 'purchases', '/insert_packaging_material': 'packaging_materials', '/insert_sale': 'sales',
    '/insert_b_grade_sale': 'b_grade_sales', '/insert_dump_sale': 'dump_sales', '/insert_mandi_resale': 'mandi_resales',
}


def _setup_edit_unlocks():
    conn = _report_conn()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS edit_unlocks (
            kind TEXT, ref_key TEXT, label TEXT, ctrl_date TEXT, unlocked_at TEXT,
            PRIMARY KEY (kind, ref_key))''')
        conn.commit()
    finally:
        conn.close()


def _unlock_ref_keys(table, row):
    """(kind, {keys}) an entry is unlocked by."""
    kind = _UNLOCK_TABLES.get(table)
    ref = row.get('po_number')
    if kind == 'po':
        keys = {_po_key(ref)} if ref else set()
    elif kind == 'so':
        keys = {_so_key(ref)} if ref else set()
    elif kind == 'lmd':
        keys = _split_so_refs(ref)
    elif kind == 'fmd':
        keys = _split_refs(ref)
    elif kind:
        d = _to_iso_date(row.get('ctrl_date') or '') or _to_iso_date(row.get('date') or '')
        keys = {d} if d else set()
    else:
        keys = set()
    return kind, {k for k in keys if k}


def _unlock_message(kind, keys):
    what = {'po': 'PO', 'so': 'SO', 'lmd': 'LMD of SO', 'fmd': 'FMD of PO', 'bgrade': 'B grade sales of',
            'mandi': 'Mandi resale of', 'dump': 'Dump sale of'}[kind]
    ref = ', '.join(sorted(keys)) or '(no PO / SO / date on the entry)'
    return (f'Locked: {what} {ref} can be changed only in Admin, or after Admin allows it '
            f'(Admin > Edit Permissions).')


def _entry_locked(cur, table, row):
    """None when the entry may be changed outside Admin, else the message."""
    kind, keys = _unlock_ref_keys(table, row)
    if not kind:
        return None
    if keys:
        ph = ','.join('?' * len(keys))
        cur.execute(f'SELECT 1 FROM edit_unlocks WHERE kind = ? AND ref_key IN ({ph}) LIMIT 1', (kind, *keys))
        if cur.fetchone():
            return None
    return _unlock_message(kind, keys)


def _stored_rows(cur, table, ids):
    ids = [i for i in ids if str(i).strip() != '']
    if not ids:
        return []
    cur.execute(f"SELECT * FROM {table} WHERE id IN ({','.join('?' * len(ids))})", ids)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


@app.before_request
def _enforce_edit_unlocks():
    """Requests from screens outside Admin carry X-Edit-Context: dashboard."""
    if request.headers.get('X-Edit-Context') != 'dashboard' or request.method not in ('POST', 'PUT', 'DELETE'):
        return None
    ep = request.path.rstrip('/')
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = {}
    if ep == '/delete_multiple_entries':
        table = payload.get('table_name')
        ids = payload.get('ids') or []
        new_row = None
    elif ep in _UNLOCK_ENDPOINTS:
        table = _UNLOCK_ENDPOINTS[ep]
        data = payload.get('data') if isinstance(payload.get('data'), dict) else payload
        if ep.startswith('/insert'):
            ids, new_row = [], data
        else:
            ids, new_row = [data.get('id')], (data if ep.startswith('/update') else None)
    else:
        return None
    if table not in _UNLOCK_TABLES:
        return None
    conn = _report_conn()
    try:
        cur = conn.cursor()
        for row in _stored_rows(cur, table, ids):
            msg = _entry_locked(cur, table, row)
            if msg:
                if table in _FILL_ONLY_TABLES and new_row is not None and ep.startswith('/update'):
                    # locked entry: only fields that are still empty may be filled
                    from flask import g as _g
                    changed = _filled_values_changed(row, getattr(_g, 'orig_receipt_payload', None) or new_row)
                    if not changed:
                        new_row = None  # nothing entered before was changed: allowed
                        continue
                    names = ', '.join(c.replace('_', ' ') for c in changed[:6])
                    msg = (f'Only empty fields can be filled without Admin permission. Changed: {names}. ' + msg)
                return jsonify({'success': False, 'locked': True, 'error': msg, 'message': msg}), 403
        if new_row and (new_row.get('po_number') is not None or new_row.get('ctrl_date') or new_row.get('date')):
            # moving an entry to another PO / SO / date: that one has to be unlocked too
            msg = _entry_locked(cur, table, new_row)
            if msg:
                return jsonify({'success': False, 'locked': True, 'error': msg, 'message': msg}), 403
    finally:
        conn.close()
    return None


@app.route('/edit_unlocks/check', methods=['GET'])
def edit_unlocks_check():
    """?table=purchases&ids=1,2,3 -> {allowed, message} (for the dashboard before opening an edit)."""
    table = request.args.get('table') or ''
    if table not in _UNLOCK_TABLES:
        return jsonify({'success': True, 'allowed': True, 'message': None})
    ids = [i for i in (request.args.get('ids') or '').split(',') if i.strip()]
    conn = _report_conn()
    try:
        cur = conn.cursor()
        for row in _stored_rows(cur, table, ids):
            msg = _entry_locked(cur, table, row)
            if msg:
                # purchase / packaging: empty fields can still be filled
                return jsonify({'success': True, 'allowed': False, 'message': msg,
                                'fill_only': table in _FILL_ONLY_TABLES})
    finally:
        conn.close()
    return jsonify({'success': True, 'allowed': True, 'message': None})


@app.route('/edit_unlocks', methods=['GET'])
def edit_unlocks_list():
    conn = _report_conn()
    try:
        rows = conn.execute('SELECT kind, ref_key, label, ctrl_date, unlocked_at FROM edit_unlocks '
                            'ORDER BY unlocked_at DESC').fetchall()
    finally:
        conn.close()
    return jsonify({'success': True, 'kinds': _UNLOCK_KINDS,
                    'data': [dict(zip(('kind', 'key', 'label', 'ctrl_date', 'unlocked_at'), r)) for r in rows]})


@app.route('/edit_unlocks/candidates', methods=['GET'])
def edit_unlocks_candidates():
    """?kind=po|so|lmd|fmd|bgrade|mandi|dump&date=yyyy-MM-dd -> what can be unlocked for that control date."""
    kind = request.args.get('kind') or ''
    d = _to_iso_date(request.args.get('date') or '')
    if kind not in _UNLOCK_KINDS or not d:
        return jsonify({'success': False, 'message': 'kind and date (yyyy-MM-dd) are needed'}), 400
    conn = _report_conn()
    _register_iso_date(conn)
    out = {}
    try:
        cur = conn.cursor()

        def add(key, label, detail, n=0):
            if not key:
                return
            c = out.setdefault(key, {'key': key, 'label': label, 'details': [], 'entries': 0})
            c['entries'] += n
            if detail and detail not in c['details'] and len(c['details']) < 12:
                c['details'].append(detail)
        ctrl = "COALESCE(NULLIF(iso_date(ctrl_date), ''), iso_date(date))"
        if kind == 'po':
            for t in ('purchases', 'packaging_materials'):
                cur.execute(f'SELECT po_number, vendor, item FROM {t} WHERE {ctrl} = ?', (d,))
                for po, vendor, item in cur.fetchall():
                    add(_po_key(po), f"PO {po} · {vendor or ''}", item, 1)
            cur.execute('SELECT po_number, vendor_name, item_name FROM generated_pos WHERE iso_date(expected_date) = ?', (d,))
            for po, vendor, item in cur.fetchall():
                add(_po_key(po), f"PO {po} · {vendor or ''}", item)
        elif kind == 'so':
            cur.execute('SELECT po_number, clint, item FROM sales WHERE iso_date(date) = ?', (d,))
            for so, client, item in cur.fetchall():
                add(_so_key(so), f"SO {so} · {client or ''}", item, 1)
            cur.execute('SELECT s.so_number, s.client_name, i.item_name FROM generated_sos s LEFT JOIN so_items i '
                        'ON i.so_id = s.id WHERE iso_date(s.date_of_dispatch) = ?', (d,))
            for so, client, item in cur.fetchall():
                add(_so_key(so), f"SO {so} · {client or ''}", item)
        elif kind in ('lmd', 'fmd'):
            t, who = ('lmd_data', 'client_name') if kind == 'lmd' else ('fmd_data', 'vendor_name')
            cur.execute(f'SELECT po_number, {who}, vehicle_number, driver_name FROM {t} WHERE {ctrl} = ?', (d,))
            for refs, name, veh, drv in cur.fetchall():
                for k in (_split_so_refs(refs) if kind == 'lmd' else _split_refs(refs)):
                    add(k, f"{'SO' if kind == 'lmd' else 'PO'} {k} · {name or ''}",
                        ' / '.join(x for x in (drv, veh) if x), 1)
        else:
            t = {'bgrade': 'b_grade_sales', 'mandi': 'mandi_resales', 'dump': 'dump_sales'}[kind]
            cols = _table_columns(cur, t)
            dsql = ctrl if 'ctrl_date' in cols else 'iso_date(date)'
            cur.execute(f'SELECT item FROM {t} WHERE {dsql} = ?', (d,))
            for (item,) in cur.fetchall():
                add(d, f"All {_UNLOCK_KINDS[kind].lower()} entries of {d}", item, 1)
        cur.execute('SELECT ref_key FROM edit_unlocks WHERE kind = ?', (kind,))
        unlocked = {r[0] for r in cur.fetchall()}
    finally:
        conn.close()
    data = sorted(out.values(), key=lambda c: c['label'].lower())
    for c in data:
        c['unlocked'] = c['key'] in unlocked
    return jsonify({'success': True, 'kind': kind, 'date': d, 'data': data})


@app.route('/edit_unlocks', methods=['POST'])
def edit_unlocks_set():
    """JSON {"kind", "key", "label", "ctrl_date", "unlocked": true|false} or {"items": [...]}"""
    body = request.get_json(silent=True) or {}
    items = body.get('items') if isinstance(body.get('items'), list) else [body]
    now = datetime.now().strftime('%Y-%m-%d %H:%M')
    changed = 0
    conn = _report_conn()
    try:
        cur = conn.cursor()
        for it in items:
            kind, key = it.get('kind'), str(it.get('key') or '').strip()
            if kind not in _UNLOCK_KINDS or not key:
                continue
            if it.get('unlocked', True):
                cur.execute('INSERT OR REPLACE INTO edit_unlocks (kind, ref_key, label, ctrl_date, unlocked_at) '
                            'VALUES (?, ?, ?, ?, ?)', (kind, key, it.get('label') or key,
                                                      _to_iso_date(it.get('ctrl_date') or '') or None, now))
            else:
                cur.execute('DELETE FROM edit_unlocks WHERE kind = ? AND ref_key = ?', (kind, key))
            changed += 1
        conn.commit()
    finally:
        conn.close()
    if not changed:
        return jsonify({'success': False, 'message': 'kind and key are needed'}), 400
    return jsonify({'success': True, 'changed': changed})


@app.route('/edit_unlocks/lock_all', methods=['POST'])
def edit_unlocks_lock_all():
    kind = (request.get_json(silent=True) or {}).get('kind')
    conn = _report_conn()
    try:
        cur = conn.cursor()
        if kind in _UNLOCK_KINDS:
            cur.execute('DELETE FROM edit_unlocks WHERE kind = ?', (kind,))
        else:
            cur.execute('DELETE FROM edit_unlocks')
        n = cur.rowcount
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'locked': n})


_setup_edit_unlocks()
# ---------- GPM: change / delete answers saved before the GPM report ----------
@app.route('/gpm/saved_values', methods=['GET'])
def gpm_saved_values():
    """Values entered when GPM asked: kg in one box / bag / piece, average weight
    per piece for a date, and rates entered for stock older than the first purchase."""
    q = (request.args.get('item') or '').strip().lower()
    conn = _report_conn()
    try:
        cur = conn.cursor()
        def rows(sql, keys):
            try:
                cur.execute(sql)
            except sqlite3.OperationalError:
                return []
            out = [dict(zip(keys, r)) for r in cur.fetchall()]
            return [o for o in out if not q or q in str(o.get('item_name') or '').lower()]
        unit_w = rows('SELECT item_key, item_name, unit, kg_per_unit, updated_at FROM item_unit_weights '
                      'ORDER BY item_name COLLATE NOCASE, unit',
                      ('item_key', 'item_name', 'unit', 'kg_per_unit', 'updated_at'))
        piece_w = rows('SELECT item_key, item_name, date, avg_piece_weight_kg, entered_at FROM item_daily_weights '
                       'ORDER BY date DESC, item_name COLLATE NOCASE LIMIT 1000',
                       ('item_key', 'item_name', 'date', 'avg_piece_weight_kg', 'updated_at'))
        rates = rows('SELECT item_key, item_name, date, mode, rate, unit, updated_at FROM gpm_price_choices '
                     'ORDER BY date DESC, item_name COLLATE NOCASE LIMIT 1000',
                     ('item_key', 'item_name', 'date', 'mode', 'rate', 'unit', 'updated_at'))
    finally:
        conn.close()
    return jsonify({'success': True, 'unit_weights': unit_w, 'piece_weights': piece_w, 'rates': rates})


@app.route('/gpm/saved_values', methods=['POST'])
def gpm_saved_values_change():
    """JSON {"type": "unit_weight"|"piece_weight"|"rate", "item_key", "unit" (unit_weight),
    "date" (piece_weight / rate), "value", "rate_unit": "kg"|"pcs" (rate), "mode": "manual"|"next" (rate),
    "delete": true}"""
    b = request.get_json(silent=True) or {}
    t, key = b.get('type'), _norm_item(b.get('item_key') or b.get('item_name') or '')
    v = _num(b.get('value'))
    d = _to_iso_date(b.get('date') or '')
    delete = bool(b.get('delete'))
    now = datetime.now().isoformat(timespec='seconds')
    if not key or t not in ('unit_weight', 'piece_weight', 'rate'):
        return jsonify({'success': False, 'message': 'type and item_key are needed'}), 400
    conn = _report_conn()
    try:
        cur = conn.cursor()
        if t == 'unit_weight':
            unit = _norm_unit(b.get('unit'))
            if delete:
                cur.execute('DELETE FROM item_unit_weights WHERE item_key = ? AND unit = ?', (key, unit))
            elif v > 0:
                cur.execute('UPDATE item_unit_weights SET kg_per_unit = ?, updated_at = ? WHERE item_key = ? AND unit = ?',
                            (v, now, key, unit))
            else:
                return jsonify({'success': False, 'message': 'Enter the kg in one unit (more than 0)'}), 400
        elif t == 'piece_weight':
            if not d:
                return jsonify({'success': False, 'message': 'date is needed'}), 400
            cur.execute('SELECT item_name FROM item_daily_weights WHERE item_key = ? AND date = ?', (key, d))
            r = cur.fetchone()
            name = r[0] if r else (b.get('item_name') or key)
            if delete:
                cur.execute('DELETE FROM item_daily_weights WHERE item_key = ? AND date = ?', (key, d))
            elif 0 < v <= 50:
                cur.execute('UPDATE item_daily_weights SET avg_piece_weight_kg = ?, entered_at = ? WHERE item_key = ? AND date = ?',
                            (v, now, key, d))
            else:
                return jsonify({'success': False, 'message': 'Enter the weight of one piece in kg (0 - 50)'}), 400
            _queue_item_reports(cur, name, d)  # stock reports use the weight - recalculate them
        else:
            if not d:
                return jsonify({'success': False, 'message': 'date is needed'}), 400
            if delete:
                cur.execute('DELETE FROM gpm_price_choices WHERE item_key = ? AND date = ?', (key, d))
            elif b.get('mode') == 'next':
                cur.execute("UPDATE gpm_price_choices SET mode = 'next', rate = NULL, unit = NULL, updated_at = ? "
                            'WHERE item_key = ? AND date = ?', (now, key, d))
            elif v > 0:
                cur.execute("UPDATE gpm_price_choices SET mode = 'manual', rate = ?, unit = ?, updated_at = ? "
                            'WHERE item_key = ? AND date = ?', (v, _norm_unit(b.get('rate_unit') or 'kg'), now, key, d))
            else:
                return jsonify({'success': False, 'message': 'Enter a rate more than 0'}), 400
        changed = cur.rowcount
        conn.commit()
    finally:
        conn.close()
    if t == 'piece_weight':
        _process_report_queue_safe()
    return jsonify({'success': True, 'changed': changed,
                    'message': 'Deleted - GPM will ask again' if delete else 'Saved - used in the next GPM report'})


# ---------- Admin: purchase entries vendor-wise ----------
def _vendor_key(v):
    return _re.sub(r'\s+', ' ', str(v or '').strip().strip('.').strip().lower())


def _purchase_entries(start, end):
    """Purchase + packaging entries of the CTRL dates, each costed the same way as GPM:
    accepted (in the PO unit; boxes for a PO per box) x PO rate + low grade + under/overweight
    + extra expense; when nothing accepted is entered: received x PO rate (worst case)."""
    conn = _report_conn()
    _register_iso_date(conn)
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        settings = _item_settings_map(cur)
        flags = {}
        out = []
        specs = [
            ('purchases', 'produce', "id, item, vendor, po_number, qty_receive, unit_receive, qty_accept, unit_accept, "
             "low_grade_qty, low_grade_rate, rate, ctrl_date, date, underweight_qty, underweight_rate, overweight_qty, "
             "overweight_rate, extra_expense, pcs_receive, pcs_accept, total_amount, amount_paid, amount_due, item_tag, "
             "rate_overridden"),
            ('packaging_materials', 'packaging', "id, item, vendor, po_number, qty_receive, unit_receive, qty_accept, "
             "unit_accept, NULL, NULL, rate, ctrl_date, date, NULL, NULL, NULL, NULL, NULL, pcs_receive, pcs_accept, "
             "total_value, amount_paid, amount_due, item_tag, rate_overridden"),
        ]
        cols = ['id', 'item', 'vendor', 'po_number', 'qty_receive', 'unit_receive', 'qty_accept', 'unit_accept',
                'low_grade_qty', 'low_grade_rate', 'rate', 'ctrl_date', 'date', 'underweight_qty', 'underweight_rate',
                'overweight_qty', 'overweight_rate', 'extra_expense', 'pcs_receive', 'pcs_accept', 'entry_total',
                'amount_paid', 'amount_due', 'item_tag', 'rate_overridden']
        for table, kind, sel in specs:
            cur.execute(f"SELECT {sel} FROM {table} WHERE COALESCE(NULLIF(iso_date(ctrl_date), ''), iso_date(date)) "
                        f"BETWEEN ? AND ?", (start, end))
            for r in cur.fetchall():
                row = dict(zip(cols, r))
                row['ctrl_date'] = _to_iso_date(row['ctrl_date'])
                c = _receipt_cost(cur, row, settings, flags, kind)
                out.append({
                    'source': 'purchase' if kind == 'produce' else 'packaging', 'id': row['id'],
                    'ctrl_date': row['ctrl_date'] or _to_iso_date(row['date']),
                    'vendor': (row['vendor'] or '').strip(), 'vendor_key': _vendor_key(row['vendor']),
                    'item': _resolve_item(row['item'], canon, aliases) or row['item'], 'po_number': row['po_number'],
                    'item_tag': row['item_tag'],
                    'qty_received': _num(row['qty_receive']), 'unit_received': row['unit_receive'],
                    'pcs_received': _num(row['pcs_receive']) or None,
                    'qty_accepted': _num(row['qty_accept']) or None, 'unit_accepted': row['unit_accept'],
                    'pcs_accepted': _num(row['pcs_accept']) or None,
                    'po_rate': c['rate'], 'po_unit': c['po_unit'], 'qty_costed': round(c['qty'] or 0, 3),
                    'basis': c['basis'], 'amount': c['amount'], 'entry_amount': round(_num(row['entry_total']), 2),
                    'paid': round(_num(row['amount_paid']), 2), 'due': round(_num(row['amount_due']), 2),
                    'issues': [i for i in c['issues'] if i not in ('ctrl_date_differs_from_po_date',)],
                })
        return out
    finally:
        conn.close()


_ISSUE_SHORT = {
    'po_no_rate': 'PO has no rate - entry rate used', 'po_no_unit': 'PO has no unit',
    'item_not_on_po': 'item not on the PO - entry rate used', 'po_not_found': 'PO not found - entry rate used',
    'no_po_number': 'no PO number - entry rate used',
    'unit_mismatch': 'unit does not match the PO - entry rate used',
    'pcs_converted_with_avg_weight': 'pieces converted with the average weight', 'no_ctrl_date': 'no CTRL date',
    'packaging_in_purchase_entry': 'packaging item in purchase entry',
    'rate_changed_on_entry': 'rate changed on the entry (used instead of the PO rate)',
}


def _vendor_summary(entries):
    by = {}
    for e in entries:
        v = by.setdefault(e['vendor_key'], {'vendor_key': e['vendor_key'], 'names': {}, 'entries': 0, 'amount': 0.0,
                                            'worst_case_entries': 0, 'worst_case_amount': 0.0, 'entry_amount': 0.0,
                                            'paid': 0.0, 'due': 0.0, 'pos': set(), 'issues': 0, 'items': set(),
                                            'from': None, 'to': None})
        v['names'][e['vendor'] or '(no vendor)'] = v['names'].get(e['vendor'] or '(no vendor)', 0) + 1
        v['entries'] += 1
        v['amount'] += e['amount']
        v['entry_amount'] += e['entry_amount']
        v['paid'] += e['paid']
        v['due'] += e['due']
        if e['basis'] == 'worst_case':
            v['worst_case_entries'] += 1
            v['worst_case_amount'] += e['amount']
        if e['po_number']:
            v['pos'].add(str(e['po_number']).strip())
        v['items'].add(e['item'])
        v['issues'] += 1 if e['issues'] else 0
        d = e['ctrl_date']
        if d:
            v['from'] = d if not v['from'] or d < v['from'] else v['from']
            v['to'] = d if not v['to'] or d > v['to'] else v['to']
    out = []
    for v in by.values():
        names = sorted(v['names'], key=lambda n: -v['names'][n])
        out.append({'vendor_key': v['vendor_key'], 'vendor': names[0], 'spellings': names, 'entries': v['entries'],
                    'amount': round(v['amount'], 2), 'worst_case_entries': v['worst_case_entries'],
                    'worst_case_amount': round(v['worst_case_amount'], 2), 'entry_amount': round(v['entry_amount'], 2),
                    'paid': round(v['paid'], 2), 'due': round(v['due'], 2), 'po_count': len(v['pos']),
                    'item_count': len(v['items']), 'entries_with_issues': v['issues'], 'from': v['from'], 'to': v['to']})
    out.sort(key=lambda v: -v['amount'])
    return out


def _vendor_args():
    start = _to_iso_date(request.args.get('start') or '')
    end = _to_iso_date(request.args.get('end') or '') or start
    if not start:
        return None, None, (jsonify({'success': False, 'message': 'start date (yyyy-MM-dd) is needed'}), 400)
    if end < start:
        start, end = end, start
    return start, end, None


@app.route('/purchases/vendor_summary', methods=['GET'])
def purchases_vendor_summary():
    """?start=&end= (CTRL dates) -> every vendor with its total as calculated from the purchase entries."""
    start, end, err = _vendor_args()
    if err:
        return err
    entries = _purchase_entries(start, end)
    vendors = _vendor_summary(entries)
    tot = lambda k: round(sum(v[k] for v in vendors), 2)
    return jsonify({'success': True, 'start': start, 'end': end, 'vendors': vendors,
                    'totals': {'entries': len(entries), 'amount': tot('amount'), 'worst_case_amount': tot('worst_case_amount'),
                               'entry_amount': tot('entry_amount'), 'paid': tot('paid'), 'due': tot('due')}})


@app.route('/purchases/vendor_entries', methods=['GET'])
def purchases_vendor_entries():
    """?start=&end=&vendor= -> the vendor's entries with how each amount was calculated."""
    start, end, err = _vendor_args()
    if err:
        return err
    key = _vendor_key(request.args.get('vendor'))
    rows = [e for e in _purchase_entries(start, end) if e['vendor_key'] == key]
    for e in rows:
        e['issue_text'] = [_ISSUE_SHORT.get(i, i) for i in e['issues']]
    rows.sort(key=lambda e: (e['ctrl_date'] or '', str(e['po_number'] or ''), str(e['item'] or '').lower()))
    s = _vendor_summary(rows)
    return jsonify({'success': True, 'start': start, 'end': end, 'vendor': s[0] if s else None, 'entries': rows})


@app.route('/purchases/vendor_export', methods=['GET'])
def purchases_vendor_export():
    start, end, err = _vendor_args()
    if err:
        return err
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
    except ImportError:
        return jsonify({'success': False, 'message': 'The server needs the openpyxl package: pip install openpyxl'}), 500
    import io as _io
    from flask import send_file
    key = _vendor_key(request.args.get('vendor')) if request.args.get('vendor') else None
    entries = [e for e in _purchase_entries(start, end) if key is None or e['vendor_key'] == key]
    vendors = _vendor_summary(entries)
    wb = Workbook()
    bold, fill = Font(bold=True), PatternFill('solid', fgColor='DDE3F0')

    def sheet(ws, title, headers, rows):
        ws.title = title
        ws.append(headers)
        for c in ws[1]:
            c.font, c.fill = bold, fill
        for r in rows:
            ws.append(r)
        for col in ws.columns:
            w = max(len(str(c.value)) if c.value is not None else 0 for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(10, w + 2), 45)
        ws.freeze_panes = 'A2'
    sheet(wb.active, 'Vendors', ['Vendor', 'Spellings', 'Entries', 'POs', 'Amount (calculated)', 'Worst-case entries',
                                 'Worst-case amount', 'Amount in entries', 'Paid', 'Due', 'Entries with issues', 'From', 'To'],
          [[v['vendor'], ', '.join(v['spellings']), v['entries'], v['po_count'], v['amount'], v['worst_case_entries'],
            v['worst_case_amount'], v['entry_amount'], v['paid'], v['due'], v['entries_with_issues'], v['from'], v['to']]
           for v in vendors])
    entries.sort(key=lambda e: (e['vendor_key'], e['ctrl_date'] or '', str(e['po_number'] or '')))
    sheet(wb.create_sheet(), 'Entries',
          ['Vendor', 'CTRL date', 'Type', 'PO', 'Item', 'Received', 'Unit', 'Pcs/boxes received', 'Accepted',
           'Pcs/boxes accepted', 'PO rate', 'Per', 'Qty costed', 'Basis', 'Amount (calculated)', 'Amount in entry',
           'Paid', 'Due', 'Issues'],
          [[e['vendor'], e['ctrl_date'], e['source'], e['po_number'], e['item'], e['qty_received'], e['unit_received'],
            e['pcs_received'], e['qty_accepted'], e['pcs_accepted'], e['po_rate'], e['po_unit'], e['qty_costed'],
            'WORST CASE (received)' if e['basis'] == 'worst_case' else 'accepted', e['amount'], e['entry_amount'],
            e['paid'], e['due'], '; '.join(_ISSUE_SHORT.get(i, i) for i in e['issues'])] for e in entries])
    buf = _io.BytesIO()
    wb.save(buf)
    who = _re.sub(r'[^A-Za-z0-9]+', '_', vendors[0]['vendor'] if key and vendors else 'ALL').strip('_')
    return send_file(_io.BytesIO(buf.getvalue()), as_attachment=True,
                     download_name=f'PURCHASES_{who}_{start}_to_{end}.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


# =====================================================================
# Forecast while creating a PO (Orders > Generate PO)
# =====================================================================
# For the item + expected date of arrival:
#   stock now (latest stock update, A grade + ungraded, kg)
#   - average daily sales x days until arrival (sales average of the last
#     `window` days, or an average entered by the purchase manager)
#   + open POs of the item arriving on or before that date
#   = stock on arrival.  Needed for `keep_days` days = average x keep_days.
#   Suggested order = needed - stock on arrival (0 = not needed for that date).
# The PO quantity may differ by up to 20 %; otherwise (or when the forecast
# does not need an order) Admin approves with the admin password.
PO_FORECAST_TOLERANCE = 0.20


def _setup_po_forecast_tables():
    conn = _report_conn()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS po_forecast_approvals (
            id INTEGER PRIMARY KEY AUTOINCREMENT, approved_at TEXT, po_number TEXT, item TEXT,
            expected_date TEXT, qty REAL, unit TEXT, suggested REAL, reason TEXT, forecast_json TEXT)''')
        conn.commit()
    finally:
        conn.close()


def _po_kg_per_unit(cur, item, unit, on_date, settings):
    """kg in one PO unit: kg/g/ton fixed; pcs = average weight per piece;
    box / bag / crate = saved 'kg in one box' of the item. None when unknown."""
    fam, f = _unit_family(unit)
    if fam == 'weight':
        return f
    if fam == 'count':
        if f == 'pcs':
            return _weight_on(cur, item, on_date, settings)
        cur.execute('SELECT kg_per_unit FROM item_unit_weights WHERE item_key = ? AND unit = ?', (_norm_item(item), f))
        r = cur.fetchone()
        return r[0] if r and r[0] else None
    return None


def _po_base_per_unit(cur, item, unit, on_date, settings, base):
    """How many stock units (kg, or pcs for items counted in pieces) one PO unit is."""
    fam, f = _unit_family(unit)
    if base == 'pcs' and fam == 'count' and f == 'pcs':
        return 1.0
    kpu = _po_kg_per_unit(cur, item, unit, on_date, settings)
    if base == 'kg':
        return kpu
    w = _weight_on(cur, item, on_date, settings)
    return kpu / w if kpu and w else None


def _po_forecast(item_raw, expected, unit='kg', avg_entered=None, keep_days=FORECAST_COVER_DAYS,
                 window=FORECAST_WINDOW_DAYS, exclude_po=None):
    """Everything in the item's stock unit: pcs for items counted in pieces
    (papaya, pineapple... - Item Settings), else kg."""
    conn = _report_conn()
    _register_iso_date(conn)
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        settings = _item_settings_map(cur)
        item = _resolve_item(item_raw, canon, aliases) or str(item_raw or '').strip()
        keys = sorted(_keys_for_item(item, aliases))
        ph = ','.join('?' * len(keys))
        today = _ist_now().strftime('%Y-%m-%d')
        avg_w = _weight_on(cur, item, today, settings)
        base = 'pcs' if _is_pcs_item(item) else 'kg'
        notes = []

        def qty_in_base(q, u, p):
            """(quantity in the stock unit, could_count)"""
            if base == 'pcs':
                n = _entry_pcs(q, u, p, True)
                if n > 0:
                    return n, True
                kg = _qty_to_kg(q, u)
                return (kg / avg_w, True) if kg > 0 and avg_w else (0.0, kg <= 0)
            kg = _qty_to_kg(q, u)
            if kg > 0:
                return kg, True
            n = _num(q) if _is_pcs_unit(u) else _num(p)
            if n > 0:
                return (n * avg_w, True) if avg_w else (0.0, False)
            return 0.0, True

        # average daily sales over the last `window` days
        w_start, w_end = _shift_date(today, -window), _shift_date(today, -1)
        cur.execute(f'SELECT quantity, unit, pcs FROM sales WHERE norm_item(item) IN ({ph}) AND date BETWEEN ? AND ?',
                    (*keys, w_start, w_end))
        sold, missed = 0.0, 0
        for q, u, p in cur.fetchall():
            v, ok = qty_in_base(q, u, p)
            sold += v
            missed += 0 if ok else 1
        if missed:
            notes.append(f'{missed} sales entries could not be converted to {base} (no weight per piece) - left out of the average')
        sales_avg = sold / window if window else 0.0
        cur.execute(f'SELECT 1 FROM sales WHERE norm_item(item) IN ({ph}) LIMIT 1', keys)
        has_history = cur.fetchone() is not None
        if avg_entered is not None and avg_entered >= 0:
            avg, basis = avg_entered, 'entered'
        elif sales_avg > 0:
            avg, basis = sales_avg, f'sales average (last {window} days)'
        else:
            cur.execute('SELECT expected_daily_qty FROM forecast_items WHERE item_key = ?', (_norm_item(item),))
            r = cur.fetchone()
            if r and r[0] is not None:
                avg, basis = _num(r[0]), 'expected daily sales (Forecast)'
            else:
                avg, basis = None, None
                notes.append('No sales in the last %d days - enter the expected sales per day' % window)

        # stock now: latest stock update, A grade + ungraded
        cur.execute(f'SELECT MAX(date) FROM stock_updates WHERE norm_item(item) IN ({ph}) AND date <= ?', (*keys, today))
        sdate = cur.fetchone()[0]
        stock, missed = 0.0, 0
        if sdate:
            cur.execute(f'SELECT a_grade_qty, a_grade_unit, pcs_a_grade, ungraded_qty, ungraded_unit, pcs_ungraded '
                        f'FROM stock_updates WHERE norm_item(item) IN ({ph}) AND date = ?', (*keys, sdate))
            for aq, au, ap, uq, uu, up in cur.fetchall():
                for q, u, p in ((aq, au, ap), (uq, uu, up)):
                    v, ok = qty_in_base(q, u, p)
                    stock += v
                    missed += 0 if ok else 1
            if missed:
                notes.append(f'Part of the stock could not be converted to {base} (no weight per piece) - not counted')
            if sdate < _shift_date(today, -1):
                notes.append(f'Latest stock update is from {sdate}')
        else:
            notes.append('No stock update for this item - stock taken as 0')
        start_day = sdate if sdate and sdate <= today else today
        days = max(0, (datetime.strptime(expected, '%Y-%m-%d') - datetime.strptime(start_day, '%Y-%m-%d')).days)

        # open POs arriving on or before the expected date (not yet received)
        incoming, incoming_pos = 0.0, []
        cur.execute(f'SELECT po_number, item_name, qty_ordered, unit, iso_date(expected_date) FROM generated_pos '
                    f'WHERE norm_item(item_name) IN ({ph}) AND iso_date(expected_date) BETWEEN ? AND ?',
                    (*keys, start_day, expected))
        for po, iname, qty, punit, edate in cur.fetchall():
            if exclude_po and str(po).strip() == str(exclude_po).strip():
                continue
            cur.execute('SELECT qty_receive, unit_receive, pcs_receive FROM purchases WHERE TRIM(po_number) = TRIM(?) '
                        'AND norm_item(item) = ?', (po, _norm_item(iname)))
            got = 0.0
            for q, u, p in cur.fetchall():
                c = _purchase_count_qty({'unit_receive': u, 'pcs_receive': p, 'qty_receive': q}, 'receive', punit)
                got += c if c is not None else (_qty_in_po_unit(q, u, punit) or 0)
            left = max(_num(qty) - got, 0.0)
            k = _po_base_per_unit(cur, item, punit, today, settings, base)
            if left > 0:
                if k:
                    incoming += left * k
                    incoming_pos.append({'po_number': po, 'expected_date': edate, 'qty': round(left, 3), 'unit': punit,
                                         'in_stock_unit': round(left * k, 2)})
                else:
                    notes.append(f'Open PO {po}: {left:g} {punit} not counted (conversion to {base} unknown)')

        bpu = _po_base_per_unit(cur, item, unit, expected, settings, base)
        res = {
            'item': item, 'stock_unit': base, 'today': today, 'expected_date': expected, 'stock': round(stock, 2),
            'stock_date': sdate, 'days_to_arrival': days, 'sales_avg': round(sales_avg, 2), 'window_days': window,
            'has_sales_history': has_history, 'avg_used': None if avg is None else round(avg, 2), 'avg_basis': basis,
            'incoming': round(incoming, 2), 'incoming_pos': incoming_pos, 'keep_days': keep_days,
            'unit': unit, 'stock_units_per_po_unit': bpu,
            'kg_per_unit': _po_kg_per_unit(cur, item, unit, expected, settings),
            'tolerance_percent': int(PO_FORECAST_TOLERANCE * 100), 'notes': notes,
        }
        if avg is None:
            res.update({'status': 'no_average', 'needed': None, 'suggested': None, 'stock_on_arrival': None})
            return res
        on_arrival = max(stock + incoming - avg * days, 0.0)
        need = avg * keep_days
        sugg = max(need - on_arrival, 0.0)
        res.update({
            'consumption_until_arrival': round(avg * days, 2),
            'stock_on_arrival': round(on_arrival, 2),
            'days_of_cover_on_arrival': round(on_arrival / avg, 1) if avg > 0 else None,
            'need_for_keep_days': round(need, 2),
            'suggested': round(sugg, 2),
            'needed': sugg > 0,
            'status': 'order' if sugg > 0 else 'not_needed',
        })
        if bpu:
            s_u = sugg / bpu
            res.update({'suggested_in_unit': round(s_u, 2),
                        'min_in_unit': round(s_u * (1 - PO_FORECAST_TOLERANCE), 2),
                        'max_in_unit': round(s_u * (1 + PO_FORECAST_TOLERANCE), 2)})
        return res
    finally:
        conn.close()


def _po_qty_check(f, qty):
    """Reason the PO quantity needs Admin approval, or None."""
    if f.get('status') == 'no_average':
        return 'No sales history and no expected sales per day entered - forecast not possible'
    if not f.get('needed'):
        return (f"Forecast: not needed for {f['expected_date']} - about {f['stock_on_arrival']:g} {f['stock_unit']} in stock on arrival "
                f"covers {f['keep_days']} day(s)")
    if not f.get('stock_units_per_po_unit'):
        return (f"{f['stock_unit']} in one {f['unit']} is not known - the quantity cannot be checked against the forecast"
                + (' (enter the weight per piece)' if f['stock_unit'] == 'pcs' else ''))
    lo, hi = f['min_in_unit'], f['max_in_unit']
    if qty < lo - 1e-9 or qty > hi + 1e-9:
        return (f"Quantity {qty:g} {f['unit']} is more than {f['tolerance_percent']}% away from the forecast "
                f"{f['suggested_in_unit']:g} {f['unit']} (allowed {lo:g} - {hi:g})")
    return None


def _po_forecast_args(src):
    expected = _to_iso_date(src.get('expected_date') or '')
    avg = src.get('avg')
    avg = None if avg in (None, '') else _num(avg)
    try:
        keep = max(1, min(int(float(src.get('keep_days') or FORECAST_COVER_DAYS)), 60))
    except ValueError:
        keep = FORECAST_COVER_DAYS
    try:
        window = max(1, min(int(float(src.get('window') or FORECAST_WINDOW_DAYS)), 60))
    except ValueError:
        window = FORECAST_WINDOW_DAYS
    return expected, avg, keep, window


@app.route('/forecast/po_check', methods=['GET'])
def forecast_po_check():
    """?item=&expected_date=yyyy-MM-dd&unit=kg&avg=(kg/day, optional)&keep_days=3&window=7&qty=(optional)"""
    item = (request.args.get('item') or '').strip()
    expected, avg, keep, window = _po_forecast_args(request.args)
    if not item or not expected:
        return jsonify({'success': False, 'message': 'item and expected_date are needed'}), 400
    f = _po_forecast(item, expected, request.args.get('unit') or 'kg', avg, keep, window, request.args.get('po_number'))
    if request.args.get('qty') not in (None, ''):
        f['approval_reason'] = _po_qty_check(f, _num(request.args.get('qty')))
        f['needs_approval'] = f['approval_reason'] is not None
    return jsonify({'success': True, **f})


@app.route('/forecast/unit_weight', methods=['POST'])
def forecast_unit_weight():
    """JSON {"item", "unit", "kg_per_unit"} - kg in one box / bag (pcs: weight of one piece today)."""
    b = request.get_json(silent=True) or {}
    v = _num(b.get('kg_per_unit'))
    fam, u = _unit_family(b.get('unit'))
    if v <= 0 or fam != 'count':
        return jsonify({'success': False, 'message': 'unit (box / bag / pcs...) and kg_per_unit > 0 are needed'}), 400
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        item = _resolve_item(b.get('item'), canon, aliases) or str(b.get('item') or '').strip()
        now = datetime.now().isoformat(timespec='seconds')
        if u == 'pcs':
            today = _ist_now().strftime('%Y-%m-%d')
            cur.execute('INSERT OR REPLACE INTO item_daily_weights (item_key, item_name, date, avg_piece_weight_kg, entered_at) '
                        'VALUES (?, ?, ?, ?, ?)', (_norm_item(item), item, today, v, now))
            _queue_item_reports(cur, item, today)
        else:
            cur.execute('INSERT OR REPLACE INTO item_unit_weights (item_key, item_name, unit, kg_per_unit, updated_at) '
                        'VALUES (?, ?, ?, ?, ?)', (_norm_item(item), item, u, v, now))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True})


@app.route('/forecast/po_approval', methods=['POST'])
def forecast_po_approval():
    """JSON {"password": "<admin password>", "po_number", "items": [{"item", "expected_date", "qty", "unit",
    "avg", "keep_days", "window"}]} - checks every PO line against the forecast; lines that need
    approval are approved with the admin password (logged)."""
    b = request.get_json(silent=True) or {}
    lines = b.get('items') if isinstance(b.get('items'), list) else []
    results, need = [], []
    for it in lines:
        expected, avg, keep, window = _po_forecast_args(it)
        if not it.get('item') or not expected:
            continue
        f = _po_forecast(it['item'], expected, it.get('unit') or 'kg', avg, keep, window)
        reason = _po_qty_check(f, _num(it.get('qty')))
        results.append({'item': f['item'], 'expected_date': expected, 'qty': _num(it.get('qty')), 'unit': it.get('unit'),
                        'suggested_in_unit': f.get('suggested_in_unit'), 'reason': reason})
        if reason:
            need.append((it, f, reason))
    if not need:
        return jsonify({'success': True, 'approved': True, 'needs_approval': False, 'lines': results})
    pw = b.get('password')
    if not pw:
        return jsonify({'success': True, 'approved': False, 'needs_approval': True, 'lines': results})
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT password_hash FROM section_groups WHERE group_name = 'admin'")
        r = cur.fetchone()
        if not r or r[0] != pw:
            return jsonify({'success': False, 'approved': False, 'needs_approval': True, 'lines': results,
                            'message': 'Wrong admin password'}), 403
        now = datetime.now().strftime('%Y-%m-%d %H:%M')
        for it, f, reason in need:
            cur.execute('INSERT INTO po_forecast_approvals (approved_at, po_number, item, expected_date, qty, unit, suggested, '
                        'reason, forecast_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        (now, b.get('po_number'), f['item'], f['expected_date'], _num(it.get('qty')), it.get('unit'),
                         f.get('suggested_in_unit'), reason, json.dumps(f, default=str)))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'approved': True, 'needs_approval': True, 'lines': results})


@app.route('/forecast/po_approvals', methods=['GET'])
def forecast_po_approvals():
    conn = _report_conn()
    try:
        rows = conn.execute('SELECT approved_at, po_number, item, expected_date, qty, unit, suggested, reason '
                            'FROM po_forecast_approvals ORDER BY id DESC LIMIT 200').fetchall()
    finally:
        conn.close()
    keys = ('approved_at', 'po_number', 'item', 'expected_date', 'qty', 'unit', 'suggested', 'reason')
    return jsonify({'success': True, 'data': [dict(zip(keys, r)) for r in rows]})


_setup_po_forecast_tables()
# ---------- pieces without kg: average weight per piece is mandatory ----------
# Sales, B grade sales, mandi resale, dump sale and stock update: an entry made
# only in pieces (no kg) must come with "avg_piece_weight_kg"; it is saved as the
# item's weight per piece for that date (used by the report, GPM, forecast).
_PIECE_WEIGHT_ENDPOINTS = {'/insert_sale', '/insert_b_grade_sale', '/insert_mandi_resale', '/insert_dump_sale',
                           '/insert_stock_update'}


def _pieces_only_entry(row, endpoint):
    """True when the entry has pieces but no kg."""
    if endpoint == '/insert_stock_update':
        for g in ('a_grade', 'b_grade', 'c_grade', 'ungraded', 'dump'):
            tags = row.get(f'{g}_tags')
            if isinstance(tags, str):
                try:
                    tags = json.loads(tags or '[]')
                except ValueError:
                    tags = []
            kg = pcs = 0.0
            for t in tags or []:
                if isinstance(t, dict):
                    kg += _num(t.get('qty'))
                    pcs += _num(t.get('pcs'))
            kg += _qty_to_kg(row.get(f'{g}_qty'), row.get(f'{g}_unit'))
            pcs += _num(row.get(f'pcs_{g}'))
            if pcs > 0 and kg <= 0:
                return True
        return False
    q, u, p = row.get('quantity'), row.get('unit'), row.get('pcs')
    if _is_pcs_unit(u) and _num(q) > 0:
        return True
    return _qty_to_kg(q, u) <= 0 and _num(p) > 0


@app.before_request
def _enforce_piece_weight():
    if request.method != 'POST' or request.path.rstrip('/') not in _PIECE_WEIGHT_ENDPOINTS:
        return None
    row = request.get_json(silent=True)
    if not isinstance(row, dict) or not str(row.get('item') or '').strip():
        return None
    ep = request.path.rstrip('/')
    w = _num(row.get('avg_piece_weight_kg'))
    if _pieces_only_entry(row, ep) and not (0 < w <= 50):
        msg = (f"'{row.get('item')}' is entered only in pieces - enter the average weight of one piece (kg) "
               'before saving.')
        return jsonify({'success': False, 'error': msg, 'message': msg, 'needs_piece_weight': True}), 400
    if 0 < w <= 50:
        d = _to_iso_date(row.get('ctrl_date') or '') or _to_iso_date(row.get('date') or '') or _ist_now().strftime('%Y-%m-%d')
        conn = _report_conn()
        try:
            cur = conn.cursor()
            canon, aliases = _load_item_catalog(cur)
            item = _resolve_item(row.get('item'), canon, aliases) or str(row.get('item')).strip()
            cur.execute('INSERT OR REPLACE INTO item_daily_weights (item_key, item_name, date, avg_piece_weight_kg, entered_at) '
                        'VALUES (?, ?, ?, ?, ?)', (_norm_item(item), item, d, w, datetime.now().isoformat(timespec='seconds')))
            _queue_item_reports(cur, item, d)
            conn.commit()
        except sqlite3.Error as e:
            print(f'⚠️ [piece weight] could not save: {e}')
        finally:
            conn.close()
    return None


@app.route('/piece_weight/last', methods=['GET'])
def piece_weight_last():
    """?item=&date= -> the weight per piece valid on that date (daily weight, else Item Settings)."""
    item = request.args.get('item') or ''
    d = _to_iso_date(request.args.get('date') or '') or _ist_now().strftime('%Y-%m-%d')
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        name = _resolve_item(item, canon, aliases) or item.strip()
        w = _weight_on(cur, name, d)
        cur.execute('SELECT date FROM item_daily_weights WHERE item_key = ? AND date <= ? AND avg_piece_weight_kg > 0 '
                    'ORDER BY date DESC LIMIT 1', (_norm_item(name), d))
        r = cur.fetchone()
    finally:
        conn.close()
    return jsonify({'success': True, 'item': name, 'date': d, 'avg_piece_weight_kg': w, 'from_date': r[0] if r else None})


# ---------- Alert: rejection received vs Sales Report ----------
# For a control date with the Sales Report uploaded (item rows with Quantity + Unit):
#   sent (app sales entries of the SO + item) - billed (Sales Report Quantity)
#   = what the client rejected; it should equal Rejection Received of that SO + item.
# The SO is the Sales Report "Order No" (client names in the report are legal
# names, so they are used only for rows without an order number).
# Pieces / units are compared with pieces, kg with kg - the Sales Report unit decides.
def _client_norm(v):
    return _re.sub(r'[^a-z0-9]+', '', str(v or '').lower())


def _rejection_vs_sales_report(cur, days, resolve, add):
    try:
        cur.execute('SELECT product_key, item_name FROM gpm_product_map')
        pmap = {k: i for k, i in cur.fetchall()}
    except sqlite3.OperationalError:
        return
    for d in days:
        try:
            cur.execute("SELECT l.product_key, l.product_id, l.product_name, l.qty, l.unit, COALESCE(l.party, i.party), "
                        "COALESCE(l.so_number, i.so_number) FROM gpm_report_lines l LEFT JOIN gpm_report_invoices i "
                        "ON i.report_type = 'sales' AND i.invoice_no = l.invoice_no AND i.control_date = l.control_date "
                        "WHERE l.report_type = 'sales' AND l.control_date = ?", (d,))
            lines = cur.fetchall()
        except sqlite3.OperationalError:
            return
        if not lines:
            continue  # no Sales Report for this control date: nothing to check
        if all(q is None for _, _, _, q, _, _, _ in lines):
            add('rejection_check_no_qty', 'info', 'Rejection received',
                'Sales Report has no quantity column - rejection received cannot be checked', d)
            continue
        sos = {so for *_, so in lines if so}
        # app sales of these SOs (any date) and of the day (for rows without an order number)
        cur.execute('SELECT item, clint, quantity, unit, pcs, po_number, date FROM sales')
        sent, so_client, day_clients = {}, {}, {}
        for item, client, q, u, p, so, sd in cur.fetchall():
            k = _so_key(so)
            ck = _client_norm(client)
            if k in sos:
                key = ('so', k)
                so_client[k] = (client or '').strip()
            elif sd == d and ck:
                key = ('client', ck)
                day_clients.setdefault(ck, (client or '').strip())
            else:
                continue
            s = sent.setdefault((key, resolve(item)), {'pcs': 0.0, 'kg': 0.0})
            s['pcs'] += _entry_pcs(q, u, p, False)
            s['kg'] += _qty_to_kg(q, u)
        cur.execute("SELECT item, client_name, quantity, unit, pcs, po_number, COALESCE(NULLIF(ctrl_date, ''), date) "
                    "FROM rejection_received")
        rej = {}
        for item, client, q, u, p, so, rd in cur.fetchall():
            k = _so_key(so)
            if k in sos:
                key = ('so', k)
            elif rd == d and _client_norm(client):
                key = ('client', _client_norm(client))
            else:
                continue
            r = rej.setdefault((key, resolve(item)), {'pcs': 0.0, 'kg': 0.0})
            r['pcs'] += _entry_pcs(q, u, p, False)
            r['kg'] += _qty_to_kg(q, u)

        def client_key(party):
            pk = _client_norm(party)
            if not pk:
                return None
            if pk in day_clients:
                return pk
            cands = [c for c in day_clients if len(c) >= 4 and (c in pk or pk in c)]
            return max(cands, key=len) if cands else None

        billed, bad_party, bad_product, so_not_in_app = {}, {}, {}, set()
        for key, pid, pname, q, unit, party, so in lines:
            if q is None:
                continue
            item = pmap.get(key)
            item = resolve(item) if item else None
            if not item:
                if key not in pmap:
                    bad_product[f"{pid or ''} {pname or ''}".strip()] = 1
                continue
            if so:
                if so not in so_client:
                    so_not_in_app.add(so)
                    continue
                gk = ('so', so)
            else:
                ck = client_key(party)
                if not ck:
                    bad_party[str(party or '(no party)')] = 1
                    continue
                gk = ('client', ck)
            fam, f = _unit_family(unit)
            b = billed.setdefault((gk, item), {'pcs': 0.0, 'kg': 0.0, 'unit': None})
            if fam == 'weight':
                b['kg'] += _num(q) * f
                b['unit'] = b['unit'] or 'kg'
            else:  # Pcs, unit, Pac, Btl, Box...: counted as units
                b['pcs'] += _num(q)
                b['unit'] = b['unit'] or 'pcs'
        groups = {gk for gk, _ in billed}
        keys = set(billed) | {k for k in sent if k[0] in groups}

        def label(gk):
            return f"SO {gk[1]} · {so_client.get(gk[1], '')}" if gk[0] == 'so' else day_clients.get(gk[1], gk[1])
        for gk, item in sorted(keys, key=lambda k: (label(k[0]), k[1])):
            b = billed.get((gk, item), {'pcs': 0.0, 'kg': 0.0, 'unit': None})
            s = sent.get((gk, item), {'pcs': 0.0, 'kg': 0.0})
            r = rej.get((gk, item), {'pcs': 0.0, 'kg': 0.0})
            u = b['unit'] or ('pcs' if s['pcs'] > 0 else 'kg')
            sent_q, billed_q, rej_q = s[u], b[u], r[u]
            name = f'{label(gk)} · {item}'
            if u == 'pcs' and sent_q <= 0 and s['kg'] > 0 and billed_q > 0:
                add('rejection_check_no_pcs', 'info', 'Rejection received',
                    'Sales Report is in pieces / units but the sales entry has only kg - rejection cannot be checked', d,
                    f"{name}: billed {billed_q:g} units, sent {s['kg']:g} kg")
                continue
            expected = round(sent_q - billed_q, 3)
            tol = 0.5 if u == 'pcs' else 0.05
            if abs(expected - rej_q) <= tol:
                continue
            if expected < -tol:
                txt = (f"{name}: billed {billed_q:g} {u} but only {sent_q:g} {u} in the sales entries "
                       f"(rejection entered {rej_q:g} {u})")
            else:
                txt = (f"{name}: sent {sent_q:g} {u}, billed {billed_q:g} {u} -> rejection should be {expected:g} {u}, "
                       f"entered {rej_q:g} {u} (difference {round(expected - rej_q, 3):g} {u})")
            add('rejection_mismatch', 'warning', 'Rejection received',
                'Rejection received does not match the Sales Report (sent - billed)', d, txt)
        for so in sorted(so_not_in_app):
            add('rejection_check_so_unmatched', 'info', 'Rejection received',
                'Sales Report order no. has no sales entry in the app - not checked', d, f'Order No {so}')
        for p in sorted(bad_party):
            add('rejection_check_client_unmatched', 'info', 'Rejection received',
                'Sales Report row without order no. and client not found in the day\'s sales - not checked', d, p)
        for p in sorted(bad_product):
            add('rejection_check_product_unmatched', 'info', 'Rejection received',
                'Sales Report product not matched to an item (GPM > Product Matching) - not checked', d, p)


# ---------- rate changed on a purchase / packaging entry ----------
def _setup_rate_change():
    conn = _report_conn()
    try:
        for t in ('purchases', 'packaging_materials'):
            try:
                conn.execute(f'ALTER TABLE {t} ADD COLUMN rate_overridden INTEGER DEFAULT 0')
            except sqlite3.OperationalError:
                pass
        conn.execute('''CREATE TABLE IF NOT EXISTS rate_change_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, table_name TEXT, entry_id INTEGER, ctrl_date TEXT, po_number TEXT,
            item TEXT, vendor TEXT, old_rate REAL, new_rate REAL, po_rate REAL, changed_at TEXT, changed_from TEXT)''')
        conn.commit()
    finally:
        conn.close()


_setup_rate_change()
# =====================================================================
# Missing stock days: calculate the stock of a day that was not entered
# =====================================================================
# Same logic as the Admin Report:
#   from the day before (forward):  stock(D) = stock(D-1) + purchase + rejection received
#        - vendor return - sales - B grade sales - mandi - dump      (all of D-1)
#   from the day after (backward):  stock(D) = stock(D+1) - purchase - rejection received
#        + vendor return + sales + B grade sales + mandi + dump      (all of D)
# Several missing days in a row are calculated one after the other.
# A calculated day is saved as a stock update (all in "ungraded", time = 'calculated')
# so the reports can be generated for every day; it can be removed again.
STOCK_FILL_LOOKAROUND = 10


def _setup_stock_fill():
    conn = _report_conn()
    try:
        try:
            conn.execute('ALTER TABLE stock_updates ADD COLUMN calculated_note TEXT')
        except sqlite3.OperationalError:
            pass
        conn.commit()
    finally:
        conn.close()


def _stock_days_by_item(cur, start, end, resolve):
    cur.execute('SELECT item, date FROM stock_updates WHERE date BETWEEN ? AND ?', (start, end))
    days = {}
    for item, d in cur.fetchall():
        n = resolve(item)
        if n and d:
            days.setdefault(n, set()).add(d)
    return days


def _missing_stock_days(cur, start, end):
    """[(date, item)] - days in start..end without a stock update for an item that
    has stock updates before and after that day (within STOCK_FILL_LOOKAROUND days)."""
    canon, aliases = _load_item_catalog(cur)
    resolve = lambda n: _resolve_item(n, canon, aliases) or (str(n).strip() if n else '')
    lo, hi = _shift_date(start, -STOCK_FILL_LOOKAROUND), _shift_date(end, STOCK_FILL_LOOKAROUND)
    days = _stock_days_by_item(cur, lo, hi, resolve)
    out = []
    for item, ds in days.items():
        srt = sorted(ds)
        for a, b in zip(srt, srt[1:]):
            d = _shift_date(a, 1)
            while d < b:
                if start <= d <= end:
                    out.append((d, item))
                d = _shift_date(d, 1)
    return sorted(out)


def _calc_stock(conn, item, d, method):
    """(value, unit, note) for item on day d; None when the needed neighbour day has no stock."""
    if method == 'forward':
        r = _compute_admin_report(conn, item, _shift_date(d, -1), keep_kg=True)
        cur = conn.cursor()
        cur.execute('SELECT 1 FROM stock_updates WHERE norm_item(item) = ? AND date = ? LIMIT 1',
                    (_norm_item(item), _shift_date(d, -1)))
        if not cur.fetchone():
            return None
        sfx = '_pcs' if r['unit'] == 'pcs' else ''
        v = r['total_quantity' + sfx] - r['total_sales' + sfx]
        note = f"from {_shift_date(d, -1)}: stock {r['stock_today' + sfx]:g} + in {r['total_quantity' + sfx] - r['stock_today' + sfx]:g} - out {r['total_sales' + sfx]:g}"
    else:
        r = _compute_admin_report(conn, item, d, keep_kg=True)
        if not r['has_closing_stock']:
            return None
        sfx = '_pcs' if r['unit'] == 'pcs' else ''
        inflow = r['total_quantity' + sfx] - r['stock_today' + sfx]
        v = r['stock_next_day' + sfx] - inflow + r['total_sales' + sfx]
        note = f"from {_shift_date(d, 1)}: stock {r['stock_next_day' + sfx]:g} - in {inflow:g} + out {r['total_sales' + sfx]:g}"
    warn = None
    if r.get('needs_weight'):
        warn = 'average weight per piece missing for ' + ', '.join(r.get('weight_needed_dates') or [])
    if v < 0:
        warn = (warn + '; ' if warn else '') + f'calculated {v:g} - taken as 0'
        v = 0.0
    return round(v, 3), r['unit'], note, warn


def _insert_calculated_stock(cur, item, d, value, unit, note):
    if unit == 'pcs':
        q, u, p = value, 'pcs', value
    else:
        q, u, p = value, 'Kg', None
    cur.execute('INSERT INTO stock_updates (item, ungraded_qty, ungraded_unit, pcs_ungraded, total_qty, date, time, '
                "po_number, a_grade_tags, b_grade_tags, c_grade_tags, ungraded_tags, dump_tags, calculated_note) "
                "VALUES (?, ?, ?, ?, ?, ?, 'calculated', '', '[]', '[]', '[]', '[]', '[]', ?)",
                (item, q, u, p, value, d, note))
    return cur.lastrowid


def _run_stock_fill(pairs, methods, commit):
    """pairs: [(date, item)]; methods: {(date, item): 'forward'|'backward'}.
    Forward days are done oldest first, backward days newest first, each using the
    days calculated before it. commit=False = preview only (rolled back)."""
    conn = _report_conn()
    _register_iso_date(conn)
    results = []
    try:
        cur = conn.cursor()
        cur.execute('BEGIN')
        fwd = sorted([p for p in pairs if methods.get(p) == 'forward'])
        bwd = sorted([p for p in pairs if methods.get(p) == 'backward'], reverse=True)
        for d, item in fwd + bwd:
            m = methods[(d, item)]
            res = _calc_stock(conn, item, d, m)
            if res is None:
                results.append({'date': d, 'item': item, 'method': m, 'value': None,
                                'note': f"no stock on {_shift_date(d, -1 if m == 'forward' else 1)} to calculate from"})
                continue
            v, unit, note, warn = res
            rid = _insert_calculated_stock(cur, item, d, v, unit, f'calculated {m} - {note}')
            results.append({'date': d, 'item': item, 'method': m, 'value': v, 'unit': unit, 'note': note,
                            'warning': warn, 'id': rid if commit else None})
        if commit:
            conn.commit()
        else:
            conn.rollback()
    finally:
        conn.close()
    if commit:
        _process_report_queue_safe(timeout=120)
    return sorted(results, key=lambda r: (r['date'], r['item'].lower()))


@app.route('/stock_fill/missing', methods=['GET'])
def stock_fill_missing():
    """?start=&end= -> days without stock for items that have stock before and after,
    with the stock calculated from the day before and from the day after."""
    start = _to_iso_date(request.args.get('start') or '')
    end = _to_iso_date(request.args.get('end') or '') or start
    if not start:
        return jsonify({'success': False, 'message': 'start date is needed'}), 400
    if end < start:
        start, end = end, start
    conn = _report_conn()
    try:
        pairs = _missing_stock_days(conn.cursor(), start, end)
    finally:
        conn.close()
    if len(pairs) > 400:
        return jsonify({'success': False, 'message': f'{len(pairs)} missing item-days - choose a shorter period'}), 400
    fwd = {(r['date'], r['item']): r for r in _run_stock_fill(pairs, {p: 'forward' for p in pairs}, False)}
    bwd = {(r['date'], r['item']): r for r in _run_stock_fill(pairs, {p: 'backward' for p in pairs}, False)}
    rows = []
    for p in pairs:
        f, b = fwd.get(p, {}), bwd.get(p, {})
        rows.append({'date': p[0], 'item': p[1], 'unit': f.get('unit') or b.get('unit'),
                     'forward': f.get('value'), 'forward_note': f.get('note'), 'forward_warning': f.get('warning'),
                     'backward': b.get('value'), 'backward_note': b.get('note'), 'backward_warning': b.get('warning')})
    days = sorted({p[0] for p in pairs})
    return jsonify({'success': True, 'start': start, 'end': end, 'days': days, 'rows': rows})


@app.route('/stock_fill/apply', methods=['POST'])
def stock_fill_apply():
    """JSON {"items": [{"date", "item", "method": "forward"|"backward"}]} -> saves the calculated stock."""
    b = request.get_json(silent=True) or {}
    pairs, methods = [], {}
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        for it in b.get('items') or []:
            d = _to_iso_date(it.get('date') or '')
            item = _resolve_item(it.get('item'), canon, aliases) or str(it.get('item') or '').strip()
            m = it.get('method')
            if not d or not item or m not in ('forward', 'backward'):
                continue
            cur.execute('SELECT 1 FROM stock_updates WHERE norm_item(item) = ? AND date = ? LIMIT 1', (_norm_item(item), d))
            if cur.fetchone():
                continue  # stock already there
            pairs.append((d, item))
            methods[(d, item)] = m
    finally:
        conn.close()
    if not pairs:
        return jsonify({'success': False, 'message': 'Nothing to calculate (stock already entered?)'}), 400
    res = _run_stock_fill(pairs, methods, True)
    saved = [r for r in res if r.get('id')]
    return jsonify({'success': True, 'saved': len(saved), 'results': res,
                    'message': f'{len(saved)} stock entries calculated and saved - reports updated'})


@app.route('/stock_fill/calculated', methods=['GET'])
def stock_fill_calculated():
    """Calculated stock entries (to see or remove them)."""
    start = _to_iso_date(request.args.get('start') or '') or '0000-00-00'
    end = _to_iso_date(request.args.get('end') or '') or '9999-12-31'
    conn = _report_conn()
    try:
        rows = conn.execute("SELECT id, date, item, total_qty, ungraded_unit, calculated_note FROM stock_updates "
                            "WHERE time = 'calculated' AND date BETWEEN ? AND ? ORDER BY date DESC, item", (start, end)).fetchall()
    finally:
        conn.close()
    keys = ('id', 'date', 'item', 'qty', 'unit', 'note')
    return jsonify({'success': True, 'data': [dict(zip(keys, r)) for r in rows]})


@app.route('/stock_fill/remove', methods=['POST'])
def stock_fill_remove():
    ids = [i for i in ((request.get_json(silent=True) or {}).get('ids') or []) if str(i).strip()]
    if not ids:
        return jsonify({'success': False, 'message': 'ids are needed'}), 400
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute(f"DELETE FROM stock_updates WHERE time = 'calculated' AND id IN ({','.join('?' * len(ids))})", ids)
        n = cur.rowcount
        conn.commit()
    finally:
        conn.close()
    _process_report_queue_safe(timeout=120)
    return jsonify({'success': True, 'removed': n})


_setup_stock_fill()

# =====================================================================
# Push Liquidation
# =====================================================================
# Latest stock update of each item (today's = closing of yesterday; else the
# day before):
#   1. B grade in stock -> push it out
#   2. ungraded + B grade more than `days` days of average sales -> overstock,
#      shown with the total available (A grade + ungraded) and the excess.
# Average sales per day = app sales of the last `window` days (pieces for items
# counted in pieces, else kg).
LIQUIDATION_DAYS = 3


def _liquidation(today, days=LIQUIDATION_DAYS, window=FORECAST_WINDOW_DAYS):
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        settings = _item_settings_map(cur)
        resolve = lambda n: _resolve_item(n, canon, aliases) or (str(n).strip() if n else '')
        lo = _shift_date(today, -3)
        cur.execute('SELECT item, MAX(date) FROM stock_updates WHERE date BETWEEN ? AND ? GROUP BY norm_item(item)', (lo, today))
        latest = {}
        for item, d in cur.fetchall():
            n = resolve(item)
            if n and (n not in latest or d > latest[n]):
                latest[n] = d
        w_start, w_end = _shift_date(today, -window), _shift_date(today, -1)
        out = []
        for item, sdate in sorted(latest.items(), key=lambda x: x[0].lower()):
            keys = sorted(_keys_for_item(item, aliases))
            ph = ','.join('?' * len(keys))
            base = 'pcs' if _is_pcs_item(item) else 'kg'
            w = _weight_on(cur, item, sdate, settings)

            def amount(q, u, p):
                if base == 'pcs':
                    n = _entry_pcs(q, u, p, True)
                    if n > 0:
                        return n
                    kg = _qty_to_kg(q, u)
                    return kg / w if kg > 0 and w else 0.0
                kg = _qty_to_kg(q, u)
                if kg > 0:
                    return kg
                n = _num(q) if _is_pcs_unit(u) else _num(p)
                return n * w if n > 0 and w else 0.0
            cur.execute(f'SELECT a_grade_qty, a_grade_unit, pcs_a_grade, b_grade_qty, b_grade_unit, pcs_b_grade, '
                        f'ungraded_qty, ungraded_unit, pcs_ungraded FROM stock_updates '
                        f'WHERE norm_item(item) IN ({ph}) AND date = ?', (*keys, sdate))
            a = b = u = 0.0
            for aq, au, ap, bq, bu, bp, uq, uu, up in cur.fetchall():
                a += amount(aq, au, ap)
                b += amount(bq, bu, bp)
                u += amount(uq, uu, up)
            cur.execute(f'SELECT quantity, unit, pcs FROM sales WHERE norm_item(item) IN ({ph}) AND date BETWEEN ? AND ?',
                        (*keys, w_start, w_end))
            sold = sum(amount(q, un, p) for q, un, p in cur.fetchall())
            avg = sold / window if window else 0.0
            ub = u + b
            limit = avg * days
            cover = ub / avg if avg > 0 else None
            reasons = []
            if b > 0:
                reasons.append('b_grade')
            if ub > 0 and (avg <= 0 or ub > limit):
                reasons.append('overstock')
            if not reasons:
                continue
            excess = ub - limit if avg > 0 else ub
            to_kg = (lambda v: v * w if w else None) if base == 'pcs' else (lambda v: v)
            b_val, b_how = _value_of_kg(cur, item, aliases, settings, to_kg(b) or 0.0, sdate) if b > 0 else (0.0, '')
            ex_val, _ = _value_of_kg(cur, item, aliases, settings, to_kg(excess) or 0.0, sdate) if excess > 0 else (0.0, '')
            r2 = lambda v: None if v is None else round(v, 2)
            out.append({
                'item': item, 'unit': base, 'stock_date': sdate, 'stale': sdate < _shift_date(today, -1),
                'a_grade': r2(a), 'ungraded': r2(u), 'b_grade': r2(b),
                'total_available': r2(a + u), 'ungraded_plus_b': r2(ub),
                'avg_sales_per_day': r2(avg), 'days_of_cover': r2(cover), 'limit_days': days,
                'excess': r2(max(excess, 0.0)) if 'overstock' in reasons else 0.0,
                'b_grade_value': r2(b_val), 'excess_value': r2(ex_val) if 'overstock' in reasons else 0.0,
                'value_basis': b_how, 'reasons': reasons, 'no_sales': avg <= 0,
            })
        out.sort(key=lambda r: (-(r['b_grade_value'] or 0) - (r['excess_value'] or 0), r['item'].lower()))
        return {'today': today, 'days': days, 'window_days': window, 'items': out,
                'b_grade_items': sum(1 for r in out if 'b_grade' in r['reasons']),
                'overstock_items': sum(1 for r in out if 'overstock' in r['reasons']),
                'b_grade_value': round(sum(r['b_grade_value'] or 0 for r in out), 2),
                'excess_value': round(sum(r['excess_value'] or 0 for r in out), 2)}
    finally:
        conn.close()


@app.route('/liquidation', methods=['GET'])
def get_liquidation():
    """?days=3 (cover limit) &window=7 (days of sales averaged)"""
    try:
        days = max(1, min(float(request.args.get('days') or LIQUIDATION_DAYS), 30))
    except ValueError:
        days = LIQUIDATION_DAYS
    window = max(1, min(request.args.get('window', FORECAST_WINDOW_DAYS, type=int), 60))
    today = _to_iso_date(request.args.get('date') or '') or _ist_now().strftime('%Y-%m-%d')
    return jsonify({'success': True, **_liquidation(today, days, window)})


# ---------- purchase / packaging: fill empty fields without Admin unlock ----------
# Outside Admin a locked purchase / packaging entry may still be completed:
# fields that are still empty (accepted qty, underweight, overweight, low grade...)
# can be entered; changing a value that was entered before needs the unlock.
_FILL_ONLY_TABLES = {'purchases', 'packaging_materials'}
_FILL_IGNORED = {'id', 'total_amount', 'amount_due', 'amount_of_accepted', 'total_low_grade_amount', 'total_value',
                 'payment_status', 'rate_overridden', 'time', 'data'}


def _is_empty_value(v):
    if v is None:
        return True
    s = str(v).strip().lower()
    if s in ('', 'null', 'none'):
        return True
    try:
        return float(s) == 0.0
    except ValueError:
        return False


def _same_value(a, b):
    if _is_empty_value(a) and _is_empty_value(b):
        return True
    try:
        return abs(float(str(a).strip()) - float(str(b).strip())) < 1e-6
    except (TypeError, ValueError):
        return str(a or '').strip().lower() == str(b or '').strip().lower()


# a unit counts as "not entered" while its quantity is still empty (it only shows the default)
_UNIT_OF_QTY = {'unit_receive': ('qty_receive', 'pcs_receive'), 'unit_accept': ('qty_accept', 'pcs_accept'),
                'unit_reject': ('qty_reject', 'pcs_reject'), 'dump_unit': ('dump_qty', 'dump_pcs')}


def _filled_values_changed(stored, new):
    """Fields whose value was entered before and is now different."""
    changed = []
    for k, v in new.items():
        if k in _FILL_IGNORED or k not in stored or k.startswith('_'):
            continue
        if _is_empty_value(stored[k]):
            continue  # filling an empty field
        if k in _UNIT_OF_QTY and all(_is_empty_value(stored.get(q)) for q in _UNIT_OF_QTY[k]):
            continue  # unit of a quantity that is still empty
        if k in ('date', 'ctrl_date') and _to_iso_date(stored[k]) and _to_iso_date(stored[k]) == _to_iso_date(v):
            continue  # same date written another way
        if not _same_value(stored[k], v):
            changed.append(k)
    return changed


# =====================================================================
# SOURCING: farmer database, product specifications, farmer quotations
# =====================================================================
# Staff side (/sourcing/...): needs the "sourcing" (or admin) password in the
#   X-Sourcing-Key header - the farmer database holds bank details.
# Farmer side (/farmer/...): a farmer logs in with mobile number (user name) and
#   first name (password, any case) and gets a token; he sees the items he is
#   linked to (with specifications and images) and sends quotations: quantity,
#   rate and the date it would reach the warehouse.
import uuid as _uuid
SOURCING_STOCK_DAYS = 10
SOURCING_IMAGE_MAX = 20 * 1024 * 1024  # shrunk on the server to 1280 px


def _sourcing_image_dir():
    d = os.path.join(os.path.dirname(os.path.abspath(db_path)), 'sourcing_images')
    os.makedirs(d, exist_ok=True)
    return d


def _setup_sourcing():
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('''CREATE TABLE IF NOT EXISTS sourcing_farmers (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, address TEXT, mobile TEXT UNIQUE, pincode TEXT,
            season TEXT, email TEXT, account_holder TEXT, account_number TEXT, ifsc TEXT, bank_name TEXT, upi TEXT,
            active INTEGER DEFAULT 1, created_at TEXT, updated_at TEXT)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS sourcing_farmer_items (
            farmer_id INTEGER, item_key TEXT, item_name TEXT, season TEXT, PRIMARY KEY (farmer_id, item_key))''')
        cur.execute('''CREATE TABLE IF NOT EXISTS sourcing_specs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, item_key TEXT, item_name TEXT, position INTEGER, text TEXT, updated_at TEXT)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS sourcing_spec_images (
            id INTEGER PRIMARY KEY AUTOINCREMENT, item_key TEXT, item_name TEXT, file_name TEXT, stored_name TEXT,
            mime TEXT, caption TEXT, created_at TEXT)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS sourcing_quotes (
            id INTEGER PRIMARY KEY AUTOINCREMENT, farmer_id INTEGER, item_key TEXT, item_name TEXT, qty REAL, unit TEXT,
            rate REAL, delivery_date TEXT, note TEXT, status TEXT DEFAULT 'open', created_at TEXT, updated_at TEXT)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS farmer_sessions (
            token TEXT PRIMARY KEY, farmer_id INTEGER, created_at TEXT)''')
        try:
            cur.execute("INSERT OR IGNORE INTO section_groups (group_name, password_hash) VALUES ('sourcing', '1008')")
            # team password: opens the app for staff (farmers only get their quotation page)
            cur.execute("INSERT OR IGNORE INTO section_groups (group_name, password_hash) VALUES ('staff', '1008')")
        except sqlite3.OperationalError:
            pass  # created with the other groups on first start
        conn.commit()
    finally:
        conn.close()


def _mobile_key(v):
    d = _re.sub(r'\D', '', str(v or ''))
    return d[-10:] if len(d) >= 10 else d


def _sourcing_staff_ok():
    key = request.headers.get('X-Sourcing-Key') or ''
    if not key:
        return False
    conn = get_db()
    try:
        rows = conn.execute("SELECT password_hash FROM section_groups WHERE group_name IN ('sourcing', 'admin')").fetchall()
    finally:
        conn.close()
    return any(r[0] == key for r in rows)


@app.before_request
def _protect_sourcing():
    p = request.path
    if p.startswith('/sourcing/') and not p.startswith('/sourcing/spec_image/') and request.method != 'OPTIONS':
        if not _sourcing_staff_ok():
            return jsonify({'success': False, 'message': 'Sourcing password needed'}), 401
    return None


def _farmer_from_token():
    tok = (request.headers.get('X-Farmer-Token') or '').strip()
    if not tok:
        return None
    conn = get_db()
    try:
        r = conn.execute('SELECT f.id, f.name, f.mobile, f.active FROM farmer_sessions s JOIN sourcing_farmers f '
                         'ON f.id = s.farmer_id WHERE s.token = ?', (tok,)).fetchone()
    finally:
        conn.close()
    return {'id': r[0], 'name': r[1], 'mobile': r[2]} if r and r[3] else None


_FARMER_COLS = ['id', 'name', 'address', 'mobile', 'pincode', 'season', 'email', 'account_holder', 'account_number',
                'ifsc', 'bank_name', 'upi', 'active', 'created_at', 'updated_at']


def _farmer_dict(cur, r):
    f = dict(zip(_FARMER_COLS, r))
    cur.execute('SELECT item_name, season FROM sourcing_farmer_items WHERE farmer_id = ? ORDER BY item_name', (f['id'],))
    f['items'] = [{'item': i, 'season': s} for i, s in cur.fetchall()]
    return f


def _sourcing_stock_items(cur, today):
    canon, aliases = _load_item_catalog(cur)
    resolve = lambda n: _resolve_item(n, canon, aliases) or (str(n).strip() if n else '')
    cur.execute('SELECT DISTINCT item FROM stock_updates WHERE date >= ?', (_shift_date(today, -SOURCING_STOCK_DAYS),))
    items = {resolve(r[0]) for r in cur.fetchall() if r[0]}
    for t, col in (('sourcing_farmer_items', 'item_name'), ('sourcing_specs', 'item_name'), ('sourcing_quotes', 'item_name')):
        cur.execute(f'SELECT DISTINCT {col} FROM {t}')
        items |= {resolve(r[0]) for r in cur.fetchall() if r[0]}
    return sorted((i for i in items if i), key=str.lower)


def _quote_rows(cur, where, args, settings):
    cur.execute(f'SELECT q.id, q.farmer_id, f.name, f.mobile, f.pincode, q.item_name, q.qty, q.unit, q.rate, '
                f'q.delivery_date, q.note, q.status, q.created_at FROM sourcing_quotes q '
                f'LEFT JOIN sourcing_farmers f ON f.id = q.farmer_id WHERE {where}', args)
    keys = ('id', 'farmer_id', 'farmer', 'mobile', 'pincode', 'item', 'qty', 'unit', 'rate', 'delivery_date', 'note',
            'status', 'created_at')
    out = []
    for r in cur.fetchall():
        q = dict(zip(keys, r))
        # rate per kg to compare quotes made in different units
        kpu = _po_kg_per_unit(cur, q['item'], q['unit'], q['delivery_date'] or _ist_now().strftime('%Y-%m-%d'), settings)
        q['rate_per_kg'] = round(q['rate'] / kpu, 2) if kpu and q['rate'] else None
        q['value'] = round(_num(q['qty']) * _num(q['rate']), 2)
        out.append(q)
    return out


def _sort_quotes(qs):
    # cheapest first: per kg when it can be worked out, otherwise the rate itself
    return sorted(qs, key=lambda q: (q['rate_per_kg'] if q['rate_per_kg'] is not None else _num(q['rate']),
                                     q['delivery_date'] or ''))


# ---------------- staff side ----------------
@app.route('/sourcing/items', methods=['GET'])
def sourcing_items():
    today = _ist_now().strftime('%Y-%m-%d')
    conn = _report_conn()
    try:
        cur = conn.cursor()
        settings = _item_settings_map(cur)
        out = []
        for item in _sourcing_stock_items(cur, today):
            k = _norm_item(item)
            cur.execute('SELECT COUNT(*) FROM sourcing_farmer_items WHERE item_key = ?', (k,))
            farmers = cur.fetchone()[0]
            cur.execute('SELECT COUNT(*) FROM sourcing_specs WHERE item_key = ?', (k,))
            specs = cur.fetchone()[0]
            qs = _sort_quotes(_quote_rows(cur, "q.item_key = ? AND q.status = 'open' AND COALESCE(q.delivery_date, '') >= ?",
                                          (k, today), settings))
            best = qs[0] if qs else None
            out.append({'item': item, 'farmers': farmers, 'specs': specs, 'open_quotes': len(qs),
                        'best_rate': best['rate'] if best else None, 'best_unit': best['unit'] if best else None,
                        'best_farmer': best['farmer'] if best else None})
    finally:
        conn.close()
    return jsonify({'success': True, 'items': out})


@app.route('/sourcing/item', methods=['GET'])
def sourcing_item():
    """?item= -> farmers, specifications, images and quotations (cheapest first)."""
    item_raw = request.args.get('item') or ''
    status = request.args.get('status') or 'open'
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        item = _resolve_item(item_raw, canon, aliases) or item_raw.strip()
        k = _norm_item(item)
        settings = _item_settings_map(cur)
        cur.execute(f"SELECT {', '.join('f.' + c for c in _FARMER_COLS)} FROM sourcing_farmers f JOIN sourcing_farmer_items fi "
                    f"ON fi.farmer_id = f.id WHERE fi.item_key = ? ORDER BY f.name COLLATE NOCASE", (k,))
        farmers = [_farmer_dict(conn.cursor(), r) for r in cur.fetchall()]
        cur.execute('SELECT text FROM sourcing_specs WHERE item_key = ? ORDER BY position, id', (k,))
        specs = [r[0] for r in cur.fetchall()]
        cur.execute('SELECT id, file_name, caption, created_at FROM sourcing_spec_images WHERE item_key = ? ORDER BY id', (k,))
        images = [{'id': i, 'file_name': n, 'caption': c, 'created_at': t, 'url': f'/sourcing/spec_image/{i}'}
                  for i, n, c, t in cur.fetchall()]
        where, args = 'q.item_key = ?', [k]
        if status in ('open', 'accepted', 'rejected'):
            where += ' AND q.status = ?'
            args.append(status)
        quotes = _sort_quotes(_quote_rows(cur, where, args, settings))
    finally:
        conn.close()
    return jsonify({'success': True, 'item': item, 'farmers': farmers, 'specs': specs, 'images': images, 'quotes': quotes})


@app.route('/sourcing/farmers', methods=['GET'])
def sourcing_farmers():
    q = (request.args.get('q') or '').strip().lower()
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute(f"SELECT {', '.join(_FARMER_COLS)} FROM sourcing_farmers ORDER BY name COLLATE NOCASE")
        out = [_farmer_dict(conn.cursor(), r) for r in cur.fetchall()]
    finally:
        conn.close()
    if q:
        out = [f for f in out if q in f"{f['name']} {f['mobile']} {f['pincode']}".lower()]
    return jsonify({'success': True, 'farmers': out})


@app.route('/sourcing/farmer', methods=['POST'])
def sourcing_save_farmer():
    """JSON: farmer fields (+ "id" to edit) and "item" to link him to an item (with "item_season")."""
    b = request.get_json(silent=True) or {}
    name = str(b.get('name') or '').strip()
    mobile = _mobile_key(b.get('mobile'))
    if not name or len(mobile) != 10:
        return jsonify({'success': False, 'message': 'Farmer name and a 10-digit mobile number are needed'}), 400
    now = datetime.now().isoformat(timespec='seconds')
    vals = {c: (str(b.get(c)).strip() if b.get(c) not in (None, '') else None)
            for c in ('address', 'pincode', 'season', 'email', 'account_holder', 'account_number', 'ifsc', 'bank_name', 'upi')}
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        cur.execute('SELECT id FROM sourcing_farmers WHERE mobile = ?', (mobile,))
        same = cur.fetchone()
        fid = b.get('id')
        if same and (not fid or int(fid) != same[0]):
            if fid:
                return jsonify({'success': False, 'message': f'Mobile {mobile} belongs to another farmer'}), 400
            fid = same[0]  # existing farmer: update him and link the item
        if fid:
            cur.execute('UPDATE sourcing_farmers SET name=?, mobile=?, ' + ', '.join(f'{c}=?' for c in vals) +
                        ', active=?, updated_at=? WHERE id=?',
                        (name, mobile, *vals.values(), 0 if b.get('active') in (False, 0, '0') else 1, now, int(fid)))
        else:
            cur.execute('INSERT INTO sourcing_farmers (name, mobile, ' + ', '.join(vals) + ', active, created_at, updated_at) '
                        'VALUES (?, ?, ' + ', '.join('?' * len(vals)) + ', 1, ?, ?)', (name, mobile, *vals.values(), now, now))
            fid = cur.lastrowid
        if b.get('item'):
            item = _resolve_item(b['item'], canon, aliases) or str(b['item']).strip()
            cur.execute('INSERT OR REPLACE INTO sourcing_farmer_items (farmer_id, item_key, item_name, season) VALUES (?, ?, ?, ?)',
                        (int(fid), _norm_item(item), item, (b.get('item_season') or vals['season'])))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'id': int(fid),
                    'message': f'Saved. Farmer login: user name {mobile}, password = first name ({name.split()[0]})'})


@app.route('/sourcing/farmer/unlink', methods=['POST'])
def sourcing_unlink_farmer():
    b = request.get_json(silent=True) or {}
    conn = _report_conn()
    try:
        cur = conn.cursor()
        if b.get('delete'):
            cur.execute('DELETE FROM sourcing_farmer_items WHERE farmer_id = ?', (b.get('id'),))
            cur.execute('DELETE FROM farmer_sessions WHERE farmer_id = ?', (b.get('id'),))
            cur.execute('DELETE FROM sourcing_farmers WHERE id = ?', (b.get('id'),))
        else:
            cur.execute('DELETE FROM sourcing_farmer_items WHERE farmer_id = ? AND item_key = ?',
                        (b.get('id'), _norm_item(b.get('item'))))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True})


@app.route('/sourcing/specs', methods=['POST'])
def sourcing_save_specs():
    """JSON {"item", "points": ["...", "..."]} - replaces the item's specification points."""
    b = request.get_json(silent=True) or {}
    pts = [str(p).strip() for p in (b.get('points') or []) if str(p or '').strip()]
    now = datetime.now().isoformat(timespec='seconds')
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        item = _resolve_item(b.get('item'), canon, aliases) or str(b.get('item') or '').strip()
        if not item:
            return jsonify({'success': False, 'message': 'item is needed'}), 400
        cur.execute('DELETE FROM sourcing_specs WHERE item_key = ?', (_norm_item(item),))
        cur.executemany('INSERT INTO sourcing_specs (item_key, item_name, position, text, updated_at) VALUES (?, ?, ?, ?, ?)',
                        [(_norm_item(item), item, i, t, now) for i, t in enumerate(pts)])
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'points': len(pts)})


@app.route('/sourcing/spec_image', methods=['POST'])
def sourcing_add_image():
    """JSON {"item", "file_name", "file_b64", "caption"} - a reference image (optional) for the specification."""
    import base64
    b = request.get_json(silent=True) or {}
    try:
        data = base64.b64decode(b.get('file_b64') or '')
    except (ValueError, TypeError):
        data = b''
    if not data:
        return jsonify({'success': False, 'message': 'No image'}), 400
    if len(data) > SOURCING_IMAGE_MAX:
        return jsonify({'success': False, 'message': 'Image larger than 20 MB'}), 400
    ext = os.path.splitext(str(b.get('file_name') or ''))[1].lower()
    mime = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp',
            '.gif': 'image/gif', '.heic': 'image/heic'}.get(ext)
    if not mime:
        return jsonify({'success': False, 'message': 'Only jpg, png, webp, gif or heic images'}), 400
    stored = _uuid.uuid4().hex + ext
    # keep the server and the phones light: photos are shrunk to 1280 px (JPEG)
    # and a 320 px thumbnail is made for the lists (needs Pillow; else kept as sent)
    try:
        from PIL import Image as _PILImage, ImageOps as _PILOps
        import io as _io
        im = _PILOps.exif_transpose(_PILImage.open(_io.BytesIO(data)))
        im = im.convert('RGB')
        base = _uuid.uuid4().hex
        stored, mime = base + '.jpg', 'image/jpeg'
        big = im.copy()
        big.thumbnail((1280, 1280))
        big.save(os.path.join(_sourcing_image_dir(), stored), 'JPEG', quality=80, optimize=True)
        im.thumbnail((320, 320))
        im.save(os.path.join(_sourcing_image_dir(), base + '_t.jpg'), 'JPEG', quality=75, optimize=True)
    except Exception:
        with open(os.path.join(_sourcing_image_dir(), stored), 'wb') as fh:
            fh.write(data)
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        item = _resolve_item(b.get('item'), canon, aliases) or str(b.get('item') or '').strip()
        cur.execute('INSERT INTO sourcing_spec_images (item_key, item_name, file_name, stored_name, mime, caption, created_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?)', (_norm_item(item), item, b.get('file_name'), stored, mime,
                                                     (b.get('caption') or '').strip() or None,
                                                     datetime.now().isoformat(timespec='seconds')))
        iid = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'id': iid, 'url': f'/sourcing/spec_image/{iid}'})


@app.route('/sourcing/spec_image/<int:iid>', methods=['GET'])
def sourcing_get_image(iid):
    from flask import send_file
    conn = get_db()
    try:
        r = conn.execute('SELECT stored_name, mime FROM sourcing_spec_images WHERE id = ?', (iid,)).fetchone()
    finally:
        conn.close()
    if not r:
        return jsonify({'success': False, 'message': 'Not found'}), 404
    path = os.path.join(_sourcing_image_dir(), os.path.basename(r[0]))
    if request.args.get('thumb'):
        t = os.path.splitext(path)[0] + '_t.jpg'
        if os.path.exists(t):
            path = t
    if not os.path.exists(path):
        return jsonify({'success': False, 'message': 'File missing'}), 404
    resp = send_file(path, mimetype='image/jpeg' if path.endswith('_t.jpg') else r[1], max_age=7 * 24 * 3600)
    return resp


@app.route('/sourcing/spec_image/<int:iid>/delete', methods=['POST'])
def sourcing_delete_image(iid):
    if not _sourcing_staff_ok():
        return jsonify({'success': False, 'message': 'Sourcing password needed'}), 401
    conn = get_db()
    try:
        r = conn.execute('SELECT stored_name FROM sourcing_spec_images WHERE id = ?', (iid,)).fetchone()
        conn.execute('DELETE FROM sourcing_spec_images WHERE id = ?', (iid,))
        conn.commit()
    finally:
        conn.close()
    if r:
        p = os.path.join(_sourcing_image_dir(), os.path.basename(r[0]))
        for f in (p, os.path.splitext(p)[0] + '_t.jpg'):
            try:
                os.remove(f)
            except OSError:
                pass
    return jsonify({'success': True})


@app.route('/sourcing/quote_status', methods=['POST'])
def sourcing_quote_status():
    b = request.get_json(silent=True) or {}
    st = b.get('status')
    if st not in ('open', 'accepted', 'rejected'):
        return jsonify({'success': False, 'message': 'status: open / accepted / rejected'}), 400
    conn = get_db()
    try:
        conn.execute('UPDATE sourcing_quotes SET status = ?, updated_at = ? WHERE id = ?',
                     (st, datetime.now().isoformat(timespec='seconds'), b.get('id')))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True})


# ---------------- farmer side ----------------
@app.route('/farmer/login', methods=['POST'])
def farmer_login():
    """JSON {"mobile", "password"}: user name = mobile number, password = first name (any case)."""
    b = request.get_json(silent=True) or {}
    mobile = _mobile_key(b.get('mobile'))
    pw = str(b.get('password') or '').strip().lower()
    conn = get_db()
    try:
        r = conn.execute('SELECT id, name, active FROM sourcing_farmers WHERE mobile = ?', (mobile,)).fetchone()
        first = str(r[1] or '').strip().split()[0].lower() if r and str(r[1] or '').strip() else None
        if not r or not r[2] or not first or pw != first:
            return jsonify({'success': False, 'message': 'Wrong mobile number or password'}), 401
        tok = _secrets.token_urlsafe(32)
        conn.execute('INSERT INTO farmer_sessions (token, farmer_id, created_at) VALUES (?, ?, ?)',
                     (tok, r[0], datetime.now().isoformat(timespec='seconds')))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'token': tok, 'farmer': {'id': r[0], 'name': r[1], 'mobile': mobile}})


@app.route('/farmer/logout', methods=['POST'])
def farmer_logout():
    tok = (request.headers.get('X-Farmer-Token') or '').strip()
    conn = get_db()
    try:
        conn.execute('DELETE FROM farmer_sessions WHERE token = ?', (tok,))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True})


@app.route('/farmer/me', methods=['GET'])
def farmer_me():
    f = _farmer_from_token()
    if not f:
        return jsonify({'success': False, 'message': 'Please log in again'}), 401
    conn = _report_conn()
    try:
        cur = conn.cursor()
        settings = _item_settings_map(cur)
        cur.execute('SELECT item_key, item_name, season FROM sourcing_farmer_items WHERE farmer_id = ? ORDER BY item_name', (f['id'],))
        items = []
        for k, name, season in cur.fetchall():
            c2 = conn.cursor()
            c2.execute('SELECT text FROM sourcing_specs WHERE item_key = ? ORDER BY position, id', (k,))
            specs = [r[0] for r in c2.fetchall()]
            c2.execute('SELECT id, caption FROM sourcing_spec_images WHERE item_key = ? ORDER BY id', (k,))
            images = [{'id': i, 'caption': c, 'url': f'/sourcing/spec_image/{i}'} for i, c in c2.fetchall()]
            # competition, without names or rates: other farmers registered / quoting for the item
            c2.execute('SELECT COUNT(*) FROM sourcing_farmer_items fi JOIN sourcing_farmers f ON f.id = fi.farmer_id '
                       'WHERE fi.item_key = ? AND fi.farmer_id != ? AND f.active = 1', (k, f['id']))
            others = c2.fetchone()[0]
            c2.execute("SELECT COUNT(DISTINCT farmer_id) FROM sourcing_quotes WHERE item_key = ? AND farmer_id != ? "
                       "AND status = 'open' AND COALESCE(delivery_date, '') >= ?", (k, f['id'], _ist_now().strftime('%Y-%m-%d')))
            quoting = c2.fetchone()[0]
            items.append({'item': name, 'season': season, 'specs': specs, 'images': images,
                          'other_farmers': others, 'other_farmers_quoting': quoting})
        quotes = _quote_rows(cur, 'q.farmer_id = ?', (f['id'],), settings)
        quotes.sort(key=lambda q: q['created_at'] or '', reverse=True)
        for q in quotes:  # a farmer does not see other farmers' rates
            q.pop('rate_per_kg', None)
    finally:
        conn.close()
    return jsonify({'success': True, 'farmer': f, 'items': items, 'quotes': quotes[:100]})


@app.route('/farmer/quote', methods=['POST'])
def farmer_quote():
    """JSON {"item", "qty", "unit": "kg|pcs|box|...", "rate" (per unit), "delivery_date": yyyy-MM-dd, "note"}"""
    f = _farmer_from_token()
    if not f:
        return jsonify({'success': False, 'message': 'Please log in again'}), 401
    b = request.get_json(silent=True) or {}
    qty, rate = _num(b.get('qty')), _num(b.get('rate'))
    d = _to_iso_date(b.get('delivery_date') or '')
    today = _ist_now().strftime('%Y-%m-%d')
    unit = _norm_unit(b.get('unit') or 'kg') or 'kg'
    if qty <= 0 or rate <= 0:
        return jsonify({'success': False, 'message': 'Enter the quantity and the rate'}), 400
    if not d or d < today:
        return jsonify({'success': False, 'message': 'Enter the date it will reach our warehouse (today or later)'}), 400
    conn = _report_conn()
    try:
        cur = conn.cursor()
        canon, aliases = _load_item_catalog(cur)
        item = _resolve_item(b.get('item'), canon, aliases) or str(b.get('item') or '').strip()
        cur.execute('SELECT 1 FROM sourcing_farmer_items WHERE farmer_id = ? AND item_key = ?', (f['id'], _norm_item(item)))
        if not cur.fetchone():
            return jsonify({'success': False, 'message': f'You are not registered for {item}'}), 403
        now = datetime.now().isoformat(timespec='seconds')
        cur.execute('INSERT INTO sourcing_quotes (farmer_id, item_key, item_name, qty, unit, rate, delivery_date, note, status, '
                    "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)",
                    (f['id'], _norm_item(item), item, qty, unit, rate, d, (b.get('note') or '').strip() or None, now, now))
        qid = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'id': qid, 'message': f'Quotation sent: {qty:g} {unit} of {item} @ ₹{rate:g}/{unit}, {d}'})


@app.route('/farmer/quote/<int:qid>/cancel', methods=['POST'])
def farmer_cancel_quote(qid):
    f = _farmer_from_token()
    if not f:
        return jsonify({'success': False, 'message': 'Please log in again'}), 401
    conn = get_db()
    try:
        conn.execute("DELETE FROM sourcing_quotes WHERE id = ? AND farmer_id = ? AND status = 'open'", (qid, f['id']))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True})


_setup_sourcing()

# =====================================================================
# DEVICE LOGINS: only registered devices (and logged-in farmers) reach the server
# =====================================================================
# Admin creates a login per phone / computer (Admin > Devices). The device logs
# in once (/device/login) and gets a secret key; the app sends it with EVERY
# request (one central place in the app), so nobody types it again.
#   * a device can be switched off at any time - its key stops working at once
#   * farmers: their own login key only opens /farmer/... and the spec photos
#   * "record only" mode (the start): requests without a key still work but are
#     counted (Admin > Devices shows them); "block" mode refuses them.
import time as _time_dev

_DEVICE_OPEN_PATHS = ('/device/login', '/device/admin_login', '/device/status', '/farmer/login')
_DEVICE_CACHE = {}           # token hash -> (device_id or None, checked_at)
_UNREG_BUF = {}              # (day, ip, path) -> count, flushed to the db every minute
_UNREG_FLUSH = {'at': 0.0}
_LOGIN_FAILS = {}            # ip -> [times]


def _setup_devices():
    conn = _report_conn()
    try:
        cur = conn.cursor()
        cur.execute('''CREATE TABLE IF NOT EXISTS devices (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, username TEXT UNIQUE, salt TEXT, password_hash TEXT,
            active INTEGER DEFAULT 1, created_at TEXT, last_login TEXT, last_seen TEXT, last_ip TEXT)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS device_tokens (
            token_hash TEXT PRIMARY KEY, device_id INTEGER, created_at TEXT)''')
        cur.execute('''CREATE TABLE IF NOT EXISTS unregistered_access (
            day TEXT, ip TEXT, path TEXT, count INTEGER, last_at TEXT, PRIMARY KEY (day, ip, path))''')
        cur.execute('''CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT)''')
        cur.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('device_mode', 'record')")
        conn.commit()
    finally:
        conn.close()


def _th(token):
    return _hashlib.sha256(str(token).encode('utf-8')).hexdigest()


_MODE_CACHE = {'v': None, 'at': 0.0}


def _device_mode():
    """'record' or 'block' (cached 30 s)."""
    if _MODE_CACHE['v'] and _time_dev.time() - _MODE_CACHE['at'] < 30:
        return _MODE_CACHE['v']
    conn = get_db()
    try:
        r = conn.execute("SELECT value FROM app_settings WHERE key = 'device_mode'").fetchone()
    except sqlite3.Error:
        r = None
    finally:
        conn.close()
    _MODE_CACHE.update(v=(r[0] if r else 'record') or 'record', at=_time_dev.time())
    return _MODE_CACHE['v']


def _device_for_token(token):
    """device id for an active device key (cached 60 s - switching off works within a minute)."""
    if not token:
        return None
    h = _th(token)
    hit = _DEVICE_CACHE.get(h)
    now = _time_dev.time()
    if hit and now - hit[1] < 60:
        return hit[0]
    conn = get_db()
    try:
        r = conn.execute('SELECT d.id FROM device_tokens t JOIN devices d ON d.id = t.device_id '
                         'WHERE t.token_hash = ? AND d.active = 1', (h,)).fetchone()
        did = r[0] if r else None
        if did:
            conn.execute('UPDATE devices SET last_seen = ?, last_ip = ? WHERE id = ?',
                         (_ist_now().strftime('%Y-%m-%d %H:%M'), request.remote_addr, did))
            conn.commit()
    finally:
        conn.close()
    _DEVICE_CACHE[h] = (did, now)
    return did


def _flush_unregistered(force=False):
    now = _time_dev.time()
    if not _UNREG_BUF or (not force and now - _UNREG_FLUSH['at'] < 60):
        return
    _UNREG_FLUSH['at'] = now
    items = list(_UNREG_BUF.items())
    _UNREG_BUF.clear()
    try:
        conn = get_db()
        try:
            at = _ist_now().strftime('%Y-%m-%d %H:%M')
            for (day, ip, path), n in items:
                conn.execute('INSERT INTO unregistered_access (day, ip, path, count, last_at) VALUES (?, ?, ?, ?, ?) '
                             'ON CONFLICT(day, ip, path) DO UPDATE SET count = count + excluded.count, last_at = excluded.last_at',
                             (day, ip, path, n, at))
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error as e:
        print(f'⚠️ [devices] could not record: {e}')


def _check_device():
    if request.method == 'OPTIONS':
        return None
    path = request.path.rstrip('/') or '/'
    if path in _DEVICE_OPEN_PATHS:
        return None
    if _device_for_token(request.headers.get('X-Device-Token')):
        return None
    # farmers: only their own pages and the specification photos
    if request.headers.get('X-Farmer-Token'):
        if path.startswith('/farmer/') or path.startswith('/sourcing/spec_image/'):
            return None
        return jsonify({'success': False, 'message': 'Not allowed'}), 403
    if path.startswith('/sourcing/spec_image/') and _device_mode() != 'block':
        return None
    if _device_mode() == 'block':
        return jsonify({'success': False, 'device_registration_needed': True,
                        'message': 'This device is not registered. Ask Admin for a device login.'}), 401
    # record only: allowed, counted for Admin > Devices
    seg = '/' + path.strip('/').split('/')[0]
    key = (_ist_now().strftime('%Y-%m-%d'), request.remote_addr or '?', seg)
    _UNREG_BUF[key] = _UNREG_BUF.get(key, 0) + 1
    _flush_unregistered()
    return None


# runs before every other check
app.before_request_funcs.setdefault(None, []).insert(0, _check_device)


@app.route('/device/login', methods=['POST'])
def device_login():
    """JSON {"username", "password"} -> {"token"} - the device keeps the token."""
    ip = request.remote_addr or '?'
    now = _time_dev.time()
    fails = [t for t in _LOGIN_FAILS.get(ip, []) if now - t < 900]
    if len(fails) >= 10:
        return jsonify({'success': False, 'message': 'Too many wrong attempts - try again in 15 minutes'}), 429
    b = request.get_json(silent=True) or {}
    user = str(b.get('username') or '').strip().lower()
    conn = get_db()
    try:
        r = conn.execute('SELECT id, name, salt, password_hash, active FROM devices WHERE username = ?', (user,)).fetchone()
        if not r or not r[4] or _hash_pw(r[2], str(b.get('password') or '')) != r[3]:
            _LOGIN_FAILS[ip] = fails + [now]
            return jsonify({'success': False, 'message': 'Wrong user name or password (or the device is switched off)'}), 401
        tok = _secrets.token_urlsafe(32)
        at = _ist_now().strftime('%Y-%m-%d %H:%M')
        conn.execute('INSERT INTO device_tokens (token_hash, device_id, created_at) VALUES (?, ?, ?)', (_th(tok), r[0], at))
        conn.execute('UPDATE devices SET last_login = ?, last_seen = ?, last_ip = ? WHERE id = ?', (at, at, ip, r[0]))
        conn.commit()
    finally:
        conn.close()
    _LOGIN_FAILS.pop(ip, None)
    return jsonify({'success': True, 'token': tok, 'device': r[1]})


@app.route('/device/admin_login', methods=['POST'])
def device_admin_login():
    """JSON {"password": <Admin password>, "device_name": "Owner phone"} -> {"token"}.
    The first way in: the Admin password registers THIS device (no device login
    needed), so Admin can then create device logins for the team in Admin > Devices.
    Logging in again with the same device name re-uses (and switches on) that device."""
    ip = request.remote_addr or '?'
    now = _time_dev.time()
    fails = [t for t in _LOGIN_FAILS.get(ip, []) if now - t < 900]
    if len(fails) >= 10:
        return jsonify({'success': False, 'message': 'Too many wrong attempts - try again in 15 minutes'}), 429
    b = request.get_json(silent=True) or {}
    if not _check_admin_key(str(b.get('password') or '')):
        _LOGIN_FAILS[ip] = fails + [now]
        return jsonify({'success': False, 'message': 'Wrong Admin password'}), 401
    name = (str(b.get('device_name') or '').strip() or 'Admin device')[:60]
    at = _ist_now().strftime('%Y-%m-%d %H:%M')
    conn = get_db()
    try:
        r = conn.execute("SELECT id FROM devices WHERE name = ? AND username LIKE 'admin-%' ORDER BY id LIMIT 1", (name,)).fetchone()
        if r:
            did = r[0]
            conn.execute('UPDATE devices SET active = 1 WHERE id = ?', (did,))
        else:
            salt = _secrets.token_hex(8)
            user = 'admin-' + _secrets.token_hex(3)
            conn.execute('INSERT INTO devices (name, username, salt, password_hash, active, created_at) VALUES (?, ?, ?, ?, 1, ?)',
                         (name, user, salt, _hash_pw(salt, _secrets.token_urlsafe(16)), at))
            did = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
        tok = _secrets.token_urlsafe(32)
        conn.execute('INSERT INTO device_tokens (token_hash, device_id, created_at) VALUES (?, ?, ?)', (_th(tok), did, at))
        conn.execute('UPDATE devices SET last_login = ?, last_seen = ?, last_ip = ? WHERE id = ?', (at, at, ip, did))
        conn.commit()
    finally:
        conn.close()
    _LOGIN_FAILS.pop(ip, None)
    try:
        _DEVICE_CACHE.clear()  # a switched-on device is let in at once
    except Exception:
        pass
    return jsonify({'success': True, 'token': tok, 'device': name, 'admin': True})


@app.route('/device/status', methods=['GET'])
def device_status():
    """Is this device registered? (and which mode the server is in)"""
    did = _device_for_token(request.headers.get('X-Device-Token'))
    name = None
    if did:
        conn = get_db()
        try:
            r = conn.execute('SELECT name FROM devices WHERE id = ?', (did,)).fetchone()
            name = r[0] if r else None
        finally:
            conn.close()
    return jsonify({'success': True, 'registered': bool(did), 'device': name, 'mode': _device_mode()})


def _admin_key_ok():
    k = request.headers.get('X-Admin-Key') or ''
    conn = get_db()
    try:
        r = conn.execute("SELECT password_hash FROM section_groups WHERE group_name = 'admin'").fetchone()
    finally:
        conn.close()
    return bool(k) and bool(r) and r[0] == k


@app.route('/devices', methods=['GET'])
def devices_list():
    if not _admin_key_ok():
        return jsonify({'success': False, 'message': 'Admin password needed'}), 401
    _flush_unregistered(force=True)
    conn = get_db()
    try:
        rows = conn.execute('SELECT id, name, username, active, created_at, last_login, last_seen, last_ip FROM devices '
                            'ORDER BY name COLLATE NOCASE').fetchall()
        since = _shift_date(_ist_now().strftime('%Y-%m-%d'), -6)
        unreg = conn.execute('SELECT day, ip, SUM(count), MAX(last_at), GROUP_CONCAT(path) FROM unregistered_access '
                             'WHERE day >= ? GROUP BY day, ip ORDER BY day DESC, MAX(last_at) DESC', (since,)).fetchall()
    finally:
        conn.close()
    keys = ('id', 'name', 'username', 'active', 'created_at', 'last_login', 'last_seen', 'last_ip')
    return jsonify({'success': True, 'mode': _device_mode(),
                    'devices': [dict(zip(keys, r)) for r in rows],
                    'unregistered': [{'day': d, 'ip': ip, 'requests': n, 'last_at': la,
                                      'screens': sorted(set((p or '').split(',')))[:12]} for d, ip, n, la, p in unreg]})


@app.route('/devices/save', methods=['POST'])
def devices_save():
    """JSON {"id"?, "name", "username", "password"? (needed for a new device / to reset), "active"?}"""
    if not _admin_key_ok():
        return jsonify({'success': False, 'message': 'Admin password needed'}), 401
    b = request.get_json(silent=True) or {}
    name = str(b.get('name') or '').strip()
    user = str(b.get('username') or '').strip().lower()
    pw = str(b.get('password') or '')
    if not name or not user or (not b.get('id') and len(pw) < 4):
        return jsonify({'success': False, 'message': 'Name, user name and a password of at least 4 characters are needed'}), 400
    if pw and len(pw) < 4:
        return jsonify({'success': False, 'message': 'Password: at least 4 characters'}), 400
    now = _ist_now().strftime('%Y-%m-%d %H:%M')
    conn = get_db()
    try:
        cur = conn.cursor()
        other = cur.execute('SELECT id FROM devices WHERE username = ?', (user,)).fetchone()
        if other and str(other[0]) != str(b.get('id') or ''):
            return jsonify({'success': False, 'message': f"User name '{user}' is already used"}), 400
        if b.get('id'):
            cur.execute('UPDATE devices SET name = ?, username = ? WHERE id = ?', (name, user, b['id']))
            if pw:
                salt = _secrets.token_hex(8)
                cur.execute('UPDATE devices SET salt = ?, password_hash = ? WHERE id = ?', (salt, _hash_pw(salt, pw), b['id']))
                cur.execute('DELETE FROM device_tokens WHERE device_id = ?', (b['id'],))  # logs the device out
            did = int(b['id'])
        else:
            salt = _secrets.token_hex(8)
            cur.execute('INSERT INTO devices (name, username, salt, password_hash, active, created_at) VALUES (?, ?, ?, ?, 1, ?)',
                        (name, user, salt, _hash_pw(salt, pw), now))
            did = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    _DEVICE_CACHE.clear()
    return jsonify({'success': True, 'id': did})


@app.route('/devices/active', methods=['POST'])
def devices_active():
    """JSON {"id", "active": true|false} - switch a device off (its key stops working) or on again."""
    if not _admin_key_ok():
        return jsonify({'success': False, 'message': 'Admin password needed'}), 401
    b = request.get_json(silent=True) or {}
    conn = get_db()
    try:
        conn.execute('UPDATE devices SET active = ? WHERE id = ?', (1 if b.get('active') else 0, b.get('id')))
        if b.get('delete'):
            conn.execute('DELETE FROM device_tokens WHERE device_id = ?', (b.get('id'),))
            conn.execute('DELETE FROM devices WHERE id = ?', (b.get('id'),))
        conn.commit()
    finally:
        conn.close()
    _DEVICE_CACHE.clear()
    return jsonify({'success': True})


@app.route('/devices/mode', methods=['POST'])
def devices_mode():
    """JSON {"mode": "record" | "block"}"""
    if not _admin_key_ok():
        return jsonify({'success': False, 'message': 'Admin password needed'}), 401
    mode = (request.get_json(silent=True) or {}).get('mode')
    if mode not in ('record', 'block'):
        return jsonify({'success': False, 'message': 'mode: record or block'}), 400
    if mode == 'block':
        did = _device_for_token(request.headers.get('X-Device-Token'))
        if not did:
            return jsonify({'success': False, 'message': 'Register THIS device first - otherwise it would be locked out too'}), 400
    conn = get_db()
    try:
        conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('device_mode', ?)", (mode,))
        conn.commit()
    finally:
        conn.close()
    _MODE_CACHE.update(v=mode, at=_time_dev.time())
    return jsonify({'success': True, 'mode': mode})


_setup_devices()

_setup_mandi_rate_columns()
_setup_client_unit_weights()
_setup_packaging_stock()
_setup_po_status()
_setup_tag_profit()
_setup_receivables()
_setup_rcv_statements()
_setup_entry_tags()
_setup_gpm_extra_costs()
_setup_report_automation()




# =====================================================================
# DAILY E-MAIL: Admin Report (all items) + GPM of the previous control date
# =====================================================================
import smtplib as _smtplib
from email.message import EmailMessage as _EmailMessage

_EMAIL_DEFAULTS = {'enabled': 0, 'recipients': '', 'send_after': '12:30', 'include_gpm': 1,
                   'smtp_host': 'smtp.gmail.com', 'smtp_port': 587, 'smtp_user': '', 'smtp_password': '',
                   'sender_name': 'Shabari Warehouse', 'use_ssl': 0}


def _setup_email_tables():
    conn = get_db()
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS email_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1), enabled INTEGER, recipients TEXT, send_after TEXT,
            include_gpm INTEGER, smtp_host TEXT, smtp_port INTEGER, smtp_user TEXT, smtp_password TEXT,
            sender_name TEXT, use_ssl INTEGER, updated_at TEXT)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS email_log (
            control_date TEXT PRIMARY KEY, status TEXT, attempts INTEGER DEFAULT 0,
            recipients TEXT, message TEXT, sent_at TEXT)''')
        conn.commit()
    finally:
        conn.close()


def _email_settings(cur):
    cur.execute('SELECT enabled, recipients, send_after, include_gpm, smtp_host, smtp_port, smtp_user, '
                'smtp_password, sender_name, use_ssl FROM email_settings WHERE id = 1')
    r = cur.fetchone()
    s = dict(_EMAIL_DEFAULTS)
    if r:
        for k, v in zip(['enabled', 'recipients', 'send_after', 'include_gpm', 'smtp_host', 'smtp_port',
                         'smtp_user', 'smtp_password', 'sender_name', 'use_ssl'], r):
            if v is not None:
                s[k] = v
    return s


def _recipient_list(text):
    return [e.strip() for e in _re.split(r'[,;\s]+', str(text or '')) if '@' in e]


def _send_report_email(control_date, recipients=None):
    """Builds the Excel files for control_date and e-mails them. Returns (ok, message)."""
    conn = get_db()
    try:
        s = _email_settings(conn.cursor())
    finally:
        conn.close()
    to = recipients or _recipient_list(s['recipients'])
    if not to:
        return False, 'No e-mail addresses saved'
    if not s['smtp_user'] or not s['smtp_password']:
        return False, 'E-mail account (sender e-mail and app password) not set'
    _process_report_queue_safe(timeout=60)
    files = []
    try:
        files.append(_report_range_xlsx(control_date, control_date))
        if s['include_gpm']:
            # the Purchase Report is used when one is uploaded for the day
            files.append(_gpm_xlsx(control_date, control_date, 'auto'))
    except Exception as e:  # noqa: BLE001 - report the reason in the log
        return False, f'Could not build the Excel files: {e}'
    d = datetime.strptime(control_date, '%Y-%m-%d').strftime('%d-%m-%Y')
    msg = _EmailMessage()
    msg['Subject'] = f'Daily report {d} - Admin Report' + (' and GPM' if s['include_gpm'] else '')
    msg['From'] = f"{s['sender_name']} <{s['smtp_user']}>" if s['sender_name'] else s['smtp_user']
    msg['To'] = ', '.join(to)
    msg.set_content(
        f"Attached for control date {d}:\n"
        f"- Admin Report of all items (opening stock, purchase, sales, dump, mandi, B grade, closing stock)\n"
        + ("- GPM analysis for the day (flags sheet lists anything missing, e.g. Sales Report not uploaded)\n" if s['include_gpm'] else '')
        + "\nSent automatically by the warehouse app.")
    for data, name in files:
        msg.add_attachment(data, maintype='application',
                           subtype='vnd.openxmlformats-officedocument.spreadsheetml.sheet', filename=name)
    try:
        port = int(s['smtp_port'] or 587)
        if s['use_ssl'] or port == 465:
            server = _smtplib.SMTP_SSL(s['smtp_host'], port, timeout=60)
        else:
            server = _smtplib.SMTP(s['smtp_host'], port, timeout=60)
            server.starttls()
        with server:
            server.login(s['smtp_user'], s['smtp_password'])
            server.send_message(msg)
    except Exception as e:  # noqa: BLE001
        return False, f'Sending failed: {e}'
    return True, f"Sent to {', '.join(to)}"


def _email_due_date(now):
    """Control date to send now, or None. The previous control date is sent
    once its closing stock (today's stock update) is entered and the send
    time has passed."""
    conn = get_db()
    try:
        cur = conn.cursor()
        s = _email_settings(cur)
        if not s['enabled'] or not _recipient_list(s['recipients']):
            return None
        hh, mm = (str(s['send_after'] or '12:30') + ':00').split(':')[:2]
        if (now.hour, now.minute) < (int(hh or 0), int(mm or 0)):
            return None
        today = now.strftime('%Y-%m-%d')
        cd = _shift_date(today, -1)
        cur.execute('SELECT status, attempts FROM email_log WHERE control_date = ?', (cd,))
        r = cur.fetchone()
        if r and (r[0] in ('sent', 'sending') or (r[1] or 0) >= 3):
            return None
        cur.execute('SELECT 1 FROM stock_updates WHERE date = ? LIMIT 1', (today,))
        if not cur.fetchone():
            return None  # closing stock not entered yet
        return cd
    finally:
        conn.close()


def _email_run_once():
    now = _ist_now()
    cd = _email_due_date(now)
    if not cd:
        return
    # claim the day so two server workers never send it twice
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute('BEGIN IMMEDIATE')
        cur.execute('SELECT status, attempts FROM email_log WHERE control_date = ?', (cd,))
        r = cur.fetchone()
        if r and (r[0] in ('sent', 'sending') or (r[1] or 0) >= 3):
            conn.rollback()
            return
        cur.execute('INSERT OR REPLACE INTO email_log (control_date, status, attempts, message, sent_at) '
                    'VALUES (?, ?, ?, ?, ?)', (cd, 'sending', (r[1] if r else 0) + 1, None, None))
        conn.commit()
    finally:
        conn.close()
    ok, message = _send_report_email(cd)
    conn = get_db()
    try:
        s = _email_settings(conn.cursor())
        conn.execute('UPDATE email_log SET status = ?, message = ?, recipients = ?, sent_at = ? WHERE control_date = ?',
                     ('sent' if ok else 'failed', message, s['recipients'], now.strftime('%Y-%m-%d %H:%M'), cd))
        conn.commit()
    finally:
        conn.close()
    print(f"[email] {cd}: {message}")


_EMAIL_LAST_CHECK = {'at': 0.0}


def _email_check_soon():
    """Checks at most every 5 minutes, in the background."""
    import time as _t
    if _t.time() - _EMAIL_LAST_CHECK['at'] < 300:
        return
    _EMAIL_LAST_CHECK['at'] = _t.time()

    def run():
        try:
            _email_run_once()
        except Exception as e:  # noqa: BLE001
            print(f'[email] check failed: {e}')
    _threading.Thread(target=run, daemon=True).start()


def _email_loop():
    import time as _t
    while True:
        _t.sleep(600)
        _email_check_soon()


@app.after_request
def _email_after_request(response):
    # also checked while the app is used (in case the host stops idle threads)
    try:
        _email_check_soon()
    except Exception:  # noqa: BLE001
        pass
    return response


def _email_settings_out(s):
    out = dict(s)
    out['smtp_password_set'] = bool(s.get('smtp_password'))
    out['smtp_password'] = ''
    out['recipients_list'] = _recipient_list(s.get('recipients'))
    return out


@app.route('/email_settings', methods=['GET'])
def get_email_settings():
    conn = get_db()
    try:
        cur = conn.cursor()
        s = _email_settings(cur)
        cur.execute('SELECT control_date, status, attempts, message, sent_at FROM email_log ORDER BY control_date DESC LIMIT 15')
        log = [{'control_date': r[0], 'status': r[1], 'attempts': r[2], 'message': r[3], 'sent_at': r[4]} for r in cur.fetchall()]
    finally:
        conn.close()
    return jsonify({'success': True, 'settings': _email_settings_out(s), 'log': log})


@app.route('/email_settings', methods=['POST'])
def save_email_settings():
    """JSON: {admin_key, enabled, recipients, send_after "HH:MM", include_gpm,
    smtp_host, smtp_port, smtp_user, smtp_password (empty = keep), sender_name, use_ssl}"""
    d = request.get_json(silent=True) or {}
    if not _check_admin_key(d.get('admin_key')):
        return jsonify({'success': False, 'message': 'Invalid admin password'}), 403
    bad = [e for e in _re.split(r'[,;\s]+', str(d.get('recipients') or '')) if e.strip() and '@' not in e]
    if bad:
        return jsonify({'success': False, 'message': f"Not an e-mail address: {', '.join(bad)}"}), 400
    send_after = str(d.get('send_after') or '12:30')
    if not _re.match(r'^\d{1,2}:\d{2}$', send_after):
        return jsonify({'success': False, 'message': 'Send time must be HH:MM'}), 400
    conn = get_db()
    try:
        cur = conn.cursor()
        s = _email_settings(cur)
        for k in ('enabled', 'include_gpm', 'use_ssl'):
            if k in d:
                s[k] = 1 if d.get(k) in (True, 1, '1', 'true') else 0
        for k in ('smtp_host', 'smtp_user', 'sender_name'):
            if k in d:
                s[k] = str(d.get(k) or '').strip()
        if 'recipients' in d:
            s['recipients'] = ', '.join(_recipient_list(d.get('recipients')))
        if 'smtp_port' in d:
            s['smtp_port'] = int(_num(d.get('smtp_port')) or 587)
        if (d.get('smtp_password') or '').strip():
            s['smtp_password'] = d['smtp_password'].strip().replace(' ', '')  # Gmail app passwords are shown with spaces
        s['send_after'] = send_after
        cur.execute('INSERT OR REPLACE INTO email_settings (id, enabled, recipients, send_after, include_gpm, smtp_host, '
                    'smtp_port, smtp_user, smtp_password, sender_name, use_ssl, updated_at) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (s['enabled'], s['recipients'], s['send_after'], s['include_gpm'], s['smtp_host'], s['smtp_port'],
                     s['smtp_user'], s['smtp_password'], s['sender_name'], s['use_ssl'], datetime.now().isoformat(timespec='seconds')))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'success': True, 'settings': _email_settings_out(s)})


@app.route('/email_reports/send_now', methods=['POST'])
def email_send_now():
    """JSON: {admin_key, date: "YYYY-MM-DD" (control date, default yesterday)}"""
    d = request.get_json(silent=True) or {}
    if not _check_admin_key(d.get('admin_key')):
        return jsonify({'success': False, 'message': 'Invalid admin password'}), 403
    cd = _to_iso_date(d.get('date')) or _shift_date(_ist_now().strftime('%Y-%m-%d'), -1)
    ok, message = _send_report_email(cd)
    return jsonify({'success': ok, 'message': message, 'control_date': cd}), (200 if ok else 400)


_setup_email_tables()
_threading.Thread(target=_email_loop, daemon=True).start()

if __name__ == '__main__':
    init_db()
    _setup_report_automation()
    app.run(host='0.0.0.0', port=5000, debug=True)

