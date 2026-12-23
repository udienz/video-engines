"""Rig, animate and export one Humanoid Low Poly v1 character. Runs inside Blender, headless.

    blender --background --factory-startup --python rig_humanoid.py -- \\
        static.glb params.json out.glb out.blend

The static GLB is what Sculta exported: one named node per body part, in reference pixels. This
script scales it to metres, joins the parts into one skinned mesh, writes the skin weights from the
part names, authors the clips on the shared skeleton and exports the final GLB. Blender is an
authoring tool only: rendering reads the GLB.

The skeleton uses the VRM humanoid bone names. A pose is described by world-space directions and
foot targets, never by local bone angles, so the same clip functions serve all four bodies.
"""

import json
import math
import random
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Quaternion, Vector

FPS = 30
# One reference pixel in metres: the adult man of the approved sheet (804 px) stands 1.75 m.
SCALE = 1.75 / 804
# The part of its own colour a surface emits. The stage has one key light, and the approved sheet
# is lit softly; this lifts the shaded side to match it.
LIFT = 0.3
SIDES = (("left", "_l", 1), ("right", "_r", -1))
UP, DOWN, FRONT = Vector((0, 0, 1)), Vector((0, 0, -1)), Vector((0, -1, 0))


def clamp(v, low=0.0, high=1.0):
    return max(low, min(high, v))


def smooth(a, b, v):
    t = clamp((v - a) / (b - a))
    return t * t * (3 - 2 * t)


# --- skeleton ----------------------------------------------------------------------------------


def joints(p):
    """Joint positions in reference pixels, from the same measurements the geometry reads."""
    hk, mk = p["hk"], p["mk"]
    hips = p["pelvis"][2][0]
    tilt = math.radians(p["sl_tilt"])
    at = {
        "hips": (None, (0, 0, hips)),
        "spine": ("hips", (0, 0, hips + 0.25 * (p["ch_z"] - hips))),
        "chest": ("spine", (0, 0, hips + 0.6 * (p["ch_z"] - hips))),
        "neck": ("chest", (0, 4 * hk, p["nk_z"] + 10 * hk)),
        "head": ("neck", (0, 2 * hk, p["hz"] - 62 * hk)),
    }
    for side, _, s in SIDES:
        reach = 0.69 * p["sl_len"]
        elbow = p["arm"][3]
        at[f"{side}UpperArm"] = (
            "chest",
            (s * (p["sl_x"] - reach * math.sin(tilt)), 1, p["sl_z"] + reach * math.cos(tilt)),
        )
        at[f"{side}LowerArm"] = (f"{side}UpperArm", (s * elbow[1], 1, elbow[0]))
        at[f"{side}Hand"] = (f"{side}LowerArm", (s * p["wx"], 0, p["wz"]))
        knuckle, middle = p["wz"] - 52 * mk, p["wz"] - 80 * mk
        for finger, y in (("Index", -19.5), ("Fingers", 6.0)):
            at[f"{side}{finger}Proximal"] = (
                f"{side}Hand",
                (s * (p["wx"] + 14 * mk), y * mk, knuckle),
            )
            at[f"{side}{finger}Distal"] = (
                f"{side}{finger}Proximal",
                (s * (p["wx"] + 11 * mk), y * mk, middle),
            )
        at[f"{side}Thumb"] = (
            f"{side}Hand",
            (s * (p["wx"] + 1 * mk), -16 * mk, p["wz"] - 18 * mk),
        )
        at[f"{side}UpperLeg"] = ("hips", (s * p["leg"][-3][1], 0, p["leg"][-2][0] + 6))
        at[f"{side}LowerLeg"] = (f"{side}UpperLeg", (s * p["knee_x"], 0, p["knee_z"]))
        at[f"{side}Foot"] = (f"{side}LowerLeg", (s * p["leg"][0][1], 10, p["ankle_z"]))
    return {name: (parent, Vector(pos) * SCALE) for name, (parent, pos) in at.items()}


