import psycopg

from regulaai.config import settings

if not settings.postgres_password:
    raise SystemExit("POSTGRES_PASSWORD is missing. Check your .env file.")

with psycopg.connect(settings.database_url, connect_timeout=10) as conn:
    row = conn.execute("select current_database(), current_user, version()").fetchone()
    print("Connected to database:", row[0], "as user:", row[1])
    print(row[2])