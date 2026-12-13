"""Rebuild fixture runs from browser actions, without a long-lived worker or shared disk."""
from datetime import UTC, datetime

from meal_agent import interactive
from meal_agent.events import Mailbox
from ui.runs import BridgeError, Run, Runs


class Waiting(Exception):
    """The next step needs another HTTP request."""


class DemoMailbox(Mailbox):
    def __init__(self, run):
        self.run = run

    def emit(self, kind, **data):
        seq = len(self.run.events) + 1
        self.run.events.append({"seq": seq, "type": kind, "ts": self.run.timestamp, "data": data})
        return seq

    def ask(self, kind, **data):
        seq = self.emit(kind, wait=True, **data)
        for reply in self.run.replies:
            if reply["reply_to"] == seq:
                return reply
        raise Waiting


class DemoRun(Run):
    def __init__(self, runs, args):
        stamp = runs.now
        if type(stamp) is not int or not 0 < stamp < 10**19:
            raise BridgeError("invalid demo timestamp")
        super().__init__(str(stamp), args, None, runs._finished)
        self.timestamp = stamp / 1e9
        self.created = datetime.fromtimestamp(self.timestamp, UTC).isoformat()
        self.directory = runs.output / self.id / "out"
        self.directory.mkdir(parents=True)
        self.state = "running"
        self.advance()

    def advance(self):
        self.events.clear()
        try:
            interactive._run(self.args, self.directory, DemoMailbox(self))
        except Waiting:
            self.note = self.events[-1]["type"]
            return
        self.state = "finished"
        self.on_finish(self)

    def reply(self, payload):
        waiting = self.waiting()
        if self.state != "running" or not waiting or payload.get("reply_to") != waiting["seq"]:
            raise BridgeError("the demo is not waiting for this reply", 409)
        self.replies.append(payload)
        self.advance()


class DemoRuns(Runs):
    hosted = True
    now: int

    def start(self, body):
        # Enforce this on every request, including all replayed browser data.
        if body.get("store", "fixture") != "fixture":
            raise BridgeError("live checkout is disabled in the hosted demo", 403)
        if any(run.state == "running" for run in self.runs.values()):
            raise BridgeError("finish or cancel the current run first", 409)
        args = self.run_args(body)
        run = DemoRun(self, args)
        self.runs[run.id] = run
        return run
