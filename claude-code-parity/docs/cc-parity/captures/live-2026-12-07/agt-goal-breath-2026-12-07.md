agt — BG-26 goal mark breathing, verified live 2026-12-07
=========================================================

Pane: 100x32 tmux, `uv run agt` with `TERM=xterm-256color COLORTERM=truecolor`
so the app agrees on a 24-bit colour system (Rich names it `truecolor`).

What was typed
--------------

    /goal breath test          (Enter)

The footer then read, with the counter ageing once a second:

      ⏸ manual mode on · esc to interrupt · ◎ /goal active (1s)        gpt-6-luna

The mark's colour, sampled from the escape stream
-------------------------------------------------

`38;2;R;G;B` is the truecolour foreground of the `◎` mark that follows it. The
cycle runs full → dim → full over 4 s, through 20 quantised steps, never taking
more than 18 % off the permission colour. The shades are exactly
`blend_toward_black("agent", goal_breath(step))`:

    step  factor  colour     step  factor  colour
      0   1.000   #bb9af7     10   0.820   #997eca   <- dimmest
      1   0.982   #b797f2     11   0.838   #9c81ce
      2   0.964   #b494ee     12   0.856   #a083d3
      3   0.946   #b091e9     13   0.874   #a386d7
      4   0.928   #ad8ee5     14   0.892   #a689dc
      5   0.910   #aa8ce0     15   0.910   #aa8ce0
      6   0.892   #a689dc     16   0.928   #ad8ee5
      7   0.874   #a386d7     17   0.946   #b091e9
      8   0.856   #a083d3     18   0.964   #b494ee
      9   0.838   #9c81ce     19   0.982   #b797f2

Captured sequence (consecutive distinct shades, with the counter alongside):

    38;2;166;137;220m◎ /goal active (1s)
    38;2;163;134;215m◎ /goal active (1s)
    38;2;160;131;211m◎ /goal active (1s)
    38;2;156;129;206m◎ /goal active (1s)
    38;2;153;126;202m◎ /goal active (1s)
    38;2;156;129;206m◎ /goal active (2s)
    38;2;160;131;211m◎ /goal active (2s)
    38;2;163;134;215m◎ /goal active (2s)
    38;2;166;137;220m◎ /goal active (2s)
    38;2;170;140;224m◎ /goal active (2s)
    38;2;173;142;229m◎ /goal active (3s)
    38;2;176;145;233m◎ /goal active (3s)
    38;2;180;148;238m◎ /goal active (3s)
    38;2;183;151;242m◎ /goal active (3s)
    38;2;187;154;247m◎ /goal active (4s)   <- back to full
    38;2;183;151;242m◎ /goal active (4s)
    ...

Every captured value is one of the twenty in the table — the sequence runs
step 6 → 5 → 4 → 3 → 2 → 3 … 9 → 10 → 9 → 8 → 7 → 6 …, i.e. the counter reached
the second half of the breath and climbed back to full (#bb9af7, step 0) at 4 s.
Eleven distinct shades appear over one breath, and each is *held* across several
0.12 s ticks rather than repainted every frame: the app compares the quantised
step and only redraws the footer when the shade changes.

Before the fix
--------------

The same pane with the same goal showed the mark as one static colour for the
whole session:

    38;2;187;154;247m◎ /goal active (1s)  ... (32s)  ... (61s)

which is what `requirements.md` BG-26 calls "static without motion or true
colour" — except this terminal had true colour, so the mark should have been
breathing.

Root cause: `AgtApp.truecolor()` compared Rich's colour-system name against
`"full"`. Rich calls the 24-bit system `truecolor` (`ColorSystem.TRUECOLOR`),
so the answer was always no and the app drew the static colour by design.
