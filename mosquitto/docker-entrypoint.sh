#!/bin/sh
# Build the broker password file from environment variables at start-up so that no
# credential is ever committed. Requires RACKALERT_MQTT_PASSWORD and SIMULATOR_MQTT_PASSWORD.
set -eu
: "${RACKALERT_MQTT_USERNAME:=rackalert-api}"
: "${SIMULATOR_MQTT_USERNAME:=rackalert-sim}"
: "${RACKALERT_MQTT_PASSWORD:?missing RACKALERT_MQTT_PASSWORD (run scripts/bootstrap_dev.py)}"
: "${SIMULATOR_MQTT_PASSWORD:?missing SIMULATOR_MQTT_PASSWORD (run scripts/bootstrap_dev.py)}"
mkdir -p /mosquitto/runtime
umask 077
: > /mosquitto/runtime/passwd
# Copy config with any Windows CRLF line endings stripped, so a checkout made with
# git autocrlf still produces a valid config.
tr -d '\r' < /mosquitto/config/mosquitto.conf > /mosquitto/runtime/mosquitto.conf
tr -d '\r' < /mosquitto/config/acl > /mosquitto/runtime/acl
mosquitto_passwd -b /mosquitto/runtime/passwd "$RACKALERT_MQTT_USERNAME" "$RACKALERT_MQTT_PASSWORD"
mosquitto_passwd -b /mosquitto/runtime/passwd "$SIMULATOR_MQTT_USERNAME" "$SIMULATOR_MQTT_PASSWORD"
chown -R mosquitto:mosquitto /mosquitto/runtime /mosquitto/data 2>/dev/null || true
exec mosquitto -c /mosquitto/runtime/mosquitto.conf
