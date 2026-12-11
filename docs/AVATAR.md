# Lucy Avatar

Click **Video** (next to Voice) and Lucy appears in a window inside the page: the Live2D model, idle, blinking,
breathing, eyes following your cursor, and her mouth moving with her voice. Opening it switches voice mode on;
closing it (X, Esc, or a click outside) switches the avatar and voice mode off. It works on the PC, in the desktop
app and on the phone (her voice then plays on the phone too, so the lips match what you hear).

Under the hood: `lucy_avatar/` is the Live2D Bridge (Rust, Cubism 5) built into Lucy Core. Lucy starts it without a
window on port 47825 and shows its renderer page through her own address (`/avatar/`), behind your sign-in.
Your standalone desktop widget is separate and keeps working (give it port 47830; see docs/PORTS.md).

## One-time setup (PowerShell, in the Lucy_Core folder)

1. The WebSocket package (the avatar page talks to the bridge through Lucy):
   `.\.venv\Scripts\python.exe -m pip install websockets`
2. The model (copied once; it stays on your PC, never in git or a zip):
   `.\lucy.ps1 avatar model "C:\path\to\2wintails_Customisable_ver_1.3\2wintails_Customisable_ver_1.3"`
   (the folder that holds `2wintails_Customisable_ver_1.3.model3.json`)
