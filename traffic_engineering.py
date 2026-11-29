#!/usr/bin/env python3
"""
Atelier 6 — Optimisation du routage Leaf-Spine (SDN / ONOS / OpenFlow 1.3)

Application Python qui :
  1. Découvre la topologie (switches OVS et liens ACTIVE) via l'API REST ONOS.
  2. Mesure la charge réelle des ports (bytesSent / durationSec sur 12 s).
  3. Choisit le chemin le moins chargé (ou Spine 1 en mode statique) pour une
     nouvelle paire d'hôtes, sans déplacer les communications déjà admises.
  4. Installe 6 règles OpenFlow 1.3 (3 aller + 3 retour), vérifie l'état ADDED
     et journalise chaque décision dans decisions.log.

Commandes disponibles :
  python traffic_engineering.py discover
  python traffic_engineering.py admit <src> <dst> --mode static|dynamic [--interval 12]
  python traffic_engineering.py status
  python traffic_engineering.py clear
"""

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

from onos_api import Onos

# --- Constantes imposées par le cahier des charges ---
APP = "org.lab.atelier6"
PRIORITY = 40000
TABLE_ID = 0
CAPACITY_MBPS = 10.0
TIE_TOLERANCE_MBPS = 0.05
DEFAULT_INTERVAL_SEC = 12.0
VERIFY_TIMEOUT_SEC = 6.0

LOG_FILE = Path(__file__).resolve().parent / "decisions.log"

SPINE_1 = "of:0000000000000001"
SPINE_2 = "of:0000000000000002"

# Association hôte <-> Leaf imposée par le cahier des charges (autoStaticArp)
HOSTS = {
    "h1": {
        "ip": "10.0.0.1",
        "mac": "00:00:00:00:00:01",
        "leaf": "of:0000000000000003",
        "access_port": 1,
    },
    "h2": {
        "ip": "10.0.0.2",
        "mac": "00:00:00:00:00:02",
        "leaf": "of:0000000000000004",
        "access_port": 1,
    },
    "h3": {
        "ip": "10.0.0.3",
        "mac": "00:00:00:00:00:03",
        "leaf": "of:0000000000000005",
        "access_port": 1,
    },
}

DEVICE_SHORT_NAMES = {
    "of:0000000000000001": "s1",
    "of:0000000000000002": "s2",
    "of:0000000000000003": "s3",
    "of:0000000000000004": "s4",
    "of:0000000000000005": "s5",
}

DEVICE_LABELS = {
    "of:0000000000000001": "s1 (Spine 1)",
    "of:0000000000000002": "s2 (Spine 2)",
    "of:0000000000000003": "s3 (Leaf 1 / h1)",
    "of:0000000000000004": "s4 (Leaf 2 / h2)",
    "of:0000000000000005": "s5 (Leaf 3 / h3)",
}


def device(n: int) -> str:
    """Construit l'identifiant DPID ONOS (ex. 1 -> 'of:0000000000000001')."""
    return f"of:{n:016x}"


def short_name(dev_id: str) -> str:
    """Retourne un nom court lisible pour un switch (ex. 's1')."""
    return DEVICE_SHORT_NAMES.get(dev_id, dev_id)


def device_label(dev_id: str) -> str:
    """Retourne le nom détaillé d'un switch (ex. 's1 (Spine 1)')."""
    return DEVICE_LABELS.get(dev_id, dev_id)


def resolve_host(name_or_ip: str) -> str:
    """Accepte un nom d'hôte ('h1') ou une adresse IP ('10.0.0.1') et retourne 'h1'."""
    token = name_or_ip.strip().lower()
    if token in HOSTS:
        return token
    for host_name, info in HOSTS.items():
        if info["ip"] == token:
            return host_name
    valid = ", ".join(f"{k} ({v['ip']})" for k, v in HOSTS.items())
    raise ValueError(f"Hôte inconnu '{name_or_ip}'. Hôtes valides : {valid}")


def host_from_ip(ip_cidr: str) -> str:
    """Retourne le nom d'hôte correspondant à '10.0.0.1/32' ou '10.0.0.1'."""
    ip = ip_cidr.split("/")[0]
    for host_name, info in HOSTS.items():
        if info["ip"] == ip:
            return host_name
    return ip_cidr


