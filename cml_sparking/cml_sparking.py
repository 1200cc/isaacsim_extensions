import collections
import math
import random

import carb
import omni.ext
import omni.kit.app
import omni.kit.commands
import omni.timeline
import omni.usd
from carb.eventdispatcher import get_eventdispatcher
from omni.kit.context_menu import add_menu
from pxr import Gf, Sdf, UsdGeom, UsdLux, Vt


# A prim is a Sparking emitter when it has this attribute.
WELDING_ATTR = "sparking:welding"
SPARKS_PER_SEC = 5000.0
GRAVITY = 9.81
DRAG = 0.1
SPARK_MIN_SPEED = 0.8
SPARK_MAX_SPEED = 10.0
SPARK_CONE_ANGLE = 180.0
SPARK_MAX_DISTANCE = 0.2
MAX_TRAIL_POINTS = 100
TRAIL_RADIUS = 0.002
LIGHT_BASE_INTENSITY = 25000.0
LIGHT_FLICKER_MIN = 100000.0
LIGHT_FLICKER_MAX = 800000.0
LIGHT_FLICKER_INTERVAL = 0.1
TRAIL_GROUP_COUNT = 4
MAX_TRAIL_LIMIT = 500
SPARK_START_COLOR = (1.0, 1.0, 0.78)
SPARK_END_COLOR = (0.82, 0.52, 0.02)
SPARK_LIFETIME_MIN = 0.35
SPARK_LIFETIME_MAX = 0.9
LIGHT_COLOR = (1.0, 0.58, 0.25)
LIGHT_RADIUS = 0.025
MARKER_RADIUS = 0.02
MARKER_COLOR = (1.0, 0.5, 0.0)
EFFECT_CHILD_NAMES = {"ArcLight", "Marker", *(f"Sparks_{index:02d}" for index in range(TRAIL_GROUP_COUNT))}

# (attribute, Sdf value type, default). Written when missing; read every frame.
SPARKING_ATTRIBUTES = [
    (WELDING_ATTR, "Bool", False),
    ("sparking:sparksPerSecond", "Float", SPARKS_PER_SEC),
    ("sparking:speedMin", "Float", SPARK_MIN_SPEED),
    ("sparking:speedMax", "Float", SPARK_MAX_SPEED),
    ("sparking:coneAngle", "Float", SPARK_CONE_ANGLE),
    ("sparking:maxDistance", "Float", SPARK_MAX_DISTANCE),
    ("sparking:trailWidth", "Float", TRAIL_RADIUS * 2.0),
    ("sparking:trailLength", "Int", MAX_TRAIL_POINTS),
    ("sparking:lightColor", "Color3f", LIGHT_COLOR),
    ("sparking:lightIntensityMin", "Float", LIGHT_FLICKER_MIN),
    ("sparking:lightIntensityMax", "Float", LIGHT_FLICKER_MAX),
    ("sparking:lightRadius", "Float", LIGHT_RADIUS),
    ("sparking:gravityScale", "Float", 1.0),
    ("sparking:drag", "Float", DRAG),
    ("sparking:lifetimeMin", "Float", SPARK_LIFETIME_MIN),
    ("sparking:lifetimeMax", "Float", SPARK_LIFETIME_MAX),
    ("sparking:startColor", "Color3f", SPARK_START_COLOR),
    ("sparking:endColor", "Color3f", SPARK_END_COLOR),
]


def ensure_attributes(prim):
    for name, type_name, default in SPARKING_ATTRIBUTES:
        if prim.GetAttribute(name).IsValid():
            continue
        value = Gf.Vec3f(*default) if type_name == "Color3f" else default
        prim.CreateAttribute(name, getattr(Sdf.ValueTypeNames, type_name), custom=True).Set(value)


