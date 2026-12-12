# Touch controls

On a phone, a tablet or a touchscreen PC, the game draws a PlayStation 2 pad on the screen. The shapes are drawn
by the runtime itself (no image files): a DualShock 2's D-pad, the four face buttons in their colours, two analog
sticks, L1/L2/R1/R2, Select and Start, plus an options button.

Code: `PS2Recomp/ps2xRuntime/src/lib/host/host_sdl3_touch.{h,cpp}` (layout, fingers, pad state; host library) and
`host_sdl3_touch_ui.cpp` (drawing, the layout editor and the settings rows; with the options overlay).

## When they show

**Options (F10) > Controls > Touch > Show touch controls:**

| Choice | Setting | Shown |
|---|---|---|
| Automatic (default) | `input.touch_overlay = auto` | once the screen is touched, while no controller is connected. A phone or tablet starts with them |
| Always | `on` | always, also with a controller (e.g. the Steam Deck's screen) |
| Never | `off` | never |

The controls play as the first pad, together with a controller connected there. While no finger is on them, the
keyboard plays as before. They hide while the options are open.

## Landscape and portrait

- **Landscape:** the pad sits over the picture, like holding a DualShock 2 with the screen between your hands.
- **Portrait:** the picture moves to the top of the screen and the pad fills the room below it.

Each orientation keeps its own layout. Controls stay inside the screen's safe area (notches, rounded corners).

## Moving controls, and the extra buttons

**Controls > Touch > Edit layout...** closes the options and shows every control. Hidden ones are dimmed.

- Drag a control to move it.
- Tap one to select it, then use the toolbar: **Size** (or − / +), **Shown**, **Reset this one**.
- **Reset all** restores this orientation's layout. **Done** (or Escape) saves.
- Turn the device to edit the other orientation's layout.

These are hidden at first. Show them in the editor:

| Button | Does |
|---|---|
| Save state | F5: saves to the current slot |
| Load state | F7: loads the current slot |
| Fast-forward | the ` key: held or toggled, as **Game > Fast-forward key** says |
| State slot | shows the slot save and load use (1-9); a tap picks the next one (F6) |
| L3, R3 | press the left / right stick |

The ☰ button opens the options (F10). A phone's Back button does the same.

**Options > Game > Save states** also has the slot, **Save** and **Load** (Load is greyed out for an empty slot).
Each save or load shows its result at the top of the screen for three seconds, since a phone has no window title.

## Movies and story scenes

With **Hide during movies and story scenes** on (default), the controls step aside while a movie plays. Touching the
screen brings them back for four seconds; that first touch presses nothing. In portrait the picture stays at the
top meanwhile, so it doesn't jump.

- Movies: the runtime notes every picture the movie decoder hands out (`sceMpegGetPicture` calls
  `ps2x::host::noteVideoFrame()`); a movie counts as playing until 0.6 s after the last one.
- Story scenes: a game override calls `ps2x::host::setStoryScene(bool)`. For this game,
  `overrides/slpm_65967_override.cpp` reads the game object's mode once per vertical blank (framework 0x87c5c0
  +56, then +0xB0): 1 while a story scene plays, 2 in battle, 0 on the base menus. `PS2X_SCENE_LOG=1` logs each
  change. Talk inside a battle keeps mode 2, so the controls stay there.

Also under **Controls > Touch**: **Opacity** (10-100%), **Size** (50-150%, every control), **Vibrate on press**
(Android only), and **Restore default layout**.

## How it plays

- **D-pad:** eight ways. Sliding the finger between directions changes the direction without lifting.
- **Face buttons:** one finger presses the nearest button. Between two buttons it presses both.
- **Sticks:** they follow the finger from the stick's centre, and reach full tilt at three quarters of the ring.
  The finger may leave the ring and keep steering.
- **Several fingers** work at once (for example a stick and a button).

## Settings file

| Key | Values |
|---|---|
| `input.touch_overlay` | `auto`, `on`, `off` |
| `input.touch_opacity` | 10-100 (default 60) |
| `input.touch_scale` | 50-150 (default 100) |
| `input.touch_haptics` | 1 / 0 (default 1, Android) |
| `input.touch_hide_in_scenes` | 1 / 0 (default 1) |
| `touch_landscape.<id>`, `touch_portrait.<id>` | `x y size shown`: centre as fractions of the safe area, size as a fraction of the shorter side, 1/0. Only controls moved from the default are written |

Ids: `dpad face lstick rstick l1 l2 r1 r2 select start l3 r3 menu savestate loadstate fastforward stateslot`.

## Testing without a touchscreen

- With **Always**, the mouse works as one finger.
- `PS2X_TOUCH_SCRIPT="x,y@t0-t1;..."` holds a finger at `(x, y)`, as fractions of the window, from `t0` to `t1`
  seconds after the window opened. Entries may overlap, for several fingers.
- `m:x,y>x2,y2@t0-t1` is a mouse drag instead. It is sent as SDL events, so the options and the editor see it.
- `PS2X_TOUCH_EDIT=1` starts in the layout editor.

With `SDL_VIDEO_DRIVER=offscreen` and `PS2X_HOST_CAPTURE_DIR`, this runs without a display.

Checked on 2026-12-11, off-screen at 1920x1080 and 1080x2160 on the base menu:
- Scripted fingers held Cross, the D-pad, R1 and a stick at the same time, and each was drawn pressed.
- D-pad up moved the game's menu cursor.
- The editor moved the D-pad and selected a hidden button.

Not yet tried on a real touchscreen, a phone, or with the Android vibrator.
