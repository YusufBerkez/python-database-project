"""Notification channels based on an abstract Notice base class."""

from abc import ABC, abstractmethod
import os
import sys

import requests

from src.models import now_utc_iso

DEFAULT_NTFY_SERVER = "https://ntfy.sh"
DEFAULT_NTFY_TOKEN_ENV = "NTFY_TOKEN"
HTTP_TIMEOUT_SECONDS = 10


class Notice(ABC):
    """Base class for alert delivery channels."""

    channel_name = "notice"

    def clean(self, text):
        return text.strip()

    @abstractmethod
    def send(self, text):
        pass


class ConsoleNotice(Notice):
    """Writes an alert block to stdout or a provided text stream."""

    channel_name = "console"

    def __init__(self, stream=None):
        self.stream = stream

    def send(self, text):
        body = super().clean(text)
        target = self.stream
        if target is None:
            target = sys.stdout
        target.write("\n" + "=" * 64 + "\n")
        target.write(body + "\n")
        target.write("=" * 64 + "\n")
        return "CONSOLE delivered"


class FileLogNotice(Notice):
    """Appends each alert as one line in a UTF-8 log file."""

    channel_name = "file_log"

    def __init__(self, log_path):
        self.log_path = log_path

    def send(self, text):
        body = super().clean(text)
        single_line = body.replace("\n", " | ")
        timestamp = now_utc_iso()
        try:
            with open(self.log_path, "a", encoding="utf-8") as handle:
                handle.write(f"{timestamp}\t{single_line}\n")
        except OSError as error:
            return f"FAILED file_log: {error}"
        return f"FILE_LOG appended to {self.log_path}"


class NtfyNotice(Notice):
    """Sends a push notification to an ntfy topic over HTTPS."""

    channel_name = "ntfy"

    def __init__(
        self,
        topic,
        server_url=DEFAULT_NTFY_SERVER,
        token_env=DEFAULT_NTFY_TOKEN_ENV,
        title="Allergen Guard Alert",
        priority="high",
    ):
        self.topic = topic.strip()
        self.server_url = server_url.rstrip("/")
        self.token_env = token_env
        self.title = title
        self.priority = priority

    def send(self, text):
        body = super().clean(text)
        if self.topic == "":
            return "FAILED ntfy: topic name is empty"

        url = f"{self.server_url}/{self.topic}"
        headers = {
            "Title": self.title,
            "Priority": self.priority,
            "Tags": "warning",
        }
        token = os.environ.get(self.token_env, "").strip()
        if token != "":
            headers["Authorization"] = f"Bearer {token}"

        try:
            response = requests.post(
                url,
                data=body.encode("utf-8"),
                headers=headers,
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
        except requests.exceptions.RequestException as error:
            return f"FAILED ntfy: {error}"

        return f"NTFY sent to {self.topic} (HTTP {response.status_code})"


def is_delivery_ok(ack_text):
    if not isinstance(ack_text, str):
        return False
    return not ack_text.startswith("FAILED")


def dispatch_notices(pending, text):
    """Send one alert message through every channel in pending."""
    results = []
    for notice in pending:
        ack = notice.send(text)
        sent_at = now_utc_iso()
        if is_delivery_ok(ack):
            status = "SENT"
        else:
            status = "FAILED"
        results.append((notice.channel_name, status, ack, sent_at))
    return results


def build_notice_channels(ntfy_topic="", log_path="", stream=None, title="Allergen Guard Alert"):
    """Build the active notification channels for a safety check."""
    channels = [ConsoleNotice(stream=stream)]
    if log_path is not None and log_path.strip() != "":
        channels.append(FileLogNotice(log_path.strip()))
    if ntfy_topic is not None and ntfy_topic.strip() != "":
        channels.append(NtfyNotice(topic=ntfy_topic.strip(), title=title))
    return channels
