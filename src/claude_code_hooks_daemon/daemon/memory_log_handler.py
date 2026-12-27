"""In-memory circular log buffer for daemon logging.

Stores logs in memory to avoid I/O overhead during request processing.
Log cleanup happens asynchronously after responses are sent.
"""

import logging
import uuid
from collections import Counter, deque

from claude_code_hooks_daemon.utils.log_elision import elide_record_arguments

logger = logging.getLogger(__name__)


class MemoryLogHandler(logging.Handler):
    """Logging handler that stores records in a circular in-memory buffer.

    Avoids file I/O overhead during request processing while maintaining
    a viewable log history.

    Records from INFO upwards are held a second time, in a buffer of their own: a busy
    session writes a thousand debug records within half a minute, which would push out
    the one line that tells what the daemon did (GitHub #1214).
    """

    def __init__(self, max_records: int = 1000) -> None:
        """Initialize memory log handler.

        Args:
            max_records: Maximum number of log records each of the two buffers keeps
        """
        super().__init__()
        self.max_records = max_records
        self.records: deque[logging.LogRecord] = deque(maxlen=max_records)
        self._notable: deque[logging.LogRecord] = deque(maxlen=max_records)
        self._emitted: Counter[int] = Counter()
        # Tells a follower that a total belongs to another daemon than the last one did.
        self.run_id = uuid.uuid4().hex

    def emit(self, record: logging.LogRecord) -> None:
        """Store log record in memory buffer.

        Args:
            record: Log record to store
        """
        try:
            # Store the record in circular buffer
            # deque with maxlen automatically drops oldest when full
            self.records.append(record)
            if record.levelno >= logging.INFO:
                self._notable.append(record)
            self._emitted[record.levelno] += 1
        except (MemoryError, AttributeError, TypeError):
            # Expected errors in append/access
            self.handleError(record)
        except Exception as e:
            # Unexpected errors - log and handle
            logger.error("Unexpected error in memory log handler: %s", e, exc_info=True)
            self.handleError(record)

    def get_logs(self, count: int | None = None, *, elide_arguments: bool = False) -> list[str]:
        """Get formatted log messages from buffer.

        Args and returned lines are those of :meth:`read`.
        """
        return self.read(count, elide_arguments=elide_arguments)[0]

    def read(
        self,
        count: int | None = None,
        *,
        threshold: int = logging.NOTSET,
        elide_arguments: bool = False,
    ) -> tuple[list[str], int]:
        """Get the formatted lines of a level, and how many there have been.

        Both are of one moment. The lock that writing takes is held for the copy alone, so
        no thread that logs waits for the formatting.

        Args:
            count: Number of recent lines of the level to return (None = all)
            threshold: Lowest level to return
            elide_arguments: Render each record from its format string with the
                interpolated runtime values removed. Off by default, because
                an operator reading their own daemon's logs on their own
                machine has nothing to be protected from. Bug reports turn it
                on: they are generated to be shared on a public tracker, and a
                log window is whatever the user happened to be doing moments
                earlier rather than anything predictable (Plan 00403).

        Returns:
            The formatted lines, oldest first, and the number of records of the level
            written since the start, held or dropped
        """
        self.acquire()
        try:
            records = list(self._notable if threshold >= logging.INFO else self.records)
            total = sum(number for level, number in self._emitted.items() if level >= threshold)
        finally:
            self.release()
        records = [record for record in records if record.levelno >= threshold]
        if count is not None:
            records = records[max(0, len(records) - count) :]
        if elide_arguments:
            records = [elide_record_arguments(record) for record in records]
        return [self.format(record) for record in records], total

    def clear(self) -> None:
        """Clear all logs from memory buffer."""
        self.records.clear()
        self._notable.clear()

    def get_record_count(self) -> int:
        """Get number of records currently in buffer.

        Returns:
            Number of log records stored
        """
        return len(self.records)

    def get_claude_md(self) -> str | None:
        return None