3. Build it (needs Node.js 18+ and Rust with the MSVC toolchain, the same as the standalone bridge):
   `.\lucy.ps1 avatar build`
   This fetches Live2D's Cubism 5 Core and Framework (running it means you accept Live2D's licences) and runs
   `cargo build --release`. Run it again whenever an update changes `lucy_avatar\`.
4. Check: `.\lucy.ps1 avatar status` (or `.\lucy.ps1 doctor`, line "Lucy Avatar"). Restart Lucy, click Video.

## Settings and files

| File | What |
|---|---|
| `runtime\avatar\bridge.toml` | idle behaviour, lip-sync and resting-face settings (Lucy keeps the port / embedded / model lines) |
| `runtime\avatar\bridge.log` | the avatar's log: first place to look when she does not show |
| `runtime\avatar\state.json` | remembered toggles and saved parameters (delete it to reset) |
| `lucy_avatar\models\` | the model folder (another model: copy it in; set LUCY_AVATAR_MODEL to pick one) |
| `lucy_avatar\models\<model>\.tex2048\` | lighter copies of her big textures for phones (made by Lucy; safe to delete) |

The lip sync reads the voice that is playing in the page: `LIP.gain` / `LIP.gate` in `ui/chat.js` (7.0 / 0.01, the
bridge's defaults) decide how far her mouth opens.

## Her look from the first frame (V6)

Video used to show the base model and then change it part by part into her default look. Now the page fetches the
default look of the loaded chat model (`GET /api/avatar/look-preload`) while the avatar starts, opens the renderer
with `?look=1` and hands the look over (`lucyAvatar.preload(look)`). The renderer waits for it (at most 3 s) and puts
it on in the same moment the model appears, so the first frame already wears it; Lucy then only stores the values
in the bridge (`wear-default` with `{"quiet": true}`: no clear, no fade). A renderer from before `.\lucy.ps1 avatar
build` does not know `preload`: then the look goes on the old way.

**Timing** (`.\lucy.ps1 avatar timeline`): every opening of Video records when each step happened (click, avatar
process up, renderer running, connected, model parsed, look on, first frame, ready) in
`runtime\logs\avatar_timeline.jsonl`; the browser console prints a one-line summary too.

## Phones: lighter textures (V6)

Live2D models often ship 4096 or 8192 px textures; a phone has to download and unpack all of them. Lucy makes
2048 px copies of the big ones in a hidden `.tex2048` folder inside the model folder (the model's own files are never
changed) and the avatar page uses them on phone-sized screens. They are made in the background when the avatar
starts and redone only when a texture changes; by hand: `.\lucy.ps1 avatar textures`. Until they exist the phone
uses the full textures. The browser console line "phone textures: N of M lighter" shows what was used.

## Troubleshooting

- "lucy_avatar is not built" / "the Live2D Cubism files are missing": step 3.
- "no model": step 2.
- She shows but the status stays on "Loading her model...": `runtime\avatar\bridge.log`, and F12 in the page.
- Black or empty frame on the phone: the 4096 textures are heavy for some phones; a 2048 texture set helps.
- No mouth movement: voice must play in the page (it does automatically while the avatar is open); check that
  the voice server runs (Voice switch on).

## Talking to her: the mini chat

The Avatar window has a small chat on her right (below her on a phone). It is temporary: its session
(`avatar-tmp-...`) is never listed in the sidebar, gets no title, and is deleted when you close the window (and at
Lucy's start, if a browser was closed with it open). Her replies speak, move her lips and change her face. Things she
saves on purpose (memories, files) stay, like in any chat. A microphone here is planned together with a "live" mode.

## Her face while she talks (phase 2)

While the avatar is open Lucy is told she can be seen, and she shows feelings with short tags in her replies:
`[emotion:happy]`, `[gesture:nod]` (emotions: neutral happy joy laugh sad cry angry surprised shy love dizzy playful
pout smug thinking; gestures: nod shake tilt bounce jump think lookaway wave). The tags are never shown and never
spoken; each one fires when the words after it are actually heard. Lucy 4B is told to be livelier (most replies
can carry one), Lucy 12B to use them when the moment has a feeling in it; the 12B's emotions are a little softer.

For what tags cannot do she has the `avatar_act` tool (only while the avatar is open): an expression that stays on
(Crying, Blush, Heart Eyes, Gaming Toggle, Waving Toggle ...), an emotion held longer, looking somewhere, back to
normal. You can switch it to Ask / Off like any tool (Settings > Safety > Tools).

On her own: a thinking face while she works, she looks at you while you talk into the mic, and she reacts when you
click her head or body. At the bottom of the window: eyes follow the mouse, looks around, idle motion.

The renderer page changed (click hook): after this update run `.\lucy.ps1 avatar build` once more.


## Her look: the customiser (V5 phase C)

The avatar window has three parts: **Customize** (left), **her** (middle), **Chat** (right). Both side panels fold to a
thin rail with the chevron button, like the main window's sidebar, and remember how you left them (desktop: Chat open,
Customize closed at first). On a phone both start closed; an open one slides over her, and tapping beside it closes it.

- **Moving the view:** drag to move her, scroll (or pinch on a phone) to zoom toward the mouse / fingers, double-click to
  reset (also Customize > Avatar > Reset view). Needs the rebuilt lucy_avatar (`.\lucy.ps1 avatar build`).
- **Tabs:** Hair, Face & eyes, Clothing, Body & extras (the model's appearance settings, ~360 on 2wintails), then
  **Looks** (saved looks, import, which look each model starts in) and **Avatar** (eyes follow the mouse, looks around,
  idle motion, the model picker when there are two or more models, reset view).
- **Item cards (MMO-style):** every setting that swaps one drawn item for another (Shirt, Collar, Shoes, Stockings,
  Skirt, Horns, Wings, hair styles, glasses ...) is a row of picture cards, ONE card per different look, "None" first;
  click one to wear it. "Make item pictures" scans every appearance setting once (20-60 s): the avatar renderer reads
  the artist's real variant points from the model, puts each on her for a moment, keeps only the ones that look
  different and takes a cropped picture. Settings that only bend, resize or move something stay sliders; "Hide ..."
  settings stay switches (under "Adjust"). Pictures and colour targets live in `runtime\avatar\wardrobe\<model>\`;
  the model folder is never changed. (Round 3 made a card for every whole number: repeats and blends; its pictures
  count as out of date and the banner offers to make them again.)
- **What counts as the item (round 5):** a model also hides bits of other clothes when an item goes on (a hoodie hides
  the shirt sleeves, boots hide the stocking feet). Those covered bits are not the item: the scan takes the item's own
  folder in the model (from the pieces only that item shows) and leaves changing pieces outside it out. So "None"
  appears where the model has a bare state, cards that only differed by covered bits are one card, and a colour only
  touches the item. Items are scanned on the model's own default outfit (her current one may hide them, e.g. the
  cardigan under a hoodie), and on her outfit if that shows nothing. If a row has no "None", the model has no bare
  variant for it (shoes, for example, may always be on).
- **One row for letter sets:** "Horns - Demon A / B / C" and "Head Wing A ... E" are one row each (None + A, B, C ...),
  with one colour, and the per-letter sliders ("Horn Size (Demon B)", "Horn Size (Demon C)") are one slider.
- **Colours per item:** each item row has its colour icon (top right of the row). It colours exactly the drawing pieces
  that change when you flip through that row's variants (found by the renderer, so shirts, collars, ties, shoes, horns
  and wings are all covered, also pieces with number names; bare skin is left out). It is a multiply colour: white and
  light items take any colour, dark ones only darken. Hair, skin, eyes (pupil, iris, iris ring, lower iris, iris rim),
  lipstick, eyeshadow and the idol skirt keep their real colour controls (a round button with Hue / Saturation /
  Brightness).
- **Adjust:** sizes, positions, lengths and on / off switches of a group are folded under "Adjust (n)".
- **Editing:** every change shows at once; Undo, Reset (per group), Reset all, Surprise me (shapes only, not colours).
  The bottom line says what she wears and whether there are unsaved changes; **Save as...** names it and she wears it.
  Closing Customize with unsaved changes puts her back into the look she wears.
- **Looks tab:** each saved look has Wear and a ⋯ menu (Rename, Duplicate, Export, Delete); Import a look...;
  "Each model starts in" picks the look Lucy 4B / Lucy 12B wear. When the avatar opens she puts on the loaded model's
  look as soon as the model is on screen, and changes when you switch models.
- **Outfit changes in chat:** "put on your gaming look" works with a saved look (only when you ask).
- **Honest limit:** parameters and colours only pick, move, resize and recolour what her artist drew. A new outfit or
  face needs the model's source files in Live2D Cubism Editor, or another model in `lucy_avatar\models\`.
- **She speaks first:** a reminder or check-in while the avatar is open makes her wave (or perk up).
- **Stickers:** none while the avatar is open (her face shows the feeling); a sticker she types out anyway
  ("[sticker:happy]") becomes that face instead of text. Her mini-chat replies render markdown.
- Not done yet: a smaller (2048) texture set for phones (the bridge serves one model to every screen).
