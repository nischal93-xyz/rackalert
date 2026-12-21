"""``rackalert-sim`` command line.

rackalert-sim serve                       run simulator + fault API (MQTT from env)
rackalert-sim catalog                     list fault types and valid targets
rackalert-sim inject leak DH1-LEAK-Z3     inject a fault
rackalert-sim list                        active faults
rackalert-sim clear F3 | all              clear faults
rackalert-sim latency --runs 5            inject->alarm-event latency via MQTT
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time

import httpx


def _env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name, default)


def _api(args) -> httpx.Client:
    headers = {}
    if args.token:
        headers["X-Simulator-Token"] = args.token
    return httpx.Client(base_url=args.url, headers=headers, timeout=5)


def cmd_serve(args) -> int:
    import logging

    import uvicorn

    from .model import FacilityModel
    from .server import create_sim_app
    from .service import SimulatorService
    from .sinks import MqttSink

    logging.basicConfig(level=logging.INFO)
    sink = MqttSink(
        args.mqtt_host,
        args.mqtt_port,
        _env("SIMULATOR_MQTT_USERNAME"),
        _env("SIMULATOR_MQTT_PASSWORD"),
        prefix=args.prefix,
    )
    service = SimulatorService(FacilityModel(seed=args.seed), sink, interval_s=args.interval)
    app = create_sim_app(service, args.token)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


def cmd_catalog(args) -> int:
    with _api(args) as c:
        for f in c.get("/faults/catalog").raise_for_status().json():
            print(f"{f['type']:<18} {f['description']}")
            print(f"{'':<18} targets: {', '.join(f['targets'])}")
    return 0


def cmd_inject(args) -> int:
    with _api(args) as c:
        r = c.post("/faults", json={"type": args.type, "target": args.target, "note": args.note})
        if r.status_code >= 400:
            print(r.text, file=sys.stderr)
            return 1
        print(json.dumps(r.json()))
    return 0


def cmd_list(args) -> int:
    with _api(args) as c:
        for f in c.get("/faults").raise_for_status().json():
            print(f"{f['id']:<5} {f['type']:<18} {f['target']}")
    return 0


def cmd_clear(args) -> int:
    with _api(args) as c:
        path = "/faults" if args.id == "all" else f"/faults/{args.id}"
        r = c.delete(path)
        print(r.text)
        return 0 if r.status_code < 400 else 1


async def _latency(args) -> int:
    import aiomqtt

    results: list[float] = []
    async with aiomqtt.Client(
        args.mqtt_host,
        args.mqtt_port,
        username=_env("RACKALERT_MQTT_USERNAME"),
        password=_env("RACKALERT_MQTT_PASSWORD"),
        identifier=f"rackalert-latency-{os.getpid()}",
    ) as client:
        await client.subscribe(f"{args.prefix}/alarms/#", qos=1)
        with _api(args) as api:
            for i in range(args.runs):
                api.delete("/faults")
                await asyncio.sleep(args.settle)
                t0 = time.time()
                fault = api.post("/faults", json={"type": args.type, "target": args.target})
                fault.raise_for_status()
                try:
                    async with asyncio.timeout(10):
                        async for msg in client.messages:
                            try:
                                ev = json.loads(msg.payload)
                            except ValueError:
                                continue  # e.g. broker healthcheck pings
                            if ev.get("kind") == "activated" and args.target in ev.get("tag", ""):
                                results.append((time.time() - t0) * 1000)
                                break
                except TimeoutError:
                    print(f"run {i + 1}: timeout", file=sys.stderr)
                    continue
                print(f"run {i + 1}: inject -> alarm event {results[-1]:.1f} ms")
            api.delete("/faults")
    if results:
        print(
            f"p50={statistics.median(results):.1f} ms  max={max(results):.1f} ms  n={len(results)}"
        )
    return 0 if results else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="rackalert-sim")
    ap.add_argument("--url", default=_env("RACKALERT_SIMULATOR_URL", "http://localhost:8100"))
    ap.add_argument("--token", default=_env("RACKALERT_SIMULATOR_TOKEN"))
    ap.add_argument("--mqtt-host", default=_env("RACKALERT_MQTT_HOST", "localhost"))
    ap.add_argument("--mqtt-port", type=int, default=int(_env("RACKALERT_MQTT_PORT", "1883")))
    ap.add_argument("--prefix", default=_env("RACKALERT_MQTT_TOPIC_PREFIX", "rackalert"))
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve")
    s.add_argument("--host", default="0.0.0.0")  # noqa: S104 - container bind
    s.add_argument("--port", type=int, default=8100)
    s.add_argument("--interval", type=float, default=1.0)
    s.add_argument("--seed", type=int, default=7)
    s.set_defaults(fn=cmd_serve)

    sub.add_parser("catalog").set_defaults(fn=cmd_catalog)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    i = sub.add_parser("inject")
    i.add_argument("type")
    i.add_argument("target")
    i.add_argument("--note")
    i.set_defaults(fn=cmd_inject)
    c = sub.add_parser("clear")
    c.add_argument("id")
    c.set_defaults(fn=cmd_clear)
    lat = sub.add_parser("latency")
    lat.add_argument("--type", default="leak")
    lat.add_argument("--target", default="DH1-LEAK-Z3")
    lat.add_argument("--runs", type=int, default=5)
    lat.add_argument("--settle", type=float, default=1.5)
    lat.set_defaults(fn=lambda a: asyncio.run(_latency(a)))

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