def build_armature(at):
    data = bpy.data.armatures.new("Humanoid")
    rig = bpy.data.objects.new("Humanoid", data)
    bpy.context.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for name, (parent, pos) in at.items():
        bone = data.edit_bones.new(name)
        bone.head, bone.tail = pos, pos + UP * 0.05
        if parent:
            bone.parent = data.edit_bones[parent]
    bpy.ops.object.mode_set(mode="OBJECT")
    return rig


# --- skin weights ------------------------------------------------------------------------------


def along(chain, value, blend):
    """Weights along a chain of (bone, start) by a coordinate, blended around every start."""
    weights = {chain[0][0]: 1.0}
    for bone, start in chain[1:]:
        k = smooth(start - blend, start + blend, value)
        weights = {name: w * (1 - k) for name, w in weights.items()}
        weights[bone] = k
    return weights


def weigher(p, at):
    """The skin weights of one vertex, from its part name and its rest position."""
    z = {name: pos.z for name, (_, pos) in at.items()}
    unit = SCALE * p["hk"]
    head_parts = ("head", "ear", "eye", "brow", "nose", "mouth", "hair", "ponytail")

    def torso(v):
        weights = along([("hips", 0), ("spine", z["spine"]), ("chest", z["chest"])], v.z, 45 * unit)
        # The hem follows the thighs a little, so a seated character keeps its lap covered.
        low = 1 - smooth(p["torso"][0][0] * SCALE, p["torso"][1][0] * SCALE, v.z)
        front = smooth(20 * unit, -30 * unit, v.y)
        share = 0.35 * low * front
        left = smooth(-30 * unit, 30 * unit, v.x)
        weights = {name: w * (1 - share) for name, w in weights.items()}
        weights["leftUpperLeg"], weights["rightUpperLeg"] = share * left, share * (1 - left)
        return weights

    def weights(part, v):
        if part.startswith(head_parts):
            return {"head": 1.0}
        if part == "neck":
            return along([("chest", 0), ("neck", z["neck"]), ("head", z["head"])], v.z, 14 * unit)
        if part == "hips":
            return {"hips": 1.0}
        side = "left" if v.x > 0 else "right"
        limb = part.rsplit("_", 1)[0]
        if limb == "sleeve":
            a, b = at[f"{side}UpperArm"][1], at[f"{side}LowerArm"][1]
            t = (v - a).dot((b - a).normalized())
            k = smooth(-26 * unit, 24 * unit, t)
            return {"chest": 1 - k, f"{side}UpperArm": k}
        if limb == "arm":
            chain = [(f"{side}UpperArm", 0), (f"{side}LowerArm", -z[f"{side}LowerArm"])]
            return along(chain, -v.z, 17 * unit)
        if limb == "palm":
            k = smooth(z[f"{side}Hand"] + 8 * unit, z[f"{side}Hand"] - 6 * unit, v.z)
            return {f"{side}LowerArm": 1 - k, f"{side}Hand": k}
        if limb in ("index", "middle", "ring", "pinky"):
            finger = "Index" if limb == "index" else "Fingers"
            top, low = f"{side}{finger}Proximal", f"{side}{finger}Distal"
            chain = [(f"{side}Hand", 0), (top, -z[top]), (low, -z[low])]
            return along(chain, -v.z, 5 * SCALE * p["mk"])
        if limb == "thumb":
            joint = z[f"{side}Thumb"]
            return along([(f"{side}Hand", 0), (f"{side}Thumb", -joint)], -v.z, 8 * SCALE * p["mk"])
        if limb in ("leg", "shin", "sock", "ankle"):
            upper, lower = f"{side}UpperLeg", f"{side}LowerLeg"
            chain = [("hips", 0), (upper, -z[upper]), (lower, -z[lower])]
            return along(chain, -v.z, 20 * unit)
        if limb in ("shoe", "sole"):
            return {f"{side}Foot": 1.0}
        return torso(v)

    return weights


# --- mesh --------------------------------------------------------------------------------------


# Trim that would vanish against the garment it lies on: the sheet draws its edge instead.
SHADE = {
    "flap_": 1.0,
    "stand": 0.8,
    "place": 0.94,
    "butto": 0.8,
    "neckb": 0.86,
    "hair": 0.88,
    "hair_": 0.88,
    "ponyt": 0.88,
}
# Hair shows its facets more than cloth does.
SPREAD = {"hair": 0.12, "pony": 0.12}


