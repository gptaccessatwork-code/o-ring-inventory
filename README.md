# O-Ring Inventory Tracker

A friendly PySide6 desktop app for recording O-rings issued to production staff
and marking them as returned. The default controlled stock is 250 and can be
changed at any time from **Adjust total stock**.

## Run

1. Install Python 3.10 or newer.
2. Install the dependency:

   ```powershell
   py -m pip install -r requirements.txt
   ```

3. Start the application:

   ```powershell
   py oring_inventory.py
   ```

## How it works

- Use **Issue O-rings** on the Dashboard to enter the staff name, quantity,
  issue date, and an optional note.
- The **Awaiting return** table shows every open issue. Click
  **Mark returned** when the staff member returns the O-rings.
- Open **History** to view all open and returned records, search/filter them,
  or export the full history to CSV.
- Use **Adjust total stock** in the top-right corner to change the leader's
  controlled quantity. The app prevents the total from being reduced below
  the quantity currently issued.

The app stores its data in `oring_inventory.db` in the same folder as the
script. Keep this database when moving or backing up the application. Runtime
diagnostics are written to `oring_inventory.log`. The header image is loaded
from `logo.png` in the same folder.

Made By Sankar | v1.0
