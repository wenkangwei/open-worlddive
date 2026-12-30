#!/usr/bin/env python3
"""Reference bubble state machine for Niji Phone P0.

Pure stdlib; the Android layer ports this class to Kotlin.
States decide which bubble asset to show; expanded chat/Live2D/voice are separate.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class State(str, Enum):
    IDLE = "idle"
    SLEEPY = "sleepy"
    WAKE = "wake"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    SURPRISED = "surprised"
    POUT = "pout"
    EDGE_HIDDEN = "edge_hidden"
    EXPANDED = "expanded"


ASSETS = {
    State.IDLE: "niji-bubble-default.png",
    State.SLEEPY: "niji-bubble-sleepy.png",
    State.WAKE: "niji-bubble-happy.png",
    State.LISTENING: "niji-bubble-wink.png",
    State.THINKING: "niji-bubble-thinking.png",
    State.SPEAKING: "niji-bubble-happy.png",
    State.SURPRISED: "niji-bubble-surprised.png",
    State.POUT: "niji-bubble-pout.png",
    State.EDGE_HIDDEN: None,
    State.EXPANDED: None,
}


@dataclass(frozen=True)
class BubbleConfig:
    sleep_after: float = 60.0
    wake_anim: float = 0.8
    surprised_after: float = 3.0
    pout_after: float = 1.5
    thinking_timeout: float = 30.0


@dataclass(frozen=True)
class Change:
    at: float
    event: str
    old: State
    new: State
    asset: str | None


class BubbleStateMachine:
    def __init__(self, config: BubbleConfig | None = None, now: float = 0.0):
        self.cfg = config or BubbleConfig()
        self.state = State.IDLE
        self.since = now
        self.last_change: Change | None = None

    @property
    def asset(self) -> str | None:
        return ASSETS[self.state]

    def _go(self, new: State, event: str, now: float) -> Change:
        old = self.state
        self.state = new
        self.since = now
        ch = Change(now, event, old, new, ASSETS[new])
        self.last_change = ch
        return ch

    def tick(self, now: float) -> Change | None:
        """Drive timed transitions; call from Android main looper/Handler."""
        elapsed = now - self.since
        if self.state is State.WAKE and elapsed >= self.cfg.wake_anim:
            return self._go(State.LISTENING, "wake_anim_done", now)
        if self.state is State.SURPRISED and elapsed >= self.cfg.surprised_after:
            return self._go(State.IDLE, "surprised_done", now)
        if self.state is State.POUT and elapsed >= self.cfg.pout_after:
            return self._go(State.IDLE, "pout_done", now)
        if self.state is State.THINKING and elapsed >= self.cfg.thinking_timeout:
            return self._go(State.IDLE, "thinking_timeout", now)
        if self.state is State.IDLE and elapsed >= self.cfg.sleep_after:
            return self._go(State.SLEEPY, "idle_timeout", now)
        return None

    def on_event(self, event: str, now: float | None = None) -> Change | None:
        now = self.since if now is None else now
        s = self.state

        if event == "notification" and s not in (State.EXPANDED, State.EDGE_HIDDEN):
            return self._go(State.SURPRISED, event, now)
        if event == "poke" and s in (State.IDLE, State.SLEEPY, State.WAKE, State.LISTENING):
            return self._go(State.POUT, event, now)
        if event == "collapse" and s is State.EXPANDED:
            return self._go(State.IDLE, event, now)

        if s in (State.IDLE, State.SLEEPY):
            if event in ("tap", "wake_word"):
                return self._go(State.WAKE, event, now)
            if event == "drag_edge":
                return self._go(State.EDGE_HIDDEN, event, now)
        elif s is State.WAKE:
            if event in ("expand", "tap"):
                return self._go(State.EXPANDED, event, now)
            if event == "start_listening":
                return self._go(State.LISTENING, event, now)
        elif s is State.LISTENING:
            if event == "agent_thinking":
                return self._go(State.THINKING, event, now)
            if event == "stop_listening":
                return self._go(State.IDLE, event, now)
            if event == "expand":
                return self._go(State.EXPANDED, event, now)
        elif s is State.THINKING:
            if event == "agent_speaking":
                return self._go(State.SPEAKING, event, now)
            if event == "agent_done":
                return self._go(State.IDLE, event, now)
            if event == "expand":
                return self._go(State.EXPANDED, event, now)
        elif s is State.SPEAKING:
            if event == "agent_done":
                return self._go(State.IDLE, event, now)
            if event == "tap":
                return self._go(State.LISTENING, event, now)
        elif s in (State.SURPRISED, State.POUT):
            if event in ("tap", "wake_word"):
                return self._go(State.WAKE, event, now)
            if event == "expand":
                return self._go(State.EXPANDED, event, now)
        elif s is State.EDGE_HIDDEN:
            if event in ("tap", "drag_out", "wake_word"):
                return self._go(State.WAKE, event, now)
        elif s is State.EXPANDED:
            if event == "collapse":
                return self._go(State.IDLE, event, now)
        return None


if __name__ == "__main__":
    sm = BubbleStateMachine(now=0)
    for e, t in (("tap", 1), ("expand", 2), ("collapse", 3)):
        ch = sm.on_event(e, t)
        print(ch)
