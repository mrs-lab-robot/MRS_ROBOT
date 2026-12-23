import argparse
import hashlib
import json
import os
import tempfile
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import trimesh


WEBXR = Path(__file__).resolve().parents[1]
REPOSITORY = WEBXR.parents[1]
SOURCE = REPOSITORY / "openflex_ws" / "src"
ENTRY = "urdf/openarmx_integrated_robot.urdf.xacro"


def vector(value, default):
    return np.array([float(component) for component in (value or default).split()])


def origin(element):
    transform = np.eye(4)
    if element is not None:
        transform = trimesh.transformations.euler_matrix(
            *vector(element.get("rpy"), "0 0 0"), axes="sxyz"
        )
        transform[:3, 3] = vector(element.get("xyz"), "0 0 0")
    return transform


def load_robot():
    import xacro
    import xacro.substitution_args
    packages = {
        ET.parse(path).findtext("name"): path.parent
        for path in sorted(SOURCE.rglob("package.xml"))
    }
    xacro.substitution_args._eval_find = lambda name: str(packages[name])
    document = xacro.process_file(
        str(packages["openarmx_integrated_description"] / ENTRY),
        mappings={"use_fake_hardware": "true"},
    )
    return ET.fromstring(document.toxml()), packages


def link_transforms(robot):
    children = {joint.find("child").get("link") for joint in robot.findall("joint")}
    root = next(link.get("name") for link in robot.findall("link") if link.get("name") not in children)
    transforms = {root: np.eye(4)}
    pending = list(robot.findall("joint"))
    while pending:
        ready = [joint for joint in pending if joint.find("parent").get("link") in transforms]
        if not ready:
            raise ValueError("URDF joint tree is disconnected")
        for joint in ready:
            parent = joint.find("parent").get("link")
            child = joint.find("child").get("link")
            transforms[child] = transforms[parent] @ origin(joint.find("origin"))
            pending.remove(joint)
    return transforms


def material_color(mesh, visual, materials):
    material = visual.find("material")
    if material is not None:
        color = material.find("color")
        if color is None and material.get("name") in materials:
            color = materials[material.get("name")].find("color")
        if color is not None:
            return np.rint(vector(color.get("rgba"), "0.7 0.7 0.7 1") * 255).astype(np.uint8)
    source = getattr(mesh.visual, "material", None)
    if source is not None:
        factor = getattr(source, "baseColorFactor", None)
        if factor is not None:
            return np.array(factor, dtype=np.uint8)
    return np.array([180, 184, 190, 255], dtype=np.uint8)


def installed_packages():
    packages = {}
    # Overlay precedence follows the ROS environment used to read the URDF.
    for prefix in os.environ.get("AMENT_PREFIX_PATH", "").split(os.pathsep):
        if not prefix:
            continue
        share = Path(prefix) / "share"
        for manifest in share.glob("*/package.xml"):
            packages.setdefault(manifest.parent.name, manifest.parent)
    return packages


def mesh_path(filename, packages):
    if filename.startswith("file://"):
        return Path(filename.removeprefix("file://"))
    if filename.startswith("/"):
        return Path(filename)
    package, relative = filename.removeprefix("package://").split("/", 1)
    return packages[package] / relative


def runtime_manifest(robot, packages, urdf_bytes, args):
    # Name the immutable cache by the actual URDF, every visual mesh,
    # exporter implementation and simplification settings.
    digest = hashlib.sha256(urdf_bytes)
    digest.update(Path(__file__).read_bytes())
    digest.update((WEBXR / "scripts" / "optimize-assets.mjs").read_bytes())
    digest.update((WEBXR / "package-lock.json").read_bytes())
    digest.update(f"{args.robot_triangles}:{args.gripper_triangles}".encode())
    for filename in sorted({mesh.get("filename") for mesh in robot.findall("link/visual/geometry/mesh")}):
        digest.update(filename.encode())
        digest.update(hashlib.sha256(mesh_path(filename, packages).read_bytes()).digest())
    return {"source": "robot_description", "model_id": digest.hexdigest(),
            "urdf_sha256": hashlib.sha256(urdf_bytes).hexdigest(), "base_spacing_mm": 150}


def activate_runtime(cache, manifest):
    with tempfile.NamedTemporaryFile(mode="w", dir=cache, delete=False) as file:
        json.dump(manifest, file, indent=2)
        temporary = file.name
    os.replace(temporary, cache / "active.json")
    print(json.dumps(manifest, indent=2))