def read_settings(prim):
    settings = {}
    for name, type_name, default in SPARKING_ATTRIBUTES:
        attr = prim.GetAttribute(name)
        value = attr.Get() if attr.IsValid() else None
        if value is None:
            value = default
        if type_name == "Color3f":
            value = tuple(float(component) for component in value)
        settings[name.split(":", 1)[1]] = value
    settings["speedMin"], settings["speedMax"] = sorted((settings["speedMin"], settings["speedMax"]))
    settings["lifetimeMin"], settings["lifetimeMax"] = sorted((settings["lifetimeMin"], settings["lifetimeMax"]))
    settings["lightIntensityMin"], settings["lightIntensityMax"] = sorted(
        (settings["lightIntensityMin"], settings["lightIntensityMax"])
    )
    settings["coneAngle"] = min(max(settings["coneAngle"], 0.0), 180.0)
    settings["trailLength"] = min(max(int(settings["trailLength"]), 2), MAX_TRAIL_LIMIT)
    settings["maxDistance"] = max(settings["maxDistance"], 1e-6)
    settings["sparksPerSecond"] = max(settings["sparksPerSecond"], 0.0)
    return settings


class _Spark:
    __slots__ = ("position", "velocity", "age", "lifetime", "history")

    def __init__(self):
        self.position = [0.0, 0.0, 0.0]
        self.velocity = [0.0, 0.0, 0.0]
        self.age = 0.0
        self.lifetime = 0.0
        self.history = collections.deque()


