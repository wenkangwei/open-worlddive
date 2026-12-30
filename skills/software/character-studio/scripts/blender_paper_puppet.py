"""Build a 2.5D paper-puppet character in Blender from parts + parts.json and export GLB.

Run headless:
  blender --background --python scripts/blender_paper_puppet.py -- \
    --meta exports/paper/parts.json --out exports/paper/character.glb [--blend exports/paper/character.blend]

parts.json schema (paths for part files are relative to parts.json):
{
  "canvas": [1024, 1024],
  "pivots": {"root": [512, 1018], "torso": [512, 745], "head": [520, 495], ...},
  "nodes": [["Root", null, "root"], ["Body", "Root", "torso"], ["Head", "Body", "head"], ...],
  "planes": [["Torso_Mesh", "torso", "torso", 0.0, "Body"], ...],
  "parts": {"torso": {"file": "parts/torso.png", "x0": 306, "y0": 445, "x1": 761, "y1": 831}, ...}
}
"""
import argparse
import json
import os
import sys

try:
    import bpy
except Exception as exc:  # pragma: no cover - only runs inside Blender
    print("error: run this script with Blender --background --python:", exc, file=sys.stderr)
    raise SystemExit(2)


def parse_args():
    argv = sys.argv
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--meta", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--blend", default="")
    ap.add_argument("--scale", type=float, default=500.0, help="pixels per world unit")
    return ap.parse_args(argv)


def main():
    args = parse_args()
    meta_path = os.path.abspath(args.meta)
    meta_dir = os.path.dirname(meta_path)
    meta = json.load(open(meta_path, encoding="utf-8"))
    canvas = meta.get("canvas", [1024, 1024])
    W, H = float(canvas[0]), float(canvas[1])
    pivots = meta.get("pivots", {})
    parts = meta.get("parts", {})
    if "root" not in pivots:
        raise SystemExit("parts.json needs pivots.root")
    S = 1.0 / float(args.scale)
    root_px = pivots["root"]

    def w2(px, py):
        return ((px - root_px[0]) * S, (root_px[1] - py) * S)

    # clear scene
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for block in list(bpy.data.meshes):
        bpy.data.meshes.remove(block)
    for block in list(bpy.data.materials):
        bpy.data.materials.remove(block)

    def make_mat(name, img_path):
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(img_path)
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        bsdf.inputs["Roughness"].default_value = 1.0
        for attr, val in (("surface_render_method", "BLENDED"), ("blend_method", "BLEND")):
            try:
                setattr(mat, attr, val)
            except Exception:
                pass
        try:
            mat.use_backface_culling = False
        except Exception:
            pass
        return mat

    node_objs = {}
    node_world = {}
    # create empties; allow parent defined later by two passes
    for spec in meta.get("nodes", []):
        if isinstance(spec, dict):
            name, parent, key = spec["name"], spec.get("parent"), spec["pivot"]
        else:
            name, parent, key = spec[0], spec[1], spec[2]
        if key not in pivots:
            raise SystemExit(f"node {name}: pivot key {key!r} not found")
        px, py = pivots[key]
        wx, wz = w2(px, py)
        e = bpy.data.objects.new(name, None)
        bpy.context.collection.objects.link(e)
        e.empty_display_size = 0.05
        node_objs[name] = e
        node_world[name] = (wx, wz, parent)
    for name, e in node_objs.items():
        wx, wz, parent = node_world[name]
        if parent:
            if parent not in node_objs:
                raise SystemExit(f"node {name}: parent {parent!r} not defined")
            e.parent = node_objs[parent]
            pwx, pwz, _ = node_world[parent]
            e.location = (wx - pwx, 0.0, wz - pwz)
        else:
            e.location = (wx, 0.0, wz)

    for spec in meta.get("planes", []):
        if isinstance(spec, dict):
            obj_name, part_key, pivot_key, depth, parent = spec["name"], spec["part"], spec["pivot"], spec.get("depth", 0.0), spec.get("parent")
        else:
            obj_name, part_key, pivot_key, depth, parent = spec[0], spec[1], spec[2], spec[3], spec[4]
        if part_key not in parts:
            raise SystemExit(f"plane {obj_name}: part {part_key!r} not defined")
        p = parts[part_key]
        px, py = pivots[pivot_key]
        x0, y0, x1, y1 = p["x0"], p["y0"], p["x1"], p["y1"]
        lx0, lx1 = (x0 - px) * S, (x1 - px) * S
        zb, zt = (py - y1) * S, (py - y0) * S
        verts = [(lx0, 0, zb), (lx1, 0, zb), (lx1, 0, zt), (lx0, 0, zt)]
        faces = [(0, 1, 2, 3)]
        uvs = [(0, 0), (1, 0), (1, 1), (0, 1)]
        me = bpy.data.meshes.new(obj_name + "Mesh")
        me.from_pydata(verts, [], faces)
        me.update()
        uv = me.uv_layers.new(name="UVMap")
        for loop, uvc in zip(me.loops, uvs):
            uv.data[loop.index].uv = uvc
        ob = bpy.data.objects.new(obj_name, me)
        bpy.context.collection.objects.link(ob)
        if parent:
            if parent not in node_objs:
                raise SystemExit(f"plane {obj_name}: parent {parent!r} not defined")
            ob.parent = node_objs[parent]
        # local plane coords are relative to its pivot; offset by pivot relative to parent pivot
        if parent:
            parent_pivot_key = None
            for spec_n in meta.get("nodes", []):
                nm = spec_n["name"] if isinstance(spec_n, dict) else spec_n[0]
                if nm == parent:
                    parent_pivot_key = spec_n["pivot"] if isinstance(spec_n, dict) else spec_n[2]
                    break
            ppx, ppy = pivots[parent_pivot_key]
            pwx, pwz = w2(ppx, ppy)
            nwx, nwz = w2(px, py)
            ob.location = (nwx - pwx, depth, nwz - pwz)
        else:
            ob.location = (0.0, depth, 0.0)
        img_path = p.get("file") or os.path.join("parts", part_key + ".png")
        if not os.path.isabs(img_path):
            img_path = os.path.join(meta_dir, img_path)
        if not os.path.exists(img_path):
            raise SystemExit(f"missing part image: {img_path}")
        mat = make_mat(part_key, img_path)
        me.materials.append(mat)
        print("plane", obj_name, part_key, "depth", depth, "parent", parent)

    out = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if args.blend:
        bp = os.path.abspath(args.blend)
        os.makedirs(os.path.dirname(bp), exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=bp)
        print("saved blend", bp)
    bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", export_animations=False,
                              export_yup=True, export_apply=False, export_materials="EXPORT")
    print("exported", out, os.path.getsize(out))


if __name__ == "__main__":
    main()
