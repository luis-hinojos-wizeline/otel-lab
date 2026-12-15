# File: 01-compose/loggen.py
import datetime
import json
import random
import sys
import time
import uuid

INCIDENT = "--incident" in sys.argv
BASE = [
    ("INFO", "user {u} logged in from {ip}"),
    ("INFO", "order {o} created by user {u} amount={m}"),
    ("INFO", "payment {o} authorized in {ms} ms"),
    ("WARN", "retrying inventory lookup order={o} attempt={n}"),
]
NEW = ("ERROR", "timeout connecting to bank-provider order={o} attempt={n}")

with open("logs/legacy.log", "a", buffering=1) as f:
    while True:
        lvl, tpl = NEW if INCIDENT and random.random() < 0.3 else random.choice(BASE)
        msg = tpl.format(u=random.randint(1000, 9999), ip=f"10.0.{random.randint(0,255)}.{random.randint(1,254)}",
                         o=uuid.uuid4().hex[:8], m=round(random.uniform(10, 900), 2),
                         ms=random.randint(20, 400), n=random.randint(1, 3))
        f.write(json.dumps({"ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                            "level": lvl, "msg": msg}) + "\n")
        time.sleep(0.05)
