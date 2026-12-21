"""Where simulator samples go: an MQTT broker, or a callback (embedded mode / tests)."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence

from .model import ActiveFault, Sample


def telemetry_topic(prefix: str, point: str) -> str:
    return f"{prefix}/telemetry/{point}"


def encode_sample(s: Sample, seq: int) -> bytes:
    return json.dumps(
        {"point": s.point, "value": s.value, "quality": s.quality, "ts": s.ts, "seq": seq},
        separators=(",", ":"),
    ).encode()


class CallbackSink:
    """Delivers samples in-process (no broker)."""

    def __init__(self, fn: Callable[[Sequence[Sample]], Awaitable[None] | None]) -> None:
        self._fn = fn

    async def __aenter__(self) -> CallbackSink:
        return self

    async def __aexit__(self, *exc) -> None:
        return None

    async def publish(self, samples: Sequence[Sample], seq: int) -> None:
        res = self._fn(samples)
        if res is not None:
            await res

    async def publish_faults(self, faults: Sequence[ActiveFault]) -> None:
        return None


class MqttSink:
    """Publishes each sample to ``<prefix>/telemetry/<point>`` with QoS 1."""

    def __init__(
        self,
        host: str,
        port: int = 1883,
        username: str | None = None,
        password: str | None = None,
        prefix: str = "rackalert",
        client_id: str = "rackalert-simulator",
    ) -> None:
        self.host, self.port = host, port
        self.username, self.password = username, password
        self.prefix = prefix
        self.client_id = client_id
        self._client = None

    async def __aenter__(self) -> MqttSink:
        import aiomqtt

        self._client = aiomqtt.Client(
            self.host,
            self.port,
            username=self.username,
            password=self.password,
            identifier=self.client_id,
            will=aiomqtt.Will(f"{self.prefix}/sim/online", b"0", qos=1, retain=True),
        )
        await self._client.__aenter__()
        await self._client.publish(f"{self.prefix}/sim/online", b"1", qos=1, retain=True)
        return self

    async def __aexit__(self, *exc) -> None:
        if self._client is not None:
            await self._client.__aexit__(*exc)
            self._client = None

    async def publish(self, samples: Sequence[Sample], seq: int) -> None:
        assert self._client is not None
        for s in samples:
            await self._client.publish(
                telemetry_topic(self.prefix, s.point), encode_sample(s, seq), qos=1
            )

    async def publish_faults(self, faults: Sequence[ActiveFault]) -> None:
        assert self._client is not None
        payload = json.dumps([vars(f) for f in faults]).encode()
        await self._client.publish(f"{self.prefix}/sim/faults", payload, qos=1, retain=True)
