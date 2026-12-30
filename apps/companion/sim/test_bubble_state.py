#!/usr/bin/env python3
"""Tests for the reference bubble state machine (stdlib unittest)."""
from __future__ import annotations

import unittest

from bubble_state import BubbleConfig, BubbleStateMachine, State


class BubbleStateTest(unittest.TestCase):
    def setUp(self):
        self.sm = BubbleStateMachine(BubbleConfig(), now=0)

    def test_idle_to_sleepy_and_wake(self):
        self.assertEqual(self.sm.state, State.IDLE)
        ch = self.sm.tick(60.1)
        self.assertIsNotNone(ch)
        self.assertEqual(self.sm.state, State.SLEEPY)
        self.assertEqual(self.sm.asset, "niji-bubble-sleepy.png")
        ch = self.sm.on_event("tap", 61)
        self.assertEqual(self.sm.state, State.WAKE)
        self.assertEqual(self.sm.asset, "niji-bubble-happy.png")

    def test_wake_tap_expands(self):
        self.sm.on_event("tap", 1)
        ch = self.sm.on_event("tap", 1.2)
        self.assertEqual(ch.new, State.EXPANDED)
        self.assertIsNone(self.sm.asset)
        self.sm.on_event("collapse", 2)
        self.assertEqual(self.sm.state, State.IDLE)

    def test_wake_auto_listening(self):
        self.sm.on_event("tap", 1)
        self.sm.tick(1.5)
        self.assertEqual(self.sm.state, State.WAKE)
        self.sm.tick(1.9)
        self.assertEqual(self.sm.state, State.LISTENING)
        self.assertEqual(self.sm.asset, "niji-bubble-wink.png")

    def test_notification_surprised_returns_idle(self):
        self.sm.on_event("notification", 2)
        self.assertEqual(self.sm.state, State.SURPRISED)
        self.assertEqual(self.sm.asset, "niji-bubble-surprised.png")
        self.sm.tick(5.1)
        self.assertEqual(self.sm.state, State.IDLE)

    def test_poke_pout_returns_idle(self):
        self.sm.on_event("poke", 2)
        self.assertEqual(self.sm.state, State.POUT)
        self.sm.tick(3.6)
        self.assertEqual(self.sm.state, State.IDLE)

    def test_edge_hidden_and_restore(self):
        self.sm.on_event("drag_edge", 2)
        self.assertEqual(self.sm.state, State.EDGE_HIDDEN)
        self.assertIsNone(self.sm.asset)
        self.sm.on_event("drag_out", 3)
        self.assertEqual(self.sm.state, State.WAKE)

    def test_thinking_speaking_idle(self):
        self.sm.on_event("tap", 1)
        self.sm.on_event("start_listening", 1.1)
        self.sm.on_event("agent_thinking", 1.2)
        self.assertEqual(self.sm.asset, "niji-bubble-thinking.png")
        self.sm.on_event("agent_speaking", 2)
        self.assertEqual(self.sm.asset, "niji-bubble-happy.png")
        self.sm.on_event("agent_done", 3)
        self.assertEqual(self.sm.state, State.IDLE)

    def test_unknown_event_ignored(self):
        self.assertIsNone(self.sm.on_event("no_such_event", 1))
        self.assertEqual(self.sm.state, State.IDLE)

    def test_asset_mapping_covers_states(self):
        from bubble_state import ASSETS
        for state in State:
            self.assertIn(state, ASSETS)


if __name__ == "__main__":
    unittest.main()
