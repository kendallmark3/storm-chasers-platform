from app.settings import DATABASE_URL, connect


def handler(event):
    conn = connect(DATABASE_URL)
    order_id = event["order_id"]
    rows = conn.execute("SELECT * FROM orders WHERE id = " + order_id)
    return {"orders": list(rows)}
