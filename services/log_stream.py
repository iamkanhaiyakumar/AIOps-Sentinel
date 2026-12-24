"""Logs through Kafka: the API publishes, a worker stores, and old logs can be replayed."""

import logging
import threading
import time
from collections.abc import Iterable
from datetime import datetime

from confluent_kafka import Consumer, KafkaError, KafkaException, Message, Producer, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from services.log_events import LogEntry
from services.log_store import LogStore

TOPIC = "sentinel.logs"
BATCH = 100
DAY_MS = 24 * 60 * 60 * 1000
log = logging.getLogger("sentinel.stream")


class StreamUnavailable(Exception):
    """Kafka did not confirm every message, so the sender must try again."""


def client_config(servers: str) -> dict:
    # Client warnings go through our JSON logs instead of straight to stderr.
    return {"bootstrap.servers": servers, "log_level": 4, "logger": log}


def invalid_topic(topic: str) -> str:
    return topic + ".invalid"


def ensure_topics(servers: str, topic: str) -> None:
    wanted = [
        NewTopic(
            topic,
            num_partitions=3,
            replication_factor=1,
            config={"retention.ms": str(DAY_MS), "retention.bytes": str(64 * 1024 * 1024)},
        ),
        NewTopic(
            invalid_topic(topic),
            num_partitions=1,
            replication_factor=1,
            config={"retention.ms": str(7 * DAY_MS), "retention.bytes": str(16 * 1024 * 1024)},
        ),
    ]
    admin = AdminClient(client_config(servers) | {"socket.timeout.ms": 8000})
    for created in admin.create_topics(wanted, operation_timeout=8, request_timeout=8).values():
        try:
            created.result()
        except KafkaException as exc:
            if exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise StreamUnavailable("topics") from exc


class LogPublisher:
    def __init__(self, servers: str, topic: str = TOPIC):
        self.servers = servers
        self.topic = topic
        self.producer = Producer(
            client_config(servers)
            | {
                "acks": "all",
                "enable.idempotence": True,
                "linger.ms": 5,
                "request.timeout.ms": 5000,
                "delivery.timeout.ms": 8000,
            }
        )
        self._topics = threading.Lock()
        self._ready = False

    def publish(self, entries: Iterable[LogEntry]) -> int:
        """Return once Kafka has confirmed every entry. Logs of a workspace stay in order."""
        return self.send(
            self.topic, [(entry.workspace, entry.model_dump_json(), None) for entry in entries]
        )

    def send(self, topic: str, messages: list[tuple]) -> int:
        with self._topics:
            if not self._ready:
                ensure_topics(self.servers, self.topic)
                self._ready = True
        confirmed: list[bool] = []

        def delivered(error: KafkaError | None, _message: Message) -> None:
            confirmed.append(error is None)

        try:
            for key, value, headers in messages:
                self.producer.produce(topic, value, key=key, headers=headers, on_delivery=delivered)
        except (BufferError, KafkaException) as exc:
            raise StreamUnavailable("produce") from exc
        deadline = time.monotonic() + 10
        # Another thread's poll may run these callbacks, so wait on the count.
        while len(confirmed) < len(messages) and time.monotonic() < deadline:
            self.producer.poll(0.05)
        if len(confirmed) < len(messages) or not all(confirmed):
            # The topics may be gone, for example after the Kafka volume was reset.
            self._ready = False
            raise StreamUnavailable("delivery")
        return len(messages)

    def close(self) -> None:
        self.producer.flush(5)


def parse(messages: list[Message]) -> tuple[list[LogEntry], list[tuple]]:
    """Split raw messages into valid entries and messages for the invalid topic."""
    valid, invalid = [], []
    for message in messages:
        try:
            valid.append(LogEntry.model_validate_json(message.value() or b""))
        except ValidationError as exc:
            # Field names and error types only. The value stays in the message itself.
            first = exc.errors(include_input=False, include_url=False)[0]
            field = str(first["loc"][0]) if first["loc"] else "-"
            headers = [
                ("reason", f"{first['type']}:{field}"[:200].encode()),
                ("origin", f"{message.partition()}:{message.offset()}".encode()),
            ]
            invalid.append((message.key(), message.value(), headers))
    return valid, invalid


