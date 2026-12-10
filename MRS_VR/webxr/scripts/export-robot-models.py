import argparse
import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import trimesh
import xacro
import xacro.substitution_args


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
            package, relative = reference.get("filename").removeprefix("package://").split("/", 1)
            path = packages[package] / relative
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
        "file": str(path.relative_to(WEBXR)),
        "bytes": path.stat().st_size,
        "triangles": sum(len(mesh.faces) for mesh in scene.geometry.values()),
        "vertices": sum(len(mesh.vertices) for mesh in scene.geometry.values()),
        "bounds_m": np.round(scene.bounds, 6).tolist(),
        "nodes": list(scene.graph.nodes),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--robot-triangles", type=int, default=72000)
    parser.add_argument("--gripper-triangles", type=int, default=4500)
    args = parser.parse_args()
    robot, packages = load_robot()
    joint_limits = {
        joint.get("name"): {key: float(joint.find("limit").get(key)) for key in ("lower", "upper")}
        for joint in robot.findall("joint")
        if joint.get("type") == "revolute"
        and joint.get("name").startswith(("openarmx_left_joint", "openarmx_right_joint"))
    }
    (WEBXR.parent / "config" / "robot-joint-limits.json").write_text(
        json.dumps(joint_limits, indent=2) + "\n"
    )
    transforms = link_transforms(robot)
    visuals = visual_meshes(robot, packages)
    output = WEBXR / "public" / "models"
    output.mkdir(parents=True, exist_ok=True)

    robot_parts = [part for parts in visuals.values() for part in parts]
    reduced = iter(simplify(robot_parts, args.robot_triangles))
    robot_scene = trimesh.Scene(base_frame="openflex_robot")
    robot_scene.metadata.update({
        "units": "meters", "up_axis": "Z", "pose": "URDF articulated model driven by joint feedback",
        "source": f"openarmx_integrated_description/{ENTRY}",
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
    robot_path = output / "openflex-robot.glb"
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
    gripper_path = output / "openflex-gripper.glb"
    gripper_path.write_bytes(gripper_scene.export(file_type="glb"))
    for path, scene in [(robot_path, robot_scene), (gripper_path, gripper_scene)]:
        print(json.dumps(stats(path, scene), ensure_ascii=False))


if __name__ == "__main__":
    main()