def _to_int_port(port_val):
    """Convertit un numéro de port ONOS ('2' ou 2) en entier, ou None si non numérique."""
    if isinstance(port_val, bool) or port_val is None:
        return None
    if isinstance(port_val, int):
        return port_val
    text = str(port_val).strip()
    if text.isdigit():
        return int(text)
    return None


# =============================================================================
# 1. DÉCOUVERTE DES CHEMINS À PARTIR DES LIENS ONOS
# =============================================================================


def discover_paths(links, source: str, destination: str, available_devices=None):
    """
    Reconstruit les chemins bidirectionnels disponibles entre `source` et `destination`
    en utilisant uniquement les liens dirigés ACTIVE découverts par ONOS.

    Retourne une liste de chemins triés par DPID du Spine (Spine 1 puis Spine 2).
    Chaque chemin contient :
      - forward_hops : les 3 (switch, port_sortie) pour l'aller (src -> dst)
      - return_hops  : les 3 (switch, port_sortie) pour le retour (dst -> src)
      - monitored_ports : les 4 ports de sortie des liens fabric (10 Mbit/s)
                          dans les deux sens, utilisés pour mesurer la charge.
    """
    src = resolve_host(source)
    dst = resolve_host(destination)
    if src == dst:
        raise ValueError(f"La source et la destination doivent être différentes ({src}).")

    link_list = links.get("links", []) if isinstance(links, dict) else list(links)

    src_leaf = HOSTS[src]["leaf"]
    dst_leaf = HOSTS[dst]["leaf"]
    src_access_port = HOSTS[src]["access_port"]
    dst_access_port = HOSTS[dst]["access_port"]

    if available_devices is not None:
        if src_leaf not in available_devices or dst_leaf not in available_devices:
            return []

    # Indexe tous les liens dirigés ACTIVE : (src_dev, dst_dev) -> (src_port, dst_port)
    directed = {}
    for link in link_list:
        if link.get("state") != "ACTIVE":
            continue
        src_ep = link.get("src", {})
        dst_ep = link.get("dst", {})
        u = src_ep.get("device")
        v = dst_ep.get("device")
        p_u = _to_int_port(src_ep.get("port"))
        p_v = _to_int_port(dst_ep.get("port"))
        if not u or not v or u == v or p_u is None or p_v is None:
            continue
        if available_devices is not None and (
            u not in available_devices or v not in available_devices
        ):
            continue
        directed[(u, v)] = (p_u, p_v)

    # Cherche tous les switches intermédiaires (Spines) reliés dans les deux sens
    # à la fois à src_leaf et à dst_leaf.
    neighbors_of_src = {v for (u, v) in directed if u == src_leaf}
    candidate_spines = sorted(
        sp
        for sp in neighbors_of_src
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

        # Vérifie que chaque lien physique est cohérent dans les deux sens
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
                    {"device": dst_leaf, "out_port": dst_access_port},
                ],
                "return_hops": [
                    {"device": dst_leaf, "out_port": p_dst_to_sp},
                    {"device": spine, "out_port": p_sp_to_src},
                    {"device": src_leaf, "out_port": src_access_port},
                ],
                "monitored_ports": [
                    {
                        "direction": "aller",
                        "from": src_leaf,
                        "to": spine,
                        "device": src_leaf,
                        "port": p_src_to_sp,
                    },
                    {
                        "direction": "aller",
                        "from": spine,
                        "to": dst_leaf,
                        "device": spine,
                        "port": p_sp_to_dst,
                    },
                    {
                        "direction": "retour",
                        "from": dst_leaf,
                        "to": spine,
                        "device": dst_leaf,
                        "port": p_dst_to_sp,
                    },
                    {
                        "direction": "retour",
                        "from": spine,
                        "to": src_leaf,
                        "device": spine,
                        "port": p_sp_to_src,
                    },
                ],
            }
        )

    return paths


# =============================================================================
# 2. MESURE DES DÉBITS PAR PORT (GET /statistics/ports)
# =============================================================================


def _index_port_stats(snapshot):
    """Indexe un échantillon ONOS /statistics/ports en {(device, port_int): (bytesSent, durationSec)}."""
    entries = snapshot.get("statistics", []) if isinstance(snapshot, dict) else list(snapshot)
    indexed = {}
    for dev_entry in entries:
        dev_id = dev_entry.get("device")
        if not dev_id:
            continue
        for port_entry in dev_entry.get("ports", []):
            port_num = _to_int_port(port_entry.get("port"))
            if port_num is None:
                continue
            bytes_sent = port_entry.get("bytesSent")
            duration_sec = port_entry.get("durationSec")
            indexed[(dev_id, port_num)] = (bytes_sent, duration_sec)
    return indexed


