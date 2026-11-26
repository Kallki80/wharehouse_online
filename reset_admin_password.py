"""Reset a forgotten password of the warehouse app - run this ON THE SERVER COMPUTER,
in the folder where flask_api.py and mydata.db are:

    python reset_admin_password.py                 (asks which group and the new password)
    python reset_admin_password.py admin 4321      (group, new password)

Groups: admin, po_so, inventory, lmd_fmd, sourcing, staff.
Only the password changes; no other data is touched. The server does not need a restart.
"""
import sqlite3
import sys
from pathlib import Path

DB = Path(__file__).resolve().parent / 'mydata.db'


def main():
    if not DB.exists():
        print(f'mydata.db not found next to this file ({DB}). Copy this file into the server folder and run it there.')
        return 1
    conn = sqlite3.connect(DB)
    try:
        groups = [r[0] for r in conn.execute('SELECT group_name FROM section_groups ORDER BY group_name')]
        if len(sys.argv) >= 3:
            group, new = sys.argv[1].strip(), sys.argv[2].strip()
        else:
            print('Password groups:', ', '.join(groups))
            group = input('Group to reset [admin]: ').strip() or 'admin'
            new = input('New password: ').strip()
        if group not in groups:
            print(f"No group '{group}'. Groups: {', '.join(groups)}")
            return 1
        if not new:
            print('The new password cannot be empty.')
            return 1
        conn.execute('UPDATE section_groups SET password_hash = ?, updated_at = CURRENT_TIMESTAMP WHERE group_name = ?', (new, group))
        conn.commit()
        print(f"Password of '{group}' changed. Use it in the app now.")
        return 0
    finally:
        conn.close()


if __name__ == '__main__':
    sys.exit(main())
