"""Token 经济：世界内货币账本（演示积分，非真实货币）。"""
from __future__ import annotations


class Ledger:
    def __init__(self, treasury: float = 50000.0):
        self.treasury = treasury
        self.entries: list[dict] = []
        self.seq = 0
        self.paid_out = 0.0  # 累计从金库付给 agent 的金额

    @staticmethod
    def _name(owner) -> str:
        return "金库" if owner == "treasury" else owner.name

    @staticmethod
    def _oid(owner) -> str:
        return "treasury" if owner == "treasury" else owner.id

    def balance(self, owner) -> float:
        return self.treasury if owner == "treasury" else owner.balance

    def _apply(self, owner, delta: float) -> None:
        if owner == "treasury":
            self.treasury += delta
        else:
            owner.balance = round(owner.balance + delta, 1)

    def transfer(self, frm, to, amount: float, kind: str, memo: str, ts: str) -> dict | None:
        amount = round(float(amount), 1)
        if amount <= 0 or frm is to:
            return None
        if frm != "treasury" and self.balance(frm) < amount:
            return None
        self._apply(frm, -amount)
        self._apply(to, amount)
        if frm == "treasury":
            self.paid_out = round(self.paid_out + amount, 1)
        self.seq += 1
        entry = {
            "id": self.seq, "ts": ts,
            "from": self._name(frm), "from_id": self._oid(frm),
            "to": self._name(to), "to_id": self._oid(to),
            "amount": amount, "kind": kind, "memo": memo,
        }
        self.entries.append(entry)
        if len(self.entries) > 400:
            self.entries = self.entries[-400:]
        return entry

    def last(self, n: int = 16) -> list[dict]:
        return list(reversed(self.entries[-n:]))
