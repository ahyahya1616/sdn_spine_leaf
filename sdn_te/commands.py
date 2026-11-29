"""Implémentation des 4 commandes CLI : discover, admit, status, clear."""

import sys

from sdn_te.config import (
    APP,
    HOSTS,
    LOG_FILE,
    SPINE_1,
    SPINE_2,
    device_label,
    host_from_ip,
    resolve_host,
    short_name,
    to_int_port,
)
from sdn_te.discovery import discover_paths, get_available_devices
from sdn_te.flows import (
    build_rules,
    clear_app_flows,
    extract_flow_match_and_port,
    find_existing_pair_flows,
    get_app_flows,
    verify_flows_added,
)
from sdn_te.logger import log_decision
from sdn_te.metrics import sample_port_rates
from sdn_te.selector import select_path


def cmd_discover(api, _args):
    """Affiche les OVS disponibles, les liens ACTIVE et les 2 chemins par paire."""
    devices, available = get_available_devices(api)
    links = api.get("links").get("links", [])
    active_links = [l for l in links if l.get("state") == "ACTIVE"]

    print(f"=== Équipements OVS découverts ({len(available)}/{len(devices)} disponibles) ===")
    for dev in sorted(devices, key=lambda d: d["id"]):
        state = "AVAILABLE" if dev.get("available") else "UNAVAILABLE"
        print(f"  {dev['id']}  {device_label(dev['id']):<20}  {state:<11}  role={dev.get('role')}")

    print(
        f"\n=== Liens dirigés ACTIVE ({len(active_links)}/{len(links)}, "
        f"soit {len(active_links) // 2} liens physiques bidirectionnels) ==="
    )
    for link in sorted(
        active_links,
        key=lambda l: (l["src"]["device"], to_int_port(l["src"]["port"]) or 0),
    ):
        s_dev, s_port = link["src"]["device"], link["src"]["port"]
        d_dev, d_port = link["dst"]["device"], link["dst"]["port"]
        print(
            f"  {short_name(s_dev)}:{s_port} ({s_dev})  -->  "
            f"{short_name(d_dev)}:{d_port} ({d_dev})  [{link['state']}]"
        )

    print("\n=== Chemins reconstruits par paire d'hôtes ===")
    for src, dst in [("h1", "h2"), ("h1", "h3"), ("h2", "h3")]:
        paths = discover_paths(links, src, dst, available_devices=available)
        print(f"  Paire {src} ({HOSTS[src]['ip']}) <-> {dst} ({HOSTS[dst]['ip']}) : {len(paths)} chemin(s)")
        for p in paths:
            fwd = " -> ".join(f"{short_name(h['device'])}:p{h['out_port']}" for h in p["forward_hops"])
            ret = " -> ".join(f"{short_name(h['device'])}:p{h['out_port']}" for h in p["return_hops"])
            print(f"    - via {p['spine_label']} | aller : {fwd} | retour : {ret}")


