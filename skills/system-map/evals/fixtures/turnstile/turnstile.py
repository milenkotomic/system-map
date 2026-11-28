"""A coin turnstile."""

VALID_COINS = {10, 50, 100}
MAX_FORCED = 3


class Turnstile:
    def __init__(self):
        self.state = "locked"
        self.forced = 0

    def coin(self, value):
        if self.state == "alarm":
            return
        if value in VALID_COINS:
            self.state = "unlocked"
            self.forced = 0
        # an invalid coin is returned and nothing changes

    def push(self):
        if self.state == "unlocked":
            self.state = "locked"
            return True
        if self.state == "locked":
            self.forced += 1
            if self.forced >= MAX_FORCED:
                self.state = "alarm"
        return False

    def reset(self):
        if self.state == "alarm":
            self.state = "locked"
            self.forced = 0
