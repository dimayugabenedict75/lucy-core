"""Game mode for the chat model (plan item O5, user's rule): while the BIG model (12B) is loaded and something else
starts filling the GPU (a game), switch to the smaller model (4B), which leaves room to play. When the GPU has room
for the big model again, switch back. Called from Supervisor.tick() every ~20 s; no FastAPI, fake-clock testable.

Rules (Settings in runtime/data/llm_models.json, all optional):
  game_switch          true      turn the whole thing off with false
  game_low_free_mib    600       "something else is using the GPU" when free memory stays below this ...
  game_confirm_ticks   2         ... for this many checks in a row (~40 s), and nobody is chatting
  game_return_ticks    3         switch back after the big model has fitted for this many checks in a row (~1 min)
Never switches in the middle of a reply, while loading, or while the model sleeps (idle unload frees the GPU anyway).
"""
from __future__ import annotations

import asyncio
import logging

from lucy.server import llama_check

log = logging.getLogger("lucy.core.game_guard")


class GameGuard:
    def __init__(self) -> None:
        self.low_ticks = 0
        self.fit_ticks = 0
        self.switched_from: str | None = None          # model id we left because of a game
        self.last_action = ""

    def _cfg(self, llm, key, default):
        try:
            return type(default)(llm.cfg.get(key, default))
        except (TypeError, ValueError):
            return default

    def _smaller(self, llm, mid: str):
        need, _ = llm._need_mib(llm.models[mid])
        options = sorted((m for m in llm.models.values() if m["id"] != mid and llm._need_mib(m)[0] < need),
                         key=lambda m: llm._need_mib(m)[0], reverse=True)
        return options[0] if options else None

    async def tick(self, llm, busy: bool) -> str:
        """One check. Returns what it did ("" = nothing)."""
        if not self._cfg(llm, "game_switch", True) or busy or llm.sleeping or llm.phase != "idle" \
                or getattr(llm, "inflight", 0):
            return ""
        free = await asyncio.to_thread(llama_check.free_vram_mib, llm.cfg["llama_server"], 0.0)
        if free is None:
            return ""
        active = llm.active["id"]
        margin = self._cfg(llm, "vram_margin_mib", 700)
        if self.switched_from is None and active == llm.preferred:
            small = self._smaller(llm, active)
            if small is None or free >= self._cfg(llm, "game_low_free_mib", 600):
                self.low_ticks = 0
                return ""
            self.low_ticks += 1
            if self.low_ticks < self._cfg(llm, "game_confirm_ticks", 2):
                return ""
            self.low_ticks = 0
            self.switched_from = active
            big_label = llm.models[active]["label"]
            await llm.ensure_active(target_id=small["id"])
            llm.fallback_note = (f"something else (a game?) is using the GPU, so {small['label']} is loaded instead of "
                                 f"{big_label}; {big_label} comes back when the GPU has room")
            self.last_action = f"game mode: switched to {small['label']} ({free} MiB were free)"
            log.info(self.last_action)
            return self.last_action
        if self.switched_from is not None:
            if llm.preferred != self.switched_from:                # the user picked another model meanwhile
                self.switched_from, self.fit_ticks = None, 0
                return ""
            big = llm.models[self.switched_from]
            need_big, _ = llm._need_mib(big)
            need_now, _ = llm._need_mib(llm.active)
            if free + need_now >= need_big + margin:               # room for the big one once the small one is unloaded
                self.fit_ticks += 1
            else:
                self.fit_ticks = 0
                return ""
            if self.fit_ticks < self._cfg(llm, "game_return_ticks", 3):
                return ""
            self.switched_from, self.fit_ticks = None, 0
            await llm.ensure_active()                              # back to the preferred (big) model
            self.last_action = f"game mode over: {big['label']} loaded again"
            log.info(self.last_action)
            return self.last_action
        return ""
