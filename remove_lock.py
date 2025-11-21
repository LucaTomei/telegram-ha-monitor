import sqlite3
conn = sqlite3.connect(r"\\ysharepath\monitor_data.db")
cursor = conn.cursor()
cursor.execute("DELETE FROM storage WHERE key LIKE 'lock_%'")
cursor.execute("DELETE FROM storage WHERE key LIKE 'heartbeat_%'")
conn.commit()
conn.close()
print("✅ Lock e heartbeat puliti")