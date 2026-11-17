"""Lamport logical clock. Owned by the Node: ticked on every send, updated on every receive."""


class LamportClock:
    def __init__(self):
        self.value = 0

    def tick(self):
        """Local event / before sending. Increments and returns the new value."""
        raise NotImplementedError

    def update(self, received):
        """On receive: value = max(value, received) + 1. Returns the new value."""
        raise NotImplementedError
