# Isaac Sim Extensions

A collection of custom extensions for NVIDIA Isaac Sim.

## Install

Add this repository folder to the Kit extension search paths:

```text
<path-to-isaacsim_extensions>
```

Alternatively, append this argument to the Isaac Sim launch command:

```text
--ext-folder "<path-to-isaacsim_extensions>"
```

Open **Window > Extensions** and enable the extensions you want to use:

- `cml_dominoes`
- `cml_sparking`
- `cml_minimap`
- `cml_conveyor_sketcher`

## Dominoes Image Generator

Convert an image into a colorful domino block display in Isaac Sim.

![Dominoes Image Generator demo](cml_dominoes/cml_dominoes.gif)

Demo image used with permission from Edmar Mendizabal (NVIDIA).

### Features

- Generates one colored domino per image pixel. Supports PNG, JPG, JPEG, BMP, TIF, TIFF, and WEBP images.
- Supports up to 300,000 dominoes on a 12 GB GPU. Large images are resized to the maximum domino count. The practical maximum depends on your GPU memory (about 13 KB of VRAM per domino).
- Builds the field as one PointInstancer, so spawning 100,000 dominoes takes about 2 seconds.
- Adds collision and rigid-body physics. The starter domino is heavier, so the first push is reliable.
- Try anti-moire (off by default): each domino gets a random yaw from 40° to 50° and a random ±5 mm position offset, from a fixed seed. An offset that would overlap a neighbour is redrawn. Generate is slower with this option on.
- Follow fallen dominoes camera, on by default. Start and End orientations (rx, ry, rz) ease over 10 seconds while the camera orbits the focus point.
- Shows a top view after Generate and a simulation time display.
- Pauses automatically two seconds after the last domino stops moving.
- Records video to H.264 MP4 at 640x360, 1280x720, or 1920x1080, at 24, 30, or 60 fps, with a maximum length.
- Disables generation while the simulation is playing.
- Headless mode: `headless.py` generates, plays, and records without opening the Isaac Sim window.

### Use

1. Open **Tools > CML > Dominoes**.
2. Set the maximum block count.
3. Select an image.
4. Click **Generate** while the simulation is stopped.

A USD stage must be open before generating.

### Headless mode

Generate, play, and record without opening the Isaac Sim window:

```text
<isaac-sim>\python.bat <path-to-isaacsim_extensions>\cml_dominoes\headless.py --image my_image.png --count 100000 --record --output my_video.mp4
```

| Option | Default | Description |
|---|---|---|
| `--image PATH` | required | Image file. One domino is made per pixel, after resizing to `--count`. |
| `--count N` | 10000 | Maximum domino count. |
| `--no-follow` | off | Leave the viewport camera alone during play. Follow is on by default. |
| `--anti-moire` | off | Use the anti-moire layout (random yaw 40–50° and ±5 mm offset per domino). Generate is slower. |
| `--start-orientation RX RY RZ` | 60.1 -10.1 -90.1 | Camera orientation at the start of play, in degrees. |
| `--end-orientation RX RY RZ` | 30.1 10.1 0.1 | Camera orientation at the end of the transition, in degrees. |
| `--play-seconds S` | 120 | Pause play after this many simulation seconds. |
| `--record` | off | Record the play to an MP4 file. |
| `--record-seconds S` | 30 | Maximum video length in seconds. |
| `--resolution WxH` | 1280x720 | One of 640x360, 1280x720, or 1920x1080. |
| `--fps N` | 30 | One of 24, 30, or 60. |
| `--output PATH` | extension Videos folder | Where to move the recorded MP4. A relative path is relative to the folder you run the command from. If PATH is an existing folder, the video is saved inside it with its own file name. |

`headless.py --help` prints the same list.

## Sparking

Add welding sparks and an arc light to any Xform, controlled from the Property panel.

![Sparking demo](cml_sparking/cml_sparking.gif)

### Features

- Adds a **Sparking** Xform from **Stage > Create**. Names stay unique across the stage: `Sparking`, `Sparking_01`, and so on.
- Sparks spray along the Sparking's local up axis (+Y on Y-up stages, +Z on Z-up stages), with gravity pointing toward world down.
- Places an arc light and a small marker sphere at the Sparking's origin.
- Sparks and light are active only while the timeline is playing and `sparking:welding` is enabled.
- Spark rate, speed, cone angle, distance, lifetime, trail, colors, light, and gravity scale are editable per Sparking.
- Clicking a spark trail, the arc light, or the marker selects the parent Sparking.

### Use

1. Open a USD stage. Optionally select the prim to place the Sparking under, then right-click in the Stage and choose **Create > Sparking**.
2. Move and rotate the Sparking to the nozzle position.
3. In the Property panel, enable `sparking:welding` and adjust the other `sparking:*` attributes.
4. Press **Play**.

Each Sparking runs its own emitter with no global spark limit, so cost grows with the number of welding Sparkings and their `sparksPerSecond`.

## Minimap

Show a semi-transparent top-down map of the visible USD geometry, with fixed-XY and follow-camera modes.

![Minimap demo](cml_minimap/cml_minimap.gif)

### Features

- Represents visible geometry as small yellow rectangles and selected geometry in green.
- Marks the active viewport camera's COI in red.
- Defaults to fixed XY with world +Y at the top; Follow Camera rotates the map so the horizontal camera-forward direction points up.
- Updates the map when stage geometry changes.
- Click or drag on the map to pan the camera and COI across the XY plane while preserving camera height and orientation.
- Can be resized and stays anchored to the viewport's bottom-right corner.

### Use

1. Open a USD stage and open **Tools > CML > Minimap**.
2. Click or drag on the map to move the viewport camera.

## Conveyor Sketcher

Draw conveyor routes in the viewport and generate conveyors from Conveyor Track Builder assets.

![Conveyor Sketcher demo](cml_conveyor_sketcher/cml_conveyor_sketcher.gif)

### Features

- Previews a route as you place points on the ground plane.
- Generates straight conveyor sections and 90- or 180-degree curves.
- Splits long straight runs into full-length and partial conveyor sections.
- Sets velocity on generated conveyors or selected conveyor graphs.

### Use

1. Open a USD stage and open **Tools > CML > Conveyor Sketcher**.
2. Set the conveyor velocity.
3. Click **Start Drawing**, then click the ground plane to place route points.
4. Click **Finish Drawing**, then click **Generate**.

Each drawing creates a new group in the Stage. Curve generation requires a Z-up stage.

[LinkedIn](https://www.linkedin.com/in/idkfa/)