def measure_rates(first, second, required_ports=None):
    """
    Calcule le débit sortant en Mbit/s pour chaque (device, port) entre deux échantillons :
      débit_mbps = ((bytesSent_2 - bytesSent_1) * 8) / ((durationSec_2 - durationSec_1) * 1_000_000)

    Refuse :
      - toute mesure manquante sur un port indispensable (`required_ports`),
      - tout compteur réinitialisé (delta_bytes < 0 ou delta_duration < 0),
      - tout échantillon non renouvelé (delta_duration == 0).
    """
    idx1 = _index_port_stats(first)
    idx2 = _index_port_stats(second)

    if required_ports is not None:
        ports_to_check = sorted(set(required_ports))
    else:
        ports_to_check = sorted(set(idx1.keys()) | set(idx2.keys()))

    if not ports_to_check:
        raise ValueError("Aucune statistique de port disponible dans les échantillons.")

    rates = {}
    for key in ports_to_check:
        dev_id, port_num = key
        if key not in idx1 or key not in idx2:
            raise ValueError(
                f"Mesure indispensable manquante pour {short_name(dev_id)}:{port_num} ({dev_id})."
            )

        b1, t1 = idx1[key]
        b2, t2 = idx2[key]
        if b1 is None or t1 is None or b2 is None or t2 is None:
            raise ValueError(
                f"Compteurs bytesSent/durationSec incomplets pour {short_name(dev_id)}:{port_num}."
            )

        delta_t = t2 - t1
        delta_b = b2 - b1

        if delta_t == 0:
            raise ValueError(
                f"Échantillon non renouvelé pour {short_name(dev_id)}:{port_num} "
                f"(durationSec bloqué à {t2} s). Augmenter l'intervalle d'échantillonnage."
            )
        if delta_t < 0:
            raise ValueError(
                f"Compteur durationSec réinitialisé pour {short_name(dev_id)}:{port_num} "
                f"({t1} s -> {t2} s)."
            )
        if delta_b < 0:
            raise ValueError(
                f"Compteur bytesSent réinitialisé pour {short_name(dev_id)}:{port_num} "
                f"({b1} -> {b2} octets)."
            )

        rates[key] = (delta_b * 8.0) / (delta_t * 1_000_000.0)

    return rates


# =============================================================================
# 3. CALCUL DU SCORE ET SÉLECTION DU CHEMIN
# =============================================================================