def split(mesh, a, b):
    """Cut the mesh along the line a-b of the front view, through its whole depth."""
    normal = Vector((-(b[1] - a[1]), 0, b[0] - a[0])).normalized()
    bmesh.ops.bisect_plane(
        mesh,
        geom=[*mesh.verts, *mesh.edges, *mesh.faces],
        dist=1e-6,
        plane_co=Vector((a[0], 0, a[1])),
        plane_no=normal,
    )


def garment_tint(p):
    """The facets the approved sheet shows on every top: a lit V yoke and a lit hem wedge."""
    chest = (p["ch_z"] - 52 * p["hk"]) * SCALE
    arm = (p["ch_z"] - 2) * SCALE
    waist, hem = (p["torso"][1][0] + 14 * p["hk"]) * SCALE, p["torso"][0][0] * SCALE
    half = p["torso"][4][1] * SCALE
    lines = [
        ((0, chest), (half, arm)),
        ((0, chest), (-half, arm)),
        ((0, waist), (half, hem + 6 * SCALE)),
        ((0, waist), (-half, hem + 6 * SCALE)),
    ]

    def tint(centre):
        yoke = chest + (arm - chest) * abs(centre.x) / half
        wedge = waist + (hem - waist) * abs(centre.x) / half
        return 1.0 if centre.z > yoke else 0.95 if centre.z < wedge else 0.89

    return lines, tint


def build_mesh(static, p, at):
    bpy.ops.import_scene.gltf(filepath=str(static))
    parts = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    weights = weigher(p, at)
    lines, yoke = garment_tint(p)
    rng = random.Random(564)  # noqa: S311  (a repeatable facet tint, not a secret)
    for obj in sorted(parts, key=lambda o: o.name):
        part = obj.name.split(".")[0]
        obj.data = obj.data.copy()
        obj.data.transform(Matrix.Scale(SCALE, 4) @ obj.matrix_world)
        obj.matrix_world = Matrix.Identity(4)
        mesh = bmesh.new()
        mesh.from_mesh(obj.data)
        bmesh.ops.remove_doubles(mesh, verts=mesh.verts, dist=2e-5)
        if part == "top":
            for a, b in lines:
                split(mesh, a, b)
        bmesh.ops.triangulate(mesh, faces=mesh.faces, quad_method="BEAUTY")
        bmesh.ops.recalc_face_normals(mesh, faces=mesh.faces)
        colour = mesh.loops.layers.float_color.new("Facet")
        spread = 0.0 if part.startswith(("eye", "mouth", "brow")) else SPREAD.get(part[:4], 0.035)
        for face in mesh.faces:
            face.smooth = False
            value = (
                yoke(face.calc_center_median()) if part == "top" else SHADE.get(part[:5], 0.96)
            ) + rng.uniform(-spread, spread)
            for loop in face.loops:
                loop[colour] = (value, value, value, 1)
        mesh.to_mesh(obj.data)
        mesh.free()
        obj.data.normals_split_custom_set([(0, 0, 0)] * len(obj.data.loops))
        obj.data.polygons.foreach_set("use_smooth", [False] * len(obj.data.polygons))
        for vertex in obj.data.vertices:
            found = weights(part, vertex.co)
            total = sum(found.values())
            for bone, w in found.items():
                if w / total > 0.004:
                    group = obj.vertex_groups.get(bone) or obj.vertex_groups.new(name=bone)
                    group.add([vertex.index], w / total, "REPLACE")
    bpy.ops.object.select_all(action="DESELECT")
    for obj in parts:
        obj.select_set(True)
    body = next(o for o in parts if o.name == "head")
    bpy.context.view_layer.objects.active = body
    bpy.ops.object.join()
    body.name = body.data.name = "Body"
    body.data.color_attributes.active_color_name = "Facet"
    seen = {}
    for slot in body.material_slots:
        name = slot.material.name.split(".")[0]
        slot.material = seen.setdefault(name, slot.material)
        slot.material.name = name
        shader = slot.material.node_tree.nodes["Principled BSDF"]
        shader.inputs["Emission Color"].default_value = shader.inputs["Base Color"].default_value
        shader.inputs["Emission Strength"].default_value = LIFT
    bpy.ops.object.material_slot_remove_unused()
    return body


