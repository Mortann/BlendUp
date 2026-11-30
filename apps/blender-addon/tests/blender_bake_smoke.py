"""Real Cycles bake, state restoration, shader isolation and failure safety.

blender -b --factory-startup --python-exit-code 1 --python ... -- <addon-dir> <output-dir>
"""
from pathlib import Path
import json
import struct
import sys

import bpy

args = sys.argv[sys.argv.index("--") + 1:]
sys.path.insert(0, str(Path(args[0]).resolve()))
from blendup.blender_bake import BakeOptions, bake_pairs, discover_pairs, organize_pair
from blendup.blender_export import export_objects, export_scene
from blendup.core.bake import PAIR_KEY, ROLE_KEY

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.preferences.filepaths.file_preview_type = "NONE"
root = Path(args[1]).resolve()
root.mkdir(parents=True, exist_ok=True)

def plane(name, height):
    bpy.ops.mesh.primitive_plane_add(size=2, location=(0, 0, height))
    obj = bpy.context.object
    obj.name = name
    return obj

low = plane("Étagère", 0)
high = plane("Étagère_High", 0.01)
shared = bpy.data.materials.new("SharedArmor")
shared.use_nodes = True
shader = shared.node_tree.nodes.get("Principled BSDF")
shader.inputs["Base Color"].default_value = (0.8, 0.2, 0.1, 1)
shader.inputs["Roughness"].default_value = 0.35
shader.inputs["Metallic"].default_value = 0.75
low.data.materials.append(shared)
high.data.materials.append(shared)
other = plane("Helmet", 4)
other.data.materials.append(shared)
bpy.ops.object.select_all(action="DESELECT")
low.select_set(True)
high.select_set(True)
bpy.context.view_layer.objects.active = low
assert organize_pair(bpy.context) == "Étagère"
collection_count = len(bpy.data.collections)
assert organize_pair(bpy.context) == "Étagère"
assert len(bpy.data.collections) == collection_count
from blendup.scene_assets import asset_container
assert set(asset_container(bpy.context.scene, "Étagère").children) == {low, high}
assert {o.name for o in export_objects(bpy.context, False)} == {"Étagère", "Helmet"}
settings = (bpy.context.scene.render.engine, bpy.context.view_layer.objects.active, set(bpy.context.selected_objects))
counts = (len(bpy.data.scenes), len(bpy.data.objects), len(bpy.data.meshes))
links = len(shared.node_tree.links)
bpy.ops.wm.save_as_mainfile(filepath=str(root / "Étagère.blend"))
options = BakeOptions(resolution=256, channels=("NORMAL", "BASE_COLOR", "ROUGHNESS", "METALLIC"), samples=1)
# Hidden HIGH and a LOW with Solidify must bake the outer normals correctly.
solidify = low.modifiers.new("Armor thickness", "SOLIDIFY")
solidify.thickness = 0.05
high.hide_set(True)
settings = (bpy.context.scene.render.engine, bpy.context.view_layer.objects.active, set(bpy.context.selected_objects))
report = bake_pairs(bpy.context, discover_pairs(bpy.context, True), root / "textures", options)
assert high.hide_get() and solidify.show_viewport
assert len(report["files"]) == 4
assert all(Path(f["path"]).is_file() and Path(f["path"]).stat().st_size > 100 for f in report["files"])
assert (bpy.context.scene.render.engine, bpy.context.view_layer.objects.active, set(bpy.context.selected_objects)) == settings
high.hide_set(False)
assert (len(bpy.data.scenes), len(bpy.data.objects), len(bpy.data.meshes)) == counts
assert len(shared.node_tree.links) == links
assert high.active_material == other.active_material == shared
assert low.active_material != shared
tree = low.active_material.node_tree
assert tree.nodes["BlendUp_NormalMap"].outputs["Normal"].links[0].to_socket.name == "Normal"
for channel in options.channels:
    node = tree.nodes[f"BlendUp_{channel}"]
    assert node.image.colorspace_settings.name == ("sRGB" if channel == "BASE_COLOR" else "Non-Color")
    image = bpy.data.images.load(bpy.path.abspath(node.image.filepath), check_existing=False)
    pixel = tuple(image.pixels[(128 * 256 + 128) * 4: (128 * 256 + 128) * 4 + 3])
    if channel == "NORMAL":
        assert abs(pixel[0] - 0.5) < 0.02 and abs(pixel[1] - 0.5) < 0.02 and pixel[2] > 0.98, pixel
    elif channel == "ROUGHNESS":
        assert abs(pixel[0] - 0.35) < 0.02, pixel
    elif channel == "METALLIC":
        assert abs(pixel[0] - 0.75) < 0.02, pixel
    elif channel == "BASE_COLOR":
        assert pixel[0] > pixel[1] > pixel[2] > 0.05, pixel
    bpy.data.images.remove(image)

