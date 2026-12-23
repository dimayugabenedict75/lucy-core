# Devices: microphone, speaker, camera (plan V8 phase H)

**Where:** Settings > General > Devices (a section you open; Settings has 5 tabs since phase N).

- **Microphone.** Pick one; the voice button and the Test microphone button use it (the level meter shows the signal). If the chosen
  one is unplugged, Lucy uses the default and says so; the choice is kept for when it comes back.
- **Speaker.** Pick where Lucy's voice and the test sound play. Only browsers that can do this (Chrome, Edge on a PC) show it; the
  phone browsers and Firefox do not, and the row is hidden there.
- **Camera.** Off until you press **Turn camera on**; a red frame and a red "Camera on" sign show while it is on, and it turns
  itself off when you close the section or Settings, leave the page, lock the phone or unplug it.
- **Show her.** With the camera on, type a question (optional) and press **Show her**: ONE picture, scaled to at most 960 px, goes to
  Lucy's vision model and her answer shows under the button. The picture is **never saved**: not as a file, not in the Library, not in a
  chat, not in the browser, not in the log (only "one frame answered"). It is a separate route (`POST /api/vision/glance`) because the
  normal attachment route saves every file. No model tool can use the camera.
- All choices live in **this browser only** (`lucy.devices`), because the phone and the PC have different devices and different ids.
- Device names stay blank until the browser has allowed the microphone or camera once; the section says so and fills them in after the
  first Test microphone or Turn camera on.
- The phone needs Lucy's https address for the microphone and camera (Settings > General > Phone link).

If "Show her" says the model could not read the picture, the model was probably started without its image part (mmproj); the 4B and 12B
entries in `llm_manager.py` list one each. Tell Claude what the message says.