def cmd_admit(api, args):
    """Admet une nouvelle paire d'hôtes (static ou dynamic) sans déplacer les flux existants."""
    src = resolve_host(args.src)
    dst = resolve_host(args.dst)
    if src == dst:
        raise ValueError("Impossible d'admettre un flux d'un hôte vers lui-même.")

    # 1. Refus si la paire est déjà admise
    already = find_existing_pair_flows(get_app_flows(api), src, dst)
    if already:
        spines = sorted(
            {device_label(f["deviceId"]) for f in already if f["deviceId"] in (SPINE_1, SPINE_2)}
        )
        msg = (
            f"REFUS : la paire {src} <-> {dst} est déjà admise "
            f"({len(already)} règles existantes, Spine : {', '.join(spines) or 'inconnu'}). "
            f"Aucun flux actif n'est déplacé."
        )
        print(msg)
        log_decision([f"ADMIT {src}->{dst} mode={args.mode} | {msg}"])
        sys.exit(1)

    # 2. Découverte des chemins disponibles
    _, available = get_available_devices(api)
    paths = discover_paths(api.get("links"), src, dst, available_devices=available)
    if not paths:
        raise RuntimeError(f"Aucun chemin ACTIVE disponible entre {src} et {dst}.")

    # 3. Mesure de charge si mode dynamique
    rates = None
    if args.mode == "dynamic":
        required_ports = {
            (mp["device"], mp["port"]) for p in paths for mp in p["monitored_ports"]
        }
        print(
            f"Mesure des statistiques ONOS "
            f"(échantillon 1 -> attente {args.interval:.1f} s -> échantillon 2)..."
        )
        rates = sample_port_rates(api, args.interval, required_ports)

    # 4. Sélection du chemin et journalisation
    decision = select_path(paths, rates, mode=args.mode)
    chosen = decision["path"]
    log_lines = [f"ADMIT {src} ({HOSTS[src]['ip']}) <-> {dst} ({HOSTS[dst]['ip']}) | mode={args.mode}"]

    if decision["scores"]:
        print("\n=== Évaluation de la charge par chemin (capacité lien fabric = 10 Mbit/s) ===")
        for entry in decision["scores"]:
            details = ", ".join(
                f"{d['link']} ({d['direction']})={d['rate_mbps']:.3f} Mbit/s"
                for d in entry["port_details"]
            )
            line = f"  {entry['spine_label']} : score max = {entry['score_mbps']:.3f} Mbit/s [{details}]"
            print(line)
            log_lines.append(line.strip())

    print(f"\nDécision : {chosen['spine_label']}")
    print(f"Justification : {decision['reason']}")
    log_lines.append(f"Chemin choisi : {chosen['spine_label']}")
    log_lines.append(f"Justification : {decision['reason']}")

    # 5. Installation des 6 règles et vérification ADDED
    created = api.add_flows(build_rules(chosen, src, dst), APP)
    verified = verify_flows_added(api, created)

    print(f"\nInstallation réussie : {len(verified)}/6 règles confirmées ADDED (appId={APP}) :")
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


def cmd_status(api, _args):
    """Affiche les règles de org.lab.atelier6, leur état et leurs compteurs."""
    app_flows = get_app_flows(api)
    print(f"=== Règles actives de {APP} : {len(app_flows)} règle(s) ===")
    if not app_flows:
        print("  Aucune règle installée par l'atelier.")
        return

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
    header = (
        f"  {'Switch':<6} {'Match (IPv4 /32)':<29} {'Out':<4} {'Prio':<6} "
        f"{'État':<10} {'Paquets':>10} {'Octets':>12} {'Durée(s)':>8}"
    )
    print(header)
    print("  " + "-" * (len(header) - 2))
    for f in sorted(app_flows, key=lambda x: (x["deviceId"], str(x["id"]))):
        f_src, f_dst, out_p = extract_flow_match_and_port(f)
        print(
            f"  {short_name(f['deviceId']):<6} {f'{f_src} -> {f_dst}':<29} "
            f"{str(out_p):<4} {f.get('priority', ''):<6} {f.get('state', ''):<10} "
            f"{f.get('packets', 0):>10} {f.get('bytes', 0):>12} {f.get('life', 0):>8}"
        )


def cmd_clear(api, _args):
    """Retire uniquement les règles de org.lab.atelier6 sans toucher aux règles ONOS."""
    removed, remaining = clear_app_flows(api)
    if removed == 0:
        print(f"Aucune règle {APP} à supprimer.")
        return
    print(
        f"Nettoyage terminé : {removed} règle(s) de {APP} supprimée(s) "
        f"(restantes : {remaining}). Les règles système ONOS n'ont pas été touchées."
    )
    log_decision([f"CLEAR | {removed} règle(s) de {APP} supprimée(s) (restantes : {remaining})"])
