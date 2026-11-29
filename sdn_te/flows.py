"""Construction, consultation, vérification ADDED et suppression des règles OpenFlow 1.3."""

import time

from sdn_te.config import APP, HOSTS, PRIORITY, TABLE_ID, VERIFY_TIMEOUT_SEC, resolve_host


def _make_ipv4_rule(device_id: str, src_ip: str, dst_ip: str, out_port: int):
    """Construit une règle OpenFlow 1.3 IPv4 /32 -> OUTPUT (table 0, priorité 40000)."""
    return {
        "priority": PRIORITY,
        "timeout": 0,
        "isPermanent": True,
        "tableId": TABLE_ID,
        "deviceId": device_id,
        "treatment": {
            "instructions": [{"type": "OUTPUT", "port": str(out_port)}]
        },
        "selector": {
            "criteria": [
                {"type": "ETH_TYPE", "ethType": "0x0800"},
                {"type": "IPV4_SRC", "ip": f"{src_ip}/32"},
                {"type": "IPV4_DST", "ip": f"{dst_ip}/32"},
            ]
        },
    }


def build_rules(path, source: str, destination: str):
    """Construit les 6 règles permanentes (3 aller + 3 retour) pour une paire d'hôtes."""
    src = resolve_host(source)
    dst = resolve_host(destination)
    src_ip, dst_ip = HOSTS[src]["ip"], HOSTS[dst]["ip"]

    rules = [
        _make_ipv4_rule(hop["device"], src_ip, dst_ip, hop["out_port"])
        for hop in path["forward_hops"]
    ] + [
        _make_ipv4_rule(hop["device"], dst_ip, src_ip, hop["out_port"])
        for hop in path["return_hops"]
    ]
    if len(rules) != 6:
        raise ValueError(f"Nombre de règles attendu : 6, obtenu : {len(rules)}.")
    return rules


def get_app_flows(api):
    """Retourne uniquement les règles ONOS appartenant à APP (org.lab.atelier6)."""
    return [f for f in api.get("flows").get("flows", []) if f.get("appId") == APP]


def extract_flow_match_and_port(flow):
    """Extrait (ipv4_src, ipv4_dst, out_port) d'une règle retournée par ONOS."""
    src_ip, dst_ip, out_port = None, None, None
    for crit in flow.get("selector", {}).get("criteria", []):
        if crit.get("type") == "IPV4_SRC":
            src_ip = crit.get("ip")
        elif crit.get("type") == "IPV4_DST":
            dst_ip = crit.get("ip")
    for instr in flow.get("treatment", {}).get("instructions", []):
        if instr.get("type") == "OUTPUT":
            out_port = str(instr.get("port"))
            break
    return src_ip, dst_ip, out_port


def find_existing_pair_flows(app_flows, src: str, dst: str):
    """Détecte si la paire (src, dst) ou (dst, src) possède déjà des règles actives."""
    src_cidr = f"{HOSTS[src]['ip']}/32"
    dst_cidr = f"{HOSTS[dst]['ip']}/32"
    matching = []
    for flow in app_flows:
        if flow.get("state") in ("REMOVED", "PENDING_REMOVE"):
            continue
        f_src, f_dst, _ = extract_flow_match_and_port(flow)
        if (f_src == src_cidr and f_dst == dst_cidr) or (
            f_src == dst_cidr and f_dst == src_cidr
        ):
            matching.append(flow)
    return matching


def verify_flows_added(api, created_flows, timeout: float = VERIFY_TIMEOUT_SEC):
    """Attend et vérifie que chaque règle créée atteint l'état ADDED."""
    expected_ids = {(f["deviceId"], str(f["flowId"])) for f in created_flows}
    deadline = time.time() + timeout
    last_states = {}

    while True:
        by_key = {(f["deviceId"], str(f["id"])): f for f in get_app_flows(api)}
        last_states = {
            key: by_key[key].get("state", "MISSING") if key in by_key else "MISSING"
            for key in expected_ids
        }
        if all(state == "ADDED" for state in last_states.values()):
            return [by_key[key] for key in sorted(expected_ids)]
        if time.time() >= deadline:
            break
        time.sleep(0.3)

    raise RuntimeError(
        f"Toutes les règles ne sont pas passées à l'état ADDED en {timeout} s : {last_states}"
    )


def clear_app_flows(api, timeout: float = 5.0):
    """Supprime uniquement les règles de org.lab.atelier6 et retourne (supprimées, restantes)."""
    app_flows = get_app_flows(api)
    if not app_flows:
        return 0, 0

    for f in app_flows:
        api.delete_flow(f["deviceId"], f["id"])

    deadline = time.time() + timeout
    remaining = len(app_flows)
    while time.time() < deadline:
        remaining = len(get_app_flows(api))
        if remaining == 0:
            break
        time.sleep(0.25)
    return len(app_flows), remaining