class LogWorker:
    """Move logs from Kafka to storage.

    Offsets are committed after storage, so a crash repeats messages instead of losing them.
    Entry ids make those repeats harmless.
    """

    def __init__(self, servers: str, store: LogStore, topic: str = TOPIC):
        self.store = store
        self.topic = topic
        self.publisher = LogPublisher(servers, topic)
        self.config = client_config(servers) | {
            "group.id": topic + ".store",
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
            "session.timeout.ms": 10_000,
        }
        self.failing = False
        self.consumer: Consumer | None = None

    def step(self, wait: float = 1) -> int:
        """Handle one batch. Return how many messages are finished; 0 also after a failure."""
        try:
            if not self.consumer:
                ensure_topics(self.config["bootstrap.servers"], self.topic)
                self.consumer = Consumer(self.config)
                self.consumer.subscribe([self.topic])
            batch = [m for m in self.consumer.consume(BATCH, wait) if not m.error()]
            if not batch:
                return 0
            try:
                self.handle(batch)
            except (SQLAlchemyError, StreamUnavailable):
                self.rewind(batch)
                raise
            self.consumer.commit(asynchronous=False)
        except (SQLAlchemyError, StreamUnavailable, KafkaException) as exc:
            if not self.failing:
                # The type only: driver messages can contain connection details.
                log.warning("log storage paused", extra={"fields": {"reason": type(exc).__name__}})
            self.failing = True
            return 0
        if self.failing:
            log.info("log storage resumed")
        self.failing = False
        return len(batch)

    def handle(self, batch: list[Message]) -> int:
        valid, invalid = parse(batch)
        if invalid:
            self.publisher.send(invalid_topic(self.topic), invalid)
            log.warning("invalid log messages", extra={"fields": {"count": len(invalid)}})
        return self.store.add([entry.row() for entry in valid]) if valid else 0

    def rewind(self, batch: list[Message]) -> None:
        """Read this batch again next time, instead of moving past it."""
        first: dict[int, int] = {}
        for message in batch:
            partition = message.partition()
            first[partition] = min(first.get(partition, message.offset()), message.offset())
        for partition, offset in first.items():
            self.consumer.seek(TopicPartition(self.topic, partition, offset))

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.step()
            if self.failing:
                stop.wait(1)

    def replay(self, since: datetime) -> int:
        """Store everything Kafka still holds from `since` up to now. Return the new entries.

        Reads beside the running workers and does not move their position.
        """
        reader = Consumer(self.config | {"group.id": self.config["group.id"] + "-replay"})
        added = 0
        try:
            partitions = reader.list_topics(self.topic, timeout=5).topics[self.topic].partitions
            at = int(since.timestamp() * 1000)
            starts = reader.offsets_for_times(
                [TopicPartition(self.topic, number, at) for number in partitions], timeout=5
            )
            remaining = {}
            for start in starts:
                _, end = reader.get_watermark_offsets(start, timeout=5)
                if 0 <= start.offset < end:
                    remaining[start.partition] = end
            reader.assign([start for start in starts if start.partition in remaining])
            idle = time.monotonic() + 30
            while remaining:
                batch = []
                for message in reader.consume(BATCH, 1):
                    if message.error():
                        raise KafkaException(message.error())
                    end = remaining.get(message.partition())
                    if end is None:
                        continue
                    if message.offset() < end:
                        batch.append(message)
                    if message.offset() >= end - 1:
                        del remaining[message.partition()]
                if batch:
                    # Invalid messages were already set aside the first time.
                    added += self.store.add([entry.row() for entry in parse(batch)[0]])
                    idle = time.monotonic() + 30
                elif remaining and time.monotonic() > idle:
                    raise StreamUnavailable("replay")
        except KafkaException as exc:
            raise StreamUnavailable("replay") from exc
        finally:
            reader.close()
        return added

    def close(self) -> None:
        if self.consumer:
            self.consumer.close()
        self.publisher.close()