def visual_meshes(robot, packages):
    materials = {material.get("name"): material for material in robot.findall("material")}
    cache = {}
    meshes = {}
    for link in robot.findall("link"):
        parts = []
        for visual in link.findall("visual"):
            reference = visual.find("geometry/mesh")
            if reference is None:
                raise ValueError(f"Expected real visual mesh in {link.get('name')}")
            filename = reference.get("filename")
            path = mesh_path(filename, packages)
            if path not in cache:
                cache[path] = trimesh.load_scene(path, process=False)
            scene = cache[path]
            scale = np.diag([*vector(reference.get("scale"), "1 1 1"), 1])
            for node in scene.graph.nodes_geometry:
                mesh_transform, geometry = scene.graph[node]
                source = scene.geometry[geometry]
                mesh = trimesh.Trimesh(vertices=source.vertices.copy(), faces=source.faces.copy(), process=False)
                color = material_color(source, visual, materials)
                mesh.apply_transform(origin(visual.find("origin")) @ scale @ mesh_transform)
                mesh.merge_vertices()
                mesh.update_faces(mesh.unique_faces())
                mesh.update_faces(mesh.nondegenerate_faces())
                mesh.remove_unreferenced_vertices()
                parts.append((mesh, tuple(int(channel) for channel in color)))
        grouped = {}
        for mesh, color in parts:
            grouped.setdefault(color, []).append(mesh)
        meshes[link.get("name")] = [
            (trimesh.util.concatenate(group), color) for color, group in grouped.items()
        ]
    return meshes


SIMPLIFY = r"""
import { MeshoptSimplifier } from './node_modules/meshoptimizer/index.js';
let input = '';
for await (const chunk of process.stdin) input += chunk;
await MeshoptSimplifier.ready;
const results = JSON.parse(input).map(part => {
  const indices = new Uint32Array(part.faces);
  const vertices = new Float32Array(part.vertices);
  let output = indices;
  let error = 0;
  if (indices.length > part.target * 3) {
    [output, error] = MeshoptSimplifier.simplify(
      indices, vertices, 3, part.target * 3, 0.03, ['Permissive']);
  }
  return {faces: Array.from(output), error};
});
process.stdout.write(JSON.stringify(results));
"""


def simplify(parts, budget):
    weights = np.array([np.sqrt(mesh.area) for mesh, _ in parts])
    targets = np.maximum(64, np.floor((budget - 64 * len(parts)) * weights / weights.sum()).astype(int) + 64)
    payload = [
        {"vertices": mesh.vertices.ravel().tolist(), "faces": mesh.faces.ravel().tolist(), "target": int(target)}
        for (mesh, _), target in zip(parts, targets)
    ]
    result = subprocess.run(
        ["node", "--input-type=module", "-e", SIMPLIFY],
        input=json.dumps(payload), text=True, capture_output=True, cwd=WEBXR, check=True,
    )
    simplified = []
    for (mesh, color), output in zip(parts, json.loads(result.stdout)):
        reduced = trimesh.Trimesh(
            vertices=mesh.vertices.copy(), faces=np.array(output["faces"]).reshape(-1, 3), process=False
        )
        reduced.remove_unreferenced_vertices()
        reduced.visual = trimesh.visual.TextureVisuals(material=trimesh.visual.material.PBRMaterial(
            name="paint_" + "_".join(str(channel) for channel in color),
            baseColorFactor=np.array(color, dtype=np.uint8), metallicFactor=0.15,
            roughnessFactor=0.65, doubleSided=False,
        ))
        simplified.append(reduced)
    return simplified


def add_parts(scene, name, meshes, transform, parent=None):
    scene.graph.update(frame_to=name, frame_from=parent or scene.graph.base_frame, matrix=transform)
    for index, mesh in enumerate(meshes):
        scene.add_geometry(mesh, node_name=f"{name}_visual_{index}", geom_name=f"{name}_mesh_{index}", parent_node_name=name)


def stats(path, scene):
    return {
        "file": str(path.relative_to(WEBXR)) if path.is_relative_to(WEBXR) else str(path),
        "bytes": path.stat().st_size,
        "triangles": sum(len(mesh.faces) for mesh in scene.geometry.values()),
        "vertices": sum(len(mesh.vertices) for mesh in scene.geometry.values()),
        "bounds_m": np.round(scene.bounds, 6).tolist(),
        "nodes": list(scene.graph.nodes),
    }


