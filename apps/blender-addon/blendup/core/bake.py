"""Conventions de bake, indépendantes de Blender (desktop et extension)."""
from __future__ import annotations

import re
from contextlib import contextmanager

ROLE_KEY = "blendup_bake_role"
PAIR_KEY = "blendup_bake_pair"
PREVIEW_LAYERS_KEY = "blendup_preview_low_layers"
ASSET_KEY = "blendup_asset_root"
ROLES = {"LOW", "HIGH", "CAGE"}


def name_role(name: str) -> tuple[str, str]:
    # Blender's duplicate suffix permits several sources: Chair_HIGH.001, etc.
    value = re.sub(r"\.\d{3}$", "", name)
    match = re.match(r"^(.+?)[_. -](low|high|cage)$", value, re.IGNORECASE)
    return (match[1], match[2].upper()) if match else (name, "")


def object_role(obj) -> tuple[str, str]:
    role = str(obj.get(ROLE_KEY, "")).upper()
    pair = str(obj.get(PAIR_KEY, "")).strip()
    if role in ROLES and pair:
        return pair, role
    for collection in getattr(obj, "users_collection", ()):
        role = str(collection.get(ROLE_KEY, "")).upper()
        pair = str(collection.get(PAIR_KEY, "")).strip()
        if role in ROLES and pair:
            return pair, role
    return name_role(obj.name)


def bake_groups(objects) -> dict[str, dict]:
    meshes = [obj for obj in objects if obj.type == "MESH"]
    groups = {}
    for obj in meshes:
        key, role = object_role(obj)
        if role:
            group = groups.setdefault(key.casefold(), {"name": key, "LOW": [], "HIGH": [], "CAGE": []})
            group[role].append(obj)
    # Existing assets may use Plastron + Plastron_High without renaming the low.
    for obj in meshes:
        key, role = object_role(obj)
        group = groups.get(key.casefold())
        if not role and group and group["HIGH"]:
            group["LOW"].append(obj)
    return groups


def organize_selection(active, selected, groups):
    """Resolve an explicit selection while keeping an existing pair's roles."""
    active_key, active_role = object_role(active)
    matches = []
    for group in groups.values():
        members = set(group["LOW"] + group["HIGH"] + group["CAGE"])
        established = group["LOW"] or any(obj.get(PAIR_KEY) for obj in members)
        if members.intersection(selected) and (established or group["name"].casefold() == active_key.casefold()):
            matches.append((group, members))
    if len(matches) > 1:
        raise ValueError("La sélection contient plusieurs paires. Organise une paire à la fois.")
    if not matches:
        if active_role in {"HIGH", "CAGE"}:
            raise ValueError("Sélectionne le maillage LOW en dernier pour créer la paire.")
        return active_key, active, [obj for obj in selected if obj != active and object_role(obj)[1] != "CAGE"]

    group, members = matches[0]
    if len(group["LOW"]) > 1:
        raise ValueError(f"{group['name']} : choisis un seul LOW dans Assets de bake → Rôles.")
    if not group["LOW"] and active in members:
        raise ValueError(f"{group['name']} : choisis le LOW dans Assets de bake → Rôles.")
    low = group["LOW"][0] if group["LOW"] else active
    highs = group["HIGH"] + [obj for obj in selected if obj != low and obj not in members and object_role(obj)[1] != "CAGE"]
    return group["name"], low, highs


def bake_helpers(objects) -> set:
    groups = bake_groups(objects)
    return ({obj for obj in objects if obj.get(ASSET_KEY)} |
            {obj for group in groups.values() for role in ("HIGH", "CAGE") for obj in group[role]
             if group["LOW"] or str(obj.get(ROLE_KEY, "")).upper() in {"HIGH", "CAGE"}})


@contextmanager
def preview_low_visibility(context):
    """Expose LOWs hidden only by HIGH preview, restoring the editing display."""
    layer = context.view_layer
    lows = {obj for group in bake_groups(context.scene.objects).values() for obj in group["LOW"]}
    hidden = []
    eligible = set()
    try:
        for obj in layer.objects:
            if obj not in lows or layer.name not in obj.get(PREVIEW_LAYERS_KEY, ()):
                continue
            if obj.hide_get(view_layer=layer):
                hidden.append(obj)
                obj.hide_set(False, view_layer=layer)
            if obj.visible_get(view_layer=layer):
                eligible.add(obj)
        yield eligible
    finally:
        for obj in hidden:
            obj.hide_set(True, view_layer=layer)


def texture_stem(value: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip(" .")
    if not value:
        raise ValueError("Le groupe de bake doit avoir un nom.")
    return value
