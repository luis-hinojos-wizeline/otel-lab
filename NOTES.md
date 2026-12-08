otel/opentelemetry-collector-contrib: 0.166.0

# Milestone 1 · Gotchas

## Port 5000 already in use on macOS (hit it)
- Symptom: `docker compose up` → `ports are not available: ... listen tcp 0.0.0.0:5000: bind: address already in use`. The image builds fine; the container fails to start.
- Cause: macOS AirPlay Receiver (`ControlCenter` process) listens on ports 5000 and 7000.
- Diagnose: `lsof -nP -iTCP:5000 -sTCP:LISTEN`
- Fix: turn off System Settings → General → AirDrop & Handoff → AirPlay Receiver, or map another host port (`"5001:5000"`) and use `localhost:5001` from the host.
- Only the host side of `host:container` is affected; container-to-container traffic (collector, java-app) doesn't use host ports.

## Java agent: not in the image, injected at runtime
- The Dockerfile has no OTel at all. Compose adds it with a read-only volume (`./otel/opentelemetry-javaagent.jar` → `/otel/`) plus `JAVA_TOOL_OPTIONS=-javaagent:...`.
- The JVM reads `JAVA_TOOL_OPTIONS` at startup as extra flags, so `ENTRYPOINT` doesn't change. Check: `docker compose logs java-app | head` should show `Picked up JAVA_TOOL_OPTIONS`.
- This is the same mechanism the Operator uses in Milestone 3 (initContainer copies the jar into an `emptyDir` instead of a bind mount).
- Watch out: if the jar hasn't been downloaded before `docker compose up`, Docker creates an empty *directory* at that path and the JVM fails (`Error opening zip file or JAR manifest missing`).