def select_path(paths, rates, mode: str, tolerance: float = TIE_TOLERANCE_MBPS):
    """
    Choisit le chemin à installer selon le mode :
      - 'static'  : impose Spine 1 (s1).
      - 'dynamic' : calcule pour chaque chemin disponible le score = max des débits
                    de ses 4 ports de sortie fabric (aller et retour), puis choisit
                    le chemin le moins chargé. En cas d'égalité (écart <= 0,05 Mbit/s),
                    priorité à Spine 1.

    Retourne un dictionnaire contenant le chemin retenu, les scores détaillés et la justification.
    """
    if mode not in ("static", "dynamic"):
        raise ValueError(f"Mode invalide '{mode}'. Utiliser 'static' ou 'dynamic'.")
    if not paths:
        raise ValueError("Aucun chemin disponible entre la source et la destination.")

    if mode == "static":
        for path in paths:
            if path["spine"] == SPINE_1:
                return {
                    "mode": "static",
                    "path": path,
                    "scores": [],
                    "reason": "Mode statique : sélection imposée sur Spine 1 (s1).",
                }
        raise ValueError("Mode statique impossible : le chemin via Spine 1 (s1) est indisponible.")

    # Mode dynamique : évaluer chaque chemin disponible
    if rates is None:
        raise ValueError("Mesures de débits absentes : décision dynamique refusée.")

    evaluated = []
    for path in paths:
        port_details = []
        for mp in path["monitored_ports"]:
            key = (mp["device"], mp["port"])
            if key not in rates:
                raise ValueError(
                    f"Mesure indispensable manquante pour le port "
                    f"{short_name(mp['device'])}:{mp['port']} sur le chemin {path['spine_label']}."
                )
            rate_mbps = rates[key]
            port_details.append(
                {
                    "direction": mp["direction"],
                    "link": f"{short_name(mp['from'])}:{mp['port']}->{short_name(mp['to'])}",
                    "device": mp["device"],
                    "port": mp["port"],
                    "rate_mbps": rate_mbps,
                }
            )

        score_mbps = max(item["rate_mbps"] for item in port_details)
        evaluated.append(
            {
                "path": path,
                "spine": path["spine"],
                "spine_label": path["spine_label"],
                "score_mbps": score_mbps,
                "port_details": port_details,
            }
        )

    # Cas où un seul Spine est disponible (l'autre lien est indisponible/exclu)
    if len(evaluated) == 1:
        only = evaluated[0]
        return {
            "mode": "dynamic",
            "path": only["path"],
            "scores": evaluated,
            "reason": (
                f"Un seul chemin disponible ({only['spine_label']}, "
                f"score = {only['score_mbps']:.3f} Mbit/s) ; l'autre chemin est indisponible."
            ),
        }

    # Sélection du minimum avec règle d'égalité (tolérance 0,05 Mbit/s -> priorité Spine 1)
    best = min(evaluated, key=lambda item: (item["score_mbps"], item["spine"]))
    spine1_entry = next((item for item in evaluated if item["spine"] == SPINE_1), None)

    if spine1_entry is not None and abs(spine1_entry["score_mbps"] - best["score_mbps"]) <= tolerance:
        chosen = spine1_entry
        if chosen["spine"] == best["spine"]:
            others = [e for e in evaluated if e["spine"] != chosen["spine"]]
            other = min(others, key=lambda e: e["score_mbps"])
            if abs(other["score_mbps"] - chosen["score_mbps"]) <= tolerance:
                reason = (
                    f"Égalité dans la tolérance de {tolerance:.2f} Mbit/s "
                    f"({chosen['spine_label']} = {chosen['score_mbps']:.3f} Mbit/s vs "
                    f"{other['spine_label']} = {other['score_mbps']:.3f} Mbit/s) "
                    f"-> priorité Spine 1 (s1)."
                )
            else:
                reason = (
                    f"{chosen['spine_label']} est le moins chargé "
                    f"({chosen['score_mbps']:.3f} Mbit/s vs "
                    f"{other['spine_label']} = {other['score_mbps']:.3f} Mbit/s)."
                )
        else:
            reason = (
                f"Égalité dans la tolérance de {tolerance:.2f} Mbit/s "
                f"({spine1_entry['spine_label']} = {spine1_entry['score_mbps']:.3f} Mbit/s vs "
                f"{best['spine_label']} = {best['score_mbps']:.3f} Mbit/s) "
                f"-> priorité Spine 1 (s1)."
            )
    else:
        chosen = best
        others = [e for e in evaluated if e["spine"] != chosen["spine"]]
        other = min(others, key=lambda e: e["score_mbps"])
        reason = (
            f"{chosen['spine_label']} est le moins chargé "
            f"({chosen['score_mbps']:.3f} Mbit/s vs "
            f"{other['spine_label']} = {other['score_mbps']:.3f} Mbit/s)."
        )

    return {
        "mode": "dynamic",
        "path": chosen["path"],
        "scores": evaluated,
        "reason": reason,
    }


# =============================================================================
# 4. CONSTRUCTION DES 6 RÈGLES OPENFLOW 1.3 (3 ALLER + 3 RETOUR)
# =============================================================================