def apply_immersive_l7r(robot, mesh_dir):
    """Create a display-only URDF variant; never mutate ROS source URDF or legacy assets."""
    mesh_dir = mesh_dir.resolve()
    manifest = json.loads((mesh_dir / "manifest.json").read_text())
    if (manifest.get("step_sha256") != "89128f832ad20570e76910a66084ca765733fc4e3b51ec8e569ac1d5c4565cb5"
            or manifest.get("units") != "mm" or manifest.get("mesh_frame") != "finger_link"):
        raise ValueError("L7R mesh manifest is not the verified STEP extraction")
    for side in ("left", "right"):
        path = mesh_dir / (side + "_finger.stl")
        if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["parts"][side]["sha256"]:
            raise ValueError(f"Unexpected {side} mesh checksum")
    joints = {joint.get("name"): joint for joint in robot.findall("joint")}
    by_child = {joint.find("child").get("link"): joint for joint in joints.values()}
    links = {link.get("name"): link for link in robot.findall("link")}
    for arm in ("left", "right"):
        prefix = f"openarmx_{arm}_"
        tcp = joints[prefix + "hand_tcp_joint"]
        if not np.allclose(vector(tcp.find("origin").get("xyz"), "0 0 0"), [0,0,.08]):
            raise ValueError("Unexpected TCP; do not change it as part of geometry update")
        for side, number, sign in (("right", 1, -1), ("left", 2, 1)):
            joint = joints[prefix + f"finger_joint{number}"]
            lim = joint.find("limit")
            if (joint.get("type") != "prismatic"
                    or not np.allclose(vector(joint.find("axis").get("xyz"), "0 0 0"), [0,sign,0])
                    or not np.allclose(vector(joint.find("origin").get("xyz"), "0 0 0"), [0,sign*.006,.015])
                    or not np.allclose([float(lim.get("lower")), float(lim.get("upper"))], [0,.044])):
                raise ValueError("Existing finger kinematics changed; review before export")
            link = links[prefix + side + "_finger"]
            # New geometry is already expressed in this link's local frame.
            # Use the same merged moving piece for visual/collision in this
            # offline display-only variant. Never deploy it to motion planning.
            for tag in ("visual", "collision"):
                elements = link.findall(tag)
                if len(elements) != 1:
                    raise ValueError(f"Unexpected {tag} count for {link.get('name')}")
                element = elements[0]
                pose = element.find("origin")
                if pose is None:
                    pose = ET.SubElement(element, "origin")
                pose.set("xyz", "0 0 0")
                pose.set("rpy", "0 0 0")
                mesh = element.find("geometry/mesh")
                mesh.set("filename", (mesh_dir / (side + "_finger.stl")).as_uri())
                mesh.set("scale", "0.001 0.001 0.001")
    # Keep the integrated robot's actual mounting geometry; no standalone
    # dual-arm product spacing is applied to this immersive variant.
    left, right = (by_child[f"{side}_link0_base"] for side in ("left", "right"))
    if left.find("parent").get("link") != right.find("parent").get("link"):
        raise ValueError("Arm base origins do not share a parent")
    a, b = (vector(j.find("origin").get("xyz"), "0 0 0") for j in (left, right))
    delta = a-b
    if not np.isclose(np.linalg.norm(delta), .15, atol=1e-6):
        raise ValueError("Unexpected original mounting separation")
    transforms = link_transforms(robot)
    bases = [transforms[f"openarmx_{side}_link0"][:3, 3] for side in ("left", "right")]
    if not np.isclose(np.linalg.norm(bases[0]-bases[1]), .15, atol=1e-4):
        raise ValueError("Runtime link0 separation is not 150 mm; check integrated model")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--robot-triangles", type=int, default=72000)
    parser.add_argument("--gripper-triangles", type=int, default=4500)
    parser.add_argument("--immersive-l7r", type=Path, metavar="MESH_DIR",
                        help="Export separate immersive-only L7R URDF and GLBs")
    parser.add_argument("--runtime-urdf", type=Path,
                        help="Use the running robot_description instead of source xacro")
    args = parser.parse_args()
    if args.runtime_urdf and not args.immersive_l7r:
        parser.error("--runtime-urdf requires --immersive-l7r")
    manifest = None
    staging = None
    if args.runtime_urdf:
        urdf_bytes = args.runtime_urdf.read_bytes()
        robot, packages = ET.fromstring(urdf_bytes), installed_packages()
    else:
        robot, packages = load_robot()
    immersive = args.immersive_l7r is not None
    if immersive:
        apply_immersive_l7r(robot, args.immersive_l7r)
        if args.runtime_urdf:
            cache = WEBXR.parent / ".runtime" / "f2-models"
            cache.mkdir(parents=True, exist_ok=True)
            manifest = runtime_manifest(robot, packages, urdf_bytes, args)
            destination = cache / manifest["model_id"]
            if all((destination / name).is_file() for name in (
                    "openflex-robot-immersive.glb", "openflex-gripper-immersive.glb")):
                activate_runtime(cache, manifest)
                print("F2 cache hit")
                return
            staging = tempfile.TemporaryDirectory(dir=cache)
        else:
            output_urdf = WEBXR.parent / ".runtime" / "openflex-robot-immersive.urdf"
            output_urdf.parent.mkdir(parents=True, exist_ok=True)
            ET.ElementTree(robot).write(output_urdf, encoding="utf-8", xml_declaration=True)
    joint_limits = {
        joint.get("name"): {key: float(joint.find("limit").get(key)) for key in ("lower", "upper")}
        for joint in robot.findall("joint")
        if joint.get("type") == "revolute"
        and joint.get("name").startswith(("openarmx_left_joint", "openarmx_right_joint"))
    }
    if not immersive:
        (WEBXR.parent / "config" / "robot-joint-limits.json").write_text(
            json.dumps(joint_limits, indent=2) + "\n"
        )
    transforms = link_transforms(robot)
    visuals = visual_meshes(robot, packages)
    output = Path(staging.name) if staging else WEBXR / "public" / "models"
    output.mkdir(parents=True, exist_ok=True)

    robot_parts = [part for parts in visuals.values() for part in parts]
    reduced = iter(simplify(robot_parts, args.robot_triangles))
    robot_scene = trimesh.Scene(base_frame="openflex_robot")
    robot_scene.metadata.update({
        "units": "meters", "up_axis": "Z", "pose": "URDF articulated model driven by joint feedback",
        "source": "robot_description" if manifest else f"openarmx_integrated_description/{ENTRY}",
    })
    parents = {joint.find("child").get("link"): joint for joint in robot.findall("joint")}
    kinematics = []
    for name, parts in visuals.items():
        joint = parents.get(name)
        local = origin(joint.find("origin")) if joint is not None else np.eye(4)
        parent = joint.find("parent").get("link") if joint is not None else None
        add_parts(robot_scene, name, [next(reduced) for _ in parts], local, parent)
        if joint is not None and joint.get("type") in {"revolute", "continuous", "prismatic"}:
            axis = joint.find("axis")
            record = {
                "name": joint.get("name"), "link": name, "type": joint.get("type"),
                "axis": vector(axis.get("xyz") if axis is not None else None, "1 0 0").tolist(),
            }
            mimic = joint.find("mimic")
            if mimic is not None:
                record["mimic"] = {
                    "joint": mimic.get("joint"),
                    "multiplier": float(mimic.get("multiplier", "1")),
                    "offset": float(mimic.get("offset", "0")),
                }
            kinematics.append(record)
    robot_scene.metadata["kinematics"] = kinematics
    robot_scene.metadata["urdf_base_link_ground_offset_m"] = float(-robot_scene.bounds[0, 2])
    ground = np.eye(4)
    ground[2, 3] = -robot_scene.bounds[0, 2]
    robot_scene.apply_transform(ground)
    if immersive:
        robot_scene.metadata["model_variant"] = "immersive-l7r-v1"
    robot_path = output / ("openflex-robot-immersive.glb" if immersive else "openflex-robot.glb")
    robot_path.write_bytes(robot_scene.export(file_type="glb"))

    names = {"base": "openarmx_left_hand", "left_finger": "openarmx_left_left_finger", "right_finger": "openarmx_left_right_finger"}
    gripper_parts = [part for link in names.values() for part in visuals[link]]
    reduced = iter(simplify(gripper_parts, args.gripper_triangles))
    gripper_scene = trimesh.Scene(base_frame="hand_tcp")
    gripper_scene.metadata.update({
        "units": "meters", "up_axis": "Z", "tool_forward_axis": "+Z",
        "tcp_in_hand_m": [0, 0, 0.08], "finger_joint_zero": True,
        "left_finger_travel_m": [0, 0.044, 0], "right_finger_travel_m": [0, -0.044, 0],
    })
    tcp_inverse = np.linalg.inv(transforms["openarmx_left_hand_tcp"])
    for name, link in names.items():
        parts = visuals[link]
        add_parts(gripper_scene, name, [next(reduced) for _ in parts], tcp_inverse @ transforms[link])
    if immersive:
        gripper_scene.metadata["model_variant"] = "immersive-l7r-v1"
    gripper_path = output / ("openflex-gripper-immersive.glb" if immersive else "openflex-gripper.glb")
    gripper_path.write_bytes(gripper_scene.export(file_type="glb"))
    for path, scene in [(robot_path, robot_scene), (gripper_path, gripper_scene)]:
        print(json.dumps(stats(path, scene), ensure_ascii=False))
    if manifest:
        # Exactly the same mesh optimization as the existing immersive GLBs.
        subprocess.run(["node", str(WEBXR / "scripts" / "optimize-assets.mjs"),
                        "--models-only", str(robot_path), str(gripper_path)],
                       cwd=WEBXR, check=True)
        # Publish the manifest only after both outputs are complete.
        destination.mkdir(parents=True, exist_ok=True)
        for path in (robot_path, gripper_path):
            os.replace(path, destination / path.name)
        activate_runtime(cache, manifest)
        staging.cleanup()


if __name__ == "__main__":
    main()