# With modifiers, glTF must use each object's material even on a shared mesh.
baked_material = low.active_material
mesh = low.data
sibling = low.copy()
sibling.name = "MaterialSibling"
del sibling[PAIR_KEY], sibling[ROLE_KEY]
bpy.context.scene.collection.objects.link(sibling)
sibling.location.x += 3
sibling_material = bpy.data.materials.new("SiblingMaterial")
sibling.material_slots[0].link, sibling.material_slots[0].material = "OBJECT", sibling_material
bpy.context.view_layer.update()
assert sibling in export_objects(bpy.context, False)
meshes_before = set(bpy.data.meshes)
output = root / "BakedMaterial.glb"
export_scene(output, "glb", apply_modifiers=True, animations=False)
with output.open("rb") as glb:
    _, _, _, length, _ = struct.unpack("<5I", glb.read(20))
    gltf = json.loads(glb.read(length))
exported = {node["name"]: gltf["materials"][gltf["meshes"][node["mesh"]]["primitives"][0]["material"]]
            for node in gltf["nodes"] if node.get("name") in {low.name, sibling.name}}
assert exported[low.name]["name"] == baked_material.name
assert "normalTexture" in exported[low.name]
pbr = exported[low.name]["pbrMetallicRoughness"]
assert "baseColorTexture" in pbr and "metallicRoughnessTexture" in pbr
assert exported[sibling.name]["name"] == sibling_material.name
assert low.data == sibling.data == mesh and set(bpy.data.meshes) == meshes_before
assert mesh.materials[0] == shared
assert low.material_slots[0].link == sibling.material_slots[0].link == "OBJECT"
assert low.active_material == baked_material and sibling.active_material == sibling_material
bpy.data.objects.remove(sibling, do_unlink=True)


