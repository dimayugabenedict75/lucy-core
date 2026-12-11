# Lucy notices (V6 phase E)

Lucy can notice what you are doing on this PC and speak at natural breaks, instead of only on a schedule.

## What she looks at (and what never)

Every 5 seconds: which app is in front (process name), its window title (only if titles are on and the app is not
private), how many seconds since your last keyboard / mouse input, and whether a full-screen app or game owns the
screen. **Never** what you type, never the screen itself, never key counts. Only changes are written, to
`runtime\data\activity.sqlite`, and kept 3 days. Nothing leaves the PC.

Private: password managers, banking, InPrivate / Incognito windows, plus your own words (Settings > Awareness). For
those the title is not even read, and the app is stored as "private".

**Two windows side by side** (an ultrawide used as two screens): she also notes the biggest OTHER visible window
(at least a fifth of the screen), e.g. "coding, with YouTube on the side". A video on the side means you are not in
deep flow, so she may speak at a breakpoint there too. Fullscreen apps have no side window.

## When she speaks

From the timeline she sees focus blocks (25+ minutes of one kind of work with steady input), breaks and switches,
and how you are doing right now: flow, steady, pausing, winding down, away, gaming. She speaks only at a breakpoint:

- **breather**: a long focus block (45+ min) just ended: you stepped away a few minutes or switched to something lighter;
- **bridge**: you finished a long block on one project and started on another (she can connect it to your chat);
- **stretch**: a very long block (110+ min) with a short pause in it right now.

Never while you are in flow, gaming or away. The model writes the words (with your last chat messages, so she can
bridge to what you planned); if nothing natural comes up she stays quiet. Ignored or dismissed notices make that kind
wait longer next time; answered ones come sooner. Quiet hours, the pause, the hourly / daily caps and "mute notice"
(ask her, or the toast's "Stop these") all apply. Numbers: `.core\proactive.yaml` under `notice:`.

## Seeing the screen (V6 H)

- **When you ask** ("what's on my screen?", "can you see this error?"): the `look_at_screen` tool grabs the whole
  screen (every monitor, shrunk to 1600 px wide), the loaded model describes it, and the picture is deleted at once.
  No app is excluded and no approval is asked (your choice).
- **Watch mode** (Settings > Awareness > Her eyes on your screen > Watch; a dot on the eye shows it is on): about
  once a minute she grabs the screen and compares a tiny fingerprint with the last one; only when it really changed
  (not a blinking cursor), the model is loaded and idle, and no fullscreen game runs, the model writes ONE line
  ("Coding api.py in VS Code with a TikTok on the right"). That line is kept (3 days, like the timeline) and her
  notices can use it; the picture is deleted. Each look is a short model call: your next message may re-read for a
  second or so.

## Lazy and Proactive

Settings > Awareness > How she behaves:

- **Lazy** (default): the chat model unloads after the idle time (as before). She still notices (that needs no
  model), but she only speaks while the model happens to be loaded. A moment stays fresh for 15 minutes.
- **Proactive**: the active model never idles out, and comes back by itself when it is asleep (never while a
  full-screen app or game runs), so she can speak first whenever it fits. It keeps the model in GPU memory.

Game mode (12B -> 4B when a game fills the GPU) wins in both.

## Controls

- The **Noticing** chip in the header: hover = what she sees now; click = pause for an hour / resume.
- Settings > Awareness: mode, noticing on/off, titles on/off, private words, pause, "Forget what you noticed".
- `LUCY_AWARENESS=0` (environment) switches the sampler off completely (the test suite does that).
