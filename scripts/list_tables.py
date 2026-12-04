import psycopg

from regulaai.config import settings

with psycopg.connect(settings.database_url, connect_timeout=10) as conn:
    rows = conn.execute(
        "select table_name from information_schema.tables "
        "where table_schema = 'public' order by table_name"
    ).fetchall()
    print("Tables in the database:")
    for (name,) in rows:
        print(" ", name)