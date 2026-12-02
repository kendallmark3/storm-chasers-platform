import sqlite3

DATABASE_URL = "orders.db"
db_password = "SuperSecret123"


def connect(url):
    return sqlite3.connect(url)
