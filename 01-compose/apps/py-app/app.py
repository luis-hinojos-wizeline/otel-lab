import logging
import os
import random
import time

import requests
from flask import Flask, jsonify

logging.basicConfig(level=logging.INFO)   # without this, INFO isn't emitted (the default is WARNING)
log = logging.getLogger("py-app")

app = Flask(__name__)
JAVA_URL = os.getenv("JAVA_URL", "http://java-app:8080")


@app.get("/checkout")
def checkout():
    sku = random.choice(["A1", "B2", "C3"])
    # Call to another service: this is where CONTEXT PROPAGATION shows up (distributed trace)
    price = requests.get(f"{JAVA_URL}/price/{sku}", timeout=5).json()
    log.info("checkout ok sku=%s total=%s", sku, price["price"])
    return jsonify(sku=sku, price=price)


@app.get("/slow")
def slow():
    time.sleep(random.uniform(0.6, 1.5))
    log.warning("slow response")
    return "slow\n"


@app.get("/error")
def error():
    log.error("simulated payment failure")
    raise RuntimeError("simulated failure")


@app.get("/payment")
def payment():
    # tax_id uses the Mexican RFC format; adapt the regex in 3.2 to your country's ID format
    email, card, tax_id = "john.doe@example.com", "4111 1111 1111 1111", "PEPJ800101AB1"
    try:  # span attribute (the OTel API is available thanks to auto-instrumentation)
        from opentelemetry import trace
        span = trace.get_current_span()
        span.set_attribute("user.email", email)
        span.set_attribute("payment.card", card)
    except ImportError:
        pass
    log.info("payment accepted customer=%s card=%s tax_id=%s", email, card, tax_id)
    return "ok\n"


if __name__ == "__main__":
    # no debug/reloader: Flask's reloader breaks auto-instrumentation
    app.run(host="0.0.0.0", port=5000)