class SparkEmitter:
    def __init__(self, stage, host_path):
        self._stage = stage
        self._host_path = host_path
        self._active = []
        self._free = []
        self._accumulator = 0.0
        self._flicker_accumulator = 0.0
        self._light_on = False
        up_axis = UsdGeom.GetStageUpAxis(stage)
        self._up_index = 1 if up_axis == UsdGeom.Tokens.y else 2
        self._world_up = Gf.Vec3d(0.0, 1.0, 0.0) if self._up_index == 1 else Gf.Vec3d(0.0, 0.0, 1.0)
        self._horizontal = [index for index in range(3) if index != self._up_index]
        self._appearance_key = None
        ensure_attributes(stage.GetPrimAtPath(host_path))
        self._build_effect()
        self.refresh_transform()

    def _build_effect(self):
        stage = self._stage
        for name in EFFECT_CHILD_NAMES:
            path = f"{self._host_path}/{name}"
            if stage.GetPrimAtPath(path).IsValid():
                stage.RemovePrim(path)

        self._trail_groups = []
        for color_index in range(TRAIL_GROUP_COUNT):
            curve = UsdGeom.BasisCurves.Define(stage, f"{self._host_path}/Sparks_{color_index:02d}")
            curve.CreateDisplayColorPrimvar(UsdGeom.Tokens.constant)
            curve.CreateTypeAttr().Set(UsdGeom.Tokens.linear)
            curve.SetWidthsInterpolation(UsdGeom.Tokens.uniform)
            curve.CreateCurveVertexCountsAttr().Set(Vt.IntArray([2]))
            curve.CreatePointsAttr().Set(Vt.Vec3fArray([Gf.Vec3f(0.0, 0.0, 0.0), Gf.Vec3f(0.0, 0.0, 0.0)]))
            curve.CreateWidthsAttr().Set(Vt.FloatArray([TRAIL_RADIUS * 2.0]))
            imageable = UsdGeom.Imageable(curve.GetPrim())
            imageable.MakeInvisible()
            self._trail_groups.append({
                "color": curve.GetDisplayColorAttr(),
                "counts": curve.GetCurveVertexCountsAttr(),
                "points": curve.GetPointsAttr(),
                "widths": curve.GetWidthsAttr(),
                "imageable": imageable,
                "visible": False,
            })

        light = UsdLux.SphereLight.Define(stage, f"{self._host_path}/ArcLight")
        light.CreateRadiusAttr(LIGHT_RADIUS)
        light.CreateIntensityAttr(LIGHT_BASE_INTENSITY)
        light.CreateColorAttr(Gf.Vec3f(*LIGHT_COLOR))
        self._light_color = light.GetColorAttr()
        self._light_radius = light.GetRadiusAttr()
        self._light_intensity = light.GetIntensityAttr()
        self._light_imageable = UsdGeom.Imageable(light.GetPrim())
        self._light_imageable.MakeInvisible()

        marker = UsdGeom.Sphere.Define(stage, f"{self._host_path}/Marker")
        marker.CreateRadiusAttr(MARKER_RADIUS)
        marker.CreateDisplayColorAttr(Vt.Vec3fArray([Gf.Vec3f(*MARKER_COLOR)]))

    def refresh_transform(self):
        host_to_world = UsdGeom.XformCache().GetLocalToWorldTransform(self._stage.GetPrimAtPath(self._host_path))
        gravity_local = host_to_world.GetInverse().TransformDir(-self._world_up)
        length = math.sqrt(sum(float(value) ** 2 for value in gravity_local))
        if length <= 1e-8:
            raise RuntimeError(f"Cannot compute gravity direction for {self._host_path}.")
        self._gravity = tuple(float(value) / length for value in gravity_local)

    def is_valid(self):
        return self._stage.GetPrimAtPath(self._host_path).IsValid()

    def is_welding(self):
        attr = self._stage.GetPrimAtPath(self._host_path).GetAttribute(WELDING_ATTR)
        return attr.IsValid() and bool(attr.Get())

    def release_sparks(self):
        if self._active:
            self._free.extend(self._active)
            self._active = []

    def reset(self):
        self.release_sparks()
        self._accumulator = 0.0
        self._flicker_accumulator = 0.0
        self._hide_trails()
        self._set_light(False)

    def update(self, dt):
        settings = read_settings(self._stage.GetPrimAtPath(self._host_path))
        self._apply_appearance(settings)
        if settings["welding"]:
            self._set_light(True)
            self._flicker_accumulator += dt
            if self._flicker_accumulator >= LIGHT_FLICKER_INTERVAL:
                self._flicker_accumulator %= LIGHT_FLICKER_INTERVAL
                self._light_intensity.Set(
                    random.uniform(settings["lightIntensityMin"], settings["lightIntensityMax"])
                )
            self._accumulator += dt
            interval = 1.0 / max(settings["sparksPerSecond"], 1e-6)
            while self._accumulator >= interval:
                self._accumulator -= interval
                self._spawn(settings)
        else:
            self._accumulator = 0.0
            self._flicker_accumulator = 0.0
            self.release_sparks()
            self._set_light(False)

        if self._active:
            self._draw(*self._integrate(dt, settings))
        else:
            self._hide_trails()

    def _apply_appearance(self, settings):
        key = (settings["startColor"], settings["endColor"], settings["lightColor"], settings["lightRadius"])
        if key == self._appearance_key:
            return
        self._appearance_key = key
        start, end = settings["startColor"], settings["endColor"]
        for index, group in enumerate(self._trail_groups):
            t = index / (TRAIL_GROUP_COUNT - 1)
            color = tuple(s + (e - s) * t for s, e in zip(start, end))
            group["color"].Set(Vt.Vec3fArray([Gf.Vec3f(*color)]))
        self._light_color.Set(Gf.Vec3f(*settings["lightColor"]))
        self._light_radius.Set(settings["lightRadius"])

    def _spawn(self, settings):
        spark = self._free.pop() if self._free else _Spark()
        cos_theta = random.uniform(math.cos(math.radians(settings["coneAngle"])), 1.0)
        sin_theta = math.sqrt(max(0.0, 1.0 - cos_theta * cos_theta))
        azimuth = random.uniform(0.0, math.tau)
        speed = random.uniform(settings["speedMin"], settings["speedMax"])
        velocity = [0.0, 0.0, 0.0]
        velocity[self._up_index] = speed * cos_theta
        velocity[self._horizontal[0]] = speed * sin_theta * math.cos(azimuth)
        velocity[self._horizontal[1]] = speed * sin_theta * math.sin(azimuth)
        spark.velocity = velocity
        spark.position = [0.0, 0.0, 0.0]
        spark.age = 0.0
        spark.lifetime = random.uniform(settings["lifetimeMin"], settings["lifetimeMax"])
        spark.history.clear()
        spark.history.extend((Gf.Vec3f(0.0, 0.0, 0.0), Gf.Vec3f(0.0, 0.0, 0.0)))
        self._active.append(spark)

    def _integrate(self, dt, settings):
        gravity = self._gravity
        gravity_step = GRAVITY * settings["gravityScale"] * dt
        drag = math.exp(-settings["drag"] * dt)
        max_distance = settings["maxDistance"]
        trail_length = settings["trailLength"]
        trail_width = settings["trailWidth"]
        counts = [[] for _ in range(TRAIL_GROUP_COUNT)]
        points = [[] for _ in range(TRAIL_GROUP_COUNT)]
        widths = [[] for _ in range(TRAIL_GROUP_COUNT)]
        survivors = []
        for spark in self._active:
            spark.age += dt
            velocity = spark.velocity
            position = spark.position
            for axis in range(3):
                velocity[axis] = velocity[axis] * drag + gravity[axis] * gravity_step
                position[axis] += velocity[axis] * dt
            distance = math.sqrt(position[0] ** 2 + position[1] ** 2 + position[2] ** 2)
            ratio = min(distance / max_distance, 1.0)
            if ratio >= 1.0 or spark.age >= spark.lifetime:
                self._free.append(spark)
                continue
            spark.history.append(Gf.Vec3f(*position))
            while len(spark.history) > trail_length:
                spark.history.popleft()
            color_stage = int(ratio * TRAIL_GROUP_COUNT)
            counts[color_stage].append(len(spark.history))
            points[color_stage].extend(spark.history)
            widths[color_stage].append(trail_width * (1.0 - ratio))
            survivors.append(spark)
        self._active = survivors
        return counts, points, widths

    def _draw(self, counts, points, widths):
        for index, group in enumerate(self._trail_groups):
            if not counts[index]:
                if group["visible"]:
                    group["imageable"].MakeInvisible()
                    group["visible"] = False
                continue
            group["counts"].Set(Vt.IntArray(counts[index]))
            group["points"].Set(Vt.Vec3fArray(points[index]))
            group["widths"].Set(Vt.FloatArray(widths[index]))
            if not group["visible"]:
                group["imageable"].MakeVisible()
                group["visible"] = True

    def _hide_trails(self):
        for group in self._trail_groups:
            if group["visible"]:
                group["imageable"].MakeInvisible()
                group["visible"] = False

    def _set_light(self, on):
        if on == self._light_on:
            return
        self._light_on = on
        if on:
            self._light_imageable.MakeVisible()
        else:
            self._light_imageable.MakeInvisible()
            self._light_intensity.Set(LIGHT_BASE_INTENSITY)


