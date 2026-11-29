"""Découverte des équipements OVS disponibles et reconstruction des chemins ACTIVE."""

from sdn_te.config import HOSTS, device_label, resolve_host, short_name, to_int_port


def get_available_devices(api):
    """Retourne (liste_devices, ensemble_dpids_disponibles) depuis ONOS GET /devices."""
    devices = api.get("devices").get("devices", [])
    available = {d["id"] for d in devices if d.get("available")}
    return devices, available


def _index_active_links(links, available_devices=None):
    """Construit {(src_dev, dst_dev): (src_port, dst_port)} à partir des liens ACTIVE."""
    link_list = links.get("links", []) if isinstance(links, dict) else list(links)
    directed = {}
    for link in link_list:
        if link.get("state") != "ACTIVE":
            continue
        src_ep = link.get("src", {})
        dst_ep = link.get("dst", {})
        u, v = src_ep.get("device"), dst_ep.get("device")
        p_u, p_v = to_int_port(src_ep.get("port")), to_int_port(dst_ep.get("port"))
        if not u or not v or u == v or p_u is None or p_v is None:
            continue
        if available_devices is not None and (
            u not in available_devices or v not in available_devices
        ):
            continue
        directed[(u, v)] = (p_u, p_v)
    return directed


def discover_paths(links, source: str, destination: str, available_devices=None):
    """
    Reconstruit les chemins bidirectionnels ACTIVE (via Spine 1 / Spine 2) entre
    `source` et `destination` en utilisant les ports découverts par l'API REST ONOS.
    """
    src = resolve_host(source)
    dst = resolve_host(destination)
    if src == dst:
        raise ValueError(f"La source et la destination doivent être différentes ({src}).")

    src_leaf = HOSTS[src]["leaf"]
    dst_leaf = HOSTS[dst]["leaf"]
    if available_devices is not None:
        if src_leaf not in available_devices or dst_leaf not in available_devices:
            return []

    directed = _index_active_links(links, available_devices=available_devices)
    neighbors = {v for (u, v) in directed if u == src_leaf}
    candidate_spines = sorted(
        sp
        for sp in neighbors
        if sp not in (src_leaf, dst_leaf)
        and (src_leaf, sp) in directed
        and (sp, src_leaf) in directed
        and (sp, dst_leaf) in directed
        and (dst_leaf, sp) in directed
    )

    paths = []
    for spine in candidate_spines:
        p_src_to_sp, p_sp_from_src = directed[(src_leaf, spine)]
        p_sp_to_src, p_src_from_sp = directed[(spine, src_leaf)]
        p_sp_to_dst, p_dst_from_sp = directed[(spine, dst_leaf)]
        p_dst_to_sp, p_sp_from_dst = directed[(dst_leaf, spine)]

        # Vérifie la cohérence bidirectionnelle de chaque lien physique
        if p_src_to_sp != p_src_from_sp or p_sp_from_src != p_sp_to_src:
            continue
        if p_sp_to_dst != p_sp_from_dst or p_dst_from_sp != p_dst_to_sp:
            continue

        paths.append(
            {
                "source": src,
                "destination": dst,
                "spine": spine,
                "spine_name": short_name(spine),
                "spine_label": device_label(spine),
                "forward_hops": [
                    {"device": src_leaf, "out_port": p_src_to_sp},
                    {"device": spine, "out_port": p_sp_to_dst},
                    {"device": dst_leaf, "out_port": HOSTS[dst]["access_port"]},
                ],
                "return_hops": [
                    {"device": dst_leaf, "out_port": p_dst_to_sp},
                    {"device": spine, "out_port": p_sp_to_src},
                    {"device": src_leaf, "out_port": HOSTS[src]["access_port"]},
                ],
                "monitored_ports": [
                    {"direction": "aller", "from": src_leaf, "to": spine, "device": src_leaf, "port": p_src_to_sp},
                    {"direction": "aller", "from": spine, "to": dst_leaf, "device": spine, "port": p_sp_to_dst},
                    {"direction": "retour", "from": dst_leaf, "to": spine, "device": dst_leaf, "port": p_dst_to_sp},
                    {"direction": "retour", "from": spine, "to": src_leaf, "device": spine, "port": p_sp_to_src},
                ],
            }
        )
    return paths