# --- clips -------------------------------------------------------------------------------------


def direction(x, y, z):
    return Vector((x, y, z)).normalized()


def turn(x=0.0, y=0.0, z=0.0):
    """Rotation in degrees about the world axes: x pitches forward, y rolls, z yaws left."""
    return (
        Quaternion(UP, math.radians(z))
        @ Quaternion((0, 1, 0), math.radians(y))
        @ Quaternion((1, 0, 0), math.radians(x))
    )


class Pose:
    """One key of a clip. Lengths are fractions of the leg, `out` points away from the body."""

    def __init__(self):
        self.lift, self.shift, self.lean = 0.0, 0.0, turn()
        self.spine, self.chest, self.head = turn(), turn(), turn()
        # Per side: upper and lower arm direction (out, front, up), fist 0..1, index extended.
        self.arm = {"left": self.rest_arm(), "right": self.rest_arm()}
        self.fist = {"left": 0.12, "right": 0.12}
        self.index = {"left": None, "right": None}
        # Per side: ankle offset (out, front, up) from its rest and the foot's pitch in degrees.
        self.foot = {"left": (0.0, 0, 0, 0), "right": (0.0, 0, 0, 0)}
        self.roll = {"left": 0.0, "right": 0.0}
        # 1 rests both hands on the thighs, whatever the length of the arms.
        self.lap = 0.0
        self.planted = True

    @staticmethod
    def rest_arm(swing=0.0, bend=14.0, out=0.27):
        a, b = math.radians(swing), math.radians(swing + bend)
        return ((out, math.sin(a), -math.cos(a)), (out * 0.45, math.sin(b), -math.cos(b)))


def mixed(a, b, k):
    """The pose between two poses; directions are blended as vectors and normalised later."""
    out = Pose()
    line = lambda u, v: tuple(i + (j - i) * k for i, j in zip(u, v, strict=False))  # noqa: E731
    out.lift, out.shift = a.lift + (b.lift - a.lift) * k, a.shift + (b.shift - a.shift) * k
    out.lap = a.lap + (b.lap - a.lap) * k
    for name in ("lean", "spine", "chest", "head"):
        setattr(out, name, getattr(a, name).slerp(getattr(b, name), k))
    for side in ("left", "right"):
        out.arm[side] = tuple(line(u, v) for u, v in zip(a.arm[side], b.arm[side], strict=False))
        out.fist[side] = a.fist[side] + (b.fist[side] - a.fist[side]) * k
        out.roll[side] = a.roll[side] + (b.roll[side] - a.roll[side]) * k
        out.index[side] = b.index[side] if k > 0.35 else a.index[side]
        out.foot[side] = line(a.foot[side], b.foot[side])
    return out


def idle(t):
    p, breath = Pose(), math.sin(2 * math.pi * t / 3)
    p.lift = 0.004 * breath - 0.006
    p.chest = turn(x=-1.2 * breath)
    p.head = turn(x=0.8 * breath, z=2.0 * math.sin(2 * math.pi * t / 3 + 1))
    for side in ("left", "right"):
        p.arm[side] = Pose.rest_arm(swing=1.5 * breath, bend=15, out=0.27 + 0.012 * breath)
    return p


def gait(t, period, stance, ahead, behind, height, kick, toe):
    """The ankle path of both feet at time t: linear while planted, an arc while it swings."""
    feet = {}
    for side, offset in (("left", 0.0), ("right", 0.5)):
        phase = (t / period + offset) % 1
        if phase < stance:
            k = phase / stance
            pitch = 16 * (1 - smooth(0, 0.22, k)) - toe * smooth(0.6, 1, k)
            feet[side] = (
                -0.09,
                ahead - (ahead + behind) * k,
                0.10 * smooth(0.6, 1, k) * toe / 35,
                pitch,
            )
        else:
            k = (phase - stance) / (1 - stance)
            forward = -behind + (ahead + behind) * smooth(-0.05, 1, k)
            up = (
                height * math.sin(math.pi * k)
                + kick * math.sin(math.pi * clamp(k * 1.7))
                + 0.10 * (toe / 35) * (1 - smooth(0, 0.35, k))
            )
            feet[side] = (
                -0.09,
                forward,
                up,
                -toe * (1 - smooth(0, 0.6, k)) + 16 * smooth(0.6, 1, k),
            )
    return feet