class SparkManager:
    def __init__(self):
        self._emitters = {}
        self._was_playing = False

    def add(self, stage, host_path):
        if host_path not in self._emitters:
            self._emitters[host_path] = SparkEmitter(stage, host_path)

    def clear(self):
        for emitter in self._emitters.values():
            emitter.release_sparks()
        self._emitters.clear()
        self._was_playing = False

    def on_update(self, event):
        stage = omni.usd.get_context().get_stage()
        if stage is None:
            return
        self._prune_invalid()

        if not omni.timeline.get_timeline_interface().is_playing():
            if self._was_playing:
                for emitter in self._emitters.values():
                    emitter.reset()
            self._was_playing = False
            return

        if not self._was_playing:
            self._was_playing = True
            self._sync(stage)

        dt = min(float(event.payload.get("dt", 0.0)), 0.1)
        if dt <= 0.0:
            return
        for emitter in list(self._emitters.values()):
            emitter.update(dt)

    def _prune_invalid(self):
        for path in list(self._emitters):
            if not self._emitters[path].is_valid():
                self._emitters.pop(path).release_sparks()

    def _sync(self, stage):
        found = set()
        for prim in stage.TraverseAll():
            if prim.GetAttribute(WELDING_ATTR).IsValid():
                found.add(prim.GetPath().pathString)
        for path in list(self._emitters):
            if path not in found:
                self._emitters.pop(path).release_sparks()
        for path in found:
            if path in self._emitters:
                self._emitters[path].refresh_transform()
            else:
                self.add(stage, path)


