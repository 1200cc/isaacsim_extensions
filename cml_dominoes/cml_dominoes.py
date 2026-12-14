import asyncio
import io
import math
import os
import random

import omni.ext
import omni.ui as ui
from omni.kit.menu.utils import MenuItemDescription, add_menu_items, remove_menu_items
from omni.kit.window.filepicker import FilePickerDialog


class Extension(omni.ext.IExt):
	_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp")
	_DEFAULT_MAX_BLOCK_COUNT = 10000
	_BLOCK_LENGTH_M = 0.05
	_BLOCK_WIDTH_M = 0.01
	_BLOCK_HEIGHT_M = 0.10
	_CENTER_SPACING_M = 0.05
	# Ground extends past the outer dominoes on each side, so dominoes that fall outward stay on it.
	_GROUND_MARGIN_M = 0.05
	_YAW_DEGREES = 45.0
	# Anti-moire option: each non-starter domino gets a random yaw in this range and a random xy offset within ±_ANTI_MOIRE_JITTER_M.
	# An offset that would overlap a placed neighbour is redrawn, which makes generate slower. The fixed seed keeps the layout repeatable.
	_ANTI_MOIRE_YAW_RANGE_DEGREES = (40.0, 50.0)
	_ANTI_MOIRE_JITTER_M = 0.005
	_ANTI_MOIRE_SEED = 1
	_ANTI_MOIRE_ATTEMPTS = 16
	_INITIAL_TILT_DEGREES = 8.0
	# The starter has its own prototype with a higher density. Mass is per prototype in a PointInstancer, so one instance cannot be heavier than the rest.
	_STARTER_DENSITY_MULTIPLIER = 10.0
	# Instances are built in Python chunks; the UI and Kit get a frame after each chunk.
	_CHUNK_BLOCK_COUNT = 4096
	_BASE_GRAY_SRGB = 128
	_TOP_VIEW_AFTER_GENERATE = True
	# Selection outlines the selected prims in the viewport; clearing it when play starts keeps the outline pass off the dominoes.
	_CLEAR_SELECTION_ON_PLAY = True
	# Camera orientation as (rx, ry, rz) in degrees. rx is the elevation from straight down; ry and rz orbit the camera around the focus point.
	# During play the orientation eases from the start values to the end values over the transition time.
	# These defaults apply when the window is not built.
	_START_ORIENTATION_DEGREES = (60.1, -10.1, -90.1)
	_END_ORIENTATION_DEGREES = (30.1, 10.1, 0.1)
	_ORIENTATION_TRANSITION_SECONDS = 10.0
	_TOP_VIEW_CAMERA_PATH = "/World/DominoesTopViewCamera"
	# Default 50 mm lens on a 16:9 viewport: half width and half height of the visible area per unit of distance.
	_VIEW_HORIZONTAL_TAN = 0.2095
	_VIEW_VERTICAL_TAN = 0.118
	# Follow mode is driven by the "Follow fallen dominoes" checkbox. During play the viewport camera tracks the fallen dominoes; physics is unchanged.
	_FOLLOW_SAMPLE_STRIDE = 97
	_FOLLOW_UPDATE_INTERVAL = 6
	_FOLLOW_SMOOTHING = 0.1
	_FOLLOW_MARGIN_M = 0.5
	_FOLLOW_MIN_DISTANCE_M = 1.0
	_FOLLOW_DISTANCE_PER_HALF_EXTENT = 5.0
	_FALL_THRESHOLD_COS = math.cos(math.radians(45.0))
	# The UI shows simulation time; updating every few frames keeps the label cheap.
	_SIM_TIME_UPDATE_INTERVAL = 6
	# Recording keeps JPEG frames in memory at sim-time intervals, thins them when there are too many, then encodes the chosen frames to MP4 with the built-in video encoder.
	# Max video seconds is an upper limit: the video is shorter when the dominoes settle sooner.
	_RECORD_RESOLUTIONS = ((640, 360), (1280, 720), (1920, 1080))
	_RECORD_DEFAULT_RESOLUTION_INDEX = 1
	_RECORD_FPS_OPTIONS = (24, 30, 60)
	_RECORD_DEFAULT_FPS_INDEX = 1
	_RECORD_DEFAULT_MAX_SECONDS = 30
	_RECORD_MAX_SIM_SECONDS = 600.0
	# Recording ends this many sim seconds after the dominoes stop moving.
	_RECORD_SETTLE_SECONDS = 2.0
	# A domino counts as moving when it shifts more than this, or turns more than the turn threshold, between two checks.
	_RECORD_MOVE_THRESHOLD_M = 0.001
	_RECORD_TURN_THRESHOLD_DEG = 0.5
	_RECORD_CHECK_SIM_SECONDS = 0.5
	_RECORD_JPEG_QUALITY = 95
	_RECORD_FOLDER_NAME = "cml_dominoes"

	def on_startup(self, ext_id):
		import omni.timeline

		self._menu_items = [
			MenuItemDescription(name="CML", sub_menu=[
				MenuItemDescription(name="Dominoes", onclick_fn=self._show_main_window),
			]),
		]
		self._main_window = None
		self._file_picker = None
		self._selected_image_label = None
		self._image_preview = None
		self._generate_button = None
		self._progress_bar = None
		self._max_block_count_model = None
		self._generation_task = None
		self._timeline = omni.timeline.get_timeline_interface()
		self._timeline_event_types = (
			int(omni.timeline.TimelineEventType.PLAY),
			int(omni.timeline.TimelineEventType.PAUSE),
			int(omni.timeline.TimelineEventType.STOP),
		)
		self._timeline_subscription = self._timeline.get_timeline_event_stream().create_subscription_to_pop(self._on_timeline_event, name="CML Dominoes timeline")
		import omni.kit.app

		self._sim_time_subscription = omni.kit.app.get_app().get_update_event_stream().create_subscription_to_pop(self._on_sim_time_update, name="CML Dominoes sim time")
		self._selected_image_path = None
		self._generated_root_path = None
		self._play_event_type = int(omni.timeline.TimelineEventType.PLAY)
		self._pause_event_type = int(omni.timeline.TimelineEventType.PAUSE)
		self._stop_event_type = int(omni.timeline.TimelineEventType.STOP)
		self._stop_event_types = (self._pause_event_type, self._stop_event_type)
		self._controls_locked = False
		self._select_image_button = None
		self._start_angle_models = []
		self._end_angle_models = []
		self._angle_fields = []
		self._top_view_camera_op = None
		self._max_block_count_field = None
		self._follow_checkbox = None
		self._anti_moire_model = None
		self._anti_moire_checkbox = None
		self._follow_subscription = None
		self._follow_camera_op = None
		self._follow_model = None
		self._follow_state = None
		self._previous_camera_path = None
		self._record_model = None
		self._record_checkbox = None
		self._recording_active = False
		self._recording_task = None
		self._last_recording = None
		self._record_seconds_model = None
		self._record_seconds_field = None
		self._record_resolution_combo = None
		self._record_fps_combo = None
		self._sim_time_label = None
		self._sim_time_frame = 0
		add_menu_items(self._menu_items, "Tools")

	def on_shutdown(self):
		self._recording_active = False
		if self._recording_task:
			self._recording_task.cancel()
			self._recording_task = None
		self._record_model = None
		self._record_checkbox = None
		self._record_seconds_model = None
		self._record_seconds_field = None
		self._record_resolution_combo = None
		self._record_fps_combo = None
		if self._generation_task:
			self._generation_task.cancel()
			self._generation_task = None
		self._stop_follow(restore_camera=True)
		self._sim_time_subscription = None
		self._sim_time_label = None
		self._timeline_subscription = None
		self._timeline = None
		if self._menu_items:
			remove_menu_items(self._menu_items, "Tools")
			self._menu_items.clear()
		self._menu_items = None
		if self._main_window:
			self._main_window.destroy()
		self._main_window = None
		self._image_preview = None
		self._selected_image_label = None
		self._generate_button = None
		self._progress_bar = None
		self._max_block_count_model = None
		self._follow_model = None
		self._select_image_button = None
		self._max_block_count_field = None
		self._follow_checkbox = None
		self._anti_moire_model = None
		self._anti_moire_checkbox = None
		self._start_angle_models = []
		self._end_angle_models = []
		self._angle_fields = []
		self._top_view_camera_op = None
		self._follow_camera_op = None
		if self._file_picker:
			self._file_picker.set_click_apply_handler(lambda filename, dirname: None)
			self._file_picker.set_item_filter_fn(lambda file_item: True)
			self._file_picker.destroy()
		self._file_picker = None
		self._selected_image_path = None

	def _show_main_window(self):
		if self._main_window is None:
			self._main_window = ui.Window("Dominoes", width=440, height=556)
			with self._main_window.frame:
				with ui.VStack(spacing=1):
					with ui.HStack(height=24, spacing=4):
						self._sim_time_label = ui.Label("Sim time: 0.00 s (not playing)", style={"font_size": 16})
					with ui.HStack(height=24, spacing=4):
						ui.Label("Maximum domino count", width=200, style={"font_size": 16})
						self._max_block_count_model = ui.SimpleIntModel(self._DEFAULT_MAX_BLOCK_COUNT)
						self._max_block_count_model.set_min(1)
						self._max_block_count_field = ui.IntField(self._max_block_count_model, width=120, style={"font_size": 16})
					with ui.HStack(height=24, spacing=4):
						ui.Label("Try anti-moire", width=200, style={"font_size": 16})
						self._anti_moire_model = ui.SimpleBoolModel(False)
						self._anti_moire_checkbox = ui.CheckBox(model=self._anti_moire_model, width=24)
					with ui.HStack(height=24, spacing=4):
						ui.Label("Follow fallen dominoes", width=200, style={"font_size": 16})
						self._follow_model = ui.SimpleBoolModel(True)
						self._follow_checkbox = ui.CheckBox(model=self._follow_model, width=24)
					with ui.HStack(height=24, spacing=4):
						ui.Label("Record video", width=200, style={"font_size": 16})
						self._record_model = ui.SimpleBoolModel(False)
						self._record_checkbox = ui.CheckBox(model=self._record_model, width=24)
					with ui.HStack(height=24, spacing=4):
						ui.Label("Max video seconds", width=200, style={"font_size": 16})
						self._record_seconds_model = ui.SimpleIntModel(self._RECORD_DEFAULT_MAX_SECONDS)
						self._record_seconds_model.set_min(1)
						self._record_seconds_field = ui.IntField(self._record_seconds_model, width=120, style={"font_size": 16})
					with ui.HStack(height=24, spacing=4):
						ui.Label("Video resolution", width=200, style={"font_size": 16})
						self._record_resolution_combo = ui.ComboBox(
							self._RECORD_DEFAULT_RESOLUTION_INDEX,
							*[f"{width} x {height}" for width, height in self._RECORD_RESOLUTIONS],
							width=160,
						)
					with ui.HStack(height=24, spacing=4):
						ui.Label("Video fps", width=200, style={"font_size": 16})
						self._record_fps_combo = ui.ComboBox(
							self._RECORD_DEFAULT_FPS_INDEX,
							*[str(fps) for fps in self._RECORD_FPS_OPTIONS],
							width=160,
						)
					with ui.HStack(height=24, spacing=4):
						ui.Label("Start rx / ry / rz (degrees)", width=200, style={"font_size": 16})
						self._start_angle_models = [ui.SimpleFloatModel(value) for value in self._START_ORIENTATION_DEGREES]
						start_fields = [ui.FloatField(model=model, width=60, style={"font_size": 16}) for model in self._start_angle_models]
					with ui.HStack(height=24, spacing=4):
						ui.Label("End rx / ry / rz (degrees)", width=200, style={"font_size": 16})
						self._end_angle_models = [ui.SimpleFloatModel(value) for value in self._END_ORIENTATION_DEGREES]
						end_fields = [ui.FloatField(model=model, width=60, style={"font_size": 16}) for model in self._end_angle_models]
					self._angle_fields = start_fields + end_fields
					self._select_image_button = ui.Button("Select Image", clicked_fn=self._open_image_picker, style={"font_size": 16})
					self._selected_image_label = ui.Label("No image selected", style={"font_size": 14})
					self._image_preview = ui.Image("", width=360, height=220, visible=False)
					self._generate_button = ui.Button("Generate", clicked_fn=self._start_generation, enabled=False, style={"font_size": 16})
					self._progress_bar = ui.ProgressBar(height=12, visible=False)
		self._main_window.visible = True
		self._update_generate_button()

	def _on_timeline_event(self, event):
		if event.type == self._play_event_type:
			self._controls_locked = True
			if self._CLEAR_SELECTION_ON_PLAY:
				self._clear_selection()
			self._start_play_camera()
			self._start_recording()
		elif event.type in self._stop_event_types:
			self._stop_follow()
		if event.type == self._stop_event_type:
			self._controls_locked = False
			self._recording_active = False
		if event.type in self._timeline_event_types:
			self._update_generate_button()

	def _on_sim_time_update(self, _event):
		self._sim_time_frame += 1
		if self._sim_time_frame % self._SIM_TIME_UPDATE_INTERVAL != 0 or self._sim_time_label is None:
			return
		state = "playing" if self._timeline.is_playing() else "not playing"
		self._sim_time_label.text = f"Sim time: {self._timeline.get_current_time():.2f} s ({state})"

	def _follow_enabled(self):
		return self._follow_model is not None and self._follow_model.get_value_as_bool()

	def _clear_selection(self):
		import omni.usd

		omni.usd.get_context().get_selection().clear_selected_prim_paths()

	def _start_play_camera(self):
		if not self._generated_root_path or self._follow_subscription is not None:
			return
		# With follow off the extension leaves the camera alone during play, so the user can orbit freely.
		if not self._follow_enabled():
			return
		import omni.kit.app
		import omni.usd
		from omni.kit.viewport.utility import get_active_viewport
		from pxr import Gf, UsdGeom

		stage = omni.usd.get_context().get_stage()
		camera_path = f"{self._generated_root_path}/FollowCamera"
		camera = UsdGeom.Camera.Define(stage, camera_path)
		camera.CreateClippingRangeAttr(Gf.Vec2f(0.01, 1000.0))
		UsdGeom.Imageable(camera.GetPrim()).MakeInvisible()
		xformable = UsdGeom.Xformable(camera.GetPrim())
		operations = xformable.GetOrderedXformOps()
		self._follow_camera_op = operations[0] if operations else xformable.AddTransformOp()
		viewport = get_active_viewport()
		self._previous_camera_path = str(viewport.camera_path)
		self._follow_state = self._current_view_state(viewport)
		self._follow_target = self._follow_state
		self._follow_frame = 0
		self._set_follow_pose()
		viewport.camera_path = camera_path
		self._follow_subscription = omni.kit.app.get_app().get_update_event_stream().create_subscription_to_pop(
			self._on_follow_update, name="CML Dominoes follow"
		)

	def _current_view_state(self, viewport):
		import omni.usd
		from pxr import Gf, Usd, UsdGeom

		stage = omni.usd.get_context().get_stage()
		camera_prim = stage.GetPrimAtPath(str(viewport.camera_path))
		if not camera_prim.IsValid():
			instancer = UsdGeom.PointInstancer(stage.GetPrimAtPath(f"{self._generated_root_path}/Dominoes"))
			starter = instancer.GetPositionsAttr().Get()[0]
			offset = self._view_direction(self._current_orientation()) * self._FOLLOW_MIN_DISTANCE_M
			return (float(starter[0]) + offset[0], float(starter[1]) + offset[1], offset[2], float(starter[0]), float(starter[1]), 0.0)
		matrix = UsdGeom.Xformable(camera_prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
		eye = matrix.ExtractTranslation()
		# A camera looks down its local -Z axis, which is the third row of its world matrix.
		forward = -Gf.Vec3d(matrix[2][0], matrix[2][1], matrix[2][2])
		distance = max(-eye[2] / forward[2], 1.0) if forward[2] < -1e-3 else 10.0
		look_at = eye + forward * distance
		return (eye[0], eye[1], eye[2], look_at[0], look_at[1], look_at[2])

	def _set_follow_pose(self):
		from pxr import Gf

		eye_x, eye_y, eye_z, look_x, look_y, look_z = self._follow_state
		self._follow_camera_op.Set(
			Gf.Matrix4d().SetLookAt(Gf.Vec3d(eye_x, eye_y, eye_z), Gf.Vec3d(look_x, look_y, look_z), self._look_up(self._current_orientation())).GetInverse()
		)

	def _stop_follow(self, restore_camera=False):
		if self._follow_subscription is None:
			return
		self._follow_subscription = None
		self._follow_state = None
		self._follow_target = None
		self._follow_frame = 0
		# Pause and stop keep the follow view where it is; only shutdown hands the viewport back to the previous camera.
		if restore_camera:
			from omni.kit.viewport.utility import get_active_viewport

			viewport = get_active_viewport()
			if viewport and self._previous_camera_path:
				viewport.camera_path = self._previous_camera_path
		self._previous_camera_path = None

	def _on_follow_update(self, _event):
		import omni.usd
		from pxr import UsdGeom

		orientation = self._current_orientation()
		self._follow_frame += 1
		if self._follow_frame % self._FOLLOW_UPDATE_INTERVAL == 0:
			stage = omni.usd.get_context().get_stage()
			instancer = UsdGeom.PointInstancer(stage.GetPrimAtPath(f"{self._generated_root_path}/Dominoes"))
			orientations = instancer.GetOrientationsAttr().Get()
			positions = instancer.GetPositionsAttr().Get()
			fallen_x = []
			fallen_y = []
			for index in range(0, len(orientations), self._FOLLOW_SAMPLE_STRIDE):
				imaginary = orientations[index].GetImaginary()
				up_z = 1.0 - 2.0 * (float(imaginary[0]) ** 2 + float(imaginary[1]) ** 2)
				if up_z < self._FALL_THRESHOLD_COS:
					fallen_x.append(float(positions[index][0]))
					fallen_y.append(float(positions[index][1]))
			if fallen_x:
				span = max(max(fallen_x) - min(fallen_x), max(fallen_y) - min(fallen_y))
				target_x = (max(fallen_x) + min(fallen_x)) / 2
				target_y = (max(fallen_y) + min(fallen_y)) / 2
				distance = max(self._FOLLOW_MIN_DISTANCE_M, self._FOLLOW_DISTANCE_PER_HALF_EXTENT * (span / 2 + self._FOLLOW_MARGIN_M))
				offset = self._view_direction(orientation) * distance
				self._follow_target = (target_x + offset[0], target_y + offset[1], offset[2], target_x, target_y, 0.0)
		self._follow_state = tuple(
			current + (goal - current) * self._FOLLOW_SMOOTHING for current, goal in zip(self._follow_state, self._follow_target)
		)
		self._set_follow_pose()

	def _update_generate_button(self):
		is_generating = self._generation_task and not self._generation_task.done()
		locked = self._controls_locked or bool(is_generating)
		if self._generate_button:
			self._generate_button.enabled = bool(self._selected_image_path) and not locked
		for control in (self._select_image_button, self._max_block_count_field, self._anti_moire_checkbox, self._follow_checkbox, self._record_checkbox, self._record_seconds_field, self._record_resolution_combo, self._record_fps_combo, *self._angle_fields):
			if control:
				control.enabled = not locked

	def _start_recording(self):
		if self._recording_active or not self._generated_root_path or self._record_model is None or not self._record_model.get_value_as_bool():
			return
		max_seconds = max(1, self._record_seconds_model.get_value_as_int()) if self._record_seconds_model else self._RECORD_DEFAULT_MAX_SECONDS
		width, height = self._RECORD_RESOLUTIONS[self._record_resolution_index()]
		fps = self._RECORD_FPS_OPTIONS[self._record_fps_index()]
		self._recording_active = True
		self._recording_task = asyncio.ensure_future(self._record_video(max_seconds, width, height, fps))

	def _record_resolution_index(self):
		if self._record_resolution_combo is None:
			return self._RECORD_DEFAULT_RESOLUTION_INDEX
		return self._record_resolution_combo.model.get_item_value_model().as_int

	def _record_fps_index(self):
		if self._record_fps_combo is None:
			return self._RECORD_DEFAULT_FPS_INDEX
		return self._record_fps_combo.model.get_item_value_model().as_int

	async def _record_video(self, max_seconds, width, height, fps):
		import carb
		import omni.kit.app
		from omni.kit.viewport.utility import get_active_viewport

		settings = carb.settings.get_settings()
		motion_blur_key = "/rtx/post/motionblur/enabled"
		previous_motion_blur = settings.get(motion_blur_key)
		settings.set(motion_blur_key, False)
		viewport = get_active_viewport()
		previous_resolution = tuple(viewport.resolution) if viewport is not None else None
		if viewport is not None:
			viewport.resolution = (width, height)
		target_frames = max_seconds * fps
		# Frames are taken every `interval` sim seconds. When memory holds twice the target, every other frame is dropped and the interval doubles.
		interval = 1.0 / fps
		samples = []
		previous_snapshot = None
		last_check_time = None
		last_motion_time = 0.0
		motion_seen = False
		app = omni.kit.app.get_app()
		try:
			while self._recording_active and viewport is not None:
				if not self._timeline.is_playing():
					await app.next_update_async()
					continue
				current = self._timeline.get_current_time()
				if current >= self._RECORD_MAX_SIM_SECONDS:
					self._timeline.pause()
					break
				if current >= len(samples) * interval:
					jpeg = await self._capture_jpeg(viewport)
					if jpeg is not None:
						samples.append((current, jpeg))
					if len(samples) > 2 * target_frames:
						samples = samples[::2]
						interval *= 2
				if last_check_time is None or current - last_check_time >= self._RECORD_CHECK_SIM_SECONDS:
					last_check_time = current
					snapshot = self._pose_snapshot()
					if previous_snapshot is not None and self._any_domino_moved(previous_snapshot, snapshot):
						last_motion_time = current
						motion_seen = True
					previous_snapshot = snapshot
				# Auto-stop only after the collapse has started, so a slow start cannot end the recording early.
				if motion_seen and current - last_motion_time >= self._RECORD_SETTLE_SECONDS:
					# Pause rather than stop: stop would reset the dominoes to the starting pose and lose the final frame.
					self._timeline.pause()
					break
				await app.next_update_async()
		finally:
			self._recording_active = False
			if previous_resolution is not None and viewport is not None:
				viewport.resolution = previous_resolution
			if previous_motion_blur is not None:
				settings.set(motion_blur_key, previous_motion_blur)
		if samples:
			await self._encode_samples(samples, target_frames, fps)

	async def _capture_jpeg(self, viewport):
		import ctypes

		from omni.kit.viewport.utility import capture_viewport_to_buffer

		captured = {}

		def on_capture(buffer, buffer_size, width, height, byte_format):
			# The buffer is a PyCapsule that is only valid during this callback, so copy the pixels now.
			get_pointer = ctypes.pythonapi.PyCapsule_GetPointer
			get_pointer.restype = ctypes.c_void_p
			get_pointer.argtypes = [ctypes.py_object, ctypes.c_char_p]
			rgba = ctypes.string_at(get_pointer(buffer, None), int(buffer_size))
			captured["jpeg"] = self._rgba_to_jpeg(rgba, int(width), int(height))

		# The timeline keeps running while the frame is taken; the frame is labelled with the sim time from when it was requested.
		await capture_viewport_to_buffer(viewport, on_capture).wait_for_result()
		return captured.get("jpeg")

	def _rgba_to_jpeg(self, rgba, width, height):
		from PIL import Image

		output = io.BytesIO()
		Image.frombytes("RGBA", (width, height), rgba).convert("RGB").save(output, format="JPEG", quality=self._RECORD_JPEG_QUALITY)
		return output.getvalue()

	def _pose_snapshot(self):
		import numpy as np
		import omni.usd
		from pxr import UsdGeom

		stage = omni.usd.get_context().get_stage()
		instancer = UsdGeom.PointInstancer(stage.GetPrimAtPath(f"{self._generated_root_path}/Dominoes"))
		positions = np.asarray(instancer.GetPositionsAttr().Get(), dtype=np.float64)
		orientations = instancer.GetOrientationsAttr().Get()
		# The buffer is ordered (x, y, z, w); moving w to the front gives (w, x, y, z). Orientations are half precision, so normalize before comparing.
		quats = np.asarray(orientations).astype(np.float64)[:, [3, 0, 1, 2]]
		return positions, quats / np.linalg.norm(quats, axis=1, keepdims=True)

	def _any_domino_moved(self, previous, current):
		import numpy as np

		previous_positions, previous_quats = previous
		positions, quats = current
		moved = np.abs(positions - previous_positions).max(axis=1) > self._RECORD_MOVE_THRESHOLD_M
		turned = np.abs(np.sum(quats * previous_quats, axis=1)) < math.cos(math.radians(self._RECORD_TURN_THRESHOLD_DEG))
		return bool(np.any(moved | turned))

	async def _encode_samples(self, samples, target_frames, fps):
		import time

		import carb
		import omni.kit.app
		import video_encoding
		from PIL import Image

		if len(samples) > target_frames:
			# Take the frame nearest to each evenly spaced sim time, so the video covers the whole recording at a constant frame rate.
			times = [sim_time for sim_time, _ in samples]
			first, last = times[0], times[-1]
			picks = []
			cursor = 0
			for k in range(target_frames):
				goal = first + (last - first) * k / max(1, target_frames - 1)
				while cursor + 1 < len(times) and abs(times[cursor + 1] - goal) <= abs(times[cursor] - goal):
					cursor += 1
				picks.append(cursor)
		else:
			# Fewer frames than the maximum: every sample is used, so the video is shorter than the maximum.
			picks = list(range(len(samples)))
		video_folder = os.path.join(os.path.expanduser("~"), "Videos", self._RECORD_FOLDER_NAME)
		os.makedirs(video_folder, exist_ok=True)
		video_path = os.path.join(video_folder, f"dominoes_{time.strftime('%Y%m%d_%H%M%S')}.mp4")
		encoder = video_encoding.get_video_encoding_interface()
		if not encoder.start_encoding(video_path, float(fps), len(picks), True):
			carb.log_warn(f"CML Dominoes recording: could not start encoding {video_path}")
			return
		app = omni.kit.app.get_app()
		try:
			for index in picks:
				image = Image.open(io.BytesIO(samples[index][1])).convert("RGBA")
				encoder.encode_next_frame_from_buffer(image.tobytes(), image.width, image.height)
				await app.next_update_async()
		finally:
			encoder.finalize_encoding()
		self._last_recording = (video_path, len(picks), fps)
		carb.log_info(f"CML Dominoes recording saved: {video_path} ({len(picks)} frames, {fps} fps)")

	def _open_image_picker(self):
		if self._file_picker is None:
			self._file_picker = FilePickerDialog(
				"Select Image",
				apply_button_label="Select",
				click_apply_handler=self._on_image_selected,
				item_filter_options=["Image files (*.png, *.jpg, *.jpeg, *.bmp, *.tif, *.tiff, *.webp)", "All files (*)"],
				item_filter_fn=self._filter_image_files,
			)
		self._file_picker.show()

	def _filter_image_files(self, item):
		if not item or item.is_folder:
			return True
		if self._file_picker.current_filter_option == 0:
			return item.path.lower().endswith(self._IMAGE_EXTENSIONS)
		return True

	def _on_image_selected(self, filename, dirname):
		if "://" in dirname:
			full_path = dirname.rstrip("/") + "/" + filename
		else:
			full_path = os.path.join(dirname, filename)
		is_supported_image = filename.lower().endswith(self._IMAGE_EXTENSIONS)
		is_available = "://" in dirname or os.path.isfile(full_path)
		if not is_supported_image or not is_available:
			self._selected_image_path = None
			self._selected_image_label.text = "Select a valid image file"
			self._image_preview.visible = False
			self._update_generate_button()
			self._file_picker.hide()
			return
		self._selected_image_path = full_path
		self._selected_image_label.text = full_path
		self._image_preview.source_url = full_path.replace("\\", "/")
		self._image_preview.visible = True
		self._update_generate_button()
		self._file_picker.hide()

	def _start_generation(self):
		if (self._generation_task and not self._generation_task.done()) or self._timeline.is_playing():
			return
		self._generate_button.enabled = False
		self._progress_bar.model.set_value(0.0)
		self._progress_bar.visible = True
		self._selected_image_label.text = "Preparing generation..."
		self._generation_task = asyncio.ensure_future(self._generate_blocks())

	async def _generate_blocks(self):
		if not self._selected_image_path:
			return
		stage = None
		root_path = None
		try:
			from PIL import Image
			import omni.kit.app
			import omni.usd
			from isaacsim.core.simulation_manager import SimulationManager
			from pxr import Gf, PhysxSchema, Sdf, UsdGeom, UsdPhysics, Vt

			kit_app = omni.kit.app.get_app()
			self._selected_image_label.text = "Clearing previous image..."
			await kit_app.next_update_async()
			stage = omni.usd.get_context().get_stage()
			if stage is None:
				raise RuntimeError("No USD stage is open")
			# Fabric does not support PointInstancer rigid bodies, so poses are written back to USD.
			SimulationManager.enable_fabric(False)
			if not stage.GetPrimAtPath("/World").IsValid():
				UsdGeom.Xform.Define(stage, "/World")
			root_path = "/World/DominoesImage"
			if self._generated_root_path and self._generated_root_path != root_path and stage.GetPrimAtPath(self._generated_root_path).IsValid():
				stage.RemovePrim(Sdf.Path(self._generated_root_path))
			if stage.GetPrimAtPath(root_path).IsValid():
				stage.RemovePrim(Sdf.Path(root_path))
			self._generated_root_path = None

			image_source = self._selected_image_path
			if "://" in image_source:
				import omni.client

				result, image_data = omni.client.read_file(image_source)
				if result != omni.client.Result.OK:
					raise RuntimeError(f"Could not read image: {result}")
				image_source = io.BytesIO(image_data)
			with Image.open(image_source) as source_image:
				image = source_image.convert("RGB")
			resampling = getattr(Image, "Resampling", Image).NEAREST
			max_block_count = max(1, self._max_block_count_model.get_value_as_int())
			if image.width * image.height > max_block_count:
				resize_scale = math.sqrt(max_block_count / (image.width * image.height))
				resized_width = max(1, int(image.width * resize_scale))
				resized_height = max(1, int(image.height * resize_scale))
				while resized_width * resized_height > max_block_count:
					if resized_width / image.width >= resized_height / image.height and resized_width > 1:
						resized_width -= 1
					else:
						resized_height -= 1
				image = image.resize((resized_width, resized_height), resampling)

			UsdGeom.Xform.Define(stage, root_path)
			meters_per_unit = UsdGeom.GetStageMetersPerUnit(stage)
			if meters_per_unit <= 0:
				raise RuntimeError("Stage meters-per-unit must be greater than zero")
			block_scale = Gf.Vec3f(
				self._BLOCK_LENGTH_M / meters_per_unit,
				self._BLOCK_WIDTH_M / meters_per_unit,
				self._BLOCK_HEIGHT_M / meters_per_unit,
			)
			center_spacing = self._CENTER_SPACING_M / meters_per_unit
			physics_scene_prims = [prim for prim in stage.Traverse() if prim.IsA(UsdPhysics.Scene)]
			if not physics_scene_prims:
				physics_scene = UsdPhysics.Scene.Define(stage, "/World/PhysicsScene")
				physics_scene.CreateGravityDirectionAttr(Gf.Vec3f(0.0, 0.0, -1.0))
				physics_scene.CreateGravityMagnitudeAttr(9.81 / meters_per_unit)
				physics_scene_prims = [physics_scene.GetPrim()]
			# PhysX GPU buffers scale with body count. Peaks measured so far: ~5 found/lost pairs per body at ~100k (single starter),
			# and ~13 rigid contacts and ~3.5 patches per body at 80k in earlier runs with extra starters colliding, so the factors leave margin.
			found_lost_pairs = max(262144, 1 << (8 * image.width * image.height - 1).bit_length())
			patch_count = max(81920, 1 << (4 * image.width * image.height - 1).bit_length())
			contact_count = max(524288, 1 << (16 * image.width * image.height - 1).bit_length())
			for physics_scene_prim in physics_scene_prims:
				physx_scene = PhysxSchema.PhysxSceneAPI.Apply(physics_scene_prim)
				physx_scene.CreateEnableGPUDynamicsAttr().Set(True)
				physx_scene.CreateBroadphaseTypeAttr().Set("GPU")
				current_pairs = physx_scene.GetGpuFoundLostPairsCapacityAttr().Get() or 0
				physx_scene.CreateGpuFoundLostPairsCapacityAttr().Set(max(current_pairs, found_lost_pairs))
				current_patches = physx_scene.GetGpuMaxRigidPatchCountAttr().Get() or 0
				physx_scene.CreateGpuMaxRigidPatchCountAttr().Set(max(current_patches, patch_count))
				current_contacts = physx_scene.GetGpuMaxRigidContactCountAttr().Get() or 0
				physx_scene.CreateGpuMaxRigidContactCountAttr().Set(max(current_contacts, contact_count))

			ground_margin = self._GROUND_MARGIN_M / meters_per_unit
			ground_scale = Gf.Vec3f(
				image.width * center_spacing + 2 * ground_margin,
				image.height * center_spacing + 2 * ground_margin,
				0.05 / meters_per_unit,
			)
			ground = UsdGeom.Cube.Define(stage, f"{root_path}/Ground")
			ground.CreateSizeAttr(1.0)
			ground_xform = UsdGeom.Xformable(ground.GetPrim())
			ground_xform.AddTranslateOp().Set(Gf.Vec3d(0.0, 0.0, -ground_scale[2] / 2))
			ground_xform.AddScaleOp().Set(ground_scale)
			UsdPhysics.CollisionAPI.Apply(ground.GetPrim())

			instancer = UsdGeom.PointInstancer.Define(stage, f"{root_path}/Dominoes")

			total_blocks = image.width * image.height
			processed_blocks = 0
			pixels = image.load()
			flat_orientation = self._orientation(0.0)
			tilted_orientation = self._orientation(self._INITIAL_TILT_DEGREES)
			anti_moire = self._anti_moire_model is not None and self._anti_moire_model.get_value_as_bool()
			rng = random.Random(self._ANTI_MOIRE_SEED)
			half_length = block_scale[0] / 2
			half_width = block_scale[1] / 2
			yaws = []
			positions = []
			orientations = []
			colors = []
			linear = [self._srgb_to_linear(channel) for channel in range(256)]
			yaw_radians = math.radians(self._YAW_DEGREES)
			for chunk_start in range(0, total_blocks, self._CHUNK_BLOCK_COUNT):
				chunk_end = min(total_blocks, chunk_start + self._CHUNK_BLOCK_COUNT)
				for index in range(chunk_start, chunk_end):
					row, column = divmod(index, image.width)
					red, green, blue = pixels[column, row]
					# The top-left block is the only starter.
					is_starter = index == 0
					tilt_degrees = self._INITIAL_TILT_DEGREES if is_starter else 0.0
					tilt_radians = math.radians(tilt_degrees)
					x_position = (column - (image.width - 1) / 2) * center_spacing
					y_position = ((image.height - 1) / 2 - row) * center_spacing
					if tilt_degrees:
						pivot_offset = block_scale[2] / 2 * math.sin(tilt_radians)
						x_position += pivot_offset * math.sin(yaw_radians)
						y_position -= pivot_offset * math.cos(yaw_radians)
					if is_starter or not anti_moire:
						yaw_degrees = self._YAW_DEGREES
					else:
						yaw_degrees = rng.uniform(*self._ANTI_MOIRE_YAW_RANGE_DEGREES)
						base_x, base_y = x_position, y_position
						neighbours = []
						if column > 0:
							neighbours.append(index - 1)
						if row > 0:
							if column > 0:
								neighbours.append(index - image.width - 1)
							neighbours.append(index - image.width)
							if column < image.width - 1:
								neighbours.append(index - image.width + 1)
						for _ in range(self._ANTI_MOIRE_ATTEMPTS):
							x_position = base_x + rng.uniform(-self._ANTI_MOIRE_JITTER_M, self._ANTI_MOIRE_JITTER_M)
							y_position = base_y + rng.uniform(-self._ANTI_MOIRE_JITTER_M, self._ANTI_MOIRE_JITTER_M)
							if not any(
								self._boxes_overlap(x_position, y_position, yaw_degrees, positions[n][0], positions[n][1], yaws[n], half_length, half_width)
								for n in neighbours
							):
								break
						else:
							x_position, y_position = base_x, base_y
					z_position = block_scale[2] / 2 * math.cos(tilt_radians)
					positions.append(Gf.Vec3f(x_position, y_position, z_position))
					yaws.append(yaw_degrees)
					if is_starter:
						orientations.append(tilted_orientation)
					elif anti_moire:
						orientations.append(self._orientation(0.0, yaw_degrees))
					else:
						orientations.append(flat_orientation)
					colors.append(Gf.Vec3f(linear[red], linear[green], linear[blue]))
				processed_blocks = chunk_end
				self._progress_bar.model.set_value(processed_blocks / total_blocks * 0.9)
				self._selected_image_label.text = f"Preparing dominoes: {processed_blocks}/{total_blocks}"
				await kit_app.next_update_async()

			# Two prototypes: index 0 is the normal domino, index 1 is the heavier starter (the first block only).
			gray_material, color_material = self._author_materials(stage, root_path)
			prototype = self._author_prototype(stage, root_path, gray_material, color_material)
			starter_prototype = self._author_prototype(
				stage, root_path, gray_material, color_material,
				name="StarterDomino", density=500.0 * self._STARTER_DENSITY_MULTIPLIER,
			)
			prototype_paths = [prototype.GetPath(), starter_prototype.GetPath()]
			instancer.CreatePrototypesRel().SetTargets(prototype_paths)
			# Physics reads the prototype and per-instance indices from these physics: attributes (PhysxPhysicsInstancer).
			instancer.GetPrim().CreateRelationship("physics:prototypes", False).SetTargets(prototype_paths)
			proto_indices = Vt.IntArray([1] + [0] * (total_blocks - 1))

			instancer.CreatePositionsAttr(Vt.Vec3fArray(positions))
			instancer.CreateOrientationsAttr(Vt.QuathArray(orientations))
			instancer.CreateScalesAttr(Vt.Vec3fArray([block_scale] * total_blocks))
			instancer.CreateProtoIndicesAttr(proto_indices)
			instancer.GetPrim().CreateAttribute("physics:protoIndices", Sdf.ValueTypeNames.IntArray).Set(proto_indices)
			UsdGeom.PrimvarsAPI(instancer).CreatePrimvar("displayColor", Sdf.ValueTypeNames.Color3fArray, UsdGeom.Tokens.varying).Set(Vt.Vec3fArray(colors))
			self._progress_bar.model.set_value(0.95)
			self._selected_image_label.text = f"Generating {total_blocks} instances"
			await kit_app.next_update_async()

			self._generated_root_path = root_path
			self._selected_image_label.text = f"Generated {image.width} x {image.height} dominoes"
			self._progress_bar.model.set_value(1.0)
			if self._TOP_VIEW_AFTER_GENERATE:
				self._top_view_ground(root_path)
		except asyncio.CancelledError:
			if stage is not None and root_path and stage.GetPrimAtPath(root_path).IsValid():
				stage.RemovePrim(Sdf.Path(root_path))
			self._generated_root_path = None
			raise
		except Exception as error:
			if stage is not None and root_path and stage.GetPrimAtPath(root_path).IsValid():
				stage.RemovePrim(Sdf.Path(root_path))
			self._generated_root_path = None
			self._selected_image_label.text = f"Generation failed: {error}"
			self._progress_bar.visible = False
		finally:
			self._generation_task = None
			self._update_generate_button()

	def _ground_bounds(self, root_path):
		import omni.usd
		from pxr import Usd, UsdGeom

		stage = omni.usd.get_context().get_stage()
		ground_prim = stage.GetPrimAtPath(f"{root_path}/Ground")
		bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_]).ComputeWorldBound(ground_prim).ComputeAlignedRange()
		center = (bounds.GetMin() + bounds.GetMax()) * 0.5
		half_extent = max(bounds.GetSize()[0], bounds.GetSize()[1]) / 2
		return center, half_extent

	def _current_orientation(self):
		# The timeline clock drives the ease: pausing holds it, and stopping resets the clock to the start.
		progress = min(max(self._timeline.get_current_time() / self._ORIENTATION_TRANSITION_SECONDS, 0.0), 1.0)
		eased = progress * progress * (3.0 - 2.0 * progress)
		start = [model.get_value_as_float() for model in self._start_angle_models] if self._start_angle_models else self._START_ORIENTATION_DEGREES
		end = [model.get_value_as_float() for model in self._end_angle_models] if self._end_angle_models else self._END_ORIENTATION_DEGREES
		return tuple(s + (e - s) * eased for s, e in zip(start, end))

	def _orbit_direction(self, angles, vector):
		from pxr import Gf

		# Rz(rz) * Ry(ry) * Rx(rx) applied to the vector: rx is the elevation, ry and rz orbit the camera around the focus.
		rx, ry, rz = angles
		x, y, z = vector
		c, s = math.cos(math.radians(rx)), math.sin(math.radians(rx))
		y, z = c * y - s * z, s * y + c * z
		c, s = math.cos(math.radians(ry)), math.sin(math.radians(ry))
		x, z = c * x + s * z, -s * x + c * z
		c, s = math.cos(math.radians(rz)), math.sin(math.radians(rz))
		x, y = c * x - s * y, s * x + c * y
		return Gf.Vec3d(x, y, z)

	def _view_direction(self, angles):
		# The camera sits this far along the direction from the focus point.
		return self._orbit_direction(angles, (0.0, 0.0, 1.0))

	def _look_up(self, angles):
		# Always perpendicular to the view direction, so the up vector never flips.
		return self._orbit_direction(angles, (0.0, 1.0, 0.0))

	def _distance_per_half_extent(self, angles):
		# The half height foreshortens by the vertical part of the view direction.
		# The 1.12 margin leaves room for perspective: the edge nearest the camera is drawn larger.
		vertical = abs(self._view_direction(angles)[2])
		return max(1.0 / self._VIEW_HORIZONTAL_TAN, vertical / self._VIEW_VERTICAL_TAN) * 1.12

	def _top_view_ground(self, root_path):
		import omni.usd
		from omni.kit.viewport.utility import get_active_viewport
		from pxr import Gf, UsdGeom

		stage = omni.usd.get_context().get_stage()
		center, half_extent = self._ground_bounds(root_path)
		camera = UsdGeom.Camera.Define(stage, self._TOP_VIEW_CAMERA_PATH)
		camera.CreateClippingRangeAttr(Gf.Vec2f(0.01, 100000.0))
		UsdGeom.Imageable(camera.GetPrim()).MakeInvisible()
		xformable = UsdGeom.Xformable(camera.GetPrim())
		operations = xformable.GetOrderedXformOps()
		self._top_view_camera_op = operations[0] if operations else xformable.AddTransformOp()
		orientation = self._current_orientation()
		eye = center + self._view_direction(orientation) * (half_extent * self._distance_per_half_extent(orientation))
		self._top_view_camera_op.Set(Gf.Matrix4d().SetLookAt(eye, center, self._look_up(orientation)).GetInverse())
		viewport = get_active_viewport()
		if viewport:
			viewport.camera_path = self._TOP_VIEW_CAMERA_PATH

	def _author_materials(self, stage, root_path):
		looks_path = f"{root_path}/Looks"
		gray = self._srgb_to_linear(self._BASE_GRAY_SRGB)
		gray_material = self._author_preview_material(stage, f"{looks_path}/Gray", constant=gray)
		color_material = self._author_preview_material(stage, f"{looks_path}/InstanceColor", reader_varname="displayColor")
		return gray_material, color_material

	def _author_preview_material(self, stage, path, constant=None, reader_varname=None):
		from pxr import Gf, Sdf, UsdShade

		material = UsdShade.Material.Define(stage, path)
		surface = UsdShade.Shader.Define(stage, f"{path}/PBR")
		surface.CreateIdAttr("UsdPreviewSurface")
		surface.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.5)
		surface.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
		diffuse = surface.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f)
		if reader_varname:
			# Reads the per-instance displayColor primvar authored on the PointInstancer (varying interpolation).
			reader = UsdShade.Shader.Define(stage, f"{path}/Reader")
			reader.CreateIdAttr("UsdPrimvarReader_float3")
			reader.CreateInput("varname", Sdf.ValueTypeNames.Token).Set(reader_varname)
			diffuse.ConnectToSource(reader.CreateOutput("result", Sdf.ValueTypeNames.Float3))
		else:
			diffuse.Set(Gf.Vec3f(constant, constant, constant))
		material.CreateSurfaceOutput().ConnectToSource(surface.CreateOutput("surface", Sdf.ValueTypeNames.Token))
		return material

	def _author_prototype(self, stage, root_path, gray_material, color_material, name="Domino", density=500.0):
		from pxr import Gf, UsdGeom, UsdPhysics, UsdShade

		# The body is a unit cube (sized per instance by the instancer scales) and carries the physics, as the Cube version did.
		prototype = UsdGeom.Cube.Define(stage, f"{root_path}/Dominoes/Prototypes/{name}")
		prototype.CreateSizeAttr(1.0)
		UsdShade.MaterialBindingAPI.Apply(prototype.GetPrim()).Bind(gray_material)
		UsdPhysics.CollisionAPI.Apply(prototype.GetPrim())
		UsdPhysics.RigidBodyAPI.Apply(prototype.GetPrim())
		UsdPhysics.MassAPI.Apply(prototype.GetPrim()).CreateDensityAttr(density)
		# The plate is a visual-only child on the +Y back face, which lands on top when a domino falls toward -Y.
		# Its 0.06 thickness is about 0.6 mm at the domino width, and its color comes from each instance's primvar.
		plate = UsdGeom.Cube.Define(stage, f"{prototype.GetPath()}/Plate")
		plate.CreateSizeAttr(1.0)
		plate_xform = UsdGeom.Xformable(plate.GetPrim())
		plate_xform.AddTranslateOp().Set(Gf.Vec3d(0.0, 0.5, 0.0))
		plate_xform.AddScaleOp().Set(Gf.Vec3f(0.9, 0.06, 0.9))
		UsdShade.MaterialBindingAPI.Apply(plate.GetPrim()).Bind(color_material)
		return prototype

	@staticmethod
	def _boxes_overlap(ax, ay, a_degrees, bx, by, b_degrees, half_length, half_width):
		# Separating axis test. Each box has its own yaw, so the candidate axes are the edge directions of both boxes.
		def edges(degrees):
			radians = math.radians(degrees)
			return (math.cos(radians), math.sin(radians)), (-math.sin(radians), math.cos(radians))

		a_edges = edges(a_degrees)
		b_edges = edges(b_degrees)
		dx, dy = bx - ax, by - ay
		for axis in a_edges + b_edges:
			radius_a = sum(half * abs(edge[0] * axis[0] + edge[1] * axis[1]) for half, edge in zip((half_length, half_width), a_edges))
			radius_b = sum(half * abs(edge[0] * axis[0] + edge[1] * axis[1]) for half, edge in zip((half_length, half_width), b_edges))
			if abs(dx * axis[0] + dy * axis[1]) >= radius_a + radius_b:
				return False
		return True

	def _orientation(self, tilt_degrees, yaw_degrees=None):
		from pxr import Gf

		if yaw_degrees is None:
			yaw_degrees = self._YAW_DEGREES
		# Same rotation as a prim with rotateXYZ(tilt, 0, yaw): tilt about X, then yaw about Z.
		quat = (Gf.Rotation(Gf.Vec3d(1, 0, 0), tilt_degrees) * Gf.Rotation(Gf.Vec3d(0, 0, 1), yaw_degrees)).GetQuat()
		imaginary = quat.GetImaginary()
		return Gf.Quath(quat.GetReal(), Gf.Vec3h(float(imaginary[0]), float(imaginary[1]), float(imaginary[2])))

	def _srgb_to_linear(self, channel):
		value = channel / 255.0
		if value <= 0.04045:
			return value / 12.92
		return ((value + 0.055) / 1.055) ** 2.4