# Bake the selected shader output of nested groups with a linked instance input.
def make_shader_group(name):
    group = bpy.data.node_groups.new(name, "ShaderNodeTree")
    group.interface.new_socket(name="Unused", in_out="OUTPUT", socket_type="NodeSocketShader")
    group.interface.new_socket(name="Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    group.interface.new_socket(name="Tint", in_out="INPUT", socket_type="NodeSocketColor")
    group.interface.new_socket(name="Roughness", in_out="INPUT", socket_type="NodeSocketFloat")
    return group, group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")


inner, inner_input, inner_output = make_shader_group("Bronze")
inner_shader = inner.nodes.new("ShaderNodeBsdfPrincipled")
inner_shader.inputs["Metallic"].default_value = 0.65
inner.links.new(inner_input.outputs["Tint"], inner_shader.inputs["Base Color"])
inner.links.new(inner_input.outputs["Roughness"], inner_shader.inputs["Roughness"])
inner.links.new(inner_shader.outputs["BSDF"], inner_output.inputs["Shader"])
outer, outer_input, outer_output = make_shader_group("Shield")
inner_instance = outer.nodes.new("ShaderNodeGroup")
inner_instance.node_tree = inner
outer.links.new(outer_input.outputs["Tint"], inner_instance.inputs["Tint"])
outer.links.new(outer_input.outputs["Roughness"], inner_instance.inputs["Roughness"])
outer.links.new(inner_instance.outputs["Shader"], outer_output.inputs["Shader"])
grouped = bpy.data.materials.new("GroupedShield")
grouped.use_nodes = True
tree = grouped.node_tree
outer_instance = tree.nodes.new("ShaderNodeGroup")
outer_instance.node_tree = outer
outer_instance.inputs["Roughness"].default_value = 0.4
tint = tree.nodes.new("ShaderNodeRGB")
tint.outputs[0].default_value = (0.05, 0.25, 0.85, 1)
reroute = tree.nodes.new("NodeReroute")
tree.links.new(tint.outputs[0], outer_instance.inputs["Tint"])
tree.links.new(outer_instance.outputs["Shader"], reroute.inputs[0])
tree.links.new(reroute.outputs[0], tree.nodes["Material Output"].inputs["Surface"])

high.active_material = grouped
groups_before = set(bpy.data.node_groups)
grouped_options = BakeOptions(resolution=256, channels=("BASE_COLOR", "ROUGHNESS", "METALLIC"), samples=1)
bake_pairs(bpy.context, discover_pairs(bpy.context), root / "grouped", grouped_options)
for channel in grouped_options.channels:
    baked = low.active_material.node_tree.nodes[f"BlendUp_{channel}"].image
    image = bpy.data.images.load(bpy.path.abspath(baked.filepath), check_existing=False)
    r, g, b = image.pixels[(128 * 256 + 128) * 4: (128 * 256 + 128) * 4 + 3]
    if channel == "BASE_COLOR":
        assert b > g > r > 0.01, (r, g, b)
    elif channel == "ROUGHNESS":
        assert abs(r - 0.4) < 0.02, (r, g, b)
    else:
        assert abs(r - 0.65) < 0.02, (r, g, b)
    bpy.data.images.remove(image)
assert set(bpy.data.node_groups) == groups_before
assert inner_output.inputs["Shader"].links[0].from_node == inner_shader
assert outer_output.inputs["Shader"].links[0].from_node == inner_instance
assert outer_instance.inputs["Tint"].links[0].from_node == tint
high.active_material = shared


# Re-bake backs up previous files rather than silently destroying them.
prior = Path(report["files"][0]["path"]).read_bytes()
# A HIGH excluded from the source View Layer must still evaluate for baking.
excluded_sources = bpy.data.collections.new("Excluded sources")
bpy.context.scene.collection.children.link(excluded_sources)
excluded_sources.objects.link(high)
[c.objects.unlink(high) for c in list(high.users_collection) if c != excluded_sources]
bpy.context.view_layer.update()
high_layer = bpy.context.view_layer.layer_collection.children[excluded_sources.name]
high_layer.exclude = True
high.hide_viewport = True
bake_pairs(bpy.context, discover_pairs(bpy.context), root / "textures", BakeOptions(resolution=256, samples=1))
assert high_layer.exclude and high.hide_viewport
high_layer.exclude = False
high.hide_viewport = False
bpy.context.view_layer.update()
assert any(p.read_bytes() == prior for p in (root / "textures/backups").rglob("*.png"))

from blendup.blender_uv import prepare_before_save
from blendup.core.uv_quality import UvPolicy
uv_before = [tuple(v.uv) for v in low.data.uv_layers.active.data]
matrix_before = low.matrix_world.copy()
warnings = prepare_before_save(UvPolicy.from_dict({"unwrapOnSave": True, "applyTransformsOnSave": True}))
assert any("bakés" in warning for warning in warnings)
assert [tuple(v.uv) for v in low.data.uv_layers.active.data] == uv_before
assert low.matrix_world == matrix_before

# Failure after NORMAL has already baked: no destination or LOW changes.
high_material = high.active_material
high.data.materials.clear()
non_principled = bpy.data.materials.new("EmissionOnly")
non_principled.use_nodes = True
nt = non_principled.node_tree
unsupported, _, unsupported_output = make_shader_group("Unsupported surface")
emission = unsupported.nodes.new("ShaderNodeEmission")
unsupported.links.new(emission.outputs[0], unsupported_output.inputs["Shader"])
unsupported_instance = nt.nodes.new("ShaderNodeGroup")
unsupported_instance.node_tree = unsupported
nt.links.new(unsupported_instance.outputs["Shader"], nt.nodes["Material Output"].inputs["Surface"])
high.data.materials.append(non_principled)
before = low.active_material
image_count, material_count = len(bpy.data.images), len(bpy.data.materials)
groups_before = set(bpy.data.node_groups)
try:
    bake_pairs(bpy.context, discover_pairs(bpy.context), root / "failed", options)
    raise AssertionError("Expected unsupported material error")
except ValueError as error:
    assert str(error).startswith("EmissionOnly · ") and "Principled" in str(error), error
assert low.active_material == before
assert not list((root / "failed").glob("*.png"))
assert (len(bpy.data.images), len(bpy.data.materials)) == (image_count, material_count)
assert set(bpy.data.node_groups) == groups_before
assert (len(bpy.data.scenes), len(bpy.data.objects), len(bpy.data.meshes)) == counts

print("BLENDUP_BAKE_SMOKE_OK")