def _sparking_host_for(stage, path):
    sdf_path = Sdf.Path(path)
    if sdf_path.name not in EFFECT_CHILD_NAMES:
        return None
    host = stage.GetPrimAtPath(sdf_path.GetParentPath())
    if host.IsValid() and host.GetAttribute(WELDING_ATTR).IsValid():
        return host.GetPath().pathString
    return None


class Extension(omni.ext.IExt):
    def on_startup(self, ext_id):
        self._manager = SparkManager()
        usd_context = omni.usd.get_context()
        self._stage_event_observers = [
            get_eventdispatcher().observe_event(
                observer_name=f"cml_sparking:{name}",
                event_name=usd_context.stage_event_name(event_type),
                on_event=lambda _: self._manager.clear(),
            )
            for name, event_type in (
                ("opened", omni.usd.StageEventType.OPENED),
                ("closing", omni.usd.StageEventType.CLOSING),
            )
        ]
        self._stage_event_observers.append(
            get_eventdispatcher().observe_event(
                observer_name="cml_sparking:selection",
                event_name=usd_context.stage_event_name(omni.usd.StageEventType.SELECTION_CHANGED),
                on_event=lambda _: self._redirect_selection(),
            )
        )
        self._update_subscription = (
            omni.kit.app.get_app()
            .get_update_event_stream()
            .create_subscription_to_pop(self._manager.on_update, name="CML Sparking")
        )
        self._stage_context_menu = add_menu(
            {
                "name": "Sparking",
                "onclick_fn": self._on_create_sparking,
            },
            "CREATE",
            "omni.kit.widget.stage",
        )

    def on_shutdown(self):
        self._update_subscription = None
        self._stage_event_observers = []
        self._stage_context_menu = None
        self._manager.clear()
        self._manager = None

    def _redirect_selection(self):
        context = omni.usd.get_context()
        stage = context.get_stage()
        if stage is None:
            return
        selection = context.get_selection()
        paths = list(selection.get_selected_prim_paths())
        redirected = list(dict.fromkeys(_sparking_host_for(stage, path) or path for path in paths))
        if redirected != paths:
            selection.set_selected_prim_paths(redirected, True)

    def _on_create_sparking(self, objects):
        stage = omni.usd.get_context().get_stage()
        if stage is None:
            carb.log_warn("Sparking was not created because no USD stage is open.")
            return

        selected_paths = omni.usd.get_context().get_selection().get_selected_prim_paths()
        parent_path = Sdf.Path(selected_paths[-1] if selected_paths else "/")
        # Names are unique across the whole stage: Sparking, Sparking_01, Sparking_02, ...
        used_names = {prim.GetName() for prim in stage.TraverseAll()}
        sparking_name = "Sparking"
        index = 1
        while sparking_name in used_names:
            sparking_name = f"Sparking_{index:02d}"
            index += 1
        sparking_path = parent_path.AppendChild(sparking_name).pathString

        omni.kit.commands.execute(
            "CreatePrim",
            prim_path=sparking_path,
            prim_type="Xform",
            select_new_prim=False,
        )
        sparking = stage.GetPrimAtPath(sparking_path)
        ensure_attributes(sparking)
        self._manager.add(stage, sparking_path)
        carb.log_info(f"Created Sparking Xform: {sparking_path}")