def walk(t):
    p, period = Pose(), 1.0
    w = 2 * math.pi * t / period
    p.foot = gait(t, period, 0.53, 0.52, 0.52, 0.07, 0.05, 30)
    p.lift = -0.085 - 0.055 * math.cos(2 * w)
    p.lean, p.spine = turn(z=-5 * math.cos(w), y=2 * math.sin(w)), turn(x=3)
    p.chest, p.head = turn(x=3, z=7 * math.cos(w)), turn(x=1)
    for side, s in (("left", -1), ("right", 1)):
        swing = s * 30 * math.cos(w)
        p.arm[side] = Pose.rest_arm(
            swing=swing, bend=30 + 30 * clamp(swing / 30, -0.6, 1), out=0.22
        )
        p.fist[side] = 0.2 + 0.8 * smooth(-0.3, 0.6, swing / 30)
    return p


def run(t):
    p, period = Pose(), 0.66
    w = 2 * math.pi * t / period
    p.foot = gait(t, period, 0.36, 0.62, 0.92, 0.10, 0.36, 56)
    p.lift = -0.04 - 0.06 * math.cos(2 * w - 1.2)
    p.lean, p.spine = turn(x=11, z=-8 * math.cos(w)), turn(x=16)
    p.chest, p.head = turn(x=20, z=12 * math.cos(w)), turn(x=8)
    for side, s in (("left", -1), ("right", 1)):
        swing = s * 58 * math.cos(w) - 8
        a, b = math.radians(swing), math.radians(swing + 88)
        p.arm[side] = ((0.3, math.sin(a), -math.cos(a)), (-0.05, math.sin(b), -math.cos(b)))
        p.fist[side] = 1.0
    return p


def crouch(depth=0.24):
    p = Pose()
    p.lift, p.shift, p.lean, p.spine = -depth, -0.10, turn(x=16), turn(x=26)
    p.chest, p.head = turn(x=30), turn(x=8)
    for side in ("left", "right"):
        p.arm[side], p.fist[side] = ((0.3, -0.75, -0.7), (0.15, -0.35, -0.95)), 0.8
    return p


def airborne(height):
    p = Pose()
    p.lift, p.lean, p.spine, p.chest, p.head = height, turn(x=4), turn(x=6), turn(x=4), turn(x=-3)
    for side in ("left", "right"):
        p.arm[side], p.fist[side] = ((0.80, 0.05, -0.60), (0.72, 0.42, 0.42)), 1.0
        p.roll[side] = 70
    p.foot = {"left": (0.03, -0.12, height, -32), "right": (0.03, -0.18, height, -32)}
    return p


def jump(t):
    if t < 0.24:
        return mixed(idle(0), crouch(), smooth(0, 0.24, t))
    if t < 0.86:
        k = (t - 0.24) / 0.62
        height = 0.36 * 4 * k * (1 - k)
        tucked = mixed(crouch(), airborne(height), smooth(0, 0.3, k))
        pose = mixed(tucked, crouch(0.2), smooth(0.72, 1, k))
        pose.lift = height + (-0.24 * (1 - smooth(0, 0.22, k)) - 0.2 * smooth(0.8, 1, k))
        for side in ("left", "right"):
            out, front, _up, pitch = pose.foot[side]
            tuck = 0.5 * smooth(0.05, 0.4, k) * (1 - smooth(0.6, 1, k))
            pose.foot[side] = (out, front, height + tuck, pitch)
        return pose
    return mixed(crouch(0.2), idle(0), smooth(0.86, 1.15, t))


