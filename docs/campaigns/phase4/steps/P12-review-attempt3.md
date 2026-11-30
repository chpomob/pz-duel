# P12 — constats de la revue, tentative 3 (01/12/2026)

Le BUILD et le FIX ont tourné, puis VERIFY a expiré (Claude 900 s). Ces constats sont ceux que la
revue a rendus sur ce BUILD ; ils restent à satisfaire :

1. **blocker** — The new start gate breaks existing tests. The step's own report says it is incomplete, yet it was committed as a build.

   Preuve : _enter_countdown now calls _start_refusal and _start_allowed(state, "lobby"), which require state.start.start_eligible(). The P12 report lists 5 failures in tests/test_announce.py and tests/test_contract.py (test_match_tells_both_players_the_start_the_waves_and_the_end, test_broken_announcer_never_breaks_the_match, test_lobby_does_not_wait_for_a_wound, test_hook_seen_on_one_side_withdraws_nothing, test_known_failure_withdraws_at_l_and_is_announced). It also says the full gate was not green and that 'Aucun commit de succès n'est créé'. I reran it: `pytest tests/test_announce.py tests/test_contract.py -x` still fails on test_match_tells_both_players_the_start_the_waves_and_the_end. Commit d0f8308 still lands the change as 'build: phase4', with the full suite red.

2. **major** — Journal writes and fsync now run inside the engine state lock. This breaks the documented rule that the journal is written outside the lock so an fsync never stalls /api/state.

   Preuve : enter_phase (line ~2040) says 'Le journal s'écrit hors du verrou : un `fsync` ne doit pas figer `/api/state`'. The diff moves self.record_phase("countdown") into the _on_state change() callback in _enter_countdown. It also moves self._journal.write("state", {"phase": "running", ...}) and the MatchCore construction into change() in _enter_running (line ~1001). Both now run while Engine.lock (an RLock) is held. Before this change both writes happened outside the callback.

3. **major** — If out-reading is behind when the countdown ends, atoms are flushed to the pre-match journal instead of reaching the core. Before this change, running started before the read, so those atoms reached tick 0.

   Preuve : pump sets _boundary_events = [] once the countdown is over and calls _poll_out. Then `refusal = None if self._reading_behind() else self._advance(now_ms)`, so _enter_running is skipped while reading is behind. The buffered events then go through _take_event with _boundary_events=None and _core=None, which writes non-death atoms (e.g. zombie_kill) as pre-match `event` lines that never reach MatchCore. Only the next pass, once caught up, starts the core. test_p12_boundary_atoms_reach_the_first_tick_and_replay only covers the case with no backlog; the backlog parameter is tested only for the disconnect case.

4. **minor** — Holding atoms back at the boundary changes the pre-match journal order. Server-kind lines (cmd_result, caps, hook_seen) read in the same pass are written before atoms that came earlier in `out`.

   Preuve : _take_event appends non-SERVER_KINDS events to _boundary_events but handles SERVER_KINDS at once (it writes CMD_RESULT to the journal and updates window/probes). When running is refused at the boundary, the held atoms are journaled only after pump returns from _advance, so they no longer follow mod order. Nothing checks that replay or audit tolerate this reordering.

5. **minor** — If _start_allowed fails at the end of the countdown (player gone, eligibility revoked, lobby replaced), _enter_running returns None quietly. Every later pass then repeats the contract/rules checks and _publish with the countdown stuck at 0, and nothing is logged.

   Preuve : _advance calls _tick_countdown(max(0, ...)) and then _enter_running every pass once _countdown_over is true. In change(), `if not self._start_allowed(state, "countdown"): return` leaves entered=False, and the method returns None with no state log or event. Waiting for a player to come back is intended, but a revoked go or a replaced lobby with _stop unset would leave the match in countdown forever with no message.