def _make_ipv4_rule(device_id: str, src_ip: str, dst_ip: str, out_port: int):
    """Construit une règle OpenFlow 1.3 ONOS IPv4 /32 -> OUTPUT, table 0, priorité 40000."""
    return {
        "priority": PRIORITY,
        "timeout": 0,
        "isPermanent": True,
        "tableId": TABLE_ID,
        "deviceId": device_id,
        "treatment": {
            "instructions": [
                {
                    "type": "OUTPUT",
                    "port": str(out_port),
                }
            ]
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
    """
    Construit exactement 6 règles OpenFlow 1.3 permanentes (priorité 40000, table 0) :
      - 3 règles aller  (src_ip/32 -> dst_ip/32)
      - 3 règles retour (dst_ip/32 -> src_ip/32)
    """
    src = resolve_host(source)
    dst = resolve_host(destination)
    src_ip = HOSTS[src]["ip"]
    dst_ip = HOSTS[dst]["ip"]

    rules = []
    for hop in path["forward_hops"]:
        rules.append(_make_ipv4_rule(hop["device"], src_ip, dst_ip, hop["out_port"]))
    for hop in path["return_hops"]:
        rules.append(_make_ipv4_rule(hop["device"], dst_ip, src_ip, hop["out_port"]))

    if len(rules) != 6:
        raise ValueError(f"Nombre de règles attendu : 6, obtenu : {len(rules)}.")
    return rules


# =============================================================================
# 5. INTERACTIONS ONOS (VÉRIFICATIONS, JOURNALISATION, COMMANDES CLI)
# =============================================================================


def get_app_flows(api: Onos):
    """Retourne uniquement les règles ONOS appartenant à APP (org.lab.atelier6)."""
    all_flows = api.get("flows").get("flows", [])
    return [f for f in all_flows if f.get("appId") == APP]


def extract_flow_match_and_port(flow):
    """Extrait (ipv4_src, ipv4_dst, out_port) d'une règle retournée par ONOS."""
    src_ip = None
    dst_ip = None
    for crit in flow.get("selector", {}).get("criteria", []):
        ctype = crit.get("type")
        if ctype == "IPV4_SRC":
            src_ip = crit.get("ip")
        elif ctype == "IPV4_DST":
            dst_ip = crit.get("ip")

    out_port = None
    for instr in flow.get("treatment", {}).get("instructions", []):
        if instr.get("type") == "OUTPUT":
            out_port = str(instr.get("port"))
            break
    return src_ip, dst_ip, out_port


def find_existing_pair_flows(app_flows, src: str, dst: str):
    """Vérifie si une paire (src, dst) ou (dst, src) a déjà des règles actives dans ONOS."""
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


def verify_flows_added(api: Onos, created_flows, timeout: float = VERIFY_TIMEOUT_SEC):
    """Attend et vérifie que toutes les règles fraîchement installées passent à l'état ADDED."""
    expected_ids = {(f["deviceId"], str(f["flowId"])) for f in created_flows}
    deadline = time.time() + timeout
    last_states = {}

    while True:
        app_flows = get_app_flows(api)
        by_key = {(f["deviceId"], str(f["id"])): f for f in app_flows}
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
        f"Toutes les règles ne sont pas passées à l'état ADDED dans {timeout} s : {last_states}"
    )


def log_decision(lines):
    """Ajoute une entrée horodatée au journal des décisions (decisions.log)."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG_FILE, "a", encoding="utf-8") as fh:
        fh.write(f"[{timestamp}] " + "\n".join(lines) + "\n")
        fh.write("-" * 72 + "\n")


def get_available_devices(api: Onos):
    """Retourne la liste des équipements ONOS et l'ensemble des DPID disponibles."""
    devices = api.get("devices").get("devices", [])
    available = {d["id"] for d in devices if d.get("available")}
    return devices, available


# --- Commande : discover ---


def cmd_discover(api: Onos, _args):
    devices, available = get_available_devices(api)
    links = api.get("links").get("links", [])
    active_links = [l for l in links if l.get("state") == "ACTIVE"]

    print(f"=== Équipements OVS découverts ({len(available)}/{len(devices)} disponibles) ===")
    for dev in sorted(devices, key=lambda d: d["id"]):
        status = "AVAILABLE" if dev.get("available") else "UNAVAILABLE"
        print(
            f"  {dev['id']}  {device_label(dev['id']):<20}  {status:<11}  role={dev.get('role')}"
        )

    print(
        f"\n=== Liens dirigés ACTIVE ({len(active_links)}/{len(links)}, "
        f"soit {len(active_links) // 2} liens physiques bidirectionnels) ==="
    )
    for link in sorted(
        active_links,
        key=lambda l: (l["src"]["device"], _to_int_port(l["src"]["port"]) or 0),
    ):
        s_dev, s_port = link["src"]["device"], link["src"]["port"]
        d_dev, d_port = link["dst"]["device"], link["dst"]["port"]
        print(
            f"  {short_name(s_dev)}:{s_port} ({s_dev})  -->  "
            f"{short_name(d_dev)}:{d_port} ({d_dev})  [{link['state']}]"
        )

    print("\n=== Chemins reconstruits par paire d'hôtes ===")
    pairs = [("h1", "h2"), ("h1", "h3"), ("h2", "h3")]
    for src, dst in pairs:
        paths = discover_paths(links, src, dst, available_devices=available)
        print(f"  Paire {src} ({HOSTS[src]['ip']}) <-> {dst} ({HOSTS[dst]['ip']}) : {len(paths)} chemin(s)")
        for p in paths:
            fwd = " -> ".join(f"{short_name(h['device'])}:p{h['out_port']}" for h in p["forward_hops"])
            ret = " -> ".join(f"{short_name(h['device'])}:p{h['out_port']}" for h in p["return_hops"])
            print(f"    - via {p['spine_label']} | aller : {fwd} | retour : {ret}")


# --- Commande : admit ---


def cmd_admit(api: Onos, args):
    src = resolve_host(args.src)
    dst = resolve_host(args.dst)
    if src == dst:
        raise ValueError("Impossible d'admettre un flux d'un hôte vers lui-même.")

    # 1. Interdiction de reprogrammer/déplacer une paire déjà admise
    existing_flows = get_app_flows(api)
    already = find_existing_pair_flows(existing_flows, src, dst)
    if already:
        spines = sorted(
            {
                device_label(f["deviceId"])
                for f in already
                if f["deviceId"] in (SPINE_1, SPINE_2)
            }
        )
        msg = (
            f"REFUS : la paire {src} <-> {dst} est déjà admise "
            f"({len(already)} règles existantes, Spine : {', '.join(spines) or 'inconnu'}). "
            f"Aucun flux actif n'est déplacé."
        )
        print(msg)
        log_decision([f"ADMIT {src}->{dst} mode={args.mode} | {msg}"])
        sys.exit(1)

    # 2. Découverte dynamique des switches disponibles et des chemins ACTIVE
    _, available = get_available_devices(api)
    links = api.get("links")
    paths = discover_paths(links, src, dst, available_devices=available)
    if not paths:
        raise RuntimeError(f"Aucun chemin ACTIVE disponible entre {src} et {dst}.")

    # 3. Mesure de charge si mode dynamique
    rates = None
    if args.mode == "dynamic":
        if args.interval <= 0:
            raise ValueError("L'intervalle d'échantillonnage doit être strictement positif.")
        required_ports = {
            (mp["device"], mp["port"])
            for p in paths
            for mp in p["monitored_ports"]
        }
        print(
            f"Mesure des statistiques ONOS (échantillon 1 -> attente {args.interval:.1f} s -> échantillon 2)..."
        )
        first = api.get("statistics/ports")
        time.sleep(args.interval)
        second = api.get("statistics/ports")
        rates = measure_rates(first, second, required_ports=required_ports)

    # 4. Sélection du chemin
    decision = select_path(paths, rates, mode=args.mode)
    chosen = decision["path"]

    # Affichage détaillé des scores en mode dynamique
    log_lines = [
        f"ADMIT {src} ({HOSTS[src]['ip']}) <-> {dst} ({HOSTS[dst]['ip']}) | mode={args.mode}"
    ]
    if decision["scores"]:
        print("\n=== Évaluation de la charge par chemin (capacité lien fabric = 10 Mbit/s) ===")
        for entry in decision["scores"]:
            detail_str = ", ".join(
                f"{d['link']} ({d['direction']})={d['rate_mbps']:.3f} Mbit/s"
                for d in entry["port_details"]
            )
            line = (
                f"  {entry['spine_label']} : score max = {entry['score_mbps']:.3f} Mbit/s "
                f"[{detail_str}]"
            )
            print(line)
            log_lines.append(line.strip())

    print(f"\nDécision : {chosen['spine_label']}")
    print(f"Justification : {decision['reason']}")
    log_lines.append(f"Chemin choisi : {chosen['spine_label']}")
    log_lines.append(f"Justification : {decision['reason']}")

    # 5. Construction et installation des 6 règles (3 aller + 3 retour)
    rules = build_rules(chosen, src, dst)
    created = api.add_flows(rules, APP)
    verified = verify_flows_added(api, created)

    print(f"\nInstallation réussie : {len(verified)}/6 règles confirmées à l'état ADDED (appId={APP}) :")
    for flow in verified:
        f_src, f_dst, out_p = extract_flow_match_and_port(flow)
        rule_line = (
            f"  {short_name(flow['deviceId'])} ({flow['deviceId']}) | "
            f"{host_from_ip(f_src)} ({f_src}) -> {host_from_ip(f_dst)} ({f_dst}) | "
            f"OUTPUT:{out_p} | prio={flow['priority']} | state={flow['state']}"
        )
        print(rule_line)
        log_lines.append(rule_line.strip())

    log_lines.append(f"Vérification : {len(verified)}/6 règles ADDED")
    log_decision(log_lines)
    print(f"\nDécision enregistrée dans {LOG_FILE.name}.")


# --- Commande : status ---


def cmd_status(api: Onos, _args):
    app_flows = get_app_flows(api)
    print(f"=== Règles actives de {APP} : {len(app_flows)} règle(s) ===")
    if not app_flows:
        print("  Aucune règle installée par l'atelier.")
        return

    # Résumé des paires admises et de leur Spine
    pair_spines = {}
    for f in app_flows:
        f_src, f_dst, _ = extract_flow_match_and_port(f)
        if f_src and f_dst:
            pair = tuple(sorted([host_from_ip(f_src), host_from_ip(f_dst)]))
            pair_spines.setdefault(pair, set())
            if f["deviceId"] in (SPINE_1, SPINE_2):
                pair_spines[pair].add(device_label(f["deviceId"]))

    print("\nPaires admises :")
    for (a, b), spines in sorted(pair_spines.items()):
        print(f"  - {a} <-> {b} via {', '.join(sorted(spines)) or 'inconnu'}")

    print("\nDétail des règles et compteurs :")
    header = f"  {'Switch':<6} {'Match (IPv4 /32)':<29} {'Out':<4} {'Prio':<6} {'État':<10} {'Paquets':>10} {'Octets':>12} {'Durée(s)':>8}"
    print(header)
    print("  " + "-" * (len(header) - 2))
    for f in sorted(app_flows, key=lambda x: (x["deviceId"], str(x["id"]))):
        f_src, f_dst, out_p = extract_flow_match_and_port(f)
        match_str = f"{f_src} -> {f_dst}"
        print(
            f"  {short_name(f['deviceId']):<6} "
            f"{match_str:<29} "
            f"{str(out_p):<4} "
            f"{f.get('priority', ''):<6} "
            f"{f.get('state', ''):<10} "
            f"{f.get('packets', 0):>10} "
            f"{f.get('bytes', 0):>12} "
            f"{f.get('life', 0):>8}"
        )


# --- Commande : clear ---


def cmd_clear(api: Onos, _args):
    app_flows = get_app_flows(api)
    if not app_flows:
        print(f"Aucune règle {APP} à supprimer.")
        return

    for f in app_flows:
        api.delete_flow(f["deviceId"], f["id"])

    # Attendre la disparition effective des règles de notre application
    deadline = time.time() + 5.0
    remaining = len(app_flows)
    while time.time() < deadline:
        remaining = len(get_app_flows(api))
        if remaining == 0:
            break
        time.sleep(0.25)

    print(
        f"Nettoyage terminé : {len(app_flows)} règle(s) de {APP} supprimée(s) "
        f"(restantes : {remaining}). Les règles système ONOS n'ont pas été touchées."
    )
    log_decision([f"CLEAR | {len(app_flows)} règle(s) de {APP} supprimée(s) (restantes : {remaining})"])


# =============================================================================
# 6. POINT D'ENTRÉE CLI
# =============================================================================


def build_parser():
    parser = argparse.ArgumentParser(
        description="Atelier 6 SDN Leaf-Spine — Admission statique ou dynamique via ONOS REST."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("discover", help="Découvrir les OVS, liens ACTIVE et 2 chemins par paire.")

    p_admit = sub.add_parser("admit", help="Admettre une paire d'hôtes (6 règles aller/retour).")
    p_admit.add_argument("src", help="Hôte source (ex. h1 ou 10.0.0.1)")
    p_admit.add_argument("dst", help="Hôte destination (ex. h3 ou 10.0.0.3)")
    p_admit.add_argument(
        "--mode",
        choices=("static", "dynamic"),
        required=True,
        help="Mode d'admission : static (Spine 1) ou dynamic (chemin le moins chargé).",
    )
    p_admit.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL_SEC,
        help=f"Intervalle entre les deux mesures /statistics/ports en secondes (défaut : {DEFAULT_INTERVAL_SEC}).",
    )

    sub.add_parser("status", help="Afficher les règles de l'atelier, leur état et leurs compteurs.")
    sub.add_parser("clear", help="Supprimer uniquement les règles installées par l'atelier.")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    api = Onos()

    dispatch = {
        "discover": cmd_discover,
        "admit": cmd_admit,
        "status": cmd_status,
        "clear": cmd_clear,
    }
    try:
        dispatch[args.command](api, args)
    except Exception as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