def seated():
    p = Pose()
    p.lift, p.shift, p.spine, p.chest = SIT, -0.32, turn(x=2), turn(x=3)
    p.foot = {"left": (0.0, 0.10, 0, 0), "right": (0.0, 0.10, 0, 0)}
    for side in ("left", "right"):
        p.arm[side], p.fist[side] = ((0.24, 0.36, -0.9), (-0.10, 0.93, -0.30)), 0.12
    p.lap = 1.0
    return p


SIT = -0.44  # set per body: the seat is at knee height


def sit(t):
    k = smooth(0, 0.9, t)
    pose = mixed(idle(0), seated(), k)
    lean = math.sin(math.pi * k)
    pose.spine, pose.chest = turn(x=18 * lean + 2), turn(x=22 * lean + 3)
    return pose


def point(t, side="left"):
    aim, s = Pose(), 1 if side == "left" else -1
    aim.arm[side], aim.fist[side], aim.index[side] = (
        ((0.95, 0.24, 0.02), (0.96, 0.2, 0.12)),
        1.0,
        0.0,
    )
    aim.roll[side] = 50
    aim.chest, aim.head = turn(z=8 * s), turn(z=22 * s)
    return mixed(idle(0), aim, smooth(0, 0.45, t))


def point_right(t):
    return point(t, "right")


def wave(t):
    p, swing = idle(t), math.sin(2 * math.pi * t / 0.6)
    p.arm["left"], p.fist["left"] = ((0.86, 0.18, 0.30), (0.22 + 0.34 * swing, 0.12, 0.9)), 0.0
    p.head = turn(z=8, y=3)
    return p


def look(t):
    p, yaw = idle(t), math.sin(2 * math.pi * t / 2.4)
    p.head, p.chest = turn(z=38 * yaw), turn(z=9 * yaw)
    return p


def talk(t):
    p, a = idle(t), 2 * math.pi * t / 2
    for side, offset in (("left", 0.0), ("right", 1.9)):
        beat = 0.5 + 0.5 * math.sin(2 * a + offset)
        p.arm[side] = ((0.30, 0.18, -0.93), (0.22 + 0.16 * beat, 0.85, -0.35 + 0.5 * beat))
        p.fist[side] = 0.25
    p.head = turn(x=4 * math.sin(3 * a), z=6 * math.sin(a))
    return p


def fall(t):
    k = smooth(0, 0.8, t) ** 1.5
    down = Pose()
    down.planted = False
    down.lift, down.shift, down.lean = LIE, -0.25, turn(x=-88)
    for side in ("left", "right"):
        down.arm[side] = ((0.85, 0.05, -0.45), (0.8, 0.15, -0.5))
    down.head = turn(x=8)
    pose = mixed(idle(0), down, k)
    pose.planted = False
    return pose


LIE = -0.85


def carry(t):
    p = idle(t)
    for side in ("left", "right"):
        p.arm[side], p.fist[side] = ((0.24, 0.12, -0.95), (-0.08, 0.96, 0.10)), 0.3
    return p


# name: (function, seconds, key frames per second). A clip that ends on another pose than it
# started from is held by the renderer; the others loop.
CLIPS = {
    "idle": (idle, 3.0, 5),
    "walk": (walk, 1.0, 20),
    "run": (run, 0.66, 30),
    "jump": (jump, 1.15, 20),
    "sit": (sit, 0.9, 12),
    "point": (point, 0.45, 15),
    "point-right": (point_right, 0.45, 15),
    "wave": (wave, 3.0, 12),
    "look": (look, 12.0, 5),
    "talk": (talk, 6.0, 8),
    "fall": (fall, 0.8, 15),
    "carry": (carry, 3.0, 5),
}


def flat_hand(s):
    """The rotation that lays a hanging hand palm down with the fingers to the front."""
    rest = Matrix(((0, 0, -1), (-s, 0, 0), (0, s, 0))).transposed()
    ahead, palm = direction(0, -1, -0.12), direction(0, 0.12, -1)
    return (Matrix((ahead, palm, ahead.cross(palm))).transposed() @ rest.inverted()).to_quaternion()


