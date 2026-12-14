"""Run Dominoes without the Isaac Sim window: generate, play, and optionally record an MP4.

Run it with the Isaac Sim Python launcher, for example:

    <isaac-sim>\\python.bat <path-to-isaacsim_extensions>\\cml_dominoes\\headless.py --image my_image.png --count 100000 --record --output my_video.mp4

The Dominoes window is built but never shown. Rendering still runs, so recording works.
"""

import argparse
import json
import os
import shutil
import time

from isaacsim import SimulationApp

WALL_TIMEOUT_SECONDS = 3600.0


def parse_args():
	parser = argparse.ArgumentParser(description="Generate, play and optionally record Dominoes without the Isaac Sim window.")
	parser.add_argument("--image", required=True, help="Image file. One domino is made per pixel, after resizing to --count.")
	parser.add_argument("--count", type=int, default=10000, help="Maximum domino count.")
	parser.add_argument("--no-follow", action="store_true", help="Leave the viewport camera alone during play.")
	parser.add_argument("--anti-moire", action="store_true", help="Use the anti-moire layout (random yaw and offset per domino). Generate is slower.")
	parser.add_argument("--start-orientation", type=float, nargs=3, metavar=("RX", "RY", "RZ"), help="Camera orientation at the start of play, in degrees.")
	parser.add_argument("--end-orientation", type=float, nargs=3, metavar=("RX", "RY", "RZ"), help="Camera orientation at the end of the transition, in degrees.")
	parser.add_argument("--play-seconds", type=float, default=120.0, help="Pause play after this many simulation seconds.")
	parser.add_argument("--record", action="store_true", help="Record the play to an MP4 file.")
	parser.add_argument("--record-seconds", type=int, default=30, help="Maximum video length in seconds.")
	parser.add_argument("--resolution", default="1280x720", help="Video resolution: 640x360, 1280x720 or 1920x1080.")
	parser.add_argument("--fps", type=int, default=30, help="Video frame rate: 24, 30 or 60.")
	parser.add_argument("--output", help="Move the recorded MP4 to this path. Default: the extension's Videos folder.")
	return parser.parse_args()


def run(app, args):
	import omni.timeline
	import omni.usd
	from pxr import UsdGeom, UsdLux

	import cml_dominoes

	resolutions = cml_dominoes.Extension._RECORD_RESOLUTIONS
	fps_options = cml_dominoes.Extension._RECORD_FPS_OPTIONS
	resolution = tuple(int(value) for value in args.resolution.lower().split("x"))
	if resolution not in resolutions:
		raise SystemExit(f"--resolution must be one of: {', '.join(f'{w}x{h}' for w, h in resolutions)}")
	if args.fps not in fps_options:
		raise SystemExit(f"--fps must be one of: {', '.join(str(fps) for fps in fps_options)}")

	for _ in range(5):
		app.update()
	stage = omni.usd.get_context().get_stage()
	UsdGeom.SetStageMetersPerUnit(stage, 1.0)
	UsdGeom.Xform.Define(stage, "/World")
	UsdLux.DomeLight.Define(stage, "/World/HeadlessDome").CreateIntensityAttr(1000.0)

	extension = None
	try:
		extension = cml_dominoes.Extension()
		extension.on_startup("cml_dominoes.headless")
		extension._show_main_window()
		extension._main_window.visible = False

		extension._selected_image_path = os.path.abspath(args.image)
		extension._max_block_count_model.set_value(args.count)
		extension._follow_model.set_value(not args.no_follow)
		extension._anti_moire_model.set_value(args.anti_moire)
		extension._record_model.set_value(args.record)
		extension._record_seconds_model.set_value(args.record_seconds)
		extension._record_resolution_combo.model.get_item_value_model().set_value(resolutions.index(resolution))
		extension._record_fps_combo.model.get_item_value_model().set_value(fps_options.index(args.fps))
		for models, values in ((extension._start_angle_models, args.start_orientation), (extension._end_angle_models, args.end_orientation)):
			if values:
				for model, value in zip(models, values):
					model.set_value(value)

		extension._start_generation()
		while extension._generation_task is not None and not extension._generation_task.done():
			app.update()
		if extension._generation_task is not None:
			extension._generation_task.result()
		if not extension._generated_root_path:
			raise RuntimeError("Generation did not finish.")
		instancer = UsdGeom.PointInstancer(stage.GetPrimAtPath(f"{extension._generated_root_path}/Dominoes"))
		dominoes = len(instancer.GetPositionsAttr().Get())

		timeline = omni.timeline.get_timeline_interface()
		timeline.play()
		deadline = time.monotonic() + WALL_TIMEOUT_SECONDS
		started = False
		while time.monotonic() < deadline:
			app.update()
			playing = timeline.is_playing()
			started = started or playing
			recording = extension._recording_task
			busy = recording is not None and not recording.done()
			if playing and timeline.get_current_time() >= args.play_seconds:
				timeline.pause()
				extension._recording_active = False
				playing = False
			if started and not playing and not busy:
				break
		else:
			timeline.pause()
			extension._recording_active = False
			raise RuntimeError("Timed out waiting for play to finish.")

		sim_seconds = round(timeline.get_current_time(), 2)
		timeline.stop()
		for _ in range(5):
			app.update()

		result = {"dominoes": dominoes, "sim_seconds": sim_seconds, "video": None, "frames": None}
		if args.record:
			if extension._last_recording is None:
				raise RuntimeError("Recording did not produce a file.")
			video_path, frames, _ = extension._last_recording
			if args.output:
				output = os.path.abspath(args.output)
				if os.path.isdir(output):
					output = os.path.join(output, os.path.basename(video_path))
				os.makedirs(os.path.dirname(output), exist_ok=True)
				shutil.move(video_path, output)
				video_path = output
			result["video"] = video_path
			result["frames"] = frames
		return result
	finally:
		if extension is not None:
			extension.on_shutdown()


def main():
	args = parse_args()
	if not os.path.isfile(args.image):
		raise SystemExit(f"Image not found: {args.image}")
	app = SimulationApp({"headless": True})
	try:
		result = run(app, args)
		print("HEADLESS_RESULT " + json.dumps(result), flush=True)
	finally:
		app.close()


if __name__ == "__main__":
	main()
