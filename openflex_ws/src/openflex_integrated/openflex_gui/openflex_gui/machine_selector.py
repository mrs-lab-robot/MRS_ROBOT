"""Helpers for machine selectors backed by simulation machine profiles."""


def machine_profiles(store, *, roles=(), include_ids=()):
    profiles = store.load()
    if not roles and not include_ids:
        return profiles
    return {
        profile_id: profile
        for profile_id, profile in profiles.items()
        if profile.get("role") in roles or profile_id in include_ids
    }


def populate_machine_combo(combo, store, *, roles=(), include_ids=(), default_id=None):
    profiles = machine_profiles(store, roles=roles, include_ids=include_ids)
    combo.clear()
    for profile_id, profile in profiles.items():
        combo.addItem(profile["name"], profile_id)
    if default_id is not None:
        index = combo.findData(default_id)
        if index >= 0:
            combo.setCurrentIndex(index)
    return profiles


def selected_machine_profile(combo, store):
    return store.load().get(combo.currentData(), {})


def training_server_from_profile(profile):
    return {
        **profile,
        "remote_root": profile.get("dataset_root") or profile.get("model_root", ""),
        "environment": profile.get("environment", ""),
        "python": profile.get("python") or profile.get("lerobot_python", ""),
        "machine_profile": profile,
    }