def bent(start, goal, a, b, pole):
    """Directions of a two-bone chain that reaches the goal with its joint towards the pole."""
    reach = goal - start
    d = min(reach.length, (a + b) * 0.999)
    aim = reach.normalized()
    bend = math.acos(clamp((a * a + d * d - b * b) / (2 * a * d), -1, 1))
    pole = (pole - aim * pole.dot(aim)).normalized()
    first = aim * math.cos(bend) + pole * math.sin(bend)
    return first, (aim * d - first * a).normalized()


def solve(pose, at, leg):
    """World rotation of every bone and the hips offset, for one pose."""
    pos = {name: p for name, (_, p) in at.items()}
    rot = {"hips": pose.lean}
    offset = Vector((0, -pose.shift * leg, pose.lift * leg))
    rot["spine"] = pose.lean.slerp(pose.spine @ pose.lean, 1) if not pose.planted else pose.spine
    base = pose.lean if not pose.planted else turn()
    rot["spine"], rot["chest"] = base @ pose.spine, base @ pose.chest
    rot["neck"] = rot["chest"].slerp(base @ pose.head, 0.5)
    rot["head"] = base @ pose.head
    body = Quaternion(UP, pose.chest.to_euler("ZYX").z) if pose.planted else base
    for side, _, s in SIDES:
        upper, lower = (body @ direction(s * d[0], -d[1], d[2]) for d in pose.arm[side])
        up_rest = pos[f"{side}LowerArm"] - pos[f"{side}UpperArm"]
        low_rest = pos[f"{side}Hand"] - pos[f"{side}LowerArm"]
        if pose.lap:

            def placed(name, parent):
                """Where the torso carries a joint in this pose."""
                return (
                    placed(parent, at[parent][0]) + rot[parent] @ (pos[name] - pos[parent])
                    if parent
                    else pos[name] + offset
                )

            shoulder = placed(f"{side}UpperArm", "chest")
            lap = (
                placed("hips", None)
                + (pos[f"{side}UpperLeg"] - pos["hips"])
                + Vector((s * 0.03 * leg, -0.30 * leg, 0.155 * leg))
            )
            on_lap = bent(
                shoulder, lap, up_rest.length, low_rest.length, Vector((s * 0.7, 1, -0.2))
            )
            upper, lower = (
                u.lerp(v, pose.lap).normalized()
                for u, v in zip((upper, lower), on_lap, strict=True)
            )
        rot[f"{side}UpperArm"] = up_rest.rotation_difference(upper)
        # The forearm bends from the upper arm it hangs on, so the elbow never twists over.
        carried = rot[f"{side}UpperArm"] @ low_rest
        rot[f"{side}LowerArm"] = carried.rotation_difference(lower) @ rot[f"{side}UpperArm"]
        hand = rot[f"{side}LowerArm"]
        fist = pose.fist[side]
        # A relaxed hand hangs; a fist and a pointing hand stay in line with the forearm.
        if pose.planted:
            hand = hand.slerp(
                rot["chest"], 0.45 * (1 - smooth(0.15, 0.5, fist)) * clamp(-2 * lower.z - 1)
            )
        # Rolled about the forearm: 0 keeps the palm to the body, 90 shows it to the front.
        hand = Quaternion(lower, math.radians(-s * pose.roll[side])) @ hand
        if pose.lap:
            hand = hand.slerp(flat_hand(s), pose.lap)
        rot[f"{side}Hand"] = hand
        curl = lambda k, a: hand @ Quaternion((0, 1, 0), math.radians(s * a * k))  # noqa: B023, E731
        index = fist if pose.index[side] is None else pose.index[side]
        rot[f"{side}FingersProximal"], rot[f"{side}FingersDistal"] = curl(fist, 88), curl(fist, 188)
        straight = -14 if pose.index[side] == 0 else 0
        rot[f"{side}IndexProximal"] = curl(index, 78) @ Quaternion(
            (0, 1, 0), math.radians(s * straight)
        )
        rot[f"{side}IndexDistal"] = curl(index, 172) @ Quaternion(
            (0, 1, 0), math.radians(s * straight * 2.4)
        )
        rot[f"{side}Thumb"] = (
            hand
            @ Quaternion((0, 1, 0), math.radians(s * 30 * fist))
            @ Quaternion((0, 0, 1), math.radians(-s * 25 * fist))
        )

        hip, knee, ankle = (pos[f"{side}{n}"] for n in ("UpperLeg", "LowerLeg", "Foot"))
        if not pose.planted:
            rot[f"{side}UpperLeg"] = rot[f"{side}LowerLeg"] = rot[f"{side}Foot"] = pose.lean
            continue
        out, front, up, pitch = pose.foot[side]
        start = pos["hips"] + offset + pose.lean @ (hip - pos["hips"])
        goal = ankle + Vector((s * out * leg, -front * leg, up * leg))
        a, b = (knee - hip).length, (ankle - knee).length
        # The knee opens to the front and slightly outwards.
        thigh, shin = bent(start, goal, a, b, Vector((s * 0.12, -1, 0.0)))
        rot[f"{side}UpperLeg"] = (knee - hip).rotation_difference(thigh)
        carried = rot[f"{side}UpperLeg"] @ (ankle - knee)
        rot[f"{side}LowerLeg"] = carried.rotation_difference(shin) @ rot[f"{side}UpperLeg"]
        rot[f"{side}Foot"] = Quaternion((1, 0, 0), math.radians(-pitch))
    return rot, offset


