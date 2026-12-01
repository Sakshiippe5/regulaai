from regulaai.config import Settings


def test_database_url_encodes_special_characters():
    s = Settings(_env_file=None, postgres_user="u", postgres_password="p@ss word", postgres_db="d")
    assert s.database_url == "postgresql://u:p%40ss%20word@localhost:5432/d"