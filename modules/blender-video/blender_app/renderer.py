#!/usr/bin/env python3
"""Blender 4.x/5.x 3D EEVEE Broadcast Virtual Studio Renderer for EmTroLy."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import bpy


def _parse_blender_args() -> argparse.Namespace:
    argv = sys.argv
    argv = argv[argv.index("--") + 1 :] if "--" in argv else []
    ap = argparse.ArgumentParser(description="Blender 3D Studio Broadcast Renderer")
    ap.add_argument("--spec", default="", help="JSON render spec path")
    ap.add_argument("--input", default="", help="Optional direct input video/image path")
    ap.add_argument("--output", required=True, help="Output MP4 path")
    ap.add_argument("--duration", type=float, default=12.0)
    ap.add_argument("--width", type=int, default=1080)
    ap.add_argument("--height", type=int, default=1920)
    ap.add_argument("--fps", type=int, default=30)
    return ap.parse_args(argv)


def _make_principled_mat(
    name: str,
    base_rgba: tuple[float, float, float, float],
    *,
    metallic: float = 0.5,
    roughness: float = 0.25,
    emission_rgb: tuple[float, float, float] | None = None,
    emission_strength: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if getattr(mat, "node_tree", None) is None and hasattr(mat, "use_nodes"):
        mat.use_nodes = True
    nodes = mat.node_tree.nodes
    bsdf = nodes.get("Principled BSDF")
    if bsdf is None:
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = base_rgba
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if emission_rgb is not None and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (*emission_rgb, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emission_strength
    elif emission_rgb is not None and "Emission" in bsdf.inputs:
        bsdf.inputs["Emission"].default_value = (*emission_rgb, 1.0)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def _make_emission_mat(name: str, rgb: tuple[float, float, float], strength: float = 3.0) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    if getattr(mat, "node_tree", None) is None and hasattr(mat, "use_nodes"):
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (*rgb, 1.0)
    em.inputs["Strength"].default_value = strength
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _make_screen_texture_mat(
    name: str,
    media_paths: list[str],
    scene_switch_frames: list[int],
    total_frames: int,
    is_movie: bool,
) -> bpy.types.Material:
    """Create a 100% unlit, color-accurate Emission screen shader supporting video or multi-scene images."""
    mat = bpy.data.materials.new(name=name)
    if getattr(mat, "node_tree", None) is None and hasattr(mat, "use_nodes"):
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Strength"].default_value = 1.0

    valid_paths = [p for p in media_paths if p and Path(p).is_file()]
    if not valid_paths:
        em.inputs["Color"].default_value = (0.06, 0.14, 0.26, 1.0)
        nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
        return mat

    tex_nodes = []
    for idx, mp in enumerate(valid_paths):
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.extension = "EXTEND"
        img = bpy.data.images.load(str(Path(mp).resolve()), check_existing=True)
        tex.image = img
        if is_movie and idx == 0:
            img.source = "MOVIE"
            tex.image_user.use_auto_refresh = True
            tex.image_user.use_cyclic = True
            tex.image_user.frame_duration = max(total_frames, int(getattr(img, "frame_duration", 0) or total_frames))
            tex.image_user.frame_start = 1
            tex.image_user.frame_offset = 0
        tex_nodes.append(tex)

    if len(tex_nodes) == 1:
        nt.links.new(tex_nodes[0].outputs["Color"], em.inputs["Color"])
    else:
        cur_socket = tex_nodes[0].outputs["Color"]
        for idx in range(1, len(tex_nodes)):
            sw_frame = scene_switch_frames[min(idx - 1, len(scene_switch_frames) - 1)] if scene_switch_frames else (idx * total_frames // len(tex_nodes))
            mix = nt.nodes.new("ShaderNodeMix")
            mix.data_type = "RGBA"
            mix.blend_type = "MIX"
            fac_in = mix.inputs["Factor"]
            fac_in.default_value = 0.0
            fac_in.keyframe_insert(data_path="default_value", frame=max(1, sw_frame - 5))
            fac_in.default_value = 1.0
            fac_in.keyframe_insert(data_path="default_value", frame=min(total_frames, sw_frame + 5))
            nt.links.new(cur_socket, mix.inputs[6])
            nt.links.new(tex_nodes[idx].outputs["Color"], mix.inputs[7])
            cur_socket = mix.outputs[2]
        nt.links.new(cur_socket, em.inputs["Color"])

    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _create_uv_screen_plane(name: str, width: float, height: float, location: tuple[float, float, float]) -> bpy.types.Object:
    """Build a vertical XZ plane with clean 0..1 UVs facing -Y (camera)."""
    hw = width * 0.5
    hh = height * 0.5
    mesh = bpy.data.meshes.new(name + "_mesh")
    verts = [(-hw, 0.0, -hh), (hw, 0.0, -hh), (hw, 0.0, hh), (-hw, 0.0, hh)]
    faces = [(0, 1, 2, 3)]
    mesh.from_pydata(verts, [], faces)
    uv_layer = mesh.uv_layers.new(name="UVMap")
    uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    for loop_idx, uv in enumerate(uvs):
        uv_layer.data[loop_idx].uv = uv
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    bpy.context.collection.objects.link(obj)
    return obj


def _set_smooth_and_bevel(obj: bpy.types.Object, width: float = 0.035, segments: int = 3) -> None:
    bev = obj.modifiers.new(name="Bevel", type="BEVEL")
    bev.width = width
    bev.segments = segments
    for poly in obj.data.polygons:
        poly.use_smooth = True


def build_and_render_3d_studio(spec: dict) -> None:
    width = int(spec.get("width") or 1080)
    height = int(spec.get("height") or 1920)
    fps = int(spec.get("fps") or 30)
    duration = max(2.0, float(spec.get("duration") or 12.0))
    total_frames = max(30, int(round(duration * fps)))
    output_path = Path(spec["output"]).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    portrait = height > width

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.fps = fps
    scene.frame_start = 1
    scene.frame_end = total_frames
    scene.render.film_transparent = False

    if hasattr(scene, "eevee"):
        if hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = 8
        if hasattr(scene.eevee, "taa_samples"):
            scene.eevee.taa_samples = 8
        if hasattr(scene.eevee, "use_raytracing"):
            scene.eevee.use_raytracing = True

    try:
        avail_vt = {e.identifier for e in scene.view_settings.bl_rna.properties["view_transform"].enum_items}
        if "Standard" in avail_vt:
            scene.view_settings.view_transform = "Standard"
    except Exception:
        pass

    # World deep midnight gradient lighting
    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    if getattr(world, "node_tree", None) is None and hasattr(world, "use_nodes"):
        world.use_nodes = True
    bg_node = world.node_tree.nodes.get("Background")
    if bg_node:
        bg_node.inputs["Color"].default_value = (0.016, 0.032, 0.068, 1.0)
        bg_node.inputs["Strength"].default_value = 0.85

    # Materials
    floor_mat = _make_principled_mat("ObsidianFloor", (0.018, 0.030, 0.058, 1.0), metallic=0.74, roughness=0.14)
    wall_mat = _make_principled_mat("StudioWall", (0.014, 0.024, 0.048, 1.0), metallic=0.35, roughness=0.48)
    podium_mat = _make_principled_mat("TitaniumPodium", (0.045, 0.070, 0.120, 1.0), metallic=0.86, roughness=0.22)
    chassis_mat = _make_principled_mat("MonolithChassis", (0.035, 0.055, 0.095, 1.0), metallic=0.88, roughness=0.18)
    cyan_neon = _make_emission_mat("CyanNeon", (0.13, 0.83, 0.94), strength=4.2)
    gold_neon = _make_emission_mat("GoldNeon", (1.0, 0.82, 0.25), strength=4.0)
    violet_neon = _make_emission_mat("VioletNeon", (0.58, 0.42, 0.98), strength=3.4)

    # 1. Reflective Studio Floor + Back Cyclorama Wall
    bpy.ops.mesh.primitive_plane_add(size=32.0, location=(0.0, 1.5, 0.0))
    floor = bpy.context.active_object
    floor.name = "StudioFloor"
    floor.data.materials.append(floor_mat)

    bpy.ops.mesh.primitive_plane_add(size=30.0, location=(0.0, 7.2, 7.0), rotation=(math.radians(90), 0.0, 0.0))
    back_wall = bpy.context.active_object
    back_wall.name = "BackWall"
    back_wall.data.materials.append(wall_mat)

    # 2. Circular Broadcast Podium + Concentric Glowing Neon Rings
    bpy.ops.mesh.primitive_cylinder_add(vertices=72, radius=2.15, depth=0.12, location=(0.0, 0.2, 0.06))
    podium = bpy.context.active_object
    podium.name = "BroadcastPodium"
    _set_smooth_and_bevel(podium, width=0.02, segments=3)
    podium.data.materials.append(podium_mat)

    bpy.ops.mesh.primitive_torus_add(major_radius=2.18, minor_radius=0.024, major_segments=80, minor_segments=16, location=(0.0, 0.2, 0.12))
    ring_outer = bpy.context.active_object
    ring_outer.data.materials.append(cyan_neon)

    bpy.ops.mesh.primitive_torus_add(major_radius=1.55, minor_radius=0.018, major_segments=72, minor_segments=16, location=(0.0, 0.2, 0.13))
    ring_inner = bpy.context.active_object
    ring_inner.data.materials.append(gold_neon)

    # 3. Floating Beveled Titanium Cinema Monolith + Pedestal Struts + Live Screen
    scr_w = 1.72 if portrait else 2.88
    scr_h = 2.50 if portrait else 1.84
    scr_z = 2.14 if portrait else 1.74

    # Twin architectural titanium support struts anchoring monolith to podium
    ped_top = scr_z - scr_h * 0.5 + 0.05
    ped_h = max(0.25, ped_top - 0.12)
    for sx in (-0.46, 0.46):
        bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=0.048, depth=ped_h, location=(sx, 0.26, 0.12 + ped_h * 0.5))
        strut = bpy.context.active_object
        strut.name = f"MonolithStrut_{sx:+.2f}"
        _set_smooth_and_bevel(strut, width=0.008, segments=2)
        strut.data.materials.append(podium_mat)

        bpy.ops.mesh.primitive_torus_add(major_radius=0.068, minor_radius=0.010, major_segments=36, minor_segments=12, location=(sx, 0.26, 0.135))
        collar = bpy.context.active_object
        collar.data.materials.append(cyan_neon)

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.25, scr_z))
    chassis = bpy.context.active_object
    chassis.name = "CinemaChassis"
    chassis.scale = (scr_w + 0.18, 0.14, scr_h + 0.18)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    _set_smooth_and_bevel(chassis, width=0.036, segments=4)
    chassis.data.materials.append(chassis_mat)

    # Outer warm gold hairline trim & inner glowing cyan neon bezel around screen
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.23, scr_z))
    gold_trim = bpy.context.active_object
    gold_trim.name = "CinemaGoldTrim"
    gold_trim.scale = (scr_w + 0.205, 0.045, scr_h + 0.205)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    _set_smooth_and_bevel(gold_trim, width=0.014, segments=3)
    gold_trim.data.materials.append(_make_emission_mat("GoldTrimNeon", (1.0, 0.80, 0.28), strength=2.2))

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.185, scr_z))
    bezel = bpy.context.active_object
    bezel.name = "CinemaNeonBezel"
    bezel.scale = (scr_w + 0.052, 0.036, scr_h + 0.052)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    _set_smooth_and_bevel(bezel, width=0.012, segments=3)
    bezel.data.materials.append(cyan_neon)

    media_paths = list(spec.get("media_paths") or [])
    switch_frames = [int(x) for x in (spec.get("switch_frames") or [])]
    is_movie = bool(spec.get("is_movie"))
    screen_plane = _create_uv_screen_plane("CinemaScreen", scr_w, scr_h, (0.0, 0.160, scr_z))
    screen_mat = _make_screen_texture_mat("CinemaScreenMat", media_paths, switch_frames, total_frames, is_movie)
    screen_plane.data.materials.append(screen_mat)

    # Gentle floating hover animation on monolith group
    parent_empty = bpy.data.objects.new("MonolithRig", None)
    parent_empty.location = (0.0, 0.22, scr_z)
    bpy.context.collection.objects.link(parent_empty)
    for child in (chassis, gold_trim, bezel, screen_plane):
        child.location.x -= parent_empty.location.x
        child.location.y -= parent_empty.location.y
        child.location.z -= parent_empty.location.z
        child.parent = parent_empty

    for f_i in (1, total_frames // 2, total_frames):
        dz = 0.035 if f_i == (total_frames // 2) else 0.0
        ry = math.radians(1.5 if f_i == (total_frames // 2) else -1.1)
        parent_empty.location.z = scr_z + dz
        parent_empty.rotation_euler.z = ry
        parent_empty.keyframe_insert(data_path="location", index=2, frame=f_i)
        parent_empty.keyframe_insert(data_path="rotation_euler", index=2, frame=f_i)

    # 4. Animated 3D Volumetric KPI Data Pillars (Left & Right Flanks, flush neon caps)
    pillar_colors = [
        ((0.05, 0.22, 0.38, 1.0), cyan_neon, 0.56),
        ((0.05, 0.30, 0.28, 1.0), gold_neon, 0.88),
        ((0.18, 0.15, 0.06, 1.0), violet_neon, 1.22),
    ]
    base_x_left = -(scr_w * 0.5 + 0.32)
    base_x_right = scr_w * 0.5 + 0.32
    podium_top_z = 0.12
    for side_sign, base_x in ((-1, base_x_left), (1, base_x_right)):
        for p_idx, (p_rgba, cap_mat, target_h) in enumerate(pillar_colors):
            px = base_x + side_sign * (p_idx * 0.21)
            py = 0.34 + p_idx * 0.24
            p_mat = _make_principled_mat(f"PillarMat_{side_sign}_{p_idx}", p_rgba, metallic=0.84, roughness=0.15)
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(px, py, podium_top_z + target_h * 0.5))
            pil = bpy.context.active_object
            pil.scale = (0.145, 0.145, target_h)
            bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
            _set_smooth_and_bevel(pil, width=0.014, segments=2)
            pil.data.materials.append(p_mat)

            # Glowing neon top cap seated flush right on top of the pillar
            cap_thick = 0.026
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(px, py, podium_top_z + target_h + cap_thick * 0.5))
            cap = bpy.context.active_object
            cap.scale = (0.152, 0.152, cap_thick)
            bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
            _set_smooth_and_bevel(cap, width=0.005, segments=2)
            cap.data.materials.append(cap_mat)

            rise_start = max(1, 5 + p_idx * 9)
            rise_peak = min(total_frames, rise_start + int(fps * 0.90))
            init_frac = 0.12
            pil.scale.z = init_frac
            pil.location.z = podium_top_z + (target_h * init_frac) * 0.5
            pil.keyframe_insert(data_path="scale", index=2, frame=rise_start)
            pil.keyframe_insert(data_path="location", index=2, frame=rise_start)
            cap.location.z = podium_top_z + (target_h * init_frac) + cap_thick * 0.5
            cap.keyframe_insert(data_path="location", index=2, frame=rise_start)

            pil.scale.z = 1.0
            pil.location.z = podium_top_z + target_h * 0.5
            pil.keyframe_insert(data_path="scale", index=2, frame=rise_peak)
            pil.keyframe_insert(data_path="location", index=2, frame=rise_peak)
            cap.location.z = podium_top_z + target_h + cap_thick * 0.5
            cap.keyframe_insert(data_path="location", index=2, frame=rise_peak)

    # 5. Counter-Rotating 3D Gyroscopic Halo Rings Orbiting Strictly Behind Monolith + Architectural Wall Columns
    halo_z = scr_z + (0.10 if portrait else 0.06)
    halo_y = 2.25
    halo_r1 = 1.68 if portrait else 2.10
    halo_r2 = 1.46 if portrait else 1.86
    bpy.ops.mesh.primitive_torus_add(major_radius=halo_r1, minor_radius=0.016, major_segments=80, minor_segments=14, location=(0.0, halo_y, halo_z))
    halo1 = bpy.context.active_object
    halo1.rotation_euler = (math.radians(68), math.radians(22), 0.0)
    halo1.data.materials.append(cyan_neon)
    halo1.keyframe_insert(data_path="rotation_euler", frame=1)
    halo1.rotation_euler.z = math.radians(210)
    halo1.keyframe_insert(data_path="rotation_euler", frame=total_frames)

    bpy.ops.mesh.primitive_torus_add(major_radius=halo_r2, minor_radius=0.013, major_segments=72, minor_segments=14, location=(0.0, halo_y, halo_z))
    halo2 = bpy.context.active_object
    halo2.rotation_euler = (math.radians(112), math.radians(-26), 0.0)
    halo2.data.materials.append(gold_neon)
    halo2.keyframe_insert(data_path="rotation_euler", frame=1)
    halo2.rotation_euler.z = math.radians(-190)
    halo2.keyframe_insert(data_path="rotation_euler", frame=total_frames)

    # Architectural vertical neon light strips on the studio back cyclorama wall + 3D metallic polyhedra
    soft_cyan = _make_emission_mat("WallCyanStrip", (0.10, 0.68, 0.90), strength=1.8)
    soft_gold = _make_emission_mat("WallGoldStrip", (0.95, 0.74, 0.24), strength=1.6)
    for w_idx, wx in enumerate((-2.35, -1.45, 1.45, 2.35)):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(wx, 6.85, 2.55))
        strip = bpy.context.active_object
        strip.scale = (0.032, 0.032, 4.4)
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        strip.data.materials.append(soft_cyan if w_idx % 2 == 0 else soft_gold)

    gem_mat = _make_principled_mat("TitaniumGem", (0.12, 0.24, 0.42, 1.0), metallic=0.94, roughness=0.10, emission_rgb=(0.12, 0.72, 0.92), emission_strength=0.35)
    gem_positions = [(-1.38, 1.65, 1.55), (1.42, 1.75, 1.85), (-1.28, 1.95, 3.05), (1.32, 1.85, 3.15)]
    for g_idx, (gx, gy, gz) in enumerate(gem_positions):
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=0.085, location=(gx, gy, gz))
        gem = bpy.context.active_object
        gem.data.materials.append(gem_mat)
        gem.rotation_euler = (0.3 * g_idx, 0.5 * g_idx, 0.0)
        gem.keyframe_insert(data_path="rotation_euler", frame=1)
        gem.rotation_euler.z = math.radians(160 if g_idx % 2 == 0 else -160)
        gem.keyframe_insert(data_path="rotation_euler", frame=total_frames)

    # 6. 3-Point Studio Area Lighting
    lights = [
        ("KeyLight", (-3.2, -3.4, 4.6), (math.radians(52), 0.0, math.radians(-36)), (1.0, 0.96, 0.90), 520.0, 3.2),
        ("CyanRimLight", (3.6, 1.8, 3.8), (math.radians(65), 0.0, math.radians(125)), (0.18, 0.85, 1.0), 460.0, 2.8),
        ("BlueFillLight", (2.6, -4.0, 2.6), (math.radians(72), 0.0, math.radians(32)), (0.32, 0.56, 1.0), 260.0, 3.4),
    ]
    for l_name, l_loc, l_rot, l_col, l_energy, l_size in lights:
        bpy.ops.object.light_add(type="AREA", location=l_loc, rotation=l_rot)
        lt = bpy.context.active_object
        lt.name = l_name
        lt.data.color = l_col
        lt.data.energy = l_energy
        lt.data.size = l_size

    # 7. Smooth 3-Act Cinematic Camera Rig (Tracked to Stage Target)
    target = bpy.data.objects.new("CameraTarget", None)
    target.location = (0.0, 0.18, (scr_z + 0.12) if portrait else scr_z)
    bpy.context.collection.objects.link(target)

    cam_dist = -6.75 if portrait else -5.65
    cam_z = 2.22 if portrait else 1.78
    bpy.ops.object.camera_add(location=(-0.36, cam_dist - 0.35, cam_z - 0.08))
    cam = bpy.context.active_object
    cam.name = "StudioCamera"
    cam.data.lens = 42.0 if portrait else 38.0
    scene.camera = cam

    track = cam.constraints.new(type="TRACK_TO")
    track.target = target
    track.track_axis = "TRACK_NEGATIVE_Z"
    track.up_axis = "UP_Y"

    f_mid1 = max(2, int(total_frames * 0.36))
    f_mid2 = max(f_mid1 + 2, int(total_frames * 0.72))
    cam_keyframes = [
        (1, (-0.36, cam_dist - 0.32, cam_z - 0.06)),
        (f_mid1, (0.04, cam_dist + 0.22, cam_z + 0.06)),
        (f_mid2, (0.42, cam_dist + 0.08, cam_z + 0.12)),
        (total_frames, (0.0, cam_dist - 0.10, cam_z + 0.02)),
    ]
    for kf, loc in cam_keyframes:
        cam.location = loc
        cam.keyframe_insert(data_path="location", frame=kf)

    # Output high-bitrate H.264 MP4 from Blender EEVEE (Blender 4.x & 5.x compatible)
    if hasattr(scene.render.image_settings, "media_type"):
        scene.render.image_settings.media_type = "VIDEO"
    scene.render.image_settings.file_format = "FFMPEG"
    scene.render.ffmpeg.format = "MPEG4"
    scene.render.ffmpeg.codec = "H264"
    if hasattr(scene.render.ffmpeg, "constant_rate_factor"):
        scene.render.ffmpeg.constant_rate_factor = "HIGH"
    if hasattr(scene.render.ffmpeg, "ffmpeg_preset"):
        scene.render.ffmpeg.ffmpeg_preset = "GOOD"
    scene.render.ffmpeg.audio_codec = "NONE"
    scene.render.filepath = str(output_path)

    blend_save = Path(spec.get("blend_file") or output_path.with_suffix(".blend")).resolve()
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_save))
    bpy.ops.render.render(animation=True)


def main() -> None:
    args = _parse_blender_args()
    if args.spec and Path(args.spec).is_file():
        spec = json.loads(Path(args.spec).read_text(encoding="utf-8-sig"))
        spec.setdefault("output", args.output)
    else:
        in_p = str(Path(args.input).resolve()) if args.input else ""
        is_vid = Path(in_p).suffix.lower() in {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
        spec = {
            "output": args.output,
            "duration": args.duration,
            "width": args.width,
            "height": args.height,
            "fps": args.fps,
            "media_paths": [in_p] if in_p else [],
            "switch_frames": [],
            "is_movie": is_vid,
        }
    build_and_render_3d_studio(spec)


if __name__ == "__main__":
    main()