def animate(rig, at):
    global SIT, LIE
    hips, knee = at["hips"][1], at["leftLowerLeg"][1]
    leg = (at["leftUpperLeg"][1] - knee).length + (knee - at["leftFoot"][1]).length
    SIT = (knee.z + 0.02 - at["leftUpperLeg"][1].z) / leg
    LIE = (0.10 * leg / 0.7 - hips.z) / leg
    rest = {bone.name: bone.matrix_local.to_quaternion() for bone in rig.data.bones}
    rig.animation_data_create()
    for bone in rig.pose.bones:
        bone.rotation_mode = "QUATERNION"
    for name, (clip, seconds, rate) in CLIPS.items():
        action = bpy.data.actions.new(name)
        rig.animation_data.action = action
        count = max(2, round(seconds * rate))
        last = {}
        for i in range(count + 1):
            t = seconds * i / count
            rot, offset = solve(clip(t), at, leg)
            frame = t * FPS
            for bone, (parent, _) in at.items():
                above = rot[parent] if parent else Quaternion()
                q = rest[bone].inverted() @ above.inverted() @ rot[bone] @ rest[bone]
                if bone in last and last[bone].dot(q) < 0:
                    q.negate()
                last[bone] = q
                pose = rig.pose.bones[bone]
                pose.rotation_quaternion = q
                pose.keyframe_insert("rotation_quaternion", frame=frame)
            root = rig.pose.bones["hips"]
            root.location = rest["hips"].inverted() @ offset
            root.keyframe_insert("location", frame=frame)
        for curve in action.fcurves:
            for key in curve.keyframe_points:
                key.interpolation = "LINEAR"
        track = rig.animation_data.nla_tracks.new()
        track.name = name
        track.strips.new(name, 0, action)
        rig.animation_data.action = None
    for bone in rig.pose.bones:
        bone.rotation_quaternion, bone.location = Quaternion(), Vector()


def main():
    static, params, out, blend = map(Path, sys.argv[sys.argv.index("--") + 1 :])
    p = json.loads(params.read_text())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.render.fps = FPS
    at = joints(p)
    body = build_mesh(static, p, at)
    rig = build_armature(at)
    body.parent = rig
    body.modifiers.new("Armature", "ARMATURE").object = rig
    animate(rig, at)
    bpy.ops.wm.save_as_mainfile(filepath=str(blend), compress=True)
    bpy.ops.export_scene.gltf(
        filepath=str(out),
        export_format="GLB",
        export_yup=True,
        export_skins=True,
        export_animations=True,
        export_animation_mode="NLA_TRACKS",
        export_force_sampling=False,
        export_optimize_animation_size=True,
        export_def_bones=False,
        export_morph=False,
        export_texcoords=False,
        export_vertex_color="NAME",
        export_vertex_color_name="Facet",
        export_all_vertex_colors=False,
        export_influence_nb=4,
        export_rest_position_armature=True,
        export_extras=False,
        export_cameras=False,
        export_lights=False,
    )


main()